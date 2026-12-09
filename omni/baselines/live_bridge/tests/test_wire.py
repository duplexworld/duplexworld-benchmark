"""The bridge against the harness's real wire client (``GeminiWireProvider`` over ``LiveWireSession``).

Covers the setup handshake, audio in and out, transcripts and turn ends, a front-model tool call with an
interim ack and its final, a delegation through the scripted Luna, the usageMetadata shape and its price in
the harness's own gate, the health endpoint, one session at a time, lag without dropped audio, and that the
key never reaches a log.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from websockets.asyncio.client import connect

from tau2.desktop.testing.wire_fakes import FakeClock
from tau2.domains.calc.config import GeminiLivePricesCfg
from tau2.domains.calc.gates import BudgetGate
from tau2.voice.audio_native.gemini.events import (
    GeminiAudioDeltaEvent,
    GeminiExtendedUsageEvent,
    GeminiFunctionCallDoneEvent,
    GeminiUnknownEvent,
)
from tau2.voice.audio_native.gemini.live_config import BundleSetup
from tau2.voice.audio_native.gemini.wire_provider import GeminiWireProvider

from .conftest import TEST_KEY, Bridge, run_bridge

SETUP = {
    "setup": {
        "model": "models/gander",
        "generationConfig": {"responseModalities": ["AUDIO"], "mediaResolution": "MEDIA_RESOLUTION_HIGH"},
        "systemInstruction": {"parts": [{"text": "You are a test agent."}]},
        "tools": [{"functionDeclarations": [{
            "name": "echo",
            "description": "Echo the text.",
            "parametersJsonSchema": {"type": "object", "properties": {"text": {"type": "STRING"}},
                                     "required": ["text"]},
        }]}],
        "outputAudioTranscription": {},
        "contextWindowCompression": {"triggerTokens": 110000, "slidingWindow": {"targetTokens": 60000}},
        "sessionResumption": {},
    }
}
SILENCE_20MS = b"\x00\x00" * 320


def tiny_jpeg(color=(240, 240, 240)) -> bytes:
    import io

    from PIL import Image

    img = Image.new("RGB", (64, 64), color)
    for x in range(8, 56):
        for y in range(28, 36):
            img.putpixel((x, y), (20, 90, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


JPEG = tiny_jpeg()
PRICES = GeminiLivePricesCfg(audio_in_per_mtok=0.0, image_video_in_per_mtok=0.0, text_in_per_mtok=0.22,
                             audio_out_per_mtok=1.32, text_out_per_mtok=1.32, source="test")


def price(payload: dict) -> float:
    usd, breakdown = BudgetGate.price_gemini(SimpleNamespace(_p=SimpleNamespace(gemini_live=PRICES)), payload)
    assert usd is not None, breakdown
    return usd


class Client:
    def __init__(self, bridge: Bridge, tmp: Path):
        self.events = []
        self.provider = GeminiWireProvider(
            endpoint=bridge.endpoint, api_key=TEST_KEY,
            setup=BundleSetup.from_message(SETUP, tmp / "setup_sent.json"), clock=FakeClock(),
            settings="video", model="gander", on_event=self.events.append,
        )

    @property
    def session(self):
        return self.provider.session

    async def stream(self, seconds: float, *, frame_every_s: float = 1.0, realtime: bool = False,
                     frame: bytes = JPEG) -> None:
        n = int(round(seconds / 0.02))
        per_frame = int(round(frame_every_s / 0.02))
        for i in range(n):
            if i % per_frame == 0:
                await self.session.send_video(frame)
            await self.session.send_audio(SILENCE_20MS)
            if realtime:
                await asyncio.sleep(0.02)

    def texts(self) -> list[str]:
        return [se.payload.get("text") for se in self.events if se.kind == "output_transcript"]

    def kinds(self) -> list:
        return [se.kind for se in self.events]

    async def wait(self, pred, timeout: float = 10.0, feed: bool = True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            v = pred()
            if v:
                return v
            if feed:
                await self.stream(0.2)
            await asyncio.sleep(0.05)
        raise AssertionError(f"timed out; events so far {self.kinds()} texts {self.texts()}")


def test_full_session(bridge: Bridge, tmp_path: Path):
    async def scenario():
        c = Client(bridge, tmp_path)
        res = await c.provider.connect()
        assert res.accepted, res
        assert bridge.health()["session_active"] is True

        # step 0 silent, step 1 speaks one second and ends the turn
        await c.stream(2.0)
        await c.wait(lambda: "turn_complete" in c.kinds())
        audio = [se.event for se in c.events if isinstance(se.event, GeminiAudioDeltaEvent)]
        assert sum(len(a.data) for a in audio) == 48000  # 1.0 s of 24 kHz PCM16
        assert "Hello from the fake backend." in c.texts()
        kinds = c.kinds()
        assert kinds.index("generation_complete") < kinds.index("turn_complete")

        # step 2: a front-model tool call; an interim ack then the final
        fc = await c.wait(lambda: [se for se in c.events if isinstance(se.event, GeminiFunctionCallDoneEvent)])
        ev = fc[0].event
        assert (ev.call_id, ev.name, ev.arguments) == ("fake_call_2", "echo", {"text": "hi"})
        await c.session.send_tool_response("fake_call_2", "echo", {"output": {"status": "queued"}},
                                           will_continue=True, scheduling="SILENT")
        await c.session.send_tool_response("fake_call_2", "echo", {"output": {"status": "completed"}},
                                           will_continue=False, scheduling="WHEN_IDLE")
        await c.wait(lambda: any(t and t.startswith("tool_result: echo") for t in c.texts()))
        results = [t for t in c.texts() if t and t.startswith("tool_result")]
        assert len(results) == 1 and '"completed"' in results[0]  # the ack never reached the backend

        # step 3: a delegation; the scripted Luna calls echo through the harness, then answers
        dl = await c.wait(lambda: [se.event for se in c.events if isinstance(se.event, GeminiFunctionCallDoneEvent)
                                   and se.event.call_id.startswith("dlg_")])
        assert (dl[0].name, dl[0].arguments) == ("echo", {"text": "from luna"})
        await c.session.send_tool_response(dl[0].call_id, "echo", {"output": {"status": "queued"}},
                                           will_continue=True)
        await asyncio.sleep(0.3)
        await c.session.send_tool_response(dl[0].call_id, "echo", {"output": {"status": "completed", "echo": "x"}})
        await c.wait(lambda: any(t and t.startswith("backend: Done") for t in c.texts()))

        usage = [se for se in c.events if isinstance(se.event, GeminiExtendedUsageEvent)]
        assert len(usage) == 2  # one per Luna call
        for se in usage:
            p = dict(se.payload)
            assert p["prompt_token_count"] == 1234 and p["response_token_count"] == 56
            assert p["text_tokens"] == 1234 and "audio_tokens" not in p
            assert p["prompt_tokens_details"] == [{"modality": "TEXT", "token_count": 1234}]
            assert p["response_tokens_details"] == [{"modality": "TEXT", "token_count": 56}]
            assert price(p) == pytest.approx(1234 * 0.22e-6 + 56 * 1.32e-6)
        assert not [se for se in c.events if isinstance(se.event, GeminiUnknownEvent)]
        await c.provider.close()

    asyncio.run(scenario())
    (log,) = bridge.wait_closed(1)
    kinds = [r["kind"] for r in log]
    for k in ("setup", "backend_started", "setup_complete_sent", "step", "tool_call_sent", "tool_response",
              "delegate", "delegate_start", "luna_reply", "usage_sent", "delegate_done", "backend_text_injected",
              "close"):
        assert k in kinds, k
    setup = next(r for r in log if r["kind"] == "setup")
    assert setup["tools_openai"][0]["function"]["parameters"]["properties"]["text"]["type"] == "string"
    close = log[-1]
    assert close["luna_prompt_tokens"] == 2468 and close["luna_completion_tokens"] == 112
    assert close["delegations"]["n"] == 1 and close["delegations"]["tool_calls"] == 1
    steps = [r for r in log if r["kind"] == "step"]
    assert [r["unit"] for r in steps] == list(range(len(steps)))  # contiguous, in order
    for text in (bridge.stdout_path.read_text(), *(p.read_text() for p in bridge.log_dir.glob("*.jsonl"))):
        assert TEST_KEY not in text


def test_health_and_one_session_at_a_time(bridge: Bridge, tmp_path: Path):
    h = bridge.health()
    assert h["ok"] is True and h["backend"] == "fake" and h["session_active"] is False

    async def scenario():
        first = Client(bridge, tmp_path)
        assert (await first.provider.connect()).accepted
        # a second socket waits for the first (busy_wait_s), then is refused with 1013
        async with connect(bridge.endpoint + "?key=x", open_timeout=5) as ws:
            await ws.send(json.dumps(SETUP))
            t0 = time.monotonic()
            with pytest.raises(Exception):
                await asyncio.wait_for(ws.recv(), 15)
            assert ws.close_code == 1013 and time.monotonic() - t0 > 5
        await first.provider.close()
        # after the first closes, a new session is accepted (the RTT gate reconnects like this)
        second = Client(bridge, tmp_path)
        assert (await second.provider.connect()).accepted
        await second.provider.close()

    asyncio.run(scenario())


def test_slow_steps_keep_all_audio(tmp_path: Path):
    with run_bridge(tmp_path, "--backend-opt", "step_delay_s=1.4", "--backend-opt", "tool_at=-1",
                    "--backend-opt", "delegate_at=-1") as b:
        async def scenario():
            c = Client(b, tmp_path)
            assert (await c.provider.connect()).accepted
            await c.stream(4.0)  # four units arrive at once; each step takes 1.4 s
            await asyncio.sleep(6.5)
            await c.provider.close()

        asyncio.run(scenario())
        (log,) = b.wait_closed(1, timeout=20)
    steps = [r for r in log if r["kind"] == "step"]
    assert [r["unit"] for r in steps] == [0, 1, 2, 3]
    assert steps[-1]["lag_s"] > 3.0  # the fourth unit waited for three slow steps
    close = log[-1]
    assert close["units"] == 4 and close["lag_events"] >= 3 and close["max_lag_s"] > 3.0
    assert close["audio_in_s"] == pytest.approx(4.0)
