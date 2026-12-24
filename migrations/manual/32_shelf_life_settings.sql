-- IT Asset Management: the shelf life of an IT asset (years from its acquisition year) and how many years before its
-- end the Laboratory Custodian is reminded are set by the Administrator (System Configuration > IT Asset Shelf Life)
-- instead of being fixed in the code. Kept on the one system settings row (system_color, id = 1) with the system name;
-- the defaults are the values used until now (5 years, reminded 2 years before).
BEGIN;

ALTER TABLE system_color ADD COLUMN IF NOT EXISTS shelf_life_years SMALLINT NOT NULL DEFAULT 5;
ALTER TABLE system_color ADD COLUMN IF NOT EXISTS shelf_life_reminder_years SMALLINT NOT NULL DEFAULT 2;
ALTER TABLE system_color DROP CONSTRAINT IF EXISTS ck_system_shelf_life_years;
ALTER TABLE system_color ADD CONSTRAINT ck_system_shelf_life_years CHECK (shelf_life_years BETWEEN 1 AND 30);
ALTER TABLE system_color DROP CONSTRAINT IF EXISTS ck_system_shelf_life_reminder_years;
ALTER TABLE system_color ADD CONSTRAINT ck_system_shelf_life_reminder_years
    CHECK (shelf_life_reminder_years >= 0 AND shelf_life_reminder_years < shelf_life_years);

COMMIT;
