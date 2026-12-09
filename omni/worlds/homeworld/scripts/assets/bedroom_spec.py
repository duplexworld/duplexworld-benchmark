# new assets, print the bedroom Blender spec (the placements live in src/assets/bedroom_spec.py)
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from assets.bedroom_spec import spec  # noqa: E402

print(json.dumps(spec(), indent=1))
