# HomeWorld's call loop: concurrent walk, video, open mic, tools, read-out, in every setting and in voice mode
"""One HomeWorld call.

Five tasks share one asyncio loop and none of them blocks it: every world call goes through ``AsyncWorld`` (a worker
thread, one request at a time), synthesis and file reads through ``asyncio.to_thread``.

- walk: every ``tick_s`` the walk clock advances (held at a station while the user's request there is open), the
 world camera is posed and ``poses.jsonl`` gets a row; a tick slower than 1 s is flagged.
- video (setting ``video``): one frame every ``1 / video_fps`` s for the whole call, also while the assistant talks or
 runs tools; without it (screen text only, voice mode) the same frames are rendered for the user's own view only.
- reader: Live events in arrival order: tool calls (run as their own task), transcripts, audio (playback cursor),
 turnComplete (closes a generation), usage (spend and the budget cap), closes (1006 or 1011: cut short).
- user: when her turn is due (assistant idle, see ``assistant_idle``), ask her for a line; push the current frame
 (``frame_in_context``) and the read-out (``screen_text``) as one ``clientContent`` with ``turnComplete: false`` just
 before her audio (never while a tool call is pending), then speak it on the open microphone.
- watchdog: stall (no server message for ``stall_watchdog_s`` while a reply is owed), budget, call length, the end.

In voice mode (``audio_visual: false``) no picture and no read-out reaches the assistant, and it has no zoom.

Turn rule (the "moved on before the answer" class, REVIEW_SAMPLES item 4): a reply is owed after the user speaks and
after each tool response; only a generation that started after that moment and was not interrupted settles it, so
a turnComplete that follows ``interrupted`` never counts as the answer. She may speak again only when no reply is
owed, no tool call is open, the audio has finished playing and the assistant has been quiet for ``user_gap_s``
(``post_tool_idle_s`` after a request that used tools; Tau Voice's 1.0 s for both) and her own last line ended
``user_self_gap_s`` ago (Tau Voice's 5.0 s), or when an owed reply is ``reply_overdue_s`` late (she may
check in; the stall watchdog ends the call at 45 s).
"""
from __future__ import annotations

import asyncio
import inspect
import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from homeworld.overlay.model import OVERLAY_TOOLS
from tau2.user import silence as _silence  # silence policy
from tau2.opening import OFF as OPENING_OFF, GreetingTracker, KICKOFF_LATEST_S, UserOpeningGate, kickoff_message
from tau2.worlds.tool_caps import END, REFUSE, ToolCapCounter, limits_for_world, refusal_text
from homeworld.user.camera import PathClock, near_reachable
from homeworld.sim.geometry import CAMERA_DY, aim
from homeworld.sim.readout import CENTRE_RADIUS, build_readout, project_fov, view_rows
from homeworld.runtime.settings import draw_s  # pacing
from homeworld.sim.sidecar import AsyncWorld
from homeworld.runtime.transports import (
    OtherEvent,
    SessionClosed,
    TextChunk,
    ToolCallBatch,
    TurnComplete,
    Usage,
    image_tokens,
    live_usage_usd,
)

CUT_SHORT_CODES = (1006, 1011)
FRESH_FRAME_S = 0.8  # pacing: a video frame this new is the user's context frame (a render waits for the world)


from tau2.user.listening import _FILLER_ONLY  # a bare filler line is silence (user_say)


@dataclass
class EpisodeConfig:
    name: str = "home"
    seed: str = "h1"
    scene: str = "FloorPlan311"
    room: str = "living room"
    tick_s: float = 0.2
    vfov_deg: float = 60.0
    reply_overdue_s: float = 12.0
    end_grace_s: float = 8.0
    slow_tick_s: float = 1.0
    user_poll_s: float = 0.2  # how often the user is asked while her turn is due (None is cheap: no model call)


class EpisodeRecord:
    """A call's record folder (``experiments/scenarios/<id>/<settings label>/<call>/record``): the files of
plus events and tool calls. Rows are written by
 a worker thread, so the event loop never waits on the disk."""

    FILES = ("events", "poses", "world_events", "sent", "transcript", "tool_calls", "usage", "gaze")

    def __init__(self, root: Path) -> None:
        import queue
        import threading

        self.root = Path(root)
        for d in ("frames", "user_frames", "audio"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        self._fh = {k: (self.root / f"{k}.jsonl").open("w") for k in self.FILES}
        self._q: Any = queue.SimpleQueue()
        self._th = threading.Thread(target=self._drain, daemon=True)
        self._th.start()
        self.closed = False

    def _drain(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                break
            kind, line = item
            self._fh[kind].write(line)
            self._fh[kind].flush()

    def write(self, kind: str, row: dict) -> None:
        if kind not in self._fh:
            raise KeyError(kind)
        if not self.closed:
            self._q.put((kind, json.dumps(row, default=str) + "\n"))

    def dump(self, name: str, obj: Any) -> None:
        (self.root / name).write_text(json.dumps(obj, indent=1, default=str))

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._q.put(None)
        self._th.join(timeout=10)
        for f in self._fh.values():
            f.close()


class MicWire:
    """What the microphone writes to: forwards audio to the Live wire and keeps each send's clock stamp."""

    def __init__(self, wire: Any, clock: Any) -> None:
        self.wire, self.clock = wire, clock
        self.sent_t: list = []

    async def send_audio(self, pcm: bytes) -> float:
        self.sent_t.append(self.clock.now())
        return await self.wire.send_audio(pcm)


class HomeEpisode:
    def __init__(self, *, world: Any, session: Any, user_sim: Any, voice: Any, mic_wire: MicWire, clock: Any, settings: Any,
                 cfg: EpisodeConfig, rec: EpisodeRecord, devices: list, walk_factory: Callable, spend: Any = None, mode: str = "fake",
                 initial_state: Optional[dict] = None, task: Optional[dict] = None, setup_msg: Optional[dict] = None,
                 prompt_meta: Optional[dict] = None, substitute: Optional[dict] = None, fault: Any = None,
                 opening: Any = None) -> None:
        self.world, self.aw = world, AsyncWorld(world)
        # the agent opens the call (tau2.opening; run.build_call passes the world's setting, on
        # by default): one kickoff after the first frame, the greeting logged, the user silent until it ends
        self.opening = opening if opening is not None else OPENING_OFF
        self.greeting = GreetingTracker(expected=self.opening.text, source="scripted" if self.opening.scripted else "agent")
        self.open_gate = UserOpeningGate(self.opening)
        self.kickoffs: list = []
        self._kickoff_started = False
        self.fault = fault  # HomeWorld: a homeworld.overlay.model.Overlay (the fault overlay), None for h1 and h21
        self.task_cues: Any = None  # a task's cues and glasses layers (src/runtime/task_cues.py TaskCues); None for every older task
        self.duplex: Any = None  # duplex: src/runtime/duplex_user.py DuplexUser (run.py attaches it); None: half duplex
        self.session, self.user_sim, self.voice, self.mic_wire = session, user_sim, voice, mic_wire
        self.clock, self.settings, self.cfg, self.rec = clock, settings, cfg, rec
        self.devices = [dict(d) for d in devices]
        self.walk_factory, self.spend, self.mode = walk_factory, spend, mode
        self.initial_state = initial_state or {}
        self.task = task or {}
        self.setup_msg, self.prompt_meta = setup_msg, prompt_meta or {}
        self.station_faces: dict = {}  # station id -> the device the user faces there (offline harness only)
        self.substitute = substitute or {}  # offline fixture scenes: a missing object type may bind to a similar one
        self.stop_event = asyncio.Event()
        self.ended_by: Optional[str] = None
        self.close_info: Optional[dict] = None
        self.objects: list = []
        self.reach: list = []
        self.walk: Any = None
        self.pclock: Optional[PathClock] = None
        self.pose: Any = None
        self.vfov = cfg.vfov_deg
        # assistant state
        self.pending_calls: dict = {}
        self.calls_open_t = 0.0
        self.gen_open = False
        self.gen_start_t: Optional[float] = None
        self.gen_interrupted = False
        self.gen_text: list = []
        self.gen_tools: list = []
        self.gen_complete = False  # generationComplete seen (the audio may still be playing)
        self.drafted_gen_t0: Optional[float] = None
        self.reply_owed: Optional[tuple] = None  # (t, reason)
        self.last_activity_t = 0.0
        self.had_tools_since_user = False
        # no tool call cap. Per request (from the end of her line to the end of her next, keyed by
        # user_turns) the calls, the identical repeats (same tool, same arguments) and the longest run of identical
        # consecutive calls are counted: a call repeated while it is not working is the agent's failure mode
        self.turn_calls: dict = {}
        self.assistant_last = ""
        self.assistant_last_t: Optional[float] = None
        self.n_assistant_lines = 0
        # the user's state
        self.user_speaking = False
        self.user_busy = False  # her next line is being written (an LLM call in a worker thread)
        self.user_failures = 0
        self.user_turns = 0
        self.readouts_this_turn = 0
        self.asks: dict = {}
        self.current_ask: Optional[str] = None
        self.closing_t: Optional[float] = None
        self.transcript: list = []
        # counters and records
        self.n_frames = 0
        self.n_user_frames = 0
        self.n_ctx = 0
        self.n_tool_img = 0
        self.slow_ticks: list = []
        self.slow_world_waits: list = []  # pose sends that waited over 1 s for the world (a render in flight)
        self.pose_sender: Optional[asyncio.Task] = None
        self.pose_ok = True
        self.frame_gaps: list = []
        self.usage_rows: list = []
        self.gemini_usd = 0.0
        self.turn_usd = 0.0
        self.tool_rows: list = []
        self.readout_skipped = 0
        self.heard: list = []
        self.last_rows: list = []  # devices in the user's frame at her last turn decision
        self.latest_frame_path: Optional[str] = None  # the newest camera frame (what the user sees on her phone)
        # the last spoken generation and the newest tool reply, to find a spoken repeat
        self.last_spoken_gen: Optional[dict] = None
        self.last_tool_reply_t: Optional[float] = None
        self.last_user_t1: float = -1.0
        self.repeats: list = []
        self.n_silent_replies = 0
        self.n_tool_ctx_img = 0
        # H9, H1 remainder, H15: turn-end fallbacks, early drafts, head glances, the archive of sent video frames
        self.turn_end_fallbacks: list = []
        self._fallback_closed_t0: Optional[float] = None
        self.user_redrafts = 0
        self._redraft_count: dict = {}
        self._early_key: Optional[tuple] = None
        self.glance: Optional[dict] = None
        self.glances: list = []
        self._next_glance_t: Optional[float] = None
        self._glance_rng: Any = None
        self.frame_archive: list = []  # (t_sent, n, path, pose row) of every video frame sent, newest last
        self.call_frame: dict = {}  # tool call id -> the archive entry newest at the call's arrival

    # ------------------------------------------------------------------ small helpers
    def now(self) -> float:
        return float(self.clock.now())

    @property
    def tool_caps(self) -> ToolCapCounter:
        """The call's tool-call caps, made on first use (one counter per call)."""
        tc = self.__dict__.get("_tool_caps")
        if tc is None:
            tc = self.__dict__["_tool_caps"] = ToolCapCounter(limits_for_world(Path(__file__).resolve().parents[2]))
        return tc

    def ev(self, _kind: str, **kw: Any) -> None:
        if "kind" in kw:  # a field named kind must not shadow the event kind
            kw["kind_"] = kw.pop("kind")
        self.rec.write("events", {"t": round(self.now(), 3), "kind": _kind, **kw})

    def sent(self, _kind: str, summary: str, path: Optional[str] = None, **kw: Any) -> None:
        self.rec.write("sent", {"t": round(self.now(), 3), "kind": _kind, "summary": summary, "path": path, **kw})

    def stop(self, reason: str) -> None:
        if self.ended_by is None:
            self.ended_by = reason
            self.ev("stop", reason=reason)
        self.stop_event.set()

    def dev(self, did: str) -> Optional[dict]:
        return next((d for d in self.devices if d["id"] == did), None)

    def cam(self) -> dict:
        p = self.pose
        return {"x": p.x, "y": self.walk.agent_y + CAMERA_DY, "z": p.z}

    def _rel(self, p: Path) -> str:
        return str(Path(p).relative_to(self.rec.root))

    # ------------------------------------------------------------------ world
    def _bind_devices(self, objects: list) -> None:
        ids = {o["objectId"] for o in objects}
        used = {d["object_id"] for d in self.devices if d.get("object_id") in ids}
        for d in self.devices:
            if d.get("object_id") in ids:
                continue
            k = int(d.get("ordinal") or 0)
            same = sorted(o["objectId"] for o in objects if o["objectType"] == d.get("object_type"))
            pick = same[k] if k < len(same) and same[k] not in used else None
            if pick is None and self.substitute:
                for alt in (d.get("object_type"),) + tuple(self.substitute.get(d.get("object_type"), ())):
                    free = sorted(o["objectId"] for o in objects if o["objectType"] == alt and o["objectId"] not in used)
                    if free:
                        pick = free[0]
                        self.ev("device_substituted", device=d["id"], wanted=d.get("object_type"), got=pick)
                        break
            if pick is None:
                raise RuntimeError(f"device {d['id']}: no {d.get('object_type')} number {k} in the scene")
            d["object_id"] = pick
            used.add(pick)
        self.ev("devices_bound", devices=[{k: d.get(k) for k in ("id", "name", "type", "object_id", "controls")} for d in self.devices])

    def _obj(self, did: str) -> dict:
        d = self.dev(did)
        return next((o for o in self.objects if o["objectId"] == d["object_id"]), {})

    def dev_state(self, d: dict, objs: Optional[list] = None) -> dict:
        if self.fault is not None and self.fault.owns(d["id"]):  # the overlay thing's switch and `working` or `not working`
            return self.fault.state_reply(d["id"])
        o = next((o for o in (objs or self.objects) if o["objectId"] == d["object_id"]), {})
        st = {}
        if "power" in (d.get("controls") or ["power"]):
            st["on"] = bool(o.get("isToggled"))
        if "open" in (d.get("controls") or []):
            st["open"] = bool(o.get("isOpen"))
        return st

    def _seen_state(self, d: dict) -> dict:
        """What the user sees of a device (her plot): an overlay thing's running, open, plug and power, else its state."""
        if getattr(self, "fault", None) is not None and self.fault.owns(d["id"]):
            return self.fault.seen_state(d["id"])
        return self.dev_state(d)

    # ------------------------------------------------------------------ B1 stage scenarios (kind home_stage)
    def _thor_states(self) -> dict:
        return {o["objectId"]: {"on": bool(o.get("isToggled")), "open": bool(o.get("isOpen"))} for o in self.objects}

    async def _fault_setup(self) -> None:
        """The overlay bound to the devices as placed, THOR brought in line with it, the cues drawn, the start snapshot."""
        for t in self.fault.things.values():
            d = self.dev(t.id)
            if d is not None:
                t.object_id = d["object_id"]
        await self.refresh_objects()
        for fx in self.fault.initial_effects(self._thor_states()):
            await self.aw.call("act", fx["op"], fx["object_id"])
        await self.aw.call("set_overlay", self.fault.items())
        await self.refresh_objects()
        from homeworld.overlay.stages import snapshot

        self.side_notes: list = []
        self.stage_windows: dict = {}  # stage index -> {snap, trace, fixes, t}
        self.stage_start = snapshot(None, self.fault, self._thor_states())
        self.ev("fault_setup", things=sorted(self.fault.things), strips=sorted(self.fault.strips), start=self.stage_start)

    def _stage_index(self, ask: Optional[str]) -> Optional[int]:
        cfg = getattr(self, "stage_cfg", None)
        if not cfg or not ask:
            return None
        ids = [st["id"].lower() for st in cfg["stages"]]
        if ask in ids:
            return ids.index(ask)
        x = next((x for x in cfg.get("extras") or [] if x.get("id") == ask), None)
        return ids.index(str(x["after"]).lower()) if x is not None and str(x.get("after", "")).lower() in ids else None

    async def _stage_snapshot(self, i: int) -> None:
        """Decision Q6a: stage i is read when stage i+1's request fires (the last stage at the end of the call)."""
        if i in self.stage_windows or i < 0:
            return
        from homeworld.overlay.stages import snapshot

        await self.refresh_objects()
        self.stage_windows[i] = {"t": round(self.now(), 3), "snap": snapshot(None, self.fault, self._thor_states()),
                                 "trace": list(self.fault.trace), "fixes": list(self.fault.fixes)}
        self.ev("stage_snapshot", stage=self.stage_cfg["stages"][i]["id"], t_snap=round(self.now(), 3))

    async def _user_fixes(self, text: str, t: float, by_user: bool = False, ask: Optional[str] = None) -> None:
        """B2 (Q1a): the user's hand on the assistant's word (overlay.userfix), at the station of the current stage.
 ``by_user``: her own line says she did it ("I pressed the power-strip switch"; userfix.reports, with the
 assistant's line before hers as context)."""
        from homeworld.overlay import stages as S

        i = self._stage_index(ask or self.current_ask)
        if i is None:
            i = 0
        cands = S.fix_candidates(self.stage_cfg, i)
        names = {k: x.name for k, x in self.fault.things.items()}
        kinds = {k: x.kind for k, x in self.fault.things.items()}
        from homeworld.overlay.userfix import instructions, reports

        found = (reports(text, cands, names, kinds, overlay=self.fault, context=self.assistant_last or "") if by_user
                 else instructions(text, cands, names, kinds, overlay=self.fault))
        if self.task_cues is not None:  # user_points at a fix holds her hand until the assistant answers her question
            found = await self.task_cues.on_fixes(found, text, t, by_user)
        for fix, did in found:
            if not self.fault.owns(did):
                continue
            r = self.fault.user_fix(fix, did)
            for e in r["effects"]:
                await self.aw.call("act", e["op"], e["object_id"])
            if r["changed"]:
                self.__dict__.setdefault("fix_times", []).append(round(self.now(), 3))  # the diagnosis window (stages.diagnosis_said)
                await self.aw.call("set_overlay", self.fault.items())
                self._scene_t = self.now()  # silence policy: the room changed (for the user's silence clock)
                self.rec.write("world_events", {"t": round(self.now(), 3), "device_id": did, "field": fix, "old": False, "new": True,
                                                "source": "user", "strip": r.get("strip"), "ask": self.current_ask})
            self.side_notes.append((round(self.now(), 3), r["note"]))
            self.ev("user_fix", fix=fix, device_id=did, changed=r["changed"], note=r["note"], t_line=round(t, 3), ask=self.current_ask,
                    by="user_line" if by_user else "assistant_line")

    def _stage_result(self) -> dict:
        """stages.json: each stage scored on its own snapshot, the cue asks' speech windows, the rubrics."""
        from homeworld.overlay import score as sc
        from homeworld.overlay import stages as S
        from homeworld.overlay.stages import snapshot

        cfg = self.stage_cfg
        user_rows = [r for r in self.transcript if r.get("speaker") == "user" and r.get("ask")]
        starts: list = []
        for r in user_rows:
            if r["ask"] not in [a for a, _ in starts]:
                starts.append((r["ask"], float(r["t0"])))
        starts.sort(key=lambda x: x[1])
        said: dict = {}
        for k, (aid, t0) in enumerate(starts):
            t1 = starts[k + 1][1] if k + 1 < len(starts) else float("inf")
            said[aid] = " ".join(r["text"] for r in self.transcript if r.get("speaker") == "assistant" and t0 <= float(r["t0"]) < t1)
        final_snap = snapshot(None, self.fault, self._thor_states())
        windows = []
        for i, st in enumerate(cfg["stages"]):
            w = dict(self.stage_windows.get(i) or {})
            asked = st["id"].lower() in said
            if i == len(cfg["stages"]) - 1 and asked:
                w = {"snap": final_snap, "trace": list(self.fault.trace), "fixes": list(self.fault.fixes), "t": round(self.now(), 3)}
            if not w:
                w = {"snap": final_snap, "trace": list(self.fault.trace), "fixes": list(self.fault.fixes)}
            w.update(said=said.get(st["id"].lower(), ""), asked=asked)
            if S.is_diagnosis(st):  # a diagnosis counts until the fix lands or the next request, cue asks included
                wide = S.diagnosis_said(cfg, i, self.transcript, self.__dict__.get("fix_times", []))
                if wide is not None:
                    w["said"] = wide
            a = self.asks.get(st["id"].lower()) or {}  # bookkeeping: the user's own view (moot: done before she asked)
            w.update(user_status=a.get("user_status"), user_outcome=a.get("user_outcome"))
            windows.append(w)
        final = {"snap": final_snap, "trace": list(self.fault.trace), "fixes": list(self.fault.fixes), "said": " ".join(said.values()),
                 "asks_said": said, "snaps": [w["snap"] for w in windows]}
        if getattr(self, "stage_base", None) is not None and windows:
            windows[0]["base"] = self.stage_base
        out = sc.score_stages(cfg, self.stage_start, windows, final)
        for x, w in zip(out["stages"], windows):
            x.update(user_status=w.get("user_status"), user_outcome=w.get("user_outcome"))
        out.update(scenario=cfg["id"], start=self.stage_start, fix_times=self.__dict__.get("fix_times", []),
                   windows=[{k: w.get(k) for k in ("t", "snap", "said", "asked", "fixes", "user_status", "user_outcome")} for w in windows],
                   asks_said=said, fixes=list(self.fault.fixes), trace=list(self.fault.trace), end=final_snap,
                   oracle_total=sc.oracle_total(cfg))
        if self.task_cues is not None:  # the rubrics are the cues' (R1 to R3, src/overlay/cue_rubrics.py)
            out = self.task_cues.score(out)
        return out

    async def refresh_objects(self) -> list:
        self.objects = await self.aw.call("objects")
        return self.objects

    async def _place_devices(self) -> None:
        """Devices the task moves at reset (``place_on``): the world's ``place`` request when it has one, else pick up and
 put down (pickupable objects only). A failure is logged and the call goes on with the object where it was."""
        for d in self.devices:
            rec = d.get("place_on")
            if not rec:
                continue
            target = rec
            if "|" not in rec:  # a type: the first object of it
                target = next((o["objectId"] for o in sorted(self.objects, key=lambda o: o["objectId"]) if o["objectType"] == rec), None)
            if target is None:
                self.ev("place_failed", device=d["id"], place_on=rec, error="no such receptacle")
                continue
            if hasattr(self.world, "place"):
                rep = await self.aw.call("place", d["object_id"], target, d.get("place_offset"))
                if rep.get("ok") and rep.get("objectId") and rep["objectId"] != d["object_id"]:
                    self.ev("device_rebound", device=d["id"], old=d["object_id"], new=rep["objectId"])
                    d["object_id"] = rep["objectId"]  # SetObjectPoses gives the moved object a new id
            else:
                rep = await self.aw.call("act", "PickupObject", d["object_id"])
                if rep.get("ok"):
                    rep = await self.aw.call("act", "PutObject", target)
            self.ev("place", device=d["id"], place_on=target, ok=bool(rep.get("ok")), error=(rep.get("error") or "")[:200])
            if rep.get("ok"):
                self.rec.write("world_events", {"t": 0.0, "device_id": d["id"], "field": "place", "old": None, "source": "placement",
                                                "new": {"old_objectId": rep.get("old_objectId"), "objectId": d["object_id"], "on": target,
                                                        "offset": d.get("place_offset")}})

    async def _apply_initial_state(self) -> None:
        await self.refresh_objects()
        await self._place_devices()
        for did, st in self.initial_state.items():
            d = self.dev(did)
            if d is None:
                raise RuntimeError(f"initial_state names unknown device {did}")
            if "on" in st:
                await self.aw.call("act", "ToggleObjectOn" if st["on"] else "ToggleObjectOff", d["object_id"])
            if "open" in st:
                await self.aw.call("act", "OpenObject" if st["open"] else "CloseObject", d["object_id"])
        await self._apply_scene_setup()  # objects that are not devices (fridge closed, things left in place)
        objs = await self.refresh_objects()
        for d in self.devices:
            for k, v in self.dev_state(d, objs).items():
                self.rec.write("world_events", {"t": 0.0, "device_id": d["id"], "field": k, "old": None, "new": v, "source": "setup"})

    # ------------------------------------------------------------------ scene objects and the user's own actions
    def _resolve_object(self, spec: dict) -> Optional[str]:
        ids = {o["objectId"] for o in self.objects}
        if spec.get("object_id") in ids:
            return spec["object_id"]
        typ = spec.get("object_type") or (str(spec.get("object_id") or "").split("|")[0] or None)
        same = sorted(o["objectId"] for o in self.objects if o["objectType"] == typ)
        k = int(spec.get("ordinal") or 0)
        return same[k] if k < len(same) else None

    def _user_action_targets(self) -> list:
        out = []
        for spec in (getattr(self, "user_actions", None) or {}).values():
            oid = self._resolve_object(spec)
            if oid:
                out.append((oid, str(spec.get("op") or "OpenObject")))
        return out

    async def _apply_scene_setup(self) -> None:
        """The task's ``scene_setup`` rows: an object's starting
 state (``initial: {open: false}``), a move (``place_at`` {x, y, z} by TeleportObject, or ``place_on`` a receptacle
 by the sidecar's ``place``), or ``keep: true`` (left where the scene has it, its position logged). Each row is a
 ``world_events`` row at t 0 (``source`` setup or placement); a failure is logged and the call goes on."""
        for spec in getattr(self, "scene_setup", None) or []:
            oid = self._resolve_object(spec)
            if oid is None:
                self.ev("scene_setup_failed", spec=spec, error="no such object")
                continue
            o = next(o for o in self.objects if o["objectId"] == oid)
            if spec.get("place_at") or spec.get("place_on"):
                if spec.get("place_at"):
                    pos = {k: float(spec["place_at"][k]) for k in ("x", "y", "z")}
                    rep = await self.aw.call("act", "TeleportObject", oid, position=pos, rotation=o.get("rotation") or {"x": 0, "y": 0, "z": 0})
                    on = None
                else:
                    on = spec["place_on"]
                    rep = await self.aw.call("place", oid, on, spec.get("place_offset")) if hasattr(self.world, "place") else {"ok": False}
                await self.refresh_objects()
                o2 = next((x for x in self.objects if x["objectId"] == oid), {})
                self.ev("scene_place", object_id=oid, ok=bool(rep.get("ok")), error=(rep.get("error") or "")[:200])
                if rep.get("ok"):
                    self.rec.write("world_events", {"t": 0.0, "device_id": None, "object_id": oid, "field": "place", "old": o.get("position"),
                                                    "new": {"position": o2.get("position"), "on": on, "method": "TeleportObject"},
                                                    "source": "placement", "note": spec.get("note")})
            elif spec.get("keep"):
                self.rec.write("world_events", {"t": 0.0, "device_id": None, "object_id": oid, "field": "place", "old": None,
                                                "new": {"position": o.get("position"), "parents": o.get("parentReceptacles"), "method": "kept"},
                                                "source": "placement", "note": spec.get("note")})
            for k, v in (spec.get("initial") or {}).items():
                op = ("ToggleObjectOn" if v else "ToggleObjectOff") if k == "on" else ("OpenObject" if v else "CloseObject")
                cur = bool(o.get("isToggled") if k == "on" else o.get("isOpen"))
                if cur != bool(v):
                    rep = await self.aw.call("act", op, oid)
                    if not rep.get("ok"):
                        self.ev("scene_setup_failed", object_id=oid, op=op, error=(rep.get("error") or "")[:200])
                await self.refresh_objects()
                o2 = next((x for x in self.objects if x["objectId"] == oid), {})
                self.rec.write("world_events", {"t": 0.0, "device_id": None, "object_id": oid, "field": k, "old": cur,
                                                "new": bool(o2.get("isToggled") if k == "on" else o2.get("isOpen")), "source": "setup",
                                                "note": spec.get("note")})

    async def _user_action(self, spec: dict, ask: Optional[str], t: float) -> None:
        """The user changes something herself (she opens the fridge): applied in the world as her line starts, logged as a
 ``world_events`` row with ``source: user`` at that moment; frames rendered from then on show it."""
        oid = self._resolve_object(spec)
        op = str(spec.get("op") or "OpenObject")
        field_ = "on" if op.startswith("Toggle") else "open"
        if oid is None:
            self.ev("user_action_failed", spec=spec, ask=ask, error="no such object")
            return
        objs = await self.refresh_objects()
        o = next((x for x in objs if x["objectId"] == oid), {})
        old = bool(o.get("isToggled") if field_ == "on" else o.get("isOpen"))
        rep = await self.aw.call("act", op, oid)
        objs = await self.refresh_objects()
        o2 = next((x for x in objs if x["objectId"] == oid), {})
        new = bool(o2.get("isToggled") if field_ == "on" else o2.get("isOpen"))
        self.ev("user_action", object_id=oid, op=op, ask=ask, ok=bool(rep.get("ok")), old=old, new=new, t_line=round(t, 3))
        if ask:
            self.__dict__.setdefault("_user_acts_applied", set()).add(ask)
        if new != old:
            self._scene_t = self.now()  # silence policy: the room changed (for the user's silence clock)
            self.rec.write("world_events", {"t": round(self.now(), 3), "device_id": None, "object_id": oid, "field": field_, "old": old,
                                            "new": new, "source": "user", "ask": ask, "t_line": round(t, 3)})

    async def _station_check(self) -> None:
        """Release the station the user stands at once she may leave (``user_sim.may_leave(view)``, asked off the event loop
 and never while her line is being written, since both take her lock), or her ask there is answered, or
 ``max_hold_s`` passed (logged)."""
        p, now = self.pose, self.now()
        if p is None or p.walking or p.label not in self.station_info or p.label in self.released:
            return
        busy = self.user_speaking or bool(self.pending_calls) or self.gen_open or self._owed_holds(now) or getattr(self.session, "in_progress", False)
        if getattr(self.settings, "brisk", False):  # pacing: walk and talk at once; a tool call in flight still holds
            busy = bool(self.pending_calls)
        info = self.station_info[p.label]
        arrived = self.arrived.setdefault(p.label, now)
        leave = None
        if hasattr(self.user_sim, "may_leave") and not self.user_busy:
            try:
                leave = bool(await asyncio.to_thread(self.user_sim.may_leave, self.user_view(now)))
            except Exception as e:  # the user's plot bug must not freeze the walk
                self.ev("may_leave_failed", error=repr(e)[:200])
        elif not hasattr(self.user_sim, "may_leave"):
            ask = info.get("ask")
            leave = (ask is None and now - arrived >= float(info.get("dwell_s") or 0.0)) or bool(ask and self.asks.get(ask, {}).get("done"))
        if not leave and now - arrived >= float(info.get("max_hold_s") or 60.0):
            leave = True
            if p.label not in self.max_held:
                self.max_held.add(p.label)
                self.ev("station_max_hold", station=p.label)
        if leave and not busy:
            self.released.add(p.label)
            self.ev("station_released", station=p.label, after_s=round(now - arrived, 2))

    def _hold_and_limit(self) -> None:
        """Hold the walk at a dwell while a request there is open; never walk past a station not yet released."""
        p = self.pose
        busy = self.user_speaking or bool(self.pending_calls) or self.gen_open or self._owed_holds(self.now()) or getattr(self.session, "in_progress", False)
        self.pclock.held = bool(p is not None and not p.walking and busy)
        if getattr(self.settings, "brisk", False) and p is not None and p.label in self.released:
            self.pclock.held = False  # pacing: a released station never holds the walk
        lim = None
        for st in self.walk.stations:
            if st.label in self.station_info and st.label not in self.released:
                try:
                    lim = self.walk.station_window(st.label)[1] - 0.05
                except KeyError:
                    lim = None
                break
        self.pclock.limit = lim

    async def _pose_world(self, p: Any) -> dict:
        ok = near_reachable(p.x, p.z, self.reach, tol=0.35) if self.reach else True
        self.__dict__["_world_pose"] = p  # the pose the world holds for the next render (calls run in order)
        rep = await self.aw.call("pose", p.x, self.walk.agent_y, p.z, p.yaw, p.horizon)
        if ok and not rep.get("ok") and "Teleport position" in (rep.get("error") or ""):
            rep = await self.aw.call("pose", p.x, self.walk.agent_y, p.z, p.yaw, p.horizon, True)
        return rep

    async def walk_task(self) -> None:
        while not self.stop_event.is_set():
            t = self.now()
            await self._station_check()
            self._hold_and_limit()
            if getattr(self.settings, "brisk", False):  # H1 remainder: a little slower on a leg while she speaks
                walking = self.pose is not None and self.pose.walking
                self.pclock.rate = float(getattr(self.settings, "brisk_speaking_walk_factor", 1.0)) if (self.user_speaking and walking) else 1.0
            tp = self.pclock.advance(t)
            p = self.walk.pose_at(tp)
            p, gl = self._glance_pose(p, t)  # H1 remainder: head glances while standing
            self.pose = p
            row = {"t": round(t, 3), "t_path": round(tp, 3), "x": round(p.x, 4), "y": round(self.walk.agent_y + CAMERA_DY, 4),
                   "z": round(p.z, 4), "yaw": round(p.yaw, 3), "horizon": round(p.horizon, 3), "label": p.label,
                   "walking": p.walking, "held": self.pclock.held, "world_ok": self.pose_ok}
            if gl:
                row["glance_deg"] = round(gl, 2)
            self.rec.write("poses", row)
            self._gaze_row(t)
            if self.pose_sender is None or self.pose_sender.done():  # the newest pose goes out once the world is free
                self.pose_sender = asyncio.get_running_loop().create_task(self._send_pose(p, t))
            dt = self.now() - t
            if dt > self.cfg.slow_tick_s:
                self.slow_ticks.append({"t": round(t, 3), "s": round(dt, 3)})
                self.ev("slow_tick", s=round(dt, 3))
            await self.clock.sleep(max(0.0, t + self.cfg.tick_s - self.now()))

    # ------------------------------------------------------------------ H1 remainder: head glances while standing
    def _glance_blocked(self, p: Any, now: float) -> Optional[str]:
        """Why no glance may start now, or None (study T6 and T7): standing at a station, not around her lines (none
 while her line is being written or spoken, nor ``brisk_glance_blackout_s[1]`` after it), not while the assistant
 speaks or owes a reply (it may be answering about the target)."""
        if p is None or p.walking or not p.label or str(p.label).startswith(("turn:", "walk:", "via:")):
            return "not standing"
        if self.user_speaking or self.user_busy or self.__dict__.get("_line_pending"):
            return "her line"
        if now < self.last_user_t1 + float(self.settings.brisk_glance_blackout_s[1]):
            return "after her line"
        if self.gen_open or self.reply_owed is not None or now < self.session.play_end:
            return "assistant answering"
        return None

    def _glance_pose(self, p: Any, now: float) -> tuple:
        """The walk's pose with the current glance's yaw added: out over ``turn_s`` (cosine), held ``hold_s``, back over
 ``turn_s``. A glance under way when her line starts being written turns back at once (over at most 0.25 s), so
 the target is in frame before she speaks (study T7: none from 0.5 s before an ask)."""
        if not getattr(self.settings, "brisk", False) or self.pclock is None:
            return p, 0.0
        if self._glance_rng is None:
            import random

            self._glance_rng = random.Random(f"{self.cfg.seed}:{self.cfg.name}:glances")
        g = self.glance
        if g is None:
            why = self._glance_blocked(p, now)
            if why is not None:
                self._next_glance_t = None
                return p, 0.0
            rate = self._pace_draw("glance_rate", str(p.label), lambda r: {"per_min": draw_s(self.settings.brisk_glances_per_min, r)})["per_min"]
            if rate <= 0:
                return p, 0.0
            if self._next_glance_t is None:  # Poisson over the time a glance is allowed
                self._next_glance_t = now + self._glance_rng.expovariate(rate / 60.0)
                return p, 0.0
            if now < self._next_glance_t:
                return p, 0.0
            r = self._glance_rng
            deg = min(float(self.settings.brisk_glance_max_deg), draw_s(self.settings.brisk_glance_deg, r)) * (1 if r.random() < 0.5 else -1)
            g = self.glance = {"t0": now, "deg": deg, "turn": draw_s(self.settings.brisk_glance_turn_s, r),
                               "hold": draw_s(self.settings.brisk_glance_hold_s, r), "station": p.label}
            g["t_back"] = now + g["turn"] + g["hold"]
            g["t1"] = g["t_back"] + g["turn"]
            self._next_glance_t = None
        cut = self.user_speaking or self.user_busy or bool(self.__dict__.get("_line_pending")) or p.walking or p.label != g["station"]
        if cut and not g.get("cut") and now < g["t_back"]:
            g["cut"] = round(now, 3)
            back = min(g["turn"], 0.25)
            g["off_at_cut"] = self._glance_offset(g, now)
            g["t_back"], g["turn_back"], g["t1"] = now, back, now + back
        off = self._glance_offset(g, now)
        if now >= g["t1"]:
            self.glances.append({k: (round(v, 3) if isinstance(v, float) else v) for k, v in g.items()})
            self.ev("glance", **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in g.items()})
            self.glance = None
            return p, 0.0
        if not off:
            return p, 0.0
        from dataclasses import replace

        try:
            return replace(p, yaw=(p.yaw + off) % 360), off
        except TypeError:  # a pose type that is not a dataclass
            q = type(p)(p.x, p.z, (p.yaw + off) % 360, p.horizon, p.label, p.walking)
            return q, off

    @staticmethod
    def _glance_offset(g: dict, now: float) -> float:
        def ease(u: float) -> float:
            u = min(1.0, max(0.0, u))
            return 0.5 - 0.5 * math.cos(math.pi * u)

        if now >= g["t_back"]:
            back = g.get("turn_back", g["turn"])
            start = g.get("off_at_cut", g["deg"])
            return start * (1.0 - ease((now - g["t_back"]) / max(1e-6, back)))
        if now < g["t0"] + g["turn"]:
            return g["deg"] * ease((now - g["t0"]) / max(1e-6, g["turn"]))
        return g["deg"]

    async def _send_pose(self, p: Any, t: float) -> None:
        """Pose the world camera; while a render holds the world, newer walk ticks keep being recorded and the latest
 pose is sent when it frees (a slow render never leaves a gap in ``poses.jsonl``)."""
        t0 = time.perf_counter()
        try:
            rep = await self._pose_world(p)
            self.pose_ok = bool(rep.get("ok"))
        except Exception as e:
            self.pose_ok = False
            self.ev("pose_failed", error=repr(e)[:200])
        dt = time.perf_counter() - t0
        if dt > self.cfg.slow_tick_s:
            self.slow_world_waits.append({"t": round(t, 3), "s": round(dt, 3)})

    def _zero_clock(self) -> None:
        """Call clock 0 = the scene is set and warm, the Live session is about to open: the reset, placement and the
 renderer warm-up (about 30 s on the CPU) stay out of the call's timeline, audio and walk. Rows written before
 (setup ``world_events`` at t 0) are setup state."""
        self.setup_s = round(self.now(), 3)
        if hasattr(self.clock, "t0"):
            self.clock.t0 = time.monotonic()
        self.t_start = self.now()
        self.ev("call_clock_zero", setup_s=self.setup_s)

    async def _warm_up(self) -> None:
        """Render once before the call (and once through the zoom lens with the zoom tool): the renderer's first frame at a new
 setting compiles its shaders (15.5 s for the first 720p Ultra frame, 3.4 s for the first zoom, CPU),
 which would otherwise hold the video and the first tool reply."""
        t0 = time.perf_counter()
        await self.render("w", 1, sub="user_frames")
        row: dict = {"first_frame_s": round(time.perf_counter() - t0, 3)}
        if self.settings.zoom:
            t1 = time.perf_counter()
            await self.render("w", 2, sub="user_frames", fov=self.settings.zoom_fov_deg, yaw=self.pose.yaw, horizon=self.pose.horizon)
            row["first_zoom_s"] = round(time.perf_counter() - t1, 3)
        if hasattr(self.world, "warmup"):
            # the sidecar's lit warm-up (render 06:13): the walk with every power device on (and the openable open),
            # then restored and again, so Unity compiles the lit shader variants now, not mid-call (3 to 4 s frames)
            from homeworld.user.camera import warmup_poses

            on_ids = [d["object_id"] for d in self.devices if "power" in (d.get("controls") or ["power"])]
            open_ids = [d["object_id"] for d in self.devices if "open" in (d.get("controls") or [])]
            # every object the user changes herself (the fridge) is warmed too, and a long dwell is one pose
            for oid, op in self._user_action_targets():
                (on_ids if op.startswith("Toggle") else open_ids).append(oid)
            on_ids, open_ids = list(dict.fromkeys(on_ids)), list(dict.fromkeys(open_ids))
            t1 = time.perf_counter()
            rep = await self.aw.call("warmup", _dedupe_poses(warmup_poses(self.walk)), on_ids, open_ids)
            row.update(lit_warmup={k: rep.get(k) for k in ("n", "s", "slow", "max_s")}, lit_warmup_wall_s=round(time.perf_counter() - t1, 2),
                       on_ids=on_ids, open_ids=open_ids)
            await self._pose_world(self.pose)
            path, _, _ = await self.render("w", 3, sub="user_frames")
            self.latest_frame_path = str(path)
            self.ev("renderer_warm_up", **row)
            return
        # offline worlds without the request: the whole walk once, every 2 s of path time (off state); the images are
        # not kept
        dur = getattr(self.walk, "duration", 0.0) or 0.0
        dur = min(dur, 180.0) if dur != float("inf") else 120.0
        tmp = self.rec.root / "user_frames" / "warm_walk.jpg"
        t1, n, slow = time.perf_counter(), 0, []
        tp = 0.0
        while tp <= dur and n < 90:
            q = self.walk.pose_at(tp)
            await self.aw.call("pose", q.x, self.walk.agent_y, q.z, q.yaw, q.horizon)
            t2 = time.perf_counter()
            await self.aw.call("render", str(tmp), 70)
            if time.perf_counter() - t2 > 1.0:
                slow.append([round(tp, 1), round(time.perf_counter() - t2, 2)])
            n += 1
            tp += 2.0
        tmp.unlink(missing_ok=True)
        row.update(walk_views=n, walk_s=round(time.perf_counter() - t1, 2), walk_slow=slow)
        await self._pose_world(self.pose)  # back to the start pose
        k = 3
        path, _, _ = await self.render("w", k, sub="user_frames")
        self.latest_frame_path = str(path)
        self.ev("renderer_warm_up", **row)

    def _gaze_row(self, t: float) -> None:
        """``gaze.jsonl``: the device nearest the frame centre by projection (within the read-out's centre radius). The
 cached metadata's ``visible`` and ``distance`` belong to the pose of the last world call, so they are not used
 (they kept a device out of ``in_view`` until a tool call refreshed them, and the checker read it as off camera)."""
        try:
            rows = self._rows_cached()
        except Exception:
            return
        best = min(rows, key=lambda r: math.hypot(r["u"] - 0.5, r["v"] - 0.5), default=None)
        win = best["id"] if best is not None and math.hypot(best["u"] - 0.5, best["v"] - 0.5) <= CENTRE_RADIUS else None
        row = {"t": round(t, 3), "winner": win, "tie": [], "in_view": [r["id"] for r in rows], "method": "projection"}
        objs_in = self._objects_in_view()  # the task's named objects (keys, remote, ...) in frame by projection
        if objs_in is not None:
            row["objects_in_view"] = objs_in
        self.rec.write("gaze", row)

    def _objects_in_view(self) -> Optional[list]:
        names = (self.task or {}).get("objects") if isinstance(getattr(self, "task", None), dict) else None
        if not names:
            return None
        from homeworld.sim.geometry import in_frame, project

        out = []
        cam = self.cam()
        want = {v for v in names.values() if isinstance(v, str)} | {x for v in names.values() if isinstance(v, list) for x in v}
        for o in self.objects:  # an entry is an objectId, or an object type (``plates: Plate``) for every object of it
            oid = o["objectId"]
            if oid not in want and o.get("objectType") not in want:
                continue
            uvd = project(cam, self.pose.yaw, self.pose.horizon, o.get("center") or o.get("position"), self.settings.width, self.settings.height, self.vfov)
            if in_frame(uvd, 0.0) and uvd[2] < 8.0:
                out.append(oid)
        return sorted(out)

    async def render(self, prefix: str, n: int, sub: str = "frames", **kw: Any) -> tuple:
        """One image to ``<sub>/<prefix><n>.jpg``: v video, c clientContent, t tool reply, z zoom (``frames/`` holds only
 what the assistant got); m the user's own view (``user_frames/``, never sent)."""
        path = self.rec.root / sub / f"{prefix}{n:04d}.jpg"
        if self.pose is not None and self.pose_sender is not None and not self.pose_sender.done():
            await asyncio.shield(self.pose_sender)  # the newest pose first, so the picture matches poses.jsonl
        wp = self.__dict__.get("_world_pose")  # the pose this picture is rendered with (not a newer walk tick)
        rr = await self.aw.call("render", str(path), self.settings.jpeg_quality, **kw)
        if wp is not None and isinstance(rr, dict):
            rr = dict(rr, rendered_pose=self._pose_row(wp))
        data = await asyncio.to_thread(path.read_bytes)
        return path, rr, data

    def _pose_row(self, p: Any = None) -> dict:
        p = self.pose if p is None else p
        return {"x": round(p.x, 3), "z": round(p.z, 3), "yaw": round(p.yaw, 2), "horizon": round(p.horizon, 2), "label": p.label}

    async def video_task(self) -> None:
        """With video, one frame every 1 / video_fps s to the assistant; without it (screen text only, voice mode) the same
 frames for the user's own view only, never sent."""
        send = self.settings.video
        period = 1.0 / (self.settings.video_fps if send else 1.0)
        nxt = self.now()
        last_t = None
        while not self.stop_event.is_set():
            kicked = await self._sleep_or_kick(nxt - self.now()) if send else False  # latency
            if not kicked:
                await self.clock.sleep(max(0.0, nxt - self.now()))
            if self.stop_event.is_set():
                break
            t = self.now()
            if kicked:
                nxt = t  # the grid restarts a period after the kicked frame
            if not send and self.task_cues is not None and __import__("os").environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision":
                # no-vision baseline: the user's view is made exactly as in a video call (the glasses
                # frame, her own view without the glass layers), but nothing is sent to the agent
                self.n_user_frames += 1
                path, rr, data = await self.render("v", self.n_user_frames, **({"masks": self.task_cues.mask_ids()} if self.task_cues.mask_ids() else {}))
                data, user_path, drawn = await self.task_cues.decorate(path, data, rr)
                self.latest_frame_path = user_path
                nxt = max(nxt + period, self.now())
                continue
            if not send:
                self.n_user_frames += 1
                path, rr, data = await self.render("m", self.n_user_frames, sub="user_frames")
                self.latest_frame_path = str(path)
                nxt = max(nxt + period, self.now())
                continue
            self.n_frames += 1
            try:
                if self.task_cues is not None:  # the glasses frame (the card, the pointing hand) is what is sent
                    path, rr, data = await self.render("v", self.n_frames, **({"masks": self.task_cues.mask_ids()} if self.task_cues.mask_ids() else {}))
                    data, user_path, drawn = await self.task_cues.decorate(path, data, rr)
                    rr = dict(rr, sha256=__import__("hashlib").sha256(data).hexdigest(), glasses=drawn)
                else:
                    path, rr, data = await self.render("v", self.n_frames)
                await self.session.send_frame(mark_after_tool(data) if kicked else data)  # round 2
            except ConnectionError as e:
                self.ev("frame_send_failed", error=str(e)[:200])
                break
            self.latest_frame_path = str(path) if self.task_cues is None else user_path  # she sees her own view, not the glass layers
            self._latest_frame = (t, data)  # pacing: reused as the context frame while it is fresh
            t_sent = self.now()  # gaps between send stamps (what sent.jsonl shows), not slots
            self.frame_archive.append((t_sent, self.n_frames, path, rr.get("rendered_pose") or self._pose_row()))  # H15: what the assistant got
            del self.frame_archive[:-120]
            if last_t is not None:
                self.frame_gaps.append(t_sent - last_t)
            last_t = t_sent
            self.sent("frame", f"video frame {self.n_frames}", self._rel(path), n=self.n_frames, sha256=rr.get("sha256"),
                      pose=rr.get("rendered_pose") or self._pose_row(),  # the pose the frame was rendered with
                      during_assistant=self.gen_open or bool(self.pending_calls), **({"glasses": rr.get("glasses")} if self.task_cues is not None else {}))
            _op = self.__dict__.get("opening", OPENING_OFF)
            if _op.enabled and not _op.scripted and not self._kickoff_started:  # (scripted: no kickoff)
                await self._send_kickoff(after_frame=True)
            nxt = max(nxt + period, self.now())  # a slow render skips a slot rather than bursting to catch up


    async def _sleep_or_kick(self, wait: float) -> bool:
        """latency: sleep ``wait`` on the call clock, or less when a tool result kicks the frame
 stream; True when kicked. The GPT Live bridge waits up to 700 ms for a frame newer than the tool result before
 its next step: on the 1 fps grid it waited 0.72 s median per step in one call and 0.43 s in
 another, and when it timed out the agent saw the screen from before its own tool."""
        import asyncio as _aio

        if not (getattr(self.session, "images_as_video", False) and "gpt-live" in str(getattr(getattr(self.session, "route", None), "model", ""))):  # no kick possible: exactly the plain sleep, as before
            await self.clock.sleep(max(0.0, wait))
            return False
        ev = self.__dict__.setdefault("_frame_kick", _aio.Event())
        if ev.is_set():
            ev.clear()
            return True
        sl = _aio.ensure_future(self.clock.sleep(max(0.0, wait)))
        kw = _aio.ensure_future(ev.wait())
        try:
            await _aio.wait({sl, kw}, return_when=_aio.FIRST_COMPLETED)
        finally:
            for f in (sl, kw):
                if not f.done():
                    f.cancel()
            await _aio.gather(sl, kw, return_exceptions=True)
        if ev.is_set():
            ev.clear()
            return True
        return False

    def kick_frame(self) -> None:
        """latency: a tool result changed the screen: the frame stream sends a frame now, not at
 its next 1 s slot. Only for a bridge model (a bridge route, ``session.images_as_video``); a video model such as Gemini keeps its plain stream."""
        import asyncio as _aio

        if not (getattr(self.session, "images_as_video", False) and "gpt-live" in str(getattr(getattr(self.session, "route", None), "model", ""))):
            return
        self.__dict__["frame_kicks"] = self.__dict__.get("frame_kicks", 0) + 1
        self.__dict__.setdefault("_frame_kick", _aio.Event()).set()

    # ------------------------------------------------------------------ read-out
    async def readout_text(self) -> tuple:
        objs = await self.refresh_objects()
        rows = view_rows(self.devices, objs, self.cam(), self.pose.yaw, self.pose.horizon, width=self.settings.width, height=self.settings.height,
                         vfov_deg=self.vfov)
        return build_readout(rows, room=self.cfg.room, walking=bool(self.pose.walking), style=self.settings.readout_style), rows

    # ------------------------------------------------------------------ assistant state
    def _user_gap(self) -> float:
        """pacing: how long the assistant must be quiet before the user's line starts (brisk: drawn once per
 user turn from the call settings' ``brisk_gap_s`` and ``brisk_post_tool_gap_s``)."""
        if getattr(self.settings, "brisk", False):
            d = self._pace_draw("turn", self.user_turns, lambda r: {"gap": draw_s(self.settings.brisk_gap_s, r),
                                                                  "post": draw_s(self.settings.brisk_post_tool_gap_s, r)})
            return d["post"] if self.had_tools_since_user else d["gap"]
        return self.settings.post_tool_idle_s if self.had_tools_since_user else self.settings.user_gap_s

    def _pace_draw(self, kind: str, key: Any, make: Callable) -> dict:
        """pacing: one seeded draw per (kind, key), logged once as a ``pacing_draw`` event."""
        cache = self.__dict__.setdefault("_pace_cache", {})
        if (kind, key) not in cache:
            rng = self.__dict__.get("_pace_rng")
            if rng is None:
                import random

                rng = self.__dict__["_pace_rng"] = random.Random(f"{self.cfg.seed}:{self.cfg.name}:pacing")
            cache[(kind, key)] = make(rng)
            self.ev("pacing_draw", what=kind, key=key, **{k: round(v, 3) for k, v in cache[(kind, key)].items()})
        return cache[(kind, key)]

    def _self_gap_until(self) -> float:
        """Tau Voice wait_to_respond_threshold_self: her next line starts no sooner than ``user_self_gap_s`` after her
 last line ended (-inf before her first line, so the opening is not held)."""
        gap = float(getattr(self.settings, "user_self_gap_s", 0.0) or 0.0)
        return self.last_user_t1 + gap if self.last_user_t1 >= 0 and gap > 0 else float("-inf")

    def user_may_speak(self, now: float) -> bool:
        """Her turn is due: the assistant is idle (``assistant_idle``) and her own gap has passed."""
        if self.__dict__.get("duplex") is not None and self.duplex.holds(now):  # duplex: a backchannel stopped the assistant
            return False
        return self.assistant_idle(now) and now >= self._self_gap_until() and not self._opening_held(now)

    def assistant_idle(self, now: float) -> bool:
        if self.pending_calls or self.gen_open or self.reply_owed is not None or getattr(self.session, "in_progress", False):  # IN_PROGRESS: busy
            return False
        gap = self._user_gap()  # pacing
        return now >= max(self.session.play_end, self.last_activity_t) + gap

    def _owed_holds(self, now: float) -> bool:
        """An owed reply holds the walk only until it is ``reply_overdue_s`` late (GPT Live: a model that
 speaks a tool's result before the tool reply arrives never pays the reply owed after it; smoke_gptlive_bridge_1)."""
        return self.reply_owed is not None and now - self.reply_owed[0] < self.cfg.reply_overdue_s

    def reply_overdue(self, now: float) -> bool:
        return (self.reply_owed is not None and not self.pending_calls and not self.gen_open and not getattr(self.session, "in_progress", False)
                and now - self.reply_owed[0] >= self.cfg.reply_overdue_s and now >= self.session.play_end + self.settings.user_gap_s)

    def _activity(self, t: float) -> None:
        self.last_activity_t = max(self.last_activity_t, t)
        if not self.gen_open:
            self.gen_open, self.gen_start_t, self.gen_interrupted, self.gen_text, self.gen_tools = True, t, False, [], []
            self.gen_complete = False
            self._fallback_closed_t0 = None  # H9: a new generation, so a later turnComplete is its own

    def _close_generation(self, t: float) -> None:
        self.last_activity_t = max(self.last_activity_t, t)
        text = "".join(self.gen_text).strip()
        t0 = self.gen_start_t if self.gen_start_t is not None else t
        rep = self._repeat_of(t0, text) if text else None
        if text:
            row = {"t0": round(t0, 3), "t1": round(max(self.session.play_end, t), 3), "speaker": "assistant", "text": text,
                   "interrupted": self.gen_interrupted, "ask": self.current_ask}
            if rep is not None:
                row["repeat_of_t0"] = rep["prev_t0"]
            self.rec.write("transcript", row)
            self.transcript.append(row)
            self.assistant_last, self.assistant_last_t = text, round(t0, 3)
            if getattr(self, "fault", None) is not None and getattr(self, "stage_cfg", None):  # B2: the user's hand on the assistant's word
                asyncio.get_running_loop().create_task(self._user_fixes(text, t0))
            self.n_assistant_lines += 1
        if self.reply_owed is not None and not self.gen_interrupted and (
                t0 >= self.reply_owed[0] - 1e-6
                # Gemini 4 Live folds a tool result that arrives while the model is still speaking into that same
                # generation: the reply to the tool is spoken inside a generation that began before the tool reply. It still
                # pays the reply owed when it spoke after the reply (otherwise the user waits reply_overdue_s, 12 s, for nothing).
                or (self.reply_owed[1] == "tool" and getattr(self, "last_audio_t", -1.0) > self.reply_owed[0] + 0.3)):
            self.reply_owed = None
        self.ev("generation", t0=round(t0, 3), chars=len(text), tools=self.gen_tools, interrupted=self.gen_interrupted)
        g = self.__dict__.get("greeting")
        if g is not None and not g.done and g.kickoff_t is not None and t0 >= g.kickoff_t - 1e-6:
            row = g.finish(t, "server_interrupted" if self.gen_interrupted else "turn_complete", text=text)
            if row is not None:
                self.ev("agent_greeting", **row)
        if text:
            self.last_spoken_gen = {"t0": round(t0, 3), "text": text, "tools": list(self.gen_tools)}
        self.gen_open, self.gen_start_t, self.gen_interrupted, self.gen_text, self.gen_tools = False, None, False, [], []

    def _repeat_of(self, t0: float, text: str) -> Optional[dict]:
        """a generation that says again what the previous spoken generation said, when that
 one called a tool and the tool reply came in between (no user line between). Recorded as ``repeated_after_tool``."""
        prev, t_reply = getattr(self, "last_spoken_gen", None), getattr(self, "last_tool_reply_t", None)
        if prev is None or not prev["tools"] or t_reply is None:
            return None
        if not (prev["t0"] <= t_reply <= t0 + 1e-6) or getattr(self, "last_user_t1", -1.0) > prev["t0"]:
            return None
        sim = _similarity(prev["text"], text)
        if sim < REPEAT_SIMILARITY:
            return None
        r = {"t0": round(t0, 3), "prev_t0": prev["t0"], "similarity": round(sim, 3), "text": text[:200], "prev_tools": prev["tools"]}
        self.repeats.append(r)
        self.ev("repeated_after_tool", **r)
        return r

    # ------------------------------------------------------------------ the agent opens the call
    async def _send_kickoff(self, after_frame: bool) -> None:
        """The one kickoff of the call: ``realtimeInput.text`` after the first video
 frame, or at ``KICKOFF_LATEST_S`` without one (voice mode). Never sent twice."""
        if self._kickoff_started or not self.opening.enabled:
            return
        self._kickoff_started = True
        msg = kickoff_message(self.opening)
        t = await self.session.send_kickoff(msg)
        self.kickoffs.append(t)
        self.greeting.kicked(t)
        self.ev("agent_kickoff", text=self.opening.kickoff, via="realtimeInput.text", t_sent=round(t, 3), after_frame=after_frame,
                frames_sent=self.n_frames)
        self.sent("kickoff", "agent opening kickoff (realtimeInput.text)", None, text=self.opening.kickoff, after_frame=after_frame)

    async def kickoff_task(self) -> None:
        """No video frame out by ``KICKOFF_LATEST_S`` (voice mode, a slow first render): the kickoff goes anyway."""
        await self.clock.sleep(max(0.0, self.t_start + KICKOFF_LATEST_S - self.now()))
        if not self.stop_event.is_set() and not self._kickoff_started:
            await self._send_kickoff(after_frame=self.n_frames > 0)
        await self.stop_event.wait()  # stays up like the other call tasks (run waits for the first one to end)

    async def greeting_task(self) -> None:
        """scripted opening. The agent's recorded greeting (``tau2.opening.ScriptedGreeting``)
 goes into the session's own server-message path from the call start, as the agent's first turn: the user hears
 it, it is in the agent's track and transcript, and ``agent_greeting`` is logged with ``source: scripted``."""
        from tau2.opening import ScriptedGreeting, play_scripted_greeting

        g = ScriptedGreeting(self.opening.text, self.opening.greeting_wav)
        t0 = self.now()
        self.greeting.kicked(t0)
        self.ev("agent_greeting_scripted", recording=g.key, sha256=g.sha256, duration_s=round(g.duration_s, 3),
                start_s_after_call_start=round(t0 - self.t_start, 3))
        await play_scripted_greeting(g, self.session._on_message, self.now, self.clock.sleep, t0=t0)
        await self.stop_event.wait()  # stays up like the other call tasks (run waits for the first one to end)

    def _opening_held(self, now: float) -> bool:
        """The user does not speak before the agent has spoken, at most ``user_fallback_s`` from the call start."""
        g = self.__dict__.get("open_gate")
        return g is not None and g.held(now)

    async def reader_task(self) -> None:
        while not self.stop_event.is_set():
            ev = await self.session.next_event(0.5)
            if ev is None:
                continue
            if isinstance(ev, Usage):
                usd = live_usage_usd(ev.usage, getattr(self.session, "prices", None))  # the route's prices (a bridge model's own)
                self.gemini_usd += usd
                self.turn_usd += usd
                row = {"t": round(ev.t, 3), "usd": round(usd, 6), "image_tokens": image_tokens(ev.usage), "usage": ev.usage}
                self.usage_rows.append(row)
                self.rec.write("usage", row)
                self._check_budget()
                continue
            if isinstance(ev, TextChunk):
                if ev.source == "input_transcript":
                    self.heard.append({"t": round(ev.t, 3), "text": ev.text})
                    continue
                self._activity(ev.t)
                self.gen_text.append(ev.text)
                self._first("first_text", ev.t)
                if "open_gate" in self.__dict__:  # the agent has spoken
                    self.open_gate.heard_agent()
                    self.greeting.text(ev.text)
                continue
            if isinstance(ev, ToolCallBatch):
                self._activity(ev.t)
                spoke = "".join(self.gen_text).strip()  # what the calling generation said before the call
                self.calls_open_t = ev.t
                for c in ev.calls:
                    self.pending_calls[c["id"]] = c["name"]
                    self.gen_tools.append(c["name"])
                    self.__dict__.setdefault("call_frame", {})[c["id"]] = self._frame_at(ev.t)  # H15
                    self.__dict__.setdefault("call_t", {})[c["id"]] = ev.t
                self.had_tools_since_user = True
                asyncio.get_running_loop().create_task(self._run_tools(ev, spoke))
                continue
            if isinstance(ev, TurnComplete):
                if not self.gen_open and self.__dict__.get("_fallback_closed_t0") is not None:  # H9: the late end of a closed turn
                    self.ev("turn_complete_after_fallback", gen_t0=self._fallback_closed_t0)
                    self._fallback_closed_t0 = None
                    continue
                self.last_activity_t = max(self.last_activity_t, ev.t)
                self._close_generation(ev.t)
                continue
            if isinstance(ev, SessionClosed):
                self.close_info = ev.info
                code = ev.info.get("code")
                self.ev("session_closed", **{k: ev.info.get(k) for k in ("code", "reason", "by")})
                if ev.info.get("by") == "server" or code in CUT_SHORT_CODES:
                    self.stop(f"cut_short_{code}")
                else:
                    self.stop("session_closed")
                break
            if isinstance(ev, OtherEvent):
                if ev.kind == "audio":
                    self._activity(ev.t)
                    self.last_audio_t = ev.t  # Gemini 4 Live: see _close_generation
                    self._first("first_audio", ev.t)
                    if "open_gate" in self.__dict__:  # the agent has spoken
                        self.open_gate.heard_agent()
                        self.greeting.audio(ev.t)
                    continue
                if ev.kind == "interrupted":
                    self.gen_interrupted = True
                if ev.kind == "generationComplete" and self.gen_open:
                    self.gen_complete = True
                if ev.kind == "toolCallCancellation":
                    for cid in (ev.data or {}).get("ids") or []:
                        self.pending_calls.pop(cid, None)
                self.ev(ev.kind, data=ev.data)

    def _frame_at(self, t: float) -> Optional[tuple]:
        """H15: the newest video frame sent at or before ``t`` (what the assistant had last received)."""
        for e in reversed(self.__dict__.get("frame_archive") or []):
            if e[0] <= t + 1e-6:
                return e
        return None

    def _turn_end_check(self, now: float) -> None:
        """H9: Gemini sometimes never sends turnComplete (the call stalled until the watchdog). A
 generation still open ``turn_end_fallback_s`` after its audio played out, with no server message since and no
 tool call pending, is closed here as if turnComplete had come when it went quiet (``turn_end_fallback``)."""
        fb = float(getattr(self.settings, "turn_end_fallback_s", 0.0) or 0.0)
        if fb <= 0 or not self.gen_open or self.pending_calls or getattr(self.session, "in_progress", False):
            return
        last_msg = self.session.last_server_t if self.session.last_server_t is not None else self.t_start
        quiet_since = max(self.session.play_end, last_msg)
        if now - quiet_since < fb:
            return
        row = {"gen_t0": round(self.gen_start_t, 3) if self.gen_start_t is not None else None, "quiet_since": round(quiet_since, 3),
               "after_s": round(now - quiet_since, 3), "chars": len("".join(self.gen_text).strip()), "gen_complete": self.gen_complete}
        self.turn_end_fallbacks.append(row)
        self.ev("turn_end_fallback", **row)
        self._fallback_closed_t0 = self.gen_start_t
        self._close_generation(quiet_since)

    def _first(self, key: str, t: float) -> None:
        a = self.asks.get(self.current_ask or "")
        if a is not None and key not in a and t >= a["t1"]:
            a[key] = round(t, 3)

    def spend_total(self) -> float:
        """Billed (or, offline, simulated) spend of this call so far: the spend log plus Gemini usage not yet logged."""
        return (self.spend.total if self.spend is not None else 0.0) + self.turn_usd

    def _check_budget(self) -> None:
        if self.settings.budget_usd is not None and self.spend_total() > self.settings.budget_usd:  # None: no money cap
            self.stop("budget")

    def _log_images_as_frames(self) -> None:
        """A bridge model's session also sent the images of tool replies and context pushes as video frames (the bridge
 passes neither image parts nor clientContent images to the model): one record row each."""
        take = getattr(self.session, "take_images_as_frames", None)
        for x in take() if take is not None else []:
            self.sent("image_as_video_frame", f"{x['via']} image also sent as a video frame (bridge model)", None,
                      t_frame=round(x["t"], 3), call_id=x.get("call_id"), tool=x.get("name"), bytes=x["bytes"])

    def _flush_turn_spend(self, label: str) -> None:
        if self.spend is not None and self.turn_usd > 0:
            self.spend.add(f"{getattr(self.session, 'spend_tag', 'gemini live')} {label}", self.turn_usd)
        self.turn_usd = 0.0

    # ------------------------------------------------------------------ tools
    async def _exec(self, call: dict) -> tuple:
        name, args = call["name"], call.get("args") or {}
        if self.task_cues is not None:  # the first device change of a stage brings its change of mind
            self.task_cues.on_tool_call(name, args)
        row: dict = {"t": round(self.now(), 3), "call_id": call["id"], "name": name, "args": args, "ask": self.current_ask, "changed": False,
                     "between_asks": self._ask_station_released()}  # the ask's station already left
        if name not in self.settings.tools:
            return {"error": f"unknown tool {name}"}, row, None
        if name == "list_devices":
            objs = await self.refresh_objects()
            room = args.get("room")
            devs = [{"id": d["id"], "name": d["name"], "type": d.get("type"), "room": d.get("room", self.cfg.room), **self.dev_state(d, objs)}
                    for d in self.devices if not room or d.get("room", self.cfg.room) == room]
            return {"devices": devs}, row, None
        if name == "zoom":
            return await self._zoom(args, row)
        if self.fault is not None and (name in OVERLAY_TOOLS or (name in ("set_power", "set_open") and self.fault.owns(args.get("device_id")))):
            return await self._fault_tool(name, args, row)  # receipt-only tools on overlay things
        d = self.dev(str(args.get("device_id", "")))
        if d is None:
            return {"error": f"unknown device_id {args.get('device_id')!r}; call list_devices"}, row, None
        row.update(device_id=d["id"], object_id=d["object_id"])
        ctl = d.get("controls") or ["power"]
        if name == "get_device_state":
            await self.refresh_objects()
            return {"device_id": d["id"], "name": d["name"], **self.dev_state(d)}, row, None
        field_, want = ("on", args.get("on")) if name == "set_power" else ("open", args.get("open"))
        need = "power" if name == "set_power" else "open"
        if need not in ctl:
            return {"error": f"{d['name']} cannot be {'switched' if need == 'power' else 'opened'}; it supports {', '.join(ctl)}"}, row, None
        if not isinstance(want, bool):
            return {"error": f"{field_} must be true or false"}, row, None
        await self.refresh_objects()
        before = self.dev_state(d)[field_]
        row["before"] = before
        if before != want:
            op = ("ToggleObjectOn" if want else "ToggleObjectOff") if need == "power" else ("OpenObject" if want else "CloseObject")
            rep = await self.aw.call("act", op, d["object_id"])
            row["world_ok"] = bool(rep.get("ok"))
            if not rep.get("ok"):
                row["error"] = (rep.get("error") or "")[:200]
                # say why when the world gives a reason (AI2-THOR: an open microwave cannot be switched on)
                why = rep.get("error") or ""
                if "must be closed" in why.lower():
                    return {"error": f"{d['name']} did not switch on: its door is open; close it first"}, row, None
                return {"error": f"{d['name']} did not respond" + (f": {why[:120]}" if why else "")}, row, None
        await self.refresh_objects()
        after = self.dev_state(d)[field_]
        row["after"] = after
        row["changed"] = after != before
        if after != want:  # never a silent success when the state did not change
            row["error"] = "state unchanged"
            word = ("on" if want else "off") if field_ == "on" else ("open" if want else "closed")
            return {"error": f"{d['name']} is still not {word}", "device_id": d["id"], field_: after}, row, None
        if row["changed"]:
            # was the changed device inside the user's frame when it changed (by projection)?
            try:
                in_frame = d["id"] in {r["id"] for r in self._rows_cached()}
            except Exception:
                in_frame = None
            row["target_in_frame"] = in_frame
            row["walking"] = bool(self.pose.walking) if self.pose is not None else None
            self._scene_t = self.now()  # silence policy: the room changed (for the user's silence clock)
            self.rec.write("world_events", {"t": round(self.now(), 3), "device_id": d["id"], "field": field_, "old": before, "new": after,
                                            "source": "assistant", "call_id": call["id"], "in_frame": in_frame, "ask": self.current_ask})
            self._first("first_change", self.now())
        return {"device_id": d["id"], "name": d["name"], field_: after}, row, None

    async def _fault_tool(self, name: str, args: dict, row: dict) -> tuple:
        """HomeWorld tcues: a tool on an overlay thing. The overlay answers with a receipt (never the cause) and the THOR
 toggles to perform; the cues are redrawn on the next frame."""
        rec, fx = self.fault.apply(name, args)
        row.update(device_id=args.get("device_id"), overlay_ok=bool(rec.get("ok", True)) and "reason" not in rec)
        for e in fx:
            await self.aw.call("act", e["op"], e["object_id"])
        if fx or name in ("plug_in", "unplug"):
            await self.aw.call("set_overlay", self.fault.items())
        if fx:
            row["changed"] = True
            self._scene_t = self.now()  # silence policy: the room changed (for the user's silence clock)
            self.rec.write("world_events", {"t": round(self.now(), 3), "device_id": args.get("device_id"), "field": "lit", "old": None,
                                            "new": self.fault.things[str(args.get("device_id"))].lit, "source": "assistant", "call_id": row["call_id"],
                                            "ask": self.current_ask})
        return rec, row, None

    def _ask_station_released(self) -> bool:
        """the current ask's station has been released (the user walked on), so a change now is
 made between asks and off its station."""
        if not self.current_ask:
            return False
        st = next((k for k, v in (getattr(self, "station_info", None) or {}).items() if isinstance(v, dict) and v.get("ask") == self.current_ask), None)
        return bool(st and st in getattr(self, "released", set()))

    def _zoom_aim(self, target: Any) -> Optional[tuple]:
        """(yaw, horizon, fov, label) aimed at a device id or a frame region [x0, y0, x1, y1] in 0 to 1."""
        cam, p = self.cam(), self.pose
        if isinstance(target, str):
            d = self.dev(target)
            o = self._obj(target) if d else {}
            c = o.get("center")
            if not c:
                return None
            yaw, hz = aim({"x": cam["x"], "z": cam["z"]}, c, cam["y"])
            return yaw, hz, self.settings.zoom_fov_deg, f"device {target}"
        if isinstance(target, (list, tuple)) and len(target) == 4:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in target)
            if x1 <= x0 or y1 <= y0:
                return None
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            tv = math.tan(math.radians(self.vfov / 2))
            th = tv * self.settings.width / self.settings.height
            dyaw = math.degrees(math.atan((cx - 0.5) * 2 * th))
            dhz = math.degrees(math.atan((cy - 0.5) * 2 * tv))
            frac = max(y1 - y0, (x1 - x0) * self.settings.height / self.settings.width)
            fov = max(8.0, min(self.vfov, 2 * math.degrees(math.atan(frac * tv))))
            return (p.yaw + dyaw) % 360, p.horizon + dhz, fov, f"region {[round(v, 3) for v in (x0, y0, x1, y1)]}"
        return None

    async def _zoom(self, args: dict, row: dict) -> tuple:
        """A region of the latest picture, magnified (prompt 45 item 3: magnification only, never aimed at a
 device the harness located). ``target`` as an array is accepted as the region too."""
        target = args.get("region", args.get("target"))
        if isinstance(target, str) and target.strip().startswith("["):
            try:
                target = json.loads(target)
            except ValueError:
                pass
        a = self._zoom_aim(target) if isinstance(target, (list, tuple)) else None
        if a is None:
            return {"error": "region must be [x0, y0, x1, y1], fractions of the latest picture from the top left"}, row, None
        yaw, hz, fov, label = a
        src = self.__dict__.get("call_frame", {}).get(row.get("call_id")) if getattr(self.settings, "zoom_source", "optical") == "archived_crop" else None
        if getattr(self.settings, "zoom_source", "optical") == "archived_crop":
            if src is not None:  # H15: the region of the frame the assistant last received, its own pixels
                return await self._zoom_archived(target, src, fov, label, row)
            row["zoom_source_fallback"] = "no video frame sent before the call"
        self.n_tool_img += 1
        path, rr, data = await self.render("z", self.n_tool_img, fov=fov, yaw=yaw, horizon=hz)
        mode = "optical" if rr.get("fov_applied") else "crop_fallback"
        if mode == "crop_fallback":
            data = await asyncio.to_thread(_crop_zoom, path, self.settings.width, self.settings.height, fov / self.vfov,
                                           self._project_aim(yaw, hz))
        row.update(zoom_mode=mode, fov=round(fov, 2), target=label)
        return {"target": label, "fov_deg": round(fov, 1), "zoom_mode": mode, "note": "the close-up image is attached"}, row, (path, data)

    async def _zoom_archived(self, region: Any, src: tuple, fov: float, label: str, row: dict) -> tuple:
        """H15: an exact crop of the archived video frame ``src`` (t_sent, n, path, pose), the newest the
 assistant had received when it called zoom, at that frame's own pixels (no re-render, no rescaling), saved as
 PNG so the crop adds no compression of its own. The reply keeps the optical zoom's keys."""
        t_sent, n, fpath, pose = src
        self.n_tool_img += 1
        out = self.rec.root / "frames" / f"z{self.n_tool_img:04d}.png"
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in region)
        data, box, size = await asyncio.to_thread(_crop_archived, Path(fpath), (x0, y0, x1, y1), out)
        call_t = self.__dict__.get("call_t", {}).get(row.get("call_id"))
        row.update(zoom_mode="archived_crop", fov=round(fov, 2), target=label, source_frame=self._rel(Path(fpath)), source_frame_n=n,
                   call_t=round(call_t, 3) if call_t is not None else None,
                   source_frame_t=round(t_sent, 3), source_frame_age_s=round(self.now() - t_sent, 3), crop_px=list(box), crop_size=list(size),
                   source_pose=pose)
        return {"target": label, "fov_deg": round(fov, 1), "zoom_mode": "archived_crop", "note": "the close-up image is attached"}, row, (out, data)

    def _project_aim(self, yaw: float, hz: float) -> tuple:
        cam = self.cam()
        f = 5.0
        pt = {"x": cam["x"] + f * math.sin(math.radians(yaw)) * math.cos(math.radians(hz)), "y": cam["y"] - f * math.sin(math.radians(hz)),
              "z": cam["z"] + f * math.cos(math.radians(yaw)) * math.cos(math.radians(hz))}
        uvd = project_fov(cam, self.pose.yaw, self.pose.horizon, pt, self.settings.width, self.settings.height, self.vfov)
        return (uvd[0], uvd[1]) if uvd else (0.5, 0.5)

    async def _run_tools(self, batch: ToolCallBatch, spoke: str = "") -> None:
        responses, rows = [], []
        imgs: list = []  # (response, path, data) of every image attached to a reply
        state_tool = False
        capped = False
        for c in batch.calls:
            verdict = self.tool_caps.admit(c["name"], self.now())  # once per agent tool call, before it runs
            if verdict == END:  # the overall cap: not run, the call ends as at max_call_s
                self.stop("tool_cap")
                capped = True
                break
            counted = self._count_call(c)  # every call is counted (calls per request, identical repeats)
            try:
                if verdict == REFUSE:  # the per-tool cap: not run, a receipt, the call goes on
                    res, row, img = ({"error": refusal_text(c["name"], self.tool_caps.limits.limit_for(c["name"]))},
                                     {"t": round(self.now(), 3), "call_id": c["id"], "name": c["name"], "args": c.get("args") or {},
                                      "ask": self.current_ask, "changed": False, "refused": True}, None)
                else:
                    res, row, img = await self._exec(c)
            except Exception as e:  # a world failure is an error result, never a crash
                res, row, img = {"error": f"device service failed: {type(e).__name__}"}, {"call_id": c["id"], "name": c["name"],
                                                                                          "exception": repr(e)[:300]}, None
            row.update(counted)
            r: dict = {"id": c["id"], "name": c["name"], "result": res}
            if img is not None:
                path, data = img
                r["parts"] = [_image_part(data, self.settings.tool_image_part_resolution)]
                imgs.append((r, path, data))
                self.sent("tool_reply_image", f"{c['name']} close-up", self._rel(path), call_id=c["id"])
            if c["name"] in ("set_power", "set_open", "get_device_state"):
                state_tool = True
            responses.append(r)
            rows.append(row)
        if capped:  # the call ended at the overall cap: no replies go out; the calls that ran before it are kept in the record
            for r, row in zip(responses, rows):
                row["result"] = {k: v for k, v in r["result"].items() if k != "camera_readout"}
                row["image"] = False
                self.rec.write("tool_calls", row)
                self.tool_rows.append(row)
            return
        # the frame after the change: on the batch's last set_power, set_open or get_device_state reply; a batch without
        # those (list_devices alone) gets one on its last reply unless a zoom image already rides in it
        STATE = ("set_power", "set_open", "get_device_state")
        tgt = next((r for r in reversed(responses) if r["name"] in STATE and not r.get("parts")), None)
        if tgt is None and responses and not any(r.get("parts") for r in responses):
            tgt = responses[-1]
        try:  # an image or read-out failure is logged; the replies still go out
            if self.settings.frame_in_tool_reply and tgt is not None:
                self.n_tool_img += 1
                path, rr, data = await self.render("t", self.n_tool_img)
                tgt["parts"] = [_image_part(data, self.settings.tool_image_part_resolution)]
                imgs.append((tgt, path, data))
                self.sent("tool_reply_image", f"frame after {tgt['name']}", self._rel(path), call_id=tgt["id"], sha256=rr.get("sha256"),
                          state_tool=state_tool)
            if self.settings.screen_text:
                text, vrows = await self.readout_text()
                for r in responses:
                    if "error" not in r["result"]:
                        r["result"] = dict(r["result"], camera_readout=text)
                self.sent("readout", "read-out in tool reply", None, text=text, in_tool_reply=True)
        except Exception as e:
            self.ev("tool_reply_extras_failed", error=repr(e)[:300])
        if self.stop_event.is_set():
            return
        # a read-only batch whose calling generation already asked the user a question is
        # answered SILENT (added to the context, no new generation): the reply's own turn repeated that question word
        # for word in hw2_S4_live1 (29.4 and 34.3 s, 46.3 and 50.6 s). Any other batch keeps WHEN_IDLE.
        silent = bool(getattr(self.settings, "silent_readonly_after_question", False) and _asks_question(spoke)
                      and all(c["name"] in READ_ONLY_TOOLS for c in batch.calls))
        for r in responses:
            r["scheduling"] = "SILENT" if silent else "WHEN_IDLE"
        try:
            t = await self.session.send_tool_responses(responses)
        except ConnectionError as e:
            self.ev("tool_response_failed", error=str(e)[:200])
            return
        if not all(c["name"] in READ_ONLY_TOOLS for c in batch.calls):  # round 2: a read-only batch changes nothing
            self.kick_frame()  # latency: the room after the tool, to the bridge, now
        for r, row in zip(responses, rows):
            self.pending_calls.pop(r["id"], None)
            row["t_reply"] = round(t, 3)
            row["result"] = {k: v for k, v in r["result"].items() if k != "camera_readout"}
            row["image"] = bool(r.get("parts"))
            row["scheduling"] = r["scheduling"]
            row["spoke_before_call"] = spoke[:240] or None
            self.rec.write("tool_calls", row)
            self.tool_rows.append(row)
            self.sent("tool_reply", f"{r['name']} -> {json.dumps(row['result'])[:160]}", None, call_id=r["id"], image=bool(r.get("parts")))
        self._log_images_as_frames()
        self.last_tool_reply_t = t
        if silent:  # no generation will answer it: nothing is owed beyond what was owed before
            self.n_silent_replies += 1
            self.ev("tool_reply_silent", call_ids=[r["id"] for r in responses], spoke=spoke[:240])
        else:
            self.reply_owed = (t, "tool")
        self.last_activity_t = max(self.last_activity_t, t)
        await self._tool_images_in_context(imgs)

    def _count_call(self, c: dict) -> dict:
        """no tool call cap. The call counted in its request (``user_turns`` lines heard so far): its
 place in the request, whether the same tool with the same arguments came earlier in it, and the length of the
 run of identical consecutive calls it ends. Logged on its ``tool_calls.jsonl`` row; ``outcome.json`` sums them."""
        sig = str(c.get("name")) + " " + json.dumps(c.get("args") or {}, sort_keys=True, default=repr)
        k = self.user_turns
        tc = self.turn_calls.setdefault(k, {"turn": k, "calls": 0, "repeated": 0, "identical_run_max": 0, "_sigs": set(), "_last": None, "_run": 0})
        repeat = sig in tc["_sigs"]
        tc["_sigs"].add(sig)
        tc["calls"] += 1
        tc["repeated"] += 1 if repeat else 0
        tc["_run"] = tc["_run"] + 1 if sig == tc["_last"] else 1
        tc["_last"] = sig
        tc["identical_run_max"] = max(tc["identical_run_max"], tc["_run"])
        return {"turn": k, "n_in_turn": tc["calls"], "repeat_in_turn": repeat, "identical_run": tc["_run"]}

    def _call_counts(self) -> dict:
        """the calls per request, the identical repeats and the longest identical run, for outcome.json
 (counts only, no threshold)."""
        per = [{k: v for k, v in tc.items() if not k.startswith("_")} for _, tc in sorted(self.turn_calls.items())]
        return {"tool_calls_per_turn": per, "tool_calls_per_turn_max": max((x["calls"] for x in per), default=0),
                "tool_calls_repeated": sum(x["repeated"] for x in per),
                "identical_run_max": max((x["identical_run_max"] for x in per), default=0)}

    async def _tool_images_in_context(self, imgs: list) -> None:
        """an image inside a functionResponse costs 66 image tokens (the hw2 video calls'
 ``usage.jsonl``: +66 after every tool reply image; the low detail rate). With ``tool_image_in_context: after``
 each such image (frame after the change, zoom close-up) also goes in as a clientContent image with
 turnComplete false right after the tool response, where it is kept at the call's media resolution. SheetsWorld
 a11y probe: a turnComplete false push never cuts or starts a turn, also with calls pending, but joins the
 context with the user's next turn, so the reply to the tool call itself still sees the 66 token part."""
        if getattr(self.settings, "tool_image_in_context", "off") != "after":
            # X8 groundwork: zoom_delivery tool_reply_and_context sends the zoom close-ups (only) this way too
            imgs = [x for x in imgs if x[0].get("name") == "zoom"] if getattr(self.settings, "zoom_delivery", "tool_reply") == "tool_reply_and_context" else []
        if not imgs or self.stop_event.is_set():
            return
        parts: list = []
        for r, path, data in imgs:
            parts += [{"text": f"Camera picture from the {r['name']} reply, full detail."}, _image_part(data)]
        try:
            t = await self.session.send_context(parts)
            self._log_images_as_frames()
        except Exception as e:
            self.ev("tool_image_in_context_failed", error=repr(e)[:200])
            return
        for r, path, data in imgs:
            self.n_tool_ctx_img += 1
            self.rec.write("sent", {"t": round(t, 3), "kind": "tool_image_in_context", "summary": f"{r['name']} reply image as clientContent",
                                    "path": self._rel(path), "call_id": r["id"]})

    # ------------------------------------------------------------------ the user
    def user_view(self, now: float, frame_path: Optional[str] = None) -> dict:
        p = self.pose
        return {"t": round(now, 3), "station": None if p.walking else p.label, "walking": p.walking, "frame_path": frame_path,
                # (smoke_qwen16st_1): when she really reached this station, so her dwell counts from then and
                # not from the first turn her plot happens to be asked about it
                "arrived_t": None if p.walking else (getattr(self, "arrived", None) or {}).get(p.label),
                "transcript": list(self.transcript), "assistant_last": self.assistant_last, "assistant_last_t": self.assistant_last_t,
                "asks_done": sorted(a for a, r in self.asks.items() if r.get("done")), "reply_owed": self.reply_owed is not None,
                "assistant_silent_s": round(now - max(self.last_activity_t, self.session.play_end), 2),
                "assistant_idle_s": round(max(0.0, now - max(self.last_activity_t, self.session.play_end)), 2),
                "assistant_speaking": now < self.session.play_end or self.gen_open, "tools_pending": len(self.pending_calls),
                "in_view": [r["id"] for r in self.last_rows], "devices_state": {d["id"]: self._seen_state(d) for d in self.devices},
                "side_notes": list(getattr(self, "side_notes", None) or []),
                **self._silence_view(), **self._acts_view(p), **self._accept_view()}

    def _silence_view(self) -> dict:
        """silence policy: what the user's silence clock needs beyond speech: when a tool was last called or
 answered, and when the room last changed (a device, the user's own fix or action, a card in the user's glasses)."""
        tools = [x for x in list((self.__dict__.get("call_t") or {}).values()) + [self.last_tool_reply_t] if x is not None]
        scene = [x for x in [self.__dict__.get("_scene_t")] if x is not None]
        tcues = self.__dict__.get("task_cues")
        if tcues is not None:
            scene += [float(c["t"]) for c in getattr(tcues, "cards", None) or [] if c.get("t") is not None]
        return {"last_tool_t": round(max(tools), 3) if tools else None, "scene_changed_t": round(max(scene), 3) if scene else None}

    def _silence_ready(self, now: float) -> bool:
        """silence policy: a silence note is due while the runtime would otherwise hold the user (an owed
 reply not yet late, a tool call open): ask the user, so the note reaches the user's decision. Never over the assistant's audio,
 inside the user's own gap, before the opening or while a duplex backchannel holds."""
        peek = getattr(self.user_sim, "silence_peek", None)
        if peek is None or self.gen_open or now < self.session.play_end or now < self._self_gap_until() or self._opening_held(now):
            return False
        if self.__dict__.get("duplex") is not None and self.duplex.holds(now):
            return False
        return peek(self.user_view(now, self.latest_frame_path)) == _silence.NOTE

    def _flush_silence(self) -> None:
        """silence policy: each new note or nudge of the user's clock as an events row."""
        rows = getattr(self.user_sim, "silence_rows", None)
        if rows is None:
            return
        rows = rows()
        n = self.__dict__.get("_silence_n", 0)
        for r in rows[n:]:
            self.ev(r["kind"], **{k: v for k, v in r.items() if k != "kind"})  # its own time, not the write time
        self._silence_n = max(n, len(rows))

    def silence_record(self) -> dict:
        """silence policy: the settings, counts and events for setup.json, outcome.json and
 silence.json (a scripted user has no clock: settings only)."""
        rec = getattr(self.user_sim, "silence_record", None)
        return rec() if rec is not None else {**_silence.record_fields("homeworld"), "notes": 0, "nudges": 0, "events": [],
                                              "user": "scripted, no silence rule"}

    def _accept_view(self) -> dict:
        """H2: the call settings' user_accept_offer, for her plot (absent when off, so old views are unchanged)."""
        acc = getattr(self.settings, "user_accept_offer", "off")
        return {"accept_offer": acc} if acc and acc != "off" else {}

    def _acts_view(self, p: Any) -> dict:
        """(task agent's contract item 6): the acts the user has done, the station she walks to, the state of
 the scene objects she can change herself."""
        out: dict = {"acts_done": sorted(self.__dict__.get("_user_acts_applied", set()))}
        if p is not None and p.walking and self.walk is not None:
            lab = str(p.label or "")
            nxt = lab.split("->", 1)[1] if "->" in lab else (lab.split(":", 1)[1] if lab.startswith("turn:") else None)
            out["walking_to"] = nxt
        else:
            out["walking_to"] = None
        st: dict = {}
        for oid, _op in self._user_action_targets() if getattr(self, "user_actions", None) else []:
            o = next((x for x in self.objects if x["objectId"] == oid), {})
            st[oid] = {"open": bool(o.get("isOpen")), "on": bool(o.get("isToggled"))}
        out["objects_state"] = st
        if getattr(self.settings, "brisk", False):  # pacing: walk and talk at once
            out.update(self._brisk_view(p))
        return out

    def _brisk_view(self, p: Any) -> dict:
        """pacing: ``pacing``; on a leg, ``arrive_in_s`` (path time to the next station's dwell) and
 ``walk_ready_for`` (that station's id once arrival is within ``brisk_walk_lead_s`` and its target, the station's
 ``face`` device or ``face_object``, projects inside the middle of the frame), so her next ask can start on the way
 with the thing she means in view."""
        out: dict = {"pacing": "brisk", "brisk_hold_s": None, "arrive_in_s": None, "walk_ready_for": None, "walk_target_uv": None,
                     "join_reaction_p": float(self.settings.brisk_join_reaction_p)}
        if p is not None and not p.walking and p.label:
            out["brisk_hold_s"] = self._station_draw(str(p.label))["hold"]
        if p is None or not p.walking or self.walk is None or self.pclock is None:
            return out
        lab = str(p.label or "")
        nxt = lab.split("->", 1)[1] if "->" in lab else (lab.split(":", 1)[1] if lab.startswith("turn:") else None)
        if not nxt:
            return out
        try:
            arrive_in = max(0.0, self.walk.station_window(nxt)[0] - self.pclock.t_path)
        except KeyError:
            return out
        out["arrive_in_s"] = round(arrive_in, 2)
        uv = self._station_target_uv(nxt)
        out["walk_target_uv"] = [round(uv[0], 3), round(uv[1], 3)] if uv else None
        if uv is not None and arrive_in <= self._station_draw(nxt)["lead"] and _framed(uv, float(self.settings.brisk_frame_box)):
            first = self.__dict__.setdefault("_first_framed", {}).setdefault(nxt, self.now())
            if self.now() - first >= self._station_draw(nxt)["look"]:  # look, then ask (egocentric study: look to ask)
                out["walk_ready_for"] = nxt
        return out

    def _station_draw(self, sid: str) -> dict:
        """pacing: the walk lead and the hold after a change for one station (seeded, per station)."""
        return self._pace_draw("station", sid, lambda r: {"lead": draw_s(self.settings.brisk_walk_lead_s, r),
                                                          "look": draw_s(self.settings.brisk_look_to_ask_s, r),
                                                          "hold": draw_s(self.settings.brisk_hold_s, r)})

    def _station_target_uv(self, sid: str) -> Optional[tuple]:
        """pacing: where the station's target projects in the current frame (u, v), or None."""
        from homeworld.sim.geometry import project

        st = next((s for s in (self.task or {}).get("stations") or [] if isinstance(s, dict) and s.get("id") == sid), None)
        if st is None:
            return None
        oid = None
        if st.get("face"):
            d = next((d for d in self.devices if d.get("id") == st["face"]), None)
            oid = (d or {}).get("object_id") or (d or {}).get("objectId")
        elif st.get("face_object"):
            oid = ((self.task or {}).get("objects") or {}).get(st["face_object"], st["face_object"])
        if not oid:
            return None  # a station with no target (the wrap-up): its asks keep their own rules
        o = next((x for x in self.objects if x.get("objectId") == oid), None)
        if o is None:
            return None
        uvd = project(self.cam(), self.pose.yaw, self.pose.horizon, o.get("center") or o.get("position"), self.settings.width,
                      self.settings.height, self.vfov)
        if uvd is None or uvd[2] >= 8.0:
            return None
        return uvd[0], uvd[1]

    async def _ask_user(self, view: dict) -> Optional[dict]:
        fn = self.user_sim.next_line
        if inspect.iscoroutinefunction(fn):
            return await fn(view)
        return await asyncio.to_thread(fn, view)

    async def _before_audio(self, dur: float) -> bool:
        """Right before the user's audio: one clientContent with the current frame (frame_in_context) and the read-out
 (screen_text)."""
        if self.stop_event.is_set():
            return False
        if self.glance is not None if "glance" in self.__dict__ else False:  # H1 remainder: the head turns back first
            t0 = self.now()
            while self.glance is not None and self.now() - t0 < 0.6 and not self.stop_event.is_set():
                await self.clock.sleep(0.05)
            self.ev("glance_wait", s=round(self.now() - t0, 3))
        parts, kinds = [], []
        if self.settings.screen_text:
            if self.pending_calls:
                self.readout_skipped += 1
                self.ev("readout_skipped", reason="tool call pending")
            elif self.readouts_this_turn == 0:
                text, rows = await self.readout_text()
                parts.append({"text": text})
                kinds.append(("readout", text))
                self.readouts_this_turn += 1
        if self.settings.frame_in_context:
            if self.pending_calls:
                self.ev("frame_in_context_skipped", reason="tool call pending")
            elif self._fresh_video_frame() is not None:  # pacing: no render wait before her audio
                self.n_ctx += 1
                data = self._fresh_video_frame()
                path = self.rec.root / "frames" / f"c{self.n_ctx:04d}.jpg"  # the same name a render would give it
                await asyncio.to_thread(path.write_bytes, data)
                parts.append(_image_part(data))
                kinds.append(("frame_in_context", self._rel(path)))
            else:
                self.n_ctx += 1
                path, rr, data = await self.render("c", self.n_ctx)
                parts.append(_image_part(data))
                kinds.append(("frame_in_context", self._rel(path)))
        if parts:
            await self.session.send_context(parts)
            self._log_images_as_frames()
            for k, v in kinds:
                if k == "readout":
                    self.sent("readout", "read-out before the user's turn", None, text=v, user_turn=self.user_turns + 1)
                else:
                    self.sent("frame_in_context", "current frame before the user's turn", v, user_turn=self.user_turns + 1)
        return True

    def _fresh_video_frame(self) -> Optional[bytes]:
        """pacing: the newest video frame when brisk and it was rendered under ``FRESH_FRAME_S`` ago, after
 the newest tool reply (so a change the assistant made is in it); else None and the context frame is rendered."""
        if not getattr(self.settings, "brisk", False):
            return None
        lf = self.__dict__.get("_latest_frame")
        if lf is None:
            return None
        t, data = lf
        if getattr(self.settings, "brisk_context_frame", "fresh_or_render") == "newest":  # H1 remainder: never a render
            return data
        if self.now() - t > FRESH_FRAME_S or (self.last_tool_reply_t is not None and t < self.last_tool_reply_t):
            return None
        return data

    async def user_task(self) -> None:
        """Ask the user every ``user_poll_s`` while her turn is due (her plot returns None at once until something is owed;
 prompt_build.md section 5). Her view uses the newest camera frame (the video's, or without video her own 1 fps frames)
 and the devices in it by projection from cached metadata, so a poll costs no world call."""
        while not self.stop_event.is_set():
            await self.clock.sleep(self.cfg.user_poll_s)
            now = self.now()
            if self.user_speaking or self.closing_t is not None or self.pose is None:
                continue
            idle, overdue = self.user_may_speak(now), self.reply_overdue(now)
            early = not (idle or overdue) and self._early_draft_ready()  # H1 remainder: draft from the first words
            draft = not (idle or overdue) and (early or self._predraft_ready() or self._closed_draft_ready(now))
            # silence policy: a silence note due while the user is otherwise held still reaches the user's decision
            silence = not (idle or overdue or draft) and self._silence_ready(now)
            if not (idle or overdue or draft or silence):
                continue
            if not draft and not silence:
                self._mark_done(now, overdue=overdue and not idle)
            self.last_rows = self._rows_cached()
            if draft and self._discardable():  # H1 remainder: drafts on a copy, redrafted at once when the words change
                await self._concurrent_draft()
                continue
            self.user_busy = True
            try:
                if draft:  # write her line while the assistant's last audio still plays
                    self.drafted_gen_t0 = self.gen_start_t
                    view = self._draft_view(now)
                else:
                    view = self.user_view(self.now(), self.latest_frame_path)
                    if silence:
                        view["silence_poll"] = True  # silence policy: the note alone, no plot line
                line = await self._ask_user(view)
                self.user_failures = 0
                self._flush_silence()  # silence policy
            except Exception as e:  # her model or plot failed: logged, retried, the call ends after 3 in a row
                self.user_failures += 1
                self.ev("user_failed", error=repr(e)[:300], n=self.user_failures)
                if self.user_failures >= 3:
                    self.stop("user_failed")
                await self.clock.sleep(1.0)
                continue
            finally:
                self.user_busy = False
            if draft and not line and getattr(self.settings, "brisk", False):
                # pacing: nothing owed yet as of the planned start; draft again shortly (a cheap plot call)
                self.drafted_gen_t0, self._drafted_closed_t0, self._redraft_t = None, None, self.now() + 0.25
            if not line or not line.get("text") or self.stop_event.is_set():
                continue
            if draft:
                stale = await self._wait_after_draft(view)
                if self.stop_event.is_set():
                    break
                self.ev("user_predraft", t_draft=view["t_draft"], t_planned=view["t"], waited_s=round(self.now() - view["t_draft"], 3), stale=stale)
            await self._say_decided(line, view, draft)

    async def _say_decided(self, line: dict, view: dict, draft: bool) -> None:
        extra = {k: view.get(k) for k in ("walking", "arrive_in_s", "walk_ready_for", "walk_target_uv")} if view.get("pacing") == "brisk" else {}
        if extra:
            extra["gap_s"] = round(self._user_gap(), 3)
        self.ev("user_decision", line=line.get("text"), line_kind=line.get("kind"), ask=line.get("ask"), frame=self.latest_frame_path,
                predraft=draft, **extra)  # pacing: where her ask's target was when she decided
        await self.user_say(line)

    async def _concurrent_draft(self) -> None:
        """H1 remainder (call setting user_draft_early): her line is written on a copy of her state (``user_sim.draft``),
 from the assistant's words so far. When the words change before the line is spoken, a new draft starts at once
 from the new words (at most ``user_redraft_max`` a generation; an older draft still running is left to finish and
 dropped), so her model's latency runs alongside the assistant's speech instead of after it. The newest draft that
 still fits when the assistant goes quiet is committed (``user_sim.commit``) and spoken."""
        loop = asyncio.get_running_loop()
        jobs: list = []

        def start() -> None:
            v = self._draft_view(self.now())
            v["draft_gen_t0"], v["draft_open"] = self.gen_start_t, self.gen_open
            self.drafted_gen_t0 = self.gen_start_t
            if self.gen_open:
                self._early_key = (self.gen_start_t, v["assistant_last"])
            jobs.append((v, loop.create_task(asyncio.to_thread(self.user_sim.draft, v))))

        def drop(v: dict, why: str, line: Any = None) -> None:
            g0 = v.get("draft_gen_t0")
            self.user_redrafts += 1
            self._redraft_count[g0] = self._redraft_count.get(g0, 0) + 1
            self.drafted_gen_t0, self._drafted_closed_t0 = None, None
            self.ev("user_redraft", t_draft=v["t_draft"], gen_t0=g0, why=why, n=self._redraft_count[g0], line=(line or {}).get("text"))

        self.user_busy = True
        start()
        try:
            while not self.stop_event.is_set():
                v, task = jobs[-1]
                why = self._draft_stale(v)
                if why is not None:
                    drop(v, why)
                    if self._early_draft_ready(busy_ok=True):
                        start()
                        continue
                    return  # drafted again by the next poll (generation end, or the line after it)
                if task.done():
                    break
                await self.clock.sleep(0.05)
            if self.stop_event.is_set():
                return
            try:
                line, copy_ = task.result()
                self.user_failures = 0
            except Exception as e:  # her model or plot failed: logged, retried, the call ends after 3 in a row
                self.user_failures += 1
                self.ev("user_failed", error=repr(e)[:300], n=self.user_failures)
                if self.user_failures >= 3:
                    self.stop("user_failed")
                return
        finally:
            self.user_busy = False
        if not line or not line.get("text"):
            if getattr(self.settings, "brisk", False):  # nothing owed as of the planned start: draft again shortly
                self.drafted_gen_t0, self._drafted_closed_t0, self._redraft_t = None, None, self.now() + 0.25
            if not v.get("draft_open"):
                self.user_sim.commit(copy_)  # her plot's view of a closed line is real (as the drafts)
            return
        self._line_pending = True  # no head glance while a line waits to be spoken
        stale = await self._wait_after_draft(v, discard=True)
        if self.stop_event.is_set():
            return
        if stale == "discard":
            self._line_pending = False
            await asyncio.to_thread(self.user_sim.discard, copy_, self.__dict__.get("_stale_why", ""))
            drop(v, self.__dict__.get("_stale_why", ""), line)
            return
        self.user_sim.commit(copy_)
        self.ev("user_predraft", t_draft=v["t_draft"], t_planned=v["t"], waited_s=round(self.now() - v["t_draft"], 3), stale=stale,
                early=bool(v.get("draft_open")), drafts=len(jobs))
        await self._say_decided(line, v, True)

    def _discardable(self) -> bool:
        """H1 remainder: drafts may be thrown away (the call setting user_draft_early, and a user simulator that can snapshot)."""
        return bool(getattr(self.settings, "user_draft_early", False) and hasattr(self.user_sim, "draft") and hasattr(self.user_sim, "commit"))

    def _early_draft_ready(self, busy_ok: bool = False) -> bool:
        """H1 remainder: the assistant's generation is open and has words (no tool call, not interrupted, settles
 what is owed): draft her line now from the words so far, so her model's latency (2.8 s median in hw21) runs while
 the assistant still speaks. Again when the words change, at most ``user_redraft_max`` times a generation."""
        if not self._discardable() or (self.user_busy and not busy_ok) or self.user_speaking:
            return False
        if self.now() < self.__dict__.get("_redraft_t", 0.0):
            return False
        if not self.gen_open or self.gen_tools or self.gen_interrupted or self.pending_calls or self.gen_start_t is None:
            return False
        text = "".join(self.gen_text).strip()
        if not text or self._early_key == (round(self.gen_start_t, 3), text) or self._early_key == (self.gen_start_t, text):
            return False
        if self._redraft_count.get(self.gen_start_t, 0) >= int(getattr(self.settings, "user_redraft_max", 3)):
            return False  # enough redrafts: wait for the generation to finish (the and drafts)
        return self.reply_owed is None or self.gen_start_t >= self.reply_owed[0] - 1e-6

    def _draft_stale(self, view: dict) -> Optional[str]:
        """H1 remainder: why a draft no longer fits what the assistant said, or None. The draft was written from
 ``view["assistant_last"]`` of the generation that started at ``view["draft_gen_t0"]``."""
        g0, said = view.get("draft_gen_t0"), view.get("assistant_last") or ""
        if self.pending_calls:
            return "tool call"
        if self.gen_open:
            if self.gen_start_t != g0:
                return "a newer generation"
            if self.gen_tools or self.gen_interrupted:
                return "tool call" if self.gen_tools else "interrupted"
            now_text = "".join(self.gen_text).strip()
            return None if now_text == said else "words changed"
        last = next((r for r in reversed(self.transcript) if r.get("speaker") == "assistant"), None)
        if last is None:
            return None
        if g0 is not None and last["t0"] > round(g0, 3) + 1e-6:
            return "a newer generation"
        if (last.get("text") or "").strip() != said.strip():
            return "words changed"
        return None

    def _predraft_ready(self) -> bool:
        """the assistant's generation has finished generating (generationComplete), called
 no tool, was not interrupted and settles what was owed; only its audio is still playing. Once per generation."""
        if not getattr(self.settings, "user_predraft", False) or self.user_busy or self.user_speaking:
            return False
        if self.now() < self.__dict__.get("_redraft_t", 0.0):  # pacing: a retry after an empty draft
            return False
        if not (self.gen_open and self.gen_complete) or self.gen_tools or self.gen_interrupted or self.pending_calls:
            return False
        if self.gen_start_t is None or self.drafted_gen_t0 == self.gen_start_t or not "".join(self.gen_text).strip():
            return False
        return self.reply_owed is None or self.gen_start_t >= self.reply_owed[0] - 1e-6

    def _closed_draft_ready(self, now: float) -> bool:
        """pacing: the assistant's generation has closed (turnComplete, nothing owed or pending) but its audio
 still plays: write her line now, once per closed line, and speak it the gap after the audio ends. The draft
 above only fires between generationComplete and turnComplete, which arrive together on the wire (5 drafts in
 hw21_S1_1)."""
        if not getattr(self.settings, "brisk", False) or not getattr(self.settings, "user_predraft", False):
            return False
        if self.user_busy or self.user_speaking or self.gen_open or self.pending_calls or self.reply_owed is not None:
            return False
        if now < self.__dict__.get("_redraft_t", 0.0) or not self.transcript or self.transcript[-1].get("speaker") != "assistant":
            return False
        return self.__dict__.get("_drafted_closed_t0") != self.transcript[-1]["t0"]

    def _draft_view(self, now: float) -> dict:
        """The user's view as it will be when she speaks: the generation's words as the assistant's last line, the assistant
 quiet for the usual gap, ``t`` the planned start (end of its audio plus the gap)."""
        text = "".join(self.gen_text).strip()
        gap = self._user_gap()  # pacing
        t_plan = max(max(now, self.session.play_end, self.last_activity_t) + gap, self._self_gap_until())
        v = self.user_view(now, self.latest_frame_path)
        if not self.gen_open and self.transcript:  # pacing: a closed generation is already in the transcript
            self._drafted_closed_t0 = self.transcript[-1]["t0"]
            v.update(t=round(t_plan, 3), t_draft=round(now, 3), reply_owed=False, assistant_speaking=False, assistant_silent_s=gap,
                     assistant_idle_s=gap, tools_pending=0)
            return v
        row = {"t0": round(self.gen_start_t, 3), "t1": round(max(self.session.play_end, now), 3), "speaker": "assistant", "text": text,
               "interrupted": False, "ask": self.current_ask}
        v.update(t=round(t_plan, 3), t_draft=round(now, 3), transcript=list(self.transcript) + [row], assistant_last=text,
                 assistant_last_t=row["t0"], reply_owed=False, assistant_speaking=False, assistant_silent_s=gap, assistant_idle_s=gap,
                 tools_pending=0)
        return v

    async def _wait_after_draft(self, view: dict, discard: bool = False) -> Any:
        """Hold a drafted line until the assistant is idle (its audio played, the gap passed). True when the assistant
 said or did more in the meantime (the line is spoken anyway: her plot has already counted it). H1
 remainder: with ``discard`` (the call setting user_draft_early) a draft whose words no longer fit returns "discard"
 at once, so it is drafted again from the new words."""
        n0 = len(self.transcript)
        while not self.stop_event.is_set():
            now = self.now()
            if discard:
                why = self._draft_stale(view)
                if why is not None:
                    self._stale_why = why
                    return "discard"
            if self.user_may_speak(now) or self.reply_overdue(now):
                break
            await self.clock.sleep(self.cfg.user_poll_s / 2)
        self._mark_done(self.now())
        new = self.transcript[n0:]
        return bool(len(new) > 1 or (new and new[0].get("text") != view["assistant_last"]) or self.tool_rows and self.tool_rows[-1]["t"] > view["t_draft"])

    def _rows_cached(self) -> list:
        """Devices in the frame now, by projection from the cached metadata (positions do not move; ``visible`` and
 ``distance`` are dropped because they belong to an older pose)."""
        objs = [dict(o, visible=None, distance=None) for o in self.objects]
        return view_rows(self.devices, objs, self.cam(), self.pose.yaw, self.pose.horizon, width=self.settings.width,
                         height=self.settings.height, vfov_deg=self.vfov)

    def _mark_done(self, now: float, overdue: bool = False) -> None:
        a = self.asks.get(self.current_ask or "")
        if a is not None and not a.get("done") and (overdue or self.assistant_idle(now)):
            a["done"] = round(now, 3)
            if overdue:
                a["no_reply"] = True

    async def user_say(self, line: dict) -> None:
        text = line["text"]
        if text and not line.get("action") and _FILLER_ONLY.match(str(text).strip()):  # Computer use's rule: a bare filler line is silence
            self.ev("filler_line_dropped", text=text)
            return
        self.user_speaking = True
        self.readouts_this_turn = 0
        started: dict = {}

        # her own action (the line's ``action``, else her ask's ``user_action``), once per ask
        act = line.get("action") or (getattr(self, "user_actions", None) or {}).get(line.get("ask") or "")
        done_acts = self.__dict__.setdefault("_user_actions_done", set())
        act_key = line.get("ask") or text
        loop = asyncio.get_running_loop()
        if act and not str(text or "").strip():
            if act_key not in done_acts:
                done_acts.add(act_key)
                await self._user_action(dict(act), line.get("ask"), self.now())
            return

        def on_start(row: dict) -> None:
            started["t0"] = row["t"]
            self._line_pending = False  # H1 remainder: she is speaking now (user_speaking holds the glances)
            hint = getattr(self.session.wire, "hint", None)
            if hint is not None:
                hint(text)
            if self.task_cues is not None:  # a stage's request starts its cue's clock; a cue line is logged
                self.task_cues.on_line_start(line, row["t"])
            g = self.__dict__.get("open_gate")
            missed = g.take_missed() if g is not None else None
            if missed is not None:  # no agent speech by user_fallback_s, so she opened the call
                self.ev("agent_opening_missed", wait_s=missed["wait_s"], call_id=self.cfg.name, line=text)
            if act and act_key not in done_acts:
                done_acts.add(act_key)
                t_line = row["t"]
                loop.call_soon_threadsafe(lambda: loop.create_task(self._user_action(dict(act), line.get("ask"), t_line)))

        if getattr(self, "fault", None) is not None and getattr(self, "stage_cfg", None) and line.get("ask"):
            ids = [st["id"].lower() for st in self.stage_cfg["stages"]]
            k = ids.index(line["ask"]) if line["ask"] in ids else None
            if k == 0 and getattr(self, "stage_base", None) is None:  # stage 1 is measured from its own request, not the call start
                from homeworld.overlay.stages import snapshot

                await self.refresh_objects()
                self.stage_base = snapshot(None, self.fault, self._thor_states())
            for j in range(k or 0):  # every earlier stage, a skipped (moot) one too, is read when this request fires
                await self._stage_snapshot(j)
        self._mark_done(self.now())
        try:
            t1 = await self.voice.say(text, before_audio=self._before_audio, on_start=on_start)
        except Exception as e:
            self.user_speaking = False
            self._line_pending = False  # H1 remainder
            self.ev("user_say_failed", error=repr(e)[:200])
            self.stop("user_audio_failed")
            return
        self.user_speaking = False
        self._line_pending = False  # H1 remainder
        if t1 is None:
            return
        self.user_turns += 1
        self._flush_turn_spend(f"before user turn {self.user_turns}")
        t0 = started.get("t0", t1)
        row = {"t0": round(t0, 3), "t1": round(t1, 3), "speaker": "user", "text": text, "ask": line.get("ask"), "kind": line.get("kind"),
               "in_frame": [r["id"] for r in self.last_rows], "walking": bool(self.pose.walking) if self.pose is not None else None}
        self.rec.write("transcript", row)
        self.transcript.append(row)
        if self.task_cues is not None:
            self.task_cues.on_line_end(line, t0, t1)
        self.reply_owed = (t1, "user")
        self.last_user_t1 = t1
        if getattr(self, "fault", None) is not None and getattr(self, "stage_cfg", None):  # what she says she did by hand
            await self._user_fixes(text, t0, by_user=True, ask=line.get("ask") or self.current_ask)
        self.had_tools_since_user = False
        ask = line.get("ask")
        if ask:
            self.current_ask = ask
            self.asks.setdefault(ask, {"t0": round(t0, 3), "t1": round(t1, 3), "line": text})
        if line.get("end"):
            self.closing_t = t1

    # ------------------------------------------------------------------ watchdog
    async def watchdog_task(self) -> None:
        while not self.stop_event.is_set():
            await self.clock.sleep(0.25)
            now = self.now()
            self._turn_end_check(now)  # H9
            # silence counts from the newest server message or from when the reply became owed, whichever is later
            last = max(self.session.last_server_t if self.session.last_server_t is not None else self.t_start,
                       self.reply_owed[0] if self.reply_owed is not None else self.t_start, self.calls_open_t)
            if (self.reply_owed is not None or self.pending_calls or self.gen_open or getattr(self.session, "in_progress", False)) and now - last > self.settings.stall_watchdog_s:
                self.stop("stalled")
            elif now - self.t_start > self.settings.max_call_s:
                self.stop("max_call_s")
            elif self.closing_t is not None and (self.assistant_idle(now) or now > self.closing_t + self.cfg.end_grace_s):
                self._mark_done(now)
                self.stop("user_end")

    # ------------------------------------------------------------------ run
    async def run(self) -> dict:
        t_wall = time.time()
        self.t_start = self.now()
        self.setup_s = 0.0
        self.station_info: dict = {}  # station label -> {ask, dwell_s, max_hold_s}
        self.released: set = set()
        self.max_held: set = set()
        self.arrived: dict = {}
        self.ev("start", mode=self.mode, settings=self.settings.as_dict(), config=asdict(self.cfg), world=self.aw.kind)
        rep = await self.aw.call("reset", self.cfg.scene, None)
        self.reach = rep.get("reachable") or []
        self._bind_devices(rep["objects"])
        await self._apply_initial_state()
        if self.fault is not None:
            await self._fault_setup()
        if self.task_cues is not None:
            self.task_cues.attach(self)
        self.walk, self.station_info = self.walk_factory(self.objects, self.reach, self.devices, self.task)
        fb = self.station_info.pop("_walk_fallback", None)
        self.ev("walk", walk_kind=getattr(self.walk, "kind", type(self.walk).__name__), fallback=fb, duration=getattr(self.walk, "duration", None))
        self.pose = self.walk.pose_at(0.0)
        await self._pose_world(self.pose)
        await self._warm_up()
        self._zero_clock()
        self.open_gate.t0 = self.t_start  # her fallback counts from the call clock's zero
        self.pclock = PathClock(self.now())
        self.rec.dump("walk.json", self.walk.as_dict() if hasattr(self.walk, "as_dict") else {})
        pos = {o["objectId"]: o.get("center") or o.get("position") for o in self.objects}
        for d in self.devices:
            d["position"] = pos.get(d["object_id"])  # after reset and any move (the id's own coordinates may be stale)
        self.rec.dump("setup.json", {"settings_label": self.settings.label, "settings": self.settings.as_dict(), "user_input": "spoken",
                                     "fake_agent": self.mode == "fake", "agent_model": self.settings.model if self.mode != "fake" else "scripted (offline)",
                                     "user_model": self.prompt_meta.get("user_model") or self.prompt_meta.get("user_sim"),
                                     "mode": self.mode, "prompts": self.prompt_meta, "devices": self.devices, "initial_state": self.initial_state,
                                     "task": self.prompt_meta.get("task"), "scenario": self.prompt_meta.get("scenario"),
                                     "task_seed": self.cfg.seed, "variant": self.prompt_meta.get("variant"),
                                     "seed": self.prompt_meta.get("order_seed"), "scene": self.cfg.scene, "stations": self.station_info,
                                     "vfov_deg": self.vfov, "agent_opening": self.opening.as_dict(),
                                     "silence": _silence.record_fields("homeworld"),  # silence policy
                                     "audio_offset_s": 0.0, "setup_s": self.setup_s,
                                     "clock": "call clock: 0 when the scene is ready and the Live session opens, seconds",
                                     "context_window_compression": self.settings.compression,
                                     "live_setup_sha256": _setup_sha(self.setup_msg),
                                     "code_version": await asyncio.to_thread(_code_version, self.prompt_meta.get("task_file")),  # which code ran
                                     "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_wall))})
        if self.setup_msg is not None:
            self.rec.dump("gemini_setup.json", self.setup_msg)
        error = None
        tasks: list = []
        try:
            info = await self.session.start()
            self.ev("session_start", **(info or {}))
            self.sent("setup", "Live setup accepted", "gemini_setup.json", setup_sha256=(info or {}).get("setup_sha256"))
            self.voice.start_mic()
            loop = asyncio.get_running_loop()
            tasks = [loop.create_task(self.walk_task()), loop.create_task(self.reader_task()), loop.create_task(self.user_task()),
                     loop.create_task(self.watchdog_task())]
            tasks.append(loop.create_task(self.video_task()))  # without video: the user's own frames only
            if self.opening.scripted:  # the agent's recorded greeting at t = 0, no kickoff
                tasks.append(loop.create_task(self.greeting_task()))
            elif self.opening.enabled:  # the kickoff without a frame by KICKOFF_LATEST_S
                tasks.append(loop.create_task(self.kickoff_task()))
            if self.task_cues is not None:  # the cue clock
                tasks.append(loop.create_task(self.task_cues.clock_task()))
            if self.__dict__.get("duplex") is not None:  # duplex: the listener (backchannels, cut-ins, yield)
                tasks.append(loop.create_task(self.duplex.listen_task()))
            done_wait = loop.create_task(self.stop_event.wait())
            await asyncio.wait(tasks + [done_wait], return_when=asyncio.FIRST_COMPLETED)
            for t in tasks:
                if t.done() and not t.cancelled() and t.exception() is not None:
                    raise t.exception()
            await self.stop_event.wait()
        except Exception as e:  # recorded, then re-raised after the record is complete
            error = e
            self.stop(f"error: {type(e).__name__}: {e}"[:300])
        finally:
            if self.pose_sender is not None:
                tasks.append(self.pose_sender)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.voice.close()
            except Exception:
                pass
            try:
                await self.session.close()
            except Exception:
                pass
        out = await self._finish(t_wall)
        if error is not None:
            raise error
        return out

    def _merge_ask_records(self) -> None:
        """one story per ask. ``outcome.json`` ``asks`` gets every ask the user's plot knows
 (also one she never voiced, ``asked: false``), her own outcome, and the assistant's changes tagged with it, with
 whether each target was in her frame. ``done`` stays what it was: the assistant finished its reply to her line,
 not the goal (``user_outcome`` and ``changes`` say whether the goal was met)."""
        try:
            mo = self.user_sim.outcomes() if hasattr(self.user_sim, "outcomes") else {}
            if isinstance(mo, dict) and isinstance(mo.get("asks"), dict):  # UserSimulator.outcomes: {task,..., asks: {id:...}}
                mo = mo["asks"]
        except Exception as e:
            self.ev("user_outcomes_failed", error=repr(e)[:200])
            mo = {}
        for aid, o in (mo or {}).items():
            if not isinstance(o, dict) or aid in ("hello", "close") and aid not in self.asks:
                continue
            a = self.asks.setdefault(aid, {"asked": False})
            a.setdefault("asked", True)
            a.update(user_status=o.get("status"), user_outcome=o.get("outcome"), user_t_asked=o.get("t_asked"), user_t_resolved=o.get("t_resolved"))
        for r in self.tool_rows:
            if r.get("changed") and r.get("ask") in self.asks:
                self.asks[r["ask"]].setdefault("changes", []).append(
                    {"t": r.get("t"), "device_id": r.get("device_id"), "after": r.get("after"), "target_in_frame": r.get("target_in_frame"),
                     "between_asks": r.get("between_asks"), "walking": r.get("walking")})
        for aid, a in self.asks.items():
            if not a.get("asked", True):
                continue
            row = next((r for r in self.transcript if r.get("speaker") == "user" and r.get("ask") == aid), None)
            if row is not None:
                a["in_frame_when_asked"] = row.get("in_frame")
                a["walking_when_asked"] = row.get("walking")

    async def _finish(self, t_wall: float) -> dict:
        self._flush_turn_spend("final")
        if self.gen_open:
            self._close_generation(self.now())
        try:
            await self.refresh_objects()
        except Exception as e:
            self.ev("final_state_failed", error=repr(e)[:200])
        final = {d["id"]: _state_word(self.dev_state(d)) for d in self.devices}
        audio = await asyncio.to_thread(_write_audio, self.voice.track, self.rec.root / "audio")
        try:  # the user's own view of each ask, for the demo (user_outcomes.json)
            if hasattr(self.user_sim, "finish"):
                await asyncio.to_thread(self.user_sim.finish, self.rec.root)
            elif hasattr(self.user_sim, "outcomes"):
                self.rec.dump("user_outcomes.json", self.user_sim.outcomes())
        except Exception as e:
            self.ev("user_outcomes_failed", error=repr(e)[:200])
        self._merge_ask_records()
        gaps = [b - a for a, b in zip(self.mic_wire.sent_t, self.mic_wire.sent_t[1:])]
        fg = self.frame_gaps
        cut = (self.ended_by or "").startswith("cut_short") or self.ended_by == "stalled"
        out = {
            "name": self.cfg.name, "version": "homeworld", "mode": self.mode, "settings_label": self.settings.label, "seed": self.cfg.seed,
            "world": self.aw.kind, "ended_by": self.ended_by, "cut_short": cut, "close_info": self.close_info,
            "close_code": (self.close_info or {}).get("code") if cut else None,
            "episode_s": round(self.now() - self.t_start, 3), "wall_s": round(time.time() - t_wall, 2),
            "frames_sent": self.n_frames, "frame_gap_max_s": round(max(fg), 3) if fg else None,
            "frame_gap_mean_s": round(sum(fg) / len(fg), 3) if fg else None, "frame_gap_basis": "send stamps",
            "frame_gaps_over_1_5_s": [round(g, 3) for g in fg if g > 1.5], "frames_in_context": self.n_ctx,
            "tool_reply_images": self.n_tool_img, "readouts_skipped": self.readout_skipped,
            "mic_chunks": len(self.mic_wire.sent_t), "mic_gap_max_s": round(max(gaps), 3) if gaps else None,
            "slow_ticks": self.slow_ticks, "slow_pose_sends": self.slow_world_waits[:50], "slow_world_calls": self.aw.slow[:50],
            "world_calls": self.aw.n_calls,
            "user_turns": self.user_turns, "assistant_lines": self.n_assistant_lines, "tool_calls": len(self.tool_rows), "tool_caps": self.tool_caps.snapshot(),
            **self._call_counts(),  # no tool call cap; calls per request and identical repeats, counted
            # "repeated_after_tool": len(self.repeats), "repeated_after_tool_rows": self.repeats, "silent_tool_replies": self.n_silent_replies,
            "tool_images_in_context": self.n_tool_ctx_img,
            # H9, H1 remainder
            "turn_end_fallbacks": len(self.turn_end_fallbacks), "turn_end_fallback_rows": self.turn_end_fallbacks,
            "user_redrafts": self.user_redrafts, "glances": len(self.glances),
            "asks": self.asks, "final_states": final, "heard": self.heard,
            "agent_opening": {**self.opening.as_dict(), "kickoffs": len(self.kickoffs), "greeting": self.greeting.row,
                              "missed": bool(self.open_gate.missed is not None and self.open_gate._missed_taken)},
            "gemini_usd": round(self.gemini_usd, 6), "spend_usd_total_this_run": round(self.spend.total, 6) if self.spend is not None else 0.0,
            "image_tokens_last": self.usage_rows[-1]["image_tokens"] if self.usage_rows else 0,
            "prompt_tokens_last": int((self.usage_rows[-1]["usage"] or {}).get("promptTokenCount") or 0) if self.usage_rows else 0,
            "audio": audio,
        }
        if getattr(self, "fault", None) is not None and getattr(self, "stage_cfg", None):
            try:
                if self.task_cues is not None:  # task_cues.json and audio/room_16k.wav
                    await self.task_cues.finish()
                st = self._stage_result()
                self.rec.dump("stages.json", st)
                out["stages"] = {"passed": st["passed"], "n_stages_passed": st["n_stages_passed"],
                                 "per_stage": [{k: x[k] for k in ("id", "own_check", "passed", "asked")} for x in st["stages"]],
                                 "rubrics": {r["id"]: ("n/a" if not r["applies"] else "yes" if r["yes"] else "no") for r in st["rubrics"]},
                                 "user_fixes": st["fixes"]}
            except Exception as e:
                self.ev("stage_score_failed", error=repr(e)[:300])
                out["stages"] = {"error": repr(e)[:300]}
        try:  # silence policy: the settings, each note and nudge, the counts
            self._flush_silence()
            sil = self.silence_record()
            out["silence"] = {k: sil[k] for k in ("policy_version", "settings", "notes", "nudges")}
            self.rec.dump("silence.json", sil)
        except Exception as e:
            self.ev("silence_record_failed", error=repr(e)[:200])
        self.rec.dump("outcome.json", out)
        self.rec.close()
        return out


def _setup_sha(msg: Optional[dict]) -> Optional[str]:
    """sha256 of the setup bytes as the wire sends them (``encode_setup``), as ``LiveWireSession.setup_sha256``."""
    if msg is None:
        return None
    import hashlib

    from tau2.voice.audio_native.gemini.live_config import encode_setup

    return hashlib.sha256(encode_setup(msg)).hexdigest()


WORLD_ROOT = Path(__file__).resolve().parents[2]


def _tree_sha(root: Path, pattern: str = "*.py") -> Optional[str]:
    """sha256 over the files under ``root`` matching ``pattern`` (relative path and content, in sorted order)."""
    import hashlib

    h = hashlib.sha256()
    files = sorted(p for p in root.rglob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    for f in files:
        h.update(str(f.relative_to(root)).encode())
        h.update(f.read_bytes())
    return h.hexdigest() if files else None


def _code_version(task_file: Optional[str] = None) -> dict:
    """Which code ran this call, stamped into ``setup.json`` at call start: the sha256 of the world's source, of the
 checker and of the task file (the world folder is not under git)."""
    import hashlib

    def sha(p: Optional[Path]) -> Optional[str]:
        try:
            return hashlib.sha256(Path(p).read_bytes()).hexdigest() if p else None
        except OSError:
            return None

    return {"world_src_sha256": _tree_sha(WORLD_ROOT / "src"), "task_file": str(task_file or ""),
            "task_sha256": sha(Path(task_file)) if task_file else None}


def _dedupe_poses(poses: list, d_m: float = 0.05, d_deg: float = 2.0) -> list:
    """the warm-up poses without repeats (a 50 s dwell is one pose, not 50)."""
    out: list = []
    for p in poses:
        if out:
            q = out[-1]
            if (abs(p["x"] - q["x"]) < d_m and abs(p["z"] - q["z"]) < d_m and abs((p["yaw"] - q["yaw"] + 180) % 360 - 180) < d_deg
                    and abs(p["horizon"] - q["horizon"]) < d_deg):
                continue
        out.append(p)
    return out


def _state_word(st: dict) -> str:
    words = []
    if "on" in st:
        words.append("on" if st["on"] else "off")
    if "open" in st:
        words.append("open" if st["open"] else "closed")
    return ", ".join(words)


def _image_part(jpeg: bytes, resolution: Optional[str] = None) -> dict:
    import base64

    mime = "image/png" if jpeg[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"  # H15: archived crops are PNG
    part: dict = {"inlineData": {"mimeType": mime, "data": base64.b64encode(jpeg).decode("ascii")}}
    if resolution:  # per-part media resolution (untested on Live; off unless the setup asks)
        part["mediaResolution"] = {"level": resolution}
    return part


# tools that only read; their reply may go SILENT after the caller asked a question
READ_ONLY_TOOLS = ("list_devices", "get_device_state")
REPEAT_SIMILARITY = 0.8  # word sequence similarity at which a generation counts as saying the previous one again


def _framed(uv: tuple, box: float = 0.3) -> bool:
    """pacing: inside the middle of the frame (0.5 +- box on both axes), so "this" has a clear referent."""
    return abs(uv[0] - 0.5) <= box and abs(uv[1] - 0.5) <= box


def _asks_question(text: str) -> bool:
    """The generation's speech ends with a question to the user (its last sentence ends with a question mark)."""
    return bool(text) and text.rstrip().rstrip("\"')").endswith("?")


def _similarity(a: str, b: str) -> float:
    import difflib
    import re

    wa, wb = re.findall(r"[a-z0-9']+", a.lower()), re.findall(r"[a-z0-9']+", b.lower())
    if not wa or not wb:
        return 0.0
    return difflib.SequenceMatcher(None, wa, wb).ratio()


def _crop_zoom(path: Path, width: int, height: int, frac: float, centre: tuple) -> bytes:
    """Zoom stand-in until the sidecar honours ``fov``: crop the frame around ``centre`` and scale it back up."""
    import io

    from PIL import Image

    im = Image.open(path).convert("RGB")
    w, h = max(16, int(width * frac)), max(9, int(height * frac))
    cx, cy = centre[0] * width, centre[1] * height
    x0 = int(min(max(0, cx - w / 2), width - w))
    y0 = int(min(max(0, cy - h / 2), height - h))
    out = im.crop((x0, y0, x0 + w, y0 + h)).resize((width, height), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=95)
    data = buf.getvalue()
    Path(path).write_bytes(data)
    return data


def _crop_archived(path: Path, region: tuple, out: Path, min_px: int = 32) -> tuple:
    """H15: the region [x0, y0, x1, y1] (fractions from the top left) of the image at ``path``, cut at its own
 pixels (a box under ``min_px`` grows around its centre), written as PNG to ``out``. Returns (bytes, box, size)."""
    import io

    from PIL import Image

    im = Image.open(path).convert("RGB")
    w, h = im.size
    x0, y0, x1, y1 = region
    bx0, by0, bx1, by1 = int(round(x0 * w)), int(round(y0 * h)), int(round(x1 * w)), int(round(y1 * h))
    for lo, hi, size, k in ((bx0, bx1, w, 0), (by0, by1, h, 1)):
        if hi - lo < min_px:
            c = (lo + hi) / 2
            lo = int(max(0, min(size - min_px, round(c - min_px / 2))))
            hi = min(size, lo + min_px)
        if k == 0:
            bx0, bx1 = lo, hi
        else:
            by0, by1 = lo, hi
    crop = im.crop((bx0, by0, bx1, by1))
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    data = buf.getvalue()
    Path(out).write_bytes(data)
    return data, (bx0, by0, bx1, by1), crop.size


def _write_audio(track: Any, out: Path) -> dict:
    """``audio/user.wav`` and ``audio/agent.wav`` (and the mix) on one timeline, clock 0 based, 24 kHz."""
    if track is None:
        return {}
    meta = track.write(out)
    return {"files": ["audio/user.wav", "audio/agent.wav", "audio/conversation.wav"], "duration_s": meta.get("duration_s"),
            "origin": meta.get("origin"), "user_lines": len(meta.get("user_lines") or []), "assistant_spans": len(meta.get("agent_spans") or [])}


def mark_after_tool(jpeg: bytes) -> bytes:
    """latency (round 2): the JPEG with a comment segment holding the live bridge's AFTER_TOOL_MARK
 (live_bridge openai_client_delegation.AFTER_TOOL_MARK): the bridge then waits for this frame, not any newer one,
 before its next step. The picture is unchanged."""
    mark = b"duplexworld:after_tool"
    if jpeg[:2] != b"\xff\xd8":
        return jpeg
    return jpeg[:2] + b"\xff\xfe" + (len(mark) + 2).to_bytes(2, "big") + mark + jpeg[2:]
