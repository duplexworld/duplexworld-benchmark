# save each map source for the patch once into data/open/ (the only step that uses the network)
"""Usage: $PY scripts/fetch_open_data.py [file name...] (no names: every source)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld.fetch import fetch  # noqa: E402

if __name__ == "__main__":
    fetch(sys.argv[1:] or None)
