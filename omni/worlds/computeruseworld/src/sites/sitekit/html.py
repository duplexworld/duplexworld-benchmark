# sitekit HTML helpers: escaping, labelled form fields, pagination, money and dates
"""Small HTML builders the sites share.

Plain words: every field gets a visible label tied to it (so the assistant's browser tool can find it by name), every
list gets the same pager, and money and dates are written the same way everywhere.
"""
import csv as _csv
import datetime as _dt
import html as _html
import io as _io
from urllib.parse import urlencode

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def esc(s):
    return _html.escape("" if s is None else str(s), quote=True)


def attrs(**kw):
    out = []
    for k, v in kw.items():
        k = k.rstrip("_").replace("_", "-")
        if v is None or v is False:
            continue
        if v is True:
            out.append(" %s" % k)
        else:
            out.append(' %s="%s"' % (k, esc(v)))
    return "".join(out)


# money and dates
def money(cents, symbol="$"):
    if cents is None:
        return ""
    neg = cents < 0
    c = abs(int(round(cents)))
    s = "%s%s.%02d" % (symbol, "{:,}".format(c // 100), c % 100)
    return "(%s)" % s if neg else s


def money_short(cents):
    v = (cents or 0) / 100.0
    if abs(v) >= 1000000:
        return "$%.1fM" % (v / 1000000.0)
    if abs(v) >= 10000:
        return "$%dk" % round(v / 1000.0)
    if abs(v) >= 1000:
        return "$%.1fk" % (v / 1000.0)
    return "$%d" % round(v)


def parse_money(text):
    """'1,234.50' or '$1234.5' into cents; None when it is not a number."""
    t = (text or "").replace(",", "").replace("$", "").strip()
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return int(round(v * 100))


def to_date(v):
    if v is None or v == "":
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    return _dt.date.fromisoformat(str(v)[:10])


def fdate(v):
    d = to_date(v)
    if not d:
        return ""
    return "%s %d, %d" % (MONTHS[d.month - 1], d.day, d.year)


def fdatetime(v):
    if not v:
        return ""
    t = _dt.datetime.fromisoformat(str(v))
    h = t.hour % 12 or 12
    return "%s, %d:%02d %s" % (fdate(t), h, t.minute, "AM" if t.hour < 12 else "PM")


def ftime(v):
    if not v:
        return ""
    t = _dt.datetime.fromisoformat(str(v))
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def parse_date(text):
    """ISO (what a date input sends) or US (10/19/2026); None when it is not a date."""
    t = (text or "").strip()
    if not t:
        return None
    try:
        return _dt.date.fromisoformat(t)
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return _dt.datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def plural(n, word, many=None):
    return "%s %s" % ("{:,}".format(n), word if n == 1 else (many or word + "s"))


# form fields (each with a visible label tied by id)
def _fid(name, fid):
    return fid or ("f_" + name.replace("[", "_").replace("]", ""))


def field(label, name, value="", type_="text", required=False, error=None, hint=None, fid=None, cls="", **extra):
    i = _fid(name, fid)
    req = ' <span class="req" aria-hidden="true">*</span>' if required else ""
    err = '<div class="field-error" id="%s_err">%s</div>' % (i, esc(error)) if error else ""
    hnt = '<div class="hint">%s</div>' % esc(hint) if hint else ""
    inp = "<input%s>" % attrs(type=type_, id=i, name=name, value=value if value is not None else "", required=required,
                              aria_invalid="true" if error else None, **extra)
    return '<div class="field %s%s"><label for="%s">%s%s</label>%s%s%s</div>' % (
        cls, " has-error" if error else "", i, esc(label), req, inp, hnt, err)


def textarea(label, name, value="", required=False, error=None, hint=None, rows=4, fid=None, cls="", **extra):
    i = _fid(name, fid)
    req = ' <span class="req" aria-hidden="true">*</span>' if required else ""
    err = '<div class="field-error">%s</div>' % esc(error) if error else ""
    hnt = '<div class="hint">%s</div>' % esc(hint) if hint else ""
    return '<div class="field %s%s"><label for="%s">%s%s</label><textarea%s>%s</textarea>%s%s</div>' % (
        cls, " has-error" if error else "", i, esc(label), req,
        attrs(id=i, name=name, rows=rows, required=required, **extra), esc(value), hnt, err)


def select(label, name, options, value="", required=False, error=None, hint=None, fid=None, cls="", blank=None, **extra):
    """options: [(value, text)] or [text]."""
    i = _fid(name, fid)
    req = ' <span class="req" aria-hidden="true">*</span>' if required else ""
    err = '<div class="field-error">%s</div>' % esc(error) if error else ""
    hnt = '<div class="hint">%s</div>' % esc(hint) if hint else ""
    return '<div class="field %s%s"><label for="%s">%s%s</label>%s%s%s</div>' % (
        cls, " has-error" if error else "", i, esc(label), req,
        select_only(name, options, value, fid=i, blank=blank, required=required, **extra), hnt, err)


def select_only(name, options, value="", fid=None, blank=None, **extra):
    opts = []
    if blank is not None:
        opts.append('<option value="">%s</option>' % esc(blank))
    for o in options:
        v, t = (o if isinstance(o, (tuple, list)) else (o, o))
        opts.append('<option value="%s"%s>%s</option>' % (esc(v), " selected" if str(v) == str(value) else "", esc(t)))
    return "<select%s>%s</select>" % (attrs(id=fid, name=name, **extra), "".join(opts))


def checkbox(label, name, checked=False, value="1", fid=None, hint=None):
    i = _fid(name, fid)
    hnt = '<div class="hint">%s</div>' % esc(hint) if hint else ""
    return '<div class="check"><input type="checkbox" id="%s" name="%s" value="%s"%s> <label for="%s">%s</label>%s</div>' % (
        i, esc(name), esc(value), " checked" if checked else "", i, esc(label), hnt)


def radios(legend, name, options, value="", hint=None):
    out = ['<fieldset class="radios"><legend>%s</legend>' % esc(legend)]
    for n, o in enumerate(options):
        v, t = o[0], o[1]
        sub = o[2] if len(o) > 2 else ""
        i = "r_%s_%d" % (name, n)
        out.append('<div class="radio"><input type="radio" id="%s" name="%s" value="%s"%s> <label for="%s">%s%s</label></div>' % (
            i, esc(name), esc(v), " checked" if str(v) == str(value) else "", i, esc(t),
            (' <span class="muted">%s</span>' % esc(sub)) if sub else ""))
    if hint:
        out.append('<div class="hint">%s</div>' % esc(hint))
    out.append("</fieldset>")
    return "".join(out)


# lists
def pager(req, page, pages, total, per_page, noun="results"):
    if total == 0:
        return ""
    first = (page - 1) * per_page + 1
    last = min(total, page * per_page)
    info = '<div class="pager-info">Showing %s to %s of %s %s</div>' % (
        "{:,}".format(first), "{:,}".format(last), "{:,}".format(total), esc(noun))
    if pages <= 1:
        return '<nav class="pager" aria-label="Pages">%s</nav>' % info
    links = []
    if page > 1:
        links.append('<a class="pg prev" href="%s" rel="prev">Previous</a>' % esc(req.url_with(page=page - 1)))
    else:
        links.append('<span class="pg prev disabled">Previous</span>')
    shown = sorted({1, pages, page - 2, page - 1, page, page + 1, page + 2})
    prev = 0
    for p in shown:
        if p < 1 or p > pages:
            continue
        if p - prev > 1:
            links.append('<span class="pg gap">...</span>')
        if p == page:
            links.append('<span class="pg current" aria-current="page">%d</span>' % p)
        else:
            links.append('<a class="pg" href="%s" aria-label="Page %d">%d</a>' % (esc(req.url_with(page=p)), p, p))
        prev = p
    if page < pages:
        links.append('<a class="pg next" href="%s" rel="next">Next</a>' % esc(req.url_with(page=page + 1)))
    else:
        links.append('<span class="pg next disabled">Next</span>')
    return '<nav class="pager" aria-label="Pages">%s<div class="pg-links">%s</div></nav>' % (info, "".join(links))


def paginate(total, page, per_page):
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    return page, pages, (page - 1) * per_page


def sort_link(req, key, label, current, default_dir="asc"):
    """A column header that sorts by `key`; clicking again flips the direction."""
    cur_key, _, cur_dir = (current or "").partition(":")
    if cur_key == key:
        nd = "desc" if cur_dir != "desc" else "asc"
        arrow = ' <span class="sort-ind" aria-hidden="true">%s</span>' % ("&#9650;" if cur_dir != "desc" else "&#9660;")
    else:
        nd, arrow = default_dir, ""
    return '<a class="sort" href="%s">%s%s</a>' % (esc(req.url_with(sort="%s:%s" % (key, nd), page=None)), esc(label), arrow)


def qs(**kw):
    return urlencode({k: v for k, v in kw.items() if v not in (None, "")})


def initials(name):
    parts = [p for p in (name or "").replace("&", " ").split() if p[:1].isalpha()]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def csv_bytes(header, rows):
    """A CSV file (UTF-8 with a byte order mark, so spreadsheet apps read accents right) from a header and rows."""
    buf = _io.StringIO()
    w = _csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def stars(rating):
    """A rating as five stars drawn in text, with the number in the title."""
    n = int(round(rating or 0))
    return '<span class="stars" title="%.1f out of 5">%s%s</span>' % (rating or 0, "&#9733;" * n, "&#9734;" * (5 - n))
