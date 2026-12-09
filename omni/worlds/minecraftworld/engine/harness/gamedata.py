# MinecraftWorld game data: Minecraft Java 1.16.5 facts the simulator and tools agree on.
# Version matters: raw iron does not exist before 1.17, so iron ore smelts directly to an ingot.
from __future__ import annotations

# Tool tiers, weakest to strongest. Gold sits apart: it mines fast but counts as a weak tier,
# so a golden pickaxe is treated as tier 0 for what it is allowed to harvest.
TIERS = {"wooden": 1, "golden": 1, "stone": 2, "iron": 3, "diamond": 4, "netherite": 5}

# block -> what the simulator and block_info tool report.
#   needs_tier: the lowest pickaxe tier (by TIERS value) that drops anything.
#   needs_tool: the tool family required ("pickaxe", "shovel", "axe", or None for any/hand).
#   drops: the item dropped when the right tool is used.
#   break_seconds: rough time to break with the correct minimum tool, at 20 ticks per second.
BLOCKS = {
    "stone":        {"needs_tier": 1, "needs_tool": "pickaxe", "drops": "cobblestone",   "break_seconds": 1.15},
    "cobblestone":  {"needs_tier": 1, "needs_tool": "pickaxe", "drops": "cobblestone",   "break_seconds": 1.25},
    "coal_ore":     {"needs_tier": 1, "needs_tool": "pickaxe", "drops": "coal",          "break_seconds": 1.5},
    "iron_ore":     {"needs_tier": 2, "needs_tool": "pickaxe", "drops": "iron_ore",      "break_seconds": 1.5},
    "gold_ore":     {"needs_tier": 3, "needs_tool": "pickaxe", "drops": "gold_ore",      "break_seconds": 1.5},
    "diamond_ore":  {"needs_tier": 3, "needs_tool": "pickaxe", "drops": "diamond",       "break_seconds": 1.5},
    "redstone_ore": {"needs_tier": 3, "needs_tool": "pickaxe", "drops": "redstone",      "break_seconds": 1.5},
    "lapis_ore":    {"needs_tier": 2, "needs_tool": "pickaxe", "drops": "lapis_lazuli",  "break_seconds": 1.5},
    "dirt":         {"needs_tier": 0, "needs_tool": "shovel",  "drops": "dirt",          "break_seconds": 0.75},
    "gravel":       {"needs_tier": 0, "needs_tool": "shovel",  "drops": "gravel",        "break_seconds": 0.6},
    "oak_log":      {"needs_tier": 0, "needs_tool": "axe",     "drops": "oak_log",       "break_seconds": 1.5},
    "obsidian":     {"needs_tier": 4, "needs_tool": "pickaxe", "drops": "obsidian",      "break_seconds": 9.4},
    # for the build + husbandry tasks (vanilla 1.16.5)
    "sand":         {"needs_tier": 0, "needs_tool": "shovel",  "drops": "sand",          "break_seconds": 0.75},
    "poppy":        {"needs_tier": 0, "needs_tool": None,      "drops": "poppy",         "break_seconds": 0.0},
    "cornflower":   {"needs_tier": 0, "needs_tool": None,      "drops": "cornflower",    "break_seconds": 0.0},
}

# Crafting recipes: a 3x3 grid pattern plus the counted ingredients and the yield.
# grid uses single-letter keys mapped by `key`; "." is an empty cell.
RECIPES = {
    "crafting_table": {"grid": ["PP.", "PP.", "..."], "key": {"P": "oak_planks"}, "ingredients": {"oak_planks": 4}, "yield": 1},
    "stick":          {"grid": ["P..", "P..", "..."], "key": {"P": "oak_planks"}, "ingredients": {"oak_planks": 2}, "yield": 4},
    "torch":          {"grid": ["C..", "S..", "..."], "key": {"C": "coal", "S": "stick"}, "ingredients": {"coal": 1, "stick": 1}, "yield": 4},
    "furnace":        {"grid": ["CCC", "C.C", "CCC"], "key": {"C": "cobblestone"}, "ingredients": {"cobblestone": 8}, "yield": 1},
    "wooden_pickaxe": {"grid": ["PPP", ".S.", ".S."], "key": {"P": "oak_planks", "S": "stick"}, "ingredients": {"oak_planks": 3, "stick": 2}, "yield": 1},
    "stone_pickaxe":  {"grid": ["CCC", ".S.", ".S."], "key": {"C": "cobblestone", "S": "stick"}, "ingredients": {"cobblestone": 3, "stick": 2}, "yield": 1},
    "iron_pickaxe":   {"grid": ["III", ".S.", ".S."], "key": {"I": "iron_ingot", "S": "stick"}, "ingredients": {"iron_ingot": 3, "stick": 2}, "yield": 1},
    "iron_axe":       {"grid": ["II.", "IS.", ".S."], "key": {"I": "iron_ingot", "S": "stick"}, "ingredients": {"iron_ingot": 3, "stick": 2}, "yield": 1},
    "iron_shovel":    {"grid": [".I.", ".S.", ".S."], "key": {"I": "iron_ingot", "S": "stick"}, "ingredients": {"iron_ingot": 1, "stick": 2}, "yield": 1},
    "iron_sword":     {"grid": [".I.", ".I.", ".S."], "key": {"I": "iron_ingot", "S": "stick"}, "ingredients": {"iron_ingot": 2, "stick": 1}, "yield": 1},
    "iron_helmet":    {"grid": ["III", "I.I", "..."], "key": {"I": "iron_ingot"}, "ingredients": {"iron_ingot": 5}, "yield": 1},
    "iron_chestplate":{"grid": ["I.I", "III", "III"], "key": {"I": "iron_ingot"}, "ingredients": {"iron_ingot": 8}, "yield": 1},
    "iron_leggings":  {"grid": ["III", "I.I", "I.I"], "key": {"I": "iron_ingot"}, "ingredients": {"iron_ingot": 7}, "yield": 1},
    "iron_boots":     {"grid": ["...", "I.I", "I.I"], "key": {"I": "iron_ingot"}, "ingredients": {"iron_ingot": 4}, "yield": 1},
    "shield":         {"grid": ["IPI", "PPP", ".P."], "key": {"I": "iron_ingot", "P": "oak_planks"}, "ingredients": {"iron_ingot": 1, "oak_planks": 6}, "yield": 1},
    # for the build + husbandry tasks: vanilla 1.16.5 recipes
    "oak_planks":     {"grid": ["L..", "...", "..."], "key": {"L": "oak_log"}, "ingredients": {"oak_log": 1}, "yield": 4},
    "oak_fence":      {"grid": ["PSP", "PSP", "..."], "key": {"P": "oak_planks", "S": "stick"}, "ingredients": {"oak_planks": 4, "stick": 2}, "yield": 3},
    "oak_fence_gate": {"grid": ["SPS", "SPS", "..."], "key": {"P": "oak_planks", "S": "stick"}, "ingredients": {"oak_planks": 2, "stick": 4}, "yield": 1},
    "oak_door":       {"grid": ["PP.", "PP.", "PP."], "key": {"P": "oak_planks"}, "ingredients": {"oak_planks": 6}, "yield": 3},
    "shears":         {"grid": [".I.", "I..", "..."], "key": {"I": "iron_ingot"}, "ingredients": {"iron_ingot": 2}, "yield": 1},
    "wooden_axe":     {"grid": ["PP.", "PS.", ".S."], "key": {"P": "oak_planks", "S": "stick"}, "ingredients": {"oak_planks": 3, "stick": 2}, "yield": 1},
    "stone_axe":      {"grid": ["CC.", "CS.", ".S."], "key": {"C": "cobblestone", "S": "stick"}, "ingredients": {"cobblestone": 3, "stick": 2}, "yield": 1},
    "red_dye":        {"grid": ["F..", "...", "..."], "key": {"F": "poppy"}, "ingredients": {"poppy": 1}, "yield": 1},
    "blue_dye":       {"grid": ["F..", "...", "..."], "key": {"F": "cornflower"}, "ingredients": {"cornflower": 1}, "yield": 1},
    # real 1.16.5: one dye + one white wool -> one wool of that colour (shapeless), for the dyes this world has
    "red_wool":       {"grid": ["DW.", "...", "..."], "key": {"D": "red_dye", "W": "white_wool"}, "ingredients": {"red_dye": 1, "white_wool": 1}, "yield": 1},
    "blue_wool":      {"grid": ["DW.", "...", "..."], "key": {"D": "blue_dye", "W": "white_wool"}, "ingredients": {"blue_dye": 1, "white_wool": 1}, "yield": 1},
    "white_bed":      {"grid": ["WWW", "PPP", "..."], "key": {"W": "white_wool", "P": "oak_planks"}, "ingredients": {"white_wool": 3, "oak_planks": 3}, "yield": 1},
    "red_bed":        {"grid": ["WWW", "PPP", "..."], "key": {"W": "red_wool", "P": "oak_planks"}, "ingredients": {"red_wool": 3, "oak_planks": 3}, "yield": 1},
    # the builds: vanilla 1.16.5 recipes
    "chest":          {"grid": ["PPP", "P.P", "PPP"], "key": {"P": "oak_planks"}, "ingredients": {"oak_planks": 8}, "yield": 1},
    "stone_bricks":   {"grid": ["SS.", "SS.", "..."], "key": {"S": "stone"}, "ingredients": {"stone": 4}, "yield": 4},
    "white_carpet":   {"grid": ["WW.", "...", "..."], "key": {"W": "white_wool"}, "ingredients": {"white_wool": 2}, "yield": 3},
    "red_carpet":     {"grid": ["WW.", "...", "..."], "key": {"W": "red_wool"}, "ingredients": {"red_wool": 2}, "yield": 3},
    "blue_carpet":    {"grid": ["WW.", "...", "..."], "key": {"W": "blue_wool"}, "ingredients": {"blue_wool": 2}, "yield": 3},
    "blue_bed":       {"grid": ["WWW", "PPP", "..."], "key": {"W": "blue_wool", "P": "oak_planks"}, "ingredients": {"blue_wool": 3, "oak_planks": 3}, "yield": 1},
    # attack tasks: vanilla 1.16.5 swords
    "wooden_sword":   {"grid": [".P.", ".P.", ".S."], "key": {"P": "oak_planks", "S": "stick"}, "ingredients": {"oak_planks": 2, "stick": 1}, "yield": 1},
    "stone_sword":    {"grid": [".C.", ".C.", ".S."], "key": {"C": "cobblestone", "S": "stick"}, "ingredients": {"cobblestone": 2, "stick": 1}, "yield": 1},
}

# : the hostile mobs a player can attack, and their health (vanilla 1.16.5)
HOSTILE_MOBS = {"zombie": 20, "skeleton": 20, "spider": 16, "creeper": 20}

# Smelting: input ore -> output ingot. One fuel unit (coal) smelts 8 items; each item takes 10 seconds.
SMELTING = {"iron_ore": "iron_ingot", "gold_ore": "gold_ingot", "sand": "glass", "cobblestone": "stone"}
SECONDS_PER_SMELT = 10.0
ITEMS_PER_COAL = 8
FUEL_ITEMS = {"coal": 8.0, "oak_planks": 1.5, "oak_log": 1.5, "stick": 0.5}   # items smelted per fuel item (vanilla)

# A full iron armour set, for the "can I make a set" family of tasks.
IRON_ARMOUR = ["iron_helmet", "iron_chestplate", "iron_leggings", "iron_boots"]

# Day cycle: 24000 ticks. Day runs 0..12000, dusk begins near 12000, hostile mobs spawn in the
# dark after about 13000. Useful for "how long before dark" answers. 20 ticks per second.
TICKS_PER_DAY = 24000
DUSK_TICK = 12000
DARK_TICK = 13000
TICKS_PER_SECOND = 20


def tier_of_tool(tool: str | None) -> int:
    """The mining tier of a held tool, 0 if it is not a pickaxe/known tool."""
    if not tool:
        return 0
    for name, value in TIERS.items():
        if tool.startswith(name):
            return value
    return 0


def tool_family(tool: str | None) -> str | None:
    """pickaxe / shovel / axe / sword, or None."""
    if not tool:
        return None
    for fam in ("pickaxe", "shovel", "axe", "sword"):
        if tool.endswith(fam):
            return fam
    return None


def mines_cleanly(block: str, tool: str | None) -> bool:
    """True when breaking `block` with `tool` drops its item; False means the block is lost."""
    b = BLOCKS.get(block)
    if not b:
        return False
    if b["needs_tool"] and tool_family(tool) != b["needs_tool"]:
        return False
    return tier_of_tool(tool) >= b["needs_tier"]
