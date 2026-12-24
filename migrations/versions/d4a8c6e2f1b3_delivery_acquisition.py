"""Delivery and Acquisition: documents, notice details, acquisitions and delivered rows.

Runs the same statements as migrations/manual/26_delivery_acquisition.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: d4a8c6e2f1b3
Revises: c8e4a2f6b9d1
"""

from pathlib import Path

from alembic import op

revision = "d4a8c6e2f1b3"
down_revision = "c8e4a2f6b9d1"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "26_delivery_acquisition.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute("ALTER TABLE delivery_transactions DROP COLUMN IF EXISTS acquisition_id")
    op.execute("DROP TABLE IF EXISTS delivery_received_rows")
    op.execute("DROP TABLE IF EXISTS delivery_documents")
    op.execute("DROP TABLE IF EXISTS delivery_acquisitions")
    for column in ("item_no", "details", "source_cells", "needs_review"):
        op.execute(f"ALTER TABLE delivery_items DROP COLUMN IF EXISTS {column}")
    op.execute("ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_acquisition_status")
    for column in ("notice_fields", "notice_text", "acquisition_status"):
        op.execute(f"ALTER TABLE delivery_records DROP COLUMN IF EXISTS {column}")
