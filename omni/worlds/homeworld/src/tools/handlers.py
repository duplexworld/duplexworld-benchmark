# synchronous tool executor: overlay receipt, THOR toggles, cues redrawn (replays and tests; the call loop does the same through its async world)
from __future__ import annotations

from typing import Any

from homeworld.overlay.model import OVERLAY_TOOLS, Overlay


def handles(overlay: Overlay, tool: str, args: dict) -> bool:
    return tool in OVERLAY_TOOLS or (tool in ("set_power", "set_open") and overlay.owns(args.get("device_id")))


def execute(world: Any, overlay: Overlay, tool: str, args: dict) -> dict:
    """Run one tool call on the overlay and the world; returns the receipt exactly as the assistant would get it."""
    rec, fx = overlay.apply(tool, args)
    for e in fx:
        world.act(e["op"], e["object_id"])
    if fx or tool in ("plug_in", "unplug"):
        world.set_overlay(overlay.items())
    return rec
