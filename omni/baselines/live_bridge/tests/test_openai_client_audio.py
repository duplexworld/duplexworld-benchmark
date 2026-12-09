"""client_audio (a review): the Azure backend behind GPT Live hears the user's side.

Plain version: GPT Live hears everything, but the model that writes its answers (our Azure backend) used to get only
GPT Live's speech transcript, so a piano never reached it ("I'm not receiving the piano sound"). With client_audio=on
each hand-off carries the user's audio since the last one. Fakes only: no network, no key.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import wave

import numpy as np
import pytest

from .test_openai_client_delegation import delegation_event, msg, rig, script, usage


def tone(seconds: float, hz: float = 392.0, rate: int = 16000, amp: float = 0.35) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    return (amp * 32767 * np.sin(2 * math.pi * hz * t)).astype("<i2").tobytes()


def audio_parts(payload: dict) -> list[dict]:
    return [p for it in payload["input"] if it.get("role") == "user" for p in it.get("content") or []
            if isinstance(p, dict) and p.get("type") == "input_audio"]


def decode(part: dict) -> np.ndarray:
    with wave.open(io.BytesIO(base64.b64decode(part["input_audio"]["data"]))) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)


def test_off_by_default_no_audio_in_request():
    r = rig()
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("ok")]}])

    async def go():
        r.s.feed_audio(tone(2.0), 16000)
        await r.s.handle(delegation_event("d"))
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    assert audio_parts(seen[0]) == []
    assert r.s.counts["audio_in_bytes"] > 0   # GPT Live itself still gets every chunk


def test_handoff_carries_the_piano_at_its_level(tmp_path):
    r = rig(client_audio="on", client_audio_dump=str(tmp_path))
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("Nice, that was G A G E.")]},
                      {"status": "completed", "usage": usage(), "output": [msg("ok")]}])
    clip = tone(3.0)

    async def go():
        r.s.feed_audio(clip, 16000)
        await r.s.handle(delegation_event("d1"))
        await r.s._cd.active.task
        r.s.feed_audio(tone(1.0, hz=440.0), 16000)
        await r.s.handle(delegation_event("d2"))
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    a1 = audio_parts(seen[0])
    assert len(a1) == 1 and a1[0]["input_audio"]["format"] == "wav"
    got = decode(a1[0])
    assert len(got) == 48000 and np.array_equal(got, np.frombuffer(clip, "<i2").astype(np.float32))  # not altered
    caption = [p["text"] for it in seen[0]["input"] for p in it.get("content") or [] if isinstance(p, dict)
               and p.get("type") == "input_text" and "Audio from the user's side" in p.get("text", "")]
    assert caption and "3.0 s" in caption[0]
    # the second hand-off has only the new second, and the first clip left the request window (client_audio_window 1)
    a2 = audio_parts(seen[1])
    assert len(a2) == 1 and len(decode(a2[0])) == 16000
    assert "[earlier audio omitted]" in json.dumps(seen[1]["input"])
    sent = [k for a, k in r.logs if a and a[0] == "openai_client_audio_sent"]
    assert [s["seconds"] for s in sent] == [3.0, 1.0] and -14 < sent[0]["rms_dbfs"] < -10
    assert sorted(p.name for p in tmp_path.iterdir())[0].endswith("_handoff001.wav")


def test_silence_is_not_sent_and_long_clips_keep_the_newest():
    r = rig(client_audio="on", client_audio_max_s=2)
    seen = script(r, [{"status": "completed", "usage": usage(), "output": [msg("a")]},
                      {"status": "completed", "usage": usage(), "output": [msg("b")]}])

    async def go():
        r.s.feed_audio(b"\x00\x00" * 16000, 16000)
        await r.s.handle(delegation_event("d1"))
        await r.s._cd.active.task
        r.s.feed_audio(tone(5.0), 16000)
        await r.s.handle(delegation_event("d2"))
        await r.s._cd.active.task

    asyncio.run(r.run(go()))
    assert audio_parts(seen[0]) == []
    assert len(decode(audio_parts(seen[1])[0])) == 32000   # the newest 2 s


def test_resampled_from_24k():
    r = rig(client_audio="on")
    r.s._cd.feed_audio(tone(1.0, rate=24000), 24000)
    assert len(r.s._cd._ua) == 32000


def test_refused_audio_is_dropped_and_the_call_goes_on():
    r = rig(client_audio="on")
    cd = r.s._cd

    class Resp:
        def __init__(self, code, body):
            self.status_code, self.text, self._b = code, json.dumps(body), body

        def json(self):
            return self._b

    calls = []

    class Http:
        async def post(self, url, params=None, json=None, headers=None):
            calls.append(json)
            if any(p.get("type") == "input_audio" for it in json["input"] if it.get("role") == "user"
                   for p in it.get("content") or [] if isinstance(p, dict)):
                return Resp(400, {"error": {"message": "Audio input is not available.", "type": "invalid_request_error",
                                          "param": "input", "code": None}})   # Azure gpt-6-astra,
            return Resp(200, {"status": "completed", "usage": usage(), "output": [msg("ok")]})

    import os
    os.environ.setdefault(r.backend.client_endpoint_env, "https://example.invalid")
    os.environ.setdefault(r.backend.client_key_env, "k")
    cd.http = Http()

    async def go():
        r.s.feed_audio(tone(1.0), 16000)
        await r.s.handle(delegation_event("d"))
        await cd.active.task

    asyncio.run(r.run(go()))
    assert len(calls) == 2 and audio_parts(calls[1]) == [] and cd._audio_refused
    assert [k for a, k in r.logs if a and a[0] == "openai_client_audio_refused"]
    r.s.feed_audio(tone(1.0), 16000)
    assert not cd._ua    # nothing more is kept for the rest of the session


def test_options_validated():
    from live_bridge.backends.openai_rt import OpenaiBackend
    with pytest.raises(ValueError):
        OpenaiBackend(client_audio="on")            # needs delegation=client
    with pytest.raises(ValueError):
        OpenaiBackend(protocol="live", delegation="client", client_audio="maybe")
    assert OpenaiBackend(protocol="live", delegation="client", client_audio="on").client_audio is True


def test_input_dump_writes_what_live_gets(tmp_path):
    r = rig(input_dump=str(tmp_path))
    r.s.feed_audio(tone(1.0), 16000)
    pcm = (tmp_path / f"{r.s.session_tag}_sent_24k.pcm").read_bytes()
    assert len(pcm) == 48000   # 1 s at 24 kHz, as appended upstream
