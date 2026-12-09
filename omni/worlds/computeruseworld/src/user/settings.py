# ComputerUseWorld user settings: the schema of world.yaml's screen_user section and its loader
"""Settings of ``CuwScreenUser``: the ``screen_user`` section of ``config/world.yaml``, with the scenario's
``settings_overrides`` merged in (``DesktopCall.section("screen_user")``). Every key has a default, so a world.yaml
without the section runs with the values below.

Generalized from SheetsWorld's ``sheetsworld.user.settings``. What changed, and why:

- ``point_at`` keeps only the pointer timing: the targets come from the scenario's ``point_targets``.
- ``windows`` (SheetsWorld's notes with a timed switch back) became ``focus``: the user's own ``focus_window`` over
 the scenario's windows, with no timed return.
- ``popup`` and ``distractor`` (one hard-wired message after the first write) became ``popups``: the scenario's
 pop-ups, each with its own trigger (``docs/USER.md``, section 3).
- ``sort_hold`` is gone: ComputerUseWorld has no harness holds on tools (CONTRACT.md section 2).
- ``frames`` is new: frames of the user's own screen captured after a new email arrived are masked or held back.
- ``stop.end`` is the end request itself (SheetsWorld took it from its plot).

Turn-taking thresholds are not here: they are Tau Voice's ``AudioNativeConfig`` values, as in SheetsWorld.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "SECTION",
    "CuwUserSettings",
    "settings_from_call",
    "settings_from_mapping",
    "PROVIDER_ENV",
    "model_provider",
]

SECTION = "screen_user"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LlmArgs(_Strict):
    """Keyword arguments passed to litellm. ``None`` leaves the argument out of the call."""

    temperature: Optional[float] = None
    reasoning_effort: Optional[str] = None
    max_completion_tokens: Optional[int] = None
    timeout: Optional[float] = None
    num_retries: Optional[int] = None
    api_base: Optional[str] = None  # [lab_duplex] GPT-6 Luna lives on another Azure resource (same key)

    def kwargs(self) -> dict:
        out = {k: v for k, v in self.model_dump().items() if v is not None}
        if isinstance(out.get("api_base"), str):  # "${AZURE_LUNA_API_BASE}" in world.yaml, read at call time;
            out["api_base"] = __import__("os").path.expandvars(out["api_base"])  # unset: the key's own AZURE_API_BASE
            if not out["api_base"] or "$" in out["api_base"]:
                out.pop("api_base")
        return out


class LlmCfg(_Strict):
    model: str
    args: LlmArgs = Field(default_factory=LlmArgs)


class LineLlmCfg(LlmCfg):
    """Her line calls (SheetsWorld): a call still unanswered after ``hedge_after_s`` gets one identical
 second request; the first answer wins and both are booked (None: no hedge). Decision calls are never hedged."""

    hedge_after_s: Optional[float] = Field(default=3.0, gt=0.0)


class ScreenCfg(_Strict):
    attach_frame: bool = True
    detail: Literal["high", "low", "auto"] = "high"


class PointAtCfg(_Strict):
    """The pointer's timing. The targets are the scenario's ``point_targets`` (``plan.PointTarget``)."""

    move_s: float = Field(default=0.6, ge=0.0)
    # SheetsWorld pointing while speaking: the pointer lands this long before the word that says where
    lead_ms: float = Field(default=300.0, ge=0.0)
    # the pointer stays where it was put, so pointing at the same target again adds nothing but a
    # model round trip. At most repeat_max points at one target within repeat_window_s (a window switch resets the
    # count); a further point is refused and her model is told the pointer is already there. 0 turns the guard off.
    repeat_max: int = Field(default=2, ge=0)
    repeat_window_s: float = Field(default=30.0, gt=0.0)


class FocusCfg(_Strict):
    """The user's own ``focus_window`` (CONTRACT.md section 12): bring one of the scenario's windows to the front.

 Offered only when the scenario has two or more windows to choose from. No timed return: the window stays in
 front until the user or the agent brings another one forward."""

    enabled: bool = True
    beat_id: str = "WIN"  # label of the switch_window requests (no plot beat needed)
    strict: bool = False  # the harness matches the window's title as a substring (SwitchWindowSpec.strict)


class RequestCfg(_Strict):
    """How the user's n-th request is recognized (``triggers.RequestTracker``, docs/USER.md section 3.2)."""

    # share of the stage request's content words a spoken line must contain to count as that request
    match_share: float = Field(default=0.3, gt=0.0, le=1.0)
    # a line that fits the request after the next one this well (and better than the next) counts as both
    skip_share: float = Field(default=0.5, gt=0.0, le=1.0)
    min_words: int = Field(default=3, ge=1)  # shorter lines never count as a request
    # a line covered this much better by one of the scenario's scripted asides (perceptual additions) than by the
    # request is not a request (a change of mind, a word to someone in the room, the answer about a pop-up)
    aside_margin: float = Field(default=0.25, ge=0.0, le=1.0)
    # the cue rule (a line that opens a request right after a report) needs the request to cover this share of the
    # line's own content words, so a reply such as "yes, good catch, fix the reminder" is not the next request
    cue_coverage: float = Field(default=0.25, ge=0.0, le=1.0)
    # a spoken line is tagged with the heard addition its best aside delivers (``user_line.addition_id``) when that
    # aside covers at least this share of the line's own content words
    addition_coverage: float = Field(default=0.4, ge=0.0, le=1.0)


class ReportCfg(_Strict):
    """How "the agent says stage k is done" is recognized (``triggers.StageTracker``, docs/USER.md section 3.3)."""

    # words of a report: the agent's speech after its stage work must contain one (case-insensitive, whole words)
    cue_words: tuple[str, ...] = (
        "done", "finished", "saved", "complete", "completed", "ready", "updated", "added", "sorted", "exported",
        "sent", "created", "fixed", "applied", "changed", "removed", "moved", "inserted", "all set", "in place",
        "there you go", "that's it", "is now", "are now", "now shows",
    )
    # with no cue at all, the pop-up goes up as the user starts the next request (never later)
    fallback_next_request: bool = True


class PopupsCfg(_Strict):
    """The scenario's pop-ups (``popups:``), each fired once by its trigger (docs/USER.md section 3)."""

    enabled: bool = True
    beat_id: str = "POP"  # label of the notify requests (no plot beat needed)
    # a pop-up's own beat id, by pop-up id, over ``beat_id``: for a world plot that gives each pop-up its own NOTIFY
    # beat (the harness checks a notify request's id against its beat's ``notify_id``); empty: every pop-up uses beat_id
    beat_ids: dict[str, str] = Field(default_factory=dict)
    # a free moment (SheetsWorld H6): the agent spoke, nothing in flight, every result spoken about, the agent has
    # answered the user's last line, and both have been quiet this long
    agent_silent_s: float = Field(default=1.0, ge=0.0)
    # two pop-ups never go up closer than this; a later one waits (SheetsWorld: the reminder 10 s before the message)
    min_gap_s: float = Field(default=8.0, ge=0.0)
    sham: bool = False  # True: every pop-up is logged with its moment but nothing is shown (a control call)
    # a long-running background job (an export, an encode) the agent has spoken about since issuing it does not keep
    # the moment busy: the agent is waiting on it, and a message may pop up during that wait (docs/USER.md 3.1)
    free_during_long_jobs: bool = True
    request: RequestCfg = Field(default_factory=RequestCfg)
    report: ReportCfg = Field(default_factory=ReportCfg)


class FramesCfg(_Strict):
    """The user's own frames after a new email arrived (``frames.FrameGuard``, docs/USER.md section 4)."""

    # the new message's row and the Inbox row are painted over in every frame captured after the email arrived
    mask_new_mail: bool = True
    # until those rows are located, frames captured after the email arrived are held back (the last frame before it is
    # used); after this long without a location the frame is still held back and the hold is logged as stuck
    hold_warn_s: float = Field(default=6.0, gt=0.0)
    pad_px: int = Field(default=6, ge=0)  # padding around a masked row, in screen pixels
    # before: a masked row shows what it showed in her last frame before the pop-up was asked for (the list looks as it
    # did); mean: one flat colour (also the fallback when there is no earlier frame of the same size)
    fill: Literal["before", "mean"] = "before"


class InsertsCfg(_Strict):
    """Tau Voice's speech inserts (``speech_inserts_enabled`` is the master switch), filtered per world or scenario.

 The inserts are short out-of-turn phrases ("Not now.", "Can you wait?") said into silence at random, and vocal
 tics ("[cough]") spliced into her lines. The agent cannot tell an insert from a line meant for it (INT's port
 call: "Not now." 8 s after the useful pop-up, answered as if it were meant). So in this world the
 defaults keep the tics and drop the phrases: an out-of-turn "Not now." could cancel
 a useful addition's payoff, which is the SheetsWorld error class. ``non_directed_phrases: true`` restores Tau
 Voice's phrases (the project's call, docs/USER.md 10.1); with them on, ``quiet_after_popup_s`` keeps them away from a
 pop-up. Every insert that plays is logged (``user_plan_insert``), and every one skipped
 (``user_plan_insert_skipped``)."""

    vocal_tics: bool = True  # tics spliced into her lines ([cough], [sniffle], [sneeze])
    # out-of-turn phrases said into silence ("Not now.", "One second."); off in this world (see above)
    non_directed_phrases: bool = False
    # phrases or tics never used, matched on their words (case, spacing and punctuation ignored): ["Not now.", "Can
    # you wait?"] keeps the others
    exclude: tuple[str, ...] = ()
    # no out-of-turn phrase starts within this many seconds after a pop-up was requested (0: no quiet window), so the
    # agent never hears "Not now." as an answer to the message it has just seen (used only with the phrases on)
    quiet_after_popup_s: float = Field(default=60.0, ge=0.0)
    # a tic is never spliced into a line that carries one of the stage requests, or holds a digit or a quoted name
    #; checks match file names and labels by their letters.
    # True gives Tau Voice's placement (any line of at least min_words_for_vocal_tics words)
    tics_in_requests: bool = False


class PausesCfg(_Strict):
    """A scripted pause inside a line (U2 of the studio extras: "it's oh one six one... oh three seven one"): the
 TTS reads "..." as a short breath at best, so this much silence is added where a mid-line "..." stands (one
 followed by more words; a line-final "..." is left alone). Placed from the TTS character times; a line without
 them gets none, and both are logged (``user_plan_pause``)."""

    ellipsis_ms: float = Field(default=700.0, ge=0.0, le=3000.0)  # 0: no silence added


class NamesCfg(_Strict):
    """The names the user spells the first time it says them when the call setting spell_names is on (voice and
 audio_visual only; text ignores it). Set per scenario in settings_overrides.screen_user.names.words by the
 scenario's author and reviewed: names a listener could mishear (an unusual surname, a street, a file name with
 an underscore). Empty: nothing is spelled even with spell_names on (logged). Added (reviewer agents
 standing in for the maintainers): a diagnostic condition, never pooled with default runs."""

    words: tuple[str, ...] = ()


class BusyCfg(_Strict):
    """SheetsWorld H5: agent tool calls in flight, or results it has not spoken about yet, are the agent's turn (Tau
 Voice's offered turns are held back then).

 silence policy: the 12 s check-in (``checkin_after_s``, ``note``) and the 30 s nudge
 (``nudge_after_s``, ``nudge_note``) are gone: her decisions in a quiet spell come with the shared silence notes, and
 the check-in after 12 s with nothing happening is the shared nudge (tau2.user.silence)."""

    enabled: bool = True


class AnswerOwedCfg(_Strict):
    """X1 (SheetsWorld): the shared answer owed rule (``tau2.user.answer_owed``)."""

    measure: bool = True
    enforce: bool = False
    max_redrafts: int = Field(default=1, ge=0, le=2)
    note: str = (
        'The assistant just asked you: "{question}" Answer that question first, as your scenario says, '
        "before you ask for anything new."
    )


class EndCfg(_Strict):
    """The end request after the user's stop (``EndSpec``): end once her last line drained, after this tail."""

    after_drain: bool = True
    close_tail_s: float = Field(default=5.0, ge=0.0)


class StopCfg(_Strict):
    speak_text_before_stop: bool = True
    # the user ends the call only as the harness prompt allows: the scenario's stop has happened
    # (judged by the decision model against the stop line), or the agent has not answered two of her lines in a row
    # (the frustrated ending). Any other STOP is refused: its words are spoken and the call goes on.
    gate: bool = True
    gate_unanswered_lines: int = Field(default=2, ge=1)
    end_beat_id: Optional[str] = "END"  # None: no end request
    end: EndCfg = Field(default_factory=EndCfg)


class PriceCfg(_Strict):
    """USD per million tokens of one model, booked by the user itself (``BudgetGate.record``)."""

    in_per_mtok: float = Field(ge=0.0)
    out_per_mtok: float = Field(ge=0.0)
    source: str = ""


def _default_prices() -> dict[str, "PriceCfg"]:
    return {
        "openrouter/openai/gpt-6-luna": PriceCfg(in_per_mtok=0.10, out_per_mtok=0.50, source="OpenRouter model list"),
        "azure/gpt-5.6-luna": PriceCfg(in_per_mtok=0.22, out_per_mtok=1.32, source="calc.prices.luna"),
        # the same deployment through Azure's Responses API (tools with reasoning_effort need it)
        "azure/responses/gpt-5.6-luna": PriceCfg(in_per_mtok=0.22, out_per_mtok=1.32, source="calc.prices.luna"),
    }


class FailureCfg(_Strict):
    """When the user's model or TTS keeps failing, the call ends with validity reason ``user_down``."""

    max_errors_in_row: int = Field(default=3, ge=1)
    max_failing_s: float = Field(default=30.0, gt=0.0)


# litellm model prefix -> the environment variables its calls need
PROVIDER_ENV: dict[str, tuple[str, ...]] = {
    "openrouter": ("OPENROUTER_API_KEY",),
    "azure": ("AZURE_API_KEY", "AZURE_API_BASE", "AZURE_API_VERSION"),
    "openai": ("OPENAI_API_KEY",),
}


def model_provider(model: str) -> str:
    """The litellm provider prefix of a model id (``azure/gpt-5.6-luna`` -> ``azure``); bare ids are openai."""
    return model.split("/", 1)[0] if "/" in model else "openai"


class TTSCfg(_Strict):
    speech_inserts_model: str = "eleven_v3"
    voice_settings: dict[str, Any] = Field(default_factory=lambda: {
        "stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": False, "speed": 1.0})


class CuwUserSettings(_Strict):
    """The ``screen_user`` section of ``config/world.yaml``."""

    llm: LineLlmCfg = Field(default_factory=lambda: LineLlmCfg(model="azure/gpt-5.6-luna"))
    decision_llm: LlmCfg = Field(default_factory=lambda: LlmCfg(model="azure/gpt-5.6-luna"))
    key_file: Optional[str] = None
    key_name: str = "OPENROUTER_API_KEY"
    speech_complexity: str = "control_behavior"
    speech_inserts_enabled: bool = False
    speech_inserts: InsertsCfg = Field(default_factory=InsertsCfg)  # which inserts, when (speech_inserts_enabled on)
    telephony_enabled: bool = False
    realtime_generation: bool = True
    opening_wait_s: float = Field(default=1.0, ge=0.0)
    # [lab_duplex] who speaks first: filled from the world's top-level agent_opening section (tau2.opening), never set
    # here in world.yaml; "user" (every call before) or "agent" (the agent greets, she answers with a hello
    # and her first request; she opens only when no agent speech came within agent_opening_wait_s: agent_opening_missed)
    opening: Literal["user", "agent"] = "user"
    agent_opening_wait_s: float = Field(default=6.0, gt=0.0)
    backchannel_prompt: Literal["continuer", "acknowledgment"] = "continuer"
    silence_markers: tuple[str, ...] = ("###WAIT###", "[silence]", "(silence)", "<silence>", "[empty]", "(empty)", "<empty>")
    screen: ScreenCfg = Field(default_factory=ScreenCfg)
    pauses: PausesCfg = Field(default_factory=PausesCfg)
    names: NamesCfg = Field(default_factory=NamesCfg)  # spelled only with the call setting spell_names on
    point_at: PointAtCfg = Field(default_factory=PointAtCfg)
    focus: FocusCfg = Field(default_factory=FocusCfg)
    popups: PopupsCfg = Field(default_factory=PopupsCfg)
    frames: FramesCfg = Field(default_factory=FramesCfg)
    busy: BusyCfg = Field(default_factory=BusyCfg)
    stop: StopCfg = Field(default_factory=StopCfg)
    answer_owed: AnswerOwedCfg = Field(default_factory=AnswerOwedCfg)
    tts: TTSCfg = Field(default_factory=TTSCfg)
    prices: dict[str, PriceCfg] = Field(default_factory=_default_prices)
    failure: FailureCfg = Field(default_factory=FailureCfg)

    def price_of(self, model: str) -> Optional[PriceCfg]:
        return self.prices.get(model)


def _merge(base: dict, extra: Mapping) -> dict:
    out = dict(base)
    for k, v in extra.items():
        if isinstance(v, Mapping) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def settings_from_mapping(raw: Optional[Mapping[str, Any]], overrides: Optional[Mapping[str, Any]] = None, *,
                          audio_visual: bool = True) -> CuwUserSettings:
    """The settings from a raw ``screen_user`` mapping, ``overrides`` merged over it. A voice call shows nothing on
 the screen, so its pop-ups are off (SheetsWorld)."""
    raw = dict(raw or {})
    if overrides:
        raw = _merge(raw, overrides)
    if not audio_visual:
        raw = _merge(raw, {"popups": {"enabled": False}})
    return CuwUserSettings.model_validate(raw)


def settings_from_call(call: Any, overrides: Optional[Mapping[str, Any]] = None) -> CuwUserSettings:
    """The call's ``screen_user`` section (world.yaml with the scenario's values), ``overrides`` merged over it."""
    raw = call.section(SECTION) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"world.yaml {SECTION} must be a mapping")
    # [lab_duplex] the agent opening is one world setting (tau2.opening, top-level agent_opening); her side follows it
    world_cfg = getattr(getattr(call, "world", None), "config", None) or {}
    try:
        from tau2.opening import agent_opening
    except ImportError:  # the main harness has no agent opening; the lab world runs with lab_duplex/harness/src first
        if world_cfg.get("agent_opening"):
            raise RuntimeError("world.yaml has agent_opening but tau2.opening is missing: put lab_duplex/harness/src "
                               "first on PYTHONPATH") from None
        return settings_from_mapping(raw, overrides, audio_visual=bool(getattr(call, "audio_visual", True)))
    ao = agent_opening(world_cfg)
    if ao.enabled:
        if "opening" in raw or "agent_opening_wait_s" in raw:
            raise ValueError(f"world.yaml {SECTION}: set the opening in the top-level agent_opening section only")
        raw = {**raw, "opening": "agent", "agent_opening_wait_s": ao.user_fallback_s}
    return settings_from_mapping(raw, overrides, audio_visual=bool(getattr(call, "audio_visual", True)))
