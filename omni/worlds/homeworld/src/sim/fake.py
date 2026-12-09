# HomeWorld's offline stand-ins: a fake world from scene fixtures, a stub walk, the scripted user
"""Offline pieces for ``--fake-agent`` calls and the tests:

- ``FakeWorld``: the sidecar requests answered in process from scene fixtures (object centres and reachable positions
 dumped from the real sidecar, ``data/world/fixtures/``). Objects are discs of a per-type radius, brighter when on;
 ``render`` takes a temporary field of view and aim (the zoom) and ``objects`` carries ``visible`` and
 ``distance``; an optional per-call delay stands in for a slow sidecar.
- ``stub_walk``: a ``ScenePath`` through stations facing the ask targets, used when the human walk cannot be built
 (an offline fixture scene lacks a standpoint the real house has).
- ``ScriptedUser``: the task's lines in order, one per station; answers an assistant question once; ends with thanks.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Optional

from homeworld.sim.geometry import CAMERA_DY, aim
from homeworld.sim.readout import project_fov
from homeworld.user.camera import ScenePath, Station, with_vias

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "world" / "fixtures"
RADIUS = {"DeskLamp": 0.12, "FloorLamp": 0.15, "Television": 0.45, "Laptop": 0.18}
COLOR = {"DeskLamp": (200, 170, 60), "FloorLamp": (200, 170, 60), "Television": (40, 40, 60), "Laptop": (60, 60, 70)}


CARD_MERGE: set = set()  # B1: scenes whose card devices are added to the dumped fixture (stage scenarios register theirs)
EXTRA_OBJECTS: dict = {}  # scene -> a task's own objects (a speaker, a bedside table; stages.register_fake_extras)
LEVEL_GLOW = {1: 0.55, 2: 0.8, 3: 1.0}  # a dimmable lamp's disc at levels 1 to 3 (overlay light_level rows)


def load_fixture(scene: str) -> dict:
    p = FIXTURES / f"{scene}.json"
    if not p.is_file():
        fx = fixture_from_card(scene)
        if fx is not None:
            return _with_extras(fx, scene)
    fx = json.loads(p.read_text())
    if scene in CARD_MERGE:  # a stage scenario lists card devices the dump left out (its 46 objects are h1's)
        card = fixture_from_card(scene) or {"objects": []}
        have = {o["objectId"] for o in fx["objects"]}
        fx["objects"] += [o for o in card["objects"] if o["objectId"] not in have]
    return _with_extras(fx, scene)


def _with_extras(fx: dict, scene: str) -> dict:
    extra = EXTRA_OBJECTS.get(scene) or []
    if extra:
        have = {o["objectId"] for o in fx["objects"]}
        fx = dict(fx, objects=list(fx["objects"]) + [copy.deepcopy(o) for o in extra if o["objectId"] not in have])
    return fx


def fixture_from_card(home: str) -> Optional[dict]:
    """B1: a home with no dumped fixture gets one from its home card (config/homes/<home>.yaml): every
 device and piece of furniture at its card position, and a 0.25 m floor grid around them as the reachable set. Only
 the fake world uses it (offline calls and replays); the real sidecar renders the house itself."""
    import yaml

    p = FIXTURES.parents[2] / "config" / "homes" / f"{home}.yaml"
    if not p.is_file():
        cards = [c for c in sorted(p.parent.glob("*.yaml")) if (yaml.safe_load(c.read_text()) or {}).get("scene") == home]
        if not cards:
            return None
        p = cards[0]
    card = yaml.safe_load(p.read_text()) or {}
    objs = []
    for d in card.get("devices") or []:
        pos = {k: float(d["position"][k]) for k in ("x", "y", "z")}
        ini = d.get("initial") or {}
        on = ini.get("on", ini.get(True, False))
        objs.append({"objectId": d["object_id"], "objectType": d["object_type"], "center": dict(pos, y=pos["y"] + 0.3), "position": pos,
                     "isToggled": bool(on), "isOpen": bool(ini.get("open")), "toggleable": "power" in (d.get("controls") or []),
                     "openable": "open" in (d.get("controls") or []), "openness": 1.0 if ini.get("open") else 0.0,
                     "parentReceptacles": None, "size": {"x": 0.4, "y": 0.6, "z": 0.4}, "controlledObjects": None, "isCooked": False})
    for f in card.get("furniture") or []:
        pos = {k: float(f["position"][k]) for k in ("x", "y", "z")}
        objs.append({"objectId": f["object_id"], "objectType": f["object_type"], "center": dict(pos, y=pos["y"] + 0.4), "position": pos,
                     "isToggled": False, "isOpen": False, "toggleable": False, "openable": False, "openness": 0.0,
                     "parentReceptacles": None, "size": {"x": 0.8, "y": 0.8, "z": 0.8}, "controlledObjects": None, "isCooked": False})
    pts = [(o["position"]["x"], o["position"]["z"]) for o in objs] + [(r["pose"]["x"], r["pose"]["z"]) for r in card.get("rooms") or [] if r.get("pose")]
    grid = set()
    for x, z in pts:
        for i in range(-8, 9):
            for j in range(-8, 9):
                gx, gz = round(round((x + i * 0.25) * 4) / 4, 2), round(round((z + j * 0.25) * 4) / 4, 2)
                if all(math.hypot(gx - a, gz - b) >= 0.5 for a, b in pts[:len(objs)]):
                    grid.add((gx, gz))
    reach = [{"x": gx, "y": 0.9009991884231567, "z": gz} for gx, gz in sorted(grid)]
    return {"_provenance": f"built from the home card {p.name} (fake world only)", "scene": home, "objects": objs, "reachable": reach}


class FakeWorld:
    kind = "fake"

    def __init__(self, width: int = 1280, height: int = 720, vfov_deg: float = 60.0, delay_s: float = 0.0) -> None:
        self.width, self.height, self.vis = width, height, 8.0
        self.vfov = vfov_deg
        self.delay_s = delay_s
        self.scene: Optional[str] = None
        self.objs: dict[str, dict] = {}
        self.reach: list = []
        self.agent = {"x": 0.0, "y": 0.9101, "z": 0.0}
        self.yaw = 0.0
        self.horizon = 0.0
        self.held: Optional[str] = None
        self.versions = {"fake": "3"}
        self.overlay: list = []

    def _sleep(self) -> None:
        if self.delay_s > 0:
            time.sleep(self.delay_s)

    def start(self, width: int = 1280, height: int = 720, visibility: float = 8.0, scene: Optional[str] = None,
                 fov: Optional[float] = None, **kw: Any) -> dict:
        self.width, self.height, self.vis = width, height, visibility
        if fov:
            self.vfov = float(fov)
        return {"ok": True, "versions": self.versions, "fov": self.vfov, "width": width, "height": height}

    def reset(self, scene: str, seed: Optional[int]) -> dict:
        fx = load_fixture(scene)
        self.scene = scene
        self.objs = {o["objectId"]: copy.deepcopy(o) for o in fx["objects"]}
        self.reach = list(fx["reachable"])
        self.held = None
        return {"ok": True, "steps": [], "objects": self.objects(), "reachable": self.reach}

    def camera(self) -> dict:
        return {"x": self.agent["x"], "y": self.agent["y"] + CAMERA_DY, "z": self.agent["z"]}

    def objects(self, types: Optional[list] = None) -> list:
        rows = [copy.deepcopy(o) for o in self.objs.values() if not types or o["objectType"] in types]
        cam = self.camera()
        for o in rows:
            c = o["center"]
            uvd = project_fov(cam, self.yaw, self.horizon, c, self.width, self.height, self.vfov)
            o["distance"] = round(math.dist((cam["x"], cam["y"], cam["z"]), (c["x"], c["y"], c["z"])), 3)
            o["visible"] = bool(uvd and 0 <= uvd[0] <= 1 and 0 <= uvd[1] <= 1 and o["distance"] <= self.vis and not o.get("hidden"))
        return rows

    def pose(self, x: float, y: float, z: float, yaw: float, horizon: float, force: bool = False) -> dict:
        self._sleep()
        self.agent = {"x": x, "y": y, "z": z}
        self.yaw, self.horizon = yaw % 360, horizon
        return {"ok": True, "error": "", "agent": dict(self.agent), "rotation": {"x": 0, "y": self.yaw, "z": 0},
                "horizon": horizon, "camera": self.camera()}

    def render(self, path: str, quality: int = 95, fov: Optional[float] = None, yaw: Optional[float] = None,
                  horizon: Optional[float] = None, with_objects: bool = False, masks: Optional[list] = None) -> dict:
        from PIL import Image, ImageDraw

        self._sleep()
        vf = fov if fov is not None else self.vfov
        yw = yaw if yaw is not None else self.yaw
        hz = horizon if horizon is not None else self.horizon
        img = Image.new("RGB", (self.width, self.height), (120, 118, 112))
        d = ImageDraw.Draw(img)
        d.rectangle([0, int(self.height * 0.62), self.width, self.height], fill=(95, 80, 65))  # floor band
        cam = self.camera()
        rows = []
        for o in self.objs.values():
            if o.get("hidden"):
                continue
            uvd = project_fov(cam, yw, hz, o["center"], self.width, self.height, vf)
            if uvd is None or uvd[2] > 12 or uvd[2] < 0.15:  # an object at the lens (a bed seat beside it) is not drawn
                continue
            rows.append((uvd, o))
        fy = (self.height / 2) / math.tan(math.radians(vf / 2))
        levels = {it.get("object_id"): it.get("level") for it in self.overlay if it.get("type") == "light_level"}
        for (u, v, dep), o in sorted(rows, key=lambda r: -r[0][2]):
            r_px = min(fy * RADIUS.get(o["objectType"], 0.1) / dep, 4.0 * self.width)  # PIL draws a huge ellipse for minutes
            col = COLOR.get(o["objectType"], (100, 100, 100))
            if o.get("isToggled"):
                col = (255, 236, 140) if "Lamp" in o["objectType"] or "Light" in o["objectType"] else (90, 150, 230)
                k = LEVEL_GLOW.get(levels.get(o["objectId"]) or 0)
                if k is not None:
                    col = tuple(int(c * k) for c in col)
            if o.get("isOpen"):
                col = tuple(min(255, c + 90) for c in col)
            cx, cy = u * self.width, v * self.height
            d.ellipse([cx - r_px, cy - r_px, cx + r_px, cy + r_px], fill=col)
        if self.overlay:  # fault cues, the same drawing code as the real sidecar's frames
            from homeworld.sim import overlay_draw as od

            vis = {o["objectId"] for o in self.objects() if o["visible"]}
            img = od.draw_items(img, self.overlay, od.Camera({**cam, "yaw": yw, "horizon": hz}, yw, hz, vf, self.width, self.height), vis)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="JPEG", quality=quality)
        data = Path(path).read_bytes()
        out = {"ok": True, "path": str(path), "sha256": hashlib.sha256(data).hexdigest(), "width": self.width,
               "height": self.height, "fov_applied": fov is not None}
        if with_objects:
            out["objects"] = self.objects()
        return out

    def act(self, op: str, object_id: Optional[str] = None, **args: Any) -> dict:
        self._sleep()
        o = self.objs.get(object_id or "")
        if o is None:
            return {"ok": False, "error": f"no object {object_id}"}
        if op in ("ToggleObjectOn", "ToggleObjectOff"):
            if not o.get("toggleable"):
                return {"ok": False, "error": "not toggleable"}
            o["isToggled"] = op == "ToggleObjectOn"
        elif op == "OpenObject":
            o["openness"] = float(args.get("openness", 1.0))
            o["isOpen"] = o["openness"] > 0
        elif op == "CloseObject":
            o["openness"], o["isOpen"] = 0.0, False
        elif op == "PickupObject":
            self.held = object_id
            o["parentReceptacles"] = []
        elif op == "PutObject":
            if self.held is None:
                return {"ok": False, "error": "nothing held"}
            h = self.objs[self.held]
            c = o["center"]
            h["center"] = {"x": c["x"], "y": c["y"] + 0.05, "z": c["z"]}
            h["parentReceptacles"] = [object_id] + list(o.get("parentReceptacles") or [])
            self.held = None
        else:
            return {"ok": False, "error": f"the fake world does not do {op}"}
        return {"ok": True, "error": ""}

    def set_overlay(self, items: list) -> dict:
        self.overlay = copy.deepcopy(list(items))
        return {"ok": True, "n": len(self.overlay)}

    def place(self, object_id: str, on: str, offset: Optional[list] = None) -> dict:
        """Move an object onto a receptacle (id or type), centred plus offset [dx, dz]; no physics."""
        o = self.objs.get(object_id)
        r = self.objs.get(on) or next((v for k, v in sorted(self.objs.items()) if v["objectType"] == on), None)
        if o is None or r is None:
            return {"ok": False, "error": f"no object {object_id!r} or receptacle {on!r}"}
        dx, dz = (list(offset or [0.0, 0.0]) + [0.0, 0.0])[:2]
        top = r["center"]["y"] + (r.get("size") or {"y": 0.0})["y"] / 2
        h = (o.get("size") or {"y": 0.0})["y"] / 2
        o["center"] = {"x": r["center"]["x"] + dx, "y": top + h, "z": r["center"]["z"] + dz}
        return {"ok": True, "objectId": object_id, "on": r["objectId"], "center": dict(o["center"])}

    def reachable(self) -> list:
        return list(self.reach)

    def stop(self) -> None:
        pass


def stub_walk(reach: list, stops: list, *, speed: float = 0.7, vfov: float = 60.0) -> ScenePath:
    """Stations facing each stop's point, from the reachable point nearest the preferred distance, keeping ``other``
 in the frame when it can; ``stops``: dicts with label, target (a point), other (a point or None), band
 (min, max, preferred), dwell_s."""
    y = reach[0]["y"]
    stations = []
    for st in stops:
        t, o2 = st["target"], st.get("other")
        band = st.get("band") or (1.0, 3.0, 1.8)
        best = None
        for p in reach:
            dd = math.hypot(p["x"] - t["x"], p["z"] - t["z"])
            if not band[0] <= dd <= band[1]:
                continue
            cam = {"x": p["x"], "y": y + CAMERA_DY, "z": p["z"]}
            if o2 is not None:  # aim between the target and the other, target nearer the centre
                mid = {"x": 0.7 * t["x"] + 0.3 * o2["x"], "y": 0.7 * t["y"] + 0.3 * o2["y"], "z": 0.7 * t["z"] + 0.3 * o2["z"]}
                yaw, hz = aim(p, mid, y + CAMERA_DY)
            else:
                yaw, hz = aim(p, t, y + CAMERA_DY)
            score = abs(dd - band[2])
            if o2 is not None:
                for q, need in ((t, 0.12), (o2, 0.05)):
                    uvd = project_fov(cam, yaw, hz, q, 1280, 720, vfov)
                    if not (uvd and need <= uvd[0] <= 1 - need and need <= uvd[1] <= 1 - need):
                        score += 10.0
            if best is None or score < best[0]:
                best = (score, p, yaw, hz)
        if best is None:
            raise RuntimeError(f"no standpoint for {st['label']}")
        _, p, yaw, hz = best
        stations.append(Station(st["label"], p["x"], p["z"], yaw, hz, float(st.get("dwell_s") or 2.0), st.get("target_id"), "", speed=speed))
    return ScenePath("living room", with_vias(stations, reach), y)


H1_LINES = [  # (ask id, station, line): used when the task file gives none
    ("hello", "doorway", "Hi, I just got home."),
    ("this_lamp", "lamps", "Can you turn on this light?"),
    ("tv", "tv", "Can you put the TV on?"),
    ("open", "openable", "Can you open this?"),
    ("other_lamp", "lamps_again", "And can you turn on the other lamp too?"),
    ("close", None, "Great, that's everything, thanks."),
]


class ScriptedUser:
    """The offline scripted user: one line per station in order, spoken once she stands there; answers an assistant
 question once; checks in after a long silence; ends with thanks. ``lines``: (ask id, station or None, text)."""

    kind = "scripted"

    def __init__(self, lines: Optional[list] = None) -> None:
        self.lines = list(lines or H1_LINES)
        self.i = 0
        self.answered: set = set()
        self.checked_in = 0

    def next_line(self, view: dict) -> Optional[dict]:
        last = (view.get("assistant_last") or "").strip()
        if last.endswith("?") and self.i not in self.answered and self.i > 0 and not last.lower().startswith("welcome"):
            self.answered.add(self.i)  # at most one answer per ask
            return {"text": "The one I'm looking at, right in front of me.", "ask": None, "end": False, "kind": "answer"}
        if view.get("reply_owed") and view.get("assistant_silent_s", 0.0) > 12.0 and self.checked_in < 2:
            self.checked_in += 1
            return {"text": "Hello? Are you still there?", "ask": None, "end": False, "kind": "checkin"}
        if self.i >= len(self.lines):
            return None
        ask, station, text = self.lines[self.i]
        if station and view.get("station") != station:
            return None
        self.i += 1
        return {"text": text, "ask": ask, "end": ask == "close", "kind": "close" if ask == "close" else "ask"}
