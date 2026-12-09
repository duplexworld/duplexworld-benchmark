# real offline ASR backend for agent words, faster-whisper plus Silero VAD (METRICS 1.6; R-5)
"""Offline ASR of the PLAYED agent audio (``audio/agent_played_24k.wav``), never Gemini's transcript.

* Words: faster-whisper (CTranslate2 Whisper) with word timestamps from its cross-attention alignment,
 greedy temperature 0 for determinism. Word confidence is Whisper's word probability.
* VAD: the Silero model bundled with faster-whisper, with the METRICS 1.6 parameters (enter 0.5, exit 0.35,
 min speech 100 ms, min silence 200 ms).

The audio is resampled once to 16 kHz for both models; times map back to samples of the channel file. The
model is local (no billed service); it is fetched from the Hugging Face hub on first use unless
``local_files_only`` is set. The model id, package versions and compute type form ``backend_id``, which
``deployment.json`` pins (R-5). Every value it feeds stays "provisional" until the ASR number gate of
METRICS 8.3 passes on Gemini's own voice.

Requires the optional dependency ``faster-whisper`` (not a tau2 dependency).
"""

import wave
from pathlib import Path
from typing import Optional, Union

import numpy as np

from tau2.metrics.calc.asr import AGENT_CHANNEL, AsrProduct, AsrWord

PathLike = Union[str, Path]
VAD_PARAMS = {
    "threshold": 0.5,
    "neg_threshold": 0.35,
    "min_speech_duration_ms": 100,
    "min_silence_duration_ms": 200,
}
WHISPER_SR = 16000


def read_pcm16_wav(path: PathLike) -> tuple[np.ndarray, int]:
    """Mono PCM16 WAV as float32 in [-1, 1] and its sample rate."""
    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(
                f"{path}: expected mono 16-bit PCM, got {w.getnchannels()} ch, {8 * w.getsampwidth()} bit"
            )
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    return data.astype(np.float32) / 32768.0, sr


def to_16k(x: np.ndarray, sr: int) -> np.ndarray:
    if sr == WHISPER_SR:
        return x
    from math import gcd

    from scipy.signal import resample_poly

    g = gcd(WHISPER_SR, sr)
    return resample_poly(x, WHISPER_SR // g, sr // g).astype(np.float32)


class FasterWhisperASR:
    """``interfaces.ASRBackend`` on faster-whisper; one model instance per backend object."""

    def __init__(
        self,
        model: str = "small.en",
        *,
        device: str = "cpu",
        compute_type: str = "int8",
        download_root: Optional[PathLike] = None,
        local_files_only: bool = False,
        language: str = "en",
        beam_size: int = 1,
    ):
        import faster_whisper

        self.model_name = model
        self.compute_type = compute_type
        self.language = language
        self.beam_size = beam_size
        self._fw = faster_whisper
        self._model = faster_whisper.WhisperModel(
            model,
            device=device,
            compute_type=compute_type,
            download_root=str(download_root) if download_root is not None else None,
            local_files_only=local_files_only,
        )

    @property
    def backend_id(self) -> str:
        import ctranslate2

        return f"faster-whisper=={self._fw.__version__}:{self.model_name}:ctranslate2=={ctranslate2.__version__}:{self.compute_type}"

    @property
    def scripted(self) -> bool:
        return False

    def vad(self, audio16k: np.ndarray) -> list[tuple[int, int]]:
        """Silero VAD segments in 16 kHz samples."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        segs = get_speech_timestamps(audio16k, VadOptions(**VAD_PARAMS))
        return [(int(s["start"]), int(s["end"])) for s in segs]

    def transcribe(
        self, calc_dir: PathLike, *, channel: str = AGENT_CHANNEL
    ) -> AsrProduct:
        path = Path(calc_dir) / "audio" / f"{channel}.wav"
        x, sr = read_pcm16_wav(path)
        a16 = to_16k(x, sr)
        scale = sr / WHISPER_SR
        vad = [(int(round(a * scale)), int(round(b * scale))) for a, b in self.vad(a16)]
        segments, _info = self._model.transcribe(
            a16,
            language=self.language,
            beam_size=self.beam_size,
            temperature=0.0,
            word_timestamps=True,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters=dict(VAD_PARAMS),
        )
        words = []
        for seg in segments:
            for w in seg.words or []:
                text = w.word.strip()
                if not text:
                    continue
                words.append(
                    AsrWord(
                        text,
                        int(round(w.start * sr)),
                        int(round(w.end * sr)),
                        round(float(w.probability), 4),
                    )
                )
        return AsrProduct(
            channel=channel,
            sample_rate=sr,
            words=tuple(words),
            vad_segments=tuple(vad),
            backend_id=self.backend_id,
            scripted=False,
            vad_model="silero (faster-whisper bundled)",
            label="offline ASR (faster-whisper) of the played audio",
        )
