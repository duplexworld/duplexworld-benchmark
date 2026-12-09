# a world is a folder with config/world.yaml; load it from any path and import its src/ as a package
"""Worlds live outside the harness, each in its own folder::

 <world>/config/world.yaml world identity, default settings and the world's own sections
 <world>/prompts/ tools/ data/ src/ scripts/ tests/ docs/ experiments/

``load_world`` reads the folder; ``activate`` makes ``import <world name>`` resolve to ``<world>/src``, so a world's
code imports its own modules as ``<name>.user``, ``<name>.scoring`` and so on, wherever the folder sits.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

import yaml

HARNESS_ROOT = Path(__file__).resolve().parents[3]
WORLDS_ENV = "DWO_WORLDS"
RUNTIMES = ("desktop_vm", "external")


class WorldError(ValueError):
    """A world folder or its config does not follow the layout."""


@dataclass(frozen=True)
class World:
    root: Path
    name: str
    title: str
    runtime: str
    entry: Optional[str]
    settings: dict[str, Any]
    label_settings: tuple[str, ...]
    config: dict[str, Any] = field(repr=False)

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def section(self, key: str, default: Any = None) -> Any:
        """One of the world's own top-level sections of world.yaml (for example its harness settings)."""
        return self.config.get(key, default)


def worlds_dir() -> Path:
    """The folder that holds the worlds: ``$DWO_WORLDS``, else ``worlds/`` next to the harness."""
    env = os.environ.get(WORLDS_ENV)
    return Path(env).expanduser().resolve() if env else HARNESS_ROOT.parent / "worlds"


def load_world(path: Union[str, os.PathLike]) -> World:
    """Read ``<path>/config/world.yaml``. Raises ``WorldError`` on a missing or malformed file."""
    root = Path(path).expanduser().resolve()
    cfg_path = root / "config" / "world.yaml"
    if not cfg_path.is_file():
        raise WorldError(f"{root} is not a world: {cfg_path} is missing")
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    meta = cfg.get("world")
    if not isinstance(meta, dict):
        raise WorldError(f"{cfg_path}: no 'world' section")
    name = meta.get("name")
    if not isinstance(name, str) or not name.isidentifier():
        raise WorldError(f"{cfg_path}: world.name must be a Python identifier, got {name!r}")
    runtime = meta.get("runtime")
    if runtime not in RUNTIMES:
        raise WorldError(f"{cfg_path}: world.runtime must be one of {RUNTIMES}, got {runtime!r}")
    settings = cfg.get("settings")
    if not isinstance(settings, dict) or not isinstance(settings.get("audio_visual"), bool):
        raise WorldError(f"{cfg_path}: 'settings' must be a mapping with a true or false 'audio_visual'")
    entry = meta.get("entry")
    booleans = [k for k, v in settings.items() if k != "audio_visual" and isinstance(v, bool)]
    label = meta.get("label_settings", booleans)
    if not isinstance(label, list) or any(k not in booleans for k in label):
        raise WorldError(f"{cfg_path}: world.label_settings must list boolean settings, from {booleans}")
    if runtime == "external" and not entry:
        raise WorldError(f"{cfg_path}: an external world names its runner as world.entry ('module:function')")
    return World(root=root, name=name, title=str(meta.get("title") or name), runtime=runtime, entry=entry,
                 settings=dict(settings), label_settings=tuple(label), config=cfg)


def find_world(name_or_path: Union[str, os.PathLike]) -> World:
    """A world by folder path, or by name inside ``worlds_dir``."""
    p = Path(name_or_path).expanduser()
    if (p / "config" / "world.yaml").is_file():
        return load_world(p)
    candidate = worlds_dir() / str(name_or_path)
    if (candidate / "config" / "world.yaml").is_file():
        return load_world(candidate)
    raise WorldError(f"no world at {p} or {candidate}")


def activate(world: World):
    """Register ``<world>/src`` as the importable package ``<world.name>`` and return it."""
    src = world.path("src")
    if not src.is_dir():
        raise WorldError(f"{world.name}: {src} is missing")
    existing = sys.modules.get(world.name)
    if existing is not None:
        locations = list(getattr(existing, "__path__", []) or [])
        if locations != [str(src)]:
            raise WorldError(f"package {world.name!r} is already imported from {locations}, not {src}")
        return existing
    spec = importlib.machinery.ModuleSpec(world.name, None, is_package=True)
    spec.submodule_search_locations = [str(src)]
    module = importlib.util.module_from_spec(spec)
    module.__file__ = None
    sys.modules[world.name] = module
    init = src / "__init__.py"
    if init.is_file():
        code = compile(init.read_text(encoding="utf-8"), str(init), "exec")
        module.__file__ = str(init)
        exec(code, module.__dict__)
    return module


def run_call(world: World, scenario: Optional[str] = None, overrides: Any = None, *, live: bool = False,
             name: Optional[str] = None, **options: Any) -> Any:
    """One call of an external-runtime world through its entry: ``entry(world, scenario, settings, live=, name=)``.
 ``live=False`` is the offline call (nothing billed); ``live=True`` is a real, billed call. Desktop-VM worlds run
 through ``duplexworld run --world`` instead."""
    from tau2.worlds.settings import resolve_settings

    if world.runtime != "external":
        raise WorldError(f"{world.name} is a {world.runtime} world: run it with `duplexworld run --world {world.name}`")
    scenario = scenario or (world.config.get("world") or {}).get("default_scenario")
    if not scenario:
        raise WorldError(f"{world.name} names no world.default_scenario: pass a scenario")
    settings = resolve_settings(world, overrides)
    return run_entry(world)(world, scenario, settings, live=live, name=name, **options)


def run_entry(world: World):
    """The function named by ``world.entry`` ('module:function', module relative to the world package)."""
    if not world.entry:
        raise WorldError(f"{world.name} names no entry")
    activate(world)
    mod_name, _, fn_name = world.entry.partition(":")
    module = importlib.import_module(f"{world.name}.{mod_name}" if mod_name else world.name)
    fn = getattr(module, fn_name or "run", None)
    if not callable(fn):
        raise WorldError(f"{world.name}: entry {world.entry!r} is not a function")
    return fn
