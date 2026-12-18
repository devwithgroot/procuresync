"""Deterministic payment-term extraction.

A line supports a payment term only if the WHOLE line is exactly:

    Payment terms: net N days.

where N is a positive integer without leading zeros. Anything else in an
excerpt ("Payment terms will be confirmed later", "10 days ago", ...) is
ordinary document content and is ignored.
"""

import re
from dataclasses import dataclass

PAYMENT_TERMS_LINE = re.compile(r"Payment terms: net ([1-9][0-9]*) days\.")


@dataclass(frozen=True)
class TermLine:
    net_days: int
    line: str


def extract_payment_terms(excerpt: str) -> list[TermLine]:
    """Return every supporting line in the excerpt, in document order."""
    found = []
    for line in excerpt.splitlines():
        match = PAYMENT_TERMS_LINE.fullmatch(line)
        if match:
            found.append(TermLine(net_days=int(match.group(1)), line=line))
    return found
