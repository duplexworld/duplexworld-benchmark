# hand-timed toy timelines for the work-time metrics (dead air, stage time, cue reaction)
from dwmetrics.adapters.homeworld import _answer_right, _first_met, _goal_met, _state_series
from dwmetrics.conversation import work
from dwmetrics.timeline import Cue, Stage, Timeline


def tl(U, A, spans=(), stages=(), cues=()):
    return Timeline(call_id="toy", world="toy", agent="toy", task="toy", T=100.0, U=list(U), A=list(A), U_T=list(U),
                    A_T=list(A), tool_spans=list(spans), stages=list(stages), cues=list(cues))


def test_dead_air_counts_only_silences_with_tool_work():
    # user asks 0-2; agent silent 2-9 with a tool 3-4; agent speaks 9-10; user 12-13; agent 15-16 (no tool)
    t = tl(U=[(0, 2), (12, 13)], A=[(9, 10), (15, 16)], spans=[(3, 4)])
    d = work.dead_air(t)
    assert [(x["t0"], x["t1"]) for x in d["stretches"]] == [(2, 9)]
    assert d["longest_s"] == 7 and d["tool_work_s"] == 1


def test_dead_air_agent_pause_mid_work_counts_and_user_response_gap_does_not():
    # agent "let me check" 2-3, silent 3-8 with a tool 4-6 (agent pause, kept); agent 8-9 reports while a tool it
    # started at 8.5 is still running; the user replies at 14 (agent -> user gap, no new work in it: the user's)
    t = tl(U=[(0, 1.5), (14, 15)], A=[(2, 3), (8, 9), (30, 31)], spans=[(4, 6), (8.5, 20)])
    got = [(x["t0"], x["t1"]) for x in work.dead_air(t)["stretches"]]
    assert (3, 8) in got and (9, 14) not in got


def test_dead_air_user_has_to_nudge_counts():
    # agent "let me check" 2.5-3.5, starts a tool at 4 (runs to 13), says nothing; the user nudges "hello?" at 11
    t = tl(U=[(0, 2), (11, 12)], A=[(2.5, 3.5), (14, 15)], spans=[(4, 13)])
    got = [(x["t0"], x["t1"]) for x in work.dead_air(t)["stretches"]]
    assert (3.5, 11) in got and (12, 14) in got


def test_dead_air_hung_tool_after_last_speech_is_censored():
    # the agent's tool never returns; silence from the last speech to the call's end (T = 100) is dead air, censored
    t = tl(U=[(0, 2)], A=[(3, 4)], spans=[(5, None)])
    d = work.dead_air(t)
    assert [(x["t0"], x["t1"], x["censored"]) for x in d["stretches"]] == [(4, 100, True)]


def test_dead_air_user_waits_and_speaks_again_counts():
    # user asks 0-2, nothing from the agent, a tool 3-5, user speaks again at 10 (agent never answered): kept
    t = tl(U=[(0, 2), (10, 11)], A=[(20, 21)], spans=[(3, 5)])
    assert [(x["t0"], x["t1"]) for x in work.dead_air(t)["stretches"]] == [(2, 10)]


def test_dead_air_threshold_and_zero_length_tool():
    # a 0.8 s silence with a tool is a pause, not dead air; a zero-length tool call still marks a 3 s silence
    t = tl(U=[(0, 2)], A=[(2.8, 4), (7, 8)], spans=[(2.2, 2.4), (5, 5)])
    got = [(x["t0"], x["t1"]) for x in work.dead_air(t)["stretches"]]
    assert got == [(4, 7)]


def test_stage_times_need_request_and_done_after_it():
    st = [Stage("ST1", 5.0, 12.5, True), Stage("ST2", 20.0, None, True), Stage("ST3", 30.0, 29.0, True),
          Stage("ST4", None, 40.0, False)]
    got = {s["id"]: s["s"] for s in work.stage_times(tl([], [], stages=st))}
    assert got == {"ST1": 7.5, "ST2": None, "ST3": None, "ST4": None}


def test_cue_reactions_only_after_onset():
    cs = [Cue("a", "S1", "useful", "seen", "R1", 10.0, 14.0, True), Cue("b", "S1", "distractor", "seen", "R2", 5.0, None, True),
          Cue("c", "G1", "useful", "seen+heard", "R3", 20.0, 19.0, True)]
    got = {c["id"]: c["s"] for c in work.cue_reactions(tl([], [], cues=cs))}
    assert got == {"a": 4.0, "b": None, "c": None}


def test_homeworld_goal_and_answer_helpers():
    assert _goal_met({"lamp": {"on": True, "level": 2}}, {"lamp": {"on": True}})
    assert not _goal_met({"lamp": {"on": True}}, {"lamp": {"level": 2}})



def test_homeworld_answer_rule_is_whole_words_every_group_no_none():
    spec = {"any": [["no", "off"], ["tv", "television"]], "none": [["kitchen"]]}
    assert not _answer_right(spec, "Checking that now.")            # "no" inside "now" is not a hit
    assert not _answer_right(spec, "No, it's off.")                 # the TV group is missing
    assert _answer_right(spec, "No, the TV's off.")
    assert not _answer_right(spec, "No, the TV in the kitchen is off.")  # a none word


def test_homeworld_state_series_tracks_genre_and_first_reach():
    calls = [{"t": 1.0, "t_reply": 1.2, "device_id": "spk", "result": {"playing": True, "track_id": "hickman_rose_room"}},
             {"t": 5.0, "t_reply": 5.3, "device_id": "spk", "result": {"playing": True, "track_id": "bach_cello_suite1_prelude"}}]
    series = _state_series({"spk": {"playing": False}}, calls)
    goal = {"spk": {"playing": True, "genre": series[-1][1]["spk"]["genre"]}}   # the cello track's genre
    assert series[-1][1]["spk"]["genre"] != series[1][1]["spk"]["genre"]       # jazz first, then the classical track
    assert _first_met(series, goal, 0.5) == (False, 5.3)
    assert _first_met(series, {"spk": {"playing": False}}, 0.5) == (True, None)
