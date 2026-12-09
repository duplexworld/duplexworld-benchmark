# register_calc, the calc domain's tau2 registration: environment, tasks, evaluator, builder, artifact finalizer (C-22)
"""``register_calc(registry)``: everything tau2 needs to run the calc domain (harness C-22).

``tau2.registry`` calls it at import time inside ``try/except ImportError``. So this module imports nothing
from ``tau2.registry``, ``tau2.evaluator.evaluator``, ``tau2.runner`` or ``tau2.cli`` at module load: the
orchestrator builder and the artifact finalizer import ``runner/build_calc.py`` and the runtime when they
are called.

Registered:

- domain ``calc``: ``get_environment`` builds ``CalcEnvironment`` for the active call (``tau2.desktop``): its
 policy is the call's agent prompt and its tools are the call's agent tools, made from the world's tools
 files. They carry ``mutates_state=False`` and refuse to run (calc tools run on the InputLane through the
 adapter; the orchestrator only records them, C-1), and ``get_db_hash`` raises, so the stock replay
 evaluator can never return a vacuous 1.0 on calc (C-22). ``osworld_setup`` is the task's no-op init
 action, intercepted by ``CalcRuntime`` at P2 (C-23). ``close`` releases the episode's VM lease.
- tasks ``calc``: ``environment.get_tasks`` of the active call's world, with the splits base, pilot, decision
 and control (C-23).
- env evaluator: ``CalcOSWorldEvaluator`` (C-21).
- orchestrator builder: ``build_calc_orchestrator`` (C-25), called by ``build_voice_orchestrator``.
- artifact finalizer: ``finalize_calc_artifacts`` writes ``outcome.json`` from the graded simulation,
 then ``MANIFEST.sha256`` and ``run_meta.json`` last (C-26, I-13).
"""

from __future__ import annotations

import inspect
import keyword
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from loguru import logger

from tau2.domains.calc.environment import get_tasks, get_tasks_split
from tau2.domains.calc.evaluator import CalcOSWorldEvaluator
from tau2.environment.environment import Environment
from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool

if TYPE_CHECKING:
    from tau2.data_model.simulation import SimulationRun
    from tau2.data_model.tasks import Task

__all__ = [
    "CALC_DOMAIN",
    "OUTCOME_VERSION",
    "CalcToolError",
    "CalcToolkit",
    "CalcEnvironment",
    "get_environment",
    "build_orchestrator",
    "build_outcome",
    "finalize_calc_artifacts",
    "register_calc",
]

CALC_DOMAIN = "calc"
OUTCOME_VERSION = "calc-outcome-2"  # 2: world, scenario and settings_label replace arm
_JSON_TYPES: dict[str, Any] = {"string": str, "integer": int, "number": float, "boolean": bool, "array": list,
                               "object": dict}


class CalcToolError(RuntimeError):
    """A calc tool was executed by tau2 instead of the InputLane (a wiring bug; fail closed)."""


def _refuse(name: str) -> str:
    raise CalcToolError(
        f"calc tool {name!r} is executed by the InputLane through CalcGeminiAdapter (G21); "
        "the orchestrator records calc tool calls and never runs them (C-1)"
    )


class _CalcToolkitBase(ToolKitBase):
    """What every calc toolkit has: no database, and the task's ``osworld_setup`` init action."""

    def __init__(self) -> None:
        super().__init__(None)

    def get_db_hash(self) -> str:
        raise CalcToolError("the calc domain has no tau2 database; grading is CalcOSWorldEvaluator (C-21, C-22)")

    def update_db(self, update_data: Optional[dict[str, Any]] = None) -> None:
        raise CalcToolError("the calc domain has no tau2 database (C-22)")

    @is_tool(ToolType.GENERIC, mutates_state=False)
    def osworld_setup(self, osworld_task: str, seed: str) -> str:
        """The task's OSWorld setup: done by the VM reset at P2 (C-23); a no-op if reached.

 Args:
 osworld_task: The absolute path of the seed's OSWorld sidecar.
 seed: The seed id.
 """
        return "osworld_setup ran in the VM reset at pre-loop step P2"


def _refusing_tool(spec: dict[str, Any], tool_type: ToolType) -> Callable[..., str]:
    """A toolkit method for one tool of the neutral format: its name, description and parameters, refusing to
 run (the InputLane runs it)."""
    name = spec["name"]
    props = dict((spec.get("parameters") or {}).get("properties") or {})
    required = list((spec.get("parameters") or {}).get("required") or [])
    order = [k for k in props if k in required] + [k for k in props if k not in required]

    def method(self: Any, **_: Any) -> str:
        return _refuse(name)

    # a parameter named by a Python keyword (shotcut_export's from) gets a trailing underscore in this
    # signature only; the agent's declaration (call.tools.agent) keeps the name, and this method never runs
    py = {k: k + "_" if keyword.iskeyword(k) else k for k in order}
    params = [inspect.Parameter("self", inspect.Parameter.POSITIONAL_OR_KEYWORD)]
    for k in order:
        params.append(inspect.Parameter(
            py[k], inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=_JSON_TYPES.get(props[k].get("type"), Any),
            default=inspect.Parameter.empty if k in required else None))
    method.__signature__ = inspect.Signature(params, return_annotation=str)  # type: ignore[attr-defined]
    method.__name__ = method.__qualname__ = name
    doc = spec["description"]
    if order:
        doc += "\n\nArgs:\n" + "\n".join(f"    {py[k]}: {' '.join(str(props[k].get('description', '')).split())}" for k in order)
    method.__doc__ = doc
    return is_tool(tool_type, mutates_state=False)(method)


def toolkit_class(tools: list[dict[str, Any]], *, perception: frozenset[str] = frozenset(),
                  host: frozenset[str] = frozenset()) -> type[ToolKitBase]:
    """A toolkit class holding one refusing method per tool (action tools WRITE, perception READ, host GENERIC)."""
    attrs: dict[str, Any] = {}
    for spec in tools:
        kind = ToolType.READ if spec["name"] in perception else ToolType.GENERIC if spec["name"] in host else ToolType.WRITE
        attrs[spec["name"]] = _refusing_tool(spec, kind)
    return type("CalcToolkit", (_CalcToolkitBase,), attrs)


def CalcToolkit(call: Any = None) -> ToolKitBase:  # noqa: N802 - the toolkit of a call, built per call
    """The call's agent tools as a toolkit (every tool has ``mutates_state=False`` and refuses to execute;
 ``get_db_hash`` raises, C-22). Without a call only ``osworld_setup`` is there."""
    if call is None:
        return _CalcToolkitBase()
    from tau2.desktop.call import HOST_TOOLS, PERCEPTION_TOOLS

    return toolkit_class(call.tools.agent, perception=PERCEPTION_TOOLS, host=HOST_TOOLS)()


class CalcEnvironment(Environment):
    """The tau2 ``Environment`` of the calc domain (see the module docstring)."""

    def __init__(self, policy: str, *, call: Any = None, solo_mode: bool = False) -> None:
        super().__init__(CALC_DOMAIN, policy, tools=CalcToolkit(call), user_tools=None, solo_mode=solo_mode)
        self._runtime: Any = None

    def bind_runtime(self, runtime: Any) -> None:
        """The builder hands over the episode's ``CalcRuntime`` so ``close`` can release its lease."""
        self._runtime = runtime

    def get_db_hash(self) -> Optional[str]:
        raise CalcToolError("the calc domain has no tau2 database; grading is CalcOSWorldEvaluator (C-22)")

    def close(self) -> None:
        """Release the VM lease (idempotent; ``run_simulation`` calls it in a finally, C-22)."""
        rt = self._runtime
        if rt is not None:
            rt.release()


def get_environment(solo_mode: bool = False, **_: Any) -> CalcEnvironment:
    """The calc ``Environment`` of the active call: its agent prompt and tools (cheap; evaluate_simulation
 builds one per grade). Without an active call it has no tools and says so in its policy."""
    if solo_mode:
        raise ValueError("the calc domain has no solo mode")
    from tau2.desktop.call import active_call

    call = active_call(required=False)
    if call is None:
        return CalcEnvironment("No desktop-VM world is active (tau2 run --world <name>).")
    return CalcEnvironment(call.agent_prompt(), call=call)


def build_orchestrator(config: Any, task: Any, **kwargs: Any) -> Any:
    """The registered orchestrator builder: ``runner.build_calc.build_calc_orchestrator`` (lazy import)."""
    from tau2.runner.build_calc import build_calc_orchestrator

    return build_calc_orchestrator(config, task, **kwargs)


def _domain_info(simulation: Any) -> dict[str, Any]:
    """The CalcOSWorldEvaluator ``RewardInfo.info`` (alone, or under ``info['env']`` in ALL types)."""
    ri = getattr(simulation, "reward_info", None)
    info = dict(getattr(ri, "info", None) or {}) if ri is not None else {}
    env = info.get("env")
    if isinstance(env, dict) and env.get("evaluator"):
        return dict(env)
    return info


def build_outcome(simulation: "SimulationRun", task: "Task", calc: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """``outcome.json`` (C-26 field list, ``runlog.OUTCOME_KEYS``) from the graded simulation."""
    calc = dict(calc if calc is not None else ((getattr(simulation, "info", None) or {}).get("calc") or {}))
    graded = _domain_info(simulation)
    official = graded.get("official") if isinstance(graded.get("official"), dict) else {"score": None, "exception": graded.get("exception") or "not graded"}
    degraded = list(calc.get("degraded_reasons") or [])
    return {
        "version": OUTCOME_VERSION,
        "task_id": getattr(task, "id", calc.get("task_id")),
        "seed": calc.get("seed", graded.get("seed")),
        "world": calc.get("world"),
        "scenario": calc.get("scenario"),
        "settings_label": calc.get("settings_label"),
        "trial": getattr(simulation, "trial", None),
        "trial_seed": calc.get("trial_seed"),
        "status": calc.get("status"),
        "end_reason": calc.get("end_reason"),
        "official": official,
        "rules": graded.get("rules"),
        "partial_mean": graded.get("partial_mean"),
        "diagnostics": graded.get("diagnostics"),
        "agent_saved": calc.get("agent_saved"),
        "agent_saved_final": calc.get("agent_saved_final"),
        "postconfig_ok": calc.get("postconfig_ok"),
        "postconfig_dialog": calc.get("postconfig_dialog"),
        "input_sha256": calc.get("input_sha256", graded.get("input_sha256")),
        "pre_postconfig_sha256": calc.get("pre_postconfig_sha256", graded.get("pre_postconfig_sha256")),
        "result_sha256": graded.get("result_sha256", calc.get("result_sha256")),
        "gold_sha256": graded.get("gold_sha256"),
        "grader_env": graded.get("grader_env"),
        "quiesce": calc.get("quiesce"),
        "excluded": graded.get("excluded"),
        "degraded_reasons": degraded,
        # beyond the C-26 list (runlog.OUTCOME_EXTRA_KEYS): the save basis (CF4) and spend by kind (CF13)
        "agent_saved_basis": calc.get("agent_saved_basis"),
        "agent_saved_bytes": calc.get("agent_saved_bytes"),
        "agent_saved_final_bytes": calc.get("agent_saved_final_bytes"),
        "save_content_keys": calc.get("save_content_keys"),
        "spend_by_kind": calc.get("spend_by_kind"),
        "repeated_after_tool": calc.get("repeated_after_tool"),  # X4
    }


def finalize_calc_artifacts(
    *,
    simulation: "SimulationRun",
    task: "Task",
    simulation_id: str,
    save_dir: Optional[Path] = None,
    artifacts_dir: Optional[Path] = None,
    config: Any = None,
) -> Optional[dict[str, Any]]:
    """The registered artifact finalizer (C-26): ``outcome.json``, ``MANIFEST.sha256``, ``run_meta.json``.

 Runs after evaluation (BAT). It hands the outcome to the episode's ``CalcRuntime.finalize_record``,
 which writes the three files in that order and releases the lease. When the runtime is gone (a
 re-run in another process), the run directory is finalized from disk (``runlog.finalize_run_dir``).
 Returns the ``run_meta.json`` content, or None when there is no run directory.
 """
    from tau2.domains.calc.runtime import runtime_for

    outcome = build_outcome(simulation, task)
    rt = runtime_for(simulation_id)
    if rt is not None:
        return rt.finalize_record(outcome)
    if artifacts_dir is None:
        logger.warning(f"calc finalizer: no artifacts dir for {simulation_id}; nothing written")
        return None
    calc_dir = Path(artifacts_dir) / "calc"
    if not calc_dir.is_dir():
        logger.warning(f"calc finalizer: {calc_dir} does not exist; nothing written")
        return None
    from tau2.domains.calc.runlog import RUN_META_FILE, finalize_run_dir, to_jsonable

    if (calc_dir / RUN_META_FILE).exists():
        logger.info(f"calc finalizer: {calc_dir} is already final")
        return None
    import json

    (calc_dir / "outcome.json").write_text(json.dumps(to_jsonable(outcome), indent=1, sort_keys=True) + "\n")
    calc = (getattr(simulation, "info", None) or {}).get("calc") or {}
    return finalize_run_dir(
        calc_dir,
        {
            "world": calc.get("world"),
            "status": calc.get("status") or "partial",
            "degraded_reasons": list(calc.get("degraded_reasons") or []),
            "halted": False,
            "fatal_stage": None,
            "participant_lag_ticks": calc.get("participant_lag_ticks"),
        },
    )


def register_calc(registry: Any) -> None:
    """Register the calc domain into ``registry`` (``tau2.registry.Registry``; C-22)."""
    registry.register_domain(get_environment, CALC_DOMAIN)
    registry.register_tasks(get_tasks, CALC_DOMAIN, get_task_splits=get_tasks_split)
    registry.register_env_evaluator(CalcOSWorldEvaluator, CALC_DOMAIN)
    registry.register_orchestrator_builder(build_orchestrator, CALC_DOMAIN)
    registry.register_artifact_finalizer(finalize_calc_artifacts, CALC_DOMAIN)
