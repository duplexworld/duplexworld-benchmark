# new assets, kitchen range hood plus a living room and a kitchen smart speaker in ArchitecTHOR-Test-01
"""Extras for the daytime house (Test-01), on our own THOR build (ai2thor 5.0.0, env homeworld). Normal room lighting.

 from assets import lab, house_extras as H
 c, xp = lab.start(scene=H.SCENE)
 info = H.setup_all(c) # bedroom.setup(c, night=False) plus the extras, ONE Procedural reset (about 30 s)
 H.apply(c, {"hood": "high", "speaker_living": "playing", "speaker_kitchen": "idle"})

Plain version: a range hood over the stove that can be off, on low or on high, and a smart speaker in the living room
and one on the kitchen counter, each off, idle or playing. Each device is a family of objects at one pivot; exactly one
variant is enabled (EnableObject / DisableObject), like the bedroom speaker.

Virtual ids (what the runtime keeps; the real object ids are hw_<x>_<state>):
 hw_hood -> hw_hood_off | hw_hood_low | hw_hood_high (asset hw_hood_<state>)
 hw_speaker_living -> hw_speaker_living_off | _idle | _playing (asset hw_speaker_<state>)
 hw_speaker_kitchen -> hw_speaker_kitchen_off | _idle | _playing (asset hw_speaker_<state>)
Running hood also switches hidden THOR lamps (hw_hood_light0, hw_hood_light1, Desk_Lamp_1 copies, shade hidden) under
the canopy: low = 1 point light, high = 2, so the cooktop is lit by a real light, not only by bright paint.

Positions (x, y, z) of each device's centre, THOR metres (the pivot is the canopy underside centre / the speaker foot):
 hw_hood pivot (2.395, 1.55, -1.04), canopy centre (2.395, 1.74, -1.04), yaw 180 (front, control strip
 and angled grille toward -z, the kitchen side); canopy 0.75 x 0.50 x 0.38, chimney 0.30 square
 up to the ceiling (2.26). The stove is a freestanding peninsula, no wall behind it: the hood is an
 island hood (chimney to the ceiling), canopy bottom 0.70 m above the burners (0.85).
 hw_speaker_living pivot (2.95, 0.725, 2.50) on the TVStand|+02.56|+00.00|+02.69 (top 0.72), front right corner, centre y 0.77
 hw_speaker_kitchen pivot (1.42, 0.845, -1.22) on the kitchen CounterTop (top 0.84), left end by the backsplash, centre y 0.89
"""
from __future__ import annotations

import json
from pathlib import Path

from . import bedroom
from . import runtime as rt

SCENE = "ArchitecTHOR-Test-01"
BUILD = Path(str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets/build"))
TEX = str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets/textures")
STATES_HOOD = ("off", "low", "high")
STATES_SPK = ("off", "idle", "playing")
CEILING = 2.26  # measured with THOR's depth image over the kitchen (flat)
HOOD_BOTTOM = 1.55
HOOD_X, HOOD_Z = 2.395, -1.04  # centre of the two burners (x 2.24 and 2.55), stove body z -1.40..-0.68
HOOD_ASSETS = [f"hw_hood_{s}" for s in STATES_HOOD]
LIGHTS = ["hw_hood_light0", "hw_hood_light1"]
LIGHT_N = {"off": 0, "low": 1, "high": 2}

PLACE = {
    "hw_hood": {"asset": "hw_hood_{state}", "pos": {"x": HOOD_X, "y": HOOD_BOTTOM, "z": HOOD_Z}, "yaw": 180.0,
                "center": [HOOD_X, HOOD_BOTTOM + 0.19, HOOD_Z]},
    "hw_speaker_living": {"asset": "hw_speaker_{state}", "pos": {"x": 2.95, "y": 0.725, "z": 2.50}, "yaw": 0.0,
                          "center": [2.95, 0.77, 2.50]},
    "hw_speaker_kitchen": {"asset": "hw_speaker_{state}", "pos": {"x": 1.42, "y": 0.845, "z": -1.22}, "yaw": 0.0,
                           "center": [1.42, 0.89, -1.22]},
    # a hidden THOR desk lamp under the canopy (its light, the shade is hidden), head just below the canopy underside
    "hw_hood_light": {"asset": "Desk_Lamp_1", "pos": {"x": HOOD_X, "y": HOOD_BOTTOM - 0.40, "z": HOOD_Z}},
}
DEFAULT = {"hood": "off", "speaker_living": "off", "speaker_kitchen": "off"}


def spec() -> dict:
    """Blender spec (blender_hood.py) of the three hood variants; the speakers reuse hw_speaker_* from the bedroom spec."""
    return {"scene": SCENE, "place": PLACE,
            "assets": [{"name": n, "kind": "range_hood", "state": n.split("_")[-1], "total_h": round(CEILING - HOOD_BOTTOM + 0.005, 3)}
                       for n in HOOD_ASSETS]}


def setup_all(c) -> dict:
    """bedroom.setup(c, night=False) with the hood assets added to its single load (the Procedural reset happens once,
 inside it), then spawn the extras. Call once after lab.start(scene=SCENE)."""
    for a in HOOD_ASSETS:
        if a not in bedroom.ASSETS:
            bedroom.ASSETS.append(a)
    out = {"bedroom": bedroom.setup(c, night=False)}
    sp = out["spawn"] = {}
    for dev, states in (("hw_hood", STATES_HOOD), ("hw_speaker_living", STATES_SPK), ("hw_speaker_kitchen", STATES_SPK)):
        p = PLACE[dev]
        for s in states:
            oid = f"{dev}_{s}"
            sp[oid] = rt.spawn(c, p["asset"].format(state=s), oid, p["pos"], p["yaw"])
    L = PLACE["hw_hood_light"]
    for k, oid in enumerate(LIGHTS):
        sp[oid] = rt.spawn(c, L["asset"], oid, L["pos"], 0.0, hide=True)
    apply(c, DEFAULT)
    return out


def apply(c, st: dict) -> None:
    st = dict(DEFAULT, **st)
    for s in STATES_HOOD:
        rt.show(c, f"hw_hood_{s}", st["hood"] == s)
    n = LIGHT_N[st["hood"]]
    for k, oid in enumerate(LIGHTS):
        rt.toggle(c, oid, k < n)
    for dev in ("speaker_living", "speaker_kitchen"):
        for s in STATES_SPK:
            rt.show(c, f"hw_{dev}_{s}", st[dev] == s)


if __name__ == "__main__":
    print(json.dumps(spec(), indent=1))
