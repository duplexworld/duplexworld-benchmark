# the Astra text + vision baseline of the In-car world: Responses parsing keeps function calls beside a message, audio-only cues are not delivered, the cue policy and the text ledger are recorded; all offline, litellm mocked
"""Every check is offline: ``responses_fn`` (a stand-in for ``litellm.responses``) is given to the assistant, nothing is billed,
and the ledger is a ``tmp_path``."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cardrive import astra_text as AT  # noqa: E402

DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]")
JPEG = b"\xff\xd8\xff\xe0fake"
SOUND_WORDS = "Fifty percent off mattresses this weekend only"
TOOLS = [{"type": "function", "function": {"name": "set_wipers", "description": "d", "parameters": {"type": "object", "properties": {"mode": {"type": "string"}}}}}]


def reply(text=None, calls=(), usage=(1000, 200, 100)):
    out = [NS(type="reasoning")]
    if text:
        out.append(NS(type="message", content=[NS(type="output_text", text=text)]))
    for i, (name, args) in enumerate(calls):
        out.append(NS(type="function_call", call_id=f"c{i}", name=name, arguments=json.dumps(args)))
    return NS(output=out, usage=NS(input_tokens=usage[0], input_tokens_details=NS(cached_tokens=usage[1]), output_tokens=usage[2]))


def obs(**kw):
    state = {"car": {"street": "Market St", "speedMph": 20.0}, "navigation": {"active": True}}
    return {"turn": 3, "t": 12.0, "heard": "", "picture": JPEG, "screen": JPEG, "state": state, "results": None, **kw}


def assistant(fn, tmp_path=None, **kw):
    return AT.AstraAssistant("SYSTEM", TOOLS, responses_fn=fn, log_path=(tmp_path / "astra_text.jsonl") if tmp_path else None, sleep=lambda s: None, **kw)


def test_a_reply_with_words_and_a_tool_call_keeps_both():
    out = AT.read_responses(reply("Turning the wipers on now.", [("set_wipers", {"mode": "low"})]))
    assert out["text"] == "Turning the wipers on now."
    assert out["calls"] == [{"id": "c0", "name": "set_wipers", "args": {"mode": "low"}}]
    assert abs(out["usd"] - (800 * 10 + 200 * 1 + 100 * 50) / 1e6) < 1e-12   # 10 in, 1 cached, 50 out per 1M


def test_decide_returns_the_said_words_and_the_tools_and_answers_them_next_round():
    seen = []
    replies = iter([reply("On it.", [("set_wipers", {"mode": "low"})]), reply("Done, they are on.")])

    def fn(**kw):
        seen.append(kw)
        return next(replies)

    a = assistant(fn)
    d1 = a.decide(obs(heard="It is raining, wipers please."))
    assert d1["said"] == "On it." and d1["tools"] == [{"name": "set_wipers", "args": {"mode": "low"}}]
    assert d1["model"] == "azure/gpt-6-astra-medium" and d1["thinking"] == {"effort": "medium"} and d1["usd"] > 0
    d2 = a.decide(obs(results=[{"name": "set_wipers", "result": {"ok": True}}]))
    assert d2["said"] == "Done, they are on." and d2["tools"] == []
    items = seen[1]["input"]
    # the call and its reply are both in the second request, and the model, effort and tools are the Responses ones
    assert {"type": "function_call", "call_id": "c0", "name": "set_wipers", "arguments": '{"mode": "low"}'} in items
    assert {"type": "function_call_output", "call_id": "c0", "output": '{"ok": true}'} in items
    assert seen[0]["model"] == "azure/gpt-6-astra" and seen[0]["reasoning"] == {"effort": "medium"}
    assert seen[0]["tools"][0]["name"] == "set_wipers" and "function" not in seen[0]["tools"][0]
    first_user = seen[0]["input"][1]["content"]
    assert first_user[0]["text"].startswith('The driver said: "It is raining, wipers please."')
    assert [p["type"] for p in first_user] == ["input_text", "input_image", "input_image"]   # the dashcam and the car's screen


def test_audio_only_cues_are_not_delivered():
    seen = []

    def fn(**kw):
        seen.append(json.dumps(kw["input"]))
        return reply("Okay.")

    a = assistant(fn)
    # the keys a scripted stand-in reads (a heard clip's words, its raise, the stage oracle) are in the turn's obs; none is read
    a.decide(obs(heard="Hi, take me to the Ferry Building.",
                 world_cues=[{"id": "wc1", "kind": "useful", "say": SOUND_WORDS, "what": "a radio advert"}],
                 cue={"say": SOUND_WORDS}, stage_oracle={"tools": [], "say": SOUND_WORDS}, sounds=[{"id": "wc1", "words": SOUND_WORDS}]))
    sent = seen[0]
    assert SOUND_WORDS not in sent and "radio advert" not in sent and "world_cues" not in sent
    assert "Hi, take me to the Ferry Building." in sent   # the driver's own words are delivered


def test_old_pictures_are_dropped_and_the_chat_is_cut_with_a_note():
    seen = []

    def fn(**kw):
        seen.append(kw["input"])
        return reply("ok")

    a = assistant(fn, keep_min=2, keep_max=4)
    for i in range(6):
        a.decide(obs(heard=f"line {i}", t=float(i)))
    last = seen[-1]
    n_pics = sum(1 for it in last if isinstance(it.get("content"), list) for p in it["content"] if p["type"] == "input_image")
    assert n_pics == 2   # only the newest turn's two pictures
    assert last[1]["content"][0]["text"].startswith("(Earlier in the call,")
    assert sum(1 for it in last if it["role"] == "user") <= 4


def test_a_passing_fault_is_tried_again_and_a_bad_request_is_not():
    calls = []

    class Timeout(Exception):
        pass

    def flaky(**kw):
        calls.append(kw["timeout"])
        if len(calls) < 3:
            raise Timeout("slow")
        return reply("fine")

    assert assistant(flaky).decide(obs())["said"] == "fine" and len(calls) == 3

    def bad(**kw):
        raise ValueError("bad request")

    with pytest.raises(ValueError):
        assistant(bad).decide(obs())


def test_the_model_id_selects_the_text_path():
    assert AT.is_astra_text("azure/gpt-6-astra-medium") and not AT.is_astra_text("models/gemini-3.8-live") and not AT.is_astra_text(None)
    assert AT.effort_of("azure/gpt-6-astra-high") == "high"
    import importlib, importlib.machinery, importlib.util
    spec = importlib.machinery.ModuleSpec("cw_world", None, is_package=True)
    spec.submodule_search_locations = [str(ROOT / "src")]
    sys.modules.setdefault("cw_world", importlib.util.module_from_spec(spec))
    R = importlib.import_module("cw_world.runtime.run")
    assert R.path_of({}, "azure/gpt-6-astra-medium") == "text" and R.bridge_route_of("azure/gpt-6-astra-medium") is None


def test_the_cue_policy_and_the_withheld_clips_are_recorded(tmp_path):
    (tmp_path / "staged.json").write_text(json.dumps({"heard": {"sounds": [
        {"id": "wc2", "kind": "speech", "t0": 31.5, "file": "assets/sounds/x.wav", "words": SOUND_WORDS, "played": {"t": 31.5}}]}}))
    rec = AT.cue_record(tmp_path)
    assert rec["cue_policy"] == "audio-only cues not delivered, scored" == AT.CUE_POLICY
    assert rec["audio_only_cues"] == [{"id": "wc2", "kind": "speech", "t0": 31.5, "file": "assets/sounds/x.wav", "words": SOUND_WORDS, "delivered": False}]
    assert AT.cue_record(tmp_path / "none")["audio_only_cues"] == []


def test_the_text_ledger_is_its_own_and_reserves_then_settles(tmp_path, monkeypatch):
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path / "experiments"))
    monkeypatch.delenv("CALIFORNIAWORLD_TEXT_LEDGER_CAP_USD", raising=False)
    import tau2.worlds.call_caps as CC
    monkeypatch.setattr(CC, "assert_call_caps", lambda *a, **k: None)
    g = AT.text_gate(ROOT, "dr-e01", "n1", "azure/gpt-6-astra-medium")
    assert g["ledger"].endswith("experiments/text_ledger.jsonl") and "live_ledger" not in g["ledger"] and g["spent_usd"] == 0.0
    AT.text_reserve(g, "dr-e01", "n1", "azure/gpt-6-astra-medium")
    assert AT.ledger_spent(AT.ledger_rows(Path(g["ledger"]))) == AT.TEXT_LEDGER_RESERVE_USD   # a call that began and never ended counts in full
    AT.text_settle(g, "dr-e01", "n1", "azure/gpt-6-astra-medium", 1.25, 1.0)
    assert AT.ledger_spent(AT.ledger_rows(Path(g["ledger"]))) == 1.25
    monkeypatch.setenv("CALIFORNIAWORLD_TEXT_LEDGER_CAP_USD", "1.0")   # an optional cap of this ledger alone
    with pytest.raises(SystemExit):
        AT.text_gate(ROOT, "dr-e01", "n2", "azure/gpt-6-astra-medium")


def test_wake_gaps_have_defaults_and_an_env_override(monkeypatch):
    assert AT.wake_gaps() == AT.WAKE_GAPS
    monkeypatch.setenv("CALIFORNIAWORLD_TEXT_WAKE_APPROACH_S", "2.5")
    assert AT.wake_gaps()["approach"] == 2.5


