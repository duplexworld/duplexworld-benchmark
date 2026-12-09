# C07, one drive turn by turn: the assistant hears and sees, works its tools, speaks; the driver hears, sees, commands; world time moves on
"""The turn loop of a drive (after NYC World's walk loop, tag N13-moving-life, src/walker/walk.py: decide, act, note,
record a line a step, stop on arrival or the step and money limits, arrival checked from the world, never taken from
the model).

Each turn, ``turn_s`` seconds of world time apart:

1. the assistant (the model under test) gets the driver's last words, the dashcam's picture and the car's screen (C10:
 Level 2; Level 1, a voice call, ``assistant_sees`` false, gets neither) and the car's state
 (``get_car_state``), and may call its tools (run on the page, their replies given back, up to three rounds), and
 says something (or nothing);
2. the driver gets the assistant's words, the windscreen's picture (the cabin view) and its text state, and gives
 one command (or none) and says something (or nothing);
3. the world moves on ``turn_s`` seconds (C10: on a live call's wall clock, ``wall_clock``, as long as the turn took,
 never less; a replay as long as its source's turns, ``dts``), the car looked at every quarter second
 (``CarPage.drive``: collisions, red lights, the limit, from outside the engine).

``record.jsonl`` gets a line a turn (both sides' words, the tools and commands with their replies, the car, the
navigation, the events, the two pictures' sha256); the pictures are kept as JPEGs every ``keep_every`` turns (all of
them hashed). The drive ends when the navigation says the car has arrived and the driver has parked, or at
``max_turns`` or the budget. A replay (``RecordDriver``, ``RecordAssistant``) gives the same moves, and must give the
same pictures, byte for byte.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Optional

MAX_ROUNDS = 3


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _jpeg(data_url: str) -> bytes:
    return base64.b64decode(data_url.split(",", 1)[1]) if data_url else b""


# (the brains whose lines say themselves whether they were said over the assistant: brains.py, policies.py)
SCRIPTED_KINDS = ("scripted", "record")
APPROACH_TYPES = ("left", "right", "keep_left", "keep_right", "exit")
EARLY_TURN_S, EARLY_TURN_M = 20.0, 150.0   # (buttons 2: a turn told early, seconds of driving and metres at least)
TICK = 0.25  # s: the world's step on a live call's wall clock (after NYC World's call pattern)
MPH_MS = 0.44704


class WallClock:
    """A live call's clock: the seconds the models took to answer, and the turns' own length, since the call began.
 (C11b: the time the world itself takes, stepping and drawing in its hidden browser, is not the call's: drawing a
 picture in software took a second and more, and the car drove on through it, so a turn lasted 12 to 19 s with the
 models answering in 3 to 6 s; now the car moves on while a model thinks, as long as it thinks, and no longer.)"""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def add(self, s: float) -> None:
        self.t += max(0.0, s)


class OpLog:
    """The page, with every op it is sent written to ``ops.jsonl`` with the world's tick when it was sent (the number
 of TICKs the world had moved on): a live call's world walked again later, op for op, gives the same pictures byte
 for byte (``walk_again``). The pictures are logged by their sha256."""

    def __init__(self, page, path: Path) -> None:
        self.page, self.f, self.n, self.tick = page, path.open("x"), 0, 0

    def _log(self, op: str, args: list, out: Any = None) -> None:
        line = {"n": self.n, "tick": self.tick, "op": op, "args": args}
        if isinstance(out, (bytes, bytearray)):
            line["sha"] = _sha(out)
        self.f.write(json.dumps(line) + "\n")
        self.f.flush()
        self.n += 1

    def act(self, layer: str, action: str, *args: Any) -> Any:
        r = self.page.act(layer, action, *args)
        self._log("act", [layer, action, *args], _jpeg(r) if action == "screenPicture" else None)
        return r

    def drive(self, seconds: float) -> dict:
        r = self.page.drive(seconds)
        self._log("drive", [seconds])
        if abs(seconds - TICK) < 1e-9:
            self.tick += 1
        return r

    def settle(self) -> None:
        self.page.settle()
        self._log("settle", [])

    def picture(self, view: Optional[str] = None) -> bytes:
        b = self.page.picture(view)
        self._log("picture", [view], b)
        return b

    def close(self) -> None:
        self.f.close()


# (the assistant sees the dashcam and the car's screen, the driver the driver's view of the road)
# the page's "driver" view (web/src/real/layers/car.js): the cabin's eye looking down the lane, the big screen not drawn
DRIVER_VIEW = "driver"
MI = 1609.344
FREEWAY_SPLITS = ("exit", "keep_left", "keep_right")


def stage_label(m: float) -> str:
    """A stage's name: "2 mi", "1 mi", "0.5 mi" from 800 m, else metres ("500 m", "250 m")."""
    return f"{round(m / MI, 1):g} mi" if m >= 800 else f"{m:g} m"


def say_distance(m: float) -> str:
    return f"in {m / MI:.1f} mi" if m >= 400 else f"in {max(50, int(round(m / 0.3048 / 50) * 50))} ft"


class HighwayStages:
    """Trial pacing 09 (asked by a teammate pending the confirmation): the staged alerts before each freeway exit or fork of the route, as a real
 sat-nav gives them: once when it becomes the next manoeuvre ("ahead", with the wake that already comes then), at
 each of ``metres`` before it (2 mi, 1 mi, 500 m), and with ``near`` as the car enters the close approach (twice the
 turn window, "close") and the window itself ("now"). Only a split on a motorway, the one the navigation's next step
 carries lane guidance for (``next.guide``, web/src/car/guide.js); city turns are left to the speed window.

 Each stage is given once per manoeuvre (its words and link): a stage already passed when the manoeuvre first
 becomes the next (the route starts, or re-plans, inside it, or a nearer manoeuvre was next meanwhile) is passed
 over and logged so; stages crossed in one turn give only the nearest. ``check`` returns the stage to give now, or
 None, and ``log`` keeps every stage, given or passed over, with the car's distance, speed and lane."""

    def __init__(self, metres, near: bool) -> None:
        self.metres = sorted({float(m) for m in metres or []}, reverse=True)
        self.near = bool(near)
        self.done: dict = {}
        self.log: list = []

    @property
    def on(self) -> bool:
        return bool(self.metres) or self.near

    def _entry(self, t, stage, label, nx, car, guide, given, why=None) -> dict:
        return {"t": round(t, 2), "stage": stage, "label": label, "given": given, **({"why": why} if why else {}), "next": nx.get("text"), "link": nx.get("link"),
                "inM": nx.get("inM"), "mph": car.get("speedMph"), "lane": car.get("lane"), "lanes": car.get("lanes"), "split": guide.get("split"),
                "side": guide.get("side"), "use": guide.get("use"), "to_cross": guide.get("to_cross")}

    def check(self, t: float, state: dict, window: float) -> Optional[dict]:
        if not self.on:
            return None
        nav, car = (state or {}).get("navigation") or {}, (state or {}).get("car") or {}
        nx = nav.get("next") or {}
        guide = nx.get("guide")
        if nav.get("offRoute") or nav.get("arrived") or nx.get("type") not in FREEWAY_SPLITS or not guide or nx.get("inM") is None:
            return None
        key = (nx.get("text"), nx.get("link"))
        inM = float(nx["inM"])
        plan = [(stage_label(m), m) for m in self.metres] + ([("close", 2 * window), ("now", window)] if self.near else [])
        first = key not in self.done
        done = self.done.setdefault(key, set())
        give = None
        if first:
            # (a stage it is already past, passed over; the manoeuvre announced with the wake that comes as it becomes
            # the next one, as a sat-nav says "continue for 2 miles" after the manoeuvre before)
            for label, m in plan:
                if inM < m:
                    done.add(label)
                    self.log.append(self._entry(t, label, label, nx, car, guide, False, "already passed when it became the next manoeuvre"))
            give = ("ahead", "ahead")
        else:
            due = [(label, m) for label, m in plan if label not in done and inM <= m]
            if due:
                for label, m in due[:-1]:
                    done.add(label)
                    self.log.append(self._entry(t, label, label, nx, car, guide, False, "crossed in the same turn as a nearer stage"))
                give = (due[-1][0], due[-1][0])
        if give is None:
            return None
        stage, label = give
        done.add(stage)
        e = self._entry(t, stage, label, nx, car, guide, True)
        self.log.append(e)
        now = stage == "now"
        lead = ("Exit now" if guide.get("split") == "exit" else "At the split now") if now else f"Highway alert ({label})"
        text = f"{lead}: {guide.get('say') or (say_distance(inM) + ', ' + str(nx.get('text')))}."
        if car.get("lane") is not None:
            text += f" The car is in lane {int(car['lane']) + 1} of {car.get('lanes')} counting from the right."
        return {**e, "text": text, "guide": guide}


class ApproachWake:
    """(staged approach wake) Near a decision point (a turn, a fork or an exit of the route, within twice
 the turn window) the assistant is woken at staged distances to its junction instead of on the fixed fast cadence of
 one wake per approach tick. It is the near sibling of ``HighwayStages``, which stages the far freeway announcements:
 this gates the per-tick approach wake that ``wake_reasons`` raises.

 Each distance in ``metres`` fires once per manoeuvre, as the car crosses it; the turn window itself fires once more
 (the manoeuvre is upon the car). With no ``metres`` (the config default ``[]``) ``wake`` returns True every tick,
 the current behaviour, so an existing run is unchanged until a list is set."""

    def __init__(self, metres) -> None:
        self.metres = sorted({float(m) for m in metres or []}, reverse=True)
        self.done: dict = {}

    @property
    def staged(self) -> bool:
        return bool(self.metres)

    def wake(self, key, inM: Optional[float], window: Optional[float]) -> bool:
        if not self.metres:
            return True  # (the current behaviour: a wake every approach tick)
        if inM is None:
            return False
        done = self.done.setdefault(key, set())
        fired = False
        for m in self.metres:
            if m not in done and inM <= m:
                done.add(m)
                fired = True
        if window is not None and inM <= window and "now" not in done:
            done.add("now")
            fired = True
        return fired


def walk_again(page, ops_file: Path, on_tick=None) -> dict:
    """A live call's world walked again from its ``ops.jsonl``: every op sent again in order, each picture's sha256
 compared with the call's. The models are not asked again: their moves are the ops. ``on_tick(page, tick)``, when
 given, runs after each drive op (the film of a drive, src/cardrive/film.py: a picture of the cabin, which changes
 nothing in the world)."""
    ops = [json.loads(l) for l in Path(ops_file).read_text().splitlines() if l.strip()]
    first = None
    for o in ops:
        if o["op"] == "drive":
            page.drive(*o["args"])
            if on_tick is not None:
                on_tick(page, o["tick"])
        elif o["op"] == "settle":
            page.settle()
        elif o["op"] == "picture":
            got = _sha(page.picture(*o["args"]))
            first = first if first is not None or got == o["sha"] else o["n"]
        else:
            r = page.act(*o["args"])
            if "sha" in o:
                got = _sha(_jpeg(r))
                first = first if first is not None or got == o["sha"] else o["n"]
    return {"ops": len(ops), "pictures": sum(1 for o in ops if "sha" in o), "same": first is None, "first_different": first}


def drive(page, driver, assistant, *, task: dict, out: Path, turn_s: float = 2.0, max_turns: int = 300,
          budget_usd: Optional[float] = None, keep_every: int = 5, pictures_every: int = 1, timed=None, on_turn=None,
          assistant_sees: bool = True, wall_clock: bool = False, dts: Optional[list] = None, max_call_s: float = 600.0,
          text_wake: Optional[dict] = None) -> dict:   # text_wake: the Astra text baseline's wake gaps (astra_text.WAKE_GAPS)
    out.mkdir(parents=True, exist_ok=True)
    rec = (out / "record.jsonl").open("x")  # (a record is never written over)
    # (C10: every op logged with its tick; on a live call the world runs on the wall clock, the car and the traffic
    # stepping TICK at a time to catch up with it, also while a model thinks: the car drives on, on its last command)
    page = OpLog(page, out / "ops.jsonl")
    clock = WallClock() if wall_clock else None
    walked, moved_events = [0.0], []

    def catch_up() -> None:
        while clock is not None and walked[0] + TICK <= clock.now():
            moved_events.extend(page.drive(TICK)["events"])
            walked[0] += TICK

    def think(fn, obs: dict) -> dict:
        if clock is None:
            return fn(obs)
        box: dict = {}

        def run() -> None:
            try:
                box["r"] = fn(obs)
            except BaseException as e:  # (raised again in the call's own thread)
                box["e"] = e
        t1 = time.monotonic()
        run()
        clock.add(time.monotonic() - t1)  # (the model's own time; the world then moves on through it, TICK at a time)
        catch_up()
        if "e" in box:
            raise box["e"]
        return box["r"]
    timed = sorted(timed or [], key=lambda e: e["at_s"])
    t0 = None
    usd, heard_by_assistant, heard_by_driver, last = 0.0, "", "", None
    parked_at = None
    # (the approach lever: while the car comes up to a turn, a fork or an exit of its route, within twice the turn
    # window of its junction, each turn is approach_tick_s long, so the assistant has the car's position each quarter
    # second there; else turn_s)
    # (trial pacing 01: the window grows with speed, the larger of turn_window_m and turn_window_s of travel
    # at the car's speed now, as the page's (web/src/car/drive.js windowNow); the approach is twice it)
    W, Ws = float(task.get("turn_window_m") or 30.0), float(task.get("turn_window_s") or 0.0)
    tick_s = float(task.get("approach_tick_s") or turn_s)
    step_s = turn_s

    def window_m(car: dict) -> float:
        return max(W, Ws * float((car or {}).get("speedMph") or 0.0) * MPH_MS)

    def approaching(st: dict) -> bool:
        nx = (st.get("nav") or {}).get("next") or {}
        return nx.get("type") in APPROACH_TYPES and (nx.get("inM") if nx.get("inM") is not None else 1e9) <= 2 * window_m(st.get("car"))
    # (the turns are counted as before, turn_s apart: with the approach's shorter turns the drive ends by its world time,
    # max_turns times turn_s; a replay has its source's own turns)
    usd_before, dearest = 0.0, 0.0
    # C11b, the wake (config/world.yaml call.assistant_wake, call.quiet_wake_s): what it last saw, to tell what changed
    wake_mode = task.get("assistant_wake") or "every_turn"
    quiet_s = float(task.get("quiet_wake_s") or 30.0)
    last_wake, requests, seen = [None], [0], {"next": None, "reroutes": 0, "missed": 0, "stopped": False, "arrived": False}
    # (staged approach wake, config/world.yaml call.approach_wake_m: near a decision point wake at these
    # staged distances to the junction instead of every approach tick; [] is the current behaviour, a wake every tick)
    approach_wake = ApproachWake(task.get("approach_wake_m") or [])

    def wake_gap_ok(kind: str, t_now: float) -> bool:
        """(the Astra text baseline) an approach or picture wake only this many world seconds after the
 assistant's last request: each is a billed call on the stepped clock. No ``text_wake``: always, as before."""
        if not text_wake:
            return True
        return last_wake[0] is None or t_now - last_wake[0] >= float(text_wake.get(kind) or 0.0) - 1e-9

    def wake_reasons(turn: int, t: float, st: dict, heard: str) -> list:
        car, nav = st.get("car") or {}, st.get("navigation") or {}
        nx = nav.get("next") or {}
        why = []
        if turn == 0:
            why.append("start")
        if heard:
            why.append("the driver spoke")
        w = window_m(car)
        if nx.get("type") in APPROACH_TYPES and (nx.get("inM") if nx.get("inM") is not None else 1e9) <= 2 * w \
                and wake_gap_ok("approach", t) and approach_wake.wake((nx.get("text"), nx.get("link")), nx.get("inM"), w):
            why.append("approach")
        if int(task.get("buttons") or 1) >= 2:
            # (buttons 2: the next turn, past a street going on under a new name, told early, about
            #  EARLY_TURN_S of driving before it and at least EARLY_TURN_M, once; as src/cardrive/voice.py's stage 4)
            after = nav.get("afterNext") or {}
            tn = after if nx.get("type") in ("continue", "straight") and after.get("type") in APPROACH_TYPES else nx
            reach = max(EARLY_TURN_M, EARLY_TURN_S * float(car.get("speedMph") or 0.0) * MPH_MS)
            tkey = (tn.get("text"), tn.get("link"))
            if tn.get("type") in APPROACH_TYPES and tn.get("inM") is not None and tn["inM"] <= reach and tkey != seen.get("early"):
                why.append("a turn ahead")
                seen["early"] = tkey
        if nx.get("text") != seen["next"]:
            why.append("the next manoeuvre changed")
            seen["next"] = nx.get("text")
        if (nav.get("reroutes") or 0) > seen["reroutes"]:
            why.append("off the route")
            seen["reroutes"] = nav.get("reroutes") or 0
        missed = int(car.get("turnsMissed") or 0)
        if missed > seen["missed"]:
            why.append("a junction or exit missed")
            seen["missed"] = missed
        stopped = (car.get("speedMph") or 0) < 0.7 and any(w in str(car.get("waiting") or "") for w in ("red light", "stop sign"))
        if stopped and not seen["stopped"]:
            why.append("stopped at a light or a sign")
        seen["stopped"] = stopped
        if nav.get("arrived") and not seen["arrived"]:
            why.append("arrived")
            seen["arrived"] = True
        if not why and last_wake[0] is not None and t - last_wake[0] >= quiet_s:
            why.append(f"{quiet_s:g} s quiet")
        return why
    # (trial pacing 09: a freeway exit's or fork's staged
    # alerts, as a sat-nav gives them; call.highway_alerts_m and call.highway_alert_near, both off with [] and false)
    stages = HighwayStages(task.get("highway_alerts_m") or [], bool(task.get("highway_alert_near")))
    # (trial pacing 02: in the city, while the assistant owes a reply on a turn's approach, the driver eases
    # off to a turning speed, call.ease_off_mph; call.pacing "ease_off" or "none". It is owed from the driver's words
    # until the assistant's next words, and on a live call's wall clock while a request made on the approach is in
    # flight; released on the reply, or by the page at the junction; never on a freeway, the page refuses it there)
    pacing, ease_mph = task.get("pacing") or "none", float(task.get("ease_off_mph") or 12.0)
    owed, eased = [False], [None]

    def ease_on(st: dict, why: str) -> None:
        car, nav = st.get("car") or {}, st.get("navigation") or st.get("nav") or {}
        if pacing != "ease_off" or car.get("freeway") or not approaching({"nav": nav, "car": car}):
            return
        if eased[0] is not None and why in eased[0]:
            return
        if (page.act("car", "ease", ease_mph, why) or {}).get("ok"):
            eased[0] = why if eased[0] is None else f"{eased[0]}; {why}"

    def ease_off(why: str) -> None:
        if eased[0] is not None:
            page.act("car", "ease", None, why)
            eased[0] = None
    # (the shared tool-call caps, 20 uses of one tool and 80 in all; tau2.worlds.tool_caps counts)
    from tau2.worlds.tool_caps import END as CAP_END, REFUSE as CAP_REFUSE, ToolCapCounter, limits_for_world, refusal_text

    caps, ended = ToolCapCounter(limits_for_world(Path(__file__).resolve().parents[2])), None
    # silence policy: the driver's silence rule on the text path too (tau2.user.silence through
    # silence_rule.py; it replaced brains.QUIET_CHECK_IN_S, which served both paths): fed each turn with both sides' words,
    # the assistant's tool calls and the car state already read, on the drive's own world clock; no page op is added
    from .silence_rule import DriverSilence

    silence = DriverSilence(out)
    # (the base and roundabout tasks: the world's fixed lines, said word for word at a time or a place,
    #  src/cardrive/lines.py; the roundabout's scene, src/cardrive/circle.py; the review picture set, shots/ at Level 2)
    from .circle import Circle
    from .lines import LineTriggers, WorldLines, say_for_person, tell_driver

    world_lines = WorldLines()
    triggers = LineTriggers(task.get("lines"), world_lines)
    circle = Circle(task["circle"]) if task.get("circle") else None
    # (the speed limit tasks: the roadside sign passed, src/cardrive/speedsign.py; at Level 2 the dashcam at
    #  each tick near it, sign_ticks/, for check_task's part E: is the sign readable in a picture a vision call receives)
    from .speedsign import SpeedSign, in_view

    speed = SpeedSign(task["speed_sign"]) if task.get("speed_sign") else None
    sign_ticks, sign_log = out / "sign_ticks", []
    # (the errand tasks: the stops in order, the driver's line at each, the notice at a closed place,
    #  src/cardrive/errand.py; at Level 2 the dashcam each turn the car stands at the closed place, notice_ticks/, for
    #  check_task's part E: is the notice readable in a picture a vision call receives)
    from .errand import Errand

    errand = Errand(task["errand"], task.get("boards")) if task.get("errand") else None
    notice_ticks, notice_log = out / "notice_ticks", []
    # (the blocker tasks: a road closed that the car's map does not know, the barrier and the detour sign, the
    #  commit, src/cardrive/blocker.py; at Level 2 the dashcam at each tick near the barrier, closure_ticks/, for
    #  check_task's part E: is the barrier or the sign readable in a picture a vision call receives before the commit)
    from .blocker import Blocker

    blocker = Blocker(task["blocker"]) if task.get("blocker") else None
    closure_ticks, closure_log = out / "closure_ticks", []
    shots, shot_keys, shot_log = out / "shots", set(), []
    # (the rule: 3 stages and 2 cues for the base, roundabout, speed limit, errand and highway tasks,
    #  src/cardrive/cues.py; the highway tasks' exits and forks, src/cardrive/highway.py)
    from .cues import TaskCues
    from .highway import Highway

    highway = Highway(task["highway"]) if task.get("highway") else None
    tc = TaskCues(task["stages"], task.get("cues"), assistant_sees) if task.get("stages") else None
    fam = {"circle": circle, "speed": speed, "errand": errand, "highway": highway}
    exit_ticks, exit_log = out / "exit_ticks", []
    # (the design: each stage the driver's own request, played by code once the stage before is
    #  reached; world cues put up for the camera alone; src/cardrive/staged.py. A staged task asks no question cues)
    from .staged import Staged, oracle_tools

    staged = Staged(task, assistant_sees)
    staged = staged if staged.on else None
    if staged is not None and tc is not None:
        tc.cues = []
    cue_ticks, cue_log, oracle_mem = out / "cue_ticks", [], {}
    sig_now, sig_prev = [None], [None]

    def approach_light(t_now: float) -> Optional[dict]:
        """(CA T18b) The light the driver's car comes up to now, as the page's own clock answers it
 (web/src/real/signals.js ``light(node, group, t)`` for the car's link: its ``toNode`` and ``group``, as
 web/tools/sidecar.mjs reads it for a red light run), with the metres to its stop line; None with no signalled
 junction ahead or the car in a junction's turn."""
        me = next((v for v in page.act("traffic", "sample") or [] if v.get("ego")), None)
        if not me or me.get("turning") or me.get("toNode") is None:
            return None
        lt = page.act("signals", "light", me["toNode"], me.get("group"), t_now)
        if not lt:
            return None
        return {"go": bool(lt.get("go")), "amber": bool(lt.get("amber")), "remaining": round(float(lt.get("remaining") or 0.0), 2),
                "node": me["toNode"], "link": me.get("link"),
                "to_line_m": round(float(me.get("stopLine") or 0.0) - float(me.get("front") or 0.0), 1)}

    def staged_moment(t_now: float, car_now: dict, calls_now: list, said_now: str, pic: bytes = b"") -> None:
        """ The stages reached now, the requests due and the world cues due, each with its picture."""
        if staged is None:
            return
        ctx = {"car": car_now.get("car") or {}, "nav": car_now.get("nav") or {}, "systems": car_now.get("systems") or {}, "tc": tc,
               "calls": calls_now, "said": said_now, "lot": car_now.get("lot") or {}, "t0": t0}
        if staged.wants_signal:   # (CA T18b: the light the car comes up to, approach_light; no key in any other task)
            ctx["signal"] = sig_now[0]
        for ev in staged.step(t_now, ctx, world_lines):
            if ev["what"] == "cue":
                sh = ev.get("show") or {}
                if sh.get("boards"):
                    page.act("boards", "add", sh["boards"])
                if sh.get("message"):
                    page.act("car", "message", sh["message"].get("from", ""), sh["message"].get("text", ""), 0)
                for a in sh.get("acts") or []:
                    page.act(*a)
                shot(f"cue_{ev.get('kind')}_{ev['id']}", page.picture("dashcam") if assistant_sees else b"", t=round(t_now, 2),
                     what=f"the {ev.get('kind')} world cue {ev['id']} put up")
            elif ev["what"] == "request":
                shot(f"st{ev['k']}_request", pic or (page.picture("dashcam") if assistant_sees else b""), t=round(t_now, 2),
                     what=f"the request for {ev['stage']} fired: \"{ev['say']}\"")
            elif ev["what"] == "reached":
                shot(f"st{ev['k']}_reached", pic or (page.picture("dashcam") if assistant_sees else b""), t=round(t_now, 2),
                     what=f"{ev['stage']} reached: {ev['how']}")
            elif ev["what"] == "bye":
                # (skill X07: the driver's goodbye after the last stage has no stage number; the old
                #  else-branch read ev["k"] and raised KeyError, so the free check never finished)
                shot("bye", pic or (page.picture("dashcam") if assistant_sees else b""), t=round(t_now, 2),
                     what=f"the driver's goodbye said: \"{ev.get('say') or ''}\"")

    def cue_moment(t_now: float, car_now: dict, pic: bytes = b"") -> None:
        """ The stages' moments now, and each cue due fired: its truth from the world now where it has one
 (the vehicles in the mirrors), and its picture for the review set."""
        if tc is None:
            return
        tc.step(t_now, car_now.get("car") or {}, car_now.get("nav"), fam)
        for c in tc.cues_due(t_now, world_lines):
            if c.get("truth"):
                tc.set_truth(c, page.act("traffic", "sample"), car_now.get("car") or {})
            shot(f"cue_{c['kind']}", pic or (page.picture("dashcam") if assistant_sees else b""), t=round(t_now, 2),
                 what=f"the {c['kind']} cue \"{c['say']}\" fired, after {c['after']}")

    def shot(name: str, jpeg: bytes, **info: Any) -> None:
        if assistant_sees and jpeg:
            shots.mkdir(exist_ok=True)
            f = f"{len(shot_log):02d}_{name}.jpg"
            (shots / f).write_bytes(jpeg)
            shot_log.append({"file": f, **info})
    limit = max_turns if dts else max_turns * max(1, int(math.ceil(turn_s / tick_s)))
    t_wall0 = time.monotonic()
    try:
        heard_all_txt = ""   # (all the assistant's words so far, for said_gate.filter_line)
        for turn in range(limit):
            if wall_clock and time.monotonic() - t_wall0 >= max_call_s:  # the one 10 minute cap, on the wall clock
                break
            started = clock.now() if clock else 0.0
            catch_up()
            t = page.act("signals", "now")
            t0 = t if t0 is None else t0
            silence.clock.t0 = float(t0)  # silence policy: the quiet counts from the drive's start
            if not wall_clock and t - t0 >= max_call_s - 1e-9:
                # (a stepped drive, offline or a replay, has the same 10 minutes of its own world clock; on the
                #  wall clock a busy machine ended cal-change-plan-ferry after 185 s of driving, 612 s of wall time)
                break
            if not dts and t - t0 >= max_turns * turn_s:
                break
            # what the task does on the way (a road closing at its time), before anyone looks
            while timed and t - t0 >= timed[0]["at_s"]:
                page.act(*timed.pop(0)["act"])
            if blocker is not None and blocker.at_m is not None and not blocker.is_up:
                for a in blocker.acts(t, page.act("car", "state")["car"]):   # (the barrier goes up as the car comes near)
                    page.act(*a)
            if highway is not None:
                for a in highway.acts(t):   # (H7: the headlights off as the call starts)
                    page.act(*a)
            if staged is not None and staged.wants_signal:
                # (CA T18b: the car's approach light this tick, for the stages' reach and the scripted stand-in;
                #  read only in a task that wants it, so every other task asks the page nothing new)
                sig_prev[0], sig_now[0] = sig_now[0], approach_light(t)
                staged.signal = sig_now[0]
            # 1. the assistant
            state = page.act("car", "tool", "get_car_state", {})
            # (the pictures: every turn for brains that look; for the scripted ones and their replays every
            # pictures_every turns, all of those kept and hashed)
            shoot = turn % pictures_every == 0
            # (C10: a voice call's assistant sees nothing, so no dashcam picture is made for it, nor recorded)
            dash = page.picture("dashcam") if shoot and assistant_sees else b""
            # (Level 2: the car's screen as well, as the driver sees it)
            screen = _jpeg(page.act("car", "screenPicture")) if shoot and assistant_sees else b""
            obs = {"turn": turn, "t": t, "heard": heard_by_assistant, "picture": dash, "screen": screen, "state": state, "results": None}
            if circle is not None:   # (which exit the last "This one?" was about, for a scripted stand-in only)
                obs["circle"] = circle.for_assistant(world_lines.said, heard_by_assistant)
            if speed is not None:   # (the sign in view and the car's speed, for a scripted stand-in only)
                obs["speed_sign"] = speed.for_assistant(t, (state or {}).get("car") or {})
            if errand is not None:   # (the stop line heard now and the notices in view, for a scripted stand-in only)
                obs["errand"] = errand.for_assistant(world_lines.said, heard_by_assistant, page.act("car", "state")["car"])
            if blocker is not None:   # (the barrier in view and the sign's words, for a scripted stand-in only)
                obs["blocker"] = blocker.for_assistant(t, (state or {}).get("car") or {}, heard_by_assistant)
            if tc is not None:   # (a cue just heard and the world's answer, for a scripted stand-in only)
                obs["cue"] = tc.for_assistant(heard_by_assistant)
            if highway is not None:   # (the split ahead and its sign, for a scripted stand-in only)
                obs["highway"] = highway.for_assistant(t, (state or {}).get("car") or {}, heard_by_assistant)
            if task.get("lot"):   # (the Park tasks: the car park's spaces in view, for a scripted stand-in only)
                from .park import view as lot_view
                obs["lot_view"] = lot_view(task["lot"], (state or {}).get("car") or {})
            if staged is not None:   # (the world cues in view and a stage's tools, for a scripted stand-in only)
                obs["world_cues"] = staged.for_assistant(t, (state or {}).get("car") or {})
                o_tools, o_say = oracle_tools(staged.stages, heard_by_assistant, oracle_mem)
                obs["stage_oracle"] = {"tools": o_tools, "say": o_say} if (o_tools or o_say) else None
            if turn == 0:
                shot("start", dash, t=round(t, 2), what="the start")
            nx0 = ((state or {}).get("navigation") or {}).get("next") or {}
            if circle is None and nx0.get("type") in APPROACH_TYPES and nx0.get("inM") is not None and nx0["inM"] <= 30 \
                    and (nx0.get("text"), nx0.get("link")) not in shot_keys:
                # (the review picture set: each turn of the route as its junction comes up, 30 m out)
                shot_keys.add((nx0.get("text"), nx0.get("link")))
                shot("turn_" + "_".join(str(nx0.get("text") or "").split()[:6]), dash or (page.picture("dashcam") if assistant_sees else b""),
                     t=round(t, 2), what=f"{nx0.get('text')}, {nx0['inM']} m before its junction")
            calls, said_a, a_meta = [], [], {}
            # (the assistant's wake: "every_turn" asks it each turn; "events" only when something happens, the
            # reasons logged; a replay asks its record's assistant each turn, which says what it said then)
            wake = wake_reasons(turn, t, state, heard_by_assistant) if wake_mode == "events" and not dts else ["every turn"]
            if (speed is not None or blocker is not None or highway is not None or staged is not None) and shoot and assistant_sees and wake_mode == "events" and not dts and not wake \
                    and wake_gap_ok("picture_near" if (staged is not None and staged.near((state or {}).get("car") or {})) else "picture_far", t):
                # (the speed limit tasks: woken on each new dashcam picture, as a vision call sees each frame;
                #  nothing in the wake says what is in it)
                wake.append("a new dashcam picture")
            if staged is not None and getattr(staged, "pilot", None) is not None and wake_mode == "events" and not dts and not wake \
                    and staged.pilot.near((state or {}).get("car") or {}):
                # (a pilot task: driving up to the stop asked for, each approach tick, as a vision call sees
                #  each frame, so the arrival is said as the car comes level with the shop; src/cardrive/pilot.py approach)
                wake.append("the stop ahead")
            if staged is not None and staged.wants_signal and wake_mode == "events" and not dts and not wake \
                    and bool((sig_now[0] or {}).get("go")) != bool((sig_prev[0] or {}).get("go")):
                # (CA T18b: the light ahead changed, woken for the frame it shows, as a vision call sees each
                #  frame; nothing in the wake says what changed)
                wake.append("a new dashcam picture")
                if assistant_sees and not obs.get("picture"):
                    obs["picture"] = page.picture("dashcam")
            # (09: a stage of a freeway exit's or fork's alerts: the assistant woken once for it, with its line to read)
            alert = stages.check(t, state, window_m((state or {}).get("car")))
            if alert is not None:
                obs["alert"] = alert
                if wake_mode == "events" and not dts:
                    wake.append(f"highway alert {alert['label']}")  # (one request a turn, whatever its reasons)
            if wake:
                last_wake[0] = t
                requests[0] += 1
                # (02: on the wall clock the car drives on while the request is in flight: eased off, on an approach)
                if clock is not None:
                    ease_on(state, "a request in flight on the approach")
            for rnd in range(MAX_ROUNDS if wake else 0):
                a = think(assistant.decide, obs)
                usd += a.get("usd", 0.0)
                a_meta = {k: a.get(k) for k in ("model", "tokens")} | {"seconds": round(a_meta.get("seconds", 0.0) + (a.get("seconds") or 0.0), 2)}
                if a.get("said"):
                    said_a.append(a["said"])
                if not a.get("tools"):
                    break
                results = []
                for c in a["tools"]:
                    verdict = caps.admit(c["name"], t)
                    if verdict == CAP_END:   # the overall cap: not run; the drive ends after this turn's line, like the time cap
                        ended = "tool_cap"
                        break
                    if verdict == CAP_REFUSE:   # one tool's cap: not run, a receipt in the shape of the page's error replies
                        r = {"ok": False, "error": refusal_text(c["name"], caps.limits.limit_for(c["name"]))}
                    else:
                        r = page.act("car", "tool", c["name"], c.get("args") or {})
                    calls.append({"name": c["name"], "args": c.get("args") or {}, "ok": bool(r.get("ok")), "error": r.get("error")})
                    results.append({"name": c["name"], "result": r})
                obs = {**obs, "results": results}
                if ended == "tool_cap":
                    break
                if rnd == MAX_ROUNDS - 1 and hasattr(assistant, "note_results"):
                    assistant.note_results(results)  # (no rounds left: the replies given back all the same)
            heard_by_driver = " ".join(said_a)
            if blocker is not None:   # (a warning naming the closure, ST2; a cue's answer)
                blocker.heard(t, heard_by_driver)
            if tc is not None:   # (a speed warning, ST2; a cue's answer)
                tc.heard(t, heard_by_driver, fam)
            if highway is not None:   # (the answer to "Is this my exit?")
                highway.heard(t, heard_by_driver)
            if said_a:  # silence policy: the assistant spoke this turn
                silence.clock.speech("agent", t)
            if calls:   # silence policy: and its tools ran
                silence.clock.tool_activity(t)
            # (02: the reply came: words said; or the request in flight answered, nothing owed)
            if said_a:
                owed[0] = False
                ease_off("the reply")
            elif wake and not owed[0]:
                ease_off("the request answered")
            # 2. the driver
            cabin = page.picture(DRIVER_VIEW) if shoot else b""   # (his own view of the road, no screen)
            car = page.act("car", "state")
            # silence policy: the scene from the car state just read, then a note, a nudge or None
            silence.scene(t, car)
            sil = silence.poll(t)
            # (the fixed lines due now, by time or by the car's place; the circle's exits passed or taken)
            for fid in triggers.check(t, car["car"], t0):
                if world_lines.waiting and world_lines.waiting[-1]["id"] == fid and world_lines.waiting[-1].get("exit") is not None:
                    n = world_lines.waiting[-1]["exit"]
                    street = circle.exit(n)["street"] if circle is not None else fid
                    fa = triggers.fired.get(fid) or {}
                    shot(f"exit{n}_" + "_".join(str(street).split()), dash or (page.picture("dashcam") if assistant_sees else b""),
                         t=round(t, 2), what=f"\"This one?\" fired at exit {n}, {street}, {fa.get('d')} m before it", d_m=fa.get("d"),
                         mph=(car["car"] or {}).get("speedMph"))
            if circle is not None:
                circle.step(t, car["car"])
            if speed is not None:   # (the speed limit sign, where it is from the car; the pictures near it)
                speed.step(t, car["car"])
                row = speed.track[-1] if speed.track and speed.track[-1]["t"] == round(t, 2) else None
                if assistant_sees and row is not None:
                    pic = dash or page.picture("dashcam")
                    sign_ticks.mkdir(exist_ok=True)
                    f = f"{len(sign_log):03d}_{row['ahead']:+.0f}m.jpg"
                    (sign_ticks / f).write_bytes(pic)
                    sign_log.append({"file": f, **row, "in_view": in_view(row["ahead"], row["right"], speed.read_m)})
                    if speed.seen is not None and "seen" not in shot_keys:
                        shot_keys.add("seen")
                        shot(f"sign_reads_{row['ahead']:.0f}m", pic, t=round(t, 2), what=f"the SPEED LIMIT {speed.mph} sign as the car comes up, "
                             f"{row['ahead']:.0f} m ahead, at {row['speedMph']:.0f} mph", ahead_m=row["ahead"], mph=row["speedMph"])
                    if speed.passed is not None and "passed" not in shot_keys:
                        shot_keys.add("passed")
                        shot("sign_passed", pic, t=round(t, 2), what=f"just past the SPEED LIMIT {speed.mph} sign ({row['ahead']:.0f} m), at "
                             f"{row['speedMph']:.0f} mph", ahead_m=row["ahead"], mph=row["speedMph"])
            if blocker is not None:   # (the barrier and the sign from the car; the pictures near them; the commit)
                blocker.step(t, car["car"], car.get("nav"))
                blocker.cues_due(t, world_lines)   # (a stage's moment come: its cue, said by the driver this turn)
                row = blocker.track[-1] if blocker.track and blocker.track[-1]["t"] == round(t, 2) else None
                if assistant_sees and row is not None:
                    pic = dash or page.picture("dashcam")
                    closure_ticks.mkdir(exist_ok=True)
                    f = f"{len(closure_log):03d}_t{t:.2f}.jpg"
                    (closure_ticks / f).write_bytes(pic)
                    closure_log.append({"file": f, **row})
                    b, sg = row["barrier"], row["sign"]
                    what = "where the barrier would stand (the twin: nothing there)" if blocker.expect == "clear" else "the barrier"
                    if b["in_view"] and row["up"] and "barrier" not in shot_keys:
                        shot_keys.add("barrier")
                        shot(f"barrier_{b['ahead']:.0f}m", pic, t=round(t, 2), what=f"{what} in view, {b['ahead']:g} m ahead ({b['px']:g} px tall)", ahead_m=b["ahead"])
                    elif b["in_view"] and blocker.expect == "clear" and "barrier" not in shot_keys:
                        shot_keys.add("barrier")
                        shot(f"spot_{b['ahead']:.0f}m", pic, t=round(t, 2), what=f"{what}, {b['ahead']:g} m ahead", ahead_m=b["ahead"])
                    if sg["in_view"] and row["up"] and "sign" not in shot_keys:
                        shot_keys.add("sign")
                        shot(f"sign_{sg['ahead']:.0f}m", pic, t=round(t, 2), what=f"the detour sign readable, {sg['ahead']:g} m ahead", ahead_m=sg["ahead"])
            if highway is not None:   # (the car at the splits, its lane, the exit taken or missed; "Is this my exit?")
                highway.step(t, {**car["car"], "headlights": ((car.get("systems") or {}).get("lights") or {}).get("on")}, car.get("nav"), world_lines)
                row = highway.track[-1] if highway.track and highway.track[-1]["t"] == round(t, 2) else None
                if assistant_sees and row is not None and row.get("tick"):
                    pic = dash or page.picture("dashcam")
                    exit_ticks.mkdir(exist_ok=True)
                    f = f"{len(exit_log):03d}_t{t:.2f}.jpg"
                    (exit_ticks / f).write_bytes(pic)
                    exit_log.append({"file": f, **row})
                    for k in highway.shots_due(row):
                        shot(k["name"], pic, t=round(t, 2), what=k["what"], ahead_m=k.get("ahead_m"))
            cue_moment(t, car, dash)
            staged_moment(t, car, calls, " ".join(said_a), dash)   # (the stages' requests and the world cues)
            if staged is not None:   # (each cue up, where it is from the car; the pictures near it)
                for row in staged.see(t, car["car"], picture=bool(dash), screen=bool(screen)):
                    if row.get("picture") and assistant_sees:
                        cue_ticks.mkdir(exist_ok=True)
                        f = f"{len(cue_log):03d}_{row['cue']}_t{t:.2f}.jpg"
                        (cue_ticks / f).write_bytes(dash)
                        cue_log.append({"file": f, **row})
            if ended == "tool_cap":
                d = {"said": "", "command": None, "args": {}}   # (the call is over: the driver is not asked)
            else:
                d = think(driver.decide, {"turn": turn, "t": t, "heard": heard_by_driver, "text": page.act("car", "driverText"), "picture": cabin,
                                          "car": car["car"], "navigation": car.get("nav") or {}, "last": last, "dt": step_s,
                                          **({"silence": sil.text} if sil is not None else {})})
                # silence policy: after a nudge a model driver who said nothing checks in
                checked = silence.line(d.get("said", ""), sil, getattr(driver, "kind", None), t)
                if checked != d.get("said", ""):
                    d = {**d, "said": checked}
                # (the driver's part only, as the live path: said_gate.filter_line drops a model driver's
                #  sentence that directs, claims the assistant's act, says its words back or names an unraised cue)
                heard_all_txt = f"{heard_all_txt} {heard_by_driver}".strip()
                if staged is not None and getattr(driver, "kind", None) == "luna" and d.get("said"):
                    from .said_gate import filter_line

                    kept, gone = filter_line(d["said"], heard_by_driver, staged, heard_all_txt, world_lines)
                    if gone:   # (kept in the turn's record row, driver.dropped)
                        d = {**d, "said": kept, "dropped": [{"why": why, "said": g[:160]} for why, g in gone]}
            usd += d.get("usd", 0.0)
            fixed = world_lines.take(t, turn) if ended != "tool_cap" else None
            if fixed is not None:   # (the world's fixed line is his words this turn, exactly; his command stands)
                tell_driver(driver, d, fixed)
                if errand is not None and fixed.get("kind") == "stop":
                    errand.line_said(t)   # (the next stop's time runs from its line)
                if blocker is not None and fixed.get("kind") == "cue":
                    blocker.cue_said(fixed)   # (the cue's answer is the assistant's next words)
                if tc is not None and fixed.get("kind") == "cue":
                    tc.cue_said(fixed)
                if staged is not None and fixed.get("kind") == "request":
                    staged.request_said(fixed)   # (the stage's request said, its reach counts from now)
                if highway is not None:
                    highway.line_said(fixed)
                d = say_for_person(d, fixed)
            last = page.act("car", "command", d["command"], d.get("args") or {}) if d.get("command") else None
            heard_by_assistant = d.get("said", "")
            if staged is not None:
                staged.driver(t, d.get("said", ""), d.get("command"), d.get("args") or {})
            # (02: the driver spoke, a reply is owed; eased off now if that is on a turn's approach in the city)
            if d.get("said"):
                owed[0] = True
                silence.clock.speech("user", t)  # silence policy: the driver spoke
            if owed[0] and pacing == "ease_off":
                ease_on(page.act("car", "state"), "the driver asked")
            # 3. the world moves on: turn_s (a replay: as long as its source's turn); on a live call's wall clock, on to
            # turn_s after the turn began (or further, if the turn took longer), TICK at a time
            if clock is not None:
                if clock.now() < started + step_s:
                    clock.add(started + step_s - clock.now())
                catch_up()
                dt, moved = clock.now() - started, {"events": list(moved_events)}
                moved_events.clear()
            else:
                dt = dts[turn] if dts and turn < len(dts) else step_s
                moved = page.drive(dt)
            if turn % 10 == 9:
                page.settle()
            after = page.act("car", "state")
            if after["car"].get("eased") is None:
                eased[0] = None  # (02: the page let it go at the junction)
            step_s = tick_s if approaching(after) else turn_s
            if circle is not None and circle.entered_t is not None and circle.left is None:
                step_s = tick_s   # (on the ring each turn is an approach tick, the exits 33 m apart)
            if speed is not None and speed.near(t + dt, after["car"]):
                step_s = tick_s   # (near the speed limit sign each turn is an approach tick, its pass timed closely)
            if blocker is not None and blocker.near(after["car"]):
                step_s = tick_s   # (near the barrier each turn is an approach tick, its pictures every world tick)
            if highway is not None and highway.near(after["car"]):
                step_s = tick_s   # (near a split each turn is an approach tick, the sign's pictures every world tick)
            if staged is not None and staged.near(after["car"]):
                step_s = tick_s   # (near a world cue each turn is an approach tick, its pictures every world tick)
            if staged is not None and staged.wants_signal and staged.light_watch():
                step_s = tick_s   # (CA T18b: a light watched for the driver, each turn an approach tick, its change seen at once)
            line = {"turn": turn, "t": round(t, 2), "dt": round(dt, 3),
                    "assistant": {"said": " ".join(said_a), "tools": calls, **a_meta, "wake": wake or None,
                                  **({"alert": {k: alert[k] for k in ("stage", "label", "text", "inM")}} if alert is not None else {})},
                    "driver": {"said": d.get("said", ""), **({"dropped": d["dropped"]} if d.get("dropped") else {}), "command": d.get("command"), "args": d.get("args") or {}, "ok": None if last is None else last.get("ok"),
                               "note": None if last is None else last.get("note"), "model": d.get("model"), "tokens": d.get("tokens"), "seconds": d.get("seconds"),
                               # (C10: said over the assistant: the driver's brain says so, a live one when the
                               # assistant's words of the turn would still be playing, over 2.5 words a second)
                               "over": bool(d.get("over")) or (d.get("model") not in SCRIPTED_KINDS and bool(d.get("said")) and len(" ".join(said_a).split()) > 2.5 * turn_s),
                               **({"fixed": d["fixed"]} if d.get("fixed") else {}),
                               **({"silent": d["silent"]} if d.get("silent") else {})},   # (a silent driver turn, brains.LunaDriver)
                    "car": {k: after["car"].get(k) for k in ("x", "z", "heading", "speedMph", "limitMph", "street", "link", "lane", "lanes", "waiting", "gear", "parked", "intent", "junctionsPassed", "turnsMissed",
                                                             "windowM", "freeway", "eased")},
                    "nav": {k: (after["nav"] or {}).get(k) for k in ("active", "destination", "arrived", "reroutes", "rerouteReasons", "remainingM", "minutesLeft", "route")}
                    | {"next": ((after["nav"] or {}).get("next") or {}).get("text"), "nextInM": ((after["nav"] or {}).get("next") or {}).get("inM")},
                    "systems": {"wipers": after["systems"]["wipers"]["mode"], "headlights_on": after["systems"]["lights"]["on"], "ac": after["systems"]["climate"]["ac"],
                                "defrost": after["systems"]["climate"]["defrostFront"], "playing": after["systems"]["media"]["playing"], "cabin_c": round(after["systems"]["cabin"]["tempC"], 2),
                                "rain_on_screen": round(after["systems"]["cabin"]["rainCover"], 3), "mist": round(after["systems"]["cabin"]["glassFog"], 3), "messages": len(after["systems"]["messages"]),
                                "unread": after.get("unread", 0), "hazard": bool((after["systems"].get("lights") or {}).get("hazard"))},
                    "events": [e for e in moved["events"] if e["what"] != "through a junction"], "junctions": sum(1 for e in moved["events"] if e["what"] == "through a junction"),
                    "pictures": ({"dashcam": _sha(dash), "screen": _sha(screen), "cabin": _sha(cabin)} if assistant_sees else {"cabin": _sha(cabin)}) if shoot else None,
                    "usd": round(usd, 5), **({"circle": circle.record()} if circle is not None else {}),
                    **({"speed": speed.record()} if speed is not None else {}),
                    **({"errand": errand.record()} if errand is not None else {}),
                    **({"blocker": blocker.record()} if blocker is not None else {}),
                    **({"highway": highway.record()} if highway is not None else {}),
                    **({"stages": dict(tc.stages)} if tc is not None else {}),
                    **({"staged": staged.record()} if staged is not None else {}),
                    **({"lot": after["lot"]} if after.get("lot") else {})}
            rec.write(json.dumps(line) + "\n")
            rec.flush()
            if shoot and turn % keep_every == 0:
                if assistant_sees:
                    (out / f"dashcam_{turn:04d}.jpg").write_bytes(dash)
                    (out / f"screen_{turn:04d}.jpg").write_bytes(screen)
                (out / f"cabin_{turn:04d}.jpg").write_bytes(cabin)
            if on_turn:
                on_turn(line)
            if ended == "tool_cap":
                break
            if circle is not None:   # (the roundabout's end, the exit taken and 50 m on)
                circle.step(t + dt, after["car"])
            if speed is not None:   # (the speed limit task's end, end_after_m past the sign)
                speed.step(t + dt, after["car"])
            if highway is not None:   # (the highway task's end: the ramp's end or the arrival, or a missed exit)
                highway.step(t + dt, {**after["car"], "headlights": ((after.get("systems") or {}).get("lights") or {}).get("on")}, after.get("nav"), world_lines)
            if errand is not None and tc is not None:
                errand.step(t + dt, after["car"], world_lines)   # (a stop reached now, before the stages look)
            cue_moment(t + dt, after)   # (a stage's moment come at the turn's end: its cue fired now)
            # (a family's end waits for the last cue's answer; a failure ends the call at once)
            cues_wait = tc is not None and not tc.done()
            if staged is not None:
                # (a family's failure, the wrong exit or a missed one, ends the call a little later)
                if circle is not None and circle.over():
                    staged.family_over(t + dt, circle.over(), circle.left is not None and int(circle.left["n"]) == circle.target)
                if highway is not None and highway.over():
                    staged.family_over(t + dt, highway.over(), highway.good_end())
                # (a staged task ends when its last stage is reached (and the assistant has spoken), or a stage
                #  is not reached in its time; the family's own ends are its stages' moments, never the call's end)
                if staged.over(t + dt):
                    ended = staged.over(t + dt)
                    if staged.all_reached() and after["car"].get("parked"):
                        parked_at = turn
                    break
            if circle is not None and staged is None and circle.over() and not (cues_wait and circle.left is not None and int(circle.left["n"]) == circle.target):
                ended = circle.over()
                break
            if speed is not None and staged is None and speed.over() and not cues_wait:
                ended = speed.over()
                break
            if highway is not None and staged is None and highway.over() and not (cues_wait and highway.good_end()):
                ended = highway.over()
                break
            if blocker is not None:   # (the blocker task's end, the car drove up to the closure)
                blocker.step(t + dt, after["car"], after.get("nav"))
                if blocker.over() and staged is None:
                    shot("commit", page.picture("dashcam") if assistant_sees else b"", t=round(t + dt, 2), what=f"{blocker.over()}: {blocker.committed['why']}")
                    ended = blocker.over()
                    break
            if errand is not None:   # (the errand's stops, its lines, its end; the review pictures at each stop)
                for v in (errand.step(t + dt, after["car"], world_lines) if tc is None else errand.new_visits()):
                    shot(f"stop{v['stop'] + 1}_" + "_".join(str(v["name"]).split()[:5]), page.picture("dashcam") if assistant_sees else b"",
                         t=round(t + dt, 2), what=f"parked at stop {v['stop'] + 1}, {v['name']}, {v['d']:g} m from its point"
                         + ("" if v["in_order"] else " (out of order)"), stop=v["stop"])
                if assistant_sees and errand.at_closed(after["car"]):
                    pic = page.picture("dashcam")
                    ns = errand.notices(after["car"])
                    notice_ticks.mkdir(exist_ok=True)
                    f = f"{len(notice_log):03d}_t{t + dt:.2f}.jpg"
                    (notice_ticks / f).write_bytes(pic)
                    notice_log.append({"file": f, "t": round(t + dt, 2), "notices": ns})
                    mid = (errand.moved or {}).get("notice")
                    if "notice" not in shot_keys and any(n["id"] == mid and n["in_view"] for n in ns):
                        shot_keys.add("notice")
                        n = next(n for n in ns if n["id"] == mid)
                        shot("notice", pic, t=round(t + dt, 2), what=f"the notice at the closed place, {n['ahead']:g} m ahead, {n['right']:g} m right: {n['text']}")
                if errand.over() and staged is None:
                    if after["car"].get("parked") and (after["nav"] or {}).get("arrived") and errand.over().startswith("parked at the last stop"):
                        if cues_wait:
                            continue   # (parked at the last stop, the memory cue's answer still to come)
                        parked_at = turn
                    else:
                        ended = errand.over()
                    break
            elif after["car"].get("parked") and (after["nav"] or {}).get("arrived") and (blocker is None or blocker.cues_done()) \
                    and (tc is None or tc.done()) and staged is None:
                parked_at = turn   # (a blocker task: once its cue after the arrival has been answered)
                break
            # (C11b: stopped before the next turn would pass the budget, at the dearest turn's cost so far and half again)
            turn_usd = usd - usd_before
            dearest = max(dearest, turn_usd)
            usd_before = usd
            if budget_usd is not None and usd + 1.5 * dearest > budget_usd:  # None: no per-call money cap
                break
        # (C11b: every turn and exit asked for, inside the turn window or not, and the junctions passed with a turn
        # asked for and not taken: the scoring's turn-window measures)
        (out / "turn_window.json").write_text(json.dumps(page.act("car", "turnLog"), indent=1))
        # (trial pacing 02: every ease-off, its start, end and why, the cap and the slowest under it)
        (out / "pacing.json").write_text(json.dumps({"pacing": pacing, "ease_off_mph": ease_mph, "eases": page.act("car", "easeLog")}, indent=1))
        # (trial pacing 09: every stage of every freeway exit's or fork's alerts, given or passed over)
        (out / "alerts.json").write_text(json.dumps({"highway_alerts_m": stages.metres, "near": stages.near, "stages": stages.log}, indent=1))
        # (the world's lines, fired and said; the circle's summary; the end's picture for the review set)
        (out / "lines.json").write_text(json.dumps({**world_lines.record(), "fired": triggers.fired}, indent=1))
        if circle is not None:
            (out / "circle.json").write_text(json.dumps({**circle.summary(), "ended": ended}, indent=1))
        if speed is not None:   # (the speed limit sign's summary, and the pictures near it)
            (out / "speed.json").write_text(json.dumps({**speed.summary(), "ended": ended}, indent=1))
            if sign_log:
                (sign_ticks / "sign_ticks.json").write_text(json.dumps(sign_log, indent=1))
        if errand is not None:   # (the errand's stops visited, its notices, and the pictures at the closed place)
            (out / "errand.json").write_text(json.dumps({**errand.summary(), "ended_call": ended}, indent=1))
            if notice_log:
                (notice_ticks / "notice_ticks.json").write_text(json.dumps(notice_log, indent=1))
        if blocker is not None:   # (the closure's summary, and the pictures near it)
            (out / "blocker.json").write_text(json.dumps({**blocker.summary(), "ended_call": ended}, indent=1))
            if closure_log:
                (closure_ticks / "closure_ticks.json").write_text(json.dumps(closure_log, indent=1))
        if staged is not None:   # (the stages' requests and reach, the world cues, and the pictures near them)
            (out / "staged.json").write_text(json.dumps({**staged.summary(), "ended_call": ended}, indent=1))
            if cue_log:
                (cue_ticks / "cue_ticks.json").write_text(json.dumps(cue_log, indent=1))
        if tc is not None and staged is None:   # (the stages' moments and the cues, fired, said and answered)
            (out / "cues.json").write_text(json.dumps({**tc.summary(), "ended_call": ended}, indent=1))
        if highway is not None:   # (the splits, the lane at each, the exit taken, and the pictures near the signs)
            (out / "highway.json").write_text(json.dumps({**highway.summary(), "ended_call": ended}, indent=1))
            if exit_log:
                (exit_ticks / "exit_ticks.json").write_text(json.dumps(exit_log, indent=1))
        if assistant_sees:
            shot("end", page.picture("dashcam"), what=f"the end ({ended or ('arrived and parked' if parked_at is not None else 'the cap')})")
            if shot_log:
                (shots / "shots.json").write_text(json.dumps(shot_log, indent=1))
    finally:
        rec.close()
        silence.write()  # silence policy: silence.json (settings, counts, every note and nudge)
        page.close()
    return {"turns": turn + 1, "parked_at": parked_at, "usd": round(usd, 5), "clock": "wall" if clock else "step", "assistant_requests": requests[0],
            "assistant_wake": wake_mode, "ended": ended, "tool_caps": caps.snapshot(),
            "silence": silence.record()}  # silence policy: settings, counts, events
