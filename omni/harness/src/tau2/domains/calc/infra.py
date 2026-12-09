# CLI-runnable V4 infra check through the shim, no paid calls (harness C-25, C-27; M6)
"""``python -m tau2.domains.calc.infra``: the InfraGate on a real VM, outside any episode.

Build order M6 and the C-25 command list run this before the first live episode::

 python -m tau2.domains.calc.infra --world <name or path> [--scenario ID] [--set NAME=VALUE] [--out infra_gate.json]

It resets the VM through the OSWorld shim with the scenario's seed sidecar (P2), starts the lane, the reader
workers and the capturer (P3, primes the infobar when that is the backend), runs ``InfraGate.run`` (P4:
VM checks through the capturer, the window ``vm.window_match`` non-strict, cursor in frame, the notify check
with a real show and close inside the ``vm_notes.json`` mask, ring floor), then tears everything down.
No probe is passed, so nothing billed is called (Gemini setup latency, Luna ping and TTS first audio
are recorded as skipped). Exit codes: 0 the gate passed, 3 it failed or the stack could not be built
(``PRELOOP_EXIT_CODE``), 2 a usage or config error.

The concrete VM stack (``VMLease``, ``OSWorldHTTPVMClient``, ``InputLane``, ``VMReader``,
``ScreenCapturer``, ``FrameRing``, ``GeometryService``) is built by the calc builder:
``tau2.runner.build_calc.build_infra_stack(cfg, *, seed) -> InfraStack``. ``run_infra`` takes any
factory with that shape, which is how the tests run it on fakes.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from loguru import logger

from tau2.domains.calc.apparatus import Apparatus
from tau2.domains.calc.errors import (
    PRELOOP_EXIT_CODE,
    CalcConfigError,
    CalcError,
    CalcTaskError,
)
from tau2.domains.calc.gates import InfraGate, InfraReport

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig
    from tau2.domains.calc.interfaces import (
        EventSink,
        FrameRing,
        GeometryService,
        InputLane,
        ResetReport,
        ScreenCapturer,
        VMClient,
        VMLease,
        VMReader,
    )

__all__ = [
    "InfraStack",
    "InfraUnavailable",
    "StackFactory",
    "default_stack_factory",
    "run_infra",
    "main",
    "TEARDOWN_TIMEOUT_S",
]

# C-19 joins every worker with a 2 s bound
TEARDOWN_TIMEOUT_S = 2.0


class InfraUnavailable(CalcError, RuntimeError):
    """The concrete VM stack for the infra check cannot be built in this checkout."""


@dataclass
class InfraStack:
    """The components the infra check drives; satisfies ``gates.InfraGateRuntime`` once reset.

 Built by ``tau2.runner.build_calc.build_infra_stack(cfg, *, seed)`` (no thread started and no
 socket opened at build, as in BUILD B2 to B4); ``run_infra`` resets, starts and tears it down.
 """

    cfg: CalcConfig
    lease: VMLease
    vm: VMClient
    lane: InputLane
    reader: VMReader
    capturer: ScreenCapturer
    ring: FrameRing
    geometry: GeometryService
    apparatus: Apparatus
    clock: Any
    sink: Optional[EventSink] = None
    sidecar: Optional[dict[str, Any]] = None
    reset_report: Optional[ResetReport] = None
    # slice 9: a scenario task's start is built by the world's setup hook after the reset
    scenario_task: bool = False
    setup_report: Optional[dict[str, Any]] = None


StackFactory = Callable[["CalcConfig", str], InfraStack]


def default_stack_factory(cfg: CalcConfig, seed: str) -> InfraStack:
    """Build the real stack through ``tau2.runner.build_calc.build_infra_stack``.

 Raises:
 InfraUnavailable: the builder module or its ``build_infra_stack`` is not present.
 """
    try:
        from tau2.runner import (
            build_calc,  # the builder package owns the concrete wiring (C-25)
        )
    except ImportError as e:
        raise InfraUnavailable(
            f"tau2.runner.build_calc is not importable ({e}); the infra check needs "
            "build_infra_stack(cfg, *, seed) from the calc builder"
        ) from e
    fn = getattr(build_calc, "build_infra_stack", None)
    if fn is None:
        raise InfraUnavailable(
            "tau2.runner.build_calc has no build_infra_stack(cfg, *, seed); the infra check cannot "
            "build the VM stack"
        )
    return fn(cfg, seed=seed)


def _quietly(what: str, fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception as e:  # teardown must reach every component
        logger.warning(f"infra teardown: {what} failed: {type(e).__name__}: {e}")


def _world_setup(cfg: CalcConfig, base_url: str) -> dict[str, Any]:
    """``desktop.scenario_tasks.setup`` on the reset VM; a failed setup is a failed stack (exit 3)."""
    import copy

    hook = cfg.call.scenario_task_hook("setup")
    if hook is None:
        raise CalcTaskError("a scenario task needs desktop.scenario_tasks.setup")
    rep = dict(hook(copy.deepcopy(cfg.call.scenario_doc), str(base_url)) or {})
    logger.info(f"infra: world setup ok={rep.get('ok')} in {rep.get('s')} s, image {rep.get('image')}")
    if not rep.get("ok"):
        failed = [k for k, v in (rep.get("steps") or {}).items() if isinstance(v, dict) and not v.get("ok")]
        raise CalcTaskError(f"world setup failed at {failed}: {json.dumps(rep.get('steps'), default=str)[:1500]}")
    return rep


def run_infra(
    cfg: CalcConfig,
    *,
    seed: str,
    stack_factory: StackFactory = default_stack_factory,
    gate: Optional[InfraGate] = None,
) -> InfraReport:
    """Reset, start, gate and tear down one VM for ``seed`` (no paid call).

 Raises:
 InfraUnavailable: the stack cannot be built.
 SidecarError, CalcTaskError: the seed or its sidecar fails its checks.
 """
    from tau2.domains.calc.environment import get_sidecar

    sidecar = get_sidecar(seed, call=cfg.call)
    sidecar_path = sidecar["calcworld"]["sidecar_source"]
    # the lease takes the loaded sidecar (absolute paths), as a call's B1 writes sidecar_used.json; the
    # file on disk keeps world-relative upload paths, which the lease refuses
    # (only for a world with its own VM-side ops; calc_ops worlds pass the file as before)
    if callable(getattr(cfg.call, "app_ops", None)) and cfg.call.app_ops() is not None:
        import json as _json
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix="_sidecar_used.json", delete=False) as f:
            _json.dump(sidecar, f)
            sidecar_path = f.name
    stack = stack_factory(cfg, seed)
    if stack.sidecar is None:
        stack.sidecar = sidecar
    started: list[tuple[str, Callable[[], Any]]] = []
    try:
        stack.reset_report = stack.lease.reset(sidecar_path)
        logger.info(
            f"infra: VM reset for {seed} at {stack.reset_report.base_url} "
            f"(setup_ok={stack.reset_report.setup_ok}, marker_absent={stack.reset_report.marker_absent})"
        )
        stack.vm.bind(stack.reset_report.base_url)
        if (stack.sidecar.get("calcworld") or {}).get("scenario_task"):
            # slice 9: the world builds the scenario's start, as a call's P2 does
            stack.scenario_task = True
            stack.setup_report = _world_setup(cfg, stack.reset_report.base_url)
        stack.lane.start()
        started.append(("lane", lambda: stack.lane.close(TEARDOWN_TIMEOUT_S)))
        stack.reader.start()
        started.append(("reader", lambda: stack.reader.close(TEARDOWN_TIMEOUT_S)))
        stack.capturer.start()
        started.append(("capturer", stack.capturer.stop))
        prime = stack.apparatus.prime()
        if prime is not None and not stack.apparatus.wait_terminal(
            prime, cfg.calc.vm.timeouts.execute_s
        ):
            logger.warning(
                "infra: the infobar prime did not finish; the gate will prime again"
            )
        return (gate or InfraGate(cfg)).run(stack.vm, stack)
    finally:
        _quietly(
            "notification close", lambda: stack.apparatus.close_notification("quiesce")
        )
        for name, stop in reversed(started):
            _quietly(name, stop)
        _quietly("lease release", stack.lease.release)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m tau2.domains.calc.infra",
        description="Run the InfraGate (C-27) of a desktop-VM world on a VM reset through the OSWorld shim. "
        "No paid call is made.",
    )
    ap.add_argument("--world", required=True, help="a world name under the worlds folder, or a world folder")
    ap.add_argument("--scenario", default=None, help="the scenario whose seed resets the VM (default: the pilot)")
    ap.add_argument("--set", dest="world_set", action="append", default=[], metavar="NAME=VALUE",
                    help="override one of the world's settings, repeatable")
    ap.add_argument(
        "--calc-set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="dotted override under calc:, repeatable",
    )
    ap.add_argument(
        "--out", default=None, help="write infra_gate.json here (default: print it)"
    )
    return ap


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    stack_factory: StackFactory = default_stack_factory,
) -> int:
    """CLI entry point; returns the process exit code (0 pass, 3 fail, 2 usage or config error)."""
    from tau2.desktop.call import activate_call, open_call
    from tau2.domains.calc.config import load_calc_config
    from tau2.worlds import WorldError

    args = _parser().parse_args(argv)
    try:
        world_call = open_call(args.world)
        call = open_call(world_call.world, args.scenario or world_call.desktop_value("pilot_scenario"), args.world_set)
        activate_call(call)
        cfg = load_calc_config(call, args.calc_set)
    except (CalcConfigError, WorldError) as e:
        print(f"calc infra: config error: {e}", file=sys.stderr)
        return 2
    seed = call.seed
    try:
        report = run_infra(cfg, seed=seed, stack_factory=stack_factory)
    except (InfraUnavailable, CalcTaskError, CalcError) as e:
        print(f"calc infra: {type(e).__name__}: {e}", file=sys.stderr)
        return PRELOOP_EXIT_CODE
    text = json.dumps(report.to_json(), indent=1, sort_keys=True, default=str)
    if args.out:
        Path(args.out).write_text(text + "\n")
        print(f"calc infra: infra_gate.json written to {args.out}", file=sys.stderr)
    else:
        print(text)
    if report.ok:
        print("calc infra: gate passed", file=sys.stderr)
        return 0
    print("calc infra: gate FAILED: " + ", ".join(report.failed), file=sys.stderr)
    return PRELOOP_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
