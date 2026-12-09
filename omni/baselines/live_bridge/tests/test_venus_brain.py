"""Venus brain runtime (backends/venus_brain.py) with a fake brain and a fake host: no GPU, no network, no billed call."""

from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace

import pytest
from pathlib import Path

if not Path("baselines/Realtime-Venus").is_dir():  # the upstream repository, cloned by baselines/env_setup/clone_model_repos.sh
    pytest.skip("needs the Realtime-Venus clone (baselines/env_setup/clone_model_repos.sh), run from the package root", allow_module_level=True)

from live_bridge.backends import venus
from live_bridge.backends.base import ToBrain
from live_bridge.backends.venus_brain import (
    CONTEXT_FETCH_TOOL, FAULT_TEXT, FINAL_FORMAT, POLISH_ERROR_EN, VenusBrainRuntime, classify_fault,
)
from live_bridge.brain import BrainReply


def _jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (320, 200), (30, 90, 160)).save(buf, format="JPEG")
    return buf.getvalue()


def _reply(text="", calls=(), output=None):
    out = list(output) if output is not None else []
    if text and output is None:
        out.append({"type": "message", "content": [{"type": "output_text", "text": text}]})
    out += [dict(c, type="function_call") for c in calls]
    return BrainReply(out, text, [o for o in out if o["type"] == "function_call"], 10, 0, 5, 0, 0.0, 0.0, "completed")


FINAL = json.dumps({"outcome": "completed", "full_result": "The sheet total is 42.", "artifacts": [],
                    "assumptions": [], "unresolved": []})


class FakeBrain:
    model = "gpt-6-luna"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    async def create(self, **kw):
        self.calls.append({k: (list(v) if k == "input" else v) for k, v in kw.items()})
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeHost:
    def __init__(self, t0):
        self.t0 = t0
        self.logs: list = []
        self.injected: list[str] = []
        self.tool_calls: list = []

    def log(self, kind, **f):
        self.logs.append((kind, f))

    def inject(self, text):
        self.injected.append(text)

    def recent_frames(self, since_t=None, until_t=None):
        j = _jpeg()
        return [(self.t0 - 4.5 + i, j) for i in range(5) if since_t <= self.t0 - 4.5 + i <= until_t] + \
               [(self.t0 + 3.0, j)]    # a later frame must never be used

    async def call_tool(self, name, args, timeout_s):
        self.tool_calls.append((name, args))
        import base64
        return {"id": "x", "name": name, "response": {"ok": True},
                "parts": [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(_jpeg()).decode()}}]}


TOOLS = [{"type": "function", "function": {"name": "click", "description": "d",
                                           "parameters": {"type": "object", "properties": {}}}}]
POLISH = json.dumps({"speech": "The total is 42. Anything else? Sure. Fourth sentence."})


def _rt(tmp_path, brain, host=None):
    import time
    host = host or FakeHost(time.monotonic())
    return host, VenusBrainRuntime(host=host, brain=brain, system_prompt="You are Sam's assistant.", tools=TOOLS,
                                   workspace_root=tmp_path)


async def _drain(rt, host, want=1, secs=6.0):
    end = asyncio.get_running_loop().time() + secs
    while len(host.injected) < want and asyncio.get_running_loop().time() < end:
        await asyncio.sleep(0.05)


def test_worker_polish_and_release(tmp_path):
    async def go():
        import time
        host = FakeHost(time.monotonic())
        brain = FakeBrain([
            _reply(calls=[{"call_id": "c1", "name": "click", "arguments": '{"x": 1}'},]),
            _reply(calls=[{"call_id": "c2", "name": "context_fetch", "arguments": '{"section": "snapshot"}'}]),
            _reply(FINAL), _reply(POLISH)])
        _, rt = _rt(tmp_path, brain, host)
        rt.start()
        rt.on_backend_event({"kind": "model_text", "t": host.t0 - 2, "text": "Let me check. "})
        rt.on_backend_event({"kind": "delegate_open", "t": host.t0})
        rt.on_backend_event({"kind": "model_text", "t": host.t0 + 1, "text": "after"})
        rt.on_delegate("  add up the sheet  ")
        await _drain(rt, host)
        await rt.close()
        return host, brain, rt

    host, brain, rt = asyncio.run(go())
    assert host.injected == ["The total is 42. Anything else? Sure."]          # three sentences at most
    w = brain.calls[0]
    assert w["instructions"].startswith(venus_instructions_head()) and "Return all user-facing result text in English." in w["instructions"]
    assert "Configured authorized workspace: " in w["instructions"]
    assert w["text_format"] == FINAL_FORMAT and w["tools"][-1] == CONTEXT_FETCH_TOOL and w["tools"][0]["name"] == "click"
    first, second = w["input"]
    assert first["content"][0]["text"].startswith("# AGENTS.md instructions for ") and "You are Sam's assistant." in first["content"][0]["text"]
    parts = second["content"]
    assert parts[0]["text"] == "add up the sheet"
    assert parts[1]["text"].startswith("Current-turn visual evidence: ")
    imgs = [p for p in parts if p["type"] == "input_image"]
    labels = [p["text"] for p in parts if p["type"] == "input_text" and p["text"].startswith("Frame captured_at_ms=")]
    assert len(imgs) == len(labels) == 4 or len(imgs) == len(labels) == 5     # window (T0-5 s, T0], never the later frame
    evidence = json.loads(parts[1]["text"].split(": ", 1)[1])
    assert evidence["status"] == "available" and all(i["captured_at_ms"] <= evidence["cutoff_ms"] for i in evidence["images"])
    snap = json.loads([o for o in brain.calls[2]["input"] if o.get("type") == "function_call_output"][-1]["output"])
    ctx = json.loads(snap["text"])
    assert ctx["language"] == "en" and ctx["played_tts_text"] == "Let me check. "   # text before T0 only
    # a tool image goes back after its result, no screen refresh
    assert brain.calls[1]["input"][-1]["content"][0]["text"] == "Image returned by the tool:"
    assert host.tool_calls == [("click", {"x": 1})]
    polish = brain.calls[3]
    assert polish["instructions"] is None and polish["effort"] == "default" and polish.get("text_format") is None
    assert "只读的规划后端" in polish["input"][0]["content"][0]["text"] and "Return JSON" in polish["input"][0]["content"][0]["text"]
    s = rt.summary()
    assert s["delegations"] == 1 and s["brain_desktop_tool_calls"] == 1 and s["results_delivered"] == 1
    assert s["polish_calls"] == 1 and s["faults"] == [] and s["context_fetches"] == 1


def venus_instructions_head():
    from harness.agents.codex import INSTRUCTIONS
    return INSTRUCTIONS[:80]


def test_second_span_in_turn_rejected_then_reset(tmp_path):
    async def go():
        brain = FakeBrain([_reply(FINAL), _reply(POLISH), _reply(FINAL), _reply(POLISH)])
        host, rt = _rt(tmp_path, brain)
        rt.start()
        rt.on_delegate("first")
        rt.on_delegate("second in the same turn")
        assert rt.stats.delegations == 1 and rt.stats.rejected == 1
        rt.on_backend_event({"kind": "turn_finished", "t": 1.0})
        rt.on_delegate("third in a new turn")
        assert rt.stats.delegations == 2
        await asyncio.sleep(0.3)
        await rt.close()
    asyncio.run(go())


def test_empty_and_overlong_rejected(tmp_path):
    async def go():
        host, rt = _rt(tmp_path, FakeBrain([]))
        rt.start()
        rt.on_delegate("   ")
        rt.on_backend_event({"kind": "turn_finished", "t": 1.0})
        rt.on_delegate("x" * 4001)
        assert rt.stats.delegations == 0 and rt.stats.rejected == 2
        await rt.close()
    asyncio.run(go())


def test_polish_failure_speaks_polish_error(tmp_path):
    async def go():
        brain = FakeBrain([_reply(FINAL), _reply("not json")])
        host, rt = _rt(tmp_path, brain)
        rt.start()
        rt.on_delegate("task")
        await _drain(rt, host)
        await rt.close()
        return host, rt
    host, rt = asyncio.run(go())
    assert host.injected == [POLISH_ERROR_EN] and rt.summary()["polish_failures"] == 1


def test_brain_error_speaks_fault_message(tmp_path):
    async def go():
        brain = FakeBrain([RuntimeError("azure request failed: HTTP 429: slow down")])
        host, rt = _rt(tmp_path, brain)
        rt.start()
        rt.on_delegate("task")
        await _drain(rt, host)
        await rt.close()
        return host, rt
    host, rt = asyncio.run(go())
    assert host.injected == [FAULT_TEXT["RATE_LIMITED"]]
    assert rt.summary()["faults"][0]["code"] == "RATE_LIMITED"


def test_failed_outcome_speaks_unknown_internal(tmp_path):
    bad = json.dumps({"outcome": "failed", "full_result": "no", "artifacts": [], "assumptions": [], "unresolved": []})

    async def go():
        host, rt = _rt(tmp_path, FakeBrain([_reply(bad)]))
        rt.start()
        rt.on_delegate("task")
        await _drain(rt, host)
        await rt.close()
        return host
    assert asyncio.run(go()).injected == [FAULT_TEXT["UNKNOWN_INTERNAL"]]


def test_timeout_fault(tmp_path):
    class Slow(FakeBrain):
        async def create(self, **kw):
            await asyncio.sleep(5)

    async def go():
        host, rt = _rt(tmp_path, Slow([]))
        rt.execution_timeout_s = 0.2
        rt.start()
        rt.on_delegate("task")
        await _drain(rt, host)
        await rt.close()
        return host
    assert asyncio.run(go()).injected == [FAULT_TEXT["TIMEOUT"]]


def test_result_waits_while_user_speaks(tmp_path):
    async def go():
        import time
        host = FakeHost(time.monotonic())
        _, rt = _rt(tmp_path, FakeBrain([_reply(FINAL), _reply(POLISH)]), host)
        rt.start()
        rt.on_delegate("task")
        for _ in range(30):      # user talking for 1.5 s
            rt.on_backend_event({"kind": "user_audio", "t": time.monotonic() + 0.5, "rms": 3000.0})
            await asyncio.sleep(0.05)
            if host.injected:
                break
        early = list(host.injected)
        await _drain(rt, host)
        await rt.close()
        return early, host.injected
    early, final = asyncio.run(go())
    assert early == [] and len(final) == 1


def test_parallel_independent_jobs(tmp_path):
    async def go():
        brain = FakeBrain([_reply(FINAL), _reply(FINAL), _reply(POLISH), _reply(POLISH)])
        host, rt = _rt(tmp_path, brain)
        rt.start()
        rt.on_delegate("a")
        rt.on_backend_event({"kind": "turn_finished", "t": 1.0})
        rt.on_delegate("b")
        await _drain(rt, host, want=2, secs=12)
        await rt.close()
        return host, rt
    host, rt = asyncio.run(go())
    assert rt.summary()["delegations"] == 2 and len(host.injected) == 2


def test_classify_fault_matches_upstream():
    try:
        from harness.jobs.faults import classify_fault as up
    except Exception:    # upstream jobs needs Python 3.11
        pytest.skip("upstream jobs package not importable here")
    from harness.core.errors import BackendError as UBE
    cases = [TimeoutError(), ConnectionError("x"), FileNotFoundError(), PermissionError(), ValueError("v"),
             RuntimeError("boom"), UBE("p", "General outcome: failed"), UBE("p", "x", 429), UBE("p", "x", 503),
             UBE("p", "x", 401), UBE("p", "x", 403)]
    for e in cases:
        mine, theirs = classify_fault(e, "running"), up(e, "running", "en")
        assert (mine.code, mine.message, mine.certainty, mine.retryable) == \
               (theirs.code, theirs.message, theirs.certainty, theirs.retryable), e


def test_asyncio_timeout_is_timeout_on_py310():
    assert classify_fault(asyncio.TimeoutError(), "running").code == "TIMEOUT"


# ---------------------------------------------------------------- the backend side

def test_prompt_and_options():
    assert venus.compose_system_prompt("Be brief.", brain=True) == "Be brief."
    assert venus.compose_system_prompt("", brain=True) == "Streaming Omni Conversation."
    assert venus.DELEGATE_NOTE in venus.compose_system_prompt("Be brief.")
    assert venus.VenusBackend().brain_wanted() is False
    b = venus.VenusBackend(brain="on")
    assert b.brain_wanted() and b.brain_default_effort == "low"
    with pytest.raises(ValueError):
        venus.VenusBackend(brain="maybe")


def _fake_backend(brain):
    b = venus.VenusBackend(brain=brain)
    ids = {t: i + 1 for i, t in enumerate(venus.PROTOCOL_TOKENS)}
    b.special = ids
    b.audio_filtered = True
    b._parser = venus._DelegateTokens(ids)
    names = {v: k for k, v in ids.items()}
    names.update({100: "Hi ", 101: "go"})
    b.tokenizer = SimpleNamespace(decode=lambda xs, skip_special_tokens=False: "".join(names[x] for x in xs))
    off = SimpleNamespace(total_ids=[], delegate_audio_filtered=True)

    def gen(**kw):
        off.total_ids += [100, ids["<delegate>"], 101, ids["</delegate>"], ids["<|turn_eos|>"]]
        return {"is_listen": False, "end_of_turn": True, "audio_waveform": [0.1] * 2400}
    off.streaming_generate = gen
    b.duplex = off
    b._options = {}
    b._arrival = 12.5
    return b


def test_generate_emits_to_brain_only_when_on():
    from live_bridge.backends.base import AudioOut, Delegate, TextOut, TurnEnd
    on = _fake_backend("on")._generate(is_backend=False)
    kinds = [e.payload["kind"] for e in on if isinstance(e, ToBrain)]
    assert kinds == ["delegate_open", "model_text", "model_audio", "turn_finished"]
    assert [type(e) for e in on if not isinstance(e, ToBrain)] == [TextOut, AudioOut, Delegate, TurnEnd]
    off = _fake_backend("off")._generate(is_backend=False)
    assert not any(isinstance(e, ToBrain) for e in off)
