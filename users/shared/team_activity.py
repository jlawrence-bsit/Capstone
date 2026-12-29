"""Activity Logs of the officers: one log for each position, shared by every account that has it.

With one account in the position, the log is that user's own activity. With two or more, everyone sees what each of them
did, who did it, and can filter by user. It reads the same audit table as the Administrator's Activity Logs.
"""
from flask import render_template, request
from flask_login import current_user
from sqlalchemy import func

from database.models import User, UserAccountStatus
from services.shared import activity_text, audit, reports

from users.admin import routes


def _members():
    """{user id: name} of the accounts of the signed-in user's position, by name. Suspended and inactive accounts stay,
    because their work does; registrations that were never approved are left out."""
    people = (User.query.join(UserAccountStatus, UserAccountStatus.user_id == User.id).filter(
        func.lower(func.btrim(User.position)) == (current_user.position or "").strip().lower(), User.account_role == "OPERATIONAL",
        UserAccountStatus.account_status.in_(routes.REGISTERED_STATUSES)).order_by(func.lower(User.first_name), User.id).all())
    names = [person.full_name for person in people]
    found = {person.id: person.full_name if names.count(person.full_name) == 1 else f"{person.full_name} ({person.email})"
             for person in people}
    return found or {current_user.id: current_user.full_name}


def _filters(members):
    user = request.args.get("user", type=int)
    return {**routes._activity_filters(), "position": "", "user": user if user in members and len(members) > 1 else ""}


def _scope(members):
    return {"exclude": routes.ACTIVITY_HIDDEN_CATEGORIES, "actor_ids": list(members)}


def page():
    members = _members()
    filters = _filters(members)
    pagination = routes._activity_query(filters, **_scope(members)).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False)
    return render_template(
        "procurement_officer/activity.html",
        nav="activity",
        pagination=pagination,
        filters=filters,
        members=members,
        options=routes._activity_options(filters, members=members, **_scope(members)),
        action_label=audit.action_label,
        alert_actions=audit.SECURITY_ALERT_ACTIONS,
        has_filters=any(filters[k] for k in ("q", "user", "action", "range")),
        filters_query={k: v for k, v in filters.items() if v and k != "per_page"},
        range_presets=routes.RANGE_PRESETS,
    )


def export():
    members = _members()
    filters, shared = _filters(members), len(members) > 1
    rows = [
        [activity_text.timestamp(entry.created_at), *([members[actor.id]] if shared else []),
         audit.action_label(entry.action), activity_text.describe(entry.action, entry.remarks)]
        for entry, actor, _target in routes._activity_query(filters, **_scope(members)).limit(reports.MAX_ROWS).all()
    ]
    summary = [("Search", filters["q"])] if filters["q"] else []
    if filters["user"]:
        summary.append(("Performed by", members[filters["user"]]))
    if filters["action"]:
        summary.append(("Action", audit.action_names(filters["action"])))
    if filters["range"]:
        summary.append(("When", routes._range_label(filters)))
    return routes._export_response(
        request.args.get("format", "csv"),
        title=f"{current_user.position.strip()} Activity Report",
        stem="activity" if shared else "my-activity",
        columns=["Timestamp", *(["Performed By"] if shared else []), "Action", "Details"],
        rows=rows,
        filters=summary,
    )
