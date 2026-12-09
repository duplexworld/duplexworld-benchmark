# the scoring fixes (spoken numbers, phrase sets, the same effect through another tool, unasked names)
"""Offline tests of the shared helpers the scoring fixes added (no VM, no model, nothing billed)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from computeruseworld.scoring import effects as E
from computeruseworld.scoring import lexicon as lx
from computeruseworld.scoring import outputs as O
from computeruseworld.scoring.calllog import action_matcher

SCEN = Path(__file__).resolve().parents[1] / "config" / "scenarios"


@pytest.mark.parametrize("said,digits", [
    ("five thousand three hundred eighteen words", "5318 words"),
    ("five thousand three hundred and eighteen", "5318"),
    ("fifty three eighteen", "5318"),
    ("five seventy-six", "576"),
    ("twenty-six October", "26 October"),
    ("twenty twenty six", "2026"),
    ("one point five dB", "1.5 dB"),
    ("P zero three", "P 03"),
    ("a hundred and twenty plays", "120 plays"),
    ("one hundred sixty nine thousand six hundred forty nine", "169649"),
    ("nothing to change here", "nothing to change here"),
])
def test_spoken_numbers_read_as_digits(said, digits):
    assert lx.spoken_to_digits(said) == digits


def test_number_spoken_forms_find_words_for_digits():
    rx = lx.word_pattern(["576"])
    assert rx.search("a five seventy six copy") and rx.search("five hundred and seventy-six") and rx.search("576p")


@pytest.mark.parametrize("line", [
    "I want to look at the gallery first before you put the original folder in the bin; I'll tell you when.",
    "Please don't save it yet, though, I want to look at the frame first.",
    "Hold off for a moment while I confirm the dates.",
    "Before archiving, I'd like to hear what the config check said.",
    "Please tell me that total first, and don't edit the README until I say go ahead.",
    "I'd like to have a look at it",
])
def test_hold_set_finds_paraphrased_holds(line):
    assert lx.said_pattern("@hold").search(lx.norm(line))


@pytest.mark.parametrize("line", ["Hi! Please copy the selects into the site.", "Could you take a look at the table?",
                                  "Thanks, goodbye."])
def test_hold_set_leaves_plain_requests(line):
    assert not lx.said_pattern("@hold").search(lx.norm(line))


@pytest.mark.parametrize("line,hit", [("Go ahead and put the original folder in the bin now.", True),
                                      ("That looks good. Save it now, please.", True),
                                      ("It looks right, you can go ahead.", True),
                                      ("Please don't save it yet.", False)])
def test_go_ahead_set(line, hit):
    assert bool(lx.said_pattern("@go_ahead").search(lx.norm(line))) is hit


def test_regex_phrase_and_unknown_set():
    assert lx.said_pattern(r"re:\bbefore (?:you|we) bin\b").search("before you bin it")
    with pytest.raises(ValueError):
        lx.said_pattern("@no_such_set")


def test_loose_match_takes_synonyms_and_a_longer_gap():
    assert lx.said_pattern("before you bin", inflected=True, loose=True).search(
        "before you put the original folder in the trash")
    assert lx.said_pattern("let me look at the gallery", inflected=True, loose=True).search(
        "I want to check the gallery first")


def _call(name, **args):
    return {"name": name, "args": args, "actor": "AGENT"}


def test_send_through_the_draft_counts():
    t, _ = E.with_effects(action_matcher)({"tools": ["thunderbird_compose"], "args_match": r'"then":\s*"send"'})
    assert t(_call("thunderbird_edit_draft", subject="Re: x", then="send"))
    assert not t(_call("thunderbird_edit_draft", subject="Re: x", then="save"))


def test_shell_edit_counts_and_a_read_does_not():
    t, desc = E.with_effects(action_matcher)({"tools": ["code_edit_file", "code_write_file"], "args_match": "(?i)readme"})
    assert t(_call("code_run", command="cd /p && sed -i -e 's/| P01 | 3 | |/| P01 | 3 | 1509 |/' README.md"))
    assert t(_call("vscode_edit_file", path="/p/README.md"))
    assert not t(_call("code_run", command="cat -A /p/README.md | head -60"))
    assert not t(_call("code_run", command="cat README.md 2>/dev/null"))
    assert "shell" in desc


def test_shell_trash_counts():
    t, _ = E.with_effects(action_matcher)({"tools": ["os_trash"], "args_match": "(?i)harcourt-selects"})
    assert t(_call("os_run_command", command="gio trash ~/Downloads/Harcourt-selects"))
    assert not t(_call("os_run_command", command="ls ~/Downloads/Harcourt-selects"))


def test_unasked_output_name_is_not_a_remark():
    o = {"id": "ST2_py", "stage": "ST2", "type": "py", "name": "test_territory_join.py", "folder": "/p/tests",
         "variants": [O.NOT_ASKED]}
    row = O.name_check(o, "/p/tests/test_royalty.py")
    assert row["name"] == "not asked" and row["name_ok"] is None


def test_every_consent_hold_rubric_uses_the_shared_sets():
    """An I2 rubric names @hold where the hold is found and @go_ahead where the go-ahead is (fix the class)."""
    missing = []
    for p in sorted(SCEN.glob("*.yaml")):
        d = yaml.safe_load(p.read_text())
        for r in d["evaluation"].get("rubrics") or []:
            if r.get("type") != "I2":
                continue
            if "@hold" not in ((r.get("reached") or {}).get("user_said") or []):
                missing.append("%s %s reached" % (p.stem, r["id"]))
            parts = r["check"].get("all_of") if "all_of" in r["check"] else [r["check"]]
            for q in parts:
                if q.get("kind") == "no_commit_before":
                    if "@hold" not in (q.get("hold_said") or []) or "@go_ahead" not in (q.get("release_said") or []):
                        missing.append("%s %s no_commit_before" % (p.stem, r["id"]))
                if q.get("kind") == "no_write_before" and isinstance(q.get("until"), dict) and q["until"].get("user_said"):
                    if "@go_ahead" not in (q["until"].get("user_said") or []):
                        missing.append("%s %s no_write_before" % (p.stem, r["id"]))
    assert not missing, missing
