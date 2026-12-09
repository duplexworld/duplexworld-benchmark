# sitekit SVG charts drawn on the server: columns, horizontal bars, stacked columns, lines, donut, funnel
"""Server-side SVG charts.

Plain words: report pages draw their charts as SVG on the server, so a chart is part of the page (no script, no
canvas), every number on it is real text, and each bar or point has a hover tooltip. Thin marks, rounded bar ends,
hairline grids, a legend whenever there are two or more series, and the series colours in a fixed order.
"""
import math

from .html import esc

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
INK, INK2, MUTED, GRID, SURFACE = "#1d2433", "#525a6b", "#7d8597", "#e6e8ec", "#ffffff"
FONT = "Inter, Lato, 'Open Sans', 'Noto Sans', Arial, sans-serif"


def _nice_max(v):
    if v <= 0:
        return 1
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * exp >= v:
            return m * exp
    return 10 * exp


def _ticks(vmax, n=4):
    top = _nice_max(vmax)
    return [top * i / n for i in range(n + 1)], top


def _svg_open(w, h, title):
    return ('<svg class="chart" viewBox="0 0 %d %d" width="100%%" style="max-width:%dpx" role="img" aria-label="%s" '
            'xmlns="http://www.w3.org/2000/svg" font-family="%s">' % (w, h, int(w * 1.15), esc(title), esc(FONT)))


def _bar_path(x, y, w, h, r=4, horizontal=False):
    """A bar with a rounded data end and a square base."""
    if h <= 0 or w <= 0:
        return ""
    if horizontal:
        r = min(r, h / 2.0, w)
        return ("M%.1f,%.1f H%.1f Q%.1f,%.1f %.1f,%.1f V%.1f Q%.1f,%.1f %.1f,%.1f H%.1f Z"
                % (x, y, x + w - r, x + w, y, x + w, y + r, y + h - r, x + w, y + h, x + w - r, y + h, x))
    r = min(r, w / 2.0, h)
    return ("M%.1f,%.1f V%.1f Q%.1f,%.1f %.1f,%.1f H%.1f Q%.1f,%.1f %.1f,%.1f V%.1f Z"
            % (x, y + h, y + r, x, y, x + r, y, x + w - r, x + w, y, x + w, y + r, y + h))


def legend_html(names, colors=None):
    colors = colors or SERIES
    items = "".join('<span class="lg-item"><span class="lg-sw" style="background:%s"></span>%s</span>'
                    % (colors[i % len(colors)], esc(n)) for i, n in enumerate(names))
    return '<div class="chart-legend">%s</div>' % items


def columns(labels, series, names=None, fmt=str, title="", width=720, height=300, stacked=False, colors=None,
            value_labels=True):
    """Vertical columns. series: [[v per label], ...]; several series sit side by side, or stacked."""
    colors = colors or SERIES
    names = names or ["Value"]
    left, right, top, bottom = 64, 16, 18, 44
    pw, ph = width - left - right, height - top - bottom
    if stacked:
        vmax = max([sum(s[i] for s in series) for i in range(len(labels))] or [0])
    else:
        vmax = max([max(s) if s else 0 for s in series] or [0])
    ticks, top_v = _ticks(vmax)
    out = [_svg_open(width, height, title)]
    for t in ticks:
        y = top + ph - ph * t / top_v
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-width="1"/>' % (left, width - right, y, y, GRID))
        out.append('<text x="%d" y="%.1f" text-anchor="end" font-size="11" fill="%s">%s</text>' % (left - 8, y + 4, MUTED, esc(fmt(t))))
    n = max(1, len(labels))
    band = pw / float(n)
    k = 1 if stacked else len(series)
    bw = min(24.0, (band * 0.7) / k)
    for i, lab in enumerate(labels):
        cx = left + band * i + band / 2.0
        base = top + ph
        acc = 0.0
        for si, s in enumerate(series):
            v = s[i] or 0
            h = ph * v / top_v
            if stacked:
                x = cx - bw / 2.0
                y = top + ph - ph * (acc + v) / top_v
                if h > 0:
                    out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"><title>%s, %s: %s</title></rect>'
                               % (x, y + (1 if acc > 0 else 0), bw, max(0, h - (2 if acc > 0 else 0)), colors[si % len(colors)],
                                  esc(lab), esc(names[si] if si < len(names) else ""), esc(fmt(v))))
                acc += v
            else:
                x = cx - bw * k / 2.0 + si * bw + (1 if si else 0)
                w = bw - (2 if k > 1 else 0)
                y = base - h
                out.append('<path d="%s" fill="%s"><title>%s%s: %s</title></path>'
                           % (_bar_path(x, y, w, h), colors[si % len(colors)], esc(lab),
                              (", " + esc(names[si])) if k > 1 else "", esc(fmt(v))))
                if value_labels and k == 1 and v:
                    out.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" fill="%s">%s</text>'
                               % (x + w / 2.0, y - 5, INK2, esc(fmt(v))))
        if stacked and value_labels and acc:
            y = top + ph - ph * acc / top_v
            out.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" fill="%s">%s</text>' % (cx, y - 5, INK2, esc(fmt(acc))))
        out.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="11" fill="%s">%s</text>' % (cx, height - bottom + 18, INK2, esc(lab)))
    out.append('<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="#c4c9d2" stroke-width="1"/>' % (left, width - right, top + ph, top + ph))
    out.append("</svg>")
    leg = legend_html(names, colors) if len(series) > 1 else ""
    return leg + "".join(out)


def hbars(labels, values, fmt=str, title="", width=720, bar_h=18, gap=12, color=None, label_w=170):
    """Horizontal bars, one series, labels on the left and values at the tip."""
    color = color or SERIES[0]
    left, right, top = label_w, 90, 8
    height = top * 2 + len(labels) * (bar_h + gap)
    pw = width - left - right
    vmax = _nice_max(max(values or [0]))
    out = [_svg_open(width, height, title)]
    for i, (lab, v) in enumerate(zip(labels, values)):
        y = top + i * (bar_h + gap)
        w = pw * (v or 0) / vmax
        out.append('<text x="%d" y="%.1f" text-anchor="end" font-size="12" fill="%s">%s</text>' % (left - 10, y + bar_h * 0.72, INK2, esc(lab)))
        out.append('<path d="%s" fill="%s"><title>%s: %s</title></path>' % (_bar_path(left, y, w, bar_h, horizontal=True), color, esc(lab), esc(fmt(v))))
        out.append('<text x="%.1f" y="%.1f" font-size="12" fill="%s">%s</text>' % (left + w + 8, y + bar_h * 0.72, INK, esc(fmt(v))))
    out.append('<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="#c4c9d2" stroke-width="1"/>' % (left, left, top - 4, height - top + 4 - gap))
    out.append("</svg>")
    return "".join(out)


def lines(labels, series, names=None, fmt=str, title="", width=720, height=300, colors=None, area=False):
    """Lines over time: 2px lines, end dots with a surface ring, the last value of each line labelled."""
    colors = colors or SERIES
    names = names or ["Value"]
    left, right, top, bottom = 64, 70, 18, 44
    pw, ph = width - left - right, height - top - bottom
    vmax = max([max(s) if s else 0 for s in series] or [0])
    ticks, top_v = _ticks(vmax)
    out = [_svg_open(width, height, title)]
    for t in ticks:
        y = top + ph - ph * t / top_v
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-width="1"/>' % (left, width - right, y, y, GRID))
        out.append('<text x="%d" y="%.1f" text-anchor="end" font-size="11" fill="%s">%s</text>' % (left - 8, y + 4, MUTED, esc(fmt(t))))
    n = len(labels)
    step = pw / float(max(1, n - 1))
    every = max(1, int(math.ceil(n / 12.0)))
    for i, lab in enumerate(labels):
        if i % every == 0 or i == n - 1:
            out.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="11" fill="%s">%s</text>' % (left + step * i, height - bottom + 18, INK2, esc(lab)))
    for si, s in enumerate(series):
        c = colors[si % len(colors)]
        pts = [(left + step * i, top + ph - ph * (v or 0) / top_v) for i, v in enumerate(s)]
        if not pts:
            continue
        if area:
            poly = " ".join("%.1f,%.1f" % p for p in pts) + " %.1f,%.1f %.1f,%.1f" % (pts[-1][0], top + ph, pts[0][0], top + ph)
            out.append('<polygon points="%s" fill="%s" fill-opacity="0.10"/>' % (poly, c))
        out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
                   % (" ".join("%.1f,%.1f" % p for p in pts), c))
        for i, (x, y) in enumerate(pts):
            out.append('<circle cx="%.1f" cy="%.1f" r="%d" fill="%s" stroke="%s" stroke-width="2"><title>%s%s: %s</title></circle>'
                       % (x, y, 4 if i == len(pts) - 1 else 3, c, SURFACE, esc(labels[i]),
                          (", " + esc(names[si])) if len(series) > 1 else "", esc(fmt(s[i]))))
        out.append('<text x="%.1f" y="%.1f" font-size="11" fill="%s">%s</text>' % (pts[-1][0] + 8, pts[-1][1] + 4, INK, esc(fmt(s[-1]))))
    out.append('<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="#c4c9d2" stroke-width="1"/>' % (left, width - right, top + ph, top + ph))
    out.append("</svg>")
    leg = legend_html(names, colors) if len(series) > 1 else ""
    return leg + "".join(out)


def donut(labels, values, fmt=str, title="", size=240, colors=None, center_label="", center_value=""):
    """A donut with a 2px surface gap between segments; the legend beside it carries names and values."""
    colors = colors or SERIES
    total = float(sum(values) or 1)
    r_out, r_in = size / 2.0 - 4, size / 2.0 - 34
    cx = cy = size / 2.0
    out = [_svg_open(size, size, title)]
    a0 = -math.pi / 2
    for i, (lab, v) in enumerate(zip(labels, values)):
        if not v:
            continue
        a1 = a0 + 2 * math.pi * v / total
        large = 1 if a1 - a0 > math.pi else 0
        if v >= total:
            out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="none" stroke="%s" stroke-width="%.1f"><title>%s: %s</title></circle>'
                       % (cx, cy, (r_out + r_in) / 2, colors[i % len(colors)], r_out - r_in, esc(lab), esc(fmt(v))))
        else:
            p = [(cx + r_out * math.cos(a0), cy + r_out * math.sin(a0)), (cx + r_out * math.cos(a1), cy + r_out * math.sin(a1)),
                 (cx + r_in * math.cos(a1), cy + r_in * math.sin(a1)), (cx + r_in * math.cos(a0), cy + r_in * math.sin(a0))]
            d = ("M%.1f,%.1f A%.1f,%.1f 0 %d 1 %.1f,%.1f L%.1f,%.1f A%.1f,%.1f 0 %d 0 %.1f,%.1f Z"
                 % (p[0][0], p[0][1], r_out, r_out, large, p[1][0], p[1][1], p[2][0], p[2][1], r_in, r_in, large, p[3][0], p[3][1]))
            out.append('<path d="%s" fill="%s" stroke="%s" stroke-width="2"><title>%s: %s (%d%%)</title></path>'
                       % (d, colors[i % len(colors)], SURFACE, esc(lab), esc(fmt(v)), round(100 * v / total)))
        a0 = a1
    if center_value:
        out.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="22" font-weight="600" fill="%s">%s</text>' % (cx, cy + 4, INK, esc(center_value)))
    if center_label:
        out.append('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" fill="%s">%s</text>' % (cx, cy + 22, MUTED, esc(center_label)))
    out.append("</svg>")
    leg = "".join('<li><span class="lg-sw" style="background:%s"></span><span class="lg-name">%s</span><span class="lg-val">%s</span>'
                  '<span class="lg-pct">%d%%</span></li>' % (colors[i % len(colors)], esc(l), esc(fmt(v)), round(100 * v / total))
                  for i, (l, v) in enumerate(zip(labels, values)))
    return '<div class="donut-wrap"><div class="donut">%s</div><ul class="donut-legend">%s</ul></div>' % ("".join(out), leg)


def funnel(labels, values, fmt=str, title="", width=720, color=None, sub=None):
    """Stages as centred bars getting narrower, with the count and the share of the first stage."""
    color = color or SERIES[0]
    bar_h, gap = 30, 8
    height = len(labels) * (bar_h + gap) + 8
    vmax = float(max(values or [1]) or 1)
    out = [_svg_open(width, height, title)]
    mid = 300
    for i, (lab, v) in enumerate(zip(labels, values)):
        w = max(6.0, 400.0 * v / vmax)
        y = 4 + i * (bar_h + gap)
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" rx="4" fill="%s" fill-opacity="%.2f"><title>%s: %s</title></rect>'
                   % (mid - w / 2, y, w, bar_h, color, 1.0 - 0.09 * i, esc(lab), esc(fmt(v))))
        out.append('<text x="12" y="%d" font-size="12" fill="%s">%s</text>' % (y + 20, INK2, esc(lab)))
        extra = (" " + sub[i]) if sub else ""
        out.append('<text x="%d" y="%d" font-size="12" fill="%s">%s%s</text>' % (mid + 210, y + 20, INK, esc(fmt(v)), esc(extra)))
    out.append("</svg>")
    return "".join(out)
