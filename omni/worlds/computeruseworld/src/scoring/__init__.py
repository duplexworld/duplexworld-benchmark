# ComputerUseWorld's scorer: stage checks, rubric checks, reach and due rules, the summary
"""The checker of a ComputerUseWorld call. Generalized from SheetsWorld's ``scripts/evaluate.py``.

In plain words: after a call, the checker looks at two things, the state the desktop ended in (files, mail sent,
site records, the app's own project files) and the call's own logs (what the user said, what the agent said, every
tool call with its times). For each of the scenario's three stages it asks "is the work there?", and for each of its
three rubrics "did the agent handle the added thing right?". It never asks a model.

Think of an exam with a marking scheme: the scenario file is the scheme, the collected desktop state is the answer
sheet, the call log is the invigilator's notes, and each check kind is one line of the scheme.

**One line:** the checker reads the end state and the call log and marks each stage and rubric yes or no, by fixed
rules written in the scenario file.

Two steps, so scoring never needs a live VM:

1. ``state.collect`` (live VM, right after the call): every file, command output, app snapshot, site query and
 OSWorld getter that the scenario's checks need goes into ``<record>/post/collected/``.
2. ``evaluate.score`` (offline, any time later): every check runs on the collected state and the call log, and
 ``<record>/post/evaluation.json`` is written.

Modules: ``registry`` (check kinds), ``calllog`` (the call's logs), ``state`` (the collected state, the start state,
the collector), ``osworld`` and ``osworld_driver`` (OSWorld's own metrics and getters, unchanged, in OSWorld's venv),
``checks/`` (the check kinds), ``reach`` (reached and due), ``evaluate`` (one call's results and summary).
"""

from __future__ import annotations

from typing import Any


def check_kinds() -> dict[str, list[str]]:
    """The check kinds this scorer implements, as validator asks: {"stage": [...], "rubric": [...]}."""
    from .registry import kinds_by_role

    return kinds_by_role()


def score(record: Any, **kw: Any) -> dict:
    """Score one call record (see ``evaluate.score``)."""
    from .evaluate import score as _score

    return _score(record, **kw)


def run_check(check: dict, fetched_state: Any, scenario: Any = None) -> float:
    """One stage check outside a call, 1.0 or 0.0."""
    from .evaluate import run_check as _run

    return _run(check, fetched_state, scenario)


__all__ = ["check_kinds", "score", "run_check"]
