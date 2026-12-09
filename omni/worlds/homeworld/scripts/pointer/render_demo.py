# pointer robot_hand demo: the movie-night living room, the user points at the floor lamp and at the table lamp
"""Run with the tau2av interpreter under a render slot (it starts the sidecar, ``src/pointer/sidecar.py``):

 bash scripts/pointer/slot.sh $TAU2AV_PY -s scripts/pointer/render_demo.py --out DIR

What it makes, in plain words: the living room of task home_e01_movie_night (the table lamp moved onto the side
table, the TV on, both lamps off). The user stands at three distances from the floor lamp (about 1.5, 2.5 and 3.5 m) and
points at it with the robot hand, and at the table lamp from the near two, looking at the lamp she points at and
saying "Can you turn this lamp on?". Then a
3 s clip at 24 fps: her head sways a little while she reaches in (0.6 s), holds, and lowers (0.5 s).

Every frame goes through the real path of a call: the sidecar, the hand posed by ``pointer.hand.hand_state``
in the step before the picture, the glasses layer (``glasses.draw``, the vignette). One frame is rendered both ways,
as the live call does (``RobotHandWorld.render`` with its hand source) and as a replay would (``hand_state`` then
``pose`` with ``path`` and ``hand``), and the two pictures are compared pixel by pixel.

Writes ``DIR/stills/*.jpg``, ``DIR/clip/%06d.jpg``, ``DIR/robot_hand_movie_night.mp4``, ``DIR/demo.json`` (per frame: the
hand, its fingertip from THOR's instance mask, the target's pixel and the distance between them).
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

from tau2.worlds import activate, load_world

ROOT = Path(__file__).resolve().parents[2]
activate(load_world(ROOT))

from homeworld.pointer.hand import CAMERA_DY, hand_state, project, target_point  # noqa: E402
from homeworld.pointer.live import RobotHandWorld  # noqa: E402

FLOOR_LAMP = "FloorLamp|+00.32|-00.01|-02.79"
DESK_LAMP = "DeskLamp|-03.00|+00.70|-03.25"
SIDE_TABLE = "SideTable|+01.44|00.00|-02.66"
TV = "Television|+02.56|+01.21|-02.67"
W, H, VFOV = 1280, 720, 60.0


def args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--dists", default="1.5,2.5,3.5")
    ap.add_argument("--clip-s", type=float, default=3.0)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--quality", type=int, default=92)
    return ap.parse_args()


def aim(stand: dict, tgt, agent_y: float, du: float = -0.08, dv: float = -0.04) -> tuple:
    """(yaw, horizon) that put ``tgt`` at (0.5 + du, 0.5 + dv) of the picture: the lamp a little left of and above the
 middle, so the arm coming from the lower right has room."""
    dx, dz = tgt[0] - stand["x"], tgt[2] - stand["z"]
    cam_y = agent_y + CAMERA_DY
    yaw = math.degrees(math.atan2(dx, dz)) % 360
    hz = math.degrees(math.atan2(cam_y - tgt[1], math.hypot(dx, dz)))
    hfov = math.degrees(2 * math.atan(math.tan(math.radians(VFOV / 2)) * W / H))
    return (yaw - du * hfov) % 360, max(-30.0, min(60.0, hz - dv * VFOV))


def glasses(path: Path, quality: int) -> None:
    """The glasses layers the assistant gets (glasses.draw with robot_hand: the vignette; the hand is in the render)."""
    from PIL import Image

    from homeworld.sim.glasses import draw

    img = draw(Image.open(path).convert("RGB"), [], {"target": (0, 0)}, pointer="robot_hand")
    img.save(path, quality=quality)


def main() -> int:
    a = args()
    out = Path(a.out)
    (out / "stills").mkdir(parents=True, exist_ok=True)
    (out / "clip").mkdir(parents=True, exist_ok=True)
    log: dict = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "stills": [], "clip": []}
    w = RobotHandWorld(stderr_path=out / "sidecar.stderr.log")
    try:
        t0 = time.time()
        rep = w.start(width=W, height=H, scene="ArchitecTHOR-Test-03", fov=VFOV, segmentation=True, lp_threads=8)
        log["start"] = {k: rep.get(k) for k in ("t_start_s", "robot_hand", "versions")}
        rep = w.reset("ArchitecTHOR-Test-03", None)
        reach = rep["reachable"]
        objs = {o["objectId"]: o for o in rep["objects"]}
        pr = w.place(DESK_LAMP, SIDE_TABLE)
        desk = pr.get("objectId") or DESK_LAMP
        log["place"] = {k: pr.get(k) for k in ("ok", "objectId", "position", "error")}
        w.act("ToggleObjectOn", TV)
        for lamp in (FLOOR_LAMP, desk):
            w.act("ToggleObjectOff", lamp)
        objs = {o["objectId"]: o for o in w.objects()}
        agent_y = 0.9009991884231567
        targets = {"floorlamp_1": target_point(objs[FLOOR_LAMP]), "desklamp_1": target_point(objs[desk])}
        log["targets"] = targets
        log["t_setup_s"] = round(time.time() - t0, 1)

        def shot(name: str, pose: dict, t: float, rows: list, sub: str, check: bool = True) -> dict:
            path = out / sub / f"{name}.png"
            hs = hand_state(pose, t, rows, targets, W, H, VFOV, agent_y=agent_y)
            r = w.call("pose", x=pose["x"], y=agent_y, z=pose["z"], yaw=pose["yaw"], horizon=pose["horizon"], force=True, path=str(path),
                       hand=hs, hand_mask=check, masks=[FLOOR_LAMP, desk])
            cam = {"x": pose["x"], "y": agent_y + CAMERA_DY, "z": pose["z"], "yaw": pose["yaw"], "horizon": pose["horizon"]}
            row = {"name": name, "t": round(t, 4), "pose": pose, "ok": r.get("ok"), "hand": {k: hs.get(k) for k in ("side", "s", "hidden", "device", "tip_px")},
                   "hand_mask": r.get("hand_mask"), "hand_s": (r.get("hand") or {}).get("hand_s")}
            if not hs.get("hidden"):
                tp = project(cam, targets[hs["device"]], W, H, VFOV)
                row["target_px"] = [round(tp[0], 1), round(tp[1], 1)]
                tip = (r.get("hand_mask") or {}).get("tip")
                if tip:
                    row["tip_err_px"] = round(math.hypot(tip[0] - tp[0], tip[1] - tp[1]), 1)
            return row, path

        # the stills: three distances from the floor lamp; the table lamp from the near two
        fl = targets["floorlamp_1"]
        for d in [float(x) for x in a.dists.split(",")]:
            ring = sorted(reach, key=lambda p: abs(math.hypot(p["x"] - fl[0], p["z"] - fl[2]) - d) + 0.15 * abs(p["z"] - (fl[2] + d * 0.8)))
            best = None
            for p in ring[:24]:  # the first stand that sees the floor lamp and the table lamp
                yaw, hz = aim(p, fl, agent_y)
                w.pose(p["x"], agent_y, p["z"], yaw, hz, force=True)  # lazy: taken by the render's own step
                ms = w.call("render", path=str(out / "stills" / "_probe.jpg"), masks=[FLOOR_LAMP, desk], hand={"hidden": True}).get("masks") or {}
                if FLOOR_LAMP in ms and ms[FLOOR_LAMP]["px"] > 1500 and desk in ms and ms[desk]["px"] > 300:
                    best = (p, yaw, hz)
                    break
            if best is None:
                log["stills"].append({"dist": d, "error": "no stand sees both lamps"})
                continue
            p, yaw, hz = best
            for dev in ("floorlamp_1", "desklamp_1") if d <= 2.6 else ("floorlamp_1",):
                yaw, hz = aim(p, targets[dev], agent_y)  # she looks at what she points at
                pose = {"x": p["x"], "z": p["z"], "yaw": yaw, "horizon": hz}
                dist = round(math.dist((p["x"], agent_y + CAMERA_DY, p["z"]), targets[dev]), 2)
                rows = [{"t0": 0.0, "t1": None, "device": dev, "right": "desklamp_1" if dev == "floorlamp_1" else "floorlamp_1"}]
                for tag, t in (("reach", 0.3), ("point", 2.0)):
                    row, path = shot(f"d{int(d * 10):02d}_{dev}_{tag}", pose, t, rows, "stills")
                    row["dist_m"] = dist
                    log["stills"].append(row)
                    glasses(path, a.quality)
        (out / "stills" / "_probe.jpg").unlink(missing_ok=True)

        # the clip: 3 s at 24 fps, from the middle stand, pointing at the floor lamp
        mid = next((s for s in log["stills"] if s.get("name", "").startswith("d25_floorlamp_1_point")), None) or log["stills"][0]
        base_pose = mid["pose"]
        rows = [{"t0": 0.25, "t1": 2.35, "device": "floorlamp_1", "right": "desklamp_1"}]
        n = int(round(a.clip_s * a.fps))
        tr = time.time()
        for i in range(n):
            t = i / a.fps
            pose = {"x": base_pose["x"] + 0.04 * math.sin(2 * math.pi * t / 3.0), "z": base_pose["z"],
                    "yaw": base_pose["yaw"] + 1.2 * math.sin(2 * math.pi * t / 2.6),
                    "horizon": base_pose["horizon"] + 0.6 * math.sin(2 * math.pi * t / 1.9 + 0.7)}
            row, path = shot(f"{i:06d}", pose, t, rows, "clip")
            log["clip"].append(row)
            from PIL import Image

            glasses(path, a.quality)
            Image.open(path).convert("RGB").save(out / "clip" / f"{i:06d}.jpg", quality=a.quality)
            path.unlink()
        log["clip_render_s"] = round(time.time() - tr, 1)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", str(a.fps), "-i", str(out / "clip" / "%06d.jpg"), "-c:v", "libx264",
                        "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out / "robot_hand_movie_night.mp4")],
                       check=True)

        # live and replay draw the same picture: one moment rendered both ways
        import numpy as np
        from PIL import Image

        t = 1.5
        pose = dict(base_pose)
        live = out / "same_live.png"
        replay = out / "same_replay.png"
        w.hand_source = lambda: hand_state(pose, t, rows, targets, W, H, VFOV, agent_y=agent_y)
        w.pose(pose["x"], agent_y, pose["z"], pose["yaw"], pose["horizon"], force=True)
        w.render(str(live).replace(".png", ".jpg"), quality=95)  # the live call's path and JPEG quality (call.jpeg_quality)
        w.pose(0.0, agent_y, 0.0, 0.0, 0.0, force=True)  # elsewhere in between, so nothing is cached
        w.call("render", path=str(out / "_elsewhere.jpg"), hand={"hidden": True})
        hs = hand_state(pose, t, rows, targets, W, H, VFOV, agent_y=agent_y)  # the replay's path
        w.call("pose", x=pose["x"], y=agent_y, z=pose["z"], yaw=pose["yaw"], horizon=pose["horizon"], force=True,
               path=str(replay).replace(".png", ".jpg"), quality=95, hand=hs)
        lb = Path(str(live).replace(".png", ".jpg")).read_bytes()
        rbytes = Path(str(replay).replace(".png", ".jpg")).read_bytes()
        la = np.asarray(Image.open(str(live).replace(".png", ".jpg")).convert("RGB")).astype(int)
        ra = np.asarray(Image.open(str(replay).replace(".png", ".jpg")).convert("RGB")).astype(int)
        log["live_vs_replay"] = {"same_bytes": lb == rbytes, "max_abs_diff": int(np.abs(la - ra).max()),
                                 "note": "one moment rendered through RobotHandWorld.render (live) and through hand_state plus pose with path (replay)"}
        (out / "_elsewhere.jpg").unlink(missing_ok=True)
    finally:
        w.stop()
        errs = [r["tip_err_px"] for r in log["stills"] + log["clip"] if r.get("tip_err_px") is not None and (r.get("hand") or {}).get("s", 0) >= 0.999]
        log["tip_err_px_held"] = {"n": len(errs), "max": max(errs) if errs else None, "mean": round(sum(errs) / len(errs), 2) if errs else None}
        (out / "demo.json").write_text(json.dumps(log, indent=1, default=str))
        print(json.dumps({k: log.get(k) for k in ("start", "place", "t_setup_s", "clip_render_s", "live_vs_replay", "replay_twice", "tip_err_px_held")},
                         indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
