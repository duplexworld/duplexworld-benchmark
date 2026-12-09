# C03, save the region's sources once into data/region/ (Geofabrik OSM, USGS 3DEP, DataSF city-wide)
"""Usage: $PY scripts/fetch_region.py [file name...] (no names: every source; a file already saved is kept)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld.fetch import fetch_region  # noqa: E402

if __name__ == "__main__":
    fetch_region(sys.argv[1:] or None)
