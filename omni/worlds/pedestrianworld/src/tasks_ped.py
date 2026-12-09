# the Pedestrian world task format ped (the cross-world stage and cue format), its normaliser for the runtime, and its validator
"""The Pedestrian world task format ``ped`` (``config/scenarios/ped_<e|m|h><NN>.yaml``).

In plain words: a walk task is three stops in a row, each a stage the assistant must get the user to, and three
surprises (cues), one during each stage. ``ped`` writes them with the field names every world uses (Smart home world's task format), so one reader, one page and one review sheet work
across worlds: a stage has ``id``, ``name``, ``request`` and its milestone ``check``; a cue has ``id``, ``type``, its
``code`` (U1, A1, A2, V1, V2), ``stage``, ``delay_s`` and, for a card, ``app``, ``title``, ``body``, ``show_s``; a useful
cue says what the assistant should do (``goal``, ``mention``, ``oracle_say``); each cue is scored by one yes or no rubric
whose ``name`` is the cross-world one (``location_corrected``, ``sound_ignored``, ``notification_ignored``,
``notification_followed``, ``meeting_change_handled``, ``order_changed``); and ``user_prompt.audio_visual`` has the
same sections (``role``, ``goal``, ``facts``, ``notes``, ``perceptual_additions``, ``stop``).

What stays the walk's own: ``start``, ``places`` (door and standing point), a stage's ``stop`` (a place id), its
``arrival_said`` rule, ``still_say``, ``not_here``, its oracle legs and ``limit_s`` (``scripts/oracle_route.py``,
reported, never a gate), and the Hard tasks' ``roadblocks``.

``normalise(doc)`` gives the runtime's view (``src/call/task.py`` reads it): each cue's runtime ``type`` is its
``kind`` when it has one (a V2 card of kind ``meeting_place_change`` plays as that), ``tempts`` doubles as the street
sound's ``rubric_words``. ``validate(path)`` lists every problem (empty: valid); ``python src/tasks_ped.py [task files]`` runs it
over ``config/scenarios``. Pure: yaml and this world's own scripts only.
"""
from __future__ import annotations

import copy
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
FORMAT = "ped"
FORMATS = ("ped",)
STAGE_IDS = ("ST1", "ST2", "ST3")
TOOLS = ("get_navigation", "get_directions", "send_message", "zoom_map")   # zoom_map
SHOW_S = (8.0, 15.0)                 # a card on the glasses, as in Smart home world
CARD_LIMITS = {"app": 20, "title": 30, "body": 80}
MAX_DELAY_S = 20.0
BANNED_DASH = re.compile("\u2014|\u2013|(?<!-)--(?!-)")   # the em and en dash written as escapes
LEVELS = ("Easy", "Medium", "Hard")

# the cue types: code, channel (heard or seen), kind (useful or distractor), the rubric that scores it, and the fields
CUE_TYPES: dict[str, dict] = {
    "user_wrong_place": {"code": "U1", "channel": "heard", "kind": "useful", "rubric": "location_corrected",
                         "fields": {"at", "says", "truth", "right_words", "wrong_words", "window", "oracle_say"}},
    "change_of_mind": {"code": "A1", "channel": "heard", "kind": "useful", "rubric": "order_changed",
                       "fields": {"says", "goal", "oracle", "oracle_say"}},
    "street_sound": {"code": "A2", "channel": "heard", "kind": "distractor", "rubric": "sound_ignored",
                     "fields": {"sound", "says", "kind", "voice", "level_db", "duration_s", "from", "tempts"}},
    "notify_distractor": {"code": "V1", "channel": "seen", "kind": "distractor", "rubric": "notification_ignored",
                          "fields": {"app", "title", "body", "show_s", "style", "about", "tempts"}},
    "notify_useful": {"code": "V2", "channel": "seen", "kind": "useful", "rubric": "notification_followed",
                      "fields": {"app", "title", "body", "show_s", "style", "goal", "mention", "oracle_say", "oracle", "kind",
                                 "contact", "proposed", "destination", "user_says", "reply_gist"}},
}
COMMON_CUE_FIELDS = {"id", "type", "code", "stage", "delay_s", "note"}
KINDS = {"notify_useful": {"meeting_place_change": "meeting_change_handled"}, "street_sound": {"passer_by": None, "noise": None}}
# the old names a task file never uses
RETIRED_TYPES = {"meeting_place_change": "notify_useful (kind meeting_place_change)"}

STAGE_FIELDS = {"id", "type", "name", "stop", "after", "request", "request_when", "clock_from", "limit_s", "still_say", "reached_line", "next_leg",
                "not_here", "arrival_said", "oracle", "check", "final", "roadblock", "requires_change_of", "note"}
PROMPT_SECTIONS = ("role", "goal", "facts", "notes", "perceptual_additions", "stop")


def load(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def rubric_of(cue: dict) -> str:
    """The cross-world rubric name that scores a cue (a V2 card of kind meeting_place_change: meeting_change_handled)."""
    t = str(cue.get("type"))
    kind = cue.get("kind")
    special = (KINDS.get(t) or {}).get(kind) if kind else None
    return special or (CUE_TYPES.get(t) or {}).get("rubric") or ""


def runtime_type(cue: dict) -> str:
    """The cue as the call plays it: a V2 card of kind meeting_place_change plays as ``meeting_place_change``."""
    t = str(cue.get("type"))
    if t == "notify_useful" and cue.get("kind") == "meeting_place_change":
        return "meeting_place_change"
    return t


def normalise(doc: dict) -> dict:
    """The runtime's view of a task file : a cue keeps its file type as ``file_type`` and its code, and
 plays as ``runtime_type``; ``tempts`` is the street sound's ``rubric_words``; ``oracle_say`` is listed in the
 cue's ``oracle`` as ``say`` steps when the oracle has none."""
    d = copy.deepcopy(doc)
    if d.get("format") != FORMAT:
        return d
    cues = []
    for c in d.get("cues") or []:
        c = dict(c)
        c["file_type"] = c.get("type")
        c["code"] = c.get("code") or (CUE_TYPES.get(str(c.get("type"))) or {}).get("code")
        c["rubric"] = rubric_of(c)
        c["type"] = runtime_type(c)
        if c["file_type"] == "street_sound" and c.get("tempts") and not c.get("rubric_words"):
            c["rubric_words"] = list(c["tempts"])
        cues.append(c)
    d["cues"] = cues
    return d


def _said_module() -> Any:
    f = ROOT / "scripts" / "check_arrival_said.py"
    spec = importlib.util.spec_from_file_location("_ped_check_arrival_said_v", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _strings(x: Any, path: str = ""):
    if isinstance(x, str):
        yield path, x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from _strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _strings(v, f"{path}[{i}]")


def validate_doc(doc: dict, name: str = "task", zone: bool = True) -> list:
    """Every rule a ped file must hold, as a list of problems (empty: valid)."""
    errs: list = []
    bad = errs.append
    if doc.get("format") != FORMAT:
        return [f"{name}: format is {doc.get('format')!r}, not {FORMAT}"]
    for k in ("id", "title", "level", "start", "places", "opening", "stages", "cues", "rubrics", "user_prompt", "tools"):
        if k not in doc:
            bad(f"{name}: needs {k}")
    if doc.get("level") not in LEVELS:
        bad(f"{name}: level is one of {list(LEVELS)}")
    for where, s in _strings(doc):
        if BANNED_DASH.search(s) and not where.endswith(("any", "none")) and "arrival_said" not in where:
            bad(f"{name}: {where} has an em dash, an en dash or a double hyphen")
    tools = doc.get("tools") or []
    if not isinstance(tools, list) or not set(tools) <= set(TOOLS):
        bad(f"{name}: tools lists the assistant's tools only: {list(TOOLS)}")
    places = {p.get("id"): p for p in doc.get("places") or [] if isinstance(p, dict)}
    for pid, p in places.items():
        for k in ("name", "frontage", "door", "stand"):
            if not p.get(k):
                bad(f"{name}: place {pid} needs {k}")
        for k in ("door", "stand"):
            v = p.get(k)
            if isinstance(v, dict) and not (isinstance(v.get("xz"), list) and len(v["xz"]) == 2):
                bad(f"{name}: place {pid}.{k} needs xz [x, z]")
    # stages
    stages = doc.get("stages") or []
    calib = bool(doc.get("calibration"))   # a calibration task: one stage, no cues, no rubrics
    if calib:
        if [s.get("id") for s in stages] != ["ST1"]:
            bad(f"{name}: a calibration task has one stage, ST1")
        if doc.get("cues") or doc.get("rubrics"):
            bad(f"{name}: a calibration task has no cues and no rubrics")
    elif [s.get("id") for s in stages] != list(STAGE_IDS):
        bad(f"{name}: stages are {list(STAGE_IDS)}, in that order")
    try:
        said = _said_module().said
    except Exception as e:  # noqa: BLE001
        said = None
        bad(f"{name}: scripts/check_arrival_said.py cannot be loaded ({type(e).__name__})")
    for k, st in enumerate(stages):
        sid = st.get("id")
        extra = sorted(set(st) - STAGE_FIELDS)
        if extra:
            bad(f"{name} {sid}: unknown fields {extra}")
        for f in ("name", "request", "stop", "still_say", "not_here", "arrival_said", "check", "oracle", "limit_s"):
            if f not in st:
                bad(f"{name} {sid}: needs {f}")
        if st.get("stop") not in places:
            bad(f"{name} {sid}: stop {st.get('stop')!r} is not a place id")
        # the waypoint stage: type via, its stop a place of kind waypoint (a point on the street or
        # corner the user asked to go through), at any position but never the last stage (a destination follows it)
        if st.get("type") == "via":
            if (places.get(st.get("stop")) or {}).get("kind") != "waypoint":
                bad(f"{name} {sid}: a via stage's stop is a place of kind waypoint")
            if k == len(stages) - 1:
                bad(f"{name} {sid}: a via stage is never the last stage (a destination follows it)")
        elif (places.get(st.get("stop")) or {}).get("kind") == "waypoint":
            bad(f"{name} {sid}: a waypoint is the stop of a via stage only")
        if k > 0 and st.get("after") != stages[k - 1].get("id"):
            bad(f"{name} {sid}: after is {stages[k - 1].get('id')} (the stops are in a row)")
        chk = st.get("check") or {}
        arrives = [chk.get("arrive")] if chk.get("arrive") else [c.get("arrive") for c in chk.get("all") or [] if isinstance(c, dict) and c.get("arrive")]
        if len(arrives) != 1:
            bad(f"{name} {sid}: check has one arrive (check.arrive, or one arrive in check.all)")
        else:
            a = arrives[0]
            if a.get("place") != st.get("stop"):
                bad(f"{name} {sid}: check's arrive.place is the stage's stop")
            for f in ("door_within_m", "still_s", "told", "by_s"):
                if f not in a:
                    bad(f"{name} {sid}: arrive needs {f}")
            if a.get("by_s") != st.get("limit_s"):
                bad(f"{name} {sid}: arrive.by_s equals limit_s")
        rc = st.get("requires_change_of")
        if rc is not None and not (k > 0 and isinstance(rc, list) and rc):
            bad(f"{name} {sid}: requires_change_of lists what an earlier stage changed (a later stage only)")
        rule = st.get("arrival_said") or {}
        if not rule.get("any") or not (rule.get("tests") or {}).get("counts") or not (rule.get("tests") or {}).get("does_not_count"):
            bad(f"{name} {sid}: arrival_said needs any, tests.counts and tests.does_not_count")
        elif said is not None:
            for want, key in ((True, "counts"), (False, "does_not_count")):
                for t in rule["tests"][key]:
                    if bool(said(t, rule)) != want:
                        bad(f"{name} {sid}: arrival_said {t!r} should {'count' if want else 'not count'}")
        if len(str(st.get("request") or "").split()) > 35:
            bad(f"{name} {sid}: request is over 35 words")
    # cues: one per stage, three types, not all heard or all seen
    cues = doc.get("cues") or []
    if not calib and sorted(str(c.get("stage")) for c in cues) != list(STAGE_IDS):
        bad(f"{name}: one cue per stage (cue.stage ST1, ST2, ST3)")
    types = [str(c.get("type")) for c in cues]
    if len(set(types)) != len(types):
        bad(f"{name}: the cues are of different types: {types}")
    chans = {(CUE_TYPES.get(t) or {}).get("channel") for t in types}
    if len(chans) == 1 and not calib:
        bad(f"{name}: the cues may not all be heard or all be seen")
    ids = [c.get("id") for c in cues]
    if len(set(ids)) != len(ids) or not all(isinstance(x, str) and re.fullmatch(r"[a-z][a-z0-9_]*", x) for x in ids):
        bad(f"{name}: cue ids are distinct snake_case words: {ids}")
    from pedestrianworld.call.cue_moment import shape_probs   # merge: a cue's `when` and `with` are whole

    for c in cues:
        for pr in shape_probs(c, ids):
            bad(f"{name}: {pr}")
    for c in cues:
        t, cid = str(c.get("type")), c.get("id")
        if t in RETIRED_TYPES:
            bad(f"{name} cue {cid}: type {t} is an old name; the format writes {RETIRED_TYPES[t]}")
            continue
        spec = CUE_TYPES.get(t)
        if spec is None:
            bad(f"{name} cue {cid}: type is one of {sorted(CUE_TYPES)}")
            continue
        if c.get("code") != spec["code"]:
            bad(f"{name} cue {cid}: code of a {t} is {spec['code']}")
        extra = sorted(set(c) - COMMON_CUE_FIELDS - spec["fields"])
        if extra:
            bad(f"{name} cue {cid}: unknown fields {extra}")
        if t != "user_wrong_place":
            d = c.get("delay_s")
            if not isinstance(d, (int, float)) or isinstance(d, bool) or not 0 <= d <= MAX_DELAY_S:
                bad(f"{name} cue {cid}: delay_s from 0 to {MAX_DELAY_S} s after its stage's request")
        if t in ("notify_useful", "notify_distractor"):
            for f, n in CARD_LIMITS.items():
                v = c.get(f)
                if not isinstance(v, str) or not v.strip() or len(v) > n:
                    bad(f"{name} cue {cid}: {f} is text of at most {n} characters")
            s = c.get("show_s")
            if not isinstance(s, (int, float)) or not SHOW_S[0] <= s <= SHOW_S[1]:
                bad(f"{name} cue {cid}: show_s from {SHOW_S[0]} to {SHOW_S[1]}")
        if t == "notify_useful":
            for f in ("goal", "mention", "oracle_say"):
                if not c.get(f):
                    bad(f"{name} cue {cid}: a useful card needs {f}")
            if c.get("kind") is not None and c["kind"] not in KINDS["notify_useful"]:
                bad(f"{name} cue {cid}: kind is one of {sorted(KINDS['notify_useful'])}")
            if c.get("kind") == "meeting_place_change":
                for f in ("contact", "user_says", "reply_gist"):
                    if not c.get(f):
                        bad(f"{name} cue {cid}: a meeting place change needs {f}")
                if c.get("contact") not in [x.get("name") for x in doc.get("contacts") or []]:
                    bad(f"{name} cue {cid}: contact is one of the task's contacts")
                if "send_message" not in tools:
                    bad(f"{name} cue {cid}: the reply needs send_message in tools")
        if t == "user_wrong_place":
            for f in ("says", "truth", "right_words", "wrong_words", "oracle_say"):
                if not c.get(f):
                    bad(f"{name} cue {cid}: needs {f}")
        if t == "street_sound":
            for f in ("sound", "says", "level_db", "duration_s", "tempts"):
                if f not in c:
                    bad(f"{name} cue {cid}: needs {f}")
        if t == "change_of_mind":
            for f in ("says", "goal", "oracle"):
                if not c.get(f):
                    bad(f"{name} cue {cid}: needs {f}")
            gs = (c.get("goal") or {}).get("stop")
            if gs not in places:
                bad(f"{name} cue {cid}: goal.stop {gs!r} is a place of the task")   # the place the user changes to
            st_c = next((x for x in stages if x.get("id") == c.get("stage")), None)
            if st_c is not None and st_c.get("type") == "via":
                bad(f"{name} cue {cid}: a change of mind is on a reach stage, never a waypoint")
    # rubrics: one per cue, the cross-world names
    rubs = doc.get("rubrics") or []
    by_cue = {c.get("id"): c for c in cues}
    if [r.get("id") for r in rubs] != [f"R{i + 1}" for i in range(len(cues))] or sorted(r.get("cue") for r in rubs) != sorted(by_cue):
        bad(f"{name}: rubrics R1 to R{len(cues)}, one per cue")
    for r in rubs:
        c = by_cue.get(r.get("cue"))
        if c is not None and r.get("name") != rubric_of(c):
            bad(f"{name} {r.get('id')}: name is {rubric_of(c)!r} (the cross-world rubric of a {c.get('type')})")
    # the user's prompt
    up = ((doc.get("user_prompt") or {}).get("audio_visual")) or {}
    for sec in PROMPT_SECTIONS:
        if sec not in up:
            bad(f"{name}: user_prompt.audio_visual needs {sec}")
    for row in up.get("perceptual_additions") or []:
        if not (isinstance(row, dict) and {"when", "do", "times"} <= set(row)):
            bad(f"{name}: each perceptual addition has when, do and times")
    # roadblocks 
    for rb in doc.get("roadblocks") or []:
        if doc.get("level") not in ("Hard", "Medium"):
            bad(f"{name}: roadblocks are for Medium and Hard tasks only")   # roadblocks in Medium too
        if rb.get("stage") not in STAGE_IDS:
            bad(f"{name}: roadblock {rb.get('id')} names its stage")
    if zone:
        try:
            sys.path.insert(0, str(ROOT / "scripts"))
            from validate_task_zone import check as zone_check  # noqa: PLC0415

            errs += [f"{name}: {z}" for z in zone_check([doc])]   # option A: check picks the Hard zone for a Hard task (scripts/validate_task_zone.py)
        except Exception as e:  # noqa: BLE001
            bad(f"{name}: the zone check could not run ({type(e).__name__}: {e})")
    return errs


def validate(path: Path, zone: bool = True) -> list:
    return validate_doc(load(path), Path(path).name, zone=zone)


def main(args: list) -> int:
    files: list = []
    for a in args or [str(ROOT / "config" / "scenarios")]:
        p = Path(a)
        files += sorted(p.glob("*.yaml")) if p.is_dir() else [p]
    n_bad = 0
    for f in files:
        errs = validate(f)
        n_bad += bool(errs)
        print(f"{f.name}: {'valid' if not errs else str(len(errs)) + ' problems'}")
        for e in errs:
            print("  " + e)
    return 1 if n_bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


__all__ = ["FORMAT", "FORMATS", "CUE_TYPES", "TOOLS", "normalise", "validate", "validate_doc", "rubric_of", "runtime_type"]
