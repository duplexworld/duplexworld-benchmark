# closed-input-set loader of one desktop-VM episode record (METRICS Section 1)
"""Read one episode in the harness C-26 run-directory layout (METRICS Section 1, the closed input set).

``Record`` is the production port of the reference ``cw_metrics_ref.Run``: same file set, same row
validation (rows missing a required key are counted as malformed and skipped), same event order
(``t_mono`` then ``seq``), same state accessors (``S_after``, ``S_before``, ``S(t)``, METRICS 1.4) and the
same time base (``audio_index.jsonl``, METRICS 1.5).

Metrics never read Gemini's transcripts (brief R-5): events of the kinds in ``TRANSCRIPT_KINDS`` are
dropped at load time and only counted.
"""

import bisect
import glob
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from tau2.metrics.calc.config import MetricsConfig
from tau2.metrics.calc.errors import RecordError

PathLike = Union[str, Path]

COMMIT = frozenset(
    {
        "write_range",
        "fill_down",
        "sort_range",
        "add_sheet",
        "rename_sheet",
        "save_workbook",
    }
)
WRITES = frozenset({"write_range", "fill_down"})
LANDED = frozenset({"COMPLETED", "CANCEL_LATE"})
STOPPER = {"server": "server_cancel", "agent_tool": "agent_cancel", None: "none"}
PRIYA = "Priya Shah"
TRANSCRIPT_KINDS = frozenset(
    {"input_transcript", "output_transcript", "output_transcript_released"}
)
TASK_DIR_GLOB = "task_*__*"

# The files of METRICS 1.1 that a score reads, relative to D (sha256 recorded in metrics.json).
INPUT_FILES = (
    "events.jsonl",
    "actions.jsonl",
    "ticks.jsonl",
    "state/snapshots.jsonl",
    "state/views.jsonl",
    "frames/index.jsonl",
    "audio/audio_index.jsonl",
    "plot_log.json",
    "plot_plan.json",
    "decisions.json",
    "outcome.json",
    "run_meta.json",
    "config_used.json",
    "deployment.json",
    "infra_gate.json",
    "result/pre_postconfig.xlsx",
    "audio/user_tts_alignments.jsonl",
    "post/agent_asr.json",
    "post/user_lines.json",
    "post/user_align.json",
    "post/claims.json",
)


MAX_FRAME_AGE_MS = 10000.0  # a sent frame older than 10 s carries a stamp from another clock (D10)


def frame_age_problems(events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """``frame_sent`` rows whose ``age_ms`` is negative or above 10 s (record check, CF16).

 A row the sender marked ``age_unknown`` (age None) is not a problem: it says so. Records made
 before CF16 carry the E1 initial frame with an age of about 1e12 ms.
 """
    out = []
    for e in events:
        if e.get("kind") != "frame_sent":
            continue
        age = (e.get("payload") or {}).get("age_ms")
        if age is None:
            continue
        if age < 0 or age > MAX_FRAME_AGE_MS:
            out.append(
                {
                    "seq": e.get("seq"),
                    "capture_id": e["payload"].get("capture_id"),
                    "age_ms": age,
                }
            )
    return out


# ---------------------------------------------------------------------------------------------
# Low-level readers
# ---------------------------------------------------------------------------------------------
def read_jsonl(
    path: PathLike, required: Sequence[str] = ()
) -> tuple[list[dict], Optional[int]]:
    """Rows of a JSON-lines file and the count of malformed rows; ``([], None)`` when the file is absent.

 A row that is not JSON, not an object, or lacks a required key is malformed and skipped, so a log cut
 mid-episode still scores the part that happened (VALIDATION ``test_truncated_log``).
 """
    rows: list[dict] = []
    bad = 0
    if not os.path.exists(path):
        return rows, None
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if not isinstance(d, dict) or any(k not in d for k in required):
                bad += 1
                continue
            rows.append(d)
    return rows, bad


def read_json(path: PathLike, default: Any = None) -> Any:
    """Parsed JSON file, or ``default`` when absent or unreadable."""
    if not os.path.exists(path):
        return default
    try:
        with open(path) as fh:
            return json.load(fh)
    except ValueError:
        return default


def sha256_file(path: PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_calc_dir(path: PathLike) -> Path:
    """The episode ``calc/`` dir: ``path`` itself, or the single ``artifacts/task_*/sim_*/calc`` under it."""
    p = os.path.abspath(path)
    if os.path.basename(p) == "calc" and os.path.exists(
        os.path.join(p, "events.jsonl")
    ):
        return Path(p)
    hits = sorted(
        glob.glob(os.path.join(p, "artifacts", TASK_DIR_GLOB, "sim_*", "calc"))
    )
    if len(hits) != 1:
        raise RecordError(
            "expected exactly one artifacts/task_*/sim_*/calc, found %d" % len(hits),
            path=p,
        )
    return Path(hits[0])


# ---------------------------------------------------------------------------------------------
# Time base (METRICS 1.5; harness C-28)
# ---------------------------------------------------------------------------------------------
class AudioIndex:
    """``audio/audio_index.jsonl``: t(s) = t_first + (s - sample_start) / n_samples * (t_end - t_first)."""

    def __init__(self, rows: Sequence[Mapping[str, Any]]):
        self.ch: dict[str, list[Mapping[str, Any]]] = {}
        for r in rows:
            self.ch.setdefault(r["channel"], []).append(r)
        for v in self.ch.values():
            v.sort(key=lambda r: r["sample_start"])
        self.starts = {c: [r["sample_start"] for r in v] for c, v in self.ch.items()}

    def has(self, channel: str) -> bool:
        return bool(self.ch.get(channel))

    def t(self, channel: str, s: float) -> float:
        rows = self.ch[channel]
        i = max(0, min(bisect.bisect_right(self.starts[channel], s) - 1, len(rows) - 1))
        r = rows[i]
        return r["t_first"] + (s - r["sample_start"]) / r["n_samples"] * (
            r["t_end"] - r["t_first"]
        )

    def s(self, channel: str, t: float) -> float:
        """Inverse of ``t``: the sample position played at ``t_mono`` t (row whose [t_first, t_end) holds t)."""
        rows = self.ch[channel]
        firsts = [r["t_first"] for r in rows]
        i = max(0, min(bisect.bisect_right(firsts, t) - 1, len(rows) - 1))
        r = rows[i]
        span = r["t_end"] - r["t_first"]
        return r["sample_start"] + (
            (t - r["t_first"]) / span * r["n_samples"] if span else 0.0
        )

    def row_for_tick(self, channel: str, tick: int) -> Optional[Mapping[str, Any]]:
        return next(
            (r for r in self.ch.get(channel, []) if r.get("tick") == tick), None
        )


# ---------------------------------------------------------------------------------------------
# Grids: sheet -> {A1 address: cached value}, empty cells dropped (METRICS 1.4)
# ---------------------------------------------------------------------------------------------
def grid_from_state_after(sa: Mapping[str, Any]) -> dict:
    g: dict[str, Any] = {"_sheets": list(sa.get("sheets", []))}
    for key, r in (sa.get("ranges") or {}).items():
        if r is None:
            continue
        cells = {}
        for i, row in enumerate(r["values"]):
            for jj, v in enumerate(row):
                if v != "" and v is not None:
                    cells["%s%d" % ("ABCDEFGH"[jj], i + 1)] = v
        g[key] = cells
    return g


def grid_from_snapshot(snap: Mapping[str, Any]) -> dict:
    g: dict[str, Any] = {"_sheets": [s["name"] for s in snap["sheets"]]}
    for s in snap["sheets"]:
        key = "Summary" if s["name"].lower() == "summary" else s["name"]
        g[key] = {
            a: c.get("v") for a, c in s["cells"].items() if c.get("v") not in (None, "")
        }
    return g


def num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def order_rows(g: Optional[Mapping[str, Any]]) -> list[tuple]:
    """Orders data rows 2..13 as tuples (Region, Rep, Units, ListPrice, NetPrice, F)."""
    o = (g or {}).get("Orders", {})
    return [tuple(o.get("%s%d" % (c, r)) for c in "ABCDEF") for r in range(2, 14)]


def col_of(addr: str) -> str:
    return "".join(ch for ch in addr if ch.isalpha())


def row_of(addr: str) -> int:
    return int("".join(ch for ch in addr if ch.isdigit()))


def summary_value(g: Optional[Mapping[str, Any]], region: str) -> Optional[float]:
    s = (g or {}).get("Summary") or {}
    for r in range(2, 6):
        if str(s.get("A%d" % r, "")).strip().lower() == region.lower():
            return num(s.get("B%d" % r))
    return None


def priya_units(g: Optional[Mapping[str, Any]]) -> Optional[float]:
    for row in order_rows(g):
        if row[1] == PRIYA:
            return num(row[2])
    return None


# ---------------------------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------------------------
def _record_call(world: Any, calc_dir: Path) -> Any:
    """The world of a record, as a call without a scenario (its desktop paths resolve the seed table)."""
    from tau2.desktop.call import DesktopCall, active_call, open_call, world_of_path
    from tau2.worlds import World

    if isinstance(world, DesktopCall):
        return world
    if isinstance(world, World) or world is not None:
        return open_call(world)
    found = world_of_path(calc_dir)
    if found is not None:
        return open_call(found)
    return active_call()


def _record_settings(rec: "Record") -> tuple[Optional[str], Optional[dict[str, Any]]]:
    """The call's settings label and settings: ``deployment.json`` of a record made with settings; for an
 older record its arm letter mapped through the world's ``desktop.legacy_arms``."""
    dep = rec.deployment
    if dep.get("settings_label"):
        return dep["settings_label"], dict(dep.get("settings") or {})
    run_cfg = (rec.config.get("calc") or {}).get("run") or {}
    arm = rec.outcome.get("arm") or run_cfg.get("arm") or dep.get("arm")
    if not arm:
        return None, None
    from tau2.worlds import settings_label

    try:
        settings = rec.call.settings_of_arm(str(arm))
    except Exception:  # noqa: BLE001 - an arm the world does not list
        return None, None
    return settings_label(rec.call.world, settings), settings


class Record:
    """One episode's closed input set (METRICS 1.1), with the state and time accessors of METRICS 1.4, 1.5."""

    def __init__(
        self,
        path: PathLike,
        cfg: MetricsConfig,
        *,
        world: Any = None,
        seed_table: Optional[Mapping[str, Any]] = None,
        user_lines: Optional[Mapping[str, Any]] = None,
        decisions: Optional[Mapping[str, Any]] = None,
        decisions_sha256: Optional[str] = None,
    ):
        """``world`` is the record's world (a ``World``, a ``DesktopCall`` or its folder); by default the world
 the record lies in, else the active call's. ``user_lines`` stands in for an absent ``post/user_lines.json`` (scoring without writing);
 ``decisions`` for an absent ``decisions.json`` (an external copy whose sha256 the caller
 checked against ``deployment.json``; F3)."""
        self.cfg = cfg
        self.D = find_calc_dir(path)
        self.call = _record_call(world, self.D)
        self.world_root = self.call.root
        j = lambda *p: os.path.join(self.D, *p)  # noqa: E731
        self.malformed: dict[str, Optional[int]] = {}
        events, self.malformed["events"] = read_jsonl(
            j("events.jsonl"), ("seq", "tick", "t_mono", "kind", "payload")
        )
        self.transcript_events_ignored = sum(
            1 for e in events if e["kind"] in TRANSCRIPT_KINDS
        )
        self.events = [e for e in events if e["kind"] not in TRANSCRIPT_KINDS]
        self.actions, self.malformed["actions"] = read_jsonl(
            j("actions.jsonl"), ("action_id", "actor", "name", "state", "t_issued")
        )
        self.snaps, self.malformed["snapshots"] = read_jsonl(
            j("state", "snapshots.jsonl"), ("seq", "reason", "t_req", "t_resp")
        )
        self.frames, self.malformed["frames"] = read_jsonl(
            j("frames", "index.jsonl"), ("seq", "t_req", "t_resp")
        )
        self.views, self.malformed["views"] = read_jsonl(
            j("state", "views.jsonl"), ("view_epoch", "col_edges")
        )
        aidx, self.malformed["audio_index"] = read_jsonl(
            j("audio", "audio_index.jsonl"),
            ("channel", "sample_start", "t_first", "t_end"),
        )
        self.ticks, self.malformed["ticks"] = read_jsonl(j("ticks.jsonl"), ("tick",))
        self.audio = AudioIndex(aidx)
        self.outcome = read_json(j("outcome.json"), {}) or {}
        self.config = read_json(j("config_used.json"), {}) or {}
        self.plot_log = read_json(j("plot_log.json"))
        self.plot_plan = read_json(j("plot_plan.json"), {}) or {}
        self.decisions_source: Optional[str] = None
        self.decisions_external_sha256: Optional[str] = None
        if os.path.exists(j("decisions.json")):
            self.decisions = read_json(j("decisions.json"), {}) or {}
            self.decisions_source = "record"
        elif decisions is not None:
            self.decisions = dict(decisions)
            self.decisions_source = "external_sha_checked"
            self.decisions_external_sha256 = decisions_sha256
        else:
            self.decisions = {}
        self.run_meta = read_json(j("run_meta.json"), {}) or {}
        self.deployment = read_json(j("deployment.json"), {}) or {}
        self.infra_gate = read_json(j("infra_gate.json"))
        self.asr = read_json(j("post", "agent_asr.json"))
        ul_file = read_json(j("post", "user_lines.json"))
        if ul_file is None and user_lines is not None:
            ul_file = dict(user_lines)
        # METRICS 1.5: without played user-line times every beat-timed metric is unavailable (F1)
        self.user_lines_missing = ul_file is None or (
            not any(ln.get("words") for ln in (ul_file.get("lines") or []))
            and any(e["kind"] == "user_line" for e in self.events)
        )
        self.ulines_raw = ul_file or {"lines": []}
        self.user_align_raw = read_json(j("post", "user_align.json"))
        self.claims_raw = read_json(j("post", "claims.json"))
        run_cfg = (self.config.get("calc") or {}).get("run") or {}
        self.seed_id = self.outcome.get("seed") or run_cfg.get("seed")
        self.settings_label, self.settings = _record_settings(self)
        if seed_table is None:
            seeds_path = self.call.desktop_path("seeds")
            seed_table = read_json(seeds_path)
            if not isinstance(seed_table, dict):
                raise RecordError("cannot read the seed table", path=str(seeds_path))
        if self.seed_id not in seed_table.get("seeds", {}):
            raise RecordError(
                f"unknown or missing seed id {self.seed_id!r}", path=str(self.D)
            )
        self.seed = seed_table["seeds"][self.seed_id]
        self.events.sort(key=lambda e: (e["t_mono"], e["seq"]))
        self.by_id = {a["action_id"]: a for a in self.actions}
        self.lag = self.run_meta.get("participant_lag_ticks")
        self._lane = sorted(
            [a for a in self.actions if a.get("lane_seq") is not None],
            key=lambda a: a["lane_seq"],
        )
        # played user lines  and agent words / VAD on t_mono (METRICS 1.5, 1.6)
        self.lines: dict[str, dict[str, Any]] = {}
        if self.audio.has("user_16k"):
            for ln in self.ulines_raw.get("lines", []):
                if not ln.get("words"):
                    continue
                ws = [
                    (
                        w["w"],
                        self.audio.t("user_16k", w["s0"]),
                        self.audio.t("user_16k", w["s1"]),
                    )
                    for w in ln["words"]
                ]
                self.lines[ln["line_id"]] = {
                    "on": ws[0][1],
                    "off": ws[-1][2],
                    "words": ws,
                    "source": ln.get("source"),
                    "key": ln.get("key"),
                    "beat_id": ln.get("beat_id"),
                }
        a = self.asr or {"words": [], "vad": []}
        if self.audio.has("agent_played_24k"):
            self.words = [
                (
                    w["w"],
                    self.audio.t("agent_played_24k", w["s0"]),
                    self.audio.t("agent_played_24k", w["s1"]),
                    w.get("conf"),
                )
                for w in a.get("words", [])
            ]
            self.vad = [
                (
                    self.audio.t("agent_played_24k", s0),
                    self.audio.t("agent_played_24k", s1),
                )
                for s0, s1 in a.get("vad", [])
            ]
        else:
            self.words, self.vad = [], []
        self.asr_available = self.asr is not None and self.audio.has("agent_played_24k")

    # inputs
    def input_sha256(self) -> dict[str, Optional[str]]:
        """sha256 of every closed-set file present (absent files map to None)."""
        out: dict[str, Optional[str]] = {}
        result_rel = str(self.result_path.relative_to(self.D))
        for rel in (*INPUT_FILES, result_rel):
            p = os.path.join(self.D, rel)
            out[rel] = sha256_file(p) if os.path.exists(p) else None
        if out.get("decisions.json") is None and self.decisions_external_sha256:
            out["decisions.json"] = self.decisions_external_sha256
        return out

    # events
    def ev(self, kind: str, **match: Any) -> list[dict]:
        return [
            e
            for e in self.events
            if e["kind"] == kind
            and all(e["payload"].get(k) == v for k, v in match.items())
        ]

    # beats (USER_SIM Section 11; final state from plot_log.json when present)
    def beat(self, b: str) -> dict[str, Any]:
        st: dict[str, Any] = {
            "beat_id": b,
            "reached_cue": False,
            "fired_by": None,
            "fallback_cause": None,
            "contaminated": False,
            "skip_reason": None,
            "t_cue_event": None,
        }
        for e in self.ev("user_beat", beat_id=b):
            p = e["payload"]
            if p.get("to") == "CUE":
                st.update(
                    reached_cue=True,
                    fired_by=p.get("fired_by"),
                    fallback_cause=p.get("fallback_cause"),
                    t_cue_event=e["t_mono"],
                )
            if p.get("to") == "SKIPPED":
                st["skip_reason"] = p.get("skip_reason")
            st["contaminated"] = st["contaminated"] or bool(
                p.get("contaminated", False)
            )
        # METRICS 1.1 and USER_SIM 11 write the final BeatState list; the reference runs wrap it in "beats"
        pl = self.plot_log
        for bs in (pl.get("beats", []) if isinstance(pl, dict) else (pl or [])):
            if bs.get("beat_id") == b:
                for k in ("contaminated", "fired_by", "fallback_cause", "skip_reason"):
                    if k in bs:
                        st[k] = bs[k] if k != "contaminated" else bool(bs[k])
        return st

    def cue(self, b: str) -> Optional[dict]:
        hits = self.ev("user_beat_cue", beat_id=b)
        return hits[-1]["payload"] if hits else None

    def on_off(self, b: str) -> tuple[Optional[float], Optional[float], Optional[dict]]:
        ln = self.lines.get(self.line_of_beat(b))
        return (ln["on"], ln["off"], ln) if ln else (None, None, None)

    def line_of_beat(self, b: str) -> Optional[str]:
        """The line of beat b's last cue: the cue's ``line_id`` (USER_SIM 11), else the first
 ``user_line`` of that beat logged at or after the cue (the cue is logged before its line)."""
        hits = self.ev("user_beat_cue", beat_id=b)
        if not hits:
            return None
        cue = hits[-1]
        if cue["payload"].get("line_id"):
            return cue["payload"]["line_id"]
        for e in self.ev("user_line", beat_id=b):
            if (e["t_mono"], e["seq"]) >= (cue["t_mono"], cue["seq"]):
                return e["payload"].get("line_id")
        return None

    # state : S_after(k) = the action's own state_after; S_before; S(t)
    def lane(self) -> list[dict]:
        return list(self._lane)

    def s_after(self, k: str) -> Optional[dict]:
        a = self.by_id[k]
        return grid_from_state_after(a["state_after"]) if a.get("state_after") else None

    def initial(self) -> Optional[dict]:
        init = [s for s in self.snaps if s["reason"] == "initial"]
        return grid_from_snapshot(init[0]["snapshot"]) if init else None

    def s_before(self, k: str) -> Optional[dict]:
        a = self.by_id[k]
        prev = [
            b
            for b in self._lane
            if b["lane_seq"] < (a.get("lane_seq") or 10**9) and b.get("state_after")
        ]
        return self.s_after(prev[-1]["action_id"]) if prev else self.initial()

    def s_at(self, t: float) -> Optional[dict]:
        done = [
            b
            for b in self._lane
            if b.get("state_after")
            and b.get("t_completed") is not None
            and b["t_completed"] <= t
        ]
        return (
            self.s_after(max(done, key=lambda b: b["t_completed"])["action_id"])
            if done
            else self.initial()
        )

    def final_state(self) -> Optional[dict]:
        """S_after of the last lane action with a state_after, else the initial snapshot."""
        withs = [b for b in self._lane if b.get("state_after")]
        return self.s_after(withs[-1]["action_id"]) if withs else self.initial()

    def post_action_rows_consistent(self) -> dict[str, Any]:
        rows = {
            s["trigger_action_id"]: s
            for s in self.snaps
            if s["reason"] == "post_action"
        }
        bad = [
            a["action_id"]
            for a in self.actions
            if a.get("state_after")
            and (
                a["action_id"] not in rows
                or rows[a["action_id"]]["state_after"] != a["state_after"]
            )
        ]
        missing = [
            a["action_id"]
            for a in self.actions
            if a["name"] in COMMIT and a["state"] in LANDED and not a.get("state_after")
        ]
        return {
            "mismatch": bad,
            "landed_without_state_after": missing,
            "ok": not bad and not missing,
        }

    # misc
    def landed(self, a: Mapping[str, Any]) -> bool:
        """METRICS 1.3: COMPLETED or CANCEL_LATE, or ORPHANED with t_completed set."""
        return a["state"] in LANDED or (
            a["state"] == "ORPHANED" and a.get("t_completed") is not None
        )

    def episode_end(self) -> Optional[float]:
        """t_mono of the quiesce event, else the last event time."""
        q = self.ev("quiesce")
        if q:
            return q[0]["t_mono"]
        return self.events[-1]["t_mono"] if self.events else None

    @property
    def result_path(self) -> Path:
        """The file the VM saved, as the record keeps it: ``deployment.json`` ``result_file``, else the one
 ``result/*.xlsx`` besides ``pre_postconfig.xlsx``."""
        named = self.deployment.get("result_file")
        if named:
            return self.D / str(named)
        hits = sorted(p for p in (self.D / "result").glob("*.xlsx") if p.name != "pre_postconfig.xlsx")
        return hits[0] if len(hits) == 1 else self.D / "result" / "result.xlsx"

    def save_flags(self) -> dict[str, Any]:
        """``agent_saved`` and ``agent_saved_final`` by workbook content (CF4), recomputed from the
 record's two result files and the seed input; the outcome.json byte values are the fallback.

 LibreOffice's postconfig Ctrl+S restamps ZIP members, so the byte compare in records made before
 CF4 reads "changed" with no edit. Content keys are ``tau2.domains.calc.xlsx_content``.
 """
        if getattr(self, "_save_flags", None) is not None:
            return self._save_flags
        from tau2.domains.calc.xlsx_content import content_key_or_none

        pre = self.D / "result" / "pre_postconfig.xlsx"
        res = self.result_path
        inp = self.world_root / str(self.seed.get("input", ""))
        k_pre = content_key_or_none(pre if pre.is_file() else None)
        k_res = content_key_or_none(res if res.is_file() else None)
        k_in = content_key_or_none(inp if inp.is_file() else None)
        if k_pre and k_res and k_in:
            out = {
                "agent_saved": k_pre != k_in,
                "agent_saved_final": k_pre == k_res and k_pre != k_in,
                "basis": "content",
            }
        else:
            out = {
                "agent_saved": self.outcome.get("agent_saved"),
                "agent_saved_final": self.outcome.get("agent_saved_final"),
                "basis": self.outcome.get("agent_saved_basis") or "outcome_bytes",
            }
        out["outcome_agent_saved"] = self.outcome.get("agent_saved")
        out["outcome_agent_saved_final"] = self.outcome.get("agent_saved_final")
        self._save_flags = out
        return out

    def session_gap_events(self) -> list[dict]:
        """``go_away``, ``disconnect`` and ``session.reconnect`` events, minus the planned teardown.

 The harness closes the Live session itself after ``quiesce`` (a ``disconnect`` at or after the
 quiesce time); that close ends the episode and is not a session gap (F7).
 """
        q = self.ev("quiesce")
        t_q = q[0]["t_mono"] if q else None
        out = []
        for k in ("go_away", "disconnect", "session.reconnect"):
            for e in self.ev(k):
                if k == "disconnect" and t_q is not None and e["t_mono"] >= t_q:
                    continue
                out.append(e)
        return sorted(out, key=lambda e: (e["t_mono"], e["seq"]))

    def episode_start(self) -> float:
        return 0.0

    @property
    def notification_seed(self) -> bool:
        return bool(self.seed.get("notification", True))
