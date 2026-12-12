"""Remove the School Calendar reference feature (event link and stored calendar files).

Revision ID: a7c4e2b9d6f3
Revises: e6b1d4f8a2c3
"""

from alembic import op

revision = "a7c4e2b9d6f3"
down_revision = "e6b1d4f8a2c3"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE institutional_calendar DROP COLUMN IF EXISTS source_document_id")
    # Stored school calendar files are no longer used; keep any row another table still points at.
    op.execute(
        "DELETE FROM shared_documents d "
        "WHERE d.file_path LIKE 'uploads/institutional_calendars/%' "
        "AND NOT EXISTS (SELECT 1 FROM procurement_proposal_versions v WHERE v.document_id = d.document_id) "
        "AND NOT EXISTS (SELECT 1 FROM procurement_proposal_forwardings f WHERE f.proof_document_id = d.document_id) "
        "AND NOT EXISTS (SELECT 1 FROM approved_aip a WHERE a.document_id = d.document_id) "
        "AND NOT EXISTS (SELECT 1 FROM supplemental_aip s WHERE s.document_id = d.document_id) "
        "AND NOT EXISTS (SELECT 1 FROM procurement_event_documents e WHERE e.document_id = d.document_id)"
    )


def downgrade():
    op.execute(
        "ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS source_document_id BIGINT "
        "REFERENCES shared_documents(document_id) ON DELETE SET NULL"
    )
