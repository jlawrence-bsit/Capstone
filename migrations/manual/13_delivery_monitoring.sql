-- Delivery Monitoring: property and supply items in Bidding or On Delivery. Safe to run more than once.
-- Run after 12_rename_events_table.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS delivery_items (
    item_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_name VARCHAR(200) NOT NULL,
    item_type VARCHAR(20) NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    unit VARCHAR(30),
    supplier VARCHAR(200),
    stage VARCHAR(20) NOT NULL DEFAULT 'BIDDING',
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    expected_date DATE,
    remarks TEXT,
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_delivery_item_name CHECK (BTRIM(item_name) <> ''),
    CONSTRAINT ck_delivery_item_type CHECK (item_type IN ('PROPERTY', 'SUPPLY')),
    CONSTRAINT ck_delivery_item_quantity CHECK (quantity > 0),
    CONSTRAINT ck_delivery_item_stage_status CHECK (
        (stage = 'BIDDING' AND status IN ('OPEN', 'EVALUATION', 'AWARDED', 'FAILED'))
        OR (stage = 'ON_DELIVERY' AND status IN ('IN_TRANSIT', 'DELAYED', 'PARTIAL', 'DELIVERED'))
    )
);

CREATE INDEX IF NOT EXISTS idx_delivery_items_stage ON delivery_items (stage, updated_at DESC);

COMMIT;
