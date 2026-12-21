-- Column names that say what they hold:
--   procurement_proposals.po_code      -> proposal_code         (the PROP ID, e.g. 2026-0001; "PO" means purchase order elsewhere)
--   delivery_items.aip_ref_no          -> aip_reference_number  (as reference_number in the AIP tables)
--   delivery_transactions.reference_no -> reference_number      (the reference number typed with a delivery)
-- Values, constraints, indexes and relationships are kept; only the names change.
-- Safe to run more than once. Run after 22_delivery_item_costs.sql.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'procurement_proposals' AND column_name = 'po_code') THEN
        ALTER TABLE procurement_proposals RENAME COLUMN po_code TO proposal_code;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_proposal_po_code') THEN
        ALTER TABLE procurement_proposals RENAME CONSTRAINT uq_proposal_po_code TO uq_proposal_code;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_proposal_po_code') THEN
        ALTER TABLE procurement_proposals RENAME CONSTRAINT ck_proposal_po_code TO ck_proposal_code;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'delivery_items' AND column_name = 'aip_ref_no') THEN
        ALTER TABLE delivery_items RENAME COLUMN aip_ref_no TO aip_reference_number;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'delivery_transactions' AND column_name = 'reference_no') THEN
        ALTER TABLE delivery_transactions RENAME COLUMN reference_no TO reference_number;
    END IF;
END $$;

-- New proposals get their PROP ID from this trigger function, which names the column.
CREATE OR REPLACE FUNCTION procurement_proposal_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.proposal_code IS NULL THEN
        NEW.proposal_code := procurement_next_code('procurement_proposals', 'proposal_code', NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

COMMENT ON COLUMN procurement_proposals.proposal_code IS 'The PROP ID shown to people, e.g. 2026-0001';
COMMENT ON COLUMN delivery_items.aip_reference_number IS 'Annual Investment Plan reference number';
COMMENT ON COLUMN delivery_transactions.reference_number IS 'Reference number typed with the delivery (older deliveries)';

COMMIT;
