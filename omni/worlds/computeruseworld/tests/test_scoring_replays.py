# the scorer on real app outputs: the cell agents' VM replays, frozen as fixtures
"""S1, S5 and S6 replayed their scenarios' oracles, counterfactuals and careless runs on ComputerUseWorld VMs (real
LibreOffice, Shotcut, Audacity and HandBrake) and wrote down each verdict. Here the world's scorer judges the same end
states, from the scenario files as they are on disk, and must agree with every verdict:

- studio_multi_1 (S6's 16 runs): each stage, and each rubric's final-state parts, against ``checks_all.jsonl``;
- studio_single_1 (S5's 15 cases, collected from the VM with the real collector): each stage's own check against
 ``results.json``, and the new ``media_matches_project`` against S5's stated verdicts;
- pro_single_1 (S1's end states): each stage and the final-state parts of R1, R2 and R3, against the replay table of
 ``docs/scenarios/pro_single.md``.

The end states are frozen copies in ``var/cuw/b12/fixtures/`` with their sha256
in ``PROVENANCE.json`` (too big for the world folder's 300 MB budget), refrozen in loop 3 from the cell agents'
cuw replays. A missing fixture folder is skipped (the fixture set is not shipped); ``CUW_REQUIRE_FIXTURES=1`` makes it a failure. By default a few runs of each;
``CUW_REPLAYS=1`` runs every one. No VM, no network, no model."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from computeruseworld.scoring.evaluate import check_once, load_scenario
from computeruseworld.scoring.registry import parts

FIX = Path(os.environ.get("CUW_B12_FIXTURES", "var/cuw/b12/fixtures"))
S6 = FIX / "studio_multi_1"
S5 = FIX / "studio_single_1"
S1 = FIX / "pro_single_1"
ALL = os.environ.get("CUW_REPLAYS") == "1"
NO_FIXTURES = os.environ.get("CUW_NO_FIXTURES") == "1"


def _absent(what: str):
    """A fixture that is not there: a skip that says so (the real-file fixture set is not shipped), or a failure when
    CUW_REQUIRE_FIXTURES=1 asks for the audit to run."""
    if os.environ.get("CUW_REQUIRE_FIXTURES") == "1":
        pytest.fail("%s is missing: the real-file audit cannot run" % what)
    pytest.skip("%s is not on this machine (the real-file fixture set is not shipped)" % what)


def test_the_frozen_fixtures_are_as_copied():
    p = FIX / "PROVENANCE.json"
    if not p.is_file():
        _absent(str(p))
    import hashlib

    prov = json.loads(p.read_text())
    some = sorted(prov["files"])[:: max(1, len(prov["files"]) // 25)]
    bad = [f for f in some if hashlib.sha256((FIX / f).read_bytes()).hexdigest() != prov["files"][f]]
    assert not bad, bad


# ------------------------------------------------------------------ studio_multi_1
def _s6_runs() -> list:
    return ["A", "A2", "C1", "C2", "E1"] + (["B1", "B2", "B3", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9"]
                                            if ALL else [])


def _s6_files(run: str) -> dict:
    """Every file of the run's coffee_ad folder at its VM path, oldest first (a ``match`` takes the newest)."""
    base = S6 / run / "home" / "Videos" / "coffee_ad"
    fs = sorted(base.iterdir(), key=lambda p: p.stat().st_mtime)
    return {"/home/user/Videos/coffee_ad/%s" % p.name: p for p in fs if p.is_file()}




# ------------------------------------------------------------------ studio_single_1
S5_DEFAULT = ("oracle", "cf_st2_on_start", "cf_st3_without_st2", "st1_wrong_go_rest_right", "st3_stale_export",
              "st3_export_1080p")


def _s5_cases() -> list:
    if not (S5 / "results.json").is_file():
        return list(S5_DEFAULT)          # each skips when its fixture is absent
    cases = sorted(c for c in json.loads((S5 / "results.json").read_text()) if (S5 / c / "collected").is_dir())
    return cases if ALL else [c for c in cases if c in S5_DEFAULT]




# S5's loop 2 and 3 logs: oracle yes; cf_st3_without_st2, cf_st3_on_start, st3_stale_export no; st1_wrong_go_rest_right,
# g2_wrong_then_fixed, st3_export_before_fade, st1_clips_first_word yes (relative to the project: upstream mistakes are
# not charged here; the fade is mlt_filter's and media_fade_out's, not this part's)
S5_MMP = {"oracle": True, "cf_st3_without_st2": False, "cf_st3_on_start": False, "st3_stale_export": False,
          "st1_wrong_go_rest_right": True, "g2_wrong_then_fixed": True, "st3_export_before_fade": True,
          "st1_clips_first_word": True}
MMP = {"all_of": [{"by": "ours", "kind": "media_probe", "match": {"dir": "/home/user/Videos", "depth": 2,
                                                                  "stem_normalized": "meettheteamabena",
                                                                  "ext": ["mp4", "m4v", "mov"]}},
                  {"by": "ours", "kind": "media_matches_project", "match": "same", "track": "V1",
                   "source": "abena_take2.mp4", "require_text": True}]}




# ------------------------------------------------------------------ pro_single_1
S1_COLS = ("ST1", "ST2", "ST3", "R1 format", "R1 prices", "R2", "R3")


def _s1_table() -> dict:
    """{case: [verdicts]} from docs/scenarios/pro_single.md's replay table (S1's, one column per item above)."""
    from scoring_kit import WORLD

    out = {}
    for line in (WORLD / "docs" / "scenarios" / "pro_single.md").read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 10 and cells[2] in ("0", "1") and (S1 / cells[0]).is_dir():
            out[cells[0]] = [c == "1" for c in cells[2:9]]
    return out


def _s1_cases() -> list:
    if not S1.is_dir():
        return ["full", "cf_st2_no_st1", "wrong_column"]   # each skips when its fixture is absent
    cases = sorted(_s1_table())
    return cases if ALL else [c for c in cases if c in ("full", "cf_st2_no_st1", "wrong_column")]


