# sitekit tables in and out: read an uploaded CSV, TSV or XLSX file; write CSV and a plain XLSX workbook
"""Spreadsheet files the sites take and give, with the standard library only.

Plain words: a buyer can upload an order list saved from a spreadsheet, and a sales manager can import contacts from
one, so the sites read CSV, tab-separated text and .xlsx spreadsheets. They also hand out price lists and reports as
.xlsx spreadsheets that LibreOffice Calc opens directly. An .xlsx file is a zip of a few XML files; this module reads and
writes the plain kind (one sheet of text and numbers), which is what a spreadsheet app exports.
"""
import csv as _csv
import io as _io
import re as _re
import zipfile as _zip
from xml.etree import ElementTree as _ET
from xml.sax.saxutils import escape as _xesc

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PNS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_ROWS = 5000


class TableError(ValueError):
    """A file the site cannot read; the message is shown to the person who uploaded it."""


def _clean(v):
    if v is None:
        return ""
    s = str(v).replace(" ", " ").strip()
    return s


def _num_text(s):
    """'4.0' -> '4' so quantities typed as whole numbers read back as they were typed."""
    try:
        f = float(s)
    except ValueError:
        return s
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return repr(f) if len(repr(f)) < len(s) else s


def _col_index(ref):
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx(data):
    try:
        z = _zip.ZipFile(_io.BytesIO(data))
    except _zip.BadZipFile:
        raise TableError("The file is not a readable .xlsx spreadsheet. Save it again as .xlsx or .csv.")
    names = set(z.namelist())
    if "xl/workbook.xml" not in names:
        if "content.xml" in names:
            raise TableError("This looks like an OpenDocument spreadsheet (.ods). Save it as .xlsx or .csv and upload it again.")
        raise TableError("The file is not a readable .xlsx spreadsheet. Save it again as .xlsx or .csv.")
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = _ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.iter(NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
    wb = _ET.fromstring(z.read("xl/workbook.xml"))
    first = wb.find(NS + "sheets/" + NS + "sheet")
    target = "xl/worksheets/sheet1.xml"
    if first is not None and "xl/_rels/workbook.xml.rels" in names:
        rid = first.get(RNS + "id")
        rels = _ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        for r in rels.iter(PNS + "Relationship"):
            if r.get("Id") == rid:
                t = r.get("Target") or ""
                target = t.lstrip("/") if t.startswith("/") else "xl/" + t
    if target not in names:
        raise TableError("The workbook has no sheet the site can read.")
    sheet = _ET.fromstring(z.read(target))
    rows = []
    for row in sheet.iter(NS + "row"):
        cells = {}
        for c in row.iter(NS + "c"):
            ref = c.get("r") or ""
            t = c.get("t") or "n"
            v = c.find(NS + "v")
            if t == "s" and v is not None:
                try:
                    val = shared[int(v.text)]
                except (ValueError, IndexError):
                    val = ""
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(NS + "t"))
            elif t == "b" and v is not None:
                val = "TRUE" if v.text == "1" else "FALSE"
            else:
                val = _num_text(v.text) if v is not None and v.text is not None else ""
            idx = _col_index(ref) if ref else len(cells)
            cells[idx] = _clean(val)
        if cells:
            width = max(cells) + 1
            rows.append([cells.get(i, "") for i in range(width)])
        if len(rows) > MAX_ROWS:
            raise TableError("The file has more than %d rows. Split it into smaller files." % MAX_ROWS)
    return rows


def read_text_table(data):
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if "\x00" in text:
        raise TableError("The file is not a text file. Upload a .csv, .tsv or .xlsx file.")
    sample = text[:4096]
    delim = "\t" if sample.count("\t") > sample.count(",") and sample.count("\t") > sample.count(";") else (
        ";" if sample.count(";") > sample.count(",") else ",")
    rows = []
    for r in _csv.reader(_io.StringIO(text), delimiter=delim):
        rows.append([_clean(x) for x in r])
        if len(rows) > MAX_ROWS:
            raise TableError("The file has more than %d rows. Split it into smaller files." % MAX_ROWS)
    return rows


def read_table(filename, data):
    """An uploaded file as a list of rows (lists of text), blank rows dropped. Raises TableError with a message for the page."""
    if not data:
        raise TableError("The file is empty.")
    name = (filename or "").lower()
    if name.endswith((".xls",)) and not data.startswith(b"PK"):
        raise TableError("Old .xls spreadsheets are not supported. Save the file as .xlsx or .csv.")
    if name.endswith(".ods"):
        raise TableError("OpenDocument spreadsheets (.ods) are not supported. Save the file as .xlsx or .csv.")
    if name.endswith((".xlsx", ".xlsm")) or data.startswith(b"PK"):
        rows = read_xlsx(data)
    elif name.endswith((".csv", ".tsv", ".txt")) or not name:
        rows = read_text_table(data)
    else:
        raise TableError("Upload a .csv, .tsv or .xlsx file.")
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        raise TableError("The file has no rows.")
    return rows


def find_header(rows, wanted):
    """Find the header row: `wanted` maps a key to the header words that name it ({"sku": ["item number", "sku"]}).
 Returns ({key: column index}, index of the first data row); the first row counts as data when no header matches."""
    norm = lambda s: _re.sub(r"[^a-z0-9#]+", " ", (s or "").lower()).strip()
    for hi, row in enumerate(rows[:5]):
        cols = {}
        for i, cell in enumerate(row):
            c = norm(cell)
            for key, names in wanted.items():
                if key not in cols and c in [norm(n) for n in names]:
                    cols[key] = i
        if len(cols) >= min(2, len(wanted)):
            return cols, hi + 1
    return {}, 0


# section: writing
def _col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def xlsx_bytes(header, rows, sheet="Sheet1", widths=None):
    """A one-sheet .xlsx workbook: a bold header row, then the rows (numbers stay numbers, everything else is text)."""
    sheet = _re.sub(r"[\[\]\*\?/\\:]", " ", sheet)[:31] or "Sheet1"
    strings, index = [], {}

    def sidx(s):
        if s not in index:
            index[s] = len(strings)
            strings.append(s)
        return index[s]

    xml_rows = []
    all_rows = [list(header)] + [list(r) for r in rows]
    for ri, r in enumerate(all_rows, 1):
        cells = []
        for ci, v in enumerate(r):
            ref = "%s%d" % (_col_letter(ci), ri)
            style = ' s="1"' if ri == 1 else ""
            if v is None or v == "":
                continue
            if _is_number(v) and ri > 1:
                cells.append('<c r="%s"%s><v>%s</v></c>' % (ref, style, repr(v) if isinstance(v, float) else str(v)))
            else:
                cells.append('<c r="%s" t="s"%s><v>%d</v></c>' % (ref, style, sidx(str(v))))
        xml_rows.append('<row r="%d">%s</row>' % (ri, "".join(cells)))
    ncols = max((len(r) for r in all_rows), default=1)
    if widths is None:
        widths = []
        for ci in range(ncols):
            w = max((len(str(r[ci])) for r in all_rows if ci < len(r) and r[ci] is not None), default=8)
            widths.append(min(60, max(8, w + 2)))
    cols = "".join('<col min="%d" max="%d" width="%s" customWidth="1"/>' % (i + 1, i + 1, w) for i, w in enumerate(widths))
    sheet_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
                 '<cols>%s</cols><sheetData>%s</sheetData></worksheet>') % (cols, "".join(xml_rows))
    sst = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%d" uniqueCount="%d">%s</sst>') % (
        len(strings), len(strings), "".join('<si><t xml:space="preserve">%s</t></si>' % _xesc(s) for s in strings))
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
              '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="%s" sheetId="1" r:id="rId1"/></sheets></workbook>') % _xesc(sheet, {'"': "&quot;"})
    wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
               '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
               '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
               '</Relationships>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
    ctypes = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="xml" ContentType="application/xml"/>'
              '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
              '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
              '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
              '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
              '</Types>')
    buf = _io.BytesIO()
    with _zip.ZipFile(buf, "w", _zip.ZIP_DEFLATED) as z:
        # fixed timestamps so the same data gives the same bytes
        for name, body in (("[Content_Types].xml", ctypes), ("_rels/.rels", rels), ("xl/workbook.xml", workbook),
                           ("xl/_rels/workbook.xml.rels", wb_rels), ("xl/styles.xml", styles),
                           ("xl/sharedStrings.xml", sst), ("xl/worksheets/sheet1.xml", sheet_xml)):
            zi = _zip.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = _zip.ZIP_DEFLATED
            z.writestr(zi, body.encode("utf-8"))
    return buf.getvalue()


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
