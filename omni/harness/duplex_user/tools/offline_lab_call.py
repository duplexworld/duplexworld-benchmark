# an offline lab call: the recorded agent replayed in real time against the lab user (VAP ears live)
"""The lab user against a scripted agent, in real time, with the VAP sidecar listening.

The scripted agent is a recorded CUW call replayed tick by tick: its played audio (``agent_played_24k.wav``) is
appended to this call's own ``audio/agent_played_24k.pcm`` exactly as the harness's adapter does, and its released
words go to the user as the harness does. One agent sentence can be altered (``--inject``) to give the user something
wrong to catch. The user is the lab user built by the world's builder: its lines are the recorded user lines
(scripted, with a realistic 1.6 s line latency, so the agent replay stays coherent), while its ears (VAP), its mind
(one Luna call per agent sentence) and its mouth (live ElevenLabs v4 Turbo for listening sounds) are real.
Billed: Luna mind calls and a few ElevenLabs characters (cents).

 env PYTHONNOUSERSITE=1 PYTHONPATH=<lab>/harness/src $PY -s offline_lab_call.py --record <calc dir> --name NAME
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import wave
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
WORLD = LAB.parent.parent / "worlds" / "computeruseworld"
MAIN_ENV = LAB.parent / ".env.calcworld"
OUT = Path("var/runs/offline_lab")


def write_listening(calc: Path, room: bytes, events: list, scene) -> None:
    """Listening files: the agent's input (her voice plus the room), and a mix of everything as a person in the room
 hears it (agent voice, her voice, the room), plus a stereo file (left the agent, right her and the room)."""
    import numpy as np
    from scipy.signal import resample_poly

    a24 = np.frombuffer((calc / "audio" / "agent_played_24k.pcm").read_bytes(), "<i2").astype(np.float32) / 32768
    a = resample_poly(a24, 2, 3).astype(np.float32)
    u = np.frombuffer((calc / "audio" / "user_16k.pcm").read_bytes(), "<i2").astype(np.float32) / 32768
    r = np.frombuffer(room, "<i2").astype(np.float32) / 32768 if room else np.zeros(0, np.float32)
    n = max(len(a), len(u), len(r))
    a, u, r = (np.pad(x, (0, n - len(x))) for x in (a, u, r))

    def w(name, x, ch=1):
        with wave.open(str(calc / "audio" / name), "wb") as f:
            f.setnchannels(ch)
            f.setsampwidth(2)
            f.setframerate(16000)
            f.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())

    w("user_16k.wav", u)
    w("agent_16k.wav", a)
    w("agent_input_16k.wav", u + r)
    w("listen_mix_16k.wav", a + u + r)
    w("listen_stereo_16k.wav", np.stack([a, u + r], axis=1).reshape(-1), ch=2)
    if room:
        w("room_16k.wav", r)
    with open(calc / "room_events.jsonl", "w") as f:
        for e in events:
            f.write(json.dumps(e, default=str) + "\n")
    if scene is not None:
        (calc / "lab_sound.json").write_text(json.dumps(scene.to_json(), indent=1, default=str))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", required=True, type=Path)
    ap.add_argument("--scenario", default="calc_m3")
    ap.add_argument("--name", required=True)
    ap.add_argument("--max-ticks", type=int, default=0)
    ap.add_argument("--inject", action="append", default=[], metavar="OLD=>NEW",
                    help="replace words the agent says (heard text only; the audio is the recording's)")
    ap.add_argument("--line-latency-s", type=float, default=1.6)
    ap.add_argument("--sounds", default="room+events", choices=("off", "room", "room+events"))
    ap.add_argument("--bystanders", default="tv", choices=("off", "tv", "colleagues"))
    ap.add_argument("--live-bystander", default="on", choices=("off", "on"))
    args = ap.parse_args()

    os.environ["LAB_DUPLEX_USER"] = "1"
    room_on = args.sounds != "off" or args.bystanders != "off" or args.live_bystander != "off"
    if room_on:
        os.environ.update(LAB_SOUND="1", LAB_SOUNDS=args.sounds, LAB_BYSTANDERS=args.bystanders,
                          LAB_LIVE_BYSTANDER=args.live_bystander)
    from tau2.domains.calc.envfile import load_calc_env

    load_calc_env(MAIN_ENV)  # the harness's own loader; names only, values are never shown
    from tau2.desktop.call import open_call
    from tau2.desktop.tts import ElevenLabsTTSBackend
    from tau2.worlds import activate

    activate(open_call(WORLD).world)
    sys.path.insert(0, str(WORLD / "tests"))
    import cuw_user_kit as kit

    # the live calls' persona voice and line TTS model, read from the world's config (as a live call does)
    import re
    from types import SimpleNamespace

    # voice policy: the world names no voice; the default persona (tau2.user.voices) speaks
    voice = None

    def live_cfg(tick_s: float = kit.TICK_S):
        tts = SimpleNamespace(output="pcm_16000", provider="elevenlabs", model="eleven_v3",
                              fish_local=SimpleNamespace(voice="none"))
        return SimpleNamespace(calc=SimpleNamespace(user=SimpleNamespace(persona_voice=voice, user_persona=None, tts=tts),
                                                    run=SimpleNamespace(tick_s=tick_s)))

    kit.fake_cfg = live_cfg
    calc = OUT / args.name / "calc"
    (calc / "audio").mkdir(parents=True, exist_ok=True)

    # the recorded agent
    heard: dict[int, str] = defaultdict(str)
    user_lines: list[str] = []
    for line in open(args.record / "events.jsonl"):
        e = json.loads(line)
        if e["kind"] == "output_transcript_released":
            heard[e["tick"]] += e["payload"].get("text") or ""
        if e["kind"] == "user_line" and e["payload"].get("source") == "llm":
            user_lines.append(e["payload"]["text"])
    speech = {json.loads(l)["tick"]: bool((json.loads(l).get("agent") or {}).get("contains_speech")) for l in open(args.record / "ticks.jsonl")}
    injections = [tuple(x.split("=>", 1)) for x in args.inject]
    # injection works on the whole agent text: apply per tick on the concatenation, keeping tick boundaries
    ticks_sorted = sorted(heard)
    full = "".join(heard[k] for k in ticks_sorted)
    for old, new in injections:
        if old not in full:
            print(f"inject: {old!r} not found", file=sys.stderr)
    # simple approach: when a tick's text starts an injected span, put the whole replacement on that tick
    for old, new in injections:
        acc, start = "", None
        pos = full.find(old)
        if pos < 0:
            continue
        for k in ticks_sorted:
            a, b = len(acc), len(acc) + len(heard[k])
            acc += heard[k]
            if b <= pos or a >= pos + len(old):
                continue
            seg = heard[k]
            lo, hi = max(pos, a) - a, min(pos + len(old), b) - a
            heard[k] = seg[:lo] + (new if start is None else "") + seg[hi:]
            start = start if start is not None else k
    with wave.open(str(args.record / "audio" / "agent_played_24k.wav")) as w:
        agent_pcm = w.readframes(w.getnframes())

    def delayed(text: str):
        def f(_messages):
            time.sleep(args.line_latency_s)
            return kit.reply(text)
        return f

    line = kit.ScriptedLine([delayed(t) for t in user_lines])
    user, state, plan = kit.build_user(args.scenario, line, kit.ScriptedDecision(), overrides={"lab_duplex": True},
                                       tts=ElevenLabsTTSBackend())
    user._user_executor = ThreadPoolExecutor(max_workers=2)
    user.set_prompt_log(calc / "user_prompts.jsonl")
    print("user class:", type(user).__name__, flush=True)
    drv = kit.Driver(user, state)
    n_ticks = max(speech) + 1
    if args.max_ticks:
        n_ticks = min(n_ticks, args.max_ticks)
    from tau2 import lab_bus

    scene = lab_bus.scene(scenario=args.scenario) if room_on else None
    room_events = []
    room_pcm = bytearray()
    fa = open(calc / "audio" / "agent_played_24k.pcm", "wb")
    fu = open(calc / "audio" / "user_16k.pcm", "wb")
    rows = open(calc / "ticks_lab.jsonl", "w")
    t0 = time.monotonic()
    for k in range(n_ticks):
        while time.monotonic() < t0 + k * 0.2:
            time.sleep(0.005)
        text = heard.get(k) or None
        if text is None and speech.get(k):
            text = ""
        tick = drv.step(text)
        c = tick.chunk
        pcm = b""
        if getattr(c, "is_audio", False) and getattr(c, "audio_content", None):
            try:
                pcm = base64.b64decode(c.audio_content)
            except Exception:  # noqa: BLE001
                pcm = b""
        pcm = (pcm + bytes(6400))[:6400]
        if k >= 1 and scene is not None:
            rp, evs = scene.window((k - 1) * 0.2, 6400)
            room_pcm += rp
            room_events += [{"tick": k, **e} for e in evs]
        if k >= 1:
            fa.write(agent_pcm[(k - 1) * 9600: k * 9600].ljust(9600, b"\0"))
            fu.write(pcm)
            fa.flush()
            fu.flush()
        rows.write(json.dumps({"tick": k, "t": round(k * 0.2, 2), "heard": text, "agent_speech": speech.get(k, False),
                               "user_speech": bool(getattr(c, "contains_speech", False)),
                               "user_content": getattr(c, "content", None),
                               "events": [e["kind"] for e in tick.events]}) + "\n")
    rows.close()
    fa.close()
    fu.close()
    user.stop()
    write_listening(calc, bytes(room_pcm), room_events, scene)
    with open(calc / "events_lab.jsonl", "w") as f:
        for t in drv.ticks:
            for e in t.events:
                f.write(json.dumps({"tick": t.k, **e}, default=str) + "\n")
    print(json.dumps({"calc": str(calc), "ticks": n_ticks, "counts": user._lab_counts}), flush=True)
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
