# silence policy: California World's driver takes his silence rule from tau2.user.silence
"""Offline (no page, no model, nothing billed): the driver's turn gets the shared silence note after 4 s of quiet,
again every 4 s, is never made to speak while the assistant's tool runs or the car drives on or changes, and checks in
at 12 s of total inactivity (a model driver only); the record keeps the settings and every note and nudge, and the
page tile reads it. The world keeps no timer of its own (brains.QUIET_CHECK_IN_S is gone)."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from tau2.user import silence as S  # noqa: E402

from californiaworld.cardrive import brains as B  # noqa: E402
from californiaworld.cardrive import silence_rule as R  # noqa: E402
from californiaworld.cardrive.voice import VoiceDrive  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.t += s


class _Session:
    def __init__(self) -> None:
        self.play_end, self.closed, self.sent = 0.0, False, []

    async def send_tool_result(self, call_id, name, result, parts=None):
        self.sent.append(name)


class _Page:
    def act(self, *a):
        return {"ok": True}

    def close(self) -> None:
        pass


class _Voice:
    speaking = False


def _drive(tmp_path):
    clock = _Clock()
    vd = VoiceDrive(page=_Page(), session=_Session(), voice=_Voice(), mic=None, driver=None,
                    task={"assistant_wake": "events", "turn_s": 2.0}, out=tmp_path, clock=clock, assistant_sees=False,
                    budget_usd=1.0, max_turns=1, pictures_every=4, cfg={}, on_spend=None, hint=None, on_turn=None,
                    log=lambda *_: None)
    return vd, clock


def _st(mph=0.0, street="KEARNY ST", wipers="off"):
    return {"car": {"speedMph": mph, "street": street, "lane": 1, "x": 3.25 * mph}, "nav": {"active": True},
            "systems": {"wipers": {"mode": wipers}, "cabin": {"tempC": 21.0 + mph}}}


def _poll(vd, clock, until, step=0.5, start=None, state=None):
    out, t = [], clock.t if start is None else start
    while t <= until + 1e-9:
        clock.t = round(t, 3)
        ev = vd._silence_tick(state if state is not None else _st())
        if ev is not None:
            out.append(ev)
        t += step
    return out


def test_note_at_4s_reaches_the_drivers_turn_and_repeats(tmp_path):
    vd, clock = _drive(tmp_path)
    vd.agent_last_t = 1.0
    evs = _poll(vd, clock, 11.5)
    assert [(e.kind, e.t) for e in evs] == [(S.NOTE, 5.0), (S.NOTE, 9.0)]
    assert evs[0].text == "(both quiet for 4 s; nothing has changed on the road)"


def test_no_forced_speech_while_a_tool_runs_or_the_car_drives_or_changes(tmp_path):
    vd, clock = _drive(tmp_path)
    vd.agent_last_t = 0.0
    vd.silence.clock.tool_running(True, 0.0)
    assert all(e.kind == S.NOTE for e in _poll(vd, clock, 30.0))
    vd.silence.clock.tool_running(False, 30.0)
    moving = _poll(vd, clock, 60.0, start=30.5, state=_st(mph=20.0))
    assert moving and all(e.kind == S.NOTE for e in moving)
    assert "the road went by as you drove" in moving[-1].text
    # standing still, the wipers switched on is a change he sees (a float, the cabin's temperature, is not)
    clock.t = 61.0
    vd._silence_tick(_st(wipers="off"))
    clock.t = 70.0
    vd._silence_tick(_st(wipers="low"))
    assert vd.silence.clock.last_scene_t == 70.0 and vd.silence.clock.scene_label == R.SCENE_CHANGED


def test_a_tool_call_counts_as_the_assistant_working(tmp_path):
    vd, clock = _drive(tmp_path)
    clock.t = 7.0
    asyncio.run(vd._run_tools([{"id": "1", "name": "set_wipers", "args": {}}]))
    assert vd.silence.clock.last_tool_t == 7.0 and vd.silence.clock._tools_on == 0


def test_nudge_at_12s_and_the_check_in_is_his_own(tmp_path):
    vd, clock = _drive(tmp_path)
    vd.agent_last_t = 0.0
    evs = _poll(vd, clock, 12.0)
    assert evs[-1].kind == S.NUDGE and evs[-1].t == 12.0
    assert B.drop_imagined_wait("Hello? Are you still there?", evs[-1].text) == "Hello? Are you still there?"
    assert B.drop_imagined_wait("Take me there. Hello? Are you still there?") == "Take me there."
    assert vd.silence.line("", evs[-1], "luna", 12.0) == "Hello? Are you still there?"
    assert vd.silence.line("", evs[0], "luna", 12.0) == ""
    assert vd.silence.line("", evs[-1], "scripted", 12.0) == ""   # (a stand-in or a record says its own line)


def test_the_record_keeps_settings_and_events_and_the_page_tile_reads_it(tmp_path):
    vd, clock = _drive(tmp_path)
    vd.agent_last_t = 0.0
    _poll(vd, clock, 12.0)
    vd.silence.write()
    rec = json.loads((tmp_path / "silence.json").read_text())
    assert rec["world"] == "drivingworld" and rec["settings"]["note_after_s"] == 4.0
    assert rec["policy_version"] == S.POLICY_VERSION and (rec["notes"], rec["nudges"]) == (2, 1)
    rows = [json.loads(x) for x in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [r["kind"] for r in rows] == ["silence_note", "silence_note", "silence_nudge"]
    assert S.page_tile(tmp_path)["value"] == "2 / 1"


def test_a_bare_drive_still_has_a_clock():
    vd = object.__new__(VoiceDrive)
    assert isinstance(vd.silence, R.DriverSilence) and vd.silence is vd.silence


def test_the_drivers_prompt_line_and_no_timer_of_its_own():
    assert R.SILENCE_INSTRUCTION.startswith("Silence notes:") and "the road is changing" in R.SILENCE_INSTRUCTION
    assert "keep driving" in R.SILENCE_INSTRUCTION
    assert not hasattr(B, "QUIET_CHECK_IN_S")
