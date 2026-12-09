from enum import Enum
from typing import Any, Optional  # Any: domain evaluator call shim

from tau2.data_model.simulation import RewardInfo, SimulationRun, TerminationReason
from tau2.data_model.tasks import RewardType, Task
from tau2.environment.toolkit import ToolType, get_tool_types
from tau2.evaluator.evaluator_action import ActionEvaluator, FullDuplexActionEvaluator
from tau2.evaluator.evaluator_communicate import (
    CommunicateEvaluator,
    FullDuplexCommunicateEvaluator,
)
from tau2.evaluator.evaluator_env import (
    EnvironmentEvaluator,
    FullDuplexEnvironmentEvaluator,
)
from tau2.evaluator.evaluator_nl_assertions import (
    FullDuplexNLAssertionsEvaluator,
    NLAssertionsEvaluator,
)
from tau2.orchestrator.modes import CommunicationMode
from tau2.registry import registry


class EvaluationType(str, Enum):
    """
 Specifies which evaluation criteria to apply when scoring a simulation run.

 The evaluation system supports multiple types of checks:
 - **Environment (ENV)**: Validates database state changes and environment assertions.
 Checks if the agent correctly modified the environment (e.g., updated orders,
 changed user records) according to task requirements.
 - **Communicate (COMMUNICATE)**: Evaluates the agent's communication with the user.
 Checks if required information was conveyed or specific phrases were used.
 - **Action (ACTION)**: Validates that the agent called the correct tools/functions
 with the expected arguments during the simulation.
 - **NL Assertions**: Uses natural language assertions evaluated by an LLM to check
 qualitative aspects of the agent's behavior (experimental/WIP).

 Evaluation Types:
 -----------------
 ENV:
 Evaluate only environment criteria (DB checks + env assertions).
 Use when you only care about the final state of the environment.

 COMMUNICATE:
 Evaluate only communication criteria.
 Use when you only care about what the agent said to the user.

 ACTION:
 Evaluate only action criteria.
 Use when you only care about which tools the agent called.

 ALL:
 Evaluate ENV, COMMUNICATE, ACTION, and NL_ASSERTIONS (when in the
 task's `reward_basis`). Only includes each component in the final
 reward if it's part of the task's `reward_basis`. The final reward
 is the product of all applicable component rewards.

 NL_ASSERTIONS:
 Evaluate only natural language assertions (WIP).
 Use for qualitative LLM-judged evaluation criteria.

 ALL_WITH_NL_ASSERTIONS:
 Like ALL, but forces the NL assertions evaluator to run even when
 NL_ASSERTION is not in the task's `reward_basis`. Useful for
 debugging or previewing NL assertion results.

 ALL_IGNORE_BASIS:
 Evaluate ENV, COMMUNICATE, and ACTION, ignoring the task's reward_basis.
 Always multiplies all component rewards together regardless of what
 the task specifies. Useful for comprehensive evaluation or debugging.

 ALL_WITH_NL_ASSERTIONS_IGNORE_BASIS:
 Like ALL_IGNORE_BASIS, but also includes NL_ASSERTIONS (WIP).
 Multiplies all four component rewards together unconditionally.
 """

    ENV = "env"
    COMMUNICATE = "communicate"
    ACTION = "action"
    ALL = "all"
    NL_ASSERTIONS = "nl_assertions"  # WIP
    ALL_WITH_NL_ASSERTIONS = "all_with_nl_assertions"  # WIP
    ALL_IGNORE_BASIS = "all_ignore_basis"
    ALL_WITH_NL_ASSERTIONS_IGNORE_BASIS = "all_with_nl_assertions_ignore_basis"


# domain evaluator dispatch (C-22): the evaluation types with an env component,
# which a registered domain evaluator replaces; the other components run as upstream.
_DOMAIN_ENV_EVALUATION_TYPES = frozenset(
    {
        EvaluationType.ENV,
        EvaluationType.ALL,
        EvaluationType.ALL_WITH_NL_ASSERTIONS,
        EvaluationType.ALL_IGNORE_BASIS,
        EvaluationType.ALL_WITH_NL_ASSERTIONS_IGNORE_BASIS,
    }
)


class _DomainEnvEvaluatorCall:
    """Stands in for the env evaluator class so the upstream call sites reach the
 domain evaluator unchanged, adding `simulation=`, `mode=` and `strict_replay`
 (the ALL_IGNORE_BASIS call site omits it; the domain path always passes it).
 Keeps the domain result so the unscored-termination rule can read it."""

    def __init__(
        self,
        evaluator: type,
        *,
        simulation: SimulationRun,
        mode: CommunicationMode,
        strict_replay: bool,
    ):
        self.evaluator = evaluator
        self.simulation = simulation
        self.mode = mode
        self.strict_replay = strict_replay
        self.last_result: Optional[RewardInfo] = None

    def calculate_reward(self, **kwargs: Any) -> RewardInfo:
        kwargs["strict_replay"] = self.strict_replay
        result = self.evaluator.calculate_reward(
            simulation=self.simulation, mode=self.mode, **kwargs
        )
        if not isinstance(result, RewardInfo):
            raise TypeError(
                f"{self.evaluator.__name__}.calculate_reward returned "
                f"{type(result).__name__}, expected RewardInfo"
            )
        self.last_result = result
        return result


def _marks_excluded(reward_info: RewardInfo) -> bool:
    """True when a domain evaluator flagged its grade as excluded from scoring."""
    if getattr(reward_info, "excluded", None) is True:
        return True
    return (
        isinstance(reward_info.info, dict) and reward_info.info.get("excluded") is True
    )


def _premature_reward_info(termination_reason: TerminationReason) -> RewardInfo:
    return RewardInfo(
        reward=0.0,
        reward_basis=None,
        info={
            "note": f"Simulation terminated prematurely. Termination reason: {termination_reason.value}"
        },
    )


def _apply_unscored_termination(
    reward_info: RewardInfo,
    domain_result: Optional[RewardInfo],
    termination_reason: TerminationReason,
) -> RewardInfo:
    """An unscored termination never earns reward. The domain grade is kept for
 the record only when the domain evaluator marked it excluded itself;
 otherwise the upstream premature-termination result applies."""
    if domain_result is None or not _marks_excluded(domain_result):
        return _premature_reward_info(termination_reason)
    info = dict(reward_info.info or {})
    info["excluded"] = True
    info.setdefault(
        "note",
        f"Termination reason {termination_reason.value} is not scored; grade kept, reward 0",
    )
    return reward_info.model_copy(update={"reward": 0.0, "info": info})


def evaluate_simulation(
    simulation: SimulationRun,
    task: Task,
    evaluation_type: EvaluationType,
    solo_mode: bool,
    domain: str,
    mode: CommunicationMode = CommunicationMode.HALF_DUPLEX,
    env_kwargs: dict = None,
    strict_replay: bool = True,
) -> RewardInfo:
    """
 Evaluate the simulation based on the evaluation type.

 Args:
 simulation: The simulation run to evaluate.
 task: The task specification.
 evaluation_type: The type of evaluation to perform.
 solo_mode: Whether the agent is in solo mode.
 domain: The domain name.
 mode: The communication mode (HALF_DUPLEX or FULL_DUPLEX).
 Defaults to HALF_DUPLEX. In FULL_DUPLEX mode, evaluation uses
 simulation.ticks instead of simulation.messages.
 strict_replay: Whether the environment replay should raise when a
 replayed tool call's output differs from the recorded one.
 Live evaluation keeps the default (True); trajectory re-grading
 passes False so recorded outputs that cosmetically predate
 current tool code do not abort the replay.

 Returns:
 RewardInfo with the evaluation results.
 """
    # a registered domain evaluator names its scored terminations and grades
    # the env component itself; with none registered this is the upstream gate (C-22)
    domain_evaluator = registry.get_env_evaluator(domain)
    if domain_evaluator is None:
        scored_terminations = {
            TerminationReason.AGENT_STOP,
            TerminationReason.USER_STOP,
        }
    else:
        scored_terminations = set(domain_evaluator.SCORED_TERMINATIONS)
    domain_grades_env = (
        domain_evaluator is not None and evaluation_type in _DOMAIN_ENV_EVALUATION_TYPES
    )
    unscored = simulation.termination_reason not in scored_terminations
    if unscored and not domain_grades_env:
        return _premature_reward_info(simulation.termination_reason)
    domain_call = None
    if domain_grades_env:
        domain_call = _DomainEnvEvaluatorCall(
            domain_evaluator,
            simulation=simulation,
            mode=mode,
            strict_replay=strict_replay,
        )
    if task.evaluation_criteria is None and domain_call is not None:
        # no vacuous 1.0 for a domain-graded task: its evaluator grades alone
        if env_kwargs is None:
            env_kwargs = {}
        domain_only = domain_call.calculate_reward(
            environment_constructor=registry.get_env_constructor(domain),
            task=task,
            full_trajectory=(
                simulation.ticks
                if mode == CommunicationMode.FULL_DUPLEX
                else simulation.messages
            ),
            solo_mode=solo_mode,
            env_kwargs=env_kwargs,
        )
        if unscored:
            return _apply_unscored_termination(
                domain_only, domain_call.last_result, simulation.termination_reason
            )
        return domain_only
    if task.evaluation_criteria is None:
        return RewardInfo(
            reward=1.0,
            reward_basis=None,
            info={"note": "No evaluation criteria"},
        )
    if env_kwargs is None:
        env_kwargs = {}

    # Select trajectory and evaluators based on mode
    is_full_duplex = mode == CommunicationMode.FULL_DUPLEX
    trajectory = simulation.ticks if is_full_duplex else simulation.messages

    # Select evaluator classes based on mode
    EnvEvaluator = (
        FullDuplexEnvironmentEvaluator if is_full_duplex else EnvironmentEvaluator
    )
    NLEvaluator = (
        FullDuplexNLAssertionsEvaluator if is_full_duplex else NLAssertionsEvaluator
    )
    CommEvaluator = (
        FullDuplexCommunicateEvaluator if is_full_duplex else CommunicateEvaluator
    )
    ActEvaluator = FullDuplexActionEvaluator if is_full_duplex else ActionEvaluator
    if domain_call is not None:
        EnvEvaluator = (
            domain_call  # env component graded by the domain evaluator
        )

    # Get tool types from the environment for action evaluation
    tool_types: Optional[dict[str, ToolType]] = None
    try:
        env = registry.get_env_constructor(domain)(solo_mode=solo_mode, **env_kwargs)
        if env.tools is not None:
            tool_types = get_tool_types(env.tools)
        if env.user_tools is not None:
            user_tool_types = get_tool_types(env.user_tools)
            if tool_types is None:
                tool_types = user_tool_types
            else:
                tool_types.update(user_tool_types)
    except Exception:
        # If we can't get tool types, continue without them
        pass

    if evaluation_type == EvaluationType.ENV:
        reward_info = EnvEvaluator.calculate_reward(
            environment_constructor=registry.get_env_constructor(domain),
            task=task,
            full_trajectory=trajectory,
            solo_mode=solo_mode,
            env_kwargs=env_kwargs,
            strict_replay=strict_replay,
        )
    elif evaluation_type == EvaluationType.NL_ASSERTIONS:
        reward_info = NLEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
        )
    elif evaluation_type == EvaluationType.COMMUNICATE:
        reward_info = CommEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
        )
    elif evaluation_type == EvaluationType.ACTION:
        reward_info = ActEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
            tool_types=tool_types,
        )
    elif evaluation_type in {EvaluationType.ALL, EvaluationType.ALL_WITH_NL_ASSERTIONS}:
        env_reward_info = EnvEvaluator.calculate_reward(
            environment_constructor=registry.get_env_constructor(domain),
            task=task,
            full_trajectory=trajectory,
            solo_mode=solo_mode,
            env_kwargs=env_kwargs,
            strict_replay=strict_replay,
        )
        action_reward_info = ActEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
            tool_types=tool_types,
        )
        communicate_reward_info = CommEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
        )
        nl_reward_info = None
        task_needs_nl = RewardType.NL_ASSERTION in task.evaluation_criteria.reward_basis
        if evaluation_type == EvaluationType.ALL_WITH_NL_ASSERTIONS or task_needs_nl:
            nl_reward_info = NLEvaluator.calculate_reward(
                task=task,
                full_trajectory=trajectory,
            )

        ## Combine all the rewards.
        reward = 1.0
        env_bases = {RewardType.DB, RewardType.ENV_ASSERTION}
        action_bases = {RewardType.ACTION}
        nl_bases = {RewardType.NL_ASSERTION}
        comm_bases = {RewardType.COMMUNICATE}
        task_reward_basis = set(task.evaluation_criteria.reward_basis)

        evaluated_bases = env_bases | action_bases | comm_bases
        if nl_reward_info is not None:
            evaluated_bases |= nl_bases
        unevaluated = task_reward_basis - evaluated_bases
        if unevaluated:
            raise ValueError(
                f"Task reward_basis includes {unevaluated} but these were "
                f"not evaluated. evaluation_type={evaluation_type.value}"
            )

        reward_breakdown = {}
        if task_reward_basis & env_bases:
            if env_reward_info.reward_breakdown is not None:
                reward_breakdown.update(env_reward_info.reward_breakdown)
            reward *= env_reward_info.reward
        if task_reward_basis & action_bases:
            if action_reward_info.reward_breakdown is not None:
                reward_breakdown.update(action_reward_info.reward_breakdown)
            reward *= action_reward_info.reward
        if task_reward_basis & nl_bases:
            if nl_reward_info.reward_breakdown is not None:
                reward_breakdown.update(nl_reward_info.reward_breakdown)
            reward *= nl_reward_info.reward
        if task_reward_basis & comm_bases:
            if communicate_reward_info.reward_breakdown is not None:
                reward_breakdown.update(communicate_reward_info.reward_breakdown)
            reward *= communicate_reward_info.reward

        reward_info = RewardInfo(
            reward=reward,
            db_check=env_reward_info.db_check,
            env_assertions=env_reward_info.env_assertions,
            action_checks=action_reward_info.action_checks,
            nl_assertions=(
                nl_reward_info.nl_assertions if nl_reward_info is not None else None
            ),
            communicate_checks=communicate_reward_info.communicate_checks,
            reward_basis=task.evaluation_criteria.reward_basis,
            reward_breakdown=reward_breakdown,
            info={
                "env": env_reward_info.info,
                "nl": nl_reward_info.info if nl_reward_info is not None else None,
                "communicate": communicate_reward_info.info,
                "action": action_reward_info.info,
            },
        )
    elif evaluation_type in {
        EvaluationType.ALL_IGNORE_BASIS,
        EvaluationType.ALL_WITH_NL_ASSERTIONS_IGNORE_BASIS,
    }:
        env_reward_info = EnvEvaluator.calculate_reward(
            environment_constructor=registry.get_env_constructor(domain),
            task=task,
            full_trajectory=trajectory,
            solo_mode=solo_mode,
            env_kwargs=env_kwargs,
        )
        action_reward_info = ActEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
            tool_types=tool_types,
        )
        communicate_reward_info = CommEvaluator.calculate_reward(
            task=task,
            full_trajectory=trajectory,
        )
        nl_reward_info = None
        if evaluation_type == EvaluationType.ALL_WITH_NL_ASSERTIONS_IGNORE_BASIS:
            nl_reward_info = NLEvaluator.calculate_reward(
                task=task,
                full_trajectory=trajectory,
            )

        # Combine all rewards regardless of the task's reward_basis
        reward = 1.0
        reward_breakdown = {}

        if env_reward_info.reward_breakdown is not None:
            reward_breakdown.update(env_reward_info.reward_breakdown)
        reward *= env_reward_info.reward

        if action_reward_info.reward_breakdown is not None:
            reward_breakdown.update(action_reward_info.reward_breakdown)
        reward *= action_reward_info.reward

        if communicate_reward_info.reward_breakdown is not None:
            reward_breakdown.update(communicate_reward_info.reward_breakdown)
        reward *= communicate_reward_info.reward

        if nl_reward_info is not None:
            if nl_reward_info.reward_breakdown is not None:
                reward_breakdown.update(nl_reward_info.reward_breakdown)
            reward *= nl_reward_info.reward

        reward_info = RewardInfo(
            reward=reward,
            db_check=env_reward_info.db_check,
            env_assertions=env_reward_info.env_assertions,
            action_checks=action_reward_info.action_checks,
            nl_assertions=(
                nl_reward_info.nl_assertions if nl_reward_info is not None else None
            ),
            communicate_checks=communicate_reward_info.communicate_checks,
            # Reflect that all checks were used
            reward_basis=[
                RewardType.DB,
                RewardType.ENV_ASSERTION,
                RewardType.ACTION,
                RewardType.COMMUNICATE,
                *([RewardType.NL_ASSERTION] if nl_reward_info is not None else []),
            ],
            reward_breakdown=reward_breakdown,
            info={
                "env": env_reward_info.info,
                "nl": nl_reward_info.info if nl_reward_info is not None else None,
                "communicate": communicate_reward_info.info,
                "action": action_reward_info.info,
            },
        )
    else:
        raise ValueError(f"Unknown evaluation type: {evaluation_type}")
    if unscored:
        # only reachable on the domain path (C-21: reward 0, grade kept if excluded)
        return _apply_unscored_termination(
            reward_info, domain_call.last_result, simulation.termination_reason
        )
    return reward_info
