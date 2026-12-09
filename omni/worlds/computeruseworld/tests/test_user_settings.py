# tests of the user's settings: defaults, overrides, the voice call, strict keys
"""``screen_user`` settings: every key has a default (world.yaml has no section yet), the scenario and test overrides
merge over them, a voice call has no pop-ups, and an unknown key is refused."""

import pytest
from pydantic import ValidationError

from pathlib import Path

from computeruseworld.user.settings import CuwUserSettings, settings_from_call, settings_from_mapping

WORLD = Path(__file__).resolve().parents[1]


def test_defaults_without_a_section():
    s = settings_from_mapping(None)
    assert s.popups.enabled and s.popups.agent_silent_s == 1.0 and s.popups.min_gap_s == 8.0
    assert s.popups.request.match_share == 0.3 and "saved" in s.popups.report.cue_words
    assert s.point_at.move_s == 0.6 and s.point_at.lead_ms == 300.0
    assert s.stop.end_beat_id == "END" and s.stop.end.close_tail_s == 5.0
    assert s.frames.mask_new_mail and s.focus.enabled
    assert s.price_of(s.llm.model) is not None and s.price_of(s.decision_llm.model) is not None


def test_overrides_merge_deeply():
    s = settings_from_mapping({"popups": {"min_gap_s": 4.0}}, {"popups": {"request": {"match_share": 0.5}}})
    assert s.popups.min_gap_s == 4.0 and s.popups.request.match_share == 0.5 and s.popups.agent_silent_s == 1.0


def test_a_voice_call_shows_no_pop_ups():
    assert not settings_from_mapping({}, audio_visual=False).popups.enabled


def test_unknown_keys_are_refused():
    with pytest.raises(ValidationError):
        CuwUserSettings.model_validate({"popup": {"enabled": True}})  # SheetsWorld's old key
    with pytest.raises(ValidationError):
        CuwUserSettings.model_validate({"sort_hold": {}})




def test_the_world_yaml_block_in_user_md_loads(world_root):
    """docs/USER.md section 10 is what B01 merges into world.yaml: it must load, and it must say what the defaults
 say for the pop-up timing (so the doc and the code cannot drift apart)."""
    import re

    import yaml

    text = (world_root / "docs" / "USER.md").read_text(encoding="utf-8")
    block = re.search(r"```yaml\n(screen_user:\n.*?)```", text, re.S)
    assert block, "USER.md has no screen_user yaml block"
    raw = yaml.safe_load(block.group(1))["screen_user"]
    s = settings_from_mapping(raw)
    d = settings_from_mapping(None)
    assert s.popups == d.popups and s.frames == d.frames and s.point_at == d.point_at and s.stop == d.stop
    assert s.speech_inserts_enabled is True and s.llm.hedge_after_s == 3.0  # SheetsWorld's values


def test_no_dash_punctuation_in_my_files(world_root):
    """House style: no em dash, no en dash, no double hyphen as punctuation in files (a CLI flag is fine)."""
    import re

    files = [world_root / "docs" / "USER.md", world_root / "src" / "vm" / "notify.py",
             world_root / "tools" / "audio_visual" / "user" / "tools.json",
             *sorted((world_root / "src" / "user").glob("*.py")), *sorted((world_root / "tests").glob("test_user_*.py")),
             world_root / "tests" / "cuw_user_kit.py"]
    bad = []
    for f in files:
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), start=1):
            if chr(0x2014) in line or chr(0x2013) in line:
                bad.append(f"{f.name}:{i}: em or en dash")
            for m in re.finditer(r"--", line):
                after = line[m.end():m.end() + 1]
                if not (after.isalpha() or after == "-" or line[m.start() - 1:m.start()] in ("'", '"')):
                    bad.append(f"{f.name}:{i}: double hyphen as punctuation")
    assert bad == []


# == speech inserts, per world or scenario (INT's port call: "Not now." just after the useful pop-up)
def _effects():
    from tau2.data_model.audio_effects import SpeechEffectsConfig

    return SpeechEffectsConfig(enable_vocal_tics=True, enable_non_directed_phrases=True,
                               speech_insert_events_per_minute=0.7)


def test_insert_defaults_drop_the_phrases_and_keep_the_tics():
    # blocker: a random "Not now." can cancel a useful addition's payoff, so this world's default has no
    # out-of-turn phrases; the tics stay, but never inside a request line (tics_in_requests false)
    from computeruseworld.user.build import filter_inserts

    s = settings_from_mapping({"speech_inserts_enabled": True})
    assert s.speech_inserts.vocal_tics and not s.speech_inserts.non_directed_phrases
    assert s.speech_inserts.exclude == () and s.speech_inserts.quiet_after_popup_s == 60.0
    assert s.speech_inserts.tics_in_requests is False
    out = filter_inserts(_effects(), s)
    assert out.enable_vocal_tics and not out.enable_non_directed_phrases
    assert {i.type for i in out.get_out_of_turn_speech_inserts()} == {"vocal_tic"}


def test_tau_voice_exactly_is_one_setting_away():
    from computeruseworld.user.build import filter_inserts

    s = settings_from_mapping({"speech_inserts_enabled": True, "speech_inserts": {"non_directed_phrases": True}})
    cfg = _effects()
    assert filter_inserts(cfg, s) is cfg  # untouched: the inserts are Tau Voice's


def test_the_world_file_leaves_the_insert_defaults_to_the_user():
    # world.yaml sets the master switch only, so the call gets this world's defaults above
    import yaml

    from computeruseworld.user.settings import SECTION

    raw = yaml.safe_load((WORLD / "config" / "world.yaml").read_text(encoding="utf-8"))[SECTION]
    s = settings_from_mapping(raw)
    assert not s.speech_inserts.non_directed_phrases or s.speech_inserts.quiet_after_popup_s >= 60.0


def test_the_master_switch_turns_every_insert_off():
    from computeruseworld.user.build import filter_inserts

    out = filter_inserts(_effects(), settings_from_mapping({"speech_inserts_enabled": False}))
    assert out.get_out_of_turn_speech_inserts() == [] and out.speech_insert_events_per_minute == 0.0


def test_inserts_filtered_by_kind_and_by_phrase():
    from computeruseworld.user.build import filter_inserts

    s = settings_from_mapping({"speech_inserts_enabled": True,
                               "speech_inserts": {"non_directed_phrases": True,
                                                  "exclude": ["not now", "Can you wait?", "[cough]"]}})
    out = filter_inserts(_effects(), s)
    texts = [i.text for i in out.get_out_of_turn_speech_inserts()]
    assert "Not now." not in texts and "Can you wait?" not in texts and ".[cough][cough][cough]" in texts
    assert "One second." in texts  # only the named phrases go; "[cough]" is not the whole tic "cough cough cough"
    s = settings_from_mapping({"speech_inserts_enabled": True, "speech_inserts": {"non_directed_phrases": False}})
    out = filter_inserts(_effects(), s)
    assert not out.enable_non_directed_phrases and out.enable_vocal_tics
    assert all(i.type == "vocal_tic" for i in out.get_out_of_turn_speech_inserts())
    every = [i.text for i in _effects().non_directed_phrases]
    s = settings_from_mapping({"speech_inserts_enabled": True,
                               "speech_inserts": {"non_directed_phrases": True, "exclude": every}})
    assert not filter_inserts(_effects(), s).enable_non_directed_phrases  # nothing left: the kind is off


def test_a_scenario_can_switch_inserts_off_through_its_overrides():
    s = settings_from_mapping({"speech_inserts_enabled": True},
                              {"speech_inserts": {"non_directed_phrases": False, "quiet_after_popup_s": 20}})
    assert s.speech_inserts_enabled and not s.speech_inserts.non_directed_phrases
    assert s.speech_inserts.quiet_after_popup_s == 20.0
