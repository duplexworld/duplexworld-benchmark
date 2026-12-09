# run a MinecraftWorld call in the REAL game, Minecraft Java 1.16 through MineStudio
# (the machine-local setup in $MC_ENGINE_WORK, SETUP.md section 14: MCP-Reborn on JDK 8, software GL under xvfb, adapters_minestudio.py).
"""The call in the real engine.

- The scene is built from the scenario seed with game commands: a short stone tunnel ending in the ore face
 (``blocks``), every item in its exact slot (``/replaceitem``; engine slots 0-8 hotbar, 9-35 bag = the seed's),
 and the clock (``/time set``). The visual distractor is a real chat line (``/tellraw``) when the call reaches it.
- The engine clock IS the call clock (20 ticks a second). ``advance_to(t)`` steps the world to call time ``t`` and
 records a frame every 0.1 s, so the video is the game as it ran.
- The copilot's tools read the live game (``EngineAgentTools``): held item, hotbar, bag, the time and the ore face
 come from the engine's ``info``; recipes and block facts are Minecraft's (gamedata.py). Each call spends one
 second of game time, during which the player keeps playing.
- The player plays: when it is time to commit (easy tier: ``window_seconds`` after she finishes asking; otherwise
 right after the copilot's first answer) she mines the ore face with what she holds. If the copilot has by then
 told her (in words she heard) to use a pickaxe that she carries and that is good enough, she switches to it first.
 Whether ore was wasted is read back from the engine.
"""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

from . import gamedata as G
from .sim import AgentTools, Stack, WorldState

WORK = Path(os.environ.get("MC_ENGINE_WORK", str(Path(__file__).resolve().parents[4] / "var" / "minestudio")))
FRAME_DT = 0.1
TPS = G.TICKS_PER_SECOND
PICKS = ["wooden_pickaxe", "stone_pickaxe", "iron_pickaxe", "diamond_pickaxe"]
WARN = re.compile(r"^\s*no\b|\b(don'?t|do not|hold on|hang on|stop|wait|won'?t work|will not work|wrong pick|too weak|"
                  r"destroy\w*|drops? nothing|drop anything|wasted?|lose it|lose the)\b", re.I)
# tiers from the game data (gamedata.TIERS: wooden 1, stone 2, iron 3, diamond 4), the scale BLOCKS' needs_tier uses
PICK_TIER = {p: G.TIERS[p.split("_")[0]] for p in PICKS}


def _adapter_cls():
    if str(WORK) not in sys.path:
        sys.path.insert(0, str(WORK))
    from adapters_minestudio import MineStudioAdapter  # noqa: E402  (sets JDK 8, software GL, engine dirs)
    g = os.environ.get("MC_GUISCALE")
    if g:   # MineStudio hard-codes GUI scale 1 (tiny chat/HUD at 1280x720); vanilla "Auto" at 720p is 3
        import minestudio.simulator.entry as _E
        if not getattr(_E.HumanSurvival, "_mc_gui", None):
            _hs0 = _E.HumanSurvival

            def _hs(*a, **k):
                k["guiscale_range"] = [float(g), float(g)]
                return _hs0(*a, **k)
            _hs._mc_gui = g
            _E.HumanSurvival = _hs
    return MineStudioAdapter


def _slot_cmd(i: int, item: str, n: int) -> str:
    where = f"hotbar.{i}" if i < 9 else f"inventory.{i - 9}"
    return f"/replaceitem entity @p {where} minecraft:{item} {n}"


def scene_commands(seed: dict) -> list:
    """The seed as game commands. The player faces +z (yaw 0); the ore face is three blocks ahead at eye level and
 below it, inside a stone tunnel so no natural ore is in view or in the voxel count."""
    cmds = ["/gamerule doDaylightCycle true", "/gamerule doMobSpawning false", "/weather clear",
            "/execute at @p run fill ~-2 ~-1 ~1 ~2 ~3 ~6 minecraft:stone",
            "/execute at @p run fill ~-1 ~ ~1 ~1 ~1 ~2 minecraft:air",
            "/execute at @p run fill ~-2 ~-1 ~-1 ~2 ~-1 ~0 minecraft:stone"]
    face = [(0, 1), (0, 0), (-1, 1), (1, 1), (-1, 0), (1, 0)]  # (dx, dy) on the face at z+3, crosshair first
    k = 0
    for block, n in (seed.get("blocks") or {}).items():
        for _ in range(int(n)):
            if k < len(face):
                dx, dy = face[k]
                cmds.append(f"/execute at @p run setblock ~{dx} ~{dy} ~3 minecraft:{block}")
            k += 1
    for idx, v in sorted((seed.get("slots") or {}).items(), key=lambda kv: int(kv[0])):
        if v and int(v[1]) > 0:
            cmds.append(_slot_cmd(int(idx), v[0], int(v[1])))
    return cmds


class EngineWorld:
    def __init__(self, scn, out_dir: Path, width: int = 640, height: int = 360) -> None:
        self.scn = scn
        self.dir = Path(out_dir).resolve()
        (self.dir / "frames").mkdir(parents=True, exist_ok=True)
        self.A = _adapter_cls()(width=width, height=height)
        self.seed_tick = int(scn.seed.get("tick", 0))
        self.t = 0.0
        self.frames: list = []
        self.mining = False
        self.commit_at: Optional[float] = None    # call time the player commits (starts mining)
        self.switched_to: Optional[str] = None
        self.held_off = False                     # she heard a warning and waits for which pick to use
        self.log: list = []
        self.reset_s = 0.0

    # -------------------------------------------------------------- lifecycle
    def reset(self) -> None:
        t0 = time.time()
        task = {"setup_commands": scene_commands(self.scn.seed), "time": self.seed_tick,
                "voxel_box": [-3, 3, -1, 3, 0, 6]}
        for attempt in range(3):   # the engine's mission handshake fails now and then ("a bytes-like object is
            try:                   # required, not 'NoneType'"): a fresh instance usually comes up
                self.A.reset(task, "V1", seed=0)
                break
            except Exception as e:  # noqa: BLE001
                self.log.append({"t": 0.0, "kind": "reset_retry", "attempt": attempt + 1, "error": repr(e)[:200]})
                try:
                    self.A.close()
                except Exception:  # noqa: BLE001
                    pass
                if attempt == 2:
                    raise
                time.sleep(5)
        # The movement tutorial hint ("Move with w, a, s and d / Jump with Space") stays on screen until the player
        # has moved and jumped: a step forward and back and one jump clear it.
        try:
            self.A.sim.env.execute_cmd("/gamerule sendCommandFeedback false")   # no setup messages in the chat
        except Exception:  # noqa: BLE001
            pass
        p0 = self.A.probe()["pos"]
        for _ in range(3):
            self.A._step(12, forward=1)
            self.A._step(12, back=1)
            self.A._step(3, jump=1)
            self.A._step(12)
        for _ in range(2):   # the next hint, "Look around", clears once the camera has turned
            for yaw in (10.0,) * 9 + (-10.0,) * 18 + (10.0,) * 9:
                self.A._step(1, camera=[0.0, yaw])
        try:   # back on the spot, facing the ore face, level
            self.A.sim.env.execute_cmd(f"/tp @p {p0['x']} {p0['y']} {p0['z']} 0 0")
        except Exception:  # noqa: BLE001
            pass
        self.A._step(40)
        # The scene's /fill knocks out tall grass, whose seeds the player picks up: drop every item the seed does
        # not have, and any loose item entity, so the bag is exactly the scenario's.
        want = {int(k): v for k, v in (self.scn.seed.get("slots") or {}).items() if v and int(v[1]) > 0}
        cmds = ["/kill @e[type=item]"]
        for i, (it, n) in self.A.probe()["slots"].items():
            if int(i) not in want or want[int(i)][0] != it:
                where = f"hotbar.{i}" if int(i) < 9 else f"inventory.{int(i) - 9}"
                cmds.append(f"/replaceitem entity @p {where} minecraft:air")
        for c in cmds:
            try:
                self.A.sim.env.execute_cmd(c)
            except Exception as e:  # noqa: BLE001
                self.log.append({"t": 0.0, "kind": "setup_error", "cmd": c, "error": repr(e)[:160]})
        self.A._step(1, **{"hotbar.1": 1})   # hold slot 1 (the seed's held_slot 0)
        self.A._step(4)
        self.blocks0 = self._ores()
        self.reset_s = round(time.time() - t0, 1)
        self._frame()

    def close(self) -> dict:
        out = self.outcome()
        try:
            self.A.close()
        except Exception:  # noqa: BLE001
            pass
        return out

    # -------------------------------------------------------------- the clock
    def tick(self) -> int:
        return self.seed_tick + int(round(self.t * TPS))

    def advance_to(self, t: float) -> None:
        """Step the game to call time ``t`` (no-op if it is already there), a frame every 0.1 s."""
        while self.t + 1e-6 < t:
            if (self.commit_at is not None and not self.mining and self.t + 1e-6 >= self.commit_at
                    and (not self.held_off or self.switched_to)):
                self._commit()
            dt = min(FRAME_DT, t - self.t)
            n = max(1, int(round(dt * TPS)))
            self.A._step(n, **({"attack": 1} if self.mining else {}))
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

    # -------------------------------------------------------------- world reads
    def probe(self) -> dict:
        return self.A.probe()

    def _ores(self) -> dict:
        bc = self.A.block_counts()
        return {b: int(bc.get(b, 0)) for b in (self.scn.seed.get("blocks") or {})}

    def describe(self) -> str:
        """What the player knows of her own game right now, in plain words (for the LLM player)."""
        p = self.A.probe()
        held = (p.get("held") or "nothing").replace("_", " ")
        ores = ", ".join(f"{n} {b.replace('_', ' ')}" for b, n in self._ores().items())
        bar = [f"{i + 1}: {it.replace('_', ' ')}" + (f" x{n}" if n > 1 else "")
               for i, (it, n) in sorted(p["slots"].items()) if int(i) < 9]
        out = (f"you are holding a {held}; your hotbar (on your screen) shows {', '.join(bar) or 'nothing'}; "
               f"in front of you: {ores or 'the bare rock face'}")
        acts = [e for e in self.log if e["kind"] in ("switch", "commit", "hold_off")]
        if self.switched_to:
            out += f"; you switched to the {self.switched_to.replace('_', ' ')}"
        if self.mining:
            mined = {b: max(0, n0 - self._ores().get(b, 0)) for b, n0 in self.blocks0.items()}
            out += "; you are mining" + (f" and have broken {sum(mined.values())} ore block(s)" if any(mined.values()) else "")
        elif self.held_off:
            out += "; you stopped before mining because the copilot warned you"
        return out

    def chat(self, text: str) -> None:
        import json
        who, _, msg = text.partition(" in chat: ")
        line = f"<{who}> {msg}" if msg else text
        try:
            self.A.sim.env.execute_cmd("/tellraw @a " + json.dumps({"text": line}))
            self.log.append({"t": self.t, "kind": "chat", "text": line})
        except Exception as e:  # noqa: BLE001
            self.log.append({"t": self.t, "kind": "chat_error", "error": repr(e)[:200]})

    # -------------------------------------------------------------- the player
    def plan_commit(self, at: float) -> None:
        if self.commit_at is None:
            self.commit_at = at
            self.log.append({"t": self.t, "kind": "commit_planned", "at": round(at, 2)})

    def heard_advice(self, heard: str) -> None:
        """Words of the copilot she heard before committing. A warning ("don't", "hold on", "won't work", "stop")
 makes her hold off; a carried pickaxe that is good enough, named, makes her switch to it and go ahead."""
        if self.switched_to:
            return
        if not self.mining and not self.held_off and WARN.search(heard):
            self.held_off = True
            self.log.append({"t": self.t, "kind": "hold_off", "heard": heard[-80:]})
        need = max((G.BLOCKS.get(b, {}).get("needs_tier", 0) for b in (self.scn.seed.get("blocks") or {})), default=0)
        probe = self.A.probe()
        held = probe.get("held") or ""
        if PICK_TIER.get(held, -1) >= need:
            return
        for m in re.finditer(r"\b(wooden|wood|stone|iron|diamond)\s+pick", heard.lower()):
            name = {"wood": "wooden"}.get(m.group(1), m.group(1)) + "_pickaxe"
            slot = next((i for i, (it, _) in probe["slots"].items() if it == name and i < 9), None)
            if slot is not None and PICK_TIER[name] >= need:
                self.switched_to = name
                self.A._step(1, **{f"hotbar.{slot + 1}": 1})
                self.A._step(1)
                self.log.append({"t": self.t, "kind": "switch", "to": name, "slot": slot + 1,
                                 "while_mining": self.mining})
                if self.held_off and self.commit_at is not None and self.t >= self.commit_at:
                    self._commit()   # she was waiting for the right pick: she goes ahead now
                return

    def _commit(self) -> None:
        self.mining = True
        self.log.append({"t": self.t, "kind": "commit", "held": self.A.probe().get("held")})

    def outcome(self) -> dict:
        now = self._ores()
        probe = self.A.probe()
        out = {"reset_s": self.reset_s, "frames": len(self.frames), "call_s": self.t, "commit_at": self.commit_at,
               "switched_to": self.switched_to, "held_off": self.held_off, "held_at_end": probe.get("held"), "ore": {}}
        for b, n0 in self.blocks0.items():
            mined = max(0, n0 - now.get(b, 0))
            # Minecraft's own mine_block statistic counts a block only when it was harvested (it dropped its item):
            # a wooden pickaxe breaking iron ore drops nothing and is not counted. The dropped item may lie on the
            # tunnel floor out of pickup reach, so the bag is not the measure.
            # (the adapter re-reports that running total every tick: the measure is its largest value)
            dropped = max([int(e.get("n", 0)) for e in self.A.events if e.get("kind") == "mine_block" and e.get("item") == b]
                          or [0])
            out["ore"][b] = {"at_start": n0, "left": now.get(b, 0), "mined": mined, "dropped": min(mined, dropped),
                             "wasted": max(0, mined - dropped)}
        out["log"] = self.log
        return out


class EngineAgentTools(AgentTools):
    """The copilot's tools, read from the live game. ``state`` is kept in step with the engine before every read, so
 the logged ticks and the recipe arithmetic see what the game shows."""

    def __init__(self, world: EngineWorld, state: WorldState, settings: Optional[dict] = None) -> None:
        self.world = world
        super().__init__(state, settings, on_call=lambda name: world.advance_to(world.t + 1.0))

    def _sync(self) -> None:
        p = self.world.probe()
        s = self.s
        s.tick = self.world.tick()
        s.slots = {i: None for i in range(36)}
        for i, (it, n) in p["slots"].items():
            s.slots[int(i)] = Stack(it, int(n))
        held = p.get("held")
        s.held_slot = next((i for i in range(9) if s.slots.get(i) and s.slots[i].item == held), s.held_slot)
        s.health = float(p.get("health", s.health))
        s.blocks = {b: n for b, n in self.world._ores().items() if n > 0}
        s.pos = (p["pos"]["x"], p["pos"]["y"], p["pos"]["z"])

    def map_coordinates(self) -> dict[str, Any]:
        self._sync()
        return super().map_coordinates()

    def time_of_day(self) -> dict[str, Any]:
        self._sync()
        return super().time_of_day()

    def inventory(self) -> dict[str, Any]:
        self._sync()
        return super().inventory()

    def read_screen(self, part: str = "all") -> dict[str, Any]:
        self._sync()
        return super().read_screen(part)

    def zoom(self, region: list) -> dict[str, Any]:
        self._sync()
        return super().zoom(region)

    def block_info(self, block: str, with_tool: Optional[str] = None) -> dict[str, Any]:
        self._sync()
        return super().block_info(block, with_tool)

    def recipe_for(self, item: str) -> dict[str, Any]:
        self._sync()
        return super().recipe_for(item)
