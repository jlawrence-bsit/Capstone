
"""Reusable authentication, validation, OTP, and secure upload helpers."""
import hashlib, hmac, logging, mimetypes, os, re, secrets
from datetime import timedelta
from functools import wraps
from pathlib import Path
from email_validator import EmailNotValidError, validate_email
from flask import abort, current_app, redirect, session, url_for
from flask_login import current_user, login_user
from werkzeug.utils import secure_filename
from config import ALLOWED_CERT_EXTENSIONS, MAX_UPLOAD_BYTES, STATUS_APPROVED
from database.connection import db
from database.models import User, UserOTPRecord, utcnow

log = logging.getLogger(__name__)

SIGNATURES = {
    "pdf": (b"%PDF-",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",)
}


def normalize_name(value):
    return " ".join((value or "").strip().split())


def normalize_email(value):
    try:
        result = validate_email(
            (value or "").strip(),
            check_deliverability=False
        )
        return result.normalized.lower(), None
    except EmailNotValidError:
        return None, "Enter a valid email address."


def validate_password(password):
    if len(password or "") < 8:
        return "Password must be at least 8 characters."

    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Password must include both letters and numbers."

    return None


def validate_certificate(upload):
    if not upload or not upload.filename:
        return None, "Please upload your appointment certificate."

    original = upload.filename.strip()
    safe = secure_filename(original)
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""

    if ext not in ALLOWED_CERT_EXTENSIONS:
        return None, "Certificate must be a PDF, JPG or PNG file."

    stream = upload.stream
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(0)

    if not size:
        return None, "The uploaded file is empty."

    if size > MAX_UPLOAD_BYTES:
        return None, "Certificate must not exceed 5 MB."

    head = stream.read(32)
    stream.seek(0)

    if not any(head.startswith(sig) for sig in SIGNATURES[ext]):
        return None, "The file content does not match its file type."

    # MIME is derived from the allowed extension, never trusted from the browser.
    mime = mimetypes.guess_type("file." + ext)[0]

    if ext == "pdf" and mime != "application/pdf":
        return None, "Invalid certificate MIME type."

    if ext in {"jpg", "jpeg"} and mime != "image/jpeg":
        return None, "Invalid certificate MIME type."

    if ext == "png" and mime != "image/png":
        return None, "Invalid certificate MIME type."

    return ext, None


def save_certificate(upload, ext):
    name = f"{secrets.token_hex(24)}.{ext}"
    folder = Path(current_app.config["UPLOAD_FOLDER"])
    folder.mkdir(parents=True, exist_ok=True)
    upload.save(folder / name)
    return name


def delete_certificate_file(name):
    if not name:
        return

    try:
        (
            Path(current_app.config["UPLOAD_FOLDER"])
            / Path(name).name
        ).unlink(missing_ok=True)

    except OSError:
        log.warning("Could not remove a stored certificate file")


def otp_digest(code):
    pepper = (
        current_app.config.get("OTP_PEPPER")
        or current_app.config.get("SECRET_KEY")
    )

    return hmac.new(
        pepper.encode(),
        code.encode(),
        hashlib.sha256
    ).hexdigest()


def generate_otp():
    length = current_app.config["OTP_LENGTH"]
    return f"{secrets.randbelow(10 ** length):0{length}d}"


def clear_otp(user, purpose=None):
    """Invalidate unused codes: only one purpose when given, otherwise all of them."""
    for record in user.active_otps():
        if purpose is None or record.otp_purpose == purpose:
            record.consumed_at = utcnow()


def set_otp(user, purpose, code, expiry_minutes=None):
    """Store a new code for one purpose. Any earlier unused code for that purpose is invalidated."""
    clear_otp(user, purpose)
    now = utcnow()
    minutes = expiry_minutes or current_app.config["OTP_EXPIRY_MINUTES"]
    record = UserOTPRecord(
        otp_hash=otp_digest(code),
        otp_purpose=purpose,
        otp_expires_at=now + timedelta(minutes=minutes),
        otp_attempts=0,
        otp_last_sent_at=now,
        otp_resend_count=0,
    )
    user.otp_records.insert(0, record)
    return record


def verify_otp(user, code, purpose, max_attempts=None):
    """Check a code for one purpose. Returns (ok, message); a correct code is consumed."""
    now = utcnow()
    limit = max_attempts or current_app.config["OTP_MAX_ATTEMPTS"]
    code = (code or "").strip()

    if not re.fullmatch(rf"\d{{{current_app.config['OTP_LENGTH']}}}", code):
        return False, "Enter the six-digit verification code."

    record = user._active_otp(purpose=purpose)

    if record is None or not record.otp_hash or not record.otp_expires_at:
        return False, "This code is invalid. Request a new code."

    if record.otp_expires_at <= now:
        record.consumed_at = now
        return False, "This code has expired. Request a new code."

    if record.otp_attempts >= limit:
        record.consumed_at = now
        return False, "Too many incorrect attempts. Request a new code."

    if not hmac.compare_digest(record.otp_hash, otp_digest(code)):
        record.otp_attempts += 1

        if record.otp_attempts >= limit:
            record.consumed_at = now
            return False, "Too many incorrect attempts. Request a new code."

        return False, f"Incorrect code. {limit - record.otp_attempts} attempts remaining."

    record.consumed_at = now
    return True, None


def normalize_phone(value):
    """Return (+639XXXXXXXXX, None) for a valid Philippine mobile number, else (None, message).

    Accepts 09171234567, 9171234567, 639171234567 and +639171234567, with spaces, dashes or brackets."""
    raw = (value or "").strip()

    if not raw:
        return None, "Enter your mobile number."

    cleaned = re.sub(r"[\s\-().]", "", raw)

    if not re.fullmatch(r"\+?\d+", cleaned):
        return None, "Use digits only, for example +63 917 123 4567."

    if cleaned.startswith("+63"):
        national = cleaned[3:]
    elif cleaned.startswith("63"):
        national = cleaned[2:]
    elif cleaned.startswith("0"):
        national = cleaned[1:]
    else:
        national = cleaned

    if not re.fullmatch(r"9\d{9}", national):
        return None, "Enter a valid Philippine mobile number, for example +63 917 123 4567."

    return f"+63{national}", None


def mask_email(email):
    """juan.delacruz@school.edu.ph -> ju••••••••@school.edu.ph"""
    local, _, domain = (email or "").partition("@")

    if not domain:
        return "your email address"

    return f"{local[:2]}{'•' * max(len(local) - 2, 3)}@{domain}"


def start_session(user, method="password"):
    session.clear()
    login_user(user, remember=False)
    session.permanent = True
    session["signed_in_at"] = utcnow().timestamp()

    from services.audit import record_event

    record_event(
        "LOGIN_SUCCESS",
        category="SECURITY",
        actor_id=user.id,
        target_id=user.id,
        remarks=f"{'Google' if method == 'google' else 'Password'} sign-in",
    )


def home_for(user):
    if user.is_super_admin:
        return url_for("superadmin.dashboard")

    if user.is_admin:
        return url_for("admin.dashboard")
    if (user.position or "").strip() == "Procurement Officer":
        return url_for("procurement.program_activity_schedule")

    return url_for("auth.user_dashboard")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):

        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))

        if not (current_user.is_approved and current_user.is_admin):
            abort(403)

        # No forced password-change redirect.
        return view(*args, **kwargs)

    return wrapped


def super_admin_required(view):
    """Super Administrator only. Regular Administrators and operational users receive 403."""
    @wraps(view)
    def wrapped(*args, **kwargs):

        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))

        if not (current_user.is_approved and current_user.is_super_admin):
            abort(403)

        return view(*args, **kwargs)

    return wrapped


def staff_required(view):
    """Administrator or Super Administrator. Views using this scope their data by the viewer's role."""
    @wraps(view)
    def wrapped(*args, **kwargs):

        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))

        if not (current_user.is_approved and (current_user.is_admin or current_user.is_super_admin)):
            abort(403)

        return view(*args, **kwargs)

    return wrapped


def approved_user_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):

        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))

        if not current_user.is_approved:
            abort(403)

        return view(*args, **kwargs)

    return wrapped

def procurement_officer_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))

        if not current_user.is_approved:
            abort(403)

        if (current_user.position or "").strip() != "Procurement Officer":
            abort(403)

        return view(*args, **kwargs)

    return wrapped



USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,49}$")


def ensure_super_admin(app):
    """Create the Super Administrator from the environment on first start-up.

    Idempotent: nothing is created when a Super Administrator already exists, and an existing
    account's password or data is never modified. Credentials are never logged."""
    cfg = app.config
    username = cfg.get("SUPER_ADMIN_USERNAME") or ""
    email = (cfg.get("SUPER_ADMIN_EMAIL") or "").strip().lower()
    password = cfg.get("SUPER_ADMIN_PASSWORD") or ""

    if not (username and email and password):
        log.info("Super Administrator not configured (SUPER_ADMIN_USERNAME, SUPER_ADMIN_EMAIL, SUPER_ADMIN_PASSWORD).")
        return

    if User.query.filter_by(account_role="SUPER_ADMINISTRATOR").first():
        return

    problem = None
    normalized, email_error = normalize_email(email)

    if not USERNAME_PATTERN.match(username):
        problem = "SUPER_ADMIN_USERNAME must be 3-50 characters (letters, numbers, . _ -)."
    elif email_error:
        problem = "SUPER_ADMIN_EMAIL is not a valid email address."
    elif len(password) < 8 or "replace_with" in password.lower():
        # The configured bootstrap password is accepted as given so the owner can sign in with it.
        problem = "SUPER_ADMIN_PASSWORD must be at least 8 characters (and not the placeholder)."

    if problem:
        log.error("Super Administrator not created: %s", problem)
        return

    clash = User.query.filter(
        db.or_(db.func.lower(User.email) == normalized, db.func.lower(User.username) == username.lower())
    ).first()

    if clash:
        log.error("Super Administrator not created: that email or username already belongs to another account.")
        return

    account = User(
        first_name="Super",
        last_name="Administrator",
        email=normalized,
        username=username,
        position="Super Administrator",
        account_role="SUPER_ADMINISTRATOR",
        account_status=STATUS_APPROVED,
    )
    account.set_password(password)
    account.email_verified_at = utcnow()
    db.session.add(account)
    db.session.flush()
    db.session.commit()
    log.info("Super Administrator account created.")
