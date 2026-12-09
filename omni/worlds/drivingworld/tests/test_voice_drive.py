# C13, the true-duplex Gemini Live VOICE drive, offline end to end: the fake Live wire and a scripted driver, nothing billed, both clocks recorded, a byte-for-byte replay
"""C13 . A voice drive (``path_of(...) == "voice"``) runs the streaming Gemini Live path
of ``src/cardrive/voice.py`` against California's real-map car, routes and arrival, offline: the harness's fake Live
wire (a scripted guide with a tone voice, ``src/cardrive/fake_wire.py``) stands in for Gemini Live and a scripted
driver for Luna, so no network is touched and nothing is billed (the money counted is simulated). The test asserts:

- the drive runs end to end and writes a record scoring reads (``record.jsonl``, ``outcome.json``, the spoken audio);
- two clocks: the real elapsed world time (``world_s``) and the thinking-only time
 (``thinking_s``, the held time subtracted); scoring scores the thinking-only clock (``t`` on each line is
 thinking-only) and shows the real elapsed beside it (``metrics.clocks``);
- the car stood held while the assistant talked or owed a reply (``held_s`` grows across the drive);
- the spend ledger would get rows with the California/N04 kind strings ("gemini live turn", "tts", "driver");
- the drive replays byte for byte from its ops.

No test makes a live call: the live path is refused without the go-ahead (``test_live_gate_path.py``), and here the
mode is the Live model but the wire and the driver are offline stand-ins. The test runs on the real page and is slow
(a minute or two); that is not a hang.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import policies as P  # noqa: E402
from californiaworld.runtime.run import path_of, run  # noqa: E402

LIVE_MODEL = "models/gemini-3.8-live"   # the assistant model that makes the path "voice" at Level 1
SCENARIO = "soma-fidi"


def _page_dir() -> Path:
    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())
    import os
    return (ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or cfg["paths"]["city3d_page"])).resolve()


needs_city = pytest.mark.skipif(not (_page_dir() / "data/route/graph.bin").is_file(), reason="the map is not built here")

# an offline guide (the fake Live wire reads these in order) that offers two routes, takes the pick and keeps the car
# driving; and a scripted driver who asks for the route and one question on the way (so his car is held)
GUIDE = ["Sure, I can take you to the Financial District. I have two routes, the shortest is about a mile. Which would you like?",
         "Okay, the shortest route. Start driving north west, and at the next junction, turn right onto Mission Street.",
         "Keep going straight for now, I will tell you when the next turn comes up.",
         "At the next junction, turn right.", "Keep going straight.", "You have arrived, you can park here."]


def _driver():
    return P.ScriptedDriver("Jackson Street and Sansome Street", mph=25,
                            first="Hi, can you take me to Jackson Street and Sansome Street please?",
                            asks=[{"turn": 3, "say": "The shortest one, please.", "wants": "pick", "route": "shortest",
                                   "match": r"\b(shortest|fastest)\b"},
                                  {"turn": 20, "say": "How long is it still?", "wants": "question",
                                   "match": r"\bhow (long|far)\b"}])


def _run(monkeypatch, tmp_path, name, *, speed="6.0", level=1, **kw):
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", LIVE_MODEL)   # the Live model -> voice (L1) or vision (L2)
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path / "exp"))
    monkeypatch.setenv("CALIFORNIAWORLD_CALL_SPEED", speed)             # the offline clock sped up, as N17's offline calls
    # Level 1 is a voice call (audio_visual=false); Level 2 is a vision call (audio_visual=true with video), the
    # dashcam and car screen streamed into the Live session (C14)
    settings = {"audio_visual": False} if level == 1 else {"audio_visual": True, "video": True}
    return run(ROOT, SCENARIO, settings, name=name, live=False, log=lambda *_: None, **kw)


@needs_city
def test_an_offline_voice_drive_runs_the_live_path_with_both_clocks_and_a_spend_shape(monkeypatch, tmp_path):
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", LIVE_MODEL)
    assert path_of({"audio_visual": False}) == "voice"   # the gate and the runner agree the path is voice

    r = _run(monkeypatch, tmp_path, "voice_offline", max_turns=10,
             brains={"driver": _driver(), "guide_lines": GUIDE})
    rec = Path(r["out"])
    assert rec.parts[-3:] == ("voice", "voice_offline", "record")

    # the drive ran the streaming Live path, not the turn-based text one, and was never billed
    call = json.loads((rec / "call.json").read_text())
    assert call["call_mode"] == "voice" and call["level"] == 1 and call["clock"] == "wall" and call["live"] is False
    assert call["brains"] == {"driver": "scripted", "assistant": "fake (gemini live wire)"}
    assert r["usd_simulated"] is True and r["clock"] == "wall"

    # a record scoring reads, with the spoken audio of both voices
    for f in ("record.jsonl", "outcome.json", "ops.jsonl", "usage.jsonl", "task.json",
              "audio/conversation.wav", "audio/user.wav", "audio/agent.wav", "audio/voice_track.json"):
        assert (rec / f).is_file(), f
    lines = [json.loads(ln) for ln in (rec / "record.jsonl").read_text().splitlines() if ln.strip()]
    assert lines and all({"turn", "t", "dt", "held_s", "assistant", "driver", "car", "nav", "systems"} <= set(ln) for ln in lines)
    # the driver says his opening line and picks the route, both spoken through the mic (ElevenLabs offline tone)
    vt = json.loads((rec / "audio" / "voice_track.json").read_text())
    assert len(vt["user_lines"]) >= 2 and len(vt["agent_spans"]) >= 1
    assert "Jackson Street" in lines[0]["driver"]["said"]
    assert any("Financial District" in (ln["assistant"]["said"] or "") or "route" in (ln["assistant"]["said"] or "")
               for ln in lines)   # the guide read out the routes

    # TWO CLOCKS: real elapsed (world_s) and thinking-only (thinking_s = world_s - held_s); the car
    # stood held while a reply was owed or the assistant talked, so held_s grew above zero; scoring scores the thinking
    # clock (each line's t is thinking-only)
    o = json.loads((rec / "outcome.json").read_text())
    assert o["clock"] == "wall"
    assert o["world_s"] > 0 and o["held_s"] > 0 and o["thinking_s"] == pytest.approx(o["world_s"] - o["held_s"], abs=0.5)
    clk = o["metrics"]["clocks"]
    assert clk["scored"] == "thinking" and clk["world_s"] >= clk["thinking_s"] > 0 and clk["held_s"] > 0
    held = [ln["held_s"] for ln in lines]
    assert held == sorted(held) and held[-1] > 0   # held time only grows, and some was held
    # the record's t is the thinking-only clock: it never runs ahead of the real elapsed world time
    assert lines[-1]["t"] <= o["world_s"] + 0.5

    # the spend shape: split by kind, the California/N04 kinds gemini/tts/driver (offline the driver and tts are a free
    # tone, so the billed-simulated spend is the Live turn's usage, priced by usage_usd and logged as "gemini live turn")
    assert set(o["usd_by_kind"]) == {"gemini", "tts", "driver"} and o["usd_by_kind"]["gemini"] > 0
    usage = [json.loads(ln) for ln in (rec / "usage.jsonl").read_text().splitlines() if ln.strip()]
    assert usage and all({"t", "usd", "usage"} <= set(u) for u in usage)
    assert sum(u["usd"] for u in usage) == pytest.approx(o["usd_by_kind"]["gemini"], abs=1e-3)
    # offline nothing is billed, so the money ledger is untouched (a live call logs "gemini live turn", the N04 kind
    # strings; the live on_spend is gated on `live` in src/runtime/run.py)
    assert not (tmp_path / "exp" / "world" / "spend.tsv").exists()
    # the California/N04 ledger strings are the ones the voice path uses when live (checked in the source, not billed here)
    import californiaworld.cardrive.voice as vmod
    src = Path(vmod.__file__).read_text()
    assert '"gemini live turn"' in src and '"gemini"' in src and '"tts"' in src and '"driver"' in src


@needs_city
def test_an_offline_voice_drive_replays_byte_for_byte(monkeypatch, tmp_path):
    r = _run(monkeypatch, tmp_path, "voice_src", max_turns=8,
             brains={"driver": _driver(), "guide_lines": GUIDE})
    rec = Path(r["out"])
    # the voice drive's world is walked again from its ops.jsonl: every picture's sha256 is the drive's
    again = _run(monkeypatch, tmp_path, "voice_rep", replay=str(rec))
    assert again["clock"] == "wall" and again["replay"]["same"] and again["replay"]["pictures"] >= 1, again["replay"]


# ---- C14: a vision call (Level 2) is the same duplex loop with the dashcam and car screen streamed to the session ---
@needs_city
def test_an_offline_vision_drive_streams_frames_into_the_live_session_with_both_clocks(monkeypatch, tmp_path):
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", LIVE_MODEL)
    assert path_of({"audio_visual": True, "video": True}) == "vision"   # the Live model at Level 2 is the vision path

    r = _run(monkeypatch, tmp_path, "vision_offline", level=2, max_turns=10,
             brains={"driver": _driver(), "guide_lines": GUIDE})
    rec = Path(r["out"])
    # a vision call is a Level 2 call, written under the video label, and ran the streaming Live path, not the text one
    assert rec.parts[-3:] == ("video", "vision_offline", "record")
    call = json.loads((rec / "call.json").read_text())
    assert call["call_mode"] == "vision" and call["level"] == 2 and call["clock"] == "wall" and call["live"] is False
    assert call["brains"] == {"driver": "scripted", "assistant": "fake (gemini live wire)"}
    assert r["usd_simulated"] is True and r["clock"] == "wall" and r["mode"] == "audio_visual"

    # FRAMES: the dashcam and the car screen were streamed into the Live session (frames_sent > 0), counted on the
    # outcome; the fake wire received exactly that many frames (its send_video), so the two agree
    o = json.loads((rec / "outcome.json").read_text())
    assert o["frames_sent"] > 0 and r["frames_sent"] == o["frames_sent"]

    # the record hashes both the dashcam and the car screen on every line that saw them (Level 2), as the text path does
    lines = [json.loads(ln) for ln in (rec / "record.jsonl").read_text().splitlines() if ln.strip()]
    assert lines and any(ln["sees"] for ln in lines)
    seen = [ln for ln in lines if ln["sees"]]
    assert seen and all({"dashcam", "screen", "cabin"} <= set(ln["pictures"]) for ln in seen)

    # TWO CLOCKS, as the voice path: real elapsed (world_s) and thinking-only (thinking_s), the car held while a reply
    # was owed or the assistant talked; scoring scores the thinking-only clock
    assert o["clock"] == "wall"
    assert o["world_s"] > 0 and o["held_s"] > 0 and o["thinking_s"] == pytest.approx(o["world_s"] - o["held_s"], abs=0.5)
    assert o["metrics"]["clocks"]["scored"] == "thinking"
    # the spend shape is the same kinds as voice; the image frames add image tokens, so the Live turn's cost is counted
    assert set(o["usd_by_kind"]) == {"gemini", "tts", "driver"} and o["usd_by_kind"]["gemini"] > 0


@needs_city
def test_an_offline_vision_drive_replays_byte_for_byte(monkeypatch, tmp_path):
    r = _run(monkeypatch, tmp_path, "vision_src", level=2, max_turns=8,
             brains={"driver": _driver(), "guide_lines": GUIDE})
    rec = Path(r["out"])
    assert r["frames_sent"] > 0
    # the vision drive's world is walked again from its ops.jsonl: the dashcam picture and the car screenPicture op
    # both carry their sha256, so a changed frame would show as a different replay
    again = _run(monkeypatch, tmp_path, "vision_rep", replay=str(rec))
    assert again["clock"] == "wall" and again["replay"]["same"] and again["replay"]["pictures"] >= 1, again["replay"]
