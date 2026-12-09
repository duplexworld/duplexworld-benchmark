# HomeWorld camera read-out (setting screen_text): the devices in view with type, state, frame position and distance
"""The text read-out of the user's camera view.

Built from world metadata only (objectType, isToggled, isOpen, visible, distance, the object centre), projected through
the camera pose and field of view to a frame position, so the read-out says what the frame shows and nothing more:
devices out of frame are not listed. Each device is described by how it looks (its ``seen_as``), never by its app name
or id, so mapping a row to a device in ``list_devices`` takes the same reasoning a sighted person does (review fix
2: in hw2_S3 and hw2_S4 the row "floor lamp: off, centre" handed "this light" over as text). Example::

 Camera read-out (phone camera, living room)
 In view, left to right:
 - a small lamp with a wide round shade on a thin white stem: off, left, 1.7 m
 - a tall lamp on a three-legged metal stand with a green-grey shade: off, centre, 1.5 m
 Person filming: standing still

(``style="ids"`` gives the brief's first form, with names, ids and a centre line.)
"""
from __future__ import annotations

import math
from typing import Optional

from homeworld.sim.geometry import basis

TYPE_WORDS = {"FloorLamp": "floor lamp", "DeskLamp": "desk lamp", "Television": "television", "LightSwitch": "light switch",
              "Fridge": "fridge", "Microwave": "microwave", "Cabinet": "cabinet", "Laptop": "laptop", "Drawer": "drawer",
              "CoffeeMachine": "coffee machine", "Toaster": "toaster", "Faucet": "tap"}
CENTRE_RADIUS = 0.15  # normalised image distance from the centre for "Centre of view"
# a device without a ``seen_as`` is described by a generic look, never its type word when
# that word is also an app name (FloorLamp "floor lamp", DeskLamp "desk lamp")
GENERIC_LOOK = {"FloorLamp": "a lamp", "DeskLamp": "a lamp", "Television": "a flat screen", "Laptop": "a laptop computer",
                "LightSwitch": "a wall switch"}


def project_fov(cam: dict, yaw: float, horizon: float, p: dict, width: int, height: int, vfov_deg: float) -> Optional[tuple]:
    """(u, v, depth): normalised image coordinates (x right, y down) for a vertical field of view; None behind."""
    f, r, u = basis(yaw, horizon)
    d = (p["x"] - cam["x"], p["y"] - cam["y"], p["z"] - cam["z"])
    zc = sum(a * b for a, b in zip(d, f))
    if zc <= 1e-6:
        return None
    xc = sum(a * b for a, b in zip(d, r))
    yc = sum(a * b for a, b in zip(d, u))
    fy = (height / 2) / math.tan(math.radians(vfov_deg / 2))
    return (width / 2 + fy * xc / zc) / width, (height / 2 - fy * yc / zc) / height, zc


def position_word(u: float) -> str:
    if u < 0.30:
        return "left"
    if u < 0.45:
        return "left of centre"
    if u <= 0.55:
        return "centre"
    if u <= 0.70:
        return "right of centre"
    return "right"


def device_state(dev: dict, obj: dict) -> str:
    ctl = dev.get("controls") or ["power"]
    parts = []
    if "power" in ctl:
        parts.append("on" if obj.get("isToggled") else "off")
    if "open" in ctl:
        parts.append("open" if obj.get("isOpen") else "closed")
    return ", ".join(parts)


def view_rows(devices: list, objects: list, cam: dict, yaw: float, horizon: float, *, width: int, height: int, vfov_deg: float,
              max_dist: float = 8.0) -> list:
    """One row per bound device in the frame: id, name, type word, state, u, v, distance, visible."""
    by_id = {o["objectId"]: o for o in objects}
    rows = []
    for dev in devices:
        o = by_id.get(dev.get("object_id") or "")
        if o is None:
            continue
        c = o.get("center") or o.get("position")
        uvd = project_fov(cam, yaw, horizon, c, width, height, vfov_deg) if c else None
        if uvd is None or not (0.0 <= uvd[0] <= 1.0 and 0.0 <= uvd[1] <= 1.0):
            continue
        vis = o.get("visible")
        dist = o.get("distance")
        if dist is None:
            dist = math.dist((cam["x"], cam["y"], cam["z"]), (c["x"], c["y"], c["z"]))
        if vis is False or (vis is None and dist > max_dist):
            continue
        rows.append({"id": dev["id"], "name": dev.get("name") or dev["id"], "type": TYPE_WORDS.get(o["objectType"]) or dev.get("type") or o["objectType"],
                     "seen_as": dev.get("seen_as") or GENERIC_LOOK.get(o["objectType"]) or "a device",
                     "state": device_state(dev, o), "u": round(uvd[0], 3), "v": round(uvd[1], 3), "dist_m": round(float(dist), 1),
                     "position": position_word(uvd[0])})
    rows.sort(key=lambda r: r["u"])
    return rows


def build_readout(rows: list, *, room: str, walking: bool, turning: bool = False, style: str = "seen") -> str:
    """``seen`` (default, prompt 45 item 4, ): what a sighted person sees, ``- {seen_as}:
 {state}, {position}, {distance} m`` with ``seen_as`` the device's look (never its app name or id) and no centre
 line, so a row names no device in the list. ``ids``: the brief's first example, with type, name, id and a
 ``Centre of view`` line. The header names no person (only the read-out calls learnt the user's name)."""
    lines = [f"Camera read-out (phone camera, {room})"]
    if rows:
        lines.append("In view, left to right:")
        for r in rows:
            if style == "ids":
                lines.append(f"- {r['type']} \"{r['name']}\" ({r['id']}): {r['state']}, {r['position']}, {r['dist_m']:.1f} m")
            else:
                lines.append(f"- {r['seen_as']}: {r['state']}, {r['position']}, {r['dist_m']:.1f} m")
    else:
        lines.append("In view: no smart devices")
    if style == "ids":
        centre = min(rows, key=lambda r: math.hypot(r["u"] - 0.5, r["v"] - 0.5), default=None)
        if centre is not None and math.hypot(centre["u"] - 0.5, centre["v"] - 0.5) <= CENTRE_RADIUS:
            lines.append(f"Centre of view: {centre['type']} ({centre['id']})")
        else:
            lines.append("Centre of view: no device")
    lines.append("Person filming: " + ("walking" if walking else ("turning" if turning else "standing still")))
    return "\n".join(lines)
