# HomeWorld camera geometry (AI2-THOR conventions), projection and aim helpers
"""AI2-THOR camera conventions: yaw 0 looks along +z, yaw 90 along +x; a positive horizon looks down; the vertical
field of view is the ``vfov_deg`` argument (default ``VFOV_DEG``, the phone-like lens of config/world.yaml run.vfov_deg);
the camera sits CAMERA_DY above the agent's y when standing."""
from __future__ import annotations

import math
from typing import Optional

CAMERA_DY = 0.675  # measured: agent y 0.9101, camera y 1.5851 (sidecar smoke)
VFOV_DEG = 60.0  # a phone-like lens; callers pass the call's own


def hfov(vfov_deg: float, width: int, height: int) -> float:
    """Horizontal field of view in degrees for a vertical one and an aspect ratio."""
    return math.degrees(2 * math.atan(math.tan(math.radians(vfov_deg / 2)) * width / height))


def basis(yaw: float, horizon: float):
    y, h = math.radians(yaw), math.radians(horizon)
    f = (math.sin(y) * math.cos(h), -math.sin(h), math.cos(y) * math.cos(h))
    r = (math.cos(y), 0.0, -math.sin(y))
    u = (math.sin(y) * math.sin(h), math.cos(h), math.cos(y) * math.sin(h))
    return f, r, u


def project(cam: dict, yaw: float, horizon: float, p: dict, width: int, height: int,
            vfov_deg: Optional[float] = None) -> Optional[tuple]:
    """(u, v, depth) with u, v normalised image coordinates (x right, y down); None behind the camera.
 ``vfov_deg`` (default ``VFOV_DEG``) is the vertical field of view in use."""
    f, r, u = basis(yaw, horizon)
    d = (p["x"] - cam["x"], p["y"] - cam["y"], p["z"] - cam["z"])
    zc = sum(a * b for a, b in zip(d, f))
    if zc <= 1e-6:
        return None
    xc = sum(a * b for a, b in zip(d, r))
    yc = sum(a * b for a, b in zip(d, u))
    fy = (height / 2) / math.tan(math.radians((VFOV_DEG if vfov_deg is None else vfov_deg) / 2))
    px = width / 2 + fy * xc / zc
    py = height / 2 - fy * yc / zc
    return px / width, py / height, zc


def in_frame(uvd: Optional[tuple], margin: float = 0.0) -> bool:
    return uvd is not None and margin <= uvd[0] <= 1 - margin and margin <= uvd[1] <= 1 - margin


def box_share(cam: dict, yaw: float, horizon: float, center: dict, size: dict, width: int, height: int,
              vfov_deg: Optional[float] = None) -> float:
    """Share of the frame covered by an axis-aligned box's projected rectangle, clipped to the frame (an
 upper bound on the object's pixel share; authoring checks it against the instance mask)."""
    pts = []
    for sx in (-0.5, 0.5):
        for sy in (-0.5, 0.5):
            for sz in (-0.5, 0.5):
                q = {"x": center["x"] + sx * size["x"], "y": center["y"] + sy * size["y"], "z": center["z"] + sz * size["z"]}
                uvd = project(cam, yaw, horizon, q, width, height, vfov_deg)
                if uvd is not None:
                    pts.append(uvd)
    if not pts:
        return 0.0
    u0, u1 = max(0.0, min(p[0] for p in pts)), min(1.0, max(p[0] for p in pts))
    v0, v1 = max(0.0, min(p[1] for p in pts)), min(1.0, max(p[1] for p in pts))
    return max(0.0, u1 - u0) * max(0.0, v1 - v0)


def aim(stand: dict, target: dict, cam_y: float) -> tuple:
    """(yaw, horizon) that puts target at the image centre from stand (agent xz) with the camera at cam_y."""
    dx, dz = target["x"] - stand["x"], target["z"] - stand["z"]
    yaw = math.degrees(math.atan2(dx, dz)) % 360
    hz = math.degrees(math.atan2(cam_y - target["y"], math.hypot(dx, dz)))
    return yaw, max(-30.0, min(60.0, hz))


def dist_xz(a: dict, b: dict) -> float:
    return math.hypot(a["x"] - b["x"], a["z"] - b["z"])


def angle_diff(a: float, b: float) -> float:
    """Signed shortest difference b - a in degrees, in (-180, 180]."""
    d = (b - a) % 360
    return d - 360 if d > 180 else d
