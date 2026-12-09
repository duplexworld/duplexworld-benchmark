# new assets, the inkjet printer on the Test-01 bedroom desk: every state the cartridge swap needs
"""Writes worlds/homeworld/data/assets/b92/printer/*.png and printer.json (THOR frames, daylight)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from assets import lab, printer as PR, runtime as rt  # noqa: E402

BUILD = Path("worlds/homeworld/data/assets/build")
SCENE = "ArchitecTHOR-Test-01"
OUT = {}
POS, YAW = {"x": -5.45, "y": 0.625, "z": -0.30}, 180.0   # on the desk, facing the room (-z)
VIEWS = {  # x, z, yaw, horizon, eye height
    "front": (-5.42, -1.25, 0.0, 30.0, 1.55),
    "into_bay": (-5.44, -0.88, 0.0, 55.0, 1.40),
    "side": (-4.90, -0.95, 325.0, 35.0, 1.50),
}


def cam(k):
    x, z, yaw, hz, eye = VIEWS[k]
    return {"x": x, "y": eye, "z": z, "yaw": yaw, "horizon": hz}


def shot(c, name, view):
    x, z, yaw, hz, eye = VIEWS[view]
    e = lab.pose(c, x, z, yaw, hz, y=eye - lab.CAMERA_DY)
    OUT[name] = {"path": lab.save(e, f"{name}.png", sub="printer"),
                 "visible": sorted(o["objectId"] for o in e.metadata["objects"] if o["objectId"].startswith("hw_") and o["visible"])}


c, xp = lab.start(scene=SCENE)
try:
    OUT["load"] = rt.load(c, [BUILD / n for n in PR.ASSETS], SCENE)
    # clear the desk top where the printer goes
    for o in c.last_event.metadata["objects"]:
        b = o["axisAlignedBoundingBox"]["center"]
        if o.get("pickupable") and -5.85 < b["x"] < -5.0 and -0.65 < b["z"] < 0.05 and 0.6 < b["y"] < 1.2:
            OUT.setdefault("moved_off_desk", []).append(o["objectId"])
            c.step(action="DisableObject", objectId=o["objectId"])
    pr = PR.Printer(c, POS, YAW)
    OUT["spawn"] = pr.spawned
    shot(c, "p01_closed_front", "front")
    shot(c, "p01_closed_side", "side")
    pr.door(True)
    shot(c, "p02_frontdoor_open", "front")
    pr.lid(True)
    pr.carriage(-0.06)  # the carriage on its way from the parking place to the middle
    shot(c, "p03a_carriage_moving_bay", "into_bay")
    pr.carriage(0.0)
    shot(c, "p03_lid_open_front", "front")
    shot(c, "p03_lid_open_bay", "into_bay")
    pr.cart("k", "released")
    shot(c, "p04_k_released_bay", "into_bay")
    pr.cart("k", "hand", cam=cam("into_bay"))
    shot(c, "p05_k_in_hand_slot_empty", "into_bay")
    pr.cart("k", "desk")
    pr.cart("k_new", "hand", cam=cam("into_bay"))
    shot(c, "p06_new_k_in_hand_old_on_desk", "into_bay")
    pr.cart("k_new", "in", slot="k")
    shot(c, "p07_new_k_seated", "into_bay")
    for ch in ("c", "m", "y"):
        pr.cart(ch, "desk")
    shot(c, "p08_all_colours_out", "into_bay")
    for ch in ("c", "m", "y"):
        pr.cart(ch, "in")
    pr.lid(False)
    pr.door(False)
    shot(c, "p09_closed_again", "front")
    # THOR's own pickup as the "in hand" alternative
    e = c.step(action="PickupObject", objectId="hw_cart_k", forceAction=True)
    OUT["thor_pickup"] = lab.short(e)
    shot(c, "p10_thor_pickup", "front")
finally:
    (lab.OUT / "printer").mkdir(parents=True, exist_ok=True)
    (lab.OUT / "printer" / "printer.json").write_text(json.dumps(OUT, indent=1, default=str))
    print(json.dumps({k: (v if k != "spawn" else {kk: vv["ok"] for kk, vv in v.items()}) for k, v in OUT.items()}, default=str)[:4000])
    lab.tc.stop(c, xp)
