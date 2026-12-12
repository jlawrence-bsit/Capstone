"""Account roles (operational / administrator / super administrator) and username.

Revision ID: e5b8c2f4a6d1
Revises: d7a3e9c1b5f2
"""

from alembic import op

revision = "e5b8c2f4a6d1"
down_revision = "d7a3e9c1b5f2"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""ALTER TABLE users ADD COLUMN IF NOT EXISTS account_role VARCHAR(30) NOT NULL DEFAULT 'OPERATIONAL'""",
    r"""ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_account_role""",
    r"""ALTER TABLE users
    ADD CONSTRAINT ck_users_account_role
    CHECK (account_role IN ('OPERATIONAL', 'ADMINISTRATOR', 'SUPER_ADMINISTRATOR'))""",
    r"""CREATE INDEX IF NOT EXISTS ix_users_account_role ON users (account_role)""",
    r"""UPDATE users SET account_role = 'ADMINISTRATOR'
WHERE account_role = 'OPERATIONAL' AND position = 'Administrator'""",
    r"""ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(50)""",
    r"""CREATE UNIQUE INDEX IF NOT EXISTS uq_users_username_lower
    ON users (LOWER(username))
    WHERE username IS NOT NULL""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("DROP INDEX IF EXISTS uq_users_username_lower")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS username")
    op.execute("DROP INDEX IF EXISTS ix_users_account_role")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_account_role")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS account_role")
