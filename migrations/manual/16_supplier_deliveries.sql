-- Delivery Monitoring by supplier: one delivery_records row per supplier and category, holding many delivery_items,
-- each with its own delivery_transactions. The delivery status is worked out from the items and is never stored.
-- Every existing delivery item becomes a record of its own, with its history. Back up first: the columns that moved
-- to the record are dropped from delivery_items. Safe to run more than once. Run after 15_independent_deletes.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS delivery_records (
    record_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    delivery_code VARCHAR(20) NOT NULL,                   -- e.g. DEL-2026-001 (set by trigger)
    po_reference_no VARCHAR(100),                 -- kept from older records
    po_file_name VARCHAR(255),                    -- uploaded purchase order document
    po_stored_name VARCHAR(255),
    po_file_size BIGINT,
    supplier VARCHAR(200) NOT NULL,
    category VARCHAR(150) NOT NULL,
    expected_date DATE,
    receiving_office VARCHAR(150),
    remarks TEXT,
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_delivery_record_code UNIQUE (delivery_code),
    CONSTRAINT ck_delivery_record_code CHECK (delivery_code ~ '^DEL-[0-9]{4}-[0-9]{3,}$'),
    CONSTRAINT ck_delivery_record_supplier CHECK (BTRIM(supplier) <> ''),
    CONSTRAINT ck_delivery_record_category CHECK (BTRIM(category) <> '')
);

ALTER TABLE delivery_records
    ADD COLUMN IF NOT EXISTS po_file_name VARCHAR(255),
    ADD COLUMN IF NOT EXISTS po_stored_name VARCHAR(255),
    ADD COLUMN IF NOT EXISTS po_file_size BIGINT;

-- Databases where this script ran while the ID was still called PO ID: PO-2026-001 becomes DEL-2026-001.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'delivery_records' AND column_name = 'po_id') THEN
        DROP TRIGGER IF EXISTS trg_delivery_record_set_po_id ON delivery_records;
        DROP FUNCTION IF EXISTS delivery_record_set_po_id();
        DROP FUNCTION IF EXISTS delivery_next_po_id(TIMESTAMPTZ);
        ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_po_id;
        ALTER TABLE delivery_records RENAME COLUMN po_id TO delivery_code;
        ALTER TABLE delivery_records RENAME CONSTRAINT uq_delivery_record_po_id TO uq_delivery_record_code;
        UPDATE delivery_records SET delivery_code = 'DEL-' || SUBSTRING(delivery_code FROM 4);
        ALTER TABLE delivery_records ADD CONSTRAINT ck_delivery_record_code CHECK (delivery_code ~ '^DEL-[0-9]{4}-[0-9]{3,}$');
    END IF;
END $$;

-- Next Delivery ID of the year (Manila time): DEL-2026-001, DEL-2026-002, ...
CREATE OR REPLACE FUNCTION delivery_next_code(created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    prefix TEXT := 'DEL-' || to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY') || '-';
    nxt INTEGER;
BEGIN
    -- One writer at a time per year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext('delivery_records:' || prefix));
    SELECT COALESCE(MAX(SUBSTRING(delivery_code FROM 10)::INTEGER), 0) + 1 INTO nxt
        FROM delivery_records WHERE delivery_code LIKE prefix || '%';
    RETURN prefix || LPAD(nxt::TEXT, GREATEST(3, LENGTH(nxt::TEXT)), '0');
END;
$fn$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION delivery_record_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.delivery_code IS NULL THEN
        NEW.delivery_code := delivery_next_code(NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_delivery_record_set_code ON delivery_records;
CREATE TRIGGER trg_delivery_record_set_code BEFORE INSERT ON delivery_records
    FOR EACH ROW EXECUTE FUNCTION delivery_record_set_code();

ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS record_id BIGINT REFERENCES delivery_records(record_id) ON DELETE CASCADE;

-- A delivery entered by mistake is reversed by a second transaction, so the history is never overwritten.
ALTER TABLE delivery_transactions
    ADD COLUMN IF NOT EXISTS reverses_id BIGINT REFERENCES delivery_transactions(transaction_id) ON DELETE CASCADE;
ALTER TABLE delivery_transactions DROP CONSTRAINT IF EXISTS ck_delivery_tx_action;
ALTER TABLE delivery_transactions ADD CONSTRAINT ck_delivery_tx_action
    CHECK (action IN ('CREATED', 'UPDATED', 'RECEIVED', 'CONFIRMED', 'CORRECTED', 'REVERSED'));
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_tx_reverses ON delivery_transactions (reverses_id);

-- Existing items (only while the old columns are still there).
DO $$
DECLARE
    it RECORD;
    new_id BIGINT;
    recorded INTEGER;
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'delivery_items' AND column_name = 'item_type') THEN
        FOR it IN
            SELECT d.*, p.po_code FROM delivery_items d
            LEFT JOIN procurement_proposals p ON p.proposal_id = d.proposal_id
            WHERE d.record_id IS NULL ORDER BY d.created_at, d.item_id
        LOOP
            INSERT INTO delivery_records (po_reference_no, supplier, category, expected_date, receiving_office, remarks,
                                          created_by, updated_by, created_at, updated_at)
            VALUES (CASE WHEN it.po_code IS NOT NULL THEN 'PROP ID ' || it.po_code END,
                    COALESCE(NULLIF(BTRIM(it.supplier), ''), 'Not recorded'),
                    CASE it.item_type WHEN 'PROPERTY' THEN 'Property' ELSE 'Supply' END,
                    COALESCE(it.revised_expected_date, it.expected_date), it.receiving_office,
                    NULLIF(CONCAT_WS(E'\n', NULLIF(BTRIM(it.remarks), ''),
                        'Delay: ' || NULLIF(BTRIM(it.delay_reason), ''),
                        CASE WHEN it.stage = 'BIDDING' THEN 'Bidding status: ' || INITCAP(it.status) END), ''),
                    it.created_by, it.updated_by, it.created_at, it.updated_at)
            RETURNING record_id INTO new_id;
            UPDATE delivery_items SET record_id = new_id WHERE item_id = it.item_id;

            -- Quantities recorded before there was a history get one entry, so the history adds up to the total.
            SELECT COALESCE(SUM(quantity), 0) INTO recorded FROM delivery_transactions WHERE item_id = it.item_id;
            IF recorded <> it.delivered_quantity THEN
                INSERT INTO delivery_transactions (item_id, action, new_status, quantity, delivered_total, delivery_date,
                                                   received_by, reference_no, remarks, created_at)
                VALUES (it.item_id, 'CORRECTED', it.status, it.delivered_quantity - recorded, it.delivered_quantity,
                        it.actual_delivery_date, it.received_by, it.reference_no,
                        'Recorded before delivery transactions were kept.', it.updated_at);
            END IF;
        END LOOP;

        ALTER TABLE delivery_items
            DROP COLUMN item_type, DROP COLUMN supplier, DROP COLUMN stage, DROP COLUMN status,
            DROP COLUMN expected_date, DROP COLUMN remarks, DROP COLUMN proposal_id, DROP COLUMN receiving_office,
            DROP COLUMN delay_reason, DROP COLUMN revised_expected_date, DROP COLUMN actual_delivery_date,
            DROP COLUMN received_by, DROP COLUMN reference_no, DROP COLUMN confirmed_at, DROP COLUMN confirmed_by;
    END IF;
END $$;

ALTER TABLE delivery_items ALTER COLUMN record_id SET NOT NULL;
ALTER TABLE delivery_transactions DROP COLUMN IF EXISTS previous_status, DROP COLUMN IF EXISTS new_status;
DROP INDEX IF EXISTS uq_delivery_tx_reference;

CREATE INDEX IF NOT EXISTS idx_delivery_items_record ON delivery_items (record_id);
CREATE INDEX IF NOT EXISTS idx_delivery_records_updated ON delivery_records (updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_records_expected ON delivery_records (expected_date);

COMMIT;
