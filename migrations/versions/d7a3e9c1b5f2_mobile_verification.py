"""Mobile number, independent mobile verification and SMS OTP purpose/channel.

Revision ID: d7a3e9c1b5f2
Revises: b9e2c4d7a1f6
"""

from alembic import op

revision = "d7a3e9c1b5f2"
down_revision = "b9e2c4d7a1f6"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_number VARCHAR(20)""",
    r"""ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_phone_format""",
    r"""ALTER TABLE users
    ADD CONSTRAINT ck_users_phone_format
    CHECK (phone_number IS NULL OR phone_number ~ '^\+639[0-9]{9}$')""",
    r"""CREATE INDEX IF NOT EXISTS ix_users_phone_number ON users (phone_number)""",
    r"""ALTER TABLE user_authentication ADD COLUMN IF NOT EXISTS phone_verified_at TIMESTAMPTZ""",
    r"""ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose""",
    r"""ALTER TABLE user_otp_records
    ADD CONSTRAINT ck_user_otp_purpose
    CHECK (otp_purpose IN ('registration', 'registration_sms', 'password_reset'))""",
    r"""ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_channel""",
    r"""ALTER TABLE notifications
    ADD CONSTRAINT ck_notification_channel
    CHECK (channel IN ('IN_SYSTEM', 'EMAIL', 'SMS'))""",
    r"""ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_recipient""",
    r"""ALTER TABLE notifications
    ADD CONSTRAINT ck_notification_recipient
    CHECK (
        (channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL)
        OR (channel = 'EMAIL' AND recipient_email IS NOT NULL)
        OR (channel = 'SMS' AND recipient_user_id IS NOT NULL)
    )""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_recipient")
    op.execute("DELETE FROM notifications WHERE channel = 'SMS'")
    op.execute("ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_channel")
    op.execute("ALTER TABLE notifications ADD CONSTRAINT ck_notification_channel CHECK (channel IN ('IN_SYSTEM', 'EMAIL'))")
    op.execute(
        "ALTER TABLE notifications ADD CONSTRAINT ck_notification_recipient CHECK ("
        "(channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL) OR (channel = 'EMAIL' AND recipient_email IS NOT NULL))"
    )
    op.execute("DELETE FROM user_otp_records WHERE otp_purpose = 'registration_sms'")
    op.execute("ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose")
    op.execute("ALTER TABLE user_otp_records ADD CONSTRAINT ck_user_otp_purpose CHECK (otp_purpose IN ('registration', 'password_reset'))")
    op.execute("ALTER TABLE user_authentication DROP COLUMN IF EXISTS phone_verified_at")
    op.execute("DROP INDEX IF EXISTS ix_users_phone_number")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_phone_format")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS phone_number")
