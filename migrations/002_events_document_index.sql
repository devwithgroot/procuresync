-- 002: index for operational investigation ("which events touched document X?").
-- Additive and non-destructive: safe to apply to a database that already holds
-- ingested records. Used for the migration rehearsal.
CREATE INDEX events_document_idx
    ON events (company_id, document_id, revision);
