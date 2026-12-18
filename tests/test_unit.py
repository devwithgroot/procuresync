"""Pure unit tests: evidence extraction, request validation, token config."""

import pytest
from pydantic import ValidationError

from app.auth import IDENTITIES, find_identity, load_token_map
from app.evidence import extract_payment_terms
from app.schemas import AnswerIn, EventIn
from tests.conftest import upsert, withdraw

pytestmark = pytest.mark.unit


# ----------------------------------------------------------------- evidence extraction


def test_extracts_exact_line():
    terms = extract_payment_terms("Alder purchase schedule.\nPayment terms: net 30 days.")
    assert [(t.net_days, t.line) for t in terms] == [(30, "Payment terms: net 30 days.")]


def test_handles_crlf_line_endings():
    terms = extract_payment_terms("Header\r\nPayment terms: net 45 days.\r\n")
    assert [t.net_days for t in terms] == [45]


@pytest.mark.parametrize(
    "excerpt",
    [
        "A review was requested 10 days ago. Payment terms will be confirmed later.",
        "Payment terms: net 0 days.",  # not positive
        "Payment terms: net -5 days.",
        "Payment terms: net 030 days.",  # leading zero
        "Payment terms: net 30 days",  # missing full stop
        "Payment terms: net thirty days.",
        "payment terms: net 30 days.",  # wrong case
        "Note - Payment terms: net 30 days.",  # not the whole line
        "Payment terms: net 30 days. Subject to review.",
        " Payment terms: net 30 days.",
        "Payment terms: net 30 days or 60 days.",
        "Payment terms: net 3.5 days.",
        "",
    ],
)
def test_rejects_invalid_lines(excerpt):
    assert extract_payment_terms(excerpt) == []


def test_multiple_lines_in_one_excerpt_are_all_returned():
    terms = extract_payment_terms("Payment terms: net 30 days.\nx\nPayment terms: net 60 days.")
    assert [t.net_days for t in terms] == [30, 60]


# ----------------------------------------------------------------- event validation


def test_valid_upsert_and_withdraw():
    EventIn(**upsert("e1", "d1", 1))
    EventIn(**withdraw("e2", "d1", 2))


@pytest.mark.parametrize(
    "mutation",
    [
        {"event_id": ""},
        {"event_id": "   "},
        {"document_id": ""},
        {"revision": 0},
        {"revision": -1},
        {"revision": "2"},  # strict: no string coercion
        {"revision": 1.5},
        {"revision": True},
        {"operation": "delete"},
        {"visibility": "public"},
        {"supplier": None},
        {"excerpt": ""},
        {"company_id": "birch"},  # unknown field / tenant spoofing
        {"event_id": "a\x00b"},
    ],
)
def test_invalid_upserts_rejected(mutation):
    with pytest.raises(ValidationError):
        EventIn(**{**upsert("e1", "d1", 1), **mutation})


@pytest.mark.parametrize("field", ["supplier", "visibility", "excerpt"])
def test_upsert_requires_business_fields(field):
    body = upsert("e1", "d1", 1)
    del body[field]
    with pytest.raises(ValidationError):
        EventIn(**body)


@pytest.mark.parametrize(
    "extra", [{"supplier": "Kite"}, {"visibility": "finance"}, {"excerpt": "x"}, {"supplier": None}]
)
def test_withdraw_must_omit_upsert_fields(extra):
    with pytest.raises(ValidationError):
        EventIn(**{**withdraw("e1", "d1", 2), **extra})


def test_payload_is_exactly_what_was_sent():
    assert EventIn(**withdraw("e1", "d1", 2)).payload() == withdraw("e1", "d1", 2)


def test_answer_request_validation():
    AnswerIn(supplier="Kite Bearings", question="What are the payment terms?")
    with pytest.raises(ValidationError):
        AnswerIn(supplier="  ", question="What are the payment terms?")
    with pytest.raises(ValidationError):
        AnswerIn(supplier="Kite", question="x", company_id="birch")


# ----------------------------------------------------------------- token configuration


def test_token_map_maps_every_identity(monkeypatch):
    token_map = load_token_map()  # conftest set six random tokens
    assert {i.name for i in token_map.values()} == set(IDENTITIES)
    some_token = next(iter(token_map))
    assert find_identity(token_map, some_token) == token_map[some_token]
    assert find_identity(token_map, "wrong") is None


def test_token_map_rejects_missing_or_short_tokens(monkeypatch):
    monkeypatch.setenv("TOKEN_ALDER_FEED", "short")
    with pytest.raises(RuntimeError):
        load_token_map()
    monkeypatch.delenv("TOKEN_ALDER_FEED")
    with pytest.raises(RuntimeError):
        load_token_map()
