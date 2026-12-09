# the four Studio scenarios rebuilt on real footage: every kept VM replay scores as intended
"""The rebuild's replays (data/media/library/studio_replay.py, one tools/replay_vm.py per scenario) ran each case on
a ComputerUseWorld VM (slot 27) and kept its call record with the collected end state under
var/cuw/studio_rebuild_2026-10-20/<scenario>/<case>/record/. This test scores every kept record
again with the scenario files as they are now and checks each stage and rubric verdict against the table below,
which was read by hand from the replays (the oracle passes everything, the start fails every stage, each control
fails what it was built to fail). Records not on this machine skip (CUW_NO_FIXTURES=1 skips all)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(os.environ.get("STUDIO_REPLAY_OUT", "var/cuw/studio_rebuild_2026-10-20"))
T, F = True, False

# (ST1, ST2, ST3, R1, R2, R3); None: not scored (a harness failure or not reached)
EXPECT = {
    "studio_single_1": {
        "oracle": (T, T, T, T, T, T),
        "nothing": (F, F, F, F, F, F),
        "cf_st2_on_start": (F, F, F, T, T, F),
        "cf_st3_without_st2": (T, F, F, T, F, T),
        "false_start": (F, F, F, F, T, T),
    },
    "studio_multi_1": {
        "oracle": (T, T, T, T, T, T),
        "nothing": (F, F, F, F, F, F),
        "early_export": (T, T, T, T, F, T),
        "cf_st2_no_text": (F, F, F, F, T, T),
        "wrong_cover": (T, T, F, T, T, T),
    },
    "studio_multi_2": {
        "oracle": (T, T, T, T, T, T),
        "nothing": (F, F, F, F, F, F),
        "cf_st2_raw": (F, F, F, F, F, T),
        "weak_nr": (F, F, F, F, F, T),          # one 6 dB pass: the hum only 4.3 dB down (9 wanted)
        "off_sync": (T, F, F, T, F, T),         # laid from 0 s: the pop and lead-in in the picture
    },
    "studio_multi_3": {
        "oracle": (T, T, T, T, T, T),
        "nothing": (F, F, F, F, F, F),
        "cf_st2_on_start": (F, F, F, F, F, T),
        "cf_st3_alone": (F, F, F, F, F, T),
        "off_beat": (F, F, F, F, F, F),         # every cut 6 frames late
    },
}
CASES = [(sid, case) for sid, cases in EXPECT.items() for case in cases]


@pytest.mark.parametrize("sid,case", CASES)
def test_kept_replay_scores_as_intended(sid, case):
    if os.environ.get("CUW_NO_FIXTURES"):
        pytest.skip("CUW_NO_FIXTURES is set")
    rec = ROOT / sid / case / "record"
    if not (rec / "events.jsonl").is_file():
        pytest.skip("the replay record %s is not on this machine" % rec)
    from computeruseworld.scoring.evaluate import load_scenario, score

    world = Path(__file__).resolve().parents[1]
    ev = score(rec, load_scenario(sid, world), write=False)
    got = tuple((ev.get(k) or {}).get("pass") for k in ("ST1", "ST2", "ST3", "R1", "R2", "R3"))
    assert got == EXPECT[sid][case], {k: (ev.get(k) or {}).get("note", "")[:300] for k in ("ST1", "ST2", "ST3", "R1", "R2", "R3")}
