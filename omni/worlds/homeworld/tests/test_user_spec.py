"""The simulated user as HomeWorld's config states it (one user in every world)."""
import math
from pathlib import Path

import yaml

CFG = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "world.yaml").read_text())


def test_waits_and_opening():
    c = CFG["call"]
    assert c["user_gap_s"] == 0.4 and c["post_tool_idle_s"] == 0.4 and c["user_self_gap_s"] == 2.0 and c["max_call_s"] == 600.0
    assert CFG["agent_opening"]["mode"] == "prompted" and CFG["agent_opening"]["user_fallback_s"] == 12.0


def test_listening_layer():
    d = CFG["duplex"]
    assert d["enabled"] and d["backchannel"] and d["filler"] and d["cut_in"] and d["yield_on_overlap"]
    assert math.isinf(d["listening"]["cutin_deadline_s"])
    a = d["aux_llm"]
    assert a["model"] == "azure/responses/gpt-6-luna" and a["reasoning_effort"] == "none" and a["fallback_model"] == "azure/gpt-5.6-luna"
    assert a["fallback_reasoning_effort"] == "none" and a["timeout_s"] == 5.0 and a["num_retries"] == 0


def test_line_llm():
    u = CFG["run"]["user_line_llm"]
    assert u["model"] == "azure/responses/gpt-6-luna" and u["reasoning_effort"] == "none" and u["fallback_model"] == "azure/gpt-5.6-luna"
    assert u["fallback_reasoning_effort"] == "none" and u["timeout_s"] == 10.0 and u["num_retries"] == 1
    assert CFG["run"]["tts_model"] == "eleven_v4_turbo"


def test_effort_is_sent_explicitly():
    from homeworld.user.simulator import LiteLLMClient, UserSimSettings

    seen = []
    s = UserSimSettings(model="azure/responses/gpt-6-luna", fallback_model="azure/gpt-5.6-luna", reasoning_effort="none", fallback_reasoning_effort="none")
    c = LiteLLMClient(s.model, s.fallback_model, effort="none", settings=s, completion=lambda **kw: seen.append(kw) or (_ for _ in ()).throw(TimeoutError("t")))
    c.complete([{"role": "user", "content": "x"}])
    assert [k["model"] for k in seen] == ["azure/responses/gpt-6-luna", "azure/gpt-5.6-luna"]
    assert all(k["reasoning_effort"] == "none" and k["allowed_openai_params"] == ["reasoning_effort"] for k in seen)
