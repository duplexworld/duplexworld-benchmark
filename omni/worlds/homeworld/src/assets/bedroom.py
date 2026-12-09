# new assets, the bedtime bedroom of ArchitecTHOR-Test-01 in three calls: setup, apply(state), shot
"""For the hero task runtime, on our own THOR build (ai2thor 5.0.0, env homeworld). Placements: bedroom_spec.py.

 from assets import lab, bedroom
 c, xp = lab.start(scene=bedroom.S.SCENE) # or the sidecar's own start (same build, same settings)
 info = bedroom.setup(c) # assets in, furniture frozen, clock moved, blinds down, scene lights off
 bedroom.apply(c, {"cord": "unplugged", "speaker": "idle", "bedside": 0, "corner": 3})
 e = bedroom.seat(c, bedroom.SEATS["centre_down_left"]) # one THOR render, e.frame is the picture

State: cord unplugged | plugged; speaker off | idle | playing; bedside 0..3 and corner 0..3 (lamp levels, 0 = off).
A lamp only lights when its plug is in: the caller keeps bedside 0 while the cord is unplugged.
Night is one setting: roller blinds over both windows and the scene's own lights scaled to S.SCENE_LIGHTS in one
RandomizeLighting step, before our lamps are spawned (they keep their own light). No frame post-processing.
"""
from __future__ import annotations

from pathlib import Path

from . import bedroom_spec as S
from . import lab
from . import runtime as rt

BUILD = Path(str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets/build"))
ASSETS = ["hw_socket_plate", "hw_speaker_off", "hw_speaker_idle", "hw_speaker_playing", "hw_bedlamp_cord_unplugged",
          "hw_bedlamp_cord_plugged", "hw_roller_blind"]
BEDSIDE_BOOSTERS = [f"hw_bedside_boost{k}" for k in range(3)]
CORNER_BOOSTERS = [f"hw_corner_boost{k}" for k in range(6)]
# the user sitting up in bed, glasses at 1.25 m: (x, z, yaw, horizon); centre of the bed against the headboard, at
# the bed's edge by the nightstand, and looking across the room at the corner lamp
SEATS = {
    "centre_down_left": (-5.45, -2.35, 352.0, 40.0),
    "edge_down_left": (-5.25, -1.85, 330.0, 50.0),
    "centre_across": (-5.45, -2.35, 80.0, 12.0),
}
EYE = 1.25
DEFAULT = {"cord": "unplugged", "speaker": "off", "bedside": 0, "corner": 2}


def setup(c, night: bool = True) -> dict:
    out = {"load": rt.load(c, [BUILD / a for a in ASSETS], S.SCENE)}
    out["frozen"] = rt.freeze(c, S.FREEZE)  # the bed, the nightstand, the desk: nothing can shove them
    objs = c.last_event.metadata["objects"]
    clock = next((o for o in objs if o["objectType"] == "AlarmClock" and o["position"]["x"] < S.CLOCK_MOVE["near_x_below"]), None)
    if clock:
        e = c.step(action="TeleportObject", objectId=clock["objectId"], position=S.CLOCK_MOVE["pos"],
                   rotation={"x": 0, "y": S.CLOCK_MOVE["yaw"], "z": 0}, forceAction=True, forceKinematic=True)
        out["clock_moved"] = bool(e.metadata["lastActionSuccess"])
    sp = out["spawn"] = {}
    if night:
        c.step(action="RandomizeLighting", synchronized=True, brightness=[S.SCENE_LIGHTS, S.SCENE_LIGHTS], randomizeColor=False)
        for oid, p in S.BLINDS.items():
            sp[oid] = rt.spawn(c, p["asset"], oid, p["pos"], p["yaw"])
    P = S.PLACE
    sp["hw_bedside_lamp"] = rt.spawn(c, P["hw_bedside_lamp"]["asset"], "hw_bedside_lamp", P["hw_bedside_lamp"]["pos"])
    sp["hw_corner_lamp"] = rt.spawn(c, P["hw_corner_lamp"]["asset"], "hw_corner_lamp", P["hw_corner_lamp"]["pos"])
    for b in BEDSIDE_BOOSTERS:
        sp[b] = rt.spawn(c, P["hw_bedside_lamp"]["asset"], b, P["hw_bedside_lamp"]["pos"], hide=True)
    for b in CORNER_BOOSTERS:
        sp[b] = rt.spawn(c, P["hw_corner_lamp"]["asset"], b, P["hw_corner_lamp"]["pos"], hide=True)
    sp["hw_socket_bed"] = rt.spawn(c, "hw_socket_plate", "hw_socket_bed", P["hw_socket_bed"]["pos"], P["hw_socket_bed"]["yaw"])
    for s in ("off", "idle", "playing"):
        sp[f"hw_speaker_{s}"] = rt.spawn(c, f"hw_speaker_{s}", f"hw_speaker_{s}", P["hw_speaker"]["pos"], P["hw_speaker"]["yaw"])
    spec = {a["name"]: a for a in S.spec()["assets"]}
    for s in ("unplugged", "plugged"):
        piv = spec[f"hw_bedlamp_cord_{s}"]["pivot"]
        sp[f"hw_cord_{s}"] = rt.spawn(c, f"hw_bedlamp_cord_{s}", f"hw_cord_{s}", {"x": piv[0], "y": piv[1], "z": piv[2]})
    apply(c, DEFAULT)
    return out


def apply(c, st: dict) -> None:
    st = dict(DEFAULT, **st)
    for s in ("unplugged", "plugged"):
        rt.show(c, f"hw_cord_{s}", st["cord"] == s)
    for s in ("off", "idle", "playing"):
        rt.show(c, f"hw_speaker_{s}", st["speaker"] == s)
    rt.set_level(c, "hw_bedside_lamp", BEDSIDE_BOOSTERS, st["bedside"], rt.LEVEL_BOOSTERS)
    rt.set_level(c, "hw_corner_lamp", CORNER_BOOSTERS, st["corner"], rt.FAR_LEVEL_BOOSTERS)


def seat(c, pose):
    """Teleport the glasses to a seat pose and render once (the bed is frozen, so the agent cannot push it)."""
    x, z, yaw, hz = pose
    return lab.pose(c, x, z, yaw, hz, y=EYE - lab.CAMERA_DY)
