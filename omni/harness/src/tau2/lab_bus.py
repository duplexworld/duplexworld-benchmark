# the one shared sound scene of a lab call (runtime mixes it, the user is told about it and plays events)
"""The lab call's room, shared by the runtime (which mixes it into the agent's input) and the lab user (which is
told what is around it and may play a scenario's sound event). Off unless ``LAB_SOUND=1``.

Toggles (environment, read once per process; a lab call is one process):
 LAB_SOUND=1 master switch
 LAB_SOUNDS=off|room|room+events
 LAB_BYSTANDERS=off|tv|colleagues
 LAB_LIVE_BYSTANDER=off|on (falls back to off, logged, when the voice agent's live bystander is not available)
 LAB_SOUND_SEED=<int> default: derived from the scenario id, so every model hears the same room

The scene itself is the voice agent's ``harness/duplex_user/sound/lab_sound.py`` ``SoundScene`` (contract: ``window``,
``to_json``, ``user_note``, ``play_sound``, ``pop_heard_by_user``, ``PLAY_SOUND_TOOL``).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Optional

SOUND_DIR = Path(__file__).resolve().parents[2] / "duplex_user" / "sound"  # harness/duplex_user/sound (was harness/duplex_user/sound)
_lock = threading.Lock()
_scene: Any = None
_built = False
_note: dict = {}


_noise_plan: Any = None  # the call's NoisePlan, so the user can turn on a ``trigger: user`` noise


def set_noise_plan(plan: Any) -> None:
    """The runtime registers the call's scenario noises (a lab call is one process)."""
    global _noise_plan
    _noise_plan = plan


def noise_plan() -> Any:
    return _noise_plan


def enabled() -> bool:
    return os.environ.get("LAB_SOUND") == "1"


def toggles() -> dict:
    return {"sounds": os.environ.get("LAB_SOUNDS", "room+events"), "bystanders": os.environ.get("LAB_BYSTANDERS", "tv"),
            "live_bystander": os.environ.get("LAB_LIVE_BYSTANDER", "off"),
            # the room levels against the user's own TTS voice (v4 Turbo speaks about 6 dB under v3; lab_sound REF_BY_MODEL)
            "user_tts_model": os.environ.get("LAB_USER_TTS_MODEL", "eleven_v4_turbo"),
            # seeded room events about once a minute (tau-Voice's bursts); off unless set, so old calls rebuild unchanged
            "event_schedule": os.environ.get("LAB_EVENT_SCHEDULE", "off"),
            # update 3: per-layer level overrides in dB under the user's voice, e.g. {"bystanders": 25} (lab_sound DEFAULT_LEVELS)
            "levels": json.loads(os.environ["LAB_SOUND_LEVELS"]) if os.environ.get("LAB_SOUND_LEVELS") else None}


def _import():
    if str(SOUND_DIR) not in sys.path:
        sys.path.insert(0, str(SOUND_DIR))
    import lab_sound  # noqa: PLC0415

    return lab_sound


def scene(scenario: Optional[str] = None, world: str = "computeruseworld", live_tts: Any = None,
          task_facts: Optional[list] = None) -> Any:
    """The process's scene, built on first use (None when LAB_SOUND is not 1)."""
    global _scene, _built
    if not enabled():
        return None
    with _lock:
        if _built:
            return _scene
        _built = True
        seed = os.environ.get("LAB_SOUND_SEED")
        if seed is None:
            seed = int(hashlib.sha256((scenario or "lab").encode()).hexdigest()[:8], 16) % 100000
        t = toggles()
        ls = _import()
        try:
            _scene = ls.SoundScene.from_toggles(world=world, seed=int(seed), task_facts=task_facts or [],
                                                live_tts=live_tts, **t)
        except Exception as e:  # noqa: BLE001 - the live bystander is optional
            if t["live_bystander"] != "on":
                raise
            _note["live_bystander_fallback"] = f"{type(e).__name__}: {e}"
            t["live_bystander"] = "off"
            _scene = ls.SoundScene.from_toggles(world=world, seed=int(seed), task_facts=task_facts or [], **t)
        return _scene


def play_sound_tool(world: str = "computeruseworld") -> dict:
    return _import().play_sound_tool(world)


def notes() -> dict:
    return dict(_note)


def reset_for_tests() -> None:
    global _scene, _built
    with _lock:
        _scene, _built = None, False
