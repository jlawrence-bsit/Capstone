
"""Application factory and entry point.

Run locally: flask run (or) python app.py
"""

import os
import re
import logging
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import click
from flask import Flask, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import LoginManager, current_user, login_required, logout_user
from flask_wtf.csrf import CSRFError, CSRFProtect
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import joinedload

from account import account_bp
from account.mobile_app import mobile_bp
from users.admin import admin_bp
from users.super_admin import superadmin_bp
from auth import auth_bp
from auth.authentication import clear_remember_cookie, ensure_super_admin, home_for
from auth.temp_accounts import ensure_temp_accounts  # TEMPORARY: remove before deployment
from config import DEFAULT_SYSTEM_NAME, Config
from database.connection import db, migrate
from database.models import (
    User,
    ProgramEvent,
    ProcurementActivity,
    ProcurementActivityDepartment,
    ProcurementNotificationSetting,
    ProcurementProposal,
    Notification,
)
from services.shared.audit import record_event, register_request_audit
from services.shared.formatting import duration, filesize
from services.shared.neat_text import neat
from services.shared import activity_text, appearance_images, archive, date_filters, document_preview, listing, transfer_history
from services.lab_custodian import asset_imports, it_assets, transfer_proof
from services.shared import notification_popups
from services.super_admin import auto_backup, error_log, performance
from services.shared import module_access, system_controls, user_sessions
from services.shared.notification_service import as_utc, unread_count
from services.procurement_officer.event_reminders import process_reminders, start_background_reminders
from services.shared import positions as positions_service
from services.shared.positions import ensure_default_positions, position_color
from services.shared.system_settings import system_settings
from extensions import limiter
from users.procurement_officer import procurement_bp
from users.property_manager.delivery_acquisition import MAX_UPLOAD_REQUEST_BYTES
from users.procurement_officer.event_schedule import MAX_DOCUMENT_BYTES, MAX_FILES_PER_UPLOAD
from users.property_manager import property_bp
from users.shared.records_blueprint import records_bp
# These four add their pages to records_bp, so they are imported, in this order, before it is registered.
import users.shared.officer_records  # noqa: F401
import users.lab_custodian.it_assets  # noqa: F401
import users.lab_custodian.laboratories  # noqa: F401
import users.lab_custodian.asset_maintenance  # noqa: F401
import users.lab_custodian.equipment_disposal  # noqa: F401
import users.lab_custodian.equipment_transfers  # noqa: F401
import users.lab_custodian.inventory_report  # noqa: F401
from services.shared import email_service


csrf = CSRFProtect()

# Largest request accepted by the pages that take bigger files, with 1 MB for the rest of the form.
LARGE_UPLOADS = {
    "procurement.upload_event_documents": MAX_FILES_PER_UPLOAD * MAX_DOCUMENT_BYTES + 1024 * 1024,
    "procurement.read_proposal_numbers": MAX_FILES_PER_UPLOAD * MAX_DOCUMENT_BYTES + 1024 * 1024,
    "property.new_delivery": MAX_UPLOAD_REQUEST_BYTES,
    "property.upload_delivery_document": MAX_UPLOAD_REQUEST_BYTES,
    "property.record_acquisition": MAX_UPLOAD_REQUEST_BYTES,
    "property.check_document": MAX_UPLOAD_REQUEST_BYTES,
    "superadmin.upload_backup": 512 * 1024 * 1024,
    "records.transfer_equipment": transfer_proof.MAX_REQUEST_BYTES,
    "records.add_transfer_proof": transfer_proof.MAX_REQUEST_BYTES,
    "records.import_it_assets": asset_imports.MAX_FILE_BYTES + 1024 * 1024,
    "property.import_records": asset_imports.MAX_FILE_BYTES + 1024 * 1024,
}
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.session_protection = "strong"

REQUIRED_TABLES = (
    "users", "user_authentication", "user_account_status", "user_otp_records",
    "user_appointment_certificates", "terms_and_conditions", "admin_activity_logs",
    "system_color", "departments", "shared_documents", "program_events",
    "procurement_activities", "procurement_activity_departments",
    "procurement_activity_history", "procurement_proposals",
    "procurement_proposal_versions", "procurement_proposal_reviews",
    "procurement_proposal_forwardings", "approved_aip", "supplemental_aip",
    "aip_activities", "procurement_proposal_aip_allocations", "notifications",
    "procurement_notification_settings", "registration_positions",
    "procurement_event_notification_schedules", "procurement_event_documents",
    "procurement_offices", "procurement_proposal_tracking",
    "delivery_items", "delivery_records", "delivery_transactions", "delivery_po_files",
    "delivery_acquisitions", "delivery_documents", "delivery_received_rows",
    "maintenance_schedules", "asset_maintenance", "maintenance_records",
)

MANILA_TZ = ZoneInfo("Asia/Manila")
UTC_TZ = ZoneInfo("UTC")

DEFAULT_THEME = {
    "primary_color": "#1010CA",
    "secondary_color": "#D61616",
    "background_image_path": None,
    "logo_image_path": None,
    "theme_mode": "system",
    "system_name": None,
}

MAX_EMAIL_ATTEMPTS = 5

RETRY_DELAYS_MINUTES = (
    5,
    30,
    120,
    720,
)


def get_system_theme():
    """Retrieve the currently saved global appearance settings."""
    settings = system_settings()

    if not settings:
        return DEFAULT_THEME.copy()

    return {
        "primary_color": settings.primary_color,
        "secondary_color": settings.secondary_color,
        "background_image_path": appearance_images.shown(appearance_images.BACKGROUND, settings.background_image_path),
        "logo_image_path": appearance_images.shown(appearance_images.LOGO, settings.logo_image_path),
        "theme_mode": settings.theme_mode,
        "system_name": settings.system_name,
    }


def verify_database(app: Flask) -> None:
    """Verify PostgreSQL connectivity and required tables."""
    url = make_url(app.config["SQLALCHEMY_DATABASE_URI"])

    if not url.drivername.startswith("postgresql"):
        raise RuntimeError(
            "DATABASE_URL must be a PostgreSQL URL "
            "(postgresql://user:password@localhost:5432/PropertyManagementDatabase). "
            "Other databases, including SQLite, are not supported."
        )

    target = f"{url.host or 'localhost'}:{url.port or 5432}/{url.database}"

    try:
        with db.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        detail = (
            str(exc.orig).strip().splitlines()[0]
            if exc.orig
            else "connection failed"
        )
        raise RuntimeError(
            f"DATABASE CONNECTION ERROR: cannot connect to PostgreSQL at {target}.\n"
            f"Reason: {detail}\n"
            "Check that the PostgreSQL service is running, the database exists "
            "in pgAdmin 4, and DATABASE_URL in .env has the correct credentials."
        ) from None

    existing = set(inspect(db.engine).get_table_names())
    missing = [table for table in REQUIRED_TABLES if table not in existing]

    if missing:
        raise RuntimeError(
            f"DATABASE SETUP ERROR: table(s) missing in {target}: "
            f"{', '.join(missing)}.\n"
            "Open pgAdmin 4 > Query Tool and execute schema.sql (new database) or "
            "the scripts in migrations/manual in numbered order (existing database)."
        )

    REQUIRED_COLUMNS = {
        "system_color": {"background_image_path", "logo_image_path", "theme_mode", "updated_by", "system_name"},
        "user_account_status": {"status_reason"},
        "users": {"account_role", "username"},
        "admin_activity_logs": {"category", "ip_address"},
        "procurement_proposals": {"event_id", "office_id", "tracked_at", "event_document_id", "proposal_code", "is_deleted", "deleted_with_event", "purged_at"},
        "procurement_event_documents": {"proposal_number"},
        "program_events": {"event_code", "is_deleted", "purged_at"},
        "notifications": {"is_deleted"},
        "user_otp_records": {"otp_target"},
        "delivery_records": {"delivery_code", "po_file_name", "po_stored_name", "po_file_size", "is_deleted", "deleted_at", "deleted_by_name",
                             "notice_fields", "notice_text", "acquisition_status", "item_columns"},
        "delivery_acquisitions": {"item_columns"},
        "laboratories": {"station_columns", "building"},
        "lab_stations": {"details"},
        "delivery_items": {"record_id", "delivered_quantity", "unit_cost", "aip_reference_number", "expense_class",
                           "item_no", "details", "source_cells", "needs_review"},
        "delivery_transactions": {"reverses_id", "reference_number", "acquisition_id"},
    }
    inspector = inspect(db.engine)

    for table_name, expected in REQUIRED_COLUMNS.items():
        present = {column["name"] for column in inspector.get_columns(table_name)}
        absent = expected - present

        if absent:
            raise RuntimeError(
                f"DATABASE SCHEMA MISMATCH: {table_name} is missing column(s): "
                + ", ".join(sorted(absent))
                + ". Run the scripts in migrations/manual in numbered order (01_ to the last) in pgAdmin 4 > Query Tool "
                "(existing database), or recreate the database from the supplied schema.sql."
            )


def get_deadline_date(deadline):
    """Convert a deadline to its Manila calendar date."""
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=MANILA_TZ)
    else:
        deadline = deadline.astimezone(MANILA_TZ)

    return deadline.date()


def get_reminder_recipients(assignment, setting=None):
    """Get the Event Head and configured Procurement Officer recipients."""
    recipients = set()

    event_head_email = (assignment.event_head_email or "").strip().lower()

    if event_head_email:
        recipients.add(event_head_email)

    if setting and setting.notify_procurement_officer:
        for email in setting.procurement_officer_emails or []:
            normalized = (email or "").strip().lower()

            if normalized:
                recipients.add(normalized)

    return sorted(recipients)


def get_retry_delay(attempt_count):
    """Return the retry delay for the next email attempt."""
    index = min(
        max(attempt_count - 1, 0),
        len(RETRY_DELAYS_MINUTES) - 1
    )

    return RETRY_DELAYS_MINUTES[index]


def get_notification_deduplication_key(
    assignment,
    recipient,
    trigger,
    deadline_date,
):
    """Build a unique key for one recipient and reminder occurrence."""
    return (
        f"PROCUREMENT:{assignment.activity_department_id}:"
        f"{recipient}:{trigger}:{deadline_date.isoformat()}"
    )


def get_assignment_reminder_days(activity, setting):
    """Return only the reminder intervals explicitly saved in the settings."""
    if not setting:
        return []

    return sorted(
        {
            int(day)
            for day in (setting.reminder_days_before or [])
            if day is not None and int(day) > 0
        },
        reverse=True,
    )


def send_activity_reminder(
    activity,
    event,
    assignment,
    recipient,
    days_remaining,
):
    """Send and record one reminder for one recipient."""
    now = datetime.now(UTC_TZ)
    deadline_date = get_deadline_date(activity.submission_deadline)

    trigger = f"PROCUREMENT_DEADLINE_REMINDER_{days_remaining}"

    deduplication_key = get_notification_deduplication_key(
        assignment=assignment,
        recipient=recipient,
        trigger=trigger,
        deadline_date=deadline_date,
    )

    notification = Notification.query.filter_by(
        deduplication_key=deduplication_key
    ).first()

    if notification and notification.delivery_status == "SENT":
        return "skipped"

    if notification:
        if notification.attempt_count >= MAX_EMAIL_ATTEMPTS:
            return "skipped"

        if (
            notification.next_attempt_at
            and notification.next_attempt_at > now
        ):
            return "skipped"

    else:
        notification = Notification(
            channel="EMAIL",
            event_trigger=trigger,
            reference_type="PROCUREMENT_ACTIVITY",
            reference_id=activity.activity_id,
            recipient_email=recipient,
            title=f"Procurement deadline: {activity.activity_title}",
            message=(
                f"Reminder for {event.event_title}: "
                f"{activity.activity_title}"
            ),
            delivery_status="PENDING",
            scheduled_for=now,
            attempt_count=0,
            deduplication_key=deduplication_key,
        )
        db.session.add(notification)

    notification.delivery_status = "PENDING"
    notification.last_attempt_at = now
    notification.attempt_count = (notification.attempt_count or 0) + 1

    db.session.commit()

    try:
        result = email_service.send_procurement_deadline_reminder_email(
            recipient_email=recipient,
            event_title=event.event_title,
            activity_title=activity.activity_title,
            deadline=activity.submission_deadline,
            days_before=days_remaining,
        )

    except Exception as exc:
        logging.getLogger(__name__).exception(
            "Email service raised an exception for notification %s.",
            notification.notification_id,
        )

        result_ok = False
        result_message = str(exc)
        provider_message_id = None

    else:
        result_ok = bool(result.ok)
        result_message = result.message
        provider_message_id = getattr(result, "email_id", None)

    if result_ok:
        notification.delivery_status = "SENT"
        notification.sent_at = datetime.now(UTC_TZ)
        notification.next_attempt_at = None
        notification.error_message = None
        notification.provider_message_id = provider_message_id

        db.session.commit()
        return "sent"

    notification.delivery_status = "FAILED"
    notification.sent_at = None
    notification.error_message = (
        str(result_message or "Email delivery failed.")[:5000]
    )

    if notification.attempt_count < MAX_EMAIL_ATTEMPTS:
        retry_minutes = get_retry_delay(notification.attempt_count)
        notification.next_attempt_at = (
            datetime.now(UTC_TZ) + timedelta(minutes=retry_minutes)
        )
    else:
        notification.next_attempt_at = None

    db.session.commit()
    return "failed"


def process_due_procurement_retries(app):
    """Retry failed reminders when their scheduled retry time arrives."""
    now = datetime.now(UTC_TZ)
    today = datetime.now(MANILA_TZ).date()

    due_notifications = (
        Notification.query
        .filter(
            Notification.channel == "EMAIL",
            Notification.delivery_status == "FAILED",
            Notification.next_attempt_at.isnot(None),
            Notification.next_attempt_at <= now,
            Notification.attempt_count < MAX_EMAIL_ATTEMPTS,
            Notification.event_trigger.like(
                "PROCUREMENT_DEADLINE_REMINDER_%"
            ),
        )
        .order_by(Notification.next_attempt_at.asc())
        .all()
    )

    results = {
        "sent": 0,
        "failed": 0,
        "skipped": 0,
    }

    for notification in due_notifications:
        try:
            key_parts = (notification.deduplication_key or "").split(":", 4)

            if len(key_parts) != 5 or key_parts[0] != "PROCUREMENT":
                results["skipped"] += 1
                continue

            assignment_id = int(key_parts[1])
            recipient = key_parts[2].strip().lower()
            original_deadline_date = datetime.strptime(
                key_parts[4],
                "%Y-%m-%d",
            ).date()

            days_remaining = int(
                notification.event_trigger.rsplit("_", 1)[-1]
            )

            assignment = db.session.get(
                ProcurementActivityDepartment,
                assignment_id,
            )

            if not assignment:
                results["skipped"] += 1
                continue

            activity = db.session.get(
                ProcurementActivity,
                assignment.activity_id,
            )

            if (
                not activity
                or not activity.submission_deadline
                or activity.activity_status in ("COMPLETED", "CANCELLED")
            ):
                results["skipped"] += 1
                continue

            event = db.session.get(
                ProgramEvent,
                activity.event_id,
            )

            if not event or event.is_deleted:
                results["skipped"] += 1
                continue

            if not assignment.proposal_required:
                results["skipped"] += 1
                continue

            if get_deadline_date(
                activity.submission_deadline
            ) != original_deadline_date:
                results["skipped"] += 1
                continue

            proposal = ProcurementProposal.query.filter_by(
                activity_department_id=assignment_id,
            ).first()

            if not proposal or proposal.proposal_status != "PENDING":
                results["skipped"] += 1
                continue

            setting = ProcurementNotificationSetting.query.filter_by(
                activity_department_id=assignment_id,
            ).first()

            if (
                not setting
                or not setting.email_notifications_enabled
                or not setting.deadline_reminders_enabled
            ):
                results["skipped"] += 1
                continue

            configured_days = get_assignment_reminder_days(
                activity,
                setting,
            )

            if days_remaining not in configured_days:
                results["skipped"] += 1
                continue

            if recipient not in get_reminder_recipients(
                assignment,
                setting,
            ):
                results["skipped"] += 1
                continue

            result = send_activity_reminder(
                activity=activity,
                event=event,
                assignment=assignment,
                recipient=recipient,
                days_remaining=days_remaining,
            )

            if result == "sent":
                results["sent"] += 1
            elif result == "failed":
                results["failed"] += 1
            else:
                results["skipped"] += 1

        except Exception:
            db.session.rollback()
            results["failed"] += 1

            app.logger.exception(
                "Failed to retry procurement notification %s.",
                notification.notification_id,
            )

    return results


def process_procurement_reminders(app):
    """Process configured upcoming proposal deadline reminders."""
    today = datetime.now(MANILA_TZ).date()

    assignments = (
        db.session.query(
            ProcurementActivityDepartment,
            ProcurementActivity,
            ProgramEvent,
        )
        .join(
            ProcurementActivity,
            ProcurementActivityDepartment.activity_id
            == ProcurementActivity.activity_id,
        )
        .join(
            ProgramEvent,
            ProcurementActivity.event_id
            == ProgramEvent.event_id,
        )
        .join(
            ProcurementProposal,
            ProcurementProposal.activity_department_id
            == ProcurementActivityDepartment.activity_department_id,
        )
        .filter(
            ProgramEvent.is_deleted.is_(False),
            ProcurementActivity.submission_deadline.isnot(None),
            ProcurementActivity.activity_status.notin_(
                ["COMPLETED", "CANCELLED"]
            ),
            ProcurementActivityDepartment.proposal_required.is_(True),
            ProcurementProposal.proposal_status == "PENDING",
            ProcurementActivityDepartment.event_head_email.isnot(None),
        )
        .all()
    )

    retry_results = process_due_procurement_retries(app)

    sent_count = retry_results["sent"]
    failed_count = retry_results["failed"]
    skipped_count = retry_results["skipped"]

    for assignment, activity, event in assignments:
        try:
            setting = ProcurementNotificationSetting.query.filter_by(
                activity_department_id=assignment.activity_department_id
            ).first()

            if (
                not setting
                or not setting.email_notifications_enabled
                or not setting.deadline_reminders_enabled
            ):
                skipped_count += 1
                continue

            reminder_days = get_assignment_reminder_days(
                activity,
                setting,
            )

            if not reminder_days:
                skipped_count += 1
                continue

            deadline_date = get_deadline_date(
                activity.submission_deadline
            )

            days_remaining = (deadline_date - today).days

            if days_remaining < 0 or days_remaining not in reminder_days:
                continue

            recipients = get_reminder_recipients(
                assignment,
                setting,
            )

            if not recipients:
                app.logger.warning(
                    "No valid notification recipients configured for "
                    "activity department assignment %s.",
                    assignment.activity_department_id,
                )
                skipped_count += 1
                continue

            for recipient in recipients:
                try:
                    result = send_activity_reminder(
                        activity=activity,
                        event=event,
                        assignment=assignment,
                        recipient=recipient,
                        days_remaining=days_remaining,
                    )

                    if result == "sent":
                        sent_count += 1
                    elif result == "failed":
                        failed_count += 1
                    else:
                        skipped_count += 1

                except Exception:
                    db.session.rollback()
                    failed_count += 1

                    app.logger.exception(
                        "Failed to process reminder for activity %s "
                        "and recipient %s.",
                        activity.activity_id,
                        recipient,
                    )

        except Exception:
            db.session.rollback()
            failed_count += 1

            app.logger.exception(
                "Failed to process activity department assignment %s.",
                assignment.activity_department_id,
            )

    return {
        "sent": sent_count,
        "failed": failed_count,
        "skipped": skipped_count,
    }


def create_app(config_class=Config) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_class)

    logging.basicConfig(level=logging.INFO)
    error_log.install(app)

    secret = app.config.get("SECRET_KEY") or ""

    if len(secret) < 32 or "replace_with" in secret.lower():
        raise RuntimeError(
            "SECRET_KEY must be a newly generated random value "
            "of at least 32 characters. Update .env."
        )

    otp_pepper = app.config.get("OTP_PEPPER") or ""

    if otp_pepper and (
        len(otp_pepper) < 32 or "replace_with" in otp_pepper.lower()
    ):
        raise RuntimeError(
            "OTP_PEPPER must be a separate random value of at least "
            "32 characters, or left blank to derive from SECRET_KEY."
        )

    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        raise RuntimeError(
            "DATABASE_URL is missing. Copy .env.example to .env and set it."
        )

    app.config.setdefault("MAX_CONTENT_LENGTH", 5 * 1024 * 1024)

    @app.before_request
    def _allow_larger_uploads():
        """MAX_CONTENT_LENGTH covers the whole request and is too small for these pages. Must be registered before
        CSRFProtect, which reads the form. Only signed-in users get the larger limit."""
        limit = LARGE_UPLOADS.get(request.endpoint)
        if limit and request.method == "POST" and current_user.is_authenticated:
            request.max_content_length = limit
            request.max_form_parts = 2000  # a full delivery form: 100 items and 100 deliveries

    @app.before_request
    def _start_timer():
        g.started = time.perf_counter()

    @app.after_request
    def _measure(response):
        if request.endpoint and request.endpoint != "static" and request.endpoint not in user_sessions.BACKGROUND and "started" in g:
            performance.record(str(request.url_rule), (time.perf_counter() - g.started) * 1000, response.status_code >= 500)
        return response

    @app.before_request
    def _check_session():
        """Active Sessions: this browser may have been signed out from there, or left alone for too long."""
        if request.endpoint in (None, "static", "auth.logout") or not current_user.is_authenticated:
            return None
        try:
            why = user_sessions.check(current_user.id)
        except Exception:  # noqa: BLE001 - the list of sessions must not keep people out
            app.logger.exception("The session could not be checked")
            return None
        if why is None:
            return None
        logout_user()
        session.clear()
        clear_remember_cookie()
        flash("You were signed out because there was no activity for a while." if why == "idle" else
              "Your session was ended by the administrator. Please sign in again.", "warning")
        if request.endpoint in user_sessions.BACKGROUND:  # the reason waits for the sign-in page
            return jsonify(signed_out=True), 401
        return redirect(url_for("auth.login"))

    def _mobile_access():
        closed = system_controls.get("maintenance")
        if system_controls.is_blocked(request.remote_addr):
            return jsonify(error="Access from your network has been blocked for security reasons. Please contact the system administrator."), 403
        if closed:
            return jsonify(error=closed.get("message") or "The system is temporarily unavailable. Please try again later."), 503
        return None

    @app.before_request
    def _system_access():
        """Blocked addresses and maintenance mode (services/shared/system_controls.py). A signed-in Super Administrator always
        gets through, so neither can lock out the person who controls them."""
        if request.endpoint == "static":
            return None
        if request.blueprint == "mobile":  # the mobile app has no cookie, so nobody is signed in here, and it needs the message alone
            return _mobile_access()
        blocked = system_controls.is_blocked(request.remote_addr)
        closed = system_controls.get("maintenance")
        if not blocked and not closed or current_user.is_authenticated and current_user.is_super_admin:
            return None
        if blocked:
            return render_template("shared/system_notice.html", title="Access blocked", message=(
                "Access from your network has been blocked for security reasons. "
                "Please contact the system administrator.")), 403
        if request.endpoint in ("auth.login", "auth.logout", "system_theme_api"):
            return None
        page = render_template("shared/system_notice.html", title="System under maintenance", retry=True, message=(
            closed.get("message") or "The system is temporarily unavailable. Please try again later."))
        return page, 503, {"Retry-After": "300", "Cache-Control": "no-store"}

    @app.before_request
    def _module_access():
        """Module Access: a part of the system can be closed, or shown without saving anything."""
        if request.endpoint == "static":  # stylesheets, scripts and images are no module: no need to ask who is signed in
            return None
        module = module_access.module_of(request.path, (getattr(current_user, "position", "") or "").strip())
        if module is None or current_user.is_authenticated and current_user.is_super_admin:
            return None
        state, message = module_access.state(module)
        name = module_access.MODULES[module][0]
        if state == module_access.CLOSED:
            return render_template("shared/system_notice.html", title=f"{name} is closed", retry=True, message=(
                message or "This part of the system is not available right now. Please try again later.")), 503, {"Cache-Control": "no-store"}
        if state == module_access.VIEW:
            g.module_notice = f"{name} is view only right now. " + (message or "Changes cannot be saved.")
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                if request.headers.get("Sec-Fetch-Dest", "document") != "document":
                    return jsonify(ok=False, error=g.module_notice, message=g.module_notice), 423
                flash("Nothing was saved. " + g.module_notice, "warning")
                return redirect(home_for(current_user) if current_user.is_authenticated else url_for("auth.login"))
        return None

    @app.get("/api/still-here")
    @login_required
    def still_here():
        """Asked while someone is typing in a form, so a long entry does not count as being away."""
        return jsonify(ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    login_manager.init_app(app)
    limiter.init_app(app)


    register_request_audit(app)

    @app.before_request
    def _start_event_reminder_sender():
        # Started by the first web request (not at import) so CLI commands such as "flask db upgrade" never run it.
        start_background_reminders(app)
        auto_backup.start(app)

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(superadmin_bp)
    app.register_blueprint(procurement_bp)
    app.register_blueprint(property_bp)
    app.register_blueprint(records_bp)
    app.register_blueprint(account_bp)
    app.register_blueprint(mobile_bp)
    csrf.exempt(mobile_bp)  # it reads no cookie: each request carries the token of the app

    @app.url_defaults
    def _static_cache_bust(endpoint, values):
        """Add ?v=<file modified time> to static URLs so browsers fetch a CSS/JS file again as soon as it changes."""
        if endpoint == "static" and "filename" in values and "v" not in values:
            try:
                values["v"] = int(os.path.getmtime(os.path.join(app.static_folder, values["filename"])))
            except OSError:
                pass

    @login_manager.user_loader
    def load_user(user_id):
        # The account, its status and its password record in one question to the database: asked on every page.
        user = db.session.get(User, int(user_id), options=(
            joinedload(User.account_status_record), joinedload(User.authentication_record)))

        if not user or not user.is_approved:
            return None

        # A session ends when the account status changes after it was created, so a
        # suspended or deactivated account cannot resume an old session once reactivated.
        record = user.account_status_record
        signed_in_at = session.get("signed_in_at")

        if system_controls.session_ended(signed_in_at):  # "Sign Out Everyone"
            return None

        if record and record.updated_at and signed_in_at:
            if as_utc(record.updated_at).timestamp() > signed_in_at + 1:
                return None

        # Changing the password signs out every other device.
        if signed_in_at and user.password_changed_at:
            if as_utc(user.password_changed_at).timestamp() > signed_in_at + 1:
                return None

        return user

    @app.template_filter("plain_name")
    def plain_name(value):
        """"it_assets" as "IT assets", and "/my/laboratories/<int:id>/edit" as "Laboratories / Record / Edit"."""
        if value.startswith("/"):
            parts = [re.sub(r"<.*>", "record", part) for part in value.strip("/").split("/") if part != "my"]
            return " / ".join(plain_name(part.replace("-", "_")) for part in parts) or "Home"
        words = " ".join({"it": "IT", "aip": "AIP", "po": "PO", "otp": "OTP", "api": "API"}.get(word, word) for word in value.split("_"))
        return words[:1].upper() + words[1:]

    @app.template_filter("hour_label")
    def hour_label(value):
        """5 PM, in Philippine time."""
        return value.astimezone(MANILA_TZ).strftime("%I %p").lstrip("0")

    @app.context_processor
    def inject_password_rules():
        policy = system_controls.get("policy")
        return {"password_min": policy["password_length"], "password_symbol": policy["password_symbol"]}

    @app.context_processor
    def inject_system_theme():
        """Expose saved appearance settings to every rendered template."""
        try:
            return {"system_theme": get_system_theme()}
        except Exception:
            db.session.rollback()
            app.logger.warning(
                "System appearance settings unavailable; using defaults."
            )
            return {"system_theme": DEFAULT_THEME.copy()}

    @app.get("/api/system-theme")
    @login_required
    def system_theme_api():
        """Return the latest saved appearance settings."""
        try:
            theme = dict(get_system_theme())
            own_color = positions_service.page_primary(current_user)
            if own_color:
                theme["primary_color"] = own_color  # a position's pages follow that position's colour
            response = jsonify(theme)
            response.headers["Cache-Control"] = (
                "no-store, no-cache, must-revalidate"
            )
            response.headers["Pragma"] = "no-cache"
            return response

        except Exception:
            db.session.rollback()
            app.logger.exception(
                "Unable to retrieve the current system appearance."
            )

            return jsonify({
                "error": "Unable to retrieve system appearance settings."
            }), 500

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")

        # A static file asked for by its version (?v=, _static_cache_bust) never changes: the browser keeps it, so the
        # next page opens without asking again for every stylesheet and script.
        if request.endpoint == "static" and request.args.get("v") and resp.status_code in (200, 304):
            resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"

        if (
            "Cache-Control" not in resp.headers
            and resp.mimetype == "text/html"
        ):
            resp.headers["Cache-Control"] = "no-store"

        return resp

    app.jinja_env.globals["position_color"] = position_color
    app.jinja_env.filters["neat"] = neat  # and their values
    app.jinja_env.filters["heading"] = it_assets.tidy_heading  # the column names of imported files, one style on every page
    app.jinja_env.globals["can_preview"] = document_preview.can_preview  # m.file_attrs in macros.html
    app.jinja_env.globals["role_name"] = positions_service.role_name

    def range_date_label(value):
        """2026-01-15 -> "Jan 15, 2026" (as static/js/date_range.js writes it); "" for an empty or bad value."""
        try:
            parsed = date.fromisoformat(str(value or "")[:10])
        except ValueError:
            return ""
        return f"{parsed:%b} {parsed.day}, {parsed.year}"

    app.jinja_env.globals["range_date_label"] = range_date_label
    app.jinja_env.globals.update(rows_per_page=listing.ROWS_PER_PAGE, page_sizes=listing.PAGE_SIZES,
                                 chosen_rows=listing.chosen_rows, rows_cookie=listing.rows_cookie)
    app.jinja_env.globals["past_presets"] = date_filters.past_presets
    app.jinja_env.globals["today_iso"] = lambda: date_filters.today().isoformat()
    # A record opened from a notification's details page: its Back returns to that message.
    from services.shared import filtering
    from services.shared.notification_view import notice_back
    app.jinja_env.globals["notice_back"] = notice_back
    app.jinja_env.filters["filesize"] = filesize
    app.jinja_env.filters["picks"] = filtering.picks  # the choices a filter has in use, one by one
    app.jinja_env.filters["filter_numbers"] = filtering.numbers  # the counts of a filter bar (macros.html, filter_counts)
    from services.lab_custodian.laboratories import life_text as lab_life_text, pc_name
    app.jinja_env.filters["pc_name"] = pc_name
    app.jinja_env.filters["lab_life"] = lab_life_text  # a laboratory item's serviceable life, Beyond Serviceable Life once passed
    # Activity Logs: readable details and one date format (Philippine time) everywhere. Presentation only.
    app.jinja_env.globals["activity_details"] = activity_text.describe_entry
    app.jinja_env.filters["page_name"] = transfer_history.page_name
    app.jinja_env.filters["proposal_label"] = activity_text.proposal_label  # older notifications say PROP NO.
    app.jinja_env.filters["log_date"] = activity_text.short_date
    app.jinja_env.filters["log_time"] = activity_text.short_time
    app.jinja_env.filters["log_datetime"] = activity_text.timestamp
    app.jinja_env.filters["log_day"] = activity_text.day_heading
    app.jinja_env.filters["log_when"] = activity_text.short_when
    app.jinja_env.filters["display_datetime"] = activity_text.friendly_datetime
    app.jinja_env.filters["duration"] = duration

    # Operational roles with a Notifications page (users/procurement_officer/activity_and_notifications.py, users/shared/officer_records.py).
    NOTIFIED_POSITIONS = ("Procurement Officer", "Supply and Property Officer", "Laboratory Custodian")

    @app.context_processor
    def inject_globals():
        name = DEFAULT_SYSTEM_NAME
        unread = None

        try:
            name = (get_system_theme().get("system_name") or "").strip() or DEFAULT_SYSTEM_NAME

            if current_user.is_authenticated and (
                current_user.is_admin
                or current_user.is_super_admin
                or (current_user.position or "").strip() in NOTIFIED_POSITIONS
            ):
                unread = unread_count(current_user.id)
        except Exception:
            db.session.rollback()

        # Views shared by the Administrator and Super Administrator panels render in whichever one served them.
        namespace = request.blueprint or "admin"

        theme_primary = None
        try:
            theme_primary = positions_service.page_primary(current_user)
        except Exception:
            db.session.rollback()

        return {
            "app_name": name,
            "page_primary": theme_primary,
            "admin_unread_notifications": unread,
            # Pop-up notifications (static/js/notification_popup.js), for the roles that have notifications.
            "notice": notification_popups.settings(current_user) if unread is not None else None,
            "ns": namespace,
            "base_template": "super_admin/base.html" if namespace == "superadmin" else "admin/base.html",
        }

    @app.errorhandler(403)
    def forbidden(_):
        if current_user.is_authenticated:
            record_event(
                "ACCESS_DENIED",
                category="SECURITY",
                actor_id=current_user.id,
                remarks=f"{request.method} {request.path}"[:200],
            )

        return render_template(
            "shared/error.html",
            code=403,
            title="Access denied",
            message="You do not have permission to view this page."
        ), 403

    @app.errorhandler(404)
    def not_found(_):
        return render_template(
            "shared/error.html",
            code=404,
            title="Page not found",
            message="The page you requested does not exist."
        ), 404

    @app.errorhandler(413)
    def too_large(_):
        """Back to the form the file was sent from, with the reason in a message; the error page otherwise."""
        limit = max(1, (request.max_content_length or 0) // (1024 * 1024))
        message = f"The upload is too large. This page accepts up to {limit} MB at a time."
        came_from = urlsplit(request.referrer or "")
        if (current_user.is_authenticated and came_from.netloc == request.host
                and "text/html" in request.headers.get("Accept", "")):
            path = "/" + came_from.path.lstrip("/")
            if app.create_url_adapter(request).test(path, "GET"):
                flash(message, "error")
                return redirect(path + (f"?{came_from.query}" if came_from.query else ""), 303)
        return render_template("shared/error.html", code=413, title="File too large", message=message), 413

    @app.errorhandler(CSRFError)
    def csrf_error(_):
        return render_template(
            "shared/error.html",
            code=400,
            title="Session expired",
            message=(
                "Your form session expired. Go back, refresh the page "
                "and try again."
            )
        ), 400

    @app.errorhandler(500)
    def server_error(_):
        return render_template(
            "shared/error.html",
            code=500,
            title="Something went wrong",
            message="An unexpected error occurred."
        ), 500

    @app.errorhandler(OperationalError)
    def database_down(_):
        db.session.rollback()
        app.logger.error("Database connection lost", exc_info=True)

        return render_template(
            "shared/error.html",
            code=503,
            title="Database unavailable",
            message=(
                "The system cannot reach its PostgreSQL database right now. "
                "Please contact the administrator."
            )
        ), 503

    with app.app_context():
        verify_database(app)

        user_columns = {
            column["name"]
            for column in inspect(db.engine).get_columns("users")
        }

        if "first_name" in user_columns:
            ensure_super_admin(app)
            ensure_default_positions()
            ensure_temp_accounts(app)  # TEMPORARY: remove before deployment
            archive.erase_leftovers()
        else:
            app.logger.warning(
                "Legacy authentication schema detected. "
                "Run the documented Alembic upgrade before using the application."
            )

    @app.cli.command("seed-super-admin")
    def seed_super_admin_command():
        """Create the Super Administrator from SUPER_ADMIN_* if none exists (idempotent)."""
        ensure_super_admin(app)
        click.echo("Super Administrator check complete.")

    @app.cli.command("system-unlock")
    def system_unlock_command():
        """Turn off maintenance mode, open every module and unlock addresses and accounts, when nobody can sign in to do it."""
        system_controls.put("maintenance", None)
        for key in ("blocked", "locked", "modules"):
            system_controls.put(key, {})
        click.echo("Maintenance mode is off, every module is open, and no address or account is locked.")

    @app.cli.command("add-older-imports")
    @click.option("--list", "only_list", is_flag=True, help="Only show what would be added.")
    def add_older_imports_command(only_list):
        """Add the Laboratory Custodian's files imported before Import & Export History was there (adds nothing twice)."""
        from services.lab_custodian import older_imports
        found = older_imports.missing()
        for item in found:
            kept = item["file"] is not None and item["file"].is_file()
            click.echo(f"{item['at']:%Y-%m-%d %H:%M}  {item['page']}  {item['name']}  "
                       f"{item['added']} added, {item['updated']} updated  {'file kept' if kept else 'no file'}")
        if only_list:
            click.echo(f"{len(found)} older imports to add. Nothing was saved.")
        else:
            click.echo(f"{len(found)} older imports added, {older_imports.add(found)} with their file.")

    @app.cli.command("check-db")
    def check_db_command():
        """Test the PostgreSQL connection and required tables."""
        verify_database(app)
        click.echo("PostgreSQL connection OK. Required tables found.")

    @app.cli.command("create-event-reminders")
    def create_event_reminders_command():
        """Create due on-screen reminders and notifications (run from cron, e.g. every 15 minutes)."""
        try:
            click.echo(f"On-screen reminders created: {process_reminders()}")
        except Exception:
            db.session.rollback()
            app.logger.exception("Event reminder processing failed.")
            raise click.ClickException("Event reminder processing failed. Check the application logs.")

    @app.cli.command("send-procurement-reminders")
    def send_procurement_reminders_command():
        """Send configured procurement deadline reminders and due retries (email), then the on-screen reminders."""
        try:
            results = process_procurement_reminders(app)

            click.echo(
                "Procurement reminder processing complete. "
                f"Sent: {results['sent']}, "
                f"Failed: {results['failed']}, "
                f"Skipped: {results['skipped']}"
            )

            try:
                click.echo(f"On-screen reminders created: {process_reminders()}")
            except Exception:
                db.session.rollback()
                app.logger.exception("Event reminder processing failed.")
                click.echo("Event reminder processing failed. Check the application logs.")

        except Exception:
            db.session.rollback()
            app.logger.exception(
                "Procurement reminder processing failed."
            )
            raise click.ClickException(
                "Procurement reminder processing failed. "
                "Check the application logs."
            )

    return app


app = create_app()

if __name__ == "__main__":
    # Debug mode exposes an interactive debugger; enable it only explicitly (FLASK_DEBUG=1).
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    # APP_HOST=0.0.0.0 in .env lets phones on the same Wi-Fi reach this computer (mobile_app/README.md); never with the debugger.
    app.run(debug=debug, host=None if debug else os.environ.get("APP_HOST") or None)
