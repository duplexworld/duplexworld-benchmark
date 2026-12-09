# a voice drive's video: its world walked again from ops.jsonl (nothing billed, no model asked), the driver's view filmed every tick, checked against the drive, with the call's voices
"""Usage: CALIFORNIAWORLD_RENDER=gpu $PY scripts/film_drive.py experiments/scenarios/<id>/voice/<name>/record [--keep-frames]

Walks the drive again (``run(..., replay=...)``, a record of its own, ``<name>_film``), saves the cabin view after
every tick (``src/cardrive/film.py``), checks the film's car against the drive's at every turn, and writes
``<name>/media/drive.mp4`` (the pictures with the call's own voices) and ``<name>/media/film.json`` (the check). The
drive's record is not touched. The pictures are removed once the video is made unless ``--keep-frames``.
Draw on the GPU (``CALIFORNIAWORLD_RENDER=gpu``): about ten times faster than the software drawing.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from run_drive import activate  # noqa: E402


def main() -> int:
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    record = Path(args[0]).resolve()
    task = json.loads((record / "task.json").read_text())
    media = record.parent / "media"
    frames = media / "frames"
    if frames.exists():
        shutil.rmtree(frames)
    activate()
    from californiaworld.runtime.run import run
    from cardrive.film import Film, check, video

    film = Film(frames)
    t0 = time.time()
    r = run(ROOT, task["id"], None, name=record.parent.name + "_film", replay=str(record), film=film, log=lambda *a, **k: None)
    took = round(time.time() - t0, 1)
    res = {"source": str(record.relative_to(ROOT)), "seconds_to_film": took, "replay": r.get("replay"), "check": check(film, record)}
    res["video"] = video(frames, record / "audio" / "conversation.wav", media / "drive.mp4")
    (media / "film.json").write_text(json.dumps(res, indent=1) + "\n")
    film.save(media / "track.json")  # (the car at every tick and each route plan: the whole-trip map, src/cardrive/drive_player.py)
    if "--keep-frames" not in args:
        shutil.rmtree(frames)
    print(json.dumps({k: v for k, v in res.items() if k != "check"} | {"check": {k: v for k, v in res["check"].items() if k != "turn_ticks"}}, indent=1))
    return 0 if res["check"]["same"] else 1


if __name__ == "__main__":
    sys.exit(main())
