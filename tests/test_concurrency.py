"""Real concurrency tests: separate PostgreSQL connections, released together by a barrier.

No mocks. Each worker thread opens its OWN database connection and calls the
same ingest_event() the API uses. A threading.Barrier releases all workers at
the same instant so their transactions genuinely overlap.

Run with -s to see the printed statuses and final state (used as evidence).
"""

import random
import threading
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from app.ingest import EventConflict, ingest_event
from app.schemas import EventIn
from tests.conftest import auth, counts, current, upsert

pytestmark = pytest.mark.concurrency

ROUNDS = 5
WORKERS = 8


def run_concurrently(db_url: str, events: list[dict], company: str = "alder") -> list[str]:
    """Ingest each event from its own thread + connection, all starting together."""
    barrier = threading.Barrier(len(events))
    results: list[str | None] = [None] * len(events)

    def worker(index: int, body: dict) -> None:
        with psycopg.connect(db_url, prepare_threshold=None) as conn:
            conn.execute("SELECT 1")  # connect + warm up BEFORE the barrier
            conn.commit()
            barrier.wait()
            try:
                results[index] = ingest_event(conn, company, EventIn(**body)).status
            except EventConflict as exc:
                results[index] = f"409 {exc.error}"
            except Exception as exc:  # e.g. UniqueViolation if locking were broken
                results[index] = f"error {type(exc).__name__}"

    threads = [threading.Thread(target=worker, args=(i, e)) for i, e in enumerate(events)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(r is not None for r in results), "a worker did not finish"
    return results  # type: ignore[return-value]


def test_concurrent_different_revisions_highest_wins(db, migrated_db):
    for round_no in range(ROUNDS):
        doc = f"race-doc-{round_no}"  # a document that does not exist yet
        revisions = list(range(1, WORKERS + 1))
        random.shuffle(revisions)
        events = [
            upsert(f"race-{round_no}-r{rev}", doc, rev, excerpt=f"Payment terms: net {rev} days.")
            for rev in revisions
        ]
        results = run_concurrently(migrated_db, events)
        by_rev = dict(zip(revisions, results, strict=True))
        print(f"\n[different revisions] round {round_no}: "
              + ", ".join(f"r{r}={by_rev[r]}" for r in sorted(by_rev)))  # fmt: skip

        assert set(results) <= {"applied", "stale"}
        assert by_rev[WORKERS] == "applied"  # the highest revision is always applied
        assert current(db, "alder", doc) == (WORKERS, False)
        print(f"   final current revision = {current(db, 'alder', doc)[0]}")

    assert counts(db) == {
        "events": ROUNDS * WORKERS,
        "revisions": ROUNDS * WORKERS,
        "current": ROUNDS,
        "withdrawn": 0,
    }


def test_concurrent_identical_event_one_applied_rest_retry(db, migrated_db):
    for round_no in range(ROUNDS):
        body = upsert(f"dup-{round_no}", f"dup-doc-{round_no}", 1)
        results = run_concurrently(migrated_db, [body] * WORKERS)
        print(f"\n[same event_id + payload] round {round_no}: {sorted(results)}")
        assert results.count("applied") == 1
        assert results.count("retry") == WORKERS - 1
    assert counts(db)["events"] == ROUNDS  # exactly one stored event per round


def test_concurrent_same_revision_new_ids_one_applied_rest_duplicate(db, migrated_db):
    events = [upsert(f"same-rev-{i}", "same-rev-doc", 7) for i in range(WORKERS)]
    results = run_concurrently(migrated_db, events)
    print(f"\n[same revision, new event_ids] {sorted(results)}")
    assert results.count("applied") == 1
    assert results.count("duplicate_revision") == WORKERS - 1
    assert counts(db) == {"events": WORKERS, "revisions": 1, "current": 1, "withdrawn": 0}


def test_concurrent_conflicting_revisions_one_wins_rest_409(db, migrated_db):
    events = [
        upsert(f"cf-{i}", "conflict-doc", 2, excerpt=f"Payment terms: net {10 + i} days.")
        for i in range(WORKERS)
    ]
    results = run_concurrently(migrated_db, events)
    print(f"\n[same revision, different contents] {sorted(results)}")
    assert results.count("applied") == 1
    assert results.count("409 revision_conflict") == WORKERS - 1
    assert counts(db) == {"events": 1, "revisions": 1, "current": 1, "withdrawn": 0}


def test_company_lock_blocks_second_writer_until_commit(db, migrated_db):
    """Proves the serialization point is the database row lock, not Python."""
    holder = psycopg.connect(migrated_db)
    holder.execute("SELECT 1 FROM companies WHERE company_id = 'alder' FOR UPDATE")

    done = threading.Event()
    result: list[str] = []

    def writer():
        with psycopg.connect(migrated_db, prepare_threshold=None) as conn:
            result.append(ingest_event(conn, "alder", EventIn(**upsert("blk", "blk", 1))).status)
        done.set()

    thread = threading.Thread(target=writer)
    thread.start()
    blocked = not done.wait(timeout=1.0)
    print(f"\n[lock] writer blocked while company row locked: {blocked}")
    assert blocked, "writer should wait for the company lock"

    # Another company is NOT blocked by Alder's lock.
    with psycopg.connect(migrated_db, prepare_threshold=None) as other:
        birch = ingest_event(other, "birch", EventIn(**upsert("blk", "blk", 1))).status
    print(f"[lock] birch write during alder lock: {birch}")
    assert birch == "applied"

    holder.commit()
    holder.close()
    assert done.wait(timeout=10)
    thread.join()
    print(f"[lock] alder writer after release: {result[0]}")
    assert result == ["applied"]


def test_concurrent_http_requests(client, db):
    """Same race through the full HTTP stack (FastAPI + connection pool)."""
    barrier = threading.Barrier(WORKERS)

    def send(body):
        barrier.wait()
        r = client.post("/events", json=body, headers=auth("alder_feed"))
        return r.json()["status"] if r.status_code == 200 else f"HTTP {r.status_code}"

    revisions = list(range(1, WORKERS + 1))
    random.shuffle(revisions)
    with ThreadPoolExecutor(WORKERS) as pool:
        rev_results = list(pool.map(send, [upsert(f"h-{r}", "http-doc", r) for r in revisions]))
    with ThreadPoolExecutor(WORKERS) as pool:
        dup_results = list(pool.map(send, [upsert("h-dup", "http-dup", 1)] * WORKERS))

    print(f"\n[http different revisions] {dict(zip(revisions, rev_results, strict=True))}")
    print(f"[http same event] {sorted(dup_results)}")
    assert current(db, "alder", "http-doc") == (WORKERS, False)
    assert dict(zip(revisions, rev_results, strict=True))[WORKERS] == "applied"
    assert dup_results.count("applied") == 1 and dup_results.count("retry") == WORKERS - 1
