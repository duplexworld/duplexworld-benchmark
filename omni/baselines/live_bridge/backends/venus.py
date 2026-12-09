"""Realtime-Venus-Omni driven in-process, one 1 s unit per step.

Follows upstream's model server (demos/model/adapter.py, server.py) and its
harness token bridge (harness/core/venus.py), except:

- Venus never calls tools. A <delegate>...</delegate> span becomes a Delegate
 event for the bridge's back-end agent; its result returns through
 inject_backend_text as <backend>...</backend>, applied only while no model
 generation is open (upstream raises SessionBusy otherwise; here it waits).
- When backend text is applied, that step runs the backend generation first
 and then this second's audio unit, which is how upstream's driver catches up
 on the audio it buffered meanwhile.
- The system prompt is the bridge's prompt plus one line saying a back-end
 assistant operates the computer when the model delegates. Upstream's harness
 sends its skill list to the back-end router, never to the model, so no tool
 list goes into the prompt.
- brain=on (--backend-opt brain=on, default off = everything above unchanged): the faithful delegation path in
 venus_brain.py (upstream's Codex worker replaced by an Azure GPT-6 model). The model prompt is then the session prompt
 alone (no DELEGATE_NOTE; upstream's --system-prompt is the configuration surface), and step also emits ToBrain
 events (user audio RMS, model text and audio length, opening-tag time T0, turn end) for the brain runtime.
- PCM16 conversion clips to 32767 (upstream's scaling wraps +1.0 to -32768).
"""

from __future__ import annotations

import gc
import logging
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from . import lean_cache
from .base import STEP_BYTES, AudioOut, Delegate, Event, TextOut, ToBrain, TurnEnd

LOG = logging.getLogger("live_bridge.venus")

VENUS_REPO = Path("baselines/Realtime-Venus")
MODEL_DIR = Path(
    "var/hf_cache/hub/models--inclusionAI--Realtime-Venus/"
    "snapshots/ad42af5f6c77936377626e016cccb7147b6a723f/Realtime-Venus-Omni"
)
# Upstream defaults: config.json (memory_minutes 40, length_penalty 0.8),
# adapter.py (max_new_speak_tokens_per_chunk 50, sampling, 1 s chunks).
MEMORY_MINUTES = 40
LENGTH_PENALTY = 0.8
MAX_NEW_SPEAK_TOKENS_PER_CHUNK = 50
DELEGATE_NOTE = (
    "A back-end assistant can operate the user's computer: to have something done on the "
    "computer, delegate it, and the result comes back to you as backend text."
)
PROTOCOL_TOKENS = (
    "<|speak|>", "<|listen|>", "<|turn_eos|>", "<|chunk_eos|>", "<unit>", "</unit>",
    "<image>", "</image>", "<delegate>", "</delegate>", "<backend>", "</backend>",
)


DEFAULT_PROMPT = "Streaming Omni Conversation."   # U:demos/model/prompts.py:3


def compose_system_prompt(system_prompt: str, brain: bool = False) -> str:
    base = (system_prompt or "").strip()
    if brain:
        return base or DEFAULT_PROMPT
    return f"{base}\n\n{DELEGATE_NOTE}" if base else DELEGATE_NOTE


def backend_text(text: str) -> str:
    """harness.core.venus.VenusOmniDelegateBridge.backend_text."""
    safe = text
    while True:
        cleaned = safe
        for token in PROTOCOL_TOKENS:
            cleaned = cleaned.replace(token, "")
        if cleaned == safe:
            break
        safe = cleaned
    return "<backend>{}</backend>".format(safe.strip())


class _DelegateTokens:
    """Synchronous port of harness.core.venus.VenusOmniDelegateBridge.feed."""

    def __init__(self, special: dict[str, int]) -> None:
        self.open_id = special["<delegate>"]
        self.close_id = special["</delegate>"]
        self.turn_end_id = special["<|turn_eos|>"]
        self.ignored = {v for k, v in special.items() if k not in ("<delegate>", "</delegate>")}
        self.boundary = {special[k] for k in ("<|speak|>", "<|chunk_eos|>", "<unit>", "</unit>")}
        self.inside = False
        self.invalid = False
        self.body: list[int] = []

    def feed(self, ids) -> tuple[list[int], list[list[int]], bool]:
        visible: list[int] = []
        closed: list[list[int]] = []
        saw = self.inside
        for raw in ids:
            tid = int(raw)
            if tid == self.open_id:
                saw = True
                if self.inside:
                    self.invalid, self.body = True, []
                    continue
                self.inside, self.invalid, self.body = True, False, []
                continue
            if tid in (self.close_id, self.turn_end_id) and self.inside:
                saw = True
                if not self.invalid and self.body:
                    closed.append(self.body)
                self.inside, self.invalid, self.body = False, False, []
                continue
            if tid == self.close_id:
                saw = True
                continue
            if self.inside:
                if tid in self.boundary:
                    continue
                if tid in self.ignored:
                    self.invalid, self.body = True, []
                elif not self.invalid:
                    self.body.append(tid)
            elif tid not in self.ignored:
                visible.append(tid)
        return visible, closed, saw

    def reset(self) -> None:
        self.inside, self.invalid, self.body = False, False, []


class VenusBackend:
    name = "venus"

    def __init__(self, *, model_dir: Path = MODEL_DIR, memory_minutes: int = MEMORY_MINUTES,
                 length_penalty: float = LENGTH_PENALTY, brain: str = "off") -> None:
        if brain not in ("on", "off"):
            raise ValueError(f"venus brain option must be on or off, got {brain!r}")
        self.brain = brain
        self.model_dir = Path(model_dir)
        self.memory_minutes = memory_minutes
        self.length_penalty = length_penalty
        self.simplex = None
        self.duplex = None
        self.tokenizer = None
        self.special: dict[str, int] = {}
        self.audio_filtered = False
        self.decoding_implementation = None
        self.load_seconds: float | None = None
        self._options: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._backend_queue: deque[str] = deque()
        self._parser: _DelegateTokens | None = None
        self._fg_open = False
        self._resume_open = False
        self._turn_open = False
        self._prev_len = 0
        self.last_metrics: dict[str, Any] = {}
        self._arrival0: float | None = None
        self._step_no = 0
        self._arrival = 0.0

    brain_default_effort = "low"   # U:harness/config.json codex.effort

    def brain_wanted(self) -> bool:
        return self.brain == "on"

    def make_brain(self, *, host, brain, system_prompt: str, tools: list[dict]):
        from .venus_brain import VenusBrainRuntime

        return VenusBrainRuntime(host=host, brain=brain, system_prompt=system_prompt, tools=tools)

    @property
    def official(self):
        return getattr(self.duplex, "official_duplex", self.duplex)

    # weights

    def load(self) -> None:
        if self.simplex is not None or self.duplex is not None:
            return
        import torch
        from transformers import AutoModel, AutoTokenizer

        started = time.perf_counter()
        model = AutoModel.from_pretrained(
            str(self.model_dir),
            trust_remote_code=True,
            local_files_only=True,
            attn_implementation="sdpa",
            torch_dtype=torch.bfloat16,
        )
        model.eval().cuda()
        model.use_memory(memory_minutes=self.memory_minutes)
        self.duplex = model.as_duplex()
        if getattr(self.duplex, "decoder", None) is not None:
            lean_cache.install(type(self.duplex.decoder))
        self.tokenizer = getattr(self.duplex, "tokenizer", None) or AutoTokenizer.from_pretrained(
            str(self.model_dir), trust_remote_code=True, local_files_only=True
        )
        self.special = {t: int(self.tokenizer.convert_tokens_to_ids(t)) for t in PROTOCOL_TOKENS}
        if len(set(self.special.values())) != len(self.special) or min(self.special.values()) < 0:
            raise RuntimeError(f"Venus protocol tokens are not unique and present: {self.special}")
        self.audio_filtered = self._delegate_audio_filtered()
        self.load_seconds = time.perf_counter() - started

    def unload(self) -> None:
        self.close()
        self.simplex = None
        self.duplex = None
        _free_cuda()

    # Backend

    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self.load()
        if self.duplex is None:
            self.duplex = self.simplex.as_duplex()
            self.simplex = None
        runtime = getattr(self.duplex, "memory_runtime", None)
        if runtime is not None and hasattr(runtime, "reset_memory"):
            try:
                runtime.reset_memory()
            except Exception:  # noqa: BLE001 - upstream ignores this on a fresh load too
                LOG.debug("reset_memory skipped", exc_info=True)
        self.duplex.prepare(prefix_system_prompt=compose_system_prompt(system_prompt, self.brain == "on"),
                            ref_audio=None, prompt_wav_path=None)
        sys_path = str(VENUS_REPO)
        if sys_path not in sys.path:
            sys.path.insert(0, sys_path)
        from demos.model.decoding import configure_length_penalty

        self._options, self.decoding_implementation = configure_length_penalty(self.official, self.length_penalty)
        self._parser = _DelegateTokens(self.special)
        self._fg_open = self._resume_open = self._turn_open = False
        self._prev_len = len(self.official.total_ids)
        self._arrival0 = None
        self._step_no = 0

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        if self._parser is None:
            raise RuntimeError("start() must be called before step()")
        if len(pcm16_16k) != STEP_BYTES:
            raise ValueError(f"step needs {STEP_BYTES} bytes, got {len(pcm16_16k)}")
        import numpy as np

        started = time.perf_counter()
        audio = np.frombuffer(pcm16_16k, dtype="<i2").astype(np.float32) / 32768.0
        frames = _decode_frames(frames_jpeg)
        events: list[Event] = []
        if self.brain == "on":
            # Arrival time of this second of audio on the bridge clock: the step is called right after the unit is
            # complete, but may run late behind a slow step, so the real-time grid (first call minus 1 s, plus one
            # second per step) caps it. Frames in the server ring carry the same monotonic clock.
            now = time.monotonic()
            if self._arrival0 is None:
                self._arrival0 = now - 1.0
            self._step_no += 1
            self._arrival = min(now, self._arrival0 + self._step_no)
            rms = float(np.sqrt(np.mean(np.square(audio * 32768.0)))) if audio.size else 0.0
            events.append(ToBrain({"kind": "user_audio", "t": self._arrival, "rms": round(rms, 1)}))
        applied = None
        if not self._fg_open and not self._resume_open:
            with self._lock:
                applied = self._backend_queue.popleft() if self._backend_queue else None
        if applied is not None:
            self.official.streaming_prefill(None, None, [backend_text(applied)], 1, False)
            self._resume_open = True
            self._prev_len = len(self.official.total_ids)
            events += self._generate(is_backend=True)
        if self._resume_open:
            self.official.streaming_prefill(audio, frames, None, 1, False)
            events += self._generate(is_backend=True)
        else:
            self.duplex.streaming_prefill(audio, frames, None, 1, False)
            if not self._fg_open:
                self._prev_len = len(self.official.total_ids)
            events += self._generate(is_backend=False)
        ids = self.official.total_ids
        self.last_metrics = {"step_s": time.perf_counter() - started, "backend_applied": applied is not None,
                             "total_ids": len(ids),
                             "delegate_open_ids_total": ids.count(self.special["<delegate>"]),
                             "backend_open_ids_total": ids.count(self.special["<backend>"])}
        return events

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        raise NotImplementedError("Venus does not call tools; it delegates")

    def inject_backend_text(self, text: str) -> None:
        with self._lock:
            self._backend_queue.append(text)

    def close(self) -> None:
        if self.duplex is not None and self._parser is not None:
            stop = getattr(self.official, "set_session_stop", None)
            if callable(stop):
                stop()
            as_simplex = getattr(self.duplex, "as_simplex", None)
            if callable(as_simplex):
                self.simplex = as_simplex()
                self.duplex = None
        self._parser = None
        with self._lock:
            self._backend_queue.clear()
        self._fg_open = self._resume_open = self._turn_open = False
        _free_cuda()

    # internals

    def _generate(self, *, is_backend: bool) -> list[Event]:
        target = self.official if is_backend else self.duplex
        result = target.streaming_generate(
            prompt_wav_path=None,
            decode_mode="sampling",
            max_new_speak_tokens_per_chunk=MAX_NEW_SPEAK_TOKENS_PER_CHUNK,
            **self._options,
        )
        ids = list(self.official.total_ids)
        delta = ids[self._prev_len:]
        self._prev_len = len(ids)
        visible, closed, saw = self._parser.feed(delta)
        is_listen = bool(result.get("is_listen"))
        end_of_turn = bool(result.get("end_of_turn"))

        events: list[Event] = []
        brain = self.brain == "on"
        if brain and self.special["<delegate>"] in delta:
            events.append(ToBrain({"kind": "delegate_open", "t": self._arrival}))
        text = self.tokenizer.decode(visible, skip_special_tokens=False) if visible else ""
        if text:
            events.append(TextOut(text))
            if brain:
                events.append(ToBrain({"kind": "model_text", "t": self._arrival, "text": text}))
        wave = None if is_listen else result.get("audio_waveform")
        if wave is not None and not (saw and not self.audio_filtered):
            pcm = _float_to_pcm16(wave)
            if pcm:
                events.append(AudioOut(pcm))
                if brain:
                    events.append(ToBrain({"kind": "model_audio", "t": self._arrival, "ms": len(pcm) / 2 / 24.0}))
        for body in closed:
            query = self.tokenizer.decode(body, skip_special_tokens=False).strip()
            if query:
                events.append(Delegate(query))
        if not is_listen:
            self._turn_open = True
        finished = end_of_turn or (is_listen and not is_backend)
        if finished:
            if self._turn_open:
                events.append(TurnEnd())
            self._turn_open = False
            if brain:
                events.append(ToBrain({"kind": "turn_finished", "t": self._arrival}))
            self._parser.reset()  # upstream finish_turn discards an unterminated span
        if is_backend:
            self._resume_open = not finished
        else:
            self._fg_open = not finished
        return events

    def _delegate_audio_filtered(self) -> bool:
        """demos.model.adapter.RealtimeVenusOmniAdapter.delegate_audio_filtered."""
        official = self.official
        declared = getattr(official, "delegate_audio_filtered", None)
        if declared is not None:
            return declared is True
        return (
            callable(getattr(official, "_convert_results_to_tts_input", None))
            and type(getattr(official, "_delegate_tts_skip", None)) is bool
            and type(getattr(official, "_delegate_turn_preflushed", None)) is bool
        )


def _decode_frames(frames_jpeg: list[bytes]) -> list:
    import io

    from PIL import Image

    out = []
    for data in frames_jpeg:
        with Image.open(io.BytesIO(data)) as image:
            out.append(image.convert("RGB"))
    return out


def _float_to_pcm16(wave: Any) -> bytes:
    import numpy as np

    if hasattr(wave, "detach"):
        wave = wave.detach().float().cpu().numpy()
    arr = np.clip(np.asarray(wave, dtype=np.float32).reshape(-1), -1.0, 1.0)
    return np.where(arr < 0, arr * 32768.0, arr * 32767.0).round().astype("<i2").tobytes()


def _free_cuda() -> None:
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def make_backend(model_path: str | None = None, **opts: Any) -> VenusBackend:
    """Bridge loader entry (backends.load_backend). Loads the weights before returning.

 model_path: the Realtime-Venus-Omni directory. Options (--backend-opt):
 memory_minutes=<int>, length_penalty=<float>, brain=on|off (default off).
 """
    unknown = set(opts) - {"memory_minutes", "length_penalty", "brain"}
    if unknown:
        raise ValueError(f"unknown venus backend options: {sorted(unknown)}")
    backend = VenusBackend(
        model_dir=Path(model_path or MODEL_DIR),
        memory_minutes=int(opts.get("memory_minutes", MEMORY_MINUTES)),
        length_penalty=float(opts.get("length_penalty", LENGTH_PENALTY)),
        brain=str(opts.get("brain", "off")),
    )
    backend.load()
    return backend
