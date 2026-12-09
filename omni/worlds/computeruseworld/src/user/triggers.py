# when each ComputerUseWorld pop-up goes up: the user's n-th request, stage reports, free moments
"""The pop-up triggers of CONTRACT.md section 12, as one scheduler the user runs on every tick. Pure logic: no model,
no harness import; the view is read by attribute (``tau2.orchestrator.calc_types.TriggerView`` in a call, a fake
in the tests). The exact timing of each trigger is in ``docs/USER.md`` section 3.

In plain words: a pop-up can be timed to an agent action ("after the clip is added"), to something the user says
("as the user asks for the second thing") or to the agent's report ("after the agent says the first job is done").
The scheduler listens to both sides of the call, works out when that moment has come, and asks the harness to show
the pop-up then. It never shows one between the user's request and the agent's answer, except the ones meant to
arrive as the user speaks.

- ``RequestTracker``: which spoken user line is the user's n-th request (the stage requests' own words).
- ``PopupScheduler``: the state of every pop-up; ``on_user_line`` and ``on_tick`` return the pop-ups to show now.
- ``free_moment``: SheetsWorld's free turn (H6), used by ``after_tool_completed`` and ``after_stage_reported``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

__all__ = [
    "content_words",
    "RequestTracker",
    "PopupScheduler",
    "Fire",
    "join_fragments",
    "free_moment",
    "work_open",
    "REQUEST_CUE",
    "PENDING",
]

PENDING = ("QUEUED", "STARTED")
# words that open a request ("can you", "now", "last thing"); used only by the fallback rule
REQUEST_CUE = re.compile(
    r"\b(?:can you|could you|would you|will you|please|now|next|last thing|one more thing|i need|i want|i'd like|"
    r"let's|go ahead and)\b",
    re.IGNORECASE,
)
_STOP = frozenset(
    """a about above after again all also am an and any are as at be because been before being below between both but
    by can could did do does doing done down during each else few for from further get gets got had has have having he
    her here hers him his how i if in into is it its itself just let me more most my myself no nor not now of off oh
    on once one only or other our ours out over own please really same she should so some such than thank thanks that
    the their theirs them then there these they this those through to too under until up us very want was we well
    were what when where which while who whom why will with would yes you your yours okay ok um uh like sure great
    can't don't i'm it's that's there's let's i'd i've you're we're thing things first next last too also again
    """.split()
)
_TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
# a stage direction inside a request ("right here [pointing at the empty lower left of the picture]") is not spoken
# (square brackets anywhere, or a round-bracketed direction opening the request: "(pointing at a card) This here ...")
_DIRECTION = re.compile(r"\[[^\]]*\]|^\s*\([^)]*\)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# a sentence of a stage request that one aside covers this well is the aside's line, scripted into the request text
# (ide_multi_1 ST3 holds its own cut-in, "No wait, sorry, staging, not production!"): it is said on its own, later
ASIDE_SENTENCE_COVER = 0.8
ASIDE_SENTENCE_MIN_WORDS = 3


def split_off_aside_sentences(request: str, aside_words: Sequence[set]) -> tuple[str, list[str]]:
    """``request`` without the sentences an aside covers (at least ``ASIDE_SENTENCE_COVER`` of the sentence's own
 content words, and at least ``ASIDE_SENTENCE_MIN_WORDS`` of them), and the sentences taken out. A request is
 never emptied: when every sentence would go, it is kept whole."""
    sentences = [x for x in _SENTENCE.split(request) if x.strip()]
    keep, dropped = [], []
    for sent in sentences:
        w = set(content_words(sent))
        if len(w) >= ASIDE_SENTENCE_MIN_WORDS and any(len(w & a) / len(w) >= ASIDE_SENTENCE_COVER for a in aside_words):
            dropped.append(sent)
        else:
            keep.append(sent)
    if not keep:
        return request, []
    return " ".join(keep), dropped


def _stem(w: str) -> str:
    """A light suffix trim so "totals", "totaling" and "total" meet; never below four letters."""
    for suf, rep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) + len(rep) >= 4 and not w.endswith("ss"):
            return w[: len(w) - len(suf)] + rep
    return w


def content_words(text: str) -> list[str]:
    """The words of a line that carry its content: lower case, stop words and one-letter words dropped, stemmed."""
    out = []
    for tok in _TOKEN.findall((text or "").lower().replace("’", "'")):
        if tok in _STOP or (len(tok) < 2 and not tok.isdigit()):
            continue
        if tok.endswith("'s"):  # a possessive: "boomerang's" is "boomerang"
            tok = tok[:-2]
        out.append(_stem(tok))
    return out


# == the user's requests
class RequestTracker:
    """Counts the user's requests in the order the scenario gives them (one per stage).

 A spoken user line (her model's, not a backchannel) is request ``n = count + 1`` when it has at least
 ``min_words`` words and either

 1. **words**: it holds at least ``match_share`` of stage n's key words (the request's content words that are not
 in every stage request; a bracketed stage direction in the request is left out), and at least as large a
 share as of stage n - 1's; or
 2. **skip**: it holds at least ``skip_share`` of stage n + 1's key words, more than of stage n's, and request
 n + 1 covers more of the line's own words than request n does (a short request whose few words recur in a
 long one is not a skip): then both n and n + 1 are counted (request n was missed); or
 3. **cue after report** (n >= 2): the agent has reported stage n - 1 (``after_report``), and the line opens a
 request ("can you", "now", "last thing",...), has at least six words and at least one of stage n's key words,
 and stage n's request covers at least ``cue_coverage`` of the line's own content words.

 **Asides are never requests.** The scenario's scripted moments (``asides``: each perceptual addition's ``do``
 text: a change of mind, a word to someone in the room, the answer about a pop-up) often come right after a
 report and open like a request ("can you hide the Discount column"). A line whose content words are covered by
 one aside at least ``aside_margin`` better than by the request it would count as is not counted (rule
 ``aside``; coverage is the share of the line's own content words found in the text).

 Every counted line is logged in ``rows`` with the rule and the shares; lines of ``min_words`` or more that were
 not counted go to ``misses`` (with the reason), so a missed request can be diagnosed from the record.

 **Early mentions** (U3 of the studio extras): a line may also name a later request ahead of time ("and at the
 very end I'll need a small copy for the waiting room, but that's for last"). A request k beyond the next one
 whose key words the line holds at least ``skip_share`` of is recorded in ``mentions`` (k: the first time) and in
 ``last_mentions``; it is not counted, and the count never jumps: request k is counted when it is asked for in
 turn, and an ``at_user_request: k`` pop-up waits for that. A request only ever mentioned early is never counted.
 """

    MAX_MISSES = 200

    def __init__(self, requests: Sequence[str], *, match_share: float = 0.3, skip_share: float = 0.5,
                 min_words: int = 3, asides: Sequence[str] = (), aside_margin: float = 0.25,
                 cue_coverage: float = 0.25) -> None:
        self.asides = [" ".join(str(a or "").split()) for a in asides if str(a or "").strip()]
        self.aside_words = [set(content_words(a)) for a in self.asides]
        self.requests = []
        self.request_asides: list[list[str]] = []  # per stage: the sentences taken out as an aside's own line
        for r in requests:
            text = " ".join(_DIRECTION.sub(" ", str(r or "")).split())
            text, dropped = split_off_aside_sentences(text, self.aside_words)
            self.requests.append(text)
            self.request_asides.append(dropped)
        words = [set(content_words(r)) for r in self.requests]
        common = set.intersection(*words) if len(words) > 1 else set()
        self.keys = [(w - common) or w for w in words]
        self.req_words = words
        self.aside_margin = float(aside_margin)
        self.cue_coverage = float(cue_coverage)
        self.match_share = float(match_share)
        self.skip_share = float(skip_share)
        self.min_words = int(min_words)
        self.count = 0
        self.rows: list[dict[str, Any]] = []
        self.misses: list[dict[str, Any]] = []
        self.t_request: dict[int, float] = {}
        self.mentions: dict[int, float] = {}  # request k -> the first time a line named it ahead of its turn
        self.last_mentions: list[int] = []  # the requests the latest observed line named ahead of their turn

    @property
    def n_stages(self) -> int:
        return len(self.requests)

    def share(self, n: int, words: Iterable[str]) -> float:
        """Share of stage n's key words (n from 1) found in ``words``; 0 outside 1..n_stages."""
        if not 1 <= n <= len(self.keys) or not self.keys[n - 1]:
            return 0.0
        have = set(words)
        return len(self.keys[n - 1] & have) / len(self.keys[n - 1])

    def coverage(self, words: Iterable[str], ref: set) -> float:
        """Share of the line's own content words (as a set) found in ``ref``."""
        have = set(words)
        return len(have & ref) / len(have) if have else 0.0

    def aside_of(self, words: Iterable[str]) -> tuple[Optional[int], float]:
        """The aside that covers the line best: (its index, its coverage); (None, 0.0) without asides."""
        best, cov = None, 0.0
        for i, ref in enumerate(self.aside_words):
            c = self.coverage(words, ref)
            if c > cov:
                best, cov = i, c
        return best, cov

    def addition_of(self, text: str, aside_additions: Sequence[Optional[str]], *,
                    min_coverage: float) -> Optional[dict[str, Any]]:
        """The heard perceptual addition a spoken line delivers, for the ``user_line`` record: the
 aside covering the line best, when it covers at least ``min_coverage`` of the line's own content words, no
 stage request covers the line better, and the plan matched that aside to an addition
 (``plan.aside_additions``). ``{addition_id, aside, coverage}`` or
 None. Lexical, like the request rule: a best guess the scorer may use, never a trigger."""
        words = content_words(text)
        if len(words) < 2:
            return None
        aside, cov = self.aside_of(words)
        if aside is None or cov < float(min_coverage) - 1e-9 or aside >= len(aside_additions):
            return None
        req_cov = max((self.coverage(words, r) for r in self.req_words), default=0.0)
        if cov < req_cov - 1e-9:
            return None  # a stage request covers the line better: it is that request, not the aside
        aid = aside_additions[aside]
        if not aid:
            return None
        return {"addition_id": str(aid), "aside": int(aside), "coverage": round(cov, 3)}

    def observe(self, text: str, *, t: float, line_id: Optional[str] = None, after_report: bool = False) -> list[int]:
        """A spoken line of the user's: the request numbers it counts as (usually none or one)."""
        n = self.count + 1
        self.last_mentions = []
        if n > self.n_stages:
            return []
        raw_words = (text or "").split()
        if len(raw_words) < self.min_words:
            return []
        words = content_words(text)
        self._mentions(words, n, t)
        s_n, s_prev, s_next = self.share(n, words), self.share(n - 1, words), self.share(n + 1, words)
        rule = None
        got: list[int] = []
        cov_n = self.coverage(words, self.req_words[n - 1])
        cov_next = self.coverage(words, self.req_words[n]) if n < self.n_stages else 0.0
        if s_next >= self.skip_share and s_next > s_n and cov_next > cov_n:
            rule, got = "skip", [n, n + 1]
        elif s_n >= self.match_share and s_n >= s_prev:
            rule, got = "words", [n]
        elif (n >= 2 and after_report and len(raw_words) >= 6 and s_n > 0 and s_n >= s_prev
              and cov_n >= self.cue_coverage - 1e-9 and REQUEST_CUE.search(text or "")):
            rule, got = "cue_after_report", [n]
        shares = {"share": round(s_n, 3), "share_prev": round(s_prev, 3), "share_next": round(s_next, 3)}
        if got:
            req_cov = self.coverage(words, self.req_words[got[-1] - 1])
            aside, a_cov = self.aside_of(words)
            if aside is not None and a_cov >= req_cov + self.aside_margin - 1e-9:
                self._miss(t, line_id, text, f"aside {aside}: covers {a_cov:.2f} of the line, request {got[-1]} "
                                             f"{req_cov:.2f} (would be rule {rule})", shares)
                return []
        if not got:
            self._miss(t, line_id, text, "no rule", shares)
            return []
        for k in got:
            self.t_request[k] = float(t)
        self.count = got[-1]
        self.rows.append({"requests": got, "rule": rule, "t": float(t), "line_id": line_id, "text": text, **shares})
        return got

    def _mentions(self, words: list[str], n: int, t: float) -> None:
        """Requests beyond n + 1 the line names ahead of their turn (see the class docstring)."""
        for k in range(n + 2, self.n_stages + 1):
            if self.share(k, words) >= self.skip_share - 1e-9:
                self.last_mentions.append(k)
                self.mentions.setdefault(k, float(t))

    def _miss(self, t: float, line_id: Optional[str], text: str, why: str, shares: dict) -> None:
        if len(self.misses) < self.MAX_MISSES:
            self.misses.append({"n": self.count + 1, "t": float(t), "line_id": line_id, "text": text, "why": why,
                                **shares})


# == free moments
def work_open(actions: Iterable[Any], spoke: float, perception_inflight: bool = False,
              waiting_on: frozenset = frozenset()) -> bool:
    """The agent's work is not finished: an action queued, held or running, a perception call in flight, or a result
 that arrived after the agent last spoke (SheetsWorld ``_work_open``).

 ``waiting_on``: long-running tools (a render, an encode). One of them still running does not keep the work open
 once the agent has spoken after issuing it: the agent is then waiting on a background job, as a person waits on an
 export, and that wait is a free moment. Its result, when it arrives, is unspoken work again."""
    for a in actions:
        if getattr(a, "state", None) in PENDING:
            t_issued = getattr(a, "t_issued", None)
            if (getattr(a, "name", None) in waiting_on and t_issued is not None and spoke is not None
                    and spoke > t_issued):
                continue
            return True
        t_done = getattr(a, "t_completed", None)
        if t_done is None:
            t_done = getattr(a, "t_state", None)
        if t_done is not None and t_done > spoke:
            return True
    return bool(perception_inflight)


def free_moment(view: Any, t: float, *, spoke: Optional[float], user_talking: bool,
                user_line_end: Optional[float], quiet_s: float, waiting_on: frozenset = frozenset()) -> bool:
    """SheetsWorld's free turn (transcript review H6, review): the agent has spoken, its work is done and
 spoken about (a long-running job it has spoken about since issuing it may still run, see ``work_open``), it has
 answered the user's last line, and both have been quiet ``quiet_s``."""
    if spoke is None or user_talking:
        return False
    if work_open(getattr(view, "agent_actions", ()) or (), spoke, bool(getattr(view, "agent_perception_inflight", False)),
                 waiting_on):
        return False
    if t - spoke < quiet_s - 1e-9:
        return False
    if user_line_end is not None:
        if t - user_line_end < quiet_s - 1e-9:
            return False
        if spoke <= user_line_end:
            return False
    return True


# == the scheduler
@dataclass
class Fire:
    """A pop-up to show now."""

    popup: str
    why: str
    t: float
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class _StageWatch:
    number: int
    work_classes: frozenset
    t_last_work: Optional[float] = None  # the latest completed stage-work call since the request
    t_report: Optional[float] = None  # the agent's speech after it that holds a cue word
    cue: Optional[str] = None
    report_text: Optional[str] = None


def join_fragments(fragments: Any) -> str:
    """The agent's speech from the pieces the user heard, one per tick. A piece is a slice of the transcript cut at
 any character ("I've ad", "ded a "), so the pieces are concatenated as they are, never joined with a space
 (the port's live call: "ad ded" hid the report word "added" in every report). A piece that starts a
 new sentence after one that ends with a full stop, question or exclamation mark gets a space between them."""
    out = ""
    for f in fragments:
        f = str(f or "")
        if not f:
            continue
        if out and out[-1] in ".!?" and f[0].isalnum():
            out += " "
        out += f
    return out


class PopupScheduler:
    """Decides when each of a scenario's pop-ups goes up. One instance per call, driven from the user's tick thread.

 Args:
 plan: the ``UserPlan`` (its ``popups``, ``stages`` and ``tool_classes``).
 cfg: the ``popups`` settings (``PopupsCfg``) or any object with the same attributes.
 """

    def __init__(self, plan: Any, cfg: Any) -> None:
        self.plan = plan
        self.cfg = cfg
        rq = cfg.request
        self.requests = RequestTracker([s.request for s in plan.stages], match_share=rq.match_share,
                                       skip_share=rq.skip_share, min_words=rq.min_words,
                                       asides=tuple(getattr(plan, "asides", ()) or ()),
                                       aside_margin=rq.aside_margin, cue_coverage=rq.cue_coverage)
        words = sorted((w for w in cfg.report.cue_words if w), key=len, reverse=True)
        self._cue = re.compile(r"(?<![\w'])(?:" + "|".join(re.escape(w) for w in words) + r")(?![\w'])",
                               re.IGNORECASE) if words else None
        self.enabled = bool(cfg.enabled)
        self.state: dict[str, dict[str, Any]] = {}
        for p in plan.popups:
            self.state[p.id] = {"popup": p.id, "kind": p.kind, "via": p.via, "order": p.order,
                                "trigger": {p.trigger.kind: p.trigger.value}, "status": "waiting"}
        self.stages = {s.number: _StageWatch(s.number, self._work_classes(s)) for s in plan.stages}
        self._speech: list[tuple[float, str]] = []
        self._first_done: dict[str, float] = {}
        self._last_fire_t: Optional[float] = None
        self._gap_queue: list[tuple[str, str, float]] = []  # (popup id, why, t it was due)
        self.events: list[dict[str, Any]] = []  # what happened, for the user's event log (drained by the user)

    # == inputs
    def _work_classes(self, stage: Any) -> frozenset:
        classes = {self.plan.tool_classes.get(t) for t in stage.tools}
        return frozenset({"mutating"}) if "mutating" in classes else frozenset({"mutating", "view"})

    def _is_work(self, name: str, classes: frozenset) -> bool:
        cls = self.plan.tool_classes.get(name)
        if cls is None:
            # unknown to the op table: an app tool counts, a world tool does not
            return name not in ("focus_window", "open_file", "cancel_pending") and "_" in name
        return cls in classes

    def on_agent_speech(self, t: float, text: Optional[str]) -> None:
        """A chunk of the agent's speech the user heard (its text, when the chunk carries any)."""
        if text and text.strip():
            self._speech.append((float(t), text))

    def _note(self, kind: str, **payload: Any) -> None:
        self.events.append({"kind": kind, **payload})

    def take_events(self) -> list[dict[str, Any]]:
        out, self.events = self.events, []
        return out

    # == the user's lines
    def on_user_line(self, t: float, text: str, line_id: Optional[str] = None) -> list[Fire]:
        """A line of the user's model starts to play. Counts requests; returns the pop-ups due now: those timed to this
 request (``at_user_request``) and those timed to the previous stage's report that never came (fallback)."""
        cur = max(self.requests.count, 1)
        watch = self.stages.get(cur)
        after_report = watch is not None and watch.t_report is not None
        got = self.requests.observe(text, t=t, line_id=line_id, after_report=after_report)
        for k in self.requests.last_mentions:
            self._note("user_plan_request_mentioned", n=k, t=t, line_id=line_id, counted=False)
        if not got:
            return []
        for n in got:
            self._note("user_plan_request_counted", n=n, t=t, line_id=line_id, rule=self.requests.rows[-1]["rule"],
                       share=self.requests.rows[-1]["share"])
        if not self.enabled:
            return []
        due: list[tuple[str, str]] = []
        for p in self.plan.popups:
            st = self.state[p.id]
            if st["status"] != "waiting":
                continue
            k, v = p.trigger.kind, p.trigger.value
            if k == "at_user_request" and v in got:
                due.append((p.id, f"at_user_request_{v}"))
            elif k == "after_stage_reported" and self.cfg.report.fallback_next_request:
                n_stage = self.plan.stage_number(v)
                if any(n > n_stage for n in got):
                    due.append((p.id, "fallback_next_request"))
        return self._emit(due, t)

    # == every tick
    def on_tick(self, t: float, view: Any, *, spoke: Optional[float], user_talking: bool,
                user_line_end: Optional[float]) -> list[Fire]:
        """The pop-ups due on this tick: the free-moment triggers that are armed, and any waiting out a gap."""
        actions = list(getattr(view, "agent_actions", ()) or ())
        self._update_firsts(actions)
        self._update_stage(t, actions)
        out = self._release_gap(t)
        if not self.enabled:
            return out
        waiting_on = frozenset(getattr(self.plan, "long_running", ()) or ()) if self.cfg.free_during_long_jobs \
            else frozenset()
        free = free_moment(view, t, spoke=spoke, user_talking=user_talking, user_line_end=user_line_end,
                           quiet_s=float(self.cfg.agent_silent_s), waiting_on=waiting_on)
        due: list[tuple[str, str]] = []
        for p in self.plan.popups:
            st = self.state[p.id]
            if st["status"] != "waiting":
                continue
            k, v = p.trigger.kind, p.trigger.value
            if k == "after_tool_completed":
                t_first = self._first_done.get(v)
                if t_first is None:
                    continue
                if "t_armed" not in st:
                    st.update(t_armed=t_first, armed_by=f"{v} completed")
                if free and spoke is not None and spoke > t_first:
                    due.append((p.id, "free_turn_after_tool"))
            elif k == "after_stage_reported":
                n = self.plan.stage_number(v)
                w = self.stages.get(n)
                if w is None or w.t_report is None or max(self.requests.count, 1) != n:
                    continue
                if "t_armed" not in st:
                    st.update(t_armed=w.t_report, armed_by=f"report: {w.cue}")
                if free:
                    due.append((p.id, "free_turn_after_report"))
        return out + self._emit(due, t)

    def _update_firsts(self, actions: Sequence[Any]) -> None:
        for a in actions:
            if getattr(a, "state", None) == "COMPLETED" and getattr(a, "t_completed", None) is not None:
                name = a.name
                if name not in self._first_done or a.t_completed < self._first_done[name]:
                    self._first_done[name] = float(a.t_completed)

    def _update_stage(self, t: float, actions: Sequence[Any]) -> None:
        """The current stage's work and report: the latest completed stage-work call since the request, and the first
 agent speech after it that holds a cue word (only while none of its work is still pending)."""
        n = max(self.requests.count, 1)
        w = self.stages.get(n)
        if w is None:
            return
        t_req = self.requests.t_request.get(n, 0.0) if self.requests.count >= 1 else 0.0
        done = [float(a.t_completed) for a in actions
                if getattr(a, "state", None) == "COMPLETED" and getattr(a, "t_completed", None) is not None
                and a.t_completed >= t_req and self._is_work(a.name, w.work_classes)]
        pending = any(getattr(a, "state", None) in PENDING and self._is_work(a.name, w.work_classes) for a in actions)
        if done:
            last = max(done)
            if w.t_last_work is None or last > w.t_last_work:
                w.t_last_work = last
                if w.t_report is not None and w.t_report < last:  # more work after the report: wait for the next one
                    w.t_report, w.cue, w.report_text = None, None, None
        if w.t_last_work is None or w.t_report is not None or pending or self._cue is None:
            return
        text = join_fragments(s for ts, s in self._speech if ts > w.t_last_work)
        m = self._cue.search(text)
        if m:
            w.t_report, w.cue, w.report_text = float(t), m.group(0), text[-300:]
            sid = next((s.id for s in self.plan.stages if s.number == n), str(n))
            # the scorer's stage_reported reach and due rules read this event (src/scoring/calllog.py STAGE_EVENTS)
            self._note("user_plan_stage_reported", stage=sid, stage_number=n, t=t, cue=w.cue,
                       t_last_work=w.t_last_work, text=(w.report_text or "")[-200:])

    # == firing, one at a time
    def _emit(self, due: list[tuple[str, str]], t: float) -> list[Fire]:
        out: list[Fire] = []
        due.sort(key=lambda d: self.state[d[0]]["order"])
        for pid, why in due:
            st = self.state[pid]
            gap = float(self.cfg.min_gap_s)
            if self._last_fire_t is not None and t - self._last_fire_t < gap - 1e-9:
                st.update(status="gap_wait", due_by=why, t_due=t)
                self._gap_queue.append((pid, why, t))
                self._note("user_plan_popup_wait", popup=pid, why=why, t=t, until=self._last_fire_t + gap)
                continue
            out.append(self._fire(pid, why, t))
        return out

    def _release_gap(self, t: float) -> list[Fire]:
        out: list[Fire] = []
        gap = float(self.cfg.min_gap_s)
        while self._gap_queue and (self._last_fire_t is None or t - self._last_fire_t >= gap - 1e-9):
            pid, why, t_due = self._gap_queue.pop(0)
            out.append(self._fire(pid, why, t, waited_s=round(t - t_due, 3)))
        return out

    def _fire(self, pid: str, why: str, t: float, **detail: Any) -> Fire:
        st = self.state[pid]
        st.update(status="fired", fired_by=why, t_fired=float(t), **detail)
        self._last_fire_t = float(t)
        return Fire(popup=pid, why=why, t=float(t), detail=dict(detail))

    # == records
    def rows(self) -> list[dict[str, Any]]:
        """One row per pop-up (its trigger, when it was armed and fired, and why), for the plot log."""
        return [dict(self.state[p.id]) for p in self.plan.popups]

    def summary(self) -> dict[str, Any]:
        return {
            "requests": [dict(r) for r in self.requests.rows],
            "requests_counted": self.requests.count,
            "requests_mentioned_early": dict(self.requests.mentions),
            "request_misses": [dict(r) for r in self.requests.misses],
            "request_sentences_left_to_asides": {i + 1: list(d) for i, d in enumerate(self.requests.request_asides)
                                                  if d},
            "stages": {n: {"t_last_work": w.t_last_work, "t_report": w.t_report, "cue": w.cue}
                       for n, w in self.stages.items()},
            "popups": self.rows(),
        }
