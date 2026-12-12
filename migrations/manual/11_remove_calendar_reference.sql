-- Removes the School Calendar reference feature. Safe to run more than once.
-- Drops the event link to an uploaded school calendar and the stored calendar file records.
-- After running it you may delete the uploads/institutional_calendars folder.
BEGIN;

ALTER TABLE institutional_calendar DROP COLUMN IF EXISTS source_document_id;

DELETE FROM shared_documents d
WHERE d.file_path LIKE 'uploads/institutional_calendars/%'
  AND NOT EXISTS (SELECT 1 FROM procurement_proposal_versions v WHERE v.document_id = d.document_id)
  AND NOT EXISTS (SELECT 1 FROM procurement_proposal_forwardings f WHERE f.proof_document_id = d.document_id)
  AND NOT EXISTS (SELECT 1 FROM approved_aip a WHERE a.document_id = d.document_id)
  AND NOT EXISTS (SELECT 1 FROM supplemental_aip s WHERE s.document_id = d.document_id)
  AND NOT EXISTS (SELECT 1 FROM procurement_event_documents e WHERE e.document_id = d.document_id);

COMMIT;
