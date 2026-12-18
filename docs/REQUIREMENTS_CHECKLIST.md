# Requirement coverage matrix

Status key: **Done** = implemented and verified with the evidence shown · **Pending (you)** =
needs your accounts or credentials · **Gap** = known and documented.

Test file abbreviations: `U` = tests/test_unit.py, `E` = tests/test_events.py,
`A` = tests/test_answers.py, `F` = tests/test_fixture_replay.py,
`C` = tests/test_concurrency.py, `M` = tests/test_migrations.py.

## 1. Document feed

| # | Requirement (brief) | Implementation | Test(s) | Evidence | Status |
| --- | --- | --- | --- | --- | --- |
| 1.1 | Python, Neon Postgres deployed, versioned SQL migrations | `app/`, `migrations/00N_*.sql`, `app/migrate.py` (`schema_migrations`) | M `test_rerunning_migrations_applies_nothing` | `evidence/migration_rehearsal_local.txt` | Done (local + Neon) |
| 1.2 | Runs from clean checkout, deployable from container | `Dockerfile`, `docker-compose.yml`, README §7 | CI `docker` job | `evidence/replay_local_container.txt` | Done |
| 1.3 | `POST /events`, authenticated feed identity, one event per request | `app/main.py::post_event`, `app/auth.py::require_feed` | A `test_readers_cannot_ingest` | smoke "reader cannot ingest → 403" | Done |
| 1.4 | Replay `events.jsonl` in order; demo credentials mapped server-side to identity+company | `scripts/replay_fixture.py`, `scripts/generate_tokens.py`, `IDENTITIES` in `app/auth.py` | F `test_fixture_replay_matches_expected_statuses_and_state` | `evidence/replay_local_container.txt` | Done |
| 1.5 | Secrets out of source control, README, logs, screenshots | `.env` git-ignored, tokens from env, logs carry identity *name* only | U `test_token_map_*` | log scan: 0 token values in container logs | Done |
| 1.6 | Field validation (non-empty IDs, positive int revision, operation, visibility, upsert fields required, omitted on withdraw) | `app/schemas.py::EventIn` (strict, `extra=forbid`) | U `test_invalid_upserts_rejected`, `test_withdraw_must_omit_upsert_fields`; E `test_malformed_events_return_422_and_change_nothing` | test suite | Done |
| 1.7 | Higher revision replaces; older recorded as stale, current untouched | `app/ingest.py` steps 4–5 (`ON CONFLICT … WHERE revision <`) | E `test_higher_revision_replaces_and_older_is_stale` | replay lines 3–4 | Done |
| 1.8 | Withdrawal at highest revision leaves marker; delayed records can't revive; higher upsert restores | `current_documents.is_withdrawn` | E `test_withdraw_then_stale_upsert_cannot_restore`, `test_withdraw_of_unknown_document_leaves_tombstone`, `test_higher_upsert_restores_withdrawn_document` | replay lines 8–9 | Done |
| 1.9 | Same `event_id` + same JSON = retry, key order irrelevant, not reapplied | `events.payload jsonb` equality | E `test_retry_returns_retry_and_writes_nothing`, `test_retry_ignores_json_key_order` | replay line 5 | Done |
| 1.10 | Same `event_id`, changed contents → 409 | `EventConflict("event_id_conflict")` | E `test_same_event_id_with_changed_contents_is_409` | test suite | Done |
| 1.11 | New ID, same doc+revision+business fields → `duplicate_revision` | `ingest.py` step 3 | E `test_new_event_id_same_revision_same_fields_is_duplicate_revision` | replay line 6 | Done |
| 1.12 | New ID, same doc+revision, different fields → 409, even if stale | stale revisions stored in `document_revisions` | E `test_conflict_detected_even_when_revision_is_stale` | replay line 12 (`revision_conflict`) | Done |
| 1.13 | Malformed input → 4xx, no state change | 422 sanitized handler | E `test_malformed_events_return_422_and_change_nothing`, `test_invalid_json_returns_422` | test suite | Done |
| 1.14 | Atomic event record + document update; safe retry after DB error | single `conn.transaction()` | E `test_failure_mid_transaction_rolls_back_and_retry_succeeds` | test suite | Done |
| 1.15 | Concurrent valid requests keep dedup rules + highest revision | company row `SELECT … FOR UPDATE`, READ COMMITTED | C (6 tests, separate connections + barrier, plus HTTP) | `evidence/concurrency_test_output.txt`; mutation check (lock removed → 3 failures) | Done |
| 1.16 | Machine-readable statuses `applied/stale/retry/duplicate_revision`, 2xx | `EventOut` | E, F | replay output | Done |
| 1.17 | Company from credential; no company field; unknown fields rejected; readers can't ingest | `auth.py`, `extra=forbid` | U `{"company_id": "birch"}` case; A `test_readers_cannot_ingest`; E `test_companies_are_isolated_for_identical_ids` | test suite | Done |

## 2. Answering

| # | Requirement | Implementation | Test(s) | Evidence | Status |
| --- | --- | --- | --- | --- | --- |
| 2.1 | `POST /answers`, authenticated reader | `post_answer`, `require_reader` | A `test_feed_cannot_ask_questions`, `test_missing_token_is_401` | smoke | Done |
| 2.2 | Literal question, case/whitespace-insensitive; others → documented 4xx | `answers.py::SUPPORTED_QUESTION`, 400 `unsupported_question` | A `test_literal_question_*`, `test_unsupported_question_is_rejected` | README §11 | Done |
| 2.3 | Supplier: case-insensitive exact match after trim | `normalize_supplier` | A `test_supplier_match_is_trimmed_and_case_insensitive_but_exact` | test suite | Done |
| 2.4 | Latest revision per document; Finance sees both, Operations only `operations` | `VISIBLE_TO_ROLE`, query on `current_documents` | F answer scenarios | `evidence/smoke_local_container.txt` | Done |
| 2.5 | Withdrawn / inaccessible latest never contribute, no fallback | query reads only the current revision | A `test_restricted_latest_revision_has_no_fallback_for_operations`, `test_withdrawn_document_contributes_nothing` | Finch / Wren scenarios | Done |
| 2.6 | Absent supplier ≡ only-inaccessible evidence (same shape + status) | same `insufficient_evidence` path | A `test_absent_and_inaccessible_supplier_look_identical` | test suite | Done |
| 2.7 | Only `Payment terms: net N days.` lines, N positive | `evidence.py` full-line regex | U `test_rejects_invalid_lines` (13 cases) | Cedar scenario | Done |
| 2.8 | answered / insufficient_evidence / conflicting_evidence (citations, no value) | `answers.py` | A `test_answered_with_citation`, `test_disagreeing_documents_are_conflicting_without_value`, `test_invalid_payment_lines_give_insufficient_evidence` | smoke | Done |
| 2.9 | Citation = document ID, revision, exact line | `Citation` model | F `test_alder_finance_conflict_cites_both_documents` | smoke output | Done |
| 2.10 | Newer revision replaces own document only | per-document current pointer | A `test_newer_revision_of_other_document_does_not_overrule`, `test_newer_revision_replaces_own_document` | Alder Finance conflict | Done |
| 2.11 | Never other companies' or restricted evidence in responses or logs | company filter, sanitized logs and validation errors | A `test_other_company_records_are_never_returned`; E `test_validation_errors_do_not_echo_submitted_values`, 409 `"99" not in r.text` | container log scan | Done |

## 3. Deploy and evidence

| # | Requirement | Implementation | Evidence | Status |
| --- | --- | --- | --- | --- |
| 3.1 | Private repo or archive, pinned deps, migrations, container config, setup + replay commands | repo, `requirements*.txt`, README | GitHub link | Done |
| 3.2 | Document app vs migration connection, secret supply, stopping a bad release | README §8/§13, DEPLOYMENT.md §2, OPERATIONS.md | docs | Done |
| 3.3 | Deploy to sandbox backed by Neon; real smoke check reading Neon | `render.yaml`, `scripts/smoke_test.py` | `evidence/render_deployment.txt`, `render_replay_fresh.txt` (12/12), `render_smoke_fresh.txt`, `render_smoke.txt` (13/13), `render_fresh_db_state.txt` | Done: https://procuresync.onrender.com |
| 3.4 | Migration rehearsal on disposable DB / Neon branch | `scripts/migration_rehearsal.py`, M `test_rehearsal_002_preserves_existing_records` | `evidence/neon_migration_rehearsal_branch.txt` (Neon branch `rehearsal-002`), `neon_pilot_migration_002.txt`, `migration_rehearsal_local.txt` | Done |
| 3.5 | Direct vs pooled choice; session-state dependence | DEPLOYMENT.md §2, `app/db.py` docstring | docs | Done |
| 3.6 | CLI examples + offline fallback | README §11, §17 | docs | Done |
| 3.7 | Tests: withdraw→stale, retries, conflicting revisions, wrong company/role | E, A | `evidence/full_test_suite_output.txt` (110 passed) | Done |
| 3.8 | One concurrent / separate-connection test with actual statuses and final state | C | `evidence/concurrency_test_output.txt` | Done |
| 3.9 | Operations note (readiness, errors, verify answer, gaps, next priority, decision, test) | `docs/OPERATIONS.md` | | Done |
| 3.10 | CI | `.github/workflows/ci.yml` | GitHub Actions run; `evidence/ci_local_run.txt` | Done: GitHub run 50226042652 green, local run passed |
| 3.11 | AI usage disclosure | `docs/SUBMISSION.md` | | Outline done; **your verification pending** |

## Known gaps

See OPERATIONS.md → *Known limitations*. No mandatory requirement is left unimplemented in code.
The open items are hosting and account steps that need your credentials.
