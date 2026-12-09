# CalcActionCompiler, deterministic calc_ops requests and /execute argv for the VM (C-8)
"""Turn VM actions into the exact bytes the OSWorld VM server runs (harness C-8, README_VM Sections 1 to 5).

Every output is a pure function of the compiler's settings and the call's arguments: equal input gives
byte-identical output, and nothing here reads a clock, a random source or the environment.

- ``calc_op_code(op, args, lock_wait_s)`` is the ``/run_python`` code that embeds one calc_ops request
 with ``%r`` (README_VM 1.3), so ``true`` and ``null`` stay inside a Python string literal.
- Every ``/execute`` argv starts with ``["timeout", "-k", "0.5", str(execute_server_kill_s)]``, so the
 server-side process always exits before the client gives up (RV2 #2).
- Op names and argument names are the calc_ops 2.0 contract (``vm/calc_ops.py`` ``OPS`` and what each op
 reads); a request with any other op or argument name is refused here, before it reaches the VM.
- A world that names its own VM-side ops (``desktop.app_ops``, ``tau2.desktop.app_ops``) gets a compiler
 whose requests, ``/run_python`` code and argv are its own (``world_ops``); without it every output stays the
 calc_ops one, byte for byte.
"""

from __future__ import annotations

import json
import math
import posixpath
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Optional

if TYPE_CHECKING:
    from tau2.desktop.app_ops import WorldOps
    from tau2.domains.calc.config import CalcConfig

__all__ = [
    "CALC_OPS",
    "MUTATING_OPS",
    "VIEW_OPS",
    "READ_OPS",
    "OP_ARGS",
    "OP_REQUIRED_ARGS",
    "REQUEST_KEYS",
    "EXECUTE_KILL_AFTER_S",
    "SCROLL_AMOUNT",
    "RESET_MARKER_PATH",
    "XDOTOOL_STEP_S",
    "PostconfigStep",
    "CalcActionCompiler",
    "CHART_OPS",
    "CHART_MUTATING_OPS",
    "CHART_READ_OPS",
    "CHART_OP_ARGS",
    "CHART_REQUIRED_ARGS",
]

# calc_ops 2.0 op table (README_VM Section 2; vm/calc_ops.py OPS, MUTATING, VIEW)
MUTATING_OPS: frozenset[str] = frozenset(
    {
        "write_range",
        "fill_down",
        "sort_range",
        "add_sheet",
        "rename_sheet",
        "save_workbook",
    }
)
VIEW_OPS: frozenset[str] = frozenset({"show_sheet"})
READ_OPS: frozenset[str] = frozenset(
    {
        "read_cells",
        "get_view",
        "cell_to_screen",
        "cell_span_to_screen",
        "ui_rect",
        "state_snapshot",
        "heal",
        "ping",
    }
)
CALC_OPS: frozenset[str] = MUTATING_OPS | VIEW_OPS | READ_OPS

# The argument names each op reads (vm/calc_ops.py op functions). "graded" is read by run() for every
# mutating op (the state_after ranges); "wait_s" by the session for every op. A test re-derives this
# table from the calc_ops source, so it cannot drift from the VM side.
_COMMON_ARGS: frozenset[str] = frozenset({"wait_s"})
_MUTATING_COMMON: frozenset[str] = _COMMON_ARGS | {"graded"}
_CELL_TO_SCREEN_ARGS = frozenset(
    {"sheet", "range", "cell", "from", "to", "aim_x", "aim_y", "edges"}
)
OP_ARGS: Mapping[str, frozenset[str]] = {
    "write_range": _MUTATING_COMMON | {"sheet", "top_left", "tsv"},
    "fill_down": _MUTATING_COMMON | {"sheet", "range", "formula"},
    "sort_range": _MUTATING_COMMON
    | {"sheet", "range", "key_column", "order", "has_header"},
    "add_sheet": _MUTATING_COMMON | {"name"},
    "rename_sheet": _MUTATING_COMMON | {"old", "new"},
    "save_workbook": _MUTATING_COMMON,
    "show_sheet": _COMMON_ARGS | {"name"},
    "read_cells": _COMMON_ARGS | {"sheet", "range", "what"},
    "get_view": _COMMON_ARGS | {"pointer"},
    "cell_to_screen": _COMMON_ARGS | _CELL_TO_SCREEN_ARGS,
    "cell_span_to_screen": _COMMON_ARGS | _CELL_TO_SCREEN_ARGS,
    "ui_rect": _COMMON_ARGS | {"name"},
    "state_snapshot": _COMMON_ARGS,
    "heal": _COMMON_ARGS,
    "ping": _COMMON_ARGS,
}
# vm/calc_ops.py _REQUIRED: refused here so a missing argument never costs a VM round trip
OP_REQUIRED_ARGS: Mapping[str, tuple[str, ...]] = {
    "write_range": ("top_left", "tsv"),
    "fill_down": ("range", "formula"),
    "sort_range": ("range", "key_column"),
    "add_sheet": ("name",),
    "show_sheet": ("name",),
    "rename_sheet": ("old", "new"),
    "read_cells": ("range",),
    "ui_rect": ("name",),
}
# ComputerUseWorld chart ops: only the ComputerUseWorld calc_ops copy
# (a world's own calc_ops copy, calc_ops-2.1-sheets) has them, so they sit outside the 2.0 tables
# above and the compiler accepts them only when built with ``chart_ops=True``. A test re-derives these from
# that copy, as the 2.0 tables are re-derived from the spec bundle's.
CHART_MUTATING_OPS: frozenset[str] = frozenset(
    {
        "insert_chart",
        "set_chart_title",
        "set_chart_type",
        "set_series_color",
        "set_data_point_color",
        "set_axis_titles",
        "delete_chart",
    }
)
CHART_READ_OPS: frozenset[str] = frozenset({"list_charts"})
CHART_OPS: frozenset[str] = CHART_MUTATING_OPS | CHART_READ_OPS
CHART_OP_ARGS: Mapping[str, frozenset[str]] = {
    "insert_chart": _MUTATING_COMMON
    | {"sheet", "data_range", "chart_type", "anchor_cell", "title", "has_header",
       "series_in", "categories_range"},  # series in rows, labels from another row (OSWorld 0326d92d)
    "set_chart_title": _MUTATING_COMMON | {"sheet", "chart_name", "title"},
    "set_chart_type": _MUTATING_COMMON | {"sheet", "chart_name", "chart_type"},
    "set_series_color": _MUTATING_COMMON | {"sheet", "chart_name", "series", "color"},
    "set_data_point_color": _MUTATING_COMMON
    | {"sheet", "chart_name", "point", "color", "series"},
    "set_axis_titles": _MUTATING_COMMON | {"sheet", "chart_name", "x_title", "y_title"},
    "delete_chart": _MUTATING_COMMON | {"sheet", "chart_name"},
    "list_charts": _COMMON_ARGS | {"sheet"},
}
CHART_REQUIRED_ARGS: Mapping[str, tuple[str, ...]] = {
    "insert_chart": ("sheet", "data_range", "chart_type", "anchor_cell"),
    "set_chart_title": ("sheet", "chart_name", "title"),
    "set_chart_type": ("sheet", "chart_name", "chart_type"),
    "set_series_color": ("sheet", "chart_name", "series", "color"),
    "set_data_point_color": ("sheet", "chart_name", "point", "color"),
    "set_axis_titles": ("sheet", "chart_name"),
    "delete_chart": ("sheet", "chart_name"),
    "list_charts": ("sheet",),
}
# top-level request keys calc_ops.run reads (README_VM Section 2)
REQUEST_KEYS: tuple[str, ...] = ("op", "args", "target", "port", "lock_wait_s")

EXECUTE_KILL_AFTER_S = (
    0.5  # the "-k 0.5" of the C-8 prefix: SIGKILL half a second after SIGTERM
)
SCROLL_AMOUNT = 3  # USER_SIM 7.5: fixed by the compiler, never chosen by the user model
XDOTOOL_STEP_S = (
    0.02  # xdotool has no tween: a linear move is emitted as fixed 20 ms steps
)
# RV7 A-24: a file written before a reset must be gone after it (home is on the VM disk, not tmpfs)
RESET_MARKER_PATH = "/home/user/.calcworld_reset_marker"

PointerBackend = Literal["pyautogui", "xdotool"]
NotifyBackend = Literal["gdbus", "infobar"]
StepKind = Literal["activate_window", "sleep", "execute"]


@dataclass(frozen=True)
class PostconfigStep:
    """One sidecar ``evaluator.postconfig`` step, compiled for the lane (C-8, C-20 step 7).

 ``activate_window`` runs through ``VMClient.setup_activate_window``; ``sleep`` is a lane-side wait
 (never a VM call); ``execute`` carries the full prefixed argv for ``VMClient.execute``.
 """

    kind: StepKind
    window_name: Optional[str] = None
    strict: Optional[bool] = None
    seconds: Optional[float] = None
    argv: Optional[tuple[str, ...]] = None


def _world_ops_of(cfg: Any) -> Optional["WorldOps"]:
    """The call's own VM-side ops (``desktop.app_ops``), or None: calc_ops (ComputerUseWorld, and a
 config with no call). A world whose app_ops do not load fails here, closed."""
    from tau2.worlds import WorldError

    try:
        call = cfg.call
    except (AttributeError, WorldError):  # a config built without a call and none active: calc_ops
        return None
    app_ops = getattr(call, "app_ops", None)
    return app_ops() if callable(app_ops) else None


def _fmt_seconds(value: float) -> str:
    """Shortest round-trip text for a seconds value, stable across runs ('4.0', '0.5')."""
    return repr(float(value))


@dataclass(frozen=True)
class CalcActionCompiler:
    """Deterministic compiler from actions to calc_ops requests and prefixed ``/execute`` argv (C-8).

 Build it with ``CalcActionCompiler.from_config(cfg)``; every field is a config value (C-24), so the
 compiler holds no default that could drift from ``config/calc_pilot.yaml``.
 """

    calc_ops_vm_path: str
    target: str
    port: int
    vm_python: str
    execute_server_kill_s: float
    pointer_backend: PointerBackend
    notify_backend: NotifyBackend
    notify_script_vm_path: str
    notify_bus: str
    notify_display: str
    notify_urgency: int
    notify_expire_ms: int
    # ComputerUseWorld blocker (b): the seed's graded ranges, sent as ``args.graded`` with every mutating
    # op so calc_ops' state_after covers them. None (CalcWorld, the default) sends nothing: calc_ops then
    # uses its own fixed ranges and every request stays byte-identical. A tuple of pairs keeps it hashable.
    graded: Optional[tuple[tuple[str, str], ...]] = None
    # ComputerUseWorld charts: True accepts CHART_OPS (the ComputerUseWorld calc_ops copy has them). False
    # (CalcWorld, the default) refuses them like any unknown op, so CalcWorld requests are unchanged.
    chart_ops: bool = False
    # ComputerUseWorld (worlds/computeruseworld/docs/HARNESS_BRIDGE.md): the world's own VM-side ops
    # (``desktop.app_ops``). Set, every request names an op of the world's table and runs its package's core.run;
    # None (ComputerUseWorld, the default) keeps calc_ops and every output byte-identical.
    world_ops: Optional["WorldOps"] = None

    def __post_init__(self) -> None:
        if self.execute_server_kill_s <= 0:
            raise ValueError("execute_server_kill_s must be positive")
        if self.pointer_backend not in ("pyautogui", "xdotool"):
            raise ValueError(f"unknown pointer backend {self.pointer_backend!r}")
        if self.notify_backend not in ("gdbus", "infobar"):
            raise ValueError(f"unknown notify backend {self.notify_backend!r}")

    @classmethod
    def from_config(cls, cfg: CalcConfig) -> CalcActionCompiler:
        vm, notify = cfg.calc.vm, cfg.calc.apparatus.notify
        return cls(
            calc_ops_vm_path=vm.calc_ops.vm_path,
            target=vm.calc_ops.target,
            port=int(vm.calc_ops.port),
            vm_python=vm.calc_ops.python,
            execute_server_kill_s=float(vm.timeouts.execute_server_kill_s),
            pointer_backend=vm.pointer.backend,
            notify_backend=notify.backend,
            notify_script_vm_path=notify.script_vm_path,
            notify_bus=notify.bus,
            notify_display=notify.display,
            notify_urgency=int(notify.urgency),
            notify_expire_ms=int(notify.expire_ms),
            world_ops=_world_ops_of(cfg),  # None unless the world names desktop.app_ops
        )

    def with_graded(self, graded: Optional[Mapping[str, str]]) -> "CalcActionCompiler":
        """A copy that sends ``graded`` (sheet name to A1 range) with every mutating op."""
        from dataclasses import replace

        pairs = None if not graded else tuple(sorted((str(k), str(v)) for k, v in graded.items()))
        return replace(self, graded=pairs)

    def with_chart_ops(self, enabled: bool = True) -> "CalcActionCompiler":
        """A copy that accepts (or refuses) the ComputerUseWorld chart ops."""
        from dataclasses import replace

        return replace(self, chart_ops=bool(enabled))

    def with_world_ops(self, world_ops: Optional["WorldOps"]) -> "CalcActionCompiler":
        """A copy that speaks a world's own VM-side ops (None: back to calc_ops)."""
        from dataclasses import replace

        return replace(self, world_ops=world_ops)

    def op_class(self, op: str) -> Optional[str]:
        """``mutating``, ``view`` or ``read`` for a name this compiler accepts, None for any other."""
        if self.world_ops is not None:
            return self.world_ops.op_class(op)
        ops, _, _ = self.op_tables()
        if op not in ops:
            return None
        if op in MUTATING_OPS or op in CHART_MUTATING_OPS:
            return "mutating"
        return "view" if op in VIEW_OPS else "read"

    def op_tables(self) -> tuple[frozenset[str], Mapping[str, frozenset[str]], Mapping[str, tuple[str, ...]]]:
        """``(ops, op_args, required)`` this compiler accepts: calc_ops 2.0, plus charts if enabled; or
 the world's own ops and VM tools (``world_ops``)."""
        if self.world_ops is not None:
            w = self.world_ops
            return w.names(), w.args_map(), w.required_map()
        if not self.chart_ops:
            return CALC_OPS, OP_ARGS, OP_REQUIRED_ARGS
        return (
            CALC_OPS | CHART_OPS,
            {**OP_ARGS, **CHART_OP_ARGS},
            {**OP_REQUIRED_ARGS, **CHART_REQUIRED_ARGS},
        )

    # ------------------------------------------------------------------ calc_ops requests
    def calc_op_request(
        self, op: str, args: Mapping[str, Any], lock_wait_s: float
    ) -> dict[str, Any]:
        """The calc_ops request dict ``{op, args, target, port, lock_wait_s}`` (README_VM Section 2).

 Raises:
 ValueError: unknown op, an argument name the op does not read, a missing required argument,
 or a negative lock wait.
 """
        if self.world_ops is not None:  # the world's request {op, args, lock_wait_s}; no graded, no UNO target
            return self.world_ops.request(op, args, lock_wait_s)
        ops, op_args, required = self.op_tables()  # ComputerUseWorld charts when enabled
        if op not in ops:
            raise ValueError(f"unknown calc_ops op {op!r}; ops: {sorted(ops)}")
        if not isinstance(args, Mapping):
            raise ValueError(f"{op}: args must be a mapping, got {type(args).__name__}")
        unknown = sorted(k for k in args if k not in op_args[op])
        if unknown:
            raise ValueError(
                f"{op}: argument(s) {unknown} are not read by calc_ops; allowed: {sorted(op_args[op])}"
            )
        missing = [k for k in required.get(op, ()) if k not in args]
        if missing:
            raise ValueError(f"{op}: missing required argument(s) {missing}")
        if lock_wait_s < 0 or not math.isfinite(lock_wait_s):
            raise ValueError(
                f"lock_wait_s must be finite and >= 0, got {lock_wait_s!r}"
            )
        args = dict(args)
        mutating = op in MUTATING_OPS or op in CHART_MUTATING_OPS  # charts carry state_after too
        if self.graded is not None and mutating and "graded" not in args:
            args["graded"] = dict(self.graded)  # ComputerUseWorld blocker (b)
        return {
            "op": op,
            "args": args,
            "target": self.target,
            "port": self.port,
            "lock_wait_s": float(lock_wait_s),
        }

    @staticmethod
    def request_json(request: Mapping[str, Any]) -> str:
        """Canonical JSON text of a request: sorted keys, ASCII, so equal requests give equal bytes."""
        return json.dumps(request, sort_keys=True, ensure_ascii=True, allow_nan=False)

    def calc_op_code(self, op: str, args: Mapping[str, Any], lock_wait_s: float) -> str:
        """The ``/run_python`` code for one op (README_VM 1.3).

 ``"import sys; sys.path.insert(0,'/home/user/.calcworld'); import calc_ops;
 print(calc_ops.run(%r))" % json.dumps(request)``: ``%r`` makes the JSON a Python string literal.
 """
        request = self.calc_op_request(op, args, lock_wait_s)
        if self.world_ops is not None:  # the world package's core.run instead of calc_ops.run
            return self.world_ops.run_python_code(request)
        vm_dir = posixpath.dirname(self.calc_ops_vm_path)
        return (
            "import sys; sys.path.insert(0,%r); import calc_ops; print(calc_ops.run(%r))"
            % (
                vm_dir,
                self.request_json(request),
            )
        )

    def calc_op_cli_argv(
        self, op: str, args: Mapping[str, Any], lock_wait_s: float
    ) -> list[str]:
        """The ``/execute`` alternative: ``<prefix> /usr/bin/python3 <calc_ops.py> '<json>'``.

 calc_ops exits 0 iff ok (README_VM 1.3), and the prefix bounds the server-side runtime.
 """
        request = self.calc_op_request(op, args, lock_wait_s)
        if self.world_ops is not None:  # <python> <vm_root>/<package>/core.py '<json>'
            return self.with_prefix(self.world_ops.cli_argv(request))
        return self.with_prefix(
            [self.vm_python, self.calc_ops_vm_path, self.request_json(request)]
        )

    # ------------------------------------------------------------------ /execute prefix
    def execute_prefix(self) -> list[str]:
        """``["timeout", "-k", "0.5", "<execute_server_kill_s>"]`` (C-8)."""
        return [
            "timeout",
            "-k",
            _fmt_seconds(EXECUTE_KILL_AFTER_S),
            _fmt_seconds(self.execute_server_kill_s),
        ]

    def server_budget_s(self) -> float:
        """Longest the server-side process can live: TERM at kill_s, KILL ``-k`` seconds later."""
        return float(self.execute_server_kill_s) + EXECUTE_KILL_AFTER_S

    def with_prefix(self, argv: Sequence[str]) -> list[str]:
        """Prefix an argv. An argv that already carries the prefix is refused (it would nest)."""
        argv = [str(a) for a in argv]
        if not argv:
            raise ValueError("empty argv")
        if self.has_prefix(argv):
            raise ValueError("argv already carries the timeout prefix")
        return self.execute_prefix() + argv

    def has_prefix(self, argv: Sequence[str]) -> bool:
        prefix = self.execute_prefix()
        return list(argv[: len(prefix)]) == prefix and len(argv) > len(prefix)

    # ------------------------------------------------------------------ user UI actions (C-11)
    def pointer_move_argv(
        self,
        x: int,
        y: int,
        move_s: float,
        *,
        from_xy: Optional[tuple[int, int]] = None,
    ) -> list[str]:
        """Move the pointer to screen px ``(x, y)`` over ``move_s`` seconds (USER_SIM 7.5, R9 C11).

 pyautogui: ``/usr/bin/python3 -c`` with ``PAUSE=0``, ``FAILSAFE=False`` and a linear tween, so the
 duration is deterministic. xdotool has no tween: an instant move needs nothing more; a timed move
 is a chain of fixed 20 ms steps on the line from ``from_xy`` (the current pointer position, which
 the caller reads with ``VMClient.cursor_position``) to the target.
 """
        x, y = self._int_px(x, "x"), self._int_px(y, "y")
        move_s = float(move_s)
        if move_s < 0 or not math.isfinite(move_s):
            raise ValueError(f"move_s must be finite and >= 0, got {move_s!r}")
        if self.pointer_backend == "pyautogui":
            code = (
                "import pyautogui; pyautogui.PAUSE=0; pyautogui.FAILSAFE=False; "
                "pyautogui.moveTo(%d, %d, duration=%r, tween=pyautogui.linear)"
                % (x, y, move_s)
            )
            return self.with_prefix([self.vm_python, "-c", code])
        if move_s == 0:
            return self.with_prefix(["xdotool", "mousemove", "--sync", str(x), str(y)])
        if from_xy is None:
            raise ValueError(
                "xdotool backend: a timed move (move_s > 0) needs from_xy, the current pointer position"
            )
        x0, y0 = self._int_px(from_xy[0], "from x"), self._int_px(from_xy[1], "from y")
        n = max(1, math.ceil(round(move_s / XDOTOOL_STEP_S, 9)))
        step_s = move_s / n
        argv: list[str] = ["xdotool"]
        for i in range(1, n + 1):
            xi = x0 + round((x - x0) * i / n)
            yi = y0 + round((y - y0) * i / n)
            argv += ["mousemove", "--sync", str(xi), str(yi)]
            if i < n:
                argv += ["sleep", repr(round(step_s, 6))]
        if len(self.execute_prefix()) + len(argv) > 4096:
            raise ValueError(f"move_s {move_s} gives an argv too long for /execute")
        return self.with_prefix(argv)

    def scroll_argv(self, direction: str) -> list[str]:
        """Scroll the view ``up`` or ``down`` by the fixed amount 3 at the current pointer (USER_SIM 7.5)."""
        if direction not in ("up", "down"):
            raise ValueError(
                f"scroll direction must be 'up' or 'down', got {direction!r}"
            )
        if self.pointer_backend == "pyautogui":
            clicks = SCROLL_AMOUNT if direction == "up" else -SCROLL_AMOUNT
            code = (
                "import pyautogui; pyautogui.PAUSE=0; pyautogui.FAILSAFE=False; "
                "pyautogui.scroll(%d)" % clicks
            )
            return self.with_prefix([self.vm_python, "-c", code])
        button = "4" if direction == "up" else "5"  # X11 wheel buttons
        return self.with_prefix(
            ["xdotool", "click", "--repeat", str(SCROLL_AMOUNT), button]
        )

    # ------------------------------------------------------------------ notification apparatus (C-18)
    def _notify_base(self, cmd: str) -> list[str]:
        return [self.vm_python, self.notify_script_vm_path, cmd]

    def _notify_bus(self) -> list[str]:
        return ["--bus", self.notify_bus, "--display", self.notify_display]

    def _notify_uno(self) -> list[str]:
        return ["--target", self.target, "--port", str(self.port)]

    def notify_show_argv(self, title: str, body: str) -> list[str]:
        """Show the B3 notification. gdbus: equal, after the prefix, to the sidecar's
 ``calcworld.notification.show_argv``. infobar: replaces the primed neutral text."""
        if self.notify_backend == "gdbus":
            argv = self._notify_base("show") + [
                "--title",
                str(title),
                "--body",
                str(body),
                "--urgency",
                str(self.notify_urgency),
                "--expire-ms",
                str(self.notify_expire_ms),
            ]
            return self.with_prefix(argv + self._notify_bus())
        argv = self._notify_base("show") + [
            "--backend",
            "infobar",
            "--title",
            str(title),
            "--body",
            str(body),
        ]
        return self.with_prefix(argv + self._notify_uno())

    def notify_close_argv(self, notif_id: Any) -> list[str]:
        """Close it. gdbus: the sidecar's ``close_argv_template`` with ``{id}`` filled, after the prefix.
 infobar: back to the neutral text (the layout stays constant)."""
        if self.notify_backend == "gdbus":
            if (
                isinstance(notif_id, bool)
                or not isinstance(notif_id, int)
                or notif_id <= 0
            ):
                raise ValueError(
                    f"gdbus notification id must be a positive int, got {notif_id!r}"
                )
            argv = self._notify_base("close") + ["--id", str(notif_id)]
            return self.with_prefix(argv + self._notify_bus())
        argv = self._notify_base("close") + ["--backend", "infobar"]
        return self.with_prefix(argv + self._notify_uno())

    def notify_check_argv(self) -> list[str]:
        """InfraGate P4 server check (gdbus: GetServerInformation and GetCapabilities)."""
        if self.notify_backend == "gdbus":
            return self.with_prefix(self._notify_base("check") + self._notify_bus())
        return self.with_prefix(
            self._notify_base("check") + ["--backend", "infobar"] + self._notify_uno()
        )

    def notify_prime_argv(self) -> list[str]:
        """Neutral infobar at setup (P3) so the layout and the user mask are constant from t = 0.
 For gdbus, notify.py's prime is a no-op; the argv is still well formed."""
        if self.notify_backend == "gdbus":
            return self.with_prefix(self._notify_base("prime") + self._notify_bus())
        return self.with_prefix(
            self._notify_base("prime") + ["--backend", "infobar"] + self._notify_uno()
        )

    # ------------------------------------------------------------------ postconfig (C-20 step 7)
    def postconfig_steps(
        self, sidecar: Mapping[str, Any]
    ) -> tuple[PostconfigStep, ...]:
        """The sidecar's ``evaluator.postconfig`` verbatim, compiled (C-8).

 Raises:
 ValueError: a step type or shape the lane cannot run as written (fail closed, never skipped).
 """
        try:
            steps = sidecar["evaluator"]["postconfig"]
        except (KeyError, TypeError) as exc:
            raise ValueError("sidecar has no evaluator.postconfig") from exc
        out: list[PostconfigStep] = []
        for i, step in enumerate(steps):
            kind = step.get("type")
            params = step.get("parameters") or {}
            if kind == "activate_window":
                name = params.get("window_name")
                if not isinstance(name, str) or not name:
                    raise ValueError(
                        f"postconfig step {i}: activate_window needs window_name"
                    )
                out.append(
                    PostconfigStep(
                        kind="activate_window",
                        window_name=name,
                        strict=bool(params.get("strict", False)),
                    )
                )
            elif kind == "sleep":
                seconds = float(params.get("seconds"))
                if seconds < 0 or not math.isfinite(seconds):
                    raise ValueError(f"postconfig step {i}: bad sleep {seconds!r}")
                out.append(PostconfigStep(kind="sleep", seconds=seconds))
            elif kind == "execute":
                command = params.get("command")
                if params.get("shell"):
                    raise ValueError(
                        f"postconfig step {i}: shell commands are not run by the lane"
                    )
                if not isinstance(command, list) or not command:
                    raise ValueError(f"postconfig step {i}: execute needs an argv list")
                out.append(
                    PostconfigStep(
                        kind="execute", argv=tuple(self.with_prefix(command))
                    )
                )
            else:
                raise ValueError(f"postconfig step {i}: unsupported type {kind!r}")
        return tuple(out)

    # ------------------------------------------------------------------ reset marker (RV7 A-24)
    def reset_marker_write_argv(self, token: str) -> list[str]:
        """Write the reset marker (provider urls: at release, for the next episode's check)."""
        if not token or any(c in token for c in "'\"\\\n"):
            raise ValueError("marker token must be a plain non-empty string")
        return self.with_prefix(
            ["/bin/sh", "-c", "printf '%%s' '%s' > %s" % (token, RESET_MARKER_PATH)]
        )

    def reset_marker_check_argv(self) -> list[str]:
        """``test -e <marker>``: returncode 0 means the marker survived, 1 means it is gone."""
        return self.with_prefix(["test", "-e", RESET_MARKER_PATH])

    @staticmethod
    def _int_px(value: Any, name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a number of screen px, got {value!r}")
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"{name} must be an integer px, got {value!r}")
        if value < 0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
        return int(value)
