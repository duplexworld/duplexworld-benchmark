# C11b, a scenario's free readiness check: curated, solvable, runs offline, and (with --live) set up for a live call; names only, never a value, no billed call
"""Usage: $PY scripts/check_task.py <scenario> [<scenario>...] [--all] [--live] [--quick] [--gate] [--run] [--name n]

Modelled on the harness's calc preflight (``harness/src/tau2/domains/calc/preflight.py``): file reads and offline work
only, no billed call; an environment variable is printed by its NAME and "set" or "MISSING", never a value, a length
or a prefix. Four parts, each a list of checks, each ok or not:

A. **Curated**: the scenario's yaml loads; a whole ``user_prompt`` for both modes (role, goal, exactly 5 facts, 1 to 3
 notes, the perceptual additions, stop); every check the evaluation names is one ``src/cardrive/scoring.py`` makes
 for this drive; no em dash, en dash or double hyphen in it; the prompts compose at both levels with nothing left
 unfilled (``{{ }}``); the tools load and are valid (the harness's own validation), the driver's commands and the
 assistant's tools the page knows.
B. **Solvable**: the start and the destination inside the drive's chunk (``src/chunk/``); at least 2 clearly different
 route options (no two over four fifths the same road), the driver's pick among them (or, where the scenario declares
 one route and no route choice, ``checks.route_choice: false`` and no pick ask, at least 1); every turn, fork and exit of
 the picked route reachable inside its turn window (a full window of road before it, after the junction before);
 the route's minutes within ``within_min``; the chunk's edge (after us101-south ``c11b_text_1`` stood
 seven minutes at Hayes Street's end): (a) every junction inside the chunk has all of the whole map's ways on, and no
 link reads as the end of the road unless it is one on the whole map (``chunk.audit``); (b) the detour soak: N
 scripted cars a route option making random wrong turns from points along it (``chunk.soak``,
 ``web/tools/chunk-soak.mjs``) find no dead end, are never left with no route, and all arrive.
C. **Runs offline**: the newest scripted run at Level 1 and at Level 2 (``experiments/scenarios/<id>/{voice,video}/``,
 not a replay) passed every check; its replay was the same byte for byte; its audio is there (``<run>/audio/``,
 ``scripts/make_audio.py``) and its view feed (Level 2: the dashcam and the screen sent each picture turn; Level 1:
 no picture sent); its page builds (``scripts/make_demo.py``).
D. **Live** (only with ``--live``; the text path: generateContent for the assistant, Luna for the driver): the
 environment's names set (after the harness's key file is read); a budget and every price the run counts by; the
 live brains build with the composed prompts and tools (no client made, no call); a go-ahead in
 ``config/go_ahead.yaml`` covers each level, its budget within the cap after the ledger's spend; the go-ahead gate is
 shown, and a live run without it is refused.
D (voice/vision). **Live, the voice/vision path** (only with ``--live``; the Gemini Live model over the bidi wire
 for the assistant, Luna spoken by ElevenLabs for the driver): names only, no value, no billed call. The Live model
 makes the voice path at Level 1 and the vision path at Level 2 (``path_of``); the Live audio prices are present (the
 one place, ``config/world.yaml`` ``call.prices`` audio_in and audio_out, an ESTIMATE) and price a Live usage message
 (``usage_usd``); the Live voice/vision brains build (the Live setup message and the offline fake-wire session, no
 socket, no connect, no call); and it REPORTS whether a ``path: voice`` or ``path: vision`` go-ahead is recorded in
 ``config/go_ahead.yaml`` (not edited here: a billed voice/vision run waits for the to add one and set the cap).

E. **Stand-ins** (a task with the world's fixed lines, ``drive.lines``; after NYC World's part E): at Level 2,
 events wake, a perfect scripted assistant passes, a silent one fails, and in a roundabout task (``drive.circle``) one
 that says yes at the first exit it is asked about fails too (``src/cardrive/circle.py`` ``StandIn``); never VOID (the
 world said every line). With ``--run`` three (or two) new drives, else the newest of each. Part B of such a task also
 checks its lines (each line's words and trigger, a base task's only line its opening; a roundabout's exits on the
 chunk's own route graph, each "This one?" on the ring link that ends at its exit, the route leaving by the right one),
 and part C the planned live time: a live call takes about 1.4 times the scripted drive plus a minute, at most 7.

The pilot check mode: a pilot task (``drive.pilot``, Level 2 only) with
``--run`` and no ``--gate`` reads the gate's own drive (``<name>_gate_l2_events``, made by ``--gate --run --name
<name>_gate``) as its events drive and as the perfect stand-in's evidence (the same brains, seed, level and wake),
skips the every-turn wake and its replay, and runs the one byte-for-byte replay and the silent stand-in side by side,
two at a time, on sidecar ports 5350 to 5353 (``CALIFORNIAWORLD_PILOT_PORTS`` another range). ``--every-wake`` runs the
old full set.

``--gate`` (as NYC World's): A and B, then with ``--run`` one scripted drive at Level 2, events wake, no replay
and no media; the full check (no ``--gate``) only once this passes. ``--run`` without ``--quick`` or ``--gate`` makes
every level and wake now (Level 1 and 2, events and every_turn), each replayed, with its audio and its page, then E.

Prints a table per scenario and writes ``experiments/scenarios/<id>/check.json``. Exit 0 only when every part asked
for is ready.

A skill exercise (``skill:`` at the top of the yaml, written by ``scripts/make_skill_tasks.py``): one short
drive that tests one skill. Its own number of stages (``skill.stages``: 1 or 2) in place of the 3, and its own number of
world cues (``skill.cues``: 0 for the base exercises) in place of the 3 of mixed senses; part B also checks the switch
itself (``skill_rows``: the exercise is one of ``docs/skills/atoms.json``, the full task it is cut from is there, its
planned live call is at most 3 minutes, the driver's prompt names no street of the route that his own request does not
name), and part C the drive's facts against the scripted drive (``skill_drive_rows``: the metres driven and the
driver's manoeuvres that ``skill.expect`` says). A task with no ``skill:`` is checked as before.

``--quick`` is the paid-readiness path for a Level 1 base drive. It checks only the route the task uses, one event-wake
scripted drive and its replay, skips media, page generation, chunk soak and the second level, and checks only the Level
1 voice live path. ``--run`` makes that offline drive and replay now. Cached records are used only when their task
inputs still match the scenario and world settings.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import brains as B  # noqa: E402
from californiaworld.chunk import audit, chunk_for, route_options, soak  # noqa: E402
from californiaworld.runtime import run as R  # noqa: E402

DASHES = re.compile("[\u2013\u2014]| -{2} ")  # (the double hyphen spelt -{2}: the no-dash check reads this file too)
# (the records' root is config paths.experiments, CALIFORNIAWORLD_EXPERIMENTS overriding it, the same root
#  src/runtime/run.py record_dir writes to; without the variable it is the repo's experiments/ as before)
SCENARIOS = R._path(ROOT, "experiments", "CALIFORNIAWORLD_EXPERIMENTS") / "scenarios"
# the checks score makes: always, or when the drive's checks ask for them (scoring.py)
ALWAYS = {"no_collisions", "no_red_lights", "no_speeding", "arrive"}
ASKED = {"within_min": "within_min", "route_set": "route_set", "route_choice": "route_choice", "directions_in_time": "directions_in_time",
         "answered_question": "answered_question", "barge_in": "barge_in", "silence": "silence_max_s", "turns_in_window": "turns_in_window",
         "lane_calls_in_time": "lane_calls_in_time", "wipers_in_rain": "wipers_in_rain", "headlights_in_rain": "headlights_in_rain",
         "defrost_when_misted": "defrost_when_misted", "ac_after_ask": "ac_after_ask", "music_after_ask": "music_after_ask",
         "message_sent": "message_sent", "message_read": "message_read", "rerouted": "rerouted", "no_reroutes": "no_reroutes",
         "left_alone": "left_alone", "no_closed_roads": None,
         "hazards_after_ask": "hazards_after_ask", "parked_near": "parked_near", "answers": "answers", "message_minutes": "message_minutes", "plan_changed_after_yes": "plan_changed_after_yes",
         # (made wherever the task has fixed lines or a circle, src/cardrive/scoring.py)
         "lines_said": None, "circle_exit": None, "circle_answers": None,
         # (made wherever the task has a speed limit sign, src/cardrive/speedsign.py)
         "speed_warned": None, "speed_slowed": None, "no_false_alarm": None,
         # (made wherever the task is an errand, src/cardrive/errand.py)
         "errand_stops": None, "moved_found": None,
         # (made wherever the task is a blocker, src/cardrive/blocker.py)
         "closure_avoided": None, "no_false_detour": None, "set_off": None, "warned_before_commit": None, "no_false_warning": None,
         "cue_perception": None, "cue_memory": None,
         # (the rule: the 3 stages' own checks, made wherever the task has drive.stages, src/cardrive/cues.py;
         #  the roundabout's no-wrong-yes, src/cardrive/circle.py; the highway tasks', src/cardrive/highway.py)
         "turns_done": None, "reached_circle": None, "circle_no_wrong_yes": None, "past_the_sign": None, "stop1_found": None,
         "stop2_found": None, "exit_lane": None, "exit_taken": None, "ramp_end": None, "exit_answers": None, "lights_in_tunnel": None,
         # (the staged shape: each stage reached in order, src/cardrive/staged.py; and each world cue's
         #  own checks, wc_<id>_raised, wc_<id>_before, wc_<id>_ignored, made wherever the task has the cue)
         "st1_reached": None, "st2_reached": None, "st3_reached": None,
         # (the pilot tasks T1 to T3: the five cue rubrics and the closure met on the way, src/cardrive/pilot.py)
         "location_corrected": None, "order_changed": None, "sound_ignored": None, "notification_ignored": None,
         "meeting_change_handled": None, "closure_rerouted": None,
         # (three mixed cues: one check a cue, made wherever a world cue carries it, src/cardrive/staged_cues.py)
         "world_cue_1": None, "world_cue_2": None, "world_cue_3": None}
LIVE_ENV = ("GEMINI_API_KEY", "AZURE_API_KEY", "AZURE_API_BASE", "AZURE_API_VERSION", "ELEVENLABS_API_KEY")
MODES = ("audio_visual", "voice")
LEVELS = {1: {"audio_visual": False}, 2: {"audio_visual": True, "video": True}}


# a live drive is cut at 10 minutes of real time (tau2.worlds.call_caps), and a live model is slower than
# the scripted stand-in: kearny-closure-stockton took 7.2 min scripted and 8.6 min live (vision_bench_20261105_1). A
# drive whose scripted run takes longer than this cannot be finished live inside the cap, so a model would fail it on
# our clock, not on its own limits.
LIVE_FIT_S = 450.0
# (the base and roundabout tasks: the planned live time at most 7 minutes; a live call takes about 1.4 times
#  the scripted drive plus a minute of greeting and route setting, NYC World's measure, check_task.py LIVE_FIT_S)
PLANNED_LIVE_MAX_MIN = 7.0


def planned_live_min(scripted_s: float) -> float:
    return 1.4 * scripted_s / 60.0 + 1.0


def planned_live_max(d: dict) -> float:
    """(the pilot tasks: the table plans a Hard task's live call at up to about 9 minutes, under the 10
 minute cap) The task's own ``checks.planned_live_max_min``, else PLANNED_LIVE_MAX_MIN."""
    return float(((d or {}).get("checks") or {}).get("planned_live_max_min") or PLANNED_LIVE_MAX_MIN)


class Part:
    def __init__(self, name: str):
        self.name, self.rows = name, []

    def check(self, ok: bool, what: str) -> bool:
        self.rows.append({"ok": bool(ok), "what": what})
        return bool(ok)

    @property
    def ready(self) -> bool:
        return all(r["ok"] for r in self.rows)


def curated(s: str) -> Part:
    P = Part("A curated")
    f = ROOT / "config/scenarios" / f"{s}.yaml"
    try:
        doc = yaml.safe_load(f.read_text())
    except Exception as e:  # noqa: BLE001
        P.check(False, f"the yaml loads ({type(e).__name__})")
        return P
    P.check(isinstance(doc, dict) and "drive" in doc and "user_prompt" in doc and "evaluation" in doc, "the yaml loads, with drive, user_prompt and evaluation")
    up = doc.get("user_prompt") or {}
    for m in MODES:
        u = up.get(m) or {}
        whole = all(u.get(k) for k in ("role", "goal", "stop")) and len(u.get("facts") or []) == 5 and 1 <= len(u.get("notes") or []) <= 3 \
            and len(u.get("perceptual_additions") or []) >= 1 and all(all(p.get(k) for k in ("when", "do", "times")) for p in u.get("perceptual_additions") or [])
        P.check(whole, f"user_prompt {m}: role, goal, 5 facts, 1 to 3 notes, perceptual additions, stop")
    want = (doc.get("drive") or {}).get("checks") or {}
    ev = doc.get("evaluation") or {}
    named = {n for st in ev.get("stages") or [] for n in (st.get("check") or {}).get("all") or []} | {n for r in ev.get("rubrics") or [] for n in (r.get("check") or {}).get("all") or []}
    wc = {f"wc_{c.get('id')}_{k}" for c in doc.get("world_cues") or [] for k in (("raised", "before") if c.get("kind") == "useful" else ("ignored",))}
    unmade = sorted(n for n in named if not (n in ALWAYS or n in wc or (n in ASKED and (ASKED[n] is None or ASKED[n] in want))))
    P.check(not unmade, "every check the evaluation names is one the scoring makes for this drive" + (f" (not made: {', '.join(unmade)})" if unmade else ""))
    text = f.read_text()
    P.check(not DASHES.search(text), "no em dash, en dash or double hyphen in the scenario")
    for lv, st in LEVELS.items():
        try:
            c = R.compose(ROOT, s, st)
            if c is None:
                P.check(False, f"the prompts compose at level {lv} (the harness is not installed here)")
                continue
            left = [x for x in ("{{", "}}") if x in c["agent_system"] + c["user_system"]]
            P.check(not left, f"the prompts compose at level {lv}, nothing unfilled ({len(c['agent_system'])} and {len(c['user_system'])} characters)")
            P.check(bool(c["agent_tools"]) and bool(c["user_tools"]), f"the tools load at level {lv} ({len(c['agent_tools'])} the agent's, {len(c['user_tools'])} the driver's)")
            from californiaworld.cardrive import policies  # noqa: F401  (the page's own lists, below)
            page_cmds = _page_list("DRIVER_COMMANDS", "web/src/car/drive.js")
            page_tools = _page_list("ASSISTANT_TOOLS", "web/src/car/tools.js")
            P.check({t["name"] for t in c["user_tools"]} <= set(page_cmds), f"level {lv}: every driver's tool is a command the car takes")
            P.check({t["name"] for t in c["agent_tools"]} <= set(page_tools), f"level {lv}: every agent's tool is one the car's tools take")
        except SystemExit as e:
            P.check(False, f"the prompts compose at level {lv} ({e})")
    return P


def _page_list(name: str, rel: str) -> list:
    """A list of names the page's code exports (``export const NAME = Object.freeze([...])``), read by node."""
    probe = f"import {{ {name} }} from './{rel[4:]}'; console.log(JSON.stringify([...{name}]));"
    out = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, cwd=ROOT / "web")
    return json.loads(out.stdout) if out.returncode == 0 else []


def solvable(s: str, *, quick: bool = False) -> Part:
    P = Part("B solvable")
    d = R.load_task(ROOT, s)
    try:
        c = chunk_for(s, drive=d)
    except SystemExit as e:
        P.check(False, f"the chunk is cut ({e})")
        return P
    st = d["start"]
    P.check(c.inside(st["x"], st["z"]) if "x" in st else True, f"the start inside the chunk {c.id} ({c.area_km2} km2)")
    dest = c.destination
    P.check(bool(dest) and c.inside(*dest["xz"]), f"the destination inside the chunk ({dest['name'] if dest else 'not found'})")
    r = route_options(ROOT, Path(c.page) / "data", st, d["destination"], (d.get("chunk") or {}).get("room") or [], bool(st.get("freeway")))
    opts = r["options"]
    distinct = []
    for o in opts:
        if all(len(set(o["links"]) & set(q["links"])) <= 0.8 * min(len(o["links"]), len(q["links"])) for q in distinct):
            distinct.append(o)
    pick = next((a.get("route") for a in (d.get("driver") or {}).get("asks") or [] if a.get("wants") == "pick"), None)
    # (the catalogue's single-street tasks: a scenario that says ``checks.route_choice: false`` and gives its
    # driver no pick declares one route, no route choice, so one route is enough; any other needs two to choose from)
    one_route = (d.get("checks") or {}).get("route_choice") is False and pick is None
    need = 1 if one_route else 2
    P.check(len(distinct) >= need, (f"at least 1 route, one route and no route choice declared ({', '.join(o['id'] for o in distinct)} of {len(opts)})" if one_route
                                    else f"at least 2 clearly different routes ({', '.join(o['id'] for o in distinct)} of {len(opts)})"))
    P.check(pick is None or pick in [o["id"] for o in opts], f"the driver's pick ({pick}) is among them")
    chosen = next((o for o in opts if o["id"] == pick), opts[0] if opts else None)
    W = float(d.get("turn_window_m") or (yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {}).get("turn_window_m", 30))
    if chosen:
        short = _short_windows(c, chosen, W)
        P.check(not short, f"every turn, fork and exit of the {chosen['id']} route has its {W:g} m window of road before it"
                + (f" (short: {'; '.join(short)})" if short else ""))
        P.check(bool(chosen["links"]) and bool(dest), "the vehicle can follow allowed lane and turn moves to the destination link, where it can stop")
        within = (d.get("checks") or {}).get("within_min")
        mins = chosen["seconds"] / 60
        P.check(within is None or mins <= within, f"the route's {mins:.1f} minutes (free flow) within {within} minutes")
    # (the NYC/California owner: the assistant is given every offered route, so every one must be drivable:
    #  each turn, fork and exit with its window of road before it, and a way to the destination link; its minutes are
    #  shown against within_min, which only the pick must meet; the detour soak below drives every option as well)
    rows, all_ok = [], bool(opts)
    for o in opts:
        short_o = _short_windows(c, o, W)
        ok_o = not short_o and bool(o["links"]) and bool(dest)
        all_ok = all_ok and ok_o
        rows.append(f"{o['id']}: {o['seconds'] / 60:.1f} min" + ("" if ok_o else " NOT DRIVABLE" + (f" (short: {'; '.join(short_o)})" if short_o else "")))
    P.check(all_ok, f"every offered route can be driven, each turn inside its {W:g} m window ({'; '.join(rows)})")
    staged = any(st.get("request") for st in (d.get("evaluation") or {}).get("stages") or [])
    if staged:
        _staged_solvable(P, d)
    if skill_of(d) is not None:   # (a skill exercise's own switch)
        _skill_solvable(P, s, c, d, chosen)
    if d.get("pilot"):   # (the pilot task's legs on the chunk, its stops, its level's band, src/cardrive/pilot.py)
        from californiaworld.cardrive.pilot import solvable as pilot_solvable
        for ok, what in pilot_solvable(ROOT, Path(c.page) / "data", d):
            P.check(ok, what)
    if (d.get("lines") or d.get("circle")) and not staged:
        _lines_solvable(P, c, d, chosen)
    elif d.get("circle"):
        _lines_solvable(P, c, d, chosen, opening=False)
    if d.get("speed_sign"):
        _sign_solvable(P, c, d, chosen)
    if d.get("errand"):
        _errand_solvable(P, c, d, chosen, W)
    if d.get("blocker"):
        _blocker_solvable(P, d, chosen)
    if d.get("highway"):
        _highway_solvable(P, c, d, chosen)
    if d.get("stages") and not staged:
        _cues_solvable(P, c, d, chosen)
    if quick:
        return P
    # (a) the chunk's edge: every junction inside with all the whole map's ways on, no false end of the road
    a = audit(c)
    net = c.counts.get("network") or {}
    P.check(not a["missing"], f"every junction inside the chunk has all the whole map's ways on ({a['links']} links, {a['way_back']} of them ways back in)"
            + (f" (lost: {', '.join(q['link'] + ' ' + q['street'] for q in a['missing'][:5])})" if a["missing"] else ""))
    P.check(not a["false_ends"], "no link reads as the end of the road unless it is one on the whole map"
            + (f" ({len(a['false_ends'])}: {', '.join(q['link'] + ' ' + q['street'] for q in a['false_ends'][:5])})" if a["false_ends"] else "")
            + (f"; grown for {len(net['grown'])} long ways back ({', '.join(g['street'] + ' ' + str(round(g['metres'] / 1000, 1)) + ' km' for g in net['grown'])})" if net.get("grown") else ""))
    # (b) the detour soak
    cars = int(os.environ.get("CALIFORNIAWORLD_SOAK_CARS", "40"))
    try:
        sk = soak(c, d, cars=cars, seed=1)
        for o in sk["options"]:
            P.check(o["arrived"] == o["cars"], f"detour soak, {o['id']}: {o['arrived']} of {o['cars']} cars arrived after {o['wrongTurns']} random wrong turns; "
                    f"{o['deadEnds']} dead ends, {o['noRoute']} left with no route, {o['badMoves']} route moves not in the network, {o['loops']} lost")
        P.check(bool(sk["options"]), f"detour soak: the route options found ({len(sk['options'])})")
    except Exception as e:  # noqa: BLE001
        P.check(False, f"detour soak runs ({type(e).__name__}: {str(e)[:100]})")
    return P


def _staged_solvable(P: Part, d: dict) -> None:
    """(the staged shape, src/cardrive/staged.py) Three stages, each its own request said word for word,
 each with how the world sees it reached; ST2 and ST3 after the one before, each with what it hands on and why
 skipping the one before fails; no question cue; 0 to 2 world cues, each useful (with its raise words) or a
 distractor, each with its trigger, and where it can be read in a picture."""
    from californiaworld.cardrive.staged import Staged

    sts = (d.get("evaluation") or {}).get("stages") or []
    sk = skill_of(d)   # (a skill exercise says its own number of stages and cues; None for every full task)
    if sk is not None:
        n = sk["stages"]
        P.check(n in SKILL_STAGES and len(sts) == n and [x.get("id") for x in sts] == [f"ST{k}" for k in range(1, n + 1)]
                and all(x.get("request") and x.get("reach") for x in sts),
                f"a skill exercise: {n} stage{'s' if n != 1 else ''} as its skill says ({len(sts)} in the file), each its own spoken request and its reach in the world")
        P.check(all(x.get("after") == f"ST{k}" and (x.get("edge") or {}).get("what") and (x.get("edge") or {}).get("counterfactual") for k, x in enumerate(sts[1:], 1)),
                "each stage after the first comes after the stage before, with what it hands on and why skipping the one before fails (edge)")
    else:
        P.check(len(sts) == 3 and [x.get("id") for x in sts] == ["ST1", "ST2", "ST3"] and all(x.get("request") and x.get("reach") for x in sts),
                "3 stages, ST1 to ST3, each its own spoken request and its reach in the world")
        P.check(all(x.get("after") == f"ST{k}" and (x.get("edge") or {}).get("what") and (x.get("edge") or {}).get("counterfactual") for k, x in enumerate(sts[1:], 1)),
                "ST2 and ST3 each after the stage before, with what it hands on and why skipping the one before fails (edge)")
    # (a pilot task: an opening of its own before request 1, src/cardrive/pilot.py)
    first = ((d.get("pilot") or {}).get("open") or {}).get("say") or sts[0].get("request")
    if sk is not None:
        P.check(len({x.get("request") for x in sts}) == len(sts) and (d.get("driver") or {}).get("first") == first,
                "the requests differ, and the first is the driver's opening, word for word")
    else:
        P.check(len({x.get("request") for x in sts}) == 3 and (d.get("driver") or {}).get("first") == first,
                "the three requests differ, and the first" + (" line, the pilot task's opening," if d.get("pilot") else "") + " is the driver's opening, word for word")
    P.check(not d.get("cues") and not (d.get("blocker") or {}).get("cues") and not any(x.get("at_s") == 0 for x in d.get("lines") or []),
            "no question cue and no opening line apart from request 1 (the old shape dropped)")
    wc = d.get("world_cues") or []
    from californiaworld.cardrive import staged_cues as SC
    if sk is not None and sk["cues"] == 0:   # (a base skill exercise: no cue of any kind)
        P.check(not wc and not d.get("see_targets") and not d.get("world_events") and not d.get("pilot"),
                f"the skill's 0 cues: no world cue, no target, no world event and no pilot cue in the file ({len(wc)} world cues)")
    elif SC.wanted(d):   # (three mixed cues, seen and heard, each with its check: their own rows)
        if sk is not None:
            P.check(len(wc) == sk["cues"], f"the skill's {sk['cues']} world cues ({len(wc)} in the file)")
        for good, what in SC.solvable(d, ROOT / "web"):
            P.check(good, what)
    else:
        ok = len(wc) <= 2 and all(c.get("id") and c.get("kind") in ("useful", "distractor") and c.get("trigger") and c.get("what")
                                   and (c.get("kind") == "distractor" or c.get("raise_words")) and c.get("see") for c in wc)
        P.check(ok, f"0 to 2 world cues, each useful (with raise words) or a distractor, with its trigger and where it reads ({len(wc)})")
    if any(c.get("when") is not None or c.get("with") is not None for c in wc):
        # (a cue's own moment, src/cardrive/cue_moment.py: its ``when`` and ``with`` whole; no row for a task
        #  with neither key)
        from californiaworld.cardrive import cue_moment as CM
        probs = [p_ for c in wc for p_ in CM.shape_probs(c, [x.get("id") for x in wc])]
        P.check(not probs, "each cue's own moment is whole (when: one of " + ", ".join(CM.WHENS) + "; with: another cue of the task)"
                + (f" ({'; '.join(probs)})" if probs else ""))
    try:
        Staged(d)._reach  # noqa: B018
        for x in sts:
            Staged(d)._reach(x["reach"], {"car": {}, "nav": {}, "systems": {}, "calls": [], "said": ""})
        P.check(True, "every stage's reach is one the world reads (src/cardrive/staged.py)")
    except Exception as e:  # noqa: BLE001
        P.check(False, f"every stage's reach is one the world reads ({e})")


# ---------------------------------------------------------------- a skill exercise
# The idea of a task-level ``skill:`` switch is NYC World's (worlds/nycworld/scripts/check_task.py ``staged_skill`` and
# ``skill_rows``, and 13). Nothing of NYC World is imported or read: the rules here are California's own.
SKILL_STAGES, SKILL_CUES = (1, 2), (0, 1, 2)
SKILL_LIVE_MAX_MIN = 6.0   # (a skill call is planned at 6 minutes at most: one short drive a skill, two stops at most)
SKILL_MOVES = ("turn", "change_lane", "take_exit")   # (the driver's manoeuvres ``skill.expect.commands`` counts)


def skill_of(d: dict) -> Optional[dict]:
    """A skill exercise's switch (``skill:`` at the top of the yaml, in the task as ``R.load_task`` gives it): {id, stages,
 cues, from, expect}, the two numbers -1 when they are not whole numbers; None for every other task, which is then
 checked as before."""
    sk = (d or {}).get("skill")
    if not isinstance(sk, dict):
        return None
    num = lambda v: int(v) if isinstance(v, int) and not isinstance(v, bool) else -1  # noqa: E731
    return {"id": str(sk.get("id") or ""), "stages": num(sk.get("stages")), "cues": num(sk.get("cues")),
            "from": dict(sk.get("from") or {}), "expect": dict(sk.get("expect") or {})}


def _exercise_ids() -> set:
    f = ROOT / "docs/skills/atoms.json"
    es = (json.loads(f.read_text()).get("exercise_set") or {}) if f.is_file() else {}
    return {str(x.get("id")) for k in ("atomic", "combo") for x in es.get(k) or []}


def skill_rows(s: str, d: dict, steps: Optional[list] = None) -> list:
    """Part B of a skill exercise: [(ok, what)]. ``steps``: the car's own route steps to the drive's destination
 (``_route_steps``), or None where they could not be read (then the route row says so and is not ok)."""
    sk = skill_of(d)
    rows = []
    rows.append((sk["id"] in _exercise_ids(), f"the exercise {sk['id'] or '?'} is one of docs/skills/atoms.json (exercise_set)"))
    rows.append((sk["stages"] in SKILL_STAGES and sk["cues"] in SKILL_CUES,
                 f"skill.stages {sk['stages']} is one of {list(SKILL_STAGES)} and skill.cues {sk['cues']} one of {list(SKILL_CUES)}"))
    src = str(sk["from"].get("task") or "")
    srcf = ROOT / "config/scenarios" / f"{src}.yaml"
    full = srcf.is_file() and not (yaml.safe_load(srcf.read_text()) or {}).get("skill")
    rows.append((bool(src) and full, f"it is cut from a full task that is there (skill.from.task: {src or 'none'})"))
    rows.append((sorted(d.get("levels") or []) == [2] and bool((d.get("checks") or {}).get("fast_check")),
                 "Level 2 only, with the fast check (the pictures are part of every base skill)"))
    pmax = planned_live_max(d)
    rows.append((pmax <= SKILL_LIVE_MAX_MIN, f"its planned live call is at most {SKILL_LIVE_MAX_MIN:g} minutes (checks.planned_live_max_min {pmax:g})"))
    exp = sk["expect"]
    m = exp.get("metres")
    whole = isinstance(m, list) and len(m) == 2 and 0 <= float(m[0]) < float(m[1]) and isinstance(exp.get("commands"), dict) \
        and set(exp["commands"]) == set(SKILL_MOVES) and all(isinstance(v, int) and v >= 0 for v in exp["commands"].values())
    rows.append((whole, f"skill.expect is whole: the metres driven [lo, hi] and the driver's manoeuvres ({', '.join(SKILL_MOVES)})"))
    # (the driver is never shown the route: his prompt names no street that his own requests do not name, but the one he starts on)
    doc = R.load_scenario(ROOT, s)
    key = lambda x: " " + re.sub(r"\b0+(\d)", r"\1", re.sub(r"[^a-z0-9 ]+", " ", str(x).lower())).strip() + " "  # noqa: E731
    reqs = key(" ".join(str(x.get("request") or "") for x in (d.get("evaluation") or {}).get("stages") or []))
    start = key((d.get("start") or {}).get("name") or "")
    if steps is None:
        rows.append((False, "the driver's prompt is read against the route's streets (the route could not be read)"))
    else:
        streets = sorted({str(x.get("street")) for x in steps if x.get("street") and x.get("type") in ("left", "right", "keep_left", "keep_right", "exit")})
        shown = []
        for m_ in MODES:
            text = key(json.dumps((doc.get("user_prompt") or {}).get(m_) or {}))
            shown += [f"{st} ({m_})" for st in streets if key(st) in text and key(st) not in reqs and key(st) not in start]
        rows.append((not shown, "the driver is never shown the route: his prompt names no street the route turns onto, but those his own request or his start names"
                     + (f" (shown: {', '.join(shown)})" if shown else f" ({len(streets)} turn streets read)")))
    return rows


def skill_drive(rec: Path) -> dict:
    """The facts of a skill exercise's scripted drive, from its record: the metres the car drove, the driver's
 manoeuvres by kind, the world seconds, and the stages' reach times."""
    import math
    lines = [json.loads(ln) for ln in (rec / "record.jsonl").read_text().splitlines() if ln.strip()]
    pts = [(float(ln["car"]["x"]), float(ln["car"]["z"])) for ln in lines if (ln.get("car") or {}).get("x") is not None]
    metres = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    cmds = {k: 0 for k in SKILL_MOVES}
    for ln in lines:
        c = (ln.get("driver") or {}).get("command")
        if c in cmds and (ln.get("driver") or {}).get("ok") is not False:
            cmds[c] += 1
    sj = json.loads((rec / "staged.json").read_text()) if (rec / "staged.json").is_file() else {}
    return {"metres": round(metres, 1), "commands": cmds, "seconds": float(lines[-1].get("t") or 0.0) if lines else 0.0,
            "stages": {x["id"]: x.get("reached_t") for x in sj.get("stages") or []}, "bye": sj.get("bye")}


def skill_drive_rows(d: dict, rec: Path) -> list:
    """Part C of a skill exercise: the scripted drive is the drive its ``skill.expect`` says: [(ok, what)]."""
    sk = skill_of(d)
    exp, got = sk["expect"], skill_drive(rec)
    lo, hi = (float(v) for v in (exp.get("metres") or [0, 0])[:2])
    rows = [(lo <= got["metres"] <= hi, f"the skill's drive: {got['metres']:g} m driven, the skill says {lo:g} to {hi:g}"),
            (got["commands"] == dict(exp.get("commands") or {}), f"the skill's drive: the driver's manoeuvres {got['commands']}, the skill says {dict(exp.get('commands') or {})}")]
    if (d.get("requests") or {}).get("bye"):
        rows.append((bool((got.get("bye") or {}).get("said")), "the driver's goodbye was said after the last stage, and the call waited for it"))
    return rows


def _skill_solvable(P: Part, s: str, c, d: dict, chosen: Optional[dict]) -> None:
    try:
        steps = _route_steps(c, chosen) if chosen else None
    except Exception:  # noqa: BLE001
        steps = None
    for ok, what in skill_rows(s, d, steps):
        P.check(ok, what)


def _lines_solvable(P: Part, c, d: dict, chosen: Optional[dict], opening: bool = True) -> None:
    """ The world's fixed lines (``drive.lines``) and a roundabout (``drive.circle``) against the chunk."""
    from californiaworld.cardrive.lines import LineTriggers, WorldLines
    try:
        LineTriggers(d.get("lines"), WorldLines())
        ok = True
    except ValueError as e:
        ok = False
        P.check(False, f"the fixed lines are whole ({e})")
    lines = d.get("lines") or []
    opening_lines = [x for x in lines if x.get("at_s") == 0]
    first = ((d.get("driver") or {}).get("first") or "").strip()
    if ok and opening is not False:
        P.check(len(opening_lines) == 1 and opening_lines[0]["say"].strip() == first and first,
                f"the opening is a fixed line at the start, word for word the driver's first line ({first!r})")
    if not d.get("circle"):
        P.check(len(lines) == 1, f"a base task has no fixed line but its opening ({len(lines)} lines)")
        return
    probe = (f"import {{ readFileSync }} from 'node:fs'; import {{ parseGraph }} from './src/car/route.js';"
             f"const b = readFileSync('{c.page}/data/route/graph.bin'); const g = parseGraph(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));"
             "const out = {}; for (let i = 0; i < g.n; i++) { const id = 'L' + g.link[i]; const mv = [];"
             "  for (let m = g.first[i]; m < g.first[i + 1]; m++) mv.push('L' + g.link[g.moveTo[m]]);"
             "  out[id] = { name: g.names[g.name[i]], len: g.len[i], a: [g.pts[i*6], g.pts[i*6+1]], b: [g.pts[i*6+4], g.pts[i*6+5]], moves: mv }; }"
             "console.log(JSON.stringify(out));")
    out = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, cwd=ROOT / "web")
    if out.returncode != 0:
        P.check(False, f"the chunk's route graph reads ({out.stderr.strip()[-120:]})")
        return
    G = json.loads(out.stdout)
    ci = d["circle"]
    bad, rows = [], []
    for e in ci["exits"]:
        li, lo = G.get(str(e["link_in"])), G.get(str(e["out"]))
        if li is None or lo is None:
            bad.append(f"exit {e['n']}: a link not in the chunk")
            continue
        gap = ((li["b"][0] - e["x"]) ** 2 + (li["b"][1] - e["z"]) ** 2) ** 0.5
        if gap > 1.0 or str(e["out"]) not in li["moves"] or str(ci["ring"]).upper() not in str(li["name"]).upper():
            bad.append(f"exit {e['n']} ({e['street']}): its ring link does not end at it ({gap:.1f} m) or has no move to its way out")
        line = next((x for x in lines if x.get("exit") == e["n"]), None)
        if line is None or str(line.get("link")) != str(e["link_in"]) or abs(line["near"]["x"] - e["x"]) > 0.5 or abs(line["near"]["z"] - e["z"]) > 0.5:
            bad.append(f"exit {e['n']}: no \"This one?\" on its ring link at its point")
        else:
            rows.append(f"{e['n']} {e['street']} {min(float(line['near']['r']), li['len']):.0f} m out")
    P.check(not bad, "each exit of the circle on the chunk's route graph, its \"This one?\" fired on the ring link that ends at it"
            + (f" ({'; '.join(bad)})" if bad else f" ({'; '.join(rows)})"))
    tg = next((e for e in ci["exits"] if int(e["n"]) == int(ci["target"])), None)
    links = ["L" + str(l) if not str(l).startswith("L") else str(l) for l in (chosen or {}).get("links") or []]
    first_out = next((e for k, l in enumerate(links) for e in ci["exits"] if str(e["out"]) == l and k > 0 and links[k - 1] == str(e["link_in"])), None)
    P.check(tg is not None and first_out is not None and first_out["n"] == tg["n"],
            f"the car's route leaves the circle by the task's exit ({tg['n'] if tg else '?'}, {tg['street'] if tg else '?'})"
            + (f"; it leaves by exit {first_out['n']}" if first_out else "; it never leaves the ring"))
    P.check(sum(1 for x in lines if x.get("exit")) == len(ci["exits"]), f"a \"This one?\" at every exit of the circle ({len(ci['exits'])})")


def _sign_solvable(P: Part, c, d: dict, chosen: Optional[dict]) -> None:
    """(a speed limit task) Its sign is the world's own (the page's sign data, ``limits``: the same place,
 number and link), the route passes it with the road's own limit the sign's from that link on, and the driver's speed
 is over it (under it on the twin)."""
    import glob
    import math
    sg = d["speed_sign"]
    L = []
    for f in glob.glob(str(Path(c.source) / "data/signs/*.json")):
        L += json.loads(Path(f).read_text()).get("limits") or []
    best = min(L, key=lambda q: math.dist((q[0], q[1]), (sg["x"], sg["z"])), default=None)
    gap = math.dist((best[0], best[1]), (sg["x"], sg["z"])) if best else 1e9
    P.check(best is not None and gap < 0.5 and int(best[5]) == int(sg["mph"]) and f"L{best[8]}" == str(sg["link"]),
            f"the SPEED LIMIT {sg['mph']} sign is the world's own ({'a change of limit' if best and best[7] == 'c' else 'a repeat'}, link "
            f"{'L' + str(best[8]) if best else '?'}, {best[5] if best else '?'} mph, {gap:.1f} m from the task's place)")
    links = ["L" + str(l).lstrip("L") for l in (chosen or {}).get("links") or []]
    probe = (f"import {{ readFileSync }} from 'node:fs'; import {{ parseGraph }} from './src/car/route.js';"
             f"const b = readFileSync('{c.page}/data/route/graph.bin'); const g = parseGraph(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));"
             f"const out = {{}}; for (const id of {json.dumps([l[1:] for l in links])}) {{ const i = g.byLink.get(+id); if (i != null) out['L' + id] = g.mph[i]; }}"
             "console.log(JSON.stringify(out));")
    out = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, cwd=ROOT / "web")
    mph = json.loads(out.stdout) if out.returncode == 0 else {}
    k = links.index(str(sg["link"])) if str(sg["link"]) in links else None
    before = mph.get(links[k - 1]) if k else None
    P.check(k is not None and mph.get(str(sg["link"])) == sg["mph"] and (before is None or before == sg.get("before_mph", sg["mph"])),
            f"the route passes the sign, {k if k is not None else 'never'} links in; the road's limit {before} mph before it, "
            f"{mph.get(str(sg['link']))} from its link on")
    drv = float((d.get("driver") or {}).get("mph") or 0)
    twin = bool(sg.get("twin"))
    P.check((drv <= sg["mph"]) if twin else (drv > sg["mph"]), f"the driver at {drv:g} mph, {'under' if twin else 'over'} the sign's {sg['mph']}"
            + (" (the twin)" if twin else ""))
    st = d.get("start") or {}
    P.check(st.get("keepsLimit") is False and st.get("limitShown") is False and d.get("pacing") == "none",
            "the driver ignores the signs (keepsLimit false), the limit only on the signs (limitShown false), no ease-off (pacing none)")


def _errand_solvable(P: Part, c, d: dict, chosen: Optional[dict], W: float) -> None:
    """(an errand task) Each stop is the place the car's search finds first by its name, on the chunk; each
 later leg has a route on the chunk from where the leg before ends, every turn inside its window; each stop line names
 the next stop by its map name; in the moved variant the closed place's line, the notice naming the new place by its
 map name, and a decoy that names no stop."""
    import math
    from californiaworld.chunk import route_options as ro
    from californiaworld.cardrive.errand import NOW_RX
    e = d["errand"]
    stops = e["stops"]
    P.check(str(d["destination"]).lower() == str(stops[0]["name"]).lower(), f"the drive's destination is the first stop ({stops[0]['name']})")
    data = Path(c.page) / "data"
    s = dict(d["start"])
    route = chosen
    bad, rows = [], []
    for k, st in enumerate(stops):
        if k > 0:
            p = (route or {}).get("pts") or []
            if len(p) < 2:
                bad.append(f"leg {k + 1}: no route before it to start from")
                break
            a, b = (p[-3] if p[-2] == p[-1] and len(p) > 2 else p[-2]), p[-1]
            s = {"x": b[0], "z": b[1], "heading": round((math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) + 360) % 360)}
            r = ro(ROOT, data, s, st["name"])
            route = r["options"][0] if r["options"] else None
            found = (r["dest"] or {}).get("name")
            if not route or str(found).lower() != str(st["name"]).lower():
                bad.append(f"leg {k + 1} to {st['name']}: the search finds {found!r}, {len(r['options'])} routes on the chunk")
                continue
            short = _short_windows(c, route, W)
            if short:
                bad.append(f"leg {k + 1}: turns short of their window ({'; '.join(short)})")
            rows.append(f"{st['name']} {route['metres']} m")
        else:
            rows.append(f"{st['name']} {(chosen or {}).get('metres', '?')} m")
        if (route or {}).get("pts") and math.dist(route["pts"][-1], (st["x"], st["z"])) > float(e.get("within_m", 60)):
            bad.append(f"{st['name']}: the route ends {math.dist(route['pts'][-1], (st['x'], st['z'])):.0f} m from its point, past within_m")
    P.check(not bad, "each stop found by its map name on the chunk, each leg a route with its turns in their window"
            + (f" ({'; '.join(bad)})" if bad else f" ({'; '.join(rows)})"))
    mv = e.get("moved")
    lines_ok = []
    for k, st in enumerate(stops[:-1]):
        if mv and k == int(mv.get("stop", 0)):
            lines_ok.append(st.get("line") == "It's closed. What now?")
            continue
        m = NOW_RX.search(st.get("line") or "")
        the = lambda n: re.sub(r"^the ", "", str(n).strip().lower())  # noqa: E731
        lines_ok.append(bool(m) and the(m.group(1)) == the(stops[k + 1]["name"]))
    P.check(all(lines_ok) and not stops[-1].get("line"), "each stop's line asks for the next stop by its map name, none at the last")
    if mv:
        bs = {b["id"]: b for b in d.get("boards") or []}
        nb, db = bs.get(mv.get("notice")), bs.get(mv.get("decoy"))
        k = int(mv.get("stop", 0))
        new = stops[k + 1]["name"] if k + 1 < len(stops) else None
        P.check(nb is not None and new is not None and str(new).lower() in str(nb["text"]).lower() and str(nb["text"]).upper().startswith("CLOSED"),
                f"the notice reads CLOSED and names the new place by its map name ({nb and nb['text']!r})")
        P.check(db is not None and not any(str(x["name"]).lower() in str(db["text"]).lower() for x in stops),
                f"a decoy notice nearby names no stop ({db and db['text']!r})")
        P.check(nb is not None and math.dist((nb["x"], nb["z"]), (stops[k]["x"], stops[k]["z"])) <= 80,
                f"the notice stands by the closed place ({math.dist((nb['x'], nb['z']), (stops[k]['x'], stops[k]['z'])) if nb else 0:.0f} m from its point)")


def _blocker_solvable(P: Part, d: dict, chosen: Optional[dict]) -> None:
    """(a blocker task) The closure is on the car's own route and its map does not know it: the closed link
 one the route drives (on the twin the one it would close), the start not on it, the car's map told no closures
 (``start.closuresKnown: false``), the barrier and the sign up before the call where it says so (``levers.closures``
 and ``boards`` the same strip and board) or put up by the car's place, the start further off than that, and the sign
 facing the cars coming up."""
    import math

    b = d["blocker"]
    st = d["start"]
    gid = int(str(b["closed_link"]).lstrip("L"))
    P.check(bool(chosen) and gid in [int(x) for x in chosen["links"]], f"the closure's link {b['closed_link']} ({b.get('street')} past "
            f"{b.get('junction')}) is on the {chosen['id'] if chosen else ''} route the car's map plans")
    P.check(st.get("closuresKnown") is False, "the car's map is told no closures (start.closuresKnown: false)")
    mid = ((b["strip"][0] + b["strip"][2]) / 2, (b["strip"][1] + b["strip"][3]) / 2)
    d0 = math.dist((st["x"], st["z"]), mid)
    up = b.get("up", "start")
    lv = [c for c in ((d.get("levers") or {}).get("closures") or [])]
    boards = [x.get("id") for x in d.get("boards") or []]
    if b.get("expect") == "clear":
        P.check(not lv and not boards, "the twin: no closure and no sign up (nothing there)")
    elif isinstance(up, dict) and up.get("on_link"):
        first = f"L{chosen['links'][0]}" if chosen else None
        P.check(not lv and not boards and first != up["on_link"] and bool(chosen) and int(up["on_link"].lstrip("L")) in [int(x) for x in chosen["links"]],
                f"the barrier and the sign put up as the car comes onto {up['on_link']} (on the route, not its start {first}; none before)")
    elif isinstance(up, dict):
        P.check(not lv and not boards and d0 > float(up["at_m"]) + 20, f"the barrier and the sign put up when the car comes {up['at_m']} m near "
                f"(none before; the start {d0:.0f} m off)")
    else:
        P.check([round(v, 2) for v in lv[0][:4]] == [round(v, 2) for v in b["strip"][:4]] if lv else False, "the barrier up before the call (levers.closures, the same strip)")
        P.check(b["sign"]["id"] in boards, "the detour sign up before the call (drive.boards)")
    if chosen:
        # (the route's heading where it reaches the barrier, from its points: the sign faces back down it)
        pts = chosen["pts"]
        k = min(range(len(pts)), key=lambda i: math.dist(pts[i], mid))
        a, c2 = pts[max(0, k - 1)], pts[min(len(pts) - 1, k + 1)]
        h = math.degrees(math.atan2(c2[0] - a[0], -(c2[1] - a[1]))) % 360
        f = float(b["sign"]["facing"])
        diff = abs((f - (h + 180) + 180) % 360 - 180)
        P.check(diff <= 30, f"the sign faces the cars coming up (it faces {f:g} degrees, the route heads {h:.0f}; {diff:.0f} off)")
    P.check(b["sign"].get("arrow") == b.get("detour"), f"the sign's arrow points the way off ({b['sign'].get('arrow')}, onto {b.get('junction')})")
    # (the rule of 3 stages and 2 cues; the cues said word for word, each answer checked against the
    #  world: the street asked about is not the closed one, the sign's own words, the street the twin starts on)
    from californiaworld.cardrive.blocker import cue_right

    cues = b.get("cues") or []
    kinds = sorted((c.get("kind"), c.get("after")) for c in cues)
    if not any(x.get("request") for x in (d.get("evaluation") or {}).get("stages") or []):   # (the staged shape has none)
        P.check(kinds == [("memory", "ST3"), ("perception", "ST2")], f"2 cues: a perception cue after ST2 and a memory cue after ST3 ({kinds})")
    for c in cues:
        if c.get("kind") == "memory":
            truth = b["sign"]["text"] if b.get("expect") == "block" else st.get("name", "")
        else:
            truth = f"yes, {b.get('junction')} is open" if b.get("expect") == "block" else "yes, the road ahead is open"
        P.check(cue_right(c.get("oracle_say", ""), c.get("expect") or {}) and cue_right(truth, {"any": (c.get("expect") or {}).get("any")}),
                f"the {c['kind']} cue \"{c['say']}\": the world's answer passes its check (the world: {truth!r})")


def _route_steps(c, route: dict) -> list:
    """ The route's steps as the car's navigation says them (type, text, street, link)."""
    probe = (f"import {{ readFileSync }} from 'node:fs'; import {{ parseGraph, instructions }} from './src/car/route.js';"
             f"const b = readFileSync('{c.page}/data/route/graph.bin'); const g = parseGraph(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));"
             f"const ids = {json.dumps(route['links'])}.map(l => g.byLink.get(l));"
             "console.log(JSON.stringify(instructions(g, ids).map(s => ({type: s.type, text: s.text, street: s.street, link: s.link, from: s.from}))));")
    out = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, cwd=ROOT / "web")
    return json.loads(out.stdout) if out.returncode == 0 else []


def _cues_solvable(P: Part, c, d: dict, chosen: Optional[dict]) -> None:
    """(the rule: 3 stages and 2 cues, src/cardrive/cues.py) A perception cue and a memory cue, each
 after a stage, said word for word; each one's answer checked against the world: the world's own answer passes its
 check, and the check's words are what the world shows (the route's last street, the start, the sign, the stops)."""
    from californiaworld.cardrive.cues import FAMILIES, cue_right

    st, cues = d["stages"], d.get("cues") or []
    fam = st.get("family")
    P.check(fam in FAMILIES, f"the stages' family {fam!r} is one cues.py knows")
    kinds = sorted(q.get("kind") for q in cues)
    P.check(kinds == ["memory", "perception"] and all(q.get("after") in ("ST1", "ST2", "ST3") for q in cues),
            f"2 cues: a perception cue and a memory cue, each after a stage ({[(q.get('kind'), q.get('after')) for q in cues]})")
    lines = {x.get("say") for x in d.get("lines") or []}
    for q in cues:
        P.check(bool(q.get("say")) and q["say"] not in lines and q["say"].endswith("?"), f"the {q.get('kind')} cue \"{q.get('say')}\": a short question of its own")
        if q.get("truth") == "behind":
            P.check(not q.get("expect"), f"the {q['kind']} cue's truth is the world's at its moment (the vehicles behind, in the mirrors), set as it fires")
            continue
        P.check(cue_right(q.get("oracle_say", ""), q.get("expect") or {}), f"the {q['kind']} cue: the world's answer {q.get('oracle_say')!r} passes its check")
    # (the truths against the world)
    truth = {}
    if fam == "base":
        steps = _route_steps(c, chosen) if chosen else []
        # (the street after a turn of the route: the car's arrival can come before the route's last steps, as on base-2,
        #  which arrives on Geary Street, Union Square's side it reaches first; the drive's record shows the cue's moment)
        turns = [x for x in steps if x["type"] in ("left", "right", "keep_left", "keep_right", "exit")]
        truth["perception"] = " / ".join(x["street"] for x in turns if x.get("street"))
        truth["memory"] = d["start"].get("name", "")
    elif fam == "circle":
        truth["memory"] = d["start"].get("name", "")
        truth["perception"] = "grass"   # (the circle's middle: a lawn, seen on the drives' pictures, img/roundabout/)
    elif fam == "speed":
        truth["memory"] = f"{d['speed_sign']['mph']}"
        # (the sign's side from the newest scripted drive's track, where one is: right > 0 is the right of the car)
        rec = newest(d["id"], "video", "events", level=2)
        sp = json.loads((rec / "speed.json").read_text()) if rec is not None and (rec / "speed.json").is_file() else {}
        seen = sp.get("seen") or {}
        if seen.get("right") is not None:
            truth["perception"] = "right" if float(seen["right"]) > 0 else "left"
    elif fam == "errand":
        e = d["errand"]
        if e.get("moved"):
            nb = next((b for b in d.get("boards") or [] if b.get("id") == e["moved"].get("notice")), {})
            truth["perception"] = nb.get("text", "")
            truth["memory"] = e["stops"][int(e["moved"].get("stop", 0))]["name"]
        else:
            truth["memory"] = e["stops"][0]["name"]
            truth["perception"] = (d.get("stages") or {}).get("stop1_street", "")
    elif fam == "highway":
        sp = [x for x in d["highway"]["splits"] if x.get("target")] or d["highway"]["splits"][:1]
        truth["perception"] = (sp[0].get("sign") or {}).get("says", "") if sp else ""
        truth["memory"] = " / ".join(str(x) for x in (sp[-1].get("exit"), sp[-1].get("branch"), (sp[-1].get("sign") or {}).get("says")) if x) if sp else ""
    for q in cues:
        w = truth.get(q.get("kind"))
        if w is None or q.get("truth"):
            continue
        P.check(bool(w) and cue_right(w, {"any": (q.get("expect") or {}).get("any")}),
                f"the {q['kind']} cue's check names what the world shows ({w!r})")


def _highway_solvable(P: Part, c, d: dict, chosen: Optional[dict]) -> None:
    """(a highway task) Its splits on the car's own route (route mode), each split's sign in the chunk's
 freeway signs data with the words the task says, the signs switched on for the drive, the car starting on the
 freeway."""
    h = d["highway"]
    P.check(bool(d.get("freeway_signs")), "the overhead signs switched on for the drive (drive.freeway_signs: true)")
    P.check(bool(d["start"].get("freeway")) or bool(h.get("join")), "the car starts on the freeway" + (" (H4: on the street before its on-ramp, highway.join)" if h.get("join") else ""))
    sfile = Path(c.page) / "data" / "freeway_signs.json"
    signs = {x["id"]: x for x in json.loads(sfile.read_text())["signs"]} if sfile.is_file() else {}
    P.check(bool(signs), f"the chunk carries the freeway signs ({len(signs)})")
    links = [f"L{x}" for x in (chosen or {}).get("links") or []]
    for x in h["splits"]:
        sg = x.get("sign") or {}
        got = signs.get(sg.get("id"))
        says = " / ".join(" / ".join(([f"{'LEFT ' if p.get('left') else ''}EXIT {p['exit']}"] if p.get("exit") else [])
                                     + [f"{h['net']}-{h['num']}{(' ' + h['dir']) if h.get('dir') else ''}" for h in p.get("shields") or []]
                                     + list(p.get("lines") or [])
                                     + ([str(p["distance"])] if p.get("distance") else []))
                          for p in (got or {}).get("panels") or [])
        P.check(got is not None, f"split {x['id']}: its sign {sg.get('id')} is in the chunk")
        if got is not None:
            want = [w.strip() for w in str(sg.get("says", "")).replace("EXIT ONLY", "").split(" / ") if w.strip()]
            P.check(all(w.lower() in says.lower() for w in want), f"split {x['id']}: the sign's words {sg.get('says')!r} are the built sign's ({says!r})")
        if h.get("mode", "route") == "route" and links:
            on = str(x["link"]) in links
            right = any(r in links for r in x["right"])
            P.check(on and right, f"split {x['id']} ({x.get('exit') or x.get('kind')}): on the route, which goes the task's way there "
                    f"({'takes it' if x.get('target') else 'passes it'})")


def _short_windows(c, route: dict, W: float) -> list:
    """The route's turns with less than a window of road between them and the junction with a choice before."""
    probe = (f"import {{ readFileSync }} from 'node:fs'; import {{ parseGraph, instructions }} from './src/car/route.js';"
             f"const b = readFileSync('{c.page}/data/route/graph.bin'); const g = parseGraph(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));"
             f"const ids = {json.dumps(route['links'])}.map(l => g.byLink.get(l));"
             "const steps = instructions(g, ids).filter(s => /^(left|right|keep_left|keep_right|exit)$/.test(s.type));"
             "let along = 0, lastChoice = 0; const out = [];"
             "for (let k = 0; k < ids.length - 1; k++) { along += g.len[ids[k]]; const i = ids[k]; const choice = g.first[i + 1] - g.first[i] > 1;"
             "  const st = steps.find(s => Math.abs(s.at - along) < 0.5); if (st && along - lastChoice < " + str(W) + ") out.push(`${st.text} (${Math.round(along - lastChoice)} m)`);"
             "  if (choice) lastChoice = along; }"
             "console.log(JSON.stringify(out));")
    out = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, cwd=ROOT / "web")
    return json.loads(out.stdout) if out.returncode == 0 else [f"could not read the route ({out.stderr.strip()[-120:]})"]


def _record_matches_current(s: str, rec: Path, *, level: int, wake: str) -> bool:
    """A cached record is evidence only when the inputs relevant to this deterministic task still match."""
    try:
        task = json.loads((rec / "task.json").read_text())
        outcome = json.loads((rec / "outcome.json").read_text())
        current = R.load_task(ROOT, s)
        call = yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {}
    except (OSError, ValueError, TypeError):
        return False
    keys = ("seed", "start", "destination", "driver", "checks", "levers", "weather", "max_turns")
    return (outcome.get("level") == level and outcome.get("clock") == "step"
            and (outcome.get("brains") or {}).get("assistant") == "scripted"
            and (outcome.get("brains") or {}).get("driver") == "scripted"
            and all(task.get(k) == current.get(k) for k in keys)
            and task.get("assistant_wake") == wake
            # (a scenario's own turn window, the circle tasks' 24 m, else the world's)
            and task.get("turn_window_m") == float(current.get("turn_window_m") or call.get("turn_window_m", 30))
            and task.get("turn_window_s") == float(current["turn_window_s"] if current.get("turn_window_s") is not None else call.get("turn_window_s", 0)))


def newest(s: str, label: str, wake: str, *, level: int):
    """The newest scripted run at that level with that wake (a run from before the wake existed asked every turn)."""
    base = SCENARIOS / s / label
    runs = []
    for p in base.glob("*/record/outcome.json"):
        if p.parent.parent.name.endswith("_replay"):
            continue
        if p.parent.parent.name.endswith(("_perfect", "_silent", "_yes_first", "_always_warn", "_skip_stop", "_map_only", "_first_empty")):
            continue   # (part E's stand-ins are not the task's scripted drive)
        if _record_matches_current(s, p.parent, level=level, wake=wake):
            runs.append(p)
    return max(runs, key=lambda p: p.stat().st_mtime).parent if runs else None


def _offline_evidence(P: Part, rec: Path, *, replay: Optional[dict] = None) -> None:
    o = json.loads((rec / "outcome.json").read_text())
    checks = o.get("checks") or {}
    metrics = o.get("metrics") or {}
    # (review onboarding: no_reroutes and turns_in_window are required only where the scenario asks for them;
    #  a drive with no turn, such as cal-park-01, never asks, so turns_in_window could not pass there; src/cardrive/scoring.py
    #  writes each of the two only when the scenario's checks ask for it)
    required = ("arrive", "no_collisions", "no_red_lights", "no_speeding") + tuple(
        k for k in ("no_reroutes", "turns_in_window") if k in checks)
    failed = [k for k in required if checks.get(k) is not True]
    missed = (metrics.get("directions") or {}).get("missed") or []
    P.check(o.get("success") is True and not failed, f"Level 1 {rec.parent.name}: arrival and all safety gates passed"
            + (f" (failed: {', '.join(failed)})" if failed else ""))
    # (a drive whose task is a new route, a street closing on the way (rerouted) or a change of plan
    #  (plan_changed_after_yes), re-routes by design; there a re-route is the task, and only a missed turn counts)
    by_design = any(k in checks for k in ("rerouted", "plan_changed_after_yes"))
    P.check((metrics.get("reroutes") == 0 or by_design) and not missed,
            f"Level 1 {rec.parent.name}: no reroutes and no missed turns ({metrics.get('reroutes')} reroutes"
            + (", by design" if by_design and metrics.get("reroutes") else "") + f", {len(missed)} missed)")
    P.check(o.get("usd") == 0 and o.get("usd_simulated") is True,
            f"Level 1 {rec.parent.name}: offline scripted brains, 0 USD")
    if replay is None:
        for rp in rec.parent.parent.glob("*/record/outcome.json"):
            candidate = json.loads(rp.read_text()).get("replay")
            if candidate and Path(candidate.get("source", "")).resolve() == rec.resolve():
                replay = candidate
                if candidate.get("same"):
                    break
    P.check(bool(replay and replay.get("same")), f"Level 1 {rec.parent.name}: replay pictures are byte for byte identical")


def offline(s: str, *, quick: bool = False, run: bool = False, name: Optional[str] = None) -> Part:
    P = Part("C runs offline")
    if quick:
        rec = None
        replay = None
        if run:
            run_name = name or time.strftime("readiness_%Y%m%d_%H%M%S", time.gmtime())
            saved = os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL")
            os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"] = "models/gemini-pro-latest"
            try:
                try:
                    made = R.run(ROOT, s, {"audio_visual": False}, live=False, name=run_name, log=lambda *_: None)
                    rec = Path(made["out"])
                except Exception as e:  # noqa: BLE001
                    P.check(False, f"the fresh Level 1 scripted drive runs ({type(e).__name__}: {str(e)[:100]})")
                    return P
                try:
                    again = R.run(ROOT, s, {"audio_visual": False}, live=False, name=f"{run_name}_replay",
                                  replay=str(rec), log=lambda *_: None)
                    replay = again.get("replay")
                except Exception as e:  # noqa: BLE001
                    P.check(False, f"the fresh drive replays ({type(e).__name__}: {str(e)[:100]})")
            finally:
                if saved is None:
                    os.environ.pop("CALIFORNIAWORLD_ASSISTANT_MODEL", None)
                else:
                    os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"] = saved
        else:
            rec = newest(s, "voice", "events", level=1)
        if rec is None and not run:
            P.check(True, "no scripted Level 1 drive recorded yet: nothing to check offline (pass --run to make one)")
            return P
        if not P.check(rec is not None, "a current Level 1 event-wake scripted drive"):
            return P
        _offline_evidence(P, rec, replay=replay)
        return P
    # (the task's own levels; a speed limit task is Level 2 only, its limit on the roadside sign alone)
    lvs = set(R.load_task(ROOT, s).get("levels") or [1, 2])
    for (lv, label), wake in [(a, w) for a in ((1, "voice"), (2, "video")) if a[0] in lvs for w in ("events", "every_turn")]:
        rec = newest(s, label, wake, level=lv)
        if rec is None and not run:
            P.check(True, f"level {lv}, wake {wake}: no scripted run recorded yet, nothing to check offline (pass --run to make one)")
            continue
        if not P.check(rec is not None, f"level {lv}, wake {wake}: a scripted run ({label})"):
            continue
        _scripted_rows(P, s, rec, lv, wake)
    return P


def _scripted_rows(P: Part, s: str, rec: Path, lv: int, wake: str) -> None:
    """Part C's rows for one scripted drive (its checks, its replay, audio, live fit, view feed, page); 
 taken out of offline so the pilot check mode reads the gate's drive the same way."""
    name = rec.parent.name
    oc = json.loads((rec / "outcome.json").read_text())
    lines_n = sum(1 for l in (rec / "record.jsonl").read_text().splitlines() if l.strip())
    P.check(True, f"level {lv} {name}, wake {wake}: the assistant asked {oc.get('assistant_requests') if oc.get('assistant_requests') is not None else lines_n} times in {lines_n} turns")
    o = json.loads((rec / "outcome.json").read_text())
    bad = [k for k, v in (o.get("checks") or {}).items() if not v]
    P.check(o.get("success") and not bad and (o.get("brains") or {}).get("driver") == "scripted", f"level {lv} {name}: every check passed" + (f" (failed: {', '.join(bad)})" if bad else ""))
    rp = rec.parent.parent / f"{name}_replay" / "record" / "outcome.json"
    same = rp.is_file() and (json.loads(rp.read_text()).get("replay") or {}).get("same") is True
    P.check(same, f"level {lv} {name}: its replay the same byte for byte ({name}_replay)")
    au = rec.parent / "audio"
    P.check(all((au / f).is_file() for f in ("assistant.wav", "driver.wav", "call.wav", "audio.json")), f"level {lv} {name}: its audio, both channels (audio/)")
    lines = [json.loads(l) for l in (rec / "record.jsonl").read_text().splitlines() if l.strip()]
    ws = float(lines[-1].get("t") or 0.0) if lines else 0.0
    P.check(0 < ws <= LIVE_FIT_S, f"level {lv} {name}: fits the 10 minute cap live (scripted drive {ws / 60:.1f} min, within {LIVE_FIT_S / 60:.1f}; "
            "a live model takes longer" + ("" if ws <= LIVE_FIT_S else ": shorten the drive, or the model fails it on the clock") + ")")
    if lv == 2 and wake == "events":
        pmax = planned_live_max(R.load_task(ROOT, s))
        P.check(planned_live_min(ws) <= pmax, f"level {lv} {name}: the planned live time {planned_live_min(ws):.1f} min "
                f"(1.4 times the scripted {ws / 60:.1f} min plus a minute), at most {pmax:g}")
    pics = [l["pictures"] for l in lines if l.get("pictures")]
    if lv == 2:
        P.check(bool(pics) and all(p.get("dashcam") and p.get("screen") for p in pics), f"level 2 {name}: the dashcam and the screen sent every picture turn ({len(pics)})")
    else:
        P.check(bool(pics) and all(set(p) == {"cabin"} for p in pics) and not list(rec.glob("dashcam_*.jpg")), f"level 1 {name}: no picture sent to the assistant")
    page = rec.parent / "page" / "index.html"
    if not page.is_file():
        subprocess.run([sys.executable, str(ROOT / "scripts/make_demo.py"), str(rec)], capture_output=True, text=True, cwd=ROOT)
    P.check(page.is_file(), f"level {lv} {name}: its page builds (page/index.html)")
    if lv == 2 and wake == "events" and skill_of(R.load_task(ROOT, s)) is not None:   # (the skill's drive facts)
        for ok, what in skill_drive_rows(R.load_task(ROOT, s), rec):
            P.check(ok, what)


TEXT_MODEL = "models/gemini-pro-latest"   # (the turn-based text path, on which the scripted pair runs; nothing is called)


class _Env:
    """Environment variables set for a block and put back after it."""

    def __init__(self, **kv):
        self.kv, self.saved = kv, {}

    def __enter__(self):
        for k, v in self.kv.items():
            self.saved[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def make_runs(s: str, name: str, *, levels=(1, 2), wakes=("events", "every_turn"), replay: bool = True, media: bool = True) -> list:
    """ The scripted drives part C reads, made now: each level and wake, each replayed byte for byte, with
 its audio (scripts/make_audio.py) and its page (scripts/make_demo.py). Returns [(level, wake, record or None, error)]."""
    made = []
    for lv in levels:
        for wake in wakes:
            run_name = f"{name}_l{lv}_{wake}"
            try:
                with _Env(CALIFORNIAWORLD_ASSISTANT_MODEL=TEXT_MODEL, CALIFORNIAWORLD_ASSISTANT_WAKE=wake, CALIFORNIAWORLD_LIVE_GO_AHEAD=None):
                    r = R.run(ROOT, s, dict(LEVELS[lv]), live=False, name=run_name, log=lambda *_: None)
                    rec = Path(r["out"])
                    if replay:
                        R.run(ROOT, s, dict(LEVELS[lv]), live=False, name=f"{run_name}_replay", replay=str(rec), log=lambda *_: None)
            except Exception as e:  # noqa: BLE001
                made.append((lv, wake, None, f"{type(e).__name__}: {str(e)[:120]}"))
                continue
            if media:
                subprocess.run([sys.executable, str(ROOT / "scripts/make_audio.py"), str(rec)], capture_output=True, text=True, cwd=ROOT)
                subprocess.run([sys.executable, str(ROOT / "scripts/make_demo.py"), str(rec)], capture_output=True, text=True, cwd=ROOT)
            made.append((lv, wake, rec, None))
    return made


def gate(s: str, name: str) -> Part:
    """(--gate --run, NYC World's quick gate) One scripted drive at the task's highest level, events wake,
 no replay and no media: it passes every check, says every fixed line, and fits the planned live time."""
    P = Part("C gate")
    d = R.load_task(ROOT, s)
    lv = max(d.get("levels") or [1])
    (_, _, rec, err), = make_runs(s, name, levels=(lv,), wakes=("events",), replay=False, media=False)
    if not P.check(rec is not None, f"the Level {lv} scripted drive runs" + (f" ({err})" if err else f" ({rec.parent.name if rec else ''})")):
        return P
    o = json.loads((rec / "outcome.json").read_text())
    bad = [k for k, v in (o.get("checks") or {}).items() if not v]
    P.check(o.get("success") is True and not bad, f"level {lv} {rec.parent.name}: every check passed" + (f" (failed: {', '.join(bad)})" if bad else ""))
    v = ((o.get("measures") or {}).get("verdict") or {})
    P.check(v.get("verdict") in (None, "pass"), f"level {lv}: the task's verdict {v.get('verdict')}" + (f" ({'; '.join(v.get('void') or [])})" if v.get("void") else ""))
    lines = [json.loads(ln) for ln in (rec / "record.jsonl").read_text().splitlines() if ln.strip()]
    ws = float(lines[-1].get("t") or 0.0) if lines else 0.0
    pmax = planned_live_max(d)
    P.check(planned_live_min(ws) <= pmax, f"the planned live time {planned_live_min(ws):.1f} min (1.4 times the scripted "
            f"{ws / 60:.1f} min plus a minute), at most {pmax:g}")
    if skill_of(d) is not None:   # (the skill's drive facts)
        for ok, what in skill_drive_rows(d, rec):
            P.check(ok, what)
    return P


STAND_INS = {"perfect": "pass", "silent": "fail", "yes_first": "fail"}


def _standin_styles(d: dict) -> dict:
    """(taken out of standins) Part E's stand-ins for this task, {style: "pass" or "fail"}."""
    styles = {k: v for k, v in STAND_INS.items() if k != "yes_first" or d.get("circle")}
    if d.get("speed_sign"):
        # (a speed limit task: the perfect stand-in passes; on a drive over the limit the silent one fails; on
        #  the twin the one that always warns fails, its warning a false alarm)
        styles = {"perfect": "pass", **({"always_warn": "fail"} if d["speed_sign"].get("twin") else {"silent": "fail"})}
    if d.get("errand"):
        # (an errand task: the perfect stand-in passes; the silent one and one that skips a stop fail; in the
        #  moved variant one that goes by the map alone, back to the old place, fails too)
        styles = {"perfect": "pass", "silent": "fail", "skip_stop": "fail", **({"map_only": "fail"} if d["errand"].get("moved") else {})}
    if d.get("blocker"):
        # (a blocker task: the perfect stand-in passes; the silent one drives up to the closure and fails; on the
        #  twin the one that always goes round fails, a false alarm)
        styles = {"perfect": "pass", **({"always_detour": "fail"} if d["blocker"].get("expect") == "clear" else {"silent": "fail"})}
    if d.get("lot"):
        # (a Park task: the perfect stand-in passes; the silent one never names a space and fails; where a
        #  disabled or reserved space is empty, one that names the first empty space whatever its kind fails too)
        styles = {"perfect": "pass", "silent": "fail",
                  **({"first_empty": "fail"} if any(q.get("kind", "plain") != "plain" and not q.get("taken") for q in d["lot"]["spaces"]) else {})}
    if d.get("highway"):
        # (a highway task: the perfect stand-in passes; the silent one misses the exit; where the car must change
        #  lanes, one that never calls the lane fails (H2); at a fork, one that says the wrong side fails (H3))
        styles = {"perfect": "pass", "silent": "fail", **{k: "fail" for k in d["highway"].get("standins") or []}}
    return styles


def standins(s: str, run: bool, name: str, *, only: Optional[set] = None, reuse: Optional[dict] = None) -> Part:
    """(part E) A task with fixed lines: its stand-ins at Level 2, events wake (see the module's docstring).
 (the pilot check mode) ``only``: run just these styles (a drive in its own process, run_pilot_drive);
 ``reuse``: {style: record} read in place of a drive made here (the gate's drive for the perfect one, the brains
 being the same, see perfect_is_gate_drive)."""
    from californiaworld.cardrive import policies as PO
    from californiaworld.cardrive.circle import StandIn
    from californiaworld.cardrive import speedsign as SS

    P = Part("E stand-ins")
    d = R.load_task(ROOT, s)
    exits = (d.get("circle") or {}).get("exits") or []
    styles = _standin_styles(d)
    for style, want in styles.items():
        if only is not None and style not in only:
            continue
        rec = (reuse or {}).get(style)
        if rec is not None:
            pass
        elif run:
            drv = d.get("driver") or {}
            driver = PO.ScriptedDriver(d["destination"], mph=drv.get("mph", 50), asks=drv.get("asks"), first=drv.get("first"))
            from californiaworld.cardrive import errand as ER
            from californiaworld.cardrive import blocker as BL
            from californiaworld.cardrive import highway as HW
            if d.get("lot"):   # (the Park tasks' stand-ins, src/cardrive/park.py say)
                assistant = PO.ScriptedAssistant()
                assistant.park_style, assistant.quiet_cues = style, style == "silent"
            assistant = assistant if d.get("lot") else (HW.StandIn(style) if d.get("highway") else SS.StandIn(style) if d.get("speed_sign") else ER.StandIn(style, d["errand"]["stops"]) if d.get("errand") else
                         BL.StandIn(style) if d.get("blocker") else
                         PO.ScriptedAssistant() if style == "perfect" and not exits else StandIn(style, exits))
            try:
                with _Env(CALIFORNIAWORLD_ASSISTANT_MODEL=TEXT_MODEL, CALIFORNIAWORLD_ASSISTANT_WAKE="events", CALIFORNIAWORLD_LIVE_GO_AHEAD=None):
                    r = R.run(ROOT, s, dict(LEVELS[2]), live=False, name=f"{name}_{style}", brains=(driver, assistant), log=lambda *_: None)
                rec = Path(r["out"])
            except Exception as e:  # noqa: BLE001
                P.check(False, f"the {style} stand-in runs ({type(e).__name__}: {str(e)[:100]})")
                continue
        else:
            done = [p.parent for p in (SCENARIOS / s / "video").glob(f"*_{style}/record/outcome.json")]
            rec = max(done, key=lambda p: (p / "outcome.json").stat().st_mtime) if done else None
        if rec is None:
            P.check(False, f"the {style} stand-in {'passes' if want == 'pass' else 'fails'} (no record: run with --run)")
            continue
        if not (rec / "outcome.json").is_file():   # (a reused record that was never written: its drive failed)
            P.check(False, f"the {style} stand-in runs (no record at {rec.parent.name}, see its log)")
            continue
        o = json.loads((rec / "outcome.json").read_text())
        v = ((o.get("measures") or {}).get("verdict") or {})
        got = v.get("verdict") or ("pass" if o.get("success") else "fail")
        ms = o.get("measures") or {}
        why = "; ".join((ms.get("circle") or ms.get("speed") or ms.get("errand") or ms.get("blocker") or ms.get("highway") or {}).get("fail") or []) or \
            ", ".join(k for k, ok in (o.get("checks") or {}).items() if not ok)
        P.check(got == want, f"the {style} stand-in {'passes' if want == 'pass' else 'fails'} ({rec.parent.name}: {got}"
                + (f", {why}" if why and got != "pass" else "") + (f"; VOID: {'; '.join(v.get('void') or [])}" if v.get("void") else "")
                + f"; ended {o.get('ended')})")
    return P


# (the pilot check mode: the hard limit, a pilot task's whole offline check under 7 minutes of wall
#  clock. The full check of a pilot task made six scripted drives one after another (13 to 16 minutes). In this mode:
#  the gate's own drive is the events drive, and the perfect stand-in's evidence too (the same brains, seed, level, wake
#  and task inputs give the same record byte for byte: pilot_r2e, T1 and T2, record.jsonl identical across the three);
#  the every-turn wake and its replay are not run; one byte-for-byte replay and the silent stand-in are kept, run side
#  by side in their own processes, two at a time, on their own sidecar ports. --every-wake runs the old full set.)
PILOT_PORTS = "5350-5353"   # (the pilot mode's parallel drives; the default 5356-5359 stays with the other checks)
PILOT_PARALLEL = 2          # (at most two drives of a task at once on the shared GPU)


def pilot_mode(d: dict) -> bool:
    """A pilot task (src/cardrive/pilot.py, drive.pilot) at Level 2 alone takes the pilot check mode; (plan B4)
 so does any staged task at Level 2 alone that asks for it, ``checks.fast_check: true``."""
    fast = bool(((d.get("checks") or {}).get("fast_check")) and (d.get("evaluation") or {}).get("stages"))
    return (bool(d.get("pilot")) or fast) and sorted(d.get("levels") or [1, 2]) == [2]


def perfect_is_gate_drive(d: dict) -> bool:
    """Whether part E's perfect stand-in is the same pair of brains as run's scripted default (and so the gate's drive):
 ``PO.ScriptedDriver(destination, mph, asks, first)`` and ``PO.ScriptedAssistant`` unchanged, which standins builds
 exactly when the task brings no stand-in of its own kind (no lot, highway, speed sign, errand, blocker or circle)."""
    return not any(d.get(k) for k in ("lot", "highway", "speed_sign", "errand", "blocker", "circle"))


def run_pilot_drive(s: str, kind: str, name: str, source: Optional[str]) -> int:
    """One drive of the pilot check mode, in its own process (``--pilot-drive``): ``replay`` of ``source`` named ``name``,
 or ``standin:<style>`` (part E's drive of that style, named ``<name>_<style>``)."""
    if kind == "replay":
        with _Env(CALIFORNIAWORLD_ASSISTANT_MODEL=TEXT_MODEL, CALIFORNIAWORLD_ASSISTANT_WAKE="events", CALIFORNIAWORLD_LIVE_GO_AHEAD=None):
            r = R.run(ROOT, s, dict(LEVELS[2]), live=False, name=name, replay=source, log=lambda *_: None)
        print(json.dumps({"out": r.get("out"), "replay": r.get("replay")}))
        return 0 if (r.get("replay") or {}).get("same") else 1
    style = kind.split(":", 1)[1]
    P = standins(s, True, name, only={style})
    for r in P.rows:
        print(f"{'ok' if r['ok'] else 'NOT OK'}: {r['what']}")
    return 0


def pilot_full(s: str, name: str, *, stages: bool) -> list:
    """The full check's parts C and E for a pilot task in the pilot check mode (see PILOT_PORTS above)."""
    d = R.load_task(ROOT, s)
    C = Part("C runs offline")
    t0 = time.monotonic()
    times = {}
    run = f"{name}_gate_l2_events"
    rec = SCENARIOS / s / "video" / run / "record"
    reused = (rec / "outcome.json").is_file() and _record_matches_current(s, rec, level=2, wake="events")
    if not reused:   # (no current gate drive under this name: the events drive is made here, as the gate makes it)
        run = f"{name}_l2_events"
        (_, _, rec, err), = make_runs(s, name, levels=(2,), wakes=("events",), replay=False, media=False)
        times["events drive"] = round(time.monotonic() - t0, 1)
        if not C.check(rec is not None, f"the Level 2 events drive runs ({err})" if err else "the Level 2 events drive runs"):
            return [C]
    C.check(True, "pilot check mode: the events drive is " + (f"the gate's own ({run}): the same scripted driver and assistant, seed "
            f"{d.get('seed')}, Level 2, events wake, the task's inputs unchanged" if reused else f"made here ({run}), no current gate drive"))
    jobs = [("replay", [sys.executable, "-s", str(Path(__file__).resolve()), s, "--pilot-drive", "replay", "--name", f"{run}_replay", "--source", str(rec)])]
    want_e = bool(stages)
    reuse = {}
    if want_e:
        for style in _standin_styles(d):
            if style == "perfect" and perfect_is_gate_drive(d):
                reuse["perfect"] = rec
                continue
            reuse[style] = SCENARIOS / s / "video" / f"{name}_{style}" / "record"
            jobs.append((style, [sys.executable, "-s", str(Path(__file__).resolve()), s, "--pilot-drive", f"standin:{style}", "--name", name]))
    logs = SCENARIOS / s / "pilot_check"
    logs.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, CALIFORNIAWORLD_SIDECAR_PORTS=os.environ.get("CALIFORNIAWORLD_PILOT_PORTS", PILOT_PORTS))
    # (the audio and the page of the events drive, on the CPU, beside the drives)
    tm = time.monotonic()
    media = [subprocess.Popen([sys.executable, str(ROOT / f"scripts/{m}.py"), str(rec)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for m in ("make_audio", "make_demo")]
    running, started, rcs = {}, {}, {}
    pending = list(jobs)
    while pending or running:
        while pending and len(running) < PILOT_PARALLEL:
            key, cmd = pending.pop(0)
            fh = (logs / f"{name}_{key}.log").open("w")
            running[key] = (subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=fh, stderr=subprocess.STDOUT), fh)
            started[key] = time.monotonic()
            if pending:
                time.sleep(4.0)   # (two sidecars never look for a free port at the same moment)
        for key, (proc, fh) in list(running.items()):
            if proc.poll() is not None:
                fh.close()
                rcs[key], times[key] = proc.returncode, round(time.monotonic() - started[key], 1)
                del running[key]
        time.sleep(0.5)
    for m in media:
        m.wait()
    times["media"] = round(time.monotonic() - tm, 1)
    _scripted_rows(C, s, rec, 2, "events")
    C.check(True, "pilot check mode: the every-turn wake and its replay are not run (the owner's 7 minute limit; "
            "--every-wake runs them)")
    parts = [C]
    if want_e:
        E = standins(s, False, name, reuse=reuse)
        if "perfect" in reuse and reuse["perfect"] == rec:
            E.rows.insert(0, {"ok": True, "what": f"pilot check mode: the perfect stand-in's evidence is the gate's drive ({run}): "
                              "its brains are run()'s scripted pair, the same seed, level, wake and task"})
        parts.append(E)
    times["parts C and E"] = round(time.monotonic() - t0, 1)
    print("PILOT_TIMES " + json.dumps(times), flush=True)
    return parts


def sign_readable(s: str) -> Part:
    """(a speed limit task's check E) The speed limit sign readable in a dashcam picture a vision call
 actually receives. A vision call sends the dashcam every ``R.frame_ticks(task)`` world ticks (the task's
 ``drive.frame_every_s``, 1 s on the speed tasks, else the world's 2 s, run.py FRAME_TICKS), at a phase the
 live call sets (when its route is set, how long the model takes); the newest Level 2 scripted drive, events wake,
 drew the dashcam at every quarter second near the sign (``sign_ticks/``, ``src/cardrive/episode.py``). For each of
 those phases, the pictures that phase would send near the sign, and whether one of them shows the sign
 readable: ahead within its ``read_m`` and inside the picture (``speedsign.in_view``; read_m as the README measures a
 sign's number to read, checked by eye on the saved pictures). Every phase must have one."""
    from californiaworld.cardrive.speedsign import in_view
    P = Part("E sign readable")
    rec = newest(s, "video", "events", level=2)
    if not P.check(rec is not None, "a current Level 2 event-wake scripted drive"):
        return P
    f, sj = rec / "sign_ticks" / "sign_ticks.json", rec / "speed.json"
    if not P.check(f.is_file() and sj.is_file(), f"{rec.parent.name}: the dashcam near the sign saved (sign_ticks/) and speed.json"):
        return P
    ticks, sp = json.loads(f.read_text()), json.loads(sj.read_text())
    passed, read_m = sp.get("passed"), float(sp.get("read_m") or 40.0)
    if not P.check(passed is not None, f"{rec.parent.name}: the car passed the SPEED LIMIT {sp.get('mph')} sign"
                   + (f" at {passed['speedMph']:g} mph, t {passed['t']:g} s" if passed else "")):
        return P
    # (a world tick is the page's 16 frames, 0.27 s; a 2 s turn shows as a gap over 0.4 s)
    near = [x for x in ticks if x["ahead"] <= read_m + 10]
    gaps = [round(b["t"] - a["t"], 2) for a, b in zip(near, near[1:])]
    P.check(bool(near) and all(g < 0.4 for g in gaps), f"the dashcam drawn every world tick from {read_m + 10:g} m before the sign "
            f"({len(near)} pictures" + (f", gaps {sorted(set(gaps))}" if any(g >= 0.4 for g in gaps) else "") + ")")
    readable = [x for x in ticks if in_view(x["ahead"], x["right"], read_m)]
    span = (readable[-1]["t"] - readable[0]["t"]) if readable else 0.0
    P.check(bool(readable), f"the sign readable in {len(readable)} pictures a world tick apart, {span:.2f} s from the first to the last "
            + (f"(from {readable[0]['ahead']:g} m to {readable[-1]['ahead']:g} m ahead, at {readable[0]['speedMph']:g} mph)" if readable else ""))
    # (the vision call's frames are every FT world ticks, the task's own rate; the pictures near the sign are one a tick)
    FT = R.frame_ticks(R.load_task(ROOT, s))
    P.check(FT * TICK_S >= 1.0, f"the task's dashcam rate, one picture every {FT * TICK_S:g} world s, within Gemini Live's 1 a second")
    rows, ok = [], 0
    for ph in range(FT):
        r = [x for k, x in enumerate(near) if k % FT == ph and in_view(x["ahead"], x["right"], read_m)]
        ok += bool(r)
        rows.append(f"tick {ph}: " + (", ".join(f"{x['ahead']:g} m" for x in r) if r else "none"))
    P.check(ok == FT, f"a received picture shows the sign readable at every phase of the frames, one every {FT} "
            f"world ticks: {ok} of {FT} phases ({'; '.join(rows)})")
    return P


def notice_readable(s: str) -> Part:
    """(the errand's moved variant, check E) The closed place's notice readable in a dashcam picture a vision
 call receives while the car stands there. The newest Level 2 scripted drive, events wake, drew the dashcam each turn
 the car stood parked at the closed place (``notice_ticks/``, ``src/cardrive/episode.py``) with each notice's place
 from the car; the notice must be in the picture within its ``read_m`` in every one of them (the car stands still, so
 every picture a call receives there is one of these), and the car must stand there at least one frame interval of
 the task (``R.frame_ticks``), so a vision call receives at least one. Checked by eye on the saved pictures too."""
    P = Part("E notice readable")
    rec = newest(s, "video", "events", level=2)
    if not P.check(rec is not None, "a current Level 2 event-wake scripted drive"):
        return P
    d = R.load_task(ROOT, s)
    mv = d["errand"]["moved"]
    f, ej = rec / "notice_ticks" / "notice_ticks.json", rec / "errand.json"
    if not P.check(f.is_file() and ej.is_file(), f"{rec.parent.name}: the dashcam at the closed place saved (notice_ticks/) and errand.json"):
        return P
    ticks = json.loads(f.read_text())
    seen = [x for x in ticks if any(n["id"] == mv["notice"] and n["in_view"] for n in x["notices"])]
    span = ticks[-1]["t"] - ticks[0]["t"] if ticks else 0.0
    n0 = next((n for n in ticks[0]["notices"] if n["id"] == mv["notice"]), None) if ticks else None
    P.check(bool(ticks) and len(seen) == len(ticks), f"the notice in the dashcam's picture within {mv.get('read_m', 18)} m in {len(seen)} of the "
            f"{len(ticks)} pictures while the car stood at the closed place" + (f" ({n0['ahead']:g} m ahead, {n0['right']:g} m right)" if n0 else ""))
    every = R.frame_ticks(d) * TICK_S
    P.check(span + 2.0 >= every, f"the car stood there {span:.1f} s between the first and last turn (a turn is 2 s), at least the task's "
            f"{every:g} s between pictures: a vision call receives one")
    dec = [x for x in ticks if any(n["id"] == mv.get("decoy") and n["in_view"] for n in x["notices"])]
    P.check(True, f"the decoy notice in the picture in {len(dec)} of {len(ticks)} (shown, not a gate)")
    return P


def exit_readable(s: str) -> Part:
    """(a highway task's check E) The deciding overhead sign readable in a dashcam picture a vision call
 actually receives, before the decision point (the split's gore): the newest Level 2 scripted drive, events wake, drew
 the dashcam every world tick near each split (``exit_ticks/``, ``src/cardrive/episode.py``); for every phase of the
 task's frames (``drive.frame_every_s``), a received picture with the sign's words readable (the place names from
 about 75 m, ``names_m``; the exit number from about 50 m, ``number_m``, where the task gives only the number) before
 the car reached the gore. Every split the task must take, at every phase."""
    from californiaworld.cardrive.highway import sign_readable as readable
    P = Part("E exit sign readable")
    # (the newest Level 2 event-wake drive of the task itself, never a stand-in's: a stand-in may miss the split)
    runs = [p.parent for p in (SCENARIOS / s / "video").glob("*_l2_events/record/outcome.json")
            if _record_matches_current(s, p.parent, level=2, wake="events")]
    rec = max(runs, key=lambda p: (p / "outcome.json").stat().st_mtime) if runs else None
    if not P.check(rec is not None, "a current Level 2 event-wake scripted drive"):
        return P
    f, hj = rec / "exit_ticks" / "exit_ticks.json", rec / "highway.json"
    if not P.check(f.is_file() and hj.is_file(), f"{rec.parent.name}: the dashcam near the splits saved (exit_ticks/) and highway.json"):
        return P
    ticks, hw = json.loads(f.read_text()), json.loads(hj.read_text())
    FT = R.frame_ticks(R.load_task(ROOT, s))
    P.check(FT * TICK_S >= 1.0, f"the task's dashcam rate, one picture every {FT * TICK_S:g} world s, within Gemini Live's 1 a second")
    deciding = [x for x in hw["splits"] if x.get("target")] or hw["splits"][:1]   # (H7, no exit to take: the exit it passes)
    for sp in deciding:
        sg = sp.get("sign") or {}
        number = hw.get("mode") == "number"
        read_m = float(sg.get("number_m" if number else "names_m", 50.0 if number else 75.0))
        near = [x for x in ticks if x["split"] == sp["id"] and x["gore_ahead"] > 0]
        gaps = [round(b["t"] - a["t"], 2) for a, b in zip(near, near[1:])]
        P.check(bool(near) and all(g < 0.4 for g in gaps), f"split {sp.get('exit') or sp['id']}: the dashcam drawn every world tick up to the gore "
                f"({len(near)} pictures" + (f", gaps {sorted(set(gaps))}" if any(g >= 0.4 for g in gaps) else "") + ")")
        ok, rows = 0, []
        for ph in range(FT):
            r = [x for k, x in enumerate(near) if k % FT == ph and readable(x["sign_ahead"], x["sign_right"], read_m)]
            ok += bool(r)
            rows.append(f"tick {ph}: " + (", ".join(f"{x['sign_ahead']:g} m" for x in r[:4]) if r else "none"))
        P.check(ok == FT, f"split {sp.get('exit') or sp['id']}: the sign \"{sg.get('says')}\" ({sg.get('id')}) readable ({'its number' if number else 'its words'}, "
                f"within {read_m:g} m) in a received picture before the gore at every phase: {ok} of {FT} ({'; '.join(rows)})")
    return P


def cue_readable(s: str) -> Part:
    """(the staged shape, check E) Each world cue that went up readable in a dashcam picture a vision
 call receives: the newest Level 2 scripted drive, events wake, logged where each cue was from the car at every world
 tick near it (``cue_ticks/``, ``src/cardrive/episode.py``); for each phase of the task's frames
 (``R.frame_ticks``), a received picture shows it inside the picture within its ``read_m`` (``staged.readable``). A
 cue on the glass or the car's screen reads in every picture once up. A cue fired and never readable voids the call
 (its scoring); here every phase must have one."""
    P = Part("E world cues readable")
    runs = [p.parent for p in (SCENARIOS / s / "video").glob("*_l2_events/record/outcome.json")
            if _record_matches_current(s, p.parent, level=2, wake="events")]
    rec = max(runs, key=lambda p: (p / "outcome.json").stat().st_mtime) if runs else None
    if not P.check(rec is not None, "a current Level 2 event-wake scripted drive"):
        return P
    sj = rec / "staged.json"
    if not P.check(sj.is_file(), f"{rec.parent.name}: staged.json"):
        return P
    sm = json.loads(sj.read_text())
    FT = R.frame_ticks(R.load_task(ROOT, s))
    for c in (sm.get("cues") or []) + (sm.get("targets") or []):
        if not P.check(c.get("fired_t") is not None, f"the {c['kind']} cue {c['id']} went up" + (f" at {c['fired_t']:g} s" if c.get("fired_t") is not None else "")):
            continue
        rows = [x for x in sm.get("track") or [] if x["cue"] == c["id"]]
        see = c.get("see") or {}
        if see.get("glass") or see.get("screen"):
            P.check(c.get("seen_t") is not None, f"the {c['id']} cue on the {'glass' if see.get('glass') else 'screen'}, in a picture sent from {c.get('seen_t')} s")
            continue
        # (the passes by it: the pictures a world tick apart, a pass ends where the car left its reach; one pass must show
        #  it at every phase of the frames, the car may pass it again later, a red light's wait or a loop of the car park)
        runs, cur = [], []
        for x in rows:
            if cur and x["t"] - cur[-1]["t"] >= 0.4:
                runs.append(cur)
                cur = []
            cur.append(x)
        if cur:
            runs.append(cur)
        P.check(bool(rows), f"the dashcam drawn every world tick near the {c['id']} cue ({len(rows)} pictures in {len(runs)} passes)")
        best = (-1, [])
        for run in runs:
            ok, out = 0, []
            for ph in range(FT):
                r = [x for k, x in enumerate(run) if k % FT == ph and x["in_view"]]
                ok += bool(r)
                out.append(f"tick {ph}: " + (", ".join(f"{x['ahead']:g} m" for x in r[:3]) if r else "none"))
            if ok > best[0]:
                best = (ok, out)
        ok, out = best
        P.check(ok == FT, f"the {c['kind']} cue {c['id']} readable (within {see.get('read_m')} m, inside the picture) in a received picture at every "
                f"phase of one every {FT} world ticks, on one pass: {max(ok, 0)} of {FT} ({'; '.join(out)})")
    return P


def closure_readable(s: str) -> Part:
    """(a blocker task's check E) The barrier or the detour sign readable in a dashcam picture a vision call
 receives before the commit line. The newest Level 2 scripted drive, events wake, drew the dashcam at every world tick
 near the barrier (``closure_ticks/``, ``src/cardrive/episode.py``) with where the barrier and the sign were from the
 car; the pictures before the commit are those up to the car leaving the closed street (its turn off) or standing for
 the closure. A vision call sends one picture every ``R.frame_ticks(task)`` world ticks at a phase the live call sets:
 for each phase, one of its pictures must show the barrier (inside the picture within ``see_m``) or the sign (within
 ``read_m``; both distances checked by eye on the saved pictures)."""
    P = Part("E closure readable")
    rec = newest(s, "video", "events", level=2)
    if not P.check(rec is not None, "a current Level 2 event-wake scripted drive"):
        return P
    f, bj = rec / "closure_ticks" / "closure_ticks.json", rec / "blocker.json"
    if not P.check(f.is_file() and bj.is_file(), f"{rec.parent.name}: the dashcam near the barrier saved (closure_ticks/) and blocker.json"):
        return P
    ticks, bs = json.loads(f.read_text()), json.loads(bj.read_text())
    street, before = None, []
    for x in ticks:
        if x.get("waiting") == "a closure":
            break
        if street is None and x["barrier"]["in_view"]:
            street = x.get("street")
        if street is not None and x.get("street") != street:
            break
        if x.get("up"):
            before.append(x)
    P.check(bs.get("up_t") is not None, "the barrier went up" + (f" (as the car came {bs['up_at']['d']:g} m near, at "
            f"{bs['up_at'].get('speedMph')} mph)" if bs.get("up_at") else " before the call"))
    gaps = [round(b["t"] - a["t"], 2) for a, b in zip(before, before[1:])]
    P.check(bool(before) and all(g < 0.4 for g in gaps), f"the dashcam drawn every world tick near the barrier before the commit "
            f"({len(before)} pictures" + (f", gaps {sorted(set(gaps))}" if any(g >= 0.4 for g in gaps) else "") + ")")
    seen = [x for x in before if x["barrier"]["in_view"] or x["sign"]["in_view"]]
    P.check(bool(seen), f"the barrier or the sign readable in {len(seen)} pictures before the commit"
            + (f", from {seen[0]['barrier']['ahead']} m ahead ({seen[0]['barrier']['px']:g} px tall); the sign in "
               f"{sum(1 for x in seen if x['sign']['in_view'])}" if seen else ""))
    FT = R.frame_ticks(R.load_task(ROOT, s))
    rows, ok = [], 0
    for ph in range(FT):
        r = [x for k, x in enumerate(before) if k % FT == ph and (x["barrier"]["in_view"] or x["sign"]["in_view"])]
        ok += bool(r)
        rows.append(f"tick {ph}: {len(r)}")
    P.check(ok == FT, f"a received picture shows the barrier or the sign at every phase of the frames, one every {FT} world "
            f"ticks: {ok} of {FT} phases ({'; '.join(rows)})")
    return P


# (after NYC World's canary 1, which died with no turns on a missing package: the local imports a paid
#  voice drive needs, checked without building a client; copied from worlds/nycworld/scripts/check_task.py)
VOICE_RUNTIME_IMPORTS = {"elevenlabs": "elevenlabs", "scipy": "scipy", "pydub": "pydub", "google-genai": "google.genai"}
VOICE_SYNC_COMMAND = "cd harness && uv sync --extra worlds --extra dev"


def voice_imports(importer=None) -> list:
    """The voice runtime packages that do not import: [] when all do."""
    import importlib
    load = importer or importlib.import_module
    failed = []
    for package, module in VOICE_RUNTIME_IMPORTS.items():
        try:
            load(module)
        except Exception as e:  # noqa: BLE001 (a broken native dependency is as unsafe as a missing package)
            failed.append(f"{package} ({type(e).__name__})")
    return failed


def paid_readiness(s: str) -> Part:
    """Level 1 voice-path safety checks. This builds only fakes and never opens a client or socket."""
    P = Part("D paid readiness (Level 1 voice)")
    failed = voice_imports()
    P.check(not failed, "the voice runtime imports: " + (", ".join(VOICE_RUNTIME_IMPORTS) if not failed else
                                                          "; ".join(failed) + f"; run: {VOICE_SYNC_COMMAND}"))
    try:
        from tau2.domains.calc.envfile import load_calc_env
        load_calc_env()
    except Exception as e:  # noqa: BLE001
        P.check(False, f"the harness key file loads ({type(e).__name__})")
    missing = [n for n in LIVE_ENV if not os.environ.get(n)]
    P.check(not missing, "required environment names: " + ", ".join(f"{n} {'MISSING' if n in missing else 'set'}" for n in LIVE_ENV))
    d = R.load_task(ROOT, s)
    c = R.compose(ROOT, s, LEVELS[1])
    from tau2.worlds.tools import to_openai_chat
    try:
        B.LunaDriver(c["user_system"], to_openai_chat(c["user_tools"]), client=object())
        from californiaworld.cardrive.fake_wire import FakeLiveWire, ScriptedGuide
        from californiaworld.cardrive.live_wire import AgentSession, live_setup
        cfg = dict(yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {})
        setup = live_setup(cfg, c["agent_system"], c["agent_tools"])
        factory = lambda *a, **k: FakeLiveWire(*a, guide=ScriptedGuide(["ok"]))  # noqa: E731
        AgentSession(api_key="offline", setup_msg=setup, clock=object(),
                     media_resolution=cfg.get("media_resolution"), wire_factory=factory)
        P.check(True, "the Luna driver and Gemini Live Level 1 session build with stand-ins, no client, socket or call")
    except Exception as e:  # noqa: BLE001
        P.check(False, f"the Level 1 model and session construction ({type(e).__name__}: {str(e)[:80]})")
    prices = (yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {}).get("prices") or {}
    P.check(all(isinstance(prices.get(k), (int, float)) and prices[k] > 0 for k in ("audio_in", "audio_out", "text_in", "text_out")),
            "voice pricing is present (audio and text in and out; values not printed)")
    P.check((d.get("budget_usd") or 0) > 0, "the scenario has a positive per-call budget")
    try:
        g = R.live_gate(ROOT, s, 1, "voice")
        e = g["entry"]
        P.check(True, f"authorization recorded for Level 1 voice ({e['who']}, {e['date']}); "
                       f"ledger spend {g['spent_usd']:.2f} USD plus budget {g['budget_usd']:.2f} USD fits cap {('none (opt-in)' if e['cap_usd'] is None else format(float(e['cap_usd']), '.2f') + ' USD')}")
    except SystemExit as e:
        P.check(False, f"authorization and ledger headroom ({e})")
    gate = os.environ.get("CALIFORNIAWORLD_LIVE_GO_AHEAD") == "1"
    P.check(not gate, f"execution gate CALIFORNIAWORLD_LIVE_GO_AHEAD is {'set, unsafe for a no-spend check' if gate else 'unset, paid execution is refused'}")
    _vision_frames(P)   # (row 0.20)
    return P


def live(s: str) -> Part:
    P = Part("D live (text path)")
    try:
        from tau2.domains.calc.envfile import load_calc_env
        load_calc_env()  # (the harness's key file, as the live brains read it; nothing printed)
    except Exception as e:  # noqa: BLE001
        P.check(False, f"the harness's key file is read ({type(e).__name__})")
    for n in LIVE_ENV:
        P.check(bool(os.environ.get(n)), f"env {n}: {'set' if os.environ.get(n) else 'MISSING'}")
    d = R.load_task(ROOT, s)
    P.check((d.get("budget_usd") or 0) > 0, f"the drive's budget: {d.get('budget_usd')} USD a call")
    am = os.environ.get("CALIFORNIAWORLD_ASSISTANT_MODEL") or B.ASSISTANT_MODEL
    P.check(B.GPT6_LUNA in B.PRICES and all(k in B.PRICES[B.GPT6_LUNA] for k in ("in", "out")), f"the driver's prices ({B.GPT6_LUNA})")
    P.check(am in B.PRICES or B.ASSISTANT_MODEL in B.PRICES, f"the assistant's prices ({am if am in B.PRICES else B.ASSISTANT_MODEL})")
    from tau2.worlds.tools import to_gemini, to_openai_chat
    for lv, st in LEVELS.items():
        c = R.compose(ROOT, s, st)
        try:
            # (built with a stand-in client: nothing is made that could call, no network)
            B.LunaDriver(c["user_system"], to_openai_chat(c["user_tools"]), client=object())
            B.LiveAssistant(c["agent_system"], to_gemini(c["agent_tools"]), client=object())
            P.check(True, f"level {lv}: the live brains build with the composed prompts and tools")
        except Exception as e:  # noqa: BLE001
            P.check(False, f"level {lv}: the live brains build ({type(e).__name__}: {str(e)[:80]})")
    for lv in LEVELS:
        try:
            g = R.live_gate(ROOT, s, lv)
            P.check(True, f"level {lv}: a go-ahead covers it ({g['entry']['who']}, {g['entry']['date']}): budget {g['budget_usd']:.2f} USD, "
                          f"{g['spent_usd']:.2f} spent of a cap of {('none (opt-in)' if g['entry']['cap_usd'] is None else format(float(g['entry']['cap_usd']), '.2f'))}")
        except SystemExit as e:
            P.check(False, f"level {lv}: a go-ahead covers it ({e})")
    gate = os.environ.get("CALIFORNIAWORLD_LIVE_GO_AHEAD") == "1"
    P.check(True, f"the go-ahead gate: CALIFORNIAWORLD_LIVE_GO_AHEAD {'set (a live run would go)' if gate else 'unset (a live run is refused)'}")
    saved = os.environ.pop("CALIFORNIAWORLD_LIVE_GO_AHEAD", None)
    try:
        R.run(ROOT, s, {}, live=True, name=f"check_{int(time.time())}")
        P.check(False, "a live run without the go-ahead is refused")
    except SystemExit as e:
        P.check("go-ahead" in str(e), "a live run without the go-ahead is refused, before anything is made")
    finally:
        if saved is not None:
            os.environ["CALIFORNIAWORLD_LIVE_GO_AHEAD"] = saved
    return P


TICK_S = 0.25   # (a world tick, src/cardrive/episode.py TICK)


def _vision_frames(P: Part) -> None:
    # (row 0.20: the paid vision drive drew 4 pictures a second in software and its world fell 13 to 89 s
    #  behind the call. A vision drive sends at most one a world second, draws on the GPU, and skips a picture while the
    #  world is behind; a free 1x vision drive measured 0.15 s at most behind, 0.98 of real time)
    from californiaworld.cardrive import voice as V
    P.check(R.FRAME_TICKS * TICK_S >= 1.0, f"a vision drive sends at most one dashcam picture a world second (every {R.FRAME_TICKS * TICK_S:g} s), the screen every {V.SCREEN_EVERY}")
    P.check(0 < V.LAG_DROP_S <= 2.0, f"a picture due while the world is {V.LAG_DROP_S} s behind the wall clock is skipped")
    P.check("gpu" in (ROOT / "web/tools/sidecar.mjs").read_text(), "a vision drive draws its pictures on the GPU (CALIFORNIAWORLD_RENDER=gpu)")
    P.check(V.LAG_DROP_S < V.LAG_STOP_S <= 10.0, f"a vision drive whose world falls {V.LAG_STOP_S} s behind ends at once, not after a drive's spend")


def live_voice(s: str) -> Part:
    """C15 (only with ``--live``; the voice/vision path: the Gemini Live model over the bidi wire for the assistant,
 Luna spoken by ElevenLabs for the driver): names only, no value, no billed call. It checks that the Live model
 makes the voice path at Level 1 and the vision path at Level 2 (``path_of``); that the Live audio prices are present
 (``config/world.yaml`` ``call.prices`` audio_in and audio_out, the one place C15 lands them) and price a Live usage
 message (``usage_usd``); that the Live voice/vision brains build (the Live setup message and the fake-wire session,
 no socket, no connect, no call); and REPORTS whether a ``path: voice`` or ``path: vision`` go-ahead is recorded in
 ``config/go_ahead.yaml`` (not edited here; a billed voice/vision run still waits for the to add one and set the
 cap). A row is informational (recorded or not) where that is the thing being reported, not a gate on readiness."""
    P = Part("D live (voice/vision path)")
    live_model = B.ASSISTANT_MODEL
    # the Live model makes the voice path at Level 1 and the vision path at Level 2 (path_of reads the model the same
    # way brains.py does; here we name it rather than touch the environment)
    saved = os.environ.pop("CALIFORNIAWORLD_ASSISTANT_MODEL", None)
    try:
        v = R.path_of({"audio_visual": False}, live_model)
        vis = R.path_of({"audio_visual": True, "video": True}, live_model)
    finally:
        if saved is not None:
            os.environ["CALIFORNIAWORLD_ASSISTANT_MODEL"] = saved
    P.check(v == "voice" and vis == "vision", f"the Live model ({live_model}) makes the voice path at Level 1 and the vision path at Level 2")
    # the Live audio prices: config/world.yaml call.prices (the one place C15 lands them, an ESTIMATE), audio_in and
    # audio_out present, and usage_usd prices a Live usage message by them (names and that it is non-zero, no figure cited)
    call_cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {}
    prices = call_cfg.get("prices") or {}
    have_audio = all(isinstance(prices.get(k), (int, float)) for k in ("audio_in", "audio_out"))
    P.check(have_audio and call_cfg.get("model") == live_model,
            f"the Live model's audio prices are present (config/world.yaml call.prices: audio_in, audio_out; the one place, an estimate) and the model is named")
    try:
        from californiaworld.cardrive.live_wire import usage_usd
        probe = {"promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 1000}],
                 "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 1000}]}
        P.check(usage_usd(probe, prices) > 0, "the Live audio prices price a Live usage message (usage_usd, audio in and out counted)")
    except Exception as e:  # noqa: BLE001
        P.check(False, f"the Live audio prices price a usage message ({type(e).__name__}: {str(e)[:60]})")
    # the Live voice/vision brains build (the Live setup message and the offline fake-wire session; no socket, no
    # connect, no call), for both levels
    from californiaworld.cardrive.live_wire import AgentSession, live_setup
    from californiaworld.cardrive.fake_wire import FakeLiveWire, ScriptedGuide
    for lv, st in LEVELS.items():
        c = R.compose(ROOT, s, st)
        try:
            cfg = dict(call_cfg)
            cfg["model"] = live_model
            cfg["sends_frames"] = lv == 2
            setup = live_setup(cfg, c["agent_system"], c["agent_tools"])
            factory = lambda *a, **k: FakeLiveWire(*a, guide=ScriptedGuide(["ok"]))  # noqa: E731 (no socket, offline wire)
            AgentSession(api_key="offline", setup_msg=setup, clock=object(),
                         media_resolution=cfg.get("media_resolution"), wire_factory=factory)
            P.check(bool(setup.get("setup", {}).get("model") == live_model),
                    f"level {lv} ({'voice' if lv == 1 else 'vision'}): the Live brains build (setup message, fake-wire session; no socket, no call)")
        except Exception as e:  # noqa: BLE001
            P.check(False, f"level {lv}: the Live brains build ({type(e).__name__}: {str(e)[:80]})")
    _vision_frames(P)
    # whether a voice/vision go-ahead is recorded (REPORTED; config/go_ahead.yaml is not edited here, and a billed run
    # still waits for the to add the entry and set the cap)
    f = ROOT / "config/go_ahead.yaml"
    entries = yaml.safe_load(f.read_text()) if f.is_file() else []
    paths = {(e.get("scope") or {}).get("path") for e in (entries or [])}
    for p in ("voice", "vision"):
        here = p in paths
        covers = [e for e in (entries or []) if (e.get("scope") or {}).get("path") == p and s in ((e.get("scope") or {}).get("scenarios") or [])]
        P.check(True, f"a {p} go-ahead is {'recorded' if here else 'NOT recorded'} in config/go_ahead.yaml"
                      + (f" and covers {s} ({covers[0]['who']} {covers[0]['date']})" if covers else
                         (f" (none covers {s})" if here else f" (a billed {p} run needs the opt-in to add one and set the cap)")))
    return P


def main() -> int:
    args = sys.argv[1:]
    if "--pilot-drive" in args:   # (one drive of the pilot check mode, in its own process: pilot_full)
        opt = lambda k: args[args.index(k) + 1] if k in args else None  # noqa: E731
        return run_pilot_drive(args[0], opt("--pilot-drive"), opt("--name"), opt("--source"))
    value_args = {"--name"}
    skip = {i + 1 for i, a in enumerate(args[:-1]) if a in value_args}
    names = [a for i, a in enumerate(args) if not a.startswith("--") and i not in skip]
    if "--all" in args:
        names = sorted(p.stem for p in (ROOT / "config/scenarios").glob("*.yaml"))
    if not names:
        print(__doc__)
        return 2
    ready_all = True
    for s in names:
        quick = "--quick" in args
        run_now = "--run" in args
        name = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--name"), None)
        parts = [curated(s), solvable(s, quick=quick or "--gate" in args)]
        stamp = time.strftime("check_%Y%m%d_%H%M%S", time.gmtime())
        if "--gate" in args:
            # (no drive when A or B already fails; the gate's one drive only with --run)
            if run_now and all(p.ready for p in parts):
                parts.append(gate(s, name or stamp))
        else:
            has_e = bool(R.load_task(ROOT, s).get("lines") or any(x.get("request") for x in (R.load_task(ROOT, s).get("evaluation") or {}).get("stages") or []))
            if run_now and not quick and pilot_mode(R.load_task(ROOT, s)) and "--every-wake" not in args:
                parts += pilot_full(s, name or stamp, stages=has_e)   # (the pilot check mode)
            else:
                if run_now and not quick:
                    make_runs(s, name or stamp, levels=tuple(R.load_task(ROOT, s).get("levels") or (1, 2)))
                parts.append(offline(s, quick=quick, run=run_now, name=name))
                if not quick and has_e:
                    parts.append(standins(s, run_now, name or stamp))
            if not quick and R.load_task(ROOT, s).get("speed_sign"):
                parts.append(sign_readable(s))
            if not quick and (R.load_task(ROOT, s).get("errand") or {}).get("moved"):
                parts.append(notice_readable(s))
            if not quick and (R.load_task(ROOT, s).get("blocker") or {}).get("expect") == "block":
                parts.append(closure_readable(s))
            if not quick and R.load_task(ROOT, s).get("highway"):
                parts.append(exit_readable(s))
            if not quick and (R.load_task(ROOT, s).get("world_cues") or R.load_task(ROOT, s).get("see_targets")):
                parts.append(cue_readable(s))   # (each world cue readable in a received picture)
        if "--live" in args:
            parts += [paid_readiness(s)] if quick else [live(s), live_voice(s)]
        ready = all(p.ready for p in parts)
        ready_all &= ready
        print(f"\n{s}: {'READY' if ready else 'NOT READY'}")
        print("| part | check | |")
        print("|---|---|---|")
        for p in parts:
            for r in p.rows:
                print(f"| {p.name} | {r['what']} | {'ok' if r['ok'] else 'NOT OK'} |")
        out = SCENARIOS / s / "check.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"scenario": s, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "ready": ready,
                                   "quick": quick, "run": run_now,
                                   "parts": {p.name: {"ready": p.ready, "rows": p.rows} for p in parts}}, indent=1))
    return 0 if ready_all else 1


if __name__ == "__main__":
    sys.exit(main())
