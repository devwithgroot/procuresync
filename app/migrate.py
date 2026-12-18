"""Minimal versioned SQL migration runner.

Usage:
    python -m app.migrate                 # apply all pending migrations
    python -m app.migrate --target 001    # apply up to and including 001
    python -m app.migrate --status        # show applied / pending

Files in migrations/ are named NNN_description.sql and applied in order.
Each file runs in its own transaction together with its schema_migrations row,
so a failed migration leaves nothing half-applied.

A session-level advisory lock stops two runners from migrating at once. That
lock needs a stable session, which is one reason migrations use the DIRECT
(non-pooled) Neon connection string.
"""

import argparse
import os
import sys
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
ADVISORY_LOCK_ID = 727_001  # arbitrary constant shared by all runners


def migration_files() -> list[tuple[str, Path]]:
    files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))
    return [(f.name.split("_", 1)[0], f) for f in files]


def latest_version() -> str:
    files = migration_files()
    return files[-1][0] if files else "000"


def _ensure_table(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version     text PRIMARY KEY,
            filename    text NOT NULL,
            applied_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def applied_versions(conn: psycopg.Connection) -> set[str]:
    _ensure_table(conn)
    return {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}


def run_migrations(database_url: str, target: str | None = None) -> list[str]:
    """Apply pending migrations up to `target` (inclusive). Returns versions applied."""
    newly_applied: list[str] = []
    with psycopg.connect(database_url, autocommit=True, prepare_threshold=None) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_ID,))
        try:
            done = applied_versions(conn)
            for version, path in migration_files():
                if target is not None and version > target:
                    break
                if version in done:
                    continue
                with conn.transaction():
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations (version, filename) VALUES (%s, %s)",
                        (version, path.name),
                    )
                newly_applied.append(version)
                print(f"applied migration {path.name}")
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_ID,))
    return newly_applied


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply versioned SQL migrations.")
    parser.add_argument("--target", help="highest version to apply, e.g. 001")
    parser.add_argument("--status", action="store_true", help="show status only")
    args = parser.parse_args()

    url = (
        os.environ.get("MIGRATION_DATABASE_URL", "").strip()
        or os.environ.get("DATABASE_URL", "").strip()
    )
    if not url:
        print("Set MIGRATION_DATABASE_URL or DATABASE_URL", file=sys.stderr)
        return 2

    if args.status:
        with psycopg.connect(url, autocommit=True, prepare_threshold=None) as conn:
            done = applied_versions(conn)
        for version, path in migration_files():
            print(f"{'applied' if version in done else 'pending'}  {path.name}")
        return 0

    applied = run_migrations(url, args.target)
    print(f"migrations complete; newly applied: {applied or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
