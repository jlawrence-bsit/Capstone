-- Program and Activity Schedule redesign. Safe to run more than once.
ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS proposal_lead_days INTEGER;
ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS submission_status VARCHAR(20) NOT NULL DEFAULT 'PENDING';
ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ;
ALTER TABLE institutional_calendar ADD COLUMN IF NOT EXISTS submitted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL;

ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS ck_calendar_lead_days;
ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_lead_days
    CHECK (proposal_lead_days IS NULL OR proposal_lead_days BETWEEN 0 AND 365);
ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS ck_calendar_submission_status;
ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_submission_status
    CHECK (submission_status IN ('PENDING', 'SUBMITTED'));
ALTER TABLE institutional_calendar DROP CONSTRAINT IF EXISTS ck_calendar_submitted_at;
ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_submitted_at
    CHECK (submission_status = 'PENDING' OR submitted_at IS NOT NULL);

CREATE TABLE IF NOT EXISTS procurement_event_notification_schedules (
    schedule_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES institutional_calendar(event_id) ON DELETE CASCADE,
    days_offset INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_event_notification_offset UNIQUE (event_id, days_offset),
    CONSTRAINT ck_event_notification_offset CHECK (days_offset BETWEEN -365 AND 365)
);

CREATE TABLE IF NOT EXISTS procurement_event_documents (
    event_document_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL REFERENCES institutional_calendar(event_id) ON DELETE CASCADE,
    document_id BIGINT NOT NULL UNIQUE REFERENCES shared_documents(document_id) ON DELETE RESTRICT,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_calendar_submission_status ON institutional_calendar (submission_status);
CREATE INDEX IF NOT EXISTS idx_event_notification_schedules_event ON procurement_event_notification_schedules (event_id);
CREATE INDEX IF NOT EXISTS idx_event_documents_event ON procurement_event_documents (event_id);
