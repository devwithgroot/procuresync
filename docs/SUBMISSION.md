# Submission pack

Form: <https://docs.google.com/forms/d/e/1FAIpQLScb1qaOyjQR2LQb_pUWWB_Ny8r4oyzNGBHq4l6tqGWoHe4Okw/viewform>.
**You** submit it after reviewing everything below.

## Deliverables

| # | Deliverable | Where | Status |
| --- | --- | --- | --- |
| 1 | Private GitHub repo | https://github.com/devwithgroot/procuresync (private, invite reviewers) | ✅ |
| 2 | Source + pinned deps | `app/`, `requirements*.txt` | ✅ |
| 3 | Migrations + container config | `migrations/`, `Dockerfile`, `docker-compose.yml`, `render.yaml` | ✅ |
| 4 | Setup + replay commands | README §7, §10, §17 | ✅ |
| 5 | GitHub Actions evidence | https://github.com/devwithgroot/procuresync/actions/runs/50226042652 · `evidence/ci_github_run.txt` | ✅ |
| 6 | Tests + concurrency evidence | `evidence/full_test_suite_output.txt`, `evidence/concurrency_test_output.txt` | ✅ (local) |
| 7 | Render URL | https://procuresync.onrender.com (`GET /ready` needs no token; share reader/feed tokens privately) | ✅ |
| 8 | Neon deployment + smoke evidence | `evidence/render_deployment.txt`, `evidence/render_replay_fresh.txt`, `evidence/render_smoke_fresh.txt`, `evidence/render_fresh_db_state.txt`, `evidence/render_replay.txt`, `evidence/render_smoke.txt` | ✅ |
| 9 | Migration rehearsal evidence | `evidence/neon_pilot_seed_001.txt`, `evidence/neon_migration_rehearsal_branch.txt`, `evidence/neon_pilot_migration_002.txt`, `evidence/migration_rehearsal_local.txt` | ✅ |
| 10 | Operations note | `docs/OPERATIONS.md` | ✅ |
| 11 | Demo + AI disclosure | below | outline ✅ |

## Most important remaining gap (for the form)

> Authentication is static per-department bearer tokens from environment variables: no
> per-user identity, rotation or audit trail. Next priority: SSO/OIDC with group-to-role mapping
> and per-user audit logging. Ingestion is serialized per company by design, which is fine at pilot volume.

## AI-usage disclosure (edit to be truthful before submitting)

> I used Claude Code (Anthropic) as a coding assistant during the take-home. It helped with:
> project scaffolding, first drafts of the ingestion transaction, the Pydantic models, the test
> suite including the barrier-based concurrency tests, Docker/CI configuration and documentation drafts.
> I personally reviewed every file and ran the following checks myself: **[list only what you
> actually did, e.g. ran `pytest` locally, replayed the fixture against the container,
> deployed to Render/Neon and ran the smoke test, removed `FOR UPDATE` and watched the
> concurrency tests fail, read each SQL statement in `app/ingest.py`]**.
> Design decisions I can defend: company-row locking, storing stale revisions, jsonb payload
> equality for retries, no fallback to older revisions, pooled vs direct connections.

## Video walkthrough script (~6–8 minutes)

1. **Customer problem (30 s):** procurement needs current payment terms with proof. The feed
   duplicates, reorders, conflicts and withdraws, and two companies share IDs. "The important
   cases are the ones where answering confidently would be wrong."
2. **Architecture (60 s):** show the README diagram. Two endpoints plus `/ready`, four tables, one
   transaction per event. Open `app/ingest.py` and read the 5-step docstring.
3. **Authentication (30 s):** `app/auth.py`. Identities in code, token values from env, company derived
   from the token. Demo: no token → 401, reader → `/events` → 403.
4. **Fixture replay (60 s):** `docker compose up -d --build --wait` then
   `python scripts/replay_fixture.py --check`. Walk through the 12 lines: stale r2, retry evt-002,
   duplicate evt-004, and the 409 on evt-010 even though r2 is stale.
5. **Revision & withdrawal (45 s):** lines 8–9. The terms-03 r4 withdraw, then the r3 upsert is stale. Show
   `current_documents` in psql (`is_withdrawn = true`).
6. **Company & role isolation (45 s):** run `python scripts/smoke_test.py`. Birch sees 90, Alder
   doesn't. Alder Ops can't see Wren's finance doc, and the response is the same as for an unknown supplier.
7. **Correct vs conflicting answers (45 s):** Alder Ops Kite = 30 (terms-01 r3 is finance-only, so
   no fallback to r1). Alder Finance = conflicting 45 vs 30. Two different documents, and the service won't pick one.
8. **Real concurrency test (60 s):** `pytest -m concurrency -s`. 8 threads, own connections,
   barrier. The applied/stale pattern changes every round, but r8 always wins, and 1 applied + 7 retry.
   Mention the experiment: removing `FOR UPDATE` made these tests fail.
9. **Deployment (60 s):** Render dashboard (env vars hidden), `/ready` JSON, hosted smoke test,
   Neon branch rehearsal output. Explain pooled for the app and direct for migrations.
10. **AI assistance & personal verification (30 s):** say truthfully where the assistant helped and
    which checks you ran yourself.

## Live-round preparation (practice without AI)

* Trace one event through the code: `main.post_event` → `ingest_event` → lock → checks → inserts → commit.
* Likely small changes to practise:
  - accept `Payment terms: net N days` without the final full stop (edit the regex and add a unit test),
  - add a third visibility value / role,
  - return `409` details with the conflicting `event_id`,
  - add `GET /documents/{id}` for finance readers (careful with visibility).
* Debug drill: break something (e.g. drop the `WHERE current_documents.revision < …` guard),
  run `pytest -x`, read the failure and fix it.
