# the world's fixed lines in California (the base and roundabout tasks): the driver's line said word for word, fired by code at a time or a place
"""Fixed lines: the driver's line said by the world itself, word for word, at a moment code decides (the call's start,
a set world time, or the car reaching a place). The driver model never rewords one and never has to notice the moment.
Copied in idea from NYC World's ``src/call/lines.py`` (commit b7963f6), with California's own triggers: NYC's asks by
place came from its walk route; here a line names its place itself.

A scenario's ``drive.lines`` is a list of lines, each ``{id, say}`` and one trigger:

- ``at_s: s``: fires at that world time from the drive's start (``0``: the opening, the driver's first words);
- ``near: {x, z, r}``: fires the first time the car is within ``r`` metres of the point (plan metres), and, with
 ``link`` (the car's link id, ``"L209199"``), only while the car is on that link: a position trigger (the roundabout's
 "This one?" as the car comes up to each exit, on the ring link that ends at it).

``WorldLines`` keeps the lines fired and waiting and the ones said. One line a turn is said (``take``); a line still
waiting when the call ends was never delivered, which makes the call VOID (our side failed to deliver its cue), never
a fail. On the text path the record's words are the line (the offline audio speaks them with the free local voice); on
the voice path the driver's own voice speaks the exact text."""
from __future__ import annotations

import math
from typing import Any, Optional

WORLD = "world"   # (a record line's driver.fixed: who chose the words)


class WorldLines:
    """The fixed lines of a call: queued with an id when code fires them, said one a turn, each logged."""

    def __init__(self) -> None:
        self.waiting: list = []    # [{id, say, kind, fired_t, ...}]
        self.said: list = []       # [{id, say, kind, fired_t, said_t, turn}]

    def fire(self, line_id: str, say: str, kind: str, t: float, **extra: Any) -> bool:
        if any(x["id"] == line_id for x in self.waiting + self.said):
            return False   # (each line once)
        self.waiting.append({"id": line_id, "say": str(say), "kind": kind, "fired_t": round(float(t), 2), **extra})
        return True

    def take(self, t: float, turn: int) -> Optional[dict]:
        """The line to say this turn (the oldest waiting), now logged as said; None when none waits."""
        if not self.waiting:
            return None
        x = self.waiting.pop(0)
        x.update(said_t=round(float(t), 2), turn=int(turn))
        self.said.append(x)
        return x

    def undelivered(self) -> list:
        return [x["id"] for x in self.waiting]

    def record(self) -> dict:
        return {"said": list(self.said), "undelivered": self.undelivered(), "waiting": list(self.waiting)}


class LineTriggers:
    """The task's lines (``drive.lines``) and when each fires: ``check(t, car)`` fires every line due now into
 ``lines`` and returns their ids."""

    def __init__(self, specs: Optional[list], lines: WorldLines) -> None:
        self.specs = [dict(s) for s in specs or []]
        for s in self.specs:
            if not s.get("id") or not s.get("say") or not (("at_s" in s) ^ ("near" in s)):
                raise ValueError(f"drive.lines: each line has an id, its words (say) and one of at_s or near: {s}")
        self.lines = lines
        self.fired: dict = {}   # id: {t, x, z, link, d}

    @property
    def pending(self) -> bool:
        return len(self.fired) < len(self.specs)

    def check(self, t: float, car: Optional[dict], t0: float = 0.0) -> list:
        car = car or {}
        out = []
        for s in self.specs:
            if s["id"] in self.fired:
                continue
            hit, d = False, None
            if "at_s" in s:
                hit = t - t0 >= float(s["at_s"]) - 1e-9
            else:
                n = s["near"]
                if car.get("x") is not None and (not s.get("link") or str(car.get("link")) == str(s["link"])):
                    d = math.dist((float(car["x"]), float(car["z"])), (float(n["x"]), float(n["z"])))
                    hit = d <= float(n.get("r", 25.0))
            if hit:
                info = {"t": round(float(t), 2), "x": car.get("x"), "z": car.get("z"), "link": car.get("link"),
                        **({"d": round(d, 1)} if d is not None else {})}
                self.fired[s["id"]] = info
                extra = {k: s[k] for k in ("exit",) if k in s}
                self.lines.fire(s["id"], s["say"], "near" if "near" in s else "at", t, fired_at=info, **extra)
                out.append(s["id"])
        return out


def say_for_person(d: dict, line: dict) -> dict:
    """The driver's decision with its words replaced by the world's fixed line (his command, if any, is kept: he still
 heard the assistant and may act on it). Never said over the assistant: it is his turn's line."""
    return {**d, "said": line["say"], "over": False, "fixed": line["id"]}


def tell_driver(driver: Any, d: dict, line: dict) -> None:
    """A model driver's own history made to hold the words the world said for him (his chat's last line, Luna's
 ``messages``, and his first lines, ``_mine``), so his next turn follows on from what he was heard to say."""
    msgs = getattr(driver, "messages", None)
    if isinstance(msgs, list) and msgs and msgs[-1].get("role") == "assistant":
        msgs[-1]["content"] = line["say"]
    mine = getattr(driver, "_mine", None)
    if isinstance(mine, list) and mine and d.get("said") and mine[-1] == d.get("said"):
        mine[-1] = line["say"]
    elif isinstance(mine, list) and len(mine) < 2 and line.get("kind") == "at":
        mine.append(line["say"])
