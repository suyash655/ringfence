-- 001_init: core domain, channel envelope, plans and approvals, agent audit, operations.
-- Conventions: TEXT ISO-8601 UTC timestamps; deleted_at = soft delete; synthetic = 1 for demo data.

CREATE TABLE districts (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    country     TEXT NOT NULL,
    sop_json    TEXT NOT NULL CHECK (json_valid(sop_json)),   -- ring radius, kits per home, watch days ...
    bbox_json   TEXT NOT NULL CHECK (json_valid(bbox_json)),  -- [south, west, north, east]
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    deleted_at  TEXT
);

-- People who can act in the system. Phone numbers are never stored, only a salted hash.
CREATE TABLE people (
    id          TEXT PRIMARY KEY,
    district_id TEXT NOT NULL REFERENCES districts(id),
    name        TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('officer','chw','clinic','partner')),
    phone_hash  TEXT,
    channel     TEXT NOT NULL CHECK (channel IN ('web','whatsapp','sms','ussd','judge')),
    synthetic   INTEGER NOT NULL DEFAULT 1 CHECK (synthetic IN (0,1)),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    deleted_at  TEXT
);
CREATE UNIQUE INDEX ux_people_phone ON people(phone_hash) WHERE phone_hash IS NOT NULL AND deleted_at IS NULL;

-- Which channel may do what (approval-strength policy, council plan L3). Enforced in code AND here.
CREATE TABLE channel_policy (
    channel           TEXT PRIMARY KEY,
    can_report        INTEGER NOT NULL CHECK (can_report IN (0,1)),
    can_approve       INTEGER NOT NULL CHECK (can_approve IN (0,1)),
    approval_strength TEXT NOT NULL CHECK (approval_strength IN ('strong','weak','none'))
);

CREATE TABLE teams (
    id            TEXT PRIMARY KEY,
    district_id   TEXT NOT NULL REFERENCES districts(id),
    name          TEXT NOT NULL,
    leader_id     TEXT REFERENCES people(id),
    base_lat      REAL NOT NULL,
    base_lon      REAL NOT NULL,
    homes_per_day INTEGER NOT NULL CHECK (homes_per_day BETWEEN 1 AND 200),
    language      TEXT NOT NULL DEFAULT 'pt',
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    synthetic     INTEGER NOT NULL DEFAULT 1 CHECK (synthetic IN (0,1)),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    deleted_at    TEXT,
    UNIQUE (district_id, name)
);

CREATE TABLE stock (
    district_id TEXT NOT NULL REFERENCES districts(id),
    item        TEXT NOT NULL,
    qty         INTEGER NOT NULL CHECK (qty >= 0),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    PRIMARY KEY (district_id, item)
);

-- Real building footprints (open data). geometry_json = GeoJSON polygon.
CREATE TABLE buildings (
    id            INTEGER PRIMARY KEY,
    district_id   TEXT NOT NULL REFERENCES districts(id),
    source        TEXT NOT NULL,             -- e.g. 'osm'
    source_id     TEXT NOT NULL,             -- e.g. 'way/123'
    lat           REAL NOT NULL,             -- centroid
    lon           REAL NOT NULL,
    area_m2       REAL NOT NULL CHECK (area_m2 > 0),
    geometry_json TEXT NOT NULL CHECK (json_valid(geometry_json)),
    UNIQUE (source, source_id)
);
CREATE INDEX ix_buildings_district_latlon ON buildings(district_id, lat, lon);

-- Every inbound message from any channel becomes one envelope (council plan L2).
CREATE TABLE events (
    id           TEXT PRIMARY KEY,           -- event_id
    district_id  TEXT NOT NULL REFERENCES districts(id),
    channel      TEXT NOT NULL CHECK (channel IN ('web','whatsapp','sms','ussd','judge','system')),
    external_id  TEXT NOT NULL,              -- channel's own message id, for de-duplication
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
CREATE INDEX ix_events_status ON events(status, received_at);

CREATE TABLE cases (
    id            TEXT PRIMARY KEY,
    district_id   TEXT NOT NULL REFERENCES districts(id),
    event_id      TEXT REFERENCES events(id),
    label         TEXT NOT NULL,               -- C1, C2 ... (never a patient name)
    reported_at   TEXT NOT NULL,
    description   TEXT NOT NULL,
    age_band      TEXT,
    location_text TEXT,
    lat           REAL,
    lon           REAL,
    status        TEXT NOT NULL CHECK (status IN ('needs_pin','located','ringed','closed','rejected')),
    synthetic     INTEGER NOT NULL DEFAULT 1 CHECK (synthetic IN (0,1)),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    deleted_at    TEXT,
    CHECK ((lat IS NULL) = (lon IS NULL)),
    CHECK (status = 'needs_pin' OR status = 'rejected' OR lat IS NOT NULL),
    UNIQUE (district_id, label)
);
CREATE INDEX ix_cases_district_status ON cases(district_id, status);

CREATE TABLE rings (
    id          TEXT PRIMARY KEY,
    district_id TEXT NOT NULL REFERENCES districts(id),
    case_id     TEXT NOT NULL UNIQUE REFERENCES cases(id),
    label       TEXT NOT NULL,                 -- R1, R2 ...
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    radius_m    REAL NOT NULL CHECK (radius_m BETWEEN 50 AND 500),
    state       TEXT NOT NULL CHECK (state IN ('planned','in_progress','covered','watching','closed','reopened')),
    state_note  TEXT,
    watch_until TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    deleted_at  TEXT,
    UNIQUE (district_id, label)
);

-- A building inside one or more rings is a target ONCE (assigned to its nearest ring).
CREATE TABLE targets (
    id          INTEGER PRIMARY KEY,
    ring_id     TEXT NOT NULL REFERENCES rings(id),
    building_id INTEGER NOT NULL UNIQUE REFERENCES buildings(id),
    dist_m      REAL NOT NULL CHECK (dist_m >= 0),
    households  INTEGER NOT NULL CHECK (households >= 1),   -- ESTIMATE from footprint area
    is_index    INTEGER NOT NULL DEFAULT 0 CHECK (is_index IN (0,1)),
    in_overlap  INTEGER NOT NULL DEFAULT 0 CHECK (in_overlap IN (0,1)),
    status      TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','assigned','done','partial','locked','refused','sick')),
    visited_at  TEXT,
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX ix_targets_ring_status ON targets(ring_id, status);

CREATE TABLE plans (
    id            TEXT PRIMARY KEY,
    district_id   TEXT NOT NULL REFERENCES districts(id),
    run_id        TEXT REFERENCES agent_runs(id),
    day_index     INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL CHECK (status IN ('draft','infeasible','approved','dispatched','superseded','rejected')),
    digest        TEXT NOT NULL CHECK (length(digest) = 64),   -- SHA-256 of the canonical plan
    plan_json     TEXT NOT NULL CHECK (json_valid(plan_json)),
    solver_status TEXT NOT NULL,
    score         INTEGER,
    bound         REAL,
    checks_json   TEXT NOT NULL CHECK (json_valid(checks_json)),  -- checker, perturbation, simulator
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX ix_plans_district_status ON plans(district_id, status, created_at);

-- Append-only ledger for approvals and dispatches: each row hashes the previous row.
CREATE TABLE ledger (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    district_id TEXT NOT NULL REFERENCES districts(id),
    kind        TEXT NOT NULL CHECK (kind IN ('approval_requested','approved','rejected','dispatch','dispatch_refused','revoked')),
    plan_id     TEXT NOT NULL REFERENCES plans(id),
    plan_digest TEXT NOT NULL CHECK (length(plan_digest) = 64),
    actor_id    TEXT,
    channel     TEXT NOT NULL,
    strength    TEXT NOT NULL CHECK (strength IN ('strong','weak','none')),
    detail_json TEXT NOT NULL CHECK (json_valid(detail_json)),
    prev_hash   TEXT NOT NULL,
    hash        TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;

-- Outbound and inbound messages as shown in the inbox / judge mode.
CREATE TABLE messages (
    id          TEXT PRIMARY KEY,
    district_id TEXT NOT NULL REFERENCES districts(id),
    direction   TEXT NOT NULL CHECK (direction IN ('in','out')),
    channel     TEXT NOT NULL,
    party       TEXT NOT NULL,          -- display name or team name, never a phone number
    body        TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('received','queued','sent','simulated','failed','blocked')),
    event_id    TEXT REFERENCES events(id),
    plan_id     TEXT REFERENCES plans(id),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX ix_messages_district_time ON messages(district_id, created_at);

-- Agent audit: every run, step and tool call.
CREATE TABLE agent_runs (
    id             TEXT PRIMARY KEY,
    district_id    TEXT NOT NULL REFERENCES districts(id),
    agent          TEXT NOT NULL,
    trigger        TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('running','succeeded','failed','stopped','blocked')),
    llm_mode       TEXT NOT NULL CHECK (llm_mode IN ('live','mock','replay','none')),
    model          TEXT,
    prompt_version TEXT,
    input_json     TEXT NOT NULL CHECK (json_valid(input_json)),
    output_json    TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
    error          TEXT,
    steps          INTEGER NOT NULL DEFAULT 0,
    tokens_in      INTEGER NOT NULL DEFAULT 0,
    tokens_out     INTEGER NOT NULL DEFAULT 0,
    cost_usd       REAL NOT NULL DEFAULT 0,
    started_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    ended_at       TEXT
);
CREATE INDEX ix_runs_district_time ON agent_runs(district_id, started_at);

CREATE TABLE agent_steps (
    id         INTEGER PRIMARY KEY,
    run_id     TEXT NOT NULL REFERENCES agent_runs(id),
    idx        INTEGER NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('plan','tool','observe','decide','final','error','guardrail')),
    summary    TEXT NOT NULL,
    data_json  TEXT CHECK (data_json IS NULL OR json_valid(data_json)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (run_id, idx)
);

CREATE TABLE tool_calls (
    id          INTEGER PRIMARY KEY,
    run_id      TEXT NOT NULL REFERENCES agent_runs(id),
    step_idx    INTEGER NOT NULL,
    tool        TEXT NOT NULL,
    args_json   TEXT NOT NULL CHECK (json_valid(args_json)),
    result_json TEXT CHECK (result_json IS NULL OR json_valid(result_json)),
    ok          INTEGER NOT NULL CHECK (ok IN (0,1)),
    error       TEXT,
    ms          INTEGER NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX ix_tool_calls_run ON tool_calls(run_id, step_idx);

CREATE TABLE guardrail_events (
    id          INTEGER PRIMARY KEY,
    district_id TEXT,
    run_id      TEXT REFERENCES agent_runs(id),
    event_id    TEXT REFERENCES events(id),
    rule        TEXT NOT NULL,
    action      TEXT NOT NULL CHECK (action IN ('blocked','flagged','redacted','rate_limited')),
    detail      TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX ix_guardrail_time ON guardrail_events(created_at);

-- Operations: kill switch, spend caps, simulated clock (demo "Next day").
CREATE TABLE ops_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

-- Request-level errors for observability (Layer 8).
CREATE TABLE app_errors (
    id         INTEGER PRIMARY KEY,
    request_id TEXT,
    path       TEXT,
    error      TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
