# render the street sounds of Pedestrian world's A2 cues (a passer-by's line) with ElevenLabs, once; BILLED (about 0.002 USD a line), run only with the operator's go-ahead
"""Render each spoken street sound of ``data/street_sounds/sounds.json`` in both versions (a man's voice for a woman
user, a woman's for a man), each voice from the harness's background pool (``tau2.user.voices``, never a user or agent
voice), as 16 kHz mono PCM16 WAV, and write each file's sha256 back into the manifest.

 PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
 $PY scripts/render_street_sounds.py # BILLED: ElevenLabs, eleven_v4_turbo; keys from the harness's env file
 $PY scripts/render_street_sounds.py --dry # lists what would be rendered, nothing billed
"""
import argparse
import hashlib
import json
import os
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAN = ROOT / "data" / "street_sounds" / "sounds.json"
LEDGER = Path(os.environ.get("PEDESTRIANWORLD_SPEND_LEDGER", str(Path(__file__).resolve().parents[1] / "experiments" / "spend.tsv")))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    from tau2.user import voices as V

    rows = json.loads(MAN.read_text())
    todo = []
    for r in rows:
        for g, var in (r.get("by_gender") or {}).items():
            V.check_background(V.user_voice("jessica") if g == "male" else V.user_voice("roger"), var["voices"])
            f = MAN.parent / var["file"]
            if not f.is_file():
                todo.append((r, g, var, f))
    for r, g, var, f in todo:
        print(f"{r['id']} ({g}, {var['voices'][0]['name']}): {r['words']!r} -> {f.name}")
    if a.dry or not todo:
        return 0
    from tau2.domains.calc.envfile import load_calc_env
    from elevenlabs import ElevenLabs
    from elevenlabs.types import VoiceSettings

    load_calc_env()
    client = ElevenLabs(api_key=os.environ["ELEVENLABS_API_KEY"], timeout=30.0)
    for r, g, var, f in todo:
        audio = client.text_to_speech.convert(var["voices"][0]["voice_id"], text=r["words"], model_id="eleven_v4_turbo",
                                              output_format="pcm_16000", voice_settings=VoiceSettings(stability=0.5, similarity_boost=0.75, style=0.0))
        pcm = audio if isinstance(audio, (bytes, bytearray)) else b"".join(audio)
        pcm = bytes(pcm[: len(pcm) - len(pcm) % 2])
        with wave.open(str(f), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm)
        var["sha256"] = hashlib.sha256(f.read_bytes()).hexdigest()
        usd = len(r["words"]) / 1000 * 0.04
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        new = not LEDGER.exists()
        with LEDGER.open("a") as fh:
            if new:
                fh.write("stage\twhat\tusd\n")
            fh.write(f"pedestrianworld:street_sounds\televenlabs tts {len(r['words'])} chars ({r['id']} {g})\t{usd:.6f}\n")
        print(f"rendered {f.name} ({len(pcm) / 32000:.2f} s)")
    MAN.write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
