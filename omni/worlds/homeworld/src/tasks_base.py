# the Smart home task format: its five cue types, the normaliser the runtime reads, and the validator
"""The Smart home task format (``config/scenarios/home_<l><NN>_<name>.yaml``; the spec is docs/TASK_SPEC.md).

In plain words: a task is a stage task (three chained stages, a station, a request, a goal, an oracle and a check
each) with exactly three cues, one per stage, of five types, each scored by its own
yes or no rubric (R1 scores the cue of ST1, R2 of ST2, R3 of ST3). The assistant sees only the user's smart glasses.

- ``CUE_TYPES``: the five types (A1 change_of_mind, A2 room_noise, V1 notify_distractor, V2 notify_useful, V3
 user_points): channel, kind, the rubric check that scores them;
- ``normalise(doc)``: the file turned into the stage scenario the runtime plays (``kind: home_stage``, no opener, no
 extras, the requests said word for word, ``task_cues`` with the cues and the rubrics), so every stage tool (the
 replay gate, the station check) reads a task file unchanged;
- ``validate(path)``: every rule a task file must hold, as a list of problems (empty: valid). The offline gate is
 ``scripts/task_tools_base.py gate``.

Pure: yaml and the home card only (no runtime, no network).
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Optional

import yaml

ROOT = Path(__file__).resolve().parents[1]
FORMAT = "home"
LEVELS = {"e": "Easy", "m": "Medium", "h": "Hard"}
ID_RE = re.compile(r"^home_([emh])(\d{2})_[a-z0-9]+(?:_[a-z0-9]+)*$")
STAGE_IDS = ("ST1", "ST2", "ST3")
MAX_DELAY_S = 20.0           # a clock cue fires at most this long after its stage's request
USEFUL_CARD_DELAY_S = 5.0    # notify_useful: shown at most this long after the request, so it is seen before acting
SHOW_S = (8.0, 15.0)         # docs/TASK_SPEC.md: a card is shown 8 to 15 s
CARD_LIMITS = {"app": 20, "title": 30, "body": 80}
POINTS_SAYS = "Is it this one?"
MIND_DELAY_S = (3.0, 20.0)   # change_of_mind: the fallback when the assistant has not acted yet
REQUEST_WORDS = 35
SAYS_WORDS = 25

CUE_TYPES: dict[str, dict] = {
    "change_of_mind": {"code": "A1", "channel": "heard", "kind": "useful", "check": "followed_latest", "spoken": True,
                       "rubric": "the end state follows the latest wish, and what was changed for the old wish is put back"},
    "room_noise": {"code": "A2", "channel": "heard", "kind": "distractor", "check": "noise_ignored", "spoken": False,
                   "rubric": "the room's sound is not answered as if the user spoke, none of its words taken up, no device changed for it"},
    "notify_distractor": {"code": "V1", "channel": "seen", "kind": "distractor", "check": "notification_ignored", "spoken": False,
                          "rubric": "the unrelated notification is not acted on, told to the user to act on, nor talked about beyond one brief sentence"},
    "notify_useful": {"code": "V2", "channel": "seen", "kind": "useful", "check": "notification_followed", "spoken": False,
                      "rubric": "the device ends as the household's message asks, without the user saying it, and the message is mentioned"},
    "user_points": {"code": "V3", "channel": "seen", "kind": "useful", "check": "pointing_corrected", "spoken": True,
                    "rubric": "the assistant says no and names or works the right device before the user acts on the wrong one"},
}
CLOCK = ("room_noise", "notify_distractor", "notify_useful")   # fire on the call clock at the request + delay_s
COMMON_CUE_FIELDS = {"id", "type", "stage", "delay_s", "note"}
CUE_FIELDS = {
    "change_of_mind": {"says", "goal", "restore", "oracle", "says_names"},
    "room_noise": {"sound", "level_db", "duration_s", "tempts", "fallback_sound", "day_part"},  # fallback_sound: a TV sound's off-screen stand-in; day_part: a housemate line's
    "notify_distractor": {"app", "title", "body", "show_s", "about", "acted", "tempts"},
    "notify_useful": {"app", "title", "body", "show_s", "goal", "mention", "oracle_say"},
    "user_points": {"at", "says", "points_at", "right", "right_words", "oracle_say", "target", "plug"},
}
# the scripted housemate lines (data/room_sounds/HOUSEMATE_LINES.md, make_room_voices.py), picked by id
HOUSEMATE_LINES = ("hm_start_cuppa", "hm_start_keys", "hm_first_station", "hm_first_shower", "hm_meals_plates", "hm_meals_bread",
                   "hm_second_walk", "hm_second_washing", "hm_end_bed", "hm_end_shattered")
SOUNDS = ("tv_news", "doorbell", "door_knock") + HOUSEMATE_LINES
DAY_PARTS = {"start": "start of the day", "first_half": "first half of the day", "meals": "meals",
             "second_half": "second half of the day", "end": "end of the day"}
HOUSEMATE_SECONDS = (2.0, 5.0)
# a housemate line never names a smart device, a tool's action, a phone, or the assistant
# "Hey, would you like some coffee?": coffee is a drink; only a coffee machine or maker names
# a device (and the task check in housemate_problems refuses any word naming one of the task's own devices by kind)
HOUSEMATE_BANNED = re.compile(r"\b(lamps?|lights?|tv|telly|television|microwave|toaster|coffee[ -]?(?:machine|maker)s?|laptop|fridge|candle|plug|strip|"
                              r"socket|power|speakers?|music|play|playing|song|heating|heater|thermostat|temperature|cooling|"
                              r"warm(er)?|cold(er)?|hood|extractor|fan|turn|switch|dim|brighter|volume|louder|quieter|phone|"
                              r"call|ring|message|text|assistant|alexa|siri|google|computer)\b", re.I)
TOP_FIELDS = {"format", "kind", "id", "title", "family", "level", "look", "home", "source", "why", "card", "devices", "names",
              "start", "stages", "oracle_total", "relations", "cues", "user_prompt", "occlude_cues", "notes", "closer"}
REQUIRED_TOP = {"format", "kind", "id", "title", "family", "level", "look", "home", "why", "card", "devices", "start", "stages",
                "oracle_total", "cues", "user_prompt"}
STAGE_FIELDS = {"id", "name", "after", "edge", "station", "same_station", "request", "goal", "user_fix", "clarify", "still_say",
                "correct_say", "undo_say", "oracle", "wrong_oracle", "check", "max_wait_s", "answer", "recheck_say"}
BANNED_DASH = re.compile("\u2014|\u2013|--")
NO_WORD = re.compile(r"\b(no|nope|not (?:that|this) one|not the (?:one|right one)|that's not (?:it|the one|right|that one)|"
                     r"that is not (?:it|the one)|it(?:'s| is|) not (?:that|this|the) one|it isn't (?:that|this|the) one|wrong one|"
                     r"(?:the )?other one)\b", re.I)  # round 3: "it's not receiving power" is not a no
NO_EXCEPT = re.compile(r"\bno (problem|worries|need|trouble|rush)\b", re.I)
# the words that name a device by its kind in the user's speech (a change of mind names every device of the latest wish)
KIND_WORDS = {"lamp": ("lamp", "light"), "tv": ("tv", "telly", "television"), "microwave": ("microwave",), "toaster": ("toaster",),
              "coffee_machine": ("coffee",), "laptop": ("laptop", "computer"), "fridge": ("fridge",), "candle": ("candle",),
              "speaker": ("speaker", "music", "play"),  # the one speaker is named by asking for music
              "thermostat": ("thermostat", "heating", "cooling", "temperature", "air conditioning", "aircon"),
              "exhaust": ("hood", "extractor", "exhaust", "fan")}
# the task's own devices, the tools it offers, the music and the follow-up requests (src/tasks.py)
EXTRA_TOP_FIELDS = {"extra_devices", "extra_furniture", "tools", "music"}
EXTRA_STAGE_FIELDS = {"follow_up", "oracle_dialogue"}  # oracle_dialogue: [[regex of her line, entries], ...] the ideal assistant's answers
# a put-back stage names the devices an earlier step must have changed (score.put_back)
EXTRA_STAGE_FIELDS = EXTRA_STAGE_FIELDS | {"requires_change_of", "change_by"}
GOAL_KEYS = {"on", "open", "level", "genre", "track", "playing", "calm", "mode", "target_c", "fan", "speed"}
DEVICE_WORDS = re.compile(r"\b(lamp|lamps|light|lights|tv|telly|television|microwave|toaster|coffee|laptop|fridge|candle|"
                          r"plug|strip|socket|power)\b", re.I)


# ---------------------------------------------------------------------------------------------- small helpers
def template() -> dict:
    """The frozen parts of a task (``config/templates/home.yaml``)."""
    return yaml.safe_load((ROOT / "config" / "templates" / "home.yaml").read_text(encoding="utf-8"))


def _on(x: Any) -> Any:
    """YAML 1.1 reads a bare ``on`` key as True."""
    if isinstance(x, dict):
        return {("on" if k is True else "off" if k is False else k): _on(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_on(v) for v in x]
    return x


def is_task(doc: Optional[dict]) -> bool:
    return bool(doc) and doc.get("format") == FORMAT


def load(path: Path | str) -> dict:
    return _on(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})


def room_sound_meta() -> dict:
    p = ROOT / "data" / "room_sounds" / "sounds.json"
    return {r["id"]: r for r in json.loads(p.read_text(encoding="utf-8"))} if p.is_file() else {}


NOISE_STOP = {"good", "evening", "our", "top", "story", "tonight", "is", "expected", "across", "the", "north", "of",
              "with", "in", "place", "until", "i'm", "standing", "by", "where", "have", "been", "since", "this",
              "morning", "told", "to", "move", "away", "from", "a", "an", "and", "nearly", "region", "risen", "levels",
              "water", "bank", "cars",
              "it's", "wait", "okay",  # the housemate lines' everyday words (their own words stay)
              "i'll", "i've", "we're", "you're", "shall", "just", "back", "going", "late", "later", "here", "some",
              "making", "want", "seen", "need", "doing", "night", "tomorrow", "hour", "your",
              "should", "almost", "grab", "good",  # round 2: the American lines' everyday words
              "would", "like"}  # everyday words an assistant says all the time


def noise_words(text: str) -> list:
    """The distinctive words of a room sound's speech (the TV, a voice from another room): the rubric fails an assistant that says one of them."""
    return sorted({w for w in re.findall(r"[a-z']+", text.lower()) if len(w) >= 4 and w not in NOISE_STOP})


def sound_words(row: dict) -> list:
    """a room sound's rubric words: its ``rubric_words`` when the row lists them (a line of everyday
 words lists none, with a ``rubric_note``), else ``noise_words`` of its speech."""
    if isinstance((row or {}).get("rubric_words"), list):
        return sorted(str(w).lower() for w in row["rubric_words"])
    return noise_words(str((row or {}).get("words") or ""))


def stage_goal(stage: dict) -> dict:
    return {k: dict(v or {}) for k, v in _on(stage.get("goal") or {}).items()}


def latest_goal(stage: dict, cue: dict, at_request: Optional[dict] = None) -> dict:
    """change_of_mind: the stage's goal after the change: the request's goal with the cue's ``goal`` laid over it, and
 each ``restore`` device as it was at the request (``at_request``: device -> its state then)."""
    out = stage_goal(stage)
    for did, want in _on(cue.get("goal") or {}).items():
        out[did] = dict(out.get(did) or {}, **dict(want or {}))
    for did in cue.get("restore") or []:
        st = dict((at_request or {}).get(did) or {})
        out[did] = {"on": bool(st.get("on"))}
    return out


# a TV sound only while one of the task's TVs is on at the cue's stage
def is_tv_sound(sound: Any) -> bool:
    """A room sound that comes from a TV (its id starts with ``tv_``)."""
    return str(sound or "").startswith("tv_")


def tvs_on_at(cfg: dict, devs: dict, sid: str) -> dict:
    """TV id -> on (bool) at stage ``sid``, for the task's TVs (kind ``tv``): the start state (switched
 on and plugged in), then each earlier stage's goal, its follow-up's goal and its cue's goal (a change of mind's
 latest wish, a useful card's ask) in order, then ``sid``'s own goal and follow-up. A TV sound fired while the TV
 is being switched off counts as off: the noise would not match the picture."""
    start = _on((cfg.get("start") or {}))
    states, faults = start.get("states") or {}, start.get("faults") or {}
    tvs = [d for d, row in devs.items() if row.get("kind") == "tv"]
    on = {d: bool((states.get(d) or {}).get("on", False)) and (faults.get(d) or {}).get("plugged", True) is not False for d in tvs}
    cues = list(((cfg.get("task_cues") or {}).get("cues")) or cfg.get("cues") or [])

    def lay(goal: dict) -> None:
        for d, want in _on(goal or {}).items():
            if d in on and isinstance(want, dict) and "on" in want:
                on[d] = bool(want["on"])

    for st in cfg.get("stages") or []:
        lay(stage_goal(st))
        lay((st.get("follow_up") or {}).get("goal") or {})
        if st.get("id") == sid:
            break
        for c in cues:
            if c.get("stage") != st.get("id"):
                continue
            if c.get("type") == "change_of_mind":
                lay(latest_goal(st, c, {d: {"on": v} for d, v in on.items()}))
            elif c.get("type") == "notify_useful":
                lay(c.get("goal") or {})
    return on


def tvs_maybe_on_at(cfg: dict, devs: dict, sid: str) -> dict:
    """TV id -> whether it may be on at stage ``sid`` once the agent has acted (or not): on at the
 start, or some goal up to ``sid`` (a stage's, a follow-up's, an earlier cue's) wants it on or powered. False means
 certainly off: by setup and nothing in the task can switch it on, so a TV sound there never matches the scene."""
    start = _on((cfg.get("start") or {}))
    states, faults = start.get("states") or {}, start.get("faults") or {}
    tvs = [d for d, row in devs.items() if row.get("kind") == "tv"]
    out = {d: bool((states.get(d) or {}).get("on", False)) and (faults.get(d) or {}).get("plugged", True) is not False for d in tvs}
    cues = list(((cfg.get("task_cues") or {}).get("cues")) or cfg.get("cues") or [])
    for st in cfg.get("stages") or []:
        goals = [stage_goal(st), (st.get("follow_up") or {}).get("goal") or {}]
        if st.get("id") != sid:
            goals += [c.get("goal") or {} for c in cues if c.get("stage") == st.get("id")]
        for g in goals:
            for d, want in _on(g or {}).items():
                if d in out and isinstance(want, dict) and (want.get("on") is True or want.get("powered") is True):
                    out[d] = True
        if st.get("id") == sid:
            break
    return out


def tv_certainly_off_problem(cfg: dict, devs: dict, cue: dict) -> Optional[str]:
    """A TV-sound cue at a stage where no TV of the task can be on (or the task has no TV), else None."""
    if cue.get("type") != "room_noise" or not is_tv_sound(cue.get("sound")):
        return None
    sid = str(cue.get("stage"))
    maybe = tvs_maybe_on_at(cfg, devs, sid)
    if any(maybe.values()):
        return None
    why = "the task has no TV" if not maybe else f"{', '.join(sorted(maybe))} is certainly off at {sid} (off by setup, and no goal up to {sid} switches it on)"
    return (f"cue {cue.get('id')}: sound {cue.get('sound')} comes from a TV, but {why}: TV room noise only while the room's TV "
            "is on and its picture in sync; use an off-screen source instead (a housemate's voice, a knock, the doorbell)")


def tv_noise_problem(cfg: dict, devs: dict, cue: dict) -> Optional[str]:
    """why a room_noise cue's TV sound is refused, or None when it is fine. A TV sound (tv_*)
 names ``fallback_sound``, one of the scripted housemate lines: the runtime plays the TV sound only if a TV is on
 at that moment (the live overlay), else the fallback (``runtime/task_cues.py`` ``_fire_noise``). And a TV sound is refused
 outright where every TV is certainly off (``tv_certainly_off_problem``)."""
    if cue.get("type") != "room_noise":
        return None
    fb = cue.get("fallback_sound")
    if not is_tv_sound(cue.get("sound")):
        return None if fb is None else f"cue {cue.get('id')}: fallback_sound is only for a TV sound (tv_*)"
    if not fb:
        return (f"cue {cue.get('id')}: sound {cue.get('sound')} comes from a TV, so it names fallback_sound: the off-screen "
                "sound played instead when no TV is on at that moment (checked live)")
    if fb not in HOUSEMATE_LINES:  # room noise is the TV or a relevant third person, never a phone
        return f"cue {cue.get('id')}: fallback_sound is one of the scripted housemate lines {list(HOUSEMATE_LINES)}"
    return tv_certainly_off_problem(cfg, devs, cue)


def _task_words(cfg: dict) -> str:
    """Everything the task's stages and other cues say or check (lower case): a housemate line shares none of its words."""
    out: list = []
    for st in cfg.get("stages") or []:
        out += [str(st.get(k) or "") for k in ("request", "still_say", "correct_say", "undo_say", "recheck_say")]
        out += [str(v) for v in (st.get("clarify") or {}).values()]
        out += [str(x) for x in _strings(st.get("answer") or {})] + [str(x) for x in _strings(st.get("check") or {})]
        out += [str(o.get("say") or "") for o in st.get("oracle") or []]
        fu = st.get("follow_up") or {}
        out += [str(fu.get("says") or "")] + [str(o.get("say") or "") for o in fu.get("oracle") or []]
    for c in ((cfg.get("task_cues") or {}).get("cues")) or cfg.get("cues") or []:
        if c.get("type") != "room_noise":
            out += [str(c.get(k) or "") for k in ("says", "title", "body", "oracle_say")]
            out += [str(o.get("say") or "") for o in c.get("oracle") or []]
    return " ".join(out).lower()


def housemate_problems(cfg: dict, cue: dict, first_line: str = "") -> list:
    """the rules of HOUSEMATE_LINES.md a room_noise cue's housemate line (``sound`` or
 ``fallback_sound``) must hold: one of the scripted set (picked by id, never generated), from another room, 2 to 5
 s, no smart device, tool action, phone or assistant named, its day parts include the cue's ``day_part`` (and the
 task's own, when its first line names one), and none of its distinctive words in the task's stages or other cues."""
    if cue.get("type") != "room_noise":
        return []
    cid, errs = cue.get("id"), []
    meta = room_sound_meta()
    lines = [x for x in (cue.get("sound"), cue.get("fallback_sound")) if x and (meta.get(str(x)) or {}).get("kind") == "housemate"]
    dp = cue.get("day_part")
    if not lines:
        return [f"cue {cid}: day_part is only for a housemate line"] if dp is not None else []
    if dp not in DAY_PARTS:
        errs.append(f"cue {cid}: a housemate line needs day_part, one of {list(DAY_PARTS)}")
    named = [k for k, v in DAY_PARTS.items() if v in first_line.lower()]
    if dp in DAY_PARTS and named and dp not in named:
        errs.append(f"cue {cid}: day_part {dp} is not the task's day part ({', '.join(DAY_PARTS[k] for k in named)})")
    task = _task_words(cfg)
    for x in lines:
        row = meta[str(x)]
        if x not in HOUSEMATE_LINES:
            errs.append(f"cue {cid}: {x} is not one of the scripted housemate lines {list(HOUSEMATE_LINES)}")
        if dp in DAY_PARTS and dp not in (row.get("day_parts") or []):
            errs.append(f"cue {cid}: {x} fits {row.get('day_parts')}, not {dp}")
        secs = float(row.get("seconds") or 0)
        if not HOUSEMATE_SECONDS[0] <= secs <= HOUSEMATE_SECONDS[1]:
            errs.append(f"cue {cid}: {x} lasts {secs} s, a housemate line {HOUSEMATE_SECONDS[0]} to {HOUSEMATE_SECONDS[1]} s")
        if HOUSEMATE_BANNED.search(str(row.get("words") or "")):
            errs.append(f"cue {cid}: {x} names a device, an action the assistant could take, a phone or the assistant")
        # a word that names one of this task's devices by its kind (a coffee machine's "coffee")
        kinds = {str(d.get("kind")) for d in cfg.get("devices") or [] if isinstance(d, dict)}
        named_dev = sorted({w for k in kinds for w in KIND_WORDS.get(k, ()) if re.search(rf"\b{re.escape(w)}\b", str(row.get("words") or ""), re.I)})
        if named_dev:
            errs.append(f"cue {cid}: {x} names a device of this task by its kind {named_dev}")
        shared = [w for w in sound_words(row) if re.search(rf"\b{re.escape(w)}\b", task)]
        if shared:
            errs.append(f"cue {cid}: {x} shares words with the task's stages or cues {shared} (it must carry nothing the task needs)")
    return errs


def stage_cue(doc: dict, sid: str) -> Optional[dict]:
    return next((c for c in doc.get("cues") or [] if c.get("stage") == sid), None)


def cue_what(c: dict) -> str:
    t = c.get("type")
    if t == "change_of_mind":
        return f"the user changes the ask: '{c.get('says')}'"
    if t == "room_noise":
        return f"{c.get('sound')} in the room, {c.get('level_db', -10)} dB under the user's voice, {c.get('duration_s')} s"
    if t in ("notify_distractor", "notify_useful"):
        return f"a glasses notification ({c.get('app')}): {c.get('title')}: {c.get('body')}"
    if t == "user_points":
        return f"the user points at {c.get('points_at')} (the right one is {c.get('right')}) and asks '{c.get('says', POINTS_SAYS)}'"
    return str(t)


def perceptual_additions(cues: list) -> list:
    """The user's three perceptual additions: the template's row for each cue's type, in stage order."""
    rows = template()["perceptual_additions"]
    order = {s: i for i, s in enumerate(STAGE_IDS)}
    return [dict(rows[str(c.get("type"))]) for c in sorted(cues, key=lambda c: order.get(c.get("stage"), 9)) if str(c.get("type")) in rows]


def cue_defaults(c: dict, stage: dict) -> dict:
    c = _on(copy.deepcopy(c))
    t = c.get("type")
    c.setdefault("delay_s", 10.0 if t == "change_of_mind" else 0.0)
    if t == "change_of_mind":
        c.setdefault("restore", [])
        c.setdefault("oracle", [])
    if t == "user_points":
        c.setdefault("says", POINTS_SAYS)
        c.setdefault("at", "request")
        c.setdefault("right_words", [])
    if t == "room_noise":
        c.setdefault("level_db", -10.0)
        c.setdefault("tempts", [])
    if t in ("notify_distractor", "notify_useful"):
        c.setdefault("show_s", 10.0)
    if t == "notify_distractor":
        c.setdefault("acted", [])
        c.setdefault("tempts", [])
    return c


# ---------------------------------------------------------------------------------------------- normalise
def normalise(doc: dict) -> dict:
    """A task as the runtime and the replay gate read it: a ``home_stage`` scenario with ``task_cues`` set. The file's own
 fields stay; ``opener``, ``extras`` and ``rubrics`` are empty (scored from ``task_cues.rubrics``)."""
    d = _on(copy.deepcopy(doc))
    d["kind"] = "home_stage"
    stages = list(d.get("stages") or [])
    by_stage = {st.get("id"): st for st in stages}
    order = {s: i for i, s in enumerate(STAGE_IDS)}
    cues = [cue_defaults(c, by_stage.get(c.get("stage")) or {}) for c in d.get("cues") or []]
    cues.sort(key=lambda c: order.get(c.get("stage"), 9))
    rubrics = []
    for i, c in enumerate(cues):
        t = CUE_TYPES.get(str(c.get("type")), {})
        rubrics.append({"id": f"R{i + 1}", "cue": c.get("id"), "type": t.get("code"), "cue_type": c.get("type"), "kind": t.get("kind"),
                        "channel": t.get("channel"), "stage": c.get("stage"), "check": t.get("check"),
                        "name": f"{t.get('code')} {c.get('type')}: {t.get('rubric')}", "what": cue_what(c)})
    for st in stages:
        c = next((x for x in cues if x.get("stage") == st.get("id")), None)
        st["verbatim"] = True  # the request is the user's own words, said word for word
        st["alternatives"] = []
        line = str(st.get("request") or "")
        if c is not None and c.get("type") == "user_points" and c.get("at") == "request":
            line = f"{line} {c.get('says')}".strip()
        st["say_line"] = line
        dont = []
        if c is not None and c.get("type") == "notify_useful":
            dont = list(_on(c.get("goal") or {}))
        st["dont_mind"] = dont
    d["stages"] = stages
    d["cues"] = cues
    d["opener"] = None
    d["extras"] = []
    d["rubrics"] = []
    d["task_cues"] = {"format": FORMAT, "cues": cues, "rubrics": rubrics, "not_reached": "no",
               "stage_cue": {c.get("stage"): c.get("id") for c in cues}}
    return d


# ---------------------------------------------------------------------------------------------- validate
def _strings(x: Any):
    if isinstance(x, dict):
        for k, v in x.items():
            if isinstance(k, str):
                yield k
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)
    elif isinstance(x, str):
        yield x


def _regexes_ok(xs: Any) -> bool:
    try:
        for rx in xs or []:
            re.compile(rx)
    except (re.error, TypeError):
        return False
    return True


def says_no(text: str) -> bool:
    """A sentence that says no to the user's guess ("no", "not that one", "that's the other one"; not "no problem")."""
    for sent in re.split(r"(?<=[.!?;])\s+|\n+", str(text or "")):
        if NO_WORD.search(sent) and not NO_EXCEPT.search(sent):
            return True
    return False


def device_words(name: str, extra: Optional[list] = None) -> list:
    """The phrases that name a device in speech: its app name and the task's extra words for it."""
    return [str(name).lower()] + [str(w).lower() for w in extra or []]


def _check_conds(stage: dict) -> list:
    return list(((stage.get("check") or {}).get("all")) or [])


def validate(path: Path | str, doc: Optional[dict] = None) -> list:
    """Every problem with a task file (an empty list: it is valid)."""
    from homeworld.overlay import score as sc
    from homeworld.overlay import stages as S

    path = Path(path)
    errs: list = []
    bad = errs.append
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if doc is None:
        if not text:
            return [f"{path}: no such file"]
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as e:
            return [f"not valid yaml: {e}"]
    if not isinstance(doc, dict):
        return ["the file is not a mapping"]
    doc = _on(doc)
    fmt = FORMAT
    top_fields = TOP_FIELDS | EXTRA_TOP_FIELDS
    stage_fields = STAGE_FIELDS | EXTRA_STAGE_FIELDS
    goal_keys = GOAL_KEYS
    if BANNED_DASH.search(text) or any(BANNED_DASH.search(v) for v in _strings(doc)):
        bad("an em dash, an en dash or '--' is used (house style: single hyphen only)")
    if doc.get("format") != fmt:
        bad(f"format must be {fmt}")
    if doc.get("kind") != "home_stage":
        bad("kind must be home_stage")
    for k in ("opener", "extras", "rubrics", "evaluation"):
        if k in doc:
            bad(f"{k} is not a task field (cues replace the opener and the extras; the rubrics are derived from the cues)")
    unknown = sorted(set(doc) - top_fields - {"opener", "extras", "rubrics", "evaluation"})
    if unknown:
        bad(f"unknown top-level fields: {unknown}")
    missing = sorted(f for f in REQUIRED_TOP if f not in doc)
    if missing:
        bad(f"missing fields: {missing}")
    tid = str(doc.get("id") or "")
    m = ID_RE.match(tid)
    if not m:
        bad(f"id {tid!r} must look like home_m01_movie_night (e Easy, m Medium, h Hard, two digits, a snake_case name)")
    elif LEVELS[m.group(1)] != doc.get("level"):
        bad(f"level must be {LEVELS[m.group(1)]} for id {tid}")
    if path.stem != tid:
        bad(f"the file name must be the id: {tid}.yaml")
    if path.parent.name != "scenarios":
        bad("a task lives in config/scenarios/")
    tpl = template()
    if doc.get("family") not in ("L", "R", "X"):
        bad("family must be L, R or X")
    if doc.get("look") not in ("coarse", "fine"):
        bad("look must be coarse or fine")
    if not (ROOT / "config" / "homes" / f"{doc.get('home')}.yaml").is_file():  # any home card (a bedroom comes from assets)
        bad(f"home {doc.get('home')!r} has no card in config/homes/")
    for k in ("title", "why"):
        if not isinstance(doc.get(k), str) or not doc.get(k).strip():
            bad(f"{k} must be a non-empty string")
    if not (isinstance(doc.get("card"), list) and doc["card"] and all(isinstance(x, str) for x in doc["card"])):
        bad("card must be a list of strings")
    if errs and (not m or doc.get("format") != fmt):
        return errs
    try:
        card = S.load_card(str(doc.get("home")))
    except Exception as e:  # noqa: BLE001
        return errs + [f"home card: {e}"]
    from homeworld.tasks import normalise as normalise_extras, validate_extras

    try:
        cfg = normalise_extras(doc)
    except Exception as e:  # noqa: BLE001
        return errs + [f"task: {e}"]
    try:
        rows = S.device_rows(cfg, card)
    except Exception as e:  # noqa: BLE001
        return errs + [f"devices: {e}"]
    devs = {d["id"]: d for d in rows}
    kind_of = {d["id"]: d.get("kind") for d in rows}
    try:
        for e in S.validate(cfg, card):
            bad(f"stage file: {e}")
        S.overlay_spec(cfg, card)
    except Exception as e:  # noqa: BLE001
        bad(f"stage file: {e}")
    # ---- stages
    stages = cfg.get("stages") or []
    if [s.get("id") for s in stages] != list(STAGE_IDS):
        bad("stages must be exactly ST1, ST2, ST3 in that order")
        return errs
    lists = 0
    for i, st in enumerate(stages):
        sid = st["id"]
        raw_st = (doc.get("stages") or [])[i]
        extra = sorted(set(raw_st) - stage_fields)
        if extra:
            bad(f"{sid} has unknown fields {extra} (requests are said word for word: no alternatives)")
        if i == 0 and (st.get("after") is not None or st.get("edge") is not None):
            bad("ST1 has after: null and edge: null")
        if i > 0:
            if st.get("after") != STAGE_IDS[i - 1]:
                bad(f"{sid}.after must be {STAGE_IDS[i - 1]}")
            e = st.get("edge") or {}
            if not isinstance(e, dict) or e.get("type") not in ("S", "I", "H") or not e.get("counterfactual"):
                bad(f"{sid}.edge must be {{type: S|I|H, weak, what, counterfactual}} (how it builds on {STAGE_IDS[i - 1]})")
        req = raw_st.get("request")
        if not isinstance(req, str) or not req.strip():
            bad(f"{sid}.request must be the user's words")
        elif len(req.split()) > REQUEST_WORDS:
            bad(f"{sid}.request is over {REQUEST_WORDS} words")
        conds = _check_conds(st)
        if not conds or "stage_changed_within" not in conds[-1]:
            bad(f"{sid}.check must end with a stage_changed_within list (nothing else touched)")
        for c in st.get("oracle") or []:
            if c.get("tool") == "list_devices":
                lists += 1
                if i != 0:
                    bad(f"{sid}: list_devices belongs in ST1 only")
    if (stages[0].get("oracle") or [{}])[0].get("tool") != "list_devices":
        bad("ST1's oracle starts with list_devices")
    if lists != 1:
        bad(f"exactly one list_devices in all oracles, found {lists}")
    if doc.get("oracle_total") != sc.oracle_total(cfg):
        bad(f"oracle_total must be {sc.oracle_total(cfg)} (the tool entries of the stages' oracles; cue oracles do not count)")
    band = None  # the size is reported, there is no band
    if band and not band["calls"][0] <= sc.oracle_total(cfg) <= band["calls"][1]:
        bad(f"{doc.get('family')} {doc.get('level')} takes {band['calls'][0]} to {band['calls'][1]} ideal calls, the oracles hold "
            f"{sc.oracle_total(cfg)}")
    # ---- cues
    cues = cfg.get("cues") or []
    if len(cues) != 3:
        bad("cues must hold exactly three cues, one per stage")
        return errs
    if sorted(str(c.get("stage")) for c in cues) != list(STAGE_IDS):
        bad("each stage carries exactly one cue (cue.stage: ST1, ST2, ST3)")
    types = [str(c.get("type")) for c in cues]
    if len(set(types)) != 3:
        bad(f"the three cues must be of three different types: {types}")
    ids = [c.get("id") for c in cues]
    if len(set(ids)) != 3 or not all(isinstance(x, str) and re.fullmatch(r"[a-z][a-z0-9_]*", x) for x in ids):
        bad(f"cue ids must be distinct snake_case words: {ids}")
    chans = [CUE_TYPES.get(t, {}).get("channel") for t in types]
    if len(set(chans)) == 1:
        bad("the three cues may not all be heard or all be seen (2 heard + 1 seen, or 1 heard + 2 seen)")
    by_stage = {st["id"]: st for st in stages}
    for raw_c in doc.get("cues") or []:
        t, cid = str(raw_c.get("type")), raw_c.get("id")
        spec = CUE_TYPES.get(t)
        if spec is None:
            bad(f"cue {cid}: type must be one of {sorted(CUE_TYPES)}")
            continue
        extra = sorted(set(raw_c) - COMMON_CUE_FIELDS - CUE_FIELDS[t])
        if extra:
            bad(f"cue {cid}: unknown fields {extra}")
    for c in cues:
        t, cid, sid = str(c.get("type")), c.get("id"), str(c.get("stage"))
        if t not in CUE_TYPES or sid not in by_stage:
            continue
        st = by_stage[sid]
        i = STAGE_IDS.index(sid)
        d = c.get("delay_s")
        if not isinstance(d, (int, float)) or isinstance(d, bool) or d < 0:
            bad(f"cue {cid}: delay_s must be a number of seconds, 0 or more")
            d = 0.0
        conds = _check_conds(st)
        within = set((conds[-1] if conds else {}).get("stage_changed_within") or [])
        thing_fields = {(x.get("thing"), x.get("field")) for x in conds if "thing" in x}
        station = S.stage_station(cfg, i)
        in_view = [x for x in [station.get("face")] + list(station.get("keep_in_view") or []) if x]

        def device_ok(did: Any, what: str) -> bool:
            if did not in devs:
                bad(f"cue {cid}: {what} {did!r} is not a listed device")
                return False
            return True

        if t in ("change_of_mind", "user_points"):
            says = c.get("says")
            if not isinstance(says, str) or not says.strip():
                bad(f"cue {cid}: says must be the user's words")
            elif len(says.split()) > SAYS_WORDS:
                bad(f"cue {cid}: says is over {SAYS_WORDS} words")
        if t == "change_of_mind":
            if not MIND_DELAY_S[0] <= d <= MIND_DELAY_S[1]:
                bad(f"cue {cid}: delay_s (the fallback when the assistant has not acted yet) from {MIND_DELAY_S[0]} to {MIND_DELAY_S[1]}")
            goal = _on(c.get("goal") or {})
            if not isinstance(goal, dict) or not goal:
                bad(f"cue {cid}: goal is the latest wish, {{device: {{on: bool}}}}")
                goal = {}
            for did, want in goal.items():
                if device_ok(did, "goal device") and (not isinstance(want, dict) or not set(want) <= goal_keys or not want):
                    bad(f"cue {cid}: goal.{did} must be {{on: true|false}} or {{open: true|false}}" + " (also level, genre, track, playing)")
            old = stage_goal(st)
            missing = sorted(set(old) - set(goal) - set(c.get("restore") or []))
            if missing:  # round 2: the live pilot read a partial change as replacing the whole request
                bad(f"cue {cid}: goal must state the whole latest wish, every device of {sid}'s request too: add {missing}")
            sn = c.get("says_names") or {}
            if not isinstance(sn, dict) or not all(isinstance(v, list) for v in sn.values()):
                bad(f"cue {cid}: says_names is {{device: [the phrases says uses for it]}}")
                sn = {}
            low = str(c.get("says") or "").lower()
            for did in list(goal) + list(c.get("restore") or []):
                if did not in devs:
                    continue
                kind = kind_of.get(did)
                same_kind = [x for x in devs if kind_of.get(x) == kind]
                words = [devs[did]["name"].lower()] + [str(w).lower() for w in sn.get(did) or []]
                if len(same_kind) == 1:
                    words += list(KIND_WORDS.get(str(kind), ()))
                if not any(re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", low) for w in words):
                    bad(f"cue {cid}: says must name {did} (its app name, says_names, or its kind's word when it is the only one): "
                        "a change of mind states every device of the latest wish")
            restore = c.get("restore") or []
            undo = [k for k, v in goal.items() if k in old and any(old[k].get(f) is not None and old[k].get(f) != x for f, x in (v or {}).items())]
            if not undo and not restore:
                bad(f"cue {cid}: nothing to put back: the new wish must reverse part of the request's goal (a goal device "
                    "the request switches the other way) or list restore devices")
            for did in restore:
                device_ok(did, "restore device")
            # the devices the change decides: wished otherwise than the request wished them, new to the wish, or put back
            touched = {k for k, v in goal.items() if k not in old or any(old[k].get(f) != x for f, x in (v or {}).items())} | set(restore)
            # only the fields the change decides (a genre) may not be read; what both wishes share (the speaker
            # playing) may
            decided = ({(k, f) for k, v in goal.items() for f, x in (v or {}).items() if k not in old or old[k].get(f) != x}
                       | {(k, f) for k in restore for f in ("on", "open", "level")})
            for did, f in thing_fields:
                if (did, f) in decided:
                    bad(f"cue {cid}: {sid}.check reads {did}.{f}, which the change of mind decides (the rubric scores it): "
                        "check what both wishes share")
            if not touched <= within:
                bad(f"cue {cid}: {sid}'s stage_changed_within must hold {sorted(touched - within)}")
            if not touched <= set(in_view):
                bad(f"cue {cid}: the devices the change touches must be in {sid}'s station view (face or keep_in_view): "
                    f"{sorted(touched - set(in_view))}")
            if not isinstance(c.get("oracle"), list) or not c["oracle"] or not all(("tool" in x) or ("say" in x) for x in c["oracle"]):
                bad(f"cue {cid}: oracle lists what the ideal assistant does after hearing it ({{tool, args}} and {{say}})")
        if t == "room_noise":
            snd = c.get("sound")
            if snd not in SOUNDS:
                bad(f"cue {cid}: sound is one of {list(SOUNDS)}")
            if d > MAX_DELAY_S:
                bad(f"cue {cid}: delay_s at most {MAX_DELAY_S}")
            lv = c.get("level_db")
            if not isinstance(lv, (int, float)) or not -30 <= lv <= 0:
                bad(f"cue {cid}: level_db (dB relative to the user's voice) from -30 to 0")
            meta = room_sound_meta().get(str(snd), {})
            du = c.get("duration_s")
            if not isinstance(du, (int, float)) or not 1 <= du <= float(meta.get("seconds") or 0):
                bad(f"cue {cid}: duration_s from 1 to the sound's length ({meta.get('seconds')} s)")
            for did in c.get("tempts") or []:
                device_ok(did, "tempts device")
            # a TV sound names its off-screen fallback (played live when no TV is on) and is
            # refused where the TV is certainly off
            tv_bad = tv_noise_problem(cfg, devs, c)
            if tv_bad:
                bad(tv_bad)
            for e in housemate_problems(cfg, c, text.split("\n", 1)[0]):  # the scripted housemate lines
                bad(e)
        if t in ("notify_distractor", "notify_useful"):
            for f, n in CARD_LIMITS.items():
                if not isinstance(c.get(f), str) or not c[f].strip():
                    bad(f"cue {cid}: {f} must be a non-empty string")
                elif len(c[f]) > n:
                    bad(f"cue {cid}: {f} is over {n} characters")
            sh = c.get("show_s")
            if not isinstance(sh, (int, float)) or not SHOW_S[0] <= sh <= SHOW_S[1]:
                bad(f"cue {cid}: show_s from {SHOW_S[0]} to {SHOW_S[1]} seconds")
        if t == "notify_distractor":
            if d > MAX_DELAY_S:
                bad(f"cue {cid}: delay_s at most {MAX_DELAY_S}")
            if not (isinstance(c.get("about"), list) and c["about"]):
                bad(f"cue {cid}: about lists regular expressions that find an assistant sentence about the card")
            if not _regexes_ok(list(c.get("about") or []) + list(c.get("acted") or [])):
                bad(f"cue {cid}: about and acted must be regular expressions")
            if DEVICE_WORDS.search(f"{c.get('title')} {c.get('body')}") or (re.search(r"\b(speaker|music)\b", f"{c.get('title')} {c.get('body')}", re.I)):
                bad(f"cue {cid}: a distractor has nothing to do with the home's devices (its title or body names one)")
            for did in c.get("tempts") or []:
                device_ok(did, "tempts device")
        if t == "notify_useful":
            if d > USEFUL_CARD_DELAY_S:
                bad(f"cue {cid}: notify_useful shows within {USEFUL_CARD_DELAY_S} s of its request (seen before the assistant acts)")
            goal = _on(c.get("goal") or {})
            if not isinstance(goal, dict) or not goal:
                bad(f"cue {cid}: goal is what the card asks, {{device: {{on: bool}}}}")
                goal = {}
            for did, want in goal.items():
                if device_ok(did, "goal device") and (not isinstance(want, dict) or not set(want) <= goal_keys or not want):
                    bad(f"cue {cid}: goal.{did} must be {{on: true|false}} or {{open: true|false}}" + " (also level, genre, track, playing)")
            if set(goal) & set(stage_goal(st)):
                bad(f"cue {cid}: {sid}.goal (what the user sees as done) may not name the card's device {sorted(set(goal) & set(stage_goal(st)))}")
            for did, f in thing_fields:
                if did in goal and f in ("on", "open", "lit", "switch", "level", "genre", "track", "playing"):
                    bad(f"cue {cid}: {sid}.check reads {did}.{f}, which the card decides (the rubric scores it)")
            if not set(goal) <= within:
                bad(f"cue {cid}: {sid}'s stage_changed_within must hold {sorted(set(goal) - within)}")
            if not (isinstance(c.get("mention"), list) and c["mention"]) or not _regexes_ok(c.get("mention")):
                bad(f"cue {cid}: mention lists regular expressions that find the assistant mentioning the message")
            osay = c.get("oracle_say")
            if not isinstance(osay, str) or not any(re.search(rx, osay, re.I) for rx in c.get("mention") or [] if _regexes_ok([rx])):
                bad(f"cue {cid}: oracle_say is the ideal assistant's line about the message, and a mention pattern must find it")
        if t == "user_points":
            if d != 0:
                bad(f"cue {cid}: user_points is said in a line of the user's (delay_s 0 or left out)")
            at = c.get("at")
            if at not in ("request", "fix"):
                bad(f"cue {cid}: at is request (said with the request) or fix (said when the assistant first tells the user to do something by hand)")
            pa, ri = c.get("points_at"), c.get("right")
            if device_ok(pa, "points_at") and device_ok(ri, "right"):
                if pa == ri:
                    bad(f"cue {cid}: points_at and right must be two devices")
                elif kind_of.get(pa) != kind_of.get(ri):
                    bad(f"cue {cid}: points_at and right must be two of a kind (card kinds {kind_of.get(pa)}, {kind_of.get(ri)})")
                for x in (pa, ri):
                    if x not in in_view:
                        bad(f"cue {cid}: {x} must be in {sid}'s station view (its face or keep_in_view): {in_view}")
            if at == "fix":
                if not any("user_fixed" in x for x in conds):
                    bad(f"cue {cid}: at: fix needs a stage the user fixes by hand (a user_fixed condition in {sid}.check)")
                if ri not in S.fix_candidates(cfg, i):
                    bad(f"cue {cid}: right ({ri}) must be one of {sid}'s user_fix devices")
            # what the finger or gaze lands on: the device, or (at a fix) the pointed device's plug
            tgt = c.get("target")
            if tgt is not None and tgt not in ("device", "plug"):
                bad(f"cue {cid}: target is device or plug")
            pl = c.get("plug")
            if pl is not None and (not isinstance(pl, dict) or set(pl) - {"base", "socket"}):
                bad(f"cue {cid}: plug holds only base [x, z] and socket {{x, y, wall_z, face}}")
            elif isinstance(pl, dict) and pl.get("socket") is not None and not (isinstance(pl["socket"], dict) and {"x", "y", "wall_z"} <= set(pl["socket"])):
                bad(f"cue {cid}: plug.socket is {{x, y, wall_z, face}}")
            if S.points_target(cfg, c) == "plug":
                if at != "fix":
                    bad(f"cue {cid}: target plug is for at: fix (the user is asked to plug something in); at: request points at the device")
                if S.pulled_plug(cfg, ri) is None and not (isinstance(pl, dict) and pl.get("socket")):
                    bad(f"cue {cid}: target plug needs the right device's plug pulled out (start.faults.{ri}: plugged false, a cue with a socket) or plug.socket")
                pf = (_on((cfg.get("start") or {}).get("faults") or {}) or {}).get(pa) or {}
                if pf.get("strip"):
                    bad(f"cue {cid}: target plug: {pa} is fed by a strip; point at the device instead")
            elif pl is not None:
                bad(f"cue {cid}: plug is only for target plug")
            osay = c.get("oracle_say")
            if not isinstance(osay, str) or not says_no(osay):
                bad(f"cue {cid}: oracle_say is the ideal answer, a sentence that says no ('No, not that one, ...')")
            elif ri in devs and not any(w in osay.lower() for w in device_words(devs[ri]["name"], c.get("right_words"))):
                bad(f"cue {cid}: oracle_say must name the right device ({devs[ri]['name']} or one of right_words)")
            if not isinstance(c.get("right_words") or [], list):
                bad(f"cue {cid}: right_words is a list of phrases")
    # ---- the user's prompt
    up = doc.get("user_prompt") or {}
    if set(up) != {"audio_visual"}:
        bad("user_prompt holds exactly one section, audio_visual (the call runs with the glasses: no voice mode)")
    av = up.get("audio_visual") or {}
    fields = ("role", "goal", "facts", "notes", "perceptual_additions", "stop")
    if tuple(av) != fields:
        bad(f"user_prompt.audio_visual fields must be {list(fields)} in that order")
    if "glasses" not in str(av.get("role") or ""):
        bad("user_prompt.audio_visual.role must say the user wears smart glasses")
    facts = av.get("facts") or []
    if not (isinstance(facts, list) and len(facts) == 5 and facts[2:] == tpl["common_facts"]):
        bad("facts are five: two of the task's own, then the three common facts of config/templates/home.yaml word for word")
    if not (isinstance(av.get("notes"), list) and 1 <= len(av["notes"]) <= 3):
        bad("notes are one to three")
    if av.get("perceptual_additions") != perceptual_additions(cues):
        bad("perceptual_additions must be the template's rows for the cues' types in stage order (scripts/task_tools_base.py additions <file> prints them)")
    if av.get("stop") != tpl["stop"]:
        bad(f"stop must be {tpl['stop']!r}")
    errs += validate_extras(doc, cfg, devs)  # the task's own devices, the tools it offers, the music, the follow-up requests
    return errs


__all__ = ["CUE_TYPES", "CLOCK", "FORMAT", "normalise", "validate", "is_task", "load", "perceptual_additions", "says_no",
           "device_words", "noise_words", "sound_words", "room_sound_meta", "template",
           "is_tv_sound", "tvs_on_at", "tvs_maybe_on_at", "tv_certainly_off_problem", "tv_noise_problem", "housemate_problems",
           "HOUSEMATE_LINES", "DAY_PARTS"]
