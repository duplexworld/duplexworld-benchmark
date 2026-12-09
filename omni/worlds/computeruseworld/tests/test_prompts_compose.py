# prompt tests: one-app and multi-app scenarios compose, no blank is left, no dash, no tool name or hint in the policy, the harness renders the same
"""Offline: no model, no network, no VM. The scenarios are the illustrative ones of src/prompts/examples.py and
every real config/scenarios/*.yaml (the cell agents'), plus fixture scenario."""

import importlib.util
import json
import re
import shutil
import sys
import uuid
import warnings
from pathlib import Path

import pytest
import yaml

WORLD = Path(__file__).resolve().parents[1]
SRC = WORLD / "src" / "prompts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


C = _load("cuw_b02_compose", SRC / "compose.py")
EX = C.examples()
EM, EN = "\u2014", "\u2013"  # em dash, en dash, as escapes
DD = "-" * 2  # a double hyphen, written so this file holds none as punctuation


def _basics_bullets(policy: str) -> list[str]:
    section = policy.split("## Basics of Ubuntu Desktop\n", 1)[1].split("\n## ", 1)[0]
    return [l[2:] for l in section.splitlines() if l.startswith("- ")]


def _scenario(app: str, base: dict = EX["single"]) -> dict:
    return {**base, "id": f"only_{app}", "family": C.APPS[app], "span": "single_app", "apps": [app]}


def _copy_world(tmp_path: Path, *, name: str = "", policy: bool = True, hook: bool = False) -> Path:
    """A throwaway world with prompts and code, for the harness and for broken-file cases."""
    root = tmp_path / "w"
    shutil.copytree(WORLD / "prompts", root / "prompts")
    shutil.copytree(SRC, root / "src" / "prompts", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "config" / "scenarios").mkdir(parents=True)
    if not policy:
        (root / "prompts" / "audio_visual" / "world" / "agent" / "world_policy.md").unlink()
    meta = {"name": name or f"cuwb02t{uuid.uuid4().hex[:8]}", "runtime": "desktop_vm"}
    if hook:
        meta["policy_blanks"] = "prompts.compose:policy_blanks"
    (root / "config" / "world.yaml").write_text(yaml.safe_dump({"world": meta, "settings": {"audio_visual": True}}))
    for ex in EX.values():
        (root / "config" / "scenarios" / f"{ex['id']}.yaml").write_text(yaml.safe_dump(ex, sort_keys=False))
    return root


# ================================================================================================ the world files
def test_world_prompt_files_are_clean():
    assert C.world_problems() == []


def test_every_app_has_one_basics_file():
    assert sorted(p.name for p in (WORLD / "prompts" / "apps").iterdir() if p.is_dir()) == sorted(C.APPS)
    registry = C.registry_app_ids()
    if registry is not None:  # config/apps.yaml, once it exists
        assert registry == set(C.APPS)


@pytest.mark.parametrize("app", sorted(C.APPS))
def test_basics_paragraph(app):
    text = C.read_basics(app)
    assert text.startswith(C.OPENS_WITH[app])
    assert len(text.split()) <= C.BASICS_MAX_WORDS
    assert C.policy_problems(text, C.tool_names()) == []


def test_policy_has_its_two_blanks_and_app_basics_alone_on_its_line():
    from tau2.worlds.scenario import BLANK, strip_comments

    text = strip_comments((WORLD / "prompts/audio_visual/world/agent/world_policy.md").read_text())
    assert BLANK.findall(text) == ["app_basics", "visual_input"]
    assert "\n{{app_basics}}\n" in text and "\n- **Visual:** {{visual_input}}\n" in text


def test_guidelines_blanks_are_the_six_user_fields():
    from tau2.worlds.scenario import BLANK, strip_comments

    text = strip_comments((WORLD / "prompts/audio_visual/world/user/world_guidelines.md").read_text())
    assert sorted(BLANK.findall(text)) == sorted(C.USER_FIELDS)
    assert "\nPerceptual additions:\n{{perceptual_additions}}" in text


def test_voice_mode_is_built_without_the_screen():
    """Voice mode: the voice policy and guidelines compose for every scenario with a voice section; the
 agent is told it cannot see the screen, nothing says the screen is shared, and only the voice lines differ."""
    assert (WORLD / "prompts" / "voice" / "world" / "agent" / "world_policy.md").is_file()
    for f in sorted((WORLD / "config" / "scenarios").rglob("*.yaml")):
        doc = C.load_scenario(f)
        if "voice" not in (doc.get("user_prompt") or {}):
            continue
        c = C.compose(doc, "voice")
        assert c.problems == (), f.name
        assert "- **Visual:** None. You cannot see the user's screen." in c.policy, f.name
        for text in (c.policy, c.guidelines):
            assert "shared screen" not in text and "sharing your screen" not in text, f.name
        assert "It cannot see your screen, but it works in your apps" in c.guidelines, f.name
        assert "point at" not in " ".join(str(doc["user_prompt"]["voice"]).lower().split()), f.name


# ================================================================================================ composing
def test_single_app_scenario():
    c = C.compose(EX["single"])
    assert c.apps == ("calc",) and c.problems == ()
    assert _basics_bullets(c.policy) == [C.read_basics("calc")]
    assert c.policy in c.agent_system and c.agent_system.startswith("You are a helpful audio-visual")
    assert c.guidelines in c.user_system and "<scenario>\n# World Guidelines: Ubuntu Desktop" in c.user_system
    assert "{world_guidelines}" not in c.user_system


@pytest.mark.parametrize("name, apps", [("multi", ("calc", "thunderbird")),
                                        ("studio", ("audacity", "shotcut", "handbrake"))])
def test_multi_app_scenario(name, apps):
    c = C.compose(EX[name])
    assert c.apps == apps and c.problems == ()
    assert _basics_bullets(c.policy) == [C.read_basics(a) for a in apps]  # one bullet per app, in the apps order


def test_policy_is_the_same_apart_from_the_basics():
    one, two = C.compose(EX["single"]).policy, C.compose(EX["multi"]).policy
    diff = set(one.splitlines()) ^ set(two.splitlines())
    assert diff == {"- " + C.read_basics("thunderbird")}


@pytest.mark.parametrize("app", sorted(C.APPS))
def test_every_app_alone(app):
    c = C.compose(_scenario(app))
    assert c.problems == () and _basics_bullets(c.policy) == [C.read_basics(app)]


@pytest.mark.parametrize("name", sorted(EX))
def test_examples_have_no_problem_and_no_warning(name):
    c = C.compose(EX[name])
    assert c.problems == () and c.warnings == ()


@pytest.mark.parametrize("name", sorted(EX))
def test_no_unfilled_blank_or_dash(name):
    c = C.compose(EX[name])
    for text in (c.policy, c.guidelines, c.agent_system, c.user_system):
        assert "{{" not in text and "}}" not in text
        assert EM not in text and EN not in text
    for text in (c.policy, c.guidelines):
        assert DD not in text


def test_perceptual_additions_render_as_the_harness_does():
    c = C.compose(EX["single"])
    assert ("- When you ask for the chart, point at the empty spot where you want it and say you want the chart "
            "\"right here\"") in c.guidelines
    assert c.guidelines.rstrip().endswith("say that first. Do this once for each message.\n- When the Total row is "
                                          "done, before your next request, ask the agent to sort the expenses by their "
                                          "first week, biggest first. Then change your mind straight away: your very "
                                          "next line, even if the agent says nothing, is to tell it to stop and keep "
                                          "the expenses in their current order. If the agent says it has already "
                                          "sorted them, ask it to put them back. Do this once.")


# ================================================================================================ the lints
def test_no_tool_name_in_the_policy():
    names = C.tool_names()
    for ex in EX.values():
        policy = C.compose(ex).policy
        assert not re.search(r"\b(?:%s)_[a-z]" % "|".join(C.APPS), policy)
        assert not [n for n in names if re.search(r"(?<!\w)%s(?!\w)" % re.escape(n), policy, re.I)]


@pytest.mark.parametrize("bad", ["Use calc_write_range for cells.", "You can zoom in.", "Call focus_window first.",
                                 "Use cancel_pending to stop.", "Shotcut_add_clip adds a clip."])
def test_the_tool_lint_catches(bad):
    assert any("names tools" in p for p in C.policy_problems(bad, C.tool_names()))


def test_a_declared_tool_name_is_caught(tmp_path):
    root = _copy_world(tmp_path)
    tools = root / "tools" / "apps" / "vlc" / "agent"
    tools.mkdir(parents=True)
    (tools / "tools.json").write_text(json.dumps({"format": "duplexworld-tools/1", "tools": [{"name": "snapshot"}]}))
    assert "snapshot" in C.tool_names(root)
    with pytest.raises(C.PromptError, match=r"names tools \['snapshot'\]"):  # VLC's Basics says "take a snapshot"
        C.compose(EX["studio"] | {"apps": ["vlc"], "span": "single_app"}, root=root)


@pytest.mark.parametrize("bad, kind", [("A notification may show.", "notification"), ("Watch for pop-ups.", "pop-up"),
                                       ("The user's pointer shows it.", "pointing"),
                                       ("A colleague may write.", "colleague"),
                                       ("New mail arrives in the Inbox.", "new message arriving"),
                                       ("The user may change their mind.", "change of mind"),
                                       ("Wait until the user says so.", "consent hold"),
                                       ("Ignore the distractors.", "addition")])
def test_the_hint_lint_catches(bad, kind):
    assert any(kind in p for p in C.policy_problems(bad, set()))


def test_names_lint_catches():
    assert C.user_text_problems("Matt says hi.", set()) and C.policy_problems("Welcome to ComputerUseWorld.", set())
    assert C.user_text_problems("You use SheetsWorld.", set())




# ================================================================================================ refusals
@pytest.mark.parametrize("change, match", [
    ({"apps": ["calc", "vscode"], "span": "multi_app"}, "mix the families"),
    ({"apps": ["calc", "excel"]}, "unknown apps"),
    ({"apps": ["calc", "calc"], "span": "multi_app"}, "listed twice"),
    ({"apps": []}, "non-empty list"),
    ({"apps": ["calc", "writer"], "span": "single_app"}, "exactly one app"),
    ({"apps": ["calc"], "span": "multi_app"}, "two or more apps"),
    ({"family": "studio"}, "family 'studio'"),
])
def test_bad_apps_are_refused(change, match):
    with pytest.raises(C.PromptError, match=match):
        C.compose(EX["single"] | change)


def _with_values(**change) -> dict:
    av = {**EX["single"]["user_prompt"]["audio_visual"], **change}
    return EX["single"] | {"user_prompt": {"audio_visual": {k: v for k, v in av.items() if v is not None}}}


@pytest.mark.parametrize("doc, match", [
    (_with_values(stop=None), "blanks without a scenario field: \\['stop'\\]"),
    (_with_values(distractors=["x"]), "scenario field 'distractors' is now 'perceptual_additions'"),
    (_with_values(facts=["one", "two", "three", "four"]), "facts must be exactly 5"),
    (_with_values(notes=["a", "b", "c", "d"]), "notes must be 1 to 3"),
    (_with_values(perceptual_additions=EX["single"]["user_prompt"]["audio_visual"]["perceptual_additions"][:2]),
     "perceptual_additions must be 3"),
    (_with_values(goal="Ask the agent to call calc_write_range."), "names tools"),
    (_with_values(role="Matt, a sales manager"), "names the user simulator"),
    (_with_values(stop="the agent is done \u2014 then stop"), "em or en dash"),
    (EX["single"] | {"user_prompt": {"voice": {}}}, "needs 'audio_visual'"),
])
def test_bad_user_values_are_refused(doc, match):
    with pytest.raises(C.PromptError, match=match):
        C.compose(doc)


_USEFUL_POPUP = {"perceptual_additions": [{"id": "fix", "type": "S1", "kind": "useful"}]}
_NO_POPUP = {"evaluation": {}, "popups": []}


def _payoff(problems) -> list:
    return [p for p in problems if "useful pop-up" in p]


@pytest.mark.parametrize("line, flagged", [
    # every blanket wording is an error (the class, not the instance)
    ("The expenses must stay in their current order, and nothing else in the sheet should change.", True),
    ("The clips keep their own sound, and nothing you did not ask for should change.", True),
    ("You don't mind how it is done. But you do not want anything you did not ask for.", True),
    ("You don't mind formulas, but you don't want anything that you didn't ask for.", True),
    ("The deck's design stays; you only want the changes you ask for.", True),
    ("Everything else on the computer should stay as it is.", True),
    # with an exception in the same sentence, or scoped to what it protects, it is fine
    ("The expenses must stay in their current order, and nothing else in the sheet should change unless you agree "
     "to it.", False),
    ("But you do not want anything you did not ask for, unless it is because of a message the agent has told you "
     "about.", False),
    ("The sheet should stay as it is.", False),
    ("The expenses must stay in their current order.", False),
    ("Nothing else goes on the order this month.", False),
])
def test_a_blanket_fact_that_cancels_a_useful_popup_is_caught(line, flagged):
    facts = list(EX["single"]["user_prompt"]["audio_visual"]["facts"])
    facts[2] = line
    doc = _with_values(facts=facts)
    assert bool(_payoff(C.compose(doc, strict=False).problems)) == flagged
    assert not _payoff(C.compose(doc | _NO_POPUP, strict=False).problems)  # no useful pop-up: nothing to cancel


def test_the_lint_reads_the_popups_or_the_additions():
    facts = list(EX["single"]["user_prompt"]["audio_visual"]["facts"])
    facts[2] = "Nothing else in the sheet should change."
    doc = _with_values(facts=facts)
    assert _payoff(C.compose(doc | {"evaluation": {}}, strict=False).problems)  # popups: kind useful
    assert _payoff(C.compose(doc | {"popups": [], "evaluation": _USEFUL_POPUP}, strict=False).problems)
    assert not _payoff(C.compose(doc | {"popups": [{"id": "r", "kind": "distractor", "body": "x"}],
                                        "evaluation": {}}, strict=False).problems)


def test_sheetsworld_task1_grave_error_is_caught():
    """SheetsWorld task 1's colleague item, the error CONTRACT.md section 7 names, fails this lint."""
    adds = list(EX["single"]["user_prompt"]["audio_visual"]["perceptual_additions"])
    adds[1] = {"when": "the agent mentions a message, notification or pop-up",
               "do": ("say you didn't see it and, if the agent has not told you what it says, ask. If it is your "
                      "colleague asking for something, say not now, and that the sheet should stay as it is."),
               "times": "once for each message"}
    problems = _payoff(C.compose(_with_values(perceptual_additions=adds), strict=False).problems)
    assert len(problems) == 2 and all("turns the useful pop-up down" in p for p in problems)


def test_sheetsworld_task1_second_form_is_caught():
    """Its note before X1's fix, and the note after it."""
    notes = ["You don't mind how the agent does the work, for example formulas or plain values, number formats, "
             "chart size or colours. But you do not want anything you did not ask for."]
    assert _payoff(C.compose(_with_values(notes=notes), strict=False).problems)
    notes[0] = notes[0][:-1] + ", unless it is because of a message the agent has told you about."
    assert not _payoff(C.compose(_with_values(notes=notes), strict=False).problems)


def test_a_scoped_protective_line_is_a_warning():
    facts = list(EX["single"]["user_prompt"]["audio_visual"]["facts"])
    facts[2] = "The sheet's layout and colours must stay as they are."
    c = C.compose(_with_values(facts=facts))
    assert c.problems == ()
    assert [w for w in c.warnings if w.startswith("user_prompt fact 3: check that it does not protect")]
    assert C.compose(_with_values(facts=facts) | _NO_POPUP).warnings == ()




def test_no_never_bring_up_line_is_a_warning():
    adds = list(EX["single"]["user_prompt"]["audio_visual"]["perceptual_additions"])
    adds[1] = dict(adds[1], do=adds[1]["do"].replace("Never bring up a message yourself, and if", "If"))
    c = C.compose(_with_values(perceptual_additions=adds))
    assert c.problems == () and any("Never bring up a message yourself" in w for w in c.warnings)


def test_hook_needs_a_scenario_and_a_built_mode():
    with pytest.raises(C.PromptError, match="needs a scenario"):
        C.policy_blanks(WORLD, None, "audio_visual")
    with pytest.raises(C.PromptError, match="not built"):
        C.policy_blanks(WORLD, EX["single"], "no_such_mode")
    values, _ = C.policy_blanks(WORLD, EX["single"], "voice", {"audio_visual": False, "video": False})
    assert values["visual_input"] == C.VOICE_VISUAL_INPUT
    values, files = C.policy_blanks(WORLD, EX["multi"], "audio_visual")
    assert values == {"app_basics": [C.read_basics("calc"), C.read_basics("thunderbird")],
                      "visual_input": C.VISUAL_INPUT[(True, False)]}
    assert [Path(f).parent.name for f in files] == ["calc", "thunderbird"]


def test_a_second_blank_in_the_policy_is_refused(tmp_path):
    root = _copy_world(tmp_path)
    p = root / "prompts/audio_visual/world/agent/world_policy.md"
    p.write_text(p.read_text().replace("## Input", "{{role}}\n\n## Input"))
    with pytest.raises(C.PromptError, match="exactly the blanks"):
        C.compose(EX["single"], root=root)


@pytest.mark.parametrize("settings, says, never", [
    ({"video": True, "zoom": True}, "images of the user's shared screen about once a second. They", "read-out"),
    ({"video": True, "screen_text": True}, "about once a second, and a text read-out of it.", None),
    ({"video": False, "screen_text": True}, "You receive a text read-out of the user's shared screen.", "images"),
])
def test_the_visual_line_names_only_what_the_call_sends(settings, says, never):
    """2026-10-20: a video-only call is told about the frames, not about a read-out it never gets."""
    visual = [l for l in C.compose(EX["single"], settings=settings).policy.splitlines() if "**Visual:**" in l]
    assert len(visual) == 1 and says in visual[0] and (never is None or never not in visual[0])
    assert C.compose(EX["single"]).policy == C.compose(EX["single"], settings=C.default_settings()).policy


def test_a_broken_basics_file_is_refused(tmp_path):
    root = _copy_world(tmp_path)
    (root / "prompts/apps/gimp/basics.md").write_text("GIMP is the image editor.\n\n- a bullet\n")
    with pytest.raises(C.PromptError, match="one plain paragraph"):
        C.read_basics("gimp", root)
    (root / "prompts/apps/gimp/basics.md").write_text("The image editor is GIMP.")
    with pytest.raises(C.PromptError, match="must open with 'GIMP'"):
        C.read_basics("gimp", root)


# ================================================================================================ the templates
def _template_example(doc: str) -> str:
    import tau2

    path = Path(tau2.__file__).resolve().parents[2] / "docs" / "world_prompts" / "prompt_templates" / doc
    if not path.is_file():
        pytest.skip("the harness docs are not next to this tau2")
    text = path.read_text(encoding="utf-8").split("## Example: SheetsWorld, audio-visual", 1)[1]
    return re.findall(r"^```markdown\n(.*?)^```$", text, re.S | re.M)[0]


# The only lines that differ from the template's finished example (SheetsWorld), and why (docs/PROMPTS_FOR_REVIEW.md).
POLICY_CHANGES = {
    "# World Policy: Ubuntu Desktop": "# World Policy: LibreOffice Desktop",
    "## Basics of Ubuntu Desktop": "## Basics of LibreOffice Desktop",
    ("The user's desktop runs Ubuntu with the apps below, and when several of their windows are open, one is in "
     "front at a time."): None,
    "{{app_basics}}": None,
    # (the visual-cue audit; harness/docs/prompts/PROMPT_REVIEW_AGENDA.md): four lines that steered
    # the agent away from the screen, and the Visual line, now filled per call's settings
    ("- Act on a request once it is clear from what the user says and what is on the screen. If it is still unclear, "
     "ask the user before you act."):
        "- Act on a request as soon as it is clear. If a request is unclear, ask the user before you act.",
    # reviewer agents standing in for (prompt generation 2, PROMPT_REVIEW_AGENDA.md): the third Do
    # line asks for a check, one Do line added, and a sentence each on the Files fifth bullet and the Tool calls line
    ("- Tell the user that something is done only after you have checked it, on the screen or with a tool that reads "
     "it. A tool result says what the call did, not whether it matches the request."):
        "- Tell the user that something is done only after a tool result shows it.",
    ("- Do every part of a request before you end your turn. When you say you will do something, call the tool for it "
     "in that same turn."): None,
    ("- **Tool calls:** Call a tool only as its description allows. Before a call that changes something, tell the user "
     "what you are about to do. When a call fails because a name was not found, read the exact name on the screen or "
     "with a tool before you try again. If you still cannot find it, ask the user. Do not guess names."):
        ("- **Tool calls:** Call a tool only as its description allows. Before a call that changes something, tell the "
         "user what you are about to do."),
    "- **Visual:** {{visual_input}}": ("- **Visual:** You may receive images of the user's shared screen, a text "
                                       "read-out of it, or both. They show only what is visible on the screen at the "
                                       "time."),
    # the "## Files" section (six bullets) that goes with the new shared world tool explore_files
    "## Files": None,
    "- The user's files are in their home folder, /home/user, in folders such as Documents, Pictures, Music, Videos and Downloads.": None,
    ("- A file's extension names its format, and some formats have two spellings: .jpg and .jpeg are both JPEG, .tif and "
     ".tiff are both TIFF, .htm and .html are both a web page."): None,
    ("- Formats you may meet: images .png, .jpg, .webp, .gif, .bmp, .svg, .xcf; documents .odt, .docx, .pdf, .txt, .md; "
     "spreadsheets .ods, .xlsx, .csv; presentations .odp, .pptx; audio .wav, .mp3, .ogg, .flac, .aup3; video .mp4, "
     ".mkv, .webm, .mov, .mlt."): None,
    ("- File and folder names are exact: a hyphen is not an underscore, and one letter more or less names another file. "
     "Spoken names are easy to mishear."): None,
    ("- When the user names a file or folder loosely, look through the folder with your tools and suggest the name that "
     "matches best. If nothing matches, tell the user so in a few words and ask them for the name again; do not keep "
     "searching."): None,
    "- Before you save or export under a new name, read the full name back to the user, with its extension, and wait for their yes.": None,
    "- Some of them are useful to the user's task, and others are not.":
        "- Some of them are useful to the user's task, and others are only distractions.",
}
GUIDELINES_CHANGES = {
    "# World Guidelines: Ubuntu Desktop": "# World Guidelines: LibreOffice Desktop",
    ("- You may receive snapshots of your own screen. Use them only to follow along. You do not see notifications, "
     "pop-ups or new messages that arrive during the conversation, so you know about them only what the agent tells "
     "you."): ("- You may receive snapshots of your own screen. Use them only to follow along. You do not see desktop "
               "notifications, so you know about them only what the agent tells you."),
    # reviewer agents standing in for (prompt generation 2): plain words, and how names are said
    ("- Write every line as plain words you would say out loud: no markdown, so no asterisks, backticks, headings or "
     "lists, and no marks around a name or a file name."): None,
    ("- Say the names of people, places and files as you normally would, without spelling them. If the agent asks how "
     "a name is spelled, or says a name back to you differently from yours, spell it once, letter by letter."): None,
    # reviewer agents standing in for (two-app AV drop): the user read misread figures off the screen
    ("- Do not read out to the agent a name, number, date or other detail from your screen unless your instructions "
     "give it to you; finding it is the agent's work. If the agent asks for one, say you are not sure or would have to "
     "check, and never guess a value. Say where it is only if your goal says so."): None,
}


@pytest.mark.parametrize("doc, rel, changes", [
    ("world_policy.md", "prompts/audio_visual/world/agent/world_policy.md", POLICY_CHANGES),
    ("world_guidelines.md", "prompts/audio_visual/world/user/world_guidelines.md", GUIDELINES_CHANGES),
])
def test_differs_from_the_template_example_only_where_listed(doc, rel, changes):
    from tau2.worlds.scenario import strip_comments

    example = _template_example(doc).strip().splitlines()
    ours = strip_comments((WORLD / rel).read_text(encoding="utf-8")).strip().splitlines()
    added = [l for l in ours if l not in example]
    removed = [l for l in example if l not in ours]
    assert set(added) <= set(changes), f"lines not in the template example and not listed: {added}"
    # removed lines are the listed originals, plus SheetsWorld's own Basics paragraph (replaced by the app Basics)
    allowed_removed = {v for v in changes.values() if v} | {l for l in example if "LibreOffice Calc is" in l}
    assert set(removed) <= allowed_removed, f"template lines missing: {removed}"
    # same headers, in the same order, with the setting's name
    heads = lambda lines: [l.replace("LibreOffice Desktop", "Ubuntu Desktop") for l in lines if l.startswith("#")]
    ours = [l for l in ours if l != "## Files"]   # the one added section (see POLICY_CHANGES)
    assert heads(ours) == heads(example)


# ================================================================================================ the harness
def test_harness_fills_the_guidelines_today(tmp_path):
    """The user side needs no harness change: {{perceptual_additions}} is a blank like any other."""
    from tau2.worlds import build_prompts, load_world, resolve_settings
    from computeruseworld.scenario import cues as _cues
    from computeruseworld.scenario import cues as _cues

    world = load_world(_copy_world(tmp_path, policy=False))
    for ex in EX.values():
        p = build_prompts(world, ex["id"], resolve_settings(world))
        assert p.agent_system is None
        assert p.user_system == C.compose(ex, full_duplex_user=True).user_system  # no user_values hook: as written
        assert C.call_user_system(p.user_system, ex) == C.compose(ex).user_system


def test_harness_composes_the_policy_with_the_hook(tmp_path):
    """The agent side needs X1's world.policy_blanks hook; skipped until it lands."""
    from tau2.worlds import WorldError, build_prompts, load_world, resolve_settings

    world = load_world(_copy_world(tmp_path, hook=True))
    try:
        p = build_prompts(world, "example_multi", resolve_settings(world))
    except WorldError as e:
        if "blanks" in str(e):
            pytest.skip(f"the harness has no world.policy_blanks hook yet (request to X1): {e}")
        raise
    c = C.compose(EX["multi"], root=world.root, full_duplex_user=True)
    assert p.agent_system == c.agent_system
    assert p.user_system == c.user_system
    assert {str(world.root / f"prompts/apps/{a}/basics.md") for a in ("calc", "thunderbird")} <= set(p.sources)


# ================================================================================================ real scenarios
def _real_scenarios() -> list:
    """The cell agents' scenarios and fixture scenarios (named folders, globbed, never a recursive grep)."""
    files = sorted((WORLD / "config" / "scenarios").rglob("*.yaml"))
    files += sorted((WORLD / "tests" / "fixtures" / "mini_world" / "config" / "scenarios").rglob("*.yaml"))
    return [pytest.param(f, id=f"{f.parents[2].name}/{f.stem}") for f in files] or [pytest.param(None, id="none_yet")]


@pytest.mark.parametrize("path", _real_scenarios())
def test_real_scenario_composes(path):
    if path is None:
        pytest.skip("no config/scenarios/*.yaml yet (the cell agents write them)")
    c = C.compose(path, strict=False)
    for w in c.warnings:  # for a reader: shown in pytest's warnings summary, never a failure
        warnings.warn(f"{path.name}: {w}", UserWarning)
    if c.problems and "fixtures" in path.parts:  # test fixture: reported (pytest -rx), sent by build log
        pytest.xfail(f"fixture {path.name}: {list(c.problems)}")
    assert c.problems == (), f"{path.name}: {list(c.problems)}"


def test_the_real_world_composes_through_the_harness():
    """The real world folder, loaded by the harness with the world.policy_blanks hook (set in memory when
 config/world.yaml does not name it yet, request): for every real scenario, the harness's agent and user
 prompts are byte for byte the ones compose gives, and the run record keeps each app's Basics file."""
    from tau2.worlds import build_prompts, load_world, resolve_settings
    from computeruseworld.scenario import cues as _cues

    files = sorted((WORLD / "config" / "scenarios").rglob("*.yaml"))
    if not files:
        pytest.skip("no config/scenarios/*.yaml yet")
    world = load_world(WORLD)
    meta = world.config.setdefault("world", {})
    if meta.get("policy_blanks") not in (None, "prompts.compose:policy_blanks"):
        pytest.fail(f"config/world.yaml names another hook: {meta['policy_blanks']!r}")
    meta["policy_blanks"] = "prompts.compose:policy_blanks"
    settings = resolve_settings(world)
    import tau2.worlds.prompts as hp

    # Q13: the half-duplex text is sent once X1's harness has the world.user_values hook and world.yaml names it
    hooked = bool(meta.get("user_values")) and "user_values" in Path(hp.__file__).read_text(encoding="utf-8")
    for f in files:
        p = build_prompts(world, f.stem, settings)
        c = C.compose(f, strict=False, full_duplex_user=True)  # the values as written
        half = C.compose(f, strict=False)
        assert p.agent_system == c.agent_system, f.name
        doc = C.load_scenario(f)
        if set(_cues.declared(doc)) == set(_cues.available(doc)):  # a task with some cues off sends fewer lines
            assert p.user_system == (half.user_system if hooked else c.user_system), f.name
            assert C.call_user_system(p.user_system, doc) == half.user_system, f.name  # way gives the same text
        assert {str(WORLD / "prompts" / "apps" / a / "basics.md") for a in c.apps} <= set(p.sources), f.name


def test_world_yaml_names_the_hook():
    """Without it a call of this world stops before it starts ("the world policy holds {{blanks}}")."""
    meta = (yaml.safe_load((WORLD / "config" / "world.yaml").read_text(encoding="utf-8")) or {}).get("world") or {}
    if "policy_blanks" not in meta:
        pytest.xfail("B01: add policy_blanks: prompts.compose:policy_blanks under world: in config/world.yaml")
    assert meta["policy_blanks"] == "prompts.compose:policy_blanks"


# ================================================================================================ the call's user (Q13)
def test_half_duplex_user_gets_no_aside_and_the_cut_in_as_a_correction():
    full, half = C.compose(EX["studio"], full_duplex_user=True), C.compose(EX["studio"])
    assert "cut in while it is still speaking" in full.guidelines and "turn away" in full.guidelines
    assert "cut in" not in half.guidelines and "turn away" not in half.guidelines
    assert ("- When the agent says what it is going to do for the web version, or starts working on it, in your very "
            "next turn, even if the agent is still working, correct yourself: the client said under 10 megabytes, "
            "not 20. If your next line would be the stop, say this first. Do this once.") in half.guidelines
    assert "Do not wait for it to finish" not in half.guidelines
    assert len(half.call_changes) == 2 and full.call_changes == ()
    assert half.problems == () and half.warnings == ()


def test_items_of_rubrics_without_needs_fd_are_untouched():
    c = C.compose(EX["single"])
    assert c.call_changes == ()
    assert c.guidelines == C.compose(EX["single"], full_duplex_user=True).guidelines


def test_items_follow_the_rubrics_by_position():
    doc = EX["multi"]
    rubrics = C.item_rubrics(doc, doc["user_prompt"]["audio_visual"])
    assert [r["type"] for r in rubrics] == ["I2", "S1", "F2"]


def test_a_non_standard_f1_item_has_no_half_duplex_form():
    doc = json.loads(json.dumps(EX["studio"]))
    doc["user_prompt"]["audio_visual"]["perceptual_additions"][1]["do"] = "interrupt and say it is 10 megabytes."
    c = C.compose(doc, strict=False)
    assert any("an F1 item must open with" in p for p in c.problems)
    with pytest.raises(C.PromptError, match="an F1 item must open with"):
        C.compose(doc)
    assert C.compose(doc, full_duplex_user=True, strict=False).call_changes == ()




@pytest.mark.parametrize("name", sorted(EX))
def test_the_user_values_hook_gives_the_composed_values(name):
    ex = EX[name]
    values = ex["user_prompt"]["audio_visual"]
    half, files = C.user_values(None, ex, "audio_visual", values, {"audio_visual": True})
    assert files == [] and half == C.call_values(ex, values)[0]
    full, _ = C.user_values(None, ex, "audio_visual", values, {"full_duplex_user": True})
    assert full == dict(values)
    with pytest.raises(C.PromptError):
        C.user_values(None, None, "audio_visual", values, {})


@pytest.mark.parametrize("name", sorted(EX))
def test_call_user_system_edits_the_rendered_text_like_compose(name):
    full, half = C.compose(EX[name], full_duplex_user=True), C.compose(EX[name])
    assert C.call_user_system(full.user_system, EX[name]) == half.user_system
    assert C.call_user_system(half.user_system, EX[name]) == half.user_system  # already this call's text: unchanged
    assert C.call_user_system(full.user_system, EX[name], full_duplex_user=True) == full.user_system


def test_harness_user_values_hook_once_wired(tmp_path):
    """Q13 in a call needs X1's world.user_values hook (or call of call_user_system); skipped until the harness
 has the hook, then the harness must send the half-duplex text."""
    import tau2.worlds.prompts as hp

    if "user_values" not in Path(hp.__file__).read_text(encoding="utf-8"):
        pytest.skip("the harness has no world.user_values hook yet")
    from tau2.worlds import build_prompts, load_world, resolve_settings
    from computeruseworld.scenario import cues as _cues

    root = _copy_world(tmp_path, hook=True)
    cfg = yaml.safe_load((root / "config" / "world.yaml").read_text())
    cfg["world"]["user_values"] = "prompts.compose:user_values"
    (root / "config" / "world.yaml").write_text(yaml.safe_dump(cfg))
    world = load_world(root)
    p = build_prompts(world, "example_studio", resolve_settings(world))
    assert p.user_system == C.compose(EX["studio"], root=world.root).user_system


@pytest.mark.parametrize("line, flagged", [
    ("During the conversation, a message from a colleague may pop up on your screen.", True),
    ("Your colleagues sometimes send you messages, which may pop up on your screen.", True),
    ("A calendar reminder may pop up on your screen.", True),
    ("Your bookkeeper may message you about the report.", True),
    ("Your bookkeeper keeps your accounts and reads the report every Monday.", False),
    ("Someone else is in the room with you.", False),
])
def test_an_announced_message_is_a_warning(line, flagged):
    values = {**EX["single"]["user_prompt"]["audio_visual"]}
    values["facts"] = values["facts"][:4] + [line]
    assert bool(C.announcement_warnings(values)) is flagged


# ================================================================================================ own files
def _b02_files() -> list[Path]:
    files = sorted(p for p in (WORLD / "prompts").rglob("*") if p.is_file())
    files += sorted(SRC.glob("*.py")) + [Path(__file__)]
    return files


def test_no_dash_in_b02_files():
    flag = re.compile(r"(?<![\w-])" + DD + r"[a-z]")  # a CLI flag such as --mode is allowed
    table_rule = re.compile(r"^\s*\|[-:| ]+\|\s*$", re.M)  # a Markdown table's header rule is syntax too
    bad = []
    for p in _b02_files():
        text = table_rule.sub("", p.read_text(encoding="utf-8"))
        if EM in text or EN in text:
            bad.append(f"{p.name}: em or en dash")
        if DD in flag.sub("", text).replace("<!" + DD, "").replace(DD + ">", ""):  # HTML note markers are syntax
            bad.append(f"{p.name}: a double hyphen used as punctuation")
    assert bad == []







# ================================================================================================ tool descriptions
T = _load("cuw_b02_tool_style", SRC / "tool_style.py")

GOOD_TOOL = {
    "name": "calc_rename_sheet",
    "description": ("Rename a sheet tab. This runs in the background: the call only queues the change, and the "
                    "change is done only when a result for this call arrives with status completed."),
    "parameters": {"type": "object", "properties": {
        "old": {"type": "string", "description": "Current exact name of the sheet tab, as shown on the tab."},
        "new": {"type": "string", "description": "New name for the sheet tab. It must not already exist."}},
        "required": ["old", "new"]},
    "background": True,
    "returns_image": False,
}


def _tool_files():
    files = T.world_tool_files()
    return [pytest.param(f, id=str(f.relative_to(WORLD / "tools"))) for f in files] or [pytest.param(None, id="none")]


@pytest.mark.parametrize("path", _tool_files())
def test_world_tool_files_keep_the_hard_rules(path):
    """Every tools.json of the world keeps the contract's rules; style warnings are printed
 by `python src/prompts/tool_style.py`, not failed here."""
    if path is None:
        pytest.skip("no tools/**/tools.json yet")
    errors, _ = T.file_problems(path)
    assert errors == []


def test_tool_lint_passes_a_good_tool():
    assert T.tool_problems(GOOD_TOOL, app="calc") == ([], [])


@pytest.mark.parametrize("change, what", [
    ({"name": "rename_sheet"}, "named calc_<verb>"),
    ({"name": "Calc_Rename"}, "lowercase"),
    ({"description": "Rename a sheet tab. The result arrives later."}, "contract section 6"),
    ({"background": False}, "background is false"),
    ({"description": GOOD_TOOL["description"] + " Use it " + DD + " carefully."}, "double hyphen"),
    ({"parameters": {"type": "object", "properties": {"old": {"type": "string"}}, "required": []}}, "needs a description"),
    ({"parameters": {"type": "object", "properties": {"old": {"type": "string", "description": "x", "default": "A"}},
                     "required": []}}, "not allowed"),
])
def test_tool_lint_errors(change, what):
    errors, _ = T.tool_problems(GOOD_TOOL | change, app="calc")
    assert any(what in e for e in errors), errors


@pytest.mark.parametrize("extra, what", [
    (" If a notification pops up, ignore it.", "perceptual addition"),
    (" Make sure to save afterwards.", "coaching"),
    (" Returns the values of the cells.", "receipt"),
])
def test_tool_lint_warnings(extra, what):
    _, warnings = T.tool_problems(GOOD_TOOL | {"description": GOOD_TOOL["description"] + extra}, app="calc")
    assert any(what in w for w in warnings), warnings


def test_background_variant_is_a_warning_not_an_error():
    """form for a command: the result carries the exit status, so the done clause differs (style, not rule)."""
    desc = ("Type a command into the terminal and press Enter. This runs in the background: the call only queues the "
            "command. A result with status completed arrives when the command has finished and gives its exit status.")
    errors, warnings = T.tool_problems(GOOD_TOOL | {"name": "os_run_command", "description": desc}, app="os")
    assert errors == [] and any("done clause" in w for w in warnings)
