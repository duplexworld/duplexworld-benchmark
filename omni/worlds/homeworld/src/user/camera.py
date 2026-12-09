# HomeWorld user camera: stations, the continuous human walk, the verified station views
"""The user's head camera.

``HumanWalk`` (below) is the walk of every call: a pure function of path time, simulated once from the stations.
``ScenePath`` is the simpler walk the offline stub uses (``sim.fake.stub_walk``): stations (a standpoint, a gaze, a
dwell) joined by legs on a uniform Catmull-Rom spline, the gaze turning along the shortest arc with a smoothstep.
``PathClock`` advances path time with call time unless the walk is held.

Collisions: a sampled pose whose standpoint is more than ``REACH_TOL`` from every reachable grid point is rejected
and the user keeps the last valid pose (``TeleportFull`` alone accepted a point 4 m outside FloorPlan311).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Optional

from homeworld.sim.geometry import (
    CAMERA_DY,
    aim,
    angle_diff,
    dist_xz,
    in_frame,
    project,
)

REACH_TOL = 0.2
WALK_SPEED = 0.8  # m/s
TURN_RATE = 90.0  # deg/s


@dataclass
class Station:
    label: str
    x: float
    z: float
    yaw: float
    horizon: float
    dwell_s: Optional[float]  # None: hold until the episode ends
    target: Optional[str] = None  # object id at the gaze centre (author check), harness only
    band: str = ""  # near | far | ""
    straight_in: bool = False  # the leg into this station is a straight line
    speed: float = WALK_SPEED
    note: str = ""


@dataclass
class Pose:
    x: float
    z: float
    yaw: float
    horizon: float
    label: str
    walking: bool


def _smooth(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _cr(p0: float, p1: float, p2: float, p3: float, u: float) -> float:
    return 0.5 * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u + (-p0 + 3 * p1 - 3 * p2 + p3) * u ** 3)


class ScenePath:
    def __init__(self, scene: str, stations: list, agent_y: float) -> None:
        if not stations:
            raise ValueError("a path needs at least one station")
        self.scene = scene
        self.stations = stations
        self.agent_y = agent_y
        self.timeline: list = []  # (t0, t1, kind, i)
        t = 0.0
        for i, s in enumerate(stations):
            if i > 0:
                a = stations[i - 1]
                d = math.hypot(s.x - a.x, s.z - a.z)
                dur = max(0.6, d / s.speed, abs(angle_diff(a.yaw, s.yaw)) / TURN_RATE)
                self.timeline.append((t, t + dur, "walk", i))
                t += dur
            dw = s.dwell_s if s.dwell_s is not None else float("inf")
            self.timeline.append((t, t + dw, "dwell", i))
            t += dw
        self.duration = t

    def station_window(self, label: str) -> tuple:
        for t0, t1, kind, i in self.timeline:
            if kind == "dwell" and self.stations[i].label == label:
                return t0, t1
        raise KeyError(label)

    def pose_at(self, t: float) -> Pose:
        t = max(0.0, t)
        for t0, t1, kind, i in self.timeline:
            if t < t1 or t1 == float("inf"):
                s = self.stations[i]
                if kind == "dwell":
                    return Pose(s.x, s.z, s.yaw, s.horizon, s.label, False)
                a = self.stations[i - 1]
                u = (t - t0) / (t1 - t0)
                if s.straight_in:
                    x, z = a.x + (s.x - a.x) * u, a.z + (s.z - a.z) * u
                else:
                    p0 = self.stations[max(0, i - 2)]
                    p3 = self.stations[min(len(self.stations) - 1, i + 1)]
                    x, z = _cr(p0.x, a.x, s.x, p3.x, u), _cr(p0.z, a.z, s.z, p3.z, u)
                w = _smooth(u)
                yaw = (a.yaw + angle_diff(a.yaw, s.yaw) * w) % 360
                hz = a.horizon + (s.horizon - a.horizon) * w
                return Pose(x, z, yaw, hz, f"walk:{a.label}->{s.label}", True)
        s = self.stations[-1]
        return Pose(s.x, s.z, s.yaw, s.horizon, s.label, False)

    def as_dict(self) -> dict:
        return {"scene": self.scene, "agent_y": self.agent_y, "duration": self.duration,
                "stations": [asdict(s) for s in self.stations],
                "timeline": [[a, (b if b != float("inf") else None), k, i] for a, b, k, i in self.timeline]}


class PathClock:
    """Path time follows episode time except while held (gaze held during a turn or a repair).

 ``limit`` (path time) is a stop the walk may not pass while the pending beat has not fired: one slow
 tick (CPU load) once advanced the walk past a whole 3 s station, so "this light" fired at the
 lamp station. The walk then waits at the stop instead of skipping it; it never moves backwards."""

    def __init__(self, t0: float) -> None:
        self.t_path = 0.0
        self.last = t0
        self.held = False
        self.limit: Optional[float] = None
        self.rate = 1.0  # H1 remainder: path seconds per call second (0.92 while the user speaks on a leg, brisk)

    def advance(self, now: float) -> float:
        if not self.held:
            nxt = self.t_path + max(0.0, now - self.last) * self.rate
            if self.limit is not None:
                nxt = max(self.t_path, min(nxt, self.limit))
            self.t_path = nxt
        self.last = now
        return self.t_path


def near_reachable(x: float, z: float, reach: list, tol: float = REACH_TOL) -> bool:
    return any(abs(p["x"] - x) <= tol and abs(p["z"] - z) <= tol and math.hypot(p["x"] - x, p["z"] - z) <= tol for p in reach)


# ------------------------------------------------------------------ routes
def route(reach: list, a: dict, b: dict, step: float = 0.25) -> list:
    """Shortest 8-connected path on the reachable grid from the cell nearest a to the cell nearest b,
 reduced to its turning points (excluding both ends). Diagonal moves need both side cells free."""
    import heapq

    cells = {(round(p["x"] / step), round(p["z"] / step)) for p in reach}
    if not cells:
        return []

    def near(q: dict) -> tuple:
        return min(cells, key=lambda c: (c[0] * step - q["x"]) ** 2 + (c[1] * step - q["z"]) ** 2)

    s, g = near(a), near(b)
    dist = {s: 0.0}
    prev: dict = {}
    pq = [(0.0, s)]
    while pq:
        d, c = heapq.heappop(pq)
        if c == g:
            break
        if d > dist.get(c, 1e18):
            continue
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                n = (c[0] + dx, c[1] + dz)
                if n == c or n not in cells:
                    continue
                if dx and dz and ((c[0] + dx, c[1]) not in cells or (c[0], c[1] + dz) not in cells):
                    continue
                nd = d + math.hypot(dx, dz)
                if nd < dist.get(n, 1e18):
                    dist[n], prev[n] = nd, c
                    heapq.heappush(pq, (nd, n))
    if g not in dist:
        return []
    seq = [g]
    while seq[-1] != s:
        seq.append(prev[seq[-1]])
    seq.reverse()
    out = []
    for i in range(1, len(seq) - 1):
        d0 = (seq[i][0] - seq[i - 1][0], seq[i][1] - seq[i - 1][1])
        d1 = (seq[i + 1][0] - seq[i][0], seq[i + 1][1] - seq[i][1])
        if d0 != d1:
            out.append({"x": seq[i][0] * step, "z": seq[i][1] * step})
    return out


def with_vias(stations: list, reach: list) -> list:
    """Insert routed via stations (dwell 0, gaze along the direction of travel) into every curved leg."""
    out = [stations[0]]
    for s in stations[1:]:
        a = out[-1]
        if not s.straight_in:
            pts = route(reach, {"x": a.x, "z": a.z}, {"x": s.x, "z": s.z})
            prev = {"x": a.x, "z": a.z}
            for k, p in enumerate(pts):
                nxt = pts[k + 1] if k + 1 < len(pts) else {"x": s.x, "z": s.z}
                yaw = math.degrees(math.atan2(nxt["x"] - prev["x"], nxt["z"] - prev["z"])) % 360
                out.append(Station(f"via:{s.label}:{k}", p["x"], p["z"], yaw, 0.0, 0.0, speed=s.speed))
                prev = p
        out.append(s)
    return out


# ================================================================== a continuous human walk
#. One path for the live run and the
# offline replay: ``HumanWalk.pose_at(t)`` is a pure function of path time, sampled from a deterministic simulation of
# a person walking with a phone: legs on the reachable grid with Chaikin corner cutting, 0.65 m/s with eased starts
# and stops, at most 45 degrees a second of turning, a turn in place when the heading is more than 30 degrees off, a
# subtle head bob while walking, and a short settle when she stops to face a device. ``HumanWalk.from_dict`` rebuilds
# the same walk from ``walk.json``.
HUMAN_SPEED = 0.65  # m/s cruise
HUMAN_TURN = 45.0  # deg/s, peak turn rate
HUMAN_EASE_S = 0.8  # s of ease in and ease out at every start and stop
HUMAN_TURN_IN_PLACE = 30.0  # deg: turn on the spot first when the heading is further off than this
# walk and turn at once: she starts walking while the last part of a turn
# is still going, at the turn's full rate; only what is beyond this is turned on the spot (a 187 degree reversal turns
# 97 on the spot, anything up to 90 none). 0 gives the walk (the whole turn on the spot), kept for old walk.json.
HUMAN_WALK_TURN = 90.0
# a diagonal step between two blocked cells (a gap between two pieces of furniture) is allowed at this
# extra cost per blocked side, so the route takes such a gap only when it saves a real detour (the TV to lamps_again
# leg went 6.6 m round the sofa to reach a point 1.8 m away, because the gap by the armchair was never tried)
HUMAN_PINCH_PEN = 1.5
HUMAN_WALK_HORIZON = 5.0  # deg down while walking (phone held up, looking ahead)
HUMAN_LOOKAHEAD_M = 1.0  # people look round a corner before they reach it
HUMAN_APPROACH_M = 1.3  # over the last metres of a leg the gaze swings toward the device she will face
HUMAN_BOB_PITCH = 0.45  # deg, one cycle per step
HUMAN_BOB_YAW = 0.3  # deg, one cycle per stride (two steps)
HUMAN_STEP_M = 0.55
HUMAN_SETTLE_S = 0.7
HUMAN_DT = 1.0 / 60.0
HUMAN_MIN_DWELL_S = 0.8
HUMAN_EYE_DROP = 0.08  # the agent is teleported 8 cm below the floor-snapped y: camera at 1.50 m, phone height, not 1.58


def _ease_cos(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 0.5 - 0.5 * math.cos(math.pi * u)


def _turn_profile(angle: float, rate: float, ramp: float = 0.45) -> tuple:
    """(duration, w(u)) of a turn in place through ``angle`` degrees: cosine ramps of ``ramp`` seconds into and out of a
 plateau at ``rate`` deg/s (a short turn is all ramp, its peak below ``rate``). w maps 0..1 of the duration to 0..1
 of the angle."""
    a = abs(angle)
    ramp_angle = rate * ramp / 2  # angle covered by one ramp at the full rate
    if a <= 2 * ramp_angle:  # no plateau: two half-cosine ramps meeting at the peak
        dur = max(0.3, 2 * ramp * math.sqrt(a / max(1e-9, 2 * ramp_angle)))
        return dur, _ease_cos
    dur = 2 * ramp + (a - 2 * ramp_angle) / rate

    def w(u: float) -> float:
        tt = max(0.0, min(1.0, u)) * dur
        if tt < ramp:
            s = rate * (tt / 2 - ramp / (2 * math.pi) * math.sin(math.pi * tt / ramp))
        elif tt > dur - ramp:
            r = dur - tt
            s = a - rate * (r / 2 - ramp / (2 * math.pi) * math.sin(math.pi * r / ramp))
        else:
            s = ramp_angle + rate * (tt - ramp)
        return s / a

    return dur, w


def _poly_len(pts: list) -> list:
    acc = [0.0]
    for (x0, z0), (x1, z1) in zip(pts, pts[1:]):
        acc.append(acc[-1] + math.hypot(x1 - x0, z1 - z0))
    return acc


def _poly_at(pts: list, acc: list, s: float) -> tuple:
    if s <= 0:
        return pts[0]
    if s >= acc[-1]:
        return pts[-1]
    import bisect

    i = max(1, bisect.bisect_left(acc, s))
    seg = acc[i] - acc[i - 1]
    u = (s - acc[i - 1]) / seg if seg > 1e-9 else 0.0
    return (pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * u, pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * u)


def chaikin(pts: list, it: int = 3) -> list:
    """Corner cutting (render probe): each pass replaces a corner by two points at 1/4 and 3/4 of its edges."""
    for _ in range(it):
        if len(pts) < 3:
            return list(pts)
        out = [pts[0]]
        for (x0, z0), (x1, z1) in zip(pts, pts[1:]):
            out += [(0.75 * x0 + 0.25 * x1, 0.75 * z0 + 0.25 * z1), (0.25 * x0 + 0.75 * x1, 0.25 * z0 + 0.75 * z1)]
        out.append(pts[-1])
        pts = out
    return pts


def route_cells(reach: list, a: dict, b: dict, step: float = 0.25, wall_pen: float = 0.6, pinch_pen: Optional[float] = None) -> list:
    """Shortest 8-connected route on the reachable grid from a to b as [(x, z)], a and b included; cells next to a
 missing cell (a wall or furniture) cost more, so the walk keeps off walls (render probe). A diagonal step past a
 missing side cell costs ``pinch_pen`` more per missing side (None: ``HUMAN_PINCH_PEN``; a negative value forbids it, the
 rule)."""
    pinch = HUMAN_PINCH_PEN if pinch_pen is None else pinch_pen  # gaps between furniture
    import heapq

    cells = {(round(p["x"] / step), round(p["z"] / step)) for p in reach}
    if not cells:
        return [(a["x"], a["z"]), (b["x"], b["z"])]

    def near(q: dict) -> tuple:
        return min(cells, key=lambda c: (c[0] * step - q["x"]) ** 2 + (c[1] * step - q["z"]) ** 2)

    s, g = near(a), near(b)
    dist, prev, pq = {s: 0.0}, {}, [(0.0, s)]
    while pq:
        d, c = heapq.heappop(pq)
        if c == g:
            break
        if d > dist.get(c, 1e18):
            continue
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                n = (c[0] + dx, c[1] + dz)
                if n == c or n not in cells:
                    continue
                blocked = int(bool(dx and dz and (c[0] + dx, c[1]) not in cells)) + int(bool(dx and dz and (c[0], c[1] + dz) not in cells))
                if blocked and pinch < 0:
                    continue
                pen = sum((n[0] + ex, n[1] + ez) not in cells for ex in (-1, 0, 1) for ez in (-1, 0, 1)) * wall_pen
                nd = d + math.hypot(dx, dz) + pen + blocked * max(0.0, pinch)  # pinch cost
                if nd < dist.get(n, 1e18):
                    dist[n], prev[n] = nd, c
                    heapq.heappush(pq, (nd, n))
    if g not in dist:
        return [(a["x"], a["z"]), (b["x"], b["z"])]
    seq = [g]
    while seq[-1] != s:
        seq.append(prev[seq[-1]])
    seq.reverse()
    mid = [(c[0] * step, c[1] * step) for c in seq]
    pts = [(a["x"], a["z"])]
    for q in mid:
        if math.hypot(q[0] - pts[-1][0], q[1] - pts[-1][1]) > 0.05:
            pts.append(q)
    if math.hypot(b["x"] - pts[-1][0], b["z"] - pts[-1][1]) <= 0.13 and len(pts) > 1:
        pts[-1] = (b["x"], b["z"])
    else:
        pts.append((b["x"], b["z"]))
    return pts


class HumanWalk:
    """The walk with the ``ScenePath`` interface the runtime uses: ``pose_at(t)``, ``stations``, ``station_window``,
 ``agent_y``, ``duration``, ``as_dict``. ``legs[i]`` is the polyline into ``stations[i]`` (``legs[0]`` is the walk in
 to the first station, possibly a single point)."""

    kind = "human_walk"

    def __init__(self, scene: str, stations: list, legs: list, agent_y: float, params: Optional[dict] = None) -> None:
        if not stations or len(legs) != len(stations):
            raise ValueError("one leg per station (legs[0] is the walk in, maybe a single point)")
        self.scene = scene
        self.stations = stations
        self.legs = [[(float(x), float(z)) for x, z in leg] for leg in legs]
        self.agent_y = float(agent_y)
        self.params = {"speed": HUMAN_SPEED, "turn": HUMAN_TURN, "ease_s": HUMAN_EASE_S, "turn_in_place": HUMAN_TURN_IN_PLACE, "walk_turn": HUMAN_WALK_TURN,
                       "walk_horizon": HUMAN_WALK_HORIZON, "bob_pitch": HUMAN_BOB_PITCH, "bob_yaw": HUMAN_BOB_YAW, "step_m": HUMAN_STEP_M,
                       "settle_s": HUMAN_SETTLE_S, "dt": HUMAN_DT, "lookahead_m": HUMAN_LOOKAHEAD_M, "approach_m": HUMAN_APPROACH_M,
                       "min_dwell_s": HUMAN_MIN_DWELL_S}
        self.params.update(params or {})
        self.timeline: list = []  # (t0, t1, kind, station index)
        self._simulate()

    # ---------------------------------------------------------------- simulation
    def _simulate(self) -> None:
        P = self.params
        dt = P["dt"]
        T, X, Z, YW, HZ, LB, WK = [], [], [], [], [], [], []
        t = 0.0
        first = self.stations[0]
        lead = self.legs[0]
        x, z = lead[0]
        if len(lead) > 1:
            yaw = math.degrees(math.atan2(lead[1][0] - lead[0][0], lead[1][1] - lead[0][1])) % 360
            hz = P["walk_horizon"]
        else:
            yaw, hz = first.yaw, first.horizon

        def emit(px, pz, pyaw, phz, label, walking, byaw=0.0, bhz=0.0):
            T.append(t)
            X.append(px)
            Z.append(pz)
            YW.append((pyaw + byaw) % 360)
            HZ.append(phz + bhz)
            LB.append(label)
            WK.append(walking)

        for i, st in enumerate(self.stations):
            leg = self.legs[i]
            prev_label = self.stations[i - 1].label if i > 0 else "start"
            wlabel = f"walk:{prev_label}->{st.label}"
            t_leg0 = t
            if len(leg) > 1:
                acc = _poly_len(leg)
                L = acc[-1]
                # turn in place toward the first stretch when it is far off
                hx, hzz = _poly_at(leg, acc, min(L, P["step_m"]))
                head = math.degrees(math.atan2(hx - leg[0][0], hzz - leg[0][1])) % 360
                d = angle_diff(yaw, head)
                hint = (P.get("turn_hints") or [0] * len(self.legs))[i] if i < len(P.get("turn_hints") or [0] * len(self.legs)) else 0
                if hint and abs(d) > 120.0 and (d > 0) != (hint > 0):  # turn the long way round, toward the open room
                    d = d - 360.0 if d > 0 else d + 360.0
                rate0 = 0.0  # the turn rate the walk starts with (a turn carried into the first steps)
                off0 = 0.0  # degrees of turn left when she starts walking
                wt = float(P.get("walk_turn") or 0.0)
                if abs(d) > P["turn_in_place"] and wt <= 0.0:  # the whole turn on the spot
                    dur, wf = _turn_profile(d, P["turn"])
                    y0, h0 = yaw, hz
                    n = max(1, int(round(dur / dt)))
                    for k in range(n):
                        w = wf((k + 1) / n)
                        t += dt
                        emit(x, z, y0 + d * w, h0 + (P["walk_horizon"] - h0) * _ease_cos((k + 1) / n), wlabel, True)
                    yaw, hz = (y0 + d) % 360, P["walk_horizon"]
                elif abs(d) > P["turn_in_place"]:
                    # turn on the spot only beyond walk_turn, ramping up to the full rate and handing that
                    # rate to the walk, which finishes the turn in its first steps (no stop and restart of the turn)
                    ramp = 0.45
                    # at least the ramp up, so the walk always starts with the turn at its full rate (no lag, no restart)
                    a_in = min(abs(d), max(abs(d) - wt, P["turn"] * ramp / 2))
                    if a_in > 0.0:
                        sgn = 1.0 if d > 0 else -1.0
                        dur = ramp + (a_in - P["turn"] * ramp / 2) / P["turn"]
                        y0, h0 = yaw, hz
                        n = max(1, int(round(dur / dt)))
                        for k in range(n):
                            tt = (k + 1) * dur / n
                            if tt < ramp:
                                a = P["turn"] * (tt / 2 - ramp / (2 * math.pi) * math.sin(math.pi * tt / ramp))
                            else:
                                a = P["turn"] * ramp / 2 + P["turn"] * (tt - ramp)
                            t += dt
                            emit(x, z, y0 + sgn * a, h0 + (P["walk_horizon"] - h0) * _ease_cos((k + 1) / n), wlabel, True)
                        yaw, hz = (y0 + sgn * a_in) % 360, P["walk_horizon"]
                        rate0 = sgn * P["turn"]
                    off0 = abs(d) - a_in
                # walk the leg: eased speed profile, rate-limited gaze toward a point ahead
                v = P["speed"]
                ta = P["ease_s"]
                # a longer ease in while a turn is carried into the walk (90 degrees left: twice as long),
                # so she is still slow while the phone points away from where she goes; the ease out is unchanged
                ti = ta * (1.0 + off0 / 90.0) if off0 > 0 else ta
                if L < v * (ti + ta) / 2:
                    v = max(0.05, L / ((ti + ta) / 2))
                dur = (ti + ta) / 2 + L / v

                def s_of(tt: float) -> float:
                    def ramp(u: float, r: float) -> float:
                        return v * (u / 2 - r / (2 * math.pi) * math.sin(math.pi * u / r))

                    if tt <= 0:
                        return 0.0
                    if tt >= dur:
                        return L
                    if tt < ti:
                        return ramp(tt, ti)
                    if tt > dur - ta:
                        return L - ramp(dur - tt, ta)
                    return v * ti / 2 + v * (tt - ti)

                n = max(1, int(math.ceil(dur / dt)))
                rate = rate0
                h_start = hz
                for k in range(1, n + 1):
                    tt = min(dur, k * dt)
                    s = s_of(tt)
                    px, pz = _poly_at(leg, acc, s)
                    ax, az = _poly_at(leg, acc, min(L, s + P["lookahead_m"]))
                    if math.hypot(ax - px, az - pz) > 0.05:
                        head = math.degrees(math.atan2(ax - px, az - pz)) % 360
                    rem = L - s
                    wa = _ease_cos(1.0 - rem / P["approach_m"]) if rem < P["approach_m"] else 0.0
                    want = head + max(-60.0, min(60.0, angle_diff(head, st.yaw))) * wa
                    err = angle_diff(yaw, want)
                    rate_want = max(-P["turn"], min(P["turn"], 2.5 * err))
                    rate += max(-120.0 * dt, min(120.0 * dt, rate_want - rate))  # turn acceleration limit
                    yaw = (yaw + rate * dt) % 360
                    hw = h_start + (P["walk_horizon"] - h_start) * _ease_cos(tt / ti)
                    hz = hw + (st.horizon - hw) * wa
                    vel = (s_of(tt) - s_of(max(0.0, tt - dt))) / dt if tt > 0 else 0.0
                    amp = min(1.0, vel / max(1e-6, P["speed"]))
                    by = P["bob_yaw"] * amp * math.sin(2 * math.pi * s / (2 * P["step_m"]))
                    bh = P["bob_pitch"] * amp * math.sin(2 * math.pi * s / P["step_m"])
                    t += dt
                    x, z = px, pz
                    emit(x, z, yaw, hz, wlabel, True, by, bh)
                x, z = leg[-1]
            # arrive: turn in place to face the device exactly
            dyaw = angle_diff(yaw, st.yaw)
            dhz = st.horizon - hz
            turn_sign = 1.0 if dyaw >= 0 else -1.0
            if abs(dyaw) > 0.05 or abs(dhz) > 0.05:
                dur, wf = _turn_profile(dyaw, P["turn"])
                dur = max(dur, 0.35, abs(dhz) * (math.pi / 2) / 30.0)
                n = max(1, int(round(dur / dt)))
                y0, h0 = yaw, hz
                for k in range(n):
                    w = wf((k + 1) / n) if abs(dyaw) > 0.05 else _ease_cos((k + 1) / n)
                    t += dt
                    emit(x, z, y0 + dyaw * w, h0 + dhz * _ease_cos((k + 1) / n), f"turn:{st.label}", True)
            yaw, hz = st.yaw % 360, st.horizon
            self.timeline.append((t_leg0, t, "walk", i))
            # dwell: a short settle (a small overshoot that dies out), then still
            dwell = st.dwell_s if st.dwell_s is not None else float("inf")
            dwell = max(P["min_dwell_s"], dwell) if dwell != float("inf") else dwell
            t_dw = t
            n = int(round(min(dwell, P["settle_s"]) / dt)) if dwell != float("inf") else int(round(P["settle_s"] / dt))
            for k in range(n):
                u = (k + 1) * dt
                env = math.exp(-u / 0.22) * math.sin(math.pi * u / (P["settle_s"] * 0.55))
                t += dt
                emit(x, z, yaw, hz, st.label, False, 1.0 * turn_sign * env, 0.5 * env)
            emit_t = t_dw + dwell if dwell != float("inf") else t + 1.0
            t = max(t, emit_t)
            emit(x, z, yaw, hz, st.label, False)
            self.timeline.append((t_dw, t_dw + dwell, "dwell", i))
            if dwell == float("inf"):
                break
        self._t, self._x, self._z, self._yaw, self._hz, self._lb, self._wk = T, X, Z, YW, HZ, LB, WK
        self.duration = self.timeline[-1][1]

    # ---------------------------------------------------------------- ScenePath interface
    def station_window(self, label: str) -> tuple:
        for t0, t1, kind, i in self.timeline:
            if kind == "dwell" and self.stations[i].label == label:
                return t0, t1
        raise KeyError(label)

    def pose_at(self, t: float) -> Pose:
        import bisect

        T = self._t
        if not T:
            s = self.stations[0]
            return Pose(s.x, s.z, s.yaw, s.horizon, s.label, False)
        if t <= T[0]:
            k = 0
            return Pose(self._x[k], self._z[k], self._yaw[k], self._hz[k], self._lb[k], self._wk[k])
        if t >= T[-1]:
            k = len(T) - 1
            return Pose(self._x[k], self._z[k], self._yaw[k], self._hz[k], self._lb[k], self._wk[k])
        j = bisect.bisect_right(T, t)
        i = j - 1
        span = T[j] - T[i]
        u = (t - T[i]) / span if span > 1e-9 else 0.0
        yaw = (self._yaw[i] + angle_diff(self._yaw[i], self._yaw[j]) * u) % 360
        k = j if u >= 0.5 else i
        return Pose(self._x[i] + (self._x[j] - self._x[i]) * u, self._z[i] + (self._z[j] - self._z[i]) * u, yaw,
                    self._hz[i] + (self._hz[j] - self._hz[i]) * u, self._lb[k], self._wk[k] if self._wk[i] == self._wk[j] else True)

    def as_dict(self) -> dict:
        return {"kind": self.kind, "scene": self.scene, "agent_y": self.agent_y, "duration": self.duration, "params": self.params,
                "stations": [asdict(s) for s in self.stations], "legs": [[[round(x, 5), round(z, 5)] for x, z in leg] for leg in self.legs],
                "timeline": [[round(a, 4), (round(b, 4) if b != float("inf") else None), k, self.stations[i].label] for a, b, k, i in self.timeline]}

    @classmethod
    def from_dict(cls, d: dict) -> "HumanWalk":
        st = [Station(**s) for s in d["stations"]]
        params = dict(d.get("params") or {})
        params.setdefault("lookahead_m", 0.7)  # walk.json written before these were recorded used these values
        params.setdefault("approach_m", 1.3)
        params.setdefault("min_dwell_s", 0.8)
        params.setdefault("walk_turn", 0.0)  # walk.json from and before: every turn on the spot
        return cls(d.get("scene", ""), st, d["legs"], d["agent_y"], params)

    def max_step(self) -> tuple:
        """(largest move in metres, largest turn in degrees) between consecutive samples: the continuity check."""
        dm = max((math.hypot(self._x[k] - self._x[k - 1], self._z[k] - self._z[k - 1]) for k in range(1, len(self._t))), default=0.0)
        da = max((abs(angle_diff(self._yaw[k - 1], self._yaw[k])) for k in range(1, len(self._t))), default=0.0)
        return dm, da


# ---------------------------------------------------------------- framing a station and building the walk
# Views verified by rendering in the scene (src/build/author_views.py: instance-mask share, contrast, the
# on state visible). Keyed by station id; used when the bound object ids match, else the geometric search below runs.
_T03 = ["FloorLamp|+00.32|-00.01|-02.79", "Television|+02.56|+01.21|-02.67", "DeskLamp|-03.00|+00.70|-03.25"]
VERIFIED_VIEWS: dict = {  # station id -> views; ArchitecTHOR-Test-03, vertical FOV 60, 1280x720, camera 1.50 m, the table
    # lamp on SideTable|+01.44|00.00|-02.66 and the laptop on the DiningTable (sidecar place); author_views.py
    # numbers in. A view is used when its target is the faced object.
    "doorway": [{"x": 3.5, "z": 0.25, "yaw": 214.98, "horizon": 8.92, "target": None, "requires": _T03}],
    "lamps": [{"x": 0.5, "z": -1.25, "yaw": 187.08, "horizon": 6.77, "target": "FloorLamp|+00.32|-00.01|-02.79", "requires": _T03},
              # variant b: the table lamp at the centre from 1.5 m; the floor lamp is in view only up to its shade
              {"x": 2.0, "z": -1.75, "yaw": 211.7, "horizon": 34.75, "target": "DeskLamp|-03.00|+00.70|-03.25", "requires": _T03}],
    "tv": [{"x": 2.5, "z": -0.25, "yaw": 178.56, "horizon": 8.55, "target": "Television|+02.56|+01.21|-02.67", "requires": _T03}],
    "openable": [{"x": 3.75, "z": 2.5, "yaw": 66.58, "horizon": 36.12, "target": "Laptop|-02.56|+00.70|-03.14", "requires": _T03}],
    "lamps_again": [{"x": 1.25, "z": -1.5, "yaw": 197.4, "horizon": 20.24, "target": None, "requires": _T03}],
}

# the 11 stations of task h21, ArchitecTHOR-Test-03 as the scene
# loads (nothing moved; lamps, TV, microwave off), vertical FOV 60, 1280x720, camera 1.50 m. Rendered and looked at by
# the runtime agent (eager poses, instance masks; frames under var/tmp).
# Share is the target's instance mask in percent of the frame. Small things (keys, remote, phone, book, taps) are framed
# present but small on purpose: the zoom is what makes them legible. ``also`` lists other object ids a task may face
# at that station with the same view.
_FL, _TV, _RC = "FloorLamp|+00.32|-00.01|-02.79", "Television|+02.56|+01.21|-02.67", "RemoteControl|+01.99|+00.51|-01.00"
_PH, _DT, _MW = "CellPhone|+04.54|+00.54|+01.81", "DiningTable|+04.65|00.00|+02.90", "Microwave|+01.70|+01.39|+01.47"
_FR, _KC, _FB = "Fridge|+00.52|+00.00|+01.66", "KeyChain|-00.71|+01.32|+03.69", "Faucet|-03.31|+00.86|+00.90"
_BK, _DL, _LT = "Book|-03.92|+00.54|-01.37", "DeskLamp|-03.00|+00.70|-03.25", "Laptop|-02.56|+00.70|-03.14"
_FH = "Faucet|-00.31|+00.86|-01.57"
VERIFIED_VIEWS_H21: dict = {
    # floor lamp 5.9 %, at the centre; on: the shade glows and lights the wall (lamps view)
    "lamp_corner": [{"x": 0.5, "z": -1.25, "yaw": 187.08, "horizon": 6.77, "target": _FL, "requires": [_FL]}],
    # TV 6.8 % (colour test pattern when on, 1.85 m), the remote a small dark bar on the pink sofa seat 0.07 %, the floor
    # lamp and the armchair behind; a reachable standpoint (r5 tv_1)
    "tv_sofa": [{"x": 4.0, "z": -1.25, "yaw": 241.42, "horizon": 17.12, "target": _TV, "also": [_RC, None], "requires": [_TV, _RC]}],
    # the phone on the near dining chair seat, 0.12 %, at the centre; the table with two plates behind it
    "dining_chair": [{"x": 3.5, "z": 1.25, "yaw": 61.59, "horizon": 38.69, "target": _PH, "also": ["Chair|+04.65|+00.01|+01.76", None],
                      "requires": [_PH]}],
    # the dining table 9.7 % with both plates, the mug, the apple bowl and the candle; the phone's chair at the right
    "dining_table": [{"x": 3.5, "z": 2.25, "yaw": 61.16, "horizon": 40.08, "target": _DT,
                      "also": ["Plate|+04.61|+00.74|+02.45", "Plate|+04.46|+00.74|+03.04", "Candle|+04.90|+00.74|+02.88", None], "requires": [_DT]}],
    # microwave 10.6 % at the centre (head height over the stove); open: the door swings at the camera; on: window glows
    "stove": [{"x": 2.25, "z": 2.25, "yaw": 215.09, "horizon": -4.0, "target": _MW, "also": [None], "requires": [_MW]}],
    # fridge 58 % closed; opened by the user it fills the frame with its empty white shelves (96 %)
    "fridge": [{"x": 0.0, "z": 2.75, "yaw": 156.02, "horizon": 24.8, "target": _FR, "also": [None], "requires": [_FR]}],
    # the keys a dark speck on the middle shelf of the corner shelving unit (0.03 %, 1.16 m), the gold vase above
    "keys_shelf": [{"x": -0.75, "z": 2.5, "yaw": 1.28, "horizon": 8.34, "target": _KC,
                    "also": ["ShelvingUnit|-00.60|+00.00|+03.71", "Shelf|-00.60|+01.45|+03.69", None], "requires": [_KC]}],
    # bathroom basin and tap 0.85 %, 0.72 m; on: the handles turn and a thin bright column of water falls
    "bathroom": [{"x": -2.5, "z": 1.0, "yaw": 261.85, "horizon": 33.77, "target": _FB, "also": ["Sink|-03.03|+00.86|+00.90", None],
                  "requires": [_FB]}],
    # the red book on the bed 0.49 %, a large letter on its cover (the title needs the zoom); laptop and clock on the sill
    "bed": [{"x": -3.5, "z": -0.25, "yaw": 200.61, "horizon": 38.12, "target": _BK, "also": ["Bed|-04.33|00.00|-02.03", None],
             "requires": [_BK]}],
    # bedroom window sill: desk lamp 2.1 % (disc shade turns bright yellow), laptop 4.3 % (red wallpaper when on), clock
    "bedroom_sill": [{"x": -2.75, "z": -2.25, "yaw": 181.85, "horizon": 34.54, "target": _DL, "also": [_LT, None], "requires": [_DL, _LT]}],
    # half bath basin and tap 0.58 %, 0.85 m (the wrap-up station; the tap's water shows if it is on)
    "half_bath": [{"x": -1.25, "z": -1.5, "yaw": 94.88, "horizon": 29.45, "target": _FH, "also": ["Sink|-00.59|+00.86|-01.57", None],
                   "requires": [_FH]}],
}
VERIFIED_VIEWS.update(VERIFIED_VIEWS_H21)


def verified_view(station: dict, dev_obj: dict, objs: dict, reach: list, views: Optional[dict] = None) -> Optional[dict]:
    """The verified view for a task station whose target is the station's faced object (None for no face), when every
 object it requires is in the scene and its standpoint is on the reachable grid."""
    views = VERIFIED_VIEWS if views is None else views
    v_list = views.get(station.get("id"))
    if isinstance(v_list, dict):
        v_list = [v_list]
    face = dev_obj.get(station.get("face")) if station.get("face") else None
    for v in v_list or []:
        if ((v.get("target") == face or face in (v.get("also") or [])) and all(r in objs for r in v.get("requires") or [])
                and near_reachable(v["x"], v["z"], reach, 0.3)):
            return v
    return None


def _obj_index(objects: list) -> dict:
    return {o["objectId"]: o for o in objects}


def _aim_point(o: dict) -> dict:
    """Where the camera centre goes on a device: its box centre, raised on tall things (a floor lamp's shade)."""
    c, sz = o.get("center") or o.get("position"), o.get("size") or {"x": 0.0, "y": 0.0, "z": 0.0}
    y = c["y"] + (0.22 * sz["y"] if sz["y"] > 1.2 else 0.0)
    return {"x": c["x"], "y": y, "z": c["z"]}


def _free_nbrs(p: dict, cells: set, step: float = 0.25) -> int:
    i, j = round(p["x"] / step), round(p["z"] / step)
    return sum((i + a, j + b) in cells for a in (-1, 0, 1) for b in (-1, 0, 1)) - 1


SCREEN_TYPES = ("Television",)  # seen from the front only


def _facing_normal(o: dict, reach: list) -> Optional[tuple]:
    """Unit xz normal of a flat device against a wall: its thin horizontal box axis, signed toward the open floor."""
    c, sz = o.get("center"), o.get("size")
    if not c or not sz:
        return None
    near = [p for p in reach if math.hypot(p["x"] - c["x"], p["z"] - c["z"]) <= 3.0]
    if not near:
        return None
    mx = sum(p["x"] for p in near) / len(near) - c["x"]
    mz = sum(p["z"] for p in near) / len(near) - c["z"]
    if sz["x"] <= sz["z"]:
        return (1.0 if mx >= 0 else -1.0, 0.0)
    return (0.0, 1.0 if mz >= 0 else -1.0)


def frame_station(st: dict, objs: dict, dev_obj: dict, reach: list, agent_y: float, vfov: float, width: int = 1280,
                  height: int = 720) -> dict:
    """The best candidate of ``frame_candidates`` (see there)."""
    return frame_candidates(st, objs, dev_obj, reach, agent_y, vfov, width, height, k=1)[0]


def frame_candidates(st: dict, objs: dict, dev_obj: dict, reach: list, agent_y: float, vfov: float, width: int = 1280,
                     height: int = 720, k: int = 1) -> list:
    """A standpoint and gaze for one task station (``h1.yaml`` schema home-task), found geometrically: in the
 distance band, the faced device at the centre, every ``keep_in_view`` device inside the frame with its box share
 at least ``min_frame_share``; for ``look_between`` neither device at the centre. Occlusion is not known here:
 ``author_views.py`` verifies the result by rendering. Returns {x, z, yaw, horizon, target, score, checks}."""
    from homeworld.sim.geometry import box_share

    cells = {(round(p["x"] / 0.25), round(p["z"] / 0.25)) for p in reach}
    cam_y = agent_y + CAMERA_DY
    face = dev_obj.get(st.get("face")) if st.get("face") else None
    between = [dev_obj[d] for d in st.get("look_between") or [] if d in dev_obj]
    keep = [dev_obj[d] for d in st.get("keep_in_view") or [] if d in dev_obj]
    share_min = float(st.get("min_frame_share") or 0.0)
    band = st.get("distance_m")
    if face:
        tgt = _aim_point(objs[face])
        ref = objs[face]["center"]
    elif len(between) >= 2:
        a, b = (_aim_point(objs[o]) for o in between[:2])
        tgt = {k: (a[k] + b[k]) / 2 for k in ("x", "y", "z")}
        ref = objs[between[-1]]["center"]  # the band is measured from the last one (the table lamp in h1)
    else:  # a neutral view into the room: aim at the middle of all devices
        cs = [objs[o]["center"] for o in dev_obj.values() if o in objs]
        tgt = {k: sum(c[k] for c in cs) / len(cs) for k in ("x", "y", "z")} if cs else {"x": 0.0, "y": 1.0, "z": 0.0}
        tgt["y"] = min(tgt["y"], cam_y - 0.3)
        ref = tgt
        keep = keep or [o for o in dev_obj.values() if o in objs]
        band = band or (2.6, 5.0, 3.6)
    # B1: a stage station may aim lower than the device's centre, so a repair station shows the floor,
    # the cord, the plug or the strip: ``aim_at`` {x, y, z} a world point, ``aim_y`` the aim point's height in metres,
    # ``horizon`` a fixed pitch in degrees (positive looks down), ``stand_at`` {x, z} the standpoint (nearest reachable)
    if st.get("aim_at"):
        tgt = {k: float(st["aim_at"][k]) for k in ("x", "y", "z")}
    if st.get("aim_y") is not None:
        tgt = dict(tgt, y=float(st["aim_y"]))
    fixed_hz = float(st["horizon"]) if st.get("horizon") is not None else None
    stand = st.get("stand_at")  # {x, z}: stand on the reachable point nearest this one (within 0.4 m)
    dmin, dmax, pref = band if band else (1.0, 3.0, 1.8)
    normal = _facing_normal(objs[face], reach) if face and objs[face].get("objectType") in SCREEN_TYPES else None
    cands: list = []
    for p in reach:
        d = dist_xz(p, ref)
        if stand is not None:
            if math.hypot(p["x"] - float(stand["x"]), p["z"] - float(stand["z"])) > 0.4:
                continue
        elif not dmin <= d <= dmax:
            continue
        yaw, hz = aim(p, tgt, cam_y)
        if fixed_hz is not None:
            hz = fixed_hz
        cam = {"x": p["x"], "y": cam_y, "z": p["z"]}
        score = abs(d - pref)
        if normal is not None:  # a screen is watched from the front: within 30 degrees of its normal
            vx, vz = (p["x"] - ref["x"]) / max(d, 1e-6), (p["z"] - ref["z"]) / max(d, 1e-6)
            off = math.degrees(math.acos(max(-1.0, min(1.0, vx * normal[0] + vz * normal[1]))))
            score += 0.0 if off <= 30.0 else 0.2 * (off - 30.0)
        checks = {}
        for oid in ([face] if face else []) + [o for o in keep if o != face]:
            o = objs[oid]
            uvd = project(cam, yaw, hz, o["center"], width, height, vfov)
            sh = box_share(cam, yaw, hz, o["center"], o.get("size") or {"x": 0, "y": 0, "z": 0}, width, height, vfov)
            ok_in = in_frame(uvd, 0.06)
            checks[oid] = {"u": round(uvd[0], 3) if uvd else None, "v": round(uvd[1], 3) if uvd else None, "box_share": round(sh, 4),
                           "in_frame": ok_in}
            if not ok_in:
                score += 10.0
            if sh < 2.0 * share_min:  # the mask fills about half of the box for a lamp
                score += 4.0
        if between:
            for oid in between:
                c = checks.get(oid)
                if c and c["u"] is not None and abs(c["u"] - 0.5) < 0.12:
                    score += 5.0
        if not face and not between:  # neutral: no device at the centre
            for c in checks.values():
                if c["u"] is not None and abs(c["u"] - 0.5) < 0.07 and abs(c["v"] - 0.5) < 0.1:
                    score += 3.0
        if not -10.0 <= hz <= (60.0 if (fixed_hz is not None or st.get("aim_y") is not None or st.get("aim_at")) else 30.0):
            score += 2.0
        score += 0.15 * (8 - _free_nbrs(p, cells))  # open floor reads better than a corner
        cands.append({"x": p["x"], "z": p["z"], "yaw": round(yaw, 2), "horizon": round(hz, 2), "score": round(score, 3),
                      "dist": round(d, 3), "target": face, "checks": checks})
    if not cands:
        raise RuntimeError(f"station {st.get('id')}: no reachable standpoint in the band {band}")
    return sorted(cands, key=lambda c: c["score"])[:k]


def build_walk(objects: list, reach: list, devices: list, stations: list, vfov: float = 60.0, width: int = 1280,
                  height: int = 720, scene: str = "", lead_in: bool = True, views: Optional[dict] = None,
                  params: Optional[dict] = None) -> HumanWalk:
    """The runtime's walk factory: one HumanWalk through the task's
 stations, each framed by a verified view when one matches the bound objects, else by ``frame_station``. With
 ``lead_in`` she first walks about 2 m into the first station, so the call opens on a person walking in."""
    objs = _obj_index(objects)
    dev_obj = {d["id"]: d.get("object_id") for d in devices if d.get("object_id") in objs}
    agent_y = reach[0]["y"] - HUMAN_EYE_DROP
    st_objs = []
    for st in stations:
        dev_st = dev_obj
        if not st.get("face") and st.get("face_object") in objs:  # a station at a thing, not a device
            dev_st = dict(dev_obj, __face__=st["face_object"])
            st = dict(st, face="__face__")
        v = verified_view(st, dev_st, objs, reach, views)
        if v:
            fr = dict(v, verified=True)
        else:
            fr = frame_station(st, objs, dev_st, reach, agent_y, vfov, width, height)
            fr["verified"] = False
        st_objs.append(Station(st["id"], float(fr["x"]), float(fr["z"]), float(fr["yaw"]), float(fr["horizon"]),
                               float(st.get("dwell_s") or 1.0), fr.get("target"), "verified" if fr["verified"] else "geometric",
                               note=str(st.get("note") or "")[:200]))
    legs = []
    s0 = st_objs[0]
    if lead_in:
        # start about 2 m back, on the side away from the room: a short walk in
        far = [p for p in reach if 1.6 <= math.hypot(p["x"] - s0.x, p["z"] - s0.z) <= 2.6]
        fx, fz = s0.x - 3.0 * math.sin(math.radians(s0.yaw)), s0.z - 3.0 * math.cos(math.radians(s0.yaw))
        if far:
            p0 = min(far, key=lambda p: math.hypot(p["x"] - fx, p["z"] - fz))
            legs.append(chaikin(route_cells(reach, p0, {"x": s0.x, "z": s0.z})))
        else:
            legs.append([(s0.x, s0.z)])
    else:
        legs.append([(s0.x, s0.z)])
    for a, b in zip(st_objs, st_objs[1:]):
        legs.append(chaikin(route_cells(reach, {"x": a.x, "z": a.z}, {"x": b.x, "z": b.z})))
    hints = [0] + [turn_hint(reach, st_objs[i - 1], legs[i]) for i in range(1, len(legs))]
    return HumanWalk(scene, st_objs, legs, agent_y, {"turn_hints": hints, **(params or {})})  # pace per task


def _free_run(cells: set, x: float, z: float, yaw: float, step: float = 0.25, max_m: float = 6.0) -> float:
    """Metres of reachable floor along a ray (how open the view is that way; furniture and walls both end it)."""
    dx, dz = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    d = 0.0
    while d < max_m:
        d += step / 2
        if (round((x + dx * d) / step), round((z + dz * d) / step)) not in cells:
            break
    return d


def turn_hint(reach: list, st: "Station", leg: list) -> int:
    """For a turn in place of more than 120 degrees at the start of a leg: +1 (clockwise, yaw increasing) or -1, the
 way whose sweep sees more open floor, so she does not turn with her phone a few centimetres from a wall."""
    if len(leg) < 2:
        return 0
    acc = _poly_len(leg)
    hx, hz = _poly_at(leg, acc, min(acc[-1], HUMAN_STEP_M))
    head = math.degrees(math.atan2(hx - leg[0][0], hz - leg[0][1])) % 360
    d = angle_diff(st.yaw, head)
    if abs(d) <= 120.0:
        return 0
    cells = {(round(p["x"] / 0.25), round(p["z"] / 0.25)) for p in reach}

    def openness(delta: float) -> float:
        n = max(2, int(abs(delta) / 15))
        return sum(_free_run(cells, st.x, st.z, st.yaw + delta * k / n) for k in range(1, n)) / (n - 1)

    short, long_ = d, (d - 360.0 if d > 0 else d + 360.0)
    if abs(long_) - abs(short) > 60.0:
        return 0
    return (1 if long_ > 0 else -1) if openness(long_) > 1.25 * openness(short) else 0


def warmup_poses(walk: HumanWalk, step_s: float = 1.0) -> list:
    """the walk sampled every ``step_s`` of path time plus every station pose, as the sidecar's ``warmup``
 request takes them ({x, y, z, yaw, horizon}, y the agent y). Rendering these once with the lamps and the TV on
 compiles the lit shader variants before the call (a 3 to 4 s frame otherwise, render_build.md Section 6)."""
    ts = [k * step_s for k in range(int(walk.duration / step_s) + 1)]
    ts += [walk.station_window(s.label)[0] + 0.9 for s in walk.stations]
    out = []
    for t in sorted(ts):
        p = walk.pose_at(t)
        out.append({"x": round(p.x, 4), "y": walk.agent_y, "z": round(p.z, 4), "yaw": round(p.yaw, 3), "horizon": round(p.horizon, 3)})
    return out
