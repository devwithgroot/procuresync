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
