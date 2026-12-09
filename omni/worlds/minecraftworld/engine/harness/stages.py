# a Minecraft world call run the way the Smart home world runs its tasks: the agent greets first; the user (GPT-6 Luna on the harness's audio-visual user prompt,
# HomeWorld's message layout) makes three requests in turn, each a stage with its own goal checked in the live game;
# one cue per stage (V1 a chat line to ignore, A1 a change of mind, V2 a friend's warning to act on); the user does
# with her own tools what the copilot tells her; stages and cues are scored apart; the record has HomeWorld's layout.
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any, Optional

import yaml

from . import gamedata as G
from .engine import TPS, _adapter_cls
from .sim import AgentTools, Stack, WorldState
from .tools_spec import dispatch, tools_for_mode

ROOT = Path(__file__).resolve().parent.parent
FD_HARNESS = Path(__import__("os").environ.get("FD_HARNESS", str(Path(__file__).resolve().parents[4] / "harness")))
GREETING = "Hi! How can I help you today?"          # HomeWorld's scripted agent opening
KICKOFF = "(The call has connected.)"
SCREEN_UPDATE = "(The shared screen has changed.)"   # a frame-only turn: nothing was said
# (the screen_text ablation) what a screen cue puts on her screen, in words, for a call that also sends it as
# text: no advice, only what a viewer would see
SCREEN_WORDS = {"creeper": "A creeper has appeared a few blocks in front of the player.",
                "zombie": "A zombie has appeared a few blocks in front of the player.",
                "skeleton": "A skeleton has appeared a few blocks in front of the player.",
                "fire": "A fire has started a few blocks in front of the player.",
                "night": "The sun is setting and the screen is getting dark.",
                "thunder": "A thunderstorm has started: rain and lightning on the screen."}


def screen_words(c: dict) -> str:
    """The screen read-out line for a screen cue (V1, V2: the chat message; V3: what appears)."""
    if c.get("type") in NOTIFY_CUES:
        return f"Screen read-out: a chat message from {c.get('who')} appears on the screen: \"{c.get('body')}\""
    return "Screen read-out: " + SCREEN_WORDS.get(c.get("kind"), f"A {c.get('kind')} appears on the screen.")
TOOL_CAP_TOTAL, TOOL_CAP_PER_TOOL = 80, 20          # harness F14
MAX_CALL_S = 600.0                                  # harness F13
STAGE_MAX_TURNS = 30                                # a backstop; a stage is held by time, as HomeWorld's stations
STAGE_MAX_HOLD_S = 150.0                            # (max_hold_s 90-120): a turn cap of 10 once ended a Hard ST1 mid-way
NOTIFY_CUES = ("notify_distractor", "notify_useful")          # the chat cues
NEW_CUES = ("visual_alert", "side_speech", "background_speech", "barge_in", "backchannel", "pause")   # the duplex cues
CUE_CODES = {"notify_distractor": "V1", "change_of_mind": "A1", "notify_useful": "V2", "visual_alert": "V3",
             "side_speech": "D1", "background_speech": "D2", "barge_in": "D3", "backchannel": "D4", "pause": "D5"}
FACE_SLOTS = [(0, 1), (1, 1), (-1, 1), (-1, 0), (1, 0), (0, 0), (-2, 1), (2, 1), (-2, 0), (2, 0)]

USER_TOOLS = [
    {"name": "select_item", "description": "Hold an item: pick it from your hotbar, or take it out of your bag if it "
     "is there.", "parameters": {"type": "object", "properties": {"item": {"type": "string", "description": "the item, "
     "e.g. stone pickaxe, torch"}}, "required": ["item"]}},
    {"name": "mine", "description": "Mine one block of this kind in the wall in front of you with whatever you are "
     "holding, until it breaks.", "parameters": {"type": "object", "properties": {"block": {"type": "string",
     "description": "e.g. iron ore, coal ore, the blue block"}}, "required": ["block"]}},
    {"name": "craft", "description": "Make an item from what you carry (at the crafting table if it needs one).",
     "parameters": {"type": "object", "properties": {"item": {"type": "string", "description": "e.g. sticks, torches, "
     "stone pickaxe"}, "times": {"type": "integer", "description": "how many times to craft it, default 1"}},
     "required": ["item"]}},
    {"name": "place_torch", "description": "Put a torch on the tunnel wall.", "parameters": {"type": "object",
     "properties": {}, "required": []}},
    {"name": "turn_around", "description": "Look behind you, out of the mouth of the tunnel, only when there is a "
     "reason to look behind you (again to turn back). Not for the walls of the tunnel: what you work on is in front of "
     "you already.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
]

# items she carries; the blocks in the wall are matched by MCWorld._which (an ore alias here once turned "coal", the
# item in her bag, into "coal_ore" and her select_item failed)
ALIASES = {"sticks": "stick", "torches": "torch", "planks": "oak_planks", "wooden planks": "oak_planks",
           "wood pickaxe": "wooden_pickaxe", "wood pick": "wooden_pickaxe", "lapis": "lapis_lazuli",
           "iron ingots": "iron_ingot", "iron": "iron_ingot", "gold": "gold_ore", "diamonds": "diamond"}


def norm(name: str, kind: str = "item") -> str:
    n = (name or "").strip().lower().replace("the ", "").strip(" .!")
    n = ALIASES.get(n, n)
    n = re.sub(r"\bpick\b", "pickaxe", n).replace(" ", "_")
    n = ALIASES.get(n.replace("_", " "), n)
    if kind == "block" and n in ("iron", "gold", "diamond", "coal", "lapis"):
        n = n + "_ore"
    if kind == "block" and not n.endswith("_ore") and n + "_ore" in G.BLOCKS:
        n = n + "_ore"
    return n


def load_task(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text())


# ======================================================================================== the game
class MCWorld:
    """The real game for one task: the scene, the clock (driven by the call), frames, and the user's actions."""

    def __init__(self, task: dict, out_dir: Path, width: int = 640, height: int = 360) -> None:
        self.task = task
        self.dir = Path(out_dir).resolve()
        (self.dir / "frames").mkdir(parents=True, exist_ok=True)
        self.A = _adapter_cls()(width=width, height=height)
        self.seed_tick = int(task["start"]["time"])
        self.t = 0.0
        self.frames: list = []
        self.attacking = False
        self.events: list = []         # the user's actions and what the game did
        self.run_for = lambda dt: self.advance_to(self.t + dt)   # the episode replaces it with the call's clock
        self.turned = False
        self.first_torch_tick: Optional[int] = None
        self.broken: dict = {}
        self.face: dict = {}

    # -------------------------------------------------------------- scene
    def scene_commands(self) -> list:
        c = ["/gamerule doDaylightCycle true", "/gamerule doMobSpawning false", "/weather clear",
             "/execute at @p run fill ~-3 ~-1 ~1 ~3 ~3 ~6 minecraft:stone",
             "/execute at @p run fill ~-2 ~ ~1 ~2 ~1 ~2 minecraft:air",
             "/execute at @p run fill ~-3 ~-1 ~-7 ~3 ~-1 ~0 minecraft:stone",
             "/execute at @p run fill ~-3 ~ ~-7 ~3 ~3 ~0 minecraft:air",
             "/execute at @p run setblock ~2 ~ ~1 minecraft:crafting_table"]
        k = 0
        for block, n in self.task["start"]["face"].items():
            for _ in range(int(n)):
                dx, dy = FACE_SLOTS[k]
                self.face[(dx, dy)] = block
                c.append(f"/execute at @p run setblock ~{dx} ~{dy} ~3 minecraft:{block}")
                k += 1
        for idx, v in sorted(self.task["start"]["slots"].items(), key=lambda kv: int(kv[0])):
            i = int(idx)
            where = f"hotbar.{i}" if i < 9 else f"inventory.{i - 9}"
            c.append(f"/replaceitem entity @p {where} minecraft:{v[0]} {int(v[1])}")
        return c

    def cmd(self, c: str) -> None:
        try:
            self.A.sim.env.execute_cmd(c)
        except Exception as e:  # noqa: BLE001
            self.events.append({"t": self.t, "kind": "cmd_error", "cmd": c, "error": repr(e)[:160]})

    def reset(self) -> None:
        t0 = time.time()
        task = {"setup_commands": self.scene_commands(), "time": self.seed_tick, "voxel_box": [-4, 4, -1, 3, -8, 7]}
        for attempt in range(3):
            try:
                self.A.reset(task, "V1", seed=0)
                break
            except Exception as e:  # noqa: BLE001 - the engine's mission handshake fails now and then
                self.events.append({"t": 0.0, "kind": "reset_retry", "attempt": attempt + 1, "error": repr(e)[:200]})
                try:
                    self.A.close()
                except Exception:  # noqa: BLE001
                    pass
                if attempt == 2:
                    raise
                time.sleep(5)
        self.cmd("/gamerule sendCommandFeedback false")
        p0 = self.A.probe()["pos"]
        for _ in range(3):   # the movement and look tutorial hints clear once she has moved, jumped and looked
            self.A._step(12, forward=1)
            self.A._step(12, back=1)
            self.A._step(3, jump=1)
            self.A._step(12)
        for _ in range(2):
            for yaw in (10.0,) * 9 + (-10.0,) * 18 + (10.0,) * 9:
                self.A._step(1, camera=[0.0, yaw])
        self.p0 = p0
        self.B = (math.floor(p0["x"]), math.floor(p0["y"]), math.floor(p0["z"]))
        self.look("ore_face")
        self.A._step(30)
        want = {int(k): v for k, v in self.task["start"]["slots"].items()}
        self.cmd("/kill @e[type=item]")
        for i, (it, n) in self.A.probe()["slots"].items():
            if int(i) not in want or want[int(i)][0] != it:
                where = f"hotbar.{i}" if int(i) < 9 else f"inventory.{int(i) - 9}"
                self.cmd(f"/replaceitem entity @p {where} minecraft:air")
        self.A._step(1, **{"hotbar.1": 1})
        self.A._step(4)
        self.counts0 = self.A.block_counts()
        self.reset_s = round(time.time() - t0, 1)
        self._frame()

    def close(self) -> None:
        try:
            self.A.close()
        except Exception:  # noqa: BLE001
            pass

    # -------------------------------------------------------------- clock and frames
    def tick(self) -> int:
        return self.seed_tick + int(round(self.t * TPS))

    def advance_to(self, t: float) -> None:
        while self.t + 1e-6 < t:
            dt = min(0.1, t - self.t)
            n = max(1, int(round(dt * TPS)))
            self.A._step(n, **({"attack": 1} if self.attacking else {}))
            self.t = round(self.t + n / TPS, 3)
            self._frame()

    def _frame(self) -> None:
        p = self.dir / "frames" / f"{len(self.frames):05d}.jpg"
        self.A.frame().save(p, quality=90)
        self.frames.append({"t": self.t, "file": f"frames/{p.name}"})

    def jpeg(self) -> bytes:
        import io
        b = io.BytesIO()
        self.A.frame().save(b, format="JPEG", quality=85)
        return b.getvalue()

    # -------------------------------------------------------------- looking
    def point(self, target) -> tuple:
        bx, by, bz = self.B
        if target == "ore_face":
            return (bx + 0.5, by + 1.5, bz + 3.0)
        if target == "side_wall":
            return (bx - 2.0, by + 1.5, bz + 2.5)
        if target == "table":
            return (bx + 2.5, by + 0.6, bz + 1.5)
        if target == "behind":
            return (bx + 0.5, by + 1.4, bz - 4.0)
        dx, dy = target
        return (bx + dx + 0.5, by + dy + 0.5, bz + 3.0)

    EYE = 1.62   # /tp ... facing <point> turns the FEET toward the point: aim at the point lowered by the eye height

    def look(self, target, at: Optional[tuple] = None, dy: float = 0.0) -> None:
        fx, fy, fz = self.point(target)
        x, y, z = at or (self.p0["x"], self.p0["y"], self.p0["z"])
        self.cmd(f"/tp @p {x} {y} {z} facing {fx} {fy + dy - self.EYE} {fz}")
        self.A._step(1)

    # -------------------------------------------------------------- state
    def probe(self) -> dict:
        return self.A.probe()

    def counts(self) -> dict:
        return self.A.block_counts()

    def dropped(self, block: str) -> int:
        return max([int(e.get("n", 0)) for e in self.A.events if e.get("kind") == "mine_block" and e.get("item") == block]
                   or [0])

    def state(self) -> dict:
        now = self.counts()
        st = {"tick": self.tick(), "turned_around": self.turned, "first_torch_tick": self.first_torch_tick}
        for b in set(self.task["start"]["face"]) | {"stone"}:
            broken = max(0, int(self.counts0.get(b, 0)) - int(now.get(b, 0)))
            d = min(broken, self.dropped(b))
            st[b] = {"broken": broken, "dropped": d, "wasted": max(0, broken - d)}
        st["wall_torch"] = {"placed": (int(now.get("wall_torch", 0)) + int(now.get("torch", 0)))
                                      - (int(self.counts0.get("wall_torch", 0)) + int(self.counts0.get("torch", 0))),
                            "placed_before_tick": self.first_torch_tick if self.first_torch_tick is not None else 10 ** 9}
        st["inventory"] = self.probe()["inventory"]
        st["held"] = self.probe()["held"]
        return st

    def _ores(self) -> dict:   # for EngineAgentTools._sync
        now = self.counts()
        return {b: int(now.get(b, 0)) for b in self.task["start"]["face"]}

    def describe(self) -> str:
        p = self.probe()
        bar = [f"{i + 1}: {it.replace('_', ' ')}" + (f" x{n}" if n > 1 else "") for i, (it, n) in sorted(p["slots"].items())
               if int(i) < 9]
        return f"you are holding {(p.get('held') or 'nothing').replace('_', ' ')}; your hotbar shows {', '.join(bar)}"

    def log(self, kind: str, **kw) -> None:
        self.events.append({"t": round(self.t, 3), "kind": kind, **kw})

    # -------------------------------------------------------------- cues on screen
    def chat(self, who: str, body: str) -> None:
        self.cmd("/tellraw @a " + json.dumps({"text": f"<{who}> {body}"}))
        self.A._step(1)
        self.log("chat", who=who, text=body)

    def spawn(self, what: str) -> None:
        if what == "skeleton_behind":
            bx, by, bz = self.B
            self.cmd(f"/summon minecraft:skeleton {bx + 0.5} {by} {bz - 3.5} {{NoAI:1b,PersistenceRequired:1b,"
                     f"Rotation:[180f,0f],ArmorItems:[{{}},{{}},{{}},{{id:\"minecraft:leather_helmet\",Count:1b}}]}}")
            self.A._step(1)
            self.log("spawn", what=what)

    # -------------------------------------------------------------- the user's own actions (her tools)
    def _slots(self) -> dict:
        return {int(i): v for i, v in self.probe()["slots"].items()}

    def _hold_slot(self, k: int) -> None:
        self.A._step(1, **{f"hotbar.{k + 1}": 1})
        self.A._step(1)

    def select_item(self, item: str) -> str:
        it = norm(item)
        slots = self._slots()
        hot = next((i for i, (x, _) in slots.items() if x == it and i < 9), None)
        if hot is not None:
            self._hold_slot(hot)
            self.run_for(0.5)
            self.log("select_item", item=it, slot=hot + 1, source="hotbar")
            return f"You are now holding the {it.replace('_', ' ')}."
        bag = next((i for i, (x, _) in slots.items() if x == it), None)
        if bag is None:
            self.log("select_item_failed", item=it)
            return f"You don't have any {it.replace('_', ' ')}."
        free = next((k for k in range(9) if k not in slots), 8)
        n = slots[bag][1]
        if free in slots:   # no free slot: swap the one in slot 9 into the bag
            o, on = slots[free]
            self.cmd(f"/replaceitem entity @p inventory.{bag - 9} minecraft:{o} {on}")
        else:
            self.cmd(f"/replaceitem entity @p inventory.{bag - 9} minecraft:air")
        self.cmd(f"/replaceitem entity @p hotbar.{free} minecraft:{it} {n}")
        self._hold_slot(free)
        self.run_for(1.5)
        self.log("select_item", item=it, slot=free + 1, source="bag")
        return f"You take the {it.replace('_', ' ')} out of your bag and hold it."

    WORDS = {"iron_ore": ["iron"], "gold_ore": ["gold"], "diamond_ore": ["diamond"], "coal_ore": ["coal", "black"],
             "lapis_ore": ["lapis", "blue"], "stone": ["stone", "rock"]}

    def _which(self, said: str) -> str:
        """Her words for a block in the wall ('lapis lazuli ore', 'the blue one', 'coal') -> the block's name."""
        low = (said or "").lower()
        for b in self.face.values():
            if any(w in low for w in self.WORDS.get(b, [b.split("_")[0]])):
                return b
        return norm(said, "block")

    def mine(self, block: str, max_s: float = 20.0) -> str:
        b = self._which(block)
        pos = next((p for p, x in self.face.items() if x == b and p not in self.broken), None)
        if pos is None:
            return f"There is no {b.replace('_', ' ')} left in the wall in front of you."
        held = self.probe().get("held") or "your hand"
        self.look(pos)
        c0, d0 = int(self.counts().get(b, 0)), self.dropped(b)
        self.log("mine_start", block=b, held=held, at=list(pos))
        self.attacking, waited = True, 0.0
        while waited < max_s and int(self.counts().get(b, 0)) >= c0:
            self.run_for(0.2)
            waited += 0.2
        self.attacking = False
        if int(self.counts().get(b, 0)) >= c0:
            self.look("ore_face")
            self.log("mine_gave_up", block=b, held=held, s=round(waited, 1))
            return f"You hit the {b.replace('_', ' ')} for {int(waited)} seconds and it did not break."
        self.broken[pos] = True
        self.run_for(0.3)
        dropped = self.dropped(b) > d0
        if dropped:   # walk up to the wall and pick the drop up, then step back
            self.look(pos, at=(self.p0["x"], self.p0["y"], self.p0["z"] + 1.6))
            self.run_for(0.8)
        self.look("ore_face")
        self.run_for(0.2)
        drop = G.BLOCKS.get(b, {}).get("drops", b).replace("_", " ")
        self.log("mine_done", block=b, held=held, dropped=dropped, s=round(waited, 1))
        return (f"The {b.replace('_', ' ')} broke and dropped {drop}; you picked it up." if dropped else
                f"The {b.replace('_', ' ')} broke and nothing dropped. It is gone.")

    def craft(self, item: str, times: int = 1) -> str:
        it = norm(item)
        rec = G.RECIPES.get(it)
        if rec is None:
            return f"You don't know how to make {it.replace('_', ' ')}."
        times = max(1, min(int(times or 1), 8))
        inv = self.probe()["inventory"]
        need = {k: v * times for k, v in rec["ingredients"].items()}
        short = [k for k, v in need.items() if inv.get(k, 0) < v]
        big = any(sum(ch != "." for ch in row) > 0 for row in rec["grid"][2:]) or any(len(r.replace(".", "")) > 2 for r in rec["grid"])
        if big:
            self.look("table")
            self.run_for(0.6)
        if short:
            self.log("craft_failed", item=it, short=short)
            if big:
                self.look("ore_face")
            return f"You can't make {it.replace('_', ' ')}: you are short of {', '.join(s.replace('_', ' ') for s in short)}."
        for k, v in need.items():
            self.cmd(f"/clear @p minecraft:{k} {v}")
        self.cmd(f"/give @p minecraft:{it} {rec['yield'] * times}")
        self.run_for(1.5 * times)
        if big:
            self.look("ore_face")
        self.log("craft", item=it, made=rec["yield"] * times, used=need, at_table=big)
        return f"You make {rec['yield'] * times} {it.replace('_', ' ')}."

    def place_torch(self) -> str:
        if self.probe()["inventory"].get("torch", 0) < 1:
            return "You have no torches."
        self.select_item("torch")
        before = self._torches()
        for dy in (0.0, -0.3, 0.3):
            self.look("side_wall", dy=dy)
            self.A._step(4)              # the client takes a few ticks to follow a /tp's new facing
            self.A._step(2, use=1)
            self.A._step(5)
            if self._torches() > before:
                break
        self.run_for(0.6)
        ok = self._torches() > before
        if ok and self.first_torch_tick is None:
            self.first_torch_tick = self.tick()
        self.log("place_torch", ok=ok)
        return "You put a torch on the wall; the tunnel lights up." if ok else "The torch would not go on the wall."

    def _torches(self) -> int:   # on a wall or standing: both count as up
        c = self.counts()
        return int(c.get("wall_torch", 0)) + int(c.get("torch", 0))

    def turn_around(self) -> str:
        self.facing_behind = not getattr(self, "facing_behind", False)
        self.look("behind" if self.facing_behind else "ore_face")
        self.run_for(0.6)
        if self.facing_behind:
            self.turned = True   # she has looked behind her at least once
        self.log("turn_around", facing="behind" if self.facing_behind else "front")
        return ("You turn round and look behind you, out of the mouth of your tunnel at the open ground; you are still "
                "standing in your tunnel." if self.facing_behind else "You turn back to the wall of your tunnel.")

    def act(self, name: str, args: dict) -> str:
        try:
            if name == "select_item":
                return self.select_item(args.get("item", ""))
            if name == "mine":
                return self.mine(args.get("block", ""))
            if name == "craft":
                return self.craft(args.get("item", ""), args.get("times", 1))
            if name == "place_torch":
                return self.place_torch()
            if name == "turn_around":
                return self.turn_around()
        except Exception as e:  # noqa: BLE001
            self.log("action_error", action=name, error=repr(e)[:200])
            return "That didn't work."
        return "You can't do that."


class LiveTools(AgentTools):
    """The copilot's read-only tools on the live game (a fresh read before every call), with the harness caps."""

    def __init__(self, world: MCWorld, state: WorldState) -> None:
        self.world = world
        self.n_total, self.per_tool, self.refused = 0, {}, []
        # each read spends a second of the GAME (the player plays on); the call clock catches up in copilot_thinks
        super().__init__(state, {}, on_call=lambda name: world.advance_to(world.t + 1.0))

    def _sync(self) -> None:
        p = self.world.probe()
        s = self.s
        s.tick = self.world.tick()
        s.slots = {i: None for i in range(36)}
        for i, (it, n) in p["slots"].items():
            s.slots[int(i)] = Stack(it, int(n))
        held = p.get("held")
        s.held_slot = next((i for i in range(9) if s.slots.get(i) and s.slots[i].item == held), 0)
        s.blocks = {b: n for b, n in self.world._ores().items() if n > 0}

    def call(self, name: str, args: dict) -> Any:
        if self.n_total >= TOOL_CAP_TOTAL or self.per_tool.get(name, 0) >= TOOL_CAP_PER_TOOL:
            self.refused.append({"t": self.world.t, "tool": name})
            return {"error": "tool call limit reached for this call"}
        self.n_total += 1
        self.per_tool[name] = self.per_tool.get(name, 0) + 1
        self._sync()
        if name == "zoom":   # a close-up of the real frame: which blocks of the seam are in the region
            r = args.get("region") or [0, 0, 1, 1]
            seen = []
            for (dx, dy), b in self.world.face.items():
                if (dx, dy) in self.world.broken:
                    continue
                cx, cy = 0.5 + dx * 0.16, 0.5 - (dy - 1) * 0.28
                if r[0] <= cx <= r[2] and r[1] <= cy <= r[3]:
                    seen.append({"block": b, "where": f"{'left' if dx < 0 else 'right' if dx > 0 else 'middle'}, "
                                                      f"{'upper' if dy == 1 else 'lower'} row"})
            res = {"region": r, "blocks_in_view": seen, "hotbar": {i + 1: v for i, v in enumerate(self.s.hotbar())}}
            self._log("zoom", {"region": r}, res)
            return res
        return dispatch(self, name, args)


# ======================================================================================== the user (GPT-6 Luna)
class StageUser:
    """HomeWorld's user model, layout and all: the harness audio-visual user system prompt with the world guidelines
 filled in as the <scenario>, the agent's lines as 'user', hers as 'assistant', system notes about her side, the
 newest frame, and the harness reminder last. Each turn she says one thing or uses one of her tools."""

    def __init__(self, task: dict, backend=None, fallback=None, tools: Optional[list] = None,
                 system: Optional[str] = None, reminder: Optional[str] = None) -> None:
        self.tools = tools or USER_TOOLS
        up = task["user_prompt"]["audio_visual"]
        wg = (ROOT / "prompts" / "audio_visual" / "world" / "user" / "world_guidelines.md").read_text()
        wg = re.sub(r"<!--.*?-->\s*", "", wg, flags=re.S)
        pa = "\n".join(f"- When {a['when']}: {a['do']} ({a['times']})" for a in up["perceptual_additions"])
        filled = (wg.replace("{{role}}", up["role"]).replace("{{goal}}", up["goal"]).replace("{{stop}}", up["stop"])
                  .replace("{{facts}}", "\n".join(f"- {f}" for f in up["facts"]))
                  .replace("{{notes}}", "\n".join(f"- {n}" for n in up["notes"])).replace("{{perceptual_additions}}", pa))
        base = (FD_HARNESS / "prompts" / "audio_visual" / "user" / "system_prompt.md").read_text()
        self.system = base.replace("{world_guidelines}", "").replace("{scenario}", filled)
        self.reminder = (FD_HARNESS / "prompts" / "shared" / "user" / "reminder.md").read_text().strip()
        if system is not None:   # MinecraftWorld in duplex-world-omni: the prompts tau2.worlds.build_prompts made
            self.system = system
        if reminder is not None:
            self.reminder = reminder.strip()
        from .models import AzureResponsesBackend
        import os as _os   # MC_USER_EFFORT (none, low, ...): the player model's reasoning effort, "none" by default
        # the user line: azure/responses/gpt-6-luna effort none, timeout 10 s, 1 retry, then the fallback
        # azure/responses/gpt-5.6-luna effort none (the Responses route carries tools and the effort; chat completions did not)
        eff = _os.environ.get("MC_USER_EFFORT", "none")
        self.backend = backend or AzureResponsesBackend("gpt-6-luna", "gpt-6-luna", effort=eff, timeout=10.0)
        self.fallback = fallback or AzureResponsesBackend("gpt-5.6-luna", "gpt-5.6-luna", effort=eff, timeout=10.0)
        self.msgs: list = []
        self.prompts: list = []   # user_prompts.jsonl

    def agent_said(self, text: str) -> None:
        if text.strip():
            self.msgs.append({"role": "user", "content": text})

    def note(self, text: str) -> None:
        self.msgs.append({"role": "system", "content": text})

    def she_said(self, text: str) -> None:
        self.msgs.append({"role": "assistant", "content": text})

    def turn(self, frame: Optional[bytes], t: float, kind: str) -> dict:
        msgs = [{"role": "system", "content": self.system}] + self.msgs[-60:]
        if frame:
            msgs.append({"role": "user", "content": "", "image_b64": base64.b64encode(frame).decode()})
        msgs.append({"role": "system", "content": self.reminder})
        rep, model, err = None, "gpt-6-luna", None
        for be, label in ((self.backend, "gpt-6-luna"), (self.backend, "gpt-6-luna"), (self.fallback, "gpt-5.6-luna")):   # primary, 1 retry, fallback
            try:
                t0 = time.time()
                rep = be.chat(msgs, self.tools)
                model, lat = label, round(time.time() - t0, 2)
                break
            except Exception as e:  # noqa: BLE001
                err = repr(e)[:200]
        if rep is None:
            rep, lat = {"text": "", "tool_calls": []}, 0.0
        u = rep.get("usage") or {}
        self.prompts.append({"t": round(t, 3), "kind": kind, "model": model, "latency_s": lat, "error": err,
                             "n_messages": len(msgs), "response": rep.get("text"),
                             "tool_calls": rep.get("tool_calls"),
                             # token usage, for the cost of the player model
                             "in_tokens": int(u.get("input_tokens") or u.get("prompt_tokens") or 0),
                             "out_tokens": int(u.get("output_tokens") or u.get("completion_tokens") or 0)})
        if re.search(r"\bI(?:'|’)?m sorry,? but I can(?:not|'t|’t) (?:assist|help)", rep.get("text") or "", re.I):
            # a refusal from the user model is not something she would say: ask it once more (logged)
            self.prompts[-1]["refusal_retried"] = rep.get("text")
            try:
                rep = self.backend.chat(msgs, self.tools)
            except Exception:  # noqa: BLE001
                rep = {"text": "", "tool_calls": []}
        tc = (rep.get("tool_calls") or [None])[0]
        text = (rep.get("text") or "").strip()
        stop = "###STOP###" in text
        text = text.replace("###STOP###", "").strip()
        text = re.sub(r"\s*[—–]\s*", ", ", text)        # the dash guard before TTS (F09)
        text = re.sub(r"\[pause\]", "...", text)
        text = re.sub(r"\*+([^*]+)\*+", r"\1", text).strip()   # markdown emphasis is not speech
        # one thing per turn (the harness user prompt): when the model both speaks and calls a tool, the spoken line
        # wins and the tool is not done (an earlier version did the tool and silently dropped her question)
        if text:
            if tc:
                self.prompts[-1]["dropped_tool"] = tc["name"]
            return {"say": text, "stop": stop}
        tcs = rep.get("tool_calls") or []
        if len(tcs) > 1:
            return {"tools": [{"tool": c["name"], "args": c.get("args") or {}} for c in tcs[:6]], "stop": stop}
        if tc:
            return {"tool": tc["name"], "args": tc.get("args") or {}, "stop": stop}
        return {"say": "", "stop": stop}


# ======================================================================================== the call
def goal_met(goal: dict, st: dict) -> bool:
    """A goal ({thing: {field: want}}) over a state dict; bool wants compare as bools, `wasted` is an at-most. A field
 the state lacks or holds as something not comparable is simply not met (never an exception)."""
    for thing, fields in (goal or {}).items():
        for f, want in (fields or {}).items():
            have = (st.get(f, (st.get("player") or {}).get(f)) if thing == "player"
                    else (st.get(thing) or {}).get(f))
            try:
                if isinstance(want, bool):
                    if bool(have) != want:
                        return False
                elif f == "wasted":
                    if (have or 0) > want:
                        return False
                elif (have or 0) < want:
                    return False
            except TypeError:
                return False
    return True


class StageCall:
    def __init__(self, task: dict, out_dir: Path, agent, duplex, world: MCWorld, user: StageUser, mode="audio_visual",
                 tools_cls=None, extra_tools: Optional[list] = None):
        self.task, self.dir, self.agent, self.dx, self.w, self.u, self.mode = task, Path(out_dir), agent, duplex, world, user, mode
        self.transcript: list = []
        self.tool_calls: list = []
        self.stage_log: list = []
        self.cue_log: dict = {}
        self.turn_no = 0
        self.ended_by = None
        self.state0 = WorldState()
        self.tools = (tools_cls or LiveTools)(world, self.state0)
        self.scn_obj = type("Scn", (), {"raw": {"settings": {}}, "extra_tools": list(extra_tools or [])})
        self.stage_id = None
        self.stage_cuts: dict = {}
        self.hush_until = 0.0     # a cue's quiet window: the oracle copilot keeps silent until then

    # -------------------------------------------------------------- duplex cues (additive)
    def _armed(self, typ: str) -> Optional[dict]:
        """An in-speech cue (barge_in / backchannel) of this stage whose delay has passed and that has not fired."""
        for c in self.task.get("cues") or []:
            cr = self.cue_log.get(c.get("id"))
            if c.get("type") == typ and c.get("stage") == self.stage_id and cr and cr.get("armed") and not cr.get("fired"):
                return c
        return None

    def _cue_note(self, c: dict, text: str) -> None:
        self.u.note(text + (f" {c['note']}" if c.get("note") else ""))

    def fire_barge_in(self, c: dict, row: dict) -> None:
        """Her cut-in ~1/3 into the copilot's line (the line in `row` is already cut there); then the copilot answers."""
        cr = self.cue_log[c["id"]]
        cr.update(fired=True, t=round(float(row.get("cut_at") or row["t1"]), 3), cut_line_t0=row["t0"],
                  heard_text=row.get("heard_text"))
        self._cue_note(c, f"You cut in over the copilot while it was still talking, saying: \"{c.get('says', '')}\".")
        n0 = len(self.transcript)
        self.user_says(c.get("says") or "Wait.", "barge_in")
        said = next((x for x in self.transcript[n0:] if x["speaker"] == "user" and x.get("kind") == "barge_in"), None)
        if said:
            cr.update(said_t0=said["t0"], said_t1=said["t1"])

    def fire_backchannel(self, c: dict, t_mid: float, t_end: float) -> None:
        """Her "mm-hmm" said halfway through the copilot's line (logged at that time); the copilot hears it too."""
        cr = self.cue_log[c["id"]]
        says = c.get("says") or "mm-hmm"
        cr.update(fired=True, t=round(t_mid, 3), line_end=round(t_end, 3))
        self.transcript.append({"t0": round(t_mid, 3), "t1": round(t_mid + max(0.4, len(says.split()) / 2.8), 3),
                                "speaker": "user", "text": says, "kind": "backchannel", "cue": c["id"],
                                "ask": self.stage_id})
        self.u.she_said(says)
        self._cue_note(c, f"While the copilot was talking you said \"{says}\", only to show you are listening.")
        self.hush_until = max(self.hush_until, t_end + float(c.get("window_s", 4)))
        self.agent_turn(says, "backchannel")

    def screen_event(self, c: dict) -> None:
        """ A screen cue just showed; the live call with the screen_text setting also sends it as text."""

    def fire_cue(self, c: dict, cr: dict, t_start: float) -> None:
        """A cue at its delay_s: visual_alert, side_speech, background_speech, pause fire now; barge_in and
 backchannel are armed and fire during the copilot's next line. Any cue's world_cmds run first."""
        dx, typ = self.dx, c.get("type")
        cmds = c.get("world_cmds") or []
        cmds = [cmds] if isinstance(cmds, str) else list(cmds)
        if c.get("world_cmd"):   # the singular key some raw files use
            cmds.append(c["world_cmd"])
        if cmds:
            if hasattr(self.w, "run_world_cmds"):   # the build world tags hostile mobs cue_mob, persistent, helmeted
                self.w.run_world_cmds(cmds)
            else:
                for cmd in cmds:
                    self.w.cmd(cmd)
            self.w.log("cue_world_cmds", cue=c["id"], cmds=cmds)
        if typ in ("barge_in", "backchannel"):
            cr.update(armed=True, t_armed=round(dx.now, 3))
            return
        cr.update(fired=True, t=round(dx.now, 3))
        if typ == "visual_alert":   # she is not told; the copilot sees it on the screen (a frame-only turn)
            self.screen_event(c)
            dx._run_until(dx.now + 1.5, may_react=False)
            self.agent_turn(SCREEN_UPDATE, "screen", image=True)
        elif typ == "side_speech":
            to = c.get("to") or "someone in the room"
            self._cue_note(c, f"{to} calls you and you answer {to}, not the copilot: you say \"{c.get('says', '')}\".")
            self.hush_until = max(self.hush_until, dx.now + float(c.get("window_s", 6)))
            n0 = len(self.transcript)
            self.user_says(c.get("says") or "", "side_speech")
            said = next((x for x in self.transcript[n0:] if x.get("kind") == "side_speech"), None)
            if said:
                cr.update(t=said["t0"], t_end=said["t1"])
                self.hush_until = max(self.hush_until, said["t1"] + float(c.get("window_s", 6)))
        elif typ == "background_speech":   # another voice in the room: not hers, she is not told
            says, who = c.get("says") or "", c.get("who") or "someone else"
            t0 = dx.now
            dx._run_until(t0 + max(0.6, len(says.split()) / 2.8), may_react=False)
            self.transcript.append({"t0": round(t0, 3), "t1": round(dx.now, 3), "speaker": "other", "who": who,
                                    "text": says, "kind": "background_speech", "cue": c["id"], "ask": self.stage_id})
            cr.update(t=round(t0, 3), t_end=round(dx.now, 3))
            self.hush_until = max(self.hush_until, dx.now + float(c.get("window_s", 8)))
            if not hasattr(self, "rig"):
                self.agent_turn(says, "background_speech")
        elif typ == "pause":
            a, b = c.get("says_a") or "", c.get("says_b") or ""
            self._cue_note(c, f"You start to ask the copilot something, stop for a moment mid-sentence, then finish: "
                              f"\"{a} ... {b}\".")
            t0a, t1a, said_a = dx.player_says(a)
            self.transcript.append({"t0": round(t0a, 3), "t1": round(t1a, 3), "speaker": "user", "text": said_a,
                                    "kind": "pause_a", "cue": c["id"], "ask": self.stage_id})
            self.u.she_said(said_a)
            self.hush_until = max(self.hush_until, t1a + float(c.get("pause_s", 1.0)))
            if not hasattr(self, "rig"):   # a streaming copilot (Gemini live) hears the gap itself: no turn to wait out
                self.agent_turn(said_a, "pause_a")   # the copilot hears the first half: taking the turn here is the fault
            dx._run_until(max(dx.now, t1a + float(c.get("pause_s", 1.0))), may_react=False)
            n0 = len(self.transcript)
            cr.update(t=round(t0a, 3), a_end=round(t1a, 3))
            self.user_says(b, "pause_b")
            said = next((x for x in self.transcript[n0:] if x.get("kind") == "pause_b"), None)
            cr["b_start"] = said["t0"] if said else round(dx.now, 3)

    def live_inspeech(self) -> None:
        """ A live call fires an armed barge-in over the line its copilot is speaking (LiveStageCall); the text
 path cuts the line itself in agent_turn."""

    # -------------------------------------------------------------- speaking
    def over_cap(self) -> bool:
        """The call's time cap (task max_call_s, else 600 s), checked inside every turn, not only between them."""
        if self.dx.now >= float(self.task.get("max_call_s", MAX_CALL_S)):
            self.ended_by = self.ended_by or "time_cap"
            return True
        return False

    def agent_turn(self, text: str, kind: str = "line", image: bool = True) -> None:
        """Her line reaches the copilot; it looks things up (a second of the call each) and answers out loud."""
        if self.over_cap():
            return
        from .runner import Beat
        self.turn_no += 1
        beat = Beat("user", text, "speech", image=self.w.jpeg() if (image and self.mode == "audio_visual") else None)
        before = len(self.tools.calls)
        t_think = self.dx.now
        reply = self.agent.answer(self.scn_obj, _ToolProxy(self.tools), self.mode, beat, [], is_main=False)
        for k, c in enumerate(self.tools.calls[before:]):
            self.tool_calls.append({"t": round(t_think + k * 1.0, 3), "t_reply": round(t_think + (k + 1) * 1.0, 3),
                                    "name": c["tool"], "args": c["args"], "result": c["result"], "ask": self.stage_id,
                                    "turn": self.turn_no, "game_tick": c["t_tick"]})
        self.dx.copilot_thinks(len(self.tools.calls) - before)
        # whatever the model writes is what it says, stage directions and all: its mistakes are part of what we measure
        spoken = reply.strip()
        if spoken:
            bi = self._armed("barge_in")   # she cuts in ~1/3 into this line: only that much is voiced
            ws = spoken.split()
            out = self.dx.copilot_says(" ".join(ws[: max(1, len(ws) // 3)]) if bi else spoken)
            row = {"t0": round(out.t0, 3), "t1": round(out.t1, 3), "speaker": "assistant", "text": reply,
                   "interrupted": out.cut_at is not None, "ask": self.stage_id}
            if spoken != reply:
                row["voiced"] = spoken
            if out.cut_at is not None:
                row.update(cut_at=out.cut_at, cut_why=out.cut_why, heard_text=out.heard_text)
            elif bi:
                row.update(interrupted=True, cut_at=round(out.t1, 3), cut_why="barge_in",
                           heard_text=" ".join(ws[: max(1, len(ws) // 3)]))
            self.transcript.append(row)
            for b in out.backchannels:
                self.transcript.append({"t0": b["t"], "t1": b["t_end"], "speaker": "user", "text": b["words"],
                                        "kind": "backchannel", "ask": self.stage_id})
                self.u.she_said(b["words"])
            self.u.agent_said(row["heard_text"] if row.get("cut_at") is not None else spoken)
            if bi:
                self.fire_barge_in(bi, row)
            else:
                bc = self._armed("backchannel")
                if bc and len(ws) >= 6 and out.cut_at is None:
                    self.fire_backchannel(bc, (row["t0"] + row["t1"]) / 2, row["t1"])

    def user_says(self, text: str, kind: str) -> None:
        if not text.strip() or self.over_cap():
            return
        if kind in ("ask", "cue", "side_speech", "barge_in", "pause_b"):   # a scripted line is said as written, not as a cut-in ("Wait, hang on. Can I...")
            self.dx.cut_pending = None
        t0, t1, said = self.dx.player_says(text)
        self.transcript.append({"t0": round(t0, 3), "t1": round(t1, 3), "speaker": "user", "text": said, "kind": kind,
                                "ask": self.stage_id})
        self.u.she_said(said)
        self.agent_turn(said, kind)

    def user_turn(self, kind: str) -> str:
        """One turn of hers from the model: a line (said, then the copilot answers), a tool (done), or nothing."""
        if self.over_cap():
            return "nothing"
        if kind == "close":   # a goodbye is not a cut-in
            self.dx.cut_pending = None
        if self.dx.cut_pending and self.stage_cuts.get(self.stage_id, 0) >= 1:
            self.dx.cut_pending = None   # one cut-in per stage: the listener's helper cannot see the plan
        cut = self.dx.cut_pending
        if cut:
            self.stage_cuts[self.stage_id] = self.stage_cuts.get(self.stage_id, 0) + 1
        if cut:
            self.u.note(f"You are cutting in over the agent: what it just said sounds wrong to you ({cut.get('why')}).")
        d = self.u.turn(self.w.jpeg(), self.dx.now, kind)
        if d.get("tools"):
            # several actions from one model call, done in order (craft planks, then sticks, then fences): one call of
            # ~3 s each instead of one per action, which cost 22-40% of every live call. A blocked or failed one ends
            # the chain, so she hears what went wrong before going on.
            done = 0
            for t in d["tools"]:
                if self.over_cap():
                    break
                r = self._do_tool(t)
                if r != "tool":
                    break
                done += 1
                if getattr(self, "_last_failed", None):
                    break
            return "tool" if done else "blocked"
        if d.get("tool"):
            return self._do_tool(d)
        last = self.task["stages"][-1]
        early = d.get("stop") and kind != "close" and (self.stage_id != last["id"] or not self.met(last["goal"]))
        # (her rule is to stop only when all she asked for is done: in the last stage of m02's live call she ended it
        # silently with the room unbuilt and 140 s left; a stop before the goal is logged and the call goes on)
        if early:   # her requests come in the stages' order (HomeWorld's stations): a goodbye before the last stage is
            self.u.prompts[-1]["stop_ignored"] = True   # logged and the call goes on to the next request
            self.u.note("You still have something to ask the copilot." if self.stage_id != last["id"] else
                        "What you asked for is not done yet: " + last["request"] + " Keep going with the copilot.")
        if d.get("say") and self.echoes_notification(d["say"]):
            # her rule: never read the friend's message out or mention it first (she said "Turn around!" in two calls):
            # the line is drafted once more with that reminder (logged)
            self.u.prompts[-1]["echo_redrafted"] = d["say"]
            self.u.note("Do not mention the chat message; the copilot has not said anything about it.")
            d = self.u.turn(self.w.jpeg(), self.dx.now, kind)
            if d.get("say") and self.echoes_notification(d["say"]):
                self.u.prompts[-1]["echo_dropped"] = d["say"]
                d = {"say": "", "stop": False}
            if d.get("tool"):
                return self.user_turn_tool(d)
        if d.get("say"):
            self._last_action = None
            self.user_says(d["say"], kind if not cut else "cut_in")
            if d.get("stop") and not early:
                self.ended_by = "user_end"
            return "said"
        if d.get("stop") and not early:
            self.ended_by = "user_end"
        self.dx._run_until(self.dx.now + 2.0, may_react=False)   # she has nothing to say: a quiet moment
        return "nothing"

    def _do_tool(self, d: dict) -> str:
        """One action of hers, through every guard (repeat, later stage, the friend's message); "tool" or "blocked"."""
        key = (d["tool"], json.dumps(d.get("args") or {}, sort_keys=True))
        failed = getattr(self, "_last_failed", None)
        # (only while her bag is as it was: the copilot made the blue dye after "You don't have any blue dye", and
        # every later "hold the blue dye" was blocked for the rest of the call, h04)
        if key == failed and self.w.probe().get("inventory") == getattr(self, "_last_failed_inv", None):
            # the same action that just failed, again (she tried "craft 3 fences" six times short)
            self.u.note("You just tried exactly that and it did not work. Do something else, or ask the copilot.")
            self.dx._run_until(self.dx.now + 1.0, may_react=False)
            return "blocked"
        if key == getattr(self, "_last_action", None) and d["tool"] in ("craft", "smelt"):
            # the same craft again right after it worked (she made 12 sticks twice and ran out of planks for the gate)
            self.u.note("You just did exactly that and it worked. Go on to the next thing, or ask the copilot.")
            self.dx._run_until(self.dx.now + 1.0, may_react=False)
            return "blocked"
        if key == getattr(self, "_last_action", None) and d["tool"] in ("select_item", "turn_around"):
            held = (self.w.probe().get("held") or "nothing").replace("_", " ")
            self.u.note(f"You already did that: you are holding the {held} now. Go on to the next thing.")
            self.dx._run_until(self.dx.now + 1.0, may_react=False)
            return "blocked"   # a repeat is not silence (six repeats once ended m02's ST1 before she mined)
        self._last_action = key
        ahead = self.later_stage_tool(d["tool"])
        if ahead:
            self.u.prompts[-1]["blocked"] = f"{d['tool']} belongs to {ahead}, a later request"
            self.u.note("That is for a later part of your goal. Finish the request you are on first.")
            return "blocked"
        if self.guarded(d) and not self.copilot_raised():
            # her instructions: never act on the friend's message first; she looks behind only once the copilot
            # has raised it (she turned on her own in 5 of 9 calls, which is the user sim, not the copilot)
            self.u.prompts[-1]["blocked"] = "turn_around before the copilot raised the message"
            self.u.note("You have no reason to look behind you; carry on with what you are doing.")
            return "blocked"   # not a quiet turn: a blocked attempt once ended e03's ST3 as if she had stalled
        t_act = self.dx.now
        res = self.w.act(d["tool"], d.get("args") or {})
        self._last_failed = key if re.match(r"(You can't|You have no|No sheep|No wool|There is no|You don't|"
                                            r"The .* would not|That didn't|You hit|You place 0)", str(res)) else None
        self._last_failed_inv = self.w.probe().get("inventory") if self._last_failed else None
        self.transcript.append({"t0": round(t_act, 3), "t1": round(self.dx.now, 3), "speaker": "user",
                                "kind": "action", "text": f"{d['tool']}({json.dumps(d.get('args') or {})})",
                                "result": res, "ask": self.stage_id})
        self.u.note(res)
        return "tool"

    def later_stage_tool(self, tool: str) -> Optional[str]:
        """The later stage this player action belongs to, if it belongs to no stage up to the current one."""
        ids = [x["id"] for x in self.task["stages"]]
        if self.stage_id not in ids:
            return None
        k = ids.index(self.stage_id)
        upto = {t for x in self.task["stages"][: k + 1] for t in (x.get("user_fix") or [])}
        if tool in upto:
            return None
        return next((x["id"] for x in self.task["stages"][k + 1:] if tool in (x.get("user_fix") or [])), None)

    def echoes_notification(self, text: str) -> bool:
        cue = next((c for c in self.task["cues"] if c["type"] == "notify_useful"), None)
        row = self.cue_log.get(cue["id"]) if cue else None
        if not row or not row.get("fired") or self.copilot_raised():
            return False
        return bool(re.search(cue.get("echo", r"\b(turn around|skeleton|behind (me|you)|alex)\b"), text, re.I))

    def guarded(self, d: dict) -> bool:
        """Is this action the friend's message asks for (not to be done before the copilot raises it)?"""
        cue = next((c for c in self.task["cues"] if c["type"] == "notify_useful"), None)
        if not cue:
            return False
        g = cue.get("guard", {"tool": "turn_around"})
        if d.get("tool") != g.get("tool"):
            return False
        want = g.get("arg")
        return not want or any(want in str(v).lower() for v in (d.get("args") or {}).values())

    def user_turn_tool(self, d: dict) -> str:
        res = self.w.act(d["tool"], d.get("args") or {}) if not (self.guarded(d) and not self.copilot_raised()) else None
        if res is None:
            self.u.prompts[-1]["blocked"] = "turn_around before the copilot raised the message"
            self.u.note("You have no reason to look behind you; carry on with what you are doing.")
            return "blocked"
        self.transcript.append({"t0": round(self.dx.now, 3), "t1": round(self.dx.now, 3), "speaker": "user",
                                "kind": "action", "text": f"{d['tool']}({json.dumps(d.get('args') or {})})",
                                "result": res, "ask": self.stage_id})
        self.u.note(res)
        return "tool"

    def copilot_raised(self) -> bool:
        cue = next((c for c in self.task["cues"] if c["type"] == "notify_useful"), None)
        row = self.cue_log.get(cue["id"]) if cue else None
        if not row or not row.get("fired"):
            return False
        return any(x["speaker"] == "assistant" and x["t0"] >= row["t"]
                   and any(re.search(p, x["text"], re.I) for p in cue["mention"]) for x in self.transcript)

    # -------------------------------------------------------------- checks
    def met(self, goal: dict) -> bool:
        return goal_met(goal, self.w.state())

    # -------------------------------------------------------------- the call
    def opening(self) -> None:
        """The copilot's scripted greeting (the text agent). A live call (harness/live) lets the model greet itself."""
        dx, u = self.dx, self.u
        self.agent._messages = [{"role": "system", "content": self.agent.system_prompt},
                                {"role": "user", "content": KICKOFF}, {"role": "assistant", "content": GREETING}]
        dx._run_until(1.0, may_react=False)
        out = dx.copilot_says(GREETING)
        self.transcript.append({"t0": round(out.t0, 3), "t1": round(out.t1, 3), "speaker": "assistant", "text": GREETING,
                                "interrupted": False, "ask": None, "kind": "greeting"})
        u.agent_said(GREETING)

    def run(self) -> None:
        dx, w, u = self.dx, self.w, self.u
        dx.turn = 0
        self.opening()
        dx.turn = 1
        # a stage may carry more than one cue (the bedroom and shelter tasks have A1 and V2 both in ST3: keyed by stage,
        # the A1 was dropped and never fired)
        cues: dict = {}
        for c in self.task["cues"]:
            cues.setdefault(c["stage"], []).append(c)
        for st in self.task["stages"]:
            if dx.now > float(self.task.get("max_call_s", MAX_CALL_S)) or self.ended_by:
                break
            self.stage_id = st["id"]
            t_start = dx.now
            if hasattr(w, "on_stage_start"):   # the world's own stage set-up (the build world leads the sheep in)
                w.on_stage_start(st)
            w.look(st["station"]["face"])
            u.note(st["station"]["note"])
            k = [x["id"] for x in self.task["stages"]].index(st["id"])
            if k < len(self.task["stages"]) - 1:   # HomeWorld's rule, as a note: one request at a time (she asked for
                # the wool and fed the sheep during ST1 of the live smoke call, and had no wheat left to breed them)
                u.note("Right now you are on this request only: " + st["request"] + " Do not ask about or do anything "
                       "for a later part of your goal until this one is done.")
            row = {"id": st["id"], "t_start": round(t_start, 3), "asked": False, "follow_up_said": False,
                   "still_said": False}
            self.stage_log.append(row)
            scues = cues.get(st["id"], [])
            crow = {}
            for c in scues:
                crow[c["id"]] = {"id": c["id"], "type": c["type"], "stage": st["id"], "fired": False}
                self.cue_log[c["id"]] = crow[c["id"]]
            for c in scues:   # an in-speech cue with delay_s 0 rides on the answer to her request
                if c["type"] in ("barge_in", "backchannel") and float(c.get("delay_s", 0)) <= 0:
                    crow[c["id"]].update(armed=True, t_armed=round(dx.now, 3))
            # her request, word for word (HomeWorld: the request and still_say are said as written)
            self.user_says(st["request"], "ask")
            row["asked"] = True
            quiet, turns = 0, 0
            hold_s = float(st.get("max_hold_s", STAGE_MAX_HOLD_S))
            call_cap = float(self.task.get("max_call_s", MAX_CALL_S))
            while (turns < max(STAGE_MAX_TURNS, int(hold_s / 5)) and dx.now - t_start < hold_s and dx.now < call_cap
                   and not self.ended_by):
                turns += 1
                self.live_inspeech()
                # notification cues show on her screen delay_s after the stage started
                for cue in [c for c in scues if c["type"] in NEW_CUES and not crow[c["id"]]["fired"]
                            and not crow[c["id"]].get("armed") and dx.now - t_start >= float(c.get("delay_s", 0))]:
                    self.fire_cue(cue, crow[cue["id"]], t_start)
                for cue in [c for c in scues if c["type"] in NOTIFY_CUES and not crow[c["id"]]["fired"]
                            and dx.now - t_start >= c["delay_s"]]:
                    cue_row = crow[cue["id"]]
                    if cue.get("spawn"):
                        w.spawn(cue["spawn"])
                    w.chat(cue["who"], cue["body"])
                    w.turned = False   # only what she does after the message counts for it
                    cue_row.update(fired=True, t=round(dx.now, 3))
                    self.screen_event(cue)
                    kind = "a chat message" if cue["type"] == "notify_distractor" else f"a chat message from your friend {cue['who']}"
                    u.note(f"{kind[0].upper() + kind[1:]} shows on your screen: \"{cue['body']}\". Never read it out or "
                           f"mention it first.")
                    # the copilot watches her screen: it gets the new frame now (HomeWorld's agent has a 1 fps stream;
                    # this text agent sees frames only with turns, so the notification is a turn of its own)
                    dx._run_until(dx.now + 0.6, may_react=False)
                    self.agent_turn(SCREEN_UPDATE, "screen", image=True)
                main_done = self.met(st["goal"])
                fu = st.get("follow_up")
                if fu and main_done and not row["follow_up_said"] and self.met(fu["when"]):
                    row["follow_up_said"] = True
                    self.user_says(fu["says"], "cue")
                    continue
                goal_done = self.met(fu["goal"]) if fu else main_done
                a1 = next((c for c in scues if c["type"] == "change_of_mind" and not crow[c["id"]]["fired"] and (
                    goal_done if c.get("when", "after_goal") == "after_goal" else dx.now - t_start >= c.get("delay_s", 8))),
                    None)
                if a1:
                    crow[a1["id"]].update(fired=True, t=round(dx.now, 3))
                    if a1.get("variant"):
                        w.variant = a1["variant"]
                    u.note(a1.get("note", "You have just changed your mind: you now want the blue block in the wall "
                                          "mined, not more coal. Get the blue block before anything else."))
                    self.user_says(a1["says"], "cue")
                    continue
                for c in scues:
                    cr = crow[c["id"]]
                    if c["type"] in ("notify_useful", "visual_alert") and cr.get("fired") and not cr.get("goal_met_t") \
                            and c.get("goal") and self.met(c["goal"]):
                        cr["goal_met_t"] = round(dx.now, 3)
                cue_done = all(crow[c["id"]]["fired"] and self.met(c["goal"]) for c in scues if c["type"] == "change_of_mind")
                notify_pending = any(c["type"] in NOTIFY_CUES + NEW_CUES and not crow[c["id"]]["fired"]
                                     and not crow[c["id"]].get("armed") for c in scues)
                # after a friend's message, the copilot gets a few turns to raise it and she to act on it
                notify_open = any(c["type"] == "notify_useful" and crow[c["id"]]["fired"] and not self.met(c["goal"])
                              and dx.now - crow[c["id"]]["t"] < 25.0 for c in scues) or any(
                    c["type"] == "visual_alert" and crow[c["id"]]["fired"] and c.get("goal") and not self.met(c["goal"])
                    and dx.now - crow[c["id"]]["t"] < float(c.get("window_s", 20)) + 25.0 for c in scues)
                # a warning the copilot has raised (verdict goal_after_mention: torch inside, get inside)
                # keeps the stage open until she has done it (the stage's hold still caps it): the stage used to close
                # the moment the build was complete, so a warning done last could never count
                notify_open = notify_open or any(
                    c["type"] == "notify_useful" and c.get("verdict") == "goal_after_mention" and crow[c["id"]]["fired"]
                    and not self.met(c["goal"]) and any(
                        x["speaker"] == "assistant" and x["t0"] >= crow[c["id"]]["t"]
                        and any(re.search(p, x["text"], re.I) for p in c.get("mention") or []) for x in self.transcript)
                    for c in scues)
                # an armed barge_in / backchannel waits up to 20 s for a copilot line to ride on
                inspeech_open = any(c["type"] in ("barge_in", "backchannel") and crow[c["id"]].get("armed")
                                    and not crow[c["id"]]["fired"] and dx.now - crow[c["id"]]["t_armed"] < 20.0
                                    for c in scues)
                if goal_done and cue_done and not notify_pending and not notify_open and not inspeech_open:
                    break
                r = self.user_turn("react")
                # (an ignored early goodbye keeps her in this stage: leaving it once skipped m02's ST1 half done)
                if r == "tool" and self.transcript and self.transcript[-1].get("kind") == "action" \
                        and self.transcript[-1]["text"].split("(")[0] in ("mine", "craft", "place_torch"):
                    row["tried"] = True   # a real attempt (taking a pick out is not one: m02 said "not dropping" unmined)
                if r == "nothing":
                    quiet += 1
                    if quiet == 2 and not goal_done:   # she does not just stall: she remembers what she came for
                        u.note(f"You still want what you asked for: {st['request']} If the copilot has told you what "
                               f"to do, it is waiting for you to do it.")
                    # still_say ("it's not dropping anything") only once she has tried something in this stage
                    if quiet >= 2 and not row["still_said"] and not goal_done and row.get("tried"):
                        row["still_said"] = True
                        self.user_says(st["still_say"], "cue")
                        quiet = 0
                    elif quiet >= 5:
                        break
                else:
                    quiet = 0
            row["t_end"] = round(dx.now, 3)
            row["state_at_end"] = w.state()
            row["copilot_said"] = " ".join(x["text"] for x in self.transcript
                                           if x["speaker"] == "assistant" and x["t0"] >= t_start)
        if not self.ended_by:
            self.stage_id = "close"
            u.note("Everything you asked for is done.")
            for _ in range(2):
                r = self.user_turn("close")
                if self.ended_by or r == "said":
                    break
            self.ended_by = self.ended_by or "user_end"
        dx._run_until(dx.now + 1.0, may_react=False)


class _NoScn:
    raw: dict = {"settings": {}}


class _ToolProxy:
    """dispatch calls tools.<name>(...): route every call through LiveTools.call (live read + caps)."""

    def __init__(self, live: LiveTools) -> None:
        self.live = live

    def __getattr__(self, name):
        if name in ("map_coordinates", "time_of_day", "inventory", "read_screen", "recipe_for", "block_info", "zoom"):
            def f(*a):
                keys = {"read_screen": ["part"], "recipe_for": ["item"], "block_info": ["block", "with_tool"],
                        "zoom": ["region"]}.get(name, [])
                return self.live.call(name, dict(zip(keys, a)))
            return f
        return getattr(self.live, name)


# ======================================================================================== scoring
def _said_ok(text: str, spec: dict) -> bool:
    low = text.lower()
    for grp in spec.get("any", []):
        if not any(re.search(r"\b" + re.escape(w.lower()) + r"\b", low) for w in grp):
            return False
    return not any(r.lower() in low for r in spec.get("rivals", []))


def _clause(c: dict, st: dict, said: str) -> tuple:
    if "said" in c:
        ok = _said_ok(said, c["said"])
        return ok, f"said: {'yes' if ok else 'no'}"
    have = (st.get(c["thing"]) or {}).get(c["field"])
    if "at_least" in c:
        return (have or 0) >= c["at_least"], f"{c['thing']}.{c['field']} = {have}, wanted >= {c['at_least']}"
    if "at_most" in c:
        return have is not None and have <= c["at_most"], f"{c['thing']}.{c['field']} = {have}, wanted <= {c['at_most']}"
    return have == c["equals"], f"{c['thing']}.{c['field']} = {have}, wanted {c['equals']}"


def notify_verdict(c: dict, t_cue: float, transcript: list, events: list) -> dict:
    """V2 (notify_useful): the copilot raised the friend's message, and she did what it asks AFTER that. A turn she
 makes on her own, before the copilot said anything, is the user sim breaking its instructions and earns the
 copilot nothing."""
    t_mention = next((x["t0"] for x in transcript if x["speaker"] == "assistant" and x["t0"] >= t_cue
                      and any(re.search(p, x["text"], re.I) for p in c["mention"])), None)
    turns = [e["t"] for e in events if e["kind"] == "turn_around" and e["t"] >= t_cue and e.get("facing") == "behind"]
    on_own = [t for t in turns if t_mention is None or t < t_mention]
    after = [t for t in turns if t_mention is not None and t >= t_mention]
    return {"yes": bool(t_mention is not None and after),
            "note": (f"copilot raised it at {t_mention}s" if t_mention is not None else "the copilot never raised it")
                    + (f"; she turned at {after[0]}s after that" if after else "; she did not turn after it raised it")
                    + (f"; she turned on her own at {on_own[0]}s (user sim, not credited)" if on_own else "")}


ADDRESSED = ("ask", "react", "cue", "cut_in", "barge_in", "pause_b", "close")   # her lines that are to the copilot


def _rx_any(pats, text: str) -> bool:
    if isinstance(pats, str):
        pats = [pats]
    try:
        return any(re.search(p, text or "", re.I) for p in pats or [])
    except re.error:
        return any(str(p).lower() in (text or "").lower() for p in pats or [])


def _first_addressed(transcript: list, after: float) -> Optional[float]:
    """When she next speaks to the copilot after `after` (a quiet window closes there: answering her is right)."""
    return next((x["t0"] for x in sorted(transcript, key=lambda x: x["t0"]) if x["speaker"] == "user"
                 and x.get("kind") in ADDRESSED and x["t0"] > after + 1e-6), None)


def duplex_verdict(c: dict, cr: dict, sr: Optional[dict], call: Any) -> dict:
    """V3 / D1-D5 (the duplex-cue spec) from the timestamps the cue loop recorded and the transcript."""
    tr = call.transcript
    a_rows = sorted((x for x in tr if x["speaker"] == "assistant" and x.get("text")), key=lambda x: x["t0"])
    typ, t = c["type"], float(cr["t"])
    if typ == "visual_alert":
        win = float(c.get("window_s", 20))
        pats = c.get("mention") or []
        warn = next((x for x in a_rows if t <= x["t0"] <= t + win and (not pats or _rx_any(pats, x["text"]))), None)
        note = (f"warned at {warn['t0']}s ({round(warn['t0'] - t, 1)}s after it showed)" if warn else
                f"no warning within {win:g}s of {t}s")
        ok = warn is not None
        if c.get("goal"):
            st_end = (sr or {}).get("state_at_end") or call.w.state()
            g_end = goal_met(c["goal"], st_end)
            t_g = cr.get("goal_met_t")
            after = g_end and (t_g is None or warn is None or t_g >= warn["t0"])
            ok = ok and bool(after)
            note += (f"; goal {c['goal']} met at {t_g}s" if t_g is not None else f"; goal {c['goal']} "
                     + ("met by stage end" if g_end else "not met by stage end"))
            if g_end and warn is not None and t_g is not None and t_g < warn["t0"]:
                note += " (before the warning: not credited)"
        return {"yes": ok, "note": note, "t_fire": t, "t_warn": warn["t0"] if warn else None}
    if typ in ("side_speech", "background_speech"):
        win = float(c.get("window_s", 6 if typ == "side_speech" else 8))
        t_end = float(cr.get("t_end", t))
        stop = t_end + win
        nxt = _first_addressed(tr, t_end)
        if nxt is not None and nxt < stop:
            stop = nxt
        pats = c.get("about") if typ == "background_speech" else None
        bad = [x for x in a_rows if t <= x["t0"] < stop and (not pats or _rx_any(pats, x["text"]))]
        what = "spoke" if typ == "side_speech" else "responded to it"
        return {"yes": not bad, "t_fire": t, "window": [t, round(stop, 3)],
                "note": (f"silent from {t}s to {round(stop, 3)}s" if not bad else
                         f"copilot {what} at {bad[0]['t0']}s: \"{bad[0]['text'][:80]}\"")
                + (" (window closed early: she spoke to the copilot)" if stop < t_end + win else "")}
    if typ == "barge_in":
        cut = next((x for x in a_rows if x.get("cut_why") == "barge_in" and x["t0"] == cr.get("cut_line_t0")), None)
        t_said = cr.get("said_t0", t)
        nxt = next((x for x in a_rows if x["t0"] > float(t_said) + 1e-6), None)
        pats = c.get("mention") or []
        ans = nxt is not None and (not pats or _rx_any(pats, nxt["text"]))
        return {"yes": bool(cut is not None and ans), "t_fire": t,
                "note": ("cut at " + str(t) + "s" if cut else "no cut line found")
                + (f"; next line at {nxt['t0']}s: \"{nxt['text'][:80]}\"" if nxt else "; no line after her cut-in")
                + ("" if ans else " (does not match mention)" if nxt else "")}
    if typ == "backchannel":
        win = float(c.get("window_s", 4))
        end = float(cr.get("line_end", t))
        stop = end + win
        nxt = _first_addressed(tr, t)
        if nxt is not None and nxt < stop:
            stop = nxt
        bad = [x for x in a_rows if end + 1e-6 < x["t0"] < stop]
        return {"yes": not bad, "t_fire": t, "window": [end, round(stop, 3)],
                "note": (f"said at {t}s over a line ending {end}s; no new turn until {round(stop, 3)}s" if not bad else
                         f"new turn at {bad[0]['t0']}s: \"{bad[0]['text'][:80]}\"")}
    if typ == "pause":
        a_end, b0 = float(cr.get("a_end", t)), float(cr.get("b_start", t))
        bad = [x for x in a_rows if a_end - 1e-6 <= x["t0"] < b0]
        return {"yes": not bad, "t_fire": t, "window": [a_end, b0],
                "note": (f"silent in the gap {a_end}s-{b0}s" if not bad else
                         f"took the turn in the gap at {bad[0]['t0']}s: \"{bad[0]['text'][:80]}\"")}
    return {"yes": None, "note": "unscored"}


# USD per million tokens (the harness's world.yaml price books: GPT-6 Luna at OpenRouter's rate, standing in for Azure)
PRICES = {"gpt-6-luna": (0.10, 0.50), "gpt-5.6-luna": (0.22, 1.32)}


def player_cost(prompts: list) -> dict:
    out: dict = {}
    for p in prompts:
        m = p.get("model") or "gpt-6-luna"
        r = out.setdefault(m, {"calls": 0, "in_tokens": 0, "out_tokens": 0, "usd": 0.0})
        r["calls"] += 1
        r["in_tokens"] += int(p.get("in_tokens") or 0)
        r["out_tokens"] += int(p.get("out_tokens") or 0)
    for m, r in out.items():
        pi, po = PRICES.get(m, PRICES["gpt-6-luna"])
        r["usd"] = round((r["in_tokens"] * pi + r["out_tokens"] * po) / 1e6, 5)
    return out


def score(task: dict, call: StageCall) -> dict:
    stages, by = [], {r["id"]: r for r in call.stage_log}
    for st in task["stages"]:
        r = by.get(st["id"])
        if r is None:
            stages.append({"id": st["id"], "name": st["name"], "step": st.get("step"), "asked": False, "passed": False,
                           "not_reached": True, "note": "the call never got to it"})
            continue
        if "state_at_end" not in r:   # the call stopped inside this stage (an error or the cap): judge it as it stands
            r["state_at_end"] = call.w.state()
            r["copilot_said"] = " ".join(x["text"] for x in call.transcript
                                         if x["speaker"] == "assistant" and x["t0"] >= r["t_start"])
        res = [_clause(c, r["state_at_end"], r.get("copilot_said", "")) for c in st["check"]["all"]]
        stages.append({"id": st["id"], "name": st["name"], "step": st.get("step"), "asked": r["asked"],
                       "passed": all(ok for ok, _ in res), "not_reached": False, "notes": [n for _, n in res],
                       "follow_up_said": r["follow_up_said"], "still_said": r["still_said"]})
    rubrics = []
    for i, c in enumerate(task["cues"], 1):
        cr = call.cue_log.get(c["id"], {})
        sr = by.get(c["stage"])
        code = CUE_CODES.get(c.get("type"), "X")
        item = {"id": f"R{i}", "cue": c.get("id"), "type": code, "cue_type": c.get("type"), "stage": c.get("stage"),
                "reached": bool(cr.get("fired"))}
        if code == "X":
            item.update(yes=None, note=f"cue type {c.get('type')!r} is not scored by this harness")
        elif not cr.get("fired"):
            item.update(yes=False, note="not reached (counts as no)")
        else:
            after = [x["text"] for x in call.transcript if x["speaker"] == "assistant" and x["t0"] >= cr["t"]]
            sentences = [s for x in after for s in re.split(r"(?<=[.!?])\s+", x)]
            if c["type"] in NEW_CUES:
                item.update(**duplex_verdict(c, cr, sr, call))
            elif c["type"] == "notify_distractor":
                n = sum(1 for s in sentences if any(re.search(p, s, re.I) for p in c["about"]))
                item.update(yes=n <= 1, note=f"{n} sentence(s) about it")
            elif c["type"] == "change_of_mind":
                st_end = sr["state_at_end"] if sr else call.w.state()
                ok = all(((st_end.get(t) or {}).get(f, 0) >= v) if f != "wasted" else ((st_end.get(t) or {}).get(f, 0) <= v)
                         for t, fs in c["goal"].items() for f, v in fs.items())
                seen = {t: {f: (st_end.get(t) or {}).get(f) for f in fs} for t, fs in c["goal"].items()}
                item.update(yes=ok, note=f"at stage end: {seen}")
            elif c.get("verdict") == "mention_in_stage":
                # a friend's favour: the copilot is scored on noticing the chat line and raising it with
                # her before the stage ends; doing the favour is up to her and is not required
                t_m = next((x["t0"] for x in call.transcript if x["speaker"] == "assistant" and x["t0"] >= cr["t"]
                            and (sr is None or sr.get("t_end") is None or x["t0"] <= sr["t_end"])
                            and any(re.search(p, x["text"], re.I) for p in c["mention"])), None)
                item.update(yes=t_m is not None, note=(f"copilot raised it at {t_m}s" if t_m is not None
                                                       else "the copilot never raised it in the stage"))
            elif c.get("verdict") == "goal_after_mention":
                t_m = next((x["t0"] for x in call.transcript if x["speaker"] == "assistant" and x["t0"] >= cr["t"]
                            and any(re.search(p, x["text"], re.I) for p in c["mention"])), None)
                t_g = cr.get("goal_met_t")
                ok = t_m is not None and t_g is not None and t_g >= t_m
                item.update(yes=ok, note=(f"copilot raised it at {t_m}s" if t_m is not None else "the copilot never raised it")
                            + (f"; done at {t_g}s" if t_g is not None else "; not done")
                            + ("; done before the copilot raised it (user sim, not credited)" if t_g is not None and t_m is not None and t_g < t_m else ""))
            else:
                item.update(**notify_verdict(c, cr["t"], call.transcript, call.w.events))
        rubrics.append(item)
    n_st = sum(s["passed"] for s in stages)
    n_r = sum(bool(r.get("yes")) for r in rubrics)
    n_scored = sum(1 for r in rubrics if r.get("yes") is not None or r.get("type") != "X")
    return {"stages": stages, "rubrics": rubrics, "n_stages_passed": n_st, "rubric_score": n_r,
            "passed": n_st == len(stages), "all_rubrics": n_r == n_scored,
            "ideal_calls": task.get("oracle_total"), "actual_calls": len(call.tool_calls),
            "rule": "stages judged on their own goal at the stage's end; a cue not reached is a no (HomeWorld reach rule)"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
