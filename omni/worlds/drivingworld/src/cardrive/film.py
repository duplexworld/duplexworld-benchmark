# the film of a voice drive: its world walked again from ops.jsonl, the driver's view (the cabin) saved every tick, then a video with the call's own voices
"""``Film`` is the ``on_tick`` of ``episode.walk_again``: after each drive op (a tick of 0.25 s of world time) it saves
the driver's view, the cabin (windscreen and dashboard, what Luna was shown), and reads the car's state, which
changes nothing in the world; once a second it also reads the planned route (``page.route``, read only) and keeps
each new plan, for the whole-trip map beside the video (``save``: ``track.json``). ``check`` then compares where the car was at each of the drive's turns
(``record.jsonl``, its place on the wall clock ``t + held_s``) with where the film's car was at that tick: a film of
the very drive, or the first turn where it parts. The pictures are compared by position, not byte for byte: drawn on
the GPU (``CALIFORNIAWORLD_RENDER=gpu``) they are not the software pictures the call's sha256s were taken of.

``video`` puts the pictures (4 a second, one a tick) and the call's own voices (``record/audio/conversation.wav``,
on the same wall clock) into one mp4 with ffmpeg. A drive with no audio saved gets a silent video."""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any, Optional

TICK = 0.25          # world seconds a drive op (src/cardrive/episode.py)
ROUTE_EVERY = 4      # ticks between reads of the planned route
SAME_M = 0.05        # a turn's car this close to the film's at some tick: the same place (the world is deterministic)


class Film:
    def __init__(self, out: Path, view: str = "cabin", quality: int = 80, every: int = 1):
        self.out, self.view, self.quality, self.every = Path(out), view, quality, every
        self.out.mkdir(parents=True, exist_ok=True)
        self.states: dict[int, dict] = {}
        self.plans: list[dict] = []     # each new plan: {"tick", "ids"}, the route's links from the car on when it was made
        self.dest: Optional[list] = None
        self.frames = 0

    def __call__(self, page: Any, tick: int) -> None:
        tick = int(tick) + 1  # (the op's tick is when it was sent; the picture is after its 0.25 s)
        c = page.act("car", "state")
        c = c.get("car") or c
        self.states[tick] = {k: c.get(k) for k in ("x", "z", "heading", "speedMph")}
        if tick % self.every == 0:
            (self.out / f"f_{tick:06d}.jpg").write_bytes(page.picture(self.view, self.quality))
            self.frames += 1
        if tick % ROUTE_EVERY == 0 and hasattr(page, "route"):
            r = page.route()
            ids = [str(i) for i in r["ids"]]
            self.dest = r["dest"] or self.dest
            last = self.plans[-1]["ids"] if self.plans else None
            # (a plan the car is only driving along is the last one with its start cut off: not a new plan; the page
            # draws each link along its own shape from the network, never straight between coarse points)
            if ids and not (last and len(ids) <= len(last) and ids == last[len(last) - len(ids):]):
                self.plans.append({"tick": tick, "ids": ids})

    def save(self, path: Path) -> None:
        """The car at every tick, each plan and the destination, for the player's whole-trip map."""
        Path(path).write_text(json.dumps({"tick_s": TICK, "states": {str(k): v for k, v in sorted(self.states.items())},
                                          "plans": self.plans, "dest": self.dest}) + "\n")


def check(film: Film, record: Path) -> dict:
    """The film's car against the drive's, turn by turn: each turn's car (read after the driver's command) must be
 where the film's car was at some tick, the ticks in order. Returns the tick of each turn, for the player."""
    lines = [json.loads(x) for x in (Path(record) / "record.jsonl").read_text().splitlines() if x.strip()]
    ticks = sorted(film.states)
    at, i, first_off, worst = {}, 0, None, 0.0
    for ln in lines:
        x, z = ln["car"]["x"], ln["car"]["z"]
        j = next((j for j in range(i, len(ticks)) if math.hypot(film.states[ticks[j]]["x"] - x, film.states[ticks[j]]["z"] - z) <= SAME_M), None)
        if j is None:
            first_off = ln["turn"] if first_off is None else first_off
            worst = max(worst, min(math.hypot(s["x"] - x, s["z"] - z) for s in film.states.values()))
            continue
        at[ln["turn"]], i = ticks[j], j
    return {"turns_found": len(at), "of": len(lines), "same": first_off is None, "first_different_turn": first_off,
            "nearest_m_when_not_found": round(worst, 2), "turn_ticks": at, "frames": film.frames, "ticks": len(ticks)}


def video(frames: Path, audio: Optional[Path], dst: Path, ff: str = "ffmpeg", fps: float = 1 / TICK, every: int = 1) -> dict:
    """The pictures as an H.264 mp4 at their own rate, with the call's voices when there are any."""
    pics = sorted(Path(frames).glob("f_*.jpg"))
    if not pics:
        raise SystemExit(f"{frames}: no pictures")
    lst = Path(frames) / "frames.txt"
    # (each picture shown for its tick; the first from the world's second 0 so the voices line up)
    rows, prev = [], 0.0
    for p in pics:
        t = int(p.stem.split("_")[1]) * TICK
        rows.append(f"file '{p.name}'\nduration {max(t - prev, TICK * every):.3f}")
        prev = t
    rows.append(f"file '{pics[-1].name}'")
    lst.write_text("\n".join(rows) + "\n")
    cmd = [ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
    if audio is not None and Path(audio).is_file():
        cmd += ["-i", str(audio), "-c:a", "aac", "-b:a", "96k"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "23", "-r", str(fps),
            "-vf", "scale=1280:-2", "-movflags", "+faststart", str(dst)]
    subprocess.run(cmd, check=True)
    return {"file": dst.name, "bytes": dst.stat().st_size, "pictures": len(pics), "audio": bool(audio and Path(audio).is_file())}
