"""Delivery records go to the Archive when deleted, and can hold several purchase order files.

Runs the same statements as migrations/manual/18_delivery_archive_po_files.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a3c6e9f1b7d4
Revises: e1f4a7c2d9b6
"""

from pathlib import Path

from alembic import op

revision = "a3c6e9f1b7d4"
down_revision = "e1f4a7c2d9b6"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "18_delivery_archive_po_files.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    # Archived records come back into the list, and each record keeps only its first purchase order file.
    op.execute("""
        UPDATE delivery_records r SET po_file_name = f.file_name, po_stored_name = f.stored_name, po_file_size = f.file_size
        FROM (SELECT DISTINCT ON (record_id) record_id, file_name, stored_name, file_size
              FROM delivery_po_files ORDER BY record_id, file_id) f
        WHERE f.record_id = r.record_id;
        DROP TABLE IF EXISTS delivery_po_files;
        DROP INDEX IF EXISTS idx_delivery_records_deleted;
        ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_deleted;
        ALTER TABLE delivery_records DROP COLUMN IF EXISTS deleted_by_name;
        ALTER TABLE delivery_records DROP COLUMN IF EXISTS deleted_by;
        ALTER TABLE delivery_records DROP COLUMN IF EXISTS deleted_at;
        ALTER TABLE delivery_records DROP COLUMN IF EXISTS is_deleted;
    """)
