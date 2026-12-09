# C13, a true-duplex Gemini Live VOICE drive of California World: the Live assistant speaks and hears, Luna is spoken by ElevenLabs, the car runs on the wall clock, two clocks recorded
"""``run_voice_drive`` runs one Level 1 voice call (``path_of(...) == "voice"``) on California's real-map drive, the
streaming counterpart of the turn-based text path (``src/cardrive/episode.py`` ``drive``). It mirrors New York World's
N17 voice call (``worlds/nycworld/src/call/voice.py``), but on California's own architecture: the car body and the
world are the hidden browser page (``src/cardrive/page.py`` ``CarPage``) driven op by op through the ``OpLog`` of
``episode.py`` (so a voice drive replays byte for byte, just as a text drive does), the assistant's tools are the car's
own (``page.act("car", "tool",...)``), and arrival is read from the navigation, never from a model. No cross-world
import: the Live wire (``AgentSession``), the fake wire, ``SpokenUser``/``VoiceTrack``, ``live_setup``/``usage_usd`` are
harness primitives both worlds already have (``tau2.*``); the local wiring is new here.

Four asyncio tasks share the wall clock, as N17's four do:

- the car pump (``_car_pump``): world time runs on the wall clock, the car and its traffic stepping ``TICK`` at a time
 (``page.drive(TICK)``, the same op ``episode.py`` logs), also while the assistant thinks or talks: the car drives on,
 on its last command. The pump owns the one sidecar, so every page op goes through it, in order.
- the assistant (``_agent_loop``): the Live session's audio and transcript become its words, its usage becomes money
 ("gemini live turn", priced by ``usage_usd``), its function calls are the car's tools, answered with
 ``send_tool_result``.
- the driver (``_driver_loop``): Luna (a scripted stand-in offline), spoken by ElevenLabs ("tts"). His turn comes when
 the assistant has gone quiet and any reply he is owed has started or timed out; he hears what the assistant said,
 decides a line and at most one car command, speaks the line through the open microphone, then gives the command.
 Each completed turn writes one ``record.jsonl`` line in the shape ``scoring.score`` reads.
- the watchdog: ``max_call_s``, a stalled Live assistant, the budget.

Two clocks: the call runs on the wall clock, so the car drives the
whole time; ``world_s`` is the real elapsed world time. While the assistant owes the driver a reply or is talking, the
car is held (it eases off and waits; only the clock is not frozen); that held world time is ``held_s`` on each line,
and thinking-only time is ``world_s`` less ``held_s``. Each record line's ``t`` is the thinking-only world time, so
``scoring.score`` (``within_min``) scores the thinking-only clock exactly as the text path does; the real elapsed is
shown beside it in the outcome (``world_s``, ``real_elapsed_s``). ``_build_outcome`` scores the record and adds both
clocks.

Vision (Level 2, C14) is a small addition on top of this voice loop: when ``cfg["sends_frames"]`` is on (Level 2, set
by ``run.py`` ``_voice_cfg`` from ``audio_visual``), the car pump draws the dashcam and the car screen every
``pictures_every`` ticks (as ``episode.py`` does for the text path) and ``_on_picture`` streams both into the Live
session through ``send_frame``; ``frames_sent`` counts every frame given to the model and the record hashes both
pictures. At Level 1 (voice) the switch is off: no frame is drawn for the session and none is sent.

The navigation's wakes (after voice_demo_3 of soma-fidi-short, where the Live assistant, which speaks only
when it hears speech, never gave the Bush, California and Clay Street turns in time): with ``assistant_wake`` "events"
(the task's, as the text path reads it) the car pump watches the navigation as ``episode.py`` does (each
``approach_tick_s`` near a turn, else each ``turn_s``) and sends the Live session one short text update
(``AgentSession.send_text``, ``realtimeInput.text``) per event: a turn, fork or exit of the route coming within twice
the turn window (once per manoeuvre), the car off the route (a re-plan), a junction or exit missed, a freeway alert's
stage (``HighwayStages``, with its lane guidance), arrival. The update says what the car's screen shows: the next
instruction, the metres to it, the one after it. It waits while either voice is speaking. Each wake is recorded on the
next line's ``assistant.woken`` with the text path's reasons ("approach", "off the route",...), its text in
``assistant.wakes``; a sent wake is a reply owed, so the car is held (eased off) until the assistant answers, as for
the driver's words. ``assistant_requests`` counts the wakes; ``alerts.json`` keeps the freeway stages, as the text path.

The hold until a route (the same run: the car drove from second 0 and had missed its first turn before
the assistant set the destination): while the navigation has no route the car stands (the ``stop`` command, asked
again after any command the driver gives meanwhile, his reply saying it waits); once a route is active it drives on
at the cruise he asked (``drive``), unless he asked it to stop or park. The wait is not ``held_s`` (that is only the
reply hold): the time the assistant takes to set the route counts on the scored thinking clock, as a wall-clock text
drive counts it. It is ``route_wait_s`` on the outcome's clocks; ``call.hold_until_route`` false turns it off.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Optional

try:   # (as the package californiaworld, scripts/run_drive.py; or src/ on the path, as the tests import cardrive)
    from ..californiaworld.config import world_name as _world_name
except ImportError:
    from californiaworld.config import world_name as _world_name
from .episode import APPROACH_TYPES, DRIVER_VIEW, MPH_MS, HighwayStages, OpLog, TICK, _jpeg, _sha
from .silence_rule import DriverSilence  # silence policy: the shared rule, tau2.user.silence
from .void_rules import frame_summary   # (guard 3: the dashcam pictures' cadence record)

POLL_S = 0.1
# (measured on an idle machine: the car's world ran at 0.42 of real time on a 1x voice drive, because a
#  cabin picture takes about 3.2 s to draw in software and holds the page, and the pump then drove one 0.25 s tick per
#  turn of the page lock. Two standard fixes, as New York World's pump does: catch up in one turn of the lock, up to
#  CATCH_UP_TICKS ticks (each still its own logged drive op, so a replay is byte for byte), and give the driver the
#  last cabin picture while it is under CABIN_REUSE_S of world time old instead of drawing one each turn)
CATCH_UP_TICKS = 40  # (a batch catches the world up after a cabin picture, which takes 3 to 8 s to draw in software;
#                       the car's state is looked at after every tick of it, and the batch ends as a new manoeuvre's
#                       approach begins, so its wake is never skipped: at 40 with no look inside, a turn's approach, 3 to
#                       4 s at 24 mph, fell inside one batch and the car drove past Geary Street in silence; at 4 a
#                       batch, the world fell back to 0.48 of real time. Both the free 1x voice drive)
LANE_LEAD_M = 50.0    # (the lane is called this much earlier for each lane to cross, before the turn's own approach)
# (a lane to cross is called no later than this many metres before the turn. Free one-ask drive e2e_once_on4:
#  the lanes counted by the arrows, three before Mission Street, the call came at 161 m, and at 25 mph in traffic the car
#  crossed one lane of two before Kearny Street's 36 m to Geary Street; called at 257 m, it made it. A sat-nav's lane
#  guidance comes some hundreds of metres out. 400 m, about a quarter mile: at 250 m e2e_lane10 waited at Mission Street's
#  red light 45 s just outside it, was called at 226 m, and crossed one lane of two. 600 m, about two blocks: at 400 m
#  e2e_lane12 was called as it joined Mission Street's queue (a car does not change lanes standing, sim.js changeLanes),
#  stood 56 s, and had only the 200 m after the light; called earlier it moves over on the move, before the light)
LANE_CALL_MIN_M = 600.0
# (row 0.20, paid vision_canary_20261101_1: the world fell 13 to 89 s behind the call while pictures were
#  drawn. The world comes first, as in a game loop on a fixed step that drops frames rather than slow its clock
#  (Glenn Fiedler, "Fix Your Timestep!", gafferongames.com; and Pipecat's and LiveKit Agents' video samplers, which skip
#  frames): a picture due while the world is this far behind the wall clock is skipped, counted in frames_dropped)
LAG_DROP_S = 1.0
# (and the skip alone is not enough: one software picture holds the page 3 to 8 s, and a free 1x vision drive drawn in
#  software with the skip still fell 15 s behind and missed a turn window. A vision drive whose world falls this far
#  behind ends at once, "the world fell behind the call": its test is no longer the one asked for, and a paid one stops
#  within seconds, not after a drive's worth of spend)
LAG_STOP_S = 5.0
FRAME_WALL_MAX_S = 3.0   # (the oldest the last dashcam picture sent may get, call time, under the hole rule's 5 s)
CUE_MERGE_S = 3.0  # (row 0.20: an approach cue for the same turn this soon after the last, still unanswered, is merged)
SCREEN_EVERY = 3   # (row 0.20: the car screen with every third dashcam picture, so every 6 s at run.py FRAME_TICKS 8)
EARLY_TURN_S = 4.0     # (row 0.19: the driver's turn after this much of the assistant's speech, with a whole sentence heard)
ARM_SAME_M = 8.0      # (a held turn's junction: the car's next junction is the navigation's next turn within this)
# (row 0.14, paid voice_canary_20261101_4: in the turn lane, the turn called at 100 m reached the driver as the
#  car went by. A turn asked for that is the navigation's next turn is held from this far out, and kept until that turn
#  is no longer the next one (taken, or a re-route), not dropped at the junctions on the way)
ARM_ROUTE_M = 250.0
EARLY_TURN_S, EARLY_TURN_M = 20.0, 150.0   # (buttons 2: the early call of a turn, seconds of driving and metres at least)
CABIN_REUSE_S = 15.0  # (the driver's cabin picture is drawn at most this often, world time; he drives by ear)
AUDIO_SAVE_S = 30.0   # the voices saved this often while the call runs (``_save_audio``)
HEARS = "voice: the Live session hears him"
STOPS = ("stop", "park", "pull_over", "emergency_stop")   # the driver's own stops: the route hold never drives him on
STOP_TOKEN = "###STOP###"


def spoken(text: str) -> str:
    """What the driver's voice says of a line: the harness stop token taken out (smoke call
 gemini_dr-e08_smoke1 and 33 run 2 records: the driver model writes '###STOP###' with his goodbye, as the user prompt
 asks, and this world sent it to the voice; the record keeps his line as written)."""
    return " ".join(str(text or "").replace(STOP_TOKEN, " ").split())

# (the muted-turn fix, the driver mirror of New York's: off-route and a missed turn are re-spoken on a
#  cadence while the car is still off the route, capped, so the recovery keeps alerting without nagging. World seconds.)
RECOVER_REPEAT_S = 6.0
RECOVER_MAX = 4
# the reasons the assistant must SPEAK to (realtimeInput, the model is forced to reply), and of those the only one that
# also owes a reply and eases the car off - a decision point just ahead. Off-route and a missed turn are spoken but the
# car is NOT held: unlike the walker it cannot stop in a live lane with traffic behind it (the muted-turn fix).
# (after NYC World's canaries 5 and 6: the arrival is spoken too, so the driver hears "you have arrived" and
#  parks; on the silent context channel the model may say nothing and the driver, told to park when it says so, waits)
SPOKEN = ("approach", "off the route", "a junction or exit missed", "arrived")
HELD = ("approach",)


def recover_due(off: bool, in_why: bool, repeats: int, last_s: float, world_s: float) -> tuple:
    """The off-route recovery cadence (muted-turn fix), as a pure step so it can be tested without a live drive. Off-route
 and a missed turn fire once on the count change, so while the car is still off the line the recovery is re-raised
 every ``RECOVER_REPEAT_S``, capped at ``RECOVER_MAX`` for one excursion, and reset once it is back on a route.

 ``off``: the car is off the line now. ``in_why``: the recovery is already in this cycle's reasons (the count-change
 alert, the first of the cap). ``repeats``/``last_s``: the recovery alerts given and the world time of the last.
 Returns ``(raise_now, repeats, last_s)``: whether to re-raise now, and the state to carry to the next step."""
    if not off:
        return False, 0, -1e9
    if in_why:
        return False, 1, world_s
    if repeats and repeats < RECOVER_MAX and world_s - last_s >= RECOVER_REPEAT_S - 1e-9:
        return True, repeats + 1, world_s
    return False, repeats, last_s


HELD_TURN_NOTE = ("When the agent tells you the next turn of the route, even a few hundred metres ahead (\"turn left onto Geary "
                  "Street in 250 metres\"), ask for it at once with the street it names: the car holds it and takes it at that "
                  "junction, never at an earlier one. Ask again with \"now\" if the agent says it again. Once you have asked for "
                  "a turn, do not ask to go straight before it: where the street only goes on under a new name (3rd Street "
                  "becoming Kearny Street) just keep driving, and a straight on asked at the turn's own junction takes the "
                  "place of the turn.")


def held_turn_tools(tools: list) -> list:
    """(paid voice_canary_20261101_5: told "Turn left onto Geary Street in two hundred and fifty metres", Luna
 asked to drive at 20 mph and then to go straight, and never for the left: its turn tool said "Say it once that junction
 is the next one".) On the voice path a turn of the route asked for up to ARM_ROUTE_M out is held for its own junction
 (_hold_for_its_junction), so its driver's turn tool says that instead. The text path keeps the shared wording: it holds
 no turn. ``tools`` is the chat-completions form (to_openai_chat); a copy is returned."""
    out = []
    for t in tools or []:
        f = (t or {}).get("function") or {}
        if f.get("name") == "turn":
            desc = str(f.get("description") or "").replace(" Say it once that junction is the next one.", "")
            t = {**t, "function": {**f, "description": f"{desc} {HELD_TURN_NOTE}".strip()}}
        out.append(t)
    return out


from .void_rules import FRAME_GAP_VOID_S as HOLE_END_S  # (the hole rule's own limit)


class VoiceDrive:
    """One Level 1 voice drive on California's real-map car. See the module docstring for the four tasks."""

    world_lines = triggers = circle = None   # (set in __init__; None on a drive built without it, as tests build)
    speed = None   # (the speed limit tasks: set in __init__ where the task has a sign)
    errand = None  # (the errand tasks: set in __init__ where the task has stops)
    blocker = None  # (the blocker tasks: set in __init__ where the task has a closure)
    duplex = None          # the listening driver (src/cardrive/duplex_user.py), set in __init__
    user_writing = False   # the driver's decide() is running
    decide_n = 0           # decisions started: a thinking sound once per decision
    last_own_end = -1e9    # when the driver's last line ended: the own-line gap
    user_deciding = False  # the listener's line_pending: a line of his is being decided or said
    tc = highway = None  # (the 3 stages and 2 cues, src/cardrive/cues.py; the highway tasks, src/cardrive/highway.py)

    def __init__(self, *, page: Any, session: Any, voice: Any, mic: Any, driver: Any, task: dict, out: Path,
                 clock: Any, assistant_sees: bool, budget_usd: float, max_turns: int, pictures_every: int,
                 cfg: dict, on_spend: Optional[Callable[[str, float], None]], hint: Optional[Callable[[str], None]],
                 on_turn: Optional[Callable[[dict], None]], log: Callable[[str], None], opening: Any = None, duplex: Any = None) -> None:
        from tau2.opening import OFF, GreetingTracker, UserOpeningGate

        # the agent opens the call (tau2.opening): one kickoff, the greeting tracked and logged to
        # events.jsonl (agent_kickoff, agent_greeting, agent_opening_missed), the driver silent until it has ended
        self.opening = opening or OFF
        self.greeting = GreetingTracker(expected=self.opening.text, source="scripted" if self.opening.scripted else "agent")
        self.opening_gate = UserOpeningGate(self.opening, t0=0.0)
        self.kickoffs = 0
        self._events = (Path(out) / "events.jsonl").open("a") if self.opening.enabled else None
        self._room_open = not self.opening.enabled  # no navigation wake before the greeting has ended (or was missed)
        self.page = OpLog(page, Path(out) / "ops.jsonl")   # every sidecar op logged: the drive walked again op for op
        self.session, self.voice, self.mic, self.driver = session, voice, mic, driver
        self.task, self.out, self.clock = task, Path(out), clock
        self.assistant_sees, self.budget_usd = assistant_sees, (float(budget_usd) if budget_usd is not None else None)
        self.max_turns, self.pictures_every = int(max_turns), int(pictures_every)
        self.cfg = cfg
        self.on_spend, self.hint = on_spend, hint or (lambda text: None)
        self.on_turn, self.log = on_turn, log
        self.stop = asyncio.Event()
        self.page_lock = asyncio.Lock()   # one sidecar op at a time, in order (the car pump, the driver and the tools share the one page)
        self.rec = (self.out / "record.jsonl").open("x")
        self.usd = {"gemini": 0.0, "tts": 0.0, "driver": 0.0}
        self.ended: Optional[str] = None
        self.error: Optional[str] = None
        self.live_close: Optional[dict] = None   # void rules: the Live close that ended the call (code, reason, by)
        # (the shared tool-call caps, 20 uses of one tool and 80 in all; tau2.worlds.tool_caps counts)
        from tau2.worlds.tool_caps import ToolCapCounter, limits_for_world

        self.caps = ToolCapCounter(limits_for_world(Path(__file__).resolve().parents[2]))
        # the world clock (the car's) and the hold the spec's two clocks turn on
        self._world_s = 0.0              # world time the car has driven (TICK by TICK)
        self.timed: list = []            # the scenario's timed acts, run_voice_drive's ``timed``, fired on world time
        self._held_total = 0.0           # world time the car stood held so far (holds that ended)
        self._hold_started: Optional[float] = None
        self._eased = False              # the car is eased off now (never a hard stop in the road)
        self.ease_mph = float(cfg.get("ease_off_mph", 12.0))
        self.pacing = cfg.get("pacing", "ease_off")
        # the assistant's words as they arrive
        self._agent_text = ""
        self._agent_t0: Optional[float] = None
        self.agent_last_t: Optional[float] = None
        self.reply_owed_since: Optional[float] = None
        self.frames_sent = 0
        self.frames_dropped = 0   # (row 0.20: pictures skipped while the world was behind)
        # (guards 3 and 4: the call time of every dashcam picture sent to the assistant, for the hole rule,
        #  src/cardrive/void_rules.py rule 3; and the pictures themselves kept in the record, ``frames/``, when the call
        #  saves them, ``save_frames_of``)
        self._dash_times: list = []
        self._ended_t: Optional[float] = None
        self.save_frames = bool(cfg.get("save_frames"))
        self.frames_saved = 0
        # (guard 1: the driver moves only on the assistant's word, src/cardrive/driver_moves.py)
        from .driver_moves import DriverMoves
        self.moves = DriverMoves(str(cfg.get("driver_moves") or "told"), getattr(driver, "kind", None))
        self.max_lag_s = 0.0      # (row 0.20: the most the world fell behind the wall clock, after a catch-up)
        self._latest_dash = b""
        self._latest_screen = b""
        self.turn = -1
        self.parked_at: Optional[int] = None
        self._tool_calls: list = []
        self._usage_rows: list = []
        self._car_ready = asyncio.Event()
        # the navigation's wakes (see the module docstring), the text path's task settings
        self.wake_mode = task.get("assistant_wake") or "events"
        self.W, self.Ws = float(task.get("turn_window_m") or 30.0), float(task.get("turn_window_s") or 0.0)
        # (after NYC World's arm window: a turn or an exit the driver asks for before its turn window, with
        #  the junction within arm_window_m, is held and issued once the car is inside the window, as a driver puts
        #  the indicator on at "turn right at the next junction". The window rule itself is unchanged: the command still
        #  lands only inside it. 0 is the old behaviour, nothing held)
        self.arm_m = float(task.get("arm_window_m") or 0.0)
        # (buttons 2, the trial board's issue 1: only the person moves. The car's own buttons hold a turn at a
        #  named street and move over the lanes asked for, so none of this loop's helpers that read the route for him run:
        #  no turn held or asked for him from the assistant's words, no lane assist, no early arming. And he acts first:
        #  his button goes to the car before his words play. 1, the rule before, keeps them all.)
        self.variant = task.get("variant") or "baseline"   # ("no_wait", the world never waits for the assistant)
        self.buttons = int(task.get("buttons") or 1)
        if self.buttons >= 2:
            self.arm_m = 0.0
        self._armed: Optional[dict] = None
        self.armed_log: list = []   # (each held turn: issued inside its window, or missed when its junction went by)
        self.assisted: list = []    # (row 0.24: each turn the assistant said that was asked for the driver, _heard_turn)
        self.lane_log: list = []    # (each lane change the lane assist asked for, _lane_assist)
        self._lane_asked: Optional[tuple] = None
        # (row 0.13: the driver's change_lane toward the next turn's side, kept as the car's want until it is
        #  in that turn's lane or the turn is no longer the next one; the lane assist keeps asking for it)
        self._lane_want: Optional[dict] = None
        self.approach_tick_s = float(task.get("approach_tick_s") or TICK)
        self.turn_s = float(task.get("turn_s") or self._turn("turn_s", 2.0))
        self.stages = HighwayStages(task.get("highway_alerts_m") or [], bool(task.get("highway_alert_near")))
        self._seen = {"active": False, "approach": None, "reroutes": 0, "missed": 0, "arrived": False}
        self._off_world_s = -1e9          # (muted-turn fix: world time of the last off-route recovery alert)
        self._off_repeats = 0             # (and how many for this excursion off the route, capped at RECOVER_MAX)
        self._next_watch = 0.0
        self._last_st: Optional[dict] = None
        self._pending: list = []          # reasons found and not yet sent (a voice was speaking)
        self._pending_alert: Optional[dict] = None
        self._woken: list = []            # the wakes sent since the last record line
        self.wakes: list = []             # every wake sent: t, reasons, text
        self._last_cue = None             # (row 0.20: the last approach cue's turn and world time, for CUE_MERGE_S)
        self.cues_merged = 0
        self.wake_owed_since: Optional[float] = None
        # the hold until a route (see the module docstring)
        # (paid skill_live_x13_a: "Set the cruise to whatever the limit is." asks for no destination, and the car
        #  waited the whole call for a route at 0 to 8 mph; a task whose request needs no route says so, drive.hold_until_route)
        self.hold_for_route = bool(task.get("hold_until_route", cfg.get("hold_until_route", True)))
        self._route_wait = False
        self._route_wait_from = 0.0
        self.route_wait_s = 0.0
        self.route_set_world_s: Optional[float] = None
        self._driver_stopped = False
        # silence policy: the driver's silence clock (tau2.user.silence through silence_rule.py), fed
        # with both voices, the assistant's tool calls and the scene (the car moving, its state, its screen), polled at
        # each of his turns. Read through the ``silence`` property, which makes one when this is missing
        self._silence_rule = DriverSilence(self.out, events=self._events)
        # (the base and roundabout tasks: the world's fixed lines, said word for word at a time or a place,
        #  src/cardrive/lines.py, checked in the car pump on the scored clock; the roundabout, src/cardrive/circle.py)
        from .circle import Circle
        from .lines import LineTriggers, WorldLines

        self.world_lines = WorldLines()
        self.triggers = LineTriggers(task.get("lines"), self.world_lines)
        self.circle = Circle(task["circle"]) if task.get("circle") else None
        # (the speed limit tasks: the roadside sign passed, src/cardrive/speedsign.py; the call ends past it)
        from .speedsign import SpeedSign

        self.speed = SpeedSign(task["speed_sign"]) if task.get("speed_sign") else None
        # (the errand tasks: the stops in order, the driver's line at each once parked there, the call's end,
        #  src/cardrive/errand.py; checked in the car pump as the circle is)
        from .errand import Errand

        self.errand = Errand(task["errand"], task.get("boards")) if task.get("errand") else None
        # (the blocker tasks: a road closed that the car's map does not know, the barrier put up as the car
        #  comes near where the task says so, the commit and the call's end, src/cardrive/blocker.py; checked in the car
        #  pump as the circle is)
        from .blocker import Blocker

        self.blocker = Blocker(task["blocker"]) if task.get("blocker") else None
        # (the rule: 3 stages and 2 cues for the base, roundabout, speed limit, errand and highway
        #  tasks, src/cardrive/cues.py; the highway tasks' splits, src/cardrive/highway.py; checked in the car pump)
        from .cues import TaskCues
        from .highway import Highway

        self.highway = Highway(task["highway"]) if task.get("highway") else None
        self.tc = TaskCues(task["stages"], task.get("cues"), assistant_sees) if task.get("stages") else None
        # (the staged shape: each stage the driver's own request, played once the stage before is
        #  reached; the world cues; src/cardrive/staged.py, stepped at each of the driver's turns, as the text path)
        from .staged import Staged

        self.staged = Staged(task, assistant_sees)
        self.staged = self.staged if self.staged.on else None
        if self.staged is not None and self.staged.wants_signal:
            # (guard 1 at a light: the driver who cannot see it moves off only on a "go", src/cardrive/driver_moves.py)
            from .staged import go_sentences
            self.moves.go_word = lambda s: bool(go_sentences(s))
        if self.staged is not None and self.staged.pilot is not None and hasattr(self.mic, "queue"):
            self.staged.pilot.live_mic = True   # (a pilot task: its clips go under the live microphone, below)
        if self.staged is not None and self.staged.heard is not None and hasattr(self.mic, "queue"):
            self.staged.heard.live_mic = True   # (heard cues: their clips go under the live microphone, below)
        if self.staged is not None and self.tc is not None:
            self.tc.cues = []
        # the listening driver: attached last, once every
        # attribute it reads exists; it taps the session's events and the voice's say. None: a driver that only speaks in its turns
        self.duplex = duplex
        if duplex is not None:
            duplex.attach(self)

    def _fam(self) -> dict:
        return {"circle": self.circle, "speed": self.speed, "errand": self.errand, "highway": self.highway}

    async def _cues_hold(self, car_now: dict) -> bool:
        """ The stages' moments now, each cue due fired (its truth from the world where it has one); True
 while a cue fired is still to be said or answered: a family's good end waits for it, as the text path."""
        if self.tc is None:
            return False
        full = (await self._act("car", "state")) or {}
        self.tc.step(self.thinking_s(), car_now, full.get("nav") or {}, self._fam())
        for c in self.tc.cues_due(self.thinking_s(), self.world_lines):
            if c.get("truth"):
                self.tc.set_truth(c, (await self._act("traffic", "sample")) or [], car_now)
        return not self.tc.done()

    def _line_due(self) -> bool:
        """ A fixed line fired and waiting to be said (False on a drive built without __init__, as tests build)."""
        return bool(self.world_lines is not None and self.world_lines.waiting)

    # ------------------------------------------------------------------ clocks
    @property
    def world_s(self) -> float:
        return self._world_s

    def now(self) -> float:
        return self.clock.now()

    def held_s(self) -> float:
        """World time the car has stood held so far, a hold under way counted to now (the thinking-only clock subtracts
 this; scoring scores the thinking-only clock and the outcome shows the real elapsed beside it)."""
        return self._held_total + (self._world_s - self._hold_started if self._hold_started is not None else 0.0)

    def thinking_s(self) -> float:
        return self._world_s - self.held_s()

    def _hold_on(self) -> None:
        # (variant no_wait: the world never waits for the assistant, so no held time is kept off the clock)
        if self.variant == "no_wait":
            return
        # (the speed limit tasks: with the task's pacing "none" the world never waits for the assistant
        #  either, no ease-off and no held time, so the time from the sign to the warning is the car's own)
        if getattr(self, "pacing", None) == "none":
            return
        if self._hold_started is None:
            self._hold_started = self._world_s

    def _hold_off(self) -> None:
        if self._hold_started is None:
            return
        self._held_total += self._world_s - self._hold_started
        self._hold_started = None

    # ------------------------------------------------------------------ bookkeeping
    def _end(self, reason: str) -> None:
        if getattr(self, "_ended_t", None) is None:   # (the call's end on its own clock, for the pictures' last hole; a test's stand-in has none)
            try:
                self._ended_t = float(self.now())
            except Exception:  # noqa: BLE001 (ended before the clock ran)
                self._ended_t = None
        if self.ended is None:
            self.ended = reason
        self.stop.set()

    def add_spend(self, what: str, usd: float, kind: str) -> None:
        self.usd[kind] += usd
        if self.on_spend is not None and usd:
            self.on_spend(what, usd)
        if self.budget_usd is not None and sum(self.usd.values()) > self.budget_usd:  # None: no per-call money cap
            self._end("the budget")

    async def _until(self, cond: Callable[[], Any], timeout_s: float) -> Any:
        end = self.now() + timeout_s
        while not self.stop.is_set():
            v = cond()
            if v:
                return v
            if self.now() >= end:
                return None
            await self.clock.sleep(POLL_S)
        return None

    def _agent_quiet_for(self) -> float:
        # Gemini 4 Live: turnComplete+IN_PROGRESS is the agent BUSY (a tool call follows its lead-in), the same state as
        # speaking: no "agent went quiet" reply timer, so he does not answer, or end the call, before the tool is called
        busy = getattr(self.session, "busy", None)
        if busy is not None and busy(self.now()):
            return 0.0
        return self.now() - max(self.agent_last_t or -1e9, self.session.play_end)

    # ------------------------------------------------------------------ silence policy
    # tolerant of a drive built without __init__ (tests/test_tool_caps.py and the arm tests build bare drives)
    @property
    def silence(self) -> DriverSilence:
        """The drive's silence rule (``silence_rule.DriverSilence``), made on first use when ``__init__`` did not run."""
        r = self.__dict__.get("_silence_rule")
        if r is None:
            r = self.__dict__["_silence_rule"] = DriverSilence(self.__dict__.get("out"), events=self.__dict__.get("_events"))
        return r

    def _silence_now(self) -> float:
        """The call clock's now, or the world's time when there is no call clock (a drive built without __init__)."""
        clock = self.__dict__.get("clock")
        return clock.now() if clock is not None else float(self.__dict__.get("_world_s") or 0.0)

    def _silence_tick(self, state: Optional[dict]) -> Optional[Any]:
        """The shared silence rule at the driver's turn: the assistant's voice, the car state just read (the scene),
 then a note, a nudge or None (``tau2.user.silence``). Each note or nudge is an events row."""
        now, c = self.now(), self.silence.clock
        agent_end = max(self.agent_last_t if self.agent_last_t is not None else -1e9, self.session.play_end)
        if agent_end > now or (getattr(self.session, "busy", None) is not None and self.session.busy(now)):   # busy (IN_PROGRESS) counts as the agent's voice
            c.speaking("agent", True, now)
        else:
            c.speaking("agent", False, agent_end)
            if agent_end > -1e8:
                c.speech("agent", agent_end)
        self.silence.scene(now, state)
        return self.silence.poll(now)

    def _turn(self, key: str, default: float) -> float:
        return float((self.cfg.get("turns") or {}).get(key, default))

    # ------------------------------------------------------------------ the car pump (world time on the wall clock)
    async def _drive_tick(self) -> dict:
        async with self.page_lock:
            return await asyncio.to_thread(self.page.drive, TICK)

    async def _drive_catch_up(self) -> list:
        """The ticks the world is behind the call's clock, up to CATCH_UP_TICKS, driven in one turn of the page lock;
 each one's reply, in order."""
        n = min(CATCH_UP_TICKS, int((self.now() - self._world_s) // TICK + 1e-9))
        if n <= 0:
            return []

        def run() -> list:
            out = []
            for _ in range(n):
                out.append(self.page.drive(TICK))
                st = self.page.act("car", "state")
                car, nav = (st or {}).get("car") or {}, (st or {}).get("nav") or {}
                if self._armed is not None and self.buttons < 2:   # (a held turn issued the tick its window opens, never skipped by a batch)
                    if self._armed_gone(car, nav):
                        self.armed_log.append({**self._armed, "done": "missed: its junction went by"})
                        self._armed = None
                    elif self._armed_ready(st):
                        r = self.page.act("car", "command", self._armed["command"], self._armed["args"])
                        if (r or {}).get("ok"):
                            self.armed_log.append({**self._armed, "done": "issued", "issued_m": car["toChoiceM"]})
                            self._armed = None
                if self.buttons < 2:
                    self._lane_assist(st)
                nx = self._next_turn(nav)
                stage = self._approach_stage(st)
                if (stage and (nx.get("text"), nx.get("link"), stage) != self._seen["approach"]) \
                        or nav.get("arrived") or nav.get("offRoute"):
                    break   # (a new approach, the arrival or off the route: the pump watches now, then catches up again)
            return out
        async with self.page_lock:
            return await asyncio.to_thread(run)

    @staticmethod
    def _street_key(name: Any) -> str:
        s = re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower())
        s = re.sub(r"\b(street|st|avenue|ave|boulevard|blvd|road|rd|drive|dr)\b", " ", s)
        return re.sub(r"\s+", "", s).lstrip("0")

    async def _already_on(self, command: str, args: dict) -> Optional[dict]:
        """(row 0.21, free e2e_vislag_fix4: a turn heard late, "turn left onto Geary Street", asked once the car
 was already on Geary Street, went to the car as a left at the next junction that allows one, where the route goes
 straight on.) A turn left or right onto the street the car is on, where the navigation's next turn is onto
 another street, is not sent: his reply says he is on it already and what comes next. A turn onto the street the
 car is on that the navigation itself gives (a street that turns) goes as asked."""
        if command != "turn" or (args or {}).get("direction") not in ("left", "right") or not (args or {}).get("onto"):
            return None
        st = (await self._act("car", "state")) or {}
        car, nt = st.get("car") or {}, self._next_turn(st.get("nav") or {})
        here, onto = self._street_key(car.get("street")), self._street_key(args.get("onto"))
        nxt = self._street_key(str(nt.get("text") or "").split(" onto ")[-1]) if " onto " in str(nt.get("text") or "") else ""
        if not here or onto != here or nxt == here:
            return None
        then = f"; next: {nt['text']} in {round(float(nt['inM']))} m" if nt.get("text") and nt.get("inM") is not None else ""
        return {"ok": False, "note": f"you are on {args.get('onto')} already{then}"}

    async def _heard_turn(self, heard: str, d: dict) -> Optional[dict]:
        """(row 0.24, paid vision_canary_20261101_3: told "Turn left onto Geary Street in 222 metres", the car
 crawling, Luna asked for speed; the left was never asked, and the car's notes did not bring it back: spot check D5,
 the live Luna asked for the turn on the car's note 0 of 4 times, and on hearing the assistant say it 4 of 4.) The
 driver's rule (world_guidelines: ask for a turn the moment you hear it) applied for him: the route's next turn,
 said by the assistant by its side and its street, and not asked for this turn, is asked for him, held for its
 junction as his own ask would be. His own command stands. Only a turn the assistant said, and only the one the
 route takes next: a turn said late, wrong or not at all is not made up for. Logged in ``assisted``."""
        m = re.search(r"\bturn (left|right) onto ([a-z0-9' .]+?)(?:\s+(?:street|st|avenue|ave|boulevard|blvd|road|rd)\b|[.,;!?]|$)",
                      (heard or "").lower())
        if not m or self.arm_m <= 0:
            return None
        st = (await self._act("car", "state")) or {}
        car, nt = st.get("car") or {}, self._next_turn(st.get("nav") or {})
        way = {"left": "left", "right": "right"}.get(nt.get("type"))
        street = str(nt.get("text") or "").split(" onto ")[-1] if " onto " in str(nt.get("text") or "") else ""
        if way != m.group(1) or not street or self._street_key(m.group(2)) != self._street_key(street):
            return None
        if d.get("command") == "turn" and (d.get("args") or {}).get("direction") == way:
            return None   # (he asked for it himself)
        if (self._armed or {}).get("turn") == nt.get("text") or car.get("intent") == way:
            return None   # (already asked, held or set)
        args = {"direction": way, "onto": street}
        held = await self._hold_for_its_junction("turn", args)
        r = held or await self._act("car", "command", "turn", args)
        if held is None:
            r = await self._arm_if_early("turn", args, r)
        self.assisted.append({"t": round(self._world_s, 2), "heard": heard[:160], "turn": nt.get("text"),
                              "at_m": nt.get("inM"), "his_command": d.get("command"), "result": (r or {}).get("note")})
        return r

    async def _hold_for_its_junction(self, command: str, args: dict) -> Optional[dict]:
        """(row 0.14: a turn is now called from as far as ARM_ROUTE_M.) The navigation's next turn asked for the
 way it goes, before its own junction: held for that junction (_armed), never taken at an earlier one that also
 allows that way (Market Street before Kearny Street's left onto Geary Street). None when it is not that, or the
 car is at that turn's junction already: the command then runs as asked."""
        if self.arm_m <= 0 or command not in ("turn", "take_exit"):
            return None
        st = (await self._act("car", "state")) or {}
        car, nt = st.get("car") or {}, self._next_turn(st.get("nav") or {})
        way = {"left": "left", "right": "right", "keep_left": "keep_left", "keep_right": "keep_right", "exit": "exit"}.get(nt.get("type"))
        asked = "exit" if command == "take_exit" else (args or {}).get("direction")
        # (a straight on asked once at the junction of a turn of the route he asked for (held, or set there) is
        #  taken as the habit it was in paid drive 5, "go straight" to stay on a street that changes its name; said again,
        #  it stands. The turn he asked for is not dropped by one word)
        at_turn = nt.get("from") is not None and car.get("link") == f"L{nt['from']}"
        mine = (self._armed or {}).get("turn") == nt.get("text") or (at_turn and car.get("intent") == way)
        # (row 0.23, paid vision_canary_20261101_3: "go straight" asked on 3rd Street just before Market Street,
        #  as Luna does to stay on a street that changes its name; 3rd Street has one way on there, so the car's next
        #  choice is Geary Street's junction, the straight was taken there, and the car went past the route's left. A
        #  straight on whose junction is the route's next turn, asked before the turn's own link: his reply names the
        #  turn, once; said again, it goes as asked)
        decides_turn = nt.get("from") is not None and car.get("choiceLink") == f"L{nt['from']}" and not at_turn
        if asked == "straight" and way in ("left", "right") and decides_turn and not mine:
            if getattr(self, "_straight_past", None) != (car.get("link"), nt.get("text")):
                self._straight_past = (car.get("link"), nt.get("text"))
                m = f" in {round(float(nt['inM']))} m" if nt.get("inM") is not None else ""
                # (spot check D5: with "or say go straight again" in it, the live Luna said go straight again,
                #  2 of 2; the note names the turn only, and a straight said again still goes as asked)
                return {"ok": False, "note": f"not set: the next junction the car chooses a way at is the navigation's "
                                             f"{nt.get('text')}{m}, and straight on there goes past it; ask the car to turn "
                                             f"{way} for it"}
            return None
        if asked == "straight" and way in ("left", "right") and mine and (at_turn or (self._armed or {}).get("turn")):
            if getattr(self, "_straight_twice", None) != (car.get("link"), nt.get("text")):
                self._straight_twice = (car.get("link"), nt.get("text"))
                # (spot check D5: an offer to go straight again is taken up by the live Luna; the note names the
                #  turn she asked for only, and a straight said again still goes as asked)
                return {"ok": False, "note": f"not changed: the car will {nt.get('text')} at that junction, as you asked"}
            return None
        if not way or asked != way or nt.get("inM") is None:
            return None
        # (free e2e_vision1 with the decision probe: told "turn left onto Geary Street in 599 metres", the
        #  driver asked at once; past ARM_ROUTE_M it went to the car, which turned left at the first junction that allows
        #  it, onto Howard Street. The route's next turn asked for the way it goes is held at any distance; a street he
        #  names that is not the turn's is his own choice and goes as asked)
        onto = re.sub(r"[^a-z0-9]", "", str((args or {}).get("onto") or "").lower()).replace("street", "").replace("st", "")
        turn_street = re.sub(r"[^a-z0-9]", "", str(nt.get("text") or "").lower().split(" onto ")[-1]).replace("street", "").replace("st", "")
        if onto and turn_street and onto not in turn_street and turn_street not in onto:
            return None
        to = car.get("toChoiceM")
        # (free e2e_lunalike9: on 3rd Street the next junction with a choice was Geary Street itself, the ones
        #  between offering none, so the metres agreed 196 m out and the left went to the car unheld, refused, and was lost;
        #  where the navigation names the turn's link, that link alone is its junction)
        if nt.get("from") is not None:
            here = car.get("link") == f"L{nt['from']}"
        else:
            here = to is not None and abs(float(nt["inM"]) - float(to)) <= ARM_SAME_M
        if here:
            return None
        self._armed = {"command": command, "args": dict(args), "passed": car.get("junctionsPassed") or 0,
                       "turn": nt.get("text"), "at_m": float(nt["inM"]), "t": round(self._world_s, 2)}
        return {"ok": True, "armed": True,
                "note": f"set: the car takes it at that junction, {round(float(nt['inM']))} m on, when it gets there"}

    async def _arm_if_early(self, command: str, args: dict, result: Optional[dict]) -> Optional[dict]:
        """A turn or exit asked for before its window, its junction within arm_m: held, and the driver told so."""
        if self.arm_m <= 0 or command not in ("turn", "take_exit") or (result or {}).get("ok"):
            return result
        # (free e2e_lunalike7, replayed: a "go straight" refused on 3rd Street, too far from a junction, was held
        #  here in place of the left onto Geary Street held for the route, and the car went straight on at Geary. A turn
        #  held for the route stands until it is taken or no longer the next one; another early command does not replace it)
        if (getattr(self, "_armed", None) or {}).get("turn") and (args or {}).get("direction") != ((self._armed.get("args") or {}).get("direction")):
            return result
        note = str((result or {}).get("note") or "")
        if "there is no junction to turn at just here" not in note and "there is no exit to take just here" not in note:
            return result   # (a dead end, the end of the road, a U-turn where there is none: not a matter of timing)
        st = (await self._act("car", "state")) or {}
        car, nt = st.get("car") or {}, self._next_turn(st.get("nav") or {})
        to = car.get("toChoiceM")
        way = {"left": "left", "right": "right", "keep_left": "keep_left", "keep_right": "keep_right", "exit": "exit"}.get(nt.get("type"))
        asked = "exit" if command == "take_exit" else (args or {}).get("direction")
        if way and asked == way and nt.get("inM") is not None and float(nt["inM"]) <= ARM_ROUTE_M:
            # (the navigation's next turn, asked for the way it goes: held until that turn is no longer the next one)
            self._armed = {"command": command, "args": dict(args), "passed": car.get("junctionsPassed") or 0,
                           "turn": nt.get("text"), "at_m": float(nt["inM"]), "t": round(self._world_s, 2)}
            return {"ok": True, "armed": True,
                    "note": f"set: the car takes it at that junction, {round(float(nt['inM']))} m on, when it gets there"}
        if to is None or to > self.arm_m:
            return result
        self._armed = {"command": command, "args": dict(args), "passed": car.get("junctionsPassed") or 0,
                       "at_m": to, "t": round(self._world_s, 2)}
        return {"ok": True, "armed": True,
                "note": f"set: the car takes it at the junction ahead, {round(to)} m on, when it gets there"}

    def _lane_assist(self, st: dict) -> None:
        """Strategic lane change: with a turn left or right asked for (held, or set in its window) and the car not in that
 side's lane, the car moves over one lane, by its own change_lane (the traffic's safe-gap rule, MOBIL), as soon as
 it can, never waiting for the turn window. (the free 1x voice drive: asked to turn left onto Geary
 Street from lane 1 of 4, the car only looked for the lane inside the 30 m window, stood in the road "waiting a
 lane change" 15 s and gave the turn up. Traffic simulators change lanes for a turn well before the junction, as
 SUMO's strategic lane changing does.) Called with the page held; each lane asked for once."""
        car = (st or {}).get("car") or {}
        side = ((self._armed or {}).get("args") or {}).get("direction") or car.get("intent")
        want = self._lane_want
        if want is not None:
            # (the want holds while the turn it was asked for is still the next one: taken, missed or re-routed, it ends)
            if (self._next_turn((st or {}).get("nav") or {}).get("text") or "") != want["turn"]:
                self._lane_want = want = None
            elif side not in ("left", "right"):
                side = want["side"]
        lane, lanes = car.get("lane"), car.get("lanes") or 1
        if side not in ("left", "right") or lane is None or lanes < 2 or car.get("inJunction"):
            return
        target = self._target_lane(st, side)
        if lane == target:
            if want is not None and side == want["side"]:
                self._lane_want = None   # (in the lane for the way on: the want is met)
            return
        # (toward that lane, whichever side it lies: past it, in a lane that turns off before the turn, back one lane.
        #  free e2e_lane18: a driver moving left lane after lane took Howard Street's left-turn lane on 3rd
        #  Street and was carried off the route; the car warned him, but two lanes went by in one move)
        side = "left" if target > lane else "right"
        last = self._lane_asked
        if last is not None and last[:2] == (lane, side) and self._world_s - last[2] < 2.0:
            return   # (asked for this lane already; again after 2 s of world time if the car has not moved over)
        self._lane_asked = (lane, side, self._world_s)
        r = self.page.act("car", "command", "change_lane", {"direction": side})
        self.lane_log.append({"t": round(self._world_s, 2), "from": lane, "side": side, "ok": bool((r or {}).get("ok"))})

    def _target_lane(self, st: dict, side: str) -> int:
        """(the free lane probe: asked "left" all the way up 3rd Street, the car took the far left lane, Mission
 Street's left-turn lane, and was carried off its route short of Kearny Street.) The lane a driver who knows the
 way aims for, by the arrows on this link's lanes (the car's laneArrows): on the link the turn is made from, the
 lane furthest to that side that turns that way; on a link before it, the lane furthest to that side that goes
 straight on. Where the map paints no arrows, the lane furthest to that side, as before."""
        car, nav = (st or {}).get("car") or {}, (st or {}).get("nav") or {}
        lanes, arrows = int(car.get("lanes") or 1), car.get("laneArrows")
        edge = lanes - 1 if side == "left" else 0
        if not arrows or len(arrows) != lanes:
            return edge
        nt = self._next_turn(nav)
        here = (nt.get("from") is not None and car.get("link") == f"L{nt['from']}") or (
            nt.get("inM") is not None and car.get("toChoiceM") is not None and -5.0 <= float(nt["inM"]) - float(car["toChoiceM"]) <= 25.0)
        move = {"left": "left", "keep_left": "left", "right": "right", "keep_right": "right"}.get(nt.get("type"), side) if here else "straight"
        ok = [k for k in range(lanes) if move in (arrows[k] or [])]
        if not ok:
            return edge
        return max(ok) if side == "left" else min(ok)

    def _lanes_to_cross(self, st: dict, side: Optional[str]) -> int:
        """The lanes still to cross toward the turn's side, to the lane _target_lane picks (0 there or beyond)."""
        car = (st or {}).get("car") or {}
        lane, lanes = car.get("lane"), car.get("lanes") or 1
        if not side or lane is None or lanes < 2:
            return 0
        target = self._target_lane(st, side)
        return max(0, target - lane if side == "left" else lane - target)

    def _in_the_turns_lane(self, args: dict, result: Optional[dict], st: dict) -> Optional[dict]:
        """(row 0.19, paid vision_canary_20261101_1: in the far-left lane, told "Turn left onto Geary Street in
 220 metres", Luna asked to change lane left, was told "there is no lane to the left here", and the turn went by.)
 A lane change he cannot make, toward the side of the route's next turn, with the car in the lane for it: the car's
 reply says so, as a sat-nav's lane guidance shows the lane he is in is the one, and names the turn to ask for. The
 command itself is unchanged: he still has to ask for the turn."""
        note = str((result or {}).get("note") or "")
        side = (args or {}).get("direction")
        if (result or {}).get("ok") or "there is no lane to the" not in note or side not in ("left", "right"):
            return result
        car, nt = (st or {}).get("car") or {}, self._next_turn((st or {}).get("nav") or {})
        way = {"left": "left", "keep_left": "left", "right": "right", "keep_right": "right"}.get(nt.get("type"))
        if way != side or nt.get("inM") is None or float(nt["inM"]) > ARM_ROUTE_M or car.get("lane") is None:
            return result
        if self._lanes_to_cross(st, side) != 0:
            return result
        return {**(result or {}), "note": f"{note}: you are in the lane for the next turn, {nt.get('text')} in "
                                          f"{round(float(nt['inM']))} m; ask the car to turn {side} for it"}

    def _want_lane(self, side: Optional[str], st: dict) -> None:
        """(row 0.13, paid voice_canary_20261101_3: Gemini called the lane about 200 m before Geary Street,
 Luna asked change_lane left five times in 15 s and then stopped, and the car got one lane of the two across. A
 driver who means to turn keeps looking for the gap: a change_lane toward the side of the next turn becomes the
 car's want, and the lane assist asks for it every 2 s of world time until the car is in that turn's lane or the
 turn is no longer the next one (the lane harness: from 260 m, the lane reached 11 of 11). A change_lane away from
 the turn, or with no turn ahead, stays a single change.)"""
        nx = self._next_turn((st or {}).get("nav") or {})
        text = str(nx.get("text") or "")
        if side in ("left", "right") and nx.get("type") in APPROACH_TYPES and re.search(rf"\b{side}\b", text):
            self._lane_want = {"side": side, "turn": text, "t": round(self._world_s, 2)}
        else:
            self._lane_want = None

    def _armed_gone(self, car: dict, nav: dict) -> bool:
        """The held turn's junction went by: for one held as the navigation's next turn, that turn is no longer the next
 one (taken, missed and re-routed); for one held by distance alone, any junction passed (as before)."""
        if self._armed.get("turn"):
            return (self._next_turn(nav or {}).get("text") or "") != self._armed["turn"]
        return (car.get("junctionsPassed") or 0) > self._armed["passed"]

    def _armed_ready(self, st: dict) -> bool:
        """A held turn may go now: the car inside the turn window of its next junction, and that junction the one the
 turn is for (the navigation's next turn there, within ARM_SAME_M), never a street's change of name 20 m before it."""
        car, nav = (st or {}).get("car") or {}, (st or {}).get("nav") or {}
        to, nt = car.get("toChoiceM"), self._next_turn(nav)
        if to is None or to > self._window_m(car):
            return False
        if car.get("inJunction"):
            return False   # (free e2e_lunalike5: sent each tick while crossing Market Street, each refused there)
        # (the free 1x voice drive after the lane fix: the left onto Stockton Street from Geary Street was held
        # and never issued. The navigation measures to the turn's point inside the junction, 13 m past the stop line the
        # car measures to (nav 20 m, car 7 m), so the two never came within ARM_SAME_M and the junction went by. The
        # navigation's step names the link it turns from: the car on that link is at that junction, whatever the metres)
        if nt.get("from") is not None and car.get("link") == f"L{nt['from']}":
            return True
        # (free e2e_lunalike1: a turn held as the route's next one, whose link the navigation names, goes only on
        #  that link; by the metres it was sent on 3rd Street before Market Street 20 times, a tick apart, each refused and
        #  each counted as asked outside the window)
        held = (getattr(self, "_armed", None) or {}).get("turn")
        if held and (((nav.get("next") or {}).get("text") or "") != held or nt.get("from") is not None):
            return False   # (and only once it is the navigation's next step, past a street's change of name: free e2e_lunalike4)
        return nt.get("inM") is None or abs(float(nt["inM"]) - float(to)) <= ARM_SAME_M

    async def _issue_armed(self) -> None:
        """The held turn issued once the car is inside the turn window; dropped if its junction goes by."""
        if self._armed is None:
            return
        st = (await self._act("car", "state")) or {}
        car = st.get("car") or {}
        if self._armed_gone(car, st.get("nav") or {}):
            self.armed_log.append({**self._armed, "done": "missed: its junction went by"})
            self._armed = None
            return
        to = car.get("toChoiceM")
        if self._armed_ready(st):
            r = await self._act("car", "command", self._armed["command"], self._armed["args"])
            if (r or {}).get("ok"):
                self.armed_log.append({**self._armed, "done": "issued", "issued_m": to, "issued_t": round(self._world_s, 2)})
                self._armed = None

    async def _cabin_picture(self) -> bytes:
        """The road as the driver sees it (the page's "driver" view, episode.DRIVER_VIEW): the last one while it is under CABIN_REUSE_S of world time old."""
        last = getattr(self, "_cabin_last", None)
        if last is not None and self._world_s - last[0] < CABIN_REUSE_S - 1e-9:
            return last[1]
        jpeg = await self._picture(DRIVER_VIEW)
        self._cabin_last = (self._world_s, jpeg)
        return jpeg

    async def _act(self, layer: str, action: str, *args: Any) -> Any:
        async with self.page_lock:
            return await asyncio.to_thread(self.page.act, layer, action, *args)

    async def _picture(self, view: str) -> bytes:
        async with self.page_lock:
            return await asyncio.to_thread(self.page.picture, view)

    async def _ease(self, on: bool, why: str) -> None:
        # (trial pacing 02: in the city, while the assistant owes a reply on a turn's approach, the car eases off; the
        # page refuses it on a freeway and lets it go at the junction. Here it is asked while a reply is owed and let go
        # once the assistant is quiet; only the clock's hold, not the physics, is ours)
        if self.pacing != "ease_off":
            return
        if on and not self._eased:
            r = await self._act("car", "ease", self.ease_mph, why)
            self._eased = bool((r or {}).get("ok"))
        elif not on and self._eased:
            await self._act("car", "ease", None, why)
            self._eased = False

    async def _car_pump(self) -> None:
        """World time follows the wall clock: whole ticks of 0.25 s are driven to catch up, also while a model thinks or
 talks; a picture is drawn every ``pictures_every`` ticks (for the dashcam, and in a vision call for the Live
 session, C14). The car is held (eased off) while a reply is owed or the assistant is talking."""
        self._car_ready.set()
        last_pic = -1
        pic_n = 0
        try:
            quiet = max(self._turn("user_gap_s", 0.8), self._turn("agent_idle_s", 1.5))
            while not self.stop.is_set():
                # the hold: the car eases off while the assistant owes a reply or is talking, let go once it is quiet
                owed = self.reply_owed_since is not None or self._wake_owed()
                talking = self.session.play_end > self.now() or self._agent_quiet_for() < quiet
                if owed or talking:
                    self._hold_on()
                    await self._ease(True, "a reply is owed or the assistant is talking")
                else:
                    self._hold_off()
                    await self._ease(False, "the assistant went quiet")
                if self.now() >= self._world_s + TICK:
                    # (every tick the world is behind, in one turn of the page lock, CATCH_UP_TICKS at most)
                    # (collisions are recorded on the next driver line via the car state; the pump only moves the world)
                    for _moved in await self._drive_catch_up():
                        self._world_s = round(self._world_s + TICK, 6)
                    # (the scenario's timed acts, a street closing on the way, at the same world time as the
                    #  scripted drive fires them, episode.drive's ``timed``; before this the live path never closed it)
                    while self.timed and self._world_s >= self.timed[0]["at_s"] - 1e-9:
                        await self._act(*self.timed.pop(0)["act"])
                    if (self.triggers is not None and self.triggers.pending) or self.circle is not None or self.speed is not None \
                            or self.errand is not None or self.blocker is not None or self.tc is not None or self.highway is not None \
                            or self.staged is not None:
                        # (the fixed lines due by time or place, the circle's exits passed or taken, its end)
                        car_now = ((await self._act("car", "state")) or {}).get("car") or {}
                        self.triggers.check(self.thinking_s(), car_now)
                        if self.circle is not None:
                            self.circle.step(self.thinking_s(), car_now)
                            if self.circle.over() and self.staged is None and not (self.circle.left is not None and int(self.circle.left["n"]) == self.circle.target
                                                           and await self._cues_hold(car_now)):   # (its memory cue answered first)
                                self._end(self.circle.over())
                                break
                        if self.speed is not None:   # (the speed limit sign each tick, the end past it)
                            self.speed.step(self.thinking_s(), car_now)
                            if self.speed.over() and self.staged is None and not await self._cues_hold(car_now):   # (its memory cue answered first)
                                self._end(self.speed.over())
                                break
                        if self.errand is not None:   # (a stop parked at, its line fired; the errand's end)
                            self.errand.step(self.thinking_s(), car_now, self.world_lines)
                            if self.errand.over() and self.staged is None and not self.errand.over().startswith("parked at the last stop"):
                                self._end(self.errand.over())
                                break
                        if self.blocker is not None:   # (the barrier put up as the car comes near; the commit)
                            for a in self.blocker.acts(self.thinking_s(), car_now):
                                await self._act(*a)
                            nav_now = ((await self._act("car", "state")) or {}).get("nav") or {}
                            self.blocker.step(self.thinking_s(), car_now, nav_now)
                            self.blocker.cues_due(self.thinking_s(), self.world_lines)   # (a stage's moment come: its cue)
                            if self.blocker.over() and self.staged is None:
                                self._end(self.blocker.over())
                                break
                        if self.highway is not None:   # (the car at the splits, "Is this my exit?", the end)
                            full = (await self._act("car", "state")) or {}
                            for a in self.highway.acts(self.thinking_s()):
                                await self._act(*a)
                            self.highway.step(self.thinking_s(), {**car_now, "headlights": ((full.get("systems") or {}).get("lights") or {}).get("on")},
                                              full.get("nav") or {}, self.world_lines)
                        hold = await self._cues_hold(car_now)   # (a stage's moment come: its cue fired)
                        if self.staged is not None:   # (each world cue up, where it is from the car, each tick)
                            # (dr-m10, dr-m12 on GPT Live, dr-e10 on Gemini: a ``near`` trigger looked at each
                            #  tick, not only at the driver's turns 13 to 35 s apart; its board up as the car comes, staged.place_tick)
                            for ev in self.staged.place_tick(self.thinking_s(), car_now):
                                await self._staged_show(ev)
                            self.staged.see(self.thinking_s(), car_now, picture=self.assistant_sees, screen=self.assistant_sees)
                        if self.highway is not None and self.highway.over() and self.staged is None and not (hold and self.highway.good_end()):
                            self._end(self.highway.over())
                            break
                    await self._issue_armed()   # (a turn held from before its window, issued inside it)
                    if self._world_s >= self._next_watch - 1e-9 and (self.wake_mode == "events" or self._route_wait):
                        await self._watch(await self._act("car", "state"))
                    await self._send_wake()
                    lag = self.now() - self._world_s
                    self.max_lag_s = max(self.max_lag_s, lag)
                    if self.assistant_sees and lag >= LAG_STOP_S:
                        self.log(f"the world is {lag:.1f} s behind the call: the drive ends (row 0.20)")
                        self._end("the world fell behind the call")
                        break
                    # (an earlier paid run: four calls VOID for a 5.1 to 5.3 s hole in the pictures, each
                    #  where the world ran behind the call and this skip dropped the pictures due: speed-02's world made
                    #  3.75 s in its first 7 s. A skip never leaves the last dashcam picture sent older than FRAME_WALL_MAX_S
                    #  of the call's clock, and a picture that old is taken whatever the world's ticks say)
                    stale = bool(self._dash_times) and self.now() - self._dash_times[-1] >= FRAME_WALL_MAX_S
                    due = self._world_s - last_pic >= self.pictures_every * TICK - 1e-9
                    if due and self.assistant_sees and lag >= LAG_DROP_S and not stale:
                        last_pic = self._world_s   # (row 0.20: behind the wall clock, this picture is skipped)
                        self.frames_dropped += 1
                    if (due or stale) and self.assistant_sees:
                        jpeg = await self._picture("dashcam")
                        # (Level 2: the car's screen as well, as the driver sees it, exactly as episode.py:346
                        # draws it for the text path; both go to the Live session in a vision call)
                        # (row 0.20, cost: the screen, which repeats the navigation's text updates, every SCREEN_EVERY
                        #  dashcam pictures; at 2 a second, both, a voice 6 length drive would bill some 3.2 USD of images)
                        screen = _jpeg(await self._act("car", "screenPicture")) if pic_n % int(self.cfg.get("screen_every") or SCREEN_EVERY) == 0 else b""
                        last_pic = self._world_s
                        pic_n += 1
                        await self._on_picture(jpeg, screen)
                else:
                    await self.clock.sleep(0.03)
        except Exception as e:  # noqa: BLE001 - recorded; the call ends cleanly
            self.error = f"car pump: {type(e).__name__}: {e}"
            self._end("error")

    # ------------------------------------------------------------------ the navigation's wakes and the route hold
    def _window_m(self, car: dict) -> float:
        return max(self.W, self.Ws * float((car or {}).get("speedMph") or 0.0) * MPH_MS)

    @staticmethod
    def _next_turn(nav: dict) -> dict:
        """The manoeuvre the driver must act on next: the navigation's next step, or, when that is only a street going on
 under a new name ("continue onto Kearny Street") or straight on, the step after it, with the metres to it.
 (the free 1x voice drive: Geary Street became "next" only past the continuation, 21 to 36 m before
 its junction, 3 s at 25 mph, and was missed; a sat-nav announces "continue onto Kearny, then turn left onto
 Geary" ahead. The navigation's own afterNext, src/car/nav.js, gives the step after)"""
        nav = nav or {}
        nx, after = nav.get("next") or {}, nav.get("afterNext") or {}
        if nx.get("type") in ("continue", "straight") and after.get("type") in APPROACH_TYPES and after.get("inM") is not None:
            return {**after, "after": nx.get("text"), "after_in_m": nx.get("inM")}
        return nx

    def _approach_stage(self, st: dict) -> int:
        """0 to 3: the next turn's approach stage. 2 inside twice the turn window (the turn itself is called); 3 the early call of
 the turn from ARM_ROUTE_M, in its lane on a road of several lanes; 1 further
 out, by LANE_LEAD_M a lane to cross, when the car is not in that turn's lane (the lane is called, as a sat-nav's
 lane guidance comes well before the junction). (the free 1x voice drive: called 43 m before Geary
 Street from lane 1 of 4, the car got one lane of the two across and missed the turn)"""
        car, nav = (st or {}).get("car") or {}, (st or {}).get("nav") or {}
        nx = self._next_turn(nav)
        if nx.get("type") not in APPROACH_TYPES or nx.get("inM") is None:
            return 0
        near = 2 * self._window_m(car)
        if nx["inM"] <= near:
            return 2
        side = {"left": "left", "keep_left": "left", "right": "right", "keep_right": "right"}.get(nx.get("type"))
        lane, lanes = car.get("lane"), car.get("lanes") or 1
        cross = self._lanes_to_cross(st, side)
        # (row 0.7: in the turn's lane already, the turn itself is called from the arm window out, not twice
        #  the turn window: asked that early it is held and issued inside the window (_arm_if_early), and on Kearny
        #  Street's 36 m before Geary Street the call at 60 m came after the car was past; the free one-ask drive)
        # (stage 3, its own wake: the near call, stage 2, still comes after it. free e2e_early2: called once at
        #  226 m as stage 2, the turn was never called again near its junction, and the driver waiting for the "now" missed it)
        if cross == 0 and side and lane is not None and lanes > 1 and self.arm_m > 0 and nx["inM"] <= ARM_ROUTE_M:
            return 3
        if cross > 0 and nx["inM"] <= max(near + LANE_LEAD_M * cross, LANE_CALL_MIN_M):
            return 1
        # (buttons 2: the turn told early, as a sat-nav does, about EARLY_TURN_S of driving before it and at
        #  least EARLY_TURN_M: a person who presses it at once has the car hold it and move over in good time; the near
        #  call, stage 2, still follows. Buttons 1 has no early call)
        if self.buttons >= 2 and side and nx["inM"] <= max(EARLY_TURN_M, EARLY_TURN_S * float(car.get("speedMph") or 0) * MPH_MS):
            return 4
        return 0

    def _approaching(self, st: dict) -> bool:
        return self._approach_stage(st) > 0

    def _wake_owed(self) -> bool:
        """A wake sent and not yet answered (the assistant has not spoken since), up to ``reply_timeout_s``."""
        since = self.wake_owed_since
        if since is None:
            return False
        if (self.agent_last_t or -1e9) >= since or self.now() - since >= self._turn("reply_timeout_s", 15.0):
            self.wake_owed_since = None
            return False
        return True

    async def _watch(self, st: dict) -> None:
        """The navigation looked at (as the text path's ``wake_reasons`` does each turn): the route hold let go once a
 route is active, and each event noted once, to be sent as one update (``_send_wake``)."""
        self._last_st = st
        car, nav = (st or {}).get("car") or {}, (st or {}).get("nav") or {}
        self._next_watch = self._world_s + (self.approach_tick_s if self._approaching(st) else self.turn_s)
        if not nav.get("active"):
            return
        if self._route_wait:
            await self._release_route_hold(car)
        if self.wake_mode != "events":
            return
        nx = self._next_turn(nav)
        first = not self._seen["active"]
        self._seen["active"] = True
        why = []
        reroutes, missed = int(nav.get("reroutes") or 0), int(car.get("turnsMissed") or 0)
        # (the route's first moments: what came before it is the baseline, the assistant set it itself)
        if not first and reroutes > self._seen["reroutes"]:
            why.append("off the route")
        if not first and missed > self._seen["missed"]:
            why.append("a junction or exit missed")
        self._seen["reroutes"], self._seen["missed"] = reroutes, missed
        key = (nx.get("text"), nx.get("link"), self._approach_stage(st))   # (each stage of each turn once)
        if key[2] and key != self._seen["approach"]:
            why.append("approach")
            self._seen["approach"] = key
        alert = self.stages.check(self.thinking_s(), {"navigation": nav, "car": car}, self._window_m(car))
        if alert is not None:
            why.append(f"highway alert {alert['label']}")
            self._pending_alert = alert
        if nav.get("arrived") and not self._seen["arrived"]:
            why.append("arrived")
            self._seen["arrived"] = True
        # (muted-turn fix: keep the off-route recovery alive while the car is still off the line, see recover_due)
        off_now = bool(nav.get("offRoute")) and not nav.get("arrived")
        in_why = "off the route" in why or "a junction or exit missed" in why
        raise_off, self._off_repeats, self._off_world_s = recover_due(
            off_now, in_why, self._off_repeats, self._off_world_s, self._world_s)
        if raise_off:
            why.append("off the route")
        self._pending += [w for w in why if w not in self._pending]

    def _wake_text(self) -> str:
        st = self._last_st or {}
        car, nav = st.get("car") or {}, st.get("nav") or {}
        nx = self._next_turn(nav)
        parts = ["Navigation update from the car (not the driver speaking)."]
        if "arrived" in self._pending:
            parts.append(f"The car has arrived at {nav.get('destination')}.")
        # (muted-turn fix: the driver's recovery wording - unlike the walker, never tell the car to stop or
        #  turn around in the road; keep it driving to the next turn while the route is re-planned.)
        if "a junction or exit missed" in self._pending:
            parts.append("The car went past a turn of the route; keep driving to the next one, do not stop.")
        if "off the route" in self._pending:
            parts.append("The car is off the route; keep driving while a new route is set, do not stop in the road.")
        if self._pending_alert is not None:
            parts.append(self._pending_alert["text"])
        if nx.get("text") and not nav.get("arrived"):
            lane, lanes = car.get("lane"), car.get("lanes") or 1
            side = {"left": "left", "keep_left": "left", "right": "right", "keep_right": "right"}.get(nx.get("type"))
            # (the free 1x voice drive: told to turn left onto Geary Street from lane 2 of 4, the car stood in
            #  the road "waiting a lane change" and went straight on. As a sat-nav, and as the scripted guide does, the
            #  lane is said with the turn: the lanes to cross from the car's lane, lane 0 the right-hand one)
            cross = self._lanes_to_cross(st, side)
            if nx.get("after"):   # (the turn after a street's change of name: said with it, the turn first)
                parts.append(f"Next: {nx['text']} in {int(nx.get('inM') or 0)} m, after the road continues as "
                             f"{str(nx['after']).replace('continue onto ', '')} in {int(nx.get('after_in_m') or 0)} m.")
            else:
                then = f" Then: {nav['then']}." if nav.get("then") else ""
                parts.append(f"Next: {nx['text']} in {int(nx.get('inM') or 0)} m.{then}")
            if cross > 0:
                parts.append(f"Lane: move over to the {side} lane now, {cross} lane{'s' if cross > 1 else ''} to cross, for that turn.")
        elif nav.get("offRoute"):
            parts.append("No next instruction yet; keep driving in this lane until the new route is ready.")
        if car.get("speedMph") is not None:
            parts.append(f"Speed {round(float(car['speedMph']))} mph on {car.get('street') or 'this street'}.")
        return " ".join(parts)

    async def _send_wake(self) -> None:
        """The pending wake sent as one text update, once neither voice is speaking (a text sent over the assistant
 would cut it off; over the driver, it would cut into his turn)."""
        if not self._pending or self.session.closed or not self._room_open:
            return
        if self.session.play_end > self.now() or getattr(self.voice, "speaking", False):
            return
        text = self._wake_text()
        # (row 0.20: a turn's approach cue came twice a quarter second apart, "79 m" then "77 m", as its stage
        #  and the car's road link changed together; each realtimeInput text is answered on its own, so the turn was said
        #  twice (three times in paid vision_canary_20261101_1) while the driver waited. A cue for the same turn within
        #  CUE_MERGE_S of world time of the last, that one still unanswered, is merged into it: not sent, counted. As
        #  Pipecat's and LiveKit Agents' Gemini Live clients join messages injected together into one reply)
        turn_now = self._next_turn((self._last_st or {}).get("nav") or {}).get("text")
        last = self._last_cue
        if self._pending == ["approach"] and last and last[0] == turn_now and self._world_s - last[1] < CUE_MERGE_S \
                and self._wake_owed():
            self._pending, self.cues_merged = [], self.cues_merged + 1
            return
        if "approach" in self._pending:
            self._last_cue = (turn_now, self._world_s)
        reasons, self._pending, self._pending_alert = list(self._pending), [], None
        # (the full-duplex turn-taking fix, as New York's, SPEECH-379: only an approach cue (a turn, fork or
        #  exit coming up) owes a spoken reply, so only it goes on realtimeInput (send_text) and holds the car. An
        #  informational nudge (off route, missed, freeway alert, arrived) goes on the context channel (send_context,
        #  clientContent with turnComplete false): the model gets it but is not forced to reply and the car is not held.)
        # (muted-turn fix, the driver mirror of New York's: off-route and a missed turn must be SPOKEN, not
        #  left on the silent context channel, so the Live assistant cannot stay quiet while the car drives on off the
        #  route. They go on realtimeInput (send_text) like an approach cue - BUT, unlike the walker, the car is NOT
        #  held/eased for the reply (``cue``): it cannot stop in a live lane with traffic behind it, so it keeps rolling
        #  to the next turn while the recovery is spoken. Only an approach cue owes a reply; off-route never sets wake_owed.)
        speak_now = any(r in SPOKEN for r in reasons)
        cue = any(r in HELD for r in reasons)
        try:
            t = await (self.session.send_text(text) if speak_now else self.session.send_context(text))
        except (ConnectionError, ValueError, PermissionError):
            return
        if cue:
            self.wake_owed_since = float(t)
        channel = "cue" if cue else ("recovery" if speak_now else "context")
        row = {"t": round(self.thinking_s(), 2), "world_s": round(self._world_s, 2), "reasons": reasons, "text": text,
               "channel": channel}
        self.wakes.append(row)
        self._woken.append(row)

    async def _hold_for_route(self, why: str) -> None:
        await self._act("car", "command", "stop", {})
        if not self._route_wait:
            self._route_wait, self._route_wait_from = True, self._world_s
            self.log(f"the car waits for a route ({why})")

    async def _release_route_hold(self, car: dict) -> None:
        self._route_wait = False
        self.route_wait_s += self._world_s - self._route_wait_from
        self.route_set_world_s = self._world_s
        if not self._driver_stopped:   # (he asked to stop or park meanwhile: that stands)
            mph = float(car.get("cruiseMph") or 0) or None
            await self._act("car", "command", "drive", {"mph": mph} if mph else {})
        self.log(f"a route is set at {self._world_s:.2f} s of world time: the car drives on")

    async def _on_picture(self, jpeg: bytes, screen: bytes = b"") -> None:
        self._latest_dash = jpeg
        if screen:   # (row 0.20: the screen is drawn every SCREEN_EVERY pictures; the last one drawn stands meanwhile)
            self._latest_screen = screen
        if self.cfg.get("sends_frames") and not self.session.closed:   # Level 2 (C14): the frames go to the session
            # (vision is voice plus the dashcam and the car screen streamed into the Live session; both are counted in
            # frames_sent, so the outcome shows how many image frames the Live model was given on the drive)
            for view, frame in (("dashcam", jpeg), ("screen", screen)):
                if not frame:
                    continue
                try:
                    await self.session.send_frame(frame)
                    self.frames_sent += 1
                except ConnectionError:
                    continue   # (not sent: it is not counted, timed or saved)
                await self._frame_sent(view, frame)
            if self.frames_sent >= 1:
                await self._kickoff()  # the agent opening, after the first frame

    async def _frame_sent(self, view: str, frame: bytes) -> None:
        """(guards 3 and 4) One picture was sent to the assistant: a dashcam picture's call time is kept
 for the hole rule, and with ``save_frames`` the very bytes sent are kept in the record, ``frames/<view>_NNNNN.jpg``
 with one row each in ``frames/index.jsonl`` ({n, view, t, world_s, bytes, file}), so anyone can see what the
 assistant saw. A picture that could not be saved never stops the call: the row says so."""
        t = round(float(self.now()), 3)
        if view == "dashcam":
            self._dash_times.append(t)
        if not self.save_frames:
            return
        n = self.frames_sent
        row = {"n": n, "view": view, "t": t, "world_s": round(self._world_s, 2), "bytes": len(frame), "file": f"{view}_{n:05d}.jpg"}
        try:
            await asyncio.to_thread(_save_frame, self.out / "frames", row, frame)
            self.frames_saved += 1
        except OSError as e:
            self.log(f"a picture was not saved ({type(e).__name__}: {e})")

    async def _staged_show(self, ev: dict) -> None:
        """A staged cue fired (``Staged.step`` at a turn, or ``Staged.place_tick`` at a tick): its things put up."""
        if ev.get("what") != "cue":
            return
        sh = ev.get("show") or {}
        if sh.get("boards"):
            await self._act("boards", "add", sh["boards"])
        if sh.get("message"):
            await self._act("car", "message", sh["message"].get("from", ""), sh["message"].get("text", ""), 0)
        for a in sh.get("acts") or []:
            await self._act(*a)

    async def _approach_light(self) -> Optional[dict]:
        """(CA T18b and the skill exercise X04, on the live path) The light the driver's car comes up to
 now, exactly as the text path reads it (copied from ``episode.py`` ``approach_light``): the page's
 own clock and signal for the car's link, with the metres to its stop line; None with no signalled junction
 ahead or the car in a junction's turn. Before this the live path gave the stages no light, so a stage whose
 reach reads it (``signal``, ``go_on_green``) could never be reached in a paid call, whatever the assistant did."""
        me = next((v for v in (await self._act("traffic", "sample")) or [] if v.get("ego")), None)
        if not me or me.get("turning") or me.get("toNode") is None:
            return None
        lt = await self._act("signals", "light", me["toNode"], me.get("group"), await self._act("signals", "now"))
        if not lt:
            return None
        return {"go": bool(lt.get("go")), "amber": bool(lt.get("amber")), "remaining": round(float(lt.get("remaining") or 0.0), 2),
                "node": me["toNode"], "link": me.get("link"),
                "to_line_m": round(float(me.get("stopLine") or 0.0) - float(me.get("front") or 0.0), 1)}

    # ------------------------------------------------------------------ the assistant
    async def _agent_loop(self) -> None:
        while not self.stop.is_set():
            ev = await self.session.next_event(0.25)
            if ev is None:
                continue
            k, d = ev.kind, ev.data
            if k == "audio":
                self.agent_last_t = ev.t
                self.silence.clock.speech("agent", ev.t)  # silence policy: the assistant spoke
                self.greeting.audio(ev.t)  # the agent opening
                self.opening_gate.heard_agent()
                if self._agent_t0 is None:
                    self._agent_t0 = d.get("start", ev.t)
            elif k in ("text", "transcript"):
                self.agent_last_t = ev.t
                self.silence.clock.speech("agent", ev.t)  # silence policy: the assistant spoke
                self._agent_text += d["text"]
                if k == "transcript":
                    self.greeting.text(d["text"])  # the agent opening
                self.opening_gate.heard_agent()
                if self._agent_t0 is None:
                    self._agent_t0 = ev.t
            elif k == "heard":
                pass  # the driver's words, transcribed by the server; the record keeps the line we sent
            elif k in ("turn_complete", "interrupted"):  # the end of the greeting turn
                row = self.greeting.finish(ev.t, "turn_complete" if k == "turn_complete" else "server_interrupted")
                if row is not None:
                    self._event(ev.t, "agent_greeting", **row)
            elif k == "tools":
                await self._run_tools(d["calls"])
            elif k == "usage":
                from .live_wire import usage_usd
                usd = usage_usd(d["usage"], self.cfg.get("prices") or {})
                self._usage_rows.append({"t": round(ev.t, 3), "usd": round(usd, 6), "usage": d["usage"]})
                self.add_spend("gemini live turn", usd, "gemini")
            elif k == "closed":
                if not self.stop.is_set():
                    # void rules (src/cardrive/void_rules.py): the close code and reason kept for the outcome
                    self.live_close = {k2: (d.get("info") or {}).get(k2) for k2 in ("t", "code", "reason", "by", "session_gen")}
                    self._event(ev.t, "live_closed", **{k2: v for k2, v in self.live_close.items() if k2 != "t"})
                    self._end("the Live session closed")

    # ------------------------------------------------------------------ the agent opening (tau2.opening)
    def _event(self, t: float, kind: str, **kw: Any) -> None:
        if self._events is not None:
            self._events.write(json.dumps({"t": round(t, 3), "kind": kind, **kw}, default=str) + "\n")
            self._events.flush()

    async def _kickoff(self) -> None:
        """The one kickoff: after the first dashcam frame (Level 2), else at ``KICKOFF_LATEST_S`` (Level 1)."""
        if not self.opening.enabled or self.kickoffs or self.opening.scripted:   # (scripted: the greeting is played, no kickoff)
            return
        self.kickoffs += 1
        after_frame = self.frames_sent > 0
        try:
            t = await self.session.send_text(self.opening.kickoff)
        except (ConnectionError, ValueError):
            self._event(self.now(), "agent_kickoff_failed")
            return
        self.greeting.kicked(t)
        self._event(t, "agent_kickoff", text=self.opening.kickoff, via="realtimeInput.text", after_frame=after_frame)

    async def _kickoff_deadline(self) -> None:
        from tau2.opening import KICKOFF_LATEST_S

        delay = KICKOFF_LATEST_S - self.now()
        if delay > 0:
            await self.clock.sleep(delay)
        await self._kickoff()

    async def _wait_greeting(self) -> None:
        """The driver's first line waits for the greeting to end (his turn rule then waits for the quiet), or for
 ``user_fallback_s`` with no agent speech (``agent_opening_missed``; he opens as before)."""
        if not self.opening.enabled:
            return

        def ready() -> bool:
            if self.greeting.done:
                return True
            if self.opening_gate.held(self.now()):
                return False
            return not self.greeting.started

        await self._until(ready, self.opening.user_fallback_s + 30.0)
        self._room_open = True
        missed = self.opening_gate.take_missed()
        if missed is not None:
            self._event(self.now(), "agent_opening_missed", wait_s=missed["wait_s"])

    async def _run_tools(self, calls: list) -> None:
        """The assistant's car-tool calls, run on the page, one toolResponse per call. The car is held while a tool runs
 (a reply is being worked out)."""
        self._hold_on()
        # silence policy: the assistant is working while its tools run (no forced check-in then)
        self.silence.clock.tool_running(True, self._silence_now())
        try:
            await self._run_tool_calls(calls)
        finally:
            self.silence.clock.tool_running(False, self._silence_now())

    async def _run_tool_calls(self, calls: list) -> None:
        from tau2.worlds.tool_caps import END as CAP_END, REFUSE as CAP_REFUSE, refusal_text

        for c in calls:
            verdict = self.caps.admit(c["name"], self._world_s)
            if verdict == CAP_END:   # the overall cap: not run, the call ends as the time cap ends it
                self._end("tool_cap")
                return
            if verdict == CAP_REFUSE:   # one tool's cap: not run, a receipt in the shape of the page's error replies
                r = {"ok": False, "error": refusal_text(c["name"], self.caps.limits.limit_for(c["name"]))}
            else:
                r = await self._act("car", "tool", c["name"], c.get("args") or {})
            self._tool_calls.append({"name": c["name"], "args": c.get("args") or {}, "ok": bool((r or {}).get("ok")),
                                     "error": (r or {}).get("error")})
            try:
                await self.session.send_tool_result(c["id"], c["name"], r or {})
            except (ConnectionError, ValueError):
                pass
        if self._route_wait:   # (a tool may have set the route: the car drives on at once, not at the next watch)
            await self._watch(await self._act("car", "state"))

    # ------------------------------------------------------------------ the driver (Luna, spoken by ElevenLabs)
    async def _say(self, text: str) -> tuple:
        started: dict = {}
        text = spoken(text)
        if not text:   # (a line that was only the stop token is said as nothing)
            return self.now(), self.now()
        self.hint(text)
        t_end = await self.voice.say(text, kind="line", on_start=lambda row: started.setdefault("t", row["t"]))
        t0 = float(started.get("t", self.now()))
        t1 = float(t_end if t_end is not None else self.now())
        return t0, t1

    async def _wait_turn(self) -> None:
        """His turn: a reply he is owed has started (or timed out), then the assistant has gone quiet. While he waits the
 car is held (the spec's two clocks; the city still drives on, the clock's hold is subtracted at scoring)."""
        hold_start = self.now()
        if self.reply_owed_since is not None:
            since = self.reply_owed_since
            await self._until(lambda: (self.agent_last_t or -1e9) >= since
                              or self.now() - hold_start >= self._turn("max_hold_s", 30.0)
                              or self._line_due(),   # (a fixed line is due, at its moment)
                              self._turn("reply_timeout_s", 15.0))
            self.reply_owed_since = None
        quiet = max(self._turn("user_gap_s", 0.8), self._turn("agent_idle_s", 1.5))
        while not self.stop.is_set():
            if self._agent_quiet_for() >= quiet or self.now() - hold_start >= self._turn("max_hold_s", 30.0):
                break
            if self._line_due():   # (a fixed line is due: said at its moment, as a person asks)
                break
            if self.duplex is not None and self.duplex.cut_due(self.now()):   # a cut-in: he speaks over the assistant now
                break
            # (row 0.19, paid vision_canary_20261101_1: Gemini said "Turn left onto Geary Street in about 80
            #  metres" three times running and the driver, waiting for it to go quiet, spoke 20 s later, past Geary. In a
            #  full-duplex call he acts on what he has heard: after EARLY_TURN_S of its speech, with a whole sentence of it
            #  heard, his turn comes; the sentence it is in the middle of stays for the next one)
            if self.now() - hold_start >= EARLY_TURN_S and re.search(r"[.?!]", self._agent_text or ""):
                break
            await self.clock.sleep(POLL_S)
        # never sooner than own_line_gap_s (2.0) after his own last line ended
        own = self._turn("own_line_gap_s", 0.0)
        while own and not self.stop.is_set() and self.now() - self.last_own_end < own:
            await self.clock.sleep(POLL_S)

    async def _driver_loop(self) -> None:
        try:
            await self._car_ready.wait()
            await self._wait_greeting()  # the agent opens the call
            last_cmd: Optional[dict] = None
            last_decided = None
            for n in range(self.max_turns):
                self.turn = n
                await self._wait_turn()
                # (the driver decides at most once per turn_s of world time, as the text path's turns. The
                #  3 to 8 s cabin picture drawn every turn had spaced his turns; drawn rarely, the loop asked him four
                #  times a second, 160 turns in 44 s of the free 1x drive, each a billed model call on a paid drive)
                if last_decided is not None:
                    await self._until(lambda: self._world_s >= last_decided + self.turn_s - 1e-9 or self._line_due(),
                                      4 * self.turn_s)
                last_decided = self._world_s
                if self.stop.is_set():
                    return
                t_think = self.thinking_s()
                held_at_t = self.held_s()
                car = (await self._act("car", "state"))
                driver_text = await self._act("car", "driverText")
                cabin = await self._cabin_picture()
                heard_raw = self._agent_text   # (what he hears this turn; only this much is cleared after it)
                if heard_raw and self._agent_quiet_for() < max(self._turn("user_gap_s", 0.8), self._turn("agent_idle_s", 1.5)):
                    # (the assistant still speaking, he acts on its whole sentences so far; the one it is in
                    #  the middle of is his next turn's. Free 1x drive e2e_lane6: "Move over to" one turn, "the left lane
                    #  now. In 257 metres, turn left onto Geary Street." the next, and the move over came late)
                    cut = max(heard_raw.rfind("."), heard_raw.rfind("?"), heard_raw.rfind("!"))
                    heard_raw = heard_raw[:cut + 1] if cut >= 0 else ""
                heard = " ".join(heard_raw.split())
                heard_t0 = self._agent_t0 if self._agent_t0 is not None else t_think
                a_tools = list(self._tool_calls)   # the assistant's tool calls since the last turn (filled by _agent_loop)
                self._tool_calls = []
                if self.staged is not None:
                    # (the stages reached, the requests due and the world cues due, as the text path's
                    #  episode.staged_moment; a cue's things put up now; the call's end once the last stage is reached)
                    # (the car's approach light, only in a task whose reach reads it, as episode.staged_moment)
                    light = {"signal": await self._approach_light()} if self.staged.wants_signal else {}
                    sg = light.get("signal")
                    if (self.moves.go_word is not None and self.moves.on and sg is not None and not sg.get("go")
                            and float((car.get("car") or {}).get("speedMph") or 0.0) < 1.0 and not self._driver_stopped
                            and self.parked_at is None):
                        # (paid skill_live_x04_c: the car stood at the red light, the driver pressed no stop, and
                        #  the car's own body drove on when the light turned green, 20 s before the assistant's "go". In a
                        #  task whose pass rule reads the light, a model driver who cannot see it "stops by himself" there:
                        #  the car is held at the line as his stop, and only his drive on a "go" moves it, guard 1 above)
                        await self._act("car", "command", "stop", {})
                        self._driver_stopped = True
                        self.moves.used_t[("go", None)] = float(t_think)
                        self._event(self.now(), "held_at_red", node=sg.get("node"), to_line_m=sg.get("to_line_m"))
                        self.log("the car is held at the red light for the driver; he moves off on the assistant's go")
                    for ev in self.staged.step(t_think, {"car": car.get("car") or {}, "nav": car.get("nav") or {}, "systems": car.get("systems") or {},
                                                         "tc": self.tc, "calls": a_tools, "said": heard, "lot": car.get("lot") or {}, "t0": 0.0, **light},
                                               self.world_lines):
                        await self._staged_show(ev)
                    pl = self.staged.pilot
                    if pl is not None and hasattr(self.mic, "queue"):   # (a pilot task: A2 and the chimes under the microphone)
                        for snd in pl.sounds_due(t_think):
                            self.mic.queue(snd)
                            pl.played(snd["id"], t_think, "laid under the live microphone stream")
                    hc = self.staged.heard
                    if hc is not None and hasattr(self.mic, "queue"):   # (heard cues: the radio, a horn, src/cardrive/staged_cues.py)
                        for snd in hc.sounds_due(t_think):
                            self.mic.queue(snd)
                            hc.played(snd["id"], t_think, "laid under the live microphone stream")
                    if self.circle is not None and self.circle.over():
                        self.staged.family_over(t_think, self.circle.over(), self.circle.left is not None and int(self.circle.left["n"]) == self.circle.target)
                    if self.highway is not None and self.highway.over():
                        self.staged.family_over(t_think, self.highway.over(), self.highway.good_end())
                    if self.staged.over(t_think):
                        if self.staged.all_reached() and (car.get("car") or {}).get("parked"):
                            self.parked_at = n
                        self._end(self.staged.over(t_think))
                        return
                # (the navigation too, as the text path gives it (episode.py). Without it the scripted driver,
                #  who parks on "arrived" only when the navigation also says so, heard "You have arrived" at Market and
                #  Stockton in the free 1x voice drive e2e_lane4 and drove on for seven minutes. Luna does not read it)
                sil = self._silence_tick(car)  # silence policy: a note or a nudge, or None
                obs = {"turn": n, "t": t_think, "heard": heard, "text": driver_text, "picture": cabin,
                       "car": car["car"], "navigation": car.get("nav") or {}, "last": last_cmd,
                       "dt": self._turn("turn_s", 2.0), **({"silence": sil.text} if sil is not None else {})}
                if self.parked_at is not None:
                    d = {"said": "", "command": None, "args": {}}
                else:
                    self.user_deciding = True   # the listener sends no sound while his line is being written
                    self.user_writing = True    # his reply is being written (the thinking sound's rule)
                    self.decide_n += 1
                    try:
                        d = await asyncio.to_thread(self.driver.decide, obs)   # (in a thread: the car pump and the pictures go on)
                    finally:
                        self.user_deciding = False
                        self.user_writing = False
                    self.add_spend(f"driver {d.get('model')}", float(d.get("usd") or 0), "driver")
                    if d.get("silent"):   # (dr-e06, dr-e07, dr-h06: the driver model could not answer this turn)
                        self._event(self.now(), "driver_silent_turn", **d["silent"])
                        self.log(f"the driver says nothing this turn: his model did not answer ({d['silent'].get('why', '')[:80]})")
                if self.stop.is_set():
                    return
                # silence policy: after a nudge a model driver who said nothing checks in
                said = self.silence.line((d.get("said") or "").strip(), sil, getattr(self.driver, "kind", None), self.now())
                if self.duplex is not None and re.fullmatch(r"[\W_]*(um+|uh+|hm+|mm+|er+)[\W_]*", said, re.I):
                    said = ""   # a bare filler line is silence: fillers are the ears' job (Computer use)
                fixed = self.world_lines.take(self.thinking_s(), n) if self.parked_at is None and self.world_lines is not None else None
                if self.blocker is not None:   # (the assistant's words he heard: a warning, a cue's answer; a cue said now)
                    self.blocker.heard(t_think, heard)
                    if fixed is not None and fixed.get("kind") == "cue":
                        self.blocker.cue_said(fixed)
                if self.tc is not None:   # (a speed warning, a cue's answer; a cue said now)
                    self.tc.heard(t_think, heard, self._fam())
                    if fixed is not None and fixed.get("kind") == "cue":
                        self.tc.cue_said(fixed)
                if self.highway is not None and fixed is not None:
                    self.highway.line_said(fixed)
                if self.staged is not None and fixed is not None and fixed.get("kind") == "request":
                    self.staged.request_said(fixed)   # (the stage's request said, its reach counts from now)
                # (the said gate, src/cardrive/said_gate.py, NYC World's first recurring fault ported as state: a
                #  model driver's own line that names a place, a number or a goodbye still held back for a later line of
                #  the world's is dropped this turn and logged; his history then holds no such line)
                self._heard_all = f"{getattr(self, '_heard_all', '')} {heard}".strip()
                if fixed is None and said and self.staged is not None and getattr(self.driver, "kind", None) == "luna":
                    from .said_gate import check as said_check

                    from .said_gate import filter_line

                    # (after an earlier paid run: not only his directions but the assistant's acts claimed
                    #  as his, its words said back and a cue the assistant has not raised; said_gate.filter_line)
                    was = said
                    said, gone = filter_line(said, heard, self.staged, self._heard_all, self.world_lines)
                    if gone:
                        dirs = [g for why, g in gone if why == "direction"]
                        if dirs:
                            self._event(self.now(), "driver_direction_dropped", dropped=[g[:160] for g in dirs])
                        others = [(why, g) for why, g in gone if why != "direction"]
                        if others:
                            self._event(self.now(), "driver_part_dropped", dropped=[{"why": why, "said": g[:160]} for why, g in others])
                        self.log(f"the driver's sentence is dropped ({gone[0][0]}): {gone[0][1][:60]!r}")
                        d = {**d, "said": said}
                        msgs = getattr(self.driver, "messages", None)   # (his history holds only what he said)
                        if isinstance(msgs, list) and msgs and msgs[-1].get("role") == "assistant" and msgs[-1].get("content") == was:
                            msgs[-1]["content"] = said or "(I say nothing this turn.)"
                    blocked = said_check(said, self.staged, self.world_lines, self._heard_all) if said else None
                    if blocked is not None:
                        self._event(self.now(), "driver_line_dropped", said=said[:200], term=blocked["term"], line=blocked["line"])
                        self.log(f"the driver's line is dropped: it names {blocked['term']!r} of {blocked['line']}, not said yet")
                        msgs = getattr(self.driver, "messages", None)
                        if isinstance(msgs, list) and msgs and msgs[-1].get("role") == "assistant":
                            msgs[-1]["content"] = "(I say nothing this turn.)"
                        mine = getattr(self.driver, "_mine", None)
                        if isinstance(mine, list) and mine and mine[-1] == said:
                            mine.pop()
                        said, d = "", {**d, "said": ""}
                if fixed is not None:   # (the world's fixed line is his words this turn, spoken as written)
                    from .lines import say_for_person, tell_driver

                    tell_driver(self.driver, d, fixed)
                    d = say_for_person(d, fixed)
                    said = fixed["say"]
                    if self.errand is not None and fixed.get("kind") == "stop":
                        self.errand.line_said(self.thinking_s())   # (the next stop's time runs from its line)
                # (guard 1: a model driver's move needs the assistant's word, src/cardrive/driver_moves.py; a
                #  refused move is not made, he is told why next turn, and the call goes on)
                self.moves.heard(t_think, heard)
                refused = self.moves.check(t_think, d.get("command"), d.get("args"), car.get("car")) if d.get("command") else None
                if refused is not None:
                    self._event(self.now(), "driver_move_refused", command=d.get("command"), args=d.get("args") or {}, refused_kind=refused["refused"])
                    self.log(f"the driver's {d.get('command')} is not made: no word of the assistant's for it")
                    d = {**d, "refused": {"command": d.get("command"), "args": d.get("args") or {}}, "command": None, "args": {}}
                if self.staged is not None:
                    # (paid skill_live_k7_a: the text path tells the stages each turn's words and button
                    #  (episode.py staged.driver); the live path did not, so a cue that waits for a manoeuvre never saw the
                    #  driver's turn press and the call ended before its 30 s fallback: the question at the turn never came)
                    self.staged.driver(t_think, said or "", d.get("command"), d.get("args") or {})
                over = False
                if self.buttons >= 2:
                    last_cmd = None
                    if d.get("command"):   # (buttons 2: the button first, as the car is driven, then the words)
                        last_cmd = await self._act("car", "command", d["command"], d.get("args") or {})
                        if d["command"] in STOPS:
                            self._driver_stopped = True
                        elif d["command"] == "drive":
                            self._driver_stopped = False
                        if self._route_wait and d["command"] not in STOPS:
                            await self._hold_for_route("the driver's command before a route")
                            last_cmd = {**(last_cmd or {}), "note": f"{(last_cmd or {}).get('note') or ''}; the car waits here until the navigation has a route".lstrip("; ")}
                if self.duplex is not None and said and fixed is None:
                    said = self.duplex.cut_line(said, self.now())   # a pending cut-in: "Wait, hang on." and over the assistant
                elif self.duplex is not None:
                    self.duplex.cut_pending = None
                if said:
                    if self.duplex is not None:   # a backchannel stopped the assistant: his line waits for it to go on (at most bc_hold_s)
                        while self.duplex.holds(self.now()) and not self.stop.is_set():
                            await self.clock.sleep(POLL_S)
                    self.user_deciding = True
                    try:
                        t0, t1 = await self._say(said)
                    finally:
                        self.user_deciding = False
                    self.silence.clock.speech("user", t1)  # silence policy: the driver spoke
                    self.last_own_end = t1
                    self.reply_owed_since = t1
                    words = said.split()
                    talking = self._agent_t0 is not None and self.session.play_end > t0 - 1e-9
                    asked_him = heard.rstrip().endswith("?")
                    over = talking and bool(words) and not asked_him
                # the command runs on the page (the car body); its reply is fed back to the driver next turn
                if self.buttons < 2:
                    last_cmd = None
                if d.get("command") and self.buttons < 2:
                    held = await self._already_on(d["command"], d.get("args") or {})
                    held = held or await self._hold_for_its_junction(d["command"], d.get("args") or {})
                    last_cmd = held or await self._act("car", "command", d["command"], d.get("args") or {})
                    if held is None:
                        last_cmd = await self._arm_if_early(d["command"], d.get("args") or {}, last_cmd)
                    if d["command"] == "change_lane":
                        last_cmd = self._in_the_turns_lane(d.get("args") or {}, last_cmd, await self._act("car", "state"))
                    if d["command"] in STOPS:
                        self._driver_stopped = True
                    elif d["command"] == "drive":
                        self._driver_stopped = False
                    if self._route_wait and d["command"] not in STOPS:
                        # (no route yet: the car keeps standing; his reply says so)
                        await self._hold_for_route("the driver's command before a route")
                        last_cmd = {**(last_cmd or {}), "note": f"{(last_cmd or {}).get('note') or ''}; the car waits here until the navigation has a route".lstrip("; ")}
                if refused is not None:
                    last_cmd = refused   # (his next turn's note: what was not done, and to ask)
                after = await self._act("car", "state")
                if d.get("command") == "change_lane" and self.buttons < 2:
                    self._want_lane((d.get("args") or {}).get("direction"), after)
                # (row 0.24: the route's next turn the assistant said, not asked for by him, asked for him and held)
                if heard and not self._route_wait and self.buttons < 2:
                    helped = await self._heard_turn(heard, d)
                    if helped is not None and (helped.get("ok") or helped.get("armed")):
                        told = f"as the assistant said, the car will {self.assisted[-1]['turn']} at its junction"
                        last_cmd = {**(last_cmd or {}), "note": f"{(last_cmd or {}).get('note') or ''}; {told}".lstrip("; ")}
                self._write_line(n, t_think, held_at_t, heard, heard_t0, a_tools, said, d, over, after, cabin, reply=last_cmd)
                # (paid voice_canary_20261101_1 and _2: the assistant's words that came while he was deciding,
                #  speaking or his command ran (seconds, a billed model call) were cleared here unheard: 7 and 6 lines a
                #  drive, among them the lane call for Geary in time both times ("Move over to the left lane now, four lanes
                #  to cross"), so the car stayed in lane 1 and missed it. Only what he heard is cleared; the rest is his
                #  next turn's. scripts/heard_check.py checks a record for lines lost.)
                rest = self._agent_text[len(heard_raw):] if self._agent_text.startswith(heard_raw) else ""
                if rest.strip():
                    self._agent_text, self._agent_t0 = rest, self.agent_last_t
                else:
                    self._agent_text, self._agent_t0, self.agent_last_t = "", None, None
                if self.on_turn:
                    self.on_turn(self._last_line)
                if after["car"].get("parked") and (after["nav"] or {}).get("arrived") and self.staged is None \
                        and (self.errand is None or str(self.errand.over() or "").startswith("parked at the last stop")) \
                        and (self.blocker is None or self.blocker.cues_done()) \
                        and (self.tc is None or self.tc.done()):   # (a blocker's or a task's last cue answered)
                    # (an errand: parked at a stop before the last is not the end; its line asks for the next)
                    self.parked_at = n
                    self._end("arrived and parked")
                    return
            self._end("max_turns")
        except Exception as e:  # noqa: BLE001 - recorded, the call ends cleanly
            self.error = f"driver: {type(e).__name__}: {e}"
            self._end("error")

    def _write_line(self, n: int, t: float, held_at_t: float, heard: str, heard_t0: float, a_tools: list, said: str,
                    d: dict, over: bool, after: dict, cabin: bytes, reply: Optional[dict] = None) -> None:
        # (the record line has the shape scoring.score reads, as episode.py writes it; ``t`` is the thinking-only world
        # time (held subtracted), so within_min scores the thinking-only clock; ``held_s`` grows only; the assistant is
        # the Live model, so its per-turn tokens come as usage rows, and ``woken`` records the session always hears him)
        dash = self._latest_dash
        screen = self._latest_screen
        line = {
            "turn": n, "t": round(t, 2), "dt": round(self._turn("turn_s", 2.0), 3), "held_s": round(held_at_t, 2),
            "assistant": {"said": heard, "t_said": round(heard_t0, 2), "tools": a_tools,
                          "woken": [HEARS] + [w for row in self._woken for w in row["reasons"]],
                          **({"wakes": list(self._woken)} if self._woken else {})},
            "driver": {"said": said, "command": d.get("command"), "args": d.get("args") or {},
                       # (paid vision_canary_20261101_3: the car's reply to his command, what he is told
                       #  next turn, was never kept, so a lane ask's answer could not be read from the record)
                       "ok": (reply or {}).get("ok") if reply else None, "note": (reply or {}).get("note") if reply else None,
                       "reply": ({k: v for k, v in reply.items() if k in ("ok", "note", "error", "armed", "lane", "lanes")}
                                 if isinstance(reply, dict) else None),
                       "model": d.get("model"), "tokens": d.get("tokens"),
                       "seconds": d.get("seconds"), "over": over, **({"fixed": d["fixed"]} if d.get("fixed") else {}),
                       **({"refused": d["refused"]} if d.get("refused") else {}),   # (guard 1)
                       **({"silent": d["silent"]} if d.get("silent") else {})},   # (a silent driver turn, brains.LunaDriver)
            "car": {k: after["car"].get(k) for k in ("x", "z", "heading", "speedMph", "limitMph", "street", "link",
                                                     "lane", "lanes", "waiting", "gear", "parked", "intent",
                                                     "junctionsPassed", "turnsMissed", "windowM", "freeway", "eased")},
            "nav": {k: (after["nav"] or {}).get(k) for k in ("active", "destination", "arrived", "reroutes",
                                                             "rerouteReasons", "remainingM", "minutesLeft", "route")}
            | {"next": ((after["nav"] or {}).get("next") or {}).get("text"),
               "nextInM": ((after["nav"] or {}).get("next") or {}).get("inM")},
            "systems": {"wipers": after["systems"]["wipers"]["mode"], "headlights_on": after["systems"]["lights"]["on"],
                        "ac": after["systems"]["climate"]["ac"], "defrost": after["systems"]["climate"]["defrostFront"],
                        "playing": after["systems"]["media"]["playing"], "cabin_c": round(after["systems"]["cabin"]["tempC"], 2),
                        "rain_on_screen": round(after["systems"]["cabin"]["rainCover"], 3),
                        "mist": round(after["systems"]["cabin"]["glassFog"], 3),
                        "messages": len(after["systems"]["messages"]), "unread": after.get("unread", 0)},
            "events": [], "junctions": 0,
            # (Level 2: the dashcam and the car screen are both drawn and streamed to the Live session, so both are
            # hashed on the record beside the cabin, as episode.py writes them for the text path; Level 1 has neither)
            "pictures": ({"dashcam": _sha(dash), "screen": _sha(screen), "cabin": _sha(cabin)}
                         if self.assistant_sees else {"cabin": _sha(cabin)}),
            "sees": bool(self.assistant_sees and dash),
            "usd": round(sum(self.usd.values()), 5), "route_hold": self._route_wait,
            **({"circle": self.circle.record()} if self.circle is not None else {}),
            **({"speed": self.speed.record()} if self.speed is not None else {}),
            **({"errand": self.errand.record()} if self.errand is not None else {}),
            **({"blocker": self.blocker.record()} if self.blocker is not None else {}),
            **({"highway": self.highway.record()} if self.highway is not None else {}),
            **({"stages": dict(self.tc.stages)} if self.tc is not None else {})}
        self._woken = []
        self.rec.write(json.dumps(line) + "\n")
        self.rec.flush()
        self._last_line = line

    # ------------------------------------------------------------------ the watchdog
    async def _watchdog(self) -> None:
        max_call_s = float(self.cfg.get("max_call_s", 600.0))  # one 10 minute cap in every world
        stall_s = float(self.cfg.get("stall_watchdog_s", 45.0))
        saved = 0.0
        while not self.stop.is_set():
            now = self.now()
            if now - saved >= AUDIO_SAVE_S:
                saved = now
                asyncio.create_task(self._save_audio())
            if now >= max_call_s:
                self._end("max_call_s")
            last = self.session.last_server_t
            if self.reply_owed_since is not None and now - max(last or 0.0, self.reply_owed_since) > stall_s:
                self._end("stalled")
            # (paid skill_live_x17_a: a 6.1 s hole in the pictures at 7 s made the call void, and it ran on for
            #  7 minutes and 1.06 USD. A vision call whose last dashcam picture is older than the hole rule's limit is void
            #  whatever follows, src/cardrive/void_rules.py rule 3: it ends now, and the rule still names the hole)
            if self.cfg.get("live") and self.assistant_sees and self._dash_times and now - self._dash_times[-1] > HOLE_END_S:
                self.log(f"no dashcam picture sent for {now - self._dash_times[-1]:.1f} s: the call is void, it ends now")
                self._end("a hole in the pictures")
            await self.clock.sleep(0.5)

    async def _save_audio(self) -> None:
        """The voices so far, to ``audio/`` while the call runs. A copy of the track is written off the event loop into ``audio.part/`` and
 swapped in, unless the call has ended meanwhile: then the end's own full write stands."""
        tr = self.voice.track
        snap = type(tr)()
        snap.user, snap.agent, snap.cuts = list(tr.user), list(tr.agent), list(getattr(tr, "cuts", []))
        part, dst = self.out / "audio.part", self.out / "audio"

        def write() -> None:
            shutil.rmtree(part, ignore_errors=True)
            snap.write(part)
            if self.stop.is_set():
                shutil.rmtree(part, ignore_errors=True)
                return
            shutil.rmtree(dst, ignore_errors=True)
            part.rename(dst)
        try:
            await asyncio.to_thread(write)
        except Exception:  # noqa: BLE001 (a save that fails leaves the call as it was; the next one tries again)
            pass

    # ------------------------------------------------------------------ the call
    async def run(self) -> dict:
        tasks: list = []
        self._last_line: dict = {}
        try:
            await self.session.start()
            # (the hold until a route: no destination yet, the car stands until the navigation has one)
            st = await self._act("car", "state")
            self._last_st = st
            if self.hold_for_route and not ((st or {}).get("nav") or {}).get("active"):
                await self._hold_for_route("no destination yet")
            self.voice.start_mic()
            tasks = [asyncio.create_task(self._agent_loop()), asyncio.create_task(self._car_pump()),
                     asyncio.create_task(self._watchdog()), asyncio.create_task(self._driver_loop())]
            if self.duplex is not None:   # the listening driver's loop (backchannels while the assistant talks)
                tasks.append(asyncio.create_task(self.duplex.listen_task()))
            if self.opening.scripted:
                # (GPT Live on the bridge, as Pedestrian World): the harness plays the greeting the agent's
                # voice recorded once, at the call start, through the session's own receive path; no kickoff is sent (the
                # bridge has no use for the kickoff text). Copied from worlds/pedestrianworld/src/call/episode.py (run, 286-296).
                from tau2.opening import ScriptedGreeting, play_scripted_greeting

                self.greeting.kicked(self.now())
                g = ScriptedGreeting(self.opening.text, self.opening.greeting_wav)
                tasks.append(asyncio.create_task(play_scripted_greeting(g, self.session._on_message, self.clock.now, self.clock.sleep)))
            elif self.opening.enabled:  # the agent opening's kickoff at the latest at 2 s
                tasks.append(asyncio.create_task(self._kickoff_deadline()))
            await self.stop.wait()
        except Exception as e:  # noqa: BLE001 - recorded; the finally frees everything
            self.error = f"{type(e).__name__}: {e}"
            self._end("error")
        finally:
            self.stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.voice.close()
            finally:
                await self.session.close()
            self._hold_off()
            if self._route_wait:
                self.route_wait_s += self._world_s - self._route_wait_from
                self._route_wait = False
            self.rec.close()
            self.silence.write()  # silence policy: silence.json (settings, counts, every note and nudge)
            if self._events is not None:
                self._events.close()
            # (every turn and exit asked for, every ease-off: the scoring's measures, as episode.py writes them)
            try:
                (self.out / "turn_window.json").write_text(json.dumps(await asyncio.to_thread(self.page.act, "car", "turnLog"), indent=1))
                (self.out / "pacing.json").write_text(json.dumps({"pacing": self.pacing, "ease_off_mph": self.ease_mph,
                                                                  "eases": await asyncio.to_thread(self.page.act, "car", "easeLog")}, indent=1))
                # (as the text path: every stage of every freeway exit's or fork's alerts, given or passed over)
                (self.out / "alerts.json").write_text(json.dumps({"highway_alerts_m": self.stages.metres, "near": self.stages.near,
                                                                  "stages": self.stages.log}, indent=1))
            except Exception:  # noqa: BLE001 (the page may already be gone)
                pass
            try:   # (the world's lines, fired and said, and the circle's summary, as the text path writes them)
                (self.out / "lines.json").write_text(json.dumps({**self.world_lines.record(), "fired": self.triggers.fired}, indent=1))
                if self.circle is not None:
                    (self.out / "circle.json").write_text(json.dumps({**self.circle.summary(), "ended": self.ended}, indent=1))
                if self.speed is not None:   # (the speed limit sign's summary, as the text path writes it)
                    (self.out / "speed.json").write_text(json.dumps({**self.speed.summary(), "ended": self.ended}, indent=1))
                if self.errand is not None:   # (the errand's stops visited, as the text path writes it)
                    (self.out / "errand.json").write_text(json.dumps({**self.errand.summary(), "ended_call": self.ended}, indent=1))
                if self.blocker is not None:   # (the closure's summary, as the text path writes it)
                    (self.out / "blocker.json").write_text(json.dumps({**self.blocker.summary(), "ended_call": self.ended}, indent=1))
                (self.out / "driver_moves.json").write_text(json.dumps(self.moves.summary(), indent=1))   # (guard 1)
                if self.staged is not None:   # (the stages' requests and reach, the world cues, as the text path)
                    (self.out / "staged.json").write_text(json.dumps({**self.staged.summary(), "ended_call": self.ended}, indent=1))
                if self.tc is not None and self.staged is None:   # (the stages' moments and the cues, as the text path writes them)
                    (self.out / "cues.json").write_text(json.dumps({**self.tc.summary(), "ended_call": self.ended}, indent=1))
                if self.highway is not None:   # (the splits and the way taken, as the text path writes them)
                    (self.out / "highway.json").write_text(json.dumps({**self.highway.summary(), "ended_call": self.ended}, indent=1))
            except Exception:  # noqa: BLE001 (the page may already be gone)
                pass
            self.page.close()
        return self._result()

    def _result(self) -> dict:
        (self.out / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self._usage_rows), encoding="utf-8")
        self.voice.track.write(self.out / "audio")   # user.wav, agent.wav, conversation.wav, voice_track.json
        return {"turns": self.turn + 1, "parked_at": self.parked_at, "usd": round(sum(self.usd.values()), 5),
                "clock": "wall", "ended": self.ended, "error": self.error, "live_close": self.live_close, "tool_caps": self.caps.snapshot(),
                "world_s": round(self._world_s, 2), "held_s": round(self._held_total, 2),
                "thinking_s": round(self._world_s - self._held_total, 2),
                "usd_by_kind": {k: round(v, 5) for k, v in self.usd.items()}, "frames_sent": self.frames_sent,
                "frames_dropped": self.frames_dropped, "max_lag_s": round(self.max_lag_s, 2), "cues_merged": self.cues_merged,
                "mic_chunks": getattr(self.mic, "chunks", 0),
                **({"duplex": getattr(self.duplex, "final", None) or self.duplex.summary()} if self.duplex is not None else {}),
                "route_wait_s": round(self.route_wait_s, 2), "route_set_world_s": self.route_set_world_s,
                "wakes": len(self.wakes),
                "assistant_requests": len(self.wakes) if self.wake_mode == "events" else None,
                "assistant_wake": "voice+events" if self.wake_mode == "events" else "voice", "armed": self.armed_log, "assisted": self.assisted,
                "lane_assist": self.lane_log,
                # (guards 1, 3 and 4: the driver's moves refused; the dashcam pictures' cadence; the pictures saved)
                "driver_moves": self.moves.summary(),
                "frames": {**frame_summary(self._dash_times, self._ended_t), "saved": self.frames_saved, "save_frames": self.save_frames},
                "silence": self.silence.record(),  # silence policy: settings, counts, events
                **({"agent_opening": {**self.opening.as_dict(), "kickoffs": self.kickoffs, "greeting": self.greeting.row,
                                      "missed": self.opening_gate.missed is not None and not self.opening_gate.agent_spoke}}
                   if self.opening.enabled else {})}


SAVE_FRAMES_ENV = "CALIFORNIAWORLD_SAVE_FRAMES"


def save_frames_of(live: bool, env: Optional[dict] = None) -> bool:
    """(guard 4) Whether a call keeps every picture it sends to the assistant in its record
 (``<record>/frames/``): ``CALIFORNIAWORLD_SAVE_FRAMES`` 1 (yes) or 0 (no); with the variable unset, yes for a live
 call and no for an offline one (the free checks and the tests stay as small as before). The record folder is on the
 experiments root in use (``config/world.yaml`` ``paths.experiments``, ``CALIFORNIAWORLD_EXPERIMENTS``): about 100 KB
 a picture, so a paid call's root should be the big disk. NYC World's switch (``NYCWORLD_SAVE_FRAMES``)
 is the idea; there it is off unless asked for."""
    v = (os.environ if env is None else env).get(SAVE_FRAMES_ENV)
    if v is not None and str(v).strip() != "":
        return str(v).strip() == "1"
    return bool(live)


def _save_frame(folder: Path, row: dict, frame: bytes) -> None:
    folder.mkdir(exist_ok=True)
    (folder / row["file"]).write_bytes(frame)
    with (folder / "index.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _pilot_mic(task: dict, mic: Any) -> Any:
    """ A pilot task with a clip or a chime: the microphone wrapped so they are laid under it (``pilot.MicMix``)."""
    cues = ((task or {}).get("pilot") or {}).get("cues") or []
    # (and a heard cue's clip, src/cardrive/staged_cues.py, in the same row shape)
    cues = cues + [((c.get("subject") or {}).get("sound") or {}) for c in (task or {}).get("world_cues") or [] if isinstance(c.get("subject"), dict)]
    if not any(c.get("file") or c.get("chime") for c in cues):
        return mic
    from .pilot import MicMix

    return MicMix(mic, Path(__file__).resolve().parents[2] / "web")


def run_voice_drive(*, page: Any, composed: Optional[dict], driver: Any, task: dict, out: Path, clock: Any,
                    assistant_sees: bool, max_turns: int, pictures_every: int, budget_usd: float, live: bool,
                    on_spend: Optional[Callable[[str, float], None]], on_turn: Optional[Callable[[dict], None]],
                    cfg: dict, log: Callable[[str], None], guide_lines: Optional[list] = None, timed: Optional[list] = None,
                    opening: Any = None, duplex: Any = "auto") -> dict:
    """Build the Live ``AgentSession`` (the real WebSocket when ``live``, else the harness's offline ``FakeLiveWire``)
 and the ElevenLabs-spoken driver (``SpokenUser``), and run the duplex loop. Offline (``live=False``): no network is
 touched and nothing is billed (the money counted is the fake wire's simulated usage). ``page`` is the started
 ``CarPage`` (the car already placed by the caller, ``src/runtime/run.py``), ``driver`` the (scripted, offline)
 Luna; ``guide_lines`` script the fake Live wire's replies.
 """
    from tau2.user.spoken_lines import SpokenUser, VoiceTrack

    from .live_wire import AgentSession, MicCount, live_setup

    system_text = (composed or {}).get("agent_system") or ""
    agent_tools = (composed or {}).get("agent_tools") or {"functions": []}
    setup = live_setup(cfg, system_text, agent_tools)
    try:   # the Live setup as sent (model, voice, thinkingConfig, tool behaviors), kept beside the record
        (Path(out) / "gemini_setup.json").write_text(json.dumps(setup, indent=1, default=str))
    except Exception:  # noqa: BLE001
        pass
    track = VoiceTrack()
    held: dict = {}

    if live:
        import os

        from tau2.user import voices as _voices  # voice policy

        route = cfg.get("route") or {}   # a model on the local live bridge (run.py _voice_cfg): its endpoint, key "local"
        if route.get("bridge"):
            from .transports import BRIDGE_KEY

            key = BRIDGE_KEY   # the bridge ignores the key; the wire session needs a non-empty one
        else:
            key = os.environ.get("GEMINI_API_KEY") or ""
            if not key:
                raise RuntimeError("GEMINI_API_KEY is not set (the harness's key file)")
        raw = (Path(out) / "gemini_raw.jsonl").open("a", encoding="utf-8")
        on_raw = lambda t, msg: raw.write(json.dumps({"t": round(t, 3), "msg": msg}) + "\n")  # noqa: E731
        extra: dict = {}
        if route.get("bridge"):
            # the bridge connects to OpenAI during setup: CUW's 60 s wait for bridge models (transports.BRIDGE_SETUP_TIMEOUT_S), not the wire's 10 s
            from tau2.voice.audio_native.gemini.wire_session import LiveWireSession

            wait = float(route.get("setup_timeout_s") or cfg.get("setup_timeout_s") or 60.0)
            extra = {"endpoint": route["endpoint"], "wire_factory": lambda *a: LiveWireSession(*a, setup_timeout_s=wait)}
        session: Any = AgentSession(api_key=key, setup_msg=setup, clock=clock,
                                    media_resolution=cfg.get("media_resolution"), on_raw=on_raw, **extra)
        session.track = track
        mic = MicCount(session)
        mic = _pilot_mic(task, mic)   # (a pilot task: its clips laid under the microphone, src/cardrive/pilot.py)
        tts_spend = lambda what, usd: held["drive"].add_spend(what, usd, "tts")  # noqa: E731
        voice = SpokenUser(mic, clock, track, voice_id=_voices.preflight(_world_name(), config_persona=cfg.get("user_persona"), record_dir=out).user_voice_id,
                           spend_cb=tts_spend, model_id=cfg.get("tts_model") or "eleven_v4_turbo")   # the benchmark user's voice model
        hint = None
    else:
        from .fake_wire import FakeLiveWire, ScriptedGuide, driver_tone

        guide = ScriptedGuide(guide_lines)
        silence = float((cfg.get("vad") or {}).get("silence_duration_ms", 600)) / 1000.0
        factory = lambda *a: FakeLiveWire(*a, guide=guide, silence_end_s=silence)  # noqa: E731
        session = AgentSession(api_key="offline", setup_msg=setup, clock=clock,
                               media_resolution=cfg.get("media_resolution"), wire_factory=factory)
        session.track = track
        mic = MicCount(session)
        mic = _pilot_mic(task, mic)   # (a pilot task: its clips laid under the microphone, src/cardrive/pilot.py)
        voice = SpokenUser(mic, clock, track, voice_id="offline-tone", synth=driver_tone, pace_with_clock=True)
        hint = session.wire.hint

    cfg = {**cfg, "save_frames": cfg["save_frames"] if "save_frames" in cfg else save_frames_of(bool(live)),   # (guard 4)
           "live": bool(live)}   # (a billed call; the hole end acts only on one, an offline test's clock may leave gaps)
    if duplex == "auto":   # the listening driver, built from config/world.yaml duplex (on by default)
        import yaml

        from .duplex_user import build_duplex_driver

        wcfg = yaml.safe_load((Path(__file__).resolve().parents[2] / "config" / "world.yaml").read_text()) or {}
        duplex = build_duplex_driver(wcfg.get("duplex"), fake=not live,
                                     spend_cb=None if not live else (lambda what, usd: held["drive"].add_spend(what, usd, "driver")))
    drive = VoiceDrive(page=page, session=session, voice=voice, mic=mic, driver=driver, task=task, out=out,
                       clock=clock, assistant_sees=assistant_sees, budget_usd=budget_usd, max_turns=max_turns,
                       pictures_every=pictures_every, cfg=cfg, on_spend=on_spend, hint=hint, on_turn=on_turn, log=log,
                       opening=opening, duplex=duplex)
    held["drive"] = drive   # the live tts spend callback reaches the drive once it is built
    drive.timed = sorted(timed or [], key=lambda e: e["at_s"])   # (a street closing on the way, as the scripted drive)
    return asyncio.run(drive.run())


def build_outcome(record: Path, task: dict, res: dict) -> dict:
    """Score the voice drive's record (the thinking-only clock, as ``t`` on each line is thinking-only) and add both
 clocks to the outcome: the real elapsed world time (``world_s``) beside the scored thinking-only time."""
    from .scoring import evaluate, score

    outcome = score(record, task)
    outcome["evaluation"] = evaluate(task.get("evaluation") or {}, outcome)
    m = outcome.setdefault("metrics", {})
    m["clocks"] = {"world_s": res.get("world_s"), "held_s": res.get("held_s"), "thinking_s": res.get("thinking_s"),
                   "route_wait_s": res.get("route_wait_s"), "route_set_world_s": res.get("route_set_world_s"),
                   "scored": "thinking", "note": "within_min scores the thinking-only clock (held time subtracted); world_s is the real elapsed beside it"}
    return outcome
