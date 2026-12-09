"""Local model backends for the live bridge (contract in ``base.py``)."""

from __future__ import annotations

import importlib
from typing import Any, Optional

from .base import (
    IN_RATE,
    OUT_RATE,
    STEP_BYTES,
    STEP_SECONDS,
    AudioOut,
    Backend,
    Delegate,
    Event,
    TextOut,
    ToolCall,
    TurnEnd,
    Usage,
)

BACKENDS = ("fake", "gander", "venus", "omniflow", "duplexomni", "openai", "qwen3omni", "qwen3omni_fish", "qwen3omni_el", "cascade")
# backend name to module, where they differ
_MODULES = {"openai": "openai_rt"}

__all__ = [
    "BACKENDS", "IN_RATE", "OUT_RATE", "STEP_BYTES", "STEP_SECONDS", "AudioOut", "Backend",
    "Delegate", "Event", "TextOut", "ToolCall", "TurnEnd", "Usage", "load_backend",
]


def load_backend(name: str, model_path: Optional[str] = None, **opts: Any) -> Backend:
    """Import ``live_bridge.backends.<name>`` and build its backend (see ``base.py``, Loading)."""
    if name not in BACKENDS:
        raise ValueError(f"unknown backend {name!r}; expected one of {BACKENDS}")
    mod = importlib.import_module(f"{__name__}.{_MODULES.get(name, name)}")
    factory = getattr(mod, "make_backend", None)
    if factory is None:
        factory = getattr(mod, f"{name.capitalize()}Backend", None)
    if factory is None:
        raise ImportError(f"{mod.__name__} defines neither make_backend nor {name.capitalize()}Backend")
    backend = factory(model_path=model_path, **opts)
    if getattr(backend, "streaming", False):
        if not hasattr(backend, "open_session"):
            raise TypeError(f"{name} backend is streaming but has no 'open_session'")
        return backend
    for attr in ("name", "start", "step", "tool_result", "inject_backend_text", "close"):
        if not hasattr(backend, attr):
            raise TypeError(f"{name} backend has no {attr!r}; it does not satisfy backends.base.Backend")
    return backend
