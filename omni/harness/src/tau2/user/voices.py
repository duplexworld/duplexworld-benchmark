# voice policy: the one place that decides every voice in every world
"""Every voice a call can play, decided here and nowhere else.

Plain version: the user always speaks with one of three stock ElevenLabs voices (Jessica by default), and anything
else the agent hears speaking (a housemate, a bystander, a TV) is a different stock voice of the opposite gender, never
one of the user's voices and never an agent's. A world does not name a voice; it asks this module.

Rules (memory note user-voice-and-background-rules, scratchpad voice_pick.flag:

- User personas are stock ElevenLabs premade voices on ``eleven_v4_turbo`` with the harness's fixed
 ``tau2.user.spoken_lines.VOICE_SETTINGS``: jessica (the default), sarah and roger. A persona is a voice only: no
 persona text (name, age, gender, style) ever goes to the user LLM.
- Background voices are never a persona voice, never an agent's voice, and always the opposite gender to the current
 user voice. Each spoken background sound has a man's and a woman's version; a call plays the one opposite the user.
- Agent voices that are ElevenLabs voices (A2's Will) are barred from background use. Gemini's Kore and GPT Live's
 marin are not ElevenLabs voices and are listed for the record only (not decided yet whether they matter).

API: ``persona``, ``user_voice``, ``user_gender``, ``background_gender``, ``background_allowed``,
``check_background``, ``pick_variant``, ``check_world_config``, ``preflight`` (a ``VoicePlan``, fail closed),
``active_plan``, ``note_played``, ``POLICY_VERSION``.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence, Union

POLICY_VERSION = "voice_policy"
MODEL_ID = "eleven_v4_turbo"  # the user's ElevenLabs model in every world
PERSONA_ENV = "DWO_USER_PERSONA"  # a run may name a persona (only a persona name) in the environment too

MALE, FEMALE = "male", "female"
GENDERS = (MALE, FEMALE)


@dataclass(frozen=True)
class Persona:
    name: str
    voice_id: str
    gender: str
    label: str


PERSONAS: dict[str, Persona] = {
    "jessica": Persona("jessica", "cgSgspJ2msm6clMCkdW9", FEMALE, "Jessica, young American woman (stock premade)"),
    "sarah": Persona("sarah", "EXAVITQu4vr4xnSDxMaL", FEMALE, "Sarah, young American woman (stock premade)"),
    "roger": Persona("roger", "CwhRBWXzGAHq8TQ4Fs17", MALE, "Roger, middle-aged American man (stock premade)"),
}
DEFAULT_PERSONA = "jessica"
PERSONA_VOICE_IDS = frozenset(p.voice_id for p in PERSONAS.values())

# ElevenLabs voices that agents speak with: barred from background use. Will is the A2 cascade agent's voice
# (the younger male counterpart of Jessica; A2 keeps its own model eleven_v3).
AGENT_VOICES: dict[str, dict[str, str]] = {
    "bIHbv24MWmeRgasZH58o": {"name": "Will", "gender": MALE, "agent": "cascade-a2-closed (A2)",
                             "label": "Will, young American man, relaxed (stock premade)"},
}
# Not ElevenLabs voices; recorded for reference only (whether they matter is not decided yet).
NON_ELEVENLABS_AGENT_VOICES = {"Kore": "Gemini Live", "marin": "GPT Live and GPT-Realtime"}

# Stock premade voices allowed in background sounds, genders as the account's voice list labels them
# (GET /v1/voices through tau2.domains.calc.envfile.load_calc_env, UTC). Personas, agent voices and
# the gender-neutral River are left out.
BACKGROUND_POOL: dict[str, dict[str, str]] = {
    # men
    "iP95p4xoKVk53GoZ742B": {"name": "Chris", "gender": MALE, "label": "middle-aged American, casual"},
    "nPczCjzI2devNBz1zQrb": {"name": "Brian", "gender": MALE, "label": "middle-aged American, classy"},
    "cjVigY5qzO86Huf0OWal": {"name": "Eric", "gender": MALE, "label": "middle-aged American, classy"},
    "pNInz6obpgDQGcFmaJgB": {"name": "Adam", "gender": MALE, "label": "middle-aged American"},
    "N2lVS1w4EtoT3dr4eOWO": {"name": "Callum", "gender": MALE, "label": "middle-aged American"},
    "TX3LPaxmHKxFdv7VOQHJ": {"name": "Liam", "gender": MALE, "label": "young American, confident"},
    "SOYHLrjzK2X1ezoPC6cr": {"name": "Harry", "gender": MALE, "label": "young American, rough"},
    "pqHfZKP75CvOlQylNhV4": {"name": "Bill", "gender": MALE, "label": "old American, crisp"},
    "onwK4e9ZLuTAKqWW03F9": {"name": "Daniel", "gender": MALE, "label": "middle-aged British, formal"},
    "JBFqnCBsd6RMkjVDRZzb": {"name": "George", "gender": MALE, "label": "middle-aged British, mature"},
    "IKne3meq5aSn9XLyUdCD": {"name": "Charlie", "gender": MALE, "label": "young Australian, hyped"},
    # women
    "hpp4J3VqNfWAUOO0d1Us": {"name": "Bella", "gender": FEMALE, "label": "middle-aged American, professional"},
    "XrExE9yKIg1WjnnlVkGX": {"name": "Matilda", "gender": FEMALE, "label": "middle-aged American, upbeat"},
    "FGY2WhTYpPnrIDTdsKH5": {"name": "Laura", "gender": FEMALE, "label": "young American, sassy"},
    "Xb7hH8MSUJpSbSDYk0k2": {"name": "Alice", "gender": FEMALE, "label": "middle-aged British, professional"},
    "pFZP5JQG7iQjIQuC4Bku": {"name": "Lily", "gender": FEMALE, "label": "middle-aged British, confident"},
}
# The voices a render script should reach for first, per gender and part (two speakers who must sound different).
RENDER_PICKS = {
    MALE: {"anchor": "nPczCjzI2devNBz1zQrb", "reporter": "cjVigY5qzO86Huf0OWal", "announcer": "pqHfZKP75CvOlQylNhV4",
           "a": "iP95p4xoKVk53GoZ742B", "b": "nPczCjzI2devNBz1zQrb", "live": "pNInz6obpgDQGcFmaJgB"},
    FEMALE: {"anchor": "hpp4J3VqNfWAUOO0d1Us", "reporter": "XrExE9yKIg1WjnnlVkGX", "announcer": "Xb7hH8MSUJpSbSDYk0k2",
             "a": "XrExE9yKIg1WjnnlVkGX", "b": "hpp4J3VqNfWAUOO0d1Us", "live": "FGY2WhTYpPnrIDTdsKH5"},
}

# Old per-world voice names (Tau Voice generated personas through $TAU2_VOICE_ID_<NAME>): refused with a clear error.
LEGACY_PERSONA_NAMES = frozenset({"maya", "leo", "matt_delaney", "lisa_brenner", "mamadou_diallo", "arjun_roy",
                                  "mildred_kaplan", "wei_lin", "priya_patil"})
# placeholders a fake or text mic uses instead of an id (no line reaches ElevenLabs)
OFFLINE_MARKERS = ("offline", "fake", "text")
_ELEVEN_ID = re.compile(r"^[A-Za-z0-9]{20}$")


# Calls that must keep a pre-policy voice, keyed by a folder name in the path named by $LOCK_LIST. Empty: every call
# uses the policy's personas.
LEGACY_LOCK_ROWS: dict[str, dict[str, str]] = {}


def legacy_row(env: Optional[Mapping[str, str]] = None) -> Optional[dict[str, str]]:
    """The legacy voice of a call that runs under a lock listed in ``LEGACY_LOCK_ROWS`` (``$LOCK_LIST``), else None."""
    lock = (os.environ if env is None else env).get("LOCK_LIST", "")
    for k, v in LEGACY_LOCK_ROWS.items():
        if k in Path(lock).parts:
            return {**v, "lock": k}
    return None


class VoicePolicyError(RuntimeError):
    """A voice breaks the policy; the call must not start."""


# ------------------------------------------------------------------ user voice
def _clean(name: Any) -> str:
    return str(name or "").strip().lower()


def persona(name: Optional[str] = None) -> Persona:
    """The user persona ``name`` (jessica, sarah or roger); None or "" is the default, jessica. Anything else (a raw
 voice id, an old persona name such as maya, leo or matt_delaney, a TAU2_VOICE_ID_* name) is refused."""
    raw = str(name or "").strip()
    key = _clean(raw) or DEFAULT_PERSONA
    if key in PERSONAS:
        return PERSONAS[key]
    if raw.upper().startswith("TAU2_VOICE_ID_") or key in LEGACY_PERSONA_NAMES:
        raise VoicePolicyError(f"user persona {raw!r} is an old per-world voice name ({POLICY_VERSION}): worlds no longer "
                               f"name voices; pass a persona ({', '.join(PERSONAS)}) or nothing (default {DEFAULT_PERSONA})")
    if _ELEVEN_ID.match(raw):
        raise VoicePolicyError(f"user persona {raw!r} looks like a raw voice id ({POLICY_VERSION}): a run may pass only a "
                               f"persona name ({', '.join(PERSONAS)}); voice ids live in tau2.user.voices")
    raise VoicePolicyError(f"unknown user persona {raw!r}; one of {', '.join(PERSONAS)} (default {DEFAULT_PERSONA})")


def resolve_persona(explicit: Optional[str] = None, config_value: Optional[str] = None,
                    env: Optional[Mapping[str, str]] = None) -> Persona:
    """Precedence: an explicit run argument (``--persona``), then ``$DWO_USER_PERSONA``, then a config ``user_persona``,
 then the default."""
    env = os.environ if env is None else env
    for v in (explicit, env.get(PERSONA_ENV), config_value):
        if str(v or "").strip():
            return persona(v)
    return persona(None)


def user_voice(persona_name: Optional[str] = None) -> str:
    """The ElevenLabs voice id the user speaks with (the default persona when None)."""
    return persona(persona_name).voice_id


def is_offline_marker(voice_id: Any) -> bool:
    v = str(voice_id or "")
    return any(v == m or v.startswith(m + "-") for m in OFFLINE_MARKERS)


def assert_user_voice(voice_id: str) -> str:
    """For the shared user speech path: ``voice_id`` must be a persona voice (or an offline placeholder)."""
    if is_offline_marker(voice_id) or voice_id in PERSONA_VOICE_IDS:
        return voice_id
    raise VoicePolicyError(f"user voice {voice_id!r} is not a user persona voice ({POLICY_VERSION}); get it from "
                           f"tau2.user.voices.user_voice(persona), persona one of {', '.join(PERSONAS)}")


def user_gender(user_voice_id: str) -> str:
    for p in PERSONAS.values():
        if p.voice_id == user_voice_id:
            return p.gender
    raise VoicePolicyError(f"{user_voice_id!r} is not a user persona voice, so its gender is unknown here")


def persona_of(user_voice_id: str) -> str:
    for p in PERSONAS.values():
        if p.voice_id == user_voice_id:
            return p.name
    raise VoicePolicyError(f"{user_voice_id!r} is not a user persona voice")


# ------------------------------------------------------------------ background voices
def background_gender(user_voice_id: str) -> str:
    """The gender every background voice must have: the opposite of the user's."""
    return FEMALE if user_gender(user_voice_id) == MALE else MALE


def background_allowed(user_voice_id: str) -> list[dict[str, str]]:
    """The pool voices a call with this user voice may play in background sounds."""
    g = background_gender(user_voice_id)
    return [{"voice_id": vid, **meta} for vid, meta in BACKGROUND_POOL.items() if meta["gender"] == g]


def _voice_pairs(voices: Iterable[Any]) -> list[tuple[Any, Any]]:
    out = []
    for v in voices or []:
        if isinstance(v, Mapping):
            out.append((v.get("voice_id"), v.get("gender")))
        else:
            vid, gen = (list(v) + [None, None])[:2]
            out.append((vid, gen))
    return out


def background_problems(user_voice_id: str, voices: Iterable[Any], *, where: str = "") -> list[str]:
    """Every rule a list of background voices breaks for this user voice ([] when all is well). ``voices``: pairs
 ``(voice_id, gender)`` or dicts with those keys."""
    want = background_gender(user_voice_id)
    at = f"{where}: " if where else ""
    bad = []
    for vid, gen in _voice_pairs(voices):
        if not vid:
            bad.append(f"{at}a background voice has no voice_id (unlabeled)")
            continue
        if vid in PERSONA_VOICE_IDS:
            bad.append(f"{at}{vid} ({persona_of(vid)}) is a user persona voice")
        elif vid in AGENT_VOICES:
            bad.append(f"{at}{vid} ({AGENT_VOICES[vid]['name']}) is an agent's voice")
        if gen not in GENDERS:
            bad.append(f"{at}{vid} has no gender label ({gen!r})")
            continue
        if gen != want:
            bad.append(f"{at}{vid} is {gen}, the same gender as the user's voice; background voices must be {want}")
        pool = BACKGROUND_POOL.get(vid)
        if pool is None and vid not in PERSONA_VOICE_IDS and vid not in AGENT_VOICES:
            bad.append(f"{at}{vid} is not in tau2.user.voices.BACKGROUND_POOL (its gender cannot be confirmed)")
        elif pool is not None and pool["gender"] != gen:
            bad.append(f"{at}{vid} ({pool['name']}) is labelled {gen} but the pool says {pool['gender']}")
    return bad


def check_background(user_voice_id: str, voices: Iterable[Any], *, where: str = "") -> None:
    """Raise ``VoicePolicyError`` (all problems in one message) unless every voice obeys the rules."""
    bad = background_problems(user_voice_id, voices, where=where)
    if bad:
        raise VoicePolicyError(f"background voices break {POLICY_VERSION} for user voice {user_voice_id} "
                               f"({persona_of(user_voice_id)}, {user_gender(user_voice_id)}):\n  " + "\n  ".join(bad))


def row_is_spoken(row: Mapping[str, Any]) -> bool:
    """A manifest row with speech: a non-empty ``voices`` list, a ``by_gender`` table, ``words`` or ``speech: true``."""
    return bool(row.get("voices") or row.get("by_gender") or row.get("words") or row.get("speech"))


def ensure_by_gender(row: dict) -> dict:
    """Give a manifest row whose voices are all one gender its ``by_gender`` entry for that gender (the row's own file,
 sha256 and voices), so render scripts that rewrite a manifest keep the policy's shape. Mixed or unlabeled voices
 get no entry (the test and the preflight then refuse the row until a single-gender version exists)."""
    vs = row.get("voices") or []
    gens = {v.get("gender") for v in vs if isinstance(v, Mapping)}
    if len(gens) == 1 and next(iter(gens)) in GENDERS and row.get("file"):
        g = next(iter(gens))
        table = dict(row.get("by_gender") or {})
        table.setdefault(g, {"file": row["file"], "sha256": row.get("sha256"), "voices": list(vs)})
        row["by_gender"] = table
    return row


def pick_variant(row: Mapping[str, Any], user_voice_id: Optional[str] = None) -> Mapping[str, Any]:
    """The version of a manifest row to play for this user voice (default: the active plan's, else the default
 persona's). A spoken row needs ``by_gender: {male: {file, sha256, voices}, female: {...}}`` (``male`` holds the
 men's voices) and gets the entry opposite the user; a row with no speech is returned as it is. Fail closed: a
 spoken row without the needed entry, or whose voices break the rules, raises."""
    if not row_is_spoken(row):
        return row
    uv = user_voice_id or active_plan().user_voice_id
    g = background_gender(uv)
    table = row.get("by_gender") or {}
    var = table.get(g)
    if not var:
        raise VoicePolicyError(f"sound {row.get('id')!r} has no {g} version (by_gender.{g}) for user voice {uv} "
                               f"({persona_of(uv)}); render it before the call ({POLICY_VERSION})")
    check_background(uv, var.get("voices") or [], where=f"sound {row.get('id')!r} ({g} version)")
    merged = dict(row)
    merged.pop("by_gender", None)
    merged.update(var)
    merged["variant"] = g
    return merged


def variant_problems(row: Mapping[str, Any], *, where: str = "") -> list[str]:
    """For tests and manifests: a spoken row must have a male and a female version, each with labelled voices of that
 gender from the pool (so either user gender is served)."""
    if not row_is_spoken(row):
        return []
    at = where or f"sound {row.get('id')!r}"
    table = row.get("by_gender")
    if not isinstance(table, Mapping):
        return [f"{at}: a spoken sound without by_gender (a man's and a woman's version)"]
    out = []
    for g, uv in ((MALE, PERSONAS["jessica"].voice_id), (FEMALE, PERSONAS["roger"].voice_id)):
        var = table.get(g)
        if not isinstance(var, Mapping) or not var.get("voices"):
            out.append(f"{at}: no by_gender.{g} version with voices")
            continue
        out += background_problems(uv, var["voices"], where=f"{at} by_gender.{g}")
    return out


# ------------------------------------------------------------------ world configs
BANNED_KEYS = frozenset({"persona_voice", "voice_persona", "voices_env", "voices_file", "walker_voice", "driver_voice",
                         "user_voice_id"})


def config_problems(doc: Any, *, where: str = "world.yaml") -> list[str]:
    """Places where a world config names the user's voice itself: a banned key, ``voice: {persona:...}``, a
 ``TAU2_VOICE_ID_*`` string, a raw ElevenLabs id under a voice key, or a ``user_persona`` that is not a persona."""
    out: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                p = f"{path}.{k}" if path else str(k)
                ks = str(k)
                if ks in BANNED_KEYS:
                    out.append(f"{where}: {p} names a voice; remove it (the voice comes from tau2.user.voices)")
                elif ks == "voice" and isinstance(v, Mapping) and "persona" in v:
                    out.append(f"{where}: {p}.persona names a voice; remove it")
                elif ks == "user_persona" and v not in (None, "") and _clean(v) not in PERSONAS:
                    out.append(f"{where}: {p} is {v!r}, not one of {', '.join(PERSONAS)}")
                elif "voice" in ks.lower() and isinstance(v, str) and _ELEVEN_ID.match(v.strip()):
                    out.append(f"{where}: {p} is a raw voice id; voice ids live in tau2.user.voices")
                walk(v, p)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str) and "TAU2_VOICE_ID_" in node:
            out.append(f"{where}: {path} mentions a TAU2_VOICE_ID_* variable")

    walk(doc, "")
    return out


def check_world_config(world_root: Union[str, os.PathLike]) -> list[str]:
    """``config/world.yaml`` of a world, scanned with ``config_problems`` ([] when it names no voice)."""
    import yaml

    p = Path(world_root) / "config" / "world.yaml"
    if not p.is_file():
        return []
    return config_problems(yaml.safe_load(p.read_text(encoding="utf-8")) or {}, where=str(p))


# ------------------------------------------------------------------ the call's plan (preflight)
@dataclass
class VoicePlan:
    world: str
    persona: str
    user_voice_id: str
    user_gender: str
    background_gender: str
    background: list[dict[str, Any]] = field(default_factory=list)  # [{sound, variant, voices}] the task can play
    played: list[dict[str, Any]] = field(default_factory=list)  # [{sound, variant, voices, at_s?}] as they played
    record_path: Optional[str] = None
    legacy: Optional[dict[str, str]] = None  # a LEGACY_LOCK_ROWS row: the call keeps its pre-policy voice

    def record(self) -> dict[str, Any]:
        possible = sorted({v["voice_id"] for b in self.background for v in b.get("voices") or [] if v.get("voice_id")})
        played = sorted({v["voice_id"] for b in self.played for v in b.get("voices") or [] if v.get("voice_id")})
        return {"policy_version": POLICY_VERSION, "world": self.world, "user_persona": self.persona,
                "user_voice_id": self.user_voice_id, "user_voice_model": MODEL_ID, "user_gender": self.user_gender,
                "background_gender": self.background_gender, "background_sounds": self.background,
                "background_voice_ids_possible": possible, "background_played": self.played,
                "background_voice_ids_played": played, "legacy_row": self.legacy}

    def write(self) -> None:
        if self.record_path:
            try:
                Path(self.record_path).write_text(json.dumps(self.record(), indent=1), encoding="utf-8")
            except OSError:
                pass


_ACTIVE: Optional[VoicePlan] = None


def preflight(world: str, *, persona_name: Optional[str] = None, config_persona: Optional[str] = None,
              world_root: Optional[Union[str, os.PathLike]] = None,
              background: Sequence[Mapping[str, Any]] = (), record_dir: Optional[Union[str, os.PathLike]] = None,
              env: Optional[Mapping[str, str]] = None, legacy_ok: bool = False) -> VoicePlan:
    """Fail closed at call start. Resolves the persona (``persona_name`` > ``$DWO_USER_PERSONA`` > ``config_persona`` >
 jessica), refuses when the world's config names a voice itself, and checks every background sound the task can play
 (``background``: manifest rows; each spoken one must have the version opposite the user, voices labelled, from the
 pool, never a persona or agent voice). The plan becomes the process's active plan; with ``record_dir`` it is
 written to ``<record_dir>/voices.json`` now and again whenever ``note_played`` adds a sound. ``legacy_ok``: a call
 under a ``LEGACY_LOCK_ROWS`` lock keeps that row's voice and sounds as they were (recorded as ``legacy_row``)."""
    global _ACTIVE
    leg = legacy_row(env) if legacy_ok else None
    if leg is not None:
        plan = VoicePlan(world=world, persona=leg["persona"], user_voice_id=leg["voice_id"], user_gender=leg["gender"],
                         background_gender=FEMALE if leg["gender"] == MALE else MALE, legacy=leg)
        plan.background = [{"sound": r.get("id"), "variant": "as written (legacy row)", "file": r.get("file"),
                            "voices": list(r.get("voices") or [])} for r in background if row_is_spoken(r)]
        if record_dir is not None:
            plan.record_path = str(Path(record_dir) / "voices.json")
        _ACTIVE = plan
        plan.write()
        return plan
    p = resolve_persona(persona_name, config_persona, env)
    problems: list[str] = []
    if world_root is not None:
        problems += check_world_config(world_root)
    plan = VoicePlan(world=world, persona=p.name, user_voice_id=p.voice_id, user_gender=p.gender,
                     background_gender=FEMALE if p.gender == MALE else MALE)
    for row in background:
        if not row_is_spoken(row):
            continue
        try:
            var = pick_variant(row, p.voice_id)
        except VoicePolicyError as e:
            problems.append(str(e))
            continue
        plan.background.append({"sound": row.get("id"), "variant": var.get("variant"), "file": var.get("file"),
                                "voices": [{"voice_id": v.get("voice_id"), "name": v.get("name"), "gender": v.get("gender")}
                                           for v in var.get("voices") or []]})
    if problems:
        raise VoicePolicyError(f"voice preflight refused the {world} call ({POLICY_VERSION}):\n  " + "\n  ".join(problems))
    if record_dir is not None:
        plan.record_path = str(Path(record_dir) / "voices.json")
    _ACTIVE = plan
    plan.write()
    return plan


def active_plan() -> VoicePlan:
    """The plan of this call (each call is its own process); without a preflight, the default persona's plan."""
    if _ACTIVE is not None:
        return _ACTIVE
    p = persona(None)
    return VoicePlan(world="", persona=p.name, user_voice_id=p.voice_id, user_gender=p.gender,
                     background_gender=FEMALE if p.gender == MALE else MALE)


def variant_for_play(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """``pick_variant`` for the active plan; a legacy row plays the row as written."""
    if (_ACTIVE is not None and _ACTIVE.legacy is not None) or (_ACTIVE is None and legacy_row() is not None):
        return row
    return pick_variant(row)


def background_version() -> Optional[str]:
    """The gender of the background version this call plays (``male`` or ``female``), or None for a legacy-lock row
 (which plays its pre-policy files as written)."""
    if (_ACTIVE is not None and _ACTIVE.legacy is not None) or (_ACTIVE is None and legacy_row() is not None):
        return None
    return active_plan().background_gender


def note_played(sound: Any, variant: Mapping[str, Any], at_s: Optional[float] = None) -> None:
    """Record a background sound as it plays (the version ``pick_variant`` returned) in the active plan's record."""
    if _ACTIVE is None:
        return
    row = {"sound": sound, "variant": variant.get("variant"), "file": variant.get("file"),
           "voices": [{"voice_id": v.get("voice_id"), "name": v.get("name"), "gender": v.get("gender")}
                      for v in variant.get("voices") or []]}
    if at_s is not None:
        row["at_s"] = round(float(at_s), 3)
    _ACTIVE.played.append(row)
    _ACTIVE.write()


def header_line(rec: Mapping[str, Any]) -> str:
    """One line for a call page header from a ``voices.json`` record (or the fields copied into setup.json)."""
    if not rec:
        return "voices: not recorded (a call before the voice policy)"
    bg = rec.get("background_voice_ids_played") or rec.get("background_voice_ids_possible") or []
    names = [BACKGROUND_POOL.get(v, {}).get("name", v) for v in bg]
    return (f"user voice {rec.get('user_persona')} ({rec.get('user_voice_id')}, {rec.get('user_gender')}); background "
            f"{rec.get('background_gender')}: {', '.join(names) if names else 'none played'}; {rec.get('policy_version')}")


def read_record(record_dir: Union[str, os.PathLike]) -> dict[str, Any]:
    """A call record's voice fields: ``voices.json``, else ``user_voice.json``, else the ``voices`` entry of
 ``setup.json`` or ``run_meta.json`` ({} for a call before the policy)."""
    d = Path(record_dir)
    for name, key in (("voices.json", None), ("user_voice.json", None), ("setup.json", "voices"), ("run_meta.json", "voices")):
        p = d / name
        if p.is_file():
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            doc = doc.get(key) if key else doc
            if isinstance(doc, dict) and doc.get("user_voice_id"):
                return doc
    return {}


def page_tile(record_dir: Union[str, os.PathLike]) -> dict[str, str]:
    """The call page header tile: who spoke as the user and which background voices played (full detail on hover)."""
    rec = read_record(record_dir)
    if not rec:
        return {"label": "Voices", "value": "not recorded", "title": header_line(rec)}
    uv = rec.get("user_voice_id")
    who = next((p.label.split(",")[0] for p in PERSONAS.values() if p.voice_id == uv), None) or (
        (rec.get("legacy_row") or {}).get("persona") or str(rec.get("user_persona") or uv))
    bg = rec.get("background_voice_ids_played") or rec.get("background_voice_ids_possible") or []
    names = ", ".join(BACKGROUND_POOL.get(v, {}).get("name", v) for v in bg) or "none"
    return {"label": "Voices", "value": f"user {who}; background {names}", "title": header_line(rec)}


def _reset_for_tests() -> None:
    global _ACTIVE
    _ACTIVE = None
