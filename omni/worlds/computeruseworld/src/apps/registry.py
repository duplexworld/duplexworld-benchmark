# ComputerUseWorld app registry: load config/apps.yaml and compose a scenario's agent tool set
"""The app registry and the agent's tool set for a scenario.

In plain words: each app (Calc, Chrome, Shotcut,...) brings its own small set of tools, the way a real assistant
plugs in one MCP server per app. A scenario names its apps; its agent gets the world's tools (``focus_window``,
``cancel_pending``, ``zoom`` when that setting is on, ``open_file`` when an office app shares the desk with another
app) plus every tool of each of its apps, and nothing else.

 from computeruseworld.apps import registry
 apps = registry.load_apps # id: App, from config/apps.yaml
 ts = registry.compose_toolset(["calc", "thunderbird"])
 ts.tools, ts.count, ts.sources, ts.warnings # the tools in duplexworld-tools/1, in order
 registry.scenario_toolset(scenario_doc) # the same, from a scenario's apps
 registry.tool_op("calc_write_range") # "calc.write_range": the VM op a tool runs
 registry.window_aliases # the names focus_window accepts per window

Rules (CONTRACT.md section 6): every tools file passes the harness's validator (``tau2.worlds.tools.validate``); an
app's tools are named ``<app>_<verb>``; names are unique across the set; a set above 20 tools warns and above 24 is
refused; an app has 5 to 8 action tools (Calc up to 10) plus one read-only <app>_properties tool, a warning otherwise.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union

import yaml

WORLD_ROOT = Path(__file__).resolve().parents[2]
APPS_FORMAT = "cuw-apps/1"
APP_IDS = ("calc", "writer", "impress", "thunderbird", "chrome", "vscode", "os", "code", "shotcut", "audacity",
           "gimp", "vlc", "handbrake")
FAMILIES = ("professional", "ide", "studio")
APP_KEYS = ("family", "product", "version", "control", "owner", "backend", "tools", "windows", "launch", "survey")
APP_OPTIONAL = ("startup_titles", "opens", "also_in")   # also_in: further families the app serves (Chrome in ide) # startup_titles: splash titles that are not the app's window yet;
                                             # opens: file extensions open_file hands to this app (its launch command)
WINDOW_KEYS = ("name", "aliases", "title_match", "wm_class")
WINDOW_OPTIONAL = ("main_role",)             # WM_WINDOW_ROLE of the app's main window, when it has other windows
WORLD_TOOL_OPS = {"focus_window": "desktop.focus_window",   # world tools the VM dispatcher runs
                  "open_file": "desktop.open_file",
                  "explore_files": "desktop.explore_files"}   # the read-only shell (every scenario)
HOST_TOOLS = frozenset({"cancel_pending", "zoom"})           # world tools the harness runs on the host
MODES = ("audio_visual", "voice")
_MODULE = re.compile(r"^[a-z][a-z0-9_]*$")

PathLike = Union[str, Path]


class RegistryError(ValueError):
    """config/apps.yaml, a tools file or a tool set breaks a rule."""


@dataclass(frozen=True)
class Window:
    name: str
    aliases: tuple[str, ...]
    title_match: tuple[str, ...]
    wm_class: tuple[str, ...]
    main_role: tuple[str, ...] = ()


@dataclass(frozen=True)
class App:
    id: str
    family: str
    product: str
    version: str                    # on image (docs/VM.md)
    control: str
    owner: str
    backend: str
    tools: str                      # the tools file, relative to the world folder
    windows: tuple[Window, ...]
    launch: dict[str, str]
    survey: str
    startup_titles: tuple[str, ...] = ()
    opens: tuple[str, ...] = ()        # lowercase extensions without the dot
    also_in: tuple[str, ...] = ()      # further families (apps.yaml also_in): Chrome serves ide scenarios too

    def families(self) -> tuple[str, ...]:
        """Every family the app belongs to: its own first, then also_in."""
        return (self.family,) + tuple(f for f in self.also_in if f != self.family)

    def tools_path(self, root: PathLike = WORLD_ROOT) -> Path:
        return Path(root) / self.tools


@dataclass
class ToolSet:
    """A scenario's agent tools, in the order the agent gets them (world tools first, then each app's)."""

    apps: tuple[str, ...]
    tools: list[dict]
    sources: dict[str, list[str]] = field(default_factory=dict)   # file (relative): the tool names it gave
    missing: list[str] = field(default_factory=list)              # apps whose tools file does not exist yet
    warnings: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)              # app tools the scenario leaves out (drop_tools)

    @property
    def count(self) -> int:
        return len(self.tools)

    @property
    def names(self) -> list[str]:
        return [t["name"] for t in self.tools]

    @property
    def complete(self) -> bool:
        return not self.missing


# == config files
def _yaml(path: Path) -> Any:
    if not path.is_file():
        raise RegistryError(f"{path} is missing")
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise RegistryError(f"{path}: not valid YAML: {e}") from e


def load_world_config(root: PathLike = WORLD_ROOT) -> dict:
    cfg = _yaml(Path(root) / "config" / "world.yaml")
    if not isinstance(cfg, dict):
        raise RegistryError(f"{root}/config/world.yaml is not a mapping")
    return cfg


def tool_limits(root: PathLike = WORLD_ROOT) -> dict:
    """world.yaml defaults.tools, with the contract's values where it is silent."""
    t = ((load_world_config(root).get("defaults") or {}).get("tools")) or {}
    return {"per_app": tuple(t.get("per_app", (5, 8))), "per_app_max": dict(t.get("per_app_max", {"calc": 10})),
            "warn_above": int(t.get("scenario_warn_above", 20)),
            "refuse_above": (None if t.get("scenario_refuse_above", 24) is None else int(t["scenario_refuse_above"]))}  # null: no limit


def world_tool_rules(root: PathLike = WORLD_ROOT) -> dict[str, dict]:
    """world.yaml ``defaults.tools.world_tool_rules``: tool name: when a scenario's agent gets that world tool
 (``apps_any``: one of these apps is in the scenario; ``min_apps``: the scenario has at least this many apps).
 A world tool without a rule goes to every scenario."""
    rules = ((load_world_config(root).get("defaults") or {}).get("tools") or {}).get("world_tool_rules") or {}
    if not isinstance(rules, dict):
        raise RegistryError("world.yaml defaults.tools.world_tool_rules must be a mapping of tool name: rule")
    out = {}
    for name, r in rules.items():
        if not isinstance(r, dict) or not set(r) <= {"apps_any", "min_apps"}:
            raise RegistryError(f"world.yaml defaults.tools.world_tool_rules.{name}: keys apps_any and min_apps only")
        out[str(name)] = {"apps_any": tuple(r.get("apps_any") or ()), "min_apps": int(r.get("min_apps", 1))}
    return out


def drop_tools_allowed(root: PathLike = WORLD_ROOT) -> bool:
    """world.yaml ``defaults.tools.drop_tools_allowed``: whether a scenario may leave out some of its apps' tools
 (``drop_tools``). False until the maintainers decides that a smaller set is not a hint."""
    return bool(((load_world_config(root).get("defaults") or {}).get("tools") or {}).get("drop_tools_allowed", False))


def world_tool_applies(name: str, apps: Iterable[str], rules: Mapping[str, Mapping[str, Any]]) -> bool:
    """Whether a scenario of ``apps`` gets the world tool ``name`` (``world_tool_rules``)."""
    r = rules.get(name)
    if r is None:
        return True
    apps = list(apps)
    if r.get("apps_any") and not set(apps) & set(r["apps_any"]):
        return False
    return len(apps) >= int(r.get("min_apps", 1))


def _str_list(v: Any, where: str) -> tuple[str, ...]:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise RegistryError(f"{where} must be a list of texts")
    return tuple(v)


def load_apps(root: PathLike = WORLD_ROOT) -> dict[str, App]:
    """Every app of config/apps.yaml, checked: the twelve ids, the keys, the families of world.yaml."""
    root = Path(root)
    path = root / "config" / "apps.yaml"
    doc = _yaml(path)
    if not isinstance(doc, dict) or doc.get("format") != APPS_FORMAT or not isinstance(doc.get("apps"), dict):
        raise RegistryError(f"{path}: not a {APPS_FORMAT} file (format and an apps mapping)")
    raw = doc["apps"]
    if set(raw) != set(APP_IDS):
        raise RegistryError(f"{path}: the apps must be exactly {list(APP_IDS)}; missing "
                            f"{sorted(set(APP_IDS) - set(raw))}, unknown {sorted(set(raw) - set(APP_IDS))}")
    apps: dict[str, App] = {}
    for app_id, a in raw.items():
        where = f"{path}: {app_id}"
        if not isinstance(a, dict) or not set(APP_KEYS) <= set(a) <= set(APP_KEYS + APP_OPTIONAL):
            got = sorted(a) if isinstance(a, dict) else a
            raise RegistryError(f"{where}: keys must be {list(APP_KEYS)} (optional {list(APP_OPTIONAL)}), got {got}")
        if a["family"] not in FAMILIES:
            raise RegistryError(f"{where}: family {a['family']!r} is not one of {FAMILIES}")
        if not isinstance(a["backend"], str) or not _MODULE.match(a["backend"]):
            raise RegistryError(f"{where}: backend must be a module name in src/vm/app_ops")
        want = f"tools/apps/{app_id}/agent/tools.json"
        if a["tools"] != want:
            raise RegistryError(f"{where}: tools must be {want}")
        for k in ("product", "version", "control", "owner", "survey"):
            if not isinstance(a[k], str) or not a[k].strip():
                raise RegistryError(f"{where}: {k} must be a non-empty text")
        if not isinstance(a["windows"], list) or not a["windows"]:
            raise RegistryError(f"{where}: windows must be a non-empty list")
        windows = []
        for i, w in enumerate(a["windows"]):
            if not isinstance(w, dict) or not set(WINDOW_KEYS) <= set(w) <= set(WINDOW_KEYS + WINDOW_OPTIONAL):
                raise RegistryError(f"{where}: windows[{i}] keys must be {list(WINDOW_KEYS)} (optional "
                                    f"{list(WINDOW_OPTIONAL)})")
            if not isinstance(w["name"], str) or not w["name"]:
                raise RegistryError(f"{where}: windows[{i}].name must be a text")
            win = Window(w["name"], _str_list(w["aliases"], f"{where}: windows[{i}].aliases"),
                         _str_list(w["title_match"], f"{where}: windows[{i}].title_match"),
                         _str_list(w["wm_class"], f"{where}: windows[{i}].wm_class"),
                         _str_list(w.get("main_role", []), f"{where}: windows[{i}].main_role"))
            if not win.aliases or not (win.title_match or win.wm_class):
                raise RegistryError(f"{where}: windows[{i}] needs an alias and a title match or a WM_CLASS")
            windows.append(win)
        names = [w.name for w in windows]
        launch = a["launch"]
        if not isinstance(launch, dict) or set(launch) != set(names) or not all(
                isinstance(v, str) and v.strip() for v in launch.values()):
            raise RegistryError(f"{where}: launch must give one command per window {names}")
        opens = tuple(x.lower().lstrip(".") for x in _str_list(a.get("opens", []), f"{where}: opens"))
        if opens and len(windows) != 1:
            raise RegistryError(f"{where}: opens needs exactly one window (its launch command opens the file)")
        also = _str_list(a.get("also_in", []), f"{where}: also_in")
        if any(f not in FAMILIES for f in also):
            raise RegistryError(f"{where}: also_in {list(also)} must name families of {FAMILIES}")
        apps[app_id] = App(app_id, a["family"], a["product"], a["version"], a["control"], a["owner"], a["backend"],
                           a["tools"], tuple(windows), dict(launch), a["survey"],
                           _str_list(a.get("startup_titles", []), f"{where}: startup_titles"), opens, also)
    fams = (load_world_config(root).get("families")) or {}
    for fam in FAMILIES:
        listed = (fams.get(fam) or {}).get("apps")
        actual = [k for k, v in apps.items() if fam in v.families()]
        if listed is None or sorted(listed) != sorted(actual):
            raise RegistryError(f"world.yaml families.{fam}.apps {listed} disagree with apps.yaml {actual}")
    exts = [x for app in apps.values() for x in app.opens]
    twice = sorted({x for x in exts if exts.count(x) > 1})
    if twice:
        raise RegistryError(f"{path}: extensions opened by two apps {twice}")
    aliases = [al.lower() for app in apps.values() for w in app.windows for al in w.aliases]
    dup = sorted({x for x in aliases if aliases.count(x) > 1})
    if dup:
        raise RegistryError(f"{path}: window aliases used twice {dup}")
    return apps


# == tools files
def _harness_validate(obj: Any, where: str) -> list[dict]:
    try:
        from tau2.worlds.tools import validate
    except ImportError as e:  # the harness is not importable: the check cannot be skipped
        raise RegistryError(f"the harness's tau2.worlds.tools validator is not importable ({e}); run with the "
                            f"harness on the path") from e
    from tau2.worlds.world import WorldError

    try:
        return validate(obj, where)
    except WorldError as e:
        raise RegistryError(str(e)) from e


def _rel(path: Path, root: PathLike) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except ValueError:
        return str(path)


def load_tool_file(path: PathLike, root: PathLike = WORLD_ROOT, app: Optional[str] = None) -> list[dict]:
    """The tools of one file, checked by the harness's validator, the naming rule and house style."""
    return read_tools(path, root, app)[0]


def _schema_style():
    try:
        from ..scenario.schema import style_problems  # the world package (activated by the harness)
    except ImportError:  # imported as a plain module (scripts put src on the path)
        from scenario.schema import style_problems  # type: ignore
    return style_problems


def check_tools(tools: list[dict], where: str, app: Optional[str] = None) -> list[str]:
    """Rule problems that refuse the file (raised) and style notes (returned as warnings)."""
    warnings: list[str] = []
    style = _schema_style()
    for t in tools:
        if app is not None and not t["name"].startswith(app + "_"):
            raise RegistryError(f"{where}: tool {t['name']!r} must be named {app}_<verb>")
        texts = [t["description"]] + [p.get("description", "") for p in t["parameters"]["properties"].values()]
        for text in texts:
            for prob in style(text):
                raise RegistryError(f"{where}: {t['name']}: {prob}")
        if t["background"] and "in the background" not in t["description"]:
            warnings.append(f"{where}: {t['name']} is background but its description does not say it runs in the "
                            f"background and that the result arrives later (SheetsWorld's wording)")
        for pname, p in t["parameters"]["properties"].items():
            if not str(p.get("description", "")).strip():
                warnings.append(f"{where}: {t['name']}.{pname} has no description")
    return warnings


def read_tools(path: PathLike, root: PathLike = WORLD_ROOT, app: Optional[str] = None) -> tuple[list[dict], list[str]]:
    """A tools file's tools and its warnings, every rule checked."""
    path = Path(path)
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise RegistryError(f"{path} is missing") from e
    except ValueError as e:
        raise RegistryError(f"{path}: not valid JSON: {e}") from e
    where = _rel(path, root)
    tools = _harness_validate(obj, where)
    return tools, check_tools(tools, where, app)


def app_tools(app_id: str, root: PathLike = WORLD_ROOT) -> Optional[list[dict]]:
    """The app's agent tools, or None when its tools file does not exist yet."""
    apps = load_apps(root)
    if app_id not in apps:
        raise RegistryError(f"unknown app {app_id!r}; apps: {list(APP_IDS)}")
    path = apps[app_id].tools_path(root)
    if not path.is_file():
        return None
    return read_tools(path, root, app_id)[0]


def app_count_warnings(app_id: str, n: int, root: PathLike = WORLD_ROOT) -> list[str]:
    lim = tool_limits(root)
    lo, hi = lim["per_app"]
    hi = lim["per_app_max"].get(app_id, hi)
    if n < lo or n > hi:
        return [f"{app_id} has {n} tools; the contract asks for {lo} to {hi}"]
    return []


# == world tools and a scenario's tool set
def default_settings(root: PathLike = WORLD_ROOT) -> dict:
    s = load_world_config(root).get("settings")
    if not isinstance(s, dict) or not isinstance(s.get("audio_visual"), bool):
        raise RegistryError("world.yaml settings must have a true or false audio_visual")
    return dict(s)


def max_settings(root: PathLike = WORLD_ROOT) -> dict:
    """The default settings with every boolean setting that switches a world tool turned on (zoom): the most tools
 an agent of this world can get, which is what a scenario's tool count reports."""
    s = default_settings(root)
    names = set()
    for f in world_tool_files(s, root):
        try:
            names.update(t["name"] for t in json.loads(f.read_text(encoding="utf-8")).get("tools", []))
        except (OSError, ValueError, AttributeError):
            continue
    for k, v in list(s.items()):
        if isinstance(v, bool) and k in names:
            s[k] = True
    return s


def _harness_root() -> Optional[Path]:
    try:
        from tau2.worlds.world import HARNESS_ROOT
    except ImportError:
        return None
    return Path(HARNESS_ROOT)


def world_tool_files(settings: Optional[Mapping[str, Any]] = None, root: PathLike = WORLD_ROOT) -> list[Path]:
    """The agent tools files every call of the world gets, harness first, as tau2.worlds.load_tools reads them."""
    settings = dict(settings) if settings is not None else default_settings(root)
    mode = "audio_visual" if settings.get("audio_visual") else "voice"
    bases = [b for b in (_harness_root(), Path(root)) if b is not None]
    out = []
    for base in bases:
        for folder in ("shared", mode):
            f = base / "tools" / folder / "agent" / "tools.json"
            if f.is_file():
                out.append(f)
    return out


def world_tools(settings: Optional[Mapping[str, Any]] = None, root: PathLike = WORLD_ROOT
                ) -> tuple[list[dict], dict[str, list[str]], list[str]]:
    """The world's agent tools for these settings (a boolean setting named like a tool and false drops it)."""
    settings = dict(settings) if settings is not None else default_settings(root)
    tools, sources, warnings = [], {}, []
    for f in world_tool_files(settings, root):
        got, warn = read_tools(f, root)
        kept = [t for t in got if not (isinstance(settings.get(t["name"]), bool) and not settings[t["name"]])]
        tools.extend(kept)
        sources[_rel(f, root)] = [t["name"] for t in kept]
        warnings.extend(warn)
    return tools, sources, warnings


def compose_toolset(apps: Iterable[str], settings: Optional[Mapping[str, Any]] = None,
                    root: PathLike = WORLD_ROOT, allow_missing: bool = False,
                    drop: Iterable[str] = ()) -> ToolSet:
    """The agent's tools for a scenario of ``apps``: world tools plus each app's tools, in that order.

 Refuses an unknown app, apps of two families, a name given twice and a set above the refuse limit (24). With
 ``allow_missing`` an app without a tools file yet is listed in ``missing`` instead of refused. ``drop``: app
 tools left out (a scenario's ``drop_tools``); each must be a tool of one of the apps, never a world tool, and
 the limits count what is left."""
    apps = list(apps)
    known = load_apps(root)
    if not apps:
        raise RegistryError("a scenario names at least one app")
    unknown = [a for a in apps if a not in known]
    if unknown:
        raise RegistryError(f"unknown apps {unknown}; apps: {list(APP_IDS)}")
    if len(set(apps)) != len(apps):
        raise RegistryError(f"an app is named twice in {apps}")
    common = set(known[apps[0]].families())
    for a in apps[1:]:
        common &= set(known[a].families())
    if not common:
        fams = sorted({known[a].family for a in apps})
        raise RegistryError(f"apps {apps} mix the families {fams}; a scenario stays in one family")
    tools, sources, warnings = world_tools(settings, root)
    rules = world_tool_rules(root)
    dropped = {t["name"] for t in tools if not world_tool_applies(t["name"], apps, rules)}
    if dropped:
        tools = [t for t in tools if t["name"] not in dropped]
        sources = {f: [n for n in ns if n not in dropped] for f, ns in sources.items()}
    missing: list[str] = []
    for a in apps:
        path = known[a].tools_path(root)
        if not path.is_file():
            if not allow_missing:
                raise RegistryError(f"{a} has no tools file yet ({known[a].tools}, owner {known[a].owner})")
            missing.append(a)
            warnings.append(f"{a}: no tools file yet ({known[a].tools}, owner {known[a].owner}); the count is "
                            f"incomplete")
            continue
        got, warn = read_tools(path, root, a)
        tools.extend(got)
        sources[known[a].tools] = [t["name"] for t in got]
        warnings.extend(warn)
        warnings.extend(app_count_warnings(a, len(got), root))
    drop = list(drop or ())
    if drop:
        app_names = {n for f, ns in sources.items() if f not in _world_files(sources) for n in ns}
        bad = [n for n in drop if n not in app_names]
        if bad:
            raise RegistryError(f"drop_tools {bad}: not tools of the apps {apps} (world tools are never dropped)")
        tools = [t for t in tools if t["name"] not in drop]
        sources = {f: [n for n in ns if n not in drop] for f, ns in sources.items()}
    names = [t["name"] for t in tools]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        where = {n: [f for f, ns in sources.items() if n in ns] for n in dup}
        raise RegistryError(f"tools named twice: {where}")
    lim = tool_limits(root)
    if lim["refuse_above"] is not None and len(tools) > lim["refuse_above"]:
        raise RegistryError(f"apps {apps} give {len(tools)} tools, above {lim['refuse_above']}: refused "
                            f"(per file: { {f: len(ns) for f, ns in sources.items()} })")
    if len(tools) > lim["warn_above"]:
        warnings.append(f"apps {apps} give {len(tools)} tools, above the aim of {lim['warn_above']}")
    return ToolSet(apps=tuple(apps), tools=tools, sources=sources, missing=missing, warnings=warnings,
                   dropped=drop)


def _world_files(sources: Mapping[str, list[str]]) -> set[str]:
    """The world tools files among a tool set's sources (the rest are the apps' tools files)."""
    return {f for f in sources if "/apps/" not in f.replace("\\", "/")}


def scenario_toolset(scenario: Mapping[str, Any], settings: Optional[Mapping[str, Any]] = None,
                     root: PathLike = WORLD_ROOT, allow_missing: bool = False) -> ToolSet:
    """A scenario's agent tools, from its ``apps``, less its ``drop_tools`` (refused unless world.yaml allows it)."""
    apps = scenario.get("apps") if isinstance(scenario, Mapping) else None
    if not isinstance(apps, list):
        raise RegistryError("the scenario has no apps list")
    drop = scenario.get("drop_tools") or ()
    if drop and not drop_tools_allowed(root):
        raise RegistryError("the scenario has drop_tools, and world.yaml defaults.tools.drop_tools_allowed is false "
                            "(the project's decision)")
    return compose_toolset(apps, settings, root, allow_missing, drop)


# == tools to VM ops, windows
def tool_op(name: str, root: PathLike = WORLD_ROOT) -> Optional[str]:
    """The VM op a tool runs (``calc_write_range`` -> ``calc.write_range``); None for a host tool."""
    if name in HOST_TOOLS:
        return None
    if name in WORLD_TOOL_OPS:
        return WORLD_TOOL_OPS[name]
    for app in sorted(APP_IDS, key=len, reverse=True):
        if name.startswith(app + "_") and len(name) > len(app) + 1:
            return f"{app}.{name[len(app) + 1:]}"
    raise RegistryError(f"tool {name!r} belongs to no app (names are <app>_<verb>)")


def window_aliases(apps: Optional[Iterable[str]] = None, root: PathLike = WORLD_ROOT) -> dict[str, dict]:
    """alias: {title_match, wm_class[, main_role][, startup_titles]}: what the bridge passes to
 desktop.focus_window as ``aliases`` (main_role picks the app's main window among several; startup_titles are
 splash windows that are not the app yet)."""
    known = load_apps(root)
    wanted = list(apps) if apps is not None else list(known)
    out: dict[str, dict] = {}
    for a in wanted:
        for w in known[a].windows:
            for al in w.aliases:
                spec: dict[str, Any] = {"title_match": list(w.title_match), "wm_class": list(w.wm_class)}
                if w.main_role:
                    spec["main_role"] = list(w.main_role)
                if known[a].startup_titles:
                    spec["startup_titles"] = list(known[a].startup_titles)
                out[al] = spec
    return out


def open_file_launch(apps: Iterable[str], root: PathLike = WORLD_ROOT) -> dict[str, str]:
    """extension: the launch command (``{path}`` in it) of the scenario's app that opens it: what the bridge passes
 to desktop.open_file as ``launch``, so a file opens in an app of the scenario and never in another family's."""
    known = load_apps(root)
    out: dict[str, str] = {}
    for a in apps:
        app = known[a]
        for ext in app.opens:
            out[ext] = app.launch[app.windows[0].name]
    return out


def bridge_args(scenario: Mapping[str, Any], root: PathLike = WORLD_ROOT) -> dict[str, dict]:
    """The harness's ``desktop.hooks.tool_args`` (HARNESS_BRIDGE.md section 3): arguments it adds to an op's VM
 requests, never shown to the agent. ``focus_window`` gets the window aliases of the scenario's apps;
 ``open_file``, when the scenario's agent has it, gets the launch command per file extension of its apps."""
    apps = scenario.get("apps") if isinstance(scenario, Mapping) else None
    if not isinstance(apps, list):
        raise RegistryError("the scenario has no apps list")
    out: dict[str, dict] = {"focus_window": {"aliases": window_aliases(apps, root)}}
    launch = open_file_launch(apps, root)
    if launch and world_tool_applies("open_file", apps, world_tool_rules(root)):
        out["open_file"] = {"launch": launch}
    if "code" in apps:  # the coding tools' limits (world.yaml ide:), a hidden argument of each code tool
        limits = ide_limits(root)
        for name in CODE_TOOLS:
            out[name] = {"limits": dict(limits)}
    return out


CODE_TOOLS = ("code_read_file", "code_write_file", "code_edit_file", "code_search", "code_list_files", "code_run",
              "code_job")


def ide_limits(root: PathLike = WORLD_ROOT) -> dict:
    """world.yaml ``ide:``: the coding tools' output caps and time limits (positive numbers only)."""
    raw = load_world_config(root).get("ide") or {}
    if not isinstance(raw, dict) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                                            for v in raw.values()):
        raise RegistryError("world.yaml ide: must map each limit to a positive number")
    return dict(raw)


def check_op_table(table: Mapping[str, Any], root: PathLike = WORLD_ROOT) -> list[str]:
    """Problems between the exported op table and the tools files: a tool without its op, an argument a tool
 sends that the op does not take, an op argument no tool sends, an app without locate or snapshot."""
    ops = {r["name"]: r for r in table.get("ops", [])}
    problems: list[str] = []
    known = load_apps(root)
    files: list[tuple[str, Optional[str], Path]] = [(_rel(f, root), None, f) for f in world_tool_files(None, root)]
    files += [(a.tools, a.id, a.tools_path(root)) for a in known.values() if a.tools_path(root).is_file()]
    for rel, app, path in files:
        try:
            tools, _ = read_tools(path, root, app)
        except RegistryError as e:
            problems.append(str(e))
            continue
        for t in tools:
            name = t["name"]
            try:
                op_name = tool_op(name, root)
            except RegistryError as e:
                problems.append(f"{rel}: {e}")
                continue
            if op_name is None:
                continue
            row = ops.get(op_name)
            if row is None:
                problems.append(f"{rel}: tool {name} has no VM op {op_name}")
                continue
            if row.get("internal"):
                problems.append(f"{rel}: tool {name} runs {op_name}, which is internal")
            props = set(t["parameters"]["properties"])
            req = set(t["parameters"]["required"])
            takes = set(row.get("args", [])) | set(row.get("optional", []))
            extra = sorted(props - takes)
            if extra:
                problems.append(f"{rel}: tool {name} sends {extra}, which {op_name} does not take")
            needs = sorted(set(row.get("args", [])) - req)
            if needs:
                problems.append(f"{rel}: {op_name} requires {needs}, which tool {name} does not require")
    for app in known:
        if any(r["app"] == app for r in ops.values()):
            for verb in ("locate", "snapshot"):
                if f"{app}.{verb}" not in ops:
                    problems.append(f"{app}: no {app}.{verb} op (every app module implements it)")
    return problems
