# VMLease, one OSWorld VM per episode reset through the OSWorld shim (C-8, C-36)
"""``VMLease``: one VM per episode (harness C-8; RV7 A-6, A-24).

``VMLease.acquire(cfg)`` (build step B2) creates objects only: no subprocess, no socket, and never a
``desktop_env`` import in the tau2 process. ``reset(sidecar_path_abs)`` (pre-loop P2) resets the VM:

- ``vm.provider = docker``: through the OSWorld shim, which runs
 ``DesktopEnv(provider_name="docker", require_a11y_tree=False, os_type="Ubuntu",
 action_space="pyautogui").reset(task_config=sidecar)`` in OSWorld's own venv. The docker provider
 starts a new container per revert, so the base URL may change: bind the VMClient to
 ``report.base_url`` after every reset.
- ``vm.provider = urls``: the VMs already run and an operator resets them; the reset is skipped and
 only the marker is checked over HTTP (``release()`` writes it for the next episode's check).
- ``vm.provider = fake``: the offline stack injects its own shim (``FakeOSWorldShim``, C-2).

Any reset failure, a failed setup or a surviving marker raises ``CalcPreloopError(stage="P2",
status="infra_gate_failed")``: the episode never starts on a VM in an unknown state.

The sidecar handed to the shim is ``tau2.domains.calc.sidecar.load_sidecar(seed)`` (absolute paths, sha pins,
seed fields equal to seeds.json), written to ``<calc dir>/sidecar_used.json`` with
``write_sidecar_used``; its path is what ``reset`` takes.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import urlparse

from loguru import logger

from tau2.domains.calc.errors import CalcConfigError, CalcPreloopError
from tau2.domains.calc.osworld_shim import (
    OSWorldShim,
    OSWorldShimError,
    ResetReport,
    shared_shim,
)

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig
    from tau2.domains.calc.vm.client import OSWorldHTTPVMClient

__all__ = [
    "SIDECAR_USED_NAME",
    "RESET_STAGE",
    "sidecar_path_problems",
    "write_sidecar_used",
    "VMLease",
]

SIDECAR_USED_NAME = "sidecar_used.json"  # C-26: calc/sidecar_used.json (absolute paths)
RESET_STAGE = "P2"  # harness Section 2.1: the VM reset is pre-loop step P2


def sidecar_path_problems(sidecar: Mapping[str, Any]) -> list[str]:
    """Local paths DesktopEnv resolves against its CWD must be absolute (RV2 #5; RV7 A-6)."""
    problems: list[str] = []
    for step in sidecar.get("config", []) or []:
        if step.get("type") == "upload_file":
            for f in (step.get("parameters") or {}).get("files", []):
                p = f.get("local_path")
                if not isinstance(p, str) or not os.path.isabs(p):
                    problems.append(f"upload local_path not absolute: {p!r}")
    exp = (sidecar.get("evaluator") or {}).get("expected") or {}
    if exp.get("type") == "local_file":
        p = exp.get("path")
        if not isinstance(p, str) or not os.path.isabs(p):
            problems.append(f"evaluator.expected.path not absolute: {p!r}")
    return problems


def write_sidecar_used(sidecar: Mapping[str, Any], calc_dir: Path | str) -> Path:
    """Write the loaded sidecar to ``<calc_dir>/sidecar_used.json`` and return its absolute path.

 Raises:
 ValueError: a local path in the sidecar is relative (it was not loaded through load_sidecar).
 """
    problems = sidecar_path_problems(sidecar)
    if problems:
        raise ValueError(
            "sidecar has relative paths (load it with load_sidecar): "
            + "; ".join(problems)
        )
    calc_dir = Path(calc_dir)
    calc_dir.mkdir(parents=True, exist_ok=True)
    path = (calc_dir / SIDECAR_USED_NAME).resolve()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(sidecar, indent=1, ensure_ascii=True, sort_keys=True) + "\n"
    )
    os.replace(tmp, path)
    return path


class VMLease:
    """One VM per episode (C-8 ``VMLease``). Satisfies ``tau2.domains.calc.interfaces.VMLease``."""

    def __init__(
        self,
        cfg: CalcConfig,
        *,
        shim: Optional[OSWorldShim] = None,
        client: Optional[OSWorldHTTPVMClient] = None,
    ) -> None:
        self.cfg = cfg
        self.provider: str = cfg.calc.vm.provider
        self.marker_check: bool = bool(cfg.calc.osworld.reset_marker_check)
        self._shim = shim
        self._client = client
        self._lock = threading.Lock()
        self._released = False
        self.last_report: Optional[ResetReport] = None

    @classmethod
    def acquire(
        cls,
        cfg: CalcConfig,
        *,
        shim: Optional[OSWorldShim] = None,
        client: Optional[OSWorldHTTPVMClient] = None,
    ) -> VMLease:
        """Build the lease (B2). Starts nothing; resolves what the provider needs so a bad config fails
 here, not at P2.

 Raises:
 CalcConfigError: docker without a resolvable OSWorld python and shim script, urls without a
 URL, or fake without an injected shim.
 """
        provider = cfg.calc.vm.provider
        if provider == "docker" and shim is None:
            shim = shared_shim(cfg)
        elif provider == "urls":
            if not cfg.calc.vm.url_list:
                raise CalcConfigError("vm.provider urls needs vm.urls (CALC_VM_URLS)")
        elif provider == "fake" and shim is None:
            raise CalcConfigError(
                "vm.provider fake: the offline stack must inject its FakeOSWorldShim (C-2)"
            )
        return cls(cfg, shim=shim, client=client)

    @property
    def base_url(self) -> Optional[str]:
        return self.last_report.base_url if self.last_report is not None else None

    @property
    def shim(self) -> Optional[OSWorldShim]:
        return self._shim

    def _fatal(
        self, detail: str, cause: Optional[BaseException] = None
    ) -> CalcPreloopError:
        err = CalcPreloopError(RESET_STAGE, "infra_gate_failed", detail)
        if cause is not None:
            err.__cause__ = cause
        logger.error(f"VM reset failed: {detail}")
        return err

    def _http_client(self) -> OSWorldHTTPVMClient:
        if self._client is None:
            from tau2.domains.calc.vm.client import OSWorldHTTPVMClient

            self._client = OSWorldHTTPVMClient.from_config(self.cfg)
        return self._client

    # ------------------------------------------------------------------ reset (P2)
    def reset(self, sidecar_path_abs: str) -> ResetReport:
        """Reset the VM for this episode and return where it now listens.

 Raises:
 CalcPreloopError: stage P2, status infra_gate_failed, on a bad sidecar path, a shim failure,
 ``setup_ok`` false, or (with ``osworld.reset_marker_check``) a marker that survived or
 could not be checked.
 """
        with self._lock:
            if self._released:
                raise self._fatal(
                    "reset after release: acquire a new lease per episode"
                )
            path = str(sidecar_path_abs)
            if not os.path.isabs(path) or not os.path.isfile(path):
                raise self._fatal(
                    f"sidecar path must be an existing absolute file, got {path!r}"
                )
            try:
                with open(path) as f:
                    sidecar = json.load(f)
            except (OSError, ValueError) as exc:
                raise self._fatal(f"sidecar {path} unreadable: {exc}", exc) from exc
            problems = sidecar_path_problems(sidecar)
            if problems:
                raise self._fatal(f"sidecar {path}: " + "; ".join(problems))
            if self.provider == "urls":
                report = self._reset_urls(path)
            else:
                report = self._reset_shim(path)
            self.last_report = report
            logger.info(
                f"VM reset ({self.provider}): {report.base_url} in {report.t_reset_s:.1f} s, "
                f"setup_ok={report.setup_ok}, marker_absent={report.marker_absent}"
            )
            return report

    def _reset_shim(self, path: str) -> ResetReport:
        assert self._shim is not None
        try:
            report = self._shim.reset(path)
        except OSWorldShimError as exc:
            tail = exc.stderr_tail.strip().splitlines()[-5:]
            raise self._fatal(
                f"{exc}" + (" | " + " / ".join(tail) if tail else ""), exc
            ) from exc
        if not report.setup_ok:
            raise self._fatal(
                f"sidecar setup failed on the VM (DesktopEnv.reset); log:\n{report.shim_log[-2000:]}"
            )
        if self.marker_check and report.marker_absent is not True:
            why = (
                report.marker_error
                or "the marker written before the reset is still on the VM disk"
            )
            raise self._fatal(f"reset marker check failed (RV7 A-24): {why}")
        return report

    def _reset_urls(self, path: str) -> ResetReport:
        url = self.cfg.calc.vm.url_list[0]
        if len(self.cfg.calc.vm.url_list) > 1:
            logger.warning(
                f"vm.urls lists {len(self.cfg.calc.vm.url_list)} VMs; this process uses the first, {url}"
            )
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise self._fatal(f"vm.urls entry is not an http URL: {url!r}")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        t0 = time.monotonic()
        marker_absent: Optional[bool] = None
        marker_checked, marker_error = False, None
        if self.marker_check:
            client = self._http_client()
            client.bind(url)
            res = client.execute(
                client.compiler.reset_marker_check_argv(),
                mutating=False,
                timeout_s=client.timeouts.execute_s,
                json_reply=False,
            )
            if res.transport_error is None and res.vm_rc in (0, 1):
                marker_absent, marker_checked = res.vm_rc == 1, True
            else:
                marker_absent = False
                marker_error = f"marker check over HTTP failed: {res.error}"
            if not marker_absent:
                raise self._fatal(
                    "reset marker check failed (provider urls; RV7 A-24): "
                    + (
                        marker_error
                        or "the marker written at the last release is still there: the VM was not reset"
                    )
                )
        return ResetReport(
            base_url=url.rstrip("/"),
            host=parsed.hostname,
            port=port,
            t_reset_s=time.monotonic() - t0,
            setup_ok=True,
            marker_absent=marker_absent,
            shim_log="provider urls: reset skipped, the VM is reset by its operator (C-36)",
            marker_checked=marker_checked,
            marker_error=marker_error,
            reset_skipped=True,
            provider="urls",
            sidecar_path=path,
        )

    # ------------------------------------------------------------------ release
    def release(self) -> None:
        """Give the VM back. Idempotent. docker and fake: the shim closes the env and exits (the
 shared shim restarts lazily if the evaluator needs it later). urls: the marker is written so
 the next episode's reset can prove the operator reset the VM."""
        with self._lock:
            if self._released:
                return
            self._released = True
            if self.provider == "urls":
                if self.marker_check and self.last_report is not None:
                    try:
                        client = self._http_client()
                        res = client.execute(
                            client.compiler.reset_marker_write_argv(uuid.uuid4().hex),
                            mutating=False,
                            timeout_s=client.timeouts.execute_s,
                            json_reply=False,
                        )
                        if not res.ok:
                            logger.warning(
                                f"reset marker write at release failed: {res.error}"
                            )
                    except (
                        Exception
                    ) as exc:  # release must never raise; the next reset fails closed
                        logger.warning(f"reset marker write at release failed: {exc}")
                return
            if self._shim is not None:
                try:
                    self._shim.stop()
                except (
                    Exception
                ) as exc:  # release runs in finally blocks; never mask the run's error
                    logger.error(f"OSWorld shim stop at release failed: {exc}")
