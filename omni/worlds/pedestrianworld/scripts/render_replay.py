# the smooth replays of a Pedestrian world call, rendered after it from its record: first person at 24 fps with the HUD, and the follow view behind the walker at 24 fps; and the check that the replay's world is the call's
"""Re-run a call's city tick for tick from its record and draw every tick (offline, nothing billed).

 PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
 nice -n 10 $PY scripts/render_replay.py <call>/record [--views first,follow] [--workers 12] [--keep-frames]

In plain words: the call kept the city's seed and every button it pressed, with the tick it pressed it at
(``ops.jsonl``: each walk, stop and turn, the barriers). A replay opens a fresh city with the same seed, presses the
same buttons at the same ticks, and photographs every tick: from the walker's eyes (the glasses' view, with the HUD
painted on from the record, as the assistant saw it, but 24 times a second) and from behind the walker (the follow
camera). Like re-shooting a stage play from two cameras with the same script and the same cues.

Determinism: every tick, the replay's walker place and heading and the crowd's digest (every person's place to the
millimetre and state, ``real-crowd`` ``digest``) are compared with the call's ``track.jsonl``. The crowd decides who
comes and goes from the walker's own eyes (``?simeye=1``), not from the drawing camera, so the follow view has the
call's crowd. The report is ``replay/determinism.json``; a mismatch is reported with its first tick, never hidden.

Writes ``<call>/replay/first_hud.mp4``, ``<call>/replay/follow.mp4`` (both with the call's two voices), their posters,
``determinism.json`` and ``replay.json``.
"""
from __future__ import annotations

import tempfile
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TICK_HZ = 24
CHUNK = 48

_HUD = {}


def _jl(p: Path) -> list:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


def _init_hud(geojson: str, hud: dict, pace: float = 1.4) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    import types

    if "pedestrianworld" not in sys.modules:
        pkg = types.ModuleType("pedestrianworld")
        pkg.__path__ = [str(ROOT / "src")]
        sys.modules["pedestrianworld"] = pkg
    from pedestrianworld.call.hudframe import Hud

    _HUD["hud"] = Hud(Path(geojson), hud, pace=pace)   # the call's own arrival pace (setup.json walker_pace_mps)


def _draw(job: tuple) -> str:
    src, dst, state = job
    jpeg, _ = _HUD["hud"].draw(Path(src).read_bytes(), state, quality=92)
    Path(dst).write_bytes(jpeg)
    return dst


def hud_states(rec: Path, warm: int, ticks: list, pics: dict) -> dict:
    """The HUD's state at each tick, from the record: the route set at that moment, the cards showing, the camera."""
    events = _jl(rec / "events.jsonl")
    routes = sorted([e for e in events if e["kind"] == "route_set"], key=lambda e: e["t"])
    cards = [e for e in events if e["kind"] == "cue" and e.get("card")]
    arrivals = [{"t": e["t"], "side": e.get("side")} for e in events if e["kind"] == "stop_arrived"]   # the arrived badge
    # zoom_map: the small map's zoom from the agent's zoom_map calls, as the call drew it
    zooms = sorted((float(c.get("t", 0)), str((c.get("args") or {}).get("level") or "")) for c in _jl(rec / "tool_calls.jsonl")
                   if c.get("name") == "zoom_map" and str((c.get("args") or {}).get("level") or "") in ("in", "out"))
    out = {}
    for tk in ticks:
        t = (tk - warm) / TICK_HZ
        r = None
        for e in routes:
            if e["t"] <= t:
                r = e
        p = pics[tk]
        cs = [dict(c["card"]) for c in cards if c["card"]["t"] <= t < c["card"]["t_end"]]
        out[tk] = {"t": t, "x": p["x"], "z": p["z"], "heading": p["heading"], "camera": p["camera"],
                   "route": r["pts"] if r else None, "route_turns": r["turns"] if r else None,
                   "route_t": (r.get("route_t", r["t"]) if r else None), "cards": cs,
                   "arrived": next((x for x in reversed(arrivals) if x["t"] <= t), None),
                   "map_zoom": next((lv for tt, lv in reversed(zooms) if tt <= t), "out")}
    return out


def replay_view(world, rec: Path, view: str, folder: Path, log=print) -> dict:
    from pedestrianworld.nav import routes as _r  # noqa: F401 (the replay presses recorded ops: no pace is needed)
    """Run the city again for one view; every tick's picture into ``folder``; returns the per tick rows and pictures."""
    sys.path.insert(0, str(ROOT / "src"))
    from pedestrianworld.sim.browser import City
    from pedestrianworld.sim.paths import node_binary

    setup = json.loads((rec / "setup.json").read_text())
    outcome = json.loads((rec / "outcome.json").read_text())
    ops = _jl(rec / "ops.jsonl")
    warm = int(setup["warmup_ticks"])
    end_tick = warm + int(math.ceil(float(outcome.get("end_t") or 0) * TICK_HZ))
    folder.mkdir(parents=True, exist_ok=True)
    city = City(node_binary(world) or "node", world.path("web"), stderr_path=rec.parent / "replay" / f"sidecar_{view}.log")
    rows, pics = [], {}
    t0 = time.time()
    try:
        st = setup.get("settings") or {}
        city.start(width=1280, height=720, query=setup["city_query"])
        city.view(view)

        def apply(op: dict) -> None:
            kind = op["op"]
            if kind == "walk_path":
                city.walk_path(op["points"])
            elif kind == "walk_stop":
                city.walk_stop()
            elif kind == "place":
                city.place(op["x"], op["z"], op["heading"])
            elif kind == "close":
                city.close(op["id"], op["a"], op["b"], op.get("half_width", 0.6))
            elif kind == "boards":
                city.boards(op["boards"])

        i = 0
        while city.tick < end_tick:
            while i < len(ops) and ops[i]["tick"] <= city.tick:
                if ops[i]["tick"] < city.tick:
                    log(f"  op {i} ({ops[i]['op']}) at tick {ops[i]['tick']} applied late at {city.tick}")
                apply(ops[i])
                i += 1
            nxt = ops[i]["tick"] if i < len(ops) else end_tick
            n = max(1, min(CHUNK, nxt - city.tick, end_tick - city.tick))
            draw = city.tick + n > warm
            shots = [k for k in range(1, n + 1) if city.tick + k >= warm] if draw else []
            r = city.run(n, rows=True, digest=True, shots=shots, folder=folder, quality=92)
            rows += r.get("rows") or []
            for p in r.get("pics") or []:
                pics[p["tick"]] = p
            if city.tick % (TICK_HZ * 30) < n:
                log(f"  {view}: tick {city.tick} of {end_tick} ({time.time() - t0:.0f} s)")
    finally:
        city.stop()
    return {"rows": rows, "pics": pics, "warm": warm, "end_tick": end_tick, "seconds": round(time.time() - t0, 1)}


def compare(rec: Path, rows: list) -> dict:
    """The replay's walker and crowd against the call's, tick by tick."""
    call = {r["tick"]: r for r in _jl(rec / "track.jsonl")}
    n = walker_bad = crowd_bad = 0
    first_walker = first_crowd = None
    worst = 0.0
    for row in rows:
        tk, x, z, h, digest = row[:5]
        c = call.get(tk)
        if c is None:
            continue
        n += 1
        d = math.hypot(x - c["x"], z - c["z"])
        worst = max(worst, d)
        if d > 0.01 or abs(((h - c["heading"]) + 180) % 360 - 180) > 0.1:
            walker_bad += 1
            first_walker = first_walker if first_walker is not None else tk
        if digest != c.get("crowd"):
            crowd_bad += 1
            first_crowd = first_crowd if first_crowd is not None else tk
    return {"ticks_compared": n, "walker_mismatches": walker_bad, "first_walker_mismatch_tick": first_walker,
            "walker_worst_m": round(worst, 4), "crowd_mismatches": crowd_bad, "first_crowd_mismatch_tick": first_crowd,
            "exact": n > 0 and walker_bad == 0 and crowd_bad == 0}


def ffmpeg_bin(world) -> str:
    from pedestrianworld.sim.paths import world_path

    p = world_path(world, "ffmpeg")
    return str(p) if p else (shutil.which("ffmpeg") or "ffmpeg")


def encode(ff: str, frames: Path, pattern: str, start: int, audio: Path, origin_s: float, dur_s: float, out: Path) -> None:
    """Frames (named by tick) to an H.264 mp4 at 24 fps with the call's sound under it, both from call time 0."""
    cmd = [ff, "-y", "-v", "error", "-framerate", str(TICK_HZ), "-start_number", str(start), "-i", str(frames / pattern)]
    if audio.is_file():
        cmd += ["-ss", f"{origin_s:.3f}", "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "96k", "-af", "apad"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-t", f"{dur_s:.3f}",
            "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("record")
    ap.add_argument("--views", default="first,follow")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--minimap", default=None, help=" mini-map variant today|A|B|C|D ")
    a = ap.parse_args(argv)
    if a.minimap:
        os.environ["PEDESTRIANWORLD_MINIMAP"] = a.minimap   # the HUD workers read it (src/call/hudframe.py)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
    from tau2.worlds import activate, load_world

    world = load_world(ROOT)
    activate(world)
    rec = Path(a.record).resolve()
    out = rec.parent / "replay"
    out.mkdir(parents=True, exist_ok=True)
    scratch = Path(os.environ.get("PEDESTRIANWORLD_REPLAY_SCRATCH", str(Path(tempfile.gettempdir()) / "ped_replay"))) / rec.parent.name
    setup = json.loads((rec / "setup.json").read_text())
    release = (world.section("city3d") or {}).get("release") or "map2d"
    ff = ffmpeg_bin(world)
    report = {"record": str(rec), "views": {}, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    for view in [v for v in a.views.split(",") if v]:
        frames = scratch / f"frames_{view}"
        if frames.exists():
            shutil.rmtree(frames)
        print(f"replay {view} ...", flush=True)
        r = replay_view(world, rec, view, frames)
        cmp_ = compare(rec, r["rows"])
        report["views"][view] = {**cmp_, "seconds": r["seconds"], "pictures": len(r["pics"])}
        print(f"  {view}: {json.dumps(cmp_)}", flush=True)
        ticks = sorted(r["pics"])
        if not ticks:
            continue
        name = "first_hud.mp4" if view == "first" else f"{view}.mp4"
        src_dir = frames
        if view == "first":
            hud_dir = scratch / "frames_first_hud"
            hud_dir.mkdir(parents=True, exist_ok=True)
            states = hud_states(rec, r["warm"], ticks, r["pics"])
            jobs = [(str(frames / f"{tk:06d}.jpg"), str(hud_dir / f"{tk:06d}.jpg"), states[tk]) for tk in ticks]
            t0 = time.time()
            with ProcessPoolExecutor(max_workers=a.workers, initializer=_init_hud,
                                     initargs=(str(world.path("releases", release, "midtown.geojson")), setup.get("hud") or {},
                                               float(setup.get("walker_pace_mps") or 1.4))) as ex:
                for k, _ in enumerate(ex.map(_draw, jobs, chunksize=16)):
                    if k % 2400 == 0:
                        print(f"  HUD {k} of {len(jobs)} ({time.time() - t0:.0f} s)", flush=True)
            report["views"][view]["hud_s"] = round(time.time() - t0, 1)
            src_dir = hud_dir
        dur = (ticks[-1] - ticks[0] + 1) / TICK_HZ
        origin = (ticks[0] - r["warm"]) / TICK_HZ
        encode(ff, src_dir, "%06d.jpg", ticks[0], rec / "voice" / "conversation.wav", origin, dur, out / name)
        shutil.copy2(src_dir / f"{ticks[min(len(ticks) - 1, TICK_HZ * 5)]:06d}.jpg", out / name.replace(".mp4", "_poster.jpg"))
        report["views"][view]["video"] = name
        if not a.keep_frames:
            shutil.rmtree(src_dir, ignore_errors=True)
            shutil.rmtree(frames, ignore_errors=True)
    fv = report["views"]
    report["verdict"] = ("exact: the replay's walker and crowd equal the call's on every tick, in every view"
                         if fv and all(v.get("exact") for v in fv.values()) else
                         "NOT exact: see the first mismatch ticks; the follow view must then be recorded during the call")
    (out / "determinism.json").write_text(json.dumps(report, indent=1))
    print(report["verdict"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
