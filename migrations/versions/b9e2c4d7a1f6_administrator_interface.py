"""Administrator interface: account statuses, log categories, positions, system name.

Revision ID: b9e2c4d7a1f6
Revises: 6d8a4f2c9b31
"""

from alembic import op

revision = "b9e2c4d7a1f6"
down_revision = "6d8a4f2c9b31"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    """ALTER TABLE user_account_status
    ADD COLUMN IF NOT EXISTS status_reason TEXT""",
    """ALTER TABLE user_account_status
    DROP CONSTRAINT IF EXISTS ck_user_account_status""",
    """ALTER TABLE user_account_status
    ADD CONSTRAINT ck_user_account_status
    CHECK (account_status IN ('Pending', 'Approved', 'Rejected', 'Inactive', 'Suspended'))""",
    """ALTER TABLE admin_activity_logs
    ADD COLUMN IF NOT EXISTS category VARCHAR(20) NOT NULL DEFAULT 'ADMIN'""",
    """ALTER TABLE admin_activity_logs
    ADD COLUMN IF NOT EXISTS ip_address VARCHAR(45)""",
    """CREATE INDEX IF NOT EXISTS ix_admin_activity_logs_category
    ON admin_activity_logs (category)""",
    """ALTER TABLE system_color
    ADD COLUMN IF NOT EXISTS system_name VARCHAR(100)""",
    """CREATE TABLE IF NOT EXISTS registration_positions (
    position_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    color VARCHAR(7) NOT NULL DEFAULT '#475569',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_registration_position_name CHECK (NULLIF(BTRIM(name), '') IS NOT NULL),
    CONSTRAINT ck_registration_position_color CHECK (color ~ '^#[0-9A-Fa-f]{6}$')
)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_registration_positions_name_lower
    ON registration_positions (LOWER(name))""",
    """INSERT INTO registration_positions (name, color, sort_order)
VALUES
    ('Laboratory Custodian', '#0F766E', 1),
    ('Supply and Property Officer', '#B45309', 2),
    ('Procurement Officer', '#1D4ED8', 3)
ON CONFLICT DO NOTHING""",
    """INSERT INTO registration_positions (name, color, is_active, sort_order)
SELECT DISTINCT u.position, '#475569', FALSE, 100
FROM users u
WHERE NOT EXISTS (
    SELECT 1 FROM registration_positions rp WHERE LOWER(rp.name) = LOWER(u.position)
)
ON CONFLICT DO NOTHING""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("UPDATE user_account_status SET account_status = 'Rejected' WHERE account_status IN ('Inactive', 'Suspended')")
    op.execute("ALTER TABLE user_account_status DROP CONSTRAINT IF EXISTS ck_user_account_status")
    op.execute(
        "ALTER TABLE user_account_status ADD CONSTRAINT ck_user_account_status "
        "CHECK (account_status IN ('Pending', 'Approved', 'Rejected'))"
    )
    op.execute("ALTER TABLE user_account_status DROP COLUMN IF EXISTS status_reason")
    op.execute("DROP INDEX IF EXISTS ix_admin_activity_logs_category")
    op.execute("ALTER TABLE admin_activity_logs DROP COLUMN IF EXISTS ip_address")
    op.execute("ALTER TABLE admin_activity_logs DROP COLUMN IF EXISTS category")
    op.execute("ALTER TABLE system_color DROP COLUMN IF EXISTS system_name")
    op.execute("DROP TABLE IF EXISTS registration_positions")
