# silence policy: the one silence rule for the user simulator in every world
"""When the line goes quiet, what the user simulator is told, and when she must speak.

Plain version: a person on a call who hears nothing for a few seconds does not panic; she looks at what is going on.
If the other side said "one moment", or she can see something happening, she waits. If nothing is happening, she asks
"Hello? Are you still there?". This module is that habit, shared by every world: after 4 s of quiet the user
simulator's next decision carries a short note saying so (and what she can see happening), again every further 4 s,
and only after 12 s with no speech, no tool activity and no change on screen or in the scene is she made to check in.

The idea follows Tau Voice's design (a silence note in the user's history, which only annotates). This file is our own
code: Tau Voice's annotation functions and constants are not used or copied (project rule "no tau code").

Rules:

1. The note. When neither side has spoken for ``note_after_s`` (4.0 s), the user simulator's next decision gets a
 note such as "(both quiet for 4 s; nothing has changed on the screen)". It is information, not an order.
2. The user decides. ``user_instruction`` is the short text every world adds to its user simulator: wait if the agent
 said it is working, a tool is running or the screen or scene is changing; check in naturally if nothing is.
3. The safety net. After ``nudge_after_s`` (12.0 s) with no speech from either side AND no tool activity AND no
 screen or scene change, the clock says "nudge": she checks in regardless.
4. The note repeats. Every further ``repeat_note_every_s`` (4.0 s) of the same silence adds another note. She is
 never forced to speak before the safety net.

A world keeps only its own "what is happening" signals (tool calls, screen frames, a THOR scene change, piano plays,
board writes) and feeds them in; it never sets its own check-in or silence timer
(``harness/tests/test_silence_policy_all_worlds.py`` fails if it does).

API: ``SilenceSettings``, ``SETTINGS``, ``SilenceClock`` (inputs ``speech``, ``speaking``, ``tool_activity``,
``tool_running``, ``scene_change``; output ``poll(now)`` -> ``SilenceEvent`` of kind "note" or "nudge", or None),
``note_text``, ``nudge_text``, ``user_instruction``, ``record_fields``, ``read_record``, ``page_tile``,
``count_events``, ``config_problems``, ``POLICY_VERSION``.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union

POLICY_VERSION = "silence_policy"
NOTE, NUDGE = "note", "nudge"
EVENT_KINDS = {NOTE: "silence_note", NUDGE: "silence_nudge"}  # the ``kind`` of an events row
_EPS = 1e-6


@dataclass(frozen=True)
class SilenceSettings:
    """The three numbers of the rule. One instance, ``SETTINGS``, is used by every world; tests may build others."""

    note_after_s: float = 4.0        # first note after this much quiet from both sides
    nudge_after_s: float = 12.0      # forced check-in after this much quiet with nothing happening at all
    repeat_note_every_s: float = 4.0  # a further note every this much of the same quiet

    def __post_init__(self) -> None:
        if not (0 < self.note_after_s <= self.nudge_after_s) or self.repeat_note_every_s <= 0:
            raise ValueError(f"bad silence settings {self}")

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "policy_version": POLICY_VERSION}


SETTINGS = SilenceSettings()


@dataclass
class SilenceEvent:
    """One note or nudge. ``quiet_s``: since anyone last spoke; ``inactive_s``: since anyone spoke or anything
 happened (a tool, the screen or scene); ``n``: the note's number in this quiet spell (1, 2,...), or the nudge's."""

    kind: str
    t: float
    quiet_s: float
    inactive_s: float
    n: int
    activity: Optional[str]  # what she can perceive happening, as said in the note (None: nothing)
    text: str = ""

    def row(self) -> dict[str, Any]:
        """An events row (``kind`` silence_note or silence_nudge), ready for a world's events file."""
        return {"t": round(self.t, 3), "kind": EVENT_KINDS[self.kind], "quiet_s": round(self.quiet_s, 2),
                "inactive_s": round(self.inactive_s, 2), "n": self.n, "activity": self.activity, "text": self.text,
                "policy_version": POLICY_VERSION}


# ------------------------------------------------------------------ the words
def note_text(quiet_s: float, activity: Optional[str] = None, *, scene: str = "the screen") -> str:
    """The note in her history: "(both quiet for 4 s; nothing has changed on the screen)"."""
    secs = max(1, int(quiet_s + _EPS))
    what = activity if activity else f"nothing has changed {scene_preposition(scene)} {scene}" if scene else "nothing has changed"
    return f"(both quiet for {secs} s; {what})"


# a place is "in" (the room, the house), a surface or a street is "on" (the screen, the board, the street)
_IN_SCENES = ("room", "scene", "house", "home", "kitchen", "car", "call")  # "on the street" reads fine (NYC)


def scene_preposition(scene: str) -> str:
    """ "in" for a place she is in (the room, the house), "on" for a surface she looks at or a street (the screen, the piano)."""
    last = (scene or "").strip().lower().rstrip(".").split(" ")[-1]
    return "in" if last in _IN_SCENES else "on"


def nudge_text(quiet_s: float, *, agent: str = "the assistant",
               example: str = "Hello? Are you still there?") -> str:
    """The safety-net note: nothing at all has happened for ``nudge_after_s``, so she checks in now."""
    secs = max(1, int(quiet_s + _EPS))
    return (f"(both quiet for {secs} s, and nothing is happening: {agent} has not spoken or done anything you can "
            f"see. Check in now with one short, natural line, for example \"{example}\")")


def user_instruction(*, agent: str = "the assistant", scene: str = "the screen",
                     example: str = "Hello? Are you still there?", wait: str = "say nothing") -> str:
    """The short instruction every world adds to its user simulator's prompt (approved by).

 ``agent`` names the other side as the world's prompt does (the assistant, the tutor, the teacher), ``scene`` what
 she watches (the screen, the room, the board, the piano), ``example`` a world-appropriate check-in, ``wait`` how
 her reply stays silent in that world."""
    return (f"Silence notes: a note such as \"(both quiet for 4 s; ...)\" tells you that neither you nor {agent} has "
            f"spoken for that long, and what you can see happening. It is not a cue to speak. If {agent} said it is "
            f"working on something, a tool is running, or {scene} is changing, wait: {wait}. If nothing is happening, "
            f"check in naturally, as a person would, for example \"{example}\". If a note asks you to check in, say one "
            f"short line.")


# ------------------------------------------------------------------ the state machine
@dataclass
class SilenceClock:
    """The rule for one call. Feed it what happens (times on the call's own clock, seconds) and ``poll(now)``.

 Inputs: ``speech(who, t_end)`` when a turn of speech ends (who: "user" or "agent"), ``speaking(who, on, t)`` while
 someone is audible, ``tool_activity(t)`` for a tool call or result, ``tool_running(on, t)`` while one is in flight,
 ``scene_change(t)`` for a changed screen frame, scene, board or instrument. ``poll(now)`` returns a note, a nudge or
 None, each at most once (the event is kept in ``events`` for the record)."""

    settings: SilenceSettings = SETTINGS
    t0: float = 0.0
    world: str = ""
    scene: str = "the screen"           # what she watches, for the note's words
    agent: str = "the assistant"        # the other side, for the nudge's words
    example: str = "Hello? Are you still there?"
    tools_visible: bool = True          # False: the note does not mention tools (she cannot perceive them)
    last_user_t: Optional[float] = None
    last_agent_t: Optional[float] = None
    last_tool_t: Optional[float] = None
    last_scene_t: Optional[float] = None
    scene_label: Optional[str] = None   # e.g. "the board changed"; default "<scene> changed"
    events: list = field(default_factory=list)
    _speaking: dict = field(default_factory=dict)
    _tools_on: int = 0
    _spell: Optional[float] = None      # quiet_since of the spell the notes count in
    _notes: int = 0
    _act_spell: Optional[float] = None  # inactive_since of the window the nudges count in
    _nudges: int = 0

    # ---- inputs
    def speech(self, who: str, t_end: float) -> None:
        if who == "user":
            self.last_user_t = max(t_end, self.last_user_t if self.last_user_t is not None else t_end)
        elif who == "agent":
            self.last_agent_t = max(t_end, self.last_agent_t if self.last_agent_t is not None else t_end)
        else:
            raise ValueError(f"who is user or agent, not {who!r}")

    def speaking(self, who: str, on: bool, t: float) -> None:
        """Someone is audible from ``t`` (on) or stopped at ``t`` (off: also their speech end)."""
        if on:
            self._speaking[who] = True
        else:
            if self._speaking.pop(who, None):
                self.speech(who, t)

    def tool_activity(self, t: float) -> None:
        self.last_tool_t = max(t, self.last_tool_t if self.last_tool_t is not None else t)

    def tool_running(self, on: bool, t: float) -> None:
        self._tools_on = max(0, self._tools_on + (1 if on else -1))
        self.tool_activity(t)

    def scene_change(self, t: float, label: Optional[str] = None) -> None:
        self.last_scene_t = max(t, self.last_scene_t if self.last_scene_t is not None else t)
        self.scene_label = label

    # ---- derived
    def anyone_speaking(self) -> bool:
        return any(self._speaking.values())

    def quiet_since(self, now: float) -> float:
        """When the last speech from either side ended (the call start if none yet); ``now`` while someone speaks."""
        if self.anyone_speaking():
            return now
        return max(x for x in (self.t0, self.last_user_t, self.last_agent_t) if x is not None)

    def inactive_since(self, now: float) -> float:
        """When anything last happened: speech, a tool, a screen or scene change; ``now`` while a tool runs."""
        if self._tools_on:
            return now
        return max(x for x in (self.quiet_since(now), self.last_tool_t, self.last_scene_t) if x is not None)

    def activity(self, now: float) -> Optional[str]:
        """What she can perceive happening in this quiet spell, in the note's words (None: nothing)."""
        if self.tools_visible and self._tools_on:
            return f"{self.agent} is doing something (a tool is running)"
        q = self.quiet_since(now)
        cand = []
        if self.last_scene_t is not None and self.last_scene_t > q:
            cand.append((self.last_scene_t, self.scene_label or f"{self.scene} changed"))
        if self.tools_visible and self.last_tool_t is not None and self.last_tool_t > q:
            cand.append((self.last_tool_t, f"{self.agent} did something"))
        if not cand:
            return None
        t, what = max(cand)
        ago = max(0, int(now - t + _EPS))
        return f"{what} {ago} s ago" if ago else f"{what} just now"

    def due(self, now: float) -> Optional[str]:
        """What ``poll`` would return now, without taking it: "nudge", "note" or None."""
        q0 = self.quiet_since(now)
        quiet = now - q0
        if quiet + _EPS < self.settings.note_after_s:
            return None
        a0 = self.inactive_since(now)
        nudges = self._nudges if self._act_spell == a0 else 0
        if now - a0 + _EPS >= self.settings.nudge_after_s * (nudges + 1):
            return NUDGE
        notes = self._notes if self._spell == q0 else 0
        if quiet + _EPS >= self.settings.note_after_s + notes * self.settings.repeat_note_every_s:
            return NOTE
        return None

    # ---- output
    def poll(self, now: float) -> Optional[SilenceEvent]:
        """The note or nudge due now (taken: it will not be returned again), or None.

 Several notes due at once (a world that polls rarely) come out as one note with the full quiet time; a nudge
 takes the place of a note due at the same moment, and counts as that note."""
        kind = self.due(now)
        if kind is None:
            return None
        q0, a0 = self.quiet_since(now), self.inactive_since(now)
        if self._spell != q0:
            self._spell, self._notes = q0, 0
        if self._act_spell != a0:
            self._act_spell, self._nudges = a0, 0
        quiet = now - q0
        # every note due by now is taken by this event (one at most per poll)
        caught = 1 + int((quiet - self.settings.note_after_s + _EPS) // self.settings.repeat_note_every_s)
        self._notes = max(self._notes + 1, caught)
        if kind == NUDGE:
            self._nudges += 1
            ev = SilenceEvent(NUDGE, now, quiet, now - a0, self._nudges, None)
            ev.text = nudge_text(quiet, agent=self.agent, example=self.example)
        else:
            act = self.activity(now)
            ev = SilenceEvent(NOTE, now, quiet, now - a0, self._notes, act)
            ev.text = note_text(quiet, act, scene=self.scene)
        self.events.append(ev.row())
        return ev

    # ---- the record
    def counts(self) -> dict[str, int]:
        return count_events(self.events)

    def record(self) -> dict[str, Any]:
        """For run_meta.json (key ``silence``) and ``silence.json``: the settings, the counts and every event."""
        return {**record_fields(self.world), **self.counts(), "events": list(self.events)}

    def write(self, record_dir: Union[str, os.PathLike]) -> Path:
        """``<record_dir>/silence.json`` (the record above). Call at the end of the call (and on the way out)."""
        p = Path(record_dir) / "silence.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.record(), indent=1), encoding="utf-8")
        tmp.replace(p)
        return p


def record_fields(world: str = "") -> dict[str, Any]:
    """The settings as written into every call record (run_meta.json ``silence``, silence.json)."""
    return {"world": world, "policy_version": POLICY_VERSION, "settings": SETTINGS.as_dict()}


def count_events(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """``{"notes": n, "nudges": m}`` from events rows (any rows; only silence_note and silence_nudge count)."""
    rows = list(rows)
    return {"notes": sum(1 for r in rows if r.get("kind") == EVENT_KINDS[NOTE]),
            "nudges": sum(1 for r in rows if r.get("kind") == EVENT_KINDS[NUDGE])}


def read_record(record_dir: Union[str, os.PathLike]) -> dict[str, Any]:
    """A call's silence record: ``silence.json``, else the ``silence`` entry of run_meta.json, setup.json or
 outcome.json ({} for a call before the policy)."""
    d = Path(record_dir)
    for name, key in (("silence.json", None), ("run_meta.json", "silence"), ("setup.json", "silence"),
                      ("outcome.json", "silence")):
        p = d / name
        if p.is_file():
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            doc = doc.get(key) if key else doc
            if isinstance(doc, dict) and doc.get("policy_version"):
                return doc
    return {}


def page_tile(record_dir: Union[str, os.PathLike]) -> dict[str, str]:
    """The call page tile "Silence notes / nudges": the two counts, the settings on hover."""
    rec = read_record(record_dir)
    if not rec:
        return {"label": "Silence notes / nudges", "value": "not recorded",
                "title": "a call before the silence policy"}
    s = rec.get("settings") or {}
    title = (f"note after {s.get('note_after_s')} s of quiet, again every {s.get('repeat_note_every_s')} s; check-in "
             f"forced after {s.get('nudge_after_s')} s with nothing happening; {rec.get('policy_version')}")
    return {"label": "Silence notes / nudges", "value": f"{int(rec.get('notes') or 0)} / {int(rec.get('nudges') or 0)}",
            "title": title}


def page_tile_html(record_dir: Union[str, os.PathLike]) -> str:
    """The tile as a small HTML fragment, for page builders without a tile helper of their own."""
    import html

    t = page_tile(record_dir)
    return (f'<div class="tile silence-tile" title="{html.escape(t["title"])}"><span class="k">{html.escape(t["label"])}'
            f'</span> <span class="v">{html.escape(t["value"])}</span></div>')


# ------------------------------------------------------------------ the gate (worlds keep no timer of their own)
# config keys that would be a world's own check-in or silence timer
BANNED_KEYS = frozenset({"silence_checkin_s", "checkin_after_s", "check_in_after_s", "nudge_after_s", "silent_turn_s",
                         "silence_annotation_threshold_s", "silence_annotation_threshold_seconds", "assistant_quiet_s",
                         "quiet_check_in_s", "silence_note_s", "silence_nudge_s"})


def config_problems(doc: Any, *, where: str = "world.yaml") -> list[str]:
    """Places where a world config sets its own check-in or silence timer (any key of ``BANNED_KEYS``)."""
    out: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                p = f"{path}.{k}" if path else str(k)
                if str(k) in BANNED_KEYS:
                    out.append(f"{where}: {p} sets a silence or check-in timer; remove it (tau2.user.silence decides)")
                walk(v, p)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(doc, "")
    return out


__all__ = ["POLICY_VERSION", "NOTE", "NUDGE", "EVENT_KINDS", "SilenceSettings", "SETTINGS", "SilenceEvent",
           "SilenceClock", "note_text", "scene_preposition", "nudge_text", "user_instruction", "record_fields", "count_events",
           "read_record", "page_tile", "page_tile_html", "BANNED_KEYS", "config_problems"]
