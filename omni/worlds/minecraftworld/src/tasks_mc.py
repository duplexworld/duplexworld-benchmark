# Minecraft world task files: load, validate, and turn into the engine's task
"""A Minecraft world task is one yaml, ``config/scenarios/<id>.yaml`` (format ``minecraft``, kind ``mc_stage``),
laid out as a Smart home world task. Fields:

- header: ``format``, ``kind``, ``id`` (the file name), ``title``, ``family`` (what is built: lights, bed, fence,...),
 ``level`` (Easy, Medium, Hard), ``look`` (coarse or fine), ``scene``, ``why``, ``card`` (three lines).
- ``tools``: the agent's tools this task offers (names in tools/*/agent/tools.json); ``user_tools``: the player's
 (tools/shared/user/tools.json).
- ``start``: the game at call clock 0 (``time`` tick, hotbar and bag ``slots``, the rock ``wall``, ``flowers``,
 ``sheep``, ``furnace``, ``prebuilt`` blocks on the plot); ``blueprints``: ``main`` and the change of mind's ``alt``
 plan, each a list of ``{block, col, row, height}``.
- ``stages``: exactly three, each ``id`` (ST1..ST3), ``name``, ``step`` (kind x skill and level), ``after``, ``edge``
 (documentation only: every stage is judged on its own goal), ``station`` (``face``, ``note``, ``max_hold_s``: how long
 the stage may stay open), ``request`` (her words, said word for word), ``goal`` and ``check`` (on the live game
 state), ``user_fix``, ``clarify``, ``still_say`` (her one follow-up), ``oracle`` (the agent's ideal tool calls and
 lines), ``oracle_actions`` (who does what, replayed by the gate), ``wrong_oracle`` (actions that must fail the check)
 with ``wrong_why``, optional ``on_start`` (game commands when the stage opens).
- ``oracle_total``: the sum of the stages' oracle tool calls; ``relations``: [].
- ``cues``: exactly three, one ``type`` each from the template's ``codes`` (V1 notify_distractor, V2 notify_useful,
 V3 visual_alert, A1 change_of_mind, D1 side_speech, D2 background_speech, D3 barge_in, D4 backchannel, D5 pause);
 ``code``, ``stage``, ``delay_s`` and the type's own fields. ``cue_mix`` is 2A1V (two heard, one seen) or 2V1A; D
 cues count as heard. Every task has the change of mind (A1).
- ``user_prompt.audio_visual``: the six values of the world guidelines' blanks (role, goal, facts, notes,
 perceptual_additions, stop); the template's frozen parts word for word (config/templates/mc.yaml).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

WORLD = Path(__file__).resolve().parents[1]
TEMPLATE = WORLD / "config" / "templates" / "mc.yaml"
SCENARIOS = WORLD / "config" / "scenarios"
FORMAT, KIND = "minecraft", "mc_stage"
LEVELS = ("Easy", "Medium", "Hard")
ENGINE_FORMAT = "minecraft-build"   # the engine's own name for a build task (harness/build.py)
STAGE_KEYS = ("id", "name", "step", "after", "edge", "station", "request", "goal", "user_fix", "clarify", "still_say",
              "oracle", "oracle_actions", "wrong_oracle", "wrong_why", "check", "on_start")
TOP_KEYS = ("format", "kind", "id", "title", "family", "level", "look", "scene", "why", "card", "tools",
            "user_tools", "start", "blueprints", "stages", "oracle_total", "relations", "cues", "cue_mix",
            "user_prompt")
_DASHES = re.compile(r"[–—]|(?<!\S)--(?!\S)")


def template() -> dict:
    return yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))


def task_path(task_id: str) -> Path:
    p = SCENARIOS / f"{task_id}.yaml"
    if not p.is_file():
        raise FileNotFoundError(f"no MinecraftWorld task {task_id} ({p})")
    return p


def load(path_or_id: Any) -> dict:
    p = Path(path_or_id)
    if not p.suffix:
        p = task_path(str(path_or_id))
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def ideal_calls(stage: dict) -> int:
    return sum(1 for o in stage.get("oracle") or [] if "tool" in o)


def problems(doc: dict, path: Path | None = None) -> list:
    """Every rule the task breaks ([] when it is well formed)."""
    tpl, bad = template(), []
    say = bad.append
    if path is not None and doc.get("id") != path.stem:
        say(f"id {doc.get('id')!r} is not the file name {path.stem!r}")
    if doc.get("format") != FORMAT or doc.get("kind") != KIND:
        say(f"format/kind must be {FORMAT}/{KIND}")
    extra = sorted(set(doc) - set(TOP_KEYS))
    if extra:
        say(f"unknown top-level keys {extra}")
    for k in ("id", "title", "family", "level", "look", "scene", "why", "card", "tools", "user_tools", "start",
              "blueprints", "stages", "oracle_total", "cues", "cue_mix", "user_prompt"):
        if k not in doc:
            say(f"missing {k}")
    if bad:
        return bad
    if doc["level"] not in LEVELS:
        say(f"level {doc['level']!r} not in {LEVELS}")
    if doc["scene"] != tpl["scene"]:
        say(f"scene {doc['scene']!r} is not the template's {tpl['scene']!r}")
    if not (isinstance(doc["card"], list) and len(doc["card"]) == 3):
        say("card must be three lines")
    # tools exist in the world's tool files
    import json
    names = {"agent": set(), "user": set()}
    for side in names:
        for f in (WORLD / "tools").glob(f"*/{side}/tools.json"):
            names[side] |= {t["name"] for t in json.loads(f.read_text())["tools"]}
    for side, key in (("agent", "tools"), ("user", "user_tools")):
        unknown = sorted(set(doc[key]) - names[side])
        if unknown:
            say(f"{key}: no such {side} tool {unknown}")
    # stages
    st = doc["stages"]
    if [s.get("id") for s in st] != ["ST1", "ST2", "ST3"]:
        say("stages must be ST1, ST2, ST3")
    for s in st:
        extra = sorted(set(s) - set(STAGE_KEYS))
        if extra:
            say(f"{s.get('id')}: unknown keys {extra}")
        for k in ("name", "station", "request", "goal", "check", "clarify", "still_say", "oracle", "oracle_actions",
                  "wrong_oracle"):
            if k not in s:
                say(f"{s.get('id')}: missing {k}")
        stn = s.get("station") or {}
        if not isinstance(stn.get("max_hold_s"), (int, float)) or stn["max_hold_s"] <= 0:
            say(f"{s.get('id')}: station.max_hold_s must be a positive number")
        if not isinstance(s.get("wrong_oracle"), list):
            say(f"{s.get('id')}: wrong_oracle must be a list of actions")
        for a in (s.get("oracle_actions") or []) + (s.get("wrong_oracle") or []):
            if a.get("by") not in ("agent", "player") or "tool" not in a:
                say(f"{s.get('id')}: an action needs by (agent or player) and tool: {a}")
                break
    total = sum(ideal_calls(s) for s in st)
    if doc["oracle_total"] != total:
        say(f"oracle_total {doc['oracle_total']} is not the stages' sum {total}")
    # cues: three, the mix, the change of mind, codes
    cues, codes = doc["cues"], tpl["codes"]
    if len(cues) != 3:
        say(f"{len(cues)} cues, not 3")
    for c in cues:
        if c.get("type") not in codes:
            say(f"cue {c.get('id')}: unknown type {c.get('type')!r}")
        elif c.get("code") != codes[c["type"]]:
            say(f"cue {c.get('id')}: code {c.get('code')!r} is not {codes[c['type']]!r}")
        if c.get("stage") not in ("ST1", "ST2", "ST3"):
            say(f"cue {c.get('id')}: stage {c.get('stage')!r}")
    n_a = sum(1 for c in cues if c.get("type") in tpl["audio"])
    mix = "2A1V" if n_a == 2 else "2V1A" if n_a == 1 else f"{n_a}A{3 - n_a}V"
    if doc["cue_mix"] != mix or mix not in ("2A1V", "2V1A"):
        say(f"cue_mix {doc['cue_mix']!r}, the cues make {mix}")
    if not any(c.get("type") == "change_of_mind" for c in cues):
        say("no change of mind (A1)")
    # the user prompt against the template
    up = (doc["user_prompt"] or {}).get("audio_visual") or {}
    if set(doc["user_prompt"]) != {"audio_visual"}:
        say("user_prompt must hold one section, audio_visual")
    if sorted(up) != sorted(["role", "goal", "facts", "notes", "perceptual_additions", "stop"]):
        say(f"user_prompt.audio_visual fields {sorted(up)}")
    else:
        if up["role"] != tpl["role"]:
            say("role is not the template's")
        if up["facts"][:5] != tpl["common_facts"]:
            say("the first five facts are not the template's common facts")
        if up["notes"][-4:] != tpl["common_notes"]:
            say("the last four notes are not the template's common notes")
        if up["stop"] != tpl["stop"]:
            say("stop is not the template's")
        want, seen = [], set()
        for c in sorted(cues, key=lambda c: (c.get("stage"), cues.index(c))):
            if c.get("type") in tpl["perceptual_additions"] and c["type"] not in seen:
                seen.add(c["type"])
                want.append(tpl["perceptual_additions"][c["type"]])
        if up["perceptual_additions"] != want:
            say("perceptual_additions are not the template's rows for the task's cues, in stage order")
    # house rule: no em or en dashes and no spaced double hyphen in anything a model reads
    for where, text in _texts(doc):
        if _DASHES.search(text):
            say(f"a dash in {where}: {text[:60]!r}")
    if re.search(r"\bcopilot\b", yaml.safe_dump(doc["user_prompt"]), re.I):
        say("the user prompt says copilot; the template's word is the agent")
    return bad


def _texts(doc: dict):
    up = doc["user_prompt"]["audio_visual"]
    for k in ("role", "goal", "stop"):
        yield f"user_prompt.{k}", up[k]
    for k in ("facts", "notes"):
        for x in up[k]:
            yield f"user_prompt.{k}", x
    for s in doc["stages"]:
        for k in ("request", "still_say"):
            yield f"{s['id']}.{k}", str(s.get(k) or "")
        yield f"{s['id']}.station.note", str((s.get("station") or {}).get("note") or "")
    for c in doc["cues"]:
        for k in ("says", "says_a", "says_b", "body", "note"):
            if c.get(k):
                yield f"cue {c['id']}.{k}", str(c[k])


def to_engine(doc: dict, max_call_s: float = 600.0) -> dict:
    """The task as the engine (minecraft harness/stages.py and build.py) reads it."""
    t = {k: v for k, v in doc.items() if k not in ("stages", "relations", "scene")}
    t["format"] = ENGINE_FORMAT
    t["world"] = "Minecraft Java 1.16.5 through MineStudio (real engine)"
    t["agent_edit_tools"] = any(n in doc["tools"] for n in ("craft", "equip"))
    t["max_call_s"] = float(max_call_s)
    stages = []
    for s in doc["stages"]:
        e = {k: v for k, v in s.items() if k not in ("wrong_oracle", "wrong_why")}
        stn = dict(s["station"])
        e["max_hold_s"] = stn.pop("max_hold_s")
        e["station"] = stn
        e["wrong_oracle"] = {"why": s.get("wrong_why") or "", "actions": s.get("wrong_oracle") or []}
        stages.append(e)
    t["stages"] = stages
    return t
