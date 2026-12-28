-- Property and MOOE, and Common-Use Supplies (Supply and Property Officer): the records imported from files. A record
-- keeps the columns of its file, in their order: [["Property No.", "2024-001"], ["Description", "Office chair"], ...].
-- Adds one table only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS property_records (
    record_id BIGSERIAL PRIMARY KEY,
    section VARCHAR(20) NOT NULL,
    cells JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_property_record_section CHECK (section IN ('PROPERTY_MOOE', 'COMMON_USE')),
    CONSTRAINT ck_property_record_cells CHECK (jsonb_typeof(cells) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_property_records_section ON property_records (section, record_id);

COMMIT;
