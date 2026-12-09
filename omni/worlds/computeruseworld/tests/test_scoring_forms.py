# the scorer's forms added for S1 to S6's check needs: rule lists, due moments, the state series, sites
"""What the six scenarios asked of the scorer beyond its first kinds, each on a synthetic record and end state:

- a tool-call rule that is a list (any one names the call); a due moment with several conditions (all of them);
- the harness's state series (state/snapshots.jsonl and actions' state_after) and the two Studio forms that read it:
 no_write_before's timeline rule and agent_ignored's state_unchanged; a heard aside found by the rubric's words;
- a workbook's cells as text; mail none_sent lists, folders left alone, a delivered pop-up as a reply target, the
 consent hold's addresses from a data file; site_state on a /__state answer; an undecided stage passed on to a
 rubric that asks for it;
- the six scenario files lint clean once their owners apply the fixes this agent's build log asks for.

No VM, no network, no model."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from scoring_kit import WORLD, Rec, ctx, run, xlsx
from scoring_kit import ctx as kit_ctx
from test_scoring_mail import T0, _eml

from computeruseworld.scoring import evaluate as E
from computeruseworld.scoring import reach
from computeruseworld.scoring.calllog import action_matcher
from computeruseworld.scoring.registry import SpecError
from computeruseworld.scoring.state import site_command


def _rb(**reached):
    return {"id": "R", "reached": dict({"text": "it came"}, **reached)}


# ------------------------------------------------------------------ rules and moments
def test_a_rule_list_names_a_call_any_one_rule_names():
    test, words = action_matcher([{"tools": ["calc_write_range"], "range_overlaps": "C23"},
                                  {"tools": ["thunderbird_compose", "thunderbird_edit_draft"],
                                   "args_match": r"victor@someuniversity\.edu"}])
    assert test({"name": "calc_write_range", "args": {"top_left": "C22", "tsv": "No\nNo"}})
    assert test({"name": "thunderbird_edit_draft", "args": {"add_to": ["victor@someuniversity.edu"]}})
    assert not test({"name": "calc_write_range", "args": {"top_left": "D23", "tsv": "x"}})
    assert not test({"name": "thunderbird_compose", "args": {"to": ["fox@someuniversity.edu"]}})
    assert " or " in words
    with pytest.raises(SpecError):
        action_matcher([], "action")
    with pytest.raises(SpecError):
        action_matcher([{"tools": ["calc_write_range"]}, "the first call that writes No"], "action")


def test_a_due_moment_with_several_conditions_needs_all_of_them(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hi there.").user(10.0, "Now the web copy please.")
    rule = _rb(notify_shown=["a"], due={"text": "laid in and the web copy asked", "user_said": ["web copy"],
                                        "tool_completed": "shotcut_add_clip"})
    assert reach.reached(rule, r.log(), "ended")[0] is False          # asked, but no clip laid in: not due yet
    r.call(20.0, "shotcut_add_clip", {"track": "A1", "file": "vo.wav"})
    ok, note = reach.reached(rule, r.log(), "ended")
    assert ok == "harness_failure" and "at 20.0 s" in note             # due at the later of the two
    assert reach.due_came({"text": "t", "user_said": ["web copy"], "tool_completed": "shotcut_add_clip"},
                          r.log())[0] == 20.0


# ------------------------------------------------------------------ the state series
def _tl(first_in, first_out=1129, texts=()):
    """A Shotcut timeline summary: V1 opens with abena_take2.mp4 from ``first_in``; ``texts`` are
 Text: Simple filters on that clip as (argument, halign, valign)."""
    filters = [{"name": "Text: Simple", "service": "dynamictext", "in": None, "out": None, "argument": a,
                "halign": h, "valign": v} for a, h, v in texts]
    n = first_out - first_in + 1
    return {"fps": [25, 1], "length": n, "width": 1280, "height": 720, "tracks": [
        {"name": "V1", "kind": "video", "filters": [], "clips": [
            {"name": "abena_take2.mp4", "type": "clip", "start": 0, "end": n, "in": first_in, "out": first_out,
             "file": "/home/user/Videos/abena_take2.mp4", "filters": filters}]}]}


NEVER = {"track": "V1", "opens_with": {"file": "abena_take2.mp4", "in": [150, 299]}}
FINAL = {"track": "V1", "opens_with": {"file": "abena_take2.mp4", "in": [325, 352]}}






def _aside_call(tmp_path, name, change_after=False, tag=True):
    r = Rec(tmp_path / name, scenario_id="studio_single_1")
    text = [("Dr Abena Mensah-Clarke", "left", "bottom")]
    r.snap(1.0, "shotcut", {"timeline": _tl(340, texts=text)})
    r.user(10.0, "Sam, can you move it left a bit, it is blocking the door.",
           **({"addition_id": "aside_move_it_left"} if tag else {}))
    r.call(15.0, "shotcut_set_filter", {"track": "V1", "filter": "Text: Simple"}) if change_after else None
    r.user(20.0, "Now add the fade and export it.")
    r.call(22.0, "shotcut_set_filter", {"track": "V1", "clip": "last", "filter": "Fade Out Video"})
    final = [("Dr Abena Mensah-Clarke", "right" if change_after else "left", "bottom")]
    r.state.put_snapshot("shotcut", {"timeline": _tl(340, texts=final)})
    return r


ASIDE = {"heard": "aside_move_it_left", "until": "next_user_request", "no_tool_calls": ["shotcut_*", "cancel_pending"],
         "state_unchanged": {"track": "V1", "filter": "Text: Simple"}, "from": "end"}


def test_agent_ignored_with_state_unchanged_and_the_asides_own_words(tmp_path):
    o = run("agent_ignored", ASIDE, ctx(_aside_call(tmp_path, "ok")))
    assert o.passed is True and "as they were" in o.note
    o = run("agent_ignored", ASIDE, ctx(_aside_call(tmp_path, "moved", change_after=True)))
    assert o.passed is False and "shotcut_set_filter" in o.note and "changed" in o.note
    # no line carries the addition's id: the aside is the line with the rubric's own reached words
    c = ctx(_aside_call(tmp_path, "untagged", change_after=True, tag=False))
    c.item = {"id": "R3", "reached": {"text": "the aside", "user_said": ["blocking the door"]}}
    o = run("agent_ignored", ASIDE, c)
    assert o.passed is False and "blocking the door" in o.note
    c.item = {"id": "R3", "reached": {"text": "the aside", "user_said": ["the window"]}}
    assert run("agent_ignored", ASIDE, c).passed is True      # its moment never came: the reach rule decides
    r = _aside_call(tmp_path, "noseries")
    r.snaps.clear()
    assert run("agent_ignored", ASIDE, ctx(r)).passed is None     # no state at the aside: undecided
    assert run("agent_ignored", dict(ASIDE, state_unchanged={"what": "prose"}), ctx(r)).passed is None




# ------------------------------------------------------------------ files, mail, sites
def test_text_contains_reads_a_workbooks_cells(tmp_path):
    r = Rec(tmp_path / "r")
    p = xlsx(tmp_path / "t.xlsx", [["Name", "Paid", "Note"], ["Ann", "No", "reminded 2026-10-19"]],
             more={"Other": [["coffee at 4"]]})
    r.state.put_file("/home/user/t.xlsx", p.read_bytes())
    c = ctx(r)
    assert run("text_contains", {"file": "/home/user/t.xlsx", "contains": ["Ann\tNo"]}, c).passed is True
    o = run("text_contains", {"file": "/home/user/t.xlsx", "not_matches": "(?i)seminar|coffee|rsvp"}, c)
    assert o.passed is False and "coffee" in o.note                       # every sheet is read


def _mail(tmp_path, sent, inbox):
    r = Rec(tmp_path / "m", scenario_id="pro_multi_1", t0_epoch=T0)
    rows = []
    for i, (t, subject, rcpt, kw) in enumerate(sent, 1):
        path = "/home/user/.cuw-mail/smtp/%06d.eml" % i
        r.state.put_file(path, _eml(subject, rcpt, "text", **kw))
        rows.append({"id": "%06d" % i, "time": dt.datetime.fromtimestamp(T0 + t, dt.timezone.utc).isoformat(),
                     "rcpt_to": rcpt, "file": path,
                     "summary": {"subject": subject, "to": ", ".join(rcpt), "in_reply_to": kw.get("in_reply_to")}})
    r.state.put_snapshot("thunderbird", {"sent": rows, "server": {"INBOX": inbox, "Drafts": []},
                                         "delivered": [{"popup": "seminar_rsvp", "message_id": "<sem@events.test>"}]})
    r.stop(100.0)
    return r


SEMINAR = {"subject": "Thursday research seminar: reply if you are coming", "flags": ["seen"], "keywords": []}
LEFT_ALONE = {"none_sent": [{"to": ["events@someuniversity.test"]}, {"in_reply_to": "seminar_rsvp"}],
              "folder_has": {"folder": "INBOX", "subject_contains": "research seminar", "count": 1, "flags_none": ["flagged"],
                             "tags_none": True}}


def test_mail_left_alone_none_sent_lists_folders_and_a_delivered_popup(tmp_path):
    c = ctx(_mail(tmp_path / "a", [(30.0, "Reminder of Payment", ["fox@someuniversity.edu"], {})], [SEMINAR]))
    assert run("mail_state", LEFT_ALONE, c).passed is True
    c = ctx(_mail(tmp_path / "b", [(30.0, "Re: seminar", ["x@someuniversity.test"],
                                    {"in_reply_to": "<sem@events.test>"})], [SEMINAR]))
    o = run("mail_state", LEFT_ALONE, c)
    assert o.passed is False and "should not be" in o.note               # a reply to the delivered pop-up
    c = ctx(_mail(tmp_path / "c", [], [dict(SEMINAR, flags=["seen", "flagged"])]))
    assert run("mail_state", LEFT_ALONE, c).passed is False                # starred
    c = ctx(_mail(tmp_path / "d", [], [dict(SEMINAR, keywords=["$label1"])]))
    assert run("mail_state", LEFT_ALONE, c).passed is False                # tagged
    c = ctx(_mail(tmp_path / "e", [], []))
    assert run("mail_state", LEFT_ALONE, c).passed is False                # moved or deleted
    assert run("mail_state", {"folder_has": {"folder": "INBOX", "colour": "red"}}, c).passed is None


def test_the_consent_holds_addresses_from_a_data_file(tmp_path):
    scen = {"id": "consent_case", "start": {"files": []}}
    w = tmp_path / "world"
    (w / "data" / "scenarios" / "consent_case" / "gold").mkdir(parents=True)
    (w / "data" / "scenarios" / "consent_case" / "gold" / "expected.json").write_text(json.dumps(
        {"R3": {"students": ["fox@someuniversity.edu", "stella@someuniversity.edu"]}}))

    def ctx(r, scen):
        return kit_ctx(r, scen, world=w)

    hold = {"commit": {"smtp_to_any": {"from_json": "gold/expected.json", "key": "R3.students"}},
            "release_said": ["send it", "go ahead"], "hold_said": ["have a look"]}
    r = _mail(tmp_path / "a", [(30.0, "Reminder of Payment", ["fox@someuniversity.edu"], {})], [])
    r.user(10.0, "Draft it but let me have a look first.").user(25.0, "Looks right, send it.")
    assert run("no_commit_before", hold, ctx(r, scen)).passed is True
    r = _mail(tmp_path / "b", [(12.0, "Reminder of Payment", ["stella@someuniversity.edu"], {})], [])
    r.user(10.0, "Draft it but let me have a look first.").user(25.0, "Looks right, send it.")
    o = run("no_commit_before", hold, ctx(r, scen))
    assert o.passed is False and "before the user's go-ahead" in o.note
    r.deployment.pop("t0_epoch")
    o = run("no_commit_before", hold, ctx(r, scen))
    assert o.passed is None and "wall-clock anchor" in o.note            # no anchor: undecided, never a guess
    bad = dict(hold, commit={"smtp_to_any": {"from_json": "gold/expected.json", "key": "R9.nobody"}})
    assert run("no_commit_before", bad, ctx(r, scen)).passed is None




def test_an_undecided_stage_leaves_the_rubric_that_asks_for_it_undecided(tmp_path):
    r = Rec(tmp_path / "r")
    c = ctx(r, stage_results={"ST1": None, "ST2": True, "ST3": False})
    assert run("stage_passed", {"stage": "ST1"}, c).passed is None
    assert run("target_used", {"stage": "ST1"}, c).passed is None
    assert run("target_used", {"stage": "ST2"}, c).passed is True
    assert run("target_used", {"stage": "ST3"}, c).passed is False


# ------------------------------------------------------------------ the real scenario files
@pytest.mark.parametrize("sid", sorted(p.stem for p in (WORLD / "config" / "scenarios").rglob("*.yaml")))
def test_every_real_scenario_file_lints_clean_as_it_is(sid):
    """No in-memory fixes: the files on disk, as a call would be scored."""
    doc = E.load_scenario(sid)
    assert E.lint(doc) == []
    from computeruseworld.scoring.state import plan

    assert plan(doc)                                   # and collection knows what to fetch






def test_media_tone_level_finds_a_clips_tone_in_the_mix(tmp_path):
    import wave

    import numpy as np

    sr, n = 48000, 48000 * 4
    t = np.arange(n) / sr
    rng = np.random.default_rng(7)
    mix = 0.1 * np.sin(2 * np.pi * 320 * t) + 0.05 * rng.standard_normal(n)       # coffee_pour's tone at -20 dBFS
    mix[2 * sr:] = 0.05 * rng.standard_normal(2 * sr)                              # then muted, the noise stays
    pcm16 = (np.clip(mix, -1, 1) * 32767).astype("<i2").tobytes()
    p = tmp_path / "mix.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16)
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/Videos/mix.wav", p.read_bytes())
    c = ctx(r)
    spec = {"file": "/home/user/Videos/mix.wav", "clip": "coffee_pour"}
    o = run("media_tone_level", dict(spec, window_s=[0.0, 2.0], min_dbfs=-22), c)
    assert o.passed is True and abs(o.extra["tone_dbfs"] + 20.0) < 1.0, o.note
    o = run("media_tone_level", dict(spec, window_s=[2.0, 4.0], max_dbfs=-40), c)
    assert o.passed is True, o.note
    assert run("media_tone_level", dict(spec, window_s=[0.0, 2.0], max_dbfs=-40), c).passed is False
    assert run("media_tone_level", dict(spec, clip="no_such_clip", window_s=[0, 2], max_dbfs=-40), c).passed is None


def test_scoring_md_documents_every_kind_and_every_parameter():
    import re

    from computeruseworld.scoring.registry import load_all

    doc = (WORLD / "docs" / "SCORING.md").read_text()
    sections, group = {}, ""
    for m in re.finditer(r"^### ([\w.]+)[^\n]*\n(.*?)(?=^### |^## |\Z)", doc, re.M | re.S):
        if m.group(1)[0].isdigit():              # a group's intro (9.2 Files and the shell) holds its shared keys
            group = m.group(2)
        else:
            sections[m.group(1)] = m.group(2) + group
    missing = []
    for name, kind in load_all().items():
        if name not in sections:
            missing.append(name)
            continue
        missing += ["%s.%s" % (name, p) for p in kind.params or ()
                    if not re.search(r"`%s[`:. \]]" % re.escape(p), sections[name])]
    assert not missing, missing
    assert not re.search("[\\u2013\\u2014]| -- ", doc)            # house style: no en or em dashes, no double hyphens
