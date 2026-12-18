"""Request and response models (Pydantic v2, strict).

Strict mode means no type coercion: "3" is not a revision, true is not 1.
extra="forbid" rejects unknown fields, including any attempt to send a company.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

UPSERT_ONLY_FIELDS = ("supplier", "visibility", "excerpt")


def _no_nul_and_not_blank(value: str | None) -> str | None:
    if value is None:
        return value
    if "\x00" in value:  # PostgreSQL text/jsonb cannot store NUL characters
        raise ValueError("must not contain NUL characters")
    if not value.strip():
        raise ValueError("must not be blank")
    return value


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    event_id: str = Field(min_length=1, max_length=200)
    document_id: str = Field(min_length=1, max_length=200)
    revision: int = Field(gt=0, le=2_147_483_647)  # fits PostgreSQL integer
    operation: Literal["upsert", "withdraw"]
    supplier: str | None = Field(default=None, min_length=1, max_length=200)
    visibility: Literal["operations", "finance"] | None = None
    excerpt: str | None = Field(default=None, min_length=1, max_length=100_000)

    _check_text = field_validator("event_id", "document_id", "supplier", "excerpt")(
        _no_nul_and_not_blank
    )

    @model_validator(mode="after")
    def check_fields_for_operation(self) -> "EventIn":
        sent = self.model_fields_set
        if self.operation == "upsert":
            missing = [f for f in UPSERT_ONLY_FIELDS if getattr(self, f) is None]
            if missing:
                raise ValueError(f"upsert requires fields: {', '.join(missing)}")
        else:
            # "Omit these three fields on withdraw" - even an explicit null is rejected.
            present = [f for f in UPSERT_ONLY_FIELDS if f in sent]
            if present:
                raise ValueError(f"withdraw must omit fields: {', '.join(present)}")
        return self

    def payload(self) -> dict:
        """The event exactly as the client sent it (used for retry comparison)."""
        return self.model_dump(exclude_unset=True)

    def business_fields(self) -> dict:
        return {
            "operation": self.operation,
            "supplier": self.supplier,
            "visibility": self.visibility,
            "excerpt": self.excerpt,
        }


class EventOut(BaseModel):
    status: Literal["applied", "stale", "retry", "duplicate_revision"]
    event_id: str
    document_id: str
    revision: int


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    supplier: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=500)

    _check_supplier = field_validator("supplier")(_no_nul_and_not_blank)


class Citation(BaseModel):
    document_id: str
    revision: int
    line: str


class AnswerOut(BaseModel):
    status: Literal["answered", "insufficient_evidence", "conflicting_evidence"]
    net_days: int | None
    citations: list[Citation]
