"""The read-only preview of Word, Excel and CSV record files (services/document_preview.py and ?preview=1)."""

import io
import re

import pytest

from conftest import read
from services import document_preview as preview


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
    import property_office.delivery as routes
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
            "{% import 'macros.html' as m %}{{ m.view_file_button('/f/1', 'a.docx', preview='/f/1?preview=1') }}"
            "|{{ m.view_file_button('/f/2', 'b.pdf') }}")
    docx, pdf = out.split("|")
    assert 'data-file-preview="/f/1?preview=1"' in docx and "data-file-preview" not in pdf
