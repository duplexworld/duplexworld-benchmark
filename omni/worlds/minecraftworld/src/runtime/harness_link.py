# the harness inside the game's interpreter. MineStudio needs Python 3.10 and its own venv, and
# the harness package's __init__ files pull in its whole stack (pandas, litellm, ...), so the packages on the way are
# registered bare and only the modules a call needs are loaded, unchanged (as the engine's harness/live/fdh.py does).
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[4]          # the duplex-world-omni package root
HARNESS = PACKAGE / "harness"
SRC = HARNESS / "src"
_BARE = ["tau2", "tau2.desktop", "tau2.data_model", "tau2.user", "tau2.voice", "tau2.voice.audio_native",
         "tau2.voice.audio_native.gemini", "tau2.utils", "tau2.scoring"]


def install(side_packages: Path | None = None) -> None:
    """Make ``tau2.worlds``, ``tau2.user.*``, ``tau2.voice.audio_native.gemini.*`` and ``tau2.scoring.reach`` importable
 from this package's harness. ``FD_HARNESS`` points the engine's own imports (harness/live/fdh.py, duplex.py) here."""
    os.environ["FD_HARNESS"] = str(HARNESS)
    side = Path(side_packages) if side_packages else PACKAGE / "var" / "pylib_mc"
    if side.is_dir() and str(side) not in sys.path:
        sys.path.append(str(side))                     # appended: never shadows the game venv's own packages
    for name in _BARE:
        m = sys.modules.get(name)
        if m is not None:
            if list(getattr(m, "__path__", []))[:1] != [str(SRC.joinpath(*name.split(".")))]:
                raise RuntimeError(f"{name} is already imported from {getattr(m, '__path__', None)}, not {SRC}")
            continue
        m = types.ModuleType(name)
        m.__path__ = [str(SRC.joinpath(*name.split(".")))]
        sys.modules[name] = m
