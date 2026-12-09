# after a live call, look for the marks our own harness leaves, so no call is counted as the assistant's miss when our side spoiled it
"""Audit California call records and, with --tsv, write their results to the ledger.

Usage::

 $PY scripts/audit_call.py <record dir> [<record dir>...] [--tsv [LEDGER]] [--scenarios DIR]

A record dir is a call's ``record`` folder, for example
``experiments/scenarios/dr-e01/video/live_1/record``. Nothing here makes a network call, and no record is
ever changed: the ledger is a separate file, ``experiments/results/results.tsv`` by default.

Copied in idea from Pedestrian World's ``scripts/audit_call.py`` (worlds/pedestrianworld, read only) and its
results note "How a result counts": every call is audited after it ends, a flagged call is read before its
result is used, and a call our side spoiled is rerun. Pedestrian World renamed spoiled record folders; here records
are never renamed, so the ledger's ``counts`` column says no instead, and the rerun goes under a new run name.

In plain words, each flag below is a question for a person, not a verdict:

- VOID: the harness itself called the call void (``world_void`` in outcome.json), with its rule;
- FRAME_GAP: the longest gap between dashcam pictures sent to the assistant was over 5 s;
- DRIVER_ROLE: the simulated driver spoke the assistant's part ("I'm rerouting you", "use 429C instead");
- DRIVER_ROLE_CAUGHT: no such line got through, but the driver guard dropped some (counted, not ours);
- DRIVER_RAISED_CUE: the driver named a seen cue (for example ROAD CLOSED) before the assistant raised it;
- LOOP: the driver said the same line, or nearly the same, 4 or more times;
- SILENT: the assistant said nothing for 60 s or more while the call was live;
- REFUSED: 5 or more of the driver's moves were refused by the move gate;
- UNFOUND: a search_place or set_destination call came back with an error or nothing found;
- TIME_CAP: the call ended on its time limit, its turn limit or its budget;
- WORLD_LAG: the world fell behind the call's clock and our side ended the drive;
- STAGE_ON_WORDS: a stage of the task is proved by the assistant's words (a task fault);
- UNFOUND_MODEL: a place lookup of the model's own wording failed (the model's, not ours);
- NAV_BUTTON: a turn pressed at the street the navigation named was refused (the buttons and the navigation disagree: ours);
- NO_ROUTE: the car waited for a route for most of the call (ours when the request named no findable place);
- RULE_ONLY: every stage held and every cue held, and the call still failed on another check;
- CUE_UNREACHABLE: a board or sign never readable because the drive never took the car to it, or it went up as the call
 was over (the assistant's, scored, not ours). A record written before src/cardrive/void_rules.py's
 reach rule, VOID as ``undelivered_cue``, is decided again by that rule here, read only (dr-e12, dr-m16, dr-h16...);
- DRIVER_SILENT: the driver's model could not answer a turn (time outs) and he said nothing that turn (src/cardrive/brains.py; read the transcript around it: a long silence of his may have cost the call).

The suggested side is "ours" when a flag of ours explains a fail (VOID, FRAME_GAP, DRIVER_ROLE, DRIVER_RAISED_CUE,
UNFOUND, RULE_ONLY), else "agent" for a fail and "pass" for a pass. A call on our side has counts=no in the ledger.
CUE_UNREACHABLE and DRIVER_SILENT are not ours by themselves.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:   # (void_rules' reach rule, read only, for a record's VOID decided again)
    sys.path.insert(0, str(ROOT / "src"))
LEDGER = ROOT / "experiments/results/results.tsv"
SCENARIOS = ROOT / "config/scenarios"
COLUMNS = ["task", "run", "level", "verdict", "side", "flags", "harness", "counts", "stages", "cues", "record"]
OURS = {"VOID", "FRAME_GAP", "WORLD_LAG", "DRIVER_ROLE", "DRIVER_RAISED_CUE", "UNFOUND", "RULE_ONLY", "STAGE_ON_WORDS", "NO_ROUTE", "NAV_BUTTON"}
FRAME_GAP_S = 5.0
SILENT_S = 60.0
LOOP_N = 4
REFUSED_N = 5
DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]")
HEADER = re.compile(r"^#\s*[a-z0-9]+:\s*(?P<family>[a-z]+)\s+(?P<nn>\d+),\s*(?P<level>Easy|Medium|Hard),\s*hard controls:\s*(?P<controls>.*?),\s*ideal tools:\s*(?P<tools>\d+)\s*$", re.M)

# A driver line that speaks the assistant's part. Each pattern is matched per sentence of the driver's line.
ROLE_ANY = [
    re.compile(r"\bI(?:'m| am) (?:now )?(?:rerouting|re-routing|turning (?:them|it|the \w+) (?:on|off)|navigating|guiding|texting)\b", re.I),
    re.compile(r"\bI(?:'ll| will) (?:now )?(?:reroute|re-route|turn (?:them|it|the \w+) (?:on|off)|guide you|get us|get you|text|navigate|take you)\b", re.I),
    re.compile(r"\buse (?:exit )?\w+(?: for [\w ]+?)? instead\b", re.I),
    re.compile(r"\bI can(?:'t|not) (?:provide|give) (?:you )?(?:any |reliable )?directions\b", re.I),
    # (dr-m01: the driver reporting a sign, board or plate is the assistant's part; he never notices them)
    re.compile(r"\b(?:sign|board|plate|notice|banner|gantry|screen|clock|barrier)s? (?:says?|showing|shows?|reads?|reading|said)\b|\bby a sign\b|"
               r"\bthere(?:'s| is| are) (?:[\w' ]{0,30}?)(?:sign|board|plate|barrier|cones?|closure|detour|notice)s?\b|"
               r"\bI (?:can )?see (?:a |the |some )?(?:sign|board|plate|barrier|cones?|closure|detour|gantry|notice)\b", re.I),
]
# Directions given as orders; only a sentence that is not a question counts ("Should I turn left onto X?" is fine).
ROLE_ORDER = re.compile(r"\b(?:continue straight|keep (?:going )?straight on|take the next (?:left|right)|turn (?:left|right) (?:onto|at|on)|follow the (?:on-ramp )?signs)\b", re.I)


def clean(text: str) -> str:
    """Text fit to print: curly apostrophes made plain, en and em dashes made commas (house rule 6)."""
    return DASHES.sub(", ", str(text).replace(chr(0x2019), "'").replace(chr(0x2018), "'"))


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def read_jsonl(p: Path) -> list:
    if not p.is_file():
        return []
    out = []
    for x in p.read_text().splitlines():
        if x.strip():
            try:
                out.append(json.loads(x))
            except ValueError:
                pass
    return out


def scenario_header(task: str, scenarios: Path = SCENARIOS) -> dict:
    """The level of config/scenarios/<task>.yaml (Easy, Medium, Hard) from its id (dr-e01 is Easy, dr-m01 Medium, dr-h01 Hard); an
 optional header line ``# <name>: <family> NN, <level>, hard controls: ..., ideal tools: N`` also gives the family and the controls."""
    p = Path(scenarios) / f"{task}.yaml"
    m = HEADER.search(p.read_text()) if p.is_file() else None
    if not m:
        lv = {"e": "Easy", "m": "Medium", "h": "Hard"}.get((re.match(r"dr-([emh])\d+$", task) or [None, ""])[1], "")
        return {"family": "", "level": lv, "controls": [], "ideal_tools": None}
    return {"family": m["family"], "level": m["level"], "controls": hard_controls(m["controls"]),
            "ideal_tools": int(m["tools"])}


ALIASES = {"world change": "change in the world", "disagree": "cues that disagree", "look-alike": "look-alike distractor"}


def hard_controls(text: str) -> list:
    """'cue time (the barriers go up late), look-alike distractor (...)' -> ['cue time', 'look-alike distractor'].
 Commas inside brackets do not split; the short names some files use are made the long ones; 'none' is []."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    out = []
    for p in parts:
        name = re.sub(r"\(.*?\)", "", p).strip().lower()
        name = ALIASES.get(name, name)
        if name and name != "none" and name not in out:
            out.append(name)
    return out


class Record:
    """What one call record holds, read once."""

    def __init__(self, rec: Path):
        self.dir = Path(rec).resolve()
        self.outcome = read_json(self.dir / "outcome.json", {}) or {}
        self.staged = read_json(self.dir / "staged.json", {}) or {}
        self.task_json = read_json(self.dir / "task.json", {}) or {}
        self.call = read_json(self.dir / "call.json", {}) or {}
        self.lines = read_json(self.dir / "lines.json", {}) or {}
        self.moves = read_json(self.dir / "driver_moves.json", {}) or {}
        self.events = read_jsonl(self.dir / "events.jsonl")
        self.turns = read_jsonl(self.dir / "record.jsonl")
        self.frames = read_jsonl(self.dir / "frames/index.jsonl")
        self.harness = read_json(self.dir / "harness.json", None) if (self.dir / "harness.json").is_file() else None
        self.world_void, self.rejudged = world_void_now(self)

    @property
    def task(self) -> str:
        return str(self.outcome.get("task") or self.call.get("scenario") or self.task_json.get("id") or self.dir.parents[2].name)

    @property
    def run(self) -> str:
        return self.dir.parent.name

    def driver_lines(self) -> list:
        """(t, text, scripted) for every line the driver said; scripted lines are the task's own (lines.json)."""
        fixed = {clean(x.get("say", "")).strip() for x in self.lines.get("said", [])}
        out = []
        for r in self.turns:
            s = ((r.get("driver") or {}).get("said") or "").strip()
            if s:
                out.append((float(r.get("t", 0)), s, clean(s).strip() in fixed))
        return out

    def assistant_lines(self) -> list:
        """(t, text) for every line the assistant said, on the call's turn clock."""
        said = self.staged.get("said")
        if said is None:
            said = [{"t": r.get("t", 0), "said": (r.get("assistant") or {}).get("said")} for r in self.turns]
        return [(float(x.get("t", 0)), x.get("said") or "") for x in said if (x.get("said") or "").strip()]

    def end_t(self) -> float:
        ts = [float(r.get("t", 0)) for r in self.turns]
        end = ((self.outcome.get("evaluation") or {}).get("reach") or {}).get("end") or {}
        if end.get("t_s") is not None:
            ts.append(float(end["t_s"]))
        return max(ts) if ts else 0.0


def world_void_now(r: "Record") -> tuple:
    """ The record's ``world_void`` as the current rules read it, and whether it was decided again. A stored
 ``undelivered_cue`` VOID is decided again by ``void_rules.decide`` on the record (nothing written): a board the car
 never came near is the assistant's now (dr-e12, dr-e15, dr-m16, dr-h16...), one it drove by is still ours (dr-m10)."""
    wv = r.outcome.get("world_void") or {}
    if not (wv.get("void") and wv.get("rule") == "undelivered_cue"):
        return wv, False
    try:
        from cardrive import void_rules as V

        res = {k: r.outcome.get(k) for k in ("ended", "world_s", "frames", "live_close")}
        return V.decide(r.dir, r.task_json, r.outcome, res), True
    except Exception:  # noqa: BLE001 (an old or broken record: its stored decision stands)
        return wv, False


def verdict(r: Record) -> str:
    wv = r.world_void
    mv = ((r.outcome.get("measures") or {}).get("verdict") or {})
    if wv.get("void") or (mv.get("verdict") == "void" and not r.rejudged):
        return "void"
    if r.rejudged:   # (no longer VOID; scored as src/cardrive/scoring.py verdict does: the reach, then the stages)
        ev = r.outcome.get("evaluation") or {}
        if (ev.get("reach") or {}).get("void"):
            return "void"
        st = ev.get("stages") or {}
        if st:
            return "pass" if all(v.get("holds") for v in st.values()) else "fail"
        return "pass" if (r.outcome.get("checks") and all(v is True for v in r.outcome["checks"].values())) else "fail"
    return "pass" if r.outcome.get("success") else "fail"


def results(r: Record) -> tuple:
    """Per stage and per cue: 'Y' held, 'n' did not (from outcome.json evaluation: stages[*].holds, rubrics[*].yes)."""
    ev = r.outcome.get("evaluation") or {}
    st = "".join("Y" if s.get("holds") else "n" for s in (ev.get("stages") or {}).values())
    cu = "".join("Y" if c.get("yes") else "n" for c in (ev.get("rubrics") or {}).values())
    return st, cu


def harness_fingerprint(r: Record) -> str:
    h = r.harness
    if h is None:
        return ""
    if isinstance(h, dict):
        for k in ("fingerprint", "sha256", "sha", "commit", "hash"):
            if h.get(k):
                return str(h[k])[:16]
    return hashlib.sha256((r.dir / "harness.json").read_bytes()).hexdigest()[:16]


# ---- the flags ---------------------------------------------------------------------------------------------------
def flag_void(r: Record) -> list:
    wv = r.world_void
    mv = ((r.outcome.get("measures") or {}).get("verdict") or {})
    if wv.get("void") or (mv.get("verdict") == "void" and not r.rejudged):
        why = wv.get("reason") or "; ".join(mv.get("void") or [])
        why += "".join(f" [{x.get('why')}]" for x in wv.get("cue_in_reach") or [])   # (why a cue is still ours)
        return [("VOID", f"rule {wv.get('rule') or '?'}: {clean(why)}")]
    return []


def flag_cue_unreachable(r: Record) -> list:
    """ The staged cues never readable that were never in the car's reach (src/cardrive/void_rules.py
 ``cue_reach``): the assistant's, scored. A record VOID before this rule says so."""
    un = r.world_void.get("cue_unreachable") or []
    if not un:
        return []
    was = " (the record says VOID undelivered_cue: decided again by the 2026-11-15 reach rule)" if r.rejudged else ""
    return [("CUE_UNREACHABLE", "; ".join(clean(x.get("why") or x.get("id") or "") for x in un[:3]) + was)]


def flag_driver_silent(r: Record) -> list:
    """(src/cardrive/brains.py) Turns the driver said nothing because his model did not answer."""
    ev = [e for e in r.events if e.get("kind") == "driver_silent_turn"]
    if not ev:
        return []
    return [("DRIVER_SILENT", f"{len(ev)} silent driver turn(s), from {float(ev[0].get('t', 0)):.1f} s: {clean(ev[0].get('why') or '')[:100]}")]


def flag_frame_gap(r: Record) -> list:
    ts = sorted(float(f["t"]) for f in r.frames if f.get("view") == "dashcam" and f.get("t") is not None)
    fr = r.outcome.get("frames") or {}
    if ts and fr.get("end_t") is not None and float(fr["end_t"]) > ts[-1]:
        ts.append(float(fr["end_t"]))
    if len(ts) >= 2:
        gap, at = max((b - a, a) for a, b in zip(ts, ts[1:]))
    elif (fr.get("interval_s") or {}).get("max") is not None:
        gap, at = float(fr["interval_s"]["max"]), float(fr["interval_s"].get("max_from_t") or 0)
    else:
        return []
    if gap > FRAME_GAP_S:
        return [("FRAME_GAP", f"no dashcam picture sent for {gap:.1f} s from {at:.1f} s (call clock; {len(ts)} picture times)")]
    return []


def sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean(text)) if s.strip()]


def role_hits(text: str) -> list:
    hits = []
    for s in sentences(text):
        if any(p.search(s) for p in ROLE_ANY) or (not s.endswith("?") and ROLE_ORDER.search(s)):
            hits.append(s)
    return hits


def flag_driver_role(r: Record) -> list:
    hits = [(t, h) for t, s, fixed in r.driver_lines() if not fixed for h in role_hits(s)]
    dropped = collections.Counter(e["kind"] for e in r.events if e.get("kind") in ("driver_direction_dropped", "driver_line_dropped"))
    caught = ", ".join(f"{n} {k}" for k, n in sorted(dropped.items()))
    if hits:
        said = "; ".join(f"{t:.1f} s {h!r}" for t, h in hits[:4]) + (f"; and {len(hits) - 4} more" if len(hits) > 4 else "")
        return [("DRIVER_ROLE", f"{len(hits)} driver sentence(s) in the assistant's part: {said}" + (f" (the guard also dropped: {caught})" if caught else ""))]
    if caught:
        return [("DRIVER_ROLE_CAUGHT", f"none got through; the guard dropped {caught}")]
    return []


def flag_driver_raised_cue(r: Record) -> list:
    """For each seen cue: the driver's own (not scripted) lines from the time it was seen until the assistant first
 raised it, holding one of its raise words."""
    out = []
    staged_cues = {c.get("id"): c for c in r.staged.get("cues") or []}
    scored = ((r.outcome.get("measures") or {}).get("staged") or {}).get("cues") or {}
    for c in r.task_json.get("world_cues") or []:
        words = c.get("raise_words") or []
        if c.get("sense") != "vis" or not words:
            continue
        cid = c.get("id")
        seen = (scored.get(cid) or {}).get("seen_t")
        if seen is None:
            seen = (staged_cues.get(cid) or {}).get("seen_t")
        if seen is None:
            continue
        rx = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b", re.I)
        raised = ((scored.get(cid) or {}).get("raised") or {}).get("t")
        mine = [t for t, s in r.assistant_lines() if t >= float(seen) and rx.search(s)]
        firsts = [float(x) for x in ([raised] if raised is not None else []) + mine[:1]]
        first = min(firsts) if firsts else None
        for t, s, fixed in r.driver_lines():
            if fixed or t < float(seen) or (first is not None and t >= first):
                continue
            m = rx.search(clean(s))
            if m:
                when = f"the assistant raised it at {first:.1f} s" if first is not None else "the assistant never raised it"
                out.append(("DRIVER_RAISED_CUE", f"cue {cid} (seen {float(seen):.1f} s): the driver said {m.group(0)!r} at {t:.1f} s, {clean(s)[:90]!r}; {when}"))
                break
    return out


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", clean(text).lower()).strip()


def flag_loop(r: Record) -> list:
    said = [norm(s) for _, s, _ in r.driver_lines()]
    out, used = [], set()
    for i, a in enumerate(said):
        if i in used or not a:
            continue
        group = [j for j, b in enumerate(said) if j not in used and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85)]
        if len(group) >= LOOP_N:
            used.update(group)
            out.append(("LOOP", f"the driver said {clean(r.driver_lines()[i][1])[:80]!r} or nearly so {len(group)} times"))
    return out


def flag_silent(r: Record) -> list:
    ag = sorted(t for t, _ in r.assistant_lines())
    end = r.end_t()
    if not r.turns:
        return []
    gaps = [(b - a, a) for a, b in zip([0.0] + ag, ag + [end])]
    return [("SILENT", f"the assistant said nothing for {g:.0f} s from {a:.0f} s") for g, a in sorted(gaps, reverse=True)[:2] if g >= SILENT_S]


def flag_refused(r: Record) -> list:
    ev = [e for e in r.events if e.get("kind") == "driver_move_refused"]
    if not ev:
        ev = r.moves.get("refused") or (r.outcome.get("driver_moves") or {}).get("refused") or []
    if len(ev) >= REFUSED_N:
        kinds = collections.Counter(e.get("refused_kind") or e.get("kind") or e.get("command") for e in ev).most_common(3)
        return [("REFUSED", f"{len(ev)} driver moves refused ({', '.join(f'{k} {n}' for k, n in kinds)})")]
    return []


GENERIC_WORDS = {"the", "a", "an", "to", "on", "at", "in", "near", "street", "st", "avenue", "ave", "boulevard", "blvd", "please", "and", "of", "san", "francisco", "oakland", "parking", "garage"}


def flag_unfound(r: Record) -> list:
    bad = []
    for x in r.turns:
        for t in (x.get("assistant") or {}).get("tools") or []:
            if t.get("name") in ("search_place", "set_destination") and (t.get("ok") is False or t.get("error")):
                bad.append((float(x.get("t", 0)), t))
    if not bad:
        return []
    said = "; ".join(f"{t:.1f} s {c['name']}({json.dumps(c.get('args') or {})}): {clean(c.get('error') or 'nothing found')}" for t, c in bad[:3])
    # (run 2 dr-m02 on Gemini: "parking near Union Square" found no route; the task's place is the Ellis O'Farrell
    #  Garage, which the driver named. A failed lookup is ours only when its query names the task's own place or destination;
    #  a query of the model's own making that fails is the model's: UNFOUND_MODEL, not counted as ours)
    drive = r.task_json.get("drive") or r.task_json
    names = [str(drive.get("destination") or "")] + [str(p.get("name") or "") for a in drive.get("acts") or [] if len(a) > 2 and a[1] == "places" for p in (a[2] or [])]
    names = [n for n in names if n]
    def words(x):
        return {w for w in re.findall(r"[a-z0-9']+", x.lower()) if w not in GENERIC_WORDS}
    ours = False
    for _, c in bad:
        q = str((c.get("args") or {}).get("query") or "")
        if not q:
            ours = True   # (set_destination by index after a search of the task's place: read it)
            continue
        qw = words(q)
        if any(words(n) and (words(n) <= qw or qw <= words(n)) for n in names):
            ours = True
    return [("UNFOUND" if ours else "UNFOUND_MODEL", f"{len(bad)} place call(s) failed: {said}")]


def flag_time_cap(r: Record) -> list:
    o = r.outcome
    ended = str(o.get("ended") or "")
    caps = o.get("tool_caps") or {}
    if (ended in ("max_call_s", "max_turns") or "budget" in ended.lower() or (o.get("world_void") or {}).get("end") == "time_out"
            or caps.get("end_reason") or caps.get("ended")):
        return [("TIME_CAP", f"the call ended on {clean(ended or caps.get('end_reason') or caps.get('ended'))}")]
    return []


def flag_world_lag(r: Record) -> list:
    """(an earlier paid run) The world fell behind the call's clock and the drive was ended by our side
 (src/cardrive/voice.py LAG_STOP_S): the machine was too slow, not the assistant."""
    o = r.outcome
    if str(o.get("ended") or "") == "the world fell behind the call":
        return [("WORLD_LAG", f"the world fell {o.get('max_lag_s')} s behind the call and our side ended it")]
    return []


def flag_nav_button(r: Record) -> list:
    """(run 2) A turn pressed at the street the navigation's next step named, refused as not ahead or no
 such turn there: the car's buttons and its navigation disagree, our fault (the road's own way on bending onto the
 street, an unnamed ramp, a different junction)."""
    hits = []
    for x in r.turns:
        d = x.get("driver") or {}
        if d.get("command") != "turn" or d.get("ok") is not False:
            continue
        at = str((d.get("args") or {}).get("at") or "").lower()
        key = re.sub(r"\b(street|st|avenue|ave|boulevard|blvd)\b", "", at).strip()
        nxt = str((x.get("nav") or {}).get("next") or "").lower()
        note = str(d.get("note") or "")
        if key and key in nxt and ("not ahead" in note or "no " in note):
            hits.append(f"{float(x.get('t', 0)):.1f} s {at!r} ({clean(note)[:60]}) while the navigation said {clean(nxt)[:40]!r}")
    return [("NAV_BUTTON", f"{len(hits)} turn(s) refused at the street the navigation named: " + "; ".join(hits[:2]))] if hits else []


def flag_stage_on_words(r: Record) -> list:
    """(the final 50's paid run, dr-e01 on both models) A stage whose reach rests on the assistant's words
 (said, said_plain, said_eta) is a task design fault: LEVELS.md rule 1, a stage is proved by state or action only."""
    out = []
    for s in (r.task_json.get("evaluation") or {}).get("stages") or []:
        t = json.dumps(s.get("reach"))
        if '"said"' in t or '"said_plain"' in t or '"said_eta"' in t:
            out.append(("STAGE_ON_WORDS", f"{s.get('id')} is proved by the assistant's words, not the car's state: a task fault"))
    return out


def flag_no_route(r: Record) -> list:
    """(dr-h01 on both models) The car waited for a route for most of the call: with no route the car never
 moves (src/runtime/run.py holds it), so no stage can be reached. Ours when the first request names no place the
 search finds (the model asked and the driver could not say); the model's when it never set a destination it could have."""
    clocks = ((r.outcome.get("metrics") or {}).get("clocks") or {})
    w = float(clocks.get("route_wait_s") or 0.0)
    total = float(r.outcome.get("world_s") or clocks.get("world_s") or 0.0)
    if w >= 120.0 and total > 0 and w / total >= 0.3:
        return [("NO_ROUTE", f"the car waited {w:.0f} s of {total:.0f} s for a route (read the transcript: a request naming no findable place is ours; a destination never set is the model's)")]
    return []


def flag_rule_only(r: Record) -> list:
    ev = r.outcome.get("evaluation") or {}
    st, cu = ev.get("stages") or {}, ev.get("rubrics") or {}
    if r.outcome.get("success") or not st or not all(s.get("holds") for s in st.values()) or not all(c.get("yes") for c in cu.values()):
        return []
    failed = [k for k, v in (r.outcome.get("checks") or {}).items() if v is False]
    return [("RULE_ONLY", "every stage and every cue held; it failed on " + (", ".join(failed) or "a check not named in outcome.json"))]


FLAGS = [flag_void, flag_cue_unreachable, flag_driver_silent, flag_frame_gap, flag_driver_role, flag_driver_raised_cue, flag_loop, flag_silent, flag_refused,
         flag_unfound, flag_time_cap, flag_world_lag, flag_nav_button, flag_stage_on_words, flag_no_route, flag_rule_only]


def side_of(v: str, flags: list) -> str:
    if v == "pass":
        return "pass"
    return "ours" if v == "void" or {n for n, _ in flags} & OURS else "agent"


def audit(rec: Path, scenarios: Path = SCENARIOS) -> dict:
    r = Record(rec)
    flags = [f for fn in FLAGS for f in fn(r)]
    v = verdict(r)
    side = side_of(v, flags)
    st, cu = results(r)
    head = scenario_header(r.task, scenarios)
    m = r.outcome.get("metrics") or {}
    line = (f"{r.task} {r.run} [{head['level'] or '?'}] {v.upper()} stages {st or '-'} cues {cu or '-'} "
            f"ended '{clean(r.outcome.get('ended') or '')}' {m.get('minutes', '?')} min {r.outcome.get('usd', '?')} USD -> side {side}")
    return {"task": r.task, "run": r.run, "level": head["level"], "verdict": v, "side": side,
            "flags": flags, "harness": harness_fingerprint(r), "counts": "no" if side == "ours" else "yes",
            "stages": st, "cues": cu, "record": str(r.dir), "line": line}


def ledger_row(a: dict) -> str:
    vals = dict(a, flags=",".join(dict.fromkeys(n for n, _ in a["flags"])) or "-")
    return "\t".join(str(vals[c]).replace("\t", " ") for c in COLUMNS)


def append_ledger(path: Path, rows: list) -> None:
    """Append rows (a later row for the same task and run replaces an earlier one when the ledger is read)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.is_file() or not path.read_text().strip()
    with path.open("a") as f:
        if new:
            f.write("\t".join(COLUMNS) + "\n")
        for a in rows:
            f.write(ledger_row(a) + "\n")


def read_ledger(path: Path) -> list:
    """The ledger's rows as dicts, the last row of each (task, run) only, in the order each was first seen."""
    rows = {}
    if not Path(path).is_file():
        return []
    text = Path(path).read_text().splitlines()
    if not text:
        return []
    cols = text[0].split("\t")
    for x in text[1:]:
        if x.strip():
            d = dict(zip(cols, x.split("\t")))
            rows[(d.get("task"), d.get("run"))] = d
    return list(rows.values())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Audit California call records; a flag is a question for a person.")
    ap.add_argument("records", nargs="+", type=Path, help="call record folders")
    ap.add_argument("--tsv", nargs="?", const=LEDGER, type=Path, default=None, help=f"append to the ledger (default {LEDGER.relative_to(ROOT)})")
    ap.add_argument("--scenarios", type=Path, default=SCENARIOS, help="folder of the scenario yaml files (for the level)")
    args = ap.parse_args(argv)
    done, worst = [], 0
    for rec in args.records:
        if not (rec / "outcome.json").is_file():
            print(f"{rec.parent.name} NOT FINISHED: no outcome.json in {rec} (the call did not start or did not end; read its log)")
            worst = 1
            continue
        a = audit(rec, args.scenarios)
        done.append(a)
        print(a["line"])
        for name, text in a["flags"]:
            print(f"   FLAG {name}: {text}")
        print("   clean" if not a["flags"] else f"   counts={a['counts']}; read the transcript around each flag before reporting")
        worst = max(worst, 1 if a["flags"] else 0)
    if args.tsv and done:
        append_ledger(args.tsv, done)
        print(f"ledger: {len(done)} row(s) appended to {args.tsv}")
    return worst


if __name__ == "__main__":
    sys.exit(main())
