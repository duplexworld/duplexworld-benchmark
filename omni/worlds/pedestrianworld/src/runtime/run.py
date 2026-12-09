# Pedestrian world's harness entry (replaces the stub that refused calls): build one call, run it, write its record, score it
"""Run one Pedestrian world call and write ``<experiments>/scenarios/<task>/<settings label>/<name>/record``.

``run(world, scenario, settings, live=False, name=None, **options)`` is the world's entry (``config/world.yaml``
world.entry), called by the harness's ``tau2.worlds.run_call`` and by ``scripts/run_call.py``.

Offline (the default, nothing billed): the city in its hidden browser as in a live call, a stand-in assistant behind
the offline Live wire (``--assistant perfect`` or ``silent``), the user's moves from the stand-in, tones for both
voices. Live (``--live``, billed, needs the go-ahead): Gemini 3.8 Live, or GPT Live on its local bridge
(``--model gpt-live-1-azastra-medium``), the user's lines and moves from GPT-6 Luna on Azure (GPT-6 Astra as the
fallback), the user's voice Jessica on ElevenLabs (``tau2.user.voices``). Keys are read only at run time and never
printed.
"""
from __future__ import annotations

import tempfile
import argparse
import asyncio
import json
import os
import sys
import time
import wave
from pathlib import Path
from typing import Any, Mapping, Optional

import numpy as np

from tau2.worlds import WorldError

TICK_HZ = 24
DEFAULTS = dict(out=None, overwrite=False, assistant="perfect", user_sim=None, speed=1.0, model=None, bridge_port=None,
                seed=None, max_call_s=None, ledger_cap_usd=None, persona=None, render=True, page=True, stop_usd=None, publish=None, text=False,
                text_model=None, text_effort=None, text_only=False, nav_push=False, walk_poll_s=None)


def _world_path(world: Any, key: str) -> Optional[Path]:
    from pedestrianworld.sim.paths import world_path

    return world_path(world, key)


def _ledger_total(path: Path) -> float:
    total = 0.0
    if path and path.exists():
        for ln in path.read_text().splitlines()[1:]:
            try:
                total += float(ln.split("\t")[2])
            except (IndexError, ValueError):
                pass
    return total


def _ledger_runs(path: Path, prefix: str = "pedestrianworld:") -> int:
    """ merge: the billed runs in the ledger, each stage tag (``pedestrianworld:<task>:<name>``) once."""
    runs = set()
    if path and path.exists():
        for ln in path.read_text().splitlines()[1:]:
            tag = ln.split("\t")[0]
            if tag.startswith(prefix):
                runs.add(tag)
    return len(runs)


def live_setup(cfg: dict, model: str, tools: list, system_text: str) -> dict:
    """The Gemini Live setup of a call (Smart home world's ``live_setup``, Pedestrian world's settings): audio out, video in
 at the configured resolution, both transcriptions, the server's voice activity detection, context compression."""
    from tau2.worlds import to_gemini

    gen = {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": cfg.get("voice") or "Kore"}}},
           "mediaResolution": cfg.get("media_resolution") or "MEDIA_RESOLUTION_HIGH"}
    if str(model).removeprefix("models/") == "gemini-4-live":  # Gemini 4 Live: thinking level HIGH, sent explicitly
        gen["thinkingConfig"] = {"thinkingLevel": "HIGH"}
    s: dict = {"model": model, "generationConfig": gen, "systemInstruction": {"parts": [{"text": system_text}]},
               "tools": to_gemini(tools), "outputAudioTranscription": {}, "inputAudioTranscription": {}}
    v = cfg.get("vad") or {}
    s["realtimeInputConfig"] = {
        "automaticActivityDetection": {"disabled": False, "startOfSpeechSensitivity": v.get("start_sensitivity", "START_SENSITIVITY_HIGH"),
                                       "endOfSpeechSensitivity": v.get("end_sensitivity", "END_SENSITIVITY_HIGH"),
                                       "prefixPaddingMs": int(v.get("prefix_padding_ms", 100)),
                                       "silenceDurationMs": int(v.get("silence_duration_ms", 600))},
        "activityHandling": "START_OF_ACTIVITY_INTERRUPTS", "turnCoverage": "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO"}
    if str(model).removeprefix("models/") == "gemini-4-live":  # NON_BLOCKING only (the world's tools are declared BLOCKING otherwise)
        for _t in s["tools"]:
            for _f in _t.get("functionDeclarations") or []:
                _f["behavior"] = "NON_BLOCKING"
    c = cfg.get("compression")
    if c:
        s["contextWindowCompression"] = {"triggerTokens": int(c["trigger_tokens"]), "slidingWindow": {"targetTokens": int(c["target_tokens"])}}
    return {"setup": s}


def street_sounds(world: Any, task: Any, user_voice_id: str, fake: bool) -> tuple:
    """The street sounds the task's A2 cues play: manifest rows (for the voice preflight) and their samples. A rendered
 line is ``data/street_sounds/<file>`` (``scripts/render_street_sounds.py``, billed, once); offline, a missing one
 is a stand-in (a voiced noise of the line's length, never a voice), marked so in the record."""
    from tau2.user import voices as V

    man_p = world.path("data", "street_sounds", "sounds.json")
    man = {r["id"]: r for r in json.loads(man_p.read_text())} if man_p.is_file() else {}
    rows, pcm = [], {}
    for c in task.cues:
        if c.get("type") != "street_sound":
            continue
        cid = c["id"]
        row = man.get(cid)
        if row is not None:
            rows.append(row)
        var = None
        if row is not None:
            try:
                var = V.pick_variant(row, user_voice_id)
            except V.VoicePolicyError as e:
                raise WorldError(str(e)) from None
        f = world.path("data", "street_sounds", str(var["file"])) if var is not None else None
        level = 10 ** (float(c.get("level_db") or -12.0) / 20.0)
        if f is not None and f.is_file():
            with wave.open(str(f), "rb") as w:
                if w.getframerate() != 16000 or w.getnchannels() != 1:
                    raise WorldError(f"{f}: a street sound must be mono 16 kHz")
                a = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) * level
            pcm[cid] = {"pcm": a, "dur_s": len(a) / 16000, "file": str(f.relative_to(world.root)), "variant": var, "stand_in": False}
        elif fake:
            dur = float(c.get("duration_s") or 2.8)
            rng = np.random.default_rng(7)
            t = np.arange(int(dur * 16000)) / 16000
            a = (rng.normal(0, 1, len(t)) * 1500 * (0.6 + 0.4 * np.sin(2 * np.pi * 3.1 * t)) ** 2).astype(np.float32) * level * 4
            pcm[cid] = {"pcm": a, "dur_s": dur, "file": None, "variant": {"variant": "offline stand-in"}, "stand_in": True}
        else:
            raise WorldError(f"cue {cid}: no rendered street sound (data/street_sounds/sounds.json and its wav); render it "
                             "with scripts/render_street_sounds.py (billed, ElevenLabs) before a live call")
    return rows, pcm


def build_and_run(world: Any, scenario: str, settings: Mapping[str, Any], *, live: bool = False, name: Optional[str] = None,
                  **options: Any) -> dict:
    o = dict(DEFAULTS)
    unknown = sorted(set(options) - set(o))
    if unknown:
        raise WorldError(f"unknown run options {unknown}")
    o.update({k: v for k, v in options.items() if v is not None})
    fake = not live
    scenario = scenario or (world.config.get("world") or {}).get("default_scenario")
    from pedestrianworld.call.task import Streets, load_task, task_file

    task = load_task(task_file(world, scenario))
    if not settings.get("audio_visual", True):
        raise WorldError("Pedestrian world calls are audio-visual: the assistant guides by what the glasses see")
    cfg = dict(world.section("call") or {})
    ucfg = dict(world.section("user") or {})
    from tau2.worlds.call_caps import call_cap_s

    cfg["max_call_s"] = call_cap_s("pedestrianworld")   # the one cap, or the project's per-world exception (call_caps.CAP_EXCEPTIONS)
    if o["max_call_s"] is not None:
        if live:
            raise WorldError("--max-call-s is for offline dry runs only: a live call keeps the 600 s cap")
        cfg["max_call_s"] = float(o["max_call_s"])
    model = o["model"] or cfg.get("model") or "models/gemini-3.8-live"
    model = model if str(model).startswith("models/") else f"models/{model}"
    from pedestrianworld.call.transports import BRIDGE_KEY, HomeLiveSession, ScaledClock, WallClock, agent_route, spoken_user_class

    try:
        route = agent_route(model, o["bridge_port"])
    except ValueError as e:
        raise WorldError(str(e)) from None
    if o["text_only"]:
        o["text"] = True   # text only: no picture to the agent, its words and tool replies only
    label = ("text_only" if o["text_only"] else "text_hud") if o["text"] else "video_hud"
    _no_vision = os.environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision"   # no-vision baseline
    if _no_vision:
        if o["text"]:
            raise WorldError("DWO_AGENT_PROMPT_MODE=no_vision is a live voice call; it does not combine with --text")
        label = "no_vision"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    if o["text"]:  # a text call: no Live wire at all; the agent is a text model
        route = agent_route("models/gemini-3.8-live")   # (unused: the route's prices are not read in text mode)
    name = name or f"{task.id}_{'offline_' + o['assistant'] if fake else route.model}_{stamp}"
    exp = _world_path(world, "experiments") or world.path("experiments")
    out = Path(o["out"]) if o["out"] else exp / "scenarios" / task.id / label / name / "record"
    if out.exists() and any(out.iterdir()):
        if not o["overwrite"]:
            raise WorldError(f"{out} exists; pass --overwrite")
        import shutil

        shutil.rmtree(out.parent)
    # the harness fingerprint and the batch lock : a call under a batch
    # lock refuses to start on other code, and every call's record says what code it ran on
    from pedestrianworld.harness_version import check_lock, fingerprint

    _fp, _fp_parts = fingerprint()
    _refuse = check_lock(_fp)
    if _refuse:
        raise WorldError(_refuse)
    ledger = _world_path(world, "spend_ledger")
    if live:  # every refusal before anything starts
        cap = float(o["ledger_cap_usd"] if o["ledger_cap_usd"] is not None else cfg.get("ledger_cap_usd") or 0.0)
        led = _ledger_total(ledger) if ledger else 0.0
        reserve = float(cfg.get("ledger_reserve_usd") or 6.0)
        if o["text"] and cfg.get("text_ledger_reserve_usd") is not None:
            reserve = float(cfg["text_ledger_reserve_usd"])   # a text call's own, smaller reserve
        if led + reserve > cap:
            raise WorldError(f"budget: the ledger is at {led:.2f} USD; a {reserve} USD reserve would pass the {cap} USD cap")
        runs_cap = cfg.get("ledger_cap_runs")   # merge: the run count beside the USD cap (Computer use world has one)
        if runs_cap is not None and ledger and _ledger_runs(ledger) + 1 > int(runs_cap):
            raise WorldError(f"budget: the ledger holds {_ledger_runs(ledger)} runs; one more would pass the {runs_cap} run cap")
        from tau2.domains.calc.envfile import load_calc_env
        from tau2.worlds.call_caps import assert_call_caps

        assert_call_caps(world.root)   # this world's config (another world's broken yaml must not block it)
        load_calc_env()
        if o["text"]:
            pass
        elif route.bridge:
            import urllib.request

            try:
                with urllib.request.urlopen(route.health_url, timeout=5.0) as r:
                    ok = bool(json.loads(r.read().decode() or "{}").get("ok"))
            except Exception as e:  # noqa: BLE001
                raise WorldError(f"the live bridge for {route.model} is not up at {route.health_url} ({type(e).__name__})") from None
            if not ok:
                raise WorldError(f"the live bridge at {route.health_url} is not healthy")
        elif not os.environ.get("GEMINI_API_KEY"):
            raise WorldError("GEMINI_API_KEY is not set")
        for k in (() if o["text"] else ("ELEVENLABS_API_KEY",)):
            if not os.environ.get(k):
                raise WorldError(f"{k} is not set")
    out.mkdir(parents=True, exist_ok=True)
    (out / "harness.json").write_text(json.dumps({"fingerprint": _fp, "parts": _fp_parts, "lock": os.environ.get("PEDESTRIANWORLD_HARNESS_LOCK") or None}, indent=1))
    # the voices: Jessica (or the persona asked for) and every background voice, checked before anything starts
    from tau2.user import voices

    V = voices
    try:
        plan0 = voices.preflight("pedestrianworld", persona_name=o["persona"], world_root=world.root)
        rows, sounds = street_sounds(world, task, plan0.user_voice_id, fake)
        vplan = voices.preflight("pedestrianworld", persona_name=o["persona"], world_root=world.root, background=rows, record_dir=out)
    except V.VoicePolicyError as e:
        raise WorldError(str(e)) from None
    # the prompts and tools, as the harness composes them
    from tau2.opening import agent_opening, user_prompt_for_opening, with_instruction
    from tau2.user import silence as S
    from tau2.worlds import build_prompts, load_tools, to_openai_chat

    prompts = build_prompts(world, task.id, dict(settings))
    toolset = load_tools(world, settings)
    if _no_vision:  # no-vision: zoom_map only changes the glasses' map, which the agent does not see
        from dataclasses import replace as _rep
        toolset = _rep(toolset, agent=[t for t in toolset.agent if t["name"] != "zoom_map"])
    try:
        opening = agent_opening(world.config).for_agent(route.model, cfg.get("voice"))
    except ValueError as e:
        raise WorldError(f"config/world.yaml: {e}") from None
    agent_system = with_instruction(prompts.agent_system, opening)
    user_system, opening_changes = user_prompt_for_opening(prompts.user_system, opening)
    user_system = user_system + "\n\n" + S.user_instruction(agent="the agent", scene="the street",
                                                            example="Hello? Are you still there?", wait="reply with nothing at all")
    setup_msg = live_setup(cfg, model, toolset.agent, agent_system)
    from tau2.voice.audio_native.gemini.live_config import model_caps, validate_for

    validate_for(setup_msg, model_caps(model), video_enabled=True)
    # the city
    from pedestrianworld.call.hudframe import Hud
    from pedestrianworld.call.tools import Tools, load_frame
    from pedestrianworld.call.walker import Walker, board_of, closure_of
    from pedestrianworld.nav.routes import WalkRoutes
    from pedestrianworld.sim.browser import City
    from pedestrianworld.sim.paths import node_binary, web_ready

    web = _world_path(world, "web") or world.path("web")
    missing = web_ready(web)
    if missing:
        raise WorldError(f"the city is not ready: {missing}")
    from pedestrianworld.sim.paths import dist_stale

    stale = dist_stale(web, world.path("config", "world.yaml"))
    if stale:   # a call never runs on an out-of-date page
        raise WorldError("the built page is out of date: " + "; ".join(stale) + ". Rebuild it first: cd web && npx vite build")
    data = _world_path(world, "city3d_data") or world.path("web/public/real")
    walknet = json.loads((data / "walknet.json").read_text())
    network = json.loads((data / "network.json").read_text())
    from pedestrianworld.call.task import use_built_doors
    from pedestrianworld.nav import routes as _routes, walking as _walking

    # the walker's pace, times config/world.yaml settings walk_speed_factor, for the routes' minutes and the
    # crossings' time (the page's walker reads the same setting)
    walk_factor = float(world.settings.get("walk_speed_factor", 1) or 1)
    _routes.PACE = _walking.PACE = (100 / 60) * walk_factor

    doors_changed = use_built_doors(task, json.loads((data / "index.json").read_text()).get("doors") or [])
    routes = WalkRoutes(walknet, network, [list(p.door) for p in task.places.values()])
    closures = [closure_of(rb, routes) for rb in task.roadblocks]
    routes_known = WalkRoutes(walknet, network, [list(p.door) for p in task.places.values()])   # the tools': no closure
    release = (world.section("city3d") or {}).get("release") or "map2d"
    streets = Streets(world.path("releases", release, "midtown.geojson"))
    hud = Hud(world.path("releases", release, "midtown.geojson"), task.hud, pace=_routes.PACE)
    seed = int(o["seed"] if o["seed"] is not None else cfg.get("seed") or 1)
    s = world.settings
    query = (f"seed={seed}&people={int(s.get('people', 100))}&traffic={int(s.get('traffic', 0))}&ss={int(s.get('frame_supersample', 2))}"
             f"&on=real-signs&calm=1&at={task.start_xz[0]},{task.start_xz[1]},{task.start_heading}")
    city = City(node_binary(world) or "node", web, stderr_path=out / "sidecar.stderr.log")
    try:
        started = city.start(width=int(s.get("frame_width", 1280)), height=int(s.get("frame_height", 720)), query=query)
        city.view("first")
        for c in closures:
            city.close(c.id, c.a, c.b, c.half_width)
            routes.close([[c.a[0], c.a[1], c.b[0], c.b[1], c.half_width]])
        if closures:
            city.boards([board_of(c, e) for c in closures for e in ("a", "b")])
        warm = int(cfg.get("warmup_ticks") or 72)
        city.run(warm, rows=False, digest=False)
        notes: list = []
        walker = Walker(city, routes, closures, note=lambda *a: notes.append(a))
        walker.where = city.where()
        from pedestrianworld.call.tools import landmarks

        tools = Tools(task, routes_known, lambda: walker.where, network, load_frame(data / "index.json"),
                      extra_places=landmarks(world.path("config", "places.yaml"), world.path("releases", release, "midtown.geojson")),
                      walking=lambda: walker.walking, trail=lambda: walker.trail, motion=bool(cfg.get("nav_motion", True)),
                      at_kerb=lambda: walker.near_kerb())
        clock = ScaledClock(float(o["speed"])) if fake and float(o["speed"]) != 1.0 else WallClock()
        from pedestrianworld.call.spend_log import SpendLog

        spend = SpendLog(out / "spend_sim.tsv", f"pedestrianworld_offline:{name}") if fake else SpendLog(ledger, f"pedestrianworld:{task.id}:{name}")
        assistant = None
        raw_rows: list = []
        if fake:
            from pedestrianworld.call.fake_live import FakeLiveWire, tone_pcm
            from pedestrianworld.call.standins import NearGuide, PerfectGuide, SilentGuide

            # lazy near miss added
            from pedestrianworld.call.standins import LazyGuide

            assistant = (PerfectGuide(task, routes, walker) if o["assistant"] == "perfect" else
                         NearGuide(task, routes, walker) if o["assistant"] == "near" else
                         LazyGuide(task, routes, walker) if o["assistant"] == "lazy" else SilentGuide())

            def factory(*a: Any) -> Any:
                return FakeLiveWire(*a, assistant=assistant, speed=2.0, think_s=0.5,
                                    silence_end_s=float((cfg.get("vad") or {}).get("silence_duration_ms", 600)) / 1000.0)

            session = HomeLiveSession(api_key="offline", setup_msg=setup_msg, clock=clock, media_resolution=cfg.get("media_resolution"),
                                      on_raw=lambda t, m: raw_rows.append({"t": round(t, 3), "msg": m}), wire_factory=factory, route=route)
            synth, voice_id = tone_pcm, "offline-tone"
        else:
            session = HomeLiveSession(api_key=BRIDGE_KEY if route.bridge else os.environ["GEMINI_API_KEY"], setup_msg=setup_msg, clock=clock,
                                      media_resolution=cfg.get("media_resolution"), on_raw=lambda t, m: raw_rows.append({"t": round(t, 3), "msg": m}),
                                      route=route)
            synth, voice_id = None, vplan.user_voice_id
        from tau2.user.spoken_lines import VoiceTrack

        session.track = VoiceTrack()
        from pedestrianworld.call.episode import Episode, StreetMic

        mic = StreetMic(session.wire, clock)
        voice = spoken_user_class(steady=bool(cfg.get("steady_mic", False)))(mic, clock, session.track, voice_id=voice_id, spend_cb=None if fake else spend.add, synth=synth,
                                    pace_with_clock=fake, model_id=ucfg.get("tts_model") or "eleven_v4_turbo")
        from pedestrianworld.call.user import LineModel, Plot, UserSim

        plot = Plot(task)
        kind = o["user_sim"] or ("stand_in" if fake else "luna")
        if live and kind != "luna":
            raise WorldError("a live call's user is the line model (luna)")
        lm = LineModel(ucfg, to_openai_chat(toolset.user)) if kind == "luna" else None
        user = UserSim(kind, user_system, plot, model=lm, log=out / "user_decisions.jsonl")
        from tau2.worlds.tool_caps import ToolCapCounter, limits_for_world

        caps = ToolCapCounter(limits_for_world(world.root))
        setup = {"world": "pedestrianworld", "scenario": task.id, "task_file": str(task.path), "title": task.title, "level": task.level,
                 "name": name, "settings_label": label, "settings": {**dict(settings), **{k: cfg.get(k) for k in ("video_fps", "media_resolution", "max_call_s", "voice")},
                                                                     "tools": [t["name"] for t in toolset.agent], "user_tools": [t["name"] for t in toolset.user]},
                 "mode": "offline" if fake else "live", "assistant": o["assistant"] if fake else route.model, "agent_model": route.model,
                 "agent_route": route.as_dict(), "user_kind": kind, "user_model": user.model_name, "user_fallback": lm.fallback if lm else None,
                 "seed": seed, "city_query": query, "city": {k: started.get(k) for k in ("url", "gl", "render", "where", "errors")},
                 "warmup_ticks": warm, "tick_hz": TICK_HZ, "walk_speed_factor": walk_factor, "walker_pace_mps": round(_routes.PACE, 3),
                 "crowd_rules": {"calm": True, "max_shown": s.get("call_people_max_shown"), "min_m": s.get("call_people_min_m")}, "closures": [c.__dict__ for c in closures],
                 "agent_opening": opening.as_dict(), "user_prompt_changes": opening_changes,
                 "prompts": {"manifest": prompts.manifest(), "agent_system": agent_system, "user_system": user_system},
                 "agent_tools": toolset.agent, "user_tools": toolset.user, "tool_caps": caps.limits.as_dict(),
                 "voice": {"user_voice_id": vplan.user_voice_id if not fake else "offline-tone", "persona": vplan.persona,
                           "tts_model": ucfg.get("tts_model")}, "silence": S.record_fields("pedestrianworld"),
                 "hud": task.hud, "doors_from_city": doors_changed, "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        (out / "setup.json").write_text(json.dumps(setup, indent=1, default=str))
        (out / "gemini_setup.json").write_text(json.dumps(setup_msg, indent=1))
        import shutil as _sh   # the record keeps the task file as run, so it stands alone

        _sh.copy2(task.path, out / "task.yaml")
        if o["text"]:
            from pedestrianworld.call.text import AstraAgent, ScriptedText, SimClock, TextEpisode

            clock = SimClock(city, warm)   # turn based: the call's clock is the city's own ticks

            # every offline stand-in (perfect, near, lazy, silent) runs in text mode too; a billed agent only when not offline
            agent = (ScriptedText(assistant) if fake and assistant is not None else
                     AstraAgent(o["text_model"] or "azure/responses/gpt-6-astra", o["text_effort"] or "medium"))
            setup.update(mode_kind="text_only" if o["text_only"] else "text", agent_model=agent.name, assistant=agent.name if not fake else setup["assistant"],
                         text_agent={"model": agent.name, "effort": getattr(agent, "effort", None), "vision": not o["text_only"],
                                     "nav_push": bool(o["nav_push"]), "walk_poll_s": o["walk_poll_s"] if o["walk_poll_s"] is not None else 4.0,
                                     "cue_policy": TextEpisode.CUE_POLICY})   # audio-only cues not delivered, scored
            (out / "setup.json").write_text(json.dumps(setup, indent=1, default=str))
            ep = TextEpisode(agent=agent, agent_system=agent_system.replace("full duplex: the user may speak while you are speaking",
                                                                             "a text chat with pictures: the user's words and the glasses' newest picture come with each turn"),
                             agent_tools=toolset.agent, task=task, city=city, routes=routes, walker=walker, tools=tools, hud=hud,
                             streets=streets, user=user, plot=plot, clock=clock, rec_dir=out,
                             cfg={**cfg, "frame_to_user": ucfg.get("frame_to_user", True), "jpeg_quality": s.get("frame_jpeg_quality", 95)},
                             spend=spend, fake=fake, opening=opening, caps=caps, assistant=assistant, sounds=sounds,
                             stop_usd=(float(o["stop_usd"]) if o["stop_usd"] else None), vision=not o["text_only"], nav_push=bool(o["nav_push"]),
                             **({"walk_poll_s": float(o["walk_poll_s"])} if o["walk_poll_s"] is not None else {}))
            # no default spend stop (was config text_stop_usd); the 600 s call cap is the only cap
            result = asyncio.run(ep.run())
            result["mode_kind"] = "text_only" if o["text_only"] else "text"
        else:
          # the listening walker: backchannels while the assistant talks (src/call/duplex_user.py, config/world.yaml duplex)
          from pedestrianworld.call.duplex_user import build_duplex_user

          duplex = build_duplex_user(world.section("duplex"), fake=fake, user_cfg=ucfg, spend_cb=None if fake else spend.add)
          ep = Episode(task=task, city=city, routes=routes, walker=walker, tools=tools, hud=hud, streets=streets, session=session, voice=voice,
                     mic=mic, user=user, plot=plot, clock=clock, rec_dir=out, cfg={**cfg, "frame_to_user": ucfg.get("frame_to_user", True),
                                                                                    "jpeg_quality": s.get("frame_jpeg_quality", 95)},
                     spend=spend, fake=fake, opening=opening, caps=caps, assistant=assistant, sounds=sounds,
                     stop_usd=float(o["stop_usd"]) if o["stop_usd"] else None, duplex=duplex)
          result = asyncio.run(ep.run())
    finally:
        city.stop()
    with (out / "gemini_raw.jsonl").open("a") as f:
        for r in raw_rows:
            f.write(json.dumps(r, default=str) + "\n")
    outcome = {**result, "name": name, "scenario": task.id, "mode": "offline" if fake else "live", "agent_model": route.model,
               "spend_usd_total_this_run": round(spend.total, 4), "usd_simulated": fake}
    (out / "outcome.json").write_text(json.dumps(outcome, indent=1, default=str))
    from pedestrianworld.call.scoring import score

    sc = score(out, task)
    outcome["headline"] = sc["reach"]["headline"]
    outcome["void"] = sc["reach"]["void"]
    (out / "outcome.json").write_text(json.dumps(outcome, indent=1, default=str))
    write_manifest(out)
    outcome["record"] = str(out)
    if o["render"]:
        launch_after_call(world, out, page=o["page"], publish=o["publish"])
    return outcome


def write_manifest(rec: Path) -> dict:
    """ ``manifest.json``: every file the record keeps, with its size, and the counts that show
 nothing is missing (each frame sent with the HUD and its clean twin, both voices and the mix, the rows)."""
    rec = Path(rec)
    files = sorted(p for p in rec.rglob("*") if p.is_file() and p.name != "manifest.json")
    n = lambda d: len(list((rec / d).glob("*.jpg"))) if (rec / d).is_dir() else 0  # noqa: E731
    rows = lambda f: sum(1 for _ in (rec / f).open()) if (rec / f).is_file() else 0  # noqa: E731
    m = {"record": str(rec), "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
         "counts": {"frames_hud": n("frames"), "frames_clean": n("frames_clean"), "sent_rows": rows("sent.jsonl"),
                    "track_rows": rows("track.jsonl"), "events": rows("events.jsonl"), "transcript_rows": rows("transcript.jsonl"),
                    "tool_calls": rows("tool_calls.jsonl"), "user_decisions": rows("user_decisions.jsonl")},
         "audio": sorted(str(p.relative_to(rec)) for p in (rec / "voice").glob("*.wav")) if (rec / "voice").is_dir() else [],
         "files": [{"path": str(p.relative_to(rec)), "bytes": p.stat().st_size} for p in files if p.parent.name not in ("frames", "frames_clean")],
         "bytes_total": sum(p.stat().st_size for p in files)}
    (rec / "manifest.json").write_text(json.dumps(m, indent=1))
    return m


def launch_after_call(world: Any, record: Path, page: bool = True, publish: Optional[str] = None) -> None:
    """The replay videos (first person with the HUD, the follow view) and the call page, built in the background so a
 call never waits on them (``scripts/after_call.py``; its log beside the record)."""
    import subprocess

    if os.environ.get("PEDESTRIANWORLD_AFTER_CALL", "1") == "0":
        return
    log = Path(record).parent / "after_call.log"
    cmd = [sys.executable, "-s", str(world.path("scripts", "after_call.py")), str(record)] + ([] if page else ["--no-page"]) + (["--publish", str(publish)] if publish else [])
    with open(log, "ab") as fh:
        subprocess.Popen(["nice", "-n", "10"] + cmd, cwd=str(world.root), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, env={**os.environ, "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir())})


def run(world: Any, scenario: Optional[str] = None, settings: Optional[Mapping[str, Any]] = None, *, live: bool = False,
        name: Optional[str] = None, **options: Any) -> dict:
    """The world's entry (``tau2.worlds.run_call``): one call, its record written, the outcome returned."""
    return build_and_run(world, scenario, settings or {"audio_visual": True}, live=live, name=name, **options)


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Run one Pedestrian world call (offline unless --live).")
    ap.add_argument("scenario", nargs="?", default=None)
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--name", default=None)
    ap.add_argument("--live", action="store_true", help="a real, billed call")
    ap.add_argument("--assistant", choices=["perfect", "near", "lazy", "silent"], default="perfect", help="offline: the stand-in assistant ")
    ap.add_argument("--user-sim", choices=["stand_in", "luna"], default=None)
    ap.add_argument("--model", default=None, help="gemini-3.8-live (default) or a bridge model such as gpt-live-1-azastra-medium")
    ap.add_argument("--bridge-port", type=int, default=None)
    ap.add_argument("--speed", type=float, default=None, help="offline: the call clock this many times faster")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--max-call-s", type=float, default=None, help="offline dry runs only: another time cap")
    ap.add_argument("--ledger-cap-usd", type=float, default=None)
    ap.add_argument("--persona", default=None, help="jessica (default), sarah or roger (tau2.user.voices)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--no-render", dest="render", action="store_false")
    ap.add_argument("--no-page", dest="page", action="store_false")
    ap.add_argument("--stop-usd", type=float, default=None,
                    help="operator option, OFF unless passed : end the call when its spend passes this; the call is then VOID, our stop")
    ap.add_argument("--publish", default=None, help="also build the page into this folder (media linked)")
    ap.add_argument("--text", action="store_true", help=" a text call: turn based, no audio, a text agent with the glasses' frames")
    ap.add_argument("--text-model", default=None, help="the text agent (default azure/responses/gpt-6-astra)")
    ap.add_argument("--text-effort", default=None, help="its reasoning effort (default medium)")
    ap.add_argument("--text-only", action="store_true", help=" a text call with no pictures: the agent gets the user's words and its tool replies only")
    ap.add_argument("--walk-poll-s", type=float, default=None, help=" text mode: ask the agent every this many seconds while the walker walks (default 4; 0: only when the user speaks or a notice comes)")
    ap.add_argument("--nav-push", action="store_true", help=" pushed navigation notices to the agent on walk starts, stops, corners and going off route")
    return ap.parse_args(argv)


def main(world: Any, argv: Optional[list] = None) -> int:
    from tau2.worlds import run_call

    a = parse_args(argv)
    opts = {k: v for k, v in vars(a).items() if k not in ("scenario", "set", "live", "name")}
    out = run_call(world, a.scenario, a.set, live=a.live, name=a.name, **opts)
    print(json.dumps({k: out.get(k) for k in ("name", "mode", "agent_model", "ended_by", "end_t", "frames_sent", "walked_m", "legs",
                                               "headline", "void", "agent_usd", "user_usd", "spend_usd_total_this_run", "record")}, indent=1, default=str))
    return 0
