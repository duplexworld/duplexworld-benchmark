# HomeWorld's full-duplex user: the shared listening layer (tau2.user.listening) in the call loop: backchannels, the "agent is wrong" cut-in, yield when talked over
"""Full duplex for HomeWorld.

Plain version: the user now listens while the assistant talks. After each sentence the assistant finishes, a small
helper model (the auxiliary LLM) picks the sound she would make ("mm-hm", "okay", "oh, okay", "really?" or
nothing) and says whether the assistant just got something wrong; her ears (the VAP listening model) say when there is
room. She says the sound at once, over the assistant; if it got something wrong, she cuts in with a line of her own.
If the assistant talks over her line for long enough, she stops.

How it hooks in (``config/world.yaml`` ``duplex``, on by default; ``enabled: false`` is the old half-duplex call):

- ``attach(ep)`` taps the episode's Live events (``session.next_event``: the assistant's audio moves a playback
 cursor, its transcript words are heard when their audio has played, ``interrupted`` drops the rest) and puts one lock
 on the user's microphone, so a backchannel and a line never overlap. Nothing in the reader changes.
- ``listen_task`` (one call task) steps the shared ``Listener`` every ``step_s``: a backchannel is spoken at once
 through the same ``SpokenUser`` (track row ``kind: backchannel``), never as a line: it is not in the transcript, it
 is no request and no cue line, and it settles no reply owed. A cut-in asks the user simulator for her line on the
 words heard so far (``UserSimulator.cut_in_line``) and speaks it through the episode's own ``user_say`` (transcript
 ``kind: interruption``). While she speaks, the assistant's audio over hers for ``yield_when_talked_over_s`` (1 s,
 Tau Voice) makes her stop, ``yield_when_interrupting_s`` (5 s) when she cut in or started over it.
- ``holds(now)``: after a backchannel the live server took as a turn (``interrupted``), her next line waits until the
 assistant speaks again, at most ``bc_hold_s`` (``user_may_speak``).
- No reaction to the agent opening's greeting, and no sound before her first line.

Offline (``ears``/``aux`` ``auto``: stub without ``--live``) the VAP sidecar and the auxiliary LLM are deterministic
stubs (``tau2.user.listening.StubEars``, ``StubAux``): no network, nothing billed. ``stub_wrong`` (a regex) makes the
stub flag a sentence as wrong (tests, a cut-in). Live, the ears are the VAP sidecar on 127.0.0.1, fed by two growing
PCM files this module writes under ``record/listen/audio`` (``PcmTap``), and the auxiliary LLM is ``aux_llm``.

Records: ``duplex.jsonl`` (every sentence, auxiliary LLM reply, backchannel, cut-in, drop and yield, with call times),
events ``user_backchannel``, ``user_cut_in``, ``user_yielded``, and ``duplex_summary`` at the end.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from tau2.user.listening import (_WORKING, INCOMPLETE, Listener, ListenSettings, OverlapClock, StubAux, StubEars, VapEars,
                                 thinking_sound_due, yield_threshold)

AGENT_BYTES_PER_S = 24000 * 2  # Gemini Live's 24 kHz s16le
USER_BYTES_PER_S = 16000 * 2


@dataclass
class DuplexConfig:
    enabled: bool = True
    backchannel: bool = True
    filler: bool = True  # the thinking sound ("um"): listening.thinking_sound_due, once per agent turn
    cut_in: bool = True  # the "agent is wrong" cut-in
    yield_on_overlap: bool = True
    ears: str = "auto"  # vap, stub, or auto (vap live, stub offline)
    aux: str = "auto"  # llm, stub, or auto (llm live, stub offline)
    aux_llm: dict = field(default_factory=lambda: {"model": "azure/responses/gpt-6-luna", "fallback_model": "azure/gpt-5.6-luna",
                                                   "reasoning_effort": "none", "timeout_s": 5.0, "num_retries": 0})
    vap_url: Optional[str] = None
    step_s: float = 0.1
    bc_hold_s: float = 3.0
    stub_wrong: Optional[str] = None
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
 played (24 kHz, placed at its playback time, cut where ``interrupted`` dropped it) and the user's microphone (16 kHz)."""

    def __init__(self, root: Path, t0: float) -> None:
        d = Path(root) / "audio"
        d.mkdir(parents=True, exist_ok=True)
        self.dir = Path(root)
        self.t0 = t0
        self._a = (d / "agent_played_24k.pcm").open("wb")
        self._u = (d / "user_16k.pcm").open("wb")
        self._a_end = 0.0  # call seconds written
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


class DuplexUser:
    """One call's full-duplex listening (see the module doc). ``fake``: an offline call (stubs under ``auto``)."""

    def __init__(self, cfg: DuplexConfig, *, fake: bool, spend_cb: Any = None) -> None:
        self.cfg, self.fake, self.spend_cb = cfg, fake, spend_cb
        self.ep: Any = None
        self.listener: Optional[Listener] = None
        self._mic = asyncio.Lock()
        self._fh: Any = None
        self._fh_lock = threading.Lock()
        self._turn_n = 0
        self._turn_closed = True
        self._bc_active = False
        self._cutting = False
        self._filler_active = False
        self._filler_turn: Optional[int] = None  # the agent turn that already got its one filler
        self._bc_hold_until: Optional[float] = None
        self._hold_from = 0.0
        self._bc_last: Optional[dict] = None
        self._bc_t0: Optional[float] = None  # a backchannel playing now (its start)
        self._line: Optional[dict] = None  # the user's line being spoken: {t0, kind, over_agent}
        self._overlap = OverlapClock()
        self._seen_rows = 0
        self.tap: Optional[PcmTap] = None
        self.counts = {"fillers": 0, "fillers_dropped": 0, "backchannels": 0, "backchannels_dropped": 0, "cut_ins": 0, "cut_ins_dropped": 0, "yields": 0,
                       "agent_interrupted": 0, "agent_interrupted_by_backchannel": 0}

    # -------------------------------------------------------------- set up
    def ears_kind(self) -> str:
        return self.cfg.ears if self.cfg.ears != "auto" else ("stub" if self.fake else "vap")

    def aux_kind(self) -> str:
        return self.cfg.aux if self.cfg.aux != "auto" else ("stub" if self.fake else "llm")

    def _make_aux(self) -> Any:
        if self.aux_kind() == "stub":
            return StubAux(wrong=self.cfg.stub_wrong)
        from homeworld.user.simulator import USER_API_BASES, LiteLLMClient, UserSimSettings

        a = self.cfg.aux_llm
        s = UserSimSettings(model=a["model"], fallback_model=a.get("fallback_model"), reasoning_effort=a.get("reasoning_effort"),
                            fallback_reasoning_effort=a.get("fallback_reasoning_effort", "none"),  # unified user: fallback effort none
                            timeout_s=float(a.get("timeout_s", 5.0)), num_retries=int(a.get("num_retries", 0)),
                            max_completion_tokens=int(a.get("max_completion_tokens", 800)), api_bases=dict(USER_API_BASES))
        client = LiteLLMClient(s.model, s.fallback_model, effort=s.reasoning_effort, settings=s)

        def call(prompt: str) -> dict:
            rep = client.complete([{"role": "user", "content": prompt}])
            if rep.get("usd") and self.spend_cb is not None:
                self.spend_cb("user auxiliary LLM (listening)", float(rep["usd"]))
            return rep

        call.model = s.model  # type: ignore[attr-defined]
        return call

    def attach(self, ep: Any) -> None:
        """Called once the episode exists: the event tap, the microphone lock, the listener."""
        self.ep = ep
        self._fh = (Path(ep.rec.root) / "duplex.jsonl").open("w")
        ears: Any = StubEars(window_s=self.cfg.stub_window_s) if self.ears_kind() == "stub" else VapEars(self.cfg.vap_url)
        settings = ListenSettings.from_dict(dict(self.cfg.listening, backchannel=self.cfg.backchannel, cut_in=self.cfg.cut_in))
        prompts = getattr(ep.user_sim, "prompts", None)
        self.listener = Listener(settings, ears=ears, aux=self._make_aux(), system_prompt=str(getattr(prompts, "user_system_prompt", "") or ""),
                                 log=self._log, clock=ep.now)
        session = ep.session
        orig_next = session.next_event

        async def next_event(timeout: float = 0.5) -> Any:
            ev = await orig_next(timeout)
            if ev is not None:
                try:
                    self._observe(ev)
                except Exception as e:  # noqa: BLE001 - listening never stops the reader; logged
                    self._log("observe_error", {"error": repr(e)[:200]})
            return ev

        session.next_event = next_event
        voice = ep.voice
        orig_say = voice.say
        self._say_raw = orig_say

        async def say(text: str, *a: Any, **kw: Any) -> Any:  # every line takes the microphone lock
            on_start = kw.get("on_start")
            if self._cutting and not kw.get("kind"):
                kw["kind"] = "interruption"  # the cut-in line, through the episode's user_say: its track row says so
            kind = kw.get("kind") or "line"

            def started(row: dict) -> None:
                self._line = {"t0": row["t"], "kind": kind, "over_agent": self.listener.audible(row["t"]) if self.listener else False}
                self._overlap = OverlapClock()
                if on_start is not None:
                    on_start(row)

            kw["on_start"] = started
            async with self._mic:
                try:
                    return await orig_say(text, *a, **kw)
                finally:
                    self._line = None

        voice.say = say
        self._log("setup", {"config": self.cfg.as_dict(), "ears": self.ears_kind(), "aux": self.aux_kind(),
                            "aux_model": getattr(self.listener.aux, "model", None), "listening": settings.as_dict()})

    # -------------------------------------------------------------- the assistant, as heard
    def _new_turn(self) -> None:
        if self._turn_closed:
            self._turn_n += 1
            self._turn_closed = False
            g = getattr(self.ep, "greeting", None)
            if g is not None and getattr(g, "kickoff_t", None) is not None and not getattr(g, "done", True):
                self.listener.mute_turn(self._turn_n)  # the agent opening's greeting: no reaction
                self._log("greeting_turn_muted", {"turn": self._turn_n})

    def _observe(self, ev: Any) -> None:
        from homeworld.runtime.transports import OtherEvent, TextChunk, TurnComplete

        lst = self.listener
        if isinstance(ev, OtherEvent) and ev.kind == "audio":
            self._new_turn()
            lst.agent_audio(ev.t, int((ev.data or {}).get("bytes") or 0) / AGENT_BYTES_PER_S)
            if self._bc_hold_until is not None and self._bc_t0 is None and ev.t > self._hold_from:
                self._bc_hold_until = None  # the assistant goes on: her turn rule is the usual one again
        elif isinstance(ev, TextChunk) and ev.source == "transcript":
            self._new_turn()
            lst.agent_text(ev.text, max(ev.t, lst.cursor), self._turn_n)
        elif isinstance(ev, OtherEvent) and ev.kind == "interrupted":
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
                                            "by": "backchannel" if by_bc else ("cut_in" if self._cutting or (self._line or {}).get("kind") == "interruption" else "user voice")})
        elif isinstance(ev, TurnComplete):
            self._turn_closed = True

    def holds(self, now: float) -> bool:
        """Her next line waits: a backchannel stopped the assistant and it has not gone on yet (at most ``bc_hold_s``)."""
        return self._bc_hold_until is not None and now < self._bc_hold_until

    # -------------------------------------------------------------- the loop
    def _sync_lines(self) -> None:
        rows = self.ep.transcript
        for r in rows[self._seen_rows:]:
            if r.get("speaker") == "user":
                self.listener.user_said(float(r["t0"]), float(r["t1"]), str(r.get("text") or ""), str(r.get("kind") or "line"))
        self._seen_rows = len(rows)

    async def listen_task(self) -> None:
        ep, lst = self.ep, self.listener
        if self.ears_kind() == "vap":
            await self._open_ears()
        loop = asyncio.get_running_loop()
        try:
            while not ep.stop_event.is_set():
                await ep.clock.sleep(self.cfg.step_s)
                now = ep.now()
                self._sync_lines()
                self._yield_check(now)
                user_talking = bool(ep.user_speaking or getattr(ep.voice, "speaking", False) or self._bc_active)
                act = lst.step(now, user_talking=user_talking, line_pending=bool(ep.user_busy or self._cutting),
                               may_react=ep.user_turns >= 1 and ep.closing_t is None)
                if act is None:
                    if self.cfg.filler and self._filler_due(now, user_talking):  # the thinking sound
                        self._filler_active = True
                        self._filler_turn = lst.turn
                        loop.create_task(self._filler())
                    continue
                if act["do"] == "backchannel":
                    self._bc_active = True
                    loop.create_task(self._backchannel(act))
                elif act["do"] == "cut_in":
                    self._cutting = True
                    loop.create_task(self._cut_in(act))
        finally:
            self.finish()

    async def _open_ears(self) -> None:
        ep = self.ep
        self.tap = PcmTap(Path(ep.rec.root) / "listen", ep.t_start)
        track = getattr(ep.session, "track", None)
        if track is not None:
            add_agent, add_cut = track.add_agent, track.add_cut

            def agent(t: float, raw: bytes) -> None:
                add_agent(t, raw)
                self.tap.agent(t, raw)

            def cut(t: float) -> None:
                add_cut(t)
                self.tap.cut(t)

            track.add_agent, track.add_cut = agent, cut
        mw = ep.mic_wire
        send = mw.send_audio

        async def send_audio(pcm: bytes) -> float:
            t = await send(pcm)
            self.tap.user(t, pcm)
            return t

        mw.send_audio = send_audio
        sid = f"{ep.cfg.name}_{int(time.time())}"
        try:
            await asyncio.to_thread(self.listener.ears.open, sid, str(self.tap.dir))
            self._log("ears_session", {"sid": sid, "url": self.listener.ears.url, "audio_dir": str(self.tap.dir)})
        except Exception as e:  # noqa: BLE001 - no sidecar: no cues (no backchannel; a cut-in only at its deadline)
            self._log("ears_error", {"error": repr(e)[:300], "url": getattr(self.listener.ears, "url", None)})

    def _filler_due(self, now: float, user_talking: bool) -> bool:
        """Computer use's thinking-sound rule through the shared module: her line is being written and not ready, the
        agent's turn ended (quiet 0.5 to 2.0 s), its last sentence asked her something, at most once per agent turn, none after a
        work announcement ("let me check ...")."""
        ep, lst = self.ep, self.listener
        if not (ep.user_turns >= 1 and ep.closing_t is None) or lst.turn is None or lst.turn == self._filler_turn:
            return False
        if self._filler_active or self._bc_active or self._cutting or lst.turn in lst.muted:
            return False
        quiet = None if lst.quiet_since is None else now - lst.quiet_since
        being_written = bool(ep.user_busy and not ep.user_speaking and not ep.__dict__.get("_line_pending"))
        return bool(thinking_sound_due(reply_being_written=being_written, new_reply=True, agent_spoke=True, turn_open=lst.turn_open,
                                       agent_talking=lst.agent_talking, user_talking=user_talking, quiet_s=quiet,
                                       last_sentence=lst.last_sentence) and not _WORKING.search(lst.last_sentence or ""))

    async def _filler(self) -> None:
        ep = self.ep
        try:
            async with self._mic:
                now = ep.now()
                if ep.user_speaking or ep.stop_event.is_set() or self.listener.audible(now) or not ep.user_busy:
                    self.counts["fillers_dropped"] += 1
                    self._log("filler_dropped", {"t": round(now, 3), "reason": "the line started or the agent spoke first"})
                    return
                st: dict = {}

                def started(row: dict) -> None:
                    st["t0"] = row["t"]

                t1 = await self._say_raw("[hesitates] um", kind="filler", on_start=started)
            if t1 is None:
                return
            t0 = st.get("t0", t1)
            self.listener.user_said(t0, t1, "um", "filler")
            self.counts["fillers"] += 1
            row = {"t0": round(t0, 3), "t1": round(t1, 3), "words": "um", "turn": self._turn_n}
            self._log("filler_spoken", row)
            ep.ev("user_filler", **row)
        except Exception as e:  # noqa: BLE001
            self._log("filler_error", {"error": repr(e)[:200]})
        finally:
            self._filler_active = False

    async def _backchannel(self, act: dict) -> None:
        ep = self.ep
        try:
            async with self._mic:
                now = ep.now()
                if ep.user_speaking or ep.stop_event.is_set() or not self.listener.audible(now):
                    self.counts["backchannels_dropped"] += 1
                    self._log("backchannel_dropped", {"n": act["n"], "t": round(now, 3),
                                                      "reason": "the user speaks" if ep.user_speaking else "the assistant went quiet first"})
                    return
                st: dict = {}

                def started(row: dict) -> None:
                    st["t0"] = self._bc_t0 = row["t"]
                    mark = getattr(getattr(ep.session, "wire", None), "mark_voice", None)
                    if mark is not None:  # the offline wire: a sound of hers with no words (its fake VAD)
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
            ep.ev("user_backchannel", **row)
        except Exception as e:  # noqa: BLE001
            self._log("backchannel_error", {"error": repr(e)[:200]})
        finally:
            self._bc_active = False

    async def _cut_in(self, act: dict) -> None:
        ep = self.ep
        try:
            now = ep.now()
            turn = self._turn_n
            heard = self.listener.convo.heard_text(turn, now)
            fn = getattr(ep.user_sim, "cut_in_line", None)
            line = None
            if fn is not None:
                view = ep.user_view(now, ep.latest_frame_path)
                line = await asyncio.to_thread(fn, view, heard)
            if not line or not str(line.get("text") or "").strip() or ep.stop_event.is_set():
                self._drop_cut(act, "no line")
                return
            t = ep.now()
            if ep.user_speaking or not self.listener.audible(t):
                self._drop_cut(act, "the user speaks" if ep.user_speaking else "the assistant's turn ended first")
                return
            row = {"t": round(now, 3), "t_ready": round(t, 3), "n": act["n"], "why": act.get("why"), "by": act.get("by"),
                   "turn": turn, "heard_words": len(heard.split()), "text": line["text"]}
            self.counts["cut_ins"] += 1
            self._log("cut_in_spoken", row)
            ep.ev("user_cut_in", **row)
            await ep.user_say(line)
        except Exception as e:  # noqa: BLE001
            self._log("cut_in_error", {"error": repr(e)[:200]})
        finally:
            self._cutting = False

    def _drop_cut(self, act: dict, reason: str) -> None:
        self.counts["cut_ins_dropped"] += 1
        self._log("cut_in_dropped", {"n": act["n"], "why": act.get("why"), "reason": reason, "t": round(self.ep.now(), 3)})

    def _yield_check(self, now: float) -> None:
        """While her line plays: the assistant's audio over it for the yield threshold makes her stop (voice.cut)."""
        line = self._line
        voice = self.ep.voice
        if not self.cfg.yield_on_overlap or line is None or line["kind"] == "backchannel" or not getattr(voice, "speaking", False):
            self._overlap = OverlapClock()
            return
        s = self.listener.s
        thr = yield_threshold(bool(line["over_agent"] or line["kind"] == "interruption"), s.yield_when_talked_over_s,
                              s.yield_when_interrupting_s)
        overlap = self._overlap.feed(now, self.listener.audible(now))
        if overlap >= thr and hasattr(voice, "cut"):
            t_cut = voice.cut()
            if t_cut is not None:
                self.counts["yields"] += 1
                row = {"t": round(t_cut, 3), "line_t0": round(line["t0"], 3), "line_kind": line["kind"],
                       "overlap_s": round(overlap, 3), "threshold_s": thr}
                self._log("yield", row)
                self.ep.ev("user_yielded", **row)

    # -------------------------------------------------------------- records
    def _log(self, event: str, row: dict) -> None:
        if self._fh is None:
            return
        t = None
        try:
            t = round(self.ep.now(), 3)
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
        try:
            self.ep.ev("duplex_summary", **s)
        except Exception:  # noqa: BLE001
            pass
        with self._fh_lock:
            self._fh.close()


def build_duplex_user(world_cfg: dict, overrides: Optional[dict], *, fake: bool, spend_cb: Any = None) -> Optional[DuplexUser]:
    """The call's ``DuplexUser`` from ``config/world.yaml`` ``duplex`` (and the scenario's) with the run option
 ``duplex`` merged over it; None when it is off (the half-duplex call as before)."""
    d = dict(world_cfg.get("duplex") or {})
    if (d.get("aux_llm") or None) is not None and overrides and overrides.get("aux_llm"):
        overrides = dict(overrides, aux_llm=dict(d["aux_llm"], **overrides["aux_llm"]))
    d.update(overrides or {})
    cfg = DuplexConfig.from_dict(d)
    if not cfg.enabled:
        return None
    return DuplexUser(cfg, fake=fake, spend_cb=spend_cb)


__all__ = ["DuplexConfig", "DuplexUser", "PcmTap", "build_duplex_user", "INCOMPLETE"]
