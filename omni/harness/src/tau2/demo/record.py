# read one desktop call record for a demo page (paths, turns, tool calls, frames, setup as sent, spend)
"""Readers of one call record (the ``calc`` folder of a desktop-VM call). Every value comes from the record; a missing
file gives None or an empty list, never a guess.

A record lives at ``<world>/experiments/scenarios/<scenario>/<settings label>/<call>/record/artifacts/task_*/sim_*/calc``
and its page at ``.../<call>/page``; ``call_paths`` reads those parts from the path.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from tau2.demo.core import expand_env, fnum, jlines, jload, r3, short

__all__ = [
    "PERCEPTION_TOOLS",
    "HOST_TOOLS",
    "NOTIFICATION_BOX",
    "SCREEN_LABELS",
    "END_LABELS",
    "CallPaths",
    "call_paths",
    "find_calc_dirs",
    "find_call_records",
    "settings_from_label",
    "Episode",
    "user_turns",
    "agent_turns",
    "summarize_args",
    "tool_calls",
    "screen_events",
    "frame_timeline",
    "user_frames",
    "agent_frame_file",
    "frame_facts",
    "msg_text",
    "setup_as_sent",
    "io_tools",
    "models",
    "spend_block",
    "money",
    "spend_label",
]

PERCEPTION_TOOLS = frozenset(
    {"look", "zoom", "recall", "read_cells", "get_view"}
)  # the harness's perception tools
HOST_TOOLS = frozenset({"cancel_pending"})  # answered by the harness itself
NOTIFICATION_BOX = (
    700,
    20,
    1300,
    140,
)  # the desktop's notification banner, 1920 x 1080 screen pixels

# Labels of the screen lane; a builder passes its own words in place of any of them.
SCREEN_LABELS = {
    "notification": "A notification pops up on screen",
    "distractor": "An unrelated notification pops up on screen",
    "notify_sham": "No pop-up here ({why}): it is only logged",
    "why_seed": "no-notification control scenario",
    "why_sham": "sham setting",
    "pointer": "The user's pointer moves to the {region}",
    "pointer_sham": "Pointer gesture logged only (sham, not on screen)",
    "stop": "The user ends the call",
    "stop_gate": "The user may now end the call ({by})",
    "end": "Call ends: {reason}",
}
END_LABELS = {
    "horizon_wall": "time limit reached",
    "tool_cap": "tool-call limit reached",
    "user_stop": "the user ended the call",
    "stop": "the user ended the call",
    "max_steps": "time limit reached",
    "fatal": "stopped early by an error",
    "infrastructure_error": "stopped early by an error",
}


# ------------------------------------------------------------------ where a record sits
@dataclass(frozen=True)
class CallPaths:
    """The parts of a call's location; fields are None for a record outside a world's experiments folder."""

    calc_dir: Path
    world_root: Optional[Path] = None
    scenario: Optional[str] = None
    label: Optional[str] = None  # the settings label (video, video_zoom, voice ...)
    call: Optional[str] = None
    record: Optional[Path] = None  # .../<call>/record

    @property
    def page(self) -> Optional[Path]:
        """``.../<call>/page``, where the call's demo page goes."""
        return self.record.parent / "page" if self.record is not None else None


def call_paths(calc_dir: Path) -> CallPaths:
    """Read world root, scenario, settings label and call name from a record's path."""
    d = Path(calc_dir).resolve()
    # a world's experiments/ may be a symlink to a bigger disk; match the path as given (made
    # absolute, symlinks kept) first, since resolving turns experiments/ into the link's target and loses the pattern.
    for p in (Path(os.path.normpath(Path(calc_dir).expanduser().absolute())), d):
        parts = p.parts
        for i in range(len(parts) - 1, -1, -1):
            if (
                parts[i] == "record"
                and i >= 5
                and parts[i - 4] == "scenarios"
                and parts[i - 5] == "experiments"
            ):
                return CallPaths(
                    calc_dir=d,
                    world_root=Path(*parts[: i - 5]),
                    scenario=parts[i - 3],
                    label=parts[i - 2],
                    call=parts[i - 1],
                    record=Path(*parts[: i + 1]),
                )
    return CallPaths(calc_dir=d)


def find_calc_dirs(arg: Any) -> list[Path]:
    """The ``calc`` folders under ``arg``: itself, or ``artifacts/task_*/sim_*/calc`` of a record or run root."""
    # absolute, symlinks kept, so call_paths still sees <world>/experiments/scenarios when
    # experiments/ is a symlink to a bigger disk
    p = Path(os.path.normpath(Path(arg).expanduser().absolute()))
    if (p / "events.jsonl").exists() or (p / "run_meta.json").exists():
        return [p]
    if (p / "record").is_dir():
        p = p / "record"
    hits = sorted(p.glob("artifacts/task_*/sim_*/calc")) or sorted(
        p.glob("task_*/sim_*/calc")
    )
    hits = hits or sorted(p.glob("sim_*/calc"))
    return [Path(os.path.normpath(h.absolute())) for h in hits]


def find_call_records(
    world_root: Path, scenario: Optional[str] = None, label: Optional[str] = None
) -> list[Path]:
    """Every ``calc`` folder under ``<world>/experiments/scenarios``, optionally of one scenario or settings label."""
    base = Path(world_root) / "experiments" / "scenarios"
    out: list[Path] = []
    for rec in sorted(base.glob("%s/%s/*/record" % (scenario or "*", label or "*"))):
        out += find_calc_dirs(rec)
    return out


def settings_from_label(label: Optional[str], names: Sequence[str], values: Sequence[str] = ()) -> Optional[dict]:
    """The boolean settings a settings label switches on (``video_look_zoom`` with names in world.yaml order), as
 ``{name: True or False}``; ``voice`` gives ``audio_visual: False``. None when the label does not parse.
 ``values``: world.label_values (``cues``); a ``_<name>_<value>`` tail is read off first (its value is
 kept as text under the name)."""
    if not label:
        return None
    tail: dict = {}
    for v in values:
        sep = "_%s_" % v
        i = label.find(sep)
        if i >= 0:
            tail[v] = label[i + len(sep):].split("_", 1)[0]
            label = label[:i] + label[i + len(sep) + len(tail[v]):]
    if tail:
        got = settings_from_label(label, names)
        return None if got is None else {**got, **tail}
    names = [n for n in names if n != "audio_visual"]
    if label == "voice":
        return {"audio_visual": False, **{n: False for n in names}}
    out = {"audio_visual": True, **{n: False for n in names}}
    if label == "audio_visual":
        return out
    rest = label
    for n in names:
        if rest == n or rest.startswith(n + "_"):
            out[n] = True
            rest = rest[len(n) + 1 :]
            if not rest:
                return out
    return out if not rest else None


# ------------------------------------------------------------------ the record
class Episode:
    """One call record, read once. ``d`` is its ``calc`` folder."""

    def __init__(self, d: Path):
        d = Path(d)
        self.d = d
        self.paths = call_paths(d)
        self.meta = jload(d / "run_meta.json", {}) or {}
        self.outcome = jload(d / "outcome.json")
        self.deploy = jload(d / "deployment.json", {}) or {}
        self.metrics = jload(d / "post" / "metrics.json")
        self.config_used = jload(d / "config_used.json", {}) or {}
        self.cfg = self.config_used.get("calc", {}) or {}
        self.events = sorted(jlines(d / "events.jsonl"), key=lambda e: e.get("seq", 0))
        self.actions = jlines(d / "actions.jsonl")
        self.ticks = jlines(d / "ticks.jsonl")
        self.frames = jlines(d / "frames" / "index.jsonl")
        self.plot = jload(d / "plot_log.json", []) or []
        self.ulines = jload(d / "post" / "user_lines.json")
        self.asr = jload(d / "post" / "agent_asr.json")
        self.diag = jload(d / "post" / "diagnostics_nonspec.json", {}) or {}
        self.prompts = jlines(d / "user_prompts.jsonl")
        self.rows: dict[str, list[dict]] = {"user_16k": [], "agent_played_24k": []}
        for r in jlines(d / "audio" / "audio_index.jsonl"):
            self.rows.setdefault(r.get("channel"), []).append(r)
        for v in self.rows.values():
            v.sort(key=lambda r: r["sample_start"])
        run = self.cfg.get("run", {}) or {}
        self.tick_s = (
            fnum(run.get("tick_s"))
            or fnum((self.meta.get("timings", {}).get("pacer", {}) or {}).get("tick_s"))
            or 0.2
        )
        self.lag_ticks = int(
            self.meta.get("participant_lag_ticks")
            or run.get("participant_lag_ticks")
            or 1
        )
        self.clock = (self.meta.get("clock_owners") or {}).get("clock") or run.get(
            "clock"
        )
        self.sim_id = self.deploy.get("simulation_id") or d.parent.name.replace(
            "sim_", ""
        )
        self.seed = (self.outcome or {}).get("seed") or self.deploy.get("seed")
        self.task_id = (self.outcome or {}).get("task_id") or self.deploy.get("task_id")
        self.scenario = (
            self.config_used.get("scenario")
            or self.deploy.get("scenario")
            or self.paths.scenario
        )
        self.settings = self.config_used.get("settings") or self.deploy.get("settings")
        self.settings_label = (
            self.config_used.get("settings_label")
            or self.deploy.get("settings_label")
            or self.paths.label
        )
        root = d.parents[3] if len(d.parents) > 3 else d
        label = root.name
        if (
            label.lower() in ("record", "run", "runs", "out", "output", "results")
            and len(d.parents) > 4
        ):
            label = d.parents[4].name
        self.label = label
        self.slug = (
            re.sub(r"[^A-Za-z0-9_.]+", "_", label).strip("_")
            + "_"
            + str(self.sim_id)[:8]
        )
        overrides = (
            (self.deploy.get("config_provenance") or {}).get("overrides")
        ) or []
        self.offline = self.clock == "manual" or any(
            str(o) == "vm.provider=fake" for o in overrides
        )
        # a call the harness stopped on an error is not a demo call
        self.incomplete = (
            self.meta.get("end_reason") == "fatal"
            or self.meta.get("status") == "partial"
            or bool(self.meta.get("halted"))
        )

    def ev(self, *kinds: str) -> list[dict]:
        return [e for e in self.events if e.get("kind") in kinds]

    # ---- time base (the formula of tau2.metrics.calc.record.AudioIndex.t)
    def _row_t(self, r: dict, channel: str) -> tuple[Optional[float], Optional[float]]:
        sr = 16000 if channel in ("user_16k", "desktop_16k") else 24000  # desktop_16k: desktop sound
        t0 = fnum(r.get("t_first"))
        if t0 is None:
            t0 = fnum(r.get("t_mono_start"))
        t1 = fnum(r.get("t_end"))
        if t1 is None and t0 is not None:
            t1 = t0 + r["n_samples"] / sr
        return t0, t1

    def t_of(self, channel: str, s: float) -> Optional[float]:
        """Episode time of sample ``s`` of an audio channel."""
        rows = self.rows.get(channel) or []
        if not rows:
            return None
        lo, hi = 0, len(rows) - 1
        while lo < hi:  # the last row with sample_start <= s
            mid = (lo + hi + 1) // 2
            if rows[mid]["sample_start"] <= s:
                lo = mid
            else:
                hi = mid - 1
        r = rows[lo]
        t0, t1 = self._row_t(r, channel)
        if t0 is None:
            return None
        return t0 + (s - r["sample_start"]) / r["n_samples"] * ((t1 or t0) - t0)

    def row_for_tick(self, channel: str, tick: int) -> Optional[dict]:
        for r in self.rows.get(channel) or []:
            if r.get("tick") == tick:
                return r
        return None

    def duration(self) -> float:
        ends = []
        for ch, rows in self.rows.items():
            for r in rows[-3:]:
                _, t1 = self._row_t(r, ch)
                if t1 is not None:
                    ends.append(t1)
        if ends:
            return max(ends)
        for e in self.ev("episode_phase"):
            if (e.get("payload") or {}).get("phase") in ("END", "QUIESCE"):
                ends.append(fnum(e.get("t_mono")) or 0.0)
        if ends:
            return max(ends)
        return max(1.0, len(self.ticks) * self.tick_s)

    def voiced_runs(self, channel: str, merge_gap: float = 0.25) -> list[list[float]]:
        """``[start, end]`` stretches with non-zero audio on a channel."""
        runs: list[list[float]] = []
        for r in self.rows.get(channel) or []:
            if not r.get("n_nonzero"):
                continue
            t0, t1 = self._row_t(r, channel)
            if t0 is None:
                continue
            if channel == "agent_played_24k" or t1 is None:
                t1 = t0 + self.tick_s
            if runs and t0 - runs[-1][1] <= merge_gap:
                runs[-1][1] = max(runs[-1][1], t1)
            else:
                runs.append([t0, t1])
        return runs


# ------------------------------------------------------------------ transcript turns
BEAT_TAG = r"B\d+[A-Z0-9]*"


def user_turns(ep: Episode, beat_tag: str = BEAT_TAG) -> tuple[list[dict], str]:
    """The user's lines with their played times, and where the times came from. A line's ``beat_id`` is kept when it
 matches ``beat_tag`` (scripted beats); reflex lines and free talk get None."""

    def tag(b: Any) -> Optional[str]:
        return b if isinstance(b, str) and re.fullmatch(beat_tag, b) else None

    ev_lines = {
        (e.get("payload") or {}).get("line_id"): e.get("payload") or {}
        for e in ep.ev("user_line")
    }
    stock_text = {}
    for e in ep.ev("stock_prerender"):
        p = e.get("payload") or {}
        if p.get("key") and p.get("text"):
            stock_text[p["key"]] = p["text"]
    model_text = {}
    for p in ep.prompts:
        c = ((p.get("response") or {}).get("content")) or ""
        c = re.sub(r"###[A-Z_]+###", "", c).strip()
        if c:
            model_text[p.get("call_id")] = c

    def line_span(meta: dict) -> tuple[Optional[float], Optional[float]]:
        ch = meta.get("chunks") or []
        if not ch:
            return None, None
        r0 = ep.row_for_tick("user_16k", int(ch[0][0]) + ep.lag_ticks)
        r1 = ep.row_for_tick("user_16k", int(ch[-1][0]) + ep.lag_ticks)
        t0 = ep._row_t(r0, "user_16k")[0] if r0 else None
        t1 = ep._row_t(r1, "user_16k")[1] if r1 else None
        return t0, t1

    turns: list[dict] = []
    source = "post/user_lines.json (TTS alignment)"
    lines = (ep.ulines or {}).get("lines") if isinstance(ep.ulines, dict) else None
    if lines:
        for ln in lines:
            words = ln.get("words") or []
            meta = ev_lines.get(ln.get("line_id"), {})
            if words:
                t0 = ep.t_of("user_16k", words[0]["s0"])
                t1 = ep.t_of("user_16k", words[-1]["s1"])
            else:
                t0, t1 = line_span(meta)
            text = (ln.get("text") or " ".join(w.get("w", "") for w in words)).strip()
            if t0 is None or not text:
                continue
            turns.append(
                dict(
                    speaker="user",
                    start=r3(t0),
                    end=r3(max(t1 or t0, t0 + 0.3)),
                    text=text,
                    beat_id=tag(ln.get("beat_id") or meta.get("beat_id")),
                    line_id=ln.get("line_id"),
                    source=ln.get("source") or meta.get("source"),
                    cut=bool(meta.get("cut")),
                )
            )
    else:
        source = "user_line events (text from the stock lines and the user simulator's replies)"
        for lid, meta in ev_lines.items():
            t0, t1 = line_span(meta)
            text = (
                stock_text.get(meta.get("key"))
                or model_text.get(meta.get("call_id"))
                or ""
            )
            if t0 is None or not text:
                continue
            turns.append(
                dict(
                    speaker="user",
                    start=r3(t0),
                    end=r3(max(t1 or t0, t0 + 0.3)),
                    text=text,
                    beat_id=tag(meta.get("beat_id")),
                    line_id=lid,
                    source=meta.get("source"),
                    cut=bool(meta.get("cut")),
                )
            )
    turns.sort(key=lambda x: x["start"])
    return turns, source


def agent_turns(ep: Episode) -> tuple[list[dict], str]:
    """The agent's turns: offline ASR words when they cover the voiced audio, else its own output transcript timed
 at playout. Returns the turns and where their words came from."""
    voiced = ep.voiced_runs("agent_played_24k")
    asr = ep.asr if isinstance(ep.asr, dict) else None
    words = (asr or {}).get("words") or []
    use_asr = bool(words) and not (asr or {}).get("scripted")
    turns: list = []
    if use_asr:
        wt = []
        for w in words:
            t0 = ep.t_of("agent_played_24k", w["s0"])
            t1 = ep.t_of("agent_played_24k", w["s1"])
            if t0 is not None:
                wt.append((t0, t1 or t0, w.get("w", "")))
        # guard: every voiced stretch of a second or more should hold some ASR words
        missed = [
            r
            for r in voiced
            if r[1] - r[0] >= 1.0 and not any(r[0] - 0.3 <= a <= r[1] for a, _, _ in wt)
        ]
        if missed and len(missed) > max(1, len(voiced) // 4):
            use_asr = False
        else:
            cur: list = []
            for a, b, w in wt:
                if cur and a - cur[-1][1] > 0.9:
                    turns.append(cur)
                    cur = []
                cur.append((a, b, w))
            if cur:
                turns.append(cur)
            turns = [
                dict(
                    speaker="agent",
                    start=r3(t[0][0]),
                    end=r3(t[-1][1]),
                    text=" ".join(x[2] for x in t).strip(),
                )
                for t in turns
            ]
            return [t for t in turns if t["text"]], "post/agent_asr.json (%s)" % (
                asr or {}
            ).get("backend_id", "ASR")
    items: dict[str, dict] = {}
    order: list[str] = []

    def collect(kind: str) -> None:
        for e in ep.ev(kind):
            p = e.get("payload") or {}
            t = fnum(e.get("t_mono"))
            if t is None:
                continue
            iid = p.get("item_id") or "g%s" % e.get("session_gen")
            if iid not in items:
                items[iid] = dict(t0=t, t1=t, text="")
                order.append(iid)
            items[iid]["t1"] = t
            items[iid]["text"] += p.get("text") or ""

    collect("output_transcript_released")  # released piece by piece as its audio plays
    if not items:  # no playout release log: the transcript as it arrived
        collect("output_transcript")
    for iid in order:
        it = items[iid]
        text = re.sub(r"\s+", " ", it["text"]).strip()
        if not text:
            continue
        t0 = max(
            0.0, it["t0"] - ep.tick_s
        )  # a piece is released in the tick its audio plays
        t1 = it["t1"] + ep.tick_s
        for a, b in voiced:  # stretch to the voiced audio this turn sits in
            if a <= it["t1"] <= b + ep.tick_s:
                t1 = max(t1, min(b, it["t1"] + 2.0))
        turns.append(
            dict(speaker="agent", start=r3(t0), end=r3(t1), text=text, item_id=iid)
        )
    src = "the agent's output transcript, timed at playout"
    if asr and asr.get("scripted"):
        src += " (post/agent_asr.json is scripted offline ASR, not used)"
    return turns, src


# ------------------------------------------------------------------ tool calls
def summarize_args(name: str, a: Optional[dict]) -> str:
    """A short reading of a tool call's arguments, from their names only (``sheet``, ``top_left``, ``range``,
 ``tsv``, ``formula``...): ``Sheet!B2 <- first row (+3 rows)``."""
    a = dict(a or {})
    if not a:
        return ""
    sheet = a.pop("sheet", None)
    pre = (str(sheet) + "!") if sheet else ""
    where = next(
        (str(a.pop(k)) for k in ("top_left", "range", "cell", "cells") if k in a), None
    )
    if "tsv" in a:
        rows = str(a.pop("tsv")).split("\n")
        more = " (+%d rows)" % (len(rows) - 1) if len(rows) > 1 else ""
        return "%s%s ← %s%s" % (
            pre,
            where or "?",
            short(rows[0].replace("\t", " | "), 36),
            more,
        )
    if "formula" in a:
        return "%s%s = %s" % (pre, where or "?", short(a.pop("formula"), 30))
    if "key_column" in a:
        return "%s%s by column %s, %s" % (
            pre,
            where or "?",
            a.get("key_column", "?"),
            a.get("order", ""),
        )
    if where is not None:
        rest = ", ".join("%s=%s" % (k, v) for k, v in a.items())
        return pre + where + ((" (" + short(rest, 40) + ")") if rest else "")
    if "target" in a:
        return short(a["target"], 40)
    if set(a) <= {"name"}:
        return pre + str(a.get("name", ""))
    if {"old", "new"} <= set(a) or {"from", "name"} <= set(a):
        return "%s to %s" % (
            a.get("old", a.get("from", "?")),
            a.get("new", a.get("name", "?")),
        )
    return pre + short(", ".join("%s=%s" % (k, v) for k, v in a.items()), 60)


def tool_calls(
    ep: Episode,
    labels: Optional[Mapping[str, str]] = None,
    summarize: Callable[[str, dict], str] = summarize_args,
) -> list[dict]:
    """Every tool call of the agent with its outcome: ``done``, ``cancelled``, ``failed`` or the lane state, the time
 the harness held it (``held``) and a short reading of its arguments. ``labels`` maps tool names to words."""
    labels = labels or {}
    acts = {a.get("call_id"): a for a in ep.actions if a.get("call_id")}
    results: dict[str, dict] = {}
    for e in ep.ev("tool_result_sent"):
        p = e.get("payload") or {}
        results[p.get("call_id")] = dict(p, t=fnum(e.get("t_mono")))
    server_cancel = set()
    for e in ep.ev("tool_call_cancellation"):
        for cid in (e.get("payload") or {}).get("ids") or []:
            server_cancel.add(cid)
    out = []
    for e in ep.ev("tool_call"):
        p = e.get("payload") or {}
        cid = p.get("call_id")
        name = p.get("name") or "?"
        t_call = fnum(e.get("t_mono"))
        if t_call is None:
            continue
        a = acts.get(cid)
        res = results.get(cid) or {}
        held = None
        if a:
            st = str(a.get("state") or "").upper()
            t_start = fnum(a.get("t_started"))
            t_done = fnum(a.get("t_completed"))
            t_issued = fnum(a.get("t_issued")) or t_call
            if st == "COMPLETED":
                status = "done"
            elif st in ("CANCELLED", "CANCELED"):
                status = "cancelled"
                t_done = fnum(a.get("t_cancel_requested")) or res.get("t") or t_done
            elif st in ("FAILED", "ERROR", "REJECTED", "ORPHANED"):
                status = "failed"
            else:
                status = st.lower() or "pending"
            if t_start is not None and t_start - t_issued > 0.3:
                held = [r3(t_issued), r3(t_start)]
            elif t_start is None and status == "cancelled" and t_done is not None:
                held = [r3(t_issued), r3(t_done)]
            err = a.get("error_code") or a.get("error")
        else:
            rs = str(res.get("status") or "")
            status = (
                "done"
                if rs in ("ok", "completed")
                else (
                    "failed" if res.get("is_error") or rs == "error" else (rs or "sent")
                )
            )
            t_done = res.get("t")
            err = None if status == "done" else (rs or None)
        if cid in server_cancel:
            status = "cancelled"
        t_end = t_done if t_done is not None else (res.get("t") or t_call)
        out.append(
            dict(
                call_id=cid,
                name=name,
                label=labels.get(name, name.replace("_", " ").capitalize()),
                args=summarize(name, p.get("args") or {}),
                klass=p.get("class"),
                t_call=r3(t_call),
                t_end=r3(max(t_end, t_call)),
                held=held,
                status=status,
                error=short(err, 80) if err else None,
            )
        )
    return out


# ------------------------------------------------------------------ screen events
def screen_events(
    ep: Episode,
    dur: float,
    labels: Optional[Mapping[str, str]] = None,
    end_labels: Optional[Mapping[str, str]] = None,
) -> list[dict]:
    """Notifications, pointer moves, the user's stop and the end of the call, in time order. ``labels`` and
 ``end_labels`` replace the neutral words of ``SCREEN_LABELS`` and ``END_LABELS``."""
    lab = {**SCREEN_LABELS, **dict(labels or {})}
    ends = {**END_LABELS, **dict(end_labels or {})}
    out: list[dict] = []
    bodies = {}
    for a in ep.actions:
        if a.get("name") == "notify_show":
            bodies[a.get("action_id")] = (a.get("args") or {}).get("body")
    closes = [
        fnum((e.get("payload") or {}).get("t_completed")) or fnum(e.get("t_mono"))
        for e in ep.ev("notify_close")
    ]
    for e in ep.ev("notify_show"):
        p = e.get("payload") or {}
        t = fnum(p.get("t_completed")) or fnum(e.get("t_mono"))
        if t is None or t < 0:
            continue
        t_close = min([c for c in closes if c is not None and c > t] or [dur])
        out.append(
            dict(
                kind="notification",
                t=r3(t),
                t_end=r3(t_close),
                label=lab["distractor"]
                if p.get("role") == "distractor"
                else lab["notification"],
                detail=bodies.get(p.get("action_id")) or "",
                role=p.get("role"),
            )
        )
    for e in ep.ev("notify_sham"):
        p = e.get("payload") or {}
        t = fnum(p.get("would_be_t")) or fnum(e.get("t_mono"))
        why = lab["why_seed"] if p.get("reason") == "seed" else lab["why_sham"]
        out.append(
            dict(
                kind="notification_sham",
                t=r3(t),
                label=lab["notify_sham"].format(why=why),
            )
        )
    for e in ep.ev("user_pointer"):
        p = e.get("payload") or {}
        t = fnum(e.get("t_mono"))
        if t is None or t < 0:
            continue
        region = str(p.get("region") or "").replace("_", " ")
        sham = bool(p.get("sham"))
        out.append(
            dict(
                kind="pointer_sham" if sham else "pointer",
                t=r3(t),
                label=lab["pointer_sham"]
                if sham
                else lab["pointer"].format(region=region),
            )
        )
    for e in ep.ev("stop_gate"):
        p = e.get("payload") or {}
        t = fnum(e.get("t_mono"))
        if p.get("event") == "honoured":
            out.append(dict(kind="stop", t=r3(t), label=lab["stop"]))
        elif p.get("event") == "opened":
            out.append(
                dict(
                    kind="stop_gate",
                    t=r3(t),
                    label=lab["stop_gate"].format(by=p.get("by")),
                )
            )
    fatal = next(
        (
            (e.get("payload") or {}).get("error")
            for e in ep.ev("fatal")
            if (e.get("payload") or {}).get("error")
        ),
        None,
    )
    for e in ep.ev("episode_phase"):
        p = e.get("payload") or {}
        if p.get("phase") == "END":
            er = p.get("end_reason") or p.get("reason")
            x = dict(
                kind="end",
                t=r3(min(fnum(e.get("t_mono")) or dur, dur)),
                label=lab["end"].format(reason=ends.get(er, str(er).replace("_", " "))),
            )
            if er == "fatal" and fatal:
                x["detail"] = short(fatal.split(" (type.")[0], 140)
            out.append(x)
    out.sort(key=lambda x: x["t"] or 0)
    return out


# ------------------------------------------------------------------ frames
def frame_timeline(ep: Episode) -> list[tuple[float, Path]]:
    """``(capture time, image file)`` for every capture with an image on disk: full-resolution keyframes first, else
 the agent's copy, else the user's (masked) copy of the same pixels."""
    have: dict[int, tuple[int, Path]] = {}
    for pri, sub in enumerate(("keyframes", "agent", "user")):
        for f in (ep.d / "frames" / sub).glob("*.jpg"):
            try:
                seq = int(f.stem)
            except ValueError:
                continue
            if seq not in have or pri < have[seq][0]:
                have[seq] = (pri, f)
    by_sha: dict[str, tuple[int, Path]] = {}
    for r in ep.frames:
        c = have.get(r.get("seq"))
        if c and r.get("rgb_sha256"):
            cur = by_sha.get(r["rgb_sha256"])
            if cur is None or c[0] < cur[0]:
                by_sha[r["rgb_sha256"]] = c
    out = []
    for r in sorted(ep.frames, key=lambda r: fnum(r.get("t_resp")) or -1e18):
        t = fnum(r.get("t_resp"))
        if t is None:
            continue
        cands = [
            c for c in (have.get(r.get("seq")), by_sha.get(r.get("rgb_sha256"))) if c
        ]
        if cands:
            out.append((t, min(cands, key=lambda c: c[0])[1]))
    return out


def user_frames(ep: Episode) -> list[tuple[float, Path]]:
    """``(capture time, file)`` of the snapshots the user simulator was given."""
    out = []
    for f in (ep.d / "frames" / "user").glob("*.jpg"):
        try:
            seq = int(f.stem)
        except ValueError:
            continue
        r = next((x for x in ep.frames if x.get("seq") == seq), None)
        t = fnum((r or {}).get("t_resp"))
        if t is not None:
            out.append((t, f))
    return sorted(out)


def agent_frame_file(ep: Episode, cid: Any) -> Optional[Path]:
    """The agent's copy of capture ``cid`` (at the pixels it was sent), or None."""
    if cid is None:
        return None
    for name in ("%06d.jpg" % int(cid), "%d.jpg" % int(cid)):
        f = ep.d / "frames" / "agent" / name
        if f.exists():
            return f
    return None


def frame_facts(ep: Episode) -> dict:
    """What the agent was sent and when: passive frames, perception images (``crops``), perception replies, usage
 image tokens, tool call and output times, the first real pointer move, keyframes and the first-sent anchors."""
    idx = {r.get("seq"): r for r in ep.frames}
    passive, crops = [], []
    for e in ep.ev("frame_sent"):
        p = e.get("payload") or {}
        t = fnum(e.get("t_mono"))
        if t is None:
            continue
        if p.get("payload_kind") == "perception":
            crops.append(
                dict(
                    t=t,
                    tool=p.get("tool"),
                    call_id=p.get("call_id"),
                    long_side=p.get("long_side"),
                    res=p.get("media_resolution"),
                    path=p.get("path"),
                )
            )
        else:
            cid = p.get("capture_id")
            r = idx.get(cid) or {}
            passive.append(
                dict(
                    t=t,
                    cid=cid,
                    long_side=p.get("long_side"),
                    res=p.get("media_resolution"),
                    cursor=r.get("cursor_xy"),
                    t_cap=fnum(r.get("t_resp")),
                )
            )
    percs = {}
    for e in ep.ev("perception"):
        p = e.get("payload") or {}
        if p.get("call_id"):
            percs[p["call_id"]] = dict(p, t=fnum(e.get("t_mono")))
    usage = []
    for e in ep.ev("usage"):
        p = e.get("payload") or {}
        t = fnum(e.get("t_mono"))
        if t is None:
            continue
        img = p.get("image_tokens")
        if img is None:
            img = next(
                (
                    x.get("token_count")
                    for x in p.get("prompt_tokens_details") or []
                    if x.get("modality") == "IMAGE"
                ),
                None,
            )
        usage.append(dict(t=t, img=img))
    calls = sorted(
        t for t in (fnum(e.get("t_mono")) for e in ep.ev("tool_call")) if t is not None
    )
    outs = sorted(
        t
        for t in (
            fnum(e.get("t_mono"))
            for e in ep.ev("output_transcript")
            if ((e.get("payload") or {}).get("text") or "").strip()
        )
        if t is not None
    )
    ptr = None
    for e in ep.ev("user_pointer"):
        p = e.get("payload") or {}
        if not p.get("sham") and p.get("x_px") is not None:
            ptr = dict(
                t=fnum(p.get("t_completed")) or fnum(e.get("t_mono")),
                x=p["x_px"],
                y=p["y_px"],
                region=p.get("region"),
            )
            break
    sham_ptr = any((e.get("payload") or {}).get("sham") for e in ep.ev("user_pointer"))
    keyframes: dict[int, Path] = {}
    for f in (ep.d / "frames" / "keyframes").glob("*.jpg"):
        try:
            keyframes[int(f.stem)] = f
        except ValueError:
            pass
    first_sent = {}
    for kind in ("pointer_first_sent", "notify_first_sent"):
        e = next(iter(ep.ev(kind)), None)
        if e:
            first_sent[kind] = dict(
                t=fnum((e.get("payload") or {}).get("t_sent")) or fnum(e.get("t_mono")),
                cid=(e.get("payload") or {}).get("capture_seq"),
            )
    return dict(
        idx=idx,
        passive=passive,
        crops=crops,
        percs=percs,
        usage=usage,
        calls=calls,
        outs=outs,
        ptr=ptr,
        sham_ptr=sham_ptr,
        keyframes=keyframes,
        first_sent=first_sent,
    )


# ------------------------------------------------------------------ what each side was given
def msg_text(m: dict, image_word: str = "the user's screen snapshot") -> str:
    """The text of one chat message as sent to the user simulator; images become ``[image: ..., frame N]``."""
    c = m.get("content")
    if isinstance(c, str):
        return c
    parts = []
    for x in c or []:
        if x.get("type") == "text":
            parts.append(x.get("text") or "")
        elif x.get("type") in ("image_ref", "image_url"):
            parts.append(
                "[image: %s, frame %s]"
                % (
                    image_word,
                    x.get("frame_seq") if x.get("frame_seq") is not None else "?",
                )
            )
        else:
            parts.append("[%s]" % x.get("type"))
    return "\n".join(parts)


def _sha_file(p: Path) -> Optional[str]:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def setup_as_sent(ep: Episode) -> tuple[dict, Optional[dict], Optional[bool], int]:
    """The agent's setup message of this call: ``(live_setup event payload, message or None, verified, number of
 setups sent)``. The payload's ``settings`` is the settings label (an older record's ``arm``). A new record keeps the message as ``calc/setup_sent.json``; an older record names only its
 sha256, which is looked up among ``<world>/experiments/world/setups_built/*.json``. ``verified`` is True when
 the file's sha256 equals the hash logged when the message was sent (the text shown is then byte for byte what
 the agent got), False when it differs, None when no hash was logged."""
    evs = ep.ev("live_setup")
    p = dict(evs[0].get("payload") or {}) if evs else {}
    if "settings" not in p and "arm" in p:  # records before name the settings label "arm"
        p["settings"] = p["arm"]
    want = p.get("setup_sha256") or (
        (ep.config_used.get("agent") or {}).get("setup_sha256")
    )
    cands: list[Path] = []
    own = ep.d / "setup_sent.json"
    if own.exists():
        cands.append(own)
    if ep.paths.world_root is not None:
        built = ep.paths.world_root / "experiments" / "world" / "setups_built"
        name = p.get("setup_file")
        if name and (built / name).exists():
            cands.append(built / name)
        cands += sorted(f for f in built.glob("*.json") if f not in cands)
    for f in cands:
        sha = _sha_file(f)
        if want is not None and sha != want:
            continue
        data = jload(f)
        if isinstance(data, dict) and "setup" in data:
            return p, data, (True if want is not None else None), len(evs)
    return p, None, (False if want is not None and cands else None), len(evs)


def io_tools(
    setup: Optional[dict], kinds: Optional[Mapping[str, str]] = None
) -> Optional[list[dict]]:
    """The tools a setup message declared, as the inputs-and-outputs tab shows them. ``kinds`` maps a tool name to a
 few words on what it does; by default the harness's perception tools "look at the screen", ``cancel_pending`` is
 a "harness control" and every other tool "changes the app"."""
    if not setup:
        return None
    out = []
    for blk in (setup.get("setup") or {}).get("tools") or []:
        for fd in blk.get("functionDeclarations") or []:
            sch = fd.get("parametersJsonSchema") or fd.get("parameters") or {}
            req = set(sch.get("required") or [])
            params = [
                dict(
                    name=k,
                    type=v.get("type"),
                    description=v.get("description"),
                    enum=v.get("enum"),
                    required=k in req,
                )
                for k, v in (sch.get("properties") or {}).items()
            ]
            n = fd.get("name")
            if kinds is not None and n in kinds:
                kind = kinds[n]
            else:
                kind = (
                    "looks at the screen"
                    if n in PERCEPTION_TOOLS
                    else "harness control"
                    if n in HOST_TOOLS
                    else "changes the app"
                )
            out.append(
                dict(
                    name=n,
                    behavior=fd.get("behavior"),
                    description=fd.get("description"),
                    params=params,
                    kind=kind,
                )
            )
    return out


def models(ep: Episode) -> dict:
    """``{agent, user}`` model ids as logged."""
    agent = next(
        (
            (e.get("payload") or {}).get("model")
            for e in ep.ev("live_setup")
            if (e.get("payload") or {}).get("model")
        ),
        None,
    )
    user = next(
        (
            (e.get("payload") or {}).get("model")
            for e in ep.ev("user_plan")
            if (e.get("payload") or {}).get("model")
        ),
        None,
    )
    if user is None:
        user = next(
            (
                p.get("response_model") or p.get("model")
                for p in ep.prompts
                if p.get("model")
            ),
            None,
        )
    return dict(agent=agent, user=user)


# ------------------------------------------------------------------ spend
def spend_block(ep: Episode) -> dict:
    """Measured spend: the budget ledger's settle line for this call, else the last per-tick budget value."""
    billed = not ep.offline
    lp = (ep.cfg.get("budget") or {}).get("ledger_path")
    if lp:
        p = Path(expand_env(str(lp)))
        if not p.is_absolute():
            p = (ep.paths.world_root or Path.cwd()) / p
        settle = None
        for e in jlines(p):
            if e.get("type") == "settle" and e.get("episode_id") == ep.sim_id:
                settle = e
        if settle is not None:
            return dict(
                available=True,
                usd=fnum(settle.get("spent_usd")),
                by_kind=settle.get("by_kind"),
                unpriced=settle.get("unpriced"),
                source="budget ledger (settled)",
                billed=billed,
            )
    last = None
    for t in ep.ticks:
        b = t.get("budget") or {}
        if fnum(b.get("spent_usd")) is not None:
            last = fnum(b.get("spent_usd"))
    if last is not None:
        return dict(
            available=True,
            usd=last,
            by_kind=None,
            unpriced=None,
            source="per-tick budget (last tick)",
            billed=billed,
        )
    return dict(available=False, billed=billed)


def spend_label(sp: dict) -> str:
    """The value is the budget ledger only (live TTS estimates are not in it); every page says so."""
    bk = sp.get("by_kind") or {}
    if bk and not any((bk.get(k) or 0) > 0 for k in bk if k != "gemini"):
        return "Agent spend, ledger only"
    return "Spend, ledger only"


def money(sp: dict) -> str:
    if not sp.get("available") or sp.get("usd") is None:
        return "not recorded"
    s = "$%.2f" % sp["usd"] if sp["usd"] >= 0.1 else "$%.3f" % sp["usd"]
    return s if sp.get("billed") else "no cost (scripted)"
