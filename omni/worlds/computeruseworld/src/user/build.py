# build_user, the ComputerUseWorld user half of the desktop builder (world.yaml desktop.user.builder)
"""Assemble one call's ``CuwScreenUser`` from a ``UserBuildContext`` (``tau2.desktop.user``). Generalized from
SheetsWorld's ``sheetsworld.user.build``; what differs:

- the user's plan comes from the scenario (``UserPlan.from_scenario(call.scenario_doc)``), not from a seed table and
 a plot: no ``seed_slots``, ``sham_flags``, plot or distractor id is read (the harness may still pass them);
- her tools are the world's user tools composed for the scenario (``plan.user_tools``): ``point_at`` lists the
 scenario's point targets, ``focus_window`` its windows, each left out when the scenario gives it nothing to do.

Called by the harness's desktop builder (stage the owner) through ``world.yaml`` ``desktop.user.builder:
user.build:build_user``. Nothing here calls a model or a TTS: the speech inserts render at harness P5 (``setup``),
the lines during the call. Sources of each setting are as in SheetsWorld: ``screen_user`` (models, pop-up timing,
frames, prices, failure rules), the call's prompts and user tools, Tau Voice's ``AudioNativeConfig`` thresholds and
speech complexity preset, and the runtime config's ``user`` section (persona voice, TTS provider, model and output).
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Mapping, MutableMapping
from pathlib import Path
from typing import Any, Optional

from computeruseworld.user.plan import UserPlan, user_tools
from computeruseworld.user.screen_user import CHUNK_SIZE, IMPL_NAME, CuwScreenUser, UserPrompts
from computeruseworld.user.settings import PROVIDER_ENV, CuwUserSettings, model_provider, settings_from_call

FULL_DUPLEX_SETTING = "full_duplex_user"  # the call setting (prompts.compose.FULL_DUPLEX_SETTING, scoring.calllog)
# The spell_names call setting (reviewer agents standing in for the maintainers; harness/docs/prompts/
# PROMPT_REVIEW_AGENDA.md): a diagnostic variant, off by default. When it is on in a voice or audio_visual call and the
# scenario lists screen_user.names.words, the user guidelines' names bullet (NAMES_DEFAULT_LINE, in the world
# guidelines of both modes) is swapped for NAMES_SPELL_LINE with the words filled in. Text calls skip it (typed names
# are exact); every swap or skip is logged in the manifest's user_system_sent.changes. A run with it on removes the
# catching-names skill (CVA1): it is never pooled with default runs and never used to pass a screening gate.
SPELL_NAMES_SETTING = "spell_names"
# [lab_duplex] the agent opens the call (screen_user.opening agent, tau2.opening; the harness user
# prompt's opening bullet is swapped for AGENT_OPENS_USER_LINE, and the swap is logged in user_system_sent.changes
from tau2.opening import AGENT_OPENS_USER_LINE, USER_OPENS_LINE  # noqa: E402  (one copy of both bullets, in tau2.opening)
NAMES_DEFAULT_LINE = ("- Say the names of people, places and files as you normally would, without spelling them. If "
                      "the agent asks how a name is spelled, or says a name back to you differently from yours, spell "
                      "it once, letter by letter.")
NAMES_SPELL_LINE = ("- These names are easy to mishear: {words}. The first time you say one of them, say it and then "
                    "spell it once, letter by letter. Say any other name as you normally would, and spell it only if "
                    "the agent asks how it is spelled or says it back to you differently from yours.")

__all__ = ["build_user", "user_prompts", "plan_of_call", "turn_taking_ticks", "check_credentials", "info_user_fields",
           "filter_inserts", "call_system_prompt", "full_duplex_of_call", "spell_names_prompt", "SPELL_NAMES_SETTING",
           "NAMES_DEFAULT_LINE", "NAMES_SPELL_LINE"]

_SCENARIO = re.compile(r"<scenario>\n(.*)\n</scenario>", re.S)

# silence policy: the shared rule's instruction for the user simulator (the maintainers approved the
# text), as one bullet right after the world guidelines' "reply with an empty message" bullet. The words:
# the other side is "the agent" and she watches "your screen" (as this world's prompts say), and she waits with an
# empty message (this world's way of staying silent).
from tau2.user import silence as _silence  # noqa: E402

SILENCE_WAIT_LINE = ("- While the agent is working on your request, or whenever you have nothing new to say, reply with an "
                     "empty message: no words and no tool call.")
SILENCE_LINE = "- " + _silence.user_instruction(agent="the agent", scene="your screen",
                                                example="Hello? Are you still there?",
                                                wait="reply with an empty message")


def silence_prompt(call: Any, system: str) -> tuple[str, list[str]]:
    """The user's system prompt with ``SILENCE_LINE`` after ``SILENCE_WAIT_LINE`` (else at the end of the "Handling
 Agent Silence" section, else at the end), and a note of where it went."""
    if SILENCE_LINE in system:
        return system, []
    if system.count(SILENCE_WAIT_LINE) == 1:
        return (system.replace(SILENCE_WAIT_LINE, SILENCE_WAIT_LINE + "\n" + SILENCE_LINE),
                ["silence policy 2026-11-09: the silence notes bullet after the empty-message bullet"])
    head = "## Handling Agent Silence"
    i = system.find(head)
    if i >= 0:
        j = system.find("\n## ", i + len(head))
        j = len(system) if j < 0 else j
        block = system[:j].rstrip("\n")
        return (block + "\n" + SILENCE_LINE + "\n" + system[j:],
                ["silence policy 2026-11-09: the silence notes bullet at the end of Handling Agent Silence"])
    return system.rstrip("\n") + "\n" + SILENCE_LINE + "\n", ["silence policy 2026-11-09: the silence notes bullet at the end"]


def _config_error(msg: str) -> Exception:
    try:
        from tau2.domains.calc.errors import CalcConfigError

        return CalcConfigError(msg)
    except ImportError:  # pragma: no cover - the harness is always there in a call
        return ValueError(msg)


def check_credentials(settings: Any, env: Optional[MutableMapping[str, str]] = None) -> dict[str, Any]:
    """The variables each configured model's provider needs, by name only (SheetsWorld code review U2).

 Raises:
 CalcConfigError: a needed variable is missing (before any socket opens).
 """
    from tau2.worlds import load_api_key

    env = os.environ if env is None else env
    out: dict[str, Any] = {}
    for model in dict.fromkeys((settings.llm.model, settings.decision_llm.model)):
        prov = model_provider(model)
        entry = out.setdefault(prov, {"models": [], "env": {}})
        entry["models"].append(model)
        if prov == "openrouter" and "key_file" not in entry:
            entry["key_file"] = load_api_key(settings.key_file, settings.key_name, env=env)
        for name in PROVIDER_ENV.get(prov, ()):
            entry["env"][name] = "set" if env.get(name) else "missing"
        if prov not in PROVIDER_ENV:
            entry["unchecked"] = True
    missing = [f"{p}: {n}" for p, e in out.items() for n, v in e["env"].items() if v == "missing"]
    if missing:
        raise _config_error("screen user credentials missing (names only): " + "; ".join(missing))
    return out


def _check_prices(settings: Any) -> dict[str, Any]:
    used = {}
    for model in dict.fromkeys((settings.llm.model, settings.decision_llm.model)):
        pr = settings.price_of(model)
        if pr is None:
            raise _config_error(f"screen_user.prices has no entry for the configured model {model!r}")
        used[model] = pr.model_dump()
    return used


def turn_taking_ticks(run_config: Any, tick_s: float) -> dict[str, Any]:
    """Tau Voice's thresholds in ticks, from the run's ``audio_native_config`` when its tick equals the runtime's
 tick, else from ``AudioNativeConfig`` defaults (as SheetsWorld)."""
    from tau2.data_model.simulation import AudioNativeConfig

    anc = getattr(run_config, "audio_native_config", None)
    if anc is None or abs(float(anc.tick_duration_seconds) - float(tick_s)) > 1e-9:
        anc = AudioNativeConfig(tick_duration_seconds=float(tick_s))
    return {
        "wait_to_respond_threshold_other": anc.wait_to_respond_threshold_other_ticks,
        "wait_to_respond_threshold_self": anc.wait_to_respond_threshold_self_ticks,
        "yield_threshold_when_interrupted": anc.yield_threshold_when_interrupted_ticks,
        "yield_threshold_when_interrupting": anc.yield_threshold_when_interrupting_ticks,
        "interruption_check_interval": anc.interruption_check_interval_ticks,
        "integration_ticks": anc.integration_ticks,
        "silence_annotation_threshold_ticks": anc.silence_annotation_threshold_ticks,
        "backchannel_max_threshold": anc.backchannel_max_threshold_ticks,
        "backchannel_poisson_rate": anc.backchannel_poisson_rate,
        "tick_duration_seconds": float(anc.tick_duration_seconds),
    }


def _voice_settings_obj(values: dict) -> Any:
    try:
        from elevenlabs.types import VoiceSettings as ElevenLabsVoiceSettings

        return ElevenLabsVoiceSettings(**values)
    except Exception:  # noqa: BLE001 - the SDK is absent in some test environments
        return dict(values)


def _insert_key(text: str) -> str:
    """An insert's words for matching (``".[cough][cough]"`` -> ``"cough cough"``, ``"Not now."`` -> ``"not now"``)."""
    return " ".join(re.findall(r"[a-z']+", str(text).lower()))


def filter_inserts(speech_config: Any, settings: CuwUserSettings) -> Any:
    """Tau Voice's speech effects config with the world's insert settings applied (``screen_user.speech_inserts``).

 ``speech_inserts_enabled: false`` turns every insert off (SheetsWorld's switch). Otherwise ``vocal_tics`` and
 ``non_directed_phrases`` switch each kind off, and ``exclude`` drops single phrases or tics; a kind left with
 nothing is switched off. With every key set to keep (``vocal_tics`` and ``non_directed_phrases`` true, nothing
 excluded) the config is returned unchanged, so the call is Tau Voice's; this world's defaults drop the phrases
 (``settings.InsertsCfg``). Where a tic goes inside a line is the user's (``tics_in_requests``)."""
    if not settings.speech_inserts_enabled:
        return speech_config.model_copy(
            update={"enable_vocal_tics": False, "enable_non_directed_phrases": False, "speech_insert_events_per_minute": 0.0}
        )
    ins = settings.speech_inserts
    drop = {_insert_key(x) for x in ins.exclude}
    tics = [i for i in speech_config.vocal_tics if _insert_key(i.text) not in drop]
    phrases = [i for i in speech_config.non_directed_phrases if _insert_key(i.text) not in drop]
    update: dict[str, Any] = {}
    if len(tics) != len(speech_config.vocal_tics):
        update["vocal_tics"] = tics
    if len(phrases) != len(speech_config.non_directed_phrases):
        update["non_directed_phrases"] = phrases
    if speech_config.enable_vocal_tics and (not ins.vocal_tics or not tics):
        update["enable_vocal_tics"] = False
    if speech_config.enable_non_directed_phrases and (not ins.non_directed_phrases or not phrases):
        update["enable_non_directed_phrases"] = False
    return speech_config.model_copy(update=update) if update else speech_config


def full_duplex_of_call(call: Any) -> bool:
    """Whether the call's user can talk over the agent: the setting ``full_duplex_user`` (the one scorer reads
 from the record and composer reads); off when the call does not set it."""
    settings = getattr(call, "settings", None) or {}
    return bool(settings.get(FULL_DUPLEX_SETTING, False)) if isinstance(settings, Mapping) else False


def plan_of_call(call: Any) -> UserPlan:
    """The user's plan of the call's scenario, with the asides this call's user gets (``full_duplex_of_call``)."""
    if call.scenario is None:
        raise _config_error(f"{call.name}: the screen user needs a scenario")
    return UserPlan.from_scenario(call.scenario_doc, world_root=call.root, full_duplex_user=full_duplex_of_call(call))


def call_system_prompt(call: Any, user_system: str) -> tuple[str, list[str]]:
    """The user's system prompt for this call's user: a half-duplex user
 gets no F2 line and the F1 line as a correction in its next turn. Unchanged when the harness already sent this
 call's values (the ``world.user_values`` hook) or the user is full-duplex. Returns the text and notes of
 what changed (empty when nothing did).

 Raises:
 CalcConfigError: the composer refuses the scenario (an F1 line it cannot rewrite, a line found twice).
 """
    from computeruseworld.prompts.compose import AUDIO_VISUAL, call_user_system, call_values

    fd = full_duplex_of_call(call)
    doc = call.scenario_doc
    mode = getattr(call, "mode", None) or AUDIO_VISUAL
    try:
        text = call_user_system(user_system, doc, mode, full_duplex_user=fd)
        values = ((doc.get("user_prompt") or {}).get(mode) if isinstance(doc.get("user_prompt"), Mapping) else None)
        notes = call_values(doc, values, full_duplex_user=fd, mode=mode)[1] if isinstance(values, Mapping) else []
    except ValueError as e:
        raise _config_error(f"{call.name}: the user prompt for this call's user cannot be composed: {e}") from None
    return text, (list(notes) if text != user_system else [])


def spell_names_prompt(call: Any, system: str, words: tuple[str, ...]) -> tuple[str, list[str]]:
    """The user's system prompt with the spell_names variant applied, and a note of what was done (empty when the
 setting is off). Applied only in a voice or audio_visual call; a text call (the call's cache holds
 ``channel: text``, set by the harness's text runner) is skipped and the skip is noted.

 Raises:
 CalcConfigError: the setting is on but the prompt does not hold the names bullet exactly once.
 """
    settings = getattr(call, "settings", None) or {}
    if not bool(settings.get(SPELL_NAMES_SETTING)):
        return system, []
    if (getattr(call, "_cache", None) or {}).get("channel") == "text":
        return system, [f"{SPELL_NAMES_SETTING} on: skipped in a text call (typed names are exact)"]
    if not words:
        return system, [f"{SPELL_NAMES_SETTING} on, but screen_user.names.words is empty: nothing is spelled"]
    n = system.count(NAMES_DEFAULT_LINE)
    if n != 1:
        raise _config_error(f"{getattr(call, 'name', 'call')}: {SPELL_NAMES_SETTING} is on but the user prompt holds "
                            f"the names bullet {n} times (expected once)")
    line = NAMES_SPELL_LINE.format(words=", ".join(str(w) for w in words))
    return system.replace(NAMES_DEFAULT_LINE, line), [f"{SPELL_NAMES_SETTING} on: the names bullet spells "
                                                      f"{list(words)}"]


def opening_prompt(call: Any, system: str, settings: CuwUserSettings) -> tuple[str, list[str]]:
    """[lab_duplex] The user's system prompt with the agent-opens bullet when ``screen_user.opening`` is ``agent``,
 and a note of the swap (unchanged, no note, with ``user``).

 Raises:
 CalcConfigError: opening is ``agent`` but the prompt does not hold the opening bullet exactly once.
 """
    if settings.opening != "agent":
        return system, []
    n = system.count(USER_OPENS_LINE)
    if n != 1:
        raise _config_error(f"{getattr(call, 'name', 'call')}: screen_user.opening is agent but the user prompt holds "
                            f"the opening bullet {n} times (expected once)")
    return system.replace(USER_OPENS_LINE, AGENT_OPENS_USER_LINE), ["opening agent: the opening bullet says the agent "
                                                                    "greets first and she answers with her first request"]


def user_prompts(call: Any, settings: CuwUserSettings, plan: Optional[UserPlan] = None) -> UserPrompts:
    """The texts and tools the user sends, from the call's prompts and user tools (composed for the scenario)."""
    from tau2.worlds import to_openai_chat

    p = call.prompts
    if p.user_system is None:
        raise _config_error(f"{call.name}: scenario {call.scenario!r} has no user prompt for mode {call.mode!r}")
    plan = plan if plan is not None else plan_of_call(call)
    system, call_changes = call_system_prompt(call, p.user_system)
    system, spell_notes = spell_names_prompt(call, system, tuple(settings.names.words))
    system, opening_notes = opening_prompt(call, system, settings)
    system, silence_notes = silence_prompt(call, system)  # silence policy: the shared bullet
    call_changes = list(call_changes) + spell_notes + opening_notes + silence_notes
    m = _SCENARIO.search(system)
    tools = user_tools(list(call.tools.user), plan, focus_enabled=bool(settings.focus.enabled))
    targets: tuple[str, ...] = ()
    windows: tuple[str, ...] = ()
    for t in tools:
        props = (t.get("parameters") or {}).get("properties") or {}
        if t["name"] == "point_at":
            targets = tuple(props.get("target", {}).get("enum") or ())
        elif t["name"] == "focus_window":
            windows = tuple(props.get("window", {}).get("enum") or ())
    backchannel = p.backchannel_continuer if settings.backchannel_prompt == "continuer" else p.backchannel_acknowledgement
    for name, template in (("interruption", p.interruption), ("backchannel", backchannel)):
        try:
            template.format(conversation_history="")
        except (KeyError, IndexError, ValueError) as e:
            raise ValueError(f"decision prompt {name} cannot be filled by str.format: {e!r}") from None
    return UserPrompts(
        system_prompt=system,
        instructions=m.group(1) if m else "",
        tools=tuple(to_openai_chat(tools)),
        tool_names=tuple(t["name"] for t in tools),
        point_at_targets=targets,
        interruption=p.interruption,
        backchannel=backchannel,
        backchannel_kind=settings.backchannel_prompt,
        role_reminder=p.reminder.strip(),
        manifest={**p.manifest(), "user_tools": {f: n for f, n in call.tools.sources.items() if "/user/" in f},
                  # the system prompt this call's user gets, and what changed
                  "user_system_sent": {"sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
                                       "full_duplex_user": full_duplex_of_call(call),
                                       "changes": call_changes}},
        window_labels=windows,
        stop_condition=_stop_condition(call),
    )


def _stop_condition(call: Any) -> str:
    """The scenario's own stop line (user_prompt.<mode>.stop), which the stop gate checks a STOP against."""
    from computeruseworld.prompts.compose import AUDIO_VISUAL

    doc = getattr(call, "scenario_doc", None) or {}
    up = doc.get("user_prompt") if isinstance(doc, Mapping) else None
    values = up.get(getattr(call, "mode", None) or AUDIO_VISUAL) if isinstance(up, Mapping) else None
    stop = values.get("stop") if isinstance(values, Mapping) else None
    return str(stop).strip() if stop else ""


def voice_background_rows(call: Any) -> list:
    """2026-11-08 voice policy: the spoken sounds this call can play, as manifest rows with their voices: the
 scenario's ``noises`` (looked up by asset in data/media/library/audio/noise/noise.json) and, when the lab sound
 scene is on with bystanders, the bystander bank lines of the roles it plays."""
    import json as _json
    import os as _os

    root = Path(getattr(call, "root", None) or Path(__file__).resolve().parents[2])
    try:
        lib = {r["file"]: r for r in _json.loads((root / "data/media/library/audio/noise/noise.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        lib = {}
    rows = []
    for n in ((getattr(call, "scenario_doc", None) or {}).get("noises") or []):
        if not isinstance(n, dict):
            continue
        r = lib.get(str(n.get("asset")))
        if r is None:
            # a noise not in the library: spoken if the scenario lists words; its voices are then unknown (refused)
            rows.append({"id": n.get("id"), "file": n.get("asset"), "words": n.get("words")})
        else:
            rows.append({**r, "id": n.get("id"), "library_id": r.get("id")})
    if _os.environ.get("LAB_SOUND") == "1" and _os.environ.get("LAB_BYSTANDERS", "tv") != "off":
        rows.append({"id": "lab_bystanders", "speech": True,
                     "by_gender": _bystander_versions(getattr(call, "name", "computeruseworld"))})
    if _os.environ.get("LAB_SOUND") == "1" and _os.environ.get("LAB_LIVE_BYSTANDER", "off") == "on":
        # the live bystander speaks with bystanders/live.py VOICES (Sarah, a persona voice) until it takes a pool voice
        rows.append({"id": "live_bystander", "speech": True, "by_gender": {}})
    return rows


def _bystander_versions(world: str) -> dict:
    """The lab bystander bank's voices per version (harness/duplex_user/sound/bystanders/rendered/<world>)."""
    import json as _json

    from tau2.worlds import HARNESS_ROOT

    base = Path(HARNESS_ROOT) / "duplex_user" / "sound" / "bystanders" / "rendered" / world
    try:
        man = _json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for g, ver in (man.get("versions") or {}).items():
        out[g] = {"file": str(base / ver.get("dir", g)), "voices": list(ver.get("voices") or [])}
    return out


def voice_preflight(call: Any, ucfg: Any, ctx: Any, *, lab: bool = False) -> Any:
    """Voice policy: ``tau2.user.voices.preflight`` for this call (the persona from
 ``$DWO_USER_PERSONA`` or ``calc.user.user_persona``, default jessica; every spoken sound it can play checked), the
 plan written to ``<calc_dir>/voices.json``. A config that still sets ``persona_voice`` is refused."""
    from tau2.user import voices as _voices

    plan = _voices.preflight(getattr(call, "name", "computeruseworld"), config_persona=getattr(ucfg, "user_persona", None),
                             world_root=getattr(call, "root", None), background=voice_background_rows(call),
                             record_dir=ctx.calc_dir, legacy_ok=True)
    if plan.legacy is None and getattr(ucfg, "persona_voice", None):
        raise _config_error(f"voice policy: calc.user.persona_voice ({ucfg.persona_voice!r}) names a voice; remove it "
                            "(the voice comes from tau2.user.voices; pass a persona name with calc.user.user_persona)")
    return plan


def build_user(
    ctx: Any,
    *,
    settings_overrides: Optional[Mapping[str, Any]] = None,
    env: Optional[MutableMapping[str, str]] = None,
    line_llm: Optional[Callable[..., Any]] = None,
    decision_llm: Optional[Callable[..., Any]] = None,
    tts_backend: Any = None,
    inserts_backend: Any = None,
) -> CuwScreenUser:
    """Build the ComputerUseWorld user from a ``tau2.desktop.user.UserBuildContext``.

 Args:
 ctx: the call (prompts, user tools, ``screen_user`` section, scenario), the runtime config (its ``calc.user``
 persona voice and TTS, ``calc.run.tick_s``), the derived seeds, the run config (turn-taking thresholds),
 the record directory (line requests to ``user_prompts.jsonl``, decisions to ``user_decisions.jsonl``) and
 the offline stack (its fakes replace the models and the TTS; no key is loaded offline).
 settings_overrides: merged over ``screen_user`` (tests and the offline smoke).
 line_llm, decision_llm, tts_backend, inserts_backend: explicit fakes (tests).
 """
    from tau2.data_model.voice import ElevenLabsTTSConfig, SynthesisConfig, VoiceSettings
    from tau2.desktop.tts import ElevenLabsTTSBackend, FishLocalTTSBackend
    from tau2.user_simulation_voice_presets import sample_voice_config

    cfg, call, offline = ctx.cfg, ctx.call, ctx.offline
    c = cfg.calc
    ucfg = c.user
    if ucfg.tts.output != "pcm_16000":
        raise _config_error("the screen user's TTS output must be pcm_16000")
    # the lab user (listening layer, backchannels, fillers, cut-ins) is the default; LAB_DUPLEX_USER=0 runs the plain user
    import os as _os

    settings_overrides = dict(settings_overrides or {})
    lab = bool(settings_overrides.pop("lab_duplex", False)) or _os.environ.get("LAB_DUPLEX_USER", "1") != "0"
    settings = settings_from_call(call, settings_overrides or None)
    if settings.telephony_enabled:
        raise _config_error("the screen user is a 16 kHz screen-share call: screen_user.telephony_enabled must be false")
    tick_s = float(c.run.tick_s)
    if abs(tick_s * 16000 - CHUNK_SIZE) > 1e-6:
        raise _config_error(f"run.tick_s {tick_s} does not give {CHUNK_SIZE}-sample chunks at 16 kHz")
    plan = plan_of_call(call)
    prompts = user_prompts(call, settings, plan)
    if lab:
        # the scenario's noises the user turns on (trigger: user, e.g. the TV) join her play_sound tool
        user_noises = [str(n.get("id")) for n in ((getattr(call, "scenario_doc", None) or {}).get("noises") or [])
                       if isinstance(n, dict) and n.get("trigger") == "user"]
        prompts = _lab_prompts(prompts, scenario=getattr(call, "scenario", None), call_world=getattr(call, "name", "computeruseworld"),
                               user_noises=user_noises)
    prices_used = _check_prices(settings)

    if offline is not None or line_llm is not None:
        key_status: Any = "not_needed"
    else:
        key_status = check_credentials(settings, env)

    if offline is not None:
        line_llm = line_llm or getattr(offline, "tauvoice_llm", lambda _cfg: None)(cfg)
        decision_llm = decision_llm or getattr(offline, "tauvoice_decision_llm", lambda _cfg: None)(cfg)
        tts_backend = tts_backend or offline.tts_backend(cfg)
        inserts_backend = inserts_backend or tts_backend
        if line_llm is None or decision_llm is None:
            raise _config_error("the offline stack has no tauvoice_llm / tauvoice_decision_llm for the screen user")
    if tts_backend is None:
        if ucfg.tts.provider == "fish_local":
            fl = ucfg.tts.fish_local
            tts_backend = FishLocalTTSBackend(
                fl.base_url, voices_dir=fl.voices_dir, stream=fl.stream, timeout_s=fl.timeout_s,
                temperature=fl.temperature, top_p=fl.top_p, top_k=fl.top_k,
            )
            ok, detail = tts_backend.health()
            if not ok:
                raise _config_error(f"Fish TTS server {fl.base_url}/health: {detail}; start it with fish_drama3/serve.sh")
            # the out-of-turn inserts (backchannels) are voiced by the same local Fish voice, not ElevenLabs
            inserts_backend = inserts_backend or tts_backend
        else:
            tts_backend = ElevenLabsTTSBackend()

    live_tts = isinstance(tts_backend, ElevenLabsTTSBackend) or inserts_backend is None
    # voice policy: the voice comes only from tau2.user.voices, after its preflight (fail closed)
    vplan = voice_preflight(call, ucfg, ctx, lab=lab)
    persona_name = vplan.persona
    voice_id = vplan.user_voice_id if live_tts else f"offline-{persona_name}"
    if isinstance(tts_backend, FishLocalTTSBackend) and vplan.legacy is None:
        raise _config_error("voice policy: the user speaks with a stock ElevenLabs persona voice; user.tts.provider "
                            "fish_local is not allowed (tau2.user.voices)")
    line_voice_id = ucfg.tts.fish_local.voice if isinstance(tts_backend, FishLocalTTSBackend) else voice_id
    vs = dict(settings.tts.voice_settings)
    tts_config = ElevenLabsTTSConfig(model_id=ucfg.tts.model, voice_id=line_voice_id, voice_settings=vs, insert_audio_tags=False)
    fish = isinstance(tts_backend, FishLocalTTSBackend)
    inserts_config = ElevenLabsTTSConfig(
        model_id=ucfg.tts.model if fish else settings.tts.speech_inserts_model, voice_id=line_voice_id if fish else voice_id,
        voice_settings=_voice_settings_obj(vs), insert_audio_tags=False,
    )

    synthesis = SynthesisConfig(provider_config=ElevenLabsTTSConfig(model_id=ucfg.tts.model, voice_id=line_voice_id, insert_audio_tags=False))
    seeds = ctx.seeds
    sampled = sample_voice_config(seed=seeds.voice, synthesis_config=synthesis, complexity=settings.speech_complexity)
    sampled = sampled.model_copy(
        update={"speech_effects_config": filter_inserts(sampled.speech_effects_config, settings)}
    )
    synthesis.channel_effects_config = sampled.channel_effects_config
    synthesis.source_effects_config = sampled.source_effects_config
    synthesis.speech_effects_config = sampled.speech_effects_config
    speech_env = sampled.to_speech_environment(seeds.voice).model_copy(
        update={"telephony_enabled": False, "persona_name": persona_name, "voice_id": line_voice_id}
    )
    voice_settings = VoiceSettings(transcription_config=None, synthesis_config=synthesis, speech_environment=speech_env)

    ticks = turn_taking_ticks(ctx.run_config, tick_s)
    backchannel_min = (
        int(sampled.backchannel_min_threshold / ticks["tick_duration_seconds"])
        if sampled.backchannel_min_threshold is not None
        else None
    )

    user_cls = CuwScreenUser
    if lab:
        from computeruseworld.user.lab_user import LabScreenUser as user_cls
    user = user_cls(
        settings=settings,
        prompts=prompts,
        plan=plan,
        seeds=seeds,
        tts_backend=tts_backend,
        tts_config=tts_config,
        inserts_tts_config=inserts_config,
        inserts_backend=inserts_backend,
        tts_streaming=bool(getattr(ucfg.tts, "streaming", False)),  # user.tts.streaming: lines stream into the queue
        line_llm=line_llm,
        decision_llm=decision_llm,
        build_info={
            "world": call.name,
            "scenario": call.scenario,
            "settings_label": call.label,
            "key_status": key_status,
            "prices": prices_used,
            "voice_id_set": bool(voice_id),
            "tts_provider": ucfg.tts.provider,
            "persona_voice": persona_name,  # voice policy: the persona name (tau2.user.voices)
            "voices": vplan.record(),
            "sampled_persona": sampled.persona_name,
            "complexity": sampled.complexity,
            "offline": offline is not None,
            "user_tools": list(prompts.tool_names),
        },
        voice_settings=voice_settings,
        chunk_size=CHUNK_SIZE,
        wait_to_respond_threshold_other=ticks["wait_to_respond_threshold_other"],
        wait_to_respond_threshold_self=ticks["wait_to_respond_threshold_self"],
        yield_threshold_when_interrupted=ticks["yield_threshold_when_interrupted"],
        yield_threshold_when_interrupting=ticks["yield_threshold_when_interrupting"],
        backchannel_min_threshold=backchannel_min,
        backchannel_max_threshold=ticks["backchannel_max_threshold"],
        backchannel_poisson_rate=ticks["backchannel_poisson_rate"],
        use_llm_backchannel=sampled.use_llm_backchannel,
        interruption_check_interval=ticks["interruption_check_interval"],
        integration_ticks=ticks["integration_ticks"],
        silence_annotation_threshold_ticks=ticks["silence_annotation_threshold_ticks"],
        tick_duration_seconds=ticks["tick_duration_seconds"],
        persona_config=sampled.persona_config,
        realtime_generation=True,
    )
    if getattr(ctx, "calc_dir", None) is not None:
        user.set_prompt_log(ctx.calc_dir / "user_prompts.jsonl")
    return user


_LAB_SECTION = Path(__file__).resolve().parents[4] / "harness" / "duplex_user" / "user" / "backchannel_types.md"  # was lab_duplex/user
_BREVITY_OLD = "- Avoid filler words, pleasantries, or elaboration unless specifically needed."
_BREVITY_LAB = ("- Avoid pleasantries or elaboration unless specifically needed. A natural \"um\" or \"so\" at the start of a "
                "line, or before a hard word, is fine (at most one per line).")


def _lab_tags():
    """The voice agent's tag whitelist, prompt text and filter (lab_duplex/voice/tags.py)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("lab_voice_tags", _LAB_SECTION.parents[1] / "voice" / "tags.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _lab_prompts(prompts: Any, scenario: Optional[str] = None, call_world: str = "computeruseworld",
                 user_noises: Optional[list] = None) -> Any:
    """[lab_duplex] the lab user's system prompt: the brevity block allows a filler, and the draft LISTENING SOUNDS
 section is added before the scenario."""
    import dataclasses

    from tau2 import lab_bus

    system = prompts.system_prompt.replace(_BREVITY_OLD, _BREVITY_LAB)
    section = _LAB_SECTION.resolve().read_text() + "\n## VOICE TAGS\n" + _lab_tags().USER_PROMPT_TAG_TEXT + "\n"
    live_tts = None
    if lab_bus.enabled() and lab_bus.toggles()["live_bystander"] == "on":
        from tau2.desktop.tts import ElevenLabsTTSBackend

        live_tts = ElevenLabsTTSBackend()  # the bystander's own voice, through the harness's TTS call
    sc = lab_bus.scene(scenario=scenario, live_tts=live_tts) if lab_bus.enabled() else None
    note = sc.user_note() if sc is not None else None
    if note:  # the voice agent's one-sentence room note (lab_duplex/sound/lab_sound.py SoundScene.user_note)
        section += f"\n## YOUR ROOM (lab only)\n{note}\n"
    marker = "<scenario>"
    system = system.replace(marker, section + "\n" + marker, 1) if marker in system else system + "\n\n" + section
    tools, names = tuple(prompts.tools), tuple(prompts.tool_names)
    events = list(sc.event_names()) if sc is not None else []
    if events or user_noises:
        tool = lab_bus.play_sound_tool(call_world)
        # the sounds she may make happen are the room's events (room on) plus the scenario's noises that
        # wait for her (trigger: user), which play even in a quiet room
        tool["parameters"]["properties"]["sound"]["enum"] = events + [n for n in (user_noises or []) if n not in events]
        tools = tools + ({"type": "function", "function": tool},)
        names = names + ("play_sound",)
    return dataclasses.replace(prompts, system_prompt=system, tools=tools, tool_names=names)


def info_user_fields(run_config: Any) -> Optional[dict[str, Any]]:
    """``results.json`` ``info.user_info`` (world.yaml ``desktop.user.info``): the user who runs. Nothing here reads
 a key or calls a service."""
    from tau2.data_model.persona import InterruptTendency, PersonaConfig, Verbosity
    from tau2.runner.build_calc import resolve_calc_config
    from tau2.user_simulation_voice_presets import COMPLEXITY_CONFIGS

    call = resolve_calc_config(run_config).call
    settings = settings_from_call(call)
    prompts = user_prompts(call, settings)
    preset = COMPLEXITY_CONFIGS[settings.speech_complexity]
    persona = PersonaConfig(
        verbosity=Verbosity(preset["verbosity"]), interrupt_tendency=InterruptTendency(preset["interrupt_tendency"])
    )
    return {
        "implementation": IMPL_NAME,
        "llm": settings.llm.model,
        "llm_args": settings.llm.args.kwargs(),
        "global_simulation_guidelines": prompts.system_prompt,
        "persona_config": persona,
    }
