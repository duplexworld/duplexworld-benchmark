# HomeWorld offline replay renderer: re-renders a finished call at 24 fps from its poses and world events (CPU)
"""Re-render a HomeWorld call as a smooth video.

Inputs, in the call's record folder (``experiments/scenarios/<scenario>/<settings label>/<call>/record``):
 - ``poses.jsonl``: per tick ``t`` (call time), ``t_path`` (walk time), x, y (camera), z, yaw, horizon
 - ``walk.json``: the ``HumanWalk`` (``kind: human_walk``); the replay evaluates ``pose_at(t_path(t))`` at every
 video frame, so the motion is the walk itself, not the 5 Hz ticks. Without it the ticks are interpolated.
 - ``world_events.jsonl``: ``t``, ``device_id``, ``field`` (on, open, place), ``old``, ``new``, ``source``; every
 change is applied before the first frame at or after its time
 - ``setup.json``: devices (``object_id``, ``place_on``), ``vfov_deg``, the frame size; ``events.jsonl``: the scene
Output, beside the record (the record is never edited): ``<call>/replay/replay.mp4`` (libx264 crf 18, yuv420p,
faststart, no audio), ``replay_frames.json`` (frame index to call time, walk time and pose; the assistant's frames from
``sent.jsonl`` mapped to replay frames; timings) and the sidecars' logs.

The timeline is split into contiguous chunks rendered by parallel sidecars (one Xvfb display each, allocated under a
flock), each with ``threads // workers`` llvmpipe threads; each chunk starts from the world state at its first frame.

 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s scripts/render_replay.py \\
 experiments/scenarios/<scenario>/<label>/<call>/record --fps 24 --workers 3 --threads 24

CPU only (AI2-THOR through the sidecar), no billed calls. ``scripts/page_media.py`` mixes the audio and builds the page.

HomeWorld records (``events.jsonl`` has ``cues_start``): every 24 fps frame carries the layers
the assistant's frame at that time carried, drawn by the live call's own code, never a second copy of it:
 - the fault overlay (plugs, cords, power strips): the call's ``Overlay`` (``overlay.stages.build_overlay``) replayed
 over the record (the assistant's overlay tool calls from ``tool_calls.jsonl``, the user's fixes from
 ``world_events.jsonl``), sent to the sidecar with ``set_overlay`` whenever its items change; THOR's lamps follow the
 overlay's ``lit`` (a user's plug_in lights a latched lamp with no ``lit`` row). The cords are the ones of that call:
 the round 4 cord fit (``fit_pointed_cords``) only when the record logged ``cord_fitted``, the pointed plug only
 when ``cues_start.targets`` says the cue pointed at a plug.
 - the glasses (``TaskCues.layers`` and ``glasses.draw``): the vignette on every frame, the card between its
 ``task_cues.json`` ``t`` and ``t_end``, the pointer (``cues_start.pointer``) between the ``pointing`` row's ``t0`` and ``t1``.
 - pointer ``robot_hand``: the hand is a THOR object, so the sidecar is ``pointer/sidecar.py``
 started with ``robot_hand``, and each frame's ``pose`` carries ``pointer.hand.hand_state`` of that moment (the
 record's pointing rows, ``pointer.live.targets_of``), as ``live.hand_for_frame`` does in the call; the glasses
 then draw only the vignette and the cards. Every other pointer renders exactly as before.
The walk keeps the pilot's 0.3 degree hand-held sway (``--handheld 0``: the assistant's camera exactly); every layer
is placed from the swayed pose, so the pointer and the cords stay on their objects. A call made with ``head_wobble``
(walk.json ``head_wobble``) gets no hand-held sway: its pose is ``head_wobble.replay_pose`` (the walk plus
the live call's own wobble at that call time), so the replay's frames match the assistant's. Older records render exactly as
before. Every AI2-THOR instance holds one render slot (``var/locks/hw_render_{1,2,3}.lock``)
and the frames pause while ``var/locks/hw_live_call_running`` exists (a live call is on).
"""
from __future__ import annotations

import argparse
import bisect
import copy
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from tau2.worlds import activate, load_world

activate(load_world(Path(__file__).resolve().parents[1]))

sys.path.insert(0, str(Path(__file__).resolve().parent))  # page_media sits beside this file
from page_media import replay_dir  # noqa: E402
from homeworld.sim.geometry import CAMERA_DY, angle_diff  # noqa: E402
from homeworld.sim.world_paths import machine_path  # noqa: E402
from homeworld.user.camera import HumanWalk  # noqa: E402
OPS = {("on", True): "ToggleObjectOn", ("on", False): "ToggleObjectOff", ("open", True): "OpenObject", ("open", False): "CloseObject"}
LOCKS = Path("var/locks")
RENDER_SLOTS = tuple(LOCKS / f"hw_render_{k}.lock" for k in (1, 2, 3))  # at most 3 AI2-THOR instances on this VM
# the 75-task run: HW_RENDER_SLOTS=N (default 3) allows N render instances, for a render queue pinned
# to its own cores (taskset) while live calls run on the others
RENDER_SLOTS = tuple(LOCKS / f"hw_render_{k}.lock" for k in range(1, 1 + max(1, int(os.environ.get("HW_RENDER_SLOTS") or 3))))
PILOT_FLAG = LOCKS / "hw_live_call_running"  # a live call is on: the frames wait


def read_jsonl(p: Path) -> list:
    if not p.exists():
        return []
    out = []
    for ln in p.read_text().splitlines():
        ln = ln.strip()
        if ln:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    return out


def read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- the pose at any call time
class PoseSource:
    """Episode time -> pose. With a HumanWalk and ``t_path`` in the poses, the walk itself; else the ticks
 interpolated (positions linear, yaw on the shortest arc)."""

    def __init__(self, poses: list, walk: Optional[HumanWalk], agent_y: Optional[float], wobble: Optional[dict] = None,
                 plug: Optional[list] = None) -> None:
        self.wobble = wobble  # the call's head wobble (walk.json head_wobble), None for older records
        self.plug = list(plug or [])  # a bedroom call's plug motions: her trip to the plug and back
        self.rows = sorted((r for r in poses if "t" in r), key=lambda r: r["t"])
        if not self.rows:
            raise SystemExit("poses.jsonl is empty")
        self.ts = [float(r["t"]) for r in self.rows]
        self.walk = walk if (walk is not None and all("t_path" in r for r in self.rows)) else None
        if agent_y is None:
            y = float(self.rows[0].get("y", 0.9 + CAMERA_DY))
            agent_y = y - CAMERA_DY if y > 1.2 else y  # the runtime logs the camera y
        self.agent_y = agent_y
        self.check = self._check() if self.walk is not None else None
        if self.check and not self.check["match"]:  # walk.json from an older walk model: trust the logged ticks
            self.walk = None
        self.mode = "walk.pose_at(t_path)" if self.walk else "ticks interpolated"
        if self.walk is not None and self.wobble:
            self.mode = "walk.pose_at(t_path) + head_wobble(t)"

    def _check(self) -> dict:
        """Does the rebuilt walk reproduce the logged poses? (max position and yaw error over the ticks)"""
        dm, da = 0.0, 0.0
        from homeworld.pointer.plug_motion import active as _plug_active

        for r in self.rows:
            if self.plug and _plug_active(self.plug, float(r["t"])) is not None:
                continue  # her trip to the plug: a call made before the trip existed logged her seat there (checked by the tests)
            if self.wobble or self.plug:  # the live pose: the walk, her trip to the plug, the wobble at the tick's call time
                q = self._walk_pose(float(r["t_path"]), float(r["t"]))
                dm = max(dm, math.hypot(q["x"] - r["x"], q["z"] - r["z"]))
                da = max(da, abs(angle_diff(q["yaw"], float(r["yaw"]) - float(r.get("glance_deg") or 0.0))))
                continue
            p = self.walk.pose_at(float(r["t_path"]))
            dm = max(dm, math.hypot(p.x - r["x"], p.z - r["z"]))
            da = max(da, abs(angle_diff(p.yaw, r["yaw"])))
        return {"max_pos_err_m": round(dm, 4), "max_yaw_err_deg": round(da, 3), "match": dm <= 0.02 and da <= 1.0}

    def t_path(self, t: float) -> Optional[float]:
        if "t_path" not in self.rows[0]:
            return None
        j = bisect.bisect_right(self.ts, t)
        if j <= 0:
            return float(self.rows[0]["t_path"])
        if j >= len(self.rows):
            return float(self.rows[-1]["t_path"])
        a, b = self.rows[j - 1], self.rows[j]
        u = (t - a["t"]) / max(1e-9, b["t"] - a["t"])
        return float(a["t_path"]) + (float(b["t_path"]) - float(a["t_path"])) * u

    def _walk_pose(self, tp: float, t: float) -> dict:
        """The walk at path time ``tp``, her trip to the plug while a plug motion runs (pointer.plug_motion.camera_at,
 with the camera's own ``y``), then the head wobble: the functions live_plug.PlugWalk and head_wobble.WobbleWalk
 apply in the call, in the same order."""
        p = self.walk.pose_at(tp)
        q = {"x": p.x, "z": p.z, "yaw": p.yaw, "horizon": p.horizon, "label": p.label, "y": self.agent_y + CAMERA_DY}
        if self.plug:
            from homeworld.pointer import plug_motion as PM

            m = PM.active(self.plug, t)
            if m is not None:
                q = PM.camera_at(t - float(m["t_start"]), q)
        if self.wobble:
            from homeworld.user.head_wobble import apply

            q = apply(q, t, self.wobble)
        return q

    def at(self, t: float) -> dict:
        if self.walk is not None:
            tp = self.t_path(t)
            if self.wobble or self.plug:  # the same functions the live call used: live and replay match
                return dict(self._walk_pose(tp, t), t_path=tp)
            p = self.walk.pose_at(tp)
            return {"x": p.x, "z": p.z, "yaw": p.yaw, "horizon": p.horizon, "label": p.label, "t_path": tp}
        j = bisect.bisect_right(self.ts, t)
        if j <= 0 or j >= len(self.rows):
            r = self.rows[0 if j <= 0 else -1]
            return {"x": r["x"], "z": r["z"], "yaw": r["yaw"], "horizon": r["horizon"], "label": r.get("label"), "t_path": r.get("t_path")}
        a, b = self.rows[j - 1], self.rows[j]
        u = (t - a["t"]) / max(1e-9, b["t"] - a["t"])
        return {"x": a["x"] + (b["x"] - a["x"]) * u, "z": a["z"] + (b["z"] - a["z"]) * u,
                "yaw": (a["yaw"] + angle_diff(a["yaw"], b["yaw"]) * u) % 360, "horizon": a["horizon"] + (b["horizon"] - a["horizon"]) * u,
                "label": (a if u < 0.5 else b).get("label"), "t_path": self.t_path(t)}


# ---------------------------------------------------------------- run inputs
def load_run(run: Path, args: argparse.Namespace) -> dict:
    setup = read_json(run / "setup.json")
    events = read_jsonl(run / "events.jsonl")
    start = next((e for e in events if e.get("kind") == "start" or e.get("event") == "start" or (e.get("msg") or {}).get("kind") == "start"), {})
    cfg = start.get("config") or (start.get("msg") or {}).get("config") or {}
    walk_d = read_json(run / "walk.json")
    walk = HumanWalk.from_dict(walk_d) if walk_d.get("kind") == HumanWalk.kind else None
    scene = args.scene or cfg.get("scene") or setup.get("scene") or (walk_d.get("scene") if walk_d.get("scene", "").startswith(("Arch", "Floor")) else None)
    if not scene:
        scene = "ArchitecTHOR-Test-03"
    st = next((x for x in (setup.get("settings"), setup.get("setup_settings"), setup.get("setup")) if isinstance(x, dict)), {})
    fov = float(args.fov or setup.get("vfov_deg") or 60.0)
    width = int(args.width or st.get("width") or 1280)
    height = int(args.height or st.get("height") or 720)
    devices = setup.get("devices") or []
    wev = read_jsonl(run / "world_events.jsonl")
    poses = read_jsonl(run / "poses.jsonl")
    from homeworld.pointer.plug_motion import LAMP_OBJECT, motions_from_record
    from homeworld.user.head_wobble import params_of

    plug = motions_from_record(wev, events, [d["id"] for d in devices if d.get("object_id") == LAMP_OBJECT])
    src = PoseSource(poses, walk, walk.agent_y if walk else None, wobble=params_of(walk_d), plug=plug)
    return {"scene": scene, "fov": fov, "width": width, "height": height, "devices": devices, "world_events": wev,
            "src": src, "walk": walk, "sent": read_jsonl(run / "sent.jsonl"), "events": events, "setup": setup}


def placements(devices: list, wev: list) -> list:
    """[(original object id or type, receptacle, offset)] from place events, else from the devices' place_on."""
    out = []
    for e in wev:
        if e.get("field") == "place" and isinstance(e.get("new"), dict):
            n = e["new"]
            if n.get("method") == "kept" or not n.get("on"):  # a thing left where it was, or a move without a receptacle
                continue
            out.append((n.get("old_objectId") or n.get("from"), n.get("on"), n.get("offset") or [0.0, 0.0], e.get("device_id")))
    if out:
        return out
    for d in devices:
        on = d.get("place_on")
        if on:
            src = d.get("place_from") or d.get("object_type")
            out.append((src, on, d.get("place_offset") or [0.0, 0.0], d["id"]))
    return out


def state_changes(devices: list, wev: list) -> list:
    """[(t, device_id, field, value)] sorted; 'initial' rows at t 0 first."""
    ch = []
    for e in wev:
        f = e.get("field")
        if f in ("on", "open") and isinstance(e.get("new"), bool):
            ch.append((float(e.get("t") or 0.0), e.get("device_id") or e.get("object_id"), f, bool(e["new"])))  # scene objects (her fridge) by objectId
    if not any(c[0] == 0.0 for c in ch):  # no initial rows: the devices' initial states
        for d in devices:
            for k, v in (d.get("initial") or {}).items():
                ch.append((0.0, d["id"], k, bool(v)))
    return sorted(ch, key=lambda c: c[0])


# ---------------------------------------------------------------- HomeWorld: the overlay and the glasses
def cues_start(events: list) -> Optional[dict]:
    """The record's ``cues_start`` row (a call), else None."""
    return next((e for e in events if e.get("kind") == "cues_start"), None)


class _EpAt:
    """What ``TaskCues.layers`` reads of the live episode (``now``, ``pose``, ``cam``, ``objects``, ``dev``, ``settings``,
 ``vfov``, ``fault``), set to one replay frame."""

    def __init__(self, devices: dict, objects: list, width: int, height: int, vfov: float, agent_y: float) -> None:
        from types import SimpleNamespace

        self.devices, self.objects, self.vfov, self.agent_y = devices, objects, vfov, agent_y
        self.settings = SimpleNamespace(width=width, height=height)
        self.t, self.pose, self.fault = 0.0, None, None

    def at(self, t: float, pose: dict, fault: Any) -> "_EpAt":
        from types import SimpleNamespace

        self.t, self.fault = t, fault
        self.pose = SimpleNamespace(x=pose["x"], z=pose["z"], yaw=pose["yaw"], horizon=pose["horizon"], walking=False)
        return self

    def now(self) -> float:
        return self.t

    def dev(self, did: str) -> Optional[dict]:
        return self.devices.get(did)

    def cam(self) -> dict:
        return {"x": self.pose.x, "y": self.agent_y + CAMERA_DY, "z": self.pose.z}


class CueReplay:
    """A call's fault overlay and glasses layers over call time, rebuilt from its record with the live code
 (``overlay.stages``, ``overlay.model.Overlay``, ``runtime.task_cues.TaskCues``, ``sim.glasses``). ``cfg``: the stage
 scenario (default: ``config/scenarios`` by the record's ``scenario``)."""

    def __init__(self, run: Path, setup: dict, events: list, cfg: Optional[dict] = None) -> None:
        import yaml

        from homeworld.overlay import stages as S

        self.run = run
        self.start = cues_start(events) or {}
        if cfg is None:
            p = S.scenario_path(str(setup.get("scenario") or ""))
            cfg = S._on(S.normalise_task(yaml.safe_load(p.read_text(encoding="utf-8"))))
            self.cfg_path = str(p)
        else:
            self.cfg_path = None
        self.cfg, self.card = cfg, S.load_card(cfg["home"])
        self.pointer = str(self.start.get("pointer") or "finger_flat")  # rows before the pointer setting: the pilot's flat hand
        self.visibility = str(self.start.get("pointer_visibility") or "cue_only")
        self.targets = dict(self.start.get("targets") or {})  # cue id -> device or plug (absent before plugs could be pointed at)
        self.fitted = [e for e in events if e.get("kind") == "cord_fitted"]
        self.task_cues = read_json(run / "task_cues.json")
        self.tool_calls = read_jsonl(run / "tool_calls.jsonl")
        self.wev = read_jsonl(run / "world_events.jsonl")
        self.quality = int(((setup.get("settings") or {}).get("jpeg_quality")) or 95)
        self.notes: list = []
        cues = {c["id"]: c for c in S.cues_of(cfg)}
        self.cards = []  # as TaskCues._fire_card made them
        for r in self.task_cues.get("cues") or []:
            if r.get("via") != "glasses":
                continue
            c = cues.get(r["id"]) or {}
            app, title, body = c.get("app"), c.get("title"), c.get("body")
            if r.get("text") and f"{app}: {title}: {body}" != r["text"]:  # the scenario changed since the call: the record's words
                app, title, body = (str(r["text"]).split(": ", 2) + ["", ""])[:3]
                self.notes.append(f"card {r['id']}: text from the record (the scenario file differs)")
            self.cards.append({"cue": r["id"], "app": app, "title": title, "body": body, "t": float(r["t"]),
                               "until": float(r.get("t_end") or float(r["t"]) + float(c.get("show_s") or 10.0))})
        self.pointing = [dict(p) for p in self.task_cues.get("pointing") or []]
        # robot_hand: the hand the call used for each pointing row (robot_hand.jsonl, row_t0 -> side), so a replay made
        # after the side rule changed still raises the same hand; a row whose logged side varied is left to hand_state
        sides: dict = {}
        for r in read_jsonl(run / "robot_hand.jsonl"):
            if r.get("row_t0") is not None and r.get("side"):
                sides.setdefault(round(float(r["row_t0"]), 3), set()).add(r["side"])
        self.hand_sides = {k: next(iter(v)) for k, v in sides.items() if len(v) == 1}
        for e in events:  # a pointing still up when the record was cut short (no task_cues.json): from its point_off rows only
            if e.get("kind") == "point_off" and not any(abs(float(p["t0"]) - float(e["t0"])) < 1e-3 for p in self.pointing):
                self.pointing.append({k: v for k, v in e.items() if k not in ("kind",)})

    def overlay(self, devices: dict, objects: Optional[list] = None) -> Any:
        """The call's overlay at its start: things bound to the devices as placed; a pointed plug only when the record
 says the cue pointed at a plug; the round 4 cord fit only when the record logged it (and THOR's rows are given)."""
        from homeworld.overlay import stages as S

        ov = S.build_overlay(self.cfg, self.card)
        for t in ov.things.values():
            d = devices.get(t.id)
            if d is not None and d.get("object_id"):
                t.object_id = d["object_id"]
        for c in S.cues_of(self.cfg):
            if c.get("type") != "user_points":
                continue
            t = ov.things.get(c["points_at"])
            if t is not None and t.cue and t.cue.get("derived") and self.targets.get(c["id"]) != "plug":
                t.cue = None  # this call's code pointed at the device: no pointed plug was drawn
        if self.fitted and objects is not None:
            got = S.fit_pointed_cords(self.cfg, ov, objects, self.card)
            want = sorted(set(sum((list(e.get("devices") or []) for e in self.fitted), [])))
            if sorted(got) != want:
                self.notes.append(f"cord fit: replay fitted {sorted(got)}, the call {want}")
        return ov

    def timeline(self, devices: dict, objects: Optional[list] = None) -> tuple:
        """([(t, overlay)] after each change, [(t, device_id, field, value)] THOR toggles, checks). The assistant's
 overlay calls take effect at their ``lit`` row (else their reply), the user's fixes at their row."""
        from homeworld.overlay.model import OVERLAY_TOOLS, USER_FIXES

        ov = self.overlay(devices, objects)
        lit_t = {e.get("call_id"): float(e["t"]) for e in self.wev if e.get("field") == "lit" and e.get("call_id")}
        lit_v = {e.get("call_id"): e.get("new") for e in self.wev if e.get("field") == "lit" and e.get("call_id")}
        rows = []
        for k, r in enumerate(self.tool_calls):
            a = r.get("args") or {}
            if r.get("name") in OVERLAY_TOOLS or (r.get("name") in ("set_power", "set_open") and ov.owns(a.get("device_id"))):
                rows.append((lit_t.get(r.get("call_id"), float(r.get("t_reply") or r["t"])), k, "tool", r))
        # a bedroom call's plug_in of the bedside lamp is the robot hand's plug motion
        # (src/pointer/plug_motion.py): the plug is seated, and the lamp gets power, at the call's ``plug_seated`` row,
        # or SEAT_S after the fix for calls made before the motion existed (the record's fix time anchors it)
        from homeworld.pointer import plug_motion as PM
        from homeworld.sim.bedroom_world import uses_bedroom

        lamps = [d for d, v in devices.items() if (v or {}).get("object_id") == PM.LAMP_OBJECT] if uses_bedroom(self.cfg) else []
        self.plug_motions = PM.motions_from_record(self.wev, read_jsonl(self.run / "events.jsonl"), lamps)
        for k, e in enumerate(self.wev):
            if e.get("source") == "user" and e.get("field") in USER_FIXES and e.get("new") is True and ov.owns(e.get("device_id")):
                t_fix = float(e["t"])
                m = next((x for x in self.plug_motions if e.get("field") == "plug_in" and x["device_id"] == e.get("device_id")
                          and x["t_start"] <= t_fix + 1e-6 and t_fix < x["t_seat"] + 1e-6), None)
                if m is not None:
                    t_fix = m["t_seat"]  # the plug is seated (and the lamp powered) at the end of the motion
                rows.append((t_fix, len(self.tool_calls) + k, "fix", e))
        rows.sort(key=lambda x: (x[0], x[1]))

        def want(o: Any) -> dict:
            out = {}
            for t in o.things.values():
                if "power" in t.controls:
                    out[(t.id, "on")] = t.lit
                if "open" in t.controls:
                    out[(t.id, "open")] = t.open
            return out

        prev = want(ov)
        changes = [(0.0, did, f, v) for (did, f), v in prev.items()]
        snaps = [(0.0, copy.deepcopy(ov))]
        checks = {"overlay_calls": 0, "user_fixes": 0, "receipt_mismatch": [], "lit_mismatch": []}
        for t, _, kind, r in rows:
            if kind == "tool":
                checks["overlay_calls"] += 1
                rec, _fx = ov.apply(r["name"], r.get("args") or {})
                if isinstance(r.get("result"), dict) and r["result"] != rec:
                    checks["receipt_mismatch"].append({"t": r["t"], "call_id": r.get("call_id"), "replay": rec, "call": r["result"]})
                did = str((r.get("args") or {}).get("device_id"))
                if r.get("call_id") in lit_v and did in ov.things and ov.things[did].lit != lit_v[r["call_id"]]:
                    checks["lit_mismatch"].append({"t": t, "device_id": did, "replay": ov.things[did].lit, "call": lit_v[r["call_id"]]})
            else:
                checks["user_fixes"] += 1
                ov.user_fix(r["field"], r["device_id"])
            cur = want(ov)
            changes += [(t, did, f, v) for (did, f), v in cur.items() if prev.get((did, f)) != v]
            prev = cur
            snaps.append((t, copy.deepcopy(ov)))
        return snaps, changes, checks

    def cues(self) -> Any:
        """The live call's TaskCues with the record's cards; ``point`` is set per frame."""
        from homeworld.runtime.task_cues import TaskCues

        v = TaskCues(self.cfg, pointer=self.pointer, pointer_visibility=self.visibility)
        v.cards = [dict(c) for c in self.cards]
        return v

    def side_at(self, t: float) -> Optional[str]:
        """robot_hand: the hand the call logged for the pointing row up at ``t`` (raised, held or lowered), else None
 (``hand_state`` picks it by its side rule)."""
        from homeworld.pointer.hand import active_row

        act = active_row(t, self.pointing)
        return None if act is None else self.hand_sides.get(round(float(act[0]["t0"]), 3))

    def point_at(self, t: float) -> Optional[dict]:
        """The pointing row up at call time ``t`` (TaskCues.point between _point_on and _point_off)."""
        for p in self.pointing:
            t1 = p.get("t1")
            if float(p["t0"]) <= t and (t1 is None or t < float(t1)):
                return {k: p[k] for k in ("cue", "device", "right", "t0", "target") if k in p}
        return None


def decorate(img: Any, cr: Any, cues: Any, ep: "_EpAt", t: float, pose: dict, fault: Any) -> tuple:
    """(the glasses frame, what was drawn) at call time ``t``: ``TaskCues.layers`` then ``glasses.draw``, as
 ``TaskCues.decorate`` draws the frame the assistant gets."""
    from homeworld.sim.glasses import draw

    cues.ep = ep.at(t, pose, fault)
    cues.point = cr.point_at(t)
    cards, point = cues.layers(None)
    out = draw(img, cards, point, pointer=cues.pointer)
    return out, {"cards": [c["cue"] for c in cards],
                 "point": None if point is None else [round(float(v), 1) for v in point["target"]]}


def take_slot(wait_s: float = 7200.0) -> Any:
    """One of the render slots (an open, flocked file; closing it frees the slot); None when the locks folder is absent."""
    import fcntl

    if not LOCKS.is_dir():
        return None
    t0 = time.time()
    while True:
        for p in RENDER_SLOTS:
            f = open(p, "a")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except OSError:
                f.close()
        if time.time() - t0 > wait_s:
            raise RuntimeError("no render slot free in 2 h")
        time.sleep(5)


def wait_pilot() -> float:
    """Seconds waited while a live call is on (``PILOT_FLAG``)."""
    t0 = time.perf_counter()
    while PILOT_FLAG.exists():
        time.sleep(5)
    return time.perf_counter() - t0


# ---------------------------------------------------------------- one worker: a sidecar and a chunk of frames
def worker(wid: int, frames: list, ctx: dict, args: argparse.Namespace, out_dir: Path, log: dict) -> None:
    from homeworld.sim.sidecar import ThorSidecarClient

    t0 = time.perf_counter()
    rec: dict = {"worker": wid, "frames": len(frames), "errors": 0}
    slot = take_slot() if args.slots else None  # one AI2-THOR instance per render slot
    rec["paused_s"] = round(wait_pilot(), 1)
    cr = ctx.get("task_cues")
    from homeworld.sim.bedroom_world import BedroomWorld, uses_bedroom

    bedroom = cr is not None and uses_bedroom(cr.cfg)  # hero: the assets bedroom, as the call ran it
    robot = not bedroom and cr is not None and cr.pointer == "robot_hand"  # pointer: the hand is a THOR object
    if bedroom:
        world = BedroomWorld(stderr_path=out_dir.parent / f"replay_sidecar_{wid}.stderr.log", cfg=cr.cfg)  # pilot9: extras, standing
    elif robot:
        from homeworld.pointer.hand import hand_state
        from homeworld.pointer.live import SIDECAR_HAND, targets_of

        world = ThorSidecarClient(main=SIDECAR_HAND, stderr_path=out_dir.parent / f"replay_sidecar_{wid}.stderr.log")
    else:
        world = ThorSidecarClient(stderr_path=out_dir.parent / f"replay_sidecar_{wid}.stderr.log")
    try:
        rep = world.call("start", timeout_s=300, scene=ctx["scene"], fieldOfView=ctx["fov"],
                         width=ctx["width"] * args.ss, height=ctx["height"] * args.ss, lp_threads=args.threads_per,
                         **({"depth": True} if cr is not None and cr.cfg.get("occlude_cues") else {}),
                         **({"robot_hand": True} if robot else {}))
        if not rep.get("ok"):
            raise RuntimeError(f"start: {rep.get('error')}")
        if robot and not all(v is True for v in ((rep.get("robot_hand") or {}).get("created") or {"x": False}).values()):
            raise RuntimeError(f"robot hand meshes did not load: {rep.get('robot_hand')}")
        rep = world.call("reset", scene=ctx["scene"], seed=None, **({"timeout_s": 420.0} if bedroom else {}))  # the bedroom loads its assets
        objects = rep["objects"]
        dev = {d["id"]: d for d in ctx["devices"]}
        ids_now = {o["objectId"] for o in objects}
        for src, on, off, did in ctx["placements"]:
            oid = src if src in ids_now else next((o["objectId"] for o in sorted(objects, key=lambda o: o["objectId"])
                                                  if o["objectType"] == src or o["objectType"] == (dev.get(did) or {}).get("object_type")), None)
            if oid is None:
                continue
            pr = world.call("place", objectId=oid, on=on, offset=off)
            if pr.get("ok") and did in dev:
                dev[did] = dict(dev[did], object_id=pr["objectId"])
        if wid == 0:  # the devices' boxes after placement, for the overlay boxes in replay_frames.json
            objs = {o["objectId"]: o for o in world.call("objects")["objects"]}
            rec["device_boxes_src"] = {did: {"center": objs[d["object_id"]].get("center"), "size": objs[d["object_id"]].get("size")}
                                       for did, d in dev.items() if d.get("object_id") in objs}
        changes = ctx["changes"]
        if cr is not None:  # the call's overlay over time, bound to THOR as placed here (the cord fit reads THOR's rows)
            objects = world.call("objects")["objects"]
            snaps, changes, _ = cr.timeline(dev, objects)
            changes = sorted(changes + ctx["changes_other"], key=lambda c: c[0])
            snap_t = [s_[0] for s_ in snaps]
            cues = cr.cues()
            ep_at = _EpAt(dev, objects, ctx["width"], ctx["height"], ctx["fov"], ctx["agent_y"])
            items_now: Optional[str] = None
            rec["drawn"] = []
            if robot:
                rec["hand"] = []  # [frame, side, reach phase, fingertip px] while the hand is up
        k = 0
        first_t = frames[0][1]
        state: dict = {}
        while k < len(changes) and changes[k][0] <= first_t:  # the state at the chunk's first frame
            state[(changes[k][1], changes[k][2])] = changes[k][3]
            k += 1
        def oid_of(did: str) -> Optional[str]:  # a device id, or a scene object's own id (device_id null rows)
            if did in dev:
                return dev[did].get("object_id")
            return did if did in ids_now else None

        for (did, f), v in state.items():
            if oid_of(did):
                world.call("act", op=OPS[(f, v)], objectId=oid_of(did), args={})
        t_render = time.perf_counter()
        for i, t, pose in frames:
            if args.slots and PILOT_FLAG.exists():
                rec["paused_s"] = round(rec["paused_s"] + wait_pilot(), 1)
            while k < len(changes) and changes[k][0] <= t:
                _, did, f, v = changes[k]
                if oid_of(did):
                    world.call("act", op=OPS[(f, v)], objectId=oid_of(did), args={})
                k += 1
            if cr is not None:  # the overlay items of this moment (set_overlay, as the call sent them after each change)
                fault = snaps[max(0, bisect.bisect_right(snap_t, t) - 1)][1]
                its = fault.items()
                key = json.dumps(its, sort_keys=True)
                if key != items_now:
                    world.call("set_overlay", items=its)
                    items_now = key
            path = out_dir / f"{i:06d}.jpg"
            hand_kw = {}
            if bedroom:  # the plug motion of this moment (None outside it), as live_plug.source gives the call
                from homeworld.pointer import plug_motion as PM

                pm = PM.active(getattr(cr, "plug_motions", []), t)
                st_pm = None if pm is None else PM.state_at(t, float(pm["t_start"]), {"x": pose["x"], "y": pose.get("y", ctx["agent_y"] + CAMERA_DY),
                                                                                 "z": pose["z"], "yaw": pose["yaw"], "horizon": pose["horizon"]})
                hand_kw["plug_motion"] = st_pm
                if st_pm is not None:
                    rec.setdefault("plug_motion", []).append([i, round(t, 3), st_pm["phase"], st_pm["cord"], st_pm["tail"]])
            if robot:  # the hand of this moment, as live.hand_for_frame poses it before each picture of the call
                cues.ep = ep_at.at(t, pose, fault)
                h = hand_state(pose, t, cr.pointing, targets_of(cues, cr.pointing), width=ctx["width"], height=ctx["height"],
                               vfov=ctx["fov"], agent_y=ctx["agent_y"], side=cr.side_at(t))
                hand_kw["hand"] = h
                if not h.get("hidden"):
                    rec["hand"].append([i, h.get("side"), round(float(h.get("s") or 0.0), 4), h.get("tip_px")])
            r = world.call("pose", x=pose["x"], y=(pose["y"] - CAMERA_DY) if pose.get("y") is not None else ctx["agent_y"], z=pose["z"],
                           yaw=pose["yaw"], horizon=pose["horizon"], force=True, path=str(path), quality=args.jpeg_q, **hand_kw)
            if hand_kw.get("plug_motion") is not None and rec.get("plug_motion"):
                rec["plug_motion"][-1].append((r.get("plug_motion") or {}).get("s"))  # seconds spent posing the props
            if robot and not (r.get("hand") or {}).get("ok"):
                rec["hand_errors"] = rec.get("hand_errors", 0) + 1
            if not r.get("ok"):
                rec["errors"] += 1
            if args.ss > 1:
                from PIL import Image

                im = Image.open(path)
                im.resize((ctx["width"], ctx["height"]), Image.LANCZOS).save(path, format="JPEG", quality=args.jpeg_q)
            if cr is not None:  # the glasses frame, as TaskCues.decorate makes the assistant's (decoded, drawn, saved again)
                from PIL import Image

                img, drawn = decorate(Image.open(path).convert("RGB"), cr, cues, ep_at, t, pose, fault)
                img.save(path, format="JPEG", quality=cr.quality)
                if drawn["cards"] or drawn["point"]:
                    rec["drawn"].append([i, drawn["cards"], drawn["point"]])
        rec["render_s"] = round(time.perf_counter() - t_render, 2)
        rec["fps"] = round(len(frames) / max(1e-6, rec["render_s"]), 2)
    except Exception as e:  # recorded; the main thread fails the run
        rec["error"] = f"{type(e).__name__}: {e}"
    finally:
        world.stop()
        if slot is not None:
            slot.close()
        rec["wall_s"] = round(time.perf_counter() - t0, 2)
        log[wid] = rec


GRADES = {  # optional looks for the demo video only (the assistant's frames are never graded)
    "warm": "eq=contrast=1.08:brightness=0.01:saturation=1.15:gamma=0.97,colorbalance=rm=0.03:bm=-0.03:rh=0.02:bh=-0.02,unsharp=5:5:0.35",
}


def box_uv(pose: dict, b: dict, ctx: dict) -> Optional[list]:
    """The device's box projected into the frame at this pose: [u0, v0, u1, v1] clipped to 0..1, None when not in view
 (lets the demo draw marks beside a target instead of over it; review item 16)."""
    from homeworld.sim.geometry import project

    cam = {"x": pose["x"], "y": ctx["agent_y"] + CAMERA_DY, "z": pose["z"]}
    c, sz = b["center"], b["size"]
    pts = []
    for sx in (-0.5, 0.5):
        for sy in (-0.5, 0.5):
            for sz_ in (-0.5, 0.5):
                q = {"x": c["x"] + sx * sz["x"], "y": c["y"] + sy * sz["y"], "z": c["z"] + sz_ * sz["z"]}
                uvd = project(cam, pose["yaw"], pose["horizon"], q, ctx["width"], ctx["height"], ctx["fov"])
                if uvd is not None:
                    pts.append(uvd)
    if len(pts) < 8:
        return None
    u0, u1 = min(p[0] for p in pts), max(p[0] for p in pts)
    v0, v1 = min(p[1] for p in pts), max(p[1] for p in pts)
    if u1 < 0 or u0 > 1 or v1 < 0 or v0 > 1:
        return None
    return [round(max(0.0, u0), 4), round(max(0.0, v0), 4), round(min(1.0, u1), 4), round(min(1.0, v1), 4)]


def encode(frames_dir: Path, fps: int, out: Path, ff: str, grade: Optional[str]) -> None:
    grade = GRADES.get(grade, grade) if grade else None
    cmd = [ff, "-y", "-v", "error", "-framerate", str(fps), "-i", str(frames_dir / "%06d.jpg")]
    if grade:
        cmd += ["-vf", grade]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-r", str(fps), str(out)]
    subprocess.run(cmd, check=True)


def make_synthetic(run: Path, task_id: str = "h1", stations: Optional[list] = None, holds: Optional[dict] = None,
                   changes: Optional[list] = None, scene: Optional[str] = None, fov: float = 60.0,
                   variant: Optional[str] = None) -> dict:
    """Write a synthetic run (``walk.json``, ``poses.jsonl`` at 0.2 s ticks with holds, ``world_events.jsonl``,
 ``setup.json``, ``events.jsonl``) from the task's stations, as the runtime would: the scene is loaded once by a
 sidecar to place the devices and build the walk. ``holds``: {station: seconds held at the end of its dwell};
 ``changes``: [(station, seconds after arriving (negative: before, mid-walk), device id, field, value)]."""
    import yaml

    from homeworld.user.camera import build_walk
    from homeworld.sim.sidecar import ThorSidecarClient

    from homeworld.user.plot import apply_variant, task_path

    raw = yaml.safe_load(task_path(task_id).read_text()) or {}
    task = apply_variant(raw, variant)[1]  # the variant (which lamp she faces), as the call's loader applies it
    scene = scene or task.get("scene") or "ArchitecTHOR-Test-03"
    run.mkdir(parents=True, exist_ok=True)
    world = ThorSidecarClient(stderr_path=run / "sidecar.stderr.log")
    try:
        world.call("start", timeout_s=240, scene=scene, fieldOfView=fov, lp_threads=8)
        rep = world.call("reset", scene=scene, seed=None)
        objects, reach = rep["objects"], rep["reachable"]
        ids = {o["objectId"] for o in objects}
        devices = []
        wev = []
        openable = bool((task.get("openable") or {}).get("enabled"))
        for d in task["devices"]:
            if d.get("needs_openable") and not openable:
                continue
            d = dict(d)
            if d.get("object_id") not in ids:
                c = sorted(o["objectId"] for o in objects if o["objectType"] == d.get("object_type"))
                d["object_id"] = c[int(d.get("ordinal") or 0)] if c else None
            devices.append(d)
        for d in devices:
            if d.get("place_on") and d.get("object_id"):
                on = "DiningTable" if d["place_on"] == "CoffeeTable" else d["place_on"]  # Test-03 has no CoffeeTable
                pr = world.call("place", objectId=d["object_id"], on=on, offset=[0.0, 0.0])
                if pr.get("ok"):
                    wev.append({"t": 0.0, "device_id": d["id"], "field": "place", "old": None,
                                "new": {"old_objectId": d["object_id"], "objectId": pr["objectId"], "on": pr["on"], "offset": [0.0, 0.0]},
                                "source": "placement"})
                    d["object_id"] = pr["objectId"]
                    objects = pr["objects"]
    finally:
        world.stop()
    sts = [s for s in task["stations"] if (stations is None or s["id"] in stations)]
    walk = build_walk(objects, reach, devices, sts, vfov=fov, scene=scene)
    (run / "walk.json").write_text(json.dumps(walk.as_dict()))
    holds = holds or {}
    # call time -> path time: the path clock stops at the end of a station's dwell for its hold
    stops = sorted((walk.station_window(s)[1] - 0.05, h) for s, h in holds.items())
    rows, t, tp, k = [], 0.0, 0.0, 0
    held_left = None
    end = walk.duration
    while tp < end - 1e-6 or held_left:
        p = walk.pose_at(tp)
        rows.append({"t": round(t, 3), "t_path": round(tp, 4), "x": round(p.x, 4), "y": round(walk.agent_y + CAMERA_DY, 4), "z": round(p.z, 4),
                     "yaw": round(p.yaw, 3), "horizon": round(p.horizon, 3), "label": p.label, "walking": p.walking, "held": bool(held_left)})
        t += 0.2
        if held_left:
            held_left -= 0.2
            if held_left <= 1e-6:
                held_left = None
            continue
        nxt = tp + 0.2
        if k < len(stops) and nxt >= stops[k][0]:
            nxt = stops[k][0]
            held_left = stops[k][1]
            k += 1
        tp = min(end, nxt)
    p = walk.pose_at(end)
    rows.append({"t": round(t, 3), "t_path": round(end, 4), "x": round(p.x, 4), "y": round(walk.agent_y + CAMERA_DY, 4), "z": round(p.z, 4),
                 "yaw": round(p.yaw, 3), "horizon": round(p.horizon, 3), "label": p.label, "walking": p.walking, "held": False})
    (run / "poses.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    for d in devices:
        for f, v in (d.get("initial") or {}).items():
            wev.append({"t": 0.0, "device_id": d["id"], "field": f, "old": None, "new": bool(v), "source": "initial"})
    arrive = {}
    for r in rows:
        if not r["walking"] and r["label"] not in arrive:
            arrive[r["label"]] = r["t"]
    state = {(d["id"], f): bool(v) for d in devices for f, v in (d.get("initial") or {}).items()}
    for st, dt, did, f, v in changes or []:
        if st in arrive:
            wev.append({"t": round(arrive[st] + dt, 3), "device_id": did, "field": f, "old": state.get((did, f)), "new": bool(v), "source": "assistant"})
            state[(did, f)] = bool(v)
    wev.sort(key=lambda e: e["t"])
    (run / "world_events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in wev))
    (run / "setup.json").write_text(json.dumps({"settings": {"width": 1280, "height": 720}, "devices": devices, "vfov_deg": fov, "synthetic": True}))
    (run / "events.jsonl").write_text(json.dumps({"t": 0.0, "kind": "start", "config": {"scene": scene, "vfov_deg": fov}}) + "\n")
    return {"run": str(run), "episode_s": rows[-1]["t"], "walk_s": walk.duration, "arrive": arrive, "changes": [e for e in wev if e["source"] != "initial"]}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Re-render a HomeWorld call as <call>/replay/replay.mp4 (CPU, offline)")
    ap.add_argument("run", help="the call's record folder (poses.jsonl, walk.json, world_events.jsonl, setup.json)")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--threads", type=int, default=24, help="llvmpipe threads in total, split over the workers")
    ap.add_argument("--scene", default=None)
    ap.add_argument("--fov", type=float, default=None)
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--height", type=int, default=None)
    ap.add_argument("--ss", type=int, default=1, help="supersampling factor (2: render 2560x1440, Lanczos down)")
    ap.add_argument("--t0", type=float, default=None)
    ap.add_argument("--t1", type=float, default=None)
    ap.add_argument("--jpeg-q", type=int, default=95)
    ap.add_argument("--handheld", type=float, default=0.3,
                    help="degrees of slow hand-held sway added in call time (0: exactly the assistant's camera)")
    ap.add_argument("--grade", default=None, help="optional look at encode: 'warm' or an ffmpeg -vf filter (off by default)")
    ap.add_argument("--out", default=None, help="video path (default <call>/replay/replay.mp4, beside the record)")
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--ffmpeg", default=None)
    ap.add_argument("--make-synthetic", action="store_true", help="first write a synthetic run into <run> (demo walk, h1 stations)")
    ap.add_argument("--stations", default="doorway,lamps,tv", help="with --make-synthetic: the stations walked")
    ap.add_argument("--cue-layers", choices=["auto", "off"], default="auto",
                    help="auto: a record (events.jsonl cues_start) gets the call's overlay and glasses layers; off: the plain walk")
    ap.add_argument("--scenario-file", default=None, help="cr: the scenario yaml (default: config/scenarios by the record's scenario)")
    ap.add_argument("--no-slots", dest="slots", action="store_false",
                    help="do not take a render slot (locks/hw_render_{1,2,3}.lock) per sidecar nor wait for a live call")
    args = ap.parse_args(argv)
    run = Path(args.run).resolve()
    if args.make_synthetic:
        info = make_synthetic(run, stations=args.stations.split(","), holds={"lamps": 1.5, "tv": 1.5},
                              changes=[("lamps", 1.2, "lamp_1", "on", True), ("tv", -1.0, "tv_1", "on", True)], fov=args.fov or 60.0)
        print(json.dumps(info))
    ctx = load_run(run, args)
    src: PoseSource = ctx["src"]
    ctx["agent_y"] = src.agent_y
    ctx["placements"] = placements(ctx["devices"], ctx["world_events"])
    ctx["changes"] = state_changes(ctx["devices"], ctx["world_events"])
    ctx["task_cues"] = None
    cue_meta: Optional[dict] = None
    if args.cr == "auto" and cues_start(ctx["events"]) is not None:  # the layers (CueReplay)
        cfg = None
        if args.scenario_file:
            import yaml

            from homeworld.overlay import stages as S

            cfg = S._on(S.normalise_task(yaml.safe_load(Path(args.scenario_file).read_text(encoding="utf-8"))))
        cr = CueReplay(run, ctx["setup"], ctx["events"], cfg)
        devs = {d["id"]: d for d in ctx["devices"]}
        _snaps, cue_changes, checks = cr.timeline(devs)
        things = set(cr.overlay(devs).things)
        ctx["changes_other"] = [c for c in ctx["changes"] if c[1] not in things]  # devices without an overlay thing: their rows
        ctx["changes"] = sorted(cue_changes + ctx["changes_other"], key=lambda c: c[0])
        ctx["task_cues"] = cr
        cue_meta = {"pointer": cr.pointer, "pointer_visibility": cr.visibility, "targets": cr.targets, "scenario_file": cr.cfg_path,
                   "cord_fit": bool(cr.fitted), "cards": cr.cards, "pointing": cr.pointing, "checks": checks}
    if args.slots:
        os.nice(max(0, 10 - os.nice(0)))  # renders run at nice 10 (the sidecars inherit it)
    t0 = args.t0 if args.t0 is not None else max(0.0, src.ts[0])
    t1 = args.t1 if args.t1 is not None else src.ts[-1]
    n = int(math.floor((t1 - t0) * args.fps)) + 1
    frames = []
    for i in range(n):
        t = t0 + i / args.fps
        pose = src.at(t)
        if args.handheld > 0 and not src.wobble:  # a held phone is never still: slow sway in call time, so holds look hand-held
            # (a call made with head_wobble already has its wobble in src.at, the live call's own; no second sway)
            a = args.handheld
            pose["yaw"] = (pose["yaw"] + a * (0.6 * math.sin(2 * math.pi * 0.13 * t + 0.3) + 0.4 * math.sin(2 * math.pi * 0.31 * t + 1.7))) % 360
            pose["horizon"] += 0.7 * a * (0.6 * math.sin(2 * math.pi * 0.17 * t + 2.1) + 0.4 * math.sin(2 * math.pi * 0.41 * t + 0.9))
        frames.append((i, t, pose))
    rdir = replay_dir(run)
    out_dir = rdir / "frames"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    W = max(1, min(args.workers, n))
    args.threads_per = max(2, args.threads // W)
    chunks = [frames[k * n // W:(k + 1) * n // W] for k in range(W)]
    log: dict = {}
    t_all = time.perf_counter()
    ths = []
    for k, ch in enumerate(chunks):
        th = threading.Thread(target=worker, args=(k, ch, ctx, args, out_dir, log), daemon=True)
        th.start()
        ths.append(th)
        time.sleep(0.5)  # stagger the Unity launches
    for th in ths:
        th.join()
    render_wall = time.perf_counter() - t_all
    errs = [r for r in log.values() if r.get("error")]
    if errs:
        raise SystemExit(f"replay failed: {errs}")
    static_ff = machine_path("ffmpeg_dir") / "ffmpeg"
    ff = args.ffmpeg or (str(static_ff) if static_ff.exists() else shutil.which("ffmpeg"))
    mp4 = Path(args.out) if args.out else rdir / "replay.mp4"
    t_enc = time.perf_counter()
    encode(out_dir, args.fps, mp4, ff, args.grade)
    enc_s = time.perf_counter() - t_enc
    episode_s = (n - 1) / args.fps
    sent = []
    for r in ctx["sent"]:
        if r.get("kind") in ("frame", "frame_in_context", "tool_reply_image", "tool_reply") and r.get("path") and "t" in r:
            sent.append({"t": r["t"], "kind": r["kind"], "path": r["path"], "replay_frame": max(0, min(n - 1, int(round((r["t"] - t0) * args.fps))))})
    boxes_src = (log.get(0) or {}).pop("device_boxes_src", {}) if log.get(0) else {}
    device_boxes = {did: [box_uv(f[2], b, ctx) for f in frames] for did, b in boxes_src.items() if b.get("center") and b.get("size")}
    if cue_meta is not None:  # per frame with a card or the pointer: [frame, card cue ids, pointer target px]
        cue_meta["drawn"] = sorted(sum(((log[k].pop("drawn", None) or []) for k in log), []), key=lambda r: r[0])
        cue_meta["notes"] = sorted(set(ctx["task_cues"].notes))
        if ctx["task_cues"].pointer == "robot_hand":  # per frame with the robot hand up: [frame, side, reach phase, fingertip px]
            cue_meta["robot_hand"] = sorted(sum(((log[k].pop("hand", None) or []) for k in log), []), key=lambda r: r[0])
    meta = {"video": mp4.name, "fps": args.fps, "n_frames": n, "t0": round(t0, 4), "t1": round(t1, 4), "scene": ctx["scene"], "fov": ctx["fov"],
            "width": ctx["width"], "height": ctx["height"], "supersampling": args.ss, "pose_source": src.mode, "walk_check": src.check,
            "handheld_deg": 0.0 if src.wobble else args.handheld, **({"head_wobble": src.wobble} if src.wobble else {}),
            "frame_time": "t = t0 + i / fps (episode seconds)",
            "times": [round(f[1], 4) for f in frames],
            "poses": [[round(f[2]["x"], 4), round(f[2]["z"], 4), round(f[2]["yaw"], 3), round(f[2]["horizon"], 3),
                       None if f[2].get("t_path") is None else round(f[2]["t_path"], 4)] for f in frames],
            "pose_fields": ["x", "z", "yaw", "horizon", "t_path"],
            "labels": [[f[0], f[2].get("label")] for k, f in enumerate(frames) if k == 0 or frames[k - 1][2].get("label") != f[2].get("label")],
            "world_changes": [{"t": c[0], "device_id": c[1], "field": c[2], "new": c[3],
                               "replay_frame": max(0, min(n - 1, int(math.ceil((c[0] - t0) * args.fps - 1e-9))))} for c in ctx["changes"]],
            "placements": [{"from": p[0], "on": p[1], "offset": p[2], "device_id": p[3]} for p in ctx["placements"]],
            "assistant_frames": sent,
            **({"task_cues": cue_meta} if cue_meta is not None else {}),
            "device_boxes": device_boxes,  # per device, per frame: [u0, v0, u1, v1] of its projected box in 0..1, clipped; null when out of view

            "timing": {"workers": W, "threads_per_worker": args.threads_per, "render_wall_s": round(render_wall, 2), "encode_s": round(enc_s, 2),
                       "episode_s": round(episode_s, 2), "render_s_per_episode_s": round((render_wall + enc_s) / max(1e-6, episode_s), 3),
                       "per_worker": [log[k] for k in sorted(log)]}}
    (mp4.parent / "replay_frames.json").write_text(json.dumps(meta))
    if not args.keep_frames:
        shutil.rmtree(out_dir, ignore_errors=True)
    print(json.dumps({"video": str(mp4), "frames": n, "episode_s": round(episode_s, 2), **meta["timing"], "pose_source": src.mode,
                      "walk_check": src.check}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
