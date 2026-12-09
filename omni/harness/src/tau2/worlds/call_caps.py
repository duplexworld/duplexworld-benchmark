# the one per-call cap: 10 minutes in every world, no money or turn caps per call
"""Check that every world's config holds the one per-call cap: 600 s of call time (10 minutes; briefly 1200), the same for every task and level.

Plain version: a run for the paper may only end on time (10 minutes), never on a per-call dollar limit or a turn
count. This walks every world's ``config/`` folder (world.yaml and every scenario yaml) and fails loudly on anything
else. The shared ledger's TOTAL caps (CUW ``ledger_cap_usd``/``ledger_cap_runs``, the worlds' ``ledger_cap_usd``) are
spend controls across runs, not per-call caps, and are not checked.

Rules (every key, at any depth, in any yaml under ``worlds/<world>/config``):

- a time cap key (``max_call_s``, ``horizon_s``) must be 600;
- a per-call money key (``budget_usd``, ``cap_usd_per_episode``) must be null, except where the world uses it only as a
 ledger reservation and its stop is switched off (``RESERVATION_ONLY`` below, with the switch that proves it);
- a per-call turn key (``max_turns``, ``max_student_turns``, ``max_user_turns``) must be null (the runtimes keep a loop
 guard far above anything 10 minutes can reach);
- the calc-domain launchers must pass ``--max-steps-seconds 610 --timeout 1400``;
- a world's ``tool_caps`` block in ``config/world.yaml`` (the two tool-call caps, see
 ``tau2.worlds.tool_caps``) may hold only ``total``, ``per_tool`` and ``per_tool_exceptions``, each a whole number
 >= 1; the tool-call caps are the one sanctioned per-call count limit besides the time cap.

 python -m tau2.worlds.call_caps # exit 1 and every problem listed, or "ok"
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml

CALL_CAP_S = 600.0
# A per-world exception to the one cap, one line per world (as the tool caps' per_tool_exceptions). A world named here
# holds this cap instead of CALL_CAP_S in its config, and its runtime reads it with call_cap_s(world).
CAP_EXCEPTIONS: dict[str, float] = {
    # "pedestrianworld": 1200.0,
}


def call_cap_s(world: str) -> float:
    """The call cap of one world (CALL_CAP_S unless an exception names it)."""
    return float(CAP_EXCEPTIONS.get(str(world), CALL_CAP_S))
TIME_KEYS = {"max_call_s", "horizon_s"}
MONEY_KEYS = {"budget_usd", "cap_usd_per_episode"}
TURN_KEYS = {"max_turns", "max_student_turns", "max_user_turns"}
# worlds whose budget_usd is a ledger or go-ahead reservation only, never a stop; the proof each must hold
RESERVATION_ONLY = {
    "drivingworld": "src/runtime/run.py passes budget_usd=None to every drive (the go-ahead's budget is its reservation)",
}
LAUNCHERS = {  # calc-domain launch scripts and the flags they must pass
    "worlds/computeruseworld/scripts/run_scenario_episode.sh": ("--max-steps-seconds 610", "--timeout 1400"),
    "worlds/computeruseworld/scripts/run_port_episode.sh": ("--max-steps-seconds 610", "--timeout 1400"),
    "harness/scripts/calcworld/run_live_episode.sh": ("--max-steps-seconds 610", "--timeout 1400"),
    "harness/duplex_user/tools/run_lab_episode.sh": ("--max-steps-seconds 610", "--timeout 1400"),
}
ROOT = Path(__file__).resolve().parents[4]  # duplex-world-omni


def _walk(x: Any, path: str = "") -> Iterator[tuple[str, str, Any]]:
    if isinstance(x, dict):
        for k, v in x.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, str(k), v
            yield from _walk(v, p)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _walk(v, f"{path}[{i}]")


def _tool_caps() -> Any:
    """``tau2.worlds.tool_caps`` loaded from beside this file, so the check runs as a plain script (no tau2 import)."""
    import importlib.util

    mod = sys.modules.get("tau2.worlds.tool_caps")
    if mod is not None:
        return mod
    spec = importlib.util.spec_from_file_location("_call_caps_tool_caps", Path(__file__).with_name("tool_caps.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # a dataclass looks its module up while it is defined
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def check_world(world_dir: Path) -> list[str]:
    """Every problem in one world's config folder (empty when it holds the one cap)."""
    problems: list[str] = []
    name = world_dir.name
    cfg = world_dir / "config"
    if not cfg.is_dir():
        return problems
    if (cfg / "world.yaml").is_file():  # the tool-call caps block
        tc = _tool_caps()
        try:
            block = (yaml.safe_load((cfg / "world.yaml").read_text(encoding="utf-8")) or {}).get(tc.KEY)
        except (yaml.YAMLError, AttributeError):
            block = None  # reported below as not valid yaml
        problems += [f"{name}/config/world.yaml: {p}" for p in tc.check_block(block)]
    for f in sorted(cfg.rglob("*.y*ml")):
        if f.name == "go_aheads.yaml" or f.name == "go_ahead.yaml":
            continue  # approvals: their budgets are reservations against each approval's total cap
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            problems.append(f"{f.relative_to(ROOT)}: not valid yaml ({e})")
            continue
        for p, k, v in _walk(data):
            where = f"{f.relative_to(ROOT)}: {p}"
            if k in TIME_KEYS and not isinstance(v, (dict, list)):
                cap = call_cap_s(name)  # a named exception, else the one cap
                if v is None or float(v) != cap:
                    problems.append(f"{where} = {v!r}, must be {cap:g} (the call cap)")
            elif k == "max_call_s_ceiling" and v is not None and float(v) != CALL_CAP_S:
                problems.append(f"{where} = {v!r}, must be {CALL_CAP_S:g}")
            elif k in MONEY_KEYS and v is not None and name not in RESERVATION_ONLY:
                problems.append(f"{where} = {v!r}, must be null (no per-call money cap)")
            elif k in TURN_KEYS and v is not None:
                problems.append(f"{where} = {v!r}, must be null (no per-call turn cap)")
    return problems


def check_launchers(root: Path = ROOT) -> list[str]:
    problems = []
    for rel, flags in LAUNCHERS.items():
        p = root / rel
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        for flag in flags:
            if flag not in text:
                problems.append(f"{rel}: must pass {flag}")
        for m in re.finditer(r"--max-steps-seconds (\d+)|--timeout (\d+)", text):
            v = m.group(1) or m.group(2)
            if v not in ("610", "1400"):
                problems.append(f"{rel}: {m.group(0)} (must be --max-steps-seconds 610 / --timeout 1400)")
    return problems


def check_all(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    for w in sorted((root / "worlds").iterdir()):
        if w.is_dir():
            problems += check_world(w)
    return problems + check_launchers(root)


def assert_call_caps(world_dir: Path | str | None = None) -> None:
    """Raise SystemExit with every problem (one world's, or all) unless the one 10 minute cap holds. Live launchers
 call this before anything is billed."""
    problems = check_world(Path(world_dir)) if world_dir else check_all()
    if problems:
        raise SystemExit("CALL CAP CHECK FAILED (every call must have the one 10 minute cap and no money or turn cap):\n  "
                         + "\n  ".join(problems))


def main() -> int:
    problems = check_all()
    if problems:
        print("CALL CAP CHECK FAILED:\n  " + "\n  ".join(problems))
        return 1
    print(f"ok: every world config holds the one {CALL_CAP_S:g} s call cap, no per-call money or turn caps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
