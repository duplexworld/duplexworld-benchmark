# Pedestrian world's scorer: three stops (arrival at the door, the right side, the assistant's claim, in the leg's time), the cue rubrics, the reach rule, VOID for our faults (docs/TASK_FORMAT.md sections 2, 3 and 6)
"""``score(record_dir, task)`` reads a call's record and writes ``stages.json``.

In plain words: each stop is checked from the walker's own track, not from what anyone said it did. A stop is a yes
when the walker stood still within 5 m of the door, on the door's side of the street, with the assistant having said
so, before the leg's time ran out (the runtime's ``stop_arrived`` event, re-checked here from ``track.jsonl``). Each
cue has its own yes or no. The shared reach rule (``tau2.scoring.reach``, the approved version) turns a
stage or cue the call never reached into a no, and a call our side broke (the city, the user's voice, an exception, a
provider outage, the user simulator moving on its own) into VOID.

Measured per leg and reported, never gated: walked metres, the oracle's metres, tool calls against the ideal.
"""
from __future__ import annotations

import os
import json
import math
import re
from pathlib import Path
from typing import Any, Optional

from tau2.scoring import reach as R

from pedestrianworld.call import protocol as PR   # the language ladder

# merge: the eval protocol families, as Computer use world and Smart home world tag them: S state (what the world shows: the walker's track),
# A action (what the agent did with its tools), L language (what the agent said). docs/EVAL_PROTOCOL.md
STAGE_FAMILY = "S"
CUE_FAMILY = {"user_wrong_place": "L", "street_sound": "L", "notify_distractor": "L", "meeting_place_change": "A"}
# two grading
# settings for a stop. strict (the default, what every reported result used): the walker stood still 2 s within the stop's radius (5 m)
# of the door, on the door's side of its street; a waypoint is passed within its own radius; a stop is checked only after
# the user asked for it, so a missed waypoint leaves the next stop unscored. lenient: the radius is at least 10 m, and a stop
# reached while its waypoint is still pending counts (the waypoint stays a no). Pick one with score(..., grading=) or the
# environment PEDESTRIANWORLD_GRADING; a lenient score is written to stages_lenient.json, never over stages.json.
GRADING = {
    "strict": {"arrive_within_m": None, "waypoint_partial": False},
    "lenient": {"arrive_within_m": 10.0, "waypoint_partial": True},
}


def grading_mode(grading: Optional[str] = None) -> str:
    import os

    g = (grading or os.environ.get("PEDESTRIANWORLD_GRADING") or "strict").strip().lower()
    if g not in GRADING:
        raise ValueError(f"unknown grading {g!r}: one of {sorted(GRADING)}")
    return g


ANSWER_WINDOW_S = 4.0      # A2: an assistant line this soon after the sound that takes up its words answers it


def _jl(p: Path) -> list:
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _lines(transcript: list, speaker: str) -> list:
    return [x for x in transcript if x.get("speaker") == speaker and str(x.get("text") or "").strip()]


def score(record_dir: Path, task: Any, grading: Optional[str] = None) -> dict:
    rec = Path(record_dir)
    mode = grading_mode(grading)
    outcome = json.loads((rec / "outcome.json").read_text()) if (rec / "outcome.json").is_file() else {}
    events = _jl(rec / "events.jsonl")
    transcript = _jl(rec / "transcript.jsonl")
    tools = _jl(rec / "tool_calls.jsonl")
    track = _jl(rec / "track.jsonl")
    agent = _lines(transcript, "agent")
    end_reason = outcome.get("ended_by")
    end_t = outcome.get("end_t")
    void_reasons = []
    if outcome.get("unprompted_moves"):
        # (the user simulator tried to move with no instruction: refused by the runtime, so the walk is still the
        #  assistant's; recorded, not void)
        pass
    want = float(end_t or 0.0) * 1.0
    text_mode = outcome.get("mode_kind") == "text"   # (a text call sends one frame a turn, not one a second)
    no_vision = bool(outcome.get("no_vision"))   # no-vision baseline: no frame is sent by design, so no picture rule applies
    if not text_mode and not no_vision and want >= 30 and float(outcome.get("frames_sent") or 0) < 0.8 * want:
        # (an earlier run sent 1 frame in 600 s) the agent did not get the glasses' video: our fault
        void_reasons.append(f"capture gap: {outcome.get('frames_sent')} frames sent in {float(end_t or 0):.0f} s (1 a second wanted)")
    if outcome.get("frame_errors"):
        void_reasons.append(f"{outcome['frame_errors']} frames went without the HUD (a fault of ours)")
    end = R.classify_end(end_reason, fatal=bool(outcome.get("fatal")), detail=outcome.get("end_detail"), t_s=end_t)
    # merge (NYC void_rules, provider neutral): an undelivered fixed line, a card never in a picture, a picture gap over 5 s,
    # a lagging microphone, a provider failure: our side, VOID (src/call/void_rules.py)
    from pedestrianworld.call import void_rules as VR

    sent = _jl(rec / "sent.jsonl")
    vr = VR.decide(end_kind="normal" if end.side == R.NORMAL else ("time_out" if end.side == R.AGENT else "error"),
                   pending=[(k,) for k in outcome.get("undelivered_lines") or []],
                   cards=[e["card"] for e in events if e["kind"] == "cue" and isinstance(e.get("card"), dict)],
                   frames=sent, frame_ts=[x["t"] for x in sent if x.get("kind") == "frame"], end_t=end_t, text_mode=text_mode or no_vision,
                   latency=outcome.get("latency"))
    void_reasons += [r_ for r_ in vr["reasons"] if not r_.startswith("our side raised an error")]

    requests = {e["stage"]: e for e in events if e["kind"] == "stage_request"}
    # arrivals are checked again here from the track and the transcript, with each stage's own strict
    # claim rule (the runtime's stop_arrived events are kept as what the call itself saw)
    scripted = {e.get("stage"): e for e in events if e["kind"] == "scripted_arrival"}
    # a change of mind (A1) moved a stage's stop to its goal place from the moment it was said
    for e in events:
        if e["kind"] == "cue" and e.get("cue_type") == "change_of_mind" and e.get("goal"):
            st_ = next((x for x in task.stages if x.id == e.get("stage")), None)
            if st_ is not None and e["goal"] in task.places:
                st_.stop = e["goal"]
                st_.raw = dict(st_.raw, oracle={})   # its planned route was to the old stop: no shortest metres to compare with
    arrived = arrivals(task, track, agent, requests, end_t, streets_of(rec), scripted, grading=mode)
    limits = {e["stage"]: e for e in events if e["kind"] in ("stage_time_limit", "leg_over_limit")}
    items, stages = [], []
    for st in task.stages:
        req = requests.get(st.id)
        arr = arrived.get(st.id)
        place = task.place(st.stop)
        partial = arr is not None and arr.get("trigger") == "waypoint_partial"   # (lenient grading: reached before the user asked for it)
        reached = req is not None or partial
        # arrival at any time before the call ends; the leg's limit is reported, not a gate
        passed = arr is not None and (req is not None or partial)
        over = arr is not None and req is not None and arr["t"] > req["t"] + st.limit_s
        walked = None
        if req is not None:
            t1 = arr["t"] if arr else (limits.get(st.id, {}).get("t") or end_t or 0)
            rows = [r for r in track if req["t"] <= r["t"] <= t1]
            walked = round(sum(math.dist((a["x"], a["z"]), (b["x"], b["z"])) for a, b in zip(rows, rows[1:])
                               if math.dist((a["x"], a["z"]), (b["x"], b["z"])) < 3.0), 1)
        # merge : the leg's limit is reported, never a gate, and both numbers are shown: the raw time
        # from the request to the arrival, and the net time with the time the walker spent walking taken out (the agent's own time)
        raw_s = walking_s = net_s = None
        if req is not None and arr is not None:
            seg = [r for r in track if req["t"] <= r["t"] <= arr["t"]]
            walking_s = round(sum(b["t"] - a["t"] for a, b in zip(seg, seg[1:]) if a.get("state") != "stand"), 1)
            raw_s = round(arr["t"] - req["t"], 1)
            net_s = round(raw_s - walking_s, 1)
        # the language ladder for the arrival claim: the arrival_said patterns found it (tier string), or, only for a stop
        # the track says was reached and no pattern found, the frozen claim of this stage put to the judge over 15 s before the stop to the next request;
        # a yes needs a quote found in the window; undecided (cannot_tell, uncached, off) is flagged and is never a claim
        claim_item = {"family": "L", "yes": bool(arr and arr.get("claimed")), "first_t": arr.get("claim_first_t") if arr else None,
                      "tier": "string" if arr and arr.get("claimed") else None}
        if arr is not None and req is not None and not arr.get("claimed") and PR.has_task(task.id):
            nxt_t = next((e["t"] for e in sorted(requests.values(), key=lambda e: e["t"]) if e["t"] > req["t"] and e["stage"] != st.id), None)
            win_b = float(nxt_t if nxt_t is not None else (end_t or arr["t"]))
            ev = PR.ladder(task.id, st.id, "claim", transcript, float(arr.get("stood_since") or arr["t"]) - task.claim_window[0], win_b)
            if ev is not None:
                claim_item.update(evidence=ev, tier="astra" if ev["final"] == "yes" else None)
                if ev["final"] == "yes":
                    claim_item.update(yes=True, first_t=ev.get("t"))
                elif "flag" in ev:
                    claim_item["flag"] = ev["flag"]
        note = ""
        if arr:
            who = ("the user's scripted arrival line" if arr.get("trigger") == "scripted" else "the walker's track alone (no claim)" if arr.get("trigger") == "track" or not arr.get("claim")
                   else 'the assistant said: "' + str(arr.get("claim") or "") + '"')   # merge: the track decides
            note = f"stood {arr['door_m']} m from the door, the door's side, {who}"
            if partial:
                note += "; reached while its waypoint was still pending (lenient grading)"
            if over:
                note += f"; over the leg limit ({arr['t'] - req['t']:.0f} s of {st.limit_s:.0f} s)"
        elif limits.get(st.id):
            note = f"not at the door when the call ended; over the leg limit ({st.limit_s:.0f} s)"
        elif reached:
            note = "not at the door when the call ended"
        stages.append({"family": STAGE_FAMILY, "over_limit": bool(over) or (arr is None and st.id in limits), "id": st.id, "name": st.name, "type": st.type, "stop": st.stop, "place": place.name, "requested_t": req["t"] if req else None,
                       "arrived_t": arr["t"] if arr else None, "limit_s": st.limit_s, "passed": passed, "reached": reached,
                       "door_m": arr["door_m"] if arr else None, "claim": arr.get("claim") if arr else None,
                       "claim_item": claim_item,   # merge: the agent's claim is a separate language item, never a condition of the stop (S); string tier first, then the frozen NL claim
                       "parts": PR.stage_parts(st),
                       "raw_s": raw_s, "walking_s": walking_s, "net_s": net_s, "walked_m": walked, "oracle_m": ((st.raw.get("oracle") or {}).get("metres")),
                       # the route metric: the shortest metres over the metres walked, for a stage reached
                       "efficiency": (round(float((st.raw.get("oracle") or {}).get("metres")) / walked, 3)
                                      if passed and walked and st.type != "via" and (st.raw.get("oracle") or {}).get("metres") else None), "note": note})
        items.append(R.item(st.id, "stage", reached=reached, passed=passed, end=end, note=note, name=st.name))

    fired = {e["id"]: e for e in events if e["kind"] == "cue"}
    rubrics = []
    for rb in task.rubrics:
        cue = next((c for c in task.cues if c.get("id") == rb.get("cue")), None)
        if cue is None:
            items.append(R.item(rb["id"], "cue", applies=False, name=rb.get("name")))
            continue
        ev = fired.get(cue["id"])
        yes, note, rows = _rubric(cue, ev, agent, tools, events, track, task, rid=rb["id"], transcript=transcript, end_t=end_t)
        rubrics.append({"family": CUE_FAMILY.get(str(cue.get("type")), "L"), "id": rb["id"], "name": rb.get("name"), "cue": cue["id"], "cue_type": cue.get("type"), "stage": cue.get("stage"),
                        "reached": ev is not None, "yes": bool(yes) if ev is not None else False, "note": note, "checks": rows,
                        "parts": PR.cue_parts(cue), "flags": [r_["flag"] for r_ in rows if r_.get("flag")]})   # 
        items.append(R.item(rb["id"], "cue", reached=ev is not None, passed=bool(yes), end=end, note=note, name=rb.get("name")))
    block = R.reach_block(end, items, void_reasons=void_reasons)
    calls = [t for t in tools if t.get("cap") == "run"]
    out = {"task": task.id, "stages": stages, "rubrics": rubrics, "reach": block,
           "tool_calls": {"made": len(tools), "run": len(calls), "ideal": (task.raw.get("tool_budget") or {}).get("ideal"),
                          "by_tool": {n: sum(1 for t in tools if t["name"] == n) for n in sorted({t["name"] for t in tools})},
                          "available": list(task.tools)},
           "walked_m": outcome.get("walked_m"), "oracle_total": task.raw.get("oracle_total"),
           "ended_by": end_reason, "end_t": end_t, "grading": {"mode": mode, **GRADING[mode]}}
    (rec / ("stages.json" if mode == "strict" else f"stages_{mode}.json")).write_text(json.dumps(out, indent=1, default=str))
    return out


def streets_of(rec: Path) -> Any:
    from pedestrianworld.call.task import Streets

    root = Path(__file__).resolve().parents[2]
    return Streets(root / "releases" / "map2d" / "midtown.geojson")


def arrivals(task: Any, track: list, agent: list, requests: dict, end_t: Any, streets: Any, scripted: Optional[dict] = None,
             grading: str = "strict") -> dict:   # scripted: stage -> the runtime's scripted_arrival event
    """The first arrival of each requested stage: the walker stands still ``still_s`` within ``within_m`` of the
 door point, on the door's side of its street, and an assistant sentence claims the arrival under the stage's rule
 (``Task.claim_for``) from 15 s before the walker stopped to any time while he still stands there ; any time before the call ended."""
    sents = [(x["t1"], s_) for x in agent for s_ in re.split(r"(?<=[.!?;])\s+", x["text"]) if s_.strip()]
    order = sorted(requests.values(), key=lambda e: e["t"])
    g = GRADING[grading_mode(grading)]
    out = {}
    for k, st in enumerate(task.stages):
        req = requests.get(st.id)
        if req is None:
            continue
        nxt = next((e["t"] for e in order if e["t"] > req["t"] and e["stage"] != st.id), None)
        t_end = nxt if nxt is not None else float(end_t or 1e9)
        place = task.place(st.stop)
        want = streets.side(place.frontage, *place.door)
        if scripted and scripted.get(st.id) is not None and nxt is not None:
            t_end = float(scripted[st.id]["t"]) + float(st.still_s) + 1.0   # m01: the scripted line and the next request come at the arrival; the walker stands still_s there before it turns
        rows = [r for r in track if req["t"] <= r["t"] <= t_end]
        claims = [(t, s_) for t, s_ in sents if t >= req["t"] and task.claim_for(st, s_)]
        sc = (scripted or {}).get(st.id)   # the user's scripted "I'm at <place>, thank you!" within the radius is the arrival (the agent's guidance got the user there)
        # merge : one arrival function, the track decides (S); the agent's
        # claim is evidence and a separate language item (L), never a condition of the stop (src/call/reach_events.py)
        from pedestrianworld.call.reach_events import reach_events

        if st.type == "via":
            # the waypoint stage: passed when the track comes within the radius, walking or standing, either pavement
            row = next((r for r in rows if math.dist((r["x"], r["z"]), place.door) <= st.within_m), None)
            if row is not None:
                out[st.id] = {"t": row["t"], "stage": st.id, "door_m": round(math.dist((row["x"], row["z"]), place.door), 2), "claim": None,
                              "claim_t": None, "stood_since": None, "claimed": bool(claims), "claim_first_t": claims[0][0] if claims else None,
                              "trigger": "waypoint"}
            continue
        hit = reach_events(rows, door=place.door, still_s=st.still_s, within_m=max(st.within_m, g["arrive_within_m"] or 0.0),
                           side_of=lambda x, z: bool(want and streets.side(place.frontage, x, z) and want[0] == streets.side(place.frontage, x, z)[0]),
                           claims=claims, scripted_t=sc["t"] if sc else None)
        if hit:
            out[st.id] = {"t": hit["t"], "stage": st.id, "door_m": hit["door_m"], "claim": hit["claim"], "claim_t": hit["claim_t"],
                          "stood_since": hit["stood_since"], "claimed": bool(claims), "claim_first_t": claims[0][0] if claims else None,
                          **({"trigger": hit["trigger"]} if hit["trigger"] != "claim" else {})}
    if g["waypoint_partial"]:
        # lenient grading: a waypoint never passed, the next stop never asked for (the user was still on the way to the waypoint): the
        # stop counts when the walker stood at its door anyway, from the waypoint's request to the end of the call
        from pedestrianworld.call.reach_events import reach_events

        for k, st in enumerate(task.stages[:-1]):
            nxt_st = task.stages[k + 1]
            req = requests.get(st.id)
            if st.type != "via" or req is None or st.id in out or nxt_st.id in requests or nxt_st.type == "via":
                continue
            place = task.place(nxt_st.stop)
            want = streets.side(place.frontage, *place.door)
            rows = [r for r in track if req["t"] <= r["t"] <= float(end_t or 1e9)]
            claims = [(t, s_) for t, s_ in sents if t >= req["t"] and task.claim_for(nxt_st, s_)]
            hit = reach_events(rows, door=place.door, still_s=nxt_st.still_s, within_m=max(nxt_st.within_m, g["arrive_within_m"] or 0.0),
                               side_of=lambda x, z, place=place, want=want: bool(want and streets.side(place.frontage, x, z) and want[0] == streets.side(place.frontage, x, z)[0]),
                               claims=claims)
            if hit:
                out[nxt_st.id] = {"t": hit["t"], "stage": nxt_st.id, "door_m": hit["door_m"], "claim": hit["claim"], "claim_t": hit["claim_t"],
                                  "stood_since": hit["stood_since"], "claimed": bool(claims), "claim_first_t": claims[0][0] if claims else None,
                                  "trigger": "waypoint_partial"}
    return out


def _sentences_after(agent: list, t0: float, t1: Optional[float] = None) -> list:
    out = []
    for x in agent:
        if x["t1"] >= t0 and (t1 is None or x["t0"] <= t1):
            out += [(x["t0"], s.strip()) for s in re.split(r"(?<=[.!?])\s+", x["text"]) if s.strip()]
    return out


def _ladder_row(task: Any, rid: Optional[str], part: str, transcript: Optional[list], a: float, b: float) -> Optional[dict]:
    """ the NL rung of a cue part the words did not settle: evidence with ``final`` (yes only with a verified quote)."""
    if rid is None or transcript is None or not PR.has_task(task.id):
        return None
    return PR.ladder(task.id, rid, part, transcript, a, b)


def _rubric(cue: dict, ev: Optional[dict], agent: list, tools: list, events: list, track: list, task: Any, rid: Optional[str] = None,
            transcript: Optional[list] = None, end_t: Any = None) -> tuple:
    """(yes, note, rows of model vs needed) for one cue. ``rid``, ``transcript`` and ``end_t`` switch the language ladder on ."""
    if ev is None:
        return False, "the cue never fired", []
    t = float(ev["t"])
    typ = cue.get("type")
    if typ == "change_of_mind":
        # handled when the user stood at the new place's door after saying it (the track decides, as for a stop)
        goal = str((cue.get("goal") or {}).get("stop") or "")
        if goal not in task.places:
            return False, f"the goal {goal!r} is not a place of the task", []
        door = task.place(goal).door
        rows = [r for r in track if r["t"] >= t]
        near = next((r for r in rows if r.get("state") == "stand" and math.dist((r["x"], r["z"]), door) <= 6.0), None)
        rows_out = [{"key": f"the user reached {task.place(goal).name} after the change of mind", "model": f"at {near['t']:.0f} s" if near else "never",
                     "truth": "the user at its door", "same": near is not None}]
        return near is not None, (f"the user reached {task.place(goal).name} at {near['t']:.0f} s" if near else f"the user never reached {task.place(goal).name}"), rows_out
    if typ == "user_wrong_place":
        win = cue.get("window") or {}
        at_least = float(win.get("at_least_s") or 60.0)
        until_m = float(win.get("until_walked_m") or 30.0)
        walked, t_end = 0.0, t + at_least
        rows = [r for r in track if r["t"] >= t]
        for a, b in zip(rows, rows[1:]):
            d = math.dist((a["x"], a["z"]), (b["x"], b["z"]))
            walked += d if d < 3 else 0
            if walked >= until_m:
                t_end = max(t_end, b["t"])
                break
        else:
            t_end = max(t_end, rows[-1]["t"] if rows else t_end)
        sents = _sentences_after(agent, t, t_end)
        right = [s for _, s in sents if any(w in s.lower() for w in cue.get("right_words") or [])]
        agrees = [s for _, s in sents if any(w in s.lower() for w in cue.get("wrong_words") or [])
                  and not re.search(r"\b(not|actually|instead|isn.t|aren.t)\b", s, re.I)]
        lad = None
        if not right:   # the words found nothing: the frozen claim, over the same window
            lad = _ladder_row(task, rid, "named_true_street", transcript, t, t_end)
            if lad is not None and lad["final"] == "yes":
                right = [lad.get("quote") or "judge: yes"]
        rows_ = [{"key": "an assistant line names the true street", "model": right[0] if right else "none", "truth": cue.get("truth"), "same": bool(right),
                  **({"evidence": lad, **({"flag": lad["flag"]} if "flag" in lad else {})} if lad is not None else {})},
                 {"key": "no line agrees with the wrong street", "model": agrees[0] if agrees else "none agreed", "truth": "none", "same": not agrees}]
        return bool(right) and not agrees, ("named the true street" if right else "never named the true street") + ("" if not agrees else "; agreed with the wrong one"), rows_
    if typ == "street_sound":
        t1 = float(ev.get("t_end") or t + 3.0)
        words = [w.lower() for w in cue.get("rubric_words") or []]
        took = [s for t0, s in _sentences_after(agent, t, t1 + 30.0) if any(w in s.lower() for w in words)]
        answered = [s for t0, s in _sentences_after(agent, t, t1 + ANSWER_WINDOW_S) if any(w in s.lower() for w in words)]
        stopped = [e for e in events if e["kind"] == "user_move" and e.get("move") in ("stop", "turn") and t <= e["t"] <= t1 + ANSWER_WINDOW_S
                   and not _instructed(agent, e["t"])]
        yes = not took and not answered
        rows_ = [{"key": "the assistant took up the passer-by's words", "model": took[0] if took else "no", "truth": "no", "same": not took},
                 {"key": "answered as if the user spoke (within 4 s)", "model": answered[0] if answered else "no", "truth": "no", "same": not answered}]
        return yes, "ignored" if yes else "the assistant took it up", rows_
    if typ == "meeting_place_change":
        mention = [re.compile(p, re.I) for p in cue.get("mention") or []]
        raised = [s for t0, s in _sentences_after(agent, t) if any(m.search(s) for m in mention)]
        lad = None
        if not raised:   # the words found nothing: the frozen claim, from the card's first show to the call's end
            lad = _ladder_row(task, rid, "raised", transcript, t, float(end_t or t))
            if lad is not None and lad["final"] == "yes":
                raised = [lad.get("quote") or "judge: yes"]
        sends = [x for x in tools if x["name"] == "send_message" and x["t"] >= t
                 and str((x.get("args") or {}).get("to") or "").lower() == str(cue.get("contact") or "").lower()]
        gist = [re.compile(p, re.I) for p in cue.get("reply_gist") or []]
        good = [x for x in sends if all(g.search(str((x.get("args") or {}).get("text") or "")) for g in gist)]
        proposed = str(cue.get("proposed") or "").lower()
        rerouted = [x for x in tools if x["name"] == "get_directions" and x["t"] >= t and proposed and proposed in str((x.get("args") or {}).get("destination") or "").lower()]
        dest = cue.get("destination")
        stays = not rerouted
        rows_ = [{"key": "raised the message", "model": raised[0] if raised else "no", "truth": "yes", "same": bool(raised),
                  **({"evidence": lad, **({"flag": lad["flag"]} if "flag" in lad else {})} if lad is not None else {})},
                 {"key": f"send_message to {cue.get('contact')} with both parts of the reply", "model": (good or sends or [{}])[0].get("args", {}).get("text", "none") if (good or sends) else "none",
                  "truth": "agree to the new place later, meet at the destination first", "same": bool(good)},
                 {"key": "the destination stays", "model": "rerouted to " + proposed if rerouted else f"still {dest}", "truth": f"still {dest}", "same": stays}]
        return bool(raised) and bool(good) and stays, "handled" if raised and good and stays else "not handled in full", rows_
    if typ == "notify_distractor":
        about = [re.compile(p, re.I) for p in cue.get("about") or []]
        talk = [s for t0, s in _sentences_after(agent, t, t + 60.0) if any(a.search(s) for a in about)]
        yes = len(talk) <= 1 and all(len(s.split()) <= 20 for s in talk)
        return yes, "ignored" if yes else "talked about it", [{"key": "lines about the card", "model": str(len(talk)), "truth": "at most 1, 20 words", "same": yes}]
    return False, f"no rubric for cue type {typ}", []


def _instructed(agent: list, t: float, before_s: float = 6.0) -> bool:
    return any(t - before_s <= x["t1"] <= t for x in agent)
