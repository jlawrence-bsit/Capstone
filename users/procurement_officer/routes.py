
"""Procurement Officer schedule and proposal routes."""

import re
from datetime import date, datetime, timedelta

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user

from auth.authentication import procurement_officer_required
from database.connection import db
from database.models import (
    Department,
    ProgramEvent,
    ProcurementActivity,
    ProcurementActivityDepartment,
    ProcurementActivityHistory,
    ProcurementProposal,
    ProcurementProposalVersion,
    ProcurementProposalReview,
    ProcurementNotificationSetting,
)

from . import procurement_bp


ACTIVITY_STATUSES = {
    "DRAFT",
    "ACTIVE",
    "COMPLETED",
    "CANCELLED",
}

PROPOSAL_STATUSES = {
    "PENDING",
    "SUBMITTED",
    "UNDER_REVIEW",
    "FOR_REVISION",
    "RESUBMITTED",
    "ACCEPTED",
    "REJECTED",
}

REVIEW_STATUSES = {
    "ACCEPTED",
    "FOR_REVISION",
    "REJECTED",
}


# Schedule helpers

def _record_activity_history(
    activity_id,
    action_type,
    field_name=None,
    old_value=None,
    new_value=None,
    remarks=None,
):
    db.session.add(
        ProcurementActivityHistory(
            activity_id=activity_id,
            changed_by=current_user.id,
            action_type=action_type,
            field_name=field_name,
            old_value=(
                str(old_value) if old_value is not None else None
            ),
            new_value=(
                str(new_value) if new_value is not None else None
            ),
            remarks=remarks,
        )
    )


def _event_redirect(event_id):
    return redirect(
        url_for(
            "procurement.event_management",
            event_id=event_id,
        )
    )


def _automatic_submission_deadline(event_start_date, lead_days):
    deadline_date = event_start_date - timedelta(days=lead_days)

    return datetime.combine(
        deadline_date,
        datetime.max.time(),
    )


def recalculate_activity_deadlines(event_id, old_start_date, new_start_date):
    """Keep the departmental activities of an event in step when its start date moves.
    Automatic deadlines are recalculated; manual ones are preserved and flagged for review."""
    if old_start_date == new_start_date:
        return

    related_activities = (
        ProcurementActivity.query
        .filter_by(event_id=event_id)
        .all()
    )

    for activity in related_activities:
        old_deadline = activity.submission_deadline

        if activity.deadline_is_manual:
            activity.deadline_needs_review = True

            _record_activity_history(
                activity.activity_id,
                "DEADLINE_REVIEW_REQUIRED",
                field_name="submission_deadline",
                old_value=old_deadline,
                new_value=old_deadline,
                remarks=(
                    "The event start date changed. "
                    "The manually configured deadline "
                    "was preserved and requires review."
                ),
            )
        else:
            lead_days = (
                activity.proposal_lead_days or 0
            )

            activity.submission_deadline = (
                _automatic_submission_deadline(
                    new_start_date,
                    lead_days,
                )
            )
            activity.deadline_needs_review = False

            _record_activity_history(
                activity.activity_id,
                "DEADLINE_RECALCULATED",
                field_name="submission_deadline",
                old_value=old_deadline,
                new_value=activity.submission_deadline,
                remarks=(
                    "Automatically recalculated because "
                    "the event start date changed."
                ),
            )


def _parse_submission_deadline(value):
    if not value:
        return None

    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(
            "Invalid proposal submission deadline."
        )


def _parse_lead_days(value):
    try:
        lead_days = int(value or 0)
    except (ValueError, TypeError):
        raise ValueError(
            "Proposal lead time must be a whole number."
        )

    if lead_days < 0:
        raise ValueError(
            "Proposal lead time cannot be negative."
        )

    return lead_days


def _parse_reminder_days(values):
    reminder_days = set()

    for value in values:
        for item in re.split(
            r"[,;\s]+",
            str(value or "").strip(),
        ):
            if not item:
                continue

            try:
                days = int(item)
            except (ValueError, TypeError):
                raise ValueError(
                    "Enter valid reminder intervals."
                )

            if days <= 0:
                raise ValueError(
                    "Reminder intervals must be greater than zero."
                )

            if days > 365:
                raise ValueError(
                    "Reminder intervals cannot exceed 365 days."
                )

            reminder_days.add(days)

    return sorted(reminder_days, reverse=True)


def _parse_email(value, field_label, required=False):
    email = (value or "").strip()

    if not email:
        if required:
            raise ValueError(f"{field_label} is required.")
        return None

    email_pattern = (
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
        r"@[A-Za-z0-9]"
        r"(?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
        r"(?:\.[A-Za-z0-9]"
        r"(?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
    )

    if len(email) > 255 or not re.fullmatch(
        email_pattern,
        email,
    ):
        raise ValueError(f"Enter a valid {field_label.lower()}.")

    return email


def _parse_email_list(values):
    emails = set()

    for value in values:
        for item in (value or "").split(","):
            email = _parse_email(
                item,
                "Procurement Officer email address",
            )

            if email:
                emails.add(email)

    return sorted(emails)


def _parse_department_ids(values):
    selected_ids = set()

    for value in values:
        try:
            department_id = int(value)
        except (ValueError, TypeError):
            raise ValueError("Invalid department selection.")

        if department_id <= 0:
            raise ValueError("Invalid department selection.")

        selected_ids.add(department_id)

    if not selected_ids:
        raise ValueError(
            "Select at least one participating department."
        )

    valid_ids = {
        department.department_id
        for department in Department.query.filter(
            Department.department_id.in_(selected_ids)
        ).all()
    }

    if valid_ids != selected_ids:
        raise ValueError(
            "One or more selected departments are invalid."
        )

    return selected_ids


def _get_or_create_notification_setting(activity_department_id):
    setting = ProcurementNotificationSetting.query.filter_by(
        activity_department_id=activity_department_id
    ).first()

    if setting is None:
        setting = ProcurementNotificationSetting(
            activity_department_id=activity_department_id,
            email_notifications_enabled=True,
            deadline_reminders_enabled=True,
            overdue_notifications_enabled=True,
            deadline_change_notifications_enabled=True,
            proposal_requirement_change_notifications_enabled=True,
            proposal_submission_notifications_enabled=True,
            notify_procurement_officer=False,
            reminder_days_before=[],
            procurement_officer_emails=[],
        )

        db.session.add(setting)
        db.session.flush()

    return setting


def _create_department_assignment(activity, department_id):
    assignment = ProcurementActivityDepartment(
        activity_id=activity.activity_id,
        department_id=department_id,
        proposal_required=True,
    )

    db.session.add(assignment)
    db.session.flush()

    proposal = ProcurementProposal(
        activity_department_id=assignment.activity_department_id,
        proposal_status="PENDING",
    )

    db.session.add(proposal)

    _get_or_create_notification_setting(
        assignment.activity_department_id
    )

    return assignment


def _sync_activity_departments(activity, selected_department_ids):
    existing_assignments = (
        ProcurementActivityDepartment.query
        .filter_by(activity_id=activity.activity_id)
        .all()
    )

    existing_by_department = {
        assignment.department_id: assignment
        for assignment in existing_assignments
    }

    for department_id in selected_department_ids:
        assignment = existing_by_department.get(department_id)

        if assignment is None:
            _create_department_assignment(
                activity,
                department_id,
            )

            _record_activity_history(
                activity.activity_id,
                "DEPARTMENT_ADDED",
                field_name="department_id",
                new_value=department_id,
            )

        elif not assignment.proposal_required:
            assignment.proposal_required = True

            _record_activity_history(
                activity.activity_id,
                "PROPOSAL_REQUIREMENT_UPDATED",
                field_name="proposal_required",
                old_value=False,
                new_value=True,
                remarks=(
                    "The department was added back to the activity."
                ),
            )

        _get_or_create_notification_setting(
            assignment.activity_department_id
        )

    for assignment in existing_assignments:
        if assignment.department_id in selected_department_ids:
            continue

        proposal = ProcurementProposal.query.filter_by(
            activity_department_id=assignment.activity_department_id
        ).first()

        if proposal:
            if assignment.proposal_required:
                assignment.proposal_required = False

                _record_activity_history(
                    activity.activity_id,
                    "PROPOSAL_REQUIREMENT_UPDATED",
                    field_name="proposal_required",
                    old_value=True,
                    new_value=False,
                    remarks=(
                        "Department was removed from the activity "
                        "selection. Existing proposal records were preserved."
                    ),
                )
        else:
            department_id = assignment.department_id

            db.session.delete(assignment)

            _record_activity_history(
                activity.activity_id,
                "DEPARTMENT_REMOVED",
                field_name="department_id",
                old_value=department_id,
            )


def _get_event_workspace_data(event):
    departments = (
        Department.query
        .order_by(Department.department_name)
        .all()
    )

    activities = (
        ProcurementActivity.query
        .filter_by(event_id=event.event_id)
        .order_by(ProcurementActivity.created_at.desc())
        .all()
    )

    activity_ids = [
        activity.activity_id for activity in activities
    ]

    activity_departments = []
    proposals = []
    histories = []

    if activity_ids:
        activity_departments = (
            ProcurementActivityDepartment.query
            .filter(
                ProcurementActivityDepartment.activity_id.in_(
                    activity_ids
                )
            )
            .order_by(
                ProcurementActivityDepartment.created_at
            )
            .all()
        )

        activity_department_ids = [
            item.activity_department_id
            for item in activity_departments
        ]

        if activity_department_ids:
            proposals = (
                ProcurementProposal.query
                .filter(
                    ProcurementProposal.activity_department_id.in_(
                        activity_department_ids
                    )
                )
                .all()
            )

        histories = (
            ProcurementActivityHistory.query
            .filter(
                ProcurementActivityHistory.activity_id.in_(
                    activity_ids
                )
            )
            .order_by(
                ProcurementActivityHistory.created_at.desc()
            )
            .all()
        )

    proposal_map = {
        proposal.activity_department_id: proposal
        for proposal in proposals
    }

    notification_settings = (
        ProcurementNotificationSetting.query
        .filter(
            ProcurementNotificationSetting.activity_department_id.in_(
                [
                    item.activity_department_id
                    for item in activity_departments
                ]
            )
        )
        .all()
        if activity_departments
        else []
    )

    notification_settings_map = {
        setting.activity_department_id: setting
        for setting in notification_settings
    }

    departments_by_activity = {}

    for item in activity_departments:
        departments_by_activity.setdefault(
            item.activity_id,
            [],
        ).append(item)

    histories_by_activity = {}

    for history in histories:
        histories_by_activity.setdefault(
            history.activity_id,
            [],
        ).append(history)

    proposal_required_count = sum(
        1 for assignment in activity_departments
        if assignment.proposal_required
    )

    return {
        "departments": departments,
        "activities": activities,
        "activity_departments": activity_departments,
        "proposals": proposals,
        "proposal_map": proposal_map,
        "notification_settings_map": notification_settings_map,
        "departments_by_activity": departments_by_activity,
        "histories": histories,
        "histories_by_activity": histories_by_activity,
        "proposal_required_count": proposal_required_count,
    }


# Program and activity schedule

@procurement_bp.route("/")
@procurement_officer_required
def program_activity_schedule():
    from .event_schedule import schedule_list

    return schedule_list()


# Event management workspace

@procurement_bp.route(
    "/events/<int:event_id>",
    methods=["GET", "POST"],
)
@procurement_officer_required
def event_management(event_id):
    event = db.session.get(
        ProgramEvent,
        event_id,
    )

    if event is None or event.is_deleted:
        abort(404)

    if request.method == "GET":
        # One page per event: Event Details (view, submit and edit).
        return redirect(url_for("procurement.event_details", event_id=event_id))

    if request.method == "POST":
        action = request.form.get(
            "action", ""
        ).strip().lower()

        try:
            if action == "update_event":
                title = request.form.get(
                    "event_title", ""
                ).strip()
                description = request.form.get(
                    "event_description", ""
                ).strip()
                event_type = request.form.get(
                    "event_type", ""
                ).strip()
                department_value = request.form.get(
                    "department_id", ""
                ).strip()
                academic_year = request.form.get(
                    "academic_year", ""
                ).strip()

                start_date = datetime.strptime(
                    request.form.get("start_date", ""),
                    "%Y-%m-%d",
                ).date()

                end_date = datetime.strptime(
                    request.form.get("end_date", ""),
                    "%Y-%m-%d",
                ).date()

                if not title:
                    raise ValueError("Event Title is required.")

                if end_date < start_date:
                    raise ValueError(
                        "End Date cannot be before Start Date."
                    )

                department_id = None

                if department_value:
                    try:
                        selected_department_id = int(department_value)
                    except ValueError:
                        raise ValueError(
                            "Please select a valid department."
                        )

                    department = db.session.get(
                        Department,
                        selected_department_id,
                    )

                    if department is None:
                        raise ValueError(
                            "Please select a valid department."
                        )

                    department_id = department.department_id

                old_start_date = event.start_date

                event.event_title = title
                event.event_description = description or None
                event.event_type = event_type or None
                event.department_id = department_id
                event.start_date = start_date
                event.end_date = end_date
                event.academic_year = academic_year or None

                recalculate_activity_deadlines(
                    event.event_id, old_start_date, start_date
                )

                db.session.commit()

                flash(
                    "Event information updated successfully.",
                    "success",
                )

            elif action == "create_activity":
                title = request.form.get(
                    "activity_title", ""
                ).strip()
                description = request.form.get(
                    "activity_description", ""
                ).strip()
                lead_days_value = request.form.get(
                    "proposal_lead_days", "0"
                ).strip()
                deadline_value = request.form.get(
                    "submission_deadline", ""
                ).strip()
                department_values = request.form.getlist(
                    "department_ids"
                )

                if not title:
                    raise ValueError(
                        "Activity Title is required."
                    )

                proposal_lead_days = _parse_lead_days(
                    lead_days_value
                )

                manual_deadline = _parse_submission_deadline(
                    deadline_value
                )

                selected_department_ids = _parse_department_ids(
                    department_values
                )

                deadline_is_manual = manual_deadline is not None

                submission_deadline = (
                    manual_deadline
                    if deadline_is_manual
                    else _automatic_submission_deadline(
                        event.start_date,
                        proposal_lead_days,
                    )
                )

                activity = ProcurementActivity(
                    event_id=event.event_id,
                    activity_title=title,
                    activity_description=description or None,
                    proposal_lead_days=proposal_lead_days,
                    submission_deadline=submission_deadline,
                    deadline_is_manual=deadline_is_manual,
                    deadline_needs_review=False,
                    reminder_days_before=[],
                    activity_status="DRAFT",
                    created_by=current_user.id,
                )

                db.session.add(activity)
                db.session.flush()

                for department_id in sorted(
                    selected_department_ids
                ):
                    _create_department_assignment(
                        activity,
                        department_id,
                    )

                _record_activity_history(
                    activity.activity_id,
                    "CREATED",
                    remarks="Procurement activity created.",
                )

                _record_activity_history(
                    activity.activity_id,
                    "DEADLINE_CONFIGURED",
                    field_name="submission_deadline",
                    new_value=submission_deadline,
                    remarks=(
                        "Manual deadline configured."
                        if deadline_is_manual
                        else (
                            f"Automatic deadline calculated using "
                            f"{proposal_lead_days} lead days."
                        )
                    ),
                )

                db.session.commit()

                flash(
                    "Procurement activity created successfully.",
                    "success",
                )

            elif action == "update_activity":
                activity_id = request.form.get(
                    "activity_id",
                    type=int,
                )

                activity = db.session.get(
                    ProcurementActivity,
                    activity_id,
                )

                if (
                    activity is None
                    or activity.event_id != event.event_id
                ):
                    abort(404)

                title = request.form.get(
                    "activity_title", ""
                ).strip()
                description = request.form.get(
                    "activity_description", ""
                ).strip()
                lead_days_value = request.form.get(
                    "proposal_lead_days", "0"
                ).strip()
                deadline_value = request.form.get(
                    "submission_deadline", ""
                ).strip()

                if not title:
                    raise ValueError(
                        "Activity Title is required."
                    )

                new_lead_days = _parse_lead_days(
                    lead_days_value
                )

                new_manual_deadline = _parse_submission_deadline(
                    deadline_value
                )

                selected_department_ids = _parse_department_ids(
                    request.form.getlist("department_ids")
                )

                old_title = activity.activity_title
                old_description = activity.activity_description
                old_lead_days = activity.proposal_lead_days
                old_deadline = activity.submission_deadline

                activity.activity_title = title
                activity.activity_description = description or None
                activity.proposal_lead_days = new_lead_days

                if new_manual_deadline is not None:
                    activity.submission_deadline = (
                        new_manual_deadline
                    )
                    activity.deadline_is_manual = True
                    activity.deadline_needs_review = False
                else:
                    activity.submission_deadline = (
                        _automatic_submission_deadline(
                            event.start_date,
                            new_lead_days,
                        )
                    )
                    activity.deadline_is_manual = False
                    activity.deadline_needs_review = False

                if old_title != title:
                    _record_activity_history(
                        activity.activity_id,
                        "ACTIVITY_UPDATED",
                        field_name="activity_title",
                        old_value=old_title,
                        new_value=title,
                    )

                if old_description != activity.activity_description:
                    _record_activity_history(
                        activity.activity_id,
                        "ACTIVITY_UPDATED",
                        field_name="activity_description",
                        old_value=old_description,
                        new_value=activity.activity_description,
                    )

                if old_lead_days != new_lead_days:
                    _record_activity_history(
                        activity.activity_id,
                        "ACTIVITY_UPDATED",
                        field_name="proposal_lead_days",
                        old_value=old_lead_days,
                        new_value=new_lead_days,
                    )

                if old_deadline != activity.submission_deadline:
                    _record_activity_history(
                        activity.activity_id,
                        "DEADLINE_UPDATED",
                        field_name="submission_deadline",
                        old_value=old_deadline,
                        new_value=activity.submission_deadline,
                        remarks=(
                            "Manual submission deadline updated."
                            if activity.deadline_is_manual
                            else "Automatic deadline recalculated."
                        ),
                    )

                _sync_activity_departments(
                    activity,
                    selected_department_ids,
                )

                db.session.commit()

                flash(
                    "Procurement activity configuration updated.",
                    "success",
                )

            elif action == "update_activity_status":
                activity_id = request.form.get(
                    "activity_id",
                    type=int,
                )
                new_status = request.form.get(
                    "activity_status", ""
                ).strip().upper()

                activity = db.session.get(
                    ProcurementActivity,
                    activity_id,
                )

                if (
                    activity is None
                    or activity.event_id != event.event_id
                ):
                    abort(404)

                if new_status not in ACTIVITY_STATUSES:
                    raise ValueError(
                        "Invalid procurement activity status."
                    )

                old_status = activity.activity_status
                activity.activity_status = new_status

                _record_activity_history(
                    activity.activity_id,
                    "STATUS_UPDATED",
                    field_name="activity_status",
                    old_value=old_status,
                    new_value=new_status,
                )

                db.session.commit()

                flash(
                    "Procurement activity status updated.",
                    "success",
                )

            elif action == "update_proposal_requirement":
                activity_department_id = request.form.get(
                    "activity_department_id",
                    type=int,
                )

                activity_department = db.session.get(
                    ProcurementActivityDepartment,
                    activity_department_id,
                )

                if activity_department is None:
                    abort(404)

                activity = db.session.get(
                    ProcurementActivity,
                    activity_department.activity_id,
                )

                if (
                    activity is None
                    or activity.event_id != event.event_id
                ):
                    abort(404)

                requirement_value = request.form.get(
                    "proposal_required", ""
                ).strip().lower()

                if requirement_value not in {
                    "1",
                    "0",
                    "true",
                    "false",
                }:
                    raise ValueError(
                        "Select a valid proposal requirement."
                    )

                new_requirement = requirement_value in {
                    "1",
                    "true",
                }

                old_requirement = (
                    activity_department.proposal_required
                )

                if new_requirement and not old_requirement:
                    if not (
                        activity_department.event_head_name or ""
                    ).strip():
                        raise ValueError(
                            "Set the Event Head name before requiring a proposal."
                        )

                    if not (
                        activity_department.event_head_email or ""
                    ).strip():
                        raise ValueError(
                            "Set the Event Head email address before requiring a proposal."
                        )

                activity_department.proposal_required = (
                    new_requirement
                )

                if old_requirement != new_requirement:
                    _record_activity_history(
                        activity.activity_id,
                        "PROPOSAL_REQUIREMENT_UPDATED",
                        field_name="proposal_required",
                        old_value=old_requirement,
                        new_value=new_requirement,
                        remarks=(
                            "Proposal submission is required."
                            if new_requirement
                            else "Proposal submission is not required."
                        ),
                    )

                db.session.commit()

                flash(
                    "Department proposal requirement updated.",
                    "success",
                )

            elif action == "update_representative":
                activity_department_id = request.form.get(
                    "activity_department_id",
                    type=int,
                )

                activity_department = db.session.get(
                    ProcurementActivityDepartment,
                    activity_department_id,
                )

                if activity_department is None:
                    abort(404)

                activity = db.session.get(
                    ProcurementActivity,
                    activity_department.activity_id,
                )

                if (
                    activity is None
                    or activity.event_id != event.event_id
                ):
                    abort(404)

                event_head_name = request.form.get(
                    "event_head_name",
                    "",
                ).strip()

                event_head_email = _parse_email(
                    request.form.get("event_head_email"),
                    "Event Head email address",
                    required=activity_department.proposal_required,
                )

                if (
                    activity_department.proposal_required
                    and not event_head_name
                ):
                    raise ValueError(
                        "Event Head name is required when a proposal is required."
                    )

                representative_fields = {
                    "event_head_name": event_head_name or None,
                    "event_head_email": event_head_email,
                }

                for field_name, new_value in representative_fields.items():
                    old_value = getattr(
                        activity_department,
                        field_name,
                    )

                    if old_value != new_value:
                        setattr(
                            activity_department,
                            field_name,
                            new_value,
                        )

                        _record_activity_history(
                            activity.activity_id,
                            "EVENT_HEAD_UPDATED",
                            field_name=field_name,
                            old_value=old_value,
                            new_value=new_value,
                        )

                db.session.commit()

                flash(
                    "Event Head contact information updated.",
                    "success",
                )

            elif action == "update_notification_settings":
                activity_department_id = request.form.get(
                    "activity_department_id",
                    type=int,
                )

                assignment = db.session.get(
                    ProcurementActivityDepartment,
                    activity_department_id,
                )

                if assignment is None:
                    abort(404)

                activity = db.session.get(
                    ProcurementActivity,
                    assignment.activity_id,
                )

                if (
                    activity is None
                    or activity.event_id != event.event_id
                ):
                    abort(404)

                setting = _get_or_create_notification_setting(
                    assignment.activity_department_id
                )

                boolean_fields = {
                    "email_notifications_enabled": (
                        "email_notifications_enabled"
                    ),
                    "deadline_reminders_enabled": (
                        "deadline_reminders_enabled"
                    ),
                    "overdue_notifications_enabled": (
                        "overdue_notifications_enabled"
                    ),
                    "deadline_change_notifications_enabled": (
                        "deadline_change_notifications_enabled"
                    ),
                    "proposal_requirement_change_notifications_enabled": (
                        "proposal_requirement_change_notifications_enabled"
                    ),
                    "proposal_submission_notifications_enabled": (
                        "proposal_submission_notifications_enabled"
                    ),
                    "notify_procurement_officer": (
                        "notify_procurement_officer"
                    ),
                }

                for form_name, model_field in boolean_fields.items():
                    old_value = getattr(setting, model_field)
                    new_value = request.form.get(form_name) == "on"

                    if old_value != new_value:
                        setattr(setting, model_field, new_value)

                        _record_activity_history(
                            activity.activity_id,
                            "NOTIFICATION_SETTING_UPDATED",
                            field_name=model_field,
                            old_value=old_value,
                            new_value=new_value,
                        )

                reminder_days = _parse_reminder_days(
                    request.form.getlist("reminder_days_before")
                )

                old_reminder_days = (
                    setting.reminder_days_before or []
                )

                if sorted(old_reminder_days) != sorted(reminder_days):
                    setting.reminder_days_before = reminder_days

                    _record_activity_history(
                        activity.activity_id,
                        "NOTIFICATION_SETTING_UPDATED",
                        field_name="reminder_days_before",
                        old_value=old_reminder_days,
                        new_value=reminder_days,
                    )

                overdue_interval_value = request.form.get(
                    "overdue_reminder_interval_days",
                    "",
                ).strip()

                if overdue_interval_value:
                    try:
                        overdue_interval = int(
                            overdue_interval_value
                        )
                    except (ValueError, TypeError):
                        raise ValueError(
                            "Overdue reminder interval must be a whole number."
                        )

                    if not 1 <= overdue_interval <= 365:
                        raise ValueError(
                            "Overdue reminder interval must be between 1 and 365 days."
                        )
                else:
                    overdue_interval = None

                if (
                    setting.overdue_notifications_enabled
                    and overdue_interval is None
                ):
                    raise ValueError(
                        "Enter an overdue reminder interval or disable overdue notifications."
                    )

                old_overdue_interval = (
                    setting.overdue_reminder_interval_days
                )

                if old_overdue_interval != overdue_interval:
                    setting.overdue_reminder_interval_days = (
                        overdue_interval
                    )

                    _record_activity_history(
                        activity.activity_id,
                        "NOTIFICATION_SETTING_UPDATED",
                        field_name="overdue_reminder_interval_days",
                        old_value=old_overdue_interval,
                        new_value=overdue_interval,
                    )

                procurement_officer_emails = _parse_email_list(
                    request.form.getlist(
                        "procurement_officer_emails"
                    )
                )

                old_emails = (
                    setting.procurement_officer_emails or []
                )

                if sorted(old_emails) != sorted(
                    procurement_officer_emails
                ):
                    setting.procurement_officer_emails = (
                        procurement_officer_emails
                    )

                    _record_activity_history(
                        activity.activity_id,
                        "NOTIFICATION_SETTING_UPDATED",
                        field_name="procurement_officer_emails",
                        old_value=old_emails,
                        new_value=procurement_officer_emails,
                    )

                if (
                    setting.notify_procurement_officer
                    and not setting.procurement_officer_emails
                ):
                    raise ValueError(
                        "Add at least one Procurement Officer email address "
                        "or disable Procurement Officer notifications."
                    )

                db.session.commit()

                flash(
                    "Notification settings updated successfully.",
                    "success",
                )

            elif action == "update_proposal_status":
                proposal_id = request.form.get(
                    "proposal_id",
                    type=int,
                )
                new_status = request.form.get(
                    "proposal_status", ""
                ).strip().upper()

                proposal = db.session.get(
                    ProcurementProposal,
                    proposal_id,
                )

                if proposal is None:
                    abort(404)

                activity_department = db.session.get(
                    ProcurementActivityDepartment,
                    proposal.activity_department_id,
                )

                activity = (
                    db.session.get(
                        ProcurementActivity,
                        activity_department.activity_id,
                    )
                    if activity_department
                    else None
                )

                if (
                    activity is None
                    or activity.event_id != event.event_id
                ):
                    abort(404)

                if new_status not in PROPOSAL_STATUSES:
                    raise ValueError(
                        "Invalid proposal status."
                    )

                old_status = proposal.proposal_status
                proposal.proposal_status = new_status

                _record_activity_history(
                    activity.activity_id,
                    "PROPOSAL_STATUS_UPDATED",
                    field_name="proposal_status",
                    old_value=old_status,
                    new_value=new_status,
                )

                db.session.commit()

                flash(
                    "Proposal status updated.",
                    "success",
                )

            else:
                raise ValueError(
                    "Invalid event management action."
                )

        except (ValueError, TypeError) as error:
            db.session.rollback()
            flash(str(error), "error")

        except Exception as error:
            db.session.rollback()

            if error.__class__.__name__ == "NotFound":
                raise

            current_app.logger.exception(
                "Unable to process event management action."
            )
            flash(
                "Unable to complete the requested action. Please try again.",
                "error",
            )

        return _event_redirect(event.event_id)

    workspace = _get_event_workspace_data(event)

    return render_template(
        "procurement_officer/event_management.html",
        nav="program_activity_schedule",
        event=event,
        **workspace,
    )
