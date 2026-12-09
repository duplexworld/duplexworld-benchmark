"""Qwen3-Omni thinker (text out) with an ElevenLabs voice. Same backend as qwen3omni.py with tts=elevenlabs."""

from __future__ import annotations

from typing import Any, Optional

from .qwen3omni import Qwen3OmniBackend, make_backend as _make


def make_backend(model_path: Optional[str] = None, **opts: Any) -> Qwen3OmniBackend:
    opts.setdefault("tts", "elevenlabs")
    if opts["tts"] != "elevenlabs":
        raise ValueError("qwen3omni_el always uses tts=elevenlabs")
    return _make(model_path, **opts)
