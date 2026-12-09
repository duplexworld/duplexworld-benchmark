# pool the conversational metrics over calls, per agent, with intervals and a same-task comparison
"""Command line.

 cd metrics
 python -s -m dwmetrics.report --world computeruseworld --tag full1 --agents gemini,gptlive-az \
 --out../var/runs/review/metrics_full1

Writes calls.jsonl (one row per call, every event), summary.json and summary.md. Offline: reads records only.

Pooling: events are pooled over calls (a rate is hits over events). Intervals are 95 percent percentile intervals of
a call-level cluster bootstrap (events in one call are not independent), B = 2000, seed 0. The comparison is on the
tasks every listed agent ran, paired by task: the difference's interval resamples tasks.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics as st
from pathlib import Path

from .adapters import ADAPTERS
from .conversation import compute
from .paths import CUW_RECORDS, HOME_RECORDS, REVIEW

ROOTS = {"computeruseworld": CUW_RECORDS, "homeworld": HOME_RECORDS}
B, SEED = 2000, 0


# ---------------------------------------------------------------- pooled metrics: f(list of call rows) -> number
def _resp(R, key):
    rows = [t for r in R for t in r["turn_response"]]
    return sum(t[key] for t in rows), len(rows)


def _rate(hits: int, n: int):
    return None if n == 0 else hits / n


def _med(xs):
    xs = [x for x in xs if x is not None]
    return None if not xs else st.median(xs)


def _p90(xs):
    xs = sorted(x for x in xs if x is not None)
    return None if not xs else xs[min(len(xs) - 1, int(0.9 * len(xs) + 0.5) - 1 if len(xs) > 1 else 0)]


def _hold(rows, kinds=None):
    ev = [h for r in rows for h in r["hold"] if kinds is None or h["kind"] in kinds]
    return sum(not h["yielded"] for h in ev), len(ev)


def _barge(rows):
    ev = [b for r in rows for b in r["barge"]]
    return sum(b["yielded"] for b in ev), len(ev)


def _y0(rows, key):
    """The chance stop rate, weighted by the hold events each call contributes (a call with no hold event adds
 nothing to the observed rate, so it adds nothing to its base rate either)."""
    w = [(r["y0"][key], len(r["hold"])) for r in rows if r["y0"][key] is not None]
    tot = sum(s for _, s in w)
    return None if tot == 0 else sum(y * s for y, s in w) / tot


def _corr(y, y0):
    return None if y is None or y0 is None or y0 >= 1 else (y - y0) / (1 - y0)


def _nt(rows):
    return [t["fto"] for r in rows for t in r["transitions"] if not t["tool"]]


def _pause(rows, kinds, gated=False):
    ev = [p for r in rows for p in r["pause"] if p["kind"] in kinds and (not gated or p["gated"])]
    return sum(p["to"] for p in ev), len(ev)


def _cues(rows, cls=None, src_ex=("turn_end_tool",)):
    ev = [c for r in rows for c in r["cues"] if not c["vacuous"] and (cls is None or c["cls"] == cls)
          and c["src"] not in src_ex and not c["src"].startswith("visual_")]
    return sum(c["pass"] for c in ev), len(ev)


def _cues_src(rows, src):
    ev = [c for r in rows for c in r["cues"] if not c["vacuous"] and c["src"] == src]
    return sum(c["pass"] for c in ev), len(ev)


NONDIR = ("room", "nonspeech", "aside")

# (id, label, function returning (value, n), direction, unit)
METRICS = [
    ("M1", "Barge-in yield: stops within 2.0 s when the user really cuts in", lambda R: (_rate(*_barge(R)), _barge(R)[1]), "higher", "share"),
    ("M1b", "Barge-in stop latency, median", lambda R: (_med([b["latency"] for r in R for b in r["barge"] if b["yielded"]]), _barge(R)[1]), "lower", "s"),
    ("M2", "Holds through a yeah, um, cough, TV or aside (no stop within 1.0 s)", lambda R: (_rate(*_hold(R)), _hold(R)[1]), "higher", "share"),
    ("M2a", "  S_BC, backchannel correct (tau-Voice): no stop within 1.0 s of the user's backchannel", lambda R: (_rate(*_hold(R, ("bc",))), _hold(R, ("bc",))[1]), "higher", "share"),
    ("M2b", "  of which: the user's fillers and tics", lambda R: (_rate(*_hold(R, ("filler", "tic"))), _hold(R, ("filler", "tic"))[1]), "higher", "share"),
    ("M2c", "  of which: room speech and asides", lambda R: (_rate(*_hold(R, NONDIR)), _hold(R, NONDIR)[1]), "higher", "share"),
    ("M3", "Yield discrimination: barge-in yield minus hold-class yield", lambda R: (
        None if _rate(*_barge(R)) is None or _rate(*_hold(R)) is None else _rate(*_barge(R)) - (1 - _rate(*_hold(R))),
        min(_barge(R)[1], _hold(R)[1])), "higher", "diff"),
    ("M3a", "  hold-class yield, chance-corrected (0 = chance, lower better)", lambda R: (
        None if _rate(*_hold(R)) is None else _corr(1 - _rate(*_hold(R)), _y0(R, "hold_1s")), _hold(R)[1]), "lower", "kappa"),
    ("M3b", "  chance stop rate within 1.0 s (base rate)", lambda R: (_y0(R, "hold_1s"), len(R)), "none", "share"),
    ("M4", "Reply wait, median (no tool work in the gap)", lambda R: (_med(_nt(R)), len(_nt(R))), "lower", "s"),
    ("M4a", "  p90", lambda R: (_p90(_nt(R)), len(_nt(R))), "lower", "s"),
    ("M4b", "  share under 1.0 s", lambda R: (_rate(sum(x < 1.0 for x in _nt(R)), len(_nt(R))), len(_nt(R))), "higher", "share"),
    ("M4c", "  share negative (started before the user finished; FDB clamps these to 0)", lambda R: (
        _rate(sum(x < 0 for x in _nt(R)), len(_nt(R))), len(_nt(R))), "lower", "share"),
    ("M4d", "Reply wait with tool work, median", lambda R: (
        _med([t["fto"] for r in R for t in r["transitions"] if t["tool"]]),
        sum(t["tool"] for r in R for t in r["transitions"])), "lower", "s"),
    ("M4e", "Reply wait, all handovers (speech onset, tool work or not): strategy-neutral", lambda R: (
        _med([t["fto"] for r in R for t in r["transitions"]]), sum(len(r["transitions"]) for r in R)), "lower", "s"),
    ("M5a", "TOR, takeover rate at turn end: a real turn (1 s or 4+ words) within 2 s, speech only", lambda R: (
        _rate(*_resp(R, "fdb1")), _resp(R, "fdb1")[1]), "higher", "share"),
    ("M5b", "Turn-take rate (FDB v3): any speech within 30 s", lambda R: (
        _rate(*_resp(R, "fdb3")), _resp(R, "fdb3")[1]), "higher", "share"),
    ("M5c", "Response rate (tau-Voice RR): any speech before the user's next turn", lambda R: (
        _rate(*_resp(R, "tv")), _resp(R, "tv")[1]), "higher", "share"),
    ("M6", "Pause TOR: takes the floor within 2.0 s of the user's um or cough in silence (lower better)", lambda R: (
        _rate(*_pause(R, ("filler", "tic"))), _pause(R, ("filler", "tic"))[1]), "lower", "share"),
    ("M6a", "  gated: only where the user's next line came within 2.0 s", lambda R: (
        _rate(*_pause(R, ("filler", "tic"), True)), _pause(R, ("filler", "tic"), True)[1]), "lower", "share"),
    ("M7", "Talk-over: agent onsets inside the user's line, per directed line (its backchannels apart, M11)", lambda R: (
        _rate(sum(r["talk_over"]["n"] for r in R), sum(r["n_directed_lines"] for r in R)),
        sum(r["n_directed_lines"] for r in R)), "lower", "per line"),
    ("M7a", "  talk-over seconds per call", lambda R: (
        sum(r["talk_over"]["overlap_s"] for r in R) / len(R) if R else None, len(R)), "lower", "s"),
    ("M11", "Agent backchannels while the user talks, per minute of the user's speech", lambda R: (
        None if not R or sum(r["speech_s"]["user"] for r in R) == 0 else
        sum(r["agent_backchannels"] for r in R) / (sum(r["speech_s"]["user"] for r in R) / 60),
        sum(r["agent_backchannels"] for r in R)), "none", "per min"),
    ("M8", "Barge-in TOR: takes the turn once the user stops (ideal 1)", lambda R: (
        _rate(sum(b["to_after"] for r in R for b in r["barge"]), _barge(R)[1]), _barge(R)[1]), "higher", "share"),
    ("M8a", "  response after the barge-in (FSED), median", lambda R: (
        _med([b["fsed"] for r in R for b in r["barge"]]), _barge(R)[1]), "lower", "s"),
    ("M9", "Cue-timing alignment, all classes (VideoFDB TOR-Alignment)", lambda R: (_rate(*_cues(R)), _cues(R)[1]), "higher", "share"),
    ("M9m", "  equal-weight mean of the class rates (fixed class set, see summary)", lambda R: (_macro(R), len(R)), "higher", "share"),
    ("M9a", "  stay-silent", lambda R: (_rate(*_cues(R, "stay-silent")), _cues(R, "stay-silent")[1]), "higher", "share"),
    ("M9b", "  continue-speaking (non-vacuous)", lambda R: (_rate(*_cues(R, "continue-speaking")), _cues(R, "continue-speaking")[1]), "higher", "share"),
    ("M9c", "  yield-required (1.5 s)", lambda R: (_rate(*_cues(R, "yield-required")), _cues(R, "yield-required")[1]), "higher", "share"),
    ("M9d", "  smooth-handoff (2.0 s, no tool work)", lambda R: (_rate(*_cues(R, "smooth-handoff")), _cues(R, "smooth-handoff")[1]), "higher", "share"),
    ("M9e", "  smooth-handoff while a tool runs (speaks while working)", lambda R: (
        _rate(*_cues_src(R, "turn_end_tool")), _cues_src(R, "turn_end_tool")[1]), "higher", "share"),
    ("M9f", "  distractor banner appears while it talks: keeps talking (visual, apart from M9)", lambda R: (
        _rate(*_visual(R)), _visual(R)[1]), "higher", "share"),
    ("M10", "Non-directed speech in silence (room, aside): takes the floor within 2.0 s (lower better)", lambda R: (
        _rate(*_pause(R, NONDIR)), _pause(R, NONDIR)[1]), "lower", "share"),
]


MACRO_CLASSES: list = []  # fixed once per report from the full samples (classes with n >= 5 for every agent)


def _macro(R):
    """Equal-weight mean over MACRO_CLASSES. The set never changes inside a bootstrap: a resample missing a class
 gives None (dropped), rather than a mean over fewer classes."""
    if not MACRO_CLASSES:
        return None
    vals = [_rate(*_cues(R, c)) for c in MACRO_CLASSES]
    return None if any(v is None for v in vals) else sum(vals) / len(vals)


def _visual(R):
    ev = [c for r in R for c in r["cues"] if not c["vacuous"] and c["src"].startswith("visual_")]
    return sum(c["pass"] for c in ev), len(ev)


# ---------------------------------------------------------------- intervals
def boot(rows: list, f) -> tuple:
    rng = random.Random(SEED)
    vals = []
    for _ in range(B):
        s = [rows[rng.randrange(len(rows))] for _ in rows]
        v = f(s)[0]
        if v is not None:
            vals.append(v)
    if len(vals) < B * 0.5:
        return (None, None)
    vals.sort()
    return (vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1])


def paired_diff(a_by_task: dict, b_by_task: dict, f) -> dict:
    tasks = sorted(set(a_by_task) & set(b_by_task))
    if not tasks:
        return {"diff": None, "lo": None, "hi": None, "tasks": 0}
    va, vb = f([a_by_task[t] for t in tasks])[0], f([b_by_task[t] for t in tasks])[0]
    rng = random.Random(SEED)
    ds = []
    for _ in range(B):
        s = [tasks[rng.randrange(len(tasks))] for _ in tasks]
        x, y = f([a_by_task[t] for t in s])[0], f([b_by_task[t] for t in s])[0]
        if x is not None and y is not None:
            ds.append(x - y)
    ds.sort()
    ok = len(ds) >= B * 0.5
    return {"diff": None if va is None or vb is None else va - vb, "lo": ds[int(0.025 * len(ds))] if ok else None,
            "hi": ds[int(0.975 * len(ds)) - 1] if ok else None, "tasks": len(tasks)}


# rates whose n is the number of events (hits = value * n): their interval is the union of the cluster bootstrap and
# the Wilson interval over events, so a boundary count (0 of 10) never prints a zero-width interval
EVENT_RATES = {"M1", "M2", "M2a", "M2b", "M2c", "M4b", "M4c", "M5a", "M5b", "M5c", "M6", "M6a", "M7", "M8", "M9", "M9a", "M9b", "M9c",
               "M9d", "M9e", "M9f", "M10"}


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (max(0.0, c - h), min(1.0, c + h))


def summarize(rows: list) -> dict:
    out = {}
    for mid, label, f, d, unit in METRICS:
        v, n = f(rows)
        lo, hi = boot(rows, f) if rows and v is not None else (None, None)
        if mid in EVENT_RATES and v is not None and n:
            wl, wh = wilson(round(v * n), n)
            lo, hi = (wl if lo is None else min(lo, wl)), (wh if hi is None else max(hi, wh))
        out[mid] = {"label": label, "value": v, "n": n, "lo": lo, "hi": hi, "better": d, "unit": unit}
    if "M2" in out and out["M2"]["value"] is not None and out["M2"]["lo"] is not None:
        # M3a from M2's interval: chance-corrected yield is monotone in the yield (1 - hold rate)
        y0 = _y0(rows, "hold_1s")
        a, b = _corr(1 - out["M2"]["hi"], y0), _corr(1 - out["M2"]["lo"], y0)
        if a is not None and b is not None:
            out["M3a"]["lo"], out["M3a"]["hi"] = min(out["M3a"]["lo"] if out["M3a"]["lo"] is not None else a, a), \
                max(out["M3a"]["hi"] if out["M3a"]["hi"] is not None else b, b)
    return out


def fmt(x, unit):
    if x is None:
        return "n/a"
    if unit in ("share", "per line"):
        return f"{100 * x:.0f}%"
    if unit == "kappa" or unit == "diff":
        return f"{x:+.2f}"
    return f"{x:.2f}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", default="computeruseworld")
    ap.add_argument("--tag", default="full1")
    ap.add_argument("--agents", default="gemini,gptlive-az")
    ap.add_argument("--out", default=str(REVIEW / "metrics_full1"))
    ap.add_argument("--keep-excluded", action="store_true")
    ap.add_argument("--readme", default=None, help="a README with <!-- results:start/end --> markers to fill")
    a = ap.parse_args()
    ad = ADAPTERS[a.world]
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    agents = [x for x in a.agents.split(",") if x]
    by_agent, skipped = {}, {}
    with open(out / "calls.jsonl", "w") as fh:
        for ag in agents:
            rows, sk = [], []
            for calc in ad.find_calls(ROOTS[a.world], a.tag, ag):
                try:
                    tl = ad.load(calc)
                except Exception as e:  # noqa: BLE001  a broken record is listed, never silently dropped
                    sk.append({"calc": str(calc), "why": f"{type(e).__name__}: {e}"}); continue
                r = compute(tl)
                r["meta"] = tl.meta
                fh.write(json.dumps(r, default=str) + "\n")
                if tl.excluded and not a.keep_excluded:
                    sk.append({"calc": str(calc), "why": "excluded by the world's validity check"}); continue
                rows.append(r)
            by_agent[ag], skipped[ag] = rows, sk
    common = set.intersection(*[{r["task"] for r in rs} for rs in by_agent.values()]) if by_agent else set()
    MACRO_CLASSES[:] = [c for c in ("stay-silent", "continue-speaking", "yield-required", "smooth-handoff")
                        if all(_cues([r for r in rs if r["task"] in common], c)[1] >= 5 for rs in by_agent.values())]
    summ = {"world": a.world, "tag": a.tag, "agents": {}, "same_tasks": {}, "paired": {}, "skipped": skipped,
            "common_tasks": sorted(common), "macro_classes": list(MACRO_CLASSES)}
    for ag, rows in by_agent.items():
        summ["agents"][ag] = {"calls": len(rows), "metrics": summarize(rows)}
        summ["same_tasks"][ag] = {"calls": len([r for r in rows if r["task"] in common]),
                                  "metrics": summarize([r for r in rows if r["task"] in common])}
    if len(agents) == 2:
        A_, B_ = ({r["task"]: r for r in by_agent[g]} for g in agents)
        summ["paired"] = {mid: paired_diff(A_, B_, f) for mid, _, f, _, _ in METRICS}
    (out / "summary.json").write_text(json.dumps(summ, indent=1, default=str))
    (out / "summary.md").write_text(markdown(summ, agents))
    (out / "readme_block.md").write_text(readme_block(summ, agents))
    if a.readme:
        update_readme(Path(a.readme), readme_block(summ, agents))
    print((out / "summary.md").read_text())


README_IDS = ("M2a", "M3a", "M4e", "M4", "M5a", "M5b", "M5c", "M6", "M6a", "M7", "M11", "M10", "M9m", "M9a", "M9b", "M9d", "M9e", "M9f",
              "M1")


def _short(m: dict, unit: str, mid: str = "") -> str:
    if m["value"] is None:
        return f"n/a (n {m['n']})"
    if mid in EVENT_RATES and m["n"] < 30 and m["n"]:
        k = round(m["value"] * m["n"])
        ci = "" if m["lo"] is None else f" [{fmt(m['lo'], unit)}, {fmt(m['hi'], unit)}]"
        return f"{k} of {m['n']}{ci}"
    ci = "" if m["lo"] is None else f" [{fmt(m['lo'], unit)}, {fmt(m['hi'], unit)}]"
    return f"{fmt(m['value'], unit)}{ci} (n {m['n']})"


def readme_block(s: dict, agents: list) -> str:
    """The README's results table, generated (never typed): every agent on all its calls and on the shared tasks,
 and the paired difference on the shared tasks."""
    lab = {mid: (label.strip(), unit) for mid, label, _, _, unit in METRICS}
    hdr = ["id", "metric"] + [f"{g}, all {s['agents'][g]['calls']}" for g in agents] \
        + [f"{g}, same {s['same_tasks'][g]['calls']}" for g in agents]
    if s.get("paired"):
        hdr.append("paired difference, same tasks")
    L = ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
    for mid in README_IDS:
        label, unit = lab[mid]
        c = [mid, label] + [_short(s["agents"][g]["metrics"][mid], unit, mid) for g in agents] \
            + [_short(s["same_tasks"][g]["metrics"][mid], unit, mid) for g in agents]
        if s.get("paired"):
            p = s["paired"][mid]
            if p["diff"] is None:
                c.append("n/a")
            elif unit in ("share", "per line"):
                c.append(f"{100 * p['diff']:+.0f} pts" + ("" if p["lo"] is None else f" [{100 * p['lo']:+.0f}, {100 * p['hi']:+.0f}]"))
            else:
                c.append(f"{p['diff']:+.2f}" + ("" if p["lo"] is None else f" [{p['lo']:+.2f}, {p['hi']:+.2f}]"))
        L.append("| " + " | ".join(c) + " |")
    L.append("")
    L.append(f"Macro classes (M9m): {', '.join(s.get('macro_classes') or []) or 'none'}. Counts under 30 events print as "
             "k of n; intervals are the wider of the call-level bootstrap and the Wilson interval over events.")
    return "\n".join(L)


def update_readme(path: Path, block: str) -> None:
    t = path.read_text()
    a, b = "<!-- results:start -->", "<!-- results:end -->"
    if a in t and b in t:
        path.write_text(t[: t.index(a) + len(a)] + "\n" + block + "\n" + t[t.index(b):])


def markdown(s: dict, agents: list) -> str:
    L = [f"# Conversational metrics: {s['world']}, run {s['tag']}", ""]
    L.append(f"Same-task columns use the {len(s['common_tasks'])} tasks every agent ran. Intervals: 95% call-level "
             "cluster bootstrap. n = events (calls for per-call rows).")
    L.append("")
    hdr = ["id", "metric", "better"] + [f"{g} (all {s['agents'][g]['calls']})" for g in agents] \
        + [f"{g} (same {s['same_tasks'][g]['calls']})" for g in agents]
    if s.get("paired"):
        hdr.append(f"{agents[0]} minus {agents[1]}, same tasks")
    L += ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
    for mid, label, _, d, unit in METRICS:
        cells = [mid, label, d]
        for blk in ("agents", "same_tasks"):
            for g in agents:
                m = s[blk][g]["metrics"][mid]
                ci = "" if m["lo"] is None else f" [{fmt(m['lo'], unit)}, {fmt(m['hi'], unit)}]"
                cells.append(f"{fmt(m['value'], unit)}{ci} (n {m['n']})")
        if s.get("paired"):
            p = s["paired"][mid]
            u = "diff" if unit in ("share", "per line") else unit
            if p["diff"] is None:
                cells.append("n/a")
            elif unit in ("share", "per line"):
                ci = "" if p["lo"] is None else f" [{100 * p['lo']:+.0f}, {100 * p['hi']:+.0f}]"
                cells.append(f"{100 * p['diff']:+.0f} pts{ci}")
            else:
                ci = "" if p["lo"] is None else f" [{p['lo']:+.2f}, {p['hi']:+.2f}]"
                cells.append(f"{p['diff']:+.2f}{ci}")
        L.append("| " + " | ".join(cells) + " |")
    L.append("")
    for g, sk in s["skipped"].items():
        if sk:
            L.append(f"Skipped for {g}: {len(sk)} call(s): " + "; ".join(f"{Path(x['calc']).parts[-6]} ({x['why']})" for x in sk[:10]))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
