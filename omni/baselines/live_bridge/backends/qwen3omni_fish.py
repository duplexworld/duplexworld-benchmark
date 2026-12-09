"""Qwen3-Omni thinker (text out) with Fish Drama 3 as the voice. Same backend as qwen3omni.py with tts=fish."""

from __future__ import annotations

from typing import Any, Optional

from .qwen3omni import Qwen3OmniBackend, make_backend as _make


def make_backend(model_path: Optional[str] = None, **opts: Any) -> Qwen3OmniBackend:
    opts.setdefault("tts", "fish")
    if opts["tts"] != "fish":
        raise ValueError("qwen3omni_fish always uses tts=fish")
    return _make(model_path, **opts)
