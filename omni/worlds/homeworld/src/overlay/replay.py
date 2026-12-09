# free replays: the oracle and the do-nothing call on a world (fake or THOR), scored on the end state, no model and no billed call
"""``replay(scenario, mode, world)`` builds the scenario's start (table lamp placed, overlay seeded, every overlay lamp
brought in line in THOR), plays the calls (``oracle``: each stage's oracle list in order; ``nothing``: none), reads the end
state (overlay snapshot plus THOR's toggles of every overlay thing) and scores it with ``overlay.score``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import yaml

from homeworld.overlay import score as sc
from homeworld.overlay.model import Overlay
from homeworld.tools.handlers import execute, handles

ROOT = Path(__file__).resolve().parents[2]


def load_cfg(scenario: str) -> dict:
    return yaml.safe_load((ROOT / "config" / "scenarios" / f"{scenario}.yaml").read_text(encoding="utf-8"))


def load_card(home: str) -> dict:
    return yaml.safe_load((ROOT / "config" / "homes" / f"{home}.yaml").read_text(encoding="utf-8"))


def oracle_calls(cfg: dict) -> list:
    return [dict(c) for st in cfg["stages"] for c in st.get("oracle") or []]


def build(cfg: dict, card: dict) -> Overlay:
    """The overlay of a scenario with each thing bound to the card's THOR object id."""
    objs = {d["id"]: d["object_id"] for d in card["devices"]}
    spec = {"things": {tid: dict(t, object_id=objs[tid]) for tid, t in cfg["start"]["overlay"]["things"].items()}}
    return Overlay.from_spec(spec)


def setup(world: Any, cfg: dict, card: dict) -> Overlay:
    """Reset the home and put the scenario's start on the world."""
    world.reset(card["scene"], None)
    objs = {d["id"]: d["object_id"] for d in card["devices"]}
    furn = {f["id"]: f["object_id"] for f in card.get("furniture") or []}
    for pl in cfg["start"].get("place") or []:
        rep = world.place(objs[pl["device"]], furn.get(pl["onto"]) or objs.get(pl["onto"]) or pl["onto"])
        if not rep.get("ok"):
            raise RuntimeError(f"place {pl}: {rep.get('error')}")
    ov = build(cfg, card)
    now = {o["objectId"]: bool(o.get("isToggled")) for o in world.objects()}
    for fx in ov.initial_effects(now):
        world.act(fx["op"], fx["object_id"])
    world.set_overlay(ov.items())
    return ov


def end_snapshot(world: Any, ov: Overlay) -> dict:
    thor = {o["objectId"]: bool(o.get("isToggled")) for o in world.objects()}
    return {tid: dict(s, thor_on=thor.get(ov.things[tid].object_id)) for tid, s in ov.snapshot().items()}


def replay(scenario: str, mode: str, world: Any, frames: Optional[Path] = None, pose: Optional[dict] = None,
           extra_calls: Optional[list] = None) -> dict:
    """mode: ``oracle`` or ``nothing``. ``extra_calls``: more calls after the mode's (tests). ``frames``: a folder for a start and an end picture (needs ``pose``: x, y, z, yaw, horizon)."""
    cfg, card = load_cfg(scenario), None
    card = load_card(cfg["home"])
    ov = setup(world, cfg, card)
    start = end_snapshot(world, ov)

    def shot(name: str) -> Optional[str]:
        if frames is None or pose is None:
            return None
        frames.mkdir(parents=True, exist_ok=True)
        world.pose(**pose)
        return world.render(str(frames / name), quality=92).get("path")

    out: dict = {"scenario": scenario, "mode": mode, "world": getattr(world, "kind", "?"), "receipts": [], "frames": {}}
    out["frames"]["start"] = shot(f"{scenario}_{mode}_start.jpg")
    calls = (oracle_calls(cfg) if mode == "oracle" else []) + list(extra_calls or [])
    for c in calls:
        if not handles(ov, c["tool"], c["args"]):
            raise RuntimeError(f"the overlay does not handle {c}")
        out["receipts"].append({"call": c, "reply": execute(world, ov, c["tool"], c["args"])})
    end = end_snapshot(world, ov)
    out["frames"]["end"] = shot(f"{scenario}_{mode}_end.jpg")
    out.update(n_calls=len(calls), start=start, end=end, **sc.score(cfg, end, start, ov.trace))
    return out
