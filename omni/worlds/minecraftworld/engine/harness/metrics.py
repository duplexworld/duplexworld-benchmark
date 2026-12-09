# Aggregate a run into the two metric families the goal asks for: tool calling and
# conversation, plus the three-checkpoint rubric scores by difficulty.
from __future__ import annotations

from collections import defaultdict
from statistics import mean
from typing import Any

from .runner import EpisodeResult
from .schema import Scenario
from .scorer import Result


def episode_metrics(scn: Scenario, ep: EpisodeResult, res: Result) -> dict[str, Any]:
    tc = ep.transcript.tool_calls
    band = scn.expected_tool_calls
    made = len(tc)
    in_band = band.get("min", 0) <= made <= band.get("max", 10 ** 9)
    required = set(scn.question.get("required_tools", []))
    used = {c["tool"] for c in tc}
    # distinct tools called that were not needed (over-calling / wrong tool selection)
    extra_distinct = used - required
    agent_turns = [t for t in ep.transcript.turns if t["speaker"] == "agent"]
    user_turns = [t for t in ep.transcript.turns if t["speaker"] == "user" and t.get("kind") != "backchannel"]
    words = sum(len(t["text"].split()) for t in agent_turns)
    lst = ep.agent_meta.get("listening") or {}
    listening = {}
    if lst:   # full-duplex listening (harness/duplex.py): what the player did while the copilot talked
        cut_turns = [t for t in agent_turns if t.get("cut_at") is not None]
        listening = {
            "listening_ears": lst.get("ears"), "listening_aux": lst.get("aux"),
            "backchannels": lst.get("backchannels_voiced", 0),
            "cut_ins": lst.get("cut_ins", 0),
            "cut_in_on_answer": bool(agent_turns and agent_turns[0].get("cut_at") is not None),
            "agent_words_unheard": sum(len(t["text"].split()) - len((t.get("heard_text") or "").split())
                                       for t in cut_turns),
            "agent_speech_s": lst.get("agent_s", 0.0),
            "call_s": lst.get("call_s", 0.0),
            "backchannels_per_agent_min": round(60.0 * lst.get("backchannels_voiced", 0) / lst["agent_s"], 2)
            if lst.get("agent_s") else 0.0,
        }
    return {
        "scenario": scn.id,
        "difficulty": scn.difficulty,
        "paper_category": scn.paper_category,
        # tool-calling
        "tool_calls_made": made,
        "tool_calls_band": [band.get("min"), band.get("max")],
        "tool_calls_in_band": in_band,
        "required_tools": sorted(required),
        "required_tools_used": res.required_tools_used,
        "tool_selection_precision": (len(required & used) / len(used)) if used else 0.0,
        "tool_backed": res.tool_backed,
        # conversation
        "agent_turns": len(agent_turns),
        "user_turns": len(user_turns),
        "agent_words": words,
        "words_per_turn": round(words / len(agent_turns), 1) if agent_turns else 0.0,
        "answered_in_time": res.in_time,
        # rubric / stages
        "answer_correct": res.answer_correct,
        "stages": res.stages,
        "rubrics": res.rubrics,
        "rubric_score": res.rubric_score,
        "passed": res.passed,
        "gold": res.gold,
        "notes": res.notes,
        **listening,
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Roll per-episode metrics up to per-difficulty and overall summaries."""
    def _summ(subset: list[dict[str, Any]]) -> dict[str, Any]:
        if not subset:
            return {}
        n = len(subset)
        base = {
            "n": n,
            # rubric checkpoints
            "R1_easy_pass_rate": round(mean(r["rubrics"]["R1"] for r in subset), 3),
            "R2_medium_pass_rate": round(mean(r["rubrics"]["R2"] for r in subset), 3),
            "R3_hard_pass_rate": round(mean(r["rubrics"]["R3"] for r in subset), 3),
            "mean_rubric_score": round(mean(r["rubric_score"] for r in subset), 3),
            "full_pass_rate": round(mean(r["passed"] for r in subset), 3),
            # tool calling
            "answer_accuracy": round(mean(r["answer_correct"] for r in subset), 3),
            "tool_backed_rate": round(mean(r["tool_backed"] for r in subset), 3),
            "tool_calls_in_band_rate": round(mean(r["tool_calls_in_band"] for r in subset), 3),
            "mean_tool_calls": round(mean(r["tool_calls_made"] for r in subset), 2),
            "mean_tool_selection_precision": round(mean(r["tool_selection_precision"] for r in subset), 3),
            "required_tools_used_rate": round(mean(r["required_tools_used"] for r in subset), 3),
            # conversation
            "in_time_rate": round(mean(r["answered_in_time"] for r in subset), 3),
            "mean_agent_turns": round(mean(r["agent_turns"] for r in subset), 2),
            "mean_words_per_turn": round(mean(r["words_per_turn"] for r in subset), 2),
        }
        heard = [r for r in subset if "backchannels" in r]
        if heard:   # full-duplex listening
            out_l = {
                "mean_backchannels": round(mean(r["backchannels"] for r in heard), 2),
                "backchannels_per_agent_min": round(60.0 * sum(r["backchannels"] for r in heard)
                                                    / max(1e-9, sum(r["agent_speech_s"] for r in heard)), 2),
                "cut_in_rate": round(mean(r["cut_ins"] > 0 for r in heard), 3),
                "cut_in_on_answer_rate": round(mean(r["cut_in_on_answer"] for r in heard), 3),
                "mean_call_s": round(mean(r["call_s"] for r in heard), 1),
            }
            return {**base, **out_l}
        return base

    by_diff: dict[str, list] = defaultdict(list)
    for r in rows:
        by_diff[r["difficulty"]].append(r)
    out = {"overall": _summ(rows), "by_difficulty": {d: _summ(by_diff[d]) for d in ("easy", "medium", "hard")}}
    return out
