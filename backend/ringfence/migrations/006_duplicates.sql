-- 006_duplicates: flag reports that are probably the same sick person reported twice.
-- The case is still stored (nothing is lost); it just cannot get a second ring until the officer
-- says it is a different person or closes it as a duplicate.
ALTER TABLE cases ADD COLUMN duplicate_of TEXT REFERENCES cases(id);
ALTER TABLE cases ADD COLUMN duplicate_reason TEXT;
CREATE INDEX ix_cases_district_reported ON cases(district_id, reported_at);
