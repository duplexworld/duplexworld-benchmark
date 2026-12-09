# measure a walk capture's crowd from the simulation state (walk-capture.mjs --measure)
"""Crowd measurements of one walk capture, from its crowd.jsonl and track.jsonl (tools/walk-capture.mjs --measure).

In plain words: the capture writes down, every frame, where every person in the simulation stands and where the
feet of the drawn ones are; this script counts how often people stand inside each other, how close they come to the
walker's eyes, how often a figure is drawn see-through or dithered, and how far planted feet slide.

 python3 web/tools/crowd_measure.py <capture dir> [--label walk3] [--out measure.json]

Measures (24 fps frames unless "agent": the 1 fps frames the model gets, every 24th):
 separation the smallest distance between any two people's centres; pairs closer than 0.45 m (all people, and
 those within 30 m of the walker)
 personal people whose centre is within 0.5 m and 2 m of the walker's eye (horizontal distance)
 dither frames where a figure was drawn with the old ordered dither (anywhere; within 10 m of the eye)
 faded frames where a figure was drawn part see-through (a smooth alpha-to-coverage fade: a door, the far
 blend, the eye safety net), within 10 m
 feet a walking figure's planted foot (the lower one, clearly lower, the same foot in both frames, gait
 above 0.9) should not move: its slide speed (m/s) and the slide per metre walked (old figures: the
 sole's middle; jointed people: the heel or the ball of the foot, whichever moved less)
 frame time the picture's time (draw, supersample scale-down and JPEG), median and p95
"""

import argparse
import json
import math
import sys
from pathlib import Path


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--label", default="")
    ap.add_argument("--out")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--contact", help="old figures: a jsonl of {f, contact: [[id, gap m, standing]]} (tools: ground query)")
    a = ap.parse_args()
    d = Path(a.dir)
    rows = [json.loads(l) for l in (d / "crowd.jsonl").read_text().splitlines() if l.strip()]
    track = [json.loads(l) for l in (d / "track.jsonl").read_text().splitlines() if l.strip()]
    fps = a.fps
    m = {"label": a.label, "frames": len(rows), "agent_frames": len([r for r in rows if r["f"] % fps == 0])}

    min_pair, pairs_all, pairs_near, frames_pairs = math.inf, 0, 0, 0
    agent_pairs_frames = 0
    within05, within2, agent05, agent2, nearest = 0, 0, 0, 0, math.inf
    within05_people, within2_people = 0, 0
    dither_any, dither_near, faded_near, agent_dither_near = 0, 0, 0, 0
    for r in rows:
        ppl = r["people"]
        ex, ez = r["eye"][0], r["eye"][2]
        n = len(ppl)
        here = 0
        # pairs: a 1 m grid
        grid = {}
        for p in ppl:
            grid.setdefault((math.floor(p[1]), math.floor(p[2])), []).append(p)
        for p in ppl:
            gx, gz = math.floor(p[1]), math.floor(p[2])
            for ix in (gx - 1, gx, gx + 1):
                for iz in (gz - 1, gz, gz + 1):
                    for o in grid.get((ix, iz), ()):
                        if o[0] <= p[0]:
                            continue
                        dd = math.hypot(o[1] - p[1], o[2] - p[2])
                        min_pair = min(min_pair, dd)
                        if dd < 0.45:
                            pairs_all += 1
                            here += 1
                            if math.hypot(p[1] - ex, p[2] - ez) < 30:
                                pairs_near += 1
        if here:
            frames_pairs += 1
            if r["f"] % fps == 0:
                agent_pairs_frames += 1
        c05 = c2 = 0
        for p in ppl:
            dd = math.hypot(p[1] - ex, p[2] - ez)
            nearest = min(nearest, dd)
            c05 += dd < 0.5
            c2 += dd < 2.0
        within05_people += c05
        within2_people += c2
        within05 += c05 > 0
        within2 += c2 > 0
        if r["f"] % fps == 0:
            agent05 += c05 > 0
            agent2 += c2 > 0
        dither_any += (r.get("dithered") or 0) > 0
        dither_near += (r.get("ditheredNear") or 0) > 0
        faded_near += (r.get("fadedNear") or 0) > 0
        if r["f"] % fps == 0:
            agent_dither_near += (r.get("ditheredNear") or 0) > 0
    m["separation"] = {"min_pair_m": round(min_pair, 3), "pairs_under_045": pairs_all, "pairs_under_045_within_30m": pairs_near,
                       "frames_with_a_pair_under_045": frames_pairs, "agent_frames_with_a_pair_under_045": agent_pairs_frames}
    m["personal"] = {"nearest_to_eye_m": round(nearest, 3), "frames_someone_within_05m": within05,
                     "frames_someone_within_2m": within2, "agent_frames_within_05m": agent05, "agent_frames_within_2m": agent2,
                     "person_frames_within_05m": within05_people, "person_frames_within_2m": within2_people}
    m["dither"] = {"frames_dithered_any": dither_any, "frames_dithered_within_10m": dither_near,
                   "agent_frames_dithered_within_10m": agent_dither_near, "frames_faded_within_10m": faded_near}

    # feet: a row is [id, left xyz, right xyz, gait] (one sole point a foot, the old rigid figures) or [id, left ankle
    # xyz, left ball xyz, right ankle xyz, right ball xyz, gait] (the jointed people: a foot on the ground pivots about
    # its heel, then its ball, so whichever of the two moved less is the point that should stay put)
    prev = {}
    pos_prev = {}
    slide, walked, speeds = 0.0, 0.0, []
    for r in rows:
        pos = {p[0]: (p[1], p[2]) for p in r["people"]}
        cur = {}
        for f in r["feet"]:
            pid, gait = f[0], f[-1]
            vals = f[1:-1]
            if len(vals) == 6:
                feet = [[vals[0:3]], [vals[3:6]]]
            else:
                feet = [[vals[0:3], vals[3:6]], [vals[6:9], vals[9:12]]]
            lowy = [min(pt[1] for pt in ft) for ft in feet]
            low = 0 if lowy[0] < lowy[1] else 1
            clear = abs(lowy[0] - lowy[1]) > 0.02
            cur[pid] = (feet, gait, low, clear)
            if pid in prev and gait > 0.9 and prev[pid][1] > 0.9 and clear and prev[pid][3] and prev[pid][2] == low:
                s = min(math.hypot(b[0] - a0[0], b[2] - a0[2]) for a0, b in zip(prev[pid][0][low], feet[low]))
                if s < 0.5:          # (a jump, not a slide: a figure re-placed)
                    slide += s
                    speeds.append(s * fps)
                    if pid in pos_prev and pid in pos:
                        walked += math.hypot(pos[pid][0] - pos_prev[pid][0], pos[pid][1] - pos_prev[pid][1])
        prev = cur
        pos_prev = pos
    m["feet"] = {"stance_samples": len(speeds), "median_slide_m_s": round(pct(speeds, 0.5) or 0, 3),
                 "p90_slide_m_s": round(pct(speeds, 0.9) or 0, 3),
                 "slide_per_metre_walked": round(slide / walked, 3) if walked else None}
    # stance: the cm a planted foot moves over one whole stance (from when it becomes the planted foot to when the other
    # does), walking figures only
    runs, cur_run, prev = [], {}, {}
    for r in rows:
        seen = set()
        for f in r["feet"]:
            pid, gait, vals = f[0], f[-1], f[1:-1]
            feet = [[vals[0:3]], [vals[3:6]]] if len(vals) == 6 else [[vals[0:3], vals[3:6]], [vals[6:9], vals[9:12]]]
            lowy = [min(pt[1] for pt in ft) for ft in feet]
            low = 0 if lowy[0] < lowy[1] else 1
            seen.add(pid)
            p = prev.get(pid)
            if p and gait > 0.9 and p[1] == low:
                s = min(math.hypot(b[0] - a0[0], b[2] - a0[2]) for a0, b in zip(p[0][low], feet[low]))
                if s < 0.5:
                    cur_run[pid] = cur_run.get(pid, 0.0) + s
            else:
                if pid in cur_run and cur_run[pid] > 0:
                    runs.append(cur_run[pid] * 100)
                cur_run[pid] = 0.0
            prev[pid] = (feet, low)
        for pid in list(prev):
            if pid not in seen:
                prev.pop(pid)
                cur_run.pop(pid, None)
    m["feet"]["stance_slide_cm"] = {"stances": len(runs), "median": round(pct(runs, 0.5) or 0, 1), "p95": round(pct(runs, 0.95) or 0, 1)}

    # floor: the planted sole against the ground under it (rows' contact, or a --contact file for the old figures)
    walk_gaps, stand_gaps = [], []
    extra = {}
    if a.contact:
        for l in Path(a.contact).read_text().splitlines():
            if l.strip():
                c = json.loads(l)
                extra[c["f"]] = c["contact"]
    for r in rows:
        if r["f"] % 6:              # sampled frames: 4 a second
            continue
        for pid, gap, standing in (r.get("contact") or extra.get(r["f"]) or []):
            (stand_gaps if standing else walk_gaps).append(abs(gap) * 100)
    allg = walk_gaps + stand_gaps
    m["floor_cm"] = {"samples": len(allg), "median": round(pct(allg, 0.5) or 0, 1), "p95": round(pct(allg, 0.95) or 0, 1),
                     "walking_median": round(pct(walk_gaps, 0.5) or 0, 1), "walking_p95": round(pct(walk_gaps, 0.95) or 0, 1),
                     "standing_median": round(pct(stand_gaps, 0.5) or 0, 1), "standing_p95": round(pct(stand_gaps, 0.95) or 0, 1)}
    # turns and level of detail
    m["turns"] = {"spins_over_29deg_a_frame_raw_heading": sum(r.get("spinsRaw", 0) for r in rows),
                  "spins_over_29deg_a_frame_drawn": sum(r.get("spinsDrawn", 0) for r in rows)}
    m["lod"] = {"figure_frames_within_30m": sum(len(r.get("contact") or extra.get(r["f"]) or []) for r in rows if r["f"] % 6 == 0),
                "stand_ins_within_30m": sum(r.get("standInsNear", 0) for r in rows),
                "other_style_figures": sum(r.get("otherStyle", 0) for r in rows)}
    pics = [t["picMs"] for t in track if t.get("picMs") is not None][24:]
    m["frame_ms"] = {"median": pct(pics, 0.5), "p95": pct(pics, 0.95), "max": max(pics) if pics else None}
    out = json.dumps(m, indent=1)
    print(out)
    if a.out:
        Path(a.out).write_text(out + "\n")


if __name__ == "__main__":
    sys.exit(main())
