# hero task: the AI2-THOR sidecar for the night bedroom (objathor's build b92, the assets objects), wraps src/sim/thor_sidecar_main.py unchanged
"""The sidecar (``thor_sidecar_main.py``) on objathor's THOR build, with the night bedroom of
``worlds/homeworld/data/assets/BEDROOM.md`` (``src/assets/bedroom.py``: the table lamp, the far floor
lamp, the wall socket, the lamp's cord unplugged or plugged, the speaker off, idle or playing). Run it with the
``thor_b92`` interpreter (``homeworld.sim.bedroom_world.BedroomWorld`` starts it with the right environment).

In plain words: the call's overlay (what the assistant's tools and the user's hands changed) is turned into the
bedroom's real 3D state on every ``set_overlay``: the lamps' levels (``light_level`` rows), the cord (the table lamp's
``plugged``), the speaker's variant (the ring row: playing, idle when on, off). Nothing is drawn on the frame: every
one of those things is a THOR object. Lighting: the room's normal default lighting, one render per frame, no post-processing; the only
light the task controls is the two lamps (levels 0 to 3) and the speaker's ring (the old two-render composite stays
behind ``HW_NIGHT=1``, off). Runs on our own ai2thor 5.0.0 (the assets load with CreateObjectPrefab, as the robot
hand's sidecar.py does) or on objathor's b92 build (``HW_EXE``).

Differences from the sidecar:

| cmd | here |
|---|---|
| start | ``local_executable_path`` from ``HW_EXE`` and ``HW_UNITY_ARGS`` (``-force-glcore``) |
| reset | ``bedroom.setup`` (assets loaded, clock moved, scene dimmed, objects spawned); ``reachable`` is the bed seats only, at the seated eye height (the user stays in bed) |
| objects | plus ``hw_speaker``, the one speaker the call knows (its three variants are THOR objects too) |
| act | on ``hw_*`` objects, and the overlay's ``OverlayChanged``: nothing to do (the state arrives with ``set_overlay``) |
| set_overlay | the bedroom state from the rows; nothing drawn |
| render, pose with path | the night composite |
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(WORLD / "src"))

import thor_sidecar_main as base  # noqa: E402  (keeps the real fd 1 for replies)
import thor_common as tc  # noqa: E402

from assets import bedroom as B  # noqa: E402
from assets import house_extras as H  # noqa: E402  the kitchen hood, the living-room and kitchen speakers
from assets import lab  # noqa: E402
from assets import runtime as RT  # noqa: E402

DARK = {"speaker": "off", "bedside": 0, "corner": 0}
SPEAKER_ID = "hw_speaker"
LAMPS = {"hw_bedside_lamp": "bedside", "hw_corner_lamp": "corner"}
SEAT_Y = B.EYE - base.CAMERA_DY  # the agent's y that puts the glasses at the seated eye height
NIGHT_K = float(os.environ.get("HW_NIGHT_K", "0.10"))
_bed: dict = {"state": dict(B.DEFAULT), "applied": None, "ready": False, "night": os.environ.get("HW_NIGHT", "0") == "1"}
# the house beyond the bedroom. HW_EXTRAS=1 spawns the
# assets house extras (src/assets/house_extras.py: the kitchen hood off, low or high, and the living-room and
# kitchen speakers off, idle or playing), set from the overlay's device_state rows like the bedroom speaker;
# HW_STANDING=1 gives the user the house's own standing grid instead of the bed seats. The thermostat is an app with
# no object in THOR: it is a virtual row in the object list (never visible). BedroomWorld sets both from the task.
EXTRAS = {"hw_hood": ("hood", H.STATES_HOOD), "hw_speaker_living": ("speaker_living", H.STATES_SPK),
          "hw_speaker_kitchen": ("speaker_kitchen", H.STATES_SPK)}
EXTRA_KEYS = tuple(k for k, _ in EXTRAS.values())
WITH_EXTRAS = os.environ.get("HW_EXTRAS", "0") == "1"
STANDING = os.environ.get("HW_STANDING", "0") == "1"
VIRTUAL = {"hw_thermostat": {"objectType": "Thermostat", "position": {"x": 0.36, "y": 1.45, "z": 1.40}, "size": {"x": 0.02, "y": 0.02, "z": 0.02}}}
EXTRA_TYPES = {"hw_hood": ("ExhaustHood", {"x": 0.75, "y": 0.38, "z": 0.5}), "hw_speaker_living": ("SmartSpeaker", {"x": 0.1, "y": 0.17, "z": 0.1}),
               "hw_speaker_kitchen": ("SmartSpeaker", {"x": 0.1, "y": 0.17, "z": 0.1})}
if WITH_EXTRAS:
    _bed["state"].update(H.DEFAULT)
# night is the blinds closed and one render per frame, no composite (HW_NIGHT=1 keeps the old
# two-render composite for comparison only)

# ------------------------------------------------------------------ start on the b92 build
_make = tc.make_controller


def _make_controller(mode, *a, **kw):
    lab._patch_unity_args()
    if os.environ.get("HW_EXE"):
        kw.setdefault("local_executable_path", os.environ["HW_EXE"])
    return _make(mode, *a, **kw)


tc.make_controller = _make_controller


# ------------------------------------------------------------------ the bedroom state, applied without renders
def _step(**kw):
    return base._state["c"].step(renderImage=False, **kw)


def _apply(st: dict, extras: bool = True) -> None:
    """``bedroom.apply`` with only the changes since the last state, every step without a render. ``extras`` False: the house extras are left as they are (all their variants enabled until the reset's last spawn: on
 our 5.0.0 build a SpawnAsset drops every disabled object)."""
    st = dict(B.DEFAULT, **st)
    cur = _bed["applied"] or {}
    if WITH_EXTRAS and extras:
        st = dict(H.DEFAULT, **st)
        if cur.get("hood") != st["hood"]:
            for s in H.STATES_HOOD:
                _step(action="EnableObject" if st["hood"] == s else "DisableObject", objectId=f"hw_hood_{s}")
            for k, oid in enumerate(H.LIGHTS):
                _step(action="ToggleObjectOn" if k < H.LIGHT_N[st["hood"]] else "ToggleObjectOff", objectId=oid, forceAction=True)
        for key in ("speaker_living", "speaker_kitchen"):
            if cur.get(key) != st[key]:
                for s in H.STATES_SPK:
                    _step(action="EnableObject" if st[key] == s else "DisableObject", objectId=f"hw_{key}_{s}")
    if cur.get("cord") != st["cord"]:
        for s in ("unplugged", "plugged"):
            _step(action="EnableObject" if st["cord"] == s else "DisableObject", objectId=f"hw_cord_{s}")
    if cur.get("speaker") != st["speaker"]:
        for s in ("off", "idle", "playing"):
            _step(action="EnableObject" if st["speaker"] == s else "DisableObject", objectId=f"hw_speaker_{s}")
    for lamp, key, boosters, table in (("hw_bedside_lamp", "bedside", B.BEDSIDE_BOOSTERS, RT.LEVEL_BOOSTERS),
                                       ("hw_corner_lamp", "corner", B.CORNER_BOOSTERS, RT.FAR_LEVEL_BOOSTERS)):
        if cur.get(key) == st[key]:
            continue
        lv = int(st[key])
        n = table[lv]
        _step(action="ToggleObjectOn" if lv > 0 else "ToggleObjectOff", objectId=lamp, forceAction=True)
        for k, b in enumerate(boosters):
            want = lv > 0 and k < n
            was = cur.get(key) is not None and int(cur[key]) > 0 and k < table[int(cur[key])]
            if want != was or cur.get(key) is None:
                _step(action="ToggleObjectOn" if want else "ToggleObjectOff", objectId=b, forceAction=True)
    _bed["applied"] = dict(st) if (extras or not WITH_EXTRAS) else dict({k: v for k, v in st.items() if k not in EXTRA_KEYS},
                                                                     **{k: None for k in EXTRA_KEYS})


def state_from_items(items: list, st: dict) -> dict:
    """The bedroom state the overlay rows ask for (pure; tests call it)."""
    out = dict(st)
    for it in items or []:
        oid = it.get("object_id")
        if it.get("type") == "light_level" and oid in LAMPS:
            out[LAMPS[oid]] = int(it.get("level") or 0) if it.get("lit") else 0
            if oid == "hw_bedside_lamp" and "plugged" in it:
                out["cord"] = "plugged" if it["plugged"] else "unplugged"
        if it.get("ring") and oid == SPEAKER_ID:
            out["speaker"] = "playing" if it.get("playing") else "idle" if it.get("on") else "off"
        if it.get("type") == "device_state" and oid in EXTRAS:  # the hood's speed, an extra speaker's ring
            out[EXTRAS[oid][0]] = str(it.get("state") or "off")
    if out.get("cord") == "unplugged":
        out["bedside"] = 0  # a lamp without power stays dark (BEDROOM.md)
    return out


# ------------------------------------------------------------------ commands
def cmd_reset(req: dict) -> dict:
    c = base._state["c"]
    if WITH_EXTRAS:  # the hood's assets load in the bedroom's one Procedural visit (house_extras.setup_all)
        for a in H.HOOD_ASSETS:
            if a not in B.ASSETS:
                B.ASSETS.append(a)
    info = B.setup(c, night=False)  # no night effect (no blinds, no scene-light change); assets in, spawned
    if WITH_EXTRAS:
        info["extras"] = _spawn_extras(c)
    base._state["pending"] = None
    if base._state.get("quality"):
        c.step(action="ChangeQuality", quality=str(base._state["quality"]))
    _bed["applied"] = None
    _apply(_bed["state"], extras=False)
    _bed["ready"] = True
    if STANDING:  # she walks the house (the floor grid, standing eye height), read before any pose
        reach = list(c.step(action="GetReachablePositions").metadata.get("actionReturn") or [])
    else:
        reach = [{"x": float(x), "y": SEAT_Y, "z": float(z)} for (x, z, _yaw, _hz) in B.SEATS.values()]
        reach = [dict(t) for t in {(r["x"], r["z"]): r for r in reach}.values()]
    base._state["reachable"] = reach
    warm = _warm_up(c)
    c.step(action="Pass")
    return {"ok": True, "steps": [], "objects": base._objects(), "reachable": reach,
            "bedroom": {k: v for k, v in info.items() if k != "spawn"}, "spawned": {k: bool((v or {}).get("ok")) for k, v in (info.get("spawn") or {}).items()}, "warm_up_s": warm}


WARM_STATES = [{"speaker": "playing", "cord": "plugged", "bedside": 3, "corner": 3}, {"speaker": "idle", "cord": "plugged", "bedside": 1, "corner": 1},
               {"speaker": "off", "cord": "unplugged", "bedside": 0, "corner": 0}]


def _spawn_extras(c) -> dict:
    """house_extras.setup_all's spawns after the bedroom's, every variant enabled while anything spawns (the
 bedroom's switched variants too: a SpawnAsset on 5.0.0 drops disabled objects); the variants are switched by
 ``_apply`` once the reset's last spawn is done (the plug motion's props spawn after this reset)."""
    for oid in ("hw_cord_unplugged", "hw_cord_plugged", "hw_speaker_off", "hw_speaker_idle", "hw_speaker_playing"):
        _step(action="EnableObject", objectId=oid)
    sp = {}
    for dev, states in (("hw_hood", H.STATES_HOOD), ("hw_speaker_living", H.STATES_SPK), ("hw_speaker_kitchen", H.STATES_SPK)):
        p = H.PLACE[dev]
        for s in states:
            sp[f"{dev}_{s}"] = RT.spawn(c, p["asset"].format(state=s), f"{dev}_{s}", p["pos"], p["yaw"]).get("ok")
    L = H.PLACE["hw_hood_light"]
    for oid in H.LIGHTS:
        sp[oid] = RT.spawn(c, L["asset"], oid, L["pos"], 0.0, hide=True).get("ok")
    return {"spawned": all(sp.values()), "failed": [k for k, v in sp.items() if not v]}


def _warm_up(c) -> float:
    """Render every variant (speaker playing, idle, off; cord in and out; lamps lit and dark) once from each seat: Unity
 compiles a shader the first time it draws a material under a new light set, a 3 s frame mid call otherwise (the
 first offline call: 3.2 s at the music's start). Leaves the call's state applied."""
    import time as _t

    t0 = _t.time()
    for st in WARM_STATES:
        _apply(st, extras=False)
        for (x, z, yaw, hz) in B.SEATS.values():
            base._step_pose({"x": x, "y": SEAT_Y, "z": z, "yaw": yaw, "horizon": hz, "force": True}, True)
    if WITH_EXTRAS:  # each extra's variants once from the kitchen and the living room, then all enabled again
        y = (base._state.get("reachable") or [{"y": 0.9}])[0]["y"] - 0.08
        for st in ({"hood": "high", "speaker_living": "playing", "speaker_kitchen": "playing"},
                   {"hood": "low", "speaker_living": "idle", "speaker_kitchen": "idle"},
                   {"hood": "off", "speaker_living": "off", "speaker_kitchen": "off"}):
            _apply(dict(_bed["state"], **st))
            for (x, z, yaw, hz) in ((2.4, -2.25, 0.0, 20.0), (1.6, -2.3, 30.0, 25.0), (2.5, 0.75, 5.0, 15.0)):
                base._step_pose({"x": x, "y": y, "z": z, "yaw": yaw, "horizon": hz, "force": True}, True)
        for dev, (_k, states) in EXTRAS.items():
            for s in states:
                _step(action="EnableObject", objectId=f"{dev}_{s}")
        _bed["applied"] = dict(_bed["applied"] or {}, **{k: None for k in EXTRA_KEYS})
    _apply(_bed["state"], extras=False)
    return round(_t.time() - t0, 1)


_objects0 = base._objects


def _objects(types=None) -> list:
    rows = _objects0(types)
    if types and "SmartSpeaker" not in types:
        return rows
    meta = base._state["c"].last_event.metadata["objects"]
    var = [o for o in meta if str(o.get("objectId", "")).startswith("hw_speaker_")]
    vis = any(o.get("visible") for o in var)
    p = dict(B.S.PLACE["hw_speaker"]["pos"])
    rows.append({"objectId": SPEAKER_ID, "objectType": "SmartSpeaker", "position": p, "center": dict(p, y=p["y"] + 0.085),
                 "size": {"x": 0.1, "y": 0.17, "z": 0.1}, "toggleable": True, "isToggled": _bed["state"].get("speaker") != "off",
                 "openable": False, "isOpen": False, "openness": 0.0, "isCooked": False, "isBroken": False,
                 "parentReceptacles": None, "controlledObjects": None, "visible": vis, "distance": None})
    return rows


_objects1 = _objects


def _objects_with_assets(types=None) -> list:
    """plus the house extras (one row per device at its pivot, visible when its shown variant is) and the
 thermostat's virtual row (an app: never visible)."""
    rows = _objects1(types)
    meta = base._state["c"].last_event.metadata["objects"]
    if WITH_EXTRAS:
        for dev, (key, _states) in EXTRAS.items():
            ot, size = EXTRA_TYPES[dev]
            if types and ot not in types:
                continue
            p = dict(H.PLACE[dev]["pos"])
            c3 = H.PLACE[dev]["center"]
            vis = any(o.get("visible") for o in meta if str(o.get("objectId", "")).startswith(dev + "_") and o.get("isActive", True) is not False)
            rows.append({"objectId": dev, "objectType": ot, "position": p, "center": {"x": c3[0], "y": c3[1], "z": c3[2]}, "size": dict(size),
                         "toggleable": True, "isToggled": (_bed["state"].get(key) or "off") != "off", "openable": False, "isOpen": False,
                         "openness": 0.0, "isCooked": False, "isBroken": False, "parentReceptacles": None, "controlledObjects": None,
                         "visible": vis, "distance": None})
    for oid, v in VIRTUAL.items():
        if types and v["objectType"] not in types:
            continue
        rows.append({"objectId": oid, "objectType": v["objectType"], "position": dict(v["position"]), "center": dict(v["position"]),
                     "size": dict(v["size"]), "toggleable": True, "isToggled": False, "openable": False, "isOpen": False, "openness": 0.0,
                     "isCooked": False, "isBroken": False, "parentReceptacles": None, "controlledObjects": None, "visible": False,
                     "distance": None})
    return rows


base._objects = _objects_with_assets
_act0 = base.cmd_act


def cmd_act(req: dict) -> dict:
    oid = str(req.get("objectId") or "")
    if oid.startswith("hw_") or req.get("op") not in base.ACT_OPS:
        return {"ok": True, "error": "", "bedroom": "the state arrives with set_overlay"}
    return _act0(req)


def cmd_set_overlay(req: dict) -> dict:
    items = list(req.get("items") or [])
    _bed["state"] = state_from_items(items, _bed["state"])
    if _bed["ready"]:
        _apply(_bed["state"])
    base._state["overlay"] = []  # every cue is a THOR object here
    return {"ok": True, "n": 0, "bedroom": dict(_bed["state"])}


def cmd_bedroom(req: dict) -> dict:
    """The bedroom state now (tests, checks)."""
    return {"ok": True, "state": dict(_bed["state"]), "applied": dict(_bed["applied"] or {}), "night": _bed["night"]}


_with_overlay0 = base._with_overlay


def _with_overlay(e, arr, cam: dict, fov: float):
    """The night composite: the frame as rendered (the state) and a second render of the same pose with every light
 source off; nothing is drawn."""
    if not _bed["night"] or not _bed["ready"]:
        return arr
    st = dict(_bed["state"])
    _apply(dict(st, **DARK))
    amb = base._state["c"].step(action="Pass").frame.copy()
    _apply(st)
    return RT.night_frame(arr, amb, NIGHT_K)


base._with_overlay = _with_overlay


base.CMDS.update({"reset": cmd_reset, "act": cmd_act, "set_overlay": cmd_set_overlay, "bedroom": cmd_bedroom})

# the robot hand's plug-in motion (src/pointer/plug_sidecar.py, docs/POINTER.md "Plug motion"):
# its props load with the bedroom's assets, spawn after each reset, and ``render``/``pose`` take ``plug_motion``
if os.environ.get("HW_PLUG_MOTION", "1") != "0":  # HW_PLUG_MOTION=0: without it (comparisons)
    from pointer import plug_sidecar  # noqa: E402

    plug_sidecar.install(sys.modules[__name__])

if __name__ == "__main__":
    sys.exit(base.main())
