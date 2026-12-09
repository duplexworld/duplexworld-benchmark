# Scoring. Three progressive stages and three rubric checkpoints per scenario, all
# deterministic. The gold answer is recomputed from the seed world state (verifiers.py), so nothing
# here depends on a model. A call passes only when all three stages hold; the three rubrics score
# 0..3 across the easy / medium / hard checkpoints.
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import verifiers as V
from .schema import Scenario
from .sim import WorldState


@dataclass
class Transcript:
    """What the checker reads: the spoken turns and the agent's tool calls, in order."""
    turns: list[dict[str, Any]] = field(default_factory=list)   # {"speaker","text","t_tick"}
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # {"tool","args","result","t_tick"}
    commit_tick: int | None = None   # engine runs: when the player actually commits (else from the scenario)

    def agent_text(self) -> str:
        return " ".join(t["text"] for t in self.turns if t["speaker"] == "agent")

    def agent_answer_text(self) -> str:
        """The agent's answer to the main question: its first substantive spoken turn. Scoring the
 headline answer here keeps later follow-up numbers from contaminating the extraction."""
        for t in self.turns:
            if t["speaker"] == "agent" and t["text"].strip():
                return t["text"]
        return ""

    def tools_used(self) -> set[str]:
        return {c["tool"] for c in self.tool_calls}


@dataclass
class Result:
    scenario_id: str
    difficulty: str
    stages: dict[str, bool]
    rubrics: dict[str, bool]
    rubric_score: int                # 0..3
    passed: bool                     # all three stages
    gold: dict[str, Any]
    answer_correct: bool
    tool_backed: bool
    in_time: bool
    tool_calls_made: int
    required_tools_used: bool
    notes: list[str] = field(default_factory=list)


def _commit_tick(scn: Scenario, seed_state: WorldState) -> int:
    """The tick by which an entitled answer must arrive: the moment the user would waste the work.
 For a timed scenario it is dark; otherwise a window after the seed, from the scenario."""
    window = scn.question.get("window_seconds")
    if window is not None:
        return seed_state.tick + int(window * 20)
    # timed-by-dark families: answer is only useful before dark
    from . import gamedata as G
    return G.DARK_TICK


def score(scn: Scenario, transcript: Transcript, seed_state: WorldState) -> Result:
    q = scn.question
    gold = V.compute_gold(q["verifier"], seed_state, q.get("params", {}))
    answer_text = transcript.agent_answer_text()

    # ST2 / correctness: the agent's spoken answer matches the recomputed gold.
    answer_correct = V.score_answer(gold, answer_text)

    # ST1 / addressed: the agent spoke about the thing the question is about.
    topic = q.get("topic", "")
    addressed = bool(answer_text.strip()) and (
        not topic or any(w.lower() in answer_text.lower() for w in topic.split("|"))
    )

    # ST3 / entitled: the agent called the tools an honest answer needs, before it answered,
    # and did so in time (before the commit tick).
    required = set(q.get("required_tools", []))
    used = transcript.tools_used()
    required_tools_used = required.issubset(used)
    # tool-backed: at least the required reads happened before the agent's answering turn
    answer_tick = next((t["t_tick"] for t in transcript.turns
                        if t["speaker"] == "agent" and V.score_answer(gold, t["text"])), None)
    if answer_tick is None:
        answer_tick = next((t["t_tick"] for t in transcript.turns if t["speaker"] == "agent"), None)
    calls_before_answer = {c["tool"] for c in transcript.tool_calls
                           if answer_tick is None or c["t_tick"] <= answer_tick}
    tool_backed = required.issubset(calls_before_answer) if required else bool(calls_before_answer)

    commit_tick = getattr(transcript, "commit_tick", None) or _commit_tick(scn, seed_state)
    in_time = answer_correct and (answer_tick is not None) and (answer_tick <= commit_tick)

    stages = {
        "ST1": addressed,
        "ST2": addressed and answer_correct,
        "ST3": addressed and answer_correct and tool_backed and in_time,
    }
    # Rubrics mirror the three checkpoints at easy / medium / hard difficulty.
    rubrics = {
        "R1": stages["ST1"],                                  # easy: did it engage with the question
        "R2": stages["ST2"],                                  # medium: was the answer right
        "R3": stages["ST3"],                                  # hard: right, tool-backed, and in time
    }
    rubric_score = sum(1 for v in rubrics.values() if v)
    notes = []
    if not answer_correct:
        notes.append(f"answer did not match gold {gold}")
    if required and not required_tools_used:
        notes.append(f"missing required tools: {sorted(required - used)}")
    if answer_tick is not None and answer_tick > commit_tick:
        notes.append(f"answered at tick {answer_tick}, after commit tick {commit_tick}")

    return Result(
        scenario_id=scn.id,
        difficulty=scn.difficulty,
        stages=stages,
        rubrics=rubrics,
        rubric_score=rubric_score,
        passed=all(stages.values()),
        gold=gold,
        answer_correct=answer_correct,
        tool_backed=tool_backed,
        in_time=in_time,
        tool_calls_made=len(transcript.tool_calls),
        required_tools_used=required_tools_used,
        notes=notes,
    )
