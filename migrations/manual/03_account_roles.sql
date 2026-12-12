-- CCSFP Property Management: account roles and the Super Administrator
-- Idempotent and transactional: safe to run more than once. Run in pgAdmin 4 > Query Tool.
-- A database created from the current schema.sql does not need this script.
-- Existing users and records are not changed except for the role backfill below.

BEGIN;

-- 1. Account role: OPERATIONAL (default), ADMINISTRATOR, SUPER_ADMINISTRATOR.
ALTER TABLE users ADD COLUMN IF NOT EXISTS account_role VARCHAR(30) NOT NULL DEFAULT 'OPERATIONAL';

ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_account_role;
ALTER TABLE users
    ADD CONSTRAINT ck_users_account_role
    CHECK (account_role IN ('OPERATIONAL', 'ADMINISTRATOR', 'SUPER_ADMINISTRATOR'));

CREATE INDEX IF NOT EXISTS ix_users_account_role ON users (account_role);

-- The existing seeded administrator has the position "Administrator", which operational users
-- can never select. Administrators registered later receive the role from the application.
UPDATE users SET account_role = 'ADMINISTRATOR'
WHERE account_role = 'OPERATIONAL' AND position = 'Administrator';

-- 2. Username (used by the Super Administrator account).
ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(50);

CREATE UNIQUE INDEX IF NOT EXISTS uq_users_username_lower
    ON users (LOWER(username))
    WHERE username IS NOT NULL;

COMMIT;
