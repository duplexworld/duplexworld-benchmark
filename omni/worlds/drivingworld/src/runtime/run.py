# C07, California World's entry: one drive of a task, scripted (offline), replayed from a record, or live (billed, only with the go-ahead)
"""The harness's entry for California World (``config/world.yaml`` ``world.entry: runtime.run:run``), and our own
``scripts/run_drive.py``'s, after NYC World's (tag N13-moving-life, src/runtime/run.py)::

 run(world, scenario, settings, live=False, name=None, replay=None, go_ahead=False) -> dict

``scenario`` is a drive's id (C10: ``config/scenarios/<id>.yaml``, the harness's scenario file: its ``drive`` is the
run's data, its ``user_prompt`` the user's values, its ``evaluation`` the stages and rubrics). ``settings`` are the
harness's (``audio_visual`` false is a voice call: the assistant gets no picture). The brains: a replay
(``replay=<record folder>``) gives the record's own moves; offline, the scripted driver and assistant
(``src/cardrive/policies.py``); ``live`` the house's models (Luna drives, the model under test assists,
``src/cardrive/brains.py``), refused unless ``go_ahead`` is given or ``CALIFORNIAWORLD_LIVE_GO_AHEAD=1`` (the go-ahead for billed calls;, "A live run").

C10: the prompts are the harness's, composed by ``tau2.worlds.build_prompts`` (its generic agent and user prompts with
our ``prompts/<mode>/world/`` files and the scenario's values) and the tools its ``load_tools`` gives
(``tools/shared/``), written into every record that can compose them (``prompts/``: the two system prompts, the two
tool lists and the manifest of every file with its sha256); a live run sends exactly those. Writes
``experiments/scenarios/<id>/<settings label>/<name>/record/`` (the harness's ``experiment_dir``): ``record.jsonl``,
the pictures, ``outcome.json`` (the scoring, with the scenario's stages and rubrics), ``task.json`` (the drive as
run), ``prompts/``, ``sidecar.stderr.log``; a replay also says whether every picture is the same, byte for byte, as
its source's. ``scripts/make_demo.py`` builds the record's page beside it (``page/``).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

import yaml
from dataclasses import replace

# (imported as the world's package's runtime.run, by the harness's activate and by scripts/run_drive.py: src/ is the
# package, src/cardrive its drives' code; nothing is put on sys.path)
from ..californiaworld.config import world_name as _world_name
from ..cardrive import astra_text as AT   # the Astra text + vision baseline
from ..cardrive import brains as B
from ..cardrive import policies as P
from ..cardrive.episode import DRIVER_VIEW, drive, walk_again
from ..cardrive.page import CarPage
from ..cardrive.scoring import evaluate, score
from ..chunk import chunk_for

AUDIO_VISUAL, VOICE, VIDEO = "audio_visual", "voice", "video"
FRAME_TICKS = 8   # (row 0.20: a voice or vision drive's dashcam, one every 2 world seconds, under Gemini Live's 1 frame a
#                    second; with the screen every third (voice.py SCREEN_EVERY), about 1.1 USD of images on a voice 6 length drive)
TICK_S = 0.25     # (a world tick, src/cardrive/episode.py TICK)


def frame_ticks(task: Optional[dict] = None) -> int:
    """(the speed limit tasks) A voice or vision drive's dashcam every so many world ticks: the task's own
 ``drive.frame_every_s`` (a per-task switch, never under Gemini Live's 1 frame a second), else the world's FRAME_TICKS
 (2 s). On 3rd Street and the freeway the sign reads for only about 1.1 s, so at 2 s some timings never send it."""
    s = (task or {}).get("frame_every_s")
    if not s:
        return FRAME_TICKS
    return max(int(round(1.0 / TICK_S)), int(round(float(s) / TICK_S)))


def screen_every(task: Optional[dict] = None) -> int:
    """ The car screen with every so many dashcam pictures: kept at its own cadence, every 6 world seconds
 (voice.py SCREEN_EVERY at FRAME_TICKS), whatever the task's dashcam rate, so 1 picture a second adds dashcam
 pictures only."""
    from ..cardrive.voice import SCREEN_EVERY
    return max(1, int(round(SCREEN_EVERY * FRAME_TICKS / frame_ticks(task))))


# time (600 s) is the only per-call cap; budget_usd is only the go-ahead's reservation. With no max_turns a
# drive gets the turns that fill 10 minutes of its own clock (600 / turn_s), so a stepped drive has the same 10 minutes
CALL_CAP_S = 600.0



# (buttons 2) the driver's buttons on every drive; a task that needs more (fuel, the cabin) names them
# (no emergency_stop: it also puts the hazard lights on, which the hazard task asks of the assistant; never pressed in a
#  record; a task that needs it names it)
DRIVING_BUTTONS = ("drive", "slow_down", "stop", "turn", "change_lane", "take_exit", "pull_over", "park", "junctions_ahead")


def _cap_turns(task: dict) -> int:
    return int(-(-CALL_CAP_S // float(task.get("turn_s", 2.0))))

def _root(world: Any) -> Path:
    # (the harness's World, or a folder: a Path has a .root of its own, "/")
    return Path(world) if isinstance(world, (str, os.PathLike)) else Path(world.root)


def _path(root: Path, key: str, env: str) -> Path:
    cfg = yaml.safe_load((root / "config/world.yaml").read_text())
    return (root / (os.environ.get(env) or cfg["paths"][key])).resolve()


def load_scenario(root: Path, scenario: str) -> dict:
    f = root / "config/scenarios" / f"{scenario}.yaml"
    if not f.is_file():
        raise SystemExit(f"no scenario {scenario!r} (config/scenarios/{scenario}.yaml)")
    return yaml.safe_load(f.read_text())


def load_task(root: Path, scenario: str) -> dict:
    """The drive as the run and the scoring read it: the scenario file's ``drive``, with its id and title."""
    doc = load_scenario(root, scenario)
    return {"id": scenario, "name": doc.get("title", scenario), "scenario": doc.get("scenario"), "levels": doc.get("levels") or [1, 2], **doc["drive"],
            "evaluation": doc.get("evaluation") or {},
            # (the design: the world cues, src/cardrive/staged.py)
            **({"world_cues": doc["world_cues"]} if doc.get("world_cues") else {}),
            # (a skill exercise: its switch, ``skill:`` at the top of the yaml, scripts/make_skill_tasks.py)
            **({"skill": doc["skill"]} if doc.get("skill") else {})}


def defaults(root: Path) -> dict:
    return dict(yaml.safe_load((root / "config/world.yaml").read_text()).get("settings") or {})


def mode_of(settings: dict) -> str:
    return AUDIO_VISUAL if settings.get(AUDIO_VISUAL, True) else VOICE


def no_vision(settings: dict) -> bool:
    """the no-vision baseline ] The audio_visual call (the paper driver, his prompt and his view of
 the windscreen unchanged) with ``video`` false under ``DWO_AGENT_PROMPT_MODE=no_vision``: the assistant hears and
 has its tools, gets no picture (no dashcam, no car screen), its agent prompts come from ``prompts/no_vision``, and
 the seen cues are not put up (``Staged(sees=False)``), so none is fired and none is scored."""
    return (mode_of(settings) == AUDIO_VISUAL and not settings.get("video", True)
            and os.environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision")


def _no_vision_drop_seen(outcome: dict, task: dict) -> None:
    """the no-vision baseline: every visual cue is left out of the score] The rubrics of the task's seen
 cues (``world_cues`` with ``sense: vis``, never put up in a no-vision call) are moved from ``evaluation.rubrics`` to
 ``evaluation.excluded_no_vision``, and the rubric counts are the heard cues' only."""
    ev = outcome.get("evaluation") or {}
    seen = {c.get("check") for c in (task.get("world_cues") or []) if c.get("sense") == "vis" and c.get("check")}
    rub = ev.get("rubrics") or {}
    gone = {k: v for k, v in rub.items() if set((v.get("checks") or {}).keys()) & seen}
    ev["rubrics"] = {k: v for k, v in rub.items() if k not in gone}
    ev["excluded_no_vision"] = gone
    ev["rubrics_yes"] = sum(1 for v in ev["rubrics"].values() if v.get("yes"))
    ev["rubrics_of"] = len(ev["rubrics"])


def assistant_sees_of(settings: dict) -> bool:
    return mode_of(settings) == AUDIO_VISUAL and not no_vision(settings)


def level_of(settings: dict) -> int:
    """Level 1, the harness's voice mode: the assistant hears and has its tools, and sees nothing;
 Level 2, its audio_visual mode with ``video``: it also sees the dashcam's picture and the car's screen."""
    if mode_of(settings) == AUDIO_VISUAL and not settings.get("video", True) and not no_vision(settings):
        raise SystemExit("an audio-visual call without video has no level: Level 1 is audio_visual=false, Level 2 video=true")
    return 2 if mode_of(settings) == AUDIO_VISUAL else 1


def bridge_route_of(model: Optional[str] = None):
    """The route of the assistant model when it is served by the local live bridge (a model in
 ``cardrive.transports.BRIDGES``, such as ``gpt-live-1-azastra-medium``), else None (Gemini, or the text model).
 The model is read as ``path_of`` reads it: the argument, else ``CALIFORNIAWORLD_ASSISTANT_MODEL``."""
    from ..cardrive.transports import BRIDGES, agent_route

    m = model or os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL") or ""
    bare = m[len("models/"):] if m.startswith("models/") else m
    return agent_route(bare) if bare in BRIDGES else None


def path_of(settings: dict, assistant_model: Optional[str] = None) -> str:
    """C12: the call's path, as New York derives it, for the live gate and the assistant branch. The assistant model
 is read the same way ``brains.py`` reads it (``CALIFORNIAWORLD_ASSISTANT_MODEL`` in the environment, else the
 world's default ``brains.ASSISTANT_MODEL``, the Gemini Live id). text: the text model on generateContent
 (``models/gemini-pro-latest``), at any level; else voice at Level 1 (audio only) and vision at Level 2 (the
 dashcam and the car's screen too)."""
    model = assistant_model or os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL") or B.ASSISTANT_MODEL
    if bridge_route_of(model) is not None:   # a model on the local live bridge is a Live model: voice or vision
        return "voice" if level_of(settings) == 1 else ("novision" if no_vision(settings) else "vision")
    # (any Gemini Live model is the Live path, the extended-thinking one too)
    if model != B.ASSISTANT_MODEL and not (model.split("/")[-1].startswith("gemini-") and "-live" in model):
        return "text"
    return "voice" if level_of(settings) == 1 else "vision"


def buttons_of(root: Path, task: Optional[dict] = None) -> int:
    """ The rule the driver's buttons follow on a new run: CALIFORNIAWORLD_BUTTONS, else the task's, else
 config/world.yaml call.buttons, else 1 (web/src/car/drive.js setButtons)."""
    return int(os.environ.get("CALIFORNIAWORLD_BUTTONS") or (task or {}).get("buttons")
               or (yaml.safe_load((Path(root) / "config/world.yaml").read_text()).get("call") or {}).get("buttons", 1))


def compose(world: Any, scenario: str, settings: dict) -> Optional[dict]:
    """The call's prompts and tools as the harness builds them (``tau2.worlds``), or None where the harness is not
 installed (scripts/run_drive.py under the map's own interpreter: an offline drive needs no prompt)."""
    try:
        from tau2.worlds import build_prompts, load_tools, load_world
    except ImportError:
        return None
    w = world if hasattr(world, "config") else load_world(_root(world))
    p = build_prompts(w, scenario, settings)
    t = load_tools(w, settings)
    user_system = p.user_system
    # (buttons 2, the trial board's issue 1: the driver's short instructions, 12 rules said once, in place of
    #  the harness's general guide and the world's guidelines; the same blanks from the scenario. Buttons 1 keeps both)
    if buttons_of(_root(world)) >= 2 and p.scenario_values is not None:
        from tau2.worlds.scenario import fill_blanks

        tpl = (_root(world) / "prompts/person" / f"{p.mode}.md").read_text()
        tpl = re.sub(r"<!--.*?-->\s*", "", tpl, flags=re.S)
        user_system = fill_blanks(tpl.strip(), p.scenario_values)
        if re.search("[\u2013\u2014]| -{2} ", user_system):
            raise SystemExit(f"{scenario}: the driver's prompt has a dash")
    left = [x for x in ("{{", "}}", "{world_policy}", "{scenario}", "{world_guidelines}") if x in (p.agent_system or "") + (user_system or "")]
    if left or not p.agent_system or not user_system:
        raise SystemExit(f"{scenario}: the prompts are not whole ({left or 'one is missing'})")
    return {"mode": p.mode, "agent_system": p.agent_system, "user_system": user_system, "reminder": p.reminder,
            "agent_tools": t.agent, "user_tools": t.user, "manifest": {**p.manifest(), "tools": t.sources}}


def record_dir(root: Path, scenario: str, settings: dict, name: str) -> Path:
    """``experiments/scenarios/<scenario>/<settings label>/<name>/record`` (the harness's ``experiment_dir``; the
 label is ``voice`` (Level 1) or the label settings that are on, here ``video`` (Level 2))."""
    if not name or "/" in name:
        raise SystemExit(f"bad run name {name!r}")
    label = VOICE if level_of(settings) == 1 else ("novision" if no_vision(settings) else VIDEO)
    return _path(root, "experiments", "CALIFORNIAWORLD_EXPERIMENTS") / "scenarios" / scenario / label / name / "record"


def live_gate(root: Path, scenario: str, level: int, path: str = "text") -> dict:
    """The cap a live call runs under (``config/go_ahead.yaml``, optional): with no entry in the file a live call needs only the
 opt-in ``CALIFORNIAWORLD_LIVE_GO_AHEAD=1``; with entries, the newest entry whose scope covers
 this scenario, level and path (``text``, ``voice`` or ``vision``), with the ledger's spend so far and this call's
 budget within its cap; else refused. A voice or vision go-ahead is a separate entry with ``scope.path: voice`` (or
 ``vision``) and its own ``budgets_usd`` and ``cap_usd``, keyed per entry exactly as the text path. Returns the
 entry, the spend and the budget."""
    from tau2.worlds.call_caps import assert_call_caps  # the one 10 minute cap, checked before any billed call
    assert_call_caps()
    f = root / "config/go_ahead.yaml"
    entries = yaml.safe_load(f.read_text()) if f.is_file() else []
    ledger = _path(root, "experiments", "CALIFORNIAWORLD_EXPERIMENTS") / "live_ledger.jsonl"
    rows = [json.loads(l) for l in ledger.read_text().splitlines() if l.strip()] if ledger.is_file() else []
    # (the newest covering entry, as scripts/probe_driver.py reads it: a later go-ahead supersedes an earlier
    #  one whose cap is spent; config/go_ahead.yaml is append-only, so the old entry stays as it was)
    if not entries:
        # (no entry in the file: the plain opt-in. CALIFORNIAWORLD_LIVE_GO_AHEAD=1 alone lets a live call run, with no cap and no
        #  budget; the ledger still records each call. Add entries to config/go_ahead.yaml only to put a cap on a batch.)
        return {"entry": {"who": "opt-in", "date": "-", "cap_usd": None}, "spent_usd": 0.0, "budget_usd": 0.0, "ledger": str(ledger)}
    for e in reversed(entries or []):
        sc = e.get("scope") or {}
        if scenario in (sc.get("scenarios") or []) and level in (sc.get("levels") or []) and sc.get("path") == path:
            # (a call's measured spend once it ended, else the budget it reserved when it began: a call that broke off
            # counts in full)
            mine = [r for r in rows if r.get("go_ahead") == f"{e['who']} {e['date']}"]
            key = lambda r: (r["scenario"], r["level"], r["name"])  # noqa: E731
            final = {key(r): r["usd"] for r in mine if "usd" in r}
            spent = sum(final.values()) + sum(r["reserved_usd"] for r in mine if "reserved_usd" in r and key(r) not in final)
            budget = float(((e.get("budgets_usd") or {}).get(scenario) or {}).get(level, 0))
            if budget <= 0:
                raise SystemExit(f"the go-ahead of {e['who']} {e['date']} gives {scenario} level {level} no budget")
            if spent + budget > float(e["cap_usd"]) + 1e-9:
                raise SystemExit(f"the go-ahead of {e['who']} {e['date']}: {spent:.2f} USD spent, this call's {budget:.2f} would pass its cap of {e['cap_usd']:.2f}")
            return {"entry": e, "spent_usd": round(spent, 4), "budget_usd": budget, "ledger": str(ledger)}
    raise SystemExit(f"no go-ahead in config/go_ahead.yaml covers {scenario} at level {level} on the {path} path")


def call_start(out: Path, *, scenario: str, level: int, live: bool, path: str, task: dict, driver: Any, assistant: Any = None) -> dict:
    """(guard 6) ``call.json`` written when a call starts, before the page, the models or any bill: what the
 call is (the scenario, the level, paid or not, its path), what it runs under (the go-ahead, the budget reserved on
 the ledger) and when it began, with ``state: running``. The end of the call writes the whole ``call.json`` over it
 (``state: ended``, the spend, the turns). So a call that dies leaves a trace: a ``call.json`` still ``running`` with
 no ``outcome.json`` beside it is a call that never ended, and its reserved budget is the ledger's (a call that broke
 off counts in full, ``live_gate``). Before this ``call.json`` was written only at the end."""
    doc = {"scenario": scenario, "level": level, "live": bool(live), "call_mode": path, "state": "running",
           "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "driver": {"kind": getattr(driver, "kind", None), "model": getattr(driver, "model", None)},
           "assistant": {"kind": getattr(assistant, "kind", None), "model": getattr(assistant, "model", None)} if assistant is not None else None,
           "world": _world_name(), "go_ahead": task.get("go_ahead"), "budget_usd": task.get("budget_usd"),
           "reserved_usd": task.get("budget_usd") if live else None, "usd": None, "turns": None, "signs": bool(task.get("signs"))}
    _route = bridge_route_of() if path in ("voice", "vision", "novision") else None   # the route of a bridge model: model, endpoint, prices
    if _route is not None:
        doc["route"] = _route.as_dict()
    (Path(out) / "call.json").write_text(json.dumps(doc, indent=1, default=str))
    return doc


def _logger(log):
    def on_turn(l: dict) -> None:
        if l["turn"] % 5 == 0 or l["assistant"]["said"] or l["driver"]["command"]:
            log(f"turn {l['turn']:3d} t {l['t']:7.1f} {str(l['car'].get('street') or '')[:18]:18s} {l['car'].get('speedMph', 0):5.1f} mph | "
                f"A: {l['assistant']['said'][:60]} | D: {l['driver']['said'][:40]} {l['driver']['command'] or ''}")
    return on_turn


# C15: the voice/vision audio token prices now live in ONE place, config/world.yaml call.prices
# (read below by _voice_cfg from the call section). This constant only falls back to those same numbers when the
# config has no prices block (an old world.yaml), so the spend guard still runs; it carries the same marked estimate.
# ESTIMATE pending the real audio rate - confirm with the API account
# (audio_in 3.00, audio_out 12.00 are Google's published Gemini Live native-audio rate as reported for Gemini 3.8 Live
# by zentor.ai/blog/gemini-3-8-live-pricing, read resting on the ai.google.dev Gemini 2.5 Flash
# native-audio rate; text_in/text_out/thinking are the Live family's list price in brains.PRICES. This replaces C13's
# VOICE_PRICES_PLACEHOLDER. CONFIRM the audio rate against the real API account before any billed voice/vision run)
VOICE_PRICES_ESTIMATE = {"text_in": 0.75, "audio_in": 3.00, "image_in": 1.00, "text_out": 4.50, "audio_out": 12.00, "thinking": 4.50,
                         "source": "ESTIMATE pending the real audio rate (config/world.yaml call.prices is the one place); confirm with the API account"}


def _voice_cfg(call_cfg: dict, settings: dict, task: dict) -> dict:
    """The call settings the voice drive reads (``config/world.yaml`` ``call:`` plus the voice defaults): the Live
 model, its voice, server VAD and compression, the prices, the turn gaps, the dashcam frames (off at Level 1)."""
    cfg = dict(call_cfg or {})
    cfg.setdefault("model", B.ASSISTANT_MODEL)
    # (a Live model named in CALIFORNIAWORLD_ASSISTANT_MODEL, such as the extended-thinking one, and its
    #  thinking level, CALIFORNIAWORLD_THINKING_LEVEL, none by default: the model's own)
    m = os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL") or ""
    if m.split("/")[-1].startswith("gemini-") and "-live" in m:
        cfg["model"] = m
    route = bridge_route_of()   # GPT Live on the local bridge: its model name, endpoint and prices
    if route is not None:
        cfg["model"] = "models/" + route.model
        cfg["route"] = route.as_dict()
        cfg["setup_timeout_s"] = route.setup_timeout_s
    if os.environ.get("CALIFORNIAWORLD_THINKING_LEVEL"):
        cfg["thinking_level"] = os.environ["CALIFORNIAWORLD_THINKING_LEVEL"]
    if str(cfg.get("model") or "").removeprefix("models/") == "gemini-4-live":   # sent explicitly, HIGH (the run's configuration)
        cfg["model"] = "models/gemini-4-live"
        cfg.setdefault("thinking_level", "HIGH")
    cfg.setdefault("voice", "Kore")
    cfg.setdefault("media_resolution", "MEDIA_RESOLUTION_HIGH")
    cfg.setdefault("max_call_s", 600.0)  # one 10 minute cap in every world (was 900)
    # (the skill pools: every paid pass ended within 295 s and a fail ran to 580 s; a pool of short calls may set
    #  a lower cap, CALIFORNIAWORLD_MAX_CALL_S, never above the world's 10 minutes)
    if os.environ.get("CALIFORNIAWORLD_MAX_CALL_S"):
        cfg["max_call_s"] = min(float(cfg["max_call_s"]), float(os.environ["CALIFORNIAWORLD_MAX_CALL_S"]))
    cfg.setdefault("stall_watchdog_s", 45.0)
    # voice policy: no driver_voice; the driver's voice comes from tau2.user.voices (default jessica)
    cfg["sends_frames"] = assistant_sees_of(settings)   # Level 2 (C14); False at Level 1 (voice) and with no_vision
    cfg["prices"] = (dict(route.prices, source=route.price_source) if route is not None
                     else cfg.get("prices") or VOICE_PRICES_ESTIMATE)
    cfg.setdefault("turns", {})
    cfg.setdefault("vad", cfg.get("vad") or {"silence_duration_ms": 600})
    # (the speed limit tasks: a task's own pacing, "none" there, so only the assistant's warning slows the car;
    #  task.json holds the task's or the world's, as the text path reads it)
    if (task or {}).get("pacing"):
        cfg["pacing"] = task["pacing"]
    # (the car screen at its own cadence, every 6 world seconds, whatever the task's dashcam rate)
    cfg["screen_every"] = screen_every(task)
    if (task or {}).get("variant") == "no_wait":
        cfg["pacing"] = "none"   # (variant no_wait: the car never eases off for the assistant)
    return cfg


def _voice_clock(live: bool):
    """The voice drive's wall clock, sped up offline (as New York World's offline calls and the text wall clock do):
 ``CALIFORNIAWORLD_CALL_SPEED`` times faster, so an offline test finishes in reasonable wall time with the same
 world times recorded."""
    import os as _os

    from ..cardrive.live_clock import ScaledClock, WallClock
    if live:
        return WallClock()
    return ScaledClock(float(_os.environ.get("CALIFORNIAWORLD_CALL_SPEED", "1.0")))


def _spend_logger(root: Path, scenario: str, level: int):
    """A live voice call's spend ledger line per charge (the same kinds/strings the text path and N04 use, written only
 when live): ``experiments/world/spend.tsv``, stage ``<world name>:<scenario>:<level>`` (drivingworld)."""
    ledger = _path(root, "experiments", "CALIFORNIAWORLD_EXPERIMENTS") / "world" / "spend.tsv"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    if not ledger.exists():
        ledger.write_text("stage\twhat\tusd\n")

    def on_spend(what: str, usd: float) -> None:
        with open(ledger, "a") as fh:
            fh.write(f"{_world_name()}:{scenario}:{level}\t{what}\t{usd:.6f}\n")
    return on_spend


# silence policy: the shared rule's settings in every call.json
def _silence_fields() -> dict:
    """The shared silence rule's settings for call.json (the run's meta)."""
    from tau2.user import silence as _silence

    return _silence.record_fields(_world_name())


def page_query(task: dict) -> str:
    """The page's address for a drive: the seed and the levers, and the road signs on where the task has them
 (``"signs": true``), else off (a record from before the signs: its replay draws what it drew)."""
    lv = task.get("levers") or {}
    # (the task's own ``upgrades``, or CALIFORNIAWORLD_UPGRADES written into it by run for an evaluation run)
    upg = task.get("upgrades")
    # (C08: the crowd on, at the task's people lever, else the page's default of 300; people 0 still switches it off)
    people = lv.get("people", 300)
    off = ([] if people else ["crowd"]) + ([] if task.get("signs") else ["signs"])
    return (f"seed={task['seed']}&traffic={lv.get('traffic', 80)}" + (f"&people={people}" if people else "")
            + ("&on=signs" if task.get("signs") else "") + (f"&off={','.join(off)}" if off else "")
            # (the decision for the pilot tasks: a task's own look upgrades, ``upgrades: all`` or a list
            #  of layer names, web/src/core/upgrades.js; a task without the key draws as before)
            + (f"&upgrade={upg if isinstance(upg, str) else ','.join(upg)}" if upg else ""))


def _blob_backup(record: Path, log=print) -> None:
    """Detached upload of the trial folder to Azure ``duplex-world-omni/`` (never blocks or fails the call)."""
    if os.environ.get("DUPLEX_BLOB_BACKUP", "1") == "0" or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        tools = Path(__file__).resolve().parents[4] / "tools"
        sys.path.insert(0, str(tools))
        from blob_backup_trial import launch as launch_blob_backup

        folder = record.parent if record.name == "record" else record
        launch_blob_backup(folder)
        log(f"blob backup launched for {folder.name}")
    except Exception as e:  # noqa: BLE001 - a finished call must never fail on the backup
        try:
            log(f"blob backup not launched ({type(e).__name__}: {e})")
        except Exception:
            pass


def _auto_pages(record: Path, log=print) -> None:
    """After a voice or vision call ends, build its video, whole-trip map and demo page without being asked. Spawned detached (its own session), so it never blocks the call's return nor can a failure
 in it fail the call. scripts/build_run_pages.py draws on the GPU and falls back to software. Off with the env
 CALIFORNIAWORLD_AUTO_PAGES=0 (and off under pytest, so the offline tests never spawn a renderer)."""
    if os.environ.get("CALIFORNIAWORLD_AUTO_PAGES", "1") == "0" or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        script = Path(__file__).resolve().parents[2] / "scripts" / "build_run_pages.py"
        logf = open(record.parent / "auto_build.spawn.log", "a")
        subprocess.Popen([sys.executable, str(script), str(record)], cwd=str(script.parents[1]),
                         stdout=logf, stderr=subprocess.STDOUT, start_new_session=True, env={**os.environ})
        log(f"auto-build spawned for {record.parent.name} (video, trip map and page)")
    except Exception as e:  # building the page must never block or fail the call
        try:
            log(f"auto-build not spawned ({e!r}); build by hand: scripts/build_run_pages.py {record}")
        except Exception:
            pass


def _world_s(record_dir: Path) -> Optional[float]:
    """the call's world time: the last record row's t and dt (a stepped drive, no wall clock)."""
    rows = [l for l in (Path(record_dir) / "record.jsonl").read_text().splitlines() if l.strip()]
    if not rows:
        return None
    last, first = json.loads(rows[-1]), json.loads(rows[0])
    return round(float(last["t"]) + float(last.get("dt") or 0.0) - float(first["t"]), 1)


def run(world: Any, scenario: str, settings: Optional[dict] = None, live: bool = False, name: Optional[str] = None, *,
        replay: Optional[str] = None, go_ahead: bool = False, max_turns: Optional[int] = None, wall_clock: bool = False,
        brains: Any = None, seed: Optional[int] = None, pacing: Optional[str] = None, assistant_delay_s: Optional[float] = None, highway_alerts: Optional[str] = None, film=None, log=print) -> dict:
    """One drive (see the module's docstring). ``wall_clock`` runs an offline drive on the wall clock as a live call
 does (the tests: a slow scripted brain); ``brains`` gives the (driver, assistant) pair in place of the scripted
 ones (the tests); ``seed`` runs the drive with another traffic seed than its scenario's (C11: a knot's reproduction,
 recorded in task.json; a replay takes its source's). Trial pacing 02: ``pacing`` ("ease_off" or "none") in place of
 the scenario's or the world's; ``assistant_delay_s`` an offline drive on the wall clock with the scripted assistant
 taking that long to answer each request (the text calls' 3 to 5 s, with no model and no bill), in task.json."""
    root = _root(world)
    # (a live drive's go-ahead first, before anything is made)
    if live and not replay and not (go_ahead or os.environ.get("CALIFORNIAWORLD_LIVE_GO_AHEAD") == "1"):
        raise SystemExit("a live drive makes billed calls: it needs the opt-in CALIFORNIAWORLD_LIVE_GO_AHEAD=1")
    settings = {**defaults(root), **(settings or {})}
    # (a (driver, assistant) pair is the text path's. Since C12/C13 made the Gemini Live model the default,
    # a drive with no model named runs the voice path, which took the scripted driver and dropped such a pair without
    # a word: the wall-clock test ran the wrong loop. Refused here, before anything is made)
    if brains is not None and not isinstance(brains, dict) and path_of(settings) in ("voice", "vision", "novision") and not replay:
        raise ValueError("a (driver, assistant) pair runs on the text path only: set CALIFORNIAWORLD_ASSISTANT_MODEL to "
                         "the text model (models/gemini-pro-latest), or give the voice path's dict of brains")
    # (a short drive from the harness's command line, which passes no options: CALIFORNIAWORLD_MAX_TURNS=12)
    max_turns = max_turns or (int(os.environ["CALIFORNIAWORLD_MAX_TURNS"]) if os.environ.get("CALIFORNIAWORLD_MAX_TURNS") else None)
    name = name or time.strftime("run_%Y%m%d_%H%M%S")
    # records are never edited: a replay into its own source is refused, and so is a name already used
    if replay and record_dir(root, scenario, settings, name).resolve() == Path(replay).resolve():
        raise SystemExit(f"a replay writes a record of its own, not into its source {replay}")
    source = json.loads((Path(replay) / "task.json").read_text()) if replay else None
    if source is not None:  # (a replay runs in its source's mode)
        settings = {**settings, **(source.get("settings") or {})}
    out = record_dir(root, scenario, settings, name)
    if out.exists():
        raise SystemExit(f"{out} is there already: records are never overwritten (give another --name)")
    composed = compose(world, scenario, settings)
    if live and composed is None:
        raise SystemExit("a live drive sends the harness's prompts: run it with the harness installed")
    task = load_task(root, scenario)
    task["settings"], task["level"] = settings, level_of(settings)
    # (C12/C13: the call's path. "voice" at Level 1 on the Gemini Live model runs the true-duplex streaming drive
    # (src/cardrive/voice.py); "text" keeps the turn-based generateContent path unchanged. A replay runs its source's
    # own path, read from the record below)
    path = path_of(settings)
    # the agent opens the call (tau2.opening, on by default): on the Live path (voice, vision) its
    # instruction ends with the opening line and the driver's opening bullet says the agent greets first. A text drive
    # and a replay are as before (no wire)
    from tau2.opening import OFF, agent_opening, user_prompt_for_opening, with_instruction

    wcfg = world.config if hasattr(world, "config") else yaml.safe_load((root / "config/world.yaml").read_text())  # a folder too
    opening = agent_opening(wcfg) if composed and path in ("voice", "vision", "novision") and not replay else OFF
    if opening.enabled and bridge_route_of() is not None:
        # a bridge model (GPT Live) opens with its recorded greeting, as Pedestrian World does
        # (worlds/pedestrianworld/src/runtime/run.py, agent_opening(...).for_agent): scripted, no kickoff on the wire; Gemini is unchanged
        opening = replace(opening, mode="scripted").for_agent(bridge_route_of().model)
        if not opening.scripted:
            raise SystemExit(f"the bridge model has no recorded greeting: {opening.fallback_reason}")
    if composed and not replay:
        # silence policy: the driver gets the shared silence notes on both paths (voice.py and
        # episode.py), so his prompt ends with the shared instruction in a driver's words (tau2.user.silence.user_instruction,
        # cardrive/silence_rule.py SILENCE_INSTRUCTION); a replay keeps its source's prompts
        from ..cardrive.silence_rule import SILENCE_INSTRUCTION

        composed = {**composed, "user_system": composed["user_system"].rstrip() + "\n\n" + SILENCE_INSTRUCTION + "\n",
                    "manifest": {**composed["manifest"], "silence_instruction": SILENCE_INSTRUCTION}}
    if opening.enabled:
        user_system, swap = user_prompt_for_opening(composed["user_system"], opening)
        composed = {**composed, "agent_system": with_instruction(composed["agent_system"], opening), "user_system": user_system,
                    "manifest": {**composed["manifest"], "agent_opening": opening.as_dict(), "user_system_changes": swap}}
    if seed is not None and not replay:
        task["seed"], task["seed_from_scenario"] = int(seed), task.get("seed")
    if pacing is not None and not replay:
        task["pacing"] = pacing
    if assistant_delay_s is not None and (live or replay):
        raise SystemExit("an assistant's delay is for an offline scripted drive only")
    # the text + vision baseline (GPT-6 Astra, src/cardrive/astra_text.py): its own text ledger and no go-ahead cap
    astra_text = AT.is_astra_text(os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL")) and path_of(settings) == "text"
    if astra_text and not live and not replay:
        raise SystemExit(f"CALIFORNIAWORLD_ASSISTANT_MODEL={os.environ.get('CALIFORNIAWORLD_ASSISTANT_MODEL')} is the billed text baseline: run it with --live")
    gate = (AT.text_gate(root, scenario, name, os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"]) if astra_text else
            live_gate(root, scenario, level_of(settings), path_of(settings))) if live and not replay else None
    if astra_text and gate:   # (the reserve is on the text ledger; what the call ran under is kept with the drive)
        task["text_mode"] = {"model": os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"], "clock": "step", "cue_policy": AT.CUE_POLICY,
                             "wake_gaps_s": AT.wake_gaps(), "ledger": gate["ledger"], "ledger_reserve_usd": gate["reserve_usd"], "prices": AT.PRICES}
        task["cue_policy"] = AT.CUE_POLICY
    if gate and not astra_text:  # (the call's budget is the go-ahead's for it; what it ran under is kept with the drive)
        task["budget_usd"] = gate["budget_usd"]
        task["go_ahead"] = json.loads(json.dumps({k: gate["entry"].get(k) for k in ("who", "date", "said", "scope", "cap_usd")}, default=str)) | {"spent_before_usd": gate["spent_usd"]}
    if level_of(settings) not in (task.get("levels") or [1, 2]):
        raise SystemExit(f"{scenario} runs at levels {task.get('levels')}, not at level {level_of(settings)}")
    if source is not None:
        task = source
        if task.get("id") != scenario:
            raise SystemExit(f"{replay} is a drive of {task.get('id')}, not {scenario}")
    # (C11b: California always runs on a chunk, the map cut out round the drive (src/chunk/); a replay on its source's
    # own, the same id, or it is refused: another build's chunk is another world)
    # (the road signs: a new drive has them, as config/world.yaml call.signs says, and its task.json says so,
    # "signs": true, where its build made them; a replay has them only when its source did, so a record from before
    # the signs replays without them, on the same chunk as before)
    if source is None:
        task["signs"] = bool((yaml.safe_load((root / "config/world.yaml").read_text()).get("call") or {}).get("signs", True))
    chunk = chunk_for(scenario, root=root, drive=task, source=_path(root, "city3d_page", "CALIFORNIAWORLD_CITY3D_PAGE"), log=log,
                      signs=bool(task.get("signs")))
    if source is None:
        task["signs"] = chunk.signs  # (false where the build made none)
    if source is not None and (source.get("chunk_cut") or {}).get("id") not in (None, chunk.id):
        raise SystemExit(f"{replay} ran on chunk {source['chunk_cut']['id']}, this build cuts {chunk.id}: a replay needs its source's map")
    task["chunk_cut"] = chunk.summary()
    # the harness fingerprint and the batch lock (src/californiaworld/harness_version.py):
    # every call, text or voice, records the code it ran on; under CALIFORNIAWORLD_HARNESS_LOCK a
    # call whose code differs is refused here, before its record is made and before any billed call
    from ..californiaworld.harness_version import begin as _harness_begin
    _harness = _harness_begin(root / "config/scenarios" / f"{scenario}.yaml", root=root)
    out.mkdir(parents=True)
    (out / "harness.json").write_text(json.dumps(_harness, indent=1))
    if composed:  # what the call sends (or would send): the prompts and tools, and every file they came from
        (out / "prompts").mkdir()
        (out / "prompts" / "agent_system.md").write_text(composed["agent_system"])
        (out / "prompts" / "user_system.md").write_text(composed["user_system"])
        for k in ("agent_tools", "user_tools", "manifest"):
            (out / "prompts" / f"{k}.json").write_text(json.dumps({**composed[k], "level": level_of(settings)} if k == "manifest" else composed[k], indent=1))
    # the pictures every so many turns: a replay takes them when its source did (the world is the same only then)
    # (row 0.20: CALIFORNIAWORLD_PICTURES_EVERY draws an offline drive's pictures as often as a live one, so
    #  a free vision drive copies the paid one's picture load; paid vision_canary_20261101_1 fell 13 to 89 s behind)
    pictures_every = task.get("pictures_every") if replay and task.get("pictures_every") else (
        int(os.environ.get("CALIFORNIAWORLD_PICTURES_EVERY") or 0) or (1 if live else 5))
    task["pictures_every"] = pictures_every
    # (C13/C14: a voice or vision drive runs the streaming Live path; a replay walks its source's world again, whatever
    # its path. Vision is voice plus the dashcam and the car screen streamed into the Live session, src/cardrive/voice.py)
    voice_mode = (path in ("voice", "vision", "novision")) and not replay
    # (row 0.20, paid vision_canary_20261101_1: a live drive drew the dashcam and the car screen for the Live
    #  session every tick (4 a second) in software WebGL, 3 to 8 s a picture, and the car's world fell 13 s behind the call
    #  by the Geary Street call, 89 s by the end, then caught up in bursts: the car went some 150 m while one line was
    #  spoken and answered. Gemini Live takes video at 1 frame a second at most (ai.google.dev/gemini-api/docs/live-guide),
    #  as Pipecat and LiveKit Agents send it. A voice or vision drive, live or offline, sends the dashcam every 2 world
    #  seconds (FRAME_TICKS), so a free vision drive carries the paid one's picture load)
    if voice_mode and not os.environ.get("CALIFORNIAWORLD_PICTURES_EVERY"):
        pictures_every = task["pictures_every"] = frame_ticks(task)   # (the task's drive.frame_every_s, else 2 s)
    # (and draws them on the machine's GPU, web/tools/sidecar.mjs CALIFORNIAWORLD_RENDER=gpu, 0.2 s a dashcam picture
    #  against 3 to 8 s in software; a replay draws as its source did, its pictures' sha256 are of that renderer)
    # (a new run draws on the GPU first, at every level, and in software only when the GPU cannot draw here;
    #  web/tools/sidecar.mjs makes that choice ("auto") and its start reply says which drew, kept below in task.json.
    #  A replay forces its source's renderer, "soft" for a record from before the field, with no fallback)
    task["render"] = os.environ.get("CALIFORNIAWORLD_RENDER") or (
        (source or {}).get("render", "soft") if replay else "auto")
    dts = None
    assistant: Any = None
    guide_lines = None
    if replay:
        driver, assistant = B.RecordDriver(Path(replay)), B.RecordAssistant(Path(replay))
        max_turns = len(driver.turns)  # (the record's own turns, no more)
        # (C10: each turn as long as its source's: a live call's turns ran on the wall clock)
        src = [json.loads(l) for l in (Path(replay) / "record.jsonl").read_text().splitlines() if l.strip()]
        dts = [l.get("dt", task.get("turn_s", 2.0)) for l in src]
    elif voice_mode and brains is not None and isinstance(brains, dict):
        # (C13 offline test: the scripted driver and the fake Live wire's scripted guide; nothing billed)
        driver, guide_lines = brains["driver"], brains.get("guide_lines")
    elif voice_mode and live:
        from tau2.worlds.tools import to_openai_chat  # (the harness's adapter, live only)

        from ..cardrive.voice import held_turn_tools

        # (the voice path holds a turn of the route asked for early, and its driver's turn tool says so)
        # (buttons 2: the car's own turn button holds a turn at a named street, so its words stand as written;
        #  and he gets only the driving buttons, plus any the task names in driver.buttons: a short list he can follow)
        b2 = buttons_of(root, task) >= 2
        if b2:
            keep = set(DRIVING_BUTTONS) | set((task.get("driver") or {}).get("buttons") or [])
            driver_tools = [t for t in to_openai_chat(composed["user_tools"]) if ((t or {}).get("function") or {}).get("name") in keep]
            for t in driver_tools:   # (no "straight" to commit, and the street named in at only)
                f = t["function"]
                if f["name"] == "turn":
                    props = f["parameters"]["properties"]
                    props["direction"]["enum"] = [x for x in props["direction"].get("enum", []) if x != "straight"]
                    props.pop("onto", None)
        else:
            driver_tools = held_turn_tools(to_openai_chat(composed["user_tools"]))
        driver = B.LunaDriver(composed["user_system"], driver_tools, go_ahead=True)
        # (the assistant is the Gemini Live model over the bidi wire, built inside src/cardrive/voice.py)
    elif voice_mode:
        driver = P.ScriptedDriver(task["destination"], mph=task["driver"].get("mph", 50), asks=task["driver"].get("asks"), first=task["driver"].get("first"))
    elif live:
        from tau2.worlds.tools import to_gemini, to_openai_chat  # (the harness's adapters, live only)

        driver = B.LunaDriver(composed["user_system"], to_openai_chat(composed["user_tools"]), go_ahead=True)
        if astra_text:   # GPT-6 Astra on the Responses API, the same tools and system prompt (chat-completions tool schemas)
            assistant = AT.AstraAssistant(composed["agent_system"], to_openai_chat(composed["agent_tools"]), model=os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"],
                                          go_ahead=True, log_path=out / "astra_text.jsonl")
        else:
            assistant = B.LiveAssistant(composed["agent_system"], to_gemini(composed["agent_tools"]), go_ahead=True)
    elif brains is not None:
        driver, assistant = brains
    else:
        # (the up to 50 mph where a scenario does not say)
        driver = P.ScriptedDriver(task["destination"], mph=task["driver"].get("mph", 50), asks=task["driver"].get("asks"), first=task["driver"].get("first"))
        assistant = P.ScriptedAssistant()
        if assistant_delay_s:
            assistant = P.SlowAssistant(assistant, float(assistant_delay_s))
            task["assistant_delay_s"], wall_clock = float(assistant_delay_s), True
    # (C11b: the turn window, the scenario's own or the world's, config/world.yaml call.turn_window_m)
    call_cfg = yaml.safe_load((root / "config/world.yaml").read_text()).get("call") or {}
    # (CALIFORNIAWORLD_ASSISTANT_WAKE for a readiness run of the other wake, as NYC World's NYCWORLD_ASSISTANT_WAKE)
    task["assistant_wake"] = (os.environ.get("CALIFORNIAWORLD_ASSISTANT_WAKE") if not replay else None) or task.get("assistant_wake") \
        or call_cfg.get("assistant_wake", "events")
    task["quiet_wake_s"] = float(task.get("quiet_wake_s") or call_cfg.get("quiet_wake_s", 30))
    if task["assistant_wake"] not in ("events", "every_turn"):
        raise SystemExit(f"assistant_wake: events or every_turn, not {task['assistant_wake']!r}")
    task["approach_tick_s"] = float(task.get("approach_tick_s") or (yaml.safe_load((root / "config/world.yaml").read_text()).get("call") or {}).get("approach_tick_s", 0.25))
    if gate and astra_text:   # the reserve on the text ledger, before anything is billed
        AT.text_reserve(gate, scenario, name, os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"])
    elif gate:  # (the budget reserved on the ledger before anything is billed)
        Path(gate["ledger"]).parent.mkdir(parents=True, exist_ok=True)
        with open(gate["ledger"], "a") as fh:
            fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "scenario": scenario, "level": level_of(settings), "name": name,
                                 "reserved_usd": gate["budget_usd"], "go_ahead": f"{gate['entry']['who']} {gate['entry']['date']}"}) + "\n")
    task["turn_window_m"] = float(task.get("turn_window_m") or (yaml.safe_load((root / "config/world.yaml").read_text()).get("call") or {}).get("turn_window_m", 30))
    # (trial pacing 01: and its seconds of travel at the car's speed, the scenario's own or the world's; a
    # replay keeps its source's, and a source from before it ran on metres only)
    if source is None:
        task["turn_window_s"] = float(task["turn_window_s"] if task.get("turn_window_s") is not None else call_cfg.get("turn_window_s", 0))
        # (trial pacing 02: the city ease-off while a reply is owed, "ease_off" or "none", and its turning speed)
        task["pacing"] = task.get("pacing") or call_cfg.get("pacing", "none")
        task["ease_off_mph"] = float(task.get("ease_off_mph") or call_cfg.get("ease_off_mph", 12))
        if task["pacing"] not in ("ease_off", "none"):
            raise SystemExit(f"pacing: ease_off or none, not {task['pacing']!r}")
        # (trial pacing 03: what decides a freeway exit, the lane at the gore or, the old rule, the ask)
        task["gore_rule"] = task.get("gore_rule") or call_cfg.get("gore_rule", "ask")
        if task["gore_rule"] not in ("lane", "ask"):
            raise SystemExit(f"gore_rule: lane or ask, not {task['gore_rule']!r}")
        # (trial pacing 09: a freeway exit's or fork's staged alerts, the metres before it and the close approach's two;
        # [] and false the old wake, with none; a replay keeps its source's, and a source from before had none)
        task["highway_alerts_m"] = [float(m) for m in (task["highway_alerts_m"] if task.get("highway_alerts_m") is not None else call_cfg.get("highway_alerts_m") or [])]
        if highway_alerts is not None:  # (09: "off", or the metres, "3219,1609,500", for a comparison run)
            task["highway_alerts_m"] = [] if highway_alerts == "off" else [float(m) for m in highway_alerts.split(",") if m]
            task["highway_alert_near"] = highway_alerts != "off"
        task["highway_alert_near"] = bool(task["highway_alert_near"] if task.get("highway_alert_near") is not None else call_cfg.get("highway_alert_near", False))
        # (arm the manoeuvre: a turn or an exit held and executed at the point within this many metres of the
        # junction; 0 is the current behaviour, no arming. Set on the scripted driver below)
        task["arm_window_m"] = float(task["arm_window_m"] if task.get("arm_window_m") is not None else call_cfg.get("arm_window_m", 0))
        # (staged approach wake: near a decision point wake at these staged distances instead of every
        # approach tick; [] the current behaviour. Read by episode.drive (the scripted loop) from the task; the live
        # voice path (voice.VoiceDrive._watch) already wakes once per manoeuvre on the approach, not every tick)
        task["approach_wake_m"] = [float(m) for m in (task["approach_wake_m"] if task.get("approach_wake_m") is not None else call_cfg.get("approach_wake_m") or [])]
        # (the trial board's issue 1: the rule the driver's buttons follow, web/src/car/drive.js setButtons: 1
        #  the rule before, 2 a turn at a named street held for it, lanes by number, the junctions ahead, only the person
        #  moves. CALIFORNIAWORLD_BUTTONS for a trial run; a replay keeps its source's, and a source from before ran on 1)
        task["buttons"] = buttons_of(root, task)
        # (the levels, worlds/trial-board/issues/README.md: "baseline", or "no_wait", the world never waits for
        #  the assistant: no ease-off while a reply is owed and no held time taken off the clock, so time is real time.
        #  CALIFORNIAWORLD_VARIANT for a trial run; a replay keeps its source's, and a source from before is the baseline)
        task["variant"] = os.environ.get("CALIFORNIAWORLD_VARIANT") or task.get("variant") or call_cfg.get("variant", "baseline")
        if task["variant"] not in ("baseline", "no_wait"):
            raise SystemExit(f"variant: baseline or no_wait, not {task['variant']!r}")
        if task["variant"] == "no_wait":
            task["pacing"] = "none"
        if task["buttons"] not in (1, 2):
            raise SystemExit(f"buttons: 1 or 2, not {task['buttons']!r}")
        # (guard 1: a model driver's move needs the assistant's word, src/cardrive/driver_moves.py: "told", or
        #  "free", the behaviour before. CALIFORNIAWORLD_DRIVER_MOVES for a trial run; a replay keeps its source's)
        task["driver_moves"] = os.environ.get("CALIFORNIAWORLD_DRIVER_MOVES") or task.get("driver_moves") or call_cfg.get("driver_moves", "told")
        if task["driver_moves"] not in ("told", "free"):
            raise SystemExit(f"driver_moves: told or free, not {task['driver_moves']!r}")
    if isinstance(driver, P.ScriptedDriver):
        driver.arm_window_m = float(task.get("arm_window_m") or 0.0)
        driver.buttons = int(task.get("buttons") or 1)
    if isinstance(assistant, P.ScriptedAssistant):
        assistant.buttons = int(task.get("buttons") or 1)   # (buttons 2 names the turn behind a new name)
    (out / "task.json").write_text(json.dumps(task, indent=1))
    # (guard 6: the call's own file from its start, so a call that dies leaves a trace)
    started = call_start(out, scenario=scenario, level=level_of(settings), live=bool(live and not replay), path=path, task=task,
                         driver=driver, assistant=assistant)
    env = {**os.environ, "CALIFORNIAWORLD_CITY3D_PAGE": chunk.page, "CALIFORNIAWORLD_RENDER": task["render"]}
    lv = task.get("levers") or {}
    if os.environ.get("CALIFORNIAWORLD_UPGRADES") and not replay:
        task["upgrades"] = os.environ["CALIFORNIAWORLD_UPGRADES"]   # (the look an evaluation run drew, kept in task.json)
    query = page_query(task)  # (the seed, the levers, the crowd and the road signs)
    t0 = time.time()
    with CarPage(root / "web", log=out / "sidecar.stderr.log", env=env) as page:
        drew = page.start(query=query)
        # (the renderer that really drew, "gpu" or "soft", in the record before the drive: a replay draws the same way)
        task["render"] = drew.get("render") or ("gpu" if task["render"] == "gpu" else "soft")
        if drew.get("render_fallback"):
            task["render_fallback"] = drew["render_fallback"]
        (out / "task.json").write_text(json.dumps(task, indent=1))
        page.act("car", "weather", {**task.get("weather", {}), **({"cabinC": task["cabin_c"]} if "cabin_c" in task else {})})
        r = page.act("car", "start", task["start"], task["start"].get("heading"))
        if not r.get("ok"):
            raise RuntimeError(f"the car could not start: {r}")
        # closures: a cut [ax, az, bx, bz] there from the start, or {"at_s": s, "strip": [...]} closing on the way
        timed = []
        for i, c in enumerate(lv.get("closures") or []):
            if isinstance(c, dict):
                timed.append({"at_s": c["at_s"], "act": ["walk", "close", f"task{i}", c["strip"][:2], c["strip"][2:4], 0.6]})
            else:
                page.act("walk", "close", f"task{i}", c[:2], c[2:4], 0.6)
        for m in task.get("inbox") or []:  # (messages arriving on the way, for read_messages)
            page.act("car", "message", m["from"], m["text"], m.get("at_s", 0))
        if task.get("lot"):   # (the Park tasks: the car park drawn, and the car's way into it, web/src/car/lot.js)
            page.act("lot", "place", task["lot"])
            page.act("car", "lot", task["lot"])
        if task.get("hide"):   # (the car controls tasks: what the car's data leaves out, web/src/car/tools.js)
            page.act("car", "hide", task["hide"])
        for a in task.get("acts") or []:   # (C37 to C50: a task's set-up, the page's own actions: fuel, places, glare)
            page.act(*a)
        if task.get("boards"):   # (the errand tasks: the task's notices by the road, web/src/real/layers/boards.js)
            up = page.act("boards", "place", task["boards"])
            if len(up or []) != len(task["boards"]):
                raise RuntimeError(f"drive.boards: the page put up {up} of {[b.get('id') for b in task['boards']]}")
        # (C11b: the turn window, the scenario's or the world's)
        page.act("car", "turnWindow", task["turn_window_m"], float(task.get("turn_window_s") or 0))
        page.act("car", "goreRule", task.get("gore_rule") or "ask")  # (a source from before ran on the old rule)
        page.act("car", "buttons", int(task.get("buttons") or 1))    # (a source from before ran on 1)
        # (the page rests in the driver's own view, the one his pictures are drawn in, so drawing them never
        #  switches views and waits for the page: src/cardrive/episode.py DRIVER_VIEW)
        page.act("car", "view", DRIVER_VIEW)
        page.drive(1.0)
        page.settle()
        walk = None
        voice_res = None
        # (a Live call cut off before its outcome was written is on the wall clock too: its gemini_raw.jsonl says so)
        if replay and (((Path(replay) / "outcome.json").is_file() and json.loads((Path(replay) / "outcome.json").read_text()).get("clock") == "wall")
                       or (not (Path(replay) / "outcome.json").is_file() and (Path(replay) / "gemini_raw.jsonl").is_file())):
            # (C10: a call on the wall clock is walked again op for op from its ops.jsonl, the models not asked again)
            walk = walk_again(page, Path(replay) / "ops.jsonl", on_tick=film)  # (``film``: src/cardrive/film.py)
            # (row 0.22: the car's turn log of the world walked again, so a fix to the car's bookkeeping of
            #  the turns asked re-scores a paid record for free, the source left as it was)
            (out / "turn_window.json").write_text(json.dumps(page.act("car", "turnLog"), indent=1))
            res = {"turns": 0, "usd": 0.0, "clock": "wall"}
        elif voice_mode:
            # (C13: the true-duplex Gemini Live voice drive, on the wall clock; offline it uses the fake Live wire and a
            # scripted driver, nothing billed; live the real bidi wire and Luna, spoken by ElevenLabs)
            from ..cardrive.voice import run_voice_drive
            from ..cardrive.live_wire import ENDPOINT  # noqa: F401 (imported to surface an import error early)

            clock = _voice_clock(live)
            res = run_voice_drive(page=page, composed=composed, driver=driver, task=task, out=out, clock=clock,
                                  assistant_sees=assistant_sees_of(settings),
                                  max_turns=max_turns or task.get("max_turns") or _cap_turns(task),
                                  pictures_every=pictures_every, budget_usd=None, live=bool(live),  # budget_usd is a reservation only
                                  on_spend=(_spend_logger(root, scenario, level_of(settings)) if live else None),
                                  on_turn=_logger(log), cfg={**_voice_cfg(call_cfg, settings, task), "driver_moves": task.get("driver_moves") or "told"}, log=log,
                                  guide_lines=guide_lines, timed=timed,   # (timed closures on the live path too)
                                  opening=opening)
            voice_res = res
        else:
            res = drive(page, driver, assistant, task=task, out=out, turn_s=task.get("turn_s", 2.0),
                        max_turns=max_turns or task.get("max_turns") or _cap_turns(task), budget_usd=None, max_call_s=600.0,
                        pictures_every=pictures_every, timed=timed, assistant_sees=assistant_sees_of(settings),
                        # the Astra text baseline is on the stepped clock: the world waits while the model thinks
                        wall_clock=(live and not astra_text or bool(wall_clock)) and not replay, dts=dts, on_turn=_logger(log),
                        text_wake=AT.wake_gaps() if astra_text else None)
    if walk is not None:
        outcome = {"success": walk["same"], "replay": {"source": str(replay), **walk}, "task": scenario, "level": level_of(settings),
                   "clock": "wall", "wall_s": round(time.time() - t0, 1)}
        (out / "outcome.json").write_text(json.dumps(outcome, indent=1))
        # (guard 6: a call walked again ended too; its call.json says so)
        (out / "call.json").write_text(json.dumps({**started, "state": "ended", "ended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                   "usd": 0.0, "turns": 0, "replay": str(replay)}, indent=1, default=str))
        log(json.dumps(outcome))
        return {**outcome, "out": str(out)}
    if voice_res is not None:
        # (C13: the voice drive scores its record on the thinking-only clock, as the text path does, and shows the real
        # elapsed world time beside it; its own brains names, the Live model as the assistant)
        from ..cardrive.voice import build_outcome
        assistant_model = os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL") or B.ASSISTANT_MODEL
        outcome = build_outcome(out / "record.jsonl", task, voice_res)
        a_kind = assistant_model if live else "fake (gemini live wire)"
        outcome.update({"task": scenario, "level": level_of(settings), "mode": mode_of(settings), "settings": settings,
                        "prompts_composed": bool(composed), "clock": "wall",
                        "brains": {"driver": driver.kind, "assistant": a_kind, "driver_model": getattr(driver, "model", None), "assistant_model": assistant_model if live else None},
                        "turns": res["turns"], "usd": res["usd"], "ended": res.get("ended"), "error": res.get("error"), "tool_caps": res.get("tool_caps"),
                        "world_s": res.get("world_s"), "held_s": res.get("held_s"), "thinking_s": res.get("thinking_s"),
                        "usd_by_kind": res.get("usd_by_kind"), "mic_chunks": res.get("mic_chunks"), "frames_sent": res.get("frames_sent"),
                        "frames_dropped": res.get("frames_dropped"), "max_lag_s": res.get("max_lag_s"),
                        "frames": res.get("frames"), "driver_moves": res.get("driver_moves"),   # (guards 1, 3 and 4) "cues_merged": res.get("cues_merged"), "assisted": res.get("assisted"), "render": task.get("render"),
                        "duplex": res.get("duplex"),   # the listening driver's summary (counts of backchannels, fillers, cut-ins, yields)
                        "assistant_requests": res.get("assistant_requests"), "assistant_wake": res.get("assistant_wake"),
                        "wall_s": round(time.time() - t0, 1), "usd_simulated": not live})
        if res.get("agent_opening") is not None:  # the kickoff and the greeting (events.jsonl)
            outcome["agent_opening"] = res["agent_opening"]
        if res.get("silence") is not None:  # silence policy: settings, counts, every note and nudge
            outcome["silence"] = res["silence"]
        # void rules (src/cardrive/void_rules.py): the Live close kept, and the call's VOID decision
        from ..cardrive.void_rules import apply as _world_void
        outcome["live_close"] = res.get("live_close")
        _world_void(outcome, out, task, res)
        (out / "outcome.json").write_text(json.dumps(outcome, indent=1))
        (out / "call.json").write_text(json.dumps({"world": _world_name(), "scenario": scenario, "level": level_of(settings), "live": bool(live and not replay),
            "call_mode": path, "clock": "wall", "state": "ended", "started_utc": started["started_utc"],
            "ended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "driver": {"kind": driver.kind, "model": getattr(driver, "model", None)},
            "assistant": ({"kind": a_kind, "model": assistant_model if live else None, "priced_as": assistant_model if assistant_model in B.PRICES else B.ASSISTANT_MODEL,
                           "prices": B.PRICES.get(assistant_model if assistant_model in B.PRICES else B.ASSISTANT_MODEL)} if bridge_route_of() is None else
                          # a bridge model (GPT Live): its route and the prices its usage was billed at, not Gemini's row
                          {"kind": a_kind, "model": assistant_model if live else None, "priced_as": bridge_route_of().model,
                           "prices": bridge_route_of().prices, "route": bridge_route_of().as_dict()}),
            **({"route": bridge_route_of().as_dict()} if bridge_route_of() is not None else {}),
            "brains": {"driver": driver.kind, "assistant": a_kind},
            "go_ahead": task.get("go_ahead"), "usd": res["usd"], "turns": res["turns"], "signs": bool(task.get("signs")),
            "silence": _silence_fields()}, indent=1, default=str))  # silence policy
        if gate:  # (the measured spend, on the ledger the next call's gate reads)
            Path(gate["ledger"]).parent.mkdir(parents=True, exist_ok=True)
        with open(gate["ledger"], "a") as fh:
                fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "scenario": scenario, "level": level_of(settings), "name": name,
                                     "usd": res["usd"], "go_ahead": f"{gate['entry']['who']} {gate['entry']['date']}"}) + "\n")
        _auto_pages(out, log)
        _blob_backup(out, log)  # (every trial's artifacts to blob duplex-world-omni/; again after pages stitch)
        log(json.dumps(outcome))
        return {**outcome, "out": str(out)}
    outcome = score(out / "record.jsonl", task)
    # (C10: the scenario's stages and rubrics, from the same checks, as task.json keeps them)
    outcome["evaluation"] = evaluate(task.get("evaluation") or {}, outcome)
    if no_vision(settings):
        _no_vision_drop_seen(outcome, task)
    outcome.update({"task": scenario, "level": level_of(settings), "mode": mode_of(settings), "settings": settings, "prompts_composed": bool(composed),
                    "brains": {"driver": driver.kind, "assistant": assistant.kind, "driver_model": getattr(driver, "model", None), "assistant_model": getattr(assistant, "model", None)}, "turns": res["turns"], "usd": res["usd"], "assistant_requests": res.get("assistant_requests"), "assistant_wake": res.get("assistant_wake"),
                    "ended": res.get("ended"), "tool_caps": res.get("tool_caps"),
                    "wall_s": round(time.time() - t0, 1), "usd_simulated": not live, "clock": res.get("clock", "step")})
    if res.get("silence") is not None:  # silence policy: settings, counts, every note and nudge
        outcome["silence"] = res["silence"]
    if astra_text:   # the text baseline: the cue policy, the clips withheld, the clock, the assistant's own spend
        outcome["cue_policy"] = AT.CUE_POLICY
        outcome["text_mode"] = {**task["text_mode"], **AT.cue_record(out), "assistant_usd": round(assistant.usd, 5), "assistant_calls": assistant.calls_made,
                                "assistant_tokens": assistant.tokens, "driver_usd": round(res["usd"] - assistant.usd, 5), "world_s": _world_s(out)}
    # void rules (src/cardrive/void_rules.py): the call's VOID decision
    from ..cardrive.void_rules import apply as _world_void
    _world_void(outcome, out, task, res)
    if replay:
        mine = [json.loads(l)["pictures"] for l in (out / "record.jsonl").read_text().splitlines() if l.strip()]
        theirs = [json.loads(l)["pictures"] for l in (Path(replay) / "record.jsonl").read_text().splitlines() if l.strip()]
        outcome["replay"] = {"source": str(replay), "turns": [len(mine), len(theirs)], "same": mine == theirs,
                             "first_different": next((i for i, (a, b) in enumerate(zip(mine, theirs)) if a != b), None)}
    (out / "outcome.json").write_text(json.dumps(outcome, indent=1))
    # (C11b: what the call was made with, beside the record: the two models, the assistant's thinking and prices, the
    # go-ahead, the spend; and each turn's latency, on the record's lines)
    (out / "call.json").write_text(json.dumps({"world": _world_name(), "scenario": scenario, "level": level_of(settings), "live": bool(live and not replay),
        "state": "ended", "started_utc": started["started_utc"], "ended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "driver": {"kind": driver.kind, "model": getattr(driver, "model", None)},
        "assistant": {"kind": assistant.kind, "model": getattr(assistant, "model", None), "thinking": (getattr(assistant, "thinking", None) or [None])[0],
                      "priced_as": getattr(assistant, "priced_as", None), "prices": B.PRICES.get(getattr(assistant, "priced_as", None) or "") or getattr(assistant, "prices", None)},
        **({"cue_policy": AT.CUE_POLICY, "text_mode": outcome["text_mode"]} if astra_text else {}),
        "go_ahead": task.get("go_ahead"), "usd": res["usd"], "turns": res["turns"], "signs": bool(task.get("signs")),
        "silence": _silence_fields()}, indent=1, default=str))  # silence policy
    if gate and astra_text:   # the measured spend, on the text ledger
        AT.text_settle(gate, scenario, name, os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"], res["usd"], assistant.usd)
    elif gate:  # (the measured spend, on the ledger the next call's gate reads)
        Path(gate["ledger"]).parent.mkdir(parents=True, exist_ok=True)
        with open(gate["ledger"], "a") as fh:
            fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "scenario": scenario, "level": level_of(settings), "name": name,
                                 "usd": res["usd"], "go_ahead": f"{gate['entry']['who']} {gate['entry']['date']}"}) + "\n")
    log(json.dumps(outcome))
    return {**outcome, "out": str(out)}
