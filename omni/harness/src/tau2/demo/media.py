# the demo page's screen video with both voices, voice tracks and waveform envelopes, from one call record
"""Media of one call: both voices laid at their episode times and levelled (``build_audio``), the screen captures
cut into a video with the mixed audio (``build_video``). ffmpeg comes from ``find_ffmpeg``: an explicit path, else
``$DWO_FFMPEG``, else ``ffmpeg`` on PATH."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

from tau2.demo.record import Episode, frame_timeline

__all__ = [
    "FFMPEG_ENV",
    "SR",
    "VIDEO_FPS",
    "VIDEO_W",
    "VIDEO_H",
    "find_ffmpeg",
    "run",
    "build_audio",
    "build_video",
]

FFMPEG_ENV = "DWO_FFMPEG"
SR = 48000  # output audio rate
VIDEO_FPS = (
    5  # screen captures arrive every 0.5 s or slower; 5 fps holds them exactly enough
)
VIDEO_W, VIDEO_H = 1920, 1080
TARGET_ACTIVE_DBFS = -20.0  # speech level of each voice before mixing
CEILING_DBFS = -1.0  # no sample of the mix goes above this
ENV_HZ = 20  # waveform strip resolution


def find_ffmpeg(explicit: Optional[str] = None) -> Optional[str]:
    """The ffmpeg binary: ``explicit``, else ``$DWO_FFMPEG``, else the one on PATH; None when there is none."""
    for cand in (explicit, os.environ.get(FFMPEG_ENV)):
        if cand:
            return cand
    return shutil.which("ffmpeg")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(
            "command failed (%d): %s\n%s"
            % (
                p.returncode,
                " ".join(cmd[:6]),
                p.stderr.decode(errors="replace")[-2000:],
            )
        )
    return p


def _decode_48k(ff: str, d: Path, stem: str, sr_in: int) -> np.ndarray:
    wav = d / "audio" / (stem + ".wav")
    pcm = d / "audio" / (stem + ".pcm")
    if wav.exists():
        cmd = [ff, "-v", "error", "-i", str(wav)]
    elif pcm.exists():
        cmd = [
            ff,
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(sr_in),
            "-ac",
            "1",
            "-i",
            str(pcm),
        ]
    else:
        return np.zeros(0, dtype=np.float32)
    cmd += ["-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(run(cmd).stdout, dtype="<f4").astype(np.float32)


def _place(
    ep: Episode,
    sig: np.ndarray,
    channel: str,
    ratio: int,
    n_out: int,
    tol_s: float = 0.03,
    by_signal: bool = False,
) -> np.ndarray:
    """Lay each tick's chunk at its episode time; small jitter is absorbed so the voice stays continuous.
 ``by_signal`` (): skip a tick only when its own samples are silent, not when the row's voice was (the
 agent-input track carries the room in ticks where the user said nothing)."""
    canvas = np.zeros(n_out, dtype=np.float32)
    cursor: Optional[int] = None
    for r in ep.rows.get(channel) or []:
        t0, _ = ep._row_t(r, channel)
        if t0 is None:
            continue
        a, n = int(r["sample_start"]) * ratio, int(r["n_samples"]) * ratio
        tgt = int(round(t0 * SR))
        if cursor is not None and abs(tgt - cursor) <= tol_s * SR:
            tgt = cursor
        cursor = tgt + n
        seg = sig[a : a + n]
        if (not np.any(seg)) if by_signal else (not r.get("n_nonzero")):
            continue
        lo, hi = max(0, tgt), min(n_out, tgt + len(seg))
        if hi > lo:
            canvas[lo:hi] += seg[lo - tgt : hi - tgt]
    return canvas


def _active_rms(x: np.ndarray) -> float:
    fr = int(0.05 * SR)
    n = len(x) // fr
    if n == 0:
        return 0.0
    e = np.sqrt((x[: n * fr].reshape(n, fr).astype(np.float64) ** 2).mean(1))
    if e.max() <= 1e-6:
        return 0.0
    act = e[e > max(1e-4, e.max() * 10 ** (-30 / 20))]
    return float(np.sqrt((act**2).mean())) if len(act) else 0.0


def _limiter(x: np.ndarray, ceiling_db: float = CEILING_DBFS) -> np.ndarray:
    ceil = 10 ** (ceiling_db / 20)
    if len(x) == 0 or np.abs(x).max() <= ceil:
        return x
    blk = int(0.005 * SR)
    n = int(math.ceil(len(x) / blk))
    pad = np.zeros(n * blk, dtype=np.float32)
    pad[: len(x)] = np.abs(x)
    pk = pad.reshape(n, blk).max(1)
    g = np.minimum(1.0, ceil / np.maximum(pk, 1e-9))
    k = 4  # look 20 ms each side so the gain is down before the peak arrives
    gp = np.pad(g, (k, k), constant_values=1.0)
    gm = np.min(np.stack([gp[i : i + n] for i in range(2 * k + 1)]), 0)
    gs = np.convolve(np.pad(gm, (2, 2), mode="edge"), np.ones(5) / 5, mode="valid")
    gs = np.minimum(gs, 1.0)
    y = x * np.repeat(gs, blk)[: len(x)]
    return np.clip(y, -ceil, ceil)


def _envelope(x: np.ndarray) -> list[int]:
    """Peak envelope at ENV_HZ, 0 to 100, scaled to the voice's own loud speech (99th percentile)."""
    fr = SR // ENV_HZ
    n = len(x) // fr
    if n == 0:
        return []
    e = np.abs(x[: n * fr]).reshape(n, fr).max(1)
    ref = float(np.percentile(e[e > 1e-4], 99)) if np.any(e > 1e-4) else 1.0
    return [int(v) for v in np.clip(np.round(e / max(ref, 1e-6) * 100), 0, 100)]


def _write_wav(path: Path, x: np.ndarray) -> None:
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def _db(x: float) -> Optional[float]:
    return round(20 * math.log10(x), 1) if x and x > 0 else None


def _window_rms(x: np.ndarray, spans: list[tuple[float, float]]) -> Optional[float]:
    parts = [x[int(a * SR) : int(b * SR)] for a, b in spans if b > a]
    parts = [p for p in parts if len(p)]
    if not parts:
        return None
    y = np.concatenate(parts).astype(np.float64)
    return _db(float(np.sqrt((y**2).mean())))


def build_audio(
    ep: Episode, ff: str, dur: float, build: Path, out_dir: Path, turns: list[dict]
) -> dict:
    """Both voices at their episode times, each levelled, then mixed under a limiter. Writes ``audio/user.m4a`` and
 ``audio/agent.m4a`` into ``out_dir`` and the mix as ``mix.wav`` into ``build``; returns the files, the waveform
 envelopes (``env``) and the levels."""
    n_out = int(math.ceil(dur * SR))
    # the user channel is what the agent received when the record has it (the voice plus the
    # lab room: agent_input_16k, or agent_input_16k_rebuilt for calls made before it was recorded); same samples as user_16k
    user_stem = next((s for s in ("agent_input_16k", "agent_input_16k_rebuilt")
                      if (ep.d / "audio" / (s + ".wav")).exists()), "user_16k")
    u = _place(ep, _decode_48k(ff, ep.d, user_stem, 16000), "user_16k", 3, n_out, by_signal=user_stem != "user_16k")
    # the "Added audio" row: everything the harness added (added_16k, or *_rebuilt), and the user
    # row's waveform from the voice alone, so the TV never reads as the user
    added_stem = next((s for s in ("added_16k", "added_16k_rebuilt") if (ep.d / "audio" / (s + ".wav")).exists()), None)
    ad = (_place(ep, _decode_48k(ff, ep.d, added_stem, 16000), "user_16k", 3, n_out, by_signal=True)
          if added_stem else None)
    voice = (u if user_stem == "user_16k"
             else _place(ep, _decode_48k(ff, ep.d, "user_16k", 16000), "user_16k", 3, n_out))
    a = _place(
        ep,
        _decode_48k(ff, ep.d, "agent_played_24k", 24000),
        "agent_played_24k",
        2,
        n_out,
    )
    target = 10 ** (TARGET_ACTIVE_DBFS / 20)
    gains = {}
    for name, x in (("user", u), ("agent", a)):
        rms = _active_rms(x)
        gains[name] = float(min(30.0, max(0.05, target / rms))) if rms > 0 else 1.0
    u *= gains["user"]
    a *= gains["agent"]
    mix = _limiter(u + a)
    (out_dir / "audio").mkdir(exist_ok=True)
    files = {}
    for name, x in (("user", _limiter(u)), ("agent", _limiter(a)), ("mix", mix)):
        wp = build / ("%s.wav" % name)
        _write_wav(wp, x)
        if name != "mix":
            dst = out_dir / "audio" / ("%s.m4a" % name)
            run(
                [
                    ff,
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(wp),
                    "-c:a",
                    "aac",
                    "-b:a",
                    "96k",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
            files[name] = "audio/%s.m4a" % name
    us = [(t["start"], t["end"]) for t in turns if t["speaker"] == "user"]
    ag = [(t["start"], t["end"]) for t in turns if t["speaker"] == "agent"]
    return dict(
        files=files,
        mix_wav=str(build / "mix.wav"),
        env=dict(hz=ENV_HZ, user=_envelope(voice), agent=_envelope(a),  # each envelope is scaled to its own peak
                 **({"added": _envelope(ad)} if ad is not None and np.any(ad) else {})),
        added_source=added_stem,  # the track the "Added audio" row is drawn from
        gain_db={k: _db(v) for k, v in gains.items()},
        user_source=user_stem,  # which track the user channel is: agent_input_16k* means voice plus room
        peak_dbfs=_db(float(np.abs(mix).max())) if len(mix) else None,
        mix_rms_in_user_turns_dbfs=_window_rms(mix, us),
        mix_rms_in_agent_turns_dbfs=_window_rms(mix, ag),
        target_active_dbfs=TARGET_ACTIVE_DBFS,
        ceiling_dbfs=CEILING_DBFS,
    )


def _norm_frame(src: Path, build: Path) -> Path:
    with Image.open(src) as im:
        if im.size == (VIDEO_W, VIDEO_H) and im.mode == "RGB":
            return src
        dst = build / "norm" / (src.parent.name + "_" + src.name)
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            im.convert("RGB").resize((VIDEO_W, VIDEO_H), Image.LANCZOS).save(
                dst, quality=92
            )
        return dst


def build_video(
    ep: Episode, ff: str, dur: float, build: Path, out_dir: Path, mix_wav: str
) -> dict:
    """``episode.mp4`` from the captures (each shown until the next) with the mixed audio, and ``poster.jpg`` (the
 first frame). Raises RuntimeError when no capture has an image on disk."""
    tl = frame_timeline(ep)
    if not tl:
        raise RuntimeError("no captured frames with an image on disk")
    before = [x for x in tl if x[0] <= 0]
    segs: list[list] = [[0.0, (before[-1] if before else tl[0])[1]]]
    for t, p in tl:
        if 0 < t < dur:
            if p == segs[-1][1]:
                continue
            segs.append([t, p])
    lines = ["ffconcat version 1.0"]
    for i, (t, p) in enumerate(segs):
        t_next = segs[i + 1][0] if i + 1 < len(segs) else dur
        q = str(_norm_frame(p, build)).replace("'", "'\\''")
        lines += ["file '%s'" % q, "duration %.4f" % max(0.001, t_next - t)]
    lines.append(
        "file '%s'" % str(_norm_frame(segs[-1][1], build)).replace("'", "'\\''")
    )
    concat = build / "frames.ffconcat"
    concat.write_text("\n".join(lines) + "\n")
    mp4 = out_dir / "episode.mp4"
    vf = (
        "scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=white,fps=%d,format=yuv420p"
        % (VIDEO_W, VIDEO_H, VIDEO_W, VIDEO_H, VIDEO_FPS)
    )
    run(
        [
            ff,
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat),
            "-i",
            mix_wav,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "23",
            "-tune",
            "stillimage",
            "-g",
            str(VIDEO_FPS),
            "-keyint_min",
            str(VIDEO_FPS),
            "-sc_threshold",
            "0",
            "-force_key_frames",
            "expr:gte(t,n_forced*1)",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ar",
            str(SR),
            "-ac",
            "1",
            "-t",
            "%.3f" % dur,
            "-movflags",
            "+faststart",
            str(mp4),
        ]
    )
    with Image.open(segs[0][1]) as im:
        im.convert("RGB").resize((1280, 720), Image.LANCZOS).save(
            out_dir / "poster.jpg", quality=85
        )
    n_full = sum(1 for _, p in tl if p.parent.name == "keyframes")
    return dict(
        file="episode.mp4",
        poster="poster.jpg",
        n_captures=len(ep.frames),
        n_with_image=len(tl),
        n_full_res=n_full,
        n_segments=len(segs),
        fps=VIDEO_FPS,
        keyframe_s=1.0,
        width=VIDEO_W,
        height=VIDEO_H,
    )
