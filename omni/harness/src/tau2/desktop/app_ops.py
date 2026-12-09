# a desktop-VM world's own VM-side ops (desktop.app_ops): its op table, its package, the requests that reach it
"""A world that brings its own VM-side ops instead of the calc runtime's ``calc_ops.py``.

Plain version: the harness talks to apps in the VM by handing a small note to one script there ("do this op with
these arguments") and reading the receipt it prints. ComputerUseWorld use ``calc_ops.py``, whose list of
ops is written into the harness. A world whose apps are many (ComputerUseWorld: twelve apps) instead hands the
harness its own list (the op table, a JSON file) and its own script (a Python package uploaded into the VM). This
module reads both and builds the notes; ``CalcActionCompiler`` uses it when the world's ``config/world.yaml`` names
them, and keeps ``calc_ops`` byte for byte when it does not.

The world's ``desktop`` section::

 desktop:
 app_ops:
 op_table: data/apps/op_table.json # format cuw-op-table/1, exported by the world from its own package
 package_dir: src/vm/app_ops # uploaded to <vm.root>/<vm.package>/ in the VM (the table names both)
 python: /usr/bin/python3 # optional: the VM's python for the command-line form
 snapshot_after: [shotcut] # optional: apps whose snapshot follows each of their changes
 jobs: {max_s: 1800, watch: true} # optional: how the lane follows a long-running op (JOB_DEFAULTS)
 image_manifest: /etc/cuw/manifest.json # optional: a VM file naming the disk, kept in deployment.json
 auth: true # optional: a per-call secret goes with every request (``auth``)
 output_passthrough: {apps: [code], keys: [output, exit_code]} # optional: the IDE exception, below

What the op table must hold (the world's ``scripts/export_op_table.py`` writes it): ``format``, ``version`` (the
dispatcher version its ping answers), ``protocol``, ``table_sha256`` (a hash of every op's name, class, arguments
and flags, which the ping answers too), ``vm.root`` and ``vm.package``, ``ops`` (one row per op: name
``<app>.<verb>``, class mutating, view or read, required and optional argument names, internal, long_running) and
``tools`` (agent tool name to op, ``runs_on`` vm or host). A table with load errors or problems is refused, and so
is one whose ``table_sha256`` does not match its own rows or whose ``version`` differs from the package's
``core.py``: both mean the file is stale.

The protocol (``cuw-app-ops/1``): one request ``{op, args, lock_wait_s}`` (``id`` optional) in through OSWorld's
``/run_python``, one JSON line ``{ok, status, op, id, receipt, error: {code, message} | null, effect,...}`` out.
An agent tool name (``calc_write_range``) or an op name (``calc.write_range``) both resolve to the op; the request
always carries the op name.

Per scenario, ``desktop.hooks.tool_args`` (``DesktopCall.app_ops``) may name arguments the harness adds to an op's
requests (``with_added_args``), such as the window aliases of ``desktop.focus_window``: only optional arguments of
the op, never visible to the agent, and an agent call that sends one itself is refused.

Results are receipts (the agent hears what was done, never what it should read on the screen), with one written
exception: ``output_passthrough`` names the apps (ComputerUseWorld's coding tools, ``code``) whose replies may hand
the agent what it fetched from the workspace. For those apps' ops only, the fields ``keys`` (a subset of
``PASSTHROUGH_KEYS``: the command's or the read's ``output``, a command's ``exit_code``) are copied from the reply's
``detail`` into the receipt the agent gets (``agent_receipt``), or from a job's last poll (``final_job_receipt``).
Every other app's receipt has those fields taken out, whatever its op put there. The rest of ``detail`` (a command's
whole log) stays in the call record.

``auth: true`` makes the call hold a secret of its own (``with_auth``, made by ``DesktopCall.app_ops``) that goes with
every request as ``auth``; the world's dispatcher hands it to the services in the VM that refuse callers without it
(ComputerUseWorld: the VS Code bridge's acting endpoints), so a command the agent runs in the VM cannot use them. The
secret never goes into a record (``pins`` says only that it was on).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional, Union

from tau2.worlds import WorldError

__all__ = [
    "APP_OPS_KEYS",
    "PASSTHROUGH_KEYS",
    "JOB_DEFAULTS",
    "FORMATS",
    "OP_CLASSES",
    "MAX_LOCK_WAIT_S",
    "AppOpsError",
    "WorldOp",
    "WorldOps",
    "load_world_ops",
    "table_sha256",
]

FORMATS: tuple[str, ...] = ("cuw-op-table/1",)
OP_CLASSES: tuple[str, ...] = ("mutating", "view", "read")
MAX_LOCK_WAIT_S = 120.0  # the dispatcher refuses a longer lock wait as a bad request
APP_OPS_KEYS = {
    "op_table": "the op table file, relative to the world folder (format cuw-op-table/1)",
    "package_dir": "the folder uploaded to <vm.root>/<vm.package>/ in the VM, relative to the world folder",
    "python": "the VM's python for the command-line form (optional, default /usr/bin/python3)",
    "snapshot_after": "app ids whose <app>.snapshot the lane takes after each completed mutating op of that app "
                      "(optional, default none): the state series a scorer reads from state/snapshots.jsonl",
    "jobs": "how the lane follows a long-running op (optional): poll_s, max_s (a safety net above run.horizon_s), "
            "lock_wait_s, max_failures, watch (true: the job is followed outside the lane, which stays free)",
    "image_manifest": "a VM file naming the disk the call runs (optional, JSON): copied into deployment.json",
    "auth": "true: every request carries the call's own secret as auth (optional, default false)",
    "output_passthrough": "{apps, keys}: the apps whose replies may hand the agent these detail fields (optional; "
                          "keys from PASSTHROUGH_KEYS); every other app stays receipt-only",
}
# the only reply fields an app's output_passthrough may hand the agent (the IDE exception, CONTRACT section 6)
PASSTHROUGH_KEYS: tuple[str, ...] = ("output", "exit_code")
# desktop.app_ops.jobs defaults: the values the lane used as module constants before they were settings
JOB_DEFAULTS: Mapping[str, Any] = MappingProxyType({"poll_s": 1.0, "max_s": 1800.0, "lock_wait_s": 3.0,
                                                    "max_failures": 5, "watch": True})
DEFAULT_PYTHON = "/usr/bin/python3"
_OP_NAME = re.compile(r"^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*$")
_ARG_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
_VERSION_LINE = re.compile(r"""^VERSION\s*=\s*["']([^"']+)["']""", re.M)
_HASH_KEYS = ("name", "class", "args", "optional", "internal", "long_running")
# what of a finished job's poll reply may reach the agent's receipt: the poll op's own receipt words, never its outputs
# or log tail (ComputerUseWorld's core.job keeps those for the harness)
JOB_RECEIPT_KEYS = ("exit_status", "command_state")
# a job poll op and the op that stops such a job (the job's id is the poll's ``id`` argument)
JOB_CANCEL_OPS = {"core.job": "core.cancel_job"}


class AppOpsError(WorldError):
    """The world's app_ops section, op table or package cannot be used (raised when the call loads it)."""


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def table_sha256(rows: list[Mapping[str, Any]]) -> str:
    """The dispatcher's interface hash over op rows: name, class, arguments and flags, sorted by name (the same
 value the VM's ping answers, so a stale upload or a stale table shows up as a mismatch)."""
    rows = sorted(rows, key=lambda r: r["name"])
    return hashlib.sha256(_canonical([{k: r[k] for k in _HASH_KEYS} for r in rows]).encode("ascii")).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class WorldOp:
    """One op of the world's table."""

    name: str
    cls: str
    args: tuple[str, ...]
    optional: tuple[str, ...]
    internal: bool
    long_running: bool

    @property
    def app(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def arg_names(self) -> frozenset[str]:
        return frozenset(self.args) | frozenset(self.optional)


@dataclass(frozen=True)
class WorldOps:
    """A world's VM-side ops: the op table, the package and how a request reaches it. Built by ``load_world_ops``.

 Two values are equal when they name the same interface (version, table hash, VM package and python), so a
 compiler that carries one stays comparable and hashable.
 """

    format: str
    version: str
    protocol: str
    table_sha256: str
    vm_root: str
    package: str
    python: str
    ops: Mapping[str, WorldOp] = field(compare=False, hash=False)
    tools: Mapping[str, str] = field(compare=False, hash=False)  # agent tool name to op name (tools run in the VM)
    host_tools: frozenset[str] = field(default=frozenset(), compare=False, hash=False)
    package_files: tuple[tuple[str, str], ...] = field(default=(), compare=False, hash=False)  # (file name, sha256)
    source_dir: Optional[str] = field(default=None, compare=False, hash=False)
    op_table_path: Optional[str] = field(default=None, compare=False, hash=False)
    op_table_file_sha256: Optional[str] = field(default=None, compare=False, hash=False)
    ping_op: str = "core.ping"
    # op name: arguments the harness adds to every request of that op (desktop.hooks.tool_args, per scenario), for
    # example focus_window's window aliases. Never shown to the agent; the agent cannot send them itself.
    added_args: Mapping[str, Mapping[str, Any]] = field(default_factory=dict, compare=False, hash=False)
    # error code: the table's sentence for it (``error_codes``), which a failed tool reply to the agent quotes
    error_codes: Mapping[str, str] = field(default_factory=dict, compare=False, hash=False)
    # apps whose <app>.snapshot the lane takes after each completed mutating op of that app (snapshot_after)
    snapshot_after: frozenset[str] = field(default=frozenset(), compare=False, hash=False)
    # the scenario's apps (DesktopCall.app_ops with a scenario): the state probe snapshots each of them
    scenario_apps: tuple[str, ...] = field(default=(), compare=False, hash=False)
    # how the lane follows a long-running op (desktop.app_ops.jobs over JOB_DEFAULTS)
    jobs: Mapping[str, Any] = field(default_factory=lambda: JOB_DEFAULTS, compare=False, hash=False)
    # a VM file naming the disk (desktop.app_ops.image_manifest), copied into deployment.json; None: not read
    image_manifest: Optional[str] = field(default=None, compare=False, hash=False)
    # the agent's VM tools of this scenario (DesktopCall.app_ops with a scenario and its tool set): the lane admits
    # these tools and their ops only. None: every non-internal op of the table (no scenario tool set known)
    agent_tools: Optional[frozenset[str]] = field(default=None, compare=False, hash=False)
    # app id: the reply fields its ops may hand the agent (desktop.app_ops.output_passthrough)
    passthrough: Mapping[str, tuple[str, ...]] = field(default_factory=dict, compare=False, hash=False)
    # whether this world wants a per-call secret (desktop.app_ops.auth), and the call's secret once made (with_auth)
    auth_wanted: bool = field(default=False, compare=False, hash=False)
    auth_token: Optional[str] = field(default=None, compare=False, hash=False, repr=False)

    # ------------------------------------------------------------------ names
    def resolve(self, name: str) -> WorldOp:
        """The op a tool name or an op name stands for.

 Raises:
 ValueError: neither a VM tool nor an op of the table.
 """
        op = self.tools.get(name, name)
        spec = self.ops.get(op)
        if spec is None:
            raise ValueError(f"unknown op {name!r}: neither a tool that runs in the VM nor an op of the world's "
                             f"op table ({self.version})")
        return spec

    def op_class(self, name: str) -> Optional[str]:
        """``mutating``, ``view`` or ``read`` for a tool or op name, None when the table has neither."""
        try:
            return self.resolve(name).cls
        except ValueError:
            return None

    def agent_may_submit(self, name: str) -> bool:
        """Whether the agent's lane may run ``name``: a tool that runs in the VM, or an op name, whose op is not
 internal. Internal ops (``<app>.snapshot``, ``<app>.locate``, ``core.job``, ``core.cancel_job``) are the
 harness's own: their replies carry state the agent must read from the screen."""
        try:
            spec = self.resolve(name)
        except ValueError:
            return False
        if spec.internal:
            return False
        if self.agent_tools is None:
            return True
        # only the scenario's own tools (or the op one of them stands for)
        return name in self.agent_tools or any(self.tools.get(t) == spec.name for t in self.agent_tools)

    def with_agent_tools(self, names: Any) -> "WorldOps":
        """A copy whose lane admits only these agent tools (the scenario's tool set) and the ops they stand for.
 Names that do not run in the VM (host tools such as zoom or cancel_pending) are kept out of the set.

 Raises:
 AppOpsError: ``names`` is not a collection of tool names.
 """
        if isinstance(names, (str, bytes)) or not all(isinstance(n, str) and n for n in names):
            raise AppOpsError(f"the scenario's agent tools must be tool names, got {names!r}")
        from dataclasses import replace

        return replace(self, agent_tools=frozenset(n for n in names if n in self.tools or n in self.ops))

    def snapshot_op(self, app: str) -> Optional[str]:
        """``<app>.snapshot`` when the table has it as a read op, else None."""
        op = f"{app}.snapshot"
        spec = self.ops.get(op)
        return op if spec is not None and spec.cls == "read" else None

    def with_scenario_apps(self, apps: Any) -> "WorldOps":
        """A copy that knows the scenario's apps (the state probe snapshots each of them).

 Raises:
 AppOpsError: ``apps`` is not a list of app ids, or names an app without a read op ``<app>.snapshot``.
 """
        if not isinstance(apps, (list, tuple)) or not apps or not all(isinstance(a, str) and a for a in apps):
            raise AppOpsError(f"the scenario's apps must be a non-empty list of app ids, got {apps!r}")
        missing = [a for a in apps if self.snapshot_op(a) is None]
        if missing:
            raise AppOpsError(f"the scenario's apps {missing} have no read op <app>.snapshot in the op table")
        from dataclasses import replace

        return replace(self, scenario_apps=tuple(dict.fromkeys(apps)))

    @staticmethod
    def job_cancel(poll: Mapping[str, Any]) -> Optional[tuple[str, dict[str, Any]]]:
        """The op and arguments that stop the job a poll follows (``core.job {id}`` gives ``core.cancel_job {id}``),
 or None when the poll follows something the harness cannot stop (a command typed into a terminal)."""
        op = JOB_CANCEL_OPS.get(str(poll.get("op")))
        args = poll.get("args")
        jid = args.get("id") if isinstance(args, Mapping) else None
        return (op, {"id": jid}) if op is not None and isinstance(jid, str) and jid else None

    @staticmethod
    def final_job_receipt(receipt: Mapping[str, Any], last: Optional[Mapping[str, Any]], state: str,
                          keys: tuple[str, ...] = ()) -> dict[str, Any]:
        """The agent's receipt of a long-running op once its job ended: the op's own receipt with the final
 ``state``, the poll reply's ``exit_status`` and ``command_state`` when it has them, and the poll's
 ``summary`` after the op's own, so a command that ended during the poll does not read "still running".
 ``keys``: the op's passthrough fields (``passthrough_keys``), also taken from the poll reply. Nothing else of
 the poll reply (outputs, a log tail) reaches the agent."""
        out = {**dict(receipt), "state": state}
        if isinstance(last, Mapping):
            for k in JOB_RECEIPT_KEYS + tuple(k for k in keys if k in PASSTHROUGH_KEYS):
                if k in last:
                    out[k] = copy.deepcopy(last[k])
            words = " ".join(str(last.get("summary") or "").split())
            first = " ".join(str(receipt.get("summary") or "").split())
            if words and words != first:
                out["summary"] = f"{first} {words}" if first else words
        return out

    def passthrough_keys(self, name: Optional[str]) -> tuple[str, ...]:
        """The reply fields the op ``name`` (a tool or op name) may hand the agent: its app's output_passthrough
 keys, or () for an app that stays receipt-only, an internal op or an unknown name."""
        try:
            spec = self.resolve(str(name))
        except ValueError:
            return ()
        if spec.internal:
            return ()
        return tuple(self.passthrough.get(spec.app, ()))

    def agent_receipt(self, name: Optional[str], payload: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
        """The receipt the agent gets for a completed op: the reply's ``receipt``; for an app with an
 output_passthrough, plus those fields from the reply's ``detail`` (the receipt's own win); for every other
 app, with the passthrough fields taken out. None when the reply has no receipt."""
        receipt = payload.get("receipt") if isinstance(payload, Mapping) else None
        if not isinstance(receipt, Mapping):
            return None
        keys = self.passthrough_keys(name)
        out = {k: copy.deepcopy(v) for k, v in receipt.items() if k in keys or k not in PASSTHROUGH_KEYS}
        detail = payload.get("detail")
        if keys and isinstance(detail, Mapping):
            for k in keys:
                if k in detail and k not in out:
                    out[k] = copy.deepcopy(detail[k])
        return out

    def with_auth(self, token: Optional[str]) -> "WorldOps":
        """A copy whose requests carry ``token`` as ``auth`` (the call's own secret; None: no auth).

 Raises:
 AppOpsError: a token that is not 16 to 128 letters, digits, - or _.
 """
        if token is not None and (not isinstance(token, str) or not re.match(r"^[A-Za-z0-9_-]{16,128}$", token)):
            raise AppOpsError("the call's auth token must be 16 to 128 letters, digits, - or _")
        from dataclasses import replace

        return replace(self, auth_token=token)

    def names(self) -> frozenset[str]:
        """Every name a request may use: the ops and the agent tools that run in the VM."""
        return frozenset(self.ops) | frozenset(self.tools)

    def args_map(self) -> Mapping[str, frozenset[str]]:
        return MappingProxyType({n: self.resolve(n).arg_names for n in self.names()})

    def required_map(self) -> Mapping[str, tuple[str, ...]]:
        return MappingProxyType({n: self.resolve(n).args for n in self.names()})

    def ops_of_class(self, *classes: str) -> frozenset[str]:
        """Tool and op names whose op is of one of ``classes``."""
        return frozenset(n for n in self.names() if self.resolve(n).cls in classes)

    def with_added_args(self, added: Optional[Mapping[str, Mapping[str, Any]]]) -> "WorldOps":
        """A copy whose requests carry ``added`` (tool or op name: arguments) on top of the caller's arguments.

 Raises:
 AppOpsError: a name that is not a VM tool or op, an argument the op does not take or requires (only
 optional arguments may be added), or a value that is not plain JSON.
 """
        out: dict[str, Mapping[str, Any]] = {}
        for name, extra in dict(added or {}).items():
            try:
                spec = self.resolve(str(name))
            except ValueError as e:
                raise AppOpsError(f"desktop.hooks.tool_args: {e}") from None
            if not isinstance(extra, Mapping) or not extra:
                raise AppOpsError(f"desktop.hooks.tool_args: {name}: a non-empty mapping of arguments, got {extra!r}")
            bad = sorted(k for k in extra if k not in spec.optional)
            if bad:
                raise AppOpsError(f"desktop.hooks.tool_args: {name}: {bad} are not optional arguments of {spec.name} "
                                  f"(optional: {list(spec.optional)})")
            try:
                plain = json.loads(json.dumps(dict(extra), allow_nan=False))
            except (TypeError, ValueError) as e:
                raise AppOpsError(f"desktop.hooks.tool_args: {name}: not plain JSON: {e}") from None
            if spec.name in out:
                raise AppOpsError(f"desktop.hooks.tool_args: {spec.name} is named twice")
            out[spec.name] = MappingProxyType(plain)
        from dataclasses import replace

        return replace(self, added_args=MappingProxyType(out))

    def error_sentence(self, code: Optional[str]) -> Optional[str]:
        """The table's sentence for an error code (first letter capitalised, a full stop), None when it has none."""
        text = " ".join(str(self.error_codes.get(code) or "").split()) if code else ""
        if not text:
            return None
        text = text[0].upper() + text[1:]
        return text if text.endswith(".") else text + "."

    # ------------------------------------------------------------------ requests
    def request(self, name: str, args: Mapping[str, Any], lock_wait_s: float,
                request_id: Optional[str] = None) -> dict[str, Any]:
        """The request dict ``{op, args, lock_wait_s}`` (and ``id`` when given) for a tool or op name, with the
 arguments the harness adds to that op (``added_args``) on top of the caller's.

 Raises:
 ValueError: an unknown name, arguments that are not a mapping, an argument the op does not take or
 that the harness adds, a missing required argument, or a lock wait outside 0 to 120 s.
 """
        spec = self.resolve(name)
        if not isinstance(args, Mapping):
            raise ValueError(f"{name}: args must be a mapping, got {type(args).__name__}")
        unknown = sorted(k for k in args if k not in spec.arg_names)
        if unknown:
            raise ValueError(f"{name}: argument(s) {unknown} are not taken by {spec.name}; "
                             f"it takes {sorted(spec.arg_names)}")
        added = self.added_args.get(spec.name) or {}
        clash = sorted(k for k in args if k in added)
        if clash:
            raise ValueError(f"{name}: argument(s) {clash} are added by the harness and cannot be sent")
        missing = [k for k in spec.args if k not in args]
        if missing:
            raise ValueError(f"{name}: missing required argument(s) {missing}")
        if isinstance(lock_wait_s, bool) or not isinstance(lock_wait_s, (int, float)) \
                or not math.isfinite(lock_wait_s) or not 0 <= lock_wait_s <= MAX_LOCK_WAIT_S:
            raise ValueError(f"lock_wait_s must be a number from 0 to {MAX_LOCK_WAIT_S:.0f}, got {lock_wait_s!r}")
        req: dict[str, Any] = {"op": spec.name, "args": {**dict(args), **copy.deepcopy(dict(added))},
                               "lock_wait_s": float(lock_wait_s)}
        if request_id is not None:
            req["id"] = str(request_id)
        if self.auth_token:  # the call's own secret (desktop.app_ops.auth)
            req["auth"] = self.auth_token
        return req

    @staticmethod
    def request_json(request: Mapping[str, Any]) -> str:
        """Canonical JSON of a request (sorted keys, ASCII), so equal requests give equal bytes."""
        return json.dumps(request, sort_keys=True, ensure_ascii=True, allow_nan=False)

    @property
    def vm_package_dir(self) -> str:
        return posixpath.join(self.vm_root, self.package)

    def run_python_code(self, request: Mapping[str, Any]) -> str:
        """The ``/run_python`` code for one request: the package's ``core.run`` on the JSON text (``%r`` keeps
 ``true`` and ``null`` inside a Python string literal), as the world's own ``core.run_python_code``."""
        return "import sys; sys.path.insert(0, %r); from %s import core; print(core.run(%r))" % (
            self.vm_root, self.package, self.request_json(request))

    def cli_argv(self, request: Mapping[str, Any]) -> list[str]:
        """The command-line form, ``<python> <vm_root>/<package>/core.py '<json>'`` (exit 0 when ok)."""
        return [self.python, posixpath.join(self.vm_package_dir, "core.py"), self.request_json(request)]

    # ------------------------------------------------------------------ replies
    @staticmethod
    def reply_error(payload: Mapping[str, Any]) -> tuple[Optional[str], Optional[str], bool]:
        """``(code, message, effect_unknown)`` of a reply: the error's code and message, and whether the op may
 have left a change behind (``effect: unknown``)."""
        err = payload.get("error")
        code = message = None
        if isinstance(err, Mapping):
            code = str(err["code"]) if err.get("code") is not None else None
            message = str(err["message"]) if err.get("message") is not None else None
        elif err is not None:
            message = str(err)
        return code, message, payload.get("effect") == "unknown"

    def ping_problems(self, payload: Optional[Mapping[str, Any]]) -> list[str]:
        """What is wrong with a ping reply: another dispatcher version, protocol or op table in the VM, an app
 module that failed to load there, or an app without its locate and snapshot ops. Empty when all agree."""
        if not isinstance(payload, Mapping):
            return ["no ping reply"]
        got = payload.get("receipt") if isinstance(payload.get("receipt"), Mapping) else payload
        problems: list[str] = []
        for key, want in (("version", self.version), ("protocol", self.protocol),
                          ("table_sha256", self.table_sha256)):
            if got.get(key) != want:
                problems.append(f"app_ops {key} {got.get(key)!r} != {want!r} (the op table {self.op_table_path})")
        if got.get("load_errors"):
            problems.append(f"app_ops modules failed to load in the VM: {dict(got['load_errors'])}")
        if got.get("missing_required"):
            problems.append(f"app_ops apps without their required ops: {dict(got['missing_required'])}")
        return problems

    # ------------------------------------------------------------------ the package
    def upload_files(self) -> list[dict[str, str]]:
        """The package as the ``files`` of one OSWorld ``upload_file`` config step (absolute local paths)."""
        if self.source_dir is None:
            raise AppOpsError("these app_ops were built without a package folder")
        return [{"local_path": os.path.join(self.source_dir, name), "path": posixpath.join(self.vm_package_dir, name)}
                for name, _ in self.package_files]

    def pins(self) -> dict[str, Any]:
        """What the record keeps to tell which ops ran: versions, the table's hash and file pin, the package files."""
        pins = {"format": self.format, "version": self.version, "protocol": self.protocol,
                "table_sha256": self.table_sha256, "op_table": self.op_table_path,
                "op_table_sha256": self.op_table_file_sha256, "vm_package_dir": self.vm_package_dir,
                "files": [{"name": n, "sha256": s} for n, s in self.package_files]}
        if self.added_args:  # what the harness added to which op, so a record says what the VM was told
            pins["added_args"] = {k: copy.deepcopy(dict(v)) for k, v in sorted(self.added_args.items())}
        if self.snapshot_after:  # whose state series the lane took
            pins["snapshot_after"] = sorted(self.snapshot_after)
        if self.scenario_apps:  # whose snapshots the probe took
            pins["scenario_apps"] = list(self.scenario_apps)
        if dict(self.jobs) != dict(JOB_DEFAULTS):  # a world's own job settings (the defaults are not repeated)
            pins["jobs"] = dict(self.jobs)
        if self.agent_tools is not None:  # what the lane admitted for the agent
            pins["agent_tools"] = sorted(self.agent_tools)
        if self.passthrough:  # the IDE exception: which apps may hand the agent which fields
            pins["output_passthrough"] = {a: list(k) for a, k in sorted(self.passthrough.items())}
        if self.auth_wanted:  # only that a secret went with the requests, never the secret
            pins["auth"] = bool(self.auth_token)
        return pins

    def sidecar_block(self) -> dict[str, Any]:
        """The ``calcworld.app_ops`` pins of a task sidecar (``tau2.domains.calc.sidecar`` checks them at load)."""
        return {"version": self.version, "table_sha256": self.table_sha256, "vm_package_dir": self.vm_package_dir,
                "files": [{"name": n, "sha256": s} for n, s in self.package_files]}

    def verify_files(self, files: list[Mapping[str, Any]]) -> list[str]:
        """Problems between this package and pinned ``[{name, sha256}]`` (a sidecar's ``app_ops.files``)."""
        want = {str(f.get("name")): f.get("sha256") for f in files}
        have = dict(self.package_files)
        problems = [f"app_ops file {n} is not in the package" for n in sorted(set(want) - set(have))]
        problems += [f"app_ops file {n} is not pinned" for n in sorted(set(have) - set(want))]
        problems += [f"sha256 mismatch for app_ops file {n}" for n in sorted(set(want) & set(have)) if want[n] != have[n]]
        return problems


def _rows(table: Mapping[str, Any], where: str) -> dict[str, WorldOp]:
    ops = table.get("ops")
    if not isinstance(ops, list) or not ops:
        raise AppOpsError(f"{where}: 'ops' must be a non-empty list")
    out: dict[str, WorldOp] = {}
    for i, r in enumerate(ops):
        if not isinstance(r, Mapping) or any(k not in r for k in _HASH_KEYS):
            raise AppOpsError(f"{where}: op row {i} lacks one of {list(_HASH_KEYS)}")
        name = r["name"]
        if not isinstance(name, str) or not _OP_NAME.match(name):
            raise AppOpsError(f"{where}: op name {name!r} is not <app>.<verb>")
        if name in out:
            raise AppOpsError(f"{where}: op {name} is listed twice")
        if r["class"] not in OP_CLASSES:
            raise AppOpsError(f"{where}: op {name}: class {r['class']!r} is not one of {list(OP_CLASSES)}")
        names = list(r["args"]) + list(r["optional"])
        if any(not isinstance(a, str) or not _ARG_NAME.match(a) for a in names) or len(set(names)) != len(names):
            raise AppOpsError(f"{where}: op {name}: bad or repeated argument names {names}")
        out[name] = WorldOp(name=name, cls=r["class"], args=tuple(r["args"]), optional=tuple(r["optional"]),
                            internal=bool(r["internal"]), long_running=bool(r["long_running"]))
    return out


def load_world_ops(root: Union[str, os.PathLike], spec: Mapping[str, Any]) -> WorldOps:
    """Read and check ``desktop.app_ops`` of the world at ``root``.

 Raises:
 AppOpsError: an unknown or missing key, a missing file, an unknown format, a table with load errors or
 problems, a ``table_sha256`` that does not match the table's own rows, an op or tool row that is not
 well formed, a tool whose op is not in the table, or a package whose ``core.py`` names another version.
 """
    root = Path(root)
    if not isinstance(spec, Mapping):
        raise AppOpsError("desktop.app_ops must be a mapping with op_table and package_dir")
    unknown = sorted(set(spec) - set(APP_OPS_KEYS))
    missing = [k for k in ("op_table", "package_dir") if not spec.get(k)]
    if unknown or missing:
        raise AppOpsError(f"desktop.app_ops: unknown keys {unknown}, missing keys {missing}; known: {sorted(APP_OPS_KEYS)}")
    path = (root / str(spec["op_table"])).resolve()
    where = f"desktop.app_ops.op_table {path}"
    if not path.is_file():
        raise AppOpsError(f"{where}: no such file")
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise AppOpsError(f"{where}: not JSON: {e}") from None
    if not isinstance(table, Mapping):
        raise AppOpsError(f"{where}: an op table is a JSON object")
    if table.get("format") not in FORMATS:
        raise AppOpsError(f"{where}: format {table.get('format')!r} is not one of {list(FORMATS)}")
    for key in ("version", "protocol", "table_sha256"):
        if not isinstance(table.get(key), str) or not table[key]:
            raise AppOpsError(f"{where}: {key!r} must be a non-empty string")
    if table.get("load_errors"):
        raise AppOpsError(f"{where}: app modules failed to load when it was exported: {table['load_errors']}")
    if table.get("problems"):
        raise AppOpsError(f"{where}: the export listed problems: {list(table['problems'])}")
    vm = table.get("vm") or {}
    if not isinstance(vm.get("root"), str) or not vm["root"].startswith("/") or not isinstance(vm.get("package"), str) \
            or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", vm["package"]):
        raise AppOpsError(f"{where}: vm.root must be an absolute VM path and vm.package a module name, got {vm}")
    ops = _rows(table, where)
    rows = [{"name": o.name, "class": o.cls, "args": list(o.args), "optional": list(o.optional),
             "internal": o.internal, "long_running": o.long_running} for o in ops.values()]
    got = table_sha256(rows)
    if got != table["table_sha256"]:
        raise AppOpsError(f"{where}: table_sha256 {table['table_sha256']} does not match its own ops ({got}); "
                          "export it again")
    tools: dict[str, str] = {}
    host: set[str] = set()
    for tname, t in (table.get("tools") or {}).items():
        if not isinstance(t, Mapping):
            raise AppOpsError(f"{where}: tool {tname!r} is not an object")
        if t.get("runs_on") == "host":
            host.add(str(tname))
            continue
        if t.get("runs_on") != "vm" or t.get("op") not in ops:
            raise AppOpsError(f"{where}: tool {tname!r} runs on {t.get('runs_on')!r} with op {t.get('op')!r}, "
                              "which is not an op of the table")
        if str(tname) in ops:
            raise AppOpsError(f"{where}: tool {tname!r} has the name of an op")
        tools[str(tname)] = str(t["op"])
    if "core.ping" not in ops or ops["core.ping"].cls != "read":
        raise AppOpsError(f"{where}: the table has no read op core.ping")
    pkg = (root / str(spec["package_dir"])).resolve()
    if not (pkg / "core.py").is_file() or not (pkg / "__init__.py").is_file():
        raise AppOpsError(f"desktop.app_ops.package_dir {pkg}: needs core.py and __init__.py")
    m = _VERSION_LINE.search((pkg / "core.py").read_text(encoding="utf-8"))
    if not m or m.group(1) != table["version"]:
        raise AppOpsError(f"{where}: version {table['version']!r} but {pkg / 'core.py'} has "
                          f"{m.group(1) if m else None!r}; export the table again")
    files = tuple((p.name, _file_sha256(p)) for p in sorted(pkg.glob("*.py")) if not p.name.startswith("test"))
    codes = table.get("error_codes") or {}
    if not isinstance(codes, Mapping) or not all(isinstance(k, str) and isinstance(v, str) for k, v in codes.items()):
        raise AppOpsError(f"{where}: error_codes must map codes to sentences")
    python = str(spec.get("python") or DEFAULT_PYTHON)
    if not python.startswith("/"):
        raise AppOpsError(f"desktop.app_ops.python must be an absolute VM path, got {python!r}")
    after = spec.get("snapshot_after") or []
    if not isinstance(after, list) or not all(isinstance(a, str) and a for a in after):
        raise AppOpsError(f"desktop.app_ops.snapshot_after must be a list of app ids, got {after!r}")
    no_snap = [a for a in after if f"{a}.snapshot" not in ops or ops[f"{a}.snapshot"].cls != "read"]
    if no_snap:
        raise AppOpsError(f"desktop.app_ops.snapshot_after: {no_snap} have no read op <app>.snapshot in {path}")
    jobs = _job_settings(spec.get("jobs"))
    manifest = spec.get("image_manifest")
    if manifest is not None and (not isinstance(manifest, str) or not manifest.startswith("/")):
        raise AppOpsError(f"desktop.app_ops.image_manifest must be an absolute VM path, got {manifest!r}")
    auth = spec.get("auth", False)
    if not isinstance(auth, bool):
        raise AppOpsError(f"desktop.app_ops.auth must be true or false, got {auth!r}")
    passthrough = _passthrough(spec.get("output_passthrough"), ops)
    return WorldOps(format=table["format"], version=table["version"], protocol=table["protocol"],
                    table_sha256=table["table_sha256"], vm_root=vm["root"].rstrip("/") or "/", package=vm["package"],
                    python=python, ops=MappingProxyType(ops), tools=MappingProxyType(tools),
                    host_tools=frozenset(host), package_files=files, source_dir=str(pkg),
                    op_table_path=str(path), op_table_file_sha256=_file_sha256(path),
                    error_codes=MappingProxyType(dict(codes)), snapshot_after=frozenset(after),
                    jobs=jobs, image_manifest=manifest, passthrough=passthrough, auth_wanted=auth)


def _passthrough(raw: Any, ops: Mapping[str, WorldOp]) -> Mapping[str, tuple[str, ...]]:
    """``desktop.app_ops.output_passthrough`` ({apps, keys}) as app: keys.

 Raises:
 AppOpsError: not a mapping of apps and keys, an app with no op in the table, or a key outside
 PASSTHROUGH_KEYS.
 """
    if raw is None:
        return MappingProxyType({})
    if not isinstance(raw, Mapping) or set(raw) != {"apps", "keys"}:
        raise AppOpsError(f"desktop.app_ops.output_passthrough must be {{apps: [...], keys: [...]}}, got {raw!r}")
    apps, keys = raw["apps"], raw["keys"]
    if not isinstance(apps, list) or not apps or not all(isinstance(a, str) and a for a in apps):
        raise AppOpsError(f"desktop.app_ops.output_passthrough.apps must be a list of app ids, got {apps!r}")
    if not isinstance(keys, list) or not keys or any(k not in PASSTHROUGH_KEYS for k in keys):
        raise AppOpsError(f"desktop.app_ops.output_passthrough.keys must be taken from {list(PASSTHROUGH_KEYS)}, "
                          f"got {keys!r}")
    known = {o.app for o in ops.values()}
    unknown = sorted(a for a in apps if a not in known)
    if unknown:
        raise AppOpsError(f"desktop.app_ops.output_passthrough.apps {unknown} have no op in the op table")
    return MappingProxyType({a: tuple(dict.fromkeys(keys)) for a in apps})


def _job_settings(raw: Any) -> Mapping[str, Any]:
    """``desktop.app_ops.jobs`` over ``JOB_DEFAULTS`` (: the lane's job limits are the world's).

 Raises:
 AppOpsError: an unknown key, a time that is not a positive number, a failure count below 1, a lock wait
 outside 0 to 120 s, or a ``watch`` that is not true or false.
 """
    if raw is None:
        return JOB_DEFAULTS
    if not isinstance(raw, Mapping):
        raise AppOpsError(f"desktop.app_ops.jobs must be a mapping of {sorted(JOB_DEFAULTS)}, got {raw!r}")
    unknown = sorted(set(raw) - set(JOB_DEFAULTS))
    if unknown:
        raise AppOpsError(f"desktop.app_ops.jobs: unknown keys {unknown}; known: {sorted(JOB_DEFAULTS)}")
    out = {**dict(JOB_DEFAULTS), **dict(raw)}

    def num(v: Any) -> bool:
        return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)

    if not all(num(out[k]) and out[k] > 0 for k in ("poll_s", "max_s")):
        raise AppOpsError(f"desktop.app_ops.jobs: poll_s and max_s must be positive numbers, got {raw!r}")
    if not num(out["lock_wait_s"]) or not 0 <= out["lock_wait_s"] <= MAX_LOCK_WAIT_S:
        raise AppOpsError(f"desktop.app_ops.jobs.lock_wait_s must be from 0 to {MAX_LOCK_WAIT_S:.0f} s")
    if isinstance(out["max_failures"], bool) or not isinstance(out["max_failures"], int) or out["max_failures"] < 1:
        raise AppOpsError("desktop.app_ops.jobs.max_failures must be a whole number from 1")
    if not isinstance(out["watch"], bool):
        raise AppOpsError("desktop.app_ops.jobs.watch must be true or false")
    for k in ("poll_s", "max_s", "lock_wait_s"):
        out[k] = float(out[k])
    return MappingProxyType(out)
