"""Program and Activity Schedule: lead time, submission status, SMS schedules, event documents.

Revision ID: f1c7a9d3b2e8
Revises: e5b8c2f4a6d1
"""

from alembic import op

revision = "f1c7a9d3b2e8"
down_revision = "e5b8c2f4a6d1"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS proposal_lead_days INTEGER""",
    r"""ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS submission_status VARCHAR(20) NOT NULL DEFAULT 'PENDING'""",
    r"""ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ""",
    r"""ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS submitted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL""",
    r"""ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS ck_calendar_lead_days""",
    r"""ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_lead_days
    CHECK (proposal_lead_days IS NULL OR proposal_lead_days BETWEEN 0 AND 365)""",
    r"""ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS ck_calendar_submission_status""",
    r"""ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_submission_status
    CHECK (submission_status IN ('PENDING', 'SUBMITTED'))""",
    r"""ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS ck_calendar_submitted_at""",
    r"""ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_submitted_at
    CHECK (submission_status = 'PENDING' OR submitted_at IS NOT NULL)""",
    r"""CREATE TABLE IF NOT EXISTS procurement_event_notification_schedules (
    schedule_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES institutional_calendar(event_id) ON DELETE CASCADE,
    days_offset INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_event_notification_offset UNIQUE (event_id, days_offset),
    CONSTRAINT ck_event_notification_offset CHECK (days_offset BETWEEN -365 AND 365)
)""",
    r"""CREATE TABLE IF NOT EXISTS procurement_event_documents (
    event_document_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES institutional_calendar(event_id) ON DELETE CASCADE,
    document_id BIGINT NOT NULL UNIQUE REFERENCES shared_documents(document_id) ON DELETE RESTRICT,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL
)""",
    r"""CREATE INDEX IF NOT EXISTS idx_calendar_submission_status ON institutional_calendar (submission_status)""",
    r"""CREATE INDEX IF NOT EXISTS idx_event_notification_schedules_event ON procurement_event_notification_schedules (event_id)""",
    r"""CREATE INDEX IF NOT EXISTS idx_event_documents_event ON procurement_event_documents (event_id)""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    op.execute("DROP TABLE IF EXISTS procurement_event_documents")
    op.execute("DROP TABLE IF EXISTS procurement_event_notification_schedules")
    op.execute("DROP INDEX IF EXISTS idx_calendar_submission_status")
    for constraint in ("ck_calendar_submitted_at", "ck_calendar_submission_status", "ck_calendar_lead_days"):
        op.execute(f"ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS {constraint}")
    for column in ("submitted_by", "submitted_at", "submission_status", "proposal_lead_days"):
        op.execute(f"ALTER TABLE institutional_calendar DROP COLUMN IF EXISTS {column}")
