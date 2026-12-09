# offline tests of the lab sound engine (no network, no billed call)
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

SOUND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOUND))

import lab_sound as ls  # noqa: E402

SR = 16000
TICK = 6400
LIB_OK = (SOUND / "library" / "manifest.json").exists()
BANK_OK = (SOUND / "bystanders" / "rendered" / "computeruseworld" / "manifest.json").exists()
need_lib = pytest.mark.skipif(not LIB_OK, reason="library not built")
need_bank = pytest.mark.skipif(not BANK_OK, reason="bank not rendered")


def run(scene, seconds, observe=None):
    out, evs = bytearray(), []
    for k in range(int(seconds * 5)):
        t = k * 0.2
        if observe is not None and scene.live is not None:
            scene.live.observe_user(t, observe(t))
        pcm, e = scene.window(t, TICK)
        if scene.live is not None:
            scene.live.wait_idle()
        out += pcm
        evs += e
    return np.frombuffer(bytes(out), "<i2").astype(np.float32) / 32768, evs


def active_db(x):
    fr = x[: len(x) // 160 * 160].reshape(-1, 160)
    e = (fr ** 2).mean(1)
    db = 10 * np.log10(e + 1e-12)
    k = db > db.max() - 30
    return 10 * math.log10(e[k].mean())


def test_all_off_is_silent_and_false():
    s = ls.SoundScene.from_toggles(world="computeruseworld")
    assert not s
    pcm, ev = s.window(3.0, TICK)
    assert pcm == bytes(TICK) and ev == []
    assert s.user_note() is None


def test_bad_toggle_refused():
    with pytest.raises(ValueError):
        ls.SoundScene(world="computeruseworld", sounds="loud")


def test_banks_are_world_level_and_clean():
    for f in (SOUND / "bystanders" / "banks").glob("*.yaml"):
        text = f.read_text()
        assert "\u2014" not in text and "\u2013" not in text and " " + "-" * 2 + " " not in text, f
        b = yaml.safe_load(text)
        lines = [x["text"] for g in ("news", "ads") for x in b["tv"][g]]
        lines += [ln["text"] for e in b["colleagues"]["exchanges"] for ln in e["lines"]]
        ons = [x["on_topic"] for g in ("news", "ads") for x in b["tv"][g]] + [e["on_topic"] for e in b["colleagues"]["exchanges"]]
        assert sum(ons) < len(ons) / 2, f"{f.name}: most lines must be off topic"
        assert all("{fact}" in t["text"] for t in b["live"]["fact_templates"])
        assert b["tv"]["note_for_user"] and b["colleagues"]["note_for_user"]


@need_lib
def test_manifest_licences_and_hashes():
    m = json.loads((SOUND / "library" / "manifest.json").read_text())
    for it in m["items"]:
        lic = it["licence"]
        assert not any(bad in lic for bad in ("NC", "ND", "SA")), it["id"]
        assert lic in ("CC0", "Public domain", "Public Domain") or lic.startswith("CC BY"), it["id"]
        assert it["author"] and (it["page_url"] or it["source"].startswith("ours")), it["id"]
        ls.load_asset(it)  # sha256 checked
    used = {lid for p in ls.PRESETS.values() for lid, _ in p["bed"]} | {v for p in ls.PRESETS.values() for v in p["events"].values()}
    assert used <= {it["id"] for it in m["items"]}


@need_lib
@pytest.mark.parametrize("world", ["computeruseworld", "homeworld"])
def test_room_bed_level_and_loop(world):
    s = ls.SoundScene(world=world, sounds="room", seed=1, user_tts_model="eleven_v3")
    x, ev = run(s, 40)
    assert ev and ev[0]["phase"] == "start" and ev[0]["kind"] == "room"
    rms = 20 * math.log10(np.sqrt(np.mean(x[3 * SR:] ** 2)))
    assert abs(rms - (s.ref - 25.0)) < 1.5
    assert np.abs(x[3 * SR:]).min() < 0.5 and np.sqrt(np.mean(x[3 * SR:] ** 2)) > 0  # never silent after fade-in


@need_lib
def test_play_sound_receipts_and_refusals():
    s = ls.SoundScene(world="computeruseworld", sounds="room", seed=1)
    assert s.play_sound("dog_bark", 1.0) == {"refused": "sound events are off"}
    s = ls.SoundScene(world="computeruseworld", sounds="room+events", seed=1)
    assert "available" in s.play_sound("trumpet", 1.0)
    r = s.play_sound("phone_buzz", 2.0)
    assert r["played"] == "phone_buzz" and r["t"] == 2.0 and r["duration_s"] > 1
    assert s.play_sound("door_knock", 2.5) == {"refused": "another sound is still playing"}
    x, ev = run(s, 8)
    starts = [e for e in ev if e.get("kind") == "event" and e["phase"] == "start"]
    ends = [e for e in ev if e.get("kind") == "event" and e["phase"] == "end"]
    assert len(starts) == 1 and len(ends) == 1 and abs(starts[0]["t"] - 2.0) < 0.21
    assert starts[0]["licence"] and starts[0]["snr_db"] == ls.DEFAULT_LEVELS["events"]
    tool = ls.play_sound_tool("computeruseworld")
    assert tool["parameters"]["properties"]["sound"]["enum"] == s.event_names()
    assert "play_sound" in s.user_note()


@need_lib
def test_event_level():
    s = ls.SoundScene(world="homeworld", sounds="room+events", seed=1, levels={"room": 80})
    s.play_sound("doorbell", 1.0)
    x, _ = run(s, 6)
    assert abs(active_db(x) - (s.ref - ls.DEFAULT_LEVELS["events"])) < 1.5


@need_bank
@pytest.mark.parametrize("mode", ["tv", "colleagues"])
def test_recorded_bystanders_seeded_and_levelled(mode):
    a = ls.SoundScene(world="computeruseworld", bystanders=mode, seed=5, duration_s=180)
    b = ls.SoundScene(world="computeruseworld", bystanders=mode, seed=5, duration_s=180)
    c = ls.SoundScene(world="computeruseworld", bystanders=mode, seed=6, duration_s=180)
    sa = [(s.id, s.start) for s in a.segments]
    assert sa == [(s.id, s.start) for s in b.segments] and sa != [(s.id, s.start) for s in c.segments]
    assert all(s.start >= 0 for s in a.segments) and len(a.segments) > 4
    seg = a.segments[0]
    want = a.ref - a.levels["bystanders"] - (3 if seg.meta.get("distance") == "far" else 0)
    assert abs(active_db(seg.samples) - want) < 1.0
    note = a.user_note()
    assert ("TV" in note) if mode == "tv" else ("colleagues" in note)


@need_bank
def test_live_bystander_waits_for_user_and_uses_fact():
    from tau2.desktop.tts import FakeTTS

    s = ls.SoundScene(world="computeruseworld", live_bystander="on", seed=3, duration_s=400,
                      task_facts=["LibreOffice Calc"], live_tts=FakeTTS(ms_per_char=55.0))
    first = s.live.plan[0]
    # the user talks from first-1 s to first+2 s: the bystander must wait for the pause
    x, ev = run(s, 400, observe=lambda t: first - 1 <= t < first + 2)
    log = s.live.log
    assert len(log) >= 2 and not any("error" in r for r in log)
    assert log[0]["t_start"] >= first + 2 + 0.6 - 0.21
    assert any("LibreOffice Calc" in r["text"] for r in log)
    starts = [e for e in ev if e.get("kind") == "live" and e["phase"] == "start"]
    assert len(starts) == len(log)
    heard = s.pop_heard_by_user()
    assert [h["text"] for h in heard] == [r["text"] for r in log] and s.pop_heard_by_user() == []
    assert "now and then" in s.user_note()


@need_lib
@need_bank
def test_everything_on_together():
    from tau2.desktop.tts import FakeTTS

    s = ls.SoundScene(world="computeruseworld", sounds="room+events", bystanders="colleagues", live_bystander="on",
                      seed=9, duration_s=200, task_facts=["LibreOffice Calc"], live_tts=FakeTTS())
    s.play_sound("kettle", 30.0)
    x, ev = run(s, 200, observe=lambda t: False)
    kinds = {e.get("kind") for e in ev if e.get("phase") == "start"}
    assert kinds == {"room", "event", "bystander", "live"}
    assert np.max(np.abs(x)) < 1.0  # no clipping at these levels
    j = s.to_json()
    assert j["sounds"] == "room+events" and j["bystanders"] == "colleagues" and j["live_bystander"] == "on"
    note = s.user_note()
    assert "colleagues" in note and "play_sound" in note and "now and then" in note
