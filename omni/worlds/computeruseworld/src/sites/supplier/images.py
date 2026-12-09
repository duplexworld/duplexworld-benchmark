# Tarnwick Supply product pictures, drawn as SVG on the server from each product's shape and color
"""Product pictures.

Plain words: the catalog has no photographs; every product picture is a simple drawing made on the fly from the
product's kind (a chair, a box of gloves, a toner cartridge) in the product's own colour, so each of the 370
products has a picture that matches its name and variant, and nothing is downloaded from the internet.
"""
from sitekit.html import esc

BG = "#f3f4f1"
LINE = "#2b3336"


def _shade(hexc, f):
    """Darken (f < 1) or lighten (f > 1) a #rrggbb colour."""
    h = hexc.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    if f < 1:
        r, g, b = (int(v * f) for v in (r, g, b))
    else:
        r, g, b = (int(v + (255 - v) * (f - 1)) for v in (r, g, b))
    return "#%02x%02x%02x" % (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))


def _light(hexc):
    h = hexc.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return (0.299 * r + 0.587 * g + 0.114 * b) > 200


# each drawing: fn(c main colour, d darker, a accent, label) -> svg elements, in a 400 x 400 box
def chair(c, d, a, lab):
    return ('<rect x="135" y="70" width="130" height="150" rx="34" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M150 95 h100 M150 125 h100 M150 155 h100 M150 185 h100" stroke="%s" stroke-width="3" opacity=".35"/>'
            '<rect x="120" y="225" width="160" height="38" rx="16" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="95" y="190" width="18" height="60" rx="8" fill="%s"/><rect x="287" y="190" width="18" height="60" rx="8" fill="%s"/>'
            '<rect x="191" y="263" width="18" height="55" fill="#5d6468"/>'
            '<path d="M200 318 L120 340 M200 318 L280 340 M200 318 L150 352 M200 318 L250 352" stroke="#4a5054" stroke-width="9" stroke-linecap="round"/>'
            '<circle cx="118" cy="345" r="9" fill="#2b2f31"/><circle cx="282" cy="345" r="9" fill="#2b2f31"/>'
            '<circle cx="148" cy="357" r="9" fill="#2b2f31"/><circle cx="252" cy="357" r="9" fill="#2b2f31"/>') % (c, d, d, c, d, d, d)


def stool(c, d, a, lab):
    return ('<ellipse cx="200" cy="140" rx="85" ry="26" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="191" y="162" width="18" height="150" fill="#6b7275"/>'
            '<ellipse cx="200" cy="250" rx="55" ry="12" fill="none" stroke="#8b9296" stroke-width="5"/>'
            '<path d="M200 312 L130 350 M200 312 L270 350 M200 312 L200 360" stroke="#4a5054" stroke-width="9" stroke-linecap="round"/>') % (c, d)


def stackchair(c, d, a, lab):
    return ('<path d="M140 80 q60 -20 120 0 l-8 120 h-104 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M120 215 h160 l-12 30 h-136 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M135 245 L120 355 M265 245 L280 355 M150 245 L160 345 M250 245 L240 345" stroke="#3e4447" stroke-width="7" stroke-linecap="round"/>') % (c, d, c, d)


def sofa(c, d, a, lab):
    return ('<rect x="70" y="120" width="260" height="110" rx="26" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="50" y="170" width="50" height="110" rx="20" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="300" y="170" width="50" height="110" rx="20" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="95" y="215" width="210" height="62" rx="14" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M200 220 v55" stroke="%s" stroke-width="3"/>'
            '<path d="M90 282 l-8 50 M310 282 l8 50" stroke="#a0784a" stroke-width="10" stroke-linecap="round"/>') % (c, d, c, d, c, d, _shade(c, 1.12), d, d)


def ottoman(c, d, a, lab):
    return ('<ellipse cx="200" cy="170" rx="110" ry="34" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M90 170 v110 a110 34 0 0 0 220 0 v-110" fill="%s" stroke="%s" stroke-width="3"/>'
            '<ellipse cx="200" cy="170" rx="110" ry="34" fill="%s" stroke="%s" stroke-width="3"/>') % (c, d, _shade(c, .85), d, c, d)


def desk(c, d, a, lab, standing=False):
    top = "#c9a46c" if not c or _light(c) is False and lab.lower().find("oak") >= 0 else c
    leg_y = 150 if standing else 190
    return ('<path d="M60 %d L110 %d H340 L300 %d Z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="60" y="%d" width="240" height="12" fill="%s"/>'
            '<rect x="85" y="%d" width="14" height="%d" fill="#3a3f42"/><rect x="265" y="%d" width="14" height="%d" fill="#3a3f42"/>'
            '<rect x="65" y="330" width="55" height="10" rx="4" fill="#3a3f42"/><rect x="245" y="330" width="55" height="10" rx="4" fill="#3a3f42"/>'
            '%s') % (leg_y, leg_y - 40, leg_y, top, _shade(top, .7), leg_y, _shade(top, .75), leg_y + 12, 318 - leg_y,
                     leg_y + 12, 318 - leg_y,
                     ('<rect x="280" y="%d" width="22" height="10" rx="3" fill="%s"/>' % (leg_y + 14, a)) if standing else "")


def standdesk(c, d, a, lab):
    return desk(c, d, a, lab, standing=True)


def table(c, d, a, lab):
    return ('<ellipse cx="200" cy="150" rx="150" ry="45" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M50 150 v10 a150 45 0 0 0 300 0 v-10" fill="%s"/>'
            '<rect x="190" y="200" width="20" height="120" fill="#3a3f42"/>'
            '<ellipse cx="200" cy="330" rx="70" ry="14" fill="#3a3f42"/>') % (c, d, _shade(c, .75))


def screen(c, d, a, lab):
    return ('<rect x="60" y="110" width="280" height="170" rx="18" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M80 130 h240 M80 260 h240" stroke="%s" stroke-width="2" opacity=".3"/>'
            '<rect x="90" y="280" width="16" height="40" fill="#5d6468"/><rect x="294" y="280" width="16" height="40" fill="#5d6468"/>') % (c, d, d)


def cabinet(c, d, a, lab, drawers=4, wide=False):
    w = 220 if wide else 150
    x = 200 - w / 2
    h = 260
    parts = ['<rect x="%d" y="70" width="%d" height="%d" rx="6" fill="%s" stroke="%s" stroke-width="3"/>' % (x, w, h, c, d)]
    step = h / float(drawers)
    for i in range(drawers):
        y = 70 + i * step
        parts.append('<rect x="%d" y="%d" width="%d" height="%d" rx="4" fill="%s" stroke="%s" stroke-width="2"/>' % (x + 10, y + 8, w - 20, step - 14, _shade(c, 1.06), d))
        parts.append('<rect x="%d" y="%d" width="40" height="7" rx="3" fill="%s"/>' % (200 - 20, y + 18, _shade(c, .55)))
    return "".join(parts)


def lateral(c, d, a, lab):
    return cabinet(c, d, a, lab, drawers=3, wide=True)


def pedestal(c, d, a, lab):
    return cabinet(c, d, a, lab, drawers=3) + '<circle cx="130" cy="342" r="8" fill="#2b2f31"/><circle cx="270" cy="342" r="8" fill="#2b2f31"/>'


def locker(c, d, a, lab):
    out = []
    for i in range(3):
        x = 95 + i * 72
        out.append('<rect x="%d" y="60" width="66" height="280" rx="4" fill="%s" stroke="%s" stroke-width="3"/>' % (x, c, d))
        for k in range(4):
            out.append('<rect x="%d" y="%d" width="40" height="4" fill="%s"/>' % (x + 13, 80 + k * 10, d))
        out.append('<rect x="%d" y="180" width="8" height="24" rx="3" fill="%s"/>' % (x + 50, _shade(c, .5)))
    return "".join(out)


def shelf(c, d, a, lab):
    out = ['<rect x="80" y="60" width="10" height="290" fill="%s"/><rect x="310" y="60" width="10" height="290" fill="%s"/>' % (d, d)]
    for i in range(5):
        y = 70 + i * 66
        out.append('<rect x="80" y="%d" width="240" height="10" fill="%s" stroke="%s"/>' % (y, c, d))
        if i < 4:
            out.append('<rect x="%d" y="%d" width="60" height="44" rx="3" fill="#c9a978"/>' % (100 + (i * 37) % 120, y + 14))
    return "".join(out)


def bookcase(c, d, a, lab):
    return shelf(c, d, a, lab)


def box(c, d, a, lab, cross=False):
    face = c if not _light(c) or c.lower() != "#f2f2ef" else "#e9e6dc"
    s = ('<path d="M90 140 L200 95 L310 140 L200 185 Z" fill="%s" stroke="%s" stroke-width="3"/>'
         '<path d="M90 140 V285 L200 330 V185 Z" fill="%s" stroke="%s" stroke-width="3"/>'
         '<path d="M310 140 V285 L200 330 V185 Z" fill="%s" stroke="%s" stroke-width="3"/>'
         '<path d="M105 200 L190 235 V265 L105 230 Z" fill="%s"/>') % (_shade(face, 1.1), d, face, d, _shade(face, .82), d, a)
    if cross:
        s += '<path d="M245 210 h24 v-24 h20 v24 h24 v20 h-24 v24 h-20 v-24 h-24 z" fill="#d23a2e" transform="translate(-20 20)"/>'
    return s


def firstaid(c, d, a, lab):
    return box("#f4f4f2", "#9aa0a6", "#d23a2e", lab, cross=True)


def ream(c, d, a, lab):
    return ('<path d="M80 170 L240 130 L330 170 L170 215 Z" fill="#ffffff" stroke="#9aa0a6" stroke-width="3"/>'
            '<path d="M80 170 V230 L170 275 V215 Z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M330 170 V230 L170 275 V215 Z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M100 195 L150 220" stroke="#ffffff" stroke-width="6"/>') % (c if not _light(c) else "#e8eef3", d, _shade(c if not _light(c) else "#e8eef3", .85), d)


def carton(c, d, a, lab):
    return box("#c9a978", "#8a6a44", a, lab)


def toner(c, d, a, lab):
    return ('<rect x="70" y="160" width="260" height="80" rx="14" fill="#2f3437" stroke="#1b1e20" stroke-width="3"/>'
            '<rect x="90" y="175" width="140" height="50" rx="6" fill="#ffffff"/>'
            '<rect x="100" y="188" width="70" height="8" fill="%s"/><rect x="100" y="204" width="110" height="6" fill="#c4c8cc"/>'
            '<rect x="250" y="178" width="60" height="44" rx="6" fill="%s"/>') % (a, c)


def ink(c, d, a, lab):
    return ('<rect x="150" y="110" width="100" height="180" rx="12" fill="#3a3f42"/>'
            '<rect x="162" y="140" width="76" height="100" rx="6" fill="%s"/>') % c


def pen(c, d, a, lab):
    out = []
    for i in range(5):
        x = 120 + i * 36
        out.append('<rect x="%d" y="90" width="20" height="200" rx="8" fill="%s" stroke="%s" stroke-width="2"/>' % (x, c, d))
        out.append('<path d="M%d 290 l10 30 l10 -30 z" fill="#c4c8cc"/>' % x)
        out.append('<rect x="%d" y="100" width="6" height="70" rx="3" fill="%s"/>' % (x + 16, _shade(c, .6)))
    return "".join(out)


def marker(c, d, a, lab):
    cols = [c, "#c0392b", "#2f6db3", "#4caf50"]
    return "".join('<rect x="%d" y="100" width="34" height="190" rx="10" fill="%s" stroke="#2b3336" stroke-width="2"/>'
                   '<rect x="%d" y="100" width="34" height="50" rx="10" fill="%s" opacity=".85"/>' % (110 + i * 48, "#f2f2ef", 110 + i * 48, cc)
                   for i, cc in enumerate(cols))


def notebook(c, d, a, lab):
    return ('<rect x="120" y="70" width="180" height="250" rx="10" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="120" y="70" width="22" height="250" fill="%s"/>'
            '<rect x="275" y="70" width="8" height="250" fill="%s"/>'
            '<rect x="165" y="120" width="100" height="36" rx="4" fill="#ffffff" opacity=".85"/>') % (c, d, _shade(c, .75), a)


def pad(c, d, a, lab):
    return ('<rect x="110" y="80" width="180" height="240" fill="#fff6b0" stroke="#c4b45a" stroke-width="3"/>'
            '<rect x="110" y="80" width="180" height="26" fill="%s"/>' + "".join(
                '<path d="M125 %d h150" stroke="#9ec1e0" stroke-width="2"/>' % (130 + i * 20) for i in range(9))) % a


def notes(c, d, a, lab):
    return "".join('<rect x="%d" y="%d" width="130" height="130" fill="%s" stroke="%s" stroke-width="2"/>' % (
        110 + i * 30, 90 + i * 30, cc, _shade(cc, .8)) for i, cc in enumerate([c, _shade(c, 1.15), _shade(c, .9)]))


def stapler(c, d, a, lab):
    return ('<path d="M80 250 h240 v30 h-240 z" fill="#3a3f42"/>'
            '<path d="M90 245 q0 -60 70 -70 h150 q15 0 15 15 v30 q0 18 -18 22 z" fill="%s" stroke="%s" stroke-width="3"/>') % (c, d)


def tray(c, d, a, lab):
    return ('<path d="M70 200 L120 160 H330 L280 200 Z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M70 200 V250 H280 V200 Z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M280 200 L330 160 V210 L280 250 Z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M130 200 V250 M190 200 V250" stroke="%s" stroke-width="2"/>') % (_shade(c, 1.1), d, c, d, _shade(c, .8), d, d)


def envelope(c, d, a, lab):
    face = "#f7f4ea" if c.lower() in ("#f2f2ef", "#ffffff") else c
    return ('<rect x="70" y="120" width="260" height="170" rx="6" fill="%s" stroke="#a7a294" stroke-width="3"/>'
            '<path d="M70 120 L200 215 L330 120" fill="none" stroke="#a7a294" stroke-width="3"/>'
            '<rect x="270" y="140" width="40" height="30" fill="%s"/>') % (face, a)


def roll(c, d, a, lab):
    return ('<ellipse cx="200" cy="200" rx="110" ry="110" fill="%s" stroke="%s" stroke-width="3"/>'
            '<ellipse cx="200" cy="200" rx="45" ry="45" fill="#c9a978" stroke="#8a6a44" stroke-width="3"/>'
            '<ellipse cx="200" cy="200" rx="28" ry="28" fill="%s"/>') % (c, d, BG)


def monitor(c, d, a, lab, dual=False):
    scr = ('<rect x="%d" y="90" width="150" height="100" rx="6" fill="#20272b" stroke="#111" stroke-width="3"/>'
           '<rect x="%d" y="98" width="134" height="84" fill="#5b7e9a"/>')
    s = ""
    xs = [60, 190] if dual else [125]
    for x in xs:
        s += scr % (x, x + 8)
    s += ('<path d="M200 190 v40 l-50 50 v40" stroke="%s" stroke-width="12" fill="none" stroke-linecap="round"/>'
          '<rect x="110" y="318" width="80" height="16" rx="4" fill="%s"/>') % (c if not _light(c) else "#9aa0a6", d)
    return s


def monitorarm(c, d, a, lab):
    return monitor(c, d, a, lab)


def monitorarm2(c, d, a, lab):
    return monitor(c, d, a, lab, dual=True)


def laptop(c, d, a, lab):
    return ('<path d="M120 130 h160 l20 120 h-200 z" fill="#c4c8cc" stroke="#7d8597" stroke-width="3"/>'
            '<path d="M140 145 h120 l14 90 h-148 z" fill="#5b7e9a"/>'
            '<path d="M100 250 h200 l20 20 h-240 z" fill="%s" stroke="%s" stroke-width="3"/>') % (c, d)


def device(c, d, a, lab):
    return ('<rect x="110" y="150" width="180" height="90" rx="14" fill="%s" stroke="%s" stroke-width="3"/>'
            '<circle cx="140" cy="195" r="6" fill="%s"/><rect x="170" y="186" width="16" height="18" rx="2" fill="#20272b"/>'
            '<rect x="194" y="186" width="16" height="18" rx="2" fill="#20272b"/><rect x="218" y="186" width="16" height="18" rx="2" fill="#20272b"/>'
            '<rect x="242" y="186" width="30" height="18" rx="2" fill="#20272b"/>') % (c, d, a)


def cable(c, d, a, lab):
    return ('<path d="M90 300 C 90 140, 310 260, 310 100" fill="none" stroke="%s" stroke-width="14" stroke-linecap="round"/>'
            '<rect x="70" y="290" width="40" height="50" rx="6" fill="#5d6468"/><rect x="290" y="60" width="40" height="50" rx="6" fill="#5d6468"/>'
            '<rect x="80" y="335" width="20" height="14" fill="#c4c8cc"/><rect x="300" y="48" width="20" height="14" fill="#c4c8cc"/>') % (c if not _light(c) else "#9aa0a6")


def powerstrip(c, d, a, lab):
    out = ['<rect x="60" y="170" width="280" height="64" rx="14" fill="%s" stroke="%s" stroke-width="3"/>' % (c, d)]
    for i in range(6):
        x = 90 + i * 38
        out.append('<rect x="%d" y="186" width="22" height="30" rx="5" fill="%s"/>' % (x, _shade(c, .7)))
    out.append('<rect x="300" y="190" width="24" height="22" rx="4" fill="#c0392b"/>')
    out.append('<path d="M60 202 C 20 202, 30 300, 90 320" fill="none" stroke="%s" stroke-width="8"/>' % d)
    return "".join(out)


def keyboard(c, d, a, lab):
    out = ['<rect x="50" y="150" width="300" height="110" rx="12" fill="%s" stroke="%s" stroke-width="3"/>' % (c, d)]
    for r in range(4):
        for k in range(12):
            out.append('<rect x="%d" y="%d" width="18" height="18" rx="3" fill="%s"/>' % (64 + k * 23, 162 + r * 23, _shade(c, 1.35) if not _light(c) else "#d9dcdf"))
    return "".join(out)


def mouse(c, d, a, lab):
    return ('<ellipse cx="200" cy="210" rx="70" ry="110" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M200 100 v80 M130 180 h140" stroke="%s" stroke-width="3"/>'
            '<rect x="194" y="130" width="12" height="30" rx="6" fill="%s"/>') % (c, d, d, a)


def headset(c, d, a, lab):
    return ('<path d="M110 230 v-50 a90 90 0 0 1 180 0 v50" fill="none" stroke="%s" stroke-width="16"/>'
            '<rect x="85" y="210" width="50" height="80" rx="20" fill="%s"/><rect x="265" y="210" width="50" height="80" rx="20" fill="%s"/>'
            '<path d="M110 285 q20 50 80 50" fill="none" stroke="%s" stroke-width="6"/><circle cx="195" cy="335" r="9" fill="%s"/>') % (c, d, d, d, a)


def bulb(c, d, a, lab):
    return ('<circle cx="200" cy="160" r="85" fill="#fff4c9" stroke="#d4b34a" stroke-width="3"/>'
            '<path d="M160 230 h80 v30 h-80 z" fill="#e9e3cf"/>'
            '<rect x="165" y="260" width="70" height="50" rx="6" fill="#b5b9bd"/>'
            '<path d="M165 272 h70 M165 286 h70 M165 300 h70" stroke="#7d8597" stroke-width="3"/>')


def tube(c, d, a, lab):
    return ('<rect x="40" y="180" width="320" height="40" rx="20" fill="#fdfbf2" stroke="#c9c4ad" stroke-width="3"/>'
            '<rect x="30" y="186" width="20" height="28" fill="#9aa0a6"/><rect x="350" y="186" width="20" height="28" fill="#9aa0a6"/>')


def panel(c, d, a, lab):
    return ('<rect x="70" y="110" width="260" height="180" rx="6" fill="#fdfcf6" stroke="#b5b9bd" stroke-width="6"/>'
            '<rect x="90" y="130" width="220" height="140" fill="#fff7d6"/>')


def lamp(c, d, a, lab, floor=False):
    pole = 300 if floor else 150
    return ('<path d="M150 %d l-30 -150" stroke="%s" stroke-width="10" stroke-linecap="round"/>'
            '<path d="M120 %d l80 -60" stroke="%s" stroke-width="10" stroke-linecap="round"/>'
            '<path d="M180 %d l70 -20 l20 50 l-70 20 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<ellipse cx="150" cy="%d" rx="60" ry="12" fill="%s"/>') % (
        340, c if not _light(c) else "#9aa0a6", 190, c if not _light(c) else "#9aa0a6", 140, c, d, 342, d) if not floor else (
        '<path d="M200 345 V90" stroke="%s" stroke-width="10"/><path d="M150 90 h100 l-20 -50 h-60 z" fill="%s" stroke="%s" stroke-width="3"/>'
        '<ellipse cx="200" cy="345" rx="55" ry="12" fill="%s"/>') % (d, c, d, d)


def floorlamp(c, d, a, lab):
    return lamp(c, d, a, lab, floor=True)


def battery(c, d, a, lab):
    out = []
    for i in range(4):
        x = 110 + i * 48
        out.append('<rect x="%d" y="110" width="40" height="180" rx="8" fill="#2b2f31"/><rect x="%d" y="110" width="40" height="60" rx="8" fill="%s"/>'
                   '<rect x="%d" y="100" width="16" height="12" fill="#b5b9bd"/>' % (x, x, a, x + 12))
    return "".join(out)


def coffee(c, d, a, lab):
    return ('<path d="M130 90 h140 l20 250 h-180 z" fill="#5a3b28" stroke="#3a2618" stroke-width="3"/>'
            '<path d="M130 90 l20 -20 h100 l20 20" fill="#6e4a33"/>'
            '<rect x="150" y="170" width="100" height="90" rx="6" fill="%s"/>'
            '<ellipse cx="200" cy="215" rx="22" ry="30" fill="#5a3b28"/><path d="M200 188 q-10 27 0 54" stroke="%s" stroke-width="4" fill="none"/>') % (a, a)


def cup(c, d, a, lab):
    return ('<path d="M130 120 h140 l-20 220 h-100 z" fill="#ffffff" stroke="#9aa0a6" stroke-width="3"/>'
            '<rect x="122" y="105" width="156" height="20" rx="6" fill="#d9dcdf"/>'
            '<path d="M140 200 h120 l-6 60 h-108 z" fill="%s"/>') % a


def mug(c, d, a, lab):
    return ('<rect x="120" y="130" width="140" height="170" rx="16" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M260 170 a40 40 0 0 1 0 90" fill="none" stroke="%s" stroke-width="16"/>') % (c, d, c)


def can(c, d, a, lab):
    out = []
    for i in range(3):
        x = 110 + i * 64
        out.append('<rect x="%d" y="120" width="56" height="170" rx="10" fill="%s" stroke="%s" stroke-width="3"/>'
                   '<rect x="%d" y="170" width="56" height="50" fill="%s"/>' % (x, c, d, x, a))
    return "".join(out)


def bottle(c, d, a, lab):
    out = []
    for i in range(3):
        x = 115 + i * 62
        out.append('<path d="M%d 140 q0 -30 18 -40 v-25 h16 v25 q18 10 18 40 v170 q0 10 -10 10 h-32 q-10 0 -10 -10 z" fill="#cfe8f5" stroke="#6aa3c4" stroke-width="3"/>'
                   '<rect x="%d" y="190" width="52" height="40" fill="%s"/>' % (x, x, a))
    return "".join(out)


def appliance(c, d, a, lab):
    return ('<rect x="90" y="90" width="220" height="240" rx="12" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="110" y="110" width="140" height="120" rx="8" fill="%s"/>'
            '<rect x="265" y="120" width="30" height="80" rx="6" fill="%s"/>') % (c, d, _shade(c, .7), _shade(c, .85))


def spray(c, d, a, lab):
    return ('<path d="M160 160 h80 v170 q0 12 -12 12 h-56 q-12 0 -12 -12 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M175 160 v-30 h50 v30" fill="#3a3f42"/><path d="M175 130 v-30 h70 l10 20 h-35 v10" fill="#3a3f42"/>'
            '<rect x="170" y="220" width="60" height="70" rx="4" fill="#ffffff" opacity=".9"/><rect x="178" y="232" width="44" height="8" fill="%s"/>') % (c, d, a)


def jug(c, d, a, lab):
    return ('<path d="M130 130 h120 q20 0 20 20 v180 h-160 v-180 q0 -20 20 -20 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="170" y="100" width="40" height="30" fill="#3a3f42"/><rect x="140" y="200" width="100" height="80" fill="#ffffff" opacity=".9"/>'
            '<rect x="150" y="215" width="80" height="10" fill="%s"/>') % (c, d, a)


def mop(c, d, a, lab):
    return ('<path d="M230 40 L180 280" stroke="#a0784a" stroke-width="10" stroke-linecap="round"/>'
            '<path d="M120 280 h120 l20 70 h-160 z" fill="%s" stroke="%s" stroke-width="3"/>') % (c if not _light(c) else "#e9e6dc", d)


def extinguisher(c, d, a, lab):
    return ('<rect x="160" y="110" width="80" height="230" rx="36" fill="#c0392b" stroke="#8e2a20" stroke-width="3"/>'
            '<rect x="180" y="80" width="40" height="34" fill="#3a3f42"/><path d="M220 90 h50 l20 40" stroke="#3a3f42" stroke-width="8" fill="none"/>'
            '<rect x="170" y="190" width="60" height="70" rx="4" fill="#ffffff"/>')


def hardhat(c, d, a, lab):
    return ('<path d="M90 250 q0 -140 110 -140 q110 0 110 140 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="60" y="245" width="280" height="22" rx="10" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M200 110 v140" stroke="%s" stroke-width="10"/>') % (c, d, c, d, _shade(c, .85))


def glove(c, d, a, lab):
    return box(c, d, a, lab)


def sign(c, d, a, lab, exit_sign=False):
    if exit_sign:
        return ('<rect x="70" y="140" width="260" height="120" rx="8" fill="#ffffff" stroke="#9aa0a6" stroke-width="4"/>'
                '<text x="200" y="222" text-anchor="middle" font-family="Arial, sans-serif" font-weight="700" font-size="64" fill="#c0392b">EXIT</text>')
    return ('<rect x="90" y="120" width="220" height="160" rx="10" fill="%s" stroke="%s" stroke-width="4"/>'
            '<rect x="115" y="160" width="170" height="16" rx="4" fill="#ffffff" opacity=".9"/><rect x="115" y="190" width="120" height="12" rx="4" fill="#ffffff" opacity=".7"/>'
            '<rect x="115" y="214" width="140" height="12" rx="4" fill="#ffffff" opacity=".7"/>') % (c, d)


def exitsign(c, d, a, lab):
    return sign(c, d, a, lab, exit_sign=True)


def handtruck(c, d, a, lab):
    return ('<path d="M150 60 V320 h120" fill="none" stroke="%s" stroke-width="12" stroke-linejoin="round"/>'
            '<path d="M150 60 h-30" stroke="%s" stroke-width="12" stroke-linecap="round"/>'
            '<circle cx="165" cy="335" r="26" fill="#2b2f31"/><circle cx="165" cy="335" r="10" fill="#9aa0a6"/>') % (c if not _light(c) else "#9aa0a6", d)


def dolly(c, d, a, lab):
    return ('<rect x="80" y="200" width="240" height="40" rx="6" fill="%s" stroke="%s" stroke-width="3"/>'
            '<circle cx="110" cy="260" r="16" fill="#2b2f31"/><circle cx="290" cy="260" r="16" fill="#2b2f31"/>') % (c, d)


def tool(c, d, a, lab):
    return ('<path d="M120 300 L250 170" stroke="%s" stroke-width="22" stroke-linecap="round"/>'
            '<path d="M240 180 l40 -40 a40 40 0 0 0 -50 -50 l-10 30 l-30 -10 l30 -30 a40 40 0 0 0 -40 60 z" fill="#9aa0a6" stroke="#5d6468" stroke-width="3"/>') % (a if _light(c) else c)


def drill(c, d, a, lab):
    return ('<path d="M100 130 h170 q20 0 20 20 v30 q0 20 -20 20 h-90 l-20 120 h-50 l10 -120 h-20 q-20 0 -20 -20 v-30 q0 -20 20 -20 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="290" y="155" width="60" height="16" fill="#9aa0a6"/><rect x="130" y="300" width="70" height="40" rx="6" fill="#2b2f31"/>') % (a, _shade(a, .7))


def screws(c, d, a, lab):
    out = ['<rect x="110" y="110" width="180" height="200" rx="14" fill="#dfe9ee" stroke="#9aa0a6" stroke-width="3" opacity=".9"/>']
    for i in range(9):
        x, y = 140 + (i % 3) * 50, 150 + (i // 3) * 50
        out.append('<circle cx="%d" cy="%d" r="10" fill="#9aa0a6"/><path d="M%d %d v28" stroke="#7d8597" stroke-width="5"/>' % (x, y, x, y + 8))
    return "".join(out)


def tubeglue(c, d, a, lab):
    return ('<path d="M150 90 h100 v200 l-20 30 h-60 l-20 -30 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="185" y="60" width="30" height="32" fill="#3a3f42"/><rect x="165" y="150" width="70" height="80" fill="#ffffff" opacity=".85"/>') % (a, _shade(a, .7))


def rail(c, d, a, lab):
    return ('<path d="M50 160 h300 v60 h-300 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<path d="M70 160 v60 M110 160 v60 M150 160 v60 M190 160 v60 M230 160 v60 M270 160 v60 M310 160 v60" stroke="%s" stroke-width="3"/>') % (c, d, d)


def smallpart(c, d, a, lab):
    return ('<circle cx="160" cy="200" r="40" fill="%s" stroke="%s" stroke-width="3"/><circle cx="250" cy="200" r="40" fill="%s" stroke="%s" stroke-width="3"/>') % (c, d, c, d)


def cushion(c, d, a, lab):
    return '<path d="M120 120 q80 -30 160 0 q20 80 0 160 q-80 30 -160 0 q-20 -80 0 -160 z" fill="%s" stroke="%s" stroke-width="3"/>' % (c, d)


def mat(c, d, a, lab):
    return ('<path d="M60 230 L150 140 H340 L250 230 Z" fill="#dfe9ee" stroke="#9aa0a6" stroke-width="3" opacity=".9"/>'
            '<path d="M140 150 h60 v-20 h40 v20" fill="none" stroke="#9aa0a6" stroke-width="3"/>')


def bin_(c, d, a, lab):
    return ('<path d="M120 120 h160 l-18 210 h-124 z" fill="%s" stroke="%s" stroke-width="3"/>'
            '<rect x="110" y="105" width="180" height="22" rx="6" fill="%s"/>') % (c, d, _shade(c, .8))


def bag(c, d, a, lab):
    return ('<path d="M120 130 q80 -40 160 0 l20 200 h-200 z" fill="%s" stroke="%s" stroke-width="3"/>') % (c if not _light(c) else "#dfe9ee", d)


def _wrap(text, n):
    words, lines, cur = (text or "").split(), [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) > n:
            if cur:
                lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w) if cur else w
    if cur:
        lines.append(cur)
    return lines


def package(c, d, a, lab, brand="", wide=False):
    """A printed retail carton: the brand and the product name on the front, like a photograph of the box."""
    face = c if not _light(c) else "#f7f5ef"
    ink = "#ffffff" if not _light(face) else "#24303a"
    x0, x1 = (80, 320) if wide else (110, 290)
    top = ('<path d="M%d 140 l30 -36 h%d l-30 36 z" fill="%s" stroke="%s" stroke-width="3"/>'
           '<path d="M%d 140 l30 -36 v190 l-30 36 z" fill="%s" stroke="%s" stroke-width="3"/>') % (
        x0, x1 - x0, _shade(face, 1.15) if not _light(face) else "#ffffff", d, x1, _shade(face, .78), d)
    front = '<rect x="%d" y="140" width="%d" height="190" fill="%s" stroke="%s" stroke-width="3"/>' % (x0, x1 - x0, face, d)
    band = '<rect x="%d" y="150" width="%d" height="26" fill="%s"/>' % (x0 + 8, x1 - x0 - 16, a)
    name = lab.split(",")[0]
    lines = _wrap(name, 14 if not wide else 20)[:3]
    txt = '<text x="%d" y="168" font-family="Lato, Arial, sans-serif" font-size="13" font-weight="800" fill="#fff" letter-spacing="1">%s</text>' % (
        x0 + 16, esc((brand or "").upper()[:22]))
    for i, ln in enumerate(lines):
        txt += '<text x="%d" y="%d" font-family="Lato, Arial, sans-serif" font-size="19" font-weight="700" fill="%s">%s</text>' % (
            x0 + 16, 210 + i * 24, ink, esc(ln))
    extra = lab.split(",")[1].strip() if "," in lab else ""
    if extra:
        txt += ('<rect x="%d" y="288" rx="5" width="%d" height="28" fill="%s" opacity=".92"/><text x="%d" y="308" font-family="Lato, Arial, sans-serif" '
                'font-size="15" font-weight="700" fill="#fff">%s</text>') % (x0 + 14, min(x1 - x0 - 28, 10 * len(extra[:18]) + 18), _shade(a, .8), x0 + 22, esc(extra[:18]))
    return top + front + band + txt


PACKAGED = {"tissue", "towelcase", "snackbox", "teabox", "podbox", "sticks", "wipes", "linerbox", "mask", "earplugs", "foam", "smallbox",
            "labels", "glovebox", "coincell", "filebox", "box"}

SHAPES = {
    "chair": chair, "stool": stool, "stackchair": stackchair, "sofa": sofa, "ottoman": ottoman, "mat": mat,
    "caster": smallpart, "cushion": cushion, "standdesk": standdesk, "deskframe": standdesk, "desk": desk,
    "table": table, "bench": desk, "screen": screen, "desktop": desk, "cabinet": cabinet, "lateral": lateral,
    "pedestal": pedestal, "bookcase": bookcase, "cabinet2": cabinet, "locker": locker, "shelf": shelf, "bin": bin_,
    "pen": pen, "marker": marker, "notebook": notebook, "pad": pad, "notes": notes, "stapler": stapler,
    "punch": stapler, "smallbox": box, "organizer": tray, "riser": laptop, "tray": tray, "labels": box,
    "labeltape": roll, "device": device, "carton": carton, "ream": ream, "toner": toner, "ink": ink,
    "envelope": envelope, "mailer": envelope, "roll": roll, "monitorarm": monitorarm, "monitorarm2": monitorarm2,
    "laptopstand": laptop, "dock": device, "hub": device, "cable": cable, "adapter": cable, "keyboard": keyboard,
    "mouse": mouse, "headset": headset, "speaker": device, "powerstrip": powerstrip, "grommet": smallpart,
    "ups": appliance, "bulb": bulb, "tube": tube, "panel": panel, "pendant": tube, "wallpack": panel, "lamp": lamp,
    "floorlamp": floorlamp, "cord": cable, "reel": roll, "battery": battery, "coincell": smallpart,
    "coffee": coffee, "podbox": box, "teabox": box, "cup": cup, "lid": cup, "sticks": box, "can": can,
    "bottle": bottle, "snackbox": box, "kettle": mug, "brewer": appliance, "microwave": appliance,
    "fridge": appliance, "dispenser": appliance, "mug": mug, "flatware": tool, "tumbler": cup, "spray": spray,
    "aerosol": spray, "jug": jug, "wipes": box, "towelcase": box, "tissue": box, "towelbox": box, "bin32": bin_,
    "basket": bin_, "linerbox": box, "stepcan": bin_, "mop": mop, "bucket": bin_, "broom": mop, "wetsign": sign,
    "glovebox": glove, "firstaid": firstaid, "cabinetbox": firstaid, "extinguisher": extinguisher, "pouch": firstaid,
    "alarm": smallpart, "hardhat": hardhat, "vest": cushion, "glasses": smallpart, "glove": glove, "mask": box,
    "earplugs": box, "earmuff": headset, "exitsign": exitsign, "doorsign": sign, "tape": roll, "nameplate": sign,
    "box": carton, "filebox": carton, "tapegun": stapler, "bubble": roll, "bag": bag, "foam": box, "film": roll,
    "filmtool": tool, "blanket": cushion, "dolly": dolly, "handtruck": handtruck, "panelcart": handtruck,
    "screws": screws, "drill": drill, "screwdriver": tool, "hexkeys": tool, "knife": tool, "level": rail,
    "tapemeasure": device, "mallet": tool, "bits": screws, "toolbattery": battery, "ties": cable,
    "cabletray": rail, "raceway": rail, "spine": rail, "caulk": tubeglue, "glue": tubeglue,
}


def product_svg(p, size=400, badge=None):
    """The drawing of one product row (needs shape, color_hex, accent_hex, name, brand name optional)."""
    c = p.get("color_hex") or "#6a7280"
    a = p.get("accent_hex") or "#e8742c"
    d = _shade(c, .62) if not _light(c) else "#9aa0a6"
    fn = SHAPES.get(p.get("shape") or "", box)
    try:
        if p.get("shape") in PACKAGED:
            body = package(c, d, a, p.get("name") or "", p.get("brand_name") or "", wide=p.get("shape") in ("box", "filebox", "towelcase"))
        else:
            body = fn(c, d, a, p.get("variant") or p.get("name") or "")
    except Exception:  # a drawing bug must never break a page
        body = box(c, d, a, "")
    extra = ""
    if badge:
        extra = ('<rect x="14" y="14" rx="6" width="%d" height="30" fill="#e8742c"/><text x="26" y="35" font-size="17" '
                 'font-family="Lato, Arial, sans-serif" font-weight="700" fill="#fff">%s</text>') % (len(badge) * 11 + 24, esc(badge))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 400" width="%d" height="%d" role="img" aria-label="%s">'
            '<rect width="400" height="400" fill="%s"/><ellipse cx="200" cy="356" rx="150" ry="16" fill="#000" opacity=".07"/>'
            '%s%s</svg>') % (size, size, esc(p.get("name") or "Product picture"), BG, body, extra)
