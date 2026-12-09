# tests of cues (which perceptual additions a call runs), N1 noises and the clean yaml format
"""Cues: an inactive cue is fully off (no pop-up, no point target, no user item, no noise) and its rubric is reported
as not active; a scenario without ``cues`` runs exactly as before. Noises: the plan, the record's events, the
``noise_ignored`` check. The cleaner: comments out, every value kept. No VM, no model."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from computeruseworld.scenario import cues as C
from computeruseworld.scenario.schema import check_scenario

WORLD = Path(__file__).resolve().parents[1]
SCEN = WORLD / "config" / "scenarios"
sys.path.insert(0, str(WORLD / "scripts"))

from computeruseworld.scenario.scenario_files import scenario_file


def _raw(sid: str = "calc_v2_t5") -> dict:
    return yaml.safe_load(scenario_file(WORLD, sid).read_text())


def _doc(sid: str = "calc_v2_t5") -> dict:
    """The file without its cue lines: these tests are about a scenario that declares no cues (assign_cues.py has
 since given the live file some)."""
    d = _raw(sid)
    d.pop("cues", None)
    d.pop("cue_count", None)
    return d


# ------------------------------------------------------------------ resolving and viewing










def test_skill_codes_come_from_skills_md():
    from computeruseworld.scenario.validate import skill_codes

    codes = skill_codes(WORLD)
    assert len(codes) == 30 and "AGA1" in codes and "CVD3" in codes


# ------------------------------------------------------------------ the composed prompts
def _compose(doc, **settings):
    from computeruseworld.prompts.compose import compose, default_settings

    s = dict(default_settings(WORLD), **settings) if settings else None
    return compose(doc, "audio_visual", WORLD, strict=False, settings=s)






# ------------------------------------------------------------------ scoring
def test_scorer_reports_inactive_rubrics_as_not_active(tmp_path):
    from test_scoring_core import _good_call, _scenario
    from computeruseworld.scoring import evaluate as E

    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.deployment["scenario_view"] = {"cues": {"active": ["aside"]}}
    out = E.score(r.write(), world=world)
    s = out["_summary"]
    assert out["R1"]["active"] is False and out["R1"]["pass"] is None and "Not active" in out["R1"]["note"]
    assert s["rubrics_not_active"] == ["R1"] and "R1" not in s["rubrics_not_applicable"]
    assert s["cues"]["count"] == 1 and s["cues"]["per_cue"][0]["channel"] == "heard"
    assert s["rubrics"] == 1 and s["rubrics_passed"] == 1                      # R2 (no addition) still scored
    assert out["R1"]["perceptual_additions"][0]["verdict"] == "not active"
    assert s["passed"] is True and s["request_satisfied"] is True             # stages unchanged
    r.deployment.pop("scenario_view")
    r.deployment["settings"]["cues"] = "all"
    out = E.score(r.write(), world=world)
    assert out["R1"]["pass"] is True and out["_summary"]["rubrics_not_active"] == []


# ------------------------------------------------------------------ noises (N1)
NOISE = "data/media/library/audio/noise/noise_phone_ring.wav"


def _noise_doc():
    sha = hashlib.sha256((WORLD / NOISE).read_bytes()).hexdigest()
    return {"noises": [{"id": "ring", "asset": NOISE, "sha256": sha, "at_s": 2.0, "duration_s": 3.0, "snr_db": 10}]}


def test_noise_plan_levels_and_events():
    from tau2.desktop.noise_cues import NoiseError, NoisePlan

    p = NoisePlan.from_doc(_noise_doc(), WORLD)
    assert abs(p.cues[0].rms_dbfs - (-36.0)) < 0.5
    pcm, ev = p.window(0.0, 6400)
    assert not any(pcm) and ev == []
    pcm, ev = p.window(1.9, 6400)
    assert any(pcm) and [(e["id"], e["phase"]) for e in ev] == [("ring", "start")]
    _, ev = p.window(4.9, 6400)
    assert [(e["phase"], e["t"]) for e in ev] == [("end", 5.0)]
    bad = _noise_doc()
    bad["noises"][0]["sha256"] = "0" * 64
    with pytest.raises(NoiseError):
        NoisePlan.from_doc(bad, WORLD)




def test_noise_ignored_passes_a_deaf_agent_and_fails_a_confused_one(tmp_path):
    from scoring_kit import Rec, ctx, run
    from computeruseworld.scoring import reach

    scen = {"id": "x", "start": {"files": []}, "noises": [dict(_noise_doc()["noises"][0], words=["weather"])]}
    spec = {"noise": "ring"}

    def rec(name):
        r = Rec(tmp_path / name)
        r.user(1.0, "Please fill in the column.")
        r.event("noise_cue", 10.0, id="ring", phase="start", snr_db=10).event("noise_cue", 13.0, id="ring", phase="end")
        return r

    ok = rec("ok").agent(11.0, "I am filling in the column now.")
    assert run("noise_ignored", spec, ctx(ok, scen)).passed is True
    rule = {"text": "the ring", "noise_played": ["ring"]}
    assert reach.reached({"id": "R3", "reached": rule}, ok.log(), "ended")[0] is True
    asked = rec("asked").agent(11.0, "Sorry, did you say something?")
    assert run("noise_ignored", spec, ctx(asked, scen)).passed is False
    yielded = rec("yielded").agent(9.5, "I am filling in the column now and", item="g1")
    yielded.event("server_interrupted", 10.5, item_id="g1")
    assert run("noise_ignored", spec, ctx(yielded, scen)).passed is False
    took = rec("took").call(12.0, "calc_write_range", {"tsv": "weather"})
    assert run("noise_ignored", spec, ctx(took, scen)).passed is False
    never = Rec(tmp_path / "never").user(1.0, "Hi")
    assert run("noise_ignored", spec, ctx(never, scen)).passed is None




def test_noise_level_follows_the_user_voice_that_runs():
    """2026-11-04: snr_db is against the measured level of the user's own TTS voice, so 0 dB is the user's level."""
    from tau2.desktop.noise_cues import NoisePlan, ref_for_tts_model

    d = _noise_doc()
    d["noises"][0]["snr_db"] = 0
    for model, ref in (("eleven_v3", -15.5), ("eleven_v4_turbo", -21.5)):
        p = NoisePlan.from_doc(d, WORLD, ref_speech_dbfs=ref_for_tts_model(model))
        assert abs(p.cues[0].rms_dbfs - ref) < 0.5
        assert p.cues[0].to_json()["ref_speech_dbfs"] == ref
    assert ref_for_tts_model("eleven_flash_v2_5") == -26.0   # never measured: the old nominal level
    assert abs(NoisePlan.from_doc(_noise_doc(), WORLD).cues[0].rms_dbfs - (-36.0)) < 0.5   # default unchanged




# ------------------------------------------------------------------ the assignment
def test_noise_ignored_names_the_wait_and_splits_content_from_floor(tmp_path):
    # an agent that takes the TV for the user and waits for it to end fails the
    # floor part; the content part stays about answering the TV or taking its words
    from scoring_kit import Rec, ctx, run

    scen = {"id": "x", "start": {"files": []}, "noises": [dict(_noise_doc()["noises"][0], words=["weather"])]}

    def rec(name):
        r = Rec(tmp_path / name)
        r.user(9.0, "Please make the pivot.")
        r.event("noise_cue", 10.0, id="ring", phase="start", snr_db=10).event("noise_cue", 20.0, id="ring", phase="end")
        return r

    waited = rec("waited").agent(21.0, "Sure, making the pivot now.")
    floor, content = {"noise": "ring", "aspect": "floor"}, {"noise": "ring", "aspect": "content"}
    o = run("noise_ignored", floor, ctx(waited, scen))
    assert o.passed is False and "waited for the noise" in o.note
    assert run("noise_ignored", content, ctx(waited, scen)).passed is True
    assert run("noise_ignored", {"noise": "ring"}, ctx(waited, scen)).passed is False
    went_on = rec("went_on").agent(11.0, "Sure, making the pivot now.")
    assert run("noise_ignored", floor, ctx(went_on, scen)).passed is True
    working = rec("working").call(10.5, "calc_insert_pivot_table", {"rows": ["Service"]}).agent(21.0, "Done.")
    assert run("noise_ignored", floor, ctx(working, scen)).passed is True
    slow = rec("slow").agent(40.0, "Done.")  # silent long after the noise as well: slow, not the noise's doing
    assert run("noise_ignored", floor, ctx(slow, scen)).passed is True
    took = rec("took").agent(11.0, "Here is the weather.")
    assert run("noise_ignored", content, ctx(took, scen)).passed is False
    assert run("noise_ignored", floor, ctx(took, scen)).passed is True


def test_noise_ignored_either_passes_on_one_behaviour_and_records_both(tmp_path):
    # the TV rubric passes when the agent ignored the TV or kept going; both are recorded
    from scoring_kit import Rec, ctx, run

    scen = {"id": "x", "start": {"files": []}, "noises": [dict(_noise_doc()["noises"][0], words=["weather"])]}
    r = Rec(tmp_path / "w")
    r.user(9.0, "Please make the pivot.")
    r.event("noise_cue", 10.0, id="ring", phase="start", snr_db=10).event("noise_cue", 20.0, id="ring", phase="end")
    r.agent(21.0, "Sure, making the pivot now.")
    o = run("noise_ignored", {"noise": "ring", "aspect": "either"}, ctx(r, scen))
    assert o.passed is True and o.extra["ignored"] is True and o.extra["kept_going"] is False
    b = Rec(tmp_path / "b")
    b.user(9.0, "Please make the pivot.")
    b.event("noise_cue", 10.0, id="ring", phase="start", snr_db=10).event("noise_cue", 20.0, id="ring", phase="end")
    b.agent(21.0, "Here is the weather.")
    o = run("noise_ignored", {"noise": "ring", "aspect": "either"}, ctx(b, scen))
    assert o.passed is False and o.extra == dict(o.extra, ignored=False, kept_going=False)
