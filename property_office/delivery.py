"""Delivery and Acquisition (Supply and Property Officer).

Delivery stage: the Notice of Delivery and the Expected Items List are uploaded, read, reviewed and corrected, and saved
as a Delivery Record with its expected items and the original files. Acquisition stage: the Delivered Items List of a
record is uploaded, read, reviewed, compared with what is expected, and confirmed. The steps are in
services/delivery_flow.py, the reading in services/delivery_reading.py, the comparison in services/delivery_compare.py
and the record rules (status, archive) in services/delivery.py. Deleted records go to the Archive (records/routes.py).
Records made before (typed, with their purchase order files and proofs) stay viewable, and take acquisitions too.
"""

from html import escape
from pathlib import Path

from flask import (abort, current_app, flash, g, make_response, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import current_user
from werkzeug.utils import secure_filename

from auth.authentication import property_officer_required
from extensions import limiter
from database.connection import db
from database.models import DeliveryDocument, DeliveryPoFile, DeliveryRecord, DeliveryTransaction, User
from services import audit, record_print
from services import delivery as rules
from services import delivery_compare, document_preview, pdf_password, proposal_import
from services import delivery_flow as flow
from services import delivery_reading as reading

from . import property_bp
from procurement.schedule import MIME_TYPES, _extension

FILE_EXTENSIONS = ("pdf", "png", "jpg", "jpeg", "xlsx")  # proofs and delivery documents that can be served
# Uploading the documents of one step: every page of the notice and of the list, and the form.
MAX_UPLOAD_REQUEST_BYTES = 64 * 1024 * 1024
# The files of a record (Purchase Order Information) are the project proposals read by Import from Proposal: the same
# types and size. Files saved before that are PDF, PNG or JPG, which are among them.
PO_FILE_EXTENSIONS = proposal_import.EXTENSIONS
PO_MIME_TYPES = {**MIME_TYPES, "odt": "application/vnd.oasis.opendocument.text", "rtf": "application/rtf",
                 "csv": "text/csv", "tif": "image/tiff", "tiff": "image/tiff", "bmp": "image/bmp", "webp": "image/webp"}


@property_bp.app_context_processor
def _delivery_sidebar_counts():
    # A function, not a number: the query runs only where a sidebar asks for it (the Property Officer's).
    # The record files the file viewer can preview (?preview=1), for every page that lists them.
    return {"delivery_attention_counts": rules.attention_counts,
            "preview_extensions": document_preview.PREVIEW_EXTENSIONS}


# ------------------------------------------------------------------ shared with the Archive (records/routes.py)
def render_delivery_list(page_template, **extra):
    """The full page, or only the results when the live filters ask for them (X-Requested-With: fetch)."""
    partial = request.headers.get("X-Requested-With") == "fetch"
    response = make_response(render_template(
        "_delivery_results.html" if partial else page_template, **rules.list_context(request.args),
        acquisition_label=flow.acquisition_label, acquisition_class=flow.acquisition_class, **extra))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "X-Requested-With"
    return response


def render_delivery_details(record, page_template, **extra):
    on = rules.today()
    deliveries, reversed_ids = rules.history(record)
    response = make_response(render_template(
        page_template, record=record, history=deliveries, reversed_ids=reversed_ids, reversible=rules.REVERSIBLE,
        history_labels=rules.HISTORY_LABELS, status_label=rules.status_label, status_class=rules.status_class, peso=rules.peso,
        overdue=rules.is_overdue(record, on), expected_today=rules.is_expected_today(record, on),
        manila_tz=rules.MANILA, kinds=flow.KINDS, match_labels=flow.MATCH_LABELS, findings=delivery_compare.FINDINGS,
        acquisition_label=flow.acquisition_label, acquisition_class=flow.acquisition_class,
        editable=flow.editable(record), place_of=flow.place_of,
        item_columns=flow.item_columns, column_value=flow.column_value, version=rules.version_of(record), **extra,
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


def get_record(record_id, archived=False):
    """The record, or 404. One in the Archive is found only with archived=True (and then only one in the Archive)."""
    record = db.session.get(DeliveryRecord, record_id)
    if record is None or bool(record.is_deleted) != archived:
        abort(404)
    return record


def _proof_directory():
    return Path(current_app.root_path) / "uploads" / "delivery_proofs"


def _po_directory():
    return Path(current_app.root_path) / "uploads" / "purchase_orders"


def _send_file(directory, stored_name, shown_name, extensions=FILE_EXTENSIONS):
    stored = Path(stored_name or "").name  # never trust a stored path
    extension = _extension(stored)
    if extension not in extensions or not (directory / stored).is_file():
        abort(404)
    response = send_from_directory(
        str(directory), stored, mimetype=PO_MIME_TYPES.get(extension) or "application/octet-stream", conditional=True, max_age=0,
        as_attachment=request.args.get("download") == "1", download_name=secure_filename(shown_name or "") or stored,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"  # shown inside the file viewer
    response.headers["Cache-Control"] = "no-store"
    return response


def send_po_file(record_id, file_id, archived=False):
    """Open one purchase order file of a record. Shared by the pages and the Archive."""
    get_record(record_id, archived)
    po_file = db.session.get(DeliveryPoFile, file_id)
    if po_file is None or po_file.record_id != record_id:
        abort(404)
    if request.args.get("preview") == "1":
        return _preview_file(_po_directory(), po_file.stored_name, po_file.file_name)
    return _send_file(_po_directory(), po_file.stored_name, po_file.file_name, PO_FILE_EXTENSIONS)


def _preview_file(directory, stored_name, shown_name):
    """?preview=1: a DOCX, XLSX or CSV file as a read-only HTML page for the file viewer (services/document_preview)."""
    stored = Path(stored_name or "").name
    extension = _extension(stored)
    path = directory / stored
    if extension not in document_preview.PREVIEW_EXTENSIONS or not path.is_file():
        abort(404)
    return _preview_response(path.read_bytes(), extension, shown_name)


def _preview_response(data, extension, shown_name):
    """The read-only HTML page of a DOCX, XLSX or CSV file, with headers that let nothing in it run."""
    try:
        page, status = document_preview.render(data, extension, shown_name), 200
    except document_preview.PreviewError as error:
        page, status = document_preview.PAGE.format(title="Preview", content=f"<p>{escape(str(error))}</p>"), 422
    response = make_response(page, status)
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    # Nothing from the file can run: no script, no outside requests; shown only inside this site's file viewer.
    response.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                                                   "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Cache-Control"] = "no-store"
    return response


def send_proof(record_id, transaction_id, archived=False):
    """Open the proof attached to a delivery. Shared by the pages and the Archive."""
    get_record(record_id, archived)
    tx = db.session.get(DeliveryTransaction, transaction_id)
    if tx is None or tx.item.record_id != record_id or not tx.proof_stored_name:
        abort(404)
    return _send_file(_proof_directory(), tx.proof_stored_name, tx.proof_file_name)


# ------------------------------------------------------------------ export of one record (documentation and proof)
def _record_people(record):
    ids = {i for i in (record.created_by, record.updated_by) if i}
    return {u.id: u for u in User.query.filter(User.id.in_(ids))} if ids else {}


def _proofs(transactions):
    """The proof files of the record, once each: one delivery of several items shares one file."""
    seen, proofs = set(), []
    for tx in transactions:
        if tx.proof_stored_name and tx.proof_stored_name not in seen:
            seen.add(tx.proof_stored_name)
            proofs.append(tx)
    return proofs


def delivery_record_html(record, archived=False):
    """The printable Delivery Record."""
    deliveries, reversed_ids = rules.history(record)
    transactions = sorted((tx for delivery in deliveries for tx in delivery), key=lambda tx: tx.transaction_id)
    accepted = [tx for tx in transactions if tx.action in rules.REVERSIBLE and tx.transaction_id not in reversed_ids]
    offices = list(dict.fromkeys(tx.receiving_office for tx in accepted if tx.receiving_office)) or (
        [record.receiving_office] if record.receiving_office else [])
    return render_template(
        "delivery_record_print.html", record=record, transactions=transactions, reversed_ids=reversed_ids,
        reversible=rules.REVERSIBLE, history_labels=rules.HISTORY_LABELS, status_label=rules.status_label, peso=rules.peso,
        offices=offices, dates=sorted({tx.delivery_date for tx in accepted if tx.delivery_date}),
        proofs=_proofs(transactions), people=_record_people(record), manila_tz=rules.MANILA,
        archived=archived, kinds=flow.KINDS, findings=delivery_compare.FINDINGS,
        acquisition_label=flow.acquisition_label, item_columns=flow.item_columns, column_value=flow.column_value,
        match_labels=flow.MATCH_LABELS, **record_print.page_context(),
    )


def send_delivery_record(record_id, archived=False):
    """The printable record, opened in its own tab. Shared by the pages and the Archive."""
    record = get_record(record_id, archived)
    audit.record_event("PROCUREMENT_DELIVERY_EXPORTED", category="USER",
                       remarks=f"Delivery {rules.archive_label(record)}: printable record")
    response = make_response(delivery_record_html(record, archived=archived))
    response.headers["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------ list and details
@property_bp.route("/delivery-acquisition")
@property_officer_required
def delivery_acquisition():
    return render_delivery_list("property_officer/delivery_acquisition.html", nav="delivery_acquisition",
                                can_edit=True, list_endpoint="property.delivery_acquisition",
                                details_endpoint="property.delivery_details")


def _details_url(record_id, anchor=None):
    return url_for("property.delivery_details", record_id=record_id, _anchor=anchor)


@property_bp.route("/delivery-acquisition/records/<int:record_id>")
@property_officer_required
def delivery_details(record_id):
    return render_delivery_details(
        get_record(record_id), "property_officer/delivery_details.html", nav="delivery_acquisition", can_edit=True,
        back_url=url_for("property.delivery_acquisition"), back_label="Delivery and Acquisition",
        proof_endpoint="property.delivery_proof", po_file_endpoint="property.delivery_po_file",
        record_endpoint="property.delivery_record", document_endpoint="property.delivery_document",
    )


@property_bp.route("/delivery-acquisition/records/<int:record_id>/record")
@property_officer_required
def delivery_record(record_id):
    return send_delivery_record(record_id)


@property_bp.route("/delivery-acquisition/records/<int:record_id>/proof/<int:transaction_id>")
@property_officer_required
def delivery_proof(record_id, transaction_id):
    return send_proof(record_id, transaction_id)


@property_bp.route("/delivery-acquisition/records/<int:record_id>/purchase-order/<int:file_id>")
@property_officer_required
def delivery_po_file(record_id, file_id):
    return send_po_file(record_id, file_id)


@property_bp.route("/delivery-acquisition/records/<int:record_id>/documents/<int:document_id>")
@property_officer_required
def delivery_document(record_id, document_id):
    return send_document(record_id, document_id)


def send_document(record_id, document_id, archived=False):
    """Open one uploaded document of a record (notice, expected or delivered list). Shared with the Archive."""
    get_record(record_id, archived)
    document = db.session.get(DeliveryDocument, document_id)
    if document is None or document.record_id != record_id:
        abort(404)
    if request.args.get("preview") == "1":  # an Excel file, as a page in the file viewer
        return _preview_file(flow.documents_directory(), document.stored_name, document.file_name)
    return _send_file(flow.documents_directory(), document.stored_name, document.file_name)


def _remove_files(directory, names):
    for name in filter(None, names):
        try:
            (directory / Path(name).name).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Could not remove delivery file %s.", name)


def _failed(error, message, *log_args):
    """Undo everything and tell the user: the broken rule, or `message` for an unexpected problem."""
    db.session.rollback()
    if isinstance(error, rules.DeliveryError):
        flash(str(error), "error")
        return 400
    current_app.logger.exception(*log_args)
    flash(message, "error")
    return 500


# ------------------------------------------------------------------ uploading and reading the documents
def _uploads(field, label, errors, required=True):
    """The checked files of one document (its pages): [(name, bytes)]."""
    storages = [s for s in request.files.getlist(field) if s and s.filename]
    if not storages:
        if required:
            errors.append(f"Upload the {label}.")
        return []
    if len(storages) > reading.MAX_FILES:
        errors.append(f"{label}: upload at most {reading.MAX_FILES} files (pages).")
        return []
    files = []
    for storage in storages:
        shown = storage.filename.replace("\\", "/").rsplit("/", 1)[-1][:120]
        name = shown if "." in shown else (secure_filename(shown) or "document")
        data = storage.read(reading.MAX_FILE_BYTES + 1)
        problem = reading.check_file(name, data)
        if problem:
            errors.append(f"{label}: {problem}")
        else:
            files.append((name, data))
    return files


def _read(meta, password=None, passwords=None):
    """Read what is not read yet. Returns None when done, else ("locked", file name, wrong) or ("error", message)."""
    try:
        flow.read_groups(meta, password, passwords)
    except pdf_password.PasswordRequired as locked:
        name = next((f["name"] for f in meta["files"] if f["group"] not in meta["readings"]), "the document")
        return "locked", name, bool(locked.wrong)
    except reading.ReadError as error:
        return "error", str(error)
    except Exception:  # noqa: BLE001 - a damaged file must not end in a server error
        current_app.logger.exception("Unable to read delivery documents.")
        return "error", "The document could not be read. Check the file, or take the photo again."
    finally:
        flow.keep(meta)
    return None


def _audit_read(meta, what):
    g.audit_logged = True  # this entry is the request's record
    files = ", ".join(f"{flow.KINDS[f['group']]}: {f['name']}" for f in meta["files"])
    methods = "; ".join(f"{flow.KINDS[k]} read as {r.get('method')}" for k, r in meta["readings"].items())
    audit.record_event("PROCUREMENT_PROPOSAL_ITEMS_READ", category="USER",
                       remarks=f"{what} (nothing saved yet): {files}. {methods}"[:2000])


def _upload_page(template, status_code=200, **context):
    return render_template(template, nav="delivery_acquisition", extensions=reading.UPLOAD_EXTENSIONS,
                           max_files=reading.MAX_FILES, max_mb=reading.MAX_FILE_BYTES // (1024 * 1024),
                           **context), status_code


def _passwords(fields):
    """{group: [password per file]}: the passwords given when each locked file was chosen (acquisition.js), in the
    order of the files. Used once to read them; never kept or logged."""
    return {group: [p[:128] for p in request.form.getlist(f"password_for_{field}")] for field, group in fields.items()}


def _after_upload(meta, template, review_url, unlock_url, cancel_url, password=None, passwords=None, **context):
    """The review page once everything is read; the password dialog for a locked PDF; the upload page with the reason
    when a document cannot be read."""
    problem = _read(meta, password, passwords)
    if problem is None:
        return redirect(review_url)
    if problem[0] == "locked":
        return _upload_page(template, 200, locked={"name": problem[1], "wrong": problem[2], "unlock_url": unlock_url,
                                                   "cancel_url": cancel_url}, **context)
    flash(problem[1], "error")
    if meta["readings"]:  # another document is read: only this one is taken away
        flow.drop_unread(meta)
        return redirect(review_url)
    flow.discard(meta["token"])
    return _upload_page(template, 400, **context)


@property_bp.route("/delivery-acquisition/files/check", methods=["POST"])
@property_officer_required
@limiter.limit("300 per hour")
def check_document():
    """A file just chosen on an upload page: is it a password-protected PDF, and does the password typed open it?
    Form: file, password (optional). Returns {status: "ok" | "locked" | "error", wrong, message}. The file is only
    checked, never kept; the password is never kept or logged."""
    g.audit_logged = True  # nothing is saved
    upload = request.files.get("file")
    if not upload or not upload.filename:
        abort(400)
    name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1][:120]
    data = upload.read(reading.MAX_FILE_BYTES + 1)
    problem = reading.check_file(name, data)
    if problem:
        return {"status": "error", "message": problem}
    if not reading.is_protected(name, data):
        return {"status": "ok", "protected": False}
    password = request.form.get("password") or None
    try:
        pdf_password.unlock(data, password)
    except pdf_password.PasswordRequired as locked:
        return {"status": "locked", "wrong": bool(locked.wrong) and password is not None}
    return {"status": "ok", "protected": True}


def _pending_file(meta, number):
    path = flow.pending_path(meta, number) if meta else None
    if path is None:
        abort(404)
    g.audit_logged = True  # only viewed
    if request.args.get("preview") == "1":
        return _preview_file(path.parent, path.name, meta["files"][number - 1]["name"])
    return _send_file(path.parent, path.name, meta["files"][number - 1]["name"])


# ------------------------------------------------------------------ delivery stage: a new record from the documents
NEW_TEMPLATE = "property_officer/delivery_upload.html"


@property_bp.route("/delivery-acquisition/new", methods=["GET", "POST"])
@property_officer_required
@limiter.limit("30 per hour", methods=["POST"])  # reading scans and photos is heavy work
def new_delivery():
    """A new delivery: the review page, empty, each document uploaded from its own section (upload_delivery_document).
    POST: both documents at once (several pages each, PDF or photos)."""
    if request.method == "GET":
        return _render_review(flow.record_values(flow.extracted_record({"readings": {}})))
    errors = []
    notice = _uploads("notice_files", "Notice of Delivery", errors)
    listed = _uploads("list_files", "Expected Items List", errors, required=False)
    if errors:
        for error in errors:
            flash(error, "error")
        return _upload_page(NEW_TEMPLATE, 400)
    groups = {"NOTICE": notice, **({"EXPECTED_LIST": listed} if listed else {})}
    token = flow.hold(current_user.id, "delivery", groups)
    meta = flow.load(current_user.id, "delivery", token)
    response = _after_upload(meta, NEW_TEMPLATE, *_new_urls(token), password=request.form.get("password") or None,
                             passwords=_passwords({"notice_files": "NOTICE", "list_files": "EXPECTED_LIST"}))
    if meta["readings"].keys() == groups.keys():
        _audit_read(meta, "Read a Notice of Delivery")
    return response


DOCUMENT_FIELDS = {"NOTICE": "Notice of Delivery", "EXPECTED_LIST": "Expected Items List"}


@property_bp.route("/delivery-acquisition/new/upload", methods=["POST"])
@property_bp.route("/delivery-acquisition/new/<token>/upload", methods=["POST"])
@property_officer_required
@limiter.limit("30 per hour")  # reading scans and photos is heavy work
def upload_delivery_document(token=None):
    """One document of a new delivery, uploaded from its section of the review page: read, and shown there. The form
    as it was is sent along, so the corrections already made to the other document are kept."""
    group = request.form.get("group", "")
    if group not in DOCUMENT_FIELDS:
        abort(400)
    meta = flow.load(current_user.id, "delivery", token) if token else None
    if token and meta is None:
        flash("The upload has expired. Please upload the documents again.", "error")
        return redirect(url_for("property.new_delivery"))
    errors = []
    files = _uploads("files", DOCUMENT_FIELDS[group], errors)
    if errors:
        for error in errors:
            flash(error, "error")
        return redirect(url_for("property.review_delivery", token=token) if meta else url_for("property.new_delivery"))
    if meta is None:
        token = flow.hold(current_user.id, "delivery", {group: files})
        meta = flow.load(current_user.id, "delivery", token)
    else:
        replaced = [f["name"] for f in meta["files"] if f["group"] == group]
        flow.keep_draft(meta, group, request.form)
        flow.add_group(meta, group, files)
        if replaced:  # the replaced file stays in the history of the record
            audit.record_event("PROCUREMENT_PROPOSAL_ITEMS_READ", category="USER", remarks=(
                f"Replaced the {DOCUMENT_FIELDS[group]} of a new delivery (nothing saved yet): "
                f"{', '.join(replaced)} with {', '.join(name for name, _ in files)}")[:2000])
    response = _after_upload(meta, NEW_TEMPLATE, *_new_urls(token), password=request.form.get("password") or None,
                             passwords=_passwords({"files": group}))
    if group in meta["readings"]:
        _audit_read(meta, f"Read a {DOCUMENT_FIELDS[group]}")
    return response


def _new_urls(token):
    return (url_for("property.review_delivery", token=token), url_for("property.unlock_delivery", token=token),
            url_for("property.cancel_delivery", token=token))


@property_bp.route("/delivery-acquisition/new/<token>/unlock", methods=["POST"])
@property_officer_required
@limiter.limit("30 per hour")
def unlock_delivery(token):
    """The password of a locked PDF: used once to read it, never kept or logged."""
    meta = flow.load(current_user.id, "delivery", token)
    if meta is None:
        flash("The upload has expired. Please upload the documents again.", "error")
        return redirect(url_for("property.new_delivery"))
    response = _after_upload(meta, NEW_TEMPLATE, *_new_urls(token), password=request.form.get("password") or None)
    if len(meta["readings"]) == len({f["group"] for f in meta["files"]}):
        _audit_read(meta, "Read a Notice of Delivery")
    return response


@property_bp.route("/delivery-acquisition/new/<token>/cancel", methods=["POST"])
@property_officer_required
def cancel_delivery(token):
    """Cancel the new delivery; or, from the password dialog (unread_only), only the document left locked."""
    meta = flow.load(current_user.id, "delivery", token)
    if meta and request.form.get("unread_only") and meta["readings"]:
        flow.drop_unread(meta)
        return redirect(url_for("property.review_delivery", token=token))
    flow.discard(token if meta else "")
    return redirect(url_for("property.delivery_acquisition"))


@property_bp.route("/delivery-acquisition/pending/<token>/<int:number>")
@property_officer_required
def pending_document(token, number):
    """A document not saved yet, to compare with what was read."""
    meta = flow.load(current_user.id, "delivery", token)
    if meta is None and request.args.get("record", "").isdigit():
        meta = flow.load(current_user.id, "acquisition", token, int(request.args["record"]))
    return _pending_file(meta, number)


def _render_review(values, meta=None, record=None, version=None, extracted=None, status_code=200, problems=None):
    return render_template(
        "property_officer/delivery_review.html", nav="delivery_acquisition", values=values, meta=meta,
        record=record, version=version, extracted=extracted or {}, kinds=flow.KINDS,
        standard_labels=[(key, label) for key, label, _ in reading.NOTICE_LABELS], max_items=flow.MAX_ITEMS,
        max_quantity=rules.MAX_QUANTITY, unsaved=status_code != 200, extensions=reading.UPLOAD_EXTENSIONS,
        max_files=reading.MAX_FILES, max_mb=reading.MAX_FILE_BYTES // (1024 * 1024), problems=problems or {},
    ), status_code


@property_bp.route("/delivery-acquisition/new/<token>", methods=["GET", "POST"])
@property_officer_required
def review_delivery(token):
    """Steps 2 and 3: review and correct what was read, then save the Delivery Record."""
    meta = flow.load(current_user.id, "delivery", token)
    if meta is None or not meta["readings"]:
        flash("The upload has expired or was not read. Please upload the documents again.", "error")
        return redirect(url_for("property.new_delivery"))
    if len(meta["readings"]) != len({f["group"] for f in meta["files"]}):
        flow.drop_unread(meta)  # a document left locked
    extracted = flow.extracted_record(meta)
    problems = flow.problems(meta, extracted)
    if meta.get("problems") != problems:
        meta["problems"] = problems
        flow.keep(meta)
    if request.method == "GET":
        return _render_review(flow.review_values(meta, extracted), meta, extracted=extracted, problems=problems)
    # What was read is saved as read: nothing is taken from the form but the checkbox of the highlighted values.
    sources = {f"r{n}": row for n, row in enumerate(extracted["items"])}
    values, cleaned, errors = flow.parse_record(flow.imported_form(flow.record_values(extracted), request.form), sources)
    if "NOTICE" not in meta["readings"]:
        errors = ["Upload the Notice of Delivery first."]
    elif problems:
        errors = [f"The {flow.KINDS[group]} was not properly read. Upload it again." for group in problems]
    elif not extracted["items"]:
        errors = ["No expected items were read. Upload the Expected Items List."]
    if errors:
        for error in errors:
            flash(error, "error")
        return _render_review(flow.review_values(meta, extracted), meta, extracted=extracted, problems=problems,
                              status_code=400)
    stored = []
    try:
        record, stored = flow.create_record(cleaned, meta, current_user)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _remove_files(flow.documents_directory(), stored)
        code = _failed(error, "Unable to save the delivery record. Nothing was saved. Please try again.",
                       "Unable to save a delivery record from documents.")
        return _render_review(values, meta, extracted=extracted, problems=problems, status_code=code)
    flow.discard(token)
    flash(f"Delivery record {record.delivery_code} was created. It is awaiting acquisition.", "success")
    return redirect(_details_url(record.record_id))


@property_bp.route("/delivery-acquisition/records/<int:record_id>/edit", methods=["GET", "POST"])
@property_officer_required
def edit_delivery(record_id):
    """What was read from a record's documents is not changed by hand (a document that was not properly read is
    uploaded again before the record is saved): the details page, where the remarks can be added."""
    get_record(record_id)
    flash("The details read from the documents cannot be changed. You can add remarks below.", "info")
    return redirect(_details_url(record_id, "remarks"))


@property_bp.route("/delivery-acquisition/records/<int:record_id>/remarks", methods=["POST"])
@property_officer_required
def delivery_remarks(record_id):
    """The Property Officer's remarks (observations) on a delivery record."""
    record = rules.lock_record(record_id) or abort(404)
    if request.form.get("version", "") != rules.version_of(record):
        db.session.rollback()
        flash(rules.STALE, "error")
        return redirect(_details_url(record_id, "remarks"))
    try:
        changed = flow.update_remarks(record, request.form.get("remarks", ""), current_user)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _failed(error, "Unable to save the remarks. Please try again.", "Unable to save the remarks of record %s.", record_id)
        return redirect(_details_url(record_id, "remarks"))
    flash("The remarks were saved." if changed else "No changes to save.", "success" if changed else "info")
    return redirect(_details_url(record_id, "remarks"))


# ------------------------------------------------------------------ acquisition stage
ACQUISITION_TEMPLATE = "property_officer/acquisition_upload.html"


def _acquirable(record):
    if record.status == "DELIVERED":
        flash("Every expected item of this record has been received.", "info")
        return False
    return True


@property_bp.route("/delivery-acquisition/records/<int:record_id>/acquisition", methods=["GET", "POST"])
@property_officer_required
@limiter.limit("30 per hour", methods=["POST"])
def record_acquisition(record_id):
    """Step 4: upload the Delivered Items List of an existing record."""
    record = get_record(record_id)
    if not _acquirable(record):
        return redirect(_details_url(record_id))
    if request.method == "GET":
        return _upload_page(ACQUISITION_TEMPLATE, record=record)
    errors = []
    delivered = _uploads("delivered_files", "Delivered Items List", errors)
    if errors:
        for error in errors:
            flash(error, "error")
        return _upload_page(ACQUISITION_TEMPLATE, 400, record=record)
    token = flow.hold(current_user.id, "acquisition", {"DELIVERED_LIST": delivered}, record_id)
    meta = flow.load(current_user.id, "acquisition", token, record_id)
    response = _after_upload(meta, ACQUISITION_TEMPLATE, *_acquisition_urls(record_id, token), record=record,
                             password=request.form.get("password") or None,
                             passwords=_passwords({"delivered_files": "DELIVERED_LIST"}))
    if meta["readings"]:
        _audit_read(meta, f"Read the Delivered Items List of {rules.archive_label(record)}")
    return response


def _acquisition_urls(record_id, token):
    return (url_for("property.review_acquisition", record_id=record_id, token=token),
            url_for("property.unlock_acquisition", record_id=record_id, token=token),
            url_for("property.cancel_acquisition", record_id=record_id, token=token))


@property_bp.route("/delivery-acquisition/records/<int:record_id>/acquisition/<token>/unlock", methods=["POST"])
@property_officer_required
@limiter.limit("30 per hour")
def unlock_acquisition(record_id, token):
    record = get_record(record_id)
    meta = flow.load(current_user.id, "acquisition", token, record_id)
    if meta is None:
        flash("The upload has expired. Please upload the Delivered Items List again.", "error")
        return redirect(url_for("property.record_acquisition", record_id=record_id))
    response = _after_upload(meta, ACQUISITION_TEMPLATE, *_acquisition_urls(record_id, token), record=record,
                             password=request.form.get("password") or None)
    if meta["readings"]:
        _audit_read(meta, f"Read the Delivered Items List of {rules.archive_label(record)}")
    return response


@property_bp.route("/delivery-acquisition/records/<int:record_id>/acquisition/<token>/cancel", methods=["POST"])
@property_officer_required
def cancel_acquisition(record_id, token):
    flow.discard(token if flow.load(current_user.id, "acquisition", token, record_id) else "")
    return redirect(_details_url(record_id))


def _render_acquisition(record, meta, values, comparison, found, status_code=200):
    return render_template(
        "property_officer/acquisition_review.html", nav="delivery_acquisition", record=record, meta=meta,
        values=values, comparison=comparison, found=found, version=rules.version_of(record), kinds=flow.KINDS,
        match_labels=flow.MATCH_LABELS, findings=delivery_compare.FINDINGS, today_iso=rules.today().isoformat(),
        max_items=flow.MAX_ITEMS, unsaved=status_code != 200 or request.method == "POST",
    ), status_code


@property_bp.route("/delivery-acquisition/records/<int:record_id>/acquisition/<token>", methods=["GET", "POST"])
@property_officer_required
def review_acquisition(record_id, token):
    """Steps 5 and 6: review the rows read, see the comparison (Compare again after a correction), then confirm."""
    meta = flow.load(current_user.id, "acquisition", token, record_id)
    if meta is None or not meta["readings"]:
        flash("The upload has expired or was not read. Please upload the Delivered Items List again.", "error")
        return redirect(url_for("property.record_acquisition", record_id=record_id))
    found = flow.extracted_delivered(meta)
    sources = {f"r{n}": row for n, row in enumerate(found["rows"])}
    if request.method == "GET":
        record = get_record(record_id)
        if not _acquirable(record):
            return redirect(_details_url(record_id))
        values = flow.acquisition_values(found)
        rows, manual = flow.parse_acquisition(_as_form(values), record, sources)[1:3]
        return _render_acquisition(record, meta, values, flow.run_comparison(record, rows, manual), found)

    confirming = request.form.get("action") == "confirm"
    record = rules.lock_record(record_id) if confirming else get_record(record_id)
    if record is None:
        abort(404)
    values, rows, manual, errors = flow.parse_acquisition(request.form, record, sources)
    comparison = flow.run_comparison(record, rows, manual) if rows else None
    if not confirming:  # Compare again: nothing is saved
        for error in errors:
            if "Delivery Date" not in error:
                flash(error, "error")
        return _render_acquisition(record, meta, values, comparison, found)
    if request.form.get("version", "") != rules.version_of(record):
        db.session.rollback()
        flash(rules.STALE, "error")
        return _render_acquisition(get_record(record_id), meta, values, comparison, found, 409)
    if record.status == "DELIVERED":
        errors.append("Every expected item of this record has already been received.")
    if errors:
        db.session.rollback()
        for error in errors:
            flash(error, "error")
        return _render_acquisition(get_record(record_id), meta, values, comparison, found, 400)
    stored = []
    try:
        acquisition, stored = flow.confirm_acquisition(record, values, rows, comparison, meta, current_user)
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _remove_files(flow.documents_directory(), stored)
        code = _failed(error, "Unable to confirm the acquisition. Nothing was saved. Please try again.",
                       "Unable to confirm an acquisition of record %s.", record_id)
        return _render_acquisition(get_record(record_id), meta, values, comparison, found, code)
    flow.discard(token)
    flash(("Acquisition confirmed: the delivery is complete." if acquisition.result == "COMPLETE" else
           "Acquisition confirmed with findings: " + ", ".join(comparison["finding_labels"]) + ".")
          + f" Delivery status: {rules.status_label(record.status)}.", "success")
    return redirect(_details_url(record_id, f"acquisition-{acquisition.acquisition_id}"))


def _as_form(values):
    """The first review of a list: its rows as if posted, for the first comparison."""
    from werkzeug.datastructures import MultiDict
    form = MultiDict()
    for column in values["columns"]:
        form.add("row_layout", column["key"] or "")
        form.add("row_col", column["label"])
    for row in values["rows"]:
        for name in ("key", "no", "description", "quantity", "unit"):
            form.add(f"row_{name}", row[name])
        form.add("row_review", "1" if row["review"] else "")
        form.add("row_match", "")
        for column in values["columns"]:
            if not column["key"]:
                form.add("row_extra", (row.get("details") or {}).get(column["label"], ""))
    form.add("delivery_date", values["delivery_date"])
    return form

@property_bp.route("/delivery-acquisition/records/<int:record_id>/delete", methods=["POST"])
@property_officer_required
def delete_delivery(record_id):
    """Move the record to the Archive, where it can be restored or permanently deleted."""
    record = rules.lock_record(record_id) or abort(404)
    try:
        rules.archive_record(record, current_user)
        audit.log_event("PROCUREMENT_DELIVERY_ARCHIVED", category="USER", remarks=f"Delivery {rules.archive_label(record)}")
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        _failed(error, "Unable to delete the record. Nothing was changed. Please try again.",
                "Unable to archive delivery record %s.", record_id)
        return redirect(_details_url(record_id))
    flash(f"Delivery record {record.delivery_code} was moved to the Archive.", "success")
    return redirect(url_for("property.delivery_acquisition"))
