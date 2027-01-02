-- Transfer Report (Laboratory Custodian): the proof of a transfer (images and PDF files), kept in the database so that every computer can open it.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 47_pc_components.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS equipment_transfer_files (
    file_id BIGSERIAL PRIMARY KEY,
    transfer_id BIGINT NOT NULL REFERENCES equipment_transfers (transfer_id) ON DELETE CASCADE,
    file_name VARCHAR(255) NOT NULL,
    file_size INTEGER NOT NULL,
    body BYTEA NOT NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    uploaded_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    uploaded_by_name VARCHAR(255) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equipment_transfer_files_transfer ON equipment_transfer_files (transfer_id);

ALTER TABLE equipment_transfer_files ENABLE ROW LEVEL SECURITY;

COMMIT;
