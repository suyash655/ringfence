-- 009_treatment_points: where to send a sick person. Loaded from OpenStreetMap (hospitals, clinics,
-- health posts) for any district, then checked by the officer: switch a wrong one off, add a
-- cholera treatment centre or oral rehydration point by hand (source 'officer').
CREATE TABLE treatment_points (
    id          TEXT PRIMARY KEY,
    district_id TEXT NOT NULL REFERENCES districts(id),
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    lat         REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon         REAL NOT NULL CHECK (lon BETWEEN -180 AND 180),
    source      TEXT NOT NULL CHECK (source IN ('osm', 'officer')),
    osm_ref     TEXT,
    active      INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    note        TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE (district_id, osm_ref)
);
CREATE INDEX ix_treatment_points_district ON treatment_points(district_id, active);
