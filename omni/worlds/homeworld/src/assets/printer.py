# new assets, the inkjet printer as THOR objects: body, access door (lid), front door, four cartridges and a new one
"""Modelled on the HP OfficeJet Pro 9010e user guide (assets/PRINTER.md). Every part is its own SimObject, so each
state is a pose: the lid and the front door turn about their hinges (TeleportObject with a pitch), a cartridge is in
its slot, released (popped 15 mm), on the desk, or held in front of the glasses.

 from assets import printer as PR
 names = PR.ASSETS; runtime.load(c, [BUILD / n for n in names], scene)
 pr = PR.Printer(c, pos={"x": -5.45, "y": 0.62, "z": -0.32}, yaw=180.0) # spawns everything, closed, all in
 pr.lid(open=True); pr.door(open=True)
 pr.cart("k", "released"); pr.cart("k", "desk"); pr.cart("k_new", "hand", cam=pose); pr.cart("k_new", "in", slot="k")
"""
from __future__ import annotations

import math

from . import runtime as rt

ASSETS = ["hw_printer_body", "hw_printer_carriage", "hw_printer_lid", "hw_printer_frontdoor", "hw_cart_c", "hw_cart_m", "hw_cart_y", "hw_cart_k", "hw_cart_k_new"]
W, D, H_BASE = 0.40, 0.32, 0.17
SLOT_X = {"c": 0.036, "m": 0.012, "y": -0.012, "k": -0.036}  # printer-local THOR x (the user facing the printer sees C on the left)
SEAT_Y, SEAT_FRONT = 0.095, 0.028      # cartridge bottom height, front face position (local z, towards the front)
RELEASE = 0.025                         # how far a pressed cartridge springs out
CAR_PARK, CAR_ACCESS = -0.105, 0.0     # carriage x: parked at the user's right while closed, middle when the door opens
LID_OPEN, DOOR_OPEN = -62.0, 88.0      # hinge pitches (THOR rotation x)
DESK_SPOTS = {"c": (0.27, 0.12), "m": (0.30, 0.12), "y": (0.33, 0.12), "k": (0.27, 0.05), "k_new": (0.33, 0.04)}  # local (x, z) on the desk


class Printer:
    def __init__(self, c, pos: dict, yaw: float = 0.0, ids_prefix: str = "hw_"):
        self.c, self.p, self.yaw = c, dict(pos), float(yaw)
        self.ids = {"body": f"{ids_prefix}printer", "lid": f"{ids_prefix}printer_lid", "door": f"{ids_prefix}printer_door",
                    "carriage": f"{ids_prefix}printer_carriage"}
        self.state = {"lid": False, "door": False}
        self.car_x = CAR_PARK
        self.where = {}
        self.spawned = {}
        self.spawned["body"] = rt.spawn(c, "hw_printer_body", self.ids["body"], self.world(0, 0, 0), self.yaw)
        self.spawned["carriage"] = rt.spawn(c, "hw_printer_carriage", self.ids["carriage"], self.world(self.car_x, 0, 0), self.yaw)
        self.spawned["lid"] = rt.spawn(c, "hw_printer_lid", self.ids["lid"], self.world(0, H_BASE, -D / 2), self.yaw)
        self.spawned["door"] = rt.spawn(c, "hw_printer_frontdoor", self.ids["door"], self.world(0, 0.012, D / 2), self.yaw)
        self.carts = {}
        for ch in ("c", "m", "y", "k", "k_new"):
            oid = f"{ids_prefix}cart_{ch}"
            self.carts[ch] = oid
            self.spawned[oid] = rt.spawn(c, f"hw_cart_{ch}", oid, self.world(*self._slot(ch[0])), self.yaw)
            self.cart(ch, "in" if ch != "k_new" else "desk")
        # the new cartridge once its tape is pulled looks like any black one: a second hw_cart_k, shown when seated
        self.carts["k_fresh"] = f"{ids_prefix}cart_k_fresh"
        self.spawned["k_fresh"] = rt.spawn(c, "hw_cart_k", self.carts["k_fresh"], self.world(0.0, 0.0, 0.0), self.yaw)
        rt.show(c, self.carts["k_fresh"], False)

    # ---------------------------------------------------------------- geometry
    def world(self, lx: float, ly: float, lz: float) -> dict:
        """Printer-local THOR coordinates (x, up, z towards the printer's front) to world."""
        a = math.radians(self.yaw)
        return {"x": self.p["x"] + lx * math.cos(a) + lz * math.sin(a), "y": self.p["y"] + ly,
                "z": self.p["z"] - lx * math.sin(a) + lz * math.cos(a)}

    @staticmethod
    def _slot(ch: str, out: float = 0.0, car_x: float = CAR_ACCESS):
        return SLOT_X[ch] + car_x, SEAT_Y, SEAT_FRONT + out

    def _tp(self, oid, pos, pitch=0.0, yaw=None, roll=0.0) -> bool:
        e = self.c.step(action="TeleportObject", objectId=oid, position=pos,
                        rotation={"x": float(pitch), "y": float(self.yaw if yaw is None else yaw), "z": float(roll)},
                        forceAction=True, forceKinematic=True)
        return bool(e.metadata["lastActionSuccess"])

    # ---------------------------------------------------------------- states
    def lid(self, open: bool) -> bool:
        """Open: the door lifts and the carriage moves to the access position (the guide's step 3); closed: it parks."""
        self.state["lid"] = open
        ok = self._tp(self.ids["lid"], self.world(0, H_BASE, -D / 2), LID_OPEN if open else 0.0)
        self.carriage(CAR_ACCESS if open else CAR_PARK)
        return ok

    def carriage(self, x: float) -> bool:
        """Slide the carriage (and every seated or released cartridge) to x along the rail; call with in-between
 values over a few frames to show it moving."""
        self.car_x = float(x)
        ok = self._tp(self.ids["carriage"], self.world(self.car_x, 0, 0))
        for ch, (where, slot) in self.where.items():
            if where in ("in", "released"):
                self.cart(ch, where, slot=slot)
        return ok

    def door(self, open: bool) -> bool:
        self.state["door"] = open
        return self._tp(self.ids["door"], self.world(0, 0.012, D / 2), DOOR_OPEN if open else 0.0)

    def cart(self, ch: str, where: str, slot: str = None, cam: dict = None) -> bool:
        """where: in | released | desk | hand | away. slot: which slot (default its own colour; k_new goes to k).
 hand: cam = {x, y, z, yaw, horizon} of the glasses; the cartridge is held 0.32 m ahead, low right, front up."""
        s = slot or ch[0]
        if ch == "k_new" and where in ("in", "released"):  # the tape is pulled before it goes in: the fresh copy goes in
            rt.show(self.c, self.carts["k_new"], False)
            self.where.pop("k_new", None)
            ch = "k_fresh"
        elif ch == "k_new" and "k_fresh" in self.carts:
            rt.show(self.c, self.carts["k_fresh"], False)
            self.where.pop("k_fresh", None)
        oid = self.carts[ch]
        self.where[ch] = (where, s)
        if where in ("in", "released"):
            rt.show(self.c, oid, True)
            return self._tp(oid, self.world(*self._slot(s, RELEASE if where == "released" else 0.0, self.car_x)))
        if where == "desk":
            rt.show(self.c, oid, True)
            lx, lz = DESK_SPOTS[ch]
            return self._tp(oid, self.world(lx, 0.0, lz), yaw=self.yaw + 90.0, roll=0.0)
        if where == "hand":
            rt.show(self.c, oid, True)
            y, h = math.radians(cam["yaw"]), math.radians(cam["horizon"])
            f = (math.sin(y) * math.cos(h), -math.sin(h), math.cos(y) * math.cos(h))
            r = (math.cos(y), 0.0, -math.sin(y))
            d, dr, dd = 0.32, 0.07, 0.10
            pos = {"x": cam["x"] + f[0] * d + r[0] * dr, "y": cam["y"] + f[1] * d - dd, "z": cam["z"] + f[2] * d + r[2] * dr}
            # front face (local +z) towards the eye, tilted so the top label shows too
            return self._tp(oid, pos, pitch=35.0, yaw=cam["yaw"] + 180.0)
        if where == "away":
            return rt.show(self.c, oid, False)
        raise ValueError(where)
