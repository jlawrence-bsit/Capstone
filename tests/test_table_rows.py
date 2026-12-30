"""Status marks in table rows are never sliced: css/table_rows.css and js/table_rows.js must name the same marks."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
CSS = (STATIC / "css" / "table_rows.css").read_text(encoding="utf-8")
JS = (STATIC / "js" / "table_rows.js").read_text(encoding="utf-8")
MARKS = re.search(r"var MARKS = '([^']+)'", JS).group(1)


def test_css_and_script_name_the_same_marks():
    # The cap, the widest a mark gets (closed and open row), and a mark on a line of its own
    assert CSS.count(f":is({MARKS})") == 4


def test_a_cell_with_a_mark_has_room_for_more_than_two_lines():
    size = lambda name: int(re.search(rf"--{name}:\s*(\d+)px", CSS).group(1))
    assert size("row-most") >= size("row-lines") + 30  # the two lines and a mark under them
    assert re.search(r":has\(:is\([^)]*\)\)\) \{ max-height: var\(--row-fits, var\(--row-most\)\)", CSS)


def test_a_click_on_a_row_that_opens_its_record_never_shows_the_full_text_instead():
    cell_of = JS[JS.index("function cellOf"):JS.index('document.addEventListener("click"')]
    assert "tr[data-open]" in cell_of  # the row opens its record; its full text is shown when the mouse rests on it
    assert "pointer-events: none" in CSS[CSS.index(".desc-tip {"):]  # a click goes through it, to the row under it
