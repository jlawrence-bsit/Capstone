"""Event proposals: a proposal is created automatically when an event is submitted.

Revision ID: a2d6f8b1c3e5
Revises: f1c7a9d3b2e8
"""

from alembic import op

revision = "a2d6f8b1c3e5"
down_revision = "f1c7a9d3b2e8"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""ALTER TABLE procurement_proposals ALTER COLUMN activity_department_id DROP NOT NULL""",
    r"""ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS event_id BIGINT REFERENCES institutional_calendar(event_id) ON DELETE RESTRICT""",
    r"""ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS office VARCHAR(150) NOT NULL DEFAULT 'CCSFP'""",
    r"""ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_source""",
    r"""ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_source CHECK (activity_department_id IS NOT NULL OR event_id IS NOT NULL)""",
    r"""ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_office""",
    r"""ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_office CHECK (BTRIM(office) <> '')""",
    r"""CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_event ON procurement_proposals (event_id) WHERE event_id IS NOT NULL""",
    r"""UPDATE procurement_proposals p
SET office = d.department_name
FROM procurement_activity_departments ad
JOIN departments d ON d.department_id = ad.department_id
WHERE p.activity_department_id = ad.activity_department_id
  AND p.event_id IS NULL
  AND p.office = 'CCSFP'""",
    r"""INSERT INTO procurement_proposals (event_id, office, proposal_status, submitted_by, submitted_at)
SELECT e.event_id, 'CCSFP', 'SUBMITTED', e.submitted_by, e.submitted_at
FROM institutional_calendar e
WHERE e.submission_status = 'SUBMITTED'
  AND NOT EXISTS (SELECT 1 FROM procurement_proposals p WHERE p.event_id = e.event_id)""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    # Proposals that came from events have no activity department, so they cannot survive the old NOT NULL.
    op.execute("DELETE FROM procurement_proposals WHERE activity_department_id IS NULL")
    op.execute("DROP INDEX IF EXISTS uq_proposal_event")
    op.execute("ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_office")
    op.execute("ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_source")
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS office")
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS event_id")
    op.execute("ALTER TABLE procurement_proposals ALTER COLUMN activity_department_id SET NOT NULL")
