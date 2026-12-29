"""Super Administrator: adding accounts, password resets, signing out devices and status changes for
several accounts. The user list is in users/super_admin/routes.py; reviewing registrations is shared with users/admin/routes.py.

Passwords: a temporary password is shown once, to the Super Administrator only. It is never stored, logged or
emailed, and account/routes.py makes its owner choose a new one at the first sign-in."""
import secrets

from flask import abort, current_app, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from users.admin import routes as _admin
from auth.authentication import (
    clear_otp, end_sessions, normalize_email, normalize_name, normalize_phone, super_admin_required,
)
from config import STATUS_APPROVED
from database.connection import db
from database.models import User, utcnow
from services.shared import audit, email_service
from services.shared.positions import active_position_names

from . import superadmin_bp
from .routes import ADMIN_POSITION

NAME_LIMITS = {"first_name": 100, "middle_name": 100, "last_name": 100, "suffix": 20}
NAME_LABELS = {"first_name": "first name", "middle_name": "middle name", "last_name": "last name", "suffix": "suffix"}
# Letters and digits that cannot be mistaken for each other when the password is read out or typed.
LETTERS = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"
DIGITS = "23456789"
MAX_BULK = 100


def _temporary_password():
    """Three groups of four, for example "kT7m-Qx3p-Rw9t": always has a letter and a number."""
    while True:
        text = "".join(secrets.choice(LETTERS + DIGITS) for _ in range(12))
        if any(c in DIGITS for c in text) and any(c in LETTERS for c in text):
            return "-".join(text[i:i + 4] for i in range(0, 12, 4))


def _give_temporary_password(user):
    password = _temporary_password()
    user.set_password(password)
    # No change date means "never chosen by its owner": a new password is asked for at the next sign-in.
    user.authentication_record.password_changed_at = None
    return password


def _registered(user_id):
    """An account that has been approved before (pending and rejected registrations are reviewed, not managed)."""
    user = _admin._get_user(user_id, manage=True)
    if user.account_status not in _admin.REGISTERED_STATUSES:
        abort(404)
    return user


def _role_of(position):
    return "ADMINISTRATOR" if position == ADMIN_POSITION else "OPERATIONAL"


def _positions():
    return [ADMIN_POSITION] + [name for name in active_position_names() if name != ADMIN_POSITION]


def _read_form():
    """(form, errors) of a new account."""
    form = {key: normalize_name(request.form.get(key, "")) for key in NAME_LIMITS}
    form["position"] = request.form.get("position", "").strip()
    errors = {}

    for key in ("first_name", "last_name"):
        if not form[key]:
            errors[key] = f"{NAME_LABELS[key].capitalize()} is required."
    for key, limit in NAME_LIMITS.items():
        if len(form[key]) > limit:
            errors[key] = f"Use at most {limit} characters."
    if form["position"] not in _positions():
        errors["position"] = "Select a position."

    form["email"] = request.form.get("email", "").strip()
    form["phone"] = request.form.get("phone", "").strip()
    email, problem = normalize_email(form["email"])
    if not problem and len(email) > 255:
        problem = "Use at most 255 characters."
    if not problem and User.query.filter(func.lower(User.email) == email).first():
        problem = "Another account already uses this email address."
    if problem:
        errors["email"] = problem
    else:
        form["email"] = email

    if form["phone"].replace(" ", "") in ("", "+63"):
        form["phone"] = ""
    else:
        phone, problem = normalize_phone(form["phone"])
        if not problem and any(not u.is_rejected for u in User.query.filter_by(phone_number=phone)):
            problem = "Another account already uses this mobile number."
        if problem:
            errors["phone"] = problem
        else:
            form["phone"] = phone

    return form, errors


def _render_form(form, errors=None):
    return render_template(
        "super_admin/user_form.html", nav="users", form=form, errors=errors or {},
        positions=_positions(), limits=NAME_LIMITS,
    )


def _notify(user, subject, message):
    """Best effort: an email that cannot be sent never undoes the change."""
    try:
        return email_service.send_account_notice(user, user.email, subject, message).ok
    except Exception:  # noqa: BLE001
        current_app.logger.exception("Account notice could not be sent.")
        return False


def _refuse(message, target, level="warning"):
    """Nothing was changed, so the automatic entry for a form that was sent (services/shared/audit.py) is not written."""
    g.audit_logged = True
    flash(message, level)
    return redirect(target)


def _details_url(user):
    return url_for("superadmin.registration_details", user_id=user.id)


def _details(user):
    return redirect(_details_url(user))


@superadmin_bp.route("/users/new", methods=["GET", "POST"])
@super_admin_required
def create_user():
    if request.method == "GET":
        return _render_form({key: "" for key in (*NAME_LIMITS, "position", "email", "phone")})

    form, errors = _read_form()
    if errors:
        g.audit_logged = True  # nothing was saved
        return _render_form(form, errors)

    now = utcnow()
    user = User(
        **{key: form[key] or None for key in NAME_LIMITS},
        email=form["email"],
        phone_number=form["phone"] or None,
        position=form["position"],
        account_role=_role_of(form["position"]),
    )
    password = _give_temporary_password(user)
    user.email_verified_at = now  # entered by the Super Administrator, so there is no code to confirm
    user.account_status = STATUS_APPROVED
    user.approved_by, user.approved_at = current_user.id, now
    try:
        db.session.add(user)
        db.session.flush()
        _admin._log("ACCOUNT_CREATED", user, f"Position: {user.position}")
        db.session.commit()
    except IntegrityError:  # the same address was registered a moment ago
        db.session.rollback()
        return _render_form(form, {"email": "Another account already uses this email address."})

    emailed = _notify(user, "Your CCSFP account is ready",
                      f"An account was created for you as {user.position}. The Super Administrator will give you a "
                      "temporary password, which you will replace when you first sign in.")
    return render_template("super_admin/user_password.html", nav="users", user=user, password=password,
                           created=True, emailed=emailed)


@superadmin_bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
@super_admin_required
def reset_user_password(user_id):
    user = _registered(user_id)
    if user.account_status != STATUS_APPROVED:
        return _refuse("Reactivate the account before resetting its password.", _details_url(user))

    password = _give_temporary_password(user)
    clear_otp(user)  # a "forgot password" code sent earlier no longer works
    end_sessions(user)
    _admin._log("PASSWORD_RESET_BY_ADMIN", user)
    db.session.commit()
    emailed = _notify(user, "Your CCSFP password was reset",
                      "Your password was reset by the Super Administrator, who will give you a temporary password. "
                      "You will replace it when you next sign in.")
    return render_template("super_admin/user_password.html", nav="users", user=user, password=password,
                           created=False, emailed=emailed)


@superadmin_bp.route("/users/<int:user_id>/sign-out", methods=["POST"])
@super_admin_required
def sign_out_user(user_id):
    user = _registered(user_id)
    end_sessions(user)
    _admin._log("ACCOUNT_SIGNED_OUT", user)
    db.session.commit()
    flash(f"{user.full_name} was signed out on every device.", "success")
    return _details(user)


@superadmin_bp.route("/users/status", methods=["POST"])
@super_admin_required
def bulk_status():
    """Suspend or reactivate the ticked accounts. Those whose status does not allow it are left as they are."""
    rule = _admin.STATUS_ACTIONS.get(request.form.get("action", ""))
    if rule is None:
        abort(400)
    allowed, new_status, audit_action, reason_required = rule
    reason = request.form.get("reason", "").strip() if reason_required else ""
    ids = {int(value) for value in request.form.getlist("user_id") if value.isdigit() and len(value) <= 18}
    back = request.form.get("next", "")
    if not back.startswith(url_for("superadmin.users")) or "\\" in back:
        back = url_for("superadmin.users")

    if not ids or len(ids) > MAX_BULK:
        return _refuse("Select the accounts first.", back)
    if reason_required and not 5 <= len(reason) <= 500:
        return _refuse("Enter a reason of 5 to 500 characters.", back, "error")

    people = User.query.filter(User.id.in_(ids), User.account_role != "SUPER_ADMINISTRATOR").all()
    changed = [user for user in people if user.account_status in allowed]
    word = "suspended" if audit_action == "ACCOUNT_SUSPENDED" else "reactivated"
    if not changed:
        return _refuse(f"None of the selected accounts can be {word}.", back)
    for user in changed:
        previous = user.account_status
        user.account_status = new_status
        user.status_reason = reason or None
        _admin._log(audit_action, user, f"{previous} -> {new_status}" + (f": {reason}" if reason else ""))
    db.session.commit()

    skipped = len(people) - len(changed)
    done = f"{changed[0].full_name} was {word}." if len(changed) == 1 else f"{len(changed)} accounts were {word}."
    if skipped:
        done += f" {skipped} could not be {word} because of {'its' if skipped == 1 else 'their'} current status."
    flash(done, "success")
    return redirect(back)
