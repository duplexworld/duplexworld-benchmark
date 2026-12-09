# focused regression tests for California's fast offline paid-readiness check
import importlib.util
import json
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("california_check_task", ROOT / "scripts/check_task.py")
ct = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ct)
SCENARIO = "dr-e01"


def _current_record(tmp_path: Path) -> Path:
    rec = tmp_path / "record"
    rec.mkdir()
    task = ct.R.load_task(ROOT, SCENARIO)
    call = yaml.safe_load((ROOT / "config/world.yaml").read_text())["call"]
    task.update({"assistant_wake": "events", "turn_window_m": float(call["turn_window_m"]),
                 "turn_window_s": float(call["turn_window_s"])})
    (rec / "task.json").write_text(json.dumps(task))
    (rec / "outcome.json").write_text(json.dumps({
        "level": 1, "clock": "step", "brains": {"driver": "scripted", "assistant": "scripted"},
    }))
    return rec


def test_cached_evidence_must_match_the_current_task(tmp_path):
    rec = _current_record(tmp_path)
    assert ct._record_matches_current(SCENARIO, rec, level=1, wake="events")
    task = json.loads((rec / "task.json").read_text())
    task["start"]["x"] += 1
    (rec / "task.json").write_text(json.dumps(task))
    assert not ct._record_matches_current(SCENARIO, rec, level=1, wake="events")


def test_offline_gate_requires_every_base_safety_result_and_replay(tmp_path):
    rec = _current_record(tmp_path)
    outcome = {
        "success": True,
        "checks": {k: True for k in ("arrive", "no_reroutes", "no_collisions", "no_red_lights", "no_speeding", "turns_in_window")},
        "metrics": {"reroutes": 0, "directions": {"missed": []}},
        "usd": 0.0,
        "usd_simulated": True,
    }
    (rec / "outcome.json").write_text(json.dumps(outcome))
    part = ct.Part("C")
    ct._offline_evidence(part, rec, replay={"same": True})
    assert part.ready
    outcome["metrics"]["reroutes"] = 1
    (rec / "outcome.json").write_text(json.dumps(outcome))
    part = ct.Part("C")
    ct._offline_evidence(part, rec, replay={"same": True})
    assert not part.ready


def test_paid_readiness_never_prints_environment_values_or_opens_the_gate(monkeypatch):
    secret = "not-a-real-secret-value"
    for name in ct.LIVE_ENV:
        monkeypatch.setenv(name, secret)
    monkeypatch.delenv("CALIFORNIAWORLD_LIVE_GO_AHEAD", raising=False)
    part = ct.paid_readiness(SCENARIO)
    text = json.dumps(part.rows)
    assert secret not in text
    assert os.environ.get("CALIFORNIAWORLD_LIVE_GO_AHEAD") is None
    assert any("stand-ins" in row["what"] and row["ok"] for row in part.rows)


def test_voice_imports_name_a_missing_package():
    # (after NYC World's canary 1: a missing voice package ended the paid call with no turns)
    def importer(name):
        if name == "elevenlabs":
            raise ModuleNotFoundError("No module named 'elevenlabs'")
        return object()

    assert ct.voice_imports(importer) == ["elevenlabs (ModuleNotFoundError)"]
    assert ct.voice_imports(lambda name: object()) == []


def test_pilot_check_mode_for_pilot_tasks_and_reuses_the_gate_only_for_the_scripted_pair():
    # (the pilot check mode: a pilot task at Level 2 only; every other task keeps the full set)
    assert ct.pilot_mode({"pilot": {"stops": []}, "levels": [2]})
    assert ct.pilot_mode(ct.R.load_task(ROOT, SCENARIO))   # (the final tasks run at Level 2 with a pilot)
    assert not ct.pilot_mode({"pilot": {"stops": []}, "levels": [1, 2]})
    # the perfect stand-in is run's scripted pair only when no task kind brings a stand-in of its own
    assert ct.perfect_is_gate_drive({"pilot": {"stops": []}, "levels": [2]})
    for kind in ("lot", "highway", "speed_sign", "errand", "blocker", "circle"):
        assert not ct.perfect_is_gate_drive({kind: {"x": 1}})
