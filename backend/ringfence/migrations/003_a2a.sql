-- 003_a2a: partner agents that talk to RingFence over the A2A protocol (Agent2Agent, spec 1.0).
-- A partner (for example a water-and-sanitation NGO's agent) gets an API key from the officer.
-- Only a keyed hash of the key is stored. Each partner is also a row in `people` with role
-- 'partner', so its messages go through the same inbound guardrails and rate limits as SMS.
-- A2A tasks are stored here (not in memory), so a partner can fetch a task after a restart.

CREATE TABLE a2a_partners (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    person_id    TEXT NOT NULL REFERENCES people(id),
    key_hash     TEXT NOT NULL UNIQUE,
    created_by   TEXT REFERENCES people(id),
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    revoked_at   TEXT,
    last_used_at TEXT
);

CREATE TABLE a2a_tasks (
    id          TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,              -- partner id: a partner can only read its own tasks
    context_id  TEXT NOT NULL,
    state       INTEGER NOT NULL,           -- A2A TaskState enum value
    data        BLOB NOT NULL,              -- the A2A Task, protobuf-serialised
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX ix_a2a_tasks_owner ON a2a_tasks(owner, updated_at);
