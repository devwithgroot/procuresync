"""POST /events against real PostgreSQL: revisions, retries, conflicts, withdrawals."""

import json

import pytest

from tests.conftest import auth, counts, current, upsert, withdraw

pytestmark = pytest.mark.integration


def post(client, body, identity="alder_feed"):
    return client.post("/events", json=body, headers=auth(identity))


def test_initial_upsert_is_applied(client, db):
    r = post(client, upsert("e1", "doc", 1))
    assert r.status_code == 200
    assert r.json() == {"status": "applied", "event_id": "e1", "document_id": "doc", "revision": 1}
    assert current(db, "alder", "doc") == (1, False)


def test_higher_revision_replaces_and_older_is_stale(client, db):
    assert post(client, upsert("e1", "doc", 1)).json()["status"] == "applied"
    assert post(client, upsert("e3", "doc", 3)).json()["status"] == "applied"
    assert post(client, upsert("e2", "doc", 2)).json()["status"] == "stale"
    assert current(db, "alder", "doc") == (3, False)
    # The stale revision is still kept in history.
    assert counts(db) == {"events": 3, "revisions": 3, "current": 1, "withdrawn": 0}


def test_retry_returns_retry_and_writes_nothing(client, db):
    post(client, upsert("e1", "doc", 1))
    before = counts(db)
    r = post(client, upsert("e1", "doc", 1))
    assert r.status_code == 200 and r.json()["status"] == "retry"
    assert counts(db) == before


def test_retry_ignores_json_key_order(client, db):
    body = upsert("e1", "doc", 1)
    post(client, body)
    reordered = json.dumps(dict(reversed(list(body.items()))))
    r = client.post(
        "/events",
        content=reordered,
        headers={**auth("alder_feed"), "Content-Type": "application/json"},
    )
    assert r.json()["status"] == "retry"


def test_retry_of_stale_event_is_still_retry(client, db):
    post(client, upsert("e2", "doc", 2))
    assert post(client, upsert("e1", "doc", 1)).json()["status"] == "stale"
    assert post(client, upsert("e1", "doc", 1)).json()["status"] == "retry"


def test_same_event_id_with_changed_contents_is_409(client, db):
    post(client, upsert("e1", "doc", 1))
    before = counts(db)
    r = post(client, upsert("e1", "doc", 1, excerpt="Changed.\nPayment terms: net 99 days."))
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "event_id_conflict"
    assert "99" not in r.text  # never echoes document content
    assert counts(db) == before


def test_new_event_id_same_revision_same_fields_is_duplicate_revision(client, db):
    post(client, upsert("e1", "doc", 1))
    r = post(client, upsert("e2", "doc", 1))
    assert r.json()["status"] == "duplicate_revision"
    assert counts(db) == {"events": 2, "revisions": 1, "current": 1, "withdrawn": 0}


def test_new_event_id_same_revision_different_fields_is_409(client, db):
    post(client, upsert("e1", "doc", 1))
    r = post(client, upsert("e2", "doc", 1, visibility="finance"))
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "revision_conflict"
    assert counts(db)["events"] == 1


def test_conflict_detected_even_when_revision_is_stale(client, db):
    post(client, upsert("e1", "doc", 3))
    assert post(client, upsert("e2", "doc", 2)).json()["status"] == "stale"
    r = post(client, upsert("e3", "doc", 2, excerpt="Other.\nPayment terms: net 61 days."))
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "revision_conflict"
    assert current(db, "alder", "doc") == (3, False)


def test_withdraw_then_stale_upsert_cannot_restore(client, db):
    assert post(client, upsert("e1", "doc", 1)).json()["status"] == "applied"
    assert post(client, withdraw("e2", "doc", 4)).json()["status"] == "applied"
    assert post(client, upsert("e3", "doc", 3)).json()["status"] == "stale"
    assert current(db, "alder", "doc") == (4, True)


def test_withdraw_of_unknown_document_leaves_tombstone(client, db):
    assert post(client, withdraw("e1", "doc", 4)).json()["status"] == "applied"
    assert post(client, upsert("e2", "doc", 3)).json()["status"] == "stale"
    assert current(db, "alder", "doc") == (4, True)


def test_higher_upsert_restores_withdrawn_document(client, db):
    post(client, upsert("e1", "doc", 1))
    post(client, withdraw("e2", "doc", 2))
    assert post(client, upsert("e3", "doc", 3)).json()["status"] == "applied"
    assert current(db, "alder", "doc") == (3, False)


def test_companies_are_isolated_for_identical_ids(client, db):
    assert post(client, upsert("e1", "doc", 1), "alder_feed").json()["status"] == "applied"
    # Same event_id + document_id in another company is a new event, not a retry or conflict.
    r = post(client, upsert("e1", "doc", 1, excerpt="Birch.\nPayment terms: net 90 days."),
             "birch_feed")  # fmt: skip
    assert r.json()["status"] == "applied"
    assert current(db, "alder", "doc") == (1, False)
    assert current(db, "birch", "doc") == (1, False)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"event_id": "e1"},
        {**withdraw("e1", "doc", 1), "supplier": "Kite"},
        {**upsert("e1", "doc", 1), "company_id": "birch"},
        {**upsert("e1", "doc", 1), "revision": 0},
        {**upsert("e1", "doc", 1), "visibility": "everyone"},
    ],
)
def test_malformed_events_return_422_and_change_nothing(client, db, body):
    r = post(client, body)
    assert r.status_code == 422
    assert counts(db) == {"events": 0, "revisions": 0, "current": 0, "withdrawn": 0}


def test_invalid_json_returns_422(client, db):
    r = client.post(
        "/events",
        content="{not json",
        headers={**auth("alder_feed"), "Content-Type": "application/json"},
    )
    assert r.status_code == 422


def test_validation_errors_do_not_echo_submitted_values(client, db):
    body = {**upsert("e1", "doc", 1), "visibility": "SECRET-VALUE-123"}
    r = post(client, body)
    assert r.status_code == 422
    assert "SECRET-VALUE-123" not in r.text


def test_failure_mid_transaction_rolls_back_and_retry_succeeds(db, monkeypatch):
    """Simulate a crash after the revision and current pointer are written but before
    the event row: nothing may persist, and the client's retry must then apply."""
    from fastapi.testclient import TestClient

    import app.ingest
    from app.main import app as fastapi_app

    def boom(*args, **kwargs):
        raise RuntimeError("simulated database failure")

    with TestClient(fastapi_app, raise_server_exceptions=False) as client:
        monkeypatch.setattr(app.ingest, "_insert_event", boom)
        r = post(client, upsert("e1", "doc", 1))
        assert r.status_code == 500
        assert r.json()["detail"]["error"] == "internal_error"
        assert counts(db) == {"events": 0, "revisions": 0, "current": 0, "withdrawn": 0}

        monkeypatch.undo()
        r = post(client, upsert("e1", "doc", 1))
        assert r.status_code == 200 and r.json()["status"] == "applied"
        assert counts(db) == {"events": 1, "revisions": 1, "current": 1, "withdrawn": 0}
