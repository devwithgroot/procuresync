#!/usr/bin/env bash
# Runs the same steps as .github/workflows/ci.yml on this machine, for use
# when the workflow is not run on GitHub. Needs Docker and the .venv from README §7.
#   bash scripts/ci_local.sh 2>&1 | tee evidence/ci_local_run.txt
set -euo pipefail
cd "$(dirname "$0")/.."

PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
export TEST_DATABASE_URL=postgresql://procuresync:procuresync@localhost:5433/procuresync_test
export DATABASE_URL=$TEST_DATABASE_URL

step() { echo; echo "=== $* ==="; }

step "1. Dependencies (pinned)";      "$PY" -m pip install -q -r requirements-dev.txt && echo ok
step "2. Lint";                       "$PY" -m ruff check . && "$PY" -m ruff format --check .
step "3. PostgreSQL service";         docker compose up -d --wait db
step "4. Migrations";                 "$PY" -m app.migrate && "$PY" -m app.migrate --status
step "5. Unit tests";                 "$PY" -m pytest -q -m unit
step "6. Integration tests";          "$PY" -m pytest -q -m integration
step "7. Real concurrency tests";     "$PY" -m pytest -q -s -m concurrency
step "8. Docker build + end-to-end"
docker build -q -t procuresync:ci .
docker compose down -v
[ -f .env ] || "$PY" scripts/generate_tokens.py
docker compose up -d --build --wait
"$PY" scripts/replay_fixture.py --check
"$PY" scripts/smoke_test.py

echo; echo "=== LOCAL CI RUN PASSED ==="
