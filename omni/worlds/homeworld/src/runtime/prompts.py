# a HomeWorld call's prompts, tools, devices and task, from tau2.worlds (build_prompts, load_tools)
"""Everything one call sends, assembled by the harness and adjusted for the task.

Assistant: ``build_prompts``' agent prompt (the harness's generic prompt with ``world_policy.md``), the same text in
every setting.
Tools: ``load_tools`` (the harness's and the world's ``tools.json``, ``zoom`` gated by the zoom setting), minus
``set_open`` when the task has no working openable; ``live_setup`` packs them with the Gemini adapter.

User: ``build_prompts``' user prompt (the harness's generic prompt with the world guidelines inside ``<scenario>``,
their ``{{blanks}}`` filled from ``config/scenarios/<id>.yaml`` ``user_prompt``, the section of the call's mode (``audio_visual`` or ``voice``) for voice
calls), with those values (``Prompts.scenario_values``) fitted to this task before they fill the blanks
(``call_values``): the two lamp names swapped for task variant b, each ``[openable: ...]`` span kept (mark removed)
only when the task enables the openable, and the goal's ``(N)`` steps renumbered. The block the harness filled is
then replaced by the one these values fill (``tau2.worlds.fill_blanks`` on ``Prompts.guidelines_template``), so the
prompt keeps every other word of the harness's.
Each of the user's line requests adds her camera frame (audio-visual calls only, no caption) and, last, the harness's reminder.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

from homeworld.user.plot import H1Task, _swap_tree, load_task
from tau2.user import silence as _silence
from tau2.worlds import VOICE, World, WorldError, build_prompts, fill_blanks, load_tools, mode

_OPENABLE_SPAN = re.compile(r"\[openable:\s*(.*?)\s*\]", re.S)  # "[openable: text]": text only when the openable is on
_STEP = re.compile(r"\((\d+)\)")  # a goal's "(N)" step numbers
FIELDS = ("role", "goal", "facts", "notes", "perceptual_additions", "stop")  # the template's six fields, in order
_BANNED = ("\u2014", "\u2013")  # em and en dash: text-to-speech reads a dash as a pause (house rule)
# silence policy (the shared instruction on silence notes, in this
# world's words (the user's prompt calls the assistant "the agent"; the user watches the room), added at the end of the user's system prompt
SILENCE_INSTRUCTION = _silence.user_instruction(agent="the agent", scene="the room", example="Hello? Are you still there?",
                                                wait="reply with nothing at all")


def with_silence_instruction(user_system: str) -> str:
    """silence policy: ``SILENCE_INSTRUCTION`` as the last bullet of the harness's "Handling Agent
 Silence" section (else just before ``<scenario>``), so the prompt keeps its shape and still ends with the scenario."""
    head = "## Handling Agent Silence"
    i = user_system.find(head)
    j = user_system.find("\n## ", i + len(head)) if i >= 0 else -1
    if j < 0:
        j = user_system.find("<scenario>")
        if j < 0:
            return user_system.rstrip() + "\n\n" + SILENCE_INSTRUCTION + "\n"
        return user_system[:j] + SILENCE_INSTRUCTION + "\n\n" + user_system[j:]
    return user_system[:j].rstrip("\n") + "\n- " + SILENCE_INSTRUCTION + "\n" + user_system[j:]


UNUSED_HARNESS_PROMPTS = ("interruption", "backchannel_continuer", "backchannel_acknowledgement")  # no listener decisions here


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CallPrompts:
    scenario: str
    mode: str
    agent_system_prompt: str
    agent_tools: list  # duplexworld-tools/1 tools
    user_system_prompt: str
    user_scenario: str  # the text inside <scenario> as sent: the world guidelines, filled for this call
    reminder: str
    task: H1Task
    devices: list
    sources: dict = field(default_factory=dict)  # path -> sha256 of every prompt and tools file read
    variant: str = "a"
    seed: Any = None
    stations: list = field(default_factory=list)  # the task file's stations as dicts, variant and openable applied
    asks: list = field(default_factory=list)  # the task file's asks as dicts, likewise

    def manifest(self) -> dict:
        """What the record keeps: every source file with its sha256, and the sha256 of what was assembled."""
        return {"mode": self.mode, "files": dict(self.sources), "agent_system_sha256": _sha(self.agent_system_prompt),
                "user_system_sha256": _sha(self.user_system_prompt),
                "agent_tools_sha256": _sha(json.dumps(self.agent_tools, sort_keys=True)), "task_file": self.task.path}


def filter_openable(value: Any, enabled: bool) -> Any:
    """A scenario value with each ``[openable:...]`` span kept without its mark when ``enabled``, dropped otherwise.
 Works on a text, a list of texts and ``{when, do, times}`` items; a list item left empty is dropped. The spaces a
 dropped span leaves are folded by ``fill_blanks``, which sends every value on one line."""
    if isinstance(value, str):
        return _OPENABLE_SPAN.sub(lambda m: m.group(1) if enabled else "", value)
    if isinstance(value, list):
        out = [filter_openable(v, enabled) for v in value]
        return [v for v in out if not isinstance(v, str) or v.strip()]
    if isinstance(value, dict):
        return {k: filter_openable(v, enabled) for k, v in value.items()}
    return value


def renumber_steps(text: str) -> str:
    """Renumber a goal's ``(N)`` steps in order, after a dropped step."""
    n = 0

    def one(m: "re.Match[str]") -> str:
        nonlocal n
        n += 1
        return f"({n})"

    return _STEP.sub(one, text)


def call_values(values: Mapping[str, Any], task: H1Task) -> dict:
    """The scenario's values as this call sends them: variant b's two lamp names swapped (the first of ``task.swaps``;
 the ids are never in a scenario), the ``[openable:...]`` spans kept or dropped, and the goal's steps renumbered."""
    pairs = list(task.swaps[:1])
    out = {k: filter_openable(_swap_tree(v, pairs), task.openable_enabled) for k, v in values.items()}
    if isinstance(out.get("goal"), str):
        out["goal"] = renumber_steps(out["goal"])
    return out


def check_template(values: Mapping[str, Any], where: str) -> None:
    """The template's shape (harness/docs/world_prompts/prompt_templates/scenario.md): the six fields in order, exactly
 five facts, up to three notes and exactly three perceptual additions, as this call sends them."""
    problems = []
    if tuple(values) != FIELDS:
        problems.append(f"fields {list(values)}, not {list(FIELDS)}")
    if not isinstance(values.get("facts"), list) or len(values["facts"]) != 5:
        problems.append(f"{len(values.get('facts') or [])} facts, not 5")
    if not isinstance(values.get("notes"), list) or not 1 <= len(values["notes"]) <= 3:
        problems.append(f"{len(values.get('notes') or [])} notes, not 1 to 3")
    d = values.get("perceptual_additions")
    if not isinstance(d, list) or len(d) != 3 or not all(isinstance(x, dict) for x in d):
        problems.append("perceptual_additions must be exactly 3 when/do/times items")
    if problems:
        raise WorldError(f"{where}: {'; '.join(problems)}")


def device_order(devices: list, task: str, seed: Any) -> list:
    """The order list_devices gives: shuffled by (task, seed), so the gold lamp's place in the list carries nothing.
 No seed means the seed "default". The same seed gives the same order in every setting."""
    out = list(devices)
    random.Random(f"{task}:{'default' if seed is None else seed}").shuffle(out)
    return out


def _source(sources: Mapping[str, str], tail: str) -> Path:
    hit = [p for p in sources if p.endswith(tail)]
    if len(hit) != 1:
        raise WorldError(f"expected one prompt file ending in {tail}, got {hit}")
    return Path(hit[0])


def load_call_prompts(world: World, scenario: str, settings: Mapping[str, Any], *, openable: Optional[bool] = None,
                      variant: Optional[str] = None, seed: Any = None, task_file: Optional[str] = None) -> CallPrompts:
    """Every prompt, tool and device of one call. ``variant`` picks which lamp the user faces (the task file's
 ``variants``; None: its default); ``seed`` shuffles the device list (None: the task id); ``task_file`` is read in
 place of the scenario's task (tests)."""
    m = mode(settings)
    task = load_task(task_file or scenario, openable=openable, variant=variant, voice=m == VOICE)
    p = build_prompts(world, scenario, settings)

    if p.scenario_values is None or p.guidelines_template is None:
        raise WorldError(f"{scenario}: no user_prompt in config/scenarios/{scenario}.yaml")
    from homeworld.overlay.stages import ROOT as _W, scenario_path  # the file may sit in a subfolder

    _source(p.sources, str(scenario_path(scenario).relative_to(_W)))  # the record hashes the file the values came from
    sent = call_values(p.scenario_values, task)
    check_template(sent, f"config/scenarios/{scenario}.yaml user_prompt ({m})")
    try:
        as_built = fill_blanks(p.guidelines_template, p.scenario_values)
        user_scenario = fill_blanks(p.guidelines_template, sent)
    except ValueError as e:
        raise WorldError(f"{scenario}: {e}") from None
    if p.user_system.count(as_built) != 1:
        raise WorldError(f"{scenario}: the filled world guidelines are not once in the harness's user prompt")
    user_system = p.user_system.replace(as_built, user_scenario)
    user_system = with_silence_instruction(user_system)  # silence policy
    left = [s for s in ("[openable", "{{", "}}") if s in user_system] + [b for b in _BANNED if b in user_system]
    if left:
        raise WorldError(f"{scenario}: the user prompt still holds {left}")

    # the record keeps the files this call sends: build_prompts' sources, less the listener decision prompts
    sources = {f: h for f, h in p.sources.items() if not any(f.endswith(f"/user/{k}.md") for k in UNUSED_HARNESS_PROMPTS)}
    # a task's own tools (set_brightness, the music tools) are on for its calls only; every
    # other task keeps config/world.yaml's false for them, so its tool list is unchanged
    from homeworld.tasks import task_tools

    extra_tools = task_tools(scenario)
    tools = load_tools(world, dict(settings, **{k: True for k in extra_tools}) if extra_tools else settings)
    agent_tools = [t for t in tools.agent if t["name"] != "set_open" or task.openable_enabled]
    for f in tools.sources:
        sources[f] = _sha(Path(f).read_text(encoding="utf-8"))
    if not p.agent_system:
        raise WorldError(f"{world.name}: no world policy for mode {m!r}")
    return CallPrompts(scenario=scenario, mode=m, agent_system_prompt=p.agent_system, agent_tools=agent_tools,
                       user_system_prompt=user_system, user_scenario=user_scenario, reminder=p.reminder.strip(),
                       task=task,
                       devices=device_order(task.runtime_devices(), task.id, task.id if seed is None else seed),
                       sources=sources, variant=task.variant, seed=task.id if seed is None else seed,
                       stations=[dict(x) for x in task.raw.get("stations") or [] if task.openable_enabled or not x.get("needs_openable")],
                       asks=[dict(x) for x in task.raw.get("asks") or [] if task.openable_enabled or not x.get("needs_openable")])
