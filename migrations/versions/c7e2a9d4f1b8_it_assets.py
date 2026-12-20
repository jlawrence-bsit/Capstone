"""IT Asset Management: the master inventory of laboratory IT equipment and the history of its imports.

Runs the same statements as migrations/manual/19_it_assets.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: c7e2a9d4f1b8
Revises: a3c6e9f1b7d4
"""

from pathlib import Path

from alembic import op

revision = "c7e2a9d4f1b8"
down_revision = "a3c6e9f1b7d4"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "19_it_assets.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("DROP TABLE IF EXISTS it_assets; DROP TABLE IF EXISTS it_asset_imports;")
