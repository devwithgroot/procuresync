"""POST /answers and authentication/authorization against real PostgreSQL."""

import pytest

from tests.conftest import QUESTION, auth, upsert, withdraw

pytestmark = pytest.mark.integration


def feed(client, body, identity="alder_feed"):
    r = client.post("/events", json=body, headers=auth(identity))
    assert r.status_code == 200, r.text
    return r.json()["status"]


def ask(client, identity, supplier="Kite Bearings", question=QUESTION):
    return client.post(
        "/answers", json={"supplier": supplier, "question": question}, headers=auth(identity)
    )


def terms(n):
    return f"Schedule.\nPayment terms: net {n} days."


# ----------------------------------------------------------------- authentication / roles


def test_missing_token_is_401(client):
    r = client.post("/answers", json={"supplier": "Kite Bearings", "question": QUESTION})
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_wrong_token_is_401(client):
    r = client.post(
        "/events",
        json=withdraw("e1", "d", 1),
        headers={"Authorization": "Bearer not-a-real-token-xxxxxxxxxxxx"},
    )
    assert r.status_code == 401


def test_non_bearer_scheme_is_401(client):
    r = client.post("/events", json=withdraw("e1", "d", 1), headers={"Authorization": "Basic x"})
    assert r.status_code == 401


def test_unauthenticated_malformed_request_is_401_not_422(client):
    assert client.post("/events", json={"junk": 1}).status_code == 401


@pytest.mark.parametrize("reader", ["alder_operations", "alder_finance", "birch_finance"])
def test_readers_cannot_ingest(client, db, reader):
    r = client.post("/events", json=upsert("e1", "d", 1), headers=auth(reader))
    assert r.status_code == 403
    assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 0


def test_feed_cannot_ask_questions(client):
    assert ask(client, "alder_feed").status_code == 403


# ----------------------------------------------------------------- questions


@pytest.mark.parametrize(
    "question",
    [
        "What are the payment terms?",
        "  WHAT ARE THE PAYMENT TERMS?  ",
        "what are the payment terms?",
    ],
)
def test_literal_question_case_and_whitespace_insensitive(client, question):
    feed(client, upsert("e1", "d1", 1, excerpt=terms(30)))
    r = ask(client, "alder_operations", question=question)
    assert r.json()["status"] == "answered"


@pytest.mark.parametrize("question", ["What is the price?", "What are the payment terms", ""])
def test_unsupported_question_is_rejected(client, question):
    r = ask(client, "alder_operations", question=question)
    assert r.status_code in (400, 422)
    if question:
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "unsupported_question"


def test_supplier_match_is_trimmed_and_case_insensitive_but_exact(client):
    feed(client, upsert("e1", "d1", 1, supplier="Kite Bearings", excerpt=terms(30)))
    assert ask(client, "alder_operations", supplier="  kite BEARINGS ").json()["net_days"] == 30
    assert ask(client, "alder_operations", supplier="Kite").json()["status"] == (
        "insufficient_evidence"
    )
    assert ask(client, "alder_operations", supplier="Kite Bearings Ltd").json()["status"] == (
        "insufficient_evidence"
    )


# ----------------------------------------------------------------- outcomes


def test_answered_with_citation(client):
    feed(client, upsert("e1", "d1", 2, excerpt="Intro line.\nPayment terms: net 30 days."))
    assert ask(client, "alder_operations").json() == {
        "status": "answered",
        "net_days": 30,
        "citations": [{"document_id": "d1", "revision": 2, "line": "Payment terms: net 30 days."}],
    }


def test_agreeing_documents_answer_with_all_citations(client):
    feed(client, upsert("e1", "d1", 1, excerpt=terms(30)))
    feed(client, upsert("e2", "d2", 1, excerpt=terms(30)))
    body = ask(client, "alder_operations").json()
    assert body["status"] == "answered" and body["net_days"] == 30
    assert [c["document_id"] for c in body["citations"]] == ["d1", "d2"]


def test_disagreeing_documents_are_conflicting_without_value(client):
    feed(client, upsert("e1", "d1", 1, excerpt=terms(30)))
    feed(client, upsert("e2", "d2", 5, excerpt=terms(45)))
    body = ask(client, "alder_operations").json()
    assert body["status"] == "conflicting_evidence"
    assert body["net_days"] is None
    assert {(c["document_id"], c["line"]) for c in body["citations"]} == {
        ("d1", "Payment terms: net 30 days."),
        ("d2", "Payment terms: net 45 days."),
    }


def test_newer_revision_of_other_document_does_not_overrule(client):
    # d2 has a much higher revision number, but it is a different document.
    feed(client, upsert("e1", "d1", 1, excerpt=terms(30)))
    feed(client, upsert("e2", "d2", 99, excerpt=terms(45)))
    assert ask(client, "alder_operations").json()["status"] == "conflicting_evidence"


def test_newer_revision_replaces_own_document(client):
    feed(client, upsert("e1", "d1", 1, excerpt=terms(30)))
    feed(client, upsert("e2", "d1", 2, excerpt=terms(60)))
    body = ask(client, "alder_operations").json()
    assert body["net_days"] == 60
    assert body["citations"] == [
        {"document_id": "d1", "revision": 2, "line": "Payment terms: net 60 days."}
    ]


def test_invalid_payment_lines_give_insufficient_evidence(client):
    feed(client, upsert("e1", "d1", 1, excerpt="Review requested 10 days ago. Terms later."))
    feed(client, upsert("e2", "d2", 1, excerpt="Payment terms: net 0 days."))
    assert ask(client, "alder_operations").json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }


def test_withdrawn_document_contributes_nothing(client):
    feed(client, upsert("e1", "d1", 1, excerpt=terms(30)))
    feed(client, withdraw("e2", "d1", 2))
    assert ask(client, "alder_finance").json()["status"] == "insufficient_evidence"


def test_restricted_latest_revision_has_no_fallback_for_operations(client):
    # r1 is visible to operations, but the LATEST revision r2 is finance-only.
    feed(client, upsert("e1", "d1", 1, visibility="operations", excerpt=terms(30)))
    feed(client, upsert("e2", "d1", 2, visibility="finance", excerpt=terms(45)))
    ops = ask(client, "alder_operations")
    assert ops.json() == {"status": "insufficient_evidence", "net_days": None, "citations": []}
    assert "45" not in ops.text and "30" not in ops.text
    fin = ask(client, "alder_finance").json()
    assert fin["net_days"] == 45 and fin["citations"][0]["revision"] == 2


def test_absent_and_inaccessible_supplier_look_identical(client):
    feed(client, upsert("e1", "d1", 1, supplier="Wren Plastics", visibility="finance",
                        excerpt=terms(75)))  # fmt: skip
    hidden = ask(client, "alder_operations", supplier="Wren Plastics")
    absent = ask(client, "alder_operations", supplier="No Such Supplier")
    assert hidden.status_code == absent.status_code == 200
    assert hidden.json() == absent.json()


def test_other_company_records_are_never_returned(client):
    feed(client, upsert("e1", "d1", 1, excerpt="Birch only.\nPayment terms: net 90 days."),
         "birch_feed")  # fmt: skip
    for reader in ("alder_operations", "alder_finance"):
        r = ask(client, reader)
        assert r.json()["status"] == "insufficient_evidence"
        assert "90" not in r.text
    assert ask(client, "birch_operations").json()["net_days"] == 90


def test_ready_reports_schema_version(client):
    r = client.get("/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "ready"
    assert r.json()["schema_version"] == "002"
