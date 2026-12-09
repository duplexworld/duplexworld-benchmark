"""DuplexOmni backend against a fake orchestrator: slicing, frames, reply parsing, System 2, trimming.

No GPU, no network. Run with the other bridge tests (see conftest.py).
"""

from __future__ import annotations

import io
import threading
import wave

import pytest

from live_bridge.backends import BACKENDS
from live_bridge.backends.base import STEP_BYTES, AudioOut, Delegate, TextOut, TurnEnd
from live_bridge.backends.duplexomni import (
    DuplexomniBackend, compose_system_prompt, consolidate, parse_reply, split_phrases,
)

SILENCE = b"\x00" * STEP_BYTES


def _jpeg(w: int = 1280, h: int = 720) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 90, 160)).save(buf, format="JPEG")
    return buf.getvalue()


def _wav(n: int, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x10\x00" * n)
    return buf.getvalue()


class FakeHttp:
    def __init__(self, replies=None, active=None):
        self.replies = list(replies or [])
        self.payloads: list[dict] = []
        self.cleared: list[str] = []
        self.active = active
        self.on_blob = None

    def health(self):
        return {"ok": True, "active_session_id": self.active}

    def clear(self, sid):
        self.cleared.append(sid)
        if sid == self.active:   # a real DELETE ends the active session
            self.active = None

    def chat(self, payload):
        self.payloads.append(payload)
        return self.replies.pop(0) if self.replies else "{}"

    def audio_stream(self, sid, on_blob, stop: threading.Event, ready: threading.Event):
        self.on_blob = on_blob
        ready.set()
        stop.wait()


def _backend(**kw) -> tuple[DuplexomniBackend, FakeHttp]:
    http = kw.pop("http", None) or FakeHttp()
    b = DuplexomniBackend(http=http, seed=0, **kw)
    return b, http


def test_registered():
    assert "duplexomni" in BACKENDS


def test_slices_and_frames():
    b, http = _backend()
    b.start("You help with the computer.", [])
    try:
        for _ in range(5):
            b.step(SILENCE, [_jpeg()])
        # 5 s of audio is 10 whole 480 ms slices (4.8 s), 0.2 s carried over
        assert len(http.payloads) == 10
        last = http.payloads[-1]
        assert last["vllm_xargs"]["conversation_id"] == b.session_id == last["session_id"]
        # the thinker 400s any model field other than its weights path, so none is sent
        assert all("model" not in p for p in http.payloads)
        msgs = last["messages"]
        assert msgs[0]["role"] == "system" and "back-end assistant" in msgs[0]["content"]
        assert [m["role"] for m in msgs[1:]] == ["user", "assistant"] * 9 + ["user"]
        users = [m["content"] for m in msgs if m["role"] == "user"]
        with_frame = [i for i, c in enumerate(users) if any(p["type"] == "image_url" for p in c)]
        assert with_frame == [0, 4, 8]  # every 4th slice, upstream VIDEO_FRAME_INTERVAL
        audio = users[0][1]["input_audio"]
        assert audio["format"] == "wav"
        import base64

        with wave.open(io.BytesIO(base64.b64decode(audio["data"]))) as wf:
            assert wf.getframerate() == 24000 and wf.getnframes() == 24000 * 480 // 1000
        assert users[1][0]["text"] == "{'audio_input': '" and users[1][2]["text"] == "', 'from_s2': ''}"
    finally:
        b.close()


def test_reply_events_and_turn_end():
    replies = ["{}", "{'asr': 'open the file', 'tts': 'Sure,', 'tts_control': '', 'system2_control': ''}"] + ["{}"] * 20
    b, http = _backend(http=FakeHttp(replies))
    b.start("", [])
    try:
        ev = b.step(SILENCE, [])
        assert [type(e) for e in ev] == [TextOut] and ev[0].text == "Sure,"
        http.on_blob(_wav(2400))
        ev = b.step(SILENCE, [])
        assert any(isinstance(e, AudioOut) and len(e.pcm16_24k) == 4800 for e in ev)
        ends = []
        for _ in range(4):
            ends += [e for e in b.step(SILENCE, []) if isinstance(e, TurnEnd)]
        assert len(ends) == 1
    finally:
        b.close()


def test_think_delegates_and_backend_text_returns_via_from_s2():
    replies = ["{'asr': 'How many rows', 'tts': 'Let me check.', 'system2_control': '[THINK]'}"] + ["{}"] * 40
    b, http = _backend(http=FakeHttp(replies))
    b.start("", [])
    try:
        ev = b.step(SILENCE, [])
        dl = [e for e in ev if isinstance(e, Delegate)]
        assert len(dl) == 1 and dl[0].text == "[User]: How many rows\n[Agent]: Let me check."
        b.inject_backend_text("The sheet has 42 rows. The last one is a total.")
        for _ in range(6):
            b.step(SILENCE, [])
        s2 = [p["messages"][-1]["content"][2]["text"] for p in http.payloads]
        sent = [t for t in s2 if "【" in t]
        assert "【The sheet has 42 rows.】" in sent[0] and "【The last one is a total.】" in sent[1]
        assert len(sent) == 2
        i0, i1 = s2.index(sent[0]), s2.index(sent[1])
        assert i1 - i0 >= 2  # 0.5 to 1.0 s between phrases is at least 2 slices after rounding up
    finally:
        b.close()


def test_stop_drops_audio_until_next_speech():
    replies = ["{'tts': 'one'}", "{'tts_control': '[STOP]'}"] + ["{}"] * 4
    b, http = _backend(http=FakeHttp(replies))
    b.start("", [])
    try:
        b.step(SILENCE, [])  # two slices: speech, then STOP
        http.on_blob(_wav(100))
        assert not [e for e in b.step(SILENCE, []) if isinstance(e, AudioOut)]
    finally:
        b.close()


def test_trim_keeps_recent_frames_and_budget():
    b, http = _backend(ctx_budget_tokens=4000, ctx_trim_tokens=2000, keep_frames=1)
    b.start("", [])
    try:
        for _ in range(30):
            b.step(SILENCE, [_jpeg()])
        assert b._ctx_tokens() <= 4000
        last = http.payloads[-1]["messages"]
        frames = sum(1 for m in last if m["role"] == "user" and any(p["type"] == "image_url" for p in m["content"]))
        assert 1 <= frames <= 3
        for m in last:
            if m["role"] == "user":
                assert m["content"][0]["text"] == "{'audio_input': '" and m["content"][-1]["text"].endswith("}")
    finally:
        b.close()


def test_start_clears_stale_session():
    b, http = _backend(http=FakeHttp(active="old"))
    b.start("", [])
    sid = b.session_id
    b.close()
    assert http.cleared == ["old", sid]


def test_helpers():
    assert parse_reply("```json\n{\"tts\": \"hi\"}\n```") == {"tts": "hi"}
    assert parse_reply("{'tts': 'a'}") == {"tts": "a"}
    assert parse_reply("garbage") == {}
    assert consolidate([("User", "a"), ("User", "b"), ("Agent", "c")]) == "[User]: ab\n[Agent]: c"
    long = "word " * 40
    assert all(len(p) <= 62 for p in split_phrases(long))
    assert split_phrases("") == []
    assert compose_system_prompt("x", "upstream").startswith("你是视频通话助手")
    with pytest.raises(ValueError):
        DuplexomniBackend(http=FakeHttp(), prompt="nope")


def test_think_turn_end_starts_system2_after_the_request():
    # think=turn_end starts System 2 once the transcript has 3+ words and then 2 quiet slices
    replies = ["{'asr': 'Please import the'}", "{'asr': 'voiceover file'}", "{}", "{}", "{}", "{'asr': 'okay'}"] + ["{}"] * 10
    b, http = _backend(http=FakeHttp(replies), think="turn_end")
    b.start("", [])
    try:
        evs = []
        for _ in range(4):
            evs += b.step(SILENCE, [])
        dl = [e for e in evs if isinstance(e, Delegate)]
        assert len(dl) == 1 and dl[0].text == "[User]: Please import thevoiceover file"
        assert b.think_starts == [{"slice": 3, "source": "turn_end"}]
    finally:
        b.close()


def test_think_model_mode_never_starts_on_its_own():
    replies = ["{'asr': 'Please import the voiceover file'}"] + ["{}"] * 10
    b, http = _backend(http=FakeHttp(replies))
    b.start("", [])
    try:
        evs = []
        for _ in range(4):
            evs += b.step(SILENCE, [])
        assert not [e for e in evs if isinstance(e, Delegate)] and b.think_starts == []
    finally:
        b.close()


def test_temperature_default_and_option():
    # default: simulate_video_v8.py's 0.01, no top_p (upstream never sends one)
    b, http = _backend()
    b.start("x", [])
    try:
        b.step(SILENCE, [])
        assert http.payloads[-1]["temperature"] == 0.01 and "top_p" not in http.payloads[-1]
    finally:
        b.close()
    # omni_realtime_server.py's live-path 0.8, and an explicit top_p
    b, http = _backend(temperature=0.8, top_p=0.95)
    b.start("x", [])
    try:
        b.step(SILENCE, [])
        assert http.payloads[-1]["temperature"] == 0.8 and http.payloads[-1]["top_p"] == 0.95
    finally:
        b.close()


# session hand-over between calls (a 409 at connect must not leave the call silent)

class StuckHttp(FakeHttp):
    """An orchestrator whose DELETE does not finish: the old session stays active for ``polls`` health checks."""

    def __init__(self, polls):
        super().__init__(active="old")
        self.polls = polls

    def clear(self, sid):
        self.cleared.append(sid)

    def health(self):
        if self.active and self.polls <= 0:
            self.active = None
        self.polls -= 1
        return {"ok": True, "active_session_id": self.active}


def test_start_refuses_while_previous_session_is_draining():
    b, http = _backend(http=StuckHttp(polls=10**6), free_wait_s=0.0)
    with pytest.raises(RuntimeError, match="still serving old"):
        b.start("", [])


def test_start_waits_for_the_previous_session_to_end(monkeypatch):
    import live_bridge.backends.duplexomni as d

    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    b, http = _backend(http=StuckHttp(polls=3), free_wait_s=30.0)
    b.start("", [])
    try:
        assert http.active is None and b.session_id
    finally:
        b.close()


class DeadStreamHttp(FakeHttp):
    def audio_stream(self, sid, on_blob, stop, ready):
        self.stream_error, self.stream_connected = "InvalidStatus: server rejected WebSocket connection: HTTP 409", False
        ready.set()


def test_start_refuses_a_call_without_talker_audio():
    b, http = _backend(http=DeadStreamHttp())
    with pytest.raises(RuntimeError, match="talker audio stream did not open"):
        b.start("", [])


def test_http_audio_stream_retries_409(monkeypatch):
    """SVV:684-728: a 409 at connect clears the active session and retries (3 attempts)."""
    import websockets.sync.client as wsc
    from websockets.exceptions import InvalidStatus
    from types import SimpleNamespace

    import live_bridge.backends.duplexomni as d

    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    attempts = []
    stop, ready = threading.Event(), threading.Event()

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def recv(self, timeout=None):
            stop.set()
            raise TimeoutError

    def connect(url, **kw):
        attempts.append(url)
        if len(attempts) == 1:
            raise InvalidStatus(SimpleNamespace(status_code=409))
        return Conn()

    monkeypatch.setattr(wsc, "connect", connect)
    h = d._Http.__new__(d._Http)
    h.ws_base = "ws://127.0.0.1:1"
    cleared = []
    h.health = lambda: {"active_session_id": "old"}
    h.clear = lambda sid: cleared.append(sid)
    h.audio_stream("new", lambda b: None, stop, ready)
    assert len(attempts) == 2 and cleared == ["old"] and h.stream_connected and h.stream_error is None


def test_free_wait_option():
    assert DuplexomniBackend(http=FakeHttp(), free_wait_s=5).free_wait_s == 5.0
