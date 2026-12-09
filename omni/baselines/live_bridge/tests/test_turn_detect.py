"""Turn detection modes (backends/turn_detect.py): synthetic audio, no network. A fake VAD scores loud windows as speech
so the state machine is tested exactly; the real Silero and Smart Turn ONNX files are used where present (skipped if not)."""

from __future__ import annotations

import json
import math
import struct

import numpy as np
import pytest

from live_bridge.backends import turn_detect as td

SR = 16000


def tone(sec: float, amp: float = 0.3, f: float = 220.0) -> bytes:
    n = int(SR * sec)
    return struct.pack(f"<{n}h", *(int(amp * 32767 * math.sin(2 * math.pi * f * i / SR)) for i in range(n)))


def sil(sec: float) -> bytes:
    return b"\x00\x00" * int(SR * sec)


def noise(sec: float, amp: float = 0.2, seed: int = 0) -> bytes:
    r = np.random.default_rng(seed).normal(0, amp, int(SR * sec)).clip(-1, 1)
    return (r * 32767).astype("<i2").tobytes()


class FakeVad:
    """Speech when the window is loud and tonal (not white noise): enough to drive the state machine."""

    def reset(self):
        pass

    def __call__(self, x):
        if np.sqrt(np.mean(x * x)) < 0.02:
            return 0.01
        zc = np.mean(np.abs(np.diff(np.sign(x)))) / 2  # zero-crossing rate: a 220 Hz tone is low, white noise is high
        return 0.95 if zc < 0.2 else 0.05


class FakeSmart:
    def __init__(self, p):
        self.p, self.calls = p, 0

    def __call__(self, audio):
        self.calls += 1
        return self.p


def feed_all(d, chunks, busy=False):
    d.agent_busy = busy
    out = []
    for c in chunks:
        for i in range(0, len(c), SR * 2):  # 1 s units, as the bridge sends them
            out += [(s.kind, round(s.audio_t, 2), round(s.speech_s, 2)) for s in d.feed(c[i:i + SR * 2])]
    return out


def det(mode="silero", smart=None, **kw):
    return td.SileroTurnDetector(mode, vad=FakeVad(), smart=smart, **kw)


def test_silero_speech_then_pause_ends_after_08_s():
    d = det()
    sig = feed_all(d, [sil(0.5), tone(1.5), sil(1.5)])
    kinds = [s[0] for s in sig]
    assert kinds == ["start", "end"]
    assert abs(sig[0][1] - 0.5) < 0.2 and abs(sig[1][1] - 2.0) < 0.15  # onset (late by the volume smoothing) and end of speech
    assert d.eot_frames * 20 / 1000 == pytest.approx(0.8)


def test_silero_mid_sentence_pause_is_not_an_end():
    d = det()
    sig = feed_all(d, [tone(1.0), sil(0.5), tone(1.0), sil(1.5)])
    assert [s[0] for s in sig] == ["start", "end"]
    assert sig[1][2] > 1.8  # both halves are one turn


def test_noise_burst_is_not_speech():
    d = det()
    assert feed_all(d, [noise(1.0), sil(1.0)]) == []


def test_backchannel_while_agent_busy_is_dropped_but_counts_when_agent_is_quiet():
    d = det()
    sig = feed_all(d, [tone(0.35), sil(1.5)], busy=True)
    assert [s[0] for s in sig] == ["noise"]  # "mm-hm" under the agent's speech: no barge-in, no turn
    d = det()
    sig = feed_all(d, [tone(0.35), sil(1.5)], busy=False)
    assert [s[0] for s in sig] == ["start", "end"]  # a short "yes" when the agent is waiting is a turn


def test_barge_in_needs_half_a_second_while_agent_busy():
    d = det()
    sig = feed_all(d, [tone(1.2), sil(1.5)], busy=True)
    assert [s[0] for s in sig] == ["start", "end"]
    assert sig[0][1] == pytest.approx(0.0, abs=0.2)  # reported at the onset, emitted once 0.5 s of speech is in


def test_smart_turn_complete_ends_at_the_vad_stop():
    sm = FakeSmart(0.9)
    d = det("smart_turn", smart=sm)
    sig = feed_all(d, [tone(1.5), sil(1.0)])
    assert [s[0] for s in sig] == ["start", "end"] and sm.calls == 1
    assert d.smart_log and d.smart_log[0]["p"] == 0.9


def test_smart_turn_incomplete_waits_for_the_3_s_fallback_or_more_speech():
    sm = FakeSmart(0.1)
    d = det("smart_turn", smart=sm)
    sig = feed_all(d, [tone(1.0), sil(2.0)])
    assert [s[0] for s in sig] == ["start"]  # judged not finished: still open after 2 s of quiet
    sig = feed_all(d, [tone(1.0), sil(1.0)])  # the user goes on: same turn, judged again at the next stop
    assert sig == [] and sm.calls == 2
    sig = feed_all(d, [sil(2.5)])
    assert [s[0] for s in sig] == ["end"]  # 3 s after the VAD stop, whatever the model says


def test_params_and_livekit_refused():
    d = det("smart_turn", smart=FakeSmart(0.9))
    p = d.params()
    assert p["mode"] == "smart_turn" and p["smart_threshold"] == 0.5 and p["smart_stop_secs"] == 3.0 and p["stop_secs"] == 0.2
    assert det().params()["end_of_turn_silence_s"] == 0.8
    with pytest.raises(ValueError, match="LiveKit"):
        td.make_detector("livekit")


# ---------------------------------------------------------------- the real ONNX models (CPU), skipped when absent
REAL = td.SILERO_ONNX.is_file() and td.SMART_TURN_ONNX.is_file()
try:  # Smart Turn's log-mel comes from transformers (the bridge's minicpmo env has it; tau2av does not)
    import onnxruntime  # noqa: F401
    import transformers  # noqa: F401
except ImportError:
    REAL = False
VOICE = "baselines/fish_drama3/voices/synthetic_female_adult.wav"


def _speech_16k() -> bytes:
    import wave

    from live_bridge.backends.qwen3omni import resample_pcm16

    with wave.open(VOICE) as w:
        return resample_pcm16(w.readframes(w.getnframes()), w.getframerate(), SR)


@pytest.mark.skipif(not REAL, reason="turn models not downloaded")
def test_real_silero_speech_and_noise():
    d = td.SileroTurnDetector("silero")
    sig = feed_all(d, [sil(0.5), _speech_16k(), sil(1.5)])
    kinds = [s[0] for s in sig]
    assert kinds[0] == "start" and kinds[-1] == "end" and kinds.count("start") == kinds.count("end")
    d = td.SileroTurnDetector("silero")
    assert feed_all(d, [noise(1.5, amp=0.1), sil(1.0)]) == []  # white noise is not speech


@pytest.mark.skipif(not REAL, reason="turn models not downloaded")
def test_real_smart_turn_scores_a_finished_sentence():
    d = td.SileroTurnDetector("smart_turn")
    sig = feed_all(d, [sil(0.5), _speech_16k(), sil(3.5)])
    assert sig[-1][0] == "end" and d.smart_log and all(0.0 <= r["p"] <= 1.0 for r in d.smart_log)


@pytest.mark.skipif(not REAL, reason="turn models not downloaded")
def test_backend_logs_turn_mode_and_thresholds(tmp_path):
    from live_bridge.backends.qwen3omni import Qwen3OmniBackend

    from .test_qwen3omni import TOOLS, FakeClient

    b = Qwen3OmniBackend(client=FakeClient([]), turn="smart_turn", metrics_path=str(tmp_path / "m.jsonl"))
    b.start("p", TOOLS)
    rec = json.loads((tmp_path / "m.jsonl").read_text().splitlines()[0])
    assert rec["turn"] == "smart_turn" and rec["turn_params"]["smart_threshold"] == 0.5 and rec["stream_play"] is True
    b2 = Qwen3OmniBackend(client=FakeClient([]))
    assert b2.turn_mode == "energy" and b2._turn_params()["eot_silence_s"] == 0.8
