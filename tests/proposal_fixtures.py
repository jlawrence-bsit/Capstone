"""Test proposals for Import from Proposal, all made from one table definition so every format holds the same items.

The layout follows the proposal template: a DETAILED BUDGETARY REQUIREMENTS table with the columns
Category | Particulars | Qty | Unit | Unit Cost | Total | AIP Ref. No., a PROCUREMENT and a NON-PROCUREMENT section,
categories written once in a merged Category cell, AIP Ref. No. merged over several items, and wrapped descriptions.

    python tests/proposal_fixtures.py      writes every file to tests/fixtures/generated/

Formats: DOCX (Word XML), digital PDF (text and ruled lines), scanned PDF and photos (images of the pages, tilted and
blurred a little), XLSX and CSV. DOC, ODT and RTF are converted from the DOCX with LibreOffice when it is installed.
"""

import csv
import io
import random
import subprocess
import sys
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent / "fixtures" / "generated"
COLUMNS = ("Category", "Particulars", "Qty", "Unit", "Unit Cost", "Total", "AIP Ref. No.")
WIDTHS = (0.9, 2.35, 0.5, 0.7, 0.95, 1.0, 0.9)  # inches: 7.3, inside the margins


def money(value):
    return f"{Decimal(value):,.2f}"


# ------------------------------------------------------------------ the proposals
def item(particulars, qty, unit, cost, total=None):
    total = Decimal(qty) * Decimal(cost) if total is None else Decimal(total)
    return {"particulars": particulars, "qty": str(qty), "unit": unit, "unit_cost": f"{Decimal(cost):.2f}",
            "total": f"{total:.2f}"}


BASIC = {
    "title": "Foundation Day Celebration",
    "procurement": [
        # (category, AIP Ref. No. groups: [(aip, [items])])
        ("A. MOOE", [
            ("1000-001", [item("Bond paper, A4, 70 gsm", 10, "ream", "250.50"),
                          item("Ballpen, black, 0.5 mm", 5, "box", "120.00")]),
            ("1000-002", [item("Tarpaulin printing, 3 x 6 ft, full colour with eyelets and rope for hanging", 2,
                               "piece", "850.00")]),
        ]),
        ("B. CO", [
            ("2000-015", [item("Laptop computer, 14 inch, 16 GB RAM", 1, "unit", "45000.00")]),
        ]),
    ],
    "non_procurement": [
        ("A. MOOE", [("3000-001", [item("Honorarium for resource speaker", 1, "lot", "5000.00"),
                                   item("Meals for participants", 40, "pax", "150.00")])]),
    ],
}


def _large():
    rng = random.Random(7)
    things = ["Printer ink cartridge, black", "Folder, long, expanding", "Stapler, heavy duty", "Whiteboard marker",
              "Extension cord, 5 m", "Electric fan, stand type", "Projector screen", "Bond paper, long",
              "Sticky notes, 3 x 3 in", "Paper clips, jumbo", "Correction tape", "Scissors, 8 inch",
              "Masking tape, 1 inch", "Glue stick", "Index cards", "Rubber bands", "Puncher, 2 hole",
              "Calculator, 12 digit", "Clear book, 20 pockets", "Certificate holder"]
    units = ["piece", "box", "pack", "set", "unit", "ream", "roll"]
    categories = []
    for name, count, start in (("A. MOOE", 22, 1000), ("B. PS", 6, 4000), ("C. CO", 12, 2000)):
        groups = []
        for g in range(0, count, 3):
            members = []
            for i in range(g, min(count, g + 3)):
                label = f"{things[(i + start) % len(things)]} ({name[3:]} item {i + 1})"
                members.append(item(label, rng.randint(1, 60), rng.choice(units), f"{rng.randint(20, 9000)}.{rng.choice(['00', '50', '25'])}"))
            groups.append((f"{start}-{g // 3 + 1:03d}", members))
        categories.append((name, groups))
    # one total that does not match Qty x Unit Cost: imported as written, with a warning
    wrong = categories[0][1][1][1][0]
    wrong["total"] = f"{Decimal(wrong['total']) + 100:.2f}"
    return {"title": "Intramurals and Sports Fest", "procurement": categories,
            "non_procurement": [("A. MOOE", [("3000-009", [item("Transportation allowance", 12, "pax", "300.00")])])]}


LARGE = _large()
NO_SECTION = {"title": "Seminar", "procurement": None,
              "non_procurement": [("A. MOOE", [("3000-001", [item("Snacks", 30, "pax", "80.00")])])]}


def expected(proposal):
    """The PROCUREMENT rows the importer must return."""
    rows = []
    for category, groups in proposal["procurement"] or []:
        for aip, members in groups:
            for m in members:
                rows.append({"category": category.split(". ", 1)[1], "aip_ref": aip, **m})
    return rows


# ------------------------------------------------------------------ the table, as cells
def table(proposal, procurement_heading="I. PROCUREMENT"):
    """Rows of cells {text, span, rows}; None where a merged cell covers. Wrapped lines are kept in one cell."""
    rows = [[{"text": c, "header": True} for c in COLUMNS]]

    def section(heading, categories):
        rows.append([{"text": heading, "span": 7, "bold": True}] + [None] * 6)
        for category, groups in categories:
            members = [(aip, m, i == 0) for aip, ms in groups for i, m in enumerate(ms)]
            for index, (aip, m, first_of_group) in enumerate(members):
                group_size = next(len(ms) for a, ms in groups if a == aip)
                rows.append([
                    {"text": category, "rows": len(members)} if index == 0 else None,
                    {"text": m["particulars"]}, {"text": m["qty"], "num": True}, {"text": m["unit"]},
                    {"text": money(m["unit_cost"]), "num": True}, {"text": money(m["total"]), "num": True},
                    {"text": aip, "rows": group_size} if first_of_group else None,
                ])
            subtotal = sum(Decimal(m["total"]) for _, m, _ in members)
            rows.append([{"text": ""}, {"text": "Sub-total", "bold": True}, {"text": ""}, {"text": ""}, {"text": ""},
                         {"text": money(subtotal), "num": True, "bold": True}, {"text": ""}])

    if proposal["procurement"] is not None:
        section(procurement_heading, proposal["procurement"])
    section("II. NON-PROCUREMENT", proposal["non_procurement"])
    return rows


# ------------------------------------------------------------------ Word
def docx(proposal, path, split_after=None):
    """split_after: break the table into two tables after that many item rows, the second with its own header row
    (as when a table is cut across pages by hand)."""
    rows = table(proposal)
    if split_after:  # at the first row after it where no merged cell is still open
        split_after = next(r for r in range(split_after, len(rows)) if _breakable(rows)[r])
    tables = [rows] if not split_after else [rows[:split_after + 1], [rows[0]] + rows[split_after + 1:]]
    body = [_w_p("COLLEGE OF COMPUTER STUDIES", bold=True), _w_p(f"Proposal: {proposal['title']}"),
            _w_p("DETAILED BUDGETARY REQUIREMENTS", bold=True)]
    for part in tables:
        body.append(_w_table(part))
        body.append(_w_p(""))
    body.append(_w_p("Prepared by: Event Head"))
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                + "".join(body) + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/></w:sectPr></w:body></w:document>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", document)


def _w_p(text, bold=False):
    paragraphs = text.split("\n")
    run = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return "".join(f"<w:p><w:r>{run}<w:t xml:space=\"preserve\">{escape(t)}</w:t></w:r></w:p>" for t in paragraphs)


def _w_table(rows):
    grid = "".join(f'<w:gridCol w:w="{int(w * 1440)}"/>' for w in WIDTHS)
    borders = "".join(f'<w:{s} w:val="single" w:sz="6" w:color="000000"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    xml = [f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>{borders}</w:tblBorders></w:tblPr><w:tblGrid>{grid}</w:tblGrid>']
    open_rows = {}  # column -> rows left in a vertical merge
    for row in rows:
        header = any(c and c.get("header") for c in row)
        xml.append("<w:tr>" + ("<w:trPr><w:tblHeader/></w:trPr>" if header else ""))
        column = 0
        while column < len(row):
            cell = row[column]
            if cell is None and open_rows.get(column, 0) > 0:
                open_rows[column] -= 1
                xml.append(f'<w:tc><w:tcPr><w:tcW w:w="{int(WIDTHS[column] * 1440)}" w:type="dxa"/><w:vMerge/></w:tcPr><w:p/></w:tc>')
                column += 1
                continue
            if cell is None:
                column += 1
                continue
            span, merge = cell.get("span", 1), ""
            if cell.get("rows", 1) > 1:
                open_rows[column] = cell["rows"] - 1
                merge = '<w:vMerge w:val="restart"/>'
            width = int(sum(WIDTHS[column:column + span]) * 1440)
            props = f'<w:tcW w:w="{width}" w:type="dxa"/>' + (f'<w:gridSpan w:val="{span}"/>' if span > 1 else "") + merge
            xml.append(f"<w:tc><w:tcPr>{props}</w:tcPr>{_w_p(cell['text'], cell.get('bold') or cell.get('header'))}</w:tc>")
            column += span
        xml.append("</w:tr>")
    xml.append("</w:tbl>")
    return "".join(xml)


# ------------------------------------------------------------------ page layout shared by PDF and images
PAGE_W, PAGE_H, MARGIN, LINE, PAD = 8.5 * 72, 11 * 72, 0.6 * 72, 11.0, 4.0
FONT_SIZE = 8.5


def _wrap(text, width_pt):
    per_line = max(4, int(width_pt / (FONT_SIZE * 0.5)))
    lines, current = [], ""
    for word in text.split():
        if current and len(current) + 1 + len(word) > per_line:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return lines + [current] if current else [""]


def layout(proposal, rows_per_page=None):
    """Pages of drawing instructions in points from the top-left: ('text', x, y, string, bold) and ('rect', x, y, w, h).
    The header row is repeated on every page; a page never breaks inside a merged cell."""
    rows = table(proposal)
    xs = [MARGIN]
    for w in WIDTHS:
        xs.append(xs[-1] + w * 72)
    heights = []
    for row in rows:
        h = LINE + 2 * PAD
        for c, cell in enumerate(row):
            if cell:
                width = xs[c + cell.get("span", 1)] - xs[c] - 2 * PAD
                h = max(h, len(_wrap(cell["text"], width)) * LINE + 2 * PAD)
        heights.append(h)
    breakable = _breakable(rows)
    pages, current, y = [], [], None
    title_lines = [("COLLEGE OF COMPUTER STUDIES", True), (f"Proposal: {proposal['title']}", False),
                   ("DETAILED BUDGETARY REQUIREMENTS", True)]
    y = MARGIN
    for text, bold in title_lines:
        current.append(("text", MARGIN, y, text, bold))
        y += 16
    y += 8
    r, count = 1, 0
    current, y = _draw_row(current, rows, 0, xs, heights, y, rows)
    while r < len(rows):
        # the rows up to the next place a page may break go together
        end = r
        while end < len(rows) - 1 and not breakable[end]:
            end += 1
        block = sum(heights[r:end + 1])
        if y + block > PAGE_H - MARGIN or (rows_per_page and count >= rows_per_page):
            pages.append(current)
            current, y, count = [], MARGIN, 0
            current, y = _draw_row(current, rows, 0, xs, heights, y, rows)  # repeated header
        for i in range(r, end + 1):
            current, y = _draw_row(current, rows, i, xs, heights, y, rows, start=r)
            count += 1
        r = end + 1
    current.append(("text", MARGIN, y + 24, "Prepared by: Event Head", False))
    pages.append(current)
    return pages


def _breakable(rows):
    """For each row: may a table or page break after it? Not while a merged cell is still open."""
    open_until, result = {}, []
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            if cell and cell.get("rows", 1) > 1:
                open_until[c] = r + cell["rows"] - 1
        result.append(all(end <= r for end in open_until.values()))
    return result


def _draw_row(drawing, rows, r, xs, heights, y, all_rows, start=None):
    row = rows[r]
    for c, cell in enumerate(row):
        if not cell:
            continue
        span, down = cell.get("span", 1), cell.get("rows", 1)
        w, h = xs[c + span] - xs[c], sum(heights[r:r + down])
        drawing.append(("rect", xs[c], y, w, h))
        for i, line in enumerate(_wrap(cell["text"], w - 2 * PAD)):
            if not line:
                continue
            bold = bool(cell.get("bold") or cell.get("header"))
            if cell.get("num"):
                drawing.append(("rtext", xs[c] + w - PAD, y + PAD + i * LINE, line, bold))
            else:
                drawing.append(("text", xs[c] + PAD, y + PAD + i * LINE, line, bold))
    return drawing, y + heights[r]


# ------------------------------------------------------------------ digital PDF (text and lines, no images)
def pdf(proposal, path, rows_per_page=None):
    pages = layout(proposal, rows_per_page)
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    kids = []
    for drawing in pages:
        ops = ["0.6 w"]
        for op in drawing:
            if op[0] == "rect":
                _, x, y, w, h = op
                ops.append(f"{x:.2f} {PAGE_H - y - h:.2f} {w:.2f} {h:.2f} re S")
            else:
                kind, x, y, text, bold = op
                size = FONT_SIZE if kind != "text" or x != MARGIN or y > 120 else 11
                if kind == "rtext":
                    x -= len(text) * size * 0.5
                safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"BT /F{2 if bold else 1} {size} Tf {x:.2f} {PAGE_H - y - size:.2f} Td ({safe}) Tj ET")
        stream = "\n".join(ops).encode("cp1252")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
        content = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] "
                       f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content} 0 R >>")
        kids.append(len(objects))
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    _write_pdf(objects, path)


def _write_pdf(objects, path):
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        body = body if isinstance(body, bytes) else body.encode("latin-1")
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    Path(path).write_bytes(out.getvalue())


# ------------------------------------------------------------------ scans and photos
def page_images(proposal, dpi=200, rows_per_page=None):
    from PIL import Image, ImageDraw, ImageFont
    scale = dpi / 72
    fonts = {}

    def font(bold, size):
        key = (bold, size)
        if key not in fonts:
            name = "arialbd.ttf" if bold else "arial.ttf"
            try:
                fonts[key] = ImageFont.truetype(str(Path("C:/Windows/Fonts") / name), int(size * scale))
            except OSError:
                fonts[key] = ImageFont.load_default(int(size * scale))
        return fonts[key]

    images = []
    for drawing in layout(proposal, rows_per_page):
        image = Image.new("L", (int(PAGE_W * scale), int(PAGE_H * scale)), 255)
        draw = ImageDraw.Draw(image)
        for op in drawing:
            if op[0] == "rect":
                _, x, y, w, h = op
                draw.rectangle([x * scale, y * scale, (x + w) * scale, (y + h) * scale], outline=0, width=max(2, int(scale)))
            else:
                kind, x, y, text, bold = op
                size = FONT_SIZE if kind != "text" or x != MARGIN or y > 120 else 11
                f = font(bold, size)
                if kind == "rtext":
                    x -= draw.textlength(text, font=f) / scale
                draw.text((x * scale, y * scale), text, font=f, fill=0)
        images.append(image)
    return images


def scanned(image, seed):
    """A flatbed scan: a slight tilt, grey paper and a little noise."""
    from PIL import Image, ImageFilter
    rng = random.Random(seed)
    image = image.rotate(rng.uniform(-1.2, 1.2), resample=Image.BICUBIC, expand=False, fillcolor=255)
    image = image.filter(ImageFilter.GaussianBlur(0.6))
    return _noise(image, rng, 10).point(lambda v: min(255, int(v * 0.93 + 8)))


def photo(image, seed):
    """A phone photo: seen at a slight angle, on a desk, blurred and grainy."""
    from PIL import Image, ImageFilter
    rng = random.Random(seed)
    w, h = image.size
    canvas = Image.new("L", (int(w * 1.12), int(h * 1.12)), 90)
    canvas.paste(image, (int(w * 0.06), int(h * 0.06)))
    W, H = canvas.size
    d = 0.025
    quad = [rng.uniform(0, d) * W, rng.uniform(0, d) * H, rng.uniform(0, d) * W, H - rng.uniform(0, d) * H,
            W - rng.uniform(0, d) * W, H - rng.uniform(0, d) * H, W - rng.uniform(0, d) * W, rng.uniform(0, d) * H]
    canvas = canvas.transform((W, H), Image.QUAD, quad, resample=Image.BICUBIC, fillcolor=90)
    canvas = canvas.rotate(rng.uniform(-2.5, 2.5), resample=Image.BICUBIC, fillcolor=90)
    canvas = canvas.filter(ImageFilter.GaussianBlur(0.8))
    return _noise(canvas, rng, 14).convert("RGB")


def _noise(image, rng, amount):
    import numpy
    array = numpy.asarray(image, dtype="int16")
    noise = numpy.random.default_rng(rng.randint(0, 10_000)).normal(0, amount / 3, array.shape)
    from PIL import Image
    return Image.fromarray(numpy.clip(array + noise, 0, 255).astype("uint8"))


# ------------------------------------------------------------------ spreadsheets
def xlsx(proposal, path):
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = "Budget"
    sheet.append(["DETAILED BUDGETARY REQUIREMENTS"])
    for r, row in enumerate(table(proposal), start=2):
        for c, cell in enumerate(row, start=1):
            if not cell:
                continue
            value = cell["text"]
            if cell.get("num") and value:
                value = float(value.replace(",", "")) if "." in value else int(value)
            sheet.cell(r, c, value)
            span, down = cell.get("span", 1), cell.get("rows", 1)
            if span > 1 or down > 1:
                sheet.merge_cells(start_row=r, start_column=c, end_row=r + down - 1, end_column=c + span - 1)
    book.save(path)


def csv_file(proposal, path):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["DETAILED BUDGETARY REQUIREMENTS"])
        for row in table(proposal):
            writer.writerow(["" if not c else c["text"] for c in row])


# ------------------------------------------------------------------ everything
def libreoffice_copy(source, extension, out_dir):
    sys.path.insert(0, str(ROOT))
    from services.shared.proposal_import import find_libreoffice
    office = find_libreoffice()
    if not office:
        return None
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([office, f"-env:UserInstallation={Path(profile).as_uri()}", "--headless", "--convert-to",
                        extension, "--outdir", str(out_dir), str(source)], capture_output=True, timeout=180, check=False)
    target = Path(out_dir) / f"{Path(source).stem}.{extension}"
    return target if target.is_file() else None


def build(out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for name, proposal in (("basic", BASIC), ("large", LARGE)):
        docx(proposal, out / f"{name}.docx"); made.append(f"{name}.docx")
        pdf(proposal, out / f"{name}.pdf", rows_per_page=None if name == "basic" else 18); made.append(f"{name}.pdf")
        xlsx(proposal, out / f"{name}.xlsx"); made.append(f"{name}.xlsx")
        csv_file(proposal, out / f"{name}.csv"); made.append(f"{name}.csv")
        pages = page_images(proposal, rows_per_page=None if name == "basic" else 18)
        scans = [scanned(p, i) for i, p in enumerate(pages)]
        scans[0].save(out / f"{name}_scanned.pdf", save_all=True, append_images=scans[1:], resolution=200)
        made.append(f"{name}_scanned.pdf")
        for i, page in enumerate(pages, start=1):
            photo(page, 100 + i).save(out / f"{name}_photo_p{i}.jpg", quality=88)
            made.append(f"{name}_photo_p{i}.jpg")
    docx(LARGE, out / "large_split.docx", split_after=20); made.append("large_split.docx")
    docx(NO_SECTION, out / "no_procurement.docx"); made.append("no_procurement.docx")
    (out / "damaged.docx").write_bytes(b"PK\x03\x04 this is not really a word file"); made.append("damaged.docx")
    (out / "damaged.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Catalog"); made.append("damaged.pdf")
    for extension in ("doc", "odt", "rtf"):
        copy = libreoffice_copy(out / "basic.docx", extension, out)
        made.append(copy.name if copy else f"basic.{extension} (skipped: LibreOffice not installed)")
    return made


if __name__ == "__main__":
    for line in build():
        print(line)


# ------------------------------------------------------------------ password-protected PDF
_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def _rc4(key, data):
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(byte ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def encrypt_pdf(data, user_password, owner_password="owner"):
    """A copy of a PDF written by this module (or make_pdf in test_proposal_number: no strings outside streams) that
    needs `user_password` to open: the standard security handler, RC4 40-bit (revision 2)."""
    import hashlib
    import re
    import struct
    padded = lambda p: (p.encode("latin-1") + _PAD)[:32]  # noqa: E731
    o = _rc4(hashlib.md5(padded(owner_password)).digest()[:5], padded(user_password))
    permissions, file_id = -4, b"ccsfp-test-pdf-1"
    key = hashlib.md5(padded(user_password) + o + struct.pack("<i", permissions) + file_id).digest()[:5]
    objects = re.findall(rb"(\d+) 0 obj\n(.*?)\nendobj\n", data, re.S)
    out, offsets = b"%PDF-1.4\n", []
    for number, body in objects:
        stream = re.match(rb"(<< /Length )(\d+)( >>\nstream\n)(.*)(\nendstream)$", body, re.S)
        if stream:
            object_key = hashlib.md5(key + int(number).to_bytes(3, "little") + b"\0\0").digest()[:10]
            sealed = _rc4(object_key, stream.group(4))
            body = stream.group(1) + str(len(sealed)).encode() + stream.group(3) + sealed + stream.group(5)
        offsets.append(len(out))
        out += number + b" 0 obj\n" + body + b"\nendobj\n"
    handler = len(objects) + 1
    offsets.append(len(out))
    out += (f"{handler} 0 obj\n<< /Filter /Standard /V 1 /R 2 /O <{o.hex()}> /U <{_rc4(key, _PAD).hex()}> "
            f"/P {permissions} >>\nendobj\n").encode()
    xref = len(out)
    out += f"xref\n0 {handler + 1}\n0000000000 65535 f \n".encode() + "".join(f"{x:010d} 00000 n \n" for x in offsets).encode()
    out += (f"trailer\n<< /Size {handler + 1} /Root 1 0 R /Encrypt {handler} 0 R /ID [<{file_id.hex()}> <{file_id.hex()}>] >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return out
