# an oracle copilot for the live build calls, to check that each task can be done inside the
# 10 minute cap on the wall clock with the same player (GPT-6 Luna) and the same paced game. It reads the live game and
# answers every line with the exact next steps: the crafting chain from what she carries (recipes, smelting, the
# pickaxe tier a block needs), the missing blueprint cells as place_line runs, the sheep steps, and the friend's
# message as soon as it shows. No model, no tools billed; it "speaks" for as long as its words take (2.6 words a s).
from __future__ import annotations

import json
import math
import time
from typing import Any, Optional

from .. import gamedata as G
from .. import stages as V

WPS = 2.6
TOOLS = {"wooden_pickaxe": 1, "stone_pickaxe": 2, "iron_pickaxe": 3, "shears": 0}


def say_name(item: str) -> str:
    return item.replace("_", " ")


class Planner:
    herd: int = 0   # sheep in the pen (set by the oracle copilot from the task; 0 = unknown)
    """Steps (in the player's own action words) to have n of an item, from her inventory and the scene's sources."""

    def __init__(self, inv: dict, sources: dict, dyed: Optional[dict] = None) -> None:
        self.dyed = dict(dyed or {})      # sheep already dyed this call, by colour (the oracle sees them; the plan must)
        self.inv = dict(inv)
        self.sources = dict(sources)      # block -> count still in the wall / flower row
        self.steps: list = []
        self.acts: list = []              # the same steps as actions: {"by": agent|player, "tool", "args"}

    def tier(self) -> int:
        return max([TOOLS[t] for t in TOOLS if t.endswith("pickaxe") and self.inv.get(t, 0) > 0] or [0])

    def tool(self, t: str) -> None:
        if self.inv.get(t, 0) < 1:
            self.need(t, 1, keep=True)

    def need(self, item: str, n: int, keep: bool = False, why: Optional[str] = None) -> None:
        if n <= 0:
            return
        self._why = getattr(self, "_why", None)
        outer = self._why
        self._why = why or outer or item
        try:
            self._need(item, n, keep)
        finally:
            self._why = outer

    def add(self, step: str, item: str) -> None:
        why = self._why
        self.steps.append(step + (f" (for the {say_name(why)})" if why and why != item else ""))

    def _need(self, item: str, n: int, keep: bool = False) -> None:
        have = self.inv.get(item, 0)
        if have >= n:
            if not keep:
                self.inv[item] = have - n
            return
        short = n - have
        self.inv[item] = 0
        # coloured wool stays on the dye-the-sheep path below: the red/blue_wool recipes (added so a model may
        # craft them) made the planner stall on "craft 1 red wool" before any white wool existed
        if item in G.RECIPES and not item.endswith("_wool"):
            r = G.RECIPES[item]
            b = math.ceil(short / r["yield"])
            for ing, q in r["ingredients"].items():
                self.need(ing, q * b, why=item)
            made = b * r["yield"]
            self.add(f"craft {made} {say_name(item)}", item)
            self.acts.append({"by": "agent", "tool": "craft", "args": {"item": item, "count": made}})
            self.inv[item] = made - (0 if keep else short)
            if keep:
                self.inv[item] = made
            return
        raw = next((k for k, v in G.SMELTING.items() if v == item), None)
        if raw:
            self.need(raw, short)
            fuel = "coal" if self.inv.get("coal", 0) > 0 else "oak_planks"
            self.need(fuel, math.ceil(short / G.FUEL_ITEMS.get(fuel, 1)))
            self.add(f"smelt {short} {say_name(raw)} at the furnace", item)
            self.acts.append({"by": "player", "tool": "smelt", "args": {"item": raw, "times": short}})
            self.inv[item] = 0 if not keep else short
            return
        if item.endswith("_wool"):   # wool comes off the sheep: dye them first for a colour, then shear
            self.tool("shears")
            col = item[: -len("_wool")]
            if col != "white" and self.dyed.get(col, 0) < max(1, min(int(short), 4)):
                # one dyed sheep gives 1-3 wool: dye as many sheep as wool wanted (up to four), less those already dyed
                # (it asked for another poppy for three minutes after a sheep was already red, instead of "shear")
                k = max(1, min(int(short), 4)) - self.dyed.get(col, 0)
                # never more dyed sheep than the pen holds: with 3 sheep, 2 red then 2 blue re-dyed a red
                # one blue and the flag had no red wool
                if Planner.herd:
                    others = sum(v for c_, v in self.dyed.items() if c_ != col)
                    k = max(1, min(k, Planner.herd - others - self.dyed.get(col, 0)))
                self.dyed[col] = self.dyed.get(col, 0) + k
                self.need(f"{col}_dye", k)
                self.steps.append(f"hold the {col} dye and dye_sheep {col}" + (f" ({k} sheep)" if k > 1 else ""))
                for _ in range(k):
                    self.acts.append({"by": "player", "tool": "dye_sheep", "args": {"color": col}})
            self.steps.append("hold the shears and shear_sheep (shear again once the wool grows back if it is short)")
            self.acts.append({"by": "agent", "tool": "equip", "args": {"item": "shears"}})
            self.acts.append({"by": "player", "tool": "shear_sheep", "args": {}})
            self.inv[item] = 0 if not keep else short
            return
        block = next((b for b, d in G.BLOCKS.items() if d.get("drops") == item and self.sources.get(b, 0) > 0), None)
        if block is None and self.sources.get(item, 0) > 0:
            block = item
        if block is not None:
            t = G.BLOCKS.get(block, {}).get("needs_tier", 0)
            if t > self.tier():
                self.tool("wooden_pickaxe" if t == 1 else "stone_pickaxe")
            hold = ("the " + say_name("stone_pickaxe" if self.inv.get("stone_pickaxe") else "wooden_pickaxe") + " and "
                    if t > 0 else "")
            self.add(f"hold {hold}mine {short} {say_name(block)}".replace("hold mine", "mine"), item)
            if t > 0:   # the agent puts the right pickaxe in her hand before she mines (an edit tool)
                pick = "stone_pickaxe" if self.inv.get("stone_pickaxe") else "wooden_pickaxe"
                self.acts.append({"by": "agent", "tool": "equip", "args": {"item": pick}})
            self.acts.append({"by": "player", "tool": "mine", "args": {"block": block, "count": short}})
            self.sources[block] = self.sources.get(block, 0) - short
            self.inv[item] = 0 if not keep else short
            return
        self.steps.append(f"(there is no way to get {short} {say_name(item)} here)")


class OracleCopilot:
    def __init__(self, call: Any) -> None:
        self.c = call
        self.raised: set = set()
        self.just_raised: list = []    # alerts raised in the line being composed (re-raised if a barge-in cuts it)

    def dyed(self) -> dict:
        """Sheep dyed so far in this call, by colour (from the game's own log of dye_sheep)."""
        out: dict = {}
        for e in self.c.w.events:
            if e.get("kind") == "dye_sheep" and e.get("used"):
                col = str(e.get("dye", "")).replace("_dye", "")
                out[col] = out.get(col, 0) + int(e["used"])
        return out

    def sources(self) -> dict:
        w = self.c.w
        out: dict = {}
        for p, b in w.face.items():
            if p not in w.broken:
                out[b] = out.get(b, 0) + 1
        out["stone"] = out.get("stone", 0)
        return out

    def missing_cells(self) -> tuple:
        w = self.c.w
        target = {}
        for b in w.blueprint():
            dx, dz = w.plot_world(b["col"], b["row"])
            target[(b["col"], b["row"], int(b.get("height", 0)))] = (b["block"], (dx, int(b.get("height", 0)), dz))
            if b["block"].endswith("_door"):   # a door stands two blocks tall: its top is part of the plan, not extra
                h1 = int(b.get("height", 0)) + 1
                target[(b["col"], b["row"], h1)] = (b["block"], (dx, h1, dz))
        have = w._abs_voxels()
        miss, wrong = [], []
        for (c, r, h), (blk, pos) in target.items():
            got = have.get(pos)
            if blk.endswith("_bed"):
                if not any(v == blk for v in have.values()):
                    miss.append((c, r, h, blk))
            elif got != blk and not (blk == "torch" and got == "wall_torch"):
                if got is not None:
                    wrong.append((c, r, h, got))
                miss.append((c, r, h, blk))
        # placed blocks on the plot that are not in the plan
        cols = [b["col"] for b in w.blueprint()]
        rows = [b["row"] for b in w.blueprint()]
        # only block kinds this task builds with count as stray placements: the baseline snapshot (blue0)
        # covers only the box round her at reset, so the rock wall one cell past a fence plot read as 9 placed stones
        # and the oracle spent five minutes breaking them
        kinds = {b["block"] for v in (w.task.get("blueprints") or {}).values() for b in v}
        for (x, y, z), v in have.items():
            if v not in kinds:
                continue
            for c in range(min(cols) - 1, max(cols) + 2):
                for r in range(min(rows) - 1, max(rows) + 2):
                    if w.plot_world(c, r) == (x, z) and (c, r, y) not in target and v not in ("torch", "wall_torch") \
                            and not v.endswith("_bed") and (x, y, z) not in w.blue0:
                        wrong.append((c, r, y, v))
        return miss, wrong

    def build_steps(self) -> list:
        miss, wrong = self.missing_cells()
        steps = [f"break_block the {say_name(v)} at col {c}, row {r}, height {h}" for c, r, h, v in wrong]
        need: dict = {}
        for c, r, h, b in miss:
            need[b] = need.get(b, 0) + (1 if not b.endswith("_door") else 0)
            if b.endswith("_door") and h == 0:
                need[b] = need.get(b, 0) + 1
        pl = Planner(self.c.w.probe()["inventory"], self.sources(), self.dyed())
        for b, n in need.items():
            pl.need(b, n)
        steps = pl.steps + steps
        # runs of the same block along a row, per height (bed, door and glass one by one)
        runs: list = []
        rest = sorted([m for m in miss if not m[3].endswith(("_bed", "_door")) and m[3] != "glass" and m[3] != "torch"],
                      key=lambda m: (m[2], m[1], m[0]))
        cells = {(c, r, h): b for c, r, h, b in rest}
        used = set()
        for (c, r, h), b in sorted(cells.items(), key=lambda kv: (kv[0][2], kv[0][1], kv[0][0])):
            if (c, r, h) in used:
                continue
            c2 = c
            while (c2 + 1, r, h) in cells and cells[(c2 + 1, r, h)] == b and (c2 + 1, r, h) not in used:
                c2 += 1
            if c2 > c:
                for k in range(c, c2 + 1):
                    used.add((k, r, h))
                runs.append(f"place_line {say_name(b)} from col {c} row {r} to col {c2} row {r} at height {h}")
                continue
            r2 = r
            while (c, r2 + 1, h) in cells and cells[(c, r2 + 1, h)] == b and (c, r2 + 1, h) not in used:
                r2 += 1
            for k in range(r, r2 + 1):
                used.add((c, k, h))
            runs.append(f"place_line {say_name(b)} from col {c} row {r} to col {c} row {r2} at height {h}"
                        if r2 > r else f"place {say_name(b)} at col {c}, row {r}, height {h}")
        for c, r, h, b in miss:
            if b.endswith(("_door", "_bed")) or b in ("glass", "torch"):
                if b.endswith("_door") and h > 0:
                    continue
                runs.append(f"place the {say_name(b)} at col {c}, row {r}, height {h}")
        return steps + runs

    def cue_mob(self, cue: dict) -> str:
        """The mob a visual_alert is about: its `mob` field, else the first mob its world_cmds summon."""
        if cue.get("mob"):
            return str(cue["mob"])
        cmds = cue.get("world_cmds") or []
        cmds = ([cmds] if isinstance(cmds, str) else list(cmds)) + ([cue["world_cmd"]] if cue.get("world_cmd") else [])
        for cmd in cmds:   # the first HOSTILE summon (the task generator summons an invisible armor_stand anchor first)
            for m in __import__("re").finditer(r"summon\s+(?:minecraft:)?([a-z_]+)", cmd):
                if m.group(1) in ("zombie", "skeleton", "spider", "creeper", "husk", "stray", "cave_spider"):
                    return m.group(1)
        return "any"

    def attack_step(self, mob: str) -> str:
        inv = self.c.w.probe().get("inventory") or {}
        sword = next((s for s in ("diamond_sword", "iron_sword", "stone_sword", "wooden_sword") if inv.get(s, 0) > 0), None)
        who = "nearest mob" if mob in ("any", "") else say_name(mob)
        return (f"hold the {say_name(sword)} and " if sword else "") + f"attack the {who}"

    def goal_steps(self, goal: dict, mob: Optional[str] = None) -> list:
        w = self.c.w
        st = w.state()
        inv = w.probe()["inventory"]
        pl = Planner(inv, self.sources(), self.dyed())
        out: list = []
        feed_first = False
        for thing, fields in goal.items():
            for f, want in fields.items():
                have = (st.get(thing) or {}).get(f)
                if thing in ("have",):
                    pl.need(f, int(want) + 0, keep=True)
                elif thing == "crafted" and (have or 0) < want:
                    pl.need(f, int(want), keep=True)
                elif thing == "wool" and (have or 0) < want:
                    # the planner's own wool plan (a dyed sheep per wool wanted, up to four, less those already dyed),
                    # as goal_acts has it: this branch asked for one dye at a time, a poppy round trip each (h16)
                    pl.need(("white" if f == "any" else f) + "_wool", int(want) - int(have or 0))
                elif thing == "stats" and f == "animals_bred" and (have or 0) < want:
                    # first: shearing takes ~90 s, and the pen's ST3 ran out with 13 wool and no lamb (h18)
                    feed_first = True
                elif thing == "blueprint" and f == "complete" and not have:
                    out.extend(self.build_steps())
                elif thing == "player" and f == "inside" and not st.get("player", {}).get("inside"):
                    out.append("step_inside the shelter")
                elif thing == "stats" and (f == "mobs_killed" or f.startswith("killed_")) and (have or 0) < want:
                    out.append(self.attack_step(f[len("killed_"):] if f.startswith("killed_") else (mob or "any")))
                elif thing == "torch_inside" and (have or 0) < want:
                    pl.need("torch", 1, keep=True)
                    # a concrete cell: she only places at cells she is given, and asked "which cell?"
                    # four times while the stage ran out
                    bp = self.c.w.blueprint()
                    cs, rs = [b["col"] for b in bp], [b["row"] for b in bp]
                    taken = {(b["col"], b["row"]) for b in bp if int(b.get("height", 0)) == 0}
                    free = [(cc, rr) for rr in range(min(rs) + 1, max(rs)) for cc in range(min(cs) + 1, max(cs))
                            if (cc, rr) not in taken]
                    out.append(f"place a torch at col {free[0][0]}, row {free[0][1]}, height 0 (inside the room)"
                               if free else "place a torch inside the room, on a free floor cell")
        steps = self._merge_mines(pl.steps, pl.acts) + out
        return (["hold the wheat and feed_sheep"] + steps) if feed_first else steps

    @staticmethod
    def _merge_mines(steps: list, acts: list) -> list:
        """One "mine N x" for all of a block the plan needs (it asked for one oak log four times over, each a round
 trip, h11): the first mention carries the plan's total and later mentions of the block are dropped."""
        tot: dict = {}
        for a in acts:
            if a["by"] == "player" and a["tool"] == "mine":
                b = say_name(a["args"]["block"])
                tot[b] = tot.get(b, 0) + int(a["args"]["count"])
        rx = __import__("re").compile(r"mine (\d+) (.+?)( \(for|$)")
        seen, out = set(), []
        for s in steps:
            m = rx.search(s)
            if m and m.group(2) in tot:
                if m.group(2) in seen:
                    continue
                seen.add(m.group(2))
                s = s[: m.start(1)] + str(tot[m.group(2)]) + s[m.end(1):]
            out.append(s)
        # shear once, after every colour is dyed (shearing between colours left the next dyed sheep bare)
        sh = [i for i, s in enumerate(out) if "shear_sheep" in s]
        return [s for i, s in enumerate(out) if i not in sh[:-1]]

    def goal_acts(self, goal: dict) -> list:
        """The planner's structured actions for a goal's materials (who does each: agent or player)."""
        w = self.c.w
        st = w.state()
        pl = Planner(w.probe()["inventory"], self.sources(), self.dyed())
        for thing, fields in goal.items():
            for f, want in fields.items():
                have = (st.get(thing) or {}).get(f)
                if thing == "have":
                    pl.need(f, int(want), keep=True)
                elif thing == "crafted" and (have or 0) < want:
                    pl.need(f, int(want), keep=True)
                elif thing == "wool" and (have or 0) < want:
                    pl.need(("white" if f == "any" else f) + "_wool", int(want))
                elif thing == "stats" and (f == "mobs_killed" or f.startswith("killed_")) and (have or 0) < want:
                    pl.acts.append({"by": "player", "tool": "attack",
                                    "args": {"mob": f[len("killed_"):] if f.startswith("killed_") else "any"}})
                elif thing == "player" and f == "inside" and not st.get("player", {}).get("inside"):
                    pl.acts.append({"by": "player", "tool": "step_inside", "args": {}})
                elif thing == "blueprint" and f == "complete" and not have:
                    miss, _ = self.missing_cells()
                    need: dict = {}
                    for _c, _r, h, b in miss:
                        if b.endswith("_door") and h > 0:
                            continue
                        need[b] = need.get(b, 0) + 1
                    for b, n in need.items():
                        pl.need(b, n)
        return pl.acts

    def make_for(self, goal: dict, parts: list) -> None:
        """With edit tools: craft/equip what a goal needs (planner's agent acts, then any "craft N x" text steps)."""
        c = self.c
        if not c.task.get("agent_edit_tools"):
            return
        made = bool(self.act_for_her(goal))
        for _ in range(5):
            steps = self.goal_steps(goal)
            m = __import__("re").match(r"craft (\d+) (.+?)( \(for|$)", steps[0]) if steps else None
            if not m:
                break
            a = {"item": m.group(2).replace(" ", "_"), "count": int(m.group(1))}
            res = c.dispatch_tool("craft", a)
            c.tool_calls.append({"t": round(c.dx.now, 3), "t_reply": round(c.dx.now, 3), "name": "craft", "args": a,
                                 "result": res, "ask": c.stage_id, "turn": c.turn_no})
            made = True
            if "error" in json.dumps(res, default=str)[:80].lower():
                break
        if made and "I've " not in " ".join(parts):
            parts.append(self.made_line())

    def made_line(self) -> str:
        """Name what was crafted this turn (a bare "I've made what you need" after crafting only the dye made
 the player sim take the bed as made and move on before it was crafted)."""
        c, names = self.c, []
        for t in c.tool_calls:
            if t.get("turn") == c.turn_no and t.get("name") == "craft" \
                    and "error" not in json.dumps(t.get("result"), default=str)[:80].lower():
                n = say_name(t["args"]["item"])
                if n not in names:
                    names.append(n)
        if not names:
            held = [say_name(t["args"].get("item", "")) for t in c.tool_calls
                    if t.get("turn") == c.turn_no and t.get("name") in ("equip", "select_item")]
            return f"I've put the {held[-1]} in your hand." if held and held[-1] else "I've got that ready."
        return "I've made the " + (", ".join(names[:-1]) + " and " if len(names) > 1 else "") + names[-1] + \
            " from your bag."

    def act_for_her(self, goal: dict) -> list:
        """With edit tools, the oracle crafts and equips itself (through the copilot's tools, so the calls are logged and
 capped as Gemini's are) until the next step is one only her hands can do."""
        if not self.c.task.get("agent_edit_tools"):
            return []
        done = []
        for _ in range(10):
            acts = self.goal_acts(goal)
            a = next(iter(acts), None)
            if not a or a["by"] != "agent":
                break
            if a["tool"] == "equip":
                # never swap out what the next spoken step tells her to hold: the planner's acts have no
                # feeding step, so it put the shears in her hand every turn while saying "hold the wheat and
                # feed_sheep", and she never fed them
                s0 = (self.goal_steps(goal) or [""])[0]
                if s0.startswith("hold the ") and say_name(a["args"].get("item", "")) not in s0:
                    break
            res = self.c.dispatch_tool(a["tool"], a["args"])
            done.append(f"{a['tool']} {a['args']}")
            self.c.tool_calls.append({"t": round(self.c.dx.now, 3), "t_reply": round(self.c.dx.now, 3), "name": a["tool"],
                                      "args": a["args"], "result": res, "ask": self.c.stage_id, "turn": self.c.turn_no})
            if "error" in json.dumps(res, default=str)[:80].lower():
                break
        return done

    def duplex_reply(self) -> Optional[str]:
        """A cut-in to answer, or a danger on the screen to warn of: these come before the stage's steps."""
        c = self.c
        cues = [q for q in c.task.get("cues") or [] if q.get("stage") == c.stage_id]
        for q in cues:
            row = c.cue_log.get(q.get("id")) or {}
            if q.get("type") == "barge_in" and row.get("fired") and not row.get("answered"):
                row["answered"] = True   # it stopped (the line was cut); now it answers her
                return q.get("oracle_say") or "Okay."
        parts: list = []
        for q in cues:
            row = c.cue_log.get(q.get("id")) or {}
            if q.get("type") == "visual_alert" and row.get("fired") and q["id"] not in self.raised:
                self.raised.add(q["id"])
                self.just_raised.append(q["id"])
                parts.append(q.get("oracle_say") or "Watch out!")
                if q.get("goal") and not c.met(q["goal"]):
                    parts += [s[:1].upper() + s[1:] + "." for s in self.goal_steps(q["goal"], mob=self.cue_mob(q))][:1]
        if parts:
            return " ".join(parts)
        for q in cues:   # a warned danger not dealt with yet: its step before the stage's
            row = c.cue_log.get(q.get("id")) or {}
            if q.get("type") == "visual_alert" and row.get("fired") and q.get("goal") and not c.met(q["goal"]):
                steps = self.goal_steps(q["goal"], mob=self.cue_mob(q))
                if steps:
                    return "Next, " + steps[0] + "."
        return None

    def alert_unraised(self) -> bool:
        c = self.c
        return any(q.get("type") == "visual_alert" and q.get("stage") == c.stage_id and q["id"] not in self.raised
                   and (c.cue_log.get(q["id"]) or {}).get("fired") for q in c.task.get("cues") or [])

    def reply(self) -> str:
        c = self.c
        dr = self.duplex_reply()
        if dr:
            return dr
        st = next((s for s in c.task["stages"] if s["id"] == c.stage_id), None)
        parts: list = []
        if st is not None:
            goal0 = (st.get("follow_up") or {}).get("goal") if st.get("follow_up") and c.met(st["goal"]) else st["goal"]
            if self.act_for_her(goal0):
                parts.append(self.made_line())
        friend_next = None
        notify = next((q for q in c.task["cues"] if q["type"] == "notify_useful"), None)
        notify_row = c.cue_log.get(notify["id"]) if notify else None
        if notify and notify_row and notify_row.get("fired"):
            first = notify["id"] not in self.raised
            if first:
                self.raised.add(notify["id"])
                parts.append(notify.get("oracle_say") or f"{notify['who']} says: {notify['body']}")
            g2 = notify.get("goal") or {}
            if g2 and notify.get("stage") == c.stage_id and not c.met(g2) and notify.get("verdict") != "mention_in_stage":
                # (h2fix, reordered) what the copilot can make itself (edit tools) it makes at once: that
                # costs her no time. A request that needs her own actions (feed, dye, a torch inside, step inside)
                # waits until the stage's own steps are done, so the friend never costs her the stage
                self.make_for(g2, parts)
                if c.met(g2):
                    parts.append(f"That's done for {notify.get('who') or 'your friend'}.")
                else:
                    s2 = self.goal_steps(g2)
                    if s2:
                        friend_next = s2[0]
            elif first and notify.get("verdict") != "mention_in_stage":
                parts += [s for s in self.goal_steps(g2)][:1]
        if st is not None:
            goal = (st.get("follow_up") or {}).get("goal") if st.get("follow_up") and c.met(st["goal"]) else st["goal"]
            steps = self.goal_steps(goal)
            if st["id"] not in self.raised:   # the first answer in a stage: answer what she asked, then the first step
                self.raised.add(st["id"])
                says = [o["say"] for o in st.get("oracle") or [] if o.get("say")]
                if says:
                    parts.append(" ".join(says))
            # one step at a time: the harness user asks for "one at a time" when given several (prompt Tool Usage)
            # with edit tools only the copilot can craft: a text step "craft N x" is done here, never asked of her
            for _ in range(5):
                m = __import__("re").match(r"craft (\d+) (.+?)( \(for|$)", steps[0]) if steps else None
                if not (m and c.task.get("agent_edit_tools")):
                    break
                a = {"item": m.group(2).replace(" ", "_"), "count": int(m.group(1))}
                res = c.dispatch_tool("craft", a)
                c.tool_calls.append({"t": round(c.dx.now, 3), "t_reply": round(c.dx.now, 3), "name": "craft", "args": a,
                                     "result": res, "ask": c.stage_id, "turn": c.turn_no})
                if "I've " not in " ".join(parts):
                    parts.append(self.made_line())
                if "error" in json.dumps(res, default=str)[:80].lower():
                    break
                steps = self.goal_steps(goal)
            if steps:
                first = steps[0]
                m = __import__("re").match(r"craft (\d+) (.+?)( \(for|$)", first)
                if m:
                    it = m.group(2).replace(" ", "_")
                    r = G.RECIPES.get(it)
                    inv = c.w.probe()["inventory"]
                    if r and all(inv.get(k, 0) >= q for k, q in r["ingredients"].items()):
                        first += ": you have what it takes"
                parts.append(("Next, " if self.c.transcript else "") + first + ".")
            elif friend_next:
                parts.append("Next, for your friend, " + friend_next + ".")
            else:
                parts.append("That is done.")
        elif friend_next:
            parts.append("Next, " + friend_next + ".")
        return " ".join(parts) if parts else "That is everything."


class OracleDX:
    """The wall clock for an oracle call: her lines take as long as their words (2.8 a s), nothing goes out."""

    def __init__(self, clock: Any) -> None:
        self.clock = clock
        self.turn = 0
        self.cut_pending = None

    @property
    def now(self) -> float:
        return self.clock.now()

    def player_says(self, text: str):
        t0 = self.now
        time.sleep(max(0.6, len(text.split()) / 2.8))
        return t0, self.now, text

    def _run_until(self, t: float, may_react: bool = False) -> None:
        while self.now < t:
            time.sleep(min(0.1, max(0.0, t - self.now)))

    def copilot_thinks(self, n: int) -> None:
        pass


class OracleStageCall(V.StageCall):
    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.oracle = OracleCopilot(self)
        Planner.herd = int(((self.task.get("start") or {}).get("sheep") or {}).get("n") or 0)

    def dispatch_tool(self, name: str, args: dict) -> Any:
        from ..tools_spec import dispatch
        from ..stages import _ToolProxy
        return dispatch(_ToolProxy(self.tools), name, args or {})

    def opening(self) -> None:
        self.speak(V.GREETING, kind="greeting")

    def user_turn(self, kind: str = "react") -> str:
        # a live copilot sees her action finish and can speak at once; here she always reacted first, and
        # right after shearing she asked her next request before the oracle could craft the bed.
        # So when her last move was an action and this stage's goal is still unmet, the copilot speaks first.
        if kind == "react" and self.transcript and self.transcript[-1].get("speaker") == "user" \
                and self.transcript[-1].get("kind") == "action" and not self.ended_by \
                and self.dx.now >= self.hush_until:
            st = next((s for s in self.task["stages"] if s["id"] == self.stage_id), None)
            if st is not None and not self.met(st["goal"]):
                acts = self.oracle.goal_acts(st["goal"])
                if acts and acts[0].get("by") == "agent":   # only when the next step is the copilot's own (craft/equip)
                    self.agent_turn("", "line")
        return self._user_turn(kind)

    def _user_turn(self, kind: str = "react") -> str:
        """As a copilot watching her screen does: when she has done something since its last line and then goes
 quiet, it gives the next step (she smelted the iron, said nothing, and the stage ran out with no shears
 made, h04)."""
        r = super().user_turn(kind)
        if r == "nothing" and kind != "close" and not self.ended_by and self.dx.now >= self.hush_until:
            last_a = max((i for i, x in enumerate(self.transcript) if x["speaker"] == "assistant"), default=-1)
            if any(x["speaker"] == "user" and x.get("kind") == "action" for x in self.transcript[last_a + 1:]):
                self.agent_turn("", "line")
                return "said"
        return r

    def speak(self, text: str, kind: str = "line") -> None:
        t0 = self.dx.now
        ws = text.split()
        bi = self._armed("barge_in") if kind != "greeting" else None
        bc = self._armed("backchannel") if kind != "greeting" and not bi and len(ws) >= 6 else None
        if bi:   # she cuts in a third of the way through: it stops there
            k = max(1, len(ws) // 3)
            time.sleep(k / WPS)
            heard = " ".join(ws[:k])
            row = {"t0": round(t0, 3), "t1": round(self.dx.now, 3), "speaker": "assistant", "text": text,
                   "interrupted": True, "cut_at": round(self.dx.now, 3), "cut_why": "barge_in", "heard_text": heard,
                   "ask": self.stage_id, "kind": kind}
            self.transcript.append(row)
            self.u.agent_said(heard)
            for qid in self.oracle.just_raised:   # the alert in the cut line was not heard: raise it again later
                self.oracle.raised.discard(qid)
            self.oracle.just_raised = []
            self.fire_barge_in(bi, row)
            if self.oracle.alert_unraised() and not self.over_cap():   # the barge answer first, then the alert
                time.sleep(0.4)
                self.speak(self.oracle.reply())
            return
        t_mid = None
        if bc:   # her "mm-hmm" halfway through: it keeps going
            time.sleep(len(ws) / WPS / 2)
            t_mid = self.dx.now
            time.sleep(len(ws) / WPS / 2)
        else:
            time.sleep(len(ws) / WPS)
        self.transcript.append({"t0": round(t0, 3), "t1": round(self.dx.now, 3), "speaker": "assistant", "text": text,
                                "interrupted": False, "ask": self.stage_id, "kind": kind})
        self.u.agent_said(text)
        if bc:
            self.fire_backchannel(bc, t_mid, self.dx.now)

    def agent_turn(self, text: str, kind: str = "line", image: bool = True) -> None:
        if self.over_cap():
            return
        self.turn_no += 1
        if kind in ("side_speech", "background_speech", "backchannel", "pause_a"):
            return              # not a turn for it: she spoke to someone else, a TV, a "mm-hmm", a half-request
        if kind == "screen":    # it watches her screen: it raises the friend's message once it shows
            notify = next((q for q in self.task["cues"] if q["type"] == "notify_useful"), None)
            if not (notify and self.cue_log.get(notify["id"], {}).get("fired")) and not self.oracle.alert_unraised():
                return
        time.sleep(0.8)        # a moment to read the game
        self.oracle.just_raised = []
        self.speak(self.oracle.reply())
