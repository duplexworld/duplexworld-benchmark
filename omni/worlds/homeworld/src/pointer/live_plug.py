# plug motion in a call: the user's plug_in fix starts the motion; the plug is seated (and the lamp gets power) SEAT_S later
"""The live call's side of the plug motion. ``install(ep, world)`` (``run.py``, bedroom
calls only):

- wraps ``ep.fault.user_fix``: a ``plug_in`` of the bedside lamp (``plug_motion.LAMP_OBJECT``) whose plug is out
 starts the motion now (event ``plug_motion_start``) and reports the fix as made, but the overlay's ``plugged`` stays
 false; ``plug_motion.SEAT_S`` s later a task seats it: ``plugged`` true, the overlay settled and sent to the world
 (so the lamp gets power and a set_power before that is refused, "did not start"), a ``world_events`` row
 ``plug_seated`` and the event ``plug_seated``. Every other fix goes through unchanged. ``episode.py`` is not touched:
 it writes its usual ``plug_in`` row (the motion's start) and the user's note at the fix.
- binds ``world.plug_source``: ``plug_motion.state_at`` at the call clock's now for the camera pose last sent, so each
 frame (about one a second) catches the motion where it is; the replay renders the same function at 24 fps.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from homeworld.pointer import plug_motion as M


def motions(ep: Any) -> list:
    return ep.__dict__.setdefault("plug_motions", [])  # run.py sets it first: the same list PlugWalk reads


def install(ep: Any, world: Any) -> None:
    fault = ep.fault
    if fault is None or getattr(fault, "_plug_motion_installed", False):
        return
    fix0 = fault.user_fix

    def user_fix(fix: str, device_id: str) -> dict:
        did = str(device_id)
        t = fault.things.get(did)
        d = ep.dev(did) or {}
        if fix != "plug_in" or t is None or t.plugged or d.get("object_id") != M.LAMP_OBJECT or any(m["device_id"] == did and not m.get("seated")
                                                                                                    for m in motions(ep)):
            return fix0(fix, device_id)
        t0 = round(ep.now(), 3)
        m = {"device_id": did, "t_start": t0, "t_seat": round(t0 + M.SEAT_S, 3), "t_end": round(t0 + M.END_S, 3), "seated": False}
        motions(ep).append(m)
        ep.ev("plug_motion_start", device_id=did, t_start=m["t_start"], t_seat=m["t_seat"], t_end=m["t_end"],
              note="the plug is carried to the socket; the lamp gets power at t_seat")
        row = {"fix": fix, "device_id": did, "changed": True, "strip": None}
        fault.fixes.append(row)
        try:
            asyncio.get_running_loop().create_task(_seat(ep, m))
        except RuntimeError:  # no loop (a test calling it directly): the caller seats it with seat_now
            m["task"] = None
        # her note now says only that she is on her way; "You pushed ... back into the socket" comes at the seat, so her
        # report ("It's plugged in now.", user.plot) follows the seat, not the fix
        return dict(row, note=f"You get up and go to pick the {t.name}'s plug up off the floor.", effects=[])

    fault.user_fix = user_fix
    fault._plug_motion_installed = True
    world.plug_source = lambda cam: source(ep, cam)


def source(ep: Any, cam: Optional[dict], t: Optional[float] = None) -> Optional[dict]:
    """The motion state for the picture about to be rendered (None when no motion runs)."""
    if cam is None:
        return None
    t = ep.now() if t is None else t
    m = M.active(motions(ep), t)
    return None if m is None else M.state_at(t, float(m["t_start"]), cam)


class PlugWalk:
    """A walk whose pose, while a plug motion runs, is her trip from the bed to the plug and back
 (``plug_motion.camera_at``); ``agent_y`` follows her eye height (the episode sends it with every pose). The head
 wobble wraps this (``head_wobble.WobbleWalk``), so it goes on top. Everything else is the walk's own."""

    def __init__(self, walk: Any, now: Any, plug_motions: list) -> None:
        self._walk = walk
        self._now = now
        self._motions = plug_motions

    def _active(self):
        t = float(self._now())
        m = M.active(self._motions, t)
        return (m, t) if m is not None else (None, t)

    def pose_at(self, tp: float) -> Any:
        from dataclasses import replace

        from homeworld.sim.geometry import CAMERA_DY

        p = self._walk.pose_at(tp)
        m, t = self._active()
        if m is None:
            return p
        c = M.camera_at(t - float(m["t_start"]), {"x": p.x, "z": p.z, "yaw": p.yaw, "horizon": p.horizon, "y": self._walk.agent_y + CAMERA_DY})
        return replace(p, x=c["x"], z=c["z"], yaw=c["yaw"], horizon=c["horizon"])

    @property
    def agent_y(self) -> float:
        from homeworld.sim.geometry import CAMERA_DY

        base = float(self._walk.agent_y)
        m, t = self._active()
        if m is None:
            return base
        c = M.camera_at(t - float(m["t_start"]), {"x": 0.0, "z": 0.0, "yaw": 0.0, "horizon": 0.0, "y": base + CAMERA_DY})
        return c["y"] - CAMERA_DY

    def as_dict(self) -> dict:
        return self._walk.as_dict() if hasattr(self._walk, "as_dict") else {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._walk, name)


def walk_factory(factory: Any, now: Any, plug_motions: list) -> Any:
    """``run.make_walk_factory``'s factory with its walk wrapped in ``PlugWalk`` (inside the head wobble)."""

    def f(*a: Any, **kw: Any) -> tuple:
        walk, info = factory(*a, **kw)
        return PlugWalk(walk, now, plug_motions), info

    return f


def seat_now(ep: Any, m: dict) -> list:
    """Seat the plug of motion ``m`` in the overlay (no waiting, no world calls): returns the overlay's effects."""
    fault = ep.fault
    t = fault.things[m["device_id"]]
    t.plugged = True
    for x in fault.things.values():
        fault._settle(x)
    m["seated"] = True
    return fault._sync()


async def _seat(ep: Any, m: dict) -> None:
    await ep.clock.sleep(max(0.0, float(m["t_seat"]) - ep.now()))
    fx = seat_now(ep, m)
    now = round(ep.now(), 3)  # the overlay has the power from here (a set_power now works); the world calls below wait
    # for the renderer, so THOR's lamp can light up to one render later
    for e in fx:
        await ep.aw.call("act", e["op"], e["object_id"])
    await ep.aw.call("set_overlay", ep.fault.items())
    ep.rec.write("world_events", {"t": now, "device_id": m["device_id"], "field": "plug_seated", "old": False, "new": True, "source": "user",
                                  "t_start": m["t_start"], "ask": getattr(ep, "current_ask", None)})
    from homeworld.overlay.model import FIX_NOTES

    t = ep.fault.things[m["device_id"]]
    ep.side_notes.append((now, FIX_NOTES["plug_in"].format(name=t.name)))  # what she did, now that it is done: she reports it
    ep.ev("plug_seated", device_id=m["device_id"], t_start=m["t_start"], t_seat=now, planned=m["t_seat"], world_s=round(ep.now() - now, 3))


__all__ = ["install", "source", "seat_now", "motions", "PlugWalk", "walk_factory"]
