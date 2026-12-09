# C12, the path-aware live spend gate: a voice or vision go-ahead is matched for a voice or vision call, text stays as it was, caps stay keyed per entry, all offline with a fixture go_ahead.yaml (never the money file)
"""C12's checks for ``runtime.run.path_of`` and the path-aware ``runtime.run.live_gate``. Every check is offline:
no model is built and nothing is billed. The go-ahead and the ledger are a ``tmp_path`` fixture, never the repo's
``config/go_ahead.yaml`` (the money file) nor its real ledger; ``CALIFORNIAWORLD_EXPERIMENTS`` points the ledger at
the tmp folder, so no real spend is read or written.
"""
from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]")


def run_module():
    """``src/runtime/run.py`` as the harness imports it (as ``tests/test_car.py`` does): ``src/`` a package, its entry
 a module of it with relative imports."""
    if "cw_world" not in sys.modules:
        spec = importlib.machinery.ModuleSpec("cw_world", None, is_package=True)
        spec.submodule_search_locations = [str(ROOT / "src")]
        sys.modules["cw_world"] = importlib.util.module_from_spec(spec)
    return importlib.import_module("cw_world.runtime.run")


R = run_module()

# the world's two assistant ids, read from brains.py so the test moves with it: the Gemini Live id (voice and vision)
# and a text model on generateContent
from cardrive import brains as B  # noqa: E402

LIVE_MODEL = B.ASSISTANT_MODEL
TEXT_MODEL = "models/gemini-pro-latest"

# Level 1 is audio_visual=false; Level 2 is audio_visual=true with video
L1 = {"audio_visual": False}
L2 = {"audio_visual": True, "video": True}


def _fixture_root(tmp_path: Path, entries: list, ledger_rows: list | None = None) -> Path:
    """A tmp world root with only the two config files the gate reads and a tmp ledger, so the real money file and the
 real ledger are never touched. ``CALIFORNIAWORLD_EXPERIMENTS`` is set by the caller to this root's experiments."""
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "go_ahead.yaml").write_text(yaml.safe_dump(entries))
    (tmp_path / "config" / "world.yaml").write_text(yaml.safe_dump({"paths": {"experiments": "experiments"}}))
    exp = tmp_path / "experiments"
    exp.mkdir(exist_ok=True)
    if ledger_rows:
        (exp / "live_ledger.jsonl").write_text("\n".join(json.dumps(r) for r in ledger_rows) + "\n")
    return tmp_path


def _entry(path: str, who: str, date: str, cap: float, budgets: dict) -> dict:
    return {"who": who, "date": date, "said": f"go-ahead for {path}", "cap_usd": cap,
            "scope": {"scenarios": ["soma-fidi", "us101-south"], "levels": [1, 2], "path": path}, "budgets_usd": budgets}


# ---- path_of: the rule by model and level -----------------------------------------------------------------------
def test_path_of_reads_the_model_and_the_level(monkeypatch):
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)
    # the text model (generateContent) is text at any level
    assert R.path_of(L1, TEXT_MODEL) == "text"
    assert R.path_of(L2, TEXT_MODEL) == "text"
    # the Gemini Live id is voice at Level 1, vision at Level 2
    assert R.path_of(L1, LIVE_MODEL) == "voice"
    assert R.path_of(L2, LIVE_MODEL) == "vision"


def test_path_of_takes_the_model_from_the_environment_like_brains(monkeypatch):
    # with no model given, path_of reads CALIFORNIAWORLD_ASSISTANT_MODEL, else the world's default (the Live id)
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)
    assert R.path_of(L1) == "voice" and R.path_of(L2) == "vision"
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", TEXT_MODEL)
    assert R.path_of(L1) == "text" and R.path_of(L2) == "text"
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", LIVE_MODEL)
    assert R.path_of(L1) == "voice" and R.path_of(L2) == "vision"


# ---- the gate: (a) text still matches a text entry, cap and spend unchanged -------------------------------------
def test_text_call_matches_a_text_entry_with_cap_and_spend_unchanged(monkeypatch, tmp_path):
    root = _fixture_root(tmp_path, [_entry("text", "a reviewer", "2026-10-21", 12.0,
                                           {"soma-fidi": {1: 1.8, 2: 2.0}})],
                         ledger_rows=[{"scenario": "soma-fidi", "level": 1, "name": "r1", "usd": 1.5,
                                       "go_ahead": "a reviewer 2026-10-21"}])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    g = R.live_gate(root, "soma-fidi", 1, "text")
    assert g["budget_usd"] == 1.8
    # the spend so far is the ledger's measured cost for this entry, keyed per entry exactly as before
    assert g["spent_usd"] == 1.5
    assert g["entry"]["scope"]["path"] == "text"


def test_text_is_still_the_default_path_of_the_gate(monkeypatch, tmp_path):
    # live_gate's default path is "text", so the old call signature keeps matching a text entry
    root = _fixture_root(tmp_path, [_entry("text", "a reviewer", "2026-10-21", 12.0, {"soma-fidi": {1: 1.8}})])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    g = R.live_gate(root, "soma-fidi", 1)
    assert g["entry"]["scope"]["path"] == "text" and g["budget_usd"] == 1.8


# ---- (b) a voice call (Live model, Level 1) matches a voice entry -----------------------------------------------
def test_voice_call_matches_a_voice_entry(monkeypatch, tmp_path):
    root = _fixture_root(tmp_path, [_entry("text", "a reviewer", "2026-10-21", 12.0, {"soma-fidi": {1: 1.8}}),
                                    _entry("voice", "a reviewer", "2026-10-25", 6.0, {"soma-fidi": {1: 2.5}})])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)
    assert R.path_of(L1) == "voice"  # the Live model at Level 1
    g = R.live_gate(root, "soma-fidi", 1, "voice")
    assert g["entry"]["scope"]["path"] == "voice" and g["entry"]["cap_usd"] == 6.0 and g["budget_usd"] == 2.5


# ---- (c) a vision call (Level 2) matches a vision entry ---------------------------------------------------------
def test_vision_call_matches_a_vision_entry(monkeypatch, tmp_path):
    root = _fixture_root(tmp_path, [_entry("voice", "a reviewer", "2026-10-25", 6.0, {"soma-fidi": {1: 2.5}}),
                                    _entry("vision", "a reviewer", "2026-10-26", 8.0, {"soma-fidi": {2: 3.0}})])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)
    assert R.path_of(L2) == "vision"  # the Live model at Level 2
    g = R.live_gate(root, "soma-fidi", 2, "vision")
    assert g["entry"]["scope"]["path"] == "vision" and g["entry"]["cap_usd"] == 8.0 and g["budget_usd"] == 3.0


# ---- (d) a voice call with no voice entry is refused ------------------------------------------------------------
def test_voice_call_with_no_voice_entry_is_refused(monkeypatch, tmp_path):
    # only a text entry exists: a voice call finds no go-ahead on the voice path and is refused, the text entry is not
    # borrowed for it
    root = _fixture_root(tmp_path, [_entry("text", "a reviewer", "2026-10-21", 12.0, {"soma-fidi": {1: 1.8}})])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    with pytest.raises(SystemExit, match="no go-ahead.*soma-fidi at level 1 on the voice path"):
        R.live_gate(root, "soma-fidi", 1, "voice")


# ---- (e) caps stay keyed per entry ------------------------------------------------------------------------------
def test_caps_stay_keyed_per_entry(monkeypatch, tmp_path):
    # two entries, text and voice, each with its own cap. The ledger's spend is attributed per entry by "{who} {date}",
    # so a voice call reads only the voice entry's spend and is held to the voice cap, and the text spend does not count
    # against the voice cap (nor the other way).
    root = _fixture_root(tmp_path, [_entry("text", "a reviewer", "2026-10-21", 12.0, {"soma-fidi": {1: 1.0}}),
                                    _entry("voice", "a reviewer", "2026-10-25", 3.0, {"soma-fidi": {1: 2.5}})],
                         ledger_rows=[{"scenario": "soma-fidi", "level": 1, "name": "t1", "usd": 11.0,
                                       "go_ahead": "a reviewer 2026-10-21"},  # heavy text spend, under the text cap
                                      {"scenario": "soma-fidi", "level": 1, "name": "v1", "usd": 0.4,
                                       "go_ahead": "a reviewer 2026-10-25"}])  # light voice spend, under the voice cap
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    # the voice call sees only its own 0.40 spent, not the text entry's 11.00, and 0.40 + 2.5 is within the 3.00 cap
    g = R.live_gate(root, "soma-fidi", 1, "voice")
    assert g["spent_usd"] == 0.4 and g["budget_usd"] == 2.5
    # the text call sees only its own 11.00 spent, within its own 12.00 cap, untouched by the voice entry
    gt = R.live_gate(root, "soma-fidi", 1, "text")
    assert gt["spent_usd"] == 11.0 and gt["entry"]["cap_usd"] == 12.0
    # and were the voice spend already at the voice cap, the next voice call would be refused on the voice cap alone
    root2 = _fixture_root(tmp_path / "over", [_entry("voice", "a reviewer", "2026-10-25", 3.0, {"soma-fidi": {1: 2.5}})],
                          ledger_rows=[{"scenario": "soma-fidi", "level": 1, "name": "v1", "usd": 2.9,
                                        "go_ahead": "a reviewer 2026-10-25"}])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root2 / "experiments"))
    with pytest.raises(SystemExit, match="pass its cap"):
        R.live_gate(root2, "soma-fidi", 1, "voice")  # 2.90 + 2.5 passes the 3.00 voice cap


# ---- C12's own text: no dashes as punctuation, and the provenance line on each new file -------------------------




def test_an_empty_go_ahead_file_is_the_plain_opt_in(monkeypatch, tmp_path):
    root = _fixture_root(tmp_path, [])
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(root / "experiments"))
    g = R.live_gate(root, "dr-e01", 2, "vision")
    assert g["entry"]["who"] == "opt-in" and g["budget_usd"] == 0.0
