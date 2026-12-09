# the small markup of the intranet's wiki and news (headings, bullets, tables, bold, links) to HTML
"""Turn the wiki's plain-text markup into HTML.

Plain words: wiki pages and announcements are stored as plain text with a few marks ("## " for a heading, "- " for a
bullet, "| a | b |" for a table row, **bold**, [text](/address) for a link); this turns them into safe HTML and lists
the headings for the page's table of contents.
"""
import html
import re

_LINK = re.compile(r"\[([^\]]+)\]\((/[^)\s]*|https?://[^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def inline(text, terms=None):
    s = html.escape(text, quote=True)
    s = _BOLD.sub(r"<strong>\1</strong>", s)
    s = _LINK.sub(lambda m: '<a href="%s">%s</a>' % (m.group(2), m.group(1)), s)
    if terms:
        for t in terms:
            if len(t) < 2:
                continue
            s = re.sub(r"(?i)(?<![\w<])(%s)(?![^<]*>)" % re.escape(html.escape(t)), r"<mark>\1</mark>", s)
    return s


def render(text, terms=None):
    """(html, toc) where toc is [(anchor, heading)]."""
    out, toc = [], []
    lines = (text or "").replace("\r\n", "\n").split("\n")
    i = 0
    para = []

    def flush():
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para), terms))
            del para[:]

    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip():
            flush()
            i += 1
            continue
        if ln.startswith("## "):
            flush()
            h = ln[3:].strip()
            a = slugify(h)
            toc.append((a, h))
            out.append('<h2 id="%s">%s</h2>' % (a, inline(h, terms)))
            i += 1
            continue
        if ln.startswith("- "):
            flush()
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append("<li>%s</li>" % inline(lines[i][2:].strip(), terms))
                i += 1
            out.append("<ul>%s</ul>" % "".join(items))
            continue
        if ln.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append(cells)
                i += 1
            head = "".join("<th>%s</th>" % inline(c, terms) for c in rows[0])
            body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c, terms) for c in r) for r in rows[1:])
            out.append('<div class="table-wrap"><table class="doc-table"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>'
                       % (head, body))
            continue
        para.append(ln.strip())
        i += 1
    flush()
    return "\n".join(out), toc


def plain(text):
    """The text without marks, for search snippets."""
    s = _LINK.sub(lambda m: m.group(1), text or "")
    s = _BOLD.sub(r"\1", s)
    s = re.sub(r"^## ", "", s, flags=re.M)
    s = re.sub(r"^- ", "", s, flags=re.M)
    s = s.replace("|", " ")
    return re.sub(r"\s+", " ", s).strip()


def snippet(text, terms, width=200):
    p = plain(text)
    low = p.lower()
    pos = -1
    for t in terms:
        k = low.find(t.lower())
        if k >= 0 and (pos < 0 or k < pos):
            pos = k
    if pos < 0:
        s = p[:width]
        return inline(s + ("..." if len(p) > width else ""), terms)
    a = max(0, pos - width // 3)
    b = min(len(p), a + width)
    s = ("..." if a > 0 else "") + p[a:b] + ("..." if b < len(p) else "")
    return inline(s, terms)
