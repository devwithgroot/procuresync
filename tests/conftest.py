"""Shared test fixtures.

Integration tests use a REAL PostgreSQL database given by TEST_DATABASE_URL
(default: the procuresync_test database from docker compose). Tables are
truncated between tests, so this must never point at a real deployment.
"""

import os
import secrets

import psycopg
import pytest

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://procuresync:procuresync@localhost:5433/procuresync_test",
)

if "neon.tech" in TEST_DATABASE_URL or "render.com" in TEST_DATABASE_URL:
    raise RuntimeError("Refusing to run destructive tests against a hosted database")

IDENTITY_NAMES = [
    "alder_feed",
    "birch_feed",
    "alder_operations",
    "alder_finance",
    "birch_operations",
    "birch_finance",
]

# Fresh random tokens for this test run, set before the app reads them.
TOKENS = {name: secrets.token_urlsafe(32) for name in IDENTITY_NAMES}
for _name, _token in TOKENS.items():
    os.environ[f"TOKEN_{_name.upper()}"] = _token
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.pop("MIGRATION_DATABASE_URL", None)
os.environ["DB_POOL_MAX_SIZE"] = "10"

QUESTION = "What are the payment terms?"


def auth(identity: str) -> dict:
    return {"Authorization": f"Bearer {TOKENS[identity]}"}


def upsert(event_id, document_id, revision, supplier="Kite Bearings", visibility="operations",
           excerpt="Schedule.\nPayment terms: net 30 days."):  # fmt: skip
    return {
        "event_id": event_id,
        "document_id": document_id,
        "revision": revision,
        "operation": "upsert",
        "supplier": supplier,
        "visibility": visibility,
        "excerpt": excerpt,
    }


def withdraw(event_id, document_id, revision):
    return {
        "event_id": event_id,
        "document_id": document_id,
        "revision": revision,
        "operation": "withdraw",
    }


@pytest.fixture(scope="session")
def migrated_db():
    from app.migrate import run_migrations

    run_migrations(TEST_DATABASE_URL)
    return TEST_DATABASE_URL


@pytest.fixture
def db(migrated_db):
    """Clean tables before each test; yields an autocommit connection for assertions."""
    with psycopg.connect(migrated_db, autocommit=True) as conn:
        conn.execute("TRUNCATE events, current_documents, document_revisions")
        yield conn


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def counts(conn) -> dict:
    row = conn.execute(
        """
        SELECT (SELECT count(*) FROM events),
               (SELECT count(*) FROM document_revisions),
               (SELECT count(*) FROM current_documents),
               (SELECT count(*) FROM current_documents WHERE is_withdrawn)
        """
    ).fetchone()
    return dict(zip(("events", "revisions", "current", "withdrawn"), row, strict=True))


def current(conn, company, document_id):
    return conn.execute(
        "SELECT revision, is_withdrawn FROM current_documents "
        "WHERE company_id = %s AND document_id = %s",
        (company, document_id),
    ).fetchone()
