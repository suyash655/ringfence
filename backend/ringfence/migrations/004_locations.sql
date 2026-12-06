-- 004_locations: districts anywhere in the world, found with OpenStreetMap search.
-- language     : the language RingFence writes outbound messages in (en, pt, fr, es, sw),
--                set from the country, the officer can change it.
-- policy_json  : the country profile used for this district (SOP source, data-protection law,
--                what is and is not verified). See backend/ringfence/policy.py.
-- geo_context  : words added to place searches inside this district ("Beira, Mozambique").
-- data_mode    : 'replay' = geocode from recordings (offline demo), 'live' = call Nominatim.
-- source       : 'seed' (the Munhava demo) or 'search' (made by the officer from a place search).
ALTER TABLE districts ADD COLUMN country_name TEXT;
ALTER TABLE districts ADD COLUMN language TEXT NOT NULL DEFAULT 'en';
ALTER TABLE districts ADD COLUMN policy_json TEXT CHECK (policy_json IS NULL OR json_valid(policy_json));
ALTER TABLE districts ADD COLUMN geo_context TEXT;
ALTER TABLE districts ADD COLUMN data_mode TEXT NOT NULL DEFAULT 'replay';
ALTER TABLE districts ADD COLUMN source TEXT NOT NULL DEFAULT 'seed';
ALTER TABLE districts ADD COLUMN centre_lat REAL;
ALTER TABLE districts ADD COLUMN centre_lon REAL;
UPDATE districts SET language='pt', country_name='Mozambique', geo_context='Beira, Mozambique' WHERE country='MZ';

-- Who created, switched to, or changed the SOP or language of a district, and when (append-only).
CREATE TABLE district_changes (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    district_id TEXT NOT NULL REFERENCES districts(id),
    actor_id    TEXT,
    kind        TEXT NOT NULL CHECK (kind IN ('created','switched','sop_changed','language_changed')),
    detail_json TEXT NOT NULL CHECK (json_valid(detail_json)),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE TRIGGER district_changes_no_update BEFORE UPDATE ON district_changes BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER district_changes_no_delete BEFORE DELETE ON district_changes BEGIN SELECT RAISE(ABORT, 'append-only'); END;
