# silence policy: every world takes its silence rule from tau2.user.silence, or this test fails
"""The gate that stops a world from keeping its own check-in or silence timer.

It scans every world under ``../worlds`` (archives ending in ``_old`` and folders without ``config/world.yaml`` are
skipped) and fails when:

- a world's config (``config/world.yaml``, ``config/scenarios/**.yaml``) sets a silence or check-in timer
 (``tau2.user.silence.BANNED_KEYS``: ``silence_checkin_s``, ``checkin_after_s``, ``nudge_after_s``,...);
- a world's code defines one (``CHECKIN_AFTER_S = 12.0``, ``QUIET_CHECK_IN_S``, a ``checkin_after_s`` field, a
 hard-coded ``nudge_s``), or uses Tau Voice's own silence annotation (``_detect_silence_periods``,
 ``DEFAULT_SILENCE_ANNOTATION_THRESHOLD_SECONDS``) instead of ours;
- a world with a user loop does not build a ``SilenceClock``, does not add ``user_instruction`` to its user
 simulator, does not write the record (``.write(`` or ``.record`` of the clock, or ``record_fields``), or has no
 "Silence notes / nudges" page tile (``silence.page_tile``) in its page builder.

The same pattern as ``test_voice_policy_all_worlds.py``.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tau2.user import silence as S

HARNESS = Path(__file__).resolve().parents[1]
WORLDS_DIR = HARNESS.parent / "worlds"
WORLDS = sorted(p for p in WORLDS_DIR.iterdir()
                if p.is_dir() and (p / "config" / "world.yaml").is_file() and not p.name.endswith("_old"))
NO_USER_LOOP = {"minecraftworld"}  # no call loop yet (HARNESS_PARITY.md): nothing to wire, still no own timer allowed
SHARED_PAGES = {"computeruseworld": [HARNESS / "src" / "tau2" / "viewer"]}  # the universal call viewer builds CUW call pages
# expected gaps: a world named here is marked xfail (not strict) while its silence switch waits. Empty: every world is
# a real check.
PENDING: dict[str, str] = {}


def _params(worlds: list[Path]) -> list:
    return [pytest.param(w, id=w.name, marks=pytest.mark.xfail(reason=PENDING[w.name], strict=False))
            if w.name in PENDING else pytest.param(w, id=w.name) for w in worlds]

OWN_TIMER = re.compile(
    r"\b(?:CHECKIN_AFTER_S|QUIET_CHECK_IN_S|SILENCE_CHECKIN_S|NUDGE_AFTER_S)\s*[:=]"
    r"|\b(?:checkin_after_s|silence_checkin_s|silent_turn_s|nudge_after_s)\s*:\s*(?:float|int|Optional|PosFloat)"
    r"|\bnudge_s\s*=\s*float\("
    r"|_detect_silence_periods|DEFAULT_SILENCE_ANNOTATION_THRESHOLD_SECONDS")
SILENCE_TILE = re.compile(r"\b(?:silence|_silence|_sil|SIL|S)\.page_tile(?:_html)?\(|import[^\n]*\bpage_tile\b"
                          r"|Silence notes / nudges")
USES_MODULE = re.compile(r"from tau2\.user import silence|from tau2\.user\.silence import|import tau2\.user\.silence")


def _py(world: Path, *dirs: str) -> list[Path]:
    out = []
    for d in dirs:
        root = world / d
        if root.is_dir():
            out += [p for p in root.rglob("*.py") if "__pycache__" not in p.parts]
    return out


def _text(paths: list[Path]) -> str:
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in paths)


def test_worlds_found() -> None:
    assert {"homeworld", "computeruseworld"} <= {w.name for w in WORLDS}


@pytest.mark.parametrize("world", _params(WORLDS))
def test_world_config_sets_no_timer(world: Path) -> None:
    files = [world / "config" / "world.yaml"]
    scen = world / "config" / "scenarios"
    if scen.is_dir():
        files += sorted(scen.rglob("*.yaml"))
    problems: list[str] = []
    for y in files:
        try:
            doc = yaml.safe_load(y.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        problems += S.config_problems(doc, where=str(y.relative_to(WORLDS_DIR)))
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("world", _params(WORLDS))
def test_world_code_keeps_no_timer(world: Path) -> None:
    bad = []
    for p in _py(world, "src", "scripts"):
        for i, ln in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if OWN_TIMER.search(ln) and not ln.lstrip().startswith("#"):
                bad.append(f"{p.relative_to(WORLDS_DIR)}:{i}: {ln.strip()[:120]}")
    assert not bad, "own silence or check-in timers (use tau2.user.silence):\n" + "\n".join(bad)


@pytest.mark.parametrize("world", _params([w for w in WORLDS if w.name not in NO_USER_LOOP]))
def test_world_uses_silence_module(world: Path) -> None:
    src = _text(_py(world, "src"))
    missing = []
    if not USES_MODULE.search(src):
        missing.append("no import of tau2.user.silence in src/")
    if "SilenceClock(" not in src:
        missing.append("no SilenceClock is built in src/")
    if "user_instruction(" not in src:
        missing.append("the user simulator is not given silence.user_instruction(...)")
    if not re.search(r"\.write\(|\.record\(\)|record_fields\(", src) or "silence" not in src:
        missing.append("the silence record is not written (clock.write(record_dir) or clock.record() in run_meta)")
    builders = _py(world, "src", "scripts") + [p for d in SHARED_PAGES.get(world.name, []) for p in d.rglob("*.py")
                                               if "__pycache__" not in p.parts]
    # the tile must come from the silence module itself (the voice module has a page_tile too)
    if not any(USES_MODULE.search(t) and SILENCE_TILE.search(t)
               for t in (p.read_text(encoding="utf-8", errors="replace") for p in builders)):
        missing.append("no 'Silence notes / nudges' tile (tau2.user.silence.page_tile) in the page builder")
    assert not missing, f"{world.name}: " + "; ".join(missing)


@pytest.mark.parametrize("world", [w for w in WORLDS if w.name in NO_USER_LOOP], ids=lambda w: w.name)
def test_worlds_without_a_user_loop(world: Path) -> None:
    """A world listed here has no user loop; once it gains one it must leave this list and use the module."""
    src = _text(_py(world, "src"))
    assert "async def" not in src and "user_simulator" not in src.lower(), f"{world.name} now has a loop: wire it"
