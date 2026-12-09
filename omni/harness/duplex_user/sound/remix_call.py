# offline remix of a recorded CUW call through the lab sound scene, per toggle set, for listening (free)
"""Replay a recorded call's audio tick by tick through ``SoundScene.window`` (the same 200 ms windows the lab runtime
will use) and write what the agent would have heard.

For each toggle set it writes, under ``--out``:
- ``<name>_agent_in.wav``: the user's voice (plus the desktop sound when recorded) with the room mixed in: exactly the
 agent's input under that setting;
- ``<name>_listen.wav``: the same plus the agent's own voice, so the call can be heard as a person in the room would;
- ``<name>_events.jsonl``: the ``noise_cue`` events the scene emitted (what played, when, how loud, licence);
- ``<name>_snr.json``: the realised level of each layer against the user's measured speech level.

No user model runs here, so the user's ``play_sound`` calls come from a fixed demo plan (``DEMO_EVENTS``). The live
bystander runs its own orchestrator against the recorded user track (it waits for the user to pause); its plain lines
come from the pre-rendered bank and fact lines from ``--live-tts`` (``fake`` for free tones, ``elevenlabs`` billed,
about 60 characters a line).

 python remix_call.py --call <call dir> --out <dir> [--sets all] [--live-tts fake|elevenlabs] [--fact "LibreOffice Calc"]
"""
from __future__ import annotations

import argparse
import json
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lab_sound import SR, SoundScene, mix_pcm16, write_wav  # noqa: E402

TICK_BYTES = 6400  # 200 ms of 16 kHz PCM16
SETS = {
    "off": dict(sounds="off", bystanders="off", live_bystander="off"),
    "room": dict(sounds="room", bystanders="off", live_bystander="off"),
    "room_events": dict(sounds="room+events", bystanders="off", live_bystander="off"),
    "tv": dict(sounds="off", bystanders="tv", live_bystander="off"),
    "colleagues": dict(sounds="off", bystanders="colleagues", live_bystander="off"),
    "live": dict(sounds="off", bystanders="off", live_bystander="on"),
    "all_on_colleagues": dict(sounds="room+events", bystanders="colleagues", live_bystander="on"),
    "all_on_tv": dict(sounds="room+events", bystanders="tv", live_bystander="on"),
}
DEMO_EVENTS = [(28.0, "phone_buzz"), (71.0, "door_knock"), (112.0, "kettle")]


def _read(p: Path, rate: int = SR) -> np.ndarray:
    with wave.open(str(p)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
        sr, ch = w.getframerate(), w.getnchannels()
    if ch > 1:
        x = x.reshape(-1, ch).mean(1)
    if sr != rate:
        from scipy.signal import resample_poly

        g = np.gcd(sr, rate)
        x = resample_poly(x, rate // g, sr // g).astype(np.float32)
    return x


def _active_db(x: np.ndarray) -> float:
    hop = SR // 100
    fr = x[: len(x) // hop * hop].reshape(-1, hop)
    e = (fr ** 2).mean(1)
    db = 10 * np.log10(e + 1e-12)
    keep = db > max(db.max() - 30, -60)
    return float(10 * np.log10(e[keep].mean() + 1e-12)) if keep.any() else -120.0


def remix(call: Path, out: Path, name: str, toggles: dict, seed: int, facts: list[str], live_tts,
          user_tts_model: str = "eleven_v3") -> dict:
    audio = next(call.glob("record/artifacts/*/*/calc/audio"))
    user = _read(audio / "user_16k.wav")
    desk = audio / "desktop_16k.wav"
    base = user + (_read(desk)[: len(user)] if desk.exists() else 0)
    agent = _read(audio / "agent_played_24k.wav")
    n = len(base)
    scene = SoundScene.from_toggles(world="computeruseworld", seed=seed, duration_s=n / SR + 5, task_facts=facts,
                                    live_tts=live_tts, user_tts_model=user_tts_model, **toggles)
    base_pcm = (np.clip(base, -1, 1) * 32767).astype("<i2").tobytes()
    noise = bytearray()
    events = []
    plan = list(DEMO_EVENTS) if toggles["sounds"] == "room+events" else []
    for k in range(0, len(base_pcm), TICK_BYTES):
        t = k / 2 / SR
        while plan and plan[0][0] <= t:
            _, nm = plan.pop(0)
            events.append({"t": t, "tool": "play_sound", "receipt": scene.play_sound(nm, t + 0.2)})
        if scene.live is not None:  # the lab user reports its own voice each tick
            seg = user[k // 2: k // 2 + TICK_BYTES // 2]
            scene.live.observe_user(t, bool(len(seg)) and float(np.sqrt(np.mean(seg ** 2))) > 10 ** (-45 / 20))
        pcm, evs = scene.window(t, min(TICK_BYTES, len(base_pcm) - k))
        if scene.live is not None:
            scene.live.wait_idle()  # offline: the bystander's synthesis finishes before the next tick is mixed
        noise += pcm
        events += [dict(e, phase=e.get("phase")) for e in evs]
    agent_in = mix_pcm16(base_pcm, bytes(noise))
    write_wav(out / f"{name}_agent_in.wav", agent_in)
    nz = np.frombuffer(bytes(noise), "<i2").astype(np.float32) / 32768
    ag = agent[:n] if len(agent) >= n else np.pad(agent, (0, n - len(agent)))
    listen = np.frombuffer(agent_in, "<i2").astype(np.float32) / 32768 + ag
    write_wav(out / f"{name}_listen.wav", listen)
    with (out / f"{name}_events.jsonl").open("w") as f:
        for e in events:
            f.write(json.dumps(e, default=str) + "\n")
    # realised levels: each layer's active level against the user's active speech level
    sp = _active_db(user)
    rep = {"set": name, "toggles": toggles, "seed": seed, "user_speech_active_dbfs": round(sp, 1),
           "noise_active_dbfs": round(_active_db(nz), 1) if nz.any() else None,
           "scene": scene.to_json(), "live_log": scene.live.log if scene.live else None, "plays": scene.plays}
    rep["snr_overall_db"] = round(sp - rep["noise_active_dbfs"], 1) if rep["noise_active_dbfs"] is not None else None
    (out / f"{name}_snr.json").write_text(json.dumps(rep, indent=1, default=str))
    return rep


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--call", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sets", default="all")
    ap.add_argument("--seed", type=int, default=7004)
    ap.add_argument("--fact", action="append", default=[])
    ap.add_argument("--live-tts", choices=["fake", "elevenlabs"], default="fake")
    ap.add_argument("--user-tts-model", default="eleven_v3", help="the model the recorded user spoke with (sets the room's reference level)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.live_tts == "fake":
        from tau2.desktop.tts import FakeTTS

        tts = FakeTTS(ms_per_char=55.0)
    else:
        sys.path.insert(0, str(HERE.parent / "voice"))
        from bench_tts import _env

        _env()
        from tau2.desktop.tts import ElevenLabsTTSBackend

        tts = ElevenLabsTTSBackend()
    names = list(SETS) if a.sets == "all" else a.sets.split(",")
    for nm in names:
        r = remix(Path(a.call), out, nm, SETS[nm], a.seed, a.fact, tts, a.user_tts_model)
        print(f"{nm:18s} speech {r['user_speech_active_dbfs']} dBFS  room-noise {r['noise_active_dbfs']} dBFS  "
              f"overall SNR {r['snr_overall_db']} dB  plays {len(r['plays'])}  live {len(r['live_log'] or [])}", flush=True)


if __name__ == "__main__":
    main()
