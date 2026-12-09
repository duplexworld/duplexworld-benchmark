# silence policy: offline tests of the shared silence rule (tau2.user.silence)
"""The four behaviours of the silence policy on the shared clock alone (no world, no model, nothing billed):
the note at 4 s, no forced speech while a tool runs or the screen changes, the nudge at 12 s of total inactivity, and
the repeated notes every further 4 s."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau2.user import silence as S


def run(clock: S.SilenceClock, until: float, step: float = 0.1, start: float = 0.0) -> list[S.SilenceEvent]:
    out, t = [], start
    while t <= until + 1e-9:
        ev = clock.poll(round(t, 3))
        if ev:
            out.append(ev)
        t += step
    return out


def test_settings_are_the_approved_ones() -> None:
    assert (S.SETTINGS.note_after_s, S.SETTINGS.nudge_after_s, S.SETTINGS.repeat_note_every_s) == (4.0, 12.0, 4.0)
    assert S.SETTINGS.as_dict()["policy_version"] == S.POLICY_VERSION == "silence_policy"
    with pytest.raises(ValueError):
        S.SilenceSettings(note_after_s=13.0)


def test_note_at_4s() -> None:
    c = S.SilenceClock(world="t")
    c.speech("agent", 10.0)
    assert c.poll(13.9) is None
    ev = c.poll(14.0)
    assert ev and ev.kind == S.NOTE and ev.n == 1 and abs(ev.quiet_s - 4.0) < 1e-6
    assert ev.text == "(both quiet for 4 s; nothing has changed on the screen)"
    assert c.poll(14.1) is None  # taken once


def test_no_note_while_someone_speaks() -> None:
    c = S.SilenceClock()
    c.speaking("agent", True, 0.0)
    assert run(c, 20.0) == []
    c.speaking("agent", False, 20.0)
    assert c.poll(23.9) is None and c.poll(24.0).kind == S.NOTE


def test_notes_repeat_every_4s_and_never_force_before_12() -> None:
    c = S.SilenceClock()
    c.speech("user", 0.0)
    evs = run(c, 11.95, step=0.05)
    assert [e.kind for e in evs] == [S.NOTE, S.NOTE]
    assert [round(e.t, 2) for e in evs] == [4.0, 8.0] and [e.n for e in evs] == [1, 2]
    assert "8 s" in evs[1].text


def test_nudge_at_12s_of_total_inactivity() -> None:
    c = S.SilenceClock(agent="the tutor", example="Hello? Are you there?")
    c.speech("agent", 0.0)
    evs = run(c, 12.0, step=0.05)
    assert [e.kind for e in evs] == [S.NOTE, S.NOTE, S.NUDGE]
    assert round(evs[-1].t, 2) == 12.0 and "Check in now" in evs[-1].text and "the tutor" in evs[-1].text
    assert "Hello? Are you there?" in evs[-1].text
    # her check-in is speech: the next spell starts from its end
    c.speech("user", 13.0)
    assert c.poll(16.9) is None and c.poll(17.0).kind == S.NOTE


def test_no_forced_speech_while_a_tool_runs() -> None:
    c = S.SilenceClock()
    c.speech("agent", 0.0)
    c.tool_running(True, 1.0)
    evs = run(c, 40.0, step=0.1)
    assert evs and all(e.kind == S.NOTE for e in evs)  # notes keep coming, no nudge
    assert "a tool is running" in evs[0].text
    c.tool_running(False, 40.0)
    later = run(c, 52.1, step=0.1, start=40.1)
    assert [e.kind for e in later if e.kind == S.NUDGE] == [S.NUDGE] and round(later[-1].t, 1) == 52.0


def test_no_forced_speech_while_the_screen_changes() -> None:
    c = S.SilenceClock(scene="the screen")
    c.speech("agent", 0.0)
    for k in range(1, 9):          # a frame change every 3 s up to 24 s
        c.scene_change(3.0 * k)
    evs = [e for e in run(c, 35.9, step=0.1)]
    nudges = [e for e in evs if e.kind == S.NUDGE]
    assert not [e for e in nudges if e.t < 36.0 - 1e-6]
    assert any("the screen changed" in e.text for e in evs if e.kind == S.NOTE)
    assert c.poll(36.0).kind == S.NUDGE  # 12 s after the last change


def test_scene_label_and_hidden_tools() -> None:
    c = S.SilenceClock(scene="the board", tools_visible=False)
    c.speech("agent", 0.0)
    c.tool_activity(1.0)
    c.scene_change(2.0, "the tutor wrote on the board")
    ev = c.poll(4.0)
    assert ev.text == "(both quiet for 4 s; the tutor wrote on the board 2 s ago)"
    c2 = S.SilenceClock(tools_visible=False)
    c2.tool_running(True, 0.0)
    assert "tool" not in c2.poll(4.0).text


def test_sparse_polls_give_one_note_and_catch_up() -> None:
    c = S.SilenceClock()
    c.speech("agent", 0.0)
    c.tool_running(True, 0.0)       # a long tool, so no nudge
    ev = c.poll(9.5)
    assert ev.kind == S.NOTE and ev.n == 2 and "9 s" in ev.text
    assert c.poll(11.9) is None and c.poll(12.0).n == 3


def test_record_and_page_tile(tmp_path: Path) -> None:
    c = S.SilenceClock(world="testworld")
    c.speech("agent", 0.0)
    run(c, 12.0, step=0.5)
    p = c.write(tmp_path)
    rec = json.loads(p.read_text())
    assert rec["world"] == "testworld" and rec["settings"]["nudge_after_s"] == 12.0
    assert (rec["notes"], rec["nudges"]) == (2, 1)
    assert [r["kind"] for r in rec["events"]] == ["silence_note", "silence_note", "silence_nudge"]
    tile = S.page_tile(tmp_path)
    assert tile["label"] == "Silence notes / nudges" and tile["value"] == "2 / 1"
    assert S.page_tile(tmp_path / "none")["value"] == "not recorded"
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "run_meta.json").write_text(json.dumps({"silence": c.record()}))
    assert S.page_tile(tmp_path / "m")["value"] == "2 / 1"
    assert "2 / 1" in S.page_tile_html(tmp_path)


def test_instruction_text() -> None:
    txt = S.user_instruction()
    assert "(both quiet for 4 s; ...)" in txt and "Hello? Are you still there?" in txt
    assert "\u2014" not in txt and "\u2013" not in txt and "--" not in txt
    for s in (S.note_text(4.0), S.nudge_text(12.0), txt):
        assert "\u2014" not in s and "\u2013" not in s


def test_config_scan() -> None:
    assert S.config_problems({"user": {"timing": {"silence_checkin_s": 12}}})
    assert S.config_problems({"busy": {"checkin_after_s": 12.0}})
    assert S.config_problems({"plot": {"nudge_after_s": 4.0}})
    assert not S.config_problems({"user": {"timing": {"turn_end_silence_s": 0.6}}})


def test_note_preposition_follows_the_scene() -> None:
    assert S.note_text(4.0, scene="the room") == "(both quiet for 4 s; nothing has changed in the room)"
    assert S.note_text(4.0, scene="the street").endswith("on the street)")
    assert S.note_text(4.0, scene="the piano").endswith("on the piano)")
    assert S.note_text(4.0, scene="the whiteboard").endswith("on the whiteboard)")
