# pointer robot_hand in a call: the sidecar client that poses the hand before every picture
"""The live call's side of the robot hand.

``RobotHandWorld`` is the ``ThorSidecarClient`` started on ``sidecar.py``: ``start`` loads the hand meshes,
and every ``render`` carries the hand of that moment (``hand_source``), so the sidecar poses it in the step before
the picture. ``run.py`` builds it when the call's pointer is ``robot_hand`` and binds ``hand_source`` to the call's
``TaskCues`` with ``bind``. The hand comes from ``pointer.hand.hand_state``: the very function the smooth replay
calls, with the call's pointing rows (``TaskCues.pointing`` plus the one up now), the camera pose of the frame and the
call clock, so the live frames and the replay draw the same hand.

An optical zoom (a render with its own lens or aim) is drawn without the hand: the hand is placed for the glasses' own
60 degree lens.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Optional

from homeworld.pointer.hand import hand_state, target_point
from homeworld.sim.sidecar import ThorSidecarClient

SIDECAR_HAND = Path(__file__).resolve().with_name("sidecar.py")
HIDDEN = {"hidden": True}


def pointing_rows(cues: Any) -> list:
    """The call's pointing rows so far: the finished ones (``t1`` set) and the one up now (``t1`` None)."""
    rows = [dict(r) for r in (cues.pointing or [])]
    if cues.point is not None:
        rows.append(dict(cues.point, t1=None))
    return rows


def targets_of(cues: Any, rows: list) -> dict:
    """device id -> the world point her finger goes to: the device's box (``hand.target_point``) or, for a plug cue, the
 centre of the device's drawn plug."""
    ep = cues.ep
    out: dict = {}
    for r in rows:
        for did in (r.get("device"), r.get("right")):
            if not did or did in out:
                continue
            p = None
            if r.get("target") == "plug" and ep.fault is not None:
                from homeworld.overlay.cues import plug_box

                t = ep.fault.things.get(did)
                if t is not None and t.cue:
                    c = plug_box(t.cue, t.plugged)["c"]
                    p = (float(c[0]), float(c[1]), float(c[2]))
            if p is None:
                oid = cues._obj(did)
                o = next((x for x in ep.objects if x.get("objectId") == oid), None)
                if o is not None:
                    p = target_point(o)
            if p is not None:
                out[did] = p
    return out


def hand_for_frame(cues: Any, t: Optional[float] = None, pose: Optional[dict] = None) -> dict:
    """The hand for the frame about to be rendered at call time ``t`` (default now), for the camera pose ``pose`` the
 sidecar holds ({x, z, yaw, horizon, agent_y}: the last one sent, ``RobotHandWorld.sent_pose``; default the call's
 newest ``cues.ep.pose``). The walk ticks every 0.2 s and a pose is sent only when the world is free, so the newest
 tick can be ahead of the camera; with the head wobble that gap is a degree, so the hand follows the camera's pose."""
    ep = cues.ep
    if ep is None or ep.pose is None:
        return dict(HIDDEN)
    rows = pointing_rows(cues)
    if not rows:
        return dict(HIDDEN)
    t = ep.now() if t is None else t
    if pose is None:
        pose = {"x": ep.pose.x, "z": ep.pose.z, "yaw": ep.pose.yaw, "horizon": ep.pose.horizon}
    agent_y = float(pose.get("agent_y", ep.walk.agent_y))
    h = hand_state({k: pose[k] for k in ("x", "z", "yaw", "horizon")}, t, rows, targets_of(cues, rows), width=int(ep.settings.width),
                   height=int(ep.settings.height), vfov=float(ep.vfov), agent_y=agent_y)
    h.update(t=round(float(t), 4), cam_pose={k: round(float(pose[k]), 5) for k in ("x", "z", "yaw", "horizon")})
    return h


class RobotHandWorld(ThorSidecarClient):
    """``ThorSidecarClient`` on ``sidecar.py``; every render carries the hand of that moment."""

    kind = "thor"

    def __init__(self, stderr_path: Optional[Path] = None, python: Optional[str] = None) -> None:
        super().__init__(python=python, main=SIDECAR_HAND, stderr_path=stderr_path)
        self.hand_source: Optional[Callable[[], dict]] = None
        self.hand_log_path = Path(stderr_path).with_name("robot_hand.jsonl") if stderr_path else None
        self.hand_errors = 0
        self.sent_pose: Optional[dict] = None

    def bind(self, cues: Any) -> None:
        self.hand_source = lambda: hand_for_frame(cues, pose=self.sent_pose)

    def pose(self, x: float, y: float, z: float, yaw: float, horizon: float, force: bool = False) -> dict:
        """The camera pose, kept so the hand is placed for the camera the next render uses (lazy poses)."""
        self.sent_pose = {"x": float(x), "z": float(z), "yaw": float(yaw), "horizon": float(horizon), "agent_y": float(y)}
        return super().pose(x, y, z, yaw, horizon, force)

    def start(self, *a: Any, **kw: Any) -> dict:
        rep = super().start(*a, robot_hand=True, **kw)
        rh = rep.get("robot_hand") or {}
        if not all(v is True for v in (rh.get("created") or {"x": False}).values()):
            raise RuntimeError(f"robot hand meshes did not load: {rh}")
        return rep

    def _hand(self) -> dict:
        if self.hand_source is None:
            return dict(HIDDEN)
        try:
            h = self.hand_source()
        except Exception as e:  # the hand never stops a call: it is left down and the error kept
            self.hand_errors += 1
            h = dict(HIDDEN, error=repr(e)[:200])
        if self.hand_log_path is not None and not h.get("hidden"):
            row = {"wall": round(time.time(), 3), **{k: h.get(k) for k in ("t", "cam_pose", "device", "side", "s", "tip_px", "row_t0", "position",
                                                                           "rotation")}}
            with open(self.hand_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        return h

    def render(self, path: str, quality: int = 95, fov: Optional[float] = None, yaw: Optional[float] = None,
                  horizon: Optional[float] = None, with_objects: bool = False, masks: Optional[list] = None) -> dict:
        kw: dict = {"path": str(path), "quality": quality}
        if masks:
            kw["masks"] = list(masks)
        zoom = False
        for k, v in (("fov", fov), ("yaw", yaw), ("horizon", horizon)):
            if v is not None:
                kw[k] = float(v)
                zoom = True
        if with_objects:
            kw["with_objects"] = True
        kw["hand"] = dict(HIDDEN) if zoom else self._hand()
        return self._ok("render", **kw)


__all__ = ["RobotHandWorld", "hand_for_frame", "pointing_rows", "targets_of", "SIDECAR_HAND"]
