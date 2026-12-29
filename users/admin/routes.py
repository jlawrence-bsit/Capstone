
"""Administrator-only dashboard, user management, registration review workflow, and system settings."""

from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4
import re

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user
from sqlalchemy import and_, false, func, or_
from sqlalchemy.orm import aliased, selectinload

from auth.authentication import admin_required, staff_required, validate_password
from config import (
    DEFAULT_SYSTEM_NAME,
    STATUS_APPROVED,
    STATUS_INACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_SUSPENDED,
)
from services.shared.filtering import count, equals, listed
from services.shared.search import matches
from database.connection import db
from database.models import (
    AdminActivityLog,
    SystemColor,
    RegistrationPosition,
    User,
    UserAccountStatus,
    UserAuthentication,
    utcnow,
)
from services.shared import audit, document_preview, email_service, reports, sms_service
from services.shared import activity_text, appearance_images, date_filters, listing, transfer_history
from services.shared.date_filters import MANILA


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


# Helpers

def _scope_role():
    """Which accounts the viewer manages: the Super Administrator manages Administrators,
    a regular Administrator manages operational users."""
    return "ADMINISTRATOR" if current_user.is_super_admin else "OPERATIONAL"


def _ep(name):
    """Endpoint in the blueprint serving this request (shared views run in both panels)."""
    return f"{request.blueprint}.{name}"


def _registrations():
    query = User.query.filter(User.account_role == _scope_role())

    return query
def _log(action, target, remarks=None, category="ADMIN"):
    audit.log_event(
        action,
        category=category,
        actor_id=current_user.id,
        target_id=target.id if target else None,
        remarks=remarks,
    )


def _parse_date(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _date_string(value):
    parsed = _parse_date(value)
    return parsed.isoformat() if parsed else ""


def _day_bounds(date_from, date_to):
    """The moments a chosen day starts and ends in Philippine time, the time every page shows."""
    start = datetime.strptime(date_from, "%Y-%m-%d").replace(tzinfo=MANILA) if date_from else None
    end = (datetime.strptime(date_to, "%Y-%m-%d").replace(tzinfo=MANILA) + timedelta(days=1)) if date_to else None
    return start, end


# Quick date presets: key -> (label, days back including today)
RANGE_PRESETS = {
    "today": ("Today", 0),
    "7d": ("Last 7 days", 6),
    "30d": ("Last 30 days", 29),
    "90d": ("Last 90 days", 89),
}


def _range_filters(args):
    """Return (range, date_from, date_to). A preset wins over custom dates; custom dates imply 'custom'."""
    chosen = args.get("range", "").strip()
    date_from, date_to = _date_string(args.get("date_from")), _date_string(args.get("date_to"))

    if chosen in RANGE_PRESETS:
        return chosen, "", ""
    if date_from or date_to:
        return "custom", date_from, date_to
    return "", "", ""


def _effective_dates(filters):
    preset = RANGE_PRESETS.get(filters["range"])
    if preset:
        return (date_filters.today() - timedelta(days=preset[1])).isoformat(), ""
    return filters["date_from"], filters["date_to"]


def _range_label(filters):
    if filters["range"] in RANGE_PRESETS:
        return RANGE_PRESETS[filters["range"]][0]
    if filters["range"] == "custom":
        return f"{filters['date_from'] or 'Any'} to {filters['date_to'] or 'Any'}"
    return ""


# The page of each report, for the Import & Export History.
_REPORT_PAGES = {"users": "User Management", "activity-log": "Activity Logs", "activity": "Activity Logs", "my-activity": "Activity Logs",
                 "security-events": "Security Monitoring", "backup-report": "Backup & Recovery"}


def _export_response(fmt, **report):
    """Build the download and record the export in the audit trail."""
    response = reports.build_report(
        fmt,
        generated_by=current_user.email,
        generated_at=utcnow(),
        **report,
    )
    audit.log_event(
        "REPORT_EXPORTED",
        actor_id=current_user.id,
        remarks=f"{report['title']} ({fmt.upper()}), {len(report['rows'])} record(s)",
    )
    db.session.commit()
    return transfer_history.exported(response, _REPORT_PAGES.get(report["stem"], report["title"]), len(report["rows"]),
                                     [pair for pair in report["filters"] if pair[0] != "Sorted by"])


def _verification_gap(user):
    """Which contact detail still blocks review, or None. Accounts with no mobile on file
    (created before mobile numbers were collected) are judged on their email alone."""
    if not user.email_verified_at:
        return "email address"
    if user.phone_number and not user.phone_verified_at:
        return "mobile number"
    return None


def _block_unverified(user):
    gap = _verification_gap(user)

    if gap and user.account_status == STATUS_PENDING:
        flash(
            f"The applicant's {gap} has not been verified yet, so this application cannot be reviewed.",
            "warning",
        )
        return redirect(url_for(_ep("registration_details"), user_id=user.id))

    return None


def _get_user(user_id, manage=False):
    """Load a user in the viewer's scope.

    The Super Administrator manages every account except Super Administrators. A regular
    Administrator manages operational users only; Administrator accounts are out of scope for
    them (404), so only the Super Administrator can act on an account registered as Administrator."""
    user = db.session.get(User, user_id)

    if not user or user.is_super_admin:
        abort(404)

    if not current_user.is_super_admin and (user.is_admin or user.account_role == "ADMINISTRATOR"):
        abort(404)

    return user


# Appearance and background helpers

_THEME_DEFAULTS = {
    "primary_color": "#1010CA",
    "secondary_color": "#D61616",
}

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

MAX_BACKGROUND_SIZE = 5 * 1024 * 1024
MAX_LOGO_SIZE = 5 * 1024 * 1024

BACKGROUND_FOLDER = Path("uploads") / "auth-backgrounds"
LOGO_FOLDER = Path("uploads") / "system-logos"


def _system_color():
    settings = db.session.get(SystemColor, 1)

    if settings is None:
        settings = SystemColor(id=1, **_THEME_DEFAULTS)
        db.session.add(settings)
        db.session.commit()

    return settings


def _background_directory():
    directory = (
        Path(current_app.static_folder) / BACKGROUND_FOLDER
    ).resolve()

    directory.mkdir(parents=True, exist_ok=True)

    return directory


def _logo_directory():
    directory = (
        Path(current_app.static_folder) / LOGO_FOLDER
    ).resolve()

    directory.mkdir(parents=True, exist_ok=True)

    return directory


def _detect_image_extension(data):
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"

    if (
        len(data) >= 12
        and data.startswith(b"RIFF")
        and data[8:12] == b"WEBP"
    ):
        return ".webp"

    return None


def _delete_managed_image(relative_path, folder, directory):
    """Delete an uploaded image only if it lives in the managed folder and has a generated name."""
    if not relative_path:
        return

    if not relative_path.startswith(folder.as_posix() + "/"):
        return

    filename = Path(relative_path).name

    if not re.fullmatch(r"[a-f0-9]{32}\.(jpg|png|webp)", filename):
        return

    target = (directory / filename).resolve()

    if target.parent == directory and target.is_file():
        target.unlink()


def _delete_custom_background(relative_path):
    _delete_managed_image(relative_path, BACKGROUND_FOLDER, _background_directory())


def _delete_custom_logo(relative_path):
    _delete_managed_image(relative_path, LOGO_FOLDER, _logo_directory())


def _save_background_image(upload):
    if not upload or not upload.filename:
        raise ValueError("Please select an image to upload.")

    data = upload.stream.read(MAX_BACKGROUND_SIZE + 1)

    if not data:
        raise ValueError("The selected image is empty.")

    if len(data) > MAX_BACKGROUND_SIZE:
        raise ValueError("The image must not exceed 5 MB.")

    extension = _detect_image_extension(data)

    if not extension:
        raise ValueError(
            "Invalid image. Please upload a valid JPEG, PNG, or WebP image."
        )

    directory = _background_directory()
    filename = f"{uuid4().hex}{extension}"
    target = directory / filename

    target.write_bytes(data)

    relative_path = (
        BACKGROUND_FOLDER / filename
    ).as_posix()

    return target, relative_path


def _save_logo_image(upload):
    if not upload or not upload.filename:
        raise ValueError("Please select a logo image to upload.")

    data = upload.stream.read(MAX_LOGO_SIZE + 1)

    if not data:
        raise ValueError("The selected logo image is empty.")

    if len(data) > MAX_LOGO_SIZE:
        raise ValueError("The logo image must not exceed 5 MB.")

    extension = _detect_image_extension(data)

    if not extension:
        raise ValueError(
            "Invalid logo image. Please upload a valid JPEG, PNG, or WebP image."
        )

    directory = _logo_directory()
    filename = f"{uuid4().hex}{extension}"
    target = directory / filename

    target.write_bytes(data)

    relative_path = (
        LOGO_FOLDER / filename
    ).as_posix()

    return target, relative_path


def _render_appearance(settings):
    return render_template(
        "admin/appearance.html",
        nav="settings",
        settings=settings,
        system_name=settings.system_name or "",
        default_system_name=DEFAULT_SYSTEM_NAME,
    )


@admin_bp.before_request
def _administrator_only():
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))

    if not (current_user.is_approved and current_user.is_admin):
        abort(403)


# Response security
@admin_bp.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


# Admin dashboard

USER_SORTS = {
    "newest": "Newest first",
    "oldest": "Oldest first",
    "name": "Name A–Z",
    "name_desc": "Name Z–A",
    "id_asc": "User ID: lowest first",
    "id_desc": "User ID: highest first",
    "position": "Position A–Z",
    "status": "Account status",
    "sign_in_desc": "Last sign-in: newest",
    "sign_in": "Last sign-in: oldest",
}
REGISTERED_STATUSES = (STATUS_APPROVED, STATUS_INACTIVE, STATUS_SUSPENDED)
USER_STATUS_CHOICES = (STATUS_PENDING, STATUS_APPROVED, STATUS_SUSPENDED, STATUS_INACTIVE, STATUS_REJECTED)


def _ready_clause():
    """Verified email and verified mobile number. Accounts created before mobile numbers were
    collected have none; they are judged on their email alone."""
    return and_(
        UserAuthentication.email_verified_at.isnot(None),
        or_(UserAuthentication.phone_verified_at.isnot(None), User.phone_number.is_(None)),
    )


def _user_filters():
    args = request.args
    status = args.get("status", "").strip()
    queue = args.get("queue", "").strip()
    sort = args.get("sort", "newest")
    view = args.get("view", "").strip()  # older links used view= / queue= to pick a section

    if status not in USER_STATUS_CHOICES:
        status = ""
    if not status:
        status = {"requests": STATUS_PENDING, "rejected": STATUS_REJECTED}.get(view, "")
        if queue == "review" or args.get("status") == "review":
            status = STATUS_PENDING

    verification = args.get("verification", "").strip()
    if verification not in ("ready", "incomplete"):
        verification = "ready" if queue == "review" or args.get("status") == "review" else (
            "incomplete" if args.get("verified") == "no" else ""
        )
    if status not in ("", STATUS_PENDING):
        verification = ""

    date_range, date_from, date_to = _range_filters(args)

    return {
        "q": args.get("q", "").strip()[:100],
        "position": args.get("position", "").strip()[:100],
        "status": status,
        "verification": verification,
        "range": date_range,
        "date_from": date_from,
        "date_to": date_to,
        "sort": sort if sort in USER_SORTS else "newest",
        "per_page": listing.page_size(args),
    }


def _registered_users():
    return (
        _registrations()
        .outerjoin(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .outerjoin(UserAuthentication, UserAuthentication.user_id == User.id)
    )


def _filtered_users(filters):
    return _apply_user_filters(_registered_users(), filters)


def _verification_conditions():
    return {"ready": _ready_clause(), "incomplete": ~_ready_clause()}


def _user_search(text):
    """Every word typed, in the name, email, position, mobile number or User ID. A mobile number can be typed with
    spaces or dashes."""
    found = matches(text, User.first_name, User.middle_name, User.last_name, User.email, User.position, User.phone_number,
                    lambda _like, word: User.id == int(word) if word.isascii() and word.isdigit() and len(word) <= 9 else false())
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 4 and not any(ch.isalpha() for ch in text):
        found = or_(found, User.phone_number.ilike(f"%{digits[-10:]}%"))
    return found


def _user_conditions(filters):
    """The filters in use: {name: query condition}."""
    used = {}
    if filters["q"].strip():
        used["q"] = _user_search(filters["q"])
    if filters["status"]:
        used["status"] = UserAccountStatus.account_status == filters["status"]
    if filters["verification"]:
        used["verification"] = _verification_conditions()[filters["verification"]]
    if filters["position"]:
        used["position"] = equals(User.position, filters["position"])
    start, end = _day_bounds(*_effective_dates(filters))
    if start:
        used["from"] = User.created_at >= start
    if end:
        used["to"] = User.created_at < end
    return used


def _user_options(people, filters, positions):
    """The choices of the dropdowns, with the accounts each one has. people: the query of every account of the list.
    Only pending registrations wait for their email and mobile to be verified, so Verification counts those."""
    pending = UserAccountStatus.account_status == STATUS_PENDING
    n = count(people, _user_conditions(filters), {
        "position": func.lower(User.position), "status": UserAccountStatus.account_status,
        "verification": {key: pending & condition for key, condition in _verification_conditions().items()}})
    return {"position": listed("All Positions", positions, n["position"]),
            "status": listed("All Statuses", USER_STATUS_CHOICES, n["status"]),
            "verification": listed("All Verification", {"ready": "Ready for Review", "incomplete": "Incomplete"}, n["verification"])}


def _apply_user_filters(query, filters):
    """Search, status, verification, position, date and sort for a users query that already joins
    UserAccountStatus and UserAuthentication. Shared by the Administrator and Super Administrator lists."""
    query = query.filter(*_user_conditions(filters).values())

    last = None
    if filters["sort"].startswith("sign_in"):
        signed = (
            db.session.query(AdminActivityLog.administrator_id.label("uid"), func.max(AdminActivityLog.created_at).label("at"))
            .filter(AdminActivityLog.action == "LOGIN_SUCCESS").group_by(AdminActivityLog.administrator_id).subquery()
        )
        query = query.outerjoin(signed, signed.c.uid == User.id)
        # Accounts that never signed in come first in "Oldest sign-in", so unused accounts are easy to find.
        last = signed.c.at.desc().nullslast() if filters["sort"] == "sign_in_desc" else signed.c.at.asc().nullsfirst()

    order = {
        "newest": (User.created_at.desc(),),
        "oldest": (User.created_at.asc(),),
        "id_asc": (User.id.asc(),),
        "id_desc": (User.id.desc(),),
        "name": (func.lower(User.last_name), func.lower(User.first_name)),
        "name_desc": (func.lower(User.last_name).desc(), func.lower(User.first_name).desc()),
        "position": (func.lower(User.position), func.lower(User.last_name)),
        "status": (UserAccountStatus.account_status, User.created_at.desc()),
        "sign_in": (last,),
        "sign_in_desc": (last,),
    }[filters["sort"]]

    return query.order_by(*order, User.id.asc())


def _filter_summary(filters):
    summary = []
    labels = {"q": "Search", "status": "Account status", "position": "Position"}
    summary += [(label, filters[key]) for key, label in labels.items() if filters[key]]
    if filters["verification"]:
        summary.append(("Verification", "Ready for review" if filters["verification"] == "ready" else "Verification incomplete"))
    if filters["range"]:
        summary.append(("Registered", _range_label(filters)))
    summary.append(("Sorted by", USER_SORTS[filters["sort"]]))
    return summary


def _account_counts():
    scoped = _registrations().with_entities(User.id).subquery()
    rows = (
        db.session.query(UserAccountStatus.account_status, func.count())
        .join(scoped, scoped.c.id == UserAccountStatus.user_id)
        .group_by(UserAccountStatus.account_status)
        .all()
    )
    counts = {status: 0 for status in current_app.config["ACCOUNT_STATUSES"]}
    counts.update(dict(rows))

    ready = (
        _registrations()
        .join(UserAccountStatus, UserAccountStatus.user_id == User.id)
        .join(UserAuthentication, UserAuthentication.user_id == User.id)
        .filter(UserAccountStatus.account_status == STATUS_PENDING, _ready_clause())
        .count()
    )

    return {
        "total": sum(counts.values()),
        "requests": ready,
        "review": ready,
        "incomplete": counts[STATUS_PENDING] - ready,
        "pending": counts[STATUS_PENDING],
        "registered": sum(counts[s] for s in REGISTERED_STATUSES),
        "approved": counts[STATUS_APPROVED],
        "rejected": counts[STATUS_REJECTED],
        "restricted": counts[STATUS_SUSPENDED] + counts[STATUS_INACTIVE],
        "suspended": counts[STATUS_SUSPENDED],
        "inactive": counts[STATUS_INACTIVE],
    }


def last_sign_ins(user_ids):
    """{user_id: when the account last signed in}, from the audit log."""
    if not user_ids:
        return {}
    return dict(
        db.session.query(AdminActivityLog.administrator_id, func.max(AdminActivityLog.created_at))
        .filter(AdminActivityLog.action == "LOGIN_SUCCESS", AdminActivityLog.administrator_id.in_(user_ids))
        .group_by(AdminActivityLog.administrator_id).all()
    )


def _rejection_reviews(user_ids):
    """{user_id: (administrator name, date)} from the audit log; the status row clears approved_by on rejection."""
    if not user_ids:
        return {}

    reviewer = aliased(User)
    rows = (
        db.session.query(AdminActivityLog.target_user_id, reviewer, AdminActivityLog.created_at)
        .outerjoin(reviewer, reviewer.id == AdminActivityLog.administrator_id)
        .filter(AdminActivityLog.action == "ACCOUNT_REJECTED", AdminActivityLog.target_user_id.in_(user_ids))
        .order_by(AdminActivityLog.created_at.asc())
        .all()
    )
    return {uid: (admin.full_name if admin else "Unknown", when) for uid, admin, when in rows}


@admin_bp.route("/users")
@staff_required
def users():
    filters = _user_filters()
    pagination = _filtered_users(filters).options(
        selectinload(User.account_status_record), selectinload(User.authentication_record),
    ).paginate(
        page=request.args.get("page", 1, type=int),
        per_page=filters["per_page"],
        error_out=False,
    )

    return render_template(
        "admin/users.html",
        nav="users",
        counts=_account_counts(),
        pagination=pagination,
        last_sign_ins=last_sign_ins([u.id for u in pagination.items]),
        filters=filters,
        sorts=USER_SORTS,
        options=_user_options(_registered_users(), filters, [p.name for p in RegistrationPosition.query.order_by(
            RegistrationPosition.sort_order, RegistrationPosition.name)]),
        has_filters=any(filters[k] for k in ("q", "status", "verification", "position", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        range_presets=RANGE_PRESETS,
    )


@admin_bp.route("/users/export")
@staff_required
def users_export():
    filters = _user_filters()
    people = (
        _filtered_users(filters)
        .options(
            selectinload(User.account_status_record),
            selectinload(User.certificates),
        )
        .limit(reports.MAX_ROWS)
        .all()
    )
    reviews = _rejection_reviews([u.id for u in people if u.account_status == STATUS_REJECTED])
    sign_ins = last_sign_ins([u.id for u in people])

    def yes_no(value):
        return "Yes" if value else "No"

    rows = []
    for u in people:
        reviewer, reviewed_at = reviews.get(u.id, ("", None))
        rows.append([
            u.id, u.full_name, u.email, u.phone_number or "", u.position,
            yes_no(u.email_verified_at),
            yes_no(u.phone_verified_at) if u.phone_number else "No mobile on file",
            u.account_status, u.certificate_verification_status,
            u.created_at, u.approved_at, sign_ins.get(u.id),
            reviewer, reviewed_at,
            u.rejection_reason or u.status_reason or "",
        ])

    return _export_response(
        request.args.get("format", "csv"),
        title="Users Report",
        stem="users",
        columns=["User ID", "Full name", "Email", "Mobile number", "Position", "Email verified", "Mobile verified",
                 "Account status", "Certificate status", "Registered at", "Approved at", "Last sign-in",
                 "Rejected by", "Rejected at", "Reason"],
        rows=rows,
        filters=_filter_summary(filters),
    )


STATUS_ACTIONS = {
    # action: (allowed current statuses, new status, audit action, reason required)
    # Deactivation was removed: accounts are only suspended. Accounts deactivated earlier can still be reactivated.
    "suspend": ((STATUS_APPROVED,), STATUS_SUSPENDED, "ACCOUNT_SUSPENDED", True),
    "reactivate": ((STATUS_SUSPENDED, STATUS_INACTIVE), STATUS_APPROVED, "ACCOUNT_REACTIVATED", False),
}


@admin_bp.route("/users/<int:user_id>/status", methods=["POST"])
@staff_required
def change_account_status(user_id):
    user = _get_user(user_id, manage=True)
    action = request.form.get("action", "")
    reason = request.form.get("reason", "").strip()
    rule = STATUS_ACTIONS.get(action)

    if rule is None:
        abort(400)

    allowed, new_status, audit_action, reason_required = rule

    if user.account_status not in allowed:
        flash("That action is not available for this account's current status.", "warning")
    elif reason_required and len(reason) < 5:
        flash("Please enter a reason of at least 5 characters.", "error")
    elif len(reason) > 500:
        flash("The reason must not exceed 500 characters.", "error")
    else:
        previous = user.account_status
        user.account_status = new_status
        user.status_reason = reason or None if new_status != STATUS_APPROVED else None
        _log(audit_action, user, f"{previous} -> {new_status}" + (f": {reason}" if reason else ""))
        db.session.commit()

        flash({
            "suspend": f"{user.full_name} has been suspended and can no longer sign in.",
            "reactivate": f"{user.full_name} can sign in again.",
        }[action], "success")

    return redirect(url_for(_ep("registration_details"), user_id=user.id))


# Registration details

ACCOUNT_LOG_LIMIT = 20  # latest entries on the details page; the rest are in Activity Logs

@admin_bp.route("/registrations/<int:user_id>")
@staff_required
def registration_details(user_id):
    user = _get_user(user_id)

    logs = AdminActivityLog.query.filter_by(target_user_id=user.id)
    sign_ins, sign_in_total = [], 0
    if current_user.is_super_admin:
        # The Super Administrator sees sign-ins and security apart from what was done to the account.
        history = audit.sign_in_history(user.id)
        sign_ins, sign_in_total = history.limit(ACCOUNT_LOG_LIMIT // 2).all(), history.count()
        logs = logs.filter(AdminActivityLog.action.notin_(audit.SIGN_IN_HISTORY))

    return render_template(
        "admin/registration_details.html",
        nav="users",
        user=user,
        logs=logs.order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc()).limit(ACCOUNT_LOG_LIMIT // 2 if current_user.is_super_admin else ACCOUNT_LOG_LIMIT).all(),
        sign_ins=sign_ins,
        sign_in_total=sign_in_total,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        log_total=logs.count(),
        last_sign_in=last_sign_ins([user.id]).get(user.id),
        certificate=_certificate_info(user),
        action_label=audit.action_label,
    )


# Appointment certificate

CERTIFICATE_FORMATS = {".pdf": "PDF", ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


def _certificate_path(user):
    """The stored certificate file inside the upload folder, or None when it is missing or outside it."""
    if not user.appointment_certificate_path:
        return None

    root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    path = (root / Path(user.appointment_certificate_path).name).resolve()

    if root not in path.parents or not path.is_file():
        return None

    return path


def _certificate_info(user):
    """What the details page shows about the certificate (read-only: the file is never touched)."""
    if not user.has_certificate:
        return None

    path = _certificate_path(user)
    suffix = Path(user.appointment_certificate_path).suffix.lower()
    size = path.stat().st_size if path else None

    return {
        "name": user.appointment_certificate_name or "Appointment certificate",
        "format": CERTIFICATE_FORMATS.get(suffix, suffix.lstrip(".").upper() or "File"),
        "is_pdf": suffix == ".pdf",
        "size": size,
        "available": path is not None,
    }


@admin_bp.route("/registrations/<int:user_id>/certificate")
@staff_required
def certificate(user_id):
    user = _get_user(user_id)
    path = _certificate_path(user)

    if path is None:
        abort(404)

    if request.args.get("preview") == "1":
        return document_preview.respond(path, user.appointment_certificate_name)

    response = send_file(
        path,
        as_attachment=request.args.get("download") == "1",
        download_name=user.appointment_certificate_name,
        conditional=True,
    )

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"

    return response


# Verify appointment certificate

@admin_bp.route(
    "/registrations/<int:user_id>/verify-certificate",
    methods=["POST"],
)
@staff_required
def verify_certificate(user_id):
    user = _get_user(user_id, manage=True)
    blocked = _block_unverified(user)

    if blocked:
        return blocked


    if (
        user.account_status != STATUS_PENDING
        or not user.has_certificate
        or user.email_verified_at is None
        or user.certificate_verification_status != "Pending"
    ):
        flash(
            "A certificate can only be verified once for a pending "
            "applicant with a verified email and uploaded certificate.",
            "error",
        )

        return redirect(
            url_for(
                _ep("registration_details"),
                user_id=user.id,
            )
        )

    user.certificate_verification_status = "Verified"
    user.certificate_verified_by = current_user.id
    user.certificate_verified_at = utcnow()
    user.certificate_rejection_reason = None

    _log(
        "CERTIFICATE_VERIFIED",
        user,
        "Appointment certificate marked as verified",
    )

    db.session.commit()

    flash(
        "Appointment certificate verified. "
        "Account approval is a separate action.",
        "success",
    )

    return redirect(
        url_for(
            _ep("registration_details"),
            user_id=user.id,
        )
    )


# Reject appointment certificate

@admin_bp.route(
    "/registrations/<int:user_id>/reject-certificate",
    methods=["POST"],
)
@staff_required
def reject_certificate(user_id):
    user = _get_user(user_id, manage=True)
    blocked = _block_unverified(user)

    if blocked:
        return blocked


    if (
        user.account_status != STATUS_PENDING
        or user.certificate_verification_status != "Pending"
    ):
        flash(
            "Only pending certificates can be rejected through this action.",
            "warning",
        )

        return redirect(
            url_for(
                _ep("registration_details"),
                user_id=user.id,
            )
        )

    user.certificate_verification_status = "Rejected"
    user.certificate_verified_by = current_user.id
    user.certificate_verified_at = utcnow()
    user.certificate_rejection_reason = None

    _log(
        "CERTIFICATE_REJECTED",
        user,
        "Appointment certificate rejected",
    )

    db.session.commit()

    flash(
        "Certificate rejected. The account has not been approved.",
        "warning",
    )

    return redirect(
        url_for(
            _ep("registration_details"),
            user_id=user.id,
        )
    )


# Approve registration

@admin_bp.route(
    "/registrations/<int:user_id>/approve",
    methods=["POST"],
)
@staff_required
def approve(user_id):
    user = _get_user(user_id, manage=True)
    blocked = _block_unverified(user)

    if blocked:
        return blocked


    if user.account_status != STATUS_PENDING:
        flash(
            "Only pending registrations can be approved.",
            "warning",
        )

    elif (
        not user.email_verified_at
        or (user.has_certificate and user.certificate_verification_status != "Verified")
        or (not user.has_certificate and user.account_role != "ADMINISTRATOR")
    ):
        flash(
            "Verify the applicant's appointment certificate "
            "before approval.",
            "error",
        )

    elif user.id == current_user.id:
        abort(403)

    else:
        try:
            user.account_status = STATUS_APPROVED
            user.rejection_reason = None
            user.approved_by = current_user.id
            user.approved_at = utcnow()

            _log(
                "ACCOUNT_APPROVED",
                user,
                "Registration approved after email, mobile and certificate verification",
            )

            db.session.commit()

        except Exception:
            db.session.rollback()

            current_app.logger.exception(
                "Approval transaction failed"
            )

            flash(
                "Approval could not be completed.",
                "error",
            )

            return redirect(
                url_for(
                    _ep("registration_details"),
                    user_id=user.id,
                )
            )

        result = email_service.send_approval_email(user)
        sms = sms_service.notify_user(
            user, "REGISTRATION_APPROVED", "Registration approved",
            "CCSFP: Your registration has been approved. You can now sign in to the system.",
        )
        db.session.commit()
        flash(
            "Registration approved."
            + (
                " Email notification accepted by Resend."
                if result.ok
                else " Email notification was not sent."
            )
            + (" Text message sent." if sms and sms.is_real else " Text message recorded (development mock)." if sms and sms.is_mock else ""),
            "success",
        )

    return redirect(
        url_for(
            _ep("registration_details"),
            user_id=user.id,
        )
    )


# Reject registration

@admin_bp.route(
    "/registrations/<int:user_id>/reject",
    methods=["POST"],
)
@staff_required
def reject(user_id):
    user = _get_user(user_id, manage=True)
    blocked = _block_unverified(user)

    if blocked:
        return blocked


    reason = request.form.get("reason", "").strip()[:1000]

    if user.account_status != STATUS_PENDING:
        flash(
            "Only pending registrations can be rejected through this workflow.",
            "warning",
        )

        return redirect(
            url_for(
                _ep("registration_details"),
                user_id=user.id,
            )
        )

    if not reason:
        flash(
            "A rejection reason is required.",
            "error",
        )

        return redirect(
            url_for(
                _ep("registration_details"),
                user_id=user.id,
            )
        )

    user.account_status = STATUS_REJECTED
    user.rejection_reason = reason
    user.approved_by = None
    user.approved_at = None

    _log(
        "ACCOUNT_REJECTED",
        user,
        reason,
    )

    db.session.commit()

    result = email_service.send_rejection_email(user)
    sms = sms_service.notify_user(
        user, "REGISTRATION_REJECTED", "Registration not approved",
        "CCSFP: Your registration was not approved. Please check your email for the reason.",
    )
    db.session.commit()
    flash(
        "Registration rejected."
        + (
            " Email notification accepted by Resend."
            if result.ok
            else " Email notification was not sent."
        )
        + (" Text message sent." if sms and sms.is_real else " Text message recorded (development mock)." if sms and sms.is_mock else ""),
        "success",
    )

    return redirect(
        url_for(
            _ep("users"),
            status=STATUS_REJECTED,
        )
    )


# Administrator activity log

ACTIVITY_CATEGORIES = audit.CATEGORY_LABELS


def _activity_filters(allow_alerts=False, all_categories=False):
    args = request.args
    category = args.get("category", "").strip()
    date_range, date_from, date_to = _range_filters(args)

    return {
        "q": args.get("q", "").strip()[:100],
        "category": "",  # the Activity Logs no longer have a category filter
        "action": ",".join(audit.parse_actions(args.get("action"))),  # one or more, separated by commas
        "position": args.get("position", "").strip()[:100],
        "alerts": "1" if allow_alerts and args.get("alerts") == "1" else "",
        "range": date_range,
        "date_from": date_from,
        "date_to": date_to,
        "per_page": listing.page_size(args, default=25),
    }


# The Administrator sees the activity of every user except the Super Administrator. System operations
# (backups) and security alerts (failed/blocked sign-ins, access denied) belong to the Super Administrator.
ACTIVITY_HIDDEN_CATEGORIES = ("SYSTEM",)


_ACTOR, _TARGET = aliased(User), aliased(User)


def _activity_search(filters):
    """The search and dates in use, as a list of query conditions."""
    log, actor, target = AdminActivityLog, _ACTOR, _TARGET
    used = [matches(filters["q"], log.remarks, log.action, log.ip_address, actor.email, actor.first_name, actor.last_name,
                    target.email, target.first_name, target.last_name)] if filters["q"] else []
    start, end = _day_bounds(*_effective_dates(filters))
    if start:
        used.append(log.created_at >= start)
    if end:
        used.append(log.created_at < end)
    return used


def _activity_query(filters, only=None, exclude=(), hide_super_admin=False, actor_ids=None, exclude_actions=()):
    actor, target = _ACTOR, _TARGET
    query = (
        db.session.query(AdminActivityLog, actor, target)
        .select_from(AdminActivityLog)
        .outerjoin(actor, actor.id == AdminActivityLog.administrator_id)
        .outerjoin(target, target.id == AdminActivityLog.target_user_id)
        .filter(*_activity_search(filters))
    )

    if actor_ids is not None:
        query = query.filter(AdminActivityLog.administrator_id.in_(actor_ids))

    if filters.get("user"):
        query = query.filter(AdminActivityLog.administrator_id == filters["user"])

    if exclude_actions:
        query = query.filter(AdminActivityLog.action.notin_(exclude_actions))

    if hide_super_admin:
        query = query.filter(
            or_(actor.id.is_(None), actor.account_role != "SUPER_ADMINISTRATOR"),
            or_(target.id.is_(None), target.account_role != "SUPER_ADMINISTRATOR"),
            # Security alerts stay with the Super Administrator, except those about an officer's own sign-in or
            # access, which the Administrator monitors together with the officers' other sign-ins.
            or_(
                AdminActivityLog.action.notin_(audit.SECURITY_ALERT_ACTIONS),
                and_(actor.id.isnot(None), actor.account_role.notin_(audit.ADMIN_ROLES)),
            ),
        )

    if only:
        query = query.filter(AdminActivityLog.category == only)
    if exclude:
        query = query.filter(AdminActivityLog.category.notin_(exclude))
    if filters["category"]:
        query = query.filter(AdminActivityLog.category == filters["category"])
    if filters["alerts"]:
        query = query.filter(AdminActivityLog.action.in_(audit.SECURITY_ALERT_ACTIONS))

    if filters["action"]:
        query = query.filter(AdminActivityLog.action.in_(audit.parse_actions(filters["action"])))

    if filters.get("position"):
        wanted = filters["position"].lower()
        if wanted == "super administrator":
            query = query.filter(actor.account_role == "SUPER_ADMINISTRATOR")
        elif wanted == "administrator":
            query = query.filter(actor.account_role == "ADMINISTRATOR")
        else:
            query = query.filter(
                func.lower(actor.position) == wanted,
                actor.account_role.notin_(("ADMINISTRATOR", "SUPER_ADMINISTRATOR")),
            )

    return query.order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())


def _activity_options(filters, positions=(), members=None, **scope):
    """The choices of the dropdowns of one log (scope: the same limits as its _activity_query), with the entries each
    one has under the other filters in use: {"action", "position", "alerts", "user"}. One query counts them all.
    members: {user id: name} for the log of a position (users/shared/team_activity.py)."""
    log, actor, searched = AdminActivityLog, _ACTOR, _activity_search(filters)
    shown = func.count().filter(and_(*searched)) if searched else func.count()
    rows = (_activity_query(dict.fromkeys(filters, ""), **scope).order_by(None)
            .with_entities(log.action, func.lower(actor.position), actor.account_role, log.administrator_id, shown)
            .group_by(log.action, func.lower(actor.position), actor.account_role, log.administrator_id).all())
    roles = {"ADMINISTRATOR": "administrator", "SUPER_ADMINISTRATOR": "super administrator"}
    actions, wanted = set(audit.parse_actions(filters["action"])), (filters.get("position") or "").lower()
    n = {"action": {}, "position": {}, "alerts": {}, "user": {}}
    for action, position, role, user, entries in rows:
        position = roles.get(role, position or "")
        fits = {"action": not actions or action in actions, "position": not wanted or position == wanted,
                "alerts": not filters["alerts"] or action in audit.SECURITY_ALERT_ACTIONS,
                "user": not filters.get("user") or user == filters["user"]}
        for name, value in (("action", action), ("position", position), ("user", user),
                            ("alerts", "1" if action in audit.SECURITY_ALERT_ACTIONS else "")):
            if all(ok for key, ok in fits.items() if key != name):
                n[name][value] = n[name].get(value, 0) + entries
    return {"action": audit.action_choices({row[0] for row in rows}, n["action"], audit.parse_actions(filters["action"])),
            "position": listed("All Positions", positions, n["position"]),
            "alerts": listed("All Results", {"1": "Alerts Only"}, n["alerts"]),
            "user": listed("All Users", members or {}, n["user"])}


def _activity_position_options(include_super_admin):
    """Positions that can appear as the person who did something: every registration position plus the admin roles."""
    names = [row.name for row in RegistrationPosition.query.order_by(RegistrationPosition.sort_order, RegistrationPosition.name)]
    for extra in ["Administrator"] + (["Super Administrator"] if include_super_admin else []):
        if extra.lower() not in [n.lower() for n in names]:
            names.append(extra)
    return [n for n in names if include_super_admin or n.lower() != "super administrator"]


@admin_bp.route("/activity")
@admin_required
def activity():
    filters = _activity_filters()
    pagination = _activity_query(filters, exclude=ACTIVITY_HIDDEN_CATEGORIES, hide_super_admin=True).paginate(
        page=request.args.get("page", 1, type=int),
        per_page=filters["per_page"],
        error_out=False,
    )
    return render_template(
        "admin/activity.html",
        nav="activity",
        pagination=pagination,
        filters=filters,
        categories={k: v for k, v in ACTIVITY_CATEGORIES.items() if k not in ACTIVITY_HIDDEN_CATEGORIES},
        options=_activity_options(filters, _activity_position_options(False), exclude=ACTIVITY_HIDDEN_CATEGORIES, hide_super_admin=True),
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        has_filters=any(filters[k] for k in ("q", "position", "action", "alerts", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        range_presets=RANGE_PRESETS,
    )


@admin_bp.route("/activity/export")
@admin_required
def activity_export():
    filters = _activity_filters()
    rows = []
    for entry, actor, target in _activity_query(filters, exclude=ACTIVITY_HIDDEN_CATEGORIES, hide_super_admin=True).limit(reports.MAX_ROWS).all():
        rows.append([
            activity_text.timestamp(entry.created_at),
            ACTIVITY_CATEGORIES.get(entry.category, entry.category),
            audit.action_label(entry.action),
            actor.full_name if actor else "",
            actor.email if actor else "",
            actor.position if actor else "",
            target.full_name if target else "",
            target.email if target else "",
            activity_text.describe(entry.action, entry.remarks, target),
            entry.ip_address or "",
        ])

    summary = [(label, filters[key]) for key, label in (("q", "Search"), ("position", "Position")) if filters[key]]
    if filters["action"]:
        summary.append(("Action", audit.action_names(filters["action"])))
    if filters["range"]:
        summary.append(("When", _range_label(filters)))

    return _export_response(
        request.args.get("format", "csv"),
        title="System Activity and Security Report",
        stem="activity-log",
        columns=["Timestamp", "Category", "Action", "Performed by", "Performer email", "Performer position",
                 "Affected user", "Affected email", "Details", "IP address"],
        rows=rows,
        filters=summary,
    )


# Import and export history

@admin_bp.route("/import-export-history")
@admin_required
def transfers():
    return transfer_pages.page("admin/base.html")


@admin_bp.route("/import-export-history/<int:transfer_id>")
@admin_required
def transfer_details(transfer_id):
    return transfer_pages.details("admin/base.html", transfer_id)


@admin_bp.route("/import-export-history/<int:transfer_id>/file")
@admin_required
def transfer_file(transfer_id):
    return transfer_pages.file(transfer_id)


# Administrator settings

# Appearance settings

@admin_bp.route("/settings/appearance", methods=["GET", "POST"])
@staff_required
def appearance_settings():
    settings = _system_color()

    if request.method == "POST":
        primary = request.form.get("primary_color", "").strip()
        secondary = request.form.get("secondary_color", "").strip()

        if (
            not _HEX_COLOR_RE.fullmatch(primary)
            or not _HEX_COLOR_RE.fullmatch(secondary)
        ):
            flash(
                "Please enter valid six-digit hexadecimal color values.",
                "error",
            )
            return _render_appearance(settings)

        settings.primary_color = primary.upper()
        settings.secondary_color = secondary.upper()
        settings.updated_by = current_user.id
        settings.updated_at = utcnow()

        _log(
            "SYSTEM_THEME_UPDATED",
            None,
            f"Primary: {settings.primary_color}; "
            f"Accent: {settings.secondary_color}",
        )

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Theme color update failed")
            flash("System appearance settings could not be saved.", "error")
            return redirect(url_for(_ep("appearance_settings")))

        flash(
            "System appearance settings have been saved.",
            "success",
        )

        return redirect(url_for(_ep("appearance_settings")))

    return _render_appearance(settings)


@admin_bp.route(
    "/settings/appearance/background",
    methods=["POST"],
)
@staff_required
def upload_background():
    settings = _system_color()
    new_file = None

    try:
        new_file, relative_path = _save_background_image(
            request.files.get("background_image")
        )

    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for(_ep("appearance_settings")))

    except Exception:
        current_app.logger.exception("Background image upload failed")
        flash("The background image could not be uploaded.", "error")
        return redirect(url_for(_ep("appearance_settings")))

    old_path = settings.background_image_path

    try:
        settings.background_image_path = relative_path
        appearance_images.keep(appearance_images.BACKGROUND, relative_path, new_file.read_bytes())
        settings.updated_by = current_user.id
        settings.updated_at = utcnow()

        _log(
            "LOGIN_BACKGROUND_UPDATED",
            None,
            "Authentication background image replaced.",
        )

        db.session.commit()

    except Exception:
        db.session.rollback()

        if new_file and new_file.exists():
            new_file.unlink()

        current_app.logger.exception("Background image update failed")

        flash(
            "The background image could not be saved.",
            "error",
        )

        return redirect(url_for(_ep("appearance_settings")))

    if old_path and old_path != relative_path:
        try:
            _delete_custom_background(old_path)
        except OSError:
            current_app.logger.exception(
                "Unable to delete previous background image"
            )

    flash(
        "Login and registration background image has been updated.",
        "success",
    )

    return redirect(url_for(_ep("appearance_settings")))


@admin_bp.route(
    "/settings/appearance/logo",
    methods=["POST"],
)
@staff_required
def upload_logo():
    settings = _system_color()
    new_file = None

    try:
        new_file, relative_path = _save_logo_image(
            request.files.get("logo_image")
        )

    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for(_ep("appearance_settings")))

    except Exception:
        current_app.logger.exception("System logo upload failed")
        flash("The system logo could not be uploaded.", "error")
        return redirect(url_for(_ep("appearance_settings")))

    old_path = settings.logo_image_path

    try:
        settings.logo_image_path = relative_path
        appearance_images.keep(appearance_images.LOGO, relative_path, new_file.read_bytes())
        settings.updated_by = current_user.id
        settings.updated_at = utcnow()

        _log(
            "SYSTEM_LOGO_UPDATED",
            None,
            "System logo uploaded or replaced.",
        )

        db.session.commit()

    except Exception:
        db.session.rollback()

        if new_file and new_file.exists():
            new_file.unlink()

        current_app.logger.exception("System logo update failed")

        flash(
            "The system logo could not be saved.",
            "error",
        )

        return redirect(url_for(_ep("appearance_settings")))

    if old_path and old_path != relative_path:
        try:
            _delete_custom_logo(old_path)
        except OSError:
            current_app.logger.exception(
                "Unable to delete previous system logo"
            )

    flash(
        "The system logo has been updated successfully.",
        "success",
    )

    return redirect(url_for(_ep("appearance_settings")))


@admin_bp.route(
    "/settings/appearance/logo/reset",
    methods=["POST"],
)
@staff_required
def reset_logo():
    settings = _system_color()
    old_path = settings.logo_image_path

    if not old_path:
        flash(
            "The default CCSFP logo is already active.",
            "info",
        )
        return redirect(url_for(_ep("appearance_settings")))

    try:
        settings.logo_image_path = None
        appearance_images.remove(appearance_images.LOGO)
        settings.updated_by = current_user.id
        settings.updated_at = utcnow()

        _log(
            "SYSTEM_LOGO_RESET",
            None,
            "System logo restored to the default CCSFP logo.",
        )

        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception("System logo reset failed")

        flash(
            "The default system logo could not be restored.",
            "error",
        )

        return redirect(url_for(_ep("appearance_settings")))

    try:
        _delete_custom_logo(old_path)
    except OSError:
        current_app.logger.exception(
            "Unable to delete previous system logo"
        )

    flash(
        "The default CCSFP logo has been restored.",
        "success",
    )

    return redirect(url_for(_ep("appearance_settings")))


@admin_bp.route(
    "/settings/appearance/background/reset",
    methods=["POST"],
)
@staff_required
def reset_background():
    settings = _system_color()
    old_path = settings.background_image_path

    if not old_path:
        flash(
            "The default CCSFP background is already active.",
            "info",
        )
        return redirect(url_for(_ep("appearance_settings")))

    try:
        settings.background_image_path = None
        appearance_images.remove(appearance_images.BACKGROUND)
        settings.updated_by = current_user.id
        settings.updated_at = utcnow()

        _log(
            "LOGIN_BACKGROUND_RESET",
            None,
            "Authentication background restored to the default CCSFP image.",
        )

        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception("Background reset failed")

        flash(
            "The default background could not be restored.",
            "error",
        )

        return redirect(url_for(_ep("appearance_settings")))

    try:
        _delete_custom_background(old_path)
    except OSError:
        current_app.logger.exception(
            "Unable to delete previous background image"
        )

    flash(
        "The default CCSFP background image has been restored.",
        "success",
    )

    return redirect(url_for(_ep("appearance_settings")))


@admin_bp.route(
    "/settings/appearance/reset",
    methods=["POST"],
)
@staff_required
def reset_appearance_settings():
    settings = _system_color()

    settings.primary_color = _THEME_DEFAULTS["primary_color"]
    settings.secondary_color = _THEME_DEFAULTS["secondary_color"]
    settings.updated_by = current_user.id
    settings.updated_at = utcnow()

    _log(
        "SYSTEM_THEME_RESET",
        None,
        "System appearance restored to default CCSFP colors",
    )

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Theme reset failed")
        flash("System appearance could not be reset.", "error")
        return redirect(url_for(_ep("appearance_settings")))

    flash(
        "System appearance has been restored to the default settings.",
        "success",
    )

    return redirect(url_for(_ep("appearance_settings")))


# The administrator's profile and password now live on the shared My Profile page.

@admin_bp.route("/change-password")
@admin_required
def change_password():
    return redirect(url_for("account.profile") + "#password")


# Additional Administrator panels register their routes on the same blueprint.
from . import system_configuration, notifications, dashboard, profile  # noqa: E402,F401
from users.shared import import_export_history as transfer_pages  # noqa: E402,F401
