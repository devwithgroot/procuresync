-- 001: initial schema for the supplier document feed.
-- Every business table is keyed by company_id first, so two companies can use
-- the same event IDs, document IDs and supplier names without colliding.

-- One row per tenant. Ingestion locks this row (SELECT ... FOR UPDATE) to
-- serialize all writes for one company, even for documents that do not exist yet.
CREATE TABLE companies (
    company_id  text PRIMARY KEY,
    name        text NOT NULL
);

INSERT INTO companies (company_id, name) VALUES
    ('alder', 'Alder'),
    ('birch', 'Birch');

-- Every distinct (document, revision) ever seen, including stale ones.
-- Keeping stale revisions lets us detect a conflicting re-send of an old revision.
CREATE TABLE document_revisions (
    company_id      text        NOT NULL REFERENCES companies (company_id),
    document_id     text        NOT NULL,
    revision        integer     NOT NULL CHECK (revision > 0),
    operation       text        NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier        text,
    visibility      text        CHECK (visibility IN ('operations', 'finance')),
    excerpt         text,
    first_event_id  text        NOT NULL,
    recorded_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id, revision),
    -- upsert carries all three business fields; withdraw carries none.
    CONSTRAINT revision_fields_match_operation CHECK (
        (operation = 'upsert'
            AND supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL)
        OR
        (operation = 'withdraw'
            AND supplier IS NULL AND visibility IS NULL AND excerpt IS NULL)
    )
);

-- Every accepted event (applied, stale or duplicate_revision).
-- Retries and 409 conflicts are NOT stored; they are answered from this table.
CREATE TABLE events (
    company_id   text        NOT NULL REFERENCES companies (company_id),
    event_id     text        NOT NULL,
    document_id  text        NOT NULL,
    revision     integer     NOT NULL,
    payload      jsonb       NOT NULL,  -- jsonb equality ignores key order
    status       text        NOT NULL CHECK (status IN ('applied', 'stale', 'duplicate_revision')),
    received_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, event_id),
    FOREIGN KEY (company_id, document_id, revision)
        REFERENCES document_revisions (company_id, document_id, revision)
);

-- Pointer to the highest revision of each document. A withdrawal at the highest
-- revision stays here as a tombstone (is_withdrawn = true), so older upserts
-- cannot bring the document back.
CREATE TABLE current_documents (
    company_id    text        NOT NULL,
    document_id   text        NOT NULL,
    revision      integer     NOT NULL,
    is_withdrawn  boolean     NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id),
    FOREIGN KEY (company_id, document_id, revision)
        REFERENCES document_revisions (company_id, document_id, revision)
);

-- Answer lookups read all live documents for one company.
CREATE INDEX current_documents_live_idx
    ON current_documents (company_id) WHERE NOT is_withdrawn;
