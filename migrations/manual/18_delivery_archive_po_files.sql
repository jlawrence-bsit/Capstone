-- Delivery records go to the Archive when deleted (soft delete, like events and proposals), and a record can hold
-- several purchase order files. Each record's single purchase order file moves into the new table; the old columns
-- stay (older backups still contain them) but are emptied. Safe to run more than once. Run after 17_event_id_prefix.sql.
BEGIN;

ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS deleted_by_name VARCHAR(255);
ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_deleted;
ALTER TABLE delivery_records ADD CONSTRAINT ck_delivery_record_deleted CHECK (is_deleted = (deleted_at IS NOT NULL));
CREATE INDEX IF NOT EXISTS idx_delivery_records_deleted ON delivery_records (is_deleted, deleted_at DESC);

-- Purchase order files of a delivery record, in the order they were uploaded.
CREATE TABLE IF NOT EXISTS delivery_po_files (
    file_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    file_name VARCHAR(255) NOT NULL,
    stored_name VARCHAR(255) NOT NULL,
    file_size BIGINT,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_delivery_po_file_stored UNIQUE (stored_name),
    CONSTRAINT ck_delivery_po_file_name CHECK (BTRIM(file_name) <> '')
);
CREATE INDEX IF NOT EXISTS idx_delivery_po_files_record ON delivery_po_files (record_id, file_id);

INSERT INTO delivery_po_files (record_id, file_name, stored_name, file_size, uploaded_by, uploaded_at)
SELECT r.record_id, r.po_file_name, r.po_stored_name, r.po_file_size, r.updated_by, r.updated_at
FROM delivery_records r
WHERE r.po_stored_name IS NOT NULL AND BTRIM(COALESCE(r.po_file_name, '')) <> ''
  AND NOT EXISTS (SELECT 1 FROM delivery_po_files f WHERE f.stored_name = r.po_stored_name);

UPDATE delivery_records SET po_file_name = NULL, po_stored_name = NULL, po_file_size = NULL
WHERE po_stored_name IS NOT NULL;

COMMIT;
