"""The read-only preview of Word, Excel and CSV record files (services/shared/document_preview.py and ?preview=1)."""

import io
import re
import zipfile

import pytest
from flask import Flask
from werkzeug.exceptions import NotFound

from conftest import read
from services.shared import document_preview as preview


def cells(page):
    return [re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", page, re.S)]


def test_docx_shows_text_and_the_table_with_merged_cells(generated):
    page = preview.render(read("basic.docx"), "docx", "basic.docx")
    assert "DETAILED BUDGETARY REQUIREMENTS" in page and "Bond paper, A4, 70 gsm" in page
    assert 'rowspan="3"' in page            # A. MOOE over its three items
    assert re.search(r'colspan="7"', page)  # the section headings across the table
    assert "<script" not in page.lower()


def test_xlsx_shows_every_sheet_with_merges_and_amounts(generated):
    page = preview.render(read("basic.xlsx"), "xlsx", "basic.xlsx")
    assert "Laptop computer, 14 inch, 16 GB RAM" in cells(page) and "250.50" in cells(page)
    assert "rowspan=" in page and "colspan=" in page


def test_csv_rows_are_shown(generated):
    page = preview.render(read("basic.csv"), "csv", "basic.csv")
    assert "Bond paper, A4, 70 gsm" in cells(page)


def test_file_text_is_escaped():
    page = preview.render(b'name,note\n<script>alert(1)</script>,"<b>x</b>"\n', "csv", "<i>t</i>.csv")
    assert "<script>" not in page and "&lt;script&gt;" in page and "&lt;b&gt;x&lt;/b&gt;" in page
    assert "<title>&lt;i&gt;t&lt;/i&gt;.csv</title>" in page


def test_damaged_or_other_files_are_refused(generated):
    with pytest.raises(preview.PreviewError):
        preview.render(read("damaged.docx"), "docx", "damaged.docx")
    with pytest.raises(preview.PreviewError):
        preview.render(b"%PDF-1.4", "pdf", "x.pdf")


def test_preview_page_cannot_run_anything(generated, tmp_path):
    import app as application
    import users.property_manager.delivery_acquisition as routes
    (tmp_path / "abc.docx").write_bytes(read("basic.docx"))
    (tmp_path / "bad.docx").write_bytes(b"not a docx")
    (tmp_path / "abc.pdf").write_bytes(b"%PDF-1.4")
    with application.app.test_request_context("/"):
        response = routes._preview_file(tmp_path, "abc.docx", "proposal.docx")
        assert response.status_code == 200 and response.mimetype == "text/html"
        policy = response.headers["Content-Security-Policy"]
        assert "default-src 'none'" in policy and "script-src" not in policy and "frame-ancestors 'self'" in policy
        assert "Bond paper" in response.get_data(as_text=True)
        assert routes._preview_file(tmp_path, "bad.docx", "bad.docx").status_code == 422
        with pytest.raises(Exception):
            routes._preview_file(tmp_path, "abc.pdf", "abc.pdf")  # PDF is shown by the browser itself


def test_viewer_links_ask_for_the_preview_only_for_previewable_files(generated):
    import app as application
    with application.app.test_request_context("/"):
        from flask import render_template_string
        out = render_template_string(
            "{% import 'shared/macros.html' as m %}{{ m.view_file_button('/f/1', 'a.docx', preview='/f/1?preview=1') }}"
            "|{{ m.view_file_button('/f/2', 'b.pdf') }}")
    docx, pdf = out.split("|")
    assert 'data-file-preview="/f/1?preview=1"' in docx and "data-file-preview" not in pdf


# ---- The answer to ?preview=1 and the page header, without the system's own app (and so without its database)
def _docx(body, header=""):
    space = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    paragraph = "<w:p><w:r><w:t>{}</w:t></w:r></w:p>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {space}><w:body>{paragraph.format(body)}</w:body></w:document>")
        if header:
            for number in (1, 2):  # the first page and the others usually have the same one
                archive.writestr(f"word/header{number}.xml", f"<w:hdr {space}>{paragraph.format(header)}</w:hdr>")
    return out.getvalue()


def test_the_page_header_of_a_word_file_is_shown_once():
    page = preview.render(_docx("The text", "Title of the proposal"), "docx", "x.docx")
    assert page.count("Title of the proposal") == 1 and page.index("Title of the proposal") < page.index("The text")
    assert "<header>" not in preview.render(_docx("The text"), "docx", "x.docx")


def test_every_file_route_gets_the_same_safe_answer(tmp_path):
    (tmp_path / "a.docx").write_bytes(_docx("The text"))
    (tmp_path / "bad.docx").write_bytes(b"not a docx")
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    with Flask(__name__).test_request_context("/"):
        response = preview.respond(tmp_path / "a.docx", "a.docx")
        assert response.status_code == 200 and "The text" in response.get_data(as_text=True)
        assert "default-src 'none'" in response.headers["Content-Security-Policy"]
        assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
        assert preview.respond(tmp_path / "bad.docx", "bad.docx").status_code == 422
        for name in ("a.pdf", "gone.docx"):
            with pytest.raises(NotFound):
                preview.respond(tmp_path / name, name)


def test_which_files_have_a_preview_page():
    assert all(map(preview.can_preview, ("a.docx", "B.XLSX", "c.csv")))
    assert not any(map(preview.can_preview, ("a.pdf", "a.png", "docx", "", None)))
