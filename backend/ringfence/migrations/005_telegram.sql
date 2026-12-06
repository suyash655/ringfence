-- 005_telegram: Telegram as a real two-way phone channel.
-- migrate: foreign_keys=off
-- events.channel has a CHECK list, and SQLite cannot change a CHECK in place, so the table is
-- rebuilt with the same columns and 'telegram' added. Rows are copied unchanged.

CREATE TABLE events_new (
    id           TEXT PRIMARY KEY,
    district_id  TEXT NOT NULL REFERENCES districts(id),
    channel      TEXT NOT NULL CHECK (channel IN ('web','whatsapp','sms','ussd','judge','system','telegram')),
    external_id  TEXT NOT NULL,
    sender_hash  TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('officer','chw','clinic','partner','unknown','system')),
    kind         TEXT NOT NULL CHECK (kind IN ('case_report','visit_report','approval_reply','command','other')),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    synthetic    INTEGER NOT NULL CHECK (synthetic IN (0,1)),
    received_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    processed_at TEXT,
    status       TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','processed','failed','blocked','dead')),
    error        TEXT,
    UNIQUE (channel, external_id)
);
INSERT INTO events_new SELECT id, district_id, channel, external_id, sender_hash, role, kind, payload_json,
    synthetic, received_at, processed_at, status, error FROM events;
DROP TABLE events;
ALTER TABLE events_new RENAME TO events;
CREATE INDEX ix_events_status ON events(status, received_at);

-- A linked chat may approve, like WhatsApp: the chat was bound to the officer by a one-time code
-- that only a logged-in officer can create, and approval still needs the plan's code.
INSERT OR IGNORE INTO channel_policy VALUES ('telegram', 1, 1, 'strong');

-- Which Telegram chat belongs to whom. person_id NULL = a member of the public who reports cases
-- (role "unknown"). chat_id is needed to send replies; it is never returned by the API or logged.
CREATE TABLE telegram_links (
    chat_id      TEXT PRIMARY KEY,
    district_id  TEXT NOT NULL REFERENCES districts(id),
    person_id    TEXT REFERENCES people(id),
    notice_at    TEXT,               -- when the privacy notice was shown (reports are accepted after it)
    stopped_at   TEXT,               -- /stop: no more messages are sent to this chat
    linked_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE UNIQUE INDEX ux_telegram_person ON telegram_links(person_id) WHERE person_id IS NOT NULL;

-- One-time codes that bind a chat to a person. Only the hash is stored.
CREATE TABLE telegram_link_codes (
    code_hash   TEXT PRIMARY KEY,
    person_id   TEXT NOT NULL REFERENCES people(id),
    district_id TEXT NOT NULL REFERENCES districts(id),
    created_by  TEXT NOT NULL REFERENCES people(id),
    expires_at  TEXT NOT NULL,
    used_at     TEXT
);
