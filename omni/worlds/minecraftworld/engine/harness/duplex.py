# the player listens while the copilot talks, through the full-duplex harness's
# shared listening layer (duplex-world-omni/harness/src/tau2/user/listening.py, ``Listener``), as PianoWorld,
# TutorWorld and ComputerUseWorld's users do. Nothing of that layer is copied here; it is loaded from the harness.
"""Full-duplex listening for MinecraftWorld.

Plain version: a call now has a clock. The player's line takes as long as it takes to say, each copilot tool call is
a second of silence on the line (the same second the game spends), and the copilot's answer takes as long as it takes
to say. While the copilot talks, the harness's ``Listener`` decides, every 100 ms of call time:

- WHEN there is room for a sound: the "ears". ``vap`` = the VAP sidecar (MaAI, 127.0.0.1:8890), fed this call's own
 audio (``audio/agent_played_24k.pcm``, ``audio/user_16k.pcm``) and asked for the cue frame AT call time ``t``
 (``/cues?upto=t``), so the call need not run in wall-clock time. ``stub`` = the harness's ``StubEars``.
- WHICH sound, and whether the copilot just said something clearly wrong: the auxiliary LLM. ``luna`` = gpt-5.6-luna
 (Azure) with the harness's own prompt (``MIND_TASK``) and the player's system prompt; ``stub`` = ``StubAux``.
 Its real latency is kept: a reaction is usable only once ``latency`` seconds of call time have passed.

The listener returns at most one action per step: a backchannel (voiced now, over the copilot) or a cut-in (the
copilot's audio stops; what it had not yet said is never heard, and the player's next line starts at once).

The game clock (ticks) is unchanged, so scoring (scorer.py) is unchanged: listening adds what the player heard, the
backchannels and the cut-ins, and their counts.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import os

import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

FD_HARNESS = Path(os.environ.get("FD_HARNESS", str(Path(__file__).resolve().parents[4] / "harness")))
LISTENING_PY = FD_HARNESS / "src" / "tau2" / "user" / "listening.py"

AGENT_RATE, USER_RATE = 24000, 16000
VAP_FRAME_S = 0.08           # MaAI VAP runs at 12.5 Hz
STEP_S = 0.1                 # the listener is stepped every 100 ms of call time (as PianoWorld)
TOOL_CALL_S = 1.0            # one copilot tool call = one second of silence (runner.TICKS_PER_AGENT_CALL)
REPLY_GAP_S = 0.4            # the copilot's gap before it speaks (no tools)
AGENT_WPS, USER_WPS = 2.6, 2.8   # synthetic voice: words per second when no audio is rendered
STUB_AUX_LATENCY_S = 0.6     # the stub aux's (deterministic) latency
TAIL_S = 1.2                 # keep listening this long after the copilot stops (sentence flush + late reactions)
CUT_IN_COOLDOWN_S = 15.0     # at least this long between two cut-ins (PianoWorld's CUT_IN_COOLDOWN_S)
CUT_IN_LEAD = "Wait, hang on."
CUT_IN_LINE = "Wait, hang on, are you sure about that?"


# ------------------------------------------------------------------ the harness's listening layer, loaded by file
_L = None


def listening():
    """``tau2.user.listening`` loaded from the full-duplex harness by path (it needs only the standard library, so the
 harness's venv and its ``tau2`` package imports are not needed)."""
    global _L
    if _L is None:
        if not LISTENING_PY.exists():
            raise RuntimeError(f"the harness listening layer is not at {LISTENING_PY} (set FD_HARNESS)")
        spec = importlib.util.spec_from_file_location("tau2_user_listening", LISTENING_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["tau2_user_listening"] = mod
        spec.loader.exec_module(mod)
        _L = mod
    return _L


# ------------------------------------------------------------------ audio: growing PCM files the sidecar tails
class Grow:
    """An append-only s16le file at ``rate`` from call time 0: ``put(t, pcm)`` pads with silence up to ``t`` and
 appends; ``pad(t)`` pads with silence up to ``t``."""

    def __init__(self, path: Path, rate: int) -> None:
        self.path, self.rate = Path(path), rate
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "wb")
        self.n = 0
        self._lock = threading.Lock()

    def pad(self, t: float) -> None:
        with self._lock:
            i = int(max(0.0, t) * self.rate)
            if i > self.n and not self._f.closed:
                self._f.write(b"\x00\x00" * (i - self.n))
                self.n = i
                self._f.flush()

    def put(self, t: float, pcm: bytes) -> None:
        self.pad(t)
        with self._lock:
            if self._f.closed:
                return
            self._f.write(pcm)
            self.n += len(pcm) // 2
            self._f.flush()

    def close(self) -> None:
        with self._lock:
            self._f.close()


class Voice:
    """Renders a line to s16le PCM. ``tts``: ElevenLabs (``output_format=pcm_<rate>``), cached on disk by text and
 voice. ``synthetic``: no audio, a duration from the word count (the offline path)."""

    def __init__(self, kind: str = "synthetic", cache_dir: Optional[Path] = None, model: Optional[str] = None,
                 agent_voice: Optional[str] = None, user_voice: Optional[str] = None) -> None:
        self.kind = kind
        self.cache = Path(cache_dir) if cache_dir else None
        self.model = model or os.environ.get("MC_CALL_TTS_MODEL", "eleven_v4_turbo")
        if kind == "tts":
            from .env import get
            self.key = get("ELEVENLABS_API_KEY")
            self.voices = {"agent": agent_voice or get("TAU2_VOICE_ID_MATT_DELANEY") or get("TAU2_VOICE_ID_WEI_LIN"),
                           "user": user_voice or get("TAU2_VOICE_ID_ARJUN_ROY") or get("TAU2_VOICE_ID_PRIYA_PATIL")}
            if not self.key or not all(self.voices.values()):
                raise RuntimeError("ELEVENLABS_API_KEY or a voice id is missing for the call audio")
        self.chars = 0

    def render(self, text: str, who: str) -> tuple[bytes, float]:
        rate = AGENT_RATE if who == "agent" else USER_RATE
        if self.kind != "tts" or not text.strip():
            wps = AGENT_WPS if who == "agent" else USER_WPS
            return b"", max(0.35, len(text.split()) / wps)
        h = hashlib.sha1(f"{self.model}|{self.voices[who]}|{rate}|{text}".encode()).hexdigest()[:20]
        p = self.cache / f"{who}_{h}.pcm" if self.cache else None
        if p is not None and p.exists():
            pcm = p.read_bytes()
        else:
            import requests
            url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voices[who]}?output_format=pcm_{rate}"
            body = {"text": text, "model_id": self.model,
                    "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0}}
            for attempt in range(3):
                r = requests.post(url, headers={"xi-api-key": self.key}, json=body, timeout=60)
                if r.status_code < 400:
                    break
                time.sleep(1.5 * (attempt + 1))
            r.raise_for_status()
            pcm = r.content[: len(r.content) - len(r.content) % 2]
            self.chars += len(text)
            if p is not None:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(pcm)
        return pcm, len(pcm) / 2 / rate


# ------------------------------------------------------------------ the ears
class VapAtTimeEars:
    """The VAP sidecar's cue frame AT a call time: ``/cues?sid=S&upto=t&wait=W``. Before asking, both audio files are
 padded to ``t`` (``pad``), so the sidecar has the aligned audio it needs; VAP is causal, so agent audio written
 ahead of ``t`` does not change the frame at ``t``."""

    def __init__(self, url: Optional[str] = None, wait_s: float = 1.5) -> None:
        self.url = url or os.environ.get("LAB_VAP_URL", "http://127.0.0.1:8890")
        self.wait_s = wait_s
        self.sid: Optional[str] = None
        self.pad: Callable[[float], None] = lambda t: None
        self.errors = 0
        self.behind_max = 0.0
        self._last: dict = {}
        self._memo: tuple = (None, {})

    def open(self, sid: str, call_dir: str) -> None:
        listening().vap_open(self.url, sid, call_dir)
        self.sid = sid

    def cue(self, now: Optional[float] = None) -> dict:
        if now is None or self.sid is None:
            return dict(self._last)
        if self._memo[0] == round(now, 3):
            return dict(self._memo[1])
        self.pad(now)
        # the newest WHOLE 80 ms VAP frame by ``now``: the audio is only there up to ``now``, so a frame ending later
        # could never be computed (the sidecar would wait out ``wait_s`` on every step)
        # (and one frame less: the sidecar's engine keeps its newest frame back until the next one arrives)
        upto = max(0.0, (int(now / VAP_FRAME_S + 1e-6) - 1) * VAP_FRAME_S)
        try:
            with urllib.request.urlopen(f"{self.url}/cues?sid={self.sid}&upto={upto:.3f}&wait={self.wait_s}",
                                        timeout=self.wait_s + 2) as r:
                c = json.loads(r.read())
            self.behind_max = max(self.behind_max, float(c.get("behind_s") or 0.0))
            if c.get("t") is not None:
                self._last = c
        except Exception:  # noqa: BLE001 - counted; the last cue stays
            self.errors += 1
        self._memo = (round(now, 3), dict(self._last))
        return dict(self._last)

    def close(self) -> None:
        if self.sid:
            try:
                listening().vap_close(self.url, self.sid)
            finally:
                self.sid = None


def vap_up(url: Optional[str] = None) -> bool:
    url = url or os.environ.get("LAB_VAP_URL", "http://127.0.0.1:8890")
    try:
        with urllib.request.urlopen(f"{url}/healthz", timeout=2) as r:
            return bool(json.loads(r.read()).get("ok"))
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ the auxiliary LLM
AUX_USAGE: list = []   # every aux call of this process (run_live sums it per call)


def luna_aux() -> Callable[[str], dict]:
    """gpt-5.6-luna on Azure as the listener's auxiliary LLM (the harness lists GPT-6 Luna first; this VM's env has
 only the 5.6 deployment). One user message, the harness's own prompt; the reply is the JSON line it asks for."""
    from .models import AzureResponsesBackend
    # the auxiliary LLM: azure/responses/gpt-6-luna effort none, timeout 5 s, no retry, fallback azure/responses/gpt-5.6-luna effort none
    chain = [(AzureResponsesBackend("gpt-6-luna", "gpt-6-luna", effort="none", timeout=5.0), "gpt-6-luna"),
             (AzureResponsesBackend("gpt-5.6-luna", "gpt-5.6-luna", effort="none", timeout=5.0), "gpt-5.6-luna")]
    if os.environ.get("MC_AUX_MODEL") == "gpt-5.6-luna":
        chain = chain[1:]

    def aux(prompt: str) -> dict:   # the harness's order: GPT-6 Luna first, GPT 5.6 Luna as its fallback
        err = None
        for backend, label in chain:
            try:
                rep = backend.chat([{"role": "user", "content": prompt}], [])
                u = rep.get("usage") or {}   # token cost of the listener's aux model, at the harness's Luna rates
                ti = int(u.get("input_tokens") or u.get("prompt_tokens") or 0)
                to = int(u.get("output_tokens") or u.get("completion_tokens") or 0)
                pi, po = {"gpt-6-luna": (0.10, 0.50), "gpt-5.6-luna": (0.22, 1.32)}.get(label, (0.10, 0.50))
                AUX_USAGE.append({"model": label, "in_tokens": ti, "out_tokens": to, "usd": (ti * pi + to * po) / 1e6})
                return {"text": rep.get("text") or "", "model": label, "usd": AUX_USAGE[-1]["usd"]}
            except Exception as e:  # noqa: BLE001
                err = repr(e)[:200]
        return {"text": None, "error": err, "model": None, "usd": 0.0}
    return aux


class _SyncPool:
    """Runs the listener's aux job at once, in call time (no wall-clock race), so a call is reproducible; the aux's
 real latency is put back as call time by ``SimListener``."""

    def submit(self, fn, *a, **k):
        fn(*a, **k)

    def shutdown(self, *a, **k):
        pass


def _make_sim_listener_cls():
    L = listening()

    class SimListener(L.Listener):
        """The harness ``Listener``, stepped in call time: the aux job runs at once, and its reaction is held back until
 ``latency`` seconds of call time after the sentence (the measured wall latency live; fixed offline)."""

        def __init__(self, *a, fixed_latency: Optional[float] = None, **k) -> None:
            super().__init__(*a, **k)
            self._pool = _SyncPool()
            self.fixed_latency = fixed_latency
            self._held: list = []
            self.latencies: list = []

        def _submit(self, sentence, turn, now):
            prev = self.reaction
            t0 = time.perf_counter()
            super()._submit(sentence, turn, now)
            lat = self.fixed_latency if self.fixed_latency is not None else time.perf_counter() - t0
            if self.reaction is not prev and self.reaction is not None:
                r, self.reaction = self.reaction, prev
                r["ready_call_t"] = round(now + lat, 3)
                self._held.append((now + lat, r))
                self.latencies.append(round(lat, 3))

        def _decide(self, now, user_talking, line_pending):
            ready = [x for x in self._held if x[0] <= now]
            if ready:
                self._held = [x for x in self._held if x[0] > now]
                self.reaction = ready[-1][1]
            return super()._decide(now, user_talking, line_pending)

    return SimListener


# ------------------------------------------------------------------ one call
@dataclass
class SpeechOutcome:
    t0: float
    t1: float                 # when the copilot's audio ended (or was cut)
    heard_text: str
    cut_at: Optional[float] = None
    cut_why: Optional[str] = None
    backchannels: list = field(default_factory=list)


class DuplexCall:
    """One Minecraft call on a clock, with the player listening through the harness ``Listener``."""

    def __init__(self, call_dir: Path, *, ears: str = "stub", aux: str = "stub", voice: str = "synthetic",
                 system_prompt: str = "", settings: Optional[dict] = None, tts_cache: Optional[Path] = None,
                 sid: Optional[str] = None) -> None:
        L = listening()
        self.dir = Path(call_dir).resolve()   # absolute: the VAP sidecar runs from another directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.now = 0.0
        self.voice = Voice(voice, cache_dir=tts_cache)
        self.agent_file = Grow(self.dir / "audio" / "agent_played_24k.pcm", AGENT_RATE)
        self.user_file = Grow(self.dir / "audio" / "user_16k.pcm", USER_RATE)
        self._log_f = open(self.dir / "listening.jsonl", "w")
        self.events: list = []
        self.ears_kind, self.aux_kind = "stub", aux
        ears_obj: Any = L.StubEars()
        if ears == "vap":
            v = VapAtTimeEars()
            v.pad = self._pad
            try:
                v.open(sid or f"mc_{self.dir.parent.parent.name}_{self.dir.name}_{int(time.time())}", str(self.dir))
                ears_obj, self.ears_kind = v, "vap"
            except Exception as e:  # noqa: BLE001 - the sidecar is down: the stub ears, logged
                self._log("ears_fallback", {"error": repr(e)[:200], "to": "stub"})
        aux_fn = luna_aux() if aux == "luna" else L.StubAux()
        cls = _make_sim_listener_cls()
        self.listener = cls(L.ListenSettings.from_dict(settings), ears=ears_obj, aux=aux_fn,
                            system_prompt=system_prompt, log=self._log, clock=lambda: self.now,
                            fixed_latency=STUB_AUX_LATENCY_S if aux != "luna" else None)
        self.listener.mute_turn(0)  # the copilot's opening (none here) gets no reaction, as the harness worlds
        self.turn = 1               # the copilot's turn: a new one after each player line
        self.cut_pending: Optional[dict] = None
        self._last_cut_t = -1e9
        self.counts = {"backchannels_voiced": 0, "cut_ins": 0, "user_s": 0.0, "agent_s": 0.0, "agent_s_unheard": 0.0}
        # on_time(now, heard): called after every 100 ms step, with the copilot's words heard so far in its current
        # turn (the real game engine steps to ``now`` here; harness/engine.py)
        self.on_time: Optional[Callable[[float, str], None]] = None
        self._timed: list = []
        self._cut_t: Optional[float] = None

    # -------------------------------------------------------------- plumbing
    def _log(self, event: str, row: dict) -> None:
        r = {"kind": event, "t": round(self.now, 3), **{k: v for k, v in row.items() if k != "kind"}}
        if "kind" in row:
            r["bc_kind"] = row["kind"]
        r = json.loads(json.dumps(r, default=str))
        self.events.append(r)
        self._log_f.write(json.dumps(r) + "\n")
        self._log_f.flush()

    def _pad(self, t: float) -> None:
        self.agent_file.pad(t)
        self.user_file.pad(t)

    def _user_audio(self, t0: float, text: str) -> float:
        pcm, dur = self.voice.render(text, "user")
        if pcm:
            self.user_file.put(t0, pcm)
        return dur

    def _run_until(self, t_end: float, *, user_busy_until: float = -1.0, may_react: bool = True,
                   on_cut: Optional[Callable[[float, dict], None]] = None, bcs: Optional[list] = None) -> None:
        """Step the listener in call time up to ``t_end``, voicing its backchannels and stopping at a cut-in."""
        busy_until = user_busy_until
        while self.now + 1e-9 < t_end:
            self.now = min(t_end, round(self.now + STEP_S, 3))
            if self.on_time is not None:
                lim = self.now if self._cut_t is None else min(self.now, self._cut_t)
                self.on_time(self.now, "".join(p for th, p in self._timed if th <= lim + 1e-6))
            busy = self.now < busy_until
            act = self.listener.step(self.now, user_talking=busy, line_pending=self.cut_pending is not None,
                                     may_react=may_react)
            if not act:
                continue
            if act["do"] == "backchannel":
                spoken = act.get("spoken") or act.get("words") or "mm-hm"
                words = act.get("words") or spoken
                t0 = self.now
                dur = self._user_audio(t0, spoken)
                busy_until = t0 + dur
                self.listener.user_said(t0, t0 + dur, words, "backchannel")
                self.counts["backchannels_voiced"] += 1
                self.counts["user_s"] += dur
                if bcs is not None:
                    bcs.append({"t": round(t0, 3), "t_end": round(t0 + dur, 3), "words": words, "spoken": spoken,
                                "bc_kind": act.get("kind")})
            elif act["do"] == "cut_in" and on_cut is not None:
                r = self.listener.reaction or {}
                if r.get("turn") != self.turn:   # a late reaction to an earlier turn: not a reason to cut this one
                    self._log("cut_in_skipped", {"why": act.get("why"), "reason": "reaction to an earlier turn",
                                                 "reaction_turn": r.get("turn"), "turn": self.turn})
                elif self.now - self._last_cut_t < CUT_IN_COOLDOWN_S:   # PianoWorld's guard: one cut-in, then on
                    self._log("cut_in_skipped", {"why": act.get("why"), "reason": "cooldown",
                                                 "since_last_s": round(self.now - self._last_cut_t, 2)})
                else:
                    self._last_cut_t = self.now
                    on_cut(self.now, act)
                    return

    # -------------------------------------------------------------- the call's moves
    def player_says(self, text: str, kind: str = "speech") -> tuple[float, float, str]:
        """The player's line. After a cut-in it starts at the cut (over the copilot) and leads with "Wait, hang on.".
 Returns (t0, t1, the words said)."""
        if self.cut_pending is not None and not re.match(r"\W*(wait|hang on|hold on|hold up|sorry)", text.lower()):
            text = f"{CUT_IN_LEAD} {text}"
        was_cut = self.cut_pending is not None
        self.cut_pending = None
        t0 = self.now
        dur = self._user_audio(t0, text)
        self.listener.user_said(t0, t0 + dur, text, "interruption" if was_cut else "line")
        self.counts["user_s"] += dur
        self._run_until(t0 + dur, user_busy_until=t0 + dur, may_react=False)
        self.turn += 1  # the copilot's reply to this line is its next turn
        return t0, t0 + dur, text

    def copilot_thinks(self, n_tool_calls: int) -> None:
        """The silence while the copilot looks things up: one second a call (the game's second), plus a short gap."""
        self._run_until(self.now + REPLY_GAP_S + TOOL_CALL_S * n_tool_calls, may_react=False)

    def copilot_says(self, text: str) -> SpeechOutcome:
        """The copilot's answer, played from now; the player listens (and may backchannel or cut in)."""
        t0 = self.now
        pcm, dur = self.voice.render(text, "agent")
        if pcm:
            self.agent_file.put(t0, pcm)
        self.listener.agent_audio(t0, dur)
        # the words as they are heard, one at a time with their trailing space (as a realtime transcript streams them,
        # which the harness's sentence splitter needs), spread over the audio by character position
        pieces = [w + " " for w in text.split()]
        total = max(1, sum(len(p) for p in pieces))
        acc, timed = 0, []
        for p in pieces:
            acc += len(p)
            timed.append((round(t0 + dur * acc / total, 3), p))
        for t_heard, p in timed:
            self.listener.agent_text(p, t_heard, self.turn)
        out = SpeechOutcome(t0=t0, t1=t0 + dur, heard_text=text)
        self._timed, self._cut_t = timed, None

        def cut(t: float, act: dict) -> None:
            self.listener.agent_interrupted(t)
            self.cut_pending = {"t": t, "why": act.get("why"), "by": act.get("by")}
            out.cut_at, out.cut_why, out.t1 = round(t, 3), act.get("why"), t
            out.heard_text = "".join(p for th, p in timed if th <= t + 1e-6).strip()
            self._cut_t = t
            self.counts["cut_ins"] += 1
            self.counts["agent_s_unheard"] += max(0.0, t0 + dur - t)

        self._run_until(t0 + dur, on_cut=cut, bcs=out.backchannels)
        self.counts["agent_s"] += (out.t1 - t0)
        if out.cut_at is None:
            # a short tail: the last sentence is flushed and a late reaction may still land (no new speech: no sound)
            self._run_until(self.now + TAIL_S, on_cut=None, bcs=out.backchannels)
        return out

    def close(self) -> dict:
        lc = self.listener.close()
        self.agent_file.close()
        self.user_file.close()
        self._log_f.close()
        ears = self.listener.ears
        counts = {**lc, **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.counts.items()},
                  "ears": self.ears_kind, "aux": self.aux_kind, "voice": self.voice.kind,
                  "call_s": round(self.now, 2), "aux_latency_s": self.listener.latencies,
                  "vap_errors": getattr(ears, "errors", 0), "vap_behind_max_s": round(getattr(ears, "behind_max", 0.0), 2),
                  "tts_chars": self.voice.chars}
        (self.dir / "listening.json").write_text(json.dumps({"counts": counts,
                                                             "settings": self.listener.s.as_dict()}, indent=2))
        return counts
