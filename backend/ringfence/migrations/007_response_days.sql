-- 007_response_days: stamp cases, rings and home visits with the response day (ops clock_day),
-- so the console can draw "cases and response by day". Triggers stamp every insert path at once
-- (console, agents, A2A, team replies, field app). Rows from before this migration stay NULL and
-- are shown as "day not recorded", never guessed.
ALTER TABLE cases ADD COLUMN day_index INTEGER;
ALTER TABLE rings ADD COLUMN day_index INTEGER;
ALTER TABLE targets ADD COLUMN visited_day INTEGER;

CREATE TRIGGER cases_stamp_day AFTER INSERT ON cases WHEN NEW.day_index IS NULL
BEGIN
    UPDATE cases SET day_index = COALESCE((SELECT CAST(value AS INTEGER) FROM ops_settings WHERE key = 'clock_day'), 0)
    WHERE id = NEW.id;
END;

CREATE TRIGGER rings_stamp_day AFTER INSERT ON rings WHEN NEW.day_index IS NULL
BEGIN
    UPDATE rings SET day_index = COALESCE((SELECT CAST(value AS INTEGER) FROM ops_settings WHERE key = 'clock_day'), 0)
    WHERE id = NEW.id;
END;

CREATE TRIGGER targets_stamp_visit_day AFTER UPDATE OF visited_at ON targets
BEGIN
    UPDATE targets SET visited_day = CASE WHEN NEW.visited_at IS NULL THEN NULL
        ELSE COALESCE((SELECT CAST(value AS INTEGER) FROM ops_settings WHERE key = 'clock_day'), 0) END
    WHERE id = NEW.id;
END;
