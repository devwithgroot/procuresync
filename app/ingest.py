"""Event ingestion: one event, one transaction.

Decision order (all inside a single READ COMMITTED transaction):

  1. Lock the company row (SELECT ... FOR UPDATE). Every writer for this
     company now waits here, so the checks below cannot race with another
     request - even when the document does not exist yet.
  2. Same event_id already stored?
        same payload  -> "retry"   (nothing written)
        different     -> 409 event_id_conflict
  3. Same (document_id, revision) already stored under another event_id?
        same business fields -> store event, "duplicate_revision"
        different            -> 409 revision_conflict (even if that revision is stale)
  4. New revision: store it, then move current_documents forward only if this
     revision is higher than the current one -> "applied", otherwise "stale".
  5. Store the event with its status. COMMIT.

Any exception rolls back the whole transaction, so a caller can simply retry.
"""

from dataclasses import dataclass

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.schemas import EventIn


class EventConflict(Exception):
    """Raised for the two 409 cases. Messages never include document content."""

    def __init__(self, error: str, message: str):
        super().__init__(message)
        self.error = error
        self.message = message


@dataclass(frozen=True)
class IngestResult:
    status: str  # applied | stale | retry | duplicate_revision


def ingest_event(conn: Connection, company_id: str, event: EventIn) -> IngestResult:
    with conn.transaction():
        return _ingest_locked(conn, company_id, event)


def _ingest_locked(conn: Connection, company_id: str, event: EventIn) -> IngestResult:
    # 1. Company-level lock, held until COMMIT/ROLLBACK.
    locked = conn.execute(
        "SELECT company_id FROM companies WHERE company_id = %s FOR UPDATE",
        (company_id,),
    ).fetchone()
    if locked is None:
        raise RuntimeError("authenticated company is missing from the companies table")

    payload = event.payload()

    # 2. Event ID seen before? jsonb '=' compares content, ignoring key order.
    existing = conn.execute(
        "SELECT payload = %s AS same FROM events WHERE company_id = %s AND event_id = %s",
        (Jsonb(payload), company_id, event.event_id),
    ).fetchone()
    if existing is not None:
        if existing[0]:
            return IngestResult("retry")
        raise EventConflict(
            "event_id_conflict",
            "This event_id was already recorded with different contents.",
        )

    # 3. Document revision seen before (under a different event_id)?
    revision_row = conn.execute(
        """
        SELECT operation, supplier, visibility, excerpt
        FROM document_revisions
        WHERE company_id = %s AND document_id = %s AND revision = %s
        """,
        (company_id, event.document_id, event.revision),
    ).fetchone()
    if revision_row is not None:
        names = ("operation", "supplier", "visibility", "excerpt")
        stored = dict(zip(names, revision_row, strict=True))
        if stored != event.business_fields():
            raise EventConflict(
                "revision_conflict",
                "This document revision was already recorded with different business fields.",
            )
        _insert_event(conn, company_id, event, payload, "duplicate_revision")
        return IngestResult("duplicate_revision")

    # 4. Brand-new revision: keep it in history, then try to advance the current pointer.
    conn.execute(
        """
        INSERT INTO document_revisions
            (company_id, document_id, revision, operation, supplier, visibility, excerpt,
             first_event_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            company_id,
            event.document_id,
            event.revision,
            event.operation,
            event.supplier,
            event.visibility,
            event.excerpt,
            event.event_id,
        ),
    )
    # The WHERE clause makes "highest revision wins" part of the write itself.
    advanced = conn.execute(
        """
        INSERT INTO current_documents (company_id, document_id, revision, is_withdrawn)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (company_id, document_id) DO UPDATE
            SET revision = EXCLUDED.revision,
                is_withdrawn = EXCLUDED.is_withdrawn,
                updated_at = now()
            WHERE current_documents.revision < EXCLUDED.revision
        RETURNING revision
        """,
        (company_id, event.document_id, event.revision, event.operation == "withdraw"),
    ).fetchone()
    status = "applied" if advanced is not None else "stale"

    # 5. Record the accepted event.
    _insert_event(conn, company_id, event, payload, status)
    return IngestResult(status)


def _insert_event(
    conn: Connection, company_id: str, event: EventIn, payload: dict, status: str
) -> None:
    conn.execute(
        """
        INSERT INTO events (company_id, event_id, document_id, revision, payload, status)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (company_id, event.event_id, event.document_id, event.revision, Jsonb(payload), status),
    )
