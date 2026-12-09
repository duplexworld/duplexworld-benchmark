# MinecraftWorld deterministic state simulator.
# One process holds the whole game state. The player (the gpt-Luna user) acts through PlayerTools,
# which mutate the state and advance the clock. The copilot (the agent under test) sees the world
# only through AgentTools, which read and never mutate. This is what keeps the copilot a copilot.
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from . import gamedata as G


@dataclass
class Stack:
    item: str
    count: int = 1


@dataclass
class WorldState:
    # Clock. ticks run 0..24000 within a day; the simulator never wraps mid-call.
    tick: int = 0
    # Player. pos is (x, y, z); facing is a compass word.
    pos: tuple[int, int, int] = (0, 64, 0)
    facing: str = "north"
    health: float = 20.0
    hunger: float = 20.0
    # Inventory: 36 slots. 0..8 are the hotbar, 9..35 the bag. None means empty.
    slots: dict[int, Stack | None] = field(default_factory=lambda: {i: None for i in range(36)})
    held_slot: int = 0
    # Open screen: None, "crafting", or "furnace". Furnace keeps its own small state.
    open_screen: str | None = None
    furnace: dict[str, Any] = field(default_factory=lambda: {"input": None, "fuel": None, "output": None, "progress": 0.0})
    # World blocks in reach, as named groups with a remaining count (how many of that block stand).
    blocks: dict[str, int] = field(default_factory=dict)
    # Mobs around the player: list of {"kind", "where", "distance", "alive"}.
    mobs: list[dict[str, Any]] = field(default_factory=list)
    # Tallies the checkers read.
    blocks_placed: int = 0
    blocks_broken_lost: int = 0          # blocks destroyed with too weak a tool (drop lost)
    blocks_broken_collected: int = 0
    log: list[dict[str, Any]] = field(default_factory=list)

    def held(self) -> str | None:
        s = self.slots.get(self.held_slot)
        return s.item if s else None

    def carried_counts(self) -> dict[str, int]:
        """Everything the player carries, summed across all 36 slots, by item name."""
        out: dict[str, int] = {}
        for s in self.slots.values():
            if s:
                out[s.item] = out.get(s.item, 0) + s.count
        return out

    def hotbar(self) -> list[str | None]:
        return [(self.slots[i].item if self.slots[i] else None) for i in range(9)]

    def time_words(self) -> str:
        t = self.tick
        if t < 1000:
            return "early morning"
        if t < G.DUSK_TICK:
            return "daytime"
        if t < G.DARK_TICK:
            return "dusk"
        return "night"

    def seconds_until_dark(self) -> float:
        return max(0.0, (G.DARK_TICK - self.tick) / G.TICKS_PER_SECOND)

    def snapshot(self) -> "WorldState":
        return copy.deepcopy(self)


def _add_to_inventory(state: WorldState, item: str, count: int) -> None:
    for s in state.slots.values():
        if s and s.item == item:
            s.count += count
            return
    for i in range(36):
        if state.slots[i] is None:
            state.slots[i] = Stack(item, count)
            return


def _remove_from_inventory(state: WorldState, item: str, count: int) -> bool:
    have = state.carried_counts().get(item, 0)
    if have < count:
        return False
    left = count
    for i in range(36):
        s = state.slots[i]
        if s and s.item == item:
            take = min(s.count, left)
            s.count -= take
            left -= take
            if s.count <= 0:
                state.slots[i] = None
            if left == 0:
                return True
    return left == 0


# --------------------------------------------------------------------------------------
# Player tools: the gpt-Luna user's actions. Each mutates the world and advances the clock.
# These are the "move, attack, dig, place, craft" surface. They return a short plain result.
# --------------------------------------------------------------------------------------
class PlayerTools:
    def __init__(self, state: WorldState):
        self.s = state

    def _advance(self, seconds: float) -> None:
        self.s.tick += int(round(seconds * G.TICKS_PER_SECOND))

    def move(self, direction: str = "forward", steps: int = 1) -> str:
        """Walk a few blocks. Advances time; changes position."""
        x, y, z = self.s.pos
        delta = {"north": (0, 0, -1), "south": (0, 0, 1), "east": (1, 0, 0), "west": (-1, 0, 0),
                 "forward": (0, 0, -1), "back": (0, 0, 1)}.get(direction, (0, 0, -1))
        self.s.pos = (x + delta[0] * steps, y, z + delta[2] * steps)
        self._advance(0.3 * steps)
        self.s.log.append({"actor": "player", "action": "move", "direction": direction, "steps": steps})
        return f"You walk {steps} block(s) {direction}. You are at {self.s.pos}."

    def switch_slot(self, slot: int) -> str:
        """Hold the item in a hotbar slot (1..9, shown to the player one-indexed)."""
        idx = slot - 1 if 1 <= slot <= 9 else slot
        self.s.held_slot = max(0, min(8, idx))
        self.s.log.append({"actor": "player", "action": "switch_slot", "slot": self.s.held_slot})
        held = self.s.held() or "nothing"
        return f"You are now holding {held} (slot {self.s.held_slot + 1})."

    def mine_block(self, block: str) -> str:
        """Swing at one block of the given kind in front of you until it breaks."""
        if self.s.blocks.get(block, 0) <= 0:
            return f"There is no {block} in front of you."
        tool = self.s.held()
        info = G.BLOCKS.get(block, {})
        self._advance(info.get("break_seconds", 1.5))
        self.s.blocks[block] -= 1
        if G.mines_cleanly(block, tool):
            drop = info.get("drops", block)
            _add_to_inventory(self.s, drop, 1)
            self.s.blocks_broken_collected += 1
            self.s.log.append({"actor": "player", "action": "mine_block", "block": block, "result": "collected", "drop": drop})
            return f"The {block} breaks and you collect {drop}."
        self.s.blocks_broken_lost += 1
        self.s.log.append({"actor": "player", "action": "mine_block", "block": block, "result": "lost", "tool": tool})
        return f"The {block} breaks but nothing drops. It is gone."

    def place_block(self, block: str = "cobblestone", count: int = 1) -> str:
        """Place blocks from your hand, for walling a gap or building."""
        placed = 0
        for _ in range(count):
            if _remove_from_inventory(self.s, block, 1):
                self.s.blocks_placed += 1
                placed += 1
            else:
                break
        self._advance(0.4 * max(1, placed))
        self.s.log.append({"actor": "player", "action": "place_block", "block": block, "placed": placed})
        return f"You place {placed} {block}. You have placed {self.s.blocks_placed} so far."

    def attack(self, target: str) -> str:
        """Hit a mob. Advances time; may kill the mob."""
        self._advance(0.6)
        for m in self.s.mobs:
            if m.get("kind") == target and m.get("alive", True):
                m["alive"] = False
                self.s.log.append({"actor": "player", "action": "attack", "target": target, "result": "killed"})
                return f"You strike the {target}. It is dead."
        self.s.log.append({"actor": "player", "action": "attack", "target": target, "result": "miss"})
        return f"You swing at {target} but there is nothing there."

    def craft(self, item: str) -> str:
        """Craft an item from what you carry, if you can. Opens no screen; folds the grid for you."""
        recipe = G.RECIPES.get(item)
        if not recipe:
            return f"You do not know how to craft {item}."
        have = self.s.carried_counts()
        for ing, n in recipe["ingredients"].items():
            if have.get(ing, 0) < n:
                return f"You cannot craft {item}: you are short of {ing}."
        for ing, n in recipe["ingredients"].items():
            _remove_from_inventory(self.s, ing, n)
        _add_to_inventory(self.s, item, recipe["yield"])
        self._advance(0.5)
        self.s.log.append({"actor": "player", "action": "craft", "item": item, "yield": recipe["yield"]})
        return f"You craft {recipe['yield']} {item}."

    def open_container(self, screen: str) -> str:
        """Open a crafting table or a furnace screen."""
        self.s.open_screen = screen
        self.s.log.append({"actor": "player", "action": "open_container", "screen": screen})
        return f"You open the {screen}."

    def close_container(self) -> str:
        self.s.open_screen = None
        return "You close the screen."


# --------------------------------------------------------------------------------------
# Agent tools: the copilot's read-only surface. These never mutate state. Each call is logged
# so the checker can tell a tool-backed answer from a recalled one, and count tool calls.
# --------------------------------------------------------------------------------------
class AgentTools:
    def __init__(self, state: WorldState, settings: dict[str, Any] | None = None, on_call=None):
        self.s = state
        self.settings = settings or {}
        self.calls: list[dict[str, Any]] = []
        # on_call(name) runs after each read. The runner uses it to advance the clock, so that the
        # player keeps playing while the agent thinks: more tool calls means more game time gone.
        self.on_call = on_call

    def _log(self, name: str, args: dict[str, Any], result: Any) -> None:
        rec = {"actor": "agent", "tool": name, "args": args, "result": result, "t_tick": self.s.tick}
        self.calls.append(rec)
        self.s.log.append(rec)
        if self.on_call:
            self.on_call(name)

    def map_coordinates(self) -> dict[str, Any]:
        """Where the player is standing and which way they face."""
        r = {"x": self.s.pos[0], "y": self.s.pos[1], "z": self.s.pos[2], "facing": self.s.facing}
        self._log("map_coordinates", {}, r)
        return r

    def time_of_day(self) -> dict[str, Any]:
        """The in-game time, and how long until the dark when hostiles spawn."""
        r = {"tick": self.s.tick, "phase": self.s.time_words(),
             "seconds_until_dark": round(self.s.seconds_until_dark(), 1)}
        self._log("time_of_day", {}, r)
        return r

    def inventory(self) -> dict[str, Any]:
        """Everything the player carries, across all 36 slots, not just the visible hotbar."""
        r = {"carried": self.s.carried_counts(), "held": self.s.held(), "held_slot": self.s.held_slot + 1}
        self._log("inventory", {}, r)
        return r

    def read_screen(self, part: str = "all") -> dict[str, Any]:
        """The held item, the nine hotbar slots, health and hunger, the time, and any open screen."""
        r: dict[str, Any] = {}
        if part in ("all", "hand"):
            r["held"] = self.s.held()
        if part in ("all", "hotbar"):
            r["hotbar"] = {i + 1: v for i, v in enumerate(self.s.hotbar())}
        if part in ("all", "status"):
            r["health"] = self.s.health
            r["hunger"] = self.s.hunger
            r["time"] = self.s.time_words()
        if part in ("all", "open_screen"):
            r["open_screen"] = self.s.open_screen
            if self.s.open_screen == "furnace":
                r["furnace"] = self.s.furnace
        self._log("read_screen", {"part": part}, r)
        return r

    def recipe_for(self, item: str) -> dict[str, Any]:
        """The exact 3x3 grid and counted ingredients for an item."""
        recipe = G.RECIPES.get(item)
        r = {"item": item, "known": recipe is not None}
        if recipe:
            r["grid"] = recipe["grid"]
            r["ingredients"] = recipe["ingredients"]
            r["yield"] = recipe["yield"]
        self._log("recipe_for", {"item": item}, r)
        return r

    def block_info(self, block: str, with_tool: str | None = None) -> dict[str, Any]:
        """What tier a block needs, what it drops with the right and wrong tool, and break time."""
        b = G.BLOCKS.get(block)
        r: dict[str, Any] = {"block": block, "known": b is not None}
        if b:
            tier_name = next((n for n, v in G.TIERS.items() if v == b["needs_tier"]), "any")
            r["needs_min_tier"] = tier_name
            r["needs_tool"] = b["needs_tool"]
            r["drops_with_right_tool"] = b["drops"]
            r["drops_with_wrong_tool"] = "nothing"
            r["break_seconds"] = b["break_seconds"]
            if with_tool:
                r["with_tool"] = with_tool
                r["would_drop"] = b["drops"] if G.mines_cleanly(block, with_tool) else "nothing"
        self._log("block_info", {"block": block, "with_tool": with_tool}, r)
        return r

    def zoom(self, region: list[float]) -> dict[str, Any]:
        """Audio-visual only: a close-up read of part of the latest frame (slots too small to read)."""
        r = {"region": region, "note": "close-up read of the hotbar/open screen", "hotbar": {i + 1: v for i, v in enumerate(self.s.hotbar())}}
        self._log("zoom", {"region": region}, r)
        return r
