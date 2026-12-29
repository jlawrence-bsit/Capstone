-- Archive of the Laboratory Custodian: a deleted laboratory, maintenance or maintenance record, kept whole in data so it can
-- be restored as it was. It leaves its own tables when it is deleted, and this row goes when it is restored or permanently deleted.
-- Adds one table only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS deleted_records (
    deleted_id BIGSERIAL PRIMARY KEY,
    kind VARCHAR(30) NOT NULL,
    title VARCHAR(255) NOT NULL,
    summary VARCHAR(500) NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    data JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255) NOT NULL,
    CONSTRAINT ck_deleted_record_kind CHECK (kind IN ('LABORATORY', 'MAINTENANCE', 'MAINTENANCE_RECORD')),
    CONSTRAINT ck_deleted_record_data CHECK (jsonb_typeof(data) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_deleted_records_kind ON deleted_records (kind, deleted_at DESC);
ALTER TABLE deleted_records ENABLE ROW LEVEL SECURITY;

COMMIT;
