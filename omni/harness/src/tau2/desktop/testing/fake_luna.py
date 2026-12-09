# ScriptedLuna, a fake Luna model with simulated latency for the offline stack (C-2 fake_luna)
"""``ScriptedLuna``: the ``llm`` callable of ``build_luna_path`` for the offline stack (harness C-2
``fake_luna.py``: scripted plans with configurable latency).

It has the ``generate_multimodal`` signature and returns an ``AssistantMessage``. It never calls a model:
it reads the last agent line of the request (the agent's released transcript, which the flipped history
gives the ``user`` role) and answers with a brief placeholder when the agent asked for a fact the brief
shares when asked, else ``###WAIT###``. The real Luna worker then applies the leak guard, slot filling,
the fast path and TTS, so the whole deliberative path runs. Latency is simulated time on a ``SimClock``.
"""

from __future__ import annotations

import re
import sys
from typing import Any, Optional, Sequence

from tau2.data_model.message import AssistantMessage

from .sim_time import SimClock

__all__ = ["ScriptedLuna", "LUNA_RULES"]

WAIT = "###WAIT###"
# (pattern on the agent's last line, Luna's reply with a brief placeholder); first match wins
LUNA_RULES: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bsummary\b", re.I), "{F_summary}"),
    (re.compile(r"\bwhere\b.{0,40}\b(?:revenue|column)\b", re.I), "{F_revenue_position}"),
    (re.compile(r"\banything else\b", re.I), "{F_nothing_else}"),
    (re.compile(r"\bhow\b.{0,30}\bsav", re.I), "{F_save}"),
)


class ScriptedLuna:
    """See the module docstring. ``latency_s`` is simulated seconds per call."""

    def __init__(self, clock: Any, *, latency_s: float = 0.7137) -> None:
        self.clock = clock
        self.latency_s = float(latency_s)
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def last_agent_line(messages: Sequence[dict]) -> str:
        for m in reversed(list(messages)):
            if m.get("role") != "user" or not isinstance(m.get("content"), str):
                continue  # the final multimodal footer message has a list content
            return str(m["content"])
        return ""

    def reply_for(self, agent_line: str) -> str:
        # CalcWorld's question classifier (Luna is CalcWorld's user), loaded on use: another world's offline smoke
        # builds this fake with OfflineWorld but never asks it, so it needs no CalcWorld folder
        if "calcworld" not in sys.modules:  # not yet activated by the caller (CalcWorld's tests activate it)
            from tau2.worlds import activate, find_world

            activate(find_world("calcworld"))
        from calcworld.user.classifiers import any_question

        if not any_question(agent_line):
            return WAIT
        for pattern, reply in LUNA_RULES:
            if pattern.search(agent_line):
                return reply
        return WAIT

    def __call__(
        self,
        model: str,
        litellm_messages: list[dict],
        tools: Optional[list] = None,
        call_name: Optional[str] = None,
        *,
        tool_choice: Optional[str] = None,
        image_labels: Optional[Sequence[Any]] = None,
        **kwargs: Any,
    ) -> AssistantMessage:
        if isinstance(self.clock, SimClock):
            self.clock.wait_until(self.clock.now() + self.latency_s)
        line = self.last_agent_line(litellm_messages)
        content = self.reply_for(line)
        self.calls.append({"agent_line": line, "reply": content, "n_messages": len(litellm_messages)})
        return AssistantMessage(
            role="assistant",
            content=content,
            cost=0.0,
            usage={"completion_tokens": 4, "prompt_tokens": 1200},
            raw_data={"model": "offline-scripted-luna", "system_fingerprint": "offline"},
        )
