-- Import & Export History: one row for every file imported to or exported from the system. The file itself is kept in
-- uploads/transfer_history under stored_name. filters (exports): the filters the list had, [["Status", "Pending"], ...].
-- Adds one table only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS transfer_history (
    transfer_id BIGSERIAL PRIMARY KEY,
    kind VARCHAR(10) NOT NULL,
    role VARCHAR(100) NOT NULL,
    page VARCHAR(100) NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    stored_name VARCHAR(255),
    file_size BIGINT,
    total_rows INTEGER NOT NULL DEFAULT 0,
    added_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    filters JSONB NOT NULL DEFAULT '[]'::jsonb,
    done_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    done_by_name VARCHAR(255) NOT NULL,
    done_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_transfer_history_stored UNIQUE (stored_name),
    CONSTRAINT ck_transfer_history_kind CHECK (kind IN ('IMPORT', 'EXPORT'))
);
CREATE INDEX IF NOT EXISTS idx_transfer_history_role ON transfer_history (LOWER(role), done_at DESC);
CREATE INDEX IF NOT EXISTS idx_transfer_history_at ON transfer_history (done_at DESC);

COMMIT;
