-- Delivery and Acquisition: no supplier is recorded any more, and each record keeps the columns of its items table.
--
-- * delivery_records.supplier is dropped, with its check. Notices and issue slips are read for their own details
--   (notice_fields); the supplier is not one of them. Older backups that still hold the column are accepted
--   (services/backup_service.REMOVED_COLUMNS).
-- * delivery_records.item_columns: the columns of the items table, in the order of the document, so any layout can be
--   shown as it was read: [{"key": "no" | "description" | "quantity" | "unit" | null, "label": "Stock No."}, ...].
--   key null: another column (Stock No., Remarks, a second Quantity...); its value is in delivery_items.details under
--   its label. '[]': the usual No., Description, Quantity, Unit (records made before this).
BEGIN;

ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_supplier;
ALTER TABLE delivery_records DROP COLUMN IF EXISTS supplier;

ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS item_columns JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_item_columns;
ALTER TABLE delivery_records ADD CONSTRAINT ck_delivery_record_item_columns CHECK (jsonb_typeof(item_columns) = 'array');

COMMIT;
