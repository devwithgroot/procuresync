"""Migration runner: idempotency and a data-preserving rehearsal on a scratch database."""

import psycopg
import pytest

from app.migrate import applied_versions, latest_version, run_migrations
from tests.conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.integration

SCRATCH_DB = "procuresync_rehearsal_scratch"


def test_rerunning_migrations_applies_nothing(migrated_db):
    assert run_migrations(migrated_db) == []
    with psycopg.connect(migrated_db, autocommit=True) as conn:
        assert max(applied_versions(conn)) == latest_version()


@pytest.fixture
def scratch_url():
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {SCRATCH_DB}")
    url = TEST_DATABASE_URL.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    yield url
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)")


def test_rehearsal_002_preserves_existing_records(scratch_url):
    import scripts.migration_rehearsal as rehearsal

    assert run_migrations(scratch_url, target="001") == ["001"]
    rehearsal.seed_fixture(scratch_url)
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        before = rehearsal.fingerprint(conn)
    assert before["events"][0] == 10

    assert run_migrations(scratch_url) == ["002"]
    with psycopg.connect(scratch_url, autocommit=True) as conn:
        after = rehearsal.fingerprint(conn)
        index = conn.execute("SELECT to_regclass('events_document_idx')").fetchone()[0]
    assert after == before
    assert index is not None
