-- Event proposals. Safe to run more than once.
ALTER TABLE procurement_proposals ALTER COLUMN activity_department_id DROP NOT NULL;
ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS event_id BIGINT REFERENCES institutional_calendar(event_id) ON DELETE RESTRICT;
ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS office VARCHAR(150) NOT NULL DEFAULT 'CCSFP';
ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_source;
ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_source CHECK (activity_department_id IS NOT NULL OR event_id IS NOT NULL);
ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_office;
ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_office CHECK (BTRIM(office) <> '');
CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_event ON procurement_proposals (event_id) WHERE event_id IS NOT NULL;
UPDATE procurement_proposals p
SET office = d.department_name
FROM procurement_activity_departments ad
JOIN departments d ON d.department_id = ad.department_id
WHERE p.activity_department_id = ad.activity_department_id
  AND p.event_id IS NULL
  AND p.office = 'CCSFP';
INSERT INTO procurement_proposals (event_id, office, proposal_status, submitted_by, submitted_at)
SELECT e.event_id, 'CCSFP', 'SUBMITTED', e.submitted_by, e.submitted_at
FROM institutional_calendar e
WHERE e.submission_status = 'SUBMITTED'
  AND NOT EXISTS (SELECT 1 FROM procurement_proposals p WHERE p.event_id = e.event_id);
