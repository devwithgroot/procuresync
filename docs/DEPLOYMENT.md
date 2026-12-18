# Deployment guide: Neon + Render

Prerequisites: CI is green on `main`, and local `pytest` passes.
**Never paste connection strings or tokens into issues, screenshots, chat or committed files.**
Keep them in a password manager and in the Render dashboard.

Commands are for PowerShell. Variables set with `$env:` live only in that terminal session.

## Overview

| Step | Where | Proves |
| --- | --- | --- |
| 1–2 | Neon | disposable project, pooled + direct URLs |
| 3 | Neon `main` | pilot at schema **001** holding real ingested records |
| 4 | Neon branch `rehearsal-002` | migration **002** rehearsed on a copy, records unchanged |
| 5 | Neon `main` | 002 applied to the pilot, records unchanged |
| 6 | Render | container deployed, `/ready` = 200 (app reads Neon via the pooled URL) |
| 7 | Render → Neon | hosted replay (dedup against existing data) + 9-answer smoke test |
| 8 | optional | fresh hosted replay with the 12 fresh-database statuses |

## 1. Create a disposable Neon project

<https://console.neon.tech> → **New project** → name `procuresync-pilot`, Postgres 17, region
near your Render region (e.g. *AWS US East 2 (Ohio)* ↔ Render *Ohio*). The default branch is `main`.

## 2. Get both connection strings

Neon → project → **Connect**:

* **Pooled** (*Connection pooling* ON, host contains `-pooler`) → `DATABASE_URL` for the **app**.
* **Direct** (pooling OFF) → `MIGRATION_DATABASE_URL` for **migrations** and the rehearsal.

Keep `?sslmode=require` on both.

**Why:** the pooled endpoint is PgBouncer in transaction mode. It supports many app connections and
survives compute restarts. Each request runs in exactly one transaction, and correctness relies only
on transaction-scoped state (the company `FOR UPDATE` lock is released at COMMIT). Prepared statements
are disabled, so the app does not depend on session state and is safe behind the pooler. The migration
runner takes a **session-level** advisory lock and runs DDL, so it needs a real, stable session: the direct URL.

## 3. Bring the pilot to schema 001 with existing records

```powershell
$env:PILOT_DIRECT = "<Neon DIRECT url, main branch>"
python scripts/migration_rehearsal.py --database-url $env:PILOT_DIRECT --target 001 --seed-fixture
```

This applies 001 and ingests `events.jsonl` through the same `ingest_event()` code the API uses.
Expected end of output: `events rows=10`, `document_revisions rows=9`, `current_documents rows=6`,
`schema version now 001`.

## 4. Migration rehearsal on a disposable Neon branch

Neon → **Branches → Create branch** → name `rehearsal-002`, parent `main`, *current data* →
copy that branch's **direct** URL.

```powershell
python scripts/migration_rehearsal.py --database-url "<rehearsal-002 DIRECT url>" |
  Tee-Object evidence\migration_rehearsal_neon_branch.txt
```

Expected: `pending 002_events_document_index.sql`, then identical row counts and md5 fingerprints
before and after, then `REHEARSAL PASSED`. Take a screenshot of the Neon branches page. Then delete
the branch. (The script never prints the URL.)

## 5. Apply 002 to the pilot

Run the same script against `main`, so the real pilot migration also shows its data is unchanged:

```powershell
python scripts/migration_rehearsal.py --database-url $env:PILOT_DIRECT |
  Tee-Object evidence\migration_pilot_neon.txt
```

## 6. Deploy on Render

1. Make sure the GitHub repo (private) has a green CI run.
2. Render → **New → Blueprint** → connect GitHub → select the repo (`render.yaml` defines a Docker
   web service, Free plan, health check `/ready`, `autoDeploy: false`).
   Alternatively: **New → Web Service** → repo → Language **Docker** → Health Check Path `/ready`.
3. Fill in the secret environment variables in the dashboard:
   * `DATABASE_URL` = Neon **pooled** URL
   * `MIGRATION_DATABASE_URL` = Neon **direct** URL
   * `TOKEN_ALDER_FEED` … `TOKEN_BIRCH_FINANCE`: generate **new** hosted values with
     `python scripts/generate_tokens.py --print-render`, paste them, and save them in a password manager.
4. Deploy and wait for **Live**. Render only switches traffic once `/ready` returns 200.

```powershell
$env:BASE_URL = "https://<your-service>.onrender.com"
curl.exe -s "$env:BASE_URL/ready"
# {"status":"ready","database":"ok","schema_version":"002"}
```

## 7. Hosted replay and smoke test

Set the six hosted token values in this terminal (`$env:TOKEN_ALDER_FEED = "..."` etc.), then:

```powershell
python scripts/replay_fixture.py --check-rerun --output evidence\replay_render.txt
python scripts/smoke_test.py --output evidence\smoke_render.txt
```

* The replay sends every line over HTTPS. The fixture is already stored (step 3), so the correct result is
  **11 × `retry` + the intentional `409`**. This shows the hosted service deduplicates against data
  already in Neon.
* The smoke test is read-only. A 200 from `/ready` plus nine correct answers shows Render is reading Neon.

## 8. Optional: fresh hosted replay (12 fresh-database statuses)

Neon → `main` → **Databases → New database** `replay_fresh`. Copy its direct and pooled URLs, then:

```powershell
$env:MIGRATION_DATABASE_URL = "<replay_fresh DIRECT url>"; python -m app.migrate
```

In Render, temporarily set `DATABASE_URL` to the `replay_fresh` **pooled** URL (this triggers a
redeploy), and then:

```powershell
python scripts/replay_fixture.py --check --output evidence\replay_render_fresh.txt
python scripts/smoke_test.py --output evidence\smoke_render_fresh.txt
```

Then set `DATABASE_URL` back to the pilot.

## Evidence checklist

* `evidence/migration_rehearsal_neon_branch.txt`, `evidence/migration_pilot_neon.txt`
* `evidence/replay_render*.txt`, `evidence/smoke_render*.txt`
* Screenshots: the Render service showing *Live* + health check (**hide env vars**), and the Neon branches page.
* Before committing evidence, search it for secrets: `Select-String -Path evidence\* -Pattern "neon.tech|npg_|TOKEN_"`
  should find nothing.

## If hosting is blocked

The assignment allows the same steps with local containers. See README §17. The local outputs
are already in `evidence/*local*.txt`. State the blocker honestly in the submission.

## Rollback

See [OPERATIONS.md](OPERATIONS.md#stop-or-roll-back-a-bad-release-without-losing-new-records).

## Actual deployment record (2026-12-18)

Everything below was done with the Neon CLI (`neonctl` 9.19.3), the Render CLI (2.45.0) and the
Render REST API. The only manual steps were the browser sign-ins and granting Render's GitHub app access to the repo.

| Item | Value |
| --- | --- |
| Neon project | `procuresync-pilot` (`super-firefly-98364003`), free plan, `aws-us-east-2`, Postgres 18 (Neon default; local/CI use 17) |
| Pilot | branch `main`, database `neondb`. The app uses the **pooled** endpoint, migrations the **direct** one |
| Rehearsal | branch `rehearsal-002` (`br-damp-haze-bejq8olb`), copied from `main` at schema 001 with fixture data |
| Fresh replay database | `replay_fresh` on `main`, used only for the clean hosted replay |
| Render service | `procuresync` (`srv-dcif0uou01pc73cm8pl0`), Docker, free plan, Ohio, health check `/ready`, auto-deploy off |
| URL | https://procuresync.onrender.com |
| Deployed commit | `88ecbd5` (CI green: run 50226317296) |

Sequence and evidence:

1. `neon_pilot_seed_001.txt`: pilot migrated to 001; fixture ingested through `ingest_event()` (10 / 9 / 6).
2. `neon_migration_rehearsal_branch.txt`: 002 rehearsed on the branch; md5 fingerprints identical → PASSED.
3. `neon_pilot_migration_002.txt`: 002 applied to the pilot; fingerprints identical.
4. Render service created by CLI; env vars set from the git-ignored `.env.render`; `/ready` → 200, schema 002.
5. `render_replay.txt` + `render_smoke.txt`: hosted replay against the pilot gives 11 × `retry` + 409
   (pilot already held the data); smoke 13/13 PASS.
6. `render_replay_fresh.txt` + `render_smoke_fresh.txt` + `render_fresh_db_state.txt`: Render pointed temporarily at
   `replay_fresh`. The replay over HTTPS matched all **12 fresh-database statuses**, and Neon then held 10 events /
   9 revisions / 6 current / 1 withdrawn. Render was then switched back to the pilot and re-smoke-tested.
7. `render_deployment.txt`: service settings, deploy history and env var **names**.

Incidents worth knowing (both resolved):

* **Git Bash path conversion.** Passing `--health-check-path /ready` from Git Bash on Windows was turned into
  `C:/Program Files/Git/ready`. The first deploy never passed its health check, and the readiness gate correctly kept
  it from going live. Fixed with `MSYS_NO_PATHCONV=1`, the path corrected, and a new deploy triggered.
* **Token rotation.** `.env.render` was written with CRLF line endings. A local shell export kept the `\r`, and an
  httpx error printed two hosted token values in a local terminal. All six hosted tokens were rotated through the
  Render API, and the old values were verified to return 401. The scripts now `strip()` token values.

Clean-up when the pilot is over (irreversible; not done automatically):

```bash
neonctl branches delete rehearsal-002 --project-id super-firefly-98364003
neonctl databases delete replay_fresh --project-id super-firefly-98364003 --branch main
```
