"""Migration rehearsal on a DISPOSABLE database or Neon branch.

    python scripts/migration_rehearsal.py --database-url "<direct URL of the branch>"

Steps:
  1. Show which migrations are applied / pending.
  2. Fingerprint existing data: row count + md5 of every row, per table.
  3. Apply pending migrations (same runner the deployment uses).
  4. Fingerprint again and confirm every existing record is unchanged.

Local demo of the full story (no Neon needed):
    python scripts/migration_rehearsal.py --database-url <url> --target 001 --seed-fixture
    python scripts/migration_rehearsal.py --database-url <url>
The first call builds a "pilot-like" database at schema 001 with the fixture
loaded; the second rehearses migration 002 against it.

--seed-fixture loads events.jsonl through the same ingestion code the API uses.
Never point this script at the production pilot: rehearse on a branch first.
"""

import argparse
import json
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.ingest import EventConflict, ingest_event  # noqa: E402
from app.migrate import applied_versions, migration_files, run_migrations  # noqa: E402
from app.schemas import EventIn  # noqa: E402

TABLES = {
    "events": "company_id, event_id",
    "document_revisions": "company_id, document_id, revision",
    "current_documents": "company_id, document_id",
}
FEED_COMPANY = {"alder_feed": "alder", "birch_feed": "birch"}


def fingerprint(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    result = {}
    for table, order in TABLES.items():
        if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is None:
            result[table] = (0, "absent")
            continue
        count, digest = conn.execute(
            f"SELECT count(*), coalesce(md5(string_agg(t::text, '|' ORDER BY {order})), '-') "
            f"FROM {table} t"
        ).fetchone()
        result[table] = (count, digest)
    return result


def seed_fixture(url: str) -> None:
    with psycopg.connect(url, prepare_threshold=None) as conn:
        for raw in (ROOT / "events.jsonl").read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            record = json.loads(raw)
            try:
                ingest_event(conn, FEED_COMPANY[record["feed"]], EventIn(**record["event"]))
            except EventConflict:
                pass  # the fixture's final event is an intentional 409
    print("seeded fixture through the ingestion service")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--target", help="apply migrations only up to this version")
    parser.add_argument("--seed-fixture", action="store_true")
    args = parser.parse_args()

    with psycopg.connect(args.database_url, autocommit=True, prepare_threshold=None) as conn:
        done = applied_versions(conn)
        print("== migration status before")
        for version, path in migration_files():
            print(f"   {'applied' if version in done else 'pending'}  {path.name}")
        before = fingerprint(conn)
    print("== data fingerprint before")
    for table, (count, digest) in before.items():
        print(f"   {table:<20} rows={count:<4} md5={digest}")

    applied = run_migrations(args.database_url, args.target)
    print(f"== newly applied: {applied or 'none'}")

    if args.seed_fixture:
        seed_fixture(args.database_url)

    with psycopg.connect(args.database_url, autocommit=True, prepare_threshold=None) as conn:
        after = fingerprint(conn)
        current = max(applied_versions(conn), default=None)
    print("== data fingerprint after")
    for table, (count, digest) in after.items():
        print(f"   {table:<20} rows={count:<4} md5={digest}")
    print(f"== schema version now {current}")

    if args.seed_fixture:
        return 0
    if before == after:
        print("REHEARSAL PASSED: all existing records are unchanged")
        return 0
    print("REHEARSAL FAILED: data changed during migration")
    return 1


if __name__ == "__main__":
    sys.exit(main())
