# MinecraftWorld's entry (config/world.yaml world.entry), called by tau2.worlds.run_call as
# entry(world, scenario, settings, live=False, name=None, **options)
"""One MinecraftWorld call.

``live=True`` is a real, billed call: Gemini Live is the agent, GPT-6 Luna the player with an ElevenLabs voice, in the
real game (Minecraft 1.16.5 through MineStudio). The prompts and tools are the harness's (``tau2.worlds.build_prompts``,
``load_tools``, ``to_gemini``) from this world's files; the game and the call loop are the MinecraftWorld engine
(``paths.engine_root``: ``scripts/run_live.py`` ``run_task``, ``harness/live/call.py``, ``harness/stages.py``,
``harness/build.py``), which runs in the game's own interpreter, so this module must run there too (see
``scripts/run_call.sh``).

``live=False`` is the free gate: every stage's oracle actions replayed in the real game must pass its check and its
wrong oracle must fail it (the engine's ``scripts/replay_oracle.py``), no model and nothing billed.

The record goes to ``experiments/scenarios/<task>/<settings label>/<name>/record/`` (HomeWorld's layout) with the
engine's files (setup, transcript, tool_calls, events, stages, outcome, timeline, audio, frames) plus ``reach.json``
(the reach rule) and ``prompts/`` (the agent and user system prompts as sent).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import yaml


def _path(world, key: str) -> Path:
    spec = (world.section("paths") or {})[key]
    raw = os.environ.get(spec.get("env") or "", "") or spec["path"]
    p = Path(raw)
    return p if p.is_absolute() else (world.root / p).resolve()


def prepare(world, scenario: str, settings: dict) -> dict:
    """The task (validated), the call's prompts and tools as the harness builds them, and the engine form."""
    import importlib

    from tau2.worlds import build_prompts, load_tools, settings_label, to_gemini
    T = importlib.import_module(f"{world.name}.tasks_mc")
    path = T.task_path(scenario)
    doc = T.load(path)
    bad = T.problems(doc, path)
    if bad:
        raise ValueError(f"{scenario}: the task does not validate: {bad}")
    if not settings.get("audio_visual"):
        raise ValueError("MinecraftWorld has no voice-mode prompts yet: run with audio_visual=true")
    prompts = build_prompts(world, scenario, settings)
    tools = load_tools(world, settings)
    agent = [t for t in tools.agent if t["name"] in doc["tools"]]
    user = [t for t in tools.user if t["name"] in doc["user_tools"]]
    call = world.section("call") or {}
    engine_task = T.to_engine(doc, float(call.get("max_call_s", 600.0)))
    # The no-vision baseline: DWO_AGENT_PROMPT_MODE=no_vision with video and zoom off. The agent gets no
    # picture and its prompts come from prompts/no_vision; the user is the paper's (audio_visual prompt, her own view). The silent
    # visual cues (codes V1 V2 V3: the chat notifications and the on-screen alerts, a mob, fire, nightfall, a storm) are not
    # fired, so they are not scored either; the spoken cues (A, D codes) are unchanged.
    if os.environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision":
        if settings.get("video", True) or settings.get("zoom", True):
            raise ValueError("no_vision runs with --set video=false --set zoom=false")
        dropped = [c["id"] for c in engine_task.get("cues") or [] if str(c.get("code", "")).startswith("V")]
        engine_task["cues"] = [c for c in engine_task.get("cues") or [] if not str(c.get("code", "")).startswith("V")]
        engine_task["no_vision_dropped_cues"] = dropped
    return {"doc": doc, "path": path, "engine_task": engine_task,
            "label": settings_label(world, settings), "prompts": prompts, "agent_tools": agent, "user_tools": user,
            "gemini_tools": to_gemini(agent), "call": call}


def run(world, scenario: str, settings: dict, live: bool = False, name: Optional[str] = None, **options: Any) -> dict:
    prep = prepare(world, scenario, settings)
    engine = _path(world, "engine_root")
    runs = _path(world, "runs")
    name = name or f"{'gemini' if live else 'gate'}_{time.strftime('%m%d_%H%M%S')}"
    if not live:
        return gate(world, prep, engine, runs, name)
    for p in (engine, engine / "scripts"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    if not options.get("text"):
        import run_live  # the engine's live runner (scripts/run_live.py)

    pr = prep["prompts"]
    dwo = {"agent_system": pr.agent_system, "user_system": pr.user_system, "reminder": pr.reminder,
           "agent_tools": prep["agent_tools"], "gemini_tools": prep["gemini_tools"], "user_tools": prep["user_tools"],
           "settings_label": prep["label"], "settings": dict(settings), "version": "minecraftworld-live",
           "manifest": {"manifest": pr.manifest(), "world": str(world.root), "scenario_file": str(prep["path"])}}
    if options.get("text"):   # the text + vision mode: GPT-6 Astra over text and pictures (scripts/run_text.py)
        import run_text
        r = run_text.run_task(prep["path"], runs, name, prep["engine_task"], dwo,
                              model=options.get("text_model") or run_text.DEFAULT_MODEL,
                              effort=options.get("text_effort") or run_text.DEFAULT_EFFORT)
    else:
        model = options.get("model") or prep["call"].get("model")
        r = run_live.run_task(prep["path"], runs, name, model, task=prep["engine_task"], dwo=dwo)
    cdir = Path(r["call_dir"])
    rec = cdir / "record"
    (rec / "prompts").mkdir(exist_ok=True)
    (rec / "prompts" / "agent_system.md").write_text(pr.agent_system)
    (rec / "prompts" / "user_system.md").write_text(pr.user_system)
    if options.get("text"):
        (rec / "prompts" / "agent_tools.json").write_text(json.dumps(prep["agent_tools"], indent=1))
    else:
        (rec / "prompts" / "gemini_tools.json").write_text(json.dumps(prep["gemini_tools"], indent=1))
    r["reach"] = write_reach(world, rec)
    return r


def write_reach(world, rec: Path) -> dict:
    import importlib
    RM = importlib.import_module(f"{world.name}.scoring.reach_mc")
    stages = json.loads((rec / "stages.json").read_text())
    outcome = json.loads((rec / "outcome.json").read_text())
    cue_rows = {}
    ev = rec / "events.jsonl"
    if ev.is_file():
        for line in ev.read_text().splitlines():
            e = json.loads(line)
            if e.get("kind") == "cue" and e.get("id"):
                cue_rows[e["id"]] = e
    block = RM.reach_block(stages, outcome, cue_rows)
    (rec / "reach.json").write_text(json.dumps(block, indent=1, default=str))
    return block


def gate(world, prep: dict, engine: Path, runs: Path, name: str) -> dict:
    """The free gate: the engine's oracle / wrong-oracle replay on the engine form of the task."""
    doc = prep["doc"]
    with tempfile.TemporaryDirectory(prefix="mcw_gate_") as tmp:
        (Path(tmp) / f"{doc['id']}.yaml").write_text(yaml.safe_dump(prep["engine_task"], sort_keys=False))
        out = runs / "gate" / name
        out.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, str(engine / "scripts" / "replay_oracle.py"), "--suite-dir", tmp,
               "--tasks", doc["id"], "--out", str(out)]
        if not os.environ.get("DISPLAY"):
            cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24"] + cmd
        log = out / f"{doc['id']}.log"
        # a log file, not a pipe: MineStudio's watchdog daemon inherits the child's output and outlives it, so a pipe
        # would never reach end of file
        with open(log, "w") as fh:
            p = subprocess.run(cmd, cwd=str(engine), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    rows = json.loads((out / doc["id"] / "replay.json").read_text()) if (out / doc["id"] / "replay.json").is_file() else []
    ok = bool(rows) and all(r["got"] == r["expect"] for r in rows)
    return {"task": doc["id"], "gate": "pass" if ok else "fail", "replays": len(rows),
            "bad": [f"{r['stage']} {r['replay']}" for r in rows if r["got"] != r["expect"]],
            "gate_dir": str(out), "returncode": p.returncode, "log": str(log)}
