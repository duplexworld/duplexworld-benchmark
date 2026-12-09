# a task's scenario, either the user_prompt section of config/scenarios/<id>.yaml that fills the world
# guidelines' {{blanks}} or a scenario.md (Tau Voice's task fields as "## <field>" sections) rendered as Tau Voice does
"""A scenario's text for the user comes in one of two forms.

The template form (``tests/test_worlds/example_world``): ``config/scenarios/<id>.yaml``, the one file that
holds everything about a scenario, has a ``user_prompt`` section with one sub-section per mode (``audio_visual``,
``voice``), each with one value per blank of the world guidelines (``{{role}}``, ``{{goal}}``,...). Only the
call's mode's values reach a model. ``fill_blanks`` puts each value where its blank is: a text value in place, a list
one bullet per item on the blank's own line, a list of ``{when, do, times}`` items as
"When <when>, <do> Do this <times>.". Every blank needs a value and every value a blank.

The user's lines for what is added to the agent's view or hearing beyond the user's requests (the user points, a
pop-up shows, the user changes their mind) fill ``{{perceptual_additions}}`` (the field and the blank were
``distractors``, a name that fitted only half of them: a perceptual addition is useful or a distractor, and a useful
one must be able to pay off). The old name is refused with its new one (``RENAMED_FIELDS``), so no world keeps it by
accident.

``scenario.md`` (the earlier form) holds Tau Voice's ``StructuredUserInstructions`` fields as markdown sections::

 ## domain
 ## reason_for_call
 ## known_info (optional)
 ## unknown_info (optional)
 ## task_instructions

Text before the first section (a title, notes) is not sent. ``render_scenario`` gives the text inside
``<scenario>`` exactly as Tau Voice's ``str(task.user_scenario)``.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

import yaml

from tau2.data_model.tasks import StructuredUserInstructions, UserScenario

FIELDS = ("domain", "reason_for_call", "known_info", "unknown_info", "task_instructions")
_HEADING = re.compile(r"^##\s+(\S+)\s*$")


def parse_scenario(text: str) -> StructuredUserInstructions:
    """``## <field>`` sections of a scenario file into ``StructuredUserInstructions``."""
    sections: dict[str, list[str]] = {}
    current: Optional[str] = None
    for line in text.splitlines():
        m = _HEADING.match(line)
        if m and m.group(1) in FIELDS:
            current = m.group(1)
            if current in sections:
                raise ValueError(f"scenario field {current!r} appears twice")
            sections[current] = []
            continue
        if current is not None:
            sections[current].append(line)
    values = {k: "\n".join(v).strip() for k, v in sections.items()}
    missing = [k for k in ("domain", "reason_for_call", "task_instructions") if not values.get(k)]
    if missing:
        raise ValueError(f"scenario lacks the required fields {missing}")
    return StructuredUserInstructions(**{k: (values.get(k) or None) for k in FIELDS if k in values})


def render_scenario(text: str, persona: Optional[str] = None) -> str:
    """The scenario as Tau Voice sends it: ``str(UserScenario(persona, instructions))``."""
    return str(UserScenario(persona=persona.strip() if persona else None, instructions=parse_scenario(text)))


BLANK = re.compile(r"\{\{(\w+)\}\}")
# one or more notes in a row: (indent at a line start)(spaces before) notes (spaces after)(line end)
_COMMENT = re.compile(r"(^[ \t]*)?([ \t]*)<!--.*?-->(?:[ \t]*<!--.*?-->)*([ \t]*)(\r?\n|\Z)?", re.S | re.M)
_ITEM_KEYS = ("when", "do", "times")
RENAMED_FIELDS = {"distractors": "perceptual_additions"}  # old field and blank name -> new


def _renamed(names: Any, what: str) -> None:
    old = [f"{what} {o!r} is now {n!r} (renamed)" for o, n in RENAMED_FIELDS.items() if o in names]
    if old:
        raise ValueError("; ".join(old))


def _drop_comment(m: re.Match) -> str:
    indent, before, after, end = m.groups()
    if indent is not None and end is not None:  # alone on its line: the line goes with it
        return ""
    if indent is not None:  # opens a line of text: keep the indent
        return indent
    if end is not None:  # ends a line: keep the line break
        return end
    return " " if before or after else ""  # inside a line: keep a space only where there was one


def strip_comments(text: str) -> str:
    """``<!-- ... -->`` notes for authors are never sent; a note on a line of text leaves that line whole."""
    return _COMMENT.sub(_drop_comment, text)


def load_scenario_values(text: str) -> dict[str, Any]:
    """The fields of a YAML mapping of user_prompt values (see ``check_scenario_values``)."""
    return check_scenario_values(yaml.safe_load(text))


def check_scenario_values(values: Any, empty_ok: Iterable[str] = ()) -> dict[str, Any]:
    """user_prompt values: each a text, a list of texts, or a list of ``{when, do, times}`` items. ``empty_ok``: fields whose list may be empty (a call that switched every perceptual addition off);
 ``fill_blanks`` then drops the list's line and its label."""
    if not isinstance(values, dict) or not values:
        raise ValueError("user_prompt must be a mapping of field names to values")
    _renamed(values, "scenario field")
    for name, v in values.items():
        if not isinstance(name, str) or not re.fullmatch(r"\w+", name):
            raise ValueError(f"scenario field name {name!r} is not a word")
        if isinstance(v, str):
            if not v.strip():
                raise ValueError(f"scenario field {name!r} is empty")
        elif isinstance(v, list) and not v and name in set(empty_ok):
            continue
        elif isinstance(v, list) and v:
            for item in v:
                if isinstance(item, dict):
                    if set(item) != set(_ITEM_KEYS) or not all(isinstance(item[k], str) and item[k].strip()
                                                                  for k in _ITEM_KEYS):
                        raise ValueError(f"scenario field {name!r}: an item needs exactly when, do and times, as text")
                elif not isinstance(item, str) or not item.strip():
                    raise ValueError(f"scenario field {name!r}: every item must be text or a when/do/times item")
        else:
            raise ValueError(f"scenario field {name!r} must be text or a non-empty list")
    return values


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _items(value: list) -> list[str]:
    return [f"When {_one_line(i['when'])}, {_one_line(i['do'])} Do this {_one_line(i['times'])}."
            if isinstance(i, dict) else _one_line(i) for i in value]


def fill_blanks(template: str, values: Mapping[str, Any]) -> str:
    """The template with every ``{{name}}`` replaced by its value (rules in the module docstring)."""
    used = set(BLANK.findall(template))
    _renamed(used, "the blank")
    _renamed(values, "scenario field")
    missing = sorted(used - set(values))
    unused = sorted(set(values) - used)
    if missing or unused:
        raise ValueError(f"blanks without a scenario field: {missing}; scenario fields without a blank: {unused}")
    out = []
    for line in template.splitlines():
        m = re.fullmatch(r"(\s*)\{\{(\w+)\}\}\s*", line)
        if m and isinstance(values[m.group(2)], list) and not values[m.group(2)]:
            # an empty list (allowed only through check_scenario_values' empty_ok): its line goes, and so
            # does the label right above it ("Perceptual additions:") with the blank line before that label
            if out and out[-1].rstrip().endswith(":") and not out[-1].lstrip().startswith(("-", "#")):
                out.pop()
                if out and not out[-1].strip():
                    out.pop()
            continue
        if m and isinstance(values[m.group(2)], list):
            out.extend(f"{m.group(1)}- {item}" for item in _items(values[m.group(2)]))
            continue

        def one(b: re.Match) -> str:
            v = values[b.group(1)]
            if isinstance(v, list):
                raise ValueError(f"{{{{{b.group(1)}}}}} holds a list, so it needs a line of its own")
            return _one_line(v)

        out.append(BLANK.sub(one, line))
    return "\n".join(out)
