
BEGIN;

-- Shared trigger function
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;


-- Table 1: users
CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    first_name VARCHAR(100) NOT NULL,
    middle_name VARCHAR(100),
    last_name VARCHAR(100) NOT NULL,
    suffix VARCHAR(20),
    email VARCHAR(255) NOT NULL,
    account_role VARCHAR(30) NOT NULL DEFAULT 'OPERATIONAL',
    username VARCHAR(50),
    position VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower
    ON users (LOWER(email));

ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_account_role;
ALTER TABLE users
    ADD CONSTRAINT ck_users_account_role
    CHECK (account_role IN ('OPERATIONAL', 'ADMINISTRATOR', 'SUPER_ADMINISTRATOR'));

CREATE INDEX IF NOT EXISTS ix_users_account_role
    ON users (account_role);

CREATE UNIQUE INDEX IF NOT EXISTS uq_users_username_lower
    ON users (LOWER(username))
    WHERE username IS NOT NULL;


-- Table 2: user_authentication
CREATE TABLE IF NOT EXISTS user_authentication (
    user_id BIGINT PRIMARY KEY
        REFERENCES users(user_id) ON DELETE CASCADE,
    password_hash VARCHAR(255) NOT NULL,
    email_verified_at TIMESTAMPTZ,
    password_changed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- Table 3: user_account_status
CREATE TABLE IF NOT EXISTS user_account_status (
    user_id BIGINT PRIMARY KEY
        REFERENCES users(user_id) ON DELETE CASCADE,
    account_status VARCHAR(20) NOT NULL DEFAULT 'Pending',
    rejection_reason TEXT,
    status_reason TEXT,
    approved_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_user_account_status
        CHECK (account_status IN ('Pending', 'Approved', 'Rejected', 'Inactive', 'Suspended'))
);

CREATE INDEX IF NOT EXISTS ix_user_account_status
    ON user_account_status (account_status);

CREATE INDEX IF NOT EXISTS ix_user_account_approved_by
    ON user_account_status (approved_by);


-- Table 4: user_otp_records
CREATE TABLE IF NOT EXISTS user_otp_records (
    otp_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL
        REFERENCES users(user_id) ON DELETE CASCADE,
    otp_hash VARCHAR(64) NOT NULL,
    otp_purpose VARCHAR(30) NOT NULL,
    -- The new email address a profile change code is waiting to confirm.
    otp_target VARCHAR(255),
    otp_expires_at TIMESTAMPTZ NOT NULL,
    otp_attempts INTEGER NOT NULL DEFAULT 0,
    otp_last_sent_at TIMESTAMPTZ,
    otp_resend_count INTEGER NOT NULL DEFAULT 0,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_user_otp_purpose
        CHECK (otp_purpose IN ('registration', 'password_reset', 'email_change')),
    CONSTRAINT ck_user_otp_attempts
        CHECK (otp_attempts >= 0),
    CONSTRAINT ck_user_otp_resend_count
        CHECK (otp_resend_count >= 0)
);

CREATE INDEX IF NOT EXISTS ix_user_otp_user_purpose
    ON user_otp_records (user_id, otp_purpose);

CREATE INDEX IF NOT EXISTS ix_user_otp_expiration
    ON user_otp_records (otp_expires_at);


-- Table 5: user_appointment_certificates
CREATE TABLE IF NOT EXISTS user_appointment_certificates (
    certificate_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL
        REFERENCES users(user_id) ON DELETE CASCADE,
    file_path VARCHAR(500) NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    verification_status VARCHAR(20) NOT NULL DEFAULT 'Pending',
    verified_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    verified_at TIMESTAMPTZ,
    rejection_reason TEXT,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_certificate_verification_status
        CHECK (verification_status IN ('Pending', 'Verified', 'Rejected'))
);

CREATE INDEX IF NOT EXISTS ix_user_certificates_user
    ON user_appointment_certificates (user_id);

CREATE INDEX IF NOT EXISTS ix_user_certificates_status
    ON user_appointment_certificates (verification_status);


-- Table 6: terms_and_conditions
CREATE TABLE IF NOT EXISTS terms_and_conditions (
    terms_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_type VARCHAR(20) NOT NULL,
    version_number INTEGER,
    title VARCHAR(255),
    content TEXT NOT NULL,
    published_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    published_at TIMESTAMPTZ,
    accepted_by BIGINT REFERENCES users(user_id) ON DELETE CASCADE,
    accepted_version_id BIGINT
        REFERENCES terms_and_conditions(terms_id) ON DELETE RESTRICT,
    accepted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT ck_terms_record_type
        CHECK (record_type IN ('DRAFT', 'PUBLISHED', 'ACCEPTANCE')),

    CONSTRAINT ck_terms_record_fields
        CHECK (
            (
                record_type = 'DRAFT'
                AND version_number IS NULL
                AND published_by IS NULL
                AND published_at IS NULL
                AND accepted_by IS NULL
                AND accepted_version_id IS NULL
                AND accepted_at IS NULL
            )
            OR
            (
                record_type = 'PUBLISHED'
                AND version_number IS NOT NULL
                AND version_number > 0
                AND published_at IS NOT NULL
                AND accepted_by IS NULL
                AND accepted_version_id IS NULL
                AND accepted_at IS NULL
            )
            OR
            (
                record_type = 'ACCEPTANCE'
                AND version_number IS NULL
                AND published_by IS NULL
                AND published_at IS NULL
                AND accepted_by IS NOT NULL
                AND accepted_version_id IS NOT NULL
                AND accepted_at IS NOT NULL
            )
        ),

    CONSTRAINT ck_terms_title
        CHECK (
            record_type = 'ACCEPTANCE'
            OR NULLIF(BTRIM(title), '') IS NOT NULL
        )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_terms_published_version
    ON terms_and_conditions (version_number)
    WHERE record_type = 'PUBLISHED';

CREATE INDEX IF NOT EXISTS ix_terms_acceptance_user
    ON terms_and_conditions (accepted_by)
    WHERE record_type = 'ACCEPTANCE';

CREATE INDEX IF NOT EXISTS ix_terms_acceptance_version
    ON terms_and_conditions (accepted_version_id)
    WHERE record_type = 'ACCEPTANCE';

CREATE UNIQUE INDEX IF NOT EXISTS uq_terms_user_acceptance
    ON terms_and_conditions (accepted_by, accepted_version_id)
    WHERE record_type = 'ACCEPTANCE';


-- Table 7: admin_activity_logs
CREATE TABLE IF NOT EXISTS admin_activity_logs (
    activity_log_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    administrator_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    target_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    action VARCHAR(50) NOT NULL,
    remarks TEXT,
    category VARCHAR(20) NOT NULL DEFAULT 'ADMIN',
    ip_address VARCHAR(45),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_admin_activity_logs_administrator_id
    ON admin_activity_logs (administrator_id);

CREATE INDEX IF NOT EXISTS ix_admin_activity_logs_target_user_id
    ON admin_activity_logs (target_user_id);

CREATE INDEX IF NOT EXISTS ix_admin_activity_logs_created_at
    ON admin_activity_logs (created_at DESC);

CREATE INDEX IF NOT EXISTS ix_admin_activity_logs_category
    ON admin_activity_logs (category);


-- Table 8: system_color
CREATE TABLE IF NOT EXISTS system_color (
    id SMALLINT PRIMARY KEY DEFAULT 1,
    primary_color VARCHAR(7) NOT NULL DEFAULT '#000034',
    secondary_color VARCHAR(7) NOT NULL DEFAULT '#8B0000',
    logo_image_path VARCHAR(500),
    background_image_path VARCHAR(500),
    theme_mode VARCHAR(10) NOT NULL DEFAULT 'system',
    system_name VARCHAR(100),
    shelf_life_years SMALLINT NOT NULL DEFAULT 5,
    shelf_life_reminder_years SMALLINT NOT NULL DEFAULT 2,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_system_color_singleton CHECK (id = 1),
    CONSTRAINT ck_system_color_primary_hex
        CHECK (primary_color ~ '^#[0-9A-Fa-f]{6}$'),
    CONSTRAINT ck_system_color_secondary_hex
        CHECK (secondary_color ~ '^#[0-9A-Fa-f]{6}$'),
    CONSTRAINT ck_system_color_theme_mode
        CHECK (theme_mode IN ('light', 'dark', 'system')),
    CONSTRAINT ck_system_shelf_life_years
        CHECK (shelf_life_years BETWEEN 1 AND 30),
    CONSTRAINT ck_system_shelf_life_reminder_years
        CHECK (shelf_life_reminder_years >= 0 AND shelf_life_reminder_years < shelf_life_years)
);

CREATE INDEX IF NOT EXISTS ix_system_color_updated_by
    ON system_color (updated_by);

INSERT INTO system_color (
    id,
    primary_color,
    secondary_color,
    theme_mode
)
VALUES (1, '#000034', '#8B0000', 'system')
ON CONFLICT (id) DO NOTHING;


-- Table 9: departments
CREATE TABLE IF NOT EXISTS departments (
    department_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    department_name VARCHAR(150) NOT NULL UNIQUE
        CHECK (BTRIM(department_name) <> ''),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- Table 10: shared_documents
CREATE TABLE IF NOT EXISTS shared_documents (
    document_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_name VARCHAR(255) NOT NULL
        CHECK (BTRIM(file_name) <> ''),
    file_path VARCHAR(500) NOT NULL
        CHECK (BTRIM(file_path) <> ''),
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- Table 11: program_events
CREATE TABLE IF NOT EXISTS program_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- The Event ID people see: year created and a running number, e.g. 2026-EVT-01 (set by trigger).
    event_code VARCHAR(20) NOT NULL,
    event_title VARCHAR(200) NOT NULL,
    event_description TEXT,
    event_type VARCHAR(50),
    department_id BIGINT
        REFERENCES departments(department_id) ON DELETE SET NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    academic_year VARCHAR(20),
    -- Program and Activity Schedule: the submission deadline is never stored; it is
    -- start_date - proposal_lead_days, so it cannot go out of date.
    proposal_lead_days INTEGER,
    submission_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    submitted_at TIMESTAMPTZ,
    submitted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Archive (soft delete): archived rows stay here with their ids and links so they can be restored.
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255),
    -- Permanently deleted, but other records still refer to this row: hidden everywhere, kept only as their reference.
    purged_at TIMESTAMPTZ,
    CONSTRAINT ck_program_event_purged CHECK (purged_at IS NULL OR is_deleted),
    CONSTRAINT ck_program_event_deleted CHECK (is_deleted = (deleted_at IS NOT NULL)),
    CONSTRAINT uq_program_event_code UNIQUE (event_code),
    CONSTRAINT ck_program_event_code CHECK (event_code ~ '^[0-9]{4}-EVT-[0-9]{2,}$'),
    CONSTRAINT ck_program_event_dates CHECK (end_date >= start_date),
    CONSTRAINT ck_program_event_lead_days
        CHECK (proposal_lead_days IS NULL OR proposal_lead_days BETWEEN 0 AND 365),
    CONSTRAINT ck_program_event_submission_status
        CHECK (submission_status IN ('PENDING', 'SUBMITTED')),
    CONSTRAINT ck_program_event_submitted_at
        CHECK (submission_status = 'PENDING' OR submitted_at IS NOT NULL)
);


-- Table 12: procurement_activities
CREATE TABLE IF NOT EXISTS procurement_activities (
    activity_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT
        REFERENCES program_events(event_id) ON DELETE SET NULL,
    activity_title VARCHAR(200) NOT NULL,
    activity_description TEXT,
    proposal_lead_days INTEGER,
    submission_deadline TIMESTAMPTZ,
    deadline_is_manual BOOLEAN NOT NULL DEFAULT FALSE,
    deadline_needs_review BOOLEAN NOT NULL DEFAULT FALSE,
    reminder_days_before INTEGER[] NOT NULL DEFAULT '{}',
    activity_status VARCHAR(30) NOT NULL DEFAULT 'DRAFT',
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_activity_status
        CHECK (activity_status IN ('DRAFT', 'ACTIVE', 'COMPLETED', 'CANCELLED')),
    CONSTRAINT ck_activity_lead_days
        CHECK (proposal_lead_days IS NULL OR proposal_lead_days >= 0),
    CONSTRAINT ck_activity_reminder_days
        CHECK (0 <= ALL(reminder_days_before))
);


-- Table 13: procurement_activity_departments
CREATE TABLE IF NOT EXISTS procurement_activity_departments (
    activity_department_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    activity_id BIGINT NOT NULL
        REFERENCES procurement_activities(activity_id) ON DELETE CASCADE,
    department_id BIGINT NOT NULL
        REFERENCES departments(department_id) ON DELETE RESTRICT,
    event_head_name VARCHAR(150),
    event_head_email VARCHAR(255),
    proposal_required BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_activity_department
        UNIQUE (activity_id, department_id),

    CONSTRAINT ck_event_head_details
        CHECK (
            NOT proposal_required
            OR (
                NULLIF(BTRIM(event_head_name), '') IS NOT NULL
                AND NULLIF(BTRIM(event_head_email), '') IS NOT NULL
            )
        )
);


-- Table 14: procurement_activity_history
CREATE TABLE IF NOT EXISTS procurement_activity_history (
    history_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    activity_id BIGINT NOT NULL
        REFERENCES procurement_activities(activity_id) ON DELETE CASCADE,
    changed_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    action_type VARCHAR(50) NOT NULL,
    field_name VARCHAR(100),
    old_value TEXT,
    new_value TEXT,
    remarks TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- Table 14a: procurement_offices
-- Offices a proposal can be routed to. Managed by the administrator under System Configuration > Offices.
CREATE TABLE IF NOT EXISTS procurement_offices (
    office_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    office_name VARCHAR(150) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_procurement_office_name CHECK (BTRIM(office_name) <> '')
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_procurement_office_name
    ON procurement_offices (LOWER(REGEXP_REPLACE(BTRIM(office_name), '\s+', ' ', 'g')));

CREATE UNIQUE INDEX IF NOT EXISTS uq_procurement_office_default
    ON procurement_offices (is_default) WHERE is_default;

INSERT INTO procurement_offices (office_name, is_default, sort_order) VALUES
    ('CCSFP', TRUE, 1),
    ('Budget Office', FALSE, 2),
    ('Financial Office', FALSE, 3),
    ('Accounting Office', FALSE, 4),
    ('Mayor''s Office', FALSE, 5),
    ('GSO (General Services Office)', FALSE, 6)
ON CONFLICT DO NOTHING;


-- Table 15: procurement_proposals
-- A proposal is created either by a department proposal (activity_department_id) or automatically when a
-- Program and Activity Schedule event is submitted (event_id; one proposal per uploaded document, event_document_id).
-- Its PROP ID is proposal_id. office_id is the current office; tracked_at is the time of the latest tracking entry.
CREATE TABLE IF NOT EXISTS procurement_proposals (
    proposal_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- The PROP ID people see: the official Proposal No. written on the proposal (e.g. 2027-CCSFP-03), verified on the
    -- Event page; without one, year created and a running number, e.g. 2026-0001 (set by trigger).
    proposal_code VARCHAR(50) NOT NULL,
    activity_department_id BIGINT
        REFERENCES procurement_activity_departments(activity_department_id)
        ON DELETE RESTRICT,
    event_id BIGINT
        REFERENCES program_events(event_id) ON DELETE RESTRICT,
    event_document_id BIGINT,
    office_id BIGINT NOT NULL
        REFERENCES procurement_offices(office_id) ON DELETE RESTRICT,
    tracked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    current_version_id BIGINT,
    proposal_status VARCHAR(30) NOT NULL DEFAULT 'PENDING',
    submitted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    submitted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Archive (soft delete): archived rows stay here with their ids and links so they can be restored.
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255),
    deleted_with_event BOOLEAN NOT NULL DEFAULT FALSE,
    -- Permanently deleted, but other records still refer to this row: hidden everywhere, kept only as their reference.
    purged_at TIMESTAMPTZ,
    CONSTRAINT ck_proposal_purged CHECK (purged_at IS NULL OR is_deleted),
    CONSTRAINT uq_proposal_activity_department
        UNIQUE (activity_department_id),
    CONSTRAINT ck_proposal_deleted CHECK (is_deleted = (deleted_at IS NOT NULL)),
    CONSTRAINT ck_proposal_deleted_with_event CHECK (NOT deleted_with_event OR is_deleted),
    CONSTRAINT uq_proposal_code UNIQUE (proposal_code),
    CONSTRAINT ck_proposal_code CHECK (
        proposal_code ~ '^[A-Za-z0-9]+([./-][A-Za-z0-9]+)*$' AND proposal_code ~ '[0-9]'
        AND char_length(proposal_code) BETWEEN 3 AND 50),
    CONSTRAINT ck_proposal_source
        CHECK (activity_department_id IS NOT NULL OR event_id IS NOT NULL),
    CONSTRAINT ck_proposal_status
        CHECK (proposal_status IN (
            'PENDING', 'SUBMITTED', 'UNDER_REVIEW',
            'FOR_REVISION', 'RESUBMITTED', 'ACCEPTED', 'REJECTED'
        ))
);


-- Table 15b: procurement_proposal_tracking
-- Append-only history of the office a proposal sat in. Office names are stored as they were at the time.
CREATE TABLE IF NOT EXISTS procurement_proposal_tracking (
    tracking_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id BIGINT NOT NULL
        REFERENCES procurement_proposals(proposal_id) ON DELETE RESTRICT,
    previous_office_id BIGINT REFERENCES procurement_offices(office_id) ON DELETE RESTRICT,
    previous_office_name VARCHAR(150),
    new_office_id BIGINT NOT NULL REFERENCES procurement_offices(office_id) ON DELETE RESTRICT,
    new_office_name VARCHAR(150) NOT NULL,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by_name VARCHAR(255) NOT NULL DEFAULT 'System',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_tracking_previous_pair CHECK ((previous_office_id IS NULL) = (previous_office_name IS NULL)),
    CONSTRAINT ck_tracking_office_changed CHECK (previous_office_id IS NULL OR previous_office_id <> new_office_id)
);


-- Table 16: procurement_proposal_versions
CREATE TABLE IF NOT EXISTS procurement_proposal_versions (
    version_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id BIGINT NOT NULL
        REFERENCES procurement_proposals(proposal_id) ON DELETE CASCADE,
    document_id BIGINT NOT NULL
        REFERENCES shared_documents(document_id) ON DELETE RESTRICT,
    version_number INTEGER NOT NULL,
    submitted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    submission_remarks TEXT,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_proposal_version_number
        UNIQUE (proposal_id, version_number),
    CONSTRAINT uq_proposal_version_pair
        UNIQUE (proposal_id, version_id),
    CONSTRAINT ck_proposal_version_number
        CHECK (version_number > 0)
);


-- Table 17: procurement_proposal_reviews
CREATE TABLE IF NOT EXISTS procurement_proposal_reviews (
    review_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id BIGINT NOT NULL,
    version_id BIGINT NOT NULL,
    reviewed_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    review_status VARCHAR(30) NOT NULL,
    review_remarks TEXT,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_review_proposal_version
        FOREIGN KEY (proposal_id, version_id)
        REFERENCES procurement_proposal_versions(proposal_id, version_id)
        ON DELETE CASCADE,
    CONSTRAINT ck_review_status
        CHECK (review_status IN ('ACCEPTED', 'FOR_REVISION', 'REJECTED'))
);


-- Table 18: procurement_proposal_forwardings
CREATE TABLE IF NOT EXISTS procurement_proposal_forwardings (
    forwarding_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id BIGINT NOT NULL,
    version_id BIGINT NOT NULL,
    destination VARCHAR(200) NOT NULL,
    forwarded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    forwarded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reference_number VARCHAR(100),
    remarks TEXT,
    proof_document_id BIGINT
        REFERENCES shared_documents(document_id) ON DELETE SET NULL,
    CONSTRAINT fk_forwarding_proposal_version
        FOREIGN KEY (proposal_id, version_id)
        REFERENCES procurement_proposal_versions(proposal_id, version_id)
        ON DELETE CASCADE
);


-- Table 19: approved_aip
CREATE TABLE IF NOT EXISTS approved_aip (
    approved_aip_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    budget_year INTEGER NOT NULL,
    document_id BIGINT NOT NULL
        REFERENCES shared_documents(document_id) ON DELETE RESTRICT,
    reference_number VARCHAR(100),
    approval_date DATE,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_approved_aip_budget_year UNIQUE (budget_year),
    CONSTRAINT ck_approved_aip_year CHECK (budget_year >= 2000)
);


-- Table 20: supplemental_aip
CREATE TABLE IF NOT EXISTS supplemental_aip (
    supplemental_aip_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approved_aip_id BIGINT
        REFERENCES approved_aip(approved_aip_id) ON DELETE SET NULL,
    budget_year INTEGER NOT NULL,
    document_id BIGINT NOT NULL
        REFERENCES shared_documents(document_id) ON DELETE RESTRICT,
    reference_number VARCHAR(100),
    approval_date DATE,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_supplemental_aip_year CHECK (budget_year >= 2000)
);


-- Table 21: aip_activities
CREATE TABLE IF NOT EXISTS aip_activities (
    aip_activity_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approved_aip_id BIGINT
        REFERENCES approved_aip(approved_aip_id) ON DELETE CASCADE,
    supplemental_aip_id BIGINT
        REFERENCES supplemental_aip(supplemental_aip_id) ON DELETE CASCADE,
    activity_code VARCHAR(50),
    activity_name VARCHAR(255) NOT NULL,
    description TEXT,
    department_id BIGINT
        REFERENCES departments(department_id) ON DELETE SET NULL,
    allocated_budget NUMERIC(14,2) NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_aip_activity_source
        CHECK (
            (approved_aip_id IS NOT NULL AND supplemental_aip_id IS NULL)
            OR
            (approved_aip_id IS NULL AND supplemental_aip_id IS NOT NULL)
        ),
    CONSTRAINT ck_aip_allocated_budget CHECK (allocated_budget >= 0)
);


-- Table 22: procurement_proposal_aip_allocations
CREATE TABLE IF NOT EXISTS procurement_proposal_aip_allocations (
    allocation_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id BIGINT NOT NULL
        REFERENCES procurement_proposals(proposal_id) ON DELETE CASCADE,
    aip_activity_id BIGINT NOT NULL
        REFERENCES aip_activities(aip_activity_id) ON DELETE RESTRICT,
    allocated_amount NUMERIC(14,2) NOT NULL,
    remarks TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_proposal_aip_activity
        UNIQUE (proposal_id, aip_activity_id),
    CONSTRAINT ck_proposal_aip_amount CHECK (allocated_amount >= 0)
);


-- Table 23: notifications
CREATE TABLE IF NOT EXISTS notifications (
    notification_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recipient_user_id BIGINT
        REFERENCES users(user_id) ON DELETE CASCADE,
    recipient_email VARCHAR(255),
    channel VARCHAR(20) NOT NULL,
    event_trigger VARCHAR(100) NOT NULL,
    reference_type VARCHAR(50),
    reference_id BIGINT,
    title VARCHAR(200) NOT NULL,
    message TEXT NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    read_at TIMESTAMPTZ,
    delivery_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    sent_at TIMESTAMPTZ,
    error_message TEXT,
    scheduled_for TIMESTAMPTZ,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    next_attempt_at TIMESTAMPTZ,
    deduplication_key VARCHAR(255),
    provider_message_id VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Archive (soft delete): archived rows stay here with their ids and links so they can be restored.
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255),
    CONSTRAINT ck_notification_deleted CHECK (is_deleted = (deleted_at IS NOT NULL)),
    CONSTRAINT ck_notification_channel
        CHECK (channel IN ('IN_SYSTEM', 'EMAIL')),
    CONSTRAINT ck_notification_delivery_status
        CHECK (delivery_status IN ('PENDING', 'SENT', 'FAILED')),
    CONSTRAINT ck_notification_recipient
        CHECK (
            (channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL)
            OR
            (channel = 'EMAIL' AND recipient_email IS NOT NULL)
        ),
    CONSTRAINT ck_notification_attempt_count
        CHECK (attempt_count >= 0)
);


-- Table 24: procurement_notification_settings
CREATE TABLE IF NOT EXISTS procurement_notification_settings (
    setting_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    activity_department_id BIGINT NOT NULL UNIQUE
        REFERENCES procurement_activity_departments(activity_department_id)
        ON DELETE CASCADE,
    email_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    deadline_reminders_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    overdue_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    deadline_change_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    proposal_requirement_change_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    proposal_submission_notifications_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    notify_procurement_officer BOOLEAN NOT NULL DEFAULT FALSE,
    reminder_days_before INTEGER[] NOT NULL DEFAULT ARRAY[]::INTEGER[],
    overdue_reminder_interval_days INTEGER DEFAULT 1,
    procurement_officer_emails VARCHAR(255)[] NOT NULL
        DEFAULT ARRAY[]::VARCHAR[],
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_notification_setting_overdue_interval
        CHECK (
            overdue_reminder_interval_days IS NULL
            OR overdue_reminder_interval_days > 0
        ),
    CONSTRAINT ck_notification_setting_reminder_days
        CHECK (0 <= ALL(reminder_days_before))
);


-- Table 25: procurement_event_notification_schedules
-- One reminder per row, relative to the event's submission deadline:
-- days_offset < 0 = days before, 0 = on the deadline, > 0 = days after.
CREATE TABLE IF NOT EXISTS procurement_event_notification_schedules (
    schedule_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL
        REFERENCES program_events(event_id) ON DELETE CASCADE,
    days_offset INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_event_notification_offset UNIQUE (event_id, days_offset),
    CONSTRAINT ck_event_notification_offset CHECK (days_offset BETWEEN -365 AND 365)
);


-- Table 26: procurement_event_documents
-- Proposal documents of an event. The file itself lives in shared_documents.
CREATE TABLE IF NOT EXISTS procurement_event_documents (
    event_document_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id BIGINT NOT NULL
        REFERENCES program_events(event_id) ON DELETE CASCADE,
    document_id BIGINT NOT NULL UNIQUE
        REFERENCES shared_documents(document_id) ON DELETE RESTRICT,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    -- Official Proposal No. of the document, verified on upload; becomes the PROP ID when the event is submitted.
    proposal_number VARCHAR(50),
    CONSTRAINT uq_event_document_event UNIQUE (event_document_id, event_id),
    CONSTRAINT ck_event_document_proposal_number CHECK (
        proposal_number IS NULL OR (proposal_number ~ '^[A-Za-z0-9]+([./-][A-Za-z0-9]+)*$' AND proposal_number ~ '[0-9]'
        AND char_length(proposal_number) BETWEEN 3 AND 50))
);
-- One Proposal No. is never used twice, whatever its letter case.
CREATE UNIQUE INDEX IF NOT EXISTS uq_event_document_proposal_number
    ON procurement_event_documents (UPPER(proposal_number)) WHERE proposal_number IS NOT NULL;

-- Each uploaded document of a submitted event becomes its own proposal.
ALTER TABLE procurement_proposals DROP CONSTRAINT IF EXISTS fk_proposal_event_document;
ALTER TABLE procurement_proposals ADD CONSTRAINT fk_proposal_event_document
    FOREIGN KEY (event_document_id, event_id)
    REFERENCES procurement_event_documents (event_document_id, event_id) ON DELETE RESTRICT;


-- Indexes
CREATE INDEX IF NOT EXISTS idx_program_events_dates
    ON program_events (start_date, end_date);

CREATE INDEX IF NOT EXISTS idx_program_events_submission_status
    ON program_events (submission_status);

CREATE INDEX IF NOT EXISTS idx_event_notification_schedules_event
    ON procurement_event_notification_schedules (event_id);

CREATE INDEX IF NOT EXISTS idx_event_documents_event
    ON procurement_event_documents (event_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_event_document
    ON procurement_proposals (event_document_id)
    WHERE event_document_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_proposals_event
    ON procurement_proposals (event_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_code_upper
    ON procurement_proposals (UPPER(proposal_code));

CREATE INDEX IF NOT EXISTS idx_proposals_office
    ON procurement_proposals (office_id);

CREATE INDEX IF NOT EXISTS idx_proposals_tracked_at
    ON procurement_proposals (tracked_at);

CREATE INDEX IF NOT EXISTS idx_program_events_deleted
    ON program_events (deleted_at) WHERE is_deleted;

CREATE INDEX IF NOT EXISTS idx_proposals_deleted
    ON procurement_proposals (deleted_at) WHERE is_deleted;

CREATE INDEX IF NOT EXISTS idx_notifications_deleted
    ON notifications (recipient_user_id, deleted_at) WHERE is_deleted;

CREATE INDEX IF NOT EXISTS idx_proposal_tracking_proposal
    ON procurement_proposal_tracking (proposal_id, tracking_id);

CREATE INDEX IF NOT EXISTS idx_activities_deadline
    ON procurement_activities (submission_deadline);

CREATE INDEX IF NOT EXISTS idx_activities_status
    ON procurement_activities (activity_status);

CREATE INDEX IF NOT EXISTS idx_activity_departments_department
    ON procurement_activity_departments (department_id);

CREATE INDEX IF NOT EXISTS idx_activity_history_activity
    ON procurement_activity_history (activity_id);

CREATE INDEX IF NOT EXISTS idx_proposals_status
    ON procurement_proposals (proposal_status);

CREATE INDEX IF NOT EXISTS idx_proposal_versions_proposal
    ON procurement_proposal_versions (proposal_id);

CREATE INDEX IF NOT EXISTS idx_proposal_reviews_proposal
    ON procurement_proposal_reviews (proposal_id);

CREATE INDEX IF NOT EXISTS idx_proposal_forwardings_proposal
    ON procurement_proposal_forwardings (proposal_id);

CREATE INDEX IF NOT EXISTS idx_supplemental_aip_year
    ON supplemental_aip (budget_year);

CREATE INDEX IF NOT EXISTS idx_aip_activities_department
    ON aip_activities (department_id);

CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
    ON notifications (recipient_user_id, is_read, created_at DESC)
    WHERE channel = 'IN_SYSTEM';

CREATE INDEX IF NOT EXISTS idx_notifications_email_status
    ON notifications (delivery_status, scheduled_for)
    WHERE channel = 'EMAIL';

CREATE INDEX IF NOT EXISTS idx_notifications_email_retry
    ON notifications (delivery_status, next_attempt_at)
    WHERE channel = 'EMAIL'
      AND delivery_status IN ('PENDING', 'FAILED');

CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_deduplication_key
    ON notifications (deduplication_key)
    WHERE deduplication_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_procurement_notification_settings_assignment
    ON procurement_notification_settings (activity_department_id);


-- Timestamp triggers
DROP TRIGGER IF EXISTS trg_users_updated_at ON users;
CREATE TRIGGER trg_users_updated_at
BEFORE UPDATE ON users
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_user_authentication_updated_at ON user_authentication;
CREATE TRIGGER trg_user_authentication_updated_at
BEFORE UPDATE ON user_authentication
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_user_account_status_updated_at ON user_account_status;
CREATE TRIGGER trg_user_account_status_updated_at
BEFORE UPDATE ON user_account_status
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_user_certificates_updated_at ON user_appointment_certificates;
CREATE TRIGGER trg_user_certificates_updated_at
BEFORE UPDATE ON user_appointment_certificates
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_terms_updated_at ON terms_and_conditions;
CREATE TRIGGER trg_terms_updated_at
BEFORE UPDATE ON terms_and_conditions
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_system_color_updated_at ON system_color;
CREATE TRIGGER trg_system_color_updated_at
BEFORE UPDATE ON system_color
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_departments_updated_at ON departments;
CREATE TRIGGER trg_departments_updated_at
BEFORE UPDATE ON departments
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_procurement_activities_updated_at ON procurement_activities;
CREATE TRIGGER trg_procurement_activities_updated_at
BEFORE UPDATE ON procurement_activities
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Readable IDs: PROP ID (2026-0001) and Event ID (2026-EVT-01).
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
CREATE OR REPLACE FUNCTION event_next_code(created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    prefix TEXT := to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY') || '-EVT-';
    nxt INTEGER;
BEGIN
    -- One writer at a time per year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext('program_events:' || prefix));
    SELECT COALESCE(MAX(SUBSTRING(event_code FROM 10)::INTEGER), 0) + 1 INTO nxt
        FROM program_events WHERE event_code LIKE prefix || '%';
    RETURN prefix || LPAD(nxt::TEXT, GREATEST(2, LENGTH(nxt::TEXT)), '0');
END;
$fn$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION program_events_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.event_code IS NULL THEN
        NEW.event_code := event_next_code(NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION procurement_proposal_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.proposal_code IS NULL THEN
        NEW.proposal_code := procurement_next_code('procurement_proposals', 'proposal_code', NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_program_events_set_code ON program_events;
CREATE TRIGGER trg_program_events_set_code BEFORE INSERT ON program_events
    FOR EACH ROW EXECUTE FUNCTION program_events_set_code();

DROP TRIGGER IF EXISTS trg_proposal_set_code ON procurement_proposals;
CREATE TRIGGER trg_proposal_set_code BEFORE INSERT ON procurement_proposals
    FOR EACH ROW EXECUTE FUNCTION procurement_proposal_set_code();

DROP TRIGGER IF EXISTS trg_procurement_offices_updated_at ON procurement_offices;
CREATE TRIGGER trg_procurement_offices_updated_at
BEFORE UPDATE ON procurement_offices
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- A proposal created without an office (department proposals) starts in the default office.
CREATE OR REPLACE FUNCTION procurement_proposal_default_office() RETURNS trigger AS $fn$
BEGIN
    IF NEW.office_id IS NULL THEN
        SELECT office_id INTO NEW.office_id FROM procurement_offices WHERE is_default;
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_proposal_default_office ON procurement_proposals;
CREATE TRIGGER trg_proposal_default_office BEFORE INSERT ON procurement_proposals
    FOR EACH ROW EXECUTE FUNCTION procurement_proposal_default_office();

-- Tracking history is never edited or removed (an account being deleted may blank updated_by).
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

DROP TRIGGER IF EXISTS trg_tracking_immutable ON procurement_proposal_tracking;
CREATE TRIGGER trg_tracking_immutable BEFORE UPDATE OR DELETE ON procurement_proposal_tracking
    FOR EACH ROW EXECUTE FUNCTION procurement_tracking_immutable();

DROP TRIGGER IF EXISTS trg_procurement_proposals_updated_at ON procurement_proposals;
CREATE TRIGGER trg_procurement_proposals_updated_at
BEFORE UPDATE ON procurement_proposals
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_approved_aip_updated_at ON approved_aip;
CREATE TRIGGER trg_approved_aip_updated_at
BEFORE UPDATE ON approved_aip
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_supplemental_aip_updated_at ON supplemental_aip;
CREATE TRIGGER trg_supplemental_aip_updated_at
BEFORE UPDATE ON supplemental_aip
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_aip_activities_updated_at ON aip_activities;
CREATE TRIGGER trg_aip_activities_updated_at
BEFORE UPDATE ON aip_activities
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_procurement_notification_settings_updated_at
    ON procurement_notification_settings;
CREATE TRIGGER trg_procurement_notification_settings_updated_at
BEFORE UPDATE ON procurement_notification_settings
FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- Validate accepted Terms and Conditions versions
CREATE OR REPLACE FUNCTION validate_terms_acceptance()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.record_type = 'ACCEPTANCE' THEN
        IF NOT EXISTS (
            SELECT 1
            FROM terms_and_conditions
            WHERE terms_id = NEW.accepted_version_id
              AND record_type = 'PUBLISHED'
        ) THEN
            RAISE EXCEPTION
                'Acceptance must reference a published Terms and Conditions version.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_terms_acceptance
    ON terms_and_conditions;
CREATE TRIGGER trg_validate_terms_acceptance
BEFORE INSERT OR UPDATE ON terms_and_conditions
FOR EACH ROW EXECUTE FUNCTION validate_terms_acceptance();


-- Keep published Terms and Conditions versions immutable
CREATE OR REPLACE FUNCTION protect_published_terms()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.record_type = 'PUBLISHED' THEN
        RAISE EXCEPTION
            'Published Terms and Conditions versions cannot be modified or deleted.';
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_protect_published_terms
    ON terms_and_conditions;
CREATE TRIGGER trg_protect_published_terms
BEFORE UPDATE OR DELETE ON terms_and_conditions
FOR EACH ROW EXECUTE FUNCTION protect_published_terms();


-- Validate the selected proposal version
CREATE OR REPLACE FUNCTION validate_proposal_current_version()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.current_version_id IS NOT NULL
       AND NOT EXISTS (
            SELECT 1
            FROM procurement_proposal_versions
            WHERE version_id = NEW.current_version_id
              AND proposal_id = NEW.proposal_id
       ) THEN
        RAISE EXCEPTION
            'The selected version does not belong to this proposal.';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_proposal_current_version
    ON procurement_proposals;
CREATE TRIGGER trg_validate_proposal_current_version
BEFORE INSERT OR UPDATE OF proposal_id, current_version_id
ON procurement_proposals
FOR EACH ROW EXECUTE FUNCTION validate_proposal_current_version();


-- Clear the selected version when that version is deleted
CREATE OR REPLACE FUNCTION clear_deleted_proposal_version()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE procurement_proposals
    SET current_version_id = NULL
    WHERE proposal_id = OLD.proposal_id
      AND current_version_id = OLD.version_id;

    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clear_deleted_proposal_version
    ON procurement_proposal_versions;
CREATE TRIGGER trg_clear_deleted_proposal_version
BEFORE DELETE ON procurement_proposal_versions
FOR EACH ROW EXECUTE FUNCTION clear_deleted_proposal_version();


COMMIT;

SELECT
    table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_type = 'BASE TABLE'
ORDER BY table_name;

-- Registration positions (managed from Administrator > System Configuration)
CREATE TABLE IF NOT EXISTS registration_positions (
    position_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    color VARCHAR(7) NOT NULL DEFAULT '#475569',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_registration_position_name CHECK (NULLIF(BTRIM(name), '') IS NOT NULL),
    CONSTRAINT ck_registration_position_color CHECK (color ~ '^#[0-9A-Fa-f]{6}$')
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_registration_positions_name_lower
    ON registration_positions (LOWER(name));

INSERT INTO registration_positions (name, color, sort_order)
VALUES
    ('Laboratory Custodian', '#0F766E', 1),
    ('Supply and Property Officer', '#B45309', 2),
    ('Procurement Officer', '#a0d81d', 3)
ON CONFLICT DO NOTHING;

-- Delivery Monitoring (see migrations/manual/16_supplier_deliveries.sql)

CREATE TABLE IF NOT EXISTS delivery_records (
    record_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    delivery_code VARCHAR(20) NOT NULL,                   -- e.g. DEL-2026-001 (set by trigger)
    po_reference_no VARCHAR(100),                 -- kept from older records
    po_file_name VARCHAR(255),                    -- uploaded purchase order document
    po_stored_name VARCHAR(255),
    po_file_size BIGINT,
    supplier VARCHAR(200) NOT NULL,
    category VARCHAR(150) NOT NULL,
    expected_date DATE,
    receiving_office VARCHAR(150),
    remarks TEXT,
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Archive (soft delete): a deleted record stays here so it can be restored.
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255),
    CONSTRAINT ck_delivery_record_deleted CHECK (is_deleted = (deleted_at IS NOT NULL)),
    CONSTRAINT uq_delivery_record_code UNIQUE (delivery_code),
    CONSTRAINT ck_delivery_record_code CHECK (delivery_code ~ '^DEL-[0-9]{4}-[0-9]{3,}$'),
    CONSTRAINT ck_delivery_record_supplier CHECK (BTRIM(supplier) <> ''),
    CONSTRAINT ck_delivery_record_category CHECK (BTRIM(category) <> '')
);

-- Next Delivery ID of the year (Manila time): DEL-2026-001, DEL-2026-002, ...
CREATE OR REPLACE FUNCTION delivery_next_code(created TIMESTAMPTZ) RETURNS TEXT AS $fn$
DECLARE
    prefix TEXT := 'DEL-' || to_char(created AT TIME ZONE 'Asia/Manila', 'YYYY') || '-';
    nxt INTEGER;
BEGIN
    -- One writer at a time per year, so numbers follow each other with no repeats.
    PERFORM pg_advisory_xact_lock(hashtext('delivery_records:' || prefix));
    SELECT COALESCE(MAX(SUBSTRING(delivery_code FROM 10)::INTEGER), 0) + 1 INTO nxt
        FROM delivery_records WHERE delivery_code LIKE prefix || '%';
    RETURN prefix || LPAD(nxt::TEXT, GREATEST(3, LENGTH(nxt::TEXT)), '0');
END;
$fn$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION delivery_record_set_code() RETURNS trigger AS $fn$
BEGIN
    IF NEW.delivery_code IS NULL THEN
        NEW.delivery_code := delivery_next_code(NEW.created_at);
    END IF;
    RETURN NEW;
END;
$fn$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_delivery_record_set_code ON delivery_records;
CREATE TRIGGER trg_delivery_record_set_code BEFORE INSERT ON delivery_records
    FOR EACH ROW EXECUTE FUNCTION delivery_record_set_code();

-- Purchase order files of a delivery record (po_file_name, po_stored_name and po_file_size above are from before
-- a record could hold several, and stay empty).
CREATE TABLE IF NOT EXISTS delivery_po_files (
    file_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    file_name VARCHAR(255) NOT NULL,
    stored_name VARCHAR(255) NOT NULL,
    file_size BIGINT,
    uploaded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_delivery_po_file_stored UNIQUE (stored_name),
    CONSTRAINT ck_delivery_po_file_name CHECK (BTRIM(file_name) <> '')
);
CREATE INDEX IF NOT EXISTS idx_delivery_po_files_record ON delivery_po_files (record_id, file_id);

CREATE TABLE IF NOT EXISTS delivery_items (
    item_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    item_name VARCHAR(500) NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,            -- ordered
    unit VARCHAR(30),
    unit_cost NUMERIC(14, 2),                       -- Total is quantity x unit_cost, not stored
    aip_reference_number VARCHAR(50),               -- Annual Investment Plan reference number
    expense_class VARCHAR(50),                      -- MOOE, PS, CO...: from the proposal it was imported from
    delivered_quantity INTEGER NOT NULL DEFAULT 0,  -- running total of its delivery_transactions
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_delivery_item_name CHECK (BTRIM(item_name) <> ''),
    CONSTRAINT ck_delivery_item_quantity CHECK (quantity > 0),
    CONSTRAINT ck_delivery_item_delivered CHECK (delivered_quantity >= 0 AND delivered_quantity <= quantity),
    CONSTRAINT ck_delivery_item_unit_cost CHECK (unit_cost IS NULL OR unit_cost >= 0)
);

CREATE TABLE IF NOT EXISTS delivery_transactions (
    transaction_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id BIGINT NOT NULL REFERENCES delivery_items(item_id) ON DELETE CASCADE,
    action VARCHAR(20) NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 0,          -- delivered in this transaction (a reversal is negative)
    delivered_total INTEGER NOT NULL DEFAULT 0,   -- delivered quantity after this transaction
    delivery_date DATE,
    received_by VARCHAR(150),
    receiving_office VARCHAR(150),
    reference_number VARCHAR(100),
    remarks TEXT,
    proof_file_name VARCHAR(255),
    proof_stored_name VARCHAR(255),
    proof_file_size BIGINT,
    reverses_id BIGINT REFERENCES delivery_transactions(transaction_id) ON DELETE CASCADE,
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_delivery_tx_action CHECK (action IN ('CREATED', 'UPDATED', 'RECEIVED', 'CONFIRMED', 'CORRECTED', 'REVERSED')),
    CONSTRAINT ck_delivery_tx_total CHECK (delivered_total >= 0)
);

CREATE INDEX IF NOT EXISTS idx_delivery_tx_item ON delivery_transactions (item_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_tx_reverses ON delivery_transactions (reverses_id);
CREATE INDEX IF NOT EXISTS idx_delivery_items_record ON delivery_items (record_id);
CREATE INDEX IF NOT EXISTS idx_delivery_records_updated ON delivery_records (updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_records_expected ON delivery_records (expected_date);
CREATE INDEX IF NOT EXISTS idx_delivery_records_deleted ON delivery_records (is_deleted, deleted_at DESC);

-- IT Asset Management (Laboratory Custodian): one master inventory of laboratory IT equipment, filled only from
-- official Excel or CSV property records, and the history of those imports with the files themselves.
-- Adds two tables; nothing existing is changed. Safe to run more than once. Run after 18_delivery_archive_po_files.sql.

-- One row per imported file: who imported it, how its columns were read and what it changed.
CREATE TABLE IF NOT EXISTS it_asset_imports (
    import_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_name VARCHAR(255) NOT NULL,
    stored_name VARCHAR(255) NOT NULL,            -- the original file, kept in uploads/it_asset_imports
    file_size BIGINT,
    sheet_name VARCHAR(150),
    column_map TEXT,                              -- JSON: inventory field -> column name in the file
    total_rows INTEGER NOT NULL DEFAULT 0,
    added_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    report TEXT,                                  -- JSON: the added, updated and skipped rows
    imported_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    imported_by_name VARCHAR(255),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_it_asset_import_stored UNIQUE (stored_name),
    CONSTRAINT ck_it_asset_import_name CHECK (BTRIM(file_name) <> '')
);
CREATE INDEX IF NOT EXISTS idx_it_asset_imports_at ON it_asset_imports (imported_at DESC);

-- The master inventory. The Property Number identifies an asset (one row per number, whatever its capitals).
-- Official fields come only from imports; condition, location, accountable person, assigned user and remarks can also
-- be edited by the Laboratory Custodian. Assets are never deleted.
CREATE TABLE IF NOT EXISTS it_assets (
    asset_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    property_number VARCHAR(100) NOT NULL,
    old_property_code VARCHAR(100),
    new_property_code VARCHAR(100),
    description TEXT,
    acquisition_year SMALLINT,                    -- only the year of acquisition is kept
    acquisition_date_text VARCHAR(100),           -- the value as written in the file when it is not a valid year
    acquisition_cost NUMERIC(14, 2),
    accountable_person VARCHAR(255),
    assigned_to VARCHAR(255),
    office VARCHAR(255),
    location VARCHAR(255),
    condition VARCHAR(100),
    remarks TEXT,
    first_import_id BIGINT REFERENCES it_asset_imports(import_id) ON DELETE SET NULL,
    last_import_id BIGINT REFERENCES it_asset_imports(import_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_it_asset_property_number CHECK (BTRIM(property_number) <> ''),
    CONSTRAINT ck_it_asset_cost CHECK (acquisition_cost IS NULL OR acquisition_cost >= 0),
    CONSTRAINT ck_it_asset_acquisition_year CHECK (acquisition_year IS NULL OR acquisition_year BETWEEN 1900 AND 2100)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_it_assets_property_number ON it_assets (LOWER(property_number));
CREATE INDEX IF NOT EXISTS idx_it_assets_acquisition_year ON it_assets (acquisition_year);
CREATE INDEX IF NOT EXISTS idx_it_assets_office ON it_assets (office);
CREATE INDEX IF NOT EXISTS idx_it_assets_location ON it_assets (location);

-- Laboratories, their stations and the IT assets at each station (migrations/manual/20_laboratories.sql)
CREATE TABLE IF NOT EXISTS laboratories (
    lab_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    room VARCHAR(255),                            -- room or building
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_laboratory_name CHECK (BTRIM(name) <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_laboratories_name ON laboratories (LOWER(name));

-- One computer station of a laboratory. Its condition is set by the Laboratory Custodian.
CREATE TABLE IF NOT EXISTS lab_stations (
    station_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lab_id BIGINT NOT NULL REFERENCES laboratories(lab_id) ON DELETE CASCADE,
    name VARCHAR(50) NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,          -- the order of the stations in the laboratory
    condition VARCHAR(100),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_lab_station_name CHECK (BTRIM(name) <> '')
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_lab_stations_name ON lab_stations (lab_id, LOWER(name));
CREATE INDEX IF NOT EXISTS idx_lab_stations_lab ON lab_stations (lab_id, position);

-- The station an asset is at, and what it is there (one asset per station and slot).
ALTER TABLE it_assets ADD COLUMN IF NOT EXISTS station_id BIGINT REFERENCES lab_stations(station_id) ON DELETE SET NULL;
ALTER TABLE it_assets ADD COLUMN IF NOT EXISTS station_slot VARCHAR(20);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_it_asset_station_slot') THEN
        ALTER TABLE it_assets ADD CONSTRAINT ck_it_asset_station_slot CHECK (
            (station_id IS NULL AND station_slot IS NULL)
            OR (station_id IS NOT NULL AND station_slot IN ('system_unit', 'monitor', 'keyboard', 'mouse', 'ups')));
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_it_assets_station_slot ON it_assets (station_id, station_slot) WHERE station_id IS NOT NULL;

-- ---------------------------------------------------------------- Delivery and Acquisition (26_delivery_acquisition.sql)
-- Notice details, uploaded documents, acquisitions and delivered rows of a delivery record.
ALTER TABLE delivery_records ALTER COLUMN supplier DROP NOT NULL;
ALTER TABLE delivery_records ALTER COLUMN category DROP NOT NULL;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS notice_fields JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS notice_text TEXT;
ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS acquisition_status VARCHAR(20);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_delivery_record_acquisition_status') THEN
        ALTER TABLE delivery_records ADD CONSTRAINT ck_delivery_record_acquisition_status
            CHECK (acquisition_status IS NULL OR acquisition_status IN ('AWAITING', 'VERIFIED', 'DISCREPANCY'));
    END IF;
END $$;

ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS item_no VARCHAR(30);
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS details JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS source_cells JSONB;
ALTER TABLE delivery_items ADD COLUMN IF NOT EXISTS needs_review BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS delivery_acquisitions (
    acquisition_id      BIGSERIAL PRIMARY KEY,
    record_id           BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    result              VARCHAR(20) NOT NULL,
    findings            JSONB NOT NULL DEFAULT '[]'::jsonb,
    comparison          JSONB NOT NULL DEFAULT '{}'::jsonb,
    delivery_date       DATE,
    remarks             TEXT,
    discrepancy_reason  TEXT,
    follow_up           TEXT,
    confirmed_by        BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    confirmed_by_name   VARCHAR(200),
    confirmed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_delivery_acquisition_result CHECK (result IN ('COMPLETE', 'DISCREPANCY'))
);
CREATE INDEX IF NOT EXISTS idx_delivery_acquisitions_record ON delivery_acquisitions (record_id, confirmed_at);

CREATE TABLE IF NOT EXISTS delivery_documents (
    document_id     BIGSERIAL PRIMARY KEY,
    record_id       BIGINT NOT NULL REFERENCES delivery_records(record_id) ON DELETE CASCADE,
    acquisition_id  BIGINT REFERENCES delivery_acquisitions(acquisition_id) ON DELETE CASCADE,
    kind            VARCHAR(20) NOT NULL,
    file_name       VARCHAR(255) NOT NULL,
    stored_name     VARCHAR(255) NOT NULL,
    file_size       BIGINT,
    read_method     VARCHAR(60),
    extraction      JSONB NOT NULL DEFAULT '{}'::jsonb,
    uploaded_by     BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    uploaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_delivery_document_stored UNIQUE (stored_name),
    CONSTRAINT ck_delivery_document_kind CHECK (kind IN ('NOTICE', 'EXPECTED_LIST', 'DELIVERED_LIST')),
    CONSTRAINT ck_delivery_document_name CHECK (BTRIM(file_name) <> '')
);
CREATE INDEX IF NOT EXISTS idx_delivery_documents_record ON delivery_documents (record_id, document_id);

CREATE TABLE IF NOT EXISTS delivery_received_rows (
    row_id           BIGSERIAL PRIMARY KEY,
    acquisition_id   BIGINT NOT NULL REFERENCES delivery_acquisitions(acquisition_id) ON DELETE CASCADE,
    position         INTEGER NOT NULL,
    item_no          VARCHAR(30),
    description      VARCHAR(500) NOT NULL,
    quantity         INTEGER,
    unit             VARCHAR(30),
    details          JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_cells     JSONB,
    needs_review     BOOLEAN NOT NULL DEFAULT FALSE,
    matched_item_id  BIGINT REFERENCES delivery_items(item_id) ON DELETE SET NULL,
    match            VARCHAR(20),
    note             TEXT,
    CONSTRAINT ck_delivery_received_quantity CHECK (quantity IS NULL OR quantity >= 0),
    CONSTRAINT ck_delivery_received_description CHECK (BTRIM(description) <> ''),
    CONSTRAINT ck_delivery_received_match CHECK (match IS NULL OR match IN ('MATCH', 'SHORT', 'OVER', 'DIFFERENT', 'EXCESS'))
);
CREATE INDEX IF NOT EXISTS idx_delivery_received_rows_acquisition ON delivery_received_rows (acquisition_id, position);

-- The deliveries an acquisition recorded (its RECEIVED entries in the item history).
ALTER TABLE delivery_transactions ADD COLUMN IF NOT EXISTS acquisition_id BIGINT
    REFERENCES delivery_acquisitions(acquisition_id) ON DELETE SET NULL;

COMMENT ON COLUMN delivery_records.notice_fields IS 'Details read from the Notice of Delivery: [{key, label, value, review}]';
COMMENT ON COLUMN delivery_records.acquisition_status IS 'AWAITING, VERIFIED or DISCREPANCY; NULL for records from before Delivery and Acquisition';
COMMENT ON TABLE delivery_documents IS 'Uploaded Notice of Delivery, Expected Items List and Delivered Items List files, with what was read';
COMMENT ON TABLE delivery_acquisitions IS 'One verified delivery: findings, comparison and the officer''s remarks';
COMMENT ON TABLE delivery_received_rows IS 'The rows of a Delivered Items List, as reviewed, and the expected item each matched';


-- ---------------------------------------------------------------- 27_delivery_item_columns.sql
-- Delivery and Acquisition: no supplier is recorded any more, and each record keeps the columns of its items table.
--
-- * delivery_records.supplier is dropped, with its check. Notices and issue slips are read for their own details
--   (notice_fields); the supplier is not one of them. Older backups that still hold the column are accepted
--   (services/backup_service.REMOVED_COLUMNS).
-- * delivery_records.item_columns: the columns of the items table, in the order of the document, so any layout can be
--   shown as it was read: [{"key": "no" | "description" | "quantity" | "unit" | null, "label": "Stock No."}, ...].
--   key null: another column (Stock No., Remarks, a second Quantity...); its value is in delivery_items.details under
--   its label. '[]': the usual No., Description, Quantity, Unit (records made before this).

ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_supplier;
ALTER TABLE delivery_records DROP COLUMN IF EXISTS supplier;

ALTER TABLE delivery_records ADD COLUMN IF NOT EXISTS item_columns JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE delivery_records DROP CONSTRAINT IF EXISTS ck_delivery_record_item_columns;
ALTER TABLE delivery_records ADD CONSTRAINT ck_delivery_record_item_columns CHECK (jsonb_typeof(item_columns) = 'array');


-- ---------------------------------------------------------------- 28_acquisition_item_columns.sql
-- Delivery and Acquisition: each acquisition keeps the columns of its Delivered Items List, in the order of the
-- document, as delivery_records.item_columns does for the expected items (27_delivery_item_columns.sql):
-- [{"key": "no" | "description" | "quantity" | "unit" | null, "label": "..."}]. key null: another column; its value is
-- in delivery_received_rows.details under its label. '[]': the usual No., Description, Quantity, Unit.

ALTER TABLE delivery_acquisitions ADD COLUMN IF NOT EXISTS item_columns JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE delivery_acquisitions DROP CONSTRAINT IF EXISTS ck_delivery_acquisition_item_columns;
ALTER TABLE delivery_acquisitions ADD CONSTRAINT ck_delivery_acquisition_item_columns CHECK (jsonb_typeof(item_columns) = 'array');



-- ---------------------------------------------------------------- 29_lab_station_columns.sql
-- Laboratories: each laboratory keeps the equipment columns of its stations, in its own order and with its own
-- headings, as an imported file or the Edit Laboratory form gives them:
-- [{"key": "system_unit" | "monitor" | "keyboard" | "mouse" | "ups" | "c_<name>", "label": "..."}].
-- '[]': the usual System Unit, Monitor, Keyboard, Mouse and UPS. An asset at a station is in one of its
-- laboratory's columns (it_assets.station_slot = the column's key), so the slot is no longer one of five fixed names.
-- Nothing saved changes: the five usual keys still fit the new check.

ALTER TABLE laboratories ADD COLUMN IF NOT EXISTS station_columns JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE laboratories DROP CONSTRAINT IF EXISTS ck_laboratory_station_columns;
ALTER TABLE laboratories ADD CONSTRAINT ck_laboratory_station_columns CHECK (jsonb_typeof(station_columns) = 'array');

ALTER TABLE it_assets DROP CONSTRAINT IF EXISTS ck_it_asset_station_slot;
ALTER TABLE it_assets ADD CONSTRAINT ck_it_asset_station_slot CHECK (
    (station_id IS NULL AND station_slot IS NULL)
    OR (station_id IS NOT NULL AND station_slot ~ '^[a-z0-9_]{1,20}$'));



-- ---------------------------------------------------------------- 30_laboratory_building.sql
-- Laboratories: the room and the building are kept apart (laboratories.room was "Room / Building"). A laboratory saved
-- before keeps what it had in room; nothing is moved.

ALTER TABLE laboratories ADD COLUMN IF NOT EXISTS building VARCHAR(255);



-- ---------------------------------------------------------------- 31_lab_station_details.sql
-- Laboratories: the values of an imported stations file that are not IT assets (CLEAN, PERIPHERALS, ISSUES, ...) are
-- kept on each station, by column key ({"c_clean": "/", ...}), so a laboratory shows its file's own columns.

ALTER TABLE lab_stations ADD COLUMN IF NOT EXISTS details JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE lab_stations DROP CONSTRAINT IF EXISTS ck_lab_station_details;
ALTER TABLE lab_stations ADD CONSTRAINT ck_lab_station_details CHECK (jsonb_typeof(details) = 'object');



-- ---------------------------------------------------------------- 33_asset_maintenance.sql
-- IT Asset Maintenance (Laboratory Custodian). A schedule says every how many months its items need maintenance and what
-- to do; an item (IT asset) follows one schedule at most and has its next due date. Every maintenance done is a record
-- of its own: it keeps the schedule's name as it was, so records stay complete when a schedule is changed or deleted.
-- Adds three tables only; no existing record is changed.

CREATE TABLE IF NOT EXISTS maintenance_schedules (
    schedule_id BIGSERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    interval_months SMALLINT NOT NULL,           -- 3: every 3 months; -3: every 3 weeks
    tasks TEXT,                                  -- the work to do, one task a line
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_maintenance_schedule_name CHECK (BTRIM(name) <> ''),
    CONSTRAINT ck_maintenance_schedule_interval CHECK (interval_months BETWEEN -60 AND 60 AND interval_months <> 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_maintenance_schedules_name ON maintenance_schedules (LOWER(name));

-- The items of each schedule: one row an IT asset.
CREATE TABLE IF NOT EXISTS asset_maintenance (
    asset_id BIGINT PRIMARY KEY REFERENCES it_assets(asset_id) ON DELETE CASCADE,
    schedule_id BIGINT NOT NULL REFERENCES maintenance_schedules(schedule_id) ON DELETE CASCADE,
    next_due DATE NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_maintenance_due ON asset_maintenance (next_due);
CREATE INDEX IF NOT EXISTS idx_asset_maintenance_schedule ON asset_maintenance (schedule_id);

CREATE TABLE IF NOT EXISTS maintenance_records (
    record_id BIGSERIAL PRIMARY KEY,
    asset_id BIGINT NOT NULL REFERENCES it_assets(asset_id) ON DELETE CASCADE,
    done_on DATE NOT NULL,
    due_on DATE,                                 -- when it was due; empty: the item had no schedule
    schedule_name VARCHAR(150),
    work_done TEXT NOT NULL,
    condition VARCHAR(100),                      -- the item's condition after the maintenance
    performed_by VARCHAR(255) NOT NULL,
    remarks TEXT,
    recorded_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    recorded_by_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_maintenance_record_work CHECK (BTRIM(work_done) <> ''),
    CONSTRAINT ck_maintenance_record_person CHECK (BTRIM(performed_by) <> '')
);
CREATE INDEX IF NOT EXISTS idx_maintenance_records_asset ON maintenance_records (asset_id, done_on DESC);
CREATE INDEX IF NOT EXISTS idx_maintenance_records_done ON maintenance_records (done_on DESC);

-- ---------------------------------------------------------------- 34_property_records.sql
-- Property and MOOE, and Common-Use Supplies (Supply and Property Officer): the records imported from files. A record
-- keeps the columns of its file, in their order: [["Property No.", "2024-001"], ["Description", "Office chair"], ...].
-- Adds one table only; no existing record is changed.

CREATE TABLE IF NOT EXISTS property_records (
    record_id BIGSERIAL PRIMARY KEY,
    section VARCHAR(20) NOT NULL,
    cells JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    CONSTRAINT ck_property_record_section CHECK (section IN ('PROPERTY_MOOE', 'COMMON_USE')),
    CONSTRAINT ck_property_record_cells CHECK (jsonb_typeof(cells) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_property_records_section ON property_records (section, record_id);

-- ---------------------------------------------------------------- 35_transfer_history.sql
-- Import & Export History: one row for every file imported to or exported from the system. The file itself is kept in
-- uploads/transfer_history under stored_name. filters (exports): the filters the list had, [["Status", "Pending"], ...].
-- Adds one table only; no existing record is changed.

CREATE TABLE IF NOT EXISTS transfer_history (
    transfer_id BIGSERIAL PRIMARY KEY,
    kind VARCHAR(10) NOT NULL,
    role VARCHAR(100) NOT NULL,
    page VARCHAR(100) NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    stored_name VARCHAR(255),
    file_size BIGINT,
    total_rows INTEGER NOT NULL DEFAULT 0,
    added_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    filters JSONB NOT NULL DEFAULT '[]'::jsonb,
    done_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    done_by_name VARCHAR(255) NOT NULL,
    done_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_transfer_history_stored UNIQUE (stored_name),
    CONSTRAINT ck_transfer_history_kind CHECK (kind IN ('IMPORT', 'EXPORT'))
);
CREATE INDEX IF NOT EXISTS idx_transfer_history_role ON transfer_history (LOWER(role), done_at DESC);
CREATE INDEX IF NOT EXISTS idx_transfer_history_at ON transfer_history (done_at DESC);

-- ---------------------------------------------------------------- 37_deleted_records.sql
-- Archive of the Laboratory Custodian: a deleted laboratory, maintenance or maintenance record, kept whole in data so it can
-- be restored as it was. It leaves its own tables when it is deleted, and this row goes when it is restored or permanently deleted.
-- Adds one table only; no existing record is changed.

CREATE TABLE IF NOT EXISTS deleted_records (
    deleted_id BIGSERIAL PRIMARY KEY,
    kind VARCHAR(30) NOT NULL,
    title VARCHAR(255) NOT NULL,
    summary VARCHAR(500) NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    data JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255) NOT NULL,
    CONSTRAINT ck_deleted_record_kind CHECK (kind IN ('LABORATORY', 'MAINTENANCE', 'MAINTENANCE_RECORD')),
    CONSTRAINT ck_deleted_record_data CHECK (jsonb_typeof(data) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_deleted_records_kind ON deleted_records (kind, deleted_at DESC);
ALTER TABLE deleted_records ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 38_supply_distributions.sql
-- Supply Distribution (Supply and Property Officer): what was given out of the common-use supplies, when, and to how many
-- people, one row for each distribution and one for each of its items. A deleted one stays, marked, for the Archive.
-- left_over and lacking: how much of an item was not used, and how much more was needed.
-- stock_taken: what was subtracted from Common-Use Supplies, as [[record_id, quantity], ...], to give it back exactly.
-- Adds two tables only; no existing record is changed.

CREATE TABLE IF NOT EXISTS supply_distributions (
    distribution_id BIGSERIAL PRIMARY KEY,
    distributed_on DATE NOT NULL,
    school_year VARCHAR(9) NOT NULL,
    semester VARCHAR(10) NOT NULL,
    served VARCHAR(10) NOT NULL,
    group_name VARCHAR(150) NOT NULL DEFAULT '',
    people INTEGER NOT NULL,
    remarks TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(255) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    deleted_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    deleted_by_name VARCHAR(255),
    CONSTRAINT ck_supply_distribution_year CHECK (school_year ~ '^[0-9]{4}-[0-9]{4}$'),
    CONSTRAINT ck_supply_distribution_semester CHECK (semester IN ('FIRST', 'SECOND', 'SUMMER')),
    CONSTRAINT ck_supply_distribution_served CHECK (served IN ('EMPLOYEES', 'STUDENTS')),
    CONSTRAINT ck_supply_distribution_people CHECK (people > 0)
);
CREATE INDEX IF NOT EXISTS idx_supply_distributions_date ON supply_distributions (distributed_on DESC, distribution_id DESC);

CREATE TABLE IF NOT EXISTS supply_distribution_items (
    item_id BIGSERIAL PRIMARY KEY,
    distribution_id BIGINT NOT NULL REFERENCES supply_distributions(distribution_id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    unit VARCHAR(50) NOT NULL,
    quantity NUMERIC(14, 2) NOT NULL,
    left_over NUMERIC(14, 2) NOT NULL DEFAULT 0,
    lacking NUMERIC(14, 2) NOT NULL DEFAULT 0,
    stock_taken JSONB NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT ck_supply_distribution_item_name CHECK (BTRIM(name) <> '' AND BTRIM(unit) <> ''),
    CONSTRAINT ck_supply_distribution_item_quantity CHECK (quantity > 0 AND lacking >= 0 AND left_over >= 0 AND left_over <= quantity),
    CONSTRAINT ck_supply_distribution_item_taken CHECK (jsonb_typeof(stock_taken) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_supply_distribution_items ON supply_distribution_items (distribution_id, item_id);
ALTER TABLE supply_distributions ENABLE ROW LEVEL SECURITY;
ALTER TABLE supply_distribution_items ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 39_transfer_files.sql
-- Import & Export History: the files themselves, so that they can be downloaded on every computer and phone and not only on
-- the computer that imported or exported them. The files that a computer still has in uploads/transfer_history are added
-- by the system when Import & Export History is opened there.
-- Adds one table only; no existing record is changed.

CREATE TABLE IF NOT EXISTS transfer_files (
    transfer_id BIGINT PRIMARY KEY REFERENCES transfer_history(transfer_id) ON DELETE CASCADE,
    body BYTEA NOT NULL
);
ALTER TABLE transfer_files ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 40_appearance_images.sql
-- Appearance & Branding: the uploaded system logo and login background themselves, so that every device shows them and not
-- only the computer they were uploaded on. An image uploaded before this is added by the system the next time a page is
-- opened on the computer that has its file.
-- Adds one table only; no existing record is changed.

CREATE TABLE IF NOT EXISTS appearance_images (
    kind VARCHAR(20) PRIMARY KEY,
    path VARCHAR(500) NOT NULL,
    body BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_appearance_image_kind CHECK (kind IN ('logo', 'background'))
);
ALTER TABLE appearance_images ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 43_serviceable_life_items.sql
-- Serviceable Life (Laboratory Management): items other than PCs that have a serviceable life of their own, added by the Laboratory
-- Custodian. The serviceable life of the PCs stays in system_color.
-- Adds one table. Reminders and log entries saved while this was called Shelf Life get the new name; nothing else is changed. Safe to run more than once. Run after 42_remove_sms_and_phone.sql.

CREATE TABLE IF NOT EXISTS serviceable_life_items (
    item_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    serviceable_life_years SMALLINT NOT NULL,
    reminder_years SMALLINT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    CONSTRAINT ck_serviceable_life_item_name CHECK (btrim(name) <> ''),
    CONSTRAINT ck_serviceable_life_item_years CHECK (serviceable_life_years BETWEEN 1 AND 30),
    CONSTRAINT ck_serviceable_life_item_reminder CHECK (reminder_years >= 0 AND reminder_years < serviceable_life_years)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_serviceable_life_items_name ON serviceable_life_items (lower(name));
ALTER TABLE serviceable_life_items ENABLE ROW LEVEL SECURITY;

UPDATE notifications
SET event_trigger = 'SERVICEABLE_LIFE_ENDING',
    deduplication_key = regexp_replace(deduplication_key, '^SHELF:', 'SERVICEABLE:'),
    title = replace(replace(title, 'Shelf life', 'Serviceable life'), 'shelf life', 'serviceable life'),
    message = replace(replace(message, 'Shelf life', 'Serviceable life'), 'shelf life', 'serviceable life')
WHERE event_trigger = 'SHELF_LIFE_ENDING';
UPDATE admin_activity_logs
SET action = 'SERVICEABLE_LIFE_SETTINGS_UPDATED', remarks = replace(remarks, 'Shelf life', 'Serviceable life')
WHERE action = 'SHELF_LIFE_SETTINGS_UPDATED';

-- ---------------------------------------------------------------- 44_condemned_equipment.sql
-- Equipment Disposal (Laboratory Custodian): the equipment that was condemned, with the reason, the date, who condemned it and where it was,
-- so it can be restored to its place.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 43_serviceable_life_items.sql.

CREATE TABLE IF NOT EXISTS condemned_equipment (
    asset_id BIGINT PRIMARY KEY REFERENCES it_assets (asset_id) ON DELETE CASCADE,
    reason VARCHAR(150) NOT NULL,
    previous_location VARCHAR(255),
    place JSONB NOT NULL DEFAULT '{}'::jsonb,
    condemned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    condemned_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    condemned_by_name VARCHAR(255) NOT NULL,
    CONSTRAINT ck_condemned_equipment_reason CHECK (btrim(reason) <> ''),
    CONSTRAINT ck_condemned_equipment_place CHECK (jsonb_typeof(place) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_condemned_equipment_date ON condemned_equipment (condemned_at DESC);
ALTER TABLE condemned_equipment ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 45_equipment_transfers.sql
-- Transfer Report (Laboratory Custodian): each transfer of equipment from a laboratory to another, or to the Storage Room, with who released and
-- received it, and the items as they were on that day.
-- Adds two tables only; no existing record is changed. Safe to run more than once. Run after 44_condemned_equipment.sql.

CREATE TABLE IF NOT EXISTS equipment_transfers (
    transfer_id BIGSERIAL PRIMARY KEY,
    report_number VARCHAR(20) NOT NULL UNIQUE,
    transferred_on DATE NOT NULL,
    from_place VARCHAR(255) NOT NULL,
    to_place VARCHAR(255) NOT NULL,
    reason TEXT NOT NULL,
    released_by VARCHAR(150) NOT NULL,
    received_by VARCHAR(150) NOT NULL,
    approved_by VARCHAR(150),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(255) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equipment_transfers_date ON equipment_transfers (transferred_on DESC, transfer_id DESC);

CREATE TABLE IF NOT EXISTS equipment_transfer_items (
    transfer_item_id BIGSERIAL PRIMARY KEY,
    transfer_id BIGINT NOT NULL REFERENCES equipment_transfers (transfer_id) ON DELETE CASCADE,
    asset_id BIGINT REFERENCES it_assets (asset_id) ON DELETE SET NULL,
    property_number VARCHAR(255) NOT NULL,
    description TEXT,
    acquired VARCHAR(50),
    acquisition_cost NUMERIC(14, 2),
    condition VARCHAR(255),
    accountable_person VARCHAR(255),
    from_pc VARCHAR(50),
    to_pc VARCHAR(50)
);
CREATE INDEX IF NOT EXISTS idx_equipment_transfer_items_transfer ON equipment_transfer_items (transfer_id);
CREATE INDEX IF NOT EXISTS idx_equipment_transfer_items_asset ON equipment_transfer_items (asset_id);

ALTER TABLE equipment_transfers ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment_transfer_items ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 46_laboratory_items.sql
-- Laboratory Management (Laboratory Custodian): the equipment of a laboratory that is at no PC (an air conditioner, a printer, ...), assigned by a person.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 45_equipment_transfers.sql.

CREATE TABLE IF NOT EXISTS laboratory_items (
    asset_id BIGINT PRIMARY KEY REFERENCES it_assets (asset_id) ON DELETE CASCADE,
    lab_id BIGINT NOT NULL REFERENCES laboratories (lab_id) ON DELETE CASCADE,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    assigned_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_laboratory_items_lab ON laboratory_items (lab_id);

ALTER TABLE laboratory_items ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 47_pc_components.sql
-- Laboratory Management > Components (Laboratory Custodian): the components added to, or removed from, the usual list of a PC.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 46_laboratory_items.sql.
CREATE TABLE IF NOT EXISTS pc_components (
    component_id BIGSERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    component_group VARCHAR(30) NOT NULL,
    standard_key VARCHAR(40) UNIQUE,
    removed BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pc_components_name ON pc_components (LOWER(name));

ALTER TABLE pc_components ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 48_equipment_transfer_files.sql
-- Transfer Report (Laboratory Custodian): the proof of a transfer (images and PDF files), kept in the database so that every computer can open it.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 47_pc_components.sql.
CREATE TABLE IF NOT EXISTS equipment_transfer_files (
    file_id BIGSERIAL PRIMARY KEY,
    transfer_id BIGINT NOT NULL REFERENCES equipment_transfers (transfer_id) ON DELETE CASCADE,
    file_name VARCHAR(255) NOT NULL,
    file_size INTEGER NOT NULL,
    body BYTEA NOT NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    uploaded_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    uploaded_by_name VARCHAR(255) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equipment_transfer_files_transfer ON equipment_transfer_files (transfer_id);

ALTER TABLE equipment_transfer_files ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- 50_inventory_reports.sql
-- Inventory Report (Laboratory Custodian): the reports that were saved, each with the items and their values as they were on that day.
-- Adds one table only; no existing record is changed. Safe to run more than once. Run after 49_transfer_report_numbers.sql.
CREATE TABLE IF NOT EXISTS inventory_reports (
    report_id BIGSERIAL PRIMARY KEY,
    report_year INTEGER NOT NULL,
    item_count INTEGER NOT NULL,
    columns_json TEXT NOT NULL,
    rows_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_by BIGINT REFERENCES users (user_id) ON DELETE SET NULL,
    created_by_name VARCHAR(255) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inventory_reports_date ON inventory_reports (created_at DESC, report_id DESC);

ALTER TABLE inventory_reports ENABLE ROW LEVEL SECURITY;
