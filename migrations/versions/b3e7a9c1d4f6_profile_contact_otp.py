"""Profile changes: email and phone change codes and the pending value they confirm.

Revision ID: b3e7a9c1d4f6
Revises: a2d6f8b1c3e5
"""

from alembic import op

revision = "b3e7a9c1d4f6"
down_revision = "a2d6f8b1c3e5"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""ALTER TABLE user_otp_records ADD COLUMN IF NOT EXISTS otp_target VARCHAR(255)""",
    r"""ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose""",
    r"""ALTER TABLE user_otp_records ADD CONSTRAINT ck_user_otp_purpose CHECK (otp_purpose IN ('registration', 'registration_sms', 'password_reset', 'email_change', 'phone_change'))""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("DELETE FROM user_otp_records WHERE otp_purpose IN ('email_change', 'phone_change')")
    op.execute("ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose")
    op.execute("ALTER TABLE user_otp_records ADD CONSTRAINT ck_user_otp_purpose CHECK (otp_purpose IN ('registration', 'registration_sms', 'password_reset'))")
    op.execute("ALTER TABLE user_otp_records DROP COLUMN IF EXISTS otp_target")
