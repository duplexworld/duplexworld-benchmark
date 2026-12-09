# new assets, the night bedroom of ArchitecTHOR-Test-01: where every custom object goes, and the Blender spec
"""One source of truth for the bedroom hero task's placements (THOR world coordinates, metres).

 python scripts/assets/bedroom_spec.py > worlds/homeworld/data/assets/specs/bedroom.json (a wrapper of this module)

The nightstand is SideTable|-05.73|+00.00|-01.28 (box x -6.005..-5.555, z -1.52..-1.04, top y 0.52); the bed is
Bed|-04.98|+00.00|-02.36 (headboard against the wall x = -6.176). The wall socket is on that wall beside the nightstand.
"""
from __future__ import annotations

import json

SCENE = "ArchitecTHOR-Test-01"
TOP = 0.525  # nightstand top plus 5 mm
WALL_X = -6.176  # the headboard wall's surface, measured with THOR's depth image (the window frame centre is at -6.22)
SOCKET = {"x": WALL_X + 0.002, "y": 0.62, "z": -0.68, "yaw": 90.0}  # plate pivot (back centre), front facing +x; just above the
# nightstand top so it shows from the bed over the nightstand (at 0.30 the nightstand hides it)
PLATE_SCALE = 1.2
LOWER_Y = SOCKET["y"] - 0.024 * PLATE_SCALE  # the lower receptacle's centre
PLUG_HALF = 0.026 * 1.2 / 2

PLACE = {
    # THOR's own objects, spawned from the procedural asset database (real point lights, ToggleObjectOn and Off)
    "hw_bedside_lamp": {"asset": "Desk_Lamp_1", "pos": {"x": -5.70, "y": TOP, "z": -1.37}, "yaw": 0.0},
    "hw_corner_lamp": {"asset": "Floor_Lamp_1", "pos": {"x": -2.62, "y": 0.0, "z": -2.85}, "yaw": 0.0},
    # Blender assets
    "hw_socket_bed": {"asset": "hw_socket_plate", "pos": {"x": SOCKET["x"], "y": SOCKET["y"], "z": SOCKET["z"]}, "yaw": SOCKET["yaw"]},
    "hw_speaker": {"asset": "hw_speaker_{state}", "pos": {"x": -5.88, "y": TOP, "z": -1.46}, "yaw": 0.0},
}
# night: roller blinds pulled down over the bedroom's two windows (ArchitecTHOR has no THOR Blinds; THOR's Blinds_1
# spawns closed but its OpenObject and CloseObject hang on 5.0.0). Window|-06.22|+01.33|-02.17 spans z -2.17..-0.95,
# y 1.33..1.94; Window|-06.22|+01.34|+00.98 spans z 0.98..2.20, y 1.34..1.94. Pivot: the roller housing on the wall.
BLINDS = {
    "hw_blind_w1": {"asset": "hw_roller_blind", "pos": {"x": WALL_X + 0.02, "y": 1.99, "z": -1.56}, "yaw": 90.0},
    "hw_blind_w2": {"asset": "hw_roller_blind", "pos": {"x": WALL_X + 0.02, "y": 1.99, "z": 1.59}, "yaw": 90.0},
}
FREEZE = ["Bed|-04.98|+00.00|-02.36", "SideTable|-05.73|+00.00|-01.28", "Desk|-05.52|00.00|-00.30", "Pillow|-05.57|+00.66|-02.30"]
SCENE_LIGHTS = 0.0  # night: the scene's own lights (sun, ceiling, its lamps) scaled by this, one RandomizeLighting step

# the scene's alarm clock stands where the lamp goes and hides the socket: it moves to the desk (Desk|-05.52|00.00|-00.30, top 0.62)
CLOCK_MOVE = {"objectType": "AlarmClock", "near_x_below": -5.0, "pos": {"x": -5.55, "y": 0.625, "z": -0.42}, "yaw": 90.0}

# the cord leaves the lamp base, crosses the top to the front edge near the far corner, hangs down beside the
# nightstand to the floor; unplugged it ends in a plug lying on the floor in front of the wall socket, plugged in it
# runs along the floor to the wall and up into the socket's lower receptacle
_COMMON = [[-5.665, 0.531, -1.30], [-5.62, 0.530, -1.17], [-5.585, 0.529, -1.09], [-5.548, 0.515, -1.062],
           [-5.538, 0.40, -1.05], [-5.528, 0.20, -1.03], [-5.515, 0.05, -1.00], [-5.50, 0.0045, -0.95]]
UNPLUG_PLUG = {"pos": [-5.57, 0.0216, -0.76], "forward": [-0.97, 0.0, 0.24], "up": [0.0, 1.0, 0.0]}
PLUGGED_PLUG = {"pos": [WALL_X + 0.0072 * PLATE_SCALE + 0.004 * PLATE_SCALE + PLUG_HALF + 0.001, LOWER_Y, SOCKET["z"]],
                "forward": [-1.0, 0.0, 0.0], "up": [0.0, 1.0, 0.0]}
CORD_UNPLUGGED = _COMMON + [[-5.47, 0.0045, -0.86], [-5.47, 0.0045, -0.80], [-5.505, 0.0045, -0.77]]
CORD_PLUGGED = _COMMON + [[-5.56, 0.0045, -0.86], [-5.85, 0.0045, -0.74], [WALL_X + 0.05, 0.0045, -0.70], [WALL_X + 0.010, 0.05, -0.688],
                          [WALL_X + 0.008, 0.30, -0.683], [WALL_X + 0.012, 0.50, -0.681], [WALL_X + 0.026, LOWER_Y - 0.035, SOCKET["z"]]]


def spec() -> dict:
    tex = str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets/textures/speaker_fabric.png")
    assets = [{"name": "hw_socket_plate", "kind": "socket_plate", "scale": PLATE_SCALE}]
    for st in ("off", "idle", "playing"):
        assets.append({"name": f"hw_speaker_{st}", "kind": "smart_speaker", "state": st, "fabric_tex": tex})
    assets.append({"name": "hw_roller_blind", "kind": "roller_blind", "w": 1.30, "h": 0.67,
                   "tex": str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets/textures/blind_fabric.png")})
    assets.append({"name": "hw_bedlamp_cord_unplugged", "kind": "lamp_cord", "pivot": UNPLUG_PLUG["pos"], "path": CORD_UNPLUGGED,
                   "plug": UNPLUG_PLUG, "color": "white"})
    assets.append({"name": "hw_bedlamp_cord_plugged", "kind": "lamp_cord", "pivot": PLUGGED_PLUG["pos"], "path": CORD_PLUGGED,
                   "plug": PLUGGED_PLUG, "color": "white"})
    return {"scene": SCENE, "assets": assets, "place": PLACE}


if __name__ == "__main__":
    print(json.dumps(spec(), indent=1))
