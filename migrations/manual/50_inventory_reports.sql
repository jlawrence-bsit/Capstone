-- Inventory Report (Laboratory Custodian): the reports that were saved, each with the items and their values as they were on that day.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 49_transfer_report_numbers.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS inventory_reports (
    report_id BIGSERIAL PRIMARY KEY,
    report_year INTEGER NOT NULL,
    item_count INTEGER NOT NULL,
    columns_json TEXT NOT NULL,
    rows_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(255) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inventory_reports_date ON inventory_reports (created_at DESC, report_id DESC);

ALTER TABLE inventory_reports ENABLE ROW LEVEL SECURITY;

COMMIT;
