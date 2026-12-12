"""Migrate legacy authentication schema to the two-table email/OTP design.

Revision ID: 91f3c2a7b6d1
Revises: cb9876ce9d18
"""
from alembic import op
import sqlalchemy as sa
import os

revision = "91f3c2a7b6d1"
down_revision = "cb9876ce9d18"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "users" not in tables or "admin_activity_logs" not in tables:
        raise RuntimeError("Legacy users and admin_activity_logs tables were not found. Restore a database backup and inspect the migration state.")

    # Refuse to guess real names or silently discard legacy applicant accounts.
    if "username" in {c["name"] for c in inspector.get_columns("users")}:
        non_admin = bind.execute(sa.text("SELECT COUNT(*) FROM users WHERE role IS DISTINCT FROM 'Administrator'")).scalar_one()
        admin_rows = bind.execute(sa.text("SELECT email FROM users WHERE role = 'Administrator'")).fetchall()
        configured_admin = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
        if len(admin_rows) > 1 or (admin_rows and (not configured_admin or admin_rows[0][0].strip().lower() != configured_admin)):
            raise RuntimeError("SAFE MIGRATION STOPPED: the legacy Administrator row does not match ADMIN_EMAIL in .env. Resolve the administrator identity before migrating.")
        if non_admin:
            raise RuntimeError(
                "SAFE MIGRATION STOPPED: ordinary legacy user rows exist. The old schema has no first_name/last_name fields, "
                "so this migration will not invent applicant names or discard registrations. Back up the database, export/map "
                "those accounts, then rerun the migration after resolving the legacy rows."
            )

    cols = {c["name"] for c in inspector.get_columns("users")}
    if "username" in cols:
        # Existing fixed admin, if present, is retained with an explicit system label.
        op.add_column("users", sa.Column("first_name", sa.String(100), nullable=True))
        op.add_column("users", sa.Column("middle_name", sa.String(100), nullable=True))
        op.add_column("users", sa.Column("last_name", sa.String(100), nullable=True))
        op.add_column("users", sa.Column("suffix", sa.String(20), nullable=True))
        op.add_column("users", sa.Column("appointment_certificate_path", sa.String(500), nullable=True))
        op.add_column("users", sa.Column("appointment_certificate_name", sa.String(255), nullable=True))
        op.add_column("users", sa.Column("certificate_verification_status", sa.String(20), nullable=False, server_default="Verified"))
        op.add_column("users", sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column("users", sa.Column("terms_version", sa.String(50), nullable=True))
        op.add_column("users", sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column("users", sa.Column("otp_hash", sa.String(64), nullable=True))
        op.add_column("users", sa.Column("otp_purpose", sa.String(30), nullable=True))
        op.add_column("users", sa.Column("otp_expires_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column("users", sa.Column("otp_attempts", sa.Integer(), nullable=False, server_default="0"))
        op.add_column("users", sa.Column("otp_last_sent_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column("users", sa.Column("otp_resend_count", sa.Integer(), nullable=False, server_default="0"))
        op.execute(sa.text("UPDATE users SET first_name='System', last_name='Administrator', position=COALESCE(position,'System Administrator'), certificate_verification_status='Verified', email_verified_at=NOW()"))
        op.alter_column("users", "first_name", nullable=False)
        op.alter_column("users", "last_name", nullable=False)
        op.alter_column("users", "position", nullable=False)
        op.alter_column("users", "certificate_verification_status", server_default="Pending")
        # Preserve old admin identity/password; ordinary users were checked above.
        user_indexes = {i["name"] for i in sa.inspect(bind).get_indexes("users")}
        if "uq_users_username_lower" in user_indexes:
            op.drop_index("uq_users_username_lower", table_name="users")
        if "uq_single_administrator" in user_indexes:
            op.drop_index("uq_single_administrator", table_name="users")
        # Drop legacy username/email unique constraints when present.
        for constraint in inspector.get_unique_constraints("users"):
            if constraint.get("name") in {"uq_users_username", "uq_users_email"}:
                op.drop_constraint(constraint["name"], "users", type_="unique")
        op.drop_column("users", "username")
        op.drop_column("users", "role")
        # Model uses the explicit user_id database column name.
        if "id" in cols:
            op.alter_column("users", "id", new_column_name="user_id")

    if "appointment_certificates" in tables:
        op.drop_table("appointment_certificates")
    if "password_reset_tokens" in tables:
        op.drop_table("password_reset_tokens")

    # Some hand-created legacy schemas named the activity primary key `id`.
    log_cols = {c["name"] for c in sa.inspect(bind).get_columns("admin_activity_logs")}
    if "id" in log_cols and "activity_log_id" not in log_cols:
        op.alter_column("admin_activity_logs", "id", new_column_name="activity_log_id")

    # Align admin log foreign keys with renamed users PK if required; PostgreSQL updates FK refs on rename.
    existing_indexes = {i["name"] for i in sa.inspect(bind).get_indexes("users")}
    if "uq_users_email_lower" not in existing_indexes:
        op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)
    if "ix_users_account_status" not in existing_indexes:
        op.create_index("ix_users_account_status", "users", ["account_status"], unique=False)
    op.create_check_constraint("ck_users_certificate_status", "users",
        "certificate_verification_status IN ('Pending','Verified','Rejected')")
    op.create_check_constraint("ck_users_otp_purpose", "users",
        "otp_purpose IS NULL OR otp_purpose IN ('registration','password_reset')")
    log_indexes = {i["name"] for i in sa.inspect(bind).get_indexes("admin_activity_logs")}
    if "ix_admin_activity_logs_administrator_id" not in log_indexes:
        op.create_index("ix_admin_activity_logs_administrator_id", "admin_activity_logs", ["administrator_id"])
    if "ix_admin_activity_logs_target_user_id" not in log_indexes:
        op.create_index("ix_admin_activity_logs_target_user_id", "admin_activity_logs", ["target_user_id"])
    if "ix_admin_activity_logs_created_at" not in log_indexes:
        op.create_index("ix_admin_activity_logs_created_at", "admin_activity_logs", ["created_at"])

    op.execute("""CREATE OR REPLACE FUNCTION set_updated_at() RETURNS TRIGGER AS $$
    BEGIN NEW.updated_at = NOW(); RETURN NEW; END; $$ LANGUAGE plpgsql""")
    op.execute("DROP TRIGGER IF EXISTS trg_users_updated_at ON users")
    op.execute("CREATE TRIGGER trg_users_updated_at BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION set_updated_at()")


def downgrade():
    raise RuntimeError("This migration is intentionally irreversible: restore a database backup to return to the legacy four-table schema.")
