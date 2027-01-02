"""The proof of a transfer (Transfer Report, Laboratory Custodian): images and PDF files, such as the signed accountability form.

Attached while the transfer is recorded, or on its report afterwards: the accountability form can be signed only once the transfer is saved. Kept in
the database, so that every computer can open them and a backup has them. They are not changed or deleted here. The caller commits.
"""
from pathlib import Path

from sqlalchemy import text

from database.connection import db
from database.models import EquipmentTransfer, EquipmentTransferFile
from services.shared import audit
from services.shared.archive import actor_name

ADDED = "TRANSFER_PROOF_ADDED"
MOST, MAX_MB = 5, 5  # files of one transfer, and the size of each
MAX_BYTES = MAX_MB * 1024 * 1024
MAX_REQUEST_BYTES = MOST * MAX_BYTES + 1024 * 1024
MIME_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}
_READY = []


class ProofError(Exception):
    """Why the files cannot be attached; the message is shown as is."""


def ready():
    """Whether migrations/manual/48_equipment_transfer_files.sql was run."""
    if not _READY and db.session.execute(text("SELECT to_regclass('equipment_transfer_files')")).scalar() is not None:
        _READY.append(True)
    return bool(_READY)


def extension(name):
    return Path(name).suffix[1:].lower()


def _is_what_it_says(body, kind):
    return {"pdf": b"%PDF-" in body[:1024], "png": body.startswith(b"\x89PNG\r\n\x1a\n")}.get(kind, body.startswith(b"\xff\xd8\xff"))


def read(uploads):
    """[(name, body)] of the files that were sent. Raises ProofError for one that cannot be attached."""
    found = []
    for upload in uploads if ready() else ():
        name = "".join(ch for ch in Path((upload.filename or "").replace("\\", "/")).name if ch.isprintable()).strip()
        if not name:
            continue  # nothing was chosen
        body, kind = upload.stream.read(MAX_BYTES + 1), extension(name)
        if len(body) > MAX_BYTES:
            raise ProofError(f"\u201c{name}\u201d is larger than {MAX_MB} MB.")
        if kind not in MIME_TYPES or not _is_what_it_says(body, kind):
            raise ProofError(f"\u201c{name}\u201d is not a valid PDF, JPG or PNG file.")
        found.append((name[-255:], body))
    if len(found) > MOST:
        raise ProofError(f"Attach up to {MOST} files only.")
    return found


def of(transfer_id):
    """The files of a transfer, the first attached first."""
    F = EquipmentTransferFile
    return F.query.filter_by(transfer_id=transfer_id).order_by(F.file_id).all() if ready() else []


def keep(transfer, files, user):
    """Attach the files that were read."""
    for name, body in files:
        db.session.add(EquipmentTransferFile(transfer_id=transfer.transfer_id, file_name=name, file_size=len(body), body=body,
                                             uploaded_by=user.id, uploaded_by_name=actor_name(user)))
    db.session.flush()


def add(transfer, files, user):
    """Attach files to a transfer that was saved before."""
    if not files:
        raise ProofError("Select a file to attach.")
    EquipmentTransfer.query.filter_by(transfer_id=transfer.transfer_id).with_for_update().one()  # two uploads at once are counted together
    if len(of(transfer.transfer_id)) + len(files) > MOST:
        raise ProofError(f"A transfer can have up to {MOST} files only.")
    keep(transfer, files, user)
    audit.log_event(ADDED, category="USER", remarks=f"Proof of transfer added to {transfer.report_number}: {', '.join(name for name, _ in files)}.")
