# scenario tasks, a seed record, sidecar and tau2 task built from a scenario file (ComputerUseWorld HARNESS_BRIDGE.md slice 9)
"""A scenario that runs as a task without a hand-built seed table entry or sidecar file.

Plain version: ComputerUseWorld's calls start from two prepared files per scenario, a row of its seed table and an OSWorld
"sidecar" that says how to set the desktop up. A world with many apps (ComputerUseWorld) already says all of that in
its scenario file (``start``, ``popups``, ``point_targets``) and builds the desktop with its own setup code. So for
such a world the harness reads the scenario file and makes the seed row, the sidecar and the task itself, in memory,
every time a call is opened: nothing is written by hand and nothing can go stale.

When it applies: the world names ``desktop.scenario_tasks.setup`` (the world's setup, run on the fresh VM at P2), and the
scenario's number is not a key of the world's seed table file. A scenario that is in the file (ComputerUseWorld's port
of ComputerUseWorld) keeps its file entry, so its calls are unchanged. A world without ``scenario_tasks.setup`` (CalcWorld,
ComputerUseWorld) never reaches this module.

What a scenario task is, compared with a seed table task:

- the seed row (``seed_record``): ``seed`` is the scenario number; ``file`` and ``input_sha256`` are the first
 ``start.files`` entry (the VM path and its pin, checked at P2 after the world's setup), or None when the scenario
 starts from no file; ``notification`` is true when the scenario has pop-ups (so the sham gate shows them), and its
 text is a neutral one (``CHECK_NOTIFICATION``), shown only by the infra gate's own banner check before the call;
 there is no distractor row: every pop-up is delivered from the world's plans (``desktop.scenario_tasks.popups``),
 and the apparatus refuses any other id; ``regions`` stay
 empty here and are located from ``point_targets`` by the world's ``<app>.locate`` ops (``point_regions``);
- the sidecar (``sidecar``): OSWorld's reset with no config steps (the world's setup builds the start), OSWorld's
 no-check metric as its evaluator (``infeasible``, which OSWorld's reset needs and the harness never runs: there is
 no in-call grade, the world grades the record with its own scorer), and the ``calcworld`` block with
 the app ops pins of the package this call loaded, ``scenario_task: true``, ``world_popups`` and the start's front
 window;
- the task (``task``): ``<base_task_id>__<scenario number>``, its user scenario naming the world and the goal (the
 user's real prompt is built by the harness from the scenario's ``user_prompt``), no env assertions.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any, Mapping, Optional

if TYPE_CHECKING:
    from tau2.desktop.call import DesktopCall

__all__ = [
    "FORMAT",
    "SIDECAR_VERSION",
    "enabled",
    "scenario_seeds",
    "seed_record",
    "sidecar",
    "task",
    "point_regions",
    "is_scenario_task",
    "region_kwargs",
    "apparatus_kwargs",
]

FORMAT = "scenario-task/1"
SIDECAR_VERSION = "calcworld-sidecar-1"
POPUP_PERSIST_S = 25.0  # a banner's time on screen before the apparatus closes it (as ComputerUseWorld's)
# the text of the infra gate's own banner check (P4, before the call): neutral, never one of the scenario's pop-ups
CHECK_NOTIFICATION = {"title": "Desktop check", "body": "This message checks where notifications appear.",
                      "persist_s": POPUP_PERSIST_S}
_CACHE = "scenario_task_records"


def enabled(call: "DesktopCall") -> bool:
    """Whether the call's world builds scenario tasks (it names ``desktop.scenario_tasks.setup``)."""
    spec = call.desktop.get("scenario_tasks") or {}
    return isinstance(spec, Mapping) and bool(spec.get("setup"))


def is_scenario_task(sidecar: Optional[Mapping[str, Any]]) -> bool:
    """Whether a loaded sidecar is a scenario task's (``calcworld.scenario_task``)."""
    return bool(((sidecar or {}).get("calcworld") or {}).get("scenario_task"))


def scenario_seeds(call: "DesktopCall", table_seeds: Mapping[str, Any]) -> dict[str, str]:
    """Seed (the scenario number as a string) to scenario id, for every scenario of the world that is not in the
 seed table file. Empty when the world does not build scenario tasks.

 Raises:
 WorldError: two scenarios share a number.
 """
    from tau2.desktop.call import _scenario_doc, scenario_ids, scenario_key
    from tau2.worlds import WorldError

    if not enabled(call):
        return {}
    out: dict[str, str] = {}
    for sid in scenario_ids(call.world):
        try:
            key = scenario_key(_scenario_doc(call.world, sid))
        except WorldError as e:
            # another scenario's file being written (no number yet) must not stop this call;
            # the call's own scenario still fails closed
            if sid == getattr(call, "scenario", None):
                raise
            from loguru import logger

            logger.warning(f"{call.name}: scenario {sid} skipped, its file cannot be read: {e}")
            continue
        if key in table_seeds:
            continue
        if key in out:
            raise WorldError(f"{call.name}: scenarios {out[key]} and {sid} share the number {key}")
        out[key] = sid
    return dict(sorted(out.items(), key=lambda kv: (not kv[0].isdigit(), int(kv[0]) if kv[0].isdigit() else 0, kv[0])))


def _popups(doc: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [p for p in (doc.get("popups") or []) if isinstance(p, Mapping) and p.get("id")]


def _first_file(doc: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """The first start file the call keeps: files staged under /tmp/ are unpacked by the setup and then deleted
 (so the agent's shell cannot read them), so P2 cannot check them."""
    files = [f for f in (doc.get("start") or {}).get("files") or []
             if isinstance(f, Mapping) and not str(f.get("dst") or "").startswith("/tmp/")]
    return files[0] if files else None


def seed_record(call: "DesktopCall", scenario_id: str, user_seed_keys: tuple[str, ...] = ()) -> dict[str, Any]:
    """The seed row of a scenario task (see the module doc). ``user_seed_keys`` (the world's
 ``desktop.user_seed_keys``) are all present: the harness's own (``seed``, ``notification``) with their values,
 the world's others as None (a world that builds scenario tasks takes its user's facts from the scenario)."""
    from tau2.desktop.call import _scenario_doc, scenario_key

    # the call's own scenario as it runs (desktop.hooks.scenario_view: a pop-up switched off is
    # not among world_popups); any other scenario as written
    doc = call.scenario_doc if scenario_id == getattr(call, "scenario", None) else _scenario_doc(call.world, scenario_id)
    seed = scenario_key(doc)
    first = _first_file(doc)
    pops = _popups(doc)
    rec: dict[str, Any] = {k: None for k in user_seed_keys}
    rec.update({
        "seed": seed,
        "seed_int": int(seed) if seed.isdigit() else None,
        "world": call.name,
        "scenario": scenario_id,
        "scenario_task": True,
        "format": FORMAT,
        "input": None,  # the start files are the world setup's (pinned there); the first one is checked at P2
        "file": str(first["dst"]) if first else None,
        "input_sha256": str(first["sha256"]) if first and first.get("sha256") else None,
        "gold": None,
        "gold_sha256": None,
        "gold_graded_content_sha256": None,
        "notification": bool(pops),
        "notify_jitter_s": 0.0,
        "control_of": None,
        "regions": {},
        "world_popups": [str(p["id"]) for p in pops],
        "front_at_start": (doc.get("start") or {}).get("front"),
        "apps": list(doc.get("apps") or []),
    })
    rec["notification_text"] = dict(CHECK_NOTIFICATION)
    return rec


def sidecar(call: "DesktopCall", rec: Mapping[str, Any], base_task_id: str) -> dict[str, Any]:
    """The in-memory sidecar of a scenario task's seed row ``rec`` (absolute paths only; nothing to upload)."""
    from tau2.desktop.call import scenario_file

    scenario_id = str(rec["scenario"])
    source = str(scenario_file(call.world, scenario_id).resolve())
    world = call.app_ops() if callable(getattr(call, "app_ops", None)) else None
    cw: dict[str, Any] = {
        "version": SIDECAR_VERSION,
        "format": FORMAT,
        "world": call.name,
        "task_id": base_task_id,
        "seed": rec["seed"],
        "seed_int": rec["seed_int"],
        "scenario": scenario_id,
        "scenario_task": True,
        "file": rec["file"],
        "input_sha256": rec["input_sha256"],
        "gold_sha256": None,
        "control_of": None,
        "in_call_grade": False,
        "world_popups": list(rec["world_popups"]),
        "windows": {"front_at_start": rec["front_at_start"]},
        "sidecar_source": source,
        "notification": {"enabled": bool(rec["notification"]), "jitter_s": 0.0, "fallback_s": None,
                         **({k: rec["notification_text"][k] for k in ("title", "body", "persist_s")}
                            if rec.get("notification_text") else {})},
    }
    if world is not None:
        cw["app_ops"] = world.sidecar_block()
    return {
        "id": f"{base_task_id}__{rec['seed']}",
        "snapshot": "init_state",
        "instruction": (f"Voice task: the requests are spoken by the simulated user ({call.name} scenario "
                        f"{scenario_id}); there is no written instruction."),
        "source": f"{call.name}:{scenario_id} (scenario task, built from {source})",
        "config": [],  # OSWorld's reset only: the world's setup (desktop.scenario_tasks.setup) builds the start at P2
        "related_apps": list(rec.get("apps") or []),
        # no in-call grade (calcworld.in_call_grade false): the world's scorer grades the record. OSWorld's reset reads
        # evaluator.func, so the sidecar names OSWorld's own no-check metric, never run by the harness
        "evaluator": {"func": "infeasible"},
        "calcworld": cw,
    }


def task(call: "DesktopCall", base: Mapping[str, Any], rec: Mapping[str, Any], sidecar_source: str,
         task_id: str) -> Any:
    """The tau2 ``Task`` of a scenario task: the base entry's shape, this scenario's identity and goal, the
 ``osworld_setup`` action pointing at the scenario (intercepted at P2), no env assertions."""
    from tau2.data_model.tasks import Task
    from tau2.desktop.call import _scenario_doc

    sid = str(rec["scenario"])
    doc = call.scenario_doc if sid == getattr(call, "scenario", None) else _scenario_doc(call.world, sid)
    data = copy.deepcopy(dict(base))
    data["id"] = task_id
    goal = " ".join(str(((doc.get("user_prompt") or {}).get("audio_visual") or {}).get("goal") or "").split())
    data["description"] = {
        "purpose": f"{call.name} scenario {rec['scenario']} (number {rec['seed']}): {doc.get('title') or ''}".strip(),
        "relevant_policies": None,
        "notes": ("Scenario task built by the harness from the scenario file (tau2.desktop.scenario_task); the "
                  "user's prompt is built from its user_prompt, the start by the world's setup hook."),
    }
    data["user_scenario"] = {
        "persona": None,
        "instructions": {
            "domain": call.name,
            "reason_for_call": goal or str(doc.get("title") or rec["scenario"]),
            "known_info": None,
            "unknown_info": None,
            "task_instructions": (f"The user's prompt comes from {call.name}'s config/scenarios/{rec['scenario']}.yaml "
                                  "(user_prompt), composed by the harness's prompt build."),
        },
    }
    data["initial_state"] = {
        "initialization_data": None,
        "initialization_actions": [{"env_type": "assistant", "func_name": "osworld_setup",
                                    "arguments": {"osworld_task": sidecar_source, "seed": rec["seed"]}}],
        "message_history": None,
    }
    data["evaluation_criteria"] = {"actions": None, "env_assertions": [],
                                   **{k: v for k, v in (base.get("evaluation_criteria") or {}).items()
                                      if k not in ("actions", "env_assertions")}}
    data.pop("user_tools", None)
    return Task.model_validate(data)


def point_regions(doc: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The harness's region specs for a scenario's ``point_targets`` (``pt:<name>``): each resolved by its app's
 ``<app>.locate`` with the target's anchor, aimed at the middle; a target whose app the scenario does not
 have is left out (the world's validator refuses such a scenario)."""
    apps = set(doc.get("apps") or [])
    out: dict[str, dict[str, Any]] = {}
    for name, t in sorted((doc.get("point_targets") or {}).items()):
        if not isinstance(t, Mapping) or t.get("app") not in apps or not isinstance(t.get("anchor"), Mapping):
            continue
        anchor = {**dict(t["anchor"]), "aim_x": 0.5, "aim_y": 0.5} if "cell" in t["anchor"] else dict(t["anchor"])
        out[f"pt:{name}"] = {"describe": f"the user's point target {name} ({t['app']})", "app": t["app"],
                             "resolve": {"op": f"{t['app']}.locate", "args": {"anchor": anchor}},
                             "sheet": None, "aim_from": "aim", "may_hide": True,
                             **({"defer_unready": True} if "time" in anchor else {})}  # a media time: no media at P3 is not fatal
    return out


def region_kwargs(call: "DesktopCall", sidecar: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """``RegionResolver`` keyword arguments for a scenario task: the world's ops (any ``<app>.locate`` is a region
 op) and its ``desktop.scenario_tasks.region`` reader. Empty for any other call, so the resolver is built as before."""
    if not is_scenario_task(sidecar):
        return {}
    return {"world_ops": call.app_ops(), "region_fn": call.scenario_task_hook("region")}


def apparatus_kwargs(call: "DesktopCall", sidecar: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """``Apparatus`` keyword arguments for a scenario task: the world's pop-up plans (``desktop.scenario_tasks.popups``) of
 exactly the scenario's pop-ups. Empty for any other call.

 Raises:
 WorldError: the scenario has pop-ups and the world names no ``popups`` hook.
 """
    from tau2.worlds import WorldError

    if not is_scenario_task(sidecar):
        return {}
    ids = list(((sidecar or {}).get("calcworld") or {}).get("world_popups") or [])
    hook = call.scenario_task_hook("popups")
    if hook is None:
        if ids:
            raise WorldError(f"{call.name}: scenario {call.scenario} has pop-ups {ids} but desktop.scenario_tasks.popups "
                             "is not set")
        return {"world_popups": {}}
    plans = dict(hook(copy.deepcopy(call.scenario_doc)) or {})
    return {"world_popups": {k: plans[k] for k in ids if k in plans}}
