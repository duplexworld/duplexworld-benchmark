# CalcOSWorldEvaluator, grading the saved xlsx with unmodified OSWorld compare_table via the shim (C-21)
"""``CalcOSWorldEvaluator`` (harness C-21; R-11): the calc domain's env evaluator.

It never replays tool calls. It grades the file the episode saved:

1. Materialise the result: ``info["calc"]["result_path"]`` (``result/<the world's result file>``), else
 ``info["calc"]["result_xlsx_b64"]`` decoded into a temporary file (re-grading from the SimulationRun
 alone). Its sha256 must equal ``info["calc"]["result_sha256"]`` when that is recorded.
2. Resolve the gold from the seed's absolute sidecar (``sidecar_used.json``, else ``get_sidecar(seed)``);
 its sha256 must equal both the seed table and ``calcworld.gold_sha256``.
3. Grade through the OSWorld shim (C-36), in OSWorld's own venv: official = ``compare_table(result,
 expected, rules=R0..R3)`` unmodified; one call per rule, an exception scores 0 with its name kept;
 the world's diagnostics ``diagnose`` sub-goals with both shas (pre- and post-postconfig) so
 ``saved_by_agent`` is graded. Sub-goal attribution comes from the diagnostics, never from the rule
 vector (R-11).
4. ``reward = official`` for scored terminations (``SCORED_TERMINATIONS``), else ``0.0`` with
 ``excluded = True`` and the grade still computed. Missing values are None, never 0 in disguise.

The grader's python, pandas, openpyxl, OSWorld commit and ``table.py`` sha go into
``RewardInfo.info["grader_env"]`` for ``outcome.json`` and ``deployment.json``.

In-process fallback: only with ``run.clock = manual`` (offline tests) and no OSWorld python, the shim's
evaluate code runs in this process (``grader_env.kind = in_process``).

``info["calc"]`` keys read here (written by ``CalcRuntime.end_episode``, C-20): ``seed``,
``sidecar_used_path``, ``result_path``, ``result_xlsx_b64``, ``result_sha256``,
``pre_postconfig_sha256``, ``config_provenance`` (``CalcConfig.provenance()``, which names the call: world,
scenario, settings). All are optional; what is missing is derived (seed from the task id, sidecar from the seed,
the call from the active one) or reported as missing.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, ClassVar, Optional

from loguru import logger

from tau2.data_model.message import Tick
from tau2.data_model.simulation import (
    EnvAssertionCheck,
    RewardInfo,
    SimulationRun,
    TerminationReason,
)
from tau2.data_model.tasks import RewardType, Task
from tau2.domains.calc.errors import CalcError
from tau2.domains.calc.osworld_shim import (
    GRADER_ENV_IN_PROCESS,
    GRADER_ENV_OSWORLD,
    GradeReport,
    InProcessOSWorldShim,
    shared_shim,
)
from tau2.evaluator.evaluator_base import EvaluatorBase

__all__ = [
    "SCORED_TERMINATIONS",
    "CALC_INFO_KEYS",
    "EVALUATOR_VERSION",
    "MaterialisedResult",
    "materialise_result",
    "CalcOSWorldEvaluator",
]

EVALUATOR_VERSION = "calc-evaluator-1"
# C-21: a capped episode (MAX_STEPS at the horizon) is scored like a user stop
SCORED_TERMINATIONS: frozenset[TerminationReason] = frozenset(
    {TerminationReason.USER_STOP, TerminationReason.MAX_STEPS}
)
CALC_INFO_KEYS: tuple[str, ...] = (
    "seed",
    "sidecar_used_path",
    "result_path",
    "result_xlsx_b64",
    "result_sha256",
    "pre_postconfig_sha256",
    "config_provenance",
)
# version fields of the shim reply copied into grader_env (C-21; outcome.json, deployment.json)
_GRADER_VERSION_KEYS = (
    "python",
    "pandas",
    "openpyxl",
    "osworld_commit",
    "table_py_sha256",
    "compare_table_import",
    "osworld_root",
    "python_executable",
    "diagnostics_sha256",
    "shim_protocol",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


class MaterialisedResult:
    """The result file to grade, where it came from, and a cleanup for a decoded temporary copy."""

    def __init__(
        self,
        path: Optional[Path],
        source: Optional[str],
        sha256: Optional[str],
        problem: Optional[str],
        tmpdir: Optional[str] = None,
    ) -> None:
        self.path = path
        self.source = source  # "run_dir" | "b64" | None
        self.sha256 = sha256
        self.problem = problem
        self._tmpdir = tmpdir

    def cleanup(self) -> None:
        if self._tmpdir is not None:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None


def materialise_result(calc: Mapping[str, Any]) -> MaterialisedResult:
    """The result file from the run dir, else from ``result_xlsx_b64`` (C-21).

 A recorded ``result_sha256`` must match the bytes graded; a mismatch is a problem (graded as
 missing), because the record would then disagree with itself.
 """
    want = calc.get("result_sha256")
    path = calc.get("result_path")
    if path and Path(path).is_file():
        p = Path(path).resolve()
        sha = _sha256_file(p)
        if want and sha != want:
            return MaterialisedResult(
                None,
                "run_dir",
                sha,
                f"result file sha256 {sha} != recorded result_sha256 {want}",
            )
        return MaterialisedResult(p, "run_dir", sha, None)
    b64 = calc.get("result_xlsx_b64")
    if b64:
        try:
            data = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            return MaterialisedResult(
                None, "b64", None, f"result_xlsx_b64 is not valid base64: {exc}"
            )
        sha = _sha256_bytes(data)
        if want and sha != want:
            return MaterialisedResult(
                None,
                "b64",
                sha,
                f"result_xlsx_b64 sha256 {sha} != recorded result_sha256 {want}",
            )
        tmpdir = tempfile.mkdtemp(prefix="calcworld_regrade_")
        p = Path(tmpdir) / (Path(path).name if path else "result.xlsx")
        p.write_bytes(data)
        return MaterialisedResult(p, "b64", sha, None, tmpdir)
    where = f"result_path {path!r} does not exist and " if path else ""
    return MaterialisedResult(
        None, None, None, f"missing result: {where}no result_xlsx_b64 in info['calc']"
    )


class CalcOSWorldEvaluator(EvaluatorBase[Tick]):
    """Grades a calc episode with OSWorld's unmodified ``compare_table`` through the shim (C-21).

 Registered with ``registry.register_env_evaluator(CalcOSWorldEvaluator, "calc")``; the core calls
 ``calculate_reward`` keyword-only (C-22).
 """

    SCORED_TERMINATIONS: ClassVar[frozenset[TerminationReason]] = SCORED_TERMINATIONS
    _grader_override: ClassVar[Optional[Any]] = None

    @classmethod
    @contextlib.contextmanager
    def use_grader(cls, grader: Any) -> Iterator[None]:
        """Grade with this shim object (an ``OSWorldShim``-shaped ``evaluate``) inside the block. For the
 offline stack (``FakeOSWorldShim``) and tests; production resolves the shared shim."""
        previous = cls._grader_override
        cls._grader_override = grader
        try:
            yield
        finally:
            cls._grader_override = previous

    @classmethod
    def calculate_reward(
        cls,
        *,
        task: Task,
        full_trajectory: list,
        simulation: Optional[SimulationRun] = None,
        mode: Any = None,
        **_: Any,
    ) -> RewardInfo:
        calc: Mapping[str, Any] = {}
        termination: Optional[TerminationReason] = None
        if simulation is not None:
            calc = (simulation.info or {}).get("calc") or {}
            termination = simulation.termination_reason
        return cls.grade(task=task, calc=calc, termination_reason=termination)

    # ------------------------------------------------------------------ grading
    @classmethod
    def grade(
        cls,
        *,
        task: Task,
        calc: Mapping[str, Any],
        termination_reason: Optional[TerminationReason],
    ) -> RewardInfo:
        """Grade from an ``info["calc"]`` mapping. ``termination_reason`` None counts as scored (a direct
 re-grade of a file outside a SimulationRun)."""
        scored = (
            termination_reason is None or termination_reason in cls.SCORED_TERMINATIONS
        )
        problems: list[str] = []
        seed: Optional[str] = None
        sidecar: Optional[dict[str, Any]] = None
        seed_rec: Optional[dict[str, Any]] = None
        gold: Optional[Path] = None
        gold_sha: Optional[str] = None
        cfg = None
        call = None
        try:
            call = cls._call(calc)
            seed = cls._seed(task, calc, call)
            from tau2.domains.calc.environment import seed_record

            seed_rec = seed_record(seed, call=call)
            sidecar = cls._sidecar(seed, calc, call)
            if (sidecar.get("calcworld") or {}).get("in_call_grade") is False:
                # slice 9: a scenario task has no in-call grade; the world's scorer grades the record
                problems.append("no in-call grade: this scenario task is graded by the world's own scorer "
                                "(post/collected/ and scripts/evaluate.py)")
            else:
                gold, gold_sha = cls._verified_gold(seed, sidecar, seed_rec)
        except (CalcError, OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{type(exc).__name__}: {exc}")

        result = materialise_result(calc)
        if result.problem:
            problems.append(result.problem)
        sha_pre = calc.get("pre_postconfig_sha256")
        report: Optional[GradeReport] = None
        grader_kind: Optional[str] = None
        try:
            if not problems:
                assert (
                    sidecar is not None and gold is not None and result.path is not None
                )
                grader, grader_kind, cfg = cls._grader(calc)
                report = grader.evaluate(
                    result.path,
                    gold,
                    sidecar["evaluator"]["options"]["rules"],
                    seed,
                    sha_pre,
                    result.sha256,
                    diagnostics_path=call.desktop_path("diagnostics"),
                    seed_record=seed_rec,
                    rule_ids=sidecar.get("calcworld", {}).get("rule_ids"),
                    **_pre_path_kw(grader, calc),
                )
                if report.exception and report.official is None:
                    problems.append(report.exception)
        except (
            Exception
        ) as exc:  # grading must yield a record, never a crashed evaluation
            logger.exception("calc grading failed")
            problems.append(f"{type(exc).__name__}: {exc}")
        finally:
            result.cleanup()
        return cls._reward_info(
            task=task,
            seed=seed,
            sidecar=sidecar,
            seed_rec=seed_rec,
            gold=gold,
            gold_sha=gold_sha,
            result=result,
            sha_pre=sha_pre,
            report=report,
            grader_kind=grader_kind,
            cfg=cfg,
            problems=problems,
            scored=scored,
            termination_reason=termination_reason,
        )

    @staticmethod
    def _call(calc: Mapping[str, Any]) -> Any:
        """The call a record was made in (its ``config_provenance``), else the active call."""
        from tau2.desktop.call import active_call, call_from_provenance

        prov = (calc.get("config_provenance") or {}).get("call")
        return call_from_provenance(prov) if prov else active_call()

    @staticmethod
    def _seed(task: Task, calc: Mapping[str, Any], call: Any) -> str:
        from tau2.domains.calc.environment import seed_from_task_id

        from_task = seed_from_task_id(task.id, call=call)
        seed = calc.get("seed") or from_task
        if seed != from_task:
            raise ValueError(
                f"info['calc']['seed'] {seed!r} disagrees with task id {task.id!r}"
            )
        return str(seed)

    @staticmethod
    def _sidecar(seed: str, calc: Mapping[str, Any], call: Any) -> dict[str, Any]:
        path = calc.get("sidecar_used_path")
        if path and Path(path).is_file():
            with open(path) as f:
                sidecar = json.load(f)
        else:
            from tau2.domains.calc.environment import get_sidecar

            sidecar = get_sidecar(seed, call=call)
        got = (sidecar.get("calcworld") or {}).get("seed")
        if got != seed:
            raise ValueError(f"sidecar is for seed {got!r}, episode seed is {seed!r}")
        return sidecar

    @staticmethod
    def _verified_gold(
        seed: str, sidecar: Mapping[str, Any], rec: Mapping[str, Any]
    ) -> tuple[Path, str]:
        exp = sidecar["evaluator"]["expected"]
        gold = Path(exp["path"])
        if exp.get("type") != "local_file" or not gold.is_absolute():
            raise ValueError(f"gold path must be an absolute local_file, got {exp!r}")
        if not gold.is_file():
            raise FileNotFoundError(f"gold file missing: {gold}")
        sha = _sha256_file(gold)
        pins = {
            "seeds.json": rec.get("gold_sha256"),
            "sidecar": sidecar.get("calcworld", {}).get("gold_sha256"),
        }
        bad = [k for k, v in pins.items() if v != sha]
        if bad:
            raise ValueError(
                f"gold sha256 {sha} differs from the pin in {', '.join(bad)} (seed {seed})"
            )
        return gold, sha

    @classmethod
    def _grader(cls, calc: Mapping[str, Any]) -> tuple[Any, str, Any]:
        """The grader shim: an injected one, the shared OSWorld-venv shim, or (manual clock only) the
 in-process fallback."""
        if cls._grader_override is not None:
            kind = (
                getattr(cls._grader_override, "grader_env", None) or GRADER_ENV_OSWORLD
            )
            return cls._grader_override, kind, None
        from tau2.domains.calc.config import load_calc_config, reload_calc_config

        prov = calc.get("config_provenance") or {}
        cfg = reload_calc_config(prov) if prov.get("call") else load_calc_config(None, tuple(prov.get("overrides") or ()))
        python_problem: Optional[str] = None
        try:
            python = cfg.osworld_python()
            if not Path(python).exists():
                python_problem = f"OSWorld python {python} does not exist"
        except CalcError as exc:
            python_problem = str(exc)
        if python_problem is None:
            return shared_shim(cfg), GRADER_ENV_OSWORLD, cfg
        if cfg.calc.run.clock == "manual":
            logger.warning(
                f"grading in process (offline fallback, run.clock manual): {python_problem}"
            )
            return (
                InProcessOSWorldShim(osworld_root=cfg.osworld_root()),
                GRADER_ENV_IN_PROCESS,
                cfg,
            )
        raise CalcError(
            f"no OSWorld grader: {python_problem} (the in-process fallback needs run.clock manual)"
        )

    # ------------------------------------------------------------------ RewardInfo
    @classmethod
    def _reward_info(
        cls,
        *,
        task: Task,
        seed: Optional[str],
        sidecar: Optional[Mapping[str, Any]],
        seed_rec: Optional[Mapping[str, Any]],
        gold: Optional[Path],
        gold_sha: Optional[str],
        result: MaterialisedResult,
        sha_pre: Optional[str],
        report: Optional[GradeReport],
        grader_kind: Optional[str],
        cfg: Any,
        problems: list[str],
        scored: bool,
        termination_reason: Optional[TerminationReason],
    ) -> RewardInfo:
        cw = (sidecar or {}).get("calcworld", {})
        rule_ids = list(cw.get("rule_ids") or [])
        rules_spec = list(
            ((sidecar or {}).get("evaluator") or {}).get("options", {}).get("rules")
            or []
        )
        official = report.official if report is not None else None
        if report is not None and report.rules:
            rules = [dict(r) for r in report.rules]
        else:
            # missing grade: every rule present, every score None (HARNESS Section 16)
            rules = [
                {
                    "index": i,
                    "id": rule_ids[i] if i < len(rule_ids) else f"R{i}",
                    "type": r.get("type"),
                    "score": None,
                    "exception": None,
                }
                for i, r in enumerate(rules_spec)
            ]
        scores = [r.get("score") for r in rules]
        partial_mean = (
            sum(scores) / len(scores)
            if scores and all(s is not None for s in scores)
            else None
        )
        diagnostics = (
            dict(report.diagnostics)
            if report is not None and report.diagnostics
            else None
        )
        subgoals_failed = (
            sorted(
                k
                for k, v in diagnostics.items()
                if isinstance(v, Mapping) and v.get("pass") is False
            )
            if diagnostics is not None
            else None
        )
        exception = (
            "; ".join(problems)
            if problems
            else (report.exception if report is not None else None)
        )
        reward = float(official) if (scored and official is not None) else 0.0

        versions = dict(report.versions) if report is not None else {}
        grader_env: dict[str, Any] = {
            "kind": report.grader_env if report is not None else grader_kind
        }
        grader_env.update({k: versions.get(k) for k in _GRADER_VERSION_KEYS})
        pinned = cfg.calc.osworld.commit if cfg is not None else None
        grader_env["expected_osworld_commit"] = pinned
        got_commit = versions.get("osworld_commit")
        grader_env["osworld_commit_matches"] = (
            bool(got_commit and pinned and str(got_commit).startswith(str(pinned)))
            if (got_commit and pinned)
            else None
        )

        env_assertions = cls._env_assertions(task, scores)
        info: dict[str, Any] = {
            "evaluator": EVALUATOR_VERSION,
            "seed": seed,
            "official": {
                "score": official,
                "exception": report.exception if report is not None else None,
            },
            "rules": rules,
            "partial_mean": partial_mean,
            "diagnostics": diagnostics,
            "diagnostics_exception": report.diagnostics_exception
            if report is not None
            else None,
            "subgoals_failed": subgoals_failed,
            "exception": exception,
            "scored_termination": scored,
            "termination_reason": termination_reason.value
            if termination_reason is not None
            else None,
            "excluded": not scored,
            "reward": reward,
            "grader_env": grader_env,
            "grader_versions": versions,
            "input_sha256": (seed_rec or {}).get("input_sha256"),
            "pre_postconfig_sha256": sha_pre,
            "result_sha256": result.sha256,
            "result_source": result.source,
            "gold_sha256": gold_sha,
            "gold_path": str(gold) if gold is not None else None,
            "sidecar_source": cw.get("sidecar_source"),
        }
        return RewardInfo(
            reward=reward,
            env_assertions=env_assertions,
            reward_basis=[RewardType.ENV_ASSERTION],
            reward_breakdown={RewardType.ENV_ASSERTION: reward},
            info=info,
        )

    @staticmethod
    def _env_assertions(
        task: Task, scores: list[Optional[float]]
    ) -> Optional[list[EnvAssertionCheck]]:
        """``RewardInfo.env_assertions`` mirror R0 to R3 of the task entry (``osworld_rule`` with
 ``rule_index``); a missing score is never met."""
        crit = task.evaluation_criteria
        if crit is None or not crit.env_assertions:
            return None
        out = []
        for a in crit.env_assertions:
            idx = (
                (a.arguments or {}).get("rule_index")
                if a.func_name == "osworld_rule"
                else None
            )
            score = (
                scores[idx] if isinstance(idx, int) and 0 <= idx < len(scores) else None
            )
            met = score is not None and (score == 1.0) == bool(a.assert_value)
            out.append(
                EnvAssertionCheck(env_assertion=a, met=met, reward=1.0 if met else 0.0)
            )
        return out


def _pre_path_kw(grader: Any, calc: Mapping[str, Any]) -> dict[str, Any]:
    """``pre_path`` for graders that compare saves by content (CF4); older graders get nothing."""
    import inspect

    p = calc.get("pre_postconfig_path")
    if not p or not Path(p).exists():
        return {}
    try:
        params = inspect.signature(grader.evaluate).parameters
    except (TypeError, ValueError):
        return {}
    return {"pre_path": Path(p)} if "pre_path" in params else {}
