# calc run record: RunLogger, ArtifactWriter, AudioIndex, run directory, MANIFEST and run_meta.json (harness C-6, C-26, C-28)
"""The calc run record (harness C-6, C-26, C-28; invariants I-2, I-13; egoqa RunLogger guarantees).

The episode directory ``D`` (``calc_dir_for``) is the closed input set the metrics read (METRICS
Section 1). Writers:

- ``RunLogger`` (loop thread T0 only): ``ticks.jsonl`` (one row per tick, ``write_row``),
 ``events.jsonl`` (``emit``), ``actions.jsonl`` (``write_action``). Files are opened in ``"w"`` mode
 with line buffering, so a hard kill loses at most the line being written and every earlier line
 is readable (``test_runlogger_kill_leaves_rows``). ``emit``, ``write_row`` and ``write_action``
 raise ``AssertionError`` off the loop thread (R9 C2) and otherwise never raise: I/O and encoding
 problems are counted (``write_errors``, samples capped at ``logging.max_write_errors``) and
 surfaced in ``run_meta.json``. ``finalize(meta)`` closes everything, converts the raw PCM to WAV,
 writes ``MANIFEST.sha256`` and then ``run_meta.json`` last (I-13); it never raises and also runs
 from ``runtime.abort`` after a pre-loop failure.
- ``ArtifactWriter`` (daemon thread T8): JPEGs, snapshots, JSON files and raw PCM from a FIFO;
 ``put`` never blocks.
- ``AudioIndex`` (loop thread, S7): tick-aligned ``audio/user_16k`` and ``audio/agent_played_24k``
 (exactly 3200 and 4800 samples per tick from tick 1, silence-padded) and
 ``audio/audio_index.jsonl`` mapping samples to ``t_mono`` (C-28, METRICS Section 1.5). It also
 answers "does the ``user_16k`` row of tick ``n`` exist" for hold updates (C-7, C-17).

Pure helpers: ``to_jsonable``, ``write_manifest``, ``verify_run_dir``, ``finalize_run_dir``,
``pcm_to_wav``, ``load_audio_index``, ``t_mono_of_sample``, ``sample_of_t_mono``.
``python -m tau2.domains.calc.runlog verify <calc_dir>`` checks a run directory.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import enum
import hashlib
import json
import math
import os
import queue
import sys
import threading
import wave
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, Optional, get_args

from loguru import logger

from tau2.domains.calc.errors import RUN_STATUSES
from tau2.domains.calc.interfaces import ArtifactMode, AudioChannel

if TYPE_CHECKING:
    from tau2.domains.calc.config import AudioCfg, LoggingCfg
    from tau2.domains.calc.interfaces import ActionRecord, EpisodeClock

__all__ = [
    # layout
    "RUN_SCHEMA",
    "TICKS_FILE",
    "EVENTS_FILE",
    "ACTIONS_FILE",
    "VIEWS_FILE",
    "AUDIO_INDEX_FILE",
    "USER_PCM_FILE",
    "USER_WAV_FILE",
    "AGENT_PCM_FILE",
    "DESKTOP_PCM_FILE",
    "DESKTOP_WAV_FILE",
    "ADDED_PCM_FILE",
    "ADDED_WAV_FILE",
    "INPUT_PCM_FILE",
    "INPUT_WAV_FILE",
    "AGENT_WAV_FILE",
    "MANIFEST_FILE",
    "RUN_META_FILE",
    "RUN_DIR_FILES",
    "calc_dir_for",
    # formats
    "TICK_ROW_KEYS",
    "EVENT_KEYS",
    "AUDIO_INDEX_KEYS",
    "RUN_META_KEYS",
    "OUTCOME_KEYS",
    "FRAMES_INDEX_KEYS",
    "POST_ACTION_ROW_KEYS",
    "PROBE_ROW_KEYS",
    "DEGRADED_REASONS",
    "EVENT_KINDS",
    "is_known_event_kind",
    # writers
    "RunLogger",
    "ArtifactWriter",
    "AudioIndex",
    # helpers
    "to_jsonable",
    "dumps_line",
    "pcm_to_wav",
    "write_manifest",
    "verify_run_dir",
    "finalize_run_dir",
    "load_audio_index",
    "t_mono_of_sample",
    "sample_of_t_mono",
]

# =============================================================================================
# Run directory layout (C-26)
# =============================================================================================

RUN_SCHEMA = "calc-run-3"

TICKS_FILE = "ticks.jsonl"
EVENTS_FILE = "events.jsonl"
ACTIONS_FILE = "actions.jsonl"
VIEWS_FILE = "views.jsonl"
AUDIO_INDEX_FILE = "audio/audio_index.jsonl"
USER_PCM_FILE = "audio/user_16k.pcm"
USER_WAV_FILE = "audio/user_16k.wav"
AGENT_PCM_FILE = "audio/agent_played_24k.pcm"
AGENT_WAV_FILE = "audio/agent_played_24k.wav"
# the VM's desktop sound as mixed into the agent's input (tau2.desktop.desktop_audio; only when it is on)
DESKTOP_PCM_FILE = "audio/desktop_16k.pcm"
DESKTOP_WAV_FILE = "audio/desktop_16k.wav"
# ("all added audios saved together, I dont want us to face this problem again"): on every
# call, everything the harness mixed into the agent's input that is not the user's voice (TV, noises, desktop sound,
# lab room), and the agent's input exactly as sent. Both on the user_16k sample grid.
ADDED_PCM_FILE = "audio/added_16k.pcm"
ADDED_WAV_FILE = "audio/added_16k.wav"
INPUT_PCM_FILE = "audio/agent_input_16k.pcm"
INPUT_WAV_FILE = "audio/agent_input_16k.wav"
# what Gemini received, recorded: the lab room alone and the exact mixed user channel
LAB_ROOM_PCM_FILE = "audio/room_16k.pcm"
LAB_ROOM_WAV_FILE = "audio/room_16k.wav"
LAB_INPUT_PCM_FILE = INPUT_PCM_FILE  # now recorded on every call (AudioIndex), lab or not
LAB_INPUT_WAV_FILE = INPUT_WAV_FILE
MANIFEST_FILE = "MANIFEST.sha256"
RUN_META_FILE = "run_meta.json"

# Every fixed path of the C-26 layout under D = .../sim_<uuid>/calc/, with its writer. Directories of
# per-item files (frames/agent/<seq>.jpg, ...) are listed by their directory.
RUN_DIR_FILES: dict[str, str] = {
    "config_used.json": "harness (C-24 dump_config_used) via ArtifactWriter",
    "deployment.json": "harness via ArtifactWriter",
    "infra_gate.json": "InfraGate (C-27) via ArtifactWriter",
    "plot_plan.json": "harness (USER_SIM 9, R-14) via ArtifactWriter",
    "decisions.json": "copy of agent.decisions_path at P3 (ADAPTER 12), sha256 checked",
    "setup_sent.json": "AgentSetup at B5: the Gemini setup message the call sent (G4)",
    "sidecar_used.json": "VMLease (C-8) via ArtifactWriter",
    TICKS_FILE: "RunLogger.write_row",
    EVENTS_FILE: "RunLogger.emit",
    ACTIONS_FILE: "RunLogger.write_action",
    VIEWS_FILE: "loop via ArtifactWriter jsonl (USER_SIM 11)",
    "plot_log.json": "user (USER_SIM 11) via ArtifactWriter",
    "user_prompts.jsonl": "user (Luna) via ArtifactWriter jsonl",
    "frames/index.jsonl": "ScreenCapturer via ArtifactWriter jsonl",
    "frames/agent/": "AgentFrameSender: exact bytes sent",
    "frames/perception/": "PerceptionExecutor: exact bytes sent",
    "frames/user/": "UserFrameSelector",
    "frames/keyframes/": "KeyframeLog",
    "state/snapshots.jsonl": "post-action rows and StateProbe rows (C-16)",
    "state/views.jsonl": "GeometryService snapshots (C-15)",
    USER_WAV_FILE: "AudioIndex (C-28), converted from raw PCM at finalize",
    AGENT_WAV_FILE: "adapter (G22) samples via ArtifactWriter, converted at finalize",
    AUDIO_INDEX_FILE: "AudioIndex (C-28)",
    # desktop sound: the agent heard user_16k + desktop_16k, sample by sample (clipped to 16 bits)
    DESKTOP_WAV_FILE: "AudioIndex (desktop_audio on only), converted from raw PCM at finalize",
    ADDED_WAV_FILE: "AudioIndex, every call: all sound the harness added to the agent's input, from raw PCM at finalize",
    INPUT_WAV_FILE: "AudioIndex, every call: the agent's input exactly as sent, from raw PCM at finalize",
    # the lab room alone, and exactly the user channel Gemini received (voice, desktop, noise, room)
    LAB_ROOM_WAV_FILE: "AudioIndex (lab room on only), converted from raw PCM at finalize",
    # the played alignment of every user line, once per ref (F1; METRICS 1.5 closed input set)
    "audio/user_tts_alignments.jsonl": "CalcRuntime from the user's user_tts_alignment rows via ArtifactWriter jsonl",
    "result/": "CalcRuntime.end_episode (C-20): pre_postconfig.xlsx and the world's result file",
    "outcome.json": "calc artifact finalizer (C-21, C-26)",
    MANIFEST_FILE: "RunLogger.finalize",
    RUN_META_FILE: "RunLogger.finalize, LAST (I-13)",
}


def calc_dir_for(save_dir: Path | str, task_id: str, simulation_id: str) -> Path:
    """``<save_dir>/artifacts/task_<task_id>/sim_<simulation_id>/calc`` (C-26, METRICS 1.1 ``D``)."""
    return (
        Path(save_dir)
        / "artifacts"
        / f"task_{task_id}"
        / f"sim_{simulation_id}"
        / "calc"
    )


# =============================================================================================
# File formats (C-26, C-28, METRICS Section 1)
# =============================================================================================

TICK_ROW_KEYS: tuple[str, ...] = (
    "tick",
    "t_mono_start",
    "sim_time_s",
    "deadline_mono",
    "loop_lag_ms",
    "audio_debt_ms",
    "pace_window_ms",
    "reanchored",
    "drained",
    "user",
    "agent",
    "frames",
    "lane",
    "requests",
    "acks",
    "server_epoch",
    "probe_in_flight",
    "budget",
    "audio",
)
EVENT_KEYS: tuple[str, ...] = (
    "seq",
    "tick",
    "t_mono",
    "kind",
    "session_gen",
    "payload",
)
AUDIO_INDEX_KEYS: tuple[str, ...] = (
    "tick",
    "channel",
    "sr",
    "sample_start",
    "n_samples",
    "n_nonzero",
    "t_first",
    "t_end",
    "t_mono_start",
)
RUN_META_KEYS: tuple[str, ...] = (
    "schema",
    "world",
    "status",
    "degraded",
    "degraded_reasons",
    "halted",
    "fatal_stage",
    "ticks",
    "rows_written",
    "events_written",
    "write_errors",
    "config_sha256",
    "manifest_sha256",
    "clock_owners",
    "participant_lag_ticks",
    "timings",
    "started",
    "ended",
)
OUTCOME_KEYS: tuple[str, ...] = (
    "version",
    "task_id",
    "seed",
    "world",
    "scenario",
    "settings_label",
    "trial",
    "trial_seed",
    "status",
    "end_reason",
    "official",
    "rules",
    "partial_mean",
    "diagnostics",
    "agent_saved",
    "agent_saved_final",
    "postconfig_ok",
    "postconfig_dialog",
    "input_sha256",
    "pre_postconfig_sha256",
    "result_sha256",
    "gold_sha256",
    "grader_env",
    "quiesce",
    "excluded",
    "degraded_reasons",
)
# outcome.json keys written after the C-26 list (CF4 save basis, CF13 spend by kind)
OUTCOME_EXTRA_KEYS: tuple[str, ...] = (
    "agent_saved_basis",
    "agent_saved_bytes",
    "agent_saved_final_bytes",
    "save_content_keys",
    "spend_by_kind",
    "repeated_after_tool",  # X4: repeats after a tool reply (tau2.domains.calc.repeats)
)
FRAMES_INDEX_KEYS: tuple[str, ...] = (
    "seq",
    "t_req",
    "t_resp",
    "w",
    "h",
    "rgb_sha256",
    "cursor_xy",
    "t_cursor",
    "keyframe",
    "view_epoch",
)
POST_ACTION_ROW_KEYS: tuple[str, ...] = (
    "seq",
    "reason",
    "trigger_action_id",
    "lane_seq",
    "actor",
    "t_req",
    "t_resp",
    "state_after",
    "cells_changed",
    "healed",
    "error_code",
)
PROBE_ROW_KEYS: tuple[str, ...] = (
    "seq",
    "reason",
    "t_req",
    "t_resp",
    "in_flight",
    "snapshot",
    "error",
)

# C-26 vocabulary shared with siblings; rtt_unavailable is set by metrics, never by the harness
DegradedReason = Literal[
    "audio_debt",
    "loop_lag",
    "capture_gap",
    "lane_exec_slow",
    "vm_heal",
    "perception_latency",
    "session_gap",
    "user_latency",
    "user_leak",
    "harness_request",
    "deixis",
    "budget",
    "wall_timeout",
    "rtt_fail",
    "user_down",  # the user's model or TTS kept failing (beyond C-26)
    "desktop_audio",  # the desktop sound was on but did not reach the agent for the whole call
]
DEGRADED_REASONS: tuple[str, ...] = get_args(DegradedReason)

# C-26 event kinds: harness, ADAPTER Section 10, USER_SIM Section 11 (user_plan_* is a prefix family)
EVENT_KINDS: frozenset[str] = frozenset(
    {
        # harness (this package's spec, C-26)
        "episode_phase", "config_used", "infra_gate", "notify_check", "budget_preauth",
        "budget_halt", "pacing_reanchor", "tick_overrun", "action_issued", "action_transition",
        "hold_armed", "hold_bound", "hold_updated", "hold_capped", "hold_expired",
        "lane_contention", "post_close_action", "callback_error", "callback_slow", "vm_suspect",
        "vm_healed", "capture", "capture_gap", "ring_floor", "geometry_snapshot",
        "probe_snapshot", "notify_show", "notify_close", "notify_sham", "sham_pointer",
        "sham_mismatch", "pointer_first_sent", "notify_first_sent", "cue_wire",
        "perception_dropped", "pending_at_horizon", "quiesce", "postconfig", "file_fetched",
        "outcome", "validity", "degraded", "fatal", "write_error", "rtt_gate", "rtt_sample",
        # ADAPTER Section 10
        "live_setup", "frame_sent", "frame_skipped", "dense_window", "tool_call",
        "tool_ack_sent", "tool_result_sent", "tool_result_suppressed", "tool_call_cancellation",
        "cancel_late_unannounced", "cancel_pending", "cancel_after_result", "cancel_unknown_id",
        "perception", "perception_image_orphaned", "server_interrupted", "playout_flush",
        "voice_activity", "generation_complete", "turn_complete", "input_transcript",
        "output_transcript", "output_transcript_released", "usage", "go_away",
        "resumption_update", "disconnect", "session.reconnect", "ping_rtt", "tool_unknown",
        # the screen_text setting's read-out (calc_adapter, a11y.py)
        "a11y_fetch", "a11y_sent", "a11y_skipped", "context_compressed",
        # USER_SIM Section 11
        "user_line", "user_beat", "user_beat_cue", "user_fact", "consent_line", "notice_stage",
        "notif_embargo_lifted", "user_pointer", "sham_gesture", "deixis_clarify_luna",
        "deixis_sync_timeout", "leak_guard", "leak_substituted", "luna_decisive",
        "action_guard", "stop_gate", "user_release", "user_tts", "checkin",
        "harness_request", "harness_ack", "user_preempt",
        # the user's window switch (apparatus activate_window, then the pointer re-park)
        "window_switch", "window_repark",
        # the agent opens the call (tau2.opening): the kickoff, its greeting, and the user's fallback
        "agent_kickoff", "agent_greeting", "agent_opening_missed",
        # silence policy: a silence note or a nudge to the user (tau2.user.silence)
        "silence_note", "silence_nudge",
    }
)  # fmt: skip
_EVENT_KIND_PREFIXES: tuple[str, ...] = ("user_plan_",)


def is_known_event_kind(kind: str) -> bool:
    """True for a C-26 event kind (including the ``user_plan_*`` family)."""
    return kind in EVENT_KINDS or any(kind.startswith(p) for p in _EVENT_KIND_PREFIXES)


# Envelope keys a payload key must not shadow (C-6: colliding payload keys get a payload_ prefix)
_ENVELOPE_KEYS = frozenset({"seq", "tick", "t_mono", "kind"})

_TMP_SUFFIX = ".tmp"
_PACKET_S = 0.020  # 20 ms wire packets (ADAPTER 5.1, G11)
_SAMPLE_WIDTH = 2  # PCM_S16LE


# =============================================================================================
# JSON encoding (never raises)
# =============================================================================================


class _EncodeStats:
    __slots__ = ("fallbacks", "nonfinite")

    def __init__(self) -> None:
        self.fallbacks = 0
        self.nonfinite = 0


def to_jsonable(obj: Any, _stats: Optional[_EncodeStats] = None) -> Any:
    """Convert ``obj`` into plain JSON types, deterministically.

 Enums become their value; dataclasses their fields (in declaration order); pydantic models
 ``model_dump(mode="json")``; tuples and lists lists; sets sorted lists; ``Path`` str; bytes a
 ``{"bytes_len", "sha256"}`` reference (raw bytes never go into a JSON line); numpy scalars and
 arrays their Python values; non-finite floats ``None`` (strict JSON). Anything else is
 ``repr``-ed and counted, so a write never fails on an odd value.
 """
    if isinstance(
        obj, enum.Enum
    ):  # before str and int: StrEnum and IntEnum carry their value
        return to_jsonable(obj.value, _stats)
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        if math.isfinite(obj):
            return obj
        if _stats is not None:
            _stats.nonfinite += 1
        return None
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if isinstance(k, enum.Enum):
                k = k.value
            out[k if isinstance(k, str) else str(k)] = to_jsonable(v, _stats)
        return out
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v, _stats) for v in obj]
    if isinstance(obj, (set, frozenset)):
        items = [to_jsonable(v, _stats) for v in obj]
        try:
            return sorted(items)
        except TypeError:
            return sorted(items, key=repr)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {
            f.name: to_jsonable(getattr(obj, f.name), _stats)
            for f in dataclasses.fields(obj)
        }
    if isinstance(obj, (bytes, bytearray, memoryview)):
        b = bytes(obj)
        return {"bytes_len": len(b), "sha256": hashlib.sha256(b).hexdigest()}
    if isinstance(obj, os.PathLike):
        return os.fspath(obj)
    if isinstance(obj, (_dt.datetime, _dt.date)):
        return obj.isoformat()
    model_dump = getattr(obj, "model_dump", None)
    if callable(model_dump):
        try:
            return to_jsonable(model_dump(mode="json"), _stats)
        except Exception:  # noqa: BLE001 - fall through to repr
            pass
    item = getattr(obj, "item", None)  # numpy scalar
    tolist = getattr(obj, "tolist", None)  # numpy array
    if callable(tolist):
        try:
            return to_jsonable(tolist(), _stats)
        except Exception:  # noqa: BLE001
            pass
    if callable(item):
        try:
            return to_jsonable(item(), _stats)
        except Exception:  # noqa: BLE001
            pass
    if _stats is not None:
        _stats.fallbacks += 1
    return repr(obj)


def dumps_line(obj: Any, _stats: Optional[_EncodeStats] = None) -> str:
    """One compact JSON line (with the trailing newline), deterministic for equal input."""
    return (
        json.dumps(
            to_jsonable(obj, _stats),
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    )


def _dumps_file(obj: Any) -> bytes:
    return (
        json.dumps(to_jsonable(obj), ensure_ascii=False, indent=1, allow_nan=False)
        + "\n"
    ).encode("utf-8")


def _utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a hidden tmp file and ``os.replace`` (readers never see a
 partial file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}{_TMP_SUFFIX}")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _check_relpath(relpath: str) -> str:
    if not isinstance(relpath, str) or not relpath:
        raise ValueError(f"relpath must be a non-empty str, got {relpath!r}")
    p = PurePosixPath(relpath)
    if p.is_absolute() or ".." in p.parts or "\\" in relpath:
        raise ValueError(f"relpath must stay inside the run dir, got {relpath!r}")
    norm = str(p)
    if norm in (MANIFEST_FILE, RUN_META_FILE):
        raise ValueError(
            f"{norm} is written only by RunLogger.finalize (completion marker, I-13)"
        )
    if p.name.startswith(".") and p.name.endswith(_TMP_SUFFIX):
        raise ValueError(f"{norm} uses the reserved tmp-file pattern")
    return norm


class _ErrorLog:
    """Counted write errors with capped samples (C-6: ``write_errors`` capped, surfaced in run_meta)."""

    def __init__(self, cap: int) -> None:
        self.cap = max(1, int(cap))
        self.count = 0
        self.samples: list[str] = []
        self._lock = threading.Lock()

    def add(self, what: str, exc: BaseException | str) -> bool:
        """Record one error; True while the sample cap is not reached (callers log only then)."""
        with self._lock:
            self.count += 1
            if len(self.samples) < self.cap:
                self.samples.append(f"{what}: {exc}")
                return True
            return False


# =============================================================================================
# ArtifactWriter (C-6, thread T8)
# =============================================================================================

_ARTIFACT_MODES: frozenset[str] = frozenset(get_args(ArtifactMode))


class ArtifactWriter(threading.Thread):
    """FIFO writer thread for JPEGs, snapshots, JSON files and raw PCM (C-6; daemon thread T8).

 ``put(relpath, data, mode)`` from any thread, never blocking:

 - ``"file"``: ``data`` bytes, or a dict written as indented JSON; replaced atomically.
 - ``"jsonl"``: ``data`` a dict (or one line of bytes) appended as one line.
 - ``"pcm_append"``: raw bytes appended (C-28 audio), flushed per put.

 A ``jsonl`` or ``pcm_append`` path is truncated on its first put in this writer (``"w"`` semantics,
 R9 item 18), then appended. Ownership of a dict passes to the writer at ``put``: do not mutate it
 afterwards. I/O errors never raise; they are counted in ``stats``. ``put`` raises ``ValueError``
 only for a bad call (unknown mode, a path outside the run dir or reserved for the completion
 marker, wrong data type). After ``close`` a ``put`` is dropped and counted.
 """

    def __init__(
        self,
        run_dir: Path | str,
        *,
        max_error_samples: int = 100,
        name: str = "calc-artifact-writer",
    ) -> None:
        super().__init__(name=name, daemon=True)
        self.run_dir = Path(run_dir)
        self._q: queue.SimpleQueue[tuple[Any, ...]] = queue.SimpleQueue()
        self._handles: dict[str, Any] = {}
        self._errors = _ErrorLog(max_error_samples)
        self._lock = threading.Lock()
        self._closing = False
        self._closed = False
        self._timed_out = False
        self._n_put = 0
        self._n_written = 0
        self._bytes = 0
        self._dropped_after_close = 0
        self._files: set[str] = set()

    def start(self) -> None:
        """Start the writer thread (P3). Refused after ``close``."""
        if self._closing:
            raise RuntimeError("ArtifactWriter is closed")
        super().start()

    # ------------------------------------------------------------------ any thread
    def put(
        self, relpath: str, data: bytes | dict[str, Any], mode: ArtifactMode
    ) -> None:
        if mode not in _ARTIFACT_MODES:
            raise ValueError(
                f"mode must be one of {sorted(_ARTIFACT_MODES)}, got {mode!r}"
            )
        rel = _check_relpath(relpath)
        if isinstance(data, (bytearray, memoryview)):
            data = bytes(data)
        if mode == "pcm_append":
            if not isinstance(data, bytes):
                raise ValueError("pcm_append needs bytes")
        elif mode == "jsonl":
            if isinstance(data, bytes):
                if b"\n" in data.rstrip(b"\n"):
                    raise ValueError("jsonl bytes must be exactly one line")
            elif not isinstance(data, Mapping):
                raise ValueError("jsonl needs a dict or one line of bytes")
        else:
            if not isinstance(data, (bytes, Mapping)):
                raise ValueError("file mode needs bytes or a dict")
        with self._lock:
            if self._closing:
                self._dropped_after_close += 1
                return
            self._n_put += 1
            self._q.put(("item", rel, data, mode))

    def flush(self, timeout_s: float) -> bool:
        """Wait until everything put so far is written. Returns False on timeout."""
        done = threading.Event()
        with self._lock:
            if self._closed:
                return True
            self._q.put(("flush", done))
        if not self.is_alive():
            self._drain_inline()
        return done.wait(timeout_s)

    def close(self, timeout_s: float) -> dict[str, Any]:
        """Stop accepting puts, write everything queued and close the files (bounded join).

 Returns ``stats``. On a join timeout the thread is left running (daemon) and
 ``timed_out`` is True; its files are then not closed by this call.
 """
        with self._lock:
            already = self._closing
            self._closing = True
        if not already:
            self._q.put(("close",))
        if self.is_alive():
            self.join(timeout_s)
            if self.is_alive():
                self._timed_out = True
                logger.error(
                    f"calc ArtifactWriter: close timed out after {timeout_s} s; "
                    f"{self._q.qsize()} item(s) pending"
                )
        elif not self._closed:
            # never started (pre-loop failure before P3) or already exited: write inline
            self._drain_inline()
        return self.stats()

    @property
    def closed(self) -> bool:
        return self._closed

    def stats(self) -> dict[str, Any]:
        return {
            "puts": self._n_put,
            "written": self._n_written,
            "bytes": self._bytes,
            "errors": self._errors.count,
            "error_samples": list(self._errors.samples),
            "dropped_after_close": self._dropped_after_close,
            "pending": self._q.qsize(),
            "files": sorted(self._files),
            "closed": self._closed,
            "timed_out": self._timed_out,
        }

    # ------------------------------------------------------------------ writer thread
    def run(self) -> None:
        self._drain(block=True)

    def _drain_inline(self) -> None:
        self._drain(block=False)

    def _drain(self, *, block: bool) -> None:
        while True:
            try:
                msg = self._q.get(block=block)
            except queue.Empty:
                return
            op = msg[0]
            if op == "item":
                _, rel, data, mode = msg
                self._write(rel, data, mode)
            elif op == "flush":
                msg[1].set()
            elif op == "close":
                self._close_handles()
                self._closed = True
                return

    def _write(self, rel: str, data: Any, mode: str) -> None:
        path = self.run_dir / rel
        try:
            if mode == "file":
                payload = data if isinstance(data, bytes) else _dumps_file(data)
                _atomic_write_bytes(path, payload)
                n = len(payload)
            else:
                if mode == "jsonl":
                    payload = (
                        data.rstrip(b"\n") + b"\n"
                        if isinstance(data, bytes)
                        else dumps_line(data).encode("utf-8")
                    )
                else:
                    payload = data
                fh = self._handles.get(rel)
                if fh is None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    fh = open(path, "wb")  # first put truncates ("w" semantics)
                    self._handles[rel] = fh
                fh.write(payload)
                fh.flush()
                n = len(payload)
            self._n_written += 1
            self._bytes += n
            self._files.add(rel)
        except Exception as e:  # noqa: BLE001 - writes never raise
            if self._errors.add(f"artifact {rel}", e):
                logger.error(f"calc ArtifactWriter: write of {rel} failed: {e!r}")

    def _close_handles(self) -> None:
        for rel, fh in list(self._handles.items()):
            try:
                fh.flush()
                os.fsync(fh.fileno())
                fh.close()
            except Exception as e:  # noqa: BLE001
                self._errors.add(f"close {rel}", e)
        self._handles.clear()


# =============================================================================================
# AudioIndex (C-28)
# =============================================================================================


def _n_nonzero_s16(pcm: bytes) -> int:
    if not pcm:
        return 0
    try:
        import numpy as np

        return int(np.count_nonzero(np.frombuffer(pcm, dtype="<i2")))
    except ImportError:  # numpy is in the calc extra; keep a stdlib path anyway
        import array

        a = array.array("h")
        a.frombytes(pcm)
        if sys.byteorder != "little":
            a.byteswap()
        return sum(1 for s in a if s)


def _fit(
    pcm: Optional[bytes], n_bytes: int
) -> tuple[bytes, Literal["ok", "padded", "truncated", "silence"]]:
    if pcm is None or len(pcm) == 0:
        return bytes(n_bytes), "silence"
    pcm = bytes(pcm)
    if len(pcm) == n_bytes:
        return pcm, "ok"
    if len(pcm) < n_bytes:
        return pcm + bytes(n_bytes - len(pcm)), "padded"
    return pcm[:n_bytes], "truncated"


class AudioIndex:
    """Tick-aligned audio files and ``audio/audio_index.jsonl`` (C-28; METRICS Section 1.5).

 Call ``record_tick`` once per tick ``k = 1, 2,...`` at S7 (loop thread):

 - ``user_16k``: the bytes sent to Gemini during tick ``k`` (the user chunk of tick ``k-1``), fitted
 to exactly ``16000*tick_s`` samples (silence-padded or truncated, both counted), appended at
 samples ``[(k-1)*3200, k*3200)``. ``t_first = audio_in.t_first_send``, ``t_end =
 audio_in.t_last_send + 0.020``; without ``audio_in`` both are ``None`` (missing values are
 None; the tick is counted as untimed).
 - ``agent_played_24k``: exactly ``24000*tick_s`` samples at ``[(k-1)*4800, k*4800)``. Either the
 adapter already put them to ``AGENT_PCM_FILE`` through the ArtifactWriter and reports
 ``TickResult.agent_played_24k = {sample_start, n_samples, n_nonzero}`` (ADAPTER 5.3, G22), or the
 caller passes ``agent_pcm`` and the index writes them, or neither and the index writes silence.
 ``t_first = t_mono_start_k``; ``t_end = t_mono_start_{k+1}`` (written when tick ``k+1`` is
 recorded; for the last tick ``t_first + tick_s`` at ``close``).
 - ``desktop_16k`` (only with ``desktop=True``, the call's desktop sound on): the VM's sound mixed into
 the agent's input during tick ``k``, after its gain, at the same samples and times as ``user_16k``
 (the agent heard ``user_16k + desktop_16k``, clipped to 16 bits).
 - ``added_16k`` and ``agent_input_16k`` (every call): the sum of every sound the harness
 mixed into the agent's input this tick (desktop, noise cues, lab room; ``added_pcm``), and the input exactly
 as sent after all mixes (``input_pcm``; the voice when nothing was mixed). Same samples as ``user_16k``.
 ``expect_added(source)`` notes that a planned sound started; ``integrity`` then reports a sound that
 started but never reached ``added_16k`` (RunLogger.finalize puts it in run_meta ``record.audio_integrity``).

 ``row(tick, channel)`` returns the index line once it is final (``user_16k`` at once,
 ``agent_played_24k`` one tick later); the HarnessRequestExecutor uses the ``user_16k`` row of
 ``cue_last_tick + participant_lag_ticks`` for ``played_end = t_end`` (C-7, C-17).
 """

    USER_SR = 16000
    AGENT_SR = 24000

    def __init__(
        self,
        run_dir: Path | str,
        writer: Optional[ArtifactWriter],
        *,
        tick_s: float,
        cfg: Optional["AudioCfg"] = None,
        loop_ident: Optional[int] = None,
        logger_: Optional["RunLogger"] = None,
        desktop: bool = False,  # the desktop sound channel (tau2.desktop.desktop_audio)
        lab: bool = False,  # record room_16k and agent_input_16k (what Gemini received)
    ) -> None:
        if not (math.isfinite(tick_s) and tick_s > 0):
            raise ValueError(f"tick_s must be positive, got {tick_s!r}")
        user_n = self.USER_SR * tick_s
        agent_n = self.AGENT_SR * tick_s
        if abs(user_n - round(user_n)) > 1e-6 or abs(agent_n - round(agent_n)) > 1e-6:
            raise ValueError(
                f"tick_s={tick_s} does not give whole sample counts at 16 and 24 kHz"
            )
        self.run_dir = Path(run_dir)
        self.writer = writer
        self.tick_s = float(tick_s)
        self.user_n = int(round(user_n))
        self.agent_n = int(round(agent_n))
        self.save_user = True if cfg is None else bool(cfg.save_user_16k)
        self.save_agent = True if cfg is None else bool(cfg.save_agent_played_24k)
        self.write_index = True if cfg is None else bool(cfg.audio_index)
        self.desktop = bool(desktop)
        self.lab = bool(lab)
        self._loop_ident = loop_ident
        self._logger = logger_
        self._fh: Any = None
        self._direct: dict[str, Any] = {}
        self._rows: dict[str, dict[int, dict[str, Any]]] = {
            "user_16k": {},
            "agent_played_24k": {},
            "desktop_16k": {},
        }
        self._pending_agent: Optional[dict[str, Any]] = None
        self._next_tick = 1
        self._closed = False
        self._counts = {
            "user_padded": 0,
            "user_truncated": 0,
            "user_silence": 0,
            "user_untimed": 0,
            "agent_from_adapter": 0,
            "agent_from_caller": 0,
            "agent_silence": 0,
            "agent_misaligned": 0,
            "index_write_errors": 0,
            "desktop_ticks": 0,
            "desktop_nonzero_ticks": 0,
            "desktop_missing": 0,
            "added_nonzero_ticks": 0,  # ticks with any added sound
            "input_missing": 0,  # ticks with added sound but no input_pcm from the caller
        }
        self._added_sources: dict[str, int] = {}  # source -> ticks it was mixed (nonzero)
        self._added_expected: dict[str, int] = {}  # source -> planned sounds that started

    # ------------------------------------------------------------------ helpers
    def _assert_loop(self) -> None:
        if self._loop_ident is not None and threading.get_ident() != self._loop_ident:
            raise AssertionError("AudioIndex is loop-thread only (R9 C2)")

    def _put_pcm(self, rel: str, pcm: bytes) -> None:
        if self.writer is not None:
            self.writer.put(rel, pcm, "pcm_append")
            return
        fh = self._direct.get(rel)
        if fh is None:
            path = self.run_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(path, "wb")
            self._direct[rel] = fh
        fh.write(pcm)
        fh.flush()

    def _write_line(self, line: dict[str, Any]) -> None:
        self._rows[line["channel"]][line["tick"]] = line
        if not self.write_index:
            return
        try:
            if self._fh is None:
                path = self.run_dir / AUDIO_INDEX_FILE
                path.parent.mkdir(parents=True, exist_ok=True)
                self._fh = open(path, "w", buffering=1, encoding="utf-8", newline="\n")
            self._fh.write(dumps_line(line))
        except Exception as e:  # noqa: BLE001 - the index never raises on I/O
            self._counts["index_write_errors"] += 1
            logger.error(f"calc AudioIndex: index write failed: {e!r}")

    def _flag(self, what: str, tick: int, t_mono: float, **payload: Any) -> None:
        if self._logger is not None:
            self._logger.emit("write_error", tick, t_mono, what=what, **payload)

    # ------------------------------------------------------------------ API
    @property
    def ticks_recorded(self) -> int:
        return self._next_tick - 1

    def open(self) -> None:
        """Create the index file now (it is otherwise created on the first line)."""
        if self.write_index and self._fh is None:
            path = self.run_dir / AUDIO_INDEX_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(path, "w", buffering=1, encoding="utf-8", newline="\n")

    def record_tick(
        self,
        tick: int,
        t_mono_start: float,
        *,
        user_pcm: Optional[bytes],
        audio_in: Optional[Mapping[str, Any]],
        agent_played: Optional[Mapping[str, Any]] = None,
        agent_pcm: Optional[bytes] = None,
        desktop_pcm: Optional[bytes] = None,
        room_pcm: Optional[bytes] = None,
        input_pcm: Optional[bytes] = None,
        added_pcm: Optional[bytes] = None,
        added_sources: Optional[Sequence[str]] = None,
    ) -> dict[str, Any]:
        """Record tick ``k`` (S7) and return the row field ``audio`` (C-26).

 In the returned row ``agent_played_24k.t_end`` is ``None``: it is final only in the index,
 one tick later (C-26).

 Raises:
 AssertionError: off the loop thread when ``loop_ident`` is set.
 RuntimeError: after ``close``.
 ValueError: ``tick`` is not the next tick (alignment needs every tick, in order).
 """
        self._assert_loop()
        if self._closed:
            raise RuntimeError("AudioIndex is closed")
        if tick != self._next_tick:
            raise ValueError(
                f"AudioIndex.record_tick: expected tick {self._next_tick}, got {tick}"
            )
        t_start = float(t_mono_start)

        # the previous tick's agent line is final now: t_end = this tick's start (C-28)
        if self._pending_agent is not None:
            self._pending_agent["t_end"] = t_start
            self._write_line(self._pending_agent)
            self._pending_agent = None

        # ---- user_16k
        u_start = (tick - 1) * self.user_n
        u_pcm, u_fit = _fit(user_pcm, self.user_n * _SAMPLE_WIDTH)
        if u_fit != "ok":
            self._counts[f"user_{u_fit}"] += 1
        if self.save_user:
            self._put_pcm(USER_PCM_FILE, u_pcm)
        u_nonzero = _n_nonzero_s16(u_pcm)
        t_first: Optional[float] = None
        t_end: Optional[float] = None
        if audio_in is not None and audio_in.get("t_first_send") is not None:
            t_first = float(audio_in["t_first_send"])
            t_last = audio_in.get("t_last_send")
            t_end = (float(t_last) if t_last is not None else t_first) + _PACKET_S
        else:
            self._counts["user_untimed"] += 1
        user_line = {
            "tick": tick,
            "channel": "user_16k",
            "sr": self.USER_SR,
            "sample_start": u_start,
            "n_samples": self.user_n,
            "n_nonzero": u_nonzero,
            "t_first": t_first,
            "t_end": t_end,
            "t_mono_start": t_start,
        }
        self._write_line(user_line)

        # ---- desktop_16k (desktop sound on only): the same samples and times as user_16k
        desktop_row: Optional[dict[str, Any]] = None
        if self.desktop:
            if desktop_pcm is None:
                self._counts["desktop_missing"] += 1
            d_pcm, _ = _fit(desktop_pcm, self.user_n * _SAMPLE_WIDTH)
            self._put_pcm(DESKTOP_PCM_FILE, d_pcm)
            d_nonzero = _n_nonzero_s16(d_pcm)
            self._counts["desktop_ticks"] += 1
            if d_nonzero:
                self._counts["desktop_nonzero_ticks"] += 1
            self._write_line({**user_line, "channel": "desktop_16k", "n_nonzero": d_nonzero})
            desktop_row = {
                "sample_start": u_start,
                "n_samples": self.user_n,
                "n_nonzero": d_nonzero,
                "t_first": t_first,
                "t_end": t_end,
            }

        # ---- room_16k and agent_input_16k: the same samples as user_16k, every tick (silence when
        # nothing plays; the input falls back to the voice when no mix happened this tick)
        if self.lab:
            r_pcm, _ = _fit(room_pcm, self.user_n * _SAMPLE_WIDTH)
            self._put_pcm(LAB_ROOM_PCM_FILE, r_pcm)  # agent_input_16k: every call, below

        # ---- added_16k and agent_input_16k, every call: the same samples as user_16k (silence
        # when nothing was added; the input falls back to the voice when no mix happened this tick)
        ad_pcm, _ = _fit(added_pcm, self.user_n * _SAMPLE_WIDTH)
        if _n_nonzero_s16(ad_pcm):
            self._counts["added_nonzero_ticks"] += 1
            for src in set(added_sources or ("unnamed",)):
                self._added_sources[src] = self._added_sources.get(src, 0) + 1
            if input_pcm is None:
                self._counts["input_missing"] += 1
        if self.save_user:
            in_pcm, _ = _fit(input_pcm if input_pcm is not None else user_pcm, self.user_n * _SAMPLE_WIDTH)
            self._put_pcm(ADDED_PCM_FILE, ad_pcm)
            self._put_pcm(INPUT_PCM_FILE, in_pcm)

        # ---- agent_played_24k
        a_start = (tick - 1) * self.agent_n
        if agent_pcm is not None:
            a_pcm, a_fit = _fit(agent_pcm, self.agent_n * _SAMPLE_WIDTH)
            if a_fit in ("padded", "truncated"):
                self._counts["agent_misaligned"] += 1
                self._flag(
                    "agent_played_24k_length",
                    tick,
                    t_start,
                    expected_samples=self.agent_n,
                    got_bytes=len(agent_pcm),
                )
            if self.save_agent:
                self._put_pcm(AGENT_PCM_FILE, a_pcm)
            a_nonzero = _n_nonzero_s16(a_pcm)
            self._counts["agent_from_caller"] += 1
        elif agent_played is not None:
            got_start = agent_played.get("sample_start")
            got_n = agent_played.get("n_samples")
            if got_start != a_start or got_n != self.agent_n:
                self._counts["agent_misaligned"] += 1
                self._flag(
                    "agent_played_24k_alignment",
                    tick,
                    t_start,
                    expected_sample_start=a_start,
                    expected_n_samples=self.agent_n,
                    sample_start=got_start,
                    n_samples=got_n,
                )
            a_nonzero = int(agent_played.get("n_nonzero") or 0)
            self._counts["agent_from_adapter"] += 1
        else:
            if self.save_agent:
                self._put_pcm(AGENT_PCM_FILE, bytes(self.agent_n * _SAMPLE_WIDTH))
            a_nonzero = 0
            self._counts["agent_silence"] += 1
        self._pending_agent = {
            "tick": tick,
            "channel": "agent_played_24k",
            "sr": self.AGENT_SR,
            "sample_start": a_start,
            "n_samples": self.agent_n,
            "n_nonzero": a_nonzero,
            "t_first": t_start,
            "t_end": None,
            "t_mono_start": t_start,
        }
        self._next_tick += 1
        out = {
            "user_16k": {
                "sample_start": u_start,
                "n_samples": self.user_n,
                "t_first": t_first,
                "t_end": t_end,
            },
            "agent_played_24k": {
                "sample_start": a_start,
                "n_samples": self.agent_n,
                "n_nonzero": a_nonzero,
                "t_first": t_start,
                "t_end": None,
            },
        }
        if desktop_row is not None:
            out["desktop_16k"] = desktop_row
        return out

    def expect_added(self, source: str) -> None:
        """a planned sound (a noise cue, a lab room event) started; the record must hold it."""
        self._added_expected[str(source)] = self._added_expected.get(str(source), 0) + 1

    def integrity(self) -> dict[str, Any]:
        """did every sound that started reach ``added_16k``? ``problems`` empty means yes."""
        problems: list[str] = []
        if self._added_expected and not self.save_user:
            problems.append("sounds started but audio saving is off (audio.save_user_16k false)")
        for src, n in sorted(self._added_expected.items()):
            if n and not self._added_sources.get(src):
                problems.append(f"{src}: {n} sound(s) started but no tick of added_16k holds it")
        if self._counts["input_missing"]:
            problems.append(f"{self._counts['input_missing']} tick(s) with added sound but no agent input recorded")
        return {
            "expected": dict(self._added_expected),
            "mixed_ticks": dict(self._added_sources),
            "added_nonzero_ticks": self._counts["added_nonzero_ticks"],
            "problems": problems,
        }

    def row(self, tick: int, channel: AudioChannel) -> Optional[dict[str, Any]]:
        """The final index line of ``tick`` and ``channel``, or None while it does not exist."""
        line = self._rows[channel].get(tick)
        return None if line is None else dict(line)

    def close(self, t_end_last: Optional[float] = None) -> dict[str, Any]:
        """Write the last agent line (``t_end = t_end_last`` or ``t_first + tick_s``) and close.

 Idempotent; returns ``stats``.
 """
        if not self._closed:
            if self._pending_agent is not None:
                p = self._pending_agent
                p["t_end"] = (
                    float(t_end_last)
                    if t_end_last is not None
                    else p["t_first"] + self.tick_s
                )
                self._write_line(p)
                self._pending_agent = None
            for fh in [self._fh, *self._direct.values()]:
                if fh is None:
                    continue
                try:
                    fh.flush()
                    os.fsync(fh.fileno())
                    fh.close()
                except Exception as e:  # noqa: BLE001
                    self._counts["index_write_errors"] += 1
                    logger.error(f"calc AudioIndex: close failed: {e!r}")
            self._fh = None
            self._direct.clear()
            self._closed = True
        return self.stats()

    def stats(self) -> dict[str, Any]:
        return {
            "ticks": self.ticks_recorded,
            "user_samples_per_tick": self.user_n,
            "agent_samples_per_tick": self.agent_n,
            **self._counts,
        }


# =============================================================================================
# Audio helpers
# =============================================================================================


def pcm_to_wav(
    pcm_path: Path | str,
    wav_path: Path | str,
    sample_rate: int,
    *,
    channels: int = 1,
    sampwidth: int = _SAMPLE_WIDTH,
    chunk_bytes: int = 1 << 20,
) -> int:
    """Stream raw little-endian PCM into a WAV file (atomic). Returns the number of frames."""
    pcm_path = Path(pcm_path)
    wav_path = Path(wav_path)
    tmp = wav_path.with_name(f".{wav_path.name}{_TMP_SUFFIX}")
    frame_bytes = channels * sampwidth
    n_frames = 0
    with open(pcm_path, "rb") as src, wave.open(str(tmp), "wb") as dst:
        dst.setnchannels(channels)
        dst.setsampwidth(sampwidth)
        dst.setframerate(sample_rate)
        carry = b""
        while True:
            chunk = src.read(chunk_bytes)
            if not chunk:
                break
            chunk = carry + chunk
            usable = len(chunk) - (len(chunk) % frame_bytes)
            carry = chunk[usable:]
            dst.writeframes(chunk[:usable])
            n_frames += usable // frame_bytes
    os.replace(tmp, wav_path)
    return n_frames


def load_audio_index(path: Path | str) -> list[dict[str, Any]]:
    """Read ``audio/audio_index.jsonl`` (a ``calc`` dir or the file itself)."""
    p = Path(path)
    if p.is_dir():
        p = p / AUDIO_INDEX_FILE
    with open(p, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _line_for(
    lines: Iterable[Mapping[str, Any]], channel: str, sample: float
) -> Optional[Mapping[str, Any]]:
    for line in lines:
        if line["channel"] != channel:
            continue
        s0 = line["sample_start"]
        if s0 <= sample < s0 + line["n_samples"]:
            return line
    return None


def t_mono_of_sample(
    lines: Iterable[Mapping[str, Any]], channel: AudioChannel, sample: float
) -> Optional[float]:
    """``t(s) = t_first + (s - sample_start) / n_samples * (t_end - t_first)`` (C-28, METRICS 1.5).

 None when no line covers ``sample`` or the line has no timing.
 """
    line = _line_for(lines, channel, sample)
    if line is None or line["t_first"] is None or line["t_end"] is None:
        return None
    frac = (sample - line["sample_start"]) / line["n_samples"]
    return line["t_first"] + frac * (line["t_end"] - line["t_first"])


def sample_of_t_mono(
    lines: Iterable[Mapping[str, Any]], channel: AudioChannel, t: float
) -> Optional[float]:
    """Inverse of ``t_mono_of_sample``: the (fractional) sample position played at ``t``."""
    for line in lines:
        if (
            line["channel"] != channel
            or line["t_first"] is None
            or line["t_end"] is None
        ):
            continue
        if line["t_first"] <= t < line["t_end"]:
            frac = (t - line["t_first"]) / (line["t_end"] - line["t_first"])
            return line["sample_start"] + frac * line["n_samples"]
    return None


# =============================================================================================
# MANIFEST and completion marker (C-26, I-13)
# =============================================================================================


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _record_files(run_dir: Path) -> list[str]:
    """Every record file under ``run_dir`` except the manifest, the marker, tmp files and ``post/``."""
    out: list[str] = []
    for p in run_dir.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(run_dir).as_posix()
        if rel in (MANIFEST_FILE, RUN_META_FILE):
            continue
        if rel.split("/", 1)[0] == "post":  # metrics products, written after completion
            continue
        if p.name.startswith(".") and p.name.endswith(_TMP_SUFFIX):
            continue
        out.append(rel)
    return sorted(out)


def write_manifest(run_dir: Path | str) -> tuple[str, int]:
    """Write ``MANIFEST.sha256`` (``sha256sum`` format, sorted paths). Returns (its sha256, n files)."""
    run_dir = Path(run_dir)
    lines = [
        f"{_sha256_file(run_dir / rel)}  {rel}\n" for rel in _record_files(run_dir)
    ]
    data = "".join(lines).encode("utf-8")
    _atomic_write_bytes(run_dir / MANIFEST_FILE, data)
    return hashlib.sha256(data).hexdigest(), len(lines)


def verify_run_dir(run_dir: Path | str) -> list[str]:
    """Check a finished run directory (C-26, I-13). Returns the problems; empty means it verifies.

 Checks: ``run_meta.json`` exists, parses and has schema ``calc-run-3``; ``MANIFEST.sha256`` exists
 and its sha256 equals ``run_meta.manifest_sha256``; every listed file exists with its hash;
 every record file is listed; ``run_meta.json`` was written last (newest mtime).
 """
    run_dir = Path(run_dir)
    problems: list[str] = []
    meta_path = run_dir / RUN_META_FILE
    man_path = run_dir / MANIFEST_FILE
    if not meta_path.is_file():
        return [f"{RUN_META_FILE} missing (run incomplete)"]
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return [f"{RUN_META_FILE} unreadable: {e!r}"]
    if meta.get("schema") != RUN_SCHEMA:
        problems.append(
            f"{RUN_META_FILE} schema {meta.get('schema')!r} != {RUN_SCHEMA!r}"
        )
    missing_keys = [k for k in RUN_META_KEYS if k not in meta]
    if missing_keys:
        problems.append(f"{RUN_META_FILE} lacks keys {missing_keys}")
    if not man_path.is_file():
        problems.append(f"{MANIFEST_FILE} missing")
        return problems
    man_bytes = man_path.read_bytes()
    if hashlib.sha256(man_bytes).hexdigest() != meta.get("manifest_sha256"):
        problems.append(
            f"{MANIFEST_FILE} sha256 does not match run_meta.manifest_sha256"
        )
    listed: dict[str, str] = {}
    for n, raw in enumerate(man_bytes.decode("utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        digest, sep, rel = raw.partition("  ")
        if not sep or len(digest) != 64:
            problems.append(f"{MANIFEST_FILE} line {n} malformed")
            continue
        listed[rel] = digest
    for rel, digest in listed.items():
        p = run_dir / rel
        if not p.is_file():
            problems.append(f"listed file missing: {rel}")
        elif _sha256_file(p) != digest:
            problems.append(f"sha256 mismatch: {rel}")
    for rel in _record_files(run_dir):
        if rel not in listed:
            problems.append(f"file not in {MANIFEST_FILE}: {rel}")
    meta_mtime = meta_path.stat().st_mtime_ns
    for rel in [*listed, MANIFEST_FILE]:
        p = run_dir / rel
        if p.is_file() and p.stat().st_mtime_ns > meta_mtime:
            problems.append(f"{rel} is newer than {RUN_META_FILE} (marker not last)")
    return problems


def _count_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    with open(path, "rb") as f:
        return sum(1 for line in f if line.strip())


def _last_tick(path: Path) -> Optional[int]:
    last: Optional[int] = None
    if not path.is_file():
        return None
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                t = json.loads(line).get("tick")
            except Exception:  # noqa: BLE001 - a torn last line after a kill
                continue
            if isinstance(t, int):
                last = t
    return last


def _record_world(world: Any) -> str:
    """``run_meta.json`` ``world``: the world the record belongs to, as the caller names it (the call's world name),
 else the active desktop call's world. Records finalized before say ``calc`` (the domain name) for every
 desktop-VM world; their ``outcome.json`` ``world`` and their record path name the world."""
    if world:
        return str(world)
    try:
        from tau2.desktop.call import active_call

        call = active_call(required=False)
    except Exception:  # noqa: BLE001 - finalize never raises; the record keeps the domain name
        call = None
    return call.name if call is not None else "calc"


def _build_run_meta(
    meta: Mapping[str, Any],
    *,
    rows_written: int,
    events_written: int,
    write_errors: int,
    last_tick: Optional[int],
    manifest_sha256: Optional[str],
    record: Mapping[str, Any],
) -> dict[str, Any]:
    meta = dict(meta)
    errors: list[str] = list(record.get("meta_errors", []))
    status = meta.pop("status", None)
    if status not in RUN_STATUSES:
        errors.append(
            f"status {status!r} not in {list(RUN_STATUSES)}; recorded as partial"
        )
        meta["status_requested"] = status
        status = "partial"
    reasons_in = meta.pop("degraded_reasons", None) or []
    reasons: list[str] = []
    for r in reasons_in:
        if r not in reasons:
            reasons.append(r)
    unknown = [r for r in reasons if r not in DEGRADED_REASONS]
    if unknown:
        errors.append(f"degraded_reasons outside the C-26 vocabulary: {unknown}")
    degraded = bool(meta.pop("degraded", False)) or bool(reasons)
    out: dict[str, Any] = {
        "schema": RUN_SCHEMA,
        "world": _record_world(meta.pop("world", None)),
        "status": status,
        "degraded": degraded,
        "degraded_reasons": reasons,
        "halted": bool(meta.pop("halted", False)),
        "fatal_stage": meta.pop("fatal_stage", None),
        "ticks": meta.pop("ticks", last_tick),
        "rows_written": rows_written,
        "events_written": events_written,
        "write_errors": write_errors,
        "config_sha256": meta.pop("config_sha256", None),
        "manifest_sha256": manifest_sha256,
        "clock_owners": meta.pop("clock_owners", None),
        "participant_lag_ticks": meta.pop("participant_lag_ticks", None),
        "timings": meta.pop("timings", None),
        "started": meta.pop("started", None),
        "ended": meta.pop("ended", None) or _utc_now_iso(),
    }
    for k in (
        "schema",
        "rows_written",
        "events_written",
        "write_errors",
        "manifest_sha256",
    ):
        meta.pop(k, None)  # computed here, never taken from the caller
    out.update(meta)  # extra keys such as `error` (C-19 abort) are kept
    rec = dict(record)
    rec["meta_errors"] = errors
    out["record"] = rec
    return out


def finalize_run_dir(
    run_dir: Path | str,
    meta: Mapping[str, Any],
    *,
    rows_written: Optional[int] = None,
    events_written: Optional[int] = None,
    write_errors: int = 0,
    record: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Write ``MANIFEST.sha256`` then ``run_meta.json`` last (C-26, I-13), from disk alone.

 Used by ``RunLogger.finalize``; usable directly when the logger object is gone (counts are then
 taken from the files). Never raises: a manifest failure is recorded and ``run_meta.json`` is
 still written; only a failure to write ``run_meta.json`` itself is logged and returned as
 ``{"error":...}`` in place of the meta.
 """
    run_dir = Path(run_dir)
    rec: dict[str, Any] = dict(record or {})
    errs: list[str] = list(rec.get("meta_errors", []))
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:  # noqa: BLE001
        errs.append(f"mkdir: {e!r}")
    manifest_sha: Optional[str] = None
    try:
        manifest_sha, n_files = write_manifest(run_dir)
        rec["manifest_files"] = n_files
    except Exception as e:  # noqa: BLE001
        errs.append(f"manifest: {e!r}")
        write_errors += 1
    rec["meta_errors"] = errs
    built = _build_run_meta(
        meta,
        rows_written=(
            rows_written
            if rows_written is not None
            else _count_lines(run_dir / TICKS_FILE)
        ),
        events_written=(
            events_written
            if events_written is not None
            else _count_lines(run_dir / EVENTS_FILE)
        ),
        write_errors=write_errors,
        last_tick=_last_tick(run_dir / TICKS_FILE),
        manifest_sha256=manifest_sha,
        record=rec,
    )
    try:
        _atomic_write_bytes(run_dir / RUN_META_FILE, _dumps_file(built))
    except Exception as e:  # noqa: BLE001 - finalize never raises
        logger.error(f"calc run record: writing {RUN_META_FILE} failed: {e!r}")
        return {"error": repr(e), **built}
    return built


# =============================================================================================
# RunLogger (C-6, loop thread T0)
# =============================================================================================


class RunLogger:
    """Line-flushed writer of ``ticks.jsonl``, ``events.jsonl`` and ``actions.jsonl`` (C-6).

 Args:
 run_dir: the episode ``calc/`` directory ``D`` (``calc_dir_for``).
 loop_ident: ``threading.get_ident`` of the loop thread; ``None`` binds the constructing
 thread.
 cfg: ``LoggingCfg`` (``max_write_errors`` caps the error samples; the count is not capped).
 clock: the episode clock, used to rebase pre-loop stamps (``start_episode``) and to stamp
 the logger's own ``write_error`` events.
 writer, audio_index: closed by ``finalize`` before the manifest is computed (also attachable
 later with ``attach``).

 Lifecycle (Section 2.1): built at B2 (nothing open), ``open`` at P3, ``start_episode`` at P8
 (buffered pre-loop events are rebased onto ``episode_t0`` and written, negative ``t_mono``),
 ``finalize(meta)`` from the artifact finalizer or ``runtime.abort``. Events emitted before
 ``start_episode`` are buffered; if the clock never starts, ``finalize`` rebases them onto the
 finalize time and records ``t_mono_origin = "finalize"``.

 Event line (C-26, METRICS 1.2): ``{seq, tick, t_mono, kind, session_gen, payload}``. A
 ``session_gen=`` keyword moves to the envelope (``null`` when not given); payload keys named
 ``seq``, ``tick``, ``t_mono`` or ``kind`` are stored as ``payload_<key>``.
 """

    def __init__(
        self,
        run_dir: Path | str,
        loop_ident: Optional[int],
        cfg: "LoggingCfg",
        *,
        clock: Optional["EpisodeClock"] = None,
        writer: Optional[ArtifactWriter] = None,
        audio_index: Optional[AudioIndex] = None,
    ) -> None:
        self.run_dir = Path(run_dir)
        self._loop_ident = (
            threading.get_ident() if loop_ident is None else int(loop_ident)
        )
        self._cap = int(getattr(cfg, "max_write_errors"))
        if self._cap < 1:
            raise ValueError("logging.max_write_errors must be >= 1")
        self._clock = clock
        self._writer = writer
        self._audio = audio_index
        self._errors = _ErrorLog(self._cap)
        self._enc = _EncodeStats()
        self._fh: dict[str, Any] = {}
        self._opened = False
        self._episode_started = False
        self._finalized = False
        self._final_meta: Optional[dict[str, Any]] = None
        self._pending_events: list[
            tuple[int, int, float, str, Any, dict[str, Any]]
        ] = []
        self._pending_lines: dict[str, list[str]] = {TICKS_FILE: [], ACTIONS_FILE: []}
        self._seq = 0
        self._rows = 0
        self._events = 0
        self._actions = 0
        self._last_row_tick: Optional[int] = None
        self._row_sequence_errors = 0
        self._late_calls = 0
        self._unknown_kinds: set[str] = set()
        self._t_mono_origin = "episode_t0"
        self._in_write_error = False

    # ------------------------------------------------------------------ wiring
    def attach(
        self,
        *,
        writer: Optional[ArtifactWriter] = None,
        audio_index: Optional[AudioIndex] = None,
        clock: Optional["EpisodeClock"] = None,
    ) -> None:
        if writer is not None:
            self._writer = writer
        if audio_index is not None:
            self._audio = audio_index
        if clock is not None:
            self._clock = clock

    def bind_loop_thread(self, ident: Optional[int] = None) -> None:
        self._loop_ident = threading.get_ident() if ident is None else ident

    @property
    def loop_ident(self) -> int:
        return self._loop_ident

    @property
    def finalized(self) -> bool:
        return self._finalized

    def _assert_loop(self, what: str) -> None:
        if threading.get_ident() != self._loop_ident:
            # an explicit raise, not `assert`, so the R9 C2 guard survives python -O
            raise AssertionError(
                f"RunLogger.{what} called off the loop thread (R9 C2): thread "
                f"{threading.get_ident()} != loop {self._loop_ident}"
            )

    # ------------------------------------------------------------------ files
    def open(self) -> None:
        """Create ``run_dir`` and open the three logs (``"w"``, line-buffered). Idempotent (P3)."""
        if self._opened:
            return
        try:
            self.run_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            self._error("mkdir", e)
        for rel in (TICKS_FILE, EVENTS_FILE, ACTIONS_FILE):
            try:
                self._fh[rel] = open(
                    self.run_dir / rel, "w", buffering=1, encoding="utf-8", newline="\n"
                )
            except Exception as e:  # noqa: BLE001
                self._error(f"open {rel}", e)
        self._opened = True
        for rel, lines in self._pending_lines.items():
            for line in lines:
                self._write(rel, line)
            lines.clear()
        if self._episode_started:
            self._flush_pending_events(origin_raw=None)

    def _error(self, what: str, exc: BaseException | str) -> None:
        if self._errors.add(what, exc):
            logger.error(f"calc RunLogger: {what}: {exc!r}")

    def _write(self, rel: str, line: str) -> bool:
        fh = self._fh.get(rel)
        if fh is None:
            if not self._opened:
                self._pending_lines.setdefault(rel, []).append(line)
                return True
            self._error(f"write {rel}", "file not open")
            return False
        try:
            fh.write(line)
            return True
        except Exception as e:  # noqa: BLE001
            self._error(f"write {rel}", e)
            return False

    def _now(self, fallback: float) -> float:
        if self._clock is not None and getattr(self._clock, "started", True):
            try:
                return float(self._clock.now())
            except Exception:  # noqa: BLE001
                return fallback
        return fallback

    def _write_error_event(self, tick: int, t_mono: float, **payload: Any) -> None:
        if self._in_write_error:
            return
        self._in_write_error = True
        try:
            self.emit("write_error", tick, t_mono, **payload)
        finally:
            self._in_write_error = False

    # ------------------------------------------------------------------ events
    def _rebase(self, t: float, origin_raw: Optional[float]) -> float:
        if self._clock is None:
            return t
        rebase = getattr(self._clock, "rebase", None)
        if rebase is None:
            return t
        try:
            return rebase(t) if origin_raw is None else rebase(t, origin_raw=origin_raw)
        except Exception as e:  # noqa: BLE001
            self._error("rebase", e)
            return t

    def _event_line(
        self,
        seq: int,
        tick: int,
        t_mono: float,
        kind: str,
        session_gen: Any,
        payload: dict[str, Any],
    ) -> str:
        env = {
            "seq": seq,
            "tick": tick,
            "t_mono": t_mono,
            "kind": kind,
            "session_gen": session_gen,
            "payload": payload,
        }
        return dumps_line(env, self._enc)

    def emit(self, kind: str, tick: int, t_mono: float, /, **payload: Any) -> int:
        """Append one event (loop thread only) and return its ``seq``; ``-1`` after ``finalize``.

 Raises:
 AssertionError: off the loop thread (R9 C2). Nothing else raises.
 """
        self._assert_loop("emit")
        if self._finalized:
            self._late_calls += 1
            return -1
        seq = self._seq
        self._seq += 1
        try:
            session_gen = payload.pop("session_gen", None)
            body = {
                (f"payload_{k}" if k in _ENVELOPE_KEYS else k): v
                for k, v in payload.items()
            }
            if not is_known_event_kind(kind):
                self._unknown_kinds.add(kind)
            t = float(t_mono)
            if not self._episode_started or not self._opened:
                self._pending_events.append((seq, tick, t, kind, session_gen, body))
                return seq
            line = self._event_line(
                seq, tick, self._rebase(t, None), kind, session_gen, body
            )
        except Exception as e:  # noqa: BLE001 - never raise on content
            self._error(f"emit {kind}", e)
            return seq
        if self._write(EVENTS_FILE, line):
            self._events += 1
        return seq

    def _flush_pending_events(self, origin_raw: Optional[float]) -> None:
        pending, self._pending_events = self._pending_events, []
        for seq, tick, t, kind, session_gen, body in pending:
            try:
                line = self._event_line(
                    seq, tick, self._rebase(t, origin_raw), kind, session_gen, body
                )
            except Exception as e:  # noqa: BLE001
                self._error(f"emit {kind}", e)
                continue
            if self._write(EVENTS_FILE, line):
                self._events += 1

    def start_episode(self, clock: Optional["EpisodeClock"] = None) -> None:
        """P8, after ``clock.start``: write the buffered pre-loop events rebased onto ``episode_t0``."""
        self._assert_loop("start_episode")
        if clock is not None:
            self._clock = clock
        self._episode_started = True
        if self._opened:
            self._flush_pending_events(origin_raw=None)

    # ------------------------------------------------------------------ rows and actions
    def write_row(self, row: dict[str, Any]) -> None:
        """Append one tick row to ``ticks.jsonl`` (S7, loop thread only; one row per tick, I-2).

 A row whose ``tick`` is not the previous row's plus one is still written, counted in
 ``row_sequence_errors`` and reported by a ``write_error`` event.
 """
        self._assert_loop("write_row")
        if self._finalized:
            self._late_calls += 1
            return
        tick = row.get("tick") if isinstance(row, Mapping) else None
        if not isinstance(tick, int) or isinstance(tick, bool):
            self._row_sequence_errors += 1
            self._error("write_row", f"row without an int tick: {tick!r}")
        elif self._last_row_tick is not None and tick != self._last_row_tick + 1:
            self._row_sequence_errors += 1
            self._error(
                "write_row",
                f"tick {tick} after {self._last_row_tick} (one row per tick)",
            )
            self._write_error_event(
                tick,
                self._now(float(row.get("t_mono_start") or 0.0)),
                what="row_sequence",
                previous_tick=self._last_row_tick,
            )
        try:
            line = dumps_line(row, self._enc)
        except Exception as e:  # noqa: BLE001
            self._error("write_row encode", e)
            return
        if self._write(TICKS_FILE, line):
            self._rows += 1
            if isinstance(tick, int):
                self._last_row_tick = tick
        else:
            self._write_error_event(
                tick if isinstance(tick, int) else -1,
                self._now(0.0),
                what="ticks_write",
            )

    def write_action(self, rec: "ActionRecord") -> None:
        """Append one ``ActionRecord`` at its final state to ``actions.jsonl`` (loop thread only)."""
        self._assert_loop("write_action")
        if self._finalized:
            self._late_calls += 1
            return
        try:
            line = dumps_line(rec, self._enc)
        except Exception as e:  # noqa: BLE001
            self._error("write_action encode", e)
            return
        if self._write(ACTIONS_FILE, line):
            self._actions += 1
        else:
            self._write_error_event(
                -1,
                self._now(0.0),
                what="actions_write",
                action_id=getattr(rec, "action_id", None),
            )

    # ------------------------------------------------------------------ finalize
    def stats(self) -> dict[str, Any]:
        return {
            "rows_written": self._rows,
            "events_written": self._events,
            "actions_written": self._actions,
            "write_errors": self._errors.count,
            "write_error_samples": list(self._errors.samples),
            "row_sequence_errors": self._row_sequence_errors,
            "late_calls": self._late_calls,
            "unknown_event_kinds": sorted(self._unknown_kinds),
            "encode_fallbacks": self._enc.fallbacks,
            "nonfinite_values": self._enc.nonfinite,
            "pending_events": len(self._pending_events),
        }

    def finalize(
        self, meta: dict[str, Any], *, writer_timeout_s: float = 2.0
    ) -> dict[str, Any]:
        """Close the record and write ``MANIFEST.sha256`` then ``run_meta.json`` last (I-13).

 Order: open the logs if a pre-loop failure came first; write buffered pre-loop events; close
 the AudioIndex (last agent line); close the ArtifactWriter (bounded); convert
 ``audio/*.pcm`` to WAV; close the logs (fsync); manifest; ``run_meta.json``. Idempotent:
 a second call returns the first result. Never raises. Any thread may call it.

 ``meta`` supplies ``status`` (one of ``RUN_STATUSES``), ``degraded_reasons``, ``halted``,
 ``fatal_stage``, ``config_sha256``, ``clock_owners``, ``participant_lag_ticks``, ``timings``,
 ``started``, ``ended``, ``world`` (the call's world name; else the active call's), and optionally
 ``ticks``, ``error`` or other keys; the logger adds ``schema``, ``rows_written``, ``events_written``,
 ``write_errors``, ``manifest_sha256`` and a ``record`` block of writer, audio and logger statistics.
 """
        if self._finalized and self._final_meta is not None:
            return self._final_meta
        self._finalized = True
        record: dict[str, Any] = {}
        try:
            if not self._opened:
                self.open()
            if self._pending_events:
                origin_raw: Optional[float] = None
                started = getattr(self._clock, "started", True) if self._clock else True
                if not started:
                    # an unstarted wall clock: pre-loop stamps become seconds before finalize;
                    # a started clock rebases them onto episode_t0 like start_episode does
                    raw = getattr(self._clock, "raw", None)
                    origin_raw = raw() if callable(raw) else None
                    if origin_raw is not None:
                        self._t_mono_origin = "finalize"
                self._flush_pending_events(origin_raw=origin_raw)
        except Exception as e:  # noqa: BLE001
            self._error("finalize events", e)

        if self._audio is not None:
            try:
                record["audio"] = self._audio.close()
            except Exception as e:  # noqa: BLE001
                self._error("audio index close", e)

        writer_clean = True
        if self._writer is not None:
            try:
                wstats = self._writer.close(writer_timeout_s)
                record["writer"] = {k: v for k, v in wstats.items() if k != "files"}
                writer_clean = not wstats.get("timed_out", False)
            except Exception as e:  # noqa: BLE001
                writer_clean = False
                self._error("writer close", e)

        audio_files: dict[str, Any] = {}
        for pcm_rel, wav_rel, sr in (
            (USER_PCM_FILE, USER_WAV_FILE, AudioIndex.USER_SR),
            (AGENT_PCM_FILE, AGENT_WAV_FILE, AudioIndex.AGENT_SR),
            (DESKTOP_PCM_FILE, DESKTOP_WAV_FILE, AudioIndex.USER_SR),  # desktop sound, when on
            (LAB_ROOM_PCM_FILE, LAB_ROOM_WAV_FILE, AudioIndex.USER_SR),  # the room, when on
            (ADDED_PCM_FILE, ADDED_WAV_FILE, AudioIndex.USER_SR),  # every call: all added sound
            (INPUT_PCM_FILE, INPUT_WAV_FILE, AudioIndex.USER_SR),  # every call: what the agent received
        ):
            pcm = self.run_dir / pcm_rel
            if not pcm.is_file():
                continue
            try:
                frames = pcm_to_wav(pcm, self.run_dir / wav_rel, sr)
                audio_files[wav_rel] = frames
                if writer_clean:
                    pcm.unlink()
            except Exception as e:  # noqa: BLE001
                self._error(f"pcm to wav {pcm_rel}", e)
        if audio_files:
            record["audio_frames"] = audio_files
            if self._audio is not None:
                n = self._audio.ticks_recorded
                for wav_rel, per_tick in (
                    (USER_WAV_FILE, self._audio.user_n),
                    (AGENT_WAV_FILE, self._audio.agent_n),
                    (DESKTOP_WAV_FILE, self._audio.user_n),
                    (LAB_ROOM_WAV_FILE, self._audio.user_n),
                    (ADDED_WAV_FILE, self._audio.user_n),
                    (INPUT_WAV_FILE, self._audio.user_n),
                ):
                    if wav_rel in audio_files and audio_files[wav_rel] != n * per_tick:
                        self._error(
                            f"audio length {wav_rel}",
                            f"{audio_files[wav_rel]} frames != {n} ticks x {per_tick}",
                        )

        # every planned sound that started must be in the saved added_16k; a gap is a loud
        # write error and run_meta record.audio_integrity.ok false (so a page is never built without its TV again)
        if self._audio is not None:
            try:
                integ = self._audio.integrity()
                if integ["expected"] and self._audio.save_user:
                    wav = self.run_dir / ADDED_WAV_FILE
                    if not wav.is_file():
                        integ["problems"].append(f"{ADDED_WAV_FILE} missing")
                    else:
                        with wave.open(str(wav), "rb") as w:
                            if not _n_nonzero_s16(w.readframes(w.getnframes())):
                                integ["problems"].append(f"{ADDED_WAV_FILE} is silent")
                    if not (self.run_dir / INPUT_WAV_FILE).is_file():
                        integ["problems"].append(f"{INPUT_WAV_FILE} missing")
                integ["ok"] = not integ["problems"]
                record["audio_integrity"] = integ
                for prob in integ["problems"]:
                    self._error("audio_integrity", prob)
            except Exception as e:  # noqa: BLE001
                self._error("audio_integrity", e)

        for rel, fh in list(self._fh.items()):
            try:
                fh.flush()
                os.fsync(fh.fileno())
                fh.close()
            except Exception as e:  # noqa: BLE001
                self._error(f"close {rel}", e)
        self._fh.clear()

        stats = self.stats()
        record.update(
            {
                "actions_written": stats["actions_written"],
                "row_sequence_errors": stats["row_sequence_errors"],
                "late_calls": stats["late_calls"],
                "unknown_event_kinds": stats["unknown_event_kinds"],
                "encode_fallbacks": stats["encode_fallbacks"],
                "nonfinite_values": stats["nonfinite_values"],
                "t_mono_origin": self._t_mono_origin,
                "write_error_samples": stats["write_error_samples"],
            }
        )
        built = finalize_run_dir(
            self.run_dir,
            meta,
            rows_written=self._rows,
            events_written=self._events,
            write_errors=self._errors.count,
            record=record,
        )
        self._final_meta = built
        return built


# =============================================================================================
# CLI: python -m tau2.domains.calc.runlog verify <calc_dir>
# =============================================================================================


def _main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m tau2.domains.calc.runlog")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser(
        "verify", help="check MANIFEST.sha256 and the run_meta.json marker"
    )
    v.add_argument("calc_dir", type=Path)
    args = ap.parse_args(argv)
    problems = verify_run_dir(args.calc_dir)
    for p in problems:
        print(p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(_main())
