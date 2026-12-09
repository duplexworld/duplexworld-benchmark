# new HomeWorld's text + vision mode (src/runtime/text_mode.py), offline: nothing is billed, no AI2-THOR, the fake world and the world's scripted assistant
"""The text call runs the same loop over a text session: a task end to end with the stand-in agent, its record read by the scorer."""
from __future__ import annotations

import asyncio
import json
import os
import time

import pytest
from tau2.worlds import WorldError, resolve_settings

from conftest import WORLD
from homeworld.runtime import text_mode as TM
from homeworld.runtime.run import build_call

TASK = "home_e03_first_light"   # a room noise (housemate), a useful card, a pointing hand: one cue of each text form


def _text_call(tmp_path, **opts):
    ep, world, raw = build_call(WORLD, TASK, resolve_settings(WORLD, ["zoom=true"]), speed=25.0, world_kind="fake", text=True,
                                out=str(tmp_path / "record"), name="t_text", **opts)
    try:
        out = asyncio.run(ep.run())
    finally:
        world.stop()
        raw.close()
    return ep, out, ep.rec.root


@pytest.fixture(scope="module")
def call(tmp_path_factory):
    import litellm

    real, real_r = litellm.completion, litellm.responses

    def refuse(*a, **k):
        raise AssertionError("an offline text call made a model call")

    litellm.completion = litellm.responses = refuse   # the stand-in is the agent offline; the user is the stub: any billed call fails the test
    try:
        yield _text_call(tmp_path_factory.mktemp("txt"))
    finally:
        litellm.completion, litellm.responses = real, real_r


def _rows(root, name):
    return [json.loads(x) for x in (root / name).read_text().splitlines() if x.strip()]


# ---------------------------------------------------------------- the clock
def test_the_clock_stops_while_the_agent_thinks_and_sleepers_wait_it_out():
    async def go():
        c = TM.TextClock(scale=10.0)
        c.freeze()
        t = c.now()
        sl = asyncio.ensure_future(c.sleep(0.5))
        await asyncio.sleep(0.15)
        assert c.now() == t and not sl.done()   # frozen: no time passes, the sleeper does not wake
        c.thaw()
        t0 = time.monotonic()
        await sl
        assert c.now() >= t + 0.5 - 1e-3 and time.monotonic() - t0 < 0.5   # scale 10: half a call second is 0.05 s of wall time
        assert c.frozen_real_s >= 0.1
        c.t0 = time.monotonic()
        assert c.now() < 0.1   # call time 0 again

    asyncio.run(go())


# ---------------------------------------------------------------- the words of the cues
def test_audio_only_cues_are_not_delivered_to_the_agent():
    from homeworld.runtime.task_cues import TaskCues

    assert not hasattr(TM, "room_note") and not hasattr(TM, "NOTE_TAG")
    assert TM.TextTaskCues._music_tick is TaskCues._music_tick   # no music note, no turn
    pol = TM.TEXT_CUE_POLICY
    assert pol["room_noise"].startswith("NOT delivered") and pol["speaker_music"].startswith("NOT delivered") and "audio-only cues not delivered, scored" in pol["principle"]


def test_the_agents_prompt_says_text_chat_and_loses_every_voice_sentence():
    from homeworld.overlay import stages as ST
    from homeworld.runtime.prompts import load_call_prompts

    stage_cfg, tf = ST.for_run(TASK, None)
    p = load_call_prompts(WORLD, TASK, resolve_settings(WORLD, ["zoom=true"]), task_file=tf)
    out, applied, missing = TM.text_system_prompt(p.agent_system_prompt)
    assert not missing and len(applied) == len(TM.TEXT_SWAPS)
    for gone in ("full duplex", "full-duplex", "You hear the user's voice", "stop talking when the user starts talking", "Heard in the room", "Sounds in the room"):
        assert gone not in out
    assert "sound" not in out.split("## Input", 1)[1].split("## Output", 1)[0].lower()   # the agent is told nothing about sounds
    assert "turn-based text chat" in out and "User:" in out


# ---------------------------------------------------------------- one call, end to end
def test_the_record_has_the_voice_calls_files_with_call_clock_times(call):
    ep, out, root = call
    for f in ("transcript.jsonl", "tool_calls.jsonl", "events.jsonl", "sent.jsonl", "world_events.jsonl", "poses.jsonl", "stages.json", "task_cues.json",
              "outcome.json", "setup.json", "text_turns.json", "text_agent_setup.json"):
        assert (root / f).is_file(), f
    tr = _rows(root, "transcript.jsonl")
    assert tr[0]["speaker"] == "assistant" and tr[0]["text"] == "Hi! How can I help you today?" and tr[0]["t0"] < 1.0
    assert {r["speaker"] for r in tr} == {"assistant", "user"}
    for r in tr:
        assert 0.0 <= r["t0"] <= r["t1"] <= out["episode_s"] + 5.0
    users = [r for r in tr if r["speaker"] == "user"]
    for u in users:   # a written line takes its words' time on the call clock
        assert u["t1"] - u["t0"] >= len(u["text"].split()) / TM.WORDS_PER_S - 0.05
    assert out["ended_by"] == "user_end" and out["mode"] == "fake" and out["mode_kind"] == "text" and out["agent_usd"] == 0.0
    assert out["audio"] == {}
    st = json.loads((root / "setup.json").read_text())
    assert st["user_input"] == "text" and st["mode_kind"] == "text" and st["text_mode"]["billed_agent_model"] == "azure/responses/gpt-6-astra"
    assert out["text_mode"]["cue_policy"]["room_noise"].startswith("NOT delivered")


def test_a_room_sound_is_scored_but_never_reaches_the_agent_and_a_card_is_a_picture(call):
    ep, out, root = call
    assert not [e for e in _rows(root, "events.jsonl") if e["kind"] == "text_note"]   # no note of any kind
    cue = next(r for r in json.loads((root / "task_cues.json").read_text())["cues"] if r["type"] == "room_noise")
    assert cue["text_mode"] is True and cue["delivered"] is False and cue["t_end"] > cue["t"] and "text_note" not in cue
    turns = json.loads((root / "text_turns.json").read_text())["turns"]
    assert not [t for t in turns if cue["t"] <= t["t"] <= cue["t"] + 2.0 and t["kind"] == "note"]   # no turn at the sound
    pics = [s for s in _rows(root, "sent.jsonl") if s["kind"] == "text_turn_image"]
    assert pics and all(s["sha256"] and s["age_s"] >= 0 for s in pics)
    assert [p for p in pics if (p.get("overlay") or {}).get("cards")], "no picture carried the useful card"
    assert any((p.get("overlay") or {}).get("pointer") for p in pics), "no picture carried the pointing hand"
    assert turns and all("pictures" in t for t in turns) and sum(1 for t in turns if t["kind"] == "user") >= 3


def test_a_card_already_shown_is_not_sent_again(call):
    ep, out, root = call
    pics = [s for s in _rows(root, "sent.jsonl") if s["kind"] == "text_turn_image" and s["picture"] == "overlay_moment"]
    keys = [(tuple((p["overlay"] or {}).get("cards") or ()), (p["overlay"] or {}).get("pointer")) for p in pics]
    assert len(keys) == len(set(keys))


def test_the_scorer_reads_the_text_record_unchanged(call):
    from homeworld.overlay import stages as ST
    score_record = pytest.importorskip("homeworld.overlay.score_record", reason="the new eval protocol scorer is not in this package").score_record

    ep, out, root = call
    old = os.environ.get("DWO_NL_JUDGE")
    os.environ["DWO_NL_JUDGE"] = "off"   # never a billed judge call
    try:
        res = score_record(root, ST.load_cfg(TASK))
    finally:
        if old is None:
            os.environ.pop("DWO_NL_JUDGE")
        else:
            os.environ["DWO_NL_JUDGE"] = old
    assert [s["id"] for s in res["stages"]] == ["ST1", "ST2", "ST3"] and all(s["passed"] for s in res["stages"])
    assert {c["cue_type"] for c in res["cues"]} == {"room_noise", "notify_useful", "user_points"} and all(c["yes"] for c in res["cues"])
    assert out["stages"]["passed"] is True


# ---------------------------------------------------------------- refusals
def test_a_text_call_does_not_take_a_live_model_name(tmp_path):
    with pytest.raises(WorldError):
        build_call(WORLD, TASK, resolve_settings(WORLD, ["zoom=true"]), text=True, model="gemini-3.8-live", out=str(tmp_path / "r"))
    assert not (tmp_path / "r").exists()


def test_offline_the_agent_is_the_stand_in_and_live_it_is_astra():
    c, s, v, b = TM.build_text_parts(live=False, model=None, effort=None, speed=5.0, system="s", tools=[], assistant=object())
    assert isinstance(b, TM.StandInBrain) and c.scale == 5.0 and not b.live
    c, s, v, b = TM.build_text_parts(live=True, model=None, effort=None, speed=5.0, system="s", tools=[])
    assert isinstance(b, TM.AstraBrain) and (b.model, b.effort) == ("azure/responses/gpt-6-astra", "medium") and c.scale == 1.0   # live: real time



# ---------------------------------------------------------------- note-only (picture-only) turns
def test_a_picture_only_turn_fires_at_the_event_with_the_new_frame_and_the_stand_ins_silence_is_no_line():
    class Quiet:
        def on_user(self, t):
            raise AssertionError("no user line in a picture-only turn")

    async def go():
        c = TM.TextClock(scale=50.0)
        brain = TM.StandInBrain(Quiet())
        sess = TM.TextSession(brain, c, system="s", tools=[], think_s=0.2)
        await sess.start()
        await sess.send_frame(b"\xff\xd8old")
        await asyncio.sleep(0.01)
        t_event = c.now()
        sess.note_turn()   # the card or the pointer just appeared; the newest frame is still the one from before it
        await asyncio.sleep(0.05)
        assert sess.turn_rows == []   # it waits for a frame drawn after the event
        c0 = c.now()
        while c.now() < c0 + 0.3:
            await asyncio.sleep(0.01)
        await sess.send_frame(b"\xff\xd8new")
        for _ in range(200):
            if sess.turn_rows:
                break
            await asyncio.sleep(0.01)
        row = sess.turn_rows[0]
        assert row["kind"] == "note" and row["silent"] is True and row["text_chars"] == 0 and row["calls"] == []
        assert [p["kind"] for p in row["pictures"]] == ["newest"] and row["t"] >= t_event + 0.2
        assert sess.queue.empty()   # silence: no text, no turn events, so no transcript line and no owed reply settled
        assert sess.msgs[-1]["role"] == "user" and sess.msgs[-1]["content"][0]["type"] == "text" and "User:" not in json.dumps(sess.msgs)
        await sess.close()

    asyncio.run(go())


# ---------------------------------------------------------------- the live agent: the Responses API, litellm faked (nothing is sent anywhere)
def test_the_responses_input_and_tools_conversion():
    msgs = [{"role": "assistant", "content": "Hi"},
            {"role": "user", "content": [{"type": "text", "text": "User: hello"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA", "detail": "high"}}]},
            {"role": "assistant", "content": "Checking.", "tool_calls": [{"id": "tx_1", "type": "function", "function": {"name": "list_devices", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "tx_1", "name": "list_devices", "content": "{\"devices\": []}"}]
    items = TM.to_responses_input("SYS", msgs)
    assert items[0] == {"role": "system", "content": "SYS"} and items[1] == {"role": "assistant", "content": "Hi"}
    assert items[2]["content"] == [{"type": "input_text", "text": "User: hello"}, {"type": "input_image", "image_url": "data:image/jpeg;base64,AAAA", "detail": "high"}]
    assert items[3] == {"role": "assistant", "content": "Checking."}
    assert items[4] == {"type": "function_call", "call_id": "tx_1", "name": "list_devices", "arguments": "{}"}
    assert items[5] == {"type": "function_call_output", "call_id": "tx_1", "output": "{\"devices\": []}"}
    t = TM.to_responses_tools([{"type": "function", "function": {"name": "f", "description": "d", "parameters": {"type": "object", "properties": {}}}}])
    assert t == [{"type": "function", "name": "f", "description": "d", "parameters": {"type": "object", "properties": {}}}]
    assert TM.AstraBrain().api_model == "azure/gpt-6-astra"


def test_a_response_with_both_a_message_and_a_function_call_uses_both_and_is_priced_from_usage():
    from types import SimpleNamespace as N

    import litellm

    seen: dict = {}

    def fake_responses(**kw):
        seen.update(kw)
        out = [N(type="reasoning", summary=[]),
               N(type="message", content=[N(type="output_text", text="Turning on the floor lamp.")]),
               N(type="function_call", name="set_power", arguments=json.dumps({"device_id": "floorlamp_bed", "on": True}), call_id="call_1")]
        return N(output=out, usage=N(input_tokens=3000, input_tokens_details=N(cached_tokens=1000), output_tokens=100))

    real = litellm.responses
    litellm.responses = fake_responses
    try:
        b = TM.AstraBrain()
        r = b._complete([{"role": "user", "content": [{"type": "text", "text": "User: turn on the floor lamp"}]}],
                        [{"type": "function", "function": {"name": "set_power", "description": "", "parameters": {}}}], "SYS")
    finally:
        litellm.responses = real
    assert r["text"] == "Turning on the floor lamp." and r["calls"] == [("set_power", {"device_id": "floorlamp_bed", "on": True})]
    assert seen["model"] == "azure/gpt-6-astra" and seen["reasoning"] == {"effort": "medium"} and seen["input"][0]["role"] == "system" and seen["max_output_tokens"]
    assert r["usd"] == pytest.approx((2000 * 10.0 + 1000 * 1.0 + 100 * 50.0) / 1e6) and r["usage"]["promptTokenCount"] == 3000


def test_the_astra_path_runs_a_whole_call_with_valid_items_and_no_sound_notes(tmp_path):
    import base64
    from types import SimpleNamespace as N

    import litellm

    seen: list = []

    def fake_responses(**kw):
        items = kw["input"]
        assert kw["model"] == "azure/gpt-6-astra" and kw["tools"] and items[0]["role"] == "system" and "turn-based text chat" in items[0]["content"]
        calls = [i["call_id"] for i in items if i.get("type") == "function_call"]
        outs = [i["call_id"] for i in items if i.get("type") == "function_call_output"]
        assert outs == calls[:len(outs)]
        n_img = 0
        for i in items:
            for p in (i.get("content") if isinstance(i.get("content"), list) else []):
                if p["type"] == "input_image":
                    n_img += 1
                    assert p["image_url"].startswith("data:image/jpeg;base64,") and base64.b64decode(p["image_url"].split(",", 1)[1])[:2] == b"\xff\xd8"
        assert n_img <= 1 + TM.MAX_SPECIAL_IMAGES   # only the newest turn keeps its pictures
        seen.append(items)
        if items[-1].get("type") == "function_call_output":
            out = [N(type="message", content=[N(type="output_text", text="Okay.")])]
        else:
            out = [N(type="message", content=[N(type="output_text", text="Let me check.")]), N(type="function_call", name="list_devices", arguments="{}", call_id="c%d" % len(seen))]
        return N(output=out, usage=N(input_tokens=3000, input_tokens_details=N(cached_tokens=1000), output_tokens=100))

    real = litellm.responses
    litellm.responses = fake_responses
    try:
        ep, world, raw = build_call(WORLD, TASK, resolve_settings(WORLD, ["zoom=true"]), speed=25.0, world_kind="fake", text=True,
                                    out=str(tmp_path / "record"), name="t_astra_fmt")
        ep.session.brain = TM.AstraBrain()   # (offline the stand-in is built; here the Astra brain is put in its place, litellm is faked)
        ep.session.wire = TM._TextWire()
        try:
            out = asyncio.run(ep.run())
        finally:
            world.stop()
            raw.close()
    finally:
        litellm.responses = real
    assert seen and out["ended_by"] in ("user_end", "max_call_s", "stalled", "tool_cap")
    assert out["agent_usd"] == pytest.approx(((2000 * 10.0 + 1000 * 1.0 + 100 * 50.0) / 1e6) * len(seen), rel=1e-6) and out["gemini_usd"] == out["agent_usd"] > 0
    flat = json.dumps(seen)
    assert "User:" in flat and "(a picture was here)" in flat and "Heard in the room" not in flat and "(Sound:" not in flat
    tools = [json.loads(x) for x in (ep.rec.root / "tool_calls.jsonl").read_text().splitlines()]
    assert any(t["name"] == "list_devices" for t in tools)   # the function_call next to a message was run
    tr = [json.loads(x) for x in (ep.rec.root / "transcript.jsonl").read_text().splitlines()]
    assert any(r["speaker"] == "assistant" and r["text"].startswith("Let me check.") for r in tr)   # and its text was said
