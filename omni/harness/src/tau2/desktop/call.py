# one call of a desktop-VM world: the world, its scenario, its settings and what they select
"""A desktop-VM world (``world.runtime: desktop_vm``) plugs into the calc runtime through its ``config/world.yaml``.
Besides ``world`` and ``settings`` it has these sections:

- ``desktop``: what the harness needs to know about the world (task id, seed table, result file, user hooks,
 agent frames and prompt rules; see ``DESKTOP_KEYS``);
- ``version`` and ``calc``: the calc runtime config (``tau2.domains.calc.config``);
- ``gemini_setup``: the Gemini Live setup message without its system instruction, tools and media resolution,
 which come from the prompts, the tools and the settings when the call starts;
- any section of the world's own (for example its user's settings).

``config/scenarios/<id>.yaml`` names one scenario: its ``scenario`` number (unique in the world; its data is the
seed table's record ``"<number>"``; older files name the record directly as ``seed``), optionally ``data`` (the
scenario folder under ``data/scenarios`` that holds the record's files, when it is not the scenario's own), and any
section values that differ for that scenario (merged over world.yaml).

Settings the harness acts on (a world declares the ones it offers in its ``settings`` section):

============== ====================================================================================
``video`` frames of the screen go to the agent (only with ``audio_visual``)
``screen_text`` the screen's text read-out is pushed to the agent (only with ``audio_visual``)
``sham`` the plot's pointer moves and notification are logged shams
a tool name switches that perception tool (``look``, ``zoom``, ``recall``, ``read_cells``);
 ``desktop.tool_settings`` lets other settings switch a tool (``get_view: [read_cells, video]``)
============== ====================================================================================

In voice mode (``audio_visual: false``) no frame and no read-out is ever sent, and the voice tools are given as
they are: the agent reads the screen only through tools it calls itself.

 from tau2.desktop import open_call
 call = open_call("calcworld", "task1_scenario8", ["zoom=false"])
 call.seed, call.label, call.prompts, call.tools, call.agent_prompt()
 call.record_dir("B_s0_1") # <world>/experiments/scenarios/task1_scenario8/<label>/B_s0_1/record
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Union

import yaml

from tau2.worlds import (World, WorldError, activate, build_prompts, experiment_dir, find_world, load_tools,
                         mode, resolve_settings, settings_label)
from tau2.worlds.prompts import Prompts
from tau2.worlds.tools import ToolSet

if TYPE_CHECKING:
    from tau2.desktop.app_ops import WorldOps
    from tau2.desktop.desktop_audio import DesktopAudioSpec

__all__ = [
    "CALL_ENV",
    "DESKTOP_KEYS",
    "HARNESS_SETTINGS",
    "IMAGE_PERCEPTION_TOOLS",
    "TEXT_PERCEPTION_TOOLS",
    "PERCEPTION_TOOLS",
    "HOST_TOOLS",
    "WORLD_HOOKS",
    "SCENARIO_TASK_HOOKS",
    "DesktopCall",
    "open_call",
    "activate_call",
    "active_call",
    "deactivate_call",
    "call_from_provenance",
    "scenario_file",
    "scenario_ids",
    "world_of_path",
]

CALL_ENV = "DWO_DESKTOP_CALL"  # the active call, for a child process: {"world", "scenario", "settings"}
HARNESS_SETTINGS = ("audio_visual", "video", "screen_text", "sham")
IMAGE_PERCEPTION_TOOLS = frozenset({"look", "zoom", "recall"})
TEXT_PERCEPTION_TOOLS = frozenset({"read_cells", "get_view"})
PERCEPTION_TOOLS = IMAGE_PERCEPTION_TOOLS | TEXT_PERCEPTION_TOOLS
HOST_TOOLS = frozenset({"cancel_pending"})
DESKTOP_KEYS = {
    "base_task_id": "the task id every seed expands from (<base>__<seed>)",
    "pilot_scenario": "the scenario of the 'pilot' task split",
    "result_file": "the file the VM saves, kept in the record as result/<name>",
    "pointer_beat": "the plot beat whose first frame sent anchors the user's pointing (null: none)",
    "geometry_check": "sheet and cells of the infra gate's geometry round trip",
    "user_seed_keys": "the seed table keys the user may hold (UserSeedSlots)",
    "paths": "seeds, tasks, scenario_data, rules, diagnostics: files relative to the world folder",
    "user": "builder ('module:function' in the world package), plot_slots, info (optional hooks)",
    "frames": "long_side, jpeg_quality, media_resolution of the agent's frames",
    "frames_with_perception": "the frame values that replace them while any perception tool is on (optional)",
    "tool_settings": "tool name: the setting (or list of settings, all on) that switches a tool without a setting of its own",
    "agent_prompt": "template (a world file used as the full agent prompt) and perception_settings",
    "legacy_arms": "old arm letter: the settings it stood for (reading records made before settings)",
    "app_ops": "the world's own VM-side ops in place of calc_ops: op_table, package_dir, python, snapshot_after "
               "(tau2.desktop.app_ops)",
    "hooks": "per-scenario world code, 'module:function' in the world package: toolset, tool_args, collect (WORLD_HOOKS)",
    "scenario_tasks": "scenarios without a seed table row run as tasks built from their files: setup, popups, region "
                      "('module:function' in the world package, SCENARIO_TASK_HOOKS)",
    # the VM's desktop sound mixed into the agent's input (tau2.desktop.desktop_audio)
    "desktop_audio": "enabled, start ('module:function' in the world package), gain_db, max_lag_ms, connect_timeout_s, "
                     "on_failure, capture: the VM's sound in the agent's input (tau2.desktop.desktop_audio; off when absent)",
}
# desktop.hooks: what a world with its own VM-side ops decides per scenario (ComputerUseWorld HARNESS_BRIDGE.md)
WORLD_HOOKS = {
    "toolset": "(scenario doc, settings) -> the agent's tools: a list, or an object or mapping with tools and sources",
    "tool_args": "(scenario doc) -> {tool or op name: {argument: value}} the harness adds to that op's VM requests",
    "collect": "(scenario doc, record folder, VM base URL) -> a JSON-able summary: the world fetches what its checks "
               "need from the live VM at the end of the call (the harness runs it before the VM is released)",
    # ComputerUseWorld's cues (which perceptual additions a call runs)
    "scenario_view": "(scenario doc, settings) -> (the scenario as this call runs it, a JSON-able note kept in "
                     "deployment.json under scenario_view): every reader of the call's scenario gets the view",
}
# desktop.scenario_tasks (HARNESS_BRIDGE.md slices 6, 7 and 9): with ``setup``, every scenario that is not in
# the seed table file runs as a scenario task (tau2.desktop.scenario_task); 'module:function' in the world package
SCENARIO_TASK_HOOKS = {
    "setup": "(scenario doc, VM base URL) -> the setup report: the world builds the scenario's start on the fresh VM "
             "(files, sites, mail, windows); with it, every scenario not in the seed table is a scenario task",
    "popups": "(scenario doc) -> {pop-up id: delivery plan} (via, show.argv, close.after_s, close.argv_template, "
              "close.id_key, timeout_s): what the apparatus runs when the user asks for that pop-up",
    "region": "(app, locate reply) -> {visible, box_px [x0, y0, x1, y1], aim_px, reason}: a point target's box from "
              "its <app>.locate reply, in the app's own rectangle form",
}
_SCENARIOS = ("config", "scenarios")


def _deep_merge(base: Any, over: Any) -> Any:
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = _deep_merge(base.get(k), v) if k in base else copy.deepcopy(v)
        return out
    return copy.deepcopy(over)


def scenario_file(world: World, scenario: str) -> Path:
    """The yaml of a scenario: ``config/scenarios/<id>.yaml`` or ``<id>.yaml`` in a subfolder of it (the world's twin
 is src/scenario/scenario_files.py). When none exists the top-level path is returned, for the error message."""
    d = world.path(*_SCENARIOS)
    top = d / f"{scenario}.yaml"
    if top.is_file() or not d.is_dir():
        return top
    hits = sorted(d.rglob(f"{scenario}.yaml"))
    return hits[0] if hits else top


def scenario_ids(world: World) -> list[str]:
    """The scenarios a world declares (``config/scenarios/<id>.yaml``, subfolders included), sorted by task and
 scenario number."""
    d = world.path(*_SCENARIOS)
    ids = [p.stem for p in d.rglob("*.yaml") if not any(s.startswith((".", "_")) for s in p.relative_to(d).parts)
           ] if d.is_dir() else []

    def key(s: str) -> tuple:
        parts = s.replace("task", "").split("_scenario")
        return tuple(int(p) if p.isdigit() else p for p in parts)

    return sorted(ids, key=key)


# parsed scenario files, keyed by path, mtime and size. The seed table is rebuilt from every
# scenario file many times per call; with the 150 corpus v3 tasks that took minutes in pure Python YAML before the
# call started. A changed file is parsed again; callers get a deep copy.
_SCENARIO_DOC_CACHE: dict[tuple, Any] = {}
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _scenario_yaml(p: Path) -> Any:
    st = p.stat()
    key = (str(p), st.st_mtime_ns, st.st_size)
    if key not in _SCENARIO_DOC_CACHE:
        try:
            _SCENARIO_DOC_CACHE[key] = yaml.load(p.read_text(encoding="utf-8"), Loader=_YAML_LOADER)
        except yaml.YAMLError as e:
            # a file being rewritten by hand or by an agent: a WorldError, so another scenario's half-written file is
            # skipped (scenario_task.scenario_seeds) while the call's own scenario still fails closed
            raise WorldError(f"{p}: not valid YAML: {e}") from e
    return copy.deepcopy(_SCENARIO_DOC_CACHE[key])


def _scenario_doc(world: World, scenario: str) -> dict[str, Any]:
    p = scenario_file(world, scenario)
    if not p.is_file():
        raise WorldError(f"{world.name} has no scenario {scenario!r} (no {p}); scenarios: {scenario_ids(world)}")
    doc = _scenario_yaml(p) or {}
    if not isinstance(doc, dict):
        raise WorldError(f"{p}: a scenario file is a mapping")
    if "scenario" in doc and "seed" in doc:
        raise WorldError(f"{p}: name the scenario either by its number ('scenario: 1') or, in older files, its seed")
    if "scenario" in doc:
        if not isinstance(doc["scenario"], int) or isinstance(doc["scenario"], bool) or doc["scenario"] < 1:
            raise WorldError(f"{p}: 'scenario' is the scenario's number, a whole number from 1")
    elif not isinstance(doc.get("seed"), str):
        raise WorldError(f"{p}: a scenario file names its number ('scenario: 1')")
    for key in ("world", "settings"):
        if key in doc:
            raise WorldError(f"{p}: a scenario may not change the world's {key!r} section")
    return doc


def scenario_key(doc: Mapping[str, Any]) -> str:
    """The seed table key of a scenario file: ``str(scenario)``, or an older file's ``seed``."""
    return str(doc["scenario"]) if "scenario" in doc else str(doc["seed"])


def _hooked_toolset(world: str, got: Any, base: ToolSet) -> ToolSet:
    """The agent's tools from a world's ``desktop.hooks.toolset`` (a list of tool dicts, or an object or a
 mapping with ``tools`` and ``sources``), with the user's tools and their sources kept from ``load_tools``."""
    tools = got.get("tools") if isinstance(got, Mapping) else getattr(got, "tools", got)
    sources = (got.get("sources") if isinstance(got, Mapping) else getattr(got, "sources", None)) or {}
    if not isinstance(tools, list) or not all(isinstance(t, Mapping) and isinstance(t.get("name"), str) for t in tools):
        raise WorldError(f"{world}: desktop.hooks.toolset must give a list of tools, each with a name")
    from tau2.worlds.tools import FORMAT, validate

    tools = validate({"format": FORMAT, "tools": [dict(t) for t in tools]}, f"{world}: desktop.hooks.toolset")
    names = [t["name"] for t in tools]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise WorldError(f"{world}: desktop.hooks.toolset gives tools twice: {dup}")
    user = {t["name"] for t in base.user}
    src = {str(f): list(ns) for f, ns in dict(sources).items()}
    for f, ns in base.sources.items():
        kept = [n for n in ns if n in user]
        if kept and f not in src:
            src[f] = kept
    return ToolSet(agent=copy.deepcopy(tools), user=list(base.user), sources=src)


def _import(world: World, ref: str) -> Any:
    """``module:attribute`` inside the world's package."""
    activate(world)
    mod_name, _, attr = ref.partition(":")
    module = importlib.import_module(f"{world.name}.{mod_name}" if mod_name else world.name)
    try:
        return getattr(module, attr)
    except AttributeError:
        raise WorldError(f"{world.name}: {ref!r} names nothing ({module.__name__} has no {attr!r})") from None


@dataclass(frozen=True)
class DesktopCall:
    """One call: a desktop-VM world, a scenario (None for world-level work such as task listing) and settings."""

    world: World
    scenario: Optional[str]
    settings: Mapping[str, Any]
    overrides: tuple[str, ...] = ()  # the settings overrides as given, for the record and a reload
    _cache: dict = field(default_factory=dict, repr=False, compare=False, hash=False)

    def __post_init__(self) -> None:
        if self.world.runtime != "desktop_vm":
            raise WorldError(f"{self.world.name} is not a desktop_vm world (runtime {self.world.runtime!r})")
        if not isinstance(self.world.section("desktop"), dict):
            raise WorldError(f"{self.world.name}: world.yaml has no 'desktop' section")
        unknown = set(self.world.section("desktop")) - set(DESKTOP_KEYS)
        if unknown:
            raise WorldError(f"{self.world.name}: unknown desktop keys {sorted(unknown)}; known: {sorted(DESKTOP_KEYS)}")

    # ------------------------------------------------------------------ identity
    @property
    def name(self) -> str:
        return self.world.name

    @property
    def root(self) -> Path:
        return self.world.root

    def path(self, *parts: str) -> Path:
        return self.world.path(*parts)

    @property
    def mode(self) -> str:
        return mode(self.settings)

    @property
    def audio_visual(self) -> bool:
        return bool(self.settings.get("audio_visual"))

    @property
    def label(self) -> str:
        return settings_label(self.world, self.settings)

    def setting(self, name: str) -> bool:
        """A boolean setting the harness acts on: off when the world does not offer it; ``video`` and
 ``screen_text`` are off in voice mode."""
        on = bool(self.settings.get(name, False))
        if name in ("video", "screen_text") and not self.audio_visual:
            return False
        return on

    # ------------------------------------------------------------------ config sections
    @property
    def scenario_doc(self) -> dict[str, Any]:
        """The call's scenario. With the world hook ``desktop.hooks.scenario_view`` it is the scenario as
 this call runs it (the hook's view under the call's settings); ``scenario_doc_raw`` is the file as written."""
        if self.scenario is None:
            return {}
        if "scenario_doc" not in self._cache:
            raw = _scenario_doc(self.world, self.scenario)
            self._cache["scenario_doc_raw"] = raw
            self._cache["scenario_doc"] = raw   # the hook lookup below reads the desktop section, which reads this
            self._cache["scenario_view"] = None
            hook = self.world_hook("scenario_view")
            if hook is not None:
                got = hook(copy.deepcopy(raw), dict(self.settings))
                doc, note = got if isinstance(got, tuple) else (got, None)
                if not isinstance(doc, dict):
                    raise WorldError(f"{self.name}: desktop.hooks.scenario_view returned {type(doc).__name__}, not a mapping")
                self._cache["scenario_doc"] = doc
                self._cache["scenario_view"] = dict(note or {})
        return self._cache["scenario_doc"]

    @property
    def scenario_doc_raw(self) -> dict[str, Any]:
        """The call's scenario file as written (before ``desktop.hooks.scenario_view``)."""
        self.scenario_doc  # noqa: B018 - fills the cache
        return self._cache.get("scenario_doc_raw") or {}

    @property
    def scenario_view(self) -> Optional[dict[str, Any]]:
        """The world's note on this call's view of its scenario (deployment.json ``scenario_view``), or None
 when the world has no ``desktop.hooks.scenario_view``."""
        if self.scenario is None:
            return None
        self.scenario_doc  # noqa: B018 - fills the cache
        return self._cache.get("scenario_view")

    def section(self, name: str, default: Any = None) -> Any:
        """A world.yaml section with the scenario's values for it merged in."""
        base = self.world.section(name)
        over = self.scenario_doc.get(name)
        # a scenario may also name its values under settings_overrides.<section> (ComputerUseWorld's
        # scenario format); a scenario without that key (ComputerUseWorld) reads exactly as before
        so = self.scenario_doc.get("settings_overrides")
        if isinstance(so, dict) and isinstance(so.get(name), dict):
            over = _deep_merge(over, so[name]) if isinstance(over, dict) else copy.deepcopy(so[name])
        if base is None and over is None:
            return copy.deepcopy(default)
        return _deep_merge(base, over) if over is not None else copy.deepcopy(base)

    @property
    def desktop(self) -> dict[str, Any]:
        return self.section("desktop", {})

    def desktop_value(self, key: str, default: Any = None) -> Any:
        return self.desktop.get(key, default)

    def desktop_path(self, key: str) -> Path:
        """``desktop.paths.<key>`` resolved against the world folder."""
        paths = self.desktop.get("paths") or {}
        if key not in paths:
            raise WorldError(f"{self.name}: world.yaml desktop.paths has no {key!r}")
        return self.path(str(paths[key]))

    # ------------------------------------------------------------------ seeds and scenarios
    @property
    def seed(self) -> str:
        if self.scenario is None:
            raise WorldError(f"{self.name}: this call names no scenario, so it has no seed")
        return scenario_key(self.scenario_doc)

    def seed_scenarios(self) -> dict[str, str]:
        """Seed id to the scenario folder under ``data/scenarios`` that holds its files."""
        out: dict[str, str] = {}
        for sid in scenario_ids(self.world):
            try:
                doc = _scenario_doc(self.world, sid)
            except WorldError:
                if sid == self.scenario:  # only the call's own scenario file must read
                    raise
                continue
            folder = doc.get("data", sid)
            have = out.setdefault(scenario_key(doc), folder)
            if have != folder:
                raise WorldError(f"{self.name}: seed {scenario_key(doc)!r} has data in two scenarios ({have}, {folder})")
        return out

    def seed_data_dir(self, seed: str) -> Path:
        folder = self.seed_scenarios().get(seed)
        if folder is None:
            raise WorldError(f"{self.name}: no scenario names seed {seed!r}")
        return self.desktop_path("scenario_data") / folder

    def scenario_of(self, task_id: str) -> Optional[str]:
        """The scenario a seeded task id runs: this call's when it uses that seed, else the seed's data scenario."""
        seed = task_id.rsplit("__", 1)[-1]
        if self.scenario is not None and self.seed == seed:
            return self.scenario
        return self.seed_scenarios().get(seed)

    # ------------------------------------------------------------------ prompts
    @property
    def prompts(self) -> Prompts:
        """``build_prompts`` for this call. A scenario with neither user_prompt values in its config file nor a
 prompt folder (a world whose user is scripted from its world files) is built without one."""
        if "prompts" not in self._cache:
            scen = self.scenario
            if scen is not None and "user_prompt" not in self.scenario_doc and not any(
                    self.path("prompts", f, "scenarios", scen).is_dir() for f in (self.mode, "shared")):
                scen = None
            view = self.scenario_doc if scen is not None and self.scenario_view is not None else None
            self._cache["prompts"] = build_prompts(self.world, scen, self.settings, scenario_doc=view)
        return self._cache["prompts"]

    def _source_of(self, suffix: str) -> Optional[Path]:
        p = self.prompts
        for src in (*p.sources, *getattr(p, "extra_sources", {})):  # extra_sources: the world and scenario files
            if src.replace(os.sep, "/").endswith("/" + suffix):
                return Path(src)
        return None

    def user_file(self, name: str, *, required: bool = True) -> Optional[tuple[str, Path]]:
        """A file of the user's side: the scenario's ``<name>`` when it has one, else the world's ``user/<name>``.
 Returns ``(text, path)``."""
        p = self.prompts
        if name in p.scenario_files:
            return p.scenario_files[name], self._source_of(f"scenarios/{self.scenario}/{name}")
        key = f"user/{name}"
        if key in p.world_files:
            return p.world_files[key], self._source_of(f"world/{key}")
        if required:
            raise WorldError(f"{self.name}: no prompt file {key} for mode {self.mode!r} (or scenarios/<id>/{name})")
        return None

    def agent_prompt(self) -> str:
        """The agent's system prompt: the harness instruction around the world's ``world_policy.md``, or the
 world's full prompt (``desktop.agent_prompt.template``) with its ``{perception}`` slot filled by
 ``agent/perception/<key>.md``, the key being the ``perception_settings`` that are on, joined with ``_``
 (``none`` when none is)."""
        p = self.prompts
        if p.agent_system is not None:
            return p.agent_system
        spec = self.desktop.get("agent_prompt") or {}
        template = spec.get("template")
        if not template or template not in p.world_files:
            raise WorldError(f"{self.name}: no agent prompt for mode {self.mode!r}: neither world/agent/world_policy.md "
                             f"nor desktop.agent_prompt.template ({template!r}) in prompts/{self.mode}/world")
        text = p.world_files[template].rstrip("\n")
        if "{perception}" in text:
            names = list(spec.get("perception_settings") or [])
            on = [n for n in names if (self.setting(n) if n in HARNESS_SETTINGS else bool(self.settings.get(n)))]
            key = "_".join(on) or "none"
            rel = f"agent/perception/{key}.md"
            if rel not in p.world_files:
                raise WorldError(f"{self.name}: the settings {self.label!r} need prompts/{self.mode}/world/{rel}, "
                                 "the agent's perception paragraph for this combination")
            text = text.replace("{perception}", p.world_files[rel].rstrip("\n"))
        if any(c in text for c in ("\u2014", "\u2013")):  # em dash, en dash (by code point: this file stays clean)
            raise WorldError(f"{self.name}: the agent prompt contains an em or en dash")
        return text

    # ------------------------------------------------------------------ tools
    @property
    def tools(self) -> ToolSet:
        """``load_tools`` for this call. In voice mode only the mode's own switches apply (the voice tools are the
 agent's only way to read the screen); ``desktop.tool_settings`` then switches tools by another setting, and a
 scenario's ``desktop.drop_tools`` leaves out the named tools in both modes."""
        if "tools" not in self._cache:
            settings = dict(self.settings)
            if not self.audio_visual:
                settings = {k: v for k, v in settings.items() if not isinstance(v, bool) or k == "audio_visual"}
            ts = load_tools(self.world, settings)
            compose = self.world_hook("toolset") if self.scenario is not None else None
            if compose is not None:  # the world composes the agent's tools per scenario (desktop.hooks)
                ts = _hooked_toolset(self.name, compose(copy.deepcopy(self.scenario_doc), settings), ts)
            follow = {k: [v] if isinstance(v, str) else list(v) for k, v in (self.desktop.get("tool_settings") or {}).items()}
            if follow and self.audio_visual:
                def keep(name: str) -> bool:
                    return name not in follow or all(self.setting(s) if s in HARNESS_SETTINGS else
                                                     bool(self.settings.get(s)) for s in follow[name])
                ts = ToolSet(agent=[t for t in ts.agent if keep(t["name"])], user=[t for t in ts.user if keep(t["name"])],
                             sources={f: [n for n in names if keep(n)] for f, names in ts.sources.items()})
            drop = set(self.desktop.get("drop_tools") or ())  # a scenario leaves out world tools it has no use for
            if drop:
                unknown = drop - {t["name"] for t in ts.agent + ts.user}
                if unknown:
                    raise WorldError(f"{self.name}: desktop.drop_tools names no tool of this call: {sorted(unknown)}")
                ts = ToolSet(agent=[t for t in ts.agent if t["name"] not in drop], user=[t for t in ts.user if t["name"] not in drop],
                             sources={f: [n for n in names if n not in drop] for f, names in ts.sources.items()})
            self._cache["tools"] = ts
        return self._cache["tools"]

    @property
    def perception_tools(self) -> frozenset[str]:
        return frozenset(t["name"] for t in self.tools.agent) & PERCEPTION_TOOLS

    @property
    def action_tools(self) -> frozenset[str]:
        names = frozenset(t["name"] for t in self.tools.agent)
        return names - PERCEPTION_TOOLS - HOST_TOOLS

    @property
    def host_tools(self) -> frozenset[str]:
        return frozenset(t["name"] for t in self.tools.agent) & HOST_TOOLS

    def frames(self) -> dict[str, Any]:
        """The agent's frame values: ``desktop.frames``, with ``frames_with_perception`` while a perception tool is on."""
        base = dict(self.desktop.get("frames") or {})
        if self.perception_tools and self.desktop.get("frames_with_perception"):
            base.update(self.desktop["frames_with_perception"])
        missing = [k for k in ("long_side", "jpeg_quality", "media_resolution") if k not in base]
        if missing:
            raise WorldError(f"{self.name}: desktop.frames lacks {missing}")
        return base

    # ------------------------------------------------------------------ the world's own VM-side ops
    def app_ops(self) -> Optional["WorldOps"]:
        """The world's own VM-side ops (``desktop.app_ops``: its op table and the package uploaded to the VM), or None
 when the world runs the calc runtime's calc_ops (ComputerUseWorld). Loaded and checked once per call."""
        spec = self.desktop.get("app_ops")
        if not spec:
            return None
        if "app_ops" not in self._cache:
            from tau2.desktop.app_ops import load_world_ops

            ops = load_world_ops(self.root, spec)
            if ops.auth_wanted:  # the call's own secret goes with every request (desktop.app_ops.auth)
                import secrets

                ops = ops.with_auth(secrets.token_urlsafe(24))
            added = self.world_hook("tool_args") if self.scenario is not None else None
            if added is not None:  # arguments the harness adds per scenario (desktop.hooks.tool_args)
                ops = ops.with_added_args(added(copy.deepcopy(self.scenario_doc)))
            apps = self.scenario_doc.get("apps") if self.scenario is not None else None
            if apps is not None:  # the scenario's apps: the state probe snapshots each (slice 5)
                ops = ops.with_scenario_apps(apps)
            if self.scenario is not None and self.world_hook("toolset") is not None:
                # the lane admits the scenario's own tools only 
                ops = ops.with_agent_tools([t["name"] for t in self.tools.agent])
            self._cache["app_ops"] = ops
        return self._cache["app_ops"]

    def world_hook(self, name: str) -> Any:
        """``desktop.hooks.<name>`` ('module:function' in the world package), or None when the world has none.
 The hooks are ``WORLD_HOOKS``; a scenario-less call (world-level work) never calls them."""
        hooks = self.desktop.get("hooks") or {}
        if not isinstance(hooks, Mapping) or set(hooks) - set(WORLD_HOOKS):
            raise WorldError(f"{self.name}: desktop.hooks must map {sorted(WORLD_HOOKS)} to 'module:function', got {hooks!r}")
        ref = hooks.get(name)
        return _import(self.world, str(ref)) if ref else None

    def desktop_audio_spec(self) -> "DesktopAudioSpec":
        """``desktop.desktop_audio`` (with the scenario's override) as a checked spec; off when absent."""
        from tau2.desktop.desktop_audio import DesktopAudioSpec

        try:
            return DesktopAudioSpec.from_mapping(self.desktop.get("desktop_audio"))
        except ValueError as e:
            raise WorldError(f"{self.name}: {e}") from None

    def desktop_audio_hook(self) -> Any:
        """the world's desktop sound start function (``desktop.desktop_audio.start``), or None."""
        spec = self.desktop_audio_spec()
        return _import(self.world, spec.start) if spec.start else None

    def scenario_task_hook(self, name: str) -> Any:
        """``desktop.scenario_tasks.<name>`` ('module:function' in the world package), or None when the world
 has none (slices 6, 7 and 9; ``SCENARIO_TASK_HOOKS``)."""
        spec = self.desktop.get("scenario_tasks") or {}
        if not isinstance(spec, Mapping) or set(spec) - set(SCENARIO_TASK_HOOKS):
            raise WorldError(f"{self.name}: desktop.scenario_tasks must map {sorted(SCENARIO_TASK_HOOKS)} to "
                             f"'module:function', got {spec!r}")
        ref = spec.get(name)
        return _import(self.world, str(ref)) if ref else None

    # ------------------------------------------------------------------ hooks into the world's code
    def hook(self, name: str, *, required: bool = False) -> Any:
        """``desktop.user.<name>`` ('module:function' in the world package), or None when the world has none."""
        ref = (self.desktop.get("user") or {}).get(name)
        if not ref:
            if required:
                raise WorldError(f"{self.name}: world.yaml desktop.user.{name} is not set")
            return None
        return _import(self.world, str(ref))

    # ------------------------------------------------------------------ records
    def experiment_dir(self, call_name: str) -> Path:
        if self.scenario is None:
            raise WorldError("a record needs a scenario")
        return experiment_dir(self.world, self.scenario, self.settings, call_name)

    def record_dir(self, call_name: str) -> Path:
        return self.experiment_dir(call_name) / "record"

    def settings_of_arm(self, arm: str) -> dict[str, Any]:
        """The settings an old arm letter stood for (``desktop.legacy_arms``), for records made before settings."""
        legacy = self.desktop.get("legacy_arms") or {}
        if arm not in legacy:
            raise WorldError(f"{self.name}: arm {arm!r} is not in desktop.legacy_arms {sorted(legacy)}")
        return resolve_settings(self.world, dict(legacy[arm]))

    def provenance(self) -> dict[str, Any]:
        """What reproduces this call (the record keeps it): world folder, scenario and settings overrides."""
        return {"world": str(self.root), "world_name": self.name, "scenario": self.scenario,
                "settings_overrides": list(self.overrides), "settings": dict(self.settings), "settings_label": self.label,
                "world_yaml_sha256": hashlib.sha256(self.path("config", "world.yaml").read_bytes()).hexdigest()}


def world_of_path(path: Union[str, os.PathLike]) -> Optional[World]:
    """The world a file or folder lies in (the nearest parent with ``config/world.yaml``), or None. A record
 under ``<world>/experiments`` finds its world this way, wherever the world folder sits."""
    from tau2.worlds import load_world

    p = Path(path).resolve()
    for q in (p, *p.parents):
        if (q / "config" / "world.yaml").is_file():
            return load_world(q)
    return None


def open_call(world: Union[str, os.PathLike, World], scenario: Optional[str] = None,
              settings: Optional[Union[Mapping[str, Any], Iterable[str]]] = None) -> DesktopCall:
    """A call of ``world`` (a name under the worlds folder, a path, or a loaded ``World``)."""
    w = world if isinstance(world, World) else find_world(world)
    if isinstance(settings, Mapping):
        overrides = tuple(f"{k}={v}" for k, v in settings.items())
    else:
        overrides = tuple(settings or ())
    resolved = resolve_settings(w, list(overrides))
    call = DesktopCall(world=w, scenario=scenario, settings=resolved, overrides=overrides)
    if scenario is not None:
        call.scenario_doc  # noqa: B018 - fail early on an unknown scenario
    return call


_ACTIVE: Optional[DesktopCall] = None


def activate_call(call: Optional[DesktopCall]) -> Optional[DesktopCall]:
    """Make ``call`` the process's call (and its children's, through ``$DWO_DESKTOP_CALL``); None clears it.
 Returns the previous one."""
    global _ACTIVE
    prev, _ACTIVE = _ACTIVE, call
    if call is None:
        os.environ.pop(CALL_ENV, None)
    else:
        os.environ[CALL_ENV] = json.dumps({"world": str(call.root), "scenario": call.scenario,
                                           "settings": list(call.overrides)})
    return prev


def deactivate_call() -> None:
    activate_call(None)


def active_call(required: bool = True) -> Optional[DesktopCall]:
    """The process's call: the activated one, else the one ``$DWO_DESKTOP_CALL`` names."""
    global _ACTIVE
    if _ACTIVE is None and os.environ.get(CALL_ENV):
        spec = json.loads(os.environ[CALL_ENV])
        _ACTIVE = open_call(spec["world"], spec.get("scenario"), spec.get("settings") or ())
    if _ACTIVE is None and required:
        raise WorldError("no desktop-VM world is active: run with --world <name or path> "
                         "(tau2.desktop.activate_call in code)")
    return _ACTIVE


def call_from_provenance(prov: Mapping[str, Any]) -> DesktopCall:
    """The call a record's provenance names (``DesktopCall.provenance``)."""
    return open_call(prov["world"], prov.get("scenario"), prov.get("settings_overrides") or ())
