"""Proposal Management: one proposal per document, configurable offices, tracking history.

Revision ID: c4f8b2d6e9a1
Revises: b3e7a9c1d4f6
"""

from alembic import op

revision = "c4f8b2d6e9a1"
down_revision = "b3e7a9c1d4f6"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    r"""CREATE TABLE IF NOT EXISTS procurement_offices (
    office_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    office_name VARCHAR(150) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_procurement_office_name CHECK (BTRIM(office_name) <> '')
);""",
    r"""CREATE UNIQUE INDEX IF NOT EXISTS uq_procurement_office_name
    ON procurement_offices (LOWER(REGEXP_REPLACE(BTRIM(office_name), '\s+', ' ', 'g')));""",
    r"""CREATE UNIQUE INDEX IF NOT EXISTS uq_procurement_office_default
    ON procurement_offices (is_default) WHERE is_default;""",
    r"""INSERT INTO procurement_offices (office_name, is_default, sort_order) VALUES
    ('CCSFP', TRUE, 1),
    ('Budget Office', FALSE, 2),
    ('Financial Office', FALSE, 3),
    ('Accounting Office', FALSE, 4),
    ('Mayor''s Office', FALSE, 5),
    ('GSO (General Services Office)', FALSE, 6)
ON CONFLICT DO NOTHING;""",
    r"""UPDATE procurement_offices SET is_default = TRUE
WHERE LOWER(office_name) = 'ccsfp' AND NOT EXISTS (SELECT 1 FROM procurement_offices WHERE is_default);""",
    r"""ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS office_id BIGINT REFERENCES procurement_offices(office_id) ON DELETE RESTRICT;""",
    r"""ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS tracked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;""",
    r"""ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS event_document_id BIGINT;""",
    r"""DO $mig$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'procurement_proposals' AND column_name = 'office') THEN
        -- Offices typed by hand into the earlier free-text column become configured offices.
        EXECUTE $q$
            INSERT INTO procurement_offices (office_name, sort_order)
            SELECT DISTINCT ON (LOWER(REGEXP_REPLACE(BTRIM(office), '\s+', ' ', 'g')))
                   REGEXP_REPLACE(BTRIM(office), '\s+', ' ', 'g'), 100
            FROM procurement_proposals
            WHERE event_id IS NOT NULL AND BTRIM(office) <> ''
            ON CONFLICT DO NOTHING
        $q$;
        EXECUTE $q$
            UPDATE procurement_proposals p SET office_id = o.office_id
            FROM procurement_offices o
            WHERE p.office_id IS NULL AND p.event_id IS NOT NULL
              AND LOWER(REGEXP_REPLACE(BTRIM(o.office_name), '\s+', ' ', 'g')) = LOWER(REGEXP_REPLACE(BTRIM(p.office), '\s+', ' ', 'g'))
        $q$;
    END IF;
END
$mig$;""",
    r"""UPDATE procurement_proposals SET office_id = (SELECT office_id FROM procurement_offices WHERE is_default) WHERE office_id IS NULL;""",
    r"""CREATE OR REPLACE FUNCTION procurement_proposal_default_office() RETURNS trigger AS $fn$
BEGIN
    IF NEW.office_id IS NULL THEN
        SELECT office_id INTO NEW.office_id FROM procurement_offices WHERE is_default;
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;""",
    r"""DROP TRIGGER IF EXISTS trg_proposal_default_office ON procurement_proposals;""",
    r"""CREATE TRIGGER trg_proposal_default_office BEFORE INSERT ON procurement_proposals
    FOR EACH ROW EXECUTE FUNCTION procurement_proposal_default_office();""",
    r"""ALTER TABLE procurement_proposals ALTER COLUMN office_id SET NOT NULL;""",
    r"""ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS ck_proposal_office;""",
    r"""ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS office;""",
    r"""DO $mig$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_event_document_event') THEN
        ALTER TABLE procurement_event_documents ADD CONSTRAINT uq_event_document_event UNIQUE (event_document_id, event_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_proposal_event_document') THEN
        ALTER TABLE procurement_proposals ADD CONSTRAINT fk_proposal_event_document
            FOREIGN KEY (event_document_id, event_id) REFERENCES procurement_event_documents (event_document_id, event_id) ON DELETE RESTRICT;
    END IF;
END
$mig$;""",
    r"""DROP TRIGGER IF EXISTS trg_procurement_offices_updated_at ON procurement_offices;""",
    r"""CREATE TRIGGER trg_procurement_offices_updated_at BEFORE UPDATE ON procurement_offices
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();""",
    r"""DROP INDEX IF EXISTS uq_proposal_event;""",
    r"""CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_event_document ON procurement_proposals (event_document_id) WHERE event_document_id IS NOT NULL;""",
    r"""CREATE INDEX IF NOT EXISTS idx_proposals_event ON procurement_proposals (event_id);""",
    r"""CREATE INDEX IF NOT EXISTS idx_proposals_office ON procurement_proposals (office_id);""",
    r"""CREATE INDEX IF NOT EXISTS idx_proposals_tracked_at ON procurement_proposals (tracked_at);""",
    r"""CREATE TABLE IF NOT EXISTS procurement_proposal_tracking (
    tracking_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id BIGINT NOT NULL REFERENCES procurement_proposals(proposal_id) ON DELETE RESTRICT,
    previous_office_id BIGINT REFERENCES procurement_offices(office_id) ON DELETE RESTRICT,
    previous_office_name VARCHAR(150),
    new_office_id BIGINT NOT NULL REFERENCES procurement_offices(office_id) ON DELETE RESTRICT,
    new_office_name VARCHAR(150) NOT NULL,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by_name VARCHAR(255) NOT NULL DEFAULT 'System',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_tracking_previous_pair CHECK ((previous_office_id IS NULL) = (previous_office_name IS NULL)),
    CONSTRAINT ck_tracking_office_changed CHECK (previous_office_id IS NULL OR previous_office_id <> new_office_id)
);""",
    r"""CREATE INDEX IF NOT EXISTS idx_proposal_tracking_proposal ON procurement_proposal_tracking (proposal_id, tracking_id);""",
    r"""CREATE OR REPLACE FUNCTION procurement_tracking_immutable() RETURNS trigger AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Proposal tracking history cannot be deleted.';
    END IF;
    IF NEW.updated_by IS NULL AND OLD.updated_by IS NOT NULL
       AND (to_jsonb(NEW) - 'updated_by') = (to_jsonb(OLD) - 'updated_by') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Proposal tracking history cannot be changed.';
END;
$fn$ LANGUAGE plpgsql;""",
    r"""DROP TRIGGER IF EXISTS trg_tracking_immutable ON procurement_proposal_tracking;""",
    r"""CREATE TRIGGER trg_tracking_immutable BEFORE UPDATE OR DELETE ON procurement_proposal_tracking
    FOR EACH ROW EXECUTE FUNCTION procurement_tracking_immutable();""",
    r"""-- One proposal per uploaded document: the proposal that already existed for an event takes its first document ...
UPDATE procurement_proposals p SET event_document_id = d.event_document_id
FROM (SELECT DISTINCT ON (event_id) event_id, event_document_id
      FROM procurement_event_documents ORDER BY event_id, event_document_id) d
WHERE p.event_id = d.event_id AND p.event_document_id IS NULL AND p.activity_department_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM procurement_proposals q WHERE q.event_document_id = d.event_document_id);""",
    r"""-- ... and every other document of a submitted event gets its own proposal, in the same office.
INSERT INTO procurement_proposals (event_id, event_document_id, office_id, proposal_status, submitted_by, submitted_at)
SELECT d.event_id, d.event_document_id,
       COALESCE((SELECT p.office_id FROM procurement_proposals p
                 WHERE p.event_id = d.event_id AND p.activity_department_id IS NULL ORDER BY p.proposal_id LIMIT 1),
                (SELECT office_id FROM procurement_offices WHERE is_default)),
       'SUBMITTED', e.submitted_by, e.submitted_at
FROM procurement_event_documents d
JOIN institutional_calendar e ON e.event_id = d.event_id AND e.submission_status = 'SUBMITTED'
WHERE NOT EXISTS (SELECT 1 FROM procurement_proposals q WHERE q.event_document_id = d.event_document_id)
ORDER BY d.event_id, d.event_document_id;""",
    r"""-- Initial tracking entry (CCSFP, by the system) for every event proposal that has no history yet.
INSERT INTO procurement_proposal_tracking (proposal_id, previous_office_id, previous_office_name, new_office_id, new_office_name, updated_by, updated_by_name, created_at)
SELECT p.proposal_id, NULL, NULL, o.office_id, o.office_name, NULL, 'System', COALESCE(p.submitted_at, p.created_at)
FROM procurement_proposals p CROSS JOIN (SELECT office_id, office_name FROM procurement_offices WHERE is_default) o
WHERE p.event_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM procurement_proposal_tracking t WHERE t.proposal_id = p.proposal_id);""",
    r"""-- A proposal already sitting in another office keeps that office through one recorded move.
INSERT INTO procurement_proposal_tracking (proposal_id, previous_office_id, previous_office_name, new_office_id, new_office_name, updated_by, updated_by_name, created_at)
SELECT p.proposal_id, t.new_office_id, t.new_office_name, p.office_id, o.office_name, NULL, 'System (migrated)', GREATEST(p.updated_at, t.created_at)
FROM procurement_proposals p
JOIN procurement_proposal_tracking t ON t.proposal_id = p.proposal_id AND t.previous_office_id IS NULL
JOIN procurement_offices o ON o.office_id = p.office_id
WHERE p.event_id IS NOT NULL AND p.office_id <> t.new_office_id
  AND (SELECT COUNT(*) FROM procurement_proposal_tracking x WHERE x.proposal_id = p.proposal_id) = 1;""",
    r"""UPDATE procurement_proposals p SET tracked_at = t.latest
FROM (SELECT proposal_id, MAX(created_at) AS latest FROM procurement_proposal_tracking GROUP BY proposal_id) t
WHERE p.proposal_id = t.proposal_id AND p.tracked_at IS DISTINCT FROM t.latest;""",
)


def upgrade():
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade():
    # Back to one proposal per event with the office kept as text.
    op.execute("ALTER TABLE procurement_proposals ADD COLUMN IF NOT EXISTS office VARCHAR(150) NOT NULL DEFAULT 'CCSFP'")
    op.execute("UPDATE procurement_proposals p SET office = o.office_name FROM procurement_offices o WHERE o.office_id = p.office_id")
    op.execute("ALTER TABLE procurement_proposals ADD CONSTRAINT ck_proposal_office CHECK (BTRIM(office) <> '')")
    op.execute("DROP TRIGGER IF EXISTS trg_tracking_immutable ON procurement_proposal_tracking")
    op.execute("DROP TABLE IF EXISTS procurement_proposal_tracking")
    op.execute("DROP FUNCTION IF EXISTS procurement_tracking_immutable()")
    op.execute("DELETE FROM procurement_proposals WHERE event_document_id IS NOT NULL AND proposal_id NOT IN (SELECT MIN(proposal_id) FROM procurement_proposals WHERE event_id IS NOT NULL GROUP BY event_id)")
    op.execute("ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS fk_proposal_event_document")
    op.execute("DROP INDEX IF EXISTS uq_proposal_event_document")
    op.execute("DROP INDEX IF EXISTS idx_proposals_event")
    op.execute("DROP INDEX IF EXISTS idx_proposals_office")
    op.execute("DROP INDEX IF EXISTS idx_proposals_tracked_at")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_event ON procurement_proposals (event_id) WHERE event_id IS NOT NULL")
    op.execute("DROP TRIGGER IF EXISTS trg_proposal_default_office ON procurement_proposals")
    op.execute("DROP FUNCTION IF EXISTS procurement_proposal_default_office()")
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS office_id")
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS tracked_at")
    op.execute("ALTER TABLE procurement_proposals DROP COLUMN IF EXISTS event_document_id")
    op.execute("ALTER TABLE procurement_event_documents DROP CONSTRAINT IF EXISTS uq_event_document_event")
    op.execute("DROP TABLE IF EXISTS procurement_offices")
