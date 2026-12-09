# voice policy: every world gets its voices from tau2.user.voices, or this test fails
"""The gate that stops a new world or task from keeping its own voices.

It scans every world under ``../worlds`` (archives ending in ``_old`` and folders without ``config/world.yaml`` are
skipped) and fails when:

- a world's config names a voice itself (``persona_voice``, ``voice: {persona}``, a voices env file, a raw id, a
 ``TAU2_VOICE_ID_*`` name);
- a world's code reads a voice by an old route (``persona_voice_id``, ``TAU2_VOICE_ID_``, a voices env file);
- a world that speaks as the user does not call the voice preflight;
- a spoken background sound in any manifest lacks voice metadata (``by_gender`` versions whose voices carry an id and
 a gender, from the pool, never a persona or agent voice).

A spoken sound with only one gender's version passes here (it serves the default user, Jessica); the missing version
is listed by ``test_missing_versions_listed`` and refused by the preflight of a call whose user needs it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tau2.user import voices as V

HARNESS = Path(__file__).resolve().parents[1]
WORLDS_DIR = HARNESS.parent / "worlds"
WORLDS = sorted(p for p in WORLDS_DIR.iterdir()
                if p.is_dir() and (p / "config" / "world.yaml").is_file() and not p.name.endswith("_old"))
BYSTANDERS = HARNESS / "duplex_user" / "sound" / "bystanders" / "rendered"

# code that makes the user speak (a world with any of these must call the preflight)
SPEAKS = re.compile(r"SpokenUser\(|\bbuild_user\(|user_voice_id\(|voice_cls\(")
OLD_ROUTES = re.compile(r"persona_voice_id|TAU2_VOICE_ID_|voices_env|voices_file|_load_voices_env")
PREFLIGHT = re.compile(r"voices\.preflight\(|voice_preflight\(")


def _src_files(world: Path) -> list[Path]:
    return [p for p in (world / "src").rglob("*.py") if "__pycache__" not in p.parts] if (world / "src").is_dir() else []


def test_worlds_found() -> None:
    names = {w.name for w in WORLDS}
    assert {"homeworld", "computeruseworld"} <= names


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_world_config_names_no_voice(world: Path) -> None:
    problems = V.check_world_config(world)
    scen = world / "config" / "scenarios"
    if scen.is_dir():
        for y in sorted(scen.rglob("*.yaml")):
            try:
                doc = yaml.safe_load(y.read_text(encoding="utf-8"))
            except yaml.YAMLError:
                continue
            problems += V.config_problems(doc, where=str(y.relative_to(world)))
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_world_code_uses_voice_module(world: Path) -> None:
    files = _src_files(world)
    old = [f"{p.relative_to(world)}:{i}" for p in files
           for i, ln in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
           if OLD_ROUTES.search(ln) and not ln.lstrip().startswith("#")]
    assert not old, "old voice routes (use tau2.user.voices):\n" + "\n".join(old)
    if any(SPEAKS.search(p.read_text(encoding="utf-8", errors="replace")) for p in files):
        assert any(PREFLIGHT.search(p.read_text(encoding="utf-8", errors="replace")) for p in files), (
            f"{world.name} speaks as the user but no file in src/ calls tau2.user.voices.preflight")


def _room_manifests() -> list[Path]:
    out = []
    for w in WORLDS:
        out += sorted(w.glob("data/room_sounds/sounds.json"))
        out += sorted(w.glob("data/media/library/audio/noise/noise.json"))
    return out


def _bystander_rows(path: Path) -> list[dict]:
    """A rendered bank manifest as rows: one per line, with its voices per version."""
    man = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for key, line in (man.get("lines") or {}).items():
        rows.append({"id": f"{path.parent.name}:{key}", "voices": [line] if line.get("voice_id") else [],
                     "speech": True, "by_gender": line.get("by_gender")})
    return rows


MANIFESTS = _room_manifests()
BANKS = sorted(BYSTANDERS.glob("*/manifest.json")) if BYSTANDERS.is_dir() else []


def _rows(path: Path) -> list[dict]:
    if path.name == "manifest.json":
        return _bystander_rows(path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc if isinstance(doc, list) else doc.get("items", [])


def _row_problems(row: dict, where: str) -> list[str]:
    if not V.row_is_spoken(row):
        return []
    table = row.get("by_gender")
    if not isinstance(table, dict) or not table:
        return [f"{where}: spoken sound {row.get('id')!r} has no by_gender versions (voice metadata)"]
    out = []
    for g, var in table.items():
        if g not in V.GENDERS:
            out.append(f"{where}: {row.get('id')!r} by_gender key {g!r} is not male or female")
            continue
        if not var.get("voices"):
            out.append(f"{where}: {row.get('id')!r} by_gender.{g} lists no voices")
            continue
        user = V.PERSONAS["jessica"].voice_id if g == V.MALE else V.PERSONAS["roger"].voice_id
        out += V.background_problems(user, var["voices"], where=f"{where}: {row.get('id')!r} by_gender.{g}")
    return out


@pytest.mark.parametrize("path", MANIFESTS + BANKS, ids=lambda p: str(p.relative_to(HARNESS.parent)))
def test_spoken_sounds_carry_voice_metadata(path: Path) -> None:
    problems = []
    for row in _rows(path):
        problems += _row_problems(row, str(path.relative_to(HARNESS.parent)))
    assert not problems, "\n".join(problems[:40]) + (f"\n... {len(problems)} in all" if len(problems) > 40 else "")


def test_missing_versions_listed(capsys: pytest.CaptureFixture) -> None:
    """Not a failure: the spoken sounds that have only one gender's version (follow-up renders)."""
    missing = []
    for path in MANIFESTS + BANKS:
        for row in _rows(path):
            t = row.get("by_gender") or {}
            if V.row_is_spoken(row) and isinstance(t, dict):
                miss = [g for g in V.GENDERS if g not in t]
                if miss:
                    missing.append(f"{path.relative_to(HARNESS.parent)} {row.get('id')}: no {', '.join(miss)} version")
    print(f"{len(missing)} spoken sounds with one version only")
    for m in missing:
        print("  " + m)


# ------------------------------------------------------------------ the module itself
def test_personas_and_pool() -> None:
    assert V.DEFAULT_PERSONA == "jessica" and V.user_voice() == "cgSgspJ2msm6clMCkdW9"
    assert V.user_voice("sarah") == "EXAVITQu4vr4xnSDxMaL" and V.user_voice("Roger") == "CwhRBWXzGAHq8TQ4Fs17"
    assert not set(V.BACKGROUND_POOL) & V.PERSONA_VOICE_IDS
    assert not set(V.BACKGROUND_POOL) & set(V.AGENT_VOICES)
    assert "bIHbv24MWmeRgasZH58o" in V.AGENT_VOICES  # A2's Will
    assert {m["gender"] for m in V.BACKGROUND_POOL.values()} == {"male", "female"}
    for g, picks in V.RENDER_PICKS.items():
        assert all(V.BACKGROUND_POOL[v]["gender"] == g for v in picks.values())


@pytest.mark.parametrize("bad", ["maya", "leo", "matt_delaney", "TAU2_VOICE_ID_MAYA", "cgSgspJ2msm6clMCkdW9", "bob"])
def test_bad_personas_refused(bad: str) -> None:
    with pytest.raises(V.VoicePolicyError):
        V.persona(bad)


def test_background_rules() -> None:
    jess, roger = V.user_voice("jessica"), V.user_voice("roger")
    V.check_background(jess, [("nPczCjzI2devNBz1zQrb", "male")])
    V.check_background(roger, [{"voice_id": "hpp4J3VqNfWAUOO0d1Us", "gender": "female"}])
    for voices in ([("hpp4J3VqNfWAUOO0d1Us", "female")], [("CwhRBWXzGAHq8TQ4Fs17", "male")],
                   [("bIHbv24MWmeRgasZH58o", "male")], [("nPczCjzI2devNBz1zQrb", None)], [(None, "male")],
                   [("nPczCjzI2devNBz1zQrb", "female")]):
        with pytest.raises(V.VoicePolicyError):
            V.check_background(jess, voices)
    assert {v["gender"] for v in V.background_allowed(roger)} == {"female"}


def test_pick_variant_and_preflight(tmp_path: Path) -> None:
    V._reset_for_tests()
    row = {"id": "tv", "file": "m.wav", "voices": [{"voice_id": "nPczCjzI2devNBz1zQrb", "gender": "male"}],
           "by_gender": {"male": {"file": "m.wav", "voices": [{"voice_id": "nPczCjzI2devNBz1zQrb", "gender": "male"}]}}}
    assert V.pick_variant(row, V.user_voice())["file"] == "m.wav"
    with pytest.raises(V.VoicePolicyError):
        V.pick_variant(row, V.user_voice("roger"))
    plan = V.preflight("testworld", background=[row, {"id": "bell"}], record_dir=tmp_path, env={})
    rec = json.loads((tmp_path / "voices.json").read_text())
    assert rec["user_persona"] == "jessica" and rec["policy_version"] == V.POLICY_VERSION
    assert rec["background_voice_ids_possible"] == ["nPczCjzI2devNBz1zQrb"]
    V.note_played("tv", V.pick_variant(row), at_s=3.0)
    assert json.loads((tmp_path / "voices.json").read_text())["background_voice_ids_played"] == ["nPczCjzI2devNBz1zQrb"]
    with pytest.raises(V.VoicePolicyError):
        V.preflight("testworld", persona_name="roger", background=[row], env={})
    assert plan.persona == "jessica"
    assert V.preflight("t", env={"DWO_USER_PERSONA": "sarah"}).persona == "sarah"
    V._reset_for_tests()


def test_config_scan() -> None:
    assert V.config_problems({"run": {"persona_voice": "maya"}})
    assert V.config_problems({"user": {"voice": {"persona": "leo"}}})
    assert V.config_problems({"machine": {"voices_env": {"path": "config/voices.env"}}})
    assert V.config_problems({"x": "export TAU2_VOICE_ID_MAYA"})
    assert V.config_problems({"user": {"tts": {"voice_id": "cgSgspJ2msm6clMCkdW9"}}})
    assert V.config_problems({"user": {"user_persona": "maya"}})
    assert not V.config_problems({"user": {"user_persona": "roger"}, "live": {"voice": "Kore"}})
