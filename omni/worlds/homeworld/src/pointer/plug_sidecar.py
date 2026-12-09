# plug motion, the THOR side: the props loaded with the bedroom, spawned, and posed before each picture
"""Installed into the bedroom sidecar (``src/sim/bedroom_sidecar.py`` calls ``install(module)``); it runs in the
THOR-side process (homeworld env), never in the harness.

- The six props of ``data/pointer/plug_props/`` (``scripts/pointer/plug_props_blender.py``) are created in the
 procedural asset database in the same visit to the ``Procedural`` scene as the bedroom's own assets
 (``assets.runtime.load`` wrapped), and spawned after every reset, parked under the floor (the hands, the arm, the
 plug, the fixed part of the cord), and the ``TAIL_K`` baked shapes of the moving cord, spawned in place and switched
 off; then drawn once in view so their shaders are compiled.
- ``render`` and ``pose`` (with ``path``) take ``plug_motion``: ``pointer.plug_motion.state_at`` of that moment (or
 None). Each prop goes to its pose or back under the floor (only the ones that moved are teleported), and the baked
 cords are switched to what the motion says (``unplugged``, ``dynamic``: both hidden, ``plugged``). When the motion is
 over (None), the bedroom's own cord state is put back.
- The props never show up in object lists.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

PROPS = Path(__file__).resolve().parents[2] / "data" / "pointer" / "plug_props"
TAIL_K = 36  # pointer.plug_motion.TAIL_K
TAIL_IDS = [f"plug_tail_{k:02d}" for k in range(TAIL_K)]
NAMES = ("plug_hand_open", "plug_hand_pinch", "plug_arm", "plug_plug", "plug_cord_common") + tuple(TAIL_IDS)
VARIANTS = ["hw_cord_unplugged", "hw_cord_plugged", "hw_speaker_off", "hw_speaker_idle", "hw_speaker_playing"]  # the bedroom's
SINGLE = {"hand_open": "plug_hand_open", "hand_pinch": "plug_hand_pinch", "arm": "plug_arm", "plug": "plug_plug"}
ZERO = {"x": 0.0, "y": 0.0, "z": 0.0}
_st: dict = {"where": {}, "cords": None, "override": False, "spawned": False, "tail": None, "fade": None}


def park(k: int) -> dict:
    return {"x": 30.0 + 0.3 * (k % 30), "y": -8.0, "z": 30.0 + 0.3 * (k // 30)}


def _create(c, prefab_kw) -> dict:
    out = {}
    tex = str(PROPS / "plug_props_albedo.png")
    for n in NAMES:
        a = json.loads((PROPS / f"{n}.json").read_text())
        a["albedoTexturePath"] = tex
        try:
            e = c.step(action="CreateObjectPrefab", **prefab_kw(a))
        except ValueError:
            e = c.step(action="CreateRuntimeAsset", asset=a)
        out[n] = bool(e.metadata["lastActionSuccess"]) or (e.metadata.get("errorMessage") or "")[:160]
    return out


def install(bed) -> None:
    """``bed``: the bedroom sidecar module (its ``base``, ``RT``, ``_step``, ``_apply``, ``_bed``)."""
    base, RT = bed.base, bed.RT
    load0 = RT.load

    def load(c, dirs, scene):
        out = load0(c, dirs, "Procedural")  # the bedroom's assets; the visit ends in the Procedural scene
        out["plug_props"] = _create(c, RT.prefab_kw)
        c.reset(scene=scene)
        return out

    RT.load = load
    objects0 = base._objects

    def objects(types=None):
        return [o for o in objects0(types) if not str(o.get("objectId", "")).startswith("plug_")]

    base._objects = objects
    view0 = base._view_rows
    base._view_rows = lambda objs, cam, fov: view0([o for o in objs if not str(o.get("objectId", "")).startswith("plug_")], cam, fov)

    def move(oid: str, pose, k: int) -> None:
        pos = {a: float(pose["position"][a]) for a in "xyz"} if pose else park(k)
        rot = {a: float(pose["rotation"][a]) for a in "xyz"} if pose else dict(ZERO)
        key = json.dumps([pos, rot])
        if _st["where"].get(oid) == key:
            return
        e = base._state["c"].step(action="TeleportObject", objectId=oid, position=pos, rotation=rot, forceAction=True, forceKinematic=True,
                                  renderImage=False)
        _st["where"][oid] = key if e.metadata["lastActionSuccess"] else None

    def cords(want: str) -> None:
        if _st["cords"] == want:
            return
        for s in ("unplugged", "plugged"):
            bed._step(action="EnableObject" if want == s else "DisableObject", objectId=f"hw_cord_{s}")
        _st["cords"] = want
        _st["override"] = True

    def tail(k) -> None:
        """Show baked cord shape k (None: none): one EnableObject, one DisableObject."""
        if _st["tail"] == k:
            return
        if _st["tail"] is not None:
            bed._step(action="DisableObject", objectId=TAIL_IDS[_st["tail"]])
        if k is not None:
            bed._step(action="EnableObject", objectId=TAIL_IDS[int(k)])
        _st["tail"] = k

    def fade_in(frac) -> None:
        """The bedside lamp fades up over plug_motion.RAMP_S after the seat instead of the whole picture jumping in
 brightness (review). Our 5.0.0 build cannot change a light's intensity or range (SetLights takes no
 arguments there), so a frame inside the fade is two renders of the same pose, the lamp off and the lamp on,
 mixed by ``frac`` (``_with_overlay`` below); outside the fade, one render as always."""
        _st["fade"] = None if frac is None else max(0.0, min(1.0, float(frac)))

    def apply(state) -> dict:
        if not _st["spawned"]:
            return {"ok": False, "error": "plug props not spawned"}
        t0 = time.perf_counter()
        fade_in(None if state is None else state.get("lamp_ramp"))
        if state is None:
            for k, oid in enumerate(list(SINGLE.values()) + ["plug_cord_common"]):
                move(oid, None, k)
            tail(None)
            if _st["override"]:  # the bedroom's own cord state again
                _st["override"], _st["cords"] = False, None
                if bed._bed.get("applied"):
                    bed._bed["applied"]["cord"] = None
                    bed._apply(bed._bed["state"])
            return {"ok": True, "s": round(time.perf_counter() - t0, 3)}
        for k, (key, oid) in enumerate(SINGLE.items()):
            move(oid, state.get(key), k)
        piv = _st["common_pivot"]
        move("plug_cord_common", {"position": piv, "rotation": dict(ZERO)} if state.get("common") else None, 10)
        tail(state.get("tail"))
        cords(state.get("cord") or "unplugged")
        return {"ok": True, "s": round(time.perf_counter() - t0, 3), "phase": state.get("phase"), "tail": state.get("tail")}

    reset0 = base.CMDS["reset"]

    def cmd_reset(req: dict) -> dict:
        out = reset0(req)
        c = base._state["c"]
        meta = json.loads((PROPS / "plug_props_meta.json").read_text())
        p = meta["plug_cord_common"]["pivot"]
        _st["common_pivot"] = {"x": float(p[0]), "y": float(p[1]), "z": float(p[2])}
        _st.update(where={}, cords=None, override=False, tail=None, fade=None)
        # On our 5.0.0 build a SpawnAsset drops every object that is disabled at that moment from the scene (they
        # vanish from the metadata and cannot be enabled again; found the speaker's idle and playing
        # variants and the plugged cord were gone). So the bedroom's variants are switched on for the spawns, every
        # prop is spawned enabled, and only then are the cord shapes and the bedroom's variants switched off again.
        for oid in VARIANTS:
            bed._step(action="EnableObject", objectId=oid)
        sp = {}
        for k, oid in enumerate(list(SINGLE.values()) + ["plug_cord_common"]):
            sp[oid] = RT.spawn(c, oid, oid, park(k)).get("ok")
        for oid in TAIL_IDS:  # every shape where it belongs (its pivot is A), switched off until its frame
            sp[oid] = RT.spawn(c, oid, oid, dict(_st["common_pivot"])).get("ok")
        for oid in TAIL_IDS:
            bed._step(action="DisableObject", objectId=oid)
        if bed._bed.get("applied") is not None:
            bed._bed["applied"] = None
            bed._apply(bed._bed["state"])
        listed = {o["objectId"] for o in c.last_event.metadata["objects"]}
        sp.update({f"listed:{oid}": oid in listed for oid in VARIANTS + [TAIL_IDS[0], TAIL_IDS[-1]]})
        _st["spawned"] = all(sp.values())
        out["plug_props"] = {"spawned": _st["spawned"], "failed": [k for k, v in sp.items() if not v], "warm_s": _warm(c)}
        out["objects"] = base._objects()
        return out

    def _warm(c) -> float:
        """Every prop once in front of the camera (one render), then parked: their shaders compile now."""
        t0 = time.perf_counter()
        m = c.last_event.metadata
        cam = m.get("cameraPosition") or {}
        a = m["agent"]
        import math

        yw, h = math.radians(a["rotation"]["y"]), math.radians(a.get("cameraHorizon") or 0.0)
        f = (math.sin(yw) * math.cos(h), -math.sin(h), math.cos(yw) * math.cos(h))
        for k, oid in enumerate(list(SINGLE.values()) + ["plug_cord_common"]):
            d = 0.8 + 0.05 * k
            pos = {"x": cam["x"] + f[0] * d, "y": cam["y"] + f[1] * d, "z": cam["z"] + f[2] * d}
            move(oid, {"position": pos, "rotation": dict(ZERO)}, k)
        tail(0)
        c.step(action="Pass")
        apply(None)
        _st["override"] = False
        return round(time.perf_counter() - t0, 2)

    overlay0 = base._with_overlay

    def with_overlay(e, arr, cam, fov):
        arr = overlay0(e, arr, cam, fov)
        f = _st.get("fade")
        st = dict(bed._bed["state"])
        if f is None or f >= 1.0 or not int(st.get("bedside") or 0) or not _st["spawned"]:
            return arr
        import numpy as np

        bed._apply(dict(st, bedside=0))  # the same pose with the lamp still dark
        off = base._state["c"].step(action="Pass").frame.astype(np.float32)
        bed._apply(st)
        mix = off * (1.0 - f) + np.asarray(arr, dtype=np.float32) * f
        return np.clip(mix + 0.5, 0, 255).astype(np.uint8)

    base._with_overlay = with_overlay
    render0, pose0 = base.CMDS["render"], base.CMDS["pose"]

    def cmd_render(req: dict) -> dict:
        pr = apply(req.get("plug_motion")) if "plug_motion" in req else None
        out = render0(req)
        if pr is not None:
            out["plug_motion"] = pr
        return out

    def cmd_pose(req: dict) -> dict:
        # her glasses leave the bed's seats (the bedroom's only reachable points) when she goes to the plug: every pose is
        # forced (the furniture is frozen, so nothing is pushed)
        req = dict(req, force=True)
        pr = apply(req.get("plug_motion")) if ("plug_motion" in req and req.get("path")) else None
        out = pose0(req)
        if pr is not None:
            out["plug_motion"] = pr
        return out

    def cmd_plug_info(req: dict) -> dict:
        return {"ok": True, "spawned": _st["spawned"], "cords": _st["cords"], "override": _st["override"]}

    base.CMDS.update({"reset": cmd_reset, "render": cmd_render, "pose": cmd_pose, "plug_info": cmd_plug_info})
