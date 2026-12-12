-- CCSFP Property Management: mobile number and SMS verification
-- Idempotent and transactional: safe to run more than once. Run in pgAdmin 4 > Query Tool.
-- A database created from the current schema.sql does not need this script.
-- Existing users, verification history and OTP records are not changed.

BEGIN;

-- 1. Mobile number (Philippine mobile, stored as +639XXXXXXXXX). Optional so existing accounts stay valid.
ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_number VARCHAR(20);

ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_phone_format;
ALTER TABLE users
    ADD CONSTRAINT ck_users_phone_format
    CHECK (phone_number IS NULL OR phone_number ~ '^\+639[0-9]{9}$');

CREATE INDEX IF NOT EXISTS ix_users_phone_number ON users (phone_number);

-- 2. Mobile verification is tracked independently of email verification.
ALTER TABLE user_authentication ADD COLUMN IF NOT EXISTS phone_verified_at TIMESTAMPTZ;

-- 3. SMS registration codes use their own OTP purpose so they never replace the email code.
ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose;
ALTER TABLE user_otp_records
    ADD CONSTRAINT ck_user_otp_purpose
    CHECK (otp_purpose IN ('registration', 'registration_sms', 'password_reset'));

-- 4. SMS notifications are recorded in the existing notifications table.
ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_channel;
ALTER TABLE notifications
    ADD CONSTRAINT ck_notification_channel
    CHECK (channel IN ('IN_SYSTEM', 'EMAIL', 'SMS'));

ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_recipient;
ALTER TABLE notifications
    ADD CONSTRAINT ck_notification_recipient
    CHECK (
        (channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL)
        OR (channel = 'EMAIL' AND recipient_email IS NOT NULL)
        OR (channel = 'SMS' AND recipient_user_id IS NOT NULL)
    );

COMMIT;
