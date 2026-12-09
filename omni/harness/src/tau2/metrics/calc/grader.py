# bridge to OSWorld's unmodified compare_table for M1, M1a and M2 (METRICS 4.1, 4.2)
"""Grading of result files with OSWorld's own ``compare_table`` (``TBL:281``, unmodified).

OSWorld's evaluator needs its own venv (``formulas`` and friends are not tau2 dependencies), so the
default ``SubprocessCompareTable`` runs ``_compare_table_child.py`` with OSWorld's python, the route of
harness C-21 ("unmodified compare_table in OSWorld's own venv via a subprocess shim").
``InProcessCompareTable`` imports it into this process, as the reference scorer does; use it only in an
interpreter that has OSWorld's dependencies.

A ``Grader`` scores a batch of ``(result, expected)`` pairs against one rule list and returns, per pair,
the official score, the per-rule vector (an exception scores 0) and the official exception name.
"""

import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol, Sequence, Union, runtime_checkable

from loguru import logger

from tau2.worlds import HARNESS_ROOT
from tau2.metrics.calc.errors import GraderError

PathLike = Union[str, Path]
CHILD_SCRIPT = Path(__file__).with_name("_compare_table_child.py")
DEFAULT_OSWORLD_ROOT = HARNESS_ROOT / "third_party" / "OSWorld"
DEFAULT_TIMEOUT_S = 120.0  # calc_pilot.yaml osworld.evaluate_timeout_s


@dataclass(frozen=True)
class GradeResult:
    official: float
    per_rule: tuple[int, ...]
    exception: Optional[str]


@runtime_checkable
class Grader(Protocol):
    """Scores result files with OSWorld's ``compare_table`` (or a scripted stand-in in tests)."""

    @property
    def grader_id(self) -> str: ...

    def grade(
        self, pairs: Sequence[tuple[PathLike, PathLike]], rules: Sequence[dict]
    ) -> list[GradeResult]: ...


class SubprocessCompareTable:
    """``compare_table`` in OSWorld's own interpreter (one child process per ``grade`` call)."""

    def __init__(
        self,
        osworld_root: PathLike = DEFAULT_OSWORLD_ROOT,
        python: PathLike = sys.executable,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ):
        self.osworld_root = Path(osworld_root).resolve()
        self.python = str(python)
        self.timeout_s = float(timeout_s)
        self.table_py_sha256: Optional[str] = None
        if not (
            self.osworld_root / "desktop_env" / "evaluators" / "metrics" / "table.py"
        ).exists():
            raise GraderError(
                f"no OSWorld checkout with desktop_env/evaluators/metrics/table.py at {self.osworld_root}"
            )

    @property
    def grader_id(self) -> str:
        return "osworld.compare_table:subprocess"

    def grade(
        self, pairs: Sequence[tuple[PathLike, PathLike]], rules: Sequence[dict]
    ) -> list[GradeResult]:
        req = {
            "osworld_root": str(self.osworld_root),
            "requests": [
                {"result": str(r), "expected": str(e), "rules": list(rules)}
                for r, e in pairs
            ],
        }
        try:
            proc = subprocess.run(
                [self.python, "-s", "-I", str(CHILD_SCRIPT)],
                input=json.dumps(req),
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                env={
                    k: v
                    for k, v in os.environ.items()
                    if k in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")
                },
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GraderError(f"compare_table child failed to run: {e}") from e
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip().splitlines()[-5:]
            raise GraderError(
                f"compare_table child exited {proc.returncode}: {' | '.join(tail)}"
            )
        try:
            out = json.loads(proc.stdout)
        except ValueError as e:
            raise GraderError(
                f"compare_table child wrote no JSON: {proc.stdout[:200]!r}"
            ) from e
        self.table_py_sha256 = out.get("table_py_sha256")
        return [
            GradeResult(
                float(r["official"]),
                tuple(int(x) for x in r["per_rule"]),
                r["exception"],
            )
            for r in out["results"]
        ]


class InProcessCompareTable:
    """``compare_table`` imported into this interpreter through the reference's namespace stubs."""

    def __init__(self, osworld_root: PathLike = DEFAULT_OSWORLD_ROOT):
        self.osworld_root = Path(osworld_root).resolve()
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "tau2_calc_compare_table_child", CHILD_SCRIPT
        )
        if spec is None or spec.loader is None:
            raise GraderError(f"cannot load {CHILD_SCRIPT}")
        self._child = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self._child)
        previous = logging.root.manager.disable
        try:
            self._ct = self._child.import_compare_table(str(self.osworld_root))
        except Exception as e:  # noqa: BLE001 (any import failure means this interpreter cannot grade)
            raise GraderError(
                f"cannot import compare_table in this interpreter: {type(e).__name__}: {e}"
            ) from e
        finally:
            logging.disable(
                previous
            )  # the reference disables logging globally; restore it here

    @property
    def grader_id(self) -> str:
        return "osworld.compare_table:in_process"

    def grade(
        self, pairs: Sequence[tuple[PathLike, PathLike]], rules: Sequence[dict]
    ) -> list[GradeResult]:
        previous = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            out = [
                self._child.score_file(self._ct, str(r), str(e), list(rules))
                for r, e in pairs
            ]
        finally:
            logging.disable(previous)
        return [
            GradeResult(float(r["official"]), tuple(r["per_rule"]), r["exception"])
            for r in out
        ]


def make_grader(
    osworld_root: Optional[PathLike] = None,
    python: Optional[PathLike] = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> Grader:
    """Resolve a grader: explicit arguments, then ``$CALC_OSWORLD_ROOT``/``$OSWORLD_ROOT`` and
 ``$CALC_OSWORLD_PYTHON``, then ``<repo>/third_party/OSWorld`` with ``<root>/.venv/bin/python`` if present.
 Without an OSWorld python the in-process import is tried.
 """
    root = (
        osworld_root
        or os.environ.get("CALC_OSWORLD_ROOT")
        or os.environ.get("OSWORLD_ROOT")
        or DEFAULT_OSWORLD_ROOT
    )
    py = python or os.environ.get("CALC_OSWORLD_PYTHON")
    if py is None:
        venv_py = Path(root) / ".venv" / "bin" / "python"
        py = str(venv_py) if venv_py.exists() else None
    if py is not None:
        logger.debug(f"compare_table via subprocess {py} on {root}")
        return SubprocessCompareTable(root, py, timeout_s)
    logger.debug(f"compare_table in process on {root}")
    return InProcessCompareTable(root)
