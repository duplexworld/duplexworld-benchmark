# render a world's bystander script bank once, in ElevenLabs voices that are not the user's (billed, cents)
"""Render every line of ``banks/<world>.yaml`` to ``rendered/<world>/<role>/<line_id>.wav`` (16 kHz mono).

Voices are ElevenLabs premade library voices, one per role, none of them the user's voice (the script refuses the
user's id). A line already rendered with the same text, voice and model is skipped, so a rerun costs nothing.
``--fake`` renders with the harness's offline FakeTTS (tones, free) for tests.

 python render_bank.py computeruseworld # billed: about 3,300 characters, 0.13 USD at 0.04 per 1,000
 python render_bank.py computeruseworld --fake --out /tmp/x
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import wave
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
MODEL = "eleven_v4_turbo"
VOICES = {  # role -> (premade voice id, name as listed by the account's voice search)
    "anchor": ("onwK4e9ZLuTAKqWW03F9", "Daniel, steady broadcaster, British male"),
    "reporter": ("Xb7hH8MSUJpSbSDYk0k2", "Alice, clear, British female"),
    "announcer": ("pqHfZKP75CvOlQylNhV4", "Bill, mature advertisement read, American male"),
    "colleague_A": ("cgSgspJ2msm6clMCkdW9", "Jessica, playful, American female"),
    "colleague_B": ("cjVigY5qzO86Huf0OWal", "Eric, smooth, American male"),
    "colleague_live": ("EXAVITQu4vr4xnSDxMaL", "Sarah, mature, American female"),
    "housemate_live": ("EXAVITQu4vr4xnSDxMaL", "Sarah, mature, American female"),
    "family_live": ("EXAVITQu4vr4xnSDxMaL", "Sarah, mature, American female"),
}
VOICE_SETTINGS = {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": False, "speed": 1.0}
# voice policy: VOICES above is the earlier set (kept for the old flat renders). Every line has a man's and a woman's version, rendered into
# rendered/<world>/<male|female>/<role>/<line_id>.wav with the voices below, all from tau2.user.voices.BACKGROUND_POOL
# (never a user persona or an agent's voice); a call plays the version opposite the user's gender.
_LIVE_ROLES = ("colleague_live", "housemate_live", "family_live")
GENDER_VOICES = {
    "male": {"anchor": "onwK4e9ZLuTAKqWW03F9", "reporter": "nPczCjzI2devNBz1zQrb", "announcer": "pqHfZKP75CvOlQylNhV4",
             "colleague_A": "iP95p4xoKVk53GoZ742B", "colleague_B": "cjVigY5qzO86Huf0OWal",
             **{r: "pNInz6obpgDQGcFmaJgB" for r in _LIVE_ROLES}},  # Daniel, Brian, Bill, Chris, Eric; Adam live
    "female": {"anchor": "hpp4J3VqNfWAUOO0d1Us", "reporter": "Xb7hH8MSUJpSbSDYk0k2", "announcer": "FGY2WhTYpPnrIDTdsKH5",
               "colleague_A": "XrExE9yKIg1WjnnlVkGX", "colleague_B": "hpp4J3VqNfWAUOO0d1Us",
               **{r: "pFZP5JQG7iQjIQuC4Bku" for r in _LIVE_ROLES}},  # Bella, Alice, Laura, Matilda, Bella; Lily live
}


def bank_lines(bank: dict) -> list[tuple[str, str, str]]:
    """(role, line_id, text) for every recorded line and every live line (fact templates are rendered live)."""
    out = []
    for grp in ("news", "ads"):
        for it in bank["tv"][grp]:
            out.append((it["speaker"], it["id"], it["text"]))
    for e in bank["colleagues"]["exchanges"]:
        for j, ln in enumerate(e["lines"]):
            out.append((f"colleague_{ln['speaker']}", f"{e['id']}_{j}", ln["text"]))
    for it in bank["live"]["lines"]:
        out.append((bank["live"]["speaker"], it["id"], it["text"]))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("world")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--legacy-only", action="store_true", help="only the pre-policy flat renders (VOICES)")
    ap.add_argument("--versions-only", action="store_true", help="[tau2-av] only the male and female versions")
    a = ap.parse_args()
    bank = yaml.safe_load((HERE / "banks" / f"{a.world}.yaml").read_text())
    out = Path(a.out) if a.out else HERE / "rendered" / a.world
    from tau2.data_model.voice import ElevenLabsTTSConfig
    from tau2.desktop.tts import ElevenLabsTTSBackend, FakeTTS

    if a.fake:
        be, model = FakeTTS(ms_per_char=55.0), "fake"
    else:
        sys.path.insert(0, str(HERE.parents[1] / "voice"))
        from bench_tts import _env  # the harness loader; also gives the user's voice id, to refuse it

        _env()  # the harness loader (the key); the voice rules are checked in render_versions (tau2.user.voices)
        be, model = ElevenLabsTTSBackend(), MODEL
    man_p = out / "manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {"lines": {}}
    chars = 0
    for role, lid, text in ([] if a.versions_only else bank_lines(bank)):
        vid, vname = VOICES[role]
        key = hashlib.sha256(f"{text}|{vid}|{model}".encode()).hexdigest()
        p = out / role / f"{lid}.wav"
        if p.exists() and man["lines"].get(f"{role}/{lid}", {}).get("key") == key:
            continue
        cfg = ElevenLabsTTSConfig(model_id=model, voice_id=vid, voice_settings=dict(VOICE_SETTINGS), insert_audio_tags=False,
                                  seed=int(key[:8], 16) % (2 ** 31))
        audio = be.synthesize(text, cfg, with_timestamps=False)
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(audio.pcm16k)
        chars += len(text)
        man["lines"][f"{role}/{lid}"] = {"key": key, "text": text, "voice_id": vid, "voice": vname, "model": model,
                                         "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                                         "duration_s": round(len(audio.pcm16k) / 32000, 2)}
        print(f"{role:15s} {lid:10s} {len(audio.pcm16k) / 32000:5.2f}s {text[:60]}", flush=True)
    if not a.legacy_only:
        chars += render_versions(a.world, bank, out, man, be, model)
    man.update(world=a.world, model=model, voices={r: {"voice_id": v, "name": n} for r, (v, n) in VOICES.items()})
    man_p.parent.mkdir(parents=True, exist_ok=True)
    man_p.write_text(json.dumps(man, indent=1))
    print(f"rendered {chars} characters ({model})")


def render_versions(world: str, bank: dict, out: Path, man: dict, be, model: str) -> int:
    """The voice policy: every line's male and female versions (``GENDER_VOICES``), each line's
 ``by_gender`` in the manifest and the bank's ``versions``. A version already rendered with the same text, voice
 and model is kept; an old flat render with the same key is copied, not billed. Returns the characters billed."""
    import shutil

    from tau2.data_model.voice import ElevenLabsTTSConfig
    from tau2.user import voices as V

    for g, roles in GENDER_VOICES.items():
        for role, vid in roles.items():  # fail closed before anything is billed
            V.check_background(V.PERSONAS["jessica" if g == "male" else "roger"].voice_id, [(vid, g)],
                               where=f"render_bank {world} {g} {role}")
    chars = 0
    for role, lid, text in bank_lines(bank):
        row = man["lines"].setdefault(f"{role}/{lid}", {"text": text})
        old_vid = row.get("voice_id")
        if old_vid and not row.get("gender"):
            row["gender"] = (V.BACKGROUND_POOL.get(old_vid) or {}).get("gender") or next(
                (p.gender for p in V.PERSONAS.values() if p.voice_id == old_vid), None)
        table = row.setdefault("by_gender", {})
        for g, roles in GENDER_VOICES.items():
            vid = roles[role]
            key = hashlib.sha256(f"{text}|{vid}|{model}".encode()).hexdigest()
            p = out / g / role / f"{lid}.wav"
            rel = f"{g}/{role}/{lid}.wav"
            if p.exists() and (table.get(g) or {}).get("key") == key:
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            flat = out / role / f"{lid}.wav"
            if flat.exists() and row.get("key") == key:
                shutil.copyfile(flat, p)
                dur = row.get("duration_s")
            else:
                cfg = ElevenLabsTTSConfig(model_id=model, voice_id=vid, voice_settings=dict(VOICE_SETTINGS),
                                          insert_audio_tags=False, seed=int(key[:8], 16) % (2 ** 31))
                audio = be.synthesize(text, cfg, with_timestamps=False)
                with wave.open(str(p), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(16000)
                    w.writeframes(audio.pcm16k)
                chars += len(text)
                dur = round(len(audio.pcm16k) / 32000, 2)
                print(f"{g:6s} {role:15s} {lid:10s} {dur:5.2f}s {text[:50]}", flush=True)
            meta = V.BACKGROUND_POOL[vid]
            table[g] = {"file": rel, "key": key, "model": model, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                        "duration_s": dur, "voices": [{"voice_id": vid, "name": meta["name"], "gender": g, "role": role}]}
    man["versions"] = {g: {"dir": g, "voices": [{"voice_id": v, "name": V.BACKGROUND_POOL[v]["name"], "gender": g,
                                                  "role": r} for r, v in sorted(roles.items())]}
                       for g, roles in GENDER_VOICES.items()}
    man["voice_policy"] = V.POLICY_VERSION
    return chars


if __name__ == "__main__":
    main()
