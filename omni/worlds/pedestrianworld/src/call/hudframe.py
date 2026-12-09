# the glasses HUD on a call frame: the route's turn card (the guide), the label-free mini-map, the arrival pill, the arrived badge, the status bar and the cards, drawn after capture from the record (src/hud)
"""``Hud(world, task).draw(jpeg, state)`` returns the frame the assistant gets: the clean glasses frame with the HUD
drawn on it, and a record of what was drawn.

In plain words: the glasses' overlay is painted onto each picture after the 3D city drew it, the way the smart home
paints its pop-up cards. Everything it needs is in the call's record (where the walker stood,
where the camera looked, the route set, the cards showing, the story's clock), so the 1 fps frames of the call and the
24 fps replay are painted by the same function from the same rows. The user simulator gets the clean frame.

``state``: {t, x, z, heading, camera {eye, dir, fov}, route [[x, z], ...] or None, route_t, route_turns, cards [{id,
app, title, body, style}], arrived {t, side} or None}. With no route the navigation widgets are off (nothing to show),
as a walking app is before a destination.

The widgets: the
guide (top left: the next turn's arrow and metres, "Turn left now" within 5 m, "Continue" with no turn left,
"Arriving" in the last metres), the arrival pill and the label-free mini-map (bottom right, plain map colours), the
arrived badge (top centre, for ARRIVED_SHOW_S after the stop counted, with the side the door is on; the guide and the
arrival pill go away then, until the next route), the newest card (top right) and the status bar (bottom left: the
story's clock, signal and battery). No street name is drawn anywhere. ``state["arrived"]`` comes from the record's
``stop_arrived`` event, so the call's frames and the replay draw the same badge at the same moment.
"""
from __future__ import annotations

import os
import io
import math
from pathlib import Path
from typing import Any, Optional

from PIL import Image

from pedestrianworld.hud import cards as C
from pedestrianworld.hud.geo import CityMap, Pose, Route
from pedestrianworld.hud.glass import vignette

CLOCK0 = 9 * 3600 + 41 * 60   # the story's clock at the call's start (9:41 AM), as the HUD prototype
ARRIVED_SHOW_S = 6.0          # the arrived badge stays this long after the stop counted
BATTERY = 0.78                # the status bar's battery and signal (fixed: nothing in a task drains them)
BARS = 4
PACE = 1.4                    # metres a second, the arrival estimate
ZOOM_IN = 0.45   # zoom_map "in": the map shows 0.45 of its usual radius (B: 90 m to about 40 m)
BOX = (-700.0, -700.0, 600.0, 600.0)   # plan metres the mini-map's city is loaded for (the task zone and 400 m round it)


def clock(t: float) -> str:
    s = int(CLOCK0 + t)
    h, m = s // 3600, (s // 60) % 60
    return f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


def round_m(m: float) -> str:
    return f"{int(round(m / 5.0) * 5)} m" if m >= 10 else "Now"


class Hud:
    def __init__(self, release_geojson: Path, hud: Optional[dict] = None, width: int = 1280, height: int = 720,
                 pace: float = PACE, minimap: Optional[str] = None) -> None:
        # the mini-map variant: the argument, else hud: {minimap:...} in the task, else the
        # PEDESTRIANWORLD_MINIMAP environment variable, else B 
        import os
        self.minimap = minimap or (hud or {}).get("minimap") or os.environ.get("PEDESTRIANWORLD_MINIMAP") or None
        C.mm_variant(self.minimap)   # fail early on a wrong name
        self.city = CityMap(Path(release_geojson), BOX)
        h = hud or {}
        on = lambda k, default="on": str(h.get(k, default)).lower() in ("on", "true", "1", "auto")  # noqa: E731
        # the top-left turn card ("20 m, Turn right") is off in every task: the agent guides the user, and the
        # card's left or right came from the user's true heading (a hint). A task can still set hud: {nav: on}.
        self.nav_on, self.map_on, self.eta_on = on("nav", "off"), on("map"), on("eta")
        if os.environ.get("PEDESTRIANWORLD_HUD_NAV", "off").lower() != "on":
            self.nav_on = False   # world-wide: no task shows the turn card; the env variable is for an ablation only
        if os.environ.get("PEDESTRIANWORLD_HUD_ETA", "off").lower() != "on":
            self.eta_on = False   # the "Arrive 9:42 AM, 1 min, 62 m" pill is off too: the agent guides the user
        self.arrived_on, self.status_on, self.cards_on = on("arrived"), on("status"), on("cards")
        # hud.turn_around_card: false turns the glasses' "Turn around" card off ; default on
        self.turn_around_on = str(h.get("turn_around_card", True)).lower() in ("on", "true", "1", "auto", "yes")
        self.w, self.h = width, height
        self.pace = float(pace)   # the walker's own pace for the arrival estimate (walk_speed_factor)
        self._route_key: Any = None
        self._route: Optional[Route] = None

    def _route_of(self, pts: Optional[list]) -> Optional[Route]:
        if not pts or len(pts) < 2:
            return None
        key = (len(pts), tuple(pts[0]), tuple(pts[-1]))
        if key != self._route_key:
            self._route_key, self._route = key, Route([tuple(p) for p in pts])
        return self._route

    @staticmethod
    def _route_behind(route: Route, pose: Pose, heading: float) -> bool:
        """ the route's way on from the walker's place (the next 8 m of it) points more than 120 degrees away from
 the way the walker faces, on the route (within 12 m), else the way back to it."""
        i, along = route.locate(pose.x, pose.z)
        d_off = min(math.dist((pose.x, pose.z), q) for q in route.pts[max(0, i):i + 2])
        if route.length - along < 12.0 or d_off > 150.0:
            return False

        def at(m: float) -> tuple:
            m = max(0.0, min(route.length, m))
            for k in range(len(route.pts) - 1):
                if route.cum[k + 1] >= m:
                    L = (route.cum[k + 1] - route.cum[k]) or 1e-9
                    f = (m - route.cum[k]) / L
                    return (route.pts[k][0] + f * (route.pts[k + 1][0] - route.pts[k][0]), route.pts[k][1] + f * (route.pts[k + 1][1] - route.pts[k][1]))
            return route.pts[-1]

        a, b = at(along), at(along + 8.0)
        if d_off > 12.0:
            a, b = (pose.x, pose.z), at(along)   # off the route: the way back to it (a user who walked away from it keeps seeing "Turn around")
        if math.dist(a, b) < 3.0:
            return False
        want = math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360
        return abs((want - heading + 540) % 360 - 180) > 120.0

    def _mm_note(self) -> dict:
        """ nothing extra in the record for "today"; a variant records its name and zoom."""
        if not self.minimap:
            return {}
        return {"variant": str(self.minimap).upper(), "radius_m": C.mm_variant(self.minimap)["radius"]}

    def draw_image(self, img: Image.Image, state: dict) -> tuple:
        cam = state.get("camera") or {}
        pose = Pose(t=float(state.get("t") or 0.0), x=float(state["x"]), z=float(state["z"]), eye=tuple(cam.get("eye") or (state["x"], 1.65, state["z"])),
                    dir=tuple(cam.get("dir") or (math.sin(math.radians(state.get("heading") or 0)), 0.0, -math.cos(math.radians(state.get("heading") or 0)))),
                    fov=float(cam.get("fov") or 55), width=img.size[0], height=img.size[1])
        drawn: dict = {"widgets": []}
        img = vignette(img.convert("RGB"))
        route = self._route_of(state.get("route"))
        arr = state.get("arrived") or None
        t = float(state.get("t") or 0.0)
        done = bool(arr and route is not None and float(arr["t"]) >= float(state.get("route_t") or -1e9) and t >= float(arr["t"]))
        if done:
            route = None   # the stop counted: the route's guide and arrival pill go, until the next route is set
        if route is not None:
            left = route.remaining(pose.x, pose.z)
            nav = {"remaining_m": round(float(left), 1), "eta_s": round(float(left) / self.pace, 1), "arrive": clock(pose.t + left / self.pace)}
            turns = state.get("route_turns")
            if turns is not None:
                # the route's own turns (nav.routes steps: jogs to a zebra folded in), [[metres along, side], ...]
                _, along = route.locate(pose.x, pose.z)
                nxt = next(((m, sd) for m, sd in turns if m > along - 1.0), None)
                if nxt:
                    nav.update(turn_m=round(max(0.0, nxt[0] - along), 1), side=nxt[1])
            else:
                turn = route.next_turn(pose.x, pose.z)
                if turn:
                    nav.update(turn_m=round(turn["metres"], 1), side=turn["side"])
            drawn["nav"] = nav
            if self.eta_on:
                mins = max(1, round(nav["eta_s"] / 60))
                img = C.pill(img, (1016 * img.size[0] / 1280, img.size[1] - 70), f"Arrive {nav['arrive']}",
                             f"{mins} min  {int(nav['remaining_m'])} m", icon="arrive", anchor="right")
                drawn["widgets"].append({"kind": "eta", "arrive": nav["arrive"], "min": mins, "m": int(nav["remaining_m"])})
            if self.nav_on:
                if self.turn_around_on and left >= 8 and self._route_behind(route, pose, float(state.get("heading") or pose.bearing)):   # hud.turn_around_card
                    # m01_g1..g3: a maps app tells a user who faces away from the route to turn round; Gemini sent a user who
                    # faced west "toward Lexington Avenue" three calls running without reading the facing from the picture
                    img = C.guidance(img, "reroute", "Now", "Turn around")
                    drawn["widgets"].append({"kind": "guide", "arrow": "uturn", "distance": "Now", "line": "Turn around"})
                elif left < 8:
                    img = C.guidance(img, "arrive", "Now", "Arriving")
                    drawn["widgets"].append({"kind": "guide", "arrow": "arrive", "distance": "Now", "line": "Arriving"})
                elif nav.get("turn_m") is not None:
                    line = f"Turn {nav['side']}" + (" now" if nav["turn_m"] < 5 else "")
                    img = C.guidance(img, nav["side"], round_m(nav["turn_m"]), line)
                    drawn["widgets"].append({"kind": "guide", "arrow": nav["side"], "distance": round_m(nav["turn_m"]), "line": line})
                else:
                    img = C.guidance(img, "straight", round_m(left), "Continue straight")
                    drawn["widgets"].append({"kind": "guide", "arrow": "straight", "distance": round_m(left), "line": "Continue straight"})
            if self.map_on:
                img = C.minimap(img, pose, self.city, route, heading=float(state.get("heading") or pose.bearing), variant=self.minimap,
                            zoom=ZOOM_IN if state.get("map_zoom") == "in" else 1.0)
                drawn["widgets"].append({"kind": "minimap", "radius_m": 200, "diameter_px": 220, **self._mm_note(), "zoom": state.get("map_zoom") or "out"})
        elif self.map_on:
            # no route yet: the mini-map still shows where the walker is (no line on it)
            img = C.minimap(img, pose, self.city, Route([(pose.x, pose.z), (pose.x + 0.01, pose.z)]),
                            heading=float(state.get("heading") or pose.bearing), variant=self.minimap,
                            zoom=ZOOM_IN if state.get("map_zoom") == "in" else 1.0)
            drawn["widgets"].append({"kind": "minimap", "radius_m": 200, "diameter_px": 220, "route": None, **self._mm_note(), "zoom": state.get("map_zoom") or "out"})
        if self.arrived_on and arr and 0.0 <= t - float(arr["t"]) < ARRIVED_SHOW_S:
            side = arr.get("side") or "ahead"
            sub = "on your " + side if side in ("left", "right") else "ahead"
            img = C.pill(img, (640 * img.size[0] / 1280, 26 * img.size[1] / 720), "Arrived", sub, icon="arrive", anchor="center", big=True)
            drawn["widgets"].append({"kind": "arrived", "side": side, "since_s": round(t - float(arr["t"]), 2)})
        if self.status_on:
            ck = clock(t)
            img = C.pill(img, (28 * img.size[0] / 1280, img.size[1] - 70), ck, battery=BATTERY, bars=BARS)
            drawn["widgets"].append({"kind": "status", "clock": ck, "battery": BATTERY})
        for c in (state.get("cards") or [])[-1:] if self.cards_on else []:   # the newest card only, as the smart home
            img = C.notification(img, c.get("app") or "Messages", c.get("title") or "", c.get("body") or "", style=c.get("style") or "messages")
            drawn["widgets"].append({"kind": "notification", "id": c.get("id")})
        return img, drawn

    def draw(self, jpeg: bytes, state: dict, quality: int = 95) -> tuple:
        img = Image.open(io.BytesIO(jpeg))
        img.load()
        out, drawn = self.draw_image(img, state)
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=quality)
        return buf.getvalue(), drawn
