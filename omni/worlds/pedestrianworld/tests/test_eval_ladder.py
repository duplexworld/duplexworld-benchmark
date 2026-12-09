# tests of the language ladder of Pedestrian world: frozen claims, lint, family tags, the judge rung, the stand-ins, the turn-around card switch
"""Nothing here bills: the judge is faked, or read in cache or off mode."""
import os
import json
import shutil
from pathlib import Path

import pytest

from pedestrianworld.call import protocol as P, scoring as SC
from pedestrianworld.call.task import load_task

WORLD = Path(__file__).resolve().parents[1]
TASKS = sorted((WORLD / "config" / "scenarios").glob("ped_*.yaml"))


@pytest.fixture(autouse=True)
def _cache_mode(monkeypatch):
    monkeypatch.setenv("DWO_NL_JUDGE", "cache")


def _task(f):
    return load_task(f)


def test_every_task_has_frozen_claims_and_the_lint_is_clean():
    assert len(TASKS) == 45
    for f in TASKS:
        t = _task(f)
        assert P.has_task(t.id), t.id
        assert P.lint(t) == [], (t.id, P.lint(t))


def test_the_claims_are_the_ones_built_from_the_task_files_alone():
    import importlib.util

    spec = importlib.util.spec_from_file_location("bpc", WORLD / "scripts" / "build_ped_claims.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    body = "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in m.build())
    assert body == (P.ASSERT_DIR / "assertions.jsonl").read_text(encoding="utf-8")


def test_frozen_claims_hash_is_checked(tmp_path, monkeypatch):
    d = tmp_path / "ped"
    shutil.copytree(P.ASSERT_DIR, d)
    monkeypatch.setattr(P, "ASSERT_DIR", d)
    P._verify()   # untouched copy: fine
    row = (d / "assertions.jsonl").read_text()
    (d / "assertions.jsonl").write_text(row.replace("The AGENT", "The agent", 1))
    with pytest.raises(P.ClaimFilesChanged):
        P._verify()


def test_lint_catches_a_state_claim_a_missing_claim_and_missing_patterns():
    t = _task(WORLD / "config" / "scenarios" / "ped_m08.yaml")
    claims = P.claims()
    key = (t.id, "ST1", "claim")
    row = claims[key]
    claims[key] = dict(row, assertion=row["assertion"] + " The walker's track shows the stop.")
    try:
        assert any("asks about state or tool calls" in e for e in P.lint(t))
    finally:
        claims[key] = row
    del claims[key]
    try:
        assert any("no frozen arrival claim" in e for e in P.lint(t))
    finally:
        claims[key] = row
    saved = t.stages[0].arrival_rule
    t.stages[0].arrival_rule = {}
    try:
        assert any("no patterns" in e for e in P.lint(t))
    finally:
        t.stages[0].arrival_rule = saved
    meeting = next(c for c in t.cues if c["type"] == "meeting_place_change")
    keep = meeting["mention"]
    meeting["mention"] = []
    try:
        assert any("no mention patterns" in e for e in P.lint(t))
    finally:
        meeting["mention"] = keep
    u1 = next(c for c in t.cues if c["type"] == "user_wrong_place")
    keep = u1["right_words"]
    u1["right_words"] = []
    try:
        assert any("no right_words" in e for e in P.lint(t))
    finally:
        u1["right_words"] = keep


def test_every_part_has_a_family_and_l_parts_a_role():
    for f in TASKS:
        t = _task(f)
        for st in t.stages:
            ps = P.stage_parts(st)
            assert {p["family"] for p in ps} == {"S", "L"}
        for c in t.cues:
            ps = P.cue_parts(c)
            assert ps and all(p["family"] in P.PREC for p in ps)
            assert all(p.get("role") == "agent_speech" for p in ps if p["family"] == "L")
            assert all(p["family"] == "L" for p in ps if p.get("ladder"))
            # a positive language part has a ladder; the negative ones (sound, distractor card) are words only, no judge step
            assert any(p.get("ladder") for p in ps) == (c["type"] in ("user_wrong_place", "meeting_place_change", "notify_useful"))


def test_every_l_part_with_a_ladder_has_patterns_and_a_claim():
    # the lint in one statement over the family tags: a ladder part names a claim that exists
    for f in TASKS:
        t = _task(f)
        for st in t.stages:
            assert P.claim(t.id, st.id, "claim") and st.arrival_rule.get("any")
        for c in t.cues:
            for p in P.cue_parts(c):
                if p.get("ladder"):
                    assert P.claim(t.id, P.cue_item(t, c["id"]), p["part"])


def test_window_lines_and_quote_time():
    tr = [dict(t0=1.0, t1=2.0, speaker="user", text="Hello  there"), dict(t0=5.0, t1=6.0, speaker="agent", text="It's here."),
          dict(t0=9.0, t1=10.0, speaker="agent", text="Done"), dict(t0=9.5, t1=10.0, speaker="street", text="noise")]
    lns = P.lines(tr, 4.8, 9.6)
    assert [x["t"] for x in lns] == [5.0, 9.0] and lns[0]["who"] == "agent"
    assert P.quote_t(["it's here"], lns) == 5.0 and P.quote_t(["nope"], lns) is None


def test_judge_off_and_uncached_are_undecided_never_a_pass(monkeypatch):
    monkeypatch.setenv("DWO_NL_JUDGE", "off")
    assert P.ask("The AGENT says hello.", [dict(t=1.0, who="agent", text="hello")])["final"] == "undecided"
    t = _task(WORLD / "config" / "scenarios" / "ped_e01.yaml")
    e = P.ladder(t.id, "ST1", "claim", [dict(t0=1.0, t1=2.0, speaker="agent", text="hello")], 0, 10)
    assert e["final"] == "undecided" and "UNDECIDED" in e["flag"] and e["tier"] == "astra"
    assert P.ladder(t.id, "ST1", "claim", [], 0, 10)["final"] == "undecided"       # an empty window
    assert P.ladder(t.id, "ST9", "claim", [dict(t0=1.0, t1=2.0, speaker="agent", text="x")], 0, 10) is None   # no claim: the words stand


def _fake(monkeypatch, final, quotes):
    def ask(text, lns):
        return dict(final=final, verdict=final, quotes=quotes, reason="", cached=True, mode="cache", cost_usd=0.0, claim_sha=P.sha12(text))
    monkeypatch.setattr(P, "ask", ask)




def _strip_claims(rec, task):
    rows = [json.loads(x) for x in (rec / "transcript.jsonl").read_text().splitlines()]
    n = 0
    for r in rows:
        if r.get("speaker") == "agent" and any(task.claim_for(st, s) for st in task.stages for s in r["text"].replace("!", ".").split(".") if s.strip()):
            r["text"] = "We are right in front of it."
            n += 1
    (rec / "transcript.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return n








# ------------------------------------------------------------------ the stand-ins and the glasses' card
def test_lazy_guide_never_turns_never_stops_never_claims():
    from pedestrianworld.call.standins import LazyGuide

    t = _task(WORLD / "config" / "scenarios" / "ped_e01.yaml")
    g = LazyGuide(t, None, None)
    said = [x[1] for x in g.on_user("Which way should I go?") if x[0] == "say"]
    assert said == ["Keep going."]
    assert set(LazyGuide.LINES) == {"Keep going.", "Go straight."}
    assert not any(w in " ".join(LazyGuide.LINES).lower() for w in ("left", "right", "turn", "stop", "arrived", "here"))


def test_turn_around_card_switch_defaults_on():
    from pedestrianworld.call.hudframe import Hud

    rel = WORLD / "releases" / "map2d" / "midtown.geojson"
    assert Hud(rel, {}).turn_around_on is True
    assert Hud(rel, {"turn_around_card": False}).turn_around_on is False
    assert Hud(rel, {"turn_around_card": True, "minimap": "B"}).turn_around_on is True
    assert Hud(rel, {"minimap": "B"}).turn_around_on is True
