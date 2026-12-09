"""Synthesize the spoken smoke requests with local Kokoro (CPU) at 24 kHz.

The kokoro env has no scipy, so a second step in the minicpmo env resamples
to 16 kHz with soxr (see resample_requests below, run with --resample).

Run with the tts-kokoro env:
 PYTHONNOUSERSITE=1 HF_HOME=... HF_HUB_OFFLINE=1 <envs>/tts-kokoro/bin/python -s smoke/make_request_wavs.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

OUT = Path(__file__).resolve().parent / "fixtures"
VOICE = "af_heart"
REQUESTS = {
    "tool_request_16k.wav": "Please bring the Audacity window to the front.",
    "delegate_request_16k.wav": (
        "Please import the voice-over file from the Studio folder into Audacity for me."
    ),
    "delegate_request_general_16k.wav": (
        "Can you look up tomorrow's weather forecast for Paris for me?"
    ),
    "delegate_request_research_16k.wav": (
        "Please search the web for the three best rated Italian restaurants in Boston "
        "and write me a short comparison of them."
    ),
    "delegate_request_code_16k.wav": (
        "Write me a Python script that renames every photo in my Downloads folder by the date it was taken."
    ),
}


def synthesize() -> None:
    from kokoro import KPipeline

    pipe = KPipeline(lang_code="a")
    meta = {}
    for name, text in REQUESTS.items():
        chunks = [np.asarray(audio, dtype=np.float32) for _, _, audio in pipe(text, voice=VOICE)]
        wav24 = np.concatenate(chunks)
        sf.write(OUT / name.replace("_16k", "_24k"), np.clip(wav24, -1, 1), 24000, subtype="PCM_16")
        meta[name] = {"text": text, "voice": VOICE, "seconds": round(len(wav24) / 24000, 2)}
        print(name, meta[name])
    old = json.loads((OUT / "requests.json").read_text()) if (OUT / "requests.json").exists() else {}
    (OUT / "requests.json").write_text(json.dumps({**old, **meta}, indent=1))


def resample_requests() -> None:
    import soxr

    for name in REQUESTS:
        src = OUT / name.replace("_16k", "_24k")
        wav24, sr = sf.read(src, dtype="float32")
        assert sr == 24000
        sf.write(OUT / name, np.clip(soxr.resample(wav24, 24000, 16000), -1, 1), 16000, subtype="PCM_16")
        src.unlink()
        print("wrote", name)


if __name__ == "__main__":
    resample_requests() if "--resample" in sys.argv else synthesize()
