-- The official Proposal No. written on a proposal (e.g. 2027-CCSFP-03) becomes its PROP ID.
--   * procurement_event_documents.proposal_number: the Proposal No. read from an uploaded proposal document and
--     verified by the Procurement Officer on the Event page; kept until the event is submitted.
--   * procurement_proposals.proposal_code (PROP ID): takes that number when the event is submitted. Up to 50
--     characters: letters and digits, with - / . between them, as written on the proposal (case kept). Proposals made
--     without a number still get the automatic YYYY-NNNN code from the trigger.
--   * One Proposal No. is never used twice, whatever its letter case (unique on UPPER()).
--   * procurement_next_code() counts only YYYY-NNNN codes, so a Proposal No. such as 2027-CCSFP-03 cannot break the
--     automatic numbering.
-- Existing PROP IDs (YYYY-NNNN) are kept and stay valid. Safe to run more than once. Run after 24_.
BEGIN;

ALTER TABLE procurement_proposals ALTER COLUMN proposal_code TYPE VARCHAR(50);
ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_code;
ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_code CHECK (
    proposal_code ~ '^[A-Za-z0-9]+([./-][A-Za-z0-9]+)*$' AND proposal_code ~ '[0-9]'
    AND char_length(proposal_code) BETWEEN 3 AND 50);
CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_code_upper ON procurement_proposals (UPPER(proposal_code));

ALTER TABLE procurement_event_documents ADD COLUMN IF NOT EXISTS proposal_number VARCHAR(50);
ALTER TABLE procurement_event_documents DROP CONSTRAINT IF EXISTS ck_event_document_proposal_number;
ALTER TABLE procurement_event_documents ADD CONSTRAINT ck_event_document_proposal_number CHECK (
    proposal_number IS NULL OR (proposal_number ~ '^[A-Za-z0-9]+([./-][A-Za-z0-9]+)*$' AND proposal_number ~ '[0-9]'
    AND char_length(proposal_number) BETWEEN 3 AND 50));
CREATE UNIQUE INDEX IF NOT EXISTS uq_event_document_proposal_number
    ON procurement_event_documents (UPPER(proposal_number)) WHERE proposal_number IS NOT NULL;
COMMENT ON COLUMN procurement_event_documents.proposal_number IS
    'Official Proposal No. of the document, verified on upload; becomes the PROP ID on submit';

CREATE OR REPLACE FUNCTION procurement_next_code(target_table TEXT, target_column TEXT, created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    yr TEXT := to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY');
    nxt INTEGER;
BEGIN
    -- One writer at a time per kind and year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext(target_table || ':' || yr));
    -- Only automatic codes (YYYY-NNNN) count: a Proposal No. such as 2027-CCSFP-03 is not a number in this series.
    EXECUTE format('SELECT COALESCE(MAX(RIGHT(%I, 4)::INTEGER), 0) + 1 FROM %I WHERE %I ~ %L',
                   target_column, target_table, target_column, '^' || yr || '-[0-9]{4}$')
        INTO nxt;
    IF nxt > 9999 THEN
        RAISE EXCEPTION 'All 9999 IDs for % are used.', yr;
    END IF;
    RETURN yr || '-' || LPAD(nxt::TEXT, 4, '0');
END;
$fn$ LANGUAGE plpgsql;

COMMIT;
