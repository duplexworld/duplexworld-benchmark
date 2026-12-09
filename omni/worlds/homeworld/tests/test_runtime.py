# HomeWorld runtime tests: settings, read-out, the event loop under a slow sidecar, offline calls in every setting, stops
import asyncio
import base64
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from hw_kit import WORLD, call, persona, settings

from homeworld.runtime.run import build_call
from homeworld.runtime.settings import live_setup
from homeworld.runtime.transports import WallClock
from homeworld.sim.readout import build_readout, view_rows
from homeworld.sim.sidecar import AsyncWorld
from tau2.user.spoken_lines import SpokenUser, VoiceTrack
from tau2.voice.audio_native.gemini.live_config import GEMINI_MODEL_CAPS, validate_for

TOOL = {"name": "list_devices", "description": "d", "parameters": {"type": "object", "properties": {}, "required": []},
        "background": True, "returns_image": False}

AV_LABELS = ("video", "video_zoom", "video_screen_text")  # a task is seen through the user's glasses: video stays on


def _rows(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


# ---------------------------------------------------------------- settings and read-out



def test_settings_that_cannot_reach_the_assistant_fail_clearly():
    from homeworld.runtime.settings import call_settings
    from tau2.worlds import WorldError

    with pytest.raises(WorldError, match="without video"):
        call_settings(WORLD, "home_e03_first_light", dict(settings("screen_text"), zoom=True))
    with pytest.raises(WorldError, match="unknown call keys"):
        call("home_e03_first_light", "video", colour="red")
    with pytest.raises(WorldError, match="unknown call keys"):  # the tool call cap is gone
        call("home_e03_first_light", "video", max_tool_calls_per_turn=6)
    stills = call_settings(WORLD, "home_e03_first_light", dict(settings("video"), frame_in_context=True, frame_in_tool_reply=True))
    assert stills.frame_in_context and stills.label == "video"  # world.label_settings: the stills switches never name a folder


def test_readout_lists_devices_in_frame_left_to_right():
    cam = {"x": 0.0, "y": 1.5, "z": 0.0}
    devs = [{"id": "lamp_1", "name": "floor lamp", "type": "floor lamp", "object_id": "A", "controls": ["power"]},
            {"id": "lamp_2", "name": "desk lamp", "type": "desk lamp", "object_id": "B", "controls": ["power"]},
            {"id": "tv_1", "name": "TV", "type": "television", "object_id": "C", "controls": ["power"]}]
    objs = [{"objectId": "A", "objectType": "FloorLamp", "center": {"x": -0.2, "y": 1.4, "z": 2.4}, "isToggled": False, "visible": True},
            {"objectId": "B", "objectType": "DeskLamp", "center": {"x": 1.0, "y": 1.0, "z": 3.0}, "isToggled": True, "visible": True},
            {"objectId": "C", "objectType": "Television", "center": {"x": 0.0, "y": 1.2, "z": -3.0}, "isToggled": False}]  # behind
    rows = view_rows(devs, objs, cam, 0.0, 0.0, width=1280, height=720, vfov_deg=60.0)
    assert [r["id"] for r in rows] == ["lamp_1", "lamp_2"]
    text = build_readout(rows, room="living room", walking=False)  # default: as seen, no ids, no centre line
    assert text.splitlines()[0] == "Camera read-out (phone camera, living room)"  # no user name
    assert "- a lamp: off, centre, " in text and "- a lamp: on, right" in text  # no seen_as: a generic look, never the type name
    assert "lamp_1" not in text and "floor" not in text and "desk" not in text and "Centre of view" not in text
    assert text.endswith("Person filming: standing still")
    seen = build_readout(view_rows([dict(devs[0], seen_as="a tall lamp on a tripod")], objs, cam, 0.0, 0.0, width=1280, height=720,
                                   vfov_deg=60.0), room="living room", walking=False)
    assert "- a tall lamp on a tripod: off, centre, " in seen
    ids = build_readout(rows, room="living room", walking=True, style="ids")
    assert '- floor lamp "floor lamp" (lamp_1): off, centre, ' in ids and "(lamp_2): on, right" in ids
    assert "Centre of view: floor lamp (lamp_1)" in ids and ids.endswith("Person filming: walking")
    assert "\u2014" not in text and "\u2013" not in text


# ---------------------------------------------------------------- the event loop class fix
class _SlowWorld:
    kind = "slow"

    def pose(self, *a, **k):
        time.sleep(1.2)  # a slow sidecar render or teleport
        return {"ok": True}


class _RecWire:
    def __init__(self, clock):
        self.clock, self.t = clock, []

    async def send_audio(self, pcm):
        self.t.append(time.monotonic())
        return self.clock.now()


async def _mic_while(call):
    clock = WallClock()
    wire = _RecWire(clock)
    mic = SpokenUser(wire, clock, VoiceTrack(), voice_id="offline", synth=lambda s: b"\x00\x10" * 8000)
    mic.start_mic()
    await asyncio.sleep(0.3)
    await call()
    await asyncio.sleep(0.3)
    await mic.close()
    return max(b - a for a, b in zip(wire.t, wire.t[1:]))


def test_audio_keeps_flowing_while_the_sidecar_is_slow():
    aw = AsyncWorld(_SlowWorld())

    async def off_loop():
        await aw.call("pose", 0, 0, 0, 0, 0)
        await aw.call("pose", 0, 0, 0, 0, 0)

    gap = asyncio.run(_mic_while(off_loop))
    assert gap < 0.3, f"audio stalled {gap:.2f} s while the sidecar call ran"
    assert len(aw.slow) == 2  # both calls flagged as slow

    async def on_loop():  # the old bug, kept as the control: the same call made on the loop
        _SlowWorld().pose()

    assert asyncio.run(_mic_while(on_loop)) > 1.0


# ---------------------------------------------------------------- offline calls through the real loop
def _run(tmp_path, label, overrides=None, tweak=None, **opts):
    ep, world, raw = build_call(WORLD, "home_e03_first_light", settings(label), speed=6.0, world_kind="fake",
                                out=str(tmp_path / label / "record"), name=f"t_{label}", task_file=None, user_sim="scripted",
                                call_overrides=overrides, **opts)
    if tweak:
        tweak(ep)
    try:
        out = asyncio.run(ep.run())
    finally:
        world.stop()
        raw.close()
    return out, ep.rec.root


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    root = tmp_path_factory.mktemp("hw")
    return {s: _run(root, s) for s in AV_LABELS}














def test_cut_short_1006_is_recorded(tmp_path):
    out, root = _run(tmp_path, "video", close_at_s=12.0, close_code=1006)
    assert out["ended_by"] == "cut_short_1006" and out["cut_short"]
    assert (root / "outcome.json").exists() and (root / "audio" / "user.wav").exists()


def test_budget_cap_stops_cleanly(tmp_path):
    out, root = _run(tmp_path, "video", budget_usd=0.02)
    assert out["ended_by"] == "budget" and (root / "outcome.json").exists()


def test_stall_watchdog_ends_a_silent_call(tmp_path):
    def mute(ep):
        ep.session.wire.assistant.mute = True

    out, root = _run(tmp_path, "video", overrides={"stall_watchdog_s": 6.0}, tweak=mute)
    assert out["ended_by"] == "stalled" and out["cut_short"]








def test_a_record_folder_is_never_overwritten(tmp_path):
    from tau2.worlds import WorldError

    _run(tmp_path, "video", budget_usd=0.02)
    with pytest.raises(WorldError, match="exists"):
        build_call(WORLD, "home_e03_first_light", settings("video"), out=str(tmp_path / "video" / "record"), task_file=None)


def test_a_live_call_is_refused_before_anything_starts_without_its_key(tmp_path, monkeypatch):
    from tau2.worlds import WorldError

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # conftest disables the key files: nothing can be billed
    with pytest.raises(WorldError, match="GEMINI_API_KEY"):
        build_call(WORLD, "home_e03_first_light", settings("video"), live=True, out=str(tmp_path / "r"), ledger_cap_usd=1e9)
    assert not (tmp_path / "r").exists()  # no record folder, no sidecar, no socket


def test_a_live_call_is_refused_before_anything_starts_with_an_old_voice_name(tmp_path, monkeypatch):
    """voice policy: a persona that is not jessica, sarah or roger (an old per-world name, a raw
 id) stops the call before anything starts; the voice comes only from tau2.user.voices."""
    from tau2.worlds import WorldError

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")  # never used: the call stops before any socket
    with pytest.raises(WorldError, match="old per-world voice name"):
        build_call(WORLD, "home_e03_first_light", settings("video"), live=True, out=str(tmp_path / "r"), ledger_cap_usd=1e9,
                   voice_persona="maya")
    assert not (tmp_path / "r").exists()  # no record folder, no sidecar, no socket


def test_the_harness_run_call_runs_the_entry_offline(tmp_path):
    from tau2.worlds import run_call

    assert WORLD.config["world"]["default_scenario"] == "home_e03_first_light" and WORLD.label_settings == ("video", "zoom", "screen_text")
    out = run_call(WORLD, "home_e03_first_light", ["zoom=true"], name="t_run_call", out=str(tmp_path / "record"), speed=6.0,
                   world_kind="fake", task_file=None, user_sim="scripted", budget_usd=0.02)
    assert out["ended_by"] == "budget" and out["settings_label"] == "video_zoom" and out["mode"] == "fake"


# ---------------------------------------------------------------- the turn rule (REVIEW_SAMPLES item 4)
def test_interrupted_generation_never_settles_an_owed_reply():
    from homeworld.runtime.episode import HomeEpisode

    ep = HomeEpisode.__new__(HomeEpisode)
    ep.session = SimpleNamespace(play_end=0.0)
    ep.rec = SimpleNamespace(write=lambda *a, **k: None)
    ep.clock = SimpleNamespace(now=lambda: 0.0)
    ep.settings = SimpleNamespace(post_tool_idle_s=1.5, user_gap_s=1.0)
    ep.pending_calls, ep.gen_open, ep.gen_start_t, ep.gen_interrupted, ep.gen_text, ep.gen_tools = {}, False, None, False, [], []
    ep.transcript, ep.current_ask, ep.n_assistant_lines, ep.last_activity_t, ep.had_tools_since_user = [], None, 0, 0.0, False
    ep.reply_owed = (10.0, "user")
    ep._activity(9.5)  # a generation that began before the user's line ended ...
    ep.gen_interrupted = True
    ep._close_generation(10.2)  # ... and its turnComplete after "interrupted"
    assert ep.reply_owed is not None and not ep.assistant_idle(20.0)
    ep._activity(11.0)
    ep.gen_text.append("Done, the lamp is on.")
    ep._close_generation(12.0)
    assert ep.reply_owed is None and ep.assistant_idle(13.1) and not ep.assistant_idle(12.5)


def test_her_next_line_keeps_tau_voices_two_gaps():
    """Tau Voice: she speaks once the assistant has been quiet user_gap_s (1.0 s) and her own last line ended
 user_self_gap_s (5.0 s) ago; her opening is not held."""
    from homeworld.runtime.episode import HomeEpisode

    ep = HomeEpisode.__new__(HomeEpisode)
    ep.session = SimpleNamespace(play_end=0.0)
    ep.settings = SimpleNamespace(post_tool_idle_s=1.0, user_gap_s=1.0, user_self_gap_s=5.0)
    ep.pending_calls, ep.gen_open, ep.reply_owed, ep.had_tools_since_user = {}, False, None, False
    ep.last_activity_t, ep.last_user_t1 = 0.0, -1.0
    assert ep.user_may_speak(1.0)  # no line yet: only the assistant's quiet counts
    ep.last_user_t1, ep.last_activity_t = 10.0, 11.5  # her line ended at 10.0, a short reply ended at 11.5
    ep.session.play_end = 11.5
    assert ep.assistant_idle(12.6) and not ep.user_may_speak(12.6) and not ep.user_may_speak(14.9)
    assert ep.user_may_speak(15.0)
    ep.last_activity_t = ep.session.play_end = 14.5  # a longer reply: the assistant's 1.0 s decides
    assert not ep.user_may_speak(15.2) and ep.user_may_speak(15.5)
    ep.settings.user_self_gap_s = 0.0  # off
    ep.last_activity_t = ep.session.play_end = 11.5
    assert ep.user_may_speak(12.5)


# ---------------------------------------------------------------- the real wire's message shapes (no network)
class _FakeWS:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(json.loads(text))


def test_live_session_sends_the_call_message_shapes():
    from homeworld.runtime.transports import HomeLiveSession

    cs = call("home_e03_first_light", "video")
    msg = live_setup(cs, [dict(TOOL, name="set_power")], "x")
    s = HomeLiveSession(api_key="offline-test", setup_msg=msg, clock=WallClock(), media_resolution=cs.media_resolution)
    ws = _FakeWS()
    s.wire._ws, s.wire._accepted = ws, True
    jpeg = b"\xff\xd8" + b"\x00" * 64
    part = {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}

    async def go():
        await s.send_frame(jpeg)
        await s.send_context([{"text": "Camera read-out"}, part])
        await s.send_tool_responses([{"id": "fc_1", "name": "set_power", "result": {"device_id": "lamp_1", "on": True}, "parts": [part]}])

    asyncio.run(go())
    video, ctx, tool = ws.sent
    assert video["realtimeInput"]["mediaResolution"] == {"level": "MEDIA_RESOLUTION_HIGH"}
    assert ctx["clientContent"]["turnComplete"] is False and ctx["clientContent"]["turns"][0]["parts"][1] == part
    fr = tool["toolResponse"]["functionResponses"][0]
    assert fr["parts"] == [part] and fr["response"] == {"output": {"device_id": "lamp_1", "on": True}} and fr["scheduling"] == "WHEN_IDLE"


# ---------------------------------------------------------------- no spoken repeat after a tool reply
def _tool_ep(cs):
    from homeworld.runtime.episode import HomeEpisode

    sent, rows = [], []

    class _S:
        play_end = 0.0

        async def send_tool_responses(self, rs):
            sent.append([dict(r) for r in rs])
            return 5.0

        async def send_context(self, parts):
            sent.append(("context", parts))
            return 5.0

    ep = HomeEpisode.__new__(HomeEpisode)
    ep.session, ep.settings = _S(), cs
    ep.rec = SimpleNamespace(write=lambda k, r: rows.append((k, r)), root=Path("."))
    ep.clock = SimpleNamespace(now=lambda: 5.0)
    ep.stop_event = asyncio.Event()
    ep.pending_calls, ep.current_ask, ep.tool_rows, ep.n_tool_img = {}, None, [], 0
    ep.user_turns, ep.turn_calls = 0, {}  # no tool call cap; the per-request counters
    ep.reply_owed, ep.last_activity_t, ep.n_silent_replies, ep.n_tool_ctx_img = (4.0, "user"), 0.0, 0, 0

    async def fake_exec(c):
        return {"devices": []} if c["name"] == "list_devices" else {"device_id": "lamp_1", "on": True}, {"t": 5.0, "call_id": c["id"], "name": c["name"]}, None

    ep._exec = fake_exec
    return ep, sent


@pytest.mark.parametrize("spoke,names,want", [
    ("I see both a table lamp and a floor lamp. Which one would you like me to turn on?", ["list_devices"], "SILENT"),
    ("Let me check your devices.", ["list_devices"], "WHEN_IDLE"),
    ("", ["list_devices"], "WHEN_IDLE"),
    ("Which one would you like?", ["set_power"], "WHEN_IDLE"),
    ("Which one would you like?", ["list_devices", "set_power"], "WHEN_IDLE"),
])
def test_readonly_reply_after_a_question_goes_silent(spoke, names, want):
    from homeworld.runtime.transports import ToolCallBatch

    ep, sent = _tool_ep(call("home_e03_first_light", "voice", silent_readonly_after_question=True))
    calls = [{"id": f"c{i}", "name": n, "args": {"device_id": "lamp_1", "on": True}} for i, n in enumerate(names)]
    for c in calls:
        ep.pending_calls[c["id"]] = c["name"]
    asyncio.run(ep._run_tools(ToolCallBatch(5.0, calls), spoke))
    assert {r["scheduling"] for r in sent[0]} == {want} and not ep.pending_calls
    assert ep.reply_owed == ((4.0, "user") if want == "SILENT" else (5.0, "tool"))
    assert all(r["scheduling"] == want for r in ep.tool_rows)


def test_spoken_repeat_after_a_tool_reply_is_counted():
    from homeworld.runtime.episode import HomeEpisode

    ep = HomeEpisode.__new__(HomeEpisode)
    ep.rec = SimpleNamespace(write=lambda *a, **k: None)
    ep.clock = SimpleNamespace(now=lambda: 0.0)
    ep.repeats, ep.last_user_t1, ep.last_tool_reply_t = [], 28.0, 30.69
    ep.last_spoken_gen = {"t0": 29.356, "text": "I see both a table lamp and a floor lamp. Which one would you like me to turn on?",
                          "tools": ["list_devices"]}
    assert ep._repeat_of(34.328, "I see both a table lamp and a floor lamp. Which one would you like me to turn on?") is not None
    assert ep._repeat_of(34.328, "Done, the floor lamp is on.") is None
    ep.last_user_t1 = 31.0  # the user spoke in between: a new answer, not a repeat
    assert ep._repeat_of(34.328, "I see both a table lamp and a floor lamp. Which one would you like me to turn on?") is None
    assert len(ep.repeats) == 1


def test_tool_images_also_go_in_as_client_content():
    """Fix 7: with tool_image_in_context after, each tool reply image goes again as a clientContent image right after
 the tool response."""
    from homeworld.runtime.transports import ToolCallBatch

    # the mechanism stays available as an option (off by default video only)
    ep, sent = _tool_ep(call("home_e03_first_light", "video_zoom", tool_image_in_context="after"))
    jpeg = b"\xff\xd8" + b"\x00" * 32

    async def zoom_exec(c):
        return {"target": "region", "note": "the close-up image is attached"}, {"t": 5.0, "call_id": c["id"], "name": "zoom"}, (Path("frames/z0001.jpg"), jpeg)

    ep._exec = zoom_exec
    ep.sent = lambda *a, **k: None
    ep.pending_calls["z1"] = "zoom"
    asyncio.run(ep._run_tools(ToolCallBatch(5.0, [{"id": "z1", "name": "zoom", "args": {"region": [0.4, 0.4, 0.6, 0.6]}}]), ""))
    assert sent[0][0]["parts"] and sent[1][0] == "context"
    parts = sent[1][1]
    assert parts[0]["text"].startswith("Camera picture from the zoom reply") and parts[1]["inlineData"]["mimeType"] == "image/jpeg"
    assert ep.n_tool_ctx_img == 1


@pytest.mark.parametrize("label", AV_LABELS)
def test_call_completes_with_full_record(calls, label):
    out, root = calls[label]
    assert out["ended_by"] and not out["cut_short"] and out["settings_label"] == label
    for f in ("poses.jsonl", "world_events.jsonl", "sent.jsonl", "transcript.jsonl", "tool_calls.jsonl", "events.jsonl", "setup.json",
              "outcome.json", "stages.json", "gemini_setup.json", "audio/user.wav", "audio/agent.wav"):
        assert (root / f).exists(), f
    tr = _rows(root / "transcript.jsonl")
    assert {r["speaker"] for r in tr} == {"user", "assistant"} and all(r["t1"] >= r["t0"] for r in tr)
    setup = json.loads((root / "setup.json").read_text())
    assert setup["settings_label"] == label and setup["settings"]["audio_visual"] is True
    assert out["mic_gap_max_s"] < 0.5
