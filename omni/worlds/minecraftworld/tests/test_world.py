# MinecraftWorld offline tests (no game, no keys, nothing billed): the world loads, every task
# validates, the prompts and tools build through the harness, and the engine form round-trips.
#   cd worlds/minecraftworld && ${MCW_ENGINE_PY:-../../var/envs/minestudio/bin/python} -m pytest tests -q -p no:cacheprovider
from __future__ import annotations

import sys
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src"))
sys.path.insert(0, str(WORLD / "src" / "runtime"))
import harness_link  # noqa: E402

harness_link.install()

import tasks_mc as T  # noqa: E402
from tau2.worlds import build_prompts, find_world, load_tools, resolve_settings, settings_label, to_gemini  # noqa: E402

IDS = [p.stem for p in sorted(T.SCENARIOS.glob("*.yaml"))]


def test_tasks_match_the_task_list():
    listed = [x.strip() for x in (WORLD.parents[1] / "tasks" / "minecraft.txt").read_text().splitlines() if x.strip()]
    assert len(IDS) == 68 and sorted(listed) == IDS


@pytest.mark.parametrize("tid", IDS)
def test_task_validates(tid):
    assert T.problems(T.load(tid), T.task_path(tid)) == []


def test_cue_mix_counts():
    mixes = [T.load(i)["cue_mix"] for i in IDS]
    assert set(mixes) == {"2A1V", "2V1A"}


def test_world_loads_and_label():
    w = find_world(WORLD)
    assert w.name == "minecraftworld" and w.runtime == "external" and w.entry == "runtime.run:run"
    assert settings_label(w, resolve_settings(w, [])) == "video_zoom"


@pytest.mark.parametrize("tid", IDS[::7])
def test_prompts_and_tools_build(tid):
    w = find_world(WORLD)
    s = resolve_settings(w, [])
    pr = build_prompts(w, tid, s)
    assert "World Policy: Overworld Survival" in pr.agent_system
    assert "<scenario>" in pr.user_system and "{{" not in pr.user_system
    doc = T.load(tid)
    for line in doc["user_prompt"]["audio_visual"]["facts"]:
        assert " ".join(line.split()) in pr.user_system
    tools = load_tools(w, s)
    names = {t["name"] for t in tools.agent}
    assert set(doc["tools"]) <= names
    assert set(doc["user_tools"]) <= {t["name"] for t in tools.user}
    decl = to_gemini([t for t in tools.agent if t["name"] in doc["tools"]])[0]["functionDeclarations"]
    assert {d["name"] for d in decl} == set(doc["tools"])


def test_zoom_off_drops_the_tool():
    w = find_world(WORLD)
    assert "zoom" not in {t["name"] for t in load_tools(w, resolve_settings(w, ["zoom=false"])).agent}


def test_engine_form():
    for tid in IDS[::5]:
        doc = T.load(tid)
        e = T.to_engine(doc)
        assert e["format"] == T.ENGINE_FORMAT and e["agent_edit_tools"] is True
        for s, s0 in zip(e["stages"], doc["stages"]):
            assert s["max_hold_s"] == s0["station"]["max_hold_s"] and "max_hold_s" not in s["station"]
            assert s["wrong_oracle"]["actions"] == s0["wrong_oracle"]


def test_interaction_state_busy_is_not_idle():
    """Gemini 4 Live: turnComplete with interactionStatus IN_PROGRESS is the agent BUSY (the tool call follows the lead-in);
    only IDLE is the end of its turn. 3.8 Live sends no status: every turnComplete is idle, as before."""
    sys.path.insert(0, str(WORLD / "engine"))
    from harness.live import call as L
    assert L.interaction_state({"turnComplete": True, "interactionStatus": "IN_PROGRESS"}) == "busy"
    assert L.interaction_state({"turnComplete": True, "interactionStatus": "IDLE"}) == "idle"
    assert L.interaction_state({"interactionStatus": "IDLE"}) == "idle"
    assert L.interaction_state({"turnComplete": True}) == "idle"        # 3.8 Live
    assert L.interaction_state({"generationComplete": True}) is None
    rig = object.__new__(L.LiveRig)
    rig.pending_tools, rig.playout_end, rig.cur, rig.in_progress_t = 0, 0.0, None, 100.0
    class C:
        t = 101.0
        def now(self): return self.t
    rig.clock = C()
    assert rig.copilot_busy()                       # lead-in ended, tool not yet called: busy, no reply timer
    rig.clock.t = 100.0 + L.IN_PROGRESS_MAX_S + 1
    assert not rig.copilot_busy()                   # the safety net
    rig.in_progress_t = None
    assert not rig.copilot_busy()


def test_silence_policy_notes_and_nudge():
    """the shared silence rule drives the player's notes: a note at 4 s of quiet, again every 4 s, a nudge at 12 s
    with nothing happening; a tool running or a screen change holds the nudge but not the note."""
    from tau2.user import silence as S
    c = S.SilenceClock(t0=0.0, world="minecraftworld", scene="your screen", agent="the copilot", tools_visible=False)
    assert c.poll(3.9) is None
    n1 = c.poll(4.1)
    assert n1.kind == "note" and "4 s" in n1.text
    assert c.poll(6.0) is None
    assert c.poll(8.2).kind == "note"
    nud = c.poll(12.2)
    assert nud.kind == "nudge" and "Check in now" in nud.text
    c2 = S.SilenceClock(t0=0.0, world="minecraftworld", scene="your screen", agent="the copilot", tools_visible=False)
    c2.scene_change(11.0)                        # something moved on the screen: no nudge
    assert c2.poll(12.5).kind == "note"
    st = c2.record()["settings"]
    assert (st["note_after_s"], st["nudge_after_s"], st["repeat_note_every_s"]) == (4.0, 12.0, 4.0)


def test_live_call_silence_tick_feeds_the_clock_and_notes_the_player():
    sys.path.insert(0, str(WORLD / "engine"))
    from types import SimpleNamespace
    from harness.live import call as L
    from tau2.user import silence as S
    notes = []
    now = [0.0]
    c = object.__new__(L.LiveStageCall)
    c.sil = S.SilenceClock(t0=0.0, world="minecraftworld", scene="your screen", agent="the copilot", tools_visible=False)
    c._sil_agent_on, c._sil_events_n = False, 0
    c.u = SimpleNamespace(note=notes.append)
    c.dx = SimpleNamespace(now=0.0)
    c.rig = SimpleNamespace(playout_end=0.0, cur=None, last_output_t=0.0, listen_rows=[], engine=SimpleNamespace(raw=SimpleNamespace(events=[])))
    for t in (1.0, 4.2):
        c.dx = SimpleNamespace(now=t)
        c.silence_tick()
    assert len(notes) == 1 and "(both quiet for 4 s" in notes[0]
    c.dx = SimpleNamespace(now=12.5)
    c.silence_tick()
    assert any("Check in now" in n for n in notes) and [r["kind"] for r in c.rig.listen_rows] == ["silence_note", "silence_nudge"]


def test_mic_says_one_line_at_a_time():
    """2026-12-09 SpokenUser keeps one ``_done`` future, so a backchannel started while a line
    was voiced replaced it and the first say timed out. MCMic.say now takes a lock: two concurrent says both finish, in order."""
    import asyncio
    sys.path.insert(0, str(WORLD / "engine"))
    from harness.live import call as L
    from tau2.user.spoken_lines import VoiceTrack

    class Wire:
        async def send_audio(self, pcm):
            return 0.0

    async def go():
        m = L.MCMic(Wire(), L.WallClock(), VoiceTrack(), voice_id="v", chunk_s=0.1, model_id="eleven_v4_turbo",
                    synth=lambda text: b"\x00\x00" * 16000 * 1, pace_with_clock=False)
        m.usd_per_1k_chars = 0.0
        a = asyncio.create_task(m.say("a line that is voiced", kind="line"))
        await asyncio.sleep(0.2)
        b = asyncio.create_task(m.say("mm-hm", kind="backchannel"))
        ra, rb = await asyncio.wait_for(asyncio.gather(a, b), 20)
        await m.close()
        return ra, rb

    ra, rb = asyncio.run(go())
    assert ra is not None and rb is not None and rb > ra
