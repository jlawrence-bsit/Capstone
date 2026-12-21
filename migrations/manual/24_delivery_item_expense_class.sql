-- Delivery items keep the expense class of the proposal they were imported from (Import from Proposal):
-- MOOE, PS, CO or any other class written in the proposal's Category column. Optional, so items typed by hand and
-- records saved before stay valid. Not the record's Category Name (delivery_records.category), which is separate.
-- Safe to run more than once. Run after 23_descriptive_column_names.sql.
BEGIN;

ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS expense_class VARCHAR(50);

COMMENT ON COLUMN delivery_items.expense_class IS 'Expense class from the proposal, e.g. MOOE, PS or CO';

COMMIT;
