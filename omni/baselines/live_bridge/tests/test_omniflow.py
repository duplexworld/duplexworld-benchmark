"""OmniFlow backend against a fake MiniCPM-o duplex: tool spans, audio withholding, tool responses, usage, assembly.

No GPU, no model. Run with the other bridge tests (see conftest.py).
"""

from __future__ import annotations

import contextlib
import io
import json
from dataclasses import dataclass, field

import numpy as np
import pytest

from live_bridge.backends import BACKENDS
from live_bridge.backends import omniflow
from live_bridge.backends.base import STEP_BYTES, AudioOut, TextOut, ToolCall, TurnEnd, Usage
from live_bridge.backends.omniflow import (
    OmniflowBackend, ToolSpanScanner, assemble_model_dir, parse_tool_call, render_tool_prompt,
)

SILENCE = b"\x00" * STEP_BYTES

# token ids of the fake vocabulary
SPEAK, LISTEN, CHUNK_EOS, TURN_EOS, TTS_BOS, TTS_EOS, CHUNK_TTS_EOS, UNIT_END = 1, 2, 3, 4, 5, 6, 7, 8
OPEN, CLOSE = 100, 101
SPECIAL = {SPEAK: "<|speak|>", LISTEN: "<|listen|>", CHUNK_EOS: "<|chunk_eos|>", TURN_EOS: "<|turn_eos|>",
           TTS_BOS: "<|tts_bos|>", TTS_EOS: "<|tts_eos|>", CHUNK_TTS_EOS: "<|chunk_tts_eos|>", UNIT_END: "</unit>"}
NAMED = {**SPECIAL, OPEN: "<tool_call>", CLOSE: "</tool_call>"}


class FakeTokenizer:
    """Word tokens get ids from 1000 up; ``<tool_call>`` and the control tokens have fixed ids."""

    def __init__(self) -> None:
        self.words: dict[str, int] = {}
        self.rev: dict[int, str] = {}

    def word(self, w: str) -> int:
        if w not in self.words:
            i = 1000 + len(self.words)
            self.words[w], self.rev[i] = i, w
        return self.words[w]

    def ids(self, text: str) -> list[int]:
        return [self.word(ch) for ch in text]

    def convert_tokens_to_ids(self, tok: str) -> int:
        for i, name in NAMED.items():
            if name == tok:
                return i
        return self.word(tok)

    def decode(self, ids, skip_special_tokens=False) -> str:
        out = []
        for i in ids:
            if i in SPECIAL:
                if not skip_special_tokens:
                    out.append(SPECIAL[i])
            elif i in NAMED:
                out.append(NAMED[i])
            else:
                out.append(self.rev[i])
        return "".join(out)

    def encode(self, text: str, add_special_tokens=False) -> list[int]:
        return self.ids(text)

    def apply_chat_template(self, messages, tools=None, tokenize=False, add_generation_prompt=False, **kw):
        sys = messages[0]["content"] if messages[0]["role"] == "system" else ""
        body = (sys + "\n\n" if sys else "") + "# Tools\n<tools>" + "".join("\n" + json.dumps(t) for t in tools) + "\n</tools>"
        return "<|im_start|>system\n" + body + "<|im_end|>\n<|im_start|>user\nhi<|im_end|>\n"


@dataclass
class FakeDecoder:
    cache_len: int = 0
    window: object = None
    window_enabled: bool = False
    resets: int = 0

    def get_cache_length(self) -> int:
        return self.cache_len

    def set_window_config(self, cfg) -> None:
        self.window = cfg

    def set_window_enabled(self, on: bool) -> None:
        self.window_enabled = on

    @property
    def _window_config(self):
        return self.window

    def reset(self) -> None:
        self.resets += 1


@dataclass
class WindowCfg:
    sliding_window_mode: str = "off"
    basic_window_high_tokens: int = 8000
    basic_window_low_tokens: int = 6000
    context_previous_max_tokens: int = 500
    context_max_units: int = 24


class FakeDuplex:
    """Scripted MiniCPMODuplex: each streaming_generate pops one scripted unit (ids, speak?, end_of_turn?)."""

    listen_token_id, speak_token_id, tts_bos_token_id, tts_eos_token_id = LISTEN, SPEAK, TTS_BOS, TTS_EOS
    chunk_eos_token_id, chunk_tts_eos_token_id, turn_eos_token_id = CHUNK_EOS, CHUNK_TTS_EOS, TURN_EOS

    def __init__(self, tok: FakeTokenizer, units: list[list[int]]) -> None:
        self.tokenizer = tok
        self.units = list(units)
        self.decoder = FakeDecoder(window=WindowCfg())
        self.total_ids: list[int] = []
        self.prefill_schema_tokens: list[list] = []
        self.prefills: list[dict] = []
        self.prepared: dict = {}

    def prepare(self, prefix_system_prompt=None, ref_audio=None, prompt_wav_path=None, **kw):
        self.prepared = {"prompt": prefix_system_prompt, "ref": ref_audio, "wav": prompt_wav_path}
        self.decoder.cache_len = 5000
        self.total_ids = []

    def streaming_prefill(self, audio_waveform=None, frame_list=None, text_list=None, max_slice_nums=1):
        self.prefills.append({"audio": None if audio_waveform is None else len(audio_waveform),
                              "frames": len(frame_list or []), "text": text_list})
        unit = []
        if frame_list:
            unit.append(("img", 64))
        if audio_waveform is not None:
            unit.append(("audio", 25))
        for t in text_list or []:
            unit.extend(self.tokenizer.ids(t))
        self.prefill_schema_tokens.append(unit)
        return {"success": True}

    def streaming_generate(self, **kw):
        ids = self.units.pop(0) if self.units else [LISTEN]
        self.total_ids.extend(ids + [UNIT_END])
        if ids and ids[0] == LISTEN:
            return {"is_listen": True, "text": "", "audio_waveform": np.zeros(24000, np.float32),
                    "end_of_turn": False, "n_tokens": 0, "n_tts_tokens": 0}
        body = [i for i in ids[1:] if i not in (CHUNK_EOS, TURN_EOS)]
        return {"is_listen": False, "text": self.tokenizer.decode(body, skip_special_tokens=True),
                "audio_waveform": np.full(12000, 0.25, np.float32), "end_of_turn": TURN_EOS in ids,
                "n_tokens": len(body), "n_tts_tokens": 26}


def speak(tok: FakeTokenizer, text: str, end: bool = False) -> list[int]:
    return [SPEAK] + tok.ids(text) + ([TURN_EOS] if end else [CHUNK_EOS])


def call_ids(tok: FakeTokenizer, payload: str) -> list[int]:
    return [OPEN] + tok.ids(payload) + [CLOSE]


def make_backend(units_fn, monkeypatch, **kw) -> tuple[OmniflowBackend, FakeDuplex, FakeTokenizer]:
    tok = FakeTokenizer()
    duplex = FakeDuplex(tok, units_fn(tok))
    b = OmniflowBackend(**kw)
    b.model, b.duplex, b.tokenizer, b.ref_audio_path = object(), duplex, tok, "/x/ref.wav"
    b.scanner = ToolSpanScanner(OPEN, CLOSE, set(SPECIAL))
    monkeypatch.setattr(b, "_ref_audio", lambda: np.zeros(16000, np.float32))
    monkeypatch.setattr(omniflow, "_chunked_prefix_feed", lambda decoder: contextlib.nullcontext())
    return b, duplex, tok


def _jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


TOOLS = [{"type": "function", "function": {"name": "focus_window", "description": "Bring a window to the front.",
                                           "parameters": {"type": "object", "properties": {"app": {"type": "string"}}}}}]


# ---------------------------------------------------------------------------------------------- pure helpers

def test_registered():
    assert "omniflow" in BACKENDS


def test_parse_tool_call_forms():
    assert parse_tool_call('{"name": "a", "arguments": {"x": 1}}') == ("a", {"x": 1})
    assert parse_tool_call(' {"name": "a", "arguments": "{\\"x\\": 2}"} ') == ("a", {"x": 2})
    assert parse_tool_call('{"name": "a"}') == ("a", {})
    assert parse_tool_call('{"name": "a", "arguments": ""}') == ("a", {})
    for bad in ('{"arguments": {}}', '{"name": "", "arguments": {}}', "not json", '{"name": "a", "arguments": [1]}',
                '{"name": "a", "arguments": "{bad"}', "[1, 2]"):
        assert parse_tool_call(bad) is None, bad


def test_scanner_spans_across_units_and_control_tokens():
    s = ToolSpanScanner(OPEN, CLOSE, {CHUNK_EOS, UNIT_END})
    spoken, spans, touched = s.feed([1000, OPEN, 1001, CHUNK_EOS, UNIT_END])
    assert spoken == [1000] and spans == [] and touched and s.in_span
    spoken, spans, touched = s.feed([1002, CLOSE, 1003])
    assert spans == [[1001, 1002]] and spoken == [1003] and touched and not s.in_span
    spoken, spans, touched = s.feed([1004])
    assert spoken == [1004] and not touched


def test_scanner_caps_runaway_span():
    s = ToolSpanScanner(OPEN, CLOSE, set(), max_span=3)
    _, spans, _ = s.feed([OPEN, 1, 2, 3, 4, 5])
    assert spans == [[1, 2, 3, 4]] and not s.in_span


def test_render_tool_prompt_strips_wrapper():
    tok = FakeTokenizer()
    text = render_tool_prompt(tok, "Be brief.", TOOLS)
    assert text.startswith("Be brief.\n\n# Tools") and "focus_window" in text
    assert "<|im_start|>" not in text and "<|im_end|>" not in text
    assert render_tool_prompt(tok, "  Plain.  ", []) == "Plain."


def test_assemble_model_dir(tmp_path):
    snap, base, out = tmp_path / "snap", tmp_path / "base", tmp_path / "out"
    (snap / "assets").mkdir(parents=True)
    base.mkdir()
    for name in ("model.safetensors.index.json", "config.json", "model-00001-of-00004.safetensors", "modeling_minicpmo.py", "utils.py"):
        (snap / name).write_text("release " + name)
    for name in omniflow.CODE_FILES:
        (base / name).write_text("base " + name)
    assemble_model_dir(snap, base, out)
    assert (out / "config.json").read_text() == "release config.json"
    assert (out / "modeling_minicpmo.py").read_text() == "base modeling_minicpmo.py"
    assert (out / "utils.py").read_text() == "base utils.py"
    assert (out / "assets").is_dir()
    assemble_model_dir(snap, base, out)  # idempotent
    assert sorted(p.name for p in out.iterdir()) == sorted({"assets", "model.safetensors.index.json", "config.json",
                                                            "model-00001-of-00004.safetensors", *omniflow.CODE_FILES})


def test_assemble_requires_release(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    for name in omniflow.CODE_FILES:
        (base / name).write_text("x")
    with pytest.raises(FileNotFoundError):
        assemble_model_dir(tmp_path / "missing", base, tmp_path / "out")


def test_make_backend_rejects_unknown_option():
    with pytest.raises(ValueError):
        omniflow.make_backend(load=False, nope=1)
    b = omniflow.make_backend(load="false", temperature="0.5", window_tokens="4000")
    assert b.model is None and b.temperature == 0.5 and b.window_tokens == 4000


# ---------------------------------------------------------------------------------------------- the backend

def test_start_window_above_system_prompt(monkeypatch):
    b, d, _ = make_backend(lambda t: [], monkeypatch, window_tokens=3000, window_low_tokens=2000)
    b.start("Be brief.", TOOLS)
    assert "focus_window" in d.prepared["prompt"] and d.prepared["wav"] == "/x/ref.wav"
    cfg = d.decoder.window
    assert cfg.sliding_window_mode == "basic" and d.decoder.window_enabled
    assert (cfg.basic_window_high_tokens, cfg.basic_window_low_tokens) == (8000, 7000)
    assert b.system_tokens == 5000


def test_step_requires_start_and_size(monkeypatch):
    b, _, _ = make_backend(lambda t: [], monkeypatch)
    with pytest.raises(RuntimeError):
        b.step(SILENCE, [])
    b.start("", [])
    with pytest.raises(ValueError):
        b.step(b"\x00" * 10, [])


def test_speech_maps_to_text_audio_and_turn_end(monkeypatch):
    b, d, _ = make_backend(lambda t: [[LISTEN], speak(t, "Hello "), speak(t, "there.", end=True)], monkeypatch, usage_every=0)
    b.start("p", [])
    assert b.step(SILENCE, [_jpeg()]) == []
    ev1 = b.step(SILENCE, [_jpeg()])
    ev2 = b.step(SILENCE, [])
    assert [type(e) for e in ev1] == [TextOut, AudioOut] and ev1[0].text == "Hello "
    assert len(ev1[1].pcm16_24k) == 12000 * 2
    assert [type(e) for e in ev2][:3] == [TextOut, AudioOut, TurnEnd] and isinstance(ev2[-1], Usage)
    assert d.prefills[0]["frames"] == 1 and d.prefills[2]["frames"] == 0 and d.prefills[0]["audio"] == 16000


def test_tool_call_parsed_audio_withheld_text_clean(monkeypatch):
    payload = '{"name": "focus_window", "arguments": {"app": "Audacity"}}'

    def units(t):
        ids = call_ids(t, payload)
        return [[SPEAK] + t.ids("Sure. ") + ids[:10] + [CHUNK_EOS], [SPEAK] + ids[10:] + [CHUNK_EOS], [LISTEN]]

    b, _, _ = make_backend(units, monkeypatch)
    b.start("p", TOOLS)
    ev1 = b.step(SILENCE, [])
    assert [type(e) for e in ev1] == [TextOut] and ev1[0].text == "Sure. "  # audio withheld, no JSON in text
    ev2 = b.step(SILENCE, [])
    calls = [e for e in ev2 if isinstance(e, ToolCall)]
    assert len(calls) == 1 and calls[0].name == "focus_window" and calls[0].args == {"app": "Audacity"}
    assert not any(isinstance(e, AudioOut) for e in ev2)
    assert not any(isinstance(e, TextOut) and "{" in e.text for e in ev1 + ev2)


def test_tool_result_fed_as_text_unit_before_audio(monkeypatch):
    payload = '{"name": "focus_window", "arguments": {}}'
    b, d, _ = make_backend(lambda t: [[SPEAK] + call_ids(t, payload) + [CHUNK_EOS], [LISTEN],
                                      speak(t, "Done.", end=True), [LISTEN]], monkeypatch)
    b.start("p", TOOLS)
    call = next(e for e in b.step(SILENCE, []) if isinstance(e, ToolCall))
    b.step(SILENCE, [])  # no result yet: plain audio unit only
    assert all(p["text"] is None for p in d.prefills)
    b.tool_result(call.call_id, call.name, '{"ok": true}')
    ev = b.step(SILENCE, [])
    text_units = [p for p in d.prefills if p["text"]]
    assert len(text_units) == 1 and text_units[0]["text"] == ['<tool_response>\n{"ok": true}\n</tool_response>']
    assert d.prefills[-2]["text"] and d.prefills[-1]["audio"] == 16000  # text unit first, then the audio unit
    assert any(isinstance(e, TextOut) and e.text == "Done." for e in ev)


def test_two_calls_answered_together(monkeypatch):
    a = '{"name": "focus_window", "arguments": {"app": "A"}}'
    c = '{"name": "focus_window", "arguments": {"app": "B"}}'
    b, d, _ = make_backend(lambda t: [[SPEAK] + call_ids(t, a) + call_ids(t, c) + [CHUNK_EOS]], monkeypatch)
    b.start("p", TOOLS)
    calls = [e for e in b.step(SILENCE, []) if isinstance(e, ToolCall)]
    assert [x.args["app"] for x in calls] == ["A", "B"] and calls[0].call_id != calls[1].call_id
    b.tool_result(calls[1].call_id, "focus_window", "second")
    b.step(SILENCE, [])
    assert not any(p["text"] for p in d.prefills)  # waits for both
    b.tool_result(calls[0].call_id, "focus_window", "first")
    b.step(SILENCE, [])
    sent = [p["text"][0] for p in d.prefills if p["text"]]
    assert sent == ["<tool_response>\nfirst\n</tool_response>\n<tool_response>\nsecond\n</tool_response>"]


def test_invalid_call_gets_error_response(monkeypatch):
    b, d, _ = make_backend(lambda t: [[SPEAK] + call_ids(t, "{oops") + [CHUNK_EOS]], monkeypatch)
    b.start("p", TOOLS)
    ev = b.step(SILENCE, [])
    assert not any(isinstance(e, ToolCall) for e in ev)
    b.step(SILENCE, [])
    sent = [p["text"][0] for p in d.prefills if p["text"]]
    assert len(sent) == 1 and "not valid JSON" in sent[0]


def test_long_tool_result_truncated(monkeypatch):
    payload = '{"name": "focus_window", "arguments": {}}'
    b, d, _ = make_backend(lambda t: [[SPEAK] + call_ids(t, payload) + [CHUNK_EOS]], monkeypatch, max_tool_response_tokens=8)
    b.start("p", TOOLS)
    call = next(e for e in b.step(SILENCE, []) if isinstance(e, ToolCall))
    b.tool_result(call.call_id, call.name, "abcdefghijklmnop")
    b.step(SILENCE, [])
    sent = [p["text"][0] for p in d.prefills if p["text"]][0]
    assert "abcdefgh ...[truncated]" in sent and "ijk" not in sent


def test_usage_counts_by_modality(monkeypatch):
    b, _, _ = make_backend(lambda t: [speak(t, "abc"), [LISTEN]], monkeypatch, usage_every=2)
    b.start("p", [])
    b.step(SILENCE, [_jpeg()])
    ev = b.step(SILENCE, [_jpeg()])
    usage = [e for e in ev if isinstance(e, Usage)]
    assert len(usage) == 1
    u = usage[0]
    assert u.prompt == {"TEXT": 5000, "IMAGE": 128, "AUDIO": 50} and u.response == {"TEXT": 3, "AUDIO": 26}
    assert "not billed" in u.note


def test_close_resets_session_and_pending(monkeypatch):
    payload = '{"name": "focus_window", "arguments": {}}'
    b, d, _ = make_backend(lambda t: [[SPEAK] + call_ids(t, payload)[:5]], monkeypatch)
    b.start("p", TOOLS)
    b.step(SILENCE, [])
    assert b.scanner.in_span
    b.close()
    assert not b.scanner.in_span and b._pending_calls == [] and d.decoder.resets == 1
    with pytest.raises(RuntimeError):
        b.step(SILENCE, [])


def test_inject_backend_text_not_supported(monkeypatch):
    b, _, _ = make_backend(lambda t: [], monkeypatch)
    with pytest.raises(NotImplementedError):
        b.inject_backend_text("x")


def test_pcm_conversion_clips():
    pcm = omniflow._float_to_pcm16(np.array([1.5, -1.5, 0.0, 0.5], np.float32))
    vals = np.frombuffer(pcm, "<i2").tolist()
    assert vals == [32767, -32768, 0, 16384]
