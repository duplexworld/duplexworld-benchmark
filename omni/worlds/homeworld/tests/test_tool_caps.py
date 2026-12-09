# HomeWorld's per-call tool-call caps, driven through the real dispatch (Episode._run_tools) with the fake Live wire
import asyncio
import json
from pathlib import Path

from hw_kit import WORLD, settings

from homeworld.runtime.run import build_call
from tau2.worlds.tool_caps import refusal_text



def _rows(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _drive(tmp_path, batch):
    """One offline call whose scripted assistant answers the user's first line with ``batch`` (a list of (tool, args))."""
    ep, world, raw = build_call(WORLD, "home_e03_first_light", settings("video"), speed=6.0, world_kind="fake", out=str(tmp_path / "record"),
                                name="t_caps", task_file=None, user_sim="scripted")
    asst, state = ep.session.wire.assistant, {"done": False}
    orig = asst.on_user

    def on_user(text):
        if state["done"]:
            return orig(text)
        state["done"] = True
        return [("tools", list(batch))]

    asst.on_user = on_user
    try:
        out = asyncio.run(ep.run())
    finally:
        world.stop()
        raw.close()
    return out, ep.rec.root


def test_21st_call_of_a_tool_is_refused_and_another_tool_still_runs(tmp_path):
    out, root = _drive(tmp_path, [("get_device_state", {"device_id": "television_1"})] * 21 + [("list_devices", {})])
    rows = _rows(root / "tool_calls.jsonl")[:22]
    assert out["ended_by"] != "tool_cap" and len(rows) == 22
    assert not any(r.get("refused") for r in rows[:20]) and all("error" not in r["result"] for r in rows[:20])
    assert rows[20]["refused"] and rows[20]["result"] == {"error": "Not done: get_device_state has reached its limit of 20 uses in this call."}
    assert rows[20]["result"]["error"] == refusal_text("get_device_state", 20)
    assert not rows[21].get("refused") and "devices" in rows[21]["result"]
    snap = out["tool_caps"]
    assert snap["counts"]["get_device_state"] == 21 and snap["refused"] == {"get_device_state": 1}
    assert [f["cap"] for f in snap["fired"]] == ["per_tool"] and snap["end_reason"] is None


def test_81st_call_ends_the_call_with_tool_cap(tmp_path):
    batch = []
    for name, args in (("get_device_state", {"device_id": "television_1"}), ("list_devices", {}), ("set_power", {"device_id": "television_1", "on": True}),
                       ("set_open", {"device_id": "television_1", "open": True})):
        batch += [(name, args)] * 20
    out, root = _drive(tmp_path, batch + [("list_devices", {})])
    assert out["ended_by"] == "tool_cap" and not out["cut_short"]
    snap = out["tool_caps"]
    assert snap["total"] == 80 and snap["end_reason"] == "tool_cap" and snap["refused"] == {}
    assert snap["ended"]["cap"] == "total" and snap["ended"]["n"] == 81
    assert len(_rows(root / "tool_calls.jsonl")) == 80  # the calls that ran are kept; the 81st was not run
    assert any(e.get("kind") == "stop" and e.get("reason") == "tool_cap" for e in _rows(root / "events.jsonl"))
