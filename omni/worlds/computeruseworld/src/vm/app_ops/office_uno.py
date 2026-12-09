# shared LibreOffice UNO helpers for the office app_ops (calc, writer, impress): connect, find a document by its file or window name, undo steps, heal, colours, save and export, screen geometry
"""office_uno: what the three office backends share.

Runs inside the VM under /usr/bin/python3 with the `uno` bridge (Ubuntu: python3-uno), next to the generic
dispatcher (core.py). It talks to the RUNNING, VISIBLE soffice that the scenario setup started with
 soffice --norestore "--accept=socket,host=127.0.0.1,port=2002;urp;" <files>
so every edit goes through the document model of the window on screen: it repaints live and lands on
LibreOffice's own undo stack as one step titled "Assistant: <op>".

Each app module (office_calc, office_writer, office_impress) registers its ops as "<app>.<verb>" with core.py's
`op` decorator (CONTRACT.md section 5) through `register_ops` below. An op is `fn(args) -> receipt dict`; it raises
OpError for anything the agent should be told. The receipt says what was done (a summary, a short id), never
document content; anything for the harness only goes under `_detail`. core.py holds the VM-wide lock and the
in-flight marker; when an op process was killed mid-edit, core calls this app's healer (`heal_app`), which closes
the undo context and unlocks the repaint the killed op left open.

Document targeting: every tool names its document the way the screen shows it, by its file name as in the window
title ("orders.xlsx", or the whole title "orders.xlsx - LibreOffice Calc"), so a tool works whether or not that
window is in front. With only one document of the app open, the name may be left out.

Python >= 3.8, standard library only (the VM's python3).
"""
import json
import os
import re
import subprocess
import sys
import threading
import time

try:
    from . import core
except ImportError:  # flat layout (app_ops itself on sys.path)
    import core

try:
    import uno
    from com.sun.star.beans import PropertyValue
    UNO_ERR = None
except Exception as _e:  # pragma: no cover - reported in the reply
    uno = None
    PropertyValue = None
    UNO_ERR = "python uno bridge not importable (%s: %s); install python3-uno" % (type(_e).__name__, _e)

VERSION = "office_uno-1.0"
HOST = os.environ.get("CUW_UNO_HOST", "127.0.0.1")
PORT = int(os.environ.get("CUW_UNO_PORT", "2002"))
UNDO_PREFIX = "Assistant: "
PALETTE_DIRS = ("/usr/lib/libreoffice/share/palette", "/opt/libreoffice/share/palette")

# app id -> (UNO service of its documents, the word used in messages, the window title suffix)
KINDS = {
    "calc": ("com.sun.star.sheet.SpreadsheetDocument", "spreadsheet", " - LibreOffice Calc"),
    "writer": ("com.sun.star.text.TextDocument", "text document", " - LibreOffice Writer"),
    "impress": ("com.sun.star.presentation.PresentationDocument", "presentation", " - LibreOffice Impress"),
}


class OpError(core.OpError):
    """An error the agent is told about, written "<code>: <message>" with a code of core.ERROR_CODES
 (bad_argument, not_found, ambiguous, too_large, unavailable, app_error, busy, timeout)."""

    def __init__(self, msg, effect="none", **extra):
        m = re.match(r"^([a-z_]+): (.*)$", str(msg), re.S)
        if m and m.group(1) in core.ERROR_CODES:
            code, text = m.group(1), m.group(2)
        else:
            code, text = "app_error", str(msg)
        core.OpError.__init__(self, code, text, effect=effect, **extra)


# --------------------------------------------------------------------------- argument helpers (pure)
def pv(name, value):
    p = PropertyValue()
    p.Name = name
    p.Value = value
    return p


def props(**kw):
    return tuple(pv(k, v) for k, v in kw.items())


def bool_arg(a, name, default=None):
    v = a.get(name, default)
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false", "yes", "no"):
        return v.strip().lower() in ("true", "yes")
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    raise OpError("bad_argument: %s must be true or false, got %r" % (name, v))


def num_arg(a, name, default=None, lo=None, hi=None):
    v = a.get(name, default)
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        raise OpError("bad_argument: %s must be a number, got %r" % (name, v))
    try:
        x = float(str(v).strip().rstrip("%").replace("pt", "").replace("cm", "").strip()) if isinstance(v, str) \
            else float(v)
    except ValueError:
        raise OpError("bad_argument: %s must be a number, got %r" % (name, v))
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise OpError("bad_argument: %s must be between %s and %s, got %s" % (name, lo, hi, v))
    return x


def int_arg(a, name, default=None, lo=None, hi=None):
    x = num_arg(a, name, default, lo, hi)
    if x is None:
        return None
    if abs(x - round(x)) > 1e-9:
        raise OpError("bad_argument: %s must be a whole number, got %r" % (name, a.get(name)))
    return int(round(x))


def tsv_text(text):
    """Tab-separated cell text as the agent meant it. A model sometimes double-escapes: it sends the two characters
 backslash and t where it meant a tab (and backslash and n for a new line). When the text holds no real tab and
 does hold the escaped tab, the escapes are read as the characters they stand for (the new lines only if the text
 has no real one). Text with a real tab is never touched (from a Gemini call whose Total column went
 into one cell)."""
    if not isinstance(text, str):
        return text
    if "\t" not in text and "\\t" in text:
        text = text.replace("\\t", "\t")
        if "\n" not in text and "\r" not in text:
            text = text.replace("\\n", "\n")
    return text


def str_arg(a, name, default=None, required=False):
    v = a.get(name, default)
    if v is None:
        if required:
            raise OpError("bad_argument: %s is required" % name)
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = ("%d" % v) if float(v).is_integer() else str(v)
    if not isinstance(v, str):
        raise OpError("bad_argument: %s must be text, got %r" % (name, v))
    if required and not v.strip():
        raise OpError("bad_argument: %s must not be empty" % name)
    return v


def enum_arg(a, name, choices, default=None, aliases=None):
    v = a.get(name, default)
    if v is None:
        return None
    k = re.sub(r"[\s-]+", "_", str(v).strip().lower())
    if aliases and k in aliases:
        k = aliases[k]
    if k not in choices:
        raise OpError("bad_argument: %s must be one of %s, got %r" % (name, ", ".join(choices), v))
    return k


def list_arg(a, name):
    """A list of strings: a JSON list, or one string with items separated by commas or new lines."""
    v = a.get(name)
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        sep = "\n" if "\n" in v else ","
        return [x.strip() for x in v.split(sep) if x.strip()]
    raise OpError("bad_argument: %s must be a list of names, got %r" % (name, v))


def clip(s, n=60):
    s = str(s)
    return s if len(s) <= n else s[: n - 3] + "..."


# --------------------------------------------------------------------------- colours (pure)
# LibreOffice's colour picker shows its "standard" palette by name (Red, Dark Red 2, Light Blue 3, ...): those names
# resolve first, read from the VM's own palette file, so a name gives exactly the colour a person picking it in the
# GUI would get. Common web names are the fallback.
STANDARD_PALETTE = {  # LibreOffice 7.3 share/palette/standard.soc, used when the file cannot be read
    "black": 0x000000, "dark gray 4": 0x111111, "dark gray 3": 0x1C1C1C, "dark gray 2": 0x333333,
    "dark gray 1": 0x666666, "gray": 0x808080, "light gray 1": 0x999999, "light gray 2": 0xB2B2B2,
    "light gray 3": 0xCCCCCC, "light gray 4": 0xDDDDDD, "light gray 5": 0xEEEEEE, "white": 0xFFFFFF,
    "yellow": 0xFFFF00, "gold": 0xFFBF00, "orange": 0xFF8000, "brick": 0xFF4000, "red": 0xFF0000,
    "magenta": 0xBF0041, "purple": 0x800080, "indigo": 0x55308D, "blue": 0x2A6099, "teal": 0x158466,
    "green": 0x00A933, "lime": 0x81D41A,
    "light red 4": 0xFFD7D7, "light red 3": 0xFFA6A6, "light red 2": 0xFF6D6D, "light red 1": 0xFF3838,
    "dark red 1": 0xF10D0C, "dark red 2": 0xC9211E, "dark red 3": 0x8D281E, "dark red 4": 0x50200C,
    "light blue 4": 0xDEE6EF, "light blue 3": 0xB4C7DC, "light blue 2": 0x729FCF, "light blue 1": 0x5983B0,
    "dark blue 1": 0x3465A4, "dark blue 2": 0x355269, "dark blue 3": 0x383D3C, "dark blue 4": 0x362413,
    "light green 4": 0xDDE8CB, "light green 3": 0xAFD095, "light green 2": 0x77BC65, "light green 1": 0x3FAF46,
    "dark green 1": 0x069A2E, "dark green 2": 0x127622, "dark green 3": 0x224B12, "dark green 4": 0x2E2706,
    "light yellow 4": 0xFFFFD7, "light yellow 3": 0xFFFFA6, "light yellow 2": 0xFFFF6D, "light yellow 1": 0xFFFF38,
    "dark yellow 1": 0xE6E905, "dark yellow 2": 0xACB20C, "dark yellow 3": 0x706E0C, "dark yellow 4": 0x443205,
}
WEB_COLORS = {
    "dark red": 0x8B0000, "crimson": 0xDC143C, "maroon": 0x800000, "pink": 0xFFC0CB, "hot pink": 0xFF69B4,
    "salmon": 0xFA8072, "coral": 0xFF7F50, "dark orange": 0xFF8C00, "beige": 0xF5F5DC, "brown": 0xA52A2A,
    "olive": 0x808000, "light green": 0x90EE90, "dark green": 0x006400, "turquoise": 0x40E0D0, "cyan": 0x00FFFF,
    "sky blue": 0x87CEEB, "light blue": 0xADD8E6, "dark blue": 0x00008B, "navy": 0x000080, "violet": 0xEE82EE,
    "lavender": 0xE6E6FA, "silver": 0xC0C0C0, "light gray": 0xD3D3D3, "dark gray": 0x404040,
    "light yellow": 0xFFFFE0, "light red": 0xFF6D6D, "pure blue": 0x0000FF, "pure green": 0x00FF00,
}
_HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")
_PALETTE = None


def _norm_color_name(s):
    return re.sub(r"[\s_-]+", " ", str(s).strip().lower()).replace("grey", "gray")


def palette():
    """name (normalised) -> int, from the VM's LibreOffice standard palette file; the built-in copy otherwise."""
    global _PALETTE
    if _PALETTE is not None:
        return _PALETTE
    pal = dict(STANDARD_PALETTE)
    for d in PALETTE_DIRS:
        p = os.path.join(d, "standard.soc")
        try:
            with open(p, encoding="utf-8") as fh:
                txt = fh.read()
        except Exception:
            continue
        for name, hexv in re.findall(r'draw:name="([^"]+)"\s+draw:color="#([0-9A-Fa-f]{6})"', txt):
            pal[_norm_color_name(name)] = int(hexv, 16)
        break
    _PALETTE = pal
    return pal


def color_arg(v, name="color"):
    """'#RRGGBB', 'RRGGBB', a LibreOffice standard palette name ('Dark Red 2') or a common web name -> int."""
    if isinstance(v, bool) or not isinstance(v, str) or not v.strip():
        raise OpError("bad_argument: %s must be #RRGGBB or a colour name such as Red or Dark Red 2, got %r"
                      % (name, v))
    m = _HEX_RE.match(v.strip())
    if m:
        return int(m.group(1), 16)
    key = _norm_color_name(v)
    pal = palette()
    if key in pal:
        return pal[key]
    if key in WEB_COLORS:
        return WEB_COLORS[key]
    raise OpError("bad_argument: unknown colour %r; use #RRGGBB or a name from LibreOffice's standard palette "
                  "(for example Red, Dark Red 2, Light Blue 3, Gold)" % (v,))


def color_hex(c):
    return "#%06X" % (int(c) & 0xFFFFFF)


def color_name(c):
    c = int(c) & 0xFFFFFF
    for k, v in sorted(palette().items()):
        if v == c:
            return k
    return None


# --------------------------------------------------------------------------- document names (pure)
def clean_doc_name(name, kind=None):
    """'orders.xlsx - LibreOffice Calc' or '"orders.xlsx"' -> 'orders.xlsx'."""
    if name is None:
        return ""
    s = str(name).strip().strip('"').strip("'").strip()
    s = re.sub(r"\s+-\s+LibreOffice( (Calc|Writer|Impress|Draw))?$", "", s, flags=re.I)
    return s.strip()


def match_documents(entries, name):
    """entries: [(title, path)], name: the cleaned name. -> indexes of the matching entries, best tier only.
 Tiers: full path, file name, window title, file name without extension, title prefix."""
    n = name.lower()
    tiers = [
        lambda t, p: bool(p) and p.lower() == n,
        lambda t, p: bool(p) and os.path.basename(p).lower() == n,
        lambda t, p: t.lower() == n,
        lambda t, p: bool(p) and os.path.splitext(os.path.basename(p))[0].lower() == n,
        lambda t, p: os.path.splitext(t)[0].lower() == n,
        lambda t, p: t.lower().startswith(n),
    ]
    for test in tiers:
        hits = [i for i, (t, p) in enumerate(entries) if test(t or "", p or "")]
        if hits:
            return hits
    return []


# --------------------------------------------------------------------------- connection
class Office(object):
    """One bridge to the running soffice."""

    def __init__(self, host=HOST, port=PORT, wait_s=0.0):
        if uno is None:
            raise OpError("unavailable: " + UNO_ERR)
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
        url = "uno:socket,host=%s,port=%d;urp;StarOffice.ComponentContext" % (host, port)
        t0 = time.time()
        while True:
            try:
                self.ctx = resolver.resolve(url)
                break
            except Exception as e:
                if time.time() - t0 >= wait_s:
                    raise OpError("unavailable: cannot connect to LibreOffice at %s:%d (%s); was soffice started with "
                                  "--accept=\"socket,host=%s,port=%d;urp;\"?" % (host, port, type(e).__name__,
                                                                                 host, port))
                time.sleep(0.25)
        self.smgr = self.ctx.ServiceManager
        self.desktop = self.smgr.createInstanceWithContext("com.sun.star.frame.Desktop", self.ctx)
        self.host, self.port = host, port

    def alive(self):
        try:
            self.desktop.getComponents()
            return True
        except Exception:
            return False

    def create(self, service):
        return self.smgr.createInstanceWithContext(service, self.ctx)

    def documents(self, kind):
        service = KINDS[kind][0]
        out = []
        en = self.desktop.getComponents().createEnumeration()
        while en.hasMoreElements():
            c = en.nextElement()
            try:
                if c.supportsService(service):
                    if kind == "writer" and c.supportsService("com.sun.star.text.WebDocument"):
                        continue
                    out.append(c)
            except Exception:
                pass
        return out

    def find(self, kind, name=None):
        """The open document of this app named `name` (see clean_doc_name / match_documents)."""
        docs = self.documents(kind)
        word = KINDS[kind][1]
        if not docs:
            raise OpError("not_found: no %s is open in LibreOffice" % word)
        titles = [doc_title(d) for d in docs]
        nm = clean_doc_name(name, kind)
        if not nm:
            if len(docs) == 1:
                return docs[0]
            raise OpError("ambiguous: more than one %s is open; name the document" % word)
        hits = match_documents([(t, doc_path(d)) for t, d in zip(titles, docs)], nm)
        if len(hits) == 1:
            return docs[hits[0]]
        if len(hits) > 1:
            raise OpError("ambiguous: %r matches more than one open %s; use the full file name" % (name, word))
        shown = ", ".join("'%s'" % t for t in titles)
        raise OpError("not_found: no open %s named %r; %s" % (word, name, (
            "the open %s is %s" % (word, shown) if len(titles) == 1 else "the open %ss are %s" % (word, shown))))


_OFFICE = {}
_OLOCK = threading.RLock()


def office(args=None):
    """The cached bridge (one per host and port), reconnected when soffice restarted."""
    host, port = HOST, PORT
    wait_s = float(os.environ.get("CUW_UNO_WAIT_S", "0"))
    with _OLOCK:
        o = _OFFICE.get((host, port))
        if o is not None and o.alive():
            return o
        o = Office(host, port, wait_s)
        _OFFICE[(host, port)] = o
        return o


def doc_path(doc):
    try:
        url = doc.getURL()
        return uno.fileUrlToSystemPath(url) if url else ""
    except Exception:
        return ""


def doc_title(doc):
    try:
        return doc.getTitle()
    except Exception:
        try:
            return doc.Title
        except Exception:
            p = doc_path(doc)
            return os.path.basename(p) if p else "Untitled"


def frame_of(doc):
    return doc.getCurrentController().getFrame()


# --------------------------------------------------------------------------- undo steps and heal
def heal_doc(doc, why):
    """Undo the residue of a killed op on one document: unlock controllers (repaint), close open undo contexts
 (whatever the killed op wrote stays, as one undo step), drop action locks."""
    rep = {"document": doc_title(doc), "why": why, "unlocked_controllers": 0, "left_undo_contexts": 0,
           "removed_action_locks": 0}
    for _ in range(64):
        try:
            if not doc.hasControllersLocked():
                break
            doc.unlockControllers()
            rep["unlocked_controllers"] += 1
        except Exception:
            break
    try:
        um = doc.getUndoManager()
        for _ in range(64):
            if not um.isInContext():
                break
            um.leaveUndoContext()
            rep["left_undo_contexts"] += 1
    except Exception:
        pass
    for _ in range(64):
        try:
            if not doc.isActionLocked():
                break
            doc.removeActionLock()
            rep["removed_action_locks"] += 1
        except Exception:
            break
    return rep


def heal_app(kind, marker):
    """core.py's healer for an office app: the killed op's document is not recorded, so every open document of
 the app is checked; only what an API caller can leave open is undone (the GUI never holds an undo context)."""
    out = []
    o = office()
    for d in o.documents(kind):
        rep = heal_doc(d, "op %s did not finish" % (marker or {}).get("op"))
        if rep["unlocked_controllers"] or rep["left_undo_contexts"] or rep["removed_action_locks"]:
            out.append(rep)
    return {"documents": out, "fixed": len(out)}


class Edit(object):
    """`with Edit(doc, "write_range"):` one undo step titled "Assistant: write_range".
 batch=True also locks the controllers (one repaint at the end, for big writes)."""

    def __init__(self, doc, title, batch=False):
        self.doc, self.title, self.batch = doc, title, batch
        self._locked = False
        self._um = None

    def __enter__(self):
        try:
            self._um = self.doc.getUndoManager()
            self._um.enterUndoContext(UNDO_PREFIX + self.title)
        except Exception:
            self._um = None
        if self.batch:
            try:
                self.doc.lockControllers()
                self._locked = True
            except Exception:
                pass
        return self

    def __exit__(self, et, ev, tb):
        try:
            if self._locked:
                self.doc.unlockControllers()
        finally:
            if self._um is not None:
                self._um.leaveUndoContext()
        return False


def mark_modified(doc):
    try:
        doc.setModified(True)
    except Exception:
        pass


# --------------------------------------------------------------------------- save and export
SAVE_FILTERS = {
    "calc": {"xlsx": "Calc MS Excel 2007 XML", "ods": "calc8", "xls": "MS Excel 97", "csv": "Text - txt - csv (StarCalc)",
             "pdf": "calc_pdf_Export", "html": "HTML (StarCalc)"},
    "writer": {"docx": "MS Word 2007 XML", "odt": "writer8", "doc": "MS Word 97", "rtf": "Rich Text Format",
               "txt": "Text (encoded)", "pdf": "writer_pdf_Export", "html": "HTML (StarWriter)"},
    "impress": {"pptx": "Impress MS PowerPoint 2007 XML", "odp": "impress8", "ppt": "MS PowerPoint 97",
                "pdf": "impress_pdf_Export", "png": "impress_png_Export", "jpg": "impress_jpg_Export"},
}
# formats that are written as a copy (File > Export): the open document keeps its own file and format
EXPORT_ONLY = {"pdf", "png", "jpg", "html", "csv", "txt"}
# CSV as LibreOffice's Text CSV dialog defaults: comma, double quote, UTF-8, from line 1, save cell content as shown
CSV_OPTIONS = "44,34,76,1,,0,false,true,true,false,false"


def save_target(doc_file, save_as, fmt, kind):
    """Pure: work out (path, format) for a save. save_as may be a full path, a file name (same folder as the
 document) or empty (the document's own file). fmt defaults to the extension of the target."""
    fmts = SAVE_FILTERS[kind]
    if fmt:
        fmt = str(fmt).strip().lower().lstrip(".")
        if fmt not in fmts:
            raise OpError("bad_argument: format must be one of %s, got %r" % (", ".join(sorted(fmts)), fmt))
    if save_as:
        p = os.path.expanduser(str(save_as).strip())
        if not os.path.isabs(p):
            if not doc_file:
                raise OpError("bad_argument: the document was never saved; give save_as as a full path such as "
                              "/home/user/Documents/report.%s" % (fmt or sorted(fmts)[0]))
            p = os.path.join(os.path.dirname(doc_file), p)
        ext = os.path.splitext(p)[1].lower().lstrip(".")
        if not fmt:
            if ext not in fmts:
                raise OpError("bad_argument: cannot tell the format of %r; give format (one of %s)" % (
                    save_as, ", ".join(sorted(fmts))))
            fmt = ext
        elif ext != fmt:
            p = p + "." + fmt if not ext else os.path.splitext(p)[0] + "." + fmt
        return p, fmt
    if not doc_file:
        raise OpError("bad_argument: the document was never saved; give save_as as a full path")
    ext = os.path.splitext(doc_file)[1].lower().lstrip(".")
    if not fmt:
        if ext not in fmts:
            raise OpError("bad_argument: the document's own format %r cannot be written; give format" % ext)
        return doc_file, ext
    if fmt == ext:
        return doc_file, fmt
    # format given without a name: same folder and name, new extension (like Export with the suggested name)
    return os.path.splitext(doc_file)[0] + "." + fmt, fmt


def save_document(doc, kind, save_as=None, fmt=None, filter_data=None, filter_options=None):
    """Save or export. Returns a receipt dict. In place with the document's own filter -> store (the API path
 never shows the Keep Current Format dialog); another name or format -> storeAsURL (Save As: the window now
 shows the new file) except export-only formats -> storeToURL (a copy; the window keeps its file)."""
    path0 = doc_path(doc)
    path, fmt = save_target(path0, save_as, fmt, kind)
    filt = SAVE_FILTERS[kind][fmt]
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        raise OpError("not_found: folder %s does not exist" % d)
    url = uno.systemPathToFileUrl(path)
    cur_filter = {p.Name: p.Value for p in doc.getArgs()}.get("FilterName")
    args = [pv("FilterName", filt), pv("Overwrite", True)]
    if fmt == "csv" or filter_options:
        args.append(pv("FilterOptions", filter_options or CSV_OPTIONS))
    if filter_data:
        args.append(pv("FilterData", uno.Any("[]com.sun.star.beans.PropertyValue",
                                             tuple(pv(k, v) for k, v in filter_data.items()))))
    if path == path0 and cur_filter == filt:
        doc.store()
        how = "saved"
    elif fmt in EXPORT_ONLY:
        doc.storeToURL(url, tuple(args))
        how = "exported"
    else:
        doc.storeAsURL(url, tuple(args))
        how = "saved as"
    size = os.path.getsize(path) if os.path.exists(path) else None
    return {"summary": "%s %s (%s)." % (how.capitalize(), path, fmt), "path": path, "format": fmt,
            "how": how, "bytes": size}


# --------------------------------------------------------------------------- screen geometry
def a11y_find(ctx, pred, stop_at_match=True, max_depth=12, max_children=400, skip=None):
    """Breadth-first search of an accessibility tree from ctx (an XAccessibleContext)."""
    out = []
    queue = [(ctx, 0)]
    while queue:
        c, depth = queue.pop(0)
        try:
            if pred(c):
                out.append(c)
                if stop_at_match:
                    continue
            n = c.getAccessibleChildCount()
            if depth >= max_depth or n > max_children or (skip and skip(c)):
                continue
            for i in range(n):
                queue.append((c.getAccessibleChild(i).getAccessibleContext(), depth + 1))
        except Exception:
            continue
    return out


def rect_of(ctx):
    p, s = ctx.getLocationOnScreen(), ctx.getSize()
    return [int(p.X), int(p.Y), int(s.Width), int(s.Height)]


def window_rect(doc):
    """Screen rect of the document's component window (the editing area with rulers, without menus)."""
    try:
        return rect_of(frame_of(doc).getComponentWindow().getAccessibleContext())
    except Exception:
        return None


def active_window_title():
    """Title of the X window in front (xdotool), or None."""
    try:
        out = subprocess.run(["xdotool", "getactivewindow", "getwindowname"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True, timeout=2,
                             env=dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0")))
        return out.stdout.strip() or None
    except Exception:
        return None


def window_state(doc, kind):
    """Whether the document's window is shown and in front, for locate."""
    st = {"window_title": doc_title(doc) + KINDS[kind][2], "window_shown": None, "front": None}
    try:
        cw = frame_of(doc).getContainerWindow()
        st["window_shown"] = bool(cw.isVisible())
    except Exception:
        pass
    t = active_window_title()
    if t is not None:
        st["front"] = t == st["window_title"]
    return st


def clip_rect(r, area):
    """Intersection of two [x, y, w, h] rects, or None."""
    x0, y0 = max(r[0], area[0]), max(r[1], area[1])
    x1, y1 = min(r[0] + r[2], area[0] + area[2]), min(r[1] + r[3], area[1] + area[3])
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return [x0, y0, x1 - x0, y1 - y0]


def locate_result(rect, area, what, state, aim=(0.5, 0.25)):
    """The common shape of every <app>.locate reply: rect (full), visible_rect (clipped to the editing area),
 center and an aim point for the pointer (OSWorld draws the cursor bitmap from its top-left, so 25% down)."""
    out = {"summary": "", "what": what, "rect": [int(round(v)) for v in rect] if rect else None,
           "visible": False, "visible_rect": None, "center": None, "aim": None}
    out.update(state or {})
    if not rect:
        out["summary"] = "not_visible: %s is not on screen." % what
        out["reason"] = "off_screen"
        return out
    vis = clip_rect(out["rect"], area) if area else out["rect"]
    if state and state.get("window_shown") is False:
        out["summary"] = "not_visible: the window is not shown."
        out["reason"] = "window_hidden"
        return out
    if not vis:
        out["summary"] = "not_visible: %s is off screen." % what
        out["reason"] = "off_screen"
        return out
    out.update({"visible": True, "visible_rect": vis, "fully_visible": vis == out["rect"],
                "center": [vis[0] + vis[2] // 2, vis[1] + vis[3] // 2],
                "aim": [int(round(vis[0] + aim[0] * vis[2])), int(round(vis[1] + aim[1] * vis[3]))]})
    out["summary"] = "%s at %s%s." % (what, vis, "" if out["fully_visible"] else " (partly off screen)")
    return out


def _role(name):
    return uno.getConstantByName("com.sun.star.accessibility.AccessibleRole." + name)


def _bar_label_rects(root, win_w, title):
    """Message bars whose texts the accessibility tree shows (LibreOffice's own widgets, as on a bare X server): for
 each label, the innermost panel around it that spans at least half the window and is at most 120 px high."""
    labels, panel = set([_role("LABEL")]), _role("PANEL")
    try:
        labels.add(_role("STATIC"))  # LibreOffice 7.3 gives the bar's texts this role (86)
    except Exception:
        pass
    skip = set(_role(r) for r in ("MENU_BAR", "MENU", "TOOL_BAR", "STATUS_BAR", "TABLE", "DOCUMENT_SPREADSHEET",
                                  "DOCUMENT_TEXT", "DOCUMENT_PRESENTATION", "DOCUMENT"))
    found = []

    def walk(c, path, depth):
        try:
            role = c.getAccessibleRole()
            if role in skip or depth > 14:
                return
            if role in labels:
                txt = str(c.getAccessibleName() or "")
                if title is None or txt.strip().lower() == str(title).strip().lower():
                    for anc in reversed(path):
                        r = rect_of(anc)
                        if anc.getAccessibleRole() == panel and r[2] >= win_w // 2 and 0 < r[3] <= 120:
                            if r not in found:
                                found.append(r)
                            break
                return
            n = c.getAccessibleChildCount()
            for i in range(min(n, 200)):
                walk(c.getAccessibleChild(i).getAccessibleContext(), path + [c], depth + 1)
        except Exception:
            return
    walk(root, [], 0)
    return found


def _bar_stack_rects(root, win_w):
    """Message bars by their shape, for when the bars' texts are not in the accessibility tree (the gtk3 window of
 the OSWorld VM: each bar is a panel holding one filler, 20 to 60 px high and as wide as the document area). The
 bars are the children of the one panel stacked exactly from them, above the document, top to bottom."""
    panel = _role("PANEL")
    skip = set(_role(r) for r in ("MENU_BAR", "MENU", "TOOL_BAR", "STATUS_BAR", "TABLE", "SCROLL_PANE",
                                  "DOCUMENT_SPREADSHEET", "DOCUMENT_TEXT", "DOCUMENT_PRESENTATION", "DOCUMENT"))
    found = []

    def is_bar(c):
        r = rect_of(c)
        return (c.getAccessibleRole() == panel and r[2] >= win_w // 2 and 20 <= r[3] <= 60
                and 1 <= c.getAccessibleChildCount() <= 3)

    def walk(c, depth):
        try:
            role = c.getAccessibleRole()
            if role in skip or depth > 8 or found:
                return
            n = c.getAccessibleChildCount()
            if role == panel and 1 <= n <= 12:
                kids = [c.getAccessibleChild(i).getAccessibleContext() for i in range(n)]
                if all(is_bar(k) for k in kids):
                    rs = [rect_of(k) for k in kids]
                    box = rect_of(c)
                    if abs(sum(r[3] for r in rs) - box[3]) <= 4 and all(r[0] == box[0] for r in rs):
                        found.extend(sorted(rs, key=lambda r: r[1]))
                        return
            for i in range(min(n, 200)):
                walk(c.getAccessibleChild(i).getAccessibleContext(), depth + 1)
        except Exception:
            return
    walk(root, 0)
    return found


def infobar_rects(doc, title=None):
    """Screen rects of the document's message bars (LibreOffice infobars, such as the one src/vm/notify.py puts up)
 and how they were found: ("a11y_text", rects) when the bars' texts are readable (title: only the bar whose label
 shows that text), else ("a11y_shape", rects) by their shape, top to bottom, where a title cannot be checked."""
    root = frame_of(doc).getContainerWindow().getAccessibleContext()
    win_w = rect_of(root)[2] or 1
    rects = _bar_label_rects(root, win_w, title)
    if rects:
        return "a11y_text", rects
    if title is not None and _bar_label_rects(root, win_w, None):
        return "a11y_text", []  # the texts are readable and none is that title
    return "a11y_shape", _bar_stack_rects(root, win_w)


def locate_infobar(doc, kind, anchor):
    """locate({infobar: true}), {infobar: "last"} or {infobar: "<title>"}: the document's message bars, for the
 user's frames to mask an app pop-up. true: the box around all bars. last: the bottom bar, the one added last
 (notify.py appends its bar after any other). A title: the bar whose label shows it; where the texts cannot be
 read (gtk3), the bottom bar, and the reply says matched_by position."""
    title = anchor.get("infobar")
    sel = "all"
    if title is True or str(title).strip().lower() in ("true", "1", "yes", "all"):
        title = None
    elif str(title).strip().lower() in ("last", "newest", "bottom"):
        title, sel = None, "last"
    else:
        title, sel = str(title), "title"
    state = window_state(doc, kind)
    how, rects = infobar_rects(doc, title)
    what = {"all": "the message bar", "last": "the newest message bar"}.get(sel) or \
        "the message bar %r" % clip(title, 40)
    matched_by = "text" if how == "a11y_text" else "position"
    if rects and sel in ("last", "title") and how == "a11y_shape":
        rects = rects[-1:]
    if rects and sel == "last" and how == "a11y_text":
        rects = sorted(rects, key=lambda r: r[1])[-1:]
    if not rects:
        return dict(locate_result(None, None, what, state), reason="not_shown",
                    summary="not_visible: %s is not shown." % what)
    pad = 3  # the bar's border is drawn just outside its content panel
    x0 = max(0, min(r[0] for r in rects) - pad)
    y0 = max(0, min(r[1] for r in rects) - pad)
    x1 = max(r[0] + r[2] for r in rects) + pad
    y1 = max(r[1] + r[3] for r in rects) + pad
    out = locate_result([x0, y0, x1 - x0, y1 - y0], None, what, state, aim=(0.5, 0.5))
    out.update({"method": how, "bars": len(rects)})
    if sel == "title":
        out["matched_by"] = matched_by
    return out


# LibreOffice 7.3 under GNOME (gtk3) keeps a window's screen origin stale until the pointer first moves over it: a
# window that was not in front at setup, or that opened later, reports every rectangle shifted by the height of its
# native menu bar (measured on the cuw VM: 25 px; LibreOffice believes origin = the X client origin, and corrects it
# to the client origin plus the menu bar at the first motion). locate must not move the pointer, so it compares what
# LibreOffice believes with X's own geometry and shifts its reply.
NATIVE_MENUBAR_PX = int(os.environ.get("CUW_LO_MENUBAR_PX", "25"))


def _x_client_origin(title):
    """Absolute screen origin of the X window titled exactly `title` (xdotool, xwininfo), or None."""
    env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
    try:
        ids = subprocess.run(["xdotool", "search", "--name", "^%s$" % re.escape(title)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True, timeout=3, env=env).stdout.split()
        if len(ids) != 1:
            return None
        out = subprocess.run(["xwininfo", "-id", ids[0]], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, timeout=3, env=env).stdout
    except Exception:
        return None
    mx = re.search(r"Absolute upper-left X:\s*(-?\d+)", out or "")
    my = re.search(r"Absolute upper-left Y:\s*(-?\d+)", out or "")
    return (int(mx.group(1)), int(my.group(1))) if mx and my else None


def origin_fix(doc, kind):
    """(dx, dy) to add to the rectangles LibreOffice reports for this document's window, (0, 0) when they are right
 or when it cannot tell. Only a window whose menu bar is native (in the accessibility tree with no height) can be
 stale; LibreOffice's own menu bar (a bare X server) is part of the window and needs nothing."""
    try:
        cw = frame_of(doc).getContainerWindow()
        ps = cw.getPosSize()
        root = cw.getAccessibleContext()
        native = False
        for i in range(min(root.getAccessibleChildCount(), 20)):
            c = root.getAccessibleChild(i).getAccessibleContext()
            if c.getAccessibleRole() == _role("MENU_BAR"):
                native = c.getSize().Height == 0
                break
        if not native:
            return 0, 0
        xo = _x_client_origin(doc_title(doc) + KINDS[kind][2])
        if xo is None:
            return 0, 0
        want_x, want_y = xo[0], xo[1] + NATIVE_MENUBAR_PX
        dx, dy = want_x - ps.X, want_y - ps.Y
        if (dx, dy) in ((0, 0), (0, NATIVE_MENUBAR_PX)):
            return dx, dy
        return 0, 0  # any other difference is not the known stale origin: leave the reply as it is
    except Exception:
        return 0, 0


def shift_reply(reply, dx, dy):
    """Move every screen point of a locate reply by (dx, dy)."""
    if not isinstance(reply, dict) or (dx, dy) == (0, 0):
        return reply
    out = dict(reply)
    for k in ("rect", "visible_rect"):
        if out.get(k):
            out[k] = [out[k][0] + dx, out[k][1] + dy] + list(out[k][2:])
    for k in ("center", "aim"):
        if out.get(k):
            out[k] = [out[k][0] + dx, out[k][1] + dy]
    if out.get("visible") and out.get("visible_rect"):
        out["summary"] = re.sub(r"at \[[^\]]*\]", "at %s" % out["visible_rect"], out.get("summary") or "", count=1)
    out["origin_fix"] = [dx, dy]
    return out


def cover_check(reply):
    """A located target under another window is not visible: the user could not point at it. The top window at the
 aim point must be the document's own (its title). Best effort, through os_desktop's window list (wmctrl,
 xprop, xwininfo); without them the reply is unchanged."""
    if not isinstance(reply, dict) or not reply.get("visible") or not reply.get("aim") \
            or not reply.get("window_title"):
        return reply
    try:
        try:
            from . import os_desktop
        except ImportError:
            import os_desktop
        top = os_desktop.top_window_at(*reply["aim"])
    except Exception:
        return reply
    if top is None or top.get("title") == reply["window_title"]:
        return reply
    out = dict(reply)
    out.update({"visible": False, "reason": "covered", "covered_by": top.get("title"),
                "summary": "not_visible: %s is covered by the window %r." % (reply.get("what", "the target"),
                                                                          top.get("title"))})
    return out


# --------------------------------------------------------------------------- ping and stand-alone dispatcher
def lo_version(o):
    try:
        cp = o.create("com.sun.star.configuration.ConfigurationProvider")
        ca = cp.createInstanceWithArguments("com.sun.star.configuration.ConfigurationAccess",
                                            (pv("nodepath", "/org.openoffice.Setup/Product"),))
        return "%s %s" % (ca.getByName("ooName"), ca.getByName("ooSetupVersionAboutBox"))
    except Exception:
        return None


def ping(kind, args):
    o = office(args)
    docs = o.documents(kind)
    return {"summary": "Connected to %s; %d %s(s) open." % (lo_version(o), len(docs), KINDS[kind][1]),
            "lo_version": lo_version(o), "documents": [doc_title(d) for d in docs], "office_uno": VERSION,
            "python": sys.version.split()[0]}


def file_facts(doc):
    """File > Properties, General: the file's full path and folder, type, size on disk and unsaved changes."""
    path = doc_path(doc)
    if not path:
        where = "not saved to a file yet"
    else:
        ext = os.path.splitext(path)[1].lstrip(".").lower() or "no extension"
        where = "file %s, in the folder %s; type %s" % (path, os.path.dirname(path), ext)
        try:
            where += "; %d bytes on disk" % os.path.getsize(path)
        except OSError:
            where += "; not on disk"
    return where + ("; unsaved changes" if doc.isModified() else "; no unsaved changes")


def properties_reply(kind, a, stats):
    """The <app>.properties reply: File > Properties of each open document of this app (or the one named in
 `document`), plus stats(doc) -> text. Reads only."""
    o = office(a)
    word = KINDS[kind][1]
    name = a.get("document")
    docs = [o.find(kind, name)] if name not in (None, "") else o.documents(kind)
    if not docs:
        return {"summary": "No %s is open in LibreOffice." % word}
    rows = []
    for d in docs:
        try:
            extra = stats(d)
        except Exception:
            extra = ""
        rows.append("%s: %s%s" % (doc_title(d), file_facts(d), ("; " + extra) if extra else ""))
    return {"summary": "%s properties. %s." % (word[0].upper() + word[1:], " | ".join(rows))}


def register_ops(dispatcher, app, ops, specs):
    """Register an app's ops with core.py's dispatcher. specs: verb -> (class, required args, optional args,
 internal). Each op function takes the arguments only; the wrapper drops core's context."""
    for verb, (cls, req, opt, internal) in specs.items():
        fn = ops[verb]

        def wrapped(a, ctx, _fn=fn, _verb=verb):
            if _verb == "locate":  # every app: the message bar anchor, a stale window origin, a covered target
                anc = a.get("anchor")
                D = office(a).find(app, a.get("document"))
                if isinstance(anc, dict) and anc.get("infobar") not in (None, False, ""):
                    out = locate_infobar(D, app, anc)
                else:
                    out = _fn(a)
                return cover_check(shift_reply(out, *origin_fix(D, app)))
            return _fn(a)
        wrapped.__doc__ = fn.__doc__
        wrapped.__name__ = wrapped.__qualname__ = "%s_%s" % (app, verb)
        wrapped.__module__ = fn.__module__
        dispatcher.op("%s.%s" % (app, verb), cls, args=req, optional=opt, internal=internal)(wrapped)
    dispatcher.healer(app)(lambda marker, _app=app: heal_app(_app, marker))
    return dispatcher
