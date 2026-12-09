# the glasses' glass material and notification card, copied from Smart home world so both worlds' cards look the same
"""The smart glasses' glass material, the notification card and the vignette (drawing only: Pillow, NumPy).

In plain words: the frosted pane every glasses card is drawn on, and the one notification card the smart home already
shows its assistant. Pedestrian world's cards are built from these same pieces, so a message on the walker's glasses
looks exactly like a message in the user's flat.

Copied from Smart home world ``src/sim/glasses.py`` (``homography``, ``warp``, ``lean``, ``rounded_mask``,
``glass``, ``text_shadowed``, ``popup_card``, ``vignette``, ``card``) and ``scripts/glasses_ui_hw.py`` (``tether``,
``status_pill`` look), themselves copied from PianoWorld ``src/piano/glasses_ui.py``. Unchanged in look, with three
changes: the font comes from the system's static Inter files (Smart home world ships ``Inter-var.ttf``; the same typeface),
``glass`` takes a ``mask`` so a pane can be round (the mini-map), and ``card`` takes a ``tone`` (Smart home world's light
frost is ``"home"``). Nothing here imports another world.
"""
from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(os.environ.get("PEDESTRIANWORLD_HUD_FONTS", "/usr/share/fonts/opentype/inter"))
LAVENDER = (180, 154, 255)
LAVENDER_DEEP = (122, 86, 230)
CHARCOAL = (58, 58, 62)   # (version 3) the neutral icon tile: no purple accents on the walk's HUD
INK = (255, 255, 255)

# the frost tints: "home" is Smart home world's card exactly; "light" (the pedestrian default) is "home" plus an adaptive dusk;
# "street" (version 1, not used since D2) lays a fixed violet dusk under the text, for
# bright facades and sky behind the card
TONES = {
    "home": dict(tint=(255, 255, 255, 40), tint2=(170, 140, 255, 26)),
    # (decision D2 = B) the smart home's light frost, plus an adaptive dusk: only where what lies behind
    # the pane is so bright that white text would fall under 5 to 1, a neutral dark grey dusk is blended under the frost, just
    # enough to reach it (as phone notification glass adapts to the wallpaper). On a darker street it is "home" exactly
    "light": dict(tint=(255, 255, 255, 40), tint2=(170, 140, 255, 26), min_contrast=5.0),
    "street": dict(tint=(28, 18, 52, 96), tint2=(150, 120, 255, 30)),
    "alert": dict(tint=(70, 10, 20, 110), tint2=(255, 80, 90, 40)),
    "caution": dict(tint=(60, 36, 0, 104), tint2=(255, 176, 60, 40)),
}


@lru_cache(maxsize=64)
def font(px: int, weight: str = "SemiBold") -> ImageFont.FreeTypeFont:
    """Inter at ``px`` pixels; ``weight`` one of Regular, Medium, SemiBold, Bold, ExtraBold."""
    return ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), px)


# ------------------------------------------------------------------ copied from Smart home world src/sim/glasses.py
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
          tint=(255, 255, 255, 40), tint2=(170, 140, 255, 26), rim: float = 1.0, shadow: float = 0.38,
          mask: Optional[Image.Image] = None, cover: Optional[np.ndarray] = None,
          min_contrast: Optional[float] = None) -> Image.Image:
    """Smart home world's frosted pane. ``mask`` (new): the pane's shape at the content's size (default a rounded
 rectangle). ``cover`` (new): a boolean array of the frame's size; the pane's pixels are added to it, so the
 page can report how much of the frame the HUD hides."""
    size = img.size
    w, h = content.size
    r = int(min(w, h) * radius_frac)
    shape = mask if mask is not None else rounded_mask(w, h, r)
    m = warp(Image.merge("RGBA", (shape, shape, shape, shape)), quad, size).split()[3]
    if cover is not None:
        cover |= np.asarray(m) > 24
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
    if min_contrast:
        body = adapt_dusk(body.convert("RGB"), np.asarray(m) > 128, min_contrast).convert("RGBA")
    out = Image.composite(body.convert("RGB"), base, m)
    rim_img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(rim_img)
    if mask is None:
        d.rounded_rectangle([1, 1, w - 2, h - 2], radius=r, outline=(255, 255, 255, int(120 * rim)), width=max(2, w // 300))
        spec = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ds = ImageDraw.Draw(spec)
        ds.rounded_rectangle([3, 3, w - 4, int(h * 0.45)], radius=r, outline=(255, 255, 255, int(150 * rim)), width=max(2, w // 220))
        spec.putalpha(Image.fromarray((np.asarray(spec.split()[3]) * np.linspace(1, 0, h)[:, None]).astype(np.uint8)))
        rim_img.alpha_composite(spec)
    else:
        d.ellipse([1, 1, w - 2, h - 2], outline=(255, 255, 255, int(130 * rim)), width=max(2, w // 120))
    rim_img.alpha_composite(content)
    out = out.convert("RGBA")
    out.alpha_composite(warp(rim_img, quad, size))
    return out.convert("RGB")


DUSK = (34, 34, 38)   # (version 3) a neutral dark grey (was violet)


def luminance(a: np.ndarray) -> np.ndarray:
    """WCAG relative luminance of an sRGB array (..., 3), 0 to 255."""
    c = a.astype(np.float64) / 255.0
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def adapt_dusk(body: Image.Image, inside: np.ndarray, target: float) -> Image.Image:
    """Blend the dusk colour under the frost, only as much as white text needs to reach ``target`` to 1 against the
 pane's 40th percentile luminance (the page's measure). Nothing changes when it already does."""
    if not inside.any():
        return body
    a = np.asarray(body).astype(np.float64)
    want = 1.05 / target - 0.05
    alpha = 0.0
    for _ in range(6):
        mixed = a * (1 - alpha) + np.asarray(DUSK, np.float64) * alpha
        L = float(np.percentile(luminance(mixed[inside]), 40))
        if L <= want or alpha >= 0.6:
            break
        alpha = min(0.6, alpha + max(0.03, (L - want) / max(1e-3, L) * (1 - alpha)))
    if alpha == 0.0:
        return body
    return Image.fromarray(np.clip(a * (1 - alpha) + np.asarray(DUSK, np.float64) * alpha, 0, 255).astype(np.uint8))


def text_shadowed(d: ImageDraw.ImageDraw, xy, text, f, fill=INK, shadow=(12, 12, 14, 110), off=2):
    x, y = xy
    d.text((x, y + off), text, font=f, fill=shadow)
    d.text((x, y), text, font=f, fill=fill)


def wrap(text: str, f: ImageFont.FreeTypeFont, width: float, max_lines: int = 2) -> list:
    words, lines, cur = text.split(), [], ""
    for w_ in words:
        t = (cur + " " + w_).strip()
        if f.getlength(t) > width and cur:
            lines.append(cur)
            cur = w_
        else:
            cur = t
    lines.append(cur)
    return lines[:max_lines]


def icon_tile(isz: int, icon_rgb, radius: int) -> Image.Image:
    """Smart home world's app icon: a rounded square with a soft top-to-bottom gradient."""
    grad = Image.new("RGBA", (isz, isz))
    gd = ImageDraw.Draw(grad)
    for k in range(isz):
        c = tuple(int(icon_rgb[i] * (1.15 - 0.35 * k / isz)) for i in range(3))
        gd.line([(0, k), (isz, k)], fill=tuple(min(255, v) for v in c) + (255,))
    grad.putalpha(rounded_mask(isz, isz, radius))
    return grad


def popup_card(app: str, title: str, body: str, icon_rgb=CHARCOAL, glyph: str = "", meta: str = "now",
               scale: int = 2, icon: Optional[Image.Image] = None) -> Image.Image:
    """Smart home world's notification: an app icon, the app and time, a bold line, one body line (two when it is long).
 ``icon`` (new): a drawn glyph image laid on the tile instead of a letter."""
    fb = font(18 * scale, "Regular")
    W = 470 * scale
    tx0 = (22 + 52 + 16) * scale
    lines = wrap(body, fb, W - tx0 - 24 * scale)
    H = (96 + 26 * len(lines)) * scale
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ix, iy, isz = 22 * scale, 22 * scale, 52 * scale
    im.alpha_composite(icon_tile(isz, icon_rgb, 14 * scale), (ix, iy))
    if icon is not None:
        g = icon.resize((isz, isz), Image.LANCZOS)
        im.alpha_composite(g, (ix, iy))
    elif glyph:
        gf = font(28 * scale, "Bold")
        gw = gf.getlength(glyph)
        d.text((ix + (isz - gw) / 2, iy + 9 * scale), glyph, font=gf, fill=(255, 255, 255, 255))
    tx = ix + isz + 16 * scale
    d.text((tx, 20 * scale), app.upper(), font=font(14 * scale, "Bold"), fill=(255, 255, 255, 185))
    mw = font(14 * scale, "Medium").getlength(meta)
    d.text((W - 24 * scale - mw, 20 * scale), meta, font=font(14 * scale, "Medium"), fill=(255, 255, 255, 170))
    text_shadowed(d, (tx, 40 * scale), title, font(22 * scale, "SemiBold"))
    for i, ln in enumerate(lines):
        d.text((tx, (70 + 26 * i) * scale + 2), ln, font=fb, fill=(12, 12, 14, 90))  # a subtle shadow
        d.text((tx, (70 + 26 * i) * scale), ln, font=fb, fill=(255, 255, 255, 225))
    return im


def vignette(img: Image.Image, strength: float = 0.18) -> Image.Image:
    a = np.asarray(img).astype(np.float32)
    H, W = a.shape[:2]
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / math.sqrt(2)
    k = 1 - strength * np.clip(r, 0, 1) ** 2.2
    return Image.fromarray(np.clip(a * k[..., None], 0, 255).astype(np.uint8))


def card(img: Image.Image, app: str, title: str, body: str, tone: str = "home", icon_rgb=CHARCOAL,
         glyph: str = "", icon: Optional[Image.Image] = None, meta: str = "now",
         cover: Optional[np.ndarray] = None) -> Image.Image:
    """Smart home world's notification card in the top right of the glass (screen-fixed), same size and place."""
    c = popup_card(app, title, body, icon_rgb=icon_rgb, glyph=glyph or (app[:1] or "i").upper(), meta=meta, icon=icon)
    W, H = img.size
    k = 0.85 * W / 1280.0
    cw, ch = c.size[0] / 2 * k, c.size[1] / 2 * k
    cx, cy = W - cw / 2 - 28 * W / 1280.0, ch / 2 + 26 * H / 720.0
    return glass(img, lean(cx, cy, cw, ch, 0.03, yaw=0.03), c, radius_frac=0.14, cover=cover, **TONES[tone])


def tether(img: Image.Image, a_px, b_px) -> Image.Image:
    """Smart home world's (an earlier world's) tether: a thin line of light from the object to a card's edge, a dot on the object."""
    ax, ay = a_px
    out = img.convert("RGBA")
    lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    g = ImageDraw.Draw(lay)
    g.line([(ax, ay), tuple(b_px)], fill=(255, 255, 255, 200), width=2)
    g.ellipse([ax - 6, ay - 6, ax + 6, ay + 6], fill=(255, 255, 255, 235))
    out.alpha_composite(lay.filter(ImageFilter.GaussianBlur(3)))
    out.alpha_composite(lay)
    return out.convert("RGB")
