# assemble a call's prompts from the harness's generic prompts and the world's own
"""Prompts come in three layers. Each layer looks in the call's mode folder first (``audio_visual`` or ``voice``),
then in ``shared``::

 harness/prompts/<mode>/agent/system_prompt.md generic agent prompt with a {world_policy} slot
 harness/prompts/<mode>/user/system_prompt.md generic user prompt with {world_guidelines} and {scenario}
 harness/prompts/<mode>/user/reminder.md, interruption.md, backchannel_continuer.md, backchannel_acknowledgement.md
 <world>/prompts/<mode>/world/agent/world_policy.md the world's policy (every scenario; no {{blanks}},
 unless world.yaml names a world.policy_blanks hook)
 <world>/prompts/<mode>/world/user/world_guidelines.md the world's user guidelines (optional)
 <world>/config/scenarios/<scenario>.yaml user_prompt.<mode> (audio_visual, voice): one value per {{blank}} of
 the world guidelines; the rest of that file (data, stages, rubrics)
 is never sent
 <world>/prompts/<mode>/scenarios/<scenario>/scenario.md or the task in Tau Voice's scenario fields (earlier form)
 <world>/prompts/<mode>/scenarios/<scenario>/world_guidelines.md optional: replaces the world's for this scenario

A world whose policy has parts that depend on the scenario (ComputerUseWorld: one Basics paragraph per app on the
screen) names a hook in world.yaml, ``world.policy_blanks: '<module>:<function>'`` (a function of the world package,
as ``world.entry``): ``fn(world, scenario, mode) -> (values, files)`` gives the values of the policy's {{blanks}},
filled with ``fill_blanks``, and the files they came from, whose sha256 go into the call's sources; it raises
ValueError when it cannot compose. A hook with a ``settings`` parameter also gets the call's settings, as a keyword
(ComputerUseWorld: the Visual line names only the perception the call has). A world without the key keeps the rule that its policy has no blanks.

With user_prompt values the world guidelines, their blanks filled, go inside the user prompt's <scenario> block and
its {world_guidelines} slot stays empty; with a scenario.md the guidelines go in {world_guidelines} and the rendered
scenario in <scenario>. ``<!--... -->`` notes in the world's files are never sent. The templates are in
tests/test_worlds/example_world.

Any other file in the world's or the scenario's folders (a persona, a scripted plot, turn texts) is passed through
by name for the world's own code.
"""

from __future__ import annotations

import hashlib
import inspect
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

from tau2.worlds.scenario import BLANK, check_scenario_values, fill_blanks, render_scenario, strip_comments
from tau2.worlds.settings import AUDIO_VISUAL as AUDIO_VISUAL_MODE, VOICE as VOICE_MODE, mode as settings_mode
from tau2.worlds.world import HARNESS_ROOT, World, WorldError

HARNESS_PROMPTS = HARNESS_ROOT / "prompts"
_BANNED = ("—", "–")  # em and en dash: text-to-speech reads a dash as a pause (house rule)
# a double hyphen standing alone as a word, punctuation the house rule also bans; a CLI flag such as "--all" stays allowed
_BANNED_RE = re.compile(r"(?<!\S)--(?!\S)")


@dataclass(frozen=True)
class Prompts:
    mode: str
    agent_system: Optional[str]
    user_system: Optional[str]
    reminder: str
    interruption: str
    backchannel_continuer: str
    backchannel_acknowledgement: str
    world_files: dict[str, str] = field(default_factory=dict)
    scenario_files: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)        # files whose text is in the prompts above
    extra_sources: dict[str, str] = field(default_factory=dict)  # world_files and scenario_files (the world decides)
    scenario_values: Optional[dict] = None    # the user_prompt values sent (this mode's), when the scenario has them
    guidelines_template: Optional[str] = None  # the world guidelines those values filled (notes stripped)

    def manifest(self) -> dict:
        """What the run record keeps: the mode, every source file with its sha256, and the assembled prompts' sha256."""
        sha = lambda t: hashlib.sha256(t.encode("utf-8")).hexdigest() if t is not None else None  # noqa: E731
        return {"mode": self.mode, "agent_mode": agent_prompt_mode() or self.mode, "files": dict(self.sources), "agent_system_sha256": sha(self.agent_system),
                "user_system_sha256": sha(self.user_system)}


def world_function(world: World, spec: str):
    """A function of the world package named ``'module:function'`` (as ``world.entry``), for hooks such as
 ``world.policy_blanks``."""
    import importlib

    from tau2.worlds.world import activate

    activate(world)
    mod_name, _, fn_name = str(spec).partition(":")
    module = importlib.import_module(f"{world.name}.{mod_name}" if mod_name else world.name)
    fn = getattr(module, fn_name, None)
    if not callable(fn):
        raise WorldError(f"{world.name}: {spec!r} is not a function of the world package")
    return fn


def _find(base: Path, mode: str, rel: str) -> Optional[Path]:
    for folder in (mode, "shared"):
        p = base / folder / rel
        if p.is_file():
            return p
    return None


def _folder_files(base: Path, mode: str, rel: str, skip: set) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for folder in ("shared", mode):  # the mode's file wins over the shared one of the same name
        d = base / folder / rel
        if d.is_dir():
            for f in sorted(d.rglob("*")):
                if f.is_file() and f.name not in skip and "__pycache__" not in f.parts:
                    out[str(f.relative_to(d))] = f
    return out


# the agent's side of the prompts may come from another mode folder
# than the user's. DWO_AGENT_PROMPT_MODE=no_vision makes the agent's harness template and world policy (and the policy's
# blanks hook) look in no_vision/ first, then the call's mode, then shared/; the user's side keeps the call's mode
# (audio_visual), so the user is exactly the paper runs' user. Unset: no change.
AGENT_PROMPT_MODE_ENV = "DWO_AGENT_PROMPT_MODE"
NO_VISION_MODE = "no_vision"


def agent_prompt_mode() -> Optional[str]:
    import os
    v = (os.environ.get(AGENT_PROMPT_MODE_ENV) or "").strip()
    if v and v != NO_VISION_MODE:
        raise WorldError(f"{AGENT_PROMPT_MODE_ENV}={v!r}: the only agent prompt mode is {NO_VISION_MODE!r}")
    return v or None


def _find_agent(base: Path, mode: str, rel: str, agent_mode: Optional[str]) -> Optional[Path]:
    if agent_mode:
        p = base / agent_mode / rel
        if p.is_file():
            return p
    return _find(base, mode, rel)


def build_prompts(world: World, scenario: Optional[str], settings: Mapping[str, Any],
                  scenario_doc: Optional[Mapping[str, Any]] = None) -> Prompts:
    """The prompts of one call. ``scenario`` may be None for a call that needs only the agent's side. ``scenario_doc``: the scenario as this call runs it (the world's ``desktop.hooks.scenario_view``,
 for example with some perceptual additions switched off); None reads the file as written. Its user_prompt
 values are the ones sent, and a list of perceptual additions may then be empty."""
    m = settings_mode(settings)
    am = agent_prompt_mode()
    sources: dict[str, str] = {}
    extra: dict[str, str] = {}

    def read(p: Optional[Path], what: str, required: bool = True, into: Optional[dict] = None) -> Optional[str]:
        if p is None:
            if required:
                raise WorldError(f"{world.name}: no {what} for mode {m!r} (looked in {m}/ and shared/)")
            return None
        text = p.read_text(encoding="utf-8")
        (sources if into is None else into)[str(p)] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return text

    agent_tpl = read(_find_agent(HARNESS_PROMPTS, m, "agent/system_prompt.md", am), "harness agent prompt")
    user_tpl = read(_find(HARNESS_PROMPTS, m, "user/system_prompt.md"), "harness user prompt")
    shared_user = {k: read(_find(HARNESS_PROMPTS, m, f"user/{k}.md"), f"harness user/{k}.md")
                   for k in ("reminder", "interruption", "backchannel_continuer", "backchannel_acknowledgement")}

    wp = world.path("prompts")
    policy = read(_find_agent(wp, m, "world/agent/world_policy.md", am), "world policy", required=False)
    guidelines_file = (_find(wp, m, f"scenarios/{scenario}/world_guidelines.md") if scenario is not None else None) \
        or _find(wp, m, "world/user/world_guidelines.md")
    guidelines = read(guidelines_file, "world guidelines", required=False)
    guidelines = strip_comments(guidelines) if guidelines is not None else None
    if policy is not None:
        policy = strip_comments(policy)
        hook = (world.config.get("world") or {}).get("policy_blanks")
        if hook:  # the world composes per-scenario parts of its policy (ComputerUseWorld: the scenario's app Basics)
            try:
                fn = world_function(world, hook)
                kw = {"settings": dict(settings)} if "settings" in inspect.signature(fn).parameters else {}
                values, files = fn(world, scenario, am or m, **kw)
                policy = fill_blanks(policy, values)
            except ValueError as e:
                raise WorldError(f"{world.name}: world policy: {e}") from None
            for f in files:
                read(Path(f), f"policy part {f}")  # keeps each part's sha256 in the call's sources
            for k, v in sorted(values.items()):  # and the text each blank was filled with, as sent
                sources[f"policy_blanks:{k}"] = hashlib.sha256(str(v).encode("utf-8")).hexdigest()
        elif BLANK.search(policy):
            raise WorldError(f"{world.name}: the world policy holds {{{{blanks}}}}; only the world guidelines have them")
    agent_system = agent_tpl.replace("{world_policy}", policy.strip()).strip() if policy is not None else None

    scenario_text, scenario_values, persona = None, None, None
    scen_files: dict[str, str] = {}
    if scenario is not None:
        from tau2.desktop.call import scenario_file
        cfg_file = scenario_file(world, scenario)
        doc = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) if cfg_file.is_file() else None
        if scenario_doc is not None:
            doc = dict(scenario_doc)
        doc = doc if isinstance(doc, dict) else {}
        has_folder = any((wp / f / "scenarios" / scenario).is_dir() for f in (m, "shared"))
        if "user_prompt" not in doc and not has_folder:
            raise WorldError(f"{world.name}: no scenario {scenario!r} for mode {m!r}")
        md_file = _find(wp, m, f"scenarios/{scenario}/scenario.md")
        if _find(wp, m, f"scenarios/{scenario}/scenario.yaml") is not None:
            raise WorldError(f"{world.name}: scenario {scenario!r}: the user's fields go in config/scenarios/"
                             f"{scenario}.yaml under user_prompt, not in a prompts/.../scenario.yaml")
        if "user_prompt" in doc:
            if md_file is not None:
                raise WorldError(f"{world.name}: scenario {scenario!r} has both user_prompt values and a scenario.md")
            read(cfg_file, "scenario config")
            sections = doc["user_prompt"] if isinstance(doc["user_prompt"], dict) else {}
            unknown = sorted(set(sections) - {AUDIO_VISUAL_MODE, VOICE_MODE})
            if unknown or m not in sections:
                raise WorldError(f"{world.name}: {cfg_file}: user_prompt holds one section per mode "
                                 f"({AUDIO_VISUAL_MODE}, {VOICE_MODE}); it has {sorted(sections)}, this call is {m!r}")
            values = sections[m]
            try:
                scenario_values = check_scenario_values(
                    values, empty_ok=("perceptual_additions",) if scenario_doc is not None else ())
            except ValueError as e:
                raise WorldError(f"{world.name}: {cfg_file}: {e}") from None
        else:
            scenario_text = read(md_file, "scenario.md", required=False)
        persona = read(_find(wp, m, f"scenarios/{scenario}/persona.md"), "persona.md", required=False)
        scen_files = {k: read(p, k, into=extra) for k, p in _folder_files(
            wp, m, f"scenarios/{scenario}", {"scenario.md", "persona.md", "world_guidelines.md"}).items()}
    user_system = None
    if scenario_values is not None:
        if not guidelines or not guidelines.strip():
            raise WorldError(f"{world.name}: user_prompt values need world guidelines with {{{{blanks}}}} to fill")
        if persona is not None:
            raise WorldError(f"{world.name}: a scenario with user_prompt values takes no persona.md; the persona is a "
                             f"setting")
        try:
            block = fill_blanks(guidelines.strip(), scenario_values)
        except ValueError as e:
            raise WorldError(f"{world.name}: scenario {scenario!r}: {e}") from None
        user_system = user_tpl.replace("{world_guidelines}\n\n", "").replace("{world_guidelines}", "")
        user_system = user_system.replace("{scenario}", block).strip()
    elif scenario_text is not None:
        block = guidelines.strip() if guidelines else ""
        user_system = user_tpl.replace("{world_guidelines}\n\n", block + "\n\n" if block else "")
        user_system = user_system.replace("{world_guidelines}", block)
        user_system = user_system.replace("{scenario}", render_scenario(scenario_text, persona)).strip()
    world_files = {k: read(p, k, into=extra) for k, p in _folder_files(
        wp, m, "world", {"world_policy.md", "world_guidelines.md"}).items()}

    out = Prompts(mode=m, agent_system=agent_system, user_system=user_system, world_files=world_files,
                  scenario_files=scen_files, sources=sources, extra_sources=extra, scenario_values=scenario_values,
                  guidelines_template=guidelines.strip() if scenario_values is not None else None, **shared_user)
    for name, text in (("agent prompt", out.agent_system), ("user prompt", out.user_system)):
        if text is None:
            continue
        if any(b in text for b in _BANNED) or _BANNED_RE.search(text):
            raise WorldError(f"{world.name}: the {name} contains an em dash, an en dash or a spaced double hyphen "
                             f"(text-to-speech reads it as a pause)")
        left = [s for s in ("{world_policy}", "{world_guidelines}", "{scenario}") if s in text] + BLANK.findall(text)
        if left:
            raise WorldError(f"{world.name}: the {name} still holds {left}")
    return out
