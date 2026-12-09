# Credential loading. The keys live in the full-duplex harness env file; this project
# reads them from there (or from a local .env, or the process env) without copying secrets around.
from __future__ import annotations

import os
from pathlib import Path

_DEFAULT_ENVS = [
    Path(__file__).resolve().parent.parent / ".env",
    Path(__file__).resolve().parents[4] / "harness" / ".env.calcworld",
]
_loaded = False


def load_env() -> None:
    global _loaded
    if _loaded:
        return
    for path in _DEFAULT_ENVS:
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            # drop a trailing inline comment (" # ..."); keys, urls and secrets here never contain " #"
            if " #" in val:
                val = val.split(" #", 1)[0].strip()
            val = val.strip('"').strip("'").strip()
            # earlier files win; do not clobber an already-set value
            os.environ.setdefault(key, val)
    _loaded = True


def get(key: str, default: str | None = None) -> str | None:
    load_env()
    return os.environ.get(key, default)
