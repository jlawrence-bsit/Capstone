-- Laboratory Management > Components (Laboratory Custodian): the components added to, or removed from, the usual list of a PC.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 46_laboratory_items.sql.
BEGIN;

CREATE TABLE IF NOT EXISTS pc_components (
    component_id BIGSERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    component_group VARCHAR(30) NOT NULL,
    standard_key VARCHAR(40) UNIQUE,
    removed BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pc_components_name ON pc_components (LOWER(name));

ALTER TABLE pc_components ENABLE ROW LEVEL SECURITY;

COMMIT;
