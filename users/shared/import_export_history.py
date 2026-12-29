"""The Import & Export History pages of every role that imports or exports (services/shared/transfer_history.py), as the Activity
Logs of the officers are shared by users/shared/team_activity.py. Each role's own routes only check who may open them."""
from flask import abort, make_response, render_template, request, send_from_directory

from services.shared import file_table
from services.shared import transfer_history as history

def _render(template, **context):
    response = make_response(render_template(
        template, nav="transfers", ns=request.blueprint, kinds=history.KINDS, records_text=history.records_text,
        from_logs=lambda item: history.FROM_LOGS in item.filters, **context))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "X-Requested-With"
    return response


def page(layout):
    if not history.ready():
        return _render("transfers/history.html", layout=layout, ready=False)
    history.share()
    filters = history.list_filters(request.args)
    pagination = history.query(filters).paginate(
        page=request.args.get("page", 1, type=int), per_page=filters["per_page"], error_out=False)
    partial = request.headers.get("X-Requested-With") == "fetch"
    return _render("transfers/_results.html" if partial else "transfers/history.html", layout=layout, ready=True,
                   pagination=pagination, kept=history.kept(pagination.items), filters=filters, options=history.options(filters),
                   has_filters=any(filters[key] for key in ("q", "type", "page", "role", "from", "to")))


def _get(transfer_id):
    """A record of the user's own history; any other is not found."""
    if not history.ready():
        abort(404)
    return history.visible().filter_by(transfer_id=transfer_id).first() or abort(404)


def details(layout, transfer_id):
    back = request.args.get("back", "")
    item = _get(transfer_id)
    path = history.file_path(item)
    tables, problem = file_table.read(path) if path else ([], None)
    sheet = min(max(request.args.get("sheet", 1, type=int), 1), max(len(tables), 1)) - 1
    return _render("transfers/details.html", layout=layout, item=item, kept=path is not None, back=back, tables=tables, sheet=sheet, problem=problem)


def file(transfer_id):
    item = _get(transfer_id)
    path = history.file_path(item)
    if path is None:
        abort(404)
    response = send_from_directory(str(path.parent), path.name, as_attachment=True,
                                   download_name=item.file_name, max_age=0)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response
