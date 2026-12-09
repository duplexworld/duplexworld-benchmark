# new assets, ArchitecTHOR-Test-03 (the tasks' house): floor lamp cord and socket, power strip, TV picture,
# popcorn in the microwave, a ceiling light per room. Placements in THOR world metres; surfaces measured with depth.
"""The back wall of the living room is at z = -3.0716 (measured; the task cues said -2.99, which is inside the wall).
Values follow the cue geometry: lamp socket x 0.8, y 0.3; strip_1 at (2.3, -2.15) with its socket at x 2.15."""
from __future__ import annotations

import math

SCENE = "ArchitecTHOR-Test-03"
WALL_Z = -3.0716
PLATE_SCALE = 1.2
LOWER = 0.024 * PLATE_SCALE          # the lower receptacle sits this far below the plate centre
PLUG_OUT = 0.0072 * PLATE_SCALE + 0.004 * PLATE_SCALE + 0.026 * 1.2 / 2 + 0.001  # plug centre in front of the wall


def socket(x, y=0.30):
    return {"x": x, "y": y, "z": WALL_Z + 0.002, "yaw": 0.0}


SOCKET_LAMP, SOCKET_STRIP = socket(0.80), socket(2.15)


def seated_plug(s):
    return {"pos": [s["x"], s["y"] - LOWER, WALL_Z + PLUG_OUT], "forward": [0.0, 0.0, -1.0], "up": [0.0, 1.0, 0.0]}


def up_the_wall(s):
    """Floor to the seated plug's back: along the skirting, up the wall, out to the plug."""
    x, y = s["x"], s["y"] - LOWER
    return [[x - 0.015, 0.004, WALL_Z + 0.012], [x - 0.008, 0.06, WALL_Z + 0.008], [x - 0.004, 0.18, WALL_Z + 0.010],
            [x, y - 0.035, WALL_Z + 0.026]]


HUB = [0.32, 0.46, -2.76]  # the floor lamp's tripod hub, where its cord leaves the lamp
_DROP = [HUB, [0.33, 0.30, -2.775], [0.345, 0.10, -2.79], [0.36, 0.004, -2.82]]
LAMP_PLUGGED = _DROP + [[0.50, 0.004, -2.95], [0.70, 0.004, -3.03], [0.775, 0.004, -3.055]] + up_the_wall(SOCKET_LAMP)
LAMP_REST = {"pos": [1.00, 0.0216, -2.62], "forward": [0.957, 0.0, 0.29], "up": [0.0, 1.0, 0.0]}
LAMP_UNPLUGGED = _DROP + [[0.55, 0.004, -2.80], [0.80, 0.004, -2.70], [0.93, 0.004, -2.645]]

STRIP_POS, STRIP_YAW = [2.30, 0.0, -2.15], 0.0
STRIP_CORD = [[2.13, 0.014, -2.15], [2.05, 0.004, -2.22], [2.00, 0.004, -2.60], [2.02, 0.004, -2.98], [2.10, 0.004, -3.055]] + up_the_wall(SOCKET_STRIP)[1:]
TV_CORD = [[2.70, 0.85, -2.74], [2.70, 0.80, -2.95], [2.70, 0.745, -3.05], [2.70, 0.40, -3.058], [2.70, 0.004, -3.055],
           [2.30, 0.004, -3.04], [2.06, 0.004, -2.90], [2.02, 0.004, -2.45], [2.12, 0.004, -2.20], [2.17, 0.06, -2.162]]

TV_SCREEN = {"pos": {"x": 2.56, "y": 1.252, "z": -2.656}, "w": 0.89, "h": 0.47}   # screen plane z -2.657 (depth)
POPCORN = {"pos": {"x": 1.62, "y": 1.425, "z": 1.47}, "yaw": 0.0}                  # inside Microwave|+01.70|+01.39|+01.47
CEILING = {  # per room: the scene's fixture (its Spot and Point light) and where our dome and hidden lamps go
    "living_room_1": {"fixture": [3.33, 2.27, -0.07]},
    "kitchen_5": {"fixture": [1.54, 2.27, 1.82]},
    "bedroom_3": {"fixture": [-3.61, 2.33, -1.33]},
    "bathroom_2": {"fixture": [-1.55, 2.33, 3.48]},
}

PLACE = {
    "hw_socket_lamp": {"asset": "hw_socket_plate", "pos": {k: SOCKET_LAMP[k] for k in "xyz"}, "yaw": 0.0},
    "hw_socket_strip": {"asset": "hw_socket_plate", "pos": {k: SOCKET_STRIP[k] for k in "xyz"}, "yaw": 0.0},
}


def spec() -> dict:
    tex = str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets/textures")
    sp = seated_plug(SOCKET_LAMP)
    a = [{"name": "hw_socket_plate", "kind": "socket_plate", "scale": PLATE_SCALE},
         {"name": "hw_floorlamp_cord_plugged", "kind": "lamp_cord", "pivot": sp["pos"], "path": LAMP_PLUGGED, "plug": sp, "color": "white"},
         {"name": "hw_floorlamp_cord_unplugged", "kind": "lamp_cord", "pivot": LAMP_REST["pos"], "path": LAMP_UNPLUGGED, "plug": LAMP_REST, "color": "white"}]
    for st in ("on", "off"):
        a.append({"name": f"hw_strip1_{st}", "kind": "power_strip", "state": st, "pivot": STRIP_POS, "yaw": STRIP_YAW,
                  "socket_plug": seated_plug(SOCKET_STRIP), "path": STRIP_CORD, "device_path": TV_CORD})
    a.append({"name": "hw_tv_news", "kind": "tv_screen", "w": TV_SCREEN["w"], "h": TV_SCREEN["h"], "image": f"{tex}/tv_news.png", "glow": 0.9})
    a.append({"name": "hw_popcorn_bag", "kind": "popcorn_bag"})
    a.append({"name": "hw_ceiling_dome", "kind": "ceiling_dome", "r": 0.17, "h": 0.08})
    return {"scene": SCENE, "assets": a}


if __name__ == "__main__":
    import json

    print(json.dumps(spec(), indent=1))
