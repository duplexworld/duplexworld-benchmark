# calc task expansion per seed from the world's seed table, sidecars verified (harness C-23; brief R-1)
"""Calc tasks of a desktop-VM world (harness C-23).

The world's tasks file (``desktop.paths.tasks``) holds one seed-neutral base entry whose id is
``desktop.base_task_id``. ``get_tasks`` expands it into one tau2 task per key of the seed table
(``desktop.paths.seeds``, ``["seeds"]``), ``<base_task_id>__<seed>``. Each expanded task:

- has ``initial_state.initialization_actions[0].arguments = {"osworld_task": <absolute sidecar path>,
 "seed": <seed>}``; the ``osworld_setup`` action itself is a no-op intercepted by ``CalcRuntime`` at P2;
- exists only if the seed's sidecar loads and verifies (absolute paths, sha pins of input, gold, calc_ops.py
 and notify.py) and its seed id, input and gold sha256 and notification block equal the seed table (fail
 closed, ``SidecarError``);
- has ``user_scenario.instructions.known_info`` blanked (None) and ``user_tools`` dropped (None): a desktop
 world's user takes its content from the world's prompts, never from the task, and pointing is the
 ``ui_actions`` side channel, never a tau2 user tool (RV7 A-15).

The bare base id is not runnable (``CalcTaskError`` listing the seeded ids). Splits: ``base`` (all),
``pilot`` (the seed of ``desktop.pilot_scenario``), ``decision`` (seeds with the notification on),
``control`` (seeds with it off). The seed table is the ONLY seed table (brief R-1): this module keeps no seed
value, it reads them; ``user_seed_slots`` is the one way the user's ``UserSeedSlots`` are built from it, with
exactly the keys of ``desktop.user_seed_keys`` (USER_SIM 9).

Every function takes an optional ``call`` (``tau2.desktop.DesktopCall``); the default is the active call.

Scenario tasks (ComputerUseWorld HARNESS_BRIDGE.md slice 9): a world that names ``desktop.scenario_tasks.setup``
gets, besides its seed table file, one seed per scenario that the file does not hold, built in memory from the
scenario file by ``tau2.desktop.scenario_task`` (seed row, sidecar and task; the world's setup builds the start at
P2). The file's seeds, and every world without that hook, read exactly as before.
"""

import copy
import json
import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

from tau2.data_model.tasks import Task
from tau2.domains.calc.errors import CalcTaskError, SidecarError
from tau2.domains.calc.sidecar import load_sidecar
from tau2.orchestrator.calc_types import UserSeedSlots

if TYPE_CHECKING:
    from tau2.desktop.call import DesktopCall

__all__ = [
    "TASK_ID_SEPARATOR",
    "SPLITS",
    "base_task_id",
    "load_seed_table",
    "seed_ids",
    "seed_record",
    "task_id_for_seed",
    "seed_from_task_id",
    "user_seed_slots",
    "load_base_task",
    "get_sidecar",
    "expand_task",
    "get_tasks",
    "get_tasks_split",
]

TASK_ID_SEPARATOR = "__"
SPLITS: tuple[str, ...] = ("base", "pilot", "decision", "control")


def _call(call: Optional["DesktopCall"]) -> "DesktopCall":
    if call is not None:
        return call
    from tau2.desktop.call import active_call

    return active_call()


def _load_json(path: Any) -> Any:
    with open(path) as f:
        return json.load(f)


def base_task_id(call: Optional["DesktopCall"] = None) -> str:
    value = _call(call).desktop_value("base_task_id")
    if not value:
        raise CalcTaskError("world.yaml desktop.base_task_id is not set")
    return str(value)


# ------------------------------------------------------------------ the seed table (brief R-1)
def load_seed_table(call: Optional["DesktopCall"] = None) -> dict[str, Any]:
    """The parsed seed table (a fresh copy on every call; callers may not mutate the file).

 With scenario tasks (``desktop.scenario_tasks.setup``) it also holds a row per scenario the file does not have
 (``tau2.desktop.scenario_task.seed_record``), after the file's rows."""
    call = _call(call)
    path = call.desktop_path("seeds")
    table = _load_json(path)
    if not isinstance(table, dict) or not isinstance(table.get("seeds"), dict) or not table["seeds"]:
        raise CalcTaskError(f"{path} has no seeds mapping")
    from tau2.desktop import scenario_task

    if scenario_task.enabled(call):  # slice 9: a seed per scenario the file does not hold
        keys = tuple(call.desktop_value("user_seed_keys") or ())
        try:
            for seed, sid in scenario_task.scenario_seeds(call, table["seeds"]).items():
                try:
                    table["seeds"][seed] = scenario_task.seed_record(call, sid, keys)
                except Exception as e:  # noqa: BLE001
                    # another scenario's half-written file is skipped; the call's own fails closed
                    if sid == getattr(call, "scenario", None):
                        raise
                    from loguru import logger

                    logger.warning(f"{call.name}: scenario {sid} skipped, its task cannot be built: {e}")
        except Exception as e:  # noqa: BLE001 - a scenario file the task builder cannot read
            raise CalcTaskError(f"{call.name}: a scenario task could not be built: {e}") from e
    return table


def seed_ids(table: Optional[Mapping[str, Any]] = None, call: Optional["DesktopCall"] = None) -> list[str]:
    """Seed ids in seed-table order."""
    table = load_seed_table(call) if table is None else table
    return list(table["seeds"].keys())


def seed_record(seed: str, table: Optional[Mapping[str, Any]] = None, call: Optional["DesktopCall"] = None) -> dict[str, Any]:
    """A deep copy of ``seeds[seed]`` of the seed table.

 Raises:
 CalcTaskError: for an unknown seed id, listing the valid ones.
 """
    table = load_seed_table(call) if table is None else table
    seeds = table["seeds"]
    if seed not in seeds:
        raise CalcTaskError(f"unknown calc seed {seed!r}; the seed table has {list(seeds)}")
    return copy.deepcopy(seeds[seed])


def user_seed_slots(seed: str, table: Optional[Mapping[str, Any]] = None, call: Optional["DesktopCall"] = None) -> UserSeedSlots:
    """``UserSeedSlots`` from exactly the world's ``desktop.user_seed_keys`` (USER_SIM 9).

 Nothing else from the record (gold-derived totals, row order, rows, gold paths) is read.
 """
    call = _call(call)
    keys = list(call.desktop_value("user_seed_keys") or ())
    for need in ("seed", "notification"):  # notify_fallback_s is optional: only a plot that times its pop-up uses it
        if need not in keys:
            raise CalcTaskError(f"desktop.user_seed_keys must include {need!r}")
    rec = seed_record(seed, table, call)
    missing = [k for k in keys if k not in rec]
    if missing:
        raise CalcTaskError(f"seed table [{seed!r}] lacks the user seed keys {missing}")
    if rec["seed"] != seed:
        raise CalcTaskError(f"seed table [{seed!r}].seed is {rec['seed']!r}")
    return UserSeedSlots(**{k: rec[k] for k in keys})


# ------------------------------------------------------------------ task ids (C-23)
def task_id_for_seed(seed: str, call: Optional["DesktopCall"] = None) -> str:
    """``<base_task_id>__<seed>``."""
    return f"{base_task_id(call)}{TASK_ID_SEPARATOR}{seed}"


def seed_from_task_id(task_id: str, table: Optional[Mapping[str, Any]] = None, call: Optional["DesktopCall"] = None) -> str:
    """The seed id parsed from the suffix after ``__``.

 Raises:
 CalcTaskError: for the bare base id, any other id, or an unknown seed, listing the seeded ids.
 """
    call = _call(call)
    table = load_seed_table(call) if table is None else table
    base = base_task_id(call)
    valid = [task_id_for_seed(s, call) for s in seed_ids(table)]
    if task_id == base:
        raise CalcTaskError(f"{base!r} is not runnable: pick a seeded id, one of {valid}")
    prefix = base + TASK_ID_SEPARATOR
    if not task_id.startswith(prefix) or task_id not in valid:
        raise CalcTaskError(f"unknown calc task id {task_id!r}; valid ids are {valid}")
    return task_id[len(prefix):]


# ------------------------------------------------------------------ sidecars
def _same_path(a: str, b: Any) -> bool:
    return os.path.normpath(os.path.abspath(a)) == os.path.normpath(str(b))


def get_sidecar(
    seed: str,
    *,
    call: Optional["DesktopCall"] = None,
    table: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """``load_sidecar(seed)`` plus the seed-table cross-checks the loader does not make (C-21, C-23).

 Checks beyond the loader: ``calcworld.seed``, ``seed_int``, ``input_sha256``, ``gold_sha256``,
 ``gold_graded_content_sha256`` and ``control_of`` equal the seed table; the gold path is the table's
 ``gold``; the notification block equals the table's ``notification`` (title, body, persist_s) with
 ``fallback_s`` and ``jitter_s`` of the seed, or is disabled for a seed whose ``notification`` is false.

 Raises:
 SidecarError: listing every problem.
 """
    call = _call(call)
    table = load_seed_table(call) if table is None else table
    rec = seed_record(seed, table, call)
    if rec.get("scenario_task"):  # slice 9: built from the scenario file, pins from this call's package
        from tau2.desktop import scenario_task

        return scenario_task.sidecar(call, rec, base_task_id(call))
    sc = load_sidecar(seed, call)
    cw = sc["calcworld"]
    problems: list[str] = []

    def same(name: str, got: Any, want: Any) -> None:
        if got != want:
            problems.append(f"calcworld.{name} {got!r} != seed table {want!r}")

    same("seed", cw.get("seed"), seed)
    for key in ("seed_int", "input_sha256", "gold_sha256", "gold_graded_content_sha256"):
        same(key, cw.get(key), rec.get(key))
    same("control_of", cw.get("control_of"), rec.get("control_of"))
    gold_expected = call.path(rec["gold"])
    if not _same_path(sc["evaluator"]["expected"]["path"], gold_expected):
        problems.append(f"evaluator.expected.path is not {gold_expected}")
    notif = cw.get("notification") or {}
    if rec["notification"]:
        same("notification.enabled", notif.get("enabled"), True)
        text = rec.get("notification_text") or table["notification"]  # a seed's own pop-up text, else the table's
        for key in ("title", "body", "persist_s"):
            same(f"notification.{key}", notif.get(key), text[key])
        if "notify_fallback_s" in rec:  # only seeds whose pop-up has a fallback time carry it
            same("notification.fallback_s", notif.get("fallback_s"), rec.get("notify_fallback_s"))
        same("notification.jitter_s", notif.get("jitter_s"), rec.get("notify_jitter_s"))
    else:
        same("notification.enabled", notif.get("enabled"), False)
    if problems:
        raise SidecarError(f"{cw.get('sidecar_source')}: " + "; ".join(problems))
    return sc


# ------------------------------------------------------------------ expansion
def load_base_task(call: Optional["DesktopCall"] = None) -> dict[str, Any]:
    """The single base entry of the world's tasks file (id ``desktop.base_task_id``)."""
    call = _call(call)
    path = call.desktop_path("tasks")
    entries = _load_json(path)
    base = base_task_id(call)
    if not isinstance(entries, list) or len(entries) != 1 or entries[0].get("id") != base:
        raise CalcTaskError(f"{path} must hold exactly one entry with id {base!r}")
    return entries[0]


def expand_task(base: Mapping[str, Any], seed: str, sidecar: Mapping[str, Any], call: Optional["DesktopCall"] = None,
                table: Optional[Mapping[str, Any]] = None) -> Task:
    """One seeded tau2 task from the base entry and a loaded (absolute, verified) sidecar (C-23)."""
    want = base_task_id(call)
    data = copy.deepcopy(dict(base))
    if data.get("id") != want:
        raise CalcTaskError(f"base entry id must be {want!r}, got {data.get('id')!r}")
    source = sidecar["calcworld"]["sidecar_source"]
    if not os.path.isabs(source):
        raise CalcTaskError(f"sidecar_source {source!r} is not absolute")
    if sidecar["calcworld"].get("scenario_task"):  # slice 9: the scenario's own task
        from tau2.desktop import scenario_task

        rec = seed_record(seed, table=table, call=call)  # the caller's table, one snapshot
        return scenario_task.task(_call(call), base, rec, source, task_id_for_seed(seed, call))
    actions = ((data.get("initial_state") or {}).get("initialization_actions")) or []
    setup = [a for a in actions if a.get("func_name") == "osworld_setup"]
    if len(actions) != 1 or len(setup) != 1:
        raise CalcTaskError("base entry must have exactly one initialization action, osworld_setup")
    data["id"] = task_id_for_seed(seed, call)
    setup[0]["arguments"] = {"osworld_task": source, "seed": seed}
    # a seed graded by its own rules (an OSWorld task's evaluator): its assertions mirror those rules, one
    # per rule with the sidecar's id and label, not the base entry's
    rule_ids = list(sidecar["calcworld"].get("rule_ids") or [])
    labels = list(sidecar["calcworld"].get("rule_labels") or [])
    crit = data.get("evaluation_criteria") or {}
    base_ids = [str(a.get("message", "")).split(" ", 1)[0] for a in crit.get("env_assertions") or []]
    if rule_ids and base_ids != rule_ids:
        if len(labels) != len(rule_ids):
            raise CalcTaskError(f"sidecar of seed {seed!r}: {len(rule_ids)} rule ids but {len(labels)} rule labels")
        crit["env_assertions"] = [
            {"env_type": "assistant", "func_name": "osworld_rule",
             "arguments": {"rule_index": i, "subgoal": rid, "weight": 1.0}, "assert_value": True,
             "message": f"{rid} {label}"}
            for i, (rid, label) in enumerate(zip(rule_ids, labels))
        ]
    instructions = data["user_scenario"]["instructions"]
    if isinstance(instructions, dict):
        instructions["known_info"] = None
    data.pop("user_tools", None)
    return Task.model_validate(data)


def get_tasks(task_split_name: Optional[str] = None, *, call: Optional["DesktopCall"] = None) -> list[Task]:
    """All seeded tasks of the call's world, or those of one split (tau2 domain ``get_tasks`` signature).

 Fails closed: any sidecar that does not verify raises ``SidecarError``.
 """
    call = _call(call)
    table = load_seed_table(call)
    if task_split_name is not None and task_split_name not in SPLITS:
        raise CalcTaskError(f"invalid calc task split {task_split_name!r}; valid splits are {list(SPLITS)}")
    wanted = None if task_split_name is None else set(_splits(table, call)[task_split_name])
    base = load_base_task(call)
    tasks: list[Task] = []
    for seed in seed_ids(table):
        task_id = task_id_for_seed(seed, call)
        if wanted is not None and task_id not in wanted:
            continue
        # the same table for the record, so a scenario file rewritten mid-load (skipped in one
        # load, read in another) cannot make a listed seed unknown
        tasks.append(expand_task(base, seed, get_sidecar(seed, call=call, table=table), call, table=table))
    return tasks


def _splits(table: Mapping[str, Any], call: "DesktopCall") -> dict[str, list[str]]:
    from tau2.desktop.call import _scenario_doc, scenario_key

    seeds = table["seeds"]
    pilot_scenario = call.desktop_value("pilot_scenario")
    if not pilot_scenario:
        raise CalcTaskError("world.yaml desktop.pilot_scenario is not set")
    pilot = scenario_key(_scenario_doc(call.world, str(pilot_scenario)))
    if pilot not in seeds:
        raise CalcTaskError(f"the seed table has no pilot seed {pilot!r}")
    return {
        "base": [task_id_for_seed(s, call) for s in seeds],
        "pilot": [task_id_for_seed(pilot, call)],
        "decision": [task_id_for_seed(s, call) for s, rec in seeds.items() if rec["notification"]],
        "control": [task_id_for_seed(s, call) for s, rec in seeds.items() if not rec["notification"]],
    }


def get_tasks_split(*, call: Optional["DesktopCall"] = None) -> dict[str, list[str]]:
    """Split name to task ids: ``base``, ``pilot``, ``decision``, ``control`` (C-23)."""
    call = _call(call)
    return _splits(load_seed_table(call), call)
