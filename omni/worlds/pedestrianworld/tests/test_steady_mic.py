# ported from the original Midtown world tests/test_mic_latency.py : the steady microphone makes up a stall, its TTS is ahead and streamed
"""Offline, nothing billed. the original Midtown world's other tests of that file (the latency VOID rule, the route pick line, the GPU probe)
are not ported: the VOID rule is ``src/call/void_rules.py`` with its own tests, the pick line and the probe are NYC's own."""
from __future__ import annotations

import asyncio
import time

import numpy as np

from pedestrianworld.call.micstream import SteadyMic
from tau2.user.spoken_lines import VoiceTrack


class Wall:
    scale = 1.0

    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.t0

    async def sleep(self, s: float) -> None:
        await asyncio.sleep(max(0.0, s))


class Wire:
    def __init__(self, clock) -> None:
        self.clock, self.sent = clock, []

    async def send_audio(self, pcm: bytes) -> float:
        a = np.frombuffer(pcm, "<i2")
        self.sent.append((self.clock.now(), len(a) / 16000, bool(np.abs(a).max() > 0)))
        return self.clock.now()


def tone(text: str) -> bytes:
    n = int(16000 * (0.3 + 0.05 * len(text)))
    return (3000 * np.sin(np.arange(n) / 16000 * 2 * np.pi * 150)).astype("<i2").tobytes()


def test_a_held_loop_is_made_up_at_once_and_measured():
    async def go():
        clock = Wall()
        wire = Wire(clock)
        mic = SteadyMic(wire, clock, VoiceTrack(), voice_id="offline-tone", synth=tone, pace_with_clock=True, model_id="eleven_v4_turbo")
        mic.start_mic()
        await asyncio.sleep(1.0)
        time.sleep(2.0)                       # (the event loop held, as a sync request waiting on a 2 s picture did)
        await asyncio.sleep(0.5)
        await mic.say("Hey, I'd like to meet my friend at Pemberton Cafe.")
        await asyncio.sleep(1.0)
        rec = mic.record(clock.now())
        await mic.close()
        return clock, wire, rec
    clock, wire, rec = asyncio.run(go())
    assert abs(rec["sent_s"] - rec["span_s"]) <= 0.15, rec          # (nothing skipped: the stall was made up)
    assert 1.8 <= rec["lag_max_s"] <= 2.3 and rec["burst_max_chunks"] >= 18
    ln = rec["lines"][0]
    assert ln["t_wire"] is not None and ln["t_wire_end"] > ln["t_wire"] and ln["t_wire"] - ln["t_queued"] < 0.15
    assert rec["tts_model_id"] == "eleven_v4_turbo"


def test_a_prefetched_line_needs_no_tts_wait_and_a_streamed_line_starts_before_it_ends():
    class Stream:
        def __init__(self) -> None:
            self.text_to_speech = self

        def stream(self, voice_id, *, text, **k):
            pcm = tone(text)
            for i in range(0, len(pcm), 3201):   # (odd sizes, as a network hands them over)
                time.sleep(0.05)
                yield pcm[i:i + 3201]

    async def go():
        clock = Wall()
        wire = Wire(clock)
        slow = lambda text: (time.sleep(0.6), tone(text))[1]  # noqa: E731
        mic = SteadyMic(wire, clock, VoiceTrack(), voice_id="offline-tone", synth=slow, pace_with_clock=True)
        mic.start_mic()
        assert mic.prefetch(["Whichever is quickest, you choose."]) == 1
        await asyncio.sleep(1.0)
        t = clock.now()
        await mic.say("Whichever is quickest, you choose.")
        cached = mic.wire_of("Whichever is quickest, you choose.", t)["t_wire"] - t
        mic._client, mic.stream_tts = Stream(), True     # (the live path, on a stand-in for ElevenLabs' stream)
        t2 = clock.now()
        end = await mic.say("Are we nearly at the pharmacy?")
        w = mic.wire_of("Are we nearly at the pharmacy?", t2)
        await mic.close()
        return cached, w, mic, t2, end
    cached, w, mic, t2, end = asyncio.run(go())
    assert cached < 0.25 and mic.tts_log["Whichever is quickest, you choose."]["cached"]
    log = mic.tts_log["Are we nearly at the pharmacy?"]
    assert log["streamed"] and log["first_byte_s"] < log["total_s"] - 0.3
    assert w["t_wire"] - t2 < 0.3 and abs(end - w["t_wire_end"]) < 0.15
    row = mic.track.user[-1]
    assert len(row["pcm"]) == len(tone("Are we nearly at the pharmacy?")) and row["dur_s"] > 1.0
