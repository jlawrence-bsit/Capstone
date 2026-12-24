"""Password-protected PDF documents that the system must read (Import from Proposal, the Proposal No. of event
documents). Such a PDF cannot be read until its password is given: unlock() checks the password and returns an
unprotected copy, which is read as before. The copy is only read, never kept: the uploaded file is saved as it is.

A PDF with only an owner password (printing or copying restricted) opens without one and is not asked about.
"""

import io

LOCKED_MESSAGE = "This document is password-protected. Enter its password to read it."
WRONG_MESSAGE = "The password is incorrect. Try again."
MAX_PASSWORD = 128


class PasswordRequired(Exception):
    """The PDF needs a password: none was given (wrong=False) or the one given is incorrect (wrong=True)."""

    def __init__(self, wrong=False):
        self.wrong = wrong
        super().__init__(WRONG_MESSAGE if wrong else LOCKED_MESSAGE)


def _is_password_error(error):
    import pypdfium2.raw as raw
    return getattr(error, "err_code", None) == raw.FPDF_ERR_PASSWORD


def is_protected(data):
    """True when the PDF cannot be opened without a password."""
    import pypdfium2
    try:
        pypdfium2.PdfDocument(data).close()
    except pypdfium2.PdfiumError as error:
        return _is_password_error(error)
    return False


def unlock(data, password=None):
    """The PDF's bytes, ready to read: `data` itself when it is not protected, an unprotected copy when `password`
    opens it. Raises PasswordRequired otherwise. A damaged PDF is returned as is, for the reader to report."""
    import pypdfium2
    try:
        pypdfium2.PdfDocument(data).close()
        return data
    except pypdfium2.PdfiumError as error:
        if not _is_password_error(error):
            return data
    if not password:
        raise PasswordRequired(wrong=False)
    try:
        document = pypdfium2.PdfDocument(data, password=str(password)[:MAX_PASSWORD])
    except pypdfium2.PdfiumError as error:
        if _is_password_error(error):
            raise PasswordRequired(wrong=True) from None
        return data
    try:
        copy = io.BytesIO()
        document.save(copy, flags=pypdfium2.raw.FPDF_REMOVE_SECURITY)
        return copy.getvalue()
    finally:
        document.close()
