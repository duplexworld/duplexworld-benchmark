# the two per-call tool-call caps of every world
"""The two tool-call caps every call has, in every world: a per-tool cap and an overall cap.

Plain version: an agent may use any one tool at most 20 times in a call, and may make at most 80 tool calls in all.
Past the per-tool limit that tool is refused with a short receipt and the call goes on; at the overall limit the call
ends, the way the 10 minute time cap ends it, with end reason ``tool_cap``. Think of a phone plan with a cap per
number and a cap on the whole bill: a call stuck redialling one number is cut off long before it runs up the bill.

Why: a Gemini 3.8 Live call (audacity_m2, run full1) repeated one Audacity edit 687 times, 708 tool calls in 11
minutes; each response re-reads the whole context, so that call cost 54 USD and passed 0 of 3 stages.

Rules (the counting lives here so every world counts the same way):

- every tool call the agent issues counts once, whatever its arguments, unknown tool names and refused calls
 included (a refused call still costs a model response, so a loop on a refused tool still ends at the overall cap);
- the zoom tool (and any other perception tool) is a tool like any other;
- actions the harness makes itself (``HARNESS_MADE``: pointer moves and notifications) are not agent tool calls and
 are never counted;
- call ``per_tool + 1`` of one tool, and every later call of it, is refused (not executed) with ``refusal_text``;
- the call that would be number ``total + 1`` is not executed and ends the call (``END``, end reason ``tool_cap``).

Limits: ``DEFAULT_TOTAL`` and ``DEFAULT_PER_TOOL``. A world overrides them only through the explicit block
``tool_caps`` at the top of its ``config/world.yaml``::

 tool_caps:
 total: 80 # tool calls in one call, all tools
 per_tool: 20 # calls of any one tool in one call
 per_tool_exceptions: # optional: a different limit for one named tool, one tool at a time
 point_at: 30

``tau2.worlds.call_caps`` checks every world's block (known keys, whole numbers >= 1) before anything is billed.
"""

from __future__ import annotations

import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

DEFAULT_TOTAL = 80
DEFAULT_PER_TOOL = 20
KEY = "tool_caps"  # the one world.yaml block that may override the defaults
BLOCK_KEYS = frozenset({"total", "per_tool", "per_tool_exceptions"})
END_REASON = "tool_cap"
# made by the harness, never by the agent: not agent tool calls, never counted
HARNESS_MADE = frozenset({"pointer_move", "notify_show", "notify_close"})

RUN = "run"  # execute the call
REFUSE = "refuse"  # do not execute; answer with refusal_text
END = "end"  # do not execute; end the call (end reason tool_cap)
UNCOUNTED = "uncounted"  # a harness-made action: execute, not counted


def refusal_text(name: str, limit: int) -> str:
    """The agent's receipt for a refused call (the only new text the agent can see)."""
    return f"Not done: {name} has reached its limit of {limit} uses in this call."


@dataclass(frozen=True)
class ToolCapLimits:
    total: int = DEFAULT_TOTAL
    per_tool: int = DEFAULT_PER_TOOL
    per_tool_exceptions: Mapping[str, int] = field(default_factory=dict)

    def limit_for(self, name: str) -> int:
        return int(self.per_tool_exceptions.get(name, self.per_tool))

    def as_dict(self) -> dict[str, Any]:
        return {"total": self.total, "per_tool": self.per_tool, "per_tool_exceptions": dict(self.per_tool_exceptions)}


def _whole(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def check_block(block: Any, where: str = KEY) -> list[str]:
    """Every problem in a ``tool_caps`` block (empty when it is absent or valid)."""
    if block is None:
        return []
    if not isinstance(block, Mapping):
        return [f"{where} must be a mapping with keys {sorted(BLOCK_KEYS)}"]
    problems = [f"{where}.{k}: unknown key (known: {sorted(BLOCK_KEYS)})" for k in block if k not in BLOCK_KEYS]
    for k in ("total", "per_tool"):
        if k in block and not _whole(block[k]):
            problems.append(f"{where}.{k} = {block[k]!r}, must be a whole number >= 1")
    by_name = block.get("per_tool_exceptions")
    if by_name is not None:
        if not isinstance(by_name, Mapping):
            problems.append(f"{where}.per_tool_exceptions must be a mapping tool -> whole number")
        else:
            for name, v in by_name.items():
                if not _whole(v):
                    problems.append(f"{where}.per_tool_exceptions.{name} = {v!r}, must be a whole number >= 1")
    return problems


def limits_from(block: Optional[Mapping[str, Any]]) -> ToolCapLimits:
    """The limits for a world's ``tool_caps`` block (None or absent keys: the defaults). Raises ValueError on a bad
 block."""
    problems = check_block(block)
    if problems:
        raise ValueError("tool_caps: " + "; ".join(problems))
    block = block or {}
    return ToolCapLimits(
        total=int(block.get("total", DEFAULT_TOTAL)),
        per_tool=int(block.get("per_tool", DEFAULT_PER_TOOL)),
        per_tool_exceptions={str(k): int(v) for k, v in (block.get("per_tool_exceptions") or {}).items()},
    )


def world_block(world_dir: Path | str) -> Optional[Mapping[str, Any]]:
    """The ``tool_caps`` block of ``<world_dir>/config/world.yaml`` (None when absent)."""
    p = Path(world_dir) / "config" / "world.yaml"
    if not p.is_file():
        return None
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return data.get(KEY) if isinstance(data, Mapping) else None


def limits_for_world(world_dir: Path | str) -> ToolCapLimits:
    return limits_from(world_block(world_dir))


class ToolCapCounter:
    """Counts one call's agent tool calls and says what to do with each (thread safe).

 ``admit(name, t)`` is called once per tool call the agent issues, before it is executed, and returns ``RUN``,
 ``REFUSE``, ``END`` or ``UNCOUNTED``. ``snapshot`` is what a call's records keep.
 """

    def __init__(self, limits: Optional[ToolCapLimits] = None) -> None:
        self.limits = limits or ToolCapLimits()
        self._lock = threading.Lock()
        self.counts: Counter[str] = Counter()  # calls admitted per tool (run or refused)
        self.refused: Counter[str] = Counter()
        self.total = 0  # calls admitted (run or refused)
        self.fired: list[dict[str, Any]] = []  # each cap the first time it fires: {cap, tool, limit, n, t}
        self._fired_tools: set[str] = set()
        self.ended: Optional[dict[str, Any]] = None  # the overall cap: the call that ended it
        self.after_end: Counter[str] = Counter()  # calls that arrived after the overall cap fired

    def admit(self, name: str, t: Optional[float] = None) -> str:
        name = str(name)
        if name in HARNESS_MADE:
            return UNCOUNTED
        with self._lock:
            if self.ended is not None:
                self.after_end[name] += 1
                return END
            if self.total >= self.limits.total:
                self.ended = {"cap": "total", "tool": name, "limit": self.limits.total, "n": self.total + 1, "t": t}
                self.fired.append(dict(self.ended))
                return END
            self.total += 1
            self.counts[name] += 1
            limit = self.limits.limit_for(name)
            if self.counts[name] > limit:
                self.refused[name] += 1
                if name not in self._fired_tools:
                    self._fired_tools.add(name)
                    self.fired.append({"cap": "per_tool", "tool": name, "limit": limit, "n": self.counts[name], "t": t})
                return REFUSE
            return RUN

    @property
    def end_reason(self) -> Optional[str]:
        return END_REASON if self.ended is not None else None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "limits": self.limits.as_dict(),
                "total": self.total,
                "counts": dict(sorted(self.counts.items())),
                "refused": dict(sorted(self.refused.items())),
                "fired": [dict(f) for f in self.fired],
                "ended": dict(self.ended) if self.ended else None,
                "after_end": dict(sorted(self.after_end.items())),
                "end_reason": END_REASON if self.ended is not None else None,
            }
