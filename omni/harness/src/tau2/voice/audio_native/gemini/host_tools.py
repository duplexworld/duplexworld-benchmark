# harness-answered host tools of the calc agent, today cancel_pending with its three-list report (ADAPTER G20, 8.3 rule 5)
"""``HostToolRouter``: the host tools the harness answers itself (ADAPTER 8.3 rule 5, G20; harness C-10).

``cancel_pending`` is BLOCKING. On arrival the adapter calls ``router.handle(...)`` on its loop;
the router calls ``lane.cancel_pending(Actor.AGENT, "agent_tool", t_mono)``, which returns at once
with a ``CancelReport``, and turns it into the response output::

 {"status": "ok",
 "cancelled": [{call_id, action, sheet, range},...], # cancelled now, never ran
 "cancelled_by_server": [{call_id, action, sheet, range, applied},...], # last 15 s
 "already_applied": [{call_id, action, sheet, range},...]} # started before the request

An empty report is ``{"status": "ok", "cancelled": [], "cancelled_by_server": [],
"already_applied": []}`` (RV7 A-8 item 2). The adapter then sends exactly one SILENT closure for
every action in ``cancelled`` and ``already_applied`` (R-17); the router sends nothing itself.

``action_target`` gives the ``sheet`` and ``range`` of an action from its arguments alone. It is
shared with the adapter's final results, which carry no cell values (invariant I-6).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Optional

from loguru import logger

from tau2.orchestrator.calc_types import Actor

__all__ = [
    "HOST_TOOL_NAMES",
    "HostToolOutcome",
    "HostToolRouter",
    "action_target",
    "report_entry",
    "cancel_report_output",
]

# Host tools this router can answer (ADAPTER Section 4: host_tools = {"cancel_pending"}).
HOST_TOOL_NAMES: frozenset[str] = frozenset({"cancel_pending"})

_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")


@dataclass(frozen=True)
class HostToolOutcome:
    """What ``HostToolRouter.handle`` returns (interfaces.HostToolOutcome).

 ``output`` is the response body; ``is_error`` puts it under ``error`` instead of ``output``;
 ``report`` is the lane's ``CancelReport`` for ``cancel_pending`` (None otherwise).
 """

    output: Mapping[str, Any]
    report: Optional[Any] = None
    is_error: bool = False


def _col_to_num(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _num_to_col(n: int) -> str:
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _tsv_shape(tsv: str) -> tuple[int, int]:
    lines = tsv.split("\n")
    if lines and lines[-1] == "":
        # a trailing newline ends the last row, it is not an empty row
        lines = lines[:-1]
    rows = max(1, len(lines))
    cols = max((len(line.split("\t")) for line in lines), default=1)
    return rows, max(1, cols)


def action_target(
    name: str, args: Mapping[str, Any]
) -> tuple[Optional[str], Optional[str]]:
    """``(sheet, range)`` an action addresses, from its arguments only (calc_ops 2.0 names).

 - ``write_range {sheet, top_left, tsv}``: the block the TSV covers from ``top_left``
 (``"F1"`` for one cell, ``"F1:F13"`` otherwise); ``top_left`` as given if it is not an A1 cell.
 - ``fill_down {sheet, range, formula}``, ``sort_range {sheet, range,...}``: ``sheet``, ``range``.
 - ``add_sheet {name}``, ``show_sheet {name}``: the sheet named, no range.
 - ``rename_sheet {old, new}``: the sheet as it was called when issued (``old``), no range.
 - ``save_workbook {}`` and anything else: no sheet, no range.
 """
    args = args or {}
    if name == "write_range":
        sheet = args.get("sheet")
        top_left = args.get("top_left")
        tsv = args.get("tsv")
        if not isinstance(top_left, str):
            return sheet, None
        m = _CELL.match(top_left.strip())
        if not m or not isinstance(tsv, str):
            return sheet, top_left
        col, row = _col_to_num(m.group(1)), int(m.group(2))
        rows, cols = _tsv_shape(tsv)
        start = f"{m.group(1).upper()}{row}"
        if rows == 1 and cols == 1:
            return sheet, start
        return sheet, f"{start}:{_num_to_col(col + cols - 1)}{row + rows - 1}"
    if name in ("fill_down", "sort_range"):
        return args.get("sheet"), args.get("range")
    if name in ("add_sheet", "show_sheet"):
        return args.get("name"), None
    if name == "rename_sheet":
        return args.get("old"), None
    return None, None


def _state_name(state: Any) -> str:
    return state.value if isinstance(state, Enum) else str(state)


def report_entry(rec: Any, *, with_applied: bool = False) -> dict[str, Any]:
    """``{call_id, action, sheet, range}`` for one lane record (plus ``applied`` when asked).

 ``applied`` is True when the action had started before the server cancelled it (its effect is in
 the sheet): the lane marks that as CANCEL_LATE, or the record has a start stamp.
 """
    sheet, rng = action_target(rec.name, getattr(rec, "args", None) or {})
    entry: dict[str, Any] = {
        "call_id": rec.call_id,
        "action": rec.name,
        "sheet": sheet,
        "range": rng,
    }
    if with_applied:
        entry["applied"] = bool(
            _state_name(rec.state) == "CANCEL_LATE"
            or getattr(rec, "t_started", None) is not None
        )
    return entry


def _agent_records(records: Iterable[Any], list_name: str) -> list[Any]:
    out = []
    for rec in records or []:
        if _state_name(getattr(rec, "actor", "")) != Actor.AGENT.value:
            logger.warning(
                f"cancel_pending report list {list_name} holds a {getattr(rec, 'actor', None)} "
                f"record ({getattr(rec, 'action_id', None)}); dropped from the agent's report"
            )
            continue
        out.append(rec)
    return out


def cancel_report_output(report: Any) -> dict[str, Any]:
    """The BLOCKING ``cancel_pending`` output for a lane ``CancelReport`` (ADAPTER 8.3 rule 5)."""
    return {
        "status": "ok",
        "cancelled": [
            report_entry(r) for r in _agent_records(report.cancelled, "cancelled")
        ],
        "cancelled_by_server": [
            report_entry(r, with_applied=True)
            for r in _agent_records(report.cancelled_by_server, "cancelled_by_server")
        ],
        "already_applied": [
            report_entry(r)
            for r in _agent_records(report.already_applied, "already_applied")
        ],
    }


class HostToolRouter:
    """Answers the host tools of the agent (interfaces.HostToolRouter; ADAPTER G20).

 ``HostToolRouter(lane)``. ``handle`` runs on the adapter loop at ``toolCall`` arrival and never
 blocks: the lane's ``cancel_pending`` returns at once.

 Args:
 lane: the InputLane.
 names: the call's host tools (``AgentSetup.host_tools``); each must be one this router
 can answer.
 """

    def __init__(self, lane: Any, names: Iterable[str] = HOST_TOOL_NAMES):
        names = frozenset(names)
        unsupported = sorted(names - HOST_TOOL_NAMES)
        if unsupported:
            raise ValueError(
                f"HostToolRouter cannot answer {unsupported}; it answers {sorted(HOST_TOOL_NAMES)}"
            )
        self._lane = lane
        self._names = names

    @property
    def names(self) -> frozenset[str]:
        return self._names

    def handle(
        self, call_id: str, name: str, args: Mapping[str, Any], t_mono: float
    ) -> HostToolOutcome:
        """Answer one host tool call issued at ``t_mono``.

 Raises:
 KeyError: ``name`` is not one of this router's tools (the adapter checks the
 allowlist first, so this is a wiring bug).
 """
        if name not in self._names:
            raise KeyError(
                f"{name!r} is not a host tool of this call ({sorted(self._names)})"
            )
        if args:
            # declared without parameters; extra arguments are ignored so a stop is never lost
            logger.warning(
                f"{name} ({call_id}) called with unexpected arguments {dict(args)!r}"
            )
        report = self._lane.cancel_pending(Actor.AGENT, "agent_tool", t_mono)
        return HostToolOutcome(output=cancel_report_output(report), report=report)
