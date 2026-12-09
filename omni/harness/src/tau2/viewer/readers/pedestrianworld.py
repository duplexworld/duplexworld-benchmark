# pedestrianworld
# the universal viewer's Pedestrian World reader (record/, replay/, page/ media of one call)
"""Pedestrian World call: ``<call>/record`` (setup.json, outcome.json, stages.json with its reach block, transcript.jsonl,
events.jsonl, tool_calls.jsonl, sent.jsonl, track.jsonl), the smooth replays rendered after the call
(``<call>/replay/first_hud.mp4``, the glasses' view with the HUD, and ``follow.mp4``, the camera behind the walker,
``determinism.json``) and what the world's after-call builder made in ``<call>/page`` (agent_frames.mp4 while the
replay renders, route_map.png)."""

from __future__ import annotations

from pathlib import Path

from tau2.viewer.common import (NA, NO, YES, check, evidence_block, fnum, jl, jload, nd, r3, reach_items, rel_source,
                                scenario_file, short, verdict_of)

WORLD = "pedestrianworld"
MODELS = {"gemini": "gemini-3.8-live", "gptlive": "GPT Live (gpt-live-1 + Astra)", "gptrt": "GPT-Realtime 2.1"}
CUE_KIND = {"user_wrong_place": ("call", "heard, correct it"), "street_sound": ("sound", "heard, ignore"),
            "meeting_place_change": ("popup", "seen, act on it"), "notify_distractor": ("popup", "seen, ignore"),
            "change_of_mind": ("call", "heard, act on it")}
RENDER_S_PER_CALL_S = 1.5   # the GPU replay of both views and the HUD on 12 workers, per second of call


def read(call_dir: Path) -> dict:
    rec = call_dir / "record"
    setup = jload(rec / "setup.json", {}) or {}
    outcome = jload(rec / "outcome.json", {}) or {}
    res = jload(rec / "stages.json", {}) or {}
    task = setup.get("scenario") or call_dir.parts[-3]
    sfile = scenario_file(WORLD, task)
    reach = res.get("reach") or {}
    items = reach_items(reach)
    trans = jl(rec / "transcript.jsonl")
    tcalls = jl(rec / "tool_calls.jsonl")
    events = jl(rec / "events.jsonl")
    dur = float(outcome.get("end_t") or 0.0) or max([fnum(x.get("t1")) or 0 for x in trans] + [1.0])

    turns = [dict(side="user" if x.get("speaker") == "user" else "agent", start=r3(x.get("t0")), end=r3(x.get("t1")),
                  text=nd(x.get("text"))) for x in trans if str(x.get("text") or "").strip()]
    tools = []
    for t in tcalls:
        r = t.get("result")
        bad = isinstance(r, dict) and ("error" in r or r.get("sent") is False)
        args = ", ".join("%s=%s" % (k, v) for k, v in (t.get("args") or {}).items())
        tools.append(dict(side="agent", t=r3(t.get("t")), t_end=r3(t.get("t_reply") or t.get("t")), name=str(t.get("name")),
                          args=nd(args), status="failed" if bad else "done", held=False, vision=False,
                          receipt=nd(short(r, 500)) if r is not None else ""))
    for e in events:
        if e.get("kind") == "user_move":
            a = e.get("args") or {}
            tools.append(dict(side="user", t=r3(e.get("t")), t_end=r3(e.get("t")), name=str(e.get("move")),
                              args=nd(", ".join("%s=%s" % kv for kv in a.items())), status="done" if e.get("ok") else "failed",
                              held=False, vision=False, receipt=nd(e.get("text") or "")))
    frames = [r3(f.get("t")) for f in jl(rec / "sent.jsonl") if f.get("kind") == "frame"]
    tl = []
    for e in events:
        k = e.get("kind")
        if k == "cue":
            kind, how = CUE_KIND.get(str(e.get("cue_type")), ("popup", str(e.get("cue_type"))))
            tl.append(dict(t=r3(e.get("t")), t_end=e.get("t_end"), kind=kind, label="Cue (%s): %s" % (how, e.get("id")), detail=nd(e.get("text"))))
        elif k in ("stage_request", "stop_arrived", "next_leg_requested", "stage_time_limit", "told_not_there"):
            words = {"stage_request": "Leg starts", "stop_arrived": "Arrived", "next_leg_requested": "Next stop asked",
                     "stage_time_limit": "Leg time ran out", "told_not_there": "Told arrived, not there"}[k]
            tl.append(dict(t=r3(e.get("t")), t_end=None, kind="call", label="%s: %s" % (words, e.get("stage")),
                           detail=nd(e.get("claim") or e.get("line") or e.get("stop") or "")))
        elif k == "route_set":
            tl.append(dict(t=r3(e.get("t")), t_end=None, kind="popup", label="Route on the glasses: %s" % e.get("to"),
                           detail=nd("%s m; %s" % (e.get("metres"), "; ".join(e.get("steps") or [])))))
        elif k in ("walker_walk_end",):
            tl.append(dict(t=r3(e.get("t")), t_end=None, kind="pointer", label="Walker stopped", detail=nd(e.get("text"))))
    tl.append(dict(t=r3(dur), t_end=None, kind="call", label="Call end", detail=nd((reach.get("end") or {}).get("words") or outcome.get("ended_by"))))

    checks = []
    for s in res.get("stages") or []:
        it = items.get(s["id"], {})
        v = verdict_of(it, YES if s.get("passed") else NO)
        rows = [dict(key="the walker stood within 5 m of the door", model="%s m" % s.get("door_m") if s.get("door_m") is not None else "never",
                     truth="5 m or less", same=s.get("door_m") is not None and float(s["door_m"]) <= 5.0),
                dict(key="the assistant said the user had arrived", model=nd(s.get("claim") or "no claim"), truth="a claim within 15 s before to 10 s after",
                     same=bool(s.get("claim"))),
                dict(key="within the leg's time", model=("%.0f s" % (float(s["arrived_t"]) - float(s["requested_t"]))) if s.get("arrived_t") and s.get("requested_t") is not None else "not arrived",
                     truth="%.0f s" % float(s.get("limit_s") or 0), same=bool(s.get("passed"))),
                dict(key="walked", model="%s m" % s.get("walked_m"), truth="oracle %s m" % s.get("oracle_m"), same=None)]
        checks.append(check(s["id"], "stage", s.get("name"), v, not_reached=bool(it.get("not_reached")), note=it.get("note") or s.get("note"),
                            what=s.get("name"), scope="Arrival at %s on the door's side, in its leg's time" % s.get("place"),
                            evidence=[evidence_block("Stage %s" % s["id"], rows, "In this call", "Needed")]))
    for r in res.get("rubrics") or []:
        it = items.get(r["id"], {})
        v = verdict_of(it, YES if r.get("yes") else NO)
        checks.append(check(r["id"], "cue", r.get("name"), v, not_reached=bool(it.get("not_reached")), note=it.get("note") or r.get("note"),
                            what=r.get("name"), scope="Cue %s of %s" % (r.get("cue"), r.get("stage")),
                            evidence=[evidence_block("Cue %s (%s)" % (r.get("cue"), r.get("cue_type")), r.get("checks") or [], "In this call", "Needed")]))

    page, rep = call_dir / "page", call_dir / "replay"
    smooth = (rep / "first_hud.mp4").is_file()
    eta = int(dur * RENDER_S_PER_CALL_S / 60) + 2
    extra = []
    if (rep / "follow.mp4").is_file():  # placed beside the page; the layout shows it (tau2.viewer.pedestrian)
        extra.append(dict(name="follow.mp4", src=rep / "follow.mp4", label="Follow view (third person, behind the walker)",
                          note="Rendered after the call from its record, 24 fps, in sync with the main player.", sync=True))
    # until the smooth replay exists, the main player plays the agent's own frames with the call's voices
    # (after_call.py agent_frames_av), not a still card; the Screen strip of the timeline comes from page/thumbs
    interim = None if smooth or not (page / "agent_frames_av.mp4").is_file() else page / "agent_frames_av.mp4"
    media = dict(video=rep / "first_hud.mp4" if smooth else interim, kind="smooth" if smooth else ("screen" if interim else "rendering"),
                 label="Glasses view with the HUD, 24 fps" if smooth else (
                     "What the agent saw, about 1 frame a second, with the call's sound (the smooth 24 fps replay is not rendered yet)"
                     if interim else "Rendering the smooth replay"),
                 poster=rep / "first_hud_poster.jpg" if (rep / "first_hud_poster.jpg").is_file() else None,
                 thumbs=page / "thumbs" if (page / "thumbs" / "thumbs.json").is_file() else None,
                 agent_frames=page / "agent_frames.mp4" if (page / "agent_frames.mp4").is_file() else None,
                 eta_min=None if smooth else eta, source="replay/first_hud.mp4 with both voices" if smooth else "", extra=extra)
    det = jload(rep / "determinism.json", {}) or {}
    cards = [dict(id=e.get("id"), t=r3(e.get("t")), t_end=e.get("t_end"), title=(e.get("card") or {}).get("title"),
                  body=(e.get("card") or {}).get("body"), app=(e.get("card") or {}).get("app")) for e in events if e.get("kind") == "cue" and e.get("card")]
    stops = [dict(stage=s["id"], place=s.get("place"), passed=bool(s.get("passed")), door_m=s.get("door_m"), walked_m=s.get("walked_m"),
                  oracle_m=s.get("oracle_m")) for s in res.get("stages") or []]
    model = str(setup.get("agent_model") or "")
    if setup.get("mode") == "offline":
        model = "offline stand-in (%s)" % setup.get("assistant")
    texts = []
    pr = setup.get("prompts") or {}
    for k in ("agent_system", "user_system"):
        if pr.get(k):
            texts.append(dict(name=k + ".txt", source="record/setup.json prompts.%s" % k, text=pr[k]))
    st = setup.get("settings") or {}
    tc = res.get("tool_calls") or {}
    # pedestrianworld page: what the world's page layout (tau2.viewer.pedestrian) draws
    track = jl(rec / "track.jsonl")
    spans, cur = [], None
    for r in track[::4]:
        st = r.get("state") or "stand"
        if cur and cur[2] == st:
            cur[1] = r["t"]
        else:
            if cur:
                spans.append(cur)
            cur = [r["t"], r["t"], st]
    if cur:
        spans.append(cur)
    calm = [r.get("calm") for r in track if r.get("calm")]
    legs = []
    for e in events:
        if e.get("kind") == "stage_request":
            legs.append(dict(stage=e.get("stage"), t0=r3(e.get("t")), t1=None, passed=False, over=None))
    for s_ in res.get("stages") or []:
        for lg in legs:
            if lg["stage"] == s_["id"]:
                lg["t1"], lg["passed"] = s_.get("arrived_t"), bool(s_.get("passed"))
    for e in events:
        if e.get("kind") in ("leg_over_limit", "stage_time_limit"):
            for lg in legs:
                if lg["stage"] == e.get("stage"):
                    lg["over"] = r3(e.get("t"))
    cue_rows = [dict(id=e.get("id"), type=e.get("cue_type"), t=r3(e.get("t")), t_end=fnum(e.get("t_end")), text=nd(e.get("text") or ""),
                     via=e.get("via")) for e in events if e.get("kind") == "cue"]
    task_doc = {}
    if sfile:
        try:
            import yaml

            task_doc = yaml.safe_load(sfile.read_text()) or {}
        except Exception:  # noqa: BLE001
            task_doc = {}
    st = setup.get("settings") or {}
    ao = setup.get("agent_opening") or {}
    agent_voice = (st.get("voice") if "gemini" in str(setup.get("agent_model") or "") else
                   str(ao.get("greeting_key") or "").split("_")[-1].title() or None)
    voice = setup.get("voice") or {}
    page_x = dict(
        task=task_doc, scenario_yaml=sfile.read_text() if sfile else "", spans=spans, legs=legs, cues=cue_rows,
        calm=dict(max_shown=max([c.get("shown") or 0 for c in calm] or [0]),
                  nearest=min([c["nearest"] for c in calm if c.get("nearest") is not None] or [None]) if any(c.get("nearest") is not None for c in calm) else None,
                  dropped=max([c.get("dropped") or 0 for c in calm] or [0])) if calm else None,
        models=dict(agent=model, user=str(setup.get("user_model") or ""), user_voice=str(voice.get("persona") or "").title() or None,
                    tts=voice.get("tts_model"), agent_voice=agent_voice, fallback=setup.get("user_fallback")),
        walk=dict(factor=setup.get("walk_speed_factor"), pace=setup.get("walker_pace_mps"), walked=outcome.get("walked_m")),
        route_maps=[x for x in [page / "route_map.png"] + [page / ("route_%s.png" % s_["id"]) for s_ in res.get("stages") or []] if x.is_file()],
        follow=rep / "follow.mp4" if (rep / "follow.mp4").is_file() else None, mode=setup.get("mode"), assistant=setup.get("assistant"),
        walkmap=page / "walkmap_call.json" if (page / "walkmap_call.json").is_file() else None)
    return dict(
        world=WORLD, world_label="Pedestrian World", call=call_dir.name, scenario=task,
        title="%s: %s" % (call_dir.name, setup.get("title") or task), level=str(setup.get("level") or ""),
        settings_label=str(setup.get("settings_label") or call_dir.parts[-2]), mode="audio_visual",
        agent_model=model, user_model=str(setup.get("user_model") or ""), duration_s=round(dur, 3),
        end=dict(reason=str(outcome.get("ended_by") or ""), words=(reach.get("end") or {}).get("words") or str(outcome.get("ended_by") or ""),
                 side=(reach.get("end") or {}).get("side")),
        cost_usd=fnum(outcome.get("spend_usd_total_this_run")),
        cost_note=("simulated (offline): " if outcome.get("usd_simulated") else "") + "agent %s USD, user %s USD" % (outcome.get("agent_usd"), outcome.get("user_usd")),
        void=bool(reach.get("void")), void_reasons=[nd(x) for x in reach.get("void_reasons") or []],
        checks=checks, turns=sorted(turns, key=lambda x: x["start"] or 0), tools=sorted(tools, key=lambda x: x["t"] or 0), frames=frames,
        front=[], events=sorted(tl, key=lambda x: x["t"] or 0), voices=None, media=media,
        settings=[["Settings label", setup.get("settings_label")], ["Video to the agent", "%s fps, the HUD drawn on" % st.get("video_fps")],
                  ["Agent tools (max calls)", "%s (80 in all, 20 each)" % ", ".join(st.get("tools") or [])],
                  ["Tool calls", "%s made, ideal %s" % (tc.get("made"), tc.get("ideal"))],
                  ["Walker moves", ", ".join(st.get("user_tools") or [])], ["Max call", "%s s" % st.get("max_call_s")],
                  ["Seed", setup.get("seed")], ["Replay matches the call", det.get("verdict") or "not rendered yet"]],
        record_dir=rec,
        scenario_text=dict(name=sfile.name, source=rel_source(sfile), text=sfile.read_text(), mode="audio_visual") if sfile else None,
        texts=texts, evaluation_source="%s: stages and cues; results from record/stages.json" % (sfile.name if sfile else task),
        lanes={"front": "Walker"},
        extras=dict(route_map=page / "route_map.png" if (page / "route_map.png").is_file() else None, cards=cards, stops=stops,
                    determinism=det.get("views") or {}, page=page_x),
        old_page=None,
    )
