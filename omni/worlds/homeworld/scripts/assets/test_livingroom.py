# new assets, ArchitecTHOR-Test-03: floor lamp cord and socket, power strip on and off, TV picture, popcorn in the
# microwave, per-room ceiling light (night composite), from glasses-height views
"""Writes <ASSETS_DIR>/livingroom/*.png and livingroom.json. Run on either build (run_v500.sh or run_b92.sh)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from assets import lab, livingroom_spec as S, runtime as rt  # noqa: E402

BUILD = Path("worlds/homeworld/data/assets/build_lr")
OUT = {}
D = lab.OUT / "livingroom"
EYE = 1.575
VIEWS = {  # x, z, yaw, horizon (standing user, glasses at 1.575 m)
    "card": (4.0, -1.25, 251.8, 22.2),
    "lamp": (1.30, -1.75, 222.0, 32.0),
    "strip": (2.20, -1.30, 180.0, 50.0),
    "tv": (2.56, -0.90, 180.0, 10.0),
    "microwave": (1.62, 2.30, 180.0, 12.0),
    "living_inside": (3.0, -1.6, 330.0, -10.0),
    "living_doorway": (0.25, -0.55, 95.0, 0.0),
}


def view(c, k):
    x, z, yaw, hz = VIEWS[k]
    return lab.pose(c, x, z, yaw, hz, y=EYE - lab.CAMERA_DY)


def shot(c, name, k):
    e = view(c, k)
    OUT[name] = {"path": lab.save(e, f"{name}.png", sub="livingroom"),
                 "visible": sorted(o["objectId"] for o in e.metadata["objects"] if o["objectId"].startswith("hw_") and o["visible"])}
    return e


c, xp = lab.start(scene=S.SCENE)
try:
    names = sorted(p.name for p in BUILD.iterdir() if (p / f"{p.name}.json").exists())
    OUT["load"] = rt.load(c, [BUILD / n for n in names], S.SCENE)
    sp = OUT["spawn"] = {}
    for oid, p in S.PLACE.items():
        sp[oid] = rt.spawn(c, p["asset"], oid, p["pos"], p["yaw"])
    pl = S.seated_plug(S.SOCKET_LAMP)["pos"]
    sp["hw_lampcord_plugged"] = rt.spawn(c, "hw_floorlamp_cord_plugged", "hw_lampcord_plugged", dict(zip("xyz", pl)))
    sp["hw_lampcord_unplugged"] = rt.spawn(c, "hw_floorlamp_cord_unplugged", "hw_lampcord_unplugged", dict(zip("xyz", S.LAMP_REST["pos"])))
    for st in ("on", "off"):
        sp[f"hw_strip1_{st}"] = rt.spawn(c, f"hw_strip1_{st}", f"hw_strip1_{st}", dict(zip("xyz", S.STRIP_POS)), S.STRIP_YAW)
    sp["hw_tv_news"] = rt.spawn(c, "hw_tv_news", "hw_tv_news", S.TV_SCREEN["pos"])
    sp["hw_popcorn"] = rt.spawn(c, "hw_popcorn_bag", "hw_popcorn", S.POPCORN["pos"], S.POPCORN["yaw"])
    lamp = "FloorLamp|+00.32|-00.01|-02.79"
    # 1 floor lamp cord: plugged (lamp on) and unplugged (lamp off)
    rt.show(c, "hw_lampcord_unplugged", False)
    rt.toggle(c, lamp, True)
    shot(c, "lamp_plugged", "lamp")
    shot(c, "card_plugged", "card")
    rt.show(c, "hw_lampcord_plugged", False)
    rt.show(c, "hw_lampcord_unplugged", True)
    rt.toggle(c, lamp, False)
    shot(c, "lamp_unplugged", "lamp")
    shot(c, "card_unplugged", "card")
    # 2 power strip on and off (the TV plugged into it)
    tv = "Television|+02.56|+01.21|-02.67"
    rt.show(c, "hw_strip1_off", False)
    shot(c, "strip_on", "strip")
    rt.show(c, "hw_strip1_on", False)
    rt.show(c, "hw_strip1_off", True)
    shot(c, "strip_off", "strip")
    # 3 the TV: off, THOR's own on screen, our news picture
    rt.show(c, "hw_tv_news", False)
    shot(c, "tv_off", "tv")
    rt.toggle(c, tv, True)
    shot(c, "tv_on_thor", "tv")
    rt.show(c, "hw_tv_news", True)
    shot(c, "tv_on_news", "tv")
    # 4 popcorn in the microwave: door closed, open, closed and on
    mw = "Microwave|+01.70|+01.39|+01.47"
    shot(c, "mw_closed_popcorn", "microwave")
    rt.toggle(c, mw, True)
    shot(c, "mw_on_popcorn", "microwave")
    rt.toggle(c, mw, False)
    c.step(action="OpenObject", objectId=mw, forceAction=True)
    shot(c, "mw_open_popcorn", "microwave")
    c.step(action="CloseObject", objectId=mw, forceAction=True)
    # 5 the living room's ceiling light at night: scene lights to 0, our dome plus 3 hidden lamps at the fixture
    fx = S.CEILING["living_room_1"]["fixture"]
    rt.dim_scene(c)
    sp["hw_dome_living"] = rt.spawn(c, "hw_ceiling_dome", "hw_dome_living", dict(zip("xyz", fx)))
    for k in range(3):
        sp[f"hw_ceil_living{k}"] = rt.spawn(c, "Floor_Lamp_1", f"hw_ceil_living{k}", {"x": fx[0], "y": fx[1] - 1.9, "z": fx[2]}, hide=True)
    rt.show(c, "hw_tv_news", False)
    rt.toggle(c, tv, False)

    def ceiling(on):
        rt.show(c, "hw_dome_living", on)
        for k in range(3):
            rt.toggle(c, f"hw_ceil_living{k}", on)

    for k in ("living_inside", "living_doorway"):
        ceiling(True)
        lit = view(c, k).frame.copy()
        ceiling(False)
        amb = view(c, k).frame.copy()
        D.mkdir(parents=True, exist_ok=True)
        Image.fromarray(rt.night_frame(lit, amb)).save(D / f"ceiling_on_{k}_night.png")
        Image.fromarray(rt.night_frame(amb, amb)).save(D / f"ceiling_off_{k}_night.png")
        Image.fromarray(lit).save(D / f"ceiling_on_{k}_raw.png")
        OUT[f"ceiling_{k}"] = {"mean_on": round(float(rt.night_frame(lit, amb).mean()), 2), "mean_off": round(float(rt.night_frame(amb, amb).mean()), 2)}
    OUT["lights"] = [(l["id"], round(l["intensity"], 2), round(l["range"], 2), [round(l["position"][q], 2) for q in "xyz"])
                     for l in c.step(action="GetLights").metadata["actionReturn"] if l.get("parentSimObjId", "") and "hw_" in str(l.get("parentSimObjId"))]
finally:
    D.mkdir(parents=True, exist_ok=True)
    (D / "livingroom.json").write_text(json.dumps(OUT, indent=1, default=str))
    print(json.dumps({k: (v if k != "spawn" else {kk: vv["ok"] for kk, vv in v.items()}) for k, v in OUT.items()}, default=str)[:5000])
    lab.tc.stop(c, xp)
