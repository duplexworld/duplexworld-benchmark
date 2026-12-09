"""Build the OSM city's moving traffic models.

traffic.glb contains one mesh per vehicle kind. Eleven come from the Kenney
 Car Kit (CC0): taxi, sedan, SUV, hatchback, van, pickup, delivery truck, police car,
 ambulance, garbage truck and fire engine. The city bus is made here from plain shapes
 ("original"). Each Kenney model is lengthened between its axles to a real car's size (so the
 wheels stay round), its colours are mapped by the kit's colour map cell to soft palette
 tones, and a simple light is painted into the vertex colours: top faces warm and bright,
 sides softer, low parts darker. It does not depend on the sun direction, because cars turn.
 Body paint on the private cars and vans is marked in a tint mask (the first UV coordinate),
 so the page gives every instance its own muted colour.
Every model faces +z in three.js and stands with its wheels on y = 0.

 blender -b --factory-startup -P blender/vehicles/build.py -- --out public/models/vehicles --root.
"""

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))
import bpy  # noqa: E402
import numpy  # noqa: E402
import bmesh  # noqa: E402
import paint  # noqa: E402

A = paint.args()
ROOT = Path(A.get("root", HERE.parent.parent))
OUT = Path(A["out"])
WHEEL_KEEP = 0.35        # fraction of wheel faces kept when thinning

P = paint.PALETTE
hx = paint.srgb
# traffic.glb: one model per vehicle kind for the traffic layer

KIT = ROOT / "assets" / "src" / "vehicles" / "kenney-car-kit" / "glb"

TC = {  # traffic colours (sRGB hex made linear), soft and warm like the rest of the world
    "trim": hx("#8b8292"),     # the kit's grey: lower body, bumpers, chassis
    "under": hx("#4a4459"),    # tyres and the underside, deep violet, never black
    "glass": hx("#a9c7d6"),    # windows: pale sky reflected
    "cream": hx("#f4ead6"),    # white bodywork, plates and chrome
    "lamp": hx("#fff0c4"),     # headlamps
    "tail": P["warn_red"],     # tail lamps
    "beacon": hx("#86a7de"),   # roof light bars
    "tint": (1.0, 1.0, 1.0),   # body paint that takes a colour per instance
    "taxi": hx("#f2b440"),     # the cab's golden yellow
    "navy": hx("#55658f"),     # police blue
    "red": hx("#c9503c"),      # fire engine and ambulance red
    "sage": hx("#9cbf9a"),     # sanitation truck green
    "bus_blue": hx("#6c8cc2"), "bus_glass": hx("#7f97ad"), "sign": hx("#f7c86a"),
}
# the Car Kit's colour map is a grid of swatches (8 across, 4 down); what each cell paints
CELL = {(3, 2): "trim", (5, 2): "trim", (2, 2): "under", (0, 3): "glass", (6, 2): "cream",
        (1, 3): "lamp", (2, 3): "tail", (3, 3): "beacon"}
PAINT_CELLS = {(6, 1), (3, 1), (4, 1), (7, 1)}  # the coloured bodywork swatches
# kind: (Kit file, real size in metres (width, length, height), colour overrides)
KINDS = {
    "taxi": ("taxi", (1.9, 4.75, 1.62), {"paint": "taxi"}),
    "sedan": ("sedan", (1.85, 4.75, 1.45), {"paint": "tint"}),
    "suv": ("suv", (2.0, 4.95, 1.8), {"paint": "tint"}),
    "hatchback": ("hatchback-sports", (1.8, 4.1, 1.42), {"paint": "tint"}),
    "van": ("van", (2.0, 5.3, 2.05), {"paint": "tint"}),
    "pickup": ("truck", (2.0, 5.6, 1.85), {"paint": "tint"}),
    "delivery": ("delivery", (2.3, 6.8, 3.0), {"paint": "tint"}),
    "police": ("police", (1.95, 5.05, 1.6), {"trim": "navy"}),
    "ambulance": ("ambulance", (2.3, 6.6, 2.8), {"paint": "red"}),
    "garbage": ("garbage-truck", (2.5, 8.2, 3.3), {"paint": "sage"}),
    "firetruck": ("firetruck", (2.5, 10.0, 3.2), {"paint": "red"}),
}
BUS_SIZE = (2.55, 12.2, 3.15)


def newell(pts):
    n = [0.0, 0.0, 0.0]
    for a, b in zip(pts, pts[1:] + pts[:1]):
        n[0] += (a[1] - b[1]) * (a[2] + b[2])
        n[1] += (a[2] - b[2]) * (a[0] + b[0])
        n[2] += (a[0] - b[0]) * (a[1] + b[1])
    m = math.sqrt(sum(c * c for c in n)) or 1.0
    return [c / m for c in n]


def shade(col, pts, height):
    """Painted light that does not depend on which way the car faces: bright warm tops,
 softer sides, darker low parts and undersides."""
    up = newell(pts)[2]
    zc = sum(p[2] for p in pts) / len(pts)
    light = 0.72 + 0.28 * up if up > -0.5 else 0.42
    light *= 0.80 + 0.20 * min(1.0, zc / (0.55 * height))
    warm = (1.05, 1.0, 0.92) if up > 0.5 else (0.97, 0.97, 1.03)
    return tuple(c * light * w for c, w in zip(col, warm))


def kit_model(kind):
    """One Car Kit model as polygons [(points, colour name)], stretched to a real size."""
    file, (W, L, H), livery = KINDS[kind]
    paint.reset_scene()
    bpy.ops.import_scene.gltf(filepath=str(KIT / f"{file}.glb"))
    img = next(i for i in bpy.data.images if i.size[0] > 0)
    IW, IH = img.size
    px = numpy.empty(IW * IH * 4, dtype=numpy.float32)
    img.pixels.foreach_get(px)
    polys, unknown = [], {}
    for ob in [o for o in bpy.data.objects if o.type == "MESH"]:
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        bm.transform(ob.matrix_world)
        if ob.name.startswith("wheel"):
            # wheels are small: collapse them to a light polygon count, like the life taxi
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            bm.to_mesh(ob.data)
            bm.free()
            ob.matrix_world.identity()
            mod = ob.modifiers.new("thin", "DECIMATE")
            mod.ratio = WHEEL_KEEP
            me = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
            bm = bmesh.new()
            bm.from_mesh(me)
        uv = bm.loops.layers.uv.active
        for f in bm.faces:
            us = [l[uv].uv for l in f.loops]
            u = sum(t[0] for t in us) / len(us)
            v = sum(t[1] for t in us) / len(us)
            cell = (min(7, max(0, int(u * 8))), min(3, max(0, int((1 - v) * 4))))
            if cell in PAINT_CELLS:
                name = livery.get("paint", "tint")
            else:
                name = CELL.get(cell)
                if name is None:
                    unknown[cell] = unknown.get(cell, 0) + 1
                    name = "trim"
                name = livery.get(name, name)
            polys.append(([tuple(l.vert.co) for l in f.loops], name))
        bm.free()
    pts = [p for ps, _ in polys for p in ps]
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    w, l, h = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
    # the red tail lamps mark the back: turn the car so its front faces -y (three.js +z)
    tail = [p[1] for ps, n in polys if n == "tail" for p in ps]
    flip = 1 if not tail or sum(tail) / len(tail) > cy else -1  # negating x and y is a turn: windings hold
    # real width and height; the extra length goes in between the axles, so wheels stay round
    s = W / w
    extra = L - s * l
    d = 0.08 * l
    def place(p):
        y0 = p[1] - cy
        y = s * y0 + max(-1.0, min(1.0, y0 / d)) * extra / 2 if extra > 0 else y0 * L / l
        return ((p[0] - cx) * s * flip, y * flip, (p[2] - lo[2]) * H / h)
    out = [([place(p) for p in ps], n) for ps, n in polys]
    return out, unknown


def bus_model():
    """A Midtown city bus made here from plain shapes: cream body with a soft blue skirt,
 a long window band, a lit destination sign, a roof unit and four wheels. Front at -y."""
    W, L, H = BUS_SIZE
    hw, hl = W / 2, L / 2
    polys = []

    def box(x0, y0, z0, x1, y1, z1, name, sides="all"):
        faces = {
            "top": [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)],
            "bottom": [(x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)],
            "front": [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)],
            "back": [(x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0)],
            "left": [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)],
            "right": [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)],
        }
        for k, f in faces.items():
            if sides == "all" or k in sides:
                polys.append((f, name))

    def wheel(x, y, r=0.52, t=0.32, n=8):
        x0, x1 = x - t / 2, x + t / 2
        ring = [(y + r * math.cos(2 * math.pi * i / n), r + r * math.sin(2 * math.pi * i / n)) for i in range(n)]
        for i in range(n):
            (ya, za), (yb, zb) = ring[i], ring[(i + 1) % n]
            polys.append(([(x0, ya, za), (x0, yb, zb), (x1, yb, zb), (x1, ya, za)], "under"))
        polys.append(([(x1, yy, zz) for yy, zz in ring], "trim"))
        polys.append(([(x0, yy, zz) for yy, zz in reversed(ring)], "trim"))

    side = ("front", "back", "left", "right")
    box(-hw, -hl, 0.30, hw, hl, 0.78, "bus_blue", ("bottom",) + side)
    box(-hw, -hl, 0.78, hw, hl, 1.22, "cream", side)
    box(-hw + 0.02, -hl + 0.02, 1.22, hw - 0.02, hl - 0.02, 2.48, "bus_glass", side)
    box(-hw, -hl, 2.48, hw, hl, 2.98, "cream", side + ("top",))
    # window pillars every few metres along both sides, and the windscreen frame
    for y in [-hl + 1.7 + 1.55 * i for i in range(7)]:
        box(-hw, y, 1.22, -hw + 0.03, y + 0.16, 2.48, "cream", ("left",))
        box(hw - 0.03, y, 1.22, hw, y + 0.16, 2.48, "cream", ("right",))
    # destination sign over the windscreen, lamps, tail lamps and the front door (kerb side, -x)
    box(-0.95, -hl - 0.03, 2.55, 0.95, -hl, 2.88, "sign", ("front",))
    for sx in (-1, 1):
        box(sx * 0.75 - 0.2, -hl - 0.03, 0.48, sx * 0.75 + 0.2, -hl, 0.66, "lamp", ("front",))
        box(sx * 0.95 - 0.15, hl, 0.5, sx * 0.95 + 0.15, hl + 0.03, 0.9, "tail", ("back",))
    box(-hw - 0.03, -hl + 0.5, 0.36, -hw, -hl + 1.6, 2.45, "bus_glass", ("left",))
    box(-hw - 0.03, -0.6, 0.36, -hw, 0.5, 2.45, "bus_glass", ("left",))
    # roof unit
    box(-0.85, 0.8, 2.98, 0.85, 3.6, BUS_SIZE[2], "trim", ("top",) + side)
    for x in (-hw + 0.2, hw - 0.2):
        for y in (-hl + 2.6, hl - 3.0):
            wheel(x, y)
    return polys


def make_object(name, polys, height):
    verts, faces, cols, tints = [], [], [], []
    for pts, cname in polys:
        base = len(verts)
        verts.extend(pts)
        faces.append(list(range(base, base + len(pts))))
        c = shade(TC[cname], list(pts), height)
        cols.extend([c] * len(pts))
        tints.extend([1.0 if cname == "tint" else 0.0] * len(pts))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    attr = me.color_attributes.new("baked", "FLOAT_COLOR", "POINT")
    for i, c in enumerate(cols):
        attr.data[i].color = (*c, 1.0)
    me.color_attributes.active_color = attr
    me.color_attributes.render_color_index = 0
    uv = me.uv_layers.new(name="tint")
    for li, loop in enumerate(me.loops):
        uv.data[li].uv = (tints[loop.vertex_index], 0.0)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def build_traffic():
    models = {}
    for kind in KINDS:
        models[kind], unknown = kit_model(kind)
        if unknown:
            print(f"vehicles: {kind} has unmapped colour cells {unknown}")
    models["bus"] = bus_model()
    paint.reset_scene()
    objects, report = [], {}
    for kind, polys in models.items():
        size = BUS_SIZE if kind == "bus" else KINDS[kind][1]
        ob = make_object(kind, polys, size[2])
        ob["kind"] = kind
        ob["size"] = list(size)
        ob["source"] = "procedural:vehicles-bus" if kind == "bus" else "kenney:car-kit"
        objects.append(ob)
        report[kind] = sum(len(p.vertices) - 2 for p in ob.data.polygons)
    OUT.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for ob in objects:
        ob.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(OUT / "traffic.glb"), export_format="GLB", use_selection=True,
                              export_apply=True, export_materials="NONE", export_normals=False,
                              export_texcoords=True, export_extras=True, export_vertex_color="ACTIVE")
    print(f"BUILT vehicles/traffic.glb triangles={report}")


build_traffic()
