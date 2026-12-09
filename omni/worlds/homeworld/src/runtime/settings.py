# a HomeWorld call's settings (config/world.yaml) as one typed object, plus the Live setup message they imply
"""The settings of one call.

``call_settings(world, scenario, settings)`` merges ``config/world.yaml`` ``call`` with the scenario's own
``config/scenarios/<id>.yaml`` ``call`` (key by key) and the call's settings (``tau2.worlds.resolve_settings``) into a
``CallSettings``. In voice mode (``audio_visual: false``) every input that carries a picture or the read-out is off.
``live_setup`` builds the Gemini Live setup message (audio out with transcription, the user's audio transcribed, VAD,
sliding window compression, HIGH media resolution only when pictures go).
"""
from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional

import yaml

from tau2.worlds import World, WorldError, settings_label, to_gemini

# what a setting means, for page labels ("video plus zoom")
SETTING_WORDS = {"video": "video", "zoom": "zoom", "screen_text": "screen text", "frame_in_context": "a still before her turns",
                 "frame_in_tool_reply": "a picture in tool replies"}


@dataclass
class CallSettings:
    # the world's settings (config/world.yaml ``settings``), as they apply to this call
    audio_visual: bool = True
    video: bool = True
    zoom: bool = False
    screen_text: bool = False
    frame_in_context: bool = False
    frame_in_tool_reply: bool = False
    label: str = "video"  # the experiments folder name of these settings (``video_zoom``, ``voice``)
    tools: list = field(default_factory=list)  # the agent tool names of this call (set by the call's builder)
    # the call's runtime rules (config/world.yaml ``call``)
    model: str = "models/gemini-3.8-live"
    voice: str = "Kore"
    video_fps: float = 1.0
    width: int = 1280
    height: int = 720
    jpeg_quality: int = 95
    media_resolution: str = "MEDIA_RESOLUTION_HIGH"
    zoom_fov_deg: float = 20.0
    readout_style: str = "seen"  # seen: rows describe each device by its look, never its name or id; ids: with the ids
    # no tool call cap (max_tool_calls_per_turn removed); repeated calls are counted, never refused
    post_tool_idle_s: float = 1.0  # Tau Voice DEFAULT_WAIT_TO_RESPOND_THRESHOLD_OTHER_SECONDS
    budget_usd: Optional[float] = None  # one 10 minute call cap in every world; no per-call money cap (None); a number still stops a call at that spend
    ledger_reserve_usd: float = 6.0  # what a call reserves on the shared ledger before it starts (only a pre-check, never a stop)
    stall_watchdog_s: float = 45.0
    max_call_s: float = 600.0  # one 10 minute call cap in every world; no per-call money cap
    compression: Optional[dict] = field(default_factory=lambda: {"trigger_tokens": 110000, "target_tokens": 60000})
    vad: dict = field(default_factory=dict)
    user_gap_s: float = 1.0  # Tau Voice DEFAULT_WAIT_TO_RESPOND_THRESHOLD_OTHER_SECONDS
    # and her next line starts no sooner than this after her own last line ended (Tau Voice
    # DEFAULT_WAIT_TO_RESPOND_THRESHOLD_SELF_SECONDS); 0 is off
    user_self_gap_s: float = 5.0
    # a read-only tool reply (list_devices, get_device_state) goes out with scheduling SILENT when the generation that
    # called it already asked the user a question, so no second generation repeats it
    silent_readonly_after_question: bool = False
    # "after" also sends each tool reply image (the frame after the change, a zoom close-up) as a clientContent image
    # right after the tool response (an image inside a functionResponse is kept at the low detail rate, 66 tokens)
    tool_image_in_context: str = "off"
    # per-part media resolution on functionResponse image parts (untested on Live); None leaves the part as it is
    tool_image_part_resolution: Optional[str] = None
    # the user writes her next line while the assistant's last audio is still playing, and speaks it after user_gap_s
    user_predraft: bool = False
    # "brisk": the walk goes on as soon as a station's beats are done, her next ask may be said on the way once its
    # target is framed, her reaction is joined to the next ask at the same station, and the brisk_* timings below
    # apply; "default": she speaks only standing at a station, after its dwell
    pacing: str = "default"
    brisk_gap_s: Any = 0.4              # her line starts this long after the assistant's audio ends
    brisk_post_tool_gap_s: Any = 0.6    # the same after a request that used tools
    brisk_walk_lead_s: Any = 2.0        # on a leg, framing counts only this close to arrival (projection has no occlusion)
    brisk_look_to_ask_s: Any = 0.0      # her ask starts this long after its target first got framed on the leg
    brisk_hold_s: Any = 0.5             # after a visible change the walk waits this long before leaving
    brisk_frame_box: float = 0.3        # "framed": the target projects within 0.5 +- this of the frame centre on both axes
    brisk_join_reaction_p: float = 1.0  # chance that her reaction is said before the next ask at the same station
    # head glances while standing: a Poisson rate a minute (0 is off), size, time to turn out (and back), time held
    # away, the blackout around her lines [s before, s after]; walking slows by brisk_speaking_walk_factor while she speaks
    brisk_glances_per_min: Any = 0.0
    brisk_glance_deg: Any = 25.0
    brisk_glance_max_deg: float = 40.0
    brisk_glance_turn_s: Any = 0.45
    brisk_glance_hold_s: Any = 1.0
    brisk_glance_blackout_s: Any = (0.5, 2.0)
    brisk_speaking_walk_factor: float = 1.0
    # the still before her turns (frame_in_context) in brisk pacing: "newest" (the newest video frame already rendered)
    # or "fresh_or_render" (render when the newest frame is older than 0.8 s or older than the newest tool reply)
    brisk_context_frame: str = "newest"
    # her draft starts once the assistant's generation has words, and is drafted again when the words change (at most
    # user_redraft_max times a generation)
    user_draft_early: bool = False
    user_redraft_max: int = 3
    # a generation whose turnComplete never comes is closed this long after its audio played out; 0 is off
    turn_end_fallback_s: float = 0.0
    # when the assistant offers, by name, the device her next ask is about: "off", "template" (the plot's own "Yes, go
    # ahead.", no model call) or "model" (her model with a note that the offer is right)
    user_accept_offer: str = "off"
    # what the zoom region is read against: "optical" (a narrow lens re-render from where she stands) or "archived_crop"
    # (an exact crop of the video frame the assistant last received before the call)
    zoom_source: str = "optical"
    # how a zoom close-up reaches the assistant: "tool_reply", or "tool_reply_and_context" (also as a clientContent image)
    zoom_delivery: str = "tool_reply"

    @property
    def brisk(self) -> bool:
        return self.pacing == "brisk"

    @property
    def sends_images(self) -> bool:
        return self.video or self.frame_in_context or self.frame_in_tool_reply or self.zoom

    @property
    def summary(self) -> str:
        """The settings in words: "video plus zoom", "screen text only", "voice only"."""
        return summary_of(self.as_dict())

    def as_dict(self) -> dict:
        return asdict(self)


SETTING_KEYS = ("audio_visual", "video", "zoom", "screen_text", "frame_in_context", "frame_in_tool_reply")
_CHOICES = (("pacing", ("default", "brisk")), ("brisk_context_frame", ("newest", "fresh_or_render")),
            ("user_accept_offer", ("off", "template", "model")), ("zoom_source", ("optical", "archived_crop")),
            ("zoom_delivery", ("tool_reply", "tool_reply_and_context")), ("tool_image_in_context", ("off", "after")),
            ("readout_style", ("seen", "ids")))


def summary_of(s: Mapping[str, Any]) -> str:
    """Settings in words, from a settings mapping (``CallSettings.as_dict`` or a record's normalised settings)."""
    if not s.get("audio_visual", True):
        return "voice only"
    on = [SETTING_WORDS[k] for k in SETTING_KEYS[1:] if s.get(k)]
    if not on:
        return "no picture and no read-out"
    if on == ["screen text"]:
        return "screen text only"
    return " plus ".join(on)


def merge(base: Any, over: Any) -> Any:
    """``over`` merged into a copy of ``base`` key by key (nested mappings too); any other value replaces."""
    if isinstance(base, dict) and isinstance(over, dict):
        out = copy.deepcopy(base)
        for k, v in over.items():
            out[k] = merge(out.get(k), v) if k in out else copy.deepcopy(v)
        return out
    return copy.deepcopy(over)


def scenario_config(world: World, scenario: Optional[str]) -> dict:
    """``config/world.yaml`` with the scenario's ``config/scenarios/<id>.yaml`` merged over it."""
    cfg = copy.deepcopy(world.config)
    if scenario:
        from homeworld.overlay.stages import scenario_path  # subfolders too

        p = scenario_path(scenario)
        if p.is_file():
            cfg = merge(cfg, yaml.safe_load(p.read_text(encoding="utf-8")) or {})
    return cfg


def call_settings(world: World, scenario: Optional[str], settings: Mapping[str, Any],
                  overrides: Optional[Mapping[str, Any]] = None) -> CallSettings:
    """The settings of one call: the world's ``call`` rules (and the scenario's) with the call's settings applied.
 ``overrides`` replaces runtime rules (tests, the CLI's ``--budget-usd``)."""
    rules = dict(scenario_config(world, scenario).get("call") or {})
    rules.update(overrides or {})
    known = set(CallSettings.__dataclass_fields__) - set(SETTING_KEYS) - {"label", "tools"}
    unknown = sorted(set(rules) - known)
    if unknown:
        raise WorldError(f"{world.name}: unknown call keys {unknown}")
    av = bool(settings.get("audio_visual", True))
    on = {k: bool(settings.get(k, False)) and av for k in SETTING_KEYS[1:]}
    cs = CallSettings(audio_visual=av, label=settings_label(world, settings), **on, **rules)
    _check(cs)
    return cs


def _check(s: CallSettings) -> None:
    """A malformed rule fails when the call is built, not mid call."""
    for k, ok in _CHOICES:
        if getattr(s, k) not in ok:
            raise WorldError(f"call setting {k} must be one of {ok}, got {getattr(s, k)!r}")
    for k in ("brisk_gap_s", "brisk_post_tool_gap_s", "brisk_walk_lead_s", "brisk_look_to_ask_s", "brisk_hold_s",
              "brisk_glances_per_min", "brisk_glance_deg", "brisk_glance_turn_s", "brisk_glance_hold_s"):
        draw_s(getattr(s, k), None, k)
    bo = s.brisk_glance_blackout_s
    if not (isinstance(bo, (list, tuple)) and len(bo) == 2 and all(isinstance(x, (int, float)) and x >= 0 for x in bo)):
        raise WorldError(f"call setting brisk_glance_blackout_s must be [s before, s after], got {bo!r}")
    if not 0.5 <= float(s.brisk_speaking_walk_factor) <= 1.0:
        raise WorldError(f"call setting brisk_speaking_walk_factor must be in 0.5 to 1.0, got {s.brisk_speaking_walk_factor!r}")
    if s.video and s.video_fps <= 0:
        raise WorldError("video is on but video_fps is not above 0")
    if not s.video and (s.frame_in_context or s.frame_in_tool_reply or s.zoom):
        raise WorldError("pictures are off for video but on elsewhere (frame_in_context, frame_in_tool_reply or zoom); "
                         "without video no picture reaches the assistant")


def draw_s(spec: Any, rng: Any = None, name: str = "timing") -> float:
    """One draw of a timing. A number is itself; ``[min, max]`` or ``{min, max}`` is uniform; ``{mean, sd}`` is normal
 and ``{median, p90}`` lognormal (both optionally with ``min``, ``max``, clipped). With ``rng`` None the middle
 value (the median) is returned."""
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return float(spec)
    if isinstance(spec, (list, tuple)) and len(spec) == 2:
        spec = {"min": spec[0], "max": spec[1]}
    if isinstance(spec, dict) and "median" in spec:
        med = float(spec["median"])
        p90 = float(spec.get("p90", med))
        if med <= 0 or p90 < med:
            raise ValueError(f"{name}: lognormal needs 0 < median <= p90, got {spec!r}")
        lo, hi = float(spec.get("min", 0.0)), float(spec.get("max", 1e9))
        v = med if rng is None else math.exp(rng.gauss(math.log(med), (math.log(p90) - math.log(med)) / 1.2816))
        return min(hi, max(lo, v))
    if isinstance(spec, dict) and "mean" in spec:
        lo, hi = float(spec.get("min", 0.0)), float(spec.get("max", 1e9))
        v = float(spec["mean"]) if rng is None else rng.gauss(float(spec["mean"]), float(spec.get("sd", 0.0)))
        return min(hi, max(lo, v))
    if isinstance(spec, dict) and "min" in spec and "max" in spec:
        lo, hi = float(spec["min"]), float(spec["max"])
        if lo > hi:
            raise ValueError(f"{name}: min {lo} > max {hi}")
        return (lo + hi) / 2 if rng is None else rng.uniform(lo, hi)
    raise ValueError(f"{name}: a number, [min, max], {{min, max}} or {{mean, sd, min, max}}, got {spec!r}")


def live_setup(settings: CallSettings, tools: list, system_text: str, *, input_transcription: bool = True) -> dict:
    """Gemini Live setup of a call: ``tools`` in the neutral format, packed by the harness's Gemini adapter."""
    gen: dict = {"responseModalities": ["AUDIO"],
                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": settings.voice}}}}
    if settings.sends_images:
        gen["mediaResolution"] = settings.media_resolution
    if str(settings.model).removeprefix("models/") == "gemini-4-live":  # Gemini 4 Live: thinking level HIGH, sent explicitly
        gen["thinkingConfig"] = {"thinkingLevel": "HIGH"}
    s: dict = {"model": settings.model, "generationConfig": gen, "systemInstruction": {"parts": [{"text": system_text}]},
               "tools": to_gemini(tools), "outputAudioTranscription": {}}
    if input_transcription:
        s["inputAudioTranscription"] = {}
    if str(settings.model).removeprefix("models/") == "gemini-4-live":  # NON_BLOCKING only at thinking level HIGH
        for _t in s["tools"]:
            for _f in _t.get("functionDeclarations") or []:
                _f["behavior"] = "NON_BLOCKING"
    v = settings.vad or {}
    if v:
        s["realtimeInputConfig"] = {
            "automaticActivityDetection": {"disabled": False, "startOfSpeechSensitivity": v.get("start_sensitivity", "START_SENSITIVITY_HIGH"),
                                           "endOfSpeechSensitivity": v.get("end_sensitivity", "END_SENSITIVITY_HIGH"),
                                           "prefixPaddingMs": int(v.get("prefix_padding_ms", 100)),
                                           "silenceDurationMs": int(v.get("silence_duration_ms", 600))},
            "activityHandling": "START_OF_ACTIVITY_INTERRUPTS",
            "turnCoverage": "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO",  # the same in every setting
        }
    c = settings.compression
    if c:
        s["contextWindowCompression"] = {"triggerTokens": int(c["trigger_tokens"]), "slidingWindow": {"targetTokens": int(c["target_tokens"])}}
    return {"setup": s}
