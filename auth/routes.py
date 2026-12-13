
"""Email/password login, Google OAuth, registration, OTP verification and recovery."""

import time
from datetime import timedelta

from authlib.integrations.base_client.errors import OAuthError
from flask import (
    Blueprint, abort, current_app, flash, jsonify, redirect, render_template,
    request, session, url_for
)
from flask_login import current_user, login_required, logout_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from services.audit import record_event
from services.notification_service import safe_notify_admins, safe_notify_super_admins
from services.positions import active_position_names
from services.security import record_failed_login
from config import STATUS_PENDING
from database.connection import db
from database.models import (
    TermsAndConditionsDraft,
    TermsAndConditionsVersion,
    TermsAndConditionsAcceptance,
    UserAppointmentCertificate,
    User,
    utcnow,
)
from extensions import limiter, oauth
from services import email_service, sms_service
from .authentication import (
    approved_user_required, clear_otp, clear_remember_cookie, delete_certificate_file,
    generate_otp, home_for, mask_email, normalize_email, normalize_name,
    normalize_phone, save_certificate, set_otp, start_session,
    validate_certificate, validate_password, verify_otp
)

auth_bp = Blueprint("auth", __name__)

GOOGLE_REGISTRATION_SESSION_KEY = "pending_google_registration"
GOOGLE_FLOW_SESSION_KEY = "google_flow"
GOOGLE_REGISTRATION_SESSION_SECONDS = 600


def _google_enabled():
    return bool(
        current_app.config.get("GOOGLE_CLIENT_ID")
        and current_app.config.get("GOOGLE_CLIENT_SECRET")
    )


def _google_client():
    if not _google_enabled():
        return None

    return oauth.create_client("google")


def _get_pending_google_registration():
    data = session.get(GOOGLE_REGISTRATION_SESSION_KEY)

    if not isinstance(data, dict):
        return None

    created_at = data.get("created_at")

    if not isinstance(created_at, (int, float)):
        session.pop(GOOGLE_REGISTRATION_SESSION_KEY, None)
        return None

    if time.time() - created_at > GOOGLE_REGISTRATION_SESSION_SECONDS:
        session.pop(GOOGLE_REGISTRATION_SESSION_KEY, None)
        return None

    email = data.get("email")

    if not isinstance(email, str) or not email:
        session.pop(GOOGLE_REGISTRATION_SESSION_KEY, None)
        return None

    return data


def _find_user_by_email(email):
    """Find an account using a case-insensitive email comparison."""
    return User.query.filter(
        func.lower(User.email) == email
    ).first()


def _latest_terms_version():
    """Return the latest published Terms and Conditions version."""
    return (
        TermsAndConditionsVersion.query
        .order_by(TermsAndConditionsVersion.version_number.desc())
        .first()
    )


def _lock_terms_draft():
    """Lock the shared T&C record before checking the published version."""
    draft = (
        TermsAndConditionsDraft.query
        .with_for_update()
        .first()
    )

    if draft is None:
        latest = _latest_terms_version()
        draft = TermsAndConditionsDraft(
            title="Terms and Conditions",
            content=latest.content if latest else "",
        )
        db.session.add(draft)
        db.session.flush()
        draft = (
            TermsAndConditionsDraft.query
            .with_for_update()
            .first()
        )

    if draft is None:
        raise RuntimeError("The Terms and Conditions draft could not be initialized.")

    return draft


def _notify_registration_ready(user):
    """Tell administrators a verified registration is waiting for certificate review."""
    notify = safe_notify_super_admins if user.account_role == "ADMINISTRATOR" else safe_notify_admins
    notify(
        "REGISTRATION_READY",
        "New registration awaiting review",
        f"{user.full_name} registered as {user.position}. Email and mobile number are verified. Review the appointment certificate and approve or reject the request.",
        reference_type="user",
        reference_id=user.id,
        dedup_key=f"registration-ready:{user.id}:{max(t for t in (user.email_verified_at, user.phone_verified_at) if t).strftime('%Y%m%d%H%M%S') if (user.email_verified_at or user.phone_verified_at) else 'x'}",
    )


def _status_message(user):
    if user.is_pending:
        if not user.email_verified_at:
            return "Please verify your email address before signing in."

        return (
            "Your registration is awaiting certificate verification "
            "and administrator approval."
        )

    if user.is_rejected:
        return (
            "Your registration was not approved. "
            + (user.rejection_reason or "Please contact the administrator.")
        )

    if user.is_suspended:
        return (
            "Your account has been suspended. "
            + (user.status_reason or "Please contact the administrator.")
        )

    if user.is_inactive:
        return (
            "Your account is inactive. "
            "Please contact the administrator to have it reactivated."
        )

    return None


def _verify_google_profile(userinfo):
    """Accept only a verified Google email and a valid identity profile."""
    if not userinfo:
        return None

    email_verified = userinfo.get("email_verified")

    if email_verified is not True:
        return None

    email, error = normalize_email(userinfo.get("email", ""))

    if error or not email:
        return None

    google_sub = userinfo.get("sub")

    if not isinstance(google_sub, str) or not google_sub.strip():
        return None

    given_name = normalize_name(userinfo.get("given_name", ""))
    family_name = normalize_name(userinfo.get("family_name", ""))

    if not given_name or not family_name:
        full_name = normalize_name(userinfo.get("name", ""))
        name_parts = full_name.split()

        if not given_name and name_parts:
            given_name = name_parts[0]

        if not family_name and len(name_parts) > 1:
            family_name = " ".join(name_parts[1:])

    return {
        "email": email,
        "first_name": given_name[:100],
        "last_name": family_name[:100],
    }


def _mark_google_email_verified(user):
    """Record that Google has verified the account's matching email."""
    if not user.email_verified_at:
        user.email_verified_at = utcnow()

    if user.otp_purpose == "registration":
        clear_otp(user)


def _google_error_redirect(message):
    flash(message, "warning")
    return redirect(url_for("auth.login"))


@auth_bp.route("/")
def index():
    if current_user.is_authenticated and current_user.is_approved:
        return redirect(home_for(current_user))

    return redirect(url_for("auth.login"))


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit(
    lambda: f"10 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes",
    methods=["POST"]
)
def login():
    if current_user.is_authenticated and current_user.is_approved:
        return redirect(home_for(current_user))

    email_value = ""
    email_error = None
    password_error = None
    general_error = None

    if request.method == "POST":
        email_value = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        email = None

        if not email_value:
            email_error = "Email is required."
        else:
            email, validation_error = normalize_email(email_value)

            if validation_error:
                email_error = "Invalid email."

        if not password:
            password_error = "Password is required."

        if not email_error:
            try:
                user = _find_user_by_email(email)

                if not user:
                    # Only the email field is flagged (plus the password field when it was left empty).
                    email_error = "Invalid email."

                    if password:
                        record_failed_login(email)

                elif password_error:
                    pass  # known email, empty password: only the password field is flagged

                elif not user.check_password(password):
                    password_error = "Invalid password."
                    record_failed_login(email, user)

                elif not (user.is_approved and (user.is_admin or user.is_super_admin)) and not user.email_verified_at:
                    session["registration_otp_user_id"] = user.id

                    flash(
                        "Please verify your email address before signing in. "
                        "You can request a new verification code.",
                        "warning"
                    )

                    return redirect(
                        url_for("auth.verify_registration_otp")
                    )

                elif (
                    user.is_pending
                    and _sms_required(user)
                    and not user.phone_verified_at
                ):
                    session["registration_otp_user_id"] = user.id
                    flash(
                        "Please verify your mobile number to complete your registration.",
                        "warning"
                    )
                    return redirect(url_for("auth.verify_mobile"))
                elif not user.is_approved:
                    record_event(
                        "LOGIN_BLOCKED",
                        category="SECURITY",
                        actor_id=user.id,
                        target_id=user.id,
                        remarks=f"Sign-in refused: account is {user.account_status}",
                    )
                    status_message = _status_message(user)

                    if status_message:
                        flash(
                            status_message,
                            "warning" if user.is_pending else "error"
                        )
                    else:
                        flash(
                            "Your account is not approved for access. "
                            "Please contact the administrator.",
                            "warning"
                        )

                else:
                    start_session(user, remember=request.form.get("remember") == "1")
                    return redirect(home_for(user))

            except SQLAlchemyError:
                db.session.rollback()
                current_app.logger.exception(
                    "Database error during login."
                )
                general_error = (
                    "The service is temporarily unavailable. "
                    "Please try again later."
                )

            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    "Unexpected error during login."
                )
                general_error = (
                    "Something went wrong. Please try again."
                )

    return render_template(
        "login.html",
        email=email_value,
        email_error=email_error,
        password_error=password_error,
        general_error=general_error,
        google_enabled=_google_enabled()
    )


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    record_event("LOGOUT", category="SECURITY", actor_id=current_user.id, target_id=current_user.id)
    logout_user()
    session.clear()
    clear_remember_cookie()

    flash("You have been securely logged out of your account.", "success")

    return redirect(url_for("auth.login"))


SMS_PURPOSE = "registration_sms"


def _phone_holder(phone):
    """Another account that already uses this number. Rejected applications do not block it."""
    for holder in User.query.filter_by(phone_number=phone).all():
        if not holder.is_rejected:
            return holder
    return None


def _sms_required(user):
    """New applications always have a mobile number. Accounts created before mobile
    verification existed have none and are not asked for one."""
    return user.phone_number is not None


def _registration_stage(user):
    if not user.email_verified_at:
        return "email"
    if _sms_required(user) and not user.phone_verified_at:
        return "mobile"
    return "complete"


def _verification_steps(user, current):
    """Progress shown above the verification pages: [(label, state)], state is done / current / todo.

    Returns an empty list when only the email has to be verified (accounts that need no mobile step)."""
    if not _sms_required(user):
        return []
    email_state = "current" if current == "email" else ("done" if user.email_verified_at else "todo")
    mobile_state = "current" if current == "mobile" else ("done" if user.phone_verified_at else "todo")
    return [("Email address", email_state), ("Mobile number", mobile_state)]


def _otp_timers(user, purpose, cooldown_seconds):
    """Seconds left on the active code and on the resend cooldown (for the on-screen countdowns)."""
    now = utcnow()
    record = user._active_otp(purpose=purpose)
    sent = [r.otp_last_sent_at for r in user.otp_records if r.otp_purpose == purpose and r.otp_last_sent_at]
    expires = max(0, int((record.otp_expires_at - now).total_seconds())) if record else 0
    cooldown = max(0, int(cooldown_seconds - (now - max(sent)).total_seconds())) if sent else 0
    return expires, cooldown


def _issue_sms_otp(user):
    """Create a fresh SMS code (invalidating the previous one) and text it. Returns the SmsResult."""
    config = current_app.config

    if not sms_service.is_available():
        return sms_service.send_sms(user.phone_number, "", purpose="registration-otp")

    code = generate_otp()
    set_otp(user, SMS_PURPOSE, code, config["SMS_OTP_EXPIRY_MINUTES"])
    db.session.commit()
    return sms_service.send_otp(user.phone_number, code, config["SMS_OTP_EXPIRY_MINUTES"])


def _sms_resend_blocked(user):
    """Cooldown and cap for SMS codes, counted across the recent window so waiting out a code cannot reset them."""
    config, now = current_app.config, utcnow()
    window = timedelta(minutes=config["OTP_RATE_LIMIT_WINDOW_MINUTES"])
    sends = sorted(r.otp_last_sent_at for r in user.otp_records if r.otp_purpose == SMS_PURPOSE and r.otp_last_sent_at)

    if sends:
        elapsed = (now - sends[-1]).total_seconds()
        if elapsed < config["SMS_OTP_RESEND_COOLDOWN"]:
            return f"Please wait {int(config['SMS_OTP_RESEND_COOLDOWN'] - elapsed)} seconds before requesting another code."

    if len([t for t in sends if now - t < window]) > config["OTP_MAX_RESENDS"]:
        return "You have reached the resend limit. Please try again later."

    return None


@auth_bp.route("/register/check-phone", methods=["POST"])
@limiter.limit("20 per hour")
def check_registration_phone():
    """Live check used by the registration form: valid Philippine mobile and not used by another account."""
    phone, error = normalize_phone(request.form.get("phone", ""))

    if error:
        return jsonify({"valid": False, "message": error})

    if _phone_holder(phone):
        return jsonify({"valid": False, "message": "This mobile number is already registered. Please use a different number or contact the administrator."})

    return jsonify({"valid": True, "message": ""})


@auth_bp.route("/register/check-email", methods=["POST"])
@limiter.limit("10 per hour")
def check_registration_email():
    """Allow registration only when the email is new or belongs to a rejected account."""
    email, error = normalize_email(request.form.get("email", ""))

    if error:
        return jsonify({
            "valid": False,
            "message": error
        })

    if len(email) > 255:
        return jsonify({
            "valid": False,
            "message": "Email address must not exceed 255 characters."
        })


    existing = _find_user_by_email(email)

    if existing and not existing.is_rejected:
        return jsonify({
            "valid": False,
            "message": (
                "An account with this email already exists. "
                "Please sign in or contact the administrator."
            )
        })

    return jsonify({
        "valid": True,
        "message": ""
    })


ADMIN_POSITION = "Administrator"


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def register():
    return _register_view()


@auth_bp.route("/register/administrator", methods=["GET"])
def register_administrator():
    """Retired address: Administrators now register on the single registration form."""
    return redirect(url_for("auth.register"))


def _register_view():
    """One registration form for everyone. Choosing the Administrator position makes it an
    Administrator application, which the Super Administrator reviews; every other position is
    an operational application reviewed by an Administrator. The role is derived on the server
    from the chosen position, never from a submitted role field."""
    admin_application = request.method == "POST" and request.form.get("position", "") == ADMIN_POSITION
    role = "ADMINISTRATOR" if admin_application else "OPERATIONAL"

    if current_user.is_authenticated and current_user.is_approved:
        return redirect(home_for(current_user))

    errors, form = {}, {}
    latest_terms = _latest_terms_version()

    google_registration = _get_pending_google_registration()
    if request.method == "POST":
        keys = (
            "first_name", "middle_name", "last_name",
            "suffix", "email", "phone", "position"
        )

        form = {
            key: request.form.get(key, "")
            for key in keys
        }

        for key in ("first_name", "middle_name", "last_name", "suffix"):
            form[key] = normalize_name(form[key])

        email, err = normalize_email(form["email"])

        if not form["first_name"]:
            errors["first_name"] = "First name is required."
        elif len(form["first_name"]) > 100:
            errors["first_name"] = (
                "First name must not exceed 100 characters."
            )

        if not form["last_name"]:
            errors["last_name"] = "Last name is required."
        elif len(form["last_name"]) > 100:
            errors["last_name"] = (
                "Last name must not exceed 100 characters."
            )

        if len(form["middle_name"]) > 100:
            errors["middle_name"] = (
                "Middle name must not exceed 100 characters."
            )

        if len(form["suffix"]) > 20:
            errors["suffix"] = "Suffix must not exceed 20 characters."

        phone, phone_error = normalize_phone(form["phone"])

        if phone_error:
            errors["phone"] = phone_error

        if err:
            errors["email"] = err
        elif len(email) > 255:
            errors["email"] = (
                "Email address must not exceed 255 characters."
            )

        if google_registration and not errors.get("email"):
            if email != google_registration["email"]:
                errors["email"] = (
                    "The email address must match the Google account "
                    "you verified. Restart Google registration to use "
                    "a different account."
                )

        if not admin_application and form["position"] not in active_position_names():
            errors["position"] = "Select a valid institutional position."
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        err = validate_password(password)

        if err:
            errors["password"] = err

        if password != confirm:
            errors["confirm_password"] = "Passwords do not match."

        upload = request.files.get("certificate")

        ext, cert_error = validate_certificate(upload)
        if cert_error:
            errors["certificate"] = cert_error

        submitted_terms_version = request.form.get(
            "terms_version",
            ""
        ).strip()

        if not latest_terms:
            errors["terms"] = (
                "Registration is temporarily unavailable because no Terms and "
                "Conditions version has been published. Please contact the administrator."
            )
        elif submitted_terms_version != str(latest_terms.version_number):
            errors["terms"] = (
                "The Terms and Conditions have been updated. Please review and "
                "accept the latest version before creating your account."
            )
        elif request.form.get("terms_accepted") != "yes":
            errors["terms"] = (
                "You must read and accept the Terms and Conditions to create an account."
            )

        if (
            request.form.get("terms_read") != "yes"
            and "terms" not in errors
        ):
            errors["terms"] = (
                "Please scroll through and read the Terms and Conditions before accepting."
            )

        # Check whether an existing account can be reused.
        existing = None
        reusing_rejected = False

        if email and not errors:
            existing = _find_user_by_email(email)

            if existing and not existing.is_rejected:
                errors["email"] = (
                    "An account with this email already exists. "
                    "Please sign in or contact the administrator."
                )

            elif existing and existing.is_rejected:
                if existing.is_super_admin:
                    errors["email"] = (
                        "An account with this email already exists. "
                        "Please sign in or contact the administrator."
                    )
                else:
                    reusing_rejected = True
        if phone and not errors.get("phone") and not errors.get("email"):
            holder = _phone_holder(phone)
            if holder and not (existing and holder.id == existing.id):
                errors["phone"] = (
                    "This mobile number is already registered. "
                    "Please use a different number or contact the administrator."
                )
        if not errors:
            cert = request.files.get("certificate")
            stored = save_certificate(cert, ext) if ext else None
            code = None

            try:
                # Lock the same row used by admin publication and restoration.
                _lock_terms_draft()

                # Recheck the published version while holding the shared lock.
                current_terms = _latest_terms_version()

                if (
                    current_terms is None
                    or str(current_terms.version_number) != submitted_terms_version
                ):
                    raise ValueError(
                        "The Terms and Conditions were updated during registration. "
                        "Please review and accept the latest version."
                    )

                if reusing_rejected:
                    # Reuse the rejected account instead of creating a duplicate.
                    # This preserves the existing account ID and related history.
                    user = existing


                    user.first_name = form["first_name"]
                    user.middle_name = form["middle_name"] or None
                    user.last_name = form["last_name"]
                    user.suffix = form["suffix"] or None
                    user.email = email
                    user.phone_number = phone
                    user.phone_verified_at = None
                    user.position = form["position"]
                    user.account_role = role  # the position chosen now decides who reviews the new application

                    user.account_status = STATUS_PENDING
                    user.rejection_reason = None

                    user.approved_by = None
                    user.approved_at = None

                    if stored:
                        user.certificates.insert(0, UserAppointmentCertificate(
                            file_path=stored,
                            file_name=cert.filename[:255],
                            verification_status="Pending",
                        ))
                    user.email_verified_at = (
                        utcnow() if google_registration else None
                    )

                    user.set_password(password)
                    clear_otp(user)

                else:
                    # No previous account exists, so create a new one.
                    user = User(
                        first_name=form["first_name"],
                        middle_name=form["middle_name"] or None,
                        last_name=form["last_name"],
                        suffix=form["suffix"] or None,
                        email=email,
                        phone_number=phone,
                        position=form["position"],
                        account_role=role,
                        account_status=STATUS_PENDING,
                    )

                    if stored:
                        user.certificate_verification_status = "Pending"
                        user.appointment_certificate_path = stored
                        user.appointment_certificate_name = cert.filename[:255]
                    user.set_password(password)

                    db.session.add(user)

                db.session.flush()
                accepted = TermsAndConditionsAcceptance.query.filter_by(
                    accepted_by=user.id,
                    accepted_version_id=current_terms.id,
                ).first()
                if accepted is None:
                    db.session.add(TermsAndConditionsAcceptance(
                        accepted_by=user.id,
                        accepted_version_id=current_terms.id,
                        accepted_at=utcnow(),
                        content="",
                    ))

                # Generate a fresh registration OTP for all non-Google
                # registrations, including reused rejected accounts.
                if not google_registration:
                    code = generate_otp()
                    set_otp(user, "registration", code)

                # The shared T&C lock remains held until this commit completes.
                db.session.commit()

            except ValueError as error:
                db.session.rollback()
                delete_certificate_file(stored)

                # Reload the latest published version for the registration form.
                latest_terms = _latest_terms_version()

                errors["terms"] = str(error)

            except IntegrityError:
                db.session.rollback()
                delete_certificate_file(stored)

                errors["email"] = (
                    "An account with this email or mobile number already exists."
                )
            except Exception:
                db.session.rollback()
                delete_certificate_file(stored)

                current_app.logger.exception(
                    "Registration could not be saved."
                )

                flash(
                    "We could not save your registration. Please try again.",
                    "error"
                )

            else:
                record_event(
                    "REGISTRATION_SUBMITTED",
                    category="USER",
                    actor_id=user.id,
                    target_id=user.id,
                    remarks=f"Registered as {user.position}",
                )

                session.clear()
                if google_registration:
                    session["registration_otp_user_id"] = user.id
                    sms = _issue_sms_otp(user)
                    flash(
                        "Registration saved. Your email was verified through Google. "
                        + (
                            "Enter the code sent to your mobile number."
                            if sms.accepted else
                            "We could not send the mobile code yet. Use Resend Code on the next page."
                        ),
                        "success" if sms.accepted else "warning",
                    )
                    return redirect(url_for("auth.verify_mobile"))
                session["registration_otp_user_id"] = user.id

                result = email_service.send_otp_email(
                    user, code, "registration"
                )

                if result.ok:
                    flash(
                        "Registration saved. Enter the verification code "
                        "sent to your email. Your account remains pending "
                        "until administrator approval.",
                        "success"
                    )
                else:
                    flash(
                        "Registration was saved, but the verification email "
                        "was not sent. Configure email and use Resend Code.",
                        "warning"
                    )

                return redirect(
                    url_for("auth.verify_registration_otp")
                )

    else:
        if google_registration:
            form = {
                "first_name": google_registration.get("first_name", ""),
                "middle_name": "",
                "last_name": google_registration.get("last_name", ""),
                "suffix": "",
                "email": google_registration.get("email", ""),
                "position": ""
            }

    step_one_errors = (
        "first_name",
        "middle_name",
        "last_name",
        "suffix",
        "email",
        "phone"
    )

    step_two_errors = (
        "position",
        "certificate"
    )

    step_three_errors = (
        "password",
        "confirm_password",
        "terms"
    )

    if any(key in errors for key in step_one_errors):
        start_step = 1
    elif any(key in errors for key in step_two_errors):
        start_step = 2
    elif any(key in errors for key in step_three_errors):
        start_step = 3
    else:
        start_step = 1

    return render_template(
        "register.html",
        errors=errors,
        form=form,
        start_step=start_step,
        positions=active_position_names(),
        terms_version=(
            str(latest_terms.version_number) if latest_terms else ""
        ),
        terms_content=latest_terms.content if latest_terms else "",
        google_enabled=_google_enabled(),
        google_registration=bool(google_registration),
        admin_position=ADMIN_POSITION
    )


def _send_new_otp(user, purpose):
    now = utcnow()

    if user.otp_last_sent_at:
        elapsed = (
            now - user.otp_last_sent_at
        ).total_seconds()

        if elapsed < current_app.config["OTP_RESEND_COOLDOWN_SECONDS"]:
            remaining = int(
                current_app.config["OTP_RESEND_COOLDOWN_SECONDS"] - elapsed
            )

            return False, (
                f"Please wait {remaining} seconds before requesting another code."
            )

        if user.otp_resend_count >= current_app.config["OTP_MAX_RESENDS"]:
            return False, (
                "You have reached the resend limit. Please try again later."
            )

    code = generate_otp()
    old_count = user.otp_resend_count + 1 if user.otp_hash else 0

    set_otp(user, purpose, code)
    user.otp_resend_count = old_count

    db.session.commit()

    result = email_service.send_otp_email(user, code, purpose)

    return result.ok, result.message


def _registration_user():
    """The pending applicant working through verification in this browser session, or None."""
    user_id = session.get("registration_otp_user_id")
    user = db.session.get(User, user_id) if user_id else None

    if user is None or not user.is_pending:
        session.pop("registration_otp_user_id", None)
        return None

    return user


def _verification_window():
    return f"10 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"


def _email_context(user, error=None, already_verified=False):
    config = current_app.config
    expires, cooldown = _otp_timers(user, "registration", config["OTP_RESEND_COOLDOWN_SECONDS"])
    return dict(
        purpose="registration",
        channel="email",
        masked=mask_email(user.email),
        email=user.email,
        error=error,
        already_verified=already_verified,
        resend_endpoint=url_for("auth.resend_registration_otp"),
        change_url=url_for("auth.change_registration_email"),
        continue_url=url_for("auth.verify_mobile") if _sms_required(user) else None,
        steps=_verification_steps(user, "email"),
        expires_in=expires,
        cooldown=cooldown,
        expiry_minutes=config["OTP_EXPIRY_MINUTES"],
    )


def _after_email_verified(user):
    """Email is verified: start the separate mobile verification (or finish for pre-mobile accounts)."""
    if _sms_required(user):
        sms = _issue_sms_otp(user)

        if sms.accepted:
            flash("Email verified. Now enter the code sent to your mobile number.", "success")
        elif sms.status == sms_service.STATUS_UNAVAILABLE:
            flash("Email verified. Mobile verification is temporarily unavailable.", "warning")
        else:
            flash("Email verified. The mobile code could not be sent yet. Use Resend code.", "warning")

        return redirect(url_for("auth.verify_mobile"))

    _notify_registration_ready(user)
    return _finish_registration()


@auth_bp.route("/verify-email", methods=["GET", "POST"])
@limiter.limit(_verification_window, methods=["POST"])
def verify_registration_otp():
    user = _registration_user()

    if not user:
        flash(
            "Start registration or sign in to request a new verification code.",
            "info"
        )
        return redirect(url_for("auth.register"))

    if user.email_verified_at:
        if request.method == "POST":
            return redirect(url_for("auth.verify_mobile") if _sms_required(user) else url_for("auth.login"))

        return render_template("verify_otp.html", **_email_context(user, already_verified=True))

    error = None

    if request.method == "POST":
        ok, message = verify_otp(
            user,
            request.form.get("otp", ""),
            "registration"
        )

        if ok:
            user.email_verified_at = utcnow()
            db.session.commit()
            record_event(
                "EMAIL_VERIFIED", category="USER",
                actor_id=user.id, target_id=user.id,
                remarks="Registration email verified",
            )
            return _after_email_verified(user)

        error = message
        db.session.commit()

    return render_template("verify_otp.html", **_email_context(user, error=error))


@auth_bp.route("/resend-registration-otp", methods=["POST"])
@limiter.limit(
    lambda: f"5 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"
)
def resend_registration_otp():
    user = db.session.get(
        User,
        session.get("registration_otp_user_id")
    )

    if not user or user.email_verified_at:
        flash(
            "A verification code cannot be resent for this registration.",
            "warning"
        )
    else:
        ok, message = _send_new_otp(user, "registration")

        flash(
            "A new verification code was sent." if ok else message,
            "success" if ok else "warning"
        )

    return redirect(url_for("auth.verify_registration_otp"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit(
    lambda: f"5 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes",
    methods=["POST"]
)
def forgot_password():
    if request.method == "POST":
        session.pop("password_reset_otp_user_id", None)
        session.pop("password_reset_verified_user_id", None)

        email, err = normalize_email(
            request.form.get("email", "")
        )

        if not err:
            user = _find_user_by_email(email)

            if user and user.is_approved:
                session["password_reset_otp_user_id"] = user.id

                ok, message = _send_new_otp(
                    user,
                    "password_reset"
                )

                if not ok:
                    current_app.logger.warning(
                        "Password reset OTP could not be sent: %s",
                        message
                    )

        flash(
            "If the address belongs to an approved account, a verification "
            "code will be sent when email delivery is available.",
            "success"
        )

        return redirect(url_for("auth.verify_reset_otp"))

    return render_template("forgot_password.html")


@auth_bp.route("/verify-reset-otp", methods=["GET", "POST"])
@limiter.limit(
    lambda: f"10 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes",
    methods=["POST"]
)
def verify_reset_otp():
    user = db.session.get(
        User,
        session.get("password_reset_otp_user_id")
    )

    error = None

    if request.method == "POST":
        if not user:
            error = (
                "The code is invalid or expired. Request a new code."
            )
        else:
            ok, message = verify_otp(
                user,
                request.form.get("otp", ""),
                "password_reset"
            )

            if ok:
                db.session.commit()

                session["password_reset_verified_user_id"] = user.id
                session.pop("password_reset_otp_user_id", None)

                return redirect(url_for("auth.reset_password"))

            error = message
            db.session.commit()

    return render_template(
        "verify_otp.html",
        purpose="password_reset",
        error=error,
        email=user.email if user else "your registered email",
        resend_endpoint=url_for("auth.resend_reset_otp")
    )


@auth_bp.route("/resend-reset-otp", methods=["POST"])
@limiter.limit(
    lambda: f"5 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"
)
def resend_reset_otp():
    user = db.session.get(
        User,
        session.get("password_reset_otp_user_id")
    )

    if user and user.is_approved:
        ok, message = _send_new_otp(
            user,
            "password_reset"
        )

        if not ok:
            current_app.logger.warning(
                "Password reset OTP resend failed: %s",
                message
            )

    flash(
        "If the address belongs to an approved account, a new code "
        "will be sent when available.",
        "success"
    )

    return redirect(url_for("auth.verify_reset_otp"))


@auth_bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    user = db.session.get(
        User,
        session.get("password_reset_verified_user_id")
    )

    if not user:
        flash(
            "Verify your password reset code first.",
            "warning"
        )

        return redirect(url_for("auth.forgot_password"))

    error = None

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        error = validate_password(password)

        if not error and password != confirm:
            error = "Passwords do not match."

        if not error:
            user.set_password(password)
            clear_otp(user)

            db.session.commit()
            record_event(
                "PASSWORD_RESET_COMPLETED",
                category="SECURITY",
                actor_id=user.id,
                target_id=user.id,
            )

            session.pop("password_reset_verified_user_id", None)

            email_service.send_password_changed_email(user)

            flash(
                "Your password has been changed. You can now sign in.",
                "success"
            )

            return redirect(url_for("auth.login"))

    return render_template(
        "reset_password.html",
        error=error
    )


@auth_bp.route("/dashboard")
@approved_user_required
def user_dashboard():
    if current_user.is_super_admin:
        return redirect(url_for("superadmin.dashboard"))

    if current_user.is_admin:
        return redirect(url_for("admin.dashboard"))
    if (current_user.position or "").strip() == "Procurement Officer":
        return redirect(
            url_for("procurement.program_activity_schedule")
        )

    dashboard_templates = {
        "Laboratory Custodian": "lab_custodian/dashboard.html",
        "Supply and Property Officer": "property_officer/dashboard.html"
    }

    template = dashboard_templates.get(
        (current_user.position or "").strip()
    )

    if not template:
        # Positions added by the administrator have no dedicated module yet; they get a neutral workspace.
        template = "general_user/dashboard.html"

    return render_template(template, nav="dashboard")


@auth_bp.route("/login/google", methods=["GET"])
def google_login():
    google = _google_client()

    if not google:
        return _google_error_redirect(
            "Google Sign-In is not configured. Please use your email and password."
        )

    session.pop(GOOGLE_REGISTRATION_SESSION_KEY, None)
    session[GOOGLE_FLOW_SESSION_KEY] = "login"

    try:
        return google.authorize_redirect(
            current_app.config["GOOGLE_REDIRECT_URI"]
        )
    except Exception:
        session.pop(GOOGLE_FLOW_SESSION_KEY, None)
        current_app.logger.exception(
            "Could not start Google login."
        )

        return _google_error_redirect(
            "Google Sign-In could not be started. Please try again."
        )


@auth_bp.route("/register/google", methods=["GET"])
def google_register():
    google = _google_client()

    if not google:
        flash(
            "Google registration is not configured yet. "
            "Please register using the regular registration form.",
            "warning"
        )

        return redirect(url_for("auth.register"))

    session.pop(GOOGLE_REGISTRATION_SESSION_KEY, None)
    session[GOOGLE_FLOW_SESSION_KEY] = "register"

    try:
        return google.authorize_redirect(
            current_app.config["GOOGLE_REDIRECT_URI"]
        )
    except Exception:
        session.pop(GOOGLE_FLOW_SESSION_KEY, None)
        current_app.logger.exception(
            "Could not start Google registration."
        )

        flash(
            "Google registration could not be started. Please try again.",
            "warning"
        )

        return redirect(url_for("auth.register"))


@auth_bp.route("/google/callback", methods=["GET"])
def google_callback():
    flow = session.pop(GOOGLE_FLOW_SESSION_KEY, None)
    google = _google_client()

    if not google or flow not in ("login", "register"):
        return _google_error_redirect(
            "Your Google authentication session is invalid or expired. "
            "Please try again."
        )

    try:
        token = google.authorize_access_token()
        userinfo = token.get("userinfo")
        profile = _verify_google_profile(userinfo)

    except OAuthError:
        current_app.logger.warning(
            "Google OAuth authorization was rejected or invalid."
        )

        return _google_error_redirect(
            "Google authentication was cancelled or could not be verified. "
            "Please try again."
        )

    except Exception:
        current_app.logger.exception(
            "Google OAuth callback failed."
        )

        return _google_error_redirect(
            "We could not complete Google authentication. Please try again."
        )

    if not profile:
        return _google_error_redirect(
            "Google did not provide a verified email address. "
            "Please use a verified Google account."
        )

    try:
        user = _find_user_by_email(profile["email"])

        if flow == "login":
            if not user:
                flash(
                    "No account is registered with this Google email. "
                    "Please register first.",
                    "info"
                )

                return redirect(url_for("auth.login"))

            if not user.is_rejected:
                _mark_google_email_verified(user)
                db.session.commit()

            if not user.is_approved:
                message = _status_message(user)

                flash(
                    message or (
                        "Your account is not approved for access. "
                        "Please contact the administrator."
                    ),
                    "warning"
                )

                return redirect(url_for("auth.login"))

            start_session(user, method="google")

            flash(
                "You have successfully signed in with Google.",
                "success"
            )

            return redirect(home_for(user))

        # Google registration:
        # Approved and pending accounts cannot register again.
        # Rejected accounts may proceed with a new registration.
        if user and not user.is_rejected:
            if user.is_pending:
                message = (
                    "A registration with this Google email is already pending. "
                    "Please wait for administrator review."
                )
            else:
                message = (
                    "An account with this Google email already exists. "
                    "Please sign in instead."
                )

            flash(message, "info")
            return redirect(url_for("auth.login"))

        session[GOOGLE_REGISTRATION_SESSION_KEY] = {
            "email": profile["email"],
            "first_name": profile["first_name"],
            "last_name": profile["last_name"],
            "created_at": time.time()
        }

        flash(
            "Google email verified. Complete your institutional information "
            "and submit your appointment certificate to continue.",
            "success"
        )

        return redirect(url_for("auth.register"))

    except IntegrityError:
        db.session.rollback()

        flash(
            "An account with this email may already exist. "
            "Please try signing in.",
            "warning"
        )

        return redirect(url_for("auth.login"))

    except SQLAlchemyError:
        db.session.rollback()

        current_app.logger.exception(
            "Database error during Google authentication."
        )

        return _google_error_redirect(
            "The service is temporarily unavailable. Please try again later."
        )

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Unexpected error during Google authentication."
        )

        return _google_error_redirect(
            "Something went wrong. Please try again."
        )


# ------------------------------------------------------------------ mobile (SMS) verification
SMS_UNAVAILABLE_MESSAGE = (
    "Mobile verification is temporarily unavailable. Your registration is saved. "
    "Please try again later or contact the administrator."
)


def _mobile_context(user, error=None):
    config = current_app.config
    expires, cooldown = _otp_timers(user, SMS_PURPOSE, config["SMS_OTP_RESEND_COOLDOWN"])
    return dict(
        purpose="registration_sms",
        channel="sms",
        masked=sms_service.mask_phone(user.phone_number),
        error=error,
        already_verified=False,
        resend_endpoint=url_for("auth.resend_mobile_otp"),
        change_url=url_for("auth.change_registration_mobile"),
        back_url=url_for("auth.verify_registration_otp"),
        steps=_verification_steps(user, "mobile"),
        masked_email=mask_email(user.email),
        expires_in=expires,
        cooldown=cooldown,
        expiry_minutes=config["SMS_OTP_EXPIRY_MINUTES"],
        sms_available=sms_service.is_available(),
        sms_unavailable_message=SMS_UNAVAILABLE_MESSAGE,
        dev_outbox=sms_service.is_development() and config["SMS_PROVIDER"] == "mock",
    )


@auth_bp.route("/verify-mobile", methods=["GET", "POST"])
@limiter.limit(_verification_window, methods=["POST"])
def verify_mobile():
    user = _registration_user()

    if not user:
        flash("Start registration or sign in to continue your verification.", "info")
        return redirect(url_for("auth.register"))

    stage = _registration_stage(user)

    if stage == "email":
        flash("Please verify your email address first.", "warning")
        return redirect(url_for("auth.verify_registration_otp"))

    if stage == "complete":
        return _finish_registration()

    error = None

    if request.method == "POST":
        if not sms_service.is_available():
            error = SMS_UNAVAILABLE_MESSAGE
        else:
            ok, message = verify_otp(
                user,
                request.form.get("otp", ""),
                SMS_PURPOSE,
                current_app.config["SMS_OTP_MAX_ATTEMPTS"],
            )

            if ok:
                user.phone_verified_at = utcnow()
                db.session.commit()
                record_event(
                    "MOBILE_VERIFIED", category="USER",
                    actor_id=user.id, target_id=user.id,
                    remarks="Registration mobile number verified",
                )
                _notify_registration_ready(user)
                return _finish_registration()

            error = message
            db.session.commit()

    return render_template("verify_otp.html", **_mobile_context(user, error=error))


@auth_bp.route("/resend-mobile-otp", methods=["POST"])
@limiter.limit(
    lambda: f"5 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"
)
def resend_mobile_otp():
    user = _registration_user()

    if not user:
        flash("Start registration or sign in to request a new code.", "info")
        return redirect(url_for("auth.register"))

    if _registration_stage(user) != "mobile":
        flash("A mobile code cannot be sent for this registration right now.", "warning")
        return redirect(url_for("auth.verify_registration_otp"))

    if not sms_service.is_available():
        flash(SMS_UNAVAILABLE_MESSAGE, "warning")
        return redirect(url_for("auth.verify_mobile"))

    blocked = _sms_resend_blocked(user)

    if blocked:
        flash(blocked, "warning")
    else:
        result = _issue_sms_otp(user)
        flash(
            "A new code was sent to your mobile number. Earlier codes no longer work."
            if result.accepted else
            "The code could not be sent. Please try again in a moment.",
            "success" if result.accepted else "warning",
        )

    return redirect(url_for("auth.verify_mobile"))


def _finish_registration():
    """Both contact details are verified: go to the sign-in page with a pop-up notice."""
    session.pop("registration_complete_user_id", None)
    session.pop("registration_otp_user_id", None)
    flash(
        "Registration complete! Please wait for approval before signing in; "
        "you will be notified of the decision.",
        "success",
    )
    return redirect(url_for("auth.login"))


@auth_bp.route("/registration-complete")
def registration_complete():
    """Old address of the confirmation page; it now just leads to sign-in."""
    return redirect(url_for("auth.login"))


# ------------------------------------------------------------------ changing a contact detail mid-verification
def _change_limit():
    return f"5 per {current_app.config['OTP_RATE_LIMIT_WINDOW_MINUTES']} minutes"


def _change_page(user, channel, value="", error=None, status=200):
    """The separate page for correcting the email address or mobile number during registration."""
    email = channel == "email"
    back = url_for("auth.verify_registration_otp") if email or not user.email_verified_at else url_for("auth.verify_mobile")
    return render_template(
        "change_contact.html",
        channel=channel,
        current=mask_email(user.email) if email else sms_service.mask_phone(user.phone_number),
        value=value,
        error=error,
        action=url_for("auth.change_registration_email" if email else "auth.change_registration_mobile"),
        back_url=back,
        steps=_verification_steps(user, "email" if email else "mobile"),
        mobile_after_email=email and _sms_required(user),
    ), status


@auth_bp.route("/registration/change-email", methods=["GET", "POST"])
@limiter.limit(_change_limit, methods=["POST"])
def change_registration_email():
    user = _registration_user()

    if not user:
        flash("Start registration or sign in to continue your verification.", "info")
        return redirect(url_for("auth.register"))

    if _registration_stage(user) == "complete":
        return _finish_registration()

    if request.method == "GET":
        return _change_page(user, "email")

    raw = request.form.get("new_value", "")
    email, error = normalize_email(raw)
    other = _find_user_by_email(email) if email else None

    if not error:
        if len(email) > 255:
            error = "Email address must not exceed 255 characters."
        elif email == user.email.lower():
            error = "That is already the email address on this registration."
        elif other and other.id != user.id:
            error = "An account with this email already exists."

    if error:
        return _change_page(user, "email", value=raw.strip(), error=error, status=400)

    user.email = email
    user.email_verified_at = None
    clear_otp(user)
    code = generate_otp()
    set_otp(user, "registration", code)
    db.session.commit()
    record_event(
        "REGISTRATION_CONTACT_CHANGED", category="USER",
        actor_id=user.id, target_id=user.id, remarks="Email address changed; verification restarted",
    )
    result = email_service.send_otp_email(user, code, "registration")
    flash(
        "Email address updated. Enter the code sent to your new address."
        if result.ok else
        "Email address updated, but the code was not sent. Use Resend code.",
        "success" if result.ok else "warning",
    )
    return redirect(url_for("auth.verify_registration_otp"))


@auth_bp.route("/registration/change-mobile", methods=["GET", "POST"])
@limiter.limit(_change_limit, methods=["POST"])
def change_registration_mobile():
    user = _registration_user()

    if not user:
        flash("Start registration or sign in to continue your verification.", "info")
        return redirect(url_for("auth.register"))

    if _registration_stage(user) == "complete":
        return _finish_registration()

    if request.method == "GET":
        return _change_page(user, "mobile")

    raw = request.form.get("new_value", "")
    phone, error = normalize_phone(raw)
    holder = _phone_holder(phone) if phone else None

    if not error:
        if phone == user.phone_number:
            error = "That is already the mobile number on this registration."
        elif holder and holder.id != user.id:
            error = "This mobile number is already registered. Please use a different number."

    if error:
        return _change_page(user, "mobile", value=raw.strip(), error=error, status=400)

    user.phone_number = phone
    user.phone_verified_at = None
    clear_otp(user, SMS_PURPOSE)
    db.session.commit()
    record_event(
        "REGISTRATION_CONTACT_CHANGED", category="USER",
        actor_id=user.id, target_id=user.id, remarks="Mobile number changed; verification restarted",
    )

    if user.email_verified_at:
        result = _issue_sms_otp(user)
        flash(
            "Mobile number updated. Enter the code sent to your new number."
            if result.accepted else
            "Mobile number updated. The code could not be sent yet. Use Resend code.",
            "success" if result.accepted else "warning",
        )
        return redirect(url_for("auth.verify_mobile"))

    flash("Mobile number updated. It will be verified after your email.", "success")
    return redirect(url_for("auth.verify_registration_otp"))


@auth_bp.route("/dev/sms-outbox")
def dev_sms_outbox():
    """Development only: test SMS messages (including codes) captured by the mock provider."""
    if (
        not sms_service.is_development()
        or current_app.config.get("SMS_PROVIDER") != "mock"
        or request.remote_addr not in ("127.0.0.1", "::1")
    ):
        abort(404)

    return render_template("dev_sms_outbox.html", messages=sms_service.read_dev_outbox())
