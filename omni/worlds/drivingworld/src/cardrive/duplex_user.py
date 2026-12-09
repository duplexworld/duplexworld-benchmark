"""A listening driver for In-car: the shared listening layer (tau2.user.listening) in the voice drive.

Plain version: the driver listens while the assistant talks, like a person at the wheel. It does not only speak in its own
turns (the turn loop in ``voice.py``): it says "mm-hm" at a good moment, says "um" while a reply is being thought of, cuts in when
the assistant got it wrong, and stops when talked over. The same listening layer runs in the other worlds; this module
is its fit to ``VoiceDrive`` (written here, never imported from another world).

- the VAP ears say when there is room, the auxiliary LLM (GPT-6 Luna, effort none, GPT-5.6 Luna as fallback) picks the sound
  ("mm-hm", "okay", "oh, okay", "really?" or nothing) and flags an assistant sentence that is wrong;
- cut-in: the listener's "agent is wrong" flag, timed by VAP only (no deadline), makes his next turn come at once, over the
  assistant (``cut_due`` ends ``_wait_turn``; ``cut_line`` puts "Wait, hang on." in front), at most one per 15 s;
- yield: a line of his is cut when the assistant's audio runs over it for 1 s (5 s after his own cut-in);
- filler: the thinking sound "um" by rule (``thinking_sound_due``), once per decision.

How it hooks in (``attach(drive)``, from ``VoiceDrive.__init__``, before any event is read): the Live session's
``next_event`` is tapped (assistant audio moves the listener's playback cursor, transcript words are heard when their audio
has played, ``interrupted`` drops the rest); the driver's ``voice.say`` takes one microphone lock, so a backchannel and a
line never overlap, and tells the listener each line he said. ``listen_task()`` steps the listener every ``step_s``.
``holds(now)``: after a backchannel the server took as a turn (``interrupted``), his next line waits until the assistant
goes on, at most ``bc_hold_s``. No reaction to the agent's opening greeting, and none before his first line. A backchannel
is no line: it is not in ``record.jsonl``, it answers nothing, and the silence rule does not see it.

Offline (``ears``/``aux`` ``auto`` without a live call) the ears and the auxiliary LLM are the deterministic stubs.
Live, the ears are the VAP sidecar on 127.0.0.1, fed by two growing PCM files under ``<record>/listen/audio``.

Records: ``duplex.jsonl`` (``setup``, every sentence, check, backchannel and drop), the voice track's rows
``kind: backchannel``, and events ``user_backchannel`` and ``duplex_summary`` in ``events.jsonl``.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from tau2.user.listening import (Listener, ListenSettings, OverlapClock, StubAux, StubEars, VapEars, thinking_sound_due,
                                 yield_threshold)

AGENT_BYTES_PER_S = 24000 * 2   # the Live server's 24 kHz s16le
USER_BYTES_PER_S = 16000 * 2
CUT_IN_COOLDOWN_S = 15.0       # one cut-in per 15 s
CUT_PENDING_MAX_S = 8.0        # a flagged cut-in older than this is dropped


@dataclass
class DuplexConfig:
    enabled: bool = True
    backchannel: bool = True
    cut_in: bool = True             # the "agent is wrong" cut-in: the auxiliary LLM flags it, VAP times it, his next line goes over the assistant
    yield_on_overlap: bool = True   # he stops when the assistant talks over him 1 s (5 s after his own cut-in)
    filler: bool = True             # the thinking sound "um" (thinking_sound_due)
    ears: str = "auto"              # vap, stub, or auto (vap live, stub offline)
    aux: str = "auto"               # llm, stub, or auto (llm live, stub offline)
    aux_llm: dict = field(default_factory=lambda: {"timeout_s": 5.0, "max_completion_tokens": 200})
    vap_url: Optional[str] = None
    step_s: float = 0.1
    bc_hold_s: float = 3.0
    stub_window_s: float = 1.2
    listening: dict = field(default_factory=dict)  # tau2.user.listening.ListenSettings overrides

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "DuplexConfig":
        d = dict(d or {})
        unknown = sorted(set(d) - set(cls.__dataclass_fields__))
        if unknown:
            raise ValueError(f"config/world.yaml duplex: unknown keys {unknown}")
        aux = dict(cls().aux_llm)
        aux.update(d.pop("aux_llm", None) or {})
        cfg = cls(**d, aux_llm=aux)
        for k, ok in (("ears", ("auto", "vap", "stub")), ("aux", ("auto", "llm", "stub"))):
            if getattr(cfg, k) not in ok:
                raise ValueError(f"duplex.{k} must be one of {ok}, got {getattr(cfg, k)!r}")
        ListenSettings.from_dict(cfg.listening)  # fails early on a bad key
        return cfg

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


class PcmTap:
    """Live only: the call's two audio streams as the VAP sidecar reads them, both from call time 0: the assistant as
    played (24 kHz, placed at its playback time, cut where ``interrupted`` dropped it) and the driver's microphone (16 kHz)."""

    def __init__(self, root: Path, t0: float) -> None:
        d = Path(root) / "audio"
        d.mkdir(parents=True, exist_ok=True)
        self.dir = Path(root)
        self.t0 = t0
        self._a = (d / "agent_played_24k.pcm").open("wb")
        self._u = (d / "user_16k.pcm").open("wb")
        self._a_end = 0.0
        self._u_end: Optional[float] = None
        self._lock = threading.Lock()

    def agent(self, t: float, raw: bytes) -> None:
        with self._lock:
            start = max(self._a_end, t - self.t0)
            gap = int((start - self._a_end) * 24000) * 2
            self._a.write(b"\x00" * max(0, gap) + raw)
            self._a.flush()
            self._a_end = start + len(raw) / AGENT_BYTES_PER_S

    def cut(self, t: float) -> None:
        with self._lock:
            at = max(0.0, t - self.t0)
            if self._a_end > at:
                self._a.truncate(int(at * 24000) * 2)
                self._a.seek(0, 2)
                self._a_end = at

    def user(self, t: float, pcm: bytes) -> None:
        with self._lock:
            if self._u_end is None:
                self._u.write(b"\x00" * (int(max(0.0, t - self.t0) * 16000) * 2))
                self._u_end = max(0.0, t - self.t0)
            self._u.write(pcm)
            self._u.flush()
            self._u_end += len(pcm) / USER_BYTES_PER_S

    def close(self) -> None:
        with self._lock:
            self._a.close()
            self._u.close()


class LlmAux:
    """The auxiliary LLM: one plain completion, GPT-6 Luna first (effort none), the shared fallback (``tau2.user.fallback``,
    effort none) once on a timeout, 429 or 5xx. Returns ``{"text", "usd", "model"}``."""

    def __init__(self, cfg: dict, completion: Optional[Callable[..., Any]] = None) -> None:
        from tau2.user import fallback as _fallback

        from .brains import GPT6_LUNA, PRICES

        self._fb = _fallback
        self.model = str(cfg.get("model") or GPT6_LUNA)
        self.fallback = str(cfg.get("fallback_model") or _fallback.MODEL)
        self.effort = cfg.get("reasoning_effort", "none")
        self.timeout = float(cfg.get("timeout_s") or 5.0)
        self.max_tokens = int(cfg.get("max_completion_tokens") or 200)
        p = PRICES[self.model] if self.model in PRICES else PRICES[GPT6_LUNA]
        self.prices = {self.model: (float(p["in"]), float(p["out"])),
                       _fallback.MODEL: (_fallback.PRICE["in_per_mtok"], _fallback.PRICE["out_per_mtok"])}
        self._completion = completion
        self.fallbacks_used = 0

    def _call(self, model: str, messages: list) -> Any:
        if self._completion is None:
            import litellm

            self._completion = litellm.completion
        kw = {"timeout": self.timeout, "num_retries": 0, "max_completion_tokens": self.max_tokens}
        if self.effort is not None:   # the same effort on the primary and the fallback, sent explicitly
            kw["reasoning_effort"] = self.effort
            kw["allowed_openai_params"] = ["reasoning_effort"]   # litellm drops it for gpt-6-luna otherwise
        return self._completion(model=model, messages=messages, **kw)

    def __call__(self, prompt: str) -> dict:
        t0 = time.perf_counter()
        tried: list = []
        for model in (self.model, self.fallback):
            try:
                r = self._call(model, [{"role": "user", "content": prompt}])
                msg = r.choices[0].message
                u = getattr(r, "usage", None)
                pin, pout = self.prices.get(model, (0.0, 0.0))
                usd = ((getattr(u, "prompt_tokens", 0) or 0) * pin + (getattr(u, "completion_tokens", 0) or 0) * pout) / 1e6 if u else 0.0
                return {"text": getattr(msg, "content", None) or "", "model": model, "usd": usd,
                        "latency_s": round(time.perf_counter() - t0, 3), "tried": tried}
            except Exception as e:  # noqa: BLE001 - a failed call falls back once, then no sound
                tried.append({"model": model, "error": type(e).__name__, "status": self._fb.status_of(e)})
                if model == self.fallback or not self._fb.transient(e):
                    break
                self.fallbacks_used += 1
        return {"text": None, "model": None, "usd": 0.0, "latency_s": round(time.perf_counter() - t0, 3), "tried": tried,
                "error": tried[-1]["error"] if tried else "no model"}


class DuplexDriver:
    """One call's listening driver (see the module doc). ``fake``: an offline call (stubs under ``auto``)."""

    def __init__(self, cfg: DuplexConfig, *, fake: bool, spend_cb: Any = None, aux: Any = None, ears: Any = None) -> None:
        self.cfg, self.fake, self.spend_cb = cfg, fake, spend_cb
        self._aux_given, self._ears_given = aux, ears   # tests hand in their own
        self.drive: Any = None
        self.listener: Any = None
        self._mic = asyncio.Lock()
        self._fh: Any = None
        self._fh_lock = threading.Lock()
        self._turn_n = 0
        self._turn_closed = True
        self._bc_active = False
        self._bc_hold_until: Optional[float] = None
        self._hold_from = 0.0
        self._bc_last: Optional[dict] = None
        self._bc_t0: Optional[float] = None
        self.lines_said = 0
        self._line: Optional[dict] = None          # the line he is saying now (t0, kind, over_agent), for the yield rule
        self._overlap = OverlapClock()
        self._filler_for = -1                      # the decision a thinking sound was already made for
        self.cut_pending: Optional[dict] = None   # a cut-in the listener decided: his next line goes now, over the assistant
        self._last_cut_t = -1e9
        self.tap: Optional[PcmTap] = None
        self.final: Optional[dict] = None   # the summary, once the call has ended
        self.counts = {"yields": 0, "thinking_sounds": 0, "cut_ins": 0, "cut_ins_skipped": 0, "cut_ins_no_line": 0, "backchannels": 0, "backchannels_dropped": 0, "agent_interrupted": 0, "agent_interrupted_by_backchannel": 0}

    # -------------------------------------------------------------- set up
    def ears_kind(self) -> str:
        return self.cfg.ears if self.cfg.ears != "auto" else ("stub" if self.fake else "vap")

    def aux_kind(self) -> str:
        return self.cfg.aux if self.cfg.aux != "auto" else ("stub" if self.fake else "llm")

    def _make_aux(self) -> Any:
        if self._aux_given is not None:
            return self._aux_given
        if self.aux_kind() == "stub":
            return StubAux()
        lm = LlmAux(self.cfg.aux_llm)

        def call(prompt: str) -> dict:
            rep = lm(prompt)
            if rep.get("usd") and self.spend_cb is not None:
                self.spend_cb("user auxiliary LLM (listening)", float(rep["usd"]))
            return rep

        call.model = lm.model  # type: ignore[attr-defined]
        return call

    def attach(self, drive: Any) -> None:
        """Called from ``VoiceDrive.__init__``: the event tap, the microphone lock, the listener, the audio taps."""
        self.drive = drive
        self._fh = (Path(drive.out) / "duplex.jsonl").open("w")
        ears: Any = self._ears_given or (StubEars(window_s=self.cfg.stub_window_s) if self.ears_kind() == "stub" else VapEars(self.cfg.vap_url))
        settings = ListenSettings.from_dict(dict(self.cfg.listening, backchannel=self.cfg.backchannel, cut_in=self.cfg.cut_in))
        system = ""
        msgs = getattr(drive.driver, "messages", None)
        if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
            system = str(msgs[0].get("content") or "")   # the driver's own system prompt: the auxiliary LLM knows who he is
        self.listener = Listener(settings, ears=ears, aux=self._make_aux(), system_prompt=system, log=self._log, clock=drive.now)
        session = drive.session
        orig_next = session.next_event

        async def next_event(timeout_s: float) -> Any:
            ev = await orig_next(timeout_s)
            if ev is not None:
                try:
                    self._observe(ev)
                except Exception as e:  # noqa: BLE001 - listening never stops the reader; logged
                    self._log("observe_error", {"error": repr(e)[:200]})
            return ev

        session.next_event = next_event
        voice = drive.voice
        orig_say = voice.say
        self._say_raw = orig_say

        async def say(text: str, *a: Any, **kw: Any) -> Any:   # every line of his takes the microphone lock
            async with self._mic:
                st: dict = {}
                on_start = kw.get("on_start")

                def started(row: dict) -> None:
                    st["t0"] = row.get("t")
                    self._line = {"t0": row.get("t"), "kind": str(kw.get("kind") or "line"),
                                  "over_agent": bool(self.listener.audible(row.get("t") or 0.0)) or self.cut_pending is not None}
                    self._overlap = OverlapClock()
                    if on_start is not None:
                        on_start(row)

                kw["on_start"] = started
                try:
                    t1 = await orig_say(text, *a, **kw)
                finally:
                    self._line = None
            if t1 is not None and (kw.get("kind") or "line") != "backchannel":
                self.lines_said += 1
                t0 = st.get("t0")
                self.listener.user_said(float(t0 if t0 is not None else t1), float(t1), str(text), str(kw.get("kind") or "line"))
            return t1

        voice.say = say
        if self.ears_kind() == "vap":
            self._tap_audio()
        self._log("setup", {"config": self.cfg.as_dict(), "ears": self.ears_kind(), "aux": self.aux_kind(),
                            "aux_model": getattr(self.listener.aux, "model", None), "listening": settings.as_dict(),
                            "cut_in": self.cfg.cut_in})

    def _tap_audio(self) -> None:
        """Both audio streams to the files the VAP sidecar tails (call time 0 is now: the drive has just been built)."""
        d = self.drive
        self.tap = PcmTap(Path(d.out) / "listen", d.now())
        track = getattr(d.voice, "track", None)
        if track is not None:
            add_agent, add_cut = track.add_agent, track.add_cut

            def agent(t: float, raw: bytes) -> None:
                add_agent(t, raw)
                self.tap.agent(t, raw)

            def cut(t: float) -> None:
                add_cut(t)
                self.tap.cut(t)

            track.add_agent, track.add_cut = agent, cut
        wire = d.voice.wire   # the microphone object SpokenUser sends through (MicCount, or the pilot's MicMix)
        send = wire.send_audio

        async def send_audio(pcm: bytes) -> float:
            t = await send(pcm)
            self.tap.user(t, pcm)
            return t

        wire.send_audio = send_audio

    # -------------------------------------------------------------- the assistant, as heard
    def _new_turn(self) -> None:
        if self._turn_closed:
            self._turn_n += 1
            self._turn_closed = False
            g = getattr(self.drive, "greeting", None)
            if g is not None and getattr(g, "kickoff_t", None) is not None and not getattr(g, "done", True):
                self.listener.mute_turn(self._turn_n)  # the agent opening's greeting: no reaction
                self._log("greeting_turn_muted", {"turn": self._turn_n})

    def _observe(self, ev: Any) -> None:
        lst = self.listener
        k, d = ev.kind, (ev.data or {})
        if k == "audio":
            self._new_turn()
            lst.agent_audio(ev.t, int(d.get("bytes") or 0) / AGENT_BYTES_PER_S)
            if self._bc_hold_until is not None and self._bc_t0 is None and ev.t > self._hold_from:
                self._bc_hold_until = None  # the assistant goes on: his turn rule is the usual one again
        elif k == "transcript":
            self._new_turn()
            lst.agent_text(d.get("text") or "", max(ev.t, lst.cursor), self._turn_n)
        elif k == "interrupted":
            dropped = lst.agent_interrupted(ev.t)
            self._turn_closed = True
            self.counts["agent_interrupted"] += 1
            b = self._bc_last
            by_bc = self._bc_t0 is not None or (b is not None and b["t0"] - 0.2 <= ev.t <= b["t1"] + 1.0)
            if by_bc:
                self.counts["agent_interrupted_by_backchannel"] += 1
                self._hold_from = ev.t if self._bc_t0 is not None or b is None else max(ev.t, b["t1"])
                self._bc_hold_until = self._hold_from + self.cfg.bc_hold_s
            self._log("agent_interrupted", {"t": round(ev.t, 3), "turn": self._turn_n, "words_dropped": dropped,
                                            "by": "backchannel" if by_bc else "user voice"})
        elif k == "turn_complete":
            self._turn_closed = True

    def cut_due(self, now: float) -> bool:
        """A cut-in is pending and the assistant is still talking: his turn comes now, without waiting for it to go quiet."""
        c = self.cut_pending
        if c is None:
            return False
        if now - c["t"] > CUT_PENDING_MAX_S or not self.listener.audible(now):
            self.cut_pending = None   # too old, or the assistant went quiet first: the usual turn deals with it
            self._log("cut_in_dropped", {"n": c.get("n"), "reason": "too old or the assistant went quiet first"})
            return False
        return True

    def cut_line(self, text: str, now: float) -> str:
        """His line, over the assistant if a cut-in is pending ("Wait, hang on." first). Clears the flag."""
        c, self.cut_pending = self.cut_pending, None
        if c is None:
            return text
        if not text:
            self.counts["cut_ins_no_line"] += 1
            self._log("cut_in_no_line", {"n": c.get("n")})
            return text
        if self.listener.audible(now):
            self._log("cut_in_line", {"n": c.get("n"), "why": c.get("why"), "by": c.get("by")})
            if not text.lower().startswith(("wait", "hang on", "hold on", "sorry")):
                return "Wait, hang on. " + text
        return text

    def holds(self, now: float) -> bool:
        """His next line waits: a backchannel stopped the assistant and it has not gone on yet (at most ``bc_hold_s``)."""
        return self._bc_hold_until is not None and now < self._bc_hold_until

    # -------------------------------------------------------------- the loop
    async def listen_task(self) -> None:
        d, lst = self.drive, self.listener
        if self.ears_kind() == "vap":
            await self._open_ears()
        loop = asyncio.get_running_loop()
        try:
            while not d.stop.is_set():
                await d.clock.sleep(self.cfg.step_s)
                now = d.now()
                user_talking = bool(getattr(d.voice, "speaking", False) or self._bc_active)
                act = lst.step(now, user_talking=user_talking, line_pending=bool(getattr(d, "user_deciding", False)),
                               may_react=self.lines_said >= 1)
                self._yield_check(now)
                if act is None and self.cfg.filler:
                    await self._maybe_filler(now)
                if act is not None and act["do"] == "backchannel":
                    self._bc_active = True
                    loop.create_task(self._backchannel(act))
                elif act is not None and act["do"] == "cut_in":
                    if now - self._last_cut_t < CUT_IN_COOLDOWN_S:   # as Minecraft's live call: one cut-in per 15 s
                        self.counts["cut_ins_skipped"] += 1
                        self._log("cut_in_skipped", {"n": act.get("n"), "reason": "cooldown"})
                    else:
                        self._last_cut_t = now
                        self.counts["cut_ins"] += 1
                        self.cut_pending = {"t": round(now, 3), "why": act.get("why"), "by": act.get("by"), "n": act.get("n")}
                        d._event(now, "user_cut_in_flagged", **{k: v for k, v in self.cut_pending.items() if k != "t"})
        finally:
            self.finish()

    def _yield_check(self, now: float) -> None:
        """While his line plays: the assistant's audio over it for the yield threshold makes him stop (voice.cut())."""
        line, voice = self._line, self.drive.voice
        if not self.cfg.yield_on_overlap or line is None or line["kind"] in ("backchannel", "filler") or not getattr(voice, "speaking", False):
            self._overlap = OverlapClock()
            return
        s = self.listener.s
        thr = yield_threshold(bool(line["over_agent"]), s.yield_when_talked_over_s, s.yield_when_interrupting_s)
        overlap = self._overlap.feed(now, self.listener.audible(now))
        if overlap >= thr and hasattr(voice, "cut"):
            t_cut = voice.cut()
            if t_cut is not None:
                self.counts["yields"] += 1
                row = {"t": round(t_cut, 3), "line_t0": round(line["t0"] or 0.0, 3), "line_kind": line["kind"],
                       "overlap_s": round(overlap, 3), "threshold_s": thr}
                self._log("yield", row)
                self.drive._event(self.drive.now(), "user_yielded", **{k: v for k, v in row.items() if k != "t"}, t_cut=row["t"])

    async def _maybe_filler(self, now: float) -> None:
        """The thinking sound ("um", by rule, no model), Computer use's rule (tau2.user.listening.thinking_sound_due): his reply is
        being written, not ready; the assistant spoke, its turn ended with a question 0.5 to 2.0 s ago; once per reply."""
        d, L = self.drive, self.listener
        n = getattr(d, "decide_n", 0)
        quiet = (now - L.quiet_since) if L.quiet_since is not None else None
        if self._filler_for == n or self._bc_active or self.lines_said < 1:
            return
        if not thinking_sound_due(reply_being_written=bool(getattr(d, "user_writing", False)), new_reply=self._filler_for != n,
                                  agent_spoke=bool(L.last_sentence), turn_open=L.turn_open, agent_talking=L.agent_talking,
                                  user_talking=bool(getattr(d.voice, "speaking", False)), quiet_s=quiet, last_sentence=L.last_sentence):
            return
        self._filler_for = n
        self._bc_active = True
        asyncio.get_running_loop().create_task(self._filler())

    async def _filler(self) -> None:
        d = self.drive
        try:
            async with self._mic:
                st: dict = {}

                def started(row: dict) -> None:
                    st["t0"] = row["t"]

                t1 = await self._say_raw("[hesitates] um", kind="filler", on_start=started)
            if t1 is None:
                return
            t0 = st.get("t0", t1)
            self.listener.user_said(t0, t1, "um", "filler")
            self.counts["thinking_sounds"] += 1
            row = {"t0": round(t0, 3), "t1": round(t1, 3), "words": "um", "decision": getattr(d, "decide_n", 0)}
            self._log("thinking_sound", row)
            d._event(d.now(), "user_filler", **row)
        except Exception as e:  # noqa: BLE001
            self._log("filler_error", {"error": repr(e)[:200]})
        finally:
            self._bc_active = False

    async def _open_ears(self) -> None:
        d = self.drive
        sid = f"incar_{Path(d.out).parent.name}_{int(time.time())}"
        try:
            await asyncio.to_thread(self.listener.ears.open, sid, str(self.tap.dir))
            self._log("ears_session", {"sid": sid, "url": self.listener.ears.url, "audio_dir": str(self.tap.dir)})
        except Exception as e:  # noqa: BLE001 - no sidecar: no cues, so no backchannel (the call goes on as before)
            self._log("ears_error", {"error": repr(e)[:300], "url": getattr(self.listener.ears, "url", None)})
            d._event(d.now(), "duplex_ears_error", error=repr(e)[:300])

    async def _backchannel(self, act: dict) -> None:
        d = self.drive
        try:
            async with self._mic:
                now = d.now()
                if getattr(d.voice, "speaking", False) or d.stop.is_set() or not self.listener.audible(now):
                    self.counts["backchannels_dropped"] += 1
                    self._log("backchannel_dropped", {"n": act["n"], "t": round(now, 3),
                                                      "reason": "the user speaks" if getattr(d.voice, "speaking", False) else "the assistant went quiet first"})
                    return
                st: dict = {}

                def started(row: dict) -> None:
                    st["t0"] = self._bc_t0 = row["t"]
                    mark = getattr(getattr(d.session, "wire", None), "mark_voice", None)
                    if mark is not None:  # the offline wire: a sound of his with no words (its fake VAD)
                        mark()

                try:
                    t1 = await self._say_raw(act["spoken"], kind="backchannel", on_start=started)
                finally:
                    self._bc_t0 = None
            if t1 is None:
                return
            t0 = st.get("t0", t1)
            self._bc_last = {"t0": t0, "t1": t1}
            if self._bc_hold_until is not None and self._hold_from <= t1:  # an interrupted that came while it played
                self._hold_from, self._bc_hold_until = t1, t1 + self.cfg.bc_hold_s
            self.listener.user_said(t0, t1, act["words"], "backchannel")
            self.counts["backchannels"] += 1
            row = {"t0": round(t0, 3), "t1": round(t1, 3), "words": act["words"], "spoken": act["spoken"], "bc_kind": act["kind"],
                   "n": act["n"], "turn": self._turn_n, "t_fire": act["t_fire"]}
            self._log("backchannel_spoken", row)
            d._event(d.now(), "user_backchannel", **row)
        except Exception as e:  # noqa: BLE001
            self._log("backchannel_error", {"error": repr(e)[:200]})
        finally:
            self._bc_active = False

    # -------------------------------------------------------------- records
    def _log(self, event: str, row: dict) -> None:
        if self._fh is None:
            return
        t = None
        try:
            t = round(self.drive.now(), 3)
        except Exception:  # noqa: BLE001
            pass
        with self._fh_lock:
            if not self._fh.closed:
                self._fh.write(json.dumps({"event": event, "t_log": t, **row}, default=str) + "\n")
                self._fh.flush()

    def summary(self) -> dict:
        lc = dict(self.listener.counts) if self.listener is not None else {}
        return {"enabled": True, "ears": self.ears_kind(), "aux": self.aux_kind(), **self.counts,
                "listener": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in lc.items()}}

    def finish(self) -> None:
        if self._fh is None or self._fh.closed:
            return
        if self.listener is not None:
            self.listener.close()
        if self.tap is not None:
            self.tap.close()
        s = self.summary()
        self._log("summary", s)
        self.final = s
        try:
            self.drive._event(self.drive.now(), "duplex_summary", **s)
        except Exception:  # noqa: BLE001 (the events file may be closed already)
            pass
        with self._fh_lock:
            self._fh.close()


def build_duplex_driver(world_cfg: Optional[dict], *, fake: bool, spend_cb: Any = None) -> Optional[DuplexDriver]:
    """The call's ``DuplexDriver`` from ``config/world.yaml`` ``duplex``; None when the section is off (``enabled: false``:
    the driver speaks only in his turns)."""
    cfg = DuplexConfig.from_dict(world_cfg)
    if not cfg.enabled:
        return None
    return DuplexDriver(cfg, fake=fake, spend_cb=spend_cb)


__all__ = ["DuplexConfig", "DuplexDriver", "LlmAux", "PcmTap", "build_duplex_driver"]
