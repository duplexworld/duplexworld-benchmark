# the simulated user, identical in every world, as Pedestrian World's config states it
import math
from pathlib import Path

import yaml

CFG = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "world.yaml").read_text())


def test_waits_and_opening():
    c = CFG["call"]
    assert c["user_gap_s"] == 0.4 and c["user_self_gap_s"] == 2.0
    assert CFG["agent_opening"]["mode"] == "prompted" and CFG["agent_opening"]["user_fallback_s"] == 12.0


def test_listening_layer_and_llms():
    d = CFG["duplex"]
    assert d["enabled"] and d["backchannel"] and d["filler"] and d["cut_in"] and d["yield_on_overlap"]
    assert math.isinf(d["listening"]["cutin_deadline_s"]) and d["aux_llm"]["timeout_s"] == 5.0 and d["aux_llm"]["num_retries"] == 0
    u = CFG["user"]
    assert u["model"] == "azure/responses/gpt-6-luna" and u["reasoning_effort"] == "none" and u["fallback_model"] == "azure/gpt-5.6-luna"
    assert u["fallback_reasoning_effort"] == "none" and u["timeout_s"] == 10.0 and u["num_retries"] == 1 and u["tts_model"] == "eleven_v4_turbo"


def test_effort_is_sent_explicitly_on_primary_and_fallback():
    from pedestrianworld.call.user import LineModel

    seen = []

    def boom(**kw):
        seen.append(kw)
        raise TimeoutError("t")

    m = LineModel({**CFG["user"]}, tools=None, completion=boom)
    m.complete([{"role": "user", "content": "x"}])
    assert [k["model"] for k in seen] == ["azure/responses/gpt-6-luna", "azure/gpt-5.6-luna"]
    assert all(k["reasoning_effort"] == "none" and k["allowed_openai_params"] == ["reasoning_effort"] for k in seen)
    assert seen[0]["num_retries"] == 1 and seen[0]["timeout"] == 10.0
