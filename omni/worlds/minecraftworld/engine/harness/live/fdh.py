# the full-duplex harness's Live pieces (Gemini Live wire session, the voiced user, voice policy,
# listening layer) imported from the package's harness/ inside the game's venv. The harness's
# package __init__ files pull in the whole tau2 stack (pandas, litellm, ...), so the packages on the way are registered
# as bare namespace packages first and only the modules below are loaded, unchanged.
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

FD_HARNESS = Path(os.environ.get("FD_HARNESS", str(Path(__file__).resolve().parents[5] / "harness")))
SRC = FD_HARNESS / "src"
_PKGS = ["tau2", "tau2.voice", "tau2.voice.audio_native", "tau2.voice.audio_native.gemini", "tau2.user", "tau2.utils"]


def install() -> None:
    for name in _PKGS:
        if name in sys.modules:
            continue
        m = types.ModuleType(name)
        m.__path__ = [str(SRC.joinpath(*name.split(".")))]
        sys.modules[name] = m


install()
