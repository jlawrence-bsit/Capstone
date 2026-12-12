
"""Initial database migration

Revision ID: cb9876ce9d18
Revises:
Create Date: 2026-11-15 22:12:34.272478
"""

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision = "cb9876ce9d18"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # ==============================================================
    # 1. USERS
    # ==============================================================

    op.create_table(
        "users",
        sa.Column("user_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("position", sa.String(length=100), nullable=True),
        sa.Column("role", sa.String(length=50), nullable=True),
        sa.Column(
            "account_status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'Pending'"),
        ),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("approved_by", sa.Integer(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "account_status IN ('Pending', 'Approved', 'Rejected')",
            name="ck_users_status",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["users.user_id"],
            ondelete="SET NULL",
        ),
    )

    # User indexes
    op.create_index(
        "uq_users_username_lower",
        "users",
        [sa.text("lower(username)")],
        unique=True,
    )

    op.create_index(
        "uq_users_email_lower",
        "users",
        [sa.text("lower(email)")],
        unique=True,
    )

    op.create_index(
        "uq_single_administrator",
        "users",
        ["role"],
        unique=True,
        postgresql_where=sa.text("role = 'Administrator'"),
    )

    # ==============================================================
    # 2. APPOINTMENT CERTIFICATES
    # ==============================================================

    op.create_table(
        "appointment_certificates",
        sa.Column(
            "appointment_certificate_id",
            sa.Integer(),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("file_path", sa.String(length=500), nullable=False),
        sa.Column(
            "original_filename",
            sa.String(length=255),
            nullable=False,
        ),
        sa.Column(
            "upload_date",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "verification_status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'Pending'"),
        ),
        sa.CheckConstraint(
            "verification_status IN ('Pending', 'Verified', 'Rejected')",
            name="ck_cert_verification",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
            ondelete="SET NULL",
        ),
    )

    op.create_index(
        "ix_appointment_certificates_user_id",
        "appointment_certificates",
        ["user_id"],
        unique=False,
    )

    # ==============================================================
    # 3. ADMIN ACTIVITY LOGS
    # ==============================================================

    op.create_table(
        "admin_activity_logs",
        sa.Column(
            "activity_log_id",
            sa.Integer(),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("administrator_id", sa.Integer(), nullable=True),
        sa.Column("target_user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["administrator_id"],
            ["users.user_id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_id"],
            ["users.user_id"],
            ondelete="SET NULL",
        ),
    )

    op.create_index(
        "ix_admin_activity_logs_target_user_id",
        "admin_activity_logs",
        ["target_user_id"],
        unique=False,
    )

    # ==============================================================
    # 4. PASSWORD RESET TOKENS
    # ==============================================================

    op.create_table(
        "password_reset_tokens",
        sa.Column(
            "reset_token_id",
            sa.Integer(),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "token_hash",
            sa.String(length=64),
            nullable=False,
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "is_used",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "token_hash",
            name="password_reset_tokens_token_hash_key",
        ),
    )

    op.create_index(
        "ix_password_reset_tokens_user_id",
        "password_reset_tokens",
        ["user_id"],
        unique=False,
    )

    op.create_index(
        "ix_password_reset_tokens_expires_at",
        "password_reset_tokens",
        ["expires_at"],
        unique=False,
    )

    # ==============================================================
    # 5. UPDATED_AT TRIGGER
    # ==============================================================

    op.execute("""
        CREATE OR REPLACE FUNCTION set_updated_at()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)

    op.execute("""
        CREATE TRIGGER trg_users_updated_at
        BEFORE UPDATE ON users
        FOR EACH ROW
        EXECUTE FUNCTION set_updated_at();
    """)


def downgrade():
    # Remove trigger and function first.
    op.execute(
        "DROP TRIGGER IF EXISTS trg_users_updated_at ON users;"
    )

    op.execute(
        "DROP FUNCTION IF EXISTS set_updated_at();"
    )

    # Drop tables in reverse dependency order.
    op.drop_table("password_reset_tokens")
    op.drop_table("admin_activity_logs")
    op.drop_table("appointment_certificates")
    op.drop_table("users")
