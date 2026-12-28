-- IT Asset Maintenance (Laboratory Custodian). A schedule says every how many months its items need maintenance and what
-- to do; an item (IT asset) follows one schedule at most and has its next due date. Every maintenance done is a record
-- of its own: it keeps the schedule's name as it was, so records stay complete when a schedule is changed or deleted.
-- Adds three tables only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS maintenance_schedules (
    schedule_id BIGSERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    interval_months SMALLINT NOT NULL,
    tasks TEXT,                                  -- the work to do, one task a line
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_maintenance_schedule_name CHECK (BTRIM(name) <> ''),
    CONSTRAINT ck_maintenance_schedule_interval CHECK (interval_months BETWEEN 1 AND 60)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_maintenance_schedules_name ON maintenance_schedules (LOWER(name));

-- The items of each schedule: one row an IT asset.
CREATE TABLE IF NOT EXISTS asset_maintenance (
    asset_id BIGINT PRIMARY KEY REFERENCES it_assets(asset_id) ON DELETE CASCADE,
    schedule_id BIGINT NOT NULL REFERENCES maintenance_schedules(schedule_id) ON DELETE CASCADE,
    next_due DATE NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_maintenance_due ON asset_maintenance (next_due);
CREATE INDEX IF NOT EXISTS idx_asset_maintenance_schedule ON asset_maintenance (schedule_id);

CREATE TABLE IF NOT EXISTS maintenance_records (
    record_id BIGSERIAL PRIMARY KEY,
    asset_id BIGINT NOT NULL REFERENCES it_assets(asset_id) ON DELETE CASCADE,
    done_on DATE NOT NULL,
    due_on DATE,                                 -- when it was due; empty: the item had no schedule
    schedule_name VARCHAR(150),
    work_done TEXT NOT NULL,
    condition VARCHAR(100),                      -- the item's condition after the maintenance
    performed_by VARCHAR(255) NOT NULL,
    remarks TEXT,
    recorded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    recorded_by_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_maintenance_record_work CHECK (BTRIM(work_done) <> ''),
    CONSTRAINT ck_maintenance_record_person CHECK (BTRIM(performed_by) <> '')
);
CREATE INDEX IF NOT EXISTS idx_maintenance_records_asset ON maintenance_records (asset_id, done_on DESC);
CREATE INDEX IF NOT EXISTS idx_maintenance_records_done ON maintenance_records (done_on DESC);

COMMIT;
