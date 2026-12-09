# records the scripted agent greeting once per agent voice (tau2.opening, scripted mode)
"""Record "Hi! How can I help you today?" in each agent's own voice, for the scripted agent opening.

Plain version: the call no longer waits for the agent to decide to greet. The harness plays the greeting the agent
recorded once, in its own voice, the moment the call starts. This script makes those recordings: one short real
session (or one TTS request) per voice, asking the model to say exactly the line, then trims the silence at both ends
and normalises the level. Billed, a few US cents in all; run it only with the project's go-ahead.

 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s \
 harness/duplex_user/tools/record_agent_greetings.py --out harness/assets/agent_greetings [--only gpt_live_marin]

Keys are read from the env files named with ``--env-file`` (the harness.env.calcworld, var/keys/openai_live.env,
var/keys/openrouter.env); a value is never printed. Each voice writes ``<key>.wav`` (24 kHz mono PCM16, trimmed,
RMS normalised) and ``<key>.json`` (model, voice, transcript the model reported, timings, usage, USD estimate). The
voices and their settings are the ones the live bridges and the world configs use (PROVENANCE.md there).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import http.client
import json
import os
import re
import sys
import time
import urllib.parse
import wave
from pathlib import Path

import numpy as np

HARNESS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HARNESS / "src"))
from tau2.opening import DEFAULT_TEXT, instruction_line  # noqa: E402

RATE = 24000
BASE_PROMPT = "You are a friendly voice assistant answering a phone call."
INSTRUCTION = BASE_PROMPT + "\n\n" + instruction_line(DEFAULT_TEXT)
GEMINI_URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
LIVE_URL = "wss://api.openai.com/v1/live/sessions"
FISH_VOICES_DIR = Path("baselines/fish_drama3/voices")
TARGET_RMS_DBFS = -20.0
PEAK_LIMIT_DBFS = -1.0


def load_env(paths: list[str]) -> None:
    for p in paths:
        for line in Path(p).expanduser().read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def resample(pcm: bytes, src: int, dst: int) -> bytes:
    if src == dst or not pcm:
        return pcm
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    n = int(round(len(x) * dst / src))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


# ------------------------------------------------------------------ one recorder per voice
async def rec_gemini(voice: str = "Kore", model: str = "gemini-3.8-live") -> dict:
    """Gemini Live: the setup with the instruction line, then the harness kickoff (prompted opening, AGENT_OPENING.md)."""
    from websockets.asyncio.client import connect

    key = os.environ["GEMINI_API_KEY"]
    setup = {"setup": {"model": f"models/{model}",
                       "generationConfig": {"responseModalities": ["AUDIO"],
                                            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}},
                       "systemInstruction": {"parts": [{"text": INSTRUCTION}]},
                       "outputAudioTranscription": {}}}
    pcm, text, usage, t0 = bytearray(), [], None, time.monotonic()
    first = None
    async with connect(f"{GEMINI_URL}?key={key}", max_size=32 << 20) as ws:
        await ws.send(json.dumps(setup))
        while "setupComplete" not in json.loads(await asyncio.wait_for(ws.recv(), 20)):
            pass
        t_kick = time.monotonic()
        await ws.send(json.dumps({"realtimeInput": {"text": "(The call has connected.)"}}))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
            usage = msg.get("usageMetadata") or usage
            sc = msg.get("serverContent") or {}
            for p in (sc.get("modelTurn") or {}).get("parts") or []:
                d = (p.get("inlineData") or {}).get("data")
                if d:
                    first = first or time.monotonic()
                    pcm += base64.b64decode(d)
            if (sc.get("outputTranscription") or {}).get("text"):
                text.append(sc["outputTranscription"]["text"])
            if sc.get("turnComplete"):
                break
    usd = None
    if usage:  # Gemini 3.8 Live list prices (computeruseworld prices.gemini_live): text in 0.75, audio out 12.00 per Mtok
        usd = (usage.get("promptTokenCount", 0) * 0.75 + usage.get("responseTokenCount", 0) * 12.0) / 1e6
    return {"pcm": bytes(pcm), "rate": RATE, "transcript": "".join(text), "model": model, "voice": voice,
            "first_audio_s": None if first is None else round(first - t_kick, 3), "session_s": round(time.monotonic() - t0, 2),
            "usage": usage, "usd_est": usd, "how": "Gemini Live session: setup with the instruction line, then the kickoff text"}


async def rec_gpt_live(voice: str = "marin", model: str = "gpt-live-1") -> dict:
    """OpenAI Live: session.start with the instruction line and silence streamed in; the model greets on its own."""
    from websockets.asyncio.client import connect

    key = os.environ["S2S_OPENAI_LIVE_API_KEY"]
    start = {"type": "session.start", "session": {"model": model, "instructions": INSTRUCTION,
                                                  "audio": {"format": {"type": "audio/pcm", "rate": RATE}, "output": {"voice": voice}}}}
    pcm, text, usage, first, last = bytearray(), [], None, None, None
    t0 = time.monotonic()
    silence = base64.b64encode(b"\x00" * (RATE // 10 * 2)).decode("ascii")
    async with connect(LIVE_URL, additional_headers={"Authorization": f"Bearer {key}"}, max_size=32 << 20) as ws:
        await ws.send(json.dumps(start))
        while json.loads(await asyncio.wait_for(ws.recv(), 20)).get("type") != "session.started":
            pass
        t_start = time.monotonic()

        async def feed():
            while True:
                await ws.send(json.dumps({"type": "session.input_audio.append", "audio": silence}))
                await asyncio.sleep(0.1)

        feeder = asyncio.create_task(feed())
        try:
            while time.monotonic() - t_start < 15:
                try:
                    ev = json.loads(await asyncio.wait_for(ws.recv(), 0.3))
                except asyncio.TimeoutError:
                    ev = {}
                t = ev.get("type")
                if t == "session.output_audio.delta":
                    b = base64.b64decode(ev.get("delta") or "")
                    if b:
                        pcm += b
                        first = first or time.monotonic()
                        if np.abs(np.frombuffer(b, dtype="<i2")).max(initial=0) > 300:
                            last = time.monotonic()
                elif t == "session.output_transcript.delta":
                    text.append(ev.get("delta") or "")
                    last = time.monotonic()
                if first and last and time.monotonic() - last > 1.2:
                    break
        finally:
            feeder.cancel()
        await ws.send(json.dumps({"type": "session.close"}))
        try:
            while True:
                ev = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if ev.get("type") == "session.closed":
                    usage = ev.get("usage")
                    break
        except (asyncio.TimeoutError, Exception):
            pass
    secs = float((usage or {}).get("seconds") or (time.monotonic() - t0))
    return {"pcm": bytes(pcm), "rate": RATE, "transcript": "".join(text), "model": model, "voice": voice,
            "first_audio_s": None if first is None else round(first - t_start, 3), "session_s": round(time.monotonic() - t0, 2),
            "usage": usage, "usd_est": round(secs * 0.8333 / 1000, 5),
            "how": "OpenAI Live session (no delegation): session.start with the instruction line, silence streamed in, "
                   "the model greets on its own; session.close after the greeting"}


async def rec_gpt_realtime(voice: str = "marin", deployment: str = "gpt-realtime-2.1") -> dict:
    """Azure OpenAI Realtime (as bridge 8781): session.update with the instruction line, then response.create."""
    from websockets.asyncio.client import connect

    base = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")
    scheme, _, rest = base.rpartition("://")
    url = "wss://" + rest + f"/openai/v1/realtime?model={deployment}"
    sess = {"type": "session.update", "session": {
        "type": "realtime", "instructions": INSTRUCTION, "output_modalities": ["audio"],
        "audio": {"input": {"format": {"type": "audio/pcm", "rate": RATE}, "turn_detection": None},
                  "output": {"format": {"type": "audio/pcm", "rate": RATE}, "voice": voice}}}}
    pcm, text, usage, first = bytearray(), [], None, None
    t0 = time.monotonic()
    async with connect(url, additional_headers={"api-key": os.environ["AZURE_OPENAI_API_KEY"]}, max_size=32 << 20) as ws:
        await ws.send(json.dumps(sess))
        while True:
            ev = json.loads(await asyncio.wait_for(ws.recv(), 20))
            if ev.get("type") == "error":
                raise RuntimeError(json.dumps(ev.get("error"))[:400])
            if ev.get("type") == "session.updated":
                break
        t_req = time.monotonic()
        await ws.send(json.dumps({"type": "response.create"}))
        while True:
            ev = json.loads(await asyncio.wait_for(ws.recv(), 20))
            t = ev.get("type")
            if t in ("response.output_audio.delta", "response.audio.delta"):
                first = first or time.monotonic()
                pcm += base64.b64decode(ev.get("delta") or "")
            elif t in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
                text.append(ev.get("delta") or "")
            elif t == "error":
                raise RuntimeError(json.dumps(ev.get("error"))[:400])
            elif t == "response.done":
                usage = (ev.get("response") or {}).get("usage")
                break
    usd = None
    if usage:  # gpt-realtime list prices per Mtok: text in 4, audio out 64, text out 16
        o = usage.get("output_token_details") or {}
        usd = (usage.get("input_tokens", 0) * 4 + o.get("audio_tokens", 0) * 64 + o.get("text_tokens", 0) * 16) / 1e6
    return {"pcm": bytes(pcm), "rate": RATE, "transcript": "".join(text), "model": deployment, "voice": voice,
            "first_audio_s": None if first is None else round(first - t_req, 3), "session_s": round(time.monotonic() - t0, 2),
            "usage": usage, "usd_est": usd,
            "how": "Azure OpenAI Realtime session: session.update with the instruction line, then response.create"}


def _https(host: str, path: str, body: dict, headers: dict) -> tuple[bytes, dict]:
    c = http.client.HTTPSConnection(host, timeout=60)
    try:
        c.request("POST", path, body=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
        r = c.getresponse()
        data = r.read()
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status} from {host}: {data[:200]!r}")
        return data, {k.lower(): v for k, v in r.getheaders()}
    finally:
        c.close()


def rec_fish_openrouter(ref_voice: str = "synthetic_female_adult") -> dict:
    """Fish Audio Drama 3 through OpenRouter, cloned from A1's reference clip (A1's hosted voice, A1_VOICE=fish_openrouter)."""
    wav, txt = FISH_VOICES_DIR / f"{ref_voice}.wav", FISH_VOICES_DIR / f"{ref_voice}.txt"
    refs = [{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64," + base64.b64encode(wav.read_bytes()).decode("ascii")}}]
    if txt.is_file():
        refs.append({"type": "text", "text": txt.read_text(encoding="utf-8").strip()})
    t0 = time.monotonic()
    data, h = _https("openrouter.ai", "/api/v1/audio/speech",
                     {"model": "fish-audio/drama-3", "input": DEFAULT_TEXT, "response_format": "pcm", "input_references": refs},
                     {"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"})
    m = re.search(r"rate=(\d+)", h.get("content-type", ""))
    sr = int(h.get("x-sample-rate") or (m.group(1) if m else 44100))
    pcm = resample(data[: len(data) - len(data) % 2], sr, RATE)
    return {"pcm": pcm, "rate": RATE, "transcript": DEFAULT_TEXT, "model": "fish-audio/drama-3 (OpenRouter)",
            "voice": f"reference clip {ref_voice}", "source_rate": sr, "session_s": round(time.monotonic() - t0, 2),
            "usage": {"characters": len(DEFAULT_TEXT)}, "usd_est": len(DEFAULT_TEXT) * 2e-6,
            "how": "one OpenRouter /audio/speech request with the line as input (TTS: the words are the input text)"}


def rec_elevenlabs(voice_id: str = "EXAVITQu4vr4xnSDxMaL", model: str = "eleven_v3") -> dict:
    """ElevenLabs, A2's voice (bridge 8775: eleven_v3, stock voice Sarah)."""
    t0 = time.monotonic()
    data, _ = _https("api.elevenlabs.io", f"/v1/text-to-speech/{urllib.parse.quote(voice_id)}/stream?output_format=pcm_24000",
                     {"text": DEFAULT_TEXT, "model_id": model},
                     {"Accept": "audio/pcm", "xi-api-key": os.environ["ELEVENLABS_API_KEY"]})
    return {"pcm": data[: len(data) - len(data) % 2], "rate": RATE, "transcript": DEFAULT_TEXT, "model": model,
            "voice": f"{_EL_NAMES.get(voice_id, 'voice')} ({voice_id})", "session_s": round(time.monotonic() - t0, 2),
            "usage": {"characters": len(DEFAULT_TEXT)}, "usd_est": len(DEFAULT_TEXT) * (4e-5 if model == "eleven_v4_turbo" else 1e-4),
            "how": "one ElevenLabs text-to-speech stream request with the line as input (TTS: the words are the input text)"}


_EL_NAMES = {"EXAVITQu4vr4xnSDxMaL": "Sarah", "bIHbv24MWmeRgasZH58o": "Will"}


def rec_elevenlabs_will() -> dict:
    """The voice policy: A2's new voice, Will (bIHbv24MWmeRgasZH58o, young American man), on
 eleven_v4_turbo (A2's new TTS model), the same words; tau2.user.voices.AGENT_VOICES bars Will from background use."""
    return rec_elevenlabs("bIHbv24MWmeRgasZH58o", "eleven_v4_turbo")


RECORDERS = {
    "gemini_live_kore": lambda: asyncio.run(rec_gemini()),
    "gpt_live_marin": lambda: asyncio.run(rec_gpt_live()),
    "gpt_realtime_marin": lambda: asyncio.run(rec_gpt_realtime()),
    "cascade_a1_fish": rec_fish_openrouter,
    "cascade_a2_sarah": rec_elevenlabs,
    "cascade_a2_will": rec_elevenlabs_will,  # voice policy: A2's voice from now on
}


# ------------------------------------------------------------------ trim and normalise
def finish(pcm: bytes, rate: int = RATE, floor_dbfs: float = -45.0, pad_s: float = 0.03) -> tuple[bytes, dict]:
    """Trim leading and trailing audio below ``floor_dbfs`` (10 ms windows), keep ``pad_s`` at both ends, then scale to
 ``TARGET_RMS_DBFS`` RMS over the voiced part with the peak held at or below ``PEAK_LIMIT_DBFS``."""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0
    win = rate // 100
    n = len(x) // win
    if n == 0:
        raise ValueError("no audio")
    rms = np.sqrt(np.mean(x[: n * win].reshape(n, win) ** 2, axis=1) + 1e-12)
    loud = np.where(20 * np.log10(rms) > floor_dbfs)[0]
    if len(loud) == 0:
        raise ValueError("only silence")
    pad = int(pad_s * rate)
    a, b = max(0, loud[0] * win - pad), min(len(x), (loud[-1] + 1) * win + pad)
    y = x[a:b]
    voiced = np.sqrt(np.mean(np.concatenate([x[i * win:(i + 1) * win] for i in loud]) ** 2))
    gain = 10 ** (TARGET_RMS_DBFS / 20) / max(voiced, 1e-9)
    peak = np.abs(y).max() * gain
    if peak > 10 ** (PEAK_LIMIT_DBFS / 20):
        gain *= 10 ** (PEAK_LIMIT_DBFS / 20) / peak
    fade = min(int(0.01 * rate), len(y) // 4)
    out = y * gain
    if fade:
        ramp = np.linspace(0.0, 1.0, fade)
        out[:fade] *= ramp
        out[-fade:] *= ramp[::-1]
    info = {"raw_s": round(len(x) / rate, 3), "trim_start_s": round(a / rate, 3), "trim_end_s": round(b / rate, 3),
            "duration_s": round(len(out) / rate, 3), "gain_db": round(20 * np.log10(gain), 2),
            "peak_dbfs": round(20 * np.log10(max(np.abs(out).max(), 1e-9)), 2)}
    return np.clip(np.round(out * 32767), -32768, 32767).astype("<i2").tobytes(), info


def write_wav(path: Path, pcm: bytes, rate: int = RATE) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--raw", default=None, help="also keep the untrimmed audio here")
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--env-file", action="append", default=[])
    a = ap.parse_args()
    load_env(a.env_file)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    total = 0.0
    for key, fn in RECORDERS.items():
        if a.only and key not in a.only:
            continue
        t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            r = fn()
        except Exception as e:  # one voice failing does not stop the others; that agent stays prompted
            print(f"{key}: FAILED {type(e).__name__}: {str(e)[:300]}")
            continue
        raw = r.pop("pcm")
        if a.raw:
            Path(a.raw).mkdir(parents=True, exist_ok=True)
            write_wav(Path(a.raw) / f"{key}_raw.wav", raw, r["rate"])
        pcm, info = finish(raw, r["rate"])
        write_wav(out / f"{key}.wav", pcm)
        import hashlib

        meta = {"key": key, "recorded_utc": t, "text": DEFAULT_TEXT, **r, **info,
                "sha256": hashlib.sha256(pcm).hexdigest(), "instruction": INSTRUCTION if "session" in r["how"] else None}
        (out / f"{key}.json").write_text(json.dumps(meta, indent=1, default=str) + "\n", encoding="utf-8")
        total += float(r.get("usd_est") or 0.0)
        print(f"{key}: {info['duration_s']} s, transcript {r['transcript']!r}, first audio {r.get('first_audio_s')}, "
              f"usd {r.get('usd_est')}")
    print(f"total usd estimate {total:.5f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
