-- Profile changes with OTP. Safe to run more than once.
ALTER TABLE user_otp_records ADD COLUMN IF NOT EXISTS otp_target VARCHAR(255);
ALTER TABLE user_otp_records DROP CONSTRAINT IF EXISTS ck_user_otp_purpose;
ALTER TABLE user_otp_records ADD CONSTRAINT ck_user_otp_purpose CHECK (otp_purpose IN ('registration', 'registration_sms', 'password_reset', 'email_change', 'phone_change'));
