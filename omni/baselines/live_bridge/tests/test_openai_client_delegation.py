"""Client delegation of the ``openai`` backend: GPT Live is the voice, our Azure loop does the work.

Fakes only (no network, no key): a fake Live websocket records what the session sends, and the Azure request is a
scripted coroutine. Covered: the session config, the delegation flow with a tool round trip and a zoom crop, the
hand-back as commentary appends (split under the 500-token limit), usage as TEXT, the image window, a new
delegation superseding a running one, an Azure error, close, and option validation.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from live_bridge.backends.base import ToolCall, Usage
from live_bridge.backends.openai_client_delegation import split_for_append

from .test_openai_frames import Rig, j

TOOLS = [{"type": "function", "function": {"name": "click", "description": "Click a thing.",
                                           "parameters": {"type": "object", "properties": {}}}}]


def rig(**kw) -> Rig:
    opts = dict(protocol="live", delegation="client", frames="on", client_settle_ms=0, client_frame_wait_ms=0)
    opts.update(kw)
    r = Rig(**opts)
    from live_bridge.backends.openai_client_delegation import ClientDelegator
    from live_bridge.backends.openai_rt import flat_tools
    r.s._cd = ClientDelegator(r.s, "SYSTEM PROMPT", TOOLS, flat_tools(TOOLS))
    return r


def usage(i=100, o=10, cached=0):
    return {"input_tokens": i, "output_tokens": o, "input_tokens_details": {"cached_tokens": cached},
            "output_tokens_details": {"reasoning_tokens": 3}}


def call(cid, name="click", args="{}"):
    return {"type": "function_call", "call_id": cid, "name": name, "arguments": args}


def msg(text):
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


def script(r: Rig, replies: list[dict]):
    """Azure fake: pops one reply per request and records the payloads."""
    seen: list[dict] = []

    async def post(payload):
        seen.append(json.loads(json.dumps(payload)))
        rep = replies.pop(0)
        if callable(rep):
            rep = await rep()
        return rep
    r.s._cd.post = post
    return seen


async def until(cond, t=3.0):
    end = asyncio.get_running_loop().time() + t
    while not cond():
        assert asyncio.get_running_loop().time() < end, "timeout"
        await asyncio.sleep(0.01)


def delegation_event(did):
    return {"type": "session.delegation.created", "event_id": "e", "offset_ms": 5,
            "delegation": {"type": "delegation", "id": did, "target": "client"}}


def appends(sent):
    return [e for e in sent if e["type"] == "session.commentary.append"]


def test_config_event_client_delegation():
    r = Rig(protocol="live", delegation="client", ack_delay_ms=800)
    ev = r.s.config_event("PROMPT", [{"type": "function", "name": "click", "description": "", "parameters": {}}])
    sess = ev["session"]
    assert sess["delegation"] == {"type": "client", "acknowledgement_delay_ms": 800}
    assert "tools" not in json.dumps(sess["delegation"]) and sess["model"] == "gpt-live-1"
    assert "<|SpawnThinking|>" in sess["instructions"]
    d = Rig(protocol="live").s.config_event("PROMPT", [])
    assert d["session"]["delegation"]["type"] == "responses"   # default unchanged


def test_options_validated():
    from live_bridge.backends.openai_rt import OpenaiBackend
    with pytest.raises(ValueError):
        OpenaiBackend(delegation="client", protocol="realtime")
    with pytest.raises(ValueError):
        OpenaiBackend(delegation="bogus")
    with pytest.raises(ValueError):
        OpenaiBackend(delegation="client", client_brain="gemini")
    assert OpenaiBackend().delegation == "responses"


def test_flow_tool_round_trip_handback_usage_and_images():
    r = rig()
    seen = script(r, [{"status": "completed", "usage": usage(1000, 50, 200), "output": [call("c1", args='{"x": 1}')]},
                      {"status": "completed", "usage": usage(1200, 40), "output": [msg("I clicked it.")]}])

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "Please click the button.", "start_ms": 0})
        await r.s.handle({"type": "session.output_transcript.delta", "delta": "Sure."})
        r.s.feed_frame(j(1))
        await r.s.handle(delegation_event("dlg_1"))
        await until(lambda: any(isinstance(e, ToolCall) for e in r.emitted))
        tc = [e for e in r.emitted if isinstance(e, ToolCall)][0]
        assert (tc.name, tc.args) == ("click", {"x": 1})
        r.s.feed_frame(j(2))
        r.s.feed_tool_image(j(9))                      # the crop arrives before the JSON result
        r.s.tool_result("c1", "click", '{"ok": true}')
        await r.s._cd.active.task

    sent = asyncio.run(r.run(go()))
    first = json.dumps(seen[0]["input"])
    assert "Please click the button." in first and "Assistant: Sure." in first and "SYSTEM PROMPT" == seen[0]["instructions"]
    assert seen[0]["model"] == "gpt-6-astra" and seen[0]["store"] is False and seen[0]["tools"][0]["name"] == "click"
    second = seen[1]["input"]
    assert any(i.get("type") == "function_call_output" and i["output"] == '{"ok": true}' for i in second)
    last_user = [i for i in second if i.get("role") == "user"][-1]
    assert sum(1 for p in last_user["content"] if p.get("type") == "input_image") == 2   # crop and the newer screen
    assert [e["delegation_id"] for e in appends(sent)] == ["dlg_1"] and appends(sent)[0]["content"] == "I clicked it."
    # no response.item.create ever goes to Live in client mode
    assert not [e for e in sent if e["type"].startswith("response.")]
    us = [e for e in r.emitted if isinstance(e, Usage)]
    assert [(u.prompt, u.response) for u in us] == [({"TEXT": 1000}, {"TEXT": 50}), ({"TEXT": 1200}, {"TEXT": 40})]
    assert "cached 200" in us[0].note
    done = [k for a, k in r.logs if a and a[0] == "openai_client_delegation_done"][0]
    assert done["usage_input"] == 2200 and done["usage_output"] == 90 and done["tool_calls"] == 1 and not done["dropped"]
    assert r.s._cd.total["input"] == 2200


def test_window_keeps_newest_images():
    r = rig(client_frame_window=2)
    for n in range(4):
        r.s._cd.items.append({"role": "user", "content": [{"type": "input_text", "text": f"t{n}"},
                                                          {"type": "input_image", "image_url": f"u{n}", "detail": "low"}]})
    w = r.s._cd.windowed()
    kinds = [[p["type"] for p in i["content"]] for i in w]
    assert kinds == [["input_text", "input_text"], ["input_text", "input_text"], ["input_text", "input_image"],
                     ["input_text", "input_image"]]
    assert "omitted" in w[0]["content"][1]["text"]
    assert r.s._cd.items[0]["content"][1]["type"] == "input_image"   # the held history is untouched


def test_split_for_append_under_limit():
    assert split_for_append("short") == ["short"]
    long = ("This is a sentence. " * 200)
    parts = split_for_append(long)
    assert 1 < len(parts) <= 3 and all(len(p) <= 1400 for p in parts)
    huge = split_for_append("word " * 5000)
    assert len(huge) == 3 and huge[-1].endswith("[cut]") and all(len(p) <= 1400 for p in huge)


def test_long_result_is_split_into_appends():
    r = rig()
    script(r, [{"status": "completed", "usage": usage(), "output": [msg("Sentence here. " * 150)]}])

    async def go():
        await r.s.handle(delegation_event("d"))
        await r.s._cd.active.task

    sent = asyncio.run(r.run(go()))
    ap = appends(sent)
    assert len(ap) >= 2 and all(e["delegation_id"] == "d" and len(e["content"]) <= 1400 for e in ap)
    assert len({e["event_id"] for e in ap}) == len(ap)


def test_new_delegation_supersedes_running_one():
    r = rig()
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [call("a1")]},
                      {"status": "completed", "usage": usage(), "output": [msg("Second request done.")]}])

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "do A"})
        await r.s.handle(delegation_event("d1"))
        await until(lambda: any(isinstance(e, ToolCall) for e in r.emitted))
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "no, do B instead"})
        await r.s.handle(delegation_event("d2"))
        await asyncio.sleep(0.05)
        r.s.tool_result("a1", "click", "{}")          # d1 gets its result, then must stop
        await r.s._cd.active.task

    sent = asyncio.run(r.run(go()))
    assert [e["delegation_id"] for e in appends(sent)] == ["d2"]
    calls = [e for e in r.emitted if isinstance(e, ToolCall)]
    assert [c.call_id for c in calls] == ["a1"]       # d1 asks for no second step once superseded
    out2 = [i for i in seen[1]["input"] if i.get("type") == "function_call_output"]
    assert out2 and out2[0]["call_id"] == "a1"
    # d2 sees the earlier work and the new text
    last = json.dumps(seen[1]["input"])
    assert "do B instead" in last and len(seen) == 2
    assert any(a and a[0] == "openai_client_delegation_superseded" for a, k in r.logs)
    drops = [k for a, k in r.logs if a and a[0] == "openai_client_delegation_done"]
    assert [x["dropped"] for x in drops] == [True, False]


def test_azure_error_is_told_to_the_voice():
    r = rig()

    async def boom(*a):
        raise RuntimeError("HTTP 500 nope")
    r.s._cd.post = boom

    async def go():
        await r.s.handle(delegation_event("d"))
        await r.s._cd.active.task

    sent = asyncio.run(r.run(go()))
    assert "could not finish" in appends(sent)[0]["content"] and "HTTP 500" in appends(sent)[0]["content"]


def test_close_cancels_running_loop_and_pending_tool():
    r = rig()
    script(r, [{"status": "completed", "usage": usage(), "output": [call("z1")]}])

    async def go():
        await r.s.handle(delegation_event("d"))
        await until(lambda: any(isinstance(e, ToolCall) for e in r.emitted))
        await r.s._cd.close()
        assert r.s._cd.active.task.done() and not r.s._cd.waiters.get("z1") or r.s._cd.waiters["z1"].cancelled()

    sent = asyncio.run(r.run(go()))
    assert not appends(sent)


def test_unknown_tool_result_falls_through_and_ignores_frames_to_live():
    r = rig()
    r.s.feed_frame(j(1))
    assert r.s.send_frames("user_turn_end") is False and r.s._cd.latest is not None
    assert r.s._cd.tool_result("nope", "x", "{}") is False


def test_superseded_while_request_in_flight_does_not_run_its_calls():
    r = rig()
    gate = asyncio.Event()

    async def slow():
        await gate.wait()
        return {"status": "completed", "usage": usage(500, 20), "output": [call("late")]}
    seen = script(r, [slow, {"status": "completed", "usage": usage(), "output": [msg("B done.")]}])

    async def go():
        await r.s.handle(delegation_event("d1"))
        await until(lambda: len(seen) == 1)
        await r.s.handle(delegation_event("d2"))
        gate.set()
        await r.s._cd.active.task

    sent = asyncio.run(r.run(go()))
    assert not [e for e in r.emitted if isinstance(e, ToolCall)]          # the stale call was never run
    assert [e["delegation_id"] for e in appends(sent)] == ["d2"]
    assert sum(u.prompt["TEXT"] for u in r.emitted if isinstance(u, Usage)) == 600   # its tokens still counted
    assert any("not executed" in json.dumps(i) for i in seen[1]["input"])


def test_user_turn_end_only_sends_no_screen_after_tool_results():
    """one frame policy for models without video: frame_moments=user_turn_end gives the backend one
 screen per hand-off; after tool results only a tool's own image (zoom crop) goes in, no fresh screen."""
    r = rig(frame_moments="user_turn_end")
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [call("c1")]},
                      {"status": "completed", "usage": usage(), "output": [msg("Done.")]}])

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "Please click it.", "start_ms": 0})
        r.s.feed_frame(j(1))
        await r.s.handle(delegation_event("dlg_1"))
        await until(lambda: any(isinstance(e, ToolCall) for e in r.emitted))
        r.s.feed_frame(j(2))
        r.s.feed_tool_image(j(9))
        r.s.tool_result("c1", "click", '{"ok": true}')
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    first_imgs = sum(1 for i in seen[0]["input"] if i.get("role") == "user"
                     for p in i["content"] if isinstance(p, dict) and p.get("type") == "input_image")
    assert first_imgs == 1                                     # the screen at the hand-off
    second = seen[1]["input"]
    last_user = [i for i in second if i.get("role") == "user"][-1]
    imgs = [p for p in last_user["content"] if p.get("type") == "input_image"]
    texts = [p.get("text", "") for p in last_user["content"] if p.get("type") == "input_text"]
    assert len(imgs) == 1 and not any("Screen after the tool results" in t for t in texts)   # the crop only


def _marked(jpeg: bytes) -> bytes:
    """A JPEG with the key-frame comment segment right after SOI (as a music world marks its key-press frames)."""
    from live_bridge.backends.openai_client_delegation import KEYFRAME_MARK

    seg = b"\xff\xfe" + (len(KEYFRAME_MARK) + 2).to_bytes(2, "big") + KEYFRAME_MARK
    return jpeg[:2] + seg + jpeg[2:]


def _images(payload) -> int:
    return sum(1 for it in payload["input"] for p in (it.get("content") if isinstance(it.get("content"), list) else [])
               if isinstance(p, dict) and p.get("type") == "input_image")


def test_key_frames_opt_in_all_since_last_handoff_capped():
    """marked key frames since the last hand-off all reach Azure, in order, at most
 KEYFRAME_CAP, kept in the window; unmarked frames still give only the newest screen."""
    from live_bridge.backends.openai_client_delegation import KEYFRAME_CAP, is_key_frame

    assert is_key_frame(_marked(j(1))) and not is_key_frame(j(1))
    r = rig()
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("Good.")]}])

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "How was that?", "start_ms": 0})
        for k in range(KEYFRAME_CAP + 4):
            r.s.feed_frame(_marked(j(10 + k)))
        r.s.feed_frame(j(99))                       # the ordinary newest screen
        await r.s.handle(delegation_event("dlg_k"))
        await until(lambda: r.s._cd.active is not None and r.s._cd.active.task is not None)
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    first = json.dumps(seen[0]["input"])
    assert f"one frame per key pressed, in order ({KEYFRAME_CAP})" in first and "Current screen:" in first
    assert _images(seen[0]) == KEYFRAME_CAP + 1      # all key frames kept in the window, plus the newest screen


def test_no_marked_frames_behaves_as_before():
    r = rig()
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("Good.")]}])

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "Hello", "start_ms": 0})
        for k in range(6):
            r.s.feed_frame(j(10 + k))
        await r.s.handle(delegation_event("dlg_n"))
        await until(lambda: r.s._cd.active is not None and r.s._cd.active.task is not None)
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    first = json.dumps(seen[0]["input"])
    assert "key presses" not in first and _images(seen[0]) == 1


# latency: the settle counts from the user's last transcript text
def test_settle_skips_when_user_already_quiet():
    import time as _t
    r = rig(client_settle_ms=400)
    cd = r.s._cd

    async def go():
        cd._seg("user", "Show me the keys.")
        cd._user_last_t = _t.monotonic() - 1.0      # the user's words settled a second ago
        t0 = _t.monotonic()
        await cd._settle()
        return _t.monotonic() - t0

    took = asyncio.run(go())
    assert took < 0.05


def test_settle_waits_for_trailing_user_text():
    import time as _t
    r = rig(client_settle_ms=200)
    cd = r.s._cd

    async def go():
        cd._seg("user", "Show me")
        t0 = _t.monotonic()

        async def more():
            await asyncio.sleep(0.12)
            cd._seg("user", " the keys.")           # trails the hand-off: the settle is extended
            cd._seg("assistant", "Sure, one sec.")  # the assistant's own words never extend it
        task = asyncio.create_task(more())
        await cd._settle()
        await task
        return _t.monotonic() - t0, "".join(s["text"] for s in cd.segments if s["role"] == "user")

    took, text = asyncio.run(go())
    assert 0.30 <= took < 0.45 and text == "Show me the keys."


def test_settle_default_is_250_ms():
    import inspect

    from live_bridge.backends.openai_rt import OpenaiBackend
    assert inspect.signature(OpenaiBackend.__init__).parameters["client_settle_ms"].default == 250


# latency (round 2): after-tool frames, opt-in by their marker
def _after_tool(jpeg: bytes) -> bytes:
    from live_bridge.backends.openai_client_delegation import AFTER_TOOL_MARK

    seg = b"\xff\xfe" + (len(AFTER_TOOL_MARK) + 2).to_bytes(2, "big") + AFTER_TOOL_MARK
    return jpeg[:2] + seg + jpeg[2:]


def test_marked_after_tool_frame_is_the_one_the_backend_gets():
    """Once the harness marks after-tool frames, a plain frame that lands after the result (rendered before the tool
 changed the screen) does not end the wait; the marked one does, and it is the screen the next request carries."""
    import base64

    r = rig(client_frame_wait_ms=2000)
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [call("c1")]},
                      {"status": "completed", "usage": usage(), "output": [msg("Done.")]}])
    stale, fresh = j(2), _after_tool(j(3))

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "Box the G.", "start_ms": 0})
        r.s.feed_frame(_after_tool(j(1)))          # the harness marks its after-tool frames
        await r.s.handle(delegation_event("dlg_m"))
        await until(lambda: any(isinstance(e, ToolCall) for e in r.emitted))
        r.s.tool_result("c1", "click", '{"ok": true}')
        await asyncio.sleep(0.05)
        r.s.feed_frame(stale)                      # in flight before the tool: must not count
        await asyncio.sleep(0.1)
        assert len(seen) == 1                      # still waiting
        r.s.feed_frame(fresh)
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    last_user = [i for i in seen[1]["input"] if i.get("role") == "user"][-1]
    urls = [p["image_url"] for p in last_user["content"] if p.get("type") == "input_image"]
    assert urls and base64.b64encode(r.s._shrink(fresh)).decode() in urls[-1]


def test_unmarked_session_waits_for_any_newer_frame_as_before():
    r = rig(client_frame_wait_ms=2000)
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [call("c1")]},
                      {"status": "completed", "usage": usage(), "output": [msg("Done.")]}])

    async def go():
        await r.s.handle({"type": "session.input_transcript.delta", "delta": "Click it.", "start_ms": 0})
        r.s.feed_frame(j(1))
        await r.s.handle(delegation_event("dlg_u"))
        await until(lambda: any(isinstance(e, ToolCall) for e in r.emitted))
        r.s.tool_result("c1", "click", '{"ok": true}')
        await asyncio.sleep(0.05)
        r.s.feed_frame(j(2))                       # any newer frame ends the wait
        await asyncio.wait_for(r.s._cd.active.task, 1.0)

    asyncio.run(r.run(go()))
    assert len(seen) == 2
