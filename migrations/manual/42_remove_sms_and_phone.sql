-- Mobile numbers and text messages were removed from the system. Notifications in the system and emails stay.
-- Deletes for good: every saved mobile number, the text message history and the unused codes for mobile numbers.
-- Every computer needs the new code first: the earlier code does not start without these columns.
-- Safe to run more than once. Run after 41_event_id_format.sql.
BEGIN;

DELETE FROM notifications WHERE channel = 'SMS' OR event_trigger = 'EVENT_REMINDER_FAILED';
ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_channel;
ALTER TABLE notifications ADD CONSTRAINT ck_notification_channel CHECK (channel IN ('IN_SYSTEM', 'EMAIL'));
ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notification_recipient;
ALTER TABLE notifications ADD CONSTRAINT ck_notification_recipient
    CHECK (
        (channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL)
        OR
        (channel = 'EMAIL' AND recipient_email IS NOT NULL)
    );

DELETE FROM user_otp_records WHERE otp_purpose IN ('registration_sms', 'phone_change');
ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose;
ALTER TABLE user_otp_records ADD CONSTRAINT ck_user_otp_purpose
    CHECK (otp_purpose IN ('registration', 'password_reset', 'email_change'));

ALTER TABLE user_authentication DROP COLUMN IF EXISTS phone_verified_at;
ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_phone_format;
DROP INDEX IF EXISTS ix_users_phone_number;
ALTER TABLE users DROP COLUMN IF EXISTS phone_number;

COMMIT;
