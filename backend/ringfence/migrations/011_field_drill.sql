-- 011_field_drill: field drills (testers walk real streets with SYNTHETIC cases) and the phone's
-- position with each visit recorded in the field app.
--
-- drills       : one row per drill. Cases, rings and teams it made are listed in drill_items, so
--                ending the drill can revoke exactly its phone codes and close exactly its rings.
-- drill_items  : 'case', 'ring', 'team' = made by the drill; 'paused_team' = a district team that
--                was switched off for the drill (so a re-plan uses only drill teams) and is
--                switched back on when the drill ends.
-- field_visits : one row per building a field-app batch changed. lat/lon/accuracy_m are the
--                phone's own GPS fix at the tap, only when the phone sent one; dist_m is the
--                distance from that fix to the building's centroid, computed by the server.
--                offline = 1 when the phone says the tap was saved without a connection.

CREATE TABLE drills (
    id            TEXT PRIMARY KEY,
    district_id   TEXT NOT NULL REFERENCES districts(id),
    name          TEXT NOT NULL,
    centre_lat    REAL NOT NULL CHECK (centre_lat BETWEEN -90 AND 90),
    centre_lon    REAL NOT NULL CHECK (centre_lon BETWEEN -180 AND 180),
    radius_m      REAL NOT NULL CHECK (radius_m BETWEEN 50 AND 500),
    team_count    INTEGER NOT NULL CHECK (team_count BETWEEN 1 AND 4),
    case_count    INTEGER NOT NULL CHECK (case_count BETWEEN 1 AND 5),
    plan_id       TEXT REFERENCES plans(id),
    notes_json    TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(notes_json)),
    created_by    TEXT REFERENCES people(id),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ended_at      TEXT,
    ended_by      TEXT REFERENCES people(id)
);
CREATE INDEX ix_drills_district ON drills(district_id, created_at);

CREATE TABLE drill_items (
    drill_id  TEXT NOT NULL REFERENCES drills(id),
    kind      TEXT NOT NULL CHECK (kind IN ('case','ring','team','paused_team')),
    ref_id    TEXT NOT NULL,
    PRIMARY KEY (drill_id, kind, ref_id)
);
CREATE INDEX ix_drill_items_ref ON drill_items(kind, ref_id);

CREATE TABLE field_visits (
    id          INTEGER PRIMARY KEY,
    event_id    TEXT NOT NULL REFERENCES events(id),
    team_id     TEXT NOT NULL REFERENCES teams(id),
    target_id   INTEGER NOT NULL REFERENCES targets(id),
    status      TEXT NOT NULL,
    phone_at    TEXT,               -- the phone's clock at the tap (informational; phone clocks drift)
    received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    offline     INTEGER NOT NULL DEFAULT 0 CHECK (offline IN (0,1)),
    lat         REAL CHECK (lat IS NULL OR lat BETWEEN -90 AND 90),
    lon         REAL CHECK (lon IS NULL OR lon BETWEEN -180 AND 180),
    accuracy_m  REAL CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
    dist_m      REAL CHECK (dist_m IS NULL OR dist_m >= 0),
    CHECK ((lat IS NULL) = (lon IS NULL))
);
CREATE INDEX ix_field_visits_team ON field_visits(team_id, received_at);
