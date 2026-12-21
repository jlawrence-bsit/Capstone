"""Column names that say what they hold: proposal_code, aip_reference_number, reference_number.

Runs the same statements as migrations/manual/23_descriptive_column_names.sql (without its BEGIN/COMMIT,
because Alembic already runs each revision in a transaction).

Revision ID: a6c2e8d4b1f7
Revises: f3b7d1a9c5e2
"""

from pathlib import Path

from alembic import op

revision = "a6c2e8d4b1f7"
down_revision = "f3b7d1a9c5e2"
branch_labels = None
depends_on = None

_SCRIPT = Path(__file__).resolve().parents[1] / "manual" / "23_descriptive_column_names.sql"


def upgrade():
    lines = [
        line for line in _SCRIPT.read_text(encoding="utf-8").splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    ]
    op.execute("\n".join(lines))


def downgrade():
    op.execute(
        "ALTER TABLE delivery_transactions RENAME COLUMN reference_number TO reference_no;"
        " ALTER TABLE delivery_items RENAME COLUMN aip_reference_number TO aip_ref_no;"
        " ALTER TABLE procurement_proposals RENAME CONSTRAINT ck_proposal_code TO ck_proposal_po_code;"
        " ALTER TABLE procurement_proposals RENAME CONSTRAINT uq_proposal_code TO uq_proposal_po_code;"
        " ALTER TABLE procurement_proposals RENAME COLUMN proposal_code TO po_code;"
        " CREATE OR REPLACE FUNCTION procurement_proposal_set_code() RETURNS trigger AS $fn$"
        " BEGIN IF NEW.po_code IS NULL THEN"
        " NEW.po_code := procurement_next_code('procurement_proposals', 'po_code', NEW.created_at);"
        " END IF; RETURN NEW; END; $fn$ LANGUAGE plpgsql;"
    )
