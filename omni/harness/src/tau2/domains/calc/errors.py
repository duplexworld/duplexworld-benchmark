# calc exception types and the fatal stage and status vocabulary (C-8, C-19, C-23, C-24, C-26)
"""Exceptions shared by the calc packages.

- ``CalcPreloopError`` (harness C-19): raised by ``CalcFullDuplexOrchestrator.run`` when
 ``initialize`` fails; carries ``.stage`` (the step that failed) and ``.status`` (what
 ``run_meta.json`` records). BAT maps it to exit code 3 (Section 3.0 row 19).
- ``SidecarError`` (C-8, ``task/load_sidecar.py``): a sidecar failed its path, sha or seed checks; fatal
 at build step B1 with status ``infra_gate_failed``.
- ``CalcConfigError`` (C-24): an unknown key, a bad value, a failed cross-field check or a CLI
 disagreement in the calc config. The spec says "unknown keys are an error" without naming a type.
- ``CalcTaskError`` (C-23): a bare or unknown calc task id, or an unknown split. Same: type named here.
- ``HarnessRequestError`` (USER_SIM 3.4) lives in ``tau2.orchestrator.calc_types`` because that module
 may import nothing from tau2; it is re-exported here.

Stage names (C-19 and harness Section 2.1): ``B1``.. ``B12`` are the BUILD steps, ``P1``.. ``P8`` the
PRE-LOOP steps (``self._stage`` names the step), ``loop`` the in-loop cleanup path
(``runtime.abort("loop", None)``).
"""

from typing import Final, Literal, Optional, get_args

from tau2.orchestrator.calc_types import HarnessRequestError

__all__ = [
    "BUILD_STAGES",
    "PRELOOP_STAGES",
    "LOOP_STAGE",
    "FATAL_STAGES",
    "RUN_STATUSES",
    "ABORT_STATUSES",
    "PRELOOP_EXIT_CODE",
    "FatalStage",
    "RunStatus",
    "AbortStatus",
    "CalcError",
    "CalcPreloopError",
    "SidecarError",
    "CalcConfigError",
    "CalcTaskError",
    "HarnessRequestError",
]

FatalStage = Literal[
    "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B9", "B10", "B11", "B12",
    "P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8",
    "loop",
]  # fmt: skip
BUILD_STAGES: Final[tuple[str, ...]] = tuple(f"B{i}" for i in range(1, 13))
PRELOOP_STAGES: Final[tuple[str, ...]] = tuple(f"P{i}" for i in range(1, 9))
LOOP_STAGE: Final[str] = "loop"
FATAL_STAGES: Final[tuple[str, ...]] = BUILD_STAGES + PRELOOP_STAGES + (LOOP_STAGE,)

# run_meta.json status values (C-26) and the subset runtime.abort may write (C-19)
RunStatus = Literal[
    "complete", "capped", "partial", "infra_gate_failed", "budget_refused"
]
AbortStatus = Literal["infra_gate_failed", "budget_refused", "partial"]
RUN_STATUSES: Final[tuple[str, ...]] = get_args(RunStatus)
ABORT_STATUSES: Final[tuple[str, ...]] = get_args(AbortStatus)

PRELOOP_EXIT_CODE: Final[int] = 3  # C-19, Section 3.0 row 19


class CalcError(Exception):
    """Base class of every calc-specific exception (one ``except`` for the domain)."""


class CalcPreloopError(CalcError, RuntimeError):
    """``initialize`` failed before the loop started (harness C-19, RV1 #5).

 Raised as ``raise CalcPreloopError(stage=self._stage, status=report.status) from e`` after the
 idempotent ``runtime.abort(stage, error)`` cleaned up. ``exit_code`` is 3 for every instance.

 Args:
 stage: one of ``FATAL_STAGES`` (``P1``.. ``P8`` from ``run``; build steps and ``loop`` for
 the same record written from other paths).
 status: one of ``ABORT_STATUSES``; ``infra_gate_failed`` unless the budget gate refused
 (``budget_refused``) or the loop had started (``partial``).
 detail: optional human-readable cause; the chained ``__cause__`` keeps the original exception.

 Raises:
 ValueError: on an unknown stage or status, so a typo cannot reach ``run_meta.json``.
 """

    exit_code: int = PRELOOP_EXIT_CODE

    def __init__(
        self,
        stage: str,
        status: str = "infra_gate_failed",
        detail: Optional[str] = None,
    ) -> None:
        if stage not in FATAL_STAGES:
            raise ValueError(
                f"unknown calc fatal stage {stage!r}; expected one of {FATAL_STAGES}"
            )
        if status not in ABORT_STATUSES:
            raise ValueError(
                f"unknown calc abort status {status!r}; expected one of {ABORT_STATUSES}"
            )
        self.stage: str = stage
        self.status: str = status
        self.detail: Optional[str] = detail
        message = f"calc pre-loop failure at stage {stage} (status {status})"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)

    # keep the keyword fields through pickling (multiprocessing runners)
    def __reduce__(self):
        return (type(self), (self.stage, self.status, self.detail))


class SidecarError(CalcError):
    """A sidecar failed to load: missing file, sha256 pin mismatch or seed field differing from
 the seed table (C-8, C-23; ``tau2.domains.calc.sidecar``). The message lists every problem."""


class CalcConfigError(CalcError, ValueError):
    """The calc config is invalid (C-24): unknown key at any level, bad value, failed cross-field
 check, bad ``--calc-set`` override, unset ``${NAME}``, or a disagreement with the CLI flags."""


class CalcTaskError(CalcError, ValueError):
    """A calc task id or split is not runnable (C-23): the bare ``calc_pilot_q3_orders`` id, an unknown
 seed suffix or an unknown split. The message lists the valid ids or splits."""
