# after a live call, the signatures of OUR failures, so no call is reported as the agent's miss when the harness spoiled it
"""Usage: ``python3 scripts/audit_call.py <call record dir> ...`` (any Python). Prints the result line and every flag.

In plain words: before a call's result goes in a table, look for the marks a harness fault leaves:

- REFUSED: a run of 10 or more refused moves of the user (the move gate read the agent wrong);
- SILENT: the agent silent 60 s or more while the call was live (often the other side of REFUSED);
- STILL: the user walked under 5 m in the first 180 s of a stage that was asked for;
- SHORT_CROSS: a "crossed" walk end after under 6 m of walking;
- LOOP: the user said the same line 4 or more times;
- INPLACE_WALK: the agent said "in place" or "without walking" and the user walked on within 2 s;
- VOID: the harness's own VOID verdict;
- REPEAT_TURN, WALK_THROUGH, DROPPED: harness faults seen in Easy calls.
A flag is a question, not a verdict: read the transcript around it before calling the call ours or the agent's.
"""
from __future__ import annotations

import collections
import json
import math
import re
import sys
from pathlib import Path

IN_PLACE = re.compile(r"\b(?:in place|on the spot|without (?:walking|moving)|(?:don'?t|do not) (?:walk|move)(?: yet)?)\b", re.I)


def jl(p: Path) -> list:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


def audit(rec: Path) -> tuple:
    st = json.loads((rec / "stages.json").read_text())
    ev, tr, tx = jl(rec / "events.jsonl"), jl(rec / "track.jsonl"), jl(rec / "transcript.jsonl")
    stages = st["stages"]
    line = "%s %s stops %d, in time %d, cues %d, end %s %ss, walked %s vs shortest %s" % (
        rec.parent.name, "".join("Y" if s.get("passed") else ("n" if s.get("requested_t") is not None else "-") for s in stages),
        sum(bool(s.get("passed")) for s in stages), sum(bool(s.get("passed") and not s.get("over_limit")) for s in stages),
        sum(bool(r.get("yes")) for r in st.get("rubrics", [])), st["reach"]["end"].get("reason"), round(st["reach"]["end"].get("t_s") or 0),
        [s.get("walked_m") for s in stages], [s.get("oracle_m") for s in stages])
    flags = []
    if st["reach"].get("void"):
        flags.append("VOID: " + "; ".join(st["reach"].get("void_reasons") or []))
    # REFUSED: the longest run of refusals with no successful user move between
    run = best = 0
    for e in ev:
        if e["kind"] == "user_move_refused":
            run += 1
            best = max(best, run)
        elif e["kind"] == "user_move" and e.get("ok"):
            run = 0
    if best >= 10:
        flags.append(f"REFUSED: {best} refused moves in a row ({collections.Counter(e.get('why') for e in ev if e['kind'] == 'user_move_refused').most_common(2)})")
    ag = sorted(float(x.get("t0", 0)) for x in tx if x.get("speaker") == "agent")
    end_t = float(st["reach"]["end"].get("t_s") or (tr[-1]["t"] if tr else 0))
    gaps = [(b - a, a) for a, b in zip(ag, ag[1:] + [end_t])]
    for g, a in sorted(gaps, reverse=True)[:2]:
        if g >= 60:
            flags.append(f"SILENT: the agent said nothing for {g:.0f} s from {a:.0f} s")
    for s in stages:
        t0 = s.get("requested_t")
        if t0 is None:
            continue
        rows = [r for r in tr if t0 <= r["t"] <= t0 + 180]
        m = sum(math.dist((a["x"], a["z"]), (b["x"], b["z"])) for a, b in zip(rows, rows[1:]))
        if rows and rows[-1]["t"] - t0 >= 170 and m < 5 and not s.get("passed"):
            flags.append(f"STILL: {s['id']}: the user walked {m:.1f} m in the first 180 s")
    for e in ev:
        if e["kind"] == "walker_walk_end" and e.get("why") == "crossed" and (e.get("walked_m") or 99) < 6:
            flags.append(f"SHORT_CROSS: a crossing of {e.get('walked_m')} m at {e['t']:.0f} s")
    said = collections.Counter(x["text"].strip() for x in tx if x.get("speaker") == "user")
    for k, n in said.items():
        if n >= 4 and not k.startswith("I'm at "):
            flags.append(f"LOOP: the user said {k!r} {n} times")
    for x in tx:
        if x.get("speaker") == "agent" and IN_PLACE.search(x.get("text", "")):
            t1 = float(x.get("t1") or x.get("t0") or 0)
            if any(e["kind"] == "user_move" and e.get("move") == "walk" and e.get("ok") and t1 <= e["t"] <= t1 + 6 for e in ev):
                flags.append(f"INPLACE_WALK: walked on after {x['text'][:60]!r} at {t1:.0f} s")
    # the three classes of harness fault found in Easy calls
    rep = [e for e in ev if e["kind"] == "user_move" and "you do not turn again" in str(e.get("text"))]
    if len(rep) >= 3:
        flags.append(f"REPEAT_TURN: {len(rep)} turns refused as repeats (from {rep[0]['t']:.0f} s); check the user was not facing a road or a building")
    run = best = 0
    for e in ev + [{"kind": "walker_walk_end"}]:
        if e["kind"] == "walk_crossing":
            run += 1
        elif e["kind"] == "walker_walk_end" or (e["kind"] == "user_move" and e.get("move") == "stop"):
            best, run = max(best, run), 0
    if best >= 3:
        flags.append(f"WALK_THROUGH: {best} crossings in one walk with no stop")
    # (ped_m08, ped_m09, ped_e11) both sides silent 60 s or more while nobody walked
    ends = [e["t"] for e in ev if e["kind"] == "walker_walk_end"]
    last = 0.0
    for a, b in sorted((float(x["t0"]), float(x.get("t1") or x["t0"])) for x in tx) + [(end_t, end_t)]:
        moved = sum(math.dist((p["x"], p["z"]), (q["x"], q["z"])) for p, q in zip(tr, tr[1:]) if last <= p["t"] <= a)   # (ped_h08: a 74 s avenue block)
        if a - last >= 60 and not any(last < w < a for w in ends) and moved < 10.0:
            flags.append(f"MUTE: nobody spoke or walked for {a - last:.0f} s from {last:.0f} s")
        last = max(last, b)
    # (ped_h07 and the 03:08 to 04:13 calls) two turns the same way with no agent line between: one instruction made twice
    ag_t = sorted(float(x["t0"]) for x in tx if x.get("speaker") == "agent")
    tn = [(e["t"], (e.get("args") or {}).get("direction")) for e in ev if e["kind"] == "user_move" and e.get("move") == "turn" and e.get("ok")
          and "already" not in str(e.get("text")) and (e.get("args") or {}).get("direction") in ("left", "right")]
    for (t1, d1), (t2, d2) in zip(tn, tn[1:]):
        if d1 == d2 and not any(t1 < a < t2 for a in ag_t):
            flags.append(f"DOUBLE_TURN: turned {d1} twice on one agent line ({t1:.0f} s and {t2:.0f} s)")
    dr = [e for e in ev if e["kind"] == "user_line_dropped"]
    if len(dr) >= 5:
        flags.append(f"DROPPED: {len(dr)} user lines dropped ({collections.Counter(e.get('why', '')[:40] for e in dr).most_common(1)})")
    return line, flags


def main(argv) -> int:
    worst = 0
    for a in argv:
        if not (Path(a) / "stages.json").is_file():
            print(f"{Path(a).parent.name} NOT FINISHED: no stages.json (the call did not start or did not end; read its log)")
            worst = max(worst, 1)
            continue
        line, flags = audit(Path(a))
        print(line)
        for f in flags:
            print("   FLAG " + f)
        print("   clean" if not flags else "   -> read the transcript around each flag before reporting")
        worst = max(worst, len(flags))
    return 1 if worst else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
