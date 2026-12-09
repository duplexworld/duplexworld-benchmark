# new HomeWorld head wobble tests: a pure function of call time, the walk wrapper, framing and pointing kept
"""The glasses' head wobble (src/user/head_wobble.py, setting head_wobble, docs/POINTER.md "Head wobble")."""
from __future__ import annotations

import math

import pytest

from homeworld.user import head_wobble as HW
from homeworld.user.camera import Pose

W, H, VFOV = 1280, 720, 60.0


def test_offsets_are_the_clip_s_and_deterministic():
    p = HW.WOBBLE
    assert (p["lateral_m"], p["lateral_period_s"], p["yaw_deg"], p["yaw_period_s"], p["horizon_deg"], p["horizon_period_s"]) == (
        0.04, 3.0, 1.2, 2.6, 0.6, 1.9)
    ts = [k * 0.01 for k in range(3000)]
    offs = [HW.offsets(t) for t in ts]
    assert offs == [HW.offsets(t) for t in ts]  # the same call time, the same wobble (live and replay)
    assert max(abs(o[0]) for o in offs) == pytest.approx(0.04, abs=1e-4)
    assert max(abs(o[1]) for o in offs) == pytest.approx(1.2, abs=1e-3)
    assert max(abs(o[2]) for o in offs) == pytest.approx(0.6, abs=1e-3)
    # smooth: no step between 24 fps frames larger than the sine's slope allows
    for a, b in zip(offs, offs[1:]):
        assert abs(b[1] - a[1]) < 1.2 * 2 * math.pi / 2.6 * 0.01 + 1e-9


def test_apply_moves_along_the_camera_right_and_keeps_other_keys():
    t = 0.75  # a quarter of the 3 s sway: full sideways offset
    for yaw in (0.0, 90.0, 200.0, 315.0):
        q = HW.apply({"x": 1.0, "z": 2.0, "yaw": yaw, "horizon": 5.0, "label": "lamps"}, t)
        lat, dyaw, dhz = HW.offsets(t)
        r = (math.cos(math.radians(yaw)), -math.sin(math.radians(yaw)))
        assert q["x"] - 1.0 == pytest.approx(lat * r[0]) and q["z"] - 2.0 == pytest.approx(lat * r[1])
        assert math.isclose((q["yaw"] - yaw - dyaw) % 360, 0.0, abs_tol=1e-9) or math.isclose((q["yaw"] - yaw - dyaw) % 360, 360.0, abs_tol=1e-9)
        assert q["horizon"] == pytest.approx(5.0 + dhz) and q["label"] == "lamps"


class _Walk:
    agent_y = 0.9
    stations = ["s"]
    kind = "human_walk"

    def pose_at(self, tp):
        return Pose(1.0 + 0.1 * tp, 2.0, 180.0, 4.0, "lamps", False)

    def station_window(self, label):
        return (1.0, 5.0)

    def as_dict(self):
        return {"kind": self.kind, "agent_y": self.agent_y}


def test_wobble_walk_is_the_walk_plus_the_wobble_at_the_call_clock():
    clock = {"t": 12.3}
    w = HW.WobbleWalk(_Walk(), lambda: clock["t"])
    p = w.pose_at(4.0)
    q = HW.apply({"x": 1.4, "z": 2.0, "yaw": 180.0, "horizon": 4.0}, 12.3)
    assert (p.x, p.z, p.yaw, p.horizon) == pytest.approx((q["x"], q["z"], q["yaw"], q["horizon"]))
    assert p.label == "lamps" and p.walking is False  # the station logic reads these: unchanged
    assert w.agent_y == 0.9 and w.stations == ["s"] and w.station_window("lamps") == (1.0, 5.0) and w.kind == "human_walk"
    d = w.as_dict()
    assert HW.params_of(d) == HW.WOBBLE and HW.params_of({"kind": "human_walk"}) is None
    f = HW.wobble_factory(lambda *a: (_Walk(), {"info": 1}), lambda: 0.0)
    ww, info = f([], [], [], {})
    assert isinstance(ww, HW.WobbleWalk) and info == {"info": 1}


def test_setting_values():
    assert HW.is_on(True) and HW.is_on("true") and HW.is_on("1")
    assert not HW.is_on(False) and not HW.is_on("false") and not HW.is_on("off") and not HW.is_on("0")


def test_framing_margin_holds():
    """A station frames each keep_in_view device's centre at least 0.06 of the frame inside its edges
 (camera.frame_candidates). The wobble moves a point 1 m or more away by less than that."""
    from homeworld.pointer.hand import project

    worst_u, worst_v = 0.0, 0.0
    for d in (1.0, 1.5, 2.5, 4.0):
        for t in [k * 0.05 for k in range(240)]:
            for u0, v0 in ((0.06, 0.5), (0.94, 0.5), (0.5, 0.06), (0.5, 0.94), (0.5, 0.5)):
                cam = {"x": 0.0, "y": 1.585, "z": 0.0, "yaw": 0.0, "horizon": 0.0}
                fy = (H / 2) / math.tan(math.radians(VFOV / 2))
                p = ((u0 * W - W / 2) / fy * d, cam["y"] - (v0 * H - H / 2) / fy * d, d)
                q = HW.apply({"x": 0.0, "z": 0.0, "yaw": 0.0, "horizon": 0.0}, t)
                c2 = {"x": q["x"], "y": cam["y"], "z": q["z"], "yaw": q["yaw"], "horizon": q["horizon"]}
                uv = project(c2, p, W, H, VFOV)
                worst_u = max(worst_u, abs(uv[0] / W - u0))
                worst_v = max(worst_v, abs(uv[1] / H - v0))
    assert worst_u < 0.06 and worst_v < 0.06


def test_pointing_stays_on_target_under_the_wobble():
    """The hand is placed from the very pose the frame is rendered with (the wobbled one): its tip stays on the target."""
    from homeworld.pointer import hand as PH

    tgt = (0.32, 1.33, -2.79)
    rows = [{"t0": 0.0, "t1": None, "device": "lamp", "right": None}]
    for t in [1.0 + k * 0.37 for k in range(40)]:
        pose = HW.apply({"x": 1.0, "z": -0.5, "yaw": 200.0, "horizon": 8.0}, t)
        h = PH.hand_state(pose, t, rows, {"lamp": tgt}, W, H, VFOV, agent_y=0.9009991884231567)
        cam = PH.cam_of(pose, 0.9009991884231567)
        tp = PH.project(cam, tgt, W, H, VFOV)
        p = h["position"]
        uv = PH.project(cam, (p["x"], p["y"], p["z"]), W, H, VFOV)
        assert math.hypot(uv[0] - tp[0], uv[1] - tp[1]) < 0.5


def test_run_wraps_the_walk_by_default():
    from homeworld.runtime.run import _wobbled

    class Clock:
        def now(self):
            return 3.0

    f = lambda *a: (_Walk(), {})  # noqa: E731
    assert isinstance(_wobbled(f, {}, Clock())([], [], [], {})[0], HW.WobbleWalk)
    assert isinstance(_wobbled(f, {"head_wobble": True}, Clock())([], [], [], {})[0], HW.WobbleWalk)
    assert _wobbled(f, {"head_wobble": False}, Clock()) is f
    assert _wobbled(f, {"head_wobble": "false"}, Clock()) is f
