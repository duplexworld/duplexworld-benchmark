# glasses layers on the frame the assistant gets: the glass vignette, a notification card, the user's pointing hand
"""What the assistant sees in a call: the user's smart glasses. The AI2-THOR frame is the
user's eyes (eye height, following where they look); this module draws the glasses' own layers on it:

- ``vignette``: the soft darkening at the glass's edge (always);
- a notification card (V1, V2): a frosted glass card in the top right of the view for its ``show_s`` seconds, an app
 line, a bold title and one body line (the look of ``scripts/glasses_ui_hw.py``
 page);
- the user's hand (V3): an index finger pointing at a device, the other fingers curled, coming in from the lower edge
 on the side of the device it points at, its tip just short of the device's instance-mask anchor.

The glass material, card, warp and vignette are copied from ``scripts/glasses_ui_hw.py`` (itself copied from
PianoWorld's ``src/piano/glasses_ui.py``), unchanged in look; the hand is new. Drawing only (Pillow, NumPy).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

INTER = Path(__file__).resolve().parents[2] / "data" / "fonts" / "inter" / "Inter-var.ttf"
LAVENDER_DEEP = (122, 86, 230)
INK = (255, 255, 255)
SKIN = (226, 178, 148)
SKIN_DARK = (176, 124, 98)
SLEEVE = (54, 58, 78)


def font(px: int, weight: str = "SemiBold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(INTER), px)
    f.set_variation_by_name(weight)
    return f


# ------------------------------------------------------------------ copied from scripts/glasses_ui_hw.py
def homography(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    A = []
    for (x, y), (u, v) in zip(src, dst):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.asarray(A, dtype=np.float64))
    H = vt[-1].reshape(3, 3)
    return H / H[2, 2]


def warp(content: Image.Image, quad: np.ndarray, size) -> Image.Image:
    w, h = content.size
    rect = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float64)
    Hinv = homography(np.asarray(quad, dtype=np.float64), rect)
    coeffs = (Hinv / Hinv[2, 2]).flatten()[:8]
    return content.transform(size, Image.PERSPECTIVE, tuple(coeffs), Image.BICUBIC)


def lean(cx: float, cy: float, w: float, h: float, lean_frac: float = 0.06, yaw: float = 0.0) -> np.ndarray:
    t = w * lean_frac / 2
    l_h, r_h = h * (1 - max(0.0, yaw)), h * (1 + min(0.0, yaw))
    return np.array([[cx - w / 2 + t, cy - l_h / 2], [cx + w / 2 - t, cy - r_h / 2],
                     [cx + w / 2, cy + r_h / 2], [cx - w / 2, cy + l_h / 2]], dtype=np.float64)


def rounded_mask(w: int, h: int, r: int) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    return m


def glass(img: Image.Image, quad: np.ndarray, content: Image.Image, radius_frac: float = 0.16, blur: float = 14,
          tint=(255, 255, 255, 40), tint2=(170, 140, 255, 26), rim: float = 1.0, shadow: float = 0.38) -> Image.Image:
    size = img.size
    w, h = content.size
    r = int(min(w, h) * radius_frac)
    m = warp(Image.merge("RGBA", (*[rounded_mask(w, h, r)] * 3, rounded_mask(w, h, r))), quad, size).split()[3]
    base = img.convert("RGB")
    if shadow > 0:
        sh = m.filter(ImageFilter.GaussianBlur(16)).point(lambda v: int(v * shadow))
        sh = Image.fromarray(np.roll(np.asarray(sh), (10, 4), axis=(0, 1)))
        base = Image.composite(Image.new("RGB", size, (12, 8, 22)), base, sh)
    frost = base.filter(ImageFilter.GaussianBlur(blur))
    frost = Image.blend(frost, Image.new("RGB", size, (236, 232, 248)), 0.10)
    body = frost.convert("RGBA")
    body.alpha_composite(Image.new("RGBA", size, tint))
    body.alpha_composite(Image.new("RGBA", size, tint2))
    out = Image.composite(body.convert("RGB"), base, m)
    rim_img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(rim_img)
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=r, outline=(255, 255, 255, int(120 * rim)), width=max(2, w // 300))
    spec = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ds = ImageDraw.Draw(spec)
    ds.rounded_rectangle([3, 3, w - 4, int(h * 0.45)], radius=r, outline=(255, 255, 255, int(150 * rim)), width=max(2, w // 220))
    spec.putalpha(Image.fromarray((np.asarray(spec.split()[3]) * np.linspace(1, 0, h)[:, None]).astype(np.uint8)))
    rim_img.alpha_composite(spec)
    rim_img.alpha_composite(content)
    out = out.convert("RGBA")
    out.alpha_composite(warp(rim_img, quad, size))
    return out.convert("RGB")


def text_shadowed(d: ImageDraw.ImageDraw, xy, text, f, fill=INK, shadow=(20, 10, 40, 110), off=2):
    x, y = xy
    d.text((x, y + off), text, font=f, fill=shadow)
    d.text((x, y), text, font=f, fill=fill)


def popup_card(app: str, title: str, body: str, icon_rgb=LAVENDER_DEEP, glyph: str = "", meta: str = "now", scale: int = 2) -> Image.Image:
    """An app icon, the app and time, a bold line, one body line (two when it is long)."""
    fb = font(18 * scale, "Regular")
    W = 470 * scale
    tx0 = (22 + 52 + 16) * scale
    words, lines, cur = body.split(), [], ""
    for w_ in words:  # wrap the body to the card (at most two lines, 80 characters in all)
        t = (cur + " " + w_).strip()
        if fb.getlength(t) > W - tx0 - 24 * scale and cur:
            lines.append(cur)
            cur = w_
        else:
            cur = t
    lines.append(cur)
    lines = lines[:2]
    H = (96 + 26 * len(lines)) * scale
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ix, iy, isz = 22 * scale, 22 * scale, 52 * scale
    grad = Image.new("RGBA", (isz, isz))
    gd = ImageDraw.Draw(grad)
    for k in range(isz):
        c = tuple(int(icon_rgb[i] * (1.15 - 0.35 * k / isz)) for i in range(3))
        gd.line([(0, k), (isz, k)], fill=tuple(min(255, v) for v in c) + (255,))
    grad.putalpha(rounded_mask(isz, isz, 14 * scale))
    im.alpha_composite(grad, (ix, iy))
    if glyph:
        gf = font(28 * scale, "Bold")
        gw = gf.getlength(glyph)
        d.text((ix + (isz - gw) / 2, iy + 9 * scale), glyph, font=gf, fill=(255, 255, 255, 255))
    tx = ix + isz + 16 * scale
    d.text((tx, 20 * scale), app.upper(), font=font(14 * scale, "Bold"), fill=(255, 255, 255, 185))
    mw = font(14 * scale, "Medium").getlength(meta)
    d.text((W - 24 * scale - mw, 20 * scale), meta, font=font(14 * scale, "Medium"), fill=(255, 255, 255, 170))
    text_shadowed(d, (tx, 40 * scale), title, font(22 * scale, "SemiBold"))
    for i, ln in enumerate(lines):
        d.text((tx, (70 + 26 * i) * scale), ln, font=fb, fill=(255, 255, 255, 225))
    return im


def vignette(img: Image.Image, strength: float = 0.18) -> Image.Image:
    a = np.asarray(img).astype(np.float32)
    H, W = a.shape[:2]
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / math.sqrt(2)
    k = 1 - strength * np.clip(r, 0, 1) ** 2.2
    return Image.fromarray(np.clip(a * k[..., None], 0, 255).astype(np.uint8))


# ------------------------------------------------------------------ the notification card
def card(img: Image.Image, app: str, title: str, body: str) -> Image.Image:
    """A notification card in the top right of the glass (screen-fixed, as glasses notifications are)."""
    c = popup_card(app, title, body, glyph=(app[:1] or "i").upper(), meta="now")
    W, H = img.size
    k = 0.85 * W / 1280.0
    cw, ch = c.size[0] / 2 * k, c.size[1] / 2 * k
    cx, cy = W - cw / 2 - 28 * W / 1280.0, ch / 2 + 26 * H / 720.0
    return glass(img, lean(cx, cy, cw, ch, 0.03, yaw=0.03), c, radius_frac=0.14)


def _hand_sprite(px: int) -> Image.Image:
    """The user's right hand seen from behind (as one sees one's own hand when pointing): the index finger straight
 up from the thumb side, the knuckles of the other three curled fingers in a row, the thumb tucked along the left,
 a sleeve at the wrist; ``px`` tall. The fingertip is the top centre of the image."""
    S = 4  # drawn at 4x and scaled down (smooth edges)
    w, h = 300 * S, 640 * S
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = w // 2
    edge = SKIN_DARK + (255,)
    skin = SKIN + (255,)

    def rr(box, r, fill=skin, outline=edge):
        d.rounded_rectangle([int(v) for v in box], radius=int(r), fill=fill, outline=outline, width=3 * S)

    ix0, ix1 = cx - 26 * S, cx + 26 * S          # the index finger (the image's centre line)
    # the forearm and the sleeve
    d.polygon([(ix0 - 20 * S, 420 * S), (ix1 + 120 * S, 420 * S), (ix1 + 140 * S, h), (ix0 - 40 * S, h)], fill=skin)
    d.polygon([(ix0 - 34 * S, 520 * S), (ix1 + 132 * S, 520 * S), (ix1 + 152 * S, h), (ix0 - 56 * S, h)], fill=SLEEVE + (255,))
    # the thumb, tucked along the left of the hand
    thumb = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(thumb).rounded_rectangle([ix0 - 40 * S, 300 * S, ix0 + 14 * S, 440 * S], radius=26 * S, fill=skin, outline=edge,
                                            width=3 * S)
    im.alpha_composite(thumb.rotate(-8, center=(ix0 - 12 * S, 440 * S), resample=Image.BICUBIC))
    # the back of the hand
    rr((ix0 - 4 * S, 236 * S, ix1 + 118 * S, 470 * S), 60 * S)
    # the knuckles of the three curled fingers, in a row at the top of the back of the hand
    for k, (dx, r) in enumerate(((44, 27), (82, 25), (114, 21))):
        x = ix1 + (dx - 20) * S
        d.ellipse([x - r * S, (246 - r) * S, x + r * S, (246 + r) * S], fill=skin, outline=edge, width=3 * S)
    rr((ix0 + 2 * S, 238 * S, ix1 + 112 * S, 330 * S), 40 * S, outline=None)  # covers the knuckles' lower halves
    # the index finger, straight up
    rr((ix0, 0, ix1, 300 * S), 26 * S)
    rr((ix0 + 10 * S, 8 * S, ix1 - 10 * S, 48 * S), 13 * S, fill=(244, 214, 200, 255), outline=None)  # the nail
    lines = Image.new("RGBA", (w, h), (0, 0, 0, 0))  # creases and tendons on their own layer (never cut the skin's alpha)
    ld = ImageDraw.Draw(lines)
    ld.line([(ix0 + 8 * S, 98 * S), (ix1 - 8 * S, 98 * S)], fill=SKIN_DARK + (150,), width=2 * S)
    ld.line([(ix0 + 6 * S, 182 * S), (ix1 - 6 * S, 182 * S)], fill=SKIN_DARK + (150,), width=2 * S)
    for k in range(3):
        x = ix1 + (24 + 32 * k) * S
        ld.line([(x, 300 * S), (x - 10 * S, 420 * S)], fill=SKIN_DARK + (60,), width=2 * S)
    im.alpha_composite(lines)
    # soft shading: darker toward the outer side
    shade = Image.new("RGBA", (w, h), (90, 50, 40, 0))
    a = np.asarray(im.split()[3]).astype(np.float32) / 255.0
    ramp = np.clip((np.arange(w)[None, :] - cx) / (w / 2), 0, 1) * 60
    shade.putalpha(Image.fromarray((a * ramp).astype(np.uint8)))
    im.alpha_composite(shade)
    return im.resize((int(w * px / h), px), Image.LANCZOS)


def hand(img: Image.Image, target: tuple, avoid_x: Optional[float] = None) -> Image.Image:
    """The user's hand pointing at ``target`` (pixel): it comes in from the lower edge on the side away from
 ``avoid_x`` (the right device's x, so the hand never covers it; default: the side of the target), the fingertip
 a little short of the target. A left hand (the mirror image) when it comes in from the left."""
    W, H = img.size
    tx, ty = float(target[0]), float(target[1])
    side_right = (tx >= avoid_x) if avoid_x is not None else (tx >= W / 2)
    base = (W * (0.96 if side_right else 0.04), H * 1.12)
    dx, dy = tx - base[0], ty - base[1]
    dist = math.hypot(dx, dy)
    ux, uy = dx / dist, dy / dist
    tip = (tx - ux * 0.035 * H, ty - uy * 0.035 * H)
    length = math.hypot(tip[0] - base[0], tip[1] - base[1])
    sprite = _hand_sprite(int(max(0.42 * H, min(0.95 * H, length * 1.05))))
    if not side_right:
        sprite = sprite.transpose(Image.FLIP_LEFT_RIGHT)
    ang = math.degrees(math.atan2(ux, -uy))  # the sprite points up; turn it clockwise toward the target
    sw, sh = sprite.size
    pad = Image.new("RGBA", (sh * 2, sh * 2), (0, 0, 0, 0))
    pad.alpha_composite(sprite, (sh - sw // 2, sh))  # the fingertip at the pad's centre
    rot = pad.rotate(-ang, center=(sh, sh), resample=Image.BICUBIC)
    shadow = Image.new("RGBA", rot.size, (10, 6, 18, 0))
    shadow.putalpha(rot.split()[3].point(lambda v: int(v * 0.35)).filter(ImageFilter.GaussianBlur(10)))
    out = img.convert("RGBA")
    ox, oy = int(tip[0] - sh), int(tip[1] - sh)
    lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    lay.paste(shadow, (ox + 8, oy + 12), shadow)
    lay.paste(rot, (ox, oy), rot)
    out.alpha_composite(lay)
    return out.convert("RGB")


def draw(img: Image.Image, cards: list, point: Optional[dict] = None, pointer: str = "finger_flat") -> Image.Image:
    """The glasses frame: the hand (``point``: {target, avoid_x}) under the glass, then the vignette, then the gaze dot
 on the glass (``pointer`` gaze_dot), then the cards. ``pointer`` finger_flat is the drawing of the pilot,
 unchanged; robot_hand is already in the frame (THOR), so only the
 vignette and the cards are drawn."""
    if point is not None and point.get("target") is not None:
        if pointer == "finger_flat":
            img = hand(img, point["target"], point.get("avoid_x"))
    img = vignette(img)
    if pointer == "gaze_dot" and point is not None and point.get("target") is not None:
        img = gaze_dot(img, point["target"], float(point.get("strength", 1.0)))
    for c in cards[-1:]:  # one card at a time: the newest
        img = card(img, c["app"], c["title"], c["body"])
    return img


def anchor_from_mask(m: dict) -> tuple:
    """Where to point on a device from its mask box (sidecar ``render`` ``masks``): a quarter of the way down from
 the top, at the top's middle (a lamp's shade, a screen's upper half)."""
    x0, y0, x1, y1 = m["box"]
    top_x = float((m.get("top") or [(x0 + x1) / 2])[0])
    return (0.5 * top_x + 0.25 * (x0 + x1), y0 + 0.25 * (y1 - y0))


# ------------------------------------------------------------------ the pointer setting
# finger_flat: the drawn hand above; gaze_dot: the glasses' eye tracking, a soft blue ring on the glass
# robot_hand: a robot hand that is part of the 3D scene, posed by the sidecar before the render
# (src/pointer/, docs/POINTER.md); nothing of it is drawn here, the frame already holds it
POINTERS = ("finger_flat", "gaze_dot", "robot_hand")
IN_SCENE = ("robot_hand",)  # pointers rendered by AI2-THOR, not drawn on the frame
VISIBILITY = ("cue_only", "always", "faint_always")
GAZE_RING = (96, 170, 255)
GAZE_GLOW = (40, 130, 255)
GAZE_CORE = (215, 236, 255)
REF_LUMA = 128.0  # the frame brightness the hand was lit for (an ArchitecTHOR room by day)


def gaze_layer(size: tuple, target: tuple, strength: float = 1.0) -> Image.Image:
    """The gaze pointer of the glasses' eye tracking, as an RGBA layer: a soft blue glow, a thin bright ring and a small
 pale core, centred on ``target``; ``strength`` scales its opacity (faint_always between cues: 0.35)."""
    W, H = size
    s = H / 720.0
    S = 4  # drawn at 4x and scaled down
    R = int(46 * s)
    tile = Image.new("RGBA", (2 * R * S, 2 * R * S), (0, 0, 0, 0))
    c = R * S
    glow = Image.new("RGBA", tile.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([c - 24 * s * S, c - 24 * s * S, c + 24 * s * S, c + 24 * s * S], fill=GAZE_GLOW + (int(95 * strength),))
    glow = glow.filter(ImageFilter.GaussianBlur(9 * s * S))
    tile.alpha_composite(glow)
    d = ImageDraw.Draw(tile)
    r1 = 18 * s * S
    d.ellipse([c - r1, c - r1, c + r1, c + r1], fill=GAZE_RING + (int(38 * strength),), outline=GAZE_RING + (int(235 * strength),),
              width=max(1, int(2.6 * s * S)))
    r0 = 3.4 * s * S
    d.ellipse([c - r0, c - r0, c + r0, c + r0], fill=GAZE_CORE + (int(240 * strength),))
    tile = tile.resize((2 * R, 2 * R), Image.LANCZOS)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    lay.paste(tile, (int(round(target[0])) - R, int(round(target[1])) - R))
    return lay


def gaze_dot(img: Image.Image, target: tuple, strength: float = 1.0) -> Image.Image:
    """The gaze pointer on the glass, over the scene (and under a notification card)."""
    out = img.convert("RGBA")
    out.alpha_composite(gaze_layer(img.size, target, strength))
    return out.convert("RGB")


def pointer_alpha(size: tuple, pointer: str, target: tuple, avoid_x: Optional[float] = None) -> tuple:
    """(alpha array of the pointer alone, the pixel it lands on): for the THOR check's coverage and on-target tests.
 finger_flat lands on ``target`` (its tip is drawn just short of it, as in the pilot's check)."""
    if pointer in IN_SCENE:
        raise ValueError(f"pointer {pointer} is part of the rendered scene; its pixels come from THOR's instance mask (src/pointer)")
    W, H = size
    if pointer == "finger_flat":
        a = np.asarray(hand(Image.new("RGB", (W, H)), target, avoid_x)).astype(np.int16).sum(axis=2) > 30
        return a, (float(target[0]), float(target[1]))
    lay = gaze_layer((W, H), target)
    return np.asarray(lay.split()[3]) > 40, (float(target[0]), float(target[1]))
