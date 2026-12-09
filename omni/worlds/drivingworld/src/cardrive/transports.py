# the agent route table and agent_route, copied from worlds/pedestrianworld/src/call/transports.py (commit-less working tree; only LIVE_PATH, ENDPOINT, MODEL, PRICE_PER_M, _prices, BRIDGES, BRIDGE_PREFIX, BRIDGE_KEY, BRIDGE_SETUP_TIMEOUT_S, AgentRoute and agent_route); the gpt-live-1-azastra-medium row is the driving bridge, port 8790. No import across worlds.
"""Where California World's assistant runs and what its usage costs: Gemini 3.8 Live on Google's endpoint, or a CUW baseline
(``BRIDGES``) on a local live bridge, which speaks the same wire protocol on ``ws://127.0.0.1:<port>``. ``agent_route`` is
the one function the call runtime and the voice drive ask."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

LIVE_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
ENDPOINT = "wss://generativelanguage.googleapis.com" + LIVE_PATH
MODEL = "models/gemini-3.8-live"
PRICE_PER_M = {"audio_in": 3.00, "image_in": 1.00, "text_in": 0.75, "text_out": 4.50, "audio_out": 12.00, "thinking": 12.00}


def _prices(audio_in: float = 0.0, image_in: float = 0.0, text_in: float = 0.0, text_out: float = 0.0, audio_out: float = 0.0) -> dict:
    return {"audio_in": audio_in, "image_in": image_in, "text_in": text_in, "text_out": text_out, "audio_out": audio_out,
            "thinking": text_out}  # the bridges send no thoughtsTokenCount; if one ever does, it is priced as text out


# The CUW baselines behind the local live bridge (baselines/live_bridge, a Gemini Live wire server on
# 127.0.0.1), with the port and the USD per 1M units each CUW run script uses (baselines/open_runs/start_*.sh).
# The cascades and Qwen3-Omni price every billed part themselves and report it as AUDIO response units of 1e-6 USD
# (Qwen3-Omni: one unit per character of the agent's voice, Fish via OpenRouter at 2 USD per 1M characters).
BRIDGES: dict = {
    "gpt-realtime-2.1-medium": (8781, _prices(audio_in=32.0, image_in=5.0, text_in=4.0, text_out=24.0, audio_out=64.0),
                                "gpt-realtime-2.1 on Azure OpenAI, OpenAI list prices, cached input not discounted"),
    "gpt-live-1-astra-medium": (8782, _prices(audio_in=0.8333, text_in=10.0, text_out=50.0, audio_out=50.0),
                                "GPT Live 1 (AUDIO in: Live audio in ms) delegating to gpt-6-astra (TEXT in and out, images in TEXT in)"),
    # (California World GPT Live pilot): the same model name as Pedestrian's row, but on the DRIVING bridge,
    # a second bridge instance on 127.0.0.1:8790 (pilot/start_driving_bridge.sh: forward_text on, 2 frames per send, frame side 1024,
    # detail auto) so the other worlds' bridge on 8784 is untouched; prices as Pedestrian's row (Live audio in 0.8333 per 1M ms,
    # Astra text 10 in and 50 out per 1M, thinking priced as text out)
    "gpt-live-1-azastra-medium": (8790, _prices(audio_in=0.8333, text_in=10.0, text_out=50.0, audio_out=50.0),
                                  "GPT Live 1 (AUDIO in: Live audio in ms), client delegation to gpt-6-astra on Azure (TEXT in and out), driving bridge 8790"),
    "cascade-a1-open": (8774, _prices(audio_out=1.0), "cascade A1 all open, billed parts priced by the bridge in micro-USD"),
    "cascade-a2-closed": (8775, _prices(audio_out=1.0),
                          "cascade A2 all closed (Scribe, Claude Sonnet 5.5 via OpenRouter, ElevenLabs v4 Turbo, voice Will since 2026-11-08; was v3, Sarah), priced by the bridge in micro-USD"),  # voice policy
    # Gander on the H100
    # behind the live bridge in brain mode (baselines/open_runs/start_bridge.sh gander, port 8765, upstream ASR on 8995); its hand-off goes
    # to GPT-6 Astra on Azure at medium, chosen by the URL prefix (BRIDGE_PREFIX), as CUW's run_full.sh AGENT=gander-astra. The bridge
    # prices each Astra request (10 in, 1 cached, 50 out per 1M) and books it as audio out units of 1e-6 USD; the local model is not billed.
    # (port 8771, not CUW's 8765: a colleague's results viewer held 8765; start_bridge.sh gander --port 8771)
    "gander": (8771, _prices(audio_out=1.0), "Gander on the H100 (not billed), its hand-off to gpt-6-astra medium on Azure priced by the bridge in micro-USD"),
    "qwen3omni-bf16-orfish": (8767, _prices(audio_out=2.0),
                              "Qwen3-Omni bf16 thinker on the H100 (not billed); agent voice Fish via OpenRouter, one AUDIO unit per character"),
}
# the no-vision baseline: with DWO_AGENT_PROMPT_MODE=no_vision the GPT Live row (same model name, so the
# harness's LOCAL_BRIDGE_MODELS still knows it) is served by a third bridge instance on 127.0.0.1:8795 started with frames=off
# (scripts/start_novision_bridge.sh), so no picture can reach gpt-live-1 or the delegated gpt-6-astra
import os as _os
if _os.environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision":
    _p, _pr, _src = BRIDGES["gpt-live-1-azastra-medium"]
    BRIDGES["gpt-live-1-azastra-medium"] = (8795, _pr, _src.replace("driving bridge 8790", "no-vision bridge 8795, frames off"))
BRIDGE_PREFIX: dict = {"gander": "/brain/gpt-6-astra:medium"}   # the bridge's brain model, per call, by URL prefix
BRIDGE_KEY = "local"  # the bridge ignores the key; the wire session needs a non-empty one
BRIDGE_SETUP_TIMEOUT_S = 60.0  # CUW's live.setup_timeout_s for bridge models (a backend may load state at setup)


@dataclass(frozen=True)
class AgentRoute:
    """Where a call's assistant model is served and how its usage is priced."""
    model: str  # bare name, as in the setup's ``models/<name>``
    endpoint: str
    bridge: bool
    prices: dict
    price_source: str
    setup_timeout_s: Optional[float] = None  # None: the wire session's default

    @property
    def health_url(self) -> Optional[str]:
        if not self.bridge:
            return None
        from urllib.parse import urlsplit

        p = urlsplit(self.endpoint)
        return f"http://{p.hostname}:{p.port}/healthz"

    @property
    def spend_tag(self) -> str:
        return f"{self.model} live" if self.bridge else "gemini live"

    def as_dict(self) -> dict:
        return {"model": self.model, "endpoint": self.endpoint, "bridge": self.bridge, "prices_usd_per_m": dict(self.prices),
                "price_source": self.price_source}


def agent_route(model: str, bridge_port: Optional[int] = None) -> AgentRoute:
    """The route of ``model`` (with or without ``models/``): Gemini 3.8 Live on Google's endpoint, or a CUW baseline on
 its local bridge, ``ws://127.0.0.1:<port>`` (``bridge_port`` replaces the default port). Any other model raises
 ``ValueError``: a model with no price row is never run."""
    bare = model[len("models/"):] if model.startswith("models/") else model
    if bare == MODEL[len("models/"):]:
        if bridge_port is not None:
            raise ValueError(f"{bare} is served by Google, not a local bridge; drop the bridge port")
        return AgentRoute(bare, ENDPOINT, False, dict(PRICE_PER_M), "Gemini 3.8 Live list prices")
    if bare not in BRIDGES:
        raise ValueError(f"no route for agent model {model!r}; known: {[MODEL[7:]] + sorted(BRIDGES)}")
    from tau2.voice.audio_native.gemini.live_config import LOCAL_BRIDGE_MODELS

    if bare not in LOCAL_BRIDGE_MODELS:  # the harness's capability check would refuse its setup
        raise ValueError(f"{bare} is not in the harness's LOCAL_BRIDGE_MODELS")
    port, prices, src = BRIDGES[bare]
    port = int(bridge_port or port)
    return AgentRoute(bare, f"ws://127.0.0.1:{port}{BRIDGE_PREFIX.get(bare, '')}{LIVE_PATH}", True, dict(prices), f"local live bridge: {src}",
                      setup_timeout_s=BRIDGE_SETUP_TIMEOUT_S)
