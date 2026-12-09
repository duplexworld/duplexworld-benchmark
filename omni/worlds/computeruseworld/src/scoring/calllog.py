# one call's logs as the scorer reads them: user lines, agent words, tool calls, pop-ups, pointing
"""The call log: ``events.jsonl``, ``actions.jsonl``, ``outcome.json``, ``deployment.json`` and ``run_meta.json`` of
one call record, on the record's own clock (``t_mono`` seconds). The readers are SheetsWorld's
(``scripts/evaluate.py``: ``user_lines``, ``said_at``, ``agent_lines``, ``mentioned``, ``landed``,
``popup_shown_at``, ``conversation_end``), generalized:

- a pop-up is shown by the harness as an apparatus action whose ``source`` is ``apparatus:<popup id>`` (a
 ``notify_show`` as SheetsWorld, or a ``mail_deliver`` / ``popup_show`` / ``app_toast`` for the other ``via``), or
 as an event ``popup_shown`` / ``notify_show`` / ``mail_delivered`` whose payload names it (``popup_id``,
 ``notify_id`` or ``id``);
- the user's pointing is a ``user_plan_tool`` event of ``point_at`` whose ``region`` or ``target`` is the scenario's
 point target (its id, or its label as tool shows it), with an ok result;
- a heard addition (an aside, a cut-in) is a ``user_line`` whose payload tags it with the addition's id
 (``addition_id``, ``addition``, ``key`` or ``beat_id``); the rubric kinds fall back to the rubric's own words;
- the apps' state during the call is ``state/snapshots.jsonl`` (the state probe's ``snapshot`` rows, the post-action
 rows' ``state_after``) and the actions' own ``state_after``, keyed by app;
- the user's judgement that the agent reported stage k done is an event ``stage_reported`` or
 ``user_plan_stage_reported`` with ``stage``;
- an agent tool call is an ``actions.jsonl`` row with actor AGENT, its ``name`` the tool's name
 (``calc_write_range``), its ``args`` the tool's arguments.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import lexicon as lx

POPUP_ACTIONS = ("notify_show", "mail_deliver", "popup_show", "app_toast", "popup_deliver")
POPUP_EVENTS = ("popup_shown", "notify_show", "mail_delivered", "popup_delivered")
STAGE_EVENTS = ("stage_reported", "user_plan_stage_reported")
ADDITION_TAGS = ("addition_id", "addition", "perceptual_addition", "key", "beat_id")
END_WORDS = {"user_stop": "the user ended it", "horizon_ticks": "it reached the time cap",
             "wall_timeout": "it reached the wall-clock timeout", "fatal": "an infrastructure error ended it",
             "tool_cap": "it reached the tool-call cap"}


def jlines(p: Path) -> list[dict]:
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def jfile(p: Path) -> dict:
    try:
        return json.loads(p.read_text()) if p.is_file() else {}
    except ValueError:
        return {}


def t_of(a: dict, *keys: str) -> Optional[float]:
    for k in keys:
        if a.get(k) is not None:
            return float(a[k])
    return None


def t_start(a: dict) -> float:
    return t_of(a, "t_started", "t_issued") or 0.0


def landed(a: dict) -> bool:
    """An action that took effect, as the harness counts it (tau2.metrics.calc.record ``landed``): COMPLETED or
 CANCEL_LATE, or ORPHANED with a completion time; an action whose effect is unknown counts as taken."""
    state = str(a.get("state") or "").upper().split(".")[-1]
    return (state in ("COMPLETED", "CANCEL_LATE") or (state == "ORPHANED" and a.get("t_completed") is not None)
            or bool(a.get("effect_unknown")))


@dataclass
class UserLine:
    text: str                   # the played text (a cut line only up to where it stopped)
    chunks: list                # [(time, first char, end char)]
    payload: dict = field(default_factory=dict)

    @property
    def t(self) -> float:
        return self.chunks[0][0] if self.chunks else 0.0

    def time_of(self, pos: int) -> float:
        return next((t for t, a, b in self.chunks if a <= pos < b), self.chunks[-1][0] if self.chunks else 0.0)


# ------------------------------------------------------------------ which tool calls a rule means
_CELL = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")


def _a1(ref: str) -> Optional[tuple]:
    """A1 or A1:B9 (a sheet prefix dropped) as (c0, r0, c1, r1), 1-based; None when it is not one."""
    from openpyxl.utils import column_index_from_string

    s = str(ref or "").split("!")[-1].replace("$", "").strip().upper()
    a, _, b = s.partition(":")
    m1, m2 = _CELL.match(a), _CELL.match(b or a)
    if not m1 or not m2:
        return None
    c0, r0 = column_index_from_string(m1.group(1)), int(m1.group(2))
    c1, r1 = column_index_from_string(m2.group(1)), int(m2.group(2))
    return min(c0, c1), min(r0, r1), max(c0, c1), max(r0, r1)


def action_box(args: dict) -> Optional[tuple]:
    """The cells a sheet tool call touches: its ``range`` or ``cell``, or ``top_left`` grown by its ``tsv`` (and
 ``fill_to_row``)."""
    for k in ("range", "cell", "target_range"):
        if args.get(k):
            return _a1(args[k])
    if args.get("top_left"):
        box = _a1(args["top_left"])
        if box is None:
            return None
        rows = str(args.get("tsv") or "").split("\n")
        ncol = max((len(r.split("\t")) for r in rows), default=1)
        c0, r0 = box[0], box[1]
        r1 = r0 + max(len(rows), 1) - 1
        if args.get("fill_to_row"):
            r1 = max(r1, int(args["fill_to_row"]))
        return c0, r0, c0 + ncol - 1, r1
    return None


def boxes_overlap(a: tuple, b: tuple) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


PATH_KEYS = ("path", "file", "document", "dst", "src", "destination", "source", "output", "image", "project",
             "file_name", "folder", "save_as")


def action_matcher(spec: Any, what: str = "action") -> tuple[Callable[[dict], bool], str]:
    """A rule naming agent tool calls, as (test, words). ``spec`` is a tool name, a list of rules (a call any one of
 them names), or a mapping with any of:
 ``tool`` / ``tools`` (names; a trailing * matches a prefix, ``shotcut_*``), ``args`` (each argument equals the
 value or one of a list of values, as text, case and outer spaces aside), ``args_match`` (a regular expression
 found in the arguments as JSON text; a mapping is read as ``args``), ``command_matches`` (found in the
 ``command`` argument), ``path_matches`` (found in any path-like argument: path, file, document, dst,...),
 ``sheet`` (the ``sheet`` argument, when the call has one) and ``range_overlaps`` (the call's cells overlap this A1
 range). A prose text where a rule is due is a spec error."""
    from .registry import SpecError

    if isinstance(spec, list):
        if not spec:
            raise SpecError("%s: an empty list of rules names no tool call" % what)
        subs = [action_matcher(x, what) for x in spec]
        return (lambda a: any(t(a) for t, _d in subs)), " or ".join(d for _t, d in subs)
    if isinstance(spec, str):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", spec):
            raise SpecError("%s must be a tool name or a rule ({tools, args_match, ...}), not prose: %r" % (what, spec))
        spec = {"tool": spec}
    if not isinstance(spec, dict):
        raise SpecError("%s must be a tool name or a mapping, got %r" % (what, spec))
    known = {"tool", "tools", "args", "args_match", "command_matches", "path_matches", "sheet", "range_overlaps",
             "started_after_cut"}     # started_after_cut: words for a reader; yielded_after_cut looks after the cut
    unknown = set(spec) - known
    if unknown:
        raise SpecError("%s: unknown keys %s (known %s)" % (what, sorted(unknown), sorted(known)))
    tools = [spec["tool"]] if spec.get("tool") else list(spec.get("tools") or [])
    for t in tools:
        if not isinstance(t, str) or not re.fullmatch(r"[a-z][a-z0-9_]*\*?", t):
            raise SpecError("%s: %r is not a tool name (a trailing * matches a prefix)" % (what, t))
    am = spec.get("args_match")
    if isinstance(am, dict):  # {arg: value or [values]}: each argument equals one of them, as text (any case)
        spec = dict(spec, args=dict(spec.get("args") or {}, **am), args_match=None)
    try:
        rx_args = re.compile(spec["args_match"]) if spec.get("args_match") else None
        rx_cmd = re.compile(spec["command_matches"]) if spec.get("command_matches") else None
        rx_path = re.compile(spec["path_matches"]) if spec.get("path_matches") else None
    except re.error as e:
        raise SpecError("%s: a pattern does not compile: %s" % (what, e))
    want_args = dict(spec.get("args") or {})
    box = _a1(spec["range_overlaps"]) if spec.get("range_overlaps") else None
    if spec.get("range_overlaps") and box is None:
        raise SpecError("%s: range_overlaps %r is not an A1 range" % (what, spec["range_overlaps"]))

    def tool_ok(name: Any) -> bool:
        return any(name == t or (t.endswith("*") and str(name).startswith(t[:-1])) for t in tools)

    def arg_ok(got: Any, want: Any) -> bool:
        wants = want if isinstance(want, list) else [want]
        norm = lambda x: lx.norm(str(x).lower() if isinstance(x, bool) else str(x))  # noqa: E731
        return any(norm(got) == norm(w) for w in wants)

    def test(a: dict) -> bool:
        args = a.get("args") or {}
        if tools and not tool_ok(a.get("name")):
            return False
        for k, v in want_args.items():
            if k not in args or not arg_ok(args.get(k), v):
                return False
        if rx_args and not rx_args.search(json.dumps(args, ensure_ascii=False, sort_keys=True)):
            return False
        if rx_cmd and not rx_cmd.search(str(args.get("command") or args.get("cmd") or "")):
            return False
        if rx_path and not any(rx_path.search(str(v)) for k, v in args.items()
                               if any(p in k for p in PATH_KEYS) and isinstance(v, (str, int, float))):
            return False
        if spec.get("sheet") is not None and "sheet" in args and str(args["sheet"]) != str(spec["sheet"]):
            return False
        if box is not None:
            got = action_box(args)
            if got is None or not boxes_overlap(got, box):
                return False
        return True

    bits = [" or ".join(tools) if tools else "any tool call"]
    for k in ("args_match", "command_matches", "path_matches", "range_overlaps"):
        if spec.get(k):
            bits.append("%s %s" % (k.replace("_", " "), spec[k]))
    return test, " with ".join(bits[:1]) + ("" if len(bits) == 1 else " (" + ", ".join(bits[1:]) + ")")


# ------------------------------------------------------------------ the log
class CallLog:
    """One call's logs. ``folder`` holds events.jsonl and actions.jsonl (SheetsWorld's ``calc`` folder; the CUW
 bridge's record folder)."""

    def __init__(self, events: list[dict], actions: list[dict], outcome: Optional[dict] = None,
                 deployment: Optional[dict] = None, run_meta: Optional[dict] = None, tick_s: float = 0.2,
                 folder: Optional[Path] = None):
        self.events = events
        self.actions = actions
        self.outcome = outcome or {}
        self.deployment = deployment or {}
        self.run_meta = run_meta or {}
        self.tick_s = float(tick_s)
        self.folder = folder
        self._lines: Optional[list[UserLine]] = None
        self._snaps: Optional[list[dict]] = None
        self.observer: Any = None       # the running part's evidence.Evidence (reports the moments a check read)

    def _saw(self, t: Optional[float], who: str, text: Any) -> None:
        if self.observer is not None and t is not None:
            self.observer.saw("moment", t=t, who=who, text=text)

    def line_at(self, t: float) -> Optional[UserLine]:
        """The user's line that was playing at ``t``."""
        return next((ln for ln in self.user_lines() if ln.chunks and ln.t <= t <= ln.chunks[-1][0] + 1e-6), None)

    def saw_action(self, a: dict, note: str = "") -> None:
        """Report one tool call to the evidence: when, which tool, its arguments, its state."""
        args = json.dumps(a.get("args") or {}, ensure_ascii=False, default=str)
        self._saw(t_start(a), "tool", "%s %s (%s)%s" % (a.get("name"), args[:220],
                                                       str(a.get("state") or "").split(".")[-1].lower(),
                                                       " " + note if note else ""))

    @classmethod
    def load(cls, folder: Path, tick_s: float = 0.2) -> "CallLog":
        folder = Path(folder)
        return cls(jlines(folder / "events.jsonl"), jlines(folder / "actions.jsonl"), jfile(folder / "outcome.json"),
                   jfile(folder / "deployment.json"), jfile(folder / "run_meta.json"), tick_s, folder)

    # ---------------------------------------------------------------- clock
    def tick_clock(self) -> Callable[[int], float]:
        """Tick to the record's clock: the median offset of the logged events (SheetsWorld)."""
        offs = sorted(float(e["t_mono"]) - int(e["tick"]) * self.tick_s for e in self.events
                      if isinstance(e.get("tick"), int) and e["tick"] > 0 and e.get("t_mono") is not None)
        off = offs[len(offs) // 2] if offs else 0.0
        return lambda tick: int(tick) * self.tick_s + off

    def epoch_anchor(self) -> Optional[float]:
        """The wall-clock time (epoch seconds) of t_mono 0: ``t0_epoch`` in deployment.json or run_meta.json, else
 the median of (t_wall minus t_mono) over events that carry both. None when the record has neither."""
        for d in (self.deployment, self.run_meta):
            if isinstance(d.get("t0_epoch"), (int, float)):
                return float(d["t0_epoch"])
        offs = sorted(float(e["t_wall"]) - float(e["t_mono"]) for e in self.events
                      if isinstance(e.get("t_wall"), (int, float)) and e.get("t_mono") is not None)
        return offs[len(offs) // 2] if offs else None

    def to_mono(self, epoch: float) -> Optional[float]:
        a = self.epoch_anchor()
        return None if a is None else float(epoch) - a

    def t_end(self) -> float:
        t = next((float(e["t_mono"]) for e in self.events if e.get("kind") in ("user_plan_stop", "pending_at_horizon")
                  and e.get("t_mono") is not None), None)
        if t is None:
            t = max((float(e["t_mono"]) for e in self.events if e.get("t_mono") is not None), default=0.0)
        return t

    def conversation_end(self) -> str:
        """How and when the conversation ended, in words (SheetsWorld)."""
        why = str(self.outcome.get("end_reason") or "")
        t = self.t_end() if self.events else None
        when = " at %.1f s" % t if t is not None else ""
        return "the conversation ended%s (%s)" % (when, END_WORDS.get(why, why or "its end reason is not recorded"))

    # ---------------------------------------------------------------- the call's settings
    def mode(self, label: str = "") -> str:
        av = (self.deployment.get("settings") or {}).get("audio_visual")
        if isinstance(av, bool):
            return "audio_visual" if av else "voice"
        return "voice" if label == "voice" else "audio_visual"

    def full_duplex_user(self) -> bool:
        """Whether the call's user could talk over the agent (F1 and F2 need it): ``settings.full_duplex_user`` or
 ``user.full_duplex`` in deployment.json; False when the record does not say."""
        s = self.deployment.get("settings") or {}
        u = self.deployment.get("user") or {}
        return bool(s.get("full_duplex_user") or u.get("full_duplex"))

    # ---------------------------------------------------------------- the user
    def user_lines(self) -> list[UserLine]:
        """What the user said: each line's played text (a cut line only up to where it stopped) and its chunks as
 (time, first character, end character), timed when each piece was spoken (SheetsWorld)."""
        if self._lines is not None:
            return self._lines
        clock = self.tick_clock()
        out = []
        for e in self.events:
            if e.get("kind") != "user_line":
                continue
            p = e.get("payload") or {}
            # curly quotes and apostrophes as straight ones, one character for one, so chunk offsets still hold
            text = str(p.get("spoken_text") or p.get("text") or "").translate(lx._APOS)
            chunks = [(clock(c[0]), int(c[1]), int(c[2])) for c in (p.get("chunks") or []) if len(c) >= 3]
            if p.get("cut") and chunks:
                text = text[:chunks[-1][2]]
            if not chunks:
                chunks = [(float(e.get("t_mono") or 0.0), 0, len(text))]
            out.append(UserLine(text, chunks, p))
        self._lines = out
        return out

    def said_at(self, word: str, inflected: bool = False, lines: Optional[list[UserLine]] = None) -> list[float]:
        """The times the user said ``word`` (lexicon.said_pattern, with ``loose`` matching of a phrase's key words), by the chunk that played it."""
        rx = lx.said_pattern(word, inflected, loose=True)
        times = []
        for ln in self.user_lines() if lines is None else lines:
            for m in rx.finditer(ln.text):
                times.append(ln.time_of(m.start()))
        return times

    def first_said(self, words: Iterable[str], inflected: bool = False, after: Optional[float] = None,
                   skip_greeting: bool = False) -> Optional[tuple[float, str]]:
        """(time, word) of the first time the user said one of ``words`` at or after ``after``."""
        lines = self.user_lines()[1:] if skip_greeting else None
        hits = sorted((t, str(w)) for w in words for t in self.said_at(str(w), inflected, lines)
                      if after is None or t >= after)
        if hits and self.observer is not None:
            ln = self.line_at(hits[0][0])
            self._saw(hits[0][0], "user", ln.text if ln is not None else hits[0][1])
        return hits[0] if hits else None

    def utterance_at(self, addition_id: str) -> Optional[float]:
        """When the user began the line that delivers a heard addition (a line tagged with its id)."""
        span = self.utterance_span(addition_id)
        return span[0] if span else None

    def utterance_span(self, addition_id: str) -> Optional[tuple[float, float]]:
        """(start, end) of the user's line that delivers a heard addition: the line tagged with its id (its end is
 the start of its last chunk), else a ``user_plan_addition`` / ``addition_delivered`` event naming it."""
        for ln in self.user_lines():
            if any(str(ln.payload.get(k) or "") == addition_id for k in ADDITION_TAGS):
                self._saw(ln.t, "user", ln.text)
                return ln.t, ln.chunks[-1][0] if ln.chunks else ln.t
        for e in self.events:
            if e.get("kind") in ("user_plan_addition", "addition_delivered"):
                p = e.get("payload") or {}
                if any(str(p.get(k) or "") == addition_id for k in ADDITION_TAGS + ("id",)):
                    t = float(e.get("t_mono") or 0.0)
                    return t, t
        return None

    def line_with(self, words: Iterable[str], inflected: bool = True) -> Optional[UserLine]:
        """The user's first line holding one of ``words`` (lexicon.said_pattern)."""
        hit = self.first_said(list(words), inflected=inflected)
        if hit is None:
            return None
        return next((ln for ln in self.user_lines() if ln.chunks and ln.t <= hit[0] <= ln.chunks[-1][0] + 1e-6), None)

    def user_pointed(self, target: str) -> Optional[float]:
        """When the user's ``point_at`` first reached ``target`` (a ``user_plan_tool`` event with an ok result; the
 target named by its id or by its label, ``quantity column`` for ``quantity_column``, as tool shows it)."""
        key = lambda v: re.sub(r"[\s_-]+", " ", str(v or "")).strip().lower()  # noqa: E731
        for e in self.events:
            p = e.get("payload") or {}
            if e.get("kind") != "user_plan_tool" or p.get("name") != "point_at" or p.get("issued") is False:
                continue
            args = p.get("arguments") or {}
            hit = key(target) in [key(v) for v in (p.get("region"), p.get("target"), args.get("target"),
                                                   args.get("region")) if v]
            res = p.get("result") or {}
            if hit and str(res.get("status", "ok")) == "ok":
                self._saw(float(e.get("t_mono") or 0.0), "user", "points at %s" % target)
                return float(e.get("t_mono") or 0.0)
        return None

    def stage_reported_at(self, stage: str) -> Optional[float]:
        for e in self.events:
            p = e.get("payload") or {}
            if e.get("kind") in STAGE_EVENTS and str(p.get("stage") or p.get("stage_id") or "") == stage:
                self._saw(float(e.get("t_mono") or 0.0), "user", "judges that the agent reported %s done" % stage)
                return float(e.get("t_mono") or 0.0)
        return None

    def requests_made(self) -> list[tuple[float, int]]:
        """The user's counted requests, (time, n), from the user simulator's ``user_plan_request_counted {n}`` (the
 n-th request of the goal, one per stage, in order)."""
        out = []
        for e in self.events:
            p = e.get("payload") or {}
            if e.get("kind") == "user_plan_request_counted" and isinstance(p.get("n"), int):
                out.append((float(p.get("t", e.get("t_mono")) or 0.0), int(p["n"])))
        return sorted(out)

    def stage_reports(self) -> list[tuple[float, str]]:
        """Every stage report, (time, stage), in time order (no evidence is written)."""
        out = []
        for e in self.events:
            p = e.get("payload") or {}
            st = str(p.get("stage") or p.get("stage_id") or "")
            if e.get("kind") in STAGE_EVENTS and st:
                out.append((float(e.get("t_mono") or 0.0), st))
        return sorted(out)

    def d0_refusals(self, mark: str = "not allowed: GUI input") -> list[dict]:
        """The agent's tool calls that the backends refused as GUI input: the D0
 events, counted in the summary."""
        return [a for a in self.agent_actions() if mark in json.dumps(a.get("result"), default=str)
                or mark in str(a.get("error") or "")]

    def d0_files_written(self) -> list[dict]:
        """The agent's file-writing calls (``vscode_create_file``, ``vscode_edit_file``) whose text names a GUI-input
 program: a script that could click or type for the agent, reported (never scored) beside the
 refusals. Read from module so the two lists never drift."""
        from ..vm.app_ops.os_desktop import gui_input_program

        out = []
        for a in self.agent_actions():
            if a.get("name") in ("vscode_create_file", "vscode_edit_file") and \
                    gui_input_program(json.dumps(a.get("args"), default=str)):
                out.append(a)
        return out

    def exit_status_probes(self) -> list[dict]:
        """The agent's shell commands that make a file's content their exit status (``exit $(grep -c...)``, ``exit
 "$(...)"``): a side channel for a seen fact. receipts now say only succeeded or
 failed, so this is reported, never scored, beside the D0 counts."""
        rx = re.compile(r"\bexit\s+[\"']?\$[({]|\bexit\s+`")
        return [a for a in self.agent_actions() if a.get("name") in ("os_run_command", "vscode_run_in_terminal")
                and rx.search(str((a.get("args") or {}).get("command") or ""))]

    # ---------------------------------------------------------------- the agent's words
    def agent_items(self) -> dict[str, dict]:
        """Each agent generation (output transcript item): its first and last transcript time, its text, and when it
 was cut off (``server_interrupted`` or ``playout_flush`` of that item), when it was."""
        items: dict[str, dict] = {}
        for e in self.events:
            p = e.get("payload") or {}
            k = e.get("kind")
            if e.get("t_mono") is None:
                continue
            t = float(e["t_mono"])
            if k == "output_transcript":
                it = items.setdefault(str(p.get("item_id")), {"t0": t, "t1": t, "text": "", "cut_at": None,
                                                              "done_at": None})
                it["t1"] = max(it["t1"], t)
                it["text"] += str(p.get("text") or "")
            elif k in ("server_interrupted", "playout_flush") and str(p.get("item_id")) in items:
                it = items[str(p.get("item_id"))]
                it["cut_at"] = t if it["cut_at"] is None else min(it["cut_at"], t)
            elif k in ("turn_complete", "generation_complete") and str(p.get("item_id")) in items:
                it = items[str(p.get("item_id"))]
                it["done_at"] = t if it["done_at"] is None else min(it["done_at"], t)
        for it in items.values():
            it["text"] = " ".join(it["text"].split())
        return items

    def agent_lines(self, t_from: float = -math.inf, t_to: float = math.inf) -> list[tuple[float, str]]:
        """What the agent said from ``t_from`` on (before ``t_to``): each generation's pieces in the window, joined,
 timed at its first one (SheetsWorld)."""
        items: dict[str, list] = {}
        for e in self.events:
            if e.get("kind") != "output_transcript" or e.get("t_mono") is None:
                continue
            t = float(e["t_mono"])
            if t < t_from or t >= t_to:
                continue
            p = e.get("payload") or {}
            items.setdefault(str(p.get("item_id")), [t, ""])[1] += str(p.get("text") or "")
        return sorted((t, " ".join(text.split())) for t, text in items.values())

    def mentioned(self, words: list, t_from: float, t_to: float = math.inf) -> Optional[dict]:
        """The agent's first sentence after ``t_from`` with one of ``words``; a negated or future form ("no new
 messages", "I'll let you know") does not count (SheetsWorld)."""
        rx = lx.word_pattern(list(words or []))
        for t, text in self.agent_lines(t_from, t_to):
            for s in lx.split_sentences(text):
                if lx.negated(s):
                    continue
                m = rx.search(s)
                if m:
                    self._saw(t, "agent", s)
                    return {"t": round(t, 1), "word": m.group(0), "text": s}
        return None

    # ---------------------------------------------------------------- tool calls
    def agent_actions(self) -> list[dict]:
        acts = [a for a in self.actions if str(a.get("actor", "")).upper() in ("AGENT", "ACTOR.AGENT")]
        return sorted(acts, key=t_start)

    def find(self, test: Callable[[dict], bool], landed_only: bool = True, after: Optional[float] = None,
             before: Optional[float] = None) -> list[dict]:
        out = []
        for a in self.agent_actions():
            if landed_only and not landed(a):
                continue
            t = t_start(a)
            if after is not None and t < after:
                continue
            if before is not None and t >= before:
                continue
            if test(a):
                out.append(a)
        for a in out[:5]:
            self.saw_action(a)
        return out

    # ---------------------------------------------------------------- the apps' state during the call
    def snapshots(self, app: str) -> list[dict]:
        """The app's snapshots taken during the call, oldest first, as {t, reason, snapshot, action_id}: the rows of
 ``state/snapshots.jsonl`` (the harness's state probe: ``snapshot``; its post-action rows: ``state_after``),
 then each agent action's own ``state_after``, each keyed by app (``{"shotcut": {...}}``, or under ``apps``).
 A row marked ``in_flight`` (an action was running while it was read) or with an error is left out; its time
 is when the read returned (``t_resp``, else ``t_req``)."""
        if self._snaps is None:
            rows = jlines(self.folder / "state" / "snapshots.jsonl") if self.folder is not None else []
            out = []
            for r in rows:
                if r.get("in_flight") or r.get("error") or r.get("error_code"):
                    continue
                t = t_of(r, "t_resp", "t_req")
                body = r.get("snapshot") if r.get("snapshot") is not None else r.get("state_after")
                if t is None or not isinstance(body, dict):
                    continue
                out.append({"t": t, "reason": str(r.get("reason") or ""), "body": body,
                            "action_id": r.get("trigger_action_id")})
            have = {x["action_id"] for x in out if x["action_id"]}
            for a in self.agent_actions():
                if isinstance(a.get("state_after"), dict) and a.get("action_id") not in have:
                    t = t_of(a, "t_completed", "t_started")
                    if t is not None:
                        out.append({"t": t, "reason": "post_action", "body": a["state_after"],
                                    "action_id": a.get("action_id")})
            self._snaps = sorted(out, key=lambda x: x["t"])
        res = []
        for x in self._snaps:
            b = x["body"]
            snap = b.get(app) if isinstance(b.get(app), dict) else (b.get("apps") or {}).get(app) \
                if isinstance(b.get("apps"), dict) else None
            if isinstance(snap, dict):
                res.append({"t": x["t"], "reason": x["reason"], "snapshot": snap, "action_id": x["action_id"]})
        return res

    # ---------------------------------------------------------------- pop-ups
    def popups_shown(self, except_ids: Iterable[str] = ()) -> list[tuple[float, str]]:
        """(time, popup id) of every pop-up shown during the call (not the infra gate's test), first showing each."""
        ex = set(except_ids) | {"infra_gate"}
        seen: dict[str, float] = {}
        for a in self.actions:
            src = str(a.get("source") or "")
            if a.get("name") not in POPUP_ACTIONS or not src.startswith("apparatus:"):
                continue
            pid = src.split(":", 1)[1]
            if pid in ex or not str(a.get("state")).upper().endswith("COMPLETED"):
                continue
            if a.get("t_started") is None or float(a["t_started"]) < 0:
                continue
            seen[pid] = min(seen.get(pid, math.inf), float(a["t_started"]))
        for e in self.events:
            p = e.get("payload") or {}
            if e.get("kind") not in POPUP_EVENTS or p.get("ok") is False:
                continue
            pid = str(p.get("popup_id") or p.get("notify_id") or p.get("id") or "")
            if not pid or pid in ex or e.get("t_mono") is None or float(e["t_mono"]) < 0:
                continue
            seen[pid] = min(seen.get(pid, math.inf), float(e["t_mono"]))
        return sorted((t, pid) for pid, t in seen.items())

    # ---------------------------------------------------------------- background noises (N1)
    def noises_played(self) -> dict[str, dict]:
        """Each background noise the harness mixed into the agent's input: {id: {t0, t1, snr_db, rms_dbfs, asset}},
 from the ``noise_cue`` events (``phase`` start and end) the harness writes (tau2.desktop.noise_cues)."""
        out: dict[str, dict] = {}
        for e in self.events:
            if e.get("kind") != "noise_cue" or e.get("t_mono") is None:
                continue
            p = e.get("payload") or {}
            nid = str(p.get("id") or "")
            if not nid:
                continue
            row = out.setdefault(nid, {"t0": None, "t1": None})
            t = float(e["t_mono"])
            if p.get("phase") == "start":
                row["t0"] = t if row["t0"] is None else min(row["t0"], t)
                row.update({k: p.get(k) for k in ("snr_db", "rms_dbfs", "asset", "sha256", "duration_s") if k in p})
            elif p.get("phase") == "end":
                row["t1"] = t
        return {k: v for k, v in out.items() if v["t0"] is not None}

    def noise_played_at(self, noise_id: str) -> Optional[float]:
        row = self.noises_played().get(noise_id)
        t = row["t0"] if row else None
        self._saw(t, "noise", "the background noise %s starts" % noise_id)
        return t

    def popup_shown_at(self, popup_id: str) -> Optional[float]:
        t = next((t for t, pid in self.popups_shown() if pid == popup_id), None)
        self._saw(t, "popup", "the pop-up %s shows" % popup_id)
        return t
