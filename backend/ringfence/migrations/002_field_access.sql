-- 002_field_access: sign-in codes for the team-leader field app (phone).
-- The officer creates a code for a team; only its keyed hash is stored. A code is shown once,
-- expires, and can be revoked: revoking also ends every phone session made with it.

CREATE TABLE field_access (
    id           TEXT PRIMARY KEY,
    team_id      TEXT NOT NULL REFERENCES teams(id),
    code_hash    TEXT NOT NULL UNIQUE,
    created_by   TEXT REFERENCES people(id),
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    expires_at   TEXT NOT NULL,
    revoked_at   TEXT,
    last_used_at TEXT
);
CREATE INDEX ix_field_access_team ON field_access(team_id, revoked_at);
