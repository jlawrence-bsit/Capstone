-- Supply Distribution (Supply and Property Officer): what was given out of the common-use supplies, when, and to how many
-- people, one row for each distribution and one for each of its items. A deleted one stays, marked, for the Archive.
-- left_over and lacking: how much of an item was not used, and how much more was needed.
-- stock_taken: what was subtracted from Common-Use Supplies, as [[record_id, quantity], ...], to give it back exactly.
-- Adds two tables only; no existing record is changed.
BEGIN;

CREATE TABLE IF NOT EXISTS supply_distributions (
    distribution_id BIGSERIAL PRIMARY KEY,
    distributed_on DATE NOT NULL,
    school_year VARCHAR(9) NOT NULL,
    semester VARCHAR(10) NOT NULL,
    served VARCHAR(10) NOT NULL,
    group_name VARCHAR(150) NOT NULL DEFAULT '',
    people INTEGER NOT NULL,
    remarks TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(255) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255),
    CONSTRAINT ck_supply_distribution_year CHECK (school_year ~ '^[0-9]{4}-[0-9]{4}$'),
    CONSTRAINT ck_supply_distribution_semester CHECK (semester IN ('FIRST', 'SECOND', 'SUMMER')),
    CONSTRAINT ck_supply_distribution_served CHECK (served IN ('EMPLOYEES', 'STUDENTS')),
    CONSTRAINT ck_supply_distribution_people CHECK (people > 0)
);
CREATE INDEX IF NOT EXISTS idx_supply_distributions_date ON supply_distributions (distributed_on DESC, distribution_id DESC);

CREATE TABLE IF NOT EXISTS supply_distribution_items (
    item_id BIGSERIAL PRIMARY KEY,
    distribution_id BIGINT NOT NULL REFERENCES supply_distributions(distribution_id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    unit VARCHAR(50) NOT NULL,
    quantity NUMERIC(14, 2) NOT NULL,
    left_over NUMERIC(14, 2) NOT NULL DEFAULT 0,
    lacking NUMERIC(14, 2) NOT NULL DEFAULT 0,
    stock_taken JSONB NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT ck_supply_distribution_item_name CHECK (BTRIM(name) <> '' AND BTRIM(unit) <> ''),
    CONSTRAINT ck_supply_distribution_item_quantity CHECK (quantity > 0 AND lacking >= 0 AND left_over >= 0 AND left_over <= quantity),
    CONSTRAINT ck_supply_distribution_item_taken CHECK (jsonb_typeof(stock_taken) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_supply_distribution_items ON supply_distribution_items (distribution_id, item_id);
ALTER TABLE supply_distributions ENABLE ROW LEVEL SECURITY;
ALTER TABLE supply_distribution_items ENABLE ROW LEVEL SECURITY;

COMMIT;
