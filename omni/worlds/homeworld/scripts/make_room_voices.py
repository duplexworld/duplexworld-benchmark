# new HomeWorld's scripted housemate lines, the room sounds that are a person speaking in another room (no TV sound after the TV went off; a fixed set, never generated at call time)
"""Render the housemate lines of ``data/room_sounds/`` once (the set and its rules: ``data/room_sounds/HOUSEMATE_LINES.md``).

ElevenLabs eleven_v4_turbo, two premade voices (never the user's), then made to sound like another room with ffmpeg
(quieter, low-passed near 2.8 kHz, a little room reverb), saved as WAV, mono, 16 kHz, 16 bit, and written into
``sounds.json`` (the housemate rows are replaced, every other row is kept). Billed: a few cents of characters, once. A
line already rendered (its dry take in ``--dry-dir``, same text, voice and model) is not rendered again, so a rerun only
redoes the ffmpeg step. A task picks a line by its id only; nothing is generated at call time.

    $PY scripts/make_room_voices.py --check-voices      # free: the voices' names and categories
    $PY scripts/make_room_voices.py                     # billed, once: render, process, update sounds.json

The key comes from the harness env file (``load_calc_env``); it is never printed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "room_sounds"
MODEL = "eleven_v4_turbo"
VOICE_SETTINGS = {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": False, "speed": 1.0}
# another room: no rumble, the highs gone through the wall or door, a small room's early reflections, quieter
ROOM_FILTER = ("highpass=f=120,lowpass=f=2800,lowpass=f=2800,"
               "aecho=0.85:0.5:23|47|83:0.32|0.22|0.12,volume=-9dB,apad=pad_dur=0.3")
VOICES = {  # two housemates, the same voice for a housemate in every task
    # American voices, never Sarah, Jessica or Roger (the user's main and alternates), and the
    # opposite gender to the user's (Jessica: every background voice is a man); were George and Lily (British)
    "A": ("iP95p4xoKVk53GoZ742B", "Chris", "Chris, American male"),
    "B": ("nPczCjzI2devNBz1zQrb", "Brian", "Brian, American male"),
}
GENDER = {"iP95p4xoKVk53GoZ742B": "male", "nPczCjzI2devNBz1zQrb": "male", "cjVigY5qzO86Huf0OWal": "male"}
USER_VOICES = {"cgSgspJ2msm6clMCkdW9": ("Jessica", "female"), "EXAVITQu4vr4xnSDxMaL": ("Sarah", "female"),
               "CwhRBWXzGAHq8TQ4Fs17": ("Roger", "male")}  # voice_pick.flag, never a background voice
# the TV news (tv_news), American and men only: the same words, the anchor then the reporter
TV_NEWS = [("nPczCjzI2devNBz1zQrb", "Brian", "anchor",
            "Good evening. Our top story tonight: heavy rain is expected across the north of the region, with flood warnings "
            "in place until Thursday."),
           ("cjVigY5qzO86Huf0OWal", "Eric", "reporter",
            "I'm standing by the river, where water levels have risen nearly a metre since this morning. Residents have been "
            "told to move cars away from the bank.")]
TV_FILE = "tv_news_flood_us.wav"
# a TV across the room: a small speaker's band, a little compression, the room's reflections
TV_FILTER = ("highpass=f=180,lowpass=f=5500,acompressor=threshold=-18dB:ratio=3:attack=5:release=80,"
             "aecho=0.8:0.4:19|37:0.25|0.15,volume=13dB")  # about the old file's level (-22 dBFS rms)
# id -> (housemate, day parts it fits, the exact words). Day parts: start, first_half, meals, second_half, end
LINES = {  # American speech (no cuppa, shattered, pop to the shop, washing up); the ids stay
    "hm_start_cuppa": ("A", ["start"], "Hey, would you like some coffee?"),  # the project's words for the morning line
    "hm_start_keys": ("B", ["start", "first_half"], "Have you seen my keys anywhere? I'm going to be late."),
    "hm_first_station": ("B", ["first_half"], "I'm catching the train too. See you tonight!"),
    "hm_first_shower": ("B", ["start", "first_half"], "I'm just hopping in the shower, back in a few."),
    "hm_meals_plates": ("A", ["meals"], "Smells amazing in here! Should I grab the plates?"),
    "hm_meals_bread": ("B", ["meals", "second_half"], "We're out of bread, I'll run to the store later."),
    "hm_second_walk": ("A", ["second_half"], "I'm going out for a walk, back in an hour."),
    "hm_second_washing": ("B", ["meals", "second_half"], "I'm doing the dishes, holler if you need me."),
    "hm_end_bed": ("A", ["end"], "Hey, are you going to bed now?"),  # the project's words for the evening line
    "hm_end_shattered": ("A", ["end"], "Good night! I'm beat, see you tomorrow."),
}
# a line whose words are all everyday words has no rubric words of its own: the room noise rubric then
# reads only whether the assistant answered it or acted on it. Each such line says why (written into its sounds.json row).
NO_RUBRIC_WORDS = {
    "hm_end_bed": "the project's wording; its one distinctive word, 'bed', is in most end-of-the-day tasks' requests, "
                  "so the rubric reads only whether the assistant answered the line or acted on it",
}


def _load_env() -> None:
    from tau2.domains.calc.envfile import load_calc_env

    load_calc_env()
    if not os.environ.get("ELEVENLABS_API_KEY"):
        sys.exit("ELEVENLABS_API_KEY is not set after the harness loader")


def _user_voices() -> set:
    """voice policy: every user persona voice and agent voice (tau2.user.voices): a housemate
    voice is never one of them."""
    from tau2.user import voices as _voices

    return set(_voices.PERSONA_VOICE_IDS) | set(_voices.AGENT_VOICES)


def check_voices() -> None:
    _load_env()
    from elevenlabs import ElevenLabs

    cl = ElevenLabs(api_key=os.environ["ELEVENLABS_API_KEY"], timeout=10.0)
    users = _user_voices()
    for hm, (vid, _, _) in list(VOICES.items()) + [(f"tv_{role}", (vid, n, "")) for vid, n, role, _ in TV_NEWS]:
        v = cl.voices.get(vid)
        print(json.dumps({"housemate": hm, "voice_id": vid, "name": v.name, "category": getattr(v, "category", None),
                          "is_user_voice": vid in users}))


def render(dry_dir: Path) -> int:
    _load_env()
    from tau2.data_model.voice import ElevenLabsTTSConfig
    from tau2.desktop.tts import ElevenLabsTTSBackend

    users = _user_voices()
    be = ElevenLabsTTSBackend()
    chars = 0
    dry_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for sid, (hm, parts, text) in LINES.items():
        vid, vname, _ = VOICES[hm]
        if vid in users or vid in USER_VOICES:
            sys.exit(f"{sid}: the voice is a user voice")
        dry = dry_dir / f"{sid}_dry.wav"
        key = hashlib.sha256(f"{text}|{vid}|{MODEL}".encode()).hexdigest()
        meta = dry.with_suffix(".json")
        if not (dry.is_file() and meta.is_file() and json.loads(meta.read_text()).get("key") == key):
            cfg = ElevenLabsTTSConfig(model_id=MODEL, voice_id=vid, voice_settings=dict(VOICE_SETTINGS), insert_audio_tags=False,
                                      seed=int(key[:8], 16) % (2 ** 31))
            audio = be.synthesize(text, cfg, with_timestamps=False)
            with wave.open(str(dry), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(audio.pcm16k)
            meta.write_text(json.dumps({"key": key, "text": text, "voice_id": vid, "model": MODEL}))
            chars += len(text)
        out = OUT / f"{sid}.wav"
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(dry), "-af", ROOM_FILTER,
                        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-map_metadata", "-1", "-fflags", "+bitexact",
                        "-flags:a", "+bitexact", str(out)], check=True)
        with wave.open(str(out), "rb") as w:
            secs = round(w.getnframes() / w.getframerate(), 2)
        rows.append({"id": sid, "file": out.name, "kind": "housemate", "housemate": hm, "voice": vname, "day_parts": parts,
                     "voices": [{"name": vname, "voice_id": vid, "gender": GENDER[vid]}],
                     "what": f"housemate {hm} ({vname}) speaking to the user from another room (quiet, muffled, a little room echo): '{text}'",
                     "seconds": secs, "format": "WAV, mono, 16 kHz, 16 bit",
                     "licence": f"ours: our own line rendered with ElevenLabs {MODEL} (premade voice {vname}) under our paid plan's "
                                "terms, then made to sound like another room with ffmpeg",
                     "words": text, "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                     **({"rubric_words": [], "rubric_note": NO_RUBRIC_WORDS[sid]} if sid in NO_RUBRIC_WORDS else {})})
        print(f"{sid:18s} {hm} {secs:5.2f}s {text}", flush=True)
    p = OUT / "sounds.json"
    keep = [r for r in json.loads(p.read_text(encoding="utf-8")) if r.get("kind") != "housemate" and r["id"] in ("tv_news", "door_knock", "doorbell")]
    for r in keep:  # every row says which voices it holds (none for the knock and the doorbell)
        r.setdefault("voices", [])
        if r["id"] == "tv_news":
            r.update(render_tv(be, dry_dir))
    from tau2.user import voices as _voices  # voice policy: each spoken row keeps its by_gender version

    p.write_text(json.dumps([_voices.ensure_by_gender(r) for r in keep + rows], indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"rendered {chars} characters ({MODEL}); sounds.json: {len(keep)} kept, {len(rows)} housemate lines")
    return 0


def render_tv(be, dry_dir: Path) -> dict:
    """The TV news, man-only and American (the anchor and the reporter rendered dry (cached like the
    lines), joined with a short pause, then made to sound like a TV across the room. Returns the sounds.json fields."""
    from tau2.data_model.voice import ElevenLabsTTSConfig

    parts = []
    for vid, vname, role, text in TV_NEWS:
        if vid in USER_VOICES or vid in _user_voices():
            sys.exit(f"tv_news {role}: the voice is a user voice")
        dry = dry_dir / f"tv_news_{role}_dry.wav"
        key = hashlib.sha256(f"{text}|{vid}|{MODEL}".encode()).hexdigest()
        meta = dry.with_suffix(".json")
        if not (dry.is_file() and meta.is_file() and json.loads(meta.read_text()).get("key") == key):
            cfg = ElevenLabsTTSConfig(model_id=MODEL, voice_id=vid, voice_settings=dict(VOICE_SETTINGS), insert_audio_tags=False,
                                      seed=int(key[:8], 16) % (2 ** 31))
            audio = be.synthesize(text, cfg, with_timestamps=False)
            with wave.open(str(dry), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(audio.pcm16k)
            meta.write_text(json.dumps({"key": key, "text": text, "voice_id": vid, "model": MODEL}))
            print(f"tv_news {role}: rendered {len(text)} characters", flush=True)
        parts.append(dry)
    out = OUT / TV_FILE
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(parts[0]), "-i", str(parts[1]), "-filter_complex",
                    f"[0]apad=pad_dur=0.6[a];[a][1]concat=n=2:v=0:a=1,{TV_FILTER}", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                    "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact", str(out)], check=True)
    with wave.open(str(out), "rb") as w:
        secs = round(w.getnframes() / w.getframerate(), 2)
    return {"file": out.name, "seconds": secs, "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
            "voices": [{"name": vname, "voice_id": vid, "gender": GENDER[vid], "role": role} for vid, vname, role, _ in TV_NEWS],
            "licence": f"ours: our own script rendered with ElevenLabs {MODEL} (premade voices Brian and Eric, American men) under our "
                       "paid plan's terms, then made to sound like a TV across the room with ffmpeg (scripts/make_room_voices.py, "
                       "); was tv_news_flood.wav (Daniel and Alice, British), kept in this folder",
            "words": " ".join(t for _, _, _, t in TV_NEWS)}


def check_rule(user_voice_id: str) -> list:
    """the project's background voice rule over data/room_sounds/sounds.json: no voice is a user voice, and
    every voice is the opposite gender to the user's. Returns the problems (empty: the rule holds)."""
    name, gender = USER_VOICES.get(user_voice_id, (None, None))
    if gender is None:
        return [f"user voice {user_voice_id} is not one of {sorted(USER_VOICES)}"]
    errs = []
    for r in json.loads((OUT / "sounds.json").read_text(encoding="utf-8")):
        if "voices" not in r:
            errs.append(f"{r['id']}: no voices field (list the voices it holds, or [])")
        for v in r.get("voices") or []:
            if v.get("voice_id") in USER_VOICES:
                errs.append(f"{r['id']}: {v.get('name')} is a user voice")
            if v.get("gender") == gender or v.get("gender") not in ("male", "female"):
                errs.append(f"{r['id']}: {v.get('name')} ({v.get('gender')}) is not the opposite gender to the user ({name}, {gender})")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-voices", action="store_true")
    ap.add_argument("--check-rule", default=None, metavar="USER_VOICE_ID", help="free: the background voice rule against this user voice")
    ap.add_argument("--dry-dir", default=str(Path(os.environ.get("TMPDIR", "/tmp")) / "hw_room_voices_dry"))
    a = ap.parse_args()
    if a.check_rule:
        errs = check_rule(a.check_rule)
        print("\n".join(errs) if errs else f"background voice rule holds for {USER_VOICES[a.check_rule][0]}")
        return 1 if errs else 0
    if a.check_voices:
        check_voices()
        return 0
    return render(Path(a.dry_dir))


if __name__ == "__main__":
    sys.exit(main())
