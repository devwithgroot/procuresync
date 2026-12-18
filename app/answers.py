"""Answer "What are the payment terms?" for one supplier, with citations.

Workflow:
  1. Load the CURRENT revision of every live document of the caller's company
     whose visibility the caller's role may see. Withdrawn documents and
     documents whose latest revision is restricted simply do not appear - there
     is no fallback to an older revision because older revisions are never read.
  2. Keep documents whose supplier matches (trimmed, case-insensitive, exact).
  3. Extract supporting lines and decide:
        no lines            -> insufficient_evidence
        all lines agree     -> answered (net_days + citations)
        lines disagree      -> conflicting_evidence (citations, no value)
"""

from psycopg import Connection

from app.evidence import extract_payment_terms
from app.schemas import AnswerOut, Citation

SUPPORTED_QUESTION = "what are the payment terms?"


class UnsupportedQuestion(Exception):
    pass


def normalize_supplier(name: str) -> str:
    return name.strip().casefold()


def answer_question(
    conn: Connection,
    company_id: str,
    visibilities: tuple[str, ...],
    supplier: str,
    question: str,
) -> AnswerOut:
    if question.strip().casefold() != SUPPORTED_QUESTION:
        raise UnsupportedQuestion()

    with conn.transaction():
        rows = conn.execute(
            """
            SELECT c.document_id, c.revision, r.supplier, r.excerpt
            FROM current_documents c
            JOIN document_revisions r
              ON r.company_id = c.company_id
             AND r.document_id = c.document_id
             AND r.revision = c.revision
            WHERE c.company_id = %s
              AND NOT c.is_withdrawn
              AND r.visibility = ANY(%s)
            ORDER BY c.document_id
            """,
            (company_id, list(visibilities)),
        ).fetchall()

    wanted = normalize_supplier(supplier)
    citations: list[Citation] = []
    values: set[int] = set()
    for document_id, revision, doc_supplier, excerpt in rows:
        if normalize_supplier(doc_supplier) != wanted:
            continue
        for term in extract_payment_terms(excerpt):
            values.add(term.net_days)
            citations.append(Citation(document_id=document_id, revision=revision, line=term.line))

    if not citations:
        return AnswerOut(status="insufficient_evidence", net_days=None, citations=[])
    if len(values) == 1:
        return AnswerOut(status="answered", net_days=values.pop(), citations=citations)
    return AnswerOut(status="conflicting_evidence", net_days=None, citations=citations)
