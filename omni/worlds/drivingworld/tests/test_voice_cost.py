# C15, the voice/vision audio pricing and the voice cost estimate, offline: the one-place audio rate is present and prices a Live usage message, and the estimate's math holds; nothing billed
"""C15 . The audio token pricing for the Gemini Live model and the voice/vision cost
estimate, checked offline with nothing billed:

- the audio rate lives in ONE place, ``config/world.yaml`` ``call.prices`` (audio_in and audio_out present, the model
 named), and ``src/runtime/run.py`` ``VOICE_PRICES_ESTIMATE`` is the same marked estimate it falls back to; the C13
 placeholder name is gone;
- ``usage_usd`` (``src/cardrive/live_wire.py``) prices a Live usage message by that rate: audio in and out are counted,
 and the audio rate drives the figure (double the audio rate, the audio share doubles);
- the estimate's math (``scripts/estimate_cost.py`` ``_price_at``): the central figure scales with the tokens and the
 prices, and the audio-rate sensitivity knob scales only the audio tokens;
- the estimate script's ``--voice`` mode runs end to end on the real page (``main_voice``) where the map is built,
 writing a central and a high figure and the audio-rate sensitivity, with nothing billed (the offline fake wire); it
 is skipped where the map is not built here.

This test makes no live call: the audio pricing is read from config and priced by ``usage_usd`` with no network, and
the ``--voice`` estimate runs the offline fake Live wire (``usd_simulated``), exactly as the C13 voice test does.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import brains as B  # noqa: E402
from californiaworld.cardrive.live_wire import usage_usd  # noqa: E402
from californiaworld.runtime import run as R  # noqa: E402

LIVE_MODEL = "models/gemini-3.8-live"


def _call_cfg() -> dict:
    return yaml.safe_load((ROOT / "config/world.yaml").read_text()).get("call") or {}


def _load_estimate():
    """``scripts/estimate_cost.py`` as a module (its own name, so --voice's helpers can be called)."""
    spec = importlib.util.spec_from_file_location("estimate_cost", ROOT / "scripts" / "estimate_cost.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------- the one-place audio rate
def test_the_audio_rate_lives_in_one_place_and_run_py_only_falls_back_to_it():
    cfg = _call_cfg()
    prices = cfg.get("prices") or {}
    # config/world.yaml call.prices is the one place: audio_in and audio_out present, and the Live model named
    assert isinstance(prices.get("audio_in"), (int, float)) and isinstance(prices.get("audio_out"), (int, float))
    assert cfg.get("model") == LIVE_MODEL
    # run.py's constant is the same marked estimate it falls back to (same audio numbers); the C13 placeholder is gone
    est = R.VOICE_PRICES_ESTIMATE
    assert est["audio_in"] == prices["audio_in"] and est["audio_out"] == prices["audio_out"]
    assert not hasattr(R, "VOICE_PRICES_PLACEHOLDER")
    # the estimate carries the "confirm with the API account" marking, loudly
    assert "estimate" in est["source"].lower() and "confirm" in est["source"].lower()
    # the source text names it an estimate in the one place (config), scanned as a string
    txt = (ROOT / "config/world.yaml").read_text()
    assert "ESTIMATE pending the real audio rate" in txt and "confirm with the API account" in txt


def test_voice_cfg_reads_the_audio_rate_from_the_one_place():
    # run.py _voice_cfg takes the call section's prices (the one place), not the fallback constant
    cfg = R._voice_cfg(_call_cfg(), {"audio_visual": False}, {})
    assert cfg["prices"]["audio_in"] == (_call_cfg()["prices"]["audio_in"])
    # with no prices in the call section, it falls back to the marked estimate (an old world.yaml)
    bare = R._voice_cfg({}, {"audio_visual": False}, {})
    assert bare["prices"] is R.VOICE_PRICES_ESTIMATE


# ---------------------------------------------------------------------- usage_usd prices audio
def test_usage_usd_prices_audio_in_and_out_and_the_audio_rate_drives_the_figure():
    prices = _call_cfg()["prices"]
    usage = {"promptTokenCount": 1_000_000, "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 1_000_000}],
             "responseTokenCount": 1_000_000, "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 1_000_000}]}
    usd = usage_usd(usage, prices)
    # a million audio in at audio_in plus a million audio out at audio_out, per-million rates
    assert usd == pytest.approx(prices["audio_in"] + prices["audio_out"], rel=1e-6)
    # double the audio rate, the figure doubles (the audio rate is what the cost turns on)
    doubled = {k: (v * 2 if k in ("audio_in", "audio_out") else v) for k, v in prices.items()}
    assert usage_usd(usage, doubled) == pytest.approx(usd * 2, rel=1e-6)
    # audio out is dearer than audio in (the estimate's shape), so output tokens cost more
    assert prices["audio_out"] > prices["audio_in"]


# ---------------------------------------------------------------------- the estimate's math
def test_price_at_scales_with_tokens_and_the_audio_sensitivity_knob():
    est = _load_estimate()
    prices = _call_cfg()["prices"]
    tok = {"audio_in": 2_000_000, "image_in": 0, "text_in": 500_000, "audio_out": 1_000_000, "text_out": 0, "thinking": 0}
    base = est._price_at(tok, prices, 1.0)
    # the central figure is the tokens at the per-million rate
    want = (tok["audio_in"] * prices["audio_in"] + tok["text_in"] * prices["text_in"] + tok["audio_out"] * prices["audio_out"]) / 1e6
    assert base == pytest.approx(want, rel=1e-9)
    # the sensitivity knob scales only the audio tokens, not the text ones
    hi = est._price_at(tok, prices, 2.0)
    audio_share = (tok["audio_in"] * prices["audio_in"] + tok["audio_out"] * prices["audio_out"]) / 1e6
    assert hi == pytest.approx(base + audio_share, rel=1e-9)


# ---------------------------------------------------------------------- --voice end to end (needs the map)
def _page_built() -> bool:
    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())
    import os
    page = (ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or cfg["paths"]["city3d_page"])).resolve()
    return (page / "data/route/graph.bin").is_file()


needs_city = pytest.mark.skipif(not _page_built(), reason="the map is not built here")


@needs_city
def test_main_voice_runs_offline_and_writes_a_central_high_and_audio_sensitivity(tmp_path, capsys, monkeypatch):
    est = _load_estimate()
    # one scenario, a short full-minutes cap so the projection is small and the drive quick; nothing billed
    est.main_voice(["soma-fidi", "--level", "1", "--full-minutes", "6"])
    out = ROOT / "docs/review/c15/voice-cost-estimate.json"
    doc = json.loads(out.read_text())
    assert doc["model"] == LIVE_MODEL and "estimate" in doc["prices_note"].lower() and "confirm" in doc["prices_note"].lower()
    row = doc["rows"][0]
    assert row["scenario"] == "soma-fidi" and row["level"] == 1
    # the measuring drive measured some audio tokens (the Live model is sent audio each turn), nothing billed
    assert row["tokens_full"]["audio_in"] > 0 and row["tokens_full"]["audio_out"] > 0
    assert row["measured_turns"] > 0 and row["measured_usage_rows"] > 0
    # a central and a high figure, the high the spread above the central
    assert row["central_usd"] > 0 and row["high_usd"] == pytest.approx(row["central_usd"] * est.HIGH_MULT, abs=0.01)
    # the audio-rate sensitivity: a higher audio rate gives a higher figure, and x2 is above x1.5
    assert row["sensitivity_usd"]["audio_x1.5"] > row["central_usd"]
    assert row["sensitivity_usd"]["audio_x2"] > row["sensitivity_usd"]["audio_x1.5"]
    printed = capsys.readouterr().out
    assert "ESTIMATE" in printed and "CONFIRM" in printed and "CENTRAL" in printed
