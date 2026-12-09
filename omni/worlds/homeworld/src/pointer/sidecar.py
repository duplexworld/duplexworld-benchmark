# pointer robot_hand: the AI2-THOR sidecar with the robot hand in the scene (wraps src/sim/thor_sidecar_main.py, unchanged)
"""The sidecar (``src/sim/thor_sidecar_main.py``) plus the robot hand as a THOR object. Run it exactly like the sidecar, with the homeworld interpreter; ``ThorSidecarClient(main=SIDECAR_HAND)`` (``pointer.live.RobotHandWorld``)
starts it:

 <thor_python> -s -u src/pointer/sidecar.py

Every command works as before. Added:

| cmd or key | what |
|---|---|
| start ``robot_hand: true`` | after the start, load the hand meshes: the ``Procedural`` scene (it holds the asset database our 5.0.0 build needs), ``CreateObjectPrefab`` for the right and the left hand, back to the call's scene |
| reset | as before, then both hands spawned and parked below the floor (a reset clears spawned objects) |
| hand_set | ``position``, ``rotation`` (``pointer.hand.hand_world``), ``side`` R or L, ``hidden``: teleport that hand there (kinematic) and park the other; nothing moves when the pose has not changed |
| render, pose with path: ``hand`` | a ``hand_set`` dict applied in the step before the picture, so the hand of this very frame is in it |
| hand_info | loaded, spawned, the last hand set |
| render, pose with path: ``hand_mask: true`` | ``hand_mask`` {px, box, tip, share} of this picture (needs segmentation; tests and checks only) |

The hands never show up in ``objects``, ``render`` ``objects``, ``reset`` ``objects`` or ``place`` ``objects`` (they are
the user's own body, not a device). Nothing listens on a port (as the sidecar).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[1]
sys.path.insert(0, str(WORLD / "src" / "sim"))
sys.path.insert(0, str(WORLD / "src"))

import thor_sidecar_main as base  # noqa: E402  (keeps the real fd 1 for replies, as when run directly)

ASSET_DIR = Path(os.environ.get("POINTER_ASSETS", str(WORLD / "data" / "pointer" / "robot_hand")))
HAND_IDS = {"R": "PointerHand_R", "L": "PointerHand_L"}
ASSET_IDS = {"R": "pointer_robot_hand_R", "L": "pointer_robot_hand_L"}
PARK = {"x": 0.0, "y": -20.0, "z": 0.0}
_hand: dict = {"loaded": False, "spawned": False, "last": None, "where": {}}


def _is_hand(o: dict) -> bool:
    return str(o.get("objectId", "")).startswith("PointerHand_")


# the hands are never a device: filter them from every object list the sidecar returns
_objects0 = base._objects
_view_rows0 = base._view_rows


def _objects(types=None) -> list:
    return [o for o in _objects0(types) if not _is_hand(o)]


def _view_rows(objs: list, cam: dict, fov: float) -> list:
    return _view_rows0([o for o in objs if not _is_hand(o)], cam, fov)


base._objects = _objects
base._view_rows = _view_rows


def prefab_kw(asset: dict) -> dict:
    """objathor's asset dict (CreateRuntimeAsset) to the 5.0.0 build's CreateObjectPrefab arguments."""
    kw = {k: asset[k] for k in ("vertices", "normals", "name", "triangles", "uvs", "colliders", "physicalProperties", "visibilityPoints",
                                "annotations", "receptacleCandidate") if k in asset}
    kw["texturePath"] = asset.get("albedoTexturePath") or str(ASSET_DIR / "robot_hand_albedo.png")
    return kw


def _create(c) -> dict:
    """Both hand meshes into the asset database (it survives scene loads); the caller loads the call's scene after."""
    out = {}
    c.reset(scene="Procedural")
    for side in ("R", "L"):
        asset = json.loads((ASSET_DIR / f"robot_hand_{side}.json").read_text(encoding="utf-8"))
        asset["albedoTexturePath"] = str(ASSET_DIR / "robot_hand_albedo.png")
        try:
            e = c.step(action="CreateObjectPrefab", **prefab_kw(asset))
        except ValueError:  # a build that knows only objathor's name
            e = c.step(action="CreateRuntimeAsset", asset=asset)
        out[side] = bool(e.metadata["lastActionSuccess"]) or (e.metadata.get("errorMessage") or "")[:200]
    return out


def _spawn() -> dict:
    c = base._state["c"]
    out = {}
    for side in ("R", "L"):
        e = c.step(action="SpawnAsset", assetId=ASSET_IDS[side], generatedId=HAND_IDS[side], position=PARK,
                   rotation={"x": 0, "y": 0, "z": 0}, renderImage=False)
        out[side] = bool(e.metadata["lastActionSuccess"]) or (e.metadata.get("errorMessage") or "")[:200]
    _hand["spawned"] = all(v is True for v in out.values())
    _hand["where"] = {"R": dict(PARK), "L": dict(PARK)}
    _hand["last"] = None
    return out


def _move(side: str, pos: dict, rot: dict) -> bool:
    key = json.dumps([pos, rot], sort_keys=True)
    if _hand["where"].get(side) == key:
        return True
    e = base._state["c"].step(action="TeleportObject", objectId=HAND_IDS[side], position=pos, rotation=rot, forceAction=True,
                              forceKinematic=True, renderImage=False)
    ok = bool(e.metadata["lastActionSuccess"])
    _hand["where"][side] = key if ok else None
    return ok


def apply_hand(h: dict | None) -> dict:
    """Pose the hands for the next picture: ``h`` from ``pointer.hand.hand_state`` (or None: both down)."""
    if not _hand["spawned"]:
        return {"ok": False, "error": "robot hand not loaded (start with robot_hand: true)"}
    t0 = time.perf_counter()
    h = h or {"hidden": True}
    side = h.get("side") or "R"
    ok = True
    if h.get("hidden"):
        for s in ("R", "L"):
            ok &= _move(s, dict(PARK), {"x": 0.0, "y": 0.0, "z": 0.0})
    else:
        other = "L" if side == "R" else "R"
        ok &= _move(other, dict(PARK), {"x": 0.0, "y": 0.0, "z": 0.0})
        ok &= _move(side, {k: float(h["position"][k]) for k in "xyz"}, {k: float(h["rotation"][k]) for k in "xyz"})
    _hand["last"] = {k: h.get(k) for k in ("side", "s", "hidden", "device", "tip_px", "position", "rotation")}
    return {"ok": bool(ok), "hand_s": round(time.perf_counter() - t0, 3)}


# ---------------------------------------------------------------- the wrapped commands
def cmd_start(req: dict) -> dict:
    out = base.cmd_start(req)
    if req.get("robot_hand") and out.get("ok") and not _hand["loaded"]:
        c = base._state["c"]
        t0 = time.time()
        made = _create(c)
        c.reset(scene=base._state.get("scene") or "ArchitecTHOR-Test-03")
        if base._state.get("quality"):
            c.step(action="ChangeQuality", quality=str(base._state["quality"]))
        _hand["loaded"] = all(v is True for v in made.values())
        out["robot_hand"] = {"created": made, "s": round(time.time() - t0, 2)}
        if _hand["loaded"]:
            out["robot_hand"]["spawned"] = _spawn()
            out["robot_hand"]["warm_s"] = _warm()
    return out


def _warm() -> list:
    """Draw each hand once in front of the camera, then park it: Unity compiles the hand's shader variants now, not in
 the first pointing frame of the call (a new material under the room's lights costs a 3 to 4 s frame on llvmpipe,
 the reason for the ``warmup`` command)."""
    from pointer.hand import CAMERA_DY, basis, hand_world

    c = base._state["c"]
    m = c.last_event.metadata
    a = m["agent"]
    cam = {"x": a["position"]["x"], "y": a["position"]["y"] + CAMERA_DY, "z": a["position"]["z"], "yaw": a["rotation"]["y"],
           "horizon": a.get("cameraHorizon") or 0.0}
    f, _, _ = basis(cam["yaw"], cam["horizon"])
    tgt = (cam["x"] + 2 * f[0], cam["y"] + 2 * f[1], cam["z"] + 2 * f[2])
    times = []
    for side in ("R", "L"):
        h = hand_world(cam, tgt, 1.0, side, base._state["width"], base._state["height"], base._state["fov"])
        t0 = time.perf_counter()
        c.step(action="TeleportObject", objectId=HAND_IDS[side], position=h["position"], rotation=h["rotation"], forceAction=True,
               forceKinematic=True, renderImage=True)
        times.append(round(time.perf_counter() - t0, 3))
        _hand["where"][side] = None  # moved behind _move's back: park it for real
        _move(side, dict(PARK), {"x": 0.0, "y": 0.0, "z": 0.0})
    return times


def cmd_reset(req: dict) -> dict:
    out = base.cmd_reset(req)
    if _hand["loaded"]:
        out["robot_hand_spawned"] = _spawn()
        out["objects"] = _objects()  # the hands, spawned after the base read the rows, never listed
    return out


def hand_mask() -> dict:
    """Where the hand lies in the picture just rendered (needs start with segmentation): its pixel count, box and
 fingertip, the hand pixel farthest along the finger's direction in the picture (from the arm's entry point,
 ``pointer.hand.entry_px``, toward the tip). For the tests and the demo's check, never sent to the assistant."""
    import numpy as np

    from pointer.hand import entry_px

    last = _hand.get("last") or {}
    if last.get("hidden") or not last.get("side"):
        return {"px": 0}
    e = base._state["c"].last_event
    masks = getattr(e, "instance_masks", None) if base._state.get("segmentation") else None
    hid = HAND_IDS[last["side"]]
    m = masks.get(hid) if masks is not None and hid in masks else None
    if m is None and base._state.get("segmentation"):  # ai2thor leaves a spawned object out of instance_masks: its colour, then
        seg = getattr(e, "instance_segmentation_frame", None)
        col = next((k for k, v in (getattr(e, "color_to_object_id", None) or {}).items() if v == hid), None)
        if seg is not None and col is not None:
            m = np.all(seg == np.array(col, dtype=seg.dtype)[None, None, :], axis=2)
    if m is None or not m.any():
        return {"px": 0}
    ys, xs = np.nonzero(m)
    W, H = int(m.shape[1]), int(m.shape[0])
    tp = last.get("tip_px") or [W / 2, H / 2]
    ex, ey = entry_px(last["side"], tp, W, H)
    g = np.array([tp[0] - ex, tp[1] - ey], dtype=np.float64)
    g /= max(1e-9, float(np.hypot(*g)))
    k = int(np.argmax(xs * g[0] + ys * g[1]))
    return {"px": int(m.sum()), "box": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())], "tip": [int(xs[k]), int(ys[k])],
            "share": round(float(m.sum()) / (W * H), 4)}


def cmd_render(req: dict) -> dict:
    hr = apply_hand(req.get("hand")) if "hand" in req else None
    out = base.cmd_render(req)
    if hr is not None:
        out["hand"] = hr
    if req.get("hand_mask"):
        out["hand_mask"] = hand_mask()
    return out


def cmd_pose(req: dict) -> dict:
    hr = apply_hand(req.get("hand")) if ("hand" in req and req.get("path")) else None
    out = base.cmd_pose(req)
    if hr is not None:
        out["hand"] = hr
    if req.get("hand_mask") and req.get("path"):
        out["hand_mask"] = hand_mask()
    return out


def cmd_hand_set(req: dict) -> dict:
    return apply_hand(req)


def cmd_hand_info(req: dict) -> dict:
    return {"ok": True, "loaded": _hand["loaded"], "spawned": _hand["spawned"], "last": _hand["last"]}


base.CMDS.update({"start": cmd_start, "reset": cmd_reset, "render": cmd_render, "pose": cmd_pose, "hand_set": cmd_hand_set,
                  "hand_info": cmd_hand_info})


if __name__ == "__main__":
    sys.exit(base.main())
