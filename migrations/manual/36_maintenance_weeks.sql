-- Asset Maintenance: an interval can be in weeks too. interval_months keeps both: 3 is every 3 months, -3 is every 3 weeks.
-- Only the rule of the column is changed; no existing schedule is.
BEGIN;

ALTER TABLE maintenance_schedules DROP CONSTRAINT IF EXISTS ck_maintenance_schedule_interval;
ALTER TABLE maintenance_schedules ADD CONSTRAINT ck_maintenance_schedule_interval
    CHECK (interval_months BETWEEN -60 AND 60 AND interval_months <> 0);

COMMIT;
