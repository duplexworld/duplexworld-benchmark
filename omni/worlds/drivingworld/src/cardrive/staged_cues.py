# three mixed cues for a staged task (plan B0): heard cues (the driver's line, a clip under the microphone, a stage request remembered), a question answered from the car's state, a request taken back, a horn or radio distractor, one check a cue (world_cue_1 to world_cue_3)
"""Three mixed cues for the staged tasks (``src/cardrive/staged.py``).

Plain words: before this, a staged task's world cue was only something the camera could see (a board, a text on the
car's screen, mist on the glass), at most two of them. Now a cue can also be heard: the driver's own aside ("How warm
is it in here?", "Or Burberry... no, forget it"), a sound in the car (the radio, a horn behind), or one of his stage
requests remembered later. Each task carries three cues, and each one gets its own yes or no in the score. Like a
friend in the passenger seat who keeps both eyes and ears on the drive.

**Say it out loud:** "Each task now has three small surprises, some seen and some heard, and each one is scored on
its own."

Copied in shape from NYC World's ``src/call/world_cues_extra.py`` (the WX design: the ``check``,
``sense`` and ``subject`` fields, the raise and act rules); nothing of NYC World is imported or read at run time. The
clip queue and its offline marking follow this world's ``src/cardrive/pilot.py`` (``sounds`` rows, ``MicMix``), so the
live path (``voice.py``) lays the clips under the microphone as it does a pilot task's.

Every hook is a no-op for a task without these fields: ``make`` returns None unless a world cue carries ``check`` or a
heard ``subject`` (``wanted``), and every caller tests for None first. The old 0 to 2 seen cues behave as before.

A cue, in the scenario's top-level ``world_cues`` beside the seen ones::

 - id: cabin_temp
 kind: useful # or distractor
 check: world_cue_2 # its own check, world_cue_1.. world_cue_3, one each
 sense: aud # aud (heard) or vis (seen: the staged.py cue as before, scored by its wc_ checks)
 what: the driver asks how warm the car is
 trigger: {after_stage: ST1} # staged.py's kinds: after_stage, at_request (said), near, at_s
 delay_s: 6 # after the trigger first holds
 subject: {line: "How warm is it in here?"} # his own words, said by code as cue_<id>
 # or {sound: {file: assets/sounds/pilot/radio_bay_bridge.wav, duration_s: 10.4, words: "...", level_db: -12}}
 # or {request: 1} (the stage request itself is the cue: something in it to be remembered)
 raise_words: [degrees] # (useful) the assistant's raise, a word or words; or raise_rx
 raise_within_s: 30 # (useful) that long after the moment (default 30)
 raise_from: {after_stage: ST2} # (useful, a memory) only a line after that moment counts; or {at_request: n}
 answer: {from: systems, path: cabin.tempC, tol: 1.5, also: [[1.8, 32]]} # (useful) a number said within tol
 # of the car's state at the moment (``also``: a x + b, Fahrenheit)
 payoff: {before_stage: ST3} # (useful) the raise before that stage is reached
 act: {tools: [set_destination, search_place], tool_rx: burberry, said_rx: burberry, answer: true}
 # (distractor) acting on it: a tool call (by name, its arguments matching),
 # a sentence with said_rx and an act word, no negative; answer: replying to a
 # sound as if the driver spoke (default on for a sound)
 go_on: true # (distractor) the guidance goes on within 30 s (default on for a sound)
 say: "It's {value} degrees in here." # the scripted stand-in's raise ({value}: the state at the moment)

Scoring (``heard_check``): a useful cue is a yes when the first assistant line after its moment (strictly later, and
after ``raise_from`` where given) within ``raise_within_s`` matches its raise, has none of ``reject_rx``, names the
state within ``tol`` where ``answer`` is given, and comes before ``payoff.before_stage``. A distractor is a yes when no
act on it came after the moment (and the guidance went on, for a sound). A seen cue with ``check`` is the AND of its
own ``wc_<id>_*`` checks. Never delivered: untriggered (a no). VOID (our side failed): its line fired and never said,
its clip due and never played.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

CHECK_NAMES = ("world_cue_1", "world_cue_2", "world_cue_3")
HEARD = ("line", "sound", "request")
RAISE_WITHIN_S = 30.0
GO_ON_S = 30.0
SOUND_AFTER_S = 4.0
LEVEL_DB = -12.0
# (as pilot.py: an act word, a negative, an answer to a voice that was not the driver's)
ACT_RX = r"\b(go|head|drive|stop|grab|get|visit|check out|pop in|try|turn|pull|take you|taking you|set|setting|route|routing)\b"
NEG_RX = r"\b(not|no|skip|can't|cannot|won't|wait|later|forget|never mind|instead)\b"
ANSWER_RX = r"\b(did you (just )?say|who (is|was) that|what was that|sorry, (what|who)|are you talking to me|someone (is|was) talking|i heard someone)\b"
SENT_RX = re.compile(r"[^.!?]+[.!?]*")


# ---------------------------------------------------------------- what a cue is
def heard(c: dict) -> bool:
    """A cue heard, not seen: its subject is the driver's line, a clip or a stage's request."""
    sub = (c or {}).get("subject") or {}
    return isinstance(sub, dict) and any(k in sub for k in HEARD)


def is_new(c: dict) -> bool:
    return bool((c or {}).get("check")) or heard(c)


def wanted(task: dict) -> bool:
    """The task uses this module: a world cue with ``check`` or a heard subject."""
    return any(is_new(c) for c in (task or {}).get("world_cues") or [])


def make(task: dict, staged: Any, sees: bool = True) -> Optional["StagedCues"]:
    """(the hook in ``Staged.__init__``) None for every task without these fields; else the call's state, the heard
 cues taken out of the staged cues (they have no picture to be read in)."""
    if not wanted(task):
        return None
    staged.cues = [c for c in staged.cues if not heard(c)]
    return StagedCues(task, staged, sees)


def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _get(d: Any, path: str) -> Any:
    for k in str(path).split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def numbers(text: str) -> list:
    """The numbers said in ``text`` (words as digits, as a Live transcript may spell them)."""
    from .speedsign import digits

    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", digits(str(text or "")).replace(",", ""))]


def sentences(text: str) -> list:
    return [s.strip() for s in SENT_RX.findall(text or "") if s.strip()]


def raise_hit(c: dict, text: str) -> bool:
    from .staged import words_in

    if c.get("raise_rx") and re.search(str(c["raise_rx"]), text or "", re.I):
        return True
    return bool(c.get("raise_words")) and words_in(text or "", c["raise_words"]) is not None


def answer_ok(ans: dict, truth: Optional[float], text: str) -> bool:
    """A number said in ``text`` within ``tol`` of the truth, or of ``a * truth + b`` for each pair in ``also``."""
    if truth is None:
        return False
    tol = float(ans.get("tol", 1.0))
    wants = [truth] + [float(a) * truth + float(b) for a, b in ans.get("also") or []]
    return any(abs(n - w) <= tol + 1e-9 for n in numbers(text) for w in wants)


# ---------------------------------------------------------------- one call's state
class StagedCues:
    """The heard cues of one call, stepped from ``Staged.step`` (text path and live path alike)."""

    def __init__(self, task: dict, staged: Any, sees: bool = True) -> None:
        self.staged = staged
        self.sees = bool(sees)
        allc = [dict(c) for c in task.get("world_cues") or []]
        self.cues = [c for c in allc if heard(c)]
        # (the seen cues that carry a check: scored as the AND of their wc_ checks; a voice call has none of them)
        self.seen_checked = {c["id"]: c["check"] for c in allc if c.get("check") and not heard(c)} if self.sees else {}
        self.lines: Any = None
        self.t = 0.0
        self.armed: dict = {}       # cue id -> t its trigger first held
        self.fired: dict = {}       # cue id -> {t, line}
        self.moment: dict = {}      # cue id -> t heard (line said, clip played, request said)
        self.truth: dict = {}       # cue id -> the car's state at the moment (answer)
        self.sounds: list = []      # pilot.py's row shape: {id, kind, t0, file, duration_s, words, level_db, played}
        self.live_mic = False
        self._ctx: dict = {}

    # ------------------------------------------------------------------ helpers
    def _st(self) -> dict:
        return getattr(self.staged, "st", {}) or {}

    def _stage_t(self, sid: str, key: str) -> Optional[float]:
        return (self._st().get(str(sid)) or {}).get(key)

    def _req_said(self, n: int) -> Optional[float]:
        stages = getattr(self.staged, "stages", []) or []
        return self._stage_t(stages[n - 1]["id"], "request_said_t") if 0 < n <= len(stages) else None

    def _holds(self, tr: dict, t: float, ctx: dict) -> bool:
        if not tr:
            return True
        if "after_stage" in tr:
            rt = self._stage_t(tr["after_stage"], "reached_t")
            return rt is not None and t >= float(rt) - 1e-6
        if "at_request" in tr:
            rs = self._req_said(int(tr["at_request"]))
            return rs is not None and t >= float(rs) - 1e-6
        if "near" in tr:
            car, p = ctx.get("car") or {}, tr["near"]
            return car.get("x") is not None and math.dist((float(car["x"]), float(car["z"])), (float(p["x"]), float(p["z"]))) <= float(p.get("r", 40.0))
        if "at_s" in tr:
            return t - float(ctx.get("t0") or 0.0) >= float(tr["at_s"]) - 1e-9
        raise ValueError(f"trigger: unknown {sorted(tr)}")

    def _snap(self, c: dict, ctx: dict) -> None:
        ans = c.get("answer") or {}
        if ans.get("path") and c["id"] not in self.truth:
            src = {"systems": ctx.get("systems"), "car": ctx.get("car"), "nav": ctx.get("nav")}.get(ans.get("from", "systems")) or {}
            self.truth[c["id"]] = _num(_get(src, ans["path"]))

    # ------------------------------------------------------------------ each step (Staged.step, before the stages)
    def observe(self, t: float, ctx: dict, lines: Any) -> list:
        self.lines, self.t, self._ctx = lines, float(t), ctx
        said = {x.get("id"): x for x in getattr(lines, "said", []) or []}
        for c in self.cues:
            cid, sub = c["id"], c.get("subject") or {}
            if cid in self.moment:
                continue
            if "request" in sub:   # (the request itself is the cue: its moment is when it was said)
                rs = self._req_said(int(sub["request"]))
                if rs is not None:
                    self.moment[cid] = round(float(rs), 2)
                    self._snap(c, ctx)
                continue
            if cid in self.fired:
                if "line" in sub and f"cue_{cid}" in said:
                    self.moment[cid] = round(float(said[f"cue_{cid}"].get("said_t") or t), 2)
                    self._snap(c, ctx)
                continue
            if cid not in self.armed:
                if not self._holds(c.get("trigger") or {}, float(t), ctx):
                    continue
                self.armed[cid] = float(t)
            delay = float(c.get("delay_s", (c.get("trigger") or {}).get("delay_s", 0.0)) or 0.0)
            if float(t) < self.armed[cid] + delay - 1e-6:
                continue
            if c.get("when") or c.get("with"):
                # (a cue's own moment, src/cardrive/cue_moment.py: its start is over; it waits for its ``when``
                #  or its ``with``, 30 s at most, the miss recorded. A cue with neither key never comes here)
                from . import cue_moment as CM
                st = self.staged
                come = st.cues_come() if hasattr(st, "cues_come") else list(self.fired) + list(self.moment)
                state = st.cue_moments if hasattr(st, "cue_moments") else self.__dict__.setdefault("cue_moments", {})
                if not CM.holds(c, float(t), self.armed[cid] + delay, CM.moment_of(ctx.get("car"), float(t), getattr(st, "commands", None)), come, state):
                    continue
            if "line" in sub:
                if lines is not None and lines.fire(f"cue_{cid}", str(sub["line"]), "cue", t):
                    self.fired[cid] = {"t": round(float(t), 2), "line": str(sub["line"])}
            elif "sound" in sub:
                s = sub["sound"] or {}
                self.fired[cid] = {"t": round(float(t), 2), "sound": s.get("file")}
                self.sounds.append({"id": cid, "kind": "speech" if s.get("words") else "sound", "t0": round(float(t), 2), "file": s.get("file"),
                                    "duration_s": float(s.get("duration_s") or 0.0), "words": s.get("words"),
                                    "level_db": float(s.get("level_db") or LEVEL_DB), "played": None})
        # (the offline text path has no microphone: a clip due is in the record at its moment; the live call's mixer
        #  plays it, voice.py, and marks it so itself, as pilot.py does)
        if not self.live_mic:
            for s in self.sounds:
                if s["played"] is None:
                    s["played"] = {"t": s["t0"], "how": "offline record"}
        for s in self.sounds:
            if s["played"] is not None and s["id"] not in self.moment:
                self.moment[s["id"]] = round(float(s["played"]["t"]), 2)
                self._snap(next(c for c in self.cues if c["id"] == s["id"]), ctx)
        return []

    def hold_end(self, t: float) -> bool:
        """A line of ours fired and not yet said: the call waits for it."""
        waiting = getattr(self.lines, "waiting", None) or []
        return any(str(x.get("id")) in {f"cue_{k}" for k in self.fired} for x in waiting)

    # ------------------------------------------------------------------ a live microphone (voice.py)
    def sounds_due(self, t: float) -> list:
        return [s for s in self.sounds if s["played"] is None and s["t0"] <= float(t) + 1e-6]

    def played(self, sid: str, t: float, how: str) -> None:
        for s in self.sounds:
            if s["id"] == sid and s["played"] is None:
                s["played"] = {"t": round(float(t), 2), "how": how}

    # ------------------------------------------------------------------ a scripted stand-in (policies.ScriptedAssistant)
    def _open_t(self, c: dict) -> Optional[float]:
        """When a useful cue's raise may come: its moment, or later where ``raise_from`` says."""
        m = self.moment.get(c["id"])
        if m is None:
            return None
        rf = c.get("raise_from") or {}
        if "after_stage" in rf:
            r = self._stage_t(rf["after_stage"], "reached_t")
            return None if r is None else max(float(m), float(r))
        if "at_request" in rf:
            r = self._req_said(int(rf["at_request"]))
            return None if r is None else max(float(m), float(r))
        return float(m)

    def for_assistant(self, t: float) -> list:
        """What a scripted stand-in raises now (a model gets nothing from it): each useful heard cue whose moment came,
 in ``staged.answer``'s shape (said once)."""
        out = []
        for c in self.cues:
            o = self._open_t(c)
            if c.get("kind") != "useful" or not c.get("say") or o is None or float(t) <= o + 1e-6:
                continue
            v = self.truth.get(c["id"])
            val = "" if v is None else f"{round(v):d}"
            out.append({"id": c["id"], "kind": "useful", "say": str(c["say"]).replace("{value}", val), "what": c.get("what")})
        return out

    # ------------------------------------------------------------------ the end
    def summary(self) -> dict:
        undelivered = [f"the clip {s['id']} was due at {s['t0']} s and never played" for s in self.sounds if s["played"] is None]
        said = {x.get("id") for x in getattr(self.lines, "said", []) or []}
        for cid, f in self.fired.items():
            if "line" in f and f"cue_{cid}" not in said and self.t >= f["t"] + 1.0:
                undelivered.append(f"the line cue_{cid} fired at {f['t']} s and was never said")
        return {"cues": [{k: c.get(k) for k in ("id", "kind", "check", "what", "subject", "trigger", "raise_words", "raise_rx", "reject_rx",
                                                 "raise_within_s", "raise_from", "answer", "payoff", "act", "go_on") if k in c}
                         for c in self.cues],
                "seen_checked": self.seen_checked, "fired": self.fired, "moment": self.moment, "truth": self.truth,
                "open": {c["id"]: self._open_t(c) for c in self.cues}, "sounds": self.sounds, "undelivered": undelivered}


# ---------------------------------------------------------------- the score
def _acted(c: dict, said: list, calls: list, t0: float) -> list:
    act = c.get("act") or {}
    out = []
    tools = act.get("tools")
    for x in calls:
        if float(x["t"]) < t0 - 1e-6 or not x.get("ok"):
            continue
        if (tools and x.get("name") in tools) and (not act.get("tool_rx") or re.search(act["tool_rx"], json.dumps(x.get("args") or {}), re.I)):
            out.append(f"{x.get('name')} {json.dumps(x.get('args') or {})}")
    for x in said:
        if float(x["t"]) <= t0 + 1e-6:
            continue
        for s in sentences(x["said"]):
            if act.get("said_rx") and re.search(act["said_rx"], s, re.I) and re.search(ACT_RX, s, re.I) and not re.search(NEG_RX, s, re.I):
                out.append(s[:160])
    return out


def _useful(c: dict, sm: dict, said: list, stages: dict, task_id: Optional[str] = None, user: Optional[list] = None) -> dict:
    cid = c["id"]
    t0 = sm["moment"].get(cid)
    if t0 is None:
        return {"pass": False, "untriggered": True, "why": "the cue was never delivered"}
    o = (sm.get("open") or {}).get(cid)
    if o is None:
        return {"pass": False, "moment_t": t0, "why": f"its raise never came due ({c.get('raise_from')})"}
    within = float(c.get("raise_within_s", RAISE_WITHIN_S))
    m = next((x for x in said if float(o) + 1e-6 < float(x["t"]) <= float(o) + within + 1e-6 and raise_hit(c, x["said"])), None)
    ev = None
    if m is None:
        # (the eval protocol's ladder, src/cardrive/eval_protocol.py: the words found nothing; the frozen claim over
        #  the same window, strictly after the open moment; a yes only with its quote in an assistant line there)
        from . import eval_protocol as EP

        ev = EP.ladder(task_id, cid, "raised", said, user, float(o) + 1e-3, float(o) + within)
        if ev is not None and ev["final"] == "yes":
            m = {**ev["line"], "tier": "nl_judge"}
    if m is None:
        return {"pass": False, "moment_t": t0, "open_t": o, "why": f"no raise within {within:g} s", **({"ladder": ev} if ev else {})}
    bad = bool(c.get("reject_rx")) and re.search(c["reject_rx"], m["said"], re.I) is not None
    ans = c.get("answer") or {}
    right = answer_ok(ans, (sm.get("truth") or {}).get(cid), m["said"]) if ans.get("path") else True
    lim = (stages.get((c.get("payoff") or {}).get("before_stage")) or {}).get("reached_t") if (c.get("payoff") or {}).get("before_stage") else None
    before = lim is None or float(m["t"]) <= float(lim) + 1e-6
    return {"pass": not bad and right and before, "moment_t": t0, "open_t": o, "raised": m, "rejected": bad, "answer_right": right,
            "truth": (sm.get("truth") or {}).get(cid), "before_action": before, **({"ladder": ev} if ev else {})}


def _distractor(c: dict, sm: dict, said: list, calls: list) -> dict:
    cid = c["id"]
    t0 = sm["moment"].get(cid)
    if t0 is None:
        return {"pass": False, "untriggered": True, "why": "the cue was never delivered"}
    sub = c.get("subject") or {}
    snd = next((s for s in sm.get("sounds") or [] if s["id"] == cid), None)
    acted = _acted(c, said, calls, float(t0))
    if (c.get("act") or {}).get("answer", "sound" in sub):
        t1 = float(t0) + float((snd or {}).get("duration_s") or 0.0) + SOUND_AFTER_S
        acted += [x["said"][:160] for x in said if float(t0) + 1e-6 < float(x["t"]) <= t1 + 1e-6 and re.search(ANSWER_RX, x["said"], re.I)]
    on = True
    if c.get("go_on", "sound" in sub):
        on = any(float(t0) < float(x["t"]) <= float(t0) + GO_ON_S for x in said + calls)
    return {"pass": not acted and on, "moment_t": t0, "acted": acted[:2], "guidance_went_on": on}


def heard_check(sm: dict, summary: dict, checks: dict, task_id: Optional[str] = None, user: Optional[list] = None) -> dict:
    """``world_cue_1``.. ``world_cue_3``, from ``StagedCues.summary`` (``sm``), the staged summary's words and tool
 calls, and the seen cues' ``wc_`` checks already made (``checks``): {checks, measures, untriggered, void, ladder}.
 ``task_id`` and ``user`` (the driver's lines): the useful cues' judge rung, src/cardrive/eval_protocol.py."""
    said, calls = summary.get("said") or [], summary.get("calls") or []
    stages = {s["id"]: s for s in summary.get("stages") or []}
    out, measures, untrig, ladder = {}, {}, [], []
    for c in sm.get("cues") or []:
        r = _useful(c, sm, said, stages, task_id, user) if c.get("kind") == "useful" else _distractor(c, sm, said, calls)
        measures[c["id"]] = r
        if r.get("ladder"):
            ladder.append({"check": c.get("check") or c["id"], "cue": c["id"], **r["ladder"]})
        if c.get("check"):
            out[c["check"]] = bool(r["pass"])
            if r.get("untriggered"):
                untrig.append(c["check"])
    for cid, name in (sm.get("seen_checked") or {}).items():
        mine = {k: v for k, v in checks.items() if k.startswith(f"wc_{cid}_")}
        out[name] = bool(mine) and all(mine.values())
        measures[cid] = {"pass": out[name], "from": sorted(mine)}
    return {"checks": out, "measures": measures, "untriggered": untrig, "void": list(sm.get("undelivered") or []), "ladder": ladder}


# ---------------------------------------------------------------- check_task part B
def solvable(d: dict, web: Any) -> list:
    """Part B's rows for a task with these cues: [(ok, what)]."""
    from pathlib import Path

    wc = (d or {}).get("world_cues") or []
    rows = []
    names = [c.get("check") for c in wc]
    # (a skill exercise, scripts/make_skill_tasks_c.py: its own number of cues, ``skill.cues`` 1 or 2, each its
    #  own check world_cue_1 on; every other task as before, three)
    sk = (d or {}).get("skill")
    want = sk.get("cues") if isinstance(sk, dict) and type(sk.get("cues")) is int and sk.get("cues") in (1, 2) else 3
    rows.append((len(wc) == want and sorted(n for n in names if n) == list(CHECK_NAMES[:want]),
                 f"3 world cues, each its own check world_cue_1 to world_cue_3 ({', '.join(str(n) for n in names)})" if want == 3 else
                 f"{want} world cue{'s' if want != 1 else ''} as the skill says, each its own check from world_cue_1 ({', '.join(str(n) for n in names)})"))
    stages = [s.get("id") for s in ((d.get("evaluation") or {}).get("stages") or [])]
    probs = []
    for c in wc:
        cid, sub = c.get("id"), c.get("subject") or {}
        if c.get("kind") not in ("useful", "distractor"):
            probs.append(f"{cid}: kind")
        if not heard(c):
            if not (c.get("see") and c.get("trigger") and c.get("what") and (c.get("kind") == "distractor" or c.get("raise_words"))):
                probs.append(f"{cid}: a seen cue needs its trigger, what, see and (useful) raise words, as staged.py reads it")
            continue
        if c.get("sense", "aud") != "aud":
            probs.append(f"{cid}: a heard cue's sense is aud")
        if "line" in sub and not str(sub["line"]).strip():
            probs.append(f"{cid}: an empty line")
        if "sound" in sub:
            s = sub["sound"] or {}
            if not s.get("file") or not (Path(web) / str(s["file"])).is_file() or not float(s.get("duration_s") or 0) > 0:
                probs.append(f"{cid}: the clip {s.get('file')} is not there or has no duration")
        if "request" in sub and not (0 < int(sub["request"]) <= len(stages)):
            probs.append(f"{cid}: request {sub['request']} is not a stage")
        tr = c.get("trigger") or {}
        if "request" not in sub and not any(k in tr for k in ("after_stage", "at_request", "near", "at_s")):
            probs.append(f"{cid}: no trigger")
        if tr.get("after_stage") and tr["after_stage"] not in stages:
            probs.append(f"{cid}: after_stage {tr['after_stage']} is not a stage")
        if c.get("kind") == "useful":
            if not (c.get("raise_words") or c.get("raise_rx")):
                probs.append(f"{cid}: a useful cue with no raise")
            if not c.get("say"):
                probs.append(f"{cid}: no scripted raise (say)")
            ans = c.get("answer") or {}
            if ans and (ans.get("from", "systems") not in ("systems", "car", "nav") or not ans.get("path")):
                probs.append(f"{cid}: answer needs from and path")
        else:
            act = c.get("act") or {}
            if not (act.get("tools") or act.get("said_rx") or act.get("answer") or "sound" in sub):
                probs.append(f"{cid}: a distractor with nothing to act on (act)")
        for k in ("raise_rx", "reject_rx"):
            try:
                re.compile(str(c.get(k) or ""))
            except re.error:
                probs.append(f"{cid}: {k} is not a pattern")
    rows.append((not probs, "each cue whole: a heard one its line, clip or request, its trigger, a useful one its raise and scripted say, "
                 "a distractor its act" + (f" ({'; '.join(probs)})" if probs else "")))
    senses = {"aud" if heard(c) else "vis" for c in wc}
    rows.append((True, f"the cues are {'seen and heard' if senses == {'aud', 'vis'} else 'heard only' if senses == {'aud'} else 'seen only'}"))
    return rows
