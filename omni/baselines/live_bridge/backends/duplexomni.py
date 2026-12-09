"""DuplexOmni (arXiv 2606.09186) driven through its own serving stack, one 480 ms slice per request.

DuplexOmni runs as three upstream processes (thinker vLLM, talker vLLM, orchestrator) from the vanilla
clone in omni-baselines/DuplexOmni, started by ``live_bridge/duplexomni_stack.sh``. This backend is a
client of the orchestrator, the same way upstream's ``simulate_video_v8.py`` is, except:

- Slices. Upstream feeds 480 ms slices of 24 kHz PCM. The bridge steps 1.0 s of 16 kHz PCM, so audio is
 resampled to 24 kHz and buffered, and every whole 480 ms slice in the buffer is sent; the remainder
 waits for the next step. A frame goes with every ``frame_every``-th slice (upstream: 4), the newest
 frame the bridge delivered, resized to a 784 px short side at JPEG quality 85 (upstream's S1 frame).
- Context. Upstream resends the whole conversation each slice; simulate_v8/simulate_video_v8 never trim it and
 omni_realtime_server.py keeps the last 150 slices (OS:81, 457-463). A screen frame costs
 about a thousand tokens and the thinker's window is 32386, so here the history is trimmed when its
 estimated size passes ``ctx_budget_tokens``: the oldest slices are dropped and older frames are
 replaced by their text placeholder, down to ``ctx_trim_tokens``. Trimming is done in one block so the
 thinker's prefix cache stays warm between trims.
- System 2. DuplexOmni never calls tools. Its reply carries ``system2_control: [THINK]`` when it wants
 the thinking layer; upstream then sends the consolidated ``[User]: / [Agent]:`` context to an
 OpenAI-compatible chat model (Gemini 3.1 Flash Lite in the paper) that streams back short 【...】
 phrases, which reach the model one at a time in the ``from_s2`` field. Here ``[THINK]`` becomes a
 Delegate event carrying that same consolidated context, the bridge's back-end agent (Luna, with the
 session's tools) does the work, and its answer, split into short phrases, returns through
 ``from_s2`` with upstream's 0.5 to 1.0 s gap between phrases. ``[WAIT]`` drops phrases not yet
 delivered (upstream stops its S2 stream).
- ``tts_control: [STOP]`` drops talker audio until the model speaks again (upstream's drop_agent_audio).
- The system prompt is the bridge's prompt plus one line about the back-end assistant
 (``prompt=bridge``, default), or upstream's trained video-call prompt (``prompt=upstream``).
- The orchestrator serves one session at a time; ``start`` clears a stale one, as upstream's client does
 on a 409.
- ``think=turn_end`` (option, default ``model``;). Measured on this stack: the model never writes
 ``[THINK]`` when a request ends. It goes quiet as if System 2 were already working, and writes ``[THINK]`` only
 after ``from_s2`` text has reached it (13 smoke probes, English and Chinese, four prompts; 0 at request end,
 4 after injected text). ``model`` keeps upstream's rule (only the model's own ``[THINK]`` starts System 2).
 ``turn_end`` also starts it when the model's transcript of the user (``asr``) holds at least
 ``think_min_words`` words since the last start and then stays empty for ``think_quiet_slices`` slices
 while the model says nothing: the moment upstream's data pipeline puts ``[THINK]`` (on the last ASR turn).
 It is a bridge rule, not the model's decision, so a report must say which mode ran.
- ``brain=on|off`` (option; default ``off``, ``on`` only when passed). ``on`` is the faithful System 2: upstream's
 ``System2Agent`` with an Azure GPT-6 model as its chat model and the session's desktop tools (duplexomni_brain.py).
 [THINK] and [WAIT] go to that runtime as ``ToBrain`` events, the S1 prompt is the session system prompt alone, and the
 runtime's 【...】 matches are queued as they are (no re-splitting) and handed out one per slice. ``off`` keeps the
 behaviour described above (Delegate to the generic back-end agent) unchanged.
- ``temperature`` (option, default 0.01;). The authors' three clients disagree: 0.01 in simulate_video_v8.py
 (SVV:847, the default here because the bridge sends frames), 0.3 in simulate_v8.py (SV:764) and 0.8 on the live
 microphone path, omni_realtime_server.py (OS:539). top_p is never sent upstream (the thinker uses 1.0, ST:873-884);
 ``top_p`` is sent only when passed. See live_bridge/DUPLEXOMNI_THINK.md for why this may decide whether [THINK] appears.
"""

from __future__ import annotations

import ast
import base64
import io
import json
import logging
import random
import re
import threading
import time
import uuid
import wave
from collections import deque
from typing import Any, Optional

from .base import STEP_BYTES, AudioOut, Delegate, Event, TextOut, ToBrain, TurnEnd

LOG = logging.getLogger("live_bridge.duplexomni")

DEFAULT_BASE_URL = "http://127.0.0.1:21000"
MODEL_NAME = "duplexomni"  # bridge label only. It is NOT sent: the thinker rejects any model field that is not its
# exact weights path (400 "model must be exactly <path>", seen) and accepts a missing one.
# Upstream simulate_video_v8.py constants.
SLICE_MS = 480
IN_RATE_UP = 24000
FRAME_EVERY = 4
FRAME_SHORT_SIDE = 784
FRAME_QUALITY = 85
MAX_TOKENS = 999
TEMPERATURE = 0.01
S2_GAP_MIN_S = 0.5
S2_GAP_MAX_S = 1.0
UPSTREAM_SYSTEM = "你是视频通话助手\n你的助手风格是：控场型。\n你的开场方式要求：先短答不展开，耐心听用户说完所有选项再回答。"
S2_FRAMES_KEPT = 50   # SV8:652-655 _max_frames_for_s2
DELEGATE_NOTE = (
    "A back-end assistant can operate the user's computer and look things up. When something needs to be "
    "done on the computer or worked out, ask for it, and its answer comes back to you in from_s2."
)
# Token estimates for trimming (Qwen3-Omni: audio about 12.5 tokens/s, vision 32 px per merged token).
AUDIO_TOKENS_PER_SLICE = 7
WRAPPER_TOKENS = 30
CTX_BUDGET_TOKENS = 24000
CTX_TRIM_TOKENS = 12000
KEEP_FRAMES = 2
S2_PHRASE_MAX_CHARS = 60
SILENT_SLICES_FOR_TURN_END = 3
THINK_MODES = ("model", "turn_end")
THINK_QUIET_SLICES = 2  # about 1 s of quiet after the last transcribed word
THINK_MIN_WORDS = 3  # a backchannel ("okay", "uh huh") starts nothing
# the orchestrator serves one session; its DELETE waits for the talker backlog, which took
# up to 7 min on one GPU, so a new call must wait for it or fail. 40 s keeps start inside the harness's 60 s
# setup timeout (live.setup_timeout_s=60).
FREE_WAIT_S = 40.0
WS_409_ATTEMPTS = 3   # SVV:684 max_attempts


def compose_system_prompt(system_prompt: str, mode: str = "bridge") -> str:
    if mode == "upstream":
        return UPSTREAM_SYSTEM
    base = (system_prompt or "").strip()
    if mode == "session":   # brain=on: OS:41-43 S1_SYSTEM_PROMPT is the configuration surface; no DELEGATE_NOTE
        return base or UPSTREAM_SYSTEM
    return f"{base}\n\n{DELEGATE_NOTE}" if base else DELEGATE_NOTE


def parse_reply(text: str) -> dict:
    """simulate_video_v8.OfflineSimulator._parse_and_execute_s1: the dict the thinker writes each slice."""
    clean = (text or "").replace("```json", "").replace("```", "").strip()
    if "}" in clean:
        clean = clean[: clean.rindex("}") + 1]
    if "{" in clean:
        clean = clean[clean.index("{"):]
    for loader in (json.loads, ast.literal_eval):
        try:
            data = loader(clean)
        except Exception:  # noqa: BLE001 - upstream tries both and falls back to {}
            continue
        if isinstance(data, dict):
            return data
    return {}


def split_phrases(text: str, max_chars: int = S2_PHRASE_MAX_CHARS) -> list[str]:
    """Back-end answer to short spoken phrases, each wrapped in 【】 as upstream's S2 emits them."""
    text = re.sub(r"\s+", " ", (text or "").replace("【", "").replace("】", "")).strip()
    if not text:
        return []
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?。！？;；])\s+", text):
        sentence = sentence.strip()
        while len(sentence) > max_chars:
            cut = max(sentence.rfind(", ", 0, max_chars), sentence.rfind(" ", 0, max_chars))
            cut = cut if cut > 0 else max_chars
            out.append(sentence[:cut].strip(" ,"))
            sentence = sentence[cut:].strip(" ,")
        if sentence:
            out.append(sentence)
    return [f"【{p}】" for p in out if p]


def consolidate(context: list[tuple[str, str]]) -> str:
    """System2Agent._consolidate_context: consecutive lines of one speaker joined."""
    lines: list[str] = []
    cur_src, cur_text = None, ""
    for src, text in context:
        if src == cur_src:
            cur_text += text
        else:
            if cur_src is not None:
                lines.append(f"[{cur_src}]: {cur_text}")
            cur_src, cur_text = src, text
    if cur_src is not None:
        lines.append(f"[{cur_src}]: {cur_text}")
    return "\n".join(lines)


def resample_16k_to_24k(pcm16: bytes) -> bytes:
    import numpy as np

    x = np.frombuffer(pcm16, dtype="<i2").astype(np.float32)
    if x.size == 0:
        return b""
    try:
        from scipy.signal import resample_poly

        y = resample_poly(x, 3, 2)
    except ImportError:
        n = x.size * 3 // 2
        y = np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x)
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def pcm_to_b64_wav(pcm: bytes, rate: int = IN_RATE_UP) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def wav_to_pcm24k(blob: bytes) -> bytes:
    """Talker WAV (24 kHz mono PCM16 from server_talker.float_audio_to_wav_bytes) to raw PCM16."""
    if not blob:
        return b""
    with wave.open(io.BytesIO(blob), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise ValueError("talker audio must be mono PCM16")
        pcm = wf.readframes(wf.getnframes())
        rate = wf.getframerate()
    if rate != 24000:
        import numpy as np

        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        n = int(round(x.size * 24000 / rate))
        y = np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x)
        pcm = np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()
    return pcm


def resize_frame(jpeg: bytes, short_side: int = FRAME_SHORT_SIDE, quality: int = FRAME_QUALITY) -> tuple[bytes, int, int]:
    """simulate_video_v8._resize_frame (short side to ``short_side``, LANCZOS, JPEG)."""
    from PIL import Image

    with Image.open(io.BytesIO(jpeg)) as img:
        img = img.convert("RGB")
        w, h = img.size
        if h > w:
            nh, nw = short_side, int(short_side * w / h)
        else:
            nw, nh = short_side, int(short_side * h / w)
        out = img.resize((nw, nh), Image.LANCZOS)
        buf = io.BytesIO()
        out.save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), nw, nh


def image_tokens(w: int, h: int) -> int:
    return max(1, (w // 32) * (h // 32))


class _Http:
    """The orchestrator's HTTP and websocket surface (swappable in tests)."""

    def __init__(self, base_url: str, timeout_s: float = 60.0) -> None:
        import requests

        self.base = base_url.rstrip("/")
        self.ws_base = "ws" + self.base[len("http"):] if self.base.startswith("http") else self.base
        self.timeout_s = timeout_s
        self.s = requests.Session()

    def health(self) -> dict:
        r = self.s.get(f"{self.base}/health", timeout=10)
        r.raise_for_status()
        return r.json()

    def clear(self, session_id: str) -> None:
        self.s.delete(f"{self.base}/v1/session/{session_id}", timeout=30)

    def chat(self, payload: dict) -> str:
        r = self.s.post(f"{self.base}/v1/chat/completions", json=payload, timeout=self.timeout_s)
        r.raise_for_status()
        for ch in r.json().get("choices") or []:
            content = (ch.get("message") or {}).get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
        return "{}"

    def audio_stream(self, session_id: str, on_blob, stop: threading.Event, ready: threading.Event) -> None:
        # upstream's 409 retry (SVV:684-728: 3 attempts, clear the active session, 0.5 s)
        # and a recorded failure (stream_error / stream_connected), so start can refuse a call with no talker audio.
        # Before this, one 409 at connect left the whole call silent.
        from websockets.exceptions import InvalidStatus
        from websockets.sync.client import connect

        self.stream_error, self.stream_connected = None, False
        url = f"{self.ws_base}/v1/audio/stream/{session_id}"
        try:
            for attempt in range(1, WS_409_ATTEMPTS + 1):
                try:
                    with connect(url, max_size=None, open_timeout=30) as ws:
                        self.stream_connected = True
                        ready.set()
                        while not stop.is_set():
                            try:
                                msg = ws.recv(timeout=0.5)
                            except TimeoutError:
                                continue
                            if isinstance(msg, (bytes, bytearray)):
                                on_blob(bytes(msg))
                    return
                except InvalidStatus as e:
                    status = getattr(getattr(e, "response", None), "status_code", None)
                    if status == 409 and attempt < WS_409_ATTEMPTS and not self.stream_connected:
                        try:
                            active = (self.health() or {}).get("active_session_id")
                            if active and active != session_id:
                                self.clear(active)
                        except Exception:  # noqa: BLE001 - SVV logs and retries
                            LOG.warning("409 retry: orchestrator health/clear failed", exc_info=True)
                        time.sleep(0.5)
                        continue
                    raise
        except Exception as e:  # noqa: BLE001 - logged; start() refuses the call if this happened before connecting
            self.stream_error = f"{type(e).__name__}: {e}"[:300]
            if not stop.is_set():
                LOG.exception("talker audio websocket ended")
        finally:
            ready.set()


class DuplexomniBackend:
    name = "duplexomni"
    brain_default_effort = "none"   # SV8:506-513 enable_thinking False

    def __init__(self, *, base_url: str = DEFAULT_BASE_URL, prompt: Optional[str] = None, brain: str = "off",
                 s2_frames: int = S2_FRAMES_KEPT,
                 frame_every: int = FRAME_EVERY, ctx_budget_tokens: int = CTX_BUDGET_TOKENS,
                 ctx_trim_tokens: int = CTX_TRIM_TOKENS, keep_frames: int = KEEP_FRAMES,
                 seed: Optional[int] = None, http: Any = None, think: str = "model",
                 think_quiet_slices: int = THINK_QUIET_SLICES, think_min_words: int = THINK_MIN_WORDS,
                 temperature: float = TEMPERATURE, top_p: Optional[float] = None,
                 free_wait_s: float = FREE_WAIT_S) -> None:
        self.free_wait_s = float(free_wait_s)   # see _wait_orchestrator_free
        self.temperature = float(temperature)
        self.top_p = None if top_p is None else float(top_p)
        if brain not in ("on", "off"):
            raise ValueError("brain must be on or off")
        self.brain = brain
        if prompt is None:
            prompt = "session" if brain == "on" else "bridge"
        if prompt not in ("bridge", "upstream", "session"):
            raise ValueError("prompt must be bridge, upstream or session")
        self.s2_frames = int(s2_frames)
        self._s2_ring: deque[bytes] = deque(maxlen=max(1, self.s2_frames))   # SV8:652-655 last frames for S2
        self.s2_pushed = 0      # phrases the brain runtime queued
        self.s2_delivered = 0   # phrases handed to the model in from_s2
        if think not in THINK_MODES:
            raise ValueError(f"think must be one of {THINK_MODES}")
        self.think_mode = think
        self.think_quiet_slices = int(think_quiet_slices)
        self.think_min_words = int(think_min_words)
        self._asr_pending: list[str] = []  # user words transcribed since the last System 2 start
        self._asr_quiet = 0
        self.think_starts: list[dict] = []  # {"slice", "source": model|turn_end}
        self.base_url = base_url
        self.prompt_mode = prompt
        self.frame_every = int(frame_every)
        self.ctx_budget = int(ctx_budget_tokens)
        self.ctx_trim = int(ctx_trim_tokens)
        self.keep_frames = int(keep_frames)
        self.http = http or _Http(base_url)
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._s2_queue: deque[str] = deque()
        self._audio: deque[bytes] = deque()
        self._drop_audio = False
        self._stop = threading.Event()
        self._ws_thread: Optional[threading.Thread] = None
        self.session_id: Optional[str] = None
        self.system: str = ""
        self.history: list[dict] = []  # [{"user": content, "assistant": text, "tok": int, "img": int|None}]
        self._pcm24 = bytearray()
        self._slice = 0
        self._next_s2_slice = 0.0
        self._last_frame: Optional[bytes] = None
        self._context: list[tuple[str, str]] = []
        self._turn_open = False
        self._quiet = 0
        self.last_metrics: dict[str, Any] = {}
        self.replies: list[dict] = []

    # Backend

    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self.close()
        try:
            active = (self.http.health() or {}).get("active_session_id")
            if active:
                self.http.clear(active)
        except Exception:  # noqa: BLE001
            LOG.warning("orchestrator health check failed", exc_info=True)
        # wait for the orchestrator to drop the previous session (its DELETE drains the talker
        # backlog first), else refuse the call. Before this the call went on with a 409'd audio stream and no agent voice.
        self._wait_orchestrator_free(self.free_wait_s)
        self.session_id = f"bridge-{uuid.uuid4().hex[:12]}"
        self.system = compose_system_prompt(system_prompt, self.prompt_mode)
        self.history, self._context, self.replies = [], [], []
        self._pcm24 = bytearray()
        self._slice, self._next_s2_slice = 0, 0.0
        self._last_frame = None
        self._turn_open, self._quiet, self._drop_audio = False, 0, False
        self._asr_pending, self._asr_quiet, self.think_starts = [], 0, []
        self._s2_ring.clear()
        self.s2_pushed = self.s2_delivered = 0
        with self._lock:
            self._s2_queue.clear()
            self._audio.clear()
        self._stop.clear()
        ready = threading.Event()
        self._ws_thread = threading.Thread(
            target=self.http.audio_stream, args=(self.session_id, self._on_audio, self._stop, ready),
            name="duplexomni-audio", daemon=True)
        self._ws_thread.start()
        connected = ready.wait(timeout=30)
        # a call with no talker stream would run silent for its whole length; fail it instead.
        err = getattr(self.http, "stream_error", None)
        if not connected or (err and not getattr(self.http, "stream_connected", True)):
            self.close()
            raise RuntimeError(f"DuplexOmni talker audio stream did not open: {err or 'no answer in 30 s'}")

    def _wait_orchestrator_free(self, wait_s: float) -> None:
        """poll /health until no session is active (or ``wait_s`` passes, then raise)."""
        deadline = time.monotonic() + max(0.0, wait_s)
        active = None
        while True:
            try:
                active = (self.http.health() or {}).get("active_session_id")
                if not active:
                    return
            except Exception:  # noqa: BLE001 - a busy orchestrator may not answer; keep polling until the deadline
                active = "(health check failed)"
            if time.monotonic() >= deadline:
                raise RuntimeError(f"DuplexOmni orchestrator still serving {active} after {wait_s:.0f} s "
                                   "(the previous call's talker backlog is still draining); call not started")
            time.sleep(1.0)

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        if self.session_id is None:
            raise RuntimeError("start() must be called before step()")
        if len(pcm16_16k) != STEP_BYTES:
            raise ValueError(f"step needs {STEP_BYTES} bytes, got {len(pcm16_16k)}")
        started = time.perf_counter()
        if frames_jpeg:
            self._last_frame = frames_jpeg[-1]
        self._pcm24 += resample_16k_to_24k(pcm16_16k)
        slice_bytes = IN_RATE_UP * SLICE_MS // 1000 * 2
        events: list[Event] = []
        n = 0
        while len(self._pcm24) >= slice_bytes:
            chunk = bytes(self._pcm24[:slice_bytes])
            del self._pcm24[:slice_bytes]
            events += self._run_slice(chunk)
            n += 1
        events += self._drain_audio()
        if self._turn_open and self._quiet >= SILENT_SLICES_FOR_TURN_END and not events:
            events.append(TurnEnd())
            self._turn_open = False
        self.last_metrics = {"step_s": time.perf_counter() - started, "slices": n, "slice_total": self._slice,
                             "history_slices": len(self.history), "ctx_tokens_est": self._ctx_tokens(),
                             "s2_pending": len(self._s2_queue), "think_starts": len(self.think_starts)}
        return events

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        raise NotImplementedError("DuplexOmni does not call tools; it asks System 2 with [THINK]")

    def inject_backend_text(self, text: str) -> None:
        with self._lock:
            self._s2_queue.extend(split_phrases(text))

    # brain=on (duplexomni_brain.py)

    def brain_wanted(self) -> bool:
        return self.brain == "on"

    def make_brain(self, *, host: Any, brain: Any, system_prompt: str, tools: list[dict]) -> Any:
        from .duplexomni_brain import DuplexomniBrain

        return DuplexomniBrain(host=host, brain=brain, backend=self, system_prompt=system_prompt, tools=tools)

    def push_s2_command(self, cmd: str) -> None:
        """The brain runtime's 【...】 match, queued whole (SV8:529-531 output_commands.append). Thread-safe."""
        with self._lock:
            self._s2_queue.append(cmd)
            self.s2_pushed += 1

    def close(self) -> None:
        self._stop.set()
        if self._ws_thread is not None:
            self._ws_thread.join(timeout=5)
            self._ws_thread = None
        if self.session_id is not None:
            try:
                self.http.clear(self.session_id)
            except Exception:  # noqa: BLE001
                LOG.warning("orchestrator session clear failed", exc_info=True)
        self.session_id = None
        with self._lock:
            self._s2_queue.clear()
            self._audio.clear()

    # internals

    def _on_audio(self, blob: bytes) -> None:
        if self._drop_audio:
            return
        try:
            pcm = wav_to_pcm24k(blob)
        except Exception:  # noqa: BLE001
            LOG.warning("bad talker audio blob of %d bytes", len(blob))
            return
        if pcm:
            with self._lock:
                self._audio.append(pcm)

    def _drain_audio(self) -> list[Event]:
        with self._lock:
            out = [AudioOut(p) for p in self._audio]
            self._audio.clear()
        return out

    def _next_s2(self) -> str:
        with self._lock:
            if not self._s2_queue or self._slice + 1e-9 < self._next_s2_slice:
                return ""
            cmd = self._s2_queue.popleft()
            self.s2_delivered += 1
        gap = self._rng.uniform(S2_GAP_MIN_S, S2_GAP_MAX_S) / (SLICE_MS / 1000.0)
        self._next_s2_slice = self._slice + gap
        return cmd

    def _run_slice(self, pcm24: bytes) -> list[Event]:
        s2_cmd = self._next_s2()
        b64_user = pcm_to_b64_wav(pcm24)
        frame = None
        if self._slice % self.frame_every == 0 and self._last_frame is not None:
            try:
                frame = resize_frame(self._last_frame)
            except Exception:  # noqa: BLE001
                LOG.warning("frame resize failed", exc_info=True)
            if frame is not None and self.brain == "on":
                try:   # SV8:610-632, 818-823: S2's own frame, 720 short side at q95, kept for the next [THINK]
                    self._s2_ring.append(resize_frame(self._last_frame, 720, 95)[0])
                except Exception:  # noqa: BLE001
                    LOG.warning("S2 frame resize failed", exc_info=True)
        s2_text = s2_cmd.replace("'", "\\'")
        if frame is not None:
            b64_frame = base64.b64encode(frame[0]).decode("ascii")
            content = [
                {"type": "text", "text": "{'audio_input': '"},
                {"type": "input_audio", "input_audio": {"data": b64_user, "format": "wav"}},
                {"type": "text", "text": f"', 'from_s2': '{s2_text}', 'input_video': '"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_frame}"}},
                {"type": "text", "text": "'}"},
            ]
            img = image_tokens(frame[1], frame[2])
        else:
            content = [
                {"type": "text", "text": "{'audio_input': '"},
                {"type": "input_audio", "input_audio": {"data": b64_user, "format": "wav"}},
                {"type": "text", "text": f"', 'from_s2': '{s2_text}'}}"},
            ]
            img = None
        entry = {"user": content, "assistant": "{}", "tok": AUDIO_TOKENS_PER_SLICE + WRAPPER_TOKENS + len(s2_text) // 3,
                 "img": img}
        self.history.append(entry)
        self._trim()
        messages = [{"role": "system", "content": self.system}]
        for h in self.history:
            messages.append({"role": "user", "content": h["user"]})
            if h is not entry:
                messages.append({"role": "assistant", "content": h["assistant"]})
        payload = {"messages": messages, "max_tokens": MAX_TOKENS,
                   "temperature": self.temperature, "stream": False, "session_id": self.session_id,
                   "vllm_xargs": {"conversation_id": self.session_id}}
        if self.top_p is not None:
            payload["top_p"] = self.top_p
        t0 = time.perf_counter()
        try:
            reply = self.http.chat(payload)
        except Exception:  # noqa: BLE001 - upstream logs and keeps "{}"
            LOG.exception("thinker request failed at slice %d", self._slice)
            reply = "{}"
        entry["assistant"] = reply
        entry["tok"] += max(1, len(reply) // 3)
        data = parse_reply(reply)
        self.replies.append({"slice": self._slice, "s": round(time.perf_counter() - t0, 3), "from_s2": s2_cmd,
                             "frame": frame is not None, "reply": reply})
        self._slice += 1
        return self._events_for(data)

    def _events_for(self, data: dict) -> list[Event]:
        events: list[Event] = []
        asr = str(data.get("asr") or "")
        tts = str(data.get("tts") or "")
        tts_ctrl = str(data.get("tts_control") or "")
        s2_ctrl = str(data.get("system2_control") or "")
        if asr:
            self._context.append(("User", asr))
            self._asr_pending.append(asr)
            self._asr_quiet = 0
        else:
            self._asr_quiet += 1
        if "[STOP]" in tts_ctrl:
            self._drop_audio = True
            with self._lock:
                self._audio.clear()
        if tts:
            self._context.append(("Agent", tts))
            self._drop_audio = False
            self._turn_open = True
            self._quiet = 0
            events.append(TextOut(tts))
        else:
            self._quiet += 1
        turn_end = (self.think_mode == "turn_end" and not tts and self._asr_quiet >= self.think_quiet_slices
                    and len(" ".join(self._asr_pending).split()) >= self.think_min_words)
        if self.brain == "on" and ("[THINK]" in s2_ctrl or turn_end):
            # SV8:457-485 _consolidate_context: merge the buffer, then empty it. SV8:917-938: frames = last 50.
            request = consolidate(self._context)
            self._context = []
            events.append(ToBrain({"kind": "think", "context": request, "frames": list(self._s2_ring),
                                   "slice": self._slice - 1}))
            self.think_starts.append({"slice": self._slice - 1, "source": "model" if "[THINK]" in s2_ctrl else "turn_end"})
            self._asr_pending = []
        elif self.brain == "on" and "[WAIT]" in s2_ctrl:
            events.append(ToBrain({"kind": "wait", "slice": self._slice - 1}))   # the phrase queue is kept (SV8:437-453)
        elif "[THINK]" in s2_ctrl or turn_end:
            request = consolidate(self._context[-40:])
            events.append(Delegate(request or "(the user is waiting; nothing transcribed yet)"))
            self.think_starts.append({"slice": self._slice - 1, "source": "model" if "[THINK]" in s2_ctrl else "turn_end"})
            self._asr_pending = []
        elif "[WAIT]" in s2_ctrl:
            with self._lock:
                self._s2_queue.clear()
        return events

    def _ctx_tokens(self) -> int:
        return sum(h["tok"] + (h["img"] or 0) for h in self.history)

    def _trim(self) -> None:
        if self._ctx_tokens() <= self.ctx_budget:
            return
        frames_seen = 0
        for h in reversed(self.history):
            if h["img"] is None:
                continue
            frames_seen += 1
            if frames_seen > self.keep_frames:
                _strip_image(h)
        while len(self.history) > 1 and self._ctx_tokens() > self.ctx_trim:
            self.history.pop(0)


def _strip_image(h: dict) -> None:
    content = h["user"]
    s2_part = content[2]["text"].replace(", 'input_video': '", "")
    h["user"] = [content[0], content[1], {"type": "text", "text": s2_part + "}"}]
    h["img"] = None


def make_backend(model_path: str | None = None, **opts: Any) -> DuplexomniBackend:
    """Bridge loader entry (backends.load_backend). Checks the orchestrator is up before returning.

 model_path is unused (the weights live in the stack, see duplexomni_stack.sh). Options
 (--backend-opt): brain=on|off (default off), s2_frames=<int, default 50>, base_url=<http url>,
 prompt=session|bridge|upstream (default session with brain=on, bridge with brain=off), frame_every=<int>,
 ctx_budget_tokens=<int>, ctx_trim_tokens=<int>, keep_frames=<int>, seed=<int>, think=model|turn_end,
 think_quiet_slices=<int>, think_min_words=<int>, temperature=<float, default 0.01>, top_p=<float, not sent by default>.
 """
    allowed = {"brain", "s2_frames", "base_url", "prompt", "frame_every", "ctx_budget_tokens", "ctx_trim_tokens", "keep_frames", "seed",
               "think", "think_quiet_slices", "think_min_words", "temperature", "top_p",
               "free_wait_s"}
    unknown = set(opts) - allowed
    if unknown:
        raise ValueError(f"unknown duplexomni backend options: {sorted(unknown)}")
    kw: dict[str, Any] = {}
    for k in ("s2_frames", "frame_every", "ctx_budget_tokens", "ctx_trim_tokens", "keep_frames", "seed", "think_quiet_slices",
              "think_min_words"):
        if k in opts:
            kw[k] = int(opts[k])
    for k in ("temperature", "top_p", "free_wait_s"):
        if k in opts:
            kw[k] = float(opts[k])
    backend = DuplexomniBackend(base_url=opts.get("base_url", DEFAULT_BASE_URL), prompt=opts.get("prompt"),
                                brain=opts.get("brain", "off"), think=opts.get("think", "model"), **kw)
    health = backend.http.health()
    if not health.get("ok"):
        raise RuntimeError(f"DuplexOmni orchestrator not healthy at {backend.base_url}")
    return backend
