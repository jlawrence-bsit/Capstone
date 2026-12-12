"""Add versioned Terms and Conditions management."""

from alembic import op
import sqlalchemy as sa

revision = "6d8a4f2c9b31"
down_revision = "4a8d2f6c1e90"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "terms_and_conditions_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("version_number", sa.Integer(), nullable=False, unique=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("published_by", sa.Integer(), nullable=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False
        ),
        sa.Column("restored_from_version", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["published_by"],
            ["users.user_id"],
            ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "version_number > 0",
            name="ck_terms_version_number"
        ),
    )

    op.create_index(
        "ix_terms_versions_published_at",
        "terms_and_conditions_versions",
        ["published_at"]
    )

    op.create_table(
        "terms_and_conditions_draft",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.user_id"],
            ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "id = 1",
            name="ck_terms_draft_singleton"
        ),
    )

    initial_content = (
        "CCSFP Integrated Property Management System – "
        "Terms and Conditions\n\n"
        "DEVELOPMENT PLACEHOLDER — MUST BE REPLACED BEFORE "
        "OFFICIAL DEPLOYMENT.\n\n"
        "This is a temporary placeholder for the Terms and "
        "Conditions of the CCSFP Integrated Property Management System.\n\n"
        "By using this system, authorized personnel are expected "
        "to provide accurate information, protect their account "
        "credentials, use the system only for authorized institutional "
        "purposes, and follow applicable institutional policies "
        "and procedures.\n\n"
        "Additional terms regarding user responsibilities, account "
        "security, data handling, system access, monitoring, and "
        "administrator authority will be added before the system's "
        "official deployment.\n\n"
        "This placeholder is for development and testing purposes "
        "only and is not the institution's final Terms and Conditions."
    )

    op.execute(
        sa.text(
            "INSERT INTO terms_and_conditions_versions "
            "(version_number, content, published_at) "
            "VALUES (1, :content, CURRENT_TIMESTAMP)"
        ).bindparams(content=initial_content)
    )

    op.execute(
        sa.text(
            "INSERT INTO terms_and_conditions_draft "
            "(id, content, updated_at) "
            "VALUES (1, :content, CURRENT_TIMESTAMP)"
        ).bindparams(content=initial_content)
    )


def downgrade():
    op.drop_table("terms_and_conditions_draft")

    op.drop_index(
        "ix_terms_versions_published_at",
        table_name="terms_and_conditions_versions"
    )

    op.drop_table("terms_and_conditions_versions")