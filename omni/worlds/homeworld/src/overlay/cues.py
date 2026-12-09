# fault cues: the virtual cord, plug and wall socket of a lamp, as overlay_draw items
"""A lamp's plug state is shown by drawing, on every frame, a wall socket plate on the wall, a cord from the lamp's
base, and a plug: lying on the floor when pulled out, seated in the socket when plugged in. All sizes are a little
larger than life so the cue reads at 768x432 from a few metres.

``cue`` (scenario yaml, per thing): ``base`` [x, z] of the lamp base, ``socket`` {x, y, wall_z, face} (face is +1 when
the room is on the +z side of the wall, -1 on the -z side), ``rest`` [x, z] where the pulled-out plug lies, and optionally ``trail`` [[x, z], ...] floor waypoints from the base to
``rest`` that the pulled-out cord follows (default: a bowed line), e.g. out through a gap beside a chair into the open.
"""
from __future__ import annotations

import math
from typing import Optional

CORD = (236, 232, 222)
PLATE = (238, 238, 232)
SLOT = (25, 25, 25)
PLUG = (228, 226, 214)
BRASS = (205, 165, 50)
CORD_W = 0.02
FLOOR_Y = 0.02


def _plate(cue: dict, anchor: Optional[str]) -> list:
    s = cue["socket"]
    f = float(s.get("face", 1))
    x, y, wz = float(s["x"]), float(s["y"]), float(s["wall_z"])
    items = [{"type": "box", "c": [x, y, wz + f * 0.008], "s": [0.11, 0.16, 0.016], "color": PLATE, "anchor": anchor}]
    for dy in (0.03, -0.03):
        items.append({"type": "box", "c": [x, y + dy, wz + f * 0.0185], "s": [0.05, 0.012, 0.004], "color": SLOT, "anchor": anchor})
    return items


def _curve(a, b, n=8, bow=0.12):
    """Floor points from a to b with a sideways bow, so a cord lies as a cord does."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    ln = math.hypot(dx, dz) or 1.0
    nx, nz = -dz / ln, dx / ln
    pts = []
    for i in range(n + 1):
        t = i / n
        k = math.sin(math.pi * t) * bow
        pts.append([a[0] + dx * t + nx * k, FLOOR_Y, a[1] + dz * t + nz * k])
    return pts


def _chaikin(pts, rounds=2):
    for _ in range(rounds):
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            out += [[0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]], [0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]]]
        out.append(pts[-1])
        pts = out
    return pts


def _trail(cue):
    if cue.get("trail"):
        return [[x, FLOOR_Y, z] for x, z in _chaikin([list(map(float, p)) for p in cue["trail"]])]
    return _curve([float(cue["base"][0]), float(cue["base"][1])], [float(cue["rest"][0]), float(cue["rest"][1])])


def _clipped(item: dict, cue: dict) -> dict:
    """a cue with ``cord_clip`` (calls, fitted to THOR's furniture) draws its cord densely
 and hidden behind those boxes; any other cue's cord is drawn exactly as before."""
    if not cue.get("cord_clip"):
        return item
    return dict(item, pts=_dense(item["pts"]), clip=cue["cord_clip"])


def lamp_cue_items(cue: dict, plugged: bool, anchor: Optional[str] = None) -> list:
    """Draw items for one lamp. Order is irrelevant (the drawer sorts by depth)."""
    items = _plate(cue, anchor)
    s = cue["socket"]
    f = float(s.get("face", 1))
    x, y, wz = float(s["x"]), float(s["y"]), float(s["wall_z"])
    bx, bz = float(cue["base"][0]), float(cue["base"][1])
    if plugged:
        py = y
        plug_c = [x, py, wz + f * (0.016 + 0.02)]
        items.append({"type": "box", "c": plug_c, "s": [0.06, 0.08, 0.04], "color": PLUG, "yaw": 0.0, "anchor": anchor})
        if cue.get("cord3"):  # a fitted 3D path (a lamp on a table: up over the table's back edge to its base)
            items.append({"type": "cord", "pts": [list(map(float, q)) for q in cue["cord3"]], "w": CORD_W, "color": CORD, "anchor": anchor,
                          **({"clip": cue["cord_clip"]} if cue.get("cord_clip") else {})})
            return items
        down = [[x, py - 0.05, wz + f * 0.04], [x, FLOOR_Y + 0.01, wz + f * 0.05]]
        floor = _curve([x, wz + f * 0.05], [bx, bz])
        items.append(_clipped({"type": "cord", "pts": down + floor[1:], "w": CORD_W, "color": CORD, "anchor": anchor}, cue))
    else:
        rx, rz = float(cue["rest"][0]), float(cue["rest"][1])
        floor = _trail(cue)
        rx, rz = floor[-1][0], floor[-1][2]
        items.append(_clipped({"type": "cord", "pts": floor, "w": CORD_W, "color": CORD, "anchor": anchor}, cue))
        lx, lz = floor[-1][0] - floor[-3][0], floor[-1][2] - floor[-3][2]
        yaw = math.degrees(math.atan2(lx, lz))
        ux, uz = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
        items.append({"type": "box", "c": [rx + ux * 0.03, 0.026, rz + uz * 0.03], "s": [0.07, 0.05, 0.09], "color": PLUG, "yaw": yaw, "anchor": anchor})
        for dx in (-0.02, 0.02):  # two brass prongs at the far end
            px = rx + ux * 0.1 + math.cos(math.radians(yaw)) * dx
            pz = rz + uz * 0.1 - math.sin(math.radians(yaw)) * dx
            items.append({"type": "box", "c": [px, 0.026, pz], "s": [0.01, 0.024, 0.05], "color": BRASS, "yaw": yaw, "anchor": anchor})
    return items


def chaikin3(pts: list, rounds: int = 3) -> list:
    """Corner cutting on a 3D polyline (ends kept): a cord's soft bends."""
    for _ in range(rounds):
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            out += [[0.75 * a[i] + 0.25 * b[i] for i in range(3)], [0.25 * a[i] + 0.75 * b[i] for i in range(3)]]
        out.append(pts[-1])
        pts = out
    return pts


def _dense(pts: list, step: float = 0.012) -> list:
    out = [list(pts[0])]
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.dist(a, b) / step))
        out += [[a[i] + (b[i] - a[i]) * k / n for i in range(3)] for k in range(1, n + 1)]
    return out


def boxes_near(xz: list, objects: list, margin: float = 0.4) -> list:
    """the boxes ([cx, cy, cz, sx, sy, sz]) of the furniture standing on the floor (no walls,
 floors, rugs or things on shelves) within ``margin`` of the rectangle around the floor points ``xz``."""
    xs, zs = [float(q[0]) for q in xz], [float(q[1]) for q in xz]
    lo_x, hi_x, lo_z, hi_z = min(xs) - margin, max(xs) + margin, min(zs) - margin, max(zs) + margin
    clip = []
    for o in objects or []:
        c, sz = o.get("center") or {}, o.get("size") or {}
        if not sz or not c:
            continue
        sx, sy, sz_ = float(sz["x"]), float(sz["y"]), float(sz["z"])
        if not (0.12 < sy < 2.2 and sx < 2.5 and sz_ < 2.5) or float(c["y"]) - sy / 2 > 0.5:
            continue
        if hi_x < float(c["x"]) - sx / 2 or lo_x > float(c["x"]) + sx / 2 or hi_z < float(c["z"]) - sz_ / 2 or lo_z > float(c["z"]) + sz_ / 2:
            continue
        clip.append([float(c["x"]), float(c["y"]), float(c["z"]), sx, sy, sz_])
    return clip


def furniture_clip(cue: dict, objects: list, strip: Optional[dict] = None) -> list:
    """the furniture boxes near a lamp cue's cords (plugged in or pulled out, or to its strip),
 for ``overlay_draw._hidden``: a cord behind a table or a chair is hidden instead of being drawn over it, and one
 that starts under a table seems to come out from under it."""
    xz = []
    for k in ("base", "rest"):
        if cue.get(k):
            xz.append(cue[k])
    xz += list(cue.get("trail") or [])
    if cue.get("socket"):
        xz.append([cue["socket"]["x"], cue["socket"]["wall_z"]])
    if strip and strip.get("at"):
        xz.append(strip["at"])
    return boxes_near(xz, objects) if xz else []


def table_cord(cue: dict, lamp: dict, rec: dict) -> tuple:
    """the cord of a lamp standing on a table (``lamp``, ``rec``: THOR rows with ``center`` and
 ``size``), plugged into a wall socket below the table top (``cue.socket``), as a real cord runs: from the plug down
 the wall to the floor, along the skirting to the table's back corner nearest the socket, up that corner, over the
 back edge and across the top to the lamp's foot. Returns (points, clip boxes): the drawer hides the points behind
 the table or the lamp (``overlay_draw._hidden``), so the cord disappears behind furniture as a real one does and is
 never drawn ending in the air."""
    s = cue["socket"]
    f = float(s.get("face", 1))
    x, y, wz = float(s["x"]), float(s["y"]), float(s["wall_z"])
    lc, ls, rc, rs = lamp["center"], lamp["size"], rec["center"], rec["size"]
    top = float(rc["y"]) + float(rs["y"]) / 2
    x0, x1 = float(rc["x"]) - float(rs["x"]) / 2, float(rc["x"]) + float(rs["x"]) / 2
    cx = x0 + 0.03 if abs(x - x0) <= abs(x - x1) else x1 - 0.03   # the back corner nearest the socket
    back = float(rc["z"]) - f * float(rs["z"]) / 2                 # the table's edge toward the wall
    gz = wz + f * 0.025                                            # along the skirting
    lz = back + f * 0.03 if f * (back - wz) > 0.05 else gz          # up the corner (the gap, or just inside the back legs)
    tz = back + f * 0.04                                           # over the back edge, on the top
    toward = 1.0 if float(lc["x"]) >= cx else -1.0
    foot = [float(lc["x"]) - toward * 0.25 * float(ls["x"]), top + 0.006, float(lc["z"]) - f * 0.25 * float(ls["z"])]
    pts = [[x, y - 0.04, wz + f * 0.036], [x, y - 0.10, wz + f * 0.03], [x, 0.03, gz], [x, FLOOR_Y + 0.005, gz],
           [cx, FLOOR_Y + 0.005, gz], [cx, FLOOR_Y + 0.05, lz], [cx, top - 0.03, lz], [cx, top + 0.006, tz],
           [cx + 0.5 * (foot[0] - cx), top + 0.006, tz + 0.5 * (foot[2] - tz)], foot]
    clip = [[float(rc["x"]), float(rc["y"]), float(rc["z"]), float(rs["x"]), float(rs["y"]), float(rs["z"])],
            [float(lc["x"]), float(lc["y"]), float(lc["z"]), float(ls["x"]), float(ls["y"]), float(ls["z"])]]
    return _dense(chaikin3(pts, 2)), clip


def plug_box(cue: dict, plugged: bool) -> dict:
    """the plug's box as ``lamp_cue_items`` draws it ({c, s, yaw}, metres): seated in the socket
 when plugged in, lying at the end of the cord when pulled out. Where the user points when a V3 cue's target is a
 plug (src/runtime/task_cues.py) and what the THOR check measures (scripts/glasses_frames.py)."""
    s = cue["socket"]
    f = float(s.get("face", 1))
    x, y, wz = float(s["x"]), float(s["y"]), float(s["wall_z"])
    if plugged:
        return {"c": [x, y, wz + f * (0.016 + 0.02)], "s": [0.06, 0.08, 0.04], "yaw": 0.0}
    floor = _trail(cue)
    rx, rz = floor[-1][0], floor[-1][2]
    lx, lz = floor[-1][0] - floor[-3][0], floor[-1][2] - floor[-3][2]
    yaw = math.degrees(math.atan2(lx, lz))
    ux, uz = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    return {"c": [rx + ux * 0.03, 0.026, rz + uz * 0.03], "s": [0.07, 0.05, 0.09], "yaw": yaw}


def plug_corners(box: dict) -> list:
    """The 8 corners of a ``plug_box`` (world metres)."""
    c, s, yaw = box["c"], box["s"], float(box.get("yaw", 0.0))
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    out = []
    for dx in (-0.5, 0.5):
        for dy in (-0.5, 0.5):
            for dz in (-0.5, 0.5):
                x, z = dx * s[0], dz * s[2]
                out.append([c[0] + x * cy + z * sy, c[1] + dy * s[1], c[2] - x * sy + z * cy])
    return out


# ------------------------------------------------------------------ B2: power strips, cords that end in a strip
STRIP_BODY = (240, 240, 236)
ROCKER_ON = (235, 45, 30)      # a lit red rocker, as most strips show "on"
ROCKER_OFF = (70, 62, 60)      # the same rocker dark
STRIP_SOCKET = (40, 40, 40)


def strip_items(spec: dict, on: bool, anchor: Optional[str] = None) -> list:
    """A power strip lying on the floor at ``at`` [x, z] (``yaw`` degrees along its long axis): a white body with three
 dark sockets and a rocker that is lit red when on and dark when off; with ``socket`` its own cord runs to a wall plate."""
    ax, az = float(spec["at"][0]), float(spec["at"][1])
    yaw = float(spec.get("yaw", 0.0))
    ux, uz = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    items = [{"type": "box", "c": [ax, 0.03, az], "s": [0.07, 0.045, 0.34], "color": STRIP_BODY, "yaw": yaw, "anchor": anchor}]
    for k in (-0.07, 0.0, 0.07):
        items.append({"type": "box", "c": [ax + ux * k, 0.054, az + uz * k], "s": [0.04, 0.004, 0.04], "color": STRIP_SOCKET, "yaw": yaw,
                      "anchor": anchor})
    items.append({"type": "box", "c": [ax + ux * 0.14, 0.06, az + uz * 0.14], "s": [0.045, 0.02, 0.035],
                  "color": ROCKER_ON if on else ROCKER_OFF, "yaw": yaw, "anchor": anchor})
    if spec.get("socket"):
        items += _plate({"socket": spec["socket"]}, anchor)
        s = spec["socket"]
        f = float(s.get("face", 1))
        x, y, wz = float(s["x"]), float(s["y"]), float(s["wall_z"])
        items.append({"type": "box", "c": [x, y, wz + f * 0.036], "s": [0.06, 0.08, 0.04], "color": PLUG, "yaw": 0.0, "anchor": anchor})
        down = [[x, y - 0.05, wz + f * 0.04], [x, FLOOR_Y + 0.01, wz + f * 0.05]]
        tail = [ax - ux * 0.17, az - uz * 0.17]
        items.append(_clipped({"type": "cord", "pts": down + _curve([x, wz + f * 0.05], tail)[1:], "w": CORD_W, "color": CORD,
                               "anchor": anchor}, spec))
    return items


def cord_to_strip_items(cue: dict, strip: dict, plugged: bool, anchor: Optional[str] = None) -> list:
    """A device fed by a strip: plugged, its cord runs from its base to a plug seated in the strip; unplugged, it is
 drawn as any pulled plug (``rest``, ``trail``)."""
    if not plugged:
        no_plate = {k: v for k, v in cue.items() if k != "socket"}
        items = lamp_cue_items(dict(no_plate, socket={"x": 0, "y": 0, "wall_z": 0}), False, anchor)
        return [it for it in items if it.get("color") not in (PLATE, SLOT)]
    ax, az = float(strip["at"][0]), float(strip["at"][1])
    bx, bz = float(cue["base"][0]), float(cue["base"][1])
    items = [_clipped({"type": "cord", "pts": _curve([bx, bz], [ax, az]), "w": CORD_W, "color": CORD, "anchor": anchor}, cue),
             {"type": "box", "c": [ax, 0.07, az], "s": [0.05, 0.05, 0.04], "color": PLUG, "yaw": float(strip.get("yaw", 0.0)), "anchor": anchor}]
    return items
