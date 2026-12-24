-- Delivery and Acquisition (Supply and Property Officer): a delivery record starts from the documents it came with.
--
-- Delivery: the Notice of Delivery and the Expected Items List are uploaded and read; the details found on the notice
-- (reference numbers, dates and any other labelled value, whatever the supplier's template calls them) are kept in
-- delivery_records.notice_fields, and the expected items become the record's delivery_items, each with the other
-- columns of its row (details) and the cells as read (source_cells).
-- Acquisition: the list of the items actually delivered is uploaded, read, compared with the expected items and
-- confirmed; delivery_acquisitions keeps the findings and the comparison, delivery_received_rows the delivered rows.
-- Every uploaded file is kept in delivery_documents with what was read from it.
--
-- Only new columns and tables: existing records keep working as they are. Supplier and Category become optional,
-- because a Notice of Delivery need not name them. Safe to run more than once. Run after 25_proposal_number_prop_id.sql.
BEGIN;

ALTER TABLE delivery_records ALTER COLUMN supplier DROP NOT NULL;
ALTER TABLE delivery_records ALTER COLUMN category DROP NOT NULL;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS notice_fields JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS notice_text TEXT;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS acquisition_status VARCHAR(20);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_delivery_record_acquisition_status') THEN
        ALTER TABLE delivery_records ADD CONSTRAINT ck_delivery_record_acquisition_status
            CHECK (acquisition_status IS NULL OR acquisition_status IN ('AWAITING', 'VERIFIED', 'DISCREPANCY'));
    END IF;
END $$;

ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS item_no VARCHAR(30);
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS details JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS source_cells JSONB;
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS needs_review BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS delivery_acquisitions (
    acquisition_id      BIGSERIAL PRIMARY KEY,
    record_id           BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    result              VARCHAR(20) NOT NULL,
    findings            JSONB NOT NULL DEFAULT '[]'::jsonb,
    comparison          JSONB NOT NULL DEFAULT '{}'::jsonb,
    delivery_date       DATE,
    remarks             TEXT,
    discrepancy_reason  TEXT,
    follow_up           TEXT,
    confirmed_by        BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    confirmed_by_name   VARCHAR(200),
    confirmed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_delivery_acquisition_result CHECK (result IN ('COMPLETE', 'DISCREPANCY'))
);
CREATE INDEX IF NOT EXISTS idx_delivery_acquisitions_record ON delivery_acquisitions (record_id, confirmed_at);

CREATE TABLE IF NOT EXISTS delivery_documents (
    document_id     BIGSERIAL PRIMARY KEY,
    record_id       BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    acquisition_id  BIGINT REFERENCES delivery_acquisitions(acquisition_id) ON DELETE CASCADE,
    kind            VARCHAR(20) NOT NULL,
    file_name       VARCHAR(255) NOT NULL,
    stored_name     VARCHAR(255) NOT NULL,
    file_size       BIGINT,
    read_method     VARCHAR(60),
    extraction      JSONB NOT NULL DEFAULT '{}'::jsonb,
    uploaded_by     BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    uploaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_delivery_document_stored UNIQUE (stored_name),
    CONSTRAINT ck_delivery_document_kind CHECK (kind IN ('NOTICE', 'EXPECTED_LIST', 'DELIVERED_LIST')),
    CONSTRAINT ck_delivery_document_name CHECK (BTRIM(file_name) <> '')
);
CREATE INDEX IF NOT EXISTS idx_delivery_documents_record ON delivery_documents (record_id, document_id);

CREATE TABLE IF NOT EXISTS delivery_received_rows (
    row_id           BIGSERIAL PRIMARY KEY,
    acquisition_id   BIGINT NOT NULL REFERENCES delivery_acquisitions(acquisition_id) ON DELETE CASCADE,
    position         INTEGER NOT NULL,
    item_no          VARCHAR(30),
    description      VARCHAR(500) NOT NULL,
    quantity         INTEGER,
    unit             VARCHAR(30),
    details          JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_cells     JSONB,
    needs_review     BOOLEAN NOT NULL DEFAULT FALSE,
    matched_item_id  BIGINT REFERENCES delivery_items(item_id) ON DELETE SET NULL,
    match            VARCHAR(20),
    note             TEXT,
    CONSTRAINT ck_delivery_received_quantity CHECK (quantity IS NULL OR quantity >= 0),
    CONSTRAINT ck_delivery_received_description CHECK (BTRIM(description) <> ''),
    CONSTRAINT ck_delivery_received_match CHECK (match IS NULL OR match IN ('MATCH', 'SHORT', 'OVER', 'DIFFERENT', 'EXCESS'))
);
CREATE INDEX IF NOT EXISTS idx_delivery_received_rows_acquisition ON delivery_received_rows (acquisition_id, position);

-- Item descriptions from an items list can be long specifications (widening only: nothing saved changes).
ALTER TABLE delivery_items ALTER COLUMN item_name TYPE VARCHAR(500);

-- The deliveries an acquisition recorded (its RECEIVED entries in the item history).
ALTER TABLE delivery_transactions ADD COLUMN IF NOT EXISTS acquisition_id BIGINT
    REFERENCES delivery_acquisitions(acquisition_id) ON DELETE SET NULL;

COMMENT ON COLUMN delivery_records.notice_fields IS 'Details read from the Notice of Delivery: [{key, label, value, review}]';
COMMENT ON COLUMN delivery_records.acquisition_status IS 'AWAITING, VERIFIED or DISCREPANCY; NULL for records from before Delivery and Acquisition';
COMMENT ON TABLE delivery_documents IS 'Uploaded Notice of Delivery, Expected Items List and Delivered Items List files, with what was read';
COMMENT ON TABLE delivery_acquisitions IS 'One verified delivery: findings, comparison and the officer''s remarks';
COMMENT ON TABLE delivery_received_rows IS 'The rows of a Delivered Items List, as reviewed, and the expected item each matched';

COMMIT;
