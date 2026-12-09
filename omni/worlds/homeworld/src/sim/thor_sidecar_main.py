# HomeWorld AI2-THOR sidecar, JSON lines on stdin and stdout, one Xvfb and one Controller (homeworld env)
"""The AI2-THOR side of HomeWorld, mirroring the CalcWorld OSWorld shim.

Run with the homeworld interpreter (never tau2av; config/world.yaml paths.thor_python), once per call, by
``sidecar.ThorSidecarClient``:

 <thor_python> -s -u src/sim/thor_sidecar_main.py

Each request is one JSON object on stdin, each reply one JSON object on stdout echoing ``id``. The real
fd 1 is kept for replies and fd 1 is pointed at stderr, so anything ai2thor or Unity prints goes to
stderr. Nothing listens on a port: Xvfb runs with -nolisten tcp and ai2thor uses a FIFO pair.

| cmd | input | output |
|---|---|---|
| start | width, height, visibilityDistance, scene, segmentation, depth (render the depth image so fault cues hide behind furniture); fieldOfView (or fov), quality, lp_threads, lazy_pose | ok, display, versions, fov, width, height, quality, scene |
| reset | scene, seed (None: no randomisation); randomize (default True when seed is given) | ok, objects, reachable |
| objects | types (optional) | objects |
| pose | x, y, z, yaw, horizon, force (default False); path, quality (render in the same step), lazy | ok, error, agent, camera; with path also the render fields |
| render | path, quality; fov, yaw, horizon (one image with a temporary lens and aim, restored after), with_objects; masks (object ids) | ok, path, sha256, width, height, mean; fov_applied, fov, objects; masks {id: px, box, top} (needs start with segmentation) |
| place | objectId, on (receptacle id or type), offset [dx, dz] | ok, error, position, rotation, on |
| set_overlay | items (overlay_draw.py items; [] clears) | ok, n; every later frame carries the cues (render, pose with path) |
| warmup | poses [{x, y, z, yaw, horizon}], on_ids, open_ids (rendered lit, then restored) | ok, n, s, slow, max_s |
| snapshot | rgb_path, mask_path, ids | ok, legend [{k, id, px}] (needs start with segmentation; harness only) |
| act | op, objectId, args | ok, error (always forceAction=True) |
| reachable | none | positions (cached at the last reset) |
| stop | none | ok, then the process exits |

Frames are written to ``path`` (inside the episode record dir) and only the path and sha go on the pipe.

``start`` defaults to ArchitecTHOR-Test-03, 1280x720, Ultra, vertical field of view 60, 16 render
threads and lazy poses. A lazy ``pose`` only stores the pose (no Unity step);
the next request that needs the camera there (render, snapshot, objects) teleports with
``renderImage=True`` in the same step, so a picture costs one Unity frame, not two. ``pose`` with ``path`` renders
at once. ``render`` with ``fov`` is an optical zoom: ChangeFOV, one frame at the given aim, the lens restored after.
``place`` moves an object onto a receptacle with SetObjectPoses, deterministically, so the live run and the replay build the same room.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PROTOCOL = "homeworld-thor-sidecar-1"
OBJ_FIELDS = (
    "objectId", "objectType", "position", "toggleable", "isToggled", "openable", "isOpen", "openness",
    "isCooked", "isBroken", "parentReceptacles", "controlledObjects", "visible", "distance",
)
ACT_OPS = frozenset({
    "ToggleObjectOn", "ToggleObjectOff", "OpenObject", "CloseObject", "PickupObject", "PutObject",
    "BreakObject", "DropHandObject",
})

_out = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)
_state: dict = {"c": None, "xp": None, "display": None, "pending": None, "lazy": False, "fov": 90.0, "width": 768, "height": 432}
CAMERA_DY = 0.675  # camera above the agent's y when standing (geometry.py)


def _reply(obj: dict) -> None:
    _out.write(json.dumps(obj) + "\n")
    _out.flush()


def _obj_row(o: dict) -> dict:
    row = {k: o.get(k) for k in OBJ_FIELDS}
    bb = o.get("axisAlignedBoundingBox") or {}
    row["center"] = bb.get("center") or o.get("position")
    row["size"] = bb.get("size")
    return row


def _objects(types=None) -> list:
    meta = _state["c"].last_event.metadata
    return [_obj_row(o) for o in meta["objects"] if not types or o["objectType"] in types]


def _pose_reply(e) -> dict:
    m = e.metadata
    return {"ok": bool(m["lastActionSuccess"]), "error": (m.get("errorMessage") or "")[:300],
            "agent": m["agent"]["position"], "rotation": m["agent"]["rotation"],
            "horizon": m["agent"].get("cameraHorizon"), "camera": m.get("cameraPosition")}


DEFAULTS = {"scene": "ArchitecTHOR-Test-03", "width": 1280, "height": 720, "fov": 60.0, "quality": "Ultra", "lp_threads": 16}


def cmd_start(req: dict) -> dict:
    import ai2thor
    import thor_common as tc

    if _state["c"] is not None:
        return {"ok": True, "already": True, "display": _state["display"], "fov": _state["fov"], "width": _state["width"],
                "height": _state["height"]}
    t0 = time.time()
    dflt = DEFAULTS
    width, height = int(req.get("width", dflt["width"])), int(req.get("height", dflt["height"]))
    scene = req.get("scene") or dflt["scene"]
    kw = {}
    fov = req.get("fieldOfView", req.get("fov", dflt.get("fov")))
    if fov is not None:
        kw["fieldOfView"] = float(fov)
    quality = req.get("quality", dflt.get("quality"))
    if quality:
        kw["quality"] = str(quality)
    threads = req.get("lp_threads", dflt.get("lp_threads"))
    if threads:
        os.environ["LP_NUM_THREADS"] = str(int(threads))
    c, xp = tc.make_controller("xvfb_mesa", width=width, height=height,
                               scene=scene, visibilityDistance=float(req.get("visibilityDistance", 8.0)),
                               server_timeout=float(req.get("server_timeout", 30.0)),
                               renderInstanceSegmentation=bool(req.get("segmentation", False)),
                               **({"renderDepthImage": True} if req.get("depth") else {}), **kw)
    _state["segmentation"] = bool(req.get("segmentation", False))
    _state["depth"] = bool(req.get("depth", False))
    _state.update(c=c, xp=xp, display=c.x_display if hasattr(c, "x_display") else None, fov=float(fov if fov is not None else 90.0),
                  width=width, height=height, lazy=bool(req.get("lazy_pose", True)), quality=quality, scene=scene, pending=None)
    if quality:
        c.step(action="ChangeQuality", quality=str(quality))  # explicit, as the probe did after launch
    commit = None
    try:
        commit = c._build.commit_id
    except Exception:
        pass
    return {"ok": True, "t_start_s": round(time.time() - t0, 2), "display": str(_state["display"]),
            "versions": {"ai2thor": ai2thor.__version__, "build_commit": commit, "protocol": PROTOCOL},
            "fov": _state["fov"], "width": width, "height": height, "quality": quality, "scene": scene, "lazy_pose": _state["lazy"],
            "lp_threads": os.environ.get("LP_NUM_THREADS")}


# ---------------------------------------------------------------- helpers: lazy pose, projection
def _teleport_kw(p: dict, render: bool) -> dict:
    kw = dict(action="TeleportFull", x=float(p["x"]), y=float(p["y"]), z=float(p["z"]),
              rotation={"x": 0, "y": float(p["yaw"]), "z": 0}, horizon=max(-30.0, min(60.0, float(p["horizon"]))),
              standing=True, renderImage=bool(render))
    if p.get("force"):
        kw["forceAction"] = True
    return kw


def _near_reach(x: float, z: float, tol: float = 0.35) -> bool:
    reach = _state.get("reachable") or []
    return not reach or any(abs(q["x"] - x) <= tol and abs(q["z"] - z) <= tol for q in reach)


def _step_pose(p: dict, render: bool):
    """TeleportFull to p; a refused teleport on the reachable grid is retried with forceAction (the walk is checked
 against the grid on the tau2 side; Chaikin corners may graze a collider)."""
    c = _state["c"]
    e = c.step(**_teleport_kw(p, render))
    if not e.metadata["lastActionSuccess"] and not p.get("force") and _near_reach(float(p["x"]), float(p["z"])):
        e = c.step(**_teleport_kw(dict(p, force=True), render))
    return e


def _flush(render: bool = False):
    """Apply a stored lazy pose. Returns the event when a step was taken, else None."""
    p = _state.get("pending")
    if p is None:
        return None
    _state["pending"] = None
    return _step_pose(p, render)


def _cam_pose() -> dict:
    p = _state.get("pending")
    if p is not None:
        return {"x": float(p["x"]), "y": float(p["y"]) + CAMERA_DY, "z": float(p["z"]), "yaw": float(p["yaw"]), "horizon": float(p["horizon"])}
    m = _state["c"].last_event.metadata
    cam = m.get("cameraPosition") or {}
    return {"x": cam.get("x"), "y": cam.get("y"), "z": cam.get("z"), "yaw": m["agent"]["rotation"]["y"],
            "horizon": m["agent"].get("cameraHorizon") or 0.0}


def _project(cam: dict, p: dict, fov: float, width: int, height: int):
    import math

    y, h = math.radians(cam["yaw"]), math.radians(cam["horizon"])
    f = (math.sin(y) * math.cos(h), -math.sin(h), math.cos(y) * math.cos(h))
    r = (math.cos(y), 0.0, -math.sin(y))
    u = (math.sin(y) * math.sin(h), math.cos(h), math.cos(y) * math.sin(h))
    d = (p["x"] - cam["x"], p["y"] - cam["y"], p["z"] - cam["z"])
    zc = sum(a * b for a, b in zip(d, f))
    if zc <= 1e-6:
        return None
    xc = sum(a * b for a, b in zip(d, r))
    yc = sum(a * b for a, b in zip(d, u))
    fy = (height / 2) / math.tan(math.radians(fov / 2))
    return (width / 2 + fy * xc / zc) / width, (height / 2 - fy * yc / zc) / height, zc


def _box_share(cam: dict, o: dict, fov: float, width: int, height: int):
    """Share of the frame covered by the projected bounding box, clipped to the frame (an upper bound on pixels)."""
    bb = o.get("axisAlignedBoundingBox") or {}
    pts = bb.get("cornerPoints")
    if not pts:
        return None
    uv = [_project(cam, {"x": q[0], "y": q[1], "z": q[2]}, fov, width, height) for q in pts]
    uv = [q for q in uv if q is not None]
    if not uv:
        return 0.0
    u0, u1 = max(0.0, min(q[0] for q in uv)), min(1.0, max(q[0] for q in uv))
    v0, v1 = max(0.0, min(q[1] for q in uv)), min(1.0, max(q[1] for q in uv))
    return round(max(0.0, u1 - u0) * max(0.0, v1 - v0), 5)


def _view_rows(objs: list, cam: dict, fov: float) -> list:
    import math

    rows = []
    w, h = _state["width"], _state["height"]
    for o in objs:
        bb = o.get("axisAlignedBoundingBox") or {}
        cen = bb.get("center") or o.get("position")
        uvd = _project(cam, cen, fov, w, h)
        row = {"objectId": o["objectId"], "objectType": o["objectType"], "isToggled": o.get("isToggled"), "isOpen": o.get("isOpen"),
               "toggleable": o.get("toggleable"), "openable": o.get("openable"), "center": cen,
               "distance": round(math.dist((cam["x"], cam["y"], cam["z"]), (cen["x"], cen["y"], cen["z"])), 3),
               "u": round(uvd[0], 4) if uvd else None, "v": round(uvd[1], 4) if uvd else None,
               "in_frame": bool(uvd and 0.0 <= uvd[0] <= 1.0 and 0.0 <= uvd[1] <= 1.0),
               "share": _box_share(cam, o, fov, w, h), "visible": o.get("visible")}
        rows.append(row)
    return rows


def cmd_reset(req: dict) -> dict:
    c = _state["c"]
    c.reset(scene=req["scene"])
    _state["pending"] = None
    if _state.get("quality"):
        c.step(action="ChangeQuality", quality=str(_state["quality"]))  # reset keeps the launch quality explicit
    seed = req.get("seed")
    steps = []
    if seed is not None and req.get("randomize", True):  # the client passes randomize False (natural materials)
        # fixed order (FEASIBILITY H2): the seeded spawn seeds Unity's Random, so the next two repeat
        for kw in ({"action": "InitialRandomSpawn", "randomSeed": int(seed), "forceVisible": False,
                    "numPlacementAttempts": 5, "placeStationary": True},
                   {"action": "RandomizeMaterials"}, {"action": "RandomizeLighting", "synchronized": True}):
            e = c.step(**kw)
            steps.append({"action": kw["action"], "ok": bool(e.metadata["lastActionSuccess"])})
    # read right after the reset: after a teleport off the navmesh GetReachablePositions returns None,
    # and TeleportFull does not reject positions outside the room, so the tau2 side checks poses against this
    e = c.step(action="GetReachablePositions")
    reach = e.metadata["actionReturn"] or []
    _state["reachable"] = reach
    return {"ok": True, "steps": steps, "objects": _objects(), "reachable": reach}


def cmd_pose(req: dict) -> dict:
    c = _state["c"]
    p = {k: float(req[k]) for k in ("x", "y", "z", "yaw", "horizon")}
    p["force"] = bool(req.get("force"))
    if req.get("path"):  # teleport and render in one Unity step
        _state["pending"] = None
        e = _step_pose(p, True)
        out = _pose_reply(e)
        out.update(_write_frame(e, req["path"], int(req.get("quality", 95)), cam={"x": p["x"], "y": p["y"] + CAMERA_DY, "z": p["z"], "yaw": p["yaw"], "horizon": p["horizon"]}))
        return out
    if req.get("lazy", _state.get("lazy")):  # store only; the next render teleports in its own step
        _state["pending"] = p
        return {"ok": True, "error": "", "deferred": True, "agent": {"x": p["x"], "y": p["y"], "z": p["z"]},
                "rotation": {"x": 0.0, "y": p["yaw"], "z": 0.0}, "horizon": p["horizon"],
                "camera": {"x": p["x"], "y": p["y"] + CAMERA_DY, "z": p["z"]}}
    kw = dict(action="TeleportFull", x=float(req["x"]), y=float(req["y"]), z=float(req["z"]),
              rotation={"x": 0, "y": float(req["yaw"]), "z": 0}, horizon=float(req["horizon"]),
              standing=True, renderImage=False)
    if req.get("force"):
        kw["forceAction"] = True
    return _pose_reply(c.step(**kw))


def _with_overlay(e, arr, cam: dict, fov: float):
    """Virtual fault cues (``set_overlay``) drawn on the frame at the projection of their 3D items; an item anchored
 to an object is drawn only while THOR reports that object visible. No items: the array is returned unchanged."""
    items = _state.get("overlay") or []
    if not items:
        return arr
    import numpy as np
    from PIL import Image
    import overlay_draw as od

    vis = {o["objectId"] for o in e.metadata["objects"] if o.get("visible")}
    cm = od.Camera(cam, cam["yaw"], cam["horizon"], fov, int(arr.shape[1]), int(arr.shape[0]))
    depth = getattr(e, "depth_frame", None) if _state.get("depth") else None  # metres along the optical axis: hides cues behind furniture
    return np.asarray(od.draw_items(Image.fromarray(arr), items, cm, vis, depth=depth))


def _write_frame(e, path: str, quality: int, cam: dict = None, fov: float = None) -> dict:
    from PIL import Image

    arr = _with_overlay(e, e.frame, cam or _cam_pose(), fov or _state["fov"])
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if path.lower().endswith(".png"):
        Image.fromarray(arr).save(path, format="PNG")
    else:
        Image.fromarray(arr).save(path, format="JPEG", quality=quality)
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    return {"path": path, "sha256": sha, "width": int(arr.shape[1]), "height": int(arr.shape[0]), "mean": round(float(arr.mean()), 3)}


def cmd_render(req: dict) -> dict:
    from PIL import Image

    c = _state["c"]
    if any(req.get(k) is not None for k in ("fov", "yaw", "horizon")):
        return _render_override(req)  # optical zoom or a temporary aim
    e = _flush(render=True)  # a lazy pose renders in its own teleport step
    if e is None:
        e = c.step(action="Pass")  # renders the current pose
    arr = _with_overlay(e, e.frame, _cam_pose(), _state["fov"])
    path = req["path"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.fromarray(arr).save(path, format="JPEG", quality=int(req.get("quality", 85)))
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    out = {"ok": True, "path": path, "sha256": sha, "width": int(arr.shape[1]), "height": int(arr.shape[0]),
           "mean": round(float(arr.mean()), 3)}
    if req.get("with_objects"):  # the read-out's metadata from the same step
        out["objects"] = _view_rows(e.metadata["objects"], _cam_pose(), _state["fov"])
        out["fov"] = _state["fov"]
    if req.get("masks"):  # where these objects' instance masks lie in this very frame (the glasses' pointing finger)
        out["masks"] = _mask_boxes(e, list(req["masks"]))
    return out


def _mask_boxes(e, ids: list) -> dict:
    """objectId -> {px, box [x0, y0, x1, y1], top [x, y] (the middle of the mask's top tenth)} for each id seen in the
 frame's instance masks; empty without segmentation (the caller falls back to a projection)."""
    import numpy as np

    masks = getattr(e, "instance_masks", None) if _state.get("segmentation") else None
    out = {}
    for oid in ids:
        m = masks.get(oid) if masks is not None and oid in masks else None
        if m is None or not m.any():
            continue
        ys, xs = np.nonzero(m)
        y0, y1 = int(ys.min()), int(ys.max())
        band = ys <= y0 + max(2, (y1 - y0) // 10)
        out[oid] = {"px": int(m.sum()), "box": [int(xs.min()), y0, int(xs.max()), y1], "top": [float(xs[band].mean()), float(y0)]}
    return out


def _render_override(req: dict) -> dict:
    """one image from the current standpoint with a temporary field of view and aim, then the lens and
 the pose are restored (the pose lazily, so the restore costs no extra frame in lazy mode)."""
    c = _state["c"]
    base = dict(_state["pending"]) if _state.get("pending") is not None else None
    if base is None:
        m = c.last_event.metadata
        a = m["agent"]
        base = {"x": a["position"]["x"], "y": a["position"]["y"], "z": a["position"]["z"], "yaw": a["rotation"]["y"],
                "horizon": a.get("cameraHorizon") or 0.0, "force": True}
    _state["pending"] = None
    fov0 = _state["fov"]
    fov = float(req["fov"]) if req.get("fov") is not None else fov0
    fov = max(5.0, min(120.0, fov))
    applied = False
    if abs(fov - fov0) > 1e-3:
        e = c.step(action="ChangeFOV", fieldOfView=fov, renderImage=False)
        applied = bool(e.metadata["lastActionSuccess"])
    shot = dict(base, yaw=float(req["yaw"]) if req.get("yaw") is not None else base["yaw"],
                horizon=float(req["horizon"]) if req.get("horizon") is not None else base["horizon"], force=True)
    try:
        e = _step_pose(shot, True)
        out = {"ok": bool(e.metadata["lastActionSuccess"]), "error": (e.metadata.get("errorMessage") or "")[:300]}
        out.update(_write_frame(e, req["path"], int(req.get("quality", 95)),
                                cam={"x": base["x"], "y": base["y"] + CAMERA_DY, "z": base["z"], "yaw": shot["yaw"], "horizon": shot["horizon"]}, fov=fov))
        out.update(fov_applied=applied or abs(fov - fov0) <= 1e-3, fov=fov, yaw=shot["yaw"], horizon=max(-30.0, min(60.0, shot["horizon"])))
        if req.get("with_objects"):
            cam = {"x": base["x"], "y": base["y"] + CAMERA_DY, "z": base["z"], "yaw": shot["yaw"], "horizon": shot["horizon"]}
            out["objects"] = _view_rows(e.metadata["objects"], cam, fov)
    finally:
        if abs(fov - fov0) > 1e-3:
            c.step(action="ChangeFOV", fieldOfView=fov0, renderImage=False)
        if _state.get("lazy"):
            _state["pending"] = base
        else:
            _step_pose(base, False)
    return out


def cmd_warmup(req: dict) -> dict:
    """render ``poses`` (the walk, sampled) once with every object in ``on_ids`` switched on (and every one
 in ``open_ids`` opened), put each back as it was, then (``both``, default True) render them again in that state.
 Unity compiles a shader variant the first time a material is drawn under a new light set (a lamp's point light
 with shadows on, or off again): on llvmpipe that is a 3 to 4 s frame (15 s for the very first), which otherwise
 lands in the middle of the call. Nothing is written; the stored lazy pose is kept."""
    c = _state["c"]
    pending = _state.get("pending")
    m = c.last_event.metadata
    before = {o["objectId"]: (o.get("isToggled"), o.get("isOpen")) for o in m["objects"]}
    on_ids = [i for i in req.get("on_ids") or [] if i in before]
    open_ids = [i for i in req.get("open_ids") or [] if i in before]
    for i in on_ids:
        if not before[i][0]:
            c.step(action="ToggleObjectOn", objectId=i, forceAction=True, renderImage=False)
    for i in open_ids:
        if not before[i][1]:
            c.step(action="OpenObject", objectId=i, forceAction=True, renderImage=False)
    times = []
    t_all = time.time()
    poses = req.get("poses") or []
    try:
        for p in poses:
            t0 = time.time()
            _step_pose(dict(p, force=True), True)
            times.append(round(time.time() - t0, 3))
    finally:
        for i in on_ids:
            if not before[i][0]:
                c.step(action="ToggleObjectOff", objectId=i, forceAction=True, renderImage=False)
        for i in open_ids:
            if not before[i][1]:
                c.step(action="CloseObject", objectId=i, forceAction=True, renderImage=False)
    try:
        if req.get("both", True):  # and in the restored state (all off at the start of a call)
            for p in poses:
                t0 = time.time()
                _step_pose(dict(p, force=True), True)
                times.append(round(time.time() - t0, 3))
    finally:
        _state["pending"] = pending
    slow = [[k, t] for k, t in enumerate(times) if t > 0.8]
    return {"ok": True, "n": len(times), "s": round(time.time() - t_all, 2), "slow": slow, "max_s": max(times) if times else None}


def _find_obj(key: str):
    objs = _state["c"].last_event.metadata["objects"]
    o = next((o for o in objs if o["objectId"] == key), None)
    if o is None:
        cands = sorted((o for o in objs if o["objectType"] == key), key=lambda o: o["objectId"])
        o = cands[0] if cands else None
    return o


def cmd_place(req: dict) -> dict:
    """move objectId onto the top of a receptacle (id, or the first of a type in objectId order), centred
 plus ``offset`` [dx, dz] metres, rotation kept, with SetObjectPoses (every other moveable or pickupable object keeps
 its pose). Deterministic, so the replay rebuilds the same room."""
    c = _state["c"]
    _flush(render=False)
    tgt = _find_obj(req["objectId"])
    rec = _find_obj(req["on"])
    if tgt is None or rec is None:
        return {"ok": False, "error": f"no object {req['objectId']!r} or receptacle {req['on']!r}"}
    tb, rb = tgt["axisAlignedBoundingBox"], rec["axisAlignedBoundingBox"]
    dx, dz = (list(req.get("offset") or [0.0, 0.0]) + [0.0, 0.0])[:2]
    top = rb["center"]["y"] + rb["size"]["y"] / 2
    pos = {"x": rb["center"]["x"] + float(dx) + (tgt["position"]["x"] - tb["center"]["x"]),
           "y": top + (tgt["position"]["y"] - (tb["center"]["y"] - tb["size"]["y"] / 2)) + 0.005,
           "z": rb["center"]["z"] + float(dz) + (tgt["position"]["z"] - tb["center"]["z"])}
    rot = dict(tgt["rotation"])
    if req.get("yaw") is not None:
        rot["y"] = float(req["yaw"])
    if req.get("method", "teleport") == "teleport":
        # TeleportObject moves the one object and keeps every objectId; SetObjectPoses respawns all moveable objects
        # and gives them new ids, so it is only the fallback
        e = c.step(action="TeleportObject", objectId=tgt["objectId"], position=pos, rotation=rot, forceAction=True,
                   forceKinematic=bool(req.get("kinematic", False)), renderImage=False)
        if e.metadata["lastActionSuccess"]:
            o2 = next((o for o in e.metadata["objects"] if o["objectId"] == tgt["objectId"]), None)
            return {"ok": o2 is not None, "error": "", "method": "TeleportObject", "old_objectId": tgt["objectId"],
                    "objectId": tgt["objectId"], "on": rec["objectId"], "position": (o2 or {}).get("position"),
                    "rotation": (o2 or {}).get("rotation"), "center": ((o2 or {}).get("axisAlignedBoundingBox") or {}).get("center"),
                    "objects": _objects()}
        teleport_error = (e.metadata.get("errorMessage") or "")[:200]
    else:
        teleport_error = None
    poses = []
    for o in c.last_event.metadata["objects"]:
        if not (o.get("pickupable") or o.get("moveable")):
            continue
        if o["objectId"] == tgt["objectId"]:
            poses.append({"objectName": o["name"], "position": pos, "rotation": rot})
        else:
            poses.append({"objectName": o["name"], "position": o["position"], "rotation": o["rotation"]})
    e = c.step(action="SetObjectPoses", objectPoses=poses, renderImage=False)
    ok = bool(e.metadata["lastActionSuccess"])
    # SetObjectPoses gives a moved object a new objectId (it encodes the position): find it by name, else by type and place
    o2 = next((o for o in e.metadata["objects"] if o.get("name") == tgt["name"]), None)
    if o2 is None:
        same = [o for o in e.metadata["objects"] if o["objectType"] == tgt["objectType"]]
        o2 = min(same, key=lambda o: (o["position"]["x"] - pos["x"]) ** 2 + (o["position"]["z"] - pos["z"]) ** 2) if same else None
    return {"ok": ok and o2 is not None, "error": (e.metadata.get("errorMessage") or "")[:300], "method": "SetObjectPoses",
            "teleport_error": teleport_error, "old_objectId": tgt["objectId"],
            "objectId": (o2 or {}).get("objectId"), "on": rec["objectId"], "position": (o2 or {}).get("position"),
            "rotation": (o2 or {}).get("rotation"), "center": ((o2 or {}).get("axisAlignedBoundingBox") or {}).get("center"),
            "n_poses": len(poses), "objects": _objects()}


def cmd_snapshot(req: dict) -> dict:
    """RGB still plus a label mask (pixel value k for ids[k-1], 0 elsewhere) of the current pose. Harness
 only: written next to the record for the demo's grounding still, never sent to the agent."""
    import numpy as np
    from PIL import Image

    if not _state.get("segmentation"):
        return {"ok": False, "error": "started without segmentation"}
    e = _flush(render=True) or _state["c"].step(action="Pass")  # a lazy pose renders in its own step
    arr = e.frame
    for k in ("rgb_path", "mask_path"):
        os.makedirs(os.path.dirname(req[k]), exist_ok=True)
    Image.fromarray(arr).save(req["rgb_path"], format="JPEG", quality=int(req.get("quality", 90)))
    masks = e.instance_masks
    lab = np.zeros(arr.shape[:2], dtype=np.uint8)
    legend = []
    for k, oid in enumerate(req.get("ids") or [], 1):
        if k > 250:
            break
        m = masks[oid] if (masks is not None and oid in masks) else None
        px = int(m.sum()) if m is not None else 0
        if px:
            lab[m] = k
        legend.append({"k": k, "id": oid, "px": px})
    Image.fromarray(lab).save(req["mask_path"], format="PNG")
    return {"ok": True, "legend": legend, "width": int(arr.shape[1]), "height": int(arr.shape[0])}


def cmd_act(req: dict) -> dict:
    op = req["op"]
    if op in ("OpenObject", "CloseObject") and str(req.get("objectId", "")).startswith("Blinds|"):
        # OpenObject and CloseObject on Blinds never return on this build (probed FloorPlan311):
        # the step blocks until the server timeout and the controller is lost. The tau2 side keeps blinds virtual.
        return {"ok": False, "error": "blinds open and close are disabled in the sidecar (they hang on ai2thor 5.0.0)"}
    if op not in ACT_OPS:
        return {"ok": False, "error": f"unknown op {op}"}
    kw = dict(req.get("args") or {})
    if req.get("objectId"):
        kw["objectId"] = req["objectId"]
    e = _state["c"].step(action=op, forceAction=True, **kw)
    return {"ok": bool(e.metadata["lastActionSuccess"]), "error": (e.metadata.get("errorMessage") or "")[:300]}


def cmd_set_overlay(req: dict) -> dict:
    """Replace the virtual fault cues drawn on every later frame (see overlay_draw.py); ``items`` [] clears them."""
    _state["overlay"] = list(req.get("items") or [])
    return {"ok": True, "n": len(_state["overlay"])}


def cmd_objects(req: dict) -> dict:
    if _flush(render=False) is None:  # a lazy pose is applied by this step
        _state["c"].step(action="Pass", renderImage=False)
    return {"ok": True, "objects": _objects(req.get("types"))}


def cmd_reachable(req: dict) -> dict:
    return {"ok": True, "positions": _state.get("reachable") or []}


def cmd_stop(req: dict) -> dict:
    import thor_common as tc

    if _state["c"] is not None:
        tc.stop(_state["c"], _state["xp"])
        _state.update(c=None, xp=None)
    return {"ok": True}


CMDS = {"start": cmd_start, "reset": cmd_reset, "pose": cmd_pose, "render": cmd_render, "snapshot": cmd_snapshot,
        "act": cmd_act, "objects": cmd_objects, "reachable": cmd_reachable, "stop": cmd_stop, "place": cmd_place,
        "warmup": cmd_warmup, "set_overlay": cmd_set_overlay}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            _reply({"ok": False, "error": f"bad json: {e}"})
            continue
        rid = req.get("id")
        cmd = req.get("cmd")
        fn = CMDS.get(cmd)
        if fn is None:
            _reply({"id": rid, "ok": False, "error": f"unknown cmd {cmd!r}"})
            continue
        if cmd != "start" and _state["c"] is None and cmd != "stop":
            _reply({"id": rid, "ok": False, "error": "not started"})
            continue
        try:
            out = fn(req)
        except Exception as e:  # report and keep serving
            out = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}
        out["id"] = rid
        _reply(out)
        if cmd == "stop":
            break
    if _state["c"] is not None:
        cmd_stop({})
    return 0


if __name__ == "__main__":
    sys.exit(main())
