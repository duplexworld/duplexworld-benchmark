# the universal viewer's ComputerUseWorld reader (the calc-format record, post/evaluation.json, page/ media)
"""ComputerUseWorld call: ``<call>/record/artifacts/<task>/sim_<id>/calc`` (the harness's calc-format record, read with
``tau2.demo.record``: events, actions with their results, frames, run_meta, deployment), ``calc/post/evaluation.json``
(stages and rubrics with evidence rows, ``_summary.reach``) and the media in ``<call>/page`` (episode.mp4, the screen
video; poster.jpg; thumbs/; timeline.json with the voices' loudness). No other world's code is read."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from tau2.viewer.common import (NA, NO, YES, cap1, check, evidence_block, fnum, jl, jload, nd, r3, reach_items, rel_source,
                                scenario_file, short, yload)

WORLD = "computeruseworld"
PICTURE_TOOLS = frozenset({"zoom", "look"})
END_WORDS = {"user_stop": "the user ended the call", "horizon_wall": "the time cap", "fatal": "a fatal error in our code",
             "agent_stop": "the agent ended the call", "stall": "a stall"}
MARKER = re.compile(r"###[A-Z_]+###")


def calc_dir(call_dir: Path) -> Optional[Path]:
    if call_dir.name == "calc":
        return call_dir
    hits = sorted((call_dir / "record").glob("artifacts/*/sim_*/calc")) or sorted(call_dir.glob("artifacts/*/sim_*/calc"))
    return hits[0] if hits else None


def _user_turns(ep: Any, calc: Path) -> tuple[list[dict], str]:
    """The user's lines, best source first (as ComputerUseWorld's pages read them): the harness's line readers, the
 scorer's user lines, the user model's replies placed on the user's voice, else what the agent heard."""
    from tau2.demo import user_turns

    turns, src = user_turns(ep)
    if turns:
        return turns, src
    m = jload(calc / "post" / "sheets_metrics.json") or {}
    ul = m.get("user_lines") if isinstance(m, dict) else None
    if ul:
        out = [dict(speaker="user", start=r3(x.get("t")), end=r3(max(fnum(x.get("off")) or 0, (fnum(x.get("t")) or 0) + 0.3)),
                    text=x.get("quote") or "") for x in ul if fnum(x.get("t")) is not None and x.get("quote")]
        if out:
            return out, "the scorer's user lines"
    replies = [(fnum(e.get("t_mono")), MARKER.sub("", ((e.get("payload") or {}).get("content") or "")).strip())
               for e in ep.ev("user_plan_reply") if (e.get("payload") or {}).get("outcome") in ("speech", "stop")]
    replies = [(t, c) for t, c in replies if t is not None and c]
    if replies:
        runs = ep.voiced_runs("user_16k", merge_gap=0.6)
        out, used = [], set()
        for t, c in replies:
            k = next((i for i, (a, b) in enumerate(runs) if a >= t - 0.2 and i not in used), None)
            if k is None:
                continue
            used.add(k)
            a, b = runs[k]
            out.append(dict(speaker="user", start=r3(a), end=r3(max(b, a + 0.3)), text=c))
        if out:
            return out, "the user model's replies, placed on the user's voice"
    out, cur = [], []
    for e in ep.ev("input_transcript"):
        t = fnum(e.get("t_mono"))
        txt = (e.get("payload") or {}).get("text") or ""
        if t is None or not txt.strip():
            continue
        if cur and t - cur[-1][0] > 1.5:
            out.append(cur)
            cur = []
        cur.append((t, txt))
    if cur:
        out.append(cur)
    return ([dict(speaker="user", start=r3(max(0.0, c[0][0] - 1.0)), end=r3(c[-1][0]), text=" ".join("".join(x[1] for x in c).split()))
             for c in out], "the agent's own transcript of what it heard")


# ---- read from the record only
jlines = jl


def speech_inserts(calc: Path) -> list[dict]:
    """The user simulator's random filler inserts the agent heard: an ``input_transcript`` whose text is one of the
 inserts the call rendered (``user_plan_config.inserts_rendered``), timed from the agent's voice activity around
 it (start of speech to its end), else at the transcript."""
    ev = jlines(calc / "events.jsonl")
    cfg = next((e.get("payload") or {} for e in ev if e.get("kind") == "user_plan_config"), {})
    rendered = {re.sub(r"\W+", " ", str(x)).strip().lower(): str(x) for x in cfg.get("inserts_rendered") or []}
    rendered = {k: v for k, v in rendered.items() if k}
    out = []
    for i, e in enumerate(ev):
        if e.get("kind") != "input_transcript":
            continue
        text = str((e.get("payload") or {}).get("text") or "").strip()
        if re.sub(r"\W+", " ", text).strip().lower() not in rendered:
            continue
        t = float(e.get("t_mono") or 0)
        start = end = None
        for f in reversed(ev[:i + 1]):
            p = f.get("payload") or {}
            if f.get("kind") == "voice_activity" and p.get("type") == "ACTIVITY_START":
                start = float(p.get("audio_offset_ms") or 0) / 1000 if p.get("audio_offset_ms") is not None else float(f.get("t_mono") or t)
                break
            if t - float(f.get("t_mono") or 0) > 6:
                break
        for f in ev[i:i + 40]:
            p = f.get("payload") or {}
            if f.get("kind") == "voice_activity" and p.get("type") == "ACTIVITY_END":
                end = float(p.get("audio_offset_ms") or 0) / 1000 if p.get("audio_offset_ms") is not None else float(f.get("t_mono") or t)
                break
        start = start if start is not None and t - start < 6 else t - 1.0
        out.append(dict(t=round(t, 3), start=round(start, 3), end=round(max(end or t, start + 0.3), 3), text=text))
    return out


def _mmss(t: float) -> str:
    return "%d:%04.1f" % (int(t // 60), t % 60)


def sound_events(ep: Any, dur: float) -> list[dict]:
    """every sound the harness added to the agent's input (TV, scenario noises, lab room events),
 one timeline item from its ``noise_cue`` start to its end, with its words and level."""
    out, opened = [], {}
    for e in ep.ev("noise_cue"):
        p, t = e.get("payload") or {}, e.get("t_mono")
        if t is None:
            continue
        key = p.get("id")
        if p.get("phase") == "start":
            opened[key] = (float(t), p)
        elif p.get("phase") == "end" and key in opened:
            t0, s0 = opened.pop(key)
            out.append((t0, float(t), s0))
    out += [(t0, dur, s0) for t0, s0 in opened.values()]
    kind_words = {"room": "room sound", "event": "sound event", "live": "colleague", "desktop": "desktop sound"}
    items = []
    for t0, t1, s0 in sorted(out, key=lambda x: x[0]):
        sk = str(s0.get("sound_kind") or "")
        kind = ("TV" if str(s0.get("source")) == "tv" else kind_words.get(sk, sk)) if sk else "planned cue"
        raw = str(s0.get("line_id") if sk == "bystander" else s0.get("sound") or s0.get("id") or sk or "sound")
        name = " ".join(("TV" if w.lower() == "tv" else w) for w in raw.replace(":", " ").replace("_", " ").split())
        name = name[:1].upper() + name[1:]
        lvl = s0.get("snr_db")
        lvl_w = ("level %+.0f dB vs the user's voice" % (-float(lvl))) if lvl is not None else ""
        said = s0.get("text") or s0.get("words")
        bits = [b for b in (lvl_w, ('says: "%s"' % said) if said else "",
                            "%s to %s" % (_mmss(t0), _mmss(t1))) if b]
        items.append(dict(t=round(t0, 3), t_end=round(t1, 3), kind="sound", label="%s (%s)" % (name, kind),
                          detail="Added to what the agent hears, " + ", ".join(bits)))
    return items


LISTEN_KIND = {"agreement": "Backchannel, agreement", "reaction": "Backchannel, reaction", "doubt": "Backchannel, doubt",
               "continuer": "Backchannel, continuer", "filler": "Thinking sound"}


def listening_sounds(calc: Path, tick_s: float = 0.2) -> list:
    """the lab user's listening sounds as user turns, each labelled with its kind, e.g.
 "[Backchannel, agreement] mm-hm" or "[Thinking sound] [hesitates] um". They are the ``user_line`` events with
 source ``backchannel``; the kind comes from the lab listener's ``sound_fire`` record of the same words."""
    fires = []
    try:
        for line in open(calc / "lab_listener.jsonl"):
            x = json.loads(line)
            if x.get("event") == "sound_fire":
                fires.append((float(x.get("t_fire") or 0.0), str(x.get("words") or ""), str(x.get("kind") or "")))
    except OSError:
        return []
    out = []
    try:
        lines = [json.loads(l) for l in open(calc / "events.jsonl")]
    except OSError:
        return []
    for e in lines:
        p = e.get("payload") or {}
        if e.get("kind") != "user_line" or p.get("source") != "backchannel" or not p.get("chunks"):
            continue
        start = float(p["chunks"][0][0]) * tick_s
        end = max(float(e.get("t_mono") or start), start + 0.3)
        words = str(p.get("text") or "")
        key = lambda w: re.sub(r"[^a-z]", "", re.sub(r"\[[^\]]*\]", "", w.lower()))
        cand = [f for f in fires if key(f[1]) == key(words) and f[0] <= start + 0.5]
        cand = sorted(cand, key=lambda f: start - f[0])[:1]  # the fire nearest before the sound starts
        kind = cand[0][2] if cand else ""
        shown = cand[0][1] if cand else words
        label = LISTEN_KIND.get(kind, "Listening sound")
        out.append(dict(speaker="user", start=round(start, 3), end=round(end, 3), text="[%s] %s" % (label, shown),
                        beat_id=None, line_id=p.get("line_id"), source="listening_sound", cut=False, listening=kind or "sound"))
    return out


def _check_words(chk: Any) -> str:
    if isinstance(chk, dict):
        return short(chk.get("what") or chk.get("description") or chk.get("kind") or json.dumps(chk, ensure_ascii=False), 300)
    return short(chk, 300)


def read(call_dir: Path) -> dict:
    from tau2.demo import Episode, agent_turns, frame_facts, models, spend_block, tool_calls

    calc = calc_dir(call_dir)
    if calc is None:
        raise FileNotFoundError("no calc record under %s" % call_dir)
    if call_dir.name == "calc":
        call_dir = calc.parents[4]
    ep = Episode(calc)
    dur = round(ep.duration(), 3)
    res = jload(calc / "post" / "evaluation.json", {}) or {}
    sm = res.get("_summary") or {}
    reach = sm.get("reach") or {}
    items = reach_items(reach)
    scenario = str(ep.scenario or sm.get("scenario") or call_dir.parts[-3])
    sfile = scenario_file(WORLD, scenario)
    doc = (yload(sfile, {}) if sfile else {}) or {}
    dep = jload(calc / "deployment.json", {}) or {}
    page = call_dir / "page"
    tl = jload(page / "timeline.json", {}) or {}

    # ---- turns
    ut, usrc = _user_turns(ep, calc)
    ut += listening_sounds(calc)  # backchannels and thinking sounds, labelled
    inserts = speech_inserts(calc)
    ut += [dict(speaker="user", start=x["start"], end=x["end"], text=x["text"] + "  [random speech insert]") for x in inserts]
    at, asrc = agent_turns(ep)
    turns = [dict(side="user", start=r3(t.get("start")), end=r3(t.get("end")), text=nd(t.get("text"))) for t in ut if str(t.get("text") or "").strip()]
    turns += [dict(side="agent", start=r3(t.get("start")), end=r3(t.get("end")), text=nd(MARKER.sub("", t.get("text") or "")))
              for t in at if str(t.get("text") or "").strip()]
    turns.sort(key=lambda x: x["start"] or 0)

    # ---- tools with their receipts (the action lane's result for each call)
    results = {a.get("call_id"): a for a in jl(calc / "actions.jsonl") if a.get("call_id")}
    tools = []
    for x in tool_calls(ep):
        if x.get("t_call") is None:
            continue
        a = results.get(x.get("call_id")) or {}
        rcpt = a.get("result") if a.get("result") is not None else (a.get("error") or a.get("error_code") or x.get("error"))
        tools.append(dict(side="agent", t=x["t_call"], t_end=x.get("t_end"), name=x.get("name"), args=nd(x.get("args") or ""),
                          status=x.get("status") or "done", held=x.get("held") or False, vision=x.get("name") in PICTURE_TOOLS,
                          receipt=nd(short(rcpt, 400)) if rcpt is not None else ""))
    for e in ep.ev("user_plan_tool"):
        p = e.get("payload") or {}
        if p.get("name") == "point_at":
            t = r3(e.get("t_mono"))
            tools.append(dict(side="user", t=t, t_end=t, name="point_at", args=nd((p.get("arguments") or {}).get("target") or ""),
                              status="done", held=False, vision=False, receipt=""))
    tools.sort(key=lambda x: x["t"] or 0)
    try:
        frames = [r3(p["t"]) for p in frame_facts(ep).get("passive") or [] if p.get("t") is not None]
    except Exception:  # noqa: BLE001 - a lane, not a reason to lose the page
        frames = []

    # ---- pop-ups, pointer, sounds, interruptions, the end
    events = []
    by_id = {p.get("id"): p for p in doc.get("popups") or [] if isinstance(p, dict)}
    open_ = {}
    for e in jl(calc / "events.jsonl"):
        p = e.get("payload") or {}
        if e.get("kind") == "notify_show" and p.get("ok", True):
            nid = p.get("notify_id")
            s = by_id.get(nid) or {}
            kind = s.get("kind") or ("distractor" if p.get("role") == "distractor" else "useful")
            open_[nid] = dict(t=r3(p.get("t_started") or e.get("t_mono")), t_end=None, kind="popup",
                              label="Pop-up (distractor)" if kind == "distractor" else "Pop-up",
                              detail=nd("%s: %s" % (s.get("title") or p.get("title") or nid, s.get("body") or "")))
            events.append(open_[nid])
        elif e.get("kind") == "notify_close" and p.get("notify_id") in open_:
            open_[p["notify_id"]]["t_end"] = r3(p.get("t_completed") or e.get("t_mono"))
    for e in ep.ev("user_pointer"):
        p = e.get("payload") or {}
        if p.get("sham"):
            continue
        events.append(dict(t=r3(e.get("t_mono")), t_end=None, kind="pointer", label=str(p.get("region") or "").replace("pt:", "").replace("_", " "),
                           detail="The user's pointer moves there"))
    events += sound_events(ep, dur)
    events += [dict(t=x["start"], t_end=x["end"], kind="call", label="Speech insert",
                    detail='The user simulator\'s random filler insert: "%s"' % x["text"]) for x in inserts]
    for e in ep.ev("silence_note", "silence_nudge", "user_silence_note", "user_silence_nudge"):
        events.append(dict(t=r3(e.get("t_mono")), t_end=None, kind="call", label="Silence nudge" if "nudge" in e.get("kind", "") else "Silence note",
                           detail=nd((e.get("payload") or {}).get("text") or "")))
    events += [dict(t=r3(e.get("t_mono")), t_end=None, kind="call", label="Agent interrupted", detail="The user's voice cut the agent off")
               for e in ep.ev("server_interrupted") if e.get("t_mono") is not None]
    end_reason = str(ep.meta.get("end_reason") or "")
    end_words = (reach.get("end") or {}).get("words") or END_WORDS.get(end_reason, end_reason.replace("_", " "))
    events.append(dict(t=dur, t_end=None, kind="call", label="Call end", detail=cap1(end_words)))

    # ---- stages and rubrics with the evidence of each check part
    st_doc = {s.get("id"): s for s in doc.get("stages") or []}
    rb_doc = {r.get("id"): r for r in (doc.get("evaluation") or {}).get("rubrics") or []}
    checks = []
    for k in sorted([k for k in res if re.fullmatch(r"(ST|R)\d+", k)], key=lambda k: (k.startswith("R"), int(re.sub(r"\D", "", k)))):
        x = res[k]
        kind = "stage" if k.startswith("ST") else "cue"
        it = items.get(k, {})
        if x.get("valid") is False:
            default = None
        elif x.get("applicable") is False:
            default = NA
        else:
            default = None if x.get("pass") is None else (YES if x.get("pass") else NO)
        v = it.get("verdict") if it.get("verdict") in (YES, NO, NA) else default
        evid = []
        for part in x.get("parts") or []:
            e = part.get("evidence") or {}
            if e.get("rows"):
                evid.append(evidence_block("%s: %s" % (part.get("part", "").replace("_", " "), "holds" if part.get("pass") else "does not hold"),
                                           e.get("rows"), e.get("model_label"), e.get("truth_label"), e.get("moments") or []))
            else:
                evid.append(evidence_block(part.get("part", "").replace("_", " "), [dict(key=part.get("part"), model=part.get("note"),
                                                                                       truth="holds", same=part.get("pass"))]))
        scope = ""
        if kind == "stage":
            own = x.get("check_pass")
            scope = "Own check (this stage's own change): %s" % ("holds" if own else "does not hold") if own is not None else ""
            if x.get("cascade_from"):
                scope += "; fails because %s does not hold" % ", ".join(x["cascade_from"])
        elif x.get("not_applicable") == "cascade":
            scope = "Not applicable: its stage %s did not hold (the rubric reads what that stage makes)" % ", ".join(x.get("cascade_from") or [])
        name = (st_doc.get(k) or rb_doc.get(k) or {}).get("name") or it.get("name") or k
        what = _check_words((st_doc.get(k) or rb_doc.get(k) or {}).get("check"))
        note = it.get("note") or x.get("note")
        if x.get("valid") is False:
            note = "Harness failure, not scored: %s" % (x.get("reason") or "")
        checks.append(check(k, kind, name, v, not_reached=bool(it.get("not_reached")), note=note, what=what, evidence=evid, scope=scope,
                            extra=dict(harness_failure=x.get("valid") is False)))

    # ---- media: the screen video the world's builder made
    vm = (tl.get("media") or {}).get("video") or {}
    vfile = page / str(vm.get("file") or "episode.mp4")
    media = dict(video=vfile if vfile.is_file() else None, kind="screen",
                 label="Screen recording, %s fps captures" % vm.get("fps") if vm.get("fps") else "Screen recording",
                 poster=page / str(vm.get("poster") or "poster.jpg"), thumbs=page / "thumbs" if (page / "thumbs").is_dir() else None,
                 agent_frames=None, source="the desktop captures with both voices")
    voices = ((tl.get("media") or {}).get("audio") or {}).get("env")

    sp = spend_block(ep)
    m = models(ep)
    settings = dep.get("settings") or {}
    texts = []
    for path in ((dep.get("prompts") or {}).get("files") or {}):
        p = Path(path)
        if p.is_file():
            texts.append(dict(name=p.name, source=rel_source(p), text=p.read_text()))
    # ComputerUseWorld's own extra: the app's last screens the agent saw (keyframes of the VM desktop)
    kf = sorted((calc / "frames" / "keyframes").glob("*.jpg"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    pr = sm.get("popups_raised") or {}
    return dict(
        world=WORLD, world_label="ComputerUseWorld", call=call_dir.name, scenario=scenario,
        title="%s: %s" % (ep.label or call_dir.name, cap1(doc.get("title") or scenario)), level=str(doc.get("level") or ""),
        settings_label=str(ep.settings_label or call_dir.parts[-2]), mode=str((dep.get("prompts") or {}).get("mode") or "audio_visual"),
        agent_model=str(m.get("agent") or ""), user_model=str(m.get("user") or ""), duration_s=dur,
        end=dict(reason=end_reason, words=end_words, side=(reach.get("end") or {}).get("side")),
        cost_usd=fnum(sp.get("usd")) if sp.get("available") else None, cost_note=str(sp.get("source") or ""),
        void=bool(reach.get("void")), void_reasons=[nd(x) for x in reach.get("void_reasons") or []],
        checks=checks, turns=turns, tools=tools, frames=frames, front=[], events=sorted(events, key=lambda x: x["t"] or 0),
        voices=voices, media=media,
        settings=[["Settings label", ep.settings_label]] + [[k.replace("_", " "), "on" if v is True else ("off" if v is False else v)]
                                                            for k, v in settings.items() if not isinstance(v, (dict, list))],
        record_dir=calc, voice_record_dir=calc,
        scenario_text=dict(name=sfile.name, source=rel_source(sfile), text=sfile.read_text(), mode="audio_visual") if sfile else None,
        texts=texts, evaluation_source="%s: stages and evaluation; results from post/evaluation.json" % (sfile.name if sfile else scenario),
        sources=dict(user_text=usrc, agent_text=asrc), lanes={},
        extras=dict(keyframes=kf[-4:], popups=pr.get("popups") or []),
        old_page=page / "index.html",
    )
