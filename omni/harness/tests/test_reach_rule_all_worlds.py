# reach rule: every world scores an unreached stage or cue as a no (never n/a), or this test fails
"""The gate for the reach rule (``tau2.scoring.reach``).

It fails when:

- an active world's scoring code does not use ``tau2.scoring.reach`` (every world under ``../worlds`` with a
 ``config/world.yaml``, the worlds listed in ``NOT_YET`` aside);
- a world's scorer still reads a task's ``not_reached: "n/a"`` setting;
- a call record on this machine reports an unreached item as n/a: its ``reach`` block fails ``reach.check_block``, or
 a ComputerUseWorld evaluation counts a call our side ended (``fatal``) without voiding it. The record scans skip a world whose records are not on this machine.
"""
from __future__ import annotations

import glob
import json
import re
from pathlib import Path

import pytest

from tau2.scoring import reach as R

HARNESS = Path(__file__).resolve().parents[1]
WORLDS_DIR = HARNESS.parent / "worlds"
WORLDS = sorted(p for p in WORLDS_DIR.iterdir()
                if p.is_dir() and (p / "config" / "world.yaml").is_file() and not p.name.endswith("_old"))
# worlds with no scorer of their own
NOT_YET = {"minecraftworld": "no scorer"}
USES = re.compile(r"tau2\.scoring(\.reach| import reach)|tau2/scoring/reach\.py|reach_hw")


def _src(world: Path) -> list[Path]:
    out = []
    for d in ("src", "scripts"):
        if (world / d).is_dir():
            out += [p for p in (world / d).rglob("*.py") if "__pycache__" not in p.parts]
    return out


def test_worlds_found() -> None:
    assert {"homeworld", "computeruseworld"} <= {w.name for w in WORLDS}


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_world_scorer_uses_the_reach_rule(world: Path) -> None:
    if world.name in NOT_YET:
        pytest.skip("not yet wired: %s" % NOT_YET[world.name])
    hits = [p for p in _src(world) if USES.search(p.read_text(errors="replace"))]
    assert hits, "%s: no scoring code uses tau2.scoring.reach" % world.name


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_no_world_reads_not_reached_na(world: Path) -> None:
    bad = [str(p.relative_to(WORLDS_DIR)) for p in _src(world)
           if re.search(r"""get\(["']not_reached["']\)\s*==\s*["']n/a["']""", p.read_text(errors="replace"))]
    assert not bad, "a scorer still turns an unreached item into n/a: %s" % bad


def _blocks(paths: list[str], key) -> list:
    out = []
    for f in paths:
        try:
            d = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        b = key(d)
        if b:
            out.append((f, b))
    return out


CUW = "var/runs/computeruseworld/scenarios/*/*/*/record/artifacts/*/sim_*/calc/post/evaluation.json"
HOME = "worlds/homeworld/experiments/scenarios/*/video_zoom/gptlive_*/record/stages.json"


@pytest.mark.parametrize("name,pattern,key", [
    ("computeruseworld", CUW, lambda d: (d.get("_summary") or {}).get("reach")),
    ("homeworld", HOME, lambda d: d.get("reach")),
])
def test_records_follow_the_rule(name, pattern, key) -> None:
    files = glob.glob(pattern)
    if not files:
        pytest.skip("no %s records on this machine" % name)
    blocks = _blocks(files, key)
    bad = ["%s: %s" % (f, p) for f, b in blocks for p in R.check_block(b)]
    assert not bad, "\n".join(bad[:20])


def test_cuw_fatal_calls_are_void() -> None:
    files = glob.glob(CUW)
    if not files:
        pytest.skip("no ComputerUseWorld records on this machine")
    bad = []
    for f in files:
        s = json.loads(Path(f).read_text()).get("_summary") or {}
        if "(an infrastructure error ended it)" in str(s.get("ended")) and not s.get("excluded"):
            bad.append(f)
    assert not bad, "a call our side ended is counted: %s" % bad[:10]
