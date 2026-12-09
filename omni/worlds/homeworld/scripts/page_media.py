# Smart home world call-page media: the smooth walk video, both voices and the poster, shared by make_viewer_page.py
"""Media helpers of the Smart home world call page: find the offline render of the walk, mix the user's and the
assistant's voices (and the room's sounds) into one track, build the page video, probe it, cut a poster. No billed calls.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw

from tau2.demo import fnum, jlines, jload
from tau2.demo import find_ffmpeg as kit_find_ffmpeg
from tau2.demo.media import run
from tau2.worlds import activate, load_world

WORLD = load_world(Path(__file__).resolve().parents[1])
activate(WORLD)

from homeworld.sim.world_paths import machine_path  # noqa: E402

VIDEO_FPS = 24
VIDEO_W, VIDEO_H = 1280, 720
VIDEO_CRF = 18
AUDIO_SR = 48000


def replay_dir(record: Path) -> Path:
    """Where ``scripts/render_replay.py`` writes a call's replay: ``<call>/replay/`` beside a ``record/`` folder (a record
    is never edited); for any other folder, ``replay/`` inside it."""
    record = Path(record)
    return (record.parent if record.name == "record" else record) / "replay"


def record_file(root: Path, name: str) -> Path:
    return Path(root) / name


def replay_mp4(run_dir: Path) -> Path:
    """The call's replay (scripts/render_replay.py): ``<call>/replay/replay.mp4`` beside the record; records replayed
    before keep theirs inside the record. Frame i is at t0 + i / fps (``replay_frames.json`` beside it)."""
    new = replay_dir(run_dir) / "replay.mp4"
    old = Path(run_dir) / "replay.mp4"
    return new if new.exists() or not old.exists() else old


def find_render(run_dir: Path, given: Optional[Path] = None) -> Optional[dict]:
    """The offline 24 fps render of the walk: {kind: frames, frames: [(t, path)]} or {kind: mp4, mp4: path}, with its source.
    Looked for in ``given``, then the call's replay (``replay_mp4``), then ``RUN/render``, ``RUN/render24``,
    ``RUN/video24``. Frames are the images in the directory (or its ``frames/``), in name order; times come from
    ``timestamps.txt`` (one per line, in frame order), ``timestamps.json`` (a list of numbers or of {t, file}) or
    ``frames.jsonl`` ({t, path or file}); with none, 24 fps from 0."""
    mp4 = Path(given) if (given and Path(given).suffix.lower() == ".mp4") else (None if given else replay_mp4(run_dir))
    if mp4 is not None and mp4.exists():
        meta = jload(mp4.with_name("replay_frames.json")) or {}
        return dict(kind="mp4", mp4=mp4, t0=fnum(meta.get("t0")) or 0.0, fps=fnum(meta.get("fps")), n=meta.get("n_frames"), dir=str(mp4.parent))
    cands = [Path(given)] if given else [run_dir / n for n in ("render", "render24", "video24")]
    for d in cands:
        if not d.is_dir():
            continue
        fdir = d / "frames" if (d / "frames").is_dir() else d
        imgs = sorted(p for p in fdir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
        times: Optional[list] = None
        pairs: list[tuple[float, Path]] = []
        if (d / "frames.jsonl").exists():
            for r in jlines(d / "frames.jsonl"):
                p = r.get("path") or r.get("file")
                if p is not None and fnum(r.get("t")) is not None:
                    q = Path(p) if Path(p).is_absolute() else ((d / p) if (d / p).exists() else fdir / Path(p).name)
                    pairs.append((fnum(r["t"]), q))
        elif (d / "timestamps.json").exists():
            js = jload(d / "timestamps.json")
            if isinstance(js, list) and js and isinstance(js[0], dict):
                pairs = [(fnum(r.get("t")), fdir / Path(str(r.get("file") or r.get("path"))).name) for r in js if fnum(r.get("t")) is not None]
            elif isinstance(js, list):
                times = [fnum(x) for x in js]
        elif (d / "timestamps.txt").exists():
            times = [fnum(x) for x in (d / "timestamps.txt").read_text().split()]
        if not pairs and imgs:
            if times is None:
                times = [i / VIDEO_FPS for i in range(len(imgs))]
            if len(times) != len(imgs) or any(x is None for x in times):
                raise RuntimeError("render dir %s: %d frames but %d timestamps" % (d, len(imgs), len(times)))
            pairs = list(zip(times, imgs))
        pairs = sorted((t, p) for t, p in pairs if p.exists())
        if pairs:
            return dict(kind="frames", frames=pairs, dir=str(d), n=len(pairs))
        mp4s = sorted(d.glob("*.mp4"))
        if mp4s:
            return dict(kind="mp4", mp4=mp4s[0], dir=str(d))
    return None


def _decode(ff: str, wav: Path) -> Optional["Any"]:
    import numpy as np

    if not wav.exists():
        return None
    p = subprocess.run([ff, "-v", "error", "-i", str(wav), "-ac", "1", "-ar", str(AUDIO_SR), "-f", "f32le", "-"], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("could not decode %s: %s" % (wav, p.stderr[-300:]))
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def build_audio(run_dir: Path, ff: str, dur: float, build: Path, offset_s: float = 0.0) -> dict:
    """Both voices on the call clock, each levelled to the same speech loudness, summed under a soft limiter, plus a
    20 Hz envelope of each for the waveform strip. ``offset_s`` is the call time of sample 0 (setup.json audio_offset_s)."""
    import numpy as np

    n = int(round(dur * AUDIO_SR))
    tracks, info = {}, {}
    for who, name in (("user", "audio/user.wav"), ("assistant", "audio/agent.wav")):
        x = _decode(ff, record_file(run_dir, name))
        if x is None:
            info[who] = "not recorded"
            continue
        y = np.zeros(n, dtype=np.float32)
        s = int(round(offset_s * AUDIO_SR))
        src, dst = (0, s) if s >= 0 else (-s, 0)
        m = max(0, min(len(x) - src, n - dst))
        y[dst:dst + m] = x[src:src + m]
        fr = y[: len(y) // 960 * 960].reshape(-1, 960)
        rms = np.sqrt((fr ** 2).mean(axis=1) + 1e-12)
        act = rms[rms > 10 ** (-45 / 20)]
        level = float(np.sqrt((act ** 2).mean())) if len(act) else 0.0
        gain = min(10 ** (20 / 20), (10 ** (-20 / 20)) / level) if level > 0 else 1.0
        tracks[who] = y * gain
        info[who] = "levelled %+.1f dB" % (20 * math.log10(gain)) if gain > 0 else "silent"
    env = {"hz": 20}
    if not tracks:
        return dict(wav=None, env=env, info=info)
    room = _room_track(run_dir, ff, n, offset_s, tracks, info)  # the speaker's music in the room
    mix = sum(tracks.values()) + (room if room is not None else 0.0)
    a = np.abs(mix)
    knee, top = 0.7, 0.891
    over = a > knee
    mix[over] = np.sign(mix[over]) * (knee + (top - knee) * np.tanh((a[over] - knee) / (top - knee)))
    for who, y in tracks.items():
        hop = AUDIO_SR // env["hz"]
        fr = y[: len(y) // hop * hop].reshape(-1, hop)
        db = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1) + 1e-12))
        env[who] = [int(v) for v in np.clip((db + 50) / 40 * 100, 0, 100)]
    build.mkdir(parents=True, exist_ok=True)
    wav = build / "mix.wav"
    import wave as _wave

    with _wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(AUDIO_SR)
        w.writeframes((np.clip(mix, -1, 1) * 32767).astype("<i2").tobytes())
    return dict(wav=str(wav), env=env, info=info)


def _room_track(run_dir: Path, ff: str, n: int, offset_s: float, tracks: dict, info: dict) -> Any:
    """a call's room track (``audio/room_16k.wav``: the speaker's music and any room sound,
    as the user's microphone sent them) at the user's voice gain, so it sits under the voices at the level the
    assistant heard it. Only for records (those with ``task_cues.json``); every other page is mixed as before."""
    import json as _json

    import numpy as np

    task_cues_path = Path(run_dir) / "task_cues.json"
    try:
        if not task_cues_path.is_file():
            return None
    except ValueError:
        return None
    x = _decode(ff, record_file(run_dir, "audio/room_16k.wav"))
    if x is None or "user" not in tracks:
        return None
    u = _decode(ff, record_file(run_dir, "audio/user.wav"))
    ug = float(np.max(np.abs(tracks["user"]))) / max(1e-9, float(np.max(np.abs(u)))) if u is not None and len(u) else 1.0
    y = np.zeros(n, dtype=np.float32)
    s = int(round(offset_s * AUDIO_SR))
    src, dst = (0, s) if s >= 0 else (-s, 0)
    m = max(0, min(len(x) - src, n - dst))
    y[dst:dst + m] = x[src:src + m]
    info["room"] = f"the room track (the speaker's music, room sounds) at the user's voice gain plus {ROOM_PAGE_DB:.0f} dB for the page"
    return y * ug * 10 ** (ROOM_PAGE_DB / 20)


ROOM_PAGE_DB = 10.0  # pages: the music sits 28 dB under her voice at the glasses' microphone (as the assistant heard it);
# on the page it is raised 10 dB so a viewer hears it under the voices


def _title_card(text: str, dst: Path) -> None:
    img = Image.new("RGB", (VIDEO_W, VIDEO_H), (24, 28, 34))
    dr = ImageDraw.Draw(img)
    y = VIDEO_H // 2 - 20 * len(text.splitlines())
    for line in text.splitlines():
        dr.text((80, y), line, fill=(220, 224, 230))
        y += 40
    img.save(dst, quality=95)


def build_video(run_dir: Path, rec: Any, ff: str, dur: float, build: Path, out_dir: Path, mix_wav: Optional[str],
                render: Optional[dict]) -> dict:
    """``out_dir/call.mp4``: 24 fps, 1280 x 720, libx264 crf 18, yuv420p, faststart, the voice mix as AAC.
    Source in order: the offline render (frames with times, or an mp4); else the frames the assistant got, each held
    until the next (said on the page); else a title card."""
    build.mkdir(parents=True, exist_ok=True)
    mp4 = out_dir / "call.mp4"
    vf = "scale=%d:%d:force_original_aspect_ratio=decrease:flags=lanczos,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,fps=%d,format=yuv420p" % (VIDEO_W, VIDEO_H, VIDEO_W, VIDEO_H, VIDEO_FPS)
    src_args: list[str]
    smooth = False
    copy_video = False
    if render and render["kind"] == "mp4":
        src_args, how, smooth = ["-i", str(render["mp4"])], "the walk re-rendered offline from the recorded poses and device changes (%s)" % Path(render["mp4"]).name, True
        t0 = max(0.0, render.get("t0") or 0.0)
        pr = _probe(ff, Path(render["mp4"]))
        if (pr.get("codec") == "h264" and (pr.get("width"), pr.get("height")) == (VIDEO_W, VIDEO_H) and pr.get("pix_fmt") == "yuv420p"
                and abs((pr.get("fps") or 0) - VIDEO_FPS) < 0.01 and t0 < 0.5 / VIDEO_FPS and (pr.get("duration") or 0) >= dur - 2.0):
            copy_video = True  # already the target format: no second encode
        else:
            tail = max(0.0, dur - t0 - (pr.get("duration") or 0))
            pad = ("tpad=start_duration=%.3f:start_mode=clone," % t0 if t0 > 0 else "") + ("tpad=stop_duration=%.3f:stop_mode=clone," % (tail + 1) if tail > 0 else "")
            vf = pad + vf
    else:
        if render and render["kind"] == "frames":
            pairs, smooth = render["frames"], True
            how = "the walk re-rendered offline from the recorded poses and device changes (%d frames)" % len(pairs)
        else:
            pairs = [(fnum(s.get("t")), run_dir / str(s.get("path"))) for s in rec.sent
                     if s.get("kind") in ("frame", "frame_in_context") and s.get("path") and (run_dir / str(s.get("path"))).exists()
                     and fnum(s.get("t")) is not None]
            pairs.sort(key=lambda x: x[0])
            how = ("not the smooth walk yet: the %d frames the assistant got, each held until the next (the offline render has not been made for this call)"
                   % len(pairs)) if pairs else "no pictures: these settings send none and the offline render has not been made for this call"
        if not pairs:
            card = build / "card.jpg"
            _title_card("No camera picture for this call yet.\nThe smooth walk has not been rendered; press play to hear the call.", card)
            pairs = [(0.0, card)]
        lines = ["ffconcat version 1.0"]
        pairs = [(max(0.0, t), p) for t, p in pairs if t < dur]
        if not pairs:
            raise RuntimeError("no frame before the end of the call")
        for i, (t, p) in enumerate(pairs):
            t0 = 0.0 if i == 0 else t
            t1 = pairs[i + 1][0] if i + 1 < len(pairs) else dur
            lines += ["file '%s'" % str(p).replace("'", "'\\''"), "duration %.5f" % max(1e-3, t1 - t0)]
        lines.append("file '%s'" % str(pairs[-1][1]).replace("'", "'\\''"))
        (build / "frames.ffconcat").write_text("\n".join(lines) + "\n")
        src_args = ["-f", "concat", "-safe", "0", "-i", str(build / "frames.ffconcat")]
    cmd = [ff, "-y", "-v", "error"] + src_args
    if mix_wav:
        cmd += ["-i", mix_wav]
    cmd += ["-map", "0:v:0"] + (["-map", "1:a:0", "-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_SR)] if mix_wav else ["-an"])
    if copy_video:
        cmd += ["-c:v", "copy", "-t", "%.3f" % dur, "-movflags", "+faststart", str(mp4)]
    else:
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", str(VIDEO_CRF), "-profile:v", "high", "-pix_fmt", "yuv420p",
                "-g", str(2 * VIDEO_FPS), "-t", "%.3f" % dur, "-movflags", "+faststart", str(mp4)]
    run(cmd)
    return dict(file="call.mp4", poster="poster.jpg", fps=VIDEO_FPS, width=VIDEO_W, height=VIDEO_H, crf=VIDEO_CRF, smooth=smooth, source=how,
                audio=bool(mix_wav), video_copied=copy_video)


def _probe(ff: str, mp4: Path) -> dict:
    """codec, width, height, pix_fmt, fps, duration of a video's first stream (empty when ffprobe is missing)."""
    fp = Path(ff).with_name("ffprobe")
    fp = str(fp) if fp.exists() else shutil.which("ffprobe")
    if not fp:
        return {}
    p = subprocess.run([fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height,pix_fmt,r_frame_rate:format=duration",
                        "-of", "json", str(mp4)], capture_output=True, text=True)
    try:
        js = json.loads(p.stdout)
        st = js["streams"][0]
        num, den = (st.get("r_frame_rate") or "0/1").split("/")
        return dict(codec=st.get("codec_name"), width=st.get("width"), height=st.get("height"), pix_fmt=st.get("pix_fmt"),
                    fps=float(num) / float(den or 1), duration=fnum((js.get("format") or {}).get("duration")))
    except (ValueError, KeyError, IndexError, ZeroDivisionError):
        return {}


def make_poster(ff: str, mp4: Path, t: float, dst: Path) -> None:
    run([ff, "-y", "-v", "error", "-ss", "%.3f" % max(0.0, t), "-i", str(mp4), "-frames:v", "1", "-q:v", "3", str(dst)])



def find_ffmpeg(given: Optional[str]) -> Optional[str]:
    """``given``, else config/world.yaml paths.ffmpeg_dir when it has one, else the kit's rule ($DWO_FFMPEG, PATH)."""
    if not given:
        ff = machine_path("ffmpeg_dir") / "ffmpeg"
        given = str(ff) if ff.exists() else None
    return kit_find_ffmpeg(given)

