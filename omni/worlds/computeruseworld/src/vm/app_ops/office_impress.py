# ComputerUseWorld Impress backend (UNO): the impress_* agent tools, impress.locate and impress.snapshot
"""office_impress: LibreOffice Impress ops for ComputerUseWorld.

Every op names its presentation (`document`, the file name in the window title) and acts on that document's model,
whether or not its window is in front. Slides are numbered as the slide pane shows them (1 is the first). An object
on a slide is named the way a person sees it (`object`):
 title | subtitle | body (the content box) | notes (the slide's speaker notes) | slide number
 text N | image N | table N | shape N | media N the N-th of that kind, counted top to bottom, then left to right
 (text counts every object that holds text, title and body too)
 any other words the one object whose text contains them
Edits land on Impress's undo stack ("Assistant: <op>"). Receipts say what was done, never the slides' text.

Agent tools (tools/apps/impress/agent/tools.json) -> ops:
 impress_write_text impress_format_text impress_edit_slides impress_format_slide impress_insert_object
 impress_arrange_object impress_save
Other ops (not agent tools): impress.locate impress.snapshot impress.ping

Precedents: OSWorld-MCP's ImpressTools (22 tools, UNO, act on the current component, address boxes by index) and
nelson-mcp's draw tools (draw_slide_add, draw_placeholder_set, shape_create, shape_edit, draw_transition_set,
draw_notes_set); see tools/apps/impress/notes.yaml.
"""
import os
import re

try:
    from . import office_uno as U
except ImportError:  # flat import (app_ops itself on sys.path)
    import office_uno as U

uno = U.uno
OpError = U.OpError
VERSION = "office_impress-1.0"
APP = "impress"

MAX_TEXT_CHARS = 10000
MAX_SNAPSHOT_TEXT = 300
KIND_WORDS = {"text": "text", "textbox": "text", "text_box": "text", "image": "image", "picture": "image",
              "photo": "image", "table": "table", "chart": "chart", "shape": "shape", "media": "media",
              "video": "media", "audio": "media"}
SINGLE = {"title": "title", "subtitle": "subtitle", "body": "body", "content": "body", "notes": "notes",
          "slide_number": "slide number", "slide number": "slide number"}
LAYOUTS = {"title_slide": 0, "title_content": 1, "title_two_content": 3, "title_only": 19, "blank": 20,
           "centered_text": 32}
TRANSITIONS = {  # name -> (TransitionType, TransitionSubtype) of com.sun.star.animations
    "none": (0, 0), "fade": ("FADE", "CROSSFADE"), "dissolve": ("DISSOLVE", "DEFAULT"),
    "wipe": ("BARWIPE", "LEFTTORIGHT"), "push": ("PUSHWIPE", "FROMRIGHT"), "cover": ("SLIDEWIPE", "FROMRIGHT"),
    "zoom": ("ZOOM", "ROTATEIN")}
POSITIONS = ["top", "bottom", "left", "right", "center", "top_left", "top_right", "bottom_left", "bottom_right",
             "fill_slide"]
ALIGN = {"left": "LEFT", "right": "RIGHT", "center": "CENTER", "justify": "BLOCK"}


# --------------------------------------------------------------------------- pure helpers
def parse_object_ref(ref):
    """'title' -> ('title', None); 'image 2' -> ('image', 2); 'text box 1' -> ('text', 1); anything else ->
 ('phrase', the words). 'all' -> ('all', None)."""
    s = re.sub(r"\s+", " ", str(ref or "").strip().strip('"').strip())
    k = s.lower()
    if not k:
        raise OpError("bad_argument: object is required (for example title, body, text 2, image 1)")
    if k in ("all", "every object", "everything", "all text"):
        return ("all", None)
    if k in ("title", "the title", "slide title"):
        return ("title", None)
    if k in ("subtitle", "the subtitle"):
        return ("subtitle", None)
    if k in ("body", "content", "the body", "content box", "body text", "the content", "content text box",
             "content textbox", "content placeholder"):
        return ("body", None)
    if k in ("notes", "speaker notes", "note", "the notes"):
        return ("notes", None)
    if k in ("slide number", "slide_number", "page number"):
        return ("slide number", None)
    m = re.match(r"^(?:the )?(text ?box|text_box|text|image|picture|photo|table|chart|shape|media|video|audio)"
                 r"(?: (\d+))?$", k)
    if m:
        kind = KIND_WORDS[m.group(1).replace(" ", "")]
        return (kind, int(m.group(2)) if m.group(2) else None)
    return ("phrase", s)


def parse_slides(v, n):
    """'2', '2-4', '2,3,5', 'all', [2, 3] -> sorted 1-based slide numbers, checked against n slides."""
    if v is None or v == "":
        raise OpError("bad_argument: slides is required (a number, a range such as 2-4, a list, or all)")
    if isinstance(v, (list, tuple)):
        parts = [str(x) for x in v]
    else:
        s = str(v).strip().lower()
        if s in ("all", "every slide", "all slides"):
            return list(range(1, n + 1))
        if s in ("last", "the last slide"):
            return [n]
        s = re.sub(r"\s*(?:-|\bto\b)\s*", "-", s)  # '2 to 4', '2 - 4' -> '2-4' before splitting on spaces
        parts = re.split(r"[,\s]+(?:and\s+)?", s)
    out = set()
    for p in parts:
        p = p.strip()
        if not p or p == "and":
            continue
        m = re.match(r"^(\d+)\s*(?:-|to)\s*(\d+)$", p)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out.update(range(min(a, b), max(a, b) + 1))
        elif p.isdigit():
            out.add(int(p))
        elif p == "last":
            out.add(n)
        else:
            raise OpError("bad_argument: slides %r is not a slide number, a range such as 2-4, or all" % (v,))
    bad = [x for x in out if not 1 <= x <= n]
    if bad:
        raise OpError("not_found: slide %d does not exist" % bad[0])
    return sorted(out)


def visual_order(items):
    """items: [(x, y, w, h, payload)] -> payloads sorted top to bottom, then left to right (rows 0.5 cm apart)."""
    return [it[4] for it in sorted(items, key=lambda it: (int(round(it[1] / 500.0)), it[0]))]


def parse_lines(v):
    """'1,2' or [1, 2] or '1-3' -> 0-based paragraph indexes."""
    if v in (None, ""):
        return None
    parts = [str(x) for x in v] if isinstance(v, (list, tuple)) else re.split(r"[,\s]+", str(v).strip())
    out = set()
    for p in parts:
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", p)
        if m:
            out.update(range(int(m.group(1)) - 1, int(m.group(2))))
        elif p.isdigit() and int(p) >= 1:
            out.add(int(p) - 1)
        elif p:
            raise OpError("bad_argument: lines %r must be line numbers counted from 1, such as 1,2 or 1-3" % (v,))
    return sorted(out)


def fit_rect(slide_w, slide_h, w, h, position, keep_ratio=True):
    """Where an object of size w x h goes for a named position (1/100 mm). fill_slide scales it to cover the
 slide (keeping its proportions, centred) or to the slide's exact size."""
    if position == "fill_slide":
        if keep_ratio and w and h:
            k = max(slide_w / float(w), slide_h / float(h))
            w, h = int(round(w * k)), int(round(h * k))
        else:
            w, h = slide_w, slide_h
        return (slide_w - w) // 2, (slide_h - h) // 2, w, h
    x = {"left": 0, "top_left": 0, "bottom_left": 0, "right": slide_w - w, "top_right": slide_w - w,
         "bottom_right": slide_w - w}.get(position, (slide_w - w) // 2)
    y = {"top": 0, "top_left": 0, "top_right": 0, "bottom": slide_h - h, "bottom_left": slide_h - h,
         "bottom_right": slide_h - h}.get(position, (slide_h - h) // 2)
    return x, y, w, h


def cm(v):
    return int(round(float(v) * 1000))


# --------------------------------------------------------------------------- the document
def shape_kind(shp):
    t = shp.getShapeType()
    if t.endswith("TitleTextShape"):
        return "title"
    if t.endswith("SubtitleShape"):
        return "subtitle"
    if t.endswith("OutlinerShape"):
        return "body"
    if t.endswith("NotesShape"):
        return "notes"
    if t.endswith("SlideNumberShape"):
        return "slide number"
    if t.endswith("GraphicObjectShape"):
        return "image"
    if t.endswith("TableShape"):
        return "table"
    if t.endswith("MediaShape") or t.endswith("PluginShape"):
        return "media"
    if t.endswith("OLE2Shape") or t.endswith("ChartShape"):
        return "chart"
    if _shows_a_picture(shp):  # a drawn shape filled with a picture and no words: on screen it is a picture
        return "image"
    return "shape"


def _shows_a_picture(shp):
    try:
        if shp.getPropertyValue("FillStyle").value != "BITMAP":
            return False
    except Exception:
        return False
    try:
        return not shp.getString().strip()
    except Exception:
        return True


def shape_text(shp):
    try:
        return shp.getString()
    except Exception:
        return ""


def has_text_frame(shp):
    k = shape_kind(shp)
    if k in ("title", "subtitle", "body"):
        return True
    if k in ("image", "table", "chart", "media", "slide number", "notes"):
        return False
    try:
        return bool(shp.getString().strip())
    except Exception:
        return False


class ImpressDoc(object):
    def __init__(self, args):
        self.o = U.office(args)
        self.doc = self.o.find(APP, args.get("document"))
        self.pages = self.doc.getDrawPages()
        self.title = U.doc_title(self.doc)

    def count(self):
        return self.pages.getCount()

    def slide(self, n):
        n = U.int_arg({"slide": n}, "slide")
        if n is None:
            raise OpError("bad_argument: slide is required (1 is the first slide)")
        if not 1 <= n <= self.count():
            raise OpError("not_found: slide %d does not exist in %s" % (n, self.title))
        return self.pages.getByIndex(n - 1)

    def size(self):
        p = self.pages.getByIndex(0)
        return p.Width, p.Height

    def shapes(self, page):
        return [page.getByIndex(i) for i in range(page.getCount())]

    def find(self, page, ref, slide_no, allow_all=False):
        """The objects a reference names on one slide: a list (one object, or every text object for 'all')."""
        kind, arg = parse_object_ref(ref)
        shapes = self.shapes(page)
        where = "slide %d" % slide_no
        if kind == "all":
            if not allow_all:
                raise OpError("bad_argument: name one object here, not all")
            out = [s for s in shapes if has_text_frame(s) or _table_has_text(s)]  # tables hold text too
            if not out:
                raise OpError("not_found: no text on %s" % where)
            return out
        if kind == "notes":
            notes = [s for s in self.shapes(page.getNotesPage()) if shape_kind(s) == "notes"]
            if not notes:
                raise OpError("not_found: %s has no notes box" % where)
            return notes[:1]
        if kind in ("title", "subtitle", "body", "slide number"):
            hits = [s for s in shapes if shape_kind(s) == kind]
            if not hits and kind == "title":  # a title typed into a plain text box
                hits = [s for s in shapes if s.getShapeType().endswith("TitleTextShape")]
            if not hits:
                raise OpError("not_found: %s has no %s" % (where, kind))
            if len(hits) > 1 and kind != "body":
                raise OpError("ambiguous: %s has more than one %s; name the object by words it shows" % (where, kind))
            return hits[:1]
        if kind == "phrase":
            want = arg.lower()
            hits = [s for s in shapes if want in shape_text(s).lower()]
            if not hits:
                hits = [s for s in shapes if _table_contains(s, want)]
            if not hits:
                raise OpError("not_found: no object on %s shows %r" % (where, U.clip(arg, 40)))
            if len(hits) > 1:
                raise OpError("ambiguous: more than one object on %s shows %r; use more of its words" % (
                    where, U.clip(arg, 40)))
            return hits
        if kind == "text":
            pool = [s for s in shapes if has_text_frame(s)]
        else:
            pool = [s for s in shapes if shape_kind(s) == kind or (kind == "shape" and shape_kind(s) == "shape")]
        ordered = visual_order([(s.Position.X, s.Position.Y, s.Size.Width, s.Size.Height, s) for s in pool])
        if not ordered:
            raise OpError("not_found: no %s on %s" % ({"text": "text box"}.get(kind, kind), where))
        if arg is None:
            if len(ordered) > 1:
                raise OpError("ambiguous: %s has more than one %s; name it by words it shows, or as %s 1, %s 2 and "
                              "so on, counted top to bottom" % (where, {"text": "text box"}.get(kind, kind), kind,
                                                                  kind))
            return ordered[:1]
        if not 1 <= arg <= len(ordered):
            raise OpError("not_found: %s has no %s %d" % (where, kind, arg))
        return [ordered[arg - 1]]


def _shape_key(shp):
    try:
        return (shp.getShapeType(), shp.getName(), shp.Position.X, shp.Position.Y, shp.Size.Width, shp.Size.Height)
    except Exception:
        return None


def _table_has_text(shp):
    return _table_contains(shp, "")


def _table_contains(shp, want):
    if shape_kind(shp) != "table":
        return False
    try:
        m = shp.Model
        for r in range(m.getRows().getCount()):
            for c in range(m.getColumns().getCount()):
                if want in m.getCellByPosition(c, r).getString().lower():
                    return True
    except Exception:
        pass
    return False


def _paragraphs(shp):
    en = shp.getText().createEnumeration()
    out = []
    while en.hasMoreElements():
        out.append(en.nextElement())
    return out


def _cell_ref(ref):
    m = re.match(r"^\s*([A-Za-z])(\d+)\s*$", str(ref or "A1"))
    if not m:
        raise OpError("bad_argument: cell must be like A1 (column letter, row number), got %r" % (ref,))
    return ord(m.group(1).upper()) - 65, int(m.group(2)) - 1


# --------------------------------------------------------------------------- impress_write_text
def op_write_text(a):
    D = ImpressDoc(a)
    sn = U.int_arg(a, "slide", lo=1)
    page = D.slide(sn)
    text = U.str_arg(a, "text") or ""
    if len(text) > MAX_TEXT_CHARS:
        raise OpError("too_large: %d characters (at most %d)" % (len(text), MAX_TEXT_CHARS))
    mode = U.enum_arg(a, "mode", ["replace", "append"], "replace")
    shp = D.find(page, a.get("object"), sn)[0]
    kind = shape_kind(shp)
    try:
        was_empty = bool(shp.getPropertyValue("IsEmptyPresentationObject"))
    except Exception:
        was_empty = False
    with U.Edit(D.doc, "write_text"):
        if kind == "table":
            m = shp.Model
            c0, r0 = _cell_ref(a.get("cell"))
            rows = [line.split("\t") for line in U.tsv_text(text).replace("\r\n", "\n").split("\n")]
            nr, nc = m.getRows().getCount(), m.getColumns().getCount()
            if r0 + len(rows) > nr or c0 + max(len(r) for r in rows) > nc:
                raise OpError("bad_argument: the text does not fit the table (%d rows x %d columns from %s)" % (
                    nr, nc, a.get("cell") or "A1"))
            for i, row in enumerate(rows):
                for j, val in enumerate(row):
                    cell = m.getCellByPosition(c0 + j, r0 + i)
                    if mode == "append" and cell.getString():
                        cell.setString(cell.getString() + val)
                    else:
                        cell.setString(val)
            what = "table cells from %s" % (a.get("cell") or "A1").upper()
        else:
            t = shp.getText()
            if mode == "append" and shp.getString():
                cur = t.createTextCursor()
                cur.gotoEnd(False)
                for i, line in enumerate(text.replace("\r\n", "\n").split("\n")):
                    t.insertControlCharacter(cur, uno.getConstantByName(
                        "com.sun.star.text.ControlCharacter.PARAGRAPH_BREAK"), False)
                    t.insertString(cur, line, False)
            else:
                _set_text_keep_format(shp, text)
            if kind == "body" and was_empty:  # typing into an empty content box starts at outline level 1
                for p in _paragraphs(shp):
                    try:
                        lv = p.getPropertyValue("NumberingLevel")
                        if lv is None or int(lv) < 0:
                            uno.invoke(p, "setPropertyValue", ("NumberingLevel", uno.Any("short", 0)))
                    except Exception:
                        pass
            what = {"notes": "the speaker notes"}.get(kind, "the %s" % ("text box" if kind == "shape" else kind))
    return {"summary": "%s %s of slide %d in %s." % ("Added to" if mode == "append" else "Wrote", what, sn, D.title),
            "_detail": {"kind": kind}}


CARRY = ["CharHeight", "CharHeightAsian", "CharHeightComplex", "CharFontName", "CharFontNameAsian",
         "CharFontNameComplex", "CharFontFamily", "CharFontPitch", "CharFontCharSet", "CharColor", "CharWeight",
         "CharPosture", "CharUnderline", "CharStrikeout", "CharShadowed", "CharContoured", "CharCaseMap"]


def _direct_char_props(cur):
    """The character formats set directly where the caret stands (not inherited from a style)."""
    out = []
    direct = uno.Enum("com.sun.star.beans.PropertyState", "DIRECT_VALUE")
    for k in CARRY:
        try:
            if cur.getPropertyState(k) == direct:
                out.append((k, cur.getPropertyValue(k)))
        except Exception:
            continue
    return out


def _set_text_keep_format(shp, text):
    """Replace a text object's text as typing over a selection of all of it does: the new text takes the formats
 set at its first character (an empty placeholder's own formats included)."""
    t = shp.getText()
    lines = text.replace("\r\n", "\n").split("\n")
    start = t.createTextCursor()
    start.gotoStart(False)
    keep = _direct_char_props(start)
    cur = t.createTextCursor()
    cur.gotoStart(False)
    cur.gotoEnd(True)
    cur.setString(lines[0])
    if len(lines) > 1:
        cur.collapseToEnd()
        for line in lines[1:]:
            t.insertControlCharacter(cur, uno.getConstantByName("com.sun.star.text.ControlCharacter.PARAGRAPH_BREAK"),
                                     False)
            t.insertString(cur, line, False)
    if keep:
        allc = t.createTextCursor()
        allc.gotoStart(False)
        allc.gotoEnd(True)
        for k, v in keep:
            try:
                allc.setPropertyValue(k, v)
            except Exception:
                pass


# --------------------------------------------------------------------------- impress_format_text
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
        out.append(("CharColor", U.color_arg(col, "color")))
        did.append("colour %s" % col)
    return out, did


def _set(obj, k, v):
    try:
        obj.setPropertyValue(k, v)
        return True
    except Exception:
        if k.endswith("Asian") or k.endswith("Complex"):
            return False
        raise OpError("app_error: could not set %s on this object" % k)


def _format_shape(shp, props, para_props, lines, bullets):
    """Character and paragraph formats on a text object (every paragraph, or only the given lines); a table
 gets them on every cell."""
    if shape_kind(shp) == "table":
        m = shp.Model
        for r in range(m.getRows().getCount()):
            for c in range(m.getColumns().getCount()):
                cell = m.getCellByPosition(c, r)
                cur = cell.createTextCursor()
                cur.gotoStart(False)
                cur.gotoEnd(True)
                for k, v in props + para_props:
                    _set(cur, k, v)
        return 1
    paras = _paragraphs(shp)
    pick = range(len(paras)) if lines is None else [i for i in lines if i < len(paras)]
    if lines is not None and not pick:
        raise OpError("not_found: the object has no line %s" % ", ".join(str(i + 1) for i in lines[:5]))
    t = shp.getText()
    if lines is None and props:  # characters through a selection of the whole text, as the GUI does
        cur = t.createTextCursor()
        cur.gotoStart(False)
        cur.gotoEnd(True)
        for k, v in props:
            _set(cur, k, v)
    for i in pick:
        p = paras[i]
        if lines is not None and props:
            cur = t.createTextCursorByRange(p)
            for k, v in props:
                _set(cur, k, v)
        for k, v in para_props:
            _set(p, k, v)
        if bullets is not None:
            _set_bullet(p, bullets)
    if lines is None and props:  # empty objects and text typed later keep the format too
        for k, v in props:
            try:
                shp.setPropertyValue(k, v)
            except Exception:
                pass
    return len(pick)


BULLET = "\u25cf"  # the black circle LibreOffice's outline uses for a first-level bullet


def _set_bullet(p, on):
    """Bullets on or off for one paragraph (Format > Bullets and Numbering). A level with no bullet defined gets
 the standard round bullet; then NumberingIsNumber shows or hides it."""
    if on:
        try:
            rules = p.getPropertyValue("NumberingRules")
            lvl = max(0, int(p.getPropertyValue("NumberingLevel") or 0))
            cur = {x.Name: x.Value for x in rules.getByIndex(lvl)}
            if cur.get("NumberingType") not in (6, 8):  # CHAR_SPECIAL, BITMAP: a bullet is already defined
                new = [U.pv(k, v) for k, v in cur.items() if k not in ("NumberingType", "BulletChar")]
                new += [U.pv("NumberingType", uno.Any("short", 6)), U.pv("BulletChar", BULLET)]
                uno.invoke(rules, "replaceByIndex", (lvl, uno.Any("[]com.sun.star.beans.PropertyValue", tuple(new))))
                p.setPropertyValue("NumberingRules", rules)
        except Exception as e:
            raise OpError("app_error: could not set a bullet (%s)" % type(e).__name__)
    if on:
        try:  # an outline depth of -1 (void) means "no numbering" to the text engine: level 1 shows the bullet
            lv = p.getPropertyValue("NumberingLevel")
            if lv is None or int(lv) < 0:
                uno.invoke(p, "setPropertyValue", ("NumberingLevel", uno.Any("short", 0)))
        except Exception:
            pass
    try:
        p.setPropertyValue("NumberingIsNumber", bool(on))
    except Exception:
        pass


def op_format_text(a):
    D = ImpressDoc(a)
    slides = parse_slides(a.get("slides"), D.count())
    props, did = _char_props(a)
    para_props = []
    al = U.enum_arg(a, "alignment", list(ALIGN))
    if al:
        para_props.append(("ParaAdjust", uno.Enum("com.sun.star.style.ParagraphAdjust", ALIGN[al])))
        did.append("aligned %s" % al)
    bullets = U.bool_arg(a, "bullets")
    if bullets is not None:
        did.append("bullets on" if bullets else "bullets off")
    lines = parse_lines(a.get("lines"))
    if not props and not para_props and bullets is None:
        raise OpError("bad_argument: nothing to change; give at least one format")
    n_obj = 0
    with U.Edit(D.doc, "format_text"):
        for sn in slides:
            page = D.slide(sn)
            for shp in D.find(page, a.get("object"), sn, allow_all=True):
                _format_shape(shp, props, para_props, lines, bullets)
                n_obj += 1
    where = ("slide %d" % slides[0]) if len(slides) == 1 else ("slides %s" % _slides_label(slides))
    return {"summary": "Formatted %s on %s of %s: %s." % (_object_label(a.get("object")), where, D.title,
                                                         ", ".join(did)), "_detail": {"objects": n_obj}}


def _object_label(ref):
    kind, arg = parse_object_ref(ref)
    if kind == "all":
        return "every object with text"
    if kind == "phrase":
        return "the object showing %r" % U.clip(arg, 40)
    return "the %s%s" % ({"text": "text box"}.get(kind, kind), "" if arg is None else " %d" % arg)


def _slides_label(slides):
    if slides == list(range(slides[0], slides[-1] + 1)) and len(slides) > 2:
        return "%d to %d" % (slides[0], slides[-1])
    return ", ".join(str(s) for s in slides)


# --------------------------------------------------------------------------- impress_edit_slides
SLIDE_ACTIONS = ["add", "duplicate", "delete", "move", "show"]


def _dispatch(D, cmd, args=()):
    helper = D.o.create("com.sun.star.frame.DispatchHelper")
    return helper.executeDispatch(D.doc.getCurrentController().getFrame(), cmd, "", 0, tuple(args))


def op_edit_slides(a):
    D = ImpressDoc(a)
    action = U.enum_arg(a, "action", SLIDE_ACTIONS)
    if action is None:
        raise OpError("bad_argument: action is required (%s)" % ", ".join(SLIDE_ACTIONS))
    n = D.count()
    sn = a.get("slide")
    sn = None if sn in (None, "") else U.int_arg(a, "slide", lo=1)
    pos = a.get("position")
    pos = None if pos in (None, "") else U.int_arg(a, "position", lo=1)
    ctrl = D.doc.getCurrentController()
    if action == "add":
        lay = U.enum_arg(a, "layout", list(LAYOUTS), "title_content")
        after = sn if sn is not None else n
        if not 0 <= after <= n:
            raise OpError("not_found: slide %d does not exist" % after)
        idx = (pos - 1) if pos is not None else after
        if not 0 <= idx <= n:
            raise OpError("bad_argument: position %d is past the end of the presentation" % (idx + 1))
        with U.Edit(D.doc, "add_slide"):
            page = D.pages.insertNewByIndex(max(0, idx - 1)) if idx > 0 else D.pages.insertNewByIndex(0)
            if idx == 0:  # insertNewByIndex(0) puts it after the first slide: move it to the front
                _move_slide(D, 2, 1)
                page = D.pages.getByIndex(0)
            page.setPropertyValue("Layout", LAYOUTS[lay])
        ctrl.setCurrentPage(page)
        return {"summary": "Added a %s slide as slide %d of %s; it is now the slide shown." % (
            lay.replace("_", " "), idx + 1, D.title), "id": str(idx + 1)}
    if sn is None:
        raise OpError("bad_argument: slide is required for %s" % action)
    page = D.slide(sn)
    if action == "show":
        ctrl.setCurrentPage(page)
        return {"summary": "Slide %d of %s is now shown." % (sn, D.title)}
    if action == "delete":
        if n == 1:
            raise OpError("bad_argument: the only slide cannot be deleted")
        with U.Edit(D.doc, "delete_slide"):
            D.pages.remove(page)
        return {"summary": "Deleted slide %d of %s." % (sn, D.title)}
    if action == "duplicate":
        with U.Edit(D.doc, "duplicate_slide"):
            new = D.doc.duplicate(page)  # XDrawPageDuplicator: the copy goes right after the original
            new_no = sn + 1
            if pos is not None and pos != new_no:
                _move_slide(D, new_no, pos)
                new_no = pos
        return {"summary": "Duplicated slide %d of %s as slide %d." % (sn, D.title, new_no), "id": str(new_no)}
    # move
    if pos is None:
        raise OpError("bad_argument: move needs position (1 is the first slide)")
    if not 1 <= pos <= n:
        raise OpError("bad_argument: position must be from 1 to %d" % n)
    with U.Edit(D.doc, "move_slide"):
        _move_slide(D, sn, pos)
    return {"summary": "Moved slide %d of %s to position %d." % (sn, D.title, pos)}


def _move_slide(D, src, dst, _swap=True):
    """Move slide src to position dst (1-based) with Slide > Move (the GUI's own commands on the current slide).
 Two neighbours that will not swap one way are swapped the other way (the same order results)."""
    if src == dst:
        return
    if _swap and abs(dst - src) == 1:
        page = D.pages.getByIndex(src - 1)
        try:
            return _move_slide(D, src, dst, _swap=False)
        except OpError:
            _move_slide(D, dst, src, _swap=False)
            if D.pages.getByIndex(dst - 1) != page:
                raise OpError("app_error: could not move slide %d to position %d" % (src, dst), effect="unknown")
            return
    import time
    page = D.pages.getByIndex(src - 1)
    ctrl = D.doc.getCurrentController()
    for attempt in range(4):  # the slide pane's selection follows the current page a moment later
        cur = next(i + 1 for i in range(D.count()) if D.pages.getByIndex(i) == page)
        if cur == dst:
            return
        ctrl.setCurrentPage(page)
        time.sleep(0.15 * attempt)
        if dst == 1:
            _dispatch(D, ".uno:MovePageFirst")
        elif dst == D.count():
            _dispatch(D, ".uno:MovePageLast")
        else:
            step = ".uno:MovePageDown" if dst > cur else ".uno:MovePageUp"
            for _ in range(abs(dst - cur)):
                _dispatch(D, step)
    if D.pages.getByIndex(dst - 1) != page:
        raise OpError("app_error: could not move slide %d to position %d" % (src, dst), effect="unknown")


# --------------------------------------------------------------------------- impress_format_slide
def _transition(name):
    tt, st = TRANSITIONS[name]
    if name == "none":
        return 0, 0
    return (uno.getConstantByName("com.sun.star.animations.TransitionType." + tt),
            uno.getConstantByName("com.sun.star.animations.TransitionSubType." + st))


def op_format_slide(a):
    D = ImpressDoc(a)
    slides = parse_slides(a.get("slides"), D.count())
    did = []
    bg = a.get("background_color")
    lay = U.enum_arg(a, "layout", list(LAYOUTS))
    tr = U.enum_arg(a, "transition", list(TRANSITIONS))
    orient = U.enum_arg(a, "orientation", ["portrait", "landscape"])
    if bg in (None, "") and not lay and not tr and not orient:
        raise OpError("bad_argument: nothing to change; give background_color, layout, transition or orientation")
    with U.Edit(D.doc, "format_slide"):
        for sn in slides:
            page = D.slide(sn)
            if bg not in (None, ""):
                b = D.doc.createInstance("com.sun.star.drawing.Background")
                if str(bg).strip().lower() in ("none", "default", "remove"):
                    b.setPropertyValue("FillStyle", uno.Enum("com.sun.star.drawing.FillStyle", "NONE"))
                else:
                    b.setPropertyValue("FillStyle", uno.Enum("com.sun.star.drawing.FillStyle", "SOLID"))
                    b.setPropertyValue("FillColor", U.color_arg(bg, "background_color"))
                page.setPropertyValue("Background", b)
            if lay:
                page.setPropertyValue("Layout", LAYOUTS[lay])
            if tr:
                t, s = _transition(tr)
                page.setPropertyValue("TransitionType", t)
                page.setPropertyValue("TransitionSubtype", s)
                if tr != "none":
                    page.setPropertyValue("TransitionDuration", 1.0)
        if orient:
            w, h = D.size()
            if (orient == "portrait") == (w > h):
                for i in range(D.count()):
                    p = D.pages.getByIndex(i)
                    p.Width, p.Height = h, w
    if bg not in (None, ""):
        did.append("background %s" % bg)
    if lay:
        did.append("layout %s" % lay.replace("_", " "))
    if tr:
        did.append("transition %s" % tr)
    if orient:
        did.append("%s slides (whole presentation)" % orient)
    where = ("slide %d" % slides[0]) if len(slides) == 1 else ("slides %s" % _slides_label(slides))
    return {"summary": "Formatted %s of %s: %s." % (where, D.title, ", ".join(did))}


# --------------------------------------------------------------------------- impress_insert_object
def _graphic(D, path):
    gp = D.o.create("com.sun.star.graphic.GraphicProvider")
    g = gp.queryGraphic(U.props(URL=uno.systemPathToFileUrl(path)))
    if g is None:
        raise OpError("app_error: %s is not an image LibreOffice can read" % os.path.basename(path))
    sz = g.getPropertyValue("Size100thMM")
    w, h = sz.Width, sz.Height
    if w <= 0 or h <= 0:
        px = g.getPropertyValue("SizePixel")
        w, h = int(px.Width * 2540 / 96), int(px.Height * 2540 / 96)
    return g, w, h


def _file_arg(D, a):
    path = os.path.expanduser(U.str_arg(a, "file", required=True).strip())
    if not os.path.isabs(path):
        base = os.path.dirname(U.doc_path(D.doc)) or os.path.expanduser("~")
        path = os.path.join(base, path)
    if not os.path.isfile(path):
        raise OpError("not_found: no file %s" % path)
    return path


def _place(D, shp, a, w0, h0, default_pos="center"):
    """Size and position from width_cm, height_cm (one given: the other keeps the proportions), x_cm, y_cm or a
 named position."""
    sw, sh = D.size()
    w, h = U.num_arg(a, "width_cm", lo=0.05, hi=500), U.num_arg(a, "height_cm", lo=0.05, hi=500)
    ratio = h0 / float(w0) if w0 else 1.0
    if w and h:
        W, H = cm(w), cm(h)
    keep = U.bool_arg(a, "keep_ratio", True)
    if w and not h:
        W = cm(w)
        H = int(round(W * ratio)) if keep else h0
    elif h and not w:
        H = cm(h)
        W = (int(round(H / ratio)) if ratio else H) if keep else w0
    elif not (w and h):
        W, H = w0, h0
    pos = U.enum_arg(a, "position", POSITIONS)
    x, y = U.num_arg(a, "x_cm", lo=-500, hi=500), U.num_arg(a, "y_cm", lo=-500, hi=500)
    if x is not None or y is not None:
        X = cm(x) if x is not None else shp.Position.X
        Y = cm(y) if y is not None else shp.Position.Y
    else:
        X, Y, W, H = fit_rect(sw, sh, W, H, pos or default_pos, keep)
    size = uno.createUnoStruct("com.sun.star.awt.Size")
    size.Width, size.Height = int(W), int(H)
    shp.setSize(size)
    p = uno.createUnoStruct("com.sun.star.awt.Point")
    p.X, p.Y = int(X), int(Y)
    shp.setPosition(p)
    return X, Y, W, H


def op_insert_object(a):
    D = ImpressDoc(a)
    sn = U.int_arg(a, "slide", lo=1)
    page = D.slide(sn)
    kind = U.enum_arg(a, "kind", ["image", "text_box", "table", "audio", "video"],
                      aliases={"textbox": "text_box", "text": "text_box", "picture": "image"})
    with U.Edit(D.doc, "insert_object"):
        if kind == "image":
            path = _file_arg(D, a)
            g, w0, h0 = _graphic(D, path)
            shp = D.doc.createInstance("com.sun.star.drawing.GraphicObjectShape")
            page.add(shp)
            shp.setPropertyValue("Graphic", g)
            sw, sh = D.size()
            if not a.get("width_cm") and not a.get("height_cm") and (w0 > sw or h0 > sh):
                k = min(sw / float(w0), sh / float(h0))
                w0, h0 = int(w0 * k), int(h0 * k)
            X, Y, W, H = _place(D, shp, a, w0, h0)
            what = "image %s" % os.path.basename(path)
        elif kind == "text_box":
            shp = D.doc.createInstance("com.sun.star.drawing.TextShape")
            page.add(shp)
            text = U.str_arg(a, "text") or ""
            shp.setPropertyValue("TextAutoGrowHeight", True)
            X, Y, W, H = _place(D, shp, a, cm(10), cm(2))
            if text:
                _set_text_keep_format(shp, text)
            what = "a text box"
        elif kind == "table":
            tsv = U.str_arg(a, "text")
            rows_data = [l.split("\t") for l in U.tsv_text(tsv).replace("\r\n", "\n").split("\n")] if tsv else None
            nr = U.int_arg(a, "rows", len(rows_data) if rows_data else None, lo=1, hi=100)
            nc = U.int_arg(a, "columns", max(len(r) for r in rows_data) if rows_data else None, lo=1, hi=26)
            if nr is None or nc is None:
                raise OpError("bad_argument: a table needs rows and columns, or its content as text")
            # Insert > Table, the GUI's own command on the slide: an empty content placeholder is replaced by the
            # table, which takes its place and width and LibreOffice's default table style and row height.
            names_before = [_shape_key(x) for x in D.shapes(page)]
            D.doc.getCurrentController().setCurrentPage(page)
            _dispatch(D, ".uno:InsertTable", (U.pv("Rows", nr), U.pv("Columns", nc)))
            new = [x for x in D.shapes(page) if shape_kind(x) == "table" and _shape_key(x) not in names_before]
            if not new:
                raise OpError("app_error: the table was not inserted", effect="unknown")
            shp = new[-1]
            m = shp.Model
            if any(a.get(k) not in (None, "") for k in ("position", "x_cm", "y_cm", "width_cm", "height_cm")):
                X, Y, W, H = _place(D, shp, a, shp.Size.Width, shp.Size.Height)
            else:
                X, Y, W, H = shp.Position.X, shp.Position.Y, shp.Size.Width, shp.Size.Height
            if rows_data:
                for i, row in enumerate(rows_data):
                    for j, val in enumerate(row):
                        m.getCellByPosition(j, i).setString(val)
            what = "a %d x %d table" % (nr, nc)
        else:
            path = _file_arg(D, a)
            shp = D.doc.createInstance("com.sun.star.presentation.MediaShape")
            page.add(shp)
            shp.setPropertyValue("MediaURL", uno.systemPathToFileUrl(path))
            X, Y, W, H = _place(D, shp, a, cm(2), cm(2) if kind == "audio" else cm(8))
            what = "%s %s" % (kind, os.path.basename(path))
    return {"summary": "Inserted %s on slide %d of %s at %.1f, %.1f cm (%.1f x %.1f cm)." % (
        what, sn, D.title, X / 1000.0, Y / 1000.0, W / 1000.0, H / 1000.0), "id": "%s on slide %d" % (kind, sn)}


# --------------------------------------------------------------------------- impress_arrange_object
def op_arrange_object(a):
    D = ImpressDoc(a)
    sn = U.int_arg(a, "slide", lo=1)
    page = D.slide(sn)
    shp = D.find(page, a.get("object"), sn)[0]
    kind = shape_kind(shp)
    if kind == "notes":
        raise OpError("bad_argument: the notes are not on the slide")
    if U.bool_arg(a, "delete", False):
        with U.Edit(D.doc, "delete_object"):
            page.remove(shp)
        return {"summary": "Deleted the %s from slide %d of %s." % (kind, sn, D.title)}
    if all(a.get(k) in (None, "") for k in ("position", "x_cm", "y_cm", "width_cm", "height_cm")):
        raise OpError("bad_argument: nothing to change; give position, x_cm, y_cm, width_cm, height_cm or delete")
    with U.Edit(D.doc, "arrange_object"):
        w0, h0 = shp.Size.Width, shp.Size.Height
        has_size = a.get("width_cm") not in (None, "") or a.get("height_cm") not in (None, "")
        has_xy = a.get("x_cm") not in (None, "") or a.get("y_cm") not in (None, "")
        if has_size and not has_xy and a.get("position") in (None, ""):  # resize in place, top-left fixed
            a = dict(a, x_cm=shp.Position.X / 1000.0, y_cm=shp.Position.Y / 1000.0)
        elif not has_size and a.get("position") not in (None, "", "fill_slide") and not has_xy:
            pass
        X, Y, W, H = _place(D, shp, a, w0, h0, default_pos="center")
    return {"summary": "Placed the %s of slide %d of %s at %.1f, %.1f cm (%.1f x %.1f cm)." % (
        kind, sn, D.title, X / 1000.0, Y / 1000.0, W / 1000.0, H / 1000.0)}


# --------------------------------------------------------------------------- impress_save
def op_save(a):
    D = ImpressDoc(a)
    fmt = (U.str_arg(a, "format") or "").strip().lower() or None
    save_as = U.str_arg(a, "save_as")
    if fmt in ("png", "jpg") or (save_as and os.path.splitext(save_as)[1].lower() in (".png", ".jpg", ".jpeg")):
        return _export_slide_image(D, a, save_as, fmt)
    _commit_shown_slide(D)
    rec = U.save_document(D.doc, APP, save_as, fmt)
    s = rec.pop("summary")
    return {"summary": s, "_detail": rec}


def _commit_shown_slide(D):
    """Text set through UNO on the slide shown in the editing view reaches the saved file only after the view leaves
 that slide: without this, a save kept the old text, or the new text cut to the old length (screening finding, impress_t3, 4 of 4 on fresh VMs). Showing another slide and coming back commits it, as clicking away
 does in the GUI; the view ends where it was."""
    if D.count() < 2:
        return
    try:
        ctrl = D.doc.getCurrentController()
        cur = ctrl.getCurrentPage()
        other = D.pages.getByIndex(1 if D.pages.getByIndex(0) == cur else 0)
        ctrl.setCurrentPage(other)
        ctrl.setCurrentPage(cur)
    except Exception:  # the save itself must not fail because of this
        pass


def _export_slide_image(D, a, save_as, fmt):
    """File > Export as an image: one slide (the one shown, or slide) at the GUI's default size."""
    path, fmt = U.save_target(U.doc_path(D.doc), save_as, fmt, APP)
    sn = a.get("slide")
    if sn in (None, ""):
        page = D.doc.getCurrentController().getCurrentPage()
        sn = next(i + 1 for i in range(D.count()) if D.pages.getByIndex(i) == page)
    page = D.slide(int(sn))
    f = D.o.create("com.sun.star.drawing.GraphicExportFilter")
    f.setSourceDocument(page)
    f.filter(U.props(URL=uno.systemPathToFileUrl(path), MediaType="image/png" if fmt == "png" else "image/jpeg"))
    return {"summary": "Exported slide %d of %s as %s." % (int(sn), D.title, path),
            "_detail": {"path": path, "format": fmt, "bytes": os.path.getsize(path) if os.path.exists(path) else None}}


# --------------------------------------------------------------------------- locate, snapshot (not agent tools)
def op_locate(a):
    """anchor: {slide: n, object: "<reference>"} -> the object's screen rectangle when that slide is the one shown
 in the editing view. The slide's rectangle on screen comes from the accessibility tree (the page shape of the
 drawing view); the object is mapped from slide coordinates."""
    D = ImpressDoc(a)
    anc = a.get("anchor") or {}
    sn = int(anc.get("slide") or 0)
    ref = anc.get("object")
    state = U.window_state(D.doc, APP)
    ctrl = D.doc.getCurrentController()
    if not sn:
        cur = ctrl.getCurrentPage()
        sn = next(i + 1 for i in range(D.count()) if D.pages.getByIndex(i) == cur)
    page = D.slide(sn)
    shp = D.find(page, ref, sn)[0] if ref else None
    what = ("%s on slide %d" % (ref, sn)) if ref else ("slide %d" % sn)
    if ctrl.getCurrentPage() != page:
        return dict(U.locate_result(None, None, what, state), reason="slide_not_shown")
    page_rect = _page_screen_rect(D)
    if page_rect is None:
        return dict(U.locate_result(None, None, what, state), reason="no_view")
    sw, sh = D.size()
    if shp is None:
        return U.locate_result(page_rect, page_rect, what, state, aim=(0.5, 0.5))
    kx, ky = page_rect[2] / float(sw), page_rect[3] / float(sh)
    p, s = shp.Position, shp.Size
    rect = [page_rect[0] + p.X * kx, page_rect[1] + p.Y * ky, s.Width * kx, s.Height * ky]
    area = U.window_rect(D.doc)
    return U.locate_result(rect, area, what, state, aim=(0.5, 0.5))


def _page_screen_rect(D):
    """The slide's rectangle on screen: from the visible area of the drawing view (1/100 mm) and the edit window's
 screen position (accessibility), the same mapping Impress itself uses."""
    ctrl = D.doc.getCurrentController()
    try:
        va = ctrl.getPropertyValue("VisibleArea")
    except Exception:
        return None
    root = ctrl.getFrame().getComponentWindow().getAccessibleContext()
    role = uno.getConstantByName("com.sun.star.accessibility.AccessibleRole.DOCUMENT_PRESENTATION")
    views = U.a11y_find(root, lambda c: c.getAccessibleRole() == role, max_depth=10)
    if not views:
        role2 = uno.getConstantByName("com.sun.star.accessibility.AccessibleRole.DOCUMENT")
        views = U.a11y_find(root, lambda c: c.getAccessibleRole() == role2, max_depth=10)
    if not views or va.Width <= 0 or va.Height <= 0:
        return None
    vx, vy, vw, vh = U.rect_of(views[0])
    kx, ky = vw / float(va.Width), vh / float(va.Height)
    sw, sh = D.size()
    return [vx + (0 - va.X) * kx, vy + (0 - va.Y) * ky, sw * kx, sh * ky]


def _shape_record(shp):
    k = shape_kind(shp)
    rec = {"kind": k, "type": shp.getShapeType().rsplit(".", 1)[-1], "x_cm": shp.Position.X / 1000.0,
           "y_cm": shp.Position.Y / 1000.0, "w_cm": shp.Size.Width / 1000.0, "h_cm": shp.Size.Height / 1000.0}
    try:
        rec["name"] = shp.getName()
    except Exception:
        pass
    if k == "table":
        try:
            m = shp.Model
            rec["rows"], rec["columns"] = m.getRows().getCount(), m.getColumns().getCount()
            rec["cells"] = [[m.getCellByPosition(c, r).getString()[:60] for c in range(rec["columns"])]
                            for r in range(min(rec["rows"], 30))]
        except Exception:
            pass
        return rec
    txt = shape_text(shp)
    if txt or k in ("title", "subtitle", "body"):
        rec["text"] = txt[:MAX_SNAPSHOT_TEXT]
        paras = []
        try:
            for p in _paragraphs(shp)[:30]:
                pr = {"t": p.getString()[:80]}
                try:
                    pr["b"] = p.getPropertyValue("CharWeight") >= 150
                    pr["u"] = bool(p.getPropertyValue("CharUnderline"))
                    pr["s"] = bool(p.getPropertyValue("CharStrikeout"))
                    pr["size"] = p.getPropertyValue("CharHeight")
                    pr["font"] = p.getPropertyValue("CharFontName")
                    c = p.getPropertyValue("CharColor")
                    pr["color"] = U.color_hex(c) if c not in (-1, None) else None
                    adj = p.getPropertyValue("ParaAdjust")
                    adj = getattr(adj, "value", adj)
                    pr["align"] = {0: "left", 1: "right", 2: "justify", 3: "center", 4: "justify"}.get(
                        adj, str(adj).lower()) if not isinstance(adj, str) else adj.lower()
                except Exception:
                    pass
                paras.append(pr)
        except Exception:
            pass
        rec["paragraphs"] = paras
    return rec


def op_snapshot(a):
    """The checker's view of a presentation: slide size, and per slide its layout, background, transition, notes
 and objects (kind, box in cm, text with per-paragraph formats, table cells). Never sent to the agent."""
    D = ImpressDoc(a)
    slides = []
    for i in range(D.count()):
        page = D.pages.getByIndex(i)
        rec = {"number": i + 1, "objects": [_shape_record(s) for s in D.shapes(page)]}
        try:
            rec["layout"] = page.getPropertyValue("Layout")
            rec["transition"] = [page.getPropertyValue("TransitionType"), page.getPropertyValue("TransitionSubtype")]
        except Exception:
            pass
        try:
            bg = page.getPropertyValue("Background")
            if bg is not None and str(getattr(bg.getPropertyValue("FillStyle"), "value", "")) == "SOLID":
                rec["background"] = U.color_hex(bg.getPropertyValue("FillColor"))
        except Exception:
            pass
        try:
            notes = [s for s in D.shapes(page.getNotesPage()) if shape_kind(s) == "notes"]
            rec["notes"] = shape_text(notes[0])[:MAX_SNAPSHOT_TEXT] if notes else ""
        except Exception:
            pass
        slides.append(rec)
    w, h = D.size()
    cur = None
    try:
        cp = D.doc.getCurrentController().getCurrentPage()
        cur = next(i + 1 for i in range(D.count()) if D.pages.getByIndex(i) == cp)
    except Exception:
        pass
    return {"summary": "%s: %d slide(s)." % (D.title, len(slides)),
            "snapshot": {"app": APP, "document": D.title, "path": U.doc_path(D.doc), "modified": D.doc.isModified(),
                         "slide_w_cm": w / 1000.0, "slide_h_cm": h / 1000.0, "current_slide": cur,
                         "slides": slides}}


def _prop_stats(doc):
    n = doc.getDrawPages().getCount()
    pg = doc.getDrawPages().getByIndex(0)
    titles = []
    for i in range(n):  # the slides' titles, as Calc's properties list its sheets' names (the slide sorter's order)
        title = ""
        try:
            page = doc.getDrawPages().getByIndex(i)
            for k in range(page.getCount()):
                s = page.getByIndex(k)
                if s.getShapeType().endswith("TitleTextShape"):
                    title = " ".join(str(s.getString()).split())
                    break
        except Exception:
            title = ""
        titles.append("%d %s" % (i + 1, title or "(no title)"))
    return "%d slide%s (%s); slide size %.1f x %.1f cm" % (n, "" if n == 1 else "s", "; ".join(titles),
                                                          pg.Width / 1000.0, pg.Height / 1000.0)

def op_properties(a):
    """File > Properties: each open document's file, folder, type, size and counts. Reads only (contract section 6)."""
    return U.properties_reply(APP, a, _prop_stats)


def op_ping(a):
    r = U.ping(APP, a)
    r["office_impress"] = VERSION
    return r


# --------------------------------------------------------------------------- registration
OPS = {"write_text": op_write_text, "format_text": op_format_text, "edit_slides": op_edit_slides,
       "format_slide": op_format_slide, "insert_object": op_insert_object, "arrange_object": op_arrange_object,
       "save": op_save, "locate": op_locate, "snapshot": op_snapshot, "properties": op_properties, "ping": op_ping}
# verb -> (core class, required arguments, optional arguments, internal); the tools' parameters are exactly these
SPECS = {
    "write_text": ("mutating", ["document", "slide", "object", "text"], ["mode", "cell"], False),
    "format_text": ("mutating", ["document", "slides", "object"], ["lines", "bold", "italic", "underline",
                                                                   "strikethrough", "color", "font_name",
                                                                   "font_size", "alignment", "bullets"], False),
    "edit_slides": ("mutating", ["document", "action"], ["slide", "position", "layout"], False),
    "format_slide": ("mutating", ["document", "slides"], ["background_color", "layout", "transition", "orientation"],
                     False),
    "insert_object": ("mutating", ["document", "slide", "kind"], ["file", "text", "rows", "columns", "position",
                                                                  "x_cm", "y_cm", "width_cm", "height_cm"], False),
    "arrange_object": ("mutating", ["document", "slide", "object"], ["position", "x_cm", "y_cm", "width_cm",
                                                                     "height_cm", "keep_ratio", "delete"], False),
    "save": ("mutating", ["document"], ["save_as", "format", "slide"], False),
    "locate": ("read", ["anchor"], ["document"], True),
    "snapshot": ("read", [], ["document"], True),
    "properties": ("read", [], ["document"], False),
    "ping": ("read", [], [], True),
}
AGENT_TOOLS = [v for v, spec in SPECS.items() if not spec[3]]


def register(dispatcher=None):
    """Register the impress.* ops with core.py's dispatcher (the module-level one by default)."""
    return U.register_ops(dispatcher or U.core.DEFAULT, APP, OPS, SPECS)


register()
