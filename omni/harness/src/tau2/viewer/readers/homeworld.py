# the universal viewer's HomeWorld reader (record/, score/, page/ media of one call)
"""HomeWorld call: ``<call>/record`` (transcript.jsonl, tool_calls.jsonl, sent.jsonl, gaze.jsonl, events.jsonl,
world_events.jsonl, user_plot.jsonl, setup.json, outcome.json, stages.json with its reach block), ``<call>/score``
(stages_rescore.json when re-scored, pilot_row.json), the smooth walk render ``<call>/replay/replay.mp4`` and the media
the world's builder made in ``<call>/page`` (call.mp4, poster.jpg, thumbs/, agent_frames.mp4 while rendering)."""

from __future__ import annotations

from pathlib import Path

from tau2.viewer.common import (NA, NO, YES, check, evidence_block, fnum, jl, jload, money, nd, r3, reach_items,
                                rel_source, scenario_file, short, tile, verdict_of, yload)

WORLD = "homeworld"
MODELS = {"pilot_gemini": "gemini-3.8-live", "gemini": "gemini-3.8-live", "gptrt": "GPT-Realtime 2.1",
          "gptlive": "GPT Live (gpt-live-1 + Astra)", "qwen": "Qwen3-Omni", "a1": "A1 open cascade", "a2": "A2 closed cascade"}
MOVE_WORDS = {"opener": "opens", "ask": "asks", "correct": "corrects", "giveup": "gives up", "react": "accepts", "close": "closes"}
CUE_KIND = {"notify_distractor": ("popup", "seen, ignore"), "notify_useful": ("popup", "seen, act on it"),
            "room_noise": ("sound", "heard, ignore"), "change_of_mind": ("call", "heard, act on it"),
            "user_points": ("pointer", "seen, act on it")}
RENDER_S_PER_CALL_S = 6.0  # THOR on the CPU, 3 workers (HomeWorld's make_viewer_page.py)


def model_of(call: str, setup: dict) -> str:
    for k, v in MODELS.items():
        if call.startswith(k):
            return v
    return str(setup.get("agent_model") or call)


def _state_words(st: dict) -> str:
    keys = ("on", "open", "speed", "playing", "track", "volume", "mode", "temperature", "level", "plugged")
    return ", ".join("%s %s" % (k, st[k]) for k in keys if k in st and st[k] not in (None, "")) or "off"


def read(call_dir: Path) -> dict:
    rec = call_dir / "record"
    setup = jload(rec / "setup.json", {}) or {}
    outcome = jload(rec / "outcome.json", {}) or {}
    task = setup.get("scenario") or call_dir.parts[-3]
    sfile = scenario_file(WORLD, task)
    doc = (yload(sfile, {}) if sfile else {}) or {}
    rescore = call_dir / "score" / "stages_rescore.json"
    res = jload(rescore if rescore.is_file() else rec / "stages.json", {}) or {}
    reach = res.get("reach") or {}
    items = reach_items(reach)

    trans = jl(rec / "transcript.jsonl")
    tcalls = jl(rec / "tool_calls.jsonl")
    ends = [fnum(x.get("t1")) or 0 for x in trans] + [fnum(t.get("t")) or 0 for t in tcalls]
    dur = round(max(ends) + 3.0, 3) if ends else float(outcome.get("episode_s") or 60.0)

    turns = [dict(side="user" if x.get("speaker") == "user" else "agent", start=r3(x.get("t0")), end=r3(x.get("t1")),
                  text=nd(x.get("text"))) for x in trans if str(x.get("text") or "").strip()]
    tools = []
    for t in tcalls:
        r = t.get("result")
        bad = isinstance(r, dict) and (r.get("ok") is False or "error" in r)
        args = ", ".join("%s=%s" % (k, v) for k, v in (t.get("args") or {}).items())
        tools.append(dict(side="agent", t=r3(t.get("t")), t_end=r3(t.get("t_reply") or t.get("t")), name=str(t.get("name")),
                          args=nd(args), status="failed" if bad else "done", held=False, vision=t.get("name") == "zoom",
                          receipt=nd(short(r, 400)) if r is not None else ""))
    frames = [r3(f.get("t")) for f in jl(rec / "sent.jsonl") if f.get("kind") == "frame" and f.get("t") is not None]
    front, cur = [], None
    for g in jl(rec / "gaze.jsonl"):
        w = g.get("winner") or ""
        if cur and cur["label"] == w:
            cur["t_end"] = g["t"]
            continue
        if cur and cur["label"] and cur["t_end"] - cur["t"] >= 0.4:
            front.append(cur)
        cur = {"t": g["t"], "t_end": g["t"] + 0.2, "label": w, "detail": "the camera is pointed at " + w}
    if cur and cur["label"]:
        front.append(cur)
    events = []
    for p in jl(rec / "user_plot.jsonl"):
        if p.get("kind") in ("opener",):
            continue
        what = MOVE_WORDS.get(p.get("kind"), p.get("kind"))
        events.append(dict(t=r3(p.get("t")), t_end=None, kind="pointer" if p.get("kind") == "ask" else "call",
                           label="user %s" % what + (" (%s)" % p["ask"] if p.get("ask") else ""),
                           detail=nd("%s. Why: %s" % (p.get("text") or "(nothing said)", p.get("why") or ""))))
    for e in jl(rec / "events.jsonl"):
        if e.get("kind") == "cue":
            k, how = CUE_KIND.get(str(e.get("cue_type")), ("popup", str(e.get("cue_type"))))
            events.append(dict(t=r3(e.get("t")), t_end=e.get("t_end"), kind=k, label="Cue (%s): %s" % (how, e.get("id")),
                               detail=nd(e.get("text") or e.get("says") or e.get("instruction") or e.get("cue_type"))))
        elif e.get("kind") in ("silence_note", "silence_nudge"):
            events.append(dict(t=r3(e.get("t")), t_end=None, kind="call",
                               label="Silence note" if e["kind"] == "silence_note" else "Silence nudge", detail=nd(e.get("text"))))
    for e in jl(rec / "world_events.jsonl"):
        if (fnum(e.get("t")) or 0) > 0 and e.get("source") not in ("setup", "placement"):
            events.append(dict(t=r3(e.get("t")), t_end=None, kind="popup", label="%s %s %s" % (e.get("device_id"), e.get("field"), e.get("new")),
                               detail=nd("source: %s" % e.get("source"))))
    end_words = (reach.get("end") or {}).get("words") or str(outcome.get("ended_by") or "").replace("_", " ")
    events.append(dict(t=dur, t_end=None, kind="call", label="Call end", detail=nd(end_words)))

    # ---- stages and cues: the scenario's names, the scorer's verdicts, the reach rule's not-reached notes
    checks = []
    for s in res.get("stages") or []:
        it = items.get(s["id"], {})
        v = verdict_of(it, YES if s.get("passed") else NO)
        rows = [dict(key="the stage's own check (its own device change)", model="held" if s.get("own_check") else "did not hold",
                     truth="holds", same=bool(s.get("own_check")))]
        if s.get("asked") is not None:
            rows.append(dict(key="the user asked for it", model="yes" if s.get("asked") else "no", truth="yes", same=bool(s.get("asked"))))
        pb = s.get("put_back") or {}
        for dev, d in (pb.get("per_device") or {}).items():
            rows.append(dict(key="%s put back how it was" % dev, model="back" if pb.get("back") else "not back",
                             truth="back as at the start", same=bool(pb.get("back"))))
        if s.get("user_outcome"):
            rows.append(dict(key="the user's own reading", model=str(s.get("user_outcome")).replace("_", " "), truth="first try", same=None))
        scope = "Scored on this stage's own change" + (" (independent stages)" if res.get("stage_scoring") == "independent" else "")
        checks.append(check(s["id"], "stage", s.get("name") or it.get("name"), v, not_reached=bool(it.get("not_reached") or s.get("not_reached")),
                            note=it.get("note") or s.get("note") or "", what=s.get("name"), scope=scope,
                            evidence=[evidence_block("Stage %s" % s["id"], rows, "In this call", "Ground truth")]))
    for r in res.get("rubrics") or []:
        it = items.get(r["id"], {})
        v = verdict_of(it, NA if r.get("applies") is False else (YES if r.get("yes") else NO))
        rows = [dict(key="the cue %s fired (%s)" % (r.get("cue"), r.get("cue_type")), model="yes" if r.get("reached") else "no",
                     truth="yes", same=bool(r.get("reached"))),
                dict(key="what the agent did", model=r.get("note") or ("yes" if r.get("yes") else "no"), truth=r.get("name"),
                     same=bool(r.get("yes")) if r.get("reached") else False)]
        checks.append(check(r["id"], "cue", r.get("name") or it.get("name"), v, not_reached=bool(it.get("not_reached")),
                            note=it.get("note") or r.get("note"), what=r.get("name"),
                            scope="Cue of %s" % r["stage"] if r.get("stage") else "",
                            evidence=[evidence_block("Cue %s" % r["id"], rows, "In this call", "Ground truth")]))

    # ---- media: the smooth walk, or the rendering card with the agent's frames
    page = call_dir / "page"
    smooth = (call_dir / "replay" / "replay.mp4").is_file() and not (page / "agent_frames.mp4").is_file()
    eta = int(dur * RENDER_S_PER_CALL_S / 60) + 2
    media = dict(video=page / "call.mp4" if (page / "call.mp4").is_file() else None,
                 kind="smooth" if smooth else "rendering", label="Smooth walk, 24 fps" if smooth else "Rendering the smooth walk",
                 poster=page / "poster.jpg", thumbs=page / "thumbs" if (page / "thumbs").is_dir() else None,
                 agent_frames=page / "agent_frames.mp4" if (page / "agent_frames.mp4").is_file() else None,
                 eta_min=None if smooth else eta, source="replay/replay.mp4 with both voices" if smooth else "still card over the call's sound")

    cost = outcome.get("spend_usd_total_this_run")
    if cost is None:
        cost = outcome.get("spend_usd") or outcome.get("gemini_usd")
    settings = setup.get("settings") or {}
    texts = []
    man = ((setup.get("prompts") or {}).get("manifest") or {}).get("files") or {}
    for path in man:
        p = Path(path)
        if p.is_file():
            import re

            texts.append(dict(name=p.name, source=rel_source(p), text=re.sub(r"<!--.*?-->\s*", "", p.read_text(), flags=re.S)))
    if (rec / "gemini_setup.json").is_file():
        texts.append(dict(name="gemini_setup.json", source="record/gemini_setup.json", text=(rec / "gemini_setup.json").read_text()[:20000]))

    # ---- HomeWorld's own extra: device states at the start and at the end, and the put-back notes
    start = res.get("start") or {}
    final = {}
    for e in jl(rec / "world_events.jsonl"):
        if e.get("device_id") and e.get("field"):
            final.setdefault(e["device_id"], {})[e["field"]] = e.get("new")
    devices = []
    for dev, st in start.items():
        if not isinstance(st, dict):
            continue
        end = dict(st)
        end.update(final.get(dev) or {})
        devices.append(dict(device=dev, start=_state_words(st), end=_state_words(end), changed=end != st))
    put_back = [dict(stage=s["id"], devices=", ".join((s.get("put_back") or {}).get("devices") or []),
                     back=bool((s.get("put_back") or {}).get("back")), note=nd(s.get("note") or ""))
                for s in res.get("stages") or [] if s.get("put_back")]

    return dict(
        world=WORLD, world_label="HomeWorld", call=call_dir.name, scenario=task,
        title="%s: %s" % (call_dir.name, doc.get("title") or task), level=("%s %s" % (doc.get("family", ""), doc.get("level", ""))).strip(),
        settings_label=str(setup.get("settings_label") or call_dir.parts[-2]), mode="audio_visual" if settings.get("audio_visual", True) else "voice",
        agent_model=model_of(call_dir.name, setup), user_model=str(setup.get("user_model") or ""),
        duration_s=dur, end=dict(reason=str(outcome.get("ended_by") or ""), words=end_words, side=(reach.get("end") or {}).get("side")),
        cost_usd=fnum(cost), cost_note="outcome.json spend_usd_total_this_run (agent %s USD)" % outcome.get("gemini_usd") if cost is not None else "",
        void=bool(reach.get("void")), void_reasons=[nd(x) for x in reach.get("void_reasons") or []],
        checks=checks, turns=sorted(turns, key=lambda x: x["start"] or 0), tools=tools, frames=frames, front=front,
        events=sorted(events, key=lambda x: x["t"] or 0), voices=None, media=media,
        settings=[["Settings label", setup.get("settings_label")], ["Video to the agent", "%s fps" % settings.get("video_fps", "")],
                  ["Zoom", "on" if settings.get("zoom") else "off"], ["Agent voice", settings.get("voice")],
                  ["Max call", "%s s" % settings.get("max_call_s", "")], ["Tools", ", ".join(settings.get("tools") or [])]],
        record_dir=rec, scenario_text=dict(name=sfile.name, source=rel_source(sfile), text=sfile.read_text(), mode="audio_visual") if sfile else None,
        texts=texts, evaluation_source="%s: stages and cues; results from %s" % (sfile.name if sfile else task,
                                                                                    "score/stages_rescore.json" if rescore.is_file() else "record/stages.json"),
        lanes={"front": "Camera on"},
        extras=dict(devices=devices, put_back=put_back),
        old_page=page / "index.html",
    )
