# a call's settings (world defaults plus overrides), its mode and its experiments folder
"""A world's ``settings`` section holds the defaults of every call, one setting per line. ``audio_visual`` picks
the mode: true is the audio-visual mode, false is voice only. A run may override any setting; the call's
experiments folder is named by the boolean settings that were on (``video_zoom``), or ``voice``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union

from tau2.worlds.world import World, WorldError

AUDIO_VISUAL = "audio_visual"
VOICE = "voice"


def _coerce(key: str, raw: Any, default: Any) -> Any:
    if not isinstance(raw, str) or isinstance(default, str):
        value = raw
    elif isinstance(default, bool):
        low = raw.strip().lower()
        if low not in ("true", "false", "yes", "no", "1", "0", "on", "off"):
            raise WorldError(f"setting {key}: {raw!r} is not true or false")
        value = low in ("true", "yes", "1", "on")
    elif isinstance(default, int):
        value = int(raw)
    elif isinstance(default, float):
        value = float(raw)
    else:
        value = raw
    if default is not None and not isinstance(value, type(default)) and not (
            isinstance(default, float) and isinstance(value, int)):
        raise WorldError(f"setting {key}: {value!r} is not a {type(default).__name__}")
    return value


def resolve_settings(world: World, overrides: Optional[Union[Mapping[str, Any], Iterable[str]]] = None) -> dict:
    """The world's default settings with ``overrides`` applied (a mapping, or ``key=value`` strings)."""
    settings = dict(world.settings)
    if overrides is None:
        return settings
    items = overrides.items() if isinstance(overrides, Mapping) else (s.split("=", 1) for s in overrides)
    for item in items:
        key, raw = item if isinstance(item, tuple) else tuple(item)
        key = key.strip()
        if key not in settings:
            raise WorldError(f"{world.name} has no setting {key!r}; its settings are {sorted(settings)}")
        settings[key] = _coerce(key, raw, settings[key])
    return settings


def mode(settings: Mapping[str, Any]) -> str:
    return AUDIO_VISUAL if settings.get(AUDIO_VISUAL) else VOICE


def _value_parts(world: World, settings: Mapping[str, Any]) -> list[str]:
    """``world.label_values`` names settings that are not true or false (ComputerUseWorld's
 ``cues``); each one changed from the world's default joins the label as ``<name>_<value>`` (a value that is not a
 plain lowercase word becomes the first 6 hex of its sha256), so its calls never pool with the default ones."""
    import hashlib

    meta = world.config.get("world") if isinstance(world.config, Mapping) else None
    out = []
    for k in (meta or {}).get("label_values") or []:
        v, d = settings.get(k), world.settings.get(k)
        if v is None or v == d:
            continue
        t = str(v)
        if not t.isalnum() or t.lower() != t:
            t = hashlib.sha256("+".join(sorted(t.split("+"))).encode()).hexdigest()[:6]
        out.append(f"{k}_{t}")
    return out


def settings_label(world: World, settings: Mapping[str, Any]) -> str:
    """``voice``; or the label settings that are on, in the order world.yaml declares them (``video_zoom``);
 ``none`` when no label setting is on.
 The label settings are ``world.label_settings`` in world.yaml, by default every boolean setting."""
    if not settings.get(AUDIO_VISUAL):
        # world.voice_label_settings (default none) names voice-mode settings that make a
        # different condition, so their calls go to voice_<setting> and are never pooled with plain voice calls
        meta = world.config.get("world") if isinstance(world.config, Mapping) else None
        extra = (meta or {}).get("voice_label_settings") or []
        on = [k for k in extra if settings.get(k)]
        return "_".join([VOICE] + on + _value_parts(world, settings))
    on = [k for k in world.label_settings if settings.get(k)]
    return "_".join((on or ["none"]) + _value_parts(world, settings))


def experiment_dir(world: World, scenario: str, settings: Mapping[str, Any], run_name: str) -> Path:
    """``<world>/experiments/scenarios/<scenario>/<settings label>/<run_name>``."""
    if not run_name or "/" in run_name:
        raise WorldError(f"bad run name {run_name!r}")
    return world.path("experiments", "scenarios", scenario, settings_label(world, settings), run_name)
