# new HomeWorld head wobble: the slight, never-still motion of a head wearing smart glasses, a pure function of call time
"""The glasses camera's head wobble (setting ``head_wobble``, default on; docs/POINTER.md "Head wobble").

In plain words: a head is never perfectly still, so the glasses' picture drifts a little all the time: the head turns
about 1 degree left and right, nods about half a degree, and sways 4 cm sideways, each slowly and out of step with the
others. It models smart glasses better, so every Smart home call has it, in the frames the assistant gets and in the smooth replay.

It is a pure function of call time ``t`` (the call clock, seconds), so the live call and the replay compute the same
pose: ``offsets(t)`` gives the three offsets, ``apply(pose, t)`` adds them to a pose dict ({x, z, yaw, horizon, ...};
the sideways sway goes along the camera's own right). Same amplitudes and periods as the robot-hand clip
(scripts/pointer/render_demo.py): sway 0.04 m over 3.0 s, yaw 1.2 degrees over 2.6 s, horizon 0.6 degrees over
1.9 s (phase 0.7 rad).

In a call ``WobbleWalk`` wraps the walk (``runtime.run.build_call``): ``pose_at`` returns the walk's pose plus the wobble
at the call clock's now, so ``poses.jsonl``, the frames, the hand, the zoom aim and every projection use the same
wobbled pose. ``as_dict`` (walk.json) carries ``head_wobble`` (the parameters), which is how a replay knows the call had
it: ``params_of(walk_json)`` is None for older records.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Callable, Optional

WOBBLE = {"lateral_m": 0.04, "lateral_period_s": 3.0, "yaw_deg": 1.2, "yaw_period_s": 2.6, "horizon_deg": 0.6,
          "horizon_period_s": 1.9, "horizon_phase_rad": 0.7, "version": 1}


def offsets(t: float, params: Optional[dict] = None) -> tuple:
    """(sideways sway in metres along the camera's right, yaw degrees, horizon degrees) at call time ``t``."""
    p = params or WOBBLE
    lat = p["lateral_m"] * math.sin(2 * math.pi * t / p["lateral_period_s"])
    dyaw = p["yaw_deg"] * math.sin(2 * math.pi * t / p["yaw_period_s"])
    dhz = p["horizon_deg"] * math.sin(2 * math.pi * t / p["horizon_period_s"] + p["horizon_phase_rad"])
    return lat, dyaw, dhz


def apply(pose: dict, t: float, params: Optional[dict] = None) -> dict:
    """A copy of ``pose`` ({x, z, yaw, horizon, ...}) with the wobble at call time ``t``; other keys kept."""
    lat, dyaw, dhz = offsets(t, params)
    y = math.radians(float(pose["yaw"]))
    out = dict(pose)
    out["x"] = float(pose["x"]) + lat * math.cos(y)  # the camera's right is (cos yaw, 0, -sin yaw) (sim/geometry.basis)
    out["z"] = float(pose["z"]) - lat * math.sin(y)
    out["yaw"] = (float(pose["yaw"]) + dyaw) % 360.0
    out["horizon"] = float(pose["horizon"]) + dhz
    return out


def params_of(walk_json: Optional[dict]) -> Optional[dict]:
    """The wobble a record's walk.json says the call had, or None (wobble off, or a record from before it)."""
    w = (walk_json or {}).get("head_wobble")
    return dict(w) if isinstance(w, dict) else None


def is_on(value: Any) -> bool:
    """The setting's value (a bool, or a string from ``--set head_wobble=false``)."""
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def replay_pose(walk: Any, t_path: float, t: float, params: Optional[dict] = None) -> dict:
    """THE replay's pose at call time ``t``: the walk at its path time ``t_path`` (``poses.jsonl`` maps one to the other)
 plus the wobble at ``t``, exactly what ``WobbleWalk.pose_at`` gave the live call at that moment. {x, z, yaw,
 horizon, label}."""
    p = walk.pose_at(t_path)
    return apply({"x": p.x, "z": p.z, "yaw": p.yaw, "horizon": p.horizon, "label": p.label}, t, params)


class WobbleWalk:
    """A walk whose ``pose_at`` adds the wobble at the call clock's ``now``; everything else is the walk's own."""

    def __init__(self, walk: Any, now: Callable[[], float], params: Optional[dict] = None) -> None:
        self._walk = walk
        self._now = now
        self.head_wobble = dict(params or WOBBLE)

    def pose_at(self, tp: float) -> Any:
        p = self._walk.pose_at(tp)
        q = apply({"x": p.x, "z": p.z, "yaw": p.yaw, "horizon": p.horizon}, float(self._now()), self.head_wobble)
        return replace(p, x=q["x"], z=q["z"], yaw=q["yaw"], horizon=q["horizon"])

    def as_dict(self) -> dict:
        d = self._walk.as_dict() if hasattr(self._walk, "as_dict") else {}
        return dict(d, head_wobble=dict(self.head_wobble))

    def __getattr__(self, name: str) -> Any:  # stations, agent_y, duration, station_window, timeline, kind, ...
        return getattr(self._walk, name)


def wobble_factory(factory: Callable, now: Callable[[], float], params: Optional[dict] = None) -> Callable:
    """``runtime.run.make_walk_factory``'s factory with its walk wrapped in ``WobbleWalk``."""

    def f(*a: Any, **kw: Any) -> tuple:
        walk, info = factory(*a, **kw)
        return WobbleWalk(walk, now, params), info

    return f


__all__ = ["WOBBLE", "offsets", "apply", "params_of", "is_on", "replay_pose", "WobbleWalk", "wobble_factory"]
