# HomeWorld render tests: field of view in projection, the continuous human walk, replay inputs, display lock
import importlib.util
import json
import math
import sys
import threading
import time
from pathlib import Path

import pytest

from homeworld.sim import geometry
from homeworld.user.camera import HumanWalk, Station, build_walk, chaikin, frame_station, near_reachable, route_cells
from homeworld.sim.geometry import CAMERA_DY, angle_diff, box_share, project

WORLD_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, WORLD_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def grid_reach(nx=24, nz=16, hole=((8, 3), (12, 9))):
    """A 6 m by 4 m room on the 0.25 m grid with a block of furniture (no cells) in the middle."""
    out = []
    for i in range(nx):
        for j in range(nz):
            if hole[0][0] <= i <= hole[1][0] and hole[0][1] <= j <= hole[1][1]:
                continue
            out.append({"x": i * 0.25, "y": 0.9, "z": j * 0.25})
    return out


def objs():
    return [
        {"objectId": "FloorLamp|a", "objectType": "FloorLamp", "center": {"x": 0.3, "y": 0.92, "z": 3.9}, "size": {"x": 0.6, "y": 1.8, "z": 0.6}},
        {"objectId": "DeskLamp|b", "objectType": "DeskLamp", "center": {"x": 1.3, "y": 0.75, "z": 3.9}, "size": {"x": 0.3, "y": 0.3, "z": 0.3}},
        {"objectId": "Television|c", "objectType": "Television", "center": {"x": 4.5, "y": 1.1, "z": 3.9}, "size": {"x": 1.0, "y": 0.8, "z": 0.3}},
    ]


DEVICES = [{"id": "lamp_1", "object_id": "FloorLamp|a"}, {"id": "lamp_2", "object_id": "DeskLamp|b"}, {"id": "tv_1", "object_id": "Television|c"}]
STATIONS = [
    {"id": "doorway", "face": None, "keep_in_view": [], "distance_m": None, "dwell_s": 1.0},
    {"id": "lamps", "face": "lamp_1", "keep_in_view": ["lamp_2"], "distance_m": [0.8, 1.6, 1.2], "min_frame_share": 0.015, "dwell_s": 1.5},
    {"id": "tv", "face": "tv_1", "keep_in_view": [], "distance_m": [1.5, 2.5, 2.0], "dwell_s": 1.0},
]


# ---------------------------------------------------------------- geometry
def test_project_follows_vfov():
    cam = {"x": 0.0, "y": 1.5, "z": 0.0}
    p = {"x": 0.5, "y": 1.5, "z": 2.0}
    u90 = project(cam, 0.0, 0.0, p, 1280, 720, vfov_deg=90.0)[0]
    u60 = project(cam, 0.0, 0.0, p, 1280, 720, vfov_deg=60.0)[0]
    assert u60 - 0.5 == pytest.approx((u90 - 0.5) * math.tan(math.radians(45)) / math.tan(math.radians(30)), rel=1e-6)
    assert geometry.VFOV_DEG == 60.0 and project(cam, 0.0, 0.0, p, 1280, 720)[0] == pytest.approx(u60)
    assert geometry.hfov(60.0, 1280, 720) == pytest.approx(91.49, abs=0.05)


def test_box_share_grows_when_closer_and_narrower():
    c, sz = {"x": 0.0, "y": 1.5, "z": 2.0}, {"x": 0.3, "y": 0.3, "z": 0.3}
    cam = {"x": 0.0, "y": 1.5, "z": 0.0}
    a = box_share(cam, 0.0, 0.0, c, sz, 1280, 720, 90.0)
    b = box_share(cam, 0.0, 0.0, c, sz, 1280, 720, 60.0)
    assert 0 < a < b < 1


# ---------------------------------------------------------------- the walk
@pytest.fixture(scope="module")
def walk():
    reach = grid_reach()
    return build_walk(objs(), reach, DEVICES, STATIONS, vfov=60.0, scene="test", views={}), reach


def test_walk_is_human_paced_and_continuous(walk):
    w, reach = walk
    T, X, Z, Y = w._t, w._x, w._z, w._yaw
    speeds = [math.hypot(X[k] - X[k - 1], Z[k] - Z[k - 1]) / (T[k] - T[k - 1]) for k in range(1, len(T)) if T[k] - T[k - 1] > 1e-6]
    turns = [abs(angle_diff(Y[k - 1], Y[k])) / (T[k] - T[k - 1]) for k in range(1, len(T)) if T[k] - T[k - 1] > 1e-6]
    assert max(speeds) <= 0.66
    assert max(turns) <= 50.0  # 45 deg/s plus the bob and the settle
    dm, da = w.max_step()
    assert dm < 0.02 and da < 1.0  # one sample (1/60 s) never jumps
    assert all(near_reachable(x, z, reach, 0.2) for x, z in zip(X, Z))
    # eased: the first moving sample of a leg is slow
    k = next(k for k in range(1, len(T)) if math.hypot(X[k] - X[k - 1], Z[k] - Z[k - 1]) > 1e-6)
    assert math.hypot(X[k] - X[k - 1], Z[k] - Z[k - 1]) / (T[k] - T[k - 1]) < 0.1


def test_walk_stations_and_windows(walk):
    w, _ = walk
    assert [s.label for s in w.stations] == ["doorway", "lamps", "tv"]
    for s in w.stations:
        t0, t1 = w.station_window(s.label)
        p = w.pose_at(t1 - 0.05)  # where the runtime holds the clock
        assert p.label == s.label and not p.walking
        assert abs(angle_diff(p.yaw, s.yaw)) < 0.05 and abs(p.horizon - s.horizon) < 0.05
        assert math.hypot(p.x - s.x, p.z - s.z) < 1e-6
    mid = w.pose_at((w.station_window("doorway")[1] + w.station_window("lamps")[0]) / 2)
    assert mid.walking and mid.label in ("walk:doorway->lamps", "turn:lamps")


def test_walk_round_trip(walk):
    w, _ = walk
    w2 = HumanWalk.from_dict(json.loads(json.dumps(w.as_dict())))
    for t in [0.0, 0.37, 3.3, w.duration / 2, w.duration - 0.01, w.duration + 5]:
        a, b = w.pose_at(t), w2.pose_at(t)
        assert (round(a.x, 4), round(a.z, 4), round(a.yaw, 3), round(a.horizon, 3), a.label) == (
            round(b.x, 4), round(b.z, 4), round(b.yaw, 3), round(b.horizon, 3), b.label)


def test_turn_in_place_when_far_off():
    reach = grid_reach(hole=((99, 99), (99, 99)))
    st = [Station("a", 1.0, 1.0, 180.0, 5.0, 1.0), Station("b", 1.0, 3.0, 0.0, 5.0, 1.0)]
    w = HumanWalk("t", st, [[(1.0, 1.0)], chaikin(route_cells(reach, {"x": 1.0, "z": 1.0}, {"x": 1.0, "z": 3.0}))], 0.9)
    t_leave = w.station_window("a")[1]
    p1 = w.pose_at(t_leave + 1.0)  # still turning on the spot: 180 degrees at 45 deg/s peak
    assert math.hypot(p1.x - 1.0, p1.z - 1.0) < 1e-6 and p1.walking


def test_frame_station_centres_the_faced_device():
    reach = grid_reach()
    o = {x["objectId"]: x for x in objs()}
    dev = {d["id"]: d["object_id"] for d in DEVICES}
    fr = frame_station(STATIONS[1], o, dev, reach, 0.9, 60.0)
    assert 0.8 <= fr["dist"] <= 1.6
    cam = {"x": fr["x"], "y": 0.9 + CAMERA_DY, "z": fr["z"]}
    u, v, _ = project(cam, fr["yaw"], fr["horizon"], {"x": 0.3, "y": 0.92 + 0.22 * 1.8, "z": 3.9}, 1280, 720, 60.0)
    assert u == pytest.approx(0.5, abs=0.01) and v == pytest.approx(0.5, abs=0.01)
    assert fr["checks"]["DeskLamp|b"]["in_frame"]


# ---------------------------------------------------------------- replay inputs
def test_replay_pose_source_and_changes(walk, tmp_path):
    rr = _load("render_replay_t", "scripts/render_replay.py")
    w, _ = walk
    def row(t, tp):
        q = w.pose_at(tp)
        return {"t": t, "t_path": tp, "x": q.x, "y": w.agent_y + CAMERA_DY, "z": q.z, "yaw": q.yaw, "horizon": q.horizon}

    poses = [row(0.0, 0.0), row(1.0, 1.0), row(3.0, 1.0), row(4.0, 2.0)]  # held 2 s at path time 1
    src = rr.PoseSource(poses, w, None)
    assert src.mode == "walk.pose_at(t_path)" and src.check["match"]
    assert src.t_path(0.5) == pytest.approx(0.5) and src.t_path(2.0) == pytest.approx(1.0) and src.t_path(3.5) == pytest.approx(1.5)
    assert src.agent_y == pytest.approx(w.agent_y)
    p = src.at(3.5)
    q = w.pose_at(1.5)
    assert (p["x"], p["z"], p["yaw"]) == pytest.approx((q.x, q.z, q.yaw))
    bad = [dict(r, x=r["x"] + 1.0) for r in poses]  # a walk.json that does not reproduce the log: use the ticks
    assert rr.PoseSource(bad, w, None).mode == "ticks interpolated"
    plain = rr.PoseSource([dict(r, yaw=350.0 if r["t"] == 0 else 10.0) for r in poses if r["t"] < 2], None, None)
    assert plain.at(0.5)["yaw"] == pytest.approx(0.0, abs=1e-6) or plain.at(0.5)["yaw"] == pytest.approx(360.0, abs=1e-6)
    wev = [{"t": 0.0, "device_id": "lamp_1", "field": "on", "old": None, "new": False, "source": "initial"},
           {"t": 0.0, "device_id": "lamp_2", "field": "place", "new": {"old_objectId": "DeskLamp|x", "objectId": "DeskLamp|y", "on": "SideTable|z",
                                                                         "offset": [0, 0]}},
           {"t": 12.5, "device_id": "lamp_1", "field": "on", "old": False, "new": True, "source": "assistant"}]
    ch = rr.state_changes([], wev)
    assert ch == [(0.0, "lamp_1", "on", False), (12.5, "lamp_1", "on", True)]
    assert rr.placements([], wev) == [("DeskLamp|x", "SideTable|z", [0, 0], "lamp_2")]


# ---------------------------------------------------------------- display lock
def test_display_allocation_is_atomic(monkeypatch, tmp_path):
    tc = _load("thor_common_t", "src/sim/thor_common.py")
    taken: set = set()
    monkeypatch.setattr(tc, "DISPLAY_LOCK", tmp_path / "lock")
    monkeypatch.setattr(tc, "free_display", lambda start=77: min(d for d in range(start, start + 40) if d not in taken))

    def fake_start(d, w, h):
        time.sleep(0.05)  # the gap in which an unlocked pick would collide
        if d in taken:
            raise RuntimeError("taken")
        taken.add(d)
        return object()

    monkeypatch.setattr(tc, "start_xvfb", fake_start)
    got = []
    ths = [threading.Thread(target=lambda: got.append(tc.start_xvfb_locked()[0])) for _ in range(4)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    assert sorted(got) == [77, 78, 79, 80]


def test_warmup_poses_cover_the_walk_and_stations(walk):
    from homeworld.user.camera import warmup_poses

    w, _ = walk
    ps = warmup_poses(w)
    assert len(ps) >= int(w.duration) + len(w.stations)
    assert all(p["y"] == w.agent_y for p in ps)
    for s in w.stations:
        assert any(abs(p["x"] - s.x) < 1e-3 and abs(p["z"] - s.z) < 1e-3 and abs(angle_diff(p["yaw"], s.yaw)) < 2.0 for p in ps)
