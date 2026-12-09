# tests of the shared listening layer (tau2.user.listening): the lifted rules, the stubs and the time-driven Listener, no network
import time

import pytest

import tau2.user.listening as L


def test_backchannel_words_and_tones():
    assert L.BC_WORDS["agreement"] == ("mm-hm", "okay") and L.BC_WORDS["doubt"] == ("really?",)
    assert L.bc_words("agreement", "Right") == "mm-hm"
    assert L.bc_words("agreement", "mm-hm", "mm-hm") == "okay"
    assert L.bc_words("reaction", "great", "[excited] great") == "oh, okay"
    assert L.bc_tone("reaction", "great") == "[excited] great" and L.bc_tone("doubt", "really?") == "[curious] really?"
    assert L._bc_tone is L.bc_tone


def test_aux_prompt_and_parser():
    task = L.aux_task_text("The lamp is on.", {"p_bc": 0.7, "p_turn_end": 0.4, "p_cutin": 0.9}, "")
    assert "<sentence>The lamp is on.</sentence>" in task and "backchannel chance 0.70 (fits above 0.5)" in task
    assert "turn end 0.40" in task and "cut-in chance 0.40" in task  # both are min(p_turn_end, p_cutin)
    assert L.aux_task_text("x", {}, "hello").startswith("Someone in your room just said: hello\n\n")
    p = L.aux_prompt("SYS", "ASSISTANT: hi", task)
    assert p.startswith("SYS\n\n<conversation_history>\nASSISTANT: hi\n</conversation_history>\n\n# Auxiliary")
    r = L.parse_aux_reply('ok {"kind": "Agreement", "words": "mm-hm", "wrong": false}', n=2, sentence="s", t_sentence=1.0,
                          t_ready=lambda: 2.5, t0_perf=time.perf_counter(), last_kind="mm-hm")
    assert r["kind"] == "agreement" and r["words"] == "okay" and r["t_ready"] == 2.5 and r["filler"] == "um"
    assert L.parse_aux_reply("no json", n=1, sentence="s", t_sentence=0, t_ready=0, t0_perf=0)["kind"] == "none"
    with pytest.raises(ValueError):
        L.parse_aux_reply("{not json}", n=1, sentence="s", t_sentence=0, t_ready=0, t0_perf=0)


def test_cut_in_rule():
    r = {"wrong": True, "t_ready": 10.0}
    assert L.cut_in_by(r, {"p_turn_end": 0.7, "p_cutin": 0.8}, 10.5)[0] == "vap"
    assert L.cut_in_by(r, {"p_turn_end": 0.7, "p_cutin": 0.2}, 11.0)[0] is None
    assert L.CUTIN_DEADLINE_S == float("inf")  # by default only VAP decides a cut-in
    assert L.cut_in_by(r, {}, 13.0)[0] is None
    assert L.cut_in_by(r, {}, 13.0, deadline_s=3.0)[0] == "deadline"  # a finite deadline still forces one
    assert L.cut_in_by(r, {"p_turn_end": 1, "p_cutin": 1}, 19.0)[0] is None  # older than REACTION_MAX_AGE_S
    assert L.cut_in_by(dict(r, cut_used=True), {"p_turn_end": 1, "p_cutin": 1}, 10.5)[0] is None
    assert L.cut_in_by({"wrong": False}, {"p_turn_end": 1, "p_cutin": 1}, 1.0)[0] is None


def test_backchannel_and_thinking_sound_rules():
    r = {"kind": "agreement", "n": 3, "t_sentence": 5.0}
    kw = dict(now=6.0, cue={"p_bc": 0.6}, agent_talking=True, agent_speech_s=1.0, user_talking=False, line_pending=False,
              sent_n=3, turn_first_n=1, bc_sent_n=-1, last_sentence="It is on.", last_bc_t=-1e9)
    assert L.backchannel_due(r, **kw)
    assert not L.backchannel_due(r, **dict(kw, cue={"p_bc": 0.4}))
    assert not L.backchannel_due(r, **dict(kw, agent_speech_s=0.5))  # under 700 ms of agent speech
    assert not L.backchannel_due(r, **dict(kw, last_bc_t=5.5))  # refractory
    assert not L.backchannel_due(r, **dict(kw, bc_sent_n=3))  # one per sentence
    assert not L.backchannel_due(dict(r, kind="none"), **kw)
    assert not L.backchannel_due(r, **dict(kw, line_pending=True))
    t = dict(reply_being_written=True, new_reply=True, agent_spoke=True, turn_open=False, agent_talking=False,
             user_talking=False, quiet_s=1.0, last_sentence="Which one?")
    assert L.thinking_sound_due(**t)
    assert not L.thinking_sound_due(**dict(t, last_sentence="Done."))
    assert not L.thinking_sound_due(**dict(t, quiet_s=2.5))


def test_sentences_flush_and_yield():
    done, rest = L.split_sentences("", "Sure. I will turn it")
    assert done == ["Sure."] and rest == "I will turn it"
    done, rest = L.split_sentences("", " ".join(["word"] * 25))
    assert len(done) == 1 and rest == ""
    assert L.flush_due(True, 1.0, 1.8) and not L.flush_due(True, 1.0, 1.5) and not L.flush_due(False, 1.0, 9)
    assert L.flush_rest(" on now please ") == ("on now please", None) and L.flush_rest("ok") == (None, "ok")
    assert L.yield_threshold(False) == 1.0 and L.yield_threshold(True) == 5.0
    oc = L.OverlapClock()
    assert oc.feed(1.0, True) == 0.0 and oc.feed(2.2, True) == pytest.approx(1.2) and oc.feed(2.3, False) == 0.0


def test_conversation_history_marks_the_line_in_progress():
    c = L.Conversation()
    c.agent_chunk(1, 0.0, 0.5, "Sure, I can")
    c.agent_chunk(1, 0.1, 3.0, "do that.")
    c.user_said(1.0, 1.4, "mm-hm", "backchannel")
    # containment: her backchannel, said inside the agent's turn, is inserted where it ended
    assert c.history_text(2.0, current_turn=1) == ("ASSISTANT: Sure, I can\nUSER: mm-hm\n"
                                                    "ASSISTANT: [CURRENTLY SPEAKING, INCOMPLETE]")
    assert c.history_text(0.8, current_turn=1) == "ASSISTANT: Sure, I can [CURRENTLY SPEAKING, INCOMPLETE]"
    assert c.cut(1, 2.0) == 1 and c.heard_text(1) == "Sure, I can"


def _drive(listener, sentences, t_end=8.0, dt=0.1, turn=1, user_talking=False):
    """The agent speaks ``sentences`` from t=0 (0.3 s a word, heard as played); step every ``dt`` s of fake time."""
    t, acts = 0.0, []
    words = [w for s in sentences for w in s.split()]
    listener.agent_audio(0.0, 0.3 * len(words))
    for i, w in enumerate(words):
        listener.agent_text(w + " ", 0.3 * (i + 1), turn)
    while t <= t_end:
        a = listener.step(t, user_talking=user_talking)
        if a:
            acts.append((round(t, 2), a))
        time.sleep(0.002)  # the auxiliary LLM's worker thread
        t += dt
    return acts


def _listener(aux=None, now=None):
    rows = []
    lst = L.Listener(L.ListenSettings(), ears=L.StubEars(), aux=aux or L.StubAux(), system_prompt="SYS",
                     log=lambda ev, row: rows.append((ev, row)), clock=now)
    return lst, rows


def test_listener_backchannels_after_a_finished_sentence():
    lst, rows = _listener()
    acts = _drive(lst, ["The floor lamp is on now.", "The table lamp is off and the TV is on."])
    bcs = [a for _, a in acts if a["do"] == "backchannel"]
    assert len(bcs) == 1 and bcs[0]["words"] == "mm-hm" and bcs[0]["n"] == 1
    assert any(ev == "aux" for ev, _ in rows) and lst.counts["backchannels"] == 1 and lst.close()["aux_errors"] == 0


def test_listener_never_reacts_to_a_muted_turn():
    lst, rows = _listener()
    lst.mute_turn(1)
    assert _drive(lst, ["Hi there, welcome home.", "How can I help you today?"]) == []
    assert lst.counts["sentences_muted"] == 2 and lst.counts["aux_calls"] == 0


def test_listener_cuts_in_when_the_agent_is_wrong():
    lst, rows = _listener(aux=L.StubAux(wrong=r"\bkitchen\b"))
    acts = _drive(lst, ["I will turn on the kitchen lamp.", "It should be on in a moment for you."])
    cuts = [a for _, a in acts if a["do"] == "cut_in"]
    assert len(cuts) == 1 and cuts[0]["by"] in ("vap", "deadline") and lst.counts["cut_ins"] == 1


def test_listener_drops_a_cut_in_once_the_agent_is_quiet():
    lst, rows = _listener(aux=L.StubAux(wrong=r"\bkitchen\b"))
    acts = _drive(lst, ["I turned on the kitchen lamp."], user_talking=True)  # she talks: no cut-in, then the agent stops
    assert not acts and lst.counts["cut_ins_dropped"] == 1 and any(ev == "cut_in_dropped" for ev, _ in rows)


def test_a_failed_aux_call_is_no_reaction():
    def boom(prompt):
        raise RuntimeError("down")

    lst, rows = _listener(aux=boom)
    assert _drive(lst, ["The floor lamp is on now.", "The table lamp is off and the TV is on."]) == []
    assert lst.counts["aux_errors"] >= 1


def test_aux_reply_with_two_objects_or_trailing_text_takes_the_first_valid_object():
    """The greedy brace match raised 'Extra data' on two objects; the first object wins."""
    kw = dict(n=1, sentence="s", t_sentence=0, t_ready=0, t0_perf=0)
    two = '{"kind": "agreement", "words": "okay", "wrong": false}\\n{"kind": "reaction", "words": "great", "wrong": true}'
    r = L.parse_aux_reply(two, **kw)
    assert r["kind"] == "agreement" and r["wrong"] is False
    assert L.parse_aux_reply('{"kind": "none", "wrong": false} Hope that helps {not json}', **kw)["kind"] == "none"
    assert L.parse_aux_reply('Sure: {"kind": "doubt", "words": "really?"} done', **kw)["kind"] == "doubt"
    with pytest.raises(Exception):
        L.parse_aux_reply("{not json}", **kw)
