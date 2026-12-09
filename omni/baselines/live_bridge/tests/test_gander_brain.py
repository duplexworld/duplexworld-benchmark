"""Gander Cerebellum plus back brain: ASR turn cutting, task tools, deliveries, the brain loop. Fakes only, no GPU, no
network, no billed call."""

from __future__ import annotations

import asyncio
import json
import math
import struct
import threading
import time
from types import SimpleNamespace

import pytest
from pathlib import Path

if not Path("baselines/Gander").is_dir():  # the upstream repository, cloned by baselines/env_setup/clone_model_repos.sh
    pytest.skip("needs the Gander clone (baselines/env_setup/clone_model_repos.sh), run from the package root", allow_module_level=True)

from live_bridge.backends import gander
from live_bridge.backends import gander_brain as gb
from live_bridge.backends.base import ToBrain
from live_bridge.brain import BrainReply

FINAL = {"status": "completed", "full_result": "All done.", "artifacts": [], "assumptions": [], "unresolved": [],
         "work_state": {"completed": [], "artifacts": [], "decisions": [], "next_step": None}}


def tone(sec: float, amp: float = 0.2) -> bytes:
    n = int(16000 * sec)
    return b"".join(struct.pack("<h", int(amp * 32767 * math.sin(i * 0.3))) for i in range(n))


def silence(sec: float) -> bytes:
    return b"\x00\x00" * int(16000 * sec)


# ---------------------------------------------------------------------------------------------- segmenter / ASR
def test_segmenter_cuts_one_utterance_after_900ms_silence():
    seg = gb.AsrTurnSegmenter()
    out = seg.feed(silence(2.0)) + seg.feed(tone(1.5)) + seg.feed(silence(1.5))
    assert len(out) == 1
    u = out[0]
    assert 1900 <= u["start_ms"] <= 2100 and u["end_ms"] - u["start_ms"] >= 1500
    assert len(u["pcm"]) % 2 == 0


def test_segmenter_drops_short_blip_and_closes_at_boundary():
    seg = gb.AsrTurnSegmenter()
    assert seg.feed(silence(2.0)) == []
    out = seg.feed(tone(0.15)) + seg.feed(silence(2.0))
    assert out == []                                   # under the 0.32 s voiced minimum
    seg2 = gb.AsrTurnSegmenter()
    seg2.feed(silence(2.0))
    assert seg2.feed(tone(1.0)) == []                  # still speaking
    u = seg2.close_at_boundary()
    assert u is not None and u["end_ms"] > u["start_ms"]
    assert seg2.close_at_boundary() is None


def test_segmenter_rolls_over_at_25_seconds():
    seg = gb.AsrTurnSegmenter()
    seg.feed(silence(1.0))
    out = seg.feed(tone(26.0))
    assert len(out) == 1


def test_asr_pipeline_in_order_and_skips_empty():
    got = []
    done = threading.Event()

    def tr(pcm, start_ms):
        return {0: "first", 1: "", 2: "third"}[start_ms]

    def fin(text, s, e):
        got.append((text, s, e))
        if len(got) == 2:
            done.set()

    p = gb.AsrPipeline(tr, fin)
    for i in range(3):
        p.submit({"pcm": b"\x00\x00", "start_ms": i, "end_ms": i + 1})
    assert done.wait(3)
    p.close()
    assert [g[0] for g in got] == ["first", "third"] and p.turns == 2


# ---------------------------------------------------------------------------------------------- runtime fixtures
class FakeBackend:
    def __init__(self):
        self.control, self.deliveries, self.slates, self.closes = [], [], [], 0

    def rt_control_response(self, p):
        self.control.append(p)

    def rt_delivery(self, p):
        self.deliveries.append(p)

    def rt_slate(self, t):
        self.slates.append(t)

    def rt_close_asr(self):
        self.closes += 1


class Host:
    def __init__(self):
        self.logs, self.calls = [], []

    def log(self, kind, **f):
        self.logs.append((kind, f))

    async def call_tool(self, name, args, timeout_s):
        self.calls.append((name, args))
        return {"id": "x", "name": name, "response": {"ok": True}, "parts": []}

    def recent_frames(self, since_t=None, until_t=None):
        now = time.monotonic()
        return [(now - 1.0, b"\xff\xd8jpeg1"), (now - 0.5, b"\xff\xd8jpeg2")]


class FakeBrain:
    """scripts: list of callables (kw) -> (text, [(name, args)]) or plain (text, calls)."""

    def __init__(self, scripts, delay=0.0):
        self.scripts, self.requests, self.delay = list(scripts), [], delay

    async def create(self, **kw):
        self.requests.append(kw)
        await asyncio.sleep(self.delay)
        s = self.scripts.pop(0)
        text, calls = s(kw) if callable(s) else s
        calls = [{"type": "function_call", "call_id": f"c{len(self.requests)}_{i}", "name": n,
                  "arguments": json.dumps(a)} for i, (n, a) in enumerate(calls)]
        out = list(calls) or [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
        return BrainReply(out, text, calls, 1, 0, 1, 0, 0.0, 0.0)


def make(scripts, tool_names=("click",), delay=0.0):
    be, host, brain = FakeBackend(), Host(), FakeBrain(scripts, delay)
    tools = [{"type": "function", "function": {"name": n, "description": "d", "parameters":
              {"type": "object", "properties": {}}}} for n in tool_names]
    rt = gb.GanderBrainRuntime(host=host, brain=brain, backend=be, system_prompt="SCENARIO RULES", tools=tools)
    rt.start()
    return rt, be, host, brain


async def until(cond, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


def run(coro):
    return asyncio.run(coro)


def final_text(**kw):
    return json.dumps({**FINAL, **kw})


# ---------------------------------------------------------------------------------------------- tests
def test_task_start_runs_brain_and_delivers():
    async def main():
        rt, be, host, brain = make([
            ("", [("click", {"x": 1})]),
            ("", [("share", {"kind": "milestone", "text": "Opened the app."})]),
            (final_text(full_result="Spreadsheet saved."), []),
        ])
        rt._bind_turn("open the spreadsheet", 1000, 2500, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Sheet"}}]})
        await until(lambda: len(be.control) == 1)
        r = be.control[0]
        assert r["status"] == "ok" and r["content"] == "Sheet" and len(r["task_ids"]) == 1 and "reason" not in r
        await until(lambda: any(d["topic"] == "final" for d in be.deliveries))
        topics = [d["topic"] for d in be.deliveries]
        assert topics == ["milestone", "final"]
        m, f = be.deliveries
        assert m == {"type": "worker_delivery", "task_name": "Sheet", "topic": "milestone", "content": "Opened the app."}
        assert f["status"] == "completed" and f["content"] == "Spreadsheet saved." and f["task_name"] == "Sheet"
        assert host.calls == [("click", {"x": 1})]
        first = brain.requests[0]
        assert first["input"][0]["content"][0]["text"].startswith("# AGENTS.md instructions for /workspace")
        assert "SCENARIO RULES" in first["input"][0]["content"][0]["text"]
        msg = first["input"][1]["content"][0]["text"]
        assert msg.startswith("用户请求：\nopen the spreadsheet") and '"contract_revision":1' in msg
        assert '"must_ask":["critical_input.missing","irreversible_ambiguity"]' in msg
        assert "任务发起时可用上下文库存" in msg                    # inventory hint (frames in the ring)
        names = [t["name"] for t in first["tools"]]
        assert names == ["click", "share", "context_fetch", "request_user_input"]
        assert first["text_format"]["name"] == "gander_final" and first["text_format"]["strict"] is True
        assert first["instructions"].startswith("You are Gander's background execution agent.")
        assert "后台执行 Agent" in first["instructions"]
        assert first["extra"] == {"include": ["reasoning.encrypted_content"]}
        assert rt.summary()["tasks_by_final_status"] == {"completed": 1}
        assert "Sheet: running" not in be.slates[-1] and "Sheet: finished" in be.slates[-1]
        await rt.close()
    run(main())


def test_unparseable_final_is_partial_and_error_is_failed():
    async def main():
        rt, be, host, brain = make([("not json at all", [])])
        rt._bind_turn("do it", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "A"}}]})
        await until(lambda: any(d["topic"] == "final" for d in be.deliveries))
        assert be.deliveries[-1]["status"] == "partial" and be.deliveries[-1]["content"] == "not json at all"
        await rt.close()

        class Boom(FakeBrain):
            async def create(self, **kw):
                raise RuntimeError("azure down")
        rt2, be2, *_ = make([])
        rt2.brain = Boom([])
        rt2._bind_turn("do it", 0, 100, 1)
        rt2.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "B"}}]})
        await until(lambda: any(d["topic"] == "final" for d in be2.deliveries))
        assert be2.deliveries[-1]["status"] == "failed" and "azure down" in be2.deliveries[-1]["content"]
        await rt2.close()
    run(main())


def test_call_before_turn_final_is_buffered_then_bound_and_times_out_otherwise():
    async def main():
        rt, be, *_ = make([(final_text(), [])])
        rt.grace_s = 0.3
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Late"}}]})
        assert be.control == [] and be.closes == 1
        rt._bind_turn("hello there", 0, 100, 1)
        await until(lambda: len(be.control) == 1)
        assert be.control[0]["status"] == "ok"
        await rt.close()

        rt2, be2, *_ = make([])
        rt2.grace_s = 0.1
        rt2.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "X"}}]})
        await until(lambda: len(be2.control) == 1)
        assert be2.control[0] == {"status": "invalid_action", "task_ids": [], "reason":
                                  "task tools require a trusted turn.final event within the ASR grace window"}
        assert rt2.summary()["grace_timeouts"] == 1
        await rt2.close()
    run(main())


def test_one_action_per_turn_and_reply_consumes_turn():
    async def main():
        rt, be, *_ = make([(final_text(), []), (final_text(), [])])
        rt.grace_s = 0.1
        rt._bind_turn("start something", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "One"}}]})
        await until(lambda: len(be.control) == 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Two"}}]})
        await until(lambda: len(be.control) == 2)               # consumed turn: buffered, then grace error
        assert be.control[1]["status"] == "invalid_action"
        rt._bind_turn("and another", 200, 300, 2)
        rt.on_backend_event({"type": "frontbrain_turn_end"})    # the model finished speaking: turn consumed
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Three"}}]})
        await until(lambda: len(be.control) == 3)
        assert be.control[2]["status"] == "invalid_action"
        await rt.close()
    run(main())


def test_validation_errors_and_batch():
    async def main():
        rt, be, *_ = make([(final_text(), [])])
        rt._bind_turn("go", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_send", "arguments": {"lane": "sideways"}}]})
        assert be.control[0]["status"] == "invalid_action" and "lane" in be.control[0]["reason"]
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "has:colon"}}]})
        assert be.control[1]["status"] == "invalid_action"
        rt.on_backend_event({"type": "task_tools", "calls": [
            {"name": "task_start", "arguments": {"name": "Batch"}},
            {"name": "task_send", "arguments": {"lane": "main", "task": "nosuch"}}]})
        await until(lambda: len(be.control) == 3)
        b = be.control[2]
        assert b["status"] == "batch" and b["results"][0]["status"] == "ok"
        assert b["results"][1] == {"status": "no_such_task", "task_ids": [], "reason": "no_such_task"}
        await rt.close()
    run(main())


def test_second_task_queues_behind_first_slate_and_cancel():
    async def main():
        rt, be, host, brain = make([("", [("click", {})]), (final_text(), [])], delay=0.2)
        rt._bind_turn("first", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Alpha"}}]})
        await until(lambda: len(be.control) == 1)
        rt._bind_turn("second", 200, 300, 2)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Beta"}}]})
        await until(lambda: len(be.control) == 2)
        assert "Alpha: running" in be.slates[-1] and "Beta: running" in be.slates[-1]
        assert [t.status for t in rt.tasks.values()] == ["running", "queued"]
        rt._bind_turn("stop beta", 400, 500, 3)
        rt.on_backend_event({"type": "task_tools", "calls": [
            {"name": "task_resolve", "arguments": {"action": "cancel", "task": "Beta"}}]})
        await until(lambda: len(be.control) == 3)
        assert be.control[2]["status"] == "ok"
        fin = [d for d in be.deliveries if d["topic"] == "final"]
        assert fin[0]["task_name"] == "Beta" and fin[0]["status"] == "cancelled"
        await until(lambda: any(d["status"] == "completed" for d in be.deliveries if d["topic"] == "final"))
        await rt.close()
    run(main())


def test_task_send_main_replaces_running_task():
    async def main():
        rt, be, host, brain = make([("", [("click", {})]), (final_text(full_result="new"), [])], delay=0.3)
        rt._bind_turn("make a chart", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Chart"}}]})
        await until(lambda: len(be.control) == 1)
        await asyncio.sleep(0.05)
        rt._bind_turn("make it blue", 200, 300, 2)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_send", "arguments": {"lane": "main"}}]})
        await until(lambda: len(be.control) == 2)
        assert be.control[1]["status"] == "ok"
        await until(lambda: any(d["topic"] == "final" for d in be.deliveries))
        last = brain.requests[-1]["input"]
        assert any("最新用户要求：\nmake it blue" in c.get("text", "") for i in last if i.get("role") == "user"
                   for c in i["content"])
        assert len([r for r in brain.requests if r["input"][0]["content"][0]["text"].startswith("# AGENTS")]) == 3  # the interrupted request, the replaced turn, its tool round
        assert be.deliveries[-1]["content"] == "new"
        await rt.close()
    run(main())


def test_request_user_input_becomes_interaction_and_task_send_answers_it():
    async def main():
        qs = {"questions": [{"id": "q1", "header": "Name", "question": "Which sheet?",
                             "options": [{"label": "Budget", "description": "yearly"}, {"label": "Plan", "description": ""}]}]}
        rt, be, host, brain = make([("", [("request_user_input", qs)]), (final_text(), [])])
        rt._bind_turn("update the sheet", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Upd"}}]})
        await until(lambda: any(d["topic"] == "interaction" for d in be.deliveries))
        d = [x for x in be.deliveries if x["topic"] == "interaction"][0]
        assert d["interaction"] == {"kind": "choice", "choices": ["Budget", "Plan"]}
        assert d["content"].startswith("Codex 需要你回答：Which sheet?") and "可选：Budget（yearly）；Plan。" in d["content"]
        rt._bind_turn("the budget one", 200, 300, 2)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_send", "arguments": {"lane": "main"}}]})
        await until(lambda: len(be.control) == 2)
        assert be.control[1]["status"] == "ok"
        await until(lambda: any(x["topic"] == "final" for x in be.deliveries))
        out = [i for i in brain.requests[1]["input"] if i.get("type") == "function_call_output"][0]
        assert json.loads(out["output"]) == {"answers": {"q1": {"answers": ["the budget one"]}}}
        await rt.close()
    run(main())


def test_fork_is_read_only_side_query_with_context_fetch_only():
    async def main():
        rt, be, host, brain = make([("", [("click", {})]), ("It is on step two.", []), (final_text(), [])], delay=0.15)
        rt._bind_turn("long job", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Job"}}]})
        await until(lambda: len(be.control) == 1)
        rt._bind_turn("how is it going", 200, 300, 2)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_send", "arguments": {"lane": "fork"}}]})
        await until(lambda: len(be.control) == 2)
        assert be.control[1] == {"status": "ok", "task_ids": be.control[1]["task_ids"], "reason": "native_fork"}
        await until(lambda: any(d.get("content") == "It is on step two." for d in be.deliveries))
        side = [r for r in brain.requests if r["tools"] and [t["name"] for t in r["tools"]] == ["context_fetch"]]
        assert side and any("只读" in c.get("text", "") for i in side[0]["input"] if i.get("role") == "user" for c in i["content"]) and side[0]["text_format"] is None
        assert side[0]["effort"] == "low" and "read-only" in side[0]["instructions"]
        await rt.close()
    run(main())


def test_context_fetch_returns_turns_frames_and_pages():
    async def main():
        rt, be, host, brain = make([
            ("", [("context_fetch", {"include_media": True, "context_kinds": ["video_frame"]})]),
            ("", [("context_fetch", {"query": "spreadsheet"})]),
            (final_text(), [])])
        rt._record_ctx("user", "audio_transcript", "earlier remark")
        rt._bind_turn("open the spreadsheet", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Ctx"}}]})
        await until(lambda: any(d["topic"] == "final" for d in be.deliveries))
        outs = [i for i in brain.requests[1]["input"] if i.get("type") == "function_call_output"]
        r1 = json.loads(outs[0]["output"])
        assert r1["status"] == "ok" and r1["media_refs"] == 2 and r1["results"][0]["media"][0]["mime_type"] == "image/jpeg"
        imgs = [p for i in brain.requests[1]["input"] if i.get("role") == "user" for p in i["content"]
                if p.get("type") == "input_image"]
        assert len(imgs) == 2
        r2 = json.loads([i for i in brain.requests[2]["input"] if i.get("type") == "function_call_output"][1]["output"])
        assert any("spreadsheet" in x["text"] for x in r2["results"])
        assert rt.summary()["ring_frames_at_task_start"] == [2]
        await rt.close()
    run(main())


def test_task_continuation_after_finish_gets_numbered_name():
    async def main():
        rt, be, host, brain = make([(final_text(), []), (final_text(full_result="again"), [])])
        rt._bind_turn("first", 0, 100, 1)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_start", "arguments": {"name": "Sum"}}]})
        await until(lambda: any(d["topic"] == "final" for d in be.deliveries))
        rt._bind_turn("do it again", 200, 300, 2)
        rt.on_backend_event({"type": "task_tools", "calls": [{"name": "task_send", "arguments": {"lane": "main", "task": "Sum"}}]})
        await until(lambda: len(be.control) == 2)
        await until(lambda: len([d for d in be.deliveries if d["topic"] == "final"]) == 2)
        assert be.deliveries[-1]["task_name"] == "Sum2"        # gateway.py:2818-2826 existing_names includes the old task
        assert len(brain.requests[1]["input"]) > 2             # same lineage input list
        await rt.close()
    run(main())


# ---------------------------------------------------------------------------------------------- the backend
def test_default_backend_is_brain_off_and_options():
    assert gander.GanderBackend().brain == "off" and gander.GanderBackend().brain_wanted() is False
    b = gander.GanderBackend(brain="on")
    assert b.brain_wanted() and b.brain_default_effort == "medium"
    with pytest.raises(ValueError):
        gander.GanderBackend(brain="maybe")


def test_prompt_keeps_task_bullets_only_for_brain_on():
    full = gander.compose_system_prompt("RULES", keep_task_tools=True)
    off = gander.compose_system_prompt("RULES")
    assert all(line in full for line in gander.TASK_TOOL_LINES)
    assert not any(line in off for line in gander.TASK_TOOL_LINES)
    assert full.endswith("# 场景\n\nRULES")


class FakeSession:
    def __init__(self):
        self.fed, self.events, self.slate = [], [], []
        self._tool_response_pending, self._queued_tool_responses = False, []
        self.state = {"drained": True, "turn_ended": True}
        self.runner = SimpleNamespace()

    def set_task_slate(self, s):
        self.slate.append(s)

    def feed_tool_response(self, r):
        self.fed.append(("tool", r))

    def feed_runtime_event(self, e):
        self.fed.append(("event", e))

    def talker_state(self):
        return self.state


def brain_backend():
    b = gander.GanderBackend(brain="on", asr_transcribe=lambda pcm, ms: "")
    b.session = FakeSession()
    b._segmenter = gb.AsrTurnSegmenter()
    b._asr = gb.AsrPipeline(lambda pcm, ms: "", lambda *a: None)
    b._fit_tool_response = lambda r: r
    return b


def unit(**kw):
    d = dict(is_tool_call=False, tool_calls=[], tool_error=None, tool_response_expected=True, raw_tool_text="",
             interrupted=False, is_listen=False, text="", audio_waveform=None, end_of_turn=False)
    d.update(kw)
    return SimpleNamespace(**d)


def test_backend_routes_task_calls_to_brain_not_harness():
    b = brain_backend()
    ev = b._convert(unit(is_tool_call=True, tool_calls=[{"name": "task_start", "arguments": {"name": "A"}}]))
    assert len(ev) == 1 and isinstance(ev[0], ToBrain) and ev[0].payload["calls"][0]["name"] == "task_start"
    assert b._awaiting_control is True
    ev = b._convert(unit(is_tool_call=True, tool_calls=[{"name": "task_start", "arguments": {"name": "A"}},
                                                         {"name": "click", "arguments": {}}]))
    assert ev == [] and b._auto_response["reason"] == "task tools cannot share a unit with external tools"
    b._auto_response = None
    ev = b._convert(unit(is_tool_call=True, tool_calls=[{"name": "task_start", "arguments": {}}] * 5))
    assert ev == [] and "received 5" in b._auto_response["reason"]


def test_backend_reports_frontbrain_text_and_turn_end_and_closes_asr_turn():
    b = brain_backend()
    b._segmenter.feed(silence(2.0))
    b._segmenter.feed(tone(1.0))
    ev = b._convert(unit(text="Sure, ", end_of_turn=True))
    kinds = [e.payload["type"] for e in ev if isinstance(e, ToBrain)]
    assert kinds == ["frontbrain_reply", "frontbrain_turn_end"]
    assert b._segmenter.utt is None                    # the model started speaking: the user's turn was cut


def test_backend_inbox_order_slate_control_then_gated_delivery():
    b = brain_backend()
    s = b.session
    pay = {"type": "worker_delivery", "task_name": "T", "topic": "final", "content": "ok", "status": "completed"}
    b.rt_slate("T: running")
    b.rt_control_response({"status": "ok", "task_ids": ["t"]})
    b.rt_delivery(pay)
    b._awaiting_control = True
    b._apply_runtime_inbox()
    assert s.slate == ["T: running"] and s.fed == [("tool", {"status": "ok", "task_ids": ["t"]})] and b._awaiting_control is False
    import live_bridge.backends.gander_brain as g
    g.ensure_upstream_path()
    from gander_runtime.duplex_bridge import GanderDuplexSession
    orig = GanderDuplexSession._fit_runtime_event
    GanderDuplexSession._fit_runtime_event = staticmethod(lambda self, e: e)
    try:
        s.state = {"drained": False, "turn_ended": True}
        b._apply_runtime_inbox()
        assert len(s.fed) == 1                          # not at a safe pause: held
        s.state = {"drained": True, "turn_ended": True}
        s._tool_response_pending = True
        b._apply_runtime_inbox()
        assert len(s.fed) == 1                          # a tool response is pending: held
        s._tool_response_pending = False
        b._apply_runtime_inbox()
        assert s.fed[-1] == ("event", pay) and b.delivery_stats["fed"] == 1
    finally:
        GanderDuplexSession._fit_runtime_event = orig


def test_gander_asr_script_binds_loopback_only():
    from pathlib import Path
    text = (Path(gb.__file__).parent.parent / "gander_asr.sh").read_text()
    assert "--host 127.0.0.1" in text and "0.0.0.0" not in text
