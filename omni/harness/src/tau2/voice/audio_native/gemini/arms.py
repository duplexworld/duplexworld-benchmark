# AgentSetup, the agent side of one call from its settings: tools, frames, the setup sent and the decisions.json choices (ADAPTER G19, G25, Sections 4, 12)
"""The agent side of one desktop-VM call (ADAPTER_CHANGES Sections 4 and 12).

One frozen:class:`AgentSetup` per episode, built by:meth:`AgentSetup.from_config` from the call's settings
(``tau2.desktop.DesktopCall``), the calc config's ``agent`` section and the Stage 0 ``decisions.json``. It
carries:

- the Gemini setup message the transport sends verbatim, built from the agent prompt, the call's agent tools
 and the frame settings (``live_config.build_setup``), and written to the record as ``setup_sent.json``;
- the frame policy (:meth:`AgentSetup.frame_policy`, ADAPTER Section 6): frames only with the ``video``
 setting in the audio-visual mode, sized by the world's ``desktop.frames``;
- the tool allowlist ``action_tools | host_tools | perception_tools``, exactly the call's agent tools;:meth:`AgentSetup.route` is the router the adapter dispatches on (unknown names get:meth:`AgentSetup.unknown_tool_error`);
- the probe-gated choices of ADAPTER 12.1 (ack policy, delivery path, slot policy, heartbeat,...);
- ``setup_go``: whether Stage 0 accepted this very setup (``decisions.json`` ``accepts``); a billed run
 without it is refused at pre-loop P6.

Loading fails closed (``CalcConfigError``) when the allowlist and the setup disagree or ``decisions.json`` is not
valid JSON. A missing ``decisions.json`` means the ADAPTER 12.1 defaults, and then no setup has a go.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, Optional, Union, get_args

from loguru import logger

from tau2.desktop.call import HOST_TOOLS, IMAGE_PERCEPTION_TOOLS, PERCEPTION_TOOLS, TEXT_PERCEPTION_TOOLS, open_call
from tau2.domains.calc.errors import CalcConfigError
from tau2.worlds import WorldError
from tau2.voice.audio_native.gemini.frame_sender import FramePolicy
from tau2.voice.audio_native.gemini.live_config import LOCAL_BRIDGE_MODELS, BundleSetup, build_setup, encode_setup, model_caps

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig

__all__ = [
    "ToolClass",
    "HOST_TOOLS",
    "ALL_PERCEPTION_TOOLS",
    "IMAGE_PERCEPTION_TOOLS",
    "TEXT_PERCEPTION_TOOLS",
    "PERCEPTION_MEDIA_RESOLUTION",
    "A11Y_PUSH_POLICIES",
    "SETUP_SENT_FILE",
    "AgentSetup",
    "compression_trigger_tokens",
]

ToolClass = Literal["action", "host", "perception"]
AckPolicy = Literal["interim_ack", "plain"]
DeliveryPathName = Literal["V", "F"]
PathFVariant = Literal["plain", "ref"]
PerceptionBehavior = Literal["BLOCKING", "NON_BLOCKING"]
PerceptionScheduling = Literal["INTERRUPT", "WHEN_IDLE"]
SlotPolicy = Literal["next_free_slot", "immediate"]
OrphanPolicy = Literal["drop", "send"]

ALL_PERCEPTION_TOOLS: frozenset[str] = PERCEPTION_TOOLS
A11Y_PUSH_POLICIES: tuple[str, ...] = ("on_change", "per_user_turn")  # tau2.domains.calc.a11y.PUSH_POLICIES
# Per-message override on path V perception images (ADAPTER 7.5, Section 11 (g)).
PERCEPTION_MEDIA_RESOLUTION = "MEDIA_RESOLUTION_HIGH"
SETUP_SENT_FILE = "setup_sent.json"

# ADAPTER 4 defaults, the "Default before the probe runs" column of 12.1; delivery F (PV3: F read back 50 of 50
# cells, V 14 of 50; live, V's zoom answers were wrong 6 of 6), V needs allow_path_v
_DEFAULTS: Mapping[str, Any] = MappingProxyType(
    {
        "ack_policy": "interim_ack",
        "delivery_path": "F",
        "path_f_variant": "plain",
        "perception_behavior": "BLOCKING",
        "perception_scheduling": None,
        "perception_slot_policy": "next_free_slot",
        "perception_image_long_side": 768,
        "look_long_side": 1280,
        "zoom_max_native_long_side": 768,
        "heartbeat_s": 2.0,
    }
)


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _choice(value: Any, allowed: tuple[Any, ...], key: str, source: str) -> Any:
    if value not in allowed:
        raise CalcConfigError(f"{source}: {key}={value!r} is not one of {allowed}")
    return value


@dataclass(frozen=True)
class AgentSetup:
    """The agent side of one call (ADAPTER Section 4). ``label`` is the call's settings label."""

    label: str
    setup: Mapping[str, Any]
    frames_enabled: bool
    frame_long_side: Optional[int]
    frame_jpeg_quality: Optional[int]
    perception_tools: frozenset[str]
    action_tools: frozenset[str]
    host_tools: frozenset[str] = HOST_TOOLS
    ack_policy: AckPolicy = "interim_ack"
    delivery_path: DeliveryPathName = "F"
    path_f_variant: PathFVariant = "plain"
    perception_behavior: PerceptionBehavior = "BLOCKING"
    perception_scheduling: Optional[PerceptionScheduling] = None
    perception_slot_policy: SlotPolicy = "next_free_slot"
    perception_image_long_side: int = 768
    look_long_side: int = 1280
    zoom_max_native_long_side: int = 768
    heartbeat_s: float = 2.0
    media_resolution: Optional[str] = None  # setup-level LOW / MEDIUM / HIGH; None without video
    perception_media_resolution: Optional[str] = PERCEPTION_MEDIA_RESOLUTION
    stop_measurement_level: str = "system_only"
    orphan_policy: OrphanPolicy = "drop"
    allow_path_v: bool = False  # path V runs only when named on purpose (agent.allow_path_v)
    a11y_push: bool = False  # the screen_text setting: the screen's text read-out is pushed
    a11y_push_policy: str = "on_change"
    # the agent opens the call (tau2.opening): the kickoff text sent once, and the greeting it should say
    kickoff_text: Optional[str] = None
    greeting_expected: Optional[str] = None
    # scripted mode, the recording the adapter plays at t = 0 (no kickoff); None: prompted
    greeting_mode: Optional[str] = None
    greeting_wav: Optional[str] = None
    setup_file: Optional[Path] = None  # where the setup sent is kept (the record's setup_sent.json)
    setup_go: bool = False  # 12.1: Stage 0 accepted this setup (a billed run is refused at P6 otherwise)
    setup_go_source: Optional[str] = None  # the decisions.json accepts key that gave the go
    decisions_path: Optional[Path] = None
    decisions_sha256: Optional[str] = None
    decisions: Mapping[str, Any] = field(
        default_factory=lambda: MappingProxyType({}), compare=False, hash=False, repr=False
    )

    def __post_init__(self) -> None:
        for name in ("perception_tools", "action_tools", "host_tools"):
            object.__setattr__(self, name, frozenset(getattr(self, name)))
        if self.setup_file is not None:
            object.__setattr__(self, "setup_file", Path(self.setup_file))
        if not isinstance(self.decisions, MappingProxyType):
            object.__setattr__(self, "decisions", MappingProxyType(dict(self.decisions)))
        unknown = self.perception_tools - ALL_PERCEPTION_TOOLS
        if unknown:
            raise CalcConfigError(f"{self.label}: unknown perception tools {sorted(unknown)}")
        overlap = (
            (self.action_tools & self.host_tools)
            | (self.action_tools & self.perception_tools)
            | (self.host_tools & self.perception_tools)
        )
        if overlap:
            raise CalcConfigError(f"{self.label}: a tool is in two classes: {sorted(overlap)}")
        if self.frames_enabled and (self.frame_long_side is None or self.frame_jpeg_quality is None):
            raise CalcConfigError(f"{self.label}: frames enabled without a long side and quality")
        if self.perception_behavior == "BLOCKING" and self.perception_scheduling is not None:
            raise CalcConfigError(f"{self.label}: perception_scheduling is only used with NON_BLOCKING (ADAPTER 7.6)")
        if self.heartbeat_s <= 0:
            raise CalcConfigError(f"{self.label}: heartbeat_s must be positive")
        if self.a11y_push_policy not in A11Y_PUSH_POLICIES:
            raise CalcConfigError(
                f"{self.label}: a11y_push_policy {self.a11y_push_policy!r} is not one of {A11Y_PUSH_POLICIES}"
            )
        if self.delivery_path == "V" and not self.allow_path_v:
            # on path V the close-up arrived after the model had answered (6 of 6 zoom answers wrong live;
            # PV3 read-back 14 of 50 against 50 of 50 on F)
            raise CalcConfigError(
                f"{self.label}: delivery_path V is refused: its images reach the model after it has answered. "
                "Use F, or run V on purpose with --calc-set agent.allow_path_v=true"
            )
        if not self.frames_enabled and self.delivery_path == "V" and self.perception_tools & IMAGE_PERCEPTION_TOOLS:
            raise CalcConfigError(f"{self.label}: path V images ride the video stream and need frames")
        self._verify_setup()

    # ================================================================== allowlist and router (G19)
    @property
    def allowlist(self) -> frozenset[str]:
        """``action_tools | host_tools | perception_tools`` (ADAPTER Section 4)."""
        return self.action_tools | self.host_tools | self.perception_tools

    @property
    def router_names(self) -> frozenset[str]:
        """Every name the router accepts; equal to the setup's declarations (checked at build)."""
        return self.allowlist

    def route(self, name: str) -> Optional[ToolClass]:
        """Class of a tool name for dispatch on arrival (ADAPTER 8.3 rule 1), or None if not allowed."""
        if name in self.action_tools:
            return "action"
        if name in self.host_tools:
            return "host"
        if name in self.perception_tools:
            return "perception"
        return None

    def is_allowed(self, name: str) -> bool:
        return self.route(name) is not None

    def unknown_tool_error(self, name: str) -> dict[str, Any]:
        """The immediate ``error`` body for a name outside the allowlist (ADAPTER Section 4)."""
        return {
            "status": "failed",
            "reason": "unknown_tool",
            "detail": f"There is no tool named {name} in this call. Nothing was changed.",
        }

    # ================================================================== frames (ADAPTER Section 6)
    def frame_policy(self) -> FramePolicy:
        return FramePolicy(
            enabled=self.frames_enabled,
            long_side=self.frame_long_side,
            jpeg_quality=self.frame_jpeg_quality,
            heartbeat_s=self.heartbeat_s,
            media_resolution=self.media_resolution,
        )

    # ================================================================== the setup sent
    def setup_message(self) -> dict[str, Any]:
        return json.loads(self.setup_bytes())

    def setup_bytes(self) -> bytes:
        """Exact bytes of the setup sent (G4, G23)."""
        return encode_setup(self.setup)

    def setup_sha256(self) -> str:
        return _sha256(self.setup_bytes())

    def bundle_setup(self) -> BundleSetup:
        """The setup as the transport sends it, named by ``setup_file`` (or by the label when not written)."""
        return BundleSetup.from_message(self.setup, self.setup_file or Path(f"setup_{self.label}.json"))

    def write_setup(self, path: Union[str, Path]) -> Path:
        """Write the setup sent to ``path`` (the record's ``setup_sent.json``)."""
        p = Path(path)
        p.write_bytes(self.setup_bytes())
        return p

    def tool_declarations(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for block in self.setup["setup"].get("tools", []):
            out.extend(block.get("functionDeclarations", []))
        return [dict(d) for d in out]

    def behavior_of(self, name: str) -> Optional[str]:
        """``BLOCKING`` or ``NON_BLOCKING`` as declared in the setup sent, or None for unknown names."""
        for decl in self.tool_declarations():
            if decl["name"] == name:
                return decl.get("behavior")
        return None

    def config_used(self) -> dict[str, Any]:
        """The agent block of ``deployment.json`` (12.1: decisions sha256 recorded)."""
        return {
            "settings_label": self.label,
            "setup_file": self.setup_file.name if self.setup_file else None,
            "setup_sha256": self.setup_sha256(),
            "frames_enabled": self.frames_enabled,
            "frame_long_side": self.frame_long_side,
            "frame_jpeg_quality": self.frame_jpeg_quality,
            "media_resolution": self.media_resolution,
            "perception_tools": sorted(self.perception_tools),
            "action_tools": sorted(self.action_tools),
            "host_tools": sorted(self.host_tools),
            "ack_policy": self.ack_policy,
            "delivery_path": self.delivery_path,
            "allow_path_v": self.allow_path_v,
            "a11y_push": self.a11y_push,
            "a11y_push_policy": self.a11y_push_policy,
            "opening": "agent" if self.greeting_expected else "user",
            "kickoff_text": self.kickoff_text,
            "greeting_expected": self.greeting_expected,
            "greeting_mode": self.greeting_mode,
            "greeting_wav": self.greeting_wav,
            "compression_trigger_tokens": compression_trigger_tokens(self.setup),
            "path_f_variant": self.path_f_variant,
            "perception_behavior": self.perception_behavior,
            "perception_scheduling": self.perception_scheduling,
            "perception_slot_policy": self.perception_slot_policy,
            "perception_image_long_side": self.perception_image_long_side,
            "look_long_side": self.look_long_side,
            "zoom_max_native_long_side": self.zoom_max_native_long_side,
            "heartbeat_s": self.heartbeat_s,
            "perception_media_resolution": self.perception_media_resolution,
            "stop_measurement_level": self.stop_measurement_level,
            "orphan_policy": self.orphan_policy,
            "setup_go": self.setup_go,
            "setup_go_source": self.setup_go_source,
            "decisions_path": str(self.decisions_path) if self.decisions_path else None,
            "decisions_sha256": self.decisions_sha256,
        }

    # ================================================================== build (ADAPTER 2 step 2, 12.1)
    @classmethod
    def from_config(
        cls,
        cfg: "CalcConfig",
        *,
        setup_file: Optional[Union[str, Path]] = None,
        decisions_path: Optional[Union[str, Path]] = None,
    ) -> "AgentSetup":
        """The agent side of ``cfg``'s call: its tools, frames and prompt, the ``agent`` section, then
 ``decisions.json`` (12.1). ``setup_file`` (the record's ``setup_sent.json``) receives the setup sent.
 ``decisions_path`` None takes ``agent.decisions_path``."""
        call = cfg.call
        aa = cfg.calc.agent
        if decisions_path is None:
            decisions_path = cfg.resolve_path(aa.decisions_path)
        dec, dec_path, dec_sha = _read_decisions(decisions_path)
        src = f"decisions.json ({dec_path})" if dec_path else "decisions.json"
        setup, chosen = _build_message(call, cfg, dec, src)
        frames_enabled = call.setting("video")
        perception = call.perception_tools
        frames = call.frames()
        media = frames["media_resolution"] if frames_enabled else None
        go_source = _setup_go_source(call, cfg, dec, src, setup, nb=chosen["perception_behavior"] == "NON_BLOCKING")
        if setup["setup"].get("model") != f"models/{cfg.calc.live.model}":
            raise CalcConfigError(
                f"gemini_setup.model {setup['setup'].get('model')!r} differs from calc.live.model {cfg.calc.live.model!r} (G23)"
            )
        out = cls(
            label=call.label,
            setup=setup,
            frames_enabled=frames_enabled,
            frame_long_side=int(frames["long_side"]) if frames_enabled else None,
            frame_jpeg_quality=int(frames["jpeg_quality"]) if frames_enabled else None,
            perception_tools=perception,
            action_tools=call.action_tools,
            host_tools=call.host_tools,
            media_resolution=media,
            allow_path_v=bool(aa.allow_path_v),
            a11y_push=call.setting("screen_text"),
            a11y_push_policy=str(aa.a11y_push_policy),
            **_opening_fields(call, cfg),
            setup_file=Path(setup_file) if setup_file is not None else None,
            setup_go=go_source is not None,
            setup_go_source=go_source,
            decisions_path=dec_path,
            decisions_sha256=dec_sha,
            decisions=dec,
            **chosen,
        )
        if setup_file is not None:
            out.write_setup(setup_file)
        return out

    def _verify_setup(self) -> None:
        """Allowlist == setup declarations; setup media matches the frames; perception behaviors match."""
        names = [d["name"] for d in self.tool_declarations()]
        if len(set(names)) != len(names):
            raise CalcConfigError(f"{self.label}: duplicate tool names in the setup {names}")
        if frozenset(names) != self.allowlist:
            raise CalcConfigError(
                f"{self.label}: allowlist {sorted(self.allowlist)} != setup declarations {sorted(names)}"
            )
        gen = self.setup.get("setup", {}).get("generationConfig", {})
        want = f"MEDIA_RESOLUTION_{self.media_resolution}" if self.media_resolution else None
        if gen.get("mediaResolution") != want:
            raise CalcConfigError(f"{self.label}: setup mediaResolution {gen.get('mediaResolution')!r} != {want!r}")
        if self.perception_tools:
            behaviors = {d["name"]: d.get("behavior") for d in self.tool_declarations()}
            for t in self.perception_tools:
                if behaviors.get(t) != self.perception_behavior:
                    raise CalcConfigError(
                        f"{self.label}: {t} is declared {behaviors.get(t)}, the call runs {self.perception_behavior}"
                    )


def _opening_fields(call: Any, cfg: Any = None) -> dict[str, Any]:
    """``kickoff_text`` and ``greeting_expected`` when the world's ``agent_opening`` is enabled, else {}
 (tau2.opening). in scripted mode with a recording of this agent's voice (``cfg`` names the
 model, the world's gemini_setup the Gemini voice) there is no kickoff and ``greeting_wav`` is the recording."""
    from tau2.opening import agent_opening

    world = getattr(call, "world", None)
    ao = agent_opening(getattr(world, "config", None))
    if not ao.enabled:
        return {}
    model = getattr(getattr(getattr(cfg, "calc", None), "live", None), "model", None)
    if isinstance(model, str) and model:
        sec = call.section("gemini_setup") if callable(getattr(call, "section", None)) else None
        voice = ((((sec or {}).get("generationConfig") or {}).get("speechConfig") or {}).get("voiceConfig") or {}) \
            .get("prebuiltVoiceConfig", {}).get("voiceName")
        ao = ao.for_agent(model, voice)
    if ao.scripted:
        return {"kickoff_text": None, "greeting_expected": ao.text, "greeting_mode": "scripted", "greeting_wav": ao.greeting_wav}
    return {"kickoff_text": ao.kickoff, "greeting_expected": ao.text}


def _build_message(call: Any, cfg: "CalcConfig", dec: Mapping[str, Any], src: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The Gemini setup message of ``call`` and the 12.1 choices it was built with."""
    base: dict[str, Any] = {key: getattr(cfg.calc.agent, key) for key in _DEFAULTS}
    frames_enabled = call.setting("video")
    perception = call.perception_tools
    chosen = _apply_decisions(base, dec, src, passive_video=frames_enabled and not perception)
    try:
        caps = model_caps(cfg.calc.live.model)  # what the model refuses decides the tool path
    except ValueError:  # an unknown model has no row: the G23 check below reports it
        caps = None
    if caps is not None and "BLOCKING" not in caps.behaviors:
        chosen["perception_behavior"] = "NON_BLOCKING"
    if caps is not None and not caps.scheduling:
        chosen["perception_scheduling"] = None
        chosen["ack_policy"] = "plain"  # an interim ack ("queued") ends the turn and the late final is then never spoken (probe ack2)
    if dec.get("tool_schema_style") not in (None, "parametersJsonSchema"):
        raise CalcConfigError(f"{src}: tool_schema_style={dec.get('tool_schema_style')!r} has no setup builder")
    noarg = dec.get("noarg_declaration") or "omit_parameters"
    if noarg not in ("omit_parameters", "empty_object_schema"):
        raise CalcConfigError(f"{src}: noarg_declaration={noarg!r} unknown")
    frames = call.frames()
    # 7.6: the host and perception tools run with the probe-chosen behavior (all NON_BLOCKING in the
    # fallback variant, where the server takes no mixed behaviors)
    behaviors = {t: chosen["perception_behavior"] for t in perception | call.host_tools}
    system_instruction = call.agent_prompt()
    opening = _opening_fields(call, cfg)
    if opening:  # the agent opens the call: one line at the end of its instruction (tau2.opening)
        from tau2.opening import instruction_line, scripted_instruction_line

        line = (scripted_instruction_line if opening.get("greeting_mode") == "scripted" else instruction_line)
        system_instruction = system_instruction.rstrip() + "\n\n" + line(opening["greeting_expected"])
    setup = build_setup(
        call.section("gemini_setup") or {},
        system_instruction=system_instruction,
        tools=call.tools.agent,
        media_resolution=frames["media_resolution"] if frames_enabled else None,
        behaviors=behaviors,
        omit_empty_parameters=noarg == "omit_parameters",
    )
    if caps is not None and caps.thinking == "level":  # the thinking level is sent explicitly and kept in setup_sent.json
        setup["setup"]["model"] = f"models/{cfg.calc.live.model}"
        setup["setup"]["generationConfig"]["thinkingConfig"] = {"thinkingLevel": cfg.calc.live.reasoning_effort}
    # a local bridge model names itself in the setup, so G23 holds without editing the world's gemini_setup
    if cfg.calc.live.model in LOCAL_BRIDGE_MODELS:
        setup["setup"]["model"] = f"models/{cfg.calc.live.model}"
    return setup, chosen


def _setup_go_source(call: Any, cfg: "CalcConfig", dec: Mapping[str, Any], src: str,
                     setup: Mapping[str, Any], *, nb: bool) -> Optional[str]:
    """ADAPTER 12.1 go or no-go: the ``accepts`` key of decisions.json under which Stage 0 accepted this very
 setup, or None (no go: a billed run is refused at P6).

 ``bundle_<settings label>`` (``_nb`` for the NON_BLOCKING variant) accepts a call's setup by name. The
 setups accepted before settings existed are named by arm (``bundle_<arm>``); an arm's acceptance covers
 this call when the setup built for that arm's settings (``desktop.legacy_arms``) is byte for byte this one,
 so a setting that never reaches the agent (``sham``) shares the accepted bytes. For the NON_BLOCKING
 variant of an arm's setup, ``nonblocking_fallback_setup_accepted: true`` also gives the go.
 """
    accepts = dec.get("accepts") or {}
    if not isinstance(accepts, Mapping):
        raise CalcConfigError(f"{src}: accepts must be an object")
    suffix = "_nb" if nb else ""
    if accepts.get(f"bundle_{call.label}{suffix}") is True:
        return f"bundle_{call.label}{suffix}"
    mine = json.dumps(setup, sort_keys=True)
    for arm, settings in (call.desktop.get("legacy_arms") or {}).items():
        key = f"bundle_{arm}{suffix}"
        if not (accepts.get(key) is True or (nb and dec.get("nonblocking_fallback_setup_accepted") is True)):
            continue
        try:
            arm_call = open_call(call.world, call.scenario, dict(settings))
            theirs, _ = _build_message(arm_call, cfg, dec, src)
        except (WorldError, CalcConfigError) as e:  # an arm whose settings no longer build accepts nothing
            logger.debug(f"setup go: arm {arm} does not build ({type(e).__name__}: {e})")
            continue
        if json.dumps(theirs, sort_keys=True) == mine:
            return key if accepts.get(key) is True else "nonblocking_fallback_setup_accepted"
    return None


def compression_trigger_tokens(setup: Mapping[str, Any]) -> Optional[int]:
    """``contextWindowCompression.triggerTokens`` of a setup message, or None."""
    try:
        v = setup["setup"]["contextWindowCompression"]["triggerTokens"]
    except (KeyError, TypeError):
        return None
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _read_decisions(
    path: Optional[Union[str, Path]],
) -> tuple[dict[str, Any], Optional[Path], Optional[str]]:
    if path is None:
        return {}, None, None
    p = Path(path)
    if not p.is_file():
        logger.warning(f"decisions.json not found at {p}; using the ADAPTER 12.1 defaults")
        return {}, p, None
    raw = p.read_bytes()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise CalcConfigError(f"decisions.json at {p} is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise CalcConfigError(f"decisions.json at {p} must hold a JSON object")
    return data, p, _sha256(raw)


def _apply_decisions(
    base: Mapping[str, Any], dec: Mapping[str, Any], src: str, *, passive_video: bool = False
) -> dict[str, Any]:
    """ADAPTER 12.1 mapping onto the Section 4 fields. A key that is absent or null leaves the default.

 ``passive_video``: frames on and no perception tool, the call the 12.2 compression mitigation is for.
 """
    out = dict(base)

    def given(key: str) -> bool:
        return dec.get(key) is not None

    # 7.6: the BLOCKING / NON_BLOCKING variant
    if given("perception_behavior"):
        out["perception_behavior"] = dec["perception_behavior"]
    elif dec.get("mixed_behaviors_accepted") is False or dec.get("blocking_honoured_in_mixed_session") is False:
        out["perception_behavior"] = "NON_BLOCKING"
    _choice(out["perception_behavior"], get_args(PerceptionBehavior), "perception_behavior", src)
    if out["perception_behavior"] == "NON_BLOCKING":
        sched = dec.get("perception_scheduling") or out.get("perception_scheduling") or "INTERRUPT"
        out["perception_scheduling"] = _choice(sched, get_args(PerceptionScheduling), "perception_scheduling", src)
    else:
        out["perception_scheduling"] = None

    # 8.3 rule 10 (P10)
    if given("ack_policy"):
        out["ack_policy"] = dec["ack_policy"]
    elif dec.get("interim_ack_supported") is False:
        out["ack_policy"] = "plain"
    _choice(out["ack_policy"], get_args(AckPolicy), "ack_policy", src)

    # PV3 delivery path and F variant
    if given("delivery_path"):
        out["delivery_path"] = dec["delivery_path"]
    _choice(out["delivery_path"], get_args(DeliveryPathName), "delivery_path", src)
    if given("path_f_variant"):
        out["path_f_variant"] = dec["path_f_variant"]
    _choice(out["path_f_variant"], get_args(PathFVariant), "path_f_variant", src)

    # PV1 slot policy
    if given("perception_slot_policy"):
        out["perception_slot_policy"] = dec["perception_slot_policy"]
    _choice(out["perception_slot_policy"], get_args(SlotPolicy), "perception_slot_policy", src)

    # PV4 heartbeat, then the 12.2 mitigation for a video call without perception tools, which wins
    if given("frame_heartbeat_s"):
        hb = dec["frame_heartbeat_s"]
        if not isinstance(hb, (int, float)) or isinstance(hb, bool) or hb <= 0:
            raise CalcConfigError(f"{src}: frame_heartbeat_s={hb!r} must be a positive number")
        out["heartbeat_s"] = float(hb)
    mitigation = dec.get("arm_a_compression_mitigation")
    if mitigation not in (None, "none", "heartbeat_4s"):
        raise CalcConfigError(f"{src}: arm_a_compression_mitigation={mitigation!r} unknown")
    if passive_video and mitigation == "heartbeat_4s":
        out["heartbeat_s"] = 4.0
    out["heartbeat_s"] = float(out["heartbeat_s"])

    # PV1 / P0: the per-message override on path V images is dropped when ignored or rejected
    media = PERCEPTION_MEDIA_RESOLUTION
    if (
        dec.get("media_resolution_override_honoured") is False
        or dec.get("realtime_media_resolution_field_accepted") is False
    ):
        media = None
    out["perception_media_resolution"] = media

    out["stop_measurement_level"] = dec.get("stop_measurement_level") or "system_only"
    _choice(out["stop_measurement_level"], ("system_only", "model_and_system"), "stop_measurement_level", src)
    out["orphan_policy"] = dec.get("orphan_policy") or "drop"
    _choice(out["orphan_policy"], get_args(OrphanPolicy), "orphan_policy", src)
    return out
