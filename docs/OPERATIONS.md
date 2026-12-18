# Operations note

## Check readiness

```bash
curl -s https://<app>/ready
# 200 {"status":"ready","database":"ok","schema_version":"002"}
# 503 {"status":"not_ready","reason":"database_unreachable"}
# 503 {"status":"not_ready","reason":"schema_out_of_date","schema_version":"001","expected_schema_version":"002",...}
```

`/ready` opens a pooled connection, confirms the four tables exist, and checks that the
applied schema version is **at least** the newest migration shipped with the code. Render uses it
as the health check, so a release that cannot reach Neon or that has missing migrations never receives traffic.
For a deeper read-only check, run `python scripts/smoke_test.py --base-url https://<app>`.

## Diagnose repeated errors after a deploy

1. **Look at status codes first.** Every request logs one JSON line with
   `request_id, path, status, duration_ms, identity`. Every response also returns `X-Request-ID`. In Render → Logs,
   filter on `"status":5` or `"msg":"unhandled_error"`.
2. **Classify the error:**
   * `401` spike: the caller's token doesn't match Render's `TOKEN_*` env vars (was it rotated?).
   * `403`: the right company but the wrong identity, e.g. a reader token used by the feed.
   * `409 revision_conflict` / `event_id_conflict`: **upstream data problem**, not a service bug.
     The same revision or event ID was re-sent with different content. Find it with
     `SELECT event_id, status, received_at FROM events WHERE company_id=… AND document_id=… ORDER BY revision;`
     and raise it with the feed owner.
   * `422`: the feed's payload shape changed. The response lists field locations, not values.
   * `503 database_unavailable` / `/ready` failing: see *Database failures* below.
   * `500 internal_error`: the log line `"msg":"unhandled_error","error":"<ExceptionType>"` names
     the type. Reproduce locally with the same event against `docker compose`.
3. **Did the deploy cause it?** Compare with the previous release. If errors started at the deploy,
   roll back (below) first and investigate after.

## Help a customer verify an answer

Every answer cites `document_id`, `revision` and the exact `line`. To check one by hand:

```sql
-- 1. Is that revision really the current one, and not withdrawn?
SELECT revision, is_withdrawn FROM current_documents
WHERE company_id = 'alder' AND document_id = 'terms-02';
-- 2. Does that revision's excerpt contain the cited line, and who may see it?
SELECT visibility, excerpt FROM document_revisions
WHERE company_id = 'alder' AND document_id = 'terms-02' AND revision = 1;
-- 3. Which feed events produced it?
SELECT event_id, status, received_at FROM events
WHERE company_id = 'alder' AND document_id = 'terms-02' ORDER BY received_at;
```

For a non-technical customer: *"The 30 days comes from document terms-02, version 1, which
says 'Payment terms: net 30 days.' That is the latest version of that document. If you see two
different numbers, two separate current documents disagree. We show both and don't pick one,
so someone in procurement can decide which contract applies."*

## Database failures

* Requests that touch the database return **503** with `database_unavailable`, and `/ready` goes
  503. Any transaction in flight rolls back as a whole: an event is either fully recorded or not
  at all.
* Feeds should **retry the same event**. Retrying is always safe: an event that was committed
  returns `retry`, and one that was not committed is applied normally.
* The pool checks connections before use (`check_connection`), so stale connections after a Neon
  compute suspend or restart are replaced automatically.
* If Neon itself is down: check the Neon status page and the project's compute state. Neon's
  point-in-time restore / branch-from-timestamp can recover from a bad write.

## Stop or roll back a bad release without losing new records

* **Ingested records live only in Neon, never in the app container.** Rolling back the app
  (Render → Deploys → previous deploy → *Rollback*, or *Suspend* the service to stop traffic)
  cannot delete data.
* **Migrations are forward-only and additive** (new tables, columns, indexes; no drops or rewrites
  in the same release). `/ready` accepts a schema **newer** than the code expects, so the previous
  app version keeps working after a rollback. Destructive schema changes would ship in a later
  release, after the code no longer needs the old shape.
* **Feeds keep retrying** while the service is suspended. When it comes back, redelivered events
  are deduplicated (`retry`), so nothing is double-applied.
* **Rehearse first:** migrations go to a Neon branch of the pilot (`scripts/migration_rehearsal.py`)
  before they go to the pilot itself.

## Known limitations

* Ingestion is serialized **per company** (row lock). That is fine for a pilot, but a very busy
  company would queue.
* Tokens are static env vars: there's no rotation without a redeploy, no expiry and no per-user audit trail.
* Only one question is supported, and evidence must match the exact line format. A real contract that says
  "Net 30" or "30 days net" gives `insufficient_evidence`. That is safe, but it may be unhelpful.
* Supplier matching is exact after trimming and case-folding. "Kite Bearings Ltd" ≠ "Kite Bearings".
* No rate limiting or request-size limit beyond field length caps.
* Render's free tier sleeps when idle, so the first request after idling can take about a minute.

## Next most important improvement

**Replace static tokens with real identity** (OIDC / SSO via the customer's IdP), mapping
groups to company and role, with per-user audit logging of who asked what. Today, anyone holding a
token *is* that department, and there is no way to revoke one person's access.

## One implementation decision

**Lock the company row, not the document.** A document that doesn't exist yet has no row to
lock, so two simultaneous first revisions would both pass the "not seen yet" checks. Locking the
always-present `companies` row closes that gap with one line of SQL. Other companies are
unaffected, and the cost is serialized ingestion per company, which is acceptable at pilot volume.
The pointer update also carries `WHERE current.revision < new.revision` as a second guard.

## One test that catches my own mistake

`tests/test_concurrency.py::test_concurrent_identical_event_one_applied_rest_retry`. I removed
`FOR UPDATE` from `app/ingest.py` as an experiment. The single-threaded tests still passed, but this test
failed: several workers saw "event not stored yet" at the same moment, and all but one crashed
with a unique-key violation instead of returning `retry`. `test_conflict_detected_even_when_revision_is_stale`
is a second example. It would fail if stale revisions weren't stored, which is the bug behind the
fixture's final intentional `409`.
