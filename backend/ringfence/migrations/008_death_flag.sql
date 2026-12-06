-- 008_death_flag: a report can say that someone died. RingFence keeps only this yes/no flag
-- (no names, no dates of death, no cause), so the console can raise a "death reported" warning.
ALTER TABLE cases ADD COLUMN death_reported INTEGER NOT NULL DEFAULT 0 CHECK (death_reported IN (0, 1));
