# ComputerUseWorld Calc backend (UNO): the calc_* agent tools, calc.locate and calc.snapshot, ported from SheetsWorld's calc_ops.py
"""office_calc: LibreOffice Calc ops for ComputerUseWorld.

Ported from SheetsWorld's src/vm/calc_ops.py (calc_ops-2.1-sheets, proven on the OSWorld VM): the formula parser
(Excel A1 syntax through FormulaParser), GUI-like cell entry, the formula syntax-error rollback, the sort with
Excel semantics, the chart helpers and the cell geometry. What changed for ComputerUseWorld:
 * every op names its spreadsheet (`document`, the file name in the window title), so it works in a window that
 is not in front and with several spreadsheets open;
 * the 16 SheetsWorld tools became 10 (CONTRACT.md section 6): fill_down is write_range's fill_to_row, the sheet
 ops are one manage_sheet, the six chart edits are one edit_chart, and format_range, edit_rows_columns,
 set_view and insert_pivot_table are new (the OSWorld Calc tasks need them);
 * receipts say what was done, never cell values (reading is visual);
 * locate(anchor) gives a cell, a range or a chart's screen rectangle; snapshot gives the checker the state.

Agent tools (tools/apps/calc/agent/tools.json) -> ops:
 calc_write_range calc_sort_range calc_format_range calc_edit_rows_columns calc_manage_sheet calc_set_view
 calc_insert_chart calc_edit_chart calc_insert_pivot_table calc_save
Other ops (not agent tools): calc.locate calc.snapshot calc.get_view calc.read_cells calc.ping
"""
import os
import re
import time

try:
    from . import office_uno as U
except ImportError:  # flat import inside the VM (core.py puts app_ops on sys.path)
    import office_uno as U

uno = U.uno
OpError = U.OpError
VERSION = "office_calc-1.0"
APP = "calc"

MAX_WRITE_CELLS = 5000
MAX_COPY_CELLS = 200000
MAX_TRANSPOSE_CELLS = 50000  # a transposed copy goes through the clipboard (Copy, Paste Special)
MAX_FORMAT_RANGES = 200
MAX_FILL_ROWS = 5000
FILL_SLACK_ROWS = 200
MAX_SORT_CELLS = 50000
MAX_FORMAT_CELLS = 200000
MAX_SNAPSHOT_CELLS = 20000
MAX_DETAIL_CELLS = 3000      # snapshot: formats, merges and hidden rows only up to this size
MAX_READ_CELLS = 200
MAX_CHART_CELLS = 5000
MAX_CHANGED_LIST = 200
BATCH_REPAINT_MIN_CELLS = 50

# LibreOffice cell errors meaning "the formula text could not be parsed" (the GUI refuses the entry): such a write
# is rolled back. Others (#DIV/0!, #NAME?, #REF!, ...) are results the GUI accepts: kept, reported as a warning.
SYNTAX_ERRS = {501, 507, 508, 509, 510, 511, 512, 513, 514, 516, 517, 518, 520, 521}
ERR_NAMES = {501: "Err:501 (invalid character)", 502: "Err:502 (invalid argument)", 503: "#NUM!",
             504: "Err:504 (parameter list error)", 507: "Err:507 (missing pair)",
             508: "Err:508 (bracket or separator error)", 509: "Err:509 (missing operator)",
             510: "Err:510 (missing variable)", 511: "Err:511 (missing variable)", 519: "#VALUE!",
             520: "Err:520 (syntax error)", 522: "Err:522 (circular reference)", 523: "Err:523 (no convergence)",
             524: "#REF!", 525: "#NAME?", 532: "#DIV/0!", 32767: "#N/A"}
_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_NUM_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_PCT_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)%$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$")
_US_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


# --------------------------------------------------------------------------- A1 helpers (pure)
def col2idx(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def idx2col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def a1(c, r):
    return "%s%d" % (idx2col(c), r + 1)


def a1_range(c0, r0, c1, r1):
    return a1(c0, r0) if (c0, r0) == (c1, r1) else "%s:%s" % (a1(c0, r0), a1(c1, r1))


_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]+)$")
_COLONLY_RE = re.compile(r"^\$?([A-Za-z]{1,3})$")
_ROWONLY_RE = re.compile(r"^\$?([0-9]+)$")


def split_sheet(ref):
    """"'My Sheet'!A1:B2" -> ("My Sheet", "A1:B2"); "A1" -> (None, "A1")."""
    ref = ref.strip()
    if "!" not in ref:
        return None, ref
    sh, rest = ref.rsplit("!", 1)
    sh = sh.strip()
    if len(sh) >= 2 and sh[0] == "'" and sh[-1] == "'":
        sh = sh[1:-1].replace("''", "'")
    return sh, rest.strip()


def parse_range(ref):
    """'B2', 'A1:F13', 'A:F' (whole columns, r1 None: resolved against the used area) -> (sheet, c0, r0, c1, r1)."""
    sheet, body = split_sheet(str(ref))
    parts = body.split(":")
    if len(parts) > 2 or not parts[0]:
        raise OpError("bad_argument: bad range %r" % ref)
    m0 = _CELL_RE.match(parts[0])
    if m0:
        c0, r0 = col2idx(m0.group(1)), int(m0.group(2)) - 1
        if len(parts) == 1:
            c1, r1 = c0, r0
        else:
            m1 = _CELL_RE.match(parts[1])
            if not m1:
                raise OpError("bad_argument: bad range %r" % ref)
            c1, r1 = col2idx(m1.group(1)), int(m1.group(2)) - 1
    else:
        m0 = _COLONLY_RE.match(parts[0])
        m1 = _COLONLY_RE.match(parts[1]) if len(parts) == 2 else m0
        if not (m0 and m1):
            raise OpError("bad_argument: bad range %r" % ref)
        c0, c1, r0, r1 = col2idx(m0.group(1)), col2idx(m1.group(1)), 0, None
    if r0 < 0 or c0 < 0 or (r1 is not None and r1 < 0):
        raise OpError("bad_argument: bad range %r" % ref)
    if r1 is not None:
        r0, r1 = min(r0, r1), max(r0, r1)
    c0, c1 = min(c0, c1), max(c0, c1)
    return sheet, c0, r0, c1, r1


def parse_lines(target):
    """Rows or columns for edit_rows_columns: 'C', 'C:E', '5', '5:9' -> ("columns"|"rows", first, last) 0-based."""
    t = str(target or "").strip().replace("$", "")
    parts = t.split(":")
    if len(parts) > 2 or not parts[0]:
        raise OpError("bad_argument: target must be columns such as C or C:E, or rows such as 5 or 5:9; got %r"
                      % target)
    if all(_COLONLY_RE.match(p) for p in parts):
        xs = [col2idx(p) for p in parts]
        return "columns", min(xs), max(xs)
    if all(_ROWONLY_RE.match(p) for p in parts):
        xs = [int(p) - 1 for p in parts]
        if min(xs) < 0:
            raise OpError("bad_argument: rows count from 1, got %r" % target)
        return "rows", min(xs), max(xs)
    raise OpError("bad_argument: target must be columns such as C or C:E, or rows such as 5 or 5:9; got %r" % target)


def qsheet(name):
    return name if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name) else "'%s'" % name.replace("'", "''")


def tsv_rows(tsv):
    if not isinstance(tsv, str):
        raise OpError("bad_argument: tsv must be text")
    tsv = U.tsv_text(tsv).replace("\r\n", "\n").replace("\r", "\n")
    if tsv.endswith("\n"):
        tsv = tsv[:-1]
    return [line.split("\t") for line in tsv.split("\n")]


def entry_kind(text):
    """How the GUI would take a typed entry: ('empty'|'formula'|'text'|'number'|'percent', value)."""
    if text == "":
        return "empty", None
    if text.startswith("=") and len(text) > 1:
        return "formula", text
    if text.startswith("'"):
        return "text", text[1:]
    t = text.strip()
    if _NUM_RE.match(t) or _NUM_THOUSANDS_RE.match(t):
        return "number", float(t.replace(",", ""))
    if _PCT_RE.match(t):
        return "percent", float(t[:-1]) / 100.0
    d = parse_date_entry(t)
    if d is not None:
        return "date", d
    return "text", text


def parse_date_entry(t):
    """A date or time typed the way Calc's en-US input recognises it -> (date or None, day fraction, format code):
 3/31/2024, 3/31/24, 14:30, 14:30:15. None when it is not one."""
    import datetime
    m = _ISO_DATE_RE.match(t)
    try:
        if m:
            day = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if m.group(4) is None:
                return day, 0.0, "YYYY-MM-DD"
            h, mi, sec = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
            if h > 23 or mi > 59 or sec > 59:
                return None
            return day, (h * 3600 + mi * 60 + sec) / 86400.0, "YYYY-MM-DD HH:MM:SS"
        m = _US_DATE_RE.match(t)
        if m:
            y = int(m.group(3))
            y = y + (2000 if y < 30 else 1900) if len(m.group(3)) == 2 else y  # Calc's two-digit year window
            return datetime.date(y, int(m.group(1)), int(m.group(2))), 0.0, "MM/DD/YY"
    except ValueError:
        return None
    m = _TIME_RE.match(t)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if h > 23 or mi > 59 or sec > 59:
            return None
        return None, (h * 3600 + mi * 60 + sec) / 86400.0, "HH:MM:SS" if m.group(3) else "HH:MM"
    return None


def _has_state(st, const):
    """AccessibleStateSet: LO >= 7.6 returns an int64 bitmask; LO 7.3 (OSWorld VM) an XAccessibleStateSet."""
    if isinstance(st, int):
        return bool(st & const)
    try:
        return bool(st.contains(const))
    except Exception:
        return False


# --------------------------------------------------------------------------- the document
class CalcDoc(object):
    def __init__(self, args):
        self.o = U.office(args)
        self.doc = self.o.find(APP, args.get("document"))
        self.ctrl = self.doc.getCurrentController()
        self.title = U.doc_title(self.doc)
        self._parser = None

    def sheet_names(self):
        return list(self.doc.Sheets.getElementNames())

    def sheet(self, name):
        """Sheet by name as shown on its tab (case-insensitive, as LibreOffice's own lookup)."""
        if name is None or str(name).strip() == "":
            return self.ctrl.getActiveSheet()
        name = str(name).strip()
        if self.doc.Sheets.hasByName(name):
            return self.doc.Sheets.getByName(name)
        for n in self.sheet_names():
            if n.lower() == name.lower():
                return self.doc.Sheets.getByName(n)
        raise OpError("not_found: no sheet named %r in %s" % (name, self.title))

    def active_sheet_name(self):
        return self.ctrl.getActiveSheet().getName()

    def resolve(self, sheet_arg, ref):
        """Sheet argument plus an optional Sheet! prefix in ref -> (canonical name, sheet, c0, r0, c1, r1)."""
        pre, c0, r0, c1, r1 = parse_range(ref)
        if sheet_arg and pre and pre.lower() != str(sheet_arg).strip().lower():
            raise OpError("bad_argument: sheet %r conflicts with the range's own sheet %r" % (sheet_arg, pre))
        sh = self.sheet(sheet_arg or pre)
        if r1 is None:
            r0, r1 = 0, max(0, self.used_area(sh)[3])
        return sh.getName(), sh, c0, r0, c1, r1

    @staticmethod
    def used_area(sh):
        cur = sh.createCursor()
        cur.gotoStartOfUsedArea(False)
        cur.gotoEndOfUsedArea(True)
        a = cur.getRangeAddress()
        return a.StartColumn, a.StartRow, a.EndColumn, a.EndRow

    # ---- formulas (Excel A1 syntax <-> tokens)
    @property
    def parser(self):
        if self._parser is None:
            FL = uno.getConstantByName("com.sun.star.sheet.FormulaLanguage.XL_ENGLISH")
            G = "com.sun.star.sheet.FormulaMapGroup."
            mapper = self.doc.createInstance("com.sun.star.sheet.FormulaOpCodeMapper")
            m = list(mapper.getAvailableMappings(FL, uno.getConstantByName(G + "SPECIAL"))) + \
                list(mapper.getAvailableMappings(FL, uno.getConstantByName(G + "ALL_EXCEPT_SPECIAL")))
            p = self.doc.createInstance("com.sun.star.sheet.FormulaParser")
            uno.invoke(p, "setPropertyValue", ("OpCodeMap", uno.Any("[]com.sun.star.sheet.FormulaOpCodeMapEntry",
                                                                    tuple(m))))
            p.setPropertyValue("CompileEnglish", True)
            p.setPropertyValue("FormulaConvention",
                               uno.getConstantByName("com.sun.star.sheet.AddressConvention.XL_A1"))
            self._parser = p
        return self._parser

    def set_formula(self, cell, f):
        toks = self.parser.parseFormula(f, cell.getCellAddress())
        uno.invoke(cell, "setTokens", (uno.Any("[]com.sun.star.sheet.FormulaToken", toks),))

    def excel_formula(self, cell):
        try:
            s = self.parser.printFormula(cell.getTokens(), cell.getCellAddress())
            return s if s.startswith("=") else "=" + s
        except Exception:
            return cell.getFormula()

    def put(self, cell, text):
        """GUI-like entry. Returns the kind written."""
        kind, val = entry_kind(text)
        if kind == "empty":
            cell.clearContents(1 | 2 | 4 | 16)
        elif kind == "formula":
            self.set_formula(cell, val)
        elif kind == "text":
            cell.setString(val)
        elif kind == "number":
            cell.setValue(val)
        elif kind == "date":  # a serial number plus a date or time format, as the GUI does when a date is typed
            day, frac, code = val
            serial = frac
            if day is not None:
                import datetime
                nd = self.doc.NullDate
                serial += (day - datetime.date(nd.Year, nd.Month, nd.Day)).days
            cell.setValue(serial)
            try:
                cur = self.doc.getNumberFormats().getByKey(cell.NumberFormat).Type
                date_types = 2 | 4  # NumberFormat.DATE, NumberFormat.TIME (DATETIME is both)
                if not cur & date_types:
                    cell.NumberFormat = number_format_key(self, code)
            except Exception:
                cell.NumberFormat = number_format_key(self, code)
        else:  # percent: value plus a percent format, as the GUI does when 12% is typed
            cell.setValue(val)
            try:
                if not _is_percent_format(self, cell.NumberFormat):
                    cell.NumberFormat = number_format_key(self, "0%" if float(val * 100).is_integer() else "0.00%")
            except Exception:
                pass
        return kind

    # ---- view geometry
    def grid_geometry(self):
        va, vs = self.ctrl.VisibleArea, self.ctrl.VisibleAreaOnScreen
        if va.Width <= 0 or va.Height <= 0:
            raise OpError("not_visible: no visible grid (window minimised?)")
        return va, vs, vs.Width / float(va.Width), vs.Height / float(va.Height)

    def frozen(self):
        try:
            return bool(self.ctrl.hasFrozenPanes() or self.ctrl.getIsWindowSplit())
        except Exception:
            return False

    def visible_range(self):
        vr = self.ctrl.getVisibleRange()
        return vr.StartColumn, vr.StartRow, vr.EndColumn, vr.EndRow


def _is_percent_format(D, key):
    try:
        return "%" in D.doc.getNumberFormats().getByKey(key).FormatString
    except Exception:
        return False


LCID_LOCALES = {0x409: ("en", "US"), 0x809: ("en", "GB"), 0x407: ("de", "DE"), 0x40C: ("fr", "FR"),
                0x410: ("it", "IT"), 0x40A: ("es", "ES"), 0xC0A: ("es", "ES"), 0x413: ("nl", "NL"),
                0x416: ("pt", "BR"), 0x816: ("pt", "PT"), 0x419: ("ru", "RU"), 0x415: ("pl", "PL"),
                0x41D: ("sv", "SE"), 0x406: ("da", "DK"), 0x414: ("nb", "NO"), 0x40B: ("fi", "FI"),
                0x405: ("cs", "CZ"), 0x41F: ("tr", "TR"), 0x804: ("zh", "CN"), 0x404: ("zh", "TW"),
                0x411: ("ja", "JP"), 0x412: ("ko", "KR")}
_LCID_RE = re.compile(r"^\[\$-([0-9A-Fa-f]{3,4})\](.*)$")


def _locale(lang, country):
    loc = uno.createUnoStruct("com.sun.star.lang.Locale")
    loc.Language, loc.Country = lang, country
    return loc


def localize_format_code(code, dec, thou):
    """An en-US format code in another locale's notation: '.' becomes its decimal separator and ',' its thousands
 separator, outside quoted text, brackets and escaped characters."""
    out, i, n = [], 0, len(code)
    while i < n:
        ch = code[i]
        if ch == '"':
            j = code.find('"', i + 1)
            j = n - 1 if j < 0 else j
            out.append(code[i:j + 1])
            i = j + 1
            continue
        if ch == "[":
            j = code.find("]", i + 1)
            j = n - 1 if j < 0 else j
            out.append(code[i:j + 1])
            i = j + 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(code[i:i + 2])
            i += 2
            continue
        out.append(dec if ch == "." else thou if ch == "," else ch)
        i += 1
    return "".join(out)


def number_format_key(D, code):
    """A number format code as typed in Format Cells (en-US notation). A leading language tag such as [$-419]
 (Format Cells, Language) makes the format that language's, so 0.0 shows 0,1 in Russian, as in Excel."""
    nf = D.doc.getNumberFormats()
    loc = _locale("en", "US")
    m = _LCID_RE.match(code)
    if m and int(m.group(1), 16) in LCID_LOCALES and int(m.group(1), 16) != 0x409:
        target = _locale(*LCID_LOCALES[int(m.group(1), 16)])
        try:
            ld = D.o.create("com.sun.star.i18n.LocaleData").getLocaleItem(target)
            local_code = localize_format_code(m.group(2), ld.decimalSeparator, ld.thousandSeparator)
            k = nf.queryKey(local_code, target, False)
            return k if k != -1 else nf.addNew(local_code, target)
        except Exception as e:
            raise OpError("bad_argument: number_format %r is not a valid format code (%s)" % (code, type(e).__name__))
    k = nf.queryKey(code, loc, False)
    if k == -1:
        try:
            k = nf.addNew(code, loc)
        except Exception as e:
            raise OpError("bad_argument: number_format %r is not a valid format code (%s)" % (code, type(e).__name__))
    return k


# --------------------------------------------------------------------------- GUI cell edit in progress
def _edit_mode(D):
    """True while a cell is in edit mode (the formula bar shows Accept and Cancel). None if undeterminable."""
    try:
        showing = uno.getConstantByName("com.sun.star.accessibility.AccessibleStateType.SHOWING")
        root = D.ctrl.getFrame().getComponentWindow().getAccessibleContext()
        for i in range(root.getAccessibleChildCount()):
            c = root.getAccessibleChild(i).getAccessibleContext()
            if c.getAccessibleName() not in ("Formula Tool Bar", "Formula Bar"):
                continue
            for j in range(c.getAccessibleChildCount()):
                k = c.getAccessibleChild(j).getAccessibleContext()
                if k.getAccessibleName() == "Accept":
                    return _has_state(k.getAccessibleStateSet(), showing)
    except Exception:
        pass
    return None


def cancel_edit(D):
    """Mutating and view ops first cancel a GUI cell edit (Escape semantics), so the typed text cannot land on a row
 this op moves."""
    if not _edit_mode(D):
        return None
    disp = D.o.create("com.sun.star.frame.DispatchHelper")
    disp.executeDispatch(D.ctrl.getFrame(), ".uno:Cancel", "", 0, ())
    for _ in range(25):
        if not _edit_mode(D):
            return True
        time.sleep(0.02)
    raise OpError("busy: a cell is being edited in %s and the edit could not be cancelled" % D.title)


def open_doc(a, mutating=True):
    D = CalcDoc(a)
    if mutating:
        D.cancelled_edit = cancel_edit(D)
    return D


# --------------------------------------------------------------------------- write helpers
def _formula_grid(rng):
    return [list(r) for r in rng.getFormulaArray()]


def _diff(sheet_name, before, after, c0, r0):
    out = []
    for i, (rb, ra) in enumerate(zip(before, after)):
        for j, (b, x) in enumerate(zip(rb, ra)):
            if b != x:
                out.append("%s!%s" % (qsheet(sheet_name), a1(c0 + j, r0 + i)))
    return out


def _check_formula_errors(cells, sheet_name, texts):
    syn, warn = [], []
    for cell, txt in zip(cells, texts):
        err = cell.getError()
        if not err:
            continue
        addr = cell.getCellAddress()
        where = "%s!%s" % (qsheet(sheet_name), a1(addr.Column, addr.Row))
        if err in SYNTAX_ERRS:
            syn.append(where)
        else:
            warn.append("%s shows %s" % (where, ERR_NAMES.get(err, "Err:%d" % err)))
    return syn, warn


def _undo_or_restore(D, title, rng, before):
    um = D.doc.getUndoManager()
    try:
        if um.isUndoPossible() and um.getCurrentUndoActionTitle() == U.UNDO_PREFIX + title:
            um.undo()
            um.clearRedo()
    except Exception:
        pass
    if _formula_grid(rng) == before:
        return True
    try:
        with U.Edit(D.doc, "restore"):
            rng.setFormulaArray(tuple(tuple(r) for r in before))
    except Exception:
        return False
    return _formula_grid(rng) == before


def _activate(D, sh):
    if D.active_sheet_name() != sh.getName():
        D.ctrl.setActiveSheet(sh)
        return " The view now shows sheet %s." % sh.getName()
    return ""


def _changed(lst):
    return lst[:MAX_CHANGED_LIST]


# --------------------------------------------------------------------------- calc_write_range
def _paste_transposed(D, srng, dest_cell):
    """Copy, then Paste Special with Transpose, through LibreOffice's own commands on the document's frame (formulas,
 formats and the references inside the block transpose as the GUI's do). The selection ends on the pasted block,
 as after the GUI's paste; the clipboard holds the copied block, as after Ctrl+C."""
    from com.sun.star.beans import PropertyValue
    frame = D.ctrl.getFrame()
    disp = D.o.create("com.sun.star.frame.DispatchHelper")
    D.ctrl.select(srng)
    disp.executeDispatch(frame, ".uno:Copy", "", 0, ())
    D.ctrl.select(dest_cell)
    props = []
    for k, v in (("Flags", "A"), ("FormulaCommand", 0), ("SkipEmptyCells", False), ("Transpose", True),
                 ("AsLink", False), ("MoveMode", 4)):
        pv = PropertyValue()
        pv.Name, pv.Value = k, v
        props.append(pv)
    disp.executeDispatch(frame, ".uno:InsertContents", "", 0, tuple(props))


def _copy_range(D, a):
    """calc_write_range with copy_from: Copy and Paste (formulas adjust, formats come along) or, with values_only,
 Paste Special with values only (the values and texts the cells hold, no formulas, no formats); with transpose,
 the block's rows become columns, as Paste Special with Transpose does."""
    sheet_name, sh, c0, r0, _, _ = D.resolve(a.get("sheet"), U.str_arg(a, "top_left", required=True))
    src_ref = U.str_arg(a, "copy_from", required=True).strip()
    pre = split_sheet(src_ref)[0]
    src_name, src, s0, t0, s1, t1 = D.resolve(pre or sheet_name, src_ref)
    width, height = s1 - s0 + 1, t1 - t0 + 1
    values_only = U.bool_arg(a, "values_only", False)
    transpose = U.bool_arg(a, "transpose", False)
    cap = MAX_TRANSPOSE_CELLS if transpose and not values_only else MAX_COPY_CELLS
    if width * height > cap:
        raise OpError("too_large: %d cells (at most %d per %s)" % (width * height, cap,
                                                                   "transposed copy" if transpose else "copy"))
    dw, dh = (height, width) if transpose else (width, height)
    if transpose and src_name == sheet_name and not (
            c0 + dw - 1 < s0 or s1 < c0 or r0 + dh - 1 < t0 or t1 < r0):
        raise OpError("bad_argument: a transposed block cannot overlap the cells it is copied from")
    rng = sh.getCellRangeByPosition(c0, r0, c0 + dw - 1, r0 + dh - 1)
    before = _formula_grid(rng)
    gui = transpose and not values_only
    with U.Edit(D.doc, "write_range", batch=not gui and width * height > BATCH_REPAINT_MIN_CELLS):
        srng = src.getCellRangeByPosition(s0, t0, s1, t1)
        if values_only:
            data = srng.getDataArray()
            if transpose:
                data = tuple(zip(*data))
            rng.setDataArray(data)
        elif gui:
            _paste_transposed(D, srng, sh.getCellByPosition(c0, r0))
        else:
            dest = sh.getCellByPosition(c0, r0).getCellAddress()
            sh.copyRange(dest, srng.getRangeAddress())
    after = _formula_grid(rng)
    if gui and after == before and [list(r) for r in zip(*_formula_grid(srng))] != [list(r) for r in before]:
        raise OpError("unavailable: the transposed paste did not land; nothing was changed", effect="none")
    changed = _diff(sheet_name, before, after, c0, r0)
    note = _activate(D, sh)
    verb = "Pasted the values of" if values_only else "Copied"
    s = "%s %s!%s to %s!%s in %s%s." % (verb, qsheet(src_name), a1_range(s0, t0, s1, t1), qsheet(sheet_name),
                                        a1_range(c0, r0, c0 + dw - 1, r0 + dh - 1), D.title,
                                        ", transposed" if transpose else "")
    return {"summary": s + note, "_detail": {"changed": _changed(changed), "changed_count": len(changed)}}


def op_write_range(a):
    D = open_doc(a)
    if a.get("copy_from") not in (None, ""):
        if a.get("tsv") not in (None, "") or a.get("fill_to_row") not in (None, "", 0):
            raise OpError("bad_argument: give either tsv (with fill_to_row) or copy_from, not both")
        return _copy_range(D, a)
    for k in ("values_only", "transpose"):
        if U.bool_arg(a, k, False):
            raise OpError("bad_argument: %s goes with copy_from" % k)
    if a.get("tsv") is None:
        raise OpError("bad_argument: give tsv, the cells to write, or copy_from, the cells to copy")
    sheet_name, sh, c0, r0, _, _ = D.resolve(a.get("sheet"), U.str_arg(a, "top_left", required=True))
    rows = tsv_rows(a.get("tsv", ""))
    width = max(len(r) for r in rows)
    height = len(rows)
    if width * height > MAX_WRITE_CELLS:
        raise OpError("too_large: %d cells (at most %d per write)" % (width * height, MAX_WRITE_CELLS))
    fill_to = a.get("fill_to_row")
    fill_to = None if fill_to in (None, "", 0, "0") else U.int_arg(a, "fill_to_row", lo=1)
    last = r0 + height - 1
    if fill_to is not None:
        fill_to -= 1
        if fill_to <= last:
            raise OpError("bad_argument: fill_to_row %d must be below the block's last row %d" % (fill_to + 1,
                                                                                                    last + 1))
        last_used = D.used_area(sh)[3]
        if fill_to - last > MAX_FILL_ROWS or fill_to > max(last_used, last) + FILL_SLACK_ROWS:
            raise OpError("too_large: fill to row %d (at most %d rows, and at most %d rows past the sheet's filled "
                          "rows)" % (fill_to + 1, MAX_FILL_ROWS, FILL_SLACK_ROWS))
    end_row = fill_to if fill_to is not None else last
    rng = sh.getCellRangeByPosition(c0, r0, c0 + width - 1, end_row)
    before = _formula_grid(rng)
    kinds = {"text": 0, "number": 0, "percent": 0, "date": 0, "formula": 0, "empty": 0}
    fcells, ftexts = [], []
    n = width * (end_row - r0 + 1)
    with U.Edit(D.doc, "write_range", batch=n > BATCH_REPAINT_MIN_CELLS):
        for i, row in enumerate(rows):
            for j, txt in enumerate(row):
                cell = sh.getCellByPosition(c0 + j, r0 + i)
                k = D.put(cell, txt)
                kinds[k] += 1
                if k == "formula":
                    fcells.append(cell)
                    ftexts.append(txt)
        if fill_to is not None:  # Fill Down from the block's last row (Ctrl+D): relative references adjust
            frng = sh.getCellRangeByPosition(c0, last, c0 + width - 1, fill_to)
            frng.fillSeries(uno.Enum("com.sun.star.sheet.FillDirection", "TO_BOTTOM"),
                            uno.Enum("com.sun.star.sheet.FillMode", "SIMPLE"),
                            uno.Enum("com.sun.star.sheet.FillDateMode", "FILL_DATE_DAY"), 1.0, 1e300)
            for j, txt in enumerate(rows[-1]):
                if entry_kind(txt)[0] == "formula":
                    for r in range(last + 1, fill_to + 1):
                        fcells.append(sh.getCellByPosition(c0 + j, r))
                        ftexts.append(txt)
    syn, warn = _check_formula_errors(fcells, sheet_name, ftexts)
    if syn:
        ok = _undo_or_restore(D, "write_range", rng, before)
        raise OpError("bad_argument: the formula for %s cannot be read; %s" % (
            ", ".join(syn[:3]), "nothing was written" if ok else "RESTORE FAILED, cells may have changed"),
            effect="none" if ok else "unknown")
    changed = _diff(sheet_name, before, _formula_grid(rng), c0, r0)
    note = _activate(D, sh)
    desc = ", ".join("%d %s" % (v, k) for k, v in kinds.items() if v)
    target = "%s!%s" % (qsheet(sheet_name), a1_range(c0, r0, c0 + width - 1, last))
    s = "Wrote %d cell(s) at %s in %s (%s)." % (width * height, target, D.title, desc)
    if fill_to is not None:
        s += " Filled row %d down to row %d." % (last + 1, fill_to + 1)
    return {"summary": s + note, "_detail": {"changed": _changed(changed), "changed_count": len(changed),
                                             "warnings": warn[:10]}}


# --------------------------------------------------------------------------- calc_sort_range
_ORDER = {"ascending": True, "asc": True, "a_z": True, "a_to_z": True, "smallest_first": True,
          "descending": False, "desc": False, "z_a": False, "z_to_a": False, "largest_first": False}


def _set_update_ref_on_sort(D, value):
    try:
        cp = D.o.create("com.sun.star.configuration.ConfigurationProvider")
        ua = cp.createInstanceWithArguments("com.sun.star.configuration.ConfigurationUpdateAccess",
                                            (U.pv("nodepath", "/org.openoffice.Office.Calc/Input"),))
        prev = bool(ua.getByName("UpdateReferenceOnSort"))
        if prev != value:
            ua.replaceByName("UpdateReferenceOnSort", value)
            ua.commitChanges()
        return prev
    except Exception:
        return None


def sort_field(sh, c0, c1, r0, key, has_header):
    """key: a column letter inside the range, a 1-based position, or the header text -> 0-based field."""
    if isinstance(key, int) and not isinstance(key, bool) or (isinstance(key, str) and key.strip().isdigit()):
        k = int(key)
        return k - 1 if 1 <= k <= c1 - c0 + 1 else None
    key = str(key).strip()
    m = re.match(r"^\$?([A-Za-z]{1,3})\$?$", key)
    if m and c0 <= col2idx(m.group(1)) <= c1:
        return col2idx(m.group(1)) - c0
    if has_header and sh is not None:
        for j in range(c1 - c0 + 1):
            if sh.getCellByPosition(c0 + j, r0).getString().strip().lower() == key.lower():
                return j
    return None


def op_sort_range(a):
    D = open_doc(a)
    sheet_name, sh, c0, r0, c1, r1 = D.resolve(a.get("sheet"), U.str_arg(a, "range", required=True))
    has_header = U.bool_arg(a, "has_header", True)
    order = U.enum_arg(a, "order", list(_ORDER), "ascending")
    if r1 - r0 < (2 if has_header else 1):
        raise OpError("bad_argument: range %s has too few rows to sort" % a["range"])
    if (c1 - c0 + 1) * (r1 - r0 + 1) > MAX_SORT_CELLS:
        raise OpError("too_large: sort over %d cells (at most %d)" % ((c1 - c0 + 1) * (r1 - r0 + 1), MAX_SORT_CELLS))
    field = sort_field(sh, c0, c1, r0, a.get("key_column", ""), has_header)
    if field is None:
        raise OpError("bad_argument: key_column %r is not a column of %s" % (a.get("key_column"), a["range"]))
    rng = sh.getCellRangeByPosition(c0, r0, c1, r1)
    before = _formula_grid(rng)
    f = uno.createUnoStruct("com.sun.star.table.TableSortField")
    f.Field = field
    f.IsAscending = _ORDER[order]
    f.IsCaseSensitive = False
    desc = list(rng.createSortDescriptor())
    for d in desc:
        if d.Name == "SortFields":
            d.Value = uno.Any("[]com.sun.star.table.TableSortField", (f,))
        elif d.Name == "ContainsHeader":
            d.Value = bool(has_header)
        elif d.Name == "IsSortColumns":
            d.Value = False
        elif d.Name == "BindFormatsToContent":
            d.Value = True
    # Excel semantics: formulas move with their row and keep relative references (UpdateReferenceOnSort false,
    # set for the sort; the user's value is restored whatever fails).
    prev = None
    try:
        prev = _set_update_ref_on_sort(D, False)
        with U.Edit(D.doc, "sort_range"):
            uno.invoke(rng, "sort", (tuple(desc),))
    finally:
        if prev:
            _set_update_ref_on_sort(D, prev)
    changed = _diff(sheet_name, before, _formula_grid(rng), c0, r0)
    note = _activate(D, sh)
    s = "Sorted %s!%s of %s by column %s, %s%s." % (
        qsheet(sheet_name), a1_range(c0, r0, c1, r1), D.title, idx2col(c0 + field),
        "ascending" if _ORDER[order] else "descending", ", header row kept" if has_header else "")
    return {"summary": s + note, "_detail": {"changed": _changed(changed), "changed_count": len(changed)}}


# --------------------------------------------------------------------------- calc_format_range
ALIGN = {"left": "LEFT", "center": "CENTER", "right": "RIGHT", "justify": "BLOCK", "standard": "STANDARD"}
NUMBER_FORMATS = {  # friendly names -> en-US format codes; anything else is taken as a format code
    "general": "General", "number": "0.00", "integer": "0", "thousands": "#,##0", "thousands_2dp": "#,##0.00",
    "percent": "0%", "percent_2dp": "0.00%", "currency": "[$$-409]#,##0.00;-[$$-409]#,##0.00", "date": "YYYY-MM-DD",
    "date_us": "MM/DD/YYYY", "time": "HH:MM:SS", "datetime": "YYYY-MM-DD HH:MM:SS", "text": "@",
    "scientific": "0.00E+00",
}


def _font_props(a):
    """Character properties shared by format_range: name -> UNO property and value."""
    out = []
    b = U.bool_arg(a, "bold")
    if b is not None:
        out.append(("CharWeight", 150.0 if b else 100.0))
    i = U.bool_arg(a, "italic")
    if i is not None:
        out.append(("CharPosture", uno.Enum("com.sun.star.awt.FontSlant", "ITALIC" if i else "NONE")))
    u = U.bool_arg(a, "underline")
    if u is not None:
        out.append(("CharUnderline", 1 if u else 0))
    st = U.bool_arg(a, "strikethrough")
    if st is not None:
        out.append(("CharStrikeout", 1 if st else 0))
    fn = U.str_arg(a, "font_name")
    if fn:
        out.append(("CharFontName", fn.strip()))
    fs = U.num_arg(a, "font_size", lo=1, hi=400)
    if fs is not None:
        out.append(("CharHeight", float(fs)))
    fc = a.get("font_color")
    if fc not in (None, ""):
        out.append(("CharColor", U.color_arg(fc, "font_color")))
    return out


def _format_targets(D, a):
    """calc_format_range's range: one A1 range, or several separated by commas (a Ctrl-click selection), all on one
 sheet -> (sheet name, sheet, [(c0, r0, c1, r1)])."""
    parts = [p.strip() for p in U.str_arg(a, "range", required=True).split(",")]
    if not all(parts):
        raise OpError("bad_argument: range has an empty part; separate ranges with one comma")
    if len(parts) > MAX_FORMAT_RANGES:
        raise OpError("too_large: %d ranges (at most %d per call)" % (len(parts), MAX_FORMAT_RANGES))
    name, sh, boxes, cells = None, None, [], 0
    for p in parts:
        n, s_, c0, r0, c1, r1 = D.resolve(a.get("sheet"), p)
        if name is not None and n != name:
            raise OpError("bad_argument: every range must be on one sheet")
        name, sh = n, s_
        boxes.append((c0, r0, c1, r1))
        cells += (c1 - c0 + 1) * (r1 - r0 + 1)
    if cells > MAX_FORMAT_CELLS:
        raise OpError("too_large: %d cells (at most %d)" % (cells, MAX_FORMAT_CELLS))
    return name, sh, boxes


def op_format_range(a):
    D = open_doc(a)
    sheet_name, sh, boxes = _format_targets(D, a)
    rngs = [sh.getCellRangeByPosition(c0, r0, c1, r1) for c0, r0, c1, r1 in boxes]
    sets = _font_props(a)
    did = [k for k in ("bold", "italic", "underline", "strikethrough", "font_name", "font_size", "font_color")
           if a.get(k) not in (None, "")]
    bg = a.get("background_color")
    if bg not in (None, ""):
        if str(bg).strip().lower() in ("none", "no fill", "transparent"):
            sets += [("IsCellBackgroundTransparent", True), ("CellBackColor", -1)]
        else:
            sets += [("IsCellBackgroundTransparent", False), ("CellBackColor", U.color_arg(bg, "background_color"))]
        did.append("background_color")
    al = U.enum_arg(a, "align", list(ALIGN))
    if al:
        sets.append(("HoriJustify", uno.Enum("com.sun.star.table.CellHoriJustify", ALIGN[al])))
        did.append("align")
    wr = U.bool_arg(a, "wrap")
    if wr is not None:
        sets.append(("IsTextWrapped", wr))
        did.append("wrap")
    nf = U.str_arg(a, "number_format")
    merge = U.bool_arg(a, "merge")
    dd = a.get("dropdown")
    if not did and nf in (None, "") and merge is None and dd is None:
        raise OpError("bad_argument: nothing to change; give at least one format")
    with U.Edit(D.doc, "format_range"):
        for rng in rngs:
            for k, v in sets:
                rng.setPropertyValue(k, v)
        if nf not in (None, ""):
            code = NUMBER_FORMATS.get(nf.strip().lower().replace(" ", "_"), nf.strip())
            key = number_format_key(D, code)
            for rng in rngs:
                rng.NumberFormat = key
            did.append("number_format")
        if merge is not None:
            if merge and len(boxes) > 1:
                raise OpError("bad_argument: merge takes one range")
            if merge and boxes[0][:2] == boxes[0][2:]:
                raise OpError("bad_argument: merge needs a range of more than one cell")
            for rng in rngs:
                rng.merge(bool(merge))
            did.append("merged" if merge else "unmerged")
        if dd is not None:
            vals = U.list_arg(a, "dropdown")
            for rng in rngs:
                v = rng.getPropertyValue("Validation")
                if vals:
                    v.Type = uno.Enum("com.sun.star.sheet.ValidationType", "LIST")
                    v.setPropertyValue("ShowList", 1)  # TableValidationVisibility.UNSORTED
                    v.setFormula1(";".join('"%s"' % x.replace('"', '""') for x in vals))
                    v.IgnoreBlankCells = True
                else:
                    v.Type = uno.Enum("com.sun.star.sheet.ValidationType", "ANY")
                rng.setPropertyValue("Validation", v)
            did.append("dropdown of %d choices" % len(vals) if vals else "dropdown removed")
    note = _activate(D, sh)
    where = ",".join(a1_range(*b) for b in boxes)
    if len(boxes) == 1:
        s = "Formatted %s!%s of %s: %s." % (qsheet(sheet_name), where, D.title, ", ".join(did))
    else:
        s = "Formatted %d ranges of sheet %s in %s: %s." % (len(boxes), sheet_name, D.title, ", ".join(did))
    return {"summary": s + note, "_detail": {"range": "%s!%s" % (qsheet(sheet_name), where),
                                             "ranges": len(boxes)}}


# --------------------------------------------------------------------------- calc_edit_rows_columns
ROWCOL_ACTIONS = ["insert", "delete", "hide", "show", "resize", "autofit", "move"]


def _move_lines(D, sh, a, what, first, last, coll, label, span):
    """Cut whole columns (rows) and insert them before another one, like Cut then Insert Cut Cells: the cells move
 with their formats, column widths (row heights) and hidden state, and references to them follow."""
    to = U.str_arg(a, "before")
    if to in (None, "") or not to.strip():
        raise OpError("bad_argument: move needs before, the column (row) the moved ones go in front of")
    kind, dest, dest_last = parse_lines(to)
    if kind != what or dest != dest_last:
        raise OpError("bad_argument: before must be one %s, such as %s" % (what[:-1], "B" if what == "columns"
                                                                               else "2"))
    n = last - first + 1
    if first <= dest <= last + 1:
        raise OpError("bad_argument: %s %s are already in front of %s %s" % (what, span, what[:-1], to.strip()))
    prop = "Width" if what == "columns" else "Height"
    keep = []
    for i in range(first, last + 1):
        ln = coll.getByIndex(i)
        keep.append((ln.getPropertyValue(prop), ln.getPropertyValue("IsVisible")))
    coll.insertByIndex(dest, n)
    if dest < first:
        first, last = first + n, last + n
    if what == "columns":
        src = sh.getCellRangeByPosition(first, 0, last, sh.getRows().getCount() - 1)
        target = sh.getCellByPosition(dest, 0).getCellAddress()
    else:
        src = sh.getCellRangeByPosition(0, first, sh.getColumns().getCount() - 1, last)
        target = sh.getCellByPosition(0, dest).getCellAddress()
    sh.moveRange(target, src.getRangeAddress())
    for k, (size, vis) in enumerate(keep):
        ln = coll.getByIndex(dest + k)
        ln.setPropertyValue(prop, size)
        ln.setPropertyValue("IsVisible", vis)
    coll.removeByIndex(first, n)
    return "Moved %s %s in front of %s %s" % (what if n > 1 else what[:-1], span, what[:-1], to.strip().upper())


def op_edit_rows_columns(a):
    D = open_doc(a)
    sh = D.sheet(a.get("sheet"))
    action = U.enum_arg(a, "action", ROWCOL_ACTIONS)
    if action is None:
        raise OpError("bad_argument: action is required (%s)" % ", ".join(ROWCOL_ACTIONS))
    what, first, last = parse_lines(a.get("target"))
    coll = sh.getColumns() if what == "columns" else sh.getRows()
    label = (lambda i: idx2col(i)) if what == "columns" else (lambda i: str(i + 1))
    span = label(first) if first == last else "%s:%s" % (label(first), label(last))
    n = last - first + 1
    with U.Edit(D.doc, "edit_rows_columns"):
        if action == "insert":
            count = U.int_arg(a, "count", n, lo=1, hi=1000)
            coll.insertByIndex(first, count)
            s = "Inserted %d %s before %s %s" % (count, what if count > 1 else what[:-1],
                                                what[:-1], label(first))
        elif action == "delete":
            coll.removeByIndex(first, n)
            s = "Deleted %s %s" % (what if n > 1 else what[:-1], span)
        elif action in ("hide", "show"):
            for i in range(first, last + 1):
                coll.getByIndex(i).IsVisible = action == "show"
            s = "%s %s %s" % ("Showed" if action == "show" else "Hid", what if n > 1 else what[:-1], span)
        elif action == "resize":
            size = U.num_arg(a, "size_cm", lo=0.05, hi=100)
            if size is None:
                raise OpError("bad_argument: resize needs size_cm")
            prop = "Width" if what == "columns" else "Height"
            for i in range(first, last + 1):
                coll.getByIndex(i).setPropertyValue(prop, int(round(size * 1000)))
            s = "Set the %s of %s %s to %.2f cm" % (prop.lower(), what if n > 1 else what[:-1], span, size)
        elif action == "move":
            s = _move_lines(D, sh, a, what, first, last, coll, label, span)
        else:
            prop = "OptimalWidth" if what == "columns" else "OptimalHeight"
            for i in range(first, last + 1):
                coll.getByIndex(i).setPropertyValue(prop, True)
            s = "Fitted %s %s to %s contents" % (what if n > 1 else what[:-1], span, "their" if n > 1 else "its")
    note = _activate(D, sh)
    return {"summary": "%s on sheet %s of %s.%s" % (s, sh.getName(), D.title, note)}


# --------------------------------------------------------------------------- calc_manage_sheet
_BAD_SHEET_CHARS = set("[]*?:/\\")
SHEET_ACTIONS = ["add", "rename", "copy", "delete", "move"]


def check_sheet_name(names, name, ignore=None):
    if not name.strip() or len(name) > 31 or any(ch in _BAD_SHEET_CHARS for ch in name) \
            or name.startswith("'") or name.endswith("'"):
        raise OpError("bad_argument: invalid sheet name %r (1 to 31 characters, none of []*?:/\\, no leading or "
                      "trailing ')" % name)
    clash = [s for s in names if s.lower() == name.lower() and s != ignore]
    if clash:
        raise OpError("bad_argument: a sheet named %r already exists" % clash[0])


def op_manage_sheet(a):
    D = open_doc(a)
    action = U.enum_arg(a, "action", SHEET_ACTIONS)
    if action is None:
        raise OpError("bad_argument: action is required (%s)" % ", ".join(SHEET_ACTIONS))
    names = D.sheet_names()
    n = len(names)
    pos = a.get("position")
    pos = None if pos in (None, "") else U.int_arg(a, "position", lo=1, hi=n + 1)
    new = U.str_arg(a, "new_name")
    new = new.strip() if new else new
    sheets = D.doc.Sheets
    if action == "add":
        if not new:
            raise OpError("bad_argument: add needs new_name")
        check_sheet_name(names, new)
        idx = n if pos is None else pos - 1
        with U.Edit(D.doc, "add_sheet"):
            sheets.insertNewByName(new, idx)
        D.ctrl.setActiveSheet(sheets.getByName(new))
        s = "Added sheet %s at position %d in %s; it is now the sheet shown." % (new, idx + 1, D.title)
        return {"summary": s}
    sh = D.sheet(U.str_arg(a, "sheet", required=True))
    old = sh.getName()
    if action == "rename":
        if not new:
            raise OpError("bad_argument: rename needs new_name")
        if new == old:
            return {"summary": "Sheet %s already has that name." % old}
        check_sheet_name(names, new, ignore=old)
        with U.Edit(D.doc, "rename_sheet"):
            sh.setName(new)
        return {"summary": "Renamed sheet %s to %s in %s." % (old, new, D.title)}
    if action == "copy":
        new = new or "%s_2" % old
        check_sheet_name(names, new)
        idx = names.index(old) + 1 if pos is None else pos - 1
        with U.Edit(D.doc, "copy_sheet"):
            sheets.copyByName(old, new, idx)
        D.ctrl.setActiveSheet(sheets.getByName(new))
        return {"summary": "Copied sheet %s as %s at position %d in %s; the copy is now the sheet shown." % (
            old, new, idx + 1, D.title)}
    if action == "delete":
        if n == 1:
            raise OpError("bad_argument: %s has only one sheet; it cannot be deleted" % D.title)
        with U.Edit(D.doc, "delete_sheet"):
            sheets.removeByName(old)
        return {"summary": "Deleted sheet %s from %s." % (old, D.title)}
    # move
    if pos is None:
        raise OpError("bad_argument: move needs position (1 is the first tab)")
    # moveByName's index counts positions before the move: moving right needs one more
    cur = names.index(old)
    idx = pos - 1 if pos - 1 <= cur else pos
    with U.Edit(D.doc, "move_sheet"):
        sheets.moveByName(old, min(idx, n))
    return {"summary": "Moved sheet %s to position %d in %s." % (old, D.sheet_names().index(old) + 1, D.title)}


# --------------------------------------------------------------------------- calc_set_view
def op_set_view(a):
    D = open_doc(a)
    sh = D.sheet(a.get("sheet"))
    done = []
    if D.active_sheet_name() != sh.getName():
        D.ctrl.setActiveSheet(sh)
    done.append("showing sheet %s" % sh.getName())
    fr = U.str_arg(a, "freeze_at")
    if fr not in (None, ""):
        if fr.strip().lower() in ("none", "off", "unfreeze", "a1"):
            D.ctrl.freezeAtPosition(0, 0)
            done.append("panes unfrozen")
        else:
            _, c, r, c1, r1 = parse_range(fr.strip())
            if (c, r) != (c1, r1):
                raise OpError("bad_argument: freeze_at is one cell, such as B2 (rows above it and columns left of "
                              "it stay in view)")
            D.ctrl.freezeAtPosition(c, r)
            done.append("frozen above row %d and left of column %s" % (r + 1, idx2col(c)) if c and r else
                        ("frozen above row %d" % (r + 1) if r else "frozen left of column %s" % idx2col(c)))
    z = a.get("zoom")
    if z not in (None, ""):
        zv = U.int_arg(a, "zoom", lo=20, hi=600)
        D.ctrl.ZoomType = 3  # SvxZoomType.PERCENT (com.sun.star.view.DocumentZoomType.BY_VALUE)
        D.ctrl.ZoomValue = zv
        done.append("zoom %d%%" % zv)
    go = U.str_arg(a, "go_to")
    if go not in (None, ""):
        _, c, r, c1, r1 = parse_range(go.strip())
        D.ctrl.select(sh.getCellRangeByPosition(c, r, c1, r1 if r1 is not None else r))
        done.append("cursor at %s" % go.strip().upper())
    U.mark_modified(D.doc) if (fr or z) else None
    return {"summary": "View of %s: %s." % (D.title, ", ".join(done))}


# --------------------------------------------------------------------------- charts (from SheetsWorld)
CHART_TYPES = {"bar": "com.sun.star.chart2.template.Bar", "column": "com.sun.star.chart2.template.Column",
               "line": "com.sun.star.chart2.template.LineSymbol", "pie": "com.sun.star.chart2.template.Pie",
               "scatter": "com.sun.star.chart2.template.ScatterLineSymbol",
               "area": "com.sun.star.chart2.template.Area"}
CHART_W, CHART_H = 16000, 9000  # 16 cm x 9 cm, in 1/100 mm
SERIES_IN = ("columns", "rows")


def chart_type_arg(v, name="chart_type"):
    t = str(v or "").strip().lower()
    if t not in CHART_TYPES:
        raise OpError("bad_argument: %s must be one of %s; got %r" % (name, ", ".join(CHART_TYPES), v))
    return t


def _flip(b):
    return (b[1], b[0], b[3], b[2])


def chart_blocks(series_in, has_header, data, cats=None, data_ref=None, cats_ref=None):
    """SheetsWorld calc_ops chart_blocks, unchanged: the cell blocks for addNewByName from the data block and the
 optional category block (both (c0, r0, c1, r1)); the category line must come before the data and line up."""
    rows = series_in == "rows"
    line, pos = ("row", "column") if rows else ("column", "row")
    n = (lambda b: tuple(b)) if rows else _flip
    x0, y0, x1, y1 = n(data)
    h = 1 if has_header else 0
    if cats is None:
        if y1 <= y0:
            raise OpError("bad_argument: data_range %s needs a label %s and at least one value %s"
                          % (data_ref, line, line))
        if x1 - x0 < h:
            raise OpError("bad_argument: data_range %s has no data %ss" % (data_ref, pos))
        return [tuple(data)]
    kx0, ky0, kx1, ky1 = n(cats)
    if ky0 != ky1:
        raise OpError("bad_argument: categories_range %s must be a single %s when series_in is %s"
                      % (cats_ref, line, series_in))
    if ky0 >= y0:
        raise OpError("bad_argument: categories_range %s must be %s data_range %s"
                      % (cats_ref, "above" if rows else "left of", data_ref))
    v0 = x0 + h
    if v0 > x1:
        raise OpError("bad_argument: data_range %s has no value %ss" % (data_ref, pos))
    if kx0 < v0 or kx1 > x1:
        lab = idx2col if rows else (lambda i: str(i + 1))
        raise OpError("bad_argument: categories_range %s must line up with the value cells of data_range %s "
                      "(%ss %s to %s)" % (cats_ref, data_ref, pos, lab(v0), lab(x1)))
    if h and kx0 == x0 + 1:
        out = [(x0, ky0, kx1, ky0), (x0, y0, kx1, y1)]
    elif h:
        out = [(x0, ky0, x0, ky0), (kx0, ky0, kx1, ky0), (x0, y0, x0, y1), (kx0, y0, kx1, y1)]
    else:
        out = [(kx0, ky0, kx1, ky0), (kx0, y0, kx1, y1)]
    return [n(b) for b in out]


def chart_header_flags(series_in, has_header):
    return (bool(has_header), True) if series_in == "columns" else (True, bool(has_header))


def index_arg(v, name):
    """An int or a digit string (counted from 1, as people count bars and series) -> 0-based int; a name -> None."""
    if isinstance(v, bool):
        raise OpError("bad_argument: %s must be a position or a name, got %r" % (name, v))
    if isinstance(v, (int, float)) and float(v).is_integer():
        if int(v) < 1:
            raise OpError("bad_argument: %s positions count from 1, got %r" % (name, v))
        return int(v) - 1
    if isinstance(v, str) and v.strip().isdigit():
        return index_arg(int(v.strip()), name)
    if isinstance(v, str) and v.strip():
        return None
    raise OpError("bad_argument: %s must be a position or a name, got %r" % (name, v))


def lo_range_to_a1(rep):
    if not rep:
        return None
    parts, sheet = [], None
    for p in rep.replace("$", "").split(":"):
        if "." in p:
            sh, cell = p.rsplit(".", 1)
            sheet = sheet or sh.strip("'")
            parts.append(cell)
        else:
            parts.append(p)
    rng = ":".join(parts) if len(parts) == 1 or parts[0] != parts[1] else parts[0]
    return "%s!%s" % (qsheet(sheet), rng) if sheet else rng


def _all_charts(D):
    out = []
    for sn in D.sheet_names():
        sh = D.doc.Sheets.getByName(sn)
        for n in sh.getCharts().getElementNames():
            out.append((sn, sh, n))
    return out


def _chart_shape(sh, name):
    dp = sh.getDrawPage()
    for k in range(dp.getCount()):
        shp = dp.getByIndex(k)
        try:
            if shp.getPropertyValue("PersistName") == name:
                return shp
        except Exception:
            continue
    return None


def _chart_parts(cd):
    dia = cd.getFirstDiagram()
    cs = dia.getCoordinateSystems()[0]
    ct = cs.getChartTypes()[0]
    t = ct.getChartType()
    if t.endswith("PieChartType"):
        kind = "pie"
    elif t.endswith("LineChartType"):
        kind = "line"
    elif t.endswith("ScatterChartType"):
        kind = "scatter"
    elif t.endswith("AreaChartType"):
        kind = "area"
    elif t.endswith("ColumnChartType") or t.endswith("BarChartType"):
        try:
            swap = bool(cs.getPropertyValue("SwapXAndYAxis"))
        except Exception:
            swap = False
        kind = "bar" if swap else "column"
    else:
        kind = t.rsplit(".", 1)[-1]
    return dia, cs, ct, kind


def _title_text(titled):
    try:
        t = titled.getTitleObject()
    except Exception:
        return ""
    return "".join(x.getString() for x in t.getText()) if t is not None else ""


def _set_title(D, titled, text, height=13):
    if not text:
        titled.setTitleObject(None)
        return
    t = titled.getTitleObject()
    if t is None:
        t = D.o.create("com.sun.star.chart2.Title")
    fs = D.o.create("com.sun.star.chart2.FormattedString")
    fs.setString(text)
    try:
        fs.setPropertyValue("CharHeight", float(height))
    except Exception:
        pass
    t.setText((fs,))
    titled.setTitleObject(t)


def _axis(cs, dim):
    try:
        return cs.getAxisByDimension(dim, 0)
    except Exception:
        return None


def _rows_source(cd):
    try:
        v = cd.getDiagram().getPropertyValue("DataRowSource")
    except Exception:
        return False
    return getattr(v, "value", v) == "ROWS"


def _categories(cd):
    try:
        d = cd.getData()
        return [str(x) for x in (d.getColumnDescriptions() if _rows_source(cd) else d.getRowDescriptions())]
    except Exception:
        return []


def _series_names(cd):
    try:
        d = cd.getData()
        return [str(x) for x in (d.getRowDescriptions() if _rows_source(cd) else d.getColumnDescriptions())]
    except Exception:
        return []


def _values_rep(series):
    for lsq in series.getDataSequences():
        v = lsq.getValues()
        try:
            role = v.getPropertyValue("Role")
        except Exception:
            role = ""
        if v is not None and role in ("values-y", ""):
            return v.getSourceRangeRepresentation()
    return None


def _point_props(cd, series_index, point_index):
    return cd.getDiagram().getDataPointProperties(point_index, series_index)


def _set_point_color(cd, series_index, point_index, col):
    pp = _point_props(cd, series_index, point_index)
    pp.setPropertyValue("FillColor", col)
    try:
        if _chart_parts(cd)[3] == "line":
            pp.setPropertyValue("LineColor", col)
    except Exception:
        pass


def _explicit_points(cd, series, series_index):
    try:
        idx = sorted(series.getPropertyValue("AttributedDataPoints") or ())
    except Exception:
        idx = []
    out = []
    for i in idx:
        try:
            out.append((int(i), int(_point_props(cd, series_index, i).getPropertyValue("FillColor"))))
        except Exception:
            pass
    return out


def _set_axis_title(cd, dim, text):
    """Axis titles through the old API: a chart2 Title built from scratch on an axis breaks LO 7.3's xlsx export."""
    od = cd.getDiagram()
    key = "X" if dim == 0 else "Y"
    if not text:
        od.setPropertyValue("Has%sAxisTitle" % key, False)
        return
    od.setPropertyValue("Has%sAxisTitle" % key, True)
    t = od.getXAxisTitle() if dim == 0 else od.getYAxisTitle()
    t.setPropertyValue("String", text)


def _cell_at_pos(sh, x, y):
    c = r = 0
    while c < 1000 and sh.getCellByPosition(c + 1, 0).Position.X <= x:
        c += 1
    while r < 100000 and sh.getCellByPosition(0, r + 1).Position.Y <= y:
        r += 1
    return c, r


def _anchor_cell(sh, name):
    shp = _chart_shape(sh, name)
    if shp is None:
        return None
    try:
        ca = shp.getPropertyValue("Anchor").getCellAddress()
        return a1(ca.Column, ca.Row)
    except Exception:
        p = shp.getPosition()
        return a1(*_cell_at_pos(sh, p.X, p.Y))


def _chart_cells(sh, name):
    """The block of cells a chart covers on its sheet, (c0, r0, c1, r1)."""
    shp = _chart_shape(sh, name)
    if shp is None:
        return None
    p, s = shp.getPosition(), shp.getSize()
    c0, r0 = _cell_at_pos(sh, p.X, p.Y)
    c1, r1 = _cell_at_pos(sh, p.X + s.Width - 1, p.Y + s.Height - 1)
    return c0, r0, c1, r1


def _chart_record(D, sheet_name, sh, name, tc, cd):
    dia, cs, ct, kind = _chart_parts(cd)
    rngs = []
    for ra in tc.getRanges():
        rngs.append("%s!%s" % (qsheet(D.doc.Sheets.getByIndex(ra.Sheet).getName()),
                               a1_range(ra.StartColumn, ra.StartRow, ra.EndColumn, ra.EndRow)))
    cats, names = _categories(cd), _series_names(cd)
    series, points = [], []
    for i, s in enumerate(ct.getDataSeries()):
        col = int(s.getPropertyValue("Color"))
        series.append({"index": i + 1, "name": names[i] if i < len(names) else None,
                       "values": lo_range_to_a1(_values_rep(s)), "color": U.color_hex(col)})
        for j, c in _explicit_points(cd, s, i):
            points.append({"series": i + 1, "point": j + 1, "label": cats[j] if j < len(cats) else None,
                           "color": U.color_hex(c)})
    xa, ya = (_axis(cs, 0), _axis(cs, 1)) if kind != "pie" else (None, None)
    hdr = tc.HasRowHeaders if _rows_source(cd) else tc.HasColumnHeaders
    cells = _chart_cells(sh, name)
    return {"name": name, "sheet": sheet_name, "type": kind,
            "data_range": rngs[0] if len(rngs) == 1 else rngs, "has_header": bool(hdr),
            "anchor_cell": _anchor_cell(sh, name), "covers": a1_range(*cells) if cells else None,
            "title": _title_text(cd), "x_title": _title_text(xa) if xa is not None else "",
            "y_title": _title_text(ya) if ya is not None else "", "categories": cats, "series": series,
            "points": points}


def charts_state(D, sheet=None):
    out = []
    for sn, sh, n in _all_charts(D):
        if sheet is not None and sn != sheet:
            continue
        tc = sh.getCharts().getByName(n)
        try:
            out.append(_chart_record(D, sn, sh, n, tc, tc.getEmbeddedObject()))
        except Exception as e:
            out.append({"name": n, "sheet": sn, "error": "%s: %s" % (type(e).__name__, e)})
    return out


def _apply_type(cd, kind):
    tmpl = cd.getChartTypeManager().createInstance(CHART_TYPES[kind])
    tmpl.changeDiagram(cd.getFirstDiagram())


def _chart_done(D, cd):
    try:
        cd.setModified(True)
    except Exception:
        pass
    U.mark_modified(D.doc)


def _next_chart_name(D):
    used = set(n.lower() for _, _, n in _all_charts(D))
    k = 1
    while ("chart%d" % k) in used:
        k += 1
    return "Chart%d" % k


def _series_in_rows(cd, has_header):
    rep = {p.Name: p.Value for p in cd.getDataProvider().detectArguments(cd.getUsedData())}
    cd.setArguments((U.pv("CellRangeRepresentation", rep["CellRangeRepresentation"]), U.pv("HasCategories", True),
                     U.pv("FirstCellAsLabel", bool(has_header)),
                     U.pv("DataRowSource", uno.Enum("com.sun.star.chart.ChartDataRowSource", "ROWS"))))


def _charts_shown(D, sh=None):
    """The charts a person can see, for a failed lookup: "'Revenue by month' covering H2:N16 on sheet Sales", each
 by its title (or "an untitled chart") and the cells it covers; sh limits it to one sheet."""
    out = []
    for name in ([sh.getName()] if sh is not None else D.sheet_names()):
        page = D.sheet(name)
        charts = page.getCharts()
        for n in charts.getElementNames():
            t = _title_text(charts.getByName(n).getEmbeddedObject()).strip()
            b = _chart_cells(page, n)
            out.append("%s%s%s" % ("%r" % t if t else "an untitled chart", " covering %s" % a1_range(*b) if b else "",
                                   "" if sh is not None else " on sheet %s" % name))
    return out


def find_chart(D, sheet_arg, ref):
    """A chart named the way a person can see it: its title or a cell it covers (H5). Empty ref: the only chart on
 the sheet. LibreOffice's internal object name (Chart1) is still matched for the harness's own oracles, but no
 description or receipt offers it."""
    sh = D.sheet(sheet_arg)
    charts = sh.getCharts()
    names = list(charts.getElementNames())
    if not names:
        elsewhere = _charts_shown(D)
        raise OpError("not_found: no chart on sheet %s of %s; %s" % (sh.getName(), D.title, (
            "the charts in it are " + ", ".join(elsewhere)) if elsewhere else "it has no charts"))
    want = str(ref or "").strip()

    def pick(n):
        tc = charts.getByName(n)
        return sh.getName(), sh, n, tc, tc.getEmbeddedObject()
    if not want:
        if len(names) == 1:
            return pick(names[0])
        raise OpError("ambiguous: more than one chart on sheet %s; name the chart by its title or a cell it covers"
                      % sh.getName())
    for n in names:
        if n.lower() == want.lower():
            return pick(n)
    titled = [n for n in names if _title_text(charts.getByName(n).getEmbeddedObject()).strip().lower()
              == want.lower()]
    if len(titled) == 1:
        return pick(titled[0])
    if len(titled) > 1:
        raise OpError("ambiguous: more than one chart titled %r on sheet %s; name a cell the chart covers" % (
            want, sh.getName()))
    m = _CELL_RE.match(want)
    if m:
        c, r = col2idx(m.group(1)), int(m.group(2)) - 1
        hits = [n for n in names if (lambda b: b and b[0] <= c <= b[2] and b[1] <= r <= b[3])(_chart_cells(sh, n))]
        if len(hits) == 1:
            return pick(hits[0])
        if len(hits) > 1:
            raise OpError("ambiguous: more than one chart covers %s on sheet %s" % (want.upper(), sh.getName()))
    raise OpError("not_found: no chart %r on sheet %s of %s; the charts on it are %s" % (
        want, sh.getName(), D.title, ", ".join(_charts_shown(D, sh))))


def op_insert_chart(a):
    D = open_doc(a)
    kind = chart_type_arg(a.get("chart_type"))
    title = U.str_arg(a, "title") or ""
    has_header = U.bool_arg(a, "has_header", True)
    series_in = U.enum_arg(a, "series_in", list(SERIES_IN), "columns")
    rng_arg = U.str_arg(a, "data_range", required=True)
    cats_arg = (U.str_arg(a, "categories_range") or "").strip() or None
    sheet_name, sh, c0, r0, c1, r1 = D.resolve(a.get("sheet"), rng_arg)
    cats = D.resolve(sheet_name, cats_arg)[2:] if cats_arg else None
    blocks = chart_blocks(series_in, has_header, (c0, r0, c1, r1), cats, rng_arg, cats_arg)
    if (c1 - c0 + 1) * (r1 - r0 + 1) > MAX_CHART_CELLS:
        raise OpError("too_large: chart over %d cells (at most %d)" % ((c1 - c0 + 1) * (r1 - r0 + 1), MAX_CHART_CELLS))
    place = D.sheet(a.get("chart_sheet") or sheet_name)
    anchor = U.str_arg(a, "anchor_cell") or ""
    m = _CELL_RE.match(anchor.strip())
    if not m:
        raise OpError("bad_argument: anchor_cell must be one cell such as H2, got %r" % (anchor,))
    acell = place.getCellByPosition(col2idx(m.group(1)), int(m.group(2)) - 1)
    name = _next_chart_name(D)
    rect = uno.createUnoStruct("com.sun.star.awt.Rectangle")
    rect.X, rect.Y, rect.Width, rect.Height = acell.Position.X, acell.Position.Y, CHART_W, CHART_H
    addrs = tuple(sh.getCellRangeByPosition(*b).getRangeAddress() for b in blocks)
    col_headers, row_headers = chart_header_flags(series_in, has_header)
    with U.Edit(D.doc, "insert_chart"):
        place.getCharts().addNewByName(name, rect, addrs, col_headers, row_headers)
        tc = place.getCharts().getByName(name)
        cd = tc.getEmbeddedObject()
        if series_in == "rows":
            _series_in_rows(cd, has_header)
        _apply_type(cd, kind)
        if title:
            _set_title(D, cd, title)
        if kind != "pie":
            for dim, key in ((0, "x_title"), (1, "y_title")):
                t = U.str_arg(a, key)
                if t:
                    _set_axis_title(cd, dim, t)
        shp = _chart_shape(place, name)
        if shp is not None:  # anchored "To cell", like the GUI, so it moves with its cells
            try:
                shp.setPropertyValue("Anchor", acell)
            except Exception:
                pass
        _chart_done(D, cd)
    note = _activate(D, place)
    rec = _chart_record(D, place.getName(), place, name, tc, cd)
    s = "Inserted a %s chart on sheet %s of %s at %s from %s!%s." % (
        kind, place.getName(), D.title, rec["anchor_cell"] or anchor.upper(), qsheet(sheet_name),
        a1_range(c0, r0, c1, r1))
    return {"summary": s + note, "_detail": {"chart": name, "sheet": place.getName()}}


def _pick_series(cd, ct, v):
    ser = list(ct.getDataSeries())
    i = index_arg(v, "series")
    if i is None:
        names = _series_names(cd)
        want = str(v).strip().lower()
        i = next((k for k, n in enumerate(names) if n.strip().lower() == want), None)
        if i is None:
            raise OpError("not_found: no series named %r in the chart; its series are %s" % (
                v, ", ".join("%r" % n for n in names) or "unnamed"))
    if i >= len(ser):
        raise OpError("not_found: the chart has no series %d" % (i + 1))
    return i, ser[i]


def op_edit_chart(a):
    D = open_doc(a)
    sheet_name, sh, name, tc, cd = find_chart(D, a.get("sheet"), a.get("chart"))
    if U.bool_arg(a, "delete", False):
        with U.Edit(D.doc, "delete_chart"):
            sh.getCharts().removeByName(name)
            U.mark_modified(D.doc)
        return {"summary": "Deleted the chart from sheet %s of %s." % (sheet_name, D.title),
                "_detail": {"chart": name, "sheet": sheet_name}}
    did = []
    new_type = chart_type_arg(a["chart_type"]) if a.get("chart_type") not in (None, "") else None
    with U.Edit(D.doc, "edit_chart"):
        dia, cs, ct, kind = _chart_parts(cd)
        if new_type and new_type != kind:
            keep = [(i, int(s.getPropertyValue("Color")), _explicit_points(cd, s, i))
                    for i, s in enumerate(ct.getDataSeries())]
            axes = (_title_text(_axis(cs, 0)), _title_text(_axis(cs, 1))) if kind != "pie" else ("", "")
            _apply_type(cd, new_type)
            dia, cs, ct, _ = _chart_parts(cd)
            ser = list(ct.getDataSeries())
            for i, col, pts in keep:
                if i >= len(ser):
                    continue
                if new_type != "pie" and kind != "pie":
                    ser[i].setPropertyValue("Color", col)
                for j, c in pts:
                    _set_point_color(cd, i, j, c)
            if new_type != "pie":
                for dim, txt in ((0, axes[0]), (1, axes[1])):
                    if txt:
                        _set_axis_title(cd, dim, txt)
            did.append("type set to %s" % new_type)
            kind = new_type
        if a.get("title") is not None:
            t = U.str_arg(a, "title")
            _set_title(D, cd, t)
            did.append("title set" if t else "title removed")
        for dim, key in ((0, "x_title"), (1, "y_title")):
            if a.get(key) is not None:
                if kind == "pie":
                    raise OpError("bad_argument: a pie chart has no axes")
                _set_axis_title(cd, dim, U.str_arg(a, key))
                did.append("%s set" % key.replace("_", " "))
        if a.get("series_color") not in (None, ""):
            if kind == "pie":
                raise OpError("bad_argument: a pie chart colours each slice; use point and point_color")
            col = U.color_arg(a["series_color"], "series_color")
            dia, cs, ct, _ = _chart_parts(cd)
            i, s = _pick_series(cd, ct, a.get("series", 1))
            s.setPropertyValue("Color", col)
            did.append("series %s coloured %s" % (a.get("series", 1), a["series_color"]))
        if a.get("point_color") not in (None, ""):
            col = U.color_arg(a["point_color"], "point_color")
            dia, cs, ct, _ = _chart_parts(cd)
            si, s = _pick_series(cd, ct, a.get("series", 1))
            cats = _categories(cd)
            pv_ = a.get("point")
            if pv_ in (None, ""):
                raise OpError("bad_argument: point_color needs point (its label or position)")
            j = index_arg(pv_, "point")
            if j is None:
                want = str(pv_).strip().lower()
                j = next((k for k, c in enumerate(cats) if c.strip().lower() == want), None)
                if j is None:
                    raise OpError("not_found: no bar, point or slice labelled %r in the chart; its labels are %s"
                                  % (pv_, ", ".join("%r" % c for c in cats[:20]) + (", ..." if len(cats) > 20 else "")))
            if j >= len(cats):
                raise OpError("not_found: the chart has no point %d" % (j + 1))
            _set_point_color(cd, si, j, col)
            did.append("point %s of series %s coloured %s" % (pv_, a.get("series", 1), a["point_color"]))
        if not did:
            raise OpError("bad_argument: nothing to change; give title, chart_type, axis titles, a colour or delete")
        _chart_done(D, cd)
    note = _activate(D, sh)
    return {"summary": "Changed the chart on sheet %s of %s: %s.%s" % (sheet_name, D.title, "; ".join(did), note),
            "_detail": {"chart": name, "sheet": sheet_name}}


# --------------------------------------------------------------------------- calc_insert_pivot_table
PIVOT_FUNCS = {"sum": "SUM", "count": "COUNT", "average": "AVERAGE", "max": "MAX", "min": "MIN",
               "product": "PRODUCT", "count_numbers": "COUNTNUMS"}


# Data field, Show As (com.sun.star.sheet.DataPilotFieldReferenceType): the value's share of its column, row or total
PIVOT_SHOW_AS = {"percent_of_row": 5, "percent_of_column": 6, "percent_of_total": 7}


def _duplicate_field(desc, fields, i):
    """A second field over source column i, for a column that is a row or column field and also summarised."""
    before = fields.getCount()
    f = fields.getByIndex(i)
    f.setPropertyValue("Orientation", uno.Enum("com.sun.star.sheet.DataPilotFieldOrientation", "DATA"))
    # LibreOffice keeps the row (column) use and adds the data use as a duplicate dimension; when it moved the
    # field instead, the field count is unchanged and the caller's orientation is lost
    if desc.getDataPilotFields().getCount() > before:
        return desc.getDataPilotFields().getByIndex(desc.getDataPilotFields().getCount() - 1)
    return f


def op_insert_pivot_table(a):
    D = open_doc(a)
    src_name, src, c0, r0, c1, r1 = D.resolve(a.get("source_sheet"), U.str_arg(a, "source_range", required=True))
    rows, cols, vals = U.list_arg(a, "rows"), U.list_arg(a, "columns"), U.list_arg(a, "values")
    if not vals:
        raise OpError("bad_argument: values needs at least one column heading to summarise")
    fn = U.enum_arg(a, "function", list(PIVOT_FUNCS), "sum")
    show_as = U.enum_arg(a, "show_as", list(PIVOT_SHOW_AS) + ["value"], "value")
    headers = [src.getCellByPosition(c, r0).getString().strip() for c in range(c0, c1 + 1)]
    low = [h.lower() for h in headers]

    def field_index(h):
        k = h.strip().lower()
        if k in low:
            return low.index(k)
        m = _COLONLY_RE.match(h.strip())
        if m and c0 <= col2idx(m.group(1)) <= c1:
            return col2idx(m.group(1)) - c0
        raise OpError("bad_argument: %r is not a column heading of %s!%s" % (
            h, qsheet(src_name), a1_range(c0, r0, c1, r1)))
    tname = (U.str_arg(a, "target_sheet") or "").strip()
    created = False
    names = D.sheet_names()
    if tname and not any(n.lower() == tname.lower() for n in names):
        check_sheet_name(names, tname)
        created = True
    tcell = (U.str_arg(a, "target_cell") or "A1").strip()
    m = _CELL_RE.match(tcell)
    if not m:
        raise OpError("bad_argument: target_cell must be one cell such as A1, got %r" % tcell)
    with U.Edit(D.doc, "insert_pivot_table"):
        if created:
            D.doc.Sheets.insertNewByName(tname, len(names))
        tsh = D.sheet(tname or src_name)
        tables = tsh.getDataPilotTables()
        desc = tables.createDataPilotDescriptor()
        desc.setSourceRange(src.getCellRangeByPosition(c0, r0, c1, r1).getRangeAddress())
        for k, v in (("ShowFilterButton", False), ("RowGrand", True), ("ColumnGrand", True)):  # the dialog's defaults
            try:
                desc.setPropertyValue(k, v)
            except Exception:
                pass
        fields = desc.getDataPilotFields()
        orient = lambda o: uno.Enum("com.sun.star.sheet.DataPilotFieldOrientation", o)
        for h in rows:
            fields.getByIndex(field_index(h)).setPropertyValue("Orientation", orient("ROW"))
        for h in cols:
            fields.getByIndex(field_index(h)).setPropertyValue("Orientation", orient("COLUMN"))
        for h in vals:
            f = fields.getByIndex(field_index(h))
            if f.getPropertyValue("Orientation") != orient("HIDDEN"):
                # the same column as a row (column) field and as a data field, as the GUI allows (Count of Sex by
                # Sex): setting DATA on a used field makes LibreOffice add a duplicate field for the data
                f = _duplicate_field(desc, fields, field_index(h))
            f.setPropertyValue("Orientation", orient("DATA"))
            f.setPropertyValue("Function", uno.Enum("com.sun.star.sheet.GeneralFunction", PIVOT_FUNCS[fn]))
            if show_as != "value":
                ref = uno.createUnoStruct("com.sun.star.sheet.DataPilotFieldReference")
                ref.ReferenceType = PIVOT_SHOW_AS[show_as]
                f.setPropertyValue("Reference", ref)
        k = 1
        existing = set(n.lower() for n in tables.getElementNames())
        while ("pivot table %d" % k) in existing:
            k += 1
        pname = "Pivot Table %d" % k
        addr = uno.createUnoStruct("com.sun.star.table.CellAddress")
        addr.Sheet = tsh.getRangeAddress().Sheet
        addr.Column, addr.Row = col2idx(m.group(1)), int(m.group(2)) - 1
        tables.insertNewByName(pname, addr, desc)
    note = _activate(D, tsh)
    s = "Inserted a pivot table at %s!%s of %s from %s!%s (%s of %s)%s." % (
        qsheet(tsh.getName()), tcell.upper(), D.title, qsheet(src_name), a1_range(c0, r0, c1, r1), fn,
        U.clip(", ".join(vals), 40), "; sheet %s was added" % tsh.getName() if created else "")
    return {"summary": s + note, "_detail": {"pivot_table": pname, "rows": rows, "columns": cols, "values": vals}}


# --------------------------------------------------------------------------- calc_save
def op_save(a):
    D = open_doc(a, mutating=False)
    fmt = U.str_arg(a, "format")
    fit = U.bool_arg(a, "fit_to_page", False)
    if fit:  # Format > Page Style > Sheet > Scale: fit the print range to 1 page wide and 1 page high
        with U.Edit(D.doc, "fit_to_page"):
            styles = D.doc.getStyleFamilies().getByName("PageStyles")
            for sn in D.sheet_names():
                ps = styles.getByName(D.doc.Sheets.getByName(sn).getPropertyValue("PageStyle"))
                ps.setPropertyValue("ScaleToPagesX", 1)
                ps.setPropertyValue("ScaleToPagesY", 1)
    opts = None
    if a.get("sheet") not in (None, ""):
        sh = D.sheet(a.get("sheet"))
        if fmt is None or str(fmt).strip().lower() != "csv":
            raise OpError("bad_argument: sheet is only for format csv (a CSV file holds one sheet)")
        opts = U.CSV_OPTIONS + ",%d" % (D.sheet_names().index(sh.getName()) + 1)
    rec = U.save_document(D.doc, APP, U.str_arg(a, "save_as"), fmt, filter_options=opts)
    s = rec.pop("summary").rstrip(".") + (", every sheet scaled to fit one page." if fit else ".")
    return {"summary": s, "_detail": rec}


# --------------------------------------------------------------------------- locate, snapshot, view (not agent tools)
def _visible_cols_rows(D, sh, c0, r0, c1, r1):
    if D.active_sheet_name() != sh.getName():
        return None, None, "sheet %s is not the sheet shown (shown: %s)" % (sh.getName(), D.active_sheet_name())
    vc0, vr0, vc1, vr1 = D.visible_range()
    if D.frozen():
        cs, rs = set(), set()
        for i in range(D.ctrl.getCount()):
            vr = D.ctrl.getByIndex(i).getVisibleRange()
            cs.update(range(vr.StartColumn, vr.EndColumn + 1))
            rs.update(range(vr.StartRow, vr.EndRow + 1))
        cols = sorted(c for c in cs if c0 <= c <= c1)
        rows = sorted(r for r in rs if r0 <= r <= r1)
    else:
        cols = list(range(max(c0, vc0), min(c1, vc1) + 1))
        rows = list(range(max(r0, vr0), min(r1, vr1) + 1))
    colobj, rowobj = sh.getColumns(), sh.getRows()
    cols = [c for c in cols if colobj.getByIndex(c).IsVisible]
    rows = [r for r in rows if rowobj.getByIndex(r).IsVisible]
    return cols, rows, None


def _a11y_cell_rect(D, c, r):
    """Frozen or split panes: a cell's screen rect from the accessibility tree (pane-aware)."""
    root = D.ctrl.getFrame().getComponentWindow().getAccessibleContext()
    tables = U.a11y_find(root, lambda x: x.getAccessibleRole() == 58,
                         skip=lambda x: x.getAccessibleName() == "Properties")
    for t in tables:
        tp, ts = t.getLocationOnScreen(), t.getSize()
        ac = t.getAccessibleCellAt(r, c).getAccessibleContext()
        p, s = ac.getLocationOnScreen(), ac.getSize()
        if s.Width > 0 and s.Height > 0 and tp.X <= p.X + s.Width // 2 < tp.X + ts.Width \
                and tp.Y <= p.Y + s.Height // 2 < tp.Y + ts.Height:
            return [p.X, p.Y, s.Width, s.Height]
    return None


def _grid_area(D):
    vs = D.ctrl.VisibleAreaOnScreen
    if D.frozen():
        root = D.ctrl.getFrame().getComponentWindow().getAccessibleContext()
        rects = [U.rect_of(t) for t in U.a11y_find(root, lambda x: x.getAccessibleRole() == 58)]
        if rects:
            x0 = min(r[0] for r in rects)
            y0 = min(r[1] for r in rects)
            return [x0, y0, max(r[0] + r[2] for r in rects) - x0, max(r[1] + r[3] for r in rects) - y0]
    return [vs.X, vs.Y, vs.Width, vs.Height]


def _sheet_rect_to_screen(D, x, y, w, h):
    va, vs, sx, sy = D.grid_geometry()
    return [vs.X + (x - va.X) * sx, vs.Y + (y - va.Y) * sy, w * sx, h * sy]


def op_locate(a):
    """anchor: {cell: "B3"} | {range: "A1:F13"} | {chart: "<title, covered cell or name>"}, each with an optional
 sheet. Returns the screen rectangle (see office_uno.locate_result). Never changes the view."""
    D = CalcDoc(a)
    anc = a.get("anchor") or {}
    if isinstance(anc, str):
        anc = {"range": anc}
    state = U.window_state(D.doc, APP)
    sheet_arg = anc.get("sheet") or a.get("sheet")
    if anc.get("chart") is not None:
        sheet_name, sh, name, tc, cd = find_chart(D, sheet_arg, anc.get("chart"))
        what = "chart %s on sheet %s" % (name, sheet_name)
        if D.active_sheet_name() != sheet_name:
            return dict(U.locate_result(None, None, what, state), reason="sheet_not_shown")
        shp = _chart_shape(sh, name)
        p, s = shp.getPosition(), shp.getSize()
        rect = _sheet_rect_to_screen(D, p.X, p.Y, s.Width, s.Height)
        return U.locate_result(rect, _grid_area(D), what, state, aim=(0.5, 0.5))
    ref = anc.get("cell") or anc.get("range")
    if not ref and anc.get("from") and anc.get("to"):
        ref = "%s:%s" % (anc["from"], anc["to"])
    if not ref:
        raise OpError("bad_argument: anchor needs cell, range or chart")
    sheet_name, sh, c0, r0, c1, r1 = D.resolve(sheet_arg, ref)
    what = "%s!%s" % (qsheet(sheet_name), a1_range(c0, r0, c1, r1))
    if D.active_sheet_name() != sh.getName():
        return dict(U.locate_result(None, None, what, state), reason="sheet_not_shown")
    fx, fy = float(anc.get("aim_x", 0.5)), float(anc.get("aim_y", 0.25))
    if D.frozen():
        tl, br = _a11y_cell_rect(D, c0, r0), _a11y_cell_rect(D, c1, r1)
        rect = None if not tl or not br else [tl[0], tl[1], br[0] + br[2] - tl[0], br[1] + br[3] - tl[1]]
        out = U.locate_result(rect, _grid_area(D), what, state, aim=(fx, fy))
        out["method"] = "a11y"
        return out
    tl = sh.getCellByPosition(c0, r0)
    s = sh.getCellRangeByPosition(c0, r0, c1, r1).Size
    rect = _sheet_rect_to_screen(D, tl.Position.X, tl.Position.Y, s.Width, s.Height)
    out = U.locate_result(rect, _grid_area(D), what, state, aim=(fx, fy))
    out["method"] = "geometry"
    out["zoom"] = D.ctrl.ZoomValue
    return out


def _cell_format(D, cell):
    rec = {}
    try:
        if cell.CharWeight >= 150:
            rec["bold"] = True
        if getattr(cell.CharPosture, "value", "NONE") != "NONE":
            rec["italic"] = True
        if cell.CharColor not in (-1, 0):
            rec["font_color"] = U.color_hex(cell.CharColor)
        if not cell.IsCellBackgroundTransparent and cell.CellBackColor != -1:
            rec["bg"] = U.color_hex(cell.CellBackColor)
        fmt = D.doc.getNumberFormats().getByKey(cell.NumberFormat).FormatString
        if fmt and fmt != "General":
            rec["format"] = fmt
    except Exception:
        pass
    return rec


def op_snapshot(a):
    """The checker's and the state probe's view of a spreadsheet: every sheet's used cells (value, display text,
 Excel formula, error, a few formats), merged ranges, hidden rows and columns, charts, pivot tables, view
 settings. Never sent to the agent."""
    D = CalcDoc(a)
    sheets = []
    for name in D.sheet_names():
        sh = D.doc.Sheets.getByName(name)
        c0, r0, c1, r1 = D.used_area(sh)
        truncated = (c1 - c0 + 1) * (r1 - r0 + 1) > MAX_SNAPSHOT_CELLS
        if truncated:
            r1 = r0 + max(0, MAX_SNAPSHOT_CELLS // (c1 - c0 + 1) - 1)
        rng = sh.getCellRangeByPosition(c0, r0, c1, r1)
        data, forms = rng.getDataArray(), rng.getFormulaArray()
        cells = {}
        want_formats = U.bool_arg(a, "formats", (c1 - c0 + 1) * (r1 - r0 + 1) <= MAX_DETAIL_CELLS)
        for i in range(r1 - r0 + 1):
            for j in range(c1 - c0 + 1):
                if forms[i][j] == "":  # an empty cell counts only when it is formatted (a fill, a bold font)
                    fm = _cell_format(D, sh.getCellByPosition(c0 + j, r0 + i)) if want_formats else {}
                    if fm:
                        cells[a1(c0 + j, r0 + i)] = {"t": "empty", "fmt": fm}
                    continue
                cell = sh.getCellByPosition(c0 + j, r0 + i)
                t = cell.getType().value
                rec = {"v": data[i][j], "d": cell.getString()}
                if t == "FORMULA":
                    rec["t"] = "formula"
                    rec["f"] = D.excel_formula(cell)
                    if cell.getError():
                        rec["err"] = cell.getError()
                else:
                    rec["t"] = "number" if t == "VALUE" else "text"
                fm = _cell_format(D, cell) if want_formats else {}
                if fm:
                    rec["fmt"] = fm
                cells[a1(c0 + j, r0 + i)] = rec
        small = (c1 - c0 + 1) * (r1 - r0 + 1) <= MAX_DETAIL_CELLS
        hidden_rows = [r + 1 for r in range(r0, min(r1, r0 + MAX_DETAIL_CELLS) + 1)
                       if not sh.getRows().getByIndex(r).IsVisible]
        hidden_cols = [idx2col(c) for c in range(c0, c1 + 1) if not sh.getColumns().getByIndex(c).IsVisible]
        merged = [] if small else None
        seen = set()
        for i in range(r1 - r0 + 1) if small else ():
            for j in range(c1 - c0 + 1):
                if (j, i) in seen:
                    continue
                cur = sh.createCursorByRange(sh.getCellByPosition(c0 + j, r0 + i))
                if cur.getIsMerged():
                    cur.collapseToMergedArea()
                    ra = cur.getRangeAddress()
                    merged.append(a1_range(ra.StartColumn, ra.StartRow, ra.EndColumn, ra.EndRow))
                    for y in range(ra.StartRow, ra.EndRow + 1):
                        for x in range(ra.StartColumn, ra.EndColumn + 1):
                            seen.add((x - c0, y - r0))
        pivots = []
        try:
            for pn in sh.getDataPilotTables().getElementNames():
                pt = sh.getDataPilotTables().getByName(pn)
                ra = pt.getOutputRange()
                pivots.append({"name": pn, "output": a1_range(ra.StartColumn, ra.StartRow, ra.EndColumn, ra.EndRow)})
        except Exception:
            pass
        sheets.append({"name": name, "used": a1_range(c0, r0, c1, r1) if cells else None, "cells": cells,
                       "truncated": truncated, "hidden_rows": hidden_rows, "hidden_columns": hidden_cols,
                       "merged": sorted(set(merged)) if merged is not None else None, "pivot_tables": pivots})
    n = sum(1 for s in sheets for c in s["cells"].values() if c["t"] != "empty")
    view = {}
    try:
        view = {"active_sheet": D.active_sheet_name(), "zoom": D.ctrl.ZoomValue, "frozen": D.frozen()}
    except Exception:
        pass
    return {"summary": "%s: %d sheet(s), %d non-empty cell(s)." % (D.title, len(sheets), n),
            "snapshot": {"app": APP, "document": D.title, "path": U.doc_path(D.doc), "modified": D.doc.isModified(),
                         "sheets": sheets, "charts": charts_state(D), "view": view}}


def op_get_view(a):
    D = CalcDoc(a)
    sh = D.ctrl.getActiveSheet()
    vc0, vr0, vc1, vr1 = D.visible_range()
    sel = D.ctrl.getSelection()
    try:
        selection = sel.AbsoluteName.replace("$", "")
    except Exception:
        selection = None
    view = {"document": D.title, "sheet": sh.getName(), "sheets": D.sheet_names(),
            "visible_range": a1_range(vc0, vr0, vc1, vr1), "selection": selection, "edit_mode": _edit_mode(D),
            "zoom": D.ctrl.ZoomValue, "frozen_or_split": D.frozen(), "modified": D.doc.isModified()}
    view.update(U.window_state(D.doc, APP))
    return {"summary": "%s: sheet %s, visible %s." % (D.title, view["sheet"], view["visible_range"]), "view": view}


def op_read_cells(a):
    """Voice mode only (not an audio-visual tool): the display text of the visible, not hidden part of a range."""
    D = CalcDoc(a)
    sheet_name, sh, c0, r0, c1, r1 = D.resolve(a.get("sheet"), U.str_arg(a, "range", required=True))
    cols, rows, err = _visible_cols_rows(D, sh, c0, r0, c1, r1)
    if err or not cols or not rows:
        raise OpError("not_visible: " + (err or "%s is off screen or hidden" % a["range"]))
    if len(cols) * len(rows) > MAX_READ_CELLS:
        raise OpError("too_large: %d visible cells (at most %d)" % (len(cols) * len(rows), MAX_READ_CELLS))
    lines = ["\t".join([""] + [idx2col(c) for c in cols])]
    for r in rows:
        lines.append("\t".join([str(r + 1)] + [sh.getCellByPosition(c, r).getString().replace("\t", " ")
                                               .replace("\n", " ") for c in cols]))
    return {"summary": "Read %d visible cell(s) of %s!%s." % (len(cols) * len(rows), qsheet(sheet_name),
                                                            a1_range(c0, r0, c1, r1)), "tsv": "\n".join(lines)}


def _prop_stats(doc):
    names = list(doc.Sheets.ElementNames)
    return "%d sheet%s (%s)" % (len(names), "" if len(names) == 1 else "s", ", ".join(names))

def op_properties(a):
    """File > Properties: each open document's file, folder, type, size and counts. Reads only (contract section 6)."""
    return U.properties_reply(APP, a, _prop_stats)


def op_ping(a):
    r = U.ping(APP, a)
    r["office_calc"] = VERSION
    return r


# --------------------------------------------------------------------------- registration
OPS = {"write_range": op_write_range, "sort_range": op_sort_range, "format_range": op_format_range,
       "edit_rows_columns": op_edit_rows_columns, "manage_sheet": op_manage_sheet, "set_view": op_set_view,
       "insert_chart": op_insert_chart, "edit_chart": op_edit_chart, "insert_pivot_table": op_insert_pivot_table,
       "save": op_save,
       "locate": op_locate, "snapshot": op_snapshot, "get_view": op_get_view, "read_cells": op_read_cells,
       "properties": op_properties, "ping": op_ping}
FORMAT_ARGS = ["bold", "italic", "underline", "strikethrough", "font_name", "font_size", "font_color",
               "background_color", "number_format", "align", "wrap", "merge", "dropdown"]
# verb -> (core class, required arguments, optional arguments, internal). The agent tools' parameters
# (tools/apps/calc/agent/tools.json) are exactly required + optional; tests/test_office_tools.py checks it.
SPECS = {
    "write_range": ("mutating", ["document", "sheet", "top_left"], ["tsv", "fill_to_row", "copy_from", "values_only",
                                                       "transpose"],
                    False),
    "sort_range": ("mutating", ["document", "sheet", "range", "key_column", "order", "has_header"], [], False),
    "format_range": ("mutating", ["document", "sheet", "range"], FORMAT_ARGS, False),
    "edit_rows_columns": ("mutating", ["document", "sheet", "action", "target"], ["count", "size_cm", "before"],
                          False),
    "manage_sheet": ("mutating", ["document", "action"], ["sheet", "new_name", "position"], False),
    "set_view": ("view", ["document", "sheet"], ["zoom", "freeze_at", "go_to"], False),
    "insert_chart": ("mutating", ["document", "sheet", "data_range", "chart_type", "anchor_cell"],
                     ["title", "x_title", "y_title", "has_header", "series_in", "categories_range", "chart_sheet"],
                     False),
    "edit_chart": ("mutating", ["document", "sheet", "chart"],
                   ["title", "chart_type", "x_title", "y_title", "series", "series_color", "point", "point_color",
                    "delete"], False),
    "insert_pivot_table": ("mutating", ["document", "source_sheet", "source_range", "values"],
                           ["rows", "columns", "function", "show_as", "target_sheet", "target_cell"], False),
    "save": ("mutating", ["document"], ["save_as", "format", "fit_to_page", "sheet"], False),
    "locate": ("read", ["anchor"], ["document", "sheet"], True),
    "snapshot": ("read", [], ["document", "formats"], True),
    "get_view": ("read", [], ["document"], True),
    "read_cells": ("read", ["range"], ["document", "sheet"], True),
    "properties": ("read", [], ["document"], False),
    "ping": ("read", [], [], True),
}
AGENT_TOOLS = [v for v, spec in SPECS.items() if not spec[3]]


def register(dispatcher=None):
    """Register the calc.* ops with core.py's dispatcher (the module-level one by default)."""
    return U.register_ops(dispatcher or U.core.DEFAULT, APP, OPS, SPECS)


register()
