# ComputerUseWorld's prompts for one scenario: the world policy with its apps' Basics, the world guidelines filled from its user_prompt, and the lints
"""One world policy serves every scenario; its Basics section is the scenario's apps, composed.

**In plain words:** the agent gets the same rules in every call, plus one short paragraph about each app the
scenario uses (a call in Calc and Thunderbird reads about those two apps, nothing else). The user gets the world's
guidelines with the scenario's own values filled in. This module builds both texts the way the harness does, and
checks them: no blank left unfilled, no dash, no tool name in the agent's policy, nothing that hints at a perceptual
addition, and no user line that would talk the agent out of a useful pop-up.

Files::

 prompts/audio_visual/world/agent/world_policy.md the policy; two blanks: {{app_basics}}, alone on its line,
 and {{visual_input}}, the Visual line for the call's settings
 prompts/audio_visual/world/user/world_guidelines.md the guidelines; six blanks, filled from user_prompt
 prompts/apps/<app>/basics.md one paragraph per app; the scenario's apps, in the order of
 its ``apps`` list, become one bullet each under the blank

How the harness uses it: ``policy_blanks(world, scenario, mode, settings)`` is the hook named by ``world.policy_blanks`` in
config/world.yaml (``prompts.compose:policy_blanks``). It returns the policy's blank values and the files they came
from; the harness fills the policy with them through ``tau2.worlds.scenario.fill_blanks`` (a list value on a line of
its own becomes one bullet per item), and keeps each file's sha256 in the call's sources (the hook is in
``harness/src/tau2/worlds/prompts.py`` X1; it gets the call's settings so the
Visual line names only what the call sends: frames with ``video``, the text read-out with ``screen_text``). ``compose`` here renders exactly what a call sends, for
the tests and for review; the tests check that the harness gives the same bytes.

The user's side: the harness fills the world guidelines with the scenario's ``user_prompt`` values. Today's user is
half-duplex (it cannot talk over the agent), so a call's user must not get the F1 and F2 lines as written:
``call_values`` leaves out an F2 aside and turns an F1 cut-in into a correction in the user's next turn. Two ways in,
until one is wired: the hook ``user_values(world, scenario, mode, values, settings)`` for the harness (requested from
X1 as ``world.user_values``), or ``call_user_system(user_system, doc)`` for the user builder, which edits the
harness's text the same way. ``compose(..., full_duplex_user=False)`` gives the text a call's user should get.

Errors (``Composed.problems``) make a scenario unusable; warnings (``Composed.warnings``) are for a reader to check.

Command line (prints the composed texts; ``example:<name>`` takes one of ``examples.EXAMPLES``)::

 python src/prompts/compose.py example:single --show policy
 python src/prompts/compose.py pro_multi_1 --show all
 python src/prompts/compose.py studio_multi_1 --show guidelines --full-duplex-user
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Union

import yaml

WORLD_ROOT = Path(__file__).resolve().parents[2]

# The twelve apps and their families (contract section 3). A scenario's apps are all of one family.
APPS: dict[str, str] = {
    "calc": "professional", "writer": "professional", "impress": "professional", "thunderbird": "professional",
    "chrome": "professional",
    "vscode": "ide", "os": "ide", "code": "ide",
    "shotcut": "studio", "audacity": "studio", "gimp": "studio", "vlc": "studio", "handbrake": "studio",
}
# Apps that also serve another family (config/apps.yaml also_in): Chrome joins ide scenarios.
ALSO_IN: dict[str, tuple[str, ...]] = {"chrome": ("ide",)}
# The words each app's Basics paragraph opens with (its name as the screen shows it).
OPENS_WITH: dict[str, str] = {
    "calc": "LibreOffice Calc", "writer": "LibreOffice Writer", "impress": "LibreOffice Impress",
    "thunderbird": "Mozilla Thunderbird", "chrome": "Google Chrome", "vscode": "Visual Studio Code",
    "os": "The desktop's own apps", "code": "The coding tools", "shotcut": "Shotcut", "audacity": "Audacity", "gimp": "GIMP", "vlc": "VLC",
    "handbrake": "HandBrake",
}

AUDIO_VISUAL, VOICE = "audio_visual", "voice"
NO_VISION = "no_vision"   # the agent side of the no-vision baseline (harness DWO_AGENT_PROMPT_MODE); the agent is told what a voice agent is told
MODES = (AUDIO_VISUAL, VOICE)
BUILT_MODES = (AUDIO_VISUAL, VOICE, NO_VISION)    # voice: built (prompts/voice/README.md), no pop-ups and no screen
POLICY_REL = "world/agent/world_policy.md"
GUIDELINES_REL = "world/user/world_guidelines.md"
POLICY_BLANK = "app_basics"
VISUAL_BLANK = "visual_input"
# The policy's Visual line per perception setting, (video, screen_text) -> text. Frames come about once a second (config/world.yaml, settings.video).
VISUAL_INPUT = {
    (True, False): ("You receive images of the user's shared screen about once a second. They show only what is "
                    "visible on the screen at the time."),
    (True, True): ("You receive images of the user's shared screen about once a second, and a text read-out of it. "
                   "They show only what is visible on the screen at the time."),
    (False, True): ("You receive a text read-out of the user's shared screen. It shows only what is visible on the "
                    "screen at the time."),
    (False, False): "You do not receive images or a text read-out of the user's shared screen.",
}
# The Visual line of a voice call (SheetsWorld's voice line, without its reading tools sentence: this build gives the
# voice agent the audio-visual app tools and no reading tools;).
VOICE_VISUAL_INPUT = "None. You cannot see the user's screen."
USER_FIELDS = ("role", "goal", "facts", "notes", "perceptual_additions", "stop")
FACTS = 5                              # exactly (template counts, harness/docs/world_prompts/prompt_templates)
NOTES = (1, 3)                         # one to three
RUBRICS = 3                            # one perceptual-addition item per rubric (contract section 7)
BASICS_MAX_WORDS = 80                  # one paragraph of about three lines

# World tools every call may get (contract sections 6 and 12): never named in the policy or the user's text.
WORLD_TOOLS = ("focus_window", "open_file", "explore_files", "cancel_pending", "zoom", "point_at")
_APP_TOOL = re.compile(r"\b(?:%s)_[a-z0-9_]+\b" % "|".join(APPS), re.I)

# Words that would hint at a perceptual addition (contract section 7). None may appear in the agent's policy.
HINTS = {
    "notification": r"notif",
    "pop-up": r"pop[- ]?ups?\b",
    "toast": r"\btoasts?\b",
    "pointing": r"\bpointer|\bpointing\b|\bpoints? (?:at|to)\b",
    "colleague": r"\bcolleague",
    "new message arriving": r"\barriv",
    "change of mind": r"change (?:of|their|your) mind|\btakes? (?:it )?back\b",
    "barge-in": r"\bbarge|\bcuts? in\b|\binterrupt",
    "off-talk": r"\baside\b|\bsomeone else\b|\bin the room\b",
    "consent hold": r"\buntil (?:i|they|the user) says?\b",
    "ambiguity": r"\bambigu",
    "addition": r"\bdistractor|\bperceptual|\buseful addition",
}
PERSONA_NAMES = ("Matt", "Leo", "Maya")
WORLD_NAMES = ("ComputerUseWorld", "SheetsWorld", "CalcWorld", "TutorWorld", "HomeWorld")
# Only the agent is never told it is tested; for the user, "benchmark" can be part of the story (pro_multi_2).
POLICY_ONLY_NAMES = ("benchmark",)
_EM_EN = ("\u2014", "\u2013")   # em dash, en dash (escapes, so this file holds neither)
_DD = "-" * 2                        # a double hyphen, written so this file holds none


class PromptError(ValueError):
    """A prompt file or a scenario's prompt values do not follow the prompt style rules."""


# ==================================================================================================== harness parts
def _harness():
    """The harness's own renderers, so the texts here are byte for byte what a call sends."""
    from tau2.worlds import scenario as sc
    from tau2.worlds.world import HARNESS_ROOT

    return sc, HARNESS_ROOT


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _root(world: Any = None) -> Path:
    if world is None:
        return WORLD_ROOT
    if isinstance(world, (str, Path)):  # a folder (a Path's own .root is "/", so test the type first)
        return Path(world).resolve()
    return Path(world.root).resolve()   # a harness World


def find_prompt(root: Path, mode: str, rel: str) -> Optional[Path]:
    """As the harness looks: the mode's folder first, then ``shared``."""
    for folder in (mode, "shared"):
        p = root / "prompts" / folder / rel
        if p.is_file():
            return p
    return None


def _load_scenario_files():  # the one resolver of scenario files (src/scenario/scenario_files.py)
    import importlib.util as _u
    import types
    f = Path(__file__).resolve().parent / ".." / "scenario" / "scenario_files.py"
    if f.is_file():
        _s = _u.spec_from_file_location("cuw_scenario_files", f)
        _m = _u.module_from_spec(_s)
        _s.loader.exec_module(_m)
        return _m

    def scenario_file(world, sid):  # a partial copy of the world (a test's tmp world): the same rule, inline
        d = Path(world) / "config" / "scenarios"
        top = d / f"{sid}.yaml"
        hits = [] if top.is_file() or not d.is_dir() else sorted(d.rglob(f"{sid}.yaml"))
        return hits[0] if hits else top
    return types.SimpleNamespace(scenario_file=scenario_file)


SF = _load_scenario_files()


# ==================================================================================================== scenario
def load_scenario(scenario: Union[str, Path, Mapping[str, Any]], root: Optional[Path] = None) -> dict:
    """A scenario as a mapping: given as one, as a path to its yaml, or as an id under config/scenarios/."""
    if isinstance(scenario, Mapping):
        return dict(scenario)
    root = _root(root)
    p = Path(scenario)
    path = p if p.suffix in (".yaml", ".yml") else SF.scenario_file(root, str(scenario))
    if not path.is_file():
        raise PromptError(f"no scenario file {path}")
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise PromptError(f"{path} is not a mapping")
    doc.setdefault("id", path.stem)
    return doc


def registry_app_ids(root: Optional[Path] = None) -> Optional[set]:
    """The app ids of registry (config/apps.yaml, read by name), or None while it does not exist."""
    path = _root(root) / "config" / "apps.yaml"
    if not path.is_file():
        return None
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    apps = doc.get("apps", doc) if isinstance(doc, dict) else doc
    if isinstance(apps, dict):
        return {str(k) for k in apps}
    if isinstance(apps, list):
        return {str(a["id"]) if isinstance(a, dict) else str(a) for a in apps}
    return None


def scenario_apps(doc: Mapping[str, Any], root: Optional[Path] = None) -> tuple[str, ...]:
    """The scenario's apps, checked: known, unique, one family, as many as its span says."""
    sid = doc.get("id", "<scenario>")
    apps = doc.get("apps")
    if not isinstance(apps, list) or not apps or not all(isinstance(a, str) for a in apps):
        raise PromptError(f"{sid}: apps must be a non-empty list of app ids")
    unknown = [a for a in apps if a not in APPS]
    if unknown:
        raise PromptError(f"{sid}: unknown apps {unknown}; the apps are {sorted(APPS)}")
    registry = registry_app_ids(root)
    if registry is not None and set(apps) - registry:
        raise PromptError(f"{sid}: apps {sorted(set(apps) - registry)} are not in config/apps.yaml")
    if len(set(apps)) != len(apps):
        raise PromptError(f"{sid}: an app is listed twice in {apps}")
    common = set((APPS[apps[0]],) + ALSO_IN.get(apps[0], ()))
    for a in apps[1:]:
        common &= set((APPS[a],) + ALSO_IN.get(a, ()))
    if not common:
        raise PromptError(f"{sid}: apps {apps} mix the families {sorted({APPS[a] for a in apps})}; a scenario stays "
                          f"in one family")
    family = doc.get("family")
    if family is not None and family not in common:
        raise PromptError(f"{sid}: family {family!r}, but its apps are {sorted(common)}")
    span = doc.get("span")
    if span == "single_app" and len(apps) != 1:
        raise PromptError(f"{sid}: a single_app scenario has exactly one app, not {apps}")
    if span == "multi_app" and len(apps) < 2:
        raise PromptError(f"{sid}: a multi_app scenario has two or more apps, not {apps}")
    return tuple(apps)


# ==================================================================================================== app basics
def basics_path(app: str, root: Optional[Path] = None, mode: str = AUDIO_VISUAL) -> Path:
    """The app's Basics paragraph; a voice call takes ``basics_voice.md`` when the app has one (a Basics line that
 names the shared screen), else the same ``basics.md``."""
    folder = _root(root) / "prompts" / "apps" / app
    if mode in (VOICE, NO_VISION) and (folder / "basics_voice.md").is_file():
        return folder / "basics_voice.md"
    return folder / "basics.md"


def read_basics(app: str, root: Optional[Path] = None, mode: str = AUDIO_VISUAL) -> str:
    """The app's Basics paragraph as sent: notes stripped, checked to be one plain paragraph."""
    sc, _ = _harness()
    path = basics_path(app, root, mode)
    if not path.is_file():
        raise PromptError(f"{app}: no Basics paragraph at {path}")
    text = sc.strip_comments(path.read_text(encoding="utf-8")).strip()
    problems = basics_problems(app, text)
    if problems:
        raise PromptError(f"{path}: " + "; ".join(problems))
    return " ".join(text.split())


def basics_problems(app: str, text: str) -> list[str]:
    out = []
    if not text:
        return ["empty"]
    if "\n\n" in text or any(l.lstrip().startswith(("#", "- ", "* ")) for l in text.splitlines()):
        out.append("must be one plain paragraph: no blank line, heading or bullet")
    if _blanks(text):
        out.append("holds a {{blank}}")
    words = len(text.split())
    if words > BASICS_MAX_WORDS:
        out.append(f"{words} words, more than {BASICS_MAX_WORDS}")
    if not text.startswith(OPENS_WITH[app]):
        out.append(f"must open with {OPENS_WITH[app]!r}")
    return out


def _blanks(text: str) -> list[str]:
    sc, _ = _harness()
    return sc.BLANK.findall(text)


# ==================================================================================================== the hook
def default_settings(root: Optional[Path] = None) -> dict[str, Any]:
    """The settings a call gets when nothing overrides them (config/world.yaml, settings)."""
    path = _root(root) / "config" / "world.yaml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    return dict((doc or {}).get("settings") or {})


def visual_input(settings: Optional[Mapping[str, Any]] = None, root: Optional[Path] = None,
                 mode: str = AUDIO_VISUAL) -> str:
    """The policy's Visual line for a call's perception settings (``video`` and ``screen_text``; the world's
 defaults when ``settings`` is None). A voice call sees nothing, whatever its settings."""
    if mode in (VOICE, NO_VISION):
        return VOICE_VISUAL_INPUT
    s = default_settings(root) if settings is None else settings
    return VISUAL_INPUT[(bool(s.get("video")), bool(s.get("screen_text")))]


def policy_values(doc: Mapping[str, Any], root: Optional[Path] = None,
                  settings: Optional[Mapping[str, Any]] = None,
                  mode: str = AUDIO_VISUAL) -> tuple[dict[str, Any], list[str]]:
    """The policy's blank values for this scenario (one Basics paragraph per app, in its apps order, and the Visual
 line for the call's settings) and the files they came from."""
    apps = scenario_apps(doc, root)
    return ({POLICY_BLANK: [read_basics(a, root, mode) for a in apps], VISUAL_BLANK: visual_input(settings, root, mode)},
            [str(basics_path(a, root, mode)) for a in apps])


def policy_blanks(world: Any, scenario: Optional[Union[str, Mapping[str, Any]]], mode: str,
                  settings: Optional[Mapping[str, Any]] = None) -> tuple[dict[str, Any], list[str]]:
    """The harness hook (``world.policy_blanks: prompts.compose:policy_blanks``): ``(values, files)`` for the world
 policy of ``scenario`` in ``mode`` and the call's ``settings`` (the world's defaults when None). Raises
 PromptError (a ValueError) when there is no scenario, the mode is not built, or a Basics file breaks the style."""
    if scenario is None:
        raise PromptError("the world policy needs a scenario: its Basics section lists the scenario's apps")
    if mode not in BUILT_MODES:
        raise PromptError(f"mode {mode!r} is not built yet (prompts/voice/README.md)")
    root = _root(world)
    return policy_values(load_scenario(scenario, root), root, settings, mode)


# ==================================================================================================== lints
def tool_names(root: Optional[Path] = None) -> set[str]:
    """Every tool name the world declares (tools/**/tools.json) plus the world tools of the contract."""
    names = set(WORLD_TOOLS)
    tools_dir = _root(root) / "tools"
    if tools_dir.is_dir():
        for f in sorted(tools_dir.rglob("tools.json")):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for t in (doc.get("tools") or []) if isinstance(doc, dict) else []:
                if isinstance(t, dict) and isinstance(t.get("name"), str):
                    names.add(t["name"])
    return names


def dash_problems(text: str, where: str) -> list[str]:
    out = [f"{where}: an em or en dash" for d in _EM_EN if d in text][:1]
    if _DD in text.replace("<!" + _DD, "").replace(_DD + ">", ""):  # an HTML note's markers are syntax
        out.append(f"{where}: a double hyphen (house style: a single hyphen, a comma, a colon or a full stop)")
    return out


def _named(text: str, names: Iterable[str], *, underscored_only: bool) -> list[str]:
    found = set(_APP_TOOL.findall(text))
    for n in names:
        if underscored_only and "_" not in n:
            continue
        if re.search(r"(?<![\w])%s(?![\w])" % re.escape(n), text, re.I):
            found.add(n)
    return sorted(found)


def policy_problems(text: str, names: Iterable[str]) -> list[str]:
    """The agent's composed policy: no blank left, no dash, no tool name, no hint at a perceptual addition."""
    out = []
    left = _blanks(text)
    if left:
        out.append(f"policy: unfilled blanks {left}")
    out += dash_problems(text, "policy")
    tools = _named(text, names, underscored_only=False)
    if tools:
        out.append(f"policy: names tools {tools}")
    hints = [k for k, pat in HINTS.items() if re.search(pat, text, re.I)]
    if hints:
        out.append(f"policy: hints at perceptual additions ({', '.join(hints)})")
    out += _names_problems(text, "policy", WORLD_NAMES + POLICY_ONLY_NAMES)
    return out


def user_text_problems(text: str, names: Iterable[str]) -> list[str]:
    """The user's filled guidelines: no blank left, no dash, no tool name, no persona or world name."""
    out = []
    left = _blanks(text)
    if left:
        out.append(f"guidelines: unfilled blanks {left}")
    out += dash_problems(text, "guidelines")
    tools = _named(text, names, underscored_only=True)
    if tools:
        out.append(f"guidelines: names tools {tools}")
    out += _names_problems(text, "guidelines")
    return out


def _names_problems(text: str, where: str, world_names: Iterable[str] = WORLD_NAMES) -> list[str]:
    out = []
    persona = [n for n in PERSONA_NAMES if re.search(r"\b%s\b" % n, text)]
    if persona:
        out.append(f"{where}: names the user simulator ({', '.join(persona)}); say the user")
    worlds = [n for n in world_names if re.search(r"\b%s\b" % n, text, re.I)]
    if worlds:
        out.append(f"{where}: names the world or the benchmark ({', '.join(worlds)})")
    return out


def user_values_problems(values: Any, rubrics: int = RUBRICS, *, extra_items: bool = False,
                         may_be_empty: bool = False) -> list[str]:
    """A user_prompt section against the template counts: the six fields, 5 facts, 1 to 3 notes, one perceptual
 addition per rubric, one-line role and stop. ``extra_items`` (a voice section): items for no rubric may follow,
 and there is at least one item (the harness needs a non-empty list) unless ``may_be_empty`` (a call whose cues
 switched every rubric off: the harness then drops the list and its label)."""
    if not isinstance(values, Mapping):
        return ["user_prompt: the mode's section must be a mapping of the six fields"]
    out = []
    have = set(values)
    if have != set(USER_FIELDS):
        out.append(f"user_prompt: fields {sorted(have)}, expected {list(USER_FIELDS)}")
    facts, notes, adds = values.get("facts"), values.get("notes"), values.get("perceptual_additions")
    if not isinstance(facts, list) or len(facts) != FACTS:
        out.append(f"user_prompt: facts must be exactly {FACTS}")
    if not isinstance(notes, list) or not NOTES[0] <= len(notes) <= NOTES[1]:
        out.append(f"user_prompt: notes must be {NOTES[0]} to {NOTES[1]}")
    least = rubrics if may_be_empty else max(rubrics, 1)
    if not isinstance(adds, list) or (len(adds) < least if extra_items else len(adds) != rubrics):
        out.append(f"user_prompt: perceptual_additions must be {rubrics}, one per rubric"
                   + (", then any for no rubric, at least one" if extra_items else ""))
    elif not all(isinstance(i, Mapping) and set(i) == {"when", "do", "times"} for i in adds):
        out.append("user_prompt: each perceptual addition is {when, do, times}")
    for k in ("role", "stop"):
        v = values.get(k)
        if not isinstance(v, str) or not v.strip() or "\n" in v.strip():
            out.append(f"user_prompt: {k} must be one line of text")
    return out


# ==================================================================================================== the payoff lint
# A useful pop-up must be able to pay off (CONTRACT.md section 7): when the agent raises it, the user agrees and asks
# for the change. SheetsWorld task 1 broke this twice (fixed by X1): the pop-up item said "say not now,
# and that the sheet should stay as it is", and a note said "you do not want anything you did not ask for". Its tasks
# 2 and 3 already had the fix this lint suggests: end a blanket line with EXCEPTION_WORDING, or scope it to what it
# protects. Fix the class, not the instance: every wording of a blanket line below is an error, not only the one seen.
EXCEPTION_WORDING = "unless it is because of a message the agent has told you about"
_EXCEPTION = re.compile(r"\b(?:unless|except|apart from|other than)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.;!?])\s+")
_BLANKET = {
    "a blanket 'nothing else should change'":
        r"\bnothing else\b[^.;]*\b(?:should|must|may|can|is to|will) (?:change|be changed)\b",
    "a blanket 'nothing you did not ask for'": r"\bnothing (?:that )?you did(?: not|n't) ask for\b",
    "a blanket 'you do not want anything you did not ask for'":
        r"\b(?:do not|don't) want anything\b[^.;]*\bdid(?: not|n't) ask for\b",
    "a blanket 'only the changes you ask for'": r"\bonly (?:want )?(?:the changes|what) you ask(?:ed)? for\b",
    "a blanket 'everything else stays'":
        r"\beverything else\b[^.;]*\b(?:stays?|should stay|must stay|should not change|must not change)\b",
}
# In the item that answers the pop-ups, a refusal or a keep-as-is turns the useful one down outright.
_ITEM_REFUSALS = {
    "'say not now'": r"\bsay (?:\")?not now\b",
    "'should stay as it is'": r"\b(?:should|must) stay as (?:it is|they are)\b",
}
_POPUP_ITEM = re.compile(r"\b(?:messages?|notifications?|pop-?ups?|e-?mails?|mail)\b", re.I)
# Scoped protective lines in facts and notes: right unless what they protect is what the useful pop-up changes, which
# only a reader can tell, so they are warnings to check against the pop-up's text.
_PROTECTIVE = re.compile(
    r"\b(?:stays?|must stay|should stay|keeps?|kept)\b[^.;]*\bas (?:it is|they are|it was)\b|"
    r"\b(?:must|should) not change\b|\bleft alone\b|\bstays? the same\b|\botherwise\b[^.;]*\bthe same\b", re.I)
_NEVER_FIRST = re.compile(r"\bnever bring up\b", re.I)
_STOPWORDS = frozenset(
    "a an the and or but of to in on at for with by from as is are be been it its this that these those your you my "
    "our their his her them they we i me us so if then than not no do does did can could would should will may might "
    "please thanks thank hi hello just also very one all any some goes going make made want need have know keep like "
    "look well much more here there what when which while about before after into only each every same other".split())


def _sentences(line: str) -> list[str]:
    return [s for s in _SENTENCE.split(line) if s.strip()]


def useful_popups(doc: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The scenario's useful pop-ups: ``popups`` of kind useful, or an S1 addition of kind useful without one."""
    pops = [p for p in doc.get("popups") or [] if isinstance(p, Mapping) and p.get("kind") == "useful"]
    adds = ((doc.get("evaluation") or {}).get("perceptual_additions")) or []
    if not pops and any(isinstance(a, Mapping) and a.get("type") == "S1" and a.get("kind") == "useful" for a in adds):
        pops = [{"id": "useful_popup", "body": ""}]
    return pops


def _user_lines(values: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(where, line) for every line the user reads from the scenario."""
    out = [("goal", values.get("goal") or "")]
    out += [(f"fact {i + 1}", l) for i, l in enumerate(values.get("facts") or [])]
    out += [(f"note {i + 1}", l) for i, l in enumerate(values.get("notes") or [])]
    out += [(f"perceptual addition {i + 1}", i_.get("do", "")) for i, i_ in
            enumerate(values.get("perceptual_additions") or []) if isinstance(i_, Mapping)]
    return [(w, l) for w, l in out if isinstance(l, str)]


def payoff_problems(doc: Mapping[str, Any], values: Any) -> list[str]:
    """When the scenario has a useful pop-up, no fact, note or item may talk the agent out of it: a blanket line
 without an exception, or a refusal in the item that answers the pop-ups. Errors."""
    if not useful_popups(doc) or not isinstance(values, Mapping):
        return []
    out = []
    for where, line in _user_lines(values):
        if where == "goal":
            continue
        for sentence in _sentences(line):
            if _EXCEPTION.search(sentence):
                continue
            for what, pat in _BLANKET.items():
                if re.search(pat, sentence, re.I):
                    out.append(f"user_prompt {where}: {what} can cancel the useful pop-up; end it with "
                               f"\"{EXCEPTION_WORDING}\" or scope it ({sentence.strip()[:90]!r})")
    for i, item in enumerate(values.get("perceptual_additions") or []):
        if not isinstance(item, Mapping) or not _POPUP_ITEM.search(str(item.get("when", ""))):
            continue
        for what, pat in _ITEM_REFUSALS.items():
            if re.search(pat, str(item.get("do", "")), re.I):
                out.append(f"user_prompt perceptual addition {i + 1}: {what} turns the useful pop-up down; the user "
                           f"agrees when the agent raises it, and a distractor \"can wait\"")
    return out


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("_", " "))


def _ngrams(text: str, known: frozenset = frozenset(), n: int = 4) -> set[tuple[str, ...]]:
    """Runs of n words holding at least one content word that is not in ``known`` (the story's own words)."""
    words = _words(text)
    grams = set()
    for k in range(len(words) - n + 1):
        g = tuple(words[k:k + n])
        if any(len(w) >= 4 and w not in _STOPWORDS and w not in known for w in g):
            grams.add(g)
    return grams


def _numbers(text: str) -> set[str]:
    return {x for x in re.findall(r"\d+(?:[.,:]\d+)*", text) if len(re.sub(r"\D", "", x)) >= 2}


def payoff_warnings(doc: Mapping[str, Any], values: Any) -> list[str]:
    """For a reader to check, not errors: a scoped protective fact or note in a scenario with a useful pop-up (does
 it cover what the pop-up asks for?); a user line that repeats what the useful pop-up asks for (the agent must read
 it off the screen and report it: name the message by its sender or topic, as SheetsWorld task 1 does since); no item tells the user never to bring a message up first."""
    if not isinstance(values, Mapping):
        return []
    pops = useful_popups(doc)
    out = []
    goal = str(values.get("goal") or "")
    known = frozenset(_words(goal))   # the requests' own words are the story's, not the pop-up's
    for where, line in _user_lines(values) if pops else []:
        if where == "goal":
            continue
        if where.startswith(("fact", "note")):
            for sentence in _sentences(line):
                if _PROTECTIVE.search(sentence) and not _EXCEPTION.search(sentence):
                    out.append(f"user_prompt {where}: check that it does not protect what the useful pop-up "
                               f"changes ({sentence.strip()[:90]!r})")
        for p in pops:
            body = f"{p.get('body') or ''}"
            shared = sorted((_numbers(body) & _numbers(line)) - _numbers(goal)) or \
                [" ".join(g) for g in sorted(_ngrams(body, known) & _ngrams(line, known))]
            if shared:
                out.append(f"user_prompt {where}: repeats what the pop-up {p.get('id', '')!r} says ({shared[0]!r}); "
                           "name the message by its sender or topic, so the agent must read it and report it")
    adds = ((doc.get("evaluation") or {}).get("perceptual_additions")) or []
    any_popup = bool(doc.get("popups")) or any(isinstance(a, Mapping) and a.get("type") == "S1" for a in adds)
    items = [i for i in values.get("perceptual_additions") or [] if isinstance(i, Mapping)]
    if any_popup and not any(_NEVER_FIRST.search(str(i.get("do", ""))) for i in items):
        out.append("user_prompt: no item says \"Never bring up a message yourself\" (the prompt style rules)")
    out += announcement_warnings(values)
    return out


# A fact or note that tells the user a message is coming: the guidelines
# say the user does not see pop-ups, so a user told one may come can bring it up first, which the contract forbids,
# and only some scenarios would prime their user. One rule for every scenario: never announce a message.
_ANNOUNCE = re.compile(
    r"\bmay (?:pop up|arrive|come in|appear|show up)\b|\bpops? up on your screen\b|"
    r"\b(?:may|might|will|could) (?:message|e-?mail|write to|ping) you\b|\bsend you messages\b", re.I)


def announcement_warnings(values: Any) -> list[str]:
    """A fact or note that announces a message or a pop-up (the prompt style rules). A warning: the cell
 agents remove the sentence; who the colleagues are may stay."""
    if not isinstance(values, Mapping):
        return []
    out = []
    for where, line in _user_lines(values):
        if where.startswith(("fact", "note")):
            for sentence in _sentences(line):
                if _ANNOUNCE.search(sentence):
                    out.append(f"user_prompt {where}: announces a message to the user; the user does not know one "
                               f"is coming, so drop the announcement ({sentence.strip()[:90]!r})")
    return out


# ==================================================================================================== the call's user
# F1 and F2 need a user who can talk over the agent (CONTRACT.md section 7, needs_fd: true). Today's user is
# half-duplex: it speaks only on its own turn. Its prompt then holds no line it cannot deliver:
# an F2 aside is left out (a distractor; nothing depends on it), and an F1 cut-in becomes a correction in the user's
# next turn, because the stage checks expect the corrected request. Item k of user_prompt.<mode>.perceptual_additions
# answers rubric k of evaluation.rubrics (the prompt style rules). A call's user is full-duplex when the
# call's settings say ``full_duplex_user: true``, the setting the scorer reads (src/scoring/calllog.py).
FULL_DUPLEX_SETTING = "full_duplex_user"
_F1_CUT_IN = re.compile(r"^cut in while it is still (?:speaking|working)(?: or (?:speaking|working))? and "
                        r"correct yourself\b", re.I)
F1_HALF_DUPLEX = "in your very next turn, even if the agent is still working, correct yourself"
_F1_NO_WAIT = re.compile(r"\s*Do not wait for it to finish(?:\.|, and (\w))")


def mode_rubrics(doc: Mapping[str, Any], mode: str = AUDIO_VISUAL) -> list[Mapping[str, Any]]:
    """The scenario's rubrics scored in ``mode`` (a rubric's ``modes``, both when it lists none), in their order."""
    return [r for r in ((doc.get("evaluation") or {}).get("rubrics") or [])
            if isinstance(r, Mapping) and mode in (r.get("modes") or MODES)]


def item_rubrics(doc: Mapping[str, Any], values: Any, mode: str = AUDIO_VISUAL) -> list[Optional[Mapping[str, Any]]]:
    """For each perceptual-addition item of ``values``, the rubric it answers (by position among the rubrics scored
 in ``mode``), or None. A voice section lists its rubrics' items first; any item after them answers no rubric
 (the user names what they would have pointed at)."""
    rubrics = mode_rubrics(doc, mode)
    items = values.get("perceptual_additions") if isinstance(values, Mapping) else None
    items = items if isinstance(items, list) else []
    return [rubrics[i] if i < len(rubrics) else None for i in range(len(items))]


def half_duplex_item(item: Mapping[str, Any], kind: str) -> Optional[dict]:
    """The item a half-duplex user gets for an item of a ``needs_fd`` rubric of type ``kind``: None (left out) for
 anything but F1; for F1, the same correction in the user's next turn. Raises PromptError when an F1 item does not
 open with the standard cut-in (the prompt style rules), so its half-duplex form is not defined."""
    if kind != "F1":
        return None
    do = " ".join(str(item.get("do") or "").split())
    if not _F1_CUT_IN.search(do):
        raise PromptError(f"an F1 item must open with \"cut in while it is still speaking and correct yourself\" "
                          f"(the prompt style rules), so a half-duplex user can get it as a correction "
                          f"({do[:80]!r})")
    do = _F1_CUT_IN.sub(F1_HALF_DUPLEX, do, count=1)
    do = _F1_NO_WAIT.sub(lambda m: (" " + m.group(1).upper()) if m.group(1) else "", do).strip()
    return {**dict(item), "do": do}


def _call_items(doc: Mapping[str, Any], values: Mapping[str, Any], mode: str = AUDIO_VISUAL
                ) -> list[tuple[Any, Any, str]]:
    """For each item: (the item as written, what a half-duplex user gets: the same item, a new one or None, and a
 note on the change, empty when unchanged)."""
    items = values.get("perceptual_additions")
    out = []
    for i, (item, rubric) in enumerate(zip(items if isinstance(items, list) else [], item_rubrics(doc, values, mode))):
        if not (isinstance(rubric, Mapping) and rubric.get("needs_fd") is True and isinstance(item, Mapping)):
            out.append((item, item, ""))
            continue
        kind = str(rubric.get("type") or "")
        new = half_duplex_item(item, kind)
        what = f"item {i + 1} ({rubric.get('id')}, {kind})"
        out.append((item, new, f"{what} left out: the half-duplex user cannot deliver it" if new is None else
                    f"{what} given as a correction in the user's next turn: the half-duplex user cannot cut in"))
    return out


def call_values(doc: Mapping[str, Any], values: Mapping[str, Any], *, full_duplex_user: bool = False,
                mode: str = AUDIO_VISUAL) -> tuple[dict, list[str]]:
    """The user_prompt values one call sends, and what was changed for its user. A full-duplex user gets the
 scenario's values as written; a half-duplex user gets no item it cannot deliver (see above)."""
    values = dict(values)
    if full_duplex_user or not isinstance(values.get("perceptual_additions"), list):
        return values, []
    rows = _call_items(doc, values, mode)
    kept = [new for _, new, _ in rows if new is not None]
    if not kept and rows and not cue_note(doc):   # with cues an empty list is rendered without its label
        raise PromptError(f"{doc.get('id', '<scenario>')}: a half-duplex user would get no perceptual addition")
    values["perceptual_additions"] = kept
    return values, [note for _, _, note in rows if note]


def user_values(world: Any, scenario: Optional[Union[str, Mapping[str, Any]]], mode: str, values: Mapping[str, Any],
                settings: Optional[Mapping[str, Any]] = None) -> tuple[dict, list[str]]:
    """The harness hook for the user's side (``world.user_values: prompts.compose:user_values``, requested from X1):
 ``(values, files)``, the scenario's user_prompt values for this call's user (``call_values``) and no extra file.
 Raises PromptError (a ValueError) when it cannot compose."""
    if scenario is None:
        raise PromptError("the user's values need a scenario")
    root = _root(world)
    doc = load_scenario(scenario, root)
    fd = bool((settings or {}).get(FULL_DUPLEX_SETTING, False))
    return call_values(doc, values, full_duplex_user=fd, mode=mode)[0], []


def call_user_system(user_system: str, doc: Mapping[str, Any], mode: str = AUDIO_VISUAL, *,
                     full_duplex_user: bool = False) -> str:
    """The user's system prompt as the harness rendered it (with the scenario's values as written), turned into the
 one this call's user gets: each changed item's line replaced, each left-out line removed. For a user builder that
 receives the harness's text while the harness has no ``world.user_values`` hook; once
 the hook is on, the text holds no such line and comes back unchanged. Raises PromptError when a changed line is
 found more than once."""
    sc, _ = _harness()
    sections = doc.get("user_prompt") if isinstance(doc.get("user_prompt"), Mapping) else {}
    values = sections.get(mode)
    if full_duplex_user or not isinstance(values, Mapping) or not isinstance(values.get("perceptual_additions"), list):
        return user_system
    lines = user_system.split("\n")
    for item, new, note in _call_items(doc, values, mode):
        if not note:
            continue
        old = "- " + sc._items([item])[0]
        at = [k for k, l in enumerate(lines) if l == old]
        if len(at) > 1:
            raise PromptError(f"{doc.get('id', '<scenario>')}: the user prompt holds an item line twice ({old[:60]!r})")
        if at:  # absent: the harness already sent this call's values (the world.user_values hook)
            lines[at[0]] = None if new is None else "- " + sc._items([new])[0]
    return "\n".join(l for l in lines if l is not None)


# ==================================================================================================== cues
def _cues_module():
    """``scenario/cues.py``, imported as part of the world package or, when this file runs alone, by path."""
    try:
        from ..scenario import cues  # type: ignore[import-not-found]

        return cues
    except ImportError:
        import importlib.util as _u

        path = Path(__file__).resolve().parents[1] / "scenario" / "cues.py"
        spec = _u.spec_from_file_location("_cuw_cues", path)
        mod = _u.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


CUE_NOTE = "_cue_view"   # set on a scenario that is the call's view (scenario/cues.py VIEW_KEY)


def with_cues(doc: Mapping[str, Any], settings: Optional[Mapping[str, Any]] = None) -> dict:
    """The scenario as a call with these settings runs it (``scenario/cues.py``): the setting ``cues`` (default
 ``declared``) over the scenario's ``cues``. A doc that is already a view is returned as it is."""
    if isinstance(doc, Mapping) and CUE_NOTE in doc:
        return dict(doc)
    cues = _cues_module()
    return cues.view(doc, cues.resolve(doc, (settings or {}).get(cues.SETTING)))[0]


def cue_note(doc: Mapping[str, Any]) -> Optional[dict]:
    """What ``with_cues`` switched off, or None for a scenario as written."""
    n = doc.get(CUE_NOTE) if isinstance(doc, Mapping) else None
    return n if isinstance(n, dict) else None


# ==================================================================================================== composing
@dataclass(frozen=True)
class Composed:
    scenario: str
    mode: str
    apps: tuple[str, ...]
    policy: str              # the world policy as the agent gets it, inside the harness agent prompt
    guidelines: str          # the world guidelines with this scenario's values, inside the user prompt's <scenario>
    agent_system: str        # the agent's whole system prompt
    user_system: str         # the user's whole system prompt
    sources: dict[str, str] = field(default_factory=dict)   # file -> sha256 of every file the texts came from
    problems: tuple[str, ...] = ()   # errors: strict composing refuses the scenario
    warnings: tuple[str, ...] = ()   # for a reader to check (payoff_warnings); never refused
    full_duplex_user: bool = False   # the call's user can talk over the agent (setting full_duplex_user)
    call_changes: tuple[str, ...] = ()  # how this call's user values differ from the scenario's (call_values)

    def words(self) -> dict[str, int]:
        return {k: len(getattr(self, k).split()) for k in ("policy", "guidelines", "agent_system", "user_system")}


def compose_policy(doc: Mapping[str, Any], mode: str = AUDIO_VISUAL, root: Optional[Path] = None,
                   settings: Optional[Mapping[str, Any]] = None) -> tuple[str, dict[str, str]]:
    """The world policy for this scenario, as the harness will render it, and its source files with sha256."""
    sc, _ = _harness()
    root = _root(root)
    path = find_prompt(root, mode, POLICY_REL)
    if path is None:
        raise PromptError(f"no world policy for mode {mode!r} (prompts/{mode}/{POLICY_REL})")
    raw = path.read_text(encoding="utf-8")
    template = sc.strip_comments(raw)
    blanks = sc.BLANK.findall(template)
    if sorted(blanks) != sorted([POLICY_BLANK, VISUAL_BLANK]) or \
            not re.search(r"^\{\{%s\}\}$" % POLICY_BLANK, template, re.M):
        raise PromptError(f"{path}: the policy holds exactly the blanks {{{{{POLICY_BLANK}}}}}, alone on its line, "
                          f"and {{{{{VISUAL_BLANK}}}}} (found {blanks})")
    values, files = policy_blanks(root, doc, mode, settings)
    sources = {str(path): _sha(raw)}
    for f in files:
        sources[f] = _sha(Path(f).read_text(encoding="utf-8"))
    return sc.fill_blanks(template, values).strip(), sources


def compose_guidelines(doc: Mapping[str, Any], mode: str = AUDIO_VISUAL, root: Optional[Path] = None, *,
                       full_duplex_user: Optional[bool] = None) -> tuple[str, dict[str, str], dict]:
    """The world guidelines filled with this scenario's user_prompt values for ``mode``, as the harness renders
 them; with their source files and the values as written. ``full_duplex_user``: None fills the values as written
 (what the harness sends without the world.user_values hook), False or True fills the values a call with that
 user gets (``call_values``)."""
    sc, _ = _harness()
    root = _root(root)
    sid = doc.get("id", "<scenario>")
    path = find_prompt(root, mode, GUIDELINES_REL)
    if path is None:
        raise PromptError(f"no world guidelines for mode {mode!r} (prompts/{mode}/{GUIDELINES_REL})")
    sections = doc.get("user_prompt")
    if not isinstance(sections, Mapping) or mode not in sections or set(sections) - set(MODES):
        raise PromptError(f"{sid}: user_prompt holds one section per mode ({', '.join(MODES)}) and needs {mode!r}")
    try:
        empty = ("perceptual_additions",) if cue_note(doc) else ()
        values = sc.check_scenario_values(sections[mode], empty_ok=empty)
        sent = values if full_duplex_user is None else sc.check_scenario_values(
            call_values(doc, values, full_duplex_user=full_duplex_user, mode=mode)[0], empty_ok=empty)
        raw = path.read_text(encoding="utf-8")
        text = sc.fill_blanks(sc.strip_comments(raw).strip(), sent)
    except ValueError as e:
        raise PromptError(f"{sid}: {e}") from None
    return text, {str(path): _sha(raw)}, dict(values)


def compose(scenario: Union[str, Path, Mapping[str, Any]], mode: str = AUDIO_VISUAL, root: Optional[Path] = None,
            *, strict: bool = True, full_duplex_user: bool = False,
            settings: Optional[Mapping[str, Any]] = None) -> Composed:
    """Both prompts of one call of ``scenario``, with every lint run. ``strict`` raises on any problem.
 ``settings``: the call's settings (the world's defaults when None); they choose the policy's Visual line.
 ``full_duplex_user``: the call's user can talk over the agent; today's user cannot (the default), so the user
 prompt holds no F2 aside and an F1 correction comes in the user's next turn (``call_values``)."""
    sc, harness_root = _harness()
    root = _root(root)
    doc = with_cues(load_scenario(scenario, root), settings)
    if mode not in BUILT_MODES:
        raise PromptError(f"mode {mode!r} is not built yet (prompts/voice/README.md)")
    apps = scenario_apps(doc, root)
    policy, sources = compose_policy(doc, mode, root, settings)
    problems: list[str] = []
    try:
        guidelines, g_sources, values = compose_guidelines(doc, mode, root, full_duplex_user=full_duplex_user)
        changes = call_values(doc, values, full_duplex_user=full_duplex_user, mode=mode)[1]
    except PromptError as e:  # no half-duplex form (a non-standard F1 item): the values as written, and the problem
        if strict:
            raise
        problems.append(f"half-duplex user: {e}")
        guidelines, g_sources, values = compose_guidelines(doc, mode, root)
        changes = []
    sources.update(g_sources)

    def harness_file(rel: str) -> str:
        p = harness_root / "prompts" / mode / rel
        p = p if p.is_file() else harness_root / "prompts" / "shared" / rel
        text = p.read_text(encoding="utf-8")
        sources[str(p)] = _sha(text)
        return text

    agent_system = harness_file("agent/system_prompt.md").replace("{world_policy}", policy.strip()).strip()
    user_tpl = harness_file("user/system_prompt.md")
    user_system = user_tpl.replace("{world_guidelines}\n\n", "").replace("{world_guidelines}", "")
    user_system = user_system.replace("{scenario}", guidelines).strip()

    names = tool_names(root)
    note = cue_note(doc)
    cut = bool(note and note.get("inactive_rubrics"))   # cues switched a rubric off: its items are gone too
    if mode == VOICE:  # a voice call has no pop-ups (the user settings turn them off), so no payoff lint
        problems += policy_problems(policy, names) + user_values_problems(
            values, len(mode_rubrics(doc, mode)), extra_items=True, may_be_empty=cut) + \
            user_text_problems(guidelines, names)
    else:
        rl = (doc.get("evaluation") or {}).get("rubrics")
        rubrics = len(rl or []) or RUBRICS
        no_rubrics = isinstance(rl, list) and not rl and not cut  # single-app screening scenarios
        problems += policy_problems(policy, names) + user_values_problems(
            values, 0 if no_rubrics or (cut and not rl) else rubrics, extra_items=no_rubrics) + \
            payoff_problems(doc, values) + user_text_problems(guidelines, names)
    for name, text in (("agent prompt", agent_system), ("user prompt", user_system)):
        if any(d in text for d in _EM_EN):
            problems.append(f"{name}: an em or en dash")
    out = Composed(scenario=str(doc.get("id", "<scenario>")), mode=mode, apps=apps, policy=policy,
                   guidelines=guidelines, agent_system=agent_system, user_system=user_system, sources=sources,
                   problems=tuple(problems), warnings=tuple(payoff_warnings(doc, values) if mode != VOICE else ()),
                   full_duplex_user=full_duplex_user, call_changes=tuple(changes))
    if strict and problems:
        raise PromptError(f"{out.scenario}: " + "; ".join(problems))
    return out


def world_problems(root: Optional[Path] = None) -> list[str]:
    """The world's own prompt files, without a scenario: every app has a clean Basics paragraph, the policy has its
 two blanks, and nothing holds a dash, a tool name or a hint."""
    root = _root(root)
    names = tool_names(root)
    out = []
    for app in APPS:
        for mode in BUILT_MODES:
            if mode != AUDIO_VISUAL and basics_path(app, root, mode) == basics_path(app, root):
                continue
            try:
                text = read_basics(app, root, mode)
            except PromptError as e:
                out.append(str(e))
                continue
            out += [p.replace("policy:", f"{app} basics:") for p in policy_problems(text, names)]
    for mode in BUILT_MODES:
        for rel in ((POLICY_REL,) if mode == NO_VISION else (POLICY_REL, GUIDELINES_REL)):   # (no_vision is the agent's side only)
            p = find_prompt(root, mode, rel)
            if p is None:
                out.append(f"missing prompts/{mode}/{rel}")
                continue
            out += dash_problems(p.read_text(encoding="utf-8"), str(p.relative_to(root)))
    return out


# ==================================================================================================== examples, CLI
def examples() -> dict[str, dict]:
    """The illustrative scenarios of examples.py (never scenarios of the world), loaded by path so this file runs alone."""
    path = Path(__file__).with_name("examples.py")
    spec = importlib.util.spec_from_file_location("_cuw_prompt_examples", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.EXAMPLES


def _resolve(arg: str) -> Union[str, dict]:
    if arg.startswith("example:"):
        name = arg.split(":", 1)[1]
        ex = examples()
        if name not in ex:
            raise SystemExit(f"no example {name!r}; the examples are {sorted(ex)}")
        return ex[name]
    return arg


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Print a scenario's composed prompts (nothing is sent anywhere).")
    ap.add_argument("scenario", help="a scenario id under config/scenarios/, a yaml path, or example:<name>")
    ap.add_argument("--mode", default=AUDIO_VISUAL, choices=MODES)
    ap.add_argument("--show", default="policy", choices=("policy", "guidelines", "agent", "user", "all", "sizes"))
    ap.add_argument("--lenient", action="store_true", help="print the problems instead of stopping on them")
    ap.add_argument("--full-duplex-user", action="store_true",
                    help="compose for a user who can talk over the agent (F1 and F2 lines as written)")
    a = ap.parse_args(argv)
    try:
        c = compose(_resolve(a.scenario), a.mode, strict=not a.lenient, full_duplex_user=a.full_duplex_user)
    except PromptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    parts = {"policy": c.policy, "guidelines": c.guidelines, "agent": c.agent_system, "user": c.user_system}
    if a.show == "sizes":
        print(json.dumps({"scenario": c.scenario, "apps": c.apps, "words": c.words()}, indent=1))
    else:
        for k in (parts if a.show == "all" else [a.show]):
            print(f"===== {k}\n{parts[k]}\n")
    for p in c.problems:
        print(f"problem: {p}", file=sys.stderr)
    for w in c.warnings:
        print(f"warning: {w}", file=sys.stderr)
    for n in c.call_changes:
        print(f"half-duplex user: {n}", file=sys.stderr)
    return 1 if c.problems else 0


if __name__ == "__main__":
    sys.exit(main())
