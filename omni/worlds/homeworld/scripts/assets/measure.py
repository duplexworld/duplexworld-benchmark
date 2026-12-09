# new assets, measure surfaces with THOR's depth image before placing objects on them
"""Usage: run_b92.sh scripts/assets/measure.py <scene> <json list of probes>
probe: {"name", "x", "z", "eye", "yaw", "horizon"}: the depth (metres along the view axis) at the image centre and,
with "row": true, the depth along the centre row (to find a TV screen's edges). Prints JSON."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from assets import lab  # noqa: E402

scene, probes = sys.argv[1], json.loads(sys.argv[2])
c, xp = lab.start(scene=scene, renderDepthImage=True)
out = {}
try:
    for p in probes:
        e = lab.pose(c, p["x"], p["z"], p["yaw"], p.get("horizon", 0.0), y=p.get("eye", 1.2) - lab.CAMERA_DY)
        d = e.depth_frame
        h, w = d.shape
        dc = float(d[h // 2, w // 2])
        y = math.radians(p["yaw"])
        r = {"centre_depth": round(dc, 4), "hit": {"x": round(p["x"] + math.sin(y) * dc, 4), "z": round(p["z"] + math.cos(y) * dc, 4)}}
        if p.get("row"):
            r["row"] = [round(float(v), 3) for v in d[h // 2, ::16]]
            r["col"] = [round(float(v), 3) for v in d[::16, w // 2]]
        if p.get("save"):
            r["frame"] = lab.save(e, f"measure_{p['name']}.png", sub="measure")
        out[p["name"]] = r
finally:
    print(json.dumps(out))
    lab.tc.stop(c, xp)
