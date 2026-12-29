"""Mobile numbers and text messages are removed. Notifications in the system and emails stay.

Runs the same statements as migrations/manual/42_remove_sms_and_phone.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a8c4e2f6b9d1
Revises: c5e1a8d3f7b2
"""

from pathlib import Path

from alembic import op

revision = "a8c4e2f6b9d1"
down_revision = "c5e1a8d3f7b2"
branch_labels = None
depends_on = None

_MANUAL = Path(__file__).resolve().parents[1] / "manual"


def _run(name):
    lines = [
        line for line in (_MANUAL / name).read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def upgrade():
    _run("42_remove_sms_and_phone.sql")


def downgrade():
    """The columns come back empty: the numbers and text messages were deleted."""
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_number VARCHAR(20)")
    op.execute(r"ALTER TABLE users ADD CONSTRAINT ck_users_phone_format CHECK (phone_number IS NULL OR phone_number ~ '^\+639[0-9]{9}$')")
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_phone_number ON users (phone_number)")
    op.execute("ALTER TABLE user_authentication ADD COLUMN IF NOT EXISTS phone_verified_at TIMESTAMPTZ")
    op.execute("ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose")
    op.execute("ALTER TABLE user_otp_records ADD CONSTRAINT ck_user_otp_purpose CHECK (otp_purpose IN "
               "('registration', 'registration_sms', 'password_reset', 'email_change', 'phone_change'))")
    op.execute("ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_channel")
    op.execute("ALTER TABLE notifications ADD CONSTRAINT ck_notification_channel CHECK (channel IN ('IN_SYSTEM', 'EMAIL', 'SMS'))")
    op.execute("ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_recipient")
    op.execute("ALTER TABLE notifications ADD CONSTRAINT ck_notification_recipient CHECK ("
               "(channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL) OR (channel = 'EMAIL' AND recipient_email IS NOT NULL) "
               "OR (channel = 'SMS' AND recipient_user_id IS NOT NULL))")
