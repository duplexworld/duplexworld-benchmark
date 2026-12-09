# plug motion tests: the plug in the hand, power only once seated, live equals replay
"""The robot hand carries the bedside lamp's plug to the socket (src/pointer/plug_motion.py, live_plug.py;
docs/POINTER.md "Plug motion")."""
from __future__ import annotations

import asyncio
import math
from pathlib import Path

import pytest
import yaml

from homeworld.pointer import live_plug as LP
from homeworld.pointer import plug_motion as M

CAM = {"x": -5.2459, "y": 1.17, "z": -1.848, "yaw": 334.4, "horizon": 45.9}  # the hero call's seat at its fix
HERO = Path("worlds/homeworld/experiments/scenarios/home_m01_bedtime_reading/video_zoom/gptlive_az_hero_u1/record")


def _p(d):
    return (d["position"]["x"], d["position"]["y"], d["position"]["z"])


def test_the_plug_is_in_the_hand_while_it_is_carried():
    for k in range(60):
        tr = M.ATTACH + (M.SEAT_S - M.ATTACH) * k / 60
        st = M.state_at(100.0 + tr, 100.0, CAM)
        assert st["hand_pinch"] is not None and st["hand_open"] is None and st["plug"] is not None
        assert st["hand_pinch"]["rotation"] == pytest.approx(st["plug"]["rotation"], abs=1e-6)  # turned with the hand
        if tr >= M.SEAT_S:
            continue
        tq = M.tail_time(M.tail_index(tr))  # the moving plug steps on the baked cord's grid
        assert st["tail"] == M.tail_index(tr) and abs(tq - tr) <= M.TAIL_DT
        p, q = M.plug_pose(tq)
        up = M.axes(q)[1]
        grip = _p(st["hand_pinch"])
        assert math.dist(grip, tuple(p[i] + up[i] * M.GRIP_UP for i in range(3))) < 1e-9  # held at the fingertips
        assert st["cord"] == "dynamic" and st["common"]
        # the cord (the baked shape of this step) ends at the plug's back and never goes under the floor
        pts = M.cord_points(tq)
        back = tuple(p[i] - M.axes(q)[2][i] * M.PLUG_BACK for i in range(3))
        assert math.dist(pts[-1], back) < 1e-6 and math.dist(pts[0], M.A) < 1e-6
        assert min(y for _, y, _ in pts) >= M.CORD_R - 1e-9


def test_the_motion_reaches_grasps_carries_inserts_releases():
    names = [M.state_at(100.0 + k * 0.05, 100.0, CAM)["phase"] for k in range(int(M.END_S / 0.05))]
    order = ["get_up", "reach", "grasp", "carry", "insert", "release", "lower", "back_to_bed"]
    assert [n for i, n in enumerate(names) if i == 0 or names[i - 1] != n] == order
    assert M.state_at(99.99, 100.0, CAM) is None and M.state_at(100.0 + M.END_S, 100.0, CAM) is None
    p_end, _ = M.plug_pose(M.SEAT_S)
    assert math.dist(p_end, M.P1) < 1e-9  # seated exactly where the baked plugged cord's plug is
    assert math.dist(M.plug_pose(0.5)[0], M.P0) < 1e-9  # lying where the baked unplugged cord's plug is
    st = M.state_at(100.0 + M.SEAT_S + 0.05, 100.0, CAM)
    assert st["seated"] and st["cord"] == "plugged" and st["plug"] is None  # the baked plugged cord takes over
    assert 0.0 < st["lamp_ramp"] < 1.0 and M.state_at(100.0 + M.SEAT_S + M.RAMP_S + 0.01, 100.0, CAM)["lamp_ramp"] is None
    # the hand comes in and goes out of the picture (below and right of it), from her crouch
    for tr in (M.REACH_START, M.HAND_END - 1e-3):
        cam = M.camera_at(tr, dict(CAM))
        h = M.hand_pose(tr, cam)
        r, u, f, e = M.cam_frame(cam)
        d = tuple(h["grip"][i] - e[i] for i in range(3))
        zc = sum(d[i] * f[i] for i in range(3))
        xc = sum(d[i] * r[i] for i in range(3)) / zc
        yc = sum(d[i] * u[i] for i in range(3)) / zc
        assert abs(xc) > math.tan(math.radians(45.6)) or abs(yc) > math.tan(math.radians(30))
    assert M.hand_pose(M.REACH_START - 0.01, CAM) is None and M.hand_pose(M.HAND_END, CAM) is None


def test_she_walks_to_the_plug_and_back_and_the_hand_stays_within_arm_s_reach():
    base = dict(CAM)
    assert M.camera_at(0.0, base) == pytest.approx(base) and M.camera_at(M.END_S - 1e-6, base) == pytest.approx(base, abs=1e-4)
    prev = None
    for k in range(int(M.END_S / 0.02)):
        tr = k * 0.02
        c = M.camera_at(tr, base)
        if prev is not None:  # smooth: no jump between 50 Hz samples
            assert math.dist((c["x"], c["y"], c["z"]), (prev["x"], prev["y"], prev["z"])) < 0.04  # under 2 m/s
        prev = c
        h = M.hand_pose(tr, c)
        if h is not None and M.REACH_END <= tr < M.BACKOFF_END:
            assert math.dist(h["grip"], (c["x"], c["y"], c["z"])) <= 0.72  # a normal arm: hand within about 0.7 m of her eye
    crouch = M.camera_at(2.0, base)
    assert crouch["y"] < 0.8 and math.dist((crouch["x"], crouch["z"]), (base["x"], base["z"])) > 0.6  # she got up and crouched
    lean = M.camera_at(3.5, base)
    sock = (M.S.SOCKET["x"], M.S.LOWER_Y, M.S.SOCKET["z"])
    assert math.dist((lean["x"], lean["y"], lean["z"]), sock) < 0.7  # leaning in, about 0.6 m from the socket


def test_the_walk_wrapper_and_the_replay_compose_the_same_pose():
    from homeworld.pointer.live_plug import PlugWalk
    from homeworld.sim.geometry import CAMERA_DY
    from homeworld.user.camera import Pose
    from homeworld.user.head_wobble import WobbleWalk, apply

    class Walk:
        agent_y = 0.495

        def pose_at(self, tp):
            return Pose(-5.2459, -1.848, 334.4, 45.9, "st3", False)

    clock = {"t": 0.0}
    motions = [{"device_id": "tablelamp_bed", "t_start": 144.426}]
    live = WobbleWalk(PlugWalk(Walk(), lambda: clock["t"], motions), lambda: clock["t"])
    for k in range(70):
        t = 144.0 + k * 0.1
        clock["t"] = t
        p = live.pose_at(80.0)
        base = {"x": -5.2459, "z": -1.848, "yaw": 334.4, "horizon": 45.9, "y": 0.495 + CAMERA_DY}
        m = M.active(motions, t)
        q = M.camera_at(t - m["t_start"], base) if m else base
        q = apply(q, t)
        assert (p.x, p.z, p.yaw, p.horizon) == pytest.approx((q["x"], q["z"], q["yaw"], q["horizon"]))
        assert live.agent_y + CAMERA_DY == pytest.approx(q["y"])  # her eye height goes with the pose


def test_live_and_replay_give_the_same_hand_and_plug_at_the_same_t():
    class Ep:
        def __init__(self):
            self.plug_motions = [{"device_id": "tablelamp_bed", "t_start": 144.426, "seated": False}]

        def now(self):
            return 0.0

    ep = Ep()
    for k in range(80):
        t = 144.2 + k * 0.05
        live = LP.source(ep, CAM, t)
        m = M.active(ep.plug_motions, t)
        replay = None if m is None else M.state_at(t, float(m["t_start"]), CAM)  # what render_replay.py computes per frame
        assert live == replay


def _hero_overlay():
    from homeworld.overlay import stages as S

    cfg = S._on(S.normalise_task(yaml.safe_load(S.scenario_path("home_m01_bedtime_reading").read_text(encoding="utf-8"))))
    return cfg, S.build_overlay(cfg, S.load_card(cfg["home"]))


def test_the_lamp_gets_power_only_once_the_plug_is_seated():
    cfg, ov = _hero_overlay()
    did = "tablelamp_bed"
    if did not in ov.things:
        pytest.skip("the hero task has no tablelamp_bed")

    class Clock:
        def __init__(self):
            self.t = 144.426

        def now(self):
            return self.t

        async def sleep(self, s):
            self.t += s

    class Rec:
        def __init__(self):
            self.rows = []

        def write(self, name, row):
            self.rows.append((name, row))

    class AW:
        def __init__(self):
            self.calls = []

        async def call(self, *a, **kw):
            self.calls.append(a[0])
            return {"ok": True}

    class World:
        plug_source = None

    class Ep:
        def __init__(self):
            self.fault, self.clock, self.rec, self.aw, self.events = ov, Clock(), Rec(), AW(), []
            self.current_ask = "st3"
            self.side_notes = []

        def now(self):
            return self.clock.now()

        def dev(self, d):
            return {"object_id": M.LAMP_OBJECT} if d == did else {}

        def ev(self, kind, **kw):
            self.events.append((kind, round(self.now(), 3), kw))

    ep = Ep()
    t = ov.things[did]
    t.plugged = False
    for x in ov.things.values():
        ov._settle(x)
    LP.install(ep, World())

    async def run():
        r = ov.user_fix("plug_in", did)
        assert r["changed"] and not t.plugged  # reported as done, but the plug is still in her hand
        assert not r["note"].startswith("You pushed")  # so she does not say "It's plugged in now" yet (user.plot)
        rec, _ = ov.apply("set_power", {"device_id": did, "on": True})
        assert "did not start" in str(rec)  # no power yet: the assistant's switch is refused as before
        await asyncio.sleep(0)  # the seat task runs (the fake clock jumps to the seat)
        for _ in range(5):
            await asyncio.sleep(0)
        assert t.plugged
        rec2, _ = ov.apply("set_power", {"device_id": did, "on": True})
        assert "did not start" not in str(rec2)

    asyncio.run(run())
    kinds = [k for k, _, _ in ep.events]
    assert kinds == ["plug_motion_start", "plug_seated"]
    t_start = ep.events[0][2]["t_start"]
    t_seat = ep.events[1][2]["t_seat"]
    assert t_seat == pytest.approx(t_start + M.SEAT_S, abs=1e-3)
    assert ("world_events", "plug_seated") in [(n, r["field"]) for n, r in ep.rec.rows]
    assert "set_overlay" in ep.aw.calls
    (t_note, note), = ep.side_notes  # her "You pushed ..." note, the one user.plot turns into her report, at the seat
    assert note.startswith("You pushed") and t_note == pytest.approx(t_seat, abs=1e-3)


@pytest.mark.skipif(not (HERO / "world_events.jsonl").is_file(), reason="the hero call's record is not on this machine")
def test_the_replay_seats_the_hero_call_s_plug_seat_s_after_its_fix():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import render_replay as RR

    setup = RR.read_json(HERO / "setup.json")
    cr = RR.CueReplay(HERO, setup, RR.read_jsonl(HERO / "events.jsonl"))
    devs = {d["id"]: d for d in setup["devices"]}
    snaps, changes, _ = cr.timeline(devs)
    (m,) = cr.plug_motions
    assert m["t_start"] == pytest.approx(144.426) and m["t_seat"] == pytest.approx(144.426 + M.SEAT_S)
    plugged_t = [t for t, ov in snaps if ov.things["tablelamp_bed"].plugged]
    assert min(plugged_t) == pytest.approx(144.426 + M.SEAT_S)
