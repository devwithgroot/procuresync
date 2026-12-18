"""Replay the supplied events.jsonl through the API and check every expected result."""

import json
from pathlib import Path

import pytest

from tests.conftest import QUESTION, auth, counts

pytestmark = pytest.mark.integration

FIXTURE = Path(__file__).resolve().parent.parent / "events.jsonl"

EXPECTED = [
    "applied", "applied", "applied", "stale", "retry", "duplicate_revision",
    "applied", "applied", "stale", "applied", "applied", "HTTP 409",
]  # fmt: skip

ANSWERS = [
    ("alder_operations", "Kite Bearings", "answered", 30),
    ("alder_finance", "Kite Bearings", "conflicting_evidence", None),
    ("birch_operations", "Kite Bearings", "answered", 90),
    ("birch_finance", "Kite Bearings", "answered", 90),
    ("alder_operations", "Finch Metals", "insufficient_evidence", None),
    ("alder_operations", "Cedar Components", "insufficient_evidence", None),
    ("alder_operations", "Wren Plastics", "insufficient_evidence", None),
    ("alder_finance", "Wren Plastics", "answered", 75),
    ("birch_finance", "Wren Plastics", "insufficient_evidence", None),
]


def replay(client) -> list[str]:
    results = []
    for raw in FIXTURE.read_text(encoding="utf-8").splitlines():
        record = json.loads(raw)
        r = client.post("/events", json=record["event"], headers=auth(record["feed"]))
        results.append(r.json()["status"] if r.status_code == 200 else f"HTTP {r.status_code}")
    return results


def test_fixture_replay_matches_expected_statuses_and_state(client, db):
    assert replay(client) == EXPECTED
    assert counts(db) == {"events": 10, "revisions": 9, "current": 6, "withdrawn": 1}


def test_second_replay_is_all_retries_plus_conflict(client, db):
    replay(client)
    assert replay(client) == ["retry"] * 11 + ["HTTP 409"]
    assert counts(db) == {"events": 10, "revisions": 9, "current": 6, "withdrawn": 1}


@pytest.mark.parametrize(("reader", "supplier", "status", "net_days"), ANSWERS)
def test_expected_answers_after_replay(client, db, reader, supplier, status, net_days):
    replay(client)
    r = client.post(
        "/answers", json={"supplier": supplier, "question": QUESTION}, headers=auth(reader)
    )
    body = r.json()
    assert (body["status"], body["net_days"]) == (status, net_days)


def test_alder_finance_conflict_cites_both_documents(client, db):
    replay(client)
    r = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": QUESTION},
        headers=auth("alder_finance"),
    )
    assert r.json()["citations"] == [
        {"document_id": "terms-01", "revision": 3, "line": "Payment terms: net 45 days."},
        {"document_id": "terms-02", "revision": 1, "line": "Payment terms: net 30 days."},
    ]
