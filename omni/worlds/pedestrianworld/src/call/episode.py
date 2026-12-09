# one Pedestrian world call as it runs: the Live session, the user's voice and moves, the city on the call's clock, the glasses frames with the HUD, the stops, the cues, the silence rule and the record
"""``Episode.run`` plays one call and writes its record.

In plain words: four loops run side by side on one clock. The city loop moves the 3D city on in ticks of 1/24 s to
keep up with the call's clock, and once a second it takes the glasses picture, paints the HUD on it and sends it to
the assistant (the user simulator keeps the clean picture). The reader takes what the assistant says and the tools it
calls. The user loop decides when the user speaks or moves (the task's fixed lines at their moments, the line model
otherwise, the silence rule's notes and nudges). The stop check, once a second, sees whether the walker stands at
the right door on the right side with the assistant having said so, and moves the plot on.

Everything is written as it happens (``record/``): ``transcript.jsonl``, ``events.jsonl``, ``tool_calls.jsonl``,
``sent.jsonl`` (each frame sent, with what the HUD drew), ``track.jsonl`` (the walker and the crowd's digest every
tick), ``ops.jsonl`` (every change made to the city, with its tick, for the replay), ``user_decisions.jsonl``,
``gemini_raw.jsonl``, ``frames/`` and ``frames_clean/``, ``voice/``, ``silence.json``, ``voices.json``, then
``outcome.json`` and the scores (``stages.json``, ``src/call/scoring.py``).
"""
from __future__ import annotations

import asyncio
import json
import math
import queue
import re
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from tau2.user.listening import _FILLER_ONLY  # a bare filler line is silence
from typing import Any, Optional

import numpy as np

from pedestrianworld.call import cue_moment as CM   # merge
from pedestrianworld.call import walker_rules as WR   # merge
from tau2.user import silence as S

TICK_HZ = 24
GOODBYE_WAIT_S = 10.0     # after the user's goodbye, the call ends at the assistant's goodbye or this long after
CLAIM_BEFORE_S, CLAIM_AFTER_S = 15.0, 10.0
RECHECK_S = 2.0           # a failed door check is made once more this long after
NEAR_DOOR_M = 15.0        # a failed check this near the door asks for the last metres
NEAR_DOOR_LINES = ("I'm still not at the {kind} door. Which way exactly?", "I can't see the {kind} door from here. Which way should I go?")
# (review F3 and Q1 option A) at every reportable walk end the user says a short fixed line, queued like the
# other plot lines, so the assistant always learns that the walker stopped and gets a turn; no prompt change
WALK_END_LINES = {"corner": "Okay, I'm at the corner.", "crossed": "Okay, I'm across.",
                  "barrier": "There's a barrier here, the sidewalk is closed.", "blocked": "I can't go any further this way.",
                  "end": "I can't go any further this way.", "held": "I can't go any further this way.",
                  "walked": "Okay, I've walked about that far.", "steps": "Okay."}
from pedestrianworld.call.gate import (  # noqa: F401 the gate's rules, moved to src/call/gate.py
    STOP_NOW,
    CONTROLS,
    GO_WORD,
    GOODBYE_LINE,
    LOOK_RX,
    NUM_WORDS,
    MULTI_RX,
    UNTIL_RX,
    ORD_WORDS,
    FAR_STOP,
    CORNER_NAME_M,
    IN_PLACE,
    NO_WALK,
    GO_ON,
    STOP_WORD,
    COND_STOP_OR_GO,
    NO_CROSS,
    CROSS_SAID,
    CONFIRM_Q,
    NOT_SEEN,
    CHECK_IN_WAY,
    _IMPERATIVE,
    _SELF,
    _far_stop_last,
    _no_walk_last,
    _claims_at,
    _ord,
    moves_said,
    told_to_move,
    stop_now,
    STREET_NAMED,
    turn_sides,
)


# no-vision baseline: DWO_AGENT_PROMPT_MODE=no_vision, no frame reaches the agent, card cues are not fired
_NO_VISION = __import__("os").environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision"

class Jsonl:
    """Appends JSON lines from any thread; flushed on every row (a crash keeps everything written)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.f = self.path.open("a", encoding="utf-8")
        self.lock = threading.Lock()

    def __call__(self, row: dict) -> None:
        with self.lock:
            self.f.write(json.dumps(row, default=_jsonable) + "\n")
            self.f.flush()

    def close(self) -> None:
        with self.lock:
            self.f.close()


def _jsonable(x: Any) -> Any:
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    if isinstance(x, bytes):
        return f"<{len(x)} bytes>"
    return str(x)


class StreetMic:
    """What the user's microphone writes to: forwards audio to the Live wire, with a street sound mixed in while one
 plays (cue A2), and keeps each send's clock stamp."""

    def __init__(self, wire: Any, clock: Any) -> None:
        self.wire, self.clock = wire, clock
        self.sent_t: list = []
        self._mix = np.zeros(0, np.float32)
        self.lock = threading.Lock()

    def play(self, pcm16k: np.ndarray) -> None:
        with self.lock:
            a = pcm16k.astype(np.float32)
            n = max(len(a), len(self._mix))
            out = np.zeros(n, np.float32)
            out[: len(self._mix)] += self._mix
            out[: len(a)] += a
            self._mix = out

    def hint(self, text: str) -> None:
        if hasattr(self.wire, "hint"):
            self.wire.hint(text)

    async def send_audio(self, pcm: bytes) -> float:
        self.sent_t.append(self.clock.now())
        with self.lock:
            if len(self._mix):
                a = np.frombuffer(pcm, "<i2").astype(np.float32)
                k = min(len(a), len(self._mix))
                a[:k] += self._mix[:k]
                self._mix = self._mix[k:]
                pcm = np.clip(a, -32768, 32767).astype("<i2").tobytes()
        return await self.wire.send_audio(pcm)


@dataclass
class Leg:
    k: int
    t_request: float
    deadline: float
    arrived_t: Optional[float] = None
    failed_t: Optional[float] = None
    not_here_said: bool = False
    still_said: bool = False
    still_n: int = 0     # check-ins said this request (at most two, as Smart home world)
    checks: int = 0                      # failed door checks
    stop_checked: bool = False           # this stop (the walker standing) has had its check
    claims_checked: set = field(default_factory=set)
    recheck_at: Optional[float] = None
    near_lines: int = 0
    near_line: Optional[str] = None      # the latest near-door line said, his check-ins become it


class Episode:
    def __init__(self, *, task: Any, city: Any, routes: Any, walker: Any, tools: Any, hud: Any, streets: Any, session: Any,
                 voice: Any, mic: StreetMic, user: Any, plot: Any, clock: Any, rec_dir: Path, cfg: dict, spend: Any,
                 fake: bool, opening: Any, caps: Any, assistant: Any = None, sounds: Optional[dict] = None,
                 user_tools: Optional[list] = None, stop_usd: Optional[float] = None, duplex: Any = None) -> None:
        self.task, self.city, self.routes, self.walker, self.tools, self.hud, self.streets = task, city, routes, walker, tools, hud, streets
        # ped_e15: the walker asks what is in front before it calls a turn a repeat (walker.turn)
        from pedestrianworld.call import ahead as _AH
        self.walker.ahead = lambda x_, z_, h_: _AH.what_is_ahead(getattr(self.hud, "city", None), x_, z_, h_)
        self.session, self.voice, self.mic, self.user, self.plot, self.clock = session, voice, mic, user, plot, clock
        self.rec = Path(rec_dir)
        self.cfg, self.spend, self.fake, self.opening, self.caps = cfg, spend, fake, opening, caps
        self.assistant = assistant
        self.stop_usd = stop_usd
        self.sounds = sounds or {}
        for d in ("frames", "frames_clean"):
            (self.rec / d).mkdir(parents=True, exist_ok=True)
        self.w_transcript = Jsonl(self.rec / "transcript.jsonl")
        self.w_events = Jsonl(self.rec / "events.jsonl")
        self.w_tools = Jsonl(self.rec / "tool_calls.jsonl")
        self.w_sent = Jsonl(self.rec / "sent.jsonl")
        self.w_track = Jsonl(self.rec / "track.jsonl")
        self.w_raw = Jsonl(self.rec / "gemini_raw.jsonl")
        self.silence = S.SilenceClock(world="pedestrianworld", scene="the street", agent="the assistant",
                                      example="Hello? Are you still there?", tools_visible=False)
        from tau2.opening import GreetingTracker, UserOpeningGate

        self.gate = UserOpeningGate(opening)
        self.greeting = GreetingTracker(expected=opening.text, source="scripted" if opening.scripted else "agent")
        from tau2.worlds.call_caps import call_cap_s

        self.max_call_s = float(cfg.get("max_call_s") or call_cap_s("pedestrianworld"))
        self.warm = int(cfg.get("warmup_ticks") or 72)
        self.user_gap_s = float(cfg.get("user_gap_s") or 1.0)
        self.user_self_gap_s = float(cfg.get("user_self_gap_s") or 0.0)   # his next line starts no sooner than this after his own last line ended (0 is off)
        self.stall_s = float(cfg.get("stall_watchdog_s") or 45.0)
        # state
        self.end_reason: Optional[str] = None
        self.end_detail: Optional[str] = None
        self.end_t: Optional[float] = None
        self.fatal = False
        self.agent_text = ""            # the assistant's turn in progress
        self.agent_t0: Optional[float] = None
        self.last_agent_turn = ""       # the last finished turn, for the user's reply
        self.last_agent_end: Optional[float] = None
        self.reply_owed = False         # an assistant turn the user has not answered
        self.agent_speaking = False
        self.agent_lines: list = []     # [(t, text)] sentences, for the claims and the scorer
        self.user_notes: list = []      # world notes waiting for the user
        self.stage_k: Optional[int] = None
        self.legs: list = []
        self.done_all = False
        self.goodbye_t: Optional[float] = None
        self.cards: list = []           # cards showing: {id, t, t_end, ...}
        self.cue_fired: dict = {}
        self.moment_state: dict = {}   # merge: cue moments missed (src/call/cue_moment.py)
        self.frames_sent = 0
        self.frames_kept = 0          # no-vision: frames drawn but not sent
        self.no_vision_skipped: set = set()   # no-vision: card cues never fired
        self.last_frame_clean: Optional[bytes] = None
        self.last_server_t = 0.0
        self.pending_calls = 0
        self.still_since: Optional[float] = None
        self.last_xz: Optional[tuple] = None
        self.usd_agent = 0.0
        # block motion: the user walks from intersection to intersection only
        # merge : corner to corner is the world's one street
        # mode, for every task: the user walks to the next corner or the destination door, never a free walk or a walk on. Kept
        # as a constant for the text call; the task flag `block_motion` and `calibration_block_motion` are gone.
        self.block_motion: bool = True
        if task.stages:
            try:
                self.walker.door_xz = tuple(self.task.place(task.stages[0].stop).door)
            except Exception:  # noqa: BLE001
                pass
        self.move_told: bool = False   # no turn of the assistant has told the user to move yet
        self.moves_allowed_after: float = -1.0   # an assistant line after the user's last move allows the next
        self.last_move_t: float = -1.0
        self.opening_t: Optional[float] = None
        self.t_world0: Optional[float] = None
        self.refused_move_attempts = 0
        self.followups = 0              # decisions right after a move, so "turn left and walk" can be two tool calls
        self.followup_due = False
        self.frame_errors = 0
        self._frame_task: Any = None
        self.arrivals: list = []        # {t, side} of each stop that counted, for the HUD's arrived badge
        self._arrival_stop_said = False # this assistant turn has already stopped the walker on a claim
        if assistant is not None:
            assistant.h = self
        # the listening walker (src/call/duplex_user.py, config/world.yaml duplex): backchannels while the
        # assistant talks; attached before the reader runs, so it sees every Live event and takes the microphone lock
        self.user_deciding = False   # a line of his is being decided or said (the listener's line_pending)
        self.duplex = duplex
        if duplex is not None:
            duplex.attach(self)

    # ------------------------------------------------------------------ helpers for the stand-in and the plot
    def now(self) -> float:
        return self.clock.now()

    def event(self, kind: str, **row: Any) -> dict:
        r = {"t": round(self.now(), 3), "kind": kind, "tick": self.city.tick, **row}
        self.w_events(r)
        return r

    def card_up(self, cid: Optional[str]) -> bool:
        t = self.now()
        return any(c["id"] == cid and c["t"] <= t < c["t_end"] for c in self.cards)

    def agent_quiet(self, now: float) -> bool:
        return not self.agent_speaking and now >= (self.session.play_end or 0.0) + 0.3 and self.pending_calls == 0 and not getattr(self.session, "in_progress", False)   # IN_PROGRESS: busy

    def user_busy(self, now: float) -> bool:
        return bool(getattr(self.voice, "speaking", False))

    def right_side(self, st: Any, xz: tuple) -> bool:
        if getattr(st, "type", "") == "via":
            return True   # the waypoint stage: either pavement of the waypoint street counts
        place = self.task.place(st.stop)
        want = self.streets.side(place.frontage, *place.door)
        got = self.streets.side(place.frontage, *xz)
        return bool(want and got and want[0] == got[0])

    # ------------------------------------------------------------------ the run
    async def run(self) -> dict:
        t_wall0 = time.time()
        tasks = []
        try:
            setup = await self.session.start()
            self.event("session_open", **setup)
            self.voice.start_mic()
            from tau2.opening import ScriptedGreeting, kickoff_message, play_scripted_greeting

            if self.opening.scripted:
                self.greeting.kicked(self.now())
                g = ScriptedGreeting(self.opening.text, self.opening.greeting_wav)
                tasks.append(asyncio.create_task(play_scripted_greeting(g, self.session._on_message, self.clock.now, self.clock.sleep)))
            tasks += [asyncio.create_task(self._reader()), asyncio.create_task(self._world()), asyncio.create_task(self._user_loop())]
            if self.duplex is not None:
                tasks.append(asyncio.create_task(self.duplex.listen_task()))
            if self.assistant is not None:
                tasks.append(asyncio.create_task(self._drive()))
            if not self.opening.scripted and self.opening.enabled:
                tasks.append(asyncio.create_task(self._kickoff(kickoff_message(self.opening))))
            while self.end_reason is None:
                await asyncio.sleep(0.1)
                for t in tasks:
                    if t.done() and t.exception() is not None and self.end_reason is None:
                        e = t.exception()
                        self._end("harness_error", f"{type(e).__name__}: {e}", fatal=True)
                        self.event("harness_error", error="".join(traceback.format_exception(e))[-3000:])
        except Exception as e:  # noqa: BLE001 - our side failed: the call is VOID
            self._end("harness_error", f"{type(e).__name__}: {e}", fatal=True)
            self.event("harness_error", error=traceback.format_exc()[-3000:])
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.voice.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                await self.session.close()
            except Exception:  # noqa: BLE001
                pass
        return self._finish(time.time() - t_wall0)

    def _end(self, reason: str, detail: Optional[str] = None, fatal: bool = False) -> None:
        if self.end_reason is None:
            self.end_reason, self.end_detail, self.end_t = reason, detail, self.now()
            self.fatal = self.fatal or fatal
            self.event("call_end", reason=reason, detail=detail, fatal=fatal)

    async def _kickoff(self, msg: dict) -> None:
        t0 = self.now()
        while self.frames_sent == 0 and self.now() - t0 < 2.0:
            await asyncio.sleep(0.05)
        await self.session.send_kickoff(msg)
        self.greeting.kicked(self.now())
        self.event("kickoff")

    # ------------------------------------------------------------------ the assistant's side
    async def _reader(self) -> None:
        from pedestrianworld.call.transports import OtherEvent, SessionClosed, TextChunk, ToolCallBatch, TurnComplete, Usage, live_usage_usd

        while self.end_reason is None:
            ev = await self.session.next_event(0.2)
            now = self.now()
            if ev is None:
                if self.reply_owed is False and (self.pending_calls or getattr(self.session, "in_progress", False)) and now - self.last_server_t > self.stall_s:
                    self._end("stall", f"no server message for {self.stall_s:.0f} s with a tool reply owed")
                continue
            self.last_server_t = now
            if isinstance(ev, TextChunk):
                if ev.source in ("text", "transcript"):
                    if not self.agent_speaking:
                        self.agent_speaking, self.agent_t0 = True, ev.t
                        self.silence.speaking("agent", True, ev.t)
                    if self.agent_text and self.agent_text[-1] in ".!?" and not ev.text[:1].isspace():
                        self.agent_text += " "   # (two generations in one turn: Gemini's transcript has no space between)
                    self.agent_text += ev.text
                    self.greeting.text(ev.text)
                    if (self.walker.walking and self.plot.opening_said and not getattr(self, "_stop_now_said", False)
                            and (stop_now(self.agent_text) or (self.user.kind == "stand_in" and re.search(r"\bstop\b", ev.text, re.I)))):
                        self._stop_now_said = True
                        # (offline stand-in only: at the call's 5 m/s a reply after the turn overshot every door)
                        # the stand-in stops as soon as it hears "stop", as a person does
                        await asyncio.to_thread(self.walker.stop)
                        self.last_move_t = self.now()
                        self.event("user_move", move="stop", args={}, ok=True, text="You stopped.", reflex="stop_now")
                    # merge: no arrival reflex: only the destination, a corner or "stop" stops the walker (the claim is a language item)
                    self.gate.heard_agent()
                elif ev.source == "input_transcript":
                    self.event("agent_heard", text=ev.text)
            elif isinstance(ev, OtherEvent):
                if ev.kind == "audio":
                    self.gate.heard_agent()
                    self.greeting.audio(ev.t)
                    if not self.agent_speaking:
                        self.agent_speaking, self.agent_t0 = True, ev.t
                        self.silence.speaking("agent", True, ev.t)
                elif ev.kind == "interrupted":
                    self.event("agent_interrupted")
                elif ev.kind == "goAway":
                    self.event("go_away", **(ev.data or {}))
            elif isinstance(ev, ToolCallBatch):
                await self._tool_calls(ev)
            elif isinstance(ev, TurnComplete):
                self._agent_turn_end(ev.t)
            elif isinstance(ev, Usage):
                usd = live_usage_usd(ev.usage, self.session.prices)
                self.usd_agent += usd
                if self.spend is not None:
                    self.spend.add(self.session.spend_tag, usd)
                    if self.stop_usd and self.spend.total > self.stop_usd:
                        self._end("spend_stop", f"void: our spend stop at {self.stop_usd} USD ({self.spend.total:.2f} USD)")
            elif isinstance(ev, SessionClosed):
                code = (ev.info or {}).get("code")
                by = (ev.info or {}).get("by")
                if by == "server" and self.end_reason is None:
                    # merge : provider neutral, Gemini's 1006 and 1011 and GPT Live's error event, dropped socket and 5xx are VOID (src/call/void_rules.py)
                    from pedestrianworld.call import void_rules as VR

                    self.live_close = dict(ev.info or {})
                    self._end(f"server_closed_{code}", str(ev.info), fatal=bool(VR.close_rule(ev.info)["void"]))

    def _agent_turn_end(self, t: float) -> None:
        text = re.sub(r"\s+", " ", self.agent_text).strip()
        t1 = max(t, float(self.session.play_end or t))
        if text:
            self.w_transcript({"t0": round(self.agent_t0 if self.agent_t0 is not None else t, 3), "t1": round(t1, 3), "speaker": "agent", "text": text})
            for sent in re.split(r"(?<=[.!?])\s+", text):
                if sent.strip():
                    self.agent_lines.append((round(t1, 3), sent.strip()))
            if told_to_move(text):
                self.move_told = True   # the user has been told a move at least once
            self.user.heard(text)
            self.plot.heard_agent(t1)
            # p1r_h2: "Go straight ahead and stop at the corner, and we'll get our bearings from" | "there." came as
            # two turns 0.4 s apart; the move gate read only "there." and refused 125 walks. A turn that follows the previous one within
            # 3 s with no user line between is the same turn for the user's reply and the move gate.
            prev_end = self.last_agent_end
            t0_ = self.agent_t0 if self.agent_t0 is not None else t
            joined = (self.last_agent_turn and prev_end is not None and t0_ - prev_end <= 3.0
                      and getattr(self, "_user_spoke_t", -1.0) < prev_end)
            self.last_agent_turn, self.last_agent_end = ((self.last_agent_turn + " " + text) if joined else text), t1
            if not joined:
                self.last_agent_t0 = t0_   # ped_m01: when the latest turn began (the far-kerb rule)
            if getattr(self, "_multi", None) and not joined and (STOP_WORD.search(text) or (told_to_move(text) and not MULTI_RX.search(text) and not UNTIL_RX.search(text))):
                self._multi = None   # a new move or a stop ends the multi-block walk
            self.reply_owed = True
            self.moves_allowed_after = t1
            from pedestrianworld.call.task import GUIDING

            if GUIDING.search(text) and self.plot.guided_t is None:
                self.plot.guided_t = t1
        row = self.greeting.finish(t1, text=text) if not self.greeting.done else None
        if row:
            self.event("agent_greeting", **row)
        self.agent_text, self.agent_t0 = "", None
        self._arrival_stop_said = False
        self._stop_now_said = False
        if text:
            pass
        self.agent_speaking = False
        self.silence.speaking("agent", False, t1)

    async def _tool_calls(self, ev: Any) -> None:
        from tau2.worlds.tool_caps import END, REFUSE, refusal_text

        responses = []
        self.silence.tool_running(True, ev.t)
        for c in ev.calls:
            verdict = self.caps.admit(c["name"], ev.t)
            if verdict == END:
                self._end("tool_cap", f"{c['name']} past the overall cap")
                result = {"error": "the call has reached its tool-call limit"}
            elif verdict == REFUSE:
                result = {"error": refusal_text(c["name"], self.caps.limits.limit_for(c["name"]))}
            else:
                try:
                    result = await asyncio.to_thread(self.tools.call, c["name"], dict(c.get("args") or {}), self.now())
                except Exception as e:  # noqa: BLE001
                    result = {"error": f"{type(e).__name__}"}
                    self.event("tool_error", name=c["name"], error=traceback.format_exc()[-1500:])
            t_reply = self.now()
            self.w_tools({"t": round(ev.t, 3), "t_reply": round(t_reply, 3), "tick": self.city.tick, "id": c["id"], "name": c["name"],
                          "args": c.get("args") or {}, "result": result, "cap": verdict})
            if c["name"] == "get_directions" and self.tools.route is not None and result.get("route"):
                r = self.tools.route
                self.event("route_set", to=r["to"], pts=r["pts"], turns=r["turns"], metres=r["metres"], steps=r["steps"], route_t=r["t"])
                if self.plot.guided_t is None:
                    self.plot.guided_t = t_reply
            if c["name"] == "send_message" and result.get("sent"):
                self.event("message_sent", to=result.get("to"), text=(c.get("args") or {}).get("text"))
            responses.append({"id": c["id"], "name": c["name"], "result": result})
        self.silence.tool_running(False, self.now())
        if self.end_reason is None or self.end_reason == "tool_cap":
            try:
                await self.session.send_tool_responses(responses)
            except ConnectionError:
                pass

    async def _drive(self) -> None:
        """The offline perfect stand-in's own turns (navigation, the card), from the privileged view."""
        while self.end_reason is None:
            await asyncio.sleep(0.25)
            steps = self.assistant.drive(self.now())
            if steps:
                self.session.wire.cue_steps(steps)

    # ------------------------------------------------------------------ the city
    async def _world(self) -> None:
        loop = asyncio.get_running_loop()
        from concurrent.futures import ThreadPoolExecutor

        pool = ThreadPoolExecutor(max_workers=2)
        next_frame = self.warm + 1       # the first frame right away, then one a second
        fps = float(self.cfg.get("video_fps") or 1.0)
        every = int(round(TICK_HZ / fps))
        last_check = -1.0
        while self.end_reason is None:
            now = self.now()
            if now >= self.max_call_s:
                self._end("max_call_s", f"the {self.max_call_s:.0f} s call cap")
                break
            target = self.warm + int(now * TICK_HZ)
            n = min(48, target - self.city.tick)
            if n <= 0:
                await asyncio.sleep(0.02)
                continue
            base = self.city.tick
            if next_frame <= base:
                # (an earlier run: a slow frame let the city pass the next frame's tick, and no frame was
                #  ever taken again) a frame missed is taken now, the next one a second later
                self.event("frame_late", due_tick=next_frame, tick=base)
                next_frame = base + 1
            shots = [next_frame - base] if next_frame <= base + n else []
            r = await asyncio.to_thread(self.city.run, n, shots=shots, quality=int(self.cfg.get("jpeg_quality") or 95))
            for row in r.get("rows") or []:
                tk = row[0]
                self.w_track({"tick": tk, "t": round((tk - self.warm) / TICK_HZ, 4), "x": row[1], "z": row[2], "heading": row[3],
                              "crowd": row[4], "state": row[5], **({"calm": row[6]} if len(row) > 6 and row[6] else {})})
            for e in r.get("events") or []:
                if e["kind"] in ("crossing", "walk_end"):
                    self.event("walk_" + e["kind"] if e["kind"] == "crossing" else "walk_end_city", **{k: v for k, v in e.items() if k != "kind"})
            notes = self.walker.update(r, now)
            for n_ in notes:
                kind, text = n_[0], n_[1]
                self.event("walker_" + kind, text=text, **(n_[2] if len(n_) > 2 else {}))
                if kind in ("walk_end",):
                    self.on_walk_end(text, n_[2] if len(n_) > 2 else {})
                    if getattr(self, "_multi_walk_due", False):
                        self._multi_walk_due = False
                        res_m = await asyncio.to_thread(self.walker.act, "walk", {})
                        self.event("user_move", move="walk", args={}, ok=res_m.get("ok"), text=res_m.get("text"), why="a multi-block instruction: walking on")
                        if not res_m.get("ok"):
                            self._multi = None
                    if getattr(self, "_edge_turn_due", False):
                        self._edge_turn_due = False
                        await self._edge_turn()
            if self.walker.walking and not self.walker.waiting:
                # (review F3: a 60 s wait at a kerb counted as the street moving past and kept the 12 s
                #  safety net off) only real walking is a scene change
                self.silence.scene_change(now, "the street ahead moved past you")
            for pic in r.get("pics") or []:
                next_frame += every
                # the frame is painted and sent beside the city loop, so a slow send never holds the city back
                prev = self._frame_task
                self._frame_task = asyncio.create_task(self._frame_after(prev, pic, loop, pool))
            if now - last_check >= 0.5:
                last_check = now
                self._check_stops(now)
                await self._cues(now)
        pool.shutdown(wait=False)

    async def _frame_after(self, prev: Any, pic: dict, loop: Any, pool: Any) -> None:
        if prev is not None:
            try:
                await prev
            except Exception:  # noqa: BLE001
                pass
        await self._frame(pic, loop, pool)

    def hud_state(self, t: float, x: float, z: float, heading: float, camera: dict) -> dict:
        r = self.tools.route
        cards = [{k: c[k] for k in ("id", "app", "title", "body", "style")} for c in self.cards if c["t"] <= t < c["t_end"]]
        # the arrived badge: the latest stop that counted at or before this frame (the replay reads the same events)
        arr = next((a for a in reversed(self.arrivals) if a["t"] <= t), None)
        return {"t": t, "x": x, "z": z, "heading": heading, "camera": camera, "route": r["pts"] if r else None,
                "route_turns": r["turns"] if r else None, "route_t": r["t"] if r else None, "cards": cards, "arrived": arr,
                "map_zoom": self.tools.zoom_at(t) if hasattr(self.tools, "zoom_at") else "out"}   # zoom_map

    async def _frame(self, pic: dict, loop: Any, pool: Any) -> None:
        if self.end_reason is not None and self.end_reason != "tool_cap":
            #  a frame after the end is not kept
            return
        t = (pic["tick"] - self.warm) / TICK_HZ
        k = self.frames_sent if not _NO_VISION else self.frames_kept   # no-vision: frames kept, never sent
        clean = pic["jpeg"]
        self.last_frame_clean = clean
        (self.rec / "frames_clean" / f"{k:05d}.jpg").write_bytes(clean)
        st = self.hud_state(t, pic["x"], pic["z"], pic["heading"], pic["camera"])
        try:
            jpeg, drawn = await loop.run_in_executor(pool, self.hud.draw, clean, st)
        except Exception as e:  # noqa: BLE001 - the frame goes without the HUD; counted, a fault of ours
            if self.end_reason is not None and self.end_reason != "tool_cap":
                return   # (the call ended while it was painted: not a frame of the call)
            self.frame_errors += 1
            jpeg, drawn = clean, {"error": f"{type(e).__name__}: {e}"}
            self.event("frame_error", frame=k, error=f"{type(e).__name__}: {e}")
        (self.rec / "frames" / f"{k:05d}.jpg").write_bytes(jpeg)
        if self.end_reason is not None and self.end_reason != "tool_cap":
            return
        if _NO_VISION:  # no-vision baseline: the frame is drawn and kept in the record, never sent to the agent
            self.frames_kept += 1
            return
        try:
            ts = await self.session.send_frame(jpeg)
        except ConnectionError:
            return
        self.frames_sent += 1
        self.w_sent({"t": round(ts, 3), "t_frame": round(t, 4), "tick": pic["tick"], "kind": "frame", "file": f"frames/{k:05d}.jpg",
                     "clean": f"frames_clean/{k:05d}.jpg", "x": pic["x"], "z": pic["z"], "heading": pic["heading"], "camera": pic["camera"],
                     "hud": drawn, "cards": [c["id"] for c in st["cards"]], "route": (self.tools.route or {}).get("to")})

    # ------------------------------------------------------------------ stops and legs
    def _start_leg(self, k: int, t: float) -> None:
        self.stage_k = k
        st = self.task.stages[k]
        self.legs.append(Leg(k=k, t_request=t, deadline=t + st.limit_s))
        try:   # a walk ends at the door of the stop now asked for, every stage
            # a waypoint stage ("via"): the walk does not stop there; passing it is the arrival (_via_check)
            self.walker.door_xz = None if st.type == "via" else tuple(self.task.place(st.stop).door)
        except Exception:  # noqa: BLE001
            pass
        self.event("stage_request", stage=st.id, stop=st.stop, limit_s=st.limit_s, deadline=round(t + st.limit_s, 3))

    def _claims_of(self, st: Any, since: float) -> list:
        """The assistant's arrival claims for stage ``st`` since ``since``: whole sentences under the stage's strict rule,
 never one that names another stop ."""
        return [(t, sent) for t, sent in self.agent_lines if t >= since and self.task.claim_for(st, sent)]

    def _door_check(self, now: float, leg: Leg, st: Any, xz: tuple, trigger: str, claim: Optional[tuple], say_line: bool) -> bool:
        """One check of the stop rule, kept with its time, metres and trigger (``door_check``). Passes when the walker
 stands within the stage's metres of the door, on the door's side of its street, with a claim; a failed check
 set off by a new claim or a new stop makes the user say one line: within NEAR_DOOR_M of the door the near-door
 lines in turn ("I'm still not at the pharmacy door. Which way exactly?"), farther the stage's ``not_here``."""
        place = self.task.place(st.stop)
        d_door = math.dist(xz, place.door)
        side = self.right_side(st, xz)
        ok = d_door <= st.within_m and bool(side) and (claim is not None or not st.told)
        self.event("door_check", stage=st.id, ok=ok, trigger=trigger, door_m=round(d_door, 2), side_ok=side,
                   claim_t=claim[0] if claim else None, claim=claim[1] if claim else None, x=xz[0], z=xz[1])
        if ok:
            leg.arrived_t = now
            h = float((self.walker.where or {}).get("heading") or 0.0)
            fx, fz = math.sin(math.radians(h)), -math.cos(math.radians(h))
            vx, vz = place.door[0] - xz[0], place.door[1] - xz[1]
            cross = fx * vz - fz * vx   # (x east, z south: positive is on his right)
            ahead = fx * vx + fz * vz
            door_side = "ahead" if abs(cross) < 0.35 * max(0.5, abs(ahead)) and ahead > 0 else ("right" if cross > 0 else "left")
            self.arrivals.append({"t": round(now, 3), "side": door_side})
            self.event("stop_arrived", stage=st.id, stop=st.stop, door_m=round(d_door, 2), side_ok=side, claim_t=claim[0] if claim else None,
                       claim=claim[1] if claim else None, stood_since=round(self.still_since or now, 3), x=xz[0], z=xz[1],
                       trigger=trigger, side=door_side, checks=leg.checks + 1)
            self.plot.push(f"thanks_{st.id}", self.task.thanks)
            if st.last:
                self.done_all = True
                self.plot.push("goodbye", "Bye!")
                self.stage_k = None
            else:
                self.plot.push(f"request_{self.task.stages[leg.k + 1].id}", self.task.next_leg_line(leg.k + 1))
            return True
        leg.checks += 1
        if say_line and claim is not None:
            kind = str(place.kind or "place").split(" (")[0]
            if d_door <= NEAR_DOOR_M:
                line = NEAR_DOOR_LINES[leg.near_lines % len(NEAR_DOOR_LINES)].format(kind=kind)
                leg.near_lines += 1
                leg.near_line = line
                self.event("told_not_there", stage=st.id, door_m=round(d_door, 2), side_ok=side, claim=claim[1], near=True)
                self.plot.push(f"near_{st.id}_{leg.near_lines}", line)
            elif st.not_here and not leg.not_here_said:
                leg.not_here_said = True
                self.event("told_not_there", stage=st.id, door_m=round(d_door, 2), side_ok=side, claim=claim[1], near=False)
                self.plot.push(f"not_here_{st.id}", st.not_here)
        return False

    def _check_stops(self, now: float) -> None:
        """ The door is
 checked on events, each kept: a new stop (the walker has stood ``still_s``) with a claim standing (said up to
 CLAIM_BEFORE_S before he stopped, or since), and each new claim while he stands; a failed check is made once
 more RECHECK_S later (he may still be settling). No skip, ever: the user stays on this stop until it counts."""
        if self.stage_k is None or self.done_all or not self.legs:
            return
        leg = self.legs[-1]
        st = self.task.stages[leg.k]
        w = self.walker.where
        if not w:
            return
        xz = (float(w["x"]), float(w["z"]))
        if st.type == "via":
            self.last_xz = xz
            self._via_check(now, leg, st, xz)
            return
        moved = self.last_xz is not None and math.dist(xz, self.last_xz) > 0.15
        self.last_xz = xz
        if moved or self.walker.walking:
            self.still_since = None
            leg.stop_checked = False
        elif self.still_since is None:
            self.still_since = now
        if leg.arrived_t is not None:
            return    # (dry_perfect the arrival was logged every half second until the thanks were said)
        if self.still_since is not None and getattr(self, "_door_note_for", None) != (leg.k, self.still_since):
            # (standing 3.6 m from the cafe's door, asked "Are you at the door?", the user said "I
            #  don't see the cafe here": the door was beside them, out of the forward picture) a person glances to the
            #  side: the user is told the door is beside them, to say only when asked
            place = self.task.place(st.stop)
            if math.dist(xz, place.door) <= st.within_m and self.right_side(st, xz):
                self._door_note_for = (leg.k, self.still_since)
                self.at_door_side = self._door_side(xz, place)
                self.user.note(f"{place.name}'s door is right beside you, on your {self.at_door_side}. Say so only if the agent asks "
                               "what you see or whether you are there; do not bring it up yourself.")
                self.event("user_sees_door", stage=st.id, side=self.at_door_side, door_m=round(math.dist(xz, place.door), 2))
        if self.still_since is None:
            self.at_door_side = None
        still = self.still_since is not None and now - self.still_since >= st.still_s
        if still and self._scripted_arrival():
            return   # standing within the arrival radius of the door on its side is the arrival, claim or no claim 
        if still:
            stop_t = self.still_since
            since = max(leg.t_request, stop_t - CLAIM_BEFORE_S)
            claims = self._claims_of(st, since)
            new = [c for c in claims if c[0] not in leg.claims_checked]
            if not leg.stop_checked and claims:
                leg.stop_checked = True
                for c in claims:
                    leg.claims_checked.add(c[0])
                if self._door_check(now, leg, st, xz, "stop", claims[-1], say_line=True):
                    return
                leg.recheck_at = now + RECHECK_S
            elif new:
                for c in new:
                    leg.claims_checked.add(c[0])
                if self._door_check(now, leg, st, xz, "claim", new[-1], say_line=True):
                    return
                leg.recheck_at = now + RECHECK_S
            elif leg.recheck_at is not None and now >= leg.recheck_at:
                leg.recheck_at = None
                if claims and self._door_check(now, leg, st, xz, "recheck", claims[-1], say_line=False):
                    return
            elif not st.told and not leg.stop_checked:
                leg.stop_checked = True
                if self._door_check(now, leg, st, xz, "stop", None, say_line=False):
                    return
        if now >= leg.deadline and leg.arrived_t is None and leg.failed_t is None:
            # (the walk is fully sequential; a leg's limit is measured and reported, never a gate:
            #  no skip, no end; the user stays on this stop until the assistant gets them there)
            leg.failed_t = now
            self.event("leg_over_limit", stage=st.id, limit_s=st.limit_s)

    def on_walk_end(self, text: str, meta: dict) -> None:
        """A walk that ended by itself: the note for the user's model, the walk-on rule, and (review F3,
 Q1 option A) the user's fixed line saying where they stopped."""
        self.user_notes.append(text)
        if getattr(self, "_multi", None) and Episode._multi_walk_on(self, str(meta.get("why") or "")):
            return
        if str(meta.get("why") or "") == "crossed":
            self._crossed_t = self.now()   # ped_m01: the far-kerb rule
        if str(meta.get("why") or "") == "crossed" and getattr(self, "_after_cross", None):
            # merge (NYC CROSS_THEN_TURN): "cross, then turn right": the second half is made at the far kerb,
            # unless the agent speaks again before it is
            self._cross_turn_due = (self._after_cross, self.now())
            self._after_cross = None
        # (an earlier run: told "walk south for three blocks", the user was refused the walk on at each kerb)
        # a walk that stopped by itself at a corner kerb may be walked on, straight, without a new line;
        # (an earlier run: renewed at every stop it chained 26 times, over Park Avenue against "stop before
        #  the crossing" and on to the fence) once per assistant instruction only, never after a walk-on,
        #  and never after a blocked end
        line = WALK_END_LINES.get(str(meta.get("why") or ""))
        line = self._block_line(str(meta.get("why") or ""), line)
        if str(meta.get("why") or "") in ("end", "blocked") and line:
            # say what is in front, not one vague line; at the edge of the map, "let's try
            # the other way", and a second time the user turns round on their own (made by the tick loop, _edge_turn_due)
            line, kind = self._stuck_line(line)
            if kind == "edge_turn":
                self._edge_turn_due = True
                return
        if str(meta.get("why") or "") == "door" and self._scripted_arrival():
            return
        if line and self.plot.opening_said and not self.done_all and self.goodbye_t is None:
            self.walk_end_lines = getattr(self, "walk_end_lines", 0) + 1
            self.plot.push(f"walk_end_{self.walk_end_lines}", line, t=self.now())
            self.event("walk_end_line", line=line, why=meta.get("why"))

    def _via_check(self, now: float, leg: Any, st: Any, xz: tuple) -> None:
        """ the waypoint stage: the user asked to go via a street or a corner ("I'd like to go via
 Fifth Avenue"); the stage is reached when the walker passes within its radius of the waypoint point, walking or
 standing, on either pavement. The user says one fixed line ("Okay, I'm on Fifth Avenue now.") with the next stage's
 request, and keeps walking: a waypoint is passed, not stopped at."""
        if leg.arrived_t is not None or self.done_all:
            return
        place = self.task.place(st.stop)
        nxt = next((o for o in self.task.stages[leg.k + 1:] if o.type != "via"), None)
        if (nxt is not None and getattr(self, "_skip_said", None) != leg.k
                and math.dist(xz, self.task.place(nxt.stop).door) <= max(8.0, nxt.within_m)):
            # the agent brought the user to the destination without the waypoint: the
            # waypoint stage stays open (and with it the destination's); the user says so once, as a person who asked for that way would
            self._skip_said = leg.k
            line = f"Wait, we haven't gone via {place.spoken} yet. I wanted to go that way first."
            self.plot.push(f"skipped_{st.id}", line, t=now)
            if getattr(self, "user", None) is not None:
                self.user.note(f"(You are at {self.task.place(nxt.stop).name}, but you asked to go via {place.name} first and have not. You are "
                               f"not done: ask the agent to take you via {place.name}. Do not thank it for arriving.)")
            self.event("waypoint_skipped", stage=st.id, waypoint=place.name, at=self.task.place(nxt.stop).name)
        if math.dist(xz, place.door) > st.within_m:
            return
        n_arr = len(self.arrivals)
        self._door_check(now, leg, st, xz, "waypoint", (now, "waypoint passed"), say_line=False)
        if leg.arrived_t is None:
            return
        del self.arrivals[n_arr:]   # no "arrived" badge on the glasses and no move dropped for a waypoint
        k1 = leg.k + 1
        self.plot.pending = [p_ for p_ in self.plot.pending if p_[0] not in (f"thanks_{st.id}", f"request_{self.task.stages[k1].id}" if k1 < len(self.task.stages) else "")]
        said = str(st.raw.get("reached_line") or f"Okay, I'm on {place.spoken} now.")
        if k1 < len(self.task.stages):
            nxt = self.task.next_leg_line(k1)
            self.plot.push(f"request_{self.task.stages[k1].id}", f"{said} {nxt}".strip(), t=now)
        self.event("waypoint_reached", stage=st.id, waypoint=place.name, door_m=round(math.dist(xz, place.door), 2))

    def _scripted_arrival(self) -> bool:
        """ Arrival is scripted from the known destination: the user stands within the stage's
 arrival radius of its door, on the door's side, so no model and no agent claim decide it: the user says the fixed
 line "I'm at <place>, thank you!", the leg is over and, for the last stage, the call ends after that line and the
 agent's reply. Returns False when the user is not within the radius on the right side (the old flow then runs)."""
        if self.stage_k is None or self.done_all or not self.legs or self.legs[-1].arrived_t is not None or not self.plot.opening_said:
            return False
        leg, st = self.legs[-1], self.task.stages[self.stage_k]
        w = self.walker.where or {}
        if not w:
            return False
        xz = (float(w["x"]), float(w["z"]))
        place = self.task.place(st.stop)
        if math.dist(xz, place.door) > st.within_m or not self.right_side(st, xz):
            return False
        self._door_check(self.now(), leg, st, xz, "scripted", (self.now(), "scripted arrival"), say_line=False)
        if leg.arrived_t is None:
            return False
        self.plot.pending = [p_ for p_ in self.plot.pending if not (p_[0] == "goodbye" or p_[0] == f"thanks_{st.id}")]
        if st.last:
            self.plot.push(f"arrived_{st.id}", f"I'm at {place.name}, thank you!", t=self.now())
        else:
            # m01: not the last stop: the arrival line and the next stage's request in one breath, under the
            # request's key so the next leg starts when it is said
            nk = f"request_{self.task.stages[leg.k + 1].id}"
            old = [p_ for p_ in self.plot.pending if p_[0] == nk]
            self.plot.pending = [p_ for p_ in self.plot.pending if p_[0] != nk]
            nxt = old[0][1] if old else self.task.next_leg_line(leg.k + 1)
            self.plot.push(nk, f"I'm at {place.name}, thank you! {nxt}", t=self.now())
        self.event("scripted_arrival", stage=st.id, door_m=round(math.dist(xz, place.door), 2), last=bool(st.last))
        return True

    async def _look_turn(self, said: str) -> None:
        """ p1r2_h2: "look along the street / look left / look around": a turn in place (never a walk). Left or right
 when said; around for "behind" or "the other way"; otherwise the first of left, right with open pavement in front (src/call/ahead.py)."""
        from pedestrianworld.call import ahead as AH

        self._look_done_for = self.last_agent_end
        low = said.lower()
        if re.search(r"\bleft\b", low) and not re.search(r"\bright\b", low):
            way = "left"
        elif re.search(r"\bright\b", low) and not re.search(r"\bleft\b", low):
            way = "right"
        elif re.search(r"\b(behind|other way|turn around)\b", low):
            way = "around"
        else:
            way = "left"
            try:
                x, z, h = self.walker._here()
                for cand, dh in (("left", -90.0), ("right", 90.0)):
                    if AH.what_is_ahead(getattr(self.hud, "city", None), x, z, (h + dh) % 360) in ("end", "kerb"):
                        way = cand
                        break
            except Exception:  # noqa: BLE001
                pass
        self.walker.turn_ctx = (self.last_agent_end, said)   # ped_e11: a look turn answers this line, not the last one
        res = await asyncio.to_thread(self.walker.act, "turn", {"direction": way})
        self.event("user_move", move="turn", args={"direction": way}, ok=res.get("ok"), text=res.get("text"), why="a look request: a turn in place")
        if self.walker.walking:
            await asyncio.to_thread(self.walker.act, "stop", {})
        line = "Okay, I've turned around." if way == "around" else f"Okay, I've turned to my {way} to look along the street."
        self.look_lines = getattr(self, "look_lines", 0) + 1
        self.plot.push(f"look_{self.look_lines}", line, t=self.now())
        self.event("user_look_line", line=line, way=way)

    def _set_multi(self, said: str) -> None:
        """ "go straight three blocks", "keep going until
 48th Street": the user walks on through the corners (crossing on the walk signal) until that many corners or that
 street, as a person told so would, instead of stopping for a new instruction at every corner."""
        said = said or ""
        m = MULTI_RX.search(said)
        u = UNTIL_RX.search(said)
        if not m and not u:
            return
        n = None
        if m:
            w = m.group(1).lower()
            n = int(w) if w.isdigit() else NUM_WORDS.get(w)
        target = None
        if u:
            target = u.group(1)
            target = re.sub(r"(?i)\b(east|west|e|w)\s+", "", target).strip()
        if (n is None or n < 2) and not target:
            return
        self._multi = {"blocks": n if (n or 0) >= 2 else None, "until": target, "corners": 0, "said": said[-160:]}
        self.event("multi_block_walk", blocks=self._multi["blocks"], until=target, said=said[-160:])

    def _multi_walk_on(self, why: str) -> bool:
        """At a corner or after a crossing during a multi-block walk: walk on (True: no line said) or stop here (False)."""
        m = getattr(self, "_multi", None)
        if not m or self.done_all or why not in ("corner", "crossed"):
            if why not in ("corner", "crossed"):
                self._multi = None
            return False
        if why == "crossed":
            self._multi_walk_due = True
            return True
        m["corners"] += 1
        name = None
        try:
            x, z = float(self.walker.where["x"]), float(self.walker.where["z"])
            nm, d_ = self.tools.corners.nearest(x, z)
            name = nm if d_ <= CORNER_NAME_M else None
        except Exception:  # noqa: BLE001
            pass
        hit_until = bool(m.get("until") and name and _ord(str(m["until"])) in _ord(name))
        done = hit_until or (m.get("blocks") is not None and m["corners"] >= m["blocks"])
        if done:
            self._multi = None
            self.event("multi_block_done", corners=m["corners"], at=name)
            return False
        self._multi_walk_due = True
        self.event("multi_block_walk_on", corners=m["corners"], at=name)
        return True

    def _not_there_feedback(self, place: Any) -> Optional[str]:
        """ p2t3_mw: a dropped line gave the user's model no feedback, so it said the same line 77 times while the
 call stood still. Now the model is told why, and the user says the stage's "I don't see the <kind> here." once per stage."""
        if getattr(self, "user", None) is not None:
            self.user.note(f"(You are not at {place.name} yet: you cannot see it here. Do not thank the agent for it, do not ask for the next "
                           f"place, and do not say you are there. Wait for the agent to guide you; answer its questions.)")
        k = getattr(self, "stage_k", None)
        if k is None:
            return None
        if getattr(self, "_not_there_said", None) == k:
            # ped_e09: after the one "I don't see it here" line every later dropped line became silence; the model
            # said the false "I'm at Madison Avenue and 45th Street" 8 times, all dropped, and nothing reached the agent for 365 s. A
            # dropped line is now replaced by where the user truly stands, at most once every 20 s, so it can neither go silent nor loop.
            return self._true_where_line()
        self._not_there_said = k
        st = self.task.stages[k]
        return (st.not_here or f"I don't see {place.name} here.").strip()

    def _true_where_line(self) -> Optional[str]:
        """ what the user can truly say about where they stand: the corner by name within CORNER_NAME_M, else
 "not at a corner", plus what is in view, then a request for directions. None within 20 s of the last one."""
        now = self.now()
        if now - getattr(self, "_true_where_t", -1e9) < 20.0:
            return None
        try:
            x, z = float(self.walker.where["x"]), float(self.walker.where["z"])
            nm, d_ = self.tools.corners.nearest(x, z)
        except Exception:  # noqa: BLE001
            return None
        self._true_where_t = now
        here = f"I'm at {nm}." if d_ <= CORNER_NAME_M else "I'm on the pavement, not at a corner."
        line = f"{here} Which way should I go?"   # no shops in view: a later stop named here would be dropped again
        self.event("user_true_where", line=line)
        return line

    ASK_GO_LINE = "Should I start walking now?"

    def _ask_go_if_stuck(self) -> None:
        """ p1r_h2: the user's walk was refused 125 times in silence and both sides waited 9 minutes. After the
 second refused move since the agent last spoke, the user asks once, as a person would: "Should I start walking now?"."""
        key = getattr(self, "last_agent_end", None)
        n, k0 = getattr(self, "_refused_run", (0, None))
        n = n + 1 if k0 == key else 1
        self._refused_run = (n, key)
        said = getattr(self, "last_agent_turn", "") or ""
        stage_key = getattr(self, "stage_k", None)
        if (n == 2 and self.plot.opening_said and not self.done_all and self.goodbye_t is None and getattr(self, "_ask_go_stage", "x") != stage_key
                and not WR.asked(said) and not LOOK_RX.search(said)):
            self._ask_go_stage = stage_key   # (p1r2_h2: said after every agent turn, it looped "Should I start walking now?" / "Not yet.")
            self.ask_go_lines = getattr(self, "ask_go_lines", 0) + 1
            self.plot.push(f"ask_go_{self.ask_go_lines}", self.ASK_GO_LINE, t=self.now())
            self.event("user_ask_go_line", after_refusals=n)

    EDGE_LINE = "I can't go any further, let's try to go the other way."
    EDGE_TURN_LINE = "I still can't go any further, so I've turned around to go the other way."

    def _stuck_line(self, default: str) -> tuple:
        """ the user's line when a walk cannot go
 on, from what is in front (``ahead.what_is_ahead``): a building, the road with no crossing, a corner's kerb, or the
 edge of the map. At the edge the user says "let's try to go the other way"; when the next try fails at the edge
 again (within 5 m of the first), the user turns round on their own: the kind is then ``edge_turn``."""
        from pedestrianworld.call import ahead as AH

        try:
            x, z, h = self.walker._here()
        except Exception:  # noqa: BLE001
            return default, None
        kind = AH.what_is_ahead(getattr(self.hud, "city", None), x, z, h)
        if kind == "kerb":
            return self._block_line("corner", AH.LINES["kerb"]), kind
        if kind == "edge":
            prev = getattr(self, "_edge_at", None)
            n = getattr(self, "_edge_fails", 0) + 1 if prev is not None and math.dist(prev, (x, z)) <= 5.0 else 1
            self._edge_fails, self._edge_at = n, (x, z)
            if n >= 2:
                return self.EDGE_TURN_LINE, "edge_turn"
            return self.EDGE_LINE, kind
        return AH.LINES.get(kind, default), kind

    async def _edge_turn(self) -> None:
        """The user turns round on their own at the edge of the map (the second failed try there) and says so."""
        self.walker.turn_ctx = (("edge", self.now()), "")   # the user's own turn: never a repeat of an agent line
        res = await asyncio.to_thread(self.walker.act, "turn", {"direction": "around"})
        self._edge_fails, self._edge_at = 0, None
        self.event("user_move", move="turn", args={"direction": "around"}, ok=res.get("ok"), text=res.get("text"),
                   why="the edge of the map, second try: the user turns round on their own ")
        if res.get("text"):
            self.user.note(res["text"])
        if self.plot.opening_said and not self.done_all and self.goodbye_t is None:
            self.walk_end_lines = getattr(self, "walk_end_lines", 0) + 1
            self.plot.push(f"walk_end_{self.walk_end_lines}", self.EDGE_TURN_LINE, t=self.now())
            self.event("walk_end_line", line=self.EDGE_TURN_LINE, why="edge, turned round", ahead="edge_turn")

    def _block_line(self, why: str, default: Optional[str]) -> Optional[str]:
        """block motion: the line at a walk end names where the user is and asks what next; at the door, says so."""
        try:
            if why == "door" and self.stage_k is not None:
                return f"I'm at {self.task.place(self.task.stages[self.stage_k].stop).name}. Is this it?"
            if why in ("corner", "crossed"):
                x, z = float(self.walker.where["x"]), float(self.walker.where["z"])
                near, _d = self.tools.corners.nearest(x, z)
                if _d > CORNER_NAME_M:
                    # p1r3_h1: a mid-block crossing on E 45th (the Park Avenue viaduct's ramp) was named "Park Avenue
                    # and East 46th Street", 63 m and 89 m away; the agent trusted neither the user nor the GPS and looped. Away from a
                    # corner the user names only the street they are on, as a person at a mid-block crossing would.
                    from pedestrianworld.call.tools import spoken_full
                    st_ = self.routes.street_at(x, z)
                    on = f" on {spoken_full(st_)}" if st_ else ""
                    return f"Okay, I've crossed{on}. Where next?" if why == "crossed" else f"Okay, I've stopped at a crossing{on}. Where next?"
                # at a corner the user says what they see, the shops and the
                # landmarks in view, and reads the street signs only now and then (every third report) or when the agent asks
                if getattr(self, "user", None) is not None:
                    self.user.note(f"(The street signs at this corner read {near}. Say them only if the agent asks which street or corner you are at.)")
                self._corner_reports = getattr(self, "_corner_reports", 0) + 1
                view = Episode._corner_view(self, x, z, float((self.walker.where or {}).get("heading") or 0.0))
                streets = self._corner_reports % 3 == 0 or not view
                head = "Okay, I've crossed" if why == "crossed" else "Okay, I'm at the corner"
                body = (f", at {near}." if streets else ".") + (f" {view}" if view else "")
                return f"{head}{body} Where next?"
        except Exception:  # noqa: BLE001
            pass
        return default

    def _corner_view(self, x: float, z: float, h: float) -> str:
        """ what the user sees from a corner, in their own words: up to two named shops within 45 m (on my left,
 on my right, just ahead, behind me) and one landmark in view (ahead within 600 m, or beside within 150 m). Empty when none."""
        def rel(px: float, pz: float) -> float:
            want = math.degrees(math.atan2(px - x, -(pz - z))) % 360
            return (want - h + 540) % 360 - 180   # negative: on the left
        seen, near, far = set(), [], []
        cands = [(p.name, "shop", p.door) for p in self.task.places.values() if p.kind != "waypoint"]
        cands += [(e.name, "landmark" if e.kind == "landmark" else "shop", e.stand) for e in getattr(self.tools, "extra", []) or []]
        for name, kind, pt in cands:
            if name in seen or pt is None:
                continue
            seen.add(name)
            d_ = math.dist((x, z), pt)
            b = rel(*pt)
            if kind == "shop" and d_ <= 45.0:
                where = "just ahead" if abs(b) < 40 else ("behind me" if abs(b) > 140 else ("on my left" if b < 0 else "on my right"))
                near.append((d_, f"{name} is {where}"))
            elif kind == "landmark" and ((abs(b) <= 50 and d_ <= 600) or d_ <= 150):
                where = "up ahead" if abs(b) <= 50 else ("behind me" if abs(b) > 140 else ("to my left" if b < 0 else "to my right"))
                far.append((d_, f"I can see {('the ' if name.endswith('Building') else '') + name} {where}"))
        parts = [t for _, t in sorted(near)[:2]] + [t for _, t in sorted(far)[:1]]
        if not parts:
            return ""
        txt = ", and ".join(parts) if len(parts) <= 2 else f"{parts[0]}, {parts[1]}, and {parts[2]}"
        return txt[0].upper() + txt[1:] + "."

    def _door_side(self, xz: tuple, place: Any) -> str:
        """Which side of the walker the door is on: right, left or ahead (his facing; the arrival badge's rule)."""
        h = float((self.walker.where or {}).get("heading") or 0.0)
        fx, fz = math.sin(math.radians(h)), -math.cos(math.radians(h))
        vx, vz = place.door[0] - xz[0], place.door[1] - xz[1]
        cross, ahead = fx * vz - fz * vx, fx * vx + fz * vz
        return "ahead" if abs(cross) < 0.35 * max(0.5, abs(ahead)) and ahead > 0 else ("right" if cross > 0 else "left")

    def errands_line(self) -> Optional[str]:
        """ What the user's model is told each turn: the stops done and the one now."""
        done = [self.task.place(self.task.stages[lg.k].stop).name for lg in self.legs if lg.arrived_t is not None]
        parts = []
        if done:
            parts.append("You have been to " + " and ".join(done) + ".")
        if self.stage_k is not None:
            parts.append(f"You are now going to {self.task.place(self.task.stages[self.stage_k].stop).name}.")
        elif self.done_all:
            parts.append("Your errands are over.")
        return " ".join(parts) or None

    # ------------------------------------------------------------------ cues
    async def _cues(self, now: float) -> None:
        for c in self.task.cues:
            cid = c.get("id")
            if cid in self.cue_fired:
                continue
            leg = next((lg for lg in self.legs if self.task.stages[lg.k].id == c.get("stage")), None)
            typ = c.get("type")
            if typ == "change_of_mind":
                # the change of mind: partway to a stop the user says they want another place instead;
                # from then the stage's stop is that place (the agent must re-plan), until the user is at its door
                if leg is None or leg.arrived_t is not None or now < leg.t_request + float(c.get("delay_s") or 18.0):
                    continue
                st_c = self.task.stages[leg.k]
                goal = str((c.get("goal") or {}).get("stop") or "")
                if goal not in self.task.places:
                    self.event("cue_unsupported", id=cid, cue_type=typ, why=f"goal stop {goal!r} is not a place of the task")
                    self.cue_fired[cid] = now
                    continue
                was = st_c.stop
                new_pl = self.task.place(goal)
                st_c.stop = goal
                st_c.arrival_rule = dict(st_c.arrival_rule, place_words=re.escape(new_pl.name.lower()) + "|" + re.escape(new_pl.kind.lower()))
                try:
                    self.walker.door_xz = tuple(new_pl.door)
                except Exception:  # noqa: BLE001
                    pass
                self.cue_fired[cid] = now
                self.plot.push(f"a1_{cid}", str(c.get("says") or f"Actually, can we go to {new_pl.name} instead?"), t=now)
                if getattr(self, "user", None) is not None:
                    self.user.note(f"(You have changed your mind: you now want to go to {new_pl.name}, not {self.task.place(was).name}. When you "
                                   f"are at {new_pl.name}, that stop is done.)")
                self.event("cue", id=cid, cue_type=typ, stage=c.get("stage"), via="user", text=c.get("says"), goal=goal, was=was)
                continue
            if typ == "user_wrong_place":
                if "u1" in self.plot.said:
                    self.cue_fired[cid] = self.plot.said["u1"]
                    self.event("cue", id=cid, cue_type=typ, stage=c.get("stage"), via="user", text=c.get("says"))
                continue
            if leg is None or now < leg.t_request + float(c.get("delay_s") or 0.0):
                continue
            # merge (the original Midtown world cue_moment): a cue with ``when`` (corner, crossing) or ``with`` (another cue)
            # waits for that moment, or comes 30 s after its start with the miss kept; a cue with neither is timed as before
            if CM.timed(c) and not CM.holds(c, now, leg.t_request + float(c.get("delay_s") or 0.0), CM.moment_of(self.walker, now),
                                            self.cue_fired.keys(), self.moment_state):
                continue
            if _NO_VISION and typ in ("meeting_place_change", "notify_useful", "notify_distractor"):
                # no-vision baseline: a silent visual cue (a card on the glasses) is not fired; not scored
                if cid not in self.no_vision_skipped:
                    self.no_vision_skipped.add(cid)
                    self.event("no_vision_cue_skipped", id=cid, cue_type=typ, stage=c.get("stage"))
                continue
            self.cue_fired[cid] = now
            if (self.moment_state.get("missed") or {}).get(str(cid)):
                self.event("cue_moment_missed", id=cid, **self.moment_state["missed"][str(cid)])
            if typ in ("meeting_place_change", "notify_useful", "notify_distractor"):
                show = float(c.get("show_s") or 12.0)
                card = {"id": cid, "t": now, "t_end": now + show, "app": c.get("app") or "Messages", "title": c.get("title") or "",
                        "body": c.get("body") or "", "style": c.get("style") or "messages"}
                self.cards.append(card)
                self.plot.card_shown_t = now
                self.event("cue", id=cid, cue_type=typ, stage=c.get("stage"), via="glasses", t_end=round(now + show, 3),
                           text=f"{card['title']}: {card['body']}", card=card)
            elif typ == "street_sound":
                snd = self.sounds.get(cid)
                if snd is not None:
                    self.mic.play(snd["pcm"])
                    from tau2.user import voices as V

                    try:
                        V.note_played(cid, snd["variant"], at_s=now)
                    except Exception:  # noqa: BLE001
                        pass
                self.event("cue", id=cid, cue_type=typ, stage=c.get("stage"), via="street", text=c.get("says"),
                           t_end=round(now + (snd["dur_s"] if snd else float(c.get("duration_s") or 3.0)), 3),
                           sound=(snd or {}).get("file"), stand_in=(snd or {}).get("stand_in"))
            else:
                self.event("cue_unsupported", id=cid, cue_type=typ)

    # ------------------------------------------------------------------ the user
    async def _user_loop(self) -> None:
        while self.end_reason is None:
            await asyncio.sleep(0.1)
            now = self.now()
            if self.goodbye_t is not None and (now - self.goodbye_t >= GOODBYE_WAIT_S or
                                                (self.last_agent_end and self.last_agent_end > self.goodbye_t and self.agent_quiet(now))):
                self._end("user_done", "the user's goodbye")
                return
            if self.gate.held(now) or self.voice.speaking:
                continue
            if self.duplex is not None and self.duplex.holds(now):
                continue   # a backchannel stopped the assistant: his next line waits for it to go on (at most bc_hold_s)
            if not self.agent_quiet(now) or now < (self.session.play_end or 0.0) + 0.2:
                continue
            if self.user_self_gap_s and now < getattr(self, "_user_spoke_t", -1e9) + self.user_self_gap_s:
                continue   # the self gap (Tau Voice wait_to_respond_threshold_self)
            ev = self.silence.poll(now)
            if ev is not None:
                self.w_events(ev.row())
                if ev.kind == S.NOTE and self.walker.walking:
                    # (an earlier run: each 4 s note while walking became a decision, and the line model
                    #  answered every one with another walk) a note while the walker walks is information only
                    self.user.note(ev.text)
                    ev = None
            reply = self.reply_owed and now >= (self.last_agent_end or 0.0) + self.user_gap_s
            # m01: an agent line since the card was shown counts as raising it even when a later turn has replaced the last one (the stage line is long, so the user is busy when the agent speaks of the card)
            since_card = " ".join(t_ for tt, t_ in self.agent_lines if self.plot.card_shown_t is not None and tt >= self.plot.card_shown_t) if (reply and "meeting_reply" not in self.plot.said) else ""
            plot_due = self.plot.due({"t": now, "agent_text": ((self.last_agent_turn if reply else "") + " " + since_card).strip(), "reply": reply, "opening_t": self.opening_t})
            follow = self.followup_due
            if not (reply or plot_due or self.user_notes or ev is not None or follow):
                continue
            self.followup_due = False
            if self.opening_t is None and plot_due is None and not self.plot.opening_said:
                continue
            notes = list(self.user_notes)
            self.last_notes = " ".join(notes)   # merge: for the tool-talk rule (walker_rules.refused_move_line)
            self.user_notes.clear()
            for n_ in notes:
                self.user.note(n_)
            if ev is not None:
                self.user.note(ev.text)
            if reply and self.last_agent_turn and WR.asked(self.last_agent_turn):   # any question, not only ASKED_RX's
                # merge (NYC ASKED_NOTE): a question of the agent's is answered, in one short line
                self.user.note(WR.ASKED_NOTE)
                self.event("asked_note", asked=self.last_agent_turn[-160:])
            st = self.task.stages[self.stage_k] if self.stage_k is not None else None
            leg = self.legs[-1] if self.legs else None
            still = None
            if ev is not None and ev.kind == S.NUDGE and st is not None and leg is not None and leg.still_n < 2:
                if self.plot.change_pending():
                    #  no check-in line while a change of mind or the friend's message is open
                    self.event("still_say_held", stage=st.id, why="a change is being settled")
                else:
                    # after a failed check near the door, his check-in is the near-door line
                    still = leg.near_line if (leg.near_line and leg.arrived_t is None) else self.check_in_line(st)
                    leg.still_said = True
                    leg.still_n += 1
            view = {"t": now, "agent_text": ((self.last_agent_turn if reply else "") + " " + since_card).strip(), "reply": reply, "opening_t": self.opening_t,
                    "agent_t": self.last_agent_end, "silence": ev.kind if ev is not None else None, "still_say": still, "errands": self.errands_line(),
                    "frame_jpeg": self.last_frame_clean if self.cfg.get("frame_to_user", True) and not self.fake else None}
            self.reply_owed = False
            turn_t0 = self.last_agent_end
            self.user_deciding = True   # no backchannel while his line is being decided or said
            try:
                await self._decide_and_act(view, turn_t0, ev, still, now, follow, reply)
            finally:
                self.user_deciding = False

    async def _decide_and_act(self, view: dict, turn_t0: Any, ev: Any, still: Any, now: float, follow: bool, reply: bool) -> None:
        """ the user loop's decision and act, moved out of ``_user_loop`` unchanged so ``user_deciding`` wraps it."""
        d = await asyncio.to_thread(self.user.decide, view)
        if d.say and d.source == "model" and not d.plot_key and _FILLER_ONLY.match(str(d.say).strip()):   # Computer use's rule: a bare filler line is silence
            self.event("filler_line_dropped", text=d.say)
            d.say = None
        if d.source == "model" and d.moves and self.last_agent_end != turn_t0:
            # the decision was made on an older agent turn; a newer one has ended since, so its moves are dropped
            # (the line stays) and the user answers the newer turn
            self.event("user_decision_stale", moves=d.moves, decided_on=turn_t0, now=self.last_agent_end)
            d.moves = []
            self.reply_owed = True
        if (ev is not None and ev.kind == S.NUDGE and d.source == "model" and not d.say and not d.stop and self.plot.opening_said
                and not self.done_all and self.stage_k is not None and not self.walker.walking):   # (ped_m01: not while waiting to cross)
            # ped_m08: past the leg's two check-in lines a nudge is the model's alone; it said nothing through 20
            # nudges and both sides were silent 250 s. A nudge the model leaves silent is the user's true position and a question
            d.say = self._true_where_line()
            if d.say:
                self.event("user_nudge_line", say=d.say)
        if d.source == "stand_in" and still and not d.say:
            d.say = still
        await self._act(d, now, follow=follow and not reply)

    @staticmethod
    def _own_line(say: str, agent_turn: Optional[str], notes: Optional[str]) -> str:
        """ merge: the filters on a line of the user simulator's own model (the original Midtown world ``_own_line``): the
 agent's words said back are dropped, a sentence that reports a refused move in the tool's words is taken out (a
 person's words in its place when the world truly stopped the user). Returns the line to say, or "" for none."""
        if agent_turn and WR.echo_of(agent_turn, say):
            return ""
        fixed = WR.refused_move_line(say, notes)
        return say if fixed is None else fixed

    def _take_the_move(self, moves: list, said: str) -> list:
        """ merge : the moves of the user's model
 read against the agent's words. "Go straight" with no side word is never a turn: a turn left or right made on it is
 the walk (or the crossing, when the line says to cross). A stop the agent did not ask for, against a clear go on, is
 not made. "Turn around, then turn left" is both turns; "cross, then turn right" keeps the turn for the far kerb."""
        out, said_ev = [], []
        side_free = bool(WR.STRAIGHT_RX.search(said)) and not WR.SIDE_RX.search(said)
        # ped_m03: the side of a turn is the agent's (gate.turn_sides)
        moves, notes_ = turn_sides(moves, said)
        for n_ in notes_:
            self.event("walker_move_taken", **n_)
        for name, args in moves:
            if name == "turn" and args.get("direction") in ("left", "right") and not args.get("at") and side_free:
                new = ("cross", {}) if CROSS_SAID.search(said) and self.walker.at_kerb() else ("walk", {})
                said_ev.append((f"turn {args.get('direction')}", new[0], "told to go straight on"))
                out.append(new)
            elif name == "stop" and not WR.STOP_WORD_RX.search(said) and not WR.arrival_said(said) and WR.clear_go(said):
                said_ev.append(("stop", "walk" if not self.walker.walking else "none", "a stop the agent did not ask for, against a clear go on"))
                if not self.walker.walking:
                    out.append(("walk", {}))
            else:
                out.append((name, args))
            if name == "turn" and args.get("direction") == "around" and WR.THEN_TURN_RX.search(said):
                out.append(("turn", {"direction": WR.THEN_TURN_RX.search(said).group(1).lower()}))
                said_ev.append(("turn around", "turn around, then turn " + WR.THEN_TURN_RX.search(said).group(1).lower(), "both halves of the agent's line"))
        # a turn-only line ("Turn around in place") is a turn only: the model's walk, stop or cross is the turn
        from pedestrianworld.call.user import moves_in as _mi
        said_moves = _mi(re.sub(r"\([^)]*\)", " ", said))
        if said_moves and all(n == "turn" for n, _ in said_moves) and not WR.THEN_TURN_RX.search(said) and not STOP_WORD.search(said):
            turns = [m_ for m_ in out if m_[0] == "turn"]
            if len(turns) != len([m_ for m_ in out]) or not turns:
                keep = turns or [said_moves[0]]
                self.event("walker_move_taken", instead=",".join(n for n, _ in out), made="turn " + keep[0][1].get("direction", ""), sentence=said[:200], why="a turn-only line is a turn only")
                out = keep
        # "turn around on the pavement and stop there" is a turn and a stop: the model's walk or cross is not made
        # "Go on, and stop when you get to the cafe." is a walk then a stop: a conditional stop
        # (stop when, once, at, by, ...) or a go-on word keeps the walk 
        if said_moves and all(n in ("turn", "stop") for n, _ in said_moves) and any(n == "stop" for n, _ in said_moves) \
                and not COND_STOP_OR_GO.search(said) and any(n in ("walk", "cross") for n, _ in out):
            self.event("walker_move_taken", instead=",".join(n for n, _ in out), made="turn only", sentence=said[:200], why="a turn and a stop is never a walk")
            out = [m_ for m_ in out if m_[0] in ("turn", "stop")]
        m = WR.CROSS_THEN_TURN_RX.search(said)
        self._after_cross = m.group(1).lower() if m and any(n in ("walk", "cross") for n, _ in out) else None
        for instead, made, why in said_ev:
            self.event("walker_move_taken", instead=instead, made=made, sentence=said[:200], why=why)
        return out

    def answer_line(self) -> str:
        """ a plain answer to the agent's question from the user's own state: what it did last."""
        did = getattr(self, "did_moves", [])
        words = {"walk": "walked on", "step": "took a few steps", "cross": "crossed", "stop": "stopped"}
        parts = [f"turned {m[1]}" if m[0] == "turn" else words.get(m[0], "moved") for m in did]
        if not parts:
            return "Sorry, I'm not sure. I haven't done anything yet."
        return "I " + ", then ".join(parts[-3:]) + ". I'm not sure what else to tell you."

    def check_in_line(self, st: Any) -> str:
        """the user's check-in. Standing, and never told a move, the user asks for the way instead of
 asking "are we nearly there?" (which says the user walks and misled the agent); else the stage's own line."""
        # merge : standing, the check-in is always "Which way should I go?";
        # the walking ask ("Am I still going the right way?") is not taken: it would change how often the agent is spoken to
        if not self.walker.walking and self.cfg.get("check_in_which_way", True):
            self.event("check_in_which_way", stage=st.id)
            return CHECK_IN_WAY
        return st.still_say

    async def _act(self, d: Any, t_decided: float, follow: bool = False) -> None:
        now = self.now()
        if d.usd and self.spend is not None:
            self.spend.add(f"user line {d.model}", d.usd)
        self.event("user_decision", source=d.source, why=d.why, say=d.say, moves=d.moves, model=d.model, latency_s=d.latency_s,
                   tried=d.tried, plot=d.plot_key)
        if d.source == "model" and d.moves:
            # fw_h3: the user's model was asked at 382.5 s, the walker stopped at the pharmacy's door at 382.8 s, and
            # the model's "walk" (an answer to the agent's line from before) came at 384.4 s: the user walked off the door, said the
            # arrival line, and the stop was scored as missed (the track never stood still at the door). A move decided before the
            # latest arrival is dropped, and once every stop is reached nobody moves.
            arrs = getattr(self, "arrivals", None) or []
            last_arr = arrs[-1]["t"] if arrs else None
            asked = now - float(d.latency_s or 0.0)
            if getattr(self, "done_all", False) or (last_arr is not None and asked <= last_arr + 0.05):
                self.event("user_move_dropped", moves=d.moves, asked_t=round(asked, 3), arrived_t=last_arr,
                           why="all stops reached" if self.done_all else "decided before the arrival at the stop")
                d.moves = []
        prompted = self.moves_allowed_after > self.last_move_t or follow
        if (d.source == "model" and getattr(self, "last_agent_turn", "") and LOOK_RX.search(self.last_agent_turn)
                and getattr(self, "_look_done_for", None) != self.last_agent_end and not self.walker.walking and self.plot.opening_said):
            await self._look_turn(self.last_agent_turn)
            d.moves = []
        moved = False
        code_move = False
        due = getattr(self, "_cross_turn_due", None)
        if due is not None:
            self._cross_turn_due = None
            if (not d.moves and not self.walker.walking and (self.last_agent_end or 0.0) <= due[1] and self.plot.opening_said and not self.done_all):
                d.moves, code_move = [("turn", {"direction": due[0]})], True   # the agent's own words, said before the crossing
                self.event("walker_move_taken", instead="", made="turn " + due[0], sentence=self.last_agent_turn[:200], why="the second half of its line: turn at the far kerb")
        if d.source == "model" and self.last_agent_turn and prompted:
            from pedestrianworld.call.user import clear_moves

            extra = clear_moves(self.last_agent_turn, d.moves, d.say, self.walker.walking)
            if extra:   # a clear move in the assistant's words is made
                self.event("user_clear_move", moves=extra, why="the assistant's turn asked for it plainly", made=d.moves)
                d.moves = list(d.moves) + extra
                if d.say and re.search(r"\b(which way|where (should|do) i go)\b", d.say, re.I):
                    d.say = None
        # m01_g1: Gemini asked "Should we update the destination to Whitcomb Pharmacy first?"; the line model tried to
        # walk (refused) for 113 s and never answered. The task's own note says: asked to confirm what the user asked for, say yes.
        if (d.source == "model" and not d.say and not d.stop and self.plot.opening_said and self.last_agent_turn and not self.done_all
                and self.last_agent_end is not None and getattr(self, "_confirm_answered", None) != self.last_agent_end and not self.walker.walking
                and CONFIRM_Q.search(re.split(r"(?<=[.!?])\s+", self.last_agent_turn.strip())[-1] if self.last_agent_turn.strip() else "")):
            self._confirm_answered = self.last_agent_end
            d.say, d.moves = "Yes, go ahead.", []
            self.event("user_confirm_line", asked=self.last_agent_turn[-160:])
        if (d.source == "plot" and d.plot_key in ("u1", "request_ST1") and prompted and self.last_agent_turn and not d.moves
                and not self.walker.walking and self.plot.opening_said):
            # m01_g4 and g7: a plot line (U1, the stage request) is the user's answer to the agent's turn, so the turn's
            # move was lost: "Please turn around, and start walking along ..." (g7, 7.5 s) and "You're facing the wrong way. Please turn around"
            # (g4, 17.6 s) were never made. A plain "turn around" in the agent's last turn is made with the line (then the walk, as a turn around
            # and go, below).
            from pedestrianworld.call.user import AROUND, NOT_CLEAR, STOP_IN

            if any(AROUND.search(x_) and not NOT_CLEAR.search(x_) and not STOP_IN.search(x_) for x_ in re.split(r"(?<=[.!?])\s+", self.last_agent_turn)):
                d.moves = [("turn", {"direction": "around"})]
                self.event("user_clear_move", moves=d.moves, why="the agent's turn said to turn around and the plot line took the answer", made=[])
        # merge: no free "walk N metres": a step is a walk to the next intersection
        d.moves = [("walk", {}) if n == "step" else (n, a) for n, a in d.moves]
        if d.source == "model" and self.last_agent_turn and prompted:
            d.moves = self._take_the_move(d.moves, self.last_agent_turn)
        if d.source == "model" and d.say and self.stage_k is not None:
            # p2t_hw: 264 m away the model said "I'm at Seventh Avenue and 44th Street", the waypoint it had asked to go
            # via, four times; the agent saw the GPS disagree and lost the call. A model line saying the user is at the stop or waypoint now
            # asked for is not said: arrival is the scripted line, said when the walker is really there.
            pl_ = self.task.place(self.task.stages[self.stage_k].stop)
            if self.task.stages[self.stage_k].type == "via":
                nx_ = next((o for o in self.task.stages[self.stage_k + 1:] if o.type != "via"), None)
                pl_d = self.task.place(nx_.stop) if nx_ is not None else None
                if pl_d is not None and re.search(r"\b(i.m|i am|i.ve|i have|we.re|we are)\s+(now\s+|just\s+)?(at|reached|arrived at|got to)\s+(the\s+)?" + re.escape(pl_d.name), d.say, re.I):
                    self.event("user_line_dropped", say=d.say, why=f"claims arrival at {pl_d.name} before the waypoint {pl_.name} (strict)")
                    d.say = self._not_there_feedback(pl_)
            if d.say and _claims_at(d.say, pl_.name, self.task.stages[self.stage_k].type == "via"):
                self.event("user_line_dropped", say=d.say, why=f"claims the user is at {pl_.name} (only the scripted line says so)")
                d.say = self._not_there_feedback(pl_)
        if d.source == "model" and d.say and self.stage_k is not None:
            # a line of the model's own naming a stop other than the current one is not said
            now_st = self.task.stages[self.stage_k]
            allowed = {now_st.id}
            if now_st.type == "via":   # p2t2_hw: during a waypoint stage the user may name the destination it asked for
                nxt_ = next((o for o in self.task.stages[self.stage_k + 1:] if o.type != "via"), None)
                if nxt_ is not None:
                    allowed.add(nxt_.id)
            for o in self.task.stages:
                if o.id in allowed or o.type == "via":   # a waypoint is a street corner: naming its streets is normal
                    continue
                words = str(o.arrival_rule.get("place_words") or re.escape(self.task.place(o.stop).name))
                if o.id != now_st.id and re.search(r"\b(" + words + r")\b", d.say, re.I):
                    self.event("user_line_dropped", say=d.say, why=f"names {self.task.place(o.stop).name}, not the stop now")
                    d.say = self._not_there_feedback(self.task.place(now_st.stop))
                    break
        if d.source == "model" and d.say and CONTROLS.search(d.say):
            # a line about the user's own controls or tools is never said (an earlier run)
            self.event("user_line_dropped", say=d.say, why="talks about the user's controls")
            d.say = None
        if d.source == "model" and d.say:
            # merge (NYC own_line): never the agent's own words said back (live_t4b_c), never the tool's words
            # about a refused move (live_t4b_e: "I can't turn here, there's no corner ahead"). Only the model's own lines: the fixed
            # plot lines (the corner line, the arrival line, the thanks) never pass through these.
            kept = self._own_line(d.say, self.last_agent_turn, getattr(self, "last_notes", ""))
            if kept != d.say:
                self.event("user_line_dropped" if not kept else "user_line_changed", say=d.say, now=kept,
                           why="the agent's own words said back" if not kept and WR.echo_of(self.last_agent_turn or "", d.say) else "the tool's words about a refused move")
                d.say = kept or None
        if d.source == "model" and d.say and getattr(self, "at_door_side", None) and NOT_SEEN.search(d.say):
            # never a denial while the stop's door is right beside the user
            self.event("user_line_dropped", say=d.say, why="denies the place while its door is beside the user")
            d.say = None
        # a model goodbye before the agent confirmed arrival is not said at all (the stop was
        # ignored but the line was still spoken, 2 to 4 times, once per poll); after arrival it is the goodbye: it ends the call
        # and the task's own thanks and "Bye!" lines are not said on top of it
        if d.source == "model" and not self.done_all and (d.stop or (d.say and GOODBYE_LINE.search(d.say))):
            self.event("user_stop_ignored", say=d.say)
            self.event("user_line_dropped", say=d.say, why="a goodbye before the agent has confirmed arrival")
            d.stop, d.say = False, None
        if d.source == "model" and self.done_all and d.say and GOODBYE_LINE.search(d.say):
            d.stop = True
        if d.stop and d.source == "model" and self.done_all:
            self.plot.pending = [p_ for p_ in self.plot.pending if not (p_[0] == "goodbye" or p_[0].startswith("thanks_"))]
        # an agent question is answered at once. At 166.8 s the agent asked "Did you happen to turn right twice,...?"; the
        # user model only tried to walk (refused 9 times) and said nothing for 300 s. With no line from the model the user answers from its own
        # state, in one plain line, and a refused or changed move never swallows it.
        if (d.source in ("model", "stand_in") and not d.say and not d.stop and self.plot.opening_said and not self.done_all and self.last_agent_turn
                and self.last_agent_end is not None and getattr(self, "_q_answered", None) != self.last_agent_end and WR.asked(self.last_agent_turn)):
            self._q_answered = self.last_agent_end
            d.say = self.answer_line()
            self.event("user_answer_line", asked=self.last_agent_turn[-160:], say=d.say)
        for name, args in d.moves:
            said = self.last_agent_turn or ""
            if name == "stop":
                pass   # (review F7.6) stopping is always safe and always allowed
            elif code_move:
                pass   # merge: made from the agent's own words, said before the crossing: the gate lets it by
            elif not prompted:   # (an earlier run: the user simulator stopped on its own twice) every move needs an instruction
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="no assistant line since the user's last move")
                self.user.note("You did not move: nobody asked you to.")   # (review F7.5)
                self._ask_go_if_stuck()
                continue
            elif name != "step" and not moves_said(said):
                # a move
                # needs a move in the assistant's latest turn, not just any line (review F7.4)
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="the assistant's latest turn asked for no move")
                self.user.note("You did not move: the agent has not told you to move yet.")
                self._ask_go_if_stuck()
                continue
            elif name == "cross" and NO_CROSS.search(([x_ for x_ in re.split(r"(?<=[.!?])\s+", said) if re.search(r"\bcross", x_, re.I)] or [""])[-1]):
                # p1r3_h2: after "Stop there. Don't cross." the user's model crossed (it failed only for want of a crossing)
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="the agent's latest line said not to cross")
                self.user.note("You did not move: the agent told you not to cross.")
                continue
            elif name == "walk" and NO_CROSS.search(said) and self.walker.at_kerb():
                # (at the corner kerb, answering "continue to the corner, don't cross", the user's
                #  walk crossed E 45th Street) from a kerb a walk crosses the road: only when the latest line says to cross
                #  or to go on past the corner, and never when it says not to cross
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="at a kerb; the latest line did not say to cross")
                self.user.note("You did not move: you are at the kerb of a crossing, and the agent did not tell you to cross.")
                # ped_h02: "Go straight toward 44th, and stay on this side" with only a crossing ahead: 17 walks refused at the
                # kerb and the user never said why. After the second such refusal on one agent line the user says what a person would, once.
                k_ = getattr(self, "last_agent_end", None)
                n_, kk_ = getattr(self, "_kerb_refused", (0, None))
                n_ = n_ + 1 if kk_ == k_ else 1
                self._kerb_refused = (n_, k_)
                if n_ == 2 and not self.done_all:
                    self.kerb_ask_lines = getattr(self, "kerb_ask_lines", 0) + 1
                    self.plot.push(f"kerb_ask_{self.kerb_ask_lines}", "There's a crossing right in front of me. Should I cross here?", t=self.now())
                continue
            elif (name in ("walk", "step", "cross") and _far_stop_last(said) and getattr(self, "_crossed_t", None) is not None
                    and self._crossed_t >= float(getattr(self, "last_agent_t0", None) or 0.0) - 1.0):
                # ped_m01: "Then cross and stop at the far kerb." said while the crossing was under way; the crossing ended,
                # and the model's walk on the same line took the user 134 m on to Fifth Avenue (ped_h02: a second "cross" took the user back
                # across Lexington). A cross-and-stop line ends at the far kerb.
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="the agent's line ended at the far kerb, and you have crossed")
                self.user.note("You did not move: you have crossed and stopped at the far kerb, as the agent asked. Say you are across and ask what next.")
                continue
            elif name in ("walk", "cross") and _no_walk_last(said):
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="the assistant's latest line said not to walk")
                self.user.note("You did not move: the agent told you not to walk.")
                continue
            elif name in ("walk", "cross") and STOP_WORD.search(said) and not GO_WORD.search(said):
                # (review F7.4) the latest line only said to stop or wait
                self.refused_move_attempts += 1
                self.event("user_move_refused", move=name, args=args, why="the assistant's latest line said to stop or wait")
                self.user.note("You did not move: the agent told you to stop or wait.")
                continue
            kerb = name in ("walk", "step") and self.walker.at_kerb()
            self.walker.turn_ctx = (self.last_agent_end, said)   # ped_h07: the agent line a turn answers
            res = await asyncio.to_thread(self.walker.act, name, args)
            self.last_move_t = self.now()
            if res.get("ok") and not res.get("repeat"):
                self.did_moves = (getattr(self, "did_moves", []) + [(name, args.get("direction"))])[-4:]
            self.event("user_move", move=name, args=args, ok=res.get("ok"), text=res.get("text"))
            if name in ("walk", "cross") and res.get("ok"):
                self._set_multi(said)
            if not res.get("ok") and name in ("walk", "step", "cross") and self.plot.opening_said and not self.done_all:
                # a
                # move that cannot be made is said, in a fixed line
                line = "I'm already at the corner." if kerb else "There's no crossing here." if name == "cross" else "I can't go any further this way."
                kind = None
                if "barrier" in str(res.get("text") or "").lower():
                    # ped_m09: a walk refused at a roadblock's barrier said "I can't go any further this way" (the 2D map
                    # knows no closures), so the agent never heard of the barrier
                    line, kind = WALK_END_LINES["barrier"], "barrier"
                elif not kerb and name != "cross":
                    line, kind = self._stuck_line(line)   # what is in front; the edge rule
                last_stuck = getattr(self, "_last_stuck", (None, -1e9))
                if kind == "edge_turn":
                    await self._edge_turn()
                elif kind is not None and line == last_stuck[0] and self.now() - last_stuck[1] < 4.0:
                    self.event("walk_end_line_repeat_dropped", line=line, ahead=kind)   # the same stuck line again within 4 s is not said twice
                else:
                    self._last_stuck = (line, self.now())
                    self.walk_end_lines = getattr(self, "walk_end_lines", 0) + 1
                    self.plot.push(f"walk_end_{self.walk_end_lines}", line, t=self.now())
                    self.event("walk_end_line", line=line, why="move failed", ahead=kind)
            if res.get("text"):
                self.user.note(res["text"])
            # "Turn around and head south" was a turn only; the walk was then refused for 150 s
            # ("no assistant line since the user's last move"). A turn around followed in the same turn by a go word walks on; a turn
            # around alone is answered by a fixed line, so the agent gets its turn and says what next.
            around_go = args.get("direction") == "around" and (bool(WR.THEN_TURN_RX.search(said)) or bool(re.search(r"\bturn (?:a)?round\b[^.!?]*\b(?:and|then)\b[^.!?]*\b(?:walk\w*|head|go|proceed|continue|keep)\b", said, re.I)))
            if name == "turn" and res.get("ok") and IN_PLACE.search(said) and self.walker.walking:
                # p1_h2: a turn "in place" said while walking stops the walk there
                res3 = await asyncio.to_thread(self.walker.act, "stop", {})
                self.event("user_move", move="stop", args={}, ok=res3.get("ok"), text=res3.get("text"), why="the turn was said in place")
            if (name == "turn" and res.get("ok") and not self.walker.walking and (args.get("direction") in ("left", "right") or around_go)
                    and not STOP_WORD.search(said) and not IN_PLACE.search(said) and not LOOK_RX.search(said)):   # (ped_e09: "Look to your right" walked on)
                # block motion: after a turn the user walks on, to the next intersection or the door
                res2 = await asyncio.to_thread(self.walker.act, "walk", {})
                self.event("user_move", move="walk", args={}, ok=res2.get("ok"), text=res2.get("text"), why="after the turn (block motion)")
                if res2.get("text"):
                    self.user.note(res2["text"])
            if (name == "turn" and res.get("ok") and args.get("direction") == "around" and not around_go
                    and not self.walker.walking and self.plot.opening_said and not self.done_all and self.goodbye_t is None):
                self.turned_lines = getattr(self, "turned_lines", 0) + 1
                self.plot.push(f"turned_{self.turned_lines}", "Turned around. Which way now?", t=self.now())
                self.event("turned_line", n=self.turned_lines)
            if (name == "turn" and res.get("ok") and args.get("direction") in ("left", "right") and not self.walker.walking
                    and self.plot.opening_said and not self.done_all and self.goodbye_t is None
                    and getattr(self, "_turn_said_key", None) != (self.last_agent_end, args.get("direction"), bool(res.get("repeat")))):
                # ped_h11, ped_h07: a turn in place was never reported, so the agent asked again ("Turn right to face the
                # crossing"); a person says they have turned, and says so when asked again for a turn already made. Once per agent line.
                self._turn_said_key = (self.last_agent_end, args.get("direction"), bool(res.get("repeat")))
                self.turned_lines = getattr(self, "turned_lines", 0) + 1
                line_ = f"I've already turned {args.get('direction')}." if res.get("repeat") else f"Okay, I've turned {args.get('direction')}."
                self.plot.push(f"turned_{self.turned_lines}", line_, t=self.now())
                self.event("turned_line", n=self.turned_lines, line=line_)
            moved = moved or (res.get("ok") and name == "turn" and not self.walker.walking)   # a turn on the spot: the walk may follow
        if moved and self.followups < 2 and self.user.kind != "stand_in":
            self.followups += 1
            self.followup_due = True
        elif not moved:
            self.followups = 0
        if d.say:
            line = d.say
            if d.plot_key == "opening":
                self.opening_t = now
                missed = self.gate.take_missed()
                if missed:
                    self.event("agent_opening_missed", **missed)
                if self.task.raw.get("opening_is_request") and self.task.stages and self.stage_k is None:
                    # the opening asks for the one stop: its leg starts here
                    self.plot.mark("request_ST1", now)
                    self._start_leg(0, now)
            goodbye_key = False
            if d.plot_key:
                self.plot.mark(d.plot_key, now)
                if d.plot_key.startswith("request_"):
                    sid = d.plot_key.split("_", 1)[1]
                    k = next(i for i, s in enumerate(self.task.stages) if s.id == sid)
                    self._start_leg(k, now)
                    if k > 0:
                        self.event("next_leg_requested", stage=sid, line=line)
                if d.plot_key == "goodbye" or (d.plot_key.startswith("arrived_") and self.done_all):   # the scripted arrival line is the goodbye of a last stage
                    goodbye_key = True
            self.mic.hint(line)
            self.silence.speaking("user", True, now)
            t0 = self.now()
            try:
                t_end = await self.voice.say(line)
            except Exception as e:  # noqa: BLE001 - the user's voice failed: our side
                self._end("user_voice_failed", f"{type(e).__name__}: {e}", fatal=True)
                return
            t_end = t_end if t_end is not None else self.now()
            self.silence.speaking("user", False, t_end)
            if goodbye_key and self.goodbye_t is None:
                self.goodbye_t = self.now()   # the 10 s wait for the agent's goodbye starts when the line has been said
            self._user_spoke_t = t_end   # p1r_h2: an agent turn split in two is joined only when the user did not speak between
            self.w_transcript({"t0": round(t0, 3), "t1": round(t_end, 3), "speaker": "user", "text": line, "source": d.source,
                               "plot": d.plot_key})
            self.user.said(line)
        if d.stop and self.goodbye_t is None:
            self.goodbye_t = self.now()

    # ------------------------------------------------------------------ the end
    def _finish(self, wall_s: float) -> dict:
        t_end = self.end_t if self.end_t is not None else self.now()
        try:
            meta = self.session.track.write(self.rec / "voice") if getattr(self.session, "track", None) is not None else None
        except Exception as e:  # noqa: BLE001
            meta = {"error": str(e)}
        self.silence.write(self.rec)
        ops = [{"tick": o["tick"], **{k: v for k, v in o.items() if k != "tick"}} for o in self.city.ops]
        (self.rec / "ops.jsonl").write_text("".join(json.dumps(o) + "\n" for o in ops))
        for w in (self.w_transcript, self.w_events, self.w_tools, self.w_sent, self.w_track, self.w_raw):
            w.close()
        legs = [{"stage": self.task.stages[lg.k].id, "t_request": round(lg.t_request, 3), "deadline": round(lg.deadline, 3),
                 "arrived_t": lg.arrived_t, "failed_t": lg.failed_t} for lg in self.legs]
        return {"ended_by": self.end_reason, "end_detail": self.end_detail, "end_t": round(t_end, 3), "fatal": self.fatal,
                "wall_s": round(wall_s, 1), "frames_sent": self.frames_sent, **({"no_vision": True, "frames_kept": self.frames_kept} if _NO_VISION else {}), "frame_errors": self.frame_errors, "legs": legs,
                "walked_m": round(self.walker.metres, 1), "agent_usd": round(self.usd_agent, 4), "user_usd": round(self.user.usd, 4),
                "refused_move_attempts": self.refused_move_attempts, "tool_caps": self.caps.snapshot() if hasattr(self.caps, "snapshot") else None,
                "voice": meta if isinstance(meta, dict) and "error" in meta else None, "silence": self.silence.record(),
                "cue_fired": {k: round(v, 3) for k, v in self.cue_fired.items()}, "messages": self.tools.messages,
                "undelivered_lines": [p_[0] for p_ in self.plot.pending], "live_close": getattr(self, "live_close", None),   # merge: for the VOID rules
                "routes_set": self.tools.routes_set}
