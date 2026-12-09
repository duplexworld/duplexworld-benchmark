# pointer robot_hand: a stylised robot hand (index finger out), modelled from primitives in Blender and written as an AI2-THOR runtime asset
"""Run with Blender (5.x), never with the call's Python:

 nice -n 10 blender -b --factory-startup -P scripts/pointer/robot_hand_blender.py -- --out data/pointer/robot_hand [--preview p.png]

What it makes, in plain words: a robot's right hand and forearm, built from rounded boxes, cylinders and ball joints
(off-white shells, graphite joints, one lavender ring at the wrist and a small lavender light on the back of the hand),
the index finger straight out, the other three fingers curled into the palm, the thumb tucked along the side. Nothing
is downloaded; every shape is made here.

Written to ``--out``:
- ``robot_hand_R.json`` and ``robot_hand_L.json``: THOR runtime assets (``CreateRuntimeAsset``'s ``asset`` dict: one
 vertex per face corner in Unity's frame, Unity's clockwise winding, uvs into the colour atlas); the left hand is the
 right one mirrored;
- ``robot_hand_albedo.png``: the colour atlas (one swatch per part colour);
- ``robot_hand_meta.json``: the hand's frame and sizes (see ``src/pointer/hand.py``).

The hand's own frame (Unity, metres): origin at the index fingertip, +z along the index finger, +y out of the back of
the hand, +x toward the little finger for the right hand (toward the thumb for the left one). Blender builds it with
X = Unity x, Y = Unity z, Z = Unity y.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bpy
import bmesh
from mathutils import Matrix, Vector

CM = 0.01
# colour atlas: 8 swatches of 16 px in one row (sRGB)
COLOURS = {
    "shell": (226, 229, 236),     # off-white plastic shells
    "shell_dark": (196, 200, 212),  # the panels' second tone
    "joint": (52, 55, 66),        # graphite ball joints and the palm
    "accent": (138, 104, 236),    # lavender: the wrist ring, the light on the back of the hand
    "pad": (70, 72, 84),          # finger pads
    "metal": (150, 154, 166),     # the forearm's inner sleeve
}
NAMES = list(COLOURS)
WRIST_BEND = 14.0  # degrees, the forearm turned toward the palm side at the wrist
SW = 16


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", default=None, help="also render a Cycles preview from a glasses-like view")
    ap.add_argument("--samples", type=int, default=32)
    ap.add_argument("--threads", type=int, default=8)
    return ap.parse_args(argv)


PARTS: list = []  # (object, colour name)


def _mat(name: str):
    m = bpy.data.materials.get(name)
    if m is None:
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        bsdf = m.node_tree.nodes.get("Principled BSDF")
        r, g, b = (c / 255.0 for c in COLOURS[name])
        bsdf.inputs["Base Color"].default_value = (r ** 2.2, g ** 2.2, b ** 2.2, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.45 if name != "metal" else 0.3
    return m


def _finish(ob, colour: str, bevel: float = 0.0, segs: int = 3):
    if bevel > 0:
        mod = ob.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = segs
        mod.limit_method = "NONE"
    ob.data.materials.append(_mat(colour))
    PARTS.append((ob, colour))
    return ob


def rbox(center, size, colour, bevel=0.4 * CM, rot: Matrix = None):
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    ob = bpy.context.active_object
    ob.scale = size
    bpy.ops.object.transform_apply(scale=True)
    m = Matrix.Translation(Vector(center)) @ (rot.to_4x4() if rot is not None else Matrix.Identity(4))
    ob.matrix_world = m
    return _finish(ob, colour, min(bevel, min(size) * 0.45))


def sphere(center, r, colour):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, segments=20, ring_count=12, location=center)
    ob = bpy.context.active_object
    bpy.ops.object.shade_smooth()
    return _finish(ob, colour)


def cyl(a, b, r0, r1, colour, verts=28, squash=(1.0, 1.0), bevel=0.0):
    """A (tapered) cylinder from a to b, its cross-section squashed by ``squash`` (x, z of the cross-section)."""
    a, b = Vector(a), Vector(b)
    L = (b - a).length
    bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=r0, radius2=r1, depth=L)
    ob = bpy.context.active_object
    ob.scale = (squash[0], squash[1], 1.0)
    bpy.ops.object.transform_apply(scale=True)
    q = Vector((0, 0, 1)).rotation_difference((b - a).normalized())
    ob.matrix_world = Matrix.Translation((a + b) / 2) @ q.to_matrix().to_4x4()
    bpy.ops.object.shade_smooth()
    return _finish(ob, colour, bevel, 2)


def finger(base: Vector, lengths, bends_deg, width, thick, splay_deg=0.0, pad=True):
    """Phalanges as rounded shells from ``base`` along +Y, each bending ``bends_deg[i]`` toward the palm (-Z), ball
 joints between them. Returns the tip point."""
    ang = 0.0
    p = Vector(base)
    sp = Matrix.Rotation(math.radians(splay_deg), 3, "Z")
    for i, ln in enumerate(lengths):
        ang += math.radians(bends_deg[i])
        R = sp @ Matrix.Rotation(-ang, 3, "X")  # local +Y turned toward -Z
        d = R @ Vector((0, 1, 0))
        jr = 0.5 * min(width, thick) * (1.05 - 0.06 * i)
        sphere(p, jr, "joint")
        gap = 0.12 * CM
        seg_len = ln - 2 * gap
        c = p + d * (ln / 2)
        w = width * (1.0 - 0.07 * i)
        t = thick * (1.0 - 0.07 * i)
        rbox(c, (w, seg_len, t), "shell", bevel=0.42 * w, rot=R)
        if pad:  # a dark pad on the palm side of each segment
            rbox(c - (R @ Vector((0, 0, 1))) * (t * 0.42), (w * 0.7, seg_len * 0.7, t * 0.3), "pad", bevel=0.12 * w, rot=R)
        p = p + d * ln
    # the rounded tip
    sphere(p - d * (0.15 * CM), 0.5 * min(width, thick) * 0.85, "shell")
    return p + d * (0.5 * min(width, thick) * 0.7)


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    W = 2.15 * CM  # finger width
    T = 1.95 * CM  # finger thickness
    # palm: a graphite core, an off-white back plate rounded at every edge, a lavender light near the wrist
    rbox((0.0, -4.7 * CM, -0.15 * CM), (8.4 * CM, 9.0 * CM, 2.8 * CM), "joint", bevel=1.0 * CM)
    rbox((0.0, -4.9 * CM, 1.0 * CM), (8.6 * CM, 8.2 * CM, 1.4 * CM), "shell", bevel=0.65 * CM)
    rbox((0.0, -5.6 * CM, 1.72 * CM), (6.4 * CM, 5.2 * CM, 0.3 * CM), "shell", bevel=0.14 * CM)
    sphere((2.3 * CM, -7.7 * CM, 1.78 * CM), 0.42 * CM, "accent")
    xs = (-3.1 * CM, -1.0 * CM, 1.05 * CM, 3.0 * CM)
    ys = (0.2 * CM, 0.35 * CM, 0.05 * CM, -0.6 * CM)
    # the knuckle bar and a rounded cap over each knuckle
    cyl((-4.2 * CM, 0.0, 0.2 * CM), (4.1 * CM, -0.7 * CM, 0.2 * CM), 1.15 * CM, 1.15 * CM, "joint")
    for x, y in zip(xs, ys):
        rbox((x, y - 0.9 * CM, 0.95 * CM), (1.9 * CM, 1.9 * CM, 1.0 * CM), "shell_dark", bevel=0.45 * CM)
    # the index finger, straight (a little natural flexion)
    tip = finger(Vector((xs[0], ys[0], 0.25 * CM)), (5.0 * CM, 3.2 * CM, 2.6 * CM), (2, 4, 3), W, T)
    # the three curled fingers
    finger(Vector((xs[1], ys[1], 0.2 * CM)), (4.6 * CM, 2.9 * CM, 2.4 * CM), (80, 88, 55), W, T)
    finger(Vector((xs[2], ys[2], 0.2 * CM)), (4.3 * CM, 2.7 * CM, 2.3 * CM), (82, 88, 55), W * 0.97, T * 0.97, splay_deg=-3)
    finger(Vector((xs[3], ys[3], 0.15 * CM)), (3.6 * CM, 2.2 * CM, 2.0 * CM), (84, 88, 55), W * 0.9, T * 0.9, splay_deg=-6)
    # the thumb, tucked along the side, its tip resting against the curled middle finger
    tb = Vector((-3.8 * CM, -6.6 * CM, -0.9 * CM))
    sphere(tb, 1.35 * CM, "joint")
    m1 = Vector((-5.0 * CM, -3.4 * CM, -1.4 * CM))
    cyl(tb, m1, 1.3 * CM, 1.15 * CM, "shell", bevel=0.0)
    sphere(m1, 1.05 * CM, "joint")
    d1 = Vector((0.40, 0.86, -0.32)).normalized()
    m2 = m1 + d1 * 3.3 * CM
    rbox((m1 + m2) / 2, (W * 1.08, 2.9 * CM, T * 1.05), "shell", bevel=0.4 * W,
         rot=Vector((0, 1, 0)).rotation_difference(d1).to_matrix())
    sphere(m2, 0.92 * CM, "joint")
    d2 = Vector((0.7, 0.62, -0.36)).normalized()
    m3 = m2 + d2 * 2.6 * CM
    rbox((m2 + m3) / 2, (W * 1.02, 2.3 * CM, T), "shell", bevel=0.42 * W, rot=Vector((0, 1, 0)).rotation_difference(d2).to_matrix())
    sphere(m3, 0.85 * CM, "shell")
    # the wrist: a graphite joint with a lavender ring, then a slim forearm (a shell, a metal band, a second shell),
    # bent ``WRIST_BEND`` degrees toward the palm at the wrist, so it drops out of the picture sooner
    n0 = len(PARTS)
    cyl((0.0, -9.0 * CM, -0.15 * CM), (0.0, -11.8 * CM, -0.2 * CM), 2.35 * CM, 2.25 * CM, "joint", squash=(1.4, 0.9))
    cyl((0.0, -10.1 * CM, -0.17 * CM), (0.0, -10.8 * CM, -0.17 * CM), 2.5 * CM, 2.5 * CM, "accent", squash=(1.4, 0.92))
    n1 = len(PARTS)
    cyl((0.0, -11.6 * CM, -0.2 * CM), (0.0, -30.0 * CM, -0.4 * CM), 2.4 * CM, 2.9 * CM, "shell", squash=(1.25, 1.0), bevel=0.25 * CM)
    cyl((0.0, -29.6 * CM, -0.4 * CM), (0.0, -31.2 * CM, -0.42 * CM), 2.7 * CM, 2.7 * CM, "metal", squash=(1.25, 1.0))
    cyl((0.0, -31.0 * CM, -0.42 * CM), (0.0, -60.0 * CM, -0.6 * CM), 2.95 * CM, 3.4 * CM, "shell_dark", squash=(1.25, 1.0), bevel=0.25 * CM)
    pivot = Vector((0.0, -10.5 * CM, -0.2 * CM))
    bend = Matrix.Translation(pivot) @ Matrix.Rotation(math.radians(WRIST_BEND), 4, "X") @ Matrix.Translation(-pivot)
    for ob, _ in PARTS[n1:]:
        ob.matrix_world = bend @ ob.matrix_world
    del n0
    return tip


def bake(tip: Vector):
    """All parts in one mesh, modifiers applied, triangulated; corner normals and atlas uvs per face corner."""
    deps = bpy.context.evaluated_depsgraph_get()
    verts, norms, uvs, tris = [], [], [], []
    for ob, colour in PARTS:
        ev = ob.evaluated_get(deps)
        me = ev.to_mesh()
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bm.to_mesh(me)
        bm.free()
        me.transform(ob.matrix_world)
        if hasattr(me, "corner_normals"):
            cn = [Vector(n.vector) for n in me.corner_normals]
        else:
            me.calc_normals_split()
            cn = [Vector(l.normal) for l in me.loops]
        k = NAMES.index(colour)
        uv = ((k + 0.5) * SW / (SW * len(NAMES)), 0.5)
        for poly in me.polygons:
            idx = []
            for li in poly.loop_indices:
                v = me.vertices[me.loops[li].vertex_index].co - tip
                verts.append((v.x, v.y, v.z))
                norms.append(tuple(cn[li]))
                uvs.append(uv)
                idx.append(len(verts) - 1)
            tris.append(tuple(idx))
        ev.to_mesh_clear()
    return verts, norms, uvs, tris


def thor_asset(name: str, verts, norms, uvs, tris, albedo: str, mirror: bool) -> dict:
    """Blender (X, Y, Z) to Unity (x, y, z) = (X, Z, Y): a reflection, so the winding is reversed (Unity draws clockwise
 faces); the left hand mirrors x as well (a second reflection, so its winding is Blender's own)."""
    sx = -1.0 if mirror else 1.0
    V = [{"x": round(sx * x, 5), "y": round(z, 5), "z": round(y, 5)} for x, y, z in verts]
    N = [{"x": round(sx * x, 4), "y": round(z, 4), "z": round(y, 4)} for x, y, z in norms]
    U = [{"x": round(u, 4), "y": round(v, 4)} for u, v in uvs]
    T = []
    for a, b, c in tris:
        T.extend((a, b, c) if mirror else (a, c, b))
    xs, ys, zs = [p["x"] for p in V], [p["y"] for p in V], [p["z"] for p in V]
    # one small box collider at the wrist (the hand is kinematic and is teleported every frame; it must never push anything)
    cx, cy, cz, h = 0.0, -0.002, -0.10, 0.012
    box = [{"x": cx + dx * h, "y": cy + dy * h, "z": cz + dz * h} for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)]
    box_tris = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
    return {
        "name": name,
        "vertices": V,
        "normals": N,
        "uvs": U,
        "triangles": T,
        "albedoTexturePath": albedo,
        "colliders": [{"vertices": box, "triangles": box_tris}],
        "physicalProperties": {"mass": 0.5, "drag": 0.0, "angularDrag": 0.0, "isKinematic": True, "useGravity": False},
        "visibilityPoints": [{"x": 0.0, "y": 0.0, "z": -0.01}, {"x": 0.0, "y": 0.0, "z": -0.12}],
        "receptacleCandidate": False,
        "yRotOffset": 0.0,
        "annotations": {"objectType": "Undefined", "primaryProperty": "Static", "secondaryProperties": []},
        "_bounds": {"min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]},
    }


def write_atlas(path: Path):
    img = bpy.data.images.new("atlas", width=SW * len(NAMES), height=SW, alpha=False)
    px = []
    for _y in range(SW):
        for k in range(len(NAMES)):
            r, g, b = COLOURS[NAMES[k]]
            px.extend([r / 255.0, g / 255.0, b / 255.0, 1.0] * SW)
    img.pixels = px
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()


def preview(path: str, samples: int, threads: int):
    """A Cycles picture from a glasses-like eye: the hand 0.5 m out, seen from behind and above the right shoulder."""
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = samples
    sc.render.threads_mode = "FIXED"
    sc.render.threads = threads
    sc.render.resolution_x, sc.render.resolution_y = 960, 540
    sc.render.film_transparent = False
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.55, 0.55, 0.6, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
    bpy.ops.object.light_add(type="AREA", location=(0.3, -0.2, 0.9))
    bpy.context.active_object.data.energy = 60
    bpy.context.active_object.data.size = 1.0
    bpy.ops.object.camera_add(location=(0.13, -0.42, 0.22))
    cam = bpy.context.active_object
    cam.data.angle_y = math.radians(60)
    sc.render.resolution_x, sc.render.resolution_y = 960, 540
    d = Vector((0.0, 0.0, 0.0)) - cam.location
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


def main():
    a = args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tip = build()
    if a.preview:
        for ob, _ in PARTS:  # the tip at the origin for the preview too
            ob.matrix_world = Matrix.Translation(-tip) @ ob.matrix_world
        preview(a.preview, a.samples, a.threads)
        for ob, _ in PARTS:
            ob.matrix_world = Matrix.Translation(tip) @ ob.matrix_world
    verts, norms, uvs, tris = bake(tip)
    atlas = out / "robot_hand_albedo.png"
    write_atlas(atlas)
    meta = {"n_vertices": len(verts), "n_triangles": len(tris), "frame": "origin at the index fingertip; +z along the index finger; "
            "+y the back of the hand; +x toward the little finger (right hand)", "parts": len(PARTS), "colours": COLOURS,
            "blender": bpy.app.version_string}
    for side, mirror in (("R", False), ("L", True)):
        asset = thor_asset(f"pointer_robot_hand_{side}", verts, norms, uvs, tris, str(atlas), mirror)
        meta[f"bounds_{side}"] = asset.pop("_bounds")
        (out / f"robot_hand_{side}.json").write_text(json.dumps(asset, separators=(",", ":")))
    (out / "robot_hand_meta.json").write_text(json.dumps(meta, indent=1))
    print("robot_hand:", json.dumps({k: meta[k] for k in ("n_vertices", "n_triangles", "bounds_R")}))


if __name__ == "__main__":  # run by blender -P; imported by plug_props_blender.py
    main()
