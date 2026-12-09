# the drive player at the top of a voice drive's demo page: the driver's view in 3D, both voices with mute and solo, the timeline, the conversation, the markers
"""The player of a voice drive's demo page (``scripts/make_demo.py``), built on the harness's demo kit (``tau2.demo``:
``PLAYER_JS`` for the clock, the timeline lanes and the conversation rail, ``WAVE_JS`` for the two-voice waveform). The
pattern is NYC World's call player (``worlds/nycworld/src/walker/call_player.py``), re-authored here; no
cross-world import. The picture is the driver's view in 3D, ``<drive>/media/drive.mp4``, the drive walked again from
its log and checked against it at every turn (``scripts/film_drive.py``); a drive not filmed yet shows a note in its
place. Beside it, the whole-trip map: the drive's 2D map from start to destination with some
padding, fixed, the planned route (each new plan; the older ones faded), the way the car actually went growing with the
playhead, the car, and a red mark at each missed turn with the direction it missed. Three parts of its own:

- ``MAP_JS``: the whole-trip map, drawn from the drive's frozen 2D map (its chunk's ``data/route/map2d.json``) and
 the film's ``track.json`` (the car at every tick and each route plan, ``src/cardrive/film.py``).
- ``MIX_JS``: the driver's and the assistant's voices as two tracks under the (muted) video, each with mute and solo.
- ``CTL_JS``: play, pause and speed under the picture.

Clocks. The audio runs on the call's wall clock, and so does the film (a tick of world time is 0.25 s of it). A record
line's ``t`` is thinking-only world time and ``held_s`` the time the car was held, so ``t + held_s`` is the line's
place on the wall clock (``src/cardrive/voice.py``, "Two clocks").

It writes the media beside the record, never into it: ``<drive>/media/`` holds ``call.m4a`` (both voices),
``driver.m4a`` and ``assistant.m4a``. A drive with no audio saved (a call cut off before it was written) gets a silent
``call.m4a`` of its length, so the timeline still plays, and its turn times are estimated from the record."""
from __future__ import annotations

import base64
import io
import json
import subprocess
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from tau2.demo import esc

ENV_HZ = 20          # the waveform strip's resolution (the kit's)
WORDS_S = 2.6        # spoken words a second, for a drive with no audio
MAP_PX = 1800        # the whole-trip map picture's longest side
PAD_M = 160.0        # map kept round the start, the destination and the way driven

CSS = """
.panes{position:relative;background:#000;display:grid;grid-template-columns:1fr 1fr}
.panes.one{grid-template-columns:1fr}
.panes video{display:block;width:100%;aspect-ratio:16/9}
.panes .mapbox{position:relative;background:#eceae4;min-height:0}
.panes canvas#map{position:absolute;inset:0;width:100%;height:100%;display:block}
@media (max-width:760px){.panes{grid-template-columns:1fr}.panes .mapbox{aspect-ratio:1/1}}
.panes video.hidden{display:none}
.panes .nofilm{aspect-ratio:16/9;display:flex;align-items:center;justify-content:center;color:#ddd;font-size:14px;padding:0 24px;text-align:center}
.badge{position:absolute;left:10px;top:10px;padding:3px 9px;border-radius:999px;font-size:12px;background:rgba(0,0,0,.6);color:#fff;pointer-events:none}
.mix{display:inline-flex;gap:6px;align-items:center;margin-left:auto}
.mix button,.ctl button{border:1px solid var(--line);background:var(--surface);color:var(--text);border-radius:6px;padding:2px 8px;font:inherit;font-size:12px;cursor:pointer}
.mix button[aria-pressed="true"]{background:var(--accent);color:#fff;border-color:transparent}
.ctl{display:inline-flex;gap:6px;align-items:center}
.labs .lab{height:30px}
.flow>.card{margin-bottom:16px}
.chat{padding:14px 0 10px}
.chat h2{padding:0 16px;margin:0 0 2px}
.chat .sub{padding:0 16px 8px;font-size:12px;color:var(--muted)}
.chat .sub.foot{padding:8px 16px 0}
.chat .tr{height:440px;display:flex;flex-direction:column;background:var(--surface-2);border-radius:10px;margin:0 12px;padding:10px 12px;overflow-y:auto}
.chat .tr li{max-width:70%;margin:3px 0}
.chat .tr li.agent{align-self:flex-start}
.chat .tr li.user{align-self:flex-end}
.chat .tr li.sys{align-self:center;max-width:92%}
.chat .tr button{border-left:0 !important}
.chat .tr li.agent button{background:var(--surface);border:1px solid var(--line);border-radius:14px 14px 14px 4px}
.chat .tr li.user button{background:var(--user-soft);border-radius:14px 14px 4px 14px}
.chat .tr li.user .who{justify-content:flex-end}
.chat .tr li.sys button{padding:2px 12px;border-radius:999px}
.chat .tr li.sys .txt{font-size:11.5px;text-align:center}
.chat .tr li.active.agent button{outline:2px solid var(--agent)}
.chat .tr li.active.user button{outline:2px solid var(--user)}
.chat .tr li.active.sys button{outline:1px solid var(--tool)}
.tlcard #wave{margin-bottom:10px}
#wave{width:100%;height:110px;display:block}
@media (max-width:640px){.tl{grid-template-columns:70px minmax(0,1fr)}}
"""

CTL_JS = r"""
(function(){
// play, pause and speed under the picture, and the space bar
const v = document.getElementById('v'); if (!v) return;
const pb = document.getElementById('playbtn'); if (pb) { pb.addEventListener('click', () => v.paused ? v.play() : v.pause());
  v.addEventListener('play', () => pb.textContent = 'pause'); v.addEventListener('pause', () => pb.textContent = 'play'); }
document.querySelectorAll('[data-rate]').forEach(b => b.addEventListener('click', () => { v.playbackRate = parseFloat(b.dataset.rate);
  document.querySelectorAll('[data-rate]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); }));
document.addEventListener('keydown', e => { if (e.code === 'Space' && !/INPUT|TEXTAREA|BUTTON/.test(document.activeElement.tagName)) { e.preventDefault(); v.paused ? v.play() : v.pause(); } });
})();
"""

MAP_JS = r"""
(function(){
const D = JSON.parse(document.getElementById('data').textContent);
const M = D.map; if (!M) return;
const v = document.getElementById('v'), cv = document.getElementById('map'), ctx = cv.getContext('2d');
const img = new Image(); img.src = M.base;
const F = M.track, PL = M.plans, FX = M.facts, MK = M.marks;
const idx = (arr, t) => { let lo = 0, hi = arr.length - 1, k = -1; while (lo <= hi) { const m = (lo + hi) >> 1; if (arr[m].t <= t) { k = m; lo = m + 1; } else hi = m - 1; } return k; };
function pose(t){
  const k = idx(F, t); if (k < 0) return F[0];
  const a = F[k], b = F[k + 1]; if (!b) return a;
  const u = Math.min(1, Math.max(0, (t - a.t) / (b.t - a.t || 1))), dh = ((b.h - a.h + 540) % 360) - 180;
  return {x: a.x + (b.x - a.x) * u, z: a.z + (b.z - a.z) * u, h: a.h + dh * u, mph: a.mph};
}
function pin(x, y, col){ ctx.fillStyle = col; ctx.beginPath(); ctx.arc(x, y - 14, 8, 0, Math.PI * 2); ctx.fill();
  ctx.beginPath(); ctx.moveTo(x - 6, y - 10); ctx.lineTo(x + 6, y - 10); ctx.lineTo(x, y); ctx.fill();
  ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(x, y - 14, 3, 0, Math.PI * 2); ctx.fill(); }
function line(pts, X, Z){ ctx.beginPath(); pts.forEach((p, i) => i ? ctx.lineTo(X(p[0]), Z(p[1])) : ctx.moveTo(X(p[0]), Z(p[1]))); ctx.stroke(); }
function draw(){
  const w = cv.clientWidth, h = cv.clientHeight, dpr = window.devicePixelRatio || 1;
  if (!w || !h || !F.length) return;
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const t = v.currentTime || 0, p = pose(t);
  // the whole trip, fitted to the pane (north up)
  const top = 30, bot = 28, gap = 22;  // (gap: room for a pin at the trip's top edge, under the banner)
  const s = Math.min((w - 2 * gap) / (M.px_w * M.m), (h - top - bot - 2 * gap) / (M.px_h * M.m));
  const ox = (w - M.px_w * M.m * s) / 2, oz = top + (h - top - bot - M.px_h * M.m * s) / 2;
  const X = x => ox + (x - M.x0) * s, Z = z => oz + (z - M.z0) * s;
  ctx.fillStyle = '#eceae4'; ctx.fillRect(0, 0, w, h);
  if (img.complete) ctx.drawImage(img, ox, oz, M.px_w * M.m * s, M.px_h * M.m * s);
  ctx.lineJoin = 'round'; ctx.lineCap = 'round';
  // the plans: the one in force now, the older ones faded
  const pk = idx(PL, t);
  PL.forEach((q, i) => { if (i > pk) return; ctx.strokeStyle = i === pk ? 'rgba(26,115,232,.55)' : 'rgba(120,120,120,.35)';
    ctx.lineWidth = i === pk ? 7 : 4; ctx.setLineDash(i === pk ? [] : [6, 6]); q.segs.forEach(sg => line(sg, X, Z)); });
  ctx.setLineDash([]);
  // the way the car went, so far
  const k = idx(F, t); ctx.strokeStyle = '#e8710a'; ctx.lineWidth = 3.5;
  if (k >= 0) { const pts = []; for (let i = 0; i <= k; i++) pts.push([F[i].x, F[i].z]); pts.push([p.x, p.z]); line(pts, X, Z); }
  pin(X(M.start[0]), Z(M.start[1]), '#188038'); if (M.dest) pin(X(M.dest[0]), Z(M.dest[1]), '#c5221f');
  // each missed turn so far: a red cross and the direction it missed
  ctx.font = '600 11px system-ui,sans-serif';
  MK.forEach(m => { if (m.t > t) return; const mx = X(m.x), mz = Z(m.z);
    ctx.strokeStyle = '#c5221f'; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(mx - 6, mz - 6); ctx.lineTo(mx + 6, mz + 6); ctx.moveTo(mx + 6, mz - 6); ctx.lineTo(mx - 6, mz + 6); ctx.stroke();
    if (m.label) { const tw = ctx.measureText(m.label).width, lx = Math.min(Math.max(2, mx + 9), w - tw - 6);
      ctx.fillStyle = 'rgba(255,255,255,.92)'; ctx.fillRect(lx - 3, mz - 9, tw + 6, 15); ctx.fillStyle = '#c5221f'; ctx.fillText(m.label, lx, mz + 2); } });
  // the car
  ctx.save(); ctx.translate(X(p.x), Z(p.z)); ctx.rotate(p.h * Math.PI / 180);
  ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(0, 0, 10, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = '#1a73e8'; ctx.beginPath(); ctx.moveTo(0, -9); ctx.lineTo(6.5, 6.5); ctx.lineTo(0, 3); ctx.lineTo(-6.5, 6.5); ctx.closePath(); ctx.fill();
  ctx.restore();
  // the direction in force on top, the speed and street below
  const f = FX[Math.max(0, idx(FX, t))] || {};
  ctx.fillStyle = '#0f6e46'; ctx.fillRect(0, 0, w, top); ctx.fillStyle = '#fff'; ctx.font = '600 13px system-ui,sans-serif';
  ctx.fillText(f.arrived ? 'Arrived' : (f.next ? f.next + (f.nextInM != null ? ', in ' + f.nextInM + ' m' : '') : 'No route set yet'), 8, 20, w - 16);
  ctx.fillStyle = 'rgba(255,255,255,.95)'; ctx.fillRect(0, h - bot, w, bot); ctx.fillStyle = '#202124'; ctx.font = '12px system-ui,sans-serif';
  ctx.fillText([Math.round(p.mph || 0) + ' mph' + (f.limitMph != null ? ' (limit ' + f.limitMph + ')' : ''), f.street, f.turnsMissed ? f.turnsMissed + ' turns missed' : ''].filter(Boolean).join('   '), 8, h - 9, w - 16);
  ctx.fillStyle = '#555'; ctx.font = '10px system-ui,sans-serif'; ctx.fillText(M.credit, 6, h - bot - 4);
}
let raf = null; function loop(){ draw(); raf = v.paused ? null : requestAnimationFrame(loop); }
v.addEventListener('play', () => { if (!raf) raf = requestAnimationFrame(loop); });
['seeked', 'timeupdate', 'pause', 'loadedmetadata'].forEach(e => v.addEventListener(e, draw));
img.addEventListener('load', draw); new ResizeObserver(draw).observe(cv); draw();
})();
"""

MIX_JS = r"""
(function(){
const v = document.getElementById('v'); if (!v) return;
const tracks = {user: document.getElementById('a-user'), agent: document.getElementById('a-agent')};
if (!tracks.user || !tracks.agent) return;
const state = {user: {mute: false, solo: false}, agent: {mute: false, solo: false}};
v.muted = true;
function apply(){
  const solo = Object.keys(state).filter(k => state[k].solo);
  Object.entries(tracks).forEach(([k, a]) => { a.muted = solo.length ? !solo.includes(k) : state[k].mute; });
  document.querySelectorAll('[data-mix]').forEach(b => { const [k, what] = b.dataset.mix.split(':'); b.setAttribute('aria-pressed', String(state[k][what])); });
}
document.querySelectorAll('[data-mix]').forEach(b => b.addEventListener('click', () => { const [k, what] = b.dataset.mix.split(':');
  state[k][what] = !state[k][what]; if (what === 'solo' && state[k].solo) Object.keys(state).forEach(o => { if (o !== k) state[o].solo = false; }); apply(); }));
function sync(force){ Object.values(tracks).forEach(a => { if (force || Math.abs(a.currentTime - v.currentTime) > 0.25) { try { a.currentTime = v.currentTime; } catch (e) {} } }); }
v.addEventListener('play', () => { sync(true); Object.values(tracks).forEach(a => a.play().catch(() => {})); });
v.addEventListener('pause', () => Object.values(tracks).forEach(a => a.pause()));
['seeked', 'seeking'].forEach(e => v.addEventListener(e, () => sync(true)));
v.addEventListener('timeupdate', () => sync(false));
v.addEventListener('ratechange', () => Object.values(tracks).forEach(a => { a.playbackRate = v.playbackRate; }));
apply();
})();
"""


# ------------------------------------------------------------------ audio
def _read_wav(p: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(p), "rb") as w:
        sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32) / 32768.0
    return (x.reshape(-1, ch).mean(1) if ch > 1 else x), sr


def _envelope(x: np.ndarray, sr: int) -> list[int]:
    """Peak envelope at ENV_HZ, 0 to 100, scaled to the voice's own loud speech (as the kit's ``_envelope``)."""
    fr = sr // ENV_HZ
    n = len(x) // fr
    if n == 0:
        return []
    e = np.abs(x[: n * fr]).reshape(n, fr).max(1)
    ref = float(np.percentile(e[e > 1e-4], 99)) if np.any(e > 1e-4) else 1.0
    return [int(v) for v in np.clip(np.round(e / max(ref, 1e-6) * 100), 0, 100)]


def _m4a(src: Optional[Path], dst: Path, ff: str, seconds: float = 0.0) -> None:
    """``src`` as AAC in ``dst`` (or ``seconds`` of silence when there is no ``src``); kept when already newer."""
    if src is not None and dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime:
        return
    inp = ["-i", str(src)] if src is not None else ["-f", "lavfi", "-t", f"{seconds:.2f}", "-i", "anullsrc=r=16000:cl=mono"]
    subprocess.run([ff, "-y", "-loglevel", "error", *inp, "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(dst)], check=True)


# ------------------------------------------------------------------ the whole-trip map
def _base(map2d: dict, box: list) -> dict:
    """The trip's part of the 2D map as one picture: water, parks, road surfaces, buildings, streets, freeways."""
    from PIL import Image, ImageDraw

    x0, z0, x1, z1 = box
    m = max(0.5, max(x1 - x0, z1 - z0) / MAP_PX)
    W, H = int((x1 - x0) / m) + 1, int((z1 - z0) / m) + 1
    im = Image.new("RGB", (W, H), (236, 234, 228))
    dr = ImageDraw.Draw(im)
    P = lambda c: ((c[0] - x0) / m, (c[1] - z0) / m)  # noqa: E731
    lw = lambda metres: max(1, int(round(metres / m)))  # noqa: E731

    def ring(g):
        return g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0] if g["type"] == "MultiPolygon" else []

    def near(coords) -> bool:
        xs, zs = [c[0] for c in coords], [c[1] for c in coords]
        return max(xs) >= x0 and min(xs) <= x1 and max(zs) >= z0 and min(zs) <= z1

    fs = map2d["features"]
    fills = {"water": (170, 205, 235), "park": (205, 228, 195), "road": (250, 250, 248), "footprint": (222, 216, 205)}
    for want in ("water", "park", "road", "footprint"):
        for f in fs:
            pr = f["properties"]
            key = pr.get("kind") if pr.get("kind") in ("water", "footprint") else pr.get("area") if pr.get("kind") == "area" else None
            if key != want:
                continue
            r = ring(f["geometry"])
            if len(r) > 2 and near(r):
                dr.polygon([P(c) for c in r], fill=fills[want])
    for kind, casing, core, width in (("street", (190, 186, 178), (255, 255, 255), 9.0), ("roadway", (200, 140, 40), (250, 200, 90), 12.0)):
        lines = [f["geometry"]["coordinates"] for f in fs if f["properties"].get("kind") == kind and f["geometry"]["type"] == "LineString"]
        lines = [c for c in lines if len(c) > 1 and near(c)]
        for c in lines:
            dr.line([P(q) for q in c], fill=casing, width=lw(width) + 2, joint="curve")
        for c in lines:
            dr.line([P(q) for q in c], fill=core, width=lw(width), joint="curve")
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return {"base": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(), "x0": x0, "z0": z0, "m": m, "px_w": W, "px_h": H}


def _link_shapes(network: Path) -> dict:
    """Each road link's own shape (its points, in the way it runs) from the map cut-out's network, by id."""
    out = {}
    for f in sorted(Path(network).glob("*.json")):
        for ln in json.loads(f.read_text()).get("links") or []:
            if ln.get("pts"):
                out[str(ln["index"])] = ln["pts"]
    return out


def _along(ids: list, shapes: dict) -> list:
    """A plan's links as lines along their own shapes, each turned to follow on from the last; a link not on this
 map ends a line and the next starts a new one: never a straight line across what is not known."""
    segs, cur = [], []
    for i in ids:
        pts = shapes.get(str(i).lstrip("L"))
        if not pts:
            if len(cur) > 1:
                segs.append(cur)
            cur = []
            continue
        if cur and (pts[-1][0] - cur[-1][0]) ** 2 + (pts[-1][1] - cur[-1][1]) ** 2 < (pts[0][0] - cur[-1][0]) ** 2 + (pts[0][1] - cur[-1][1]) ** 2:
            pts = pts[::-1]  # (a two-way link driven against its points' order)
        cur += [[round(p[0], 1), round(p[1], 1)] for p in pts]
    if len(cur) > 1:
        segs.append(cur)
    return segs


def _trip_map(task: dict, lines: list, film: dict, track: dict, map2d: dict, shapes: dict) -> dict:
    """The whole-trip map's data: its picture, the car at every tick, each plan, the facts of each turn from the tick
 the record read them, and the missed turns where they happened."""
    dt = float(track["tick_s"])
    st = sorted((int(k), v) for k, v in track["states"].items())
    tr = [{"t": k * dt, "x": v["x"], "z": v["z"], "h": v.get("heading") or 0, "mph": v.get("speedMph")} for k, v in st]
    at = {int(k): v for k, v in film["check"]["turn_ticks"].items()}
    facts, marks, missed, prev_next = [], [], 0, None
    for ln in lines:
        if ln["turn"] not in at:
            continue
        c, n = ln["car"], ln.get("nav") or {}
        t = at[ln["turn"]] * dt
        facts.append({"t": t, "street": c.get("street"), "limitMph": c.get("limitMph"), "turnsMissed": c.get("turnsMissed") or 0,
                      "next": n.get("next") if n.get("active") else None, "nextInM": n.get("nextInM") if n.get("active") else None,
                      "arrived": bool(n.get("arrived"))})
        if (c.get("turnsMissed") or 0) > missed:
            marks.append({"t": t, "x": c["x"], "z": c["z"], "label": f"missed: {prev_next}" if prev_next else "missed a turn"})
        missed, prev_next = c.get("turnsMissed") or 0, (n.get("next") if n.get("active") else prev_next)
    facts.sort(key=lambda f: f["t"])
    plans = [{"t": q["tick"] * dt, "segs": _along(q["ids"], shapes)} for q in track.get("plans") or [] if q.get("ids")]
    start = [tr[0]["x"], tr[0]["z"]] if tr else [task["start"]["x"], task["start"]["z"]]
    dest = track.get("dest")
    xs = [p["x"] for p in tr] + [start[0]] + ([dest[0]] if dest else [])
    zs = [p["z"] for p in tr] + [start[1]] + ([dest[1]] if dest else [])
    box = [min(xs) - PAD_M, min(zs) - PAD_M, max(xs) + PAD_M, max(zs) + PAD_M]
    mp = _base(map2d, box)
    mp.update(track=tr, plans=plans, facts=facts, marks=marks, start=start, dest=dest,
              credit=map2d.get("credit") or "© OpenStreetMap contributors")
    return mp


# ------------------------------------------------------------------ the player
def player(record: Path, chunks: Optional[Path] = None, ff: str = "ffmpeg") -> Optional[dict]:
    """The player's parts (html, data, css, scripts), or None for a drive with no turns. ``chunks``: the map cut-outs
 (config/world.yaml paths.chunks), for the whole-trip map."""
    record = Path(record)
    task = json.loads((record / "task.json").read_text())
    lines = [json.loads(x) for x in (record / "record.jsonl").read_text().splitlines() if x.strip()]
    if not lines:
        return None
    wall = lambda ln: round(ln["t"] + (ln.get("held_s") or 0.0), 2)  # noqa: E731  (the line's place on the wall clock)

    end_t = max(wall(ln) for ln in lines)

    # the media, beside the record
    media = record.parent / "media"
    media.mkdir(exist_ok=True)
    # the drive's film (scripts/film_drive.py): the driver's view in 3D, shown only when it matched the drive
    film = json.loads((media / "film.json").read_text()) if (media / "film.json").is_file() else None
    filmed = bool(film and film["check"].get("same") and (media / "drive.mp4").is_file())
    if filmed:
        end_t = max(end_t, film["check"]["ticks"] * 0.25)
    # the whole-trip map, when the film kept the car's way and the drive's map cut-out is on this disk
    chunk = Path(chunks or "") / str((task.get("chunk_cut") or {}).get("id", "")) / "data/route/map2d.json"
    trip = None
    if filmed and chunks and chunk.is_file() and (media / "track.json").is_file():
        trip = _trip_map(task, lines, film, json.loads((media / "track.json").read_text()), json.loads(chunk.read_text()),
                         _link_shapes(chunk.parent.parent / "network"))
    aud = record / "audio"
    has_audio = (aud / "conversation.wav").is_file() and (aud / "voice_track.json").is_file()
    env: dict = {"hz": ENV_HZ}
    vt = json.loads((aud / "voice_track.json").read_text()) if has_audio else {}
    if has_audio:
        _m4a(aud / "conversation.wav", media / "call.m4a", ff)
        _m4a(aud / "user.wav", media / "driver.m4a", ff)
        _m4a(aud / "agent.wav", media / "assistant.m4a", ff)
        for k, f in (("user", "user.wav"), ("agent", "agent.wav")):
            x, sr = _read_wav(aud / f)
            env[k] = _envelope(x, sr)
        dur = max(float(vt.get("duration_s") or 0.0), end_t)
    else:
        dur = end_t + 6.0
        _m4a(None, media / "call.m4a", ff, dur)

    # the turns: from the audio's own times when there is audio, else estimated from the record
    turns: list = []
    if has_audio:
        for u in vt.get("user_lines") or []:
            turns.append({"speaker": "user", "start": u["t"], "end": round(u["t"] + u.get("dur_s", 1.0), 2), "text": u.get("text", "")})
        spans = sorted([s for s in vt.get("agent_spans") or [] if s[1] > 0])
        said = sorted([(ln["assistant"]["t_said"], ln["assistant"]["said"]) for ln in lines if (ln["assistant"].get("said") or "").strip()])
        for i, (t0, text) in enumerate(said):
            t1 = said[i + 1][0] if i + 1 < len(said) else dur
            ends = [s[0] + s[1] for s in spans if t0 - 0.05 <= s[0] < t1]
            turns.append({"speaker": "agent", "start": t0, "end": round(max(ends) if ends else t0 + len(text.split()) / WORDS_S, 2), "text": text})
    else:
        note = "no audio was saved for this call: the time is the record's, the length estimated from the words"
        for ln in lines:
            a, d = ln["assistant"], ln["driver"]
            if (a.get("said") or "").strip():
                t0 = a.get("t_said", wall(ln))
                turns.append({"speaker": "agent", "start": t0, "end": round(t0 + len(a["said"].split()) / WORDS_S, 2), "text": a["said"], "note": note})
            if (d.get("said") or "").strip():
                t0 = wall(ln) + (d.get("seconds") or 0.0)
                turns.append({"speaker": "user", "start": round(t0, 2), "end": round(t0 + len(d["said"].split()) / WORDS_S, 2), "text": d["said"], "note": note})
    turns.sort(key=lambda x: x["start"])

    # the assistant's tools and the driver's commands, at the line's time (the record keeps no finer time for them);
    # a plain "drive" (keep going) is most turns' command, so only the others are shown
    tools, uact, screen = [], [], []
    for ln in lines:
        tw = wall(ln)
        for c in ln["assistant"].get("tools") or []:
            args = ", ".join(f"{k} {v}" for k, v in (c.get("args") or {}).items())
            tools.append({"label": c["name"], "args": args, "t_call": tw, "t_end": tw + 0.8, "status": "ok" if c.get("ok", True) else "failed"})
        d = ln["driver"]
        if d.get("command") and d["command"] != "drive":
            args = ", ".join(f"{k} {v}" for k, v in (d.get("args") or {}).items())
            uact.append({"t": tw, "kind": "wake", "label": f"driver: {d['command']}" + (f" ({args})" if args else "")})
    prev = {"turnsMissed": 0, "reroutes": 0, "street": None}
    for ln in lines:
        tw, c, n = wall(ln), ln["car"], ln.get("nav") or {}
        if (c.get("turnsMissed") or 0) > prev["turnsMissed"]:
            screen.append({"kind": "event", "t": tw, "label": "missed a turn"})
        if (n.get("reroutes") or 0) > prev["reroutes"]:
            screen.append({"kind": "event", "t": tw, "label": "rerouted: " + ", ".join(n.get("rerouteReasons") or [])[:60]})
        for ev in ln.get("events") or []:
            screen.append({"kind": "event", "t": tw, "label": str(ev.get("what") or ev.get("kind") or ev)[:60] if isinstance(ev, dict) else str(ev)[:60]})
        if n.get("arrived"):
            screen.append({"kind": "end", "t": tw, "label": "arrived"})
        prev = {"turnsMissed": c.get("turnsMissed") or 0, "reroutes": n.get("reroutes") or 0, "street": c.get("street")}

    level_note = "Level 2: the assistant sees the dashcam and the screen" if task.get("level") == 2 else "Level 1: nothing visual goes to the assistant"

    data = {
        "episode": {"duration_s": round(dur, 2)}, "turns": turns, "tools": tools, "screen": screen, "uact": uact,
        "wave_marks": [{"t": s["t"], "dur": 1.0, "label": s["label"]} for s in screen if s["label"] == "missed a turn"],
        "player": {"lanes": ["user", "agent", "uact", "tools", "screen"], "names": {"user": "the driver", "agent": "the assistant",
                                                                                   "user_role": "Luna's role", "agent_role": "under test"}},
        "media": {"audio": {"env": env}}, **({"map": trip} if trip else {}),
    }
    mix = ("" if not has_audio else
           '<span class="mix">driver <button type="button" data-mix="user:mute">mute</button><button type="button" data-mix="user:solo">solo</button>'
           ' assistant <button type="button" data-mix="agent:mute">mute</button><button type="button" data-mix="agent:solo">solo</button></span>')
    tracks = ("" if not has_audio else
              '<audio id="a-user" src="../media/driver.m4a" preload="auto"></audio><audio id="a-agent" src="../media/assistant.m4a" preload="auto"></audio>')
    sub = ("both voices as recorded, on the call's wall clock" if has_audio else
           "no audio was saved for this call (it was cut off before the audio was written): the timeline is silent, the times come from the record")
    sub += ("; the picture is the driver's view in 3D, the drive walked again from its log (scripts/film_drive.py) and checked against it at every turn"
            if filmed else "; no 3D video of this drive yet (scripts/film_drive.py makes one)")
    html = f"""
<div class="flow">
  <div class="card player">
   <div class="panes{'' if trip else ' one'}">
    {'<video id="v" data-src="../media/drive.mp4" playsinline controls preload="metadata"></video>' if filmed else
     '<div class="nofilm">No 3D video of this drive yet: scripts/film_drive.py replays it from its log and films the driver&#39;s view.</div>'
     '<video id="v" class="hidden" data-src="../media/call.m4a" playsinline preload="metadata"></video>'}
    <span class="badge">{esc(level_note)}</span>
    {'<div class="mapbox"><canvas id="map" aria-label="the whole trip on the map, the car following the playhead"></canvas></div>' if trip else ''}
   </div>
   <div class="now"><span class="ctl"><button type="button" id="playbtn">play</button>
     <button type="button" data-rate="1" aria-pressed="true">1x</button><button type="button" data-rate="2">2x</button><button type="button" data-rate="4">4x</button></span>
    <span class="clock" id="clock"></span>
    <span class="pill user" id="p-user"><i class="dot"></i>the driver</span>
    <span class="pill agent" id="p-agent"><i class="dot"></i>the assistant</span>
    <span class="pill tool" id="p-tool"><i class="dot"></i>a tool</span>
    {mix}
    <span id="vstat"></span>
   </div>
   {tracks}
  </div>
  <div class="card chat"><h2>The conversation</h2><div class="sub">the assistant on the left, the driver on the right, what each did in grey between; it scrolls with the video, and a click on a line jumps there</div>
   <ul class="tr" id="tr"></ul><div class="sub foot">{esc(sub)}</div></div>
  <div class="card tlcard"><div class="tlhead"><h2>Timeline and both voices</h2><span class="hint">the driver above the line, the assistant below, the tools between, red a missed turn; click or drag to move the playhead</span></div>
   <canvas id="wave"></canvas>
   <div class="tl"><div class="labs"><div class="lab">the driver</div><div class="lab">the assistant</div><div class="lab">driver's turns and stops</div><div class="lab">tools</div><div class="lab">moments</div></div>
   <div class="tracks" id="tracks"></div></div></div>
</div>"""
    return {"html": html, "data": data, "css": CSS, "scripts": [MIX_JS, CTL_JS, *([MAP_JS] if trip else [])]}
