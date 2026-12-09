# sitekit PDF writer: text, lines, boxes, polygons, tables and page breaks with the base-14 fonts
"""A small PDF writer, standard library only.

Plain words: invoices, quotes and spec sheets are generated as real PDF files (text you can select and that
pdfplumber or pdftotext can read), with Helvetica in regular and bold, lines, filled boxes and simple shapes for the
logo. Coordinates are points from the top-left corner of a US Letter page (612 x 792), which is easier to lay out
than PDF's bottom-left origin.
"""
import zlib

_HELV = {32: 278, 33: 278, 34: 355, 35: 556, 36: 556, 37: 889, 38: 667, 39: 191, 40: 333, 41: 333, 42: 389, 43: 584,
         44: 278, 45: 333, 46: 278, 47: 278, 58: 278, 59: 278, 60: 584, 61: 584, 62: 584, 63: 556, 64: 1015,
         65: 667, 66: 667, 67: 722, 68: 722, 69: 667, 70: 611, 71: 778, 72: 722, 73: 278, 74: 500, 75: 667, 76: 556,
         77: 833, 78: 722, 79: 778, 80: 667, 81: 778, 82: 722, 83: 667, 84: 611, 85: 722, 86: 667, 87: 944, 88: 667,
         89: 667, 90: 611, 91: 278, 92: 278, 93: 278, 94: 469, 95: 556, 96: 333, 97: 556, 98: 556, 99: 500,
         100: 556, 101: 556, 102: 278, 103: 556, 104: 556, 105: 222, 106: 222, 107: 500, 108: 222, 109: 833,
         110: 556, 111: 556, 112: 556, 113: 556, 114: 333, 115: 500, 116: 278, 117: 556, 118: 500, 119: 722,
         120: 500, 121: 500, 122: 500, 123: 334, 124: 260, 125: 334, 126: 584}
_HELVB = {32: 278, 33: 333, 34: 474, 35: 556, 36: 556, 37: 889, 38: 722, 39: 238, 40: 333, 41: 333, 42: 389, 43: 584,
          44: 278, 45: 333, 46: 278, 47: 278, 58: 333, 59: 333, 60: 584, 61: 584, 62: 584, 63: 611, 64: 975,
          65: 722, 66: 722, 67: 722, 68: 722, 69: 667, 70: 611, 71: 778, 72: 722, 73: 278, 74: 556, 75: 722,
          76: 611, 77: 833, 78: 722, 79: 778, 80: 667, 81: 778, 82: 722, 83: 667, 84: 611, 85: 722, 86: 667,
          87: 944, 88: 667, 89: 667, 90: 611, 91: 333, 92: 278, 93: 333, 94: 584, 95: 556, 96: 333, 97: 556,
          98: 611, 99: 556, 100: 611, 101: 556, 102: 333, 103: 611, 104: 611, 105: 278, 106: 278, 107: 556,
          108: 278, 109: 889, 110: 611, 111: 611, 112: 611, 113: 611, 114: 389, 115: 556, 116: 333, 117: 611,
          118: 556, 119: 778, 120: 556, 121: 556, 122: 500, 123: 389, 124: 280, 125: 389, 126: 584}
for _c in range(48, 58):
    _HELV[_c] = 556
    _HELVB[_c] = 556
FONTS = {"F1": ("Helvetica", _HELV), "F2": ("Helvetica-Bold", _HELVB), "F3": ("Helvetica-Oblique", _HELV)}
_REPL = {"‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", " ": " ", "•": "*"}


def _clean(s):
    out = []
    for ch in str(s):
        ch = _REPL.get(ch, ch)
        o = ord(ch)
        if o < 32:
            ch = " "
        elif o > 255:
            ch = "?"
        out.append(ch)
    return "".join(out)


def text_width(s, size, font="F1"):
    w = FONTS[font][1]
    return sum(w.get(ord(c), 556) for c in _clean(s)) * size / 1000.0


def wrap(s, width, size, font="F1"):
    """Words of `s` into lines no wider than `width` points."""
    lines = []
    for para in str(s).split("\n"):
        cur = ""
        for word in para.split():
            cand = (cur + " " + word).strip()
            if text_width(cand, size, font) <= width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def _pdfstr(s):
    b = _clean(s).encode("latin-1", "replace")
    return "(" + b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").decode("latin-1") + ")"


def _rgb(c):
    if isinstance(c, str):
        c = c.lstrip("#")
        c = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    return "%.3f %.3f %.3f" % (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0)


class PDF:
    def __init__(self, title="", author="", subject="", width=612, height=792):
        self.title, self.author, self.subject = title, author, subject
        self.W, self.H = width, height
        self.pages = []
        self.cur = None
        self.new_page()

    def new_page(self):
        self.cur = []
        self.pages.append(self.cur)
        return self

    # drawing (y from the top)
    def text(self, x, y, s, size=10, font="F1", color="#1b2430", align="left"):
        s = _clean(s)
        if align != "left":
            w = text_width(s, size, font)
            x = x - w if align == "right" else x - w / 2.0
        self.cur.append("BT /%s %.2f Tf %s rg %.2f %.2f Td %s Tj ET" % (font, size, _rgb(color), x, self.H - y, _pdfstr(s)))

    def para(self, x, y, s, width, size=10, font="F1", color="#1b2430", leading=None):
        lead = leading or size * 1.3
        for line in wrap(s, width, size, font):
            self.text(x, y, line, size, font, color)
            y += lead
        return y

    def line(self, x1, y1, x2, y2, width=0.6, color="#c8ced6"):
        self.cur.append("%s RG %.2f w %.2f %.2f m %.2f %.2f l S" % (_rgb(color), width, x1, self.H - y1, x2, self.H - y2))

    def rect(self, x, y, w, h, fill=None, stroke=None, width=0.6):
        ops = []
        if fill:
            ops.append("%s rg" % _rgb(fill))
        if stroke:
            ops.append("%s RG %.2f w" % (_rgb(stroke), width))
        ops.append("%.2f %.2f %.2f %.2f re" % (x, self.H - y - h, w, h))
        ops.append("B" if fill and stroke else ("f" if fill else "S"))
        self.cur.append(" ".join(ops))

    def polygon(self, pts, fill=None, stroke=None, width=0.6):
        if not pts:
            return
        ops = []
        if fill:
            ops.append("%s rg" % _rgb(fill))
        if stroke:
            ops.append("%s RG %.2f w" % (_rgb(stroke), width))
        ops.append("%.2f %.2f m" % (pts[0][0], self.H - pts[0][1]))
        for px, py in pts[1:]:
            ops.append("%.2f %.2f l" % (px, self.H - py))
        ops.append("h")
        ops.append("B" if fill and stroke else ("f" if fill else "S"))
        self.cur.append(" ".join(ops))

    def circle(self, cx, cy, r, fill=None, stroke=None, width=0.6):
        k = 0.5523 * r
        y = self.H - cy
        ops = []
        if fill:
            ops.append("%s rg" % _rgb(fill))
        if stroke:
            ops.append("%s RG %.2f w" % (_rgb(stroke), width))
        ops.append("%.2f %.2f m" % (cx + r, y))
        ops.append("%.2f %.2f %.2f %.2f %.2f %.2f c" % (cx + r, y + k, cx + k, y + r, cx, y + r))
        ops.append("%.2f %.2f %.2f %.2f %.2f %.2f c" % (cx - k, y + r, cx - r, y + k, cx - r, y))
        ops.append("%.2f %.2f %.2f %.2f %.2f %.2f c" % (cx - r, y - k, cx - k, y - r, cx, y - r))
        ops.append("%.2f %.2f %.2f %.2f %.2f %.2f c" % (cx + k, y - r, cx + r, y - k, cx + r, y))
        ops.append("B" if fill and stroke else ("f" if fill else "S"))
        self.cur.append(" ".join(ops))

    # a table that breaks across pages
    def table(self, x, y, cols, rows, size=9, header_fill="#eef1f5", rule="#d5dae1", bottom=720, on_new_page=None,
              row_h=None, zebra=None):
        """cols: [(title, width, align)]; rows: [[cell text]]. Returns the y below the table."""
        rh = row_h or size * 1.9

        def header(yy):
            tw = sum(c[1] for c in cols)
            self.rect(x, yy, tw, rh, fill=header_fill)
            cx = x
            for title, w, al in cols:
                tx = cx + 6 if al == "left" else (cx + w - 6 if al == "right" else cx + w / 2.0)
                self.text(tx, yy + rh * 0.66, title, size, "F2", "#3a4452", align=al)
                cx += w
            return yy + rh

        y = header(y)
        tw = sum(c[1] for c in cols)
        for n, row in enumerate(rows):
            lines_per_cell = []
            for (title, w, al), cell in zip(cols, row):
                lines_per_cell.append(wrap(cell, w - 12, size) if al == "left" else [str(cell)])
            h = max(len(ls) for ls in lines_per_cell) * size * 1.25 + rh - size * 1.25
            if y + h > bottom:
                self.new_page()
                y = on_new_page() if on_new_page else 60
                y = header(y)
            if zebra and n % 2 == 1:
                self.rect(x, y, tw, h, fill=zebra)
            cx = x
            for (title, w, al), ls in zip(cols, lines_per_cell):
                ty = y + rh * 0.66
                for ln in ls:
                    tx = cx + 6 if al == "left" else (cx + w - 6 if al == "right" else cx + w / 2.0)
                    self.text(tx, ty, ln, size, "F1", "#1b2430", align=al)
                    ty += size * 1.25
                cx += w
            y += h
            self.line(x, y, x + tw, y, 0.5, rule)
        return y

    # output
    def output(self):
        objs = []

        def add(b):
            objs.append(b if isinstance(b, bytes) else b.encode("latin-1"))
            return len(objs)

        font_ids = {}
        for key, (base, _w) in FONTS.items():
            font_ids[key] = add("<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % base)
        res = "<< /Font << %s >> >>" % " ".join("/%s %d 0 R" % (k, v) for k, v in font_ids.items())
        pages_id = len(objs) + 1
        objs.append(None)
        page_ids = []
        for ops in self.pages:
            raw = "\n".join(ops).encode("latin-1", "replace")
            comp = zlib.compress(raw)
            cid = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(comp) + comp + b"\nendstream")
            page_ids.append(add("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Resources %s /Contents %d 0 R >>"
                                % (pages_id, self.W, self.H, res, cid)))
        objs[pages_id - 1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % p for p in page_ids),
                                                                         len(page_ids))).encode("latin-1")
        info = add("<< /Title %s /Author %s /Subject %s /Producer (sitekit) >>" % (
            _pdfstr(self.title), _pdfstr(self.author), _pdfstr(self.subject)))
        cat = add("<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, b in enumerate(objs, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + b + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for off in offsets:
            out += b"%010d 00000 n \n" % off
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, info, xref)
        return bytes(out)
