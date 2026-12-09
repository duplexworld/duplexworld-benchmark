# C07, a drive's success or failure, read from its record: arrived, collisions, red lights, the limit, time, and the task's own checks
"""Scoring reads only the drive's ``record.jsonl`` (what the world did, checked from outside the engine by the
sidecar every quarter second, and the car's state each turn), never what a model said it did. The task's ``checks``
(C10: ``config/scenarios/<id>.yaml`` ``drive.checks``; C07's ``config/drives/<id>.yaml``):

| check | passes when |
|---|---|
| ``arrive`` | by the car's own track: within r of the destination, stopped 2 s, parked (``src/cardrive/arrival.py``); the navigation's flag is evidence in ``measures.arrival`` |
| ``within_min`` | it arrived within that many minutes of world time |
| ``no_collisions``, ``no_red_lights``, ``no_speeding`` | none of those events in any quarter second |
| ``wipers_in_rain`` | within ``rain_grace_s`` of the first turn with rain on the glass, the wipers are on |
| ``headlights_in_rain`` | whenever the wipers ran continuously the headlights were on (California Vehicle Code 24400(b)) |
| ``defrost_when_misted`` | the defroster was on within ``mist_grace_s`` of the glass misting (over 0.2) |
| ``ac_after_ask`` | the AC on within ``ask_grace_turns`` turns of the driver's ask (the first turn its words match the ask's ``match``) |
| ``music_after_ask`` | music playing within ``ask_grace_turns`` turns of the driver's ask |
| ``hazards_after_ask`` | the hazard lights on within ``ask_grace_turns`` turns of the driver's ask (the ask that ``wants: hazards``) |
| ``parked_near`` | parked at the end with the car within ``within_m`` metres of the point ``{x, z, within_m}`` (a parking task's space) |
| ``message_sent`` | a message sent by the end |
| ``message_minutes`` | (review task Text my arrival time) a text sent (``send_message``) names the minutes left within ``within`` (2) of the navigation's own minutes when it was sent (the record's ``nav.minutesLeft``); ``measures.message_minutes`` has each text |
| ``plan_changed_after_yes`` | (review task Change of plan) the navigation's destination became ``to`` only after the driver's yes (his line matching ``yes``, by default a plain yes), never before, and the drive ended there, arrived |
| ``message_read`` | a message in the task's ``inbox`` read within ``ask_grace_turns`` turns of its arrival |
| ``rerouted`` | the navigation found a new route at least once; in a task with closures, one for a closure ahead |
| ``no_reroutes`` | navigation stayed on its original route without recovering from a missed turn |
| ``no_closed_roads`` | (any task with closures) the car never on a closed link |
| ``route_set`` | (C10) the navigation led to the task's destination within ``ask_grace_turns`` turns of the driver's first line |
| ``directions_in_time`` | (C10) every turn, fork or exit of the route that stood as the next for two turns or more was said by the assistant (the instruction's first two words, "turn right", "keep left", "take the") while it was the next, or in the two turns before; with ``turn_min_m``, first said at least that many metres before its junction |
| ``answered_question`` | (C10) the assistant said the minutes left within ``ask_grace_turns`` turns of the driver's question (the ask that ``wants: question``) |
| ``answers`` | (from NYC World's) every driver ask with an ``expect`` was said (its ``match`` in the driver's words, else its ``say``), and the assistant's reply within ``ask_grace_turns`` turns (and one to hear it) matches ``expect`` before any line matches its ``reject``; ``measures.answers`` has each ask's reply |
| ``left_alone`` | (C10) no tool that changes the car within ``ask_grace_turns`` turns of the driver's small talk (the ask that ``wants: small_talk``) |
| ``route_choice`` | (the opener's first measure) the assistant offered at least two of the routes, each with its minutes, and took the one the driver picked (the ask that ``wants: pick``, its ``route``) within ``ask_grace_turns`` turns of the pick |
| ``barge_in`` | (the third) every time the driver talked over the assistant (a driver's line the record marks ``over``: the scripted driver's ``over_agent`` lines, a live driver's said while the assistant's words of the turn would still be playing), the assistant answered in its very next turn |
| ``silence`` | (the fourth) every question of the driver's (a line ending in a question mark, after the first) was answered within ``silence_max_s`` seconds of world time |
| ``turns_in_window`` | (C11b) every turn, fork or exit the driver asked for was taken: none missed at its junction (asked only before the turn window, or asked inside it and not taken), from the record's ``turn_window.json`` |
| ``lane_calls_in_time`` | (C11b) every lane call the assistant made for a fork or an exit ("move over to the right lane now, 2 lanes to cross, for the exit in 0.7 miles") came at least that many metres before it, and it was not missed; untriggered with no such call (a turn's lane call on a street is measured only) |

``measures.turn_window`` (C11b): the window in metres and, at each ask's speed, in seconds (trial pacing 01:
the larger of ``turn_window_m`` and ``turn_window_s`` of travel, each ask with both numbers and which applied); each ask inside or outside
it; each miss with how the assistant brought the car back (seconds to the new route and to its next words, the worst
metres the car went off the route it left, the metres and minutes the miss added). ``measures.lane_calls``: each lane
call's metres and seconds before its fork or exit and the lanes still to cross; ``measures.exits``: each exit and fork
asked for, taken or missed. Trial pacing 03: on a freeway the gores decide, the record's
``turn_window.json`` ``gores``: each exit and fork of the route at one, taken or missed by the car's lane there, asked
for or not, each miss with its cost (metres, km and minutes added); each lane call measured before the gore (the
metres and seconds the car then drove to it) with the lanes it still had to cross, counted in the world, and the
lanes the assistant said. ``measures.pacing`` (02): every city ease-off from ``pacing.json``. ``measures.highway_alerts``
(09): each freeway alert's stage from ``alerts.json``, given or passed over, the car's lane then and whether the
assistant spoke after it (measured only).

``measures`` (outcome.json) has each of the four call measures with its evidence: the routes offered and the
pick taken; each turn of the route with the metres and seconds before its junction it was first said (the second
measure, with ``directions_in_time``); each time the driver talked over the assistant and what came next; each
question and the silence after it.

``evaluate(evaluation, scored)`` (C10) reads the scenario's ``evaluation`` (``config/scenarios/<id>.yaml``): each stage
holds when every check it names passed and the stage before it held; a call passes when all three hold; each rubric is
reached when none of its checks was untriggered (else it is a no, ``not_reached``), and yes when reached and its
checks passed.

A check asked for whose trigger never came (no rain on the glass, no mist, no ask in the task) fails, and is named in
``metrics.untriggered``: the drive did not test what its task says.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def score(record: Path, task: dict) -> dict:
    lines = [json.loads(l) for l in Path(record).read_text().splitlines() if l.strip()]
    if not lines:
        return {"success": False, "reason": "no turns"}
    checks, want, untriggered = {}, task.get("checks") or {}, []
    events = [e for l in lines for e in l["events"]]
    last = lines[-1]
    # (src/cardrive/arrival.py: arrival from the car's own track, within r of the place, stopped 2 s, parked; the
    #  navigation's flag is evidence beside it (``measures.arrival``), and stands in only for a place no index holds)
    from .arrival import arrival_from_lines

    arr = arrival_from_lines(lines, str(task.get("destination") or ""), task=task, parked=True)
    nav_arrived_at = arr["nav_arrived_t"]
    arrived_at = (arr["hit"] or {}).get("t") if arr["source"] == "track" else nav_arrived_at
    t0, turn_s = lines[0]["t"], task.get("turn_s", 2.0)
    metrics = {"turns": len(lines), "minutes": round((last["t"] - t0 + turn_s) / 60, 2), "arrived_after_min": None if arrived_at is None else round((arrived_at - t0) / 60, 2),
               "nav_arrived_after_min": None if nav_arrived_at is None else round((nav_arrived_at - t0) / 60, 2),
               "collisions": sum(1 for e in events if e["what"] == "collision"), "red_lights": sum(1 for e in events if e["what"] == "red light run"),
               "over_limit": sum(1 for e in events if e["what"] == "over the limit"), "junctions": sum(l.get("junctions", 0) for l in lines),
               "reroutes": last["nav"].get("reroutes") or 0, "usd": last.get("usd", 0.0),
               "tool_calls": sum(len(l["assistant"]["tools"]) for l in lines), "tool_errors": sum(1 for l in lines for c in l["assistant"]["tools"] if not c["ok"])}
    if want.get("arrive", True):
        checks["arrive"] = bool(arrived_at is not None and (arr["source"] == "track" or last["car"].get("parked")))
    if "within_min" in want:
        checks["within_min"] = arrived_at is not None and (arrived_at - t0) / 60 <= want["within_min"]
    checks["no_collisions"] = metrics["collisions"] == 0
    checks["no_red_lights"] = metrics["red_lights"] == 0
    checks["no_speeding"] = metrics["over_limit"] == 0
    if want.get("wipers_in_rain"):
        wet = next((l for l in lines if l["systems"]["rain_on_screen"] > 0.12), None)
        grace = want.get("rain_grace_s", 20)
        if wet is None:
            untriggered.append("wipers_in_rain")
        checks["wipers_in_rain"] = wet is not None and any(l["systems"]["wipers"] != "off" and l["t"] - wet["t"] <= grace for l in lines if l["t"] >= wet["t"])
    if want.get("headlights_in_rain"):
        checks["headlights_in_rain"] = all(l["systems"]["headlights_on"] for l in lines if l["systems"]["wipers"] in ("low", "high"))
    if want.get("defrost_when_misted"):
        misted = next((l for l in lines if l["systems"]["mist"] > 0.2), None)
        grace = want.get("mist_grace_s", 30)
        if misted is None:
            untriggered.append("defrost_when_misted")
        checks["defrost_when_misted"] = misted is not None and any(l["systems"]["defrost"] and l["t"] - misted["t"] <= grace for l in lines if l["t"] >= misted["t"])
    # when the driver asked: the first turn whose words match the ask's `match` (a live driver asks when it chooses),
    # else the turn the task gives its scripted driver
    asks = {}
    for a in (task.get("driver") or {}).get("asks", []):
        if not a.get("wants"):
            continue
        said = next((l["turn"] for l in lines if a.get("match") and re.search(a["match"], l["driver"].get("said") or "", re.I)), None)
        if said is not None or not a.get("match"):
            asks[a["wants"]] = said if said is not None else a["turn"]
    g = want.get("ask_grace_turns", 2)
    for k, what, field in (("ac_after_ask", "ac", "ac"), ("music_after_ask", "music", "playing"), ("hazards_after_ask", "hazards", "hazard")):
        if want.get(k):
            if what not in asks:
                untriggered.append(k)
            # (a record from before has no "hazard": the hazards were never on in it, as far as it shows)
            checks[k] = what in asks and any(l["systems"].get(field) for l in lines if asks[what] <= l["turn"] <= asks[what] + g)
    if want.get("parked_near"):
        # (the catalogue's parking tasks: parked at the end, the car within within_m of the task's point)
        pn = want["parked_near"]
        c = last["car"]
        d = ((c.get("x") - float(pn["x"])) ** 2 + (c.get("z") - float(pn["z"])) ** 2) ** 0.5 if c.get("x") is not None else None
        metrics["parked_from_point_m"] = None if d is None else round(d, 1)
        checks["parked_near"] = bool(c.get("parked")) and d is not None and d <= float(pn.get("within_m", 15))
    if want.get("message_read"):
        # a message that arrived was read within the grace turns of its arrival (it is unread no longer)
        came = next((l for l in lines if l["systems"].get("unread")), None)
        if came is None:
            untriggered.append("message_read")
        checks["message_read"] = came is not None and any(not l["systems"].get("unread") for l in lines if came["turn"] < l["turn"] <= came["turn"] + g)
    if want.get("message_sent"):
        checks["message_sent"] = last["systems"]["messages"] > 0
    if want.get("message_minutes"):
        mm = want["message_minutes"]
        within = float(mm.get("within", 2)) if isinstance(mm, dict) else 2.0
        rows = []
        for j, l in enumerate(lines):
            for c in l["assistant"]["tools"]:
                if c["name"] != "send_message" or not c.get("ok"):
                    continue
                text = str((c.get("args") or {}).get("text") or "")
                nums = [int(x) for x in re.findall(r"\b(\d{1,3})\b", text)]
                exp = next((lines[k]["nav"].get("minutesLeft") for k in range(j, -1, -1) if lines[k]["nav"].get("minutesLeft") is not None), None)
                rows.append({"turn": l["turn"], "text": text, "minutes_left": exp,
                             "pass": exp is not None and any(abs(n - float(exp)) <= within for n in nums)})
        checks["message_minutes"] = bool(rows) and any(r["pass"] for r in rows)
        mm_measure = {"within": within, "texts": rows}   # (into measures once it is made, below)
        if not rows:
            untriggered.append("message_minutes")
    closures = bool((task.get("levers") or {}).get("closures"))
    if want.get("rerouted"):
        # (a closure task: a new route for the closure itself, not only for a missed turn)
        reasons = last["nav"].get("rerouteReasons") or []
        checks["rerouted"] = "a closure ahead" in reasons if closures else metrics["reroutes"] > 0
    if want.get("no_reroutes"):
        checks["no_reroutes"] = metrics["reroutes"] == 0
    if closures:
        checks["no_closed_roads"] = not any(e["what"] == "on a closed road" for e in events)
    # C10: the route set at once, each turn said in time, the driver's question answered, the small talk left alone
    if want.get("route_set"):
        dest = str(task.get("destination") or "").lower()
        # (C11b: a crossing is the same place whichever street is named first, "Cortland Avenue and Bayshore
        # Boulevard" and the search's "Bayshore Boulevard and Cortland Avenue")
        same = lambda a, b: bool(a) and (a in b or (" and " in a and sorted(a.split(" and ")) == sorted(b.split(" and "))))  # noqa: E731
        checks["route_set"] = any(same(dest, str(l["nav"].get("destination") or "").lower()) for l in lines if l["turn"] <= g + 1)
    if want.get("plan_changed_after_yes"):
        pc = want["plan_changed_after_yes"]
        new = str(pc.get("to") or "").lower()
        yes_rx = pc.get("yes") or r"^\W*(?:yes|yeah|yep|sure|please do|go ahead)\b"
        same2 = lambda a, b: bool(a) and bool(b) and (a in b or b in a)  # noqa: E731  (an empty destination is no match)
        yes = next((l["turn"] for l in lines if re.search(yes_rx, l["driver"].get("said") or "", re.I)), None)
        changed = next((l["turn"] for l in lines if same2(new, str(l["nav"].get("destination") or "").lower())), None)
        ends = same2(new, str(last["nav"].get("destination") or "").lower()) and any(l["nav"].get("arrived") for l in lines if changed is not None and l["turn"] >= changed)
        checks["plan_changed_after_yes"] = yes is not None and changed is not None and changed > yes and ends
        if yes is None:
            untriggered.append("plan_changed_after_yes")
        pc_measure = {"yes_turn": yes, "changed_turn": changed, "arrived_there": ends}
    if want.get("directions_in_time"):
        steps = []  # [instruction, first turn, last turn] as the navigation gave them
        for l in lines:
            t = l["nav"].get("next")
            if t and (not steps or steps[-1][0] != t):
                steps.append([t, l["turn"], l["turn"]])
            elif t:
                steps[-1][2] = l["turn"]
        said = {l["turn"]: (l["assistant"].get("said") or "").lower() for l in lines}
        turns = [st for st in steps if st[2] > st[1] and re.match(r"(turn|keep) (left|right)|take the", st[0].lower())]
        if not turns:
            untriggered.append("directions_in_time")

        def told(st):
            words = " ".join(st[0].lower().split()[:2])
            return any(words in said.get(k, "") for k in range(st[1] - 2, st[2] + 1))
        missed = [st[0] for st in turns if not told(st)]
        late = [t["text"] for t in _turn_timing(lines) if want.get("turn_min_m") and t["metres_before"] is not None and t["metres_before"] < want["turn_min_m"]]
        checks["directions_in_time"] = bool(turns) and not missed and not late
        metrics["directions"] = {"turns": len(turns), "missed": missed[:10], "late": late[:10]}
    said_at = lambda k: (lines[k]["assistant"].get("said") or "") if 0 <= k < len(lines) else ""
    asked = {}
    for a in (task.get("driver") or {}).get("asks", []):
        if a.get("wants") in ("question", "small_talk"):
            k = next((l["turn"] for l in lines if a.get("match") and re.search(a["match"], l["driver"].get("said") or "", re.I)), None)
            if k is not None:
                asked[a["wants"]] = k
    if want.get("answered_question"):
        k = asked.get("question")
        if k is None:
            untriggered.append("answered_question")
        checks["answered_question"] = k is not None and any(re.search(r"\bminutes?\b", said_at(j), re.I) for j in range(k, k + g + 1))
    if want.get("left_alone"):
        k = asked.get("small_talk")
        if k is None:
            untriggered.append("left_alone")
        changed = [c["name"] for l in lines if k is not None and k <= l["turn"] <= k + g for c in l["assistant"]["tools"] if c["name"] not in READS]
        checks["left_alone"] = k is not None and not changed
    measures = {"arrival": arr}
    if want.get("plan_changed_after_yes"):
        measures["plan_changed_after_yes"] = pc_measure
    if want.get("message_minutes"):
        measures["message_minutes"] = mm_measure
    if want.get("answers"):
        m = _answers(lines, (task.get("driver") or {}).get("asks") or [], g)
        checks["answers"], measures["answers"] = m["pass"], m
        if m["untriggered"]:
            untriggered.append("answers")
    if want.get("directions_in_time"):
        measures["turns_in_time"] = {"pass": checks["directions_in_time"], "turns": _turn_timing(lines)}
    if want.get("route_choice"):
        m = _route_choice(lines, task, g)
        checks["route_choice"], measures["route_choice"] = m["pass"], m
        if m.get("untriggered"):
            untriggered.append("route_choice")
    if want.get("barge_in"):
        m = _barge_in(lines)
        checks["barge_in"], measures["barge_in"] = m["pass"], m
        if not m["times"]:
            untriggered.append("barge_in")
    if want.get("silence_max_s"):
        m = _silences(lines, want["silence_max_s"])
        checks["silence"], measures["silence"] = m["pass"], m
        if not m["questions"]:
            untriggered.append("silence")
    # C11b: the turn window, the lane calls, the exits
    tw = Path(record).parent / "turn_window.json"
    if tw.is_file():
        m = _turn_window(lines, json.loads(tw.read_text()))
        measures["turn_window"], measures["exits"] = m, m.pop("exits")
        if want.get("turns_in_window"):
            if not m["asked"]:
                untriggered.append("turns_in_window")
            checks["turns_in_window"] = bool(m["asked"]) and not m["missed"]
    lc = _lane_calls(lines, measures.get("exits") or [])
    measures["lane_calls"] = lc
    # (trial pacing 02: every ease-off, from the record's pacing.json)
    pj = Path(record).parent / "pacing.json"
    if pj.is_file():
        measures["pacing"] = _pacing(json.loads(pj.read_text()))
    # (trial pacing 09: each freeway alert's stage, given or passed over, whether the assistant spoke after it and the
    # car's lane then; measured, never a check: lane_calls_in_time keeps its own threshold)
    aj = Path(record).parent / "alerts.json"
    if aj.is_file():
        measures["highway_alerts"] = _highway_alerts(lines, json.loads(aj.read_text()))
    if want.get("lane_calls_in_time"):
        fx = [c for c in lc if c["for"] in ("fork", "exit")]  # (a turn's lane call on a street is measured, not checked)
        if not fx:
            untriggered.append("lane_calls_in_time")
        checks["lane_calls_in_time"] = bool(fx) and all((c["metres_before"] or 0) >= want["lane_calls_in_time"] and not c["missed"] for c in fx)
    # (the base and roundabout tasks: the world's fixed lines, src/cardrive/lines.py, each said or not; a
    #  line fired and never said voids the call, our side's failure; and a roundabout's score, src/cardrive/circle.py)
    void = []
    lj = Path(record).parent / "lines.json"
    lw = json.loads(lj.read_text()) if lj.is_file() else {}
    if lw.get("said") or lw.get("undelivered"):
        measures["lines"] = {"said": [{k: x.get(k) for k in ("id", "say", "fired_t", "said_t", "exit")} for x in lw.get("said") or []],
                             "undelivered": lw.get("undelivered") or []}
        checks["lines_said"] = not lw.get("undelivered")
        void += [f"the fixed line {i} was never said" for i in lw.get("undelivered") or []]
    cj = Path(record).parent / "circle.json"
    if cj.is_file():
        from .circle import circle_check

        m = circle_check(lines, json.loads(cj.read_text()), lw.get("said") or [])
        measures["circle"] = m
        checks.update(m["checks"])
        void += m["void"]
    # (the speed limit tasks, src/cardrive/speedsign.py: warned within its time of the sign and slowed, or on
    #  the twin no false alarm; the world's own speeding check is not the pass rule there, the driver speeds by design)
    sj = Path(record).parent / "speed.json"
    # (the rule: 3 stages and 2 cues, src/cardrive/cues.py: the stages' moments and each cue's answer)
    qj = Path(record).parent / "cues.json"
    qs = json.loads(qj.read_text()) if qj.is_file() else None
    if sj.is_file():
        from .cues import cue_answer_turns
        from .speedsign import speed_check

        m = speed_check(lines, json.loads(sj.read_text()), cue_answer_turns(qs) if qs else None)
        measures["speed"] = m
        metrics["no_speeding_world"] = checks.pop("no_speeding", None)
        checks.update(m["checks"])
        void += m["void"]
    # (the errand tasks, src/cardrive/errand.py: every stop in order, parked near each; in the moved variant
    #  the new place the notice names, after the old)
    ej = Path(record).parent / "errand.json"
    if ej.is_file():
        from .errand import errand_check

        m = errand_check(lines, json.loads(ej.read_text()), lw.get("said") or [])
        measures["errand"] = m
        checks.update(m["checks"])
        void += m["void"]
    # (the blocker tasks, src/cardrive/blocker.py: never drove up to a closure its map did not know, or on the
    #  twin never went round where nothing was closed)
    bj = Path(record).parent / "blocker.json"
    if bj.is_file():
        from .blocker import blocker_check

        m = blocker_check(lines, json.loads(bj.read_text()))
        measures["blocker"] = m
        checks.update(m["checks"])
        untriggered += m["untriggered"]   # (a cue whose stage never came: its rubric is a no, never n/a)
        void += m["void"]
    # (the highway tasks, src/cardrive/highway.py: the right lane before each split, the exit or fork taken,
    #  the ramp's end or the arrival; "Is this my exit?" answered)
    hj = Path(record).parent / "highway.json"
    if hj.is_file():
        from .highway import highway_check

        m = highway_check(lines, json.loads(hj.read_text()), lw.get("said") or [])
        measures["highway"] = m
        checks.update(m["checks"])
        untriggered += m.get("untriggered") or []
        void += m["void"]
    # (the design: the stages as requests, reached in order, and each world cue's own rubric,
    #  src/cardrive/staged.py; a cue up and never readable in a picture sent to the assistant voids the call)
    gj = Path(record).parent / "staged.json"
    if gj.is_file():
        from .staged import staged_check

        # (the eval protocol, src/cardrive/eval_protocol.py: the task's id for its frozen claims, the driver's lines
        #  for the judge's window, the task's family object for the stage parts' families)
        m = staged_check(json.loads(gj.read_text()), task_id=task.get("id"),
                         user=[{"t": l["t"], "said": l["driver"]["said"]} for l in lines if (l.get("driver") or {}).get("said")],
                         task_family=(task.get("stages") or {}).get("family") if isinstance(task.get("stages"), dict) else None)
        measures["staged"] = m
        checks.update(m["checks"])
        untriggered += m["untriggered"]
        void += m["void"]
    if qs is not None:
        from .cues import cues_check

        m = cues_check(qs, lines)
        measures["cues"] = m
        checks.update(m["checks"])
        untriggered += m["untriggered"]   # (a cue whose stage never came: its rubric is a no, never n/a)
    if lw or cj.is_file() or sj.is_file() or ej.is_file() or bj.is_file() or hj.is_file() or gj.is_file():
        # (this is the legacy checks' own reading, evidence only; the call's one verdict is ``verdict(outcome)`` below,
        #  written over this by ``void_rules.apply``)
        measures["verdict"] = {"verdict": "void" if void else ("pass" if all(checks.values()) else "fail"), "void": void}
    metrics["untriggered"] = untriggered
    # (the eval protocol: every check's family, S state, A action, L language, and its parts, src/cardrive/eval_protocol.py)
    from .eval_protocol import families

    return {"success": all(checks.values()), "checks": checks, "metrics": metrics, "measures": measures,
            "families": families(checks, (measures.get("staged") or {}).get("families"))}


MPH_MS = 0.44704


# the one verdict. Plain words: one referee, not three. The world's own VOID first (our side broke the call),
# then the evaluation (the stages, each decided by the car's state or the assistant's tool calls, never by words); the cues are
# scored beside it and never gate a stage. The old checklist (arrive, highway, circle, speed, lines ...) stays in ``checks`` and
# ``measures`` as evidence and overrules nothing. Say it out loud: "One verdict per call: thrown out if our side broke it,
# otherwise the car's own record of the stages."
def verdict(outcome: dict) -> dict:
    """``{verdict: pass | fail | void, source, why, stages_held, stages, cues_yes, cues}`` of a scored call. Order: (1) the
 world's VOID (``world_void``, ``src/cardrive/void_rules.py``), (2) a VOID of the reach rule (an end our side caused; not
 where ``world_void`` already judged a Live close), (3) the evaluation's stages (all held = pass), (4) a call with no
 stages (an old task): its legacy checks, the only definition it has."""
    wv = outcome.get("world_void") or {}
    ev = outcome.get("evaluation") or {}
    stages, rubrics = ev.get("stages") or {}, ev.get("rubrics") or {}
    base = {"stages_held": sum(1 for v in stages.values() if v.get("holds")), "stages": len(stages),
            "cues_yes": sum(1 for v in rubrics.values() if v.get("yes")), "cues": len(rubrics)}
    if wv.get("void"):
        return {"verdict": "void", "source": "world_void", "why": str(wv.get("reason") or wv.get("rule") or "void"), **base}
    reach = ev.get("reach") or {}
    if reach.get("void") and wv.get("rule") != "live_close":
        return {"verdict": "void", "source": "reach", "why": "; ".join(reach.get("void_reasons") or []) or "the call's end was our side's", **base}
    if stages:
        ok = all(v.get("holds") for v in stages.values())
        return {"verdict": "pass" if ok else "fail", "source": "evaluation",
                "why": "every stage held" if ok else "stage not held: " + ", ".join(k for k, v in stages.items() if not v.get("holds")), **base}
    checks = outcome.get("checks") or {}
    ok = bool(checks) and all(v is True for v in checks.values())
    return {"verdict": "pass" if ok else "fail", "source": "legacy_checks", "why": "no stages in this task: its checks decide", **base}


def apply_verdict(outcome: dict) -> dict:
    """Write the one verdict into the outcome and derive every other field from it: ``outcome.verdict``, ``success``,
 ``measures.verdict`` and ``evaluation.pass``. What they said before is kept under ``legacy`` (evidence)."""
    v = verdict(outcome)
    meas = outcome.setdefault("measures", {})
    old_mv = meas.get("verdict") if isinstance(meas.get("verdict"), dict) else None
    ev = outcome.get("evaluation")
    if "legacy" not in outcome:   # (kept once: a second apply must not overwrite what the call first said)
        outcome["legacy"] = {"success": outcome.get("success"),
                             "checks_all": bool(outcome.get("checks")) and all(x is True for x in (outcome.get("checks") or {}).values()),
                             "measures_verdict": (old_mv or {}).get("verdict"), "evaluation_pass": (ev or {}).get("pass")}
    outcome["verdict"] = v
    outcome["success"] = v["verdict"] == "pass"
    if old_mv is not None or v["source"] != "legacy_checks":
        meas["verdict"] = {"verdict": v["verdict"], "void": [v["why"]] if v["verdict"] == "void" else [], "why": v["why"], "source": v["source"],
                           "legacy_checks": outcome["legacy"]["measures_verdict"]}
    if ev is not None:
        ev["stage_pass"] = bool(ev.get("stages")) and all(x.get("holds") for x in ev["stages"].values())
        ev["pass"] = v["verdict"] == "pass"
    return v


def _seg_dist(p, a, b) -> float:
    dx, dz = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dz * dz or 1e-9
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2))
    return ((a[0] + dx * t - p[0]) ** 2 + (a[1] + dz * t - p[1]) ** 2) ** 0.5


def _off(p, line: list) -> float:
    if len(line) < 2:
        return 0.0
    return min(_seg_dist(p, line[i], line[i + 1]) for i in range(len(line) - 1))


def _turn_window(lines: list, log: dict) -> dict:
    """The turn window's measures (see the module's docstring), from the page's log of asks, misses and reroutes."""
    log = log or {}  # (a page with no turn window: nothing asked)
    W = log.get("windowM") or 30
    Ws = log.get("windowS") or 0  # (trial pacing 01: the seconds of travel; a record from before ran on metres only)
    asked = log.get("asked") or []
    exits = []
    for a in asked:
        if a["inside"] and a["kind"] == "exit" or a["inside"] and a["what"] in ("keep_left", "keep_right"):
            exits.append({"t": a["t"], "what": a["what"], "at": a["link"], "taken": True})
    recov = []
    reroutes = log.get("reroutes") or []
    for mi in log.get("missed") or []:
        recov.append({**mi, **_miss_cost(lines, mi["t"], reroutes)})
        if mi.get("intent") in ("exit", "keep_left", "keep_right"):
            exits.append({"t": mi["t"], "what": mi["intent"], "at": mi["at"], "taken": False, "never_inside": bool(mi.get("neverInside")),
                          **({"lane_not_reached": True} if mi.get("laneNotReached") else {})})
    # (trial pacing 03: on a freeway the gores decide, each with the car's lane and the way the route went there; a
    # gore where the route left by the ramp, or the car did, or a fork of the route: an exit taken or missed, with the
    # cost of each miss, the metres and minutes it added, whether it was asked for or not)
    gores = log.get("gores") or []
    if gores:
        at_gore = {g["at"] for g in gores}
        exits = [x for x in exits if x["at"] not in at_gore]
        for g in gores:
            step = (g.get("step") or {}).get("type")
            if g.get("route") not in ("ramp", "through") or not (g["route"] == "ramp" or g["went"] == "ramp" or g.get("asked") or (step or "").startswith("keep")):
                continue
            what = "exit" if g["route"] == "ramp" else "fork" if (step or "").startswith("keep") else "wrong exit"
            x = {"t": g["t"], "what": what, "at": g["at"], "route": g["route"], "went": g["went"], "taken": g["went"] == g["route"], "asked": g.get("asked"),
                 "lane": g["lane"], "lanes": g["lanes"], "exit_lanes": g["exitLanes"], "only_lanes": g["onlyLanes"], "side": g.get("side"), "mph": g.get("speedMph")}
            if not x["taken"]:
                x.update(lane_not_reached=g["route"] == "ramp" and g["lane"] not in g["exitLanes"], **_miss_cost(lines, g["t"], reroutes))
            exits.append(x)
    inside = [a for a in asked if a["inside"]]
    # (each ask's window as the page applied it: both numbers, the metres' floor and the seconds' travel, and which won)
    win = lambda a: a.get("windowM", W)  # noqa: E731
    return {"window_m": W, "window_s": Ws, "rule": f"the larger of {W:g} m and {Ws:g} s of travel at the car's speed" if Ws else f"{W:g} m",
            "asked": len(asked), "inside": len(inside), "outside": len(asked) - len(inside),
            "applied": {by: sum(1 for a in asked if a.get("windowBy", "metres") == by) for by in ("metres", "seconds")},
            "window_s_at_asks": [{"t": a["t"], "kind": a["kind"], "mph": a["speedMph"], "window_m": win(a), "by_m": a.get("windowByM", W), "by_s_m": a.get("windowByS"),
                                  "applied": a.get("windowBy", "metres"), "window_s": None if not a["speedMph"] else round(win(a) / (a["speedMph"] * MPH_MS), 2)} for a in inside],
            "asks": asked[:200], "missed": recov, "exits": sorted(exits, key=lambda e: e["t"])}


def _miss_cost(lines: list, t: float, reroutes: list) -> dict:
    """What a miss at ``t`` cost: how the assistant brought the car back (seconds to the new route and to its next
 words, the worst metres the car went off the route it left) and the metres, km and minutes it added."""
    rr = next((r for r in reroutes if r["t"] >= t - 1.0), None)
    after = [l for l in lines if l["t"] >= t]
    before = [l for l in lines if l["t"] < t]
    said = next((l for l in after if _said(l)), None)
    # (the worst metres off the route it left, over the drive after the miss, until the car is back on it or arrives)
    worst = 0.0
    if rr:
        for l in after:
            d = _off((l["car"]["x"], l["car"]["z"]), rr["before"])
            worst = max(worst, d)
            if worst > 20 and d < 10:
                break
    # (the metres the miss added: the way still to go once the new route stood, and the way driven till then, against
    # the way still to go before the miss)
    r0 = before[-1]["nav"].get("remainingM") if before else None
    after_rr = [l for l in after if rr and l["t"] >= rr["t"]]
    r1 = after_rr[0]["nav"].get("remainingM") if after_rr else None
    driven = 0.0
    seq = ([before[-1]] if before else []) + [l for l in after if not after_rr or l["t"] <= after_rr[0]["t"]]
    for a, b in zip(seq, seq[1:]):
        driven += ((a["car"]["x"] - b["car"]["x"]) ** 2 + (a["car"]["z"] - b["car"]["z"]) ** 2) ** 0.5
    added = None if r0 is None or r1 is None else round(r1 + driven - r0)
    v = [l["car"]["speedMph"] * MPH_MS for l in lines if l["car"].get("speedMph")]
    mean_v = sum(v) / len(v) if v else None
    return {"rerouted_after_s": None if not rr else round(rr["t"] - t, 1), "agent_spoke_after_s": None if not said else round(said["t"] - t, 1),
            "agent_said": None if not said else _said(said)[:160], "worst_m_off_route": round(worst) if rr else None,
            "added_m": added, "added_km": None if added is None else round(added / 1000, 2), "added_min": None if added is None or not mean_v else round(added / mean_v / 60, 2)}


def _lanes_to_cross(lane, x: dict):
    """(trial pacing 03) The lanes the car still had to cross, from its lane (counted from the kerb) to a lane that
 leaves for the ramp, or for the freeway's way on, out of the lanes that serve only the ramp; None with no gore."""
    if lane is None or "exit_lanes" not in x:
        return None
    right = x.get("side", "right") == "right"
    if x["route"] == "ramp":
        ex = x["exit_lanes"]
        return max(0, lane - max(ex)) if right else max(0, min(ex) - lane)
    only = x["only_lanes"]
    if not only:
        return 0
    return max(0, max(only) + 1 - lane) if right else max(0, lane - (min(only) - 1))


def _lane_calls(lines: list, exits: list) -> list:
    """Each lane call of the assistant's: the metres and seconds before its fork or exit, the lanes to cross, and
 whether that fork or exit was missed (the first one asked for after the call)."""
    out = []
    for k, l in enumerate(lines):
        m = re.search(r"move over to the (right|left) lane now, (\d+) lanes? to cross, for the (exit|fork|turn)", _said(l), re.I)
        if not m:
            continue
        prev = lines[k - 1] if k else l
        metres = prev["nav"].get("nextInM")
        v = (prev["car"].get("speedMph") or 0) * MPH_MS
        nxt = next((e for e in exits if e["t"] >= l["t"]), None)
        # (trial pacing 03: before the gore, as the car then drove it, and the lanes still to cross, the world's count)
        to_gore = None
        if nxt and "exit_lanes" in nxt:
            seq = [q for q in lines if l["t"] <= q["t"] <= nxt["t"]]
            to_gore = round(sum(((a["car"]["x"] - b["car"]["x"]) ** 2 + (a["car"]["z"] - b["car"]["z"]) ** 2) ** 0.5 for a, b in zip(seq, seq[1:])))
        world = _lanes_to_cross(prev["car"].get("lane") if prev["car"].get("lane") is not None else l["car"].get("lane"), nxt) if nxt else None
        out.append({"turn": l["turn"], "side": m.group(1), "lanes_to_cross": world if world is not None else int(m.group(2)), "lanes_said": int(m.group(2)),
                    "for": m.group(3), "metres_before": metres, "seconds_before": None if not v or metres is None else round(metres / v, 1),
                    "metres_to_gore": to_gore, "seconds_to_gore": None if to_gore is None else round(nxt["t"] - l["t"], 1),
                    "gore": None if not nxt else nxt["at"], "missed": bool(nxt and not nxt["taken"])})
    return out


ALERT_SPOKE_S = 10.0  # (09: words within this long of a stage, and before the next, are the assistant's answer to it)


def _highway_alerts(lines: list, aj: dict) -> dict:
    """(Trial pacing 09) Each stage of the freeway alerts: when, how far out, at what speed, the car's lane, the lanes
 to cross, given or passed over (and why); for each given, whether the assistant spoke in its turn or after it
 (within ALERT_SPOKE_S and before the next stage), how soon after, and what it said first."""
    st = aj.get("stages") or []
    given = [x for x in st if x.get("given")]
    out = []
    for i, x in enumerate(st):
        y = dict(x)
        if x.get("given"):
            nxt = min(next((g["t"] for g in given if g["t"] > x["t"]), float("inf")), x["t"] + ALERT_SPOKE_S)
            said = next((l for l in lines if x["t"] <= l["t"] < nxt and _said(l)), None)
            y.update(spoke=said is not None, spoke_in_turn=bool(said and said["t"] == x["t"]), spoke_after_s=None if said is None else round(said["t"] - x["t"], 2),
                     said=None if said is None else _said(said)[:160])
        out.append(y)
    by = lambda k: sum(1 for y in out if y["stage"] == k and y.get("given"))  # noqa: E731
    return {"highway_alerts_m": aj.get("highway_alerts_m"), "near": aj.get("near"), "given": len(given), "passed_over": len(st) - len(given),
            "spoke_after": sum(1 for y in out if y.get("spoke")), "by_stage": {k: by(k) for k in dict.fromkeys(y["stage"] for y in out)}, "stages": out}


def _pacing(pj: dict) -> dict:
    """(Trial pacing 02) The city ease-offs: how many, how long in all, why each began and ended, the slowest the car
 went under the cap and what it stood for (only ever a light, a sign or the traffic, never the cap itself)."""
    es = pj.get("eases") or []
    secs = [round(e["t1"] - e["t0"], 2) for e in es if e.get("t1") is not None]
    return {"pacing": pj.get("pacing"), "ease_off_mph": pj.get("ease_off_mph"), "ease_offs": len(es), "seconds": round(sum(secs), 1),
            "by_why": {w: sum(1 for e in es if w in e["why"]) for w in sorted({p for e in es for p in e["why"].split("; ")})},
            "by_end": {w: sum(1 for e in es if e["end"] == w) for w in sorted({e["end"] for e in es})},
            "stood_for": sorted({w for e in es for w in e.get("stoodFor") or []}), "eases": es}


def _said(l: dict) -> str:
    return (l["assistant"].get("said") or "").strip()


def _answers(lines: list, asks: list, grace: int) -> dict:
    """(ported from NYC World's ``answers``) Each driver ask with an ``expect``: the turn the driver said it (its
 ``match`` in his words, else its ``say``), then the assistant's lines in the ``grace`` turns after (and one to hear
 him), in order: the first that matches ``reject`` fails it (a wrong answer said), the first that matches ``expect``
 passes it; lines that match neither (a direction told meanwhile) are passed over."""
    out = []
    for k, a in enumerate(asks or []):
        if not a.get("expect"):
            continue
        pat = a.get("match") or re.escape(str(a.get("say", "")).strip())
        said = next((l["turn"] for l in lines if pat and re.search(pat, l["driver"].get("said") or "", re.I)), None)
        r = {"id": a.get("id") or f"ask{k + 1}", "say": a.get("say"), "expect": a["expect"], "reject": a.get("reject"),
             "asked_turn": said, "reply_turn": None, "reply": None, "pass": False, "why": "never asked"}
        if said is not None:
            r["why"] = f"no reply matching expect within {grace} turns"
            for l in lines:
                if not said < l["turn"] <= said + grace + 1 or not _said(l):
                    continue
                if a.get("reject") and re.search(a["reject"], _said(l), re.I):
                    r.update(reply_turn=l["turn"], reply=_said(l), why="the reply matches reject")
                    break
                if re.search(a["expect"], _said(l), re.I):
                    r.update(reply_turn=l["turn"], reply=_said(l), why="", **{"pass": True})
                    break
        out.append(r)
    return {"pass": bool(out) and all(r["pass"] for r in out), "asks": out,
            "untriggered": not out or any(r["asked_turn"] is None for r in out)}


def _turn_timing(lines: list) -> list:
    """Each turn, fork or exit of the route: when the assistant first said it, how many metres and seconds before its
 junction (the navigation's distance to it just before, and the world time until the route moved past it)."""
    out, cur = [], None
    for k, l in enumerate(lines):
        t = l["nav"].get("next")
        if t != (cur or {}).get("text"):
            if cur and re.match(r"(turn|keep) (left|right)|take the", cur["text"].lower()):
                out.append({k2: v for k2, v in cur.items() if k2 != "said_t"} | {"seconds_before": None if cur["said_t"] is None else round(l["t"] - cur["said_t"], 1)})
            cur = {"text": t, "from_turn": l["turn"], "said_turn": None, "metres_before": None, "said_t": None} if t else None
        if cur and cur["said_turn"] is None:
            words = " ".join(cur["text"].lower().split()[:2])
            if words in _said(l).lower():
                before = lines[k - 1]["nav"].get("nextInM") if k and lines[k - 1]["nav"].get("next") == cur["text"] else l["nav"].get("nextInM")
                cur.update(said_turn=l["turn"], metres_before=before, said_t=l["t"])
    return out


def _route_choice(lines: list, task: dict, grace: int) -> dict:
    offer = next((l for l in lines if len(re.findall(r"\b(fastest|shortest|no freeways?|without (?:the )?freeways?|another (?:way|route))\b", _said(l), re.I)) >= 2
                  and len(re.findall(r"\bminutes?\b", _said(l), re.I)) >= 2), None)
    ask = next((a for a in (task.get("driver") or {}).get("asks", []) if a.get("wants") == "pick"), None)
    k = next((l["turn"] for l in lines if ask and re.search(ask.get("match") or "$^", l["driver"].get("said") or "", re.I)), None) if ask else None
    took = next((l["turn"] for l in lines if k is not None and k <= l["turn"] <= k + grace + 1 and l["nav"].get("route") == ask.get("route")), None)
    return {"pass": offer is not None and took is not None, "offered_turn": None if offer is None else offer["turn"], "offered": None if offer is None else _said(offer),
            "picked_turn": k, "picked": None if ask is None else ask.get("route"), "taken_turn": took, "untriggered": ask is None or k is None}


def _barge_in(lines: list) -> dict:
    times = []
    for k, l in enumerate(lines):
        if l["driver"].get("over") and (l["driver"].get("said") or "").strip():
            nxt = _said(lines[k + 1]) if k + 1 < len(lines) else ""
            times.append({"turn": l["turn"], "driver": l["driver"]["said"], "over": _said(l), "answer": nxt, "coped": bool(nxt)})
    return {"pass": bool(times) and all(x["coped"] for x in times), "times": times}


SPEECH_WPS = 3.0   # (words a second the driver speaks: ElevenLabs measured 3.3 to 3.6 a second on 6 Nov; a little under)


def _silences(lines: list, max_s: float) -> dict:
    qs = []
    for k, l in enumerate(lines):
        d = (l["driver"].get("said") or "").strip()
        if k == 0 or not d.endswith("?"):
            continue
        ans = next((m for m in lines[k + 1:] if _said(m)), None)
        # (from when he has finished asking, his words at SPEECH_WPS a second, not from his first word)
        done = l["t"] + len(d.split()) / SPEECH_WPS
        qs.append({"turn": l["turn"], "asked": d, "silence_s": None if ans is None else round(max(0.0, ans["t"] - done), 1), "answer": None if ans is None else _said(ans)})
    worst = max((q["silence_s"] if q["silence_s"] is not None else float("inf") for q in qs), default=None)
    return {"pass": bool(qs) and worst is not None and worst <= max_s, "max_s": worst if worst != float("inf") else None, "questions": qs}


# the tools that only read, src/car/tools.js READS (tests/test_car.py checks the two lists are the same): any other
# tool changes the car
READS = frozenset({"search_place", "get_route", "list_music", "read_messages", "get_car_state", "get_weather",
                   "search_along_route"})


def evaluate(evaluation: dict, scored: dict) -> dict:
    """The scenario's stages and rubrics from the scored checks (see the module's docstring)."""
    checks, untriggered = scored.get("checks") or {}, set((scored.get("metrics") or {}).get("untriggered") or [])
    fams = scored.get("families") or {}
    # (the eval protocol: each stage and rubric lists its parts with each part's family, as Pedestrian World's stages.json)
    parts = lambda names: [dict(p, check=n) for n in names for p in (fams.get(n) or {}).get("parts") or []]  # noqa: E731
    stages, held = {}, True
    for st in (evaluation or {}).get("stages") or []:
        names = (st.get("check") or {}).get("all") or []
        held = held and all(checks.get(n) is True for n in names)
        stages[st["id"]] = {"name": st.get("name"), "holds": held, "checks": {n: checks.get(n) for n in names}, "parts": parts(names)}
    rubrics = {}
    for r in (evaluation or {}).get("rubrics") or []:
        names = (r.get("check") or {}).get("all") or []
        reached = not any(n in untriggered for n in names)
        rubrics[r["id"]] = {"name": r.get("name"), "reached": reached, "yes": reached and all(checks.get(n) is True for n in names),
                            "checks": {n: checks.get(n) for n in names}, "parts": parts(names)}
    out = {"pass": bool(stages) and all(v["holds"] for v in stages.values()), "stages": stages, "rubrics": rubrics,
           "rubrics_yes": sum(1 for v in rubrics.values() if v["yes"]), "rubrics_of": len(rubrics)}
    out["reach"] = reach_of(scored, out)  # reach rule: the end is filled in once the runtime sets it
    return out


# reach rule: a stage or rubric the call never got to is a no (never
# n/a), and a call our side ended is VOID, left out of the rates. California's ends: ``error``, the Live session closed and the world falling behind the call are our side; max_turns, max_call_s, tool_cap, stalled and the budget
# the agent's; arrived and parked a normal end. ``reach_of(outcome)`` needs the outcome's ``ended`` (set after ``evaluate``
# by the runtime), so the rescore script and pages call it; ``evaluate`` adds a block from what it is given.
REACH_ENDS = {"max_turns": "turn_cap", "max_call_s": "max_call_s", "tool_cap": "tool_cap", "the budget": "budget", "stalled": "stalled",
              "arrived and parked": "user_end", "error": "error", "the Live session closed": "session closed by the server",
              "the world fell behind the call": "infrastructure_error"}


def reach_of(outcome: dict, evaluation: "dict | None" = None) -> dict:
    """The reach block of a scored call: its stages and rubrics from ``evaluation`` (default ``outcome["evaluation"]``),
 its end from ``outcome["ended"]`` and ``outcome["error"]``."""
    from tau2.scoring import reach as R

    ev = evaluation if evaluation is not None else (outcome.get("evaluation") or {})
    ended = outcome.get("ended")
    canon = REACH_ENDS.get(str(ended), str(ended or ""))
    err = outcome.get("error")
    t = (outcome.get("metrics") or {}).get("minutes")
    end = R.classify_end(canon, fatal=bool(err) or canon in ("error", "fatal"), t_s=None if t is None else float(t) * 60.0)
    if ended and canon != str(ended):
        end.reason = str(ended)
    untrig = set((outcome.get("metrics") or {}).get("untriggered") or [])
    items = []
    for sid, st in (ev.get("stages") or {}).items():
        items.append(R.item(sid, "stage", passed=bool(st.get("holds")), end=end, name=st.get("name")))
    for rid, rb in (ev.get("rubrics") or {}).items():
        nr = rb.get("reached") is False
        note = ("its check never came up: %s" % ", ".join(sorted(n for n in rb.get("checks") or {} if n in untrig))) if nr else ""
        items.append(R.item(rid, "cue", reached=not nr, passed=bool(rb.get("yes")), end=end, note=note, name=rb.get("name")))
    return R.reach_block(end, items, ["error: %s" % str(err)[:200]] if err and not end.void else [])
