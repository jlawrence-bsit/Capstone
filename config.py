
"""Central configuration for the CCSFP authentication module."""

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

POSITIONS = (
    "Laboratory Custodian",
    "Supply and Property Officer",
    "Procurement Officer"
)

STATUS_PENDING = "Pending"
STATUS_APPROVED = "Approved"
STATUS_REJECTED = "Rejected"
DEFAULT_SYSTEM_NAME = "CCSFP Property Management"

ROLE_OPERATIONAL = "OPERATIONAL"
ROLE_ADMINISTRATOR = "ADMINISTRATOR"
ROLE_SUPER_ADMIN = "SUPER_ADMINISTRATOR"
ADMINISTRATOR_POSITION = "Administrator"
STATUS_INACTIVE = "Inactive"
STATUS_SUSPENDED = "Suspended"

# Every value accepted by the user_account_status check constraint.
ACCOUNT_STATUSES = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_REJECTED,
    STATUS_INACTIVE,
    STATUS_SUSPENDED,
)

# Positions seeded into registration_positions. Access rules key off these exact names.
DEFAULT_POSITION_COLORS = {
    "Laboratory Custodian": "#0F766E",
    "Supply and Property Officer": "#B45309",
    "Procurement Officer": "#199AD6",
}

ALLOWED_CERT_EXTENSIONS = {"pdf"}  # uploads are PDF only
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _database_url():
    url = (os.getenv("DATABASE_URL") or "").strip()

    return (
        url.replace("postgres://", "postgresql://", 1)
        if url.startswith("postgres://")
        else url
    )


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Cloud databases (e.g. Supabase) close idle connections: test each one before use and renew them regularly.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    APP_BASE_URL = (
        os.getenv("APP_BASE_URL") or "http://127.0.0.1:5000"
    ).rstrip("/")

    RESEND_API_KEY = (
        os.getenv("RESEND_API_KEY") or ""
    ).strip()

    MAIL_FROM = (
        os.getenv("MAIL_FROM") or ""
    ).strip()

    MAIL_FROM_NAME = os.getenv(
        "MAIL_FROM_NAME",
        "CCSFP Property Management"
    )

    OTP_PEPPER = (
        os.getenv("OTP_PEPPER")
        or os.getenv("SECRET_KEY")
        or ""
    )

    OTP_LENGTH = int(os.getenv("OTP_LENGTH", "6"))
    OTP_EXPIRY_MINUTES = int(os.getenv("OTP_EXPIRY_MINUTES", "5"))
    OTP_RESEND_COOLDOWN_SECONDS = int(
        os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60")
    )
    OTP_MAX_ATTEMPTS = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
    OTP_MAX_RESENDS = int(os.getenv("OTP_MAX_RESENDS", "3"))

    # Deployment environment. The mock SMS provider and its test-message viewer
    # exist only when APP_ENV=development; every other value behaves as production.
    APP_ENV = os.getenv("APP_ENV", "production").strip().lower()

    # SMS gateway (see services/shared/sms_service.py). Disabled until a provider is connected.
    SMS_ENABLED = os.getenv("SMS_ENABLED", "False").strip().lower() in ("1", "true", "yes", "on")
    SMS_PROVIDER = os.getenv("SMS_PROVIDER", "").strip().lower()
    SMS_API_BASE_URL = os.getenv("SMS_API_BASE_URL", "").strip()
    SMS_API_KEY = os.getenv("SMS_API_KEY", "").strip()
    SMS_API_SECRET = os.getenv("SMS_API_SECRET", "").strip()
    SMS_DEVICE_ID = os.getenv("SMS_DEVICE_ID", "").strip()
    SMS_SENDER_ID = os.getenv("SMS_SENDER_ID", "").strip()
    SMS_OTP_EXPIRY_MINUTES = int(os.getenv("SMS_OTP_EXPIRY_MINUTES", "5"))
    SMS_OTP_RESEND_COOLDOWN = int(os.getenv("SMS_OTP_RESEND_COOLDOWN", "60"))
    SMS_OTP_MAX_ATTEMPTS = int(os.getenv("SMS_OTP_MAX_ATTEMPTS", "5"))

    # Event proposal reminders (services/procurement_officer/event_reminders.py). The web process sends due SMS reminders and
    # creates the on-screen ones on its own every REMINDER_SCHEDULER_INTERVAL_SECONDS, so no cron job is needed.
    REMINDER_SCHEDULER_ENABLED = os.getenv("REMINDER_SCHEDULER_ENABLED", "True").strip().lower() in ("1", "true", "yes", "on")
    REMINDER_SCHEDULER_INTERVAL_SECONDS = int(os.getenv("REMINDER_SCHEDULER_INTERVAL_SECONDS", "300"))

    # Bootstrap credentials for the Super Administrator (developer account). Values come from the
    # environment only and are never stored in plain text or logged.
    SUPER_ADMIN_USERNAME = (os.getenv("SUPER_ADMIN_USERNAME") or "").strip()
    SUPER_ADMIN_EMAIL = (os.getenv("SUPER_ADMIN_EMAIL") or "").strip().lower()
    SUPER_ADMIN_PASSWORD = os.getenv("SUPER_ADMIN_PASSWORD") or ""
    OTP_RATE_LIMIT_WINDOW_MINUTES = int(
        os.getenv("OTP_RATE_LIMIT_WINDOW_MINUTES", "15")
    )

    UPLOAD_FOLDER = str(
        BASE_DIR / "uploads" / "certificates"
    )

    MAX_CONTENT_LENGTH = MAX_UPLOAD_BYTES + 512 * 1024

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = APP_BASE_URL.startswith("https://")

    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    WTF_CSRF_TIME_LIMIT = 3600

    POSITIONS = POSITIONS
    STATUS_PENDING = STATUS_PENDING
    STATUS_APPROVED = STATUS_APPROVED
    STATUS_REJECTED = STATUS_REJECTED
    STATUS_INACTIVE = STATUS_INACTIVE
    STATUS_SUSPENDED = STATUS_SUSPENDED
    ACCOUNT_STATUSES = ACCOUNT_STATUSES

    # Maintenance mode, blocked addresses, backup schedule and the error list (services/shared/system_controls.py).
    SYSTEM_STATE_FOLDER = os.getenv("SYSTEM_STATE_FOLDER") or str(BASE_DIR / "instance")
    BACKUP_FOLDER = os.getenv("BACKUP_FOLDER") or str(BASE_DIR / "backups")  # blank in .env = the default
    BACKUP_RETENTION_WARNING_DAYS = 7

    ALLOWED_CERT_EXTENSIONS = ALLOWED_CERT_EXTENSIONS
    MAX_UPLOAD_BYTES = MAX_UPLOAD_BYTES

    TERMS_VERSION = os.getenv(
        "TERMS_VERSION",
        "development-placeholder-v1"
    )
