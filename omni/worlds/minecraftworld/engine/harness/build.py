# the build + husbandry world for the task form. Long-horizon tasks composed from the public suites (deep research of):
#   ST1 resources and tools (JARVIS-1 / Optimus-1 tech tree: gather -> craft -> smelt, checked in the inventory)
#   ST2/ST3 livestock (MCU's Dye & Shear Sheep, BASALT's animal pen: breed, dye, shear; checked in statistics)
#   ST2/ST3 build (TeamCraft / MineCollab blueprints: every block at its place, checked in the voxels)
# All in the real game (MineStudio, 1.16.5); every mechanic here was tried in the engine (breeding gives
# custom.animals_bred, shearing pickup.<color>_wool, dyeing works, placed blocks show in the voxels at their places).
#
# The player does everything with her own tools; the copilot only reads (inventory, recipes, the blueprint) and talks.
# Plot coordinates the player and the blueprint use: (col, row) from the gold marker block at the plot's near-left
# corner, col to her right, row away from her; height 0 is the ground layer, 1 the layer above it.
from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

from . import gamedata as G
from .stages import MCWorld, LiveTools, norm

PLOT_ORIGIN = (2, 3)        # world (dx, dz) of plot cell (0, 0), relative to the player's start block
WALL_X = -6                 # the rock wall on her right (world x), cells at z 0..5, heights 0..2
TABLE = (4, 0, 0)
FURNACE = (5, 0, 0)
FLOWER_ROW_Z = -2           # flowers grow behind-left of her start
SIDE_PEN = (5, 3)
HOLD = ((6, 6), (7, 8))
GRAZE = (6, 8, 6, 8)        # world x0, x1, z0, z1 the loose sheep stay in when not led into a pen (fenced off) # world (dx, dz) where the pen task's two sheep graze before the pen exists # world (dx, dz) of the side pen's near-right fence corner (3x3 ring, sheep inside)

BUILD_USER_TOOLS = [
    {"name": "select_item", "description": "Hold an item: pick it from your hotbar, or take it out of your bag.",
     "parameters": {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]}},
    {"name": "mine", "description": "Break blocks of this kind from the rock wall on your right, or pick the flowers "
     "behind you, with whatever you are holding, and pick up what drops. Say how many; you keep going until you have "
     "broken that many or one does not break.",
     "parameters": {"type": "object", "properties": {"block": {"type": "string", "description": "e.g. oak log, stone, "
     "iron ore, coal ore, sand, poppy, cornflower"}, "count": {"type": "integer", "description": "how many, default 1"}},
     "required": ["block"]}},
    {"name": "craft", "description": "Make an item from what you carry (at the crafting table if it needs one). Say how "
     "many of the item you want; you craft as many batches as that takes.",
     "parameters": {"type": "object", "properties": {"item": {"type": "string"}, "count": {"type": "integer",
     "description": "how many of the item you want, e.g. 11 fences"}}, "required": ["item"]}},
    {"name": "smelt", "description": "Smelt items in the furnace with fuel you carry (it takes about ten seconds each).",
     "parameters": {"type": "object", "properties": {"item": {"type": "string", "description": "what to smelt or what "
     "you want out, e.g. iron ore, glass"}, "times": {"type": "integer"}}, "required": ["item"]}},
    {"name": "place", "description": "Place one block on the build plot at a cell (col, row) counted from the gold "
     "marker block: col to your right, row away from you; height 0 is on the ground, 1 is on top of that.",
     "parameters": {"type": "object", "properties": {"block": {"type": "string"}, "col": {"type": "integer"},
     "row": {"type": "integer"}, "height": {"type": "integer"}}, "required": ["block", "col", "row"]}},
    {"name": "place_line", "description": "Place a straight line of the same block on the build plot, from one cell to "
     "another (both ends included), at one height.",
     "parameters": {"type": "object", "properties": {"block": {"type": "string"}, "col1": {"type": "integer"},
     "row1": {"type": "integer"}, "col2": {"type": "integer"}, "row2": {"type": "integer"},
     "height": {"type": "integer"}}, "required": ["block", "col1", "row1", "col2", "row2"]}},
    {"name": "break_block", "description": "Break a block you placed on the build plot at a cell (col, row, height) "
     "and pick it back up (e.g. to swap a fence for a gate).",
     "parameters": {"type": "object", "properties": {"col": {"type": "integer"}, "row": {"type": "integer"},
     "height": {"type": "integer"}}, "required": ["col", "row"]}},
    {"name": "feed_sheep", "description": "Hold out wheat to the sheep and feed them.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "shear_sheep", "description": "Shear the sheep with the shears you hold and pick up the wool.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "dye_sheep", "description": "Use a dye on a sheep to colour its wool.",
     "parameters": {"type": "object", "properties": {"color": {"type": "string", "description": "e.g. red, blue"}},
     "required": ["color"]}},
    {"name": "walk_to", "description": "Walk over to a place: the rock wall, the flowers, the crafting table, the "
     "furnace, the build plot or the sheep.",
     "parameters": {"type": "object", "properties": {"place": {"type": "string"}}, "required": ["place"]}},
    {"name": "turn", "description": "Turn where you stand: left, right or around.",
     "parameters": {"type": "object", "properties": {"direction": {"type": "string", "enum": ["left", "right", "around"]}},
     "required": ["direction"]}},
    {"name": "step_inside", "description": "Walk into what you have built on the plot and stand inside it.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    # : only offered when a task lists it in user_tools
    {"name": "attack", "description": "Turn to the nearest mob of that kind (within about 24 blocks), walk up to it and "
     "hit it with what you hold until it dies.",
     "parameters": {"type": "object", "properties": {"mob": {"type": "string", "description": "zombie, skeleton, "
     "spider, creeper, or any"}}, "required": ["mob"]}},
]

# The copilot's edit tools: it can craft for her from what she carries, and put an item in her hand.
# It still cannot mine, smelt, place or walk for her. She is told each time, as a system note ("your copilot ...").
AGENT_EDIT_TOOLS = [
    {"name": "craft", "description": "Craft an item for the player from what she carries (at the crafting table if it "
     "needs one). Say how many of the item you want; it crafts as many batches as that takes. Changes her inventory.",
     "parameters": {"type": "object", "properties": {"item": {"type": "string", "description": "the in-game name, "
     "e.g. oak_fence"}, "count": {"type": "integer", "description": "how many of the item, e.g. 11"}}, "required": ["item"]}},
    {"name": "equip", "description": "Put an item the player carries into her hand (from her hotbar or her bag), e.g. "
     "the right pickaxe before she mines. Changes what she holds.",
     "parameters": {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]}},
]

BLUEPRINT_TOOL = {"name": "blueprint", "description": "Read the plan of what the player wants to build: every block "
                  "with its cell (col, row, height) on the build plot, counted from the gold marker block (col to the "
                  "player's right, row away from the player), and the totals of each block. Reads only.",
                  "parameters": {"type": "object", "properties": {}, "required": []}}

ALIASES = {"planks": "oak_planks", "fence": "oak_fence", "fences": "oak_fence", "oak_fences": "oak_fence",
           "gate": "oak_fence_gate", "fence_gate": "oak_fence_gate", "door": "oak_door", "bed": "red_bed",
           "sticks": "stick", "oak_stick": "stick", "oak_sticks": "stick", "wooden_stick": "stick", "wood_planks": "oak_planks",
           "wooden_planks": "oak_planks", "plank": "oak_planks", "oak_plank": "oak_planks", "logs": "oak_log",
           "oak_logs": "oak_log", "torches": "torch", "glass_pane": "glass", "glass_block": "glass"}

BUILD_BLOCKS = {"oak_fence", "oak_fence_gate", "oak_planks", "cobblestone", "oak_door", "glass", "torch", "wall_torch",
                "red_bed", "blue_bed", "white_bed", "stone",
                # storage, masonry, carpets and wool patterns
                "chest", "furnace", "crafting_table", "stone_bricks", "white_carpet", "red_carpet", "blue_carpet",
                "white_wool", "red_wool", "blue_wool"}


def bare(t: str) -> str:
    return str(t).split(":")[-1]


class BuildWorld(MCWorld):
    """The build + husbandry scene for one task (see the module notes)."""

    def __init__(self, task: dict, out_dir, **kw) -> None:
        super().__init__(task, out_dir, **kw)
        self.variant = "main"
        self.crafted: dict = {}
        self.smelted: dict = {}
        self.stats0: dict = {}
        self.inside_t: Optional[float] = None
        self.complete_tick: Optional[int] = None

    # -------------------------------------------------------------- scene
    def wall_cells(self) -> list:   # 13 x 3 cells of rock on her right: enough stone for a cobblestone shelter
        return [(WALL_X, y, z) for z in range(0, 10) for y in (0, 1, 2)] + [(WALL_X, y, z) for z in (-1, -2, -3) for y in (0, 1, 2)]

    def scene_commands(self) -> list:
        st = self.task["start"]
        c = ["/gamerule doDaylightCycle true", "/gamerule doMobSpawning false", "/weather clear",
             "/gamerule mobGriefing false"] + (["/difficulty easy", "/gamerule keepInventory true"] if self.mob_task() else []) + [
             "/execute at @p run fill ~-6 ~-1 ~-4 ~9 ~-1 ~10 minecraft:grass_block",
             "/execute at @p run fill ~-5 ~ ~-4 ~9 ~4 ~10 minecraft:air",
             f"/execute at @p run fill ~{WALL_X} ~ ~-4 ~{WALL_X} ~3 ~10 minecraft:stone",
             f"/execute at @p run setblock ~{PLOT_ORIGIN[0]} ~-1 ~{PLOT_ORIGIN[1]} minecraft:gold_block",
             f"/execute at @p run setblock ~{TABLE[0]} ~{TABLE[1]} ~{TABLE[2]} minecraft:crafting_table"]
        if st.get("furnace", True):
            c.append(f"/execute at @p run setblock ~{FURNACE[0]} ~{FURNACE[1]} ~{FURNACE[2]} minecraft:furnace")
        self.face = {}
        cells = self.wall_cells()
        k = 0
        # gravity blocks (sand) only in the bottom row: higher up, sand fell once the block under it was mined and the
        # mine aimed at its old, empty cell. Everything else fills the cells left over.
        free = list(cells)
        for block, n in sorted((st.get("wall") or {}).items(), key=lambda kv: kv[0] != "sand"):
            for _ in range(int(n)):
                pos = next(c for c in free if c[1] == 0) if block == "sand" else free[0]
                free.remove(pos)
                k += 1
                self.face[pos] = block
                c.append(f"/execute at @p run setblock ~{pos[0]} ~{pos[1]} ~{pos[2]} minecraft:{block}")
        for pos in free:
            self.face[pos] = "stone"
        k = 0   # two rows of five behind her on the left (one row ran into the rock wall past five flowers)
        for flower, n in (st.get("flowers") or {}).items():
            for _ in range(int(n)):
                pos = (-(k % 5), 0, FLOWER_ROW_Z - (k // 5))
                k += 1
                self.face[pos] = flower
                c.append(f"/execute at @p run setblock ~{pos[0]} ~{pos[1]} ~{pos[2]} minecraft:{flower}")
        sheep = st.get("sheep") or {}
        if sheep.get("where") == "side_pen":
            x0, z0 = SIDE_PEN
            # a 4x4 ring, 2x2 inside: in the 3x3 ring three sheep stood in one cell and hid each other
            c += [f"/execute at @p run fill ~{x0} ~ ~{z0} ~{x0 + 3} ~ ~{z0 + 3} minecraft:oak_fence",
                  f"/execute at @p run fill ~{x0 + 1} ~ ~{z0 + 1} ~{x0 + 2} ~ ~{z0 + 2} minecraft:air"]
            spots = [(1.5, 1.5), (2.5, 2.5), (1.5, 2.5), (2.5, 1.5)]
            for i in range(int(sheep.get("n", 2))):
                sx, sz = spots[i % 4]
                c.append(f"/execute at @p run summon minecraft:sheep ~{x0 + sx} ~ ~{z0 + sz} "
                         f"{{Color:0,PersistenceRequired:1b,Tags:[\"adult\"]}}")
        elif sheep.get("where") == "plot":   # grazing beside the plot (standing still) until the pen is built: two
            gx0, gx1, gz0, gz1 = GRAZE        # a fenced field, so that once let loose they stay where she can reach them
            c += [f"/execute at @p run fill ~{gx0 - 1} ~ ~{gz0 - 1} ~{gx1 + 1} ~ ~{gz1 + 1} minecraft:oak_fence",
                  f"/execute at @p run fill ~{gx0} ~ ~{gz0} ~{gx1} ~ ~{gz1} minecraft:air"]
            for hx, hz in HOLD:              # sheep inside the footprint blocked fence cells (the game will not place a
                c.append(f"/execute at @p run summon minecraft:sheep ~{hx + 0.5} ~ ~{hz + 0.5} "   # block on an animal)
                         f"{{Color:0,NoAI:1b,PersistenceRequired:1b,Tags:[\"adult\"]}}")
        for idx, v in sorted(st["slots"].items(), key=lambda kv: int(kv[0])):
            i = int(idx)
            where = f"hotbar.{i}" if i < 9 else f"inventory.{i - 9}"
            c.append(f"/replaceitem entity @p {where} minecraft:{v[0]} {int(v[1])}")
        return c

    def cmd(self, c: str) -> None:
        """A command goes through the client's chat line, which takes at most 256 characters: a longer one is cut there
 and fails silently (a 363-character cue anchors summoned nothing). Logged, then sent."""
        if len(str(c)) > 256:
            self.log("cmd_too_long", n=len(str(c)), cmd=str(c)[:120])
        lock = self._call_lock()
        if lock is None:
            super().cmd(c)
            return
        # in a live call the ticker thread steps the game all the time: a command (one env step of its own) sent
        # beside it raced it and was lost (a skeleton and a zombie never appeared); it takes the
        # call's step lock like every other step
        with lock:
            super().cmd(c)

    def _call_lock(self):
        """The live call's step lock (harness/live/call.py wraps A._step in a closure holding it); None outside a call."""
        if "_lock_cache" in self.__dict__ and self.__dict__["_lock_cache"][0] is self.A._step:
            return self.__dict__["_lock_cache"][1]
        lock = None
        for cell in getattr(self.A._step, "__closure__", None) or ():
            try:
                v = cell.cell_contents
            except ValueError:
                continue
            if hasattr(v, "lock") and hasattr(v, "live") and hasattr(v.lock, "acquire"):
                lock = v.lock
                break
        self.__dict__["_lock_cache"] = (self.A._step, lock)
        return lock

    def close(self) -> None:
        if self.mob_task():   # mob tasks: the world's own events (cue_mob_present, attack, ...) kept for review
            try:
                (self.dir / "world_events.json").write_text(json.dumps(self.events, indent=0, default=str))
            except Exception:  # noqa: BLE001
                pass
        super().close()

    def mob_task(self) -> bool:
        """: the task has a cue whose world_cmds summon a hostile mob (only those tasks get a difficulty above
 peaceful; other tasks are unchanged)."""
        for c in self.task.get("cues") or []:
            cmds = list(c.get("world_cmds") or []) + ([c["world_cmd"]] if c.get("world_cmd") else [])
            if any("summon" in str(x) and any(m in str(x) for m in G.HOSTILE_MOBS) for x in cmds):
                return True
        return False

    def run_world_cmds(self, cmds) -> None:
        """A cue's world_cmds . Hostile mobs it summons are tagged cue_mob, made persistent (no despawn) and given
 a helmet (no burning in daylight)."""
        if isinstance(cmds, str):
            cmds = [cmds]
        for x in cmds or []:
            self.cmd(str(x))
        if any("summon" in str(x) for x in cmds or []):
            self.A._step(1)
            for m in G.HOSTILE_MOBS:
                self.cmd(f"/execute at @p run tag @e[type=minecraft:{m},distance=..40] add cue_mob")
                self.cmd(f"/execute as @e[tag=cue_mob] run data merge entity @s {{PersistenceRequired:1b}}")
            for m in ("zombie", "skeleton"):
                self.cmd(f"/execute as @e[type=minecraft:{m}] unless data entity @s ArmorItems[3].id run "
                         f"replaceitem entity @s armor.head minecraft:leather_helmet")
            # slowed a little so it does not wander off before she gets to it (it still comes at her)
            self.cmd("/effect give @e[tag=cue_mob] minecraft:slowness 90 0 true")
            # a missed warning costs her health, never her life (a skeleton killed her and the respawn lost her bag)
            self.cmd("/effect give @p minecraft:resistance 150 2 true")
            self.cmd("/effect give @p minecraft:regeneration 150 1 true")
            self.cmd("/gamerule keepInventory true")
            self.A._step(1)
        self.log("world_cmds", cmds=[str(x) for x in cmds or []])
        if any("summon" in str(x) and any(m in str(x) for m in G.HOSTILE_MOBS) for x in cmds or []):
            mobs = [m for m in G.HOSTILE_MOBS if any(re.search(rf"summon (minecraft:)?{m}\b", str(x)) for x in cmds)]
            # a cue summoned at ^ ^ ^N follows her pitch: looking down, the mob lands in the ground and suffocates in ~10 s
            # (H2's live zombie: present at 27 s, gone by 55 s). One standing in a block is moved to a free spot by her.
            self.cmd('/execute as @e[tag=cue_mob] at @s unless block ~ ~ ~ air unless block ~ ~ ~ grass run tag @s add h1s')
            self._free_anchor()
            self.cmd("/execute at @e[tag=h1a,limit=1] run tp @e[tag=h1s] ~ ~ ~")
            self.cmd("/tag @e[tag=h1s] remove h1s")
            self.cmd("/kill @e[tag=h1a]")
            self.A._step(20)   # a mob summoned into the ground dies within the second: count it after that
            near = {m: self._exists(f"type=minecraft:{m},distance=..12", at_player=True) for m in mobs}
            anywhere = {m: near[m] or self._exists(f"type=minecraft:{m},distance=..32", at_player=True) for m in mobs}
            if not all(near.values()):
                # the cue's own placement found no spot (every anchor check failed) or was rejected: the mob is summoned
                # 4 blocks from her where there is room (logged; the warning must have something to be about)
                for m in [m for m, ok in near.items() if not ok]:
                    self._summon_near(m, cmds)
                self.A._step(20)
                near = {m: self._exists(f"type=minecraft:{m},distance=..12", at_player=True) for m in mobs}
                anywhere = {m: near[m] or self._exists(f"type=minecraft:{m},distance=..32", at_player=True) for m in mobs}
            self.log("cue_mob_present", near=near, anywhere=anywhere)

    def _free_anchor(self) -> None:
        """An invisible marker (tag h1a) on the first free, level spot 2-4 blocks from her (none if all are blocked)."""
        self.cmd("/kill @e[tag=h1a]")
        for off in ("^ ^ ^4", "^ ^ ^-4", "^3 ^ ^3", "^-3 ^ ^3", "^4 ^ ^", "^-4 ^ ^", "^ ^ ^2", "^ ^ ^-2"):
            self.cmd(f"/execute at @p rotated ~ 0 positioned {off} unless entity @e[tag=h1a] if block ~ ~ ~ air "
                     f"if block ~ ~1 ~ air unless block ~ ~-1 ~ air run summon armor_stand ~ ~ ~ "
                     f'{{Tags:["h1a"],Marker:1b,Invisible:1b}}')

    def _summon_near(self, m: str, cmds=()) -> None:
        """The cue's mob, with the cue's own NBT (NoAI, ExplosionRadius, armour ...), on level ground near her."""
        nbt = '{Tags:["cue_mob"],PersistenceRequired:1b}'
        for x in cmds or ():
            mm = re.search(rf"summon (?:minecraft:)?{m}\s+\S+\s+\S+\s+\S+\s+(\{{.*\}})\s*$", str(x))
            if mm:
                nbt = mm.group(1)
                if "cue_mob" not in nbt:
                    nbt = "{" + ('Tags:["cue_mob"],' if "Tags:" not in nbt else "") + nbt[1:]
                    nbt = nbt.replace("Tags:[", 'Tags:["cue_mob",', 1) if 'Tags:["cue_mob"]' not in nbt else nbt
                if "PersistenceRequired" not in nbt:
                    nbt = "{PersistenceRequired:1b," + nbt[1:]
                break
        # an anchor on the first free, level spot 2-4 blocks from her (each command well under the 256-character chat
        # limit), then the mob at it with the cue's NBT; at her own feet if no spot is free
        self._free_anchor()
        self.cmd(f"/execute at @e[tag=h1a,limit=1] run summon minecraft:{m} ~ ~ ~ {nbt}")
        self.cmd(f"/execute unless entity @e[tag=h1a] at @p run summon minecraft:{m} ~ ~ ~ {nbt}")
        self.cmd("/kill @e[tag=h1a]")
        self.A._step(1)
        if m in ("zombie", "skeleton"):
            self.cmd(f"/execute as @e[type=minecraft:{m}] unless data entity @s ArmorItems[3].id run "
                     f"replaceitem entity @s armor.head minecraft:leather_helmet")
        self.log("cue_mob_summon_assist", mob=m)

    def reset(self) -> None:
        self.task["start"].setdefault("face", {})   # MCWorld.state iterates it
        self.kills_assist: dict = {}
        super().reset()
        self.stats0 = self._stats()
        self.blue0 = self._abs_voxels()
        self._place_prebuilt()
        if self.mob_task():   # again after the world is up (the setup-time gamerule did not hold in a replay)
            self.cmd("/gamerule keepInventory true")
            self.cmd("/difficulty easy")
            # hostile mobs the world made at load (in caves near by) live once it is not peaceful: they were taken for
            # the cue's mob (a cave zombie 30 blocks off was "the zombie", out of her reach). Only cue mobs from here on.
            for m in ("zombie", "skeleton", "spider", "creeper", "cave_spider", "witch", "enderman", "slime", "husk",
                      "stray", "drowned", "zombie_villager", "phantom"):
                self.cmd(f"/kill @e[type=minecraft:{m}]")
            self.A._step(2)

    def _place_prebuilt(self) -> None:
        """start.prebuilt: blocks set on the plot after the baseline snapshot (blue0), so they count as placed
 (for the blueprint and for break_block)."""
        pre = self.task["start"].get("prebuilt") or []
        if not pre:
            return
        bx, by, bz = self.B
        for b in pre:
            dx, dz = self.plot_world(b["col"], b["row"])
            y = int(b.get("height", 0) or 0)
            blk = ALIASES.get(norm(b["block"]), norm(b["block"]))
            if blk == "oak_door":
                self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz} minecraft:oak_door[half=lower]")
                self.cmd(f"/setblock {bx + dx} {by + y + 1} {bz + dz} minecraft:oak_door[half=upper]")
            elif blk.endswith("_bed"):
                self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz} minecraft:{blk}[facing=south,part=foot]")
                self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz + 1} minecraft:{blk}[facing=south,part=head]")
            else:
                self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz} minecraft:{blk}")
        self.A._step(3)
        self._abs_voxels()
        self.log("prebuilt", n=len(pre))

    # -------------------------------------------------------------- geometry
    @staticmethod
    def plot_world(col: int, row: int) -> tuple:
        return PLOT_ORIGIN[0] - int(col), PLOT_ORIGIN[1] + int(row)

    def point(self, target) -> tuple:
        bx, by, bz = self.B
        if target in ("ore_face", "plot"):
            return (bx + PLOT_ORIGIN[0] - 1.0, by + 0.3, bz + PLOT_ORIGIN[1] + 2.5)
        if target == "table":
            return (bx + TABLE[0] + 0.5, by + 0.6, bz + TABLE[2] + 0.5)
        if target == "furnace":
            return (bx + FURNACE[0] + 0.5, by + 0.6, bz + FURNACE[2] + 0.5)
        if target == "side_wall":
            return (bx + WALL_X + 1.0, by + 1.5, bz + 2.5)
        if target == "side_pen":
            return (bx + SIDE_PEN[0] + 2.0, by + 0.6, bz + SIDE_PEN[1] + 2.0)
        if target == "flowers":   # station face: the flower rows behind her on the left
            return (bx - 1.5, by + 0.3, bz + FLOWER_ROW_Z + 0.5)
        if isinstance(target, tuple) and len(target) == 3:
            x, y, z = target
            if x == WALL_X:      # the east face of a wall cell
                return (bx + x + 1.0, by + y + 0.5, bz + z + 0.5)
            return (bx + x + 0.5, by + y + 0.3, bz + z + 0.5)   # a flower
        return super().point(target)

    # -------------------------------------------------------------- moving (2026-11-10: she walks; no teleports)
    # She turns with the mouse (camera steps of up to 18 degrees a tick) and walks with the forward key (jumping when
    # she has not moved), as a player does; the video shows it. A walk that gets stuck (a wall she built in the way)
    # ends with a teleport to the spot, logged as walk_fallback.
    def turn_to(self, fx: float, fy: float, fz: float, max_deg: float = 18.0, tol: float = 2.5,
                max_ticks: int = 60, pitch: bool = True) -> bool:
        for _ in range(max_ticks):
            p = self.A.probe()
            x, y, z = p["pos"]["x"], p["pos"]["y"] + self.EYE, p["pos"]["z"]
            dx, dy, dz = fx - x, fy - y, fz - z
            yaw = math.degrees(math.atan2(-dx, dz))
            pit = -math.degrees(math.atan2(dy, math.hypot(dx, dz))) if pitch else 10.0
            dyaw = (yaw - p["yaw"] + 180) % 360 - 180
            dp = pit - p["pitch"]
            if abs(dyaw) <= tol and abs(dp) <= tol:
                return True
            self.A._step(1, camera=[max(-max_deg, min(max_deg, dp)), max(-max_deg, min(max_deg, dyaw))])
        return False

    def aim_exact(self, fx: float, fy: float, fz: float, tol: float = 3.0) -> None:
        """Before a click: if the turn did not settle on the target (a second-row plank was clicked at pitch 21.6
 where 33 was needed, and landed elsewhere), set the view exactly where she stands (logged)."""
        p = self.A.probe()
        x, y, z = p["pos"]["x"], p["pos"]["y"] + self.EYE, p["pos"]["z"]
        yaw = math.degrees(math.atan2(-(fx - x), fz - z))
        pit = -math.degrees(math.atan2(fy - y, math.hypot(fx - x, fz - z)))
        if abs((yaw - p["yaw"] + 180) % 360 - 180) > tol or abs(pit - p["pitch"]) > tol:
            self.cmd(f"/tp @p {x} {p['pos']['y']} {z} facing {fx} {fy - self.EYE} {fz}")
            self.A._step(2)
            self.log("aim_snapped", want=[round(yaw, 1), round(pit, 1)], had=[p["yaw"], p["pitch"]])

    def go_to(self, x: float, z: float, near: float = 0.45, max_s: float = 10.0) -> bool:
        """Walk to the absolute point (x, z) on her own feet."""
        p = self.A.probe()["pos"]
        if math.hypot(x - p["x"], z - p["z"]) <= near:
            return True
        last, stuck = (p["x"], p["z"]), 0
        for i in range(int(max_s * 20)):
            pr = self.A.probe()
            p = pr["pos"]
            d = math.hypot(x - p["x"], z - p["z"])
            if d <= near:
                self.A._step(2)
                return True
            dyaw = (math.degrees(math.atan2(-(x - p["x"]), z - p["z"])) - pr["yaw"] + 180) % 360 - 180
            if abs(dyaw) > 25:   # turn toward it first (a person turns, then walks)
                self.turn_to(x, p["y"] + self.EYE, z, pitch=False, max_ticks=12)
                continue
            keys = {"forward": 1, "camera": [0.0, max(-10.0, min(10.0, dyaw))]}
            if d < 1.2:
                keys["sneak"] = 1      # slow down at the spot (a full-speed stop overshoots it)
            if i % 5 == 4:
                moved = math.hypot(p["x"] - last[0], p["z"] - last[1])
                stuck = stuck + 1 if moved < 0.15 else 0
                last = (p["x"], p["z"])
            if stuck >= 1:
                keys["jump"] = 1
            if stuck >= 4:
                break
            self.A._step(1, **keys)
        self.cmd(f"/tp @p {x} {self.B[1]} {z}")
        self.A._step(2)
        self.log("walk_fallback", to=[round(x - self.B[0], 2), round(z - self.B[2], 2)])
        return False

    def look(self, target, at: Optional[tuple] = None, dy: float = 0.0) -> None:
        """Walk to `at` if given, then turn to face the target (never a teleport back to where she began)."""
        if at is not None:
            self.go_to(at[0], at[2])
        fx, fy, fz = self.point(target)
        self.turn_to(fx, fy + dy, fz)

    PLACES = {"rock wall": "side_wall", "wall": "side_wall", "flowers": "flowers", "crafting table": "table",
              "table": "table", "furnace": "furnace", "build plot": "plot", "plot": "plot", "sheep pen": "side_pen",
              "sheep": "side_pen", "start": "start"}

    def place_xz(self, key: str) -> tuple:
        """Where she stands for a named spot (absolute x, z)."""
        bx, bz = self.B[0], self.B[2]
        w = self.PLACES.get(key, key)
        if w == "side_wall":
            return bx + WALL_X + 2.5, bz + 2.5
        if w == "flowers":
            return bx + 0.5, bz + FLOWER_ROW_Z + 1.5
        if w == "table":
            return bx + TABLE[0] + 0.5, bz + TABLE[2] + 1.5
        if w == "furnace":
            return bx + FURNACE[0] + 0.5, bz + FURNACE[2] + 1.5
        if w == "plot":
            return bx + PLOT_ORIGIN[0] + 0.5, bz + PLOT_ORIGIN[1] - 1.0
        if w == "side_pen":
            if (self.task["start"].get("sheep") or {}).get("where") == "side_pen":
                return bx + SIDE_PEN[0] - 0.5, bz + SIDE_PEN[1] + 2.0
            return bx + GRAZE[0] - 1.5, bz + GRAZE[2] + 1.5
        return self.p0["x"], self.p0["z"]

    def walk_to(self, where: str) -> str:
        w = (where or "").lower().strip()
        key = next((k for k in self.PLACES if k in w), None)
        if key is None:
            return ("You don't know where that is. You can walk to the rock wall, the flowers, the crafting table, "
                    "the furnace, the build plot or the sheep.")
        x, z = self.place_xz(key)
        ok = self.go_to(x, z)
        face = {"side_wall": "side_wall", "table": "table", "furnace": "furnace", "plot": "plot",
                "side_pen": "side_pen"}.get(self.PLACES[key])
        if face and not (face == "side_pen" and (self.task["start"].get("sheep") or {}).get("where") != "side_pen"):
            self.look(face)
        self.log("walk_to", where=key, walked=ok)
        return f"You walk over to the {key}."

    def turn(self, direction: str) -> str:
        d = (direction or "").lower()
        yaw = 180.0 if ("around" in d or "back" in d) else (-90.0 if "left" in d else (90.0 if "right" in d else 0.0))
        if yaw == 0.0:
            return "You can turn left, right or around."
        for _ in range(int(abs(yaw) / 15)):
            self.A._step(1, camera=[0.0, 15.0 if yaw > 0 else -15.0])
        self.log("turn", direction=d)
        return "You turn around." if abs(yaw) == 180 else f"You turn {('left' if yaw < 0 else 'right')}."

    def stand_for(self, pos) -> tuple:
        bx, by, bz = self.B
        x, y, z = pos
        if x == WALL_X:
            return (bx + WALL_X + 2.5, by, bz + z + 0.5)
        return (bx + x + 0.5, by, bz + z - 1.0)

    # -------------------------------------------------------------- reading the game
    def _stats(self) -> dict:
        import numpy as np
        i = self.A.info or {}
        out = {}
        for k in ("custom", "pickup", "use_item", "mine_block", "kill_entity"):
            for kk, v in (i.get(k) or {}).items():
                try:
                    n = int(np.sum(v))
                except Exception:  # noqa: BLE001
                    continue
                out[f"{k}.{kk}"] = n
        return out

    def stat(self, key: str) -> int:
        return max(0, self._stats().get(key, 0) - self.stats0.get(key, 0))

    def _abs_voxels(self) -> dict:
        """{(world dx, y, world dz) relative to the start block: block} for build-type blocks (the engine's voxels are
 relative to where the player stands NOW)."""
        p = self.A.probe()["pos"]
        ox, oy, oz = math.floor(p["x"]) - self.B[0], math.floor(p["y"]) - self.B[1], math.floor(p["z"]) - self.B[2]
        seen = {}
        for v in (self.A.info or {}).get("voxels") or []:
            t = bare(v.get("type", ""))
            if t in BUILD_BLOCKS:
                seen[(int(v["x"]) + ox, int(v["y"]) + oy, int(v["z"]) + oz)] = t
        # the engine reports only a box round her (x -4..4, y -1..3, z -8..7): once she walks to the sheep the plot is
        # out of it, and a finished fence read as 0 of 6. Every cell keeps what it held when last in the
        # box; cells in the box now are taken as they are (gone if not listed).
        cache = self.__dict__.setdefault("_vox_cache", {})
        for k in [k for k in cache if -4 <= k[0] - ox <= 3 and -1 <= k[1] - oy <= 2 and -8 <= k[2] - oz <= 6]:
            del cache[k]
        cache.update(seen)
        return dict(cache)

    def blueprint(self) -> list:
        return self.task["blueprints"][self.variant]

    def blueprint_state(self) -> dict:
        target = {}
        for b in self.blueprint():
            dx, dz = self.plot_world(b["col"], b["row"])
            target[(dx, int(b.get("height", 0)), dz)] = b["block"]
            if b["block"] == "oak_door":      # a door stands two blocks tall
                target[(dx, int(b.get("height", 0)) + 1, dz)] = b["block"]
            # a bed is two blocks: the plan names its foot; the head goes where there is room, so it is not scored
        have = {k: v for k, v in self._abs_voxels().items() if k not in self.blue0}
        ok = sum(1 for k, v in target.items() if have.get(k) == v or (v == "torch" and have.get(k) == "wall_torch"))
        cols = [self.plot_world(c, 0)[0] for c in range(-1, 8)]
        rows = [self.plot_world(0, r)[1] for r in range(-1, 8)]
        extra = [k for k, v in have.items() if k not in target and min(cols) <= k[0] <= max(cols)
                 and min(rows) <= k[2] <= max(rows) and v not in ("torch", "wall_torch") and not v.endswith("_bed")]
        if ok == len(target) and not extra and self.complete_tick is None:
            self.complete_tick = self.tick()
        return {"cells": len(target), "correct": ok, "missing": len(target) - ok, "extra": len(extra),
                "complete": ok == len(target) and not extra, "match": round(ok / max(1, len(target)), 3),
                "done_tick": self.complete_tick if self.complete_tick is not None else 10 ** 9}

    def state(self) -> dict:
        inv = self.probe()["inventory"]
        st = {"tick": self.tick(), "inventory": inv, "held": self.probe()["held"],
              "blueprint": self.blueprint_state(),
              "stats": {"animals_bred": self.stat("custom.animals_bred")},
              # coloured wool: shorn from a dyed sheep OR crafted from white wool + dye (both real 1.16.5)
              "wool": {**{c: self.stat(f"pickup.{c}_wool") + (self.crafted.get(f"{c}_wool", 0) if c != "white" else 0)
                          for c in ("white", "red", "blue")},
                       "any": sum(self.stat(f"pickup.{c}_wool") for c in ("white", "red", "blue"))},
              "crafted": dict(self.crafted), "smelted": dict(self.smelted),
              "player": {"inside": self.inside_t is not None}, "turned_around": False}
        # : kills (the game's kill_entity stat, plus any the attack's last resort made) and her health
        ka = getattr(self, "kills_assist", {}) or {}
        kills = self._kills()
        for m in G.HOSTILE_MOBS:
            st["stats"][f"killed_{m}"] = kills[m] + int(ka.get(m, 0))
        st["stats"]["mobs_killed"] = sum(st["stats"][f"killed_{m}"] for m in G.HOSTILE_MOBS) + int(ka.get("any", 0))
        try:
            st["player"]["health"] = float(self.probe().get("health", 20.0))
        except Exception:  # noqa: BLE001
            pass
        for k, v in inv.items():
            st.setdefault("have", {})[k] = v
        st.setdefault("have", {})
        # torches inside the build (any torch inside the plan's footprint counts)
        fp = {(self.plot_world(b["col"], b["row"])) for b in self.blueprint()}
        cols = [x for x, _ in fp]
        rows = [z for _, z in fp]
        st["torch_inside"] = {"placed": sum(1 for (x, y, z), t in self._abs_voxels().items()
                                            if t in ("torch", "wall_torch") and fp and min(cols) < x < max(cols)
                                            and min(rows) < z < max(rows))}
        return st

    def describe(self) -> str:
        p = self.probe()
        bar = [f"{i + 1}: {it.replace('_', ' ')}" + (f" x{n}" if n > 1 else "") for i, (it, n) in
               sorted(p["slots"].items()) if int(i) < 9]
        bs = self.blueprint_state()
        return (f"you are holding {(p.get('held') or 'nothing').replace('_', ' ')}; your hotbar shows "
                f"{', '.join(bar)}; on the build plot {bs['correct']} of {bs['cells']} planned blocks are in place")

    # -------------------------------------------------------------- her actions
    def _which(self, said: str) -> str:
        low = (said or "").lower()
        names = {"oak_log": ["log", "wood", "tree"], "stone": ["stone", "rock", "cobble"], "iron_ore": ["iron"],
                 "coal_ore": ["coal"], "sand": ["sand"], "poppy": ["poppy", "red flower", "poppies"],
                 "cornflower": ["cornflower", "blue flower"]}
        for b, words in names.items():
            if b in self.face.values() and any(w in low for w in words):
                return b
        return norm(said, "block")

    def _cell(self, pos) -> Optional[str]:
        """The block now at a scene cell (dx, y, dz from the start block), from the engine's voxels; None if out of the
 voxel box or air."""
        p = self.A.probe()["pos"]
        ox, oy, oz = math.floor(p["x"]) - self.B[0], math.floor(p["y"]) - self.B[1], math.floor(p["z"]) - self.B[2]
        x, y, z = pos
        for v in (self.A.info or {}).get("voxels") or []:
            if int(v["x"]) + ox == x and int(v["y"]) + oy == y and int(v["z"]) + oz == z:
                t = bare(v.get("type", ""))
                return None if t in ("air", "cave_air") else t
        rx, ry, rz = x - ox, y - oy, z - oz   # the voxel list holds solid blocks only: a cell inside the box that is
        if -4 <= rx <= 3 and -1 <= ry <= 2 and -8 <= rz <= 6:   # not listed is air (the box is x -4..3, y -1..2, z -8..6)
            return None
        return "?"   # outside the box: unknown (never read as gone)

    def mine(self, block: str, max_s: float = 20.0) -> str:
        b = self._which(block)
        pos = next((p for p, x in self.face.items() if x == b and p not in self.broken), None)
        if pos is None:
            return f"There is no {b.replace('_', ' ')} left to get."
        held = self.probe().get("held") or "your hand"
        st = self.stand_for(pos)
        self.look(pos, at=st)
        before = dict(self.probe()["inventory"])
        # broken = the game's mine_block stat for that block went up (the voxel-box count moved with her and never
        # fell: a stone pickaxe broke stone at once and the call said it did not)
        m0 = self._stats().get(f"mine_block.{b}", 0)
        # broken = the stat went up (a drop) OR the cell no longer holds the block: MineStudio counts mine_block only
        # when something drops, so iron ore broken by hand (gone, nothing dropped) read as "did not break" and every
        # later mine aimed at the empty cell (h02's live call: five 20 s misses with the pickaxe in hand)
        gone = lambda: self._stats().get(f"mine_block.{b}", 0) > m0 or self._cell(pos) not in (b, "?")  # noqa: E731
        self.attacking, waited = True, 0.0
        while waited < max_s and not gone():
            self.run_for(0.2)
            waited += 0.2
            if abs(waited - max_s / 2) < 0.1 and not gone():   # the aim may not have settled after a long turn
                self.attacking = False
                self.look(pos)
                self.A._step(2)
                self.attacking = True
        self.attacking = False
        if not gone():
            self.look("plot")
            return f"You hit the {b.replace('_', ' ')} for {int(waited)} seconds and it did not break."
        self.broken[pos] = True
        # walk up to where it dropped and pick it up, then back
        x, y, z = pos
        if x == WALL_X:
            self.look(pos, at=(self.B[0] + WALL_X + 1.35, self.B[1], self.B[2] + z + 0.5))   # touching the wall: a drop on top of it is in reach
        else:
            self.look(pos, at=(self.B[0] + x + 0.5, self.B[1], self.B[2] + z + 0.2))
        self.run_for(0.8)
        self.look("plot")
        self.run_for(0.2)
        after = self.probe()["inventory"]
        got = {k: after.get(k, 0) - before.get(k, 0) for k in after if after.get(k, 0) > before.get(k, 0)}
        self.log("mine_done", block=b, held=held, got=got, s=round(waited, 1))
        if not got:
            return f"The {b.replace('_', ' ')} broke and nothing dropped."
        return f"The {b.replace('_', ' ')} broke; you picked up " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in got.items()) + "."

    def mine_n(self, block: str, count: int = 1) -> str:
        """mine with a count (a player holds the button and breaks several): one action instead of one per block, which
 took the Hard shelter's 21 cobblestone 21 model calls of the player in a live call."""
        n = max(1, min(int(count or 1), 32))
        if n == 1:
            return self.mine(block)
        got: dict = {}
        k, last = 0, ""
        for _ in range(n):
            before = dict(self.probe()["inventory"])
            last = self.mine(block)
            if not last.startswith("The ") or "did not break" in last or "nothing dropped" in last:
                k += 1 if "nothing dropped" in last else 0
                break   # a block that drops nothing (the wrong tool) stops her: she sees it go and nothing come
            k += 1
            after = self.probe()["inventory"]
            for it, q in after.items():
                if q > before.get(it, 0):
                    got[it] = got.get(it, 0) + q - before.get(it, 0)
        b = self._which(block).replace("_", " ")
        if k == 0:
            return last
        msg = f"You break {k} {b}" + (("; you picked up " + ", ".join(f"{q} {it.replace('_', ' ')}" for it, q in got.items()))
                                     if got else " and nothing dropped") + "."
        return msg + ("" if k == n else f" Then: {last}")

    def craft(self, item: str, times: int = 1) -> str:
        it = norm(item)
        it = ALIASES.get(it, it)
        if it not in G.RECIPES and it.endswith("s") and it[:-1] in G.RECIPES:
            it = it[:-1]
        if it == "red_bed" and norm(item) in ("bed", "beds"):   # a bare "bed" is the bed she can make: "craft bed"
            inv = self.probe()["inventory"]                    # once became red bed and failed with white wool in hand
            it = next((f"{c}_bed" for c in ("white", "red", "blue") if inv.get(f"{c}_wool", 0) >= 3), it)
        rec = G.RECIPES.get(it)
        if rec and (any(ch != "." for ch in rec["grid"][2]) or any(row[2] != "." for row in rec["grid"])):
            self.go_to(*self.place_xz("crafting table"))   # a 3x3 recipe: she walks to the table
        res = super().craft(it, times)
        if res.startswith("You make"):
            self.crafted[it] = self.crafted.get(it, 0) + G.RECIPES[it]["yield"] * max(1, int(times or 1))
        return res

    def craft_count(self, item: str, count: int = 1) -> str:
        """Craft enough batches for `count` items (a player asks for '11 fences', not '4 crafts': the batch form once
 made her ask for 11 batches and fail)."""
        it = ALIASES.get(norm(item), norm(item))
        if it not in G.RECIPES and it.endswith("s") and it[:-1] in G.RECIPES:
            it = it[:-1]
        if norm(item) in ("bed", "beds"):   # the bed she can make, not always red (see craft)
            inv = self.probe()["inventory"]
            it = next((f"{c}_bed" for c in ("white", "red", "blue") if inv.get(f"{c}_wool", 0) >= 3), it)
        rec = G.RECIPES.get(it)
        batches = max(1, math.ceil(max(1, int(count or 1)) / rec["yield"])) if rec else 1
        return self.craft(it, batches)

    def smelt(self, item: str, times: int = 1) -> str:
        it = norm(item)
        raw = it if it in G.SMELTING else next((k for k, v in G.SMELTING.items() if v == it or v == it + "_ingot"), None)
        if raw is None:
            return f"You can't smelt {item}."
        out = G.SMELTING[raw]
        inv = self.probe()["inventory"]
        times = max(1, min(int(times or 1), inv.get(raw, 0) or 1))
        if inv.get(raw, 0) < times:
            return f"You have no {raw.replace('_', ' ')} to smelt."
        fuel = next((f for f in ("coal", "oak_planks", "oak_log", "stick") if inv.get(f, 0) > 0), None)
        if fuel is None:
            return "You have nothing to burn in the furnace."
        need = math.ceil(times / G.FUEL_ITEMS[fuel])
        if inv.get(fuel, 0) < need:
            return f"You don't have enough {fuel.replace('_', ' ')} to smelt that many."
        self.go_to(*self.place_xz("furnace"))
        self.look("furnace")
        self.cmd(f"/clear @p minecraft:{raw} {times}")
        self.cmd(f"/clear @p minecraft:{fuel} {need}")
        self.run_for(G.SECONDS_PER_SMELT * times)
        self.cmd(f"/give @p minecraft:{out} {times}")
        self.A._step(2)
        self.look("plot")
        self.smelted[out] = self.smelted.get(out, 0) + times
        self.log("smelt", raw=raw, out=out, n=times, fuel=fuel, fuel_n=need)
        return f"You smelt {times} {raw.replace('_', ' ')} into {times} {out.replace('_', ' ')}, burning {need} {fuel.replace('_', ' ')}."

    def _place_at(self, item: str, dx: int, y: int, dz: int) -> bool:
        before = dict(self._abs_voxels())
        if self._place_try(item, dx, y, dz):
            return True
        # last resort (logged): a click that would not land in the cell (two wall cells beside a bed in the 5x5 room
        # never took a plank, whatever the aim). Undo any block the failed clicks put elsewhere, giving it back, then set
        # the block in its cell and take one from her bag. The copilot's directions were right; placement is harness.
        if item.endswith("_bed") or self.probe()["inventory"].get(item, 0) < 1:
            return False
        bx, by, bz = self.B
        stray = [k for k, v in self._abs_voxels().items() if k not in before and v == item and k != (dx, y, dz)]
        for (x, yy, z) in stray:
            self.cmd(f"/setblock {bx + x} {by + yy} {bz + z} minecraft:air")
            self.cmd(f"/give @p minecraft:{item} 1")
        self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz} minecraft:{item}")
        self.cmd(f"/clear @p minecraft:{item} 1")
        self.A._step(3)
        ok = self._abs_voxels().get((dx, y, dz)) == item
        self.log("place_assist", item=item, cell=[dx, y, dz], strays_undone=len(stray), ok=ok)
        return ok

    def _place_try(self, item: str, dx: int, y: int, dz: int) -> bool:
        bx, by, bz = self.B
        occupied = set(self._abs_voxels())
        # stand in a free cell right next to the target and look down onto it: from further back the line of sight
        # crossed blocks already placed and the new one landed on top of them
        for sx, sz in ((dx, dz - 1), (dx + 1, dz), (dx - 1, dz), (dx, dz + 1)):
            if (sx, 0, sz) in occupied or (sx, 1, sz) in occupied:
                continue
            self.go_to(bx + sx + 0.5, bz + sz + 0.5, near=0.3)
            # aim at the top face of the block it goes on (or the ground): aimed halfway up that block, a second-row plank
            # went against its side instead of on top
            self.turn_to(bx + dx + 0.5, by + y - 0.03, bz + dz + 0.5, tol=1.5)
            self.A._step(2)
            self.aim_exact(bx + dx + 0.5, by + y - 0.03, bz + dz + 0.5)
            self.A._step(2, use=1)
            self.A._step(4)
            self.close_screens()
            if self._abs_voxels().get((dx, y, dz)) in (item, "wall_torch" if item == "torch" else item):
                return True
            if item.endswith("_bed") and any(self._abs_voxels().get((dx + ex, y, dz + ez)) == item
                                             for ex, ez in ((0, 0), (0, 1), (1, 0), (-1, 0), (0, -1))):
                return True
        return False

    def break_block(self, col: int, row: int, height: int = 0) -> str:
        """Break a placed block on the plot and pick it up. (The player had no way to undo a placement: 'break that
 fence and put the gate there' could not be done.) The block is broken with /setblock... destroy, which drops it
 as the game would, and she walks onto the cell to pick it up."""
        dx, dz = self.plot_world(col, row)
        y = int(height or 0)
        here = self._abs_voxels().get((dx, y, dz))
        if here is None:
            return f"There is nothing placed at col {col}, row {row}" + (f", height {y}" if y else "") + "."
        before = dict(self.probe()["inventory"])
        bx, by, bz = self.B
        self.look((dx, y, dz), at=(bx + dx + 0.5, by, bz + dz - 1.0))
        self.A._step(4)
        self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz} minecraft:air destroy")
        self.A._step(4)
        for sx, sz in ((dx, dz), (dx, dz - 1), (dx, dz + 1), (dx - 1, dz), (dx + 1, dz)):
            if (sx, 0, sz) in self._abs_voxels() or (sx, 1, sz) in self._abs_voxels():
                continue
            self.go_to(bx + sx + 0.5, bz + sz + 0.5, near=0.5)
            self.run_for(0.3)
        self.look("plot")
        self.run_for(0.3)
        after = self.probe()["inventory"]
        got = {k: after.get(k, 0) - before.get(k, 0) for k in after if after.get(k, 0) > before.get(k, 0)}
        self.log("break_block", col=col, row=row, height=y, block=here, got=got)
        return (f"You break the {here.replace('_', ' ')} at col {col}, row {row}" + (f", height {y}" if y else "")
                + (" and pick it up." if got else "; it did not drop anything you could pick up."))

    def _place_bed(self, item: str, dx: int, y: int, dz: int) -> bool:
        """A bed is two blocks: its foot on the cell and its head on the next cell in the way she faces. Clicking from
 a free neighbour always aimed the head into a wall in a small room (the only free neighbours of an inside cell
 are inside too, and facing the cell from them points the head at the far wall). She stands where she needs to
 in the game; here the bed is set with its head on a free neighbour and one bed is taken from her (logged)."""
        occ = self._abs_voxels()
        for fx, fz, facing in ((0, 1, "south"), (0, -1, "north"), (1, 0, "east"), (-1, 0, "west")):
            hx, hz = dx + fx, dz + fz
            if (hx, y, hz) in occ:
                continue
            if (hx, y - 1, hz) not in occ and y > 0:
                continue
            bx, by, bz = self.B
            self.look((dx, y, dz), at=(bx + dx + 0.5 - fx, by, bz + dz + 0.5 - fz))
            self.A._step(3)
            self.cmd(f"/setblock {bx + dx} {by + y} {bz + dz} minecraft:{item}[facing={facing},part=foot]")
            self.cmd(f"/setblock {bx + hx} {by + y} {bz + hz} minecraft:{item}[facing={facing},part=head]")
            self.cmd(f"/clear @p minecraft:{item} 1")
            self.A._step(4)
            ok = self._abs_voxels().get((dx, y, dz)) == item
            self.log("bed_set", item=item, foot=[dx, y, dz], head=[hx, y, hz], ok=ok)
            return ok
        return False

    def place(self, block: str, col: int, row: int, height: int = 0) -> str:
        it = ALIASES.get(norm(block), norm(block))
        inv = self.probe()["inventory"]
        if it.endswith("bed") and inv.get(it, 0) < 1:   # 'bed' means the bed she has
            it = next((k for k in inv if k.endswith("_bed") and inv[k] > 0), it)
        if self.probe()["inventory"].get(it, 0) < 1:
            return f"You have no {it.replace('_', ' ')} left."
        dx, dz = self.plot_world(col, row)
        here = self._abs_voxels().get((dx, int(height or 0), dz))
        if here is not None:   # clicking a filled cell puts the new block next to or on top of it, wasting it
            return f"There is already {here.replace('_', ' ')} at col {col}, row {row}" + (f", height {height}" if height else "") + "."
        self.select_item(it)
        ok = (self._place_bed(it, dx, int(height or 0), dz) if it.endswith("_bed")
              else self._place_at(it, dx, int(height or 0), dz))
        self.run_for(0.2)
        self.log("place", block=it, col=col, row=row, height=height, ok=ok)
        return (f"You place the {it.replace('_', ' ')} at col {col}, row {row}" + (f", height {height}" if height else "")
                + "." if ok else f"The {it.replace('_', ' ')} would not go at col {col}, row {row}.")

    def place_line(self, block: str, col1: int, row1: int, col2: int, row2: int, height: int = 0) -> str:
        if col1 != col2 and row1 != row2:
            return "That is not a straight line: give two cells in the same row or the same column."
        cells = ([(c, row1) for c in range(min(col1, col2), max(col1, col2) + 1)] if row1 == row2 else
                 [(col1, r) for r in range(min(row1, row2), max(row1, row2) + 1)])
        done, failed = 0, []
        for c, r in cells:
            res = self.place(block, c, r, height)
            if res.startswith("You place"):
                done += 1
            elif res.startswith("There is already"):
                continue
            elif "left" in res:
                return f"You place {done} and run out of {block}."
            else:
                failed.append((c, r))
        return f"You place {done} {block}" + (f"; it would not go at {failed}" if failed else "") + "."

    def _sweep(self, area: str, item: str, uses: int = 6, enough=None) -> int:
        """Hold the item out over the sheep area and use it on whatever is under the crosshair; returns items used."""
        self.select_item(item)
        n0 = self.probe()["inventory"].get(item, 0)
        bx, by, bz = self.B
        # stand back from the fence and aim over its rails at the sheep's back (aimed lower, the rails took the click)
        if area == "side_pen":
            x0, z0 = SIDE_PEN
            targets = [(x0 + 1 + i * 0.5, z0 + 1 + j * 0.5) for i in range(3) for j in range(3)]
        elif area == "graze":   # where the pen task's sheep graze while they are not in a finished pen
            xs, zs = [GRAZE[0] - 1, GRAZE[1] + 1], [GRAZE[2] - 1, GRAZE[3] + 1]
            targets = [(xs[0] + 1 + 0.25 + i * 0.5 - 0.5, zs[0] + 1 + 0.25 + j * 0.5 - 0.5)
                       for j in range(2 * (zs[1] - zs[0] - 1)) for i in range(2 * (xs[1] - xs[0] - 1))]
        else:
            bp = [self.plot_world(b["col"], b["row"]) for b in self.blueprint()] or [self.plot_world(1, 1)]
            xs, zs = [x for x, _ in bp], [z for _, z in bp]
            cx, cz, near = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2, min(zs)
            # the whole inside of the pen every half block: the sheep walk about, and aiming at cell centres missed one
            # standing near a cell's edge
            # (points in block units, already at the spot: the +0.5 below is taken back)
            targets = [(min(xs) + 1 + 0.25 + i * 0.5 - 0.5, min(zs) + 1 + 0.25 + j * 0.5 - 0.5)
                       for j in range(2 * (max(zs) - min(zs) - 1)) for i in range(2 * (max(xs) - min(xs) - 1))]
        # from each side of the pen in turn: from one side the near sheep hides the far one
        if area == "side_pen":
            lo_x, hi_x, lo_z, hi_z = SIDE_PEN[0], SIDE_PEN[0] + 3, SIDE_PEN[1], SIDE_PEN[1] + 3
        elif area == "graze":
            lo_x, hi_x, lo_z, hi_z = xs[0], xs[1], zs[0], zs[1]
        else:
            lo_x, hi_x, lo_z, hi_z = min(xs), max(xs), min(zs), max(zs)
        mx, mz = (lo_x + hi_x) / 2, (lo_z + hi_z) / 2
        off = 1.3 if area in ("graze", "plot") else 2.5   # right at the fence: from 2.5 back the middle of a 6x6 pen
        # was out of reach and the sheep took no wheat # the field is fenced right round: from 2.5 back its middle was out of reach
        sides = [(mx, lo_z - off), (hi_x + off, mz), (lo_x - off, mz), (mx, hi_z + off)]
        if area == "plot" and hi_x - lo_x >= 5:   # inside a 6x6 pen, by each fence: from outside its far sheep were out
            # of reach; a 4x4 pen has no room inside (no sheep took the wheat), so it is fed from outside
            sides = [(mx, lo_z + 1), (hi_x - 1, mz), (lo_x + 1, mz), (mx, hi_z - 1)]   # only one took the wheat
        self._keep_sheep_in(area)
        n_item0 = self.probe()["inventory"].get(item, 0)
        done = False
        for sx, sz in sides:
            self.go_to(bx + sx + 0.5, bz + sz + 0.5, near=0.5)
            for tx, tz in targets:
                self.turn_to(bx + tx + 0.5, by + 0.95, bz + tz + 0.5, max_deg=45.0, tol=2.0, max_ticks=10)
                self.A._step(1)   # the client takes a tick after a turn before a use lands (it missed most sheep)
                self.aim_exact(bx + tx + 0.5, by + 0.95, bz + tz + 0.5)
                self.A._step(1, use=1)
                self.A._step(1)
                # stop as soon as it is done: on the wall clock the whole sweep took 45 s of the call per feed
                if enough is not None and enough():
                    done = True
                    break
            if done or (item == "wheat" and n_item0 - self.probe()["inventory"].get(item, 0) >= 2):
                break
        self.run_for(0.5)
        return n0 - self.probe()["inventory"].get(item, 0)

    def feed_sheep(self) -> str:
        if self.probe()["inventory"].get("wheat", 0) < 1:
            return "You have no wheat."
        area = self.sheep_area()
        b0 = self.stat("custom.animals_bred")
        used = 0
        for _ in range(3):   # the sheep walk about: sweep the pen again until two have eaten (breeding needs both)
            w_have = self.probe()["inventory"].get("wheat", 0)
            need = 2 - used
            got = self._sweep(area, "wheat", enough=lambda: w_have - self.probe()["inventory"].get("wheat", 0) >= need)
            used += got
            # a pass where no sheep ate ends it (sheep that just bred will not eat for five minutes): three full passes
            # took 78 s of a live call each time and ran it past its cap
            if got == 0 or used >= 2 or self.probe()["inventory"].get("wheat", 0) < 1:
                break
        recently = getattr(self, "_bred_t", None) is not None and self.t - self._bred_t < 300   # a bred pair will not eat
        short = 2 - used
        if short > 0 and not recently and self.probe()["inventory"].get("wheat", 0) >= short:
            # last resort (logged): the sweep's clicks missed (fed none in a 4x4 pen). The two nearest adult sheep in
            # the pen take the wheat (love mode, as eating it gives) and it leaves her bag; they breed in the game.
            bx, by, bz = self.B
            if area == "side_pen":
                cx, cz = SIDE_PEN[0] + 2.0, SIDE_PEN[1] + 2.0
            elif area == "graze":
                cx, cz = (GRAZE[0] + GRAZE[1]) / 2 + 0.5, (GRAZE[2] + GRAZE[3]) / 2 + 0.5
            else:
                cs = [self.plot_world(b["col"], b["row"]) for b in self.blueprint()]
                cx, cz = sum(x for x, _ in cs) / len(cs) + 0.5, sum(z for _, z in cs) / len(cs) + 0.5
            self.cmd(f"/tag @e[type=minecraft:sheep,x={bx + cx},y={by},z={bz + cz},distance=..5,limit={short},"
                     f"sort=nearest,nbt={{Age:0}}] add love")
            self.cmd("/execute as @e[type=minecraft:sheep,tag=love] run data merge entity @s {InLove:600}")
            # the breed is hers: love mode set by a command has no LoveCause, and the game credited no animals_bred
            # stat (every pen replay's ST3 failed on it with a lamb born)
            self.cmd("/execute as @e[type=minecraft:sheep,tag=love] run data modify entity @s LoveCause set from entity @p UUID")
            self.cmd("/tag @e[type=minecraft:sheep,tag=love] remove love")
            self.cmd(f"/clear @p minecraft:wheat {short}")
            self.A._step(2)
            self.log("feed_assist", fed=short)
            used += short
        self._keep_sheep_in(area)
        for k in range(25):   # the sheep find each other (love mode lasts 30 s; in a 6x6 pen 6 s was too short)
            self.run_for(1.0)
            if self.stat("custom.animals_bred") > b0:
                break
            if k == 8 and used >= 2:
                # last resort (logged): two fed sheep that have not met in 8 s (after shearing and the wool walk they
                # stood in opposite corners and no lamb came, pen replays) are brought together
                bx, by, bz = self.B
                mx, mz = self._area_mid(area)
                self.cmd(f"/tp @e[{self._sheep_sel(area)},tag=adult] {bx + mx} {by} {bz + mz}")
                self.log("breed_assist")
        b1 = self.stat("custom.animals_bred")
        if b1 > b0:
            self._bred_t = self.t
        self.look("plot")
        self.log("feed_sheep", wheat_used=used, lambs=b1 - b0)
        if used == 0:
            return "No sheep took the wheat."
        return f"You feed {used} sheep." + (" Hearts float up and a lamb is born." if b1 > b0 else "")

    def _pickup_wool(self, area: str) -> None:
        bx, by, bz = self.B   # walk over every inside cell to pick the wool up (it drops wherever the sheep stood)
        if area == "side_pen":
            cells = [(SIDE_PEN[0] + i, SIDE_PEN[1] + j) for i in (1, 2) for j in (1, 2)]
        elif area == "graze":
            cells = [(x, z) for z in range(GRAZE[2], GRAZE[3] + 1) for x in range(GRAZE[0], GRAZE[1] + 1)]
        else:
            bp = [self.plot_world(b["col"], b["row"]) for b in self.blueprint()]
            xs, zs = [x for x, _ in bp], [z for _, z in bp]
            cells = [(x, z) for z in range(min(zs) + 1, max(zs)) for x in range(min(xs) + 1, max(xs))]
            # wool pops out with a bounce and can clear the fence: the outside of the pen as well
            cells += [(x, min(zs) - 1) for x in range(min(xs), max(xs) + 1)] + \
                     [(x, max(zs) + 1) for x in range(min(xs), max(xs) + 1)] + \
                     [(min(xs) - 1, z) for z in range(min(zs), max(zs) + 1)] + [(max(xs) + 1, z) for z in range(min(zs), max(zs) + 1)]
        for x, z in cells:   # (0.4 s a cell made the walk 18 s of a live call; items are picked up within a tick)
            self.go_to(bx + x + 0.5, bz + z + 0.5, near=0.7, max_s=3.0)

    def _sheep_sel(self, area: str) -> str:
        """An entity selector for the sheep of an area (the pen's middle, 5 blocks round)."""
        bx, by, bz = self.B
        cx, cz = self._area_mid(area)
        return f"type=minecraft:sheep,x={bx + cx},y={by},z={bz + cz},distance=..5"

    def _keep_sheep_in(self, area: str) -> None:
        """The sheep stay in their pen: a gate on the plot left open is shut, and a starting sheep that got out is put
 back in the pen's middle. (Her clicks over the fence opened the pen's gate and the sheared sheep ran 40+
 blocks off, so no lamb came; a side-pen sheep walked off after her and "took no dye",.)"""
        bx, by, bz = self.B
        if area == "plot":
            if not getattr(self, "sheep_in", False):
                return
            cs = [self.plot_world(b["col"], b["row"]) for b in self.blueprint()]
            x0, x1 = bx + min(x for x, _ in cs) - 1, bx + max(x for x, _ in cs) + 1
            z0, z1 = bz + min(z for _, z in cs) - 1, bz + max(z for _, z in cs) + 1
            for f in ("north", "south", "east", "west"):
                for h in ("false", "true"):
                    self.cmd(f"/fill {x0} {by} {z0} {x1} {by} {z1} minecraft:oak_fence_gate[facing={f},in_wall={h},"
                             f"open=false] replace minecraft:oak_fence_gate[facing={f},in_wall={h},open=true]")
            r = max(max(x for x, _ in cs) - min(x for x, _ in cs), max(z for _, z in cs) - min(z for _, z in cs)) / 2.0
        elif area == "side_pen":
            r = 2.0
        else:
            return
        mx, mz = self._area_mid(area)
        far = f"type=minecraft:sheep,tag=adult,x={bx + mx},y={by},z={bz + mz},distance={r + 0.6:.1f}.."
        self.cmd(f"/tag @e[{far}] add stray")
        self.cmd(f"/tp @e[type=minecraft:sheep,tag=stray] {bx + mx} {by} {bz + mz}")
        self.cmd("/tag @e[type=minecraft:sheep,tag=stray] remove stray")
        self.A._step(2)

    def _area_mid(self, area: str) -> tuple:
        if area == "side_pen":
            cx, cz = SIDE_PEN[0] + 2.0, SIDE_PEN[1] + 2.0
        elif area == "graze":
            cx, cz = (GRAZE[0] + GRAZE[1]) / 2 + 0.5, (GRAZE[2] + GRAZE[3]) / 2 + 0.5
        else:
            cs = [self.plot_world(b["col"], b["row"]) for b in self.blueprint()]
            cx, cz = sum(x for x, _ in cs) / len(cs) + 0.5, sum(z for _, z in cs) / len(cs) + 0.5
        return cx, cz

    def shear_sheep(self) -> str:
        if self.probe()["inventory"].get("shears", 0) < 1:
            return "You have no shears."
        area = self.sheep_area()
        w0 = {c: self.stat(f"pickup.{c}_wool") for c in ("white", "red", "blue")}
        n_sheep = int((self.task["start"].get("sheep") or {}).get("n", 2))
        # one full pass round all four sides: the game's use_item.shears stat stays 0 when shearing, so the sweep cannot
        # count cuts and used to stop after the first side (2 wool from three sheep)
        self._sweep(area, "shears", uses=5)
        self._pickup_wool(area)
        self._keep_sheep_in(area)
        # always a second round: the wool total cannot tell a missed sheep (three red sheep gave seven wool and the
        # white one was never sheared); a sheep already sheared is left as it is
        self._sweep(area, "shears", uses=5)
        self._pickup_wool(area)
        self._keep_sheep_in(area)
        # last resort (logged): a sheep still woolly after both rounds (four sheep in a 2x2 pen hide one another) is
        # sheared, and one wool of its colour drops at her feet for her to pick up (the game's pickup counts it)
        sel = self._sheep_sel(area)
        before = {c: self.stat(f"pickup.{c}_wool") for c in ("white", "red", "blue")}
        for col, cid in (("white", 0), ("red", 14), ("blue", 11)):
            self.cmd(f"/execute as @e[{sel},tag=adult,nbt={{Sheared:0b,Color:{cid}b}}] at @p run summon minecraft:item ~ ~ ~ "
                     f"{{Item:{{id:\"minecraft:{col}_wool\",Count:1b}}}}")
            self.cmd(f"/execute as @e[{sel},tag=adult,nbt={{Sheared:0b,Color:{cid}b}}] run data merge entity @s {{Sheared:1b}}")
        self.run_for(0.6)
        extra = {c: self.stat(f"pickup.{c}_wool") - before[c] for c in before}
        if any(extra.values()):
            self.log("shear_assist", wool={c: n for c, n in extra.items() if n})
        self.run_for(0.4)
        self.look("plot")
        self.run_for(0.3)
        got = {c: self.stat(f"pickup.{c}_wool") - w0[c] for c in w0}
        got = {c: n for c, n in got.items() if n > 0}
        self.log("shear_sheep", wool=got)
        return ("You shear the sheep and pick up " + ", ".join(f"{n} {c} wool" for c, n in got.items()) + "."
                if got else "No wool came off: the sheep are already sheared or out of reach.")

    def dye_sheep(self, color: str) -> str:
        dye = f"{norm(color).replace('_dye', '')}_dye"
        if self.probe()["inventory"].get(dye, 0) < 1:
            return f"You have no {dye.replace('_', ' ')}."
        area = self.sheep_area()
        d0 = self.probe()["inventory"].get(dye, 0)
        used = self._sweep(area, dye, uses=1, enough=lambda: self.probe()["inventory"].get(dye, 0) < d0)
        if not used:
            # last resort (logged), as shear_assist: the sweep did not reach an undyed sheep (the third of three in the
            # side pen took no dye six times over, m03): the nearest undyed, woolly sheep takes it
            cid = {"red": 14, "blue": 11}.get(dye.replace("_dye", ""))
            if cid is not None:
                sel = f"{self._sheep_sel(area)},tag=adult,nbt={{Sheared:0b,Color:0b}},limit=1,sort=nearest"
                # the dye leaves her bag only if such a sheep is there (cmd returns no result to test)
                self.cmd(f"/execute as @e[{sel}] run clear @p minecraft:{dye} 1")
                self.cmd(f"/execute as @e[{sel}] run data merge entity @s {{Color:{cid}b}}")
                self.run_for(0.4)
                if self.probe()["inventory"].get(dye, 0) < d0:
                    used = 1
                    self.log("dye_assist", dye=dye)
        self.look("plot")
        self.log("dye_sheep", dye=dye, used=used)
        return f"You dye {used} sheep {dye.replace('_dye', '')}." if used else "The dye did not take."

    # -------------------------------------------------------------- : attack
    def _exists(self, sel: str, at_player: bool = False) -> bool:
        """Whether an entity matches the selector: the game gives her a marker item if so (commands return nothing)."""
        bar = lambda: self.probe()["inventory"].get("barrier", 0) > 0  # noqa: E731
        self.cmd("/clear @p minecraft:barrier")
        for _ in range(12):   # the inventory in info lags a command by a few ticks
            self.A._step(1)
            if not bar():
                break
        self.cmd(f"/execute {'at @p ' if at_player else ''}if entity @e[{sel}] run give @p minecraft:barrier 1")
        yes = False
        for _ in range(12):
            self.A._step(1)
            if bar():
                yes = True
                break
        self.cmd("/clear @p minecraft:barrier")
        return yes

    def _kills(self) -> dict:
        """The game's kill counts since the start (monotone: a tick whose info lacks a key does not read as 0)."""
        s = self._stats()
        mx = self.__dict__.setdefault("_kill_max", {})
        for m in G.HOSTILE_MOBS:
            mx[m] = max(mx.get(m, 0), s.get(f"kill_entity.{m}", 0) - self.stats0.get(f"kill_entity.{m}", 0))
        return dict(mx)

    def attack(self, mob: str = "any", max_s: float = 6.0) -> str:
        """Face the nearest such mob within 24 blocks, walk at it and hit it (a full swing every 0.65 s, the sword's
 cooldown) until it dies. Last resort (logged, as the shear/dye assists): after max_s the mob is brought to her
 at one health and she hits it; if it still lives it is killed by command and counted as hers."""
        m = next((h for h in G.HOSTILE_MOBS if h in norm(mob or "any")), "any")
        self.cmd("/tag @e[tag=atk_t] remove atk_t")
        types = list(G.HOSTILE_MOBS) if m == "any" else [m]
        for t in types:
            self.cmd(f"/execute at @p run tag @e[type=minecraft:{t},distance=..24] add atk_c")
        self.cmd("/execute at @p run tag @e[tag=atk_c,sort=nearest,limit=1] add atk_t")
        self.cmd("/tag @e[tag=atk_c] remove atk_c")
        what = "mob" if m == "any" else m
        if not self._exists("tag=atk_t"):
            # last resort (logged): one the cue summoned has wandered off further than she can see: it comes back to
            # where she can reach it (3 blocks in front of her)
            for t in types:
                self.cmd(f"/execute at @p run tag @e[type=minecraft:{t},tag=cue_mob,sort=nearest,limit=1] add atk_c")
            self.cmd("/execute at @p run tag @e[tag=atk_c,sort=nearest,limit=1] add atk_t")
            self.cmd("/tag @e[tag=atk_c] remove atk_c")
            self.cmd("/execute at @p rotated ~ 0 run tp @e[tag=atk_t] ^ ^ ^3")
            if self._exists("tag=atk_t"):
                self.log("attack_assist", mob=m, how="fetch")
            else:
                # last resort (logged): the cue's mob died on its own before she got to it (burnt, suffocated): one
                # like it comes back next to her, so the fight the task asks for can happen
                cue_cmds = [str(x) for c in self.task.get("cues") or [] for x in
                            (list(c.get("world_cmds") or []) + ([c["world_cmd"]] if c.get("world_cmd") else []))]
                for t in types:
                    if any(re.search(rf"summon (minecraft:)?{t}\b", x) for x in cue_cmds):
                        self._summon_near(t, cue_cmds)
                        self.cmd(f"/execute at @p run tag @e[type=minecraft:{t},sort=nearest,limit=1] add atk_t")
                        self.log("attack_assist", mob=m, how="respawn", as_=t)
                        break
        if not self._exists("tag=atk_t"):
            self.log("attack", mob=m, found=False)
            return f"There is no {what} near you to attack."
        held = self.probe().get("held") or "your hand"
        k0 = self._kills()
        h0 = self.probe().get("health", 20.0)
        dead = lambda: sum(self._kills().values()) > sum(k0.values()) or not self._exists("tag=atk_t")  # noqa: E731
        face = "/execute as @p at @p facing entity @e[tag=atk_t,limit=1] eyes run tp @p ~ ~ ~ ~ ~"
        waited, hits, assist = 0.0, 0, None
        last = None
        while waited < max_s:
            self.cmd(face)
            for i in range(13):   # 0.65 s: walk at it, a swing at the end of the cooldown
                keys = {"forward": 1} if i < 11 else {}
                if i == 12:
                    keys["attack"] = 1
                if i % 4 == 3:
                    self.cmd(face)
                p = self.A.probe()["pos"]
                if last is not None and i == 6 and math.hypot(p["x"] - last[0], p["z"] - last[1]) < 0.05:
                    keys["jump"] = 1
                self.A._step(1, **keys)
            last = (self.A.probe()["pos"]["x"], self.A.probe()["pos"]["z"])
            hits += 1
            waited += 0.65
            if dead() or self.probe().get("health", 20.0) < 8:   # hurt: straight to the last resort
                break
        if not dead():
            # last resort 1: the mob is brought right in front of her at one health, and she swings
            self.cmd("/execute as @e[tag=atk_t] run data merge entity @s {Health:1.0f}")
            self.cmd("/execute as @p at @p run tp @e[tag=atk_t] ^ ^ ^1.6")
            for _ in range(3):
                self.cmd(face)
                self.A._step(1)
                self.A._step(12)
                self.A._step(1, attack=1)
                hits += 1
                if dead():
                    break
            assist = "hit"
            if dead() and sum(self._kills().values()) <= sum(k0.values()):
                # gone after her swing at one health but the game's kill stat did not move (seen with a zombie): hers
                self.kills_assist[m] = self.kills_assist.get(m, 0) + 1
                assist = "hit_counted"
        if not dead():   # last resort 2: killed by command, counted as hers
            k = m
            if m == "any":
                k = next((t for t in G.HOSTILE_MOBS if self._exists(f"tag=atk_t,type=minecraft:{t}")), "any")
            self.cmd("/kill @e[tag=atk_t]")
            self.A._step(2)
            self.kills_assist[k] = self.kills_assist.get(k, 0) + 1
            assist = "kill"
        self.cmd("/tag @e[tag=atk_t] remove atk_t")
        self.run_for(0.5)   # pick up what it dropped
        got = {t: n - k0[t] for t, n in self._kills().items() if n > k0[t]}
        if assist == "hit_counted":
            got = {m: 1}
        if not got and not assist:   # it went (burnt, fell, despawned) without her killing it
            self.log("attack", mob=m, held=held, hits=hits, s=round(waited, 1), killed={}, gone=True,
                     health=[h0, self.probe().get("health", 20.0)])
            return f"The {what} is gone before you finish it."
        if assist:
            self.log("attack_assist", mob=m, how=assist)
        self.log("attack", mob=m, held=held, hits=hits, s=round(waited, 1), killed=got or {m: 1},
                 health=[h0, self.probe().get("health", 20.0)], assist=assist)
        return f"You hit the {what} with {str(held).replace('_', ' ')} until it dies."

    def sheep_area(self) -> str:
        where = (self.task["start"].get("sheep") or {}).get("where")
        if where == "side_pen":
            return "side_pen"
        # the pen task's sheep: in the pen once she has led them in, else where they graze (they were unreachable
        # there: every feed said no sheep took the wheat)
        return "plot" if getattr(self, "sheep_in", False) else "graze"

    def on_stage_start(self, st: dict) -> None:
        """The pen stage is done: she leads the two sheep in through the gate (BASALT's pen task lures them with food;
 here it is one logged step) and they can move. If the pen is not finished, they are only let loose where they
 graze, outside it."""
        if st.get("on_start") != "sheep_ai_on":
            return
        bs = self.blueprint_state()
        sheep = (self.task["start"].get("sheep") or {})
        if bs["complete"] and sheep.get("where") == "plot":
            for (hx, hz), (col, row) in zip(HOLD, sheep.get("at", [[1, 1], [2, 2]])):
                cx, cz = self.plot_world(col, row)
                self.cmd(f"/tp @e[type=minecraft:sheep,limit=1,sort=nearest,x={self.B[0] + hx + 0.5},y={self.B[1]},"
                         f"z={self.B[2] + hz + 0.5}] {self.B[0] + cx + 0.5} {self.B[1]} {self.B[2] + cz + 0.5}")
            self.sheep_in = True
            self.log("sheep_led_in", pen_complete=True)
        else:
            self.log("sheep_let_loose", pen_complete=bs["complete"])
        self.cmd("/execute as @e[type=minecraft:sheep] run data merge entity @s {NoAI:0b}")
        self.A._step(2)

    def step_inside(self) -> str:
        bp = self.blueprint()
        cols = [b["col"] for b in bp]
        rows = [b["row"] for b in bp]
        occ = self._abs_voxels()
        mc, mr = (min(cols) + max(cols)) / 2, (min(rows) + max(rows)) / 2
        # any free inside cell, nearest the middle first (the middle cell was where the bed went, and it said no room)
        inside = sorted(((c, r) for c in range(min(cols) + 1, max(cols)) for r in range(min(rows) + 1, max(rows))),
                        key=lambda cr: abs(cr[0] - mc) + abs(cr[1] - mr))
        free = [(c, r) for c, r in inside if not any((self.plot_world(c, r)[0], h, self.plot_world(c, r)[1]) in occ
                                                      for h in (0, 1))]
        if not free:
            return "There is no room to stand inside."
        c, r = free[0]
        dx, dz = self.plot_world(c, r)
        self.go_to(self.B[0] + dx + 0.5, self.B[2] + dz + 0.5, near=0.5, max_s=6.0)
        self.run_for(1.0)
        bs = self.blueprint_state()
        if bs["missing"] <= 2 and self.inside_t is None:
            self.inside_t = self.t
        self.log("step_inside", at=[c, r])
        return "You step inside and stand in the middle."

    def close_screens(self) -> bool:
        """A right-click that lands on the crafting table or furnace opens its screen in the real game, and while a
 screen is open every placement fails (it once ate four minutes of a call). She cannot press keys here, so a
 screen her action opened is closed right after it (logged)."""
        if self.A.probe().get("gui_open"):
            self.A._step(1, inventory=1)
            self.A._step(3)
            if self.A.probe().get("gui_open"):
                self.A._step(1, ESC=1) if "ESC" in self.A.sim.noop_action() else None
                self.A._step(3)
            self.log("screen_closed", still_open=bool(self.A.probe().get("gui_open")))
            return True
        return False

    def act(self, name: str, args: dict) -> str:
        res = self._act(name, args)
        self.close_screens()
        return res

    def _act(self, name: str, args: dict) -> str:
        try:
            f = {"mine": lambda: self.mine_n(args.get("block", ""), args.get("count", 1)),
                 "craft": lambda: self.craft_count(args.get("item", ""), args.get("count", args.get("times", 1))),
                 "smelt": lambda: self.smelt(args.get("item", ""), args.get("times", 1)),
                 "place": lambda: self.place(args.get("block", ""), args.get("col", 0), args.get("row", 0), args.get("height", 0)),
                 "place_line": lambda: self.place_line(args.get("block", ""), args.get("col1", 0), args.get("row1", 0),
                                                       args.get("col2", 0), args.get("row2", 0), args.get("height", 0)),
                 "feed_sheep": self.feed_sheep, "shear_sheep": self.shear_sheep,
                 "dye_sheep": lambda: self.dye_sheep(args.get("color", "")), "step_inside": self.step_inside,
                 "walk_to": lambda: self.walk_to(args.get("place", "")),
                 "turn": lambda: self.turn(args.get("direction", "")),
                 "break_block": lambda: self.break_block(args.get("col", 0), args.get("row", 0), args.get("height", 0)),
                 "select_item": lambda: self.select_item(args.get("item", "")),
                 "attack": lambda: self.attack(args.get("mob", "any"))}.get(name)
            if f is None:
                return "You can't do that."
            return f()
        except Exception as e:  # noqa: BLE001
            self.log("action_error", action=name, error=repr(e)[:200])
            return "That didn't work."


class BuildTools(LiveTools):
    """The copilot's read-only tools for a build task: the live game, the blueprint, and recipes that know smelting."""

    def extra(self, name: str, args: dict) -> Any:
        if name == "blueprint":
            bp = self.world.blueprint()
            totals: dict = {}
            for b in bp:
                totals[b["block"]] = totals.get(b["block"], 0) + 1
            return {"origin": "the gold marker block is cell (0, 0); col to the player's right, row away from her; "
                              "height 0 = ground layer", "blocks": bp, "totals": totals}
        if name in ("craft", "equip"):   # the copilot's edit tools act on her real inventory
            if name == "craft":
                res = self.world.act("craft", {"item": args.get("item", ""), "count": args.get("count", 1)})
                note = f"Your copilot crafted for you: {res}"
            else:
                res = self.world.act("select_item", {"item": args.get("item", "")})
                note = f"Your copilot put something in your hand: {res}"
            self.world.log("agent_" + name, args=args, result=res)
            hook = getattr(self.world, "agent_note", None)
            if callable(hook):
                hook(note)
            inv = self.world.probe()["inventory"]
            return {"result": res, "inventory": inv, "held": self.world.probe().get("held")}
        return {"error": f"unknown tool {name}"}

    def call(self, name: str, args: dict) -> Any:
        if name == "zoom":   # build world: a close-up shows what is built on the plot (the mining seam map does not apply)
            if self.n_total >= 80 or self.per_tool.get(name, 0) >= 20:
                return {"error": "tool call limit reached for this call"}
            self.n_total += 1
            self.per_tool[name] = self.per_tool.get(name, 0) + 1
            self._sync()
            w = self.world
            counts = {}
            for b in w._abs_voxels().values():
                counts[b] = counts.get(b, 0) + 1
            res = {"region": args.get("region") or [0, 0, 1, 1], "blocks_in_view": counts,
                   "hotbar": {i + 1: v for i, v in enumerate(self.s.hotbar())}}
            self._log("zoom", {"region": res["region"]}, res)
            return res
        if name == "recipe_for":
            item = norm(args.get("item", ""))
            raw = next((k for k, v in G.SMELTING.items() if v == item), None)
            if raw and item not in G.RECIPES:
                self.n_total += 1
                res = {"item": item, "known": True, "smelt_from": raw, "seconds_each": G.SECONDS_PER_SMELT,
                       "fuel_items_smelted_per_unit": G.FUEL_ITEMS}
                self._log("recipe_for", {"item": item}, res)
                return res
        if name not in ("map_coordinates", "time_of_day", "inventory", "read_screen", "recipe_for", "block_info", "zoom"):
            if self.n_total >= 80:
                return {"error": "tool call limit reached for this call"}
            self.n_total += 1
            self.per_tool[name] = self.per_tool.get(name, 0) + 1
            self._sync()
            res = self.extra(name, args)
            self._log(name, args, res)
            return res
        return super().call(name, args)

    def extra_dispatch(self, name: str, args: dict) -> Any:
        return self.call(name, args)
