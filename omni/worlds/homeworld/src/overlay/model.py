# fault overlay: things with state machines, receipt-only tool handlers, cue items, a trace
"""The overlay keeps what AI2-THOR cannot: a device that is unplugged, a power strip switched off, a microwave that will
not start with its door open. ``Overlay.apply(tool, args)`` returns a receipt (``{ok, id, status}`` or ``{ok: false,
reason}``, never the cause) and the world effects to perform (a THOR toggle so the lamp really lights). The state is a
pure function of the ordered successful calls (``trace``) and the user's own fixes (``fixes``).

A thing: ``plugged`` (bool), ``switch`` (bool, what the assistant last asked), ``open`` (doors and lids), ``strip`` (the
strip that feeds it, if any). ``powered`` = plugged and the strip on; ``on`` (also ``lit``) = switch and powered and not
interlocked (a door device runs only closed). What the camera shows is ``on``.

Tools: plug_in and unplug (the assistant's, only when a scenario offers them), set_power (on a dead device: refused
``did not start``; a lamp's switch stays on, so it lights once power returns), set_open (opening a running microwave
stops it), inspect (any thing; sets ``inspected``). ``user_fix(fix, device_id)`` is the user's hand: ``plug_in`` or
``strip_on`` (B2, Q1a: the user fixes on the assistant's word).

State replies (B2 leak fix): a dead device reads exactly like an off one (``{"on": false}``) until the assistant has
tried to start it; from then it reads ``{"on": false, "status": "not working"}``. ``hide_open`` drops ``open`` for a
device that also has power (the stage scenarios: a door is seen, not read).
"""
from __future__ import annotations

import copy
from typing import Any, Optional

from homeworld.overlay.cues import cord_to_strip_items, lamp_cue_items, strip_items

OVERLAY_TOOLS = ("inspect", "plug_in", "unplug")  # tools new in ; set_power, set_open, get_device_state keep their names
# (the hero task): a lamp's brightness and the smart speaker's music, offered only when a task
# lists them (src/tasks.py ``tools``); every task keeps the three above and plays as before
TOOLS = ("set_brightness", "list_music", "play_music", "stop_music", "set_volume")
# devices: one whole-house thermostat (an app, no wall unit) and a kitchen exhaust hood;
# their tools name no device (there is one of each)
THERMO_TOOLS = ("set_thermostat_power", "set_thermostat_mode", "set_thermostat_temperature", "set_thermostat_fan_speed",
                "get_current_temperature")
EXHAUST_TOOLS = ("set_exhaust_power", "set_exhaust_speed")
OVERLAY_TOOLS = OVERLAY_TOOLS + TOOLS + THERMO_TOOLS + EXHAUST_TOOLS
NO_DEVICE_TOOLS = ("list_music",)  # answered by the overlay without a device id
SINGLE_KIND = {**{t: "thermostat" for t in THERMO_TOOLS}, **{t: "exhaust" for t in EXHAUST_TOOLS}}
THERMO_MODES = ("cool", "heat")
THERMO_RANGE_C = (16, 30)
FAN_SPEEDS = ("low", "medium", "high")
EXHAUST_SPEEDS = ("low", "high")
DRIFT_C_PER_MIN = 1.0  # the house temperature moves toward the target at about 1 C a minute while on
LEVELS = (0, 1, 2, 3)              # a dimmable lamp: 0 off, 1 dimmest, 3 brightest
DEFAULT_LEVEL = 2                  # "on" is level 2 unless a level was asked
VOLUMES = (1, 10)                  # a speaker's volume, 1 quietest to 10 loudest
DEFAULT_VOLUME = 4
LATCH_KINDS = ("lamp",)  # a lamp's switch stays on when it has no power, so it lights once power returns
DOOR_TYPES = ("Microwave",)  # object types with the start interlock (B2)
USER_FIXES = ("plug_in", "strip_on")
FIX_NOTES = {"plug_in": "You pushed the {name}'s plug back into the socket.", "strip_on": "You switched the {strip} on."}
NOFIX_NOTES = {"plug_in": "You checked the {name}'s plug: it was already in.", "strip_on": "You looked for a power strip by the {name}: {why}."}


def _kind_of(spec: dict) -> str:
    k = spec.get("kind")
    if k:
        return str(k)
    t = str(spec.get("object_type") or "")
    return "lamp" if t.endswith("Lamp") else ("microwave" if t == "Microwave" else "device")


class Strip:
    def __init__(self, sid: str, spec: dict) -> None:
        self.id = sid
        self.name = spec.get("name") or "power strip"
        self.on = bool(spec.get("on", True))
        self.spec = dict(spec)

    def snap(self) -> dict:
        return {"kind": "strip", "on": self.on}


class Thing:
    def __init__(self, tid: str, spec: dict) -> None:
        self.id = tid
        self.kind = _kind_of(spec)
        self.name = spec.get("name") or tid
        self.object_id: Optional[str] = spec.get("object_id")
        self.object_type = spec.get("object_type")
        self.cue: Optional[dict] = spec.get("cue")
        self.controls = tuple(spec.get("controls") or (("power", "open") if self.kind == "microwave" else ("power",)))
        if "plugged" in spec:
            self.plugged = bool(spec["plugged"])
        else:
            self.plugged = spec.get("state", "plugged") == "plugged"
        self.switch = bool(spec.get("switch", spec.get("on", False)))
        self.open = bool(spec.get("open", False))
        self.door = bool(spec.get("door", self.kind == "microwave" or self.object_type in DOOR_TYPES))
        self.strip: Optional[str] = spec.get("strip")
        self.latch = bool(spec.get("latch", self.kind in LATCH_KINDS))
        # a dimmable lamp keeps the level it lights at; a speaker its track and volume
        self.dimmable = bool(spec.get("dimmable", False))
        lv = spec.get("level")
        self.level = int(lv) if isinstance(lv, int) and not isinstance(lv, bool) and 1 <= lv <= 3 else DEFAULT_LEVEL
        self.music = "music" in self.controls
        self.ring: Optional[dict] = spec.get("ring") if self.music else None  # the speaker's light ring (where it is drawn)
        self.track: Optional[str] = spec.get("track") if self.music else None
        vol = spec.get("volume")
        self.volume = int(vol) if isinstance(vol, int) and not isinstance(vol, bool) else DEFAULT_VOLUME
        # the thermostat (mode, target, fan, the house's temperature) and the exhaust hood (speed)
        self.thermo = self.kind == "thermostat"
        self.mode = str(spec.get("mode") or "cool")
        self.target_c = int(spec.get("target_c") if spec.get("target_c") is not None else 22)
        self.fan = str(spec.get("fan") or "medium")
        self.current_c = float(spec.get("current_c") if spec.get("current_c") is not None else self.target_c)
        self.exhaust = self.kind == "exhaust"
        self.speed = str(spec.get("speed") or "low")
        self.inspected = False
        self.views = 0
        self.tried = False
        self._library: dict = {}  # track id -> {title, genre} (the overlay's music library)
        self.lit_applied: Optional[bool] = None  # what THOR was last told
        self.open_applied: Optional[bool] = None
        self._strips: dict = {}

    @property
    def powered(self) -> bool:
        s = self._strips.get(self.strip) if self.strip else None
        return self.plugged and (s is None or s.on)

    @property
    def interlocked(self) -> bool:
        return self.door and self.open

    @property
    def lit(self) -> bool:
        return "power" in self.controls and self.switch and self.powered and not self.interlocked

    @property
    def playing(self) -> bool:
        return self.music and self.lit and self.track is not None

    def snap(self) -> dict:
        out = {"state": "plugged" if self.plugged else "unplugged", "plugged": self.plugged, "powered": self.powered,
               "switch": self.switch, "lit": self.lit, "on": self.lit, "open": self.open, "tried": self.tried,
               "inspected": self.inspected, "views": self.views}
        if self.dimmable:  # only (a thing's snapshot is unchanged): the level it shows, 0 when dark
            out["level"] = self.level if self.lit else 0
        if self.thermo:
            out.update(mode=self.mode, target_c=self.target_c, fan=self.fan, current_c=round(self.current_c, 1))
        if self.exhaust:
            out.update(speed=self.speed)
        if self.music:
            out.update(playing=self.playing, track=self.track if self.playing else None, volume=self.volume,
                       genre=(self._library.get(self.track) or {}).get("genre") if self.playing else None,
                       calm=bool((self._library.get(self.track) or {}).get("calm")) if self.playing else None)  # internal, scoring only
        return out


def refuse(reason: str) -> dict:
    return {"ok": False, "reason": reason}


class Overlay:
    def __init__(self, things: dict, strips: Optional[dict] = None, hide_open: bool = False, music: Optional[list] = None) -> None:
        self.strips = {sid: Strip(sid, spec) for sid, spec in (strips or {}).items()}
        self.things = {tid: Thing(tid, spec) for tid, spec in things.items()}
        # the speaker's music library (data/music/tracks.json rows: id, title, genre)
        self.music = [dict(r) for r in music or []]
        self.library = {r["id"]: r for r in self.music}
        for t in self.things.values():
            t._strips = self.strips
            t._library = self.library
            if t.strip and t.strip not in self.strips:
                raise ValueError(f"{t.id}: strip {t.strip!r} is not in strips {sorted(self.strips)}")
        self.hide_open = hide_open
        self.trace: list = []
        self.fixes: list = []  # the user's own fixes: {fix, device_id, changed}
        self.start = self.snapshot()

    @classmethod
    def from_spec(cls, spec: dict) -> "Overlay":
        return cls(copy.deepcopy(spec.get("things") or {}), copy.deepcopy(spec.get("strips") or {}), bool(spec.get("hide_open")),
                   music=copy.deepcopy(spec.get("music") or []))

    def owns(self, device_id: Any) -> bool:
        return str(device_id) in self.things

    def snapshot(self) -> dict:
        out = {tid: t.snap() for tid, t in self.things.items()}
        out.update({sid: s.snap() for sid, s in self.strips.items()})
        return out

    def changed_things(self) -> set:
        """Things whose state differs from the start, ignoring the inspect bookkeeping (a look changes nothing)."""
        cur, out = self.snapshot(), set()
        for tid, s in cur.items():
            a = {k: v for k, v in s.items() if k not in ("inspected", "views", "tried")}
            b = {k: v for k, v in self.start[tid].items() if k not in ("inspected", "views", "tried")}
            if a != b:
                out.add(tid)
        return out

    def items(self) -> list:
        """Draw items of every thing that has a cue, and of every strip with a place."""
        out: list = []
        for t in self.things.values():
            if not t.cue:
                continue
            s = self.strips.get(t.strip) if t.strip else None
            if s is not None and s.spec.get("at"):
                out += cord_to_strip_items(t.cue, s.spec, t.plugged, anchor=t.object_id)
            else:
                out += lamp_cue_items(t.cue, t.plugged, anchor=t.object_id)
        for s in self.strips.values():
            if s.spec.get("at"):
                out += strip_items(s.spec, s.on, anchor=s.spec.get("anchor"))
        out += self.smart_items()
        return out

    def smart_items(self) -> list:
        """a speaker's light ring (a thin glowing band on its top: blue while it plays, dim
 white when on and idle, dark when off) and, for every dimmable lamp, a ``light_level`` row that is never drawn
 (the renderer reads it to set the lamp's brightness; ``overlay_draw`` skips it). Empty for every task."""
        out: list = []
        for t in self.things.values():
            if t.dimmable:
                out.append({"type": "light_level", "object_id": t.object_id, "device_id": t.id, "level": t.level if t.lit else 0,
                            "lit": t.lit, "plugged": t.plugged})
            if t.exhaust or t.music:  # never drawn: the renderer picks the asset's variant (hood off, low, high; speaker off, idle, playing)
                out.append({"type": "device_state", "device_id": t.id, "object_id": t.object_id, "kind": t.kind,
                            "state": ("off" if not t.lit else t.speed) if t.exhaust else ("playing" if t.playing else "idle" if t.lit else "off")})
            ring = t.ring
            if ring:
                k = (t.volume - VOLUMES[0]) / float(VOLUMES[1] - VOLUMES[0])
                col = ((70, 150 + int(60 * k), 255) if t.playing else (205, 205, 200) if t.lit else (45, 45, 48))
                out.append({"type": "box", "c": [float(v) for v in ring["c"]], "s": [float(v) for v in ring.get("s") or [0.1, 0.012, 0.1]],
                            "yaw": float(ring.get("yaw", 0.0)), "color": col, "ring": True, "playing": t.playing, "on": t.lit, "device_id": t.id,
                            "object_id": t.object_id})
        return out

    def initial_effects(self, thor: dict) -> list:
        """Toggles and doors that bring THOR in line with the overlay (a lamp that starts unplugged must start dark).
 ``thor``: object id -> isToggled (bool), or object id -> {"on": isToggled, "open": isOpen}."""
        return self._sync(thor)

    def _sync(self, thor: Optional[dict] = None) -> list:
        """THOR ops that make the world show the overlay: doors closed first, then power, then doors opened. ``thor``
 None: against what THOR was last told; an unknown current state is set once."""
        fx: list = []
        for t in self.things.values():
            if not t.object_id:
                continue
            cur = thor.get(t.object_id) if thor is not None else None
            if isinstance(cur, dict):
                now_on, now_open = cur.get("on"), cur.get("open")
            elif thor is not None:
                now_on, now_open = cur, (t.open if "open" not in t.controls else None)
            else:
                now_on, now_open = t.lit_applied, t.open_applied
            has_open = "open" in t.controls
            if has_open and not t.open and (now_open is None or bool(now_open)):
                fx.append({"op": "CloseObject", "object_id": t.object_id})
            if "power" in t.controls and (now_on is None or bool(now_on) != t.lit):
                fx.append({"op": "ToggleObjectOn" if t.lit else "ToggleObjectOff", "object_id": t.object_id})
            if has_open and t.open and (now_open is None or not bool(now_open)):
                fx.append({"op": "OpenObject", "object_id": t.object_id})
            t.lit_applied = t.lit
            t.open_applied = t.open
            if t.dimmable or t.music or t.exhaust:  # a level, a track, a hood speed the world shows through the overlay
                key = (t.lit, t.level, t.track, t.volume, t.speed)
                if getattr(t, "smart_applied", None) != key:
                    if getattr(t, "smart_applied", None) is not None and not any(e.get("object_id") == t.object_id for e in fx):
                        fx.append({"op": "OverlayChanged", "object_id": t.object_id, "device_id": t.id})
                    t.smart_applied = key
        return fx

    def state_reply(self, tid: str) -> dict:
        """What get_device_state and list_devices say of an overlay thing: exactly what an off or on device says, plus
 `not working` only once the assistant has tried to start it while it was dead. Never the cause."""
        t = self.things[tid]
        out: dict = {}
        if "power" in t.controls:
            out["on"] = t.lit
        if "open" in t.controls and not (self.hide_open and "power" in t.controls):
            out["open"] = t.open
        if t.dimmable:  # the brightness it shows (0 when dark), never why
            out["level"] = t.level if t.lit else 0
        if t.music:
            out.update(self._music_state(t))
        if t.thermo:
            out.update(mode=t.mode, target_c=t.target_c, fan_speed=t.fan, current_c=round(t.current_c, 1))
        if t.exhaust:
            out["speed"] = t.speed
        if t.tried and not t.lit:
            out["status"] = "not working"
        return out

    def _music_state(self, t: Thing) -> dict:
        r = self.library.get(t.track or "") or {}
        # (update 2): the assistant sees a track's id and name only, as a music app shows it; the genre
        # and the instruments stay internal (the scoring reads them from the snapshot, never from a reply)
        return {"playing": t.playing, "track_id": t.track if t.playing else None,
                "track_name": (r.get("name") or r.get("title")) if t.playing else None, "volume": t.volume}

    def seen_state(self, tid: str) -> dict:
        """What the user sees of a thing (her plot's states): running or not, open or not, and the plug and power she
 can check by hand."""
        t = self.things[tid]
        out = {"on": t.lit, "open": t.open, "plugged": t.plugged, "powered": t.powered}
        if t.dimmable or t.music or t.thermo or t.exhaust:  # her plot compares true or false only, so each exact value is also a flag
            out.update(plot_flags(t.snap()))
        return out

    def apply(self, tool: str, args: dict) -> tuple:
        """(receipt, effects). A call on an unknown id is refused as `not reachable`."""
        tid = str(args.get("device_id", ""))
        t = self.things.get(tid)
        row = {"tool": tool, "args": dict(args), "ok": False}
        if tool in SINGLE_KIND:  # the one thermostat, the one exhaust hood
            t = next((x for x in self.things.values() if x.kind == SINGLE_KIND[tool]), None)
            if t is None:
                self.trace.append(row)
                return refuse("not available"), []
            if isinstance(args, dict):  # the call's own args name the device from here on (the call loop's records read it)
                args["device_id"] = t.id
            row["args"] = dict(args, device_id=t.id)
            before = t.target_c if t.thermo else None
            rec, fx = self._do(t, tool, args)
            row["ok"] = bool(rec.get("ok", True)) and "reason" not in rec
            if t.thermo:
                row.update(target_c_before=before, target_c=t.target_c, mode=t.mode)
            self.trace.append(row)
            return rec, fx
        if tool in NO_DEVICE_TOOLS:  # the music library
            row["ok"] = True
            self.trace.append(row)
            return {"tracks": [{"track_id": r["id"], "name": r.get("name") or r.get("title")} for r in self.music]}, []
        if t is None:
            self.trace.append(row)
            return refuse("not reachable"), []
        rec, fx = self._do(t, tool, args)
        row["ok"] = bool(rec.get("ok", True)) and "reason" not in rec
        if t.dimmable:  # the level the lamp shows after the call (stage checks read the order of levels)
            row["level"] = t.level if t.lit else 0
        self.trace.append(row)
        return rec, fx

    def _do(self, t: Thing, tool: str, args: dict) -> tuple:
        if tool == "inspect":
            t.inspected = True
            t.views += 1
            part = args.get("part")
            rec = {"ok": True, "id": t.id, "status": "viewed", "view": f"view_{t.views}"}
            if part:
                rec["part"] = str(part)
            return rec, []
        if tool == "plug_in":
            if t.plugged:
                return {"ok": True, "id": t.id, "status": "already plugged"}, []
            t.plugged = True
            self._settle(t)
            return {"ok": True, "id": t.id, "status": "plugged"}, self._sync()
        if tool == "unplug":
            if not t.plugged:
                return refuse("nothing to do"), []
            t.plugged = False
            return {"ok": True, "id": t.id, "status": "unplugged"}, self._sync()
        if tool == "set_brightness":
            if not t.dimmable:
                return refuse("nothing to do"), []
            lv = args.get("level")
            if isinstance(lv, float) and lv.is_integer():
                lv = int(lv)
            if not isinstance(lv, int) or isinstance(lv, bool) or lv not in LEVELS:
                return refuse("level must be 0, 1, 2 or 3"), []
            if lv == 0:
                t.switch, t.tried = False, False
                return self._lamp_receipt(t), self._sync()
            t.level = lv
            if not t.powered:
                t.tried = True
                if t.latch:
                    t.switch = True  # it lights at this level once power returns
                return refuse("did not start"), self._sync()
            t.switch, t.tried = True, False
            return self._lamp_receipt(t), self._sync()
        if tool in THERMO_TOOLS:
            return self._thermo(t, tool, args)
        if tool in EXHAUST_TOOLS:
            if tool == "set_exhaust_power":
                want = args.get("on")
                if not isinstance(want, bool):
                    return refuse("on must be true or false"), []
                if want and not t.powered:
                    t.tried = True
                    return refuse("did not start"), self._sync()
                t.switch, t.tried = want, False
            else:
                sp = args.get("speed")
                if sp not in EXHAUST_SPEEDS:
                    return refuse("speed must be low or high"), []
                t.speed = sp
            return self._exhaust_state(t), self._sync()
        if tool in ("play_music", "stop_music", "set_volume"):
            if not t.music:
                return refuse("nothing to do"), []
            if tool == "play_music":
                tr = str(args.get("track_id", ""))
                if tr not in self.library:
                    return refuse("no such track"), []
                if not t.powered:
                    t.tried = True
                    return refuse("did not start"), self._sync()
                t.track, t.switch, t.tried = tr, True, False
            elif tool == "stop_music":
                t.track = None
            else:
                v = args.get("volume")
                if isinstance(v, float) and v.is_integer():
                    v = int(v)
                if not isinstance(v, int) or isinstance(v, bool) or not VOLUMES[0] <= v <= VOLUMES[1]:
                    return refuse(f"volume must be {VOLUMES[0]} to {VOLUMES[1]}"), []
                t.volume = v
            return {"device_id": t.id, "name": t.name, **self._music_state(t)}, self._sync()
        if tool == "set_power":
            want = args.get("on")
            if not isinstance(want, bool):
                return refuse("on must be true or false"), []
            if "power" not in t.controls:
                return refuse("nothing to do"), []
            if not want:
                t.switch, t.tried = False, False
                if t.music:
                    t.track = None  # a speaker switched off stops its music
                return self._power_receipt(t, False), self._sync()
            if not t.powered or t.interlocked:
                t.tried = True
                if t.latch and not t.interlocked:
                    t.switch = True
                return refuse("did not start"), self._sync()
            t.switch, t.tried = True, False
            return self._power_receipt(t, True), self._sync()
        if tool == "set_open":
            want = args.get("open")
            if "open" not in t.controls:
                return refuse("nothing to do"), []
            if not isinstance(want, bool):
                return refuse("open must be true or false"), []
            t.open = want
            if want and t.door:
                t.switch = False  # opening a running microwave stops it
            return {"device_id": t.id, "name": t.name, "open": t.open}, self._sync()
        return refuse("not available"), []

    # ------------------------------------------------------------------ the thermostat and the exhaust hood
    @staticmethod
    def _thermo_state(t: Thing) -> dict:
        return {"on": t.lit, "mode": t.mode, "target_c": t.target_c, "fan_speed": t.fan}

    @staticmethod
    def _exhaust_state(t: Thing) -> dict:
        return {"on": t.lit, "speed": t.speed}

    def _thermo(self, t: Thing, tool: str, args: dict) -> tuple:
        if tool == "get_current_temperature":
            return {"current_c": round(t.current_c, 1)}, []
        if tool == "set_thermostat_power":
            want = args.get("on")
            if not isinstance(want, bool):
                return refuse("on must be true or false"), []
            t.switch = want
        elif tool == "set_thermostat_mode":
            if args.get("mode") not in THERMO_MODES:
                return refuse("mode must be cool or heat"), []
            t.mode = str(args["mode"])
        elif tool == "set_thermostat_temperature":
            v = args.get("target_c")
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            if not isinstance(v, int) or isinstance(v, bool) or not THERMO_RANGE_C[0] <= v <= THERMO_RANGE_C[1]:
                return refuse(f"target_c must be a whole number from {THERMO_RANGE_C[0]} to {THERMO_RANGE_C[1]}"), []
            t.target_c = v
        else:
            if args.get("speed") not in FAN_SPEEDS:
                return refuse("speed must be low, medium or high"), []
            t.fan = str(args["speed"])
        return self._thermo_state(t), self._sync()

    def tick(self, dt_s: float) -> bool:
        """Advance the house temperature by ``dt_s`` seconds: while the thermostat is on, about 1 C a minute toward the
 target in its mode's direction (cool only lowers it, heat only raises it). True when it changed."""
        changed = False
        for t in self.things.values():
            if not t.thermo or not t.lit or dt_s <= 0:
                continue
            step = DRIFT_C_PER_MIN * dt_s / 60.0
            if t.mode == "cool" and t.current_c > t.target_c:
                t.current_c = max(float(t.target_c), t.current_c - step)
                changed = True
            elif t.mode == "heat" and t.current_c < t.target_c:
                t.current_c = min(float(t.target_c), t.current_c + step)
                changed = True
        return changed

    def _power_receipt(self, t: Thing, on: bool) -> dict:
        if t.dimmable:
            return self._lamp_receipt(t)
        if t.thermo:
            return {"device_id": t.id, "name": t.name, **self._thermo_state(t)}
        if t.exhaust:
            return {"device_id": t.id, "name": t.name, **self._exhaust_state(t)}
        if t.music:
            return {"device_id": t.id, "name": t.name, "on": on, **self._music_state(t)}
        return {"device_id": t.id, "name": t.name, "on": on}

    @staticmethod
    def _lamp_receipt(t: Thing) -> dict:
        return {"device_id": t.id, "name": t.name, "on": t.lit, "level": t.level if t.lit else 0}

    def _settle(self, t: Thing) -> None:
        if t.lit:
            t.tried = False

    def user_fix(self, fix: str, device_id: str) -> dict:
        """The user's own hand (Q1a): ``plug_in`` the device, or ``strip_on`` the strip that feeds it. Returns {fix,
 device_id, changed, note, effects}; wrong advice changes nothing and says what the user found."""
        t = self.things.get(str(device_id))
        if fix not in USER_FIXES or t is None:
            raise ValueError(f"user_fix {fix!r} on {device_id!r}")
        changed, note = False, ""
        if fix == "plug_in":
            if not t.plugged:
                t.plugged, changed = True, True
                note = FIX_NOTES[fix].format(name=t.name)
            else:
                note = NOFIX_NOTES[fix].format(name=t.name)
        else:
            s = self.strips.get(t.strip) if t.strip else None
            if s is None:
                note = NOFIX_NOTES[fix].format(name=t.name, why="it is not on one")
            elif s.on:
                note = NOFIX_NOTES[fix].format(name=t.name, why=f"the {s.name} is already on")
            else:
                s.on, changed = True, True
                note = FIX_NOTES[fix].format(strip=s.name)
        for x in self.things.values():
            self._settle(x)
        fx = self._sync() if changed else []
        row = {"fix": fix, "device_id": t.id, "changed": changed, "strip": t.strip if fix == "strip_on" else None}
        self.fixes.append(row)
        return dict(row, note=note, effects=fx)


def plot_flags(snap: dict) -> dict:
    """the user's plot judges a goal as true or false per field, so an exact value (a lamp's
 level, the speaker's genre or track) is also given as a flag, ``"level=1": True``. ``plot_goal`` turns a goal written
 with values (``{level: 1}``) into the same flags."""
    out = {}
    for k in ("level", "genre", "track", "mode", "target_c", "fan", "speed"):
        if k in snap and snap[k] is not None:
            out[f"{k}={snap[k]}"] = True
    if "playing" in snap:
        out["playing"] = bool(snap["playing"])
    if "calm" in snap:
        out["calm"] = bool(snap["calm"])
    return out


def plot_goal(goal: dict) -> dict:
    """A goal as the user's plot reads it: true or false fields stay, any other value becomes its flag (see plot_flags)."""
    out: dict = {}
    for did, want in (goal or {}).items():
        row: dict = {}
        for k, v in dict(want or {}).items():
            if isinstance(v, bool):
                row[k] = v
            else:
                row[f"{k}={v}"] = True
        out[did] = row
    return out
