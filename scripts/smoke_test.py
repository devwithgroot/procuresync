"""Read-only smoke test for a running (local or hosted) deployment.

    python scripts/smoke_test.py
    python scripts/smoke_test.py --base-url https://x.onrender.com --output evidence/smoke.txt

Checks:
  * GET /ready returns 200 (proves the app can query its database and schema)
  * authentication: no token -> 401, reader posting events -> 403,
    feed asking questions -> 403
  * the nine expected question-answering results after the fixture replay

It never writes data, so it is safe to run against the deployed pilot.
Exits 1 if any check fails. Tokens are never printed.
"""

import argparse
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from envfile import load_env_file  # noqa: E402

QUESTION = "What are the payment terms?"

# (reader identity, supplier, expected status, expected net_days, expected cited documents)
SCENARIOS = [
    ("alder_operations", "Kite Bearings", "answered", 30, ["terms-02"]),
    ("alder_finance", "Kite Bearings", "conflicting_evidence", None, ["terms-01", "terms-02"]),
    ("birch_operations", "Kite Bearings", "answered", 90, ["terms-01"]),
    ("birch_finance", "Kite Bearings", "answered", 90, ["terms-01"]),
    ("alder_operations", "Finch Metals", "insufficient_evidence", None, []),
    ("alder_operations", "Cedar Components", "insufficient_evidence", None, []),
    ("alder_operations", "Wren Plastics", "insufficient_evidence", None, []),
    ("alder_finance", "Wren Plastics", "answered", 75, ["terms-05"]),
    ("birch_finance", "Wren Plastics", "insufficient_evidence", None, []),
]


def token(identity: str) -> str:
    # strip(): a CRLF env file would otherwise leave "\r" in the header
    value = os.environ.get(f"TOKEN_{identity.upper()}", "").strip()
    if not value:
        raise SystemExit(f"missing TOKEN_{identity.upper()} in environment")
    return value


def main() -> int:
    load_env_file()
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://localhost:8000"))
    parser.add_argument("--output")
    args = parser.parse_args()

    report: list[str] = []
    failures = 0

    def check(name: str, ok: bool, detail: str) -> None:
        nonlocal failures
        failures += 0 if ok else 1
        line = f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}"
        print(line)
        report.append(line)

    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        r = client.get("/ready")
        check("ready", r.status_code == 200, f"HTTP {r.status_code} {r.text}")

        r = client.post("/answers", json={"supplier": "Kite Bearings", "question": QUESTION})
        check("no token -> 401", r.status_code == 401, f"HTTP {r.status_code}")

        r = client.post(
            "/events",
            json={"event_id": "x", "document_id": "x", "revision": 1, "operation": "withdraw"},
            headers={"Authorization": f"Bearer {token('alder_finance')}"},
        )
        check("reader cannot ingest -> 403", r.status_code == 403, f"HTTP {r.status_code}")

        r = client.post(
            "/answers",
            json={"supplier": "Kite Bearings", "question": QUESTION},
            headers={"Authorization": f"Bearer {token('alder_feed')}"},
        )
        check("feed cannot ask -> 403", r.status_code == 403, f"HTTP {r.status_code}")

        for identity, supplier, want_status, want_days, want_docs in SCENARIOS:
            r = client.post(
                "/answers",
                json={"supplier": supplier, "question": QUESTION},
                headers={"Authorization": f"Bearer {token(identity)}"},
            )
            body = r.json() if r.status_code == 200 else {}
            docs = sorted({c["document_id"] for c in body.get("citations", [])})
            ok = (
                r.status_code == 200
                and body.get("status") == want_status
                and body.get("net_days") == want_days
                and docs == want_docs
            )
            cites = "; ".join(
                f"{c['document_id']} r{c['revision']} '{c['line']}'"
                for c in body.get("citations", [])
            )
            check(
                f"{identity} / {supplier}",
                ok,
                f"status={body.get('status')} net_days={body.get('net_days')} citations=[{cites}]",
            )

    summary = f"smoke test: {'ALL PASSED' if failures == 0 else f'{failures} FAILED'}"
    print(summary)
    report.append(summary)
    if args.output:
        Path(args.output).write_text("\n".join(report) + "\n", encoding="utf-8")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
