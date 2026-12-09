# [tau2-av] new: lab bench, ElevenLabs v4 Turbo vs v3 vs v3 Conversational on 10 tagged user lines (latency, tags, cost)
"""Billed (a few cents): run only on purpose.

Two paths are measured for each model:
- ``plain``: the harness's own streaming call, ``tau2.desktop.tts.ElevenLabsTTSBackend.stream``
  (``text_to_speech.stream_with_timestamps``, pcm_16000), exactly what the CUW user uses today. The harness falls back
  to a non-streamed call when a stream fails; this bench builds the stream with no fallback so a refusal shows.
- ``ttd_ws``: ElevenLabs' Text to Dialogue WebSocket (``/v1/text-to-dialogue/stream-input``), the endpoint the docs
  name for eleven_v4_turbo and eleven_v3_conversational. First audio is timed from sending the line on an open
  socket (warm) and from opening the socket (cold).

Keys: only through the harness loader (``tau2.domains.calc.envfile.load_calc_env``); no value is printed.
The voice is the user's voice from ``tau2.user.voices`` (the default persona, jessica, or
the one named in ``$DWO_USER_PERSONA``).

Usage: bench_tts.py probe | run [--paths plain,ttd_ws] [--models ...]
Outputs: harness/duplex_user/voice/clips/<path>/<model>/<nn>.wav and harness/duplex_user/voice/results/bench_<utc>.jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import statistics
import sys
import time
import wave
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # duplex-world-omni
CLIPS = HERE / "clips"
RESULTS = HERE / "results"

# 10 user lines in the CUW style; tags marked "doc" are in ElevenLabs' v4 prompting guide, "probe" are not
LINES = [
    ("[sighs] Okay, can you open the budget spreadsheet again?", "[sighs]", "doc"),
    ("[laughs] No, not that one. The one called Q3 report.", "[laughs]", "doc"),
    ("Hmm, [hesitates] I think it was saved in Documents, maybe.", "[hesitates]", "probe"),
    ("[excited] Oh nice, that's exactly what I wanted.", "[excited]", "doc"),
    ("[curious] Wait, why is the total different from last week?", "[curious]", "doc"),
    ("[exhales] Alright, let's just rename it to final draft.", "[exhales]", "doc"),
    ("[whispers] Sorry, someone's on the phone next to me. Can you make the font bigger?", "[whispers]", "doc"),
    ("Um, [clears throat] could you export that as a PDF, please?", "[clears throat]", "probe"),
    ("[sarcastic] Great, it crashed again. Can you reopen it?", "[sarcastic]", "doc"),
    ("Right, [chuckles] okay, go ahead and save it.", "[chuckles]", "probe"),
]

PRICE_PER_KCHAR = {  # elevenlabs.io/pricing/api, 
    "eleven_v4_turbo": 0.04, "eleven_v3_conversational": 0.04, "eleven_v3": 0.08, "eleven_flash_v2_5": 0.04,
}
VOICE_SETTINGS = {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": False, "speed": 1.0}


def _env() -> str:
    from tau2.domains.calc.envfile import load_calc_env
    from tau2.user import voices as _voices  # [tau2-av] voice policy: the user's voice from the module

    load_calc_env()
    if not os.environ.get("ELEVENLABS_API_KEY"):
        sys.exit("ELEVENLABS_API_KEY is not set after the harness loader")
    return _voices.user_voice(os.environ.get(_voices.PERSONA_ENV))


def _find(d, key):
    if isinstance(d, dict):
        if key in d:
            return d[key]
        for v in d.values():
            r = _find(v, key)
            if r is not None:
                return r
    return None


def _save(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm[: len(pcm) // 2 * 2])


def plain_one(text: str, model: str, voice_id: str, seed: int) -> dict:
    from tau2.data_model.voice import ElevenLabsTTSConfig
    from tau2.desktop.tts import ElevenLabsTTSBackend
    from tau2.desktop.tts_stream import TTSStream, elevenlabs_chunks

    be = plain_one.backend = getattr(plain_one, "backend", None) or ElevenLabsTTSBackend()
    cfg = ElevenLabsTTSConfig(model_id=model, voice_id=voice_id, voice_settings=dict(VOICE_SETTINGS),
                              insert_audio_tags=False, seed=seed)
    st = TTSStream(elevenlabs_chunks(be._get_client(), text, cfg, output_format="pcm_16000",
                                     apply_text_normalization="auto"),
                   text, model_id=model, voice_id=voice_id, seed=seed, fallback=None)
    st.wait(60)
    pcm = st.read()
    return {"first_audio_ms": st.first_audio_ms, "total_ms": st.total_ms, "error": st.error,
            "audio_s": len(pcm) / 32000.0, "pcm": pcm, "aligned": bool(st.alignment()[0])}


async def _ws_one(text: str, model: str, voice_id: str) -> dict:
    import websockets

    url = (f"wss://api.elevenlabs.io/v1/text-to-dialogue/stream-input?model_id={model}"
           "&output_format=pcm_16000&sync_alignment=true")
    t_open = time.perf_counter()
    out = {"error": None, "pcm": b"", "keys": set()}
    try:
        async with websockets.connect(url, additional_headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                                      open_timeout=10, max_size=None) as ws:
            t_conn = time.perf_counter()
            await ws.send(json.dumps({"voices": [voice_id]}))
            t_send = time.perf_counter()
            await ws.send(json.dumps({"inputs": [{"text": text, "voice_id": voice_id, "new_turn": True}],
                                      "flush": True}))
            await ws.send(json.dumps({"close_socket": True}))
            first = None
            buf = bytearray()
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=30)
                except websockets.ConnectionClosed:
                    break
                msg = json.loads(raw)
                out["keys"] |= set(msg)
                if msg.get("error"):
                    out["error"] = str(msg.get("error"))[:300]
                    break
                a = msg.get("audio")
                if a:
                    if first is None:
                        first = time.perf_counter()
                    buf.extend(base64.b64decode(a))
                if msg.get("is_final") or msg.get("isFinal"):
                    break
            t_end = time.perf_counter()
            out.update(pcm=bytes(buf), connect_ms=(t_conn - t_open) * 1000,
                       first_audio_ms=(first - t_send) * 1000 if first else None,
                       cold_first_audio_ms=(first - t_open) * 1000 if first else None,
                       total_ms=(t_end - t_send) * 1000)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"[:300]
    out["keys"] = sorted(out["keys"])
    out["audio_s"] = len(out["pcm"]) / 32000.0
    return out


def ws_one(text: str, model: str, voice_id: str, seed: int) -> dict:
    return asyncio.run(_ws_one(text, model, voice_id))


def chars_used() -> int | None:
    try:
        from tau2.desktop.tts import ElevenLabsTTSBackend

        return int(ElevenLabsTTSBackend()._get_client().user.subscription.get().character_count)
    except Exception:  # noqa: BLE001
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["probe", "run"])
    ap.add_argument("--paths", default="plain,ttd_ws")
    ap.add_argument("--models", default="eleven_v4_turbo,eleven_v3_conversational,eleven_v3")
    ap.add_argument("--lines", default="")
    a = ap.parse_args()
    voice_id = _env()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    RESULTS.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS / f"bench_{a.mode}_{stamp}.jsonl"
    idx = [int(x) for x in a.lines.split(",") if x] or (list(range(1)) if a.mode == "probe" else list(range(len(LINES))))
    c0 = chars_used()
    rows = []
    for path in a.paths.split(","):
        fn = plain_one if path == "plain" else ws_one
        for model in a.models.split(","):
            for i in idx:
                text, tag, kind = LINES[i]
                r = fn(text, model, voice_id, 1000 + i)
                pcm = r.pop("pcm")
                if pcm:
                    _save(CLIPS / path / model / f"{i + 1:02d}.wav", pcm)
                row = {"path": path, "model": model, "line": i + 1, "text": text, "tag": tag, "tag_kind": kind,
                       "chars": len(text), **r}
                rows.append(row)
                print(json.dumps({k: (round(v, 1) if isinstance(v, float) else v) for k, v in row.items()
                                  if k not in ("text",)}), flush=True)
                with out_path.open("a") as f:
                    f.write(json.dumps(row) + "\n")
    c1 = chars_used()
    summ = {"chars_before": c0, "chars_after": c1, "chars_billed_by_account": (c1 - c0) if c0 is not None and c1 is not None else None,
            "chars_sent": sum(r["chars"] for r in rows)}
    for (p, m) in sorted({(r["path"], r["model"]) for r in rows}):
        fa = [r["first_audio_ms"] for r in rows if r["path"] == p and r["model"] == m and r.get("first_audio_ms")]
        ok = sum(1 for r in rows if r["path"] == p and r["model"] == m and not r.get("error") and r["audio_s"] > 0)
        summ[f"{p}/{m}"] = {"ok": ok, "n": sum(1 for r in rows if r["path"] == p and r["model"] == m),
                            "first_audio_ms_median": round(statistics.median(fa), 1) if fa else None,
                            "first_audio_ms_p90": round(sorted(fa)[int(0.9 * (len(fa) - 1))], 1) if fa else None}
    print(json.dumps(summ, indent=1))
    with out_path.open("a") as f:
        f.write(json.dumps({"summary": summ}) + "\n")


if __name__ == "__main__":
    main()
