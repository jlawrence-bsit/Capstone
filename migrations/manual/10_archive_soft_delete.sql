-- Archive: soft delete for events, proposals and notifications. Safe to run more than once.

ALTER TABLE institutional_calendar
    ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS deleted_by_name VARCHAR(255);

ALTER TABLE procurement_proposals
    ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS deleted_by_name VARCHAR(255),
    ADD COLUMN IF NOT EXISTS deleted_with_event BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE notifications
    ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS deleted_by_name VARCHAR(255);

DO $mig$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_calendar_deleted') THEN
        ALTER TABLE institutional_calendar ADD CONSTRAINT ck_calendar_deleted CHECK (is_deleted = (deleted_at IS NOT NULL));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_proposal_deleted') THEN
        ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_deleted CHECK (is_deleted = (deleted_at IS NOT NULL));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_proposal_deleted_with_event') THEN
        ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_deleted_with_event CHECK (NOT deleted_with_event OR is_deleted);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_notification_deleted') THEN
        ALTER TABLE notifications ADD CONSTRAINT ck_notification_deleted CHECK (is_deleted = (deleted_at IS NOT NULL));
    END IF;
END
$mig$;

CREATE INDEX IF NOT EXISTS idx_calendar_deleted ON institutional_calendar (deleted_at) WHERE is_deleted;

CREATE INDEX IF NOT EXISTS idx_proposals_deleted ON procurement_proposals (deleted_at) WHERE is_deleted;

CREATE INDEX IF NOT EXISTS idx_notifications_deleted ON notifications (recipient_user_id, deleted_at) WHERE is_deleted;

CREATE OR REPLACE FUNCTION procurement_tracking_immutable() RETURNS trigger AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- History is removed only together with a proposal that is in the Archive.
        IF EXISTS (SELECT 1 FROM procurement_proposals WHERE proposal_id = OLD.proposal_id AND is_deleted) THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'Proposal tracking history cannot be deleted.';
    END IF;
    IF NEW.updated_by IS NULL AND OLD.updated_by IS NOT NULL
       AND (to_jsonb(NEW) - 'updated_by') = (to_jsonb(OLD) - 'updated_by') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Proposal tracking history cannot be changed.';
END;
$fn$ LANGUAGE plpgsql;
