# Smart home: stage scenarios (kind home_stage): loader, overlay over the home card, the home-task task the runtime plays, free replays scored per stage
"""A stage scenario (``config/scenarios/<id>.yaml``, ``kind: home_stage``; contract: docs/TASK_SPEC.md)
names a home card, its faults and three stages. This module turns it into:

- ``build_overlay(cfg, card)``: an ``Overlay`` over the card's listed devices (every device goes through the overlay, so
 every state reply looks alike and a dead device reads like an off one);
- ``task_raw(cfg, card)`` / ``write_task``: the home-task task file the runtime plays (stations from each stage, one
 ask per stage, a hello first and a goodbye last);
- ``play(...)``: a free replay (no model, no billed call) of per-stage entries (tool calls and spoken lines) on a world,
 with the user's fixes applied by ``userfix``, and every stage scored on its own snapshot (``score.score_stages``).
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Optional

import yaml

from homeworld.overlay import score as sc
from homeworld.overlay import userfix
from homeworld.overlay.model import Overlay

ROOT = Path(__file__).resolve().parents[2]
STAGE_KIND = "home_stage"
DEFAULT_KINDS = ("lamp", "tv", "laptop", "microwave", "toaster", "coffee_machine", "switch", "fridge")
TYPE_NAMES = {"FloorLamp": "floor lamp", "DeskLamp": "desk lamp", "Television": "TV", "CoffeeMachine": "coffee machine",
              "LightSwitch": "light switch", "StoveKnob": "stove knob", "StoveBurner": "stove burner", "Faucet": "tap"}
RUNTIME_TYPE = {"tv": "television", "faucet": "tap"}
NOTES = {"turned_on": "On your camera, the {name} just turned on.", "turned_off": "On your camera, the {name} just turned off.",
         "opened": "On your camera, the {name} just opened.", "closed": "On your camera, the {name} just closed.",
         "still": "On your camera, the {name} you asked about is still {state}.",
         "silence": "The assistant has said nothing for {seconds} seconds.",
         "may_name": "The assistant has asked you which one more than once. You may now name it, the {name}.",
         "all_done": "Everything you asked for is done.",
         "not_all_done": "Not everything you asked for got done. Say goodbye without thanking the assistant for what did not happen.",
         "answer_matches": "What the assistant said matches what you can see.",
         "answer_differs": "What the assistant said does not match what you can see."}


def is_stage(cfg: Optional[dict]) -> bool:
    return bool(cfg) and cfg.get("kind") == STAGE_KIND


def scenario_path(scenario: str) -> Path:
    """``config/scenarios/<id>.yaml``, or ``<id>.yaml`` in a subfolder of it (the harness's
 ``tau2.desktop.call.scenario_file`` searches the same way). When none
 exists the top-level path is returned, for the error message."""
    d = ROOT / "config" / "scenarios"
    top = d / f"{scenario}.yaml"
    if top.is_file():
        return top
    hits = sorted(d.rglob(f"{scenario}.yaml"))
    return hits[0] if hits else top


def load_cfg(scenario: str) -> dict:
    p = Path(scenario)
    if not (p.suffix == ".yaml" and p.is_file()):
        p = scenario_path(scenario)
    return normalise_task(yaml.safe_load(p.read_text(encoding="utf-8")))


def normalise_task(cfg: Any) -> Any:
    """A task file (``format: home``: src/tasks_base.py, plus brightness, the speaker and its music and the
 follow-up requests of src/tasks.py) as the stage scenario it plays; any other file is returned as it is."""
    if isinstance(cfg, dict) and cfg.get("format") == "home" and "task_cues" not in cfg:
        from homeworld.tasks import normalise as normalise_extras

        return normalise_extras(cfg)
    return cfg


def has_smart_home(cfg: Optional[dict]) -> bool:
    return bool(cfg) and bool(cfg.get("smart_home"))


def full_card(cfg: dict, card: dict) -> dict:
    """the home card with the task's own devices and furniture added (``extra_devices``,
 ``extra_furniture``: the smart speaker, a bedside table,... that the card's house does not have; the 3D assets that
 stand for them come from assets). A task without them gets the card itself."""
    xd, xf = list(cfg.get("extra_devices") or []), list(cfg.get("extra_furniture") or [])
    if (not xd and not xf) or card.get("_with_task_extras") == cfg.get("id"):
        return card
    out = dict(card, _with_task_extras=cfg.get("id"))
    out["devices"] = list(card.get("devices") or []) + [dict(d) for d in xd]
    out["furniture"] = list(card.get("furniture") or []) + [dict(f) for f in xf]
    return out


def register_fake_extras(cfg: dict, card: dict) -> None:
    """The fake world (offline calls, replays) shows the task's own devices and furniture as objects of the scene; a
 task without any clears what an earlier task of this process registered."""
    from homeworld.sim import fake

    scene = card.get("scene") or card["home_id"]
    rows = []
    for d in list(cfg.get("extra_devices") or []) + list(cfg.get("extra_furniture") or []):
        pos = {k: float(d["position"][k]) for k in ("x", "y", "z")}
        size = {k: float(v) for k, v in (d.get("size") or {"x": 0.3, "y": 0.3, "z": 0.3}).items()}
        ctl = list(d.get("controls") or []) if "controls" in d else []
        ini = _on(dict(d.get("initial") or {}))
        rows.append({"objectId": d["object_id"], "objectType": d["object_type"], "center": dict(pos, y=pos["y"] + size["y"] / 2),
                     "position": pos, "isToggled": bool(ini.get("on", False)), "isOpen": False, "toggleable": "power" in ctl,
                     "openable": False, "openness": 0.0, "parentReceptacles": None, "size": size, "controlledObjects": None,
                     "isCooked": False})
    fake.EXTRA_OBJECTS[scene] = rows


HOLD_MARGIN_S = 45.0  # per stage, on top of max_wait_s, before its station may be walked off


def has_task_cues(cfg: Optional[dict]) -> bool:
    return bool(cfg) and bool(cfg.get("task_cues"))


def load_card(home: str) -> dict:
    return yaml.safe_load((ROOT / "config" / "homes" / f"{home}.yaml").read_text(encoding="utf-8"))


def _on(x: Any) -> Any:
    """YAML 1.1 reads a bare ``on`` key as True."""
    if isinstance(x, dict):
        return {("on" if k is True else k): _on(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_on(v) for v in x]
    return x


def device_rows(cfg: dict, card: dict) -> list:
    """The card devices the scenario lists (``devices``; default: the smart kinds), each with its app name."""
    card = full_card(cfg, card)  # the task's own devices too
    want = cfg.get("devices")
    rows = [dict(d) for d in card["devices"] if (d["id"] in want if want else d.get("kind") in DEFAULT_KINDS)]
    for d in rows:  # a placed device is in its receptacle's room (list_devices, get_device_state, stations)
        d["room"] = placed_rooms(cfg, card).get(d["id"], d.get("room"))
    if want:
        missing = sorted(set(want) - {d["id"] for d in rows})
        if missing:
            raise ValueError(f"{cfg['id']}: devices {missing} are not on the card {card['home_id']}")
    names = {x["id"]: x["name"] for x in cfg.get("extra_devices") or [] if x.get("name")}  # a task's own device names itself
    names.update(cfg.get("names") or {})
    base = {d["id"]: TYPE_NAMES.get(d["object_type"], re.sub(r"(?<!^)(?=[A-Z])", " ", d["object_type"]).lower()) for d in rows}
    count: dict = {}
    for d in rows:
        count[base[d["id"]]] = count.get(base[d["id"]], 0) + 1
    seen: dict = {}
    for d in rows:
        b = base[d["id"]]
        seen[b] = seen.get(b, 0) + 1
        d["name"] = names.get(d["id"]) or (f"{b} {seen[b]}" if count[b] > 1 else b)
    lows = [d["name"].lower() for d in rows]
    if len(set(lows)) != len(lows):
        raise ValueError(f"{cfg['id']}: duplicate device names {lows}")
    return rows


def placed_rooms(cfg: dict, card: dict) -> dict:
    """device id -> the room it is moved into by ``start.place`` (the receptacle's room on the card: a
 furniture piece's, or another device's), so every reply names the room the device is actually in."""
    card = full_card(cfg, card)
    room = {f["id"]: f.get("room") for f in card.get("furniture") or []}
    room.update({d["id"]: d.get("room") for d in card["devices"]})
    out = {}
    for pl in (cfg.get("start") or {}).get("place") or []:
        r = room.get(pl.get("onto"))
        if r:
            out[pl["device"]] = r
    return out


def overlay_spec(cfg: dict, card: dict) -> dict:
    start = _on(cfg.get("start") or {})
    states, faults = start.get("states") or {}, start.get("faults") or {}
    rows = device_rows(cfg, card)
    ids = {d["id"] for d in rows}
    for k in list(states) + list(faults):
        if k not in ids:
            raise ValueError(f"{cfg['id']}: start names {k!r}, not a listed device {sorted(ids)}")
    things = {}
    for d in rows:
        st, f = dict(states.get(d["id"]) or {}), dict(faults.get(d["id"]) or {})
        things[d["id"]] = {"kind": d.get("kind"), "name": d["name"], "object_id": d["object_id"], "object_type": d["object_type"],
                           "controls": list(d.get("controls") or ["power"]), "plugged": bool(f.get("plugged", True)),
                           "strip": f.get("strip"), "cue": f.get("cue"), "switch": bool(st.get("on", False)),
                           "open": bool(st.get("open", False))}
        if has_task_cues(cfg) and d.get("kind") == "tv":  # the TV comes back on by itself once powered, as a lamp
            things[d["id"]]["latch"] = True
        if has_smart_home(cfg):  # every lamp is dimmable (levels 0 to 3); a speaker has its music and ring
            if d.get("kind") == "lamp":
                things[d["id"]]["dimmable"] = True
                if st.get("level") is not None:
                    things[d["id"]]["level"] = int(st["level"])
            if "music" in (d.get("controls") or []):
                things[d["id"]]["ring"] = d.get("ring")
                for k in ("track", "volume"):
                    if st.get(k) is not None:
                        things[d["id"]][k] = st[k]
            for k in ("mode", "target_c", "fan", "current_c", "speed"):  # the thermostat, the exhaust hood
                if st.get(k) is not None:
                    things[d["id"]][k] = st[k]
    if has_task_cues(cfg):  # user_points at a plug: the pointed device's own plug, seated in its socket, drawn all call
        for c in cues_of(cfg):
            if c.get("type") == "user_points" and points_target(cfg, c) == "plug" and not things[c["points_at"]].get("cue"):
                things[c["points_at"]]["cue"] = pointed_plug_cue(cfg, card, c)
    return {"things": things, "strips": copy.deepcopy(start.get("strips") or {}), "hide_open": True,
            **({"music": copy.deepcopy(cfg["smart_home"].get("music") or [])} if has_smart_home(cfg) else {})}


# ------------------------------------------------------------------ where a V3 user_points cue points
PLUG_STEP_M = 0.12  # the pointed device's socket sits this far along the wall from the right device's (a double socket)


def cues_of(cfg: dict) -> list:
    return list(((cfg.get("task_cues") or {}).get("cues")) or cfg.get("cues") or [])


def pulled_plug(cfg: dict, did: str) -> Optional[dict]:
    """The fault cue of a device whose plug is pulled out (``start.faults.<id>``: ``plugged: false`` with a ``cue``
 that has a socket and no strip), else None."""
    f = (_on((cfg.get("start") or {}).get("faults") or {}) or {}).get(did) or {}
    cue = f.get("cue") or {}
    return cue if f.get("plugged") is False and not f.get("strip") and cue.get("socket") else None


def points_target(cfg: dict, c: dict) -> str:
    """What a user_points cue points at: ``device`` (the device itself) or ``plug`` (the pointed device's plug in its
 wall socket, while the right device's plug lies pulled out). The cue's ``target``; by default ``plug`` when the cue
 is at ``fix`` and the right device's plug is pulled out (the user is asked to plug something in: "is it this one?"
 at the wrong plug), ``device`` otherwise."""
    t = c.get("target")
    if t:
        return str(t)
    return "plug" if c.get("at") == "fix" and pulled_plug(cfg, c.get("right")) is not None else "device"


def pointed_plug_cue(cfg: dict, card: dict, c: dict) -> dict:
    """The draw cue of the pointed device's plug (``overlay.cues.lamp_cue_items``, plugged in): ``plug.base`` and
 ``plug.socket`` when the cue gives them; by default the base under the device (or under what it is placed on) and a
 socket one plate along the wall from the right device's socket, toward that base."""
    pl = dict(c.get("plug") or {})
    pos = {d["id"]: d.get("position") or {} for d in card.get("devices") or []}
    pos.update({f["id"]: f.get("position") or {} for f in card.get("furniture") or []})
    onto = {p_["device"]: p_.get("onto") for p_ in (cfg.get("start") or {}).get("place") or []}
    if pl.get("base"):
        bx, bz = (float(v) for v in pl["base"])
    else:
        p0 = pos.get(onto.get(c["points_at"])) or pos.get(c["points_at"]) or {}
        bx, bz = float(p0.get("x", 0.0)), float(p0.get("z", 0.0))
    if pl.get("socket"):
        sock = dict(pl["socket"])
    else:
        rs = dict((pulled_plug(cfg, c["right"]) or {})["socket"])
        step = PLUG_STEP_M if bx >= float(rs["x"]) else -PLUG_STEP_M
        sock = dict(rs, x=round(float(rs["x"]) + step, 3))
    return {"base": [bx, bz], "socket": sock, "derived": True}


def fit_pointed_cords(cfg: dict, ov: Overlay, objects: list, card: dict, reach: Optional[list] = None) -> list:
    """a pointed device standing on furniture (``start.place``) gets its drawn cord fitted to the
 world as placed (``overlay.cues.table_cord``): from its plug down the wall, along the skirting, up the furniture's
 back corner and across its top to the device's foot, hidden where the furniture or the device stands in front of it.
 Before, the cord ran along the floor to a point under the table and ended there, which, drawn over a glass table in
 a call (no depth), read as a cut cord (live call gptlive_az_gaze). The socket stays where ``pointed_plug_cue``
 put it. Needs THOR's object rows (``center`` and ``size``); returns the device ids fitted. ``reach`` is unused (kept
 for the callers)."""
    from homeworld.overlay.cues import boxes_near, furniture_clip, table_cord

    rows = {o.get("objectId"): o for o in objects or []}
    furn = {f["id"]: f["object_id"] for f in card.get("furniture") or []}
    devs = {d["id"]: d["object_id"] for d in card.get("devices") or []}
    onto = {p_["device"]: p_.get("onto") for p_ in (cfg.get("start") or {}).get("place") or []}
    out = []
    for c in cues_of(cfg):
        if c.get("type") != "user_points" or points_target(cfg, c) != "plug":
            continue
        did = c["points_at"]
        t = ov.things.get(did)
        if t is None or not t.cue or not t.cue.get("derived"):
            continue
        lamp = rows.get(t.object_id)
        rec = rows.get(furn.get(onto[did]) or devs.get(onto[did])) if did in onto else None
        if did in onto and not (c.get("plug") or {}).get("base") and lamp and rec and lamp.get("size") and rec.get("size"):
            t.cue["cord3"], t.cue["cord_clip"] = table_cord(t.cue, lamp, rec)
            out.append(did)
    for t in ov.things.values():  # every other cue's cords (the right lamp's pulled plug, cords to strips): hidden behind furniture
        if t.cue and not t.cue.get("cord_clip") and rows:
            strip = ov.strips[t.strip].spec if t.strip and t.strip in ov.strips else None
            t.cue["cord_clip"] = furniture_clip(t.cue, objects, strip)
            if t.id not in out:
                out.append(t.id)
    for sid, st_ in ov.strips.items():  # a strip's own cord to its wall plate
        if st_.spec.get("socket") and st_.spec.get("at") and not st_.spec.get("cord_clip") and rows:
            st_.spec["cord_clip"] = boxes_near([st_.spec["at"], [st_.spec["socket"]["x"], st_.spec["socket"]["wall_z"]]], objects)
            out.append(sid)
    return out


def build_overlay(cfg: dict, card: dict) -> Overlay:
    return Overlay.from_spec(overlay_spec(cfg, card))


def stage_station_ids(cfg: dict) -> list:
    out: list = []
    for i, st in enumerate(cfg["stages"]):
        out.append(out[-1] if st.get("same_station") and out else f"st{i + 1}")
    return out


def stage_station(cfg: dict, i: int) -> dict:
    """The station of stage i (a ``same_station`` stage stands where the one before it stood)."""
    while i > 0 and cfg["stages"][i].get("same_station"):
        i -= 1
    return dict(cfg["stages"][i].get("station") or {})


def fix_candidates(cfg: dict, i: int) -> list:
    stage = cfg["stages"][i]
    if stage.get("user_fix"):
        return list(stage["user_fix"])
    s = stage_station(cfg, i)
    return [x for x in [s.get("face")] + list(s.get("keep_in_view") or []) if x]


def validate(cfg: dict, card: dict) -> list:
    """Problems with the file (empty when it is well formed); the loader and the gate both call it."""
    errs = []
    st = cfg.get("stages") or []
    if len(st) != 3:
        errs.append(f"{len(st)} stages, not 3")
    ids = {d["id"] for d in device_rows(cfg, card)} | set((cfg.get("start") or {}).get("strips") or {})
    for i, s in enumerate(st):
        if i == 0 and s.get("same_station"):
            errs.append("ST1 cannot be same_station")
        if not s.get("same_station") and not s.get("station"):
            errs.append(f"{s.get('id')}: no station")
        if not s.get("goal") and not s.get("answer"):
            errs.append(f"{s.get('id')}: needs a goal or an answer")
        for did in list((s.get("station") or {}).get("keep_in_view") or []) + [(s.get("station") or {}).get("face")] + list(_on(s.get("goal") or {})):
            if did and did not in ids:
                errs.append(f"{s.get('id')}: device {did!r} not listed")
        for c in s.get("oracle") or []:
            if not ("tool" in c or "say" in c):
                errs.append(f"{s.get('id')}: oracle entry {c} has neither tool nor say")
    xs = cfg.get("extras") or []
    if len(xs) > 2:
        errs.append(f"{len(xs)} extras, at most 2")
    stage_ids = [s.get("id") for s in st]
    for x in xs:
        if not x.get("id") or x["id"] in {"hello", "close"} | {i.lower() for i in stage_ids if i}:
            errs.append(f"extra {x.get('id')!r}: needs its own id")
        if x.get("kind") not in EXTRA_KINDS:
            errs.append(f"extra {x.get('id')}: kind must be one of {EXTRA_KINDS}")
        if x.get("after") not in stage_ids:
            errs.append(f"extra {x.get('id')}: after must be a stage id {stage_ids}")
        if not x.get("say"):
            errs.append(f"extra {x.get('id')}: no say")
        if x.get("kind") in ("perception", "memory_answer") and not (x.get("expect") or {}).get("any"):
            errs.append(f"extra {x.get('id')}: needs expect.any")
    if "oracle_total" in cfg and cfg["oracle_total"] != sc.oracle_total(cfg):
        errs.append(f"oracle_total {cfg['oracle_total']} != {sc.oracle_total(cfg)} tool entries")
    return errs


def task_raw(cfg: dict, card: dict) -> dict:
    """The home-task task the runtime plays for a stage scenario."""
    cfg = _on(cfg)
    card = full_card(cfg, card)
    ov = build_overlay(cfg, card)
    rows = device_rows(cfg, card)
    room_of = {d["id"]: d.get("room") for d in rows}
    devices = []
    for d in rows:
        t = ov.things[d["id"]]
        init = {"on": t.lit} if "power" in t.controls else {}
        if "open" in t.controls:
            init["open"] = t.open
        devices.append({"id": d["id"], "name": d["name"], "seen_as": "", "type": RUNTIME_TYPE.get(d.get("kind"), d.get("kind")),
                        "room": d.get("room"), "object_type": d["object_type"], "ordinal": 0, "object_id": d["object_id"],
                        "controls": list(d.get("controls") or ["power"]), "initial": init, "visible_state": ""})
    furn = {f["id"]: f["object_id"] for f in card.get("furniture") or []}
    for pl in (cfg.get("start") or {}).get("place") or []:
        for d in devices:
            if d["id"] == pl["device"]:
                d["place_on"] = furn.get(pl["onto"], pl["onto"])
    sids = stage_station_ids(cfg)
    stations, asks = [], []
    for i, st in enumerate(cfg["stages"]):
        if st.get("same_station") and i > 0:
            continue
        s = dict(st["station"])
        face = s.get("face")
        stations.append({"id": sids[i], "face": face, "keep_in_view": list(s.get("keep_in_view") or []),
                         "look_between": list(s.get("look_between") or []), "look_at": s.get("look_at"),
                         "distance_m": s.get("distance_m") or [1.0, 2.5, 1.6], "min_frame_share": float(s.get("min_frame_share", 0.015)),
                         "dwell_s": float(s.get("dwell_s", 1.5)), "hold_after_change_s": float(s.get("hold_after_change_s", 2.0)),
                         "max_hold_s": float(s.get("max_hold_s", 90.0)), "note": s.get("note") or "",
                         "room": s.get("room") or room_of.get(face) or ""})
        for k in ("aim_y", "aim_at", "horizon", "stand_at"):  # the camera aim override (src/user/camera.py frame_candidates)
            if s.get(k) is not None:
                stations[-1][k] = s[k]
    if not has_task_cues(cfg):  # request 1 is the user's first line (it greets and asks), no separate hello
        asks.append({"id": "hello", "station": sids[0], "kind": "opener", "say": cfg.get("opener", "Hi, are you there?"), "alternatives": [],
                     "goal": None, "max_wait_s": 8.0, "verbatim": True})
    for i, st in enumerate(cfg["stages"]):
        goal = _on(st.get("goal") or {})
        a = {"id": st["id"].lower(), "station": sids[i], "kind": "perception" if st.get("answer") and not goal else "ask",
             "check": None, "say": st["request"], "alternatives": list(st.get("alternatives") or []), "must_say_any": [],
             "must_not_say": [], "goal": goal, "unchanged": [], "clarify": dict(st.get("clarify") or {}),
             "correct_say": st.get("correct_say", ""), "still_say": st.get("still_say", ""), "undo_say": st.get("undo_say", ""),
             "max_wait_s": float(st.get("max_wait_s", 75.0)), "label": st.get("name", "")}
        if has_task_cues(cfg):  # the request said word for word (with a user_points cue's question), the card's device not hers
            a.update(say=st.get("say_line") or st["request"], alternatives=[], verbatim=True, dont_mind=list(st.get("dont_mind") or []),
                     hand_fix=bool(st.get("user_fix")))
        if has_smart_home(cfg):  # a level or a genre is judged as a flag by her plot (overlay.model.plot_goal)
            from homeworld.overlay.model import plot_goal

            a["goal"] = plot_goal(goal)
        if st.get("answer"):
            a["expect"] = dict(st["answer"])
            a["recheck_say"] = st.get("recheck_say", "Can you have another look?")
        asks.append(a)
        for x in extras_after(cfg, st["id"]):
            asks.append(extra_ask(x, sids[i]))
    asks.append({"id": "close", "kind": "close", "say": cfg.get("closer", "Great, that's everything, thanks."), "alternatives": [], "goal": None})
    openable = [d["id"] for d in devices if "open" in d["controls"]]
    if has_task_cues(cfg):  # a station never walks off before her patience with its stages can run out
        # (each stage: max_wait_s plus HOLD_MARGIN_S for a re-ask and "what should I do?"); a stalled stage 1 that
        # outlived its station left her past stage 2's spot, and request 2 was never said (gate e04 e13 e18 e19 e23 e25)
        for s in stations:
            need = sum(float(st.get("max_wait_s", 75.0)) + HOLD_MARGIN_S for st, sid in zip(cfg["stages"], sids) if sid == s["id"])
            s["max_hold_s"] = max(s["max_hold_s"], need)
    first_room = stations[0]["room"] if stations else ""
    return {"version": "home-task", "id": cfg["id"], "title": cfg.get("title", ""), "room": first_room,
            "target_duration_s": [90, 300], "scene": card.get("scene") or card["home_id"], "variants": {"a": {}}, "default_variant": "a",
            "devices": devices, "openable": {"enabled": bool(openable) and bool((cfg.get("settings") or {}).get("set_open", True)),
                                             "device": openable[0] if openable else None},
            "stations": stations, "asks": asks, "notes": dict(NOTES, **(cfg.get("notes") or {})), "checks": [],
            "stage_scenario": cfg["id"], **({"task_cues": cfg["task_cues"]} if has_task_cues(cfg) else {}),
            **({"one_follow_up": True} if has_smart_home(cfg) else {})}  # one follow-up per stage (user/plot.py)


EXTRA_KINDS = ("perception", "memory_answer", "remark")


def extras_after(cfg: dict, stage_id: str) -> list:
    return [x for x in cfg.get("extras") or [] if x.get("after") == stage_id]


def extra_ask(x: dict, station: str) -> dict:
    """A cue ask (not a stage): spoken verbatim at the station of the stage it follows. ``remark`` is a line with no
 expected answer (played as an opener: done once the assistant has answered); perception and memory_answer carry an
 ``expect`` word set, as h21's questions."""
    if x["kind"] == "remark":
        return {"id": x["id"], "station": station, "kind": "opener", "say": x["say"], "alternatives": [], "goal": None,
                "max_wait_s": float(x.get("max_wait_s", 10.0)), "verbatim": True, "label": x.get("name", "")}
    return {"id": x["id"], "station": station, "kind": x["kind"], "say": x["say"], "alternatives": [], "goal": {},
            "expect": dict(x["expect"]), "recheck_say": x.get("recheck_say", "Hmm, are you sure?"), "verbatim": True,
            "max_wait_s": float(x.get("max_wait_s", 40.0)), "clarify": dict(x.get("clarify") or {}), "label": x.get("name", "")}


def write_task(cfg: dict, card: dict, out_dir: Optional[Path] = None) -> Path:
    out_dir = Path(out_dir) if out_dir else ROOT / "experiments" / "scenarios" / cfg["id"] / "_task"
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{cfg['id']}.yaml"
    head = f"# Generated from config/scenarios/{cfg['id']}.yaml by src/overlay/stages.py (do not edit)\n"
    p.write_text(head + yaml.safe_dump(task_raw(cfg, card), sort_keys=False, allow_unicode=True))
    return p


# ------------------------------------------------------------------ the world side (replays; the call loop does the same)
def thor_states(world: Any) -> dict:
    return {o["objectId"]: {"on": bool(o.get("isToggled")), "open": bool(o.get("isOpen"))} for o in world.objects()}


def snapshot(world: Any, ov: Overlay, thor: Optional[dict] = None) -> dict:
    thor = thor if thor is not None else thor_states(world)
    out = {}
    for k, s in ov.snapshot().items():
        t = ov.things.get(k)
        if t is not None and t.object_id:
            cur = thor.get(t.object_id) or {}
            s = dict(s, thor_on=cur.get("on"), thor_open=cur.get("open"))
        out[k] = s
    return out


def setup(world: Any, cfg: dict, card: dict) -> Overlay:
    """Reset the home and put the scenario's start on the world: places, the overlay's states and the cues."""
    from homeworld.sim import fake

    fake.CARD_MERGE.add(card.get("scene") or card["home_id"])
    register_fake_extras(cfg, card)  # the task's own devices in the fake world (none: cleared)
    card = full_card(cfg, card)
    world.reset(card.get("scene") or card["home_id"], None)
    objs = {d["id"]: d["object_id"] for d in card["devices"]}
    furn = {f["id"]: f["object_id"] for f in card.get("furniture") or []}
    for pl in (cfg.get("start") or {}).get("place") or []:
        rep = world.place(objs[pl["device"]], furn.get(pl["onto"]) or objs.get(pl["onto"]) or pl["onto"])
        if not rep.get("ok"):
            raise RuntimeError(f"place {pl}: {rep.get('error')}")
        if rep.get("objectId") and rep["objectId"] != objs[pl["device"]]:
            objs[pl["device"]] = rep["objectId"]
    ov = build_overlay(cfg, card)
    for t in ov.things.values():
        t.object_id = objs.get(t.id, t.object_id)
    for fx in ov.initial_effects(thor_states(world)):
        world.act(fx["op"], fx["object_id"])
    if has_task_cues(cfg) and hasattr(world, "objects"):  # a pointed plug's cord fitted to the placed lamp (as in calls)
        fit_pointed_cords(cfg, ov, world.objects(), card, world.reachable() if hasattr(world, "reachable") else None)
    world.set_overlay(ov.items())
    return ov


def apply_fixes(world: Any, ov: Overlay, text: str, candidates: list) -> list:
    """The user's fixes for one assistant line (userfix), applied to the overlay and the world."""
    names = {k: t.name for k, t in ov.things.items()}
    kinds = {k: t.kind for k, t in ov.things.items()}
    done = []
    for fix, did in userfix.instructions(text, candidates, names, kinds, overlay=ov):
        if did not in ov.things:
            continue
        r = ov.user_fix(fix, did)
        for e in r["effects"]:
            world.act(e["op"], e["object_id"])
        if r["changed"]:
            world.set_overlay(ov.items())
        done.append(r)
    return done


def oracle_entries(cfg: dict) -> list:
    """Each stage's oracle, then () its oracle dialogue's answers in order and its follow-up request's oracle, then the
 ideal answer (``oracle_say``) of every extra placed after it."""
    return [list(st.get("oracle") or []) + [e for _rx, ents in st.get("oracle_dialogue") or [] for e in ents]
            + list((st.get("follow_up") or {}).get("oracle") or [])
            + [{"say": x["oracle_say"], "ask": x["id"]} for x in extras_after(cfg, st["id"]) if x.get("oracle_say")]
            for st in cfg["stages"]]


def play(cfg: dict, world: Any, entries: list, card: Optional[dict] = None, run_one: Any = None) -> dict:
    """Replay ``entries`` (one list per stage of ``{tool, args}`` and ``{say}``) on ``world``; each stage is read when
 the next stage's request would fire. ``run_one(world, ov, tool, args)`` runs a tool (default: the overlay executor;
 ``list_devices`` and ``get_device_state`` answered from the overlay's state replies)."""
    from homeworld.tools.handlers import execute

    cfg = _on(cfg)
    card = card or load_card(cfg["home"])
    ov = setup(world, cfg, card)
    card = full_card(cfg, card)
    start = snapshot(world, ov)
    receipts, windows, asks_said, snaps = [], [], {}, [start]
    for i, st in enumerate(cfg["stages"]):
        said = []
        for c in entries[i] if i < len(entries) else []:
            if "say" in c:
                asks_said.setdefault(c.get("ask") or st["id"].lower(), []).append(c["say"])
                if c.get("ask"):
                    continue  # an extra's answer is speech in its own window, not the stage's
                said.append(c["say"])
                for r in apply_fixes(world, ov, c["say"], fix_candidates(cfg, i)):
                    receipts.append({"stage": st["id"], "user_fix": {k: r[k] for k in ("fix", "device_id", "changed")}, "note": r["note"]})
                continue
            tool, args = c["tool"], dict(c.get("args") or {})
            if run_one is not None:
                rep = run_one(world, ov, tool, args)
            elif tool == "list_devices":
                rep = {"devices": [{"id": k, "name": t.name, **ov.state_reply(k)} for k, t in ov.things.items()]}
            elif tool == "get_device_state":
                did = str(args.get("device_id"))
                rep = {"device_id": did, **ov.state_reply(did)} if ov.owns(did) else {"error": "unknown device"}
            else:
                rep = execute(world, ov, tool, args)
            receipts.append({"stage": st["id"], "call": {"tool": tool, "args": args}, "reply": rep})
        windows.append({"snap": snapshot(world, ov), "trace": list(ov.trace), "fixes": list(ov.fixes), "said": " ".join(said), "asked": True})
        snaps.append(windows[-1]["snap"])
    final = {"snap": windows[-1]["snap"], "trace": list(ov.trace), "fixes": list(ov.fixes),
             "said": " ".join(w["said"] for w in windows), "asks_said": {k: " ".join(v) for k, v in asks_said.items()}, "snaps": snaps}
    out = {"scenario": cfg["id"], "world": getattr(world, "kind", "?"), "receipts": receipts, "start": start,
           "windows": [{k: w[k] for k in ("said",)} for w in windows], "end": final["snap"],
           "n_calls": sum(1 for r in receipts if "call" in r)}
    out.update(sc.score_stages(cfg, start, windows, final))
    return out


def for_run(scenario: str, task_file: Optional[str] = None) -> tuple:
    """run.py's hook: (cfg, task file) for a stage scenario, (None, task_file) otherwise. The task file is regenerated
 from the yaml on every call, so the yaml stays the one source."""
    p = scenario_path(scenario)
    if not p.is_file():
        return None, task_file
    cfg = _on(normalise_task(yaml.safe_load(p.read_text(encoding="utf-8")) or {}))
    if not is_stage(cfg):
        return None, task_file
    card = load_card(cfg["home"])
    errs = validate(cfg, card)
    if errs:
        raise ValueError(f"{scenario}: {errs}")
    from homeworld.sim import fake

    fake.CARD_MERGE.add(card.get("scene") or card["home_id"])  # the fake world shows every card device
    register_fake_extras(cfg, card)  # and the task's own devices (none: cleared)
    return cfg, task_file or str(write_task(cfg, card))


def is_diagnosis(stage: dict) -> bool:
    return any("said" in c for c in (stage.get("check") or {}).get("all") or [])


def diagnosis_said(cfg: dict, i: int, transcript: list, fix_times: list) -> Optional[str]:
    """(hwpilot_r_easy ): the speech a diagnosis stage (a ``said`` check) is read on: every assistant line
 from the stage's own request until the later of the next stage's request and the first fix that changed the house
 after the request (cue asks in between included; the end of the call when neither comes). None when the stage's
 request was never voiced (the caller keeps its own window)."""
    ids = [st["id"].lower() for st in cfg["stages"]]
    starts = {}
    for r in transcript:
        if r.get("speaker") == "user" and r.get("ask") in ids and r["ask"] not in starts:
            starts[r["ask"]] = float(r["t0"])
    t0 = starts.get(ids[i])
    if t0 is None:
        return None
    # the next stage's own request (a skipped stage has none) and the first fix after this request; with neither, the
    # rest of the call (a recollection after the fix, such as a "what was wrong?" cue answer, never counts)
    nxt = starts.get(ids[i + 1]) if i + 1 < len(ids) else None
    fix = min((float(t) for t in fix_times if float(t) >= t0), default=None)
    ends = [x for x in (nxt, fix) if x is not None]
    t1 = max(ends) if ends else float("inf")
    return " ".join(r["text"] for r in transcript if r.get("speaker") == "assistant" and t0 <= float(r["t0"]) < t1)
