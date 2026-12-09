# new assets lab helpers, start AI2-THOR on ArchitecTHOR-Test-03 the way the sidecar does (homeworld env)
"""Shared helpers for the assets probes: start THOR exactly as the sidecar does (xvfb_mesa, 1280x720, Ultra,
vertical field of view 60), aim the glasses camera, save frames. Run under scripts/assets/thor_slot.sh."""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORLD / "src" / "sim"))
import thor_common as tc  # noqa: E402

OUT = Path(os.environ.get("ASSETS_DIR", str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets")))
CAMERA_DY = 0.675  # sidecar: camera above the agent's y when standing


def _patch_unity_args() -> None:
    """HW_UNITY_ARGS (for example "-force-glcore") is appended to the Unity command line: lets a CloudRendering
 build (Vulkan by default) run under the private Xvfb on Mesa's software OpenGL, like our Linux64 build."""
    extra = os.environ.get("HW_UNITY_ARGS", "").split()
    if not extra:
        return
    from ai2thor.controller import Controller

    if getattr(Controller, "_hw_patched", False):
        return
    orig = Controller.unity_command

    def unity_command(self, width, height, headless):
        return orig(self, width, height, headless) + extra

    Controller.unity_command = unity_command
    Controller._hw_patched = True


def start(scene: str = "ArchitecTHOR-Test-03", width: int = 1280, height: int = 720, fov: float = 60.0, **kw):
    """HW_EXE: a local THOR executable (a newer build in the assets env); otherwise the env's own build."""
    tc.set_home()
    _patch_unity_args()
    if os.environ.get("HW_EXE"):
        kw.setdefault("local_executable_path", os.environ["HW_EXE"])
    c, xp = tc.make_controller("xvfb_mesa", width=width, height=height, scene=scene, visibilityDistance=8.0,
                               server_timeout=float(kw.pop("server_timeout", 120.0)), fieldOfView=fov, quality="Ultra", **kw)
    c.step(action="ChangeQuality", quality="Ultra")
    return c, xp


def pose(c, x, z, yaw, horizon, y=0.9009997844696045, render=True):
    """TeleportFull like the sidecar (standing, forceAction so a probe pose off the grid still works)."""
    return c.step(action="TeleportFull", x=x, y=y, z=z, rotation={"x": 0, "y": yaw, "z": 0}, horizon=horizon,
                  standing=True, forceAction=True, renderImage=render)


def look_at(c, x, z, target, y=None, render=True):
    """Stand at (x, z) and aim the camera centre at target (world xyz), as thor_common.aim does."""
    ay = y if y is not None else c.last_event.metadata["agent"]["position"]["y"]
    dx, dz = target[0] - x, target[2] - z
    yaw = math.degrees(math.atan2(dx, dz)) % 360
    cam_y = ay + CAMERA_DY
    hz = math.degrees(math.atan2(cam_y - target[1], math.hypot(dx, dz)))
    hz = max(-30.0, min(60.0, hz))
    return pose(c, x, z, yaw, hz, y=ay, render=render)


def save(e, name: str, sub: str = "frames") -> str:
    p = OUT / sub / name
    tc.save_frame(e.frame, p)
    return str(p)


def obj(e, oid_or_type: str):
    objs = e.metadata["objects"]
    o = next((o for o in objs if o["objectId"] == oid_or_type), None)
    return o or next((o for o in objs if o["objectType"] == oid_or_type), None)


def short(e) -> dict:
    m = e.metadata
    return {"ok": m["lastActionSuccess"], "err": (m.get("errorMessage") or "")[:400], "ret": _trim(m.get("actionReturn"))}


def _trim(v, n=600):
    s = json.dumps(v, default=str)
    return s if len(s) <= n else s[:n] + "..."
