# plug motion: the 4 s clip, the six stills and contact sheets from a call's replay frames
"""Run with any Python that has Pillow (the homeworld env), after ``scripts/render_replay.py --keep-frames`` of a bedroom
call:

 $HOMEWORLD_PY scripts/pointer/plug_clip.py CALL_DIR --out DIR

Reads ``CALL_DIR/replay/replay_frames.json`` (frame i is call time t0 + i / fps) and the plug motion it logged (the
worker's ``plug_motion`` rows; the fix time from ``record/world_events.jsonl``), and writes to ``DIR``:
``<name>.mp4`` (default plug_motion_4s: from 1 s after the fix, when her hand comes in, 4 s; ``--before 0.3 --seconds 7
--name plug_motion_full`` gives her whole trip), ``still_<k>_<name>.jpg`` for reach, grasp, carry, insert,
release and lamp on, ``stills.jpg`` (the six side by side) and ``sheet_<n>.jpg`` (every frame of the clip, numbered).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

STILLS = [("reach", 1.70), ("grasp", 2.25), ("carry", 2.90), ("insert", 3.60), ("release", 3.95), ("lamp_on", 6.40)]  # s after the fix


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("call")
    ap.add_argument("--out", required=True)
    ap.add_argument("--before", type=float, default=-1.0, help="clip start, s before the fix (negative: after it)")
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--name", default="plug_motion_4s")
    a = ap.parse_args()
    call, out = Path(a.call), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rf = json.loads((call / "replay" / "replay_frames.json").read_text())
    fps, t0 = int(rf["fps"]), float(rf["t0"])
    frames = call / "replay" / "frames"
    wev = [json.loads(x) for x in (call / "record" / "world_events.jsonl").read_text().splitlines() if x.strip()]
    evs = [json.loads(x) for x in (call / "record" / "events.jsonl").read_text().splitlines() if x.strip()]
    st = [float(e["t_start"]) for e in evs if e.get("kind") == "plug_motion_start"]  # the motion's own start (calls with it)
    fix = st[0] if st else next(float(e["t"]) for e in wev if e.get("field") == "plug_in" and e.get("source") == "user")
    i0 = round((fix - a.before - t0) * fps)
    n = round(a.seconds * fps)
    if not (frames / f"{i0:06d}.jpg").exists():  # a render without --keep-frames: the frames needed, from replay.mp4
        frames = out / "_replay_frames"
        frames.mkdir(parents=True, exist_ok=True)
        lo = min(i0, round((fix - t0) * fps)) - 2
        hi = max(i0 + n, round((fix + max(t for _, t in STILLS) - t0) * fps)) + 2
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(call / "replay" / "replay.mp4"), "-vf", f"select='between(n\\,{lo}\\,{hi})'",
                        "-vsync", "0", "-q:v", "2", "-start_number", str(lo), str(frames / "%06d.jpg")], check=True)
    clip = out / f"clip_frames_{a.name}"
    if clip.exists():
        shutil.rmtree(clip)
    clip.mkdir()
    for k in range(n):
        shutil.copy(frames / f"{i0 + k:06d}.jpg", clip / f"{k:06d}.jpg")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", str(fps), "-i", str(clip / "%06d.jpg"), "-c:v", "libx264", "-preset", "medium",
                    "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out / f"{a.name}.mp4")], check=True)
    ims = []
    for k, (name, tr) in enumerate(STILLS):
        i = round((fix + tr - t0) * fps)
        p = out / f"still_{k + 1}_{name}.jpg"
        shutil.copy(frames / f"{i:06d}.jpg", p)
        ims.append((name, tr, Image.open(p).convert("RGB")))
    sheet = Image.new("RGB", (3 * 640, 2 * 380), (250, 248, 255))
    d = ImageDraw.Draw(sheet)
    for k, (name, tr, im) in enumerate(ims):
        x, y = (k % 3) * 640, (k // 3) * 380
        sheet.paste(im.resize((640, 360)), (x, y + 20))
        d.text((x + 8, y + 4), f"{k + 1}. {name.replace('_', ' ')}  (+{tr:.2f} s after the fix)", fill=(60, 40, 120))
    sheet.save(out / "stills.jpg", quality=90)
    for s in range((n + 23) // 24):
        sh = Image.new("RGB", (6 * 256, 4 * 144))
        dd = ImageDraw.Draw(sh)
        for k in range(24):
            i = s * 24 + k
            if i >= n:
                break
            sh.paste(Image.open(clip / f"{i:06d}.jpg").convert("RGB").resize((256, 144)), ((k % 6) * 256, (k // 6) * 144))
            dd.text(((k % 6) * 256 + 4, (k // 6) * 144 + 2), f"{i} +{(i0 + i) / fps + t0 - fix:.2f}s", fill=(255, 255, 0))
        sh.save(out / f"sheet_{a.name}_{s}.jpg", quality=85)
    (out / "plug_clip.json").write_text(json.dumps({"call": str(call), "fix_t": fix, "first_frame": i0, "frames": n, "fps": fps,
                                                    "stills": {f"{k + 1}_{nm}": round((fix + tr - t0) * fps) for k, (nm, tr) in enumerate(STILLS)}},
                                                   indent=1))
    print(json.dumps({"clip": str(out / f"{a.name}.mp4"), "first_frame": i0, "frames": n}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
