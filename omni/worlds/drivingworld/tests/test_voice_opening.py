# California World's agent opening on the Live path (the tau2.opening): instruction line, one kickoff, greeting logged, the driver silent until it ends, the fallback
"""Offline only (the fake Live wire, a scripted driver, nothing billed). A voice drive (Level 1) has no frame, so its
kickoff goes at ``KICKOFF_LATEST_S``; the fake wire answers it with the instructed greeting; the driver's first line
starts after the greeting has ended. With a backend that cannot open, the driver opens after ``user_fallback_s`` and
``agent_opening_missed`` is logged."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import policies as P  # noqa: E402
from californiaworld.runtime.run import run  # noqa: E402
from tau2.opening import DEFAULT_TEXT, KICKOFF_TEXT, agent_opening, instruction_line  # noqa: E402

SCENARIO = "soma-fidi"


def _page_dir() -> Path:
    import os

    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())
    return (ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or cfg["paths"]["city3d_page"])).resolve()


needs_city = pytest.mark.skipif(not (_page_dir() / "data/route/graph.bin").is_file(), reason="the map is not built here")
GUIDE = ["Sure, I can take you to the Financial District. I have two routes, the shortest is about a mile. Which would you like?",
         "Okay, the shortest route. Start driving north west.", "Keep going straight."]


def _run(monkeypatch, tmp_path, name):
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", "models/gemini-3.8-live")
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path / "exp"))
    monkeypatch.setenv("CALIFORNIAWORLD_CALL_SPEED", "6.0")
    driver = P.ScriptedDriver("Jackson Street and Sansome Street", mph=25,
                              first="Hi, can you take me to Jackson Street and Sansome Street please?", asks=[])
    r = run(ROOT, SCENARIO, {"audio_visual": False}, name=name, live=False, log=lambda *_: None, max_turns=3,
            brains={"driver": driver, "guide_lines": GUIDE})
    rec = Path(r["out"])
    ev = [json.loads(x) for x in (rec / "events.jsonl").read_text().splitlines() if x.strip()]
    vt = json.loads((rec / "audio" / "voice_track.json").read_text())
    return r, rec, ev, vt


def test_world_setting_is_on():
    ao = agent_opening(yaml.safe_load((ROOT / "config/world.yaml").read_text()))
    assert ao.enabled and ao.text == DEFAULT_TEXT


@needs_city
def test_the_assistant_greets_first_and_the_driver_answers_after(monkeypatch, tmp_path):
    r, rec, ev, vt = _run(monkeypatch, tmp_path, "opening")
    assert (rec / "prompts" / "agent_system.md").read_text().endswith(instruction_line(DEFAULT_TEXT))
    kick = [e for e in ev if e["kind"] == "agent_kickoff"]
    assert len(kick) == 1 and kick[0]["text"] == KICKOFF_TEXT and kick[0]["after_frame"] is False
    g = [e for e in ev if e["kind"] == "agent_greeting"]
    assert len(g) == 1 and g[0]["matched"] and g[0]["exact"]
    assert not [e for e in ev if e["kind"] == "agent_opening_missed"]
    first_user = min(u["t"] for u in vt["user_lines"])
    assert vt["agent_spans"][0][0] < first_user and first_user >= g[0]["t_end"]
    o = json.loads((rec / "outcome.json").read_text())
    assert o["agent_opening"]["kickoffs"] == 1 and o["agent_opening"]["greeting"]["matched"]


@needs_city
def test_no_greeting_the_driver_opens_after_the_fallback(monkeypatch, tmp_path):
    from californiaworld.cardrive import fake_wire

    real = fake_wire.FakeLiveWire.send_realtime_text

    async def no_greeting(self, text):
        if text == KICKOFF_TEXT:
            self.texts_in.append((self.clock.now(), text))
            return self.clock.now()
        return await real(self, text)

    monkeypatch.setattr(fake_wire.FakeLiveWire, "send_realtime_text", no_greeting)
    r, rec, ev, vt = _run(monkeypatch, tmp_path, "opening_missed")
    missed = [e for e in ev if e["kind"] == "agent_opening_missed"]
    assert len(missed) == 1 and missed[0]["wait_s"] == 12.0
    assert min(u["t"] for u in vt["user_lines"]) >= 12.0
