#!/usr/bin/env python3
# One Minecraft world call with the agent on Gemini Live (harness/live/call.py), recorded in the Smart home layout.
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from harness import stages as V  # noqa: E402
from harness.live import call as L  # noqa: E402
from call_helpers import agent_prompt, encode, persona  # noqa: E402

SETTINGS = "video_live"   # 1 fps video, open mic, the copilot's own voice (HomeWorld's video setting)


def run_task(task_path: Path, out: Path, call_name: str, model: str, task: dict = None, dwo: dict = None) -> dict:
    """One live call. ``task``/``dwo``: the task (from its task file) and the call's prompts, tools and settings label
 as tau2.worlds built them (worlds/minecraftworld/src/runtime/run.py)."""
    from harness.duplex import luna_aux, vap_up
    from harness.env import get
    from harness.tools_spec import tools_for_mode
    from tau2.user import voices as VOICES

    task = task or V.load_task(task_path)
    settings_label = (dwo or {}).get("settings_label") or SETTINGS
    cdir = out / "scenarios" / task["id"] / settings_label / call_name
    rec = cdir / "record"
    rec.mkdir(parents=True, exist_ok=True)
    t_wall = time.time()
    is_build = task.get("format") == "minecraft-build"
    if is_build:
        from harness import build as BLD
        raw = BLD.BuildWorld(task, rec, width=L.FRAME_W, height=L.FRAME_H)
    else:
        raw = V.MCWorld(task, rec, width=L.FRAME_W, height=L.FRAME_H)
    raw.reset()                                      # scene set and warm before call clock 0 (HomeWorld _zero_clock)
    clock = L.WallClock()
    eng = L.Engine(raw, clock)
    world = L.LockedWorld(eng)
    raw.t = 0.0
    raw.frames.clear()
    sysp, sys_files = agent_prompt()
    tools = tools_for_mode("audio_visual") + ([BLD.BLUEPRINT_TOOL] if is_build else [])
    edits = bool(task.get("agent_edit_tools")) and is_build   # the copilot can craft and equip for her
    if edits:
        tools += BLD.AGENT_EDIT_TOOLS
    if dwo:   # the world's prompt and tools (duplexworld-tools/1, packed by tau2.worlds.to_gemini)
        sysp, sys_files = dwo["agent_system"], []
        tools = dwo["agent_tools"]
    setup_msg = L.live_setup(sysp, tools)
    if dwo:
        setup_msg["setup"]["tools"] = dwo["gemini_tools"]
    setup_msg["setup"]["model"] = model
    L.apply_model_rules(setup_msg["setup"], model)   # Gemini 4 Live: thinkingConfig HIGH, NON_BLOCKING only
    per = VOICES.resolve_persona()                    # the harness's user persona (default jessica)
    pname = getattr(per, "name", str(per))
    voice_id = per.voice_id
    tts_model = "eleven_v4_turbo"
    # A model behind the local live bridge (the no-vision baseline: GPT Live, gpt-live-1-azastra-medium):
    # MCW_AGENT_ENDPOINT is the bridge's Gemini-wire URL on 127.0.0.1; the bridge ignores the key; the usage is priced at
    # the bridge's GPT Live prices (Live audio in 0.8333 per 1M ms, Astra text 10 in and 50 out per 1M), (agent_prices_per_mtok)
    bridge_ep = os.environ.get("MCW_AGENT_ENDPOINT") or ""
    if bridge_ep:
        L.PRICE_PER_M.update({"AUDIO_in": 0.8333, "IMAGE_in": 0.0, "VIDEO_in": 0.0, "TEXT_in": 10.0, "TEXT_out": 50.0,
                              "AUDIO_out": 0.0, "thinking": 50.0})
    rig = L.LiveRig(rec=rec, engine=eng, setup_msg=setup_msg,
                    api_key=(os.environ.get("LIVE_BRIDGE_KEY") or "local-bridge") if bridge_ep else get("GEMINI_API_KEY"), voice_id=voice_id,
                    tts_model=tts_model, persona=persona(task), describe=raw.describe, aux=luna_aux(),
                    sid=f"mclive_{task['id']}_{int(time.time())}", **({"endpoint": bridge_ep} if bridge_ep else {}))
    if L.is_gemini4(model):
        rig.thinking_price = L.GEMINI4_THINKING_PRICE
    dset = (dwo or {}).get("settings") or {}
    rig.send_video = bool(dset.get("video", True))
    rig.screen_text = bool(dset.get("screen_text", False))
    rig.wire.allow_context_text = rig.screen_text
    from harness import duplex as DUP
    aux0 = len(DUP.AUX_USAGE)
    dx = L.LiveDX(rig)
    if is_build:
        mine_tools = [t for t in BLD.BUILD_USER_TOOLS if t["name"] in (task.get("user_tools") or [x["name"] for x in BLD.BUILD_USER_TOOLS])]
        if dwo:
            mine_tools = [t for t in dwo["user_tools"] if t["name"] in (task.get("user_tools") or [])]
        user = V.StageUser(task, tools=mine_tools, system=(dwo or {}).get("user_system"), reminder=(dwo or {}).get("reminder"))
        call = L.LiveStageCall(task, cdir, None, dx, world, user, tools_cls=BLD.BuildTools,
                            extra_tools=[BLD.BLUEPRINT_TOOL] + (BLD.AGENT_EDIT_TOOLS if edits else []), rig=rig)
        raw.agent_note = lambda text: user.note(text)   # she hears what the copilot did to her bag or hand
    else:
        user = V.StageUser(task)
        call = L.LiveStageCall(task, cdir, None, dx, world, user, rig=rig)
    err: dict = {}

    def worker() -> None:
        try:
            call.run()
        except Exception as e:  # noqa: BLE001 - a dead call is recorded, not a crash of the batch
            err.update(error=repr(e)[:300], trace=traceback.format_exc()[-1500:])

    clock.t0 = time.monotonic()                      # call clock 0: the session opens now
    eng.start()
    try:
        asyncio.run(rig.main(worker))
    except Exception as e:  # noqa: BLE001
        err.setdefault("error", repr(e)[:300])
        err.setdefault("trace", traceback.format_exc()[-1500:])
    t_end = clock.now()
    eng.stop()
    if err:
        print(f"CALL ERROR in {task['id']}: {err['error']}\n{err.get('trace', '')}", flush=True)
    if hasattr(call, "finalize_live_cues"):
        call.finalize_live_cues()
    sc = V.score(task, call)
    fin = rig.finish()
    if getattr(call, "sil", None) is not None:   # the shared silence policy's record (notes, nudges, settings)
        call.sil.write(rec)
    raw.close()

    def jl(name, rows):
        (rec / name).write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
    call.transcript.sort(key=lambda x: x["t0"])
    jl("transcript.jsonl", call.transcript)
    jl("tool_calls.jsonl", call.tool_calls)
    jl("events.jsonl", raw.events + [{"t": r.get("t"), "kind": "cue", **r} for r in call.cue_log.values()]
       + [{"t": r["t_start"], "kind": "stage", **{k: v for k, v in r.items() if k != "state_at_end"}} for r in call.stage_log])
    jl("user_prompts.jsonl", user.prompts)
    files = [task_path, *sys_files, V.FD_HARNESS / "prompts/audio_visual/user/system_prompt.md",
             V.FD_HARNESS / "prompts/shared/user/reminder.md", ROOT / "prompts/audio_visual/world/user/world_guidelines.md"]
    gaps = rig.frame_gaps
    setup = {"settings_label": settings_label,
             "settings": {"audio_visual": True, "video": rig.send_video, "screen_text": rig.screen_text, "video_fps": L.VIDEO_FPS, "width": L.FRAME_W,
                          "height": L.FRAME_H, "jpeg_quality": L.FRAME_Q, "media_resolution": "MEDIA_RESOLUTION_HIGH",
                          "frame_in_context": False, "zoom": bool(dset.get("zoom", True)), "tools": [t["name"] for t in tools],
                          "tool_caps": {"total": V.TOOL_CAP_TOTAL, "per_tool": V.TOOL_CAP_PER_TOOL},
                          "max_call_s": float(task.get("max_call_s", V.MAX_CALL_S)), "mic_chunk_s": L.MIC_CHUNK_S,
                          "post_turn_idle_s": L.POST_TURN_IDLE_S, "user_tools": task.get("user_tools")},
             "agent_model": model,
             "agent_thinking_level": ((setup_msg["setup"].get("generationConfig") or {}).get("thinkingConfig") or {}).get("thinkingLevel"),
             "user_reasoning_effort": os.environ.get("MC_USER_EFFORT", "none"),
             "agent_route": ("GPT Live (gpt-live-1, Live API) behind the live bridge, client delegation to GPT-6 Astra on Azure at medium"
                             if bridge_ep else "Gemini Live (BidiGenerateContent websocket, harness LiveWireSession)"),
             **({"agent_endpoint": bridge_ep, "agent_prices_per_mtok": dict(L.PRICE_PER_M)} if bridge_ep else {}),
             **({"agent_prices_per_mtok": {**L.PRICE_PER_M, "thinking": rig.thinking_price}} if (L.is_gemini4(model) and not bridge_ep) else {}),
             **({"agent_prompt_mode": "no_vision", "no_vision_dropped_cues": task.get("no_vision_dropped_cues") or []}
                if os.environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision" else {}),
             "agent_voice": L.VOICE, "user_model": "azure/responses/gpt-6-luna (fallback gpt-5.6-luna)",
             "user_input": "spoken", "user_voice": {"persona": pname, "tts": f"elevenlabs {tts_model}"},
             "listening": {"ears": rig.ears_kind, "aux": "gpt-6-luna (fallback gpt-5.6-luna)"},
             "user_spec": {"user_effort": os.environ.get("MC_USER_EFFORT", "none"),
                           "cutin_deadline_s": rig.listener.s.cutin_deadline_s if rig.listener else None,
                           "post_turn_idle_s": L.POST_TURN_IDLE_S, "own_line_gap_s": L.OWN_LINE_GAP_S, "opening_wait_s": L.OPENING_WAIT_S,
                           "fillers": True, "yield_on_overlap": True, "listen_settings": rig.listener.s.as_dict() if rig.listener else None},
             "agent_opening": {"enabled": True, "kickoff": V.KICKOFF, "mode": "model greets after the first frame"},
             "world": "minecraft-1.16.5 MineStudio", "game_clock": "20 ticks per wall second from call clock 0 "
             "(paced; the game time is the call time)", "task": task["id"], "scenario": task["id"],
             "start": task["start"], "scene_origin_block": list(raw.B),
             "gemini_setup": "gemini_setup.json",
             "prompts": (dwo["manifest"] if dwo else {"manifest": {"mode": "audio_visual", "files": {str(f): V.sha(f) for f in files}}}),
             "setup_s": raw.reset_s, "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_wall))}
    (rec / "setup.json").write_text(json.dumps(setup, indent=1, default=str))
    (rec / "gemini_setup.json").write_text(json.dumps(setup_msg, indent=1))
    (rec / "stages.json").write_text(json.dumps({**sc, "scenario": task["id"],
                                                 "end_state": call.stage_log[-1]["state_at_end"] if call.stage_log else None},
                                                indent=1, default=str))
    outcome = {"name": call_name, "version": (dwo or {}).get("version") or "minecraft-live", "mode": "live",
               "settings_label": settings_label,
               "scenario": task["id"], "ended_by": call.ended_by or ("error" if err else "stage_limit"),
               "error": err or None, "episode_s": round(t_end, 3), "wall_s": round(time.time() - t_wall, 1),
               "frames_sent": rig.n_frames, "frame_gap_mean_s": round(sum(gaps) / len(gaps), 3) if gaps else None,
               "frame_gap_max_s": round(max(gaps), 3) if gaps else None, "game_ticks": eng.ticks,
               "game_ticks_per_s": round(eng.ticks / max(1.0, t_end), 2), "game_lag_max_s": round(eng.max_lag_s, 3),
               "frames_recorded": len(raw.frames), "gemini_usd": round(rig.usd, 4),
               "thoughts_tokens": rig.thoughts_tokens, "turn_complete_in_progress": rig.in_progress_turns,
               "cost": _cost(rig, user, call, DUP.AUX_USAGE[aux0:]),
               "user_turns": sum(1 for x in call.transcript if x["speaker"] == "user"
                                 and x.get("kind") not in ("backchannel", "action", "filler")),
               "user_actions": sum(1 for x in call.transcript if x.get("kind") == "action"),
               "assistant_lines": sum(1 for x in call.transcript if x["speaker"] == "assistant"),
               "heard_user_lines": len(rig.heard_user),
               "tool_calls": len(call.tool_calls), "tool_caps": {"total": call.tools.n_total, "per_tool": call.tools.per_tool,
                                                                  "refused": call.tools.refused},
               "session_close": rig.closed, **fin,
               "headline": {"stages_held": sc["n_stages_passed"], "stages": len(sc["stages"]),
                            "rubrics_yes": sc["rubric_score"], "rubrics": len(sc["rubrics"]), "all_stages": sc["passed"],
                            "all_rubrics": sc["all_rubrics"], "ideal_calls": sc["ideal_calls"],
                            "actual_calls": sc["actual_calls"]}}
    (rec / "outcome.json").write_text(json.dumps(outcome, indent=1, default=str))
    (rec / "frames_index.json").write_text(json.dumps(raw.frames))
    tl = ([{"t": x["t0"], "t_end": x.get("t1"), "type": "speech" if x.get("kind") not in ("action", "backchannel", "filler") else x["kind"],
            "who": "copilot" if x["speaker"] == "assistant" else "player", **{k: v for k, v in x.items() if k not in ("t0", "t1", "speaker")}}
           for x in call.transcript]
          + [{"t": c["t"], "t_end": c["t_reply"], "type": "tool_call", "who": "copilot", "tool": c["name"], "args": c["args"],
              "result": c["result"], "stage": c["ask"]} for c in call.tool_calls]
          + [{"t": r.get("t"), "type": "cue", **r} for r in call.cue_log.values() if r.get("fired")]
          + [{"t": e["t"], "type": "game_event", **{k: v for k, v in e.items() if k != "t"}} for e in raw.events
             if e["kind"] in ("chat", "spawn", "mine_done", "craft", "place", "feed_sheep", "shear_sheep", "dye_sheep",
                              "break_block", "sheep_led_in", "sheep_let_loose")])
    tl.sort(key=lambda r: (r["t"] if r["t"] is not None else 1e9))
    (rec / "timeline.json").write_text(json.dumps({"scenario": task["id"], "clock": "seconds from call start (wall clock)",
                                                   "audio_channels": {"left": "copilot", "right": "player"},
                                                   "events": tl}, indent=1, default=str))
    if raw.frames:
        encode(rec, cdir / "page", raw.frames)
    return {"task": task["id"], "level": task["level"], "call_dir": str(cdir), "outcome": outcome, "score": sc}


# ElevenLabs bills characters; USD here is an estimate at an assumed $0.05 per 1,000 characters (API Turbo/Flash tier);
# the character count is the exact quantity
ELEVEN_USD_PER_1K = 0.05


def _cost(rig, user, call, aux_rows) -> dict:
    spoken = [x for x in call.transcript if x["speaker"] == "user" and x.get("kind") != "action"]
    chars = sum(len(x.get("text") or "") for x in spoken)
    player = V.player_cost(user.prompts)
    aux = {}
    for r in aux_rows:
        a = aux.setdefault(r["model"], {"calls": 0, "in_tokens": 0, "out_tokens": 0, "usd": 0.0})
        a["calls"] += 1; a["in_tokens"] += r["in_tokens"]; a["out_tokens"] += r["out_tokens"]; a["usd"] += r["usd"]
    for a in aux.values():
        a["usd"] = round(a["usd"], 5)
    out = {"gemini_live": {"usd": round(rig.usd, 4)},
           "elevenlabs": {"model": "eleven_v4_turbo", "lines": len(spoken), "characters": chars,
                          "usd": round(chars / 1000 * ELEVEN_USD_PER_1K, 4), "usd_note": "estimate at $0.05 / 1k chars"}}
    for m, c in player.items():
        out[f"{m} (player)"] = c
    for m, c in aux.items():
        out[f"{m} (listener aux)"] = c
    out["total_usd"] = round(sum(v.get("usd", 0) for v in out.values() if isinstance(v, dict)), 4)
    return out
