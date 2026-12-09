# new assets, the bedtime bedroom in ArchitecTHOR-Test-01 (blinds down, scene lights off), every state, seen from the bed
"""Writes <ASSETS_DIR>/bedroom_night/<name>.png and bedroom.json through src/assets/bedroom.py (the calls the
hero runtime uses). One THOR render per frame, nothing post-processed. Run with run_v500.sh (our build)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from assets import bedroom as B, lab  # noqa: E402

OUT = {}
SUB = "bedroom_night"


def shot(c, name, seat_key, st):
    B.apply(c, st)
    e = B.seat(c, B.SEATS[seat_key])
    OUT[name] = {"seat": seat_key, "state": st, "path": lab.save(e, f"{name}.png", sub=SUB), "mean": round(float(e.frame.mean()), 2),
                 "visible": sorted(o["objectId"] for o in e.metadata["objects"] if o["objectId"].startswith("hw_") and o["visible"])}


c, xp = lab.start(scene=B.S.SCENE)
try:
    e = B.seat(c, B.SEATS["centre_across"])
    lab.save(e, "day_reference_across.png", sub=SUB)
    e = lab.pose(c, -4.1, -1.2, 270.0, -8.0, y=1.55 - lab.CAMERA_DY)
    lab.save(e, "day_reference_windows.png", sub=SUB)
    OUT["setup"] = B.setup(c)
    e = c.step(action="Pass")
    OUT["positions"] = {o["objectId"]: {k: round(v, 3) for k, v in o["position"].items()} for o in e.metadata["objects"]
                        if o["objectId"].startswith("hw_") or o["objectType"] in ("Bed", "SideTable")}
    # the blinds down over both windows (the headboard wall), from the foot of the bed
    e = lab.pose(c, -4.1, -1.2, 270.0, -8.0, y=1.55 - lab.CAMERA_DY)
    OUT["blinds"] = {"path": lab.save(e, "blinds_down.png", sub=SUB), "mean": round(float(e.frame.mean()), 2)}
    # the far corner lamp at 3, 2, 1, 0 with the bedside lamp at 1 (plugged)
    for lvl in (3, 2, 1, 0):
        shot(c, f"corner_L{lvl}_bedside_L1", "centre_across", {"cord": "plugged", "bedside": 1, "corner": lvl})
    # the bedside lamp at 1 (dimmest, on), 2, 3; corner at 1
    for lvl in (1, 2, 3):
        shot(c, f"bedside_L{lvl}", "centre_down_left", {"cord": "plugged", "bedside": lvl, "corner": 1})
    # the cord: unplugged (lamp dark) and plugged (lamp at 1), corner lamp at 2
    shot(c, "cord_unplugged", "centre_down_left", {"cord": "unplugged", "bedside": 0, "corner": 2})
    shot(c, "cord_unplugged_edge", "edge_down_left", {"cord": "unplugged", "bedside": 0, "corner": 2})
    shot(c, "cord_plugged", "centre_down_left", {"cord": "plugged", "bedside": 1, "corner": 2})
    shot(c, "cord_plugged_edge", "edge_down_left", {"cord": "plugged", "bedside": 1, "corner": 2})
    # the speaker: off, idle, playing (lamp unplugged, corner at 2: the dark room)
    for s in ("off", "idle", "playing"):
        shot(c, f"speaker_{s}", "edge_down_left", {"cord": "unplugged", "bedside": 0, "corner": 2, "speaker": s})
finally:
    (lab.OUT / SUB).mkdir(parents=True, exist_ok=True)
    (lab.OUT / SUB / "bedroom.json").write_text(json.dumps(OUT, indent=1, default=str))
    print(json.dumps({k: (v.get("mean") if isinstance(v, dict) and "mean" in v else None) for k, v in OUT.items()}, default=str))
    print(json.dumps(OUT.get("positions"), default=str)[:1500])
    lab.tc.stop(c, xp)
