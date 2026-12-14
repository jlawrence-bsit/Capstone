-- Delivery Monitoring tracking: ordered / delivered quantities, receiving details, delay reasons, final
-- confirmation, and a history of every delivery transaction (with optional proof of delivery).
-- delivery_items.quantity is the Ordered Quantity. Safe to run more than once. Run after 13_delivery_monitoring.sql.
BEGIN;

ALTER TABLE delivery_items
    ADD COLUMN IF NOT EXISTS delivered_quantity INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS proposal_id BIGINT REFERENCES procurement_proposals(proposal_id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS receiving_office VARCHAR(150),
    ADD COLUMN IF NOT EXISTS delay_reason TEXT,
    ADD COLUMN IF NOT EXISTS revised_expected_date DATE,
    ADD COLUMN IF NOT EXISTS actual_delivery_date DATE,
    ADD COLUMN IF NOT EXISTS received_by VARCHAR(150),
    ADD COLUMN IF NOT EXISTS reference_no VARCHAR(100),
    ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS confirmed_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL;

-- Existing records: a Delivered item counts as fully received; a Delayed item without a reason gets one.
UPDATE delivery_items SET delivered_quantity = quantity WHERE status = 'DELIVERED' AND delivered_quantity <> quantity;
UPDATE delivery_items SET delay_reason = 'Not recorded (set before delay reasons were required).'
    WHERE status = 'DELAYED' AND BTRIM(COALESCE(delay_reason, '')) = '';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_delivery_item_delivered') THEN
        ALTER TABLE delivery_items ADD CONSTRAINT ck_delivery_item_delivered
            CHECK (delivered_quantity >= 0 AND delivered_quantity <= quantity);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_delivery_item_final') THEN
        ALTER TABLE delivery_items ADD CONSTRAINT ck_delivery_item_final
            CHECK (status <> 'DELIVERED' OR delivered_quantity = quantity);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_delivery_item_delay_reason') THEN
        ALTER TABLE delivery_items ADD CONSTRAINT ck_delivery_item_delay_reason
            CHECK (status <> 'DELAYED' OR BTRIM(COALESCE(delay_reason, '')) <> '');
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_delivery_items_proposal ON delivery_items (proposal_id);

CREATE TABLE IF NOT EXISTS delivery_transactions (
    transaction_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id BIGINT NOT NULL REFERENCES delivery_items(item_id) ON DELETE CASCADE,
    action VARCHAR(20) NOT NULL,
    previous_status VARCHAR(30),
    new_status VARCHAR(30) NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 0,          -- delivered in this transaction (a correction may be negative)
    delivered_total INTEGER NOT NULL DEFAULT 0,   -- delivered quantity after this transaction
    delivery_date DATE,
    received_by VARCHAR(150),
    receiving_office VARCHAR(150),
    reference_no VARCHAR(100),
    remarks TEXT,
    proof_file_name VARCHAR(255),
    proof_stored_name VARCHAR(255),
    proof_file_size BIGINT,
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_delivery_tx_action CHECK (action IN ('CREATED', 'UPDATED', 'RECEIVED', 'CONFIRMED', 'CORRECTED')),
    CONSTRAINT ck_delivery_tx_total CHECK (delivered_total >= 0)
);

CREATE INDEX IF NOT EXISTS idx_delivery_tx_item ON delivery_transactions (item_id, created_at DESC);
-- One delivery receipt per reference number on an item (stops the same receipt being recorded twice).
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_tx_reference
    ON delivery_transactions (item_id, UPPER(reference_no))
    WHERE reference_no IS NOT NULL AND action IN ('RECEIVED', 'CONFIRMED');

COMMIT;
