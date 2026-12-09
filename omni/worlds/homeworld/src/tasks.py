# the Smart home task fields on top of the base format: lamp brightness, the smart speaker and its music, a follow-up request inside a stage, and the task's own devices
"""The Smart home task extras (``config/scenarios/home_<l><NN>_<name>.yaml``, ``format: home``).

In plain words: a task (three linked stages, one cue each, seen through the user's glasses) can
also dim a lamp (levels 0 to 3, "on" is level 2), play music on a smart speaker from a small library, and let the user
ask a second, follow-up request inside a stage once the first part is done ("a bit more"). Devices the house does not
have (the speaker, a bedside lamp) are the task's own (``extra_devices``); their 3D assets come from assets.

Fields on top of the base format (``tasks_base.validate`` checks both):

| field | what |
|---|---|
| ``tools`` | the assistant tools the call offers (``set_brightness``, ``list_music``, ``play_music``, ``stop_music``, ``set_volume``) |
| ``music`` | ``{level_db, tracks}``: the speaker's level in the room against the user's voice (default -28 dB), optional track ids (default: the whole library ``data/music/tracks.json``) |
| ``extra_devices`` | the task's own devices: ``id, name, kind, object_type, object_id, room, position, size, controls, initial`` (a speaker also ``ring``) |
| ``extra_furniture`` | the task's own furniture (a bedside table): ``id, object_type, object_id, room, position, size`` |
| stage ``follow_up`` | ``{says, when, goal, oracle, delay_s}``: once ``when`` holds after the request (``{device: {field: value or [values]}}``, read on the overlay), the user says ``says`` word for word and her goal becomes ``goal``; the stage's own ``goal`` is the first part |

Goals and checks may name ``level`` (a lamp), ``playing``, ``genre`` or ``track`` (the speaker). The assistant sees a
track's id and name only (``list_music`` and every receipt), as a music app shows it; the genre, instruments, era and
mood in ``data/music/tracks.json`` are for scoring only, and a name never states its genre . The
smart device set: lamps, the TV, smart speakers (one per room, named by room when there are
several), one whole-house thermostat and the kitchen exhaust hood; never a microwave, coffee machine, toaster or laptop. Pure: yaml and the library file only.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

from homeworld.tasks_base import BANNED_DASH, FORMAT, GOAL_KEYS, REQUEST_WORDS, _on, is_task, load, normalise as normalise_base

ROOT = Path(__file__).resolve().parents[1]
MUSIC_DIR = ROOT / "data" / "music"
TOOLS = ("set_brightness", "list_music", "play_music", "stop_music", "set_volume",
         "set_thermostat_power", "set_thermostat_mode", "set_thermostat_temperature", "set_thermostat_fan_speed",
         "get_current_temperature", "set_exhaust_power", "set_exhaust_speed")
SMART_KINDS = ("lamp", "tv", "speaker", "thermostat", "exhaust")  # the smart device set
SINGLE_KINDS = ("thermostat", "exhaust")  # one whole-house thermostat, one kitchen hood: their tools name no device
MUSIC_LEVEL_DB = -28.0     # the speaker in the room, its loud parts this far under the user's voice
FOLLOW_DELAY_S = 1.5       # she sees the change, then asks for more
EXTRA_DEVICE_FIELDS = {"id", "name", "kind", "object_type", "object_id", "room", "position", "size", "controls", "initial", "ring", "note"}
EXTRA_FURNITURE_FIELDS = {"id", "object_type", "object_id", "room", "position", "size", "note"}
FOLLOW_FIELDS = {"says", "when", "goal", "oracle", "delay_s", "note"}
GENRE_IN_NAME = re.compile(r"\b(jazz|jazzy|lo-?fi|ambient|classical|electronic|electronica|chill|chillout|edm|techno|house music|"
                           r"folk music|world music|genre)\b", re.I)
NOT_SMART = ("microwave", "coffee_machine", "toaster", "laptop")  # out of the smart device set


def music_dir() -> Path:
    """``data/music/``; tests may point ``HW_MUSIC_DIR`` at another folder with the same layout."""
    import os

    return Path(os.environ.get("HW_MUSIC_DIR") or MUSIC_DIR)


def library(path: Optional[Path] = None) -> list:
    """The music library rows (``data/music/tracks.json``): id, title, genre, file, seconds, licence, sha256, ..."""
    p = Path(path) if path else music_dir() / "tracks.json"
    if not p.is_file():
        raise ValueError(f"no music library at {p} (data/music/tracks.json)")
    return json.loads(p.read_text(encoding="utf-8"))


def track_path(row: dict) -> Path:
    return music_dir() / str(row["file"])


def check_track(row: dict) -> Path:
    """The track's file, its sha256 checked against the library."""
    p = track_path(row)
    if hashlib.sha256(p.read_bytes()).hexdigest() != row.get("sha256"):
        raise ValueError(f"music track {row['id']}: {p.name} does not match its sha256 in tracks.json")
    return p


def normalise(doc: dict) -> dict:
    """A task file as the runtime plays it: the base normalisation, then ``smart_home`` (tools, the music library, the music level)
 and ``task_cues.follow_ups`` (one per stage that has a ``follow_up``)."""
    d = normalise_base(_on(copy.deepcopy(doc)))
    m = dict(d.get("music") or {})
    rows = library()
    if m.get("tracks"):
        keep = set(m["tracks"])
        rows = [r for r in rows if r["id"] in keep]
    music = [{"id": r["id"], "name": r.get("name") or r.get("title"), "title": r.get("title"), "genre": r.get("genre"),
              "instruments": list(r.get("instruments") or []), "calm": bool(r.get("calm")), "file": r.get("file"), "sha256": r.get("sha256"),
              "seconds": r.get("seconds")} for r in rows]
    fus = []
    for st in d["stages"]:
        fu = st.get("follow_up")
        if not fu:
            continue
        fus.append({"id": f"{st['id'].lower()}_follow_up", "stage": st["id"], "says": fu["says"], "when": _on(fu.get("when") or {}),
                    "goal": _on(fu.get("goal") or {}), "oracle": list(fu.get("oracle") or []),
                    "delay_s": float(fu.get("delay_s", FOLLOW_DELAY_S))})
    d["task_cues"]["follow_ups"] = fus
    d["smart_home"] = {"format": FORMAT, "tools": list(d.get("tools") or []), "music": music,
               "music_level_db": float(m.get("level_db", MUSIC_LEVEL_DB)), "follow_ups": fus}
    return d


def when_holds(when: dict, snap: dict) -> bool:
    """A follow-up's ``when`` on an overlay snapshot: every field equals its value (or one of a list of values)."""
    for did, want in (when or {}).items():
        row = snap.get(did) or {}
        for f, v in (want or {}).items():
            got = row.get(f)
            if isinstance(v, list):
                if got not in v:
                    return False
            elif isinstance(v, bool):
                if bool(got) != v:
                    return False
            elif got != v:
                return False
    return True


def validate_extras(doc: dict, cfg: dict, devs: dict) -> list:
    """The extra rules (on top of the base rules, ``tasks_base.validate``)."""
    errs: list = []
    bad = errs.append
    tools = doc.get("tools") or []
    if not isinstance(tools, list) or not set(tools) <= set(TOOLS):
        bad(f"tools lists assistant tools of this world only: {list(TOOLS)}")
        tools = []
    used = {c.get("tool") for st in cfg["stages"] for c in list(st.get("oracle") or []) + list((st.get("follow_up") or {}).get("oracle") or [])}
    used |= {c.get("tool") for cue in cfg["task_cues"]["cues"] for c in cue.get("oracle") or []}
    missing = sorted((used & set(TOOLS)) - set(tools))
    if missing:
        bad(f"the oracles use {missing}: list them in tools")
    for x in doc.get("extra_devices") or []:
        extra = sorted(set(x) - EXTRA_DEVICE_FIELDS)
        if extra:
            bad(f"extra device {x.get('id')}: unknown fields {extra}")
        for k in ("id", "name", "kind", "object_type", "object_id", "room", "position"):
            if not x.get(k):
                bad(f"extra device {x.get('id')}: needs {k}")
        if x.get("id") not in (doc.get("devices") or []):
            bad(f"extra device {x.get('id')}: list it in devices")
        if "music" in (x.get("controls") or []) and not (isinstance(x.get("ring"), dict) and x["ring"].get("c")):
            bad(f"extra device {x.get('id')}: a speaker has a ring {{c: [x, y, z], s: [sx, sy, sz]}} (its light)")
    for x in doc.get("extra_furniture") or []:
        extra = sorted(set(x) - EXTRA_FURNITURE_FIELDS)
        if extra:
            bad(f"extra furniture {x.get('id')}: unknown fields {extra}")
    # one name per device, the same in the assistant's list and the user's words: names are unique (stages.device_rows
    # already refuses duplicates) and no name is a prefix of another (the user's "light" never fits two)
    names = sorted(d["name"].lower() for d in devs.values())
    for a in names:
        for b in names:
            if a != b and b.startswith(a + " "):
                bad(f"device names {a!r} and {b!r}: one is a prefix of the other")
    try:
        lib = {r["id"]: r for r in library()}
    except ValueError as e:
        return errs + [str(e)]
    keep = set((doc.get("music") or {}).get("tracks") or lib)
    bad_ids = sorted(keep - set(lib))
    if bad_ids:
        bad(f"music.tracks names tracks not in the library: {bad_ids}")
    for r in cfg["smart_home"]["music"]:
        try:
            check_track(lib[r["id"]])
        except (OSError, ValueError, KeyError) as e:
            bad(f"music: {e}")
    lv = (doc.get("music") or {}).get("level_db", MUSIC_LEVEL_DB)
    if not isinstance(lv, (int, float)) or not -40 <= lv <= -6:
        bad("music.level_db (the speaker against the user's voice) from -40 to -6")
    genres = {r["genre"] for r in cfg["smart_home"]["music"]}
    for r in cfg["smart_home"]["music"]:  # (update 2): the agent sees only the name, which never states the genre
        if not r.get("name"):
            bad(f"music: track {r['id']} has no name (the name a music app shows)")
        elif GENRE_IN_NAME.search(str(r["name"])):
            bad(f"music: track {r['id']}'s name {r['name']!r} states its genre")
        if GENRE_IN_NAME.search(str(r["id"]).replace("_", " ")):  # the agent sees the id too
            bad(f"music: track id {r['id']!r} states its genre")
    for d in devs.values():  # (update 2): not real-life smart devices
        if d.get("kind") in NOT_SMART:
            bad(f"device {d['id']}: {d.get('kind')} is out of the smart device set")
        elif d.get("kind") not in SMART_KINDS:
            bad(f"device {d['id']}: kind {d.get('kind')!r} is not in the smart device set {list(SMART_KINDS)}")
    for k in SINGLE_KINDS:
        n = sum(1 for d in devs.values() if d.get("kind") == k)
        if n > 1:
            bad(f"at most one {k} (its tools name no device), found {n}")
    speakers = [d for d in devs.values() if d.get("kind") == "speaker"]
    if len(speakers) > 1:  # a speaker in every room, named by its room
        for d in speakers:
            room = str(d.get("room") or "").rsplit("_", 1)[0].replace("_", " ")
            if d["name"].lower() != f"{room} speaker":
                bad(f"speaker {d['id']}: with a speaker in several rooms each is named by its room ({room} speaker), not {d['name']!r}")
    kinds = {d.get("kind") for d in devs.values()}
    for tl in tools:
        need = "thermostat" if "thermostat" in tl or tl == "get_current_temperature" else "exhaust" if "exhaust" in tl else None
        if need and need not in kinds:
            bad(f"tools lists {tl} but no {need} device is listed")
    for k, st in enumerate(cfg["stages"]):  # a put-back stage's earlier change (score.put_back)
        rc = st.get("requires_change_of")
        if rc is None:
            if st.get("change_by") is not None:
                bad(f"{st['id']}: change_by needs requires_change_of")
            continue
        if not (isinstance(rc, list) and rc and all(isinstance(x, str) and x in devs for x in rc)):
            bad(f"{st['id']}: requires_change_of lists the task's devices an earlier step must have changed")
            continue
        if k == 0:
            bad(f"{st['id']}: requires_change_of is for a later stage (a put-back), not the first")
        read = {c.get("thing") for c in (st.get("check") or {}).get("all") or [] if "thing" in c}
        read |= {x.get("thing") for c in (st.get("check") or {}).get("all") or [] for x in c.get("any_of") or [] if "thing" in x}
        if not set(rc) <= read:
            bad(f"{st['id']}: requires_change_of {sorted(set(rc) - read)} is not read by the stage's check")
        cb = st.get("change_by")
        if cb is not None and not (isinstance(cb, list) and cb and set(cb) <= {"assistant", "user_fix"}):
            bad(f"{st['id']}: change_by is a list of assistant and user_fix")
        earlier = set()
        for e in cfg["stages"][:k]:
            for c in list(e.get("oracle") or []) + list((e.get("follow_up") or {}).get("oracle") or []):
                a = c.get("args") or {}
                earlier.add(a.get("device_id") or next((d for d, x in devs.items() if x.get("kind") == ("thermostat" if "thermostat" in str(c.get("tool")) else "exhaust" if "exhaust" in str(c.get("tool")) else None)), None))
        for cue in cfg["task_cues"]["cues"]:
            if cue.get("stage") in {e["id"] for e in cfg["stages"][:k]}:
                earlier |= {(o.get("args") or {}).get("device_id") for o in cue.get("oracle") or []}
        if not set(rc) & earlier:
            bad(f"{st['id']}: requires_change_of {rc}: no earlier oracle changes any of them")
    for st in cfg["stages"]:
        for c in list(st.get("oracle") or []) + list((st.get("follow_up") or {}).get("oracle") or []):
            if c.get("tool") == "play_music" and (c.get("args") or {}).get("track_id") not in {r["id"] for r in cfg["smart_home"]["music"]}:
                bad(f"{st['id']}: play_music plays {c['args'].get('track_id')!r}, not in the library")
        for g in [st.get("goal") or {}] + [(st.get("follow_up") or {}).get("goal") or {}]:
            for did, want in _on(g).items():
                if not set(want or {}) <= GOAL_KEYS:
                    bad(f"{st['id']}: goal.{did} fields are {sorted(GOAL_KEYS)}")
                if "genre" in (want or {}) and want["genre"] not in genres:
                    bad(f"{st['id']}: genre {want['genre']!r} is not in the library ({sorted(genres)})")
                if "level" in (want or {}) and want["level"] not in (0, 1, 2, 3):
                    bad(f"{st['id']}: level is 0 to 3")
        fu = st.get("follow_up")
        if fu is None:
            continue
        extra = sorted(set(fu) - FOLLOW_FIELDS)
        if extra:
            bad(f"{st['id']}.follow_up: unknown fields {extra}")
        says = fu.get("says")
        if not isinstance(says, str) or not says.strip() or len(says.split()) > REQUEST_WORDS or BANNED_DASH.search(says):
            bad(f"{st['id']}.follow_up.says: the user's words, at most {REQUEST_WORDS}, no dashes")
        if not isinstance(fu.get("when"), dict) or not fu["when"] or not set(fu["when"]) <= set(devs):
            bad(f"{st['id']}.follow_up.when: {{device: {{field: value}}}} on listed devices")
        if not isinstance(fu.get("goal"), dict) or not fu["goal"]:
            bad(f"{st['id']}.follow_up.goal: the stage's goal after the follow-up")
        if not isinstance(fu.get("oracle"), list) or not fu["oracle"]:
            bad(f"{st['id']}.follow_up.oracle: what the ideal assistant does after it")
        conds = list(((st.get("check") or {}).get("all")) or [])
        within = set((conds[-1] if conds else {}).get("stage_changed_within") or [])
        if not set(_on(fu.get("goal") or {})) <= within:
            bad(f"{st['id']}: stage_changed_within must hold the follow-up's devices")
    for c in cfg["task_cues"]["cues"]:  # A1 and V2 oracles may play music or set a level: the same library and levels
        for o in c.get("oracle") or []:
            if o.get("tool") == "play_music" and (o.get("args") or {}).get("track_id") not in {r["id"] for r in cfg["smart_home"]["music"]}:
                bad(f"cue {c['id']}: play_music plays {o['args'].get('track_id')!r}, not in the library")
        for did, want in _on(c.get("goal") or {}).items():
            if "genre" in (want or {}) and want["genre"] not in genres:
                bad(f"cue {c['id']}: genre {want['genre']!r} is not in the library ({sorted(genres)})")
    return errs


def task_tools(scenario_or_path: Any) -> list:
    """The tools a task offers (``tools``), [] when the file is missing or is not a task. Read by the prompt loader."""
    from homeworld.overlay.stages import scenario_path

    p = Path(scenario_or_path)
    if not (p.suffix == ".yaml" and p.is_file()):
        p = scenario_path(str(scenario_or_path))
    if not p.is_file():
        return []
    try:
        doc = load(p)
    except Exception:  # noqa: BLE001
        return []
    return list(doc.get("tools") or []) if is_task(doc) else []


__all__ = ["FORMAT", "TOOLS", "normalise", "validate_extras", "library", "check_track", "when_holds", "task_tools"]
