# ElevenLabs v3 text-to-speech, for curating the spoken data: every player utterance in a
# call is rendered to audio with the Tau Voice settings, so a scenario ships with its audio track.
# Dashes are not written into any line we send: ElevenLabs reads a dash as a prosodic pause.
from __future__ import annotations

from pathlib import Path

import requests

from .env import get

TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
MODEL_ID = "eleven_v3"
# Tau Voice settings (stability 0.5, similarity 0.75, style 0), audio tags off.
VOICE_SETTINGS = {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True}


def default_voice_id() -> str | None:
    for name in ("TAU2_VOICE_ID_ARJUN_ROY", "TAU2_VOICE_ID_PRIYA_PATIL", "TAU2_VOICE_ID_WEI_LIN"):
        v = get(name)
        if v:
            return v
    return None


def synthesize(text: str, out_path: str | Path, voice_id: str | None = None, seed: int = 0) -> Path:
    """Render one line to an mp3 with ElevenLabs v3. Returns the path written."""
    key = get("ELEVENLABS_API_KEY")
    voice_id = voice_id or default_voice_id()
    if not key or not voice_id:
        raise RuntimeError("ELEVENLABS_API_KEY or a voice id is missing from the environment")
    body = {"text": text, "model_id": MODEL_ID, "voice_settings": VOICE_SETTINGS, "seed": seed}
    r = requests.post(TTS_URL.format(voice_id=voice_id),
                      headers={"xi-api-key": key, "Content-Type": "application/json"},
                      json=body, timeout=120)
    r.raise_for_status()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(r.content)
    return out_path


def synthesize_call(lines: list[str], out_dir: str | Path, voice_id: str | None = None, seed: int = 0) -> list[Path]:
    """Render each player line of a call to its own mp3. Returns the paths in order."""
    out_dir = Path(out_dir)
    paths = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        paths.append(synthesize(line, out_dir / f"line_{i:02d}.mp3", voice_id=voice_id, seed=seed + i))
    return paths
