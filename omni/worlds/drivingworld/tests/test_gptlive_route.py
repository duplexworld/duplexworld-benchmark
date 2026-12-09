# the GPT Live route of California World: the route table, the path, the voice settings and the scripted opening for a model on the local live bridge; Gemini unchanged. All offline.
"""A bridge model (``gpt-live-1-azastra-medium``) takes the vision path, its endpoint is the driving bridge on 127.0.0.1,
its prices are the Live and Astra row, its opening is the recorded greeting with no kickoff; the Gemini route and the
text path are as before. Nothing is built, nothing is billed, no socket is opened."""
from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def run_module():
    if "cw_world" not in sys.modules:
        spec = importlib.machinery.ModuleSpec("cw_world", None, is_package=True)
        spec.submodule_search_locations = [str(ROOT / "src")]
        sys.modules["cw_world"] = importlib.util.module_from_spec(spec)
    return importlib.import_module("cw_world.runtime.run")


R = run_module()
MODEL = "gpt-live-1-azastra-medium"
L2, L1 = {"audio_visual": True, "video": True}, {"audio_visual": False}


def test_route_table_row():
    from cardrive.transports import BRIDGE_KEY, agent_route

    r = agent_route(MODEL)
    assert r.bridge and r.endpoint.startswith("ws://127.0.0.1:8790/")
    assert r.prices == {"audio_in": 0.8333, "image_in": 0.0, "text_in": 10.0, "text_out": 50.0, "audio_out": 50.0, "thinking": 50.0}
    assert agent_route("models/" + MODEL).model == MODEL and BRIDGE_KEY == "local"
    g = agent_route("gemini-3.8-live")
    assert not g.bridge and g.endpoint.startswith("wss://generativelanguage")
    with pytest.raises(ValueError):
        agent_route("no-such-model")


def test_path_and_voice_cfg(monkeypatch):
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", MODEL)
    assert R.path_of(L2) == "vision" and R.path_of(L1) == "voice"
    cfg = R._voice_cfg({}, L2, {})
    assert cfg["model"] == "models/" + MODEL and cfg["route"]["bridge"] and cfg["route"]["endpoint"].startswith("ws://127.0.0.1:")
    assert cfg["prices"]["text_in"] == 10.0 and cfg["prices"]["audio_in"] == 0.8333 and "local live bridge" in cfg["prices"]["source"]
    assert R.bridge_route_of().model == MODEL


def test_gemini_and_text_unchanged(monkeypatch):
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)
    assert R.path_of(L2) == "vision" and R.bridge_route_of() is None
    cfg = R._voice_cfg({}, L2, {})
    assert cfg["model"] == "models/gemini-3.8-live" and "route" not in cfg
    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", "models/gemini-pro-latest")
    assert R.path_of(L2) == "text"


def test_scripted_opening_for_the_bridge_model():
    from tau2.opening import agent_opening

    ao = agent_opening({"agent_opening": {"enabled": True, "text": "Hi! How can I help you today?", "user_fallback_s": 12.0}})
    from dataclasses import replace

    ao = replace(ao, mode="scripted").for_agent(MODEL)
    assert ao.scripted and ao.greeting_wav.endswith("gpt_live_marin.wav")
