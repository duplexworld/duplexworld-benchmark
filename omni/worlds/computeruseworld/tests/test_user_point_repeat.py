# the repeated-pointing guard
"""The pointer stays where it was put, so pointing at the same target again adds only a model round trip. In
calc_m3 (u5) the user pointed at the maintenance row five times, twice back to back. At most
``point_at.repeat_max`` (2) points at one target within ``repeat_window_s`` (30 s) run; a further one is refused
with nothing moved, and a window switch resets the count."""

from cuw_user_kit import ScriptedLine, build_user, reply

SID = "calc_m3"


def _user():
    user, _, _ = build_user(SID, ScriptedLine([reply("Hi.")]))
    target = user.prompts.point_at_targets[0]
    return user, target, user.plan.target(target).name


def _pointed(user, name, t, status="ok"):
    user._tool_calls.append({"name": "point_at", "target": name, "t": t, "result": {"status": status}})


def test_two_points_in_30_s_run_and_the_third_is_refused():
    user, label, name = _user()
    user._t_now = 10.0
    assert user._point_repeat_refusal({"target": label}) is None
    _pointed(user, name, 10.0)
    user._t_now = 20.0
    assert user._point_repeat_refusal({"target": label}) is None
    _pointed(user, name, 20.0)
    user._t_now = 25.0
    r = user._point_repeat_refusal({"target": label})
    assert r is not None and r["status"] == "refused_repeat" and "already on it" in r["say"]


def test_points_older_than_the_window_do_not_count():
    user, label, name = _user()
    _pointed(user, name, 10.0)
    _pointed(user, name, 20.0)
    user._t_now = 50.5  # 30 s after the first point it no longer counts
    assert user._point_repeat_refusal({"target": label}) is None


def test_failed_points_do_not_count():
    user, label, name = _user()
    _pointed(user, name, 10.0, status="error")
    _pointed(user, name, 11.0, status="error")
    user._t_now = 12.0
    assert user._point_repeat_refusal({"target": label}) is None


def test_a_window_switch_resets_the_count():
    user, label, name = _user()
    _pointed(user, name, 10.0)
    _pointed(user, name, 12.0)
    user._switches.append({"to": "other", "t": 13.0})
    user._t_now = 14.0
    assert user._point_repeat_refusal({"target": label}) is None


def test_the_guard_is_off_at_repeat_max_0():
    user, label, name = _user()
    user.settings = user.settings.model_copy(update={"point_at": user.settings.point_at.model_copy(update={"repeat_max": 0})})
    for t in (1.0, 2.0, 3.0):
        _pointed(user, name, t)
    user._t_now = 4.0
    assert user._point_repeat_refusal({"target": label}) is None


def test_a_refused_point_moves_nothing_and_reads_as_an_error():
    user, label, name = _user()
    _pointed(user, name, 10.0)
    _pointed(user, name, 11.0)
    user._t_now = 12.0
    from tau2.data_model.message import ToolCall
    before = user._ui_seq
    content, error = user._run_tool(ToolCall(id="x", name="point_at", arguments={"target": label}, requestor="user"))
    assert error is True and "already on it" in content and user._ui_seq == before
    assert user._tool_calls[-1]["result"]["status"] == "refused_repeat"


def test_the_world_config_sets_2_in_30_s():
    from pathlib import Path
    import yaml
    doc = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "world.yaml").read_text())
    def find(d):
        if isinstance(d, dict):
            if "point_at" in d and isinstance(d["point_at"], dict) and "move_s" in d["point_at"]:
                return d["point_at"]
            for v in d.values():
                r = find(v)
                if r: return r
    pa = find(doc)
    assert pa["repeat_max"] == 2 and pa["repeat_window_s"] == 30
