# plug motion: the robot hand picks the bedside lamp's plug up from the floor and pushes it into the wall socket (pure math, no THOR)
"""Where the hand, its arm, the plug and the cord are at call time ``t`` of a plug-in motion that started at
``t_start`` (the user's plug_in fix), seen from the camera pose ``cam``. Pure Python (``math`` only, plus the bedroom's
placements), so the live call (``live_plug``), the smooth replay (``scripts/render_replay.py``) and the tests compute the
very same poses. docs/POINTER.md "Plug motion".

In plain words, about 6 s (she gets up and goes to it, a normal arm):

| s from the fix | what |
|---|---|
| 0.00 to 1.50 | she gets up from the bed and crouches by the nightstand, looking down at the plug (``camera_at``: her glasses rise, move about 0.8 m and drop to 0.62 m) |
| 1.00 to 1.90 | her open hand comes in from the lower right to just above the plug |
| 1.90 to 2.30 | it goes down to the plug and closes on it (open to pinch at 2.23) |
| 2.30 to 2.55 | it lifts the plug 12 cm (the plug and the cord now move with the hand) |
| 2.55 to 3.30 | it carries the plug up to 7 cm in front of the socket, turning it to face the wall; her head turns from the plug to the socket and she leans in (0.63 m from the socket) |
| 3.30 to 3.70 | it pushes the plug in (``SEAT_S``: the plug is seated, the lamp gets power, its light fades up over ``RAMP_S``) |
| 3.70 to 4.05 | it lets go (pinch to open at 3.83) and backs off |
| 4.05 to 4.55 | it lowers out of the picture |
| 4.35 to 6.00 | she gets back to her seat (``END_S``) |

The cord: before the lift and after the seat, the asset agent's two baked cords (unplugged, plugged). In between, the
fixed part of the cord (lamp, nightstand, down to the floor; ``plug_cord_common``) and one of ``TAIL_K`` cord shapes from
there to the plug's back, baked in Blender from ``cord_points`` (``plug_tail_<k>``), each a blend of three shapes that all end at the plug: the unplugged cord dragged along by its
end, a cord hanging from the plug down to the floor and lying on it back to the nightstand, and the plugged cord
(along the floor to the wall and up it) pulled to the plug. No point is ever below the floor; the hanging part always
hangs from the plug and meets the floor.

THOR frames (Unity, left-handed, metres, y up). Object frames: hands, origin at the grip point, +z the fingers, +y the
back of the hand; plug, body centre, +z the prongs, +y up; arm, origin at the wrist joint, the arm along -z; cord
segment, centred, along z. ``data/pointer/plug_props/plug_props_meta.json`` holds the hands' wrist points.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

try:
    from homeworld.assets import bedroom_spec as S
    from homeworld.pointer.hand import euler_zxy
except ImportError:  # a THOR-side process, with src on sys.path
    from assets import bedroom_spec as S
    from pointer.hand import euler_zxy

PROPS = Path(__file__).resolve().parents[2] / "data" / "pointer" / "plug_props"
LAMP_OBJECT = "hw_bedside_lamp"  # the one lamp whose cord the motion knows (bedroom_spec)
REACH_START, REACH_END, DESCEND_END, CLOSE_AT, ATTACH, LIFT_END, CARRY_END, SEAT_S, OPEN_AT, BACKOFF_END, HAND_END = (
    1.00, 1.90, 2.15, 2.23, 2.30, 2.55, 3.30, 3.70, 3.83, 4.05, 4.55)
CROUCH_END, LEAN_START, LEAN_END, RETURN_START, END_S = 1.50, 2.50, 3.20, 4.35, 6.00
RAMP_S = 0.8  # the lamp's light fades up over this after the seat (no frame-wide jump in brightness)
STAND_UP_M = 0.30  # her eye rises this much half way between the bed and the crouch (she stands up, then crouches)
LIFT_M = 0.12
PRE_M = 0.07  # in front of the socket before the push
CORD_R = 0.0035
SPACING = 0.034  # cord segment spacing (segments only: tests and previews)
N_SEG = 56
# while the plug moves, the cord is one of TAIL_K baked shapes (plug_tail_00..; one THOR object per frame, not a chain of
# segments: AI2-THOR spends 0.1 to 0.2 s on every teleport), so the plug, the hand and the cord move on a 25 Hz grid
# (TAIL_DT, about one step per replay frame at 24 fps) and the cord always ends exactly at the plug
TAIL_K = 36
TAIL_DT = (SEAT_S - ATTACH) / TAIL_K
PLUG_BACK = 0.036  # the cord leaves the plug this far behind its centre (plug_props_meta plug_plug back)
PLUG_BH = 0.036 * 1.2
GRIP_UP = PLUG_BH / 2 - 0.012  # the grip point above the plug's centre (the fingertips hold the top 12 mm)
START_CAM = (0.30, -0.40, 0.28)  # where the hand comes from and goes to, camera space (x right, y up, z forward): out of view
SHOULDER_CAM = (0.20, -0.30, -0.02)  # her right shoulder, camera space (the forearm mesh runs from the wrist back past it)
_META: Optional[dict] = None


def meta() -> dict:
    global _META
    if _META is None:
        try:
            _META = json.loads((PROPS / "plug_props_meta.json").read_text())
        except OSError:
            _META = {"plug_hand_open": {"wrist": [0.034, 0.06, -0.162]}, "plug_hand_pinch": {"wrist": [0.034, 0.06, -0.162]}}
    return _META


# ------------------------------------------------------------------ vectors and rotations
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


def _lerp(a, b, u):
    return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u)


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _frac(t, a, b):
    return min(1.0, max(0.0, (t - a) / (b - a)))


def basis_from(z, up=(0.0, 1.0, 0.0)):
    """Columns x, y, z of a frame whose z is ``z`` and whose y is as close to ``up`` as it can be (x = y cross z)."""
    z = _norm(z)
    y = _sub(up, _mul(z, _dot(up, z)))
    if _dot(y, y) < 1e-8:
        y = _sub((0.0, 0.0, 1.0), _mul(z, z[2]))
    y = _norm(y)
    return _cross(y, z), y, z


def quat(x, y, z):
    """Unit quaternion (w, x, y, z) of the rotation with columns x, y, z."""
    m00, m01, m02 = x[0], y[0], z[0]
    m10, m11, m12 = x[1], y[1], z[1]
    m20, m21, m22 = x[2], y[2], z[2]
    tr = m00 + m11 + m22
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return (0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    if m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        return ((m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s)
    if m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        return ((m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s)
    s = math.sqrt(1.0 + m22 - m00 - m11) * 2
    return ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s)


def axes(q):
    w, x, y, z = q
    return ((1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)),
            (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x)),
            (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)))


def slerp(a, b, u):
    d = sum(p * q for p, q in zip(a, b))
    if d < 0:
        b, d = tuple(-v for v in b), -d
    if d > 0.9995:
        r = tuple(p + (q - p) * u for p, q in zip(a, b))
    else:
        th = math.acos(d)
        s0, s1 = math.sin((1 - u) * th) / math.sin(th), math.sin(u * th) / math.sin(th)
        r = tuple(s0 * p + s1 * q for p, q in zip(a, b))
    n = math.sqrt(sum(v * v for v in r))
    return tuple(v / n for v in r)


def pose_of(pos, q) -> dict:
    x, y, z = axes(q)
    return {"position": {"x": pos[0], "y": pos[1], "z": pos[2]}, "rotation": euler_zxy(x, y, z)}


def bez(p0, p1, p2, p3, u):
    a = (1 - u) ** 3
    b = 3 * (1 - u) ** 2 * u
    c = 3 * (1 - u) * u * u
    d = u ** 3
    return tuple(a * p0[i] + b * p1[i] + c * p2[i] + d * p3[i] for i in range(3))


def cam_frame(cam: dict):
    """Camera right, up, forward (world) and the eye (x, y, z): THOR's yaw and horizon (positive looks down)."""
    yw, h = math.radians(cam["yaw"]), math.radians(cam["horizon"])
    f = (math.sin(yw) * math.cos(h), -math.sin(h), math.cos(yw) * math.cos(h))
    r = (math.cos(yw), 0.0, -math.sin(yw))
    u = (math.sin(yw) * math.sin(h), math.cos(h), math.cos(yw) * math.sin(h))
    return r, u, f, (cam["x"], cam["y"], cam["z"])


def cam_point(cam: dict, c) -> tuple:
    r, u, f, e = cam_frame(cam)
    return _add(e, _add(_add(_mul(r, c[0]), _mul(u, c[1])), _mul(f, c[2])))


# ------------------------------------------------------------------ the plug's two rest poses (bedroom_spec)
P0 = tuple(S.UNPLUG_PLUG["pos"])
Q0 = quat(*basis_from(tuple(S.UNPLUG_PLUG["forward"]), tuple(S.UNPLUG_PLUG["up"])))
P1 = tuple(S.PLUGGED_PLUG["pos"])
Q1 = quat(*basis_from(tuple(S.PLUGGED_PLUG["forward"]), tuple(S.PLUGGED_PLUG["up"])))
PRE = _add(P1, _mul(axes(Q1)[2], -PRE_M))  # 7 cm back out of the socket, along the prongs
LIFTED = _add(P0, (0.0, LIFT_M, 0.0))
A = tuple(S._COMMON[-1])  # where the fixed part of the cord meets the floor
TAIL_U = [A] + [tuple(p) for p in S.CORD_UNPLUGGED[len(S._COMMON):]]
TAIL_P = [A] + [tuple(p) for p in S.CORD_PLUGGED[len(S._COMMON):]]


def plug_pose(t: float) -> tuple:
    """(position, quaternion) of the plug ``t`` s after the motion started."""
    if t < ATTACH:
        return P0, Q0
    if t < LIFT_END:
        return _lerp(P0, LIFTED, ease(_frac(t, ATTACH, LIFT_END))), Q0
    if t < CARRY_END:
        u = ease(_frac(t, LIFT_END, CARRY_END))
        c1 = _add(LIFTED, (0.0, 0.24, 0.0))
        c2 = _add(PRE, _add(_mul(axes(Q1)[2], -0.18), (0.0, 0.05, 0.0)))
        return bez(LIFTED, c1, c2, PRE, u), slerp(Q0, Q1, ease(_frac(t, LIFT_END + 0.1, CARRY_END)))
    if t < SEAT_S:
        return _lerp(PRE, P1, ease(_frac(t, CARRY_END, SEAT_S))), Q1
    return P1, Q1


def _grip_of(pos, q):
    return _add(pos, _mul(axes(q)[1], GRIP_UP))


def _reach_q(cam: dict, at) -> tuple:
    """The hand's turn while it travels: fingers along the arm (from the shoulder to the hand), back of the hand up."""
    sh = cam_point(cam, SHOULDER_CAM)
    return quat(*basis_from(_sub(at, sh)))


def hand_pose(t: float, cam: dict) -> Optional[dict]:
    """{variant (open or pinch), grip (point), q (quaternion)} of the hand ``t`` s into the motion, None while it is
 down (before REACH_START, from HAND_END)."""
    if t < REACH_START or t >= HAND_END:
        return None
    variant = "pinch" if CLOSE_AT <= t < OPEN_AT else "open"
    g0 = _grip_of(P0, Q0)
    g_above = _add(g0, (0.0, 0.09, 0.0))
    start = cam_point(cam, START_CAM)
    if t < REACH_END:
        u = ease(_frac(t, REACH_START, REACH_END))
        g = _add(_lerp(start, g_above, u), (0.0, 0.05 * math.sin(math.pi * u), 0.0))
        q = slerp(_reach_q(cam, g_above), Q0, ease(_frac(t, REACH_START + 0.2, REACH_END)))
    elif t < DESCEND_END:
        g, q = _lerp(g_above, g0, ease(_frac(t, REACH_END, DESCEND_END))), Q0
    elif t < ATTACH:
        g, q = g0, Q0
    elif t < SEAT_S:
        p, q = plug_pose(t)
        g = _grip_of(p, q)
    elif t < OPEN_AT:
        g, q = _grip_of(P1, Q1), Q1
    elif t < BACKOFF_END:
        g0b = _grip_of(P1, Q1)
        back = _add(_mul(axes(Q1)[2], -0.06), (0.0, 0.03, 0.0))
        g, q = _add(g0b, _mul(back, ease(_frac(t, OPEN_AT, BACKOFF_END)))), Q1
    else:
        g0b = _add(_grip_of(P1, Q1), _add(_mul(axes(Q1)[2], -0.06), (0.0, 0.03, 0.0)))
        u = ease(_frac(t, BACKOFF_END, HAND_END))
        g = _lerp(g0b, start, u)
        q = slerp(Q1, _reach_q(cam, g0b), u)
    return {"variant": variant, "grip": g, "q": q}


# ------------------------------------------------------------------ her glasses: up from the bed, a crouch by the nightstand, back
def _look(eye: tuple, at: tuple) -> dict:
    dx, dy, dz = at[0] - eye[0], at[1] - eye[1], at[2] - eye[2]
    yaw = math.degrees(math.atan2(dx, dz)) % 360
    hz = math.degrees(math.atan2(-dy, math.hypot(dx, dz)))
    return {"x": eye[0], "y": eye[1], "z": eye[2], "yaw": yaw, "horizon": max(-30.0, min(60.0, hz))}


# the crouch: beside the nightstand's front corner, the plug below her (C1), then leaning toward the socket (C2)
CROUCH_PLUG = _look((-5.34, 0.57, -1.13), (P0[0], P0[1] + 0.06, P0[2]))  # 0.2 m clear of the cord hanging off the nightstand
CROUCH_SOCKET = _look((-5.62, 0.78, -1.00), (S.SOCKET["x"] + 0.02, S.LOWER_Y + 0.02, S.SOCKET["z"]))


def _blend(a: dict, b: dict, u: float, arc: float = 0.0) -> dict:
    d = (b["yaw"] - a["yaw"]) % 360
    d = d - 360 if d > 180 else d
    return {"x": a["x"] + (b["x"] - a["x"]) * u, "z": a["z"] + (b["z"] - a["z"]) * u,
            "y": a["y"] + (b["y"] - a["y"]) * u + arc * math.sin(math.pi * u),
            "yaw": (a["yaw"] + d * u) % 360, "horizon": a["horizon"] + (b["horizon"] - a["horizon"]) * u}


AROUND = (-4.98, -1.42)  # she steps out past the nightstand's corner, not over it (x, z the trip bends through)


def _trip(a: dict, b: dict, u: float) -> dict:
    """``_blend`` with the position on a curve bent through ``AROUND`` (the eye never passes over the lamp)."""
    q = _blend(a, b, u, STAND_UP_M)
    w = 4 * u * (1 - u)  # 1 half way, 0 at both ends
    mx, mz = (a["x"] + b["x"]) / 2, (a["z"] + b["z"]) / 2
    q["x"] += w * (AROUND[0] - mx)
    q["z"] += w * (AROUND[1] - mz)
    return q


def camera_at(tr: float, base: dict) -> dict:
    """Her glasses ``tr`` s into the motion: ``base`` ({x, z, yaw, horizon, y (the camera's own)}, the walk's pose at
 her seat) outside it; from the fix she stands up and crouches by the nightstand looking at the plug, leans toward
 the socket while she carries the plug, and after the seat goes back to her seat. The head wobble goes on top."""
    if tr < 0 or tr >= END_S:
        return dict(base)
    if tr < CROUCH_END:
        return dict(base, **_trip(base, CROUCH_PLUG, ease(tr / CROUCH_END)))
    if tr < LEAN_START:
        return dict(base, **CROUCH_PLUG)
    if tr < LEAN_END:
        return dict(base, **_blend(CROUCH_PLUG, CROUCH_SOCKET, ease(_frac(tr, LEAN_START, LEAN_END))))
    if tr < RETURN_START:
        return dict(base, **CROUCH_SOCKET)
    return dict(base, **_trip(CROUCH_SOCKET, base, ease(_frac(tr, RETURN_START, END_S))))


def arm_pose(h: dict, cam: dict) -> dict:
    """The arm from the user's shoulder (camera space ``SHOULDER_CAM``) to the hand's wrist joint."""
    w = meta()[f"plug_hand_{h['variant']}"]["wrist"]
    x, y, z = axes(h["q"])
    wrist = _add(h["grip"], _add(_add(_mul(x, w[0]), _mul(y, w[1])), _mul(z, w[2])))
    sh = cam_point(cam, SHOULDER_CAM)
    return pose_of(wrist, quat(*basis_from(_sub(wrist, sh))))


# ------------------------------------------------------------------ the cord
def _chaikin(pts, rounds=2):
    for _ in range(rounds):
        out = [pts[0]]
        for p, q in zip(pts, pts[1:]):
            out += [_lerp(p, q, 0.25), _lerp(p, q, 0.75)]
        out.append(pts[-1])
        pts = out
    return pts


def _resample(pts, n: int) -> list:
    acc = [0.0]
    for p, q in zip(pts, pts[1:]):
        acc.append(acc[-1] + math.dist(p, q))
    L = acc[-1] or 1e-9
    out, j = [], 0
    for k in range(n):
        s = L * k / (n - 1)
        while j < len(acc) - 2 and acc[j + 1] < s:
            j += 1
        seg = (acc[j + 1] - acc[j]) or 1e-9
        out.append(_lerp(pts[j], pts[j + 1], (s - acc[j]) / seg))
    return out


def _dragged(base: list, end, power: float) -> list:
    """``base`` (from A to its own end) with its end moved to ``end``, the move fading toward A (arc fraction ** power)."""
    acc = [0.0]
    for p, q in zip(base, base[1:]):
        acc.append(acc[-1] + math.dist(p, q))
    d = _sub(end, base[-1])
    return [_add(p, _mul(d, (a / acc[-1]) ** power)) for p, a in zip(base, acc)]


def _hanging(back, out_dir) -> list:
    """From A along the floor to where the cord leaves it, then up to the plug's back, hanging from it."""
    h = max(0.0, back[1] - CORD_R)
    g = (back[0], CORD_R, back[2])
    da = _sub(A, g)
    la = math.hypot(da[0], da[2]) or 1e-9
    reach = min(la, 0.22 + 0.45 * h)
    touch = (g[0] + da[0] / la * reach, CORD_R, g[2] + da[2] / la * reach)
    ex = _add(back, _mul(out_dir, 0.035))
    c1 = _add(ex, (0.0, -0.45 * h, 0.0))
    c2 = _lerp(touch, g, 0.35)
    hang = [bez(touch, c2, c1, ex, k / 10) for k in range(11)]
    mid = _add(_lerp(A, touch, 0.5), (0.0, 0.0, 0.0))
    return [A, (mid[0], CORD_R, mid[2])] + hang + [back]


def cord_points(t: float, m: int = 48) -> list:
    """The moving cord from A to the plug's back ``t`` s into the motion (between ATTACH and SEAT_S), m points."""
    p, q = plug_pose(t)
    fwd = axes(q)[2]
    back = _sub(p, _mul(fwd, PLUG_BACK))
    out_dir = _mul(fwd, -1.0)
    U = _resample(_chaikin(_dragged(TAIL_U[:-1] + [_sub(P0, _mul(axes(Q0)[2], PLUG_BACK))], back, 2.0)), m)
    Pl = _resample(_chaikin(_dragged(TAIL_P[:-1] + [_sub(P1, _mul(axes(Q1)[2], PLUG_BACK))], back, 3.0)), m)
    H = _resample(_chaikin(_hanging(back, out_dir)), m)
    if t < ATTACH + 0.45:
        w = ease(_frac(t, ATTACH, ATTACH + 0.45))
        pts = [_lerp(a, b, w) for a, b in zip(U, H)]
    elif t < CARRY_END:
        pts = H
    else:
        w = ease(_frac(t, CARRY_END, SEAT_S))
        pts = [_lerp(a, b, w) for a, b in zip(H, Pl)]
    return [(x, max(CORD_R, y), z) for x, y, z in pts]


def segments(pts: list) -> list:
    """Cord segment poses (centre and turn) every ``SPACING`` m along ``pts``, at most N_SEG."""
    acc = [0.0]
    for p, q in zip(pts, pts[1:]):
        acc.append(acc[-1] + math.dist(p, q))
    n = max(2, min(N_SEG + 1, int(math.ceil(acc[-1] / SPACING)) + 1))
    xs = _resample(pts, n)
    out = []
    for a, b in zip(xs, xs[1:]):
        d = _sub(b, a)
        if _dot(d, d) < 1e-12:
            continue
        out.append(pose_of(_lerp(a, b, 0.5), quat(*basis_from(d, (0.0, 1.0, 0.0)))))
    return out


# ------------------------------------------------------------------ THE function: everything at one moment
def tail_index(tr: float) -> int:
    """The baked cord shape for ``tr`` s into the motion (ATTACH <= tr < SEAT_S)."""
    return max(0, min(TAIL_K - 1, int((tr - ATTACH) / TAIL_DT + 1e-6)))


def tail_time(k: int) -> float:
    return ATTACH + k * TAIL_DT


def state_at(t: float, t_start: float, cam: dict) -> Optional[dict]:
    """The plug motion at call time ``t`` for a motion that started at ``t_start`` (the plug_in fix), seen from the
 camera pose ``cam`` ({x, y, z, yaw, horizon}, y the camera's own): None outside [t_start, t_start + END_S). The
 sidecar applies it before the picture (``plug_motion``):

 {"t_rel", "phase", "seated", "cord": "unplugged" | "dynamic" | "plugged", "hand_open", "hand_pinch", "arm", "plug"
 (pose dicts or None), "tail" (the baked cord shape's index, or None), "common" (bool), "lamp_ramp" (0 to 1 while
 the lamp's light fades up after the seat, else None)}. ``cam`` is the camera of this frame, ``camera_at`` included."""
    tr = round(t - t_start, 9)  # a phase boundary is the same moment however the times were written
    if tr < 0 or tr >= END_S:
        return None
    if ATTACH <= tr < SEAT_S:  # the plug moves: everything on the baked cord's grid
        tr = tail_time(tail_index(tr))
    h = hand_pose(tr, cam)
    out: dict = {"t_rel": round(tr, 4), "phase": phase_name(tr), "seated": tr >= SEAT_S, "hand_open": None, "hand_pinch": None, "arm": None,
                 "plug": None, "tail": None, "common": False,
                 "lamp_ramp": round(_frac(tr, SEAT_S, SEAT_S + RAMP_S), 4) if SEAT_S <= tr < SEAT_S + RAMP_S else None}
    if h is not None:
        out[f"hand_{h['variant']}"] = pose_of(h["grip"], h["q"])
        out["arm"] = arm_pose(h, cam)
    if ATTACH <= tr < SEAT_S:
        p, q = plug_pose(tr)
        out["plug"] = pose_of(p, q)
        out["tail"] = tail_index(tr)
        out["common"] = True
        out["cord"] = "dynamic"
    else:
        out["cord"] = "plugged" if tr >= SEAT_S else "unplugged"
    return out


def phase_name(tr: float) -> str:
    for name, end in (("get_up", REACH_START), ("reach", DESCEND_END), ("grasp", ATTACH), ("carry", CARRY_END), ("insert", SEAT_S),
                      ("release", BACKOFF_END), ("lower", HAND_END), ("back_to_bed", END_S)):
        if tr < end:
            return name
    return "done"


def active(motions: list, t: float) -> Optional[tuple]:
    """(motion, seat time) of the motion running at ``t`` among ``motions`` ({t_start, device_id}), else None."""
    for m in motions:
        if float(m["t_start"]) <= t < float(m["t_start"]) + END_S:
            return m
    return None


def motions_from_record(world_events: list, events: list, lamp_device_ids) -> list:
    """The plug motions of a call record: [{device_id, t_start, t_seat, anchored}] for each plug_in by the user of a
 device in ``lamp_device_ids``. ``t_start``: the call's ``plug_motion_start`` event (or its ``plug_seated`` row's
 ``t_start``); for calls made before the motion, the fix row's time. ``t_seat``: the ``plug_seated`` row (when the
 overlay got the power), else ``t_start + SEAT_S``."""
    lamp = set(lamp_device_ids or [])
    starts = [e for e in events or [] if e.get("kind") == "plug_motion_start" and e.get("device_id") in lamp]
    seated = [e for e in world_events or [] if e.get("field") == "plug_seated" and e.get("device_id") in lamp]
    out = []
    for e in world_events or []:
        if not (e.get("source") == "user" and e.get("field") == "plug_in" and e.get("new") is True and e.get("device_id") in lamp):
            continue
        t_fix = float(e["t"])
        st = min((x for x in starts if x["device_id"] == e["device_id"] and float(x["t_start"]) <= t_fix + 1e-6),
                 key=lambda x: t_fix - float(x["t_start"]), default=None)
        t0 = float(st["t_start"]) if st is not None else t_fix
        se = next((x for x in seated if x["device_id"] == e["device_id"] and abs(float(x.get("t_start", t0)) - t0) < 1e-3), None)
        out.append({"device_id": e["device_id"], "t_start": t0, "t_seat": float(se["t"]) if se is not None else t0 + SEAT_S,
                    "anchored": "plug_motion_start event" if st is not None else "the fix row (a call from before the motion)"})
    return out


__all__ = ["motions_from_record", "state_at", "plug_pose", "hand_pose", "camera_at", "cord_points", "segments", "active", "tail_index", "tail_time", "SEAT_S",
           "END_S", "LAMP_OBJECT", "phase_name", "TAIL_K", "RAMP_S"]
