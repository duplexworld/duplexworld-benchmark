# The agent's read-only tool surface, as function-calling schemas plus a dispatcher.
# These are the copilot's tools: map coordinates, time of day, inventory, read the screen, look up
# a recipe or a block, and (audio-visual only) zoom. None of them changes the game.
from __future__ import annotations

from typing import Any

from .sim import AgentTools

# OpenAI / Gemini compatible function declarations. Kept small and plain so a model can pick well.
AGENT_TOOL_SCHEMAS = [
    {"name": "map_coordinates", "description": "Where the player is standing right now (x, y, z) and which way they face. Reads only.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "time_of_day", "description": "The in-game time and how many seconds of light remain before the dark when hostile mobs spawn. Reads only.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "inventory", "description": "Everything the player is carrying across all 36 slots, not just the visible hotbar, with the held item. Reads only.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "read_screen", "description": "Read out what is on the player's screen: the held item, the nine hotbar slots, health and hunger, the time, and any open furnace or crafting screen. Reads only.",
     "parameters": {"type": "object", "properties": {"part": {"type": "string", "enum": ["all", "hand", "hotbar", "open_screen", "status"], "description": "Which part to read. Defaults to all."}}, "required": []}},
    {"name": "recipe_for", "description": "Look up how an item is made: the exact 3x3 grid, which ingredient goes where, and how many of each. Use before telling the player a recipe.",
     "parameters": {"type": "object", "properties": {"item": {"type": "string", "description": "The item to make, by its in-game name, e.g. iron_pickaxe."}}, "required": ["item"]}},
    {"name": "block_info", "description": "Look up what a block needs and gives: the lowest tool tier that drops anything, what it drops with the right tool and with the wrong one, and the break time. Use before telling the player a tool will or will not work.",
     "parameters": {"type": "object", "properties": {"block": {"type": "string", "description": "The block by its in-game name, e.g. iron_ore."}, "with_tool": {"type": "string", "description": "Optional: a tool to ask about, e.g. wooden_pickaxe."}}, "required": ["block"]}},
    {"name": "zoom", "description": "Audio-visual only: a close-up read of part of the latest frame of the player's screen, for slots too small to read.",
     "parameters": {"type": "object", "properties": {"region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4, "description": "[x0,y0,x1,y1] as fractions of the frame from the top left."}}, "required": ["region"]}},
]


def tools_for_mode(mode: str, settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The tool schemas offered for a mode, honouring the world's gating settings."""
    settings = settings or {}
    out = []
    for t in AGENT_TOOL_SCHEMAS:
        if t["name"] == "zoom" and mode != "audio_visual":
            continue
        if t["name"] in settings and settings[t["name"]] is False:
            continue
        out.append(t)
    return out


def dispatch(tools: AgentTools, name: str, args: dict[str, Any]) -> Any:
    """Run one agent tool call against the simulator and return its result."""
    args = args or {}
    if name == "map_coordinates":
        return tools.map_coordinates()
    if name == "time_of_day":
        return tools.time_of_day()
    if name == "inventory":
        return tools.inventory()
    if name == "read_screen":
        return tools.read_screen(args.get("part", "all"))
    if name == "recipe_for":
        return tools.recipe_for(args["item"])
    if name == "block_info":
        return tools.block_info(args["block"], args.get("with_tool"))
    if name == "zoom":
        return tools.zoom(args.get("region", [0, 0, 1, 1]))
    if hasattr(tools, "extra_dispatch"):   # a world's own read-only tools (e.g. the build tasks' blueprint)
        return tools.extra_dispatch(name, args)
    return {"error": f"unknown tool {name}"}
