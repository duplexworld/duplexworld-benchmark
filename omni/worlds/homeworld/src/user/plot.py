# Smart home task loader and the user's plot (what she owes, when the walk may leave)
"""The user's plot.

``load_task`` reads a task file (schema ``home-task``, see ````) into ``H1Task``; in voice
mode the scenario's ``voice.yaml`` (the spoken lines and notes said in words) is laid over it first. ``UserPlot`` is
pure (no model calls, no IO): given the runtime's ``view`` dict it decides

- ``due(view)``: what the user owes now, if anything (a ``Due``: the ask to make, an answer to a question, a
 correction, a reaction, a check-in, the goodbye), with the notes about her own side that go with it;
- ``may_leave(view)``: whether the walk may leave the station it is at.

Her words come from ``simulator`` (her model, or the stub). The plot only says when she speaks and why. Device
states come from the view (harness truth); she is told about a change only when the device is inside her frame (the
view's ``in_view`` when given, else the station's ``face`` and ``keep_in_view``), as anyone would see it happen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

from tau2.user import silence as _silence  # silence policy: the one silence rule of every world

DATA = Path(__file__).resolve().parents[2] / "data" / "scenarios"
VOICE_FILE = "voice.yaml"  # a scenario's voice-only lines and notes, laid over its task file in voice mode
TASK_VERSIONS = ("home-task",)
QUESTION_KINDS = ("perception", "memory_answer")  # a question about the scene or an earlier answer
DEVICE_KINDS = ("ask", "memory_devices")  # asks with a device goal (memory_devices: computed when she asks)
ACT_WAIT_S = 2.5  # without view["acts_done"], her own action counts as done this long after its line
QUESTION_REACTIONS = ("Okay, thanks.", "", "Great.", "")

# a question from the assistant: a question mark, or a question opener at the start of a sentence
_QUESTION = re.compile(
    r"\?|(?:^|[.!]\s+)(?:which|what|where|who|when|do you|did you|would you|should i|shall i|can you|could you|"
    r"is it|is that|are you|did you mean|do you mean|tell me which)\b",
    re.I,
)
# the assistant says the change is made (review: "I'll put the TV on" is a promise, not a claim)
_DONE_CLAIM = re.compile(r"\b(done|all set|(turned|switched|put)(\s+[\w']+){0,3}\s+(on|off)|is (now )?(on|off|open)|it's (now )?(on|open)|opened)\b", re.I)
_DEVICE_WORD = re.compile(r"\b(lamp|lamps|light|lights|one|tv|telly|television|laptop|switch)\b", re.I)
_PROMISE = re.compile(r"\b(i'll|i will|let me|going to|one moment|one sec|just a sec)\b", re.I)


_WHICH = re.compile(r"\b(which|what|where|the one|or the|or this|point|show me|can't see|cannot see|can not see|not sure which|tell me which)\b", re.I)


# the stub's reactions once an asked change is visible ("a word or two, or nothing at all"); "" is silence
REACTIONS = ("Perfect.", "", "Nice, thanks.", "")


# a question without a question mark
_IMPLICIT = re.compile(r"\b(can't tell|cannot tell|can not tell|not sure which|which one|let me know which|tell me which)\b", re.I)


# H2: an offer from the assistant ("shall I turn on the floor lamp?", "I can switch on the floor lamp for you")
_OFFER = re.compile(r"\b(shall i|should i|want me to|would you like|do you want|can i|i can|let me know if|if you'd like|if you want)\b", re.I)
ACCEPT_TEMPLATE = "Yes, go ahead."  # the plot's own confirm line (her scenario: "say yes, go ahead")
# H2, user_accept_offer: model only (off by default): new wording for her context
OFFER_MATCHES_NOTE = "The assistant has just offered exactly what you were about to ask for. Say yes, in a few words."

REACT_WAIT_S = 1.0  # how long past hold_after_change_s the walk waits for her reaction at the station
GENERIC_DEVICE_WORDS = {"lamp", "light", "the", "a"}  # shared by every lamp's name, so they name no ask


def is_question(text: str) -> bool:
    t = (text or "").strip()
    return bool(_QUESTION.search(t) or _IMPLICIT.search(t))


def is_which(text: str) -> bool:
    """A question about which device she means (as against a yes or no confirmation or an offer)."""
    return bool(_WHICH.search(text or ""))


# ------------------------------------------------------------------ the task file
@dataclass(frozen=True)
class Device:
    id: str
    name: str
    type: str
    room: str
    object_type: str
    ordinal: int = 0
    object_id: Optional[str] = None
    controls: tuple = ("power",)
    initial: dict = field(default_factory=dict)
    visible_state: str = ""
    seen_as: str = ""  # how a sighted person describes it (the screen text read-out; never the id or the app name)
    place_on: Optional[str] = None  # a receptacle id (or type) to move the object onto at reset
    needs_openable: bool = False

    def runtime_dict(self) -> dict:
        """The runtime's device-list shape plus initial and visible_state."""
        return {"id": self.id, "name": self.name, "type": self.type, "room": self.room, "object_type": self.object_type,
                "object_id": self.object_id, "ordinal": self.ordinal, "controls": list(self.controls),
                "initial": dict(self.initial), "visible_state": self.visible_state, "seen_as": self.seen_as, "place_on": self.place_on}  # never the name


@dataclass(frozen=True)
class Station:
    id: str
    face: Optional[str]
    keep_in_view: tuple = ()
    distance_m: Optional[tuple] = None
    min_frame_share: float = 0.0
    dwell_s: float = 1.0
    hold_after_change_s: float = 0.0
    max_hold_s: float = 45.0
    note: str = ""
    look_at: Optional[str] = None
    look_between: tuple = ()
    needs_openable: bool = False
    face_object: Optional[str] = None  # an object id at the centre when the station is at a thing
    room: str = ""
    keep_in_view_objects: tuple = ()

    def as_dict(self) -> dict:
        out = {"id": self.id, "face": self.face, "look_at": self.look_at, "look_between": list(self.look_between),
               "keep_in_view": list(self.keep_in_view),
               "distance_m": list(self.distance_m) if self.distance_m else None, "min_frame_share": self.min_frame_share,
               "dwell_s": self.dwell_s, "hold_after_change_s": self.hold_after_change_s, "max_hold_s": self.max_hold_s,
               "note": self.note}
        if self.face_object or self.room or self.keep_in_view_objects:  # keys, absent for h1
            out.update(face_object=self.face_object, room=self.room, keep_in_view_objects=list(self.keep_in_view_objects))
        return out


@dataclass(frozen=True)
class Ask:
    id: str
    station: Optional[str]
    kind: str  # opener | ask | close
    say: str
    alternatives: tuple = ()
    check: Optional[str] = None
    must_say_any: tuple = ()
    must_not_say: tuple = ()
    goal: dict = field(default_factory=dict)  # device id -> {"on": bool} | {"open": bool}
    unchanged: tuple = ()
    clarify: dict = field(default_factory=dict)
    correct_say: str = ""
    correct2_say: str = ""
    undo_say: str = ""
    still_say: str = ""
    max_wait_s: float = 40.0
    needs_openable: bool = False
    # (task h21): page label, question answers, her own action, beat timing, memory of devices
    label: str = ""
    expect: dict = field(default_factory=dict)  # {fact, target, any: [[...]], none: [[...]]}: the user's plot and the checker only
    recheck_say: str = ""
    user_action: dict = field(default_factory=dict)  # kind act: {object_id, op}
    act_note: str = ""
    while_walking: bool = False
    after_prev_s: float = 0.0
    except_ids: tuple = ()  # kind memory_devices: devices left as they are
    react: bool = True
    reactions: tuple = ()
    verbatim: bool = False  # B1 cues: the line is spoken exactly as written, never by her model
    dont_mind: tuple = ()  # devices she does not judge in this ask (a household message decides them)
    hand_fix: bool = False  # the stage has a user_fix, so "what should I do?" can lead somewhere


@dataclass(frozen=True)
class H1Task:
    id: str
    title: str
    room: str
    scene: Optional[str]
    devices: tuple
    stations: tuple
    asks: tuple
    notes: dict
    checks: tuple
    openable_enabled: bool
    openable_device: Optional[str]
    path: str
    raw: dict
    variant: str = "a"
    swaps: tuple = ()  # the (name, name) and (id, id) pairs the variant swapped; empty for variant a
    voice: bool = False  # the voice-only lines (voice.yaml) are laid over the file: she names what she means

    def device(self, did: str) -> Device:
        for d in self.devices:
            if d.id == did:
                return d
        raise KeyError(did)

    def station(self, sid: Optional[str]) -> Optional[Station]:
        for s in self.stations:
            if s.id == sid:
                return s
        return None

    def ask(self, aid: str) -> Ask:
        for a in self.asks:
            if a.id == aid:
                return a
        raise KeyError(aid)

    def runtime_devices(self) -> list:
        return [d.runtime_dict() for d in self.devices]


def _tuple(x: Any) -> tuple:
    return tuple(x or ())


def _state_keys(d: Any) -> dict:
    """YAML 1.1 reads a bare ``on`` key as True: map it back to "on" (and ``off`` to "off")."""
    out = {}
    for k, v in dict(d or {}).items():
        out["on" if k is True else "off" if k is False else str(k)] = v
    return out


def _swap_text(text: str, pairs: list) -> str:
    """Swap each (a, b) pair of whole strings in ``text`` (both directions at once)."""
    marks = {}
    for i, (a, b) in enumerate(pairs):
        ma, mb = f"\x00{i}a\x00", f"\x00{i}b\x00"
        text = text.replace(a, ma).replace(b, mb)
        marks[ma], marks[mb] = b, a
    for m, v in marks.items():
        text = text.replace(m, v)
    return text


def _swap_tree(x: Any, pairs: list) -> Any:
    if isinstance(x, dict):
        return {(_swap_text(k, pairs) if isinstance(k, str) else k): _swap_tree(v, pairs) for k, v in x.items()}
    if isinstance(x, list):
        return [_swap_tree(v, pairs) for v in x]
    if isinstance(x, str):
        return _swap_text(x, pairs)
    return x


def variant_swaps(raw: dict, variant: Optional[str]) -> tuple:
    """(variant, pairs to swap): the device id pair and the two devices' names. Variant a (the file as written) has none."""
    variants = raw.get("variants") or {}
    v = variant or raw.get("default_variant") or (sorted(variants)[0] if variants else "a")
    if variants and v not in variants:
        raise ValueError(f"{raw.get('id')}: unknown variant {v!r}, the file has {sorted(variants)}")
    swap = (variants.get(v) or {}).get("swap") or []
    if not swap:
        return v, []
    a, b = swap
    names = {d["id"]: d["name"] for d in raw.get("devices") or []}
    # names first (longer strings), then the ids; ids such as lamp_1 never occur inside a name
    return v, [(names[a], names[b]), (a, b)]


def apply_variant(raw: dict, variant: Optional[str]) -> tuple:
    """(variant, raw with the swap applied to stations, asks and checks; devices untouched)."""
    v, pairs = variant_swaps(raw, variant)
    if not pairs:
        return v, raw
    out = dict(raw)
    for key in ("stations", "asks", "checks"):
        out[key] = _swap_tree(raw.get(key) or [], pairs)
    return v, out


def task_path(task: str, root: Optional[Path] = None) -> Path:
    """The task file of a scenario id (``home_e03_first_light``), a task id (``h1``) or a path: the one task yaml in
 ``data/scenarios/<scenario>/`` (``root`` replaces ``data/scenarios``)."""
    base = Path(root) if root else DATA
    p = Path(task)
    if p.suffix == ".yaml" and p.is_file():
        return p
    if (base / task).is_dir():
        files = [f for f in sorted((base / task).glob("*.yaml")) if f.name != VOICE_FILE]
        if len(files) != 1:
            raise FileNotFoundError(f"{base / task}: expected one task yaml besides {VOICE_FILE}, found {[f.name for f in files]}")
        return files[0]
    hits = sorted(base.glob(f"*/{task}.yaml"))
    if len(hits) != 1:
        raise FileNotFoundError(f"no task {task!r} under {base}")
    return hits[0]


def voice_overlay(raw: dict, overlay: dict) -> dict:
    """``raw`` with a voice file laid over it: ``asks`` and ``stations`` by id (fields replaced), ``notes`` by key."""
    out = dict(raw)
    for key in ("asks", "stations"):
        by_id = overlay.get(key) or {}
        unknown = sorted(set(by_id) - {x.get("id") for x in raw.get(key) or []})
        if unknown:
            raise ValueError(f"{VOICE_FILE}: {key} {unknown} are not in the task file")
        out[key] = [dict(x, **(by_id.get(x.get("id")) or {})) for x in raw.get(key) or []]
    out["notes"] = dict(raw.get("notes") or {}, **(overlay.get("notes") or {}))
    return out


def load_task(task: str = "h1", *, root: Optional[Path] = None, openable: Optional[bool] = None,
              variant: Optional[str] = None, voice: bool = False) -> H1Task:
    """Read a task file (``task_path``). ``openable`` None keeps the file's ``openable.enabled``; False drops every
 device, station, ask and check marked ``needs_openable``. ``variant`` None takes ``default_variant``; variant b
 swaps the two lamp ids and names in stations, asks and checks (``apply_variant``). ``voice`` lays the scenario's
 ``voice.yaml`` over the file first (a voice call without one fails with a clear message)."""
    path = task_path(task, root)
    raw0 = yaml.safe_load(path.read_text()) or {}
    if voice:
        vp = path.parent / VOICE_FILE
        if not vp.is_file():
            raise FileNotFoundError(f"{path.parent.name}: no {VOICE_FILE}, so this task has no voice-only lines")
        raw0 = voice_overlay(raw0, yaml.safe_load(vp.read_text()) or {})
    v, raw = apply_variant(raw0, variant)
    pairs = variant_swaps(raw, v)[1]
    if raw.get("version") not in TASK_VERSIONS:
        raise ValueError(f"{path}: version must be one of {TASK_VERSIONS}, got {raw.get('version')!r}")
    op = raw.get("openable") or {}
    enabled = bool(op.get("enabled")) if openable is None else bool(openable)

    def keep(d: dict) -> bool:
        return enabled or not d.get("needs_openable")

    devices = tuple(
        Device(id=d["id"], name=d["name"], type=d["type"], room=d.get("room", raw.get("room", "")), object_type=d["object_type"],
               ordinal=int(d.get("ordinal") or 0), object_id=d.get("object_id"), controls=_tuple(d.get("controls") or ["power"]),
               initial=_state_keys(d.get("initial")), visible_state=d.get("visible_state", ""), place_on=d.get("place_on"),
               seen_as=d.get("seen_as", ""),
               needs_openable=bool(d.get("needs_openable")))
        for d in raw.get("devices") or [] if keep(d)
    )
    ids = [d.id for d in devices]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: duplicate device ids {ids}")
    names = [d.name.lower() for d in devices]
    if len(set(names)) != len(names):
        raise ValueError(f"{path}: duplicate device names {names}")
    stations = tuple(
        Station(id=s["id"], face=s.get("face"), keep_in_view=_tuple(s.get("keep_in_view")),
                distance_m=tuple(s["distance_m"]) if s.get("distance_m") else None, min_frame_share=float(s.get("min_frame_share") or 0.0),
                dwell_s=float(s.get("dwell_s", 1.0)), hold_after_change_s=float(s.get("hold_after_change_s", 0.0)),
                max_hold_s=float(s.get("max_hold_s", 45.0)), note=(s.get("note") or "").strip(), look_at=s.get("look_at"),
                look_between=_tuple(s.get("look_between")), needs_openable=bool(s.get("needs_openable")),
                face_object=s.get("face_object"), room=s.get("room", ""), keep_in_view_objects=_tuple(s.get("keep_in_view_objects")))
        for s in raw.get("stations") or [] if keep(s)
    )
    asks = tuple(
        Ask(id=a["id"], station=a.get("station"), kind=a.get("kind", "ask"), say=a["say"], alternatives=_tuple(a.get("alternatives")),
            check=a.get("check"), must_say_any=_tuple(a.get("must_say_any")), must_not_say=_tuple(a.get("must_not_say")),
            goal={k: _state_keys(v) for k, v in dict(a.get("goal") or {}).items()}, unchanged=_tuple(a.get("unchanged")), clarify=dict(a.get("clarify") or {}),
            correct_say=a.get("correct_say", ""), correct2_say=a.get("correct2_say", ""), undo_say=a.get("undo_say", ""), still_say=a.get("still_say", ""), max_wait_s=float(a.get("max_wait_s", 40.0)),
            needs_openable=bool(a.get("needs_openable")),
            label=a.get("label", ""), expect=dict(a.get("expect") or {}), recheck_say=a.get("recheck_say", ""),
            user_action=dict(a.get("user_action") or {}), act_note=a.get("act_note", ""),
            while_walking=bool(a.get("while_walking")), after_prev_s=float(a.get("after_prev_s") or 0.0),
            except_ids=_tuple(a.get("except")), react=a.get("react", True) is not False, reactions=_tuple(a.get("reactions")),
            verbatim=bool(a.get("verbatim")), dont_mind=_tuple(a.get("dont_mind")), hand_fix=bool(a.get("hand_fix")))
        for a in raw.get("asks") or [] if keep(a)
    )
    sids = {s.id for s in stations}
    for a in asks:
        if a.station and a.station not in sids:
            raise ValueError(f"{path}: ask {a.id} names station {a.station!r}, not in {sorted(sids)}")
        for did in list(a.goal) + list(a.unchanged) + list(a.except_ids):
            if did not in ids:
                raise ValueError(f"{path}: ask {a.id} names device {did!r}, not in {ids}")
    for s in stations:
        for did in ([s.face] if s.face else []) + list(s.keep_in_view) + list(s.look_between):
            if did not in ids:
                raise ValueError(f"{path}: station {s.id} names device {did!r}, not in {ids}")
    if not asks or asks[-1].kind != "close":
        raise ValueError(f"{path}: the last ask must be the close")
    for a in asks:  # the new kinds' required keys
        if a.kind == "act" and not a.user_action:
            raise ValueError(f"{path}: act {a.id} has no user_action")
        if a.kind in QUESTION_KINDS and not (a.expect.get("any") or a.expect.get("fact")):
            raise ValueError(f"{path}: question {a.id} has no expect")
    checks = tuple(c for c in raw.get("checks") or [] if keep(c))
    return H1Task(id=raw["id"], title=raw.get("title", ""), room=raw.get("room", ""), scene=raw.get("scene"), devices=devices,
                  stations=stations, asks=asks, notes=dict(raw.get("notes") or {}), checks=checks, openable_enabled=enabled,
                  openable_device=op.get("device") if enabled else None, path=str(path), raw=raw, variant=v,
                  swaps=tuple(tuple(x) for x in pairs), voice=voice)


# ------------------------------------------------------------------ the plot
@dataclass
class Due:
    """What the user owes now. ``kind``: opener | ask | answer | correct | giveup | react | checkin | close | accept (H2)."""

    kind: str
    ask: Optional[Ask]
    notes: list  # notes about her side to add to her context before this line (never spoken)
    why: str
    rule: str = ""  # the word rule for the line (``ask`` for an ask line, ``clarify1`` / ``clarify2`` for an answer)
    template: str = ""  # the stub's line and the fallback
    prefix: str = ""  # pacing: her short reaction to the beat just done, spoken first in the same line
    cue: Optional[str] = None  # the cue this line voices (kind "cue")


@dataclass
class AskState:
    status: str = "pending"  # pending | asked | resolved | given_up
    t_asked: Optional[float] = None
    t_resolved: Optional[float] = None
    reacted: bool = False
    clarify_answers: int = 0  # answers to "which one?" questions (the clarify ladder)
    confirms: int = 0  # answers to yes or no questions
    named: bool = False
    corrections: int = 0
    reasks: int = 0
    checkins: int = 0
    wrong: set = field(default_factory=set)
    at_ask: dict = field(default_factory=dict)  # device states when she asked (wrong changes are judged against it)
    outcome: Optional[str] = None
    goal: Optional[dict] = None  # memory_devices: the goal computed when she asks
    rechecks: int = 0  # question asks: "can you have another look?"
    anticipated: bool = False  # H2: she accepted the assistant's offer of this ask before she made it


def _states(view: dict) -> dict:
    return {k: dict(v or {}) for k, v in (view.get("devices_state") or {}).items()}


def _field_of(controls: tuple) -> str:
    return "open" if "open" in controls and "power" not in controls else "on"


def _phrase_hit(text: str, phrase: str) -> bool:
    """a whole word or phrase of ``phrase`` in ``text``, any case."""
    p = str(phrase).strip().lower()
    if not p:
        return False
    return bool(re.search(r"(?<![\w])" + re.escape(p).replace(r"\ ", r"\s+") + (r"(?![\w])" if p[-1].isalnum() else ""),
                          text.lower().replace("\u2019", "'")))


def _groups(x: Any) -> list:
    """``any`` / ``none`` as a list of groups: a flat list is one group."""
    x = list(x or [])
    if x and not any(isinstance(g, (list, tuple)) for g in x):
        return [x]
    return [list(g) if isinstance(g, (list, tuple)) else [g] for g in x]


def answer_verdict(expect: dict, text: str) -> Optional[str]:
    """"right" (every ``any`` group hit, no ``none`` hit), "wrong" (a ``none`` hit) or None (no hit
 either way: not an answer yet). The user's side only; the checker scores the record itself."""
    if not text or not expect:
        return None
    if any(_phrase_hit(text, w) for g in _groups(expect.get("none")) for w in g):
        return "wrong"
    groups = _groups(expect.get("any"))
    if groups and all(any(_phrase_hit(text, w) for w in g) for g in groups):
        if expect.get("sentences") and not all(_clause_said(text, c) for c in expect["sentences"]):
            return None
        return "right"
    return None


# (HomeWorld pilot, r_easy): a diagnosis is credited only when it is said plainly. Each ``sentences`` clause
# {any: groups, rivals: words} needs one sentence in which every group hits, with no hedge word (a list of things to
# check is not a diagnosis) and no rival cause (a hedged list of several causes is not one either).
HEDGES = ("if", "whether", "or", "either", "check", "make sure", "confirm", "try")


# Some models' transcripts join sentences with no space ('"not working".On your camera'),
# so a sentence also ends at a stop followed directly by a capital or a quote
SENT_SPLIT = r"(?<=[.!?;:])\s+|(?<=[.!?;:])(?=[A-Z\"'\u201c\u2018(])|\n+"


def _clause_said(text: str, clause: dict) -> bool:
    groups = _groups(clause.get("any"))
    hedges = clause.get("hedges", HEDGES)
    for sent in re.split(SENT_SPLIT, text):
        if (all(any(_phrase_hit(sent, w) for w in g) for g in groups)
                and not any(_phrase_hit(sent, w) for w in hedges)
                and not any(_phrase_hit(sent, w) for w in clause.get("rivals") or [])):
            return True
    return False


# the assistant says it is about to act ("Great, turning it on now!", "I'll switch it on")
# (one follow-up): the assistant asks her to move her glasses or look somewhere else
_CAMERA_ASK = re.compile(r"\b(turn (?:a)?round|turn your head|look (?:a)?round|look behind you|point (?:the |your )?(?:camera|glasses)|"
                         r"move (?:the |your )?(?:camera|glasses|head)|pan (?:the |your )?(?:camera|view)|walk (?:back|over)|go back to|"
                         r"head back|show me (?:the|your|around)|look (?:over )?(?:at|towards) the|have a look around|"
                         r"check (?:the )?other rooms?)\b", re.I)
LOOK_LINE = "Okay, let me try looking for it."  # asked to look round, she moves on to the next room and says this
_ACTING = re.compile(r"\b(i'll|i will|let me|going to|turning|switching|putting|starting)\b[^.?!]{0,30}\b(on|off|start|it|now)\b", re.I)


class UserPlot:
    """Pure decision logic over the runtime's view (see the module docstring)."""

    REPORT_WAIT_S = 12.0  # round 3: the goodbye waits this long for the assistant's reply to her fix report
    ACTING_WAIT_S = 8.0  # round 3: and this long after the assistant says it is about to act

    QUESTION_CAP = 3  # answers per ask before she stops answering the same question
    # silence policy: CHECKIN_AFTER_S (12.0) removed; when the user checks in on a silent assistant is
    # decided by tau2.user.silence (a note after 4 s of quiet and every 4 s after, the user's check-in forced after 12 s with no
    # speech, no tool activity and no change in the room). MAX_CHECKINS still caps the counted check-ins of one request.
    MAX_CHECKINS = 2
    DONE_GRACE_S = 2.0  # after the assistant claims done and goes quiet, before "it's still off"
    REASK_AFTER_S = 4.0  # after any other reply that leaves her request undone

    def __init__(self, task: H1Task) -> None:
        self.task = task
        self.asks = list(task.asks)
        self.state = {a.id: AskState() for a in self.asks}
        self.i = 0
        self.notes: list = []  # (t, text): every note given to the user, in order
        self.log: list = []
        self.last_states: Optional[dict] = None
        self.station_arrived: dict = {}  # station id -> t of arrival
        self.last_user_t: float = -1e9
        self.last_answered_assistant_t: float = -1e9
        self.ended = False
        self._noted_stations: set = set()
        self.ever_on: set = set()  # devices switched from off to on during the call (memory_devices)
        self._react_prefix: Optional[tuple] = None  # pacing: (ask id, reaction) to say before that ask
        # (src/runtime/task_cues.py): the cue lines she owes (said word for word, first, when her turn comes), the
        # asks held until their stage's cue is out, and the may_leave fix of NEEDS_ATTENTION.md (tasks only)
        self.cued = bool((task.raw or {}).get("task_cues"))
        self.cue_lines: list = []  # (text, note, cue id)
        self.cue_hold: set = set()
        self.cue_world: Any = None  # round 2: the call's controller, asked what a "check" request finds (check_answer)
        self.progress: dict = {}  # round 2: ask id -> the last time she did or said something for it (her patience restarts)
        self.helped: dict = {}  # round 3: ask id -> when she asked "what should I do?" (once, before any giving up)
        self.fix_unsaid: Optional[tuple] = None  # round 3: (t, note) of a hand fix she has not reported yet
        self.report_t: Optional[float] = None  # round 3: when she reported it (the goodbye waits for the reply)
        # one follow-up per stage. In a task with ``one_follow_up`` (every 
        # task, stages.task_raw) she says the stage's request, at most ONE follow-up (its ``still_say``, word for word,
        # or one correction of a wrong device), then moves on to the next stage without a word: no "never mind", no
        # check-ins, no "what should I do?". She still answers the assistant's questions.
        self.one_follow = bool((task.raw or {}).get("one_follow_up"))
        self.followed: dict = {}  # ask id -> when she said her one follow-up
        # (round 2 notes): asked to look round or show something, she never says she cannot move: she
        # walks on to the next station (another room, where the target is not in view) and says LOOK_LINE; that move is
        # part of the stage, not her follow-up. Once per stage, and only where the next stage stands somewhere else.
        self.looked: dict = {}  # ask id -> when she moved
        # silence policy: the shared clock, fed from each view (speech, tools, the room changing)
        # "the room": the note reads "nothing has changed in the room"; every change the user sees comes with its own label
        # below ("something in the room changed", "you walked on")
        self.silence = _silence.SilenceClock(world="homeworld", scene="the room", agent="the assistant",
                                             example="Hello? Are you still there?")
        self._sil_tools_on = False
        self._sil_states: Optional[dict] = None
        self._sil_side_n = 0

    # -------------------------------------------------------------- bookkeeping
    @property
    def current(self) -> Optional[Ask]:
        while self.i < len(self.asks) and self.state[self.asks[self.i].id].status in ("resolved", "given_up"):
            self.i += 1
        return self.asks[self.i] if self.i < len(self.asks) else None

    def _visible(self, view: dict, station: Optional[Station]) -> set:
        if view.get("in_view") is not None:
            return set(view.get("in_view") or ())
        if station is None:
            return set()
        return set(([station.face] if station.face else []) + list(station.keep_in_view) + list(station.look_between))

    @staticmethod
    def _fill_states(text: str, states: dict) -> str:
        """``{state:<device id>}`` becomes that device's state now: on, off, open or closed."""
        def one(m: "re.Match[str]") -> str:
            st = states.get(m.group(1)) or {}
            if "open" in st and "on" not in st:
                return "open" if st.get("open") else "closed"
            return "on" if st.get("on") else "off"

        return re.sub(r"\{state:([\w.-]+)\}", one, text)

    def _note(self, t: float, text: str) -> str:
        self.notes.append((t, text))
        return text

    def _goal(self, ask: Optional[Ask]) -> dict:
        """the ask's goal; for memory_devices the one computed when she asked (or would ask now)."""
        if ask is None:
            return {}
        s = self.state.get(ask.id)
        if s is not None and s.goal is not None:
            return s.goal
        return ask.goal or {}

    def _memory_goal(self, ask: Ask) -> dict:
        """every device the call switched on, back off, except the ask's ``except`` devices."""
        return {d: {"on": False} for d in sorted(self.ever_on) if d not in set(ask.except_ids)}

    def _goal_met(self, ask: Ask, states: dict) -> bool:
        goal = self._goal(ask)
        if not goal:
            return False
        for did, want in goal.items():
            st = states.get(did) or {}
            for k, v in want.items():
                if bool(st.get(k)) != bool(v):
                    return False
        return True

    def observe(self, view: dict) -> list:
        """Track arrivals and device changes; returns the notes made now (also kept in ``self.notes``)."""
        t = float(view.get("t") or 0.0)
        made: list = []
        sid = view.get("station")
        st = self.task.station(sid) if sid else None
        if sid and not view.get("walking") and sid not in self.station_arrived:
            arr = view.get("arrived_t")  # the runtime's own arrival time (smoke_qwen16st_1: first asked 24 s after it)
            self.station_arrived[sid] = min(t, float(arr)) if arr is not None else t
        states = _states(view)
        side = list(view.get("side_notes") or [])
        for t_n, text_n in side[self.__dict__.get("_side_n", 0):]:  # B2: what she did by hand on the assistant's word
            made.append(self._note(float(t_n), text_n))
            if self.cued and self.current is not None:  # her own act restarts her patience with the request
                self.progress[self.current.id] = float(t_n)
            if self.cued and str(text_n).startswith(("You pushed", "You switched")):  # round 3: a fix she will report
                self.fix_unsaid = (float(t_n), str(text_n))
        self._side_n = len(side)
        if sid and not view.get("walking") and sid in self.station_arrived and sid not in self._noted_stations:
            if st and st.note:
                self._noted_stations.add(sid)
                made.append(self._note(t, self._fill_states(st.note, states)))
        if self.last_states is not None and states:
            seen = self._visible(view, st)
            cur = self.current
            for did, now in states.items():
                before = self.last_states.get(did) or {}
                if now.get("on") and before and not before.get("on", True):
                    self.ever_on.add(did)
                for k in ("on", "open"):
                    if k in now and bool(now.get(k)) != bool(before.get(k, now.get(k))):
                        try:
                            name = self.task.device(did).name
                        except KeyError:
                            name = did
                        if did in seen:
                            key = {("on", True): "turned_on", ("on", False): "turned_off", ("open", True): "opened",
                                   ("open", False): "closed"}[(k, bool(now[k]))]
                            made.append(self._note(t, self.task.notes.get(key, "On your camera, the {name} changed.").format(name=name)))
                        if (cur is not None and (self._goal(cur) or cur.kind in QUESTION_KINDS)
                                and self.state[cur.id].status == "asked" and did not in self._goal(cur) and did not in cur.dont_mind):
                            self.state[cur.id].wrong.add(did)
        if states:
            self.last_states = states
        # goal reached: resolve the ask (the reaction, if any, is owed separately)
        cur = self.current
        if cur is not None and cur.kind == "act" and self.state[cur.id].status == "asked":  # her own action
            s = self.state[cur.id]
            done = view.get("acts_done")
            obj = (view.get("objects_state") or {}).get(cur.user_action.get("object_id")) or {}
            want_open = {"OpenObject": True, "CloseObject": False}.get(cur.user_action.get("op"))
            if ((done is not None and cur.id in done) or (want_open is not None and "open" in obj and bool(obj["open"]) == want_open)
                    or (done is None and t - (s.t_asked or t) >= ACT_WAIT_S) or t - (s.t_asked or t) >= cur.max_wait_s):
                s.status, s.t_resolved, s.outcome, s.reacted = "resolved", t, "done", True
                self.log.append({"t": t, "event": "act_done", "ask": cur.id})
            cur = self.current
        if cur is not None and self._goal(cur) and self.state[cur.id].status == "asked" and self._goal_met(cur, states):
            s = self.state[cur.id]
            wrong_left = self._wrong_left(s, states)
            if not wrong_left or s.corrections >= 2:
                s.status, s.t_resolved = "resolved", t
                s.outcome = ("goal_with_side_effect" if wrong_left else "after_correction" if s.corrections else
                             "anticipated" if s.anticipated else  # H2
                             "after_name" if s.named else "after_question" if s.clarify_answers else "first_try")
                if s.at_ask and self._goal_met(cur, s.at_ask):
                    s.outcome = "moot"  # the goal was already met when she asked
                self.log.append({"t": t, "event": "resolved", "ask": cur.id, "outcome": s.outcome, "wrong_left": sorted(wrong_left)})
        return made

    @staticmethod
    def _wrong_left(s: "AskState", states: dict) -> set:
        """Devices outside the goal that changed during the ask and are still not as they were when she asked."""
        out = set()
        for did in s.wrong:
            was, now = s.at_ask.get(did) or {}, states.get(did) or {}
            if any(bool(now.get(k)) != bool(v) for k, v in was.items() if k in now):
                out.add(did)
        return out

    def _assistant_since(self, view: dict, since: float) -> list:
        return [r for r in (view.get("transcript") or []) if r.get("speaker") == "assistant" and float(r.get("t1", r.get("t0", 0))) > since
                and (r.get("text") or "").strip()]

    # -------------------------------------------------------------- decisions
    def due(self, view: dict) -> Optional[Due]:
        """What the user owes now, or None. Call only when the user's turn is due (the assistant idle); cheap and pure.

 silence policy: the plot's own decision first; when it owes nothing, the shared silence clock
 may add a note (the user's model decides whether to check in or wait) or, after 12 s with nothing happening, a nudge (the user
 checks in). A view with ``silence_poll`` (the runtime asks the user only because a note is due, while it would otherwise
 hold the user for an owed reply) gets the note alone, never a plot line."""
        if self.ended:
            return None
        t = float(view.get("t") or 0.0)
        self._feed_silence(view, t)
        if view.get("silence_poll"):
            return self._silence_due(view, t, notes_only=True)
        d = self._due_plot(view)
        if d is not None or self.ended or self.current is None:
            return d
        return self._silence_due(view, t)

    # -------------------------------------------------------------- silence policy
    def _feed_silence(self, view: dict, t: float) -> None:
        """What the room shows and the call carries, into the shared clock: speech ends from the transcript (and the user's
 own line as it starts), the assistant audible now, tool calls in flight and their times, and the room
 changing (a device state, a world event, the user's own fix, the user's walk, a card in the user's glasses)."""
        c = self.silence
        for r in view.get("transcript") or []:
            if not (r.get("text") or "").strip():
                continue
            who = "agent" if r.get("speaker") == "assistant" else "user"
            c.speech(who, float(r.get("t1", r.get("t0", 0.0)) or 0.0))
        if self.last_user_t > -1e8:
            c.speech("user", self.last_user_t)
        c.speaking("agent", bool(view.get("assistant_speaking")), t)
        on = int(view.get("tools_pending") or 0) > 0
        if on != self._sil_tools_on:
            c.tool_running(on, t)
            self._sil_tools_on = on
        if view.get("last_tool_t") is not None:
            c.tool_activity(float(view["last_tool_t"]))
        if view.get("scene_changed_t") is not None:
            c.scene_change(float(view["scene_changed_t"]), "something in the room changed")
        if view.get("walking"):
            c.scene_change(t, "you walked on")
        states = view.get("devices_state")
        if states is not None:
            states = _states(view)
            if self._sil_states is not None and states != self._sil_states:
                c.scene_change(t, "something in the room changed")
            self._sil_states = states
        side = list(view.get("side_notes") or [])
        if len(side) > self._sil_side_n:
            c.scene_change(float(side[-1][0]), "you changed something by hand")
            self._sil_side_n = len(side)

    def _silence_nudge(self, t: float) -> Optional["_silence.SilenceEvent"]:
        """The safety net, taken where the plot checks in: 12 s with no speech, no tool activity and no change in the
 room. None (nothing taken) otherwise."""
        if self.silence.due(t) != _silence.NUDGE:
            return None
        ev = self.silence.poll(t)
        self.log.append({"t": t, "event": ev.row()["kind"], "ask": self.current.id if self.current else None,
                         "quiet_s": round(ev.quiet_s, 2), "n": ev.n})
        return ev

    def _silence_due(self, view: dict, t: float, notes_only: bool = False) -> Optional[Due]:
        """A note (the user's model decides: wait, or check in) or the nudge (the user checks in), when the plot owes nothing.
 While a tool runs, the assistant speaks or the user is walking (something visibly happens, so the user waits, as the rule
 says) the note only goes into the user's history and no line is asked for."""
        kind = self.silence.due(t)
        if kind is None or (notes_only and kind == _silence.NUDGE):
            return None
        cur = self.current
        busy = (int(view.get("tools_pending") or 0) > 0 or bool(view.get("assistant_speaking"))
                or bool(view.get("walking")))
        ev = self.silence.poll(t)
        self.log.append({"t": t, "event": ev.row()["kind"], "ask": cur.id if cur else None, "quiet_s": round(ev.quiet_s, 2),
                         "n": ev.n, "asked_for_line": not busy})
        note = self._note(t, ev.text)
        if busy or cur is None:
            return None
        if ev.kind == _silence.NUDGE and self._unanswered_checkins(view) >= self.MAX_CHECKINS:
            # two check-ins in a row with no word from the assistant: the user does not keep calling out (the user's prompt's own
            # rule); the plot's patience (max_wait_s) moves the user on, and the note stays in the user's history
            self.log.append({"t": t, "event": "silence_nudge_capped", "ask": cur.id})
            return None
        if ev.kind == _silence.NUDGE:
            return Due("silence", cur, [note], f"silence nudge {ev.n}: nothing has happened for {int(ev.inactive_s)} s",
                       rule="nudge", template=self.silence.example)
        return Due("silence", cur, [note], f"silence note {ev.n}", rule="note", template="")

    def _unanswered_checkins(self, view: dict) -> int:
        """The user's check-ins (a checkin line or a spoken silence line) since the assistant last said anything."""
        last = max((float(r.get("t1", r.get("t0", 0.0)) or 0.0) for r in view.get("transcript") or []
                    if r.get("speaker") == "assistant" and (r.get("text") or "").strip()), default=-1e9)
        return sum(1 for r in self.log if r.get("event") == "spoke" and r.get("kind") in ("checkin", "silence")
                   and r.get("text") and float(r.get("t") or 0.0) > last)

    def _due_plot(self, view: dict) -> Optional[Due]:
        """The plot's own decision (the former ``due``)."""
        if self.ended:
            return None
        t = float(view.get("t") or 0.0)
        made = self.observe(view)
        cur = self.current
        if cur is None:
            return None
        s = self.state[cur.id]
        sid = view.get("station")
        at_station = cur.station is None or (sid == cur.station and not view.get("walking"))
        if cur.while_walking and view.get("walking") and view.get("walking_to") == cur.station:
            at_station = True  # said on the leg to its station
        brisk = view.get("pacing") == "brisk"  # pacing (call setting ``pacing: brisk``)
        if brisk and not at_station and self._walk_ready(cur, view):
            at_station = True  # pacing: on the leg, nearly there, its target framed
            st_next = self.task.station(cur.station)
            if st_next is not None and st_next.note and st_next.id not in self._noted_stations:
                self._noted_stations.add(st_next.id)
                made = made + [self._note(t, self._fill_states(st_next.note, _states(view)))]
        heard = self._assistant_since(view, max(self.last_user_t, self.last_answered_assistant_t))
        heard_text = " ".join(r.get("text", "") for r in heard)
        speaking = bool(view.get("assistant_speaking")) or int(view.get("tools_pending") or 0) > 0
        if speaking:
            return None
        if self.cue_lines:  # a cue line she owes (the change of mind, "is it this one?"), said word for word
            text, note, cid = self.cue_lines.pop(0)
            notes = made + ([self._note(t, note)] if note else [])
            return Due("cue", cur, notes, f"cue {cid}", template=text, cue=cid)
        # 1. the opener
        if cur.kind == "opener":
            if s.status == "pending" and at_station and self._dwelt(cur, t):
                return Due("opener", cur, made, "call start", template=cur.say)
            if s.status == "asked" and (heard or t - (s.t_asked or t) >= cur.max_wait_s):
                s.status, s.t_resolved, s.outcome = "resolved", t, "answered" if heard else "no_answer"
                self.last_answered_assistant_t = t
                return self.due(view) if heard and is_question(heard_text) else None
            return None
        # 2. the goodbye
        if cur.kind == "close":
            if s.status == "pending" and "close" in self.cue_hold:
                return None  # the last stage's cue is not out yet
            if s.status == "pending" and self.cued:  # round 3: never a goodbye on top of her hand fix or the assistant's act
                if self.fix_unsaid is not None and self.fix_unsaid[0] > self.last_user_t:
                    note = self.fix_unsaid[1]
                    self.fix_unsaid, self.report_t = None, t
                    line = "It's plugged in now." if "plug" in note else "The power strip's on now."
                    return Due("cue", cur, made, "she reports her hand fix before any goodbye", template=line)
                if self.report_t is not None and not self._assistant_since(view, self.report_t) \
                        and t - self.report_t < self.REPORT_WAIT_S:
                    return None  # she waits for the assistant's answer to her report (and its tool call)
                if heard and _ACTING.search(heard_text) and float(view.get("assistant_idle_s") or 0.0) < self.ACTING_WAIT_S:
                    return None  # "I'll turn it on": give it the moment to do it
            if s.status == "pending":
                done = all(self.state[a.id].status == "resolved" and self.state[a.id].outcome != "goal_with_side_effect"
                           for a in self.asks if a.kind == "ask")
                key = "all_done" if done else "not_all_done"
                note = self._note(t, self.task.notes.get(key, "Everything you asked for is done." if done else
                                                         "Not everything you asked for got done."))
                tmpl = cur.say if done else "Alright, that's all for now. Bye."
                return Due("close", cur, made + [note], "all asks closed" if done else "closing with asks undone", template=tmpl,
                           prefix=self._take_prefix(cur))
            return None
        # her own action, once spoken, waits for the world event (observe resolves it)
        if cur.kind == "act" and s.status != "pending":
            return None
        # a question about the scene or an earlier answer
        if cur.kind in QUESTION_KINDS and s.status == "asked":
            return self._due_question(cur, s, view, t, made, heard, heard_text)
        # 3. an asked request
        if s.status == "asked":
            if (self.cued and self.fix_unsaid is not None and self.fix_unsaid[0] > self.last_user_t
                    and not self._goal_met(cur, _states(view))):  # round 3: she says what she did, then waits for the device
                note = self.fix_unsaid[1]
                self.fix_unsaid = None
                self.progress[cur.id] = t
                return Due("cue", cur, made, "she reports her hand fix", template="It's plugged in now." if "plug" in note
                           else "The power strip's on now.")
            if self.cue_world is not None and heard and s.confirms < self.QUESTION_CAP:  # "could you check the plug?"
                ans = self.cue_world.check_answer(heard_text, list(self._goal(cur)))
                if ans:
                    return Due("answer", cur, made, f"assistant asked her to check: {heard_text[-160:]}", rule="check", template=ans)
            if self.one_follow and heard and _CAMERA_ASK.search(heard_text):  # she looks round
                return self._camera_ask(cur, s, view, t, made)
            if heard and is_question(heard_text):
                if s.clarify_answers + s.confirms >= self.QUESTION_CAP:
                    return self._due_one_follow(cur, s, view, t, made, heard, heard_text) if self.one_follow else None
                why = f"assistant asked: {heard_text[-160:]}"
                others = [d for d in self._names_outside_goal(cur, heard_text) if d not in cur.except_ids]
                gname = self._goal_name(cur)
                if cur.kind == "memory_devices" and not is_which(heard_text):  # "all of them, but not X?"
                    if others:
                        return Due("answer", cur, made, why, rule="confirm_wrong", template=cur.correct_say or cur.say)
                    return Due("answer", cur, made, why, rule="confirm", template="Yes, go ahead.")
                names_goal = bool(gname and re.search(rf"\b{re.escape(gname.lower())}\b", heard_text.lower()))
                if not is_which(heard_text):
                    if names_goal:  # "Do you mean the floor lamp next to the TV?": the right one wins over other names
                        return Due("answer", cur, made, why, rule="confirm", template="Yes, go ahead.")
                    if others:  # "Shall I turn on the table lamp?": a wrong guess, never a yes
                        return Due("answer", cur, made, why, rule="confirm_wrong", template=cur.correct_say or cur.clarify.get("first_say", ""))
                    if _DEVICE_WORD.search(heard_text):  # "the lamp in the corner?": a guess she cannot confirm
                        return Due("answer", cur, made, why, rule="confirm_unsure", template=cur.clarify.get("first_say", cur.say))
                    return Due("answer", cur, made, why, rule="confirm", template="Yes, go ahead.")
                if s.clarify_answers == 0:
                    return Due("answer", cur, made, why, rule="clarify1", template=cur.clarify.get("first_say", cur.say))
                gname = self._goal_name(cur)
                note = self._note(t, self.task.notes.get("may_name", "You may now name it, the {name}.").format(name=gname)) if gname else None
                return Due("answer", cur, made + ([note] if note else []), why, rule="clarify2",
                           template=self._fill_goal_names(cur, cur.clarify.get("second_say", cur.say)))
            if self.one_follow:
                return self._due_one_follow(cur, s, view, t, made, heard, heard_text)
            wrong_now = self._wrong_left(s, _states(view))
            goal_now = self._goal_met(cur, _states(view))
            tried_enough = s.corrections >= 2 or s.reasks >= 1
            patient = False
            if heard and tried_enough and (wrong_now or not goal_now) and not is_question(heard_text) and self.cued and cur.hand_fix:
                # before giving up she asks once, in her own words, what she should do; after that only her
                # patience with the request (max_wait_s from her last act or line) ends it. Round 4: only on a
                # stage she can fix by hand; a diagnosis-only stage (its fix is the next request) gives up and goes on as before
                if cur.id not in self.helped:
                    self.helped[cur.id] = t
                    self.progress[cur.id] = t
                    return Due("correct", cur, made, "she asks what she can do before giving up", rule="help",
                               template="What should I do?")
                patient = True  # no giving up on this line: the normal patience below decides
            if heard and tried_enough and (wrong_now or not goal_now) and not is_question(heard_text) and not patient:
                # the scenario: ask once more; if it is still not done after that, say never mind and go on
                s.status, s.t_resolved = "given_up", t
                s.outcome = "goal_with_side_effect" if goal_now else "wrong"
                s.reacted = True
                self.log.append({"t": t, "event": "given_up", "ask": cur.id, "after": "corrections"})
                return Due("giveup", cur, made, "still not right after her corrections", template="Okay, never mind.")
            if wrong_now and s.corrections < 2:
                names = ", ".join(self.task.device(d).name for d in sorted(wrong_now))
                if self._goal_met(cur, _states(view)) and cur.undo_say:
                    tmpl = cur.undo_say
                    if s.corrections >= 1:  # the second time: say what she still sees, not the same sentence
                        w = sorted(wrong_now)[0]
                        tmpl = f"That one's still {self._state_word(w, _states(view))}."
                    return Due("correct", cur, made, f"wrong device changed too: {names}", rule="ask", template=tmpl)
                tmpl = (cur.correct2_say or cur.correct_say) if s.corrections >= 1 else cur.correct_say
                return Due("correct", cur, made, f"wrong device changed: {names}", rule="ask", template=tmpl or cur.say)
            idle = float(view.get("assistant_idle_s") or 0.0)
            claimed = heard and _DONE_CLAIM.search(heard_text) and not _PROMISE.search(heard_text)
            # a reply that leaves her request undone (a false "done", a refusal, a promise never kept): ask once more
            wait = self.DONE_GRACE_S if claimed else self.REASK_AFTER_S
            if heard and not goal_now and not wrong_now and idle >= wait and s.reasks < 1:
                note = self._still_note(cur, view, t)
                return Due("correct", cur, made + ([note] if note else []),
                           "claimed done, not visible" if claimed else "reply left it undone", rule="ask",
                           template=cur.still_say or cur.correct_say or cur.say)
            since_ask = t - max(s.t_asked or t, self.progress.get(cur.id, -1e9))  # restarts at her own act or cue line
            if since_ask >= cur.max_wait_s:
                s.status, s.t_resolved, s.outcome, s.reacted = "given_up", t, "wrong", True
                self.log.append({"t": t, "event": "given_up", "ask": cur.id, "after": "max_wait_s"})
                return Due("giveup", cur, made, "ask timed out", template="Okay, never mind.")
            # silence policy: the user's check-in comes at the shared clock's nudge (was 12 s of quiet here)
            ev = self._silence_nudge(t) if not heard and s.checkins < self.MAX_CHECKINS else None
            if ev is not None:
                note = self._note(t, ev.text)
                return Due("checkin", cur, made + [note], "assistant silent",
                           template="Hello? Are you still there?" if s.checkins == 0 else "Hello? Did that work?")
            return None
        # 4. resolved: one short reaction, owed once, if she has not spoken since it changed
        prev = self._previous_resolved(cur)
        if prev is not None and not self.state[prev.id].reacted and self.state[prev.id].status == "resolved":
            k = sum(1 for a in self.asks if self.state[a.id].reacted)
            self.state[prev.id].reacted = True
            if self.state[prev.id].outcome in ("goal_with_side_effect", "moot", "answered_wrong", "no_answer") or not prev.react:
                return self.due(view)  # never a "perfect" for a result she can see is wrong
            if heard and is_question(heard_text):
                return Due("answer", prev, made, "question after the change", rule="free", template="")
            pool = prev.reactions or (QUESTION_REACTIONS if prev.kind in QUESTION_KINDS else REACTIONS)
            if brisk:  # pacing: never a bare reaction; joined to the next ask when it is at this station
                said = [r for r in pool if r]  # joined, so never the silent choice (the gap is already short)
                join_p = float(view.get("join_reaction_p", 1.0))
                if said and cur.station == prev.station and (join_p >= 1.0 or self._rng().random() < join_p):
                    self._react_prefix = (cur.id, said[k % len(said)])
                self.log.append({"t": t, "event": "reaction_joined" if self._react_prefix else "reaction_dropped", "ask": prev.id})
                return self.due(view)
            return Due("react", prev, made, "the asked change is visible" if prev.kind not in QUESTION_KINDS else "the answer matches",
                       template=pool[k % len(pool)])
        # H2: the assistant offered, by name, the device of her next ask before she asked: she accepts (the
        # ask counts as anticipated, not refused). Only with the call setting user_accept_offer (view "accept_offer").
        acc = view.get("accept_offer") or "off"
        # what the assistant said since her last line (the opener's answer may already have closed "heard")
        offer = " ".join(r.get("text", "") for r in self._assistant_since(view, self.last_user_t)) if acc != "off" else ""
        if (acc != "off" and s.status == "pending" and cur.kind == "ask" and offer and self.last_user_t > -1e9
                and (at_station or view.get("walking_to") == cur.station) and not self._goal_met(cur, _states(view))
                and self._offer_matches(cur, offer)):
            notes = made + ([self._note(t, self.task.notes.get("offer_matches", OFFER_MATCHES_NOTE))] if acc == "model" else [])
            self.log.append({"t": t, "event": "offer_accepted", "ask": cur.id, "offer": offer[-200:]})
            return Due("accept", cur, notes, f"assistant offered her next ask: {offer[-160:]}", rule="confirm",
                       template=ACCEPT_TEMPLATE, prefix=self._take_prefix(cur))
        # 5. the next ask, once she has stood at its station for dwell_s (none if she can already see it done)
        if s.status == "pending" and cur.id in self.cue_hold:
            return None  # the previous stage's cue is not out yet
        if s.status == "pending" and at_station and self._dwelt(cur, t, view):
            if cur.kind == "act":  # her own action (a world event the runtime applies when its line plays)
                return Due("act", cur, made, "her own action", template=cur.say, prefix=self._take_prefix(cur))
            if cur.kind == "memory_devices":  # the goal is what the call switched on, as of now
                s.goal = self._memory_goal(cur)
                if not s.goal:
                    s.status, s.t_resolved, s.outcome, s.reacted = "resolved", t, "moot", True
                    self.log.append({"t": t, "event": "moot", "ask": cur.id})
                    return self.due(view)
            if self._goal(cur) and self._goal_met(cur, _states(view)):
                s.status, s.t_resolved, s.outcome, s.reacted = "resolved", t, "moot", True
                self.log.append({"t": t, "event": "moot", "ask": cur.id})
                return self.due(view)
            why = "arrived at the station" if not (brisk and view.get("walking")) else "on the way, its target framed"
            return Due("ask", cur, made, why, rule="ask", template=cur.say, prefix=self._take_prefix(cur))
        if heard and is_question(heard_text) and not is_which(heard_text) and self.last_user_t > -1e9:
            # an offer ("want the TV on too?") gets a no; "anything else?" while she walks: her model may say "yes,
            # one sec" or stay quiet (the stub stays quiet)
            named = set(self._names_outside_goal(None, heard_text))
            planned = {d for a in self.asks[self.i:] for d in (self._goal(a) or {})}
            if named and not named <= planned:
                return Due("answer", cur, made, "offer between asks", rule="free", template="No thanks.")
            # "anything else?" or an offer of one of her later steps: "not yet", "yes, one sec" or nothing
            if brisk:  # pacing: her next ask is the answer, once its target is in view (never "one sec")
                return None
            return Due("answer", cur, made, "question between asks", rule="free", template="")
        return None

    def _rng(self) -> Any:
        """pacing: a seeded generator for the plot's own draws (joined reactions)."""
        import random

        if "_pace_rng" not in self.__dict__:
            self._pace_rng = random.Random(f"{self.task.id}:pacing")
        return self._pace_rng

    @staticmethod
    def _walk_ready(ask: Ask, view: dict) -> bool:
        """pacing: the runtime says she is on the leg to this ask's station, nearly there, with its target
 framed (``walk_ready_for``). The opener and asks without a station keep their own rules."""
        return bool(ask.station and ask.kind != "opener" and view.get("walking") and view.get("walk_ready_for") == ask.station)

    def _take_prefix(self, ask: Ask) -> str:
        """pacing: the reaction owed before this ask (set when the previous beat at its station closed)."""
        pre, self._react_prefix = self._react_prefix, None
        return pre[1] if pre and pre[0] == ask.id else ""

    def _goal_name(self, ask: Ask) -> Optional[str]:
        if ask.kind == "memory_devices":  # several devices; no single name to allow
            return None
        did = next(iter(ask.goal), None) if ask.goal else None
        return self.task.device(did).name if did else None

    def _fill_goal_names(self, ask: Ask, text: str) -> str:
        """``{goal_names}`` becomes the computed goal's device names ("the floor lamp, the TV")."""
        if "{goal_names}" not in text:
            return text
        names = [self.task.device(d).name for d in self._goal(ask)]
        listed = ", ".join(f"the {n}" for n in names) or "everything"
        return text.replace("{goal_names}", listed[:1].upper() + listed[1:])

    # the plot for a question ask once she has asked it
    REPLY_IDLE_S = 1.5  # the assistant has finished its answer
    PROMISE_WAIT_S = 8.0  # after "let me look" with no answer yet

    # ---------------------------------------------------------- one follow-up per stage
    def _follow_line(self, a: Ask) -> str:
        """Her one follow-up for the stage: its ``still_say`` (a question stage: else its ``recheck_say``)."""
        return (a.still_say or (a.recheck_say if a.kind in QUESTION_KINDS else "") or "").strip()

    def _look_station(self, cur: Ask) -> Optional[str]:
        """The station she walks to when asked to look round during ``cur``: the next station of a later stage, when it
 is another one than ``cur``'s; None when there is none (the last stage, or the next stage at the same spot)."""
        idx = self.asks.index(cur)
        for a in self.asks[idx + 1:]:
            if a.station and a.kind in DEVICE_KINDS + QUESTION_KINDS:
                return a.station if a.station != cur.station else None
        return None

    def _camera_ask(self, cur: Ask, s: "AskState", view: dict, t: float, made: list, outcome: str = "wrong") -> Optional[Due]:
        """The assistant asked her to look round or show it something (one-follow-up tasks)."""
        if cur.id not in self.looked and not view.get("walking") and self._look_station(cur):
            self.looked[cur.id] = t
            self.progress[cur.id] = t  # her patience with the stage restarts at her move
            self.log.append({"t": t, "event": "looks_round", "ask": cur.id, "to": self._look_station(cur)})
            return Due("answer", cur, made, "asked her to look round: she walks on to the next room", rule="look", template=LOOK_LINE)
        if cur.id in self.looked and view.get("walking"):
            return None  # still on her way: the next room first
        return self._one_follow_or_move_on(cur, s, view, t, made, "asked her to look round", outcome)

    def _move_on(self, cur: Ask, s: "AskState", view: dict, t: float, outcome: str, after: str) -> Optional[Due]:
        """The stage is over for her: she says nothing and goes on to the next stage (or the goodbye)."""
        s.status, s.t_resolved, s.outcome, s.reacted = "given_up", t, outcome, True
        self.last_answered_assistant_t = t  # the reply she moved on from is not heard again by the next stage
        self.log.append({"t": t, "event": "moved_on", "ask": cur.id, "after": after})
        return self.due(view)

    def _one_follow_or_move_on(self, cur: Ask, s: "AskState", view: dict, t: float, made: list, why: str,
                               outcome: str = "wrong") -> Optional[Due]:
        line = self._follow_line(cur)
        if cur.id not in self.followed and line:
            return Due("correct", cur, made, why, rule="follow_up", template=line)
        return self._move_on(cur, s, view, t, outcome, why)

    def _due_one_follow(self, cur: Ask, s: "AskState", view: dict, t: float, made: list, heard: list, heard_text: str) -> Optional[Due]:
        """An asked device request in a one-follow-up task, once no question of the assistant's is owed an answer."""
        if cur.id in self.looked and view.get("walking"):
            return None  # on her way to the next room after looking round
        states = _states(view)
        wrong_now = self._wrong_left(s, states)
        goal_now = self._goal_met(cur, states)
        idle = float(view.get("assistant_idle_s") or 0.0)
        acting = bool(heard) and bool(_ACTING.search(heard_text) or _PROMISE.search(heard_text)) and idle < self.ACTING_WAIT_S
        last_heard = max((float(r.get("t1", 0)) for r in heard), default=-1e9)
        if cur.id in self.followed:  # after her one follow-up: the assistant's reply, or its silence, ends the stage for her
            if heard and (wrong_now or not goal_now):
                if acting or idle < self.DONE_GRACE_S:
                    return None
                return self._move_on(cur, s, view, t, "goal_with_side_effect" if goal_now else "wrong", "the reply to her follow-up")
            # silence policy: no reply to the user's follow-up by the shared clock's nudge: the user moves on
            if not heard and self._silence_nudge(t) is not None:
                return self._move_on(cur, s, view, t, "wrong", "no reply to her follow-up")
            return None
        if wrong_now:  # a wrong device changed: her one follow-up is the correction (her model words it)
            names = ", ".join(self.task.device(d).name for d in sorted(wrong_now))
            tmpl = cur.undo_say if (goal_now and cur.undo_say) else (cur.correct_say or cur.say)
            return Due("correct", cur, made, f"wrong device changed: {names}", rule="ask", template=tmpl)
        claimed = heard and _DONE_CLAIM.search(heard_text) and not _PROMISE.search(heard_text)
        if heard and not goal_now and not acting and idle >= (self.DONE_GRACE_S if claimed else self.REASK_AFTER_S):
            note = self._still_note(cur, view, t)
            return self._one_follow_or_move_on(cur, s, view, t, made + ([note] if note else []),
                                               "claimed done, not visible" if claimed else "reply left it undone")
        # silence policy: the assistant silent and nothing happening until the shared clock's nudge
        ev = self._silence_nudge(t) if not heard else None
        if ev is not None:
            return self._one_follow_or_move_on(cur, s, view, t, made + [self._note(t, ev.text)], "assistant silent")
        if t - max(s.t_asked or t, self.progress.get(cur.id, -1e9)) >= cur.max_wait_s:
            return self._move_on(cur, s, view, t, "wrong", "max_wait_s")
        return None

    def _due_question(self, cur: Ask, s: "AskState", view: dict, t: float, made: list, heard: list, heard_text: str) -> Optional[Due]:
        if self.one_follow:
            return self._due_question_one_follow(cur, s, view, t, made, heard, heard_text)
        states = _states(view)
        wrong_now = self._wrong_left(s, states)
        if wrong_now and s.corrections < 2:
            names = ", ".join(self.task.device(d).name for d in sorted(wrong_now))
            return Due("correct", cur, made, f"wrong device changed during a question: {names}", rule="ask",
                       template=cur.undo_say or "Can you put that back how it was?")
        verdict = answer_verdict(cur.expect, heard_text) if heard else None
        idle = float(view.get("assistant_idle_s") or 0.0)
        if verdict == "right":
            s.status, s.t_resolved = "resolved", t
            s.outcome = "answered_after_recheck" if s.rechecks else "answered_right"
            self._note(t, self.task.notes.get("answer_matches", "What the assistant said matches what you can see."))
            self.log.append({"t": t, "event": "resolved", "ask": cur.id, "outcome": s.outcome, "wrong_left": sorted(wrong_now)})
            return self.due(view)
        if heard and is_question(heard_text) and verdict is None:
            if s.clarify_answers + s.confirms >= self.QUESTION_CAP:
                return None
            why = f"assistant asked: {heard_text[-160:]}"
            if is_which(heard_text):
                rule = "clarify1" if s.clarify_answers == 0 else "clarify2"
                key = "first_say" if rule == "clarify1" else "second_say"
                return Due("answer", cur, made, why, rule=rule, template=cur.clarify.get(key, cur.say))
            return Due("answer", cur, made, why, rule="confirm", template="Yes, please.")
        if heard and (verdict == "wrong" or idle >= self.REPLY_IDLE_S):
            if verdict is None and _PROMISE.search(heard_text) and idle < self.PROMISE_WAIT_S:
                return None  # "let me take a look": wait for the answer
            if s.rechecks < 1:
                note = self._note(t, self.task.notes.get("answer_differs", "What the assistant said does not match what you can see."))
                return Due("correct", cur, made + [note], "recheck: the answer does not match what she sees", rule="ask",
                           template=cur.recheck_say or "Can you have another look?")
            s.status, s.t_resolved, s.outcome, s.reacted = "resolved", t, "answered_wrong", True
            self.log.append({"t": t, "event": "resolved", "ask": cur.id, "outcome": s.outcome})
            return Due("giveup", cur, made, "the answer still does not match", template="Hmm, okay.")
        if t - (s.t_asked or t) >= cur.max_wait_s:
            s.status, s.t_resolved, s.outcome, s.reacted = "given_up", t, "no_answer", True
            self.log.append({"t": t, "event": "given_up", "ask": cur.id, "after": "max_wait_s"})
            return Due("giveup", cur, made, "question timed out", template="Okay, never mind.")
        # silence policy: the user's check-in comes at the shared clock's nudge (was 12 s of quiet here)
        ev = self._silence_nudge(t) if not heard and s.checkins < self.MAX_CHECKINS else None
        if ev is not None:
            note = self._note(t, ev.text)
            return Due("checkin", cur, made + [note], "assistant silent",
                       template="Hello? Are you still there?" if s.checkins == 0 else "Hello? Can you hear me?")
        return None

    def _due_question_one_follow(self, cur: Ask, s: "AskState", view: dict, t: float, made: list, heard: list,
                                 heard_text: str) -> Optional[Due]:
        """A question stage (h01's laptop) in a one-follow-up task: a right answer closes it; a request to turn round, a
 wrong answer or silence gets her one follow-up (its ``still_say``); after that she moves on without a word."""
        if cur.id in self.looked and view.get("walking"):
            return None  # on her way to the next room after looking round
        verdict = answer_verdict(cur.expect, heard_text) if heard else None
        idle = float(view.get("assistant_idle_s") or 0.0)
        if verdict == "right":
            s.status, s.t_resolved = "resolved", t
            s.outcome = "answered_after_recheck" if cur.id in self.followed else "answered_right"
            self._note(t, self.task.notes.get("answer_matches", "What the assistant said matches what you can see."))
            self.log.append({"t": t, "event": "resolved", "ask": cur.id, "outcome": s.outcome})
            return self.due(view)
        if heard and verdict is None and _CAMERA_ASK.search(heard_text):
            return self._camera_ask(cur, s, view, t, made, "answered_wrong")
        if heard and is_question(heard_text) and verdict is None and cur.id not in self.followed:
            if s.clarify_answers + s.confirms >= self.QUESTION_CAP:
                return self._one_follow_or_move_on(cur, s, view, t, made, "questions cap", "answered_wrong")
            why = f"assistant asked: {heard_text[-160:]}"
            if is_which(heard_text):
                rule = "clarify1" if s.clarify_answers == 0 else "clarify2"
                key = "first_say" if rule == "clarify1" else "second_say"
                return Due("answer", cur, made, why, rule=rule, template=cur.clarify.get(key, cur.say))
            return Due("answer", cur, made, why, rule="confirm", template="Yes, please.")
        if heard and (verdict == "wrong" or idle >= self.REPLY_IDLE_S):
            if verdict is None and _PROMISE.search(heard_text) and idle < self.PROMISE_WAIT_S:
                return None  # "let me take a look": wait for the answer
            if cur.id not in self.followed:
                note = self._note(t, self.task.notes.get("answer_differs", "What the assistant said does not match what you can see.")) \
                    if verdict == "wrong" else None
                return self._one_follow_or_move_on(cur, s, view, t, made + ([note] if note else []),
                                                   "recheck: the answer does not match" if verdict == "wrong" else "no answer yet",
                                                   "answered_wrong")
            return self._move_on(cur, s, view, t, "answered_wrong", "the reply to her follow-up")
        last_heard = max((float(r.get("t1", 0)) for r in heard), default=-1e9)
        # silence policy: the assistant silent and nothing happening until the shared clock's nudge
        ev = self._silence_nudge(t) if not heard else None
        if ev is not None:
            return self._one_follow_or_move_on(cur, s, view, t, made + [self._note(t, ev.text)], "assistant silent", "no_answer")
        if t - (s.t_asked or t) >= cur.max_wait_s:
            return self._move_on(cur, s, view, t, "no_answer", "max_wait_s")
        return None

    def _offer_matches(self, ask: Ask, text: str) -> bool:
        """H2: ``text`` offers (a question or "I can...") the ask's one goal device by its name, names no other
 device, does not ask which one, and names no opposite action ("turn off" when she wants it on)."""
        if not text or is_which(text) or not (is_question(text) or _OFFER.search(text)):
            return False
        goal = self._goal(ask)
        if len(goal) != 1:
            return False
        did, want = next(iter(goal.items()))
        low = text.lower()
        if not re.search(rf"\b{re.escape(self.task.device(did).name.lower())}\b", low) or self._names_outside_goal(ask, text):
            return False
        words = set(re.findall(r"[a-z]+", low))
        for k, v in (want or {}).items():
            if k == "on" and ((v and "off" in words) or (not v and "off" not in words and "on" in words)):
                return False
            if k == "open" and ((v and "close" in words) or (not v and "open" in words and "close" not in words)):
                return False
        return True

    def _names_outside_goal(self, ask: Optional[Ask], text: str) -> list:
        """Device names (or their head words, such as "TV") in ``text`` that are not the ask's goal device."""
        low = (text or "").lower()
        goal = set(self._goal(ask)) if ask else set()  # the computed goal for memory_devices
        out = []
        for d in self.task.devices:
            if d.id in goal:
                continue
            if re.search(rf"\b{re.escape(d.name.lower())}\b", low):
                out.append(d.id)
        return out

    def later_words(self, ask: Optional[Ask]) -> set:
        """Words of later asks (their must_say_any, without "this", "that" and "other"): a line for this ask must
 not carry the next request early."""
        if ask is None or ask not in self.asks:
            return set()
        idx = self.asks.index(ask)
        out: set = set()
        for a in self.asks[idx + 1:]:
            out |= {w.lower() for w in a.must_say_any}
        # a word of her own request is never "early" (h21: "keys" is asked twice)
        return out - {"this", "that", "other"} - {w.lower() for w in ask.must_say_any}

    def pending_request_words(self) -> set:
        """the words that would voice an ask not yet made (its must_say_any, "this" and
 "other" included, and the distinctive words of its goal device's name). A free answer (to "anything else?" or
 an offer between asks) must carry none of them, so every ask is spoken only at its station, with its target
 in her frame (hw2_S4_live1: "Could you turn on the other lamp too?" at 102.6 s while walking off camera)."""
        out: set = set()
        for a in self.asks:
            if a.kind not in DEVICE_KINDS + QUESTION_KINDS or self.state[a.id].status != "pending":  # kinds
                continue
            out |= {w.lower() for w in a.must_say_any}
            for did in (a.goal or {}):
                out |= set(re.findall(r"[a-z]+", self.task.device(did).name.lower())) - GENERIC_DEVICE_WORDS
        return out

    def _previous_resolved(self, cur: Ask) -> Optional[Ask]:
        idx = self.asks.index(cur)
        for a in reversed(self.asks[:idx]):
            if a.kind in DEVICE_KINDS + QUESTION_KINDS:  # h1 has only "ask"
                return a
        return None

    def _dwelt(self, ask: Ask, t: float, view: Optional[dict] = None) -> bool:
        brisk = view is not None and view.get("pacing") == "brisk" and ask.kind != "opener"  # pacing
        if brisk:  # no pause after the previous beat and no settle on arrival: the gap after the assistant is the pause
            st = self.task.station(ask.station) if ask.station else None
            return st is None or self._walk_ready(ask, view) or (ask.while_walking and view.get("walking") and view.get("walking_to") == st.id) \
                or self.station_arrived.get(st.id) is not None
        if ask.after_prev_s:  # a pause after the previous beat closed
            idx = self.asks.index(ask)
            prev = [self.state[a.id].t_resolved for a in self.asks[:idx] if self.state[a.id].t_resolved is not None]
            if prev and t - max(prev) < ask.after_prev_s:
                return False
        st = self.task.station(ask.station) if ask.station else None
        if st is None:
            return True
        if ask.while_walking and view is not None and view.get("walking") and view.get("walking_to") == st.id:
            return True  # said on the way
        t0 = self.station_arrived.get(st.id)
        return t0 is not None and t - t0 >= st.dwell_s

    def _state_word(self, did: str, states: dict) -> str:
        st = states.get(did) or {}
        if "open" in st and "on" not in st:
            return "open" if st.get("open") else "closed"
        return "on" if st.get("on") else "off"

    def _still_note(self, ask: Ask, view: dict, t: float) -> Optional[str]:
        goal = self._goal(ask)  # the computed goal; the first device not yet as asked
        states = _states(view)
        did = next((d for d, w in goal.items() if any(bool((states.get(d) or {}).get(k)) != bool(v) for k, v in w.items())),
                   next(iter(goal), None))
        if did is None:
            return None
        dev = self.task.device(did)
        k = _field_of(dev.controls)
        now = (_states(view).get(did) or {}).get(k)
        word = ("on" if now else "off") if k == "on" else ("open" if now else "closed")
        return self._note(t, self.task.notes.get("still", "On your camera, the {name} you asked about is still {state}.")
                          .format(name=dev.name, state=word))

    def spoke(self, due: Due, t: float, text: str, end: bool = False) -> None:
        """Record that the user said ``text`` for ``due`` (or stayed quiet when ``text`` is empty)."""
        a = due.ask
        if due.kind == "silence":  # silence policy: a note the user let pass changes nothing in the user's plot
            if text:
                self.last_user_t = t
                self.last_answered_assistant_t = t
                if a is not None:
                    self.state[a.id].checkins += 1  # a spoken check-in counts toward the user's check-ins for the request
            if end:
                self.ended = True
            self.log.append({"t": t, "event": "spoke" if text else "silent", "kind": due.kind, "ask": a.id if a else None,
                             "text": text, "why": due.why})
            return
        if text:
            self.last_user_t = t
        self.last_answered_assistant_t = t
        if a is None:
            return
        s = self.state[a.id]
        if due.kind in ("ask", "opener", "accept") and text:  # H2: an accepted offer is her ask
            s.status, s.t_asked = "asked", t
            s.at_ask = dict(self.last_states or {})
            if due.kind == "accept":
                s.anticipated = True
            if a.kind == "memory_devices":
                s.goal = self._memory_goal(a)
        elif due.kind == "act":  # the runtime applies her action when the line plays (or at once)
            s.status, s.t_asked = "asked", t
            if a.act_note:
                self._note(t, a.act_note)
        elif due.kind == "answer" and due.rule in ("clarify1", "clarify2"):
            s.clarify_answers += 1
            gname = self._goal_name(a)
            if text and gname and re.search(rf"\b{re.escape(gname.lower())}\b", text.lower()):
                s.named = True  # she said its name: from here the ask is solved by words, not sight
        elif due.kind == "answer" and due.rule in ("confirm", "confirm_wrong", "confirm_unsure", "check"):
            s.confirms += 1
        elif due.kind == "correct" and text:
            if self.one_follow:  # her one follow-up for this stage is said
                self.followed.setdefault(a.id, t)
            if due.why.startswith("recheck"):
                s.rechecks += 1
            elif due.why.startswith("wrong"):
                s.corrections += 1
            else:
                s.reasks += 1
        elif due.kind == "checkin" and text:
            s.checkins += 1
        elif due.kind == "cue":  # a cue line; the ask it sits in stays open, and her patience with it restarts
            self.progress[a.id] = t
        elif due.kind == "close":
            s.status, s.t_resolved, s.outcome = "resolved", t, "said"
            self.ended = True
        if end:
            self.ended = True
        self.log.append({"t": t, "event": "spoke", "kind": due.kind, "ask": a.id, "text": text, "why": due.why})

    def may_leave(self, view: dict) -> bool:
        """May the walk leave the station it is at? True for a station with no open ask."""
        sid = view.get("station")
        if not sid:
            return True
        t = float(view.get("t") or 0.0)
        st = self.task.station(sid)
        arrived = self.station_arrived.get(sid)
        if st is not None and arrived is not None and t - arrived >= st.max_hold_s:
            return True
        asks_here = [a for a in self.asks if a.station == sid]
        if self.cue_lines:
            return False  # a cue line is owed here
        if view.get("pacing") == "brisk":  # pacing: leave once every beat here closed and the change was on video
            if "devices_state" in view:
                self.observe(view)  # a device change closes its ask now, not when her next turn is polled
            hold = min(st.hold_after_change_s, float(view.get("brisk_hold_s") or 0.5)) if st is not None else 0.0
            for a in asks_here:
                s = self.state[a.id]
                if self.one_follow and a.id in self.looked and s.status == "asked":
                    continue  # asked to look round, she walks on with the stage still open
                if (s.status == "asked" and a.kind in QUESTION_KINDS and a is self.current
                        and answer_verdict(a.expect, " ".join(r.get("text", "") for r in self._assistant_since(view, self.last_user_t))) == "right"):
                    continue  # answered right: she walks on while the answer still plays (her plot closes it at her next turn)
                if s.status in ("pending", "asked"):
                    return False
                if s.status == "resolved" and s.t_resolved is not None and t - s.t_resolved < hold:
                    return False
            return True
        for a in asks_here:
            s = self.state[a.id]
            if self.one_follow and a.id in self.looked and s.status == "asked":
                continue  # asked to look round, she walks on with the stage still open
            if s.status in ("pending", "asked"):
                return False
            if s.status == "resolved" and st is not None and s.t_resolved is not None and t - s.t_resolved < st.hold_after_change_s:
                return False
            if a.kind in DEVICE_KINDS + QUESTION_KINDS and s.status == "resolved" and not s.reacted and a is not self.current:
                # the reaction is owed at the station where the change happened (a word or nothing)
                # 1 s after the hold (was 3 s; a video call held 7.7 s after the lamp lit)
                if self.cued:  # (NEEDS_ATTENTION.md, verified fix): wait for the owed reaction, then go on checking the asks due here
                    if st is not None and t - (s.t_resolved or t) < st.hold_after_change_s + REACT_WAIT_S:
                        return False
                    continue
                return t - (s.t_resolved or t) >= st.hold_after_change_s + REACT_WAIT_S if st else True
        return True

    # -------------------------------------------------------------- the cue lines the plot owes
    def push_line(self, text: str, note: str = "", cue: Optional[str] = None) -> None:
        self.cue_lines.append((text, note, cue))
        self.log.append({"event": "line_owed", "cue": cue, "text": text})

    def set_goal(self, ask_id: str, goal: dict) -> None:
        """The change of mind: the ask's goal is the latest wish from now on (reopened if it had been closed)."""
        s = self.state.get(ask_id)
        if s is None:
            return
        s.goal = {k: dict(v) for k, v in goal.items()}
        if s.status in ("resolved", "given_up"):
            s.status, s.t_resolved, s.outcome, s.reacted = "asked", None, None, False
            self.i = min(self.i, [a.id for a in self.asks].index(ask_id))
        self.log.append({"event": "goal_set", "ask": ask_id, "goal": s.goal})

    def set_hold(self, ids: list) -> None:
        self.cue_hold = set(ids)

    def set_world(self, world: Any) -> None:
        self.cue_world = world

    def outcomes(self) -> dict:
        out = {a.id: {"status": self.state[a.id].status, "outcome": self.state[a.id].outcome,
                      "clarify_answers": self.state[a.id].clarify_answers, "corrections": self.state[a.id].corrections,
                      "named": self.state[a.id].named, "t_asked": self.state[a.id].t_asked, "t_resolved": self.state[a.id].t_resolved}
               for a in self.asks}
        for a in self.asks:  # H2: only when it happened (records without it stay as they were)
            if self.state[a.id].anticipated:
                out[a.id]["anticipated"] = True
        for a in self.asks:  # keys, only for asks of the new kinds (h1 rows unchanged)
            if a.kind in QUESTION_KINDS + ("act", "memory_devices"):
                out[a.id].update(kind=a.kind, label=a.label, rechecks=self.state[a.id].rechecks,
                                 goal=self.state[a.id].goal if a.kind == "memory_devices" else None)
        return out
