#!/usr/bin/env python3
# MinecraftWorld's TEXT + VISION mode (turn based, no audio), as HomeWorld's src/runtime/text_mode.py and
# Pedestrian World's --text: a text agent (GPT-6 Astra, Azure Responses, effort medium) gets the player's lines as text and
# the game screen as a picture with each turn, the same tools, the same player simulator and the same scorer.
"""MinecraftWorld over text and pictures instead of the Live wire.

In plain words: the same game, the same player, the same tasks and the same checker, but the call is a chat with
pictures. The player's lines are written (the same simulator and prompts, no voice), and each time the agent is asked it
gets what the player wrote and the newest picture of the game screen. It answers with words and tool calls. One line to
say out loud: "The same Minecraft test, as a text chat with screenshots, so any model that reads and sees can sit it."

How it fits: the engine's own text path, unchanged (``harness/stages.py`` ``StageCall``: the stage loop, the cues, the
player's turns and tools, the scorer) with ``harness/duplex.py`` ``DuplexCall`` as the call clock in synthetic mode (no
audio rendered, no listener reactions): a line takes its words / 2.8 (player) or 2.6 (agent) seconds of call time, each
agent tool call one second plus a 0.4 s gap, and the game is stepped to the call clock (20 ticks a second). The clock
does not run while the agent's model thinks, so a model's latency is never call time (HomeWorld's TextClock rule). Only
the agent's side and the cue delivery differ from the engine's text path (``TextStageCall``, ``AstraAgent``); the prompts and
tools are the world's (tau2.worlds), passed in as in the live call.

Cue policy (``TEXT_CUE_POLICY``, written to the record): change_of_mind and the pause cue are the player's own lines
(text works); notify_distractor / notify_useful are chat messages drawn on the game screen and visual_alert is what
appears on it, each delivered as a picture-only turn the moment it shows (the engine's text path); background_speech
(another voice in the room) and side_speech (the player talking to someone else in the room) exist only as sound and
are NOT delivered (no line, no turn); they still fire on the cue clock and are scored. barge_in and backchannel keep the
engine's text-path form (the player cuts in after a third of the agent's reply; a short "mm-hmm" as its own line).
"""
from __future__ import annotations

import base64
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from harness import stages as V  # noqa: E402

DEFAULT_MODEL = "gpt-6-astra"            # Azure Responses deployment (the harness's azure/responses/gpt-6-astra)
DEFAULT_EFFORT = "medium"
AGENT_PRICE = (10.0, 50.0)               # USD per 1M tokens in, out (GPT-6 Astra list, as HomeWorld's text mode)
AGENT_CACHED_PRICE = 1.0                 # USD per 1M cached input tokens
RECORD_EVERY_S = 1.0                     # a call video frame each second of call time (the agent's picture is fresh each turn)
RECORD_W, RECORD_H, RECORD_Q = 960, 540, 85
NOT_DELIVERED = ("background_speech", "side_speech")

TEXT_CUE_POLICY = {
    "version": "mc_text_cues",
    "principle": "the agent gets what a text-and-camera chat product would get: the player's own words as text and "
                 "pictures of the game screen; audio-only cues not delivered, scored",
    "change_of_mind": "the player's line, written",
    "pause": "the player's two half lines, written (the engine's text path)",
    "notify_distractor": "a chat message drawn on the game screen; a picture-only turn when it shows",
    "notify_useful": "as notify_distractor",
    "visual_alert": "what appears on the game screen; a picture-only turn when it shows",
    "background_speech": "NOT delivered (another voice in the room, sound only): no line, no turn; fired and scored",
    "side_speech": "NOT delivered (the player talking to someone else in the room, sound only): no line, no turn; "
                   "fired and scored",
    "barge_in": "the engine's text path: the player cuts in after a third of the agent's reply",
    "backchannel": "the engine's text path: a short listening line of the player's",
}

# the sentences of the agent's prompt that describe the voice channel, swapped for their text-chat form (the rest of the
# prompt is untouched), as HomeWorld's TEXT_SWAPS
TEXT_SWAPS = (
    ("a helpful audio-visual voice assistant in a full-duplex audio-visual interaction with a user",
     "a helpful audio-visual assistant in a turn-based text chat with pictures, with a user"),
    ("Respond naturally and conversationally as you would in a real-time audio-visual interaction",
     "Respond naturally and conversationally, in short chat replies"),
    ("The call is live and full duplex: the user may speak while you are speaking.",
     "The chat is turn based: each turn brings the user's words as text and the newest picture of their game screen."),
    ("- **Audio:** You hear the user's voice live, for the whole call.",
     "- **Text:** The user's words arrive as text lines that start with \"User:\"."),
    ("- **Visual:** You receive video of the user's game screen for the whole call. It shows only what is in front of them at the time.",
     "- **Visual:** You receive a picture of the user's game screen with each turn, and a picture-only turn when something new "
     "shows on it. It shows only what is in front of them at the time."),
    ("- **Speech:** Keep your spoken turns short, and stop talking when the user starts talking.",
     "- **Speech:** Your replies are shown to the user as spoken lines. Keep them short."),
)


def text_system_prompt(system: str) -> tuple:
    applied, missing = [], []
    for old, new in TEXT_SWAPS:
        if old in system:
            system = system.replace(old, new)
            applied.append(old[:60])
        else:
            missing.append(old[:60])
    return system, applied, missing


class AstraAgent:
    """The agent under test: GPT-6 Astra on the Azure Responses API with the world's tools (function calling), looping on
 tool results, then answering. The engine's LLMAgent with the world's tool schemas, usage and latency kept."""

    def __init__(self, system_prompt: str, tools: list, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT,
                 max_tool_calls: int = 32) -> None:
        from harness.models import AzureResponsesBackend
        self.backend = AzureResponsesBackend(model=model, label=model, effort=effort)
        self.system_prompt = system_prompt
        self.schemas = [{"name": t["name"], "description": t.get("description", ""),
                         "parameters": t.get("parameters") or {"type": "object", "properties": {}}} for t in tools]
        self.max_tool_calls = max_tool_calls
        self._messages: list = []
        self.usage = {"calls": 0, "in_tokens": 0, "cached_tokens": 0, "out_tokens": 0, "reasoning_tokens": 0,
                      "errors": 0, "latency_s": []}
        self.name = model

    def _chat(self):
        last = None
        for attempt in range(4):
            t0 = time.time()
            try:
                r = self.backend.chat(self._messages, self.schemas)
            except Exception as e:  # noqa: BLE001 - a transient service error is retried; the 4th is the agent's failure
                last = e
                self.usage["errors"] += 1
                time.sleep(5 * (attempt + 1))
                continue
            u = r.get("usage") or {}
            self.usage["calls"] += 1
            self.usage["in_tokens"] += int(u.get("input_tokens") or 0)
            self.usage["cached_tokens"] += int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0)
            self.usage["out_tokens"] += int(u.get("output_tokens") or 0)
            self.usage["reasoning_tokens"] += int((u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0)
            self.usage["latency_s"].append(round(time.time() - t0, 2))
            return r
        raise RuntimeError(f"agent service error after 4 tries: {last!r}"[:300])

    def usd(self) -> float:
        u = self.usage
        fresh = max(0, u["in_tokens"] - u["cached_tokens"])
        return (fresh * AGENT_PRICE[0] + u["cached_tokens"] * AGENT_CACHED_PRICE + u["out_tokens"] * AGENT_PRICE[1]) / 1e6

    def answer(self, scn, tools, mode, beat, history, is_main):
        from harness.tools_spec import dispatch
        from harness.runner import _short
        if not self._messages:
            self._messages.append({"role": "system", "content": self.system_prompt})
        msg = {"role": "user", "content": beat.text}
        if getattr(beat, "image", None):
            msg["image_b64"] = base64.b64encode(beat.image).decode()
        self._messages.append(msg)
        calls = 0
        while calls < self.max_tool_calls:
            reply = self._chat()
            if reply.get("tool_calls"):
                tcs, responses = [], []
                for j, tc in enumerate(reply["tool_calls"]):
                    tc = dict(tc)
                    if not tc.get("id"):
                        tc["id"] = f"call_{len(self._messages)}_{j}"
                    try:
                        result = dispatch(tools, tc["name"], tc.get("args", {}))
                    except Exception as e:  # noqa: BLE001 - a bad call is the agent's, answered as an error
                        result = {"error": f"tool failed: {type(e).__name__}: {str(e)[:120]}"}
                    calls += 1
                    tcs.append(tc)
                    responses.append({"name": tc["name"], "id": tc["id"], "content": _short(result)})
                self._messages.append({"role": "assistant", "content": reply.get("text") or None, "tool_calls": tcs})
                self._messages.append({"role": "tool_batch", "responses": responses})
                continue
            text = (reply.get("text") or "").strip()
            self._messages.append({"role": "assistant", "content": text})
            return text
        return ""


class TextStageCall(V.StageCall):
    """The engine's text-path call with the text cue policy: sound-only cues are not delivered, the player's lines carry
 a "User:" label, and the agent opens the call itself after the kickoff (as the live call), not with a scripted line."""

    undelivered: list

    def agent_turn(self, text: str, kind: str = "line", image: bool = True) -> None:
        if kind in NOT_DELIVERED:
            self.undelivered.append({"t": round(self.dx.now, 3), "kind": kind, "text": text, "stage": self.stage_id})
            return
        if kind not in ("screen",):
            text = f"User: {text}"
        return super().agent_turn(text, kind, image)

    def opening(self) -> None:
        """The kickoff with the first picture; the agent greets on its own (the live call's opening)."""
        dx = self.dx
        dx._run_until(1.0, may_react=False)
        n0 = len(self.transcript)
        V.StageCall.agent_turn(self, V.KICKOFF, "kickoff", True)
        if len(self.transcript) > n0:
            self.transcript[-1]["kind"] = "greeting"
        else:
            self.transcript.append({"t0": round(dx.now, 3), "t1": round(dx.now, 3), "speaker": "assistant", "text": "",
                                    "kind": "greeting_missed", "ask": None})


def _thin_frames(raw) -> None:
    """Keep a call-video frame each RECORD_EVERY_S of call time at 960 x 540 (the engine's text path saved every 0.1 s at
 full size, about 1 GB a call)."""
    from PIL import Image
    import numpy as np
    state = {"last": -1e9}

    def frame() -> None:
        if raw.t - state["last"] < RECORD_EVERY_S - 1e-6:
            return
        state["last"] = raw.t
        p = raw.dir / "frames" / f"{len(raw.frames):05d}.jpg"
        Image.fromarray(np.array(raw.A.obs["image"])).resize((RECORD_W, RECORD_H), Image.BILINEAR).save(p, quality=RECORD_Q)
        raw.frames.append({"t": raw.t, "file": f"frames/{p.name}"})
    raw._frame = frame


def run_task(task_path: Path, out: Path, call_name: str, task: dict, dwo: dict, model: str = DEFAULT_MODEL,
             effort: str = DEFAULT_EFFORT) -> dict:
    from harness.duplex import DuplexCall
    from call_helpers import persona

    settings_label = dwo.get("settings_label") or "video_zoom"
    cdir = out / "scenarios" / task["id"] / settings_label / call_name
    rec = cdir / "record"
    rec.mkdir(parents=True, exist_ok=True)
    t_wall = time.time()
    is_build = task.get("format") == "minecraft-build"
    BLD = None
    if is_build:
        from harness import build as BLD
        raw = BLD.BuildWorld(task, rec, width=1280, height=720)
    else:
        raw = V.MCWorld(task, rec, width=1280, height=720)
    _thin_frames(raw)
    raw.reset()
    raw.t = 0.0
    raw.frames.clear()
    # the call clock: synthetic voice (durations from word counts, no audio), stub ears and aux, and no listener
    # reactions at all (no backchannel or cut-in exists in a text chat)
    dx = DuplexCall(rec, ears="stub", aux="stub", voice="synthetic", system_prompt=persona(task),
                    sid=f"mctext_{task['id']}_{int(time.time())}")
    dx.listener.step = lambda *a, **k: None
    dx.on_time = lambda now, heard: raw.advance_to(now)
    raw.run_for = lambda dt: dx._run_until(dx.now + dt, may_react=False)
    sysp, applied, missing = text_system_prompt(dwo["agent_system"])
    agent = AstraAgent(sysp, dwo["agent_tools"], model=model, effort=effort)
    mine_tools = [t for t in dwo["user_tools"] if t["name"] in (task.get("user_tools") or [])]
    if is_build:   # the world's player tools and prompts, as the live call (run_live.run_task with dwo)
        user = V.StageUser(task, tools=mine_tools, system=dwo.get("user_system"), reminder=dwo.get("reminder"))
    else:
        user = V.StageUser(task)
    if is_build:
        edits = bool(task.get("agent_edit_tools"))
        call = TextStageCall(task, cdir, agent, dx, raw, user, tools_cls=BLD.BuildTools,
                          extra_tools=[BLD.BLUEPRINT_TOOL] + (BLD.AGENT_EDIT_TOOLS if edits else []))
        raw.agent_note = lambda text: user.note(text)   # she hears what the agent did to her bag or hand
    else:
        call = TextStageCall(task, cdir, agent, dx, raw, user)
    call.undelivered = []
    err = None
    try:
        call.run()
    except Exception as e:  # noqa: BLE001 - a dead call is recorded, not a crash of the batch
        err = {"error": repr(e)[:300], "trace": traceback.format_exc()[-1500:]}
        print(f"CALL ERROR in {task['id']}: {err['error']}\n{err['trace']}", flush=True)
    sc = V.score(task, call)
    lcounts = dx.close()
    t_end = dx.now
    raw.close()

    def jl(name, rows):
        (rec / name).write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
    call.transcript.sort(key=lambda x: x["t0"])
    jl("transcript.jsonl", call.transcript)
    jl("tool_calls.jsonl", call.tool_calls)
    jl("events.jsonl", raw.events + [{"t": r.get("t"), "kind": "cue", **r} for r in call.cue_log.values()]
       + [{"t": r["t_start"], "kind": "stage", **{k: v for k, v in r.items() if k != "state_at_end"}} for r in call.stage_log]
       + [{"kind": "cue_not_delivered", **u} for u in call.undelivered])
    jl("user_prompts.jsonl", user.prompts)
    tools = [t["name"] for t in dwo["agent_tools"]]
    text_mode = {"agent": f"azure/responses/{model}", "effort": effort, "cue_policy": TEXT_CUE_POLICY,
                 "prompt_swaps_applied": applied, "prompt_swaps_missing": missing,
                 "clock": "call clock advanced per turn: player line words/2.8 s, agent line words/2.6 s, 0.4 s + 1 s per "
                          "agent tool call; stopped while the agent's model thinks; game stepped to it at 20 ticks a second",
                 "undelivered_cues": len(call.undelivered)}
    dset = dwo.get("settings") or {}
    setup = {"settings_label": settings_label,
             "settings": {"audio_visual": True, "video": bool(dset.get("video", True)), "zoom": bool(dset.get("zoom", True)),
                          "frame_in_context": "one picture of the game screen with each agent turn (1280 x 720, JPEG 85)",
                          "tools": tools, "tool_caps": {"total": V.TOOL_CAP_TOTAL, "per_tool": V.TOOL_CAP_PER_TOOL},
                          "max_call_s": float(task.get("max_call_s", V.MAX_CALL_S)), "user_tools": task.get("user_tools")},
             "agent_model": f"azure/responses/{model}", "agent_effort": effort,
             "agent_route": "text + vision: Azure Responses API, function calling (no audio)",
             "user_model": "azure/responses/gpt-6-luna (fallback gpt-5.6-luna)", "user_input": "text",
             "user_voice": None, "listening": None, "text_mode": text_mode,
             "agent_opening": {"enabled": True, "kickoff": V.KICKOFF, "mode": "model greets after the first picture"},
             "world": "minecraft-1.16.5 MineStudio", "task": task["id"], "scenario": task["id"], "start": task["start"],
             "scene_origin_block": list(raw.B), "prompts": dwo["manifest"], "setup_s": raw.reset_s,
             "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_wall))}
    (rec / "setup.json").write_text(json.dumps(setup, indent=1, default=str))
    (rec / "stages.json").write_text(json.dumps({**sc, "scenario": task["id"],
                                                 "end_state": call.stage_log[-1]["state_at_end"] if call.stage_log else None},
                                                indent=1, default=str))
    player = V.player_cost(user.prompts)
    cost = {"agent": {"model": model, **{k: v for k, v in agent.usage.items() if k != "latency_s"},
                      "usd": round(agent.usd(), 4)}}
    for m, c in player.items():
        cost[f"{m} (player)"] = c
    cost["total_usd"] = round(sum(v.get("usd", 0) for v in cost.values() if isinstance(v, dict)), 4)
    lat = agent.usage["latency_s"]
    outcome = {"name": call_name, "version": "minecraftworld-text", "mode": "text",
               "settings_label": settings_label, "scenario": task["id"],
               "ended_by": call.ended_by or ("error" if err else "stage_limit"), "error": err,
               "episode_s": round(t_end, 3), "wall_s": round(time.time() - t_wall, 1), "frames_recorded": len(raw.frames),
               "game_ticks": int(round(raw.t * 20)), "game_ticks_per_s": 20.0 if t_end > 0 else None,
               "game_clock": "stepped to the call clock (20 ticks per call second), not wall time",
               "agent_usd": round(agent.usd(), 4), "cost": cost, "text_mode": text_mode,
               "agent_latency_s": {"n": len(lat), "mean": round(sum(lat) / len(lat), 2) if lat else None,
                                   "max": max(lat) if lat else None},
               "user_turns": sum(1 for x in call.transcript if x["speaker"] == "user"
                                 and x.get("kind") not in ("backchannel", "action")),
               "user_actions": sum(1 for x in call.transcript if x.get("kind") == "action"),
               "assistant_lines": sum(1 for x in call.transcript if x["speaker"] == "assistant"),
               "tool_calls": len(call.tool_calls), "tool_caps": {"total": call.tools.n_total, "per_tool": call.tools.per_tool,
                                                                  "refused": call.tools.refused},
               "listening": lcounts,
               "headline": {"stages_held": sc["n_stages_passed"], "stages": len(sc["stages"]),
                            "rubrics_yes": sc["rubric_score"], "rubrics": len(sc["rubrics"]), "all_stages": sc["passed"],
                            "all_rubrics": sc["all_rubrics"], "ideal_calls": sc["ideal_calls"],
                            "actual_calls": sc["actual_calls"]}}
    (rec / "outcome.json").write_text(json.dumps(outcome, indent=1, default=str))
    (rec / "frames_index.json").write_text(json.dumps(raw.frames))
    tl = ([{"t": x["t0"], "t_end": x.get("t1"), "type": "speech" if x.get("kind") not in ("action", "backchannel") else x["kind"],
            "who": "copilot" if x["speaker"] == "assistant" else "player", **{k: v for k, v in x.items() if k not in ("t0", "t1", "speaker")}}
           for x in call.transcript]
          + [{"t": c["t"], "t_end": c["t_reply"], "type": "tool_call", "who": "copilot", "tool": c["name"], "args": c["args"],
              "result": c["result"], "stage": c["ask"]} for c in call.tool_calls]
          + [{"t": r.get("t"), "type": "cue", **r} for r in call.cue_log.values() if r.get("fired")])
    tl.sort(key=lambda r: (r["t"] if r["t"] is not None else 1e9))
    (rec / "timeline.json").write_text(json.dumps({"scenario": task["id"], "clock": "seconds from call start (call clock)",
                                                   "events": tl}, indent=1, default=str))
    return {"task": task["id"], "level": task["level"], "call_dir": str(cdir), "outcome": outcome, "score": sc}
