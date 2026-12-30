"""Records are opened by a click anywhere on their row: no table has a View button (an eye) of its own."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = {path.relative_to(ROOT / "templates").as_posix(): path.read_text(encoding="utf-8") for path in (ROOT / "templates").rglob("*.html")}
ROWS = re.compile(r"<tr\b(?:(?!<tr\b).)*?</tr>", re.S)


def test_no_row_of_a_table_has_an_eye():
    eye = re.compile(r"icon\(['\"]eye['\"]|view_button\(|view_file_button\(")
    assert [name for name, text in TEMPLATES.items() for row in ROWS.findall(text) if eye.search(row)] == []


def test_a_row_that_opens_has_a_link_for_the_keyboard():
    opening = {name: len(re.findall(r"data-(?:open|expand)=", text)) for name, text in TEMPLATES.items()}
    without = [name for name, count in opening.items() if count and not re.search(r"class=\"[^\"]*\b(?:row-link|archive-name)\b", TEMPLATES[name])]
    assert sum(opening.values()) >= 20
    assert without == []


def test_the_script_is_on_every_page_and_only_once():
    # Twice on a page, a row with Ctrl held down would open two tabs
    assert [name for name, text in TEMPLATES.items() if "filename='js/open_row.js'" in text] == ["layouts/app_shell.html"]
