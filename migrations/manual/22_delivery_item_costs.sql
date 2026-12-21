-- Delivery items get the columns of the purchase order: Unit Cost and AIP Ref. No. (Total is Qty x Unit Cost and is
-- not stored). Both are optional, so records saved before stay valid.
-- Safe to run more than once. Run after 21_acquisition_year.sql.
BEGIN;

ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS unit_cost NUMERIC(14, 2);
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS aip_ref_no VARCHAR(50);

ALTER TABLE delivery_items DROP CONSTRAINT IF EXISTS ck_delivery_item_unit_cost;
ALTER TABLE delivery_items ADD CONSTRAINT ck_delivery_item_unit_cost CHECK (unit_cost IS NULL OR unit_cost >= 0);

COMMENT ON COLUMN delivery_items.unit_cost IS 'Price of one unit, in pesos';
COMMENT ON COLUMN delivery_items.aip_ref_no IS 'Annual Investment Plan reference number';

COMMIT;
