# ProcureSync: supplier payment terms with evidence

A small, deterministic Python service for a manufacturer's procurement pilot.
It ingests a messy supplier-document feed, keeps the correct current state of
every document, and answers **"What are the payment terms?"** for a supplier,
citing the exact supporting line. When the evidence is missing, restricted or
contradictory, it refuses to pick an answer.

There is no AI model in the request path. This is a plain backend: FastAPI, PostgreSQL and regular expressions.

---

## 1. Customer problem

Procurement staff need the *current* payment terms for a supplier, and they need to see
where the answer came from. The upstream feed is unreliable:

| Feed problem | How the service handles it |
| --- | --- |
| Duplicate events / repeated requests | Same `event_id` + same payload → `retry`, nothing re-applied |
| Out-of-order revisions | Highest `revision` wins; older ones are stored as `stale` |
| Conflicting revisions | Same revision, different content → `409`, even if that revision is already stale |
| Withdrawals | Highest-revision withdrawal leaves a tombstone; older upserts can't revive it |
| Two companies, same supplier names / IDs | Every key is scoped by `company_id`, which comes from the credential |
| Finance-only documents | Operations readers never see them. There is no fallback to an older revision. |

## 2. Architecture

```
            Bearer token                      one transaction per event
 feed  ──► POST /events ──► auth (feed) ──► ingest.py ──► PostgreSQL
                                             │  1. lock company row (FOR UPDATE)
                                             │  2. event_id seen?  retry / 409
                                             │  3. revision seen?  duplicate / 409
                                             │  4. insert revision, advance pointer if higher
                                             │  5. insert event (applied | stale)
 reader ─► POST /answers ─► auth (reader) ─► answers.py ──► current docs of MY company,
                                             │              visible to MY role, not withdrawn
                                             └► evidence.py (full-line regex) → answer + citations
 ops    ─► GET /ready ──► DB reachable + schema version ≥ code's latest migration
```

## 3. Project structure

```
app/
  main.py        FastAPI app, routes, error handlers, sanitized JSON logging, /ready
  config.py      environment-based settings
  auth.py        identities, token → (company, role), 401/403 dependencies
  db.py          psycopg connection pool (READ COMMITTED, no prepared statements)
  schemas.py     strict Pydantic request/response models
  ingest.py      event ingestion transaction (the core logic)
  answers.py     question answering
  evidence.py    "Payment terms: net N days." extraction
  migrate.py     versioned SQL migration runner
migrations/      001_initial_schema.sql, 002_events_document_index.sql
scripts/
  generate_tokens.py     create .env with random demo tokens
  replay_fixture.py      replay events.jsonl over HTTP (--check verifies expected results)
  smoke_test.py          read-only checks: /ready, auth, the nine expected answers
  migration_rehearsal.py fingerprint data → migrate → verify unchanged
  start.sh               container entrypoint
tests/           unit, integration, real-concurrency tests (pytest + httpx)
docs/            OPERATIONS.md, DEPLOYMENT.md, REQUIREMENTS_CHECKLIST.md, SUBMISSION.md
evidence/        captured outputs (sanitized)
Dockerfile, docker-compose.yml, render.yaml, .github/workflows/ci.yml
```

## 4. Technology stack

Python 3.11 · FastAPI 0.168.3 · Pydantic 2.14.4 · Uvicorn 0.58.0 · psycopg 3.3.10 +
psycopg-pool 3.3.4 · PostgreSQL 17 (local) / Neon (deployed) · pytest 9.2.0 · httpx 0.29.0 ·
ruff 0.17.8 · Docker / Compose · GitHub Actions · Render. All versions are pinned in
`requirements*.txt`.

## 5. Database design

| Table | Key | Purpose |
| --- | --- | --- |
| `companies` | `company_id` | Tenants (`alder`, `birch`). Its row is the **lock target** for ingestion. |
| `document_revisions` | `(company_id, document_id, revision)` | Every distinct revision ever seen, **including stale ones**, so a conflicting re-send of an old revision is detected. CHECK: upsert has supplier/visibility/excerpt, withdraw has none. |
| `events` | `(company_id, event_id)` | Every accepted event with its `jsonb` payload and status. `jsonb` equality ignores key order, which is how a retry is recognised. FK → `document_revisions`. |
| `current_documents` | `(company_id, document_id)` | Points to the highest revision; `is_withdrawn` is the tombstone. FK → `document_revisions`. |
| `schema_migrations` | `version` | Applied migrations. |

Retries and 409s are **not** stored. After the fixture: 10 events, 9 revisions, 6 current
documents (1 withdrawn).

## 6. Authentication and roles

Six identities are defined in `app/auth.py`. Only the token **values** are secret. They come
from the environment variables `TOKEN_<IDENTITY>` and are compared in constant time.

| Identity | Company | `/events` | `/answers` | Sees visibility |
| --- | --- | --- | --- | --- |
| `alder_feed`, `birch_feed` | own | ✅ | 403 | n/a |
| `alder_operations`, `birch_operations` | own | 403 | ✅ | `operations` |
| `alder_finance`, `birch_finance` | own | 403 | ✅ | `operations`, `finance` |

Missing or unknown token → `401`. Wrong role → `403`. The request body has no company field, and
unknown fields are rejected with `422`, so a client cannot choose its tenant.

## 7. Local setup (from a clean checkout)

Requirements: Docker, Python 3.11.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/generate_tokens.py           # writes .env (git-ignored) with random tokens
docker compose up -d --build --wait         # Postgres :5433 + app :8000, migrations run on start
curl http://localhost:8000/ready
```

## 8. Environment variables

| Variable | Used by | Notes |
| --- | --- | --- |
| `DATABASE_URL` | app | Neon **pooled** URL in production |
| `MIGRATION_DATABASE_URL` | `app.migrate` | Neon **direct** URL; falls back to `DATABASE_URL` |
| `RUN_MIGRATIONS` | container start | `1` = migrate before serving (local compose). `0` on Render. |
| `DB_POOL_MAX_SIZE` | app | default 5 |
| `LOG_LEVEL` | app | default INFO |
| `TOKEN_ALDER_FEED` … `TOKEN_BIRCH_FINANCE` | app, scripts | ≥ 24 chars, generated by `scripts/generate_tokens.py` |
| `BASE_URL` | scripts | default `http://localhost:8000` |
| `TEST_DATABASE_URL` | tests | default local `procuresync_test`. Tests refuse hosted URLs. |

## 9. Migrations

```bash
python -m app.migrate --status        # applied / pending
python -m app.migrate                 # apply all pending (advisory-locked, one tx per file)
python -m app.migrate --target 001    # apply up to a version
python scripts/migration_rehearsal.py --database-url "<disposable DB or Neon branch>"
```

## 10. Fixture replay

```bash
python scripts/replay_fixture.py --check                 # against BASE_URL
python scripts/replay_fixture.py --base-url https://<render-app> --check --output evidence/replay_render.txt
```

On a fresh database, `--check` asserts the 12 expected results:
`applied, applied, applied, stale, retry, duplicate_revision, applied, applied, stale, applied, applied, HTTP 409`.
A second run returns 11 × `retry` + the same `409`, which is correct idempotent behaviour;
`--check-rerun` asserts exactly that.

## 11. API examples

The examples are in bash. In PowerShell, load the tokens first with `Get-Content .env | % { if ($_ -match '^(TOKEN_\w+)=(.+)$') { Set-Item "env:$($matches[1])" $matches[2] } }`,
then use `$env:TOKEN_ALDER_FEED`.

```bash
set -a; . ./.env; set +a

# Ingest one event
curl -s -X POST localhost:8000/events \
  -H "Authorization: Bearer $TOKEN_ALDER_FEED" -H "Content-Type: application/json" \
  -d '{"event_id":"evt-100","document_id":"terms-09","revision":1,"operation":"upsert",
       "supplier":"Kite Bearings","visibility":"operations",
       "excerpt":"Schedule.\nPayment terms: net 30 days."}'
# {"status":"applied","event_id":"evt-100","document_id":"terms-09","revision":1}

# Ask a question
curl -s -X POST localhost:8000/answers \
  -H "Authorization: Bearer $TOKEN_ALDER_FINANCE" -H "Content-Type: application/json" \
  -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}'
# {"status":"conflicting_evidence","net_days":null,"citations":[
#   {"document_id":"terms-01","revision":3,"line":"Payment terms: net 45 days."},
#   {"document_id":"terms-02","revision":1,"line":"Payment terms: net 30 days."}]}
```

| Response | Meaning |
| --- | --- |
| `200 {"status": "applied" \| "stale" \| "retry" \| "duplicate_revision", ...}` | event accepted |
| `409 {"detail": {"error": "event_id_conflict" \| "revision_conflict"}}` | conflicting data, nothing written |
| `422 {"detail": {"error": "invalid_request", "errors": [...]}}` | malformed body. Submitted values are not echoed. |
| `400 {"detail": {"error": "unsupported_question"}}` | any question other than the supported one |
| `401` / `403` | bad or missing token / wrong role |
| `503 {"detail": {"error": "database_unavailable"}}` | database unreachable, safe to retry |
| `200 {"status": "answered", "net_days": N, "citations": [...]}` | all visible lines agree |
| `200 {"status": "insufficient_evidence", "net_days": null, "citations": []}` | nothing visible supports an answer (same shape whether the supplier is unknown or hidden) |
| `200 {"status": "conflicting_evidence", "net_days": null, "citations": [...]}` | visible lines disagree |

A line counts as evidence only if the **whole line** matches `Payment terms: net N days.`
with N a positive integer without leading zeros (`app/evidence.py`).

## 12. Testing

```bash
docker compose up -d db                 # tests use the procuresync_test database
pytest                                  # everything (110 tests)
pytest -m unit                          # no database needed
pytest -m integration
pytest -m concurrency -s                # prints the actual concurrent statuses
```

Coverage includes: validation, 401/403, cross-company isolation, higher/stale revisions,
retries (including key-order independence), event-ID and revision conflicts (including stale
revisions), withdraw → stale upsert, restore by higher upsert, rollback after a simulated mid-transaction
failure followed by a successful retry, evidence extraction edge cases, restricted latest revision with no
fallback, identical responses for absent and hidden suppliers, the full fixture, and the migration rehearsal.

## 13. Concurrency strategy and trade-offs

Every ingest runs in one READ COMMITTED transaction that first does
`SELECT ... FROM companies WHERE company_id = %s FOR UPDATE`. All writers for the same company
queue on that row, so the "has this event or revision been seen?" checks and the writes that follow
behave as if they ran one at a time. This works across processes and connections, and it also works
for documents that don't exist yet, where there is no row to lock. The current-pointer update also
carries `WHERE current.revision < new.revision`, so highest-wins is enforced in the write itself.

**Trade-off:** one company's ingestion is serialized (other companies are unaffected). A
transaction is a handful of indexed statements (a few ms locally), so this means hundreds of events
per second per company. That is far beyond a pilot feed. The next step if needed is per-document
locking (`pg_advisory_xact_lock(hash(company, document))`) together with handling `event_id` unique
violations.

**Proof:** `tests/test_concurrency.py` releases 8 threads, each with its **own PostgreSQL
connection**, through a barrier. It checks that the highest revision always ends current, that identical
events give exactly 1 `applied` + 7 `retry`, and that a held company lock blocks a second writer. I removed
`FOR UPDATE` as an experiment and three of these tests failed with unique-key violations. Output:
`evidence/concurrency_test_output.txt`.

**Pooling:** correctness relies only on transaction-scoped locks, never on session state, and
server-side prepared statements are disabled (`prepare_threshold=None`). So the app is safe behind
Neon's transaction-mode PgBouncer (pooled URL). Migrations use a session advisory lock, so they use
the **direct** URL.

## 14. CI

`.github/workflows/ci.yml` runs on every push and PR:
1. install pinned deps → 2. `ruff check` + `ruff format --check` → 3. Postgres 17 service →
4. `python -m app.migrate` → 5. unit → 6. integration → 7. concurrency tests →
8. `docker build`, `docker compose up --wait`, fixture replay `--check` and smoke test against the container.

CI uses its own throwaway Postgres and never touches Neon.

The same steps run locally with `bash scripts/ci_local.sh` (output: `evidence/ci_local_run.txt`).

## 15. Deployment (Neon + Render)

Step-by-step guide: **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**. In short: Neon project →
rehearse migrations on a Neon branch → migrate the pilot with the direct URL → Render Docker web
service using the pooled URL, tokens in Render env vars, health check `/ready` → replay and smoke test.

**Live pilot:** https://procuresync.onrender.com (`/ready` is public; feed/reader tokens are shared privately).
The actual deployment record and evidence are summarized at the end of DEPLOYMENT.md.

## 16. Expected results

| Reader | Supplier | Result |
| --- | --- | --- |
| Alder Operations | Kite Bearings | answered, 30 (terms-02 r1) |
| Alder Finance | Kite Bearings | conflicting: 45 (terms-01 r3) vs 30 (terms-02 r1) |
| Birch Operations / Finance | Kite Bearings | answered, 90 |
| Alder Operations | Finch Metals | insufficient (withdrawn at r4) |
| Alder Operations | Cedar Components | insufficient (no valid line) |
| Alder Operations | Wren Plastics | insufficient (finance-only) |
| Alder Finance | Wren Plastics | answered, 75 |
| Birch Finance | Wren Plastics | insufficient (Birch has no such document) |

## 17. Offline demonstration fallback

If the hosted demo is unavailable, the same steps run locally with containers:

```bash
python scripts/generate_tokens.py --force
docker compose down -v && docker compose up -d --build --wait
python scripts/replay_fixture.py --check
python scripts/smoke_test.py
pytest -m concurrency -s
```

Captured outputs from these commands are in `evidence/`.

## Operations

See **[docs/OPERATIONS.md](docs/OPERATIONS.md)**.
