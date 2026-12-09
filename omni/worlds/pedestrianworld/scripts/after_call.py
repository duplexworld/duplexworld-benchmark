# what runs after a Pedestrian world call, in the background: the agent-frames clip, the route map, the call page, the two smooth replays, the page again
"""After a call (``src/runtime/run.py`` starts this detached; offline, nothing billed):

 PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
 nice -n 10 $PY scripts/after_call.py <call>/record [--publish <folder>] [--no-replay] [--no-page]

1. ``page/agent_frames.mp4``: the frames the assistant got (1 fps, the HUD on), for the page while the replay renders;
2. ``page/route_map.png``: the walk on the map in plain map colours: the walker's track, the routes set, the stops;
3. the call page with the universal viewer (``tau2.viewer.build_page``), its "rendering" card first;
4. ``scripts/render_replay.py``: the glasses' view with the HUD and the follow view, 24 fps, and the determinism check;
5. the page again with both players (the follow view as the second, synced player).

``--publish`` also builds a copy of the page into that folder (media linked, not copied), as the review pages do.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]


def _jl(p: Path) -> list:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


def agent_frames(rec: Path, page: Path, ff: str) -> None:
    frames = sorted((rec / "frames").glob("*.jpg"))
    if not frames:
        return
    subprocess.run([ff, "-y", "-v", "error", "-framerate", "1", "-i", str(rec / "frames" / "%05d.jpg"), "-c:v", "libx264", "-preset",
                    "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", "24", "-movflags", "+faststart", str(page / "agent_frames.mp4")],
                   check=True)
    agent_frames_av(rec, page, ff)


def agent_frames_av(rec: Path, page: Path, ff: str) -> None:
    """ ``page/agent_frames_av.mp4``: the agent's frames, each shown from the call time it was sent, with the
 call's two voices (``voice/conversation.wav``), so the main player has a picture and sound in step while the smooth
 replay renders; and ``page/thumbs`` (the timeline's Screen strip) from the best video there is."""
    sent = [x for x in _jl(rec / "sent.jsonl") if x.get("kind") == "frame" and (rec / x["file"]).is_file()]
    wav = rec / "voice" / "conversation.wav"
    if sent and wav.is_file():
        lst = page / "agent_frames_av.txt"
        rows = []
        for a, b in zip(sent, sent[1:] + [None]):
            rows.append("file '%s'" % (rec / a["file"]).resolve())
            rows.append("duration %.3f" % max(0.04, (float(b["t"]) if b else float(a["t"]) + 1.0) - float(a["t"])))
        rows.append("file '%s'" % (rec / sent[-1]["file"]).resolve())
        lst.write_text("\n".join(rows) + "\n")
        t0 = float(sent[0]["t"])
        subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(wav),
                        "-vf", "tpad=start_duration=%.3f:start_mode=clone,fps=12,scale=1280:-2" % t0, "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "26", "-threads", "4", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-shortest", "-movflags", "+faststart",
                        str(page / "agent_frames_av.mp4")], check=True)
        lst.unlink()
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
    from tau2.demo.viewer import make_thumbs

    best = rec.parent / "replay" / "first_hud.mp4"
    best = best if best.is_file() else page / "agent_frames_av.mp4"
    if best.is_file():
        make_thumbs(ff, best, page / "thumbs", every_s=5.0, width=256)


def route_map(world, rec: Path, out: Path) -> None:
    """The walk on the 2D map: blocks, pavements and roads in the HUD's plain map colours, the walker's track (charcoal),
 each route set (grey, dashed), the start (a ring) and the stops' doors (numbered dots), no street names."""
    sys.path.insert(0, str(ROOT / "src"))
    from pedestrianworld.call.task import load_task
    from pedestrianworld.hud import cards as C
    from pedestrianworld.hud.geo import CityMap

    setup = json.loads((rec / "setup.json").read_text())
    task = load_task(Path(setup["task_file"]))
    track = _jl(rec / "track.jsonl")
    events = _jl(rec / "events.jsonl")
    pts = [(r["x"], r["z"]) for r in track[::6]] or [task.start_xz]
    xs = [p[0] for p in pts] + [p.door[0] for p in task.places.values()] + [task.start_xz[0]]
    zs = [p[1] for p in pts] + [p.door[1] for p in task.places.values()] + [task.start_xz[1]]
    x0, x1, z0, z1 = min(xs) - 60, max(xs) + 60, min(zs) - 60, max(zs) + 60
    k = 2.0
    W, H = int((x1 - x0) * k), int((z1 - z0) * k)
    release = (world.section("city3d") or {}).get("release") or "map2d"
    city = CityMap(world.path("releases", release, "midtown.geojson"), (x0, z0, x1, z1))
    img = Image.new("RGB", (W, H), C.MAP_LAND)
    d = ImageDraw.Draw(img)
    px = lambda q: ((q[0] - x0) * k, (q[1] - z0) * k)  # noqa: E731
    for kind in ["pavement", "median", "park", "plaza", "pedestrian_plaza", "water"]:
        for ring in city.areas.get(kind, []):
            d.polygon([px(q) for q in ring], fill=C.MAP_AREA[kind])
    for ring in city.feet:
        d.polygon([px(q) for q in ring], fill=C.MAP_BUILDING, outline=C.MAP_BUILDING_EDGE)
    for kind in ("road", "crossing"):
        for ring in city.areas.get(kind, []):
            d.polygon([px(q) for q in ring], fill=C.MAP_AREA[kind], outline=C.MAP_CASING)
    for e in events:
        if e["kind"] == "route_set" and e.get("pts"):
            line = [px(q) for q in e["pts"]]
            for a, b in zip(line[::2], line[1::2]):
                d.line([a, b], fill=C.MAP_WALKED, width=5)
    if len(pts) > 1:
        d.line([px(p) for p in pts], fill=C.MAP_ROUTE, width=5, joint="curve")
    sx, sz = px(task.start_xz)
    d.ellipse([sx - 9, sz - 9, sx + 9, sz + 9], outline=C.MAP_ROUTE, width=4)
    for i, st in enumerate(task.stages, 1):
        q = px(task.place(st.stop).door)
        d.ellipse([q[0] - 11, q[1] - 11, q[0] + 11, q[1] + 11], fill=(52, 52, 56), outline=(255, 255, 255), width=3)
        d.text((q[0] - 4, q[1] - 7), str(i), fill=(255, 255, 255))
    img.save(out)


def build_page(call: Path, out_dir=None, media="copy") -> Path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
    from tau2.viewer import build_page as bp

    return bp(call, out_dir, world="pedestrianworld", media=media)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("record")
    ap.add_argument("--publish", default=None)
    ap.add_argument("--no-replay", dest="replay", action="store_false")
    ap.add_argument("--no-page", dest="page", action="store_false")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "harness" / "src"))   # the package's harness
    from tau2.worlds import activate, load_world

    world = load_world(ROOT)
    activate(world)
    rec = Path(a.record).resolve()
    call = rec.parent
    page = call / "page"
    page.mkdir(parents=True, exist_ok=True)
    ff = shutil.which("ffmpeg") or "ffmpeg"
    agent_frames(rec, page, ff)
    from tau2.user import silence

    t = silence.page_tile(rec)   # the page's "Silence notes / nudges" tile (the universal viewer draws it from the same record)
    print(f"{t['label']}: {t['value']}", flush=True)
    # the route maps from the task agent's shared module (scripts/route_map.py: the planned oracle way, the
    # walked track, "door plate" markers): the overview, and one per leg in the same frame; the old drawing is the fallback
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        from route_map import draw_route_map

        setup = json.loads((rec / "setup.json").read_text())
        task_file = Path(setup["task_file"])
        draw_route_map(task_file, page / "route_map.png", track_path=rec / "track.jsonl")
        import yaml

        for st in (yaml.safe_load(task_file.read_text()) or {}).get("stages") or []:
            draw_route_map(task_file, page / f"route_{st['id']}.png", track_path=rec / "track.jsonl", leg=st["id"], width_in=6.0, dpi=160)
    except Exception as e:  # noqa: BLE001 - a map must never stop the page
        print(f"route_map.py failed ({type(e).__name__}: {e}); the plain map instead", flush=True)
        route_map(world, rec, page / "route_map.png")
    # the interactive walk map's data (the map agent's web/walkmap, tools/build_call.py): the page embeds it
    try:
        subprocess.run([sys.executable, "-s", str(ROOT / "web" / "walkmap" / "tools" / "build_call.py"), str(call), str(page / "walkmap_call.json")],
                       check=True, timeout=120)
    except Exception as e:  # noqa: BLE001 - the page keeps the static maps without it
        print(f"walk map data failed ({type(e).__name__}: {e})", flush=True)
    if a.page:
        print("page:", build_page(call), flush=True)
        if a.publish:
            print("published:", build_page(call, Path(a.publish), media="link"), flush=True)
    if a.replay:
        subprocess.run([sys.executable, "-s", str(ROOT / "scripts" / "render_replay.py"), str(rec), "--workers", str(a.workers)], check=True)
        if a.page:
            print("page:", build_page(call), flush=True)
            if a.publish:
                print("published:", build_page(call, Path(a.publish), media="link"), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
