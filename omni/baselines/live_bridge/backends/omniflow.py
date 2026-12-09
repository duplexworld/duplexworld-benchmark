"""JoyFox OmniFlow 9B (a MiniCPM-o 4.5 fine-tune) on the stock MiniCPM-o duplex path, one 1 s unit per step.

Model: ``joyfox/JoyFox-OmniFlow-9B`` at revision 7c2caefd (Apache-2.0 metadata, built on MiniCPM-o 4.5, so the
upstream MiniCPM-o licence terms also apply). Only the language model differs from MiniCPM-o 4.5; the audio and
vision encoders, the TTS and token2wav are byte-identical.

What runs, and the one adaptation:

- The release's Python files cannot run the duplex path under any transformers version (checked):
 under 4.51 (the version the model card recommends) its edited audio encoder layer passes ``past_key_values=``
 to a Whisper attention that only takes ``past_key_value=`` (TypeError on the first audio unit); under 4.57
 (its config.json) the streaming audio encoder calls ``DynamicCache.get_usable_length`` and the duplex
 StreamDecoder reads ``DynamicCache.key_cache``, both removed by then (AttributeError). The release's code
 edits are LLaMA-Factory training conveniences plus that port. So the weights, tokenizer and configs are the
 release's own, and the Python files are MiniCPM-o 4.5's (revision 503e7542), the code the fine-tune was made
 from, under transformers 4.51.0 (env ``minicpmo``). ``assemble_model_dir`` builds that directory of symlinks.
- Duplex is upstream's ``MiniCPMO.as_duplex``: per second one ``streaming_prefill`` (audio plus the newest
 frame, OMNI mode) and one ``streaming_generate`` (at most ``max_new_speak_tokens_per_chunk`` tokens, the TTS
 speaking what the LLM writes).
- Tools: the stock duplex path has no tool channel. The tool list goes into the system prompt exactly as the
 release's chat template renders it (``# Tools`` with ``<tool_call>{"name", "arguments"}</tool_call>``). When
 the model writes a ``<tool_call>`` span in its speech stream the backend parses it into a ``ToolCall``, keeps
 it out of the text, and withholds the audio of any unit that holds tool tokens (the TTS would read the JSON
 aloud). Results go back as one TEXT unit ``<tool_response>...</tool_response>`` (the template's format), fed
 before that step's audio unit and followed by one generation, so the model can speak about the result.
- The system prompt is the bridge's prompt; the prefix is fed in chunks (``gander._chunked_prefix_feed``), not
 one token per forward pass, so 23 tools take seconds instead of minutes.
- Sliding window: upstream's ``basic`` mode, with both water lines measured above the system prompt (upstream
 counts the whole cache, so a 10k-token tool prompt would trigger it every unit).
- ``Usage`` events report the local token counts by modality (the bridge driver prices them at 0).
"""

from __future__ import annotations

import gc
import io
import json
import logging
import os
import sys
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from .base import STEP_BYTES, AudioOut, Event, TextOut, ToolCall, TurnEnd, Usage
from .gander import _chunked_prefix_feed

LOG = logging.getLogger("live_bridge.omniflow")

HUB = Path("var/hf_cache/hub")
MODEL_ID = "joyfox/JoyFox-OmniFlow-9B"
REVISION = "7c2caefdfffcec4b90b27b6b50a640405b4d8a22"
SNAPSHOT = HUB / f"models--joyfox--JoyFox-OmniFlow-9B/snapshots/{REVISION}"
BASE_CODE = HUB / "models--openbmb--MiniCPM-o-4_5/snapshots/503e754207c94da6bb26850b4469f367c9ea3582"
ASSEMBLED = Path("var/models/joyfox-omniflow-9b-basecode")
CODE_FILES = (
    "modeling_minicpmo.py", "utils.py", "processing_minicpmo.py", "configuration_minicpmo.py",
    "modeling_navit_siglip.py", "tokenization_minicpmo_fast.py",
)
# The model card's own speech example uses this reference voice.
REF_AUDIO = "assets/HT_ref_audio.wav"

TOOL_OPEN, TOOL_CLOSE = "<tool_call>", "</tool_call>"
SYSTEM_HEAD, SYSTEM_TAIL = "<|im_start|>system\n", "<|im_end|>\n"
TRUNCATION_MARK = " ...[truncated]"
MAX_TOOL_SPAN_TOKENS = 512


def assemble_model_dir(snapshot: Path = SNAPSHOT, base_code: Path = BASE_CODE, out: Path = ASSEMBLED) -> Path:
    """Release files from ``snapshot`` with the Python files from ``base_code``, as absolute symlinks. Idempotent."""
    snapshot, base_code, out = Path(snapshot), Path(base_code), Path(out)
    for name in CODE_FILES:
        if not (base_code / name).exists():
            raise FileNotFoundError(base_code / name)
    if not (snapshot / "model.safetensors.index.json").exists():
        raise FileNotFoundError(f"OmniFlow snapshot missing: {snapshot}")
    out.mkdir(parents=True, exist_ok=True)
    wanted: dict[str, Path] = {}
    for entry in snapshot.iterdir():
        if entry.name.endswith(".py"):
            continue
        wanted[entry.name] = entry.resolve() if entry.is_symlink() or entry.is_file() else entry
    for name in CODE_FILES:
        wanted[name] = (base_code / name).resolve()
    for name, target in wanted.items():
        link = out / name
        if link.is_symlink() and Path(os.readlink(link)) == target:
            continue
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
    for stale in out.iterdir():
        if stale.name not in wanted and stale.is_symlink():
            stale.unlink()
    return out


def render_tool_prompt(tokenizer: Any, system_prompt: str, tools: list[dict]) -> str:
    """The system turn's content as the release's chat template renders it with ``tools`` (no wrapper tokens)."""
    text = (system_prompt or "").strip()
    if not tools:
        return text
    messages = [{"role": "system", "content": text}] if text else [{"role": "user", "content": ""}]
    rendered = tokenizer.apply_chat_template(messages, tools=tools, tokenize=False, add_generation_prompt=False)
    if not rendered.startswith(SYSTEM_HEAD):
        raise RuntimeError("chat template changed: no system turn at the start")
    body = rendered[len(SYSTEM_HEAD):]
    end = body.find("<|im_end|>")
    if end < 0:
        raise RuntimeError("chat template changed: system turn not closed")
    return body[:end]


def parse_tool_call(text: str) -> tuple[str, dict] | None:
    """``{"name": ..., "arguments": {...}}`` (arguments may be a JSON string). None when it does not parse."""
    try:
        obj = json.loads(text.strip())
    except (TypeError, ValueError):
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str) or not obj["name"]:
        return None
    args = obj.get("arguments", obj.get("parameters", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    return obj["name"], args


class ToolSpanScanner:
    """Splits generated token ids into spoken ids and ``<tool_call>`` spans, across units."""

    def __init__(self, open_id: int, close_id: int, control_ids: set[int], max_span: int = MAX_TOOL_SPAN_TOKENS):
        self.open_id, self.close_id = open_id, close_id
        self.control_ids = set(control_ids)
        self.max_span = max_span
        self.in_span = False
        self.buf: list[int] = []

    def feed(self, ids: list[int]) -> tuple[list[int], list[list[int]], bool]:
        """Returns (spoken ids, closed spans, whether this unit touched a tool span)."""
        spoken: list[int] = []
        spans: list[list[int]] = []
        touched = self.in_span
        for tid in ids:
            if tid == self.open_id:
                if self.in_span and self.buf:
                    LOG.warning("omniflow: nested <tool_call>; dropping %d buffered tokens", len(self.buf))
                self.in_span, self.buf, touched = True, [], True
            elif tid == self.close_id and self.in_span:
                spans.append(self.buf)
                self.in_span, self.buf = False, []
            elif self.in_span:
                if tid not in self.control_ids:
                    self.buf.append(tid)
                    if len(self.buf) > self.max_span:
                        LOG.warning("omniflow: tool span over %d tokens, dropped", self.max_span)
                        spans.append(self.buf)
                        self.in_span, self.buf = False, []
            else:
                spoken.append(tid)
        return spoken, spans, touched

    def reset(self) -> None:
        self.in_span, self.buf = False, []


class OmniflowBackend:
    name = "omniflow"

    def __init__(
        self,
        *,
        model_dir: Path | None = None,
        max_new_speak_tokens_per_chunk: int = 20,
        temperature: float = 0.7,
        top_k: int = 100,
        top_p: float = 0.8,
        window_tokens: int = 8000,
        window_low_tokens: int = 6000,
        max_tool_response_tokens: int = 1024,
        usage_every: int = 10,
        memory_fraction: float = 0.0,
        ref_audio: str = REF_AUDIO,
        device: str = "cuda",
        generate_audio: bool = True,
    ) -> None:
        self.model_dir = Path(model_dir) if model_dir else None
        self.max_new_speak_tokens_per_chunk = max_new_speak_tokens_per_chunk
        self.temperature, self.top_k, self.top_p = temperature, top_k, top_p
        self.window_tokens, self.window_low_tokens = window_tokens, window_low_tokens
        self.max_tool_response_tokens = max_tool_response_tokens
        self.usage_every = usage_every
        self.memory_fraction = memory_fraction
        self.ref_audio_rel = ref_audio
        self.device = device
        self.generate_audio = generate_audio
        self.model = None
        self.duplex = None
        self.tokenizer = None
        self.ref_audio_path: str | None = None
        self.load_seconds: float | None = None
        self.prepare_seconds: float | None = None
        self.system_tokens = 0
        self.scanner: ToolSpanScanner | None = None
        self._lock = threading.Lock()
        self._inbox: dict[str, str] = {}
        self._pending_calls: list[tuple[str, str]] = []
        self._error_responses: list[str] = []
        self._turn_open = False
        self._session = False
        self._steps = 0
        self._usage_in: dict[str, int] = {}
        self._usage_out: dict[str, int] = {}
        self.last_metrics: dict[str, Any] = {}
        self.trace: list[dict] | None = None  # set to a list to record raw ids per unit (probes, tests)

    # weights

    def load(self) -> None:
        if self.model is not None:
            return
        import torch
        from transformers import AutoModel, AutoProcessor

        started = time.perf_counter()
        model_dir = self.model_dir or assemble_model_dir()
        if self.memory_fraction and self.device == "cuda":
            torch.cuda.set_per_process_memory_fraction(float(self.memory_fraction))
        model = AutoModel.from_pretrained(
            str(model_dir), trust_remote_code=True, attn_implementation="sdpa", torch_dtype=torch.bfloat16,
            init_vision=True, init_audio=True, init_tts=True,
        )
        model.eval().to(self.device)
        model.processor = AutoProcessor.from_pretrained(str(model_dir), trust_remote_code=True)
        self.model = model
        if not self.generate_audio:
            # Text-only probes: as_duplex always builds token2wav, which is CUDA-only; no audio is made here.
            model.init_tts = lambda *args, **kwargs: None
        self.duplex = model.as_duplex(
            device=self.device, generate_audio=self.generate_audio,
            max_new_speak_tokens_per_chunk=self.max_new_speak_tokens_per_chunk,
            temperature=self.temperature, top_k=self.top_k, top_p=self.top_p,
            sliding_window_mode="basic",
        )
        self.tokenizer = self.duplex.tokenizer
        self.ref_audio_path = str(Path(model_dir) / self.ref_audio_rel)
        tok = self.tokenizer
        open_id, close_id = tok.convert_tokens_to_ids(TOOL_OPEN), tok.convert_tokens_to_ids(TOOL_CLOSE)
        d = self.duplex
        control = {
            d.listen_token_id, d.speak_token_id, d.tts_bos_token_id, d.tts_eos_token_id, d.chunk_eos_token_id,
            d.chunk_tts_eos_token_id, d.turn_eos_token_id, tok.convert_tokens_to_ids("</unit>"),
        }
        self.scanner = ToolSpanScanner(open_id, close_id, control)
        self.load_seconds = time.perf_counter() - started

    def unload(self) -> None:
        self.close()
        self.duplex = None
        self.model = None
        _free_cuda()

    # Backend

    def start(self, system_prompt: str, tools: list[dict]) -> None:
        self.load()
        self.close()
        prompt = render_tool_prompt(self.tokenizer, system_prompt, tools)
        ref_audio = self._ref_audio()
        started = time.perf_counter()
        with _chunked_prefix_feed(self.duplex.decoder):
            self.duplex.prepare(prefix_system_prompt=prompt, ref_audio=ref_audio,
                                prompt_wav_path=self.ref_audio_path if self.generate_audio else None)
        self.prepare_seconds = time.perf_counter() - started
        decoder = self.duplex.decoder
        self.system_tokens = decoder.get_cache_length()
        decoder.set_window_config(replace(
            decoder._window_config,
            sliding_window_mode="basic",
            basic_window_high_tokens=self.system_tokens + self.window_tokens,
            basic_window_low_tokens=self.system_tokens + self.window_low_tokens,
        ))
        decoder.set_window_enabled(True)
        self._usage_in = {"TEXT": self.system_tokens}
        self._usage_out = {}
        self._session = True
        LOG.info("omniflow session: %d tools, system prefix %d tokens, prepared in %.1f s",
                 len(tools), self.system_tokens, self.prepare_seconds)

    def step(self, pcm16_16k: bytes, frames_jpeg: list[bytes]) -> list[Event]:
        if not self._session:
            raise RuntimeError("start() must be called before step()")
        if len(pcm16_16k) != STEP_BYTES:
            raise ValueError(f"step needs {STEP_BYTES} bytes, got {len(pcm16_16k)}")
        import numpy as np

        started = time.perf_counter()
        events: list[Event] = []
        response = self._take_tool_response()
        if response is not None:
            ok = self._prefill(text_list=[response])
            if ok:
                events.extend(self._generate())
        audio = np.frombuffer(pcm16_16k, dtype="<i2").astype(np.float32) / 32768.0
        frames = [_decode_jpeg(frames_jpeg[-1])] if frames_jpeg else None
        if self._prefill(audio_waveform=audio, frame_list=frames):
            events.extend(self._generate())
        self._steps += 1
        if self.usage_every and self._steps % self.usage_every == 0:
            events.extend(self._flush_usage())
        self.last_metrics = {"step_s": time.perf_counter() - started, "cache_tokens": self.duplex.decoder.get_cache_length()}
        return events

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        with self._lock:
            self._inbox[call_id] = result

    def inject_backend_text(self, text: str) -> None:
        raise NotImplementedError("OmniFlow calls tools itself; it takes no backend text")

    def close(self) -> None:
        if self._session and self.duplex is not None:
            self.duplex.decoder.reset()
        self._session = False
        with self._lock:
            self._inbox.clear()
        self._pending_calls = []
        self._error_responses = []
        self._turn_open = False
        self._steps = 0
        if self.scanner is not None:
            self.scanner.reset()
        _free_cuda()

    # internals

    def _ref_audio(self):
        import librosa

        audio, _ = librosa.load(self.ref_audio_path, sr=16000, mono=True)
        return audio

    def _prefill(self, **inputs: Any) -> bool:
        before = len(self.duplex.prefill_schema_tokens)
        result = self.duplex.streaming_prefill(max_slice_nums=1, **inputs)
        if not result.get("success"):
            LOG.warning("omniflow prefill skipped: %s", result.get("reason"))
            return False
        for item in self.duplex.prefill_schema_tokens[before:][-1:]:
            for tok in item:
                if isinstance(tok, tuple):
                    kind = "AUDIO" if tok[0] == "audio" else "IMAGE"
                    self._usage_in[kind] = self._usage_in.get(kind, 0) + int(tok[1])
                else:
                    self._usage_in["TEXT"] = self._usage_in.get("TEXT", 0) + 1
        return True

    def _generate(self) -> list[Event]:
        d = self.duplex
        n0 = len(d.total_ids)
        out = d.streaming_generate(
            prompt_wav_path=self.ref_audio_path,
            max_new_speak_tokens_per_chunk=self.max_new_speak_tokens_per_chunk,
            temperature=self.temperature, top_k=self.top_k, top_p=self.top_p,
        )
        new_ids = list(d.total_ids[n0:])
        self._usage_out["TEXT"] = self._usage_out.get("TEXT", 0) + int(out.get("n_tokens") or 0)
        self._usage_out["AUDIO"] = self._usage_out.get("AUDIO", 0) + int(out.get("n_tts_tokens") or 0)
        return self._convert(out, new_ids)

    def _convert(self, out: dict, new_ids: list[int]) -> list[Event]:
        spoken, spans, touched = self.scanner.feed(new_ids)
        if self.trace is not None:
            self.trace.append({"ids": new_ids, "text": out.get("text", ""), "is_listen": out.get("is_listen"),
                               "end_of_turn": out.get("end_of_turn"), "spans": len(spans), "touched": touched})
        events: list[Event] = []
        if out.get("is_listen"):
            events.extend(self._calls_from_spans(spans))
            return events
        self._turn_open = True
        if touched or spans:
            text = self.tokenizer.decode(spoken, skip_special_tokens=True)
        else:
            text = out.get("text") or ""
        if text.strip():
            events.append(TextOut(text))
        wave = out.get("audio_waveform")
        if wave is not None and not touched and not spans:
            pcm = _float_to_pcm16(wave)
            if pcm:
                events.append(AudioOut(pcm))
        elif wave is not None:
            LOG.info("omniflow: audio of a unit with tool tokens withheld")
        events.extend(self._calls_from_spans(spans))
        if out.get("end_of_turn"):
            events.append(TurnEnd())
            self._turn_open = False
            events.extend(self._flush_usage())
        return events

    def _calls_from_spans(self, spans: list[list[int]]) -> list[Event]:
        events: list[Event] = []
        for span in spans:
            raw = self.tokenizer.decode(span, skip_special_tokens=False)
            parsed = parse_tool_call(raw)
            if parsed is None:
                LOG.warning("omniflow: unparsable tool call %r", raw[:200])
                self._error_responses.append(json.dumps({"error": "tool call is not valid JSON with name and arguments"}))
                continue
            name, args = parsed
            call_id = f"omniflow-{uuid.uuid4().hex[:12]}"
            self._pending_calls.append((call_id, name))
            events.append(ToolCall(call_id=call_id, name=name, args=args))
        return events

    def _take_tool_response(self) -> str | None:
        blocks: list[str] = []
        if self._error_responses:
            blocks.extend(self._error_responses)
            self._error_responses = []
        if self._pending_calls:
            with self._lock:
                ready = all(cid in self._inbox for cid, _ in self._pending_calls)
                if ready:
                    blocks.extend(self._fit(self._inbox.pop(cid)) for cid, _ in self._pending_calls)
            if ready:
                self._pending_calls = []
        if not blocks:
            return None
        return "".join(f"\n<tool_response>\n{b}\n</tool_response>" for b in blocks).lstrip("\n")

    def _fit(self, text: str) -> str:
        ids = self.tokenizer.encode(text, add_special_tokens=False)
        if len(ids) <= self.max_tool_response_tokens:
            return text
        LOG.warning("omniflow tool response truncated from %d tokens", len(ids))
        return self.tokenizer.decode(ids[: self.max_tool_response_tokens]) + TRUNCATION_MARK

    def _flush_usage(self) -> list[Event]:
        if not self._usage_in and not self._usage_out:
            return []
        ev = Usage(prompt=dict(self._usage_in), response=dict(self._usage_out), note="local OmniFlow, not billed")
        self._usage_in, self._usage_out = {}, {}
        return [ev]


def _decode_jpeg(data: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as source:
        source.load()
        return source.convert("RGB")


def _float_to_pcm16(wave: Any) -> bytes:
    import numpy as np

    arr = wave.detach().float().cpu().numpy() if hasattr(wave, "detach") else np.asarray(wave, dtype=np.float32)
    arr = np.clip(arr.reshape(-1), -1.0, 32767.0 / 32768.0)
    return (arr * 32768.0).astype("<i2").tobytes()


def _free_cuda() -> None:
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


_OPTS = {
    "model_dir": str, "max_new_speak_tokens_per_chunk": int, "temperature": float, "top_k": int, "top_p": float,
    "window_tokens": int, "window_low_tokens": int, "max_tool_response_tokens": int, "usage_every": int,
    "memory_fraction": float, "ref_audio": str, "device": str,
    "generate_audio": lambda v: str(v).strip().lower() not in ("0", "false", "no", "off"),
}


def make_backend(model_path: str | None = None, load: Any = True, **opts: Any) -> OmniflowBackend:
    """Bridge loader entry (backends.load_backend). Loads the weights before returning.

 model_path: an assembled model directory (default: ``assemble_model_dir``). Options (--backend-opt):
 max_new_speak_tokens_per_chunk, temperature, top_k, top_p (upstream defaults 20, 0.7, 100, 0.8),
 window_tokens / window_low_tokens (basic sliding window above the system prompt, 8000 / 6000),
 max_tool_response_tokens (1024), usage_every (steps between Usage events, 10), memory_fraction
 (torch per-process cap, 0 = none), ref_audio (path inside the model dir), device (cuda), generate_audio
 (true; false is for text-only probes, which may then run on device=cpu).
 """
    unknown = set(opts) - set(_OPTS)
    if unknown:
        raise ValueError(f"unknown omniflow backend options: {sorted(unknown)}")
    kwargs = {k: _OPTS[k](v) for k, v in opts.items()}
    if model_path:
        kwargs["model_dir"] = model_path
    backend = OmniflowBackend(**kwargs)
    if str(load).strip().lower() not in ("0", "false", "no", "off"):
        backend.load()
    return backend
