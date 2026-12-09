# silence policy: California World's driver takes the one silence rule of tau2.user.silence
"""The shared silence rule (``tau2.user.silence``, ``silence_policy_2026-11-09``, the approved) in a
driver's words, for both of California's paths: the Live voice or vision call (``voice.py``) and the turn-based text
drive (``episode.py``).

Plain version: when neither the driver nor the assistant has spoken for 4 s, the driver's next turn carries a short
note saying so and what he can see happening (the road going by, the car or its screen changing); again every further
4 s. Only after 12 s with no speech, no tool running and nothing changing on the road or in the car is he made to
check in. The world keeps no timer of its own: this replaced ``brains.QUIET_CHECK_IN_S`` (20 s), which let a check-in
stand only after 20 s with nothing heard. ``call.quiet_wake_s`` in ``config/world.yaml`` is the navigation's update to
the assistant, never the driver's check-in, and is left as it was.

What feeds the clock: both voices (the assistant's audio and words as they arrive, the driver's line when it has been
said), the assistant's tool calls (while one runs; the driver cannot see a tool itself, ``tools_visible`` False, only
what it does to the car), and the scene: the car moving (the road going by) and any change of the car's discrete state,
its navigation or its systems (the street, the lane, a light, the route set, the wipers, the boot, a message) read from
the car state each driver turn already reads. No page op is added, so a drive's ``ops.jsonl`` and its replay are as
before.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from tau2.user import silence as _silence

try:   # (as the package californiaworld, scripts/run_drive.py; or src/ on the path, as the tests import cardrive)
    from ..californiaworld.config import world_name as _world_name
except ImportError:
    from californiaworld.config import world_name as _world_name

# the driver's words for the shared rule: he watches the road (and the car's screen); the example is the world's check-in
SILENCE_WORDS = {"agent": "the assistant", "scene": "the road", "example": "Hello? Are you still there?"}
SILENCE_INSTRUCTION = _silence.user_instruction(**SILENCE_WORDS, wait="say nothing and keep driving")
SCENE_MOVING = "the road went by as you drove"
SCENE_CHANGED = "the car or its screen changed"
MOVING_MPH = 0.5   # (above this the car is moving: the road goes by)
# the car's discrete state that the driver sees change (positions, speeds and distances move all the time and are the
# road going by, above); the navigation's and the systems' discrete values are taken whole
CAR_KEYS = ("street", "lane", "lanes", "waiting", "parked", "gear", "intent", "freeway", "eased", "turnsMissed")
NAV_KEYS = ("active", "destination", "arrived", "offRoute", "reroutes")
MODEL_DRIVERS = ("luna",)   # (the forced check-in line is for a model driver; a scripted stand-in or a record says its own)


def new_clock(t0: float = 0.0) -> "_silence.SilenceClock":
    """One drive's silence clock, in the driver's words."""
    return _silence.SilenceClock(t0=float(t0), world=_world_name(), tools_visible=False, **SILENCE_WORDS)


def _discrete(x: Any) -> Any:
    """``x`` with every float left out (temperatures, rain on the glass, times): only what changes in steps."""
    if isinstance(x, dict):
        return {k: _discrete(v) for k, v in sorted(x.items()) if not isinstance(v, float)}
    if isinstance(x, (list, tuple)):
        return [_discrete(v) for v in x if not isinstance(v, float)]
    return x


def scene_key(state: Optional[dict]) -> str:
    """What the driver sees of the car, its screen and its systems, as one comparable string (moving left out)."""
    st = state or {}
    car, nav = st.get("car") or {}, st.get("nav") or {}
    key = {"car": {k: car.get(k) for k in CAR_KEYS}, "nav": {k: nav.get(k) for k in NAV_KEYS},
           "next": (nav.get("next") or {}).get("text") if isinstance(nav.get("next"), dict) else nav.get("next"),
           "systems": _discrete(st.get("systems") or {}), "unread": st.get("unread")}
    return json.dumps(_discrete(key), sort_keys=True, default=str)


class DriverSilence:
    """The rule for one drive: the clock, its inputs from the car state, its events rows and the forced check-in.

 ``out`` is the record folder (``silence.json``, and ``events.jsonl`` when no open events file is given)."""

    def __init__(self, out: Any, *, t0: float = 0.0, events: Any = None) -> None:
        self.clock = new_clock(t0)
        self.out = Path(out) if out is not None else None
        self.events = events
        self._key: Optional[str] = None

    # ---- inputs
    def scene(self, t: float, state: Optional[dict]) -> None:
        """The car state read this turn: a change of its discrete state, and the car moving, are scene changes."""
        key = scene_key(state)
        if self._key is not None and key != self._key:
            self.clock.scene_change(t, SCENE_CHANGED)
        self._key = key
        if float(((state or {}).get("car") or {}).get("speedMph") or 0.0) > MOVING_MPH:
            self.clock.scene_change(t, SCENE_MOVING)

    # ---- output
    def poll(self, t: float) -> Optional[Any]:
        """The note or nudge due at ``t`` (a ``tau2.user.silence.SilenceEvent``), written as an events row, or None."""
        ev = self.clock.poll(t)
        if ev is not None:
            self.row(ev.row())
        return ev

    def line(self, said: str, ev: Optional[Any], kind: Optional[str], t: float) -> str:
        """His line after a note or a nudge: a note leaves it to him (silence is fine); after a nudge a model driver who
 said nothing checks in with the world's line. A scripted stand-in or a record's line is left as it is."""
        if ev is not None and ev.kind == _silence.NUDGE and not (said or "").strip() and kind in MODEL_DRIVERS:
            self.row({"t": round(t, 3), "kind": "silence_nudge_line", "text": self.clock.example})
            return self.clock.example
        return said

    def row(self, row: dict) -> None:
        text = json.dumps(row, default=str) + "\n"
        if self.events is not None and not getattr(self.events, "closed", False):
            self.events.write(text)
            self.events.flush()
        elif self.out is not None:
            self.out.mkdir(parents=True, exist_ok=True)
            with (self.out / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(text)

    # ---- the record
    def record(self) -> dict:
        return self.clock.record()

    def write(self) -> Optional[Path]:
        """``silence.json`` in the record folder (settings, counts, every note and nudge)."""
        if self.out is None:
            return None
        try:
            return self.clock.write(self.out)
        except OSError:
            return None
