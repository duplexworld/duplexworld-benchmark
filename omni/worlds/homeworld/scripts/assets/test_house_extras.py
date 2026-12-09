# new assets, frames of the kitchen range hood (off, low, high) and two extra speakers in Test-01, normal room light
"""Writes <ASSETS_DIR>/extras/{hood_off,hood_low,hood_high,speaker_living_playing,speaker_kitchen_idle}.png (+ extras.json)
through src/assets/house_extras.py. Standing eye height 1.55 m (agent y + 0.675). One THOR render per frame.
Run with: bash scripts/assets/run_v500.sh scripts/assets/test_house_extras.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from assets import house_extras as H, lab  # noqa: E402

EYE = 1.55
SUB = "extras"
# (x, z, yaw, horizon): the glasses at EYE; yaw 0 faces +z
VIEWS = {  # (x, z, target xyz): stand at (x, z) and aim the camera centre at the target
    "hood": (2.395, -2.75, (2.395, 1.30, -1.04)),         # from the kitchen, hood and cooktop in frame
    "speaker_living": (2.95, 1.25, (2.95, 0.77, 2.50)),     # living room, the side table by the laptop
    "speaker_kitchen": (1.35, -2.45, (1.42, 0.89, -1.22)),  # kitchen, the counter left of the coffee machine
}
OUT = {}


def shot(c, name, view, st):
    H.apply(c, st)
    x, z, tgt = VIEWS[view]
    e = lab.look_at(c, x, z, tgt, y=EYE - lab.CAMERA_DY)
    OUT[name] = {"view": VIEWS[view], "state": st, "path": lab.save(e, f"{name}.png", sub=SUB), "mean": round(float(e.frame.mean()), 2),
                 "visible": sorted(o["objectId"] for o in e.metadata["objects"] if o["objectId"].startswith("hw_") and o["visible"])}


c, xp = lab.start(scene=H.SCENE)
try:
    OUT["setup"] = H.setup_all(c)
    e = c.step(action="Pass")
    OUT["positions"] = {o["objectId"]: {k: round(v, 3) for k, v in o["position"].items()} for o in e.metadata["objects"]
                        if o["objectId"].startswith(("hw_hood", "hw_speaker_l", "hw_speaker_k"))}
    for s in H.STATES_HOOD:
        shot(c, f"hood_{s}", "hood", {"hood": s})
    shot(c, "speaker_living_playing", "speaker_living", {"speaker_living": "playing"})
    shot(c, "speaker_kitchen_idle", "speaker_kitchen", {"speaker_kitchen": "idle"})
    shot(c, "speaker_kitchen_playing", "speaker_kitchen", {"speaker_kitchen": "playing"})
finally:
    (lab.OUT / SUB).mkdir(parents=True, exist_ok=True)
    (lab.OUT / SUB / "extras.json").write_text(json.dumps(OUT, indent=1, default=str))
    print(json.dumps({k: v.get("mean") for k, v in OUT.items() if isinstance(v, dict) and "mean" in v}))
    print(json.dumps(OUT.get("positions")))
    print(json.dumps({k: v["visible"] for k, v in OUT.items() if isinstance(v, dict) and "visible" in v}))
    print(json.dumps({k: v for k, v in OUT.get("setup", {}).get("spawn", {}).items() if not v["ok"]}))
    lab.tc.stop(c, xp)
