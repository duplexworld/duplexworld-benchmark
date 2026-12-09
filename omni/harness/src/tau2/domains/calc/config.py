# strict calc config schema, loader, dotted overrides and config_used dump (harness C-24)
"""The calc runtime config of a desktop-VM world (harness C-24).

The ``version`` and ``calc`` sections of the world's ``config/world.yaml`` (merged with the scenario's
``config/scenarios/<id>.yaml`` values) are the source of every default: no model field here has a default, so a
key missing from the file is an error, and an unknown key at any level is an error too (``extra="forbid"``,
frozen, at every level). Loading (``load_calc_config``):

1. the call (``tau2.desktop.DesktopCall``: world, scenario, settings), the active one by default;
2. ``${NAME}`` and ``${NAME:-default}`` in string values expanded from ``os.environ`` (the calc entry
 points load ``.env.calcworld`` through ``tau2.domains.calc.envfile``, C-36; this module never opens it);
3. ``--calc-set a.b=v`` overrides by exact dotted path under ``calc:`` (no search, no aliases, R9 C34);
 the value is parsed as a YAML scalar or flow collection, and the path must already exist;
4. pydantic validation, then the cross-field checks of C-24 that need only the config, then the
 plot hold-cap check (``holds.max_hold_cap_s >= max(plot max_hold_s)``);
5. the env file's "must equal" rules (C-36): ``$USER_LLM_MODEL`` and ``$ELEVENLABS_MODEL_ID``, when set,
 equal ``user.llm`` and ``user.tts.model``.

Checks that need the CLI (``--tick-duration``, ``--max-steps-seconds``, ``--timeout``, ``--user-llm``) are in
``check_cli_consistency``; checks that apply only to a billed live run (prices and the budget cap) are in
``check_billed_run``.

The call's settings (``video``, the perception tools, ``screen_text``, ``sham``) take the place of the old arms;
``CalcConfig.call`` is the call. Relative paths resolve against the world's folder (``CalcConfig.resolve_path``).
"""

import copy
import hashlib
import json
import math
import os
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, Optional, Union, get_args

import yaml
from loguru import logger
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    model_validator,
)

from tau2.domains.calc.errors import CalcConfigError
from tau2.orchestrator.calc_types import UserArmFlags

if TYPE_CHECKING:
    from tau2.desktop.call import DesktopCall

__all__ = [
    "COHORTS",
    "CONFIG_VERSION",
    "Cohort",
    "CalcConfig",
    "CalcSection",
    "load_calc_config",
    "reload_calc_config",
    "parse_override",
    "apply_overrides",
    "expand_env",
    "required_wall_timeout_s",
    "check_cli_consistency",
    "check_billed_run",
    "check_plot_hold_cap",
    "dump_config_used",
    "sham_flags",
    "ENV_VAR_NAMES",
    "env_names_set",
    "check_env_consistency",
    "config_leaf_paths",
    "model_leaf_paths",
]

CONFIG_VERSION = "calc-config-3"

Cohort = Literal["diagnostic", "pilot", "scored"]
COHORTS: tuple[str, ...] = get_args(Cohort)

# C-36 and config/env.calcworld.example: every environment variable the calc stack reads.
# deployment.json records which of them were set, never their values.
ENV_VAR_NAMES: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "AZURE_API_KEY",
    "AZURE_API_BASE",
    "AZURE_API_VERSION",
    "CALC_LUNA_AZURE_DEPLOYMENT",
    "ELEVENLABS_API_KEY",
    "CALC_OSWORLD_ROOT",
    "OSWORLD_ROOT",
    "CALC_OSWORLD_PYTHON",
    "CALC_VM_PROVIDER",
    "CALC_VM_URLS",
    "CLIENT_PASSWORD",
    "HF_TOKEN",
    "CALCWORLD_CACHE",
    "USER_LLM_MODEL",
    "ELEVENLABS_MODEL_ID",
    "TAU2_VOICE_ID_MATT_DELANEY",
)

PosFloat = Annotated[float, Field(gt=0, allow_inf_nan=False)]
NonNegFloat = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
PosInt = Annotated[int, Field(gt=0)]
NonNegInt = Annotated[int, Field(ge=0)]
JpegQuality = Annotated[int, Field(ge=1, le=100)]
IntPair = tuple[int, int]


class _Strict(BaseModel):
    """Every config level: unknown keys are an error, values are immutable (C-24)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ------------------------------------------------------------------ run (C-19, C-23, C-25)
class RunCfg(_Strict):
    cohort: Cohort
    horizon_s: PosFloat
    tick_s: PosFloat
    max_ticks_margin: NonNegInt
    wall_timeout_s: PosFloat
    # the call ends (scored, as at the horizon) once the agent has made this many tool calls
    max_agent_tool_calls: Optional[Annotated[int, Field(ge=1)]]
    clock: Literal["wall", "manual"]
    # tau2 user-before-agent order (FDO:307-309); a constant
    participant_lag_ticks: Literal[1]


# ------------------------------------------------------------------ pacing (C-4, R-15)
class PacingCfg(_Strict):
    mode: Literal["anchored", "floor"]
    max_catchup_frac: Fraction
    reanchor_ms: PosFloat
    receive_margin_ms: NonNegFloat


# ------------------------------------------------------------------ audio (C-28)
class AudioCfg(_Strict):
    wire_format: Literal["pcm16_16k"]
    bytes_per_tick: PosInt
    save_user_16k: bool
    save_agent_played_24k: bool
    audio_index: bool


# ------------------------------------------------------------------ vm (C-7, C-8, C-14)
class VMTimeoutsCfg(_Strict):
    screenshot_s: PosFloat
    cursor_s: PosFloat
    calc_op_s: PosFloat
    run_python_server_kill_s: PosFloat
    read_op_s: PosFloat
    execute_s: PosFloat
    execute_server_kill_s: PosFloat
    file_s: PosFloat
    setup_s: PosFloat


class VMLockWaitCfg(_Strict):
    lane: PosFloat
    reader: PosFloat
    after_failure: PosFloat


class VMPointerCfg(_Strict):
    backend: Literal["pyautogui", "xdotool"]
    park_xy: IntPair


class VMCalcOpsCfg(_Strict):
    vm_path: str
    version: str
    target: str
    port: Annotated[int, Field(gt=0, lt=65536)]
    python: str


class VMCfg(_Strict):
    provider: Literal["docker", "urls", "fake"]
    urls: str
    notes_path: str
    reset_timeout_s: PosFloat
    input_retries: NonNegInt
    read_retries: NonNegInt
    read_retry_backoff_s: NonNegFloat
    window_match: str
    expect_screen_wh: IntPair
    expect_lo_version: Optional[str]
    timeouts: VMTimeoutsCfg
    lock_wait_s: VMLockWaitCfg
    pointer: VMPointerCfg
    calc_ops: VMCalcOpsCfg

    @property
    def url_list(self) -> tuple[str, ...]:
        """``urls`` split on commas, blanks dropped (provider ``urls``)."""
        return tuple(u.strip() for u in self.urls.split(",") if u.strip())


# ------------------------------------------------------------------ osworld shim (C-36)
class OSWorldCfg(_Strict):
    root: Optional[str]
    python: Optional[str]
    shim_script: str
    commit: str
    provider_name: str
    os_type: str
    action_space: str
    require_a11y_tree: bool
    headless: bool
    path_to_vm: Optional[str]
    reset_timeout_s: PosFloat
    evaluate_timeout_s: PosFloat
    reset_marker_check: bool


# ------------------------------------------------------------------ lane and holds (C-7)
class LaneCfg(_Strict):
    policy: Literal["user_priority"]
    max_queue: PosInt
    callback_slow_ms: PosFloat
    server_cancel_report_window_s: PosFloat


class HoldsCfg(_Strict):
    max_hold_cap_s: PosFloat


# ------------------------------------------------------------------ screen (C-12)
class KeyframesCfg(_Strict):
    on_send: bool
    on_action_complete: bool
    max: PosInt


class ScreenCfg(_Strict):
    capture_fps: PosFloat
    ring_s: PosFloat
    native_jpeg_q: JpegQuality
    thumb_wh: IntPair
    cursor_poll: bool
    capture_now_timeout_s: PosFloat
    keyframes: KeyframesCfg


# ------------------------------------------------------------------ user feed (C-14)
class UserFeedMaskCfg(_Strict):
    source: Literal["vm_notes", "fixed"]
    backend: Literal["gdbus", "infobar"]
    pad_px: NonNegInt
    include_residual: bool
    constant_from_t0: bool
    fill: Literal["sampled_mean"]


class UserFeedCfg(_Strict):
    period_s: PosFloat
    long_side: PosInt
    jpeg_q: JpegQuality
    mask: UserFeedMaskCfg
    # the agent chunk counts as speech for the user only at this PCM16 peak or above; null: any played audio counts
    agent_speech_peak: Optional[Annotated[int, Field(ge=0, le=32767)]]


# ------------------------------------------------------------------ probe (C-16)
class ProbeCfg(_Strict):
    period_s: PosFloat
    max_duty: Fraction
    mark_in_flight: bool
    post_action_from_state_after: bool


# ------------------------------------------------------------------ apparatus (C-18)
class NotifyCfg(_Strict):
    backend: Literal["gdbus", "infobar"]
    script_vm_path: str
    bus: str
    display: str
    urgency: Literal[0, 1, 2]
    expire_ms: int
    persist_s_source: Literal["seeds.json"]
    close_on_quiesce: bool
    argv_must_equal_sidecar: bool


class RegionsCfg(_Strict):
    aim_x: Fraction
    aim_y: Fraction
    reresolve_on: tuple[
        Literal["scroll", "add_sheet", "show_sheet", "rename_sheet", "infobar_prime"],
        ...,
    ]


class ApparatusCfg(_Strict):
    notify: NotifyCfg
    regions: RegionsCfg


# ------------------------------------------------------------------ outcome (C-20, C-21)
class OutcomeCfg(_Strict):
    run_postconfig: bool
    # the harness saves the file itself (postconfig) only when the agent completed fewer saves than this;
    # null always saves, as OSWorld does (the user asks for a save after each of three stages)
    harness_save_below_agent_saves: Optional[PosInt]
    inline_b64: bool
    drain_timeout_s: PosFloat
    perception_close_timeout_s: PosFloat
    user_stop_timeout_s: PosFloat
    postconfig_budget_s: PosFloat
    eval_margin_s: PosFloat


# ------------------------------------------------------------------ validity (C-27, P1)
class ValidityCfg(_Strict):
    max_audio_debt_ms: PosFloat
    max_loop_lag_p95_ms: PosFloat
    max_capture_gap_s: PosFloat
    max_total_capture_gap_s: PosFloat
    max_lane_exec_p95_ms: PosFloat
    flag_vm_heal: bool


# ------------------------------------------------------------------ infra gate (C-27)
class NotifyCheckCfg(_Strict):
    enabled: bool
    visible_wait_extra_ms: NonNegFloat
    settle_s: NonNegFloat
    diff_threshold: NonNegInt
    require_inside_mask: bool


class RttCfg(_Strict):
    pings: PosInt
    spacing_ms: NonNegFloat
    ping_timeout_ms: PosFloat
    threshold_ms: PosFloat
    max_reconnects: NonNegInt
    in_episode_period_s: PosFloat


class InfraGateCfg(_Strict):
    enabled: bool
    budget_s: PosFloat
    samples: PosInt
    screenshot_p95_ms: PosFloat
    calc_op_ping_p95_ms: PosFloat
    execute_noop_p95_ms: PosFloat
    cursor_p95_ms: PosFloat
    gemini_setup_ms: PosFloat
    luna_ping_ms: PosFloat
    tts_first_audio_ms: PosFloat
    require_cursor_in_frame: bool
    geometry_tolerance_px: NonNegInt
    notify_check: NotifyCheckCfg
    rtt: RttCfg


# ------------------------------------------------------------------ budget and prices (C-27; ARMS 7.1)
class BudgetCfg(_Strict):
    # no per-call money cap (null in world.yaml); the only per-call cap is the 10 minute
    # run.horizon_s. A number still halts a call at that spend (kept for probes and old records).
    cap_usd_per_episode: Optional[PosFloat]  # null in world.yaml: no per-call money cap
    ledger_path: str
    ledger_cap_usd: PosFloat
    projection_ref_s: PosFloat
    projection_usd: dict[str, NonNegFloat]  # by settings label (``default`` for any other label)
    user_side_bound_usd: NonNegFloat
    reservation_capped: bool  # true: reserve at most cap_usd_per_episode when one is set (a call halted at the cap spends no more)
    ledger_cap_runs: Optional[int] = None  # cap on billed runs (granted episodes) across the shared ledger; None: no run cap

    def projection_for(self, label: str) -> float:
        """The per-episode projection of a settings label (``default`` when the label has none)."""
        if label in self.projection_usd:
            return float(self.projection_usd[label])
        if "default" in self.projection_usd:
            return float(self.projection_usd["default"])
        raise CalcConfigError(
            f"budget.projection_usd has no entry for the settings {label!r} (and no default); "
            f"it has {sorted(self.projection_usd)}"
        )


class GeminiLivePricesCfg(_Strict):
    audio_in_per_mtok: Optional[NonNegFloat]
    image_video_in_per_mtok: Optional[NonNegFloat]
    text_in_per_mtok: Optional[NonNegFloat]
    audio_out_per_mtok: Optional[NonNegFloat]
    # recorded; the gate still charges text and thinking output at audio_out, the upper bound
    text_out_per_mtok: Optional[NonNegFloat]
    source: str


class LunaPricesCfg(_Strict):
    in_per_mtok: Optional[NonNegFloat]
    out_per_mtok: Optional[NonNegFloat]
    per_call_bound_usd: Optional[NonNegFloat]


class TTSPricesCfg(_Strict):
    per_kchar_usd: Optional[NonNegFloat]
    per_episode_bound_usd: Optional[NonNegFloat]


class PricesCfg(_Strict):
    gemini_live: GeminiLivePricesCfg
    luna: LunaPricesCfg
    tts: TTSPricesCfg


# ------------------------------------------------------------------ logging (C-6, C-26)
class LoggingCfg(_Strict):
    save_frames: Literal["agent_sent", "all", "none"]
    save_user_frames: bool
    save_keyframes: bool
    max_write_errors: PosInt


# ------------------------------------------------------------------ plot and seeds (C-17, C-23)
class PlotCfg(_Strict):
    time_scale: PosFloat


# ------------------------------------------------------------------ user (USER_SIM Section 14; inlined)
class UserLlmArgsCfg(_Strict):
    temperature: NonNegFloat
    reasoning_effort: str
    max_completion_tokens: PosInt
    timeout: PosFloat
    num_retries: NonNegInt


class UserTimingCfg(_Strict):
    release_after_agent_silence_s: NonNegFloat
    speculative_start_s: NonNegFloat
    turn_end_silence_s: NonNegFloat
    max_plan_staleness_words: NonNegInt
    plan_hold_s: NonNegFloat
    plan_max_age_s: PosFloat
    # silence policy: silence_checkin_s removed; no world sets its own check-in timer
    # (tau2.user.silence decides), and a config that still names it is refused (strict schema)
    perception_gap_s: NonNegFloat


class UserProbesCfg(_Strict):
    turn_end_max_wait_s: PosFloat
    hold_min_after_issue_s: NonNegFloat
    hold_after_line_end_s: NonNegFloat
    hold_max_s: PosFloat


class UserLatencyRuleCfg(_Strict):
    first_audio_p95_max_s: PosFloat
    scope: Literal["M14"]


class UserScreenCfg(_Strict):
    user_period_s: PosFloat
    user_long_side: PosInt
    jpeg_quality: JpegQuality
    frames_per_call: PosInt
    detail: Literal["high", "low", "auto"]


class UserGuardCfg(_Strict):
    max_regenerations: NonNegInt
    feedback_policy: Literal["scripted"]


class UserStopGateCfg(_Strict):
    require_claim_after: str
    horizon_open_s: PosFloat


class FishLocalTTSCfg(_Strict):
    """Fish Audio Drama 3 on the local SGLang-Omni server (fish_drama3/serve.sh), not billed; the world file gives
 every value, as for every other level."""

    base_url: str  # http://127.0.0.1:8870; preflight and the user build check GET {base_url}/health
    voice: str  # a reference in voices_dir: <voice>.wav and <voice>.txt
    voices_dir: str
    stream: bool  # read the PCM stream so first_audio_ms is the real first audio; the line is returned whole
    timeout_s: PosFloat
    temperature: Optional[NonNegFloat]  # null: Drama 3's default 1.0
    top_p: Optional[PosFloat]  # null: 0.9
    top_k: Optional[PosInt]  # null: 30


class UserTTSCfg(_Strict):
    provider: Literal["elevenlabs", "fish_local"]
    model: str
    output: Literal["pcm_16000"]
    timestamps: bool
    streaming: bool
    # the one optional block of the schema: a world that never uses the local Fish server leaves it out
    fish_local: Optional[FishLocalTTSCfg] = None


class UserCfg(_Strict):
    llm: str
    llm_args: UserLlmArgsCfg
    realtime_generation: bool
    # voice policy: the user's voice comes from tau2.user.voices; a world names no voice.
    # user_persona (was persona_voice, now an unknown key, so an old config fails to load) is a persona name
    # (jessica, sarah or roger) or null for the default (jessica)
    user_persona: Optional[str]
    speech_complexity: str
    telephony_enabled: bool
    interrupt_tendency: str
    use_llm_backchannel: bool
    backchannel: Literal["off", "bc_on"]  # USER_SIM 5.3: headline off; condition bc_on
    # USER_SIM 5.3: headline off; condition filler_on
    fillers: Literal["off", "filler_on"]
    timing: UserTimingCfg
    probes: UserProbesCfg
    latency_rule: UserLatencyRuleCfg
    screen: UserScreenCfg
    guard: UserGuardCfg
    stop_gate: UserStopGateCfg
    tts: UserTTSCfg


# ------------------------------------------------------------------ agent (ADAPTER Sections 4, 12; inlined)
class AgentCfg(_Strict):
    """The agent's probe-gated choices. Its tools, frames and perception come from the call's settings."""

    decisions_path: str
    ack_policy: Literal["interim_ack", "plain"]
    delivery_path: Literal["V", "F"]
    allow_path_v: bool  # path V is refused unless this is true (its images reached the model after it answered)
    path_f_variant: Literal["plain", "ref"]
    perception_behavior: Literal["BLOCKING", "NON_BLOCKING"]
    perception_scheduling: Optional[Literal["INTERRUPT", "WHEN_IDLE"]]
    perception_slot_policy: Literal["next_free_slot", "immediate"]
    perception_image_long_side: PosInt
    look_long_side: PosInt
    zoom_max_native_long_side: PosInt
    heartbeat_s: PosFloat
    a11y_push_policy: Literal["on_change", "per_user_turn"]  # names of tau2.domains.calc.a11y.PUSH_POLICIES
    tool_error_detail: bool  # true: failed tool replies carry the tool's own error text and a mapped reason
    repeat_guard: Literal["off", "heard_note"]  # X4: heard_note adds what the user already heard to tool replies


# ------------------------------------------------------------------ live session (ADAPTER Sections 2, 3; inlined)
class LiveCfg(_Strict):
    transport: Literal["wire"]
    endpoint: str
    model: str
    api_key_env: str
    reasoning_effort: Optional[str]
    input_sample_rate: Literal[16000]
    output_sample_rate: Literal[24000]
    chunk_ms: PosInt
    open_timeout_s: PosFloat
    setup_timeout_s: PosFloat
    ping_interval_s: PosFloat
    ping_timeout_s: PosFloat
    close_timeout_s: PosFloat


def required_wall_timeout_s(calc: "CalcSection") -> float:
    """C-19 sum the wall timeout and ``--timeout`` must cover (1190 s with the shipped values)."""
    return (
        calc.vm.reset_timeout_s
        + calc.infra_gate.budget_s
        + calc.run.horizon_s
        + calc.outcome.drain_timeout_s
        + calc.outcome.postconfig_budget_s
        + calc.outcome.eval_margin_s
    )


class CalcSection(_Strict):
    """Everything under ``calc:`` (C-24)."""

    run: RunCfg
    pacing: PacingCfg
    audio: AudioCfg
    vm: VMCfg
    osworld: OSWorldCfg
    lane: LaneCfg
    holds: HoldsCfg
    screen: ScreenCfg
    user_feed: UserFeedCfg
    probe: ProbeCfg
    apparatus: ApparatusCfg
    outcome: OutcomeCfg
    validity: ValidityCfg
    infra_gate: InfraGateCfg
    budget: BudgetCfg
    prices: PricesCfg
    logging: LoggingCfg
    plot: PlotCfg
    user: UserCfg
    agent: AgentCfg
    live: LiveCfg

    @model_validator(mode="after")
    def _cross_field_checks(self) -> "CalcSection":
        problems = list(_cross_field_problems(self))
        if problems:
            raise ValueError("cross-field checks failed: " + "; ".join(problems))
        return self


def _cross_field_problems(c: CalcSection) -> Iterator[str]:
    """C-24 cross-field checks that need only the config, plus the file's own "must" comments."""
    if c.vm.input_retries != 0:
        yield "vm.input_retries must be 0: inputs are never retried (I-4)"
    if c.vm.provider == "urls" and not c.vm.url_list:
        yield "vm.provider urls needs at least one base URL in vm.urls ($CALC_VM_URLS, C-36)"
    if c.run.clock == "manual" and c.vm.provider != "fake":
        yield "run.clock manual requires the all-fake stack (vm.provider fake, C-3)"
    if c.plot.time_scale != 1.0 and c.run.clock != "manual":
        yield "plot.time_scale != 1 only with run.clock manual "
    if not c.vm.timeouts.calc_op_s > c.vm.timeouts.run_python_server_kill_s:
        yield "vm.timeouts.calc_op_s must exceed vm.timeouts.run_python_server_kill_s "
    if not c.vm.timeouts.execute_server_kill_s < c.vm.timeouts.execute_s:
        yield "vm.timeouts.execute_server_kill_s must be below vm.timeouts.execute_s (C-8)"
    need = required_wall_timeout_s(c)
    if c.run.wall_timeout_s < need:
        yield f"run.wall_timeout_s {c.run.wall_timeout_s} is below the C-19 sum {need}"
    if c.osworld.reset_timeout_s != c.vm.reset_timeout_s:
        yield "osworld.reset_timeout_s must equal vm.reset_timeout_s (C-36)"
    if c.user_feed.mask.backend != c.apparatus.notify.backend:
        yield "user_feed.mask.backend must equal apparatus.notify.backend (C-14)"
    if not c.user_feed.mask.constant_from_t0:
        yield "user_feed.mask.constant_from_t0 must stay true (USER_SIM 6.3)"
    if not c.probe.post_action_from_state_after:
        yield "probe.post_action_from_state_after must stay true "
    if c.user.probes.hold_max_s > c.holds.max_hold_cap_s:
        yield "user.probes.hold_max_s must be <= holds.max_hold_cap_s (C-7)"
    # a chosen model, never upstream's default (RV7 A-4); eleven_v4 added on the project's choice,
    # eleven_v3 (Tau Voice's default) is allowed when chosen explicitly; it is never picked up by default
    if c.user.tts.provider == "elevenlabs":
        if c.user.tts.model not in ("eleven_flash_v2_5", "eleven_v4", "eleven_v4_turbo", "eleven_v3"):
            yield "user.tts.model must be eleven_flash_v2_5, eleven_v4, eleven_v4_turbo or eleven_v3 (RV7 A-4)"
    else:  # fish_local: Fish Audio Drama 3 on the local server
        if c.user.tts.model not in ("fish-drama-3", "fish-drama-3-int4"):
            yield "user.tts.model must be fish-drama-3 or fish-drama-3-int4 when user.tts.provider is fish_local"
        if c.user.tts.fish_local is None:
            yield "user.tts.fish_local (base_url, voice, ...) is required when user.tts.provider is fish_local"
    bytes_per_tick = 2 * c.live.input_sample_rate * c.run.tick_s  # 16-bit mono PCM
    if not math.isclose(c.audio.bytes_per_tick, bytes_per_tick, abs_tol=1e-6):
        yield f"audio.bytes_per_tick {c.audio.bytes_per_tick} != 2 * input_sample_rate * tick_s = {bytes_per_tick:g} (C-28)"


class CalcConfig(_Strict):
    """``version`` plus ``calc`` of a world's config (C-24). Build it with ``load_calc_config``."""

    version: Literal["calc-config-3"]
    calc: CalcSection

    _source_path: Optional[Path] = PrivateAttr(default=None)
    _overrides: tuple[str, ...] = PrivateAttr(default=())
    _env_names_read: tuple[str, ...] = PrivateAttr(default=())
    _call: Any = PrivateAttr(default=None)

    @property
    def source_path(self) -> Optional[Path]:
        """The world.yaml this config was loaded from (None when built from a dict)."""
        return self._source_path

    @property
    def call(self) -> "DesktopCall":
        """The call (world, scenario, settings) this config belongs to: its own, else the active one."""
        if self._call is not None:
            return self._call
        from tau2.desktop.call import active_call

        return active_call()

    @property
    def overrides(self) -> tuple[str, ...]:
        """The ``--calc-set`` items applied, in order."""
        return self._overrides

    @property
    def env_names_read(self) -> tuple[str, ...]:
        """Names (never values) of the environment variables ``${...}`` expansion read (deployment.json)."""
        return self._env_names_read

    @property
    def root_path(self) -> Path:
        """The world's folder: every relative path of the config resolves against it."""
        return self.call.root

    def resolve_path(self, value: Union[str, os.PathLike[str]]) -> Path:
        """Resolve a path value of this config: ``~`` expanded, relative paths against ``root_path``."""
        p = Path(os.path.expanduser(os.fspath(value)))
        return p if p.is_absolute() else (self.root_path / p)

    def config_used(self) -> dict[str, Any]:
        """The effective config as a JSON-ready dict (``config_used.json``); a record reloads its config with
 ``reload_calc_config(config_provenance)``."""
        return self.model_dump(mode="json")

    def osworld_root(self, env: Optional[Mapping[str, str]] = None) -> Path:
        """``osworld.root``, or null: ``$CALC_OSWORLD_ROOT``, else ``$OSWORLD_ROOT`` (C-36).

 Raises:
 CalcConfigError: when the key is null and neither variable is set.
 """
        env = os.environ if env is None else env
        value = (
            self.calc.osworld.root
            or env.get("CALC_OSWORLD_ROOT")
            or env.get("OSWORLD_ROOT")
        )
        if not value:
            raise CalcConfigError(
                "osworld.root is null and neither CALC_OSWORLD_ROOT nor OSWORLD_ROOT is set (C-36)"
            )
        return self.resolve_path(value)

    def osworld_python(self, env: Optional[Mapping[str, str]] = None) -> Path:
        """``osworld.python``, or null: ``$CALC_OSWORLD_PYTHON``, else ``<osworld root>/.venv/bin/python`` (C-36)."""
        env = os.environ if env is None else env
        value = self.calc.osworld.python or env.get("CALC_OSWORLD_PYTHON")
        if value:
            return self.resolve_path(value)
        return self.osworld_root(env) / ".venv" / "bin" / "python"

    def provenance(self) -> dict[str, Any]:
        """Where the config came from, for ``deployment.json`` (paths, overrides, env names, never values);
 ``reload_calc_config`` rebuilds the config from it."""
        return {
            "source_path": str(self._source_path)
            if self._source_path is not None
            else None,
            "root_path": str(self.root_path),
            "overrides": list(self._overrides),
            "env_names_read": list(self._env_names_read),
            "call": self.call.provenance(),
        }


# ------------------------------------------------------------------ env expansion
_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(
    raw: Any,
    env: Optional[Mapping[str, str]] = None,
    *,
    _names: Optional[set[str]] = None,
) -> tuple[Any, tuple[str, ...]]:
    """Expand ``${NAME}`` and ``${NAME:-default}`` in every string of ``raw`` (C-24, C-36).

 ``${NAME:-default}`` uses the default when NAME is unset or empty (shell semantics); a bare
 ``${NAME}`` with NAME unset is an error. Returns the expanded copy and the sorted names read.
 """
    env = os.environ if env is None else env
    names: set[str] = set() if _names is None else _names

    def sub(match: "re.Match[str]") -> str:
        name, default = match.group(1), match.group(2)
        names.add(name)
        value = env.get(name)
        if default is not None:
            return value if value else default
        if value is None:
            raise CalcConfigError(
                f"environment variable {name} is not set (config value {match.group(0)!r})"
            )
        return value

    def walk(node: Any) -> Any:
        if isinstance(node, str):
            return _ENV_PATTERN.sub(sub, node)
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    expanded = walk(raw)
    return expanded, tuple(sorted(names))


# ------------------------------------------------------------------ dotted overrides
_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


def parse_override(item: str) -> tuple[str, Any]:
    """Parse one ``--calc-set KEY=VALUE`` (C-24).

 KEY is a dotted path under ``calc:`` (``run.cohort``), VALUE a YAML scalar or flow collection
 (``A``, ``2.0``, ``true``, ``null``, ``[scroll, add_sheet]``); an empty VALUE is the empty string.
 """
    if not isinstance(item, str) or "=" not in item:
        raise CalcConfigError(f"--calc-set needs KEY=VALUE, got {item!r}")
    key, text = item.split("=", 1)
    key = key.strip()
    if not _KEY_PATTERN.match(key):
        raise CalcConfigError(
            f"--calc-set key {key!r} is not a dotted path of identifiers"
        )
    if text == "":
        return key, ""
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise CalcConfigError(
            f"--calc-set {key}: value {text!r} is not valid YAML: {e}"
        ) from None
    if isinstance(value, dict):
        raise CalcConfigError(
            f"--calc-set {key}: set leaves one at a time, not a mapping"
        )
    return key, value


def apply_overrides(raw: dict[str, Any], overrides: Iterable[str]) -> dict[str, Any]:
    """Apply ``--calc-set`` items to a loaded document by exact dotted path under ``calc:``.

 The path must exist in the document and end at a leaf: no search, no aliases, no new keys
 (R9 C34). Returns a new document; ``raw`` is not modified.
 """
    doc = copy.deepcopy(raw)
    calc = doc.get("calc")
    if not isinstance(calc, dict):
        raise CalcConfigError("config has no calc: mapping to override")
    for item in overrides:
        key, value = parse_override(item)
        parts = key.split(".")
        node: Any = calc
        for i, part in enumerate(parts):
            if not isinstance(node, dict) or part not in node:
                where = ".".join(parts[: i + 1])
                raise CalcConfigError(
                    f"--calc-set {key}: unknown key {where!r} (calc config keys are exact)"
                )
            if i == len(parts) - 1:
                if isinstance(node[part], dict):
                    raise CalcConfigError(
                        f"--calc-set {key}: {key!r} is a section, set one of its leaves"
                    )
                node[part] = value
            else:
                node = node[part]
    return doc


# ------------------------------------------------------------------ loading
def _format_validation_error(err: ValidationError) -> str:
    lines = []
    for e in err.errors():
        loc = ".".join(str(p) for p in e.get("loc", ()))
        lines.append(f"{loc or '<root>'}: {e.get('msg')}")
    return "; ".join(lines)


def _validate(doc: Any) -> CalcConfig:
    if not isinstance(doc, dict):
        raise CalcConfigError(
            f"calc config must be a mapping, got {type(doc).__name__}"
        )
    try:
        return CalcConfig.model_validate(doc)
    except ValidationError as e:
        raise CalcConfigError(
            "invalid calc config: " + _format_validation_error(e)
        ) from None


def _collect(node: Any, key: str) -> Iterator[Any]:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from _collect(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from _collect(v, key)


def check_plot_hold_cap(cfg: CalcConfig) -> float:
    """C-7 config check: ``holds.max_hold_cap_s`` >= every ``max_hold_s`` in the call's plot. Returns the plot max."""
    text, plot_path = cfg.call.user_file("plot.yaml")
    plot = yaml.safe_load(text)
    values = [
        v
        for v in _collect(plot, "max_hold_s")
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    if not values:
        return 0.0
    plot_max = float(max(values))
    if cfg.calc.holds.max_hold_cap_s < plot_max:
        raise CalcConfigError(
            f"holds.max_hold_cap_s {cfg.calc.holds.max_hold_cap_s} is below the plot's max_hold_s {plot_max} "
            f"({plot_path}, C-7)"
        )
    return plot_max


CallSource = Union["DesktopCall", str, os.PathLike, None]


def _call_of(source: CallSource) -> "DesktopCall":
    from tau2.desktop.call import DesktopCall, active_call, open_call

    if source is None:
        return active_call()
    if isinstance(source, DesktopCall):
        return source
    p = Path(source)
    if p.name == "world.yaml":
        p = p.parent.parent
    return open_call(p)


def load_calc_config(
    source: CallSource = None,
    overrides: Sequence[str] = (),
    *,
    env: Optional[Mapping[str, str]] = None,
) -> CalcConfig:
    """Load, expand, override and validate the calc config of a call (C-24).

 Args:
 source: the call (``tau2.desktop.DesktopCall``), a world folder or its ``config/world.yaml`` (no scenario,
 the world's default settings), or None for the active call.
 overrides: ``--calc-set`` items in CLI order.
 env: the environment for ``${...}`` expansion; None uses ``os.environ``.

 Raises:
 CalcConfigError: on any unknown key, bad value, failed check or unreadable file.
 """
    from tau2.worlds import WorldError

    try:
        call = _call_of(source)
        raw = {"version": call.world.section("version"), "calc": call.section("calc")}
    except WorldError as e:
        raise CalcConfigError(f"calc config: {e}") from None
    source_path = call.path("config", "world.yaml")
    if not isinstance(raw["calc"], dict):
        raise CalcConfigError(f"calc config {source_path} has no calc: mapping")
    expanded, names = expand_env(raw, env)
    overrides = tuple(overrides)
    doc = apply_overrides(expanded, overrides)
    cfg = _validate(doc)
    cfg._source_path = source_path.resolve()
    cfg._overrides = overrides
    cfg._env_names_read = names
    cfg._call = call
    try:
        check_plot_hold_cap(cfg)
    except WorldError as e:
        raise CalcConfigError(f"calc config: {e}") from None
    check_env_consistency(cfg, env)
    logger.debug(f"calc config of {call.name} ({call.scenario}, {call.label}) loaded with {len(overrides)} override(s)")
    return cfg


def reload_calc_config(provenance: Mapping[str, Any]) -> CalcConfig:
    """The config a record's ``config_provenance`` describes (the evaluator re-grades with it)."""
    from tau2.desktop.call import call_from_provenance

    call_prov = provenance.get("call")
    source = call_from_provenance(call_prov) if call_prov else provenance.get("source_path")
    return load_calc_config(source, tuple(provenance.get("overrides") or ()))


def dump_config_used(
    cfg: CalcConfig, path: Optional[Union[str, os.PathLike[str]]] = None
) -> tuple[bytes, str]:
    """Serialise ``config_used.json`` deterministically; write it when ``path`` is given.

 Returns ``(bytes, sha256_hex)``; the sha goes into ``run_meta.json`` as ``config_sha256`` (C-24, C-26).
 """
    data = (
        json.dumps(cfg.config_used(), indent=1, sort_keys=True, ensure_ascii=True)
        + "\n"
    ).encode()
    if path is not None:
        Path(path).write_bytes(data)
    return data, hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ checks needing the CLI or a billed run
def check_cli_consistency(
    cfg: CalcConfig,
    *,
    tick_duration_s: Optional[float] = None,
    max_steps_seconds: Optional[float] = None,
    timeout_s: Optional[float] = None,
    user_llm: Optional[str] = None,
) -> None:
    """C-24 cross-field checks against tau2 CLI values; any argument left None is not checked.

 - ``run.tick_s`` equals ``--tick-duration``;
 - ``run.horizon_s <= --max-steps-seconds``;
 - ``--timeout`` covers the C-19 sum (``run.wall_timeout_s`` is checked at load);
 - ``user.llm`` equals ``--user-llm`` (RV7 A-3).

 Raises:
 CalcConfigError: listing every disagreement.
 """
    c = cfg.calc
    problems: list[str] = []
    if tick_duration_s is not None and not math.isclose(tick_duration_s, c.run.tick_s):
        problems.append(
            f"--tick-duration {tick_duration_s} != run.tick_s {c.run.tick_s}"
        )
    if max_steps_seconds is not None and c.run.horizon_s > max_steps_seconds:
        problems.append(
            f"--max-steps-seconds {max_steps_seconds} is below run.horizon_s {c.run.horizon_s}"
        )
    if timeout_s is not None:
        need = required_wall_timeout_s(c)
        if timeout_s < need:
            problems.append(f"--timeout {timeout_s} is below the C-19 sum {need}")
    if user_llm is not None and user_llm != c.user.llm:
        problems.append(f"--user-llm {user_llm!r} != user.llm {c.user.llm!r}")
    if problems:
        raise CalcConfigError(
            "calc config disagrees with the CLI: " + "; ".join(problems)
        )


def check_billed_run(cfg: CalcConfig) -> None:
    """Prices and caps a billed live run needs (C-24, C-27; SPEC Section 7 item 1).

 Every cohort: ``budget.cap_usd_per_episode`` and all four ``prices.gemini_live`` per-token prices.
 Cohorts ``pilot`` and ``scored`` also: a Luna price (both per-token prices, or ``per_call_bound_usd``)
 and a TTS price (``per_kchar_usd`` or ``per_episode_bound_usd``).

 Raises:
 CalcConfigError: naming every missing price (the run must not start).
 """
    c = cfg.calc
    missing: list[str] = []
    if c.budget.cap_usd_per_episode is not None and not c.budget.cap_usd_per_episode > 0:
        missing.append("budget.cap_usd_per_episode")  # None is allowed: no per-call money cap
    g = c.prices.gemini_live
    for name in (
        "audio_in_per_mtok",
        "image_video_in_per_mtok",
        "text_in_per_mtok",
        "audio_out_per_mtok",
    ):
        if getattr(g, name) is None:
            missing.append(f"prices.gemini_live.{name}")
    if c.run.cohort in ("pilot", "scored"):
        luna = c.prices.luna
        if luna.per_call_bound_usd is None and (
            luna.in_per_mtok is None or luna.out_per_mtok is None
        ):
            missing.append(
                "prices.luna (in_per_mtok and out_per_mtok, or per_call_bound_usd)"
            )
        tts = c.prices.tts
        if tts.per_kchar_usd is None and tts.per_episode_bound_usd is None:
            missing.append("prices.tts (per_kchar_usd or per_episode_bound_usd)")
    if missing:
        raise CalcConfigError(
            f"billed run refused for cohort {c.run.cohort!r}: set " + ", ".join(missing)
        )


# ------------------------------------------------------------------ environment (C-36)
def env_names_set(env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    """Which ``ENV_VAR_NAMES`` are set to a non-empty value, for ``deployment.json`` (names only, C-36)."""
    env = os.environ if env is None else env
    return tuple(name for name in ENV_VAR_NAMES if env.get(name))


def check_env_consistency(
    cfg: CalcConfig, env: Optional[Mapping[str, str]] = None
) -> None:
    """The env file's "must equal" rules (C-36, ``config/env.calcworld.example``), checked when set.

 ``USER_LLM_MODEL`` must equal ``user.llm`` and, when ``user.tts.provider`` is elevenlabs, ``ELEVENLABS_MODEL_ID``
 must equal ``user.tts.model``.
 Only these two non-secret model ids are compared; no key is ever read here.

 Raises:
 CalcConfigError: listing every disagreement.
 """
    env = os.environ if env is None else env
    problems = []
    pairs = [("USER_LLM_MODEL", cfg.calc.user.llm, "user.llm")]
    if cfg.calc.user.tts.provider == "elevenlabs":  # the env's ElevenLabs model says nothing about another provider
        pairs.append(("ELEVENLABS_MODEL_ID", cfg.calc.user.tts.model, "user.tts.model"))
    for name, value, key in pairs:
        got = env.get(name)
        if got and got != value:
            problems.append(f"${name} {got!r} != {key} {value!r}")
    if problems:
        raise CalcConfigError(
            "environment disagrees with the calc config: " + "; ".join(problems)
        )


# ------------------------------------------------------------------ helpers for other packages
def sham_flags(cfg: CalcConfig) -> UserArmFlags:
    """The plot's sham flags (USER_SIM 9) from the call's ``sham`` setting: with it on, the pointer
 moves and the notification are logged shams."""
    sham = cfg.call.setting("sham")
    return UserArmFlags(sham_pointer=sham, sham_notification=sham)


def _section_type(annotation: Any) -> Optional[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    for arg in get_args(annotation):
        if isinstance(arg, type) and issubclass(arg, BaseModel):
            return arg
    return None


def model_leaf_paths(
    model: type[BaseModel] = CalcSection, prefix: str = ""
) -> list[str]:
    """Dotted paths of every leaf field of a config model (sections are recursed)."""
    paths: list[str] = []
    for name, field in model.model_fields.items():
        path = f"{prefix}.{name}" if prefix else name
        section = _section_type(field.annotation)
        if section is not None:
            paths.extend(model_leaf_paths(section, path))
        else:
            paths.append(path)
    return paths


def config_leaf_paths(node: Any, prefix: str = "") -> list[str]:
    """Dotted paths of every leaf of a loaded YAML mapping (lists are leaves)."""
    if not isinstance(node, dict):
        return [prefix]
    paths: list[str] = []
    for key, value in node.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        paths.extend(config_leaf_paths(value, path))
    return paths
