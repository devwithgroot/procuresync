"""Replay events.jsonl against a running service, one line per request.

    python scripts/replay_fixture.py                        # BASE_URL from env/.env
    python scripts/replay_fixture.py --base-url https://x.onrender.com --check
    python scripts/replay_fixture.py --output evidence/replay_local.txt --check

Each line is {"feed": "<label>", "event": {...}}. Only the event object is sent,
using the bearer token of that feed (env var TOKEN_<FEED>). Expected conflicts
do not stop the replay. Output contains no tokens and no document excerpts.

--check compares against the expected fresh-database results and exits 1 on
any mismatch. --check-rerun expects the results for a database that already
holds the fixture (11 x retry + the same 409), which is also correct behaviour.
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from envfile import load_env_file  # noqa: E402

EXPECTED_FRESH = [
    "applied",
    "applied",
    "applied",
    "stale",
    "retry",
    "duplicate_revision",
    "applied",
    "applied",
    "stale",
    "applied",
    "applied",
    "HTTP 409",
]
# Every accepted event comes back as a retry; the conflicting last line is still a 409.
EXPECTED_RERUN = ["retry"] * 11 + ["HTTP 409"]


def outcome(response: httpx.Response) -> str:
    if response.status_code == 200:
        return response.json()["status"]
    return f"HTTP {response.status_code}"


def main() -> int:
    load_env_file()
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://localhost:8000"))
    parser.add_argument("--fixture", default="events.jsonl")
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--check", action="store_true", help="expect fresh-database results")
    checks.add_argument(
        "--check-rerun", action="store_true", help="expect results when already ingested"
    )
    parser.add_argument("--output", help="also write the report to this file")
    args = parser.parse_args()

    report: list[str] = []

    def emit(text: str) -> None:
        print(text)
        report.append(text)

    results: list[str] = []
    emit(f"replaying {args.fixture} against {args.base_url}")
    emit(f"{'#':>2}  {'feed':<11} {'event_id':<8} {'document':<9} {'rev':>3}  result")
    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        lines = Path(args.fixture).read_text(encoding="utf-8").splitlines()
        for number, raw in enumerate((ln for ln in lines if ln.strip()), start=1):
            record = json.loads(raw)
            feed, event = record["feed"], record["event"]
            # strip(): a CRLF env file would otherwise leave "\r" in the header
            token = os.environ.get(f"TOKEN_{feed.upper()}", "").strip()
            if not token:
                emit(f"missing TOKEN_{feed.upper()} in environment")
                return 2
            response = client.post(
                "/events", json=event, headers={"Authorization": f"Bearer {token}"}
            )
            result = outcome(response)
            if response.status_code == 409:
                result += f" ({response.json()['detail']['error']})"
            results.append(result)
            emit(
                f"{number:>2}  {feed:<11} {event['event_id']:<8} {event['document_id']:<9} "
                f"{event['revision']:>3}  {result}"
            )

    simple = [r.split(" (")[0] for r in results]
    counts = Counter(simple)
    emit("summary: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))

    exit_code = 0
    expected, label = None, ""
    if args.check:
        expected, label = EXPECTED_FRESH, "fresh-database"
    elif args.check_rerun:
        expected, label = EXPECTED_RERUN, "already-ingested (re-run)"
    if expected is not None:
        if simple == expected:
            emit(f"CHECK PASSED: all 12 responses match the expected {label} results")
        else:
            emit("CHECK FAILED")
            for i, (got, want) in enumerate(zip(simple, expected, strict=False), 1):
                if got != want:
                    emit(f"  line {i}: expected {want}, got {got}")
            exit_code = 1

    if args.output:
        Path(args.output).write_text("\n".join(report) + "\n", encoding="utf-8")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
