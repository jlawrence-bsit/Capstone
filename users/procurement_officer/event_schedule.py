"""Program and Activity Schedule: schedule list, Add Event, Event Details, proposal documents and Submit.

Reuses program_events (the event), procurement_proposals (one per document), shared_documents (uploaded files),
notifications (SMS history) and audit.log_event (activity log). See services/procurement_officer/event_schedule.py for the period/deadline rules and
services/procurement_officer/event_reminders.py for SMS delivery.
"""
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import (abort, current_app, flash, g, jsonify, make_response, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import current_user
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from auth.authentication import procurement_officer_required
from extensions import limiter
from services.shared.formatting import filesize
from services.shared.filtering import count, listed
from services.shared.search import like_pattern, matches
from database.connection import db
from database.models import (
    AdminActivityLog,
    ProgramEvent,
    Notification,
    ProcurementEventDocument,
    ProcurementEventNotificationSchedule,
    ProcurementProposal,
    SharedDocument,
    User,
    utcnow,
)
from services.shared import audit, document_preview, listing, record_print, sms_service
from services.procurement_officer import event_reminders
from services.procurement_officer import event_schedule as rules
from services.procurement_officer import proposal_number as number_rules
from services.procurement_officer import proposals as proposal_rules

from . import procurement_bp
from .routes import recalculate_activity_deadlines

MANILA = ZoneInfo("Asia/Manila")

STATUS_PENDING = "PENDING"
STATUS_SUBMITTED = "SUBMITTED"
# What people see. Only Submitted is stored. For an event not submitted yet: "Due" on the day of its submission deadline
# only, "Overdue" from the day after, "Due Soon" once one of its reminders before the deadline has been triggered or sent
# (event_reminders.is_due_soon), otherwise "Pending".
EVENT_STATUSES = {"pending": "Pending", "due_soon": "Due Soon", "due": "Due", "overdue": "Overdue", "submitted": "Submitted"}
STATUS_FILTERS = {"overdue": "Overdue", "due": "Due", "due_soon": "Due Soon", "pending": "Pending", "submitted": "Submitted"}

SORTS = {
    "deadline_asc": "Deadline: soonest",
    "deadline_desc": "Deadline: latest",
    "period_asc": "Event date: earliest",
    "period_desc": "Event date: latest",
    "title": "Title A–Z",
}

# ------------------------------------------------------------------ event documents
DOCUMENT_FOLDER = "uploads/event_proposals/"
ALLOWED_DOCUMENT_EXTENSIONS = ("pdf",)  # uploads are PDF only (older files keep being served through MIME_TYPES)
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_FILES_PER_UPLOAD = 10
MAX_DOCUMENTS_PER_EVENT = 50
INLINE_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}
MIME_TYPES = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}
OLE_SIGNATURE = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
OOXML_REQUIRED = {
    "docx": "word/document.xml",
    "xlsx": "xl/workbook.xml",
    "pptx": "ppt/presentation.xml",
}


def _today():
    return datetime.now(MANILA).date()


def event_attention_counts():
    """Events not submitted yet whose proposal submission deadline is today or already past (Manila time):
    {"today": n, "overdue": n, "total": n}, in one query.

    The deadline is the first day of the event period minus the lead time, the same rule the schedule
    list uses. Drives the red count beside "Program & Activity Schedule" in the Procurement Officer sidebar
    and the red edge on the Event schedule panel.
    """
    E = ProgramEvent
    deadline, on = E.start_date - E.proposal_lead_days, _today()  # date - integer = date
    try:
        due_today, overdue = (
            db.session.query(func.count().filter(deadline == on), func.count().filter(deadline < on))
            .filter(
                E.is_deleted.is_(False),
                E.proposal_lead_days.isnot(None),
                E.submission_status != STATUS_SUBMITTED,
                deadline <= on,
            )
            .one()
        )
    except Exception:  # noqa: BLE001 - a sidebar count must never stop a page from loading
        db.session.rollback()
        current_app.logger.exception("Events due today or overdue could not be counted")
        return {"today": 0, "overdue": 0, "total": 0}
    return {"today": due_today, "overdue": overdue, "total": due_today + overdue}


@procurement_bp.app_context_processor
def _sidebar_counts():
    # A function, not a number: the query runs only where the Procurement Officer sidebar asks for it.
    return {"event_attention_counts": event_attention_counts}


def _document_directory():
    path = Path(current_app.root_path) / "uploads" / "event_proposals"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _extension(name):
    return Path(name or "").suffix.lower().lstrip(".")


def _stream_size(stream):
    try:
        stream.seek(0, 2)
        return stream.tell()
    except (OSError, AttributeError):
        return None
    finally:
        stream.seek(0)


def _signature_ok(stream, extension):
    """Check the file's real content type, not only its name."""
    try:
        stream.seek(0)
        if extension == "pdf":
            return b"%PDF-" in stream.read(1024)
        if extension in ("doc", "xls", "ppt"):
            return stream.read(8) == OLE_SIGNATURE
        if extension in OOXML_REQUIRED:
            with zipfile.ZipFile(stream) as archive:
                names = set(archive.namelist())
                return "[Content_Types].xml" in names and OOXML_REQUIRED[extension] in names
        if extension == "png":
            return stream.read(8) == b"\x89PNG\r\n\x1a\n"
        if extension in ("jpg", "jpeg"):
            return stream.read(3) == b"\xFF\xD8\xFF"
    except (OSError, zipfile.BadZipFile, ValueError):
        return False
    finally:
        stream.seek(0)
    return False


def _validate_upload(storage):
    """Return (clean_name, extension) or raise rules.ScheduleError with a message naming the file."""
    shown = storage.filename or "file"
    name = secure_filename(storage.filename or "")
    extension = _extension(name)

    if not name or extension not in ALLOWED_DOCUMENT_EXTENSIONS:
        allowed = ", ".join(e.upper() for e in ALLOWED_DOCUMENT_EXTENSIONS)
        raise rules.ScheduleError(f"\"{shown}\" is not a supported file type. Allowed: {allowed}.")

    size = _stream_size(storage.stream)
    if size is None:
        raise rules.ScheduleError(f"\"{shown}\" could not be read.")
    if size == 0:
        raise rules.ScheduleError(f"\"{shown}\" is empty.")
    if size > MAX_DOCUMENT_BYTES:
        raise rules.ScheduleError(f"\"{shown}\" is larger than {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB.")
    if not _signature_ok(storage.stream, extension):
        raise rules.ScheduleError(f"\"{shown}\" does not look like a valid {extension.upper()} file.")

    return name, extension


def _stored_file(document):
    """Resolve a document's file safely inside the event-proposal folder, or abort(404)."""
    path = (document.file_path or "").replace("\\", "/")
    if not path.startswith(DOCUMENT_FOLDER):
        abort(404)
    filename = path[len(DOCUMENT_FOLDER):]
    if not filename or "/" in filename or filename in {".", ".."}:
        abort(404)
    directory = _document_directory().resolve()
    file_path = (directory / filename).resolve()
    if file_path.parent != directory or not file_path.is_file():
        abort(404)
    return directory, filename, file_path


def _format_size(size):
    """The same size text as the file viewer and every other page (the `filesize` filter)."""
    return "—" if size is None else filesize(size)


# ------------------------------------------------------------------ shared helpers
def _get_event(event_id):
    event = db.session.get(ProgramEvent, event_id)
    if event is None or event.is_deleted:
        abort(404)
    return event


def _row(event, sent=None):
    deadline = rules.submission_deadline(event.start_date, event.proposal_lead_days)
    submitted = event.submission_status == STATUS_SUBMITTED
    waiting = deadline is not None and not submitted
    due, overdue = waiting and deadline == _today(), waiting and deadline < _today()
    soon = not due and not overdue and event_reminders.is_due_soon(event, deadline, sent=sent)
    css, text = rules.deadline_state(deadline, _today(), submitted, soon)
    status = "submitted" if submitted else "overdue" if overdue else "due" if due else "due_soon" if soon else "pending"
    return {
        "event": event,
        "period": rules.period_label(event.start_date, event.end_date),
        "deadline": deadline,
        "state_class": css,
        "state_text": text,
        "submitted": submitted,
        # Same rules as the red count in the sidebar: deadline today or past, proposal not submitted.
        "due_today": due,
        "overdue": overdue,
        "status": status,
        "status_label": EVENT_STATUSES[status],
    }


def _blank_values():
    return {"title": "", "description": "", "start": "", "end": "", "lead": str(rules.DEFAULT_LEAD_DAYS), "reminders": []}


def _event_values(event):
    start, end = rules.period_form_values(event.start_date, event.end_date)
    reminders = [rules.offset_form_row(s.days_offset) for s in event.notification_schedules]
    return {
        "title": event.event_title,
        "description": event.event_description or "",
        "start": start,
        "end": end,
        "lead": "" if event.proposal_lead_days is None else str(event.proposal_lead_days),
        "reminders": reminders,
    }


def _posted_values():
    form = request.form
    reminders = list(zip(form.getlist("reminder_timing"), form.getlist("reminder_days")))
    return {
        "title": form.get("event_title", ""),
        "description": form.get("event_description", ""),
        "start": form.get("period_start", ""),
        "end": form.get("period_end", ""),
        "lead": form.get("lead_days", ""),
        "reminders": reminders,
    }


def _read_event_form():
    """Validated form data, or rules.ScheduleError."""
    form = request.form
    title = " ".join(form.get("event_title", "").split())

    if not title:
        raise rules.ScheduleError("Event Title is required.")
    if len(title) > 200:
        raise rules.ScheduleError("Event Title must not exceed 200 characters.")

    description = rules.parse_description(form.get("event_description"))
    start, end = rules.parse_period(form.get("period_start"), form.get("period_end"))
    lead = rules.parse_lead_days(form.get("lead_days"))
    offsets = rules.parse_reminders(form.getlist("reminder_timing"), form.getlist("reminder_days"))
    if not offsets:
        raise rules.ScheduleError("Add at least one SMS reminder.")

    return {"title": title, "description": description, "start": start, "end": end, "lead": lead, "offsets": offsets}


def _preview(values):
    """Reminder rows for the form preview, computed from the form values when they are valid."""
    try:
        start, _ = rules.parse_period(values["start"], values["end"])
        deadline = rules.submission_deadline(start, rules.parse_lead_days(values["lead"]))
    except rules.ScheduleError:
        deadline = None
    return deadline


def _form_context(values, saved_start=None):
    """`notice`: what the page needs to warn about an event that starts too soon (event_schedule.js). The time is the
    server's Manila time, so a wrong clock on the user's computer does not matter. `saved_start` is the date an
    existing event already has: keeping it asks nothing."""
    return {
        "notice": {
            "days": rules.ADVANCE_NOTICE_DAYS,
            "now": int(datetime.now(MANILA).replace(tzinfo=timezone.utc).timestamp() * 1000),
            "saved_start": saved_start.isoformat() if saved_start else "",
        },
        "values": values,
        "preview_deadline": _preview(values),
        "min_lead": rules.MIN_LEAD_DAYS,
        "standard_lead": rules.STANDARD_LEAD_DAYS,
        "max_lead": rules.MAX_LEAD_DAYS,
        "max_offset": rules.MAX_OFFSET_DAYS,
        "suggested": [rules.offset_form_row(o) for o in rules.SUGGESTED_OFFSETS],
    }


# ------------------------------------------------------------------ schedule list
def _date_presets():
    """Quick choices for the event date filter: (key, label, None, from, to)."""
    today = datetime.now(MANILA).date()
    first, last = rules.month_bounds(today)
    nxt_first, nxt_last = rules.month_bounds(last + timedelta(days=1))
    return [
        ("today", "Today", None, today.isoformat(), today.isoformat()),
        ("next_30", "Next 30 days", None, today.isoformat(), (today + timedelta(days=29)).isoformat()),
        ("this_month", "This month", None, first.isoformat(), last.isoformat()),
        ("next_month", "Next month", None, nxt_first.isoformat(), nxt_last.isoformat()),
        ("this_year", "This year", None, date(today.year, 1, 1).isoformat(), date(today.year, 12, 31).isoformat()),
    ]


def _list_filters():
    args = request.args
    status = args.get("status", "").strip().lower()
    sort = args.get("sort", "deadline_asc")
    date_from, date_to = listing.date_span(args)

    # Older links used ?period=YYYY-MM (one month); treat it as that month's date range.
    period = args.get("period", "").strip()
    if period and not (date_from or date_to):
        try:
            date_from, date_to = rules.month_bounds(rules.parse_month(period))
        except rules.ScheduleError:
            pass

    return {
        "q": args.get("q", "").strip()[:100],
        "date_from": date_from.isoformat() if date_from else "",
        "date_to": date_to.isoformat() if date_to else "",
        "status": status if status in STATUS_FILTERS else "",
        "sort": sort if sort in SORTS else "deadline_asc",
        "per_page": listing.page_size(args),
    }


def _deadline():
    E = ProgramEvent
    return E.start_date - E.proposal_lead_days  # date - integer = date; NULL when no lead time is set


def _status_conditions():
    """Every choice of the Status filter, with the rules of the status shown on each row (_row)."""
    E, deadline, today = ProgramEvent, _deadline(), _today()
    waiting = E.submission_status != STATUS_SUBMITTED
    return {
        "overdue": waiting & (deadline < today), "due": waiting & (deadline == today),
        "due_soon": event_reminders.due_soon_clause(),
        "pending": waiting & or_(deadline.is_(None), deadline > today) & ~event_reminders.due_soon_clause(),
        "submitted": E.submission_status == STATUS_SUBMITTED,
    }


def _conditions(filters):
    """The filters in use: {name: query condition}."""
    E, used = ProgramEvent, {}
    if filters["q"]:  # Event IDs look like EVT-2026-0007; "0007" or "2026" also match.
        used["q"] = matches(filters["q"], E.event_title, E.event_code)
    # An event matches when any of its days falls inside the chosen range.
    if filters["date_from"]:
        used["from"] = E.end_date >= date.fromisoformat(filters["date_from"])
    if filters["date_to"]:
        used["to"] = E.start_date <= date.fromisoformat(filters["date_to"])
    if filters["status"]:
        used["status"] = _status_conditions()[filters["status"]]
    return used


def _filter_options(filters):
    """The choices of the list's dropdowns, with the events each one has."""
    states = _status_conditions()
    base = ProgramEvent.query.select_from(ProgramEvent).filter(ProgramEvent.is_deleted.is_(False))
    n = count(base, _conditions(filters), {"status": states})
    return {"status": listed("All Statuses", STATUS_FILTERS, n["status"])}


def _list_query(filters):
    E, deadline = ProgramEvent, _deadline()
    query = E.query.filter(E.is_deleted.is_(False), *_conditions(filters).values())

    order = {
        "deadline_asc": (deadline.asc().nullslast(), E.start_date.asc()),
        "deadline_desc": (deadline.desc().nullslast(), E.start_date.desc()),
        "period_asc": (E.start_date.asc(), E.end_date.asc()),
        "period_desc": (E.start_date.desc(), E.end_date.desc()),
        "title": (db.func.lower(E.event_title),),
    }[filters["sort"]]

    return query.order_by(*order, E.event_id.asc())


def schedule_list():
    """The main page; served by routes.program_activity_schedule."""
    filters = _list_filters()
    pagination = _list_query(filters).options(selectinload(ProgramEvent.notification_schedules)).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False
    )
    sent = event_reminders.sent_before({
        e.event_id: rules.submission_deadline(e.start_date, e.proposal_lead_days)
        for e in pagination.items if e.submission_status != STATUS_SUBMITTED})

    return render_template(
        "procurement_officer/program_activity_schedule.html",
        nav="program_activity_schedule",
        rows=[_row(e, sent) for e in pagination.items],
        pagination=pagination,
        filters=filters,
        has_filters=any(filters[k] for k in ("q", "date_from", "date_to", "status")),
        date_presets=_date_presets(),
        options=_filter_options(filters),
        sorts=SORTS,
    )


# ------------------------------------------------------------------ add event
def _render_event_form(values, unsaved=False):
    """unsaved: the form came back with what was entered (not saved), so leaving it asks first."""
    return render_template(
        "procurement_officer/event_form.html",
        nav="program_activity_schedule",
        unsaved=unsaved,
        **_form_context(values),
    )


@procurement_bp.route("/events/new", methods=["GET", "POST"])
@procurement_officer_required
def create_event():
    if request.method == "GET":
        return _render_event_form(_blank_values())

    try:
        data = _read_event_form()
        event = ProgramEvent(
            event_title=data["title"],
            event_description=data["description"],
            start_date=data["start"],
            end_date=data["end"],
            proposal_lead_days=data["lead"],
            submission_status=STATUS_PENDING,
        )
        event.notification_schedules = [ProcurementEventNotificationSchedule(days_offset=o) for o in data["offsets"]]
        db.session.add(event)
        db.session.flush()

        audit.log_event(
            "PROCUREMENT_EVENT_CREATED",
            category="USER",
            remarks=(
                f"Event {event.event_code}: {event.event_title}; {rules.period_label(event.start_date, event.end_date)}; "
                f"deadline {rules.submission_deadline(event.start_date, event.proposal_lead_days).isoformat()}; "
                f"{len(data['offsets'])} reminder(s)"
            ),
        )
        db.session.commit()
    except rules.ScheduleError as error:
        db.session.rollback()
        flash(str(error), "error")
        return _render_event_form(_posted_values(), unsaved=True)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to create event.")
        flash("Unable to save the event. Please try again.", "error")
        return _render_event_form(_posted_values(), unsaved=True)

    flash(f"Event {event.event_code} was created with a Pending status.", "success")
    return redirect(url_for("procurement.event_details", event_id=event.event_id))


# ------------------------------------------------------------------ event details
def _document_rows(event):
    rows = []
    for link in event.event_documents:
        document = link.document
        extension = _extension(document.file_name)
        try:
            size = (Path(current_app.root_path) / document.file_path).stat().st_size
        except OSError:
            size = None
        rows.append({
            "link": link,
            "document": document,
            "extension": extension.upper() or "FILE",
            "size": _format_size(size),
        })
    return rows


def _render_details(event, values=None, archived=None, open_edit=False, from_proposal=None):
    """archived: what the Archive adds (users/procurement_officer/archive.py archived_record); the event is then shown read-only.
    values: a form that came back unsaved. open_edit: opened with the edit form showing (Edit in the list).
    from_proposal: the proposal whose View event opened this page; Back then returns to that proposal."""
    row = _row(event)  # an archived event keeps its status (Due, Overdue, Due Soon) as it would be today
    deadline = row["deadline"]
    submitter = db.session.get(User, event.submitted_by) if event.submitted_by else None
    history = (
        Notification.query
        .filter_by(reference_type=event_reminders.REFERENCE_TYPE, reference_id=event.event_id, channel="SMS")
        .order_by(Notification.created_at.desc())
        .limit(20)
        .all()
    )
    schedules = [{
        "offset": s.days_offset,
        "label": rules.offset_label(s.days_offset),
        "kind": rules.offset_kind(s.days_offset),
        "date": rules.reminder_date(deadline, s.days_offset) if deadline else None,
    } for s in event.notification_schedules]

    can_edit = event.submission_status == STATUS_PENDING and not archived
    sms_ready, sms_reason = sms_service.availability()

    return render_template(
        "procurement_officer/event_details.html",
        nav="archive" if archived else "program_activity_schedule",
        archived=archived,
        row=row,
        event=event,
        submitter=submitter,
        schedules=schedules,
        documents=_document_rows(event),
        history=history,
        can_edit=can_edit,
        editing=can_edit and (values is not None or open_edit),
        unsaved=can_edit and values is not None,
        # Cancel goes back where the edit was started: the list, or the event's own page.
        cancel_url=url_for("procurement.program_activity_schedule") if open_edit else
        url_for("procurement.event_details", event_id=event.event_id),
        sms_ready=sms_ready,
        sms_reason=sms_reason,
        recipient_count=len(event_reminders.recipients()),
        allowed_extensions=ALLOWED_DOCUMENT_EXTENSIONS,
        max_mb=MAX_DOCUMENT_BYTES // (1024 * 1024),
        max_files=MAX_FILES_PER_UPLOAD,
        max_total=MAX_DOCUMENTS_PER_EVENT,
        proposals=proposal_rules.event_proposals(event.event_id),
        stamp=proposal_rules.format_stamp,
        from_proposal=from_proposal,
        **_form_context(values or _event_values(event), event.start_date),
    )


def proposal_back(event):
    """Opened from a proposal's View event (?proposal=, and from=update on its Update page): where Back returns,
    {"url", "label"}, or None.
    Only one of this event's own proposals counts. An archived proposal is returned to in the Archive, with the
    Archive list it was opened from (next)."""
    number = request.args.get("proposal", "")
    if not number.isdigit():
        return None
    proposal = ProcurementProposal.query.filter_by(proposal_id=int(number), event_id=event.event_id).first()
    if proposal is None or proposal.purged_at is not None:
        return None
    if proposal.is_deleted:
        archive = url_for("procurement.archive")
        back = request.args.get("next", "")
        url = url_for("procurement.archived_record", kind="proposals", record_id=proposal.proposal_id,
                      **({"next": back} if back.startswith(archive + "?") else {}))
    elif request.args.get("from") == "update":  # opened from the proposal's Update page
        return {"url": url_for("procurement.edit_proposal", proposal_id=proposal.proposal_id),
                "label": f"Update PROP NO. {proposal.proposal_code}"}
    else:
        url = url_for("procurement.proposal_details", proposal_id=proposal.proposal_id)
    return {"url": url, "label": f"PROP NO. {proposal.proposal_code}"}


@procurement_bp.route("/events/<int:event_id>/details")
@procurement_officer_required
def event_details(event_id):
    event = _get_event(event_id)
    return _render_details(event, open_edit=request.args.get("edit") == "1", from_proposal=proposal_back(event))


# ------------------------------------------------------------------ export of one event (documentation and proof)
def _creator(event):
    """Who added the event, from its Activity Log entry (events do not store it themselves)."""
    entry = (AdminActivityLog.query
             .filter(AdminActivityLog.action.in_(("PROCUREMENT_EVENT_CREATED", "PROCUREMENT_CREATE_EVENT")),
                     AdminActivityLog.remarks.like(like_pattern(f"Event {event.event_code}:")[1:]))
             .order_by(AdminActivityLog.created_at).first())
    return db.session.get(User, entry.administrator_id) if entry and entry.administrator_id else None


def event_record_html(event, archived=False):
    """The printable Event Record: overview, reminders, documents, proposals and reminder history."""
    row = _row(event)
    deadline = row["deadline"]
    schedules = [{
        "label": rules.offset_label(s.days_offset),
        "kind": rules.offset_kind(s.days_offset),
        "date": rules.reminder_date(deadline, s.days_offset) if deadline else None,
    } for s in event.notification_schedules]
    history = (Notification.query
               .filter_by(reference_type=event_reminders.REFERENCE_TYPE, reference_id=event.event_id, channel="SMS")
               .order_by(Notification.created_at).all())
    return render_template(
        "procurement_officer/event_record_print.html", event=event, row=row, schedules=schedules, documents=_document_rows(event),
        proposals=proposal_rules.event_proposals(event.event_id), history=history,
        submitter=db.session.get(User, event.submitted_by) if event.submitted_by else None, creator=_creator(event),
        stamp=proposal_rules.format_stamp, archived=archived, **record_print.page_context(),
    )


def send_event_record(event, archived=False):
    """The printable record, opened in its own tab (the event's page and the Archive)."""
    audit.record_event("PROCUREMENT_EVENT_EXPORTED", category="USER",
                       remarks=f"Event {event.event_code}: {event.event_title}; printable record")
    response = make_response(event_record_html(event, archived=archived))
    response.headers["Cache-Control"] = "no-store"
    return response


@procurement_bp.route("/events/<int:event_id>/record")
@procurement_officer_required
def event_record(event_id):
    return send_event_record(_get_event(event_id))


@procurement_bp.route("/events/<int:event_id>/details/update", methods=["POST"])
@procurement_officer_required
def update_event_schedule(event_id):
    event = _get_event(event_id)

    if event.submission_status != STATUS_PENDING:
        flash("A submitted event can no longer be edited.", "error")
        return redirect(url_for("procurement.event_details", event_id=event_id))

    try:
        data = _read_event_form()
    except rules.ScheduleError as error:
        flash(str(error), "error")
        return _render_details(event, _posted_values())

    old_deadline = rules.submission_deadline(event.start_date, event.proposal_lead_days)
    old_start = event.start_date
    changes = []

    if event.event_title != data["title"]:
        changes.append(f"title '{event.event_title}' -> '{data['title']}'")
    if (event.event_description or None) != data["description"]:
        changes.append("description updated")
    if (event.start_date, event.end_date) != (data["start"], data["end"]):
        changes.append(
            f"period {rules.period_label(event.start_date, event.end_date)} -> {rules.period_label(data['start'], data['end'])}"
        )
    if event.proposal_lead_days != data["lead"]:
        changes.append(f"lead time {event.proposal_lead_days} -> {data['lead']} days")

    try:
        event.event_title = data["title"]
        event.event_description = data["description"]
        event.start_date, event.end_date = data["start"], data["end"]
        event.proposal_lead_days = data["lead"]

        recalculate_activity_deadlines(event.event_id, old_start, data["start"])

        existing = {s.days_offset: s for s in event.notification_schedules}
        wanted = set(data["offsets"])
        for offset, schedule in existing.items():
            if offset not in wanted:
                db.session.delete(schedule)
        for offset in sorted(wanted - set(existing)):
            db.session.add(ProcurementEventNotificationSchedule(event_id=event.event_id, days_offset=offset))
        if wanted != set(existing):
            changes.append(f"reminders {sorted(existing)} -> {sorted(wanted)}")

        new_deadline = rules.submission_deadline(data["start"], data["lead"])

        if changes:
            audit.log_event(
                "PROCUREMENT_EVENT_UPDATED",
                category="USER",
                remarks=f"Event {event.event_code}: " + "; ".join(changes),
            )
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to update event %s.", event_id)
        flash("Unable to save the changes. Please try again.", "error")
        return redirect(url_for("procurement.event_details", event_id=event_id))

    if not changes:
        flash("No changes to save.", "info")
    elif new_deadline != old_deadline:
        flash(
            f"Event updated. The submission deadline is now {new_deadline.strftime('%B %d, %Y')}; "
            "reminders follow the new date.",
            "success",
        )
    else:
        flash("Event updated.", "success")

    return redirect(url_for("procurement.event_details", event_id=event_id))


# ------------------------------------------------------------------ documents
@procurement_bp.route("/events/<int:event_id>/documents", methods=["POST"])
@procurement_officer_required
def upload_event_documents(event_id):
    event = _lock_event(event_id)
    back = redirect(url_for("procurement.event_details", event_id=event_id) + "#documents")

    if event.submission_status != STATUS_PENDING:
        db.session.rollback()
        flash("Documents cannot be added after the proposal has been submitted.", "error")
        return back

    files = [f for f in request.files.getlist("documents") if f and f.filename]
    if not files:
        db.session.rollback()
        flash("Select at least one document to upload.", "error")
        return back
    if len(files) > MAX_FILES_PER_UPLOAD:
        db.session.rollback()
        flash(f"Upload at most {MAX_FILES_PER_UPLOAD} files at a time.", "error")
        return back
    if len(event.event_documents) + len(files) > MAX_DOCUMENTS_PER_EVENT:
        db.session.rollback()
        flash(f"An event can hold at most {MAX_DOCUMENTS_PER_EVENT} documents.", "error")
        return back

    # One verified Proposal No. per file, in the same order (document_upload.js). It becomes the PROP NO. on Submit.
    numbers = [n.strip() for n in request.form.getlist("proposal_number")]
    if len(numbers) != len(files):
        db.session.rollback()
        flash("Enter the Proposal No. of every document before uploading.", "error")
        return back

    saved_paths, names, problems, given = [], [], [], set()

    try:
        for storage, number in zip(files, numbers):
            try:
                name, extension = _validate_upload(storage)
            except rules.ScheduleError as error:
                problems.append(str(error))
                continue
            problem = number_rules.valid(number) or (
                f"Proposal No. {number} is given to more than one file." if number.upper() in given else None
            ) or _number_in_use(number)
            if problem:
                problems.append(f"\"{storage.filename}\" was not uploaded: {problem}")
                continue
            given.add(number.upper())

            stored = f"{uuid.uuid4().hex}.{extension}"
            destination = _document_directory() / stored
            storage.save(destination)
            saved_paths.append(destination)

            document = SharedDocument(file_name=name, file_path=DOCUMENT_FOLDER + stored)
            db.session.add(document)
            db.session.flush()
            db.session.add(ProcurementEventDocument(
                event_id=event.event_id, document_id=document.document_id, uploaded_by=current_user.id,
                proposal_number=number,
            ))
            names.append(f"{name} (Proposal No. {number})")

        if names:
            audit.log_event(
                "PROCUREMENT_EVENT_DOCUMENTS_ADDED",
                category="USER",
                remarks=f"Event {event.event_code}: " + ", ".join(names),
            )
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        for path in saved_paths:
            path.unlink(missing_ok=True)
        if isinstance(error, IntegrityError) and "proposal_number" in str(error.orig):
            flash("One of the Proposal Nos. was just used for another document. Nothing was uploaded; check the "
                  "numbers and try again.", "error")
            return back
        current_app.logger.exception("Unable to upload event documents.")
        flash("Unable to upload the documents. Please try again.", "error")
        return back

    for problem in problems:
        flash(problem, "error")
    if names:
        flash(f"{len(names)} document{'s' if len(names) != 1 else ''} uploaded. The proposal is not submitted yet.", "success")

    return back


@procurement_bp.route("/events/<int:event_id>/documents/<int:event_document_id>")
@procurement_officer_required
def view_event_document(event_id, event_document_id):
    link = db.session.get(ProcurementEventDocument, event_document_id)
    if link is None or link.event_id != event_id:
        abort(404)

    directory, filename, path = _stored_file(link.document)
    if request.args.get("preview") == "1":  # a Word or Excel file from before uploads were PDF only, as a page in the file viewer
        return document_preview.respond(path, link.document.file_name)
    extension = _extension(filename)
    mimetype = MIME_TYPES.get(extension)
    if mimetype is None:
        abort(415)

    as_attachment = request.args.get("download") == "1" or extension not in INLINE_EXTENSIONS
    response = send_from_directory(
        str(directory),
        filename,
        mimetype=mimetype,
        as_attachment=as_attachment,
        download_name=secure_filename(link.document.file_name) or filename,
        conditional=True,
        max_age=0,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"  # shown inside the file viewer
    response.headers["Cache-Control"] = "no-store"
    return response


def _number_in_use(number, skip_document_id=None):
    """Why a Proposal No. cannot be used again (it is a PROP NO., or another document has it), or None. Letter case
    does not matter: 2027-CCSFP-03 and 2027-ccsfp-03 are the same number."""
    key = number.upper()
    proposal = ProcurementProposal.query.filter(func.upper(ProcurementProposal.proposal_code) == key).first()
    if proposal is not None:
        return f"Proposal No. {number} already exists as PROP NO. {proposal.proposal_code}."
    query = (db.session.query(ProgramEvent.event_code)
             .join(ProcurementEventDocument, ProcurementEventDocument.event_id == ProgramEvent.event_id)
             .filter(func.upper(ProcurementEventDocument.proposal_number) == key))
    if skip_document_id is not None:
        query = query.filter(ProcurementEventDocument.event_document_id != skip_document_id)
    used = query.first()
    if used is not None:
        return f"Proposal No. {number} is already given to a document of Event {used[0]}."
    return None


@procurement_bp.route("/events/<int:event_id>/documents/proposal-numbers", methods=["POST"])
@procurement_officer_required
@limiter.limit("60 per hour")  # reading scans is heavy work
def read_proposal_numbers(event_id):
    """Read the Proposal No. of the chosen files before they are uploaded, for the Procurement Officer to verify
    (document_upload.js). Nothing is saved; the upload itself is logged. A password-protected PDF gives a "locked"
    result: the file is sent again alone with its password (form: password; never logged or kept)."""
    _get_event(event_id)
    g.audit_logged = True
    files = [f for f in request.files.getlist("documents") if f and f.filename]
    if not files or len(files) > MAX_FILES_PER_UPLOAD:
        return jsonify(error=f"Choose 1 to {MAX_FILES_PER_UPLOAD} files."), 400
    results = []
    for storage in files:
        shown = storage.filename.replace("\\", "/").rsplit("/", 1)[-1]
        try:
            name, _ = _validate_upload(storage)
        except rules.ScheduleError as error:
            results.append({"file_name": shown, "number": "", "status": "missing", "message": str(error)})
            continue
        result = number_rules.read_number(name, storage.read(MAX_DOCUMENT_BYTES + 1),
                                          password=request.form.get("password") or None)
        if result["number"]:
            in_use = _number_in_use(result["number"])
            if in_use:
                result.update(status="duplicate", message=in_use)
        results.append(dict(result, file_name=shown))
    response = jsonify(results=results)
    response.headers["Cache-Control"] = "no-store"
    return response


@procurement_bp.route("/events/<int:event_id>/documents/proposal-numbers/check", methods=["POST"])
@procurement_officer_required
@limiter.limit("600 per hour")
def check_proposal_numbers(event_id):
    """Whether typed Proposal Nos. can be used: {number: problem or ""}. Nothing is saved."""
    _get_event(event_id)
    g.audit_logged = True
    numbers = [n.strip() for n in request.form.getlist("number")][:MAX_FILES_PER_UPLOAD]
    skip = request.form.get("document", type=int)
    response = jsonify(problems={n: number_rules.valid(n) or _number_in_use(n, skip) or "" for n in numbers})
    response.headers["Cache-Control"] = "no-store"
    return response


@procurement_bp.route("/events/<int:event_id>/documents/<int:event_document_id>/number", methods=["POST"])
@procurement_officer_required
def set_document_number(event_id, event_document_id):
    """Enter the Proposal No. of an uploaded document that has none, while the event is not submitted. Once set, it cannot be changed:
    a wrong one is corrected by deleting the document and uploading it again."""
    event = _lock_event(event_id)
    link = db.session.get(ProcurementEventDocument, event_document_id)
    back = redirect(url_for("procurement.event_details", event_id=event_id) + "#documents")
    if link is None or link.event_id != event_id:
        abort(404)
    if event.submission_status != STATUS_PENDING:
        db.session.rollback()
        flash("The Proposal No. of a submitted document is its PROP NO. and cannot be changed here.", "error")
        return back
    if link.proposal_number:
        db.session.rollback()
        flash("The Proposal No. of an uploaded document cannot be changed. If it is wrong, delete the document and upload it again.", "error")
        return back
    number = request.form.get("proposal_number", "").strip()
    problem = number_rules.valid(number) or _number_in_use(number, link.event_document_id)
    if problem:
        db.session.rollback()
        flash(problem, "error")
        return back
    try:
        link.proposal_number = number
        audit.log_event("PROCUREMENT_EVENT_DOCUMENT_NUMBER_SET", category="USER",
                        remarks=f"Event {event.event_code}: {link.document.file_name}; Proposal No. none -> {number}")
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        if isinstance(error, IntegrityError):
            flash(f"Proposal No. {number} was just given to another document.", "error")
        else:
            current_app.logger.exception("Unable to set a Proposal No.")
            flash("Unable to save the Proposal No. Please try again.", "error")
        return back
    flash(f"Proposal No. {number} saved for \"{link.document.file_name}\".", "success")
    return back


@procurement_bp.route("/events/<int:event_id>/documents/<int:event_document_id>/delete", methods=["POST"])
@procurement_officer_required
def delete_event_document(event_id, event_document_id):
    event = _lock_event(event_id)
    link = db.session.get(ProcurementEventDocument, event_document_id)
    back = redirect(url_for("procurement.event_details", event_id=event_id) + "#documents")

    if link is None or link.event_id != event_id:
        abort(404)
    if event.submission_status != STATUS_PENDING:
        db.session.rollback()
        flash("Documents of a submitted proposal are kept as submitted and cannot be removed.", "error")
        return back

    document = link.document
    name = document.file_name
    path = Path(current_app.root_path) / document.file_path

    try:
        db.session.delete(link)
        db.session.flush()
        db.session.delete(document)
        audit.log_event("PROCUREMENT_EVENT_DOCUMENT_REMOVED", category="USER", remarks=f"Event {event.event_code}: {name}")
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception("Unable to remove event document.")
        flash("Unable to remove the document. Please try again.", "error")
        return back

    path.unlink(missing_ok=True)
    flash(f"\"{name}\" was removed.", "success")
    return back


# ------------------------------------------------------------------ submit
def _lock_event(event_id):
    """The event, locked until commit: two people (or a double click) cannot change or submit it at once."""
    _get_event(event_id)
    return db.session.get(ProgramEvent, event_id, with_for_update=True, populate_existing=True)


@procurement_bp.route("/events/<int:event_id>/submit", methods=["POST"])
@procurement_officer_required
def submit_event(event_id):
    """Submit the event: each uploaded document becomes a proposal in Proposal Management."""
    back = redirect(url_for("procurement.event_details", event_id=event_id))

    try:
        event = _lock_event(event_id)
        if event.submission_status == STATUS_SUBMITTED:
            db.session.rollback()
            flash("This proposal has already been submitted.", "info")
            return back
        if not proposal_rules.valid_event_documents(event):
            db.session.rollback()
            flash("Upload at least one valid proposal document before submitting.", "error")
            return redirect(url_for("procurement.event_details", event_id=event_id) + "#documents")
        unnumbered = [d.document.file_name for d in proposal_rules.valid_event_documents(event) if not d.proposal_number]
        if unnumbered:
            db.session.rollback()
            flash("Enter the Proposal No. of every document before submitting: " + ", ".join(unnumbered) + ".", "error")
            return redirect(url_for("procurement.event_details", event_id=event_id) + "#documents")

        event.submission_status = STATUS_SUBMITTED
        event.submitted_at = utcnow()
        event.submitted_by = current_user.id
        # Same transaction as the event's new status.
        proposals = proposal_rules.create_proposals_for_event(event, current_user)
        office = proposal_rules.default_office().office_name
        for proposal in proposals:
            audit.log_event(
                "PROCUREMENT_PROPOSAL_CREATED",
                category="USER",
                remarks=f"PROP NO. {proposal.proposal_code} created from Event {event.event_code}: {event.event_title} (document {proposal.event_document_id}); office {office}",
            )
        audit.log_event(
            "PROCUREMENT_EVENT_SUBMITTED",
            category="USER",
            remarks=f"Event {event.event_code}: {event.event_title}; {len(event.event_documents)} document(s)",
        )
        db.session.commit()
    except HTTPException:
        raise
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        if isinstance(error, IntegrityError) and "proposal_code" in str(error.orig):
            flash("A Proposal No. of this event is already used as a PROP NO. Delete that document, upload it again with "
                  "the right number, then submit.", "error")
            return redirect(url_for("procurement.event_details", event_id=event_id) + "#documents")
        current_app.logger.exception("Unable to submit event %s.", event_id)
        flash("Unable to submit the proposal. Please try again.", "error")
        return back

    flash(
        f"The proposal for \"{event.event_title}\" was submitted. "
        f"{len(proposals)} proposal{'s' if len(proposals) != 1 else ''} created in Proposal Management.",
        "success",
    )
    return back
