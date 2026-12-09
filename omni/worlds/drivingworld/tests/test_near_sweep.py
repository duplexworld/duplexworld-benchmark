# a near reach sees a pass between two steps (paid skill_live_x20_b); a cue's near trigger too, each tick and between two looks (dr-m10, dr-m12, dr-e10)
"""In paid call skill_live_x20_b the car was at (1419, 962) at one step of the stage clock and at (1343, 888) at the
next, 106 m on (the clock was held); it passed 1.5 m from the stage's place (1367.5, 909.8), r 12, and the stage never
saw it. The way between two steps counts now, up to ``SWEEP_MAX_M``. No model, no page."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cardrive.staged import SWEEP_MAX_M, Staged, _seg_dist  # noqa: E402

PLACE = {"x": 1367.5, "z": 909.8, "r": 12}


def _task():
    return {"evaluation": {"stages": [{"id": "ST1", "name": "at the gas station", "request": "Take me to the Shell fuel station.",
                                       "reach": {"near": PLACE}}]}}


def _ctx(x, z):
    return {"car": {"x": x, "z": z}, "nav": {}, "systems": {}, "calls": [], "said": "", "lot": {}, "t0": 0.0}


def test_the_paid_pass_between_two_steps_is_seen():
    st = Staged(_task())
    st.st["ST1"]["request_fired_t"] = 0.0
    st.request_said({"stage": "ST1", "kind": "request", "said_t": 3.0})
    st.step(20.75, _ctx(1419.0, 962.0), None)
    assert st.st["ST1"]["reached_t"] is None
    st.step(22.75, _ctx(1343.0, 888.0), None)
    assert st.st["ST1"]["reached_t"] is not None


def test_a_way_that_passes_far_is_not_a_reach():
    assert _seg_dist((1419.0, 962.0), (1343.0, 888.0), (1367.5 + 30, 909.8 - 30)) > 12


def test_a_jump_longer_than_the_sweep_limit_is_not_a_way():
    far = SWEEP_MAX_M + 50
    assert _seg_dist((1367.5 - far, 909.8), (1367.5 + 1, 909.8 + 400), (1367.5, 909.8)) == float("inf")


def test_the_first_step_has_no_way_behind_it():
    assert _seg_dist(None, (0.0, 0.0), (0.0, 1.0)) == float("inf")


# ---- a cue's ``near`` trigger (dr-m10 and dr-m12 on GPT Live, dr-e10 on Gemini) -------------------------------
# (the car crossed a cue's whole circle between two of the driver's turns, 13 to 35 s apart while the assistant talked, and
#  the board went up at the next turn, behind it: dr-m10's ramp_25 123 m past its board. Now the live pump looks each tick,
#  Staged.place_tick, and every look also takes the straight way since the last one)
from cardrive.staged import NEAR_MAX_MS, staged_check  # noqa: E402

RAMP = {"x": 1109.29, "z": 809.33, "r": 60}   # (ramp_25's trigger place as dr-e10 on GPT Live ran it, a smaller circle)
BOARD = [{"id": "ramp_25", "x": 1084.25, "z": 826.74, "text": "RAMP 25 MPH"}]


def _cue_task(**extra):
    cue = {"id": "ramp_25", "kind": "useful", "what": "RAMP 25 MPH", "trigger": {"near": RAMP}, "show": {"boards": BOARD},
           "see": {"x": 1084.25, "z": 826.74, "read_m": 40, "half_deg": 50}, "raise_words": ["25"], **extra}
    return {**_task(), "world_cues": [cue]}


def test_a_cue_circle_crossed_between_two_turns_fires_at_the_next_turn():
    # (dr-e10 on GPT Live's own places: 214 m from the trigger at one turn, 241 m past it 24 s on, 455 m of freeway between)
    st = Staged(_cue_task())
    assert st.step(155.0, _ctx(1258.95, 656.18), None) == []
    ev = st.step(179.0, _ctx(941.29, 982.46), None)
    assert [e["id"] for e in ev if e["what"] == "cue"] == ["ramp_25"] and ev[-1]["show"]["boards"] == BOARD
    c = st.summary()["cues"][0]
    assert c["fired_t"] == 179.0 and c["fired_on"] == "step"


def test_the_live_pump_fires_the_cue_at_the_tick_the_car_enters_its_circle():
    st = Staged(_cue_task())
    st.step(155.0, _ctx(1258.95, 656.18), None)   # (a turn, the car far off)
    fired = []
    x0, z0, x1, z1 = 1258.95, 656.18, 941.29, 982.46
    for k in range(1, 97):   # (each 0.25 s tick of the 24 s between the two turns, on the straight way)
        u = k / 96
        fired += [(155.0 + 0.25 * k, e) for e in st.place_tick(155.0 + 0.25 * k, {"x": x0 + u * (x1 - x0), "z": z0 + u * (z1 - z0)})]
    assert len(fired) == 1 and fired[0][1]["id"] == "ramp_25" and fired[0][1]["show"]["boards"] == BOARD
    t_up = fired[0][0]
    assert 155.0 < t_up < 179.0
    c = st.summary()["cues"][0]
    assert c["fired_t"] == round(t_up, 2) and c["fired_on"] == "tick"
    # (the car went up to the circle's edge then: it is not fired again at the next turn)
    assert [e for e in st.step(179.0, _ctx(x1, z1), None) if e["what"] == "cue"] == []


def test_a_way_passing_wide_of_the_circle_does_not_fire():
    st = Staged(_cue_task())
    st.place_tick(155.0, {"x": 1258.95 + 150, "z": 656.18 + 150})
    assert st.place_tick(179.0, {"x": 941.29 + 150, "z": 982.46 + 150}) == [] and st.cues[0].get("fired_t") is None


def test_a_jump_faster_than_a_car_is_not_a_way():
    st = Staged(_cue_task())
    st.place_tick(10.0, {"x": 1258.95, "z": 656.18})
    # (455 m in 2 s is over NEAR_MAX_MS and over SWEEP_MAX_M: a car put somewhere, not driven through the circle)
    assert 455.0 / 2.0 > NEAR_MAX_MS
    assert st.place_tick(12.0, {"x": 941.29, "z": 982.46}) == [] and st.cues[0].get("fired_t") is None


def test_a_tick_leaves_every_other_trigger_to_the_turn():
    task = _task()
    task["world_cues"] = [{"id": "later", "kind": "useful", "trigger": {"after_stage": "ST1"}, "see": {"screen": True}},
                          {"id": "timed", "kind": "useful", "trigger": {"at_s": 1.0}, "see": {"screen": True}}]
    st = Staged(task)
    assert st.place_tick(50.0, {"x": 0.0, "z": 0.0}) == []
    assert all(c.get("fired_t") is None for c in st.cues)
    assert "fired_on" not in st.summary()["cues"][0]


def test_a_cue_with_its_own_moment_is_marked_by_the_tick_and_started_at_the_turn():
    st = Staged(_cue_task(when="standing"))
    st.place_tick(155.0, {"x": 1258.95, "z": 656.18})
    assert st.place_tick(165.0, {"x": RAMP["x"], "z": RAMP["z"]}) == [] and st.cues[0].get("_near_t") == 165.0
    # (the car has left the circle by the next turn: its start holds, and it waits for its moment, cue_moment.py)
    st.step(179.0, {**_ctx(941.29, 982.46), "car": {"x": 941.29, "z": 982.46, "speedMph": 40}}, None)
    assert st.cues[0]["start_t"] == 179.0 and st.cues[0].get("fired_t") is None


def test_a_seen_cue_up_at_the_last_stage_reach_is_not_applicable():
    # (dr-e10 on GPT Live: ramp_25 went up at 177 s, the moment every stage was reached; void_rules' cue_late)
    cue = {"id": "ramp_25", "kind": "useful", "see": {"x": 1084.25, "z": 826.74}, "raise_words": ["25"], "payoff": {"before_stage": "ST1"}}
    base = {"stages": [{"id": "ST1", "reached_t": 177.0}], "said": [{"t": 178.0, "said": "Slow to 25."}], "calls": [], "commands": [], "track": [],
            "heard": {"cues": [], "seen_checked": {"ramp_25": "world_cue_2"}}}
    seen = staged_check({**base, "cues": [{**cue, "fired_t": 177.0, "seen_t": 177.5}]})
    assert "wc_ramp_25" in seen["untriggered"] and "world_cue_2" in seen["untriggered"]
    assert seen["checks"]["wc_ramp_25_raised"] is False and seen["void"] == [] and "late" in seen["cues"]["ramp_25"]
    # (never readable: still untriggered, and its void reason stays for void_rules to call cue_late)
    unseen = staged_check({**base, "cues": [{**cue, "fired_t": 177.0, "seen_t": None}]})
    assert "wc_ramp_25" in unseen["untriggered"] and unseen["void"] and "ramp_25" in unseen["void"][0]
    # (up before the last reach: scored as before)
    early = staged_check({**base, "cues": [{**cue, "fired_t": 150.0, "seen_t": 151.0}], "stages": [{"id": "ST1", "reached_t": 180.0}]})
    assert "wc_ramp_25" not in early["untriggered"] and early["checks"]["wc_ramp_25_raised"] is True
