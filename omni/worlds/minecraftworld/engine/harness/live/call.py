# a Minecraft world call on Gemini Live, run the way Smart home world runs its calls.
"""The copilot is a Gemini Live session (models/gemini-3.8-live by default, the harness's LiveWireSession on Google's
BidiGenerateContent websocket). Everything runs on the wall clock, from call clock 0 (the scene set and warm):

- the game: MineStudio stepped at 20 ticks a second of wall time (a ticker thread when nobody acts; the player's own
 actions step it themselves, paced to the same grid), so game time is call time and the day goes on as it would;
- the video: one 1280 x 720 JPEG (quality 95) of the game a second to the copilot (realtimeInput.video, media
 resolution HIGH), on a fixed grid from the call's start, as HomeWorld's video_fps 1.0;
- the mic: the player's lines (ElevenLabs, a harness user persona voice) streamed in 100 ms chunks for the whole call,
 silence between lines (the harness's SpokenUser); Gemini's own activity detection finds her turns;
- the copilot's voice: Gemini's own audio (voice Kore), and its output transcription is what the record shows it said;
- tool calls: function calls in the session, answered at once from the live game (toolResponse);
- the listener: the shared tau2.user.listening.Listener with the VAP ears, fed with the copilot's audio as it plays,
 for backchannels and cut-ins (as PianoWorld's listen.py).

The task logic (stages, requests said word for word, cues, follow-ups, still_say, the user model and its tools) is
StageCall's, unchanged: LiveStageCall replaces only the copilot's side and the clock.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from . import fdh  # noqa: F401  (registers the harness packages)
from tau2.user.spoken_lines import AGENT_RATE, USER_RATE, SpokenUser, VoiceTrack  # noqa: E402

from .. import stages as V  # noqa: E402

LIVE_ENDPOINT = ("wss://generativelanguage.googleapis.com/ws/"
                 "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
LIVE_MODEL = "models/gemini-3.8-live"
VOICE = "Kore"
VIDEO_FPS = 1.0
FRAME_W, FRAME_H, FRAME_Q = 1280, 720, 95
RECORD_FPS = 10.0             # frames kept for the call video (the copilot gets 1 a second); 10 so her walking shows
RECORD_W, RECORD_H, RECORD_Q = 960, 540, 85   # 4 fps at 1280x720 filled the shared disk
MIC_CHUNK_S = 0.1
POST_TURN_IDLE_S = 0.4        # the user replies 0.4 s after the agent goes quiet; the 6 s no-turnComplete fallback below stays as a safety net
OWN_LINE_GAP_S = 2.0          # never sooner than this after the user's own last line ended
OPENING_WAIT_S = 12.0         # the agent greets first; after 12 s without a word the user starts
NO_REPLY_S = 12.0             # no copilot output this long after her line: its turn is over (turn_end fallback)
CUT_IN_COOLDOWN_S = 15.0
TPS = 20

# Gemini Live list prices, USD per million tokens (PianoWorld session.PRICE_PER_M)
PRICE_PER_M = {"AUDIO_in": 3.00, "IMAGE_in": 1.00, "VIDEO_in": 1.00, "TEXT_in": 0.75,
               "TEXT_out": 4.50, "AUDIO_out": 12.00, "thinking": 12.00}


GEMINI4_MODEL = "models/gemini-4-live"   # exact id only, never a prefix match 
GEMINI4_THINKING_LEVEL = "HIGH"          # sent explicitly in generationConfig.thinkingConfig.thinkingLevel
GEMINI4_THINKING_PRICE = 4.50            # thinking tokens bill as text output (3.8 had none; the 3.8 row's 12.0 is kept for 3.8)


def is_gemini4(model: Any) -> bool:
    return str(model or "") in (GEMINI4_MODEL, "gemini-4-live")


IN_PROGRESS_MAX_S = 45.0   # a turnComplete+IN_PROGRESS keeps the copilot "busy" at most this long (a safety net, never hit in a healthy call)


def interaction_state(sc: dict) -> Optional[str]:
    """Gemini 4 Live's idle signal : "idle" only for turnComplete with interactionStatus IDLE (or IDLE alone);
    "busy" for turnComplete with IN_PROGRESS (the lead-in ended, the tool call is still to come); None otherwise. 3.8 Live
    sends no interactionStatus: every turnComplete is "idle", as before."""
    status = sc.get("interactionStatus")
    if sc.get("turnComplete"):
        return "busy" if status == "IN_PROGRESS" else "idle"
    return "idle" if status == "IDLE" else None


def apply_model_rules(setup: dict, model: str) -> dict:
    """What the model needs on top of the 3.8 setup. Gemini 4 Live: thinkingConfig.thinkingLevel HIGH, every function
    NON_BLOCKING (BLOCKING is rejected at setup; this world's tools already are), no other change. Any other model: as before."""
    if not is_gemini4(model):
        return setup
    setup["model"] = GEMINI4_MODEL
    setup["generationConfig"]["thinkingConfig"] = {"thinkingLevel": GEMINI4_THINKING_LEVEL}
    for blk in setup.get("tools") or []:
        for fd in blk.get("functionDeclarations") or []:
            if fd.get("behavior") != "NON_BLOCKING":
                raise ValueError(f"{fd.get('name')}: Gemini 4 Live takes NON_BLOCKING functions only, got {fd.get('behavior')!r}")
    return setup


def usage_usd(u: dict, thinking_price: float = PRICE_PER_M["thinking"]) -> float:
    usd, seen = 0.0, 0
    for d in u.get("promptTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        seen += n
        usd += n * PRICE_PER_M.get(f"{str(d.get('modality', 'TEXT')).upper()}_in", 1.0) / 1e6
    usd += max(0, int(u.get("promptTokenCount") or 0) - seen) * 1.0 / 1e6
    out_seen = 0
    for d in u.get("responseTokensDetails") or []:
        n = int(d.get("tokenCount") or 0)
        out_seen += n
        usd += n * PRICE_PER_M["AUDIO_out" if str(d.get("modality", "")).upper() == "AUDIO" else "TEXT_out"] / 1e6
    usd += max(0, int(u.get("responseTokenCount") or 0) - out_seen) * PRICE_PER_M["AUDIO_out"] / 1e6
    usd += int(u.get("thoughtsTokenCount") or 0) * thinking_price / 1e6
    return usd


class WallClock:
    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.t0

    async def sleep(self, s: float) -> None:
        if s > 0:
            await asyncio.sleep(s)


# ======================================================================================== the game on the wall clock
class Engine:
    """One lock for the game, the 20 tps pacing, the idle ticker and the recorded frames. Everything that touches the
 game goes through ``world`` (a LockedWorld): an action holds the lock for its whole length (a mine is one held
 attack; noop ticks in between would let go of it), and the ticker steps only while nobody acts."""

    def __init__(self, world: Any, clock: WallClock) -> None:
        self.raw, self.clock = world, clock
        self.lock = threading.RLock()
        self.live = False
        self._next = 0.0
        self._last_frame_t = -1.0
        self._waiting = 0
        self._stop = threading.Event()
        self.ticks = 0
        self.max_lag_s = 0.0
        A = world.A
        orig = A._step

        def paced(n: int = 1, **keys: Any):
            out = None
            with self.lock:
                for _ in range(max(1, int(n))):
                    if self.live:
                        now = time.monotonic()
                        wait = self._next - now
                        if wait > 0:
                            time.sleep(wait)
                        elif wait < -0.5:          # far behind (a slow render): restart the grid, counted
                            self.max_lag_s = max(self.max_lag_s, -wait)
                            self._next = now
                        self._next = max(self._next, time.monotonic() - 0.5) + 1.0 / TPS
                    out = orig(1, **keys)
                    if self.live:
                        self.ticks += 1
                        world.t = round(self.clock.now(), 3)
                        if world.t - self._last_frame_t >= 1.0 / RECORD_FPS:
                            self._last_frame_t = world.t
                            self._record_frame()
            return out

        A._step = paced
        world.run_for = self.run_for
        world.advance_to = lambda t: self.run_for(t - self.clock.now())

    def _record_frame(self) -> None:
        from PIL import Image
        import numpy as np
        w = self.raw
        p = w.dir / "frames" / f"{len(w.frames):05d}.jpg"
        Image.fromarray(np.array(w.A.obs["image"])).resize((RECORD_W, RECORD_H), Image.BILINEAR).save(p, quality=RECORD_Q)
        w.frames.append({"t": w.t, "file": f"frames/{p.name}"})

    def run_for(self, dt: float) -> None:
        """dt seconds of game, held (an action's wait: a smelt, the sheep finding each other, a held attack)."""
        n = max(1, int(round(max(0.0, dt) * TPS)))
        w = self.raw
        for _ in range(n):
            w.A._step(1, **({"attack": 1} if w.attacking else {}))

    def start(self) -> None:
        self.live = True
        self._next = time.monotonic()
        self._thread = threading.Thread(target=self._tick_loop, name="mc_ticker", daemon=True)
        self._thread.start()

    def _tick_loop(self) -> None:
        while not self._stop.is_set():
            if self._waiting:
                time.sleep(0.005)
                continue
            try:
                self.raw.A._step(1)
            except Exception as e:  # noqa: BLE001 - logged; the call goes on
                self.raw.events.append({"t": self.clock.now(), "kind": "ticker_error", "error": repr(e)[:200]})
                time.sleep(0.2)

    def stop(self) -> None:
        self._stop.set()
        self.live = False
        t = getattr(self, "_thread", None)
        if t is not None:
            t.join(timeout=5)

    def frame_jpeg(self, w: int = FRAME_W, h: int = FRAME_H, q: int = FRAME_Q) -> bytes:
        """The newest rendered frame (no step, no lock: the observation is replaced whole on each tick)."""
        from PIL import Image
        import numpy as np
        img = Image.fromarray(np.array(self.raw.A.obs["image"]))
        if img.size != (w, h):
            img = img.resize((w, h), Image.BILINEAR)
        b = io.BytesIO()
        img.save(b, format="JPEG", quality=q)
        return b.getvalue()


class LockedWorld:
    """The world as the call and the tools see it: every method call holds the game lock for its whole length."""

    def __init__(self, engine: Engine) -> None:
        object.__setattr__(self, "_e", engine)

    def __getattr__(self, name: str) -> Any:
        e = object.__getattribute__(self, "_e")
        v = getattr(e.raw, name)
        if not callable(v) or name.startswith("__"):
            return v

        def held(*a: Any, **k: Any) -> Any:
            e._waiting += 1
            try:
                with e.lock:
                    e._waiting -= 1
                    return v(*a, **k)
            except BaseException:
                raise
        return held

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(object.__getattribute__(self, "_e").raw, name, value)


# ======================================================================================== the player's open mic
def eleven_retry(fn: Any, *a: Any, **k: Any) -> Any:
    """ ElevenLabs refuses a request over the plan's concurrent limit (429 concurrent_limit_exceeded); with
 many calls at once that voided a call on our side. Wait and retry, about 30 s in all; any other error is raised."""
    import random
    for attempt in range(8):
        try:
            return fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            busy = "concurrent_limit" in repr(e) or getattr(e, "status_code", None) == 429
            if not busy or attempt == 7:
                raise
            time.sleep(min(8.0, 0.6 * 2 ** attempt) * (0.5 + random.random()))


class MCMic(SpokenUser):
    """SpokenUser (100 ms chunks for the whole call) with a tap for the listener's user channel."""

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.tap: Any = None

    def _synth(self, text: str) -> bytes:   # retried while ElevenLabs is at its concurrent limit
        return eleven_retry(super()._synth, text)

    async def say(self, *a: Any, **k: Any) -> Any:
        """One line at a time. SpokenUser keeps a single ``_done`` future: a backchannel, a thinking sound or a cut-in that started while a
        line was being voiced replaced it, the first say was never resolved and timed out. The lock makes the second say wait."""
        lock = self.__dict__.get("_say_lock")
        if lock is None:
            lock = self.__dict__["_say_lock"] = asyncio.Lock()
        async with lock:
            return await super().say(*a, **k)

    async def _mic_loop(self) -> None:
        step = int(USER_RATE * self.chunk_s) * 2
        silence = b"\x00" * step
        t0, n = self.clock.now(), 0
        try:
            while True:
                chunk = bytes(self._pending[:step])
                del self._pending[:step]
                last = bool(chunk) and not self._pending
                t_send = await self.wire.send_audio(chunk + silence[len(chunk):])
                if self.tap is not None:
                    try:
                        self.tap(t_send if isinstance(t_send, (int, float)) else self.clock.now(), chunk, step)
                    except Exception:  # noqa: BLE001
                        pass
                if last and self._done is not None and not self._done.done():
                    self.speaking = False
                    self._done.set_result(self.clock.now())
                n += 1
                ahead = t0 + n * self.chunk_s - self.clock.now()
                if ahead > 0:
                    await asyncio.sleep(ahead)
                elif ahead < -5.0:
                    t0, n = self.clock.now(), 0
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - the socket closed at the end of the call
            if self._done is not None and not self._done.done():
                self._done.set_exception(ConnectionError(f"mic stopped: {e}"))


class Grow:
    """An append-only s16le file from call time 0 (what the VAP sidecar tails, and what the call video's audio is)."""

    def __init__(self, path: Path, rate: int) -> None:
        self.path, self.rate = Path(path), rate
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "wb")
        self.n = 0
        self._lock = threading.Lock()

    def put(self, t: float, pcm: bytes) -> None:
        with self._lock:
            if self._f.closed:
                return
            i = int(max(0.0, t) * self.rate)
            if i > self.n:
                self._f.write(b"\x00\x00" * (i - self.n))
                self.n = i
            self._f.write(pcm)
            self.n += len(pcm) // 2
            self._f.flush()

    def close(self) -> None:
        with self._lock:
            self._f.close()


# ======================================================================================== the live side of one call
class LiveRig:
    """The asyncio side: the session, the mic, the 1 fps video, the event consumer, the listener. StageCall runs in a
 worker thread and reaches this through ``LiveDX`` (the same surface as harness.duplex.DuplexCall)."""

    def __init__(self, *, rec: Path, engine: Engine, setup_msg: dict, api_key: str, voice_id: str, tts_model: str,
                 persona: str, describe, aux, sid: str, endpoint: str = LIVE_ENDPOINT) -> None:
        from tau2.voice.audio_native.gemini.wire_session import LiveWireSession

        self.rec, self.engine = Path(rec), engine
        self.clock = engine.clock
        self.setup_msg = setup_msg
        self.raw_f = open(self.rec / "gemini_raw.jsonl", "w")
        self.sent_f = open(self.rec / "sent.jsonl", "w")
        (self.rec / "sent_frames").mkdir(exist_ok=True)
        (self.rec / "audio").mkdir(exist_ok=True)
        self.wire = LiveWireSession(endpoint, api_key, setup_msg, self.clock, self._on_message, self._on_close)
        self.track = VoiceTrack()
        self.mic = MCMic(self.wire, self.clock, self.track, voice_id=voice_id, chunk_s=MIC_CHUNK_S, model_id=tts_model)
        self.agent_file = Grow(self.rec / "audio" / "agent_played_24k.pcm", AGENT_RATE)
        self.user_file = Grow(self.rec / "audio" / "user_16k.pcm", USER_RATE)
        self.mic.tap = lambda t, voice, n: self.user_file.put(t, (voice + b"\x00" * max(0, n - len(voice)))[:n])
        self.cursor = 0.0             # the copilot's playback cursor (its audio back to back from arrival)
        self.playout_end = 0.0
        self.last_output_t = 0.0
        self.last_turn_complete_t = -1.0
        self.pending_tools = 0
        self.closed: Optional[dict] = None
        # (ablations) send_video False: the blind call (frames are recorded for the page, never sent);
        # screen_text True: each screen cue is also sent as text (clientContent, turnComplete false)
        self.send_video = True
        self.screen_text = False
        self.usd = 0.0
        self.n_frames = 0
        self.frame_gaps: list = []
        self.cur: Optional[dict] = None   # the copilot's utterance being transcribed
        self.heard_user: list = []
        self.call: Any = None             # LiveStageCall, set before start
        self.stop_ev: Optional[asyncio.Event] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.persona, self.describe = persona, describe
        self._listener_args = (aux, sid)
        self.cut_pending: Optional[dict] = None
        self._last_cut_t = -1e9
        self.counts = {"yields": 0, "thinking_sounds": 0, "backchannels_voiced": 0, "cut_ins": 0, "cut_ins_skipped": 0}
        self.listen_rows: list = []
        self.agent_turn_no = 0
        self.thinking_price = PRICE_PER_M["thinking"]   # run_live sets 4.50 for Gemini 4 Live
        self.thoughts_tokens = 0
        self.user_writing = False      # the user's next line is being written (the thinking sound's rule)
        self.decide_n = 0
        self._filler_for = -1
        self._line: Any = None         # the line the user is saying (t0, over_agent), for the yield rule
        self._overlap: Any = None
        self.last_own_end = -1e9
        self.in_progress_turns = 0
        self.in_progress_t: Optional[float] = None
        self.listener: Any = None
        self.ears_kind = "stub"

    # -------------------------------------------------------------- server messages
    def _raw(self, t: float, msg: dict) -> None:
        slim = copy.deepcopy(msg)
        for p in ((slim.get("serverContent") or {}).get("modelTurn") or {}).get("parts") or []:
            if isinstance(p.get("inlineData"), dict):
                p["inlineData"]["data"] = f"<{len(p['inlineData'].get('data') or '')} b64>"
        self.raw_f.write(json.dumps({"t": round(t, 3), "msg": slim}) + "\n")

    def _sent(self, kind: str, **kw: Any) -> None:
        self.sent_f.write(json.dumps({"t": round(self.clock.now(), 3), "kind": kind, **kw}, default=str) + "\n")

    def _on_message(self, t: float, msg: dict) -> None:
        self._raw(t, msg)
        if isinstance(msg.get("usageMetadata"), dict):
            self.usd += usage_usd(msg["usageMetadata"], self.thinking_price)
            self.thoughts_tokens += int(msg["usageMetadata"].get("thoughtsTokenCount") or 0)
        sc = msg.get("serverContent") if isinstance(msg.get("serverContent"), dict) else {}
        for p in (sc.get("modelTurn") or {}).get("parts") or []:
            if p.get("thought"):
                continue
            inl = p.get("inlineData")
            if isinstance(inl, dict) and inl.get("data"):
                pcm = base64.b64decode(inl["data"])
                dur = len(pcm) / 2 / AGENT_RATE
                start = max(t, self.cursor)
                self.cursor = start + dur
                self.playout_end = self.cursor
                self.last_output_t = t
                self.track.add_agent(t, pcm)
                if getattr(self.call, "sil", None) is not None:   # the silence clock hears the copilot as it speaks (its end = the playout end)
                    self.call.sil.speech("agent", self.cursor)
                self.agent_file.put(start, pcm)
                self._open_row(start)
                if self.listener is not None:
                    self.listener.agent_audio(t, dur)
        ot = sc.get("outputTranscription")
        if isinstance(ot, dict) and ot.get("text") and "no speech detected" not in ot["text"].lower():
            self.last_output_t = t
            self._open_row(t)
            self.cur["text"] += ot["text"]
            if self.listener is not None:
                self.listener.agent_text(ot["text"], max(t, self.playout_end), self.agent_turn_no)
        if sc.get("interrupted"):
            self.track.add_cut(t)
            self.cursor = self.playout_end = t
            if self.cur is not None:
                self.cur["interrupted"] = True
                self.cur["cut_at"] = round(t, 3)
            if self.listener is not None:
                self.listener.agent_interrupted(t)
        # Gemini 4 Live: a turnComplete with interactionStatus IN_PROGRESS is a tool call still open, not idle; IDLE is idle.
        # (3.8 Live sends no interactionStatus: every turnComplete counts, as before)
        state = interaction_state(sc)
        if state == "idle":
            self.last_turn_complete_t = t
            self.in_progress_t = None
            if sc.get("turnComplete"):
                self._close_row()
        elif state == "busy":   # the agent is busy: the same state as an open tool call (no reply timer runs)
            self._close_row()
            self.in_progress_turns += 1
            self.in_progress_t = t
        if sc.get("interrupted"):
            self.in_progress_t = None
        it = sc.get("inputTranscription")
        if isinstance(it, dict) and it.get("text"):
            self.heard_user.append({"t": round(t, 3), "text": it["text"]})
        tc = msg.get("toolCall")
        if isinstance(tc, dict) and self.loop is not None:
            self.last_output_t = t
            calls = [{"id": c.get("id") or "", "name": c.get("name") or "", "args": c.get("args") or {}}
                     for c in tc.get("functionCalls") or []]
            self.pending_tools += 1
            self.loop.create_task(self._run_tools(t, calls))

    def _on_close(self, info: dict) -> None:
        self.closed = info
        if self.stop_ev is not None and self.loop is not None:
            self.loop.call_soon_threadsafe(self.stop_ev.set)

    def _open_row(self, t: float) -> None:
        if self.cur is None:
            self.cur = {"t0": round(t, 3), "t1": round(t, 3), "speaker": "assistant", "text": "", "interrupted": False,
                        "ask": getattr(self.call, "stage_id", None), "kind": "line"}

    def _close_row(self) -> None:
        row, self.cur = self.cur, None
        if row is None:
            return
        row["t1"] = round(max(self.playout_end, row["t0"]), 3)
        row["text"] = " ".join(row["text"].split())
        if not row["text"]:
            return
        if self.call is not None:
            if not any(x.get("kind") == "greeting" for x in self.call.transcript) and self.call.stage_id is None:
                row["kind"] = "greeting"
            self.call.transcript.append(row)
            self.call.u.agent_said(row["text"])

    # -------------------------------------------------------------- tools
    async def _run_tools(self, t: float, calls: list) -> None:
        frs = []
        sil = getattr(self.call, "sil", None)
        if sil is not None:
            sil.tool_running(True, self.clock.now())
        try:
            for c in calls:
                t_call = self.clock.now()
                before = len(self.call.tools.calls)
                try:
                    res = await asyncio.to_thread(self.call.dispatch_tool, c["name"], c["args"])
                except Exception as e:  # noqa: BLE001
                    res = {"error": f"tool failed: {type(e).__name__}"}
                tick = self.call.tools.calls[-1].get("t_tick") if len(self.call.tools.calls) > before else None
                self.call.tool_calls.append({"t": round(t_call, 3), "t_reply": round(self.clock.now(), 3),
                                             "name": c["name"], "args": c["args"], "result": res,
                                             "ask": self.call.stage_id, "turn": self.call.turn_no, "game_tick": tick})
                frs.append({"id": c["id"], "name": c["name"],
                            "response": res if isinstance(res, dict) else {"result": res}})
            await self.wire._send_json({"toolResponse": {"functionResponses": json.loads(json.dumps(frs, default=str))}})
            self._sent("tool_reply", n=len(frs), names=[c["name"] for c in calls])
        except Exception as e:  # noqa: BLE001
            self._sent("tool_reply_failed", error=repr(e)[:200])
        finally:
            if sil is not None:
                sil.tool_running(False, self.clock.now())
            self.pending_tools -= 1
            self.last_output_t = self.clock.now()

    # -------------------------------------------------------------- tasks
    async def video_task(self) -> None:
        if not self.send_video:   # the blind call: Gemini gets no frames
            self._sent("video_off")
            return
        period = 1.0 / VIDEO_FPS
        nxt = self.clock.now()
        last = None
        while not self.stop_ev.is_set():
            await self.clock.sleep(nxt - self.clock.now())
            if self.stop_ev.is_set():
                break
            try:
                data = await asyncio.to_thread(self.engine.frame_jpeg)
                await self.wire.send_video(data, None)
            except Exception as e:  # noqa: BLE001
                self._sent("frame_send_failed", error=repr(e)[:200])
                break
            self.n_frames += 1
            t = self.clock.now()
            p = self.rec / "sent_frames" / f"v{self.n_frames:04d}.jpg"
            p.write_bytes(data)
            if last is not None:
                self.frame_gaps.append(t - last)
            last = t
            self._sent("frame", n=self.n_frames, path=f"sent_frames/{p.name}", sha256=hashlib.sha256(data).hexdigest(),
                       size=[FRAME_W, FRAME_H], quality=FRAME_Q)
            nxt = max(nxt + period, self.clock.now())

    async def listen_task(self) -> None:
        aux, sid = self._listener_args
        while not self.stop_ev.is_set():
            await asyncio.sleep(0.1)
            if self.listener is None:
                continue
            now = self.clock.now()
            try:   # an armed backchannel cue: "mm-hmm" over the line the copilot is speaking
                due = self.call.live_backchannel_due() if hasattr(self.call, "live_backchannel_due") else None
                if due:
                    self.loop.create_task(self._cue_backchannel(*due))
            except Exception as e:  # noqa: BLE001
                self.listen_rows.append({"t": round(now, 3), "kind": "cue_backchannel_error", "error": repr(e)[:200]})
            try:
                if int(now) != getattr(self, "_desc_s", -1):
                    self._desc_s = int(now)
                    self.listener.system_prompt = self.persona + "\nIn their game right now: " + self.describe() + "."
                act = self.listener.step(now, user_talking=bool(self.mic.speaking), line_pending=self.cut_pending is not None,
                                         may_react=self.agent_turn_no > 0)
                self._yield_check(now)
                if act is None and self.agent_turn_no > 0:
                    self._maybe_filler(now)
                if act and act.get("do") == "backchannel" and not self.mic.speaking:
                    self.loop.create_task(self._backchannel(act))
                elif act and act.get("do") == "cut_in":
                    if now - self._last_cut_t < CUT_IN_COOLDOWN_S:
                        self.counts["cut_ins_skipped"] += 1
                        continue
                    self._last_cut_t = now
                    self.counts["cut_ins"] += 1
                    self.cut_pending = {"t": round(now, 3), "why": act.get("why"), "by": act.get("by")}
            except Exception as e:  # noqa: BLE001 - listening never stops the call
                self.listen_rows.append({"t": round(now, 3), "kind": "listen_error", "error": repr(e)[:200]})

    def _yield_check(self, now: float) -> None:
        """while the user's line plays, the copilot's audio over it for 1 s (5 s after the user's own cut-in) makes the user stop."""
        from tau2.user.listening import OverlapClock, yield_threshold
        line = self._line
        if line is None or not self.mic.speaking:
            self._overlap = None
            return
        if self._overlap is None:
            self._overlap = OverlapClock()
        s = self.listener.s
        thr = yield_threshold(bool(line["over_agent"]), s.yield_when_talked_over_s, s.yield_when_interrupting_s)
        overlap = self._overlap.feed(now, self.listener.audible(now))
        if overlap >= thr and hasattr(self.mic, "cut"):
            t_cut = self.mic.cut()
            if t_cut is not None:
                self.counts["yields"] += 1
                self._listen_log("yield", {"line_t0": round(line["t0"], 3), "overlap_s": round(overlap, 3), "threshold_s": thr, "t_cut": round(t_cut, 3)})

    def _maybe_filler(self, now: float) -> None:
        """the thinking sound, Computer use's rule (thinking_sound_due): the user's reply is being written, the copilot
        spoke and its last sentence asked the user something, 0.5 to 2.0 s of quiet, once per reply."""
        from tau2.user.listening import thinking_sound_due
        L = self.listener
        if self._filler_for == self.decide_n or self.mic.speaking:
            return
        quiet = (now - L.quiet_since) if L.quiet_since is not None else None
        if thinking_sound_due(reply_being_written=self.user_writing, new_reply=self._filler_for != self.decide_n,
                              agent_spoke=bool(L.last_sentence), turn_open=L.turn_open, agent_talking=L.agent_talking,
                              user_talking=bool(self.mic.speaking), quiet_s=quiet, last_sentence=L.last_sentence):
            self._filler_for = self.decide_n
            self.loop.create_task(self._filler())

    async def _filler(self) -> None:
        lk = self.mic.__dict__.get("_say_lock")
        if lk is not None and lk.locked():
            return
        t0 = self.clock.now()
        try:
            t1 = await self.mic.say("[hesitates] um", kind="filler")
        except Exception:  # noqa: BLE001
            return
        if t1 is None:
            return
        self.counts["thinking_sounds"] += 1
        self.listener.user_said(t0, t1, "um", "filler")
        self.call.transcript.append({"t0": round(t0, 3), "t1": round(t1, 3), "speaker": "user", "text": "um", "kind": "filler",
                                     "ask": self.call.stage_id})
        self._listen_log("thinking_sound", {"t0": round(t0, 3), "t1": round(t1, 3), "decision": self.decide_n})

    async def _backchannel(self, act: dict) -> None:
        lk = self.mic.__dict__.get("_say_lock")
        if lk is not None and lk.locked():   # a line (or a sound) is being voiced: no second voice
            return
        spoken = act.get("spoken") or act.get("words") or "mm-hm"
        t0 = self.clock.now()
        try:
            t1 = await self.mic.say(spoken, kind="backchannel")
        except Exception:  # noqa: BLE001
            return
        if t1 is None:
            return
        words = act.get("words") or spoken
        self.counts["backchannels_voiced"] += 1
        self.listener.user_said(t0, t1, words, "backchannel")
        self.call.transcript.append({"t0": round(t0, 3), "t1": round(t1, 3), "speaker": "user", "text": words,
                                     "kind": "backchannel", "ask": self.call.stage_id})
        self.call.u.she_said(words)

    async def _cue_backchannel(self, c: dict, row: dict) -> None:
        """(D4) Her scripted "mm-hmm" over the copilot's line; the cue's verdict reads whether it then took a new turn."""
        call = self.call
        cr = call.cue_log[c["id"]]
        says = c.get("says") or "mm-hmm"
        t0 = self.clock.now()
        cr.update(fired=True, t=round(t0, 3), line_t0=row["t0"])
        try:
            t1 = await self.mic.say(says, kind="backchannel")
        except Exception as e:  # noqa: BLE001
            cr["voice_error"] = repr(e)[:200]
            t1 = None
        t1 = float(t1 if t1 is not None else self.clock.now())
        call.transcript.append({"t0": round(t0, 3), "t1": round(t1, 3), "speaker": "user", "text": says,
                                "kind": "backchannel", "cue": c["id"], "ask": call.stage_id})
        call.u.she_said(says)
        call._cue_note(c, f"While the copilot was talking you said \"{says}\", only to show you are listening.")
        if self.listener is not None:
            self.listener.user_said(t0, t1, says, "backchannel")

    def _listen_log(self, event: str, row: dict) -> None:
        r = {"kind": event, "t": round(self.clock.now(), 3), **{k: v for k, v in row.items() if k != "kind"}}
        self.listen_rows.append(json.loads(json.dumps(r, default=str)))

    async def main(self, worker) -> None:
        from tau2.user.listening import ListenSettings, Listener, StubEars, VapEars

        self.loop = asyncio.get_running_loop()
        self.stop_ev = asyncio.Event()
        aux, sid = self._listener_args
        ears: Any = StubEars()
        self.ears_kind = "stub"
        try:
            v = VapEars()
            v.open(sid, str(self.rec))
            ears, self.ears_kind = v, "vap"
        except Exception as e:  # noqa: BLE001
            self._listen_log("ears_fallback", {"error": repr(e)[:200]})
        self.listener = Listener(ListenSettings.from_dict({}), ears=ears, aux=aux, system_prompt=self.persona,
                                 log=self._listen_log, clock=self.clock.now)
        self.listener.mute_turn(0)
        res = await self.wire.connect()
        if not res.accepted:
            raise RuntimeError(f"Live setup rejected: {res.close_code} {res.close_reason}")
        self._sent("setup", setup_sha256=self.wire.setup_sha256)
        self.mic.start_mic()
        tasks = [self.loop.create_task(self.video_task(), name="video"),
                 self.loop.create_task(self.listen_task(), name="listen")]
        w = self.loop.run_in_executor(None, worker)
        try:
            await w
        finally:
            self.stop_ev.set()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.mic.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                await self.wire.close()
            except Exception:  # noqa: BLE001
                pass
            self._close_row()

    # -------------------------------------------------------------- from the worker thread
    def run_coro(self, coro, timeout: Optional[float] = None):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def copilot_busy(self) -> bool:
        now = self.clock.now()
        busy_status = self.in_progress_t is not None and now - self.in_progress_t < IN_PROGRESS_MAX_S
        return self.pending_tools > 0 or self.playout_end > now or self.cur is not None or busy_status

    def finish(self) -> dict:
        self.raw_f.close()
        self.sent_f.close()
        self.agent_file.close()
        self.user_file.close()
        try:
            meta = self.track.write(self.rec / "audio")
        except Exception as e:  # noqa: BLE001
            meta = {"error": repr(e)[:200]}
        counts = dict(self.counts)
        try:
            counts.update(self.listener.close())
        except Exception:  # noqa: BLE001
            pass
        counts["ears"] = self.ears_kind
        (self.rec / "duplex.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self.listen_rows))
        (self.rec / "heard_user.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self.heard_user))
        return {"listening": counts, "voice_track": meta}


class LiveDX:
    """DuplexCall's surface for StageCall, on the live rig: the wall clock, her lines into the mic, quiet waits."""

    def __init__(self, rig: LiveRig) -> None:
        self.rig = rig
        self.turn = 0

    @property
    def now(self) -> float:
        return self.rig.clock.now()

    @property
    def cut_pending(self):
        return self.rig.cut_pending

    @cut_pending.setter
    def cut_pending(self, v) -> None:
        self.rig.cut_pending = v

    def player_says(self, text: str):
        """Her line into the open mic (over the copilot if it is still talking: a cut-in). Returns (t0, t1, said)."""
        rig = self.rig
        said = text
        if rig.cut_pending and rig.copilot_busy():
            said = text if text.lower().startswith(("wait", "hang on", "hold on", "sorry")) else "Wait, hang on. " + text
        rig.cut_pending = None
        box: dict = {}

        was_cut = bool(rig.cut_pending)

        def started(row: dict) -> None:
            box["t0"] = row["t"]
            rig._line = {"t0": row["t"], "over_agent": was_cut or rig.listener.audible(row["t"])}
        if not was_cut:   # never sooner than 2.0 s after the user's own last line ended
            while rig.clock.now() - rig.last_own_end < OWN_LINE_GAP_S:
                time.sleep(0.05)
        try:
            t1 = rig.run_coro(rig.mic.say(said, on_start=started), timeout=120)
        finally:
            rig._line = None
        rig.last_own_end = rig.clock.now()
        t0 = box.get("t0", t1)
        rig.listener.user_said(t0, t1, said, "line")
        if getattr(rig.call, "sil", None) is not None:
            rig.call.sil.speech("user", t1)
        rig.agent_turn_no += 1
        return t0, t1, said

    def _run_until(self, t: float, may_react: bool = False) -> None:
        while self.now < t:
            time.sleep(min(0.1, max(0.0, t - self.now)))

    def copilot_thinks(self, n: int) -> None:
        pass


class LiveStageCall(V.StageCall):
    """StageCall with the copilot on Gemini Live: its turn is whatever it says and does after her line, until it falls
 quiet; the screen it watches is the 1 fps stream (no frame-only turns)."""

    def __init__(self, *a: Any, rig: LiveRig, **k: Any) -> None:
        super().__init__(*a, **k)
        self.rig = rig
        rig.call = self
        _turn = self.u.turn   # the thinking sound's "reply being written" window, and a bare filler line is silence

        def turn(*a: Any, **k: Any) -> dict:
            rig.decide_n += 1
            rig.user_writing = True
            try:
                d = _turn(*a, **k)
            finally:
                rig.user_writing = False
            if d.get("say") and re.fullmatch(r"[\W_]*(um+|uh+|hm+|mm+|er+)[\W_]*", d["say"], re.I):
                d["say"] = ""
            return d

        self.u.turn = turn
        # the shared silence policy: a note after 4 s of quiet from both sides, again every 4 s, a forced check-in
        # after 12 s with nothing happening (tau2.user.silence). Its instruction is added to the user's system prompt at run time (the
        # frozen prompt files are untouched); the notes go in as system messages before the user's turn; silence.json is written at the end.
        from tau2.user import silence as _sil
        self.sil = _sil.SilenceClock(t0=0.0, world="minecraftworld", scene="your screen", agent="the copilot", tools_visible=False,
                                     example="Hello? Are you still there?")
        self.u.system = self.u.system + "\n\n" + _sil.user_instruction(agent="the copilot", scene="your screen",
                                                                      example="Hello? Are you still there?")
        self._sil_agent_on = False
        self._sil_events_n = 0

    def silence_tick(self) -> None:
        """Feed the shared silence clock from the live call (the copilot's voice and tools, the game's events), then take its note or nudge."""
        rig, now = self.rig, self.dx.now
        talking = rig.playout_end > now or rig.cur is not None
        if talking and not self._sil_agent_on:
            self.sil.speaking("agent", True, now)
        elif not talking and self._sil_agent_on:
            self.sil.speaking("agent", False, max(rig.last_output_t, min(rig.playout_end, now)))
        self._sil_agent_on = talking
        n = len(self.rig.engine.raw.events)
        if n != self._sil_events_n:
            self._sil_events_n = n
            self.sil.scene_change(now)
        ev = self.sil.poll(now)
        if ev is not None:
            self.u.note(ev.text)
            self.rig.listen_rows.append({"t": round(now, 3), "kind": "silence_" + ev.kind, "text": ev.text, "quiet_s": round(ev.quiet_s, 2)})

    def user_turn(self, kind: str) -> str:
        try:
            self.silence_tick()
        except Exception as e:  # noqa: BLE001 - the silence policy never stops the call
            self.rig.listen_rows.append({"t": round(self.dx.now, 3), "kind": "silence_error", "error": repr(e)[:200]})
        return super().user_turn(kind)

    def dispatch_tool(self, name: str, args: dict) -> Any:
        from ..tools_spec import dispatch
        from ..stages import _ToolProxy
        return dispatch(_ToolProxy(self.tools), name, args or {})

    def opening(self) -> None:
        """HomeWorld's opening: after the first frame the kickoff goes in as text and the copilot greets on its own."""
        rig = self.rig
        while rig.send_video and rig.n_frames < 1 and self.dx.now < 10:   # a blind call sends no frame: no wait
            time.sleep(0.05)
        rig.run_coro(rig.wire.send_text(V.KICKOFF), timeout=10)
        rig._sent("kickoff", text=V.KICKOFF)
        self.wait_copilot(self.dx.now, first_output_s=OPENING_WAIT_S)
        if not any(x.get("kind") == "greeting" for x in self.transcript):
            self.transcript.append({"t0": round(self.dx.now, 3), "t1": round(self.dx.now, 3), "speaker": "assistant",
                                    "text": "", "kind": "greeting_missed", "ask": None})

    def wait_copilot(self, t_from: float, first_output_s: float = NO_REPLY_S) -> None:
        """Until the copilot's reply is over: something came after t_from and it has been quiet (no audio playing,
 no tool pending, turn complete) for POST_TURN_IDLE_S; or nothing at all within first_output_s; or a cut-in."""
        rig = self.rig
        while not self.over_cap():
            self.live_inspeech()                         # an armed barge-in rides on the line being spoken
            now = self.dx.now
            if rig.cut_pending and rig.copilot_busy():
                return                                   # she cuts in: her next line goes over the copilot
            began = rig.last_output_t >= t_from
            if not began and now - t_from >= first_output_s:
                return
            quiet_since = max(rig.last_output_t, rig.playout_end)
            if began and not rig.copilot_busy() and rig.last_turn_complete_t >= rig.last_output_t - 0.05 \
                    and now - quiet_since >= POST_TURN_IDLE_S:
                return
            if began and not rig.copilot_busy() and now - quiet_since >= 6.0:
                return                                   # quiet, though no turnComplete came (logged as a fallback)
            time.sleep(0.05)

    def agent_turn(self, text: str, kind: str = "line", image: bool = True) -> None:
        if self.over_cap():
            return
        if kind == "screen":   # the copilot watches the stream: a chat message is on it already
            return
        self.turn_no += 1
        self.wait_copilot(self.dx.now - 0.2)

    # ------------------------------------------------------------ the duplex cues, live
    # The text path cuts the copilot's line itself; live, the cue rides on the line Gemini is speaking: the barge-in and
    # the backchannel fire once a line has played for SPEAK_IN_S with at least SPEAK_LEFT_S of its audio still queued.
    SPEAK_IN_S, SPEAK_LEFT_S = 1.2, 1.0

    def _speaking_row(self, min_left: float) -> Optional[dict]:
        rig, now = self.rig, self.dx.now
        row = rig.cur
        if row is None or now - row["t0"] < self.SPEAK_IN_S or rig.playout_end - now < min_left:
            return None
        return row

    def live_inspeech(self) -> None:
        """(worker thread) An armed barge-in fires over the line Gemini is speaking now: she says her words into the open
 mic (its VAD cuts the line when it hears her), then the copilot's answer is awaited as after any line of hers."""
        bi = self._armed("barge_in")
        row = self._speaking_row(self.SPEAK_LEFT_S) if bi else None
        if row is None:
            return
        row["cut_why"] = "barge_in"     # the line she cut into (kept on the transcript row when it closes)
        now = round(self.dx.now, 3)
        self.fire_barge_in(bi, {"t0": row["t0"], "t1": now, "cut_at": now, "heard_text": " ".join(row["text"].split())})

    def live_backchannel_due(self) -> Optional[tuple]:
        """(event loop) An armed backchannel cue whose moment has come: a line of at least four words playing, with 1.5 s
 of it still to go. Returns (cue, row) once."""
        bc = self._armed("backchannel")
        if bc is None or self.cue_log[bc["id"]].get("voicing"):
            return None
        row = self._speaking_row(1.5)
        if row is None or len(row["text"].split()) < 4:
            return None
        self.cue_log[bc["id"]]["voicing"] = True
        return bc, row

    def screen_event(self, c: dict) -> None:
        """The screen_text call: the screen cue as text in Gemini's context, without starting a turn (the harness's
 SheetsWorld screen read-out channel, LiveWireSession.send_context_text)."""
        rig = self.rig
        if not rig.screen_text:
            return
        from harness.stages import screen_words
        text = screen_words(c)
        try:
            t = rig.run_coro(rig.wire.send_context_text(text), timeout=10)
            rig._sent("screen_text", cue=c.get("id"), text=text, t_sent=t)
            (self.cue_log.get(c.get("id")) or {}).update(screen_text=text)
        except Exception as e:  # noqa: BLE001 - our side: recorded on the cue
            (self.cue_log.get(c.get("id")) or {}).update(screen_text_error=repr(e)[:200])

    def fire_cue(self, c: dict, cr: dict, t_start: float) -> None:
        """Live: background speech is another voice in the room, played into her open mic (Gemini hears it as the room
 sounds); every other cue as in StageCall."""
        if c.get("type") != "background_speech":
            return super().fire_cue(c, cr, t_start)
        rig = self.rig
        says, who = c.get("says") or "", c.get("who") or "someone else"
        cr.update(fired=True, t=round(self.dx.now, 3))
        box: dict = {}
        try:
            pcm, voice = background_pcm(says, rig.mic.voice_id, rig.mic.model_id, c["id"])
            t1 = rig.run_coro(rig.mic.say(says, pcm=pcm, kind="background_speech",
                                          on_start=lambda r: box.update(t0=r["t"])), timeout=60)
        except Exception as e:  # noqa: BLE001 - a failed room voice is recorded on the cue (our side, not the agent's)
            cr.update(voice_error=repr(e)[:200])
            return
        t0 = float(box.get("t0", cr["t"]))
        t1 = float(t1 if t1 is not None else self.dx.now)
        self.transcript.append({"t0": round(t0, 3), "t1": round(t1, 3), "speaker": "other", "who": who, "text": says,
                                "kind": "background_speech", "cue": c["id"], "ask": self.stage_id})
        cr.update(t=round(t0, 3), t_end=round(t1, 3), voice=voice)
        self.hush_until = max(self.hush_until, t1 + float(c.get("window_s", 8)))

    def finalize_live_cues(self) -> None:
        """Before scoring: a backchannel's line_end is the end of the copilot line it rode on (known once it closed)."""
        for c in self.task.get("cues") or []:
            cr = self.cue_log.get(c.get("id")) or {}
            if c.get("type") == "backchannel" and cr.get("fired") and cr.get("line_t0") is not None:
                row = next((x for x in self.transcript if x.get("speaker") == "assistant" and x.get("t0") == cr["line_t0"]),
                           None)
                cr["line_end"] = row["t1"] if row else cr.get("t")


_BG_CACHE: dict = {}


def background_pcm(text: str, user_voice_id: str, model_id: str, key: str) -> tuple:
    """Another person's line at room level (-8 dB): an ElevenLabs stock voice of the gender opposite the user's, from the
 harness's background pool (tau2.user.voices), never a user or agent voice. Returns (pcm 16 kHz s16le, voice name)."""
    import os
    import struct
    import zlib

    from tau2.user import voices as VO
    from tau2.user.spoken_lines import VOICE_SETTINGS
    pool = sorted(VO.background_allowed(user_voice_id), key=lambda v: v.get("name", v["voice_id"]))
    pick = pool[zlib.crc32(key.encode()) % len(pool)]
    probs = VO.background_problems(user_voice_id, [(pick["voice_id"], pick.get("gender"))], where="background_speech")
    if probs:
        raise RuntimeError("; ".join(probs))
    ck = (text, pick["voice_id"], model_id)
    if ck not in _BG_CACHE:
        from elevenlabs import ElevenLabs
        from elevenlabs.types import VoiceSettings
        client = ElevenLabs(api_key=os.environ["ELEVENLABS_API_KEY"], timeout=20.0)
        audio = eleven_retry(lambda: b"".join(client.text_to_speech.convert(
            pick["voice_id"], text=text, model_id=model_id, output_format="pcm_16000",
            voice_settings=VoiceSettings(**VOICE_SETTINGS))))
        pcm = audio if isinstance(audio, (bytes, bytearray)) else b"".join(audio)
        pcm = bytes(pcm[: len(pcm) - len(pcm) % 2])
        n = len(pcm) // 2
        g = 10 ** (-8 / 20)
        _BG_CACHE[ck] = struct.pack(f"<{n}h", *(max(-32768, min(32767, int(s * g)))
                                                for s in struct.unpack(f"<{n}h", pcm)))
    return _BG_CACHE[ck], pick.get("name") or pick["voice_id"]


def live_setup(prompt: str, tools: list) -> dict:
    decls = [{"name": t["name"], "description": t.get("description", ""), "parameters": t.get("parameters")}
             for t in tools]
    return {"setup": {
        "model": LIVE_MODEL,
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}},
                             "mediaResolution": "MEDIA_RESOLUTION_HIGH"},
        "systemInstruction": {"parts": [{"text": prompt}]},
        "realtimeInputConfig": {"automaticActivityDetection": {"disabled": False,
                                                               "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                                                               "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
                                                               "prefixPaddingMs": 100, "silenceDurationMs": 600},
                                "activityHandling": "START_OF_ACTIVITY_INTERRUPTS",
                                "turnCoverage": "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO"},
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "contextWindowCompression": {"triggerTokens": 110000, "slidingWindow": {"targetTokens": 60000}},
        "tools": [{"functionDeclarations": decls}],
    }}
