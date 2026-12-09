"""Build the OSM city's walker and pedestrians.

Each model group lives in its own script in this folder, named group_<name>.py, with a
function build(ctx) that makes its models, bakes them and writes its own files into ctx.out.
This file only finds the groups and runs them one after another in a fresh scene, so a later
Remember to add each group's sources to sources.json and assets/credits.json.

 blender -b --factory-startup -P blender/people/build.py -- --out public/models/people --root.
"""

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))
sys.path.insert(0, str(HERE))
import paint  # noqa: E402

A = paint.args()
ctx = SimpleNamespace(
    out=Path(A["out"]),
    root=Path(A.get("root", HERE.parent.parent)),
)
ctx.src = ctx.root / "assets" / "src" / "people"

for name in ("group_anime_crowd", "group_caller"):
    paint.reset_scene()
    group = importlib.import_module(name)
    for line in group.build(ctx) or []:
        print(f"BUILT people/{line}")
