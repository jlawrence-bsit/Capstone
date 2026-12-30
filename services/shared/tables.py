"""What people write in inventory files, made plain: headings over two rows, merged cells, several tables on one sheet, totals and
signatures under a table, and dates and amounts written in any usual way. Nothing here knows the fields of a list: the callers do."""
import csv
import io
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation

HEADING_LONGEST = 80


class Grid(list):
    """The rows of a sheet. merged: its merged cells, [(first row, last row, first column, last column)], counted from 0."""

    def __init__(self, rows=(), merged=()):
        super().__init__(rows)
        self.merged = list(merged)


def text_of(cell):
    return " ".join(cell.split()) if isinstance(cell, str) else ""


def _at(row, position):
    return row[position] if position < len(row) else ""


def _plain(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def is_blank(cell):
    return cell is None or isinstance(cell, str) and not cell.strip()


def _words_only(row):
    """Whether every cell of a row could be a heading: words, no number, date or code."""
    filled = [cell for cell in row if not is_blank(cell)]
    return bool(filled) and all(isinstance(cell, str) and len(cell) <= HEADING_LONGEST and re.search(r"[^\W\d_]", cell)
                                and not re.search(r"\d{3,}", cell) for cell in filled)


# ------------------------------------------------------------------ headings
def two_rows(grid, upper, known):
    """The names of a heading written over two rows, `upper` and the one under it ("Acquisition" over "Date" and "Cost"), or None
    when they are not one heading. known(name): whether a name is one of a field."""
    if upper < 0 or upper + 1 >= len(grid):
        return None
    above, below = grid[upper], grid[upper + 1]
    if not _words_only(above) or not _words_only(below):
        return None
    width = max(len(above), len(below))
    over = {}  # {column: the first column of the merged heading above it}
    for r0, r1, c0, c1 in getattr(grid, "merged", ()):
        if r0 <= upper <= r1 and c1 > c0:
            if c0 == 0 and c1 >= width - 1:
                return None  # a title over the whole table
            over.update({c: c0 for c in range(c0, c1 + 1)})
    top = [text_of(_at(above, c)) for c in range(width)]
    low = [text_of(_at(below, c)) for c in range(width)]
    low = ["" if low[c] == top[c] else low[c] for c in range(width)]  # one cell over both rows
    if sum(map(bool, low)) < (1 if over else 2):
        return None
    group, start = [None] * width, None
    for c in range(width):
        if c in over:
            group[c], start = over[c], None
        elif top[c]:
            start = c if low[c] else None
            if start is not None and (c + 1 >= width or top[c + 1] or not low[c + 1]):
                return None  # two names one over the other: a heading, and a row of its table
            group[c] = start
        elif low[c] and start is not None:
            group[c] = start
        else:
            start = None
    twice = Counter(_plain(name) for name in low if name)
    names, better = [], False
    for c in range(width):
        if not low[c]:
            names.append(top[c])
            continue
        head = top[group[c]] if group[c] is not None else ""
        both = f"{head} {low[c]}".strip()
        if head and (known(both) or twice[_plain(low[c])] > 1 or c in over and not known(low[c])):
            names.append(both)
            better = better or c in over
        else:
            names.append(low[c])
    count = lambda cells: sum(1 for cell in cells if cell and known(cell))
    return names if better or count(names) > max(count(top), count(low)) else None


def split(grid, known, identifies):
    """The tables of a sheet, one grid each: another heading further down, with other columns, starts another table. One heading row
    that names the same columns twice is two tables side by side. [(title above it or "", grid)]."""
    starts, last = [], None
    for index, row in enumerate(grid):
        names = [text_of(cell) for cell in row]
        if sum(1 for name in names if name and known(name)) < 2 or not any(name and identifies(name) for name in names) or not _words_only(row):
            continue
        plain = [_plain(name) for name in names]
        if plain != last and not (starts and index == starts[-1] + 1):
            starts.append(index)
        last = plain
    if not starts:
        return [("", grid)]
    parts = []
    for n, start in enumerate(starts):
        first, title = start, ""
        if n and start and sum(1 for cell in grid[start - 1] if not is_blank(cell)) == 1:
            title = next(text_of(cell) for cell in grid[start - 1] if not is_blank(cell))
        end = starts[n + 1] if n + 1 < len(starts) else len(grid)
        if n + 1 < len(starts) and end - 1 > start and sum(1 for cell in grid[end - 1] if not is_blank(cell)) == 1:
            end -= 1  # the title of the next table
        if n == 0:
            first = 0
        whole = Grid([[] if index < first else row for index, row in enumerate(grid[:end])], getattr(grid, "merged", ()))
        parts += [(title, part) for part in _side_by_side(whole, start)]
    return parts


def _side_by_side(grid, heading):
    names = [_plain(text_of(cell)) for cell in grid[heading]]
    filled = [c for c, name in enumerate(names) if name]
    if heading and sum(1 for cell in grid[heading - 1] if not is_blank(cell)) > 1:
        return [grid]  # its first row tells them apart: "CPU" and "Monitor" over their own Property No.
    for copies in (2, 3, 4):
        each = len(filled) // copies
        if each < 2 or len(filled) % copies:
            continue
        sets = [filled[n * each:(n + 1) * each] for n in range(copies)]
        if len({tuple(names[c] for c in one) for one in sets}) == 1 and len({names[c] for c in sets[0]}) == each:
            ends = [one[0] for one in sets[1:]] + [max(map(len, grid))]
            return [Grid([row[one[0]:end] for row in grid],
                         [(r0, r1, c0 - one[0], c1 - one[0]) for r0, r1, c0, c1 in getattr(grid, "merged", ()) if one[0] <= c0 < end])
                    for one, end in zip(sets, ends)]
    return [grid]


# ------------------------------------------------------------------ merged cells
_COUNTED = re.compile(r"cost|price|amount|total|value|qty|quantity|balance|^(no|nos|item no|#)\.?$", re.I)  # written once for the merged rows: never repeated


def filled_down(grid, after, headers):
    """The rows under row `after`, each row of a merged cell with its value: one name merged over ten items is the name of all ten."""
    rows = [list(row) for row in grid[after + 1:]]
    for r0, r1, c0, _ in getattr(grid, "merged", ()):
        if r1 <= r0 or r0 <= after or c0 < 0 or c0 >= len(headers) or _COUNTED.search(headers[c0].strip()):
            continue
        value = _at(rows[r0 - after - 1], c0) if r0 - after - 1 < len(rows) else ""
        if is_blank(value):
            continue
        for row in rows[r0 - after:r1 - after]:
            if not any(not is_blank(cell) for cell in row):
                continue  # an empty row is still empty
            row.extend([""] * (c0 + 1 - len(row)))
            if is_blank(row[c0]):
                row[c0] = value
    return rows


# ------------------------------------------------------------------ rows that are not items
_TOTAL = re.compile(r"(?:(?:sub|grand|over ?all)?[ -]*total(?:\s+(?:amount|cost|value|price|items?|units?|quantity|qty|no\.?|number|of)\b.*)?[\s:.\d]*"
                    r"|[*x\s-]*nothing\s+follows[*x\s-]*)", re.I)
_SIGNED = re.compile(r"(?:prepared|noted|checked|approved|certified|received|issued|inspected|reviewed|verified|submitted|conducted|"
                     r"recommend(?:ed|ing)|attested|witnessed|concurred|inventoried)\b[\w\s,/&]{0,30}(?:\bby\b|correct\b|approval\b)\s*:?.{0,60}", re.I)


def asides(rows, number_at=None):
    """{position in rows: "Total" or "Signature"} of the rows (cells as text) under a table that are not items. After "Prepared by:", a row
    without a number is a name or a title. number_at: the column of the items' numbers, when it is known."""
    found, signed = {}, False
    for index, cells in enumerate(rows):
        filled = [cell.strip() for cell in cells if cell.strip()]
        if not filled:
            continue
        number = cells[number_at].strip() if number_at is not None and number_at < len(cells) else ""
        if _TOTAL.fullmatch(filled[0]):
            found[index] = "Total"
        elif _SIGNED.fullmatch(filled[0]) and (not number or number == filled[0]):
            found[index], signed = "Signature", True
        elif signed:
            digits = re.search(r"\d", number if number_at is not None else " ".join(filled))
            if not digits or number_at is None and len(filled) * 2 <= len(cells):
                found[index] = "Signature"
    return found


_PLACE = re.compile(r"\b(lab(?:oratory|oratories)?|room|rm|office|department|dept|building|bldg|library|clinic|floor|hall|registrar|"
                    r"faculty|cashier|accounting|guidance|stock ?room|storage|canteen|gym(?:nasium)?|center|centre)\b", re.I)


def section(cells):
    """The words of a row that is only a line over the items below it ("COMPUTER LABORATORY 1"), or ""."""
    filled = [cell.strip() for cell in cells if cell.strip()]
    if len(cells) < 3 or len(filled) != 1 or len(filled[0]) > 120:
        return ""
    text = filled[0]
    return text if re.search(r"[^\W\d_]{4,}", text) and (" " in text or not re.search(r"\d", text)) and not re.search(r"\d{4}-\d", text) else ""


def place_of(text):
    """The place a section line names, or ""."""
    return " ".join(re.sub(r"^(?:location|room|office)\s*:\s*", "", text, flags=re.I).split()).strip(" :-") if _PLACE.search(text) else ""


# ------------------------------------------------------------------ dates and amounts
_DAY_LAST = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y", "%m/%d/%y", "%m-%d-%y")
_DAY_FIRST = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y")  # only where the first number cannot be a month
_NAMED = ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y", "%Y %b %d", "%Y %B %d", "%d %b %y", "%d %B %y", "%b %d %y", "%B %d %y")


def written_date(text):
    """The date a text is, however it is written ("Sept. 3, 2023", "3rd of May 2023", "25-12-2023", "06/30/2022 10:00 AM"), or None."""
    text = " ".join(str(text or "").split()).lower().strip(" .,;")
    text = re.sub(r"[t ]\s*\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?\s*([ap]\.?m\.?)?\s*(z|[+-]\d\d:?\d\d)?$", "", text)  # a time after it
    text = re.sub(r"^(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?[.,]?\s+", "", text)
    text = re.sub(r"\s*([/.-])\s*(?=\d)", r"\1", text) if re.fullmatch(r"[\d\s/.-]+", text) else text
    patterns = _DAY_LAST + _DAY_FIRST
    if re.search(r"[a-z]", text):
        text = re.sub(r"\bsept\b", "sep", re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text))
        text = " ".join(re.sub(r"\bof\b|\bday\b|[.,/'’-]", " ", text).split())
        text = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text)
        patterns = _NAMED
    for pattern in patterns:
        try:
            found = datetime.strptime(text, pattern).date()
        except ValueError:
            continue
        if 1950 <= found.year <= 2100:
            return found
    return None


def written_year(text):
    """The only year in a text ("May 2023", "05/2023", "FY 2023", "2023 (donated)"), or None when it has none or several."""
    text = str(text or "")
    years = {int(y) for y in re.findall(r"(?<!\d)(?:19[5-9]|20\d)\d(?!\d)", text)}
    if not years:
        short = re.fullmatch(r"\s*([a-z]{3,9})\.?\s*[-'’]\s*(\d\d)\s*", text, re.I)  # May-23
        years = {2000 + int(short[2])} if short and written_date(f"{short[1]} 1 2000") else set()
    return years.pop() if len(years) == 1 else None


_AMOUNT = re.compile(r"(?:php|p|₱)?\.?\s*(?:php|₱)?\s*(-?\d[\d,.\s]*?)\s*(k?)\s*(?:php|pesos?)?\s*(?:[.,]?-+)?\s*"
                     r"(?:(?:/|per\b|each\b|ea\b|only\b|\*|\(|@|vat\b|incl).*)?", re.I | re.S)


def written_amount(text):
    """The amount a text is ("₱42,500.00", "Php. 1,234.00", "12,000/pc", "42,500.00 each", "1.234,56"), as a Decimal, or None."""
    found = _AMOUNT.fullmatch(" ".join(str(text or "").split()))
    if not found:
        return None
    digits = found[1].replace(" ", "").rstrip(".,")
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d{1,2}", digits) or re.fullmatch(r"-?\d+,\d{2}", digits):  # a comma before the centavos
        digits = digits.replace(".", "").replace(",", ".")
    try:
        return Decimal(digits.replace(",", "")) * (1000 if found[2] else 1)
    except InvalidOperation:
        return None


# ------------------------------------------------------------------ text files
def csv_rows(body, score):
    """The rows of a CSV file in any usual encoding, split where its headings come out best: by commas, semicolons, tabs or bars.
    score(cells): how good a row is as a heading."""
    text = None
    if body[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ("utf-16",)
    elif b"\0" in body[:200]:
        encodings = ("utf-16-le" if body[1:2] == b"\0" else "utf-16-be",)
    else:
        encodings = ("utf-8-sig", "cp1252", "latin-1")
    for encoding in encodings:
        try:
            text = body.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = body.decode("latin-1")
    text = text.replace("\0", "")
    if text[:4].lower() == "sep=":  # Excel's own first line, which names the separator
        text = text.partition("\n")[2]
    sample = "\n".join(text.splitlines()[:60])

    def fit(separator):
        rows = [row for row in csv.reader(io.StringIO(sample), delimiter=separator) if any(cell.strip() for cell in row)]
        widths = Counter(len(row) for row in rows if len(row) > 1)
        return max(map(score, rows), default=0), max(widths.values(), default=0)
    separator = max((",", ";", "\t", "|"), key=fit)
    return csv.reader(io.StringIO(text), delimiter=separator)
