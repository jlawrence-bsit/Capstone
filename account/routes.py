"""My Profile for every role, the Super Administrator included: name, email and mobile number (each confirmed with a code sent to the
new address or number), password and sign-in activity. Every change is written to the shared activity log and announced
by notification, email and SMS."""
from datetime import timedelta
from zoneinfo import ZoneInfo
from functools import wraps

from flask import abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from auth.authentication import (
    clear_otp, end_other_sessions, generate_otp, home_for, keep_this_session, mask_email, normalize_email, normalize_phone, set_otp, validate_password, verify_otp,
)
from database.connection import db
from database.models import AdminActivityLog, Notification, TermsAndConditionsVersion, User, utcnow
from extensions import limiter
from services import audit, email_service, notification_popups, notification_view, shelf_life_reminders, sms_service, terms_notice

from . import account_bp

MANILA = ZoneInfo("Asia/Manila")

NAME_LIMITS = {"first_name": 100, "middle_name": 100, "last_name": 100, "suffix": 20}
PURPOSE = {"email": "email_change", "phone": "phone_change"}
LABEL = {"email": "email address", "phone": "mobile number"}
BASES = {
    "Procurement Officer": "procurement_officer/base.html",
    "Laboratory Custodian": "lab_custodian/base.html",
    "Supply and Property Officer": "property_officer/base.html",
}


def _window():
    return f"5 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"


def _verify_window():
    return f"10 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"


def member_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not current_user.is_approved:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def _base_template():
    if current_user.is_super_admin:
        return "super_admin/base.html"
    if current_user.is_admin:
        return "admin/base.html"
    return BASES.get((current_user.position or "").strip(), "general_user/base.html")


def _here(anchor=""):
    return redirect(url_for("account.profile") + (f"#{anchor}" if anchor else ""))


def _fail(message, anchor, remarks=None, category="SECURITY"):
    """Record a refused profile change and tell the user why."""
    if remarks:
        audit.log_event("PROFILE_CHANGE_FAILED", category=category, remarks=remarks)
        db.session.commit()
    flash(message, "error")
    return _here(anchor)


def _display_phone(value):
    digits = (value or "")
    if digits.startswith("+639") and len(digits) == 13:
        return f"+63 {digits[3:6]} {digits[6:9]} {digits[9:]}"
    return digits or "Not set"


def _pending(channel):
    """The unexpired code waiting to confirm a new email or number, or None."""
    record = current_user._active_otp(purpose=PURPOSE[channel])
    if record is None or not record.otp_target or record.otp_expires_at <= utcnow():
        return None
    return record


def _resend_blocked(channel):
    config, now = current_app.config, utcnow()
    purpose = PURPOSE[channel]
    cooldown = config["SMS_OTP_RESEND_COOLDOWN"] if channel == "phone" else config["OTP_RESEND_COOLDOWN_SECONDS"]
    window = timedelta(minutes=config["OTP_RATE_LIMIT_WINDOW_MINUTES"])
    sends = sorted(r.otp_last_sent_at for r in current_user.otp_records if r.otp_purpose == purpose and r.otp_last_sent_at)

    if sends:
        elapsed = (now - sends[-1]).total_seconds()
        if elapsed < cooldown:
            return f"Please wait {int(cooldown - elapsed)} seconds before requesting another code."

    if len([t for t in sends if now - t < window]) > config["OTP_MAX_RESENDS"]:
        return "You have reached the resend limit. Please try again later."

    return None


def _timers(channel):
    record = _pending(channel)
    if record is None:
        return None
    config, now = current_app.config, utcnow()
    cooldown = config["SMS_OTP_RESEND_COOLDOWN"] if channel == "phone" else config["OTP_RESEND_COOLDOWN_SECONDS"]
    return {
        "target": record.otp_target,
        "shown": _display_phone(record.otp_target) if channel == "phone" else record.otp_target,
        "expires": max(0, int((record.otp_expires_at - now).total_seconds())),
        "cooldown": max(0, int(cooldown - (now - record.otp_last_sent_at).total_seconds())) if record.otp_last_sent_at else 0,
    }


def _name_form():
    return {key: getattr(current_user, key) or "" for key in NAME_LIMITS}


def _render(errors=None, form=None):
    history = audit.sign_in_history(current_user.id)
    return render_template(
        "account/profile.html",
        profile_base=_base_template(),
        nav="profile",
        errors=errors or {},
        form=form or _name_form(),
        pending={"email": _timers("email"), "phone": _timers("phone")},
        phone_display=_display_phone(current_user.phone_number),
        sign_ins=history.limit(10).all(),
        last_sign_in=history.filter(AdminActivityLog.action == "LOGIN_SUCCESS").first(),
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        action_label=audit.action_label,
        sms_ready=sms_service.is_available(),
        code_length=current_app.config["OTP_LENGTH"],
        must_choose_password=must_choose_password(current_user),
    )


def must_choose_password(user):
    """True while the account still has the temporary password given by the Super Administrator (superadmin/users.py)."""
    return bool(user.is_authenticated and not user.is_super_admin and user.password_hash and user.password_changed_at is None)


@account_bp.before_app_request
def _temporary_password_gate():
    """Nothing else opens until a temporary password is replaced."""
    allowed = ("static", "system_theme_api", "account.profile", "account.change_password")
    endpoint = request.endpoint or ""
    if endpoint in allowed or (endpoint.startswith("auth.") and endpoint != "auth.user_dashboard"):
        return None
    if must_choose_password(current_user):
        return _here("password")
    return None


@account_bp.route("/profile")
@member_required
def profile():
    return _render()


# ------------------------------------------------------------------ notices
def _try(callable_, *args, **kwargs):
    """Notices are best effort: a failed email or text never undoes a change that already happened."""
    try:
        return callable_(*args, **kwargs)
    except Exception:  # noqa: BLE001
        current_app.logger.exception("Account notice could not be sent.")
        return None


def _text(to, message):
    if to and sms_service.is_available():
        _try(sms_service.send_sms, to, message, purpose="account-notice")


# Profile changes are recorded in Activity Logs only; they do not add an entry to the user's Notifications.
# The security notices below (email and text to the account's contacts) still go out.
def _announce_contact_change(user, channel, old, new):
    if channel == "email":
        _try(email_service.send_account_notice, user, new,
             "Your CCSFP email address was changed",
             f"This address is now the sign-in and contact email for your CCSFP account (previously {mask_email(old)}).")
        _try(email_service.send_account_notice, user, old,
             "Your CCSFP email address was changed",
             f"The email address on your CCSFP account was changed to {mask_email(new)}.")
        _text(user.phone_number, f"CCSFP: The email address on your account was changed to {mask_email(new)}.")
    else:
        _text(new, "CCSFP: This number is now the verified mobile number for your account.")
        if old and old != new:
            _text(old, f"CCSFP: The mobile number on your account was changed to {sms_service.mask_phone(new)}.")
        _try(email_service.send_account_notice, user, user.email,
             "Your CCSFP mobile number was changed",
             f"The mobile number on your CCSFP account was changed to {sms_service.mask_phone(new)}.")


# ------------------------------------------------------------------ name
@account_bp.route("/profile/name", methods=["POST"])
@member_required
def update_name():
    form = {key: " ".join(request.form.get(key, "").split()) for key in NAME_LIMITS}
    errors = {}

    if not form["first_name"]:
        errors["first_name"] = "First name is required."
    if not form["last_name"]:
        errors["last_name"] = "Last name is required."
    for key, limit in NAME_LIMITS.items():
        if len(form[key]) > limit:
            errors[key] = f"Use at most {limit} characters."

    if errors:
        return _render(errors=errors, form=form)

    changed = [key.replace("_", " ") for key in NAME_LIMITS if (getattr(current_user, key) or "") != form[key]]
    if not changed:
        flash("No changes to save.", "info")
        return _here("personal")

    for key in NAME_LIMITS:
        setattr(current_user, key, form[key] or None)
    audit.log_event("PROFILE_UPDATED", category="USER", remarks="Name updated: " + ", ".join(changed))
    db.session.commit()
    flash("Your name has been updated.", "success")
    return _here("personal")


# ------------------------------------------------------------------ email / mobile
def _send_code(channel, target, code):
    if channel == "email":
        result = email_service.send_contact_change_otp(current_user, target, code)
        return result.ok
    result = sms_service.send_otp(target, code, current_app.config["SMS_OTP_EXPIRY_MINUTES"])
    return result.accepted


def _issue(channel, target):
    purpose = PURPOSE[channel]
    code = generate_otp()
    minutes = current_app.config["SMS_OTP_EXPIRY_MINUTES"] if channel == "phone" else None
    record = set_otp(current_user, purpose, code, minutes)
    record.otp_target = target
    db.session.commit()
    return _send_code(channel, target, code)


@account_bp.route("/profile/<channel>/request", methods=["POST"])
@limiter.limit(_window)
@member_required
def request_change(channel):
    if channel not in PURPOSE:
        abort(404)

    anchor = channel
    if not current_user.check_password(request.form.get("current_password", "")):
        return _fail("Your current password is incorrect.", anchor,
                     f"{LABEL[channel].capitalize()} change refused: wrong password")

    raw = request.form.get("new_value", "")
    if channel == "email":
        target, error = normalize_email(raw)
        if not error and len(target) > 255:
            error = "Email address must not exceed 255 characters."
        current = (current_user.email or "").lower()
        other = User.query.filter(func.lower(User.email) == target).first() if target else None
        taken = bool(other and other.id != current_user.id)
    else:
        target, error = normalize_phone(raw)
        current = current_user.phone_number
        taken = False
        if target:
            taken = any(u.id != current_user.id and not u.is_rejected for u in User.query.filter_by(phone_number=target))
        if not error and not sms_service.is_available():
            error = "SMS is not available right now, so a code cannot be sent. Please try again later."

    if error:
        return _fail(error, anchor)
    if target == current:
        flash(f"That is already your {LABEL[channel]}.", "info")
        return _here(anchor)
    if taken:
        return _fail(f"That {LABEL[channel]} is already used by another account.", anchor)

    blocked = _resend_blocked(channel)
    if blocked:
        return _fail(blocked, anchor)

    sent = _issue(channel, target)
    audit.log_event(f"PROFILE_{channel.upper()}_CODE_SENT", category="SECURITY",
                    remarks=f"Code requested to confirm a new {LABEL[channel]}")
    db.session.commit()
    flash(
        f"A verification code was sent to your new {LABEL[channel]}." if sent
        else "The code could not be sent. Use Resend code.",
        "success" if sent else "warning",
    )
    return _here(anchor)


@account_bp.route("/profile/<channel>/resend", methods=["POST"])
@limiter.limit(_window)
@member_required
def resend_change(channel):
    if channel not in PURPOSE:
        abort(404)

    record = _pending(channel)
    if record is None:
        return _fail("There is no change waiting for a code. Start again.", channel)

    blocked = _resend_blocked(channel)
    if blocked:
        return _fail(blocked, channel)

    sent = _issue(channel, record.otp_target)
    flash("A new code was sent." if sent else "The code could not be sent. Please try again.",
          "success" if sent else "warning")
    return _here(channel)


@account_bp.route("/profile/<channel>/cancel", methods=["POST"])
@member_required
def cancel_change(channel):
    if channel not in PURPOSE:
        abort(404)
    clear_otp(current_user, PURPOSE[channel])
    db.session.commit()
    flash("The change was cancelled.", "info")
    return _here(channel)


@account_bp.route("/profile/<channel>/verify", methods=["POST"])
@limiter.limit(_verify_window)
@member_required
def verify_change(channel):
    if channel not in PURPOSE:
        abort(404)

    record = _pending(channel)
    if record is None:
        return _fail("This code has expired. Request a new one.", channel)

    target = record.otp_target
    maximum = current_app.config["SMS_OTP_MAX_ATTEMPTS"] if channel == "phone" else None
    ok, message = verify_otp(current_user, request.form.get("code", ""), PURPOSE[channel], maximum)

    if not ok:
        audit.log_event("PROFILE_CHANGE_FAILED", category="SECURITY",
                        remarks=f"Incorrect or expired code for a new {LABEL[channel]}")
        db.session.commit()
        flash(message, "error")
        return _here(channel)

    if channel == "email":
        old = current_user.email
        taken = User.query.filter(func.lower(User.email) == target, User.id != current_user.id).first()
    else:
        old = current_user.phone_number
        taken = any(u.id != current_user.id and not u.is_rejected for u in User.query.filter_by(phone_number=target))

    if taken:
        db.session.commit()
        return _fail(f"That {LABEL[channel]} is now used by another account.", channel)

    try:
        if channel == "email":
            current_user.email = target
            current_user.email_verified_at = utcnow()
        else:
            current_user.phone_number = target
            current_user.phone_verified_at = utcnow()
        audit.log_event(f"PROFILE_{channel.upper()}_CHANGED", category="SECURITY",
                        remarks=f"{LABEL[channel].capitalize()} changed from {old or 'none'} to {target} (verified by code)")
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _fail(f"That {LABEL[channel]} is already used by another account.", channel)

    _announce_contact_change(current_user, channel, old, target)
    flash(f"Your {LABEL[channel]} was changed and verified.", "success")
    return _here(channel)


# ------------------------------------------------------------------ password
@account_bp.route("/profile/password", methods=["POST"])
@limiter.limit(_window)
@member_required
def change_password():
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")

    if not current_user.check_password(current_pw):
        return _fail("Your current password is incorrect.", "password", "Password change refused: wrong current password")
    if new_pw == current_pw:
        return _fail("The new password must differ from the current password.", "password")
    if new_pw != confirm:
        return _fail("The new passwords do not match.", "password")
    error = validate_password(new_pw)
    if error:
        return _fail(error, "password")

    first_time = must_choose_password(current_user)
    current_user.set_password(new_pw)
    keep_this_session(current_user)
    audit.log_event("PASSWORD_CHANGED", category="SECURITY",
                    remarks="Changed own password" + (", required at first sign-in" if first_time else ""))
    db.session.commit()
    _try(email_service.send_password_changed_email, current_user)
    _text(current_user.phone_number, "CCSFP: Your account password was changed.")
    if first_time:
        flash("Your new password is saved. Welcome!", "success")
        return redirect(home_for(current_user))
    flash("Your password has been changed. Other devices were signed out.", "success")
    return _here("password")


# ------------------------------------------------------------------ other devices
@account_bp.route("/profile/sign-out-others", methods=["POST"])
@member_required
def sign_out_others():
    end_other_sessions(current_user)
    audit.log_event("SESSIONS_ENDED", category="SECURITY")
    db.session.commit()
    flash("Your account was signed out on every other device.", "success")
    return _here("activity")


def _notified_member():
    """Only the roles that have notifications."""
    position = (current_user.position or "").strip()
    if not (current_user.is_admin or current_user.is_super_admin
            or position in ("Procurement Officer", "Supply and Property Officer", "Laboratory Custodian")):
        abort(404)


def _no_store(data):
    response = jsonify(data)
    response.headers["Cache-Control"] = "no-store"
    return response


@account_bp.route("/notifications/new")
@member_required
def new_notifications():
    """New notifications for the pop-ups on every page (static/js/notification_popup.js)."""
    _notified_member()
    after = request.args.get("after", type=int)
    if after is None:  # the first check after signing in: IT assets near the end of their shelf life first
        shelf_life_reminders.check_at_sign_in(current_user)
    data = notification_popups.popups(current_user, after)
    if shelf_life_reminders.is_custodian(current_user):  # the number beside Laboratory Management
        data["shelf_life"] = shelf_life_reminders.attention(fresh=True)
    from services import shelf_life_popup_sample  # TEMPORARY: samples of the shelf life reminder (this and the 3 lines below)
    data["unread"] += shelf_life_popup_sample.unread(current_user)  # TEMPORARY
    if after is None:  # TEMPORARY
        data["items"] += shelf_life_popup_sample.popups(current_user)  # TEMPORARY
    return _no_store(data)


@account_bp.route("/notifications/<int:notification_id>/seen", methods=["POST"])
@member_required
def notification_seen(notification_id):
    """Dismiss or View in a pop-up: the notification is read."""
    _notified_member()
    g.audit_logged = True  # housekeeping, not an activity worth a log entry
    from services import shelf_life_popup_sample  # TEMPORARY (this and the 4 lines below)
    sample = shelf_life_popup_sample.find(current_user, notification_id)  # TEMPORARY
    if sample is not None:  # TEMPORARY
        notification_view.mark_read(sample, utcnow())  # TEMPORARY
        return _no_store({"ok": True})  # TEMPORARY
    item = Notification.query.filter_by(
        notification_id=notification_id, recipient_user_id=current_user.id, channel="IN_SYSTEM").first()
    if item is not None and notification_view.mark_read(item, utcnow()):
        db.session.commit()
    return _no_store({"ok": True})


# ------------------------------------------------------------------ Terms and Conditions update notice
@account_bp.route("/terms/update")
@member_required
def terms_update():
    """The Terms and Conditions version this user still has to review (static/js/terms_notice.js), or none."""
    version = terms_notice.pending(current_user)
    if version is None:
        return _no_store({"version": None})
    published = version.published_at.astimezone(MANILA) if version.published_at else None
    return _no_store({"version": {
        "id": version.id,
        "number": version.version_number,
        "title": version.title or "Terms and Conditions",
        "published": f"{published:%B} {published.day}, {published.year}" if published else "",
        "content": version.content or "",
    }})


@account_bp.route("/terms/<int:version_id>/acknowledge", methods=["POST"])
@member_required
def acknowledge_terms(version_id):
    version = db.session.get(TermsAndConditionsVersion, version_id) or abort(404)
    if terms_notice.acknowledge(current_user, version):
        audit.log_event("TERMS_ACKNOWLEDGED", category="USER",
                        remarks=f"Acknowledged Terms and Conditions version {version.version_number}.")
        db.session.commit()
    return _no_store({"ok": True})
