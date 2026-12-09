# ComputerUseWorld Writer backend (UNO): the writer_* agent tools, writer.locate and writer.snapshot
"""office_writer: LibreOffice Writer ops for ComputerUseWorld.

Every op names its document (`document`, the file name in the window title) and acts on that document's model,
whether or not its window is in front. Places in the text are named the way a person sees them: a paragraph by a
piece of text it shows (`anchor`), text by the words themselves, the caret by `at_cursor`. Edits land on Writer's
undo stack as one step each ("Assistant: <op>"). Receipts say what was done, never the document's text.

Agent tools (tools/apps/writer/agent/tools.json) -> ops:
 writer_replace_text writer_write_text writer_format_text writer_format_paragraph writer_insert_table
 writer_insert_image writer_set_page writer_save
Other ops (not agent tools): writer.locate writer.snapshot writer.ping

Precedents: OSWorld-MCP's WriterTools (15 tools, UNO, act on the current component) and nelson-mcp's Writer tools
(text_replace, text_insert, text_set_style, style_set, table_create, image_insert, header_footer_set,
doc_export_pdf); see tools/apps/writer/notes.yaml.
"""
import os
import re

try:
    from . import office_uno as U
except ImportError:  # flat import (app_ops itself on sys.path)
    import office_uno as U

uno = U.uno
OpError = U.OpError
VERSION = "office_writer-1.0"
APP = "writer"

MAX_TEXT_CHARS = 20000
MAX_TABLE_CELLS = 2000
MAX_SNAPSHOT_PARAS = 400
MAX_SNAPSHOT_CHARS = 400
WHERE = ["after_paragraph", "before_paragraph", "replace_paragraphs", "end_of_paragraph", "after_text", "at_cursor",
         "start_of_document", "end_of_document"]
NEEDS_ANCHOR = {"after_paragraph", "before_paragraph", "replace_paragraphs", "end_of_paragraph", "after_text"}
ALIGN = {"left": "LEFT", "right": "RIGHT", "center": "CENTER", "justify": "BLOCK"}
LINE_SPACING = {"single": 100, "1.15": 115, "1.5": 150, "one_and_a_half": 150, "double": 200}
CASES = ["upper", "lower", "title", "sentence"]
POSITIONS = {"normal": (0, 100), "subscript": (-14000, 58), "superscript": (14000, 58)}  # LO's automatic sub/sup


# --------------------------------------------------------------------------- pure helpers
def split_lines(text):
    t = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return t.split("\n")


def line_spacing_arg(v):
    """'single', '1.5', 'double', 1.15, '150%' -> a proportional height in percent."""
    if v is None or v == "":
        return None
    k = str(v).strip().lower().replace(" ", "_")
    if k in LINE_SPACING:
        return LINE_SPACING[k]
    try:
        x = float(k.rstrip("%"))
    except ValueError:
        raise OpError("bad_argument: line_spacing must be single, 1.15, 1.5, double or a number such as 1.25, got %r"
                      % (v,))
    pct = x if k.endswith("%") or x > 5 else x * 100
    if not 50 <= pct <= 500:
        raise OpError("bad_argument: line_spacing %r is out of range (0.5 to 5)" % (v,))
    return int(round(pct))


def transform_case(s, how):
    """Format > Text > UPPERCASE / lowercase / Capitalize Every Word / Sentence case, length-preserving."""
    if how == "upper":
        out = s.upper()
    elif how == "lower":
        out = s.lower()
    elif how == "title":
        out = re.sub(r"[^\W_]+(?:['\u2019][^\W_]+)?", lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(), s)
    else:  # sentence: lower, then the first letter of each sentence up
        low = s.lower()
        chars = list(low)
        start = True
        for i, ch in enumerate(chars):
            if start and ch.isalpha():
                chars[i] = ch.upper()
                start = False
            elif ch in ".!?":
                start = True
        out = "".join(chars)
    return out if len(out) == len(s) else None


def cm(v):
    return int(round(float(v) * 1000))  # cm -> 1/100 mm


# --------------------------------------------------------------------------- the document
class WriterDoc(object):
    def __init__(self, args):
        self.o = U.office(args)
        self.doc = self.o.find(APP, args.get("document"))
        self.text = self.doc.getText()
        self.title = U.doc_title(self.doc)

    def search(self, s, match_case=False, whole_words=False, regex=False):
        if s is None or s == "":
            raise OpError("bad_argument: the text to find is empty")
        sd = self.doc.createSearchDescriptor()
        sd.SearchString = s
        sd.SearchCaseSensitive = bool(match_case)
        sd.SearchWords = bool(whole_words)
        sd.SearchRegularExpression = bool(regex)
        found = self.doc.findAll(sd)
        return [found.getByIndex(i) for i in range(found.getCount())]

    def find_text(self, s, regex=False, match_case=None, whole_words=False):
        """Hits for a phrase a person read on screen: exact case first, then any case."""
        if match_case is None:
            hits = self.search(s, True, whole_words, regex)
            return hits or self.search(s, False, whole_words, regex)
        return self.search(s, match_case, whole_words, regex)

    def paragraph_cursor(self, rng, count=1):
        """A cursor selecting the paragraph that holds rng, plus count - 1 paragraphs after it."""
        t = rng.getText()
        c = t.createTextCursorByRange(rng.getStart())
        c.gotoStartOfParagraph(False)
        for _ in range(max(0, count - 1)):
            if not c.gotoNextParagraph(True):
                break
        c.gotoEndOfParagraph(True)
        return c

    def anchor(self, a, key="anchor"):
        """The paragraph (a text range inside it) named by a piece of its text. occurrence picks among several."""
        s = U.str_arg(a, key)
        if not s or not s.strip():
            raise OpError("bad_argument: %s is required: a piece of text from the paragraph, as shown on screen"
                          % key)
        s = s.strip().strip('"').strip()
        hits = self.find_text(s)
        if not hits:
            raise OpError("not_found: no text %r in %s" % (U.clip(s, 50), self.title))
        paras = []
        for h in hits:
            c = self.paragraph_cursor(h)
            if not any(_same_range(c, p) for p, _ in paras):
                paras.append((c, h))
        occ = a.get("occurrence")
        if occ in (None, ""):
            if len(paras) > 1:
                raise OpError("ambiguous: %r appears in more than one paragraph of %s; give more of the paragraph's "
                              "text or occurrence" % (U.clip(s, 40), self.title))
            return paras[0][1]
        n = U.int_arg(a, "occurrence", lo=1)
        if n > len(paras):
            raise OpError("not_found: no occurrence %d of %r in %s" % (n, U.clip(s, 40), self.title))
        return paras[n - 1][1]

    def view_cursor(self):
        return self.doc.getCurrentController().getViewCursor()


def _same_range(c1, c2):
    try:
        if c1.getText() != c2.getText():
            return False
        t = c1.getText()
        return t.compareRegionStarts(c1, c2) == 0 and t.compareRegionEnds(c1, c2) == 0
    except Exception:
        return False


def _in_range(hit, rng):
    """Whether hit lies inside rng (same XText)."""
    try:
        t = rng.getText()
        if hit.getText() != t:
            return False
        return t.compareRegionStarts(rng, hit) >= 0 and t.compareRegionEnds(rng, hit) <= 0
    except Exception:
        return False


def _ctrl_char(name):
    return uno.getConstantByName("com.sun.star.text.ControlCharacter." + name)


def _break_type(name):
    return uno.Enum("com.sun.star.style.BreakType", name)


def _follow_style(D, para):
    try:
        st = D.doc.getStyleFamilies().getByName("ParagraphStyles").getByName(para.getPropertyValue("ParaStyleName"))
        return st.getPropertyValue("FollowStyle")
    except Exception:
        return None


def _style_name(D, name):
    """A paragraph style by its display name (as in the style box) or programmatic name, any case."""
    fam = D.doc.getStyleFamilies().getByName("ParagraphStyles")
    want = str(name).strip().lower()
    for n in fam.getElementNames():
        st = fam.getByName(n)
        disp = st.getPropertyValue("DisplayName") if st.getPropertySetInfo().hasPropertyByName("DisplayName") else n
        if want in (n.lower(), str(disp).lower()):
            return n
    raise OpError("not_found: no paragraph style %r in %s (for example Default Paragraph Style, Text Body, "
                  "Heading 1, Title)" % (name, D.title))


def _insert_at(D, cur, lines, new_para_first, style=None, page_break=False):
    """Insert lines at the collapsed cursor cur. new_para_first: start with a paragraph break (the text goes into a
 new paragraph). Returns the number of paragraphs started."""
    t = cur.getText()
    started = 0
    if new_para_first or page_break:
        t.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
        started += 1
        if page_break:
            cur.setPropertyValue("BreakType", _break_type("PAGE_BEFORE"))
        if style:
            cur.setPropertyValue("ParaStyleName", style)
    for i, line in enumerate(lines):
        if i:
            t.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
            started += 1
            if style:
                cur.setPropertyValue("ParaStyleName", style)
            if page_break:
                cur.setPropertyValue("BreakType", _break_type("NONE"))
        if line:
            t.insertString(cur, line, False)
    return started


# --------------------------------------------------------------------------- writer_replace_text
def op_replace_text(a):
    D = WriterDoc(a)
    find = U.str_arg(a, "find", required=True)
    repl = U.str_arg(a, "replace", "")
    regex = U.bool_arg(a, "regex", False)
    sd = D.doc.createReplaceDescriptor()
    sd.SearchString = find
    sd.ReplaceString = repl
    sd.SearchCaseSensitive = bool(U.bool_arg(a, "match_case", False))
    sd.SearchWords = bool(U.bool_arg(a, "whole_words", False))
    sd.SearchRegularExpression = bool(regex)
    with U.Edit(D.doc, "replace_text"):
        n = D.doc.replaceAll(sd)
    if n == 0:
        raise OpError("not_found: %r does not occur in %s; nothing was replaced" % (U.clip(find, 50), D.title))
    return {"summary": "Replaced %r in %s." % (U.clip(find, 40), D.title), "_detail": {"replaced": n}}


# --------------------------------------------------------------------------- writer_write_text
def op_write_text(a):
    D = WriterDoc(a)
    text = U.str_arg(a, "text", required=False) or ""
    if len(text) > MAX_TEXT_CHARS:
        raise OpError("too_large: %d characters (at most %d)" % (len(text), MAX_TEXT_CHARS))
    where = U.enum_arg(a, "where", WHERE)
    count = U.int_arg(a, "count", 1, lo=1, hi=500)
    pb = U.bool_arg(a, "page_break_before", False)
    style = _style_name(D, a["style"]) if a.get("style") not in (None, "") else None
    lines = split_lines(text)
    hit = D.anchor(a) if where in NEEDS_ANCHOR else None
    with U.Edit(D.doc, "write_text"):
        if where in ("after_paragraph", "before_paragraph", "end_of_paragraph"):
            pc = D.paragraph_cursor(hit, count if where != "before_paragraph" else 1)
            t = pc.getText()
            if where == "before_paragraph":
                cur = t.createTextCursorByRange(pc.getStart())
                _write_before(t, cur, lines, style, pb)
                what = "%d paragraph(s) before" % len(lines)
            elif where == "after_paragraph":
                cur = t.createTextCursorByRange(pc.getEnd())
                follow = style or _follow_style(D, cur)
                _insert_at(D, cur, lines, True, follow, pb)
                what = "%d paragraph(s) after" % len(lines)
            else:
                cur = t.createTextCursorByRange(pc.getEnd())
                _insert_at(D, cur, lines, False, style, pb)
                what = "text at the end of"
            where_s = "%s the paragraph containing %r" % (what, U.clip(a.get("anchor"), 40))
        elif where == "replace_paragraphs":
            pc = D.paragraph_cursor(hit, count)
            t = pc.getText()
            if text == "":
                _delete_paragraphs(pc)
                where_s = "deleted %d paragraph(s) from the one containing %r" % (count, U.clip(a.get("anchor"), 40))
            else:
                pc.setString("")
                cur = t.createTextCursorByRange(pc.getStart())
                if style:
                    cur.setPropertyValue("ParaStyleName", style)
                _insert_at(D, cur, lines, False, style, False)
                if pb:
                    t.createTextCursorByRange(pc.getStart()).setPropertyValue("BreakType", _break_type("PAGE_BEFORE"))
                where_s = "replaced %d paragraph(s) from the one containing %r with %d" % (
                    count, U.clip(a.get("anchor"), 40), len(lines))
        elif where == "after_text":
            t = hit.getText()
            cur = t.createTextCursorByRange(hit.getEnd())
            _insert_at(D, cur, lines, False, style, pb)
            where_s = "text right after %r" % U.clip(a.get("anchor"), 40)
        elif where == "at_cursor":
            vc = D.view_cursor()
            t = vc.getText()
            cur = t.createTextCursorByRange(vc.getEnd())
            _insert_at(D, cur, lines, False, style, pb)
            where_s = "text at the cursor"
        elif where == "start_of_document":
            cur = D.text.createTextCursor()
            cur.gotoStart(False)
            _write_before(D.text, cur, lines, style, pb)
            where_s = "%d paragraph(s) at the start" % len(lines)
        else:  # end_of_document
            cur = D.text.createTextCursor()
            cur.gotoEnd(False)
            probe = D.text.createTextCursorByRange(cur)
            probe.gotoStartOfParagraph(True)
            empty_last = probe.getString() == ""
            _insert_at(D, cur, lines, not empty_last, style, pb)
            where_s = "%d paragraph(s) at the end" % len(lines)
    return {"summary": "Wrote %s of %s%s." % (where_s, D.title, ", starting a new page" if pb else ""),
            "_detail": {"where": where, "lines": len(lines)}}


def _write_before(t, cur, lines, style, pb):
    """New paragraphs before the paragraph cur is at the start of: split there, step back into the new empty
 paragraph, write. The anchor paragraph keeps its own attributes."""
    t.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
    cur.gotoPreviousParagraph(False)
    if style:
        cur.setPropertyValue("ParaStyleName", style)
    cur.setPropertyValue("BreakType", _break_type("PAGE_BEFORE" if pb else "NONE"))
    _insert_at(None, cur, lines, False, style, False)


def _delete_paragraphs(pc):
    """Delete the selected whole paragraphs, paragraph marks included, keeping the neighbours' formatting."""
    t = pc.getText()
    c = t.createTextCursorByRange(pc.getStart())
    if c.gotoPreviousParagraph(False):  # from the end of the paragraph before: that paragraph keeps its format
        c.gotoEndOfParagraph(False)
        c.gotoRange(pc.getEnd(), True)
        c.setString("")
        return
    c = t.createTextCursorByRange(pc.getStart())
    c.gotoRange(pc.getEnd(), True)
    if c.gotoNextParagraph(True):  # first paragraph of its text: delete up to the start of the next one
        c.setString("")
    else:
        c.setString("")  # the only paragraph: empty it


# --------------------------------------------------------------------------- writer_format_text
def _char_props(a):
    out, did = [], []
    b = U.bool_arg(a, "bold")
    if b is not None:
        out.append(("CharWeight", 150.0 if b else 100.0))
        did.append("bold" if b else "not bold")
    i = U.bool_arg(a, "italic")
    if i is not None:
        out.append(("CharPosture", uno.Enum("com.sun.star.awt.FontSlant", "ITALIC" if i else "NONE")))
        did.append("italic" if i else "not italic")
    u = U.bool_arg(a, "underline")
    if u is not None:
        out.append(("CharUnderline", 1 if u else 0))
        did.append("underlined" if u else "not underlined")
    st = U.bool_arg(a, "strikethrough")
    if st is not None:
        out.append(("CharStrikeout", 1 if st else 0))
        did.append("struck through" if st else "not struck through")
    fn = U.str_arg(a, "font_name")
    if fn:
        out += [("CharFontName", fn.strip()), ("CharFontNameAsian", fn.strip()), ("CharFontNameComplex", fn.strip())]
        did.append("font %s" % fn.strip())
    fs = U.num_arg(a, "font_size", lo=1, hi=400)
    if fs is not None:
        out += [("CharHeight", float(fs)), ("CharHeightAsian", float(fs)), ("CharHeightComplex", float(fs))]
        did.append("size %g pt" % fs)
    col = a.get("color")
    if col not in (None, ""):
        if str(col).strip().lower() in ("automatic", "auto", "default"):
            out.append(("CharColor", -1))
        else:
            out.append(("CharColor", U.color_arg(col, "color")))
        did.append("colour %s" % col)
    hl = a.get("highlight")
    if hl not in (None, ""):
        if str(hl).strip().lower() in ("none", "no fill", "off", "remove"):
            out += [("CharHighlight", -1), ("CharBackColor", -1), ("CharBackTransparent", True)]
            did.append("highlight removed")
        else:
            c = U.color_arg(hl, "highlight")
            out += [("CharHighlight", c), ("CharBackColor", c), ("CharBackTransparent", False)]
            did.append("highlight %s" % hl)
    pos = U.enum_arg(a, "position", list(POSITIONS))
    if pos:
        esc, h = POSITIONS[pos]
        out += [("CharEscapement", esc), ("CharEscapementHeight", h)]
        did.append(pos)
    return out, did


def _set_props(rng, props):
    for k, v in props:
        try:
            rng.setPropertyValue(k, v)
        except Exception as e:
            if k in ("CharHighlight", "CharFontNameAsian", "CharFontNameComplex", "CharHeightAsian",
                     "CharHeightComplex", "CharBackTransparent"):
                continue
            raise OpError("app_error: could not set %s (%s)" % (k, type(e).__name__))


def _apply_case(rng, how):
    """Change the letters of whole paragraphs portion by portion, so every run keeps its formatting."""
    n = 0
    en = rng.createEnumeration()
    while en.hasMoreElements():
        p = en.nextElement()
        if not p.supportsService("com.sun.star.text.Paragraph"):
            continue
        pen = p.createEnumeration()
        while pen.hasMoreElements():
            por = pen.nextElement()
            try:
                if por.getPropertyValue("TextPortionType") != "Text":
                    continue
            except Exception:
                continue
            n += _case_simple(por, how)
    return n


FORMAT_FILTERS = ["italic", "bold", "underlined", "struck_through", "highlighted"]


def has_format(rng, what):
    """Whether a text portion (or a uniform range) carries the format: the Find and Replace Format filter."""
    try:
        if what == "italic":
            return str(getattr(rng.getPropertyValue("CharPosture"), "value", "NONE")) not in ("NONE", "DONTKNOW")
        if what == "bold":
            return float(rng.getPropertyValue("CharWeight")) >= 150
        if what == "underlined":
            return int(rng.getPropertyValue("CharUnderline")) not in (0, 18)  # NONE, DONTKNOW
        if what == "struck_through":
            return int(rng.getPropertyValue("CharStrikeout")) not in (0, 3)  # NONE, DONTKNOW
        if what == "highlighted":
            try:
                hl = rng.getPropertyValue("CharHighlight")
                if hl not in (None, -1):
                    return True
            except Exception:
                pass
            return rng.getPropertyValue("CharBackColor") not in (None, -1) and \
                not rng.getPropertyValue("CharBackTransparent")
    except Exception:
        return False
    return False


def _portions(rng):
    """The text portions of the whole paragraphs a range spans (body or cell text)."""
    out = []
    en = rng.createEnumeration()
    while en.hasMoreElements():
        p = en.nextElement()
        if not p.supportsService("com.sun.star.text.Paragraph"):
            continue
        pen = p.createEnumeration()
        while pen.hasMoreElements():
            por = pen.nextElement()
            try:
                if por.getPropertyValue("TextPortionType") == "Text" and por.getString():
                    out.append(por)
            except Exception:
                continue
    return out


def _all_body_ranges(D):
    """The body text plus every table cell's text (format scope document)."""
    out = []
    c = D.text.createTextCursor()
    c.gotoStart(False)
    c.gotoEnd(True)
    out.append(c)
    tables = D.doc.getTextTables()
    for i in range(tables.getCount()):
        tb = tables.getByIndex(i)
        for name in tb.getCellNames():
            cell = tb.getCellByName(name)
            cc = cell.createTextCursor()
            cc.gotoStart(False)
            cc.gotoEnd(True)
            out.append(cc)
    return out


def op_format_text(a):
    D = WriterDoc(a)
    scope = U.enum_arg(a, "scope", ["matches", "paragraphs", "document"], "matches")
    props, did = _char_props(a)
    case = U.enum_arg(a, "case", CASES)
    if not props and not case:
        raise OpError("bad_argument: nothing to change; give at least one format")
    only = U.enum_arg(a, "only_text_that_is", FORMAT_FILTERS)
    count = U.int_arg(a, "count", 1, lo=1, hi=500)
    if scope == "document":
        ranges = _all_body_ranges(D)
        what = "all text"
    elif scope == "paragraphs":
        hit = D.anchor(a, "paragraph")
        ranges = [D.paragraph_cursor(hit, count)]
        what = "%d paragraph(s) from the one containing %r" % (count, U.clip(a.get("paragraph"), 40))
    else:
        find = U.str_arg(a, "text", required=True)
        regex = U.bool_arg(a, "regex", False)
        mc = U.bool_arg(a, "match_case", None)
        hits = D.find_text(find, regex=regex, match_case=mc, whole_words=U.bool_arg(a, "whole_words", False))
        if a.get("paragraph") not in (None, ""):
            pc = D.paragraph_cursor(D.anchor(a, "paragraph"), count)
            hits = [h for h in hits if _in_range(h, pc)]
        if not hits:
            raise OpError("not_found: %r does not occur in %s%s" % (
                U.clip(find, 40), D.title, " in that paragraph" if a.get("paragraph") else ""))
        ranges = hits
        what = "every occurrence of %r" % U.clip(find, 40)
    if only:  # Find and Replace with a Format filter: only the runs that already carry it
        if scope == "matches":
            ranges = [r for r in ranges if has_format(r, only)]
        else:
            ranges = [por for r in ranges for por in _portions(r) if has_format(por, only)]
            scope = "matches"
        if not ranges:
            raise OpError("not_found: no %s text in %s" % (only.replace("_", " "), what))
        what = "the %s text of %s" % (only.replace("_", " "), what)
    changed = 0
    with U.Edit(D.doc, "format_text"):
        for r in ranges:
            if props:
                _set_props(r, props)
            if case:
                changed += _apply_case(r, case) if scope != "matches" else _case_simple(r, case)
    if case:
        did.append({"upper": "UPPERCASE", "lower": "lowercase", "title": "Capitalize Every Word",
                    "sentence": "Sentence case"}[case])
    return {"summary": "Formatted %s in %s: %s." % (what, D.title, ", ".join(did)),
            "_detail": {"ranges": len(ranges), "case_portions": changed}}


def _case_simple(r, how):
    s = r.getString()
    new = transform_case(s, how)
    if new is not None and new != s:
        r.setString(new)
        return 1
    return 0


# --------------------------------------------------------------------------- writer_format_paragraph
def op_format_paragraph(a):
    D = WriterDoc(a)
    scope = U.enum_arg(a, "scope", ["paragraphs", "document"], "paragraphs")
    count = U.int_arg(a, "count", 1, lo=1, hi=2000)
    props, did = [], []
    al = U.enum_arg(a, "alignment", list(ALIGN))
    if al:
        props.append(("ParaAdjust", uno.Enum("com.sun.star.style.ParagraphAdjust", ALIGN[al])))
        did.append("aligned %s" % al)
    ls = line_spacing_arg(a.get("line_spacing"))
    if ls is not None:
        sp = uno.createUnoStruct("com.sun.star.style.LineSpacing")
        sp.Mode, sp.Height = 0, ls  # LineSpacingMode.PROP
        props.append(("ParaLineSpacing", sp))
        did.append("line spacing %d%%" % ls)
    for key, prop in (("space_before_cm", "ParaTopMargin"), ("space_after_cm", "ParaBottomMargin"),
                      ("indent_left_cm", "ParaLeftMargin"), ("first_line_indent_cm", "ParaFirstLineIndent")):
        v = U.num_arg(a, key, lo=-50, hi=50)
        if v is not None:
            props.append((prop, cm(v)))
            did.append("%s %g cm" % (key[:-3].replace("_", " "), v))
    style = _style_name(D, a["style"]) if a.get("style") not in (None, "") else None
    pb = U.bool_arg(a, "page_break_before")
    if pb is not None:
        props.append(("BreakType", _break_type("PAGE_BEFORE" if pb else "NONE")))
        did.append("starts a new page" if pb else "no page break before")
    if not props and not style:
        raise OpError("bad_argument: nothing to change; give at least one paragraph format")
    if scope == "document":
        ranges = _all_body_ranges(D)
        what = "every paragraph"
    else:
        hit = D.anchor(a, "paragraph")
        ranges = [D.paragraph_cursor(hit, count)]
        what = "%d paragraph(s) from the one containing %r" % (count, U.clip(a.get("paragraph"), 40))
    with U.Edit(D.doc, "format_paragraph"):
        for r in ranges:
            if style:  # the style first, so the direct formats given with it win
                r.setPropertyValue("ParaStyleName", style)
            for k, v in props:
                r.setPropertyValue(k, v)
    if style:
        did.insert(0, "style %s" % style)
    return {"summary": "Formatted %s in %s: %s." % (what, D.title, ", ".join(did))}


# --------------------------------------------------------------------------- insertion point (tables, images)
def _insertion_cursor(D, a, where):
    """A collapsed cursor where a table or an image goes, as a person would put the caret: in a new empty
 paragraph after or before the anchored one, at the end of it, right after the anchor text, at the caret, or
 at the start or end of the document."""
    if where in ("after_paragraph", "before_paragraph", "end_of_paragraph"):
        hit = D.anchor(a)
        pc = D.paragraph_cursor(hit)
        t = pc.getText()
        if where == "end_of_paragraph":
            return t.createTextCursorByRange(pc.getEnd()), False
        if where == "after_paragraph":
            cur = t.createTextCursorByRange(pc.getEnd())
            t.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
            return cur, True
        cur = t.createTextCursorByRange(pc.getStart())
        t.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
        cur.gotoPreviousParagraph(False)
        return cur, True
    if where == "after_text":
        hit = D.anchor(a)
        return hit.getText().createTextCursorByRange(hit.getEnd()), False
    if where == "at_cursor":
        vc = D.view_cursor()
        return vc.getText().createTextCursorByRange(vc.getEnd()), False
    cur = D.text.createTextCursor()
    if where == "start_of_document":
        cur.gotoStart(False)
        D.text.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
        cur.gotoStart(False)
        return cur, True
    cur.gotoEnd(False)
    probe = D.text.createTextCursorByRange(cur)
    probe.gotoStartOfParagraph(True)
    if probe.getString() != "":
        D.text.insertControlCharacter(cur, _ctrl_char("PARAGRAPH_BREAK"), False)
    return cur, True


# --------------------------------------------------------------------------- writer_insert_table
def op_insert_table(a):
    D = WriterDoc(a)
    where = U.enum_arg(a, "where", WHERE[:1] + WHERE[1:2] + WHERE[3:])
    tsv = a.get("tsv")
    rows_data = None
    if tsv not in (None, ""):
        rows_data = [line.split("\t") for line in split_lines(U.tsv_text(str(tsv)).rstrip("\n"))]
    nr = U.int_arg(a, "rows", len(rows_data) if rows_data else None, lo=1, hi=500)
    nc = U.int_arg(a, "columns", max(len(r) for r in rows_data) if rows_data else None, lo=1, hi=60)
    if nr is None or nc is None:
        raise OpError("bad_argument: give rows and columns, or the table's content as tsv")
    if nr * nc > MAX_TABLE_CELLS:
        raise OpError("too_large: %d cells (at most %d)" % (nr * nc, MAX_TABLE_CELLS))
    if rows_data and (len(rows_data) > nr or max(len(r) for r in rows_data) > nc):
        raise OpError("bad_argument: the tsv has more rows or columns than rows x columns (%d x %d)" % (nr, nc))
    with U.Edit(D.doc, "insert_table"):
        cur, own_para = _insertion_cursor(D, a, where)
        tb = D.doc.createInstance("com.sun.star.text.TextTable")
        tb.initialize(nr, nc)
        cur.getText().insertTextContent(cur, tb, own_para)
        if rows_data:
            for i, row in enumerate(rows_data):
                for j, val in enumerate(row):
                    cell = tb.getCellByPosition(j, i)
                    v = val.strip()
                    cell.setString(val)
                    if v and re.match(r"^[+-]?\d+(\.\d+)?$", v):
                        pass  # Writer tables keep text as typed (number recognition is off by default)
    name = tb.getName()
    pos = next((i + 1 for i, t in enumerate(_tables_in_order(D)) if t.getName() == name), None)  # from the top
    return {"summary": "Inserted a %d x %d table%s in %s (%s)." % (
        nr, nc, " with its content" if rows_data else "", D.title, where.replace("_", " ")), "id": name,
        "_detail": {"table_index": pos}}


# --------------------------------------------------------------------------- writer_insert_image
def op_insert_image(a):
    D = WriterDoc(a)
    path = os.path.expanduser(U.str_arg(a, "file", required=True).strip())
    if not os.path.isabs(path):
        base = os.path.dirname(U.doc_path(D.doc)) or os.path.expanduser("~")
        path = os.path.join(base, path)
    if not os.path.isfile(path):
        raise OpError("not_found: no image file %s" % path)
    where = U.enum_arg(a, "where", WHERE[:1] + WHERE[1:2] + WHERE[3:])
    w, h = U.num_arg(a, "width_cm", lo=0.1, hi=100), U.num_arg(a, "height_cm", lo=0.1, hi=100)
    with U.Edit(D.doc, "insert_image"):
        cur, own_para = _insertion_cursor(D, a, where)
        g = D.doc.createInstance("com.sun.star.text.TextGraphicObject")
        gp = D.o.create("com.sun.star.graphic.GraphicProvider")
        graphic = gp.queryGraphic(U.props(URL=uno.systemPathToFileUrl(path)))
        if graphic is None:
            raise OpError("app_error: %s is not an image LibreOffice can read" % os.path.basename(path))
        g.setPropertyValue("Graphic", graphic)
        g.setPropertyValue("AnchorType", uno.Enum("com.sun.star.text.TextContentAnchorType", "AS_CHARACTER"))
        sz = graphic.getPropertyValue("Size100thMM")
        w0, h0 = sz.Width, sz.Height
        if w0 <= 0 or h0 <= 0:
            px = graphic.getPropertyValue("SizePixel")
            w0, h0 = int(px.Width * 2540 / 96), int(px.Height * 2540 / 96)
        ratio = h0 / float(w0) if w0 else 1.0
        if w and h:
            W, H = cm(w), cm(h)
        elif w:
            W = cm(w)
            H = int(round(W * ratio))
        elif h:
            H = cm(h)
            W = int(round(H / ratio)) if ratio else H
        else:  # the natural size, capped at the text width, as Insert > Image does
            maxw = _text_width(D)
            W = min(w0, maxw) if maxw else w0
            H = int(round(W * ratio))
        size = uno.createUnoStruct("com.sun.star.awt.Size")
        size.Width, size.Height = int(W), int(H)
        g.setSize(size)
        cur.getText().insertTextContent(cur, g, False)
    return {"summary": "Inserted image %s (%.1f x %.1f cm) in %s (%s)." % (
        os.path.basename(path), W / 1000.0, H / 1000.0, D.title, where.replace("_", " ")), "id": g.getName()}


def _text_width(D):
    try:
        ps = _page_styles(D)[0]
        return ps.Width - ps.LeftMargin - ps.RightMargin
    except Exception:
        return None


# --------------------------------------------------------------------------- writer_set_page
PAGE_NUMBERS = ["none", "header_left", "header_center", "header_right", "footer_left", "footer_center",
                "footer_right"]


def _page_styles(D):
    """The page styles the body text uses, in document order (usually one: Default Page Style)."""
    fam = D.doc.getStyleFamilies().getByName("PageStyles")
    names = []
    en = D.text.createEnumeration()
    while en.hasMoreElements():
        p = en.nextElement()
        try:
            n = p.getPropertyValue("PageDescName") or None
        except Exception:
            n = None
        if n and n not in names:
            names.append(n)
        if not names:
            try:
                names.append(p.getPropertyValue("PageStyleName"))
            except Exception:
                pass
    if not names:
        names = ["Standard"]
    return [fam.getByName(n) for n in names if fam.hasByName(n)]


def _set_hf_text(D, ps, which, text, page_numbers):
    """Header or footer: plain text, a page number field aligned left, center or right, or both."""
    ps.setPropertyValue("%sIsOn" % which, True)
    hft = ps.getPropertyValue("%sText" % which)
    hft.setString("")
    cur = hft.createTextCursor()
    if text:
        hft.insertString(cur, text, False)
    if page_numbers:
        if text:
            hft.insertString(cur, " ", False)
        fld = D.doc.createInstance("com.sun.star.text.TextField.PageNumber")
        fld.setPropertyValue("NumberingType", 4)  # ARABIC
        fld.setPropertyValue("SubType", uno.Enum("com.sun.star.text.PageNumberType", "CURRENT"))
        hft.insertTextContent(cur, fld, False)
        c2 = hft.createTextCursor()
        c2.gotoStart(False)
        c2.gotoEnd(True)
        c2.setPropertyValue("ParaAdjust", uno.Enum("com.sun.star.style.ParagraphAdjust", page_numbers.upper()))


def op_set_page(a):
    D = WriterDoc(a)
    styles = _page_styles(D)
    did = []
    pn = U.enum_arg(a, "page_numbers", PAGE_NUMBERS)
    ht, ft = a.get("header_text"), a.get("footer_text")
    orient = U.enum_arg(a, "orientation", ["portrait", "landscape"])
    margins = U.num_arg(a, "margins_cm", lo=0, hi=10)
    if not (pn or ht is not None or ft is not None or orient or margins is not None):
        raise OpError("bad_argument: nothing to change; give page_numbers, header_text, footer_text, orientation "
                      "or margins_cm")
    with U.Edit(D.doc, "set_page"):
        for ps in styles:
            if pn or ht is not None:
                where = pn.split("_")[1] if pn and pn.startswith("header") else None
                if ht is not None or where:
                    _set_hf_text(D, ps, "Header", U.str_arg(a, "header_text") or "", where)
            if pn or ft is not None:
                where = pn.split("_")[1] if pn and pn.startswith("footer") else None
                if ft is not None or where:
                    _set_hf_text(D, ps, "Footer", U.str_arg(a, "footer_text") or "", where)
            if pn == "none" and ht is None and ft is None:
                for which in ("Header", "Footer"):
                    if ps.getPropertyValue("%sIsOn" % which):
                        _strip_page_fields(ps.getPropertyValue("%sText" % which))
            if orient:
                w, h = ps.Width, ps.Height
                land = orient == "landscape"
                if (w > h) != land:
                    ps.Width, ps.Height = h, w
                ps.IsLandscape = land
            if margins is not None:
                for k in ("LeftMargin", "RightMargin", "TopMargin", "BottomMargin"):
                    ps.setPropertyValue(k, cm(margins))
    if pn:
        did.append("page numbers %s" % pn.replace("_", " ") if pn != "none" else "page numbers removed")
    if ht is not None:
        did.append("header text set" if ht else "header text cleared")
    if ft is not None:
        did.append("footer text set" if ft else "footer text cleared")
    if orient:
        did.append(orient)
    if margins is not None:
        did.append("margins %g cm" % margins)
    return {"summary": "Page setup of %s: %s." % (D.title, ", ".join(did))}


def _strip_page_fields(hft):
    en = hft.createEnumeration()
    while en.hasMoreElements():
        p = en.nextElement()
        pen = p.createEnumeration()
        while pen.hasMoreElements():
            por = pen.nextElement()
            try:
                if por.getPropertyValue("TextPortionType") == "TextField":
                    f = por.getPropertyValue("TextField")
                    if f.supportsService("com.sun.star.text.TextField.PageNumber"):
                        hft.removeTextContent(f)
            except Exception:
                pass


# --------------------------------------------------------------------------- writer_save
def op_save(a):
    D = WriterDoc(a)
    rec = U.save_document(D.doc, APP, U.str_arg(a, "save_as"), U.str_arg(a, "format"))
    s = rec.pop("summary")
    return {"summary": s, "_detail": rec}


# --------------------------------------------------------------------------- locate, snapshot (not agent tools)
def _a11y_role(name):
    return uno.getConstantByName("com.sun.star.accessibility.AccessibleRole." + name)


def _tables_in_order(D):
    """The body's tables in document order (TextTables' own order is creation order)."""
    out = []
    en = D.text.createEnumeration()
    while en.hasMoreElements():
        el = en.nextElement()
        if el.supportsService("com.sun.star.text.TextTable"):
            out.append(el)
    return out


def find_table(D, ref):
    """A table named the way a person sees it: its position from the top (1 is the first), its name as in the
 Navigator (Table1), or a piece of text shown in one of its cells. Empty: the only table."""
    tables = _tables_in_order(D)
    if not tables:
        raise OpError("not_found: %s has no table" % D.title)
    if ref in (None, ""):
        if len(tables) > 1:
            raise OpError("ambiguous: %s has more than one table; name the table" % D.title)
        return tables[0]
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        k = int(ref)
        if not 1 <= k <= len(tables):
            raise OpError("not_found: %s has no table %d" % (D.title, k))
        return tables[k - 1]
    want = str(ref).strip().lower()
    for tb in tables:
        if tb.getName().lower() == want:
            return tb
    hits = [tb for tb in tables if any(want in tb.getCellByName(n).getString().lower() for n in tb.getCellNames())]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise OpError("ambiguous: more than one table shows %r" % U.clip(ref, 40))
    raise OpError("not_found: no table %r in %s" % (U.clip(ref, 40), D.title))


def _locate_cell(D, anc, root, area, state):
    tb = find_table(D, anc.get("table"))
    cell = str(anc.get("cell")).strip().upper().replace("$", "")
    if cell not in tb.getCellNames():
        raise OpError("not_found: the table has no cell %s" % cell)
    what = "cell %s of table %s" % (cell, tb.getName())
    prefix = tb.getName() + "-"
    parts = U.a11y_find(root, lambda c: c.getAccessibleRole() == _a11y_role("TABLE")
                        and c.getAccessibleName().startswith(prefix), max_depth=14, max_children=2000)
    rects = []
    for t in parts:  # a table split over pages has one part per page: the cell is in one of them
        for c in U.a11y_find(t, lambda x: x.getAccessibleRole() == _a11y_role("TABLE_CELL")
                             and x.getAccessibleName() == cell, max_depth=2, max_children=4000):
            r = U.rect_of(c)
            if r[2] > 0 and r[3] > 0:
                rects.append(r)
    out = U.locate_result(rects[0] if rects else None, area, what, state, aim=(0.5, 0.5))
    out["method"] = "a11y"
    return out


def op_locate(a):
    """anchor: {text: "<words on screen>", occurrence: n} -> the screen rectangle of those words;
 {cell: "B2", table: <position, name or text in it>} -> a table cell's rectangle. From the accessibility tree
 of the visible page area: only what is on screen can be located."""
    D = WriterDoc(a)
    anc = a.get("anchor") or {}
    if isinstance(anc, str):
        anc = {"text": anc}
    state = U.window_state(D.doc, APP)
    frame = D.doc.getCurrentController().getFrame()
    root = frame.getComponentWindow().getAccessibleContext()
    area = None
    docs = U.a11y_find(root, lambda c: c.getAccessibleRole() == _a11y_role("DOCUMENT_TEXT"), max_depth=8)
    if docs:
        area = U.rect_of(docs[0])
    if anc.get("cell"):
        return _locate_cell(D, anc, root, area, state)
    want = str(anc.get("text") or anc.get("paragraph") or "").strip()
    if not want:
        raise OpError("bad_argument: anchor needs text, or cell with an optional table")
    para_role = _a11y_role("PARAGRAPH")
    heading_role = _a11y_role("HEADING")
    paras = U.a11y_find(root, lambda c: c.getAccessibleRole() in (para_role, heading_role), stop_at_match=True,
                        max_depth=14, max_children=2000)
    hits = []
    for p in paras:
        try:
            txt = p.getText()
        except Exception:
            continue
        i = txt.lower().find(want.lower())
        if i < 0:
            continue
        try:
            loc = p.getLocationOnScreen()
            b0 = p.getCharacterBounds(i)
            b1 = p.getCharacterBounds(i + len(want) - 1)
            if b1.Y > b0.Y + b0.Height // 2:  # wraps onto another line: the paragraph's own rect
                rect = U.rect_of(p)
            else:
                rect = [loc.X + b0.X, loc.Y + b0.Y, b1.X + b1.Width - b0.X, max(b0.Height, b1.Height)]
        except Exception:
            rect = U.rect_of(p)
        hits.append(rect)
    what = "text %r" % U.clip(want, 40)
    if not hits:
        return U.locate_result(None, area, what, state)
    n = int(anc.get("occurrence") or 1)
    if n > len(hits):
        return U.locate_result(None, area, what, state)
    out = U.locate_result(hits[n - 1], area, what, state, aim=(0.5, 0.5))
    out["matches_on_screen"] = len(hits)
    return out


def _para_record(D, p):
    rec = {"text": p.getString()[:MAX_SNAPSHOT_CHARS]}
    try:
        rec["style"] = p.getPropertyValue("ParaStyleName")
        adj = p.getPropertyValue("ParaAdjust")
        rec["align"] = str(getattr(adj, "value", adj)).lower().replace("block", "justify")
        ls = p.getPropertyValue("ParaLineSpacing")
        rec["line_spacing"] = int(ls.Height) if ls.Mode == 0 else {"mode": ls.Mode, "height": ls.Height}
        bt = p.getPropertyValue("BreakType")
        if str(getattr(bt, "value", bt)) != "NONE":
            rec["break"] = str(getattr(bt, "value", bt))
    except Exception:
        pass
    runs = []
    pen = p.createEnumeration()
    while pen.hasMoreElements() and len(runs) < 40:
        por = pen.nextElement()
        try:
            if por.getPropertyValue("TextPortionType") != "Text":
                continue
            s = por.getString()
            if not s.strip():
                continue
            r = {"t": s[:80]}
            if por.getPropertyValue("CharWeight") >= 150:
                r["b"] = True
            if str(getattr(por.getPropertyValue("CharPosture"), "value", "")) not in ("NONE", ""):
                r["i"] = True
            if por.getPropertyValue("CharUnderline"):
                r["u"] = True
            if por.getPropertyValue("CharStrikeout"):
                r["s"] = True
            c = por.getPropertyValue("CharColor")
            if c not in (-1,):
                r["color"] = U.color_hex(c)
            try:
                hl = por.getPropertyValue("CharHighlight")
                if hl not in (-1,):
                    r["hl"] = U.color_hex(hl)
            except Exception:
                pass
            if por.getPropertyValue("CharEscapement"):
                r["esc"] = por.getPropertyValue("CharEscapement")
            r["font"] = por.getPropertyValue("CharFontName")
            r["size"] = por.getPropertyValue("CharHeight")
            runs.append(r)
        except Exception:
            continue
    rec["runs"] = runs
    return rec


def op_snapshot(a):
    """The checker's view of a text document: paragraphs (text, style, alignment, spacing, runs with their
 formats), tables (cell texts), images, page setup, headers and footers. Never sent to the agent."""
    D = WriterDoc(a)
    paras, tables = [], []
    en = D.text.createEnumeration()
    while en.hasMoreElements() and len(paras) < MAX_SNAPSHOT_PARAS:
        el = en.nextElement()
        if el.supportsService("com.sun.star.text.TextTable"):
            tables.append({"name": el.getName(), "rows": el.getRows().getCount(),
                           "columns": el.getColumns().getCount(), "position": len(paras),
                           "cells": {n: el.getCellByName(n).getString()[:120] for n in el.getCellNames()[:400]}})
            continue
        paras.append(_para_record(D, el))
    imgs = D.doc.getGraphicObjects()
    images = []
    for i in range(imgs.getCount()):
        g = imgs.getByIndex(i)
        s = g.getSize()
        images.append({"name": g.getName(), "w_cm": s.Width / 1000.0, "h_cm": s.Height / 1000.0})
    pages = []
    for ps in _page_styles(D):
        rec = {"name": ps.getName(), "landscape": bool(ps.IsLandscape), "w_cm": ps.Width / 1000.0,
               "h_cm": ps.Height / 1000.0, "margins_cm": [ps.LeftMargin / 1000.0, ps.RightMargin / 1000.0,
                                                           ps.TopMargin / 1000.0, ps.BottomMargin / 1000.0]}
        for which in ("Header", "Footer"):
            if ps.getPropertyValue("%sIsOn" % which):
                hft = ps.getPropertyValue("%sText" % which)
                rec[which.lower()] = hft.getString()[:200]
                rec[which.lower() + "_page_number"] = _has_page_field(hft)
        pages.append(rec)
    try:
        page_count = D.doc.getCurrentController().getPropertyValue("PageCount")
    except Exception:
        page_count = None
    return {"summary": "%s: %d paragraph(s), %d table(s), %d image(s)." % (D.title, len(paras), len(tables),
                                                                         len(images)),
            "snapshot": {"app": APP, "document": D.title, "path": U.doc_path(D.doc), "modified": D.doc.isModified(),
                         "paragraphs": paras, "tables": tables, "images": images, "page_styles": pages,
                         "page_count": page_count}}


def _has_page_field(hft):
    en = hft.createEnumeration()
    while en.hasMoreElements():
        pen = en.nextElement().createEnumeration()
        while pen.hasMoreElements():
            por = pen.nextElement()
            try:
                if por.getPropertyValue("TextPortionType") == "TextField" and por.getPropertyValue(
                        "TextField").supportsService("com.sun.star.text.TextField.PageNumber"):
                    return True
            except Exception:
                pass
    return False


def _prop_stats(doc):
    out = []
    try:
        out.append("%d page%s" % (doc.getCurrentController().PageCount, "" if doc.getCurrentController().PageCount == 1 else "s"))
    except Exception:
        pass
    out.append("%d words; %d characters; %d paragraphs" % (doc.WordCount, doc.CharacterCount, doc.ParagraphCount))
    return "; ".join(out)

def op_properties(a):
    """File > Properties: each open document's file, folder, type, size and counts. Reads only (contract section 6)."""
    return U.properties_reply(APP, a, _prop_stats)


def op_ping(a):
    r = U.ping(APP, a)
    r["office_writer"] = VERSION
    return r


# --------------------------------------------------------------------------- registration
OPS = {"replace_text": op_replace_text, "write_text": op_write_text, "format_text": op_format_text,
       "format_paragraph": op_format_paragraph, "insert_table": op_insert_table, "insert_image": op_insert_image,
       "set_page": op_set_page, "save": op_save, "locate": op_locate, "snapshot": op_snapshot, "properties": op_properties, "ping": op_ping}
CHAR_ARGS = ["bold", "italic", "underline", "strikethrough", "font_name", "font_size", "color", "highlight",
             "position", "case"]
# verb -> (core class, required arguments, optional arguments, internal); the tools' parameters are exactly these
SPECS = {
    "replace_text": ("mutating", ["document", "find", "replace"], ["match_case", "whole_words", "regex"], False),
    "write_text": ("mutating", ["document", "text", "where"], ["anchor", "occurrence", "count", "style",
                                                               "page_break_before"], False),
    "format_text": ("mutating", ["document", "scope"], ["text", "paragraph", "occurrence", "count", "match_case",
                                                        "whole_words", "regex", "only_text_that_is"] + CHAR_ARGS,
                    False),
    "format_paragraph": ("mutating", ["document", "scope"], ["paragraph", "occurrence", "count", "alignment",
                                                             "line_spacing", "space_before_cm", "space_after_cm",
                                                             "indent_left_cm", "first_line_indent_cm", "style",
                                                             "page_break_before"], False),
    "insert_table": ("mutating", ["document", "where"], ["anchor", "occurrence", "rows", "columns", "tsv"], False),
    "insert_image": ("mutating", ["document", "file", "where"], ["anchor", "occurrence", "width_cm", "height_cm"],
                     False),
    "set_page": ("mutating", ["document"], ["page_numbers", "header_text", "footer_text", "orientation",
                                            "margins_cm"], False),
    "save": ("mutating", ["document"], ["save_as", "format"], False),
    "locate": ("read", ["anchor"], ["document"], True),
    "snapshot": ("read", [], ["document"], True),
    "properties": ("read", [], ["document"], False),
    "ping": ("read", [], [], True),
}
AGENT_TOOLS = [v for v, spec in SPECS.items() if not spec[3]]


def register(dispatcher=None):
    """Register the writer.* ops with core.py's dispatcher (the module-level one by default)."""
    return U.register_ops(dispatcher or U.core.DEFAULT, APP, OPS, SPECS)


register()
