# the look upgrade "vehicles" (?upgrade=vehicles): real.glb, the other vehicles as real-looking models
"""Build public/models/vehicles/real.glb, the vehicles of the look upgrade "vehicles": one mesh a model, two models for
the common kinds (saloon, SUV, hatchback, police car) so a street is not every car the same.

The sources (CC0, copied unchanged into web/assets/src/vehicles/ with their licences):
 - Quaternius's Realistic Car Pack: the first saloon, SUV, hatchback, the taxi and the police saloon;
 - RGS_Dev's Free Low Poly Vehicles Pack: the second saloon and hatchback, the police SUV (a police utility vehicle,
 as San Francisco's police mostly drive; the same body in a private owner's paint is the second SUV), the pickup,
 van, ambulance, fire engine, bus and the truck cab under our delivery truck's box and our refuse truck's body.

What is done here (our own work):
 - each model is fitted to its kind's size in web/src/traffic/kinds.js (width, length, height), so the traffic's
 spacing, the hover card and the parked cars' number plates (lot.js: at half the length) stay where they were;
 - round 2, up close: the body subdivided once (Catmull-Clark) with its sharp edges, its outline and the
 lines between surfaces creased, so curved panels are curved and not faceted while the edges stay crisp; every window
 set in a surround (black rubber, or chrome on some models) and its glass a little recessed; the door lines cut into
 the sides, door handles, a grille with bars or a mesh and a badge between the headlamps, a plate holder front and
 back where the number plates go, the high third brake lamp at the top of the rear window;
 - its wheels thrown away and new ones made at the source's axles: a tyre with a rounded shoulder, a bulging
 sidewall and three tread grooves, and a five spoke or ten spoke alloy or a steel wheel with its slots, each with a
 brake disc behind;
 - every face gets a surface class (paint, glass, black trim, chrome, lamp lens, tail lamp, tyre, alloy, livery,
 beacon) written into the vertices: the colour (linear), the paint mask (first UV's u: 1 where the page tints the body
 per vehicle), the lamp it is (first UV's v: tail and brake lamp, headlamp, red or blue beacon, which the page lights
 on moving traffic) and roughness and metalness (second UV);
 - ambient occlusion baked into the colours with Cycles (a ground plane under the vehicle), so wheel arches, the
 underside and the glass edges are darker, as in daylight;
 - normals smoothed by angle, so the body's panels read as curved and its edges stay crisp.
Every model faces +z in three.js and stands with its wheels on y = 0, its centre at the origin. Each mesh carries in its
extras its kind, its variant (0, 1) and its number plates' places ("plates": the front plate's z and height, the rear
one's z and height, in three.js's frame).

 blender -b --factory-startup -P web/blender/vehicles/build_real.py -- --out web/public/models/vehicles/real.glb
 (--only sedan,suv to build a few, --bake 0 to leave out the shade, for a quick look)
"""

import math
import sys
from pathlib import Path

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

HERE = Path(__file__).resolve().parent
WEB = HERE.parent.parent
SRC = WEB / "assets" / "src" / "vehicles"
QUAT = SRC / "quaternius-realistic-car-pack"
RGS = SRC / "rgsdev-low-poly-vehicles"


def args():
    a = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    out = {}
    for i in range(0, len(a) - 1, 2):
        out[a[i].lstrip("-")] = a[i + 1]
    return out


A = args()
OUT = Path(A.get("out", WEB / "public" / "models" / "vehicles" / "real.glb"))
ONLY = [k for k in A.get("only", "").split(",") if k]
BAKE = A.get("bake", "1") != "0"
SAVE = A.get("blend", "")


def lin(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


# surface classes: albedo (sRGB hex), roughness, metalness, paint mask, lamp (0 none, 1 tail and brake, 2 headlamp,
# 3 red beacon, 4 blue beacon: what the page may light)
CLS = {
    "paint": ("#ececec", 0.30, 0.30, 1, 0),
    "glass": ("#10151a", 0.05, 0.75, 0, 0),
    "trim": ("#17181a", 0.62, 0.0, 0, 0),
    "gloss": ("#0d0e10", 0.22, 0.2, 0, 0),         # gloss black plastic (a grille's bars, a window's surround on some)
    "grille": ("#25272a", 0.45, 0.25, 0, 0),
    "grille_back": ("#08090a", 0.75, 0.0, 0, 0),   # the dark behind a grille's bars
    "seam": ("#0a0a0b", 0.85, 0.0, 0, 0),          # a door's line
    "chrome": ("#d6d8db", 0.16, 1.0, 0, 0),
    "lamp": ("#eef0f2", 0.08, 0.65, 0, 2),
    "tail": ("#b3121a", 0.18, 0.1, 0, 1),
    "amber": ("#e88a12", 0.2, 0.1, 0, 0),
    "tyre": ("#1c1c1d", 0.9, 0.0, 0, 0),
    "groove": ("#0c0c0d", 0.95, 0.0, 0, 0),        # a tyre's tread groove
    "alloy": ("#c9ccd0", 0.3, 1.0, 0, 0),
    "steelwheel": ("#8e9298", 0.42, 0.75, 0, 0),   # a steel wheel, painted silver
    "disc": ("#55585c", 0.45, 0.85, 0, 0),         # the brake disc behind the spokes
    "barrel": ("#121212", 0.8, 0.2, 0, 0),
    "white": ("#f1f1ee", 0.32, 0.15, 0, 0),       # a fixed livery's white (ambulance, police doors, the box of a truck)
    "black": ("#0e0f11", 0.26, 0.35, 0, 0),       # a fixed livery's gloss black (the police car)
    "red": ("#b0111a", 0.3, 0.15, 0, 0),          # fire engine red
    "yellow": ("#f0bd16", 0.3, 0.15, 0, 0),       # a taxi
    "green": ("#2f5d3a", 0.32, 0.2, 0, 0),        # the sanitation truck's body
    "muni_red": ("#b3191f", 0.3, 0.2, 0, 0),      # San Francisco Muni's livery: red below,
    "muni_grey": ("#b4b7bb", 0.3, 0.55, 0, 0),    # silver grey above
    "plate": ("#e9e9e4", 0.5, 0.0, 0, 0),
    "steel": ("#8d9196", 0.35, 0.9, 0, 0),        # the fire engine's ladder and lockers
    "beacon_red": ("#7a1316", 0.12, 0.0, 0, 3),     # (the beacons' lenses unlit: the page lights them when the siren runs)
    "beacon_blue": ("#1a2f7a", 0.12, 0.0, 0, 4),
    "beacon_white": ("#ffffff", 0.15, 0.0, 0, 0),
}
CLS_LIST = list(CLS)
CLS_ID = {k: i for i, k in enumerate(CLS_LIST)}

# Quaternius's material names, common to the pack
Q_MAT = {"black": "trim", "grey": "grille", "windows": "glass", "headlights": "lamp", "taillights": "tail",
         "whitelights": "beacon_white", "bluelights": "beacon_blue", "darkorange": "amber", "material": "grille"}
# RGS_Dev's (with Blender's ".001" suffixes dropped)
R_MAT = {"body black": "trim", "windows": "glass", "headlights": "lamp", "rear lights": "tail", "body white": "plate",
         "flashers siren red": "beacon_red", "flashers siren blue": "beacon_red", "body grey": "steel",
         "body dark grey": "grille", "body dark yellow": "amber"}

# each kind's size (width, length, height, as kinds.js) and wheel (radius, width)
SIZE = {
    "sedan": ((1.85, 4.75, 1.45), (0.33, 0.22)),
    "suv": ((2.0, 4.95, 1.8), (0.37, 0.25)),
    "hatchback": ((1.8, 4.1, 1.42), (0.31, 0.21)),
    "taxi": ((1.9, 4.75, 1.62), (0.33, 0.22)),
    "police": ((1.95, 5.05, 1.6), (0.34, 0.23)),
    "pickup": ((2.0, 5.6, 1.85), (0.39, 0.26)),
    "van": ((2.0, 5.3, 2.05), (0.36, 0.23)),
    "delivery": ((2.3, 6.8, 3.0), (0.46, 0.26)),
    "ambulance": ((2.3, 6.6, 2.8), (0.4, 0.25)),
    "garbage": ((2.5, 8.2, 3.3), (0.5, 0.3)),
    "firetruck": ((2.5, 10.0, 3.2), (0.5, 0.3)),
    "bus": ((2.55, 12.2, 3.15), (0.5, 0.3)),
}
CAR = dict(sub=1, crease=24, doors=4, grille="bars", trim="black", rim="five", handles=True, chmsl=True, holder=True)
# kind: its models, each (source, file, material overrides, look); the look over CAR's:
#   sub Catmull-Clark levels on the body (0 for the boxy trucks, whose flat panels gain nothing)
#   doors door lines on each side (4, 2 or 0); grille "bars", "mesh" or None; trim "black" or "chrome" (the
#             windows' surrounds, the handles and the grille's frame); rim "five", "ten" or "steel"
#   wheel (radius, width) instead of the kind's, for a model whose arches are bigger
#   cut_above faces above this height in the source left out (a light bar's base)
#   box/muni the truck bodies and the bus's livery, as round 1
# (RGS_Dev's "body white" is the plates' panels on its cars and trucks: body coloured here, our plates go on holders)
KINDS = {
    "sedan": [("q", "NormalCar1", {"blue": "paint"}, dict(trim="chrome", grille="bars", rim="five")),
              ("r", "Sedan", {"body grey": "paint", "body white": "paint"}, dict(trim="black", grille="mesh", rim="ten"))],
    "suv": [("q", "SUV", {"white": "paint"}, dict(trim="black", grille="mesh", rim="ten")),
            # (RGS_Dev's police SUV body in a private owner's paint, its light bar left off: a large three row SUV,
            #  cleaner than the pack's own SUV, whose arches and bumpers do not take the smoothing)
            ("r", "PoliceSUV", {"body black": "paint", "body white": "paint", "flashers siren red": "drop",
                                "flashers siren blue": "drop"}, dict(trim="chrome", grille=None, rim="five", cut_above=2.08))],
    "hatchback": [("q", "NormalCar2", {"lightblue": "paint"}, dict(trim="black", grille="mesh", rim="five")),
                  ("r", "Hatchback", {"body dark yellow": "paint", "body white": "paint"}, dict(trim="black", grille="bars", rim="steel"))],
    "taxi": [("q", "Taxi", {"yellow": "yellow"}, dict(trim="chrome", grille="bars", rim="steel"))],
    "police": [("q", "Cop", {"white": "white", "black": "black", "bluelights": "beacon_blue"},
                dict(grille="mesh", rim="steel")),
               ("r", "PoliceSUV", {"body black": "black", "body white": "white", "flashers siren blue": "beacon_blue"},
                dict(grille="mesh", rim="steel"))],
    "pickup": [("r", "Pickup", {"body dark green": "paint", "body white": "paint"}, dict(trim="chrome", grille="bars", rim="ten", chmsl=False))],
    "van": [("r", "Van", {"body dark blue": "paint", "body white": "paint"}, dict(doors=2, grille="bars", rim="steel", chmsl=False))],
    "delivery": [("r", "Truck", {"body dark green": "paint", "body white": "paint"}, dict(sub=0, doors=2, grille=None, rim="steel", handles=False,
                                                                    chmsl=False, box="white"))],
    "ambulance": [("r", "Ambulance", {"body white": "white", "body red": "red"},
                   dict(sub=0, doors=2, grille=None, rim="steel", chmsl=False))],
    "garbage": [("r", "Truck", {"body dark green": "white", "body white": "white"}, dict(sub=0, doors=2, grille=None, rim="steel", handles=False,
                                                                   chmsl=False, box="green"))],
    "firetruck": [("r", "Firetruck", {"body red": "red", "body white": "white"},
                   dict(sub=0, doors=0, grille=None, rim="steel", handles=False, chmsl=False))],
    "bus": [("r", "Bus", {"body light blue": "muni_grey", "body white": "plate"},
             dict(sub=0, doors=0, grille=None, rim="steel", handles=False, chmsl=False, muni=True))],
}
# where the plates go (metres above the ground): the car park's plates (web/src/real/layers/lot.js) stand at these
# heights, so the moving traffic's plates and the holders match them
PLATE_W, PLATE_H = 0.305, 0.152
PLATE_FRONT_Z, PLATE_BACK_Z = 0.42, 0.55
# (the trucks and the bus, which never park in the car park: on their bumpers, the rear one under the box)
PLATE_Z = {"delivery": (0.62, 0.8), "garbage": (0.66, 0.8), "ambulance": (0.52, 0.66), "firetruck": (0.62, 0.78), "bus": (0.58, 0.72)}


def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def import_source(src, name):
    before = set(bpy.data.objects)
    if src == "q":
        with bpy.data.libraries.load(str(QUAT / f"{name}.blend")) as (s, d):
            d.objects = list(s.objects)
        for o in d.objects:
            if o is not None:
                bpy.context.scene.collection.objects.link(o)
    else:
        bpy.ops.import_scene.fbx(filepath=str(RGS / f"{name}.fbx"))
    bpy.context.view_layer.update()
    return [o for o in bpy.data.objects if o not in before and o.type == "MESH"]


def base_name(m):
    n = (m.name if m else "").lower()
    if len(n) > 4 and n[-4] == "." and n[-3:].isdigit():
        n = n[:-4]
    return n


def world_mesh(o):
    """the object's evaluated mesh in world space: (verts, faces, material names)"""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    mw = o.matrix_world
    verts = [tuple(mw @ v.co) for v in me.vertices]
    faces = [(tuple(p.vertices), base_name(me.materials[p.material_index]) if me.materials else "") for p in me.polygons]
    ev.to_mesh_clear()
    return verts, faces


def bbox(vs):
    return [min(v[i] for v in vs) for i in range(3)], [max(v[i] for v in vs) for i in range(3)]


# ---- the wheels ------------------------------------------------------------------------------------------------------
def wheel_geometry(cx, cy, cz, r, w, side, rim="five", seg=32):
    """a tyre and a wheel, its axle along x, its outer face toward x * side: (verts, faces as (idx, cls))"""
    V, F = [], []

    def ring(a, rad, n=seg, phase=0.0):
        base = len(V)
        for k in range(n):
            t = phase + 2 * math.pi * k / n
            V.append((cx + side * a, cy + rad * math.cos(t), cz + rad * math.sin(t)))
        return base

    def strip(b0, b1, cls, n=seg, flip=False):
        for k in range(n):
            a, b, c, d = b0 + k, b0 + (k + 1) % n, b1 + (k + 1) % n, b1 + k
            q = (a, b, c, d) if (side > 0) != flip else (d, c, b, a)
            F.append((q, cls))

    def disc(a, rad, cls, toward, n=seg):
        b0 = ring(a, rad, n)
        c = len(V)
        V.append((cx + side * a, cy, cz))
        for k in range(n):
            tri = (b0 + k, b0 + (k + 1) % n, c)
            F.append((tri if (side * toward > 0) else tri[::-1], cls))

    rr = r * 0.66                       # the rim's radius (an 18 inch rim on a 0.33 m tyre is about this)
    h = w / 2
    # the tyre, from the rim's edge on the inner side over the rounded shoulder and the tread with its three grooves,
    # back to the rim on the outer side; the sidewalls bulge a little, as an inflated tyre's do
    g = 0.012                           # a groove's half width
    tread = [-h + 0.05, -h / 3, h / 3, h - 0.05]
    prof = [(-h + 0.012, rr, "tyre"), (-h - 0.004, rr + 0.25 * (r - rr), "tyre"), (-h - 0.006, rr + 0.55 * (r - rr), "tyre"),
            (-h + 0.004, r * 0.95, "tyre"), (-h + 0.022, r * 0.99, "tyre"), (tread[0], r, "tyre")]
    for c in (tread[1], 0.0, tread[2]):
        prof += [(c - g, r, "tyre"), (c - g * 0.6, r - 0.01, "groove"), (c + g * 0.6, r - 0.01, "groove"), (c + g, r, "tyre")]
    prof += [(tread[3], r, "tyre"), (h - 0.022, r * 0.99, "tyre"), (h - 0.004, r * 0.95, "tyre"),
             (h + 0.006, rr + 0.55 * (r - rr), "tyre"), (h + 0.004, rr + 0.25 * (r - rr), "tyre"), (h - 0.012, rr, "tyre")]
    rings = [ring(a, rad) for a, rad, _ in prof]
    for i in range(len(rings) - 1):
        cls = "groove" if prof[i][2] == "groove" or prof[i + 1][2] == "groove" and prof[i][1] < r - 0.001 else "tyre"
        if prof[i][2] == "groove" and prof[i + 1][2] == "groove":
            cls = "groove"
        elif prof[i][2] == "groove" or prof[i + 1][2] == "groove":
            cls = "groove"
        strip(rings[i], rings[i + 1], cls)
    # the inner side closed dark
    disc(-h + 0.012, rr, "barrel", -1)
    # the rim's lip, then its dark barrel going in, and the dark back the spokes stand in front of
    a_lip = h - 0.016
    lip0 = ring(h - 0.012, rr)
    lip1 = ring(a_lip, rr * 0.9)
    face = "steelwheel" if rim == "steel" else "alloy"
    strip(lip0, lip1, face)
    bar = ring(h - 0.1, rr * 0.9)
    strip(lip1, bar, "barrel", flip=True)
    disc(h - 0.1, rr * 0.9, "barrel", 1)
    # the brake disc behind the spokes, and its calliper
    disc(h - 0.085, rr * 0.78, "disc", 1)
    if rim == "steel":
        # a pressed steel wheel: a dished face with eight slots round it and a plain centre cap
        n_sl = 8
        o0 = ring(h - 0.028, rr * 0.88, n=seg)
        for k in range(seg):
            a_, b_ = o0 + k, o0 + (k + 1) % seg
            F.append(((lip1 + k, lip1 + (k + 1) % seg, b_, a_) if side > 0 else (a_, b_, lip1 + (k + 1) % seg, lip1 + k), "steelwheel"))
        # the face as rings, the slots dark quads on it
        rads = [rr * 0.88, rr * 0.72, rr * 0.5, rr * 0.3]
        ass = [h - 0.028, h - 0.036, h - 0.03, h - 0.02]
        prev = o0
        for i in range(1, len(rads)):
            cur = ring(ass[i], rads[i])
            strip(prev, cur, "steelwheel", flip=True)
            prev = cur
        disc(ass[-1], rads[-1], "steelwheel", 1)
        for s in range(n_sl):
            t0 = 2 * math.pi * (s + 0.5) / n_sl
            idx = []
            for rad, dt in ((rr * 0.58, -0.17), (rr * 0.58, 0.17), (rr * 0.8, 0.12), (rr * 0.8, -0.12)):
                idx.append(len(V))
                a = h - 0.03
                V.append((cx + side * (a + 0.002), cy + rad * math.cos(t0 + dt), cz + rad * math.sin(t0 + dt)))
            F.append((tuple(idx) if side > 0 else tuple(idx[::-1]), "barrel"))
        disc(h - 0.012, rr * 0.2, "chrome", 1, n=16)
        return V, F
    # spokes: five broad ones, or ten slim ones in pairs, each a slightly dished wedge with sides
    n_sp, hub_half, rim_half = (5, 0.23, 0.13) if rim == "five" else (10, 0.12, 0.06)
    a_hub, a_out = h - 0.02, h - 0.04
    for s in range(n_sp):
        t0 = 2 * math.pi * s / n_sp + (0.1 * (1 if s % 2 else -1) if n_sp == 10 else 0)
        pts = []
        for rad, half, a in ((rr * 0.27, hub_half, a_hub), (rr * 0.9, rim_half, a_out)):
            for sg in (-1, 1):
                t = t0 + sg * half
                pts.append((rad, t, a))
        # top face: hub left, hub right, rim right, rim left
        idx = []
        for rad, t, a in (pts[0], pts[1], pts[3], pts[2]):
            idx.append(len(V))
            V.append((cx + side * a, cy + rad * math.cos(t), cz + rad * math.sin(t)))
        F.append((tuple(idx) if side > 0 else tuple(idx[::-1]), "alloy"))
        # the spoke's two sides, down toward the back
        back = []
        for rad, t, a in (pts[0], pts[1], pts[3], pts[2]):
            back.append(len(V))
            V.append((cx + side * (a - 0.045), cy + rad * math.cos(t), cz + rad * math.sin(t)))
        for i0, i1 in ((0, 3), (2, 1)):
            q = (idx[i0], idx[i1], back[i1], back[i0])
            F.append((q if side > 0 else q[::-1], "alloy"))
    # the hub, its five wheel nuts and the centre cap
    disc(h - 0.015, rr * 0.27, "alloy", 1)
    for k in range(5):
        t = 2 * math.pi * k / 5 + math.pi / 5
        c0 = (cy + rr * 0.17 * math.cos(t), cz + rr * 0.17 * math.sin(t))
        b0 = len(V)
        for j in range(6):
            tt = 2 * math.pi * j / 6
            V.append((cx + side * (h - 0.006), c0[0] + 0.011 * math.cos(tt), c0[1] + 0.011 * math.sin(tt)))
        F.append((tuple(range(b0, b0 + 6)) if side > 0 else tuple(range(b0 + 5, b0 - 1, -1)), "chrome"))
    disc(h - 0.007, rr * 0.1, "chrome", 1, n=16)
    return V, F


def truck_body(kind, y0, y1, W, H, R0):
    """a box behind a truck's cab, from y0 to y1 (the rear), on a dark sub-frame: a box van's white box with its roll-up
 door, or a refuse packer's green body with its sloped hopper at the rear: (verts, faces as (idx, cls))"""
    V, F = [], []

    def box(x0, x1, ya, yb, z0, z1, cls, top_back=None):
        # (top_back: the top's height at the rear, for a sloped hopper)
        zt = z1 if top_back is None else top_back
        p = [(x0, ya, z0), (x1, ya, z0), (x1, yb, z0), (x0, yb, z0), (x0, ya, z1), (x1, ya, z1), (x1, yb, zt), (x0, yb, zt)]
        b = len(V)
        V.extend(p)
        for q in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
            F.append((tuple(b + i for i in q), cls))

    def quad_rear(x0, x1, z0, z1, y, cls):
        b = len(V)
        V.extend([(x1, y, z0), (x0, y, z0), (x0, y, z1), (x1, y, z1)])   # (facing +y, the rear)
        F.append(((b, b + 1, b + 2, b + 3), cls))

    hw = W / 2 - 0.02
    floor = 2 * R0 + 0.12
    box(-0.45, 0.45, y0 - 0.3, y1 - 0.15, R0 * 0.9, floor, "trim")          # the sub-frame
    if kind == "white":
        box(-hw, hw, y0, y1, floor, H, "white")
        # the roll-up door's seams, its handle, the tail lamps and the bumper bar
        for k in range(1, 7):
            z = floor + (H - floor) * k / 7
            quad_rear(-hw + 0.12, hw - 0.12, z - 0.012, z + 0.012, y1 + 0.004, "grille")
        quad_rear(-0.1, 0.1, floor + 0.15, floor + 0.22, y1 + 0.006, "chrome")
        for xa, xb in ((-hw + 0.02, -hw + 0.22), (hw - 0.22, hw - 0.02)):
            box(xa, xb, y1 - 0.05, y1 + 0.03, floor - 0.36, floor - 0.06, "trim")
            quad_rear(xa + 0.02, xb - 0.02, floor - 0.32, floor - 0.12, y1 + 0.035, "tail")
        box(-hw + 0.1, hw - 0.1, y1 - 0.1, y1 + 0.05, floor - 0.5, floor - 0.38, "trim")
    else:
        hop = min(1.6, 0.25 * (y1 - y0))
        box(-hw, hw, y0, y1 - hop, floor - 0.1, H, "green")
        box(-hw + 0.03, hw - 0.03, y1 - hop, y1, floor - 0.25, H - 0.15, "green", top_back=floor + 0.55)
        # the hopper's dark loading mouth, a white band along each side, the tail lamps
        quad_rear(-hw + 0.25, hw - 0.25, floor - 0.1, floor + 0.45, y1 + 0.004, "trim")
        for sgn in (-1, 1):
            b = len(V)
            x = sgn * (hw + 0.004)
            V.extend([(x, y0 + 0.2, H - 0.75), (x, y1 - hop - 0.1, H - 0.75), (x, y1 - hop - 0.1, H - 0.55), (x, y0 + 0.2, H - 0.55)])
            F.append(((b, b + 1, b + 2, b + 3) if sgn > 0 else (b + 3, b + 2, b + 1, b), "white"))
            quad_rear(hw - 0.2 if sgn > 0 else -hw, hw if sgn > 0 else -hw + 0.2, floor - 0.25, floor - 0.05, y1 + 0.006, "tail")
    return V, F


def wheels_of(objs):
    """each source wheel: (x, y, z, r, w); a pair in one object split in two"""
    out = []
    singles = []
    pairs = []
    for o in objs:
        vs, _ = world_mesh(o)
        lo, hi = bbox(vs)
        c = [(lo[i] + hi[i]) / 2 for i in range(3)]
        dx, dz = hi[0] - lo[0], hi[2] - lo[2]
        (pairs if dx > dz * 1.2 else singles).append((c, dx, dz, lo, hi))
    wsingle = min((s[1] for s in singles), default=0.2)
    for c, dx, dz, lo, hi in singles:
        out.append((c[0], c[1], c[2], dz / 2, dx))
    for c, dx, dz, lo, hi in pairs:
        for x in (lo[0] + wsingle / 2, hi[0] - wsingle / 2):
            out.append((x, c[1], c[2], dz / 2, wsingle))
    return out


# ---- the body: from the source, fitted, smoothed, with its details ----------------------------------------------------
MATS = []


def class_materials(me):
    """one (empty) material slot a class, so a face's class rides through Blender's operations as its material index"""
    if not MATS:
        for c in CLS_LIST:
            MATS.append(bpy.data.materials.new(f"cls_{c}"))
    for m in MATS:
        me.materials.append(m)


def mesh_of(name, V, F):
    me = bpy.data.meshes.new(name)
    me.from_pydata(V, [], [f[0] for f in F])
    me.update()
    class_materials(me)
    me.polygons.foreach_set("material_index", [CLS_ID[f[1]] for f in F])
    return me


def subdivide(me, levels, crease_deg):
    """Catmull-Clark on the body, its sharp edges, its outline and the lines between surfaces creased: the curved panels
 smooth, the edges where they were"""
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0015)
    bm.normal_update()
    cr = bm.edges.layers.float.get("crease_edge") or bm.edges.layers.float.new("crease_edge")
    lim = math.radians(crease_deg)
    for e in bm.edges:
        lf = e.link_faces
        if len(lf) != 2 or lf[0].material_index != lf[1].material_index:
            e[cr] = 1.0
        else:
            try:
                ang = e.calc_face_angle()
            except ValueError:
                ang = math.pi
            e[cr] = 1.0 if ang > lim else 0.0
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("subd", me)
    bpy.context.scene.collection.objects.link(ob)
    mod = ob.modifiers.new("subd", "SUBSURF")
    mod.levels = mod.render_levels = levels
    mod.use_creases = True
    mod.boundary_smooth = "PRESERVE_CORNERS"
    mod.use_limit_surface = False
    dg = bpy.context.evaluated_depsgraph_get()
    out = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    bpy.data.objects.remove(ob, do_unlink=True)
    return out


def cls_of(f):
    return CLS_LIST[f.material_index]


class Body:
    """the fitted body as a bmesh, with what the details need: its size, its wheels, a ray caster"""

    def __init__(self, me, size, wheels):
        self.bm = bmesh.new()
        self.bm.from_mesh(me)
        self.W, self.L, self.H = size
        self.wheels = wheels           # (x, y, r) of each, final frame
        self.add_v, self.add_f = [], []
        self.refresh()

    def refresh(self):
        self.bm.normal_update()
        self.bm.faces.ensure_lookup_table()
        self.bvh = BVHTree.FromBMesh(self.bm)

    def ray(self, origin, direction, far=10.0):
        hit, nrm, idx, dist = self.bvh.ray_cast(Vector(origin), Vector(direction), far)
        return (hit, nrm, self.bm.faces[idx] if idx is not None else None) if hit is not None else (None, None, None)

    def faces(self, cls):
        self.bm.faces.ensure_lookup_table()
        return [f for f in self.bm.faces if cls_of(f) == cls]

    def quad(self, pts, cls):
        b = len(self.add_v)
        self.add_v.extend(pts)
        self.add_f.append((tuple(range(b, b + len(pts))), cls))

    def slab(self, pts, nrm, depth, cls, sides=True):
        """a flat plate on a surface: its outline pts (counter clockwise seen from outside), raised depth along nrm"""
        top = [tuple(Vector(p) + Vector(nrm) * depth) for p in pts]
        self.quad(top, cls)
        if sides:
            n = len(pts)
            for i in range(n):
                j = (i + 1) % n
                self.quad([pts[i], pts[j], top[j], top[i]][::-1], cls)


def window_surrounds(body, trim):
    """every window set in a surround: the glass inset a few centimetres, the band round it trim, the glass recessed"""
    bm = body.bm
    glass = body.faces("glass")
    if not glass:
        return
    res = bmesh.ops.inset_region(bm, faces=glass, thickness=0.028, depth=-0.006, use_even_offset=True, use_boundary=True)
    cls = CLS_ID["chrome" if trim == "chrome" else "gloss"]
    for f in res["faces"]:
        f.material_index = cls
    body.refresh()


def belt_z(body, side):
    zs = [v.co.z for f in body.faces("glass") if f.normal.x * side > 0.45 for v in f.verts]
    return min(zs) if zs else body.H * 0.62


def door_lines(body, doors):
    """the door lines cut into each side: a thin dark band from the sill to the window, behind the front wheel, at the
 B pillar and in front of the rear wheel (two doors: behind the front wheel and at the B pillar only)"""
    if not doors or len(body.wheels) < 4:
        return []
    ys = sorted(w[1] for w in body.wheels)
    yf, yr = ys[0], ys[-1]
    R = max(w[2] for w in body.wheels)
    belt = min(belt_z(body, -1), belt_z(body, 1))
    s1 = yf + R * 1.18
    s3 = yr - R * 0.8
    if doors == 4:
        s2 = s1 + 0.53 * (s3 - s1)
        cuts = [(s1, R * 1.05), (s2, R * 0.9), (s3, 2 * R + 0.05)]
    else:
        s2 = s1 + min(1.15, 0.7 * (s3 - s1))
        cuts = [(s1, R * 1.05), (s2, R * 0.9)]
    bm = body.bm
    hw = 0.0065
    top = belt - 0.03
    for z in sorted({round(c[1], 3) for c in cuts} | {round(top, 3)}):
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-5, plane_co=(0, 0, z), plane_no=(0, 0, 1))
    for s, _ in cuts:
        for d in (-hw, hw):
            bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-5, plane_co=(0, s + d, 0), plane_no=(0, 1, 0))
    bm.normal_update()
    seam, paint = CLS_ID["seam"], CLS_ID["paint"]
    livery = {CLS_ID[c] for c in ("paint", "white", "black", "yellow", "red")}
    for f in bm.faces:
        if f.material_index not in livery or abs(f.normal.x) < 0.4:
            continue
        c = f.calc_center_median()
        for s, z0 in cuts:
            if abs(c.y - s) < hw and z0 < c.z < top:
                f.material_index = seam
                break
    body.refresh()
    return [(s, z0, top) for s, z0 in cuts]


def door_handles(body, cuts, trim):
    """a handle near the rear edge of each door, below the window"""
    if not cuts:
        return
    cls = "chrome" if trim == "chrome" else "gloss"
    edges = [c[0] for c in cuts]
    for side in (-1, 1):
        z = belt_z(body, side) - 0.1
        for i in range(len(edges) - 1):
            y1 = edges[i + 1] - 0.13
            y0 = y1 - 0.17
            pts = []
            for y, zz in ((y0, z - 0.017), (y1, z - 0.017), (y1, z + 0.017), (y0, z + 0.017)):
                hit, nrm, f = body.ray((side * (body.W / 2 + 0.5), y, zz), (-side, 0, 0))
                if hit is None:
                    pts = None
                    break
                pts.append(tuple(hit + Vector((side * 0.002, 0, 0))))
            if not pts:
                continue
            if side < 0:
                pts = pts[::-1]
            body.slab(pts, (side, 0, 0), 0.016, cls)


def surface_grid(body, xs, zs, front=True):
    """where the front (or the back) is at each (x, z): its y, or None"""
    sgn = -1 if front else 1
    out = {}
    for x in xs:
        for z in zs:
            hit, nrm, f = body.ray((x, sgn * (body.L / 2 + 1.0), z), (0, -sgn, 0))
            out[(x, z)] = hit.y if hit is not None else None
    return out


def lamps_at(body, front=True):
    cls = "lamp" if front else "tail"
    sgn = -1 if front else 1
    fs = [f for f in body.faces(cls) if f.calc_center_median().y * sgn > body.L * 0.25]
    return fs


def grille(body, style, trim):
    """a grille between the headlamps: the dark behind, bars across it (or a mesh of them), a frame and a badge, laid on
 the front's own shape, above the front plate"""
    if not style:
        return None
    fs = lamps_at(body, True)
    if not fs:
        return None
    vs = [v.co for f in fs for v in f.verts]
    xi = min(abs(v.x) for v in vs)
    hz0, hz1 = min(v.z for v in vs), max(v.z for v in vs)
    x1 = max(0.26, min(xi - 0.03, 0.42 * body.W))
    z0 = max(PLATE_FRONT_Z + PLATE_H / 2 + 0.05, hz0 - 0.12)
    z1 = max(z0 + 0.1, hz1 - 0.015)
    nx, nz = 12, max(3, int((z1 - z0) / 0.03))
    xs = [-x1 + 2 * x1 * i / nx for i in range(nx + 1)]
    zs = [z0 + (z1 - z0) * j / nz for j in range(nz + 1)]
    S = surface_grid(body, xs, zs)
    if any(v is None for v in S.values()):
        # (where the front leans back too far for a flat grille, narrower)
        return None
    off = lambda x, z, d: (x, S[(x, z)] - d, z)   # noqa: E731 (d metres in front of the surface, toward -y)
    # the dark behind
    for i in range(nx):
        for j in range(nz):
            body.quad([off(xs[i], zs[j], 0.007), off(xs[i + 1], zs[j], 0.007), off(xs[i + 1], zs[j + 1], 0.007),
                       off(xs[i], zs[j + 1], 0.007)][::-1], "grille_back")
    bar = "chrome" if (trim == "chrome" and style == "bars") else "gloss"
    # the bars across, each a strip in front of the dark, its top and bottom faces
    for j in range(1, nz):
        z = zs[j]
        for i in range(nx):
            a, b = xs[i], xs[i + 1]
            za, zb = z - 0.0065, z + 0.0065
            d = 0.02
            body.quad([(a, S[(a, z)] - d, za), (b, S[(b, z)] - d, za), (b, S[(b, z)] - d, zb), (a, S[(a, z)] - d, zb)][::-1], bar)
            body.quad([(a, S[(a, z)] - 0.007, zb), (b, S[(b, z)] - 0.007, zb), (b, S[(b, z)] - d, zb), (a, S[(a, z)] - d, zb)][::-1], bar)
            body.quad([(a, S[(a, z)] - d, za), (b, S[(b, z)] - d, za), (b, S[(b, z)] - 0.007, za), (a, S[(a, z)] - 0.007, za)][::-1], bar)
    if style == "mesh":
        for i in range(1, nx, 1):
            x = xs[i]
            for j in range(nz):
                za, zb = zs[j], zs[j + 1]
                d = 0.018
                body.quad([(x - 0.005, S[(x, za)] - d, za), (x + 0.005, S[(x, za)] - d, za), (x + 0.005, S[(x, zb)] - d, zb),
                           (x - 0.005, S[(x, zb)] - d, zb)][::-1], "gloss")
    # the frame round it
    fr = "chrome" if trim == "chrome" else "gloss"
    for i in range(nx):
        a, b = xs[i], xs[i + 1]
        for z, dz in ((zs[0], 0.02), (zs[-1], -0.02)):
            body.quad([(a, S[(a, z)] - 0.024, min(z, z + dz)), (b, S[(b, z)] - 0.024, min(z, z + dz)), (b, S[(b, z)] - 0.024, max(z, z + dz)),
                       (a, S[(a, z)] - 0.024, max(z, z + dz))][::-1], fr)
    for x, dx in ((xs[0], 0.02), (xs[-1], -0.02)):
        for j in range(nz):
            za, zb = zs[j], zs[j + 1]
            body.quad([(min(x, x + dx), S[(x, za)] - 0.024, za), (max(x, x + dx), S[(x, za)] - 0.024, za),
                       (max(x, x + dx), S[(x, zb)] - 0.024, zb), (min(x, x + dx), S[(x, zb)] - 0.024, zb)][::-1], fr)
    # the badge: a plain chrome oval in the middle (no maker's)
    zc = (z0 + z1) / 2
    yc = S[(xs[nx // 2], zs[nz // 2])] if (xs[nx // 2], zs[nz // 2]) in S else S[(0.0, zc)]
    b0 = len(body.add_v)
    n = 16
    for k in range(n):
        t = 2 * math.pi * k / n
        body.add_v.append((0.075 * math.cos(t), yc - 0.03, zc + 0.032 * math.sin(t)))
    body.add_f.append((tuple(range(b0 + n - 1, b0 - 1, -1)), "chrome"))
    return (z0, z1)


def plate_holder(body, front=True, kind=""):
    """a black holder where the number plate goes, on the body's own surface, at the car park's plate heights; returns
 the plate's place (its y, its height) in Blender's frame"""
    z = PLATE_Z.get(kind, (PLATE_FRONT_Z, PLATE_BACK_Z))[0 if front else 1]
    sgn = -1 if front else 1
    ys = []
    for x in (-PLATE_W / 2 - 0.02, -PLATE_W / 4, 0.0, PLATE_W / 4, PLATE_W / 2 + 0.02):
        for dz in (-PLATE_H / 2 - 0.02, 0.0, PLATE_H / 2 + 0.02):
            hit, nrm, f = body.ray((x, sgn * (body.L / 2 + 1.0), z + dz), (0, -sgn, 0))
            if hit is not None:
                ys.append(hit.y)
    if not ys:
        return None
    y = min(ys) if front else max(ys)   # the outermost
    hw, hh = PLATE_W / 2 + 0.018, PLATE_H / 2 + 0.018
    yy = y + sgn * 0.004
    pts = [(-hw, yy, z - hh), (hw, yy, z - hh), (hw, yy, z + hh), (-hw, yy, z + hh)]
    body.slab(pts if front else pts[::-1], (0, sgn, 0), 0.008, "trim")
    return (yy + sgn * 0.009, z)


def third_brake_lamp(body):
    """the high-mounted stop lamp at the top of the rear window"""
    rear = [f for f in body.faces("glass") if f.normal.y > 0.3 and f.calc_center_median().y > body.L * 0.1]
    if not rear:
        return
    zt = max(v.co.z for f in rear for v in f.verts)
    z = zt - 0.035
    hit, nrm, f = body.ray((0, body.L / 2 + 1.0, z), (0, -1, 0))
    if hit is None:
        return
    y = hit.y + 0.004
    body.slab([(0.16, y, z - 0.014), (-0.16, y, z - 0.014), (-0.16, y, z + 0.014), (0.16, y, z + 0.014)], (0, 1, 0), 0.006, "tail")


def build_kind(kind, vi):
    src, name, over, look = KINDS[kind][vi]
    look = {**CAR, **look}
    size, wheel = SIZE[kind]
    wheel = look.get("wheel", wheel)   # (a model with bigger arches than its kind's usual wheels)
    objs = import_source(src, name)
    wheel_objs = [o for o in objs if "wheel" in o.name.lower()]
    bodies = [o for o in objs if o not in wheel_objs]
    base = Q_MAT if src == "q" else R_MAT
    V, F = [], []
    for o in bodies:
        vs, fs = world_mesh(o)
        off = len(V)
        V += vs
        for idx, mat in fs:
            cls = over.get(mat) or base.get(mat)
            if cls == "drop" or ("cut_above" in look and sum(vs[i][2] for i in idx) / len(idx) > look["cut_above"]):
                continue
            if cls is None:
                print(f"  {kind}: material {mat!r} -> paint (unmapped)")
                cls = "paint"
            F.append((tuple(i + off for i in idx), cls))
    wl = wheels_of(wheel_objs)
    lo, hi = bbox(V)
    ground = min(w[2] - w[3] for w in wl)
    top = hi[2]
    # the width without the mirrors: the body's lower half
    low = [v for v in V if v[2] < ground + 0.55 * (top - ground)]
    half = max(abs(v[0]) for v in low)
    cy = (lo[1] + hi[1]) / 2
    W, L, H = size
    sx, sy, sz = W / (2 * half), L / (hi[1] - lo[1]), H / (top - ground)
    if look.get("box"):
        # (a tractor unit: its cab kept to its own proportions, front at the front, and a body built behind it)
        sy = sz
        cy = lo[1] + L / 2 / sy
    V = [((x) * sx, (y - cy) * sy, (z - ground) * sz) for x, y, z in V]
    # the delivery and sanitation trucks: the mudguards over the rear wheels black, as a truck's are, and the body
    # behind the cab (a box van's box, or a refuse packer) built here
    if look.get("box"):
        rear = [((w[1] - cy) * sy, w[3] * sz) for w in wl if w[1] > (lo[1] + hi[1]) / 2 - 0.5]
        for i, (idx, cls) in enumerate(F):
            if cls in ("paint", "white"):
                cyf = sum(V[j][1] for j in idx) / len(idx)
                czf = sum(V[j][2] for j in idx) / len(idx)
                if czf < 0.45 * H and any(abs(cyf - wy) < wr * 1.7 for wy, wr in rear):
                    F[i] = (idx, "trim")
        cab_back = max(v[1] for v in V if v[2] > 0.7 * H)
        bv, bf = truck_body(look["box"], cab_back + 0.12, L / 2, W, H, R0=wheel[0])
        off = len(V)
        V += bv
        F += [(tuple(i + off for i in idx), cls) for idx, cls in bf]
    # (Quaternius's cars have a dark plate recess high on the tailgate; our plate stands lower, where the car park's
    #  plates are, so the recess is body coloured and the plate gets its own holder)
    if src == "q" and look["holder"]:
        for i, (idx, cls) in enumerate(F):
            if cls == "grille" and sum(V[j][1] for j in idx) / len(idx) > 0.3 * L and all(abs(V[j][0]) < 0.6 for j in idx):
                F[i] = (idx, "white" if kind == "police" else "yellow" if kind == "taxi" else "paint")
    # (the police car's light bar: its red end is made of the tail lamps' material; a beacon here, lit by the siren)
    for i, (idx, cls) in enumerate(F):
        if cls == "tail" and sum(V[j][2] for j in idx) / len(idx) > 0.85 * H:
            F[i] = (idx, "beacon_red")
    # the bus in Muni's livery (a red lower body under the windows, silver grey above)
    if look.get("muni"):
        for i, (idx, cls) in enumerate(F):
            if cls == "muni_grey" and sum(V[j][2] for j in idx) / len(idx) < 0.4 * H:
                F[i] = (idx, "muni_red")
    for o in objs:
        bpy.data.objects.remove(o, do_unlink=True)
    # the new wheels' places: at the source's axles, of a real wheel's size, their outer face at the body's side
    R0, TW = wheel
    wheels = []
    for x, y, z, r, w in wl:
        side = 1 if x > 0 else -1
        r_new = 0.5 * (R0 + r * sz)
        xc = side * min(abs(x) * sx + TW / 2, W / 2 - 0.015) - side * TW / 2
        wheels.append((xc, (y - cy) * sy, r_new, side))
    # the body: smoothed, then its details
    me = mesh_of(f"{kind}_{vi}_src", V, F)
    if look["sub"]:
        me = subdivide(me, look["sub"], look["crease"])
    body = Body(me, size, [(x, y, r) for x, y, r, _ in wheels])
    window_surrounds(body, look["trim"])
    cuts = door_lines(body, look["doors"])
    if look["handles"]:
        door_handles(body, cuts, look["trim"])
    grille(body, look["grille"], look["trim"])
    plates = None
    if look["holder"]:
        pf, pb = plate_holder(body, True, kind), plate_holder(body, False, kind)
        if pf and pb:
            plates = [round(-pf[0], 4), round(pf[1], 4), round(-pb[0], 4), round(pb[1], 4)]   # (three.js: z = -y)
    if look["chmsl"]:
        third_brake_lamp(body)
    # the body and its added parts into one list again, then the wheels
    bm = body.bm
    bm.verts.ensure_lookup_table()
    V = [tuple(v.co) for v in bm.verts]
    F = [(tuple(v.index for v in f.verts), cls_of(f)) for f in bm.faces]
    off = len(V)
    V += body.add_v
    F += [(tuple(i + off for i in idx), cls) for idx, cls in body.add_f]
    bm.free()
    for xc, y, r_new, side in wheels:
        wv, wf = wheel_geometry(xc, y, r_new, r_new, TW, side, rim=look["rim"])
        off = len(V)
        V += wv
        F += [(tuple(i + off for i in idx), cls) for idx, cls in wf]
    oname = kind if vi == 0 else f"{kind}_v{vi}"
    print(f"  {oname}: {name} scale x{sx:.2f} y{sy:.2f} z{sz:.2f}, wheels {len(wl)}, faces {len(F)}, plates {plates}")
    me = mesh_of(oname, V, F)
    ob = bpy.data.objects.new(oname, me)
    bpy.context.scene.collection.objects.link(ob)
    ob["kind"] = kind
    ob["variant"] = vi
    if plates:
        ob["plates"] = plates
    return ob


def finish(ob):
    me = ob.data
    # the colours, paint mask, lamp and surface in the vertices (per face corner)
    col = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    uv0 = me.uv_layers.new(name="UVMap")
    uv1 = me.uv_layers.new(name="Surface")
    cdata, u0, u1 = [], [], []
    for p in me.polygons:
        hexc, rough, metal, tint, lamp = CLS[CLS_LIST[p.material_index]]
        c = lin(hexc)
        for _ in p.loop_indices:
            cdata += [c[0], c[1], c[2], 1.0]
            u0 += [float(tint), 1.0 - lamp / 8.0]   # (glTF flips v: the page reads the lamp as v * 8)
            u1 += [rough, 1.0 - metal]              # (and metalness as v)
    col.data.foreach_set("color", cdata)
    uv0.data.foreach_set("uv", u0)
    uv1.data.foreach_set("uv", u1)
    me.color_attributes.active_color = col
    uv0.active_render = True
    # smooth by angle: curved panels, crisp edges
    for p in me.polygons:
        p.use_smooth = True
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    try:
        bpy.ops.object.shade_smooth_by_angle(angle=math.radians(38))
    except Exception as e:  # (older Blender)
        print("  smooth by angle:", e)
    ob.select_set(False)


def bake_ao(ob):
    """ambient occlusion into a colour attribute, multiplied into Col"""
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 48
    me = ob.data
    ao = me.color_attributes.new("AO", "FLOAT_COLOR", "CORNER")
    me.color_attributes.active_color = ao
    bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, -0.005))
    plane = bpy.context.active_object
    for o in sc.objects:
        o.hide_render = o not in (ob, plane)
        o.select_set(False)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    sc.render.bake.target = "VERTEX_COLORS"
    sc.render.bake.margin = 0
    sc.world = sc.world or bpy.data.worlds.new("w")
    sc.world.light_settings.distance = 0.6   # (occlusion within 0.6 m: arches, sills, the glass edges, the ground under)
    bpy.ops.object.bake(type="AO")
    a = [0.0] * (len(me.loops) * 4)
    ao.data.foreach_get("color", a)
    col = me.color_attributes["Col"]
    c = [0.0] * (len(me.loops) * 4)
    col.data.foreach_get("color", c)
    for i in range(len(me.loops)):
        k = 0.45 + 0.55 * a[i * 4]       # (never quite black: the sky lights the underside a little)
        c[i * 4] *= k; c[i * 4 + 1] *= k; c[i * 4 + 2] *= k
    col.data.foreach_set("color", c)
    me.color_attributes.remove(ao)
    me.color_attributes.active_color = me.color_attributes["Col"]
    bpy.data.objects.remove(plane, do_unlink=True)
    ob.select_set(False)


def main():
    clear()
    kinds = ONLY or list(KINDS)
    made = []
    for k in kinds:
        kind, _, v = k.partition(":")
        for vi in ([int(v)] if v else range(len(KINDS[kind]))):
            ob = build_kind(kind, vi)
            finish(ob)
            if BAKE:
                bake_ao(ob)
            made.append(ob)
    for o in made:
        o.data.materials.clear()
    if SAVE:
        # (side by side, for a look in Blender)
        for i, o in enumerate(made):
            o.location.x = 3.0 * i
        bpy.ops.wm.save_as_mainfile(filepath=SAVE)
        for o in made:
            o.location.x = 0
    for o in bpy.context.scene.objects:
        o.hide_render = False
        o.select_set(False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    for o in made:
        o.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(OUT), export_format="GLB", use_selection=True, export_apply=True,
                              export_yup=True, export_normals=True, export_texcoords=True, export_materials="NONE",
                              export_vertex_color="ACTIVE", export_extras=True)
    print("wrote", OUT, OUT.stat().st_size, "bytes")


main()
