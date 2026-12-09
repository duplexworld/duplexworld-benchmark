# the shared tool-call caps (20 uses of one tool, 80 in all) in California World's two agent tool dispatch points, offline
"""an agent may use any one tool at most 20 times in a call and make at most 80 tool calls in all.
The counting is ``tau2.worlds.tool_caps``; here it is checked at the two places California World runs the assistant's
tool calls: the stepped text drive (``cardrive.episode.drive``, on the fake page of test_trial_pacing) and the Live voice
drive (``VoiceDrive._run_tools``). The car is driven by the driver simulator's commands, not the assistant's tools, so the
cap never touches how the car moves. Nothing is billed."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive.voice import VoiceDrive  # noqa: E402
from test_trial_pacing import FakePage, Said  # noqa: E402

from tau2.worlds.tool_caps import END_REASON, ToolCapCounter, limits_for_world, refusal_text  # noqa: E402

RECEIPT = refusal_text("set_climate", 20)


class _Page(FakePage):
    """The fake page, remembering which of the assistant's tools it was asked to run."""

    def __init__(self):
        super().__init__()
        self.ran = []

    def act(self, layer, action, *args):
        if action == "tool" and args and args[0] != "get_car_state":
            self.ran.append(args[0])
        return super().act(layer, action, *args)


class _Tools:
    """An assistant that makes one tool call per round, from a list of names (three rounds a turn)."""
    kind = "scripted"

    def __init__(self, names):
        self.names, self.i = list(names), 0

    def note_results(self, results):
        pass

    def decide(self, obs):
        if self.i >= len(self.names):
            return {"said": "", "tools": [], "usd": 0.0}
        n = self.names[self.i]
        self.i += 1
        return {"said": "", "tools": [{"name": n, "args": {}}], "usd": 0.0}


def _drive(tmp_path, names, turns=60):
    from californiaworld.cardrive.episode import drive

    page = _Page()
    task = {"turn_window_m": 30, "turn_window_s": 4, "approach_tick_s": 0.25, "assistant_wake": "every_turn", "pacing": "none", "ease_off_mph": 12}
    res = drive(page, Said({}), _Tools(names), task=task, out=tmp_path / "rec", turn_s=2.0, max_turns=turns, assistant_sees=False, keep_every=1000)
    lines = [json.loads(ln) for ln in (tmp_path / "rec" / "record.jsonl").read_text().splitlines() if ln.strip()]
    return res, page, lines


def test_text_drive_a_tools_21st_call_is_refused_with_the_receipt_and_another_tool_still_runs(tmp_path):
    res, page, lines = _drive(tmp_path, ["set_climate"] * 21 + ["set_wipers"])
    assert page.ran.count("set_climate") == 20 and page.ran.count("set_wipers") == 1   # the 21st did not run, set_wipers did
    calls = [c for ln in lines for c in ln["assistant"]["tools"]]
    refused = [c for c in calls if not c["ok"]]
    assert len(refused) == 1 and refused[0]["error"] == RECEIPT == "Not done: set_climate has reached its limit of 20 uses in this call."
    assert res["ended"] is None and res["tool_caps"]["refused"] == {"set_climate": 1}


def test_text_drive_the_81st_call_ends_the_call_with_tool_cap_and_the_snapshot_is_recorded(tmp_path):
    res, page, lines = _drive(tmp_path, [f"t{i % 8}" for i in range(200)])   # 8 tools x 10 uses: only the overall cap bites
    assert res["ended"] == END_REASON == "tool_cap"
    assert len(page.ran) == 80                                                  # the 81st was not run
    snap = res["tool_caps"]
    assert snap["total"] == 80 and snap["ended"]["n"] == 81 and snap["end_reason"] == "tool_cap"
    assert sum(len(ln["assistant"]["tools"]) for ln in lines) == 80             # the record keeps what ran


# ---------------------------------------------------------------- the Live voice drive's dispatch
class _Session:
    def __init__(self):
        self.sent = []

    async def send_tool_result(self, call_id, name, result, parts=None):
        self.sent.append((name, result))


class _Voice(VoiceDrive):
    """VoiceDrive with only what _run_tools touches."""

    def __init__(self):
        self.page, self.session, self._tool_calls, self.ended = _Page(), _Session(), [], None
        self.stop, self.page_lock = asyncio.Event(), asyncio.Lock()
        self._world_s, self._route_wait = 1.0, False
        self.caps = ToolCapCounter(limits_for_world(ROOT))
        self._hold_on = lambda: None


def test_voice_drive_a_tools_21st_call_is_refused_with_the_receipt_and_another_tool_still_runs():
    v = _Voice()
    asyncio.run(v._run_tools([{"id": str(i), "name": "set_climate", "args": {}} for i in range(21)] + [{"id": "w", "name": "set_wipers", "args": {}}]))
    assert v.page.ran.count("set_climate") == 20 and v.page.ran.count("set_wipers") == 1
    assert v.session.sent[20] == ("set_climate", {"ok": False, "error": RECEIPT})   # the model's toolResponse is the receipt
    assert v.session.sent[21][0] == "set_wipers" and v.session.sent[21][1]["ok"] is True
    assert v.ended is None and not v.stop.is_set()


def test_voice_drive_the_81st_call_ends_the_call_with_tool_cap_and_the_snapshot_is_kept():
    v = _Voice()
    asyncio.run(v._run_tools([{"id": str(i), "name": f"t{i % 8}", "args": {}} for i in range(85)]))
    assert v.ended == "tool_cap" and v.stop.is_set()
    assert len(v.page.ran) == 80 and len(v.session.sent) == 80                  # the 81st was not run and not answered
    snap = v.caps.snapshot()
    assert snap["total"] == 80 and snap["end_reason"] == "tool_cap" and snap["ended"]["n"] == 81
