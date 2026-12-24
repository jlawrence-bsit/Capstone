-- Delivery and Acquisition: each acquisition keeps the columns of its Delivered Items List, in the order of the
-- document, as delivery_records.item_columns does for the expected items (27_delivery_item_columns.sql):
-- [{"key": "no" | "description" | "quantity" | "unit" | null, "label": "..."}]. key null: another column; its value is
-- in delivery_received_rows.details under its label. '[]': the usual No., Description, Quantity, Unit.
BEGIN;

ALTER TABLE delivery_acquisitions ADD COLUMN IF NOT EXISTS item_columns JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE delivery_acquisitions DROP CONSTRAINT IF EXISTS ck_delivery_acquisition_item_columns;
ALTER TABLE delivery_acquisitions ADD CONSTRAINT ck_delivery_acquisition_item_columns CHECK (jsonb_typeof(item_columns) = 'array');

COMMIT;
