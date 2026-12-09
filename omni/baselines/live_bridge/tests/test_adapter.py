"""The harness's real ``CalcGeminiAdapter`` (the ComputerUseWorld agent adapter) against the bridge.

Built and bound exactly as the harness's own adapter tests build it (``wire_fakes``: fake lane, sink, clock,
sender), with the model named ``gander``, and run tick by tick in real time: setup, user audio and frames
every tick, model audio in the played log, a front-model tool call answered through the lane (interim ack,
then the final), a delegation answered the same way, and the Luna usage priced by the harness's gate.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tau2.desktop.testing.wire_fakes import (
    PCM16K, FakeActionRecord, FakeArtifacts, FakeClock, FakeLane, FakePerception, FakeSender, FakeSetup,
    FakeSink,
)
from tau2.voice.audio_native.gemini.calc_adapter import CalcGeminiAdapter
from tau2.voice.audio_native.gemini.host_tools import HostToolRouter
from tau2.voice.audio_native.gemini.live_config import BundleSetup

from .conftest import TEST_KEY, Bridge
from .test_wire import JPEG, SETUP, price

TICK_MS = 200
SILENCE_TICK = b"\x00\x00" * (16000 * TICK_MS // 1000)


def test_calc_adapter_end_to_end(bridge: Bridge, tmp_path: Path):
    setup = FakeSetup(
        label="video", setup=BundleSetup.from_message(SETUP, tmp_path / "setup_sent.json"), frames_enabled=True,
        perception_tools=frozenset(), action_tools=frozenset({"echo"}), host_tools=frozenset(),
        ack_policy="interim_ack",
    )
    clock, sink, lane = FakeClock(), FakeSink(), FakeLane(FakeClock())
    lane.clock = clock
    adapter = CalcGeminiAdapter(
        tick_duration_ms=TICK_MS, audio_format=PCM16K, agent_setup=setup, send_audio_instant=False,
        transport="wire", endpoint=bridge.endpoint, api_key=TEST_KEY, model="gander",
    )
    adapter.bind(lane=lane, router=HostToolRouter(lane, frozenset()), perception=FakePerception(),
                 sender=FakeSender(), clock=clock, sink=sink, record_factory=FakeActionRecord,
                 artifacts=FakeArtifacts())
    adapter.connect("ignored prompt", [])
    try:
        assert adapter.setup_result.accepted
        calls, texts, played_nonzero, usage_records = [], [], 0, []
        completed: set[str] = set()
        for k in range(75):  # 15 s of call time
            frame = SimpleNamespace(agent_jpeg=JPEG, seq=k, t_resp=clock.now(), trigger="heartbeat", slot=None,
                                    long_side=1280, same_pixels_as=None)
            r = adapter.run_tick(SILENCE_TICK, k, video_frames=[frame] if k % 5 == 0 else None)
            calls += [tc for tc in r.tool_calls]
            played_nonzero += r.agent_played_24k["n_nonzero"]
            usage_records += r.usage_records
            texts += [e["payload"].get("text") for e in r.server_events if e.get("kind") == "output_transcript"]
            for tc in calls:
                if tc.id not in completed and tc.id in lane.records:
                    lane.complete(tc.id)
                    completed.add(tc.id)
            if any(t and t.startswith("backend: Done") for t in texts):
                break
        names = [(tc.id, tc.name) for tc in calls]
        assert ("fake_call_2", "echo") in names and any(i.startswith("dlg_") for i, _ in names), names
        assert played_nonzero > 20000  # the 1 s tone and the short replies were played
        assert "Hello from the fake backend." in texts
        assert any(t and t.startswith("tool_result: echo") and '"completed"' in t for t in texts), texts
        assert any(t and t.startswith("backend: Done") for t in texts), texts
        assert len(usage_records) == 2
        for u in usage_records:
            assert (u.input_tokens, u.output_tokens, u.input_text_tokens, u.output_text_tokens) == (1234, 56, 1234, 56)
            assert u.input_audio_tokens is None and u.output_audio_tokens is None
        usage_events = sink.of("usage")
        assert len(usage_events) == 2
        assert sum(price(p) for p in usage_events) == pytest.approx(2 * (1234 * 0.22e-6 + 56 * 1.32e-6))
        assert "live_setup" in sink.kinds() and sink.of("live_setup")[0]["model"] == "gander"
        assert {p["call_id"] for p in sink.of("tool_ack_sent")} == {"fake_call_2", "dlg_1"}
    finally:
        adapter.disconnect()
    (log,) = bridge.wait_closed(1)
    acks = [r for r in log if r["kind"] == "tool_response" and r["will_continue"] is True]
    finals = [r for r in log if r["kind"] == "tool_response" and r["will_continue"] is False]
    assert {r["id"] for r in acks} == {r["id"] for r in finals} == {"fake_call_2", "dlg_1"}
