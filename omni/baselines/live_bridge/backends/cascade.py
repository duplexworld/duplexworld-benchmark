"""A generic cascade behind the live bridge: turn detector, then ASR, then a text brain with native tools, then a voice.

Plain version: four separate specialists pass the call along like a relay team. A small listener decides the user has
finished, a transcriber writes down what was said, a text model reads the transcript and looks at the newest screen
pictures and presses the buttons (tool calls), and a voice reads its answer aloud sentence by sentence. One line:
*"ears, brain and voice are three separate models, and each is a config switch."*

Built on ``qwen3omni.Qwen3OmniBackend`` (subclassed, not edited): that class already owns turn detection
(``turn=energy|silero|smart_turn``, ``backends/turn_detect.py``), the screen-frame rule (the newest ``frames_per_turn``
distinct frames with every model turn, user turns and tool-result turns), sentence-streaming voice with streaming
playback, barge-in that keeps only the heard text in history, tool-result waiting, and the turns.jsonl metrics. Its
model client is a sidecar that takes the whole conversation and streams JSON-line events; here ``CascadeClient`` takes
that place. It transcribes each new user audio turn once (the transcript replaces the audio in the history, so later
turns send text), calls the brain with the conversation, the frames and the tools, and turns the brain's stream into
the same events (``first_token``, ``text``, ``tool_call``, ``done``).

Options (--backend-opt), all a config change:

- ``asr``: ``qwen3_asr`` (a local vLLM server, ``asr_url``, ``asr_model``) or ``scribe`` (ElevenLabs Scribe v2 realtime
 over a websocket, ``scribe_usd_per_min`` required). Both get the end-of-turn audio segment the detector cut (the same
 audio for both); Scribe's websocket stays open for the call, the segment is sent faster than real time and committed.
- ``brain``: ``openai`` (any OpenAI-compatible chat endpoint, ``brain_url``, ``brain_model``; for local vLLM
 ``brain_thinking=off`` sends ``chat_template_kwargs.enable_thinking=false``) or ``anthropic`` (Messages API,
 ``brain_model`` e.g. claude-sonnet-5-5, ``anthropic_effort``, ``anthropic_thinking``; key ``ANTHROPIC_API_KEY``).
 Tools are native function calls in both (OpenAI ``tools``; Anthropic ``tool_use``).
- ``voice``: ``fish_local``, ``fish_openrouter`` or ``elevenlabs`` (the qwen3omni clients; ``el_model``, ``el_voice``...).
- ``turn`` (default ``smart_turn``), ``frames_per_turn`` (3), ``max_new_tokens`` (1024), ``stream_play`` (true), and the
 rest of qwen3omni's options.

Money: every billed part (ASR seconds, brain tokens, voice characters) is converted to USD here at the configured rates
and reported as one ``Usage`` per turn in micro-USD (``AUDIO`` response units, 1 unit = 1e-6 USD), so a run script sets
``prices.gemini_live.audio_out_per_mtok=1.0`` and every other gemini_live price to 0. The breakdown goes to turns.jsonl.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re
import threading
import time
import urllib.parse
import wave
from typing import Any, Callable, Iterator, Optional

from .base import IN_RATE, Usage
from .qwen3omni import ELEVENLABS_MODEL, ELEVENLABS_URL, FISH_VOICES_DIR, OPENROUTER_URL, Qwen3OmniBackend, abort_socket

MAX_TOOL_RESULT_CHARS = 6000  # the same cap as the Qwen sidecar
SCREEN_LABEL = "Current screen:"  # the same label the Qwen sidecar puts before frames on a tool-result turn
EMPTY_TRANSCRIPT = "(inaudible)"
ANTHROPIC_URL = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2026-10-21"
ANTHROPIC_KEY_VAR = "ANTHROPIC_API_KEY"
SCRIBE_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
SCRIBE_KEY_VAR = "ELEVENLABS_API_KEY"


def _loopback(host: Optional[str]) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")


def _conn(url: str, timeout: float) -> tuple[http.client.HTTPConnection, str]:
    u = urllib.parse.urlparse(url)
    if u.scheme == "https":
        return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout), u.path.rstrip("/")
    if not _loopback(u.hostname):
        raise ValueError(f"plain http is only allowed to loopback: {url}")
    return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout), u.path.rstrip("/")


def _sse(resp: Any) -> Iterator[tuple[str, str]]:
    """(event, data) pairs of a server-sent-event stream, read line by line as they arrive."""
    ev, data = "", []
    while True:
        raw = resp.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                yield ev, "\n".join(data)
            ev, data = "", []
        elif line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield ev, "\n".join(data)


def pcm_to_wav(pcm16: bytes, rate: int = IN_RATE) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16)
    return b.getvalue()


class _Abortable:
    """Records the HTTP connection in flight so ``cancel`` (barge-in, from the bridge's worker thread) can abort it."""

    _sock: Any = None

    def cancel(self) -> None:
        abort_socket(self._sock)


# ==================== ASR
class QwenAsrClient(_Abortable):
    """Qwen3-ASR served by vLLM on loopback (``POST /v1/audio/transcriptions``, multipart WAV). Free (local)."""

    name = "qwen3_asr"

    def __init__(self, url: str = "http://127.0.0.1:8102/v1", model: str = "Qwen/Qwen3-ASR-1.7B",
                 language: Optional[str] = "en", timeout_s: float = 30.0) -> None:
        u = urllib.parse.urlparse(url)
        if not _loopback(u.hostname):
            raise ValueError("the local ASR server must be on loopback")
        self.url, self.model, self.language, self.timeout_s = url, model, language, timeout_s
        self.usd_per_s = 0.0

    def health(self) -> bool:
        c, base = _conn(self.url, 5)
        try:
            c.request("GET", f"{base}/models")
            r = c.getresponse()
            return r.status == 200 and self.model in r.read().decode("utf-8", "replace")
        finally:
            c.close()

    @staticmethod
    def clean(text: str) -> str:
        """Qwen3-ASR's raw output is ``language English<asr_text>...``; keep the text after the tag when present."""
        m = re.search(r"<asr_text>(.*)", text, re.S)
        return (m.group(1) if m else text).strip()

    def transcribe(self, pcm16_16k: bytes) -> dict:
        t0 = time.perf_counter()
        bnd = f"----cascade{int(t0 * 1e6)}"
        fields = {"model": self.model, "response_format": "json", "temperature": "0"}
        if self.language:
            fields["language"] = self.language
        body = io.BytesIO()
        for k, v in fields.items():
            body.write(f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        body.write(f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"turn.wav\"\r\n"
                   f"Content-Type: audio/wav\r\n\r\n".encode())
        body.write(pcm_to_wav(pcm16_16k))
        body.write(f"\r\n--{bnd}--\r\n".encode())
        c, base = _conn(self.url, self.timeout_s)
        try:
            c.request("POST", f"{base}/audio/transcriptions", body=body.getvalue(),
                      headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
            self._sock = c.sock
            r = c.getresponse()
            raw = r.read()
            if r.status != 200:
                raise RuntimeError(f"ASR HTTP {r.status}: {raw[:200]!r}")
        finally:
            self._sock = None
            c.close()
        text = self.clean(json.loads(raw).get("text", ""))
        return {"text": text, "asr_s": round(time.perf_counter() - t0, 3), "audio_s": len(pcm16_16k) / 2 / IN_RATE, "usd": 0.0}


class ScribeRealtimeClient:
    """ElevenLabs Scribe v2 realtime (``scribe_v2_realtime``), a billed websocket service, used as a streaming ASR.

 Measured a whole segment sent faster than real time and committed at once comes back cut short (the
 commit finalises only what the model has decoded so far, and the next commit on the session came back empty). So
 the audio is streamed as it arrives instead: the backend calls ``feed`` with every 1 s bridge unit (100 ms chunks,
 ``commit: false``), and at the end of the user's turn ``transcribe`` sends ``commit: true`` (with 20 ms of silence,
 a chunk must carry audio) and waits for that commit's ``committed_transcript``. A segment the turn detector drops
 (a backchannel under the agent's speech, noise) is committed and thrown away (``discard``), so it does not leak into
 the next turn. ``asr_s`` is commit to transcript. One websocket per call (``open``/``close``), reopened on the next
 feed if it drops; a reader thread collects transcripts in commit order. Billed per second of audio fed
 (``usd_per_min``, required). The key (``ELEVENLABS_API_KEY``) goes only in the ``xi-api-key`` header.
 """

    name = "scribe"
    streaming = True
    # measured "commit_throttled: Session closed: only 0.02s of uncommitted audio. You need at least 0.3s of
    # uncommitted audio before committing." A commit with less is skipped (its audio joins the next commit).
    MIN_COMMIT_S = 0.3

    def __init__(self, usd_per_min: float, url: str = SCRIBE_URL, model: str = "scribe_v2_realtime",
                 language: Optional[str] = "en", timeout_s: float = 10.0, key_var: str = SCRIBE_KEY_VAR,
                 connect: Optional[Callable[..., Any]] = None) -> None:
        if not usd_per_min or float(usd_per_min) <= 0:
            raise ValueError("no Scribe rate (set scribe_usd_per_min); refusing to start")
        key = os.environ.get(key_var, "")
        if not key:
            raise RuntimeError(f"{key_var} is not set (pass --env-file); refusing to start")
        self._key = key
        u = urllib.parse.urlparse(url)
        if u.scheme != "wss" and not _loopback(u.hostname):
            raise ValueError("plain ws is only allowed to loopback (tests)")
        q = {"model_id": model, "audio_format": f"pcm_{IN_RATE}", "commit_strategy": "manual"}
        if language:
            q["language_code"] = language
        self.url = f"{url}?{urllib.parse.urlencode(q)}"
        self.model, self.timeout_s = model, timeout_s
        self.usd_per_s = float(usd_per_min) / 60.0
        self._connect = connect
        self._ws: Any = None
        self._send_lock = threading.Lock()
        self._cv = threading.Condition()
        self._results: list = []  # committed transcripts (text or an exception), in order
        self._skip = 0  # commits whose transcript is thrown away (discard)
        self._reader: Optional[threading.Thread] = None
        self.fed_s = 0.0  # audio seconds sent since the last transcribe (billed with that turn)
        self.fed_total_s = 0.0
        self.uncommitted_s = 0.0  # audio since the last commit: Scribe refuses a commit under MIN_COMMIT_S and closes

    def __repr__(self) -> str:
        return f"ScribeRealtimeClient(model={self.model!r})"

    def health(self) -> bool:
        return True

    def open(self) -> None:
        if self._ws is not None:
            return
        connect = self._connect
        if connect is None:
            from websockets.sync.client import connect
        ws = connect(self.url, additional_headers={"xi-api-key": self._key}, open_timeout=self.timeout_s, max_size=None)
        first = json.loads(ws.recv(timeout=self.timeout_s))
        if first.get("message_type") != "session_started":
            ws.close()
            raise RuntimeError(f"Scribe did not start a session: {str(first)[:200].replace(self._key, '***')}")
        with self._cv:
            self._results, self._skip = [], 0
        self._ws = ws
        self._reader = threading.Thread(target=self._read, args=(ws,), name="scribe-reader", daemon=True)
        self._reader.start()

    def _read(self, ws: Any) -> None:
        while True:
            try:
                msg = json.loads(ws.recv())
            except Exception as e:  # closed or failed: wake any waiter
                with self._cv:
                    if self._ws is ws:
                        self._results.append(RuntimeError(f"Scribe connection ended: {type(e).__name__}"))
                    self._cv.notify_all()
                return
            kind = msg.get("message_type", "")
            item: Any = None
            if kind == "committed_transcript":
                item = (msg.get("text") or "").strip()
            elif "error" in msg or kind.endswith("error") or kind in ("quota_exceeded", "rate_limited", "commit_throttled",
                                                                       "queue_overflow", "resource_exhausted"):
                item = RuntimeError(f"Scribe {kind}: {str(msg.get('error'))[:200].replace(self._key, '***')}")
            if item is None:
                continue
            with self._cv:
                if self._skip and not isinstance(item, Exception):
                    self._skip -= 1
                else:
                    self._results.append(item)
                self._cv.notify_all()

    def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _send(self, pcm: bytes, commit: bool) -> None:
        step = IN_RATE // 10 * 2  # 100 ms
        chunks = [pcm[i:i + step] for i in range(0, len(pcm), step)] or [b"\x00\x00" * (IN_RATE // 50)]
        with self._send_lock:
            if self._ws is None:
                self.open()
            for i, ch in enumerate(chunks):
                self._ws.send(json.dumps({"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(ch).decode("ascii"),
                                          "commit": commit and i == len(chunks) - 1, "sample_rate": IN_RATE}))
        s = len(pcm) / 2 / IN_RATE
        self.fed_s += s
        self.fed_total_s += s
        self.uncommitted_s = 0.0 if commit else self.uncommitted_s + s

    def feed(self, pcm16_16k: bytes) -> None:
        """One bridge unit of the user's channel, as it arrives (called from the backend's step)."""
        try:
            self._send(pcm16_16k, False)
        except Exception:
            self.close()  # reopened on the next feed; this unit is lost

    def discard(self) -> None:
        """Commit and throw away what was fed since the last commit (a segment that is not a user turn)."""
        if self.uncommitted_s < self.MIN_COMMIT_S:
            return
        try:
            with self._cv:
                self._skip += 1
            self._send(b"\x00\x00" * (IN_RATE // 50), True)
        except Exception:
            self.close()

    def transcribe(self, pcm16_16k: bytes) -> dict:
        """Commit and wait for the transcript of everything fed since the last commit (``pcm16_16k`` is the detector's
 segment of the same audio; it was already streamed, so it only sets ``audio_s``)."""
        if self.uncommitted_s < self.MIN_COMMIT_S:  # e.g. a second segment of the same turn: already in the last commit
            return {"text": "", "asr_s": 0.0, "audio_s": len(pcm16_16k) / 2 / IN_RATE, "usd": 0.0, "skipped_commit": True}
        with self._cv:
            n_before = len(self._results)
        t0 = time.perf_counter()
        self._send(b"\x00\x00" * (IN_RATE // 50), True)
        with self._cv:
            if not self._cv.wait_for(lambda: len(self._results) > n_before, timeout=self.timeout_s):
                raise TimeoutError("Scribe sent no committed transcript")
            item = self._results.pop(n_before)
            del self._results[:n_before]
        if isinstance(item, Exception):
            raise item
        fed, self.fed_s = self.fed_s, 0.0
        return {"text": item, "asr_s": round(time.perf_counter() - t0, 3), "audio_s": len(pcm16_16k) / 2 / IN_RATE,
                "billed_s": round(fed, 3), "usd": round(fed * self.usd_per_s, 8)}


# ==================== brains
def _tool_result_text(content: Any) -> str:
    return str(content if content is not None else "")[:MAX_TOOL_RESULT_CHARS]


def _user_text(m: dict) -> str:
    c = m.get("content")
    if isinstance(c, str):
        return c
    return " ".join(p.get("text", "") for p in c or [] if p.get("type") == "text").strip()


QWEN_NON_THINKING_SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5}


class OpenAIChatBrain(_Abortable):
    """Any OpenAI-compatible ``/chat/completions`` endpoint, streamed: local vLLM (A1) or OpenRouter (A2). Tools as OpenAI tools.

 - ``thinking=off`` adds ``chat_template_kwargs: {"enable_thinking": false}`` (Qwen3.8 on vLLM); ``default`` sends nothing.
 - ``sampling``: a dict passed as is; default the Qwen3.8 card's non-thinking set; ``{}`` sends none (Claude rejects
 non-default sampling).
 - ``extra``: more body fields, e.g. OpenRouter's ``{"reasoning": {"effort": "low"}, "usage": {"include": true}}``.
 - ``cache="anthropic"``: the system prompt goes as a text part with ``cache_control`` (OpenRouter passes Anthropic
 cache breakpoints through; the tools render before the system prompt, so both are cached).
 - Reasoning replay: ``reasoning_details`` streamed by OpenRouter are kept and sent back on that assistant turn
 (Anthropic needs the thinking that preceded a tool call); a turn cut by barge-in is sent without them.
 - Money: ``usage.cost`` (USD, OpenRouter) when the endpoint reports it, else tokens at ``usd_*_per_m`` (0 for local).
 - ``key_var``: the env var holding a bearer key (only sent in the Authorization header, never logged).
 """

    name = "openai"

    def __init__(self, url: str = "http://127.0.0.1:8100/v1", model: str = "Qwen/Qwen3.8-27B-FP8", thinking: str = "off",
                 sampling: Optional[dict] = None, usd_in_per_m: float = 0.0, usd_out_per_m: float = 0.0,
                 key_var: Optional[str] = None, timeout_s: float = 120.0, extra: Optional[dict] = None,
                 cache: Optional[str] = None, usd_cache_read_per_m: float = 0.0, usd_cache_write_per_m: float = 0.0) -> None:
        self.url, self.model, self.thinking, self.timeout_s = url, model, thinking, timeout_s
        self.sampling = dict(QWEN_NON_THINKING_SAMPLING if sampling is None else sampling)
        self.usd_in, self.usd_out = float(usd_in_per_m) / 1e6, float(usd_out_per_m) / 1e6
        self.usd_cache_read, self.usd_cache_write = float(usd_cache_read_per_m) / 1e6, float(usd_cache_write_per_m) / 1e6
        self.extra, self.cache = dict(extra or {}), cache
        self._key = ""
        if key_var:
            self._key = os.environ.get(key_var, "")
            if not self._key:
                raise RuntimeError(f"{key_var} is not set (pass --env-file); refusing to start")
        if urllib.parse.urlparse(url).scheme != "https" and not _loopback(urllib.parse.urlparse(url).hostname):
            raise ValueError("plain http brain only on loopback")
        self._pending_reasoning: Optional[dict] = None

    def __repr__(self) -> str:
        return f"OpenAIChatBrain(url={self.url!r}, model={self.model!r}, thinking={self.thinking!r}, extra={self.extra!r})"

    def health(self) -> bool:
        c, base = _conn(self.url, 5)
        try:
            c.request("GET", f"{base}/models", headers=self._auth())
            r = c.getresponse()
            return r.status == 200 and self.model in r.read().decode("utf-8", "replace")
        finally:
            c.close()

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    def _attach_reasoning(self, messages: list[dict]) -> None:
        p, self._pending_reasoning = self._pending_reasoning, None
        if not p:
            return
        for m in reversed(messages):
            if m.get("role") != "assistant":
                continue
            if "_reasoning" not in m and [(c["name"], c.get("arguments") or {}) for c in m.get("tool_calls") or []] == p["calls"]:
                m["_reasoning"], m["_reasoning_text"] = p["details"], p["text"]
            return

    def build(self, system: str, messages: list[dict], tools: list[dict], frames_b64: list[str]) -> list[dict]:
        self._attach_reasoning(messages)
        if self.cache == "anthropic":
            out: list[dict] = [{"role": "system", "content": [{"type": "text", "text": system or "",
                                                                "cache_control": {"type": "ephemeral"}}]}]
        else:
            out = [{"role": "system", "content": system or ""}]
        for m in messages:
            r = m["role"]
            if r == "user":
                out.append({"role": "user", "content": _user_text(m) or EMPTY_TRANSCRIPT})
            elif r == "assistant":
                msg: dict = {"role": "assistant", "content": m.get("content") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": json.dumps(c.get("arguments") or {})}}
                                         for c in m["tool_calls"]]
                if m.get("_reasoning") and (m.get("content") or "") == (m.get("_reasoning_text") or ""):
                    msg["reasoning_details"] = m["_reasoning"]  # unchanged turn: its reasoning goes back as it came
                out.append(msg)
            elif r == "tool":
                out.append({"role": "tool", "tool_call_id": m.get("tool_call_id", ""), "content": _tool_result_text(m.get("content"))})
        if frames_b64:
            imgs = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + f}} for f in frames_b64]
            if out[-1]["role"] == "user":
                out[-1]["content"] = [{"type": "text", "text": out[-1]["content"]}] + imgs
            else:
                out.append({"role": "user", "content": [{"type": "text", "text": SCREEN_LABEL}] + imgs})
        return out

    def stream(self, system: str, messages: list[dict], tools: list[dict], frames_b64: list[str],
               max_tokens: int) -> Iterator[dict]:
        body: dict[str, Any] = {"model": self.model, "messages": self.build(system, messages, tools, frames_b64),
                                "stream": True, "stream_options": {"include_usage": True}, "max_tokens": max_tokens,
                                **self.sampling}
        if tools:
            body["tools"], body["tool_choice"] = tools, "auto"
        if self.thinking == "off":
            body["chat_template_kwargs"] = {"enable_thinking": False}
        body.update(self.extra)
        t0 = time.perf_counter()
        c, base = _conn(self.url, self.timeout_s)
        calls: dict[int, dict] = {}
        usage: dict = {}
        first = None
        first_reasoning = None
        reasoning: dict[int, dict] = {}
        text_parts: list[str] = []
        try:
            c.request("POST", f"{base}/chat/completions", body=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", **self._auth()})
            self._sock = c.sock
            r = c.getresponse()
            if r.status != 200:
                raise RuntimeError(f"brain HTTP {r.status}: {r.read()[:300]!r}")
            for _, data in _sse(r):
                if data.strip() == "[DONE]":
                    break
                d = json.loads(data)
                if d.get("usage"):
                    usage = d["usage"]
                if d.get("error"):
                    raise RuntimeError(f"brain stream error: {str(d['error'])[:300]}")
                for ch in d.get("choices") or []:
                    delta = ch.get("delta") or {}
                    if first_reasoning is None and (delta.get("reasoning") or delta.get("reasoning_content") or delta.get("reasoning_details")):
                        first_reasoning = time.perf_counter() - t0
                    for rd in delta.get("reasoning_details") or []:  # merged by index: text pieces joined, other fields kept
                        slot = reasoning.setdefault(int(rd.get("index", len(reasoning))), {})
                        for k, v in rd.items():
                            if k in ("text", "summary", "data", "signature") and isinstance(v, str) and k in slot and slot[k]:
                                slot[k] += v
                            elif v is not None:
                                slot[k] = v
                    # time to first token: the first answer token (speech text or a tool call), not reasoning
                    if first is None and (delta.get("content") or delta.get("tool_calls")):
                        first = time.perf_counter() - t0
                        yield {"ev": "first_token", "brain_ttft_s": round(first, 3)}
                    if delta.get("content"):
                        text_parts.append(delta["content"])
                        yield {"ev": "text", "text": delta["content"]}
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(int(tc.get("index", 0)), {"name": "", "args": ""})
                        fn = tc.get("function") or {}
                        slot["name"] += fn.get("name") or ""
                        slot["args"] += fn.get("arguments") or ""
        finally:
            self._sock = None
            c.close()
        errors, emitted = [], []
        for i in sorted(calls):
            try:
                args = json.loads(calls[i]["args"] or "{}")
            except json.JSONDecodeError as e:
                errors.append(f"{calls[i]['name']}: bad arguments JSON ({e})")
                continue
            args = args if isinstance(args, dict) else {}
            emitted.append((calls[i]["name"], args))
            yield {"ev": "tool_call", "name": calls[i]["name"], "arguments": args}
        self._pending_reasoning = None
        if reasoning and not errors:
            self._pending_reasoning = {"details": [reasoning[i] for i in sorted(reasoning)], "calls": emitted,
                                       "text": " ".join("".join(text_parts).split())}
        pd = usage.get("prompt_tokens_details") or {}
        pt, ct = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        cached, cw = int(pd.get("cached_tokens") or 0), int(pd.get("cache_write_tokens") or 0)
        rt = int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
        if usage.get("cost") is not None:
            usd, source = float(usage["cost"]), "reported"
        else:
            usd = ((pt - cached - cw) * self.usd_in + cached * self.usd_cache_read + cw * self.usd_cache_write + ct * self.usd_out)
            source = "rates"
        out = {"ev": "brain_done", "brain_s": round(time.perf_counter() - t0, 3), "prompt_tokens": pt,
               "completion_tokens": ct, "cached_tokens": cached, "parse_errors": errors, "usd": round(usd, 8),
               "usd_source": source}
        if cw:
            out["cache_write_tokens"] = cw
        if rt:
            out["reasoning_tokens"] = rt
        if first_reasoning is not None:
            out["brain_first_reasoning_s"] = round(first_reasoning, 3)
        yield out


class AnthropicBrain(_Abortable):
    """Claude through the Messages API, streamed, raw HTTP (the bridge's other remote clients are stdlib HTTP too, and
 the bridge env has no ``anthropic`` package). Tools as Anthropic tools (``input_schema``), results as
 ``tool_result`` blocks, frames as base64 ``image`` blocks.

 ``thinking`` (default ``between_tools``: Claude Sonnet 5.5's lowest setting, no extended thinking, accepted at
 effort high or below) and ``effort`` (default ``low``) go in as ``thinking`` and ``output_config.effort``. No
 sampling parameters (non-default values are a 400 on this model). The tool list and system prompt are identical
 every turn, so both carry ``cache_control``. Assistant turns are replayed with the exact blocks Claude returned
 (thinking blocks included) unless barge-in cut the text, in which case only the heard text and the tool_use blocks
 are sent. The key goes only in the ``x-api-key`` header.
 """

    name = "anthropic"

    def __init__(self, model: str = "claude-sonnet-5-5", effort: str = "low", thinking: str = "between_tools",
                 url: str = ANTHROPIC_URL, usd_in_per_m: float = 2.0, usd_out_per_m: float = 10.0,
                 usd_cache_read_per_m: float = 0.20, usd_cache_write_per_m: float = 2.50, timeout_s: float = 120.0,
                 key_var: str = ANTHROPIC_KEY_VAR, cache: bool = True) -> None:
        key = os.environ.get(key_var, "")
        if not key:
            raise RuntimeError(f"{key_var} is not set (pass --env-file); refusing to start")
        self._key = key
        self.model, self.effort, self.thinking, self.url, self.timeout_s, self.cache = model, effort, thinking, url, timeout_s, cache
        self.rates = {"in": float(usd_in_per_m) / 1e6, "out": float(usd_out_per_m) / 1e6,
                      "cache_read": float(usd_cache_read_per_m) / 1e6, "cache_write": float(usd_cache_write_per_m) / 1e6}
        self._pending_raw: Optional[dict] = None  # the last response's blocks, attached to its assistant message next turn

    def __repr__(self) -> str:
        return f"AnthropicBrain(model={self.model!r}, effort={self.effort!r}, thinking={self.thinking!r})"

    def health(self) -> bool:
        return True

    @staticmethod
    def tools_to_anthropic(tools: list[dict], cache: bool) -> list[dict]:
        out = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}} for t in tools]
        if out and cache:
            out[-1]["cache_control"] = {"type": "ephemeral"}
        return out

    def _attach_raw(self, messages: list[dict]) -> None:
        """Give the previous response's exact blocks to the assistant message the backend built from it."""
        p, self._pending_raw = self._pending_raw, None
        if not p:
            return
        for m in reversed(messages):
            if m.get("role") != "assistant":
                continue
            if "_raw" not in m and [(c["name"], c.get("arguments") or {}) for c in m.get("tool_calls") or []] == p["calls"]:
                m["_raw"], m["_raw_text"] = p["blocks"], p["text"]
                ids = [b["id"] for b in p["blocks"] if b.get("type") == "tool_use"]
                m["_raw_ids"] = {c["id"]: ids[i] for i, c in enumerate(m.get("tool_calls") or []) if i < len(ids)}
            return

    def build(self, messages: list[dict], frames_b64: list[str]) -> list[dict]:
        self._attach_raw(messages)
        idmap: dict[str, str] = {}
        out: list[dict] = []

        def user_blocks() -> list:
            if not out or out[-1]["role"] != "user":
                out.append({"role": "user", "content": []})
            return out[-1]["content"]

        for m in messages:
            r = m["role"]
            if r == "user":
                user_blocks().append({"type": "text", "text": _user_text(m) or EMPTY_TRANSCRIPT})
            elif r == "tool":
                tid = idmap.get(m.get("tool_call_id", ""), m.get("tool_call_id", ""))
                user_blocks().append({"type": "tool_result", "tool_use_id": tid,
                                      "content": _tool_result_text(m.get("content")) or "(empty)"})
            elif r == "assistant":
                idmap.update(m.get("_raw_ids") or {})
                if m.get("_raw") is not None and (m.get("content") or "") == (m.get("_raw_text") or ""):
                    blocks = m["_raw"]  # unchanged: the exact blocks, thinking included
                else:
                    blocks = []
                    if m.get("content"):
                        blocks.append({"type": "text", "text": m["content"]})
                    for c in m.get("tool_calls") or []:
                        blocks.append({"type": "tool_use", "id": (m.get("_raw_ids") or {}).get(c["id"], c["id"]),
                                       "name": c["name"], "input": c.get("arguments") or {}})
                if blocks:
                    out.append({"role": "assistant", "content": blocks})
        if frames_b64:
            ub = user_blocks()
            if ub and ub[-1].get("type") == "tool_result":
                ub.append({"type": "text", "text": SCREEN_LABEL})
            ub.extend({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": f}} for f in frames_b64)
        # tool_result blocks must come first in a user message: keep them in front, text and images after
        for msg in out:
            if msg["role"] == "user":
                msg["content"].sort(key=lambda b: 0 if b.get("type") == "tool_result" else 1)
        return out

    def stream(self, system: str, messages: list[dict], tools: list[dict], frames_b64: list[str],
               max_tokens: int) -> Iterator[dict]:
        body: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens, "stream": True,
                                "messages": self.build(messages, frames_b64),
                                "thinking": {"type": self.thinking}, "output_config": {"effort": self.effort}}
        if system:
            body["system"] = [{"type": "text", "text": system, **({"cache_control": {"type": "ephemeral"}} if self.cache else {})}]
        if tools:
            body["tools"] = self.tools_to_anthropic(tools, self.cache)
            body["tool_choice"] = {"type": "auto"}
        t0 = time.perf_counter()
        c, base = _conn(self.url, self.timeout_s)
        blocks: dict[int, dict] = {}
        partial: dict[int, str] = {}
        usage: dict = {}
        stop = None
        first = None
        try:
            c.request("POST", f"{base}/v1/messages", body=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", "x-api-key": self._key, "anthropic-version": ANTHROPIC_VERSION})
            self._sock = c.sock
            r = c.getresponse()
            if r.status != 200:
                raise RuntimeError(f"Anthropic HTTP {r.status}: {r.read()[:300].decode('utf-8', 'replace').replace(self._key, '***')}")
            for _, data in _sse(r):
                d = json.loads(data)
                t = d.get("type")
                if t == "message_start":
                    usage.update((d.get("message") or {}).get("usage") or {})
                elif t == "content_block_start":
                    blocks[d["index"]] = dict(d["content_block"])
                    partial[d["index"]] = ""
                elif t == "content_block_delta":
                    i, delta = d["index"], d["delta"]
                    if first is None:
                        first = time.perf_counter() - t0
                        yield {"ev": "first_token", "brain_ttft_s": round(first, 3)}
                    dt = delta.get("type")
                    if dt == "text_delta":
                        blocks[i]["text"] = blocks[i].get("text", "") + delta["text"]
                        yield {"ev": "text", "text": delta["text"]}
                    elif dt == "input_json_delta":
                        partial[i] += delta.get("partial_json", "")
                    elif dt == "thinking_delta":
                        blocks[i]["thinking"] = blocks[i].get("thinking", "") + delta.get("thinking", "")
                    elif dt == "signature_delta":
                        blocks[i]["signature"] = blocks[i].get("signature", "") + delta.get("signature", "")
                elif t == "content_block_stop":
                    i = d["index"]
                    if blocks.get(i, {}).get("type") == "tool_use":
                        try:
                            blocks[i]["input"] = json.loads(partial[i] or "{}")
                        except json.JSONDecodeError:
                            blocks[i]["input"] = {}
                            blocks[i]["_bad_json"] = True
                elif t == "message_delta":
                    usage.update(d.get("usage") or {})
                    stop = (d.get("delta") or {}).get("stop_reason") or stop
                elif t == "error":
                    raise RuntimeError(f"Anthropic stream error: {str(d.get('error'))[:300]}")
        finally:
            self._sock = None
            c.close()
        ordered = [blocks[i] for i in sorted(blocks)]
        errors, calls = [], []
        for b in ordered:
            if b.get("type") == "tool_use":
                if b.pop("_bad_json", False):
                    errors.append(f"{b.get('name')}: bad arguments JSON")
                    continue
                calls.append((b["name"], b.get("input") or {}))
                yield {"ev": "tool_call", "name": b["name"], "arguments": b.get("input") or {}}
        text = "".join(b.get("text", "") for b in ordered if b.get("type") == "text")
        # only blocks whose tool_use survived parsing are replayable as is
        self._pending_raw = None if errors else {"blocks": ordered, "text": " ".join(text.split()), "calls": calls}
        if stop == "refusal":
            errors.append("stop_reason refusal")
        it, ot = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
        cr, cw = int(usage.get("cache_read_input_tokens") or 0), int(usage.get("cache_creation_input_tokens") or 0)
        usd = it * self.rates["in"] + ot * self.rates["out"] + cr * self.rates["cache_read"] + cw * self.rates["cache_write"]
        yield {"ev": "brain_done", "brain_s": round(time.perf_counter() - t0, 3), "prompt_tokens": it + cr + cw,
               "completion_tokens": ot, "cached_tokens": cr, "cache_write_tokens": cw, "stop_reason": stop,
               "parse_errors": errors, "usd": round(usd, 8)}


# ==================== the client the Qwen3OmniBackend drives
class CascadeClient:
    """Stands in for the Qwen sidecar: ``turn(payload)`` yields the sidecar's JSON events from ASR plus brain."""

    def __init__(self, asr: Any, brain: Any) -> None:
        self.asr, self.brain = asr, brain
        self._cancelled = False

    def cancel(self) -> None:
        """Barge-in: abort the ASR or brain request in flight; a turn still in ASR never starts the brain."""
        self._cancelled = True
        for part in (self.asr, self.brain):
            fn = getattr(part, "cancel", None)
            if callable(fn):
                fn()

    def health(self) -> dict:
        return {"ok": bool(self.asr.health()) and bool(self.brain.health()), "talker": False}

    def turn(self, payload: dict) -> Iterator[dict]:
        self._cancelled = False
        t0 = time.perf_counter()
        metrics: dict[str, Any] = {"asr": getattr(self.asr, "name", "?"), "brain": getattr(self.brain, "name", "?"),
                                   "brain_model": getattr(self.brain, "model", None)}
        asr_usd, asr_s, asr_texts = 0.0, [], []
        # each user audio turn is transcribed once; the transcript replaces the audio in the backend's history
        for m in payload["messages"]:
            if m.get("role") != "user" or not isinstance(m.get("content"), list):
                continue
            if not any(p.get("type") == "audio" for p in m["content"]):
                continue
            parts = []
            for p in m["content"]:
                if p.get("type") == "audio":
                    try:
                        res = self.asr.transcribe(base64.b64decode(p["pcm16_16k_b64"]))
                    except Exception as e:  # a failed transcription loses this turn's words, not the call
                        if self._cancelled:
                            raise
                        res = {"text": "", "asr_s": 0.0, "usd": 0.0}
                        metrics.setdefault("asr_errors", []).append(f"{type(e).__name__}: {str(e)[:160]}")
                    asr_usd += res.get("usd", 0.0)
                    asr_s.append(res["asr_s"])
                    asr_texts.append(res["text"])
                    parts.append({"type": "text", "text": res["text"]})
                else:
                    parts.append(p)
            m["content"] = parts
        if asr_s:
            metrics.update({"asr_final_s": round(sum(asr_s), 3), "asr_text": " | ".join(asr_texts), "asr_usd": round(asr_usd, 8)})
        t_brain = time.perf_counter()
        text_parts: list[str] = []
        done: dict = {}
        if self._cancelled:  # the user cut in during ASR: the brain is not called
            yield {"ev": "done", "text": "", "metrics": {**metrics, "cancelled_before_brain": True}, "parse_errors": []}
            return
        stream = self.brain.stream(payload.get("system", ""), payload["messages"], payload.get("tools") or [],
                                   payload.get("frames") or [], int(payload.get("max_new_tokens") or 1024))
        try:
            yield from self._relay(stream, t0, metrics, text_parts, done)
        finally:
            stream.close()  # on cancel this runs the brain's finally, which closes its connection
        metrics.update({"brain_s": done.get("brain_s"), "prompt_tokens": done.get("prompt_tokens"),
                        "completion_tokens": done.get("completion_tokens"), "cached_tokens": done.get("cached_tokens"),
                        "brain_usd": done.get("usd", 0.0), "brain_wait_s": round(t_brain - t0, 3)})
        for k in ("cache_write_tokens", "stop_reason", "reasoning_tokens", "brain_first_reasoning_s", "usd_source"):
            if k in done:
                metrics[k] = done[k]
        yield {"ev": "done", "text": "".join(text_parts), "metrics": metrics, "parse_errors": done.get("parse_errors") or []}

    @staticmethod
    def _relay(stream: Iterator[dict], t0: float, metrics: dict, text_parts: list, done: dict) -> Iterator[dict]:
        for ev in stream:
            k = ev["ev"]
            if k == "first_token":
                metrics["brain_ttft_s"] = ev["brain_ttft_s"]
                yield {"ev": "first_token", "t_s": round(time.perf_counter() - t0, 3)}  # from the turn start (ASR included)
            elif k == "text":
                text_parts.append(ev["text"])
                yield ev
            elif k == "tool_call":
                yield ev
            elif k == "brain_done":
                done.update(ev)


# ==================== the backend
class _VadTap:
    """Wraps the turn detector: every signal it returns is also handed to ``on_sig`` (attributes pass through)."""

    def __init__(self, inner: Any, on_sig: Callable[[Any], None]) -> None:
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_on_sig", on_sig)

    def feed(self, pcm: bytes) -> list:
        sigs = self._inner.feed(pcm)
        for s in sigs:
            self._on_sig(s)
        return sigs

    def __getattr__(self, k: str) -> Any:
        return getattr(self._inner, k)

    def __setattr__(self, k: str, v: Any) -> None:
        setattr(self._inner, k, v)


VOICES = {"fish_local": ("fish", "local"), "fish_openrouter": ("fish", "openrouter"), "elevenlabs": ("elevenlabs", None)}


class CascadeBackend(Qwen3OmniBackend):
    name = "cascade"

    def __init__(self, model_path: Optional[str] = None, *, asr: Any = "qwen3_asr", brain: Any = "openai",
                 voice: str = "fish_local", turn: str = "smart_turn", max_new_tokens: Any = 1024,
                 asr_url: str = "http://127.0.0.1:8102/v1", asr_model: str = "Qwen/Qwen3-ASR-1.7B",
                 asr_language: str = "en", scribe_usd_per_min: Any = None, scribe_url: str = SCRIBE_URL,
                 brain_url: str = "http://127.0.0.1:8100/v1", brain_model: Optional[str] = None,
                 brain_thinking: str = "off", brain_usd_in_per_m: Any = None, brain_usd_out_per_m: Any = None,
                 brain_key_var: Optional[str] = None, brain_sampling: str = "qwen", brain_extra: Any = None,
                 brain_cache: Optional[str] = None, brain_usd_cache_read_per_m: Any = None, brain_usd_cache_write_per_m: Any = None,
                 anthropic_effort: str = "low", anthropic_thinking: str = "between_tools", anthropic_url: str = ANTHROPIC_URL,
                 label: Optional[str] = None, fish: Any = None, **opts: Any) -> None:
        if voice not in VOICES:
            raise ValueError(f"voice must be one of {sorted(VOICES)}")
        tts, fish_mode = VOICES[voice]
        if isinstance(asr, str):
            if asr == "qwen3_asr":
                asr = QwenAsrClient(asr_url, asr_model, asr_language or None)
            elif asr == "scribe":
                asr = ScribeRealtimeClient(float(scribe_usd_per_min or 0), scribe_url, language=asr_language or None)
            else:
                raise ValueError("asr must be qwen3_asr or scribe")
        if isinstance(brain, str):
            if brain == "openai":
                if brain_sampling not in ("qwen", "none"):
                    raise ValueError("brain_sampling must be qwen or none")
                extra = json.loads(brain_extra) if isinstance(brain_extra, str) else brain_extra
                brain = OpenAIChatBrain(brain_url, brain_model or "Qwen/Qwen3.8-27B-FP8", brain_thinking,
                                        sampling=None if brain_sampling == "qwen" else {},
                                        usd_in_per_m=float(brain_usd_in_per_m or 0), usd_out_per_m=float(brain_usd_out_per_m or 0),
                                        key_var=brain_key_var or None, extra=extra, cache=brain_cache or None,
                                        usd_cache_read_per_m=float(brain_usd_cache_read_per_m or 0),
                                        usd_cache_write_per_m=float(brain_usd_cache_write_per_m or 0))
            elif brain == "anthropic":
                kw = {}
                if brain_usd_in_per_m is not None:
                    kw["usd_in_per_m"] = float(brain_usd_in_per_m)
                if brain_usd_out_per_m is not None:
                    kw["usd_out_per_m"] = float(brain_usd_out_per_m)
                brain = AnthropicBrain(brain_model or "claude-sonnet-5-5", anthropic_effort, anthropic_thinking,
                                       anthropic_url, **kw)
            else:
                raise ValueError("brain must be openai or anthropic")
        if fish_mode:
            opts["fish_mode"] = fish_mode
        super().__init__(model_path, client=CascadeClient(asr, brain), tts=tts, turn=turn, max_new_tokens=max_new_tokens,
                         fish=fish, **opts)
        self.asr, self.brain, self.voice = asr, brain, voice
        self.label = label
        self.name = "cascade"

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list:
        if getattr(self.asr, "streaming", False):  # a streaming ASR hears the user's channel as it arrives
            self.asr.feed(pcm16_16k)
        return super().step(pcm16_16k, frames_jpeg)

    def _on_vad(self, sig: Any) -> None:
        if sig.kind == "noise" and getattr(self.asr, "streaming", False):
            self.asr.discard()

    def start(self, system_prompt: str, tools: list[dict]) -> None:
        if not isinstance(self.vad, _VadTap):
            self.vad = _VadTap(self.vad, self._on_vad)
        super().start(system_prompt, tools)
        if hasattr(self.asr, "open"):
            self.asr.open()
        self._write({"kind": "cascade_config", "label": self.label, "asr": repr(self.asr), "brain": repr(self.brain),
                     "brain_model": getattr(self.brain, "model", None), "voice": self.voice,
                     "voice_model": getattr(self.fish, "model", None) or getattr(self.fish, "voice", None)})

    def close(self) -> None:
        tail = float(getattr(self.asr, "fed_s", 0.0) or 0.0)
        if tail:  # audio streamed after the last user turn: billed by the vendor, not reported to the harness
            self._write({"kind": "asr_unreported_tail", "audio_s": round(tail, 2),
                         "usd": round(tail * getattr(self.asr, "usd_per_s", 0.0), 8),
                         "fed_total_s": round(getattr(self.asr, "fed_total_s", 0.0), 2)})
        super().close()
        if hasattr(self.asr, "close"):
            self.asr.close()

    def _finish_turn(self, text: str, tool_calls: list[dict], items: list, usage_chars: int, heard: Optional[str]) -> list:
        """The parent's events, with its character Usage replaced by one micro-USD Usage for ASR, brain and voice."""
        out = [e for e in super()._finish_turn(text, tool_calls, items, usage_chars, heard) if not isinstance(e, Usage)]
        m = self.turn_log[-1] if self.turn_log else {}
        tts_usd = float(m.get("tts_usd") or 0.0)
        usd = float(m.get("asr_usd") or 0.0) + float(m.get("brain_usd") or 0.0) + tts_usd
        m["turn_usd"] = round(usd, 8)
        if usd > 0:
            out.insert(0, Usage(response={"AUDIO": int(round(usd * 1e6))},
                                note="cascade USD in micro-USD units: asr %.6f, brain %.6f, voice %.6f" % (
                                    float(m.get("asr_usd") or 0.0), float(m.get("brain_usd") or 0.0), tts_usd)))
        return out


def make_backend(model_path: Optional[str] = None, **opts: Any) -> CascadeBackend:
    """Bridge loader entry: checks the ASR and brain answer before the bridge reports ready."""
    b = CascadeBackend(model_path, **opts)
    h = b.client.health()
    if not h.get("ok"):
        raise RuntimeError(f"cascade not ready: asr or brain health failed ({b.asr!r}, {b.brain!r})")
    if b.voice == "fish_local":
        c = http.client.HTTPConnection(b.fish.host, b.fish.port, timeout=5)
        try:
            c.request("GET", "/health")
            if c.getresponse().status != 200:
                raise RuntimeError("local Fish is not healthy")
        finally:
            c.close()
    return b


__all__ = ["CascadeBackend", "CascadeClient", "OpenAIChatBrain", "AnthropicBrain", "QwenAsrClient", "ScribeRealtimeClient",
           "make_backend", "ELEVENLABS_MODEL", "ELEVENLABS_URL", "OPENROUTER_URL", "FISH_VOICES_DIR"]
