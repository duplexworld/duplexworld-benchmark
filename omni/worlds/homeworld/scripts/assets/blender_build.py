# new assets, author HomeWorld's custom objects in Blender and export each as a mesh.json for pack.py
"""Run (CPU only, background):

 nice -n 10 /usr/local/bin/blender -b --factory-startup -noaudio --python scripts/assets/blender_build.py -- \
 --spec <spec.json> --out worlds/homeworld/data/assets/build

spec.json: {"assets": [{"name":..., "kind":...,...params},...]}. Kinds: socket_plate, lamp_cord, smart_speaker,
power_strip, popcorn_bag, printer_body, printer_door, printer_cartridge, tv_screen (see each builder).

Conventions: Blender metres, Z up. Unity (THOR) coordinates are (x, y, z) = (bx, bz, by), so the asset's front, which
faces the room, is Blender +Y when it should face THOR +Z. The asset pivot is the Blender origin. Materials carry
custom properties read by the exporter: hw_color [r, g, b] 0..1 (sRGB), hw_rough, hw_metal, hw_emit [r, g, b] (0 = none),
hw_image (a PNG path; the faces get UVs from planar_uv). Every triangle is written with its corner normal and UV.
"""
from __future__ import annotations

import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def arg(name, default=None):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


# ------------------------------------------------------------------ scene and materials
def reset():
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for coll in (bpy.data.meshes, bpy.data.curves, bpy.data.materials):
        for d in list(coll):
            coll.remove(d)


def mat(name, color, rough=0.6, metal=0.0, emit=None, image=None, emit_image=None):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if emit_image:
        m["hw_emit_image"] = float(emit_image)
    m["hw_color"] = list(color)
    m["hw_rough"] = float(rough)
    m["hw_metal"] = float(metal)
    m["hw_emit"] = list(emit or (0.0, 0.0, 0.0))
    if image:
        m["hw_image"] = image
    return m


def mesh_obj(name, bm, material, smooth_angle=None):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if smooth_angle is not None:
        for p in me.polygons:
            p.use_smooth = True
        me.set_sharp_from_angle(angle=math.radians(smooth_angle))
    me.materials.append(material)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def box(name, size, center, material, bevel=0.0, segs=2, smooth=None):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
    if bevel > 0:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel, segments=segs, profile=0.5, affect="EDGES", clamp_overlap=True)
    bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
    return mesh_obj(name, bm, material, smooth if smooth is not None else (40 if bevel > 0 else None))


def cyl(name, r, h, center, material, segs=32, axis="Z", r2=None, smooth=40):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r, radius2=r if r2 is None else r2, depth=h)
    if axis == "X":
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(90), 3, "Y"))
    elif axis == "Y":
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(90), 3, "X"))
    bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
    return mesh_obj(name, bm, material, smooth)


def torus(name, R, r, center, material, major=48, minor=12):
    bm = bmesh.new()
    verts = []
    for i in range(major):
        a = 2 * math.pi * i / major
        ring = []
        for j in range(minor):
            b = 2 * math.pi * j / minor
            x = (R + r * math.cos(b)) * math.cos(a)
            y = (R + r * math.cos(b)) * math.sin(a)
            z = r * math.sin(b)
            ring.append(bm.verts.new((x + center[0], y + center[1], z + center[2])))
        verts.append(ring)
    for i in range(major):
        for j in range(minor):
            a, b = verts[i][j], verts[(i + 1) % major][j]
            c, d = verts[(i + 1) % major][(j + 1) % minor], verts[i][(j + 1) % minor]
            bm.faces.new((a, b, c, d))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return mesh_obj(name, bm, material, 60)


def tube(name, pts, radius, material, res=10):
    """A cord: a 3D poly spline through pts (Blender coords) with a round bevel, smooth shaded."""
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = radius
    cu.bevel_resolution = 3
    cu.use_fill_caps = True
    sp = cu.splines.new("POLY")
    sp.points.add(len(pts) - 1)
    for p, q in zip(sp.points, pts):
        p.co = (q[0], q[1], q[2], 1.0)
    sp.use_smooth = True
    cu.materials.append(material)
    ob = bpy.data.objects.new(name, cu)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def planar_uv(ob, axes=("x", "z"), flip_u=False):
    """UVs for every face of ob from a planar projection on two Blender axes, normalised to the object's box."""
    me = ob.data
    if not me.uv_layers:
        me.uv_layers.new(name="UV")
    uv = me.uv_layers.active.data
    idx = {"x": 0, "y": 1, "z": 2}
    a, b = idx[axes[0]], idx[axes[1]]
    co = [v.co for v in me.vertices]
    amin, amax = min(c[a] for c in co), max(c[a] for c in co)
    bmin, bmax = min(c[b] for c in co), max(c[b] for c in co)
    for loop in me.loops:
        c = co[loop.vertex_index]
        u = (c[a] - amin) / max(1e-9, amax - amin)
        v = (c[b] - bmin) / max(1e-9, bmax - bmin)
        uv[loop.index].uv = (1 - u if flip_u else u, v)


def chaikin(pts, rounds=3):
    for _ in range(rounds):
        out = [pts[0]]
        for p, q in zip(pts, pts[1:]):
            out += [[0.75 * p[i] + 0.25 * q[i] for i in range(3)], [0.25 * p[i] + 0.75 * q[i] for i in range(3)]]
        out.append(pts[-1])
        pts = out
    return pts


# ------------------------------------------------------------------ export
def u_of(v):  # Blender -> Unity
    return [v[0], v[2], v[1]]


def export(name, out_dir, meta):
    dg = bpy.context.evaluated_depsgraph_get()
    tris, mats, allp = {}, {}, []
    for ob in bpy.context.scene.objects:
        if ob.type not in ("MESH", "CURVE"):
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        mw = ob.matrix_world
        nm = mw.to_3x3().inverted_safe().transposed()
        cn = me.corner_normals
        uvl = me.uv_layers.active.data if me.uv_layers else None
        slots = [s.material for s in ob.material_slots] or [None]
        for t in me.loop_triangles:
            m = slots[t.material_index] if t.material_index < len(slots) else slots[0]
            mname = m.name if m else "default"
            if mname not in mats:
                mats[mname] = {k: (list(m[k]) if hasattr(m[k], "__len__") and not isinstance(m[k], str) else m[k]) for k in m.keys() if k.startswith("hw_")} if m else {"hw_color": [0.8, 0.8, 0.8]}
            T = tris.setdefault(mname, {"p": [], "n": [], "uv": []})
            ps = [u_of(mw @ me.vertices[me.loops[li].vertex_index].co) for li in t.loops]
            ns = [u_of((nm @ cn[li].vector).normalized()) for li in t.loops]
            uvs = [list(uvl[li].uv) if uvl else [0.5, 0.5] for li in t.loops]
            # Unity front faces: cross(p1 - p0, p2 - p0) points out (along the corner normals)
            e1 = [ps[1][i] - ps[0][i] for i in range(3)]
            e2 = [ps[2][i] - ps[0][i] for i in range(3)]
            cr = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]]
            nsum = [sum(n[i] for n in ns) for i in range(3)]
            order = (0, 1, 2) if sum(cr[i] * nsum[i] for i in range(3)) >= 0 else (0, 2, 1)
            for k in order:
                T["p"].append([round(x, 5) for x in ps[k]])
                T["n"].append([round(x, 4) for x in ns[k]])
                T["uv"].append([round(x, 4) for x in uvs[k]])
                allp.append(ps[k])
        ev.to_mesh_clear()
    lo = [min(p[i] for p in allp) for i in range(3)]
    hi = [max(p[i] for p in allp) for i in range(3)]
    os.makedirs(os.path.join(out_dir, name), exist_ok=True)
    doc = {"name": name, "materials": mats, "tris": tris, "bbox": [lo, hi], "meta": meta,
           "n_tris": sum(len(T["p"]) // 3 for T in tris.values())}
    with open(os.path.join(out_dir, name, "mesh.json"), "w") as f:
        json.dump(doc, f)
    print(f"[hw] {name}: {doc['n_tris']} tris, bbox {[round(x, 3) for x in lo]} {[round(x, 3) for x in hi]}")


# ------------------------------------------------------------------ palette (THOR's look: clean, slightly glossy)
IVORY = (0.93, 0.92, 0.88)
WHITE_PLASTIC = (0.94, 0.94, 0.93)
SLOT_BLACK = (0.05, 0.05, 0.05)
BRASS = (0.80, 0.64, 0.28)
CORD_WHITE = (0.90, 0.89, 0.86)
CORD_BLACK = (0.08, 0.08, 0.09)


# ------------------------------------------------------------------ builders
def build_socket_plate(a):
    """A US duplex wall socket, pivot at the back centre on the wall, front facing Blender +Y (THOR +z). ``scale``
 enlarges it a little so it reads at glasses resolution (default 1.2)."""
    s = float(a.get("scale", 1.2))
    plate = mat("plate", IVORY, 0.35)
    face = mat("face", IVORY, 0.3)
    slot = mat("slot", SLOT_BLACK, 0.9)
    screw = mat("screw", (0.75, 0.75, 0.72), 0.3, 0.8)
    W, H, T = 0.070 * s, 0.114 * s, 0.006 * s
    box("plate", (W, T, H), (0, T / 2, 0), plate, bevel=0.0025 * s)
    for dz in (0.024 * s, -0.024 * s):
        box(f"recept{dz:+.3f}", (0.034 * s, 0.004 * s, 0.040 * s), (0, T + 0.002 * s, dz), face, bevel=0.004 * s)
        for dx in (-0.0065 * s, 0.0065 * s):
            box(f"slot{dz:+.3f}{dx:+.3f}", (0.0022 * s, 0.0012 * s, (0.0085 if dx > 0 else 0.0068) * s),
                (dx, T + 0.0043 * s, dz + 0.004 * s), slot)
        cyl(f"ground{dz:+.3f}", 0.0024 * s, 0.0012 * s, (0, T + 0.0043 * s, dz - 0.009 * s), slot, segs=16, axis="Y")
    cyl("screw", 0.003 * s, 0.002 * s, (0, T + 0.001 * s, 0), screw, segs=16, axis="Y")
    return {"socket_centres_local": [[0, 0.024 * s], [0, -0.024 * s]], "thickness": T + 0.004 * s, "scale": s}


def plug_parts(prefix, origin, forward, up, cord_mat, body_mat, scale=1.2):
    """A two-prong plug, body centred at origin, prongs pointing along forward (unit Blender vectors).
 Returns the point where the cord leaves the plug's back."""
    s = scale
    f, u = Vector(forward).normalized(), Vector(up).normalized()
    r = f.cross(u).normalized()
    m = Matrix((r, f, u)).transposed()  # local x = right, y = forward, z = up
    rot = m.to_4x4()
    bw, bd, bh = 0.030 * s, 0.026 * s, 0.036 * s

    def place(ob, local):
        ob.matrix_world = Matrix.Translation(Vector(origin)) @ rot @ Matrix.Translation(Vector(local))

    place(box(prefix + "body", (bw, bd, bh), (0, 0, 0), body_mat, bevel=0.005 * s), (0, 0, 0))
    place(cyl(prefix + "relief", 0.0055 * s, 0.018 * s, (0, 0, 0), body_mat, segs=16, axis="Y", r2=0.0042 * s), (0, -bd / 2 - 0.008 * s, 0))
    brass = mat("brass", BRASS, 0.25, 0.9)
    for dx in (-0.0065 * s, 0.0065 * s):
        place(box(prefix + f"prong{dx:+.3f}", (0.0016 * s, 0.016 * s, (0.0065 if dx > 0 else 0.0055) * s), (0, 0, 0), brass), (dx, bd / 2 + 0.008 * s, 0))
    back = Vector(origin) + rot.to_3x3() @ Vector((0, -bd / 2 - 0.017 * s, 0))
    return [back.x, back.y, back.z], bd


def build_lamp_cord(a):
    """A lamp's cord with its plug, in WORLD coordinates (Blender = THOR (x, z, y)) minus ``pivot`` (THOR xyz), so
 it is spawned at ``pivot``. ``path`` THOR points from the lamp base to the plug's back; ``plug``: {"pos": THOR xyz,
 "forward": THOR xyz (prong direction), "up": THOR xyz}. ``color``: white or black."""
    piv = a["pivot"]
    tb = lambda p: [p[0] - piv[0], p[2] - piv[2], p[1] - piv[1]]  # THOR -> Blender, relative to the pivot
    td = lambda d: [d[0], d[2], d[1]]
    col = CORD_BLACK if a.get("color") == "black" else CORD_WHITE
    cord = mat("cord", col, 0.55)
    body = mat("plugbody", (0.12, 0.12, 0.13) if a.get("color") == "black" else WHITE_PLASTIC, 0.4)
    back, _ = plug_parts("plug_", tb(a["plug"]["pos"]), td(a["plug"]["forward"]), td(a["plug"]["up"]), cord, body, float(a.get("plug_scale", 1.2)))
    pts = [tb(p) for p in a["path"]] + [back]
    pts = chaikin(pts, int(a.get("smooth", 3)))
    tube("cord", pts, float(a.get("radius", 0.0035)), cord)
    return {"pivot": piv}


def build_smart_speaker(a):
    """A home smart speaker pod (no marks): fabric-covered cylinder, dark top cap with four buttons, a light ring
 round the top edge. state: off | idle | playing. Pivot at the bottom centre."""
    st = a.get("state", "off")
    R, H = 0.050, 0.085
    fabric = mat("fabric", (0.22, 0.23, 0.25), 0.95, image=a.get("fabric_tex"))
    cap = mat("cap", (0.10, 0.10, 0.11), 0.35)
    btn = mat("button", (0.16, 0.16, 0.17), 0.5)
    foot = mat("foot", (0.05, 0.05, 0.05), 0.9)
    ring_col = {"off": (0.12, 0.13, 0.15), "idle": (0.80, 0.90, 1.00), "playing": (0.15, 0.75, 1.00)}[st]
    ring_emit = {"off": (0, 0, 0), "idle": (0.45, 0.55, 0.70), "playing": (0.2, 1.3, 2.2)}[st]
    ring = mat(f"ring_{st}", ring_col, 0.2, emit=ring_emit)
    body = cyl("body", R, H - 0.010, (0, 0, (H - 0.010) / 2 + 0.002), fabric, segs=48)
    planar_uv(body, ("x", "z"))
    cyl("foot", R - 0.004, 0.003, (0, 0, 0.0015), foot, segs=48)
    torus("ring", R - 0.0035, 0.0045, (0, 0, H - 0.008), ring, major=64, minor=12)
    cyl("cap", R - 0.007, 0.006, (0, 0, H - 0.005), cap, segs=48, r2=R - 0.009)
    for k, ang in enumerate((45, 135, 225, 315)):
        rr = 0.022
        cyl(f"btn{k}", 0.0045, 0.0016, (rr * math.cos(math.radians(ang)), rr * math.sin(math.radians(ang)), H - 0.0012), btn, segs=16)
    if st == "playing":  # a second, inner band lights up while playing: the ring reads thicker and brighter
        torus("glow", R - 0.0115, 0.0022, (0, 0, H - 0.0035), mat("glowband", (0.2, 0.7, 1.0), 0.3, emit=(0.1, 0.8, 1.6)), major=64, minor=8)
    return {"state": st, "radius": R, "height": H}


BUILDERS = {"socket_plate": build_socket_plate, "lamp_cord": build_lamp_cord, "smart_speaker": build_smart_speaker}


def main():
    spec = json.load(open(arg("--spec")))
    out = arg("--out", "worlds/homeworld/data/assets/build")
    only = arg("--only")
    extra = {}
    try:  # the remaining kinds live in a second file (printer, strip, popcorn, screen)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import blender_more  # noqa: E402

        extra = blender_more.builders(globals())
    except ImportError:
        pass
    builders = dict(BUILDERS, **extra)
    for a in spec["assets"]:
        if only and a["name"] not in only.split(","):
            continue
        reset()
        meta = builders[a["kind"]](a) or {}
        export(a["name"], out, dict(meta, kind=a["kind"], spec=a))


main()
