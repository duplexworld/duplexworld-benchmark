# one VM session from Python: boot a fresh VM in a slot, build a start, run tool calls through app_ops, fetch files.
"""A VM session: the calls a replay needs.

Plain words: switch on a clean desktop in a numbered slot, lay out a scenario's starting files and windows, play a
list of tool calls the way the agent's tools would run them, then take files back to the host to check them.
Switching it off throws everything away.

 from session import VMSession
 with VMSession(slot=None, owner="b13") as s: # any free pool slot
 s.reset({"files": [...], "windows": [...], "front": "calc"}, apps=["calc"]) # a fresh VM, then the start
 receipts = s.run([{"tool": "calc_write_range", "args": {...}}]) # one reply per call
 data = s.capture("/home/user/Documents/orders.xlsx") # the file's bytes

`reset` reboots the slot from the sealed disk every time (scripts/vm_up.sh --fresh, about 15 s) and then runs the
setup executor (about 8 to 40 s, docs/VM.md section 7). `run` maps each tool to its op through
data/apps/op_table.json (`calc_write_range` -> `calc.write_range`), sends it through core.run in the VM, and for a
long-running op polls the op its receipt names until it is completed or failed. Host-side tools (zoom,
cancel_pending) are not VM ops and come back as skipped. Leaving the `with` block removes the VM.

Transport: tool calls go the agent's way by default, through OSWorld's /run_python (killed after 30 s) with the
harness's 20 s lock wait, so a replay shows what a call would show. `transport="execute"` sends
them through /execute instead (up to 120 s), as the setup executor does for its own provisioning ops.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[2]
sys.path.insert(0, str(HERE))
from executor import VM_ROOT, Executor, SetupError, load_scenario, plan  # noqa: E402
from vmclient import VMClient, slot_url  # noqa: E402

POLL_TIMEOUT_S = 600.0
POLL_EVERY_S = 1.5
LOCK_WAIT_S = 20.0          # config/world.yaml's app_ops lock wait, as the harness sends it
RUN_PYTHON_HTTP_S = 45.0    # the host's wait for /run_python (the VM kills the op's python at 30 s)


APP_IDS = ("calc", "writer", "impress", "thunderbird", "chrome", "vscode", "os", "shotcut", "audacity", "gimp", "vlc",
           "handbrake")


def load_tool_ops(world_root: Path = WORLD) -> dict[str, dict]:
    """{tool name: {op, runs_on, ...}} from data/apps/op_table.json."""
    with open(world_root / "data" / "apps" / "op_table.json", encoding="utf-8") as f:
        return dict(json.load(f).get("tools") or {})


def tool_spec(tools: dict[str, dict], tool: str) -> Optional[dict]:
    """The op table's row for `tool`, or the contract's naming rule when the table does not list it yet (an app tool
 `<app>_<verb>` is the op `<app>.<verb>`; the op table is regenerated  and can lag a new tool)."""
    if tool in tools:
        return tools[tool]
    app, _, verb = (tool or "").partition("_")
    if app in APP_IDS and verb:
        return {"op": "%s.%s" % (app, verb), "runs_on": "vm", "from": "naming rule"}
    return None


def run_python_op(client: VMClient, op: str, args: dict, lock_wait_s: float = LOCK_WAIT_S) -> dict:
    """One op the way the harness sends it: core.run through OSWorld's /run_python (the same code string as
 core.run_python_code). A reply that never came (the VM's 30 s kill, a dead server) is a synthetic failure with
 error code "transport" and effect "unknown", as the harness reads it."""
    req = json.dumps({"op": op, "args": args, "lock_wait_s": float(lock_wait_s), "id": "replay-%s" % op},
                     ensure_ascii=True)
    code = ("import sys; sys.path.insert(0, %r); from cuw_app_ops import core; print(core.run(%r))"
            % (VM_ROOT, req))
    try:
        d = client.run_python(code, timeout=RUN_PYTHON_HTTP_S)
    except Exception as e:  # noqa: BLE001 - a timeout or a refused connection is a transport failure
        d = {"_http": None, "error": "%s: %s" % (type(e).__name__, e)}
    for line in reversed(str(d.get("output") or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                rep = json.loads(line)
            except ValueError:
                continue
            if isinstance(rep, dict) and "status" in rep:
                return rep
    return {"ok": False, "status": "failed", "op": op, "effect": "unknown",
            "error": {"code": "transport", "message": ("http %s: %s %s" % (d.get("_http"), d.get("error") or "",
                                                                          d.get("message") or ""))[-800:]}}


class VMSession:
    """A VM in one ComputerUseWorld slot, used from Python. `slot=None` takes the first free slot of the shared pool
 at the first boot (scripts/vm_up.sh any); a slot another owner holds is never touched (docs/VM.md section 2)."""

    def __init__(self, slot: Optional[int], owner: str, disk: Optional[str] = None, world_root: Path = WORLD,
                 log=lambda m: print(m, file=sys.stderr), keep: bool = False):
        self.slot, self.owner, self.disk, self.world_root, self.log, self.keep = slot, owner, disk, world_root, log, keep
        self.client = VMClient(slot_url(slot)) if slot is not None else None
        self.tools = load_tool_ops(world_root)
        self.timings: dict[str, float] = {}

    # ------------------------------------------------------------------ lifecycle
    def _script(self, name: str, *args: str, slot: Optional[str] = None, timeout: float = 420.0) -> str:
        cmd = [str(self.world_root / "scripts" / name), slot or str(self.slot), "--owner", self.owner, *args]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if p.returncode != 0:
            raise SetupError("%s failed (exit %d): %s" % (name, p.returncode, (p.stderr or p.stdout)[-600:]))
        return p.stdout

    def boot(self) -> float:
        """A brand-new VM from the sealed disk (replaces what this owner had in the slot). Returns the seconds."""
        t0 = time.time()
        args = ["--fresh"] + (["--disk", self.disk] if self.disk else [])
        out = self._script("vm_up.sh", *args, slot=None if self.slot is not None else "any")
        if self.slot is None:
            url = out.strip().splitlines()[-1]
            self.slot = int(url.rsplit(":", 1)[1]) - 15100
            self.client = VMClient(slot_url(self.slot))
            self._executor = None
        self.timings["boot_s"] = round(time.time() - t0, 1)
        return self.timings["boot_s"]

    def down(self) -> None:
        if self.slot is not None:
            self._script("vm_down.sh", timeout=120)

    def __enter__(self) -> "VMSession":
        return self

    def __exit__(self, *exc) -> None:
        if not self.keep:
            try:
                self.down()
            except Exception as e:  # noqa: BLE001 - leaving the block must not hide the original error
                self.log("session: vm_down failed: %s" % e)

    # ------------------------------------------------------------------ start
    def reset(self, start: dict, apps: Optional[list[str]] = None, scenario_id: str = "adhoc",
              boot: bool = True) -> dict:
        """Boot a fresh VM (unless boot=False) and build `start` (a scenario's start block) on it. File sources
 resolve under data/scenarios/<scenario_id>/ as in a scenario. Raises SetupError when a step fails."""
        sc = {"id": scenario_id, "apps": list(apps or []), "start": start}
        p = plan(sc, self.world_root)
        if boot:
            self.boot()
        if self.client is None:
            raise SetupError("no VM yet: reset(boot=True) first, or give a slot")
        ex = Executor(self.client, slot=self.slot, world_root=self.world_root, log=self.log)
        rep = ex.run(p)
        self.timings["setup_s"] = rep.get("s")
        if not rep.get("ok"):
            bad = {k: v for k, v in rep["steps"].items() if not v.get("ok")}
            raise SetupError("setup of %s failed: %s" % (scenario_id, json.dumps(bad)[:1200]))
        self._executor = ex
        return rep

    def reset_scenario(self, scenario: str, boot: bool = True) -> dict:
        """reset from a scenario id under config/scenarios/ (or a YAML path)."""
        sc = load_scenario(scenario, self.world_root)
        return self.reset(sc.get("start") or {}, apps=sc.get("apps"), scenario_id=sc.get("id") or "adhoc",
                          boot=boot)

    # ------------------------------------------------------------------ calls
    def _ex(self) -> Executor:
        ex = getattr(self, "_executor", None)
        if ex is None:
            ex = Executor(self.client, slot=self.slot, world_root=self.world_root, log=self.log)
            ex.report = {"steps": {}}
            ex.install_app_ops()
            self._executor = ex
        return ex

    def op(self, op: str, args: Optional[dict] = None, timeout: float = 120.0, transport: str = "run_python",
           lock_wait_s: float = LOCK_WAIT_S) -> dict:
        """One app_ops op; the reply as core.run gives it (ok or not, never raises on a failed op). `run_python`
 (the default) is the agent's path; `execute` allows up to `timeout` seconds."""
        ex = self._ex()
        if transport == "execute":
            return ex.app_op_reply(op, dict(args or {}), timeout=timeout, lock_wait_s=lock_wait_s)
        if transport != "run_python":
            raise ValueError("transport must be run_python or execute, not %r" % transport)
        return run_python_op(self.client, op, dict(args or {}), lock_wait_s=lock_wait_s)

    def run(self, calls: list[dict], poll_timeout_s: float = POLL_TIMEOUT_S, transport: str = "run_python") -> list[dict]:
        """Tool calls in order ({tool, args}); one reply each, each sent by `transport` (the agent's /run_python by
 default). A long-running op is polled until it ends, and its reply then carries `final` (the poll op's last
 receipt)."""
        out = []
        for call in calls:
            tool = call.get("tool")
            spec = tool_spec(self.tools, tool)
            if spec is None:
                out.append({"ok": False, "tool": tool, "status": "failed",
                            "error": {"code": "unknown_tool", "message": "%s is not in the op table" % tool}})
                continue
            if not spec.get("op") or spec.get("runs_on") != "vm":
                out.append({"ok": True, "tool": tool, "status": "skipped", "receipt": {"summary": "host tool"}})
                continue
            rep = self.op(spec["op"], call.get("args") or {}, transport=transport)
            poll = ((rep.get("detail") or {}).get("poll") if isinstance(rep, dict) else None)
            if rep.get("ok") and poll and (rep.get("receipt") or {}).get("state") == "running":
                rep["final"] = self._poll(poll, poll_timeout_s, transport)
            rep["tool"] = tool
            rep["transport"] = transport
            out.append(rep)
        return out

    def _poll(self, poll: dict, timeout_s: float, transport: str = "run_python") -> dict:
        t0, last = time.time(), {}
        while time.time() - t0 < timeout_s:
            r = self.op(poll["op"], poll.get("args") or {}, transport=transport)
            last = r.get("receipt") or {}
            if last.get("state") not in ("running", None):
                return last
            time.sleep(POLL_EVERY_S)
        return dict(last, state="timeout")

    # ------------------------------------------------------------------ results
    def capture(self, path: str) -> bytes:
        """A file's bytes from the VM."""
        return self.client.fetch_file(path)

    def snapshot(self, app: str, args: Optional[dict] = None) -> dict:
        """<app>.snapshot's receipt (the checker's view of an app, never the agent's: sent through /execute, so a
 large project's snapshot is not cut at 30 s)."""
        rep = self.op("%s.snapshot" % app, args or {}, transport="execute")
        return rep.get("receipt") or {}
