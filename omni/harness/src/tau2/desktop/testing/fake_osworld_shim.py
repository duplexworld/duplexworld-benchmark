# FakeOSWorldShim, the C-36 shim interface over FakeCalcVM with the real compare_table for grading (C-2)
"""``FakeOSWorldShim`` (harness C-2, C-36 interface).

- ``start`` returns ``{ok, pid}`` without a VM boot.
- ``reset(sidecar_path)`` reads the absolute sidecar, loads the file its ``upload_file`` step puts at
 ``calcworld.file`` (``fixtures/inputs/Orders_<seed>.xlsx``) into ``FakeCalcVM``, uploads the helper
 scripts, and returns a ``ResetReport`` with ``setup_ok`` and ``marker_absent`` true and the fake VM's
 URL, so ``VMLease`` passes P2 with the reset marker check on.
- ``evaluate(...)`` grades with OSWorld's unmodified ``compare_table``: through the real shim script in
 OSWorld's own venv when that python exists (``grader_env: osworld_venv``), else in this process
 through ``InProcessOSWorldShim`` (``grader_env: in_process``, offline tests only, C-21).
- ``stop`` is idempotent.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from tau2.domains.calc.osworld_shim import (
    DEFAULT_SHIM_SCRIPT,
    GRADER_ENV_IN_PROCESS,
    GRADER_ENV_OSWORLD,
    GradeReport,
    InProcessOSWorldShim,
    OSWorldShim,
    OSWorldShimError,
    ResetReport,
    ShimTimeouts,
)
from tau2.worlds.world import HARNESS_ROOT

from .fake_calc_vm import FakeCalcVM

__all__ = ["FakeOSWorldShim", "default_osworld_python", "default_osworld_root"]

_DEFAULT_OSWORLD_PYTHON = Path("var/envs/osworld-calc/bin/python")


def default_osworld_root() -> Path:
    """``third_party/OSWorld`` in the harness repo (OSWorld at the pinned commit)."""
    env = os.environ.get("CALC_OSWORLD_ROOT") or os.environ.get("OSWORLD_ROOT")
    return Path(env) if env else HARNESS_ROOT / "third_party" / "OSWorld"


def default_osworld_python() -> Optional[Path]:
    """OSWorld's own venv python, or None when it is not installed here."""
    env = os.environ.get("CALC_OSWORLD_PYTHON")
    for cand in (Path(env) if env else None, _DEFAULT_OSWORLD_PYTHON):
        if cand is not None and cand.exists():
            return cand
    return None


class FakeOSWorldShim:
    """The C-36 shim interface over a ``FakeCalcVM`` (see the module docstring).

 Args:
 vm: the fake VM the reset loads.
 osworld_root: OSWorld checkout for grading.
 osworld_python: OSWorld's venv python; None grades in process.
 marker_check: what ``reset`` reports for the RV7 A-24 marker check.
 """

    def __init__(
        self,
        vm: FakeCalcVM,
        *,
        osworld_root: Optional[Path] = None,
        osworld_python: Optional[Path] = None,
        marker_check: bool = True,
    ) -> None:
        self.vm = vm
        self.osworld_root = Path(osworld_root) if osworld_root is not None else default_osworld_root()
        self.osworld_python = osworld_python
        self.marker_check = marker_check
        self.started = False
        self.stopped = 0
        self.resets: list[str] = []
        self.evaluations: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._grader: Any = None
        self.fail_reset: Optional[str] = None

    @property
    def grader_env(self) -> str:
        return GRADER_ENV_OSWORLD if self.osworld_python is not None else GRADER_ENV_IN_PROCESS

    @property
    def pid(self) -> Optional[int]:
        return os.getpid() if self.started else None

    @property
    def running(self) -> bool:
        return self.started

    def start(self) -> Mapping[str, Any]:
        self.started = True
        return {"ok": True, "pid": os.getpid(), "host": "127.0.0.1", "port": 5000, "base_url": self.vm.base_url}

    def reset(self, sidecar_path_abs: str) -> ResetReport:
        if self.fail_reset is not None:
            raise OSWorldShimError(self.fail_reset, cmd="reset")
        if not self.started:
            self.start()
        path = Path(sidecar_path_abs)
        sidecar = json.loads(path.read_text())
        cw = sidecar.get("calcworld") or {}
        target = str(cw.get("file"))
        uploads: dict[str, bytes] = {}
        for step in sidecar.get("config") or []:
            if step.get("type") != "upload_file":
                continue
            for f in (step.get("parameters") or {}).get("files") or []:
                local = Path(f["local_path"])
                if not local.is_absolute():
                    raise OSWorldShimError(f"relative local_path in the sidecar: {local}", cmd="reset")
                uploads[str(f["path"])] = local.read_bytes()
        if target not in uploads:
            raise OSWorldShimError(f"the sidecar uploads nothing to {target}", cmd="reset")
        self.vm.file_path = target
        self.vm.reset(uploads.pop(target), extra_files=uploads)
        self.resets.append(str(path))
        return ResetReport(
            base_url=self.vm.base_url,
            host="127.0.0.1",
            port=5000,
            t_reset_s=0.0,
            setup_ok=True,
            marker_absent=True if self.marker_check else None,
            shim_log="FakeOSWorldShim: FakeCalcVM loaded the sidecar's upload",
            marker_checked=self.marker_check,
            marker_written=self.marker_check,
            marker_error=None,
            reset_skipped=False,
            provider="fake",
            sidecar_path=str(path),
        )

    def _real_grader(self) -> Any:
        with self._lock:
            if self._grader is None:
                if self.osworld_python is not None:
                    self._grader = OSWorldShim(
                        python=self.osworld_python,
                        script=DEFAULT_SHIM_SCRIPT,
                        timeouts=ShimTimeouts(start_s=600.0, reset_s=600.0, evaluate_s=120.0),
                        osworld_root=self.osworld_root,
                    )
                else:
                    self._grader = InProcessOSWorldShim(osworld_root=self.osworld_root)
            return self._grader

    def evaluate(
        self,
        result: Path,
        expected: Path,
        rules: Sequence[Mapping[str, Any]],
        seed: str,
        sha_pre: Optional[str],
        sha_post: Optional[str],
        *,
        diagnostics_path: Optional[Path] = None,
        seed_record: Optional[Mapping[str, Any]] = None,
        rule_ids: Optional[Sequence[str]] = None,
    ) -> GradeReport:
        report = self._real_grader().evaluate(
            result,
            expected,
            rules,
            seed,
            sha_pre,
            sha_post,
            diagnostics_path=diagnostics_path,
            seed_record=seed_record,
            rule_ids=rule_ids,
        )
        self.evaluations.append({"result": str(result), "seed": seed, "official": report.official})
        return report

    def stop(self) -> None:
        self.stopped += 1
        self.started = False

    def close(self) -> None:
        """Stop the grader subprocess (end of the test)."""
        with self._lock:
            g, self._grader = self._grader, None
        if g is not None and hasattr(g, "stop"):
            try:
                g.stop()
            except Exception:  # noqa: BLE001 - teardown
                pass
