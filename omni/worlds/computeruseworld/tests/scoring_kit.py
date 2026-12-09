# test helpers for the scorer: synthetic call records, synthetic end states, small workbooks
"""Builds what the scorer reads, with no VM, no network and no model:

- ``Rec``: a call record folder (events.jsonl, actions.jsonl, outcome.json, deployment.json) written from a few
 calls: ``user(t, text)``, ``agent(t, text)``, ``call(t, tool, args)``, ``popup(t, id)``, ``point(t, target)``,
 ``snap(t, app, snapshot)`` (a row of the harness's state series, state/snapshots.jsonl);
- ``Rec.state``: the collected end state (``post/collected/``) through the scorer's own ``StateWriter``;
- ``ctx(...)``: a check context on a record and a scenario, for calling one check kind directly.

Times are seconds on the record's clock; a user line's chunks are ticks of 0.2 s with t_mono = tick * 0.2.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from computeruseworld.scoring.calllog import CallLog
from computeruseworld.scoring.context import Ctx
from computeruseworld.scoring.registry import KINDS, Outcome, load_all
from computeruseworld.scoring.state import FinalState, StartState, StateWriter

TICK = 0.2
WORLD = Path(__file__).resolve().parents[1]


class Rec:
    def __init__(self, root: Path, scenario_id: str = "pro_single_1", **deployment: Any):
        self.dir = Path(root)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.events: list[dict] = []
        self.actions: list[dict] = []
        self.outcome = {"end_reason": "user_stop"}
        self.deployment = dict({"scenario_id": scenario_id, "settings": {"audio_visual": True}}, **deployment)
        self.n = 0
        self.snaps: list[dict] = []
        self._writer: Optional[StateWriter] = None

    def _ev(self, kind: str, t: float, payload: dict) -> dict:
        self.n += 1
        e = {"seq": self.n, "tick": max(1, int(round(t / TICK))), "t_mono": float(t), "kind": kind, "payload": payload}
        self.events.append(e)
        return e

    def event(self, kind: str, t: float, **payload: Any) -> "Rec":
        self._ev(kind, t, payload)
        return self

    def user(self, t: float, text: str, cut: bool = False, **tags: Any) -> "Rec":
        """A user line spoken from ``t``, one chunk per word (0.3 s each)."""
        chunks, pos = [], 0
        for i, w in enumerate(text.split(" ")):
            a = text.index(w, pos)
            b = a + len(w) + (1 if a + len(w) < len(text) else 0)
            chunks.append([int(round((t + 0.3 * i) / TICK)), a, b])
            pos = b
        self._ev("user_line", t, dict({"text": text, "spoken_text": text, "chunks": chunks, "cut": cut}, **tags))
        return self

    def agent(self, t: float, text: str, item: Optional[str] = None, dur: float = 0.0) -> "Rec":
        """The agent's words, as output transcript pieces of one generation (``dur`` spreads them)."""
        item = item or "g0-i%d" % self.n
        words = text.split(" ")
        for i, w in enumerate(words):
            tt = t + (dur * i / max(1, len(words) - 1) if dur else 0.0)
            self._ev("output_transcript", tt, {"text": w + (" " if i < len(words) - 1 else ""), "item_id": item})
        return self

    def call(self, t: float, name: str, args: Optional[dict] = None, state: str = "COMPLETED", dur: float = 0.2,
             result: Any = None, actor: str = "AGENT") -> "Rec":
        self.n += 1
        self.actions.append({"action_id": "a%d" % self.n, "actor": actor, "name": name, "args": args or {},
                             "source": "gemini", "state": state, "t_issued": t, "t_started": t,
                             "t_completed": t + dur if state == "COMPLETED" else None, "result": result})
        return self

    def popup(self, t: float, popup_id: str, name: str = "notify_show") -> "Rec":
        self.n += 1
        self.actions.append({"action_id": "p%d" % self.n, "actor": "APPARATUS", "name": name, "args": {},
                             "source": "apparatus:%s" % popup_id, "state": "COMPLETED", "t_issued": t,
                             "t_started": t, "t_completed": t + 0.05})
        return self

    def point(self, t: float, target: str, ok: bool = True) -> "Rec":
        return self.event("user_plan_tool", t, name="point_at", arguments={"target": target}, region=target,
                          result={"status": "ok" if ok else "failed"})

    def snap(self, t: float, app: str, snapshot: dict, reason: str = "periodic", action_id: Optional[str] = None,
             in_flight: bool = False) -> "Rec":
        """A state row read at ``t``: a probe row (``snapshot`` keyed by app) or, with ``action_id``, a post-action
 row (``state_after`` keyed by app), as the harness writes them."""
        self.n += 1
        row = {"seq": self.n, "reason": reason, "t_req": t - 0.1, "t_resp": t, "in_flight": in_flight}
        if action_id:
            row.update(reason="post_action", trigger_action_id=action_id, state_after={app: snapshot})
        else:
            row["snapshot"] = {app: snapshot}
        self.snaps.append(row)
        return self

    def stop(self, t: float) -> "Rec":
        return self.event("user_plan_stop", t, end_request=True, why="user_stop")

    @property
    def state(self) -> StateWriter:
        if self._writer is None:
            self._writer = StateWriter(self.dir / "post" / "collected", vm="test")
        return self._writer

    def write(self) -> Path:
        (self.dir / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.events))
        (self.dir / "actions.jsonl").write_text("".join(json.dumps(a) + "\n" for a in self.actions))
        (self.dir / "outcome.json").write_text(json.dumps(self.outcome))
        (self.dir / "deployment.json").write_text(json.dumps(self.deployment))
        if self.snaps:
            (self.dir / "state").mkdir(exist_ok=True)
            (self.dir / "state" / "snapshots.jsonl").write_text("".join(json.dumps(r) + "\n" for r in self.snaps))
        if self._writer is not None:
            self._writer.save()
        return self.dir

    def log(self) -> CallLog:
        self.write()
        return CallLog.load(self.dir, TICK)


def ctx(rec: Rec, scenario: Optional[dict] = None, stage_results: Optional[dict] = None,
        siblings: Optional[list] = None, world: Optional[Path] = None) -> Ctx:
    """``world``: another world folder (a test's own ``data/scenarios/<id>/`` files), default the real one."""
    rec.write()
    scen = scenario or {"id": "pro_single_1", "start": {"files": []}}
    w = Path(world) if world is not None else WORLD
    c = Ctx(scen, w, StartState(scen, w), FinalState(rec.dir / "post" / "collected"),
            CallLog.load(rec.dir, TICK), {"rubrics": {"yield_s": 1.5}}, dict(stage_results or {}))
    c.siblings = list(siblings or [])
    return c


def run(kind: str, spec: dict, c: Ctx) -> Outcome:
    """One check kind on one context, as the evaluator runs a part (spec and collection errors become None)."""
    from computeruseworld.scoring.evaluate import run_part

    load_all()
    assert kind in KINDS, kind
    return run_part(dict(spec, by="ours", kind=kind), c)


def xlsx(path: Path, rows: list[list], sheet: str = "Sheet1", more: Optional[dict] = None,
         formats: Optional[dict] = None, hidden_cols: tuple = ()) -> Path:
    """A small workbook: ``rows`` on the first sheet, ``more`` {sheet name: rows}, ``formats`` {cell: number
 format}, ``hidden_cols`` (letters)."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    for cell, fmt in (formats or {}).items():
        ws[cell].number_format = fmt
    for c in hidden_cols:
        ws.column_dimensions[c].hidden = True
    for name, rs in (more or {}).items():
        w2 = wb.create_sheet(name)
        for r in rs:
            w2.append(r)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
