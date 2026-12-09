"""Helpers for the living crowd (tickets 16 and W09): figures split into body parts and tint
channels, plus small accessories made here, so one model takes many outfits. The figures
themselves come from anime_kit (CC0 VRoid bases); the dog from the Kenney Cube Pets (CC0).

 pieces = crowd_kit.Pieces; pieces.add(part, channel, 0, points, colour)...
 crowd_kit.add_accessories(pieces, info, colours) # smooth=True: the close figures' rounder backpack
 ob = pieces.object(name, info["pivots"])

Faces are collected per (part, channel, accessory) and turned into one object per model, whose
vertices carry _tag (part, channel, accessory) and _pivot (the joint, glTF axes).
Tinted channels are painted a neutral grey before the light bake, so their baked colour is
0.5 x light and the browser multiplies by 2 x tint. Channel 0 keeps a softened source colour.

Coordinates: the helpers below work in three.js axes (x, y up, z forward, metres) and turn them
into Blender axes only when a mesh is made. Characters face +z in three.js.
"""

import math

import bpy

import kenney
import paint

# tint channels (the browser's crowd material uses the same numbers)
FIXED, SKIN, HAIR, TOP, BOTTOM, SHOES, ACCENT = range(7)
GREY = (0.5, 0.5, 0.5)  # albedo of tinted faces: the bake leaves 0.5 x light
PART_CODE = {"body": 0, "leg_l": 1, "leg_r": 2, "arm_l": 3, "arm_r": 4, "head": 5}
# accessories: the browser shows one when the matching bit of the person's mask is set
ACC = {"bag": 1, "backpack": 2, "umbrella": 3, "cup": 4, "phone": 5, "cane": 6}
# held items: the arm is raised to this angle (radians, negative is forward) while holding
# them. The browser's crowd shader uses the same angles.
HOLD = {"umbrella": -0.95, "cup": -0.55, "phone": -1.35, "cane": -0.2}
# and first rolled inward about the z axis by this much, so the hand comes in front of the body
ROLL = {"umbrella": 0.0, "cup": 0.3, "phone": 0.55, "cane": 0.0}


def blender(p):
    """three.js point in metres to Blender axes in metres."""
    return (p[0], -p[2], p[1])


def rot_x(p, pivot, a):
    """Turn p about the x axis through pivot by a (three.js axes), as the crowd shader does."""
    dy, dz = p[1] - pivot[1], p[2] - pivot[2]
    c, n = math.cos(a), math.sin(a)
    return (p[0], pivot[1] + dy * c - dz * n, pivot[2] + dy * n + dz * c)


def rot_z(p, pivot, a):
    """Turn p about the z axis through pivot by a (three.js axes), as the crowd shader does."""
    dx, dy = p[0] - pivot[0], p[1] - pivot[1]
    c, n = math.cos(a), math.sin(a)
    return (pivot[0] + dx * c - dy * n, pivot[1] + dx * n + dy * c, p[2])


class Pieces:
    """Faces collected per (part, channel), vertices shared only within one colour."""

    def __init__(self):
        self.groups = {}

    def add(self, part, chan, acc, pts, colour):
        g = self.groups.setdefault((part, chan, acc), {"verts": [], "faces": [], "cols": [], "index": {}})
        ids = []
        for p in pts:
            key = (round(p[0], 5), round(p[1], 5), round(p[2], 5), colour)
            if key not in g["index"]:
                g["index"][key] = len(g["verts"])
                g["verts"].append(p)
                g["cols"].append(colour)
            ids.append(g["index"][key])
        g["faces"].append(ids)

    def box(self, part, chan, acc, c, size, colour, pose=None):
        """An axis-aligned box (three.js axes) centred at c, optionally turned by pose(p)."""
        hx, hy, hz = size[0] / 2, size[1] / 2, size[2] / 2
        v = [(c[0] + sx * hx, c[1] + sy * hy, c[2] + sz * hz) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
        if pose:
            v = [pose(p) for p in v]
        # index = (sx>0)*4 + (sy>0)*2 + (sz>0); faces wound outward in three.js axes
        for f in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
            self.add(part, chan, acc, [v[i] for i in f], colour)

    def object(self, name, pivots):
        """One mesh object for the whole model (one light bake each), every vertex carrying its
 part, channel and accessory in the attribute _tag and its joint (glTF axes) in _pivot."""
        verts, faces, cols, tags, pivs = [], [], [], [], []
        for (part, chan, acc), g in sorted(self.groups.items()):
            if not g["faces"]:
                continue
            base = len(verts)
            # three.js axes back to Blender axes (a rotation, so the winding stays)
            verts += [blender(p) for p in g["verts"]]
            faces += [[base + i for i in f] for f in g["faces"]]
            cols += g["cols"]
            tags += [(PART_CODE[part.split(":")[0]], chan, acc)] * len(g["verts"])
            pivs += [tuple(round(x, 4) for x in pivots.get(part, (0.0, 0.0, 0.0)))] * len(g["verts"])
        ob = paint.mesh_object(name, verts, faces, cols)
        for attr, values in (("_tag", tags), ("_pivot", pivs)):
            a = ob.data.attributes.new(attr, "FLOAT_VECTOR", "POINT")
            a.data.foreach_set("vector", [x for v in values for x in v])
        ob["model"] = name
        return ob


def export_crowd(path, objects):
    """Like paint.export_glb, keeping the custom vertex attributes (_tag and _pivot)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for ob in objects:
        ob.select_set(True)
    kwargs = dict(filepath=str(path), export_format="GLB", use_selection=True, export_apply=True,
                  export_materials="NONE", export_normals=False, export_texcoords=False,
                  export_extras=True, export_attributes=True)
    try:
        bpy.ops.export_scene.gltf(**kwargs, export_vertex_color="ACTIVE")
    except TypeError:
        bpy.ops.export_scene.gltf(**kwargs, export_colors=True)


def rounded_box(pieces, part, chan, acc, c, size, colour, around=12, up=6, power=0.35):
    """A soft rounded box (a superellipsoid, three.js axes) centred at c: the close figures'
 backpack (ticket W11). power below 1 squares it off; 1 would be an ellipsoid."""
    hx, hy, hz = size[0] / 2, size[1] / 2, size[2] / 2
    sp = lambda v, e: math.copysign(abs(v) ** e, v)
    rows = []
    for j in range(up + 1):
        v = -math.pi / 2 + math.pi * j / up
        rows.append([(c[0] + hx * sp(math.cos(v), power) * sp(math.cos(u), power), c[1] + hy * sp(math.sin(v), power),
                      c[2] + hz * sp(math.cos(v), power) * sp(math.sin(u), power))
                     for u in [2 * math.pi * i / around for i in range(around)]])
    for j in range(up):
        for i in range(around):
            q = [rows[j][i], rows[j][(i + 1) % around], rows[j + 1][(i + 1) % around], rows[j + 1][i]]
            for tri in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
                # wind each face outward: its normal points away from the centre
                a, b, d = tri
                n = ((b[1] - a[1]) * (d[2] - a[2]) - (b[2] - a[2]) * (d[1] - a[1]),
                     (b[2] - a[2]) * (d[0] - a[0]) - (b[0] - a[0]) * (d[2] - a[2]),
                     (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0]))
                m = [(a[k] + b[k] + d[k]) / 3 - c[k] for k in range(3)]
                if abs(n[0]) + abs(n[1]) + abs(n[2]) < 1e-12:
                    continue  # a pole: the row has shrunk to a point
                pieces.add(part, chan, acc, list(tri) if sum(n[k] * m[k] for k in range(3)) >= 0 else [a, d, b], colour)


def add_accessories(pieces, info, colours, smooth=False):
    """Small props made here, placed on this figure: bag, backpack, umbrella, cup, phone, cane.

 Sizes follow the figure (the anime figures are slimmer than the old blocky ones): info has
 the pivots, the right hand's palm (hand_r), the torso's half width (side_x), its back
 (back_z), and the hip and neck heights.
 """
    piv = info["pivots"]
    hr = info["hand_r"]
    sx, back, hip, neck = info["side_x"], info["back_z"], info["hip_y"], info["neck_y"]
    torso = neck - hip

    # shoulder bag on the left hip (the character's left is +x), strap up to the shoulder
    a = ACC["bag"]
    pieces.box("body", ACCENT, a, (sx + 0.05, hip + 0.06, 0.0), (0.08, 0.24, 0.28), GREY)
    pieces.box("body", FIXED, a, (sx + 0.02, hip + 0.06 + torso / 2, 0.0), (0.03, torso - 0.02, 0.04), colours["strap"])

    # backpack: a soft box on the back with a darker flap (rounded on the close figures, W11)
    a = ACC["backpack"]
    w = min(0.36, 2 * sx * 0.95)
    if smooth:
        rounded_box(pieces, "body", ACCENT, a, (0.0, hip + torso * 0.52, back - 0.08), (w, torso * 0.74, 0.18), GREY)
        rounded_box(pieces, "body", FIXED, a, (0.0, hip + torso * 0.8, back - 0.095), (w + 0.012, torso * 0.2, 0.17),
                    colours["strap"], around=12, up=4, power=0.3)
    else:
        pieces.box("body", ACCENT, a, (0.0, hip + torso * 0.52, back - 0.08), (w, torso * 0.72, 0.17), GREY)
        pieces.box("body", FIXED, a, (0.0, hip + torso * 0.84, back - 0.09), (w + 0.01, torso * 0.16, 0.19), colours["strap"])

    # held items are modelled in the holding pose, then turned back into the rest pose
    def held(name):
        ang, roll = HOLD[name], ROLL[name]
        pivot = piv["arm_r"]
        h = rot_x(rot_z(hr, pivot, roll), pivot, ang)
        return h, (lambda p: rot_z(rot_x(p, pivot, -ang), pivot, -roll))

    a = ACC["umbrella"]
    h, back_to_rest = held("umbrella")
    top = 2.1
    pieces.box("arm_r", FIXED, a, (h[0], (h[1] + top) / 2, h[2]), (0.03, top - h[1], 0.03), colours["shaft"], back_to_rest)
    # canopy: an eight-sided cone, its rim sloping down
    rim, apex, n = 0.74, (h[0], top + 0.16, h[2]), 8
    ring = [(h[0] + rim * math.cos(2 * math.pi * k / n), top - 0.12, h[2] + rim * math.sin(2 * math.pi * k / n)) for k in range(n)]
    for k in range(n):
        p0, p1 = ring[k], ring[(k + 1) % n]
        pieces.add("arm_r", ACCENT, a, [back_to_rest(q) for q in (apex, p1, p0)], GREY)
        pieces.add("arm_r", FIXED, a, [back_to_rest(q) for q in ((h[0], top - 0.02, h[2]), p0, p1)], colours["under"])

    a = ACC["cup"]
    h, back_to_rest = held("cup")
    # held in the palm, standing up
    cx, cy, cz = h[0], h[1] + 0.04, h[2] + 0.05
    pieces.box("arm_r", FIXED, a, (cx, cy, cz), (0.08, 0.13, 0.08), colours["cup"], back_to_rest)
    pieces.box("arm_r", FIXED, a, (cx, cy, cz), (0.09, 0.05, 0.09), colours["sleeve"], back_to_rest)
    pieces.box("arm_r", FIXED, a, (cx, cy + 0.075, cz), (0.075, 0.025, 0.075), colours["lid"], back_to_rest)

    a = ACC["phone"]
    h, back_to_rest = held("phone")
    pieces.box("arm_r", FIXED, a, (h[0], h[1] + 0.05, h[2] + 0.03), (0.075, 0.14, 0.02), colours["phone"], back_to_rest)
    pieces.box("arm_r", FIXED, a, (h[0], h[1] + 0.05, h[2] + 0.016), (0.062, 0.115, 0.01), colours["screen"], back_to_rest)

    a = ACC["cane"]
    h, back_to_rest = held("cane")
    pieces.box("arm_r", FIXED, a, (h[0], h[1] / 2, h[2] + 0.03), (0.032, h[1], 0.032), colours["cane"], back_to_rest)
    pieces.box("arm_r", FIXED, a, (h[0], h[1] + 0.02, h[2] + 0.06), (0.036, 0.036, 0.12), colours["cane"], back_to_rest)


def load_dog(path, name, coat_families, height=0.62):
    """The Kenney Cube Pets dog, split into body and legs (diagonal pairs swing together)."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    for o in new:
        if o.type == "ARMATURE" and o.animation_data:
            o.animation_data.action = None
    bpy.context.view_layer.update()
    meshes = [o for o in new if o.type == "MESH" and o.data.materials]
    img = next(i for i in bpy.data.images if i.size[0] > 0 and i.users)
    W, H = img.size
    px = list(img.pixels[:])

    def sample(u, v):
        x = min(W - 1, max(0, int(u * W)))
        y = min(H - 1, max(0, int(v * H)))
        i = (y * W + x) * 4
        return tuple(px[i:i + 3])

    depsgraph = bpy.context.evaluated_depsgraph_get()
    raw = []
    for ob in meshes:
        ev = ob.evaluated_get(depsgraph)
        me = ev.to_mesh()
        mw = ob.matrix_world.copy()
        uv = me.uv_layers[0].data
        # which mesh this is: the object (or its parent node) is named body or leg-<side>
        names = [ob.name] + ([ob.parent.name] if ob.parent else []) + ([ob.parent_bone] if ob.parent_bone else [])
        label = next((n for n in names if "leg" in n), "body")
        for poly in me.polygons:
            us = [uv[li].uv for li in poly.loop_indices]
            u = sum(t[0] for t in us) / len(us)
            v = sum(t[1] for t in us) / len(us)
            raw.append((label, [mw @ me.vertices[vi].co for vi in poly.vertices], kenney.family(u, v), sample(u, v)))
        ev.to_mesh_clear()
    top = max(p.z for _, pts, _, _ in raw for p in pts)
    s = height / top
    pieces = Pieces()
    pivots = {"body": (0.0, 0.0, 0.0)}
    for label, pts, fam, col in raw:
        part = "body"
        if "leg" in label:
            front = "front" in label
            left = "left" in label
            part = "leg_l" if front == left else "leg_r"  # trot: diagonal pairs together
        chan = HAIR if fam in coat_families else FIXED
        q = [(p.x * s, p.z * s, -p.y * s) for p in pts]
        if part != "body":
            part = f"{part}:{label}"
            if part not in pivots:
                legs = [(p.x * s, p.z * s, -p.y * s) for lb, ps, _, _ in raw if lb == label for p in ps]
                pivots[part] = (sum(p[0] for p in legs) / len(legs), max(p[1] for p in legs), sum(p[2] for p in legs) / len(legs))
        pieces.add(part, chan, 0, q, GREY if chan != FIXED else kenney.soften(col))
    for o in new:
        bpy.data.objects.remove(o, do_unlink=True)
    for o in list(bpy.data.objects):
        if o.name.startswith("Icosphere"):
            bpy.data.objects.remove(o, do_unlink=True)
    return pieces, pivots
