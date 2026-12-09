"""``barge_in=on`` of the ``openai`` backend's Realtime protocol, offline: a fake server on 127.0.0.1.

The fake sends 2 s of model audio at once (faster than real time, as OpenAI does), then ``speech_started``. With
barge-in on, the backend emits ``Interrupted`` and sends ``conversation.item.truncate`` with the played length
(well under the 2000 ms sent); with it off, or once the audio has finished playing, nothing happens. Also: the
bridge turns ``Interrupted`` into ``serverContent.interrupted``, and the option validation. No network, no cost.
"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from websockets.asyncio.server import serve

from live_bridge.backends.base import AudioOut, Interrupted
from live_bridge.backends.openai_rt import API_RATE, OpenaiBackend
from live_bridge.server import BridgeSession

from .conftest import free_port


class FakeRealtime:
    def __init__(self, audio_s: float, wait_s: float):
        self.audio_s, self.wait_s = audio_s, wait_s
        self.events: list[dict] = []

    async def handler(self, ws) -> None:
        self.events.append(json.loads(await ws.recv()))
        await ws.send(json.dumps({"type": "session.updated", "session": {"model": "gpt-realtime-2.1"}}))
        pcm = b"\x01\x00" * int(API_RATE * 0.1)
        for _ in range(int(self.audio_s / 0.1)):
            await ws.send(json.dumps({"type": "response.output_audio.delta", "response_id": "r1", "item_id": "it1",
                                      "delta": base64.b64encode(pcm).decode("ascii")}))
        await asyncio.sleep(self.wait_s)
        await ws.send(json.dumps({"type": "input_audio_buffer.speech_started", "audio_start_ms": 100}))
        try:
            while True:
                self.events.append(json.loads(await asyncio.wait_for(ws.recv(), 1.0)))
        except Exception:
            pass


def _run(barge_in: str, audio_s: float = 2.0, wait_s: float = 0.3, vad: str = "semantic_vad"):
    port = free_port()
    fake, out, logs = FakeRealtime(audio_s, wait_s), [], []
    b = OpenaiBackend(protocol="realtime", model="gpt-realtime-2.1", url=f"ws://127.0.0.1:{port}", api_key_env="TEST_RT_KEY",
                      frames="on", vad=vad, barge_in=barge_in, connect_timeout_s=5)

    async def main():
        async with serve(fake.handler, "127.0.0.1", port):
            s = b.open_session(log=lambda k, **f: logs.append({"kind": k, **f}))

            async def emit(evs):
                out.extend(evs)

            await s.start("You help.", [], emit)
            await asyncio.sleep(wait_s + 0.8)
            await s.close()

    asyncio.run(main())
    return fake, out, logs


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("TEST_RT_KEY", "sk-test-not-a-key-000000")


def test_barge_in_on_interrupts_and_truncates():
    fake, out, logs = _run("on")
    assert sum(isinstance(e, AudioOut) for e in out) == 20
    assert sum(isinstance(e, Interrupted) for e in out) == 1
    tr = [e for e in fake.events if e.get("type") == "conversation.item.truncate"]
    assert len(tr) == 1 and tr[0]["item_id"] == "it1" and tr[0]["content_index"] == 0
    assert 100 <= tr[0]["audio_end_ms"] < 1500   # about wait_s played of the 2000 ms sent
    bi = [x for x in logs if x["kind"] == "openai_barge_in"]
    assert len(bi) == 1 and bi[0]["unplayed_s"] > 0.4
    assert fake.events[0]["session"]["audio"]["input"]["turn_detection"] == {"type": "semantic_vad", "create_response": False}


def test_barge_in_off_keeps_old_behaviour():
    fake, out, logs = _run("off")
    assert not any(isinstance(e, Interrupted) for e in out)
    assert not any(e.get("type") == "conversation.item.truncate" for e in fake.events)


def test_no_interrupt_after_playback_ended():
    fake, out, logs = _run("on", audio_s=0.3, wait_s=0.6)
    assert not any(isinstance(e, Interrupted) for e in out)
    assert not any(e.get("type") == "conversation.item.truncate" for e in fake.events)


def test_barge_in_validation():
    with pytest.raises(ValueError, match="protocol=realtime"):
        OpenaiBackend(protocol="live", barge_in="on")
    with pytest.raises(ValueError, match="barge_in"):
        OpenaiBackend(protocol="realtime", barge_in="maybe")
    assert OpenaiBackend(protocol="realtime").barge_in is False


def test_bridge_sends_server_content_interrupted():
    sent = []
    s = BridgeSession.__new__(BridgeSession)

    async def _send(obj):
        sent.append(obj)

    s._send = _send
    asyncio.run(BridgeSession._emit(s, [Interrupted()]))
    assert sent == [{"serverContent": {"interrupted": True}}]
