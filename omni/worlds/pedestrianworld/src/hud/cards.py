# Pedestrian world's glasses HUD widgets (visual only): turn guidance, mini-map, arrival, status, warnings; nothing names a street or building
"""The walker's glasses HUD, drawn on a captured frame (Pillow, NumPy). The call's HUD frame
(``src/call/hudframe.py``) draws with it.

In plain words: the smart home's notification card (``glass.card``) plus the things a walking-navigation app adds:
a turn arrow with its distance, a small heading-up map, the arrival time, the phone's battery and signal, a safety
warning. Nothing names a street or a building. Each sits in its own fixed zone of the
glass (``layout.ZONES``) so the street ahead is never hidden.

Every widget is a pure function of the frame, the pose (``geo.Pose``) and its own data: the same inputs draw the same
pixels, at 1 frame a second for the assistant or 24 for a person's video.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .geo import CityMap, Pose, Route
from .glass import (CHARCOAL, TONES, font, glass, icon_tile, lean, popup_card,
                    text_shadowed, wrap)

# the frost of every pedestrian pane: the smart home's light frost
TONE = "light"

# app colours (the icon tile). (version 3) neutral everywhere colour would only decorate: charcoal and
# grey tiles, the glyph tells the app apart; colour stays only where it means something (amber for a reroute or a
# caution, red for "don't walk")
APP_RGB = {"messages": CHARCOAL, "maps": CHARCOAL, "transit": CHARCOAL, "ad": (120, 120, 124), "place": CHARCOAL,
           "safety": (222, 52, 64), "phone": CHARCOAL, "reroute": (232, 150, 20)}
AMBER = (255, 184, 92)
RED = (255, 92, 104)
MINT = (96, 220, 150)


# ------------------------------------------------------------------ glyphs (drawn, white on transparent, square)
def glyph(kind: str, px: int = 208) -> Image.Image:
    """A white icon drawn at ``px`` square: turn arrows, the reroute loop, a bus, a hand (don't walk), a bike, a
 warning triangle, a shop, a speech bubble, a megaphone (ad)."""
    S = px
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = max(4, S // 11)
    white = (255, 255, 255, 255)

    def head(tip, ang, size):
        a = math.radians(ang)
        l, r = a + math.radians(150), a - math.radians(150)
        d.polygon([tip, (tip[0] + size * math.cos(l), tip[1] + size * math.sin(l)),
                   (tip[0] + size * math.cos(r), tip[1] + size * math.sin(r))], fill=white)

    if kind in ("right", "left"):
        sgn = 1 if kind == "right" else -1
        x0 = S * (0.38 if sgn > 0 else 0.62)
        d.line([(x0, S * 0.88), (x0, S * 0.42)], fill=white, width=w)
        d.arc([x0 - (0 if sgn > 0 else S * 0.24), S * 0.30, x0 + (S * 0.24 if sgn > 0 else 0), S * 0.54], 180 if sgn > 0 else 270,
              270 if sgn > 0 else 360, fill=white, width=w)
        y = S * 0.30 + w / 2
        x1 = S * (0.74 if sgn > 0 else 0.26)
        d.line([(x0 + sgn * S * 0.12, y), (x1, y)], fill=white, width=w)
        head((x1 + sgn * S * 0.10, y), 0 if sgn > 0 else 180, S * 0.2)
    elif kind == "straight":
        d.line([(S / 2, S * 0.88), (S / 2, S * 0.30)], fill=white, width=w)
        head((S / 2, S * 0.14), -90, S * 0.2)
    elif kind == "reroute":
        # a loop arrow: three quarters of a circle, the head at its end, pointing on clockwise
        box = [S * 0.22, S * 0.22, S * 0.78, S * 0.78]
        d.arc(box, 150, 420, fill=white, width=w)
        a = math.radians(420)
        rr = S * 0.28
        tip = (S / 2 + rr * math.cos(a), S / 2 + rr * math.sin(a))
        head((tip[0] - S * 0.04, tip[1] + S * 0.07), 420 + 90, S * 0.2)
    elif kind == "arrive":
        d.ellipse([S * 0.3, S * 0.14, S * 0.7, S * 0.54], outline=white, width=w)
        d.polygon([(S * 0.33, S * 0.44), (S * 0.67, S * 0.44), (S * 0.5, S * 0.86)], fill=white)
        d.ellipse([S * 0.43, S * 0.27, S * 0.57, S * 0.41], fill=(0, 0, 0, 0))
    elif kind == "bus":
        d.rounded_rectangle([S * 0.24, S * 0.16, S * 0.76, S * 0.78], radius=S * 0.08, outline=white, width=w)
        d.line([(S * 0.26, S * 0.48), (S * 0.74, S * 0.48)], fill=white, width=w // 2 + 2)
        for cx in (0.34, 0.66):
            d.ellipse([S * cx - S * 0.05, S * 0.6, S * cx + S * 0.05, S * 0.7], fill=white)
        d.line([(S * 0.32, S * 0.80), (S * 0.32, S * 0.88)], fill=white, width=w)
        d.line([(S * 0.68, S * 0.80), (S * 0.68, S * 0.88)], fill=white, width=w)
    elif kind == "hand":
        for k, (cx, top) in enumerate(((0.34, 0.26), (0.45, 0.18), (0.56, 0.18), (0.67, 0.26))):
            d.rounded_rectangle([S * cx - S * 0.045, S * top, S * cx + S * 0.045, S * 0.56], radius=S * 0.045, fill=white)
        d.rounded_rectangle([S * 0.29, S * 0.46, S * 0.72, S * 0.84], radius=S * 0.12, fill=white)
        d.rounded_rectangle([S * 0.18, S * 0.48, S * 0.30, S * 0.66], radius=S * 0.06, fill=white)
    elif kind == "bike":
        for cx in (0.28, 0.72):
            d.ellipse([S * cx - S * 0.17, S * 0.48, S * cx + S * 0.17, S * 0.82], outline=white, width=w // 2 + 2)
        d.line([(S * 0.28, S * 0.65), (S * 0.45, S * 0.40), (S * 0.62, S * 0.40), (S * 0.72, S * 0.65)], fill=white, width=w // 2 + 2)
        d.line([(S * 0.45, S * 0.40), (S * 0.52, S * 0.65), (S * 0.28, S * 0.65)], fill=white, width=w // 2 + 2)
        d.line([(S * 0.60, S * 0.30), (S * 0.62, S * 0.40)], fill=white, width=w // 2 + 2)
    elif kind == "warn":
        d.polygon([(S / 2, S * 0.14), (S * 0.88, S * 0.84), (S * 0.12, S * 0.84)], outline=white, width=w)
        d.line([(S / 2, S * 0.38), (S / 2, S * 0.62)], fill=white, width=w)
        d.ellipse([S / 2 - w * 0.7, S * 0.70, S / 2 + w * 0.7, S * 0.70 + w * 1.4], fill=white)
    elif kind == "shop":
        d.rectangle([S * 0.22, S * 0.44, S * 0.78, S * 0.84], outline=white, width=w // 2 + 2)
        d.polygon([(S * 0.16, S * 0.44), (S * 0.84, S * 0.44), (S * 0.76, S * 0.20), (S * 0.24, S * 0.20)], fill=white)
        d.rectangle([S * 0.42, S * 0.60, S * 0.58, S * 0.84], fill=white)
    elif kind == "chat":
        d.rounded_rectangle([S * 0.16, S * 0.2, S * 0.84, S * 0.68], radius=S * 0.14, fill=white)
        d.polygon([(S * 0.3, S * 0.64), (S * 0.46, S * 0.66), (S * 0.26, S * 0.84)], fill=white)
    elif kind == "ad":
        d.polygon([(S * 0.2, S * 0.42), (S * 0.62, S * 0.2), (S * 0.62, S * 0.8), (S * 0.2, S * 0.58)], fill=white)
        d.rectangle([S * 0.26, S * 0.56, S * 0.38, S * 0.80], fill=white)
        d.arc([S * 0.6, S * 0.34, S * 0.86, S * 0.66], -60, 60, fill=white, width=w // 2 + 2)
    return im


# ------------------------------------------------------------------ the notification slot (Smart home world's card)
def notification(img: Image.Image, app: str, title: str, body: str, style: str = "messages", tone: str = TONE,
                 meta: str = "now", cover: Optional[np.ndarray] = None) -> Image.Image:
    """Smart home world's card in Smart home world's place (top right), with a drawn glyph for the app kind."""
    from .glass import card
    g = {"messages": "chat", "transit": "bus", "ad": "ad", "place": "shop", "reroute": "reroute", "safety": "warn"}.get(style)
    return card(img, app, title, body, tone=tone, icon_rgb=APP_RGB.get(style, CHARCOAL),
                icon=glyph(g) if g else None, meta=meta, cover=cover)


# ------------------------------------------------------------------ turn guidance (top left)
def guidance(img: Image.Image, arrow: str, distance: str, line: str, sub: str = "", tone: str = TONE,
             icon_rgb=None, cover: Optional[np.ndarray] = None, scale: int = 2) -> Image.Image:
    """The turn card: a big arrow tile, the distance in bold, the instruction under it. Mirrors the notification
 card's size and lean on the left of the glass, so the two never meet."""
    W = 400 * scale
    fb = font(18 * scale, "Regular")
    tx = (22 + 72 + 18) * scale
    lines = wrap(line, fb, W - tx - 20 * scale, 2)
    H = (88 + 24 * len(lines) + (22 if sub else 0)) * scale
    c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(c)
    isz = 72 * scale
    c.alpha_composite(icon_tile(isz, icon_rgb or APP_RGB["maps"], 18 * scale), (22 * scale, 20 * scale))
    c.alpha_composite(glyph(arrow, isz), (22 * scale, 20 * scale))
    d.text((tx, 16 * scale), "MAPS", font=font(14 * scale, "Bold"), fill=(255, 255, 255, 185))
    text_shadowed(d, (tx, 34 * scale), distance, font(30 * scale, "Bold"))
    for i, ln in enumerate(lines):
        d.text((tx, (74 + 24 * i) * scale), ln, font=fb, fill=(255, 255, 255, 235))
    if sub:
        d.text((tx, (74 + 24 * len(lines)) * scale), sub, font=font(15 * scale, "Medium"), fill=(255, 255, 255, 180))
    Wf, Hf = img.size
    k = 0.85 * Wf / 1280.0
    cw, ch = W / scale * k, H / scale * k
    cx, cy = cw / 2 + 28 * Wf / 1280.0, ch / 2 + 26 * Hf / 720.0
    return glass(img, lean(cx, cy, cw, ch, 0.03, yaw=-0.03), c, radius_frac=0.14, cover=cover, **TONES[tone])


# ------------------------------------------------------------------ the mini-map (bottom right)
# (version 3, "the usual off-white and beige tones", no accent colour anywhere on the map)
MAP_LAND = (243, 239, 231)        # inside the blocks, where the map draws nothing else: off-white
MAP_BUILDING = (232, 225, 212)    # building footprints: light beige
MAP_BUILDING_EDGE = (212, 203, 188)
MAP_CASING = (192, 188, 182)      # the soft grey edge of every road
MAP_ROUTE = (52, 52, 56)          # the route ahead and the walker's arrow: charcoal
MAP_WALKED = (168, 168, 168)      # the route already walked: a lighter grey
MAP_AREA = {"road": (255, 255, 255), "crossing": (238, 238, 236), "pavement": (236, 224, 202), "median": (226, 224, 216),
            "plaza": (236, 228, 212), "pedestrian_plaza": (236, 228, 212), "park": (202, 222, 188), "water": (180, 210, 226)}


# the project's mini-map choices. "today" is the old design (grey arrow, 200 m, heading-up); A to D are the blue-dot
# variants. B is the default; "today" is kept as the old map.
MM_BLUE = (26, 115, 232)          # the familiar GPS dot
MM_BLUE_ROUTE = (37, 99, 235)     # the route line (variants B to D)
MM_BLUE_WALKED = (150, 178, 226)  # the route already walked (variants B to D)
MM_PIN = (234, 67, 53)            # the destination pin
MM_TEXT = (74, 70, 64)            # street names
MM_VARIANTS = {
    "today": dict(radius=200.0, up="heading", route="charcoal", dot="arrow", pin=False, names=False),
    "A": dict(radius=200.0, up="heading", route="charcoal", dot="blue", pin=False, names=False),
    "B": dict(radius=90.0, up="north", route="blue", dot="blue", pin=True, names=False),
    "C": dict(radius=90.0, up="heading", route="blue", dot="blue", pin=True, names=False),
    "D": dict(radius=90.0, up="north", route="blue", dot="blue", pin=True, names=True),
}


def mm_variant(name: Optional[str]) -> dict:
    """The settings of a mini-map variant; None or "today" is the design in use."""
    key = "B" if name in (None, "") else ("today" if name == "today" else str(name).upper())   # the project picked B (close, north-up, blue route, red pin) as the default; "today" keeps the old map
    if key not in MM_VARIANTS:
        raise ValueError(f"unknown minimap variant {name!r}: one of {sorted(MM_VARIANTS)}")
    return MM_VARIANTS[key]


HEADING_CONE = False   # the cone gave the heading away


def _blue_dot(c: Image.Image, R: float, S: int, bearing_up: float) -> None:
    """The GPS dot: a pale halo and a white-rimmed blue disk (no heading cone)."""
    D = c.size[0]
    lay = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lay)
    a0 = math.radians(bearing_up - 90)   # image angle of the walking direction (0 = right, clockwise)
    # no heading cone: it showed the agent which way the user faces, the very thing the world
    # measures (the tools never say it either). The dot is a position only. HEADING_CONE = True draws the old cone back.
    if HEADING_CONE:
        for i in range(10):              # a cone that fades out: stacked wedges, shorter ones brighter
            ln = (46 - i * 4.2) * S
            ld.pieslice([R - ln, R - ln, R + ln, R + ln], math.degrees(a0) - 32, math.degrees(a0) + 32, fill=MM_BLUE + (32,))
    ld.ellipse([R - 17 * S, R - 17 * S, R + 17 * S, R + 17 * S], fill=MM_BLUE + (46,))
    ld.ellipse([R - 10.5 * S, R - 10.5 * S, R + 10.5 * S, R + 10.5 * S], fill=(0, 0, 0, 60))   # a soft shadow under the rim
    c.alpha_composite(lay)
    d = ImageDraw.Draw(c)
    d.ellipse([R - 9 * S, R - 9 * S, R + 9 * S, R + 9 * S], fill=(255, 255, 255, 255))
    d.ellipse([R - 6.5 * S, R - 6.5 * S, R + 6.5 * S, R + 6.5 * S], fill=MM_BLUE + (255,))


def _pin(c: Image.Image, at: tuple, S: int) -> None:
    """A destination pin (a red teardrop with a white eye), its point at ``at``."""
    x, y = at
    r = 8 * S
    d = ImageDraw.Draw(c)
    cy = y - 2.1 * r
    d.polygon([(x, y), (x - 0.86 * r, cy + 0.5 * r), (x + 0.86 * r, cy + 0.5 * r)], fill=MM_PIN + (255,), outline=(255, 255, 255, 255), width=S)
    d.ellipse([x - r, cy - r, x + r, cy + r], fill=MM_PIN + (255,), outline=(255, 255, 255, 255), width=S)
    d.polygon([(x, y - S), (x - 0.84 * r, cy + 0.5 * r), (x + 0.84 * r, cy + 0.5 * r)], fill=MM_PIN + (255,))
    d.ellipse([x - 0.38 * r, cy - 0.38 * r, x + 0.38 * r, cy + 0.38 * r], fill=(255, 255, 255, 255))


def _street_names(c: Image.Image, city: CityMap, pose: Pose, to_px, R: float, k: float, S: int, h: float, up: str) -> None:
    """Up to four of the nearest street names in small text along the street, upright, with a pale halo."""
    cands = {}
    for name, line in city.streets:
        for p, q in zip(line, line[1:]):
            n = max(1, int(math.dist(p, q) // 8))
            for i in range(n + 1):
                pt = (p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)
                u, v = to_px(pt)
                r = math.hypot(u - R, v - R)
                if 0.34 * R <= r <= 0.74 * R:
                    ang = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
                    u2, v2 = to_px(q)
                    u1, v1 = to_px(p)
                    sa = math.degrees(math.atan2(v2 - v1, u2 - u1))
                    if name not in cands or r < cands[name][0]:
                        cands[name] = (r, u, v, sa)
    f = font(int(10.5 * S), "SemiBold")
    placed = []
    for name, (r, u, v, sa) in sorted(cands.items(), key=lambda kv: kv[1][0]):
        if any(math.hypot(u - pu, v - pv) < 44 * S for pu, pv in placed):
            continue
        placed.append((u, v))
        sa = (sa + 90) % 180 - 90          # keep the text upright: its angle in -90..90
        w = int(f.getlength(name)) + 8 * S
        t = Image.new("RGBA", (w, 18 * S), (0, 0, 0, 0))
        ImageDraw.Draw(t).text((4 * S, 9 * S), name, font=f, fill=MM_TEXT + (255,), anchor="lm", stroke_width=int(2.2 * S),
                               stroke_fill=(250, 247, 240, 235))
        ImageDraw.Draw(t).text((4 * S, 9 * S), name, font=f, fill=MM_TEXT + (255,), anchor="lm")
        t = t.rotate(-sa, expand=True, resample=Image.BICUBIC)
        c.alpha_composite(t, (int(u - t.size[0] / 2), int(v - t.size[1] / 2)))
        if len(placed) >= 4:
            break


def minimap(img: Image.Image, pose: Pose, city: CityMap, route: Route, radius_m: float = 200.0, diameter: int = 220,
            cover: Optional[np.ndarray] = None, heading: Optional[float] = None, tone: str = "home",
            variant: Optional[str] = None, zoom: float = 1.0) -> Image.Image:
    """A round, heading-up map in the lower right: streets and pavements, the blocks, the route ahead in charcoal
 (the part walked in a lighter grey) and the walker's arrow in the middle. No words on it: no street names, no
 landmarks, no north letter. 220 pixels across, 200 m to its rim: about two to three Midtown
 blocks each way. ``variant``: None or "today" is that design; "A" to "D" see ``MM_VARIANTS``."""
    V = mm_variant(variant)
    radius_m = V["radius"] * float(zoom or 1.0)   # the variant's zoom ("today" is 200 m, as above); zoom_map "in" scales it
    S = 4
    D = diameter * S
    R = D / 2
    k = R / radius_m
    walk = heading if heading is not None else pose.bearing
    h = math.radians(walk if V["up"] == "heading" else 0.0)   # north-up variants do not turn the map

    def to_px(q):
        e, n = q[0] - pose.x, -(q[1] - pose.z)
        u = e * math.cos(h) - n * math.sin(h)
        v = -(e * math.sin(h) + n * math.cos(h))
        return (R + u * k, R + v * k)

    def near(ring):
        return any(math.hypot(q[0] - pose.x, q[1] - pose.z) < radius_m * 1.6 for q in ring)

    c = Image.new("RGBA", (D, D), MAP_LAND + (244,))
    d = ImageDraw.Draw(c)
    for kind in ["pavement", "median", "park", "plaza", "pedestrian_plaza", "water"]:
        for ring in city.areas.get(kind, []):
            if near(ring):
                d.polygon([to_px(q) for q in ring], fill=MAP_AREA[kind] + (244,))
    for ring in city.feet:
        if near(ring):
            d.polygon([to_px(q) for q in ring], fill=MAP_BUILDING + (250,), outline=MAP_BUILDING_EDGE + (255,))
    roads = [[to_px(q) for q in ring] for kind in ("road", "crossing") for ring in city.areas.get(kind, []) if near(ring)]
    for ring in roads:  # the soft grey casing first, then the white roads over it
        d.line(ring + ring[:1], fill=MAP_CASING + (255,), width=3 * S, joint="curve")
    for kind in ("road", "crossing"):
        for ring in city.areas.get(kind, []):
            if near(ring):
                d.polygon([to_px(q) for q in ring], fill=MAP_AREA[kind] + (255,))
    # the route: walked part faint, the rest bright with a white casing
    _, along = route.locate(pose.x, pose.z)
    ahead, done = [], []
    for i, (a, b) in enumerate(zip(route.pts, route.pts[1:])):
        (ahead if route.cum[i + 1] > along else done).append((a, b))
    blue = V["route"] == "blue"   # variants B to D draw the route as a blue line (A keeps charcoal)
    for a, b in done:
        d.line([to_px(a), to_px(b)], fill=(MM_BLUE_WALKED if blue else MAP_WALKED) + (255,), width=4 * S)
    seg = []
    for a, b in ahead:
        seg += [to_px(a), to_px(b)]
    if seg:
        d.line(seg, fill=(255, 255, 255, 255), width=8 * S, joint="curve")
        d.line(seg, fill=(MM_BLUE_ROUTE if blue else MAP_ROUTE) + (255,), width=5 * S, joint="curve")
    if V["names"]:   # variant D
        _street_names(c, city, pose, to_px, R, k, S, h, V["up"])
    if V["pin"] and len(route.pts) >= 2 and ahead:   # the destination pin, on the rim when it is out of view
        u, v = to_px(route.pts[-1])
        r = math.hypot(u - R, v - R)
        lim = R - 20 * S
        if r > lim:
            u, v = R + (u - R) * lim / r, R + (v - R) * lim / r
        _pin(c, (u, v), S)
    if V["dot"] == "blue":   # the user's location as the familiar blue GPS dot with a soft heading cone
        _blue_dot(c, R, S, 0.0 if V["up"] == "heading" else float(walk))
    else:
        # the walker: a white-rimmed charcoal arrow, pointing up (heading-up) [today's design]
        halo = Image.new("RGBA", (D, D), (0, 0, 0, 0))  # blended, not written (ImageDraw would punch the map's alpha)
        ImageDraw.Draw(halo).ellipse([R - 16 * S, R - 16 * S, R + 16 * S, R + 16 * S], fill=(90, 90, 96, 60))
        c.alpha_composite(halo)
        d.polygon([(R, R - 11 * S), (R + 8 * S, R + 9 * S), (R, R + 4 * S), (R - 8 * S, R + 9 * S)],
                  fill=MAP_ROUTE + (255,), outline=(255, 255, 255, 255), width=3 * S)
    circle = Image.new("L", (D, D), 0)
    ImageDraw.Draw(circle).ellipse([0, 0, D - 1, D - 1], fill=255)
    c.putalpha(Image.fromarray(np.minimum(np.asarray(c.split()[3]), np.asarray(circle))))
    c = c.resize((diameter * 2, diameter * 2), Image.LANCZOS)
    m = circle.resize((diameter * 2, diameter * 2), Image.LANCZOS)
    Wf, Hf = img.size
    cx, cy = Wf - diameter / 2 - 28, Hf - diameter / 2 - 24
    quad = np.array([[cx - diameter / 2, cy - diameter / 2], [cx + diameter / 2, cy - diameter / 2],
                     [cx + diameter / 2, cy + diameter / 2], [cx - diameter / 2, cy + diameter / 2]])
    return glass(img, quad, c, mask=m, blur=12, shadow=0.3, cover=cover, **TONES[tone])


# ------------------------------------------------------------------ pills: arrival, status, warnings
def pill(img: Image.Image, at: tuple, text: str, sub: str = "", dot=None, icon: Optional[str] = None,
         tone: str = TONE, anchor: str = "left", cover: Optional[np.ndarray] = None, big: bool = False,
         battery: Optional[float] = None, bars: Optional[int] = None, icon_rgb=None) -> Image.Image:
    """Smart home world's status pill (a small glass pill), as a builder: an optional dot or glyph, bold text, a dimmer sub
 text, and the phone's battery and signal drawn as icons. ``at`` is the pill's left (or right, or centre) edge
 and top."""
    S = 2
    f1, f2 = font((22 if big else 17) * S, "SemiBold" if not big else "Bold"), font((16 if big else 15) * S, "Medium")
    h = (50 if big else 40) * S
    lead = 0
    if dot is not None or icon:
        lead = (40 if big else 30) * S
    extra = 0
    if battery is not None:
        extra += 46 * S
    if bars is not None:
        extra += 30 * S
    w = int(18 * S + lead + f1.getlength(text) + (f2.getlength(sub) + 14 * S if sub else 0) + extra + 22 * S)
    c = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(c)
    x = 18 * S
    if icon:
        gs = int(h * 0.62)
        if icon_rgb is not None:
            c.alpha_composite(icon_tile(int(h * 0.74), icon_rgb, int(h * 0.2)), (x - 8 * S, int(h * 0.13)))
            gs = int(h * 0.56)
        g = glyph(icon, gs)
        c.alpha_composite(g, (x - 4 * S + (int(h * 0.62) - gs) // 2, int(h * 0.19) + (int(h * 0.62) - gs) // 2))
    elif dot is not None:
        d.ellipse([x, h / 2 - 6 * S, x + 12 * S, h / 2 + 6 * S], fill=tuple(dot) + (255,))
    x += lead
    ty = h / 2 - f1.size * 0.62
    text_shadowed(d, (x, ty), text, f1)
    x += f1.getlength(text)
    if sub:
        d.text((x + 14 * S, h / 2 - f2.size * 0.6), sub, font=f2, fill=(255, 255, 255, 200))
        x += f2.getlength(sub) + 14 * S
    if bars is not None:
        x += 12 * S
        for i in range(4):
            bh = (5 + 4 * i) * S
            col = (255, 255, 255, 240) if i < bars else (255, 255, 255, 70)
            d.rectangle([x + i * 6 * S, h / 2 + 8 * S - bh, x + i * 6 * S + 3 * S, h / 2 + 8 * S], fill=col)
        x += 26 * S
    if battery is not None:
        x += 10 * S
        d.rounded_rectangle([x, h / 2 - 8 * S, x + 30 * S, h / 2 + 8 * S], radius=3 * S, outline=(255, 255, 255, 230), width=2 * S)
        d.rectangle([x + 30 * S, h / 2 - 3 * S, x + 33 * S, h / 2 + 3 * S], fill=(255, 255, 255, 230))
        fill = AMBER if battery <= 0.2 else MINT
        d.rectangle([x + 3 * S, h / 2 - 5 * S, x + 3 * S + int(24 * S * max(0.05, battery)), h / 2 + 5 * S], fill=fill + (255,))
    wf, hf = w / S, h / S
    x0 = at[0] if anchor == "left" else at[0] - wf if anchor == "right" else at[0] - wf / 2
    quad = np.array([[x0, at[1]], [x0 + wf, at[1]], [x0 + wf, at[1] + hf], [x0, at[1] + hf]], dtype=float)
    return glass(img, quad, c, radius_frac=0.5, blur=12, shadow=0.25, cover=cover, **TONES[tone])


def edge_glow(img: Image.Image, side: str, rgb=RED, strength: float = 0.55) -> Image.Image:
    """A soft coloured glow along one edge of the glass: where a hazard is (a cyclist from the left)."""
    W, H = img.size
    a = np.zeros((H, W), np.float32)
    xs = np.arange(W, dtype=np.float32)
    ramp = np.clip(1 - (xs if side == "left" else (W - 1 - xs)) / (W * 0.14), 0, 1) ** 2
    a[:] = ramp[None, :]
    lay = Image.new("RGBA", (W, H), tuple(rgb) + (0,))
    lay.putalpha(Image.fromarray((a * 255 * strength).astype(np.uint8)))
    out = img.convert("RGBA")
    out.alpha_composite(lay)
    return out.convert("RGB")


def warning(img: Image.Image, title: str, body: str, icon: str = "hand", side: Optional[str] = None,
            level: str = "alert", tone: str = TONE, cover: Optional[np.ndarray] = None) -> Image.Image:
    """A safety warning: a light glass pill at the top centre with a red (or amber, ``level`` "caution") icon tile,
 plus a glow on the hazard's side."""
    col = (222, 52, 64) if level == "alert" else (232, 150, 20)
    if side:
        img = edge_glow(img, side, RED if level == "alert" else AMBER)
    return pill(img, (img.size[0] / 2, 26), title, body, icon=icon, tone=tone, anchor="centre", big=True, cover=cover,
                icon_rgb=col)


# no pinned place cards, street-name labels or landmark names: the HUD tags nothing in the city.
# Place news comes as a notification card (``notification``, style "place") in the top right slot.
