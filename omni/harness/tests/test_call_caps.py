# every world holds the one 10 minute call cap; fails loudly otherwise
from pathlib import Path

from tau2.worlds import call_caps


def test_every_world_holds_the_one_20_minute_cap():
    problems = call_caps.check_all()
    assert problems == [], "\n".join(problems)


def test_the_check_catches_a_level_cap_a_money_cap_and_a_turn_cap(tmp_path: Path):
    w = tmp_path / "someworld" / "config" / "scenarios"
    w.mkdir(parents=True)
    (w / "hard.yaml").write_text("rules: {max_call_s: 2400, budget_usd: 4.0}\nplot: {max_student_turns: 160}\n")
    (w / "easy.yaml").write_text("rules: {max_call_s: 600, budget_usd: null}\nplot: {max_student_turns: null}\n")
    old = call_caps.ROOT
    call_caps.ROOT = tmp_path
    try:
        problems = call_caps.check_world(tmp_path / "someworld")
    finally:
        call_caps.ROOT = old
    assert len(problems) == 3 and all("hard.yaml" in p for p in problems)


def test_the_check_catches_a_bad_tool_caps_block(tmp_path: Path):
    # the tool-call caps block (tau2.worlds.tool_caps) is checked with the call cap
    w = tmp_path / "someworld" / "config"
    w.mkdir(parents=True)
    (w / "world.yaml").write_text("tool_caps: {total: 0, per_tool_exceptions: {point_at: 30, zoom: x}, pertool: 5}\n")
    old = call_caps.ROOT
    call_caps.ROOT = tmp_path
    try:
        problems = call_caps.check_world(tmp_path / "someworld")
        (w / "world.yaml").write_text("tool_caps: {per_tool_exceptions: {point_at: 30}}\n")
        ok = call_caps.check_world(tmp_path / "someworld")
    finally:
        call_caps.ROOT = old
    assert len(problems) == 3 and all("tool_caps" in p for p in problems), problems
    assert ok == []
