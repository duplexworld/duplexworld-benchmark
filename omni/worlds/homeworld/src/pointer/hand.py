# pointer robot_hand: where the robot hand is in the 3D scene at call time t (pure math, no THOR)
"""The robot hand's pose, from the camera pose, the call time and the pointing rows. Pure Python (``math`` only), so
the live call, the smooth replay and the tests compute the very same hand.

In plain words: the hand is held in the user's own view like a first-person game's hand. Its fingertip sits on the line
from her eye to the device (so in the picture the tip is on the device, at every distance), 0.45 m from her eye; the
finger is tilted 38 degrees off that line toward where the arm comes from (below the frame, right of the device for a
right hand), so it is seen side on and its line in the picture runs from there to the device. It reaches in from below the frame over
``REACH_S``, holds while she points, and lowers over ``LOWER_S`` after her pointing row ends.

Frames (THOR, Unity, left-handed, metres): world y up; the camera's right ``r``, up ``u`` and forward ``f`` come from
``homeworld.sim.geometry.basis(yaw, horizon)`` (copied here, so this module imports nothing of the harness). The hand
mesh's own frame (``data/pointer/robot_hand/robot_hand_meta.json``): origin at the index fingertip, +z along the
finger, +y out of the back of the hand, +x = y cross z (toward the little finger of the right hand).

Entry point for every renderer: ``hand_state(pose, t, rows, targets, ...)`` (see its docstring), or the lower level
``hand_world(pose, target_xyz, s, side, ...)`` for one pose and one reach phase.
"""
from __future__ import annotations

import math
from typing import Iterable, Optional

CAMERA_DY = 0.675   # camera above the agent's y when standing (src/sim/geometry.py)
TIP_DIST = 0.48     # the fingertip's distance from the eye along the ray to the target (m)
TILT_DEG = 38.0     # the finger's tilt off that ray, toward the corner the hand comes from
ROLL_DEG = -60.0    # roll about the finger: the thumb side turned up a little (a relaxed pointing hand)
REACH_S = 0.6       # the reach-in, from below the frame to pointing (s)
LOWER_S = 0.5       # the lowering after the pointing row ends (s)
DROP_CAM = (0.10, -0.34, -0.10)  # where the tip starts the reach (and ends the lowering), camera space, added to the pointing tip
DROP_PITCH_DEG = 25.0  # the finger tilted up this much more at the start of the reach (the arm rising)
ENTRY = {"R": (0.62, 0.95), "L": (0.05, 0.38)}  # the arm's entry point below the frame: x within these shares of W ...
ENTRY_DX = 0.38     # ... at the target's x plus (R) or minus (L) this share of W
ENTRY_Y = 1.22      # ... and this share of H (below the bottom edge)
EDGE = 0.15         # a target in the left (right) EDGE share of the picture is always pointed at with the right (left) hand
PARK = {"x": 0.0, "y": -20.0, "z": 0.0}  # where the hand waits when it is down (below the floor, out of every view)


# ------------------------------------------------------------------ small vector helpers
def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    n = math.sqrt(_dot(a, a)) or 1e-9
    return (a[0] / n, a[1] / n, a[2] / n)


def _rot(v, axis, deg):
    """Rodrigues: v turned ``deg`` about the unit ``axis`` (right-hand rule in the numbers)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return _add(_add(_mul(v, c), _mul(_cross(axis, v), s)), _mul(axis, _dot(axis, v) * (1 - c)))


def basis(yaw: float, horizon: float):
    """Camera forward, right, up in world coordinates (a copy of ``homeworld.sim.geometry.basis``)."""
    y, h = math.radians(yaw), math.radians(horizon)
    f = (math.sin(y) * math.cos(h), -math.sin(h), math.cos(y) * math.cos(h))
    r = (math.cos(y), 0.0, -math.sin(y))
    u = (math.sin(y) * math.sin(h), math.cos(h), math.cos(y) * math.sin(h))
    return f, r, u


def cam_of(pose: dict, agent_y: Optional[float] = None) -> dict:
    """The eye from a pose row: {x, z, yaw, horizon} plus the agent's y (``agent_y``) or the camera's own ``y``."""
    y = float(pose["y"]) if pose.get("y") is not None and agent_y is None else float(agent_y) + CAMERA_DY
    return {"x": float(pose["x"]), "y": y, "z": float(pose["z"]), "yaw": float(pose["yaw"]), "horizon": float(pose["horizon"])}


def project(cam: dict, p, width: int, height: int, vfov: float):
    """Pixel (x, y) and depth of world point p, or None behind the eye."""
    f, r, u = basis(cam["yaw"], cam["horizon"])
    d = (p[0] - cam["x"], p[1] - cam["y"], p[2] - cam["z"])
    zc = _dot(d, f)
    if zc <= 1e-6:
        return None
    fy = (height / 2) / math.tan(math.radians(vfov / 2))
    return (width / 2 + fy * _dot(d, r) / zc, height / 2 - fy * _dot(d, u) / zc, zc)


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def euler_zxy(xa, ya, za) -> dict:
    """Unity Euler angles (degrees; Unity applies z, then x, then y) of the rotation whose columns are the world images of
 the local axes x, y, z."""
    # R = Ry(b) Rx(a) Rz(g); R[1][2] = -sin a, R[0][2] = sin b cos a, R[2][2] = cos b cos a, R[1][0] = cos a sin g, R[1][1] = cos a cos g
    r12, r02, r22, r10, r11 = za[1], za[0], za[2], xa[1], ya[1]
    a = math.degrees(math.asin(max(-1.0, min(1.0, -r12))))
    if abs(r12) < 0.99999:
        b = math.degrees(math.atan2(r02, r22))
        g = math.degrees(math.atan2(r10, r11))
    else:  # gimbal lock: fold the roll into the yaw
        b = math.degrees(math.atan2(-xa[2], xa[0]))
        g = 0.0
    return {"x": a % 360.0, "y": b % 360.0, "z": g % 360.0}


# ------------------------------------------------------------------ the hand at one reach phase
def entry_px(side: str, tpx, width: int, height: int) -> tuple:
    """Where the arm comes into the picture from (a point below the bottom edge): below and to the right of the target
 for the right hand (to the left for the left one), kept within ``ENTRY``, so the finger crosses the picture at a
 comfortable slant wherever the target is."""
    lo, hi = ENTRY[side]
    off = ENTRY_DX if side == "R" else -ENTRY_DX
    x = min(hi, max(lo, tpx[0] / width + off))
    return x * width, ENTRY_Y * height


def hand_camera(tcam, s: float, side: str, width: int, height: int, vfov: float) -> dict:
    """The hand in camera space (x right, y up, z forward) for a target at camera-space point ``tcam`` and reach phase
 ``s`` (0 down, 1 pointing): {tip, x, y, z (the mesh's axes), tip_px (where the pointing tip lands)}."""
    d = _norm(tcam)
    fy = (height / 2) / math.tan(math.radians(vfov / 2))
    tz = max(1e-6, tcam[2])
    tpx = (width / 2 + fy * tcam[0] / tz, height / 2 - fy * tcam[1] / tz)
    ex, ey = entry_px(side, tpx, width, height)
    gx, gy = tpx[0] - ex, tpx[1] - ey
    gn = math.hypot(gx, gy)
    if gn < 0.05 * height:  # the target sits on the entry corner: point straight up the picture
        gx, gy = 0.0, -1.0
    else:
        gx, gy = gx / gn, gy / gn
    p = (gx, -gy, 0.0)  # the image direction, camera space (camera y is up, the image's y is down)
    p = _norm(_sub(p, _mul(d, _dot(p, d))))
    th = math.radians(TILT_DEG)
    zax = _norm(_add(_mul(d, math.cos(th)), _mul(p, math.sin(th))))  # the finger, from the knuckle to the tip
    tip = _mul(d, TIP_DIST)
    back = _mul(tip, -1.0)  # toward the eye
    yax = _norm(_sub(back, _mul(zax, _dot(back, zax))))  # the back of the hand faces the eye ...
    roll = ROLL_DEG if side == "R" else -ROLL_DEG
    yax = _norm(_rot(yax, zax, roll))  # ... turned a little so the thumb side rises
    xax = _cross(yax, zax)
    e = ease(s)
    if e < 1.0:  # the reach: from below the frame, the finger tilted up, eased in
        k = 1.0 - e
        drop = (DROP_CAM[0] * (1 if side == "R" else -1), DROP_CAM[1], DROP_CAM[2])
        tip = _add(tip, _mul(drop, k))
        pitch = DROP_PITCH_DEG * k
        zax, yax = _rot(zax, xax, -pitch), _rot(yax, xax, -pitch)
    return {"tip": tip, "x": xax, "y": yax, "z": zax, "tip_px": tpx}


def hand_world(cam: dict, target, s: float, side: str = "R", width: int = 1280, height: int = 720, vfov: float = 60.0) -> dict:
    """The hand in the world for eye ``cam`` ({x, y, z, yaw, horizon}, y the camera's own), world ``target`` (x, y, z)
 and reach phase ``s``: {position (the fingertip), rotation (Unity Euler degrees), axes, tip_px, side, s}.
 ``position`` and ``rotation`` go straight to THOR's TeleportObject."""
    f, r, u = basis(cam["yaw"], cam["horizon"])
    d = (target[0] - cam["x"], target[1] - cam["y"], target[2] - cam["z"])
    tcam = (_dot(d, r), _dot(d, u), _dot(d, f))
    if tcam[2] <= 0.05:  # behind her: no pointing
        return {"position": dict(PARK), "rotation": {"x": 0.0, "y": 0.0, "z": 0.0}, "side": side, "s": 0.0, "hidden": True}
    h = hand_camera(tcam, s, side, width, height, vfov)

    def w(v):  # camera space to world (directions)
        return (r[0] * v[0] + u[0] * v[1] + f[0] * v[2], r[1] * v[0] + u[1] * v[1] + f[1] * v[2], r[2] * v[0] + u[2] * v[1] + f[2] * v[2])

    tip = _add((cam["x"], cam["y"], cam["z"]), w(h["tip"]))
    xa, ya, za = w(h["x"]), w(h["y"]), w(h["z"])
    return {"position": {"x": tip[0], "y": tip[1], "z": tip[2]}, "rotation": euler_zxy(xa, ya, za), "axes": {"x": xa, "y": ya, "z": za},
            "tip_px": [round(h["tip_px"][0], 2), round(h["tip_px"][1], 2)], "side": side, "s": round(float(s), 4), "hidden": False}


# ------------------------------------------------------------------ the hand over call time
def phase(t: float, t0: float, t1: Optional[float], reach_s: float = REACH_S, lower_s: float = LOWER_S) -> Optional[float]:
    """Reach phase at call time ``t`` of a pointing row up from ``t0`` to ``t1`` (None: still up): 0 to 1 over the reach,
 1 while held, 1 to 0 over the lowering, None outside."""
    if t < t0:
        return None
    if t1 is not None and t >= t1:
        if t >= t1 + lower_s:
            return None
        up = min(1.0, (t1 - t0) / reach_s)  # a short row lowers from where its reach had got to
        return up * (1.0 - (t - t1) / lower_s)
    return min(1.0, (t - t0) / reach_s)


def side_of(target_px, avoid_px=None, width: int = 1280) -> str:
    """Which hand: a target near the left edge (``EDGE``) gets the right hand and one near the right edge the left hand
 (the arm crosses the picture, never hugs its edge). Between: the right hand (from the lower right) unless the device
 she does not mean (``avoid_px``, its pixel) is right of the target, then the left one, so the arm does not cover it;
 without it, right of the middle, the right hand (the drawn hands' rule, ``glasses.hand``)."""
    if target_px[0] < EDGE * width:
        return "R"
    if target_px[0] > (1 - EDGE) * width:
        return "L"
    if avoid_px is not None:
        return "R" if target_px[0] >= avoid_px[0] else "L"
    return "R" if target_px[0] >= width / 2 else "L"


def active_row(t: float, rows: Iterable[dict], lower_s: float = LOWER_S) -> Optional[tuple]:
    """(row, phase) of the pointing row whose hand is up at ``t`` (the latest one that started), else None. A row is
 {t0, t1 (None while up), device, right,...}, as TaskCues.pointing and task_cues.json ``pointing`` hold them."""
    best = None
    for row in rows:
        s = phase(t, float(row["t0"]), None if row.get("t1") is None else float(row["t1"]), lower_s=lower_s)
        if s is not None and (best is None or float(row["t0"]) >= float(best[0]["t0"])):
            best = (row, s)
    return best


def hand_state(pose: dict, t: float, rows: Iterable[dict], targets: dict, width: int = 1280, height: int = 720, vfov: float = 60.0,
               agent_y: Optional[float] = None, side: Optional[str] = None) -> dict:
    """THE function the live call and the smooth replay both call: the robot hand at call time ``t``.

 ``pose``: the camera pose ({x, z, yaw, horizon} with ``agent_y``, or with the camera's own ``y``); ``rows``: the
 pointing rows ({t0, t1, device, right}); ``targets``: device id -> world point (x, y, z) to point at (see
 ``target_point``). ``side``: force a hand ("R" or "L"); default ``side_of`` from the target's and the other
 device's pixels at this pose. Returns ``hand_world``'s dict plus ``device`` and ``row_t0``, or {"hidden": True,
 "position": PARK,...} when no hand is up."""
    cam = cam_of(pose, agent_y)
    act = active_row(t, rows)
    down = {"hidden": True, "position": dict(PARK), "rotation": {"x": 0.0, "y": 0.0, "z": 0.0}, "s": 0.0}
    if act is None:
        return down
    row, s = act
    tgt = targets.get(row.get("device"))
    if tgt is None:
        return down
    if side is None:
        tp = project(cam, tgt, width, height, vfov)
        other = targets.get(row.get("right")) if row.get("right") else None
        op = project(cam, other, width, height, vfov) if other is not None else None
        side = side_of(tp, op, width) if tp is not None else "R"
    out = hand_world(cam, tgt, s, side, width, height, vfov)
    out.update(device=row.get("device"), row_t0=float(row["t0"]))
    return out


def target_point(obj: dict, frac: float = 0.18) -> tuple:
    """The world point to point at on a device from THOR's axis-aligned box ({center, size}): ``frac`` of the way down
 from the box's top at its middle (a floor lamp's shade, a table lamp's shade, a screen's upper half); the drawn
 pointers use a quarter (``runtime.task_cues.box_anchor``), which on a floor lamp lands under the shade."""
    c = obj.get("center") or obj.get("position")
    sz = obj.get("size") or {"x": 0.0, "y": 0.0, "z": 0.0}
    return (float(c["x"]), float(c["y"]) + (0.5 - frac) * float(sz["y"]), float(c["z"]))


__all__ = ["hand_state", "hand_world", "hand_camera", "phase", "active_row", "side_of", "entry_px", "target_point", "project", "cam_of",
           "euler_zxy", "PARK", "REACH_S", "LOWER_S", "TIP_DIST"]
