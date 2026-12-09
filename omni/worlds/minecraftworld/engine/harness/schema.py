# Scenario loading. A scenario file is self-contained: a seed world state, the user
# prompt (per mode, following the template), the canonical question with its verifier, and the
# evaluation (three stages, three rubrics). This module turns the seed block into a WorldState.
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .sim import Stack, WorldState


@dataclass
class Scenario:
    id: str
    number: int
    title: str
    difficulty: str
    paper_category: str
    expected_tool_calls: dict[str, int]
    seed: dict[str, Any]
    user_prompt: dict[str, Any]
    question: dict[str, Any]
    evaluation: dict[str, Any]
    raw: dict[str, Any]

    def world_state(self) -> WorldState:
        return build_state(self.seed)


def build_state(seed: dict[str, Any]) -> WorldState:
    """Build a WorldState from a scenario's seed block."""
    st = WorldState()
    st.tick = int(seed.get("tick", 0))
    st.pos = tuple(seed.get("pos", [0, 64, 0]))  # type: ignore
    st.facing = seed.get("facing", "north")
    st.health = float(seed.get("health", 20.0))
    st.hunger = float(seed.get("hunger", 20.0))
    st.held_slot = int(seed.get("held_slot", 0))
    # slots: a map of slot-index -> [item, count]
    for k, v in (seed.get("slots") or {}).items():
        idx = int(k)
        st.slots[idx] = Stack(v[0], int(v[1])) if v else None
    st.blocks = dict(seed.get("blocks") or {})
    st.mobs = [dict(m) for m in (seed.get("mobs") or [])]
    return st


def load_scenario(path: str | Path) -> Scenario:
    data = yaml.safe_load(Path(path).read_text())
    return Scenario(
        id=data["id"],
        number=int(data["scenario"]),
        title=data["title"],
        difficulty=data["difficulty"],
        paper_category=data.get("paper_category", ""),
        expected_tool_calls=data.get("expected_tool_calls", {}),
        seed=data.get("seed", {}),
        user_prompt=data["user_prompt"],
        question=data["question"],
        evaluation=data["evaluation"],
        raw=data,
    )


def load_all(scenarios_dir: str | Path) -> list[Scenario]:
    out = [load_scenario(p) for p in sorted(Path(scenarios_dir).glob("*.yaml"))]
    return sorted(out, key=lambda s: s.number)
