# HomeWorld's call runner: the world entry (run) and its command line, live (billed) or offline
"""Run one HomeWorld call and write ``experiments/scenarios/<scenario>/<settings label>/<name>/record``.

``run(world, scenario, settings, live=False, name=None, **options)`` is the world's entry (``config/world.yaml``
world.entry), called by the harness's ``tau2.worlds.run_call`` (``duplexworld run --world homeworld``) and by
``scripts/run_call.py``, which adds this world's own options (see the README)::

 # offline (the default; nothing billed): fake world (or --world thor, the real CPU sidecar), scripted assistant
 # behind a fake Live socket, tones for speech
 run_call.py home_e03_first_light --set zoom=true --name offline_video_zoom
 # live (billed): Gemini Live assistant, the user's lines from her model spoken through ElevenLabs, real AI2-THOR
 run_call.py home_e03_first_light --set zoom=true --live --name hw2_video_zoom_1
 # live, a CUW baseline on its already running local live bridge (transports.BRIDGES)
 run_call.py home_e03_first_light --set zoom=true --live --model cascade-a2-closed --name a2_video_zoom_1

Inputs: the settings (``config/world.yaml`` settings and call, the scenario's ``config/scenarios/<id>.yaml``); the
task (devices, stations, asks) from ``config/scenarios/<id>.yaml``; the prompts and tools from ``runtime.prompts``; the user
from ``user.simulator`` (``stub`` offline, ``luna`` live) or, offline only, the scripted user. Keys are read only at
run time (the harness's ``load_calc_env``, the world's key file) and never printed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Optional

from homeworld.runtime.episode import HomeEpisode, MicWire, EpisodeConfig, EpisodeRecord
from homeworld.runtime.prompts import CallPrompts, load_call_prompts
from homeworld.runtime.settings import CallSettings, call_settings, live_setup, scenario_config
from homeworld.runtime.spend import SpendLog
from homeworld.runtime.transports import (BRIDGE_KEY, AgentRoute, HomeLiveSession, ScaledClock, WallClock, agent_route,
                                          spoken_user_class)
from homeworld.sim.readout import view_rows
from homeworld.sim.world_paths import machine_path
from tau2.worlds import World, WorldError, experiment_dir, run_call

SUBSTITUTES = {"FloorLamp": ("DeskLamp",), "DeskLamp": ("FloorLamp",)}  # offline fixture scenes only
FIXTURES = Path(__file__).resolve().parents[2] / "data" / "world" / "fixtures"
OFFLINE_SCENE = "FloorPlan311"  # the fixture the offline world uses when the task's house has none


def _yaml_on(x: Any) -> Any:
    """YAML 1.1 reads a bare ``on`` key as True; the task file means the word (``initial: {on: false}``)."""
    if isinstance(x, dict):
        return {("on" if k is True else k): _yaml_on(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_yaml_on(v) for v in x]
    return x


def make_walk_factory(stations: list, asks: list, vfov: float, scene: str = "", width: int = 1280, height: int = 720,
                      walk_params: Optional[dict] = None):
    ask_of = {a["station"]: a["id"] for a in asks if a.get("station")}

    def factory(objects: list, reach: list, devices: list, task: dict) -> tuple:
        info = {s["id"]: {"ask": ask_of.get(s["id"]), "dwell_s": s.get("dwell_s"), "max_hold_s": s.get("max_hold_s")} for s in stations}
        try:  # the human walk through the verified station views
            from homeworld.user.camera import build_walk

            kw = {"params": dict(walk_params)} if walk_params else {}
            return build_walk(objects=objects, reach=reach, devices=devices, stations=stations, vfov=vfov, width=width, height=height,
                                 scene=scene, **kw), info
        except Exception as e:  # offline fixture scenes may lack a standpoint the real house has: the stub walk stands in
            info["_walk_fallback"] = f"build_walk failed: {type(e).__name__}: {e}"[:300]
        from homeworld.sim.fake import stub_walk

        by_obj = {o["objectId"]: o for o in objects}
        cen = {d["id"]: by_obj[d["object_id"]]["center"] for d in devices if d.get("object_id") in by_obj}
        mid = {k: sum(c[k] for c in cen.values()) / len(cen) for k in ("x", "y", "z")}
        stops = []
        for s in stations:
            tgt = cen.get(s.get("face")) or mid
            keep = [cen[k] for k in s.get("keep_in_view") or [] if k in cen]
            band = tuple(s["distance_m"]) if s.get("distance_m") else (1.5, 4.0, 2.5)
            stops.append({"label": s["id"], "target": tgt, "other": keep[0] if keep else None, "band": band, "dwell_s": s.get("dwell_s") or 1.0,
                          "target_id": next((d["object_id"] for d in devices if d["id"] == s.get("face")), None)})
        return stub_walk(reach, stops, vfov=vfov), info

    return factory


def make_user_sim(kind: str, prompts: CallPrompts, spend_cb: Any, run_dir: Path, stub_latency_s: Any = 0.0, cued: bool = False,
                  line_llm: Optional[Mapping[str, Any]] = None) -> Any:
    """The user: her model (``luna``), its offline stub (``stub``), or the scripted lines of the task (``scripted``). A task's user is GPT-6 Luna on our Azure resource, with gpt-5.6-luna as the fallback. ``line_llm``
 (config/world.yaml run.user_line_llm: model, fallback_model, reasoning_effort) replaces that for every task
 (harness parity: GPT-6 Luna at effort none, as ComputerUseWorld's user)."""
    if kind in ("stub", "luna"):
        from homeworld.user.simulator import USER_API_BASES, USER_MODEL, build_user_simulator

        cfg = {"client": kind, "spend_cb": spend_cb, "run_dir": run_dir, "seed": prompts.seed}
        if cued:
            cfg.update(model=USER_MODEL, fallback_model="azure/gpt-5.6-luna", api_bases=dict(USER_API_BASES))
        if line_llm:  # parity: one line model for every task
            cfg.update({k: line_llm[k] for k in ("model", "fallback_model", "reasoning_effort", "fallback_reasoning_effort", "timeout_s", "num_retries") if k in line_llm})
            if cfg.get("model") in USER_API_BASES:
                cfg["api_bases"] = dict(USER_API_BASES)
        if kind == "stub" and stub_latency_s:
            cfg["stub_latency_s"] = stub_latency_s
        return build_user_simulator(prompts, cfg)
    if kind != "scripted":
        raise WorldError(f"user simulator must be stub, luna or scripted, got {kind!r}")
    from homeworld.sim.fake import ScriptedUser

    lines = [(a["id"], a.get("station"), a["say"]) for a in prompts.asks if a.get("say")]
    return ScriptedUser(lines or None)


class Harness:
    """Privileged view for the offline scripted assistant only (never reaches a model)."""

    def __init__(self) -> None:
        self.ep: Any = None

    def _rows(self) -> list:
        ep = self.ep
        return view_rows(ep.devices, ep.objects, ep.cam(), ep.pose.yaw, ep.pose.horizon, width=ep.settings.width,
                         height=ep.settings.height, vfov_deg=ep.vfov)

    def centre_device(self, control: str, typ: Optional[str] = None) -> Optional[str]:
        rows = [r for r in self._rows() if control in (self.ep.dev(r["id"]).get("controls") or ["power"])
                and (typ is None or self.ep.dev(r["id"]).get("type") == typ)]
        rows.sort(key=lambda r: (r["u"] - 0.5) ** 2 + (r["v"] - 0.5) ** 2)
        return rows[0]["id"] if rows else None

    def faced_device(self, control: str, typ: Optional[str] = None) -> Optional[str]:
        """The device the station has the user face (the task's gold), else the one nearest the frame centre."""
        p = self.ep.pose
        face = (self.ep.station_faces or {}).get(p.label) if p is not None and not p.walking else None
        d = self.ep.dev(face) if face else None
        if d is not None and control in (d.get("controls") or ["power"]):
            return face
        return self.centre_device(control, typ)

    def device_named(self, text: str) -> Optional[str]:
        hits = [d for d in self.ep.devices if d.get("name") and d["name"].lower() in text]
        return max(hits, key=lambda d: len(d["name"]))["id"] if hits else None

    def same_type_other(self, did: str) -> Optional[str]:
        d = self.ep.dev(did)
        return next((x["id"] for x in self.ep.devices if x["id"] != did and x.get("type") == (d or {}).get("type")), None)

    def device_of_type(self, typ: str) -> Optional[str]:
        return next((d["id"] for d in self.ep.devices if d.get("type") == typ), None)

    def other_lamp(self, last: Optional[str]) -> Optional[str]:
        lamps = [d["id"] for d in self.ep.devices if d.get("type") == "lamp"]
        if last is None:
            on = [d for d in lamps if self.ep.dev_state(self.ep.dev(d)).get("on")]
            last = on[0] if on else None
        return next((d for d in lamps if d != last), None)


class _ThreadWriter:
    """Appends JSON lines from a worker thread, so the event loop never waits on the disk."""

    def __init__(self, path: Path) -> None:
        self.q: queue.SimpleQueue = queue.SimpleQueue()
        self.f = Path(path).open("a")
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self) -> None:
        while True:
            line = self.q.get()
            if line is None:
                break
            self.f.write(line)
            self.f.flush()
        self.f.close()

    def __call__(self, t: float, msg: dict) -> None:
        self.q.put(json.dumps({"t": round(t, 3), "msg": msg}) + "\n")

    def close(self) -> None:
        self.q.put(None)
        self.th.join(timeout=5)


def _voice_background(stage_cfg: Optional[dict]) -> list:
    """voice policy: the room sounds this task's cues can play (data/room_sounds/sounds.json rows,
 ``sound`` and ``fallback_sound``), for ``tau2.user.voices.preflight``."""
    try:
        meta = {r["id"]: r for r in json.loads((Path(__file__).resolve().parents[2] / "data" / "room_sounds" / "sounds.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        meta = {}
    rows = []
    for c in ((stage_cfg or {}).get("task_cues") or {}).get("cues") or []:
        for sid in (c.get("sound"), c.get("fallback_sound")):
            if sid and sid in meta:
                rows.append({**meta[sid], "cue": c.get("id")})
    return rows


def _dump_voices(rec: Any, voice_id: Any, plan: Any) -> None:
    """voice policy: ``user_voice.json`` in the record (kept for the batch scripts that read
 ``user_voice_id``) with the plan's fields (persona, voice id, the background voices the task can play, the policy
 version); ``voices.json`` beside it is the plan itself, updated as sounds play. Ids only; no env file is read."""
    r = plan.record()
    rec.dump("user_voice.json", {**r, "user_voice_id": voice_id})


def _check_bridge(route: AgentRoute, timeout_s: float = 5.0) -> None:
    """A live bridge call stops before it starts when the bridge on 127.0.0.1 does not answer ``/healthz`` with ok."""
    import urllib.request

    try:
        with urllib.request.urlopen(route.health_url, timeout=timeout_s) as r:
            ok = bool(json.loads(r.read().decode() or "{}").get("ok"))
    except Exception as e:
        raise WorldError(f"the live bridge for {route.model} is not up at {route.health_url} ({type(e).__name__}); "
                         "start it first (baselines/open_runs/start_*.sh)") from None
    if not ok:
        raise WorldError(f"the live bridge for {route.model} at {route.health_url} is not healthy")


def _ledger_total(path: Path) -> float:
    total = 0.0
    if path.exists():
        for ln in path.read_text().splitlines()[1:]:
            try:
                total += float(ln.split("\t")[2])
            except (IndexError, ValueError):
                pass
    return total


# ---------------------------------------------------------------- build and run
DEFAULTS = dict(out=None, overwrite=False, world_kind=None, scene=None, vfov=None,
                user_sim=None, allow_scripted_user_live=False, variant=None, order_seed=None, openable=None, voice_persona=None,
                speed=1.0, world_delay_s=0.0, close_at_s=None, close_code=1006, fake_think_s=0.5, user_stub_latency=None,
                lp_threads=None, budget_usd=None, ledger_cap_usd=None, task_file=None, call_overrides=None,
                model=None, bridge_port=None, thor_timeout_s=None, fake_opts=None,
                duplex=None,  # duplex: a dict over config/world.yaml duplex ({"enabled": False}: half duplex)
                text=False, text_model=None, text_effort=None)  # text + vision mode (src/runtime/text_mode.py)


def _plug_walk(factory: Any, wobj: Any, clock: Any, plug_motions: list) -> Any:
    """a bedroom call: while the robot hand plugs the lamp in, her glasses walk to the plug and back
 (src/pointer/live_plug.py PlugWalk); any other call: the walk as it is."""
    if not callable(getattr(wobj, "bedroom", None)):
        return factory
    from homeworld.pointer.live_plug import walk_factory

    return walk_factory(factory, clock.now, plug_motions)


def _wobbled(factory: Any, settings: Mapping[str, Any], clock: Any) -> Any:
    """setting head_wobble (default on): the walk's poses get the glasses' head wobble at the call
 clock (src/user/head_wobble.py, a pure function of call time; walk.json records its parameters for the replay)."""
    from homeworld.user.head_wobble import is_on, wobble_factory

    return wobble_factory(factory, clock.now) if is_on(settings.get("head_wobble", True)) else factory


def _pointer_for(stage_cfg: Optional[dict], settings: Mapping[str, Any]) -> str:
    """The pointer of a call: a task (``format: home``) reads setting ``hand_pointer`` (default robot_hand,
 docs/POINTER.md); a call with no task config reads ``pointer`` (default finger_flat)."""
    if str((stage_cfg or {}).get("format") or "").startswith("home"):
        return str(settings.get("hand_pointer", "robot_hand"))
    return str(settings.get("pointer", "finger_flat"))


def build_call(world: World, scenario: str, settings: Mapping[str, Any], *, live: bool = False, name: Optional[str] = None,
               **options: Any) -> tuple:
    """(episode, world sidecar, raw writer) of one call, ready for ``asyncio.run(ep.run)``. ``live`` False is the
 offline call (nothing billed), True the billed one. ``name`` is the call's folder (default: task, settings label,
 time). ``options``: see ``DEFAULTS`` and the command line (``parse_args``)."""
    o = dict(DEFAULTS)
    unknown = sorted(set(options) - set(o))
    if unknown:
        raise WorldError(f"unknown run options {unknown}")
    o.update({k: v for k, v in options.items() if v is not None or k in ("close_at_s",)})
    fake = not live
    world_kind = o["world_kind"] or ("fake" if fake else "thor")
    over = dict(o["call_overrides"] or {})
    if o["budget_usd"] is not None:
        over["budget_usd"] = o["budget_usd"]
    text = bool(o["text"])  # a text + vision call (src/runtime/text_mode.py): no Live wire, no voices, a text agent
    if o["model"] and text:
        raise WorldError("--model names a Live agent; a text call names its agent with --text-model")
    if o["model"]:  # the assistant model (config/world.yaml call.model otherwise): Gemini 3.8 Live or a bridge baseline
        over["model"] = o["model"] if str(o["model"]).startswith("models/") else f"models/{o['model']}"
    cs: CallSettings = call_settings(world, scenario, settings, over)
    from homeworld.overlay import stages as _stages  # B1: a stage scenario (kind home_stage) plays its generated task file

    stage_cfg, o["task_file"] = _stages.for_run(scenario, o["task_file"])
    cued = _stages.has_task_cues(stage_cfg)  # a HomeWorld task (src/tasks_base.py): the glasses are the only view
    _no_vision = __import__("os").environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision"  # no-vision baseline
    if _no_vision and (cs.video or cs.zoom or cs.screen_text or cs.frame_in_context or cs.frame_in_tool_reply):
        raise WorldError("DWO_AGENT_PROMPT_MODE=no_vision: run with --set video=false --set zoom=false (no picture or read-out reaches the agent)")
    if cued and not (cs.audio_visual and (cs.video or _no_vision)):
        raise WorldError(f"{scenario} is a task: the assistant sees through the user's glasses, so audio_visual and video stay on")
    prompts = load_call_prompts(world, scenario, settings, openable=o["openable"], variant=o["variant"], seed=o["order_seed"],
                                task_file=o["task_file"])
    # the agent opens the call, on by default in every world (tau2.opening; config/world.yaml
    # agent_opening): the line at the end of the agent's instruction, and her prompt's opening bullet swapped (AGENT_OPENING.md 4)
    from dataclasses import replace as _replace

    from tau2.opening import agent_opening, user_prompt_for_opening, with_instruction

    try:
        opening = agent_opening(world.config)
    except ValueError as e:
        raise WorldError(f"config/world.yaml: {e}") from None
    opening = opening.for_agent(cs.model, cs.voice)  # scripted when this agent's voice is recorded
    user_system, opening_changes = user_prompt_for_opening(prompts.user_system_prompt, opening)
    if opening_changes:
        prompts = _replace(prompts, user_system_prompt=user_system)
    cs.tools = [t["name"] for t in prompts.agent_tools]
    task = _yaml_on(prompts.task.raw)
    name = name or f"{prompts.task.id}_{cs.label}_{'offline_' if fake else ''}{time.strftime('%Y%m%d_%H%M%S')}"
    out = Path(o["out"]) if o["out"] else experiment_dir(world, scenario, settings, name) / "record"
    if out.exists() and any(out.iterdir()) and not o["overwrite"]:
        raise WorldError(f"{out} exists; pass --overwrite")
    run_cfg = scenario_config(world, scenario).get("run") or {}
    ledger = machine_path("spend_ledger")
    try:
        route = None if text else agent_route(cs.model, o["bridge_port"])
    except ValueError as e:
        raise WorldError(str(e)) from None
    if not fake:  # every refusal before anything starts (no record folder, no sidecar, no socket)
        cap = float(o["ledger_cap_usd"] if o["ledger_cap_usd"] is not None else run_cfg.get("ledger_cap_usd", 0.0))
        led = _ledger_total(ledger)
        reserve = cs.budget_usd if cs.budget_usd is not None else cs.ledger_reserve_usd  # no per-call cap
        if text and cs.budget_usd is None:
            from homeworld.runtime.text_mode import TEXT_LEDGER_RESERVE_USD

            reserve = TEXT_LEDGER_RESERVE_USD  # a text call's own, smaller pre-check reserve
        if led + reserve > cap:
            raise WorldError(f"budget: ledger at {led:.2f} USD; a {reserve} USD call would pass {cap} USD")
        from tau2.domains.calc.envfile import load_calc_env

        from tau2.worlds.call_caps import assert_call_caps  # the one 10 minute cap, checked before any billed call
        assert_call_caps()
        load_calc_env()
        if text:  # the text agent and the user's model run on Azure (litellm); no Gemini, bridge or ElevenLabs key
            if not (os.environ.get("AZURE_API_KEY") or os.environ.get("AZURE_AI_API_KEY") or os.environ.get("AZURE_OPENAI_API_KEY")):
                import sys as _sys

                print("warning: no AZURE_*_API_KEY in the environment after load_calc_env (names only checked, never printed)", file=_sys.stderr)
        elif route.bridge:  # the bridge holds its own keys; it must be up already (never started from here)
            _check_bridge(route)
        elif not os.environ.get("GEMINI_API_KEY"):
            raise WorldError("GEMINI_API_KEY is not set (the harness's .env.calcworld, or the shell)")
    # voice policy: the user's voice and every background voice from tau2.user.voices, checked
    # before anything starts (fail closed); --persona or $DWO_USER_PERSONA may name jessica, sarah or roger
    from tau2.user import voices as _voices

    vplan, live_voice_id = None, None
    if not text:  # a text call speaks nothing, so there is no voice to check
        try:
            vplan = _voices.preflight("homeworld", persona_name=o["voice_persona"], config_persona=run_cfg.get("user_persona"),
                                      world_root=Path(__file__).resolve().parents[2], background=_voice_background(stage_cfg))
        except _voices.VoicePolicyError as e:
            raise WorldError(str(e)) from None
        live_voice_id = vplan.user_voice_id
    rec = EpisodeRecord(out)
    if vplan is not None:
        vplan.record_path = str(out / "voices.json")  # voice policy: the plan in the record
        vplan.write()
    scene = o["scene"] or task.get("scene") or run_cfg.get("scene")
    if world_kind == "fake" and not (FIXTURES / f"{scene}.json").exists() and stage_cfg is None:  # B1: a stage home's card stands in
        scene = OFFLINE_SCENE
    pointer = _pointer_for(stage_cfg, settings)  # tasks read setting pointer, tasks hand_pointer
    from homeworld.sim.bedroom_world import BedroomWorld, uses_bedroom

    if world_kind == "thor" and uses_bedroom(stage_cfg):  # hero: the assets night bedroom (its own sidecar)
        wobj: Any = BedroomWorld(stderr_path=out / "sidecar.stderr.log", cfg=stage_cfg)  # pilot9: extras, standing
    elif world_kind == "thor" and pointer == "robot_hand":  # the robot hand is part of the 3D scene: the sidecar poses it (src/pointer)
        from homeworld.pointer.live import RobotHandWorld

        wobj: Any = RobotHandWorld(stderr_path=out / "sidecar.stderr.log")
    elif world_kind == "thor":
        from homeworld.sim.sidecar import ThorSidecarClient

        wobj = ThorSidecarClient(stderr_path=out / "sidecar.stderr.log")
    else:
        from homeworld.sim.fake import FakeWorld

        wobj = FakeWorld(cs.width, cs.height, vfov_deg=o["vfov"] or float(run_cfg.get("vfov_deg", 60.0)), delay_s=o["world_delay_s"])
    kw = {"lp_threads": int(o["lp_threads"])} if o["lp_threads"] else {}  # two calls at once: 12 each
    if o["thor_timeout_s"] and world_kind == "thor":  # AI2-THOR's per-action wait (its default 30 s times out under host load)
        kw["server_timeout"] = float(o["thor_timeout_s"])
    if stage_cfg is not None and stage_cfg.get("occlude_cues") and world_kind == "thor":  # opt-in: cues hide behind furniture,
        kw["depth"] = True  # but the depth image slows every frame (offline_thor_2: frames 1.7 s apart, over the 1.5 s gate)
    srep = wobj.start(width=cs.width, height=cs.height, visibility=8.0, scene=scene, fov=o["vfov"], **kw)
    vfov = float(o["vfov"] or srep.get("fov") or run_cfg.get("vfov_deg", 60.0))
    clock = ScaledClock(o["speed"]) if fake and o["speed"] != 1.0 else WallClock()
    spend = SpendLog(out / "spend_sim.tsv", stage=f"homeworld_fake:{name}") if fake else SpendLog(ledger, stage=f"homeworld:{name}")
    text_info: dict = {}
    if text:  # the agent opens with its scripted greeting as text, and its prompt says it is a text chat
        from homeworld.runtime import text_mode as _tm

        opening = _replace(opening, mode="scripted", greeting_wav="text-mode (no recording: the greeting is text)", greeting_key="text_mode")
        text_system, swaps_applied, swaps_missing = _tm.text_system_prompt(with_instruction(prompts.agent_system_prompt, opening))
        setup_msg = None
        text_agent = o["text_model"] or _tm.DEFAULT_MODEL
        text_effort = o["text_effort"] or _tm.DEFAULT_EFFORT
        text_info = {"agent_model": text_agent if not fake else "offline stand-in (scripted assistant, text)", "billed_agent_model": text_agent,
                     "effort": text_effort, "live": not fake, "words_per_s": _tm.WORDS_PER_S, "think_s": _tm.THINK_S,
                     "clock": "call clock stopped while the agent's model thinks; THINK_S charged per turn; a line takes words / WORDS_PER_S",
                     "prompt_swaps_applied": swaps_applied, "prompt_swaps_missing": swaps_missing, "cue_policy": _tm.TEXT_CUE_POLICY["version"],
                     "pictures": "the newest glasses frame each turn plus any new card or pointer moment since the last turn"}
        rec.dump("text_agent_setup.json", {"system": text_system, "tools": [t["name"] for t in prompts.agent_tools], **text_info})
    else:
        setup_msg = live_setup(cs, prompts.agent_tools, with_instruction(prompts.agent_system_prompt, opening))
        from tau2.voice.audio_native.gemini.live_config import model_caps, validate_for

        validate_for(setup_msg, model_caps(cs.model), video_enabled=cs.video)  # a bridge model: the 3.8 contract, its own name
    harness = Harness()
    raw = _ThreadWriter(out / "gemini_raw.jsonl")
    from homeworld.runtime.duplex_user import build_duplex_user  # duplex: the full-duplex user, None when off

    duplex_user = None if text else build_duplex_user(scenario_config(world, scenario), o["duplex"], fake=fake, spend_cb=None if fake else spend.add)  # text: no backchannels
    if text:
        from tau2.worlds import to_openai_chat

        assistant = None
        if fake:  # the offline stand-in: the world's own scripted assistants (nothing billed), as in the voice call
            from homeworld.runtime.fake_live import ScriptedAssistant, StageOracleAssistant

            assistant = (StageOracleAssistant(stage_cfg, o["fake_opts"]) if stage_cfg is not None else ScriptedAssistant(harness, zoom=cs.zoom))
        clock, session, voice, brain = _tm.build_text_parts(live=not fake, model=text_agent, effort=text_effort, speed=o["speed"] if fake else 1.0,
                                                            system=text_system, tools=to_openai_chat(prompts.agent_tools), assistant=assistant)
        mic_wire = MicWire(None, clock)  # (no microphone: its send stamps stay empty)
    elif fake:
        from homeworld.runtime.fake_live import FakeLiveWire, ScriptedAssistant, tone_pcm

        def factory(*a: Any) -> Any:
            from homeworld.runtime.fake_live import StageOracleAssistant

            bot = (StageOracleAssistant(stage_cfg, o["fake_opts"]) if stage_cfg is not None
                   else ScriptedAssistant(harness, zoom=cs.zoom))
            return FakeLiveWire(*a, assistant=bot, close_at_s=o["close_at_s"],
                                close_code=o["close_code"], speed=2.0, think_s=o["fake_think_s"],
                                silence_end_s=float((cs.vad or {}).get("silence_duration_ms", 600)) / 1000.0,
                                barge_in=duplex_user is not None)  # duplex: her voice stops its turn

        session = HomeLiveSession(api_key="offline", setup_msg=setup_msg, clock=clock, media_resolution=cs.media_resolution,
                                  on_raw=raw, wire_factory=factory, route=route)
        synth, voice_id = tone_pcm, "offline-tone"
    else:
        session = HomeLiveSession(api_key=BRIDGE_KEY if route.bridge else os.environ["GEMINI_API_KEY"], setup_msg=setup_msg,
                                  clock=clock, media_resolution=cs.media_resolution, on_raw=raw, route=route)
        synth, voice_id = None, live_voice_id
    from tau2.user.spoken_lines import VoiceTrack

    if text:
        rec.dump("user_voice.json", {"text_mode": True, "voice": None, "note": "a text call: the user's lines are written, no voice is used"})
    else:
        session.track = VoiceTrack()
        mic_wire = MicWire(session.wire, clock)
        voice_cls = spoken_user_class()
        if cued:  # the room's sounds (cue A2) are mixed into the user's microphone
            from homeworld.runtime.mic import task_mic_class

            voice_cls = task_mic_class(voice_cls)
        voice = voice_cls(mic_wire, clock, session.track, voice_id=voice_id, spend_cb=None if fake else spend.add, synth=synth,
                          pace_with_clock=fake, model_id=run_cfg.get("tts_model"))  # the voice model
        _dump_voices(rec, voice_id, vplan)  # voice policy
    user_kind = o["user_sim"] or ("stub" if fake else "luna")
    if not fake and user_kind == "scripted" and not o["allow_scripted_user_live"]:
        raise WorldError("live calls use the user's model; pass --allow-scripted-user-live to speak the task's fixed lines instead")
    lat: Any = 0.0
    if o["user_stub_latency"] and fake:  # "2.8" or "2.8,3.55" (median, p90)
        xs = [float(x) for x in str(o["user_stub_latency"]).split(",")]
        lat = xs[0] if len(xs) == 1 else {"median": xs[0], "p90": xs[1], "max": 3 * xs[1]}
    user_sim = make_user_sim(user_kind, prompts, None if fake else spend.add, out, stub_latency_s=lat, cued=cued,
                             line_llm=run_cfg.get("user_line_llm"))
    order_seed = prompts.seed
    cfg = EpisodeConfig(name=name, seed=str(order_seed), scene=scene, room=task.get("room") or "living room", vfov_deg=vfov)
    stations, asks = _yaml_on(prompts.stations), _yaml_on(prompts.asks)
    plug_motions: list = []  # the plug motions of a bedroom call (live_plug), read by its walk
    EpCls: Any = HomeEpisode
    ep_extra: dict = {}
    if text:  # the same call loop over the text session
        EpCls, ep_extra = _tm.TextHomeEpisode, {"text_info": text_info}
    ep = EpCls(**ep_extra, world=wobj, session=session, user_sim=user_sim, voice=voice, mic_wire=mic_wire, clock=clock, settings=cs,
                       cfg=cfg, rec=rec, devices=_yaml_on([dict(d) for d in prompts.devices]),
                       walk_factory=_wobbled(_plug_walk(make_walk_factory(stations, asks, vfov, scene, cs.width, cs.height,
                                                                          walk_params=run_cfg.get("walk") or None), wobj, clock, plug_motions),
                                             settings, clock),
                       spend=spend, mode="fake" if fake else "live",
                       initial_state={d["id"]: dict(d["initial"]) for d in _yaml_on([dict(d) for d in prompts.devices]) if d.get("initial")},
                       task=task, setup_msg=setup_msg,
                       prompt_meta={"manifest": prompts.manifest(), "variant": prompts.variant, "order_seed": order_seed,
                                    "user_sim": getattr(user_sim, "kind", type(user_sim).__name__),
                                    "user_model": getattr(user_sim, "model_name", None), "openable": prompts.task.openable_enabled,
                                    "task_file": prompts.task.path, "task": prompts.task.id, "scenario": scenario,
                                    "agent_route": route.as_dict() if route is not None else {"text_mode": True, "model": text_info.get("billed_agent_model")},
                                    "agent_opening": opening.as_dict(),
                                    "user_prompt_changes": opening_changes},
                       substitute=SUBSTITUTES if world_kind == "fake" else None, opening=opening)
    harness.ep = ep
    if duplex_user is not None:  # duplex
        ep.duplex = duplex_user
        duplex_user.attach(ep)
    ep.station_faces = {st["id"]: st.get("face") for st in stations}
    ep.scene_setup = task.get("scene_setup") or []
    ep.user_actions = {a["id"]: dict(a["user_action"]) for a in asks if a.get("user_action") and a.get("id")}
    if stage_cfg is not None:  # B1, B2: the fault overlay over the card's devices; stages scored per snapshot (stages.json)
        ep.fault, ep.stage_cfg = _stages.build_overlay(stage_cfg, _stages.load_card(stage_cfg["home"])), stage_cfg
        if callable(getattr(wobj, "bedroom", None)):  # the hand carries the plug to the socket (src/pointer/live_plug.py)
            from homeworld.pointer.live_plug import install as _plug_motion

            ep.plug_motions = plug_motions
            _plug_motion(ep, wobj)
    if cued:  # the cue clock, the glasses layers, the cue rubrics (src/runtime/task_cues.py)
        from homeworld.runtime.task_cues import TaskCues

        try:  # the V3 pointer (config/world.yaml settings pointer, pointer_visibility; run.py --set)
            ep.task_cues = (_tm.TextTaskCues if text else TaskCues)(stage_cfg, pointer=pointer, pointer_visibility=str(settings.get("pointer_visibility", "cue_only")))
        except ValueError as e:
            raise WorldError(f"{scenario}: {e}") from None
        if callable(getattr(wobj, "bind", None)):  # robot_hand: every render carries the hand of that moment
            wobj.bind(ep.task_cues)
    return ep, wobj, raw


def run(world: World, scenario: str, settings: Mapping[str, Any], *, live: bool = False, name: Optional[str] = None,
        **options: Any) -> dict:
    """The world's entry (``tau2.worlds.run_call``): one call, its record written, the outcome returned. ``live`` False
 is the offline call (nothing billed), True the billed one; ``options`` are this world's own (``DEFAULTS``)."""
    ep, wobj, raw = build_call(world, scenario, settings, live=live, name=name, **options)
    try:
        out = asyncio.run(ep.run())
    finally:
        wobj.stop()
        raw.close()
    return dict(out, record=str(ep.rec.root))


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Run one HomeWorld call (offline unless --live). The same call as "
                                             "`duplexworld run --world homeworld`, with this world's own options.")
    ap.add_argument("scenario", nargs="?", default=None,
                    help="home_e03_first_light (h1) or home_e03_first_light (h21); default: config/world.yaml world.default_scenario")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="a setting of config/world.yaml (audio_visual, video, zoom, screen_text, ...); repeatable")
    ap.add_argument("--name", default=None, help="the call's folder name (default: <task>_<settings label>_[offline_]<time>)")
    ap.add_argument("--live", action="store_true", help="a real, billed call (Gemini Live, ElevenLabs, the user's model, AI2-THOR)")
    ap.add_argument("--out", default=None, help="the record folder (default: experiments/scenarios/<scenario>/<label>/<name>/record)")
    ap.add_argument("--world", dest="world_kind", choices=["fake", "thor"], default=None,
                    help="default: fake offline, thor live")
    ap.add_argument("--scene", default=None)
    ap.add_argument("--vfov", type=float, default=None, help="vertical field of view (default: the sidecar's, else config run.vfov_deg)")
    ap.add_argument("--user-sim", choices=["stub", "luna", "scripted"], default=None,
                    help="the user: her model (luna, the live default), its offline stub (stub, the offline default), or the task's fixed lines")
    ap.add_argument("--allow-scripted-user-live", action="store_true")
    ap.add_argument("--variant", default=None, help="which lamp the user faces (the task's variants; default: the task's)")
    ap.add_argument("--order-seed", default=None, help="device list order seed (default: the task id; the same in every setting)")
    ap.add_argument("--openable", type=lambda s: s.lower() in ("1", "true", "yes"), default=None)
    ap.add_argument("--persona", "--voice-persona", dest="voice_persona", default=None,
                    help="voice policy: the user persona, jessica (default), sarah or roger "
                         "(tau2.user.voices); any other name or a raw voice id stops the call before it starts")
    ap.add_argument("--lp-threads", type=int, default=None, help="renderer CPU threads (default: the sidecar's 16); 12 each when two calls run at once")
    ap.add_argument("--thor-timeout-s", type=float, default=None,
                    help="AI2-THOR's per-action wait in seconds (default: the sidecar's 30; 300 when the host is loaded)")
    ap.add_argument("--speed", type=float, default=1.0, help="offline only: run the call clock this many times faster")
    ap.add_argument("--world-delay-s", type=float, default=0.0, help="offline: every fake world call sleeps this long")
    ap.add_argument("--close-at-s", type=float, default=None, help="offline: the fake server closes the socket at this time")
    ap.add_argument("--close-code", type=int, default=1006)
    ap.add_argument("--fake-think-s", type=float, default=0.5, help="offline: the fake assistant starts this long after its end of speech detection")
    ap.add_argument("--user-stub-latency", default=None,
                    help="offline: the stub user waits this long per model line: seconds, or median,p90 for a lognormal (hw21: 2.8,3.55)")
    ap.add_argument("--model", default=None,
                    help="the assistant: gemini-3.8-live (default, config/world.yaml call.model) or a CUW baseline on its "
                         "local live bridge (transports.BRIDGES: gpt-realtime-2.1-medium, gpt-live-1-astra-medium, gpt-live-1-azastra-medium, "
                         "cascade-a1-open, cascade-a2-closed, qwen3omni-bf16-orfish); the bridge must already be running")
    ap.add_argument("--bridge-port", type=int, default=None, help="the bridge's port on 127.0.0.1 (default: the model's, transports.BRIDGES)")
    ap.add_argument("--budget-usd", type=float, default=None, help="per call cap (default: config/world.yaml call.budget_usd)")
    ap.add_argument("--ledger-cap-usd", type=float, default=None, help="default: config/world.yaml run.ledger_cap_usd")
    ap.add_argument("--task-file", default=None, help="a task yaml read in place of the scenario's (tests)")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--text", action="store_true",
                    help="a TEXT + VISION call (src/runtime/text_mode.py): turn based, no audio; the user's lines are written, the agent "
                         "(GPT-6 Astra on Azure when --live, an offline stand-in otherwise) gets the glasses frame as an image each turn")
    ap.add_argument("--text-model", default=None, help="the text agent (default azure/responses/gpt-6-astra); billed with --live")
    ap.add_argument("--text-effort", default=None, help="the text agent's reasoning effort (default medium)")
    return ap.parse_args(argv)


def main(world: World, argv: Optional[list] = None) -> int:
    """``scripts/run_call.py``: the harness's ``run_call`` with this world's options."""
    a = parse_args(argv)
    opts = {k: v for k, v in vars(a).items() if k not in ("scenario", "set", "live", "name")}
    out = run_call(world, a.scenario, a.set, live=a.live, name=a.name, **opts)
    print(json.dumps({k: out.get(k) for k in ("name", "settings_label", "mode", "ended_by", "cut_short", "episode_s", "frames_sent",
                                               "frame_gap_max_s", "frames_in_context", "tool_reply_images", "tool_calls", "user_turns",
                                               "mic_gap_max_s", "gemini_usd", "agent_usd", "mode_kind", "spend_usd_total_this_run", "final_states", "record")},
                     indent=1))
    return 0
