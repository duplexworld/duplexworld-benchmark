# HomeWorld unit tests (geometry, the stub walk's path, the fixtures, Live wire messages, prices)
import asyncio
import json

from homeworld.runtime.transports import HomeLiveSession, TurnComplete, WallClock, live_usage_usd
from homeworld.sim.fake import load_fixture
from homeworld.sim.geometry import CAMERA_DY, aim, project
from homeworld.user.camera import PathClock, ScenePath, Station, near_reachable, route


def test_project_and_aim_centre():
    stand = {"x": 0.0, "y": 0.91, "z": 0.0}
    tgt = {"x": 2.0, "y": 1.2, "z": 1.0}
    yaw, hz = aim(stand, tgt, 0.91 + CAMERA_DY)
    u, v, d = project({"x": 0, "y": 0.91 + CAMERA_DY, "z": 0}, yaw, hz, tgt, 768, 432)
    assert abs(u - 0.5) < 1e-6 and abs(v - 0.5) < 1e-6 and d > 0


def test_path_catmull_rom_and_hold():
    st = [Station("a", 0, 0, 0, 0, 1.0), Station("b", 1, 0, 90, 10, 1.0), Station("c", 1, 2, 0, 0, None)]
    p = ScenePath("x", st, 0.9)
    assert p.pose_at(0.5).label == "a" and not p.pose_at(0.5).walking
    t0, t1 = p.station_window("b")
    mid = p.pose_at(t0 - 0.01)
    assert mid.walking and abs(mid.x - 1) < 0.05
    assert p.pose_at(1e6).label == "c"
    c = PathClock(0.0)
    c.advance(1.0)
    c.held = True
    assert c.advance(5.0) == 1.0


def test_route_avoids_holes():
    reach = [{"x": x * 0.25, "z": z * 0.25} for x in range(0, 9) for z in range(0, 9) if not (x == 4 and z < 8)]
    pts = route(reach, {"x": 0, "z": 0}, {"x": 2.0, "z": 0})
    assert pts and all(near_reachable(p["x"], p["z"], reach) for p in pts)
    assert max(p["z"] for p in pts) >= 2.0  # goes round the wall at x = 1.0


def test_usage_price():
    usd = live_usage_usd({"promptTokenCount": 1000, "promptTokensDetails": [{"modality": "IMAGE", "tokenCount": 1000}],
                          "responseTokenCount": 100, "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 100}]})
    assert abs(usd - (1000 * 1.0 + 100 * 12.0) / 1e6) < 1e-12


def test_live_session_messages():
    """The home wire sends clientContent turns and final-only tool responses with scheduling at the FunctionResponse level."""
    sent = []

    class WS:
        async def send(self, text):
            sent.append(json.loads(text))

    s = HomeLiveSession(api_key="k", setup_msg={"setup": {"model": "m"}}, clock=WallClock())
    s.wire._ws, s.wire._accepted = WS(), True

    async def go():
        await s.send_user_text("Turn that lamp on.")
        await s.send_tool_responses([{"id": "c1", "name": "set_power", "result": {"on": True}},
                                     {"id": "c2", "name": "set_power", "result": {"error": "x"}}])
        await s.send_frame(b"\xff\xd8abc")

    asyncio.run(go())
    assert sent[0] == {"clientContent": {"turns": [{"role": "user", "parts": [{"text": "Turn that lamp on."}]}], "turnComplete": True}}
    frs = sent[1]["toolResponse"]["functionResponses"]
    assert frs[0]["scheduling"] == "WHEN_IDLE" and "scheduling" not in frs[0]["response"] and "willContinue" not in frs[0]
    assert "error" in frs[1]["response"]
    assert sent[2]["realtimeInput"]["mediaResolution"] == {"level": "MEDIA_RESOLUTION_HIGH"}
    s.wire._ws = None


def test_fixtures_have_devices():
    b = load_fixture("FloorPlan311")
    types = [o["objectType"] for o in b["objects"]]
    assert types.count("DeskLamp") == 2 and "Television" in types and b["reachable"]
    h = load_fixture("ArchitecTHOR-Test-03")
    assert {"FloorLamp", "Television", "Microwave", "Faucet"} <= {o["objectType"] for o in h["objects"]}


def test_live_session_next_event_zero_timeout_returns_queued_items():
    async def go():
        s = HomeLiveSession(api_key="unused", setup_msg={"setup": {}}, clock=WallClock())
        s.queue.put_nowait(TurnComplete(1.0))
        first = await s.next_event(0.0)
        second = await s.next_event(0.0)
        return first, second

    first, second = asyncio.run(go())
    assert isinstance(first, TurnComplete) and second is None
