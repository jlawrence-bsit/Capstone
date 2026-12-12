"""Add persistent system-wide appearance settings.

Revision ID: 4a8d2f6c1e90
Revises: 91f3c2a7b6d1
"""
from alembic import op
import sqlalchemy as sa

revision = "4a8d2f6c1e90"
down_revision = "91f3c2a7b6d1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "system_color",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("primary_color", sa.String(length=7), server_default="#000034", nullable=False),
        sa.Column("secondary_color", sa.String(length=7), server_default="#8B0000", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_system_color_singleton"),
        sa.CheckConstraint("primary_color ~ '^#[0-9A-Fa-f]{6}$'", name="ck_system_color_primary_hex"),
        sa.CheckConstraint("secondary_color ~ '^#[0-9A-Fa-f]{6}$'", name="ck_system_color_secondary_hex"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.user_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(sa.text(
        "INSERT INTO system_color (id, primary_color, secondary_color) "
        "VALUES (1, '#000034', '#8B0000')"
    ))


def downgrade():
    op.drop_table("system_color")
