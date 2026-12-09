# pointer robot_hand tests: the hand's math (always) and one THOR pointing frame (HW_THOR_TESTS=1)
"""The robot hand (src/pointer, docs/POINTER.md).

Always: the fingertip lands on the target's pixel at every pose, the hand's axes and Unity Euler angles agree, the reach,
hold and lowering over time, the side rule, the setting wiring. With ``HW_THOR_TESTS=1`` (a render slot is taken, like
scripts/pointer/slot.sh; the test waits for one): one AI2-THOR frame of the movie-night living room with the hand
pointing at the floor lamp; THOR's instance mask of the hand must be in the frame and its fingertip within
``TIP_PX`` pixels of the lamp's projected point.
"""
from __future__ import annotations

import fcntl
import math
import os
import random
import time
from pathlib import Path

import pytest

from homeworld.pointer import hand as H

W, HH, VFOV = 1280, 720, 60.0
TIP_PX = 12.0  # the fingertip's largest allowed distance from the target's pixel in a THOR frame (1280 x 720)


def _rot_from_euler(e: dict):
    """Unity's R = Ry Rx Rz (degrees) as columns x, y, z."""
    a, b, g = (math.radians(e[k]) for k in ("x", "y", "z"))
    ca, sa, cb, sb, cg, sg = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(g), math.sin(g)
    Ry = [[cb, 0, sb], [0, 1, 0], [-sb, 0, cb]]
    Rx = [[1, 0, 0], [0, ca, -sa], [0, sa, ca]]
    Rz = [[cg, -sg, 0], [sg, cg, 0], [0, 0, 1]]

    def mm(A, B):
        return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]

    R = mm(mm(Ry, Rx), Rz)
    return [tuple(R[i][c] for i in range(3)) for c in range(3)]


def _rand_case(rng):
    cam = {"x": rng.uniform(-3, 3), "y": 1.585, "z": rng.uniform(-3, 3), "yaw": rng.uniform(0, 360), "horizon": rng.uniform(-10, 30)}
    f, r, u = H.basis(cam["yaw"], cam["horizon"])
    d = rng.uniform(1.0, 4.0)
    px, py = rng.uniform(0.1, 0.9) * W, rng.uniform(0.15, 0.85) * HH
    fy = (HH / 2) / math.tan(math.radians(VFOV / 2))
    xc, yc = (px - W / 2) / fy, -(py - HH / 2) / fy
    v = [f[i] + r[i] * xc + u[i] * yc for i in range(3)]
    n = math.sqrt(sum(c * c for c in v))
    tgt = tuple(cam[k] + v[i] / n * d for i, k in enumerate("xyz"))
    return cam, tgt, (px, py)


def test_tip_lands_on_the_target_pixel():
    rng = random.Random(7)
    for _ in range(200):
        cam, tgt, (px, py) = _rand_case(rng)
        for side in ("R", "L"):
            h = H.hand_world(cam, tgt, 1.0, side, W, HH, VFOV)
            p = h["position"]
            uv = H.project(cam, (p["x"], p["y"], p["z"]), W, HH, VFOV)
            assert uv is not None and math.hypot(uv[0] - px, uv[1] - py) < 0.5
            assert abs(math.dist((cam["x"], cam["y"], cam["z"]), (p["x"], p["y"], p["z"])) - H.TIP_DIST) < 1e-6


def test_axes_are_a_rotation_and_euler_matches():
    rng = random.Random(11)
    for _ in range(200):
        cam, tgt, _ = _rand_case(rng)
        s = rng.choice([0.0, 0.3, 1.0])
        h = H.hand_world(cam, tgt, s, rng.choice("RL"), W, HH, VFOV)
        xa, ya, za = h["axes"]["x"], h["axes"]["y"], h["axes"]["z"]
        for a in (xa, ya, za):
            assert abs(sum(c * c for c in a) - 1) < 1e-9
        assert abs(sum(p * q for p, q in zip(xa, ya))) < 1e-9 and abs(sum(p * q for p, q in zip(ya, za))) < 1e-9
        cx = (ya[1] * za[2] - ya[2] * za[1], ya[2] * za[0] - ya[0] * za[2], ya[0] * za[1] - ya[1] * za[0])
        assert max(abs(p - q) for p, q in zip(cx, xa)) < 1e-9  # x = y cross z: a proper rotation (Unity's LookRotation frame)
        R = _rot_from_euler(h["rotation"])
        for got, want in zip(R, (xa, ya, za)):
            assert max(abs(p - q) for p, q in zip(got, want)) < 1e-6


def test_the_finger_points_from_the_arm_toward_the_target_in_the_picture():
    """The knuckle (10 cm back along the finger) projects between the arm's entry point and the tip."""
    rng = random.Random(3)
    for _ in range(100):
        cam, tgt, (px, py) = _rand_case(rng)
        side = H.side_of((px, py), None, W)
        h = H.hand_world(cam, tgt, 1.0, side, W, HH, VFOV)
        p, z = h["position"], h["axes"]["z"]
        k = H.project(cam, (p["x"] - 0.1 * z[0], p["y"] - 0.1 * z[1], p["z"] - 0.1 * z[2]), W, HH, VFOV)
        ex, ey = H.entry_px(side, (px, py), W, HH)
        g = (px - ex, py - ey)
        kk = (k[0] - px, k[1] - py)
        assert (kk[0] * g[0] + kk[1] * g[1]) < 0  # the knuckle lies back toward the entry
        assert k[1] > py  # and below the tip


def test_reach_hold_lower():
    assert H.phase(0.9, 1.0, None) is None
    assert H.phase(1.0, 1.0, None) == 0.0
    assert H.phase(1.0 + H.REACH_S / 2, 1.0, None) == pytest.approx(0.5)
    assert H.phase(5.0, 1.0, None) == 1.0
    assert H.phase(5.0, 1.0, 5.0) == pytest.approx(1.0)
    assert H.phase(5.0 + H.LOWER_S / 2, 1.0, 5.0) == pytest.approx(0.5)
    assert H.phase(5.0 + H.LOWER_S, 1.0, 5.0) is None
    assert H.phase(1.2, 1.0, 1.1) < 1.0 / 3  # a short row lowers from where its reach got to
    rows = [{"t0": 1.0, "t1": 3.0, "device": "a"}, {"t0": 3.2, "t1": None, "device": "b"}]
    assert H.active_row(2.0, rows)[0]["device"] == "a"
    assert H.active_row(3.25, rows)[0]["device"] == "b"  # the newer row wins while the older one lowers
    assert H.active_row(0.5, rows) is None
    tg = {"a": (0.0, 1.2, 3.0), "b": (0.5, 1.0, 3.0)}
    pose = {"x": 0.0, "z": 0.0, "yaw": 0.0, "horizon": 5.0}
    assert H.hand_state(pose, 0.5, rows, tg, agent_y=0.9)["hidden"]
    up = H.hand_state(pose, 2.0, rows, tg, agent_y=0.9)
    assert not up["hidden"] and up["device"] == "a" and up["s"] == 1.0
    reach = H.hand_state(pose, 1.0 + H.REACH_S / 3, rows, tg, agent_y=0.9)
    assert reach["position"]["y"] < up["position"]["y"]  # it comes up from below
    # the same inputs, the same hand (live and replay call this one function)
    assert H.hand_state(pose, 2.0, rows, tg, agent_y=0.9) == up


def test_side_rule():
    assert H.side_of((800, 300), None, W) == "R"
    assert H.side_of((500, 300), None, W) == "L"
    assert H.side_of((600, 300), (800, 300), W) == "L"  # the other device right of the target: the arm comes from the left
    assert H.side_of((600, 300), (400, 300), W) == "R"
    assert H.side_of((100, 300), (800, 300), W) == "R"  # near the left edge: always the right hand, across the picture
    assert H.side_of((1200, 300), (100, 300), W) == "L"


def test_robot_hand_is_a_pointer_drawn_by_thor_not_on_the_frame():
    import numpy as np
    from PIL import Image

    from homeworld.sim import glasses as G

    assert "robot_hand" in G.POINTERS and "robot_hand" in G.IN_SCENE
    img = Image.new("RGB", (W, HH), (128, 128, 128))
    out = G.draw(img, [], {"target": (640.0, 300.0), "avoid_x": None}, pointer="robot_hand")
    ref = G.vignette(img)
    assert (np.asarray(out) == np.asarray(ref)).all()  # nothing but the vignette: the hand is in the render
    with pytest.raises(ValueError):
        G.pointer_alpha((W, HH), "robot_hand", (640.0, 300.0))


def test_tasks_default_to_robot_hand():
    from homeworld.runtime.run import _pointer_for

    settings = {"pointer": "finger_flat", "hand_pointer": "robot_hand"}
    assert _pointer_for({"format": "home"}, settings) == "robot_hand"
    assert _pointer_for(None, settings) == "finger_flat"
    assert _pointer_for({"format": "home"}, {"pointer": "finger_flat", "hand_pointer": "gaze_dot"}) == "gaze_dot"


def test_the_hand_mesh_is_built():
    import json

    d = Path(H.__file__).resolve().parents[2] / "data" / "pointer" / "robot_hand"
    for side in ("R", "L"):
        a = json.loads((d / f"robot_hand_{side}.json").read_text())
        assert len(a["vertices"]) == len(a["normals"]) == len(a["uvs"]) and len(a["triangles"]) % 3 == 0
        tip = max(a["vertices"], key=lambda v: v["z"])
        assert abs(tip["z"]) < 0.002 and abs(tip["x"]) < 0.012 and abs(tip["y"]) < 0.012  # the origin is the fingertip
    assert (d / "robot_hand_albedo.png").is_file()


# ---------------------------------------------------------------- one real THOR frame (opt in)
LOCKS = Path("var/locks")
thor = pytest.mark.skipif(os.environ.get("HW_THOR_TESTS") != "1", reason="AI2-THOR frame tests run with HW_THOR_TESTS=1 (a render slot)")


def _slot(wait_s: float = 3600.0):
    if not LOCKS.is_dir():
        return None
    t0 = time.time()
    while True:
        while (LOCKS / "hw_live_call_running").exists():
            time.sleep(5)
        for k in (1, 3, 2):
            f = open(LOCKS / f"hw_render_{k}.lock", "a")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except OSError:
                f.close()
        if time.time() - t0 > wait_s:
            pytest.skip("no render slot free")
        time.sleep(5)


@thor
def test_thor_frame_hand_in_view_and_fingertip_on_the_lamp(tmp_path):
    from homeworld.pointer.live import RobotHandWorld

    os.nice(max(0, 10 - os.nice(0)))
    slot = _slot()
    w = RobotHandWorld(stderr_path=tmp_path / "sidecar.stderr.log")
    try:
        rep = w.start(width=W, height=HH, scene="ArchitecTHOR-Test-03", fov=VFOV, segmentation=True, lp_threads=8)
        assert all(v is True for v in rep["robot_hand"]["created"].values())
        rep = w.reset("ArchitecTHOR-Test-03", None)
        assert not any(o["objectId"].startswith("PointerHand_") for o in rep["objects"])  # never listed as a device
        lamp = next(o for o in rep["objects"] if o["objectId"] == "FloorLamp|+00.32|-00.01|-02.79")
        tgt = H.target_point(lamp)
        agent_y = 0.9009991884231567
        for stand, t in (((1.0, -0.5), 1.0), ((2.25, 0.5), 0.25)):  # 2.3 m and 4 m from the lamp; the second mid-reach
            dx, dz = tgt[0] - stand[0], tgt[2] - stand[1]
            yaw = math.degrees(math.atan2(dx, dz)) % 360 + 6.0
            hz = math.degrees(math.atan2(agent_y + H.CAMERA_DY - tgt[1], math.hypot(dx, dz))) + 3.0
            pose = {"x": stand[0], "z": stand[1], "yaw": yaw, "horizon": hz}
            rows = [{"t0": 0.0, "t1": None, "device": "floorlamp_1", "right": None}]
            hs = H.hand_state(pose, t, rows, {"floorlamp_1": tgt}, W, HH, VFOV, agent_y=agent_y)
            r = w.call("pose", x=stand[0], y=agent_y, z=stand[1], yaw=yaw, horizon=hz, force=True, path=str(tmp_path / f"f{t}.png"),
                       hand=hs, hand_mask=True)
            assert r["ok"] and r["hand"]["ok"]
            m = r["hand_mask"]
            cam = {"x": stand[0], "y": agent_y + H.CAMERA_DY, "z": stand[1], "yaw": yaw, "horizon": hz}
            tp = H.project(cam, tgt, W, HH, VFOV)
            if hs["s"] >= 1.0:
                assert m["px"] > 0.01 * W * HH  # the hand is in the frame
                assert math.hypot(m["tip"][0] - tp[0], m["tip"][1] - tp[1]) <= TIP_PX
            else:
                assert m["px"] > 0  # mid-reach: on its way in from below
                assert m["tip"][1] > tp[1] + 20
        r = w.call("render", path=str(tmp_path / "down.jpg"), hand={"hidden": True}, hand_mask=True)
        assert r["hand_mask"]["px"] == 0  # lowered: gone from the picture
    finally:
        w.stop()
        if slot is not None:
            slot.close()
