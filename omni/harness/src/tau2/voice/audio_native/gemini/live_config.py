# Gemini Live model capabilities, the setup builder and the setup check for the calc wire transport (ADAPTER G3, G4, G23)
"""Model capabilities and the setup message of the calc Gemini Live transport.

ADAPTER G3 asks for ``GeminiModelCaps`` (the 3.8 row only for the pilot) and ``validate_for``. The setup a
call sends is built when the call starts (:func:`build_setup`): the world's ``gemini_setup`` section plus the
system instruction from the prompts, the function declarations from the tools (``tau2.worlds.to_gemini``)
and the media resolution from the settings. It is written to the record as ``setup_sent.json`` and sent
verbatim (G4); G23 compares the bytes sent with it.

A setup file is ``json.dumps(msg, indent=2)`` plus a newline, so :func:`encode_setup` reproduces its exact
bytes from the parsed message. :func:`load_bundle_setup` checks that round trip at load time, which is what
lets the transport inject a resumption handle and still say precisely which bytes it sent.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict

__all__ = [
    "GeminiModelCaps",
    "GEMINI_MODEL_CAPS",
    "LOCAL_BRIDGE_MODELS",
    "MEDIA_RESOLUTIONS",
    "SCHEDULING_VALUES",
    "BEHAVIOR_VALUES",
    "SETUP_FIELDS",
    "model_caps",
    "validate_for",
    "BundleSetup",
    "encode_setup",
    "build_setup",
    "load_bundle_setup",
]

# Enum spellings on the wire (R3 Sections 2.2 and 3.3; GEMINI_SETUP Section 1).
MEDIA_RESOLUTIONS: frozenset[str] = frozenset(
    {"MEDIA_RESOLUTION_LOW", "MEDIA_RESOLUTION_MEDIUM", "MEDIA_RESOLUTION_HIGH"}
)
SCHEDULING_VALUES: frozenset[str] = frozenset({"SILENT", "WHEN_IDLE", "INTERRUPT"})
BEHAVIOR_VALUES: frozenset[str] = frozenset({"BLOCKING", "NON_BLOCKING"})

# Every BidiGenerateContentSetup field the Gemini Developer API documents (R3 Section 2). Anything else
# in a setup file is a typo the server would reject with 1007 at P0, so it is refused before connecting.
SETUP_FIELDS: frozenset[str] = frozenset(
    {
        "model",
        "generationConfig",
        "systemInstruction",
        "tools",
        "realtimeInputConfig",
        "sessionResumption",
        "contextWindowCompression",
        "inputAudioTranscription",
        "outputAudioTranscription",
        "proactivity",
        "historyConfig",
        "safetySettings",
        "labels",
    }
)
# Vertex-only fields: the Developer API rejects them (R3 Section 2; GEMINI_SETUP "Deliberately absent").
_VERTEX_ONLY_SETUP_FIELDS: frozenset[str] = frozenset({"explicitVadSignal"})


class GeminiModelCaps(BaseModel):
    """What one Live model accepts and how it behaves (T2 G3 table; ADAPTER G3).

 Only the ``gemini-3.8-live`` row is defined for the pilot (ADAPTER G3). Fields:

 - ``thinking``: ``"omit"`` means a ``thinkingConfig`` is rejected (3.8 Live).
 - ``proactivity``: ``"omit"`` means the setup must not carry ``proactivity`` (always on in 3.8).
 - ``affective_dialog``: False means ``enableAffectiveDialog`` was removed from the API.
 - ``behaviors``: ``FunctionDeclaration.behavior`` values the server accepts.
 - ``send_behavior``: the behavior the server applies when a declaration omits it.
 - ``scheduling``: whether ``FunctionResponse.scheduling`` is honoured.
 - ``compression``: whether ``contextWindowCompression`` is supported (it lifts the 2 min AV cap).
 - ``idle_signal``: what marks the model idle (3.8 Live: ``turnComplete``).
 - ``video``: whether ``realtimeInput.video`` is accepted.
 """

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    thinking: Literal["omit", "level"]
    thinking_levels: tuple[str, ...] = ()
    proactivity: Literal["omit", "opt_in"]
    affective_dialog: bool
    behaviors: frozenset[str]
    send_behavior: Optional[str]
    scheduling: bool
    compression: bool
    idle_signal: Literal["turn_complete", "interaction_status"]
    video: bool
    response_modalities: frozenset[str] = frozenset({"AUDIO"})
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000


# T2 G3 table, the 3.8 row (R3 Sections 2.2 to 2.11; RV3 Section C confirms each field for 3.8).
GEMINI_MODEL_CAPS: dict[str, GeminiModelCaps] = {
    "gemini-3.8-live": GeminiModelCaps(
        model="gemini-3.8-live",
        thinking="omit",
        proactivity="omit",
        affective_dialog=False,
        behaviors=frozenset({"BLOCKING", "NON_BLOCKING"}),
        send_behavior="NON_BLOCKING",
        scheduling=True,
        compression=True,
        idle_signal="turn_complete",
        video=True,
    ),
    # Probed on the Developer API: thinkingLevel
    # MINIMAL/LOW/MEDIUM/HIGH (no budget, no XHIGH); BLOCKING declarations and FunctionResponse scheduling are rejected
    # with 1007; idle is turnComplete with interactionStatus IDLE (IN_PROGRESS = a tool call is still open).
    "gemini-4-live": GeminiModelCaps(
        model="gemini-4-live",
        thinking="level",
        thinking_levels=("MINIMAL", "LOW", "MEDIUM", "HIGH"),
        proactivity="omit",
        affective_dialog=False,
        behaviors=frozenset({"NON_BLOCKING"}),
        send_behavior="NON_BLOCKING",
        scheduling=False,
        compression=True,
        idle_signal="interaction_status",
        video=True,
    ),
}


# open models served by a local Gemini-Live-compatible bridge: the 3.8 wire contract under their own name
LOCAL_BRIDGE_MODELS: frozenset[str] = frozenset({"gander", "realtime-venus-omni", "omniflow", "duplexomni", "qwen3omni", "qwen3omni-fish", "qwen3omni-bf16-orfish", "qwen3omni-bf16-el", "gpt-live-1.1-astra-medium", "gpt-live-1-astra-medium", "gpt-realtime-2-medium", "cascade-a1-open", "cascade-a2-closed", "gpt-realtime-2.1-medium", "gpt-live-1-sol-low", "gpt-live-1-azastra-medium"})  # gpt-realtime-2.1 on Azure OpenAI through the bridge; gpt-live-1-sol-low = GPT Live with gpt-6.1-sol (effort low) as its back end


def _bare_model(model: str) -> str:
    return model[len("models/") :] if model.startswith("models/") else model


def model_caps(model: str) -> GeminiModelCaps:
    """Capabilities of ``model`` (with or without the ``models/`` prefix).

 Exact match only: ``gemini-3.8-live-extended-thinking`` has different rules (no BLOCKING, no
 scheduling, thinking levels) and must never fall back to the 3.8 row by prefix.

 Raises:
 ValueError: the model has no capability row.
 """
    bare = _bare_model(model)
    if bare in LOCAL_BRIDGE_MODELS:  # the bridge accepts what 3.8 accepts
        return GEMINI_MODEL_CAPS["gemini-3.8-live"].model_copy(update={"model": bare})
    try:
        return GEMINI_MODEL_CAPS[bare]
    except KeyError:
        raise ValueError(
            f"no Gemini Live capability row for model {model!r}; known: {sorted(GEMINI_MODEL_CAPS)}"
        ) from None


def validate_for(
    setup_msg: Mapping[str, Any],
    caps: GeminiModelCaps,
    *,
    expected_model: Optional[str] = None,
    video_enabled: Optional[bool] = None,
) -> None:
    """Check a full setup message (``{"setup": {...}}``) against ``caps``; raise on any problem.

 Collects every problem and raises one ``ValueError`` listing them. Checks:

 - envelope: exactly the ``setup`` key (a client message carries exactly one field);
 - ``setup.model`` is ``models/<caps.model>`` and, when given, ``models/<expected_model>`` (G23:
 the config model and the setup files must agree);
 - only documented setup fields, no Vertex-only ones (``explicitVadSignal``,
 ``sessionResumption.transparent``);
 - ``responseModalities`` within the model's, ``mediaResolution`` a known enum value;
 - no ``thinkingConfig``, ``proactivity`` or ``enableAffectiveDialog`` where the model rejects them
 (the three 3.8 rejections the stock provider hits, T2 D1, D2);
 - every function declaration named, names unique, ``behavior`` accepted by the model, and not both
 ``parametersJsonSchema`` and ``parameters`` (mutually exclusive, R3 Section 2.4);
 - automatic activity detection on (the adapter streams audio and never sends activityStart/End);
 - with ``video_enabled``: the model takes video and ``contextWindowCompression.triggerTokens`` is
 set (without it audio plus video sessions end after 2 minutes, R3 Section 5).
 """
    problems: list[str] = []
    if not isinstance(setup_msg, Mapping) or set(setup_msg) != {"setup"}:
        keys = (
            sorted(setup_msg)
            if isinstance(setup_msg, Mapping)
            else type(setup_msg).__name__
        )
        raise ValueError(
            f"setup message must be exactly {{'setup': {{...}}}}, got keys {keys}"
        )
    setup = setup_msg["setup"]
    if not isinstance(setup, Mapping):
        raise ValueError("setup message field 'setup' must be an object")

    model = setup.get("model")
    want = f"models/{caps.model}"
    if model != want:
        problems.append(f"setup.model is {model!r}, the capability row is for {want!r}")
    if expected_model is not None and model != f"models/{_bare_model(expected_model)}":
        problems.append(
            f"setup.model {model!r} differs from the configured model {expected_model!r} (G23)"
        )

    unknown = sorted(set(setup) - SETUP_FIELDS - _VERTEX_ONLY_SETUP_FIELDS)
    if unknown:
        problems.append(f"undocumented setup fields {unknown}")
    vertex = sorted(set(setup) & _VERTEX_ONLY_SETUP_FIELDS)
    if vertex:
        problems.append(
            f"Vertex-only setup fields {vertex} are rejected by the Developer API"
        )
    resumption = setup.get("sessionResumption")
    if isinstance(resumption, Mapping) and "transparent" in resumption:
        problems.append("sessionResumption.transparent is Vertex-only")

    gen = setup.get("generationConfig") or {}
    modalities = gen.get("responseModalities")
    if not modalities or not set(modalities) <= caps.response_modalities:
        problems.append(
            f"generationConfig.responseModalities {modalities!r} not within {sorted(caps.response_modalities)}"
        )
    media = gen.get("mediaResolution")
    if media is not None and media not in MEDIA_RESOLUTIONS:
        problems.append(
            f"generationConfig.mediaResolution {media!r} is not a known value"
        )
    if "thinkingConfig" in gen and caps.thinking == "omit":
        problems.append(f"thinkingConfig is not supported for {caps.model}")
    if caps.thinking == "level":  # the level is sent explicitly and is the only thinking field
        tc = gen.get("thinkingConfig") or {}
        if tc.get("thinkingLevel") not in caps.thinking_levels:
            problems.append(f"{caps.model} needs generationConfig.thinkingConfig.thinkingLevel in {list(caps.thinking_levels)}, got {tc.get('thinkingLevel')!r}")
        if "thinkingBudget" in tc:
            problems.append(f"thinkingBudget is rejected by {caps.model}; use thinkingLevel")
    if "enableAffectiveDialog" in gen and not caps.affective_dialog:
        problems.append(f"enableAffectiveDialog was removed for {caps.model}")
    if "proactivity" in setup and caps.proactivity == "omit":
        problems.append(f"proactivity must be omitted for {caps.model}")

    seen: set[str] = set()
    for tool in setup.get("tools") or []:
        for decl in (tool or {}).get("functionDeclarations") or []:
            name = decl.get("name")
            if not name:
                problems.append("a function declaration has no name")
                continue
            if name in seen:
                problems.append(f"function {name!r} is declared twice")
            seen.add(name)
            behavior = decl.get("behavior")
            if behavior is not None and behavior not in caps.behaviors:
                problems.append(
                    f"function {name!r} behavior {behavior!r} not accepted by {caps.model}"
                )
            if "parametersJsonSchema" in decl and "parameters" in decl:
                problems.append(
                    f"function {name!r} has both parametersJsonSchema and parameters"
                )

    aad = (setup.get("realtimeInputConfig") or {}).get(
        "automaticActivityDetection"
    ) or {}
    if aad.get("disabled") is True:
        problems.append(
            "automaticActivityDetection.disabled is true; the calc adapter streams audio and never "
            "sends activityStart or activityEnd"
        )

    if video_enabled:
        if not caps.video:
            problems.append(f"{caps.model} does not accept video")
        compression = setup.get("contextWindowCompression") or {}
        if not caps.compression or not compression.get("triggerTokens"):
            problems.append(
                "video needs contextWindowCompression.triggerTokens (audio plus video sessions are "
                "capped at 2 minutes without it)"
            )

    if problems:
        raise ValueError(f"setup does not fit {caps.model}: " + "; ".join(problems))


def encode_setup(setup_msg: Mapping[str, Any]) -> bytes:
    """The exact bytes ``emit-setup`` writes for a setup message: ``json.dumps(indent=2)`` plus a newline."""
    return (json.dumps(setup_msg, indent=2) + "\n").encode("utf-8")


def build_setup(
    base: Mapping[str, Any],
    *,
    system_instruction: str,
    tools: list[dict[str, Any]],
    media_resolution: Optional[str],
    behaviors: Optional[Mapping[str, str]] = None,
    omit_empty_parameters: bool = True,
) -> dict[str, Any]:
    """The setup message of one call: ``{"setup": {...}}``.

 ``base`` is the world's ``gemini_setup`` section (model, generation, realtime input, transcription,
 compression and resumption fields); ``tools`` the call's agent tools in the neutral format; ``media_resolution``
 LOW, MEDIUM, HIGH or None (no video); ``behaviors`` overrides a tool's behavior (the probe-chosen
 NON_BLOCKING perception variant). ``omit_empty_parameters`` leaves out the schema of a tool without inputs,
 the declaration the Stage 0 probes accepted (``decisions.json`` ``noarg_declaration``).
 """
    from tau2.worlds.tools import to_gemini

    base = copy.deepcopy(dict(base))
    setup: dict[str, Any] = {"model": base.pop("model")}
    gen = dict(base.pop("generationConfig", None) or {})
    gen.pop("mediaResolution", None)
    if media_resolution:
        gen["mediaResolution"] = f"MEDIA_RESOLUTION_{media_resolution}"
    setup["generationConfig"] = gen
    setup["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    decls = to_gemini(tools)[0]["functionDeclarations"] if tools else []
    for d in decls:
        if behaviors and d["name"] in behaviors:
            d["behavior"] = behaviors[d["name"]]
        schema = d.get("parametersJsonSchema") or {}
        if omit_empty_parameters and not schema.get("properties"):
            d.pop("parametersJsonSchema", None)
    if decls:
        setup["tools"] = [{"functionDeclarations": decls}]
    for key in ("systemInstruction", "tools"):
        base.pop(key, None)
    setup.update(base)
    return {"setup": setup}


@dataclass(frozen=True)
class BundleSetup:
    """One setup message, kept as the exact bytes sent (G4, G23).

 ``raw`` is the file content; ``sha256`` its hash; ``message`` a fresh deep copy of the parsed
 message, so no caller can mutate the shared one.
 """

    path: Path
    raw: bytes
    sha256: str
    _message: Mapping[str, Any]

    def message(self) -> dict[str, Any]:
        return copy.deepcopy(dict(self._message))

    @property
    def model(self) -> str:
        return str(self._message["setup"].get("model", ""))

    def declarations(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tool in self._message["setup"].get("tools") or []:
            out.extend(copy.deepcopy((tool or {}).get("functionDeclarations") or []))
        return out

    def tool_names(self) -> frozenset[str]:
        return frozenset(d["name"] for d in self.declarations())

    def behaviors(self) -> dict[str, Optional[str]]:
        """``name -> behavior`` as declared (None where a declaration omits it)."""
        return {d["name"]: d.get("behavior") for d in self.declarations()}

    @classmethod
    def from_message(cls, msg: Mapping[str, Any], path: Path) -> "BundleSetup":
        """A built setup; ``path`` names where its bytes are kept (the record's ``setup_sent.json``)."""
        raw = encode_setup(msg)
        return cls(path=Path(path), raw=raw, sha256=hashlib.sha256(raw).hexdigest(), _message=copy.deepcopy(dict(msg)))

    def bytes_for(self, resumption_handle: Optional[str] = None) -> bytes:
        """The setup bytes to send: the file itself, or with ``sessionResumption.handle`` injected."""
        if resumption_handle is None:
            return self.raw
        msg = self.message()
        msg["setup"]["sessionResumption"] = {"handle": resumption_handle}
        return encode_setup(msg)


def load_bundle_setup(path: str | Path) -> BundleSetup:
    """Read a setup file and check that re-encoding it reproduces its bytes exactly.

 Raises:
 FileNotFoundError: no such file.
 ValueError: not JSON, not a ``{"setup": {...}}`` message, or not in the ``emit-setup``
 encoding (the transport could then not prove which bytes it sent).
 """
    p = Path(path)
    raw = p.read_bytes()
    try:
        msg = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{p} is not a JSON setup message: {e}") from e
    if (
        not isinstance(msg, dict)
        or set(msg) != {"setup"}
        or not isinstance(msg["setup"], dict)
    ):
        raise ValueError(f"{p} is not a {{'setup': {{...}}}} message")
    if encode_setup(msg) != raw:
        raise ValueError(
            f"{p} is not in the setup encoding (json.dumps indent=2 plus newline); build it with "
            "build_setup and encode_setup instead of editing it by hand"
        )
    return BundleSetup(
        path=p.resolve(), raw=raw, sha256=hashlib.sha256(raw).hexdigest(), _message=msg
    )
