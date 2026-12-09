# the world functions the harness calls for a scenario task: setup, pop-up plans, point regions (HARNESS_BRIDGE.md slices 6, 7, 9)
"""What the harness asks ComputerUseWorld for when one of its scenarios runs as a call.

Plain version: the harness knows how to run a call on a desktop, but not how this world sets a desktop up, how its
pop-ups are delivered or how each app says where something is on the screen. Those answers already exist in the
world. This module only puts them behind the three
names ``config/world.yaml`` gives the harness (``desktop.scenario_tasks``):

- ``harness_setup(doc, base_url)``: builds the scenario's start on the fresh VM with setup executor (files,
 sites, mail, app ops, windows, front), then uploads ``src/vm/notify.py`` where the pop-up plans run it, and
 returns the setup report (with the disk the VM runs and its clock against the host's, for ``deployment.json``);
- ``harness_popups(doc)``: delivery plan of every pop-up (``vm.notify.scenario_delivery_plans``), each with
 ``timeout_s``, how long the harness lets its show run (an email waits for Thunderbird to list the message);
- ``harness_region(app, reply)``: the box of one ``<app>.locate`` reply in screen pixels, read 
 ``user.regions.region_from_locate`` (the apps answer in two rectangle forms).

Owner: the owner. Nothing here is called by the world's own scripts; the harness's tests call it through the hooks.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping, Optional

WORLD = Path(__file__).resolve().parents[2]
NOTIFY_LOCAL = WORLD / "src" / "vm" / "notify.py"
# how long the harness lets an email pop-up's show run beyond the waits its argv names (notify.py's own start-up,
# the op's dispatch and the reply): the waits are NotifyConfig's email_wait_s, lock_wait_s and email_alert_wait_s
EMAIL_TIMEOUT_MARGIN_S = 10.0

__all__ = ["harness_setup", "harness_popups", "harness_region", "notify_pin"]


def notify_pin() -> dict[str, str]:
    """Where notify.py goes in the VM and the sha256 of the file uploaded there (for the record)."""
    from ..vm.notify import NotifyConfig

    return {"local_path": str(NOTIFY_LOCAL.relative_to(WORLD)), "vm_path": NotifyConfig().script_vm_path,
            "sha256": hashlib.sha256(NOTIFY_LOCAL.read_bytes()).hexdigest()}


def harness_setup(doc: Mapping[str, Any], base_url: str, *, executor: Any = None) -> dict[str, Any]:
    """``desktop.scenario_tasks.setup``: the scenario's start on the fresh VM at ``base_url``; the setup report.

 The report is (``id``, ``ok``, ``steps``, ``image``, ``clock_offset``, ``windows_now``) plus ``notify``
 (the uploaded notify.py and its sha256, read back from the VM). ``ok`` false means the call must not start: the
 harness fails the call closed at P2 with the failed step. ``executor`` is for tests (an object with ``run(plan)``
 and ``client``); by default ``Executor`` on a new ``VMClient``.
 """
    from ..vm.setup import executor as ex

    plan = ex.plan(dict(doc), WORLD)
    if executor is None:
        executor = ex.Executor(ex.VMClient(str(base_url).rstrip("/")))
    report = dict(executor.run(plan))
    if report.get("ok"):
        pin = notify_pin()
        try:
            executor.client.upload(str(NOTIFY_LOCAL), pin["vm_path"])
            got = executor.client.sha256(pin["vm_path"])
        except Exception as e:  # noqa: BLE001 - the report says what failed, the harness fails closed
            got, report["ok"] = None, False
            report.setdefault("steps", {})["notify"] = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        else:
            report.setdefault("steps", {})["notify"] = {"ok": got == pin["sha256"], "result": {**pin, "vm_sha256": got}}
            if got != pin["sha256"]:
                report["ok"] = False
        report["notify"] = {**pin, "vm_sha256": got}
    if report.get("ok"):
        # the post-setup home listing, kept on the VM (/tmp/cuw_home_baseline.tsv): the run bundle and the declared
        # outputs' home sweep compare the end of the call with it (scoring/bundle.py); never fails the setup
        from ..scoring.bundle import write_baseline

        report["home_baseline"] = write_baseline(executor.client)
    return report


def harness_popups(doc: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """``desktop.scenario_tasks.popups``: every pop-up's delivery plan by id, with ``timeout_s`` on an email's (its
 show waits for Thunderbird); banners keep the harness's own execute bound."""
    from ..vm.notify import NotifyConfig, scenario_delivery_plans

    cfg = NotifyConfig()
    plans = scenario_delivery_plans(dict(doc), cfg)
    for plan in plans.values():
        if plan.get("via") == "email":
            plan["timeout_s"] = cfg.email_wait_s + cfg.lock_wait_s + cfg.email_alert_wait_s + EMAIL_TIMEOUT_MARGIN_S
    return plans


def harness_region(app: str, reply: Mapping[str, Any], name: Optional[str] = None) -> dict[str, Any]:
    """``desktop.scenario_tasks.region``: ``{visible, box_px [x0, y0, x1, y1], aim_px [x, y], reason}`` of a locate reply
 (the harness's payload, the receipt's fields at the top), read as the user's own regions are."""
    from ..user.regions import region_from_locate

    r = region_from_locate(name or "region", app, reply)
    if not r.visible:
        return {"visible": False, "box_px": None, "aim_px": None, "reason": getattr(r, "reason", None) or "not visible"}
    return {"visible": True, "box_px": [int(v) for v in r.box_px], "aim_px": [int(v) for v in r.aim_px],
            "reason": None, "form": r.form}
