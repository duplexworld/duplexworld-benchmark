# helpers for HomeWorld's tests (the world activated): settings by label, call prompts and user simulators by task
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from tau2.worlds import activate, load_world, resolve_settings

WORLD = load_world(Path(__file__).resolve().parents[1])
activate(WORLD)

from homeworld.runtime.prompts import CallPrompts, load_call_prompts  # noqa: E402
from homeworld.runtime.settings import CallSettings, call_settings  # noqa: E402
from homeworld.user.simulator import UserSimulator, build_user_simulator  # noqa: E402

SCENARIO: dict = {}  # task ids are used as they are
LABELS = {"video": [], "video_zoom": ["zoom=true"], "video_screen_text": ["screen_text=true"],
          "screen_text": ["video=false", "screen_text=true"], "voice": ["audio_visual=false"]}
AV_LABELS = ("video", "video_zoom", "video_screen_text", "screen_text")  # the audio-visual settings


def settings(label: str = "video") -> dict:
    return resolve_settings(WORLD, LABELS[label])


def call(task: str = "home_e03_first_light", label: str = "video", **overrides: Any) -> CallSettings:
    return call_settings(WORLD, SCENARIO.get(task, task), settings(label), overrides)


def call_prompts(task: str = "home_e03_first_light", label: str = "video", **kw: Any) -> CallPrompts:
    return load_call_prompts(WORLD, SCENARIO.get(task, task), settings(label), **kw)


def user_sim(task: str = "home_e03_first_light", label: str = "video", config: Optional[dict] = None,
             completion: Optional[Callable[..., Any]] = None) -> UserSimulator:
    cfg = dict(config or {})
    p = call_prompts(task, label, openable=cfg.pop("openable", None), variant=cfg.pop("variant", None), seed=cfg.get("seed"))
    return build_user_simulator(p, dict({"client": "stub"}, **cfg), completion=completion)


def persona(task: str = "home_e03_first_light") -> str:
    """The user's voice persona, capitalised (``config/world.yaml`` run.persona_voice): the name the scenario gave the
 user before which must reach neither the assistant nor, now, the user's own prompt."""
    # voice policy: world.yaml no longer names a voice; the old persona name stays the leak probe
    return "Maya"
