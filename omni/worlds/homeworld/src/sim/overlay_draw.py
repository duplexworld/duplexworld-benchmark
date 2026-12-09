# fault cues drawn on each frame at projected 3D positions (cord, plug, wall socket), shared by the sidecar and the fake world
"""AI2-THOR 5.0.0 has no outlet or plug objects, so a fault cause that must be visible on camera (a lamp's plug pulled
out) is drawn onto every rendered frame at the projection of virtual 3D items. The same pure code serves the real
sidecar (frames from Unity) and the fake world (frames drawn by PIL), so a cue looks the same from any viewpoint.

Self-contained (no homeworld imports): the sidecar runs under another interpreter and imports this file by path.

Items (plain dicts, metres, THOR world coordinates):
- ``cord``: ``pts`` [[x,y,z],...] polyline, ``w`` width in metres, ``color``.
- ``box``: ``c`` centre, ``s`` size [sx,sy,sz], ``yaw`` degrees about +y, ``color``; a lit-shaded cuboid.
- ``anchor``: optional object id; the item is drawn only while that object is reported visible in the frame.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Optional

OUTLINE = (20, 20, 20)


def _basis(yaw: float, horizon: float):
    y, h = math.radians(yaw), math.radians(horizon)
    f = (math.sin(y) * math.cos(h), -math.sin(h), math.cos(y) * math.cos(h))
    r = (math.cos(y), 0.0, -math.sin(y))
    u = (math.sin(y) * math.sin(h), math.cos(h), math.cos(y) * math.sin(h))
    return f, r, u


class Camera:
    def __init__(self, cam: dict, yaw: float, horizon: float, vfov: float, width: int, height: int) -> None:
        self.c = (cam["x"], cam["y"], cam["z"])
        self.f, self.r, self.u = _basis(yaw, horizon)
        self.w, self.h = width, height
        self.fy = (height / 2) / math.tan(math.radians(vfov / 2))

    def proj(self, p: Iterable[float]) -> Optional[tuple]:
        """(px, py, depth) in pixels, None when behind the near plane."""
        d = [a - b for a, b in zip(p, self.c)]
        zc = sum(a * b for a, b in zip(d, self.f))
        if zc <= 0.05:
            return None
        xc = sum(a * b for a, b in zip(d, self.r))
        yc = sum(a * b for a, b in zip(d, self.u))
        return self.w / 2 + self.fy * xc / zc, self.h / 2 - self.fy * yc / zc, zc


def _shade(col: tuple, k: float) -> tuple:
    return tuple(max(0, min(255, int(c * k))) for c in col)


def _box_corners(c, s, yaw):
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    pts = []
    for dx in (-0.5, 0.5):
        for dy in (-0.5, 0.5):
            for dz in (-0.5, 0.5):
                x, z = dx * s[0], dz * s[2]
                pts.append((c[0] + x * cy + z * sy, c[1] + dy * s[1], c[2] - x * sy + z * cy))
    return pts  # index = 4*ix + 2*iy + iz


_FACES = (  # (corner indices, shade)
    ((0, 1, 3, 2), 0.55), ((4, 5, 7, 6), 0.85), ((0, 1, 5, 4), 0.7), ((2, 3, 7, 6), 1.0), ((0, 2, 6, 4), 0.62), ((1, 3, 7, 5), 0.78))


def _draw_box(d, cam: Camera, it: dict, ss: int, dd=None) -> None:
    pts = _box_corners(it["c"], it["s"], float(it.get("yaw", 0.0)))
    pr = [cam.proj(p) for p in pts]
    if any(q is None for q in pr):
        return
    col = tuple(it.get("color", (200, 200, 200)))
    faces = []
    for idx, k in _FACES:
        dep = sum(pr[i][2] for i in idx) / 4
        faces.append((dep, idx, k))
    for dep, idx, k in sorted(faces, key=lambda f: -f[0]):
        poly = [(pr[i][0] * ss, pr[i][1] * ss) for i in idx]
        d.polygon(poly, fill=_shade(col, k), outline=OUTLINE)
        if dd is not None:
            dd.polygon(poly, fill=float(dep))


def _hidden(c: tuple, p, boxes: list) -> bool:
    """True when the sight line from the camera ``c`` to ``p`` passes through one of ``boxes``
 ([cx, cy, cz, sx, sy, sz], axis aligned, metres) before reaching ``p`` (a slab test): a cord behind a table is not
 drawn over it, without the depth image."""
    for b in boxes:
        t0, t1 = 0.0, 1.0
        for k in range(3):
            o, dk = c[k], float(p[k]) - c[k]
            lo, hi = float(b[k]) - float(b[k + 3]) / 2, float(b[k]) + float(b[k + 3]) / 2
            if abs(dk) < 1e-9:
                if o < lo or o > hi:
                    t0, t1 = 1.0, 0.0
                    break
                continue
            ta, tb = (lo - o) / dk, (hi - o) / dk
            t0, t1 = max(t0, min(ta, tb)), min(t1, max(ta, tb))
            if t0 > t1:
                break
        if t0 <= t1 and t0 < 0.995:
            return True
    return False


def _draw_cord(d, cam: Camera, it: dict, ss: int, dd=None) -> None:
    pr = [cam.proj(p) for p in it["pts"]]
    if it.get("clip"):  # points behind the given boxes (the furniture a lamp stands on, the lamp) are not drawn
        pr = [None if q is None or _hidden(cam.c, p, it["clip"]) else q for p, q in zip(it["pts"], pr)]
    col = tuple(it.get("color", (30, 30, 30)))
    wm = float(it.get("w", 0.012))
    pairs = [(a, b) for a, b in zip(pr, pr[1:]) if a is not None and b is not None]
    for a, b in pairs:
        w = max(2.0, cam.fy * wm / ((a[2] + b[2]) / 2)) * ss
        d.line([(a[0] * ss, a[1] * ss), (b[0] * ss, b[1] * ss)], fill=OUTLINE, width=int(w + 2 * ss))
    for a, b in pairs:
        w = max(2.0, cam.fy * wm / ((a[2] + b[2]) / 2)) * ss
        d.line([(a[0] * ss, a[1] * ss), (b[0] * ss, b[1] * ss)], fill=col, width=int(w))
        if dd is not None:
            dd.line([(a[0] * ss, a[1] * ss), (b[0] * ss, b[1] * ss)], fill=float((a[2] + b[2]) / 2), width=int(w + 2 * ss))
    for q in [p for p in pr if p is not None]:
        r = max(1.0, cam.fy * wm / q[2] / 2) * ss
        d.ellipse([q[0] * ss - r, q[1] * ss - r, q[0] * ss + r, q[1] * ss + r], fill=col)


def draw_items(img: Any, items: list, cam: Camera, visible: Optional[set] = None, ss: int = 2, depth: Any = None, eps: float = 0.06) -> Any:
    """Draw ``items`` on a PIL image (RGB) and return it. Items with an ``anchor`` are skipped unless the anchor id is
 in ``visible`` (``None`` means no gating). Supersampled ``ss`` times for smooth edges. ``depth``: the scene's depth
 image in metres (THOR ``depth_frame``); an overlay pixel farther than the scene at that pixel (plus ``eps``) is
 hidden, so a cord behind an armchair is not drawn over it."""
    import numpy as np
    from PIL import Image, ImageDraw

    # only cords and boxes are drawn; other rows (a lamp's ``light_level``) are for the renderer
    todo = [it for it in items if it.get("type") in ("cord", "box") and (visible is None or not it.get("anchor") or it["anchor"] in visible)]
    if not todo:
        return img
    layer = Image.new("RGBA", (img.width * ss, img.height * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    dl = Image.new("F", layer.size, 1e9) if depth is not None else None
    dd = ImageDraw.Draw(dl) if dl is not None else None
    keyed = []
    for it in todo:
        pts = it["pts"] if it["type"] == "cord" else [it["c"]]
        deps = [q[2] for q in (cam.proj(p) for p in pts) if q is not None]
        keyed.append((-(sum(deps) / len(deps)) if deps else 0.0, it))
    for _, it in sorted(keyed, key=lambda t: t[0]):
        (_draw_cord if it["type"] == "cord" else _draw_box)(d, cam, it, ss, dd)
    if dl is not None:
        sd = np.kron(np.asarray(depth, dtype=np.float32), np.ones((ss, ss), dtype=np.float32))
        hide = np.asarray(dl) > sd + eps
        a = np.asarray(layer).copy()
        a[hide] = 0
        layer = Image.fromarray(a, "RGBA")
    layer = layer.resize(img.size, Image.LANCZOS)
    base = img.convert("RGBA")
    base.alpha_composite(layer)
    return base.convert("RGB")
