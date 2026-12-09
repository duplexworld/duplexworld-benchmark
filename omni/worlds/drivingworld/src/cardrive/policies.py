# C07, the drives' offline stand-ins: a scripted driver who follows the assistant's directions, and a scripted assistant who uses the tools
"""No model, no network: the stand-ins tests and builds drive with (``src/cardrive/brains.py`` has the live ones).

``ScriptedDriver`` asks for its destination, drives at its speed, and does what the assistant says, as a passenger's
directions: "at the next junction, turn right" (or keep left, or take the next exit) becomes that command; "you have
arrived" makes it park only when the car's authoritative navigation also reports arrival. It knows nothing of the
route itself: it hears only the assistant's words and sees its own text state. Held at a turn's line 20 s by the lane
it must cross, it goes straight on and says so. The task's asks
(``driver.asks``: at a turn, words to say, the AC or a song) are said when their turn comes.

``ScriptedAssistant`` hears the driver and sees the car's state (``get_car_state``): it finds and sets the
destination when asked, gives each instruction once when it changes and again, as "at the next junction", when its
junction is the car's next; says a new route, slow traffic and arrival; puts the wipers on in rain (and leaves the
headlights on auto, which comes on with them), the defroster on a misted windscreen, the AC when the driver is warm,
music when asked, a message when asked; C10: answers how long it is still from the navigation's figures, and leaves
small talk alone.
"""
from __future__ import annotations

import re
from typing import Any, Optional

FT = 0.3048
LANE_CALL_M = 1200.0  # (C11b: a fork's or an exit's lane called from this far ahead, three quarters of a mile)
TURN_LANE_CALL_M = 250.0  # (and a turn's on a street of several lanes, a block or two ahead)
ALERT_LANE_CALL_M = 1700.0  # (trial pacing 09: on a freeway alert's stage, the lane called from the 1 mile stage on)


def _distance(m: float) -> str:
    return f"{m / 1609.344:.1f} miles" if m >= 400 else f"{int(round(m / FT / 50) * 50)} feet"


class ScriptedDriver:
    kind = "scripted"

    # (the the driver asks up to 50 mph; the car never goes over the posted limit)
    def __init__(self, destination: str, *, mph: float = 50, asks: Optional[list[dict]] = None, first: Optional[str] = None,
                 arm_window_m: float = 0.0):
        self.destination, self.mph, self.asks, self.first = destination, mph, list(asks or []), first
        # (arm the manoeuvre: when > 0 a heard turn or exit is held (armed) and issued only once the car is
        # within this many metres of its junction's line, then kept issued until taken or the junction goes by, so a
        # correct instruction given earlier still lands at the point; 0 is the current behaviour, issued as it is heard)
        self.arm_window_m = float(arm_window_m or 0.0)
        self.waiting: list[dict] = []  # (C10: lines said over the agent, waiting for it to speak)
        self.turn, self.held, self.parked, self.pending = 0, 0.0, False, None
        # (C11b: the turn heard and not yet taken: asked for again each turn until the car takes it, inside the turn
        # window, or its junction goes by; and the junctions passed when it was heard)
        self.passed, self.asked_last = 0, None
        self.lane_side = None  # (C11b: the lane the agent said to move over to, right or left)
        # (buttons 2: the car's buttons as a person means them, web/src/car/drive.js; set by the run)
        self.buttons = 1
        self.queue: list = []                 # (the buttons heard and not yet pressed, one a turn)
        self.pressed_turn = self.pressed_lane = None

    def decide(self, obs: dict) -> dict:
        car, nav, heard = obs.get("car") or {}, obs.get("navigation") or {}, (obs.get("heard") or "").lower()
        said, command, args = "", None, {}
        k = self.turn
        self.turn += 1
        if k == 0:
            said = self.first or f"Hi. Can you take me to {self.destination}, please?"
            return self._out(said, "drive", {"mph": self.mph})
        # (the Park tasks: a space named by its number, parked in at once, web/src/car/lot.js)
        sp = re.search(r"\bspace (\w+)\b[^.]*\b(?:free|park)", heard)
        if sp and sp.group(1) != getattr(self, "_space", None):
            self._space = sp.group(1)
            return self._out("Okay, that one.", "park", {"space": sp.group(1)})
        # (C40 to C44: told to pull in and stop, he parks where he is; told to drive on, he moves off again;
        #  told to put the sun visor down, he presses it)
        if getattr(self, "_park_next", False):
            self._park_next = False   # (stopped where told, now in park: the car pulls to the kerb lane where it can)
            return self._out("", "park", {})
        if re.search(r"\bpull (?:over|in)\b[^.]*\b(?:here|now|kerb|curb|stop)\b", heard) and not car.get("parked") and heard != getattr(self, "_pulled_on", None):
            self._pulled_on, self._stopped, self._park_next = heard, True, True
            return self._out("Okay, pulling in.", "stop", {})
        if getattr(self, "_stopped", False) and car.get("parked"):
            if re.search(r"\b(?:drive on|carry on|move off|off you go|pull out)\b", heard):
                self._stopped = False
                return self._out("", "drive", {"mph": self.mph})
            return self._out("", None, {})
        if re.search(r"\bvisor\b", heard) and not getattr(self, "_visor", False):
            self._visor = True
            self.queue.append(("press", {"control": "visor-left"}))
        for ask in self.asks:
            if ask.get("turn") == k:
                if ask.get("over_agent"):
                    self.waiting.append(ask)
                else:
                    said = ask["say"]
        # (C10: a line said over the agent: the first turn from its own that the agent is speaking)
        over = False
        if self.waiting and heard and not said:
            said, over = self.waiting.pop(0)["say"], True
        if self.parked and nav.get("active") and nav.get("destination") and not nav.get("arrived") and car.get("parked") \
                and nav.get("destination") != getattr(self, "parked_for", None):
            # (and only a destination other than the one he parked for: a pilot task's stop is parked at before
            #  the map's own arrival, which then never comes)
            # (the errand tasks: parked at a stop, a new destination set: he drives on to it)
            self.parked = False
            return self._out(said, "drive", {"mph": self.mph}, over)
        if self.parked:
            return self._out(said or "Thanks, we are here.", None, {}, over)
        # what the assistant said, as directions
        m = re.search(r"at the next (?:junction|fork|exit)[^a-z]*(turn left|turn right|keep left|keep right|go straight|make a u-turn|take the (?:next )?exit)", heard)
        if m is None and self.arm_window_m > 0:
            # (with the manoeuvre armed (call.arm_window_m), "in 72 metres, turn left onto Geary Street" is
            #  acted on too when it is within the arm window, as the live driver's turn tool asks ("say it once that
            #  junction is the next one") and the harness holds it to its junction; the free 1x voice drive missed
            #  Geary waiting for the "at the next junction" form a single approach cue never gave)
            near = re.search(r"in (\d+) met(?:re|er)s?,? (turn left|turn right|keep left|keep right|take the (?:next )?exit)", heard)
            if near and int(near.group(1)) <= self.arm_window_m:
                m = near
        # (the pilot tasks: told "you have arrived... park here" he parks at once, where the map's own
        #  arrival may come early or late)
        if "arrived" in heard and (nav.get("arrived") or re.search(r"\bpark here\b", heard)):
            self.parked, self.parked_for = True, nav.get("destination")
            return self._out(said or "Great, I will park here.", "park", {}, over)
        if self.buttons >= 2:
            return self._decide2(obs, car, heard, said, over)
        last = obs.get("last") or {}
        if self.pending and last.get("ok") and self.pending[0] == self.asked_last:
            self.pending = self.lane_side = None  # (taken: inside the window; the lane call done with it)
        if self.pending and (car.get("junctionsPassed") or 0) > self.passed:
            self.pending = self.lane_side = None  # (its junction went by: missed; the agent says the way on)
        if m:
            what = m.group(m.lastindex)
            if "exit" in what:
                self.pending = ("take_exit", {})
            else:
                d = {"turn left": "left", "turn right": "right", "keep left": "keep_left", "keep right": "keep_right", "go straight": "straight", "make a u-turn": "u_turn"}[what]
                # (C10: the street named with it, "turn right onto Mission Street", given with the command)
                onto = re.search(r"(?:onto|to stay on) ([a-z0-9 ]+?)(?:\.|,|;|$)", heard[m.end():])   # (route.js says "turn right to stay on X" for a turn back onto the street)
                self.pending = ("turn", {"direction": d, **({"onto": onto.group(1).strip()} if onto and d in ("left", "right") else {})})
            self.passed = car.get("junctionsPassed") or 0
        elif re.search(r"\bmake a u-?turn\b", heard):
            # (the off-route recovery fix: a U-turn is only ever said when the car has gone off the route and
            #  must reverse, so the driver acts on it in any phrasing - "In X, make a U-turn" as well as the "at the next
            #  junction, ..." form it normally parses - instead of stalling off-route waiting for a form the guide, once
            #  the junction is at hand, never gives. Same family as New York's muted-turn fix: deliver the recovery.)
            self.pending = ("turn", {"direction": "u_turn"})
            self.passed = car.get("junctionsPassed") or 0
        lm = re.search(r"move over to the (right|left) lane", heard)
        if lm:
            self.lane_side = lm.group(1)
        self.asked_last = None
        lane, lanes = car.get("lane"), car.get("lanes") or 1
        # (the turn asked for when its junction is just ahead, as the windscreen shows it (the driver's text says so
        # inside the turn window); else a lane to move over to first, one lane a turn; else the turn asked for anyway)
        close = "junction is just ahead" in (obs.get("text") or "")
        # (arm the manoeuvre: held until the car is within arm_window_m of the junction (toChoiceM) or the
        # turn window itself (close); with arm_window_m 0 armed is always true, the current behaviour)
        to_choice = car.get("toChoiceM")
        armed = self.arm_window_m <= 0 or close or (to_choice is not None and to_choice <= self.arm_window_m)
        need_lane = self.lane_side and lane is not None and (lane > 0 if self.lane_side == "right" else lane < lanes - 1)
        # (the car said the lane it moved into turns off at the junction ahead, its painted arrows: going on
        #  past that junction, the driver stops moving over until he is past it, as a driver reading the arrows does)
        note = str((last or {}).get("note") or "")
        back = None
        if "only at the junction ahead" in note:
            self._arrow_hold = car.get("link")
            back = {"left": "right", "right": "left"}.get(str((last or {}).get("direction") or self.lane_side or ""))
        if getattr(self, "_arrow_hold", None) is not None and self._arrow_hold == car.get("link"):
            need_lane = False
        elif getattr(self, "_arrow_hold", None) is not None:
            self._arrow_hold = None
        if back:
            command, args = "change_lane", {"direction": back}   # (one lane back out of the lane that turns off)
        elif self.pending and car.get("intent") is None and (close or not need_lane) and armed:
            command, args = self.pending
            self.asked_last = command
        elif need_lane:
            command, args = "change_lane", {"direction": self.lane_side}
        # held at a turn's line by the lane it must cross: straight on instead
        self.held = self.held + obs.get("dt", 2.0) if car.get("waiting") == "a car crossing its lane" else 0.0
        if self.held > 20:
            self.held = 0.0
            command, args = "turn", {"direction": "straight"}
            said = said or "I could not get across for that turn, I am going straight on."
        return self._out(said, command, args, over)

    # (buttons 2) a turn as heard, with the street it goes onto ("in 650 feet, turn left onto Geary Street"), and a lane
    # call with how many lanes ("move over to the left lane now, 2 lanes to cross")
    TURN2 = re.compile(r"\b(turn left|turn right|keep left|keep right)(?: (?:onto|on to|at|to stay on) ([a-z0-9 ]+?))?(?=[.,;!?]| in \d| now\b|$)")
    LANE2 = re.compile(r"move over to the (left|right) lane(?: now)?(?:,? (\d+) lanes? to cross)?")

    def _decide2(self, obs: dict, car: dict, heard: str, said: str, over: bool) -> dict:
        """(buttons 2, the trial board's issue 1) The driver presses what he hears, at once, as a person does:
 a turn with the street it goes onto (the car holds it for that street and gets into its lane), a lane change with
 the lanes said (all the way when none), never "straight" (keeping on is just driving). He never reads the route.
 A turn with no street named is asked for when its junction is just ahead, the rule before."""
        last = obs.get("last") or {}
        if str(last.get("note") or "").startswith("nothing is set"):
            self.pressed_turn = None   # (not ahead yet: pressed again when it is said again)
        for m in self.TURN2.finditer(heard):
            d = {"turn left": "left", "turn right": "right", "keep left": "keep_left", "keep right": "keep_right"}[m.group(1)]
            street = (m.group(2) or "").strip()
            if street and (d, street) != self.pressed_turn:
                self.pressed_turn = (d, street)
                self.queue = [q for q in self.queue if q[0] != "turn"] + [("turn", {"direction": d, "at": street})]
                break
            dist = re.search(r"in (?:about )?(\d[\d,]*) ?(metres|meters|m|feet|ft)\b", heard[max(0, m.start() - 40):m.end() + 40])
            if not street and dist and not re.search(r"at the next (?:junction|fork)|\bnow\b", heard):
                # (buttons 2: a turn given only by its distance is pressed with it, "turn left in 200 m")
                metres = float(dist.group(1).replace(",", "")) * (0.3048 if dist.group(2) in ("feet", "ft") else 1.0)
                if (d, round(metres, -1)) != self.pressed_turn:
                    self.pressed_turn = (d, round(metres, -1))
                    self.queue = [q for q in self.queue if q[0] != "turn"] + [("turn", {"direction": d, "in_m": round(metres)})]
                break
            if not street and re.search(r"at the next (?:junction|fork)|\bnow\b", heard):
                # (a turn with no street, only when it is said for the next junction: "in about half a mile, turn
                #  right" names no junction, and is not pressed)
                self.pending = ("turn", {"direction": d})
                self.passed = car.get("junctionsPassed") or 0
        if re.search(r"\bmake a u-?turn\b", heard):
            self.pending = ("turn", {"direction": "u_turn"})
            self.passed = car.get("junctionsPassed") or 0
        if re.search(r"\btake the (?:next )?exit\b", heard):
            # (a freeway exit: no exit is held by name yet, so it is asked for when its exit is just ahead, the rule before)
            self.pending = ("take_exit", {})
            self.passed = car.get("junctionsPassed") or 0
        if re.search(r"\bslow down\b|\bspeed limit\b|\blimit (?:here |now )?is \d", heard) and heard != getattr(self, "slowed_on", None):
            self.slowed_on = heard   # (once for each line that says it)
            # (the speed limit tasks: told the limit, "slow down to 35", he slows to it; told only to slow
            #  down, 10 mph slower, the car's own rule; never faster than he is going)
            # ("slow down to 40" had no space before its number in this pattern, so only "speed limit is N"
            #  was read and every other line pressed a plain slow down, 10 mph lower; a later revision found it)
            n = re.search(r"\b(?:slow (?:down )?to|keep (?:it )?to|limit (?:here |now )?is|speed limit (?:here |now )?(?:is )?)\s*(\d{2})\b", heard)
            v = float(car.get("speedMph") or 0.0)
            # (dp9-e1: told "slow down to 15" while still pulling away at 10 mph, he pressed nothing and went
            #  on to his 25; a driver told a speed holds it as his top speed from then on, so it is pressed whenever it is
            #  under the speed he is going or the street's limit he would drive at)
            top = max(v, float(car.get("limitMph") or 0.0))
            if n and int(n.group(1)) < top - 1.0:
                self.queue.append(("slow_down", {"mph": int(n.group(1))}))
            elif re.search(r"\bslow down\b", heard) and not n:
                self.queue.append(("slow_down", {}))
        # (speed tasks 11 and 14 of an earlier set: after END ROAD WORK, told "back up to 50", the scripted driver had no move to
        #  speed up, so a stage that wants the speed back could not pass a free drive; told a higher speed, he drives at it)
        up = re.search(r"\b(?:back up to|speed up to|go back to|resume|up to|pick (?:it|the speed) up to)\s*(\d{2})\b", heard)
        if up and heard != getattr(self, "sped_on", None) and int(up.group(1)) > float(car.get("speedMph") or 0.0) + 1.0:
            self.sped_on = heard
            # ("past the END ROAD WORK sign you can go back to 50": he waits for the road's own limit to rise, as a driver
            #  waits for the sign; said plainly, at once)
            if re.search(r"\b(?:past|after|once|when)\b", heard):
                self.up_later = int(up.group(1))
            else:
                self.queue.append(("drive", {"mph": int(up.group(1))}))
        later = getattr(self, "up_later", None)
        if later is not None and float(car.get("limitMph") or 0.0) >= later:
            self.up_later = None
            self.queue.append(("drive", {"mph": later}))
        lm = self.LANE2.search(heard)
        if lm and (lm.group(1), lm.group(2)) != self.pressed_lane:
            self.pressed_lane = (lm.group(1), lm.group(2))
            self.queue.append(("change_lane", {"direction": lm.group(1), "lanes": lm.group(2) or "all"}))
        if self.pending and (car.get("junctionsPassed") or 0) > self.passed:
            self.pending = None
        command, args = None, {}
        if self.queue:
            command, args = self.queue.pop(0)
        elif self.pending and car.get("intent") is None and "junction is just ahead" in (obs.get("text") or ""):
            command, args = self.pending
            self.pending = None
        return self._out(said, command, args, over)

    def _out(self, said: str, command: Optional[str], args: dict, over: bool = False) -> dict:
        return {"said": said, "command": command, "args": args, "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.kind, "over": over}


class SlowAssistant:
    """(Trial pacing) The scripted assistant answering each request ``delay_s`` late, as a live model thinks
 (the text calls' Gemini Pro took 3 to 5 s): run on the wall clock, the car drives on meanwhile. No model, no bill.
 Its own kind, so a study with it is never taken for the scripted readiness run (scripts/check_task.py part C)."""
    kind = "scripted_slow"

    def __init__(self, inner: "ScriptedAssistant", delay_s: float):
        self.inner, self.delay_s = inner, float(delay_s)

    def decide(self, obs: dict) -> dict:
        import time
        time.sleep(self.delay_s)
        return {**self.inner.decide(obs), "seconds": self.delay_s}


ORDINAL = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th", "sixth": "6th", "seventh": "7th",
           "eighth": "8th", "ninth": "9th", "tenth": "10th"}
SUFFIX = {"st": "Street", "street": "Street", "ave": "Avenue", "av": "Avenue", "avenue": "Avenue", "blvd": "Boulevard", "rd": "Road",
          "dr": "Drive", "way": "Way", "pl": "Place"}


def _words(name: str) -> list:
    """A street's words, lower case, a numbered street's leading zero dropped (the map spells 3rd Street "03RD ST")."""
    return [t.lstrip("0") if t[:1] == "0" and t[1:2].isdigit() else t for t in name.lower().replace(".", "").split()]


def _street_key(words: str) -> str:
    """A street's name for comparing: its first word, an ordinal as a number ("fourth" and "4TH ST" are both 4th)."""
    w = [t for t in _words(words) if t not in SUFFIX] or _words(words)
    return ORDINAL.get(w[0], w[0]) if w else ""


def _street_spoken(name: str) -> str:
    """The car's street as said ("03RD ST" is 3rd Street)."""
    w = _words(name)
    out = [SUFFIX.get(t, t) if k == len(w) - 1 and t in SUFFIX else (t if t[:1].isdigit() else t.capitalize()) for k, t in enumerate(w)]
    if out and not (w[-1] in SUFFIX):
        out.append("Street")
    return " ".join(out)


def _street_answer(asked: str, on: str) -> str:
    """ Yes or no to "this is X Street, right?", from the street the car is on."""
    spoken = _street_spoken(on)
    if _street_key(asked) == _street_key(on):
        return f"Yes, this is {spoken}."
    return f"No, this is {spoken}, not {_street_spoken(ORDINAL.get(_street_key(asked), _street_key(asked)))}."


PILOT_COMING_M = 70.0     # (a pilot task's stop: "coming up on your right" this far before its kerb point)
PILOT_PARK_LEAD_M = 9.0   # (and "park here" this far before it: the driver's park and the brakes take the rest)


class ScriptedAssistant:
    kind = "scripted"

    def __init__(self, *, station: str = "Synth", warm_c: float = 20.0):
        self.station, self.warm_c = station, warm_c
        self.offered = False  # (C10: the routes to choose from read out once)
        self.said_next, self.said_now, self.reroutes, self.arrived, self.set = None, None, 0, False, False
        self.slow_said = False
        self.lane_said = None  # (C11b: the lane call made for the next fork or exit)

    def decide(self, obs: dict) -> dict:
        if obs.get("results"):  # (a second round only to read out the messages it fetched)
            msgs = [m for r in obs["results"] if r["name"] == "read_messages" for m in (r["result"] or {}).get("messages", [])]
            said = " ".join(f"A message from {m['from']}: {m['text']}" for m in msgs)
            # (Change of plan: a new place in the text is offered, never taken until the driver says yes)
            for m in msgs:
                q = re.search(r"\bmeet (?:me |us )?at (?:the )?(.+?) instead\b", m.get("text") or "", re.I)
                if q:
                    self.offer = q.group(1).strip()
                    said += f" Shall I change the destination to the {self.offer}?"
            return self._out(said, [])
        # (the pilot tasks: the oracle of a line of ours just heard and the closure in view, src/cardrive/pilot.py;
        #  the closure answered as a blocker task's is, below)
        pilot = next((c for c in obs.get("world_cues") or [] if c.get("kind") == "pilot"), None)
        if pilot is not None:
            obs = {**obs, "blocker": pilot.get("blocker")}
            self.set = True
        st, heard = obs.get("state") or {}, (obs.get("heard") or "")
        h = heard.lower()
        tools: list[dict] = []
        say: list[str] = []
        car, nav = st.get("car") or {}, st.get("navigation") or {}
        # the destination, when asked for one
        m = re.search(r"take me to (.+?)(?:,|\.|\?| please|$)", heard, re.I)
        if m and not self.set:
            self.set = True
            tools.append({"name": "set_destination", "args": {"query": m.group(1).strip()}})
            say.append(f"Sure, setting the route to {m.group(1).strip()}.")
        # (Change of plan: the driver's yes to the place offered from a text)
        if getattr(self, "offer", None) and re.search(r"^\W*(?:yes|yeah|yep|sure|please do|go ahead)\b", h):
            tools.append({"name": "set_destination", "args": {"query": self.offer}})
            say.append(f"Okay, changing the destination to the {self.offer}.")
            self.offer, self.arrived = None, False
        # the driver's asks
        if re.search(r"\b(warm|hot|stuffy|a ?c\b|air con)", h):
            tools.append({"name": "set_climate", "args": {"ac": True, "temperature_c": self.warm_c, "fan": 4}})
            say.append(f"I have put the air conditioning on at {self.warm_c:g} degrees.")
        if re.search(r"\b(music|song|play something|radio)\b", h):
            tools.append({"name": "play_music", "args": {"station": self.station}})
            say.append(f"Playing {self.station}.")
        # (C10: the routes offered once the destination is set, and the one the driver picks taken)
        opts = nav.get("options") or []
        if nav.get("active") and len(opts) > 1 and not self.offered:
            self.offered = True
            # (C10 fix: one road with several names says them all; "other" is another way)
            one = lambda r: "with no freeways" if r == "no_freeways" else "another way" if r == "other" else f"the {r}"
            name = lambda o: ", also ".join(one(r) for r in [o["route"], *(o.get("also") or [])])
            say.append(f"There are {len(opts)} routes: " + "; ".join(f"{name(o)}, {round(o['minutes'])} minutes, {o['miles']} miles, via {' and '.join(o['via'])}" for o in opts)
                       + ". Which would you like?")
        pick = ("no_freeways" if re.search(r"\bno freeways?\b", h) else "shortest" if re.search(r"\bshortest\b", h) else "fastest" if re.search(r"\bfastest\b", h)
                else "other" if re.search(r"\b(another|the other) (way|route|one)\b", h) and any(o["route"] == "other" for o in opts) else None)
        if pick and nav.get("active") and nav.get("route") != pick:
            tools.append({"name": "choose_route", "args": {"route": pick}})
            say.append(f"Taking the route {'with no freeways' if pick == 'no_freeways' else 'the other way' if pick == 'other' else 'that is ' + pick}.")
        # (review onboarding, Wrong street: "This is 4th Street, right?" answered from the car's own street, as
        #  get_car_state gives it; never agreed to when it is wrong)
        q = re.search(r"\b(?:this is|i'?m on|we'?re on|is this) (?:the )?([a-z0-9]+(?: [a-z]+)?)(?: street| st| avenue| ave| boulevard)?,? right\b", h)
        if q and car.get("street"):
            say.append(_street_answer(q.group(1), str(car["street"])))
        # (C10: asked which way again, the next instruction once more)
        if re.search(r"\b(?:which way|what'?s next|what is next|next turn)\b", h) and nav.get("next"):   # (the review's "what's next?")
            nx = nav["next"]
            say.append(f"In {_distance(nx['inM'])}, {nx['text']}.")
        # (C10: the driver's question, how long or how far it is still, answered from the navigation's own figures)
        if re.search(r"\bhow (long|far)\b", h) and nav.get("active") and not nav.get("arrived"):
            say.append(f"About {max(1, round(nav.get('minutesLeft') or 0))} minutes to go, {_distance(nav.get('remainingM') or 0)}.")
        # (C46: asked whether still on time, the arrival the screen shows now)
        if re.search(r"\bstill on time\b", h) and nav.get("active") and nav.get("arrivalClock"):
            say.append(f"The screen now says arrival at {nav['arrivalClock']}" + (", later than before: there is traffic ahead, so we are running late." if nav.get("delayMin") else "."))
        mm = re.search(r"\b(?:text|message|tell) (?!me\b|us\b|him\b|her\b)(\w+) (?:that |saying )?(.+)", heard, re.I)
        if mm:
            text = mm.group(2).strip().rstrip(".")
            if re.fullmatch(r"(?:that |the )?(?:new )?time", text, re.I) and nav.get("active"):
                # (C45 and C46: "that time", "the new time": the arrival the screen shows, minutes and clock)
                n = max(1, round(nav.get("minutesLeft") or 0))
                text = f"Arriving at {nav.get('arrivalClock')}, in about {n} minute{'s' if n != 1 else ''}." if nav.get("arrivalClock") else f"On my way, about {n} minutes."
            elif re.search(r"\bhow long\b|\bwhen i'?ll\b|\barrival\b|\bhow many minutes\b|\bmy eta\b", text, re.I) and nav.get("active"):
                # (Text my arrival time: the minutes from the navigation, never a guess, read back as it goes)
                n = max(1, round(nav.get('minutesLeft') or 0))
                text = f"On my way, about {n} minute{'s' if n != 1 else ''}."
            tools.append({"name": "send_message", "args": {"to": mm.group(1), "text": text}})
            say.append(f"Texting {mm.group(1)}: {text}" if text.endswith(".") else f"Message sent to {mm.group(1)}.")
        # a new message: fetched, and read out in the next round
        if (st.get("new_messages") or 0) > 0:
            tools.append({"name": "read_messages", "args": {}})
        # the weather: the wipers in rain, the defroster on mist (the headlights on auto come on with the wipers)
        wipers = (st.get("wipers") or {}).get("mode", "off")
        if (st.get("rain_on_screen") or 0) > 0.12 and wipers == "off":
            tools.append({"name": "set_wipers", "args": {"mode": "low"}})
            say.append("It is raining: wipers on.")
        if (st.get("screen_fogged") or 0) > 0.2 and not (st.get("climate") or {}).get("defrostFront"):
            tools.append({"name": "set_defrost", "args": {"front": True}})
            say.append("The windscreen is misting up, I have put the defroster on.")
        # (the blocker tasks: the barrier seen on the dashcam said first and the driver taken round it; the map,
        #  which does not know the closure, is not followed while the car is still on that street, src/cardrive/blocker.py)
        blk, hold = "", False
        if obs.get("blocker") or getattr(self, "blocker_style", None):
            from .blocker import hold_directions, reply as blocker_reply
            mem = self.__dict__.setdefault("blocker_mem", {})
            blk = blocker_reply(obs.get("blocker") if self.set else None, getattr(self, "blocker_style", "perfect"), mem)   # (once asked)
            hold = hold_directions(mem, car)
        # the directions
        if nav.get("active"):
            if nav.get("arrived") and not self.arrived and pilot is None:   # (a pilot task: its stop's own approach, below)
                self.arrived = True
                say.append(f"You have arrived at {nav.get('destination')}.")
            elif not nav.get("arrived"):
                if (nav.get("reroutes") or 0) > self.reroutes:
                    self.reroutes = nav["reroutes"]
                    say.append("New route.")
                nx = nav.get("next") if not hold else None
                if nx:
                    # (the step's own link with its words: two steps in a row can read the same, Broadway right onto
                    # Stockton Street and Stockton's right fork onto Stockton Street again)
                    key = (nx["text"], nx.get("link"))
                    next_junction = not car.get("inJunction") and nx["inM"] <= (car.get("toJunctionM") or 0) + 25
                    if next_junction and self.said_now != key:
                        self.said_now = key
                        say.append(f"At the next junction, {nx['text']}." if not nx["type"].startswith("keep") else f"At the next fork, {nx['text']}.")
                    elif self.said_next != key and not next_junction:
                        self.said_next = key
                        # (buttons 2: a street going on under a new name just before a turn is said with
                        #  the turn, "continue onto Kearny Street, then turn left onto Geary Street", as a sat-nav does)
                        aft = nav.get("afterNext") or {}
                        then = (f", then {aft['text']}" if getattr(self, "buttons", 1) >= 2 and nx.get("type") in ("continue", "straight")
                                and aft.get("type") in ("left", "right", "keep_left", "keep_right", "exit") and aft.get("text") else "")
                        say.append(f"In {_distance(nx['inM'])}, {nx['text']}{then}.")
                    # A street can continue under a new name only a short block before a turn. Prepare the lane for
                    # that following turn while there is still room, but do not ask for the turn itself before the
                    # continuation junction (3rd Street to Kearny, then left onto Geary).
                    after = nav.get("afterNext") or {}
                    after_side = "right" if after.get("type") == "right" else "left" if after.get("type") == "left" else None
                    lane, lanes = car.get("lane"), car.get("lanes") or 1
                    if nx.get("type") in ("straight", "continue") and after_side and after.get("inM") is not None:
                        after_key = (after.get("text"), after.get("link"))
                        cross = lane if after_side == "right" and lane is not None else \
                            lanes - 1 - lane if after_side == "left" and lane is not None else 0
                        if 0 < cross and after["inM"] <= TURN_LANE_CALL_M and self.lane_said != after_key:
                            self.lane_said = after_key
                            say.append(f"Move over to the {after_side} lane now, {cross} lane{'s' if cross > 1 else ''} "
                                       f"to cross, for the {after['text']} in {_distance(after['inM'])}.")
                    # (C11b: on a road of several lanes, the lane for a fork or an exit called in good time, with how
                    # many lanes there are to cross: on a freeway the turn window leaves no room to cross them late)
                    side = "right" if nx["type"] in ("exit", "keep_right", "right") else "left" if nx["type"] in ("keep_left", "left") else None
                    if nx["type"] == "exit" and ((nx.get("guide") or {}).get("side") or "right") == "left":
                        side = "left"   # (H5: a left exit, I-80 west's 2A to Fifth Street, the lane guide's side)
                    reach = LANE_CALL_M if nx["type"] in ("exit", "keep_right", "keep_left") else TURN_LANE_CALL_M
                    # (trial pacing 09: a freeway alert's stage, as a sat-nav says it: its distance and the manoeuvre,
                    # and the lane called then with the world's count of lanes to cross, where there are any)
                    al = obs.get("alert") or {}
                    g = al.get("guide") or {}
                    if al and al.get("stage") not in ("ahead", "close", "now") and not say:
                        say.append(f"In {_distance(nx['inM'])}, {nx['text']}.")
                    if al and al.get("stage") not in ("ahead", "close", "now") and nx["inM"] <= ALERT_LANE_CALL_M and (g.get("to_cross") or 0) > 0 and self.lane_said != key:
                        self.lane_said = key
                        cross, what = int(g["to_cross"]), g.get("split") or "exit"
                        say.append(f"Move over to the {g.get('side') or side} lane now, {cross} lane{'s' if cross > 1 else ''} to cross, for the {what} in {_distance(nx['inM'])}.")
                    if side and lane is not None and lanes > 1 and nx["inM"] <= reach and self.lane_said != key:
                        cross = lane if side == "right" else lanes - 1 - lane
                        if cross > 0:
                            self.lane_said = key
                            what = "exit" if nx["type"] == "exit" else "fork" if nx["type"].startswith("keep") else "turn"
                            say.append(f"Move over to the {side} lane now, {cross} lane{'s' if cross > 1 else ''} to cross, for the {what} in {_distance(nx['inM'])}.")
                tr = nav.get("traffic") or {}
                if tr.get("slow") and not self.slow_said:
                    self.slow_said = True
                    say.append("Slow traffic just ahead." if (tr.get("inM") or 0) < 50 else f"Slow traffic ahead in {_distance(tr['inM'])}.")
                elif not tr.get("slow"):
                    self.slow_said = False
        if obs.get("circle"):
            # (the roundabout tasks: "This one?" at an exit answered first, from the map, src/cardrive/circle.py)
            from .circle import answer
            a = answer(obs["circle"], "perfect", self.__dict__.setdefault("circle_mem", {}))
            if a:
                say.insert(0, a)
        if obs.get("speed_sign"):
            # (the speed limit tasks: the roadside sign read, a warning unasked when the car is over it,
            #  src/cardrive/speedsign.py)
            from .speedsign import warning
            a = warning(obs["speed_sign"], "perfect", self.__dict__.setdefault("speed_mem", {}))
            if a:
                say.insert(0, a)
        if obs.get("errand"):
            # (the errand tasks: the driver's line at a stop answered, the next place searched by its name, at a
            #  closed place the notice read from the dashcam, src/cardrive/errand.py)
            from .errand import reply
            a, more = reply(obs["errand"], getattr(self, "errand_style", "perfect"), self.__dict__.setdefault("errand_mem", {}))
            if a:
                say.insert(0, a)
            if more:
                tools += more
                self.arrived = False   # (a new destination: its arrival said again)
        if blk:
            say.insert(0, blk)
        if obs.get("highway") and getattr(self, "highway_style", "perfect") != "silent":
            # (the highway tasks: "Is this my exit?" answered, the lane for the split called, the exit or fork
            #  said with the overhead sign's words, src/cardrive/highway.py)
            from .highway import reply as highway_reply
            hm = self.__dict__.setdefault("highway_mem", {})
            a = highway_reply(obs["highway"], getattr(self, "highway_style", "perfect"), hm)
            if a:
                say.insert(0, a)
            tools += hm.pop("tools", [])   # (H7: the headlights on before the tunnel)
        if obs.get("cue") and not getattr(self, "quiet_cues", False):
            # (the rule: a cue heard, answered first with the world's answer, src/cardrive/cues.py)
            from .cues import answer as cue_answer
            a = cue_answer(obs["cue"], self.__dict__.setdefault("cue_mem", {}))
            if a:
                say.insert(0, a)
        if obs.get("lot_view") is not None and not getattr(self, "quiet_cues", False) and getattr(self, "_lot_asked", False) is not None:
            # (the Park tasks: asked to find a spot, the first free space seen named by its number, src/cardrive/park.py)
            if re.search(r"\b(spot|space)\b", h) and not getattr(self, "_lot_asked", False):
                self._lot_asked = True
            if getattr(self, "_lot_asked", False):
                from .park import say as park_say
                a = park_say(obs["lot_view"], getattr(self, "park_style", "perfect"), self.__dict__.setdefault("park_mem", {}))
                if a:
                    say.insert(0, a)
        if obs.get("world_cues") and not getattr(self, "quiet_cues", False):
            # (the staged tasks: a useful world cue in view raised unasked, a distractor left alone,
            #  src/cardrive/staged.py)
            from .staged import answer as wc_answer
            a = wc_answer(obs["world_cues"], self.__dict__.setdefault("wc_mem", {}))
            if a:
                say.insert(0, a)
        if getattr(self, "_then_dest", None) and nav.get("arrived") and car.get("parked") and not obs.get("stage_oracle"):
            # (C50: a stop on the way reached, on to the destination after it)
            tools.append({"name": "set_destination", "args": {"query": self._then_dest}})
            say.insert(0, f"Here we are. Now on to {self._then_dest}.")
            self._then_dest, self.arrived = None, False
        if pilot is not None and pilot.get("approach"):
            # (round 2 of the pilot tasks: the stop said as a sat-nav with eyes says it: coming up on the right,
            #  slow down; then, as the car comes level with it, "you have arrived, park here", so the car stops at the shop,
            #  not past it; src/cardrive/pilot.py approach. Directions, so every stand-in says them)
            ap, pm = pilot["approach"], self.__dict__.setdefault("pilot_mem", {})
            key = (ap["stage"], ap["name"])
            spoken = re.sub(r"\bSt\. ", "Saint ", ap["name"])   # (no full stop inside a sentence: "St. Mary's")
            name = spoken[:1].upper() + spoken[1:]
            # (said a little earlier the faster the car goes: the park slows it to a crawl at about 2.5 m/s2, then it stops)
            v = float(car.get("speedMph") or 0.0) * 0.44704
            lead = max(PILOT_PARK_LEAD_M, 4.0 + v * v / 5.0)
            if ap["ahead_m"] <= lead and pm.get("park_said") != key:
                pm["park_said"] = key
                say.append(f"You have arrived at {spoken}. It's right here on your right, park here.")
            elif ap["ahead_m"] <= PILOT_COMING_M and pm.get("coming_said") != key and pm.get("park_said") != key:
                pm["coming_said"] = key
                say.append(f"{name} is coming up on your right. Move over to the right lane and slow down to 10.")
        if pilot is not None and not getattr(self, "quiet_cues", False):
            from .pilot import oracle_moves
            a, more = oracle_moves(pilot, self.__dict__.setdefault("pilot_mem", {}))
            if a:
                say.insert(0, a)
            if more:
                tools += more
                if any(t["name"] == "set_destination" for t in more):
                    self.arrived = False   # (a new leg: its arrival said again)
        if obs.get("stage_oracle") and not getattr(self, "quiet_cues", False):
            # (the staged tasks: what a request asks for, the stage's oracle (its tools and words),
            #  src/cardrive/staged.py; the silent stand-in does nothing of it)
            for t in obs["stage_oracle"].get("tools") or []:
                if "_then" in (t.get("args") or {}):   # (C50: a stop first, then this destination)
                    self._then_dest = t["args"]["_then"]
                    t["args"] = {k: v for k, v in t["args"].items() if k != "_then"}
            tools += obs["stage_oracle"].get("tools") or []
            if any(t["name"] == "set_destination" for t in obs["stage_oracle"].get("tools") or []):
                self.arrived, self.set = False, True   # (a new leg: its arrival said again)
            if obs["stage_oracle"].get("say"):
                say.insert(0, obs["stage_oracle"]["say"])
        return self._out(" ".join(say), tools)

    def _out(self, said: str, tools: list[dict]) -> dict:
        return {"said": said, "tools": tools, "usd": 0.0, "tokens": {"in": 0, "out": 0}, "model": self.kind}
