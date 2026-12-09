# make demo page videos light enough to stream through an SSH tunnel; keeps the full-quality original
"""Re-encode heavy page videos for the web and warm the page cache for the newest samples.

For each page directory given, every ``.mp4`` above ``--max-mbps`` is re-encoded (H.264, CRF, capped bitrate,
yuv420p, faststart, AAC 96k) and swapped in under the same name, so pages need no change; the original is kept next
to it as ``<name>.full.mp4``. A directory already done is skipped (``.web_optimized`` marker). Then every file of
those pages is read once so the OS keeps it in memory and the first view is quick.

Run after building pages, newest samples first:

 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s scripts/web_optimize_hub.py \\../worlds/computeruseworld/experiments/scenarios/task1_scenario1/video_zoom/SW_S2_w1_1/page...
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import subprocess
from pathlib import Path


def probe(p: Path) -> tuple[float, float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,bit_rate", "-of", "json", str(p)],
                         capture_output=True, text=True, check=True).stdout
    f = json.loads(out)["format"]
    return float(f.get("duration") or 0), float(f.get("bit_rate") or 0) / 1e6


def optimize(p: Path, crf: int, maxrate: float, threads: int) -> str:
    dur, mbps = probe(p)
    tmp = p.with_suffix(".web.tmp.mp4")
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", str(p), "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264",
           "-preset", "medium", "-crf", str(crf), "-maxrate", "%.1fM" % maxrate, "-bufsize", "%.1fM" % (2 * maxrate),
           "-pix_fmt", "yuv420p", "-threads", str(threads), "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
           str(tmp)]
    subprocess.run(cmd, check=True)
    full = p.with_name(p.stem + ".full.mp4")
    os.replace(p, full)
    os.replace(tmp, p)
    _, mbps2 = probe(p)
    return "%s: %.1f s, %.2f to %.2f Mbps, %d to %d MB" % (p, dur, mbps, mbps2, full.stat().st_size >> 20, p.stat().st_size >> 20)


def warm(d: Path) -> int:
    n = 0
    for f in d.rglob("*"):
        if f.is_file() and not f.name.endswith(".full.mp4"):
            with open(f, "rb") as fh:
                while fh.read(1 << 20):
                    pass
            n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="re-encode heavy page videos for the web and warm the cache")
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--max-mbps", type=float, default=1.6, help="re-encode videos above this bitrate")
    ap.add_argument("--crf", type=int, default=26)
    ap.add_argument("--maxrate", type=float, default=1.2, help="Mbps cap for the web version")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--threads", type=int, default=6)
    a = ap.parse_args()
    todo = []
    for d in a.dirs:
        if (d / ".web_optimized").exists():
            continue
        for p in sorted(d.glob("*.mp4")):
            if p.name.endswith((".full.mp4", ".web.tmp.mp4")):
                continue
            if probe(p)[1] > a.max_mbps:
                todo.append(p)
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for r in ex.map(lambda p: optimize(p, a.crf, a.maxrate, a.threads), todo):
            print(r, flush=True)
    for d in a.dirs:
        (d / ".web_optimized").write_text("done\n")
        print("warmed %s (%d files)" % (d, warm(d)), flush=True)


if __name__ == "__main__":
    main()
