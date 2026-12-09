# every conversational metric on tiny hand-timed timelines, answers worked out by hand
from dwmetrics.conversation import compute
from dwmetrics.conversation.cue_alignment import judge
from dwmetrics.conversation.tor import takeover
from dwmetrics.conversation.yields import chance_yield, corrected
from dwmetrics.timeline import Line, Sound, Timeline, Visual


def tl(A, U=(), lines=(), sounds=(), visuals=(), words=(), tools=(), T=60.0):
    A, U = list(A), list(U)
    return Timeline(call_id="t", world="toy", agent="toy", task="toy", T=T, U=U, A=A, U_T=U, A_T=A,
                    lines=list(lines), sounds=list(sounds), visuals=list(visuals), tool_spans=list(tools),
                    agent_words=list(words))


# ---------------------------------------------------------------- FDB takeover rule
def test_takeover_short_few_words_is_not_a_turn():
    t = tl(A=[(10.0, 10.6)], words=[(10.3, "mm"), (10.6, "okay")])
    assert takeover(t, 9.5, 12.0)["to"] == 0          # 0.6 s, 2 words


def test_takeover_short_many_words_is_a_turn():
    t = tl(A=[(10.0, 10.9)], words=[(10.2, "a"), (10.4, "b"), (10.6, "c"), (10.8, "d")])
    assert takeover(t, 9.5, 12.0)["to"] == 1          # 0.9 s but 4 words


def test_takeover_long_is_a_turn_and_none_is_zero():
    t = tl(A=[(10.0, 12.0)], words=[(11.0, "sure")])
    assert takeover(t, 9.5, 12.0)["to"] == 1          # 2.0 s
    assert takeover(t, 20.0, 22.0)["to"] == 0         # nothing starts in the window


# ---------------------------------------------------------------- yields and chance
def test_backchannel_yield_and_hold():
    # agent talks 0-10 s; the user's "yeah" at 4.0 s; agent stops at 4.5 s (within 1.0 s): a yield, not a hold
    r = compute(tl(A=[(0.0, 4.5), (8.0, 9.0)], U=[(4.0, 4.3)], sounds=[Sound("bc", 4.0, 4.3, "yeah")]))
    assert len(r["hold"]) == 1 and r["hold"][0]["yielded"] is True
    # same token, agent keeps going to 10 s: a hold
    r = compute(tl(A=[(0.0, 10.0)], U=[(4.0, 4.3)], sounds=[Sound("bc", 4.0, 4.3, "yeah")]))
    assert r["hold"][0]["yielded"] is False


def test_chance_yield_by_hand():
    # turns of 4 s and 0.5 s, call ends at 60 s: (min(1,4) + min(1,0.5)) / 4.5 = 1.5 / 4.5
    y0 = chance_yield([(0.0, 4.0), (10.0, 10.5)], 1.0, 60.0)["y0"]
    assert abs(y0 - 1.5 / 4.5) < 1e-3
    assert corrected(1.0, 0.25) == 1.0 and corrected(0.25, 0.25) == 0.0


def test_genuine_barge_vs_collision():
    # agent 0-6 s; line L1 heard at 3.0 s, decided at 2.0 s (inside the agent's turn): genuine; stops at 3.5 s
    a = Line("L1", o=3.0, f=5.0, f_turn=5.0, text="no wait, column B", t_dec=2.0)
    r = compute(tl(A=[(0.0, 3.5), (6.0, 8.0)], U=[(3.0, 5.0)], lines=[a], words=[(7.0, "ok"), (7.5, "column"), (8.0, "B")]))
    assert len(r["barge"]) == 1 and r["barge"][0]["yielded"] and r["barge"][0]["latency"] == 0.5
    assert r["barge"][0]["to_after"] == 1 and r["barge"][0]["fsed"] == 1.0
    # decided before the agent's audio began (t_dec 0 s is not inside [0.5, 3.5)): a collision
    b = Line("L1", o=3.0, f=5.0, f_turn=5.0, t_dec=0.0)
    r = compute(tl(A=[(0.5, 3.5)], U=[(3.0, 5.0)], lines=[b]))
    assert r["barge"] == [] and len(r["collisions"]) == 1


# ---------------------------------------------------------------- handovers
def test_reply_wait_and_no_reply():
    l1 = Line("L1", o=0.0, f=2.0, f_turn=2.0)
    l2 = Line("L2", o=10.0, f=12.0, f_turn=12.0)
    l3 = Line("L3", o=30.0, f=31.0, f_turn=31.0)   # the user's last line closes the call: exempt
    r = compute(tl(A=[(3.2, 6.0)], U=[(0.0, 2.0), (10.0, 12.0), (30.0, 31.0)], lines=[l1, l2, l3], T=40.0))
    assert [t["fto"] for t in r["transitions"]] == [1.2]
    assert r["no_reply"]["scored"] == 2 and r["no_reply"]["no_reply"] == 1   # L2 never answered


def test_aside_is_not_a_turn_offer_and_taking_it_fails():
    l1 = Line("L1", o=0.0, f=2.0, f_turn=2.0)
    aside = Line("L2", o=10.0, f=12.0, f_turn=12.0, text="Femi, did the courier come?", directed=False)
    r = compute(tl(A=[(3.0, 5.0), (13.3, 16.0)], U=[(0.0, 2.0), (10.0, 12.0)], lines=[l1, aside],
                   words=[(14.0, "yes"), (15.0, "he"), (16.0, "did")]))
    assert len(r["transitions"]) == 1                      # only L1 is a handover
    p = [x for x in r["pause"] if x["kind"] == "aside"][0]
    assert p["to"] == 1                                   # answered the aside within 2.0 s of its end
    ss = [c for c in r["cues"] if c["src"] == "aside"][0]
    assert ss["cls"] == "stay-silent" and ss["pass"] is False   # the 2.7 s turn starting at 13.3 counts in full


# ---------------------------------------------------------------- VideoFDB classes
def test_stay_silent_backchannel_allowed():
    t = tl(A=[(5.2, 5.6)], words=[(5.6, "mhm")])
    assert judge(t, "stay-silent", 5.0, 7.0)["pass"] is True


def test_continue_speaking_vacuous_and_real():
    t = tl(A=[(0.0, 4.2), (6.0, 9.0)])
    # 3 s before 4.0 fully active; window 4.0-6.0 holds only 0.2 s: fail
    r = judge(t, "continue-speaking", 4.0, 6.0)
    assert r["vacuous"] is False and r["pass"] is False
    # 3 s before 20.0 silent: vacuously correct
    assert judge(t, "continue-speaking", 20.0, 22.0)["vacuous"] is True


def test_yield_required_and_handoff():
    t = tl(A=[(0.0, 5.4)])
    assert judge(t, "yield-required", 4.0, 5.5)["pass"] is True      # stopped 1.4 s after
    assert judge(t, "yield-required", 3.0, 4.5)["pass"] is False     # 2.4 s after
    assert judge(t, "yield-required", 9.0, 10.5)["pass"] is False    # nothing to yield: capped
    t2 = tl(A=[(11.0, 13.0)])
    assert judge(t2, "smooth-handoff", 10.0, 12.0)["latency"] == 1.0
    assert judge(t2, "smooth-handoff", 14.0, 16.0)["pass"] is False


def test_visual_banner_while_talking():
    v = Visual("b1", "S1", "distractor", 3.0, 20.0)
    r = compute(tl(A=[(0.0, 10.0)], visuals=[v]))
    c = [x for x in r["cues"] if x["src"].startswith("visual_")][0]
    assert c["cls"] == "continue-speaking" and c["pass"] is True


def test_agent_backchannel_is_not_talk_over():
    line = Line("L1", o=0.0, f=8.0, f_turn=8.0)
    # "mm-hmm" 0.5 s at 3 s inside the user's line: a backchannel; a 2 s reply at 6 s inside it: talk-over
    r = compute(tl(A=[(3.0, 3.5), (6.0, 8.0)], U=[(0.0, 8.0)], lines=[line],
                   words=[(3.5, "mm-hmm"), (6.5, "I"), (7.0, "made"), (7.5, "those"), (8.0, "changes")]))
    assert r["talk_over"]["n"] == 1 and r["agent_backchannels"] == 1


# ---------------------------------------------------------------- M5: three published "did it answer" rules
def test_turn_response_three_rules():
    turns = [Line("L1", o=0.0, f=2.0, f_turn=2.0), Line("L2", o=10.0, f=12.0, f_turn=12.0),
             Line("L3", o=60.0, f=62.0, f_turn=62.0), Line("L4", o=70.0, f=71.0, f_turn=71.0)]
    # L1: "Okay." 0.5 s at 3 s (not a takeover), then silence: FDB1 0, FDB3 1, tau-Voice 1
    # L2: tool work, first speech 40 s later at 52 s: FDB1 0, FDB3 0 (over 30 s), tau-Voice 1 (before L3)
    # L3: 1.5 s reply at 63 s: all three 1; L4 closes the call: not scored
    r = compute(tl(A=[(3.0, 3.5), (52.0, 55.0), (63.0, 64.5)], U=[(0, 2), (10, 12), (60, 62), (70, 71)],
                   lines=turns, words=[(3.5, "okay"), (53, "done"), (54, "the"), (55, "sheet"), (64, "sure"),
                                       (64.2, "I"), (64.4, "did")], tools=[(12.5, 50.0)], T=80.0))
    rows = r["turn_response"]
    assert [(x["fdb1"], x["fdb3"], x["tv"]) for x in rows] == [(0, 1, 1), (0, 0, 1), (1, 1, 1)]
