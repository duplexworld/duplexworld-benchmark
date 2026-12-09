# the one resolver for this world's scenario files (config/scenarios and its subfolders)
"""Where a scenario's yaml lives.

In plain words: scenario files sit in config/scenarios/ (one yaml per task, named by the task id). Every script finds a file by id through ``scenario_file`` and lists them all through
``scenario_files``; nobody builds ``config/scenarios/<id>.yaml`` by hand. A file's stem is its id, and an id is unique
across the folder and its subfolders.

Stdlib only, so standalone scripts can load it by path:
 sys.path.insert(0, str(WORLD / "src" / "scenario")); from scenario_files import scenario_file, scenario_files
The harness keeps a twin of these few lines in tau2/desktop/call.py (``scenario_file``, ``scenario_ids``) so the
harness never imports world code.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

PathLike = Union[str, Path]


def scenarios_dir(world: PathLike) -> Path:
    return Path(world) / "config" / "scenarios"


def scenario_files(world: PathLike) -> list[Path]:
    """Every scenario yaml under config/scenarios, subfolders included, sorted by id."""
    d = scenarios_dir(world)
    if not d.is_dir():
        return []
    return sorted((p for p in d.rglob("*.yaml") if not any(part.startswith((".", "_")) for part in
                                                            p.relative_to(d).parts)), key=lambda p: p.stem)


def scenario_ids(world: PathLike) -> list[str]:
    return [p.stem for p in scenario_files(world)]


def scenario_file(world: PathLike, sid: str) -> Path:
    """The yaml of scenario ``sid``: config/scenarios/<sid>.yaml or a subfolder's <sid>.yaml. When none exists the
 top-level path is returned, so a caller's "no such file" message names the usual place."""
    d = scenarios_dir(world)
    top = d / f"{sid}.yaml"
    if top.is_file():
        return top
    hits = sorted(d.rglob(f"{sid}.yaml")) if d.is_dir() else []
    return hits[0] if hits else top


def find_scenario_file(world: PathLike, sid: str) -> Optional[Path]:
    p = scenario_file(world, sid)
    return p if p.is_file() else None


def rel(world: PathLike, path: PathLike) -> str:
    """A scenario file's path relative to the world, e.g. config/scenarios/calc_m1.yaml."""
    try:
        return str(Path(path).resolve().relative_to(Path(world).resolve()))
    except ValueError:
        return str(path)


if __name__ == "__main__":  # for shell scripts: python scenario_files.py WORLD ID prints the yaml path, exit 1 if none
    import sys
    if len(sys.argv) != 3:
        sys.exit("usage: scenario_files.py WORLD SCENARIO_ID")
    hit = find_scenario_file(sys.argv[1], sys.argv[2])
    if hit is None:
        sys.exit(1)
    print(hit)
