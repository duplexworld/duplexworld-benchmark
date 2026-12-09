"""Turn detection for the turn-based cascades (qwen3omni): Silero VAD, and Silero plus Smart Turn v3.

Plain version: the energy detector in qwen3omni.py decides "the user has finished" from loudness and 0.8 s of quiet.
These detectors replace loudness with a speech model (Silero VAD), and ``smart_turn`` adds a small audio model that
listens to how the sentence ended (falling pitch, a finished phrase) and says "done" or "not done yet", the approach
EVA-Bench and Pipecat use. Same interface as ``TurnDetector``: ``feed(pcm16_16k)`` returns ``VadSignal`` start / end /
noise, plus ``in_speech``, ``audio_t``, ``eot_frames`` and ``reset``.

Settings and where they come from (versions pinned in live_bridge/README.md, "Turn detection"):

- Silero VAD v6 (silero-vad 6.2.3, MIT), ONNX on CPU through onnxruntime, run as Pipecat 1.15.0 runs it
 (``pipecat/audio/vad/silero.py``): 512-sample windows at 16 kHz with the previous 64 samples prepended, state
 [2,1,128], reset every 2 s of audio while quiet and the last 5 windows all scored below 0.1.
- Pipecat's VAD state machine (``pipecat/audio/vad/vad_analyzer.py``): a window is speech when confidence >= 0.7 and
 volume >= 0.6; speaking starts after start_secs 0.2 of speech windows and stops after stop_secs 0.2 of non-speech.
 Pipecat's volume is BS.1770 loudness over 0.4 s mapped from -110..-10 LUFS to 0..1 and smoothed (factor 0.2); here it
 is RMS dBFS over 0.4 s mapped the same way (no K-weighting, no pyloudnorm in the bridge env), so 0.6 is about -50 dBFS.
- ``silero`` end of turn: VAD stop (0.2 s) plus Pipecat's ``SpeechTimeoutUserTurnStopStrategy`` user_speech_timeout 0.6 s
 (``pipecat/turns/user_stop/speech_timeout_user_turn_stop_strategy.py``), so 0.8 s of non-speech.
- ``smart_turn`` end of turn: at each VAD stop, Smart Turn v3.2 (``pipecat-ai/smart-turn-v3`` rev f766f81d,
 smart-turn-v3.2-cpu.onnx, BSD-2) scores the turn's audio (from 0.5 s pre-speech plus start_secs before the onset, the
 last 8 s, zero-padded at the start, Whisper log-mel 80x800 with do_normalize); probability > 0.5 ends the turn, else a
 fallback ends it after stop_secs 3.0 s of silence (``pipecat/audio/turn/smart_turn/base_smart_turn.py`` and
 ``local_smart_turn_v3.py``).
- Ours, not Pipecat's (Pipecat rejects backchannels only with transcripts or Krisp): while the agent is speaking or
 generating (``agent_busy``), speech must last ``min_barge_s`` 0.5 s before it counts as a barge-in ("start"), and a
 segment shorter than that is dropped as a backchannel ("noise"), never a turn. With the agent silent, a segment of at
 least start_secs is a turn, so a short "yes" to a question still counts.
"""

from __future__ import annotations

import collections
from pathlib import Path
from typing import Any, Optional

import numpy as np

MODELS_DIR = Path("var/models/turn_models")
SILERO_ONNX = MODELS_DIR / "silero_vad_v6.2.3.onnx"  # sha256 1a153a22...88e3, silero-vad 6.2.3 silero_vad/data/silero_vad.onnx
SMART_TURN_ONNX = MODELS_DIR / "smart-turn-v3.2-cpu.onnx"  # sha256 2bb02631...7e4f, pipecat-ai/smart-turn-v3 rev f766f81d
SR = 16000
WIN = 512
CTX = 64
WIN_S = WIN / SR  # 0.032 s


def _ort_session(path: Path) -> Any:
    import onnxruntime as ort

    o = ort.SessionOptions()
    o.inter_op_num_threads, o.intra_op_num_threads = 1, 1
    o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(str(path), sess_options=o, providers=["CPUExecutionProvider"])


class SileroModel:
    """Silero VAD v6 ONNX, one 512-sample window at a time (as Pipecat's SileroOnnxModel)."""

    def __init__(self, path: Path = SILERO_ONNX, session: Any = None) -> None:
        self.session = session or _ort_session(path)
        self.reset()

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, CTX), dtype=np.float32)

    def __call__(self, win: np.ndarray) -> float:
        x = np.concatenate([self.context, win.reshape(1, WIN).astype(np.float32)], axis=1)
        out, self.state = self.session.run(None, {"input": x, "state": self.state, "sr": np.array(SR, dtype=np.int64)})
        self.context = x[:, -CTX:]
        return float(np.asarray(out).reshape(-1)[0])


class SmartTurnModel:
    """Smart Turn v3.2 (CPU int8 ONNX): P(the turn is complete) for the last 8 s of the user's audio."""

    def __init__(self, path: Path = SMART_TURN_ONNX, session: Any = None, features: Any = None) -> None:
        self.session = session or _ort_session(path)
        if features is None:
            from transformers import WhisperFeatureExtractor  # the same log-mel as Pipecat's numpy copy

            fe = WhisperFeatureExtractor(chunk_length=8)
            features = lambda a: fe(a, sampling_rate=SR, return_tensors="np", padding="max_length", max_length=8 * SR,
                                    truncation=True, do_normalize=True).input_features.astype(np.float32)
        self.features = features

    def __call__(self, audio_f32: np.ndarray) -> float:
        n = 8 * SR
        a = audio_f32[-n:] if len(audio_f32) > n else np.pad(audio_f32, (n - len(audio_f32), 0))
        out = self.session.run(None, {"input_features": self.features(a)})
        return float(np.asarray(out[0]).reshape(-1)[0])


class SileroTurnDetector:
    """``mode`` silero or smart_turn; see the module docstring for every threshold and its source."""

    def __init__(self, mode: str = "silero", *, confidence: float = 0.7, min_volume: float = 0.6, start_secs: float = 0.2,
                 stop_secs: float = 0.2, user_speech_timeout: float = 0.6, smart_threshold: float = 0.5,
                 smart_stop_secs: float = 3.0, pre_speech_s: float = 0.5, max_duration_s: float = 8.0,
                 min_barge_s: float = 0.5, tail_s: float = 0.3, max_turn_s: float = 40.0,
                 vad: Any = None, smart: Any = None) -> None:
        if mode not in ("silero", "smart_turn"):
            raise ValueError("mode must be silero or smart_turn")
        self.mode = mode
        self.confidence, self.min_volume = float(confidence), float(min_volume)
        self.start_n = max(1, round(float(start_secs) / WIN_S))
        self.stop_n = max(1, round(float(stop_secs) / WIN_S))
        self.start_secs, self.stop_secs = float(start_secs), float(stop_secs)
        self.user_speech_timeout = float(user_speech_timeout)
        self.smart_threshold, self.smart_stop_secs = float(smart_threshold), float(smart_stop_secs)
        self.pre_speech_s, self.max_duration_s = float(pre_speech_s), float(max_duration_s)
        self.min_barge_s, self.tail_s, self.max_turn_s = float(min_barge_s), float(tail_s), float(max_turn_s)
        eot = self.stop_secs + self.user_speech_timeout if mode == "silero" else self.stop_secs  # smart_turn: plus the model
        self.eot_frames = round(eot * 1000 / 20)  # read by the backend's metrics as eot_silence_s
        self.vad = vad or SileroModel()
        self.smart = smart if smart is not None else (SmartTurnModel() if mode == "smart_turn" else None)
        self.agent_busy = False  # set by the backend each step: the agent is speaking or generating
        self.smart_log: list[dict] = []
        self.reset()

    def params(self) -> dict:
        p = {"mode": self.mode, "vad": "silero v6 (silero-vad 6.2.3) onnx cpu", "confidence": self.confidence,
             "min_volume": self.min_volume, "volume": "rms dBFS over 0.4 s mapped -110..-10 to 0..1, smoothed 0.2",
             "start_secs": self.start_secs, "stop_secs": self.stop_secs, "min_barge_s": self.min_barge_s,
             "backchannel": f"segments under {self.min_barge_s} s while the agent is busy are dropped",
             "max_turn_s": self.max_turn_s}
        if self.mode == "silero":
            p["user_speech_timeout"] = self.user_speech_timeout
            p["end_of_turn_silence_s"] = round(self.stop_secs + self.user_speech_timeout, 3)
        else:
            p.update({"smart_turn": "pipecat-ai/smart-turn-v3 rev f766f81d smart-turn-v3.2-cpu.onnx",
                      "smart_threshold": self.smart_threshold, "smart_stop_secs": self.smart_stop_secs,
                      "pre_speech_s": self.pre_speech_s, "max_duration_s": self.max_duration_s})
        return p

    def reset(self) -> None:
        self._rem = b""
        self.audio_t = 0.0
        self.in_speech = False  # a user turn is open (from the VAD onset until its end is decided)
        self.vad.reset()
        self._quiet_s = 0.0  # audio since the last model state reset while quiet
        self._low = collections.deque(maxlen=5)
        self._vol_win: collections.deque = collections.deque(maxlen=round(0.4 / WIN_S))
        self._vol = 0.0
        self._speaking = False  # the VAD state (Pipecat SPEAKING)
        self._run = 0  # consecutive windows against the current VAD state
        self._pre: collections.deque = collections.deque(maxlen=round((self.pre_speech_s + self.start_secs) / WIN_S) + 1)
        self._turn: list[np.ndarray] = []  # the open turn's windows (pre-roll included)
        self._turn_speech_s = 0.0
        self._started = False  # "start" emitted for the open turn
        self._sil_s = 0.0  # non-speech since the VAD last stopped
        self._last_speech_t = 0.0
        self._smart_done_for_stop = False

    # one window through the VAD state machine
    def _window(self, w16: np.ndarray) -> bool:
        x = w16.astype(np.float32) / 32768.0
        conf = self.vad(x)
        self._vol_win.append(float(np.mean(x * x)))
        db = 10 * np.log10(np.mean(self._vol_win) + 1e-12)
        self._vol = self._vol + 0.2 * (min(1.0, max(0.0, (db + 110) / 100)) - self._vol)
        voiced = conf >= self.confidence and self._vol >= self.min_volume
        self._low.append(conf)
        if not self._speaking:
            self._quiet_s += WIN_S
            if self._quiet_s >= 2.0 and len(self._low) == 5 and max(self._low) < 0.1:
                self.vad.reset()
                self._quiet_s = 0.0
        else:
            self._quiet_s = 0.0
        if voiced != self._speaking:
            self._run += 1
            if self._run >= (self.start_n if voiced else self.stop_n):
                self._speaking, self._run = voiced, 0
        else:
            self._run = 0
        return voiced

    def feed(self, pcm: bytes) -> list:
        from .qwen3omni import VadSignal

        data = self._rem + pcm
        n = len(data) // (WIN * 2)
        self._rem = data[n * WIN * 2:]
        out: list = []
        for i in range(n):
            w = np.frombuffer(data[i * WIN * 2:(i + 1) * WIN * 2], dtype="<i2")
            self.audio_t += WIN_S
            was = self._speaking
            voiced = self._window(w)
            if not self.in_speech:
                self._pre.append(w)
                if self._speaking and not was:  # VAD onset: a user turn opens (start_secs back)
                    self.in_speech = True
                    self._turn = list(self._pre)
                    self._turn_speech_s = self.start_n * WIN_S
                    self._sil_s, self._smart_done_for_stop = 0.0, False
                    self._started = False
                    self._onset_t = self.audio_t - self.start_n * WIN_S
                    self._last_speech_t = self.audio_t
                    if not self.agent_busy:
                        out.append(VadSignal("start", self._onset_t))
                        self._started = True
                continue
            self._turn.append(w)
            if voiced:
                self._turn_speech_s += WIN_S
            if self._speaking:
                self._sil_s, self._smart_done_for_stop = 0.0, False
                self._last_speech_t = self.audio_t
                if not self._started and self._turn_speech_s >= self.min_barge_s:
                    out.append(VadSignal("start", self._onset_t))  # long enough to be a real barge-in
                    self._started = True
                continue
            self._sil_s = self.audio_t - self._last_speech_t  # non-speech since the VAD stopped (stop_secs after the last speech)
            sig = self._decide()
            too_long = len(self._turn) * WIN_S >= self.max_turn_s
            if sig or too_long:
                out.append(self._close())
        return out

    def _decide(self) -> bool:
        """The VAD has stopped (stop_secs of non-speech) inside an open turn: is the turn over?"""
        if self.mode == "silero":
            return self._sil_s >= self.user_speech_timeout - 1e-9  # Pipecat's timer starts at the VAD stop
        if self._sil_s >= self.smart_stop_secs - 1e-9:
            return True
        if not self._smart_done_for_stop:  # once per VAD stop, as Pipecat's analyzer
            self._smart_done_for_stop = True
            if not self._started:
                return False  # a short sound under the agent's speech: wait for min_barge_s or the fallback
            audio = np.concatenate(self._turn).astype(np.float32) / 32768.0
            p = self.smart(audio)
            self.smart_log.append({"audio_t": round(self.audio_t, 3), "p": round(p, 4), "silence_s": round(self._sil_s, 3)})
            return p > self.smart_threshold
        return False

    def _close(self):
        from .qwen3omni import VadSignal

        sil = self._sil_s + self.stop_secs  # non-speech since the last speech window
        keep = len(self._turn) - max(0, round((sil - self.tail_s) / WIN_S))
        seg = np.concatenate(self._turn[:max(1, keep)]).astype("<i2").tobytes()
        speech_s, end_t, started = self._turn_speech_s, self.audio_t - sil, self._started
        self.in_speech = False
        self._turn, self._turn_speech_s, self._sil_s, self._last_speech_t = [], 0.0, 0.0, 0.0
        self._pre.clear()
        if not started:  # under min_barge_s while the agent was busy: a backchannel, not a turn
            return VadSignal("noise", end_t, b"", speech_s)
        return VadSignal("end", end_t, seg, speech_s)


def make_detector(mode: str, **kw: Any) -> Any:
    """``energy`` (qwen3omni.TurnDetector, the default), ``silero`` or ``smart_turn``. ``livekit`` is refused: the
 LiveKit turn-detector weights may only be used inside the LiveKit Agents framework (LiveKit Model License)."""
    if mode == "livekit":
        raise ValueError("turn=livekit is not available: the LiveKit Model License allows the turn-detector weights only "
                         "inside the LiveKit Agents framework (see live_bridge/README.md, Turn detection)")
    return SileroTurnDetector(mode, **kw)
