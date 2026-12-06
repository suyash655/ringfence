-- 010_outbox: Telegram messages that failed to send are kept here and retried with growing waits
-- (retries with exponential backoff). After MAX_ATTEMPTS they are marked 'dead' (a dead-letter
-- queue) and the officer sees a warning, instead of the team silently never getting its orders.
CREATE TABLE outbox (
    id          TEXT PRIMARY KEY,
    party       TEXT NOT NULL,          -- display or team name, as in messages.party
    chat_id     TEXT NOT NULL,
    body        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','dead')),
    attempts    INTEGER NOT NULL DEFAULT 1,
    next_at     REAL NOT NULL,          -- unix seconds of the next try
    last_error  TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX ix_outbox_due ON outbox(status, next_at);
