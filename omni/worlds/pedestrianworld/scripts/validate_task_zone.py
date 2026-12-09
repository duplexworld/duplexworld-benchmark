# the map (option A), the task rule: every task's start and destination lie in the task zone, two blocks in from the box's edge
"""Usage: ``python scripts/validate_task_zone.py <task file or folder>...`` (any Python with numpy and pyyaml: the
harness's or ``.venv-map``; offline)

**In plain words.** The map's outer block is scenery and the next block in is a buffer, so a task never starts or
ends near the edge of the world, where the walker would see the fence or the empty ring. This checks every task's
start and destination against the task zone, 6th Avenue to 3rd Avenue, 43rd to 48th Street on the centre lines
(``config/world.yaml`` ``city3d.zones.task_zone``; the built index carries it as ``task_zone``).

There are no tasks yet; when there are, this is the check to run on them (and the world's task validator, when one is
written, calls ``check``). A task file is JSON or YAML holding one task or a list of them (or ``{"tasks": [...]}``).
A task's ``start`` and ``destination`` (also ``stop``, when given) are each one of: ``{"lonlat": [lon, lat]}``,
``{"lon":.., "lat":..}``, ``{"xz": [x, z]}`` in plan metres of the release's frame, or a bare ``[lon, lat]``. A place
the checker cannot read is a failure, never a pass.

option A: a Hard task may start and stop anywhere in the Hard zone (``city3d.zones.hard_zone``, from half a
block west of 7th Avenue to 3rd Avenue, 43rd to 48th Street: Times Square and Broadway are inside); Easy and Medium keep the
task zone. The task's ``level`` picks the zone.

Exit 0 when every task passes, 1 with a line for each failure.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from city3d.zones import zones  # noqa: E402

ROLES = ("start", "stop", "destination")


def task_zone() -> tuple[list, dict]:
    """The task zone in plan metres, and the frame its release uses."""
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    release = cfg["city3d"]["release"]
    header = json.loads((ROOT / "releases" / release / "manifest.json").read_text())["map"]
    frame = header["frame"]
    return zones(cfg, frame)["task_zone"]["xz"], frame


def hard_zone() -> tuple[list, dict]:
    """ option A: the Hard-only task zone in plan metres, and the frame (the task zone when none is configured)."""
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    release = cfg["city3d"]["release"]
    frame = json.loads((ROOT / "releases" / release / "manifest.json").read_text())["map"]["frame"]
    zs = zones(cfg, frame)
    return zs.get("hard_zone", zs["task_zone"])["xz"], frame


def inside(pt, poly) -> bool:
    """Inside a convex polygon (its sides' half-planes, either winding), on the edge counting as inside."""
    sides = []
    for (ax, az), (bx, bz) in zip(poly, poly[1:] + poly[:1]):
        sides.append((bx - ax) * (pt[1] - az) - (bz - az) * (pt[0] - ax))
    return all(s >= -1e-9 for s in sides) or all(s <= 1e-9 for s in sides)


def plan_of(place, frame: dict):
    """A place as plan metres, or None when it cannot be read."""
    o, k = frame["origin"], frame["m_per_deg"]
    ll = None
    if isinstance(place, dict):
        if "xz" in place:
            return float(place["xz"][0]), float(place["xz"][1])
        if "lonlat" in place:
            ll = place["lonlat"]
        elif "lon" in place and "lat" in place:
            ll = (place["lon"], place["lat"])
    elif isinstance(place, (list, tuple)) and len(place) == 2:
        ll = place
    if ll is None:
        return None
    return (float(ll[0]) - o["lon"]) * k["lon"], -(float(ll[1]) - o["lat"]) * k["lat"]


def check(tasks: list, zone: list | None = None, frame: dict | None = None, hard: list | None = None) -> list[str]:
    """Each failure as a line: a task whose start, stop or destination is missing, unreadable or outside the zone.
 option A: a task whose ``level`` is Hard is checked against the Hard zone (``hard``; read from the
 config when the zone is not given), any other against the task zone."""
    if zone is None or frame is None:
        zone, frame = task_zone()
    if hard is None:
        hard = hard_zone()[0]
    bad = []
    for i, t in enumerate(tasks):
        tid = t.get("id", f"task {i}") if isinstance(t, dict) else f"task {i}"
        if not isinstance(t, dict):
            bad.append(f"{tid}: not a task")
            continue
        hard_task = t.get("level") in ("Hard", "Medium")   # Medium may use the Hard zone too; Easy keeps the task zone
        zname = "Hard and Medium zone (half a block west of 7th Avenue to 3rd Avenue, 43rd to 48th Street)" if hard_task else "task zone (6th to 3rd Avenue, 43rd to 48th Street)"
        for role in ROLES:
            if role not in t:
                if role != "stop":
                    bad.append(f"{tid}: no {role}")
                continue
            pt = plan_of(t[role], frame)
            if pt is None:
                bad.append(f"{tid}: {role} {t[role]!r} cannot be read")
            elif not inside(pt, hard if hard_task else zone):
                bad.append(f"{tid}: {role} at plan ({pt[0]:.1f}, {pt[1]:.1f}) lies outside the {zname}")
    return bad


def load(path: Path) -> list:
    data = yaml.safe_load(path.read_text())  # YAML reads JSON too
    if isinstance(data, dict) and "tasks" in data:
        data = data["tasks"]
    return data if isinstance(data, list) else [data]


def main(paths: list[str]) -> int:
    files = []
    for p in map(Path, paths):
        files += sorted(q for q in p.rglob("*") if q.suffix in (".json", ".yaml", ".yml") and "maps" not in q.relative_to(p).parts) if p.is_dir() else [p]
    zone, frame = task_zone()
    bad, n = [], 0
    for f in files:
        tasks = load(f)
        n += len(tasks)
        bad += [f"{f}: {line}" for line in check(tasks, zone, frame)]
    for line in bad:
        print(line)
    print(f"{n} tasks in {len(files)} files: {'all in the task zone' if not bad else f'{len(bad)} failures'}")
    return 1 if bad else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(main(sys.argv[1:]))
