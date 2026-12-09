# the shared SpokenUser's voice model setting ( harness parity; nothing billed, no ElevenLabs call)
import pytest

from tau2.user.spoken_lines import MODEL_ID, TTS_MODELS_USD_PER_1K, TTS_USD_PER_1K_CHARS, SpokenUser, VoiceTrack


def _user(**kw):
    return SpokenUser(object(), object(), VoiceTrack(), voice_id="cgSgspJ2msm6clMCkdW9", **kw)  # voice policy: a persona voice (jessica)


def test_default_model_is_unchanged():
    u = _user()
    assert u.model_id == MODEL_ID == "eleven_flash_v2_5" and u.usd_per_1k_chars == TTS_USD_PER_1K_CHARS == 0.05


def test_v4_turbo_and_its_price():
    u = _user(model_id="eleven_v4_turbo")
    assert u.model_id == "eleven_v4_turbo" and u.usd_per_1k_chars == TTS_MODELS_USD_PER_1K["eleven_v4_turbo"] == 0.04


def test_unknown_model_refused():
    with pytest.raises(ValueError):
        _user(model_id="eleven_v3")
