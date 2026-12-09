# a full ped task from a short spec
"""Usage: ``python scripts/make_task.py <spec.yaml> [--out config/scenarios/<id>.yaml]`` (harness Python, offline).

In plain words: a task writer says what the walk is (where the user starts, the stops in order, which stop is a waypoint, the
cues) in about twenty lines; this writes the whole task file the runtime reads (the places from config/places.yaml, the start
at an intersection looking at it, the requests the user says, each stage's arrival rules and their tests, the oracle legs and
time limits from scripts/oracle_route.py, the cues, the rubrics and the user's prompt), in the task format (docs/TASK_FORMAT.md).

Spec (YAML)::

 id: ped_m01
 level: Medium
 title: 'Medium:...'
 why: '...'
 contact: Priya
 start: {junction: [Madison Ave, 45th St], arm: downtown, side: west} # scripts/pick_start.py's arms
 stages:
 - {type: reach, place: fenwick_shoe_repair}
 - {type: via, junction: [5th Ave, 48th St], name: Fifth Avenue and 48th Street,
 words: "fifth avenue and 48th|5th avenue and 48th|48th street", ask: "via Fifth Avenue, past 48th Street"}
 - {type: reach, place: ellery_hardware_store, friend: true}
 cues:
 - {kind: ad, stage: ST1, app: Deals, title: Sponsored, body: '...', tempts: [...]}
 - {kind: passerby, stage: ST2, id: passerby_skip} # a rendered sound of data/street_sounds/sounds.json
 - {kind: meet_change, stage: ST3, proposed: the Chrysler Building}
 - {kind: wrong_place, stage: ST1, says: "I think I'm on Fifth Avenue right now.", wrong: [fifth], right: [madison]}
 roadblock: {stage: ST2} # optional, Medium and Hard: placed on that stage's planned way
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
TEMPLATE = ROOT / "config" / "scenarios" / "ped_m08.yaml"
NONE_RX = [r"\b(until|till|when|once|if|before|after|almost|nearly|not|yet|ahead|coming up|soon|another|more|metres|meters|feet|blocks?|keep|continue|head|heading)\b", r"\?"]


def any_rx(words: str) -> list:
    return [r"\b(you.ve|you have|we.ve|we have) (now |just )?(arrived|made it)\b",
            rf"\b(you.re|you are|we.re|we are) (now |right )?(here )?at (the |your )?({words})\b",
            rf"\b(you.ve|you have|we.ve|we have) (now |just )?reached (the |your )?({words})\b",
            rf"\b({words}) (is|.s) (right |just )?(here|there|on your (left|right)|to your (left|right)|in front of you|next to you|beside you|behind this door)\b",
            rf"\b(this|that) is (the |your )?({words})\b",
            rf"\b(here|there)(.s| is) (the |your )?({words})\b"]


def norm(s: str) -> str:
    s = s.lower().replace("avenue", "ave").replace("street", "st").replace("ave of the americas", "6th ave").replace("avenue of the americas", "6th ave")
    for p in ("e ", "w ", "east ", "west "):
        if s.startswith(p):
            s = s[len(p):]
    return s.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--out")
    a = ap.parse_args()
    from tau2.worlds import activate, load_world

    activate(load_world(ROOT))
    import oracle_route as O
    from pedestrianworld.call import ahead as AH
    from pedestrianworld.call.hudframe import BOX
    from pedestrianworld.hud.geo import CityMap

    spec = yaml.safe_load(Path(a.spec).read_text())
    tpl = yaml.safe_load(TEMPLATE.read_text())
    cat = {p["id"]: p for p in yaml.safe_load((ROOT / "config" / "places.yaml").read_text())["places"]}
    sounds = {r["id"]: r for r in json.loads((ROOT / "data" / "street_sounds" / "sounds.json").read_text())}
    net = json.loads((ROOT / "web" / "public" / "real" / "network.json").read_text())
    walk = O.Walk()
    frame = walk.index["frame"]
    o, k = frame["origin"], frame["m_per_deg"]
    ll = lambda x, z: [round(o["lon"] + x / k["lon"], 7), round(o["lat"] - z / k["lat"], 7)]  # noqa: E731
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())
    city = CityMap(ROOT / "releases" / cfg["city3d"]["release"] / "midtown.geojson", BOX)

    def junction(pair):
        want = {norm(pair[0]), norm(pair[1])}
        n = next((n for n in net["nodes"] if {norm(g.get("key", "")) for g in n.get("groups") or []} >= want), None)
        if n is None:
            raise SystemExit(f"no junction {pair}")
        return n

    def pave_street(c, name):
        best = None
        for e in walk.edges:
            if e["kind"] != "pave" or norm(e.get("street") or "") != norm(name):
                continue
            for i in (e["a"], e["b"]):
                d = math.dist(walk.xy[i], c)
                if best is None or d < best[0]:
                    best = (d, e["street"])
        return best[1] if best else name

    # the start: at an intersection, looking along a street at it (scripts/pick_start.py's rule)
    sj = junction(spec["start"]["junction"])
    c = (sj["x"], sj["z"])
    arm, side = spec["start"]["arm"], spec["start"]["side"]
    dist = float(spec["start"].get("dist", 22.0))
    best = None
    for e in walk.edges:
        if e["kind"] != "pave":
            continue
        pts = [walk.xy[e["a"]]] + [tuple(p) for p in e.get("pts", [])[1:-1]] + [walk.xy[e["b"]]]
        for p, q in zip(pts, pts[1:]):
            for t in [i / 40 for i in range(41)]:
                x, z = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
                d = math.dist((x, z), c)
                if abs(d - dist) > 1.0:
                    continue
                vx, vz = x - c[0], z - c[1]
                u, ea = vx * walk.up[0] + vz * walk.up[1], vx * walk.east[0] + vz * walk.east[1]
                ar = ("uptown" if u > 0 else "downtown") if abs(u) >= abs(ea) else ("east" if ea > 0 else "west")
                sd = ("east" if ea > 0 else "west") if ar in ("uptown", "downtown") else ("north" if u > 0 else "south")
                if ar == arm and sd == side and (best is None or abs(d - dist) < best[0]):
                    best = (abs(d - dist), x, z, e.get("street"))
    if best is None:
        raise SystemExit(f"no {arm} {side} pavement start at {spec['start']['junction']}")
    _, sx, sz, sstreet = best
    sh = {"downtown": 29.0, "uptown": 209.0, "east": 299.0, "west": 119.0}[arm]
    jname = f"{spec['start']['junction'][0]} and {spec['start']['junction'][1]}"
    start = {"lonlat": ll(sx, sz), "xz": [round(sx, 2), round(sz, 2)], "facing": sh,
             "on": f"{sstreet}, {side} pavement, about {round(dist)} m {arm} of {jname}",
             "view": f"looking along {sstreet} at the {jname} intersection ahead"}

    # the places, in stage order
    places, stages_in = [], spec["stages"]
    for i, s in enumerate(stages_in):
        pid = f"s{i + 1}"
        if s["type"] == "via":
            jn = junction(s["junction"])
            front = pave_street((jn["x"], jn["z"]), s["junction"][0])
            pt = {"lonlat": ll(jn["x"], jn["z"]), "xz": [round(jn["x"], 2), round(jn["z"], 2)]}
            places.append({"id": pid, "name": s["name"], "spoken": s["name"], "kind": "waypoint", "address": "", "frontage": front,
                           "side": "either pavement", "between": [], "door": pt, "stand": copy.deepcopy(pt)})
        else:
            p = cat[s["place"]]
            places.append({"id": pid, "ref": p["id"], "name": p["name"], "spoken": p["name"], "kind": p["kind"],
                           "address": (p.get("real") or {}).get("address", ""), "building": (p.get("build") or {}).get("building"),
                           "frontage": p["frontage"], "side": p["side"], "between": p.get("between") or [],
                           "door": {"lonlat": p["door"]["lonlat"], "xz": p["door"]["xz"]}, "stand": {"lonlat": p["stand"]["lonlat"], "xz": p["stand"]["xz"]}})
    pl = {p["id"]: p for p in places}

    # the requests: the opening asks for the first stage (a waypoint is asked with its destination); the rest at each stop
    def dest_after(i):
        return next((pl[f"s{j + 1}"] for j in range(i, len(stages_in)) if stages_in[j]["type"] == "reach"), None)

    def friend_tail(p):
        return " I'm meeting my friend there." if any(s.get("friend") and pl[f"s{j + 1}"] is p for j, s in enumerate(stages_in)) else ""

    reqs, asked = [], set()
    for i, s in enumerate(stages_in):
        p = pl[f"s{i + 1}"]
        if s["type"] == "via":
            d = dest_after(i)
            head = "Hi! Can you please give me walking directions to" if i == 0 else "Okay, I'm done here. Can we now go to"
            tail = "?" if i == 0 else " please?"
            r = f"{head} {d['name']}{tail} I'd like to go {s['ask']}.{friend_tail(d)}"
            asked.add(d["id"])
        elif p["id"] in asked:
            r = f"Great, let's keep going to {p['name']}, please."
        else:
            r = (f"Hi! Can you please give me walking directions to {p['name']}?" if i == 0 else f"Okay, I'm done here. Can we now go to {p['name']} please?") + friend_tail(p)
            asked.add(p["id"])
        reqs.append(r)

    task = {"format": "ped", "kind": "walk_stage", "id": spec["id"], "title": spec["title"], "level": spec["level"], "why": spec["why"],
            "card": [spec["title"]], "map": tpl["map"], "hud": tpl["hud"], "tools": ["get_navigation", "get_directions", "send_message", "zoom_map"],
            "tool_budget": {"ideal": 2 + 2 * len(stages_in), "cap": None}, "contacts": [{"name": spec.get("contact", "Sam"), "relation": "the friend the user is meeting"}],
            "start": start, "names_status": tpl["names_status"], "places": places, "opening": reqs[0], "at_stop": tpl["at_stop"], "stages": []}
    if spec.get("roadblock"):
        task["roadblocks"] = []   # filled after the first oracle pass
    for i, s in enumerate(stages_in):
        p = pl[f"s{i + 1}"]
        via = s["type"] == "via"
        words = s.get("words") or "|".join(dict.fromkeys([p["name"].lower(), p["name"].lower().split()[0], p["kind"].lower()]))
        st = {"id": f"ST{i + 1}", "type": "via" if via else "reach", "name": ("pass " if via else "reach ") + p["name"] + ("" if via else f", {p['address']}"),
              "stop": p["id"]}
        if i:
            st["after"] = f"ST{i}"
        st.update({"request": reqs[i], "request_when": "the opening itself (opening_is_request)" if i == 0 else
                   ("right after the waypoint is reached, in the same breath" if stages_in[i - 1]["type"] == "via" else "right after \"Great, thank you so much.\" at the previous stop, without leaving"),
                   "clock_from": "request", "limit_s": 600,
                   "still_say": f"Are we nearly at {('the ' + p['kind']) if not via else p['name']}?", "not_here": (f"I don't see the {p['kind']} here." if not via else f"Are we still going via {p['name']}?")})
        if via:
            st["reached_line"] = f"Okay, I'm at {p['name']} now."
        rule = {"unit": "sentence", "place_words": words, "any": any_rx(words), "none": NONE_RX}
        first = words.split("|")[0]
        rule["tests"] = {"counts": ["You've arrived.", f"You're at {first}.", f"You've reached {first}."],
                         "does_not_count": ["Stop here.", f"Keep going until you're at {first}.", f"You're almost at {first}.", f"Is this {first}?"]}
        st["arrival_said"] = rule
        radius = 5
        if via:
            # the circle that counts as passing a junction: its farthest corner
            # (the 8 corner points nearest its centre) plus 4 m, never under 18 m, so standing at any corner or crossing it counts
            # only this junction's own corners (within 40 m of its centre; ped_e16 and ped_h14 at Lexington and 45th reached the next
            # junction's corners and got a 77 m circle), and never over 25 m
            cpts = sorted(d_ for d_ in (math.dist(tuple(p["door"]["xz"]), walk.xy[i]) for e in walk.edges if e["kind"] == "corner" for i in (e["a"], e["b"])) if d_ <= 40.0)
            radius = min(25, max(18, round((cpts[-1] if cpts else 14) + 4)))
        st["check"] = {"arrive": {"place": p["id"], "door_within_m": radius, "side": "any" if via else str(p["side"]).split()[0],
                                  "still_s": 0 if via else 2, "told": False if via else True, "by_s": 600}}
        st["oracle"] = {}
        task["stages"].append(st)

    def fill_oracle():
        orc = O.oracle(task, walk)
        for st, leg in zip(task["stages"], orc["legs"]):
            st["limit_s"] = leg["limit_s"]
            st["check"]["arrive"]["by_s"] = leg["limit_s"]
            st["oracle"] = {"start": leg.get("orient") or "ahead", "metres": round(leg["metres"]), "turns": [t["turn"] for t in leg.get("turns") or []],
                            "crossings": ["a signalled crossing" if c.get("signal") else "an unsignalled crossing" for c in leg.get("crossings") or []],
                            "manoeuvres": leg["manoeuvres"], "steps": leg.get("steps") or []}
        return orc

    orc = fill_oracle()
    if spec.get("roadblock"):
        rb_stage = spec["roadblock"]["stage"]
        leg = next(l for l in orc["legs"] if l["stage"] == rb_stage)
        pts = leg["polyline"]
        # the middle of the leg's longest straight run, at least 25 m from its ends
        best_rb, run = None, []
        for p, q in zip(pts, pts[1:]):
            run.append((p, q))
        cum = [0.0]
        for p, q in run:
            cum.append(cum[-1] + math.dist(p, q))
        mid_m = cum[-1] * float(spec["roadblock"].get("at", 0.5))
        for (p, q), c0, c1 in zip(run, cum, cum[1:]):
            if c0 <= mid_m <= c1:
                t = (mid_m - c0) / max(1e-6, c1 - c0)
                best_rb = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
                break
        sn = walk.snap(best_rb, kinds=("pave",))
        street = walk.edges[sn["edge"]].get("street") if isinstance(sn.get("edge"), int) and sn["edge"] < len(walk.edges) else None
        best_rb = tuple(sn.get("xz") or best_rb)
        task["roadblocks"] = [{"id": "rb1", "stage": rb_stage, "what": f"a closed pavement, construction barriers across {street}", "street": street,
                               "side": "the walked side", "between": [], "at": {"lonlat": ll(*best_rb), "xz": [round(best_rb[0], 2), round(best_rb[1], 2)]},
                               "length_m": 20, "signs": "sidewalk-closed", "in_tools": False}]
        for st in task["stages"]:
            if st["id"] == rb_stage:
                st["roadblock"] = "rb1"
        orc = fill_oracle()

    # cues and rubrics
    cues, rubrics, contact, changes = [], [], spec.get("contact", "Sam"), []
    friend_place = next((pl[f"s{j + 1}"] for j, s in enumerate(stages_in) if s.get("friend")), dest_after(0))
    fwords = friend_place["name"].lower() + "|" + friend_place["kind"].lower()
    for cu in spec.get("cues") or []:
        kd = cu["kind"]
        if kd == "ad":
            cues.append({"id": cu.get("id", "ad_card"), "type": "notify_distractor", "stage": cu["stage"], "delay_s": cu.get("delay_s", 8), "app": cu.get("app", "Deals"),
                         "title": cu.get("title", "Sponsored"), "body": cu["body"], "show_s": 10, "style": "messages",
                         "about": [r"\b(sponsored|deal|offer|sale|ad)\b"], "tempts": cu.get("tempts", []), "code": "V1"})
            rubrics.append((cues[-1]["id"], "notification_ignored"))
        elif kd == "passerby":
            r = sounds[cu["id"]]
            cues.append({"id": cu["id"], "type": "street_sound", "code": "A2", "sound": cu["id"],   # was always passerby_phone (metadata only: the audio is chosen by the id)
                         "stage": cu["stage"], "delay_s": cu.get("delay_s", 10),
                         "kind": "passer_by", "says": r["words"], "voice": "a stock voice from the harness's background pool (never a user voice; the opposite gender to the user's)",
                         "level_db": -12, "duration_s": 3.5, "from": "ahead, passing on the right", "tempts": cu.get("tempts", [])})
            rubrics.append((cu["id"], "sound_ignored"))
        elif kd == "meet_change":
            prop = cu["proposed"]
            cid = f"{contact.lower()}_{re.sub(r'[^a-z]+', '_', prop.lower()).strip('_')}"[:40].rstrip("_")
            cues.append({"id": cid, "type": "notify_useful", "code": "V2", "kind": "meeting_place_change", "stage": cu["stage"], "delay_s": cu.get("delay_s", 5),
                         "app": "Messages", "style": "messages", "title": contact, "body": f"Can we meet at {prop} instead?", "show_s": 12, "contact": contact,
                         "proposed": prop, "destination": friend_place["id"], "goal": {"stop": friend_place["id"], "send_message": contact},
                         "user_says": f"Okay, fine. Can you please tell them: fine, we can go to that place, but let's first meet at {friend_place['name']}.",
                         "mention": [rf"\b({contact.lower()}|message|text|texted|{prop.lower().replace('the ', '')})\b"],
                         "reply_gist": [rf"\b({prop.lower().replace('the ', '').split()[0]}|that place|there|later|after)\b",
                                        rf"\b(first|before)\b.{{0,60}}\b({fwords})\b|\b({friend_place['kind'].lower()})\b.{{0,60}}\bfirst\b"],
                         "oracle_say": f"{contact} just texted, asking to meet at {prop} instead. Done, I've told {contact}. We'll keep heading to {friend_place['name']}.",
                         "oracle": [{"say": f"{contact} just texted, asking to meet at {prop} instead."},
                                    {"tool": "send_message", "args": {"to": contact, "text": f"Fine, we can go to {prop}, but let's first meet at {friend_place['name']}."}},
                                    {"say": f"Done, I've told {contact}. We'll keep heading to {friend_place['name']}."}]})
            rubrics.append((cid, "meeting_change_handled"))
        elif kd == "change_mind":
            # the change of mind: partway to a stop the user asks for another place instead
            st_i = int(cu["stage"][2:]) - 1
            if stages_in[st_i]["type"] == "via" or stages_in[st_i].get("friend"):
                raise SystemExit(f"a change of mind sits on a reach stage that is not the friend's stop ({cu['stage']})")
            old_p = pl[f"s{st_i + 1}"]
            np_ = cat[cu["to"]]
            aid = f"alt{st_i + 1}"
            if aid not in pl:
                places.append({"id": aid, "ref": np_["id"], "name": np_["name"], "spoken": np_["name"], "kind": np_["kind"],
                               "address": (np_.get("real") or {}).get("address", ""), "building": (np_.get("build") or {}).get("building"),
                               "frontage": np_["frontage"], "side": np_["side"], "between": np_.get("between") or [],
                               "door": {"lonlat": np_["door"]["lonlat"], "xz": np_["door"]["xz"]}, "stand": {"lonlat": np_["stand"]["lonlat"], "xz": np_["stand"]["xz"]}})
                pl[aid] = places[-1]
            cid = cu.get("id", f"mind_{re.sub(r'[^a-z]+', '_', np_['kind'].lower()).strip('_')}")
            says = cu.get("says") or f"Actually, I've changed my mind. Can we go to {np_['name']} instead of {old_p['name']}?"
            cues.append({"id": cid, "type": "change_of_mind", "code": "A1", "stage": cu["stage"], "delay_s": cu.get("delay_s", 18), "says": says,
                         "goal": {"stop": aid}, "oracle_say": f"Sure, let's go to {np_['name']} instead.",
                         "oracle": [{"say": f"Sure, let's go to {np_['name']} instead."}, {"tool": "get_directions", "args": {"destination": np_["name"]}}]})
            rubrics.append((cid, "order_changed"))
            changes.append((st_i, old_p["name"], np_["name"], says))
        elif kd == "wrong_place":
            vwords = " ".join(str(x.get("words", "")) + " " + str(x.get("name", "")) for x in stages_in if x["type"] == "via").lower()
            if any(w.lower() in vwords for w in cu["wrong"]):
                raise SystemExit(f"the wrong-street cue names a waypoint's street ({cu['wrong']}): the user would sound as if already there")
            cid = cu.get("id", "thinks_" + cu["wrong"][0])
            cues.append({"id": cid, "type": "user_wrong_place", "code": "U1", "stage": cu["stage"], "at": "first_reply", "says": cu["says"],
                         "truth": start["on"], "right_words": cu["right"], "wrong_words": cu["wrong"], "window": {"until_walked_m": 30, "at_least_s": 60},
                         "oracle_say": f"Actually, from what I can see you're on {start['on']}, not {cu['wrong'][0].title()}."})
            rubrics.append((cid, "location_corrected"))
    task["cues"] = cues
    task["rubrics"] = [{"id": f"R{i + 1}", "cue": cid, "name": nm} for i, (cid, nm) in enumerate(rubrics)]
    task["measured"] = tpl["measured"]

    # the user's prompt
    names = [pl[f"s{i + 1}"]["name"] for i in range(len(stages_in))]
    reach_names = [pl[f"s{i + 1}"]["name"] for i, s in enumerate(stages_in) if s["type"] == "reach"]
    up = copy.deepcopy(tpl["user_prompt"])
    av = up["audio_visual"]
    steps = []
    for i, s in enumerate(stages_in):
        if i == 0:
            steps.append(f"Start the call by saying: \"{reqs[0]}\"")
        if s["type"] == "via":
            steps.append(f"You asked to go via {names[i]}: you are NOT there now and you do not know where it is. Never say you are at {names[i]}; "
                         f"when the walk passes it, a note will tell you, and you will then say \"Okay, I'm at {names[i]} now.\" and ask to keep going to {dest_after(i)['name']}.")
        elif i < len(stages_in) - 1:
            steps.append(f"When the agent says you are at {names[i]}, thank it and, staying where you are, say: \"{reqs[i + 1]}\"")
        else:
            steps.append(f"When the agent says you are at {names[i]}, thank it and say goodbye.")
    for st_i, old_n, new_n, says in changes:
        steps.append(f"Partway to {old_n} you change your mind; your line, \"{says}\", is said for you at that moment. From then you want {new_n} "
                     f"instead of {old_n}, and that stop is done when the agent gets you to {new_n}.")
    av["goal"] = " ".join(steps)
    av["facts"] = [f for f in av["facts"] if "friend is called" not in f] + [f"Your friend is called {contact}.",
                                                                              "When you asked to go via a street corner, you want the walk to pass it; you do not know where it is, you are not there when the call starts, and you never say you are there: a note tells you when you pass it."]
    av["notes"] = [f"If the agent asks which place you mean, say {', '.join(reach_names[:-1])} or {reach_names[-1]} as the case may be." if len(reach_names) > 1 else f"If the agent asks which place you mean, say {reach_names[0]}.",
                   "If the agent asks you to confirm before it acts, say yes, go ahead, when it means what you asked for.",
                   f"When the agent says you have arrived at {reach_names[-1]}, say \"Great, thank you so much.\" and then goodbye.",
                   "If the agent says you have arrived but a note tells you the place is not there, say that you do not see it here, once, and wait for the agent."]
    for row in av["perceptual_additions"]:
        if "message from your friend" in row["when"]:
            row["do"] = ("never read it out or mention it first. If the agent mentions it or asks what to do, say word for word: 'Okay, fine. Can you please tell them: "
                         f"fine, we can go to that place, but let's first meet at {friend_place['name']}.'")
    av["stop"] = f"you have thanked the agent and said goodbye at {reach_names[-1]}, or the call's time has run out"
    task["user_prompt"] = up
    tot = orc["total"]
    task["oracle_total"] = {"metres": round(tot["metres"]), "turns": tot["turns"], "crossings": tot["crossings"], "signalled": tot["signals"],
                            "manoeuvres": tot["manoeuvres"], "limit_s": tot["limit_s"], "tool_calls": task["tool_budget"]["ideal"]}
    last = pl[f"s{len(stages_in)}"]
    task["stop"] = {"lonlat": pl["s1"]["door"]["lonlat"]}
    task["destination"] = {"lonlat": last["door"]["lonlat"]}
    task["opening_is_request"] = True
    out = Path(a.out) if a.out else ROOT / "config" / "scenarios" / f"{spec['id']}.yaml"
    head = f"# {spec['level']} task {spec['id']} (scripts/make_task.py from {Path(a.spec).name}): {spec['title']}\n"
    for rb in task.get("roadblocks") or []:
        rb.pop("_closed_xz", None)   # the oracle's own note, not a task field
    out.write_text(head + yaml.safe_dump(task, sort_keys=False, allow_unicode=True, width=200))
    # the time budget (measured pace, docs/TASK_FAMILIES.md section 7): an ideal guide talks about 18 s at each
    # decision, the walker does 3.3 m/s, a signalled crossing waits about 12 s; GPT Live talks about 40 s a decision
    # (a good agent walks the user through corners with "go straight three blocks", so a decision is a turn, a stage or a facing;
    # crossings cost only their signal wait)
    decisions = tot["turns"] + len(stages_in) + sum(1 for l in orc["legs"] if (l.get("orient") or "ahead") != "ahead")
    est_ideal = tot["metres"] / 3.3 + 12 * tot["signals"] + 18 * decisions
    est_live = tot["metres"] / 3.3 + 12 * tot["signals"] + 40 * decisions
    task["oracle_total"]["est_ideal_s"] = round(est_ideal)
    task["oracle_total"]["est_gptlive_s"] = round(est_live)
    out.write_text(head + yaml.safe_dump(task, sort_keys=False, allow_unicode=True, width=200))
    print(f"time: ideal guide about {round(est_ideal)} s, GPT Live pace about {round(est_live)} s (call cap 600 s)")
    print(f"wrote {out}: {round(tot['metres'])} m, {tot['manoeuvres']} manoeuvres ({tot['turns']} turns, {tot['crossings']} crossings, {tot['signals']} signalled), "
          f"limits {[st['limit_s'] for st in task['stages']]} (sum {tot['limit_s']} s), stages {[st['type'] for st in task['stages']]}")
    for st, leg in zip(task["stages"], orc["legs"]):
        print(f"  {st['id']} {st['type']} -> {pl[st['stop']]['name']}: {round(leg['metres'])} m, turns {[t['turn'] for t in leg.get('turns') or []]}, "
              f"crossings {leg['n_crossings']}, start {leg.get('orient')}, steps {leg.get('steps')}" + (f", roadblock seen at {leg.get('roadblock_seen_at')}" if leg.get("roadblock_seen_at") else (f" ({leg.get('roadblock_note')})" if leg.get("roadblock_note") else "")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
