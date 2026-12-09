# HomeWorld call pages on the shared run viewer (tau2.demo.viewer), the page ComputerUseWorld, SheetsWorld
# and PianoWorld use (smart home pages like computer use, one video, captions, a synced AV timeline)
"""One HomeWorld call's page on the harness's shared run viewer.

Plain version: the call becomes one video file (the smooth 24 fps walk re-rendered offline from the recorded poses, with
both voices mixed in), and the page around it is the same one every other world uses: captions under the video (the
user in yellow, the assistant in light blue), each side's tool calls under the captions, the stages and rubrics beside
it, and one audio-visual timeline whose playhead follows the video. Everything comes from the call record.

 make_viewer_page.py CALL_DIR [CALL_DIR...] # CALL_DIR = experiments/scenarios/<task>/<label>/<call>
 make_viewer_page.py --all # every call under experiments/scenarios/

Writes CALL_DIR/page/: index.html, call.mp4, poster.jpg, thumbs/. Needs the walk render (scripts/render_replay.py,
``<call>/replay/replay.mp4``); without it the video holds each frame the assistant got and the page says so.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
W = HERE.parent
sys.path.insert(0, str(HERE))
import page_media as HD  # noqa: E402  (the media helpers: audio mix, walk video, poster)

from tau2.demo import clean, nodash  # noqa: E402
from tau2.demo.viewer import SCHEMA, make_thumbs, read_thumbs, render_viewer  # noqa: E402

S = W / "experiments/scenarios"
MODELS = {"pilot_gemini": "gemini-3.8-live", "gptrt": "GPT-Realtime 2.1", "gptlive": "GPT Live (gpt-live-1 + Astra)",
          "qwen": "Qwen3-Omni", "a1": "A1 open cascade", "a2": "A2 closed cascade"}
MOVE_WORDS = {"opener": "opens", "ask": "asks", "correct": "corrects", "giveup": "gives up", "react": "accepts",
              "close": "closes"}


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in open(p) if l.strip()] if p.is_file() else []


def nd(x) -> str:
    return nodash("" if x is None else str(x))


def model_of(call: str, setup: dict) -> str:
    for k, v in MODELS.items():
        if call.startswith(k):
            return v
    return str(setup.get("agent_model") or call)


def scenario_file(task: str) -> Path:
    for p in (W / "config/scenarios" / f"{task}.yaml",):
        if p.is_file():
            return p
    raise FileNotFoundError(f"no scenario file for {task}")


def check_text(chk) -> tuple[str, str]:
    """(what the check reads, who checks) in plain words, from a stage goal or a rubric check."""
    s = json.dumps(chk, ensure_ascii=False)
    by = "By the home's device states" if any(k in s for k in ('"on"', '"open"', "untouched", "powered", "plugged")) else ""
    if "said_in" in s or "sentences" in s:
        by = (by + " and " if by else "By ") + "what the assistant said"
    return nd(s[:400]), by or "By the call record"


def build(call_dir: Path, ff: str) -> Path:
    rec, page = call_dir / "record", call_dir / "page"
    setup = json.loads((rec / "setup.json").read_text())
    task = setup.get("scenario") or call_dir.parts[-3]
    sfile = scenario_file(task)
    doc = yaml.safe_load(sfile.read_text())
    sp = call_dir / "score/stages_rescore.json"
    res = json.loads((sp if sp.is_file() else rec / "stages.json").read_text())

    trans = jl(rec / "transcript.jsonl")
    tcalls = jl(rec / "tool_calls.jsonl")
    ends = [x["t1"] for x in trans] + [t["t"] for t in tcalls]
    dur = round(max(ends) + 3.0, 3) if ends else 60.0

    # ---- the video: smooth walk plus the levelled voice mix, in page/
    keep = {}
    if page.exists():  # keep the older pages, rebuild the rest
        for n in ("summary.html",):
            if (page / n).is_file():
                keep[n] = (page / n).read_bytes()
        shutil.rmtree(page)
    page.mkdir(parents=True)
    for n, b in keep.items():
        (page / n).write_bytes(b)
    build_dir = page / "_build"
    audio = HD.build_audio(rec, ff, dur, build_dir, float(setup.get("audio_offset_s") or 0.0))

    class _Rec:  # what build_video reads when no render exists: the frames the assistant got
        sent = jl(rec / "sent.jsonl")

    render = HD.find_render(rec)
    media = HD.build_video(rec, _Rec, ff, dur, build_dir, page, audio.get("wav"), render)
    HD.make_poster(ff, page / "call.mp4", min(dur / 3, 20.0), page / "poster.jpg")
    make_thumbs(ff, page / "call.mp4", page / "thumbs")
    if not media.get("smooth"):  # never the 1 fps slideshow
        rendering_card_video(ff, page, dur, audio.get("wav"), media)  # in the main player while the smooth walk renders
    shutil.rmtree(build_dir, ignore_errors=True)

    # ---- turns, tools, frames, what the camera is on, the user's moves
    turns = [dict(side="user" if x["speaker"] == "user" else "agent", start=round(x["t0"], 3), end=round(x["t1"], 3),
                  text=nd(x["text"])) for x in trans if str(x.get("text") or "").strip()]
    tools = []
    for t in tcalls:
        r = t.get("result")
        bad = isinstance(r, dict) and (r.get("ok") is False or "error" in r)
        args = ", ".join(f"{k}={v}" for k, v in (t.get("args") or {}).items())
        tools.append(dict(side="agent", t=round(t["t"], 3), t_end=round(t.get("t_reply") or t["t"], 3), name=t["name"],
                          args=nd(args), status="failed" if bad else "done", held=False, vision=t["name"] == "zoom"))
    frames = [round(f["t"], 3) for f in jl(rec / "sent.jsonl") if f.get("kind") == "frame"]
    front, cur = [], None
    for g in jl(rec / "gaze.jsonl"):
        w = g.get("winner") or ""
        if cur and cur["label"] == w:
            cur["t_end"] = g["t"]; continue
        if cur and cur["label"] and cur["t_end"] - cur["t"] >= 0.4:
            front.append(cur)
        cur = {"t": g["t"], "t_end": g["t"] + 0.2, "label": w, "detail": "the camera is pointed at " + w}
    if cur and cur["label"]:
        front.append(cur)
    events = []
    for p in jl(rec / "user_plot.jsonl"):
        if p["kind"] in ("opener",):
            continue
        what = MOVE_WORDS.get(p["kind"], p["kind"])
        events.append(dict(t=round(p["t"], 3), t_end=None, kind="pointer" if p["kind"] == "ask" else "call",
                           label=f"user {what}" + (f" ({p['ask']})" if p.get("ask") else ""),
                           detail=nd(f"{p.get('text') or '(nothing said)'}. Why: {p.get('why') or ''}")))
    # : each cue (a card, a sound, a change of mind, the user pointing), on the timeline as its own kind
    # ("have them also noted on the viewer"): cards are pop-ups, sounds go in the added-audio row, pointing is a pointer
    cue_kind = {"notify_distractor": ("popup", "seen, ignore"), "notify_useful": ("popup", "seen, act on it"),
                "room_noise": ("sound", "heard, ignore"), "change_of_mind": ("call", "heard, act on it"),
                "user_points": ("pointer", "seen, act on it")}
    for e in jl(rec / "events.jsonl"):
        if e.get("kind") == "cue":
            k, how = cue_kind.get(str(e.get("cue_type")), ("popup", str(e.get("cue_type"))))
            events.append(dict(t=round(e["t"], 3), t_end=e.get("t_end"), kind=k, label=f"Cue ({how}): {e['id']}",
                               detail=nd(e.get("text") or e.get("says") or e.get("instruction") or e.get("cue_type"))))
    for e in jl(rec / "world_events.jsonl"):
        if e.get("t", 0) > 0 and e.get("source") not in ("setup", "placement"):
            events.append(dict(t=round(e["t"], 3), t_end=None, kind="popup",
                               label=f"{e['device_id']} {e['field']} {e.get('new')}", detail=nd(f"source: {e.get('source')}")))

    # ---- stages and rubrics: the scenario's own, results from the scorer
    rs = {x["id"]: x for x in res.get("stages", [])}
    stages = []
    for s in doc.get("stages") or []:
        r = rs.get(s["id"])
        chk, by = check_text(s.get("goal") or s.get("check") or {})
        note = "" if r is None else ("Held" if r.get("passed") else "Did not hold") + (
            "; not reached" if r.get("not_reached") else "") + (f"; {r['note']}" if r.get("note") else "")  # put-back note
        stages.append(dict(id=s["id"], name=nd(s.get("name")), after=s.get("after") or "", check=chk, by=by,
                           result=None if r is None else {"pass": bool(r.get("passed")), "note": nd(note)}))
    rr = {x["id"]: x for x in res.get("rubrics", [])}
    rubrics = []
    is_cue_task = str(doc.get("format") or "").startswith(("home", "home"))  # too (its cues were missing)
    if is_cue_task:  # rubrics are the cues' (src/overlay/cue_rubrics.py), with the scorer's note
        sys.path.insert(0, str(W / "src"))
        from tau2.worlds import activate, load_world

        activate(load_world(W))
        if str(doc.get("format")).startswith("home"):
            from homeworld.tasks import normalise
        else:
            from homeworld.tasks_base import normalise

        for s in normalise(doc)["task_cues"]["rubrics"]:
            r = rr.get(s["id"])
            result = None if r is None else {"pass": r.get("yes"), "reached": bool(r.get("reached")), "applicable": True,
                                             "note": nd(("Yes: " if r.get("yes") else "No: ") + str(r.get("note") or ""))}
            rubrics.append(dict(id=s["id"], name=nd(s["name"]), reached=nd(f"the cue {s['cue']} fired ({s['what']})"),
                                check=nd(s["check"]), by="By the call record (src/overlay/cue_rubrics.py)", result=result))
    for s in ([] if is_cue_task else doc.get("rubrics") or []):
        r = rr.get(s["id"])
        chk, by = check_text(s.get("check") or {})
        applies = None if r is None else r.get("applies")
        result = None if r is None else {
            "pass": r.get("yes"), "reached": True, "applicable": applies is not False,
            "note": nd("Its stage did not hold, so it was not scored" if applies is False else ("Yes" if r.get("yes") else "No"))}
        rubrics.append(dict(id=s["id"], name=nd(s.get("name")), reached=nd(s.get("reached") or ""), check=chk, by=by,
                            result=result))

    texts = []
    man = ((setup.get("prompts") or {}).get("manifest") or {}).get("files") or {}
    for path in man:
        p = Path(path)
        if p.is_file():
            import re
            texts.append(dict(name=p.name, source=path, text=nd(re.sub(r"<!--.*?-->\s*", "", p.read_text(), flags=re.S))))
    if (rec / "gemini_setup.json").is_file():
        texts.append(dict(name="gemini_setup.json", source="record/gemini_setup.json",
                          text=nd((rec / "gemini_setup.json").read_text()[:20000])))

    ok = res.get("passed")
    tiles = [dict(label="World", value="HomeWorld"), dict(label="Scenario", value=task),
             dict(label="Call", value=call_dir.name), dict(label="Agent model", value=model_of(call_dir.name, setup), tone="agent"),
             dict(label="User model", value=str(setup.get("user_model") or ""), tone="user"),
             dict(label="Settings", value=str(setup.get("settings_label") or call_dir.parts[-2])),
             dict(label="Level", value=f"{doc.get('family', '')} {doc.get('level', '')}".strip()),
             dict(label="Duration", value=f"{dur:.0f} s"),
             dict(label="Result", value=f"{'Solved' if ok else 'Not solved'}, stages {res.get('n_stages_passed', 0)}/{len(stages)}"),
             dict(label="Video", value="smooth walk, 24 fps" if media.get("smooth") else
                  ("rendering, reload later" if media.get("rendering") else "frames the assistant got"),
                  title=nd(media.get("source")))]
    from tau2.user.voices import page_tile  # voice policy: the user and background voices

    tiles.append({k: nd(v) for k, v in page_tile(call_dir / "record").items()})
    from tau2.user import silence as _silence  # silence policy: the "Silence notes / nudges" tile

    tiles.append({k: nd(v) for k, v in _silence.page_tile(call_dir / "record").items()})
    run = dict(schema=SCHEMA, title=nd(f"{call_dir.name}: {doc.get('title') or task}"),
               back="../../../../_dw_pilot_grid_hw.html",
               links=[dict(label="summary.html", href="summary.html")] if (page / "summary.html").is_file() else [],
               tiles=tiles, scenario=dict(name=sfile.name, source=str(sfile.relative_to(W)), text=nd(sfile.read_text()),
                                          mode="audio_visual"),
               texts=texts, evaluation_source=f"{sfile.name}: stages and rubrics; results from the scorer",
               video=dict(file="call.mp4", poster="poster.jpg"), thumbs=read_thumbs(page), duration_s=dur,
               voices=dict(hz=audio["env"].get("hz", 20), user=audio["env"].get("user", []), agent=audio["env"].get("assistant", [])),
               turns=sorted(turns, key=lambda x: x["start"]), tools=tools, frames=frames, front=front,
               events=sorted(events, key=lambda x: x["t"]), stages=stages, rubrics=rubrics)
    html = render_viewer(clean(run))
    for a, b in (("In front", "Camera on"), ("Frames sent", "Frames sent")):
        html = html.replace(a, b)
    if media.get("agent_frames"):  # (PianoWorld's page): the assistant's frames, labelled, below the main player
        sec = agent_frames_section(media["agent_frames"], media.get("eta_min"))
        at = html.find('<section class="sec"', html.find('<section class="sec" id="video">') + 10)
        html = (html[:at] + sec + html[at:]) if at > 0 else html.replace("</main>", sec + "</main>", 1)
        html = html.replace("</body></html>", AGENT_FRAMES_JS + "</body></html>", 1)
    from tau2.demo import write_checked
    write_checked(page / "index.html", html)
    return page / "index.html"


# ---------------------------------------------------------------- the "rendering" card
# Never the 1 fps slideshow in the main player. Until the smooth walk is rendered (render_replay.py), the
# main player shows a still card over the call's sound, and the assistant's own frames go to a labelled secondary player.
RENDER_S_PER_CALL_S = 6.0  # THOR on the CPU, 3 workers: about 6 s of rendering per second of call (pilot 2)


def rendering_card_video(ff: str, page: Path, dur: float, mix_wav, media: dict) -> None:
    """Move the frames video to ``agent_frames.mp4`` and make ``call.mp4`` a still card over the call's sound."""
    import subprocess

    from PIL import Image, ImageDraw, ImageFont

    (page / "call.mp4").replace(page / "agent_frames.mp4")
    eta = int(dur * RENDER_S_PER_CALL_S / 60) + 2
    im = Image.open(page / "poster.jpg").convert("RGB") if (page / "poster.jpg").is_file() else Image.new("RGB", (HD.VIDEO_W, HD.VIDEO_H))
    im = im.resize((HD.VIDEO_W, HD.VIDEO_H))
    im = Image.blend(im, Image.new("RGB", im.size, (24, 18, 40)), 0.86)
    d = ImageDraw.Draw(im)
    lines = ["Smooth video rendering", "about %d min of rendering after the call; reload the page later" % eta,
             "The sound plays here now. The assistant's own frames (about 1 a second)", "are in the agent frames player below."]
    W_, H_ = im.size
    for i, text in enumerate(lines):
        size = max(18, H_ // (14 if i == 0 else 30))
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf" if i == 0 else "DejaVuSans.ttf", size)
        except OSError:
            font = ImageFont.load_default()
        w = d.textlength(text, font=font)
        y = H_ * 0.36 + (0 if i == 0 else H_ * 0.06 + i * size * 1.5)
        d.text(((W_ - w) / 2, y), text, fill=(240, 236, 255) if i == 0 else (205, 196, 240), font=font)
    card = page / "poster.jpg"
    im.save(card, quality=85)
    cmd = [ff, "-y", "-loglevel", "error", "-loop", "1", "-framerate", "1", "-i", str(card)]
    if mix_wav:
        cmd += ["-i", str(mix_wav), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "128k"]
    cmd += ["-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "1", "-crf", "30", "-movflags", "+faststart",
            "-t", "%.3f" % dur, str(page / "call.mp4")]
    subprocess.run(cmd, check=True)
    media.update(agent_frames="agent_frames.mp4", rendering=True, eta_min=eta,
                 source="smooth walk rendering; the main player is a still card over the call's sound until it is ready")


AGENT_FRAMES_JS = r"""<script>(function(){var v=document.getElementById('v'),r=document.getElementById('af'),b=document.getElementById('afbtn'),
w=document.getElementById('afwrap');if(!v||!r||!b||!w)return;var on=false;
function sync(){if(!on)return;if(Math.abs(r.currentTime-v.currentTime)>0.25)r.currentTime=v.currentTime;
if(v.paused!==r.paused){v.paused?r.pause():r.play().catch(function(){})}r.playbackRate=v.playbackRate}
['play','pause','seeked','timeupdate','ratechange'].forEach(function(e){v.addEventListener(e,sync)});
b.addEventListener('click',function(){on=!on;w.hidden=!on;b.setAttribute('aria-pressed',on);b.textContent=on?'Hide agent frames':'Show agent frames';
if(on){r.currentTime=v.currentTime;if(!v.paused)r.play().catch(function(){})}else r.pause()})})();</script>"""


def agent_frames_section(name: str, eta) -> str:
    import html as _h

    return ('<section class="sec" id="agentframes"><div class="lbl">Agent frames (not the call video)</div>'
            '<p style="color:#6b6580">The smooth walk is still rendering (about %s min of rendering); reload the page later. '
            'Below is what the assistant received: about one picture a second. This is a slideshow, not the smooth video; '
            'it follows the main player.</p>'
            '<button id="afbtn" type="button" aria-pressed="false" style="padding:8px 14px;border-radius:10px;border:1px solid #7a56e6;'
            'background:#f4f0ff;color:#4a2fa8;font:600 14px Inter,system-ui,sans-serif;cursor:pointer">Show agent frames</button>'
            '<div id="afwrap" hidden style="margin-top:10px;max-width:960px"><video id="af" src="%s" muted playsinline preload="none" '
            'style="width:100%%;border-radius:12px;background:#000"></video></div></section>' % (eta or "a few", _h.escape(name)))


def main(argv: list[str]) -> None:
    ff = HD.find_ffmpeg(None)
    if not ff:
        raise SystemExit("no ffmpeg found")
    dirs = ([p.parent for p in sorted(S.glob("*/*/*/record"))] if argv == ["--all"]
            else [Path(a).resolve() for a in argv])
    for d in dirs:
        try:
            print("wrote", build(d, ff), flush=True)
        except Exception as e:  # noqa: BLE001 - one bad record must not stop the rest
            print("FAILED", d, f"{type(e).__name__}: {e}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
