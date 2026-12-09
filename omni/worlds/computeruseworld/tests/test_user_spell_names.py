# prompt generation 2: the spell_names call setting, the markdown backstop and spelled names
"""The user's names bullet is swapped only with spell_names on, in a voice or audio_visual call with a word list;
a text call skips it; the label names the condition; markdown never reaches TTS; no vocal tic inside a spelling."""

from tau2.desktop.call import open_call

from computeruseworld.user.build import NAMES_DEFAULT_LINE, user_prompts
from computeruseworld.user.screen_user import _SPELLED, scrub_markdown
from computeruseworld.user.settings import settings_from_call

SC = "studio_multi_1"  # has both a voice and an audio_visual user prompt
WORDS = {"names": {"words": ["Corran", "sintel_fixed.mp4"]}}


def _sent(sets, overrides=None, text=False):
    c = open_call("computeruseworld", SC, sets)
    if text:
        c._cache["channel"] = "text"
    p = user_prompts(c, settings_from_call(c, overrides))
    return c, p.system_prompt, p.manifest["user_system_sent"]["changes"]








def test_markdown_is_scrubbed_before_tts():
    assert scrub_markdown("Export it as **control room reel**") == "Export it as control room reel"
    assert scrub_markdown("Open `sintel_fixed.mp4` now") == "Open sintel_fixed.mp4 now"
    for plain in ("5*3 and -5 degrees", "a file_name_here", "two  spaces stay"):
        assert scrub_markdown(plain) == plain


def test_a_spelled_name_is_recognised():
    for t in ("C, O, R, R, A, N", "C O R", "C. O. R."):
        assert _SPELLED.search(t)
    for t in ("I want a cup", "Plan A or B"):
        assert not _SPELLED.search(t)
