# new assets, Blender builder for the kitchen range hood (hw_hood_off, hw_hood_low, hw_hood_high)
"""Run (CPU only, background), like blender_build.py:

 nice -n 10 /usr/local/bin/blender -b --factory-startup -noaudio --python scripts/assets/blender_hood.py -- \
 --spec worlds/homeworld/data/assets/specs/house_extras.json --out worlds/homeworld/data/assets/build

Reuses blender_build.py's helpers (reset, mat, box, cyl, mesh_obj, export) by executing the part of that file above its
BUILDERS table, so nothing in it is edited or copied. Kind: range_hood, state off | low | high.

Island chimney hood (the Test-01 stove is a peninsula, no wall behind it). Pivot = centre of the canopy underside;
front (control strip, angled grille and lights) faces Blender +Y (THOR +z); the chimney rises to the ceiling.
Sizes in metres: canopy 0.75 wide, 0.50 deep, 0.38 high; chimney 0.30 square to ``total_h`` above the pivot.
Because the 5.0.0 build has an albedo texture only, "lit" parts are bright colours: warm or white lenses, a bright
indicator, dark slots in the grille when running (the grille is plain when off).
"""
import math
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(_here, "blender_build.py")).read().split("\nBUILDERS =")[0]
exec(compile(_src, os.path.join(_here, "blender_build.py"), "exec"), globals())  # helpers: reset, mat, box, cyl, export, arg, ...

W, D = 0.75, 0.50
PROFILE = [(-0.25, 0.0), (0.15, 0.0), (0.25, 0.10), (0.25, 0.21), (0.16, 0.38), (-0.16, 0.38), (-0.25, 0.21)]  # (y, z)
STEEL = (0.74, 0.75, 0.77)


def extrude_profile(name, pts, x0, x1, material):
    """A convex prism: the (y, z) polygon extruded along x from x0 to x1, flat shaded."""
    bm = bmesh.new()
    a = [bm.verts.new((x0, y, z)) for y, z in pts]
    b = [bm.verts.new((x1, y, z)) for y, z in pts]
    bm.faces.new(a)
    bm.faces.new(list(reversed(b)))
    n = len(pts)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((a[i], a[j], b[j], b[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return mesh_obj(name, bm, material)


def tilted_box(name, size, center, angle_deg, material):
    """A box (local x, y thin, z long) tilted about the x axis by angle_deg around its own centre, then moved to center."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=Vector(size), verts=bm.verts)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(angle_deg), 3, "X"))
    bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
    return mesh_obj(name, bm, material)


def face_normals_to(ob, n):
    """Custom corner normals: every corner of ob shades as if facing n. A lit lens faces down and would read dull in room
 light; with an albedo-only build its brightness must come from the colour and from this shading."""
    me = ob.data
    v = Vector(n).normalized()
    me.normals_split_custom_set([v] * len(me.loops))


def build_range_hood(a):
    st = a.get("state", "off")
    total_h = float(a.get("total_h", 0.715))
    steel = mat("steel", STEEL, 0.30, 0.8)
    steel_dk = mat("steel_dk", (0.55, 0.56, 0.58), 0.4, 0.8)
    # lit parts: (colour, emission) per state
    lens_col = {"off": (0.62, 0.64, 0.66), "low": (1.0, 0.90, 0.58), "high": (1.0, 1.0, 0.96)}[st]
    lens_em = {"off": (0, 0, 0), "low": (1.0, 0.8, 0.4), "high": (1.5, 1.4, 1.2)}[st]
    lens = mat(f"lens_{st}", lens_col, 0.15, emit=lens_em)
    grille_col = (0.60, 0.61, 0.63)
    slot_col = {"off": (0.56, 0.57, 0.59), "low": (0.07, 0.07, 0.08), "high": (0.02, 0.02, 0.025)}[st]
    grille = mat("grille", grille_col, 0.35, 0.7)
    slot = mat(f"slot_{st}", slot_col, 0.8)
    glass = mat("ctrl_glass", (0.05, 0.05, 0.06), 0.15)
    btn = mat("btn", (0.70, 0.71, 0.73), 0.4, 0.6)
    dot_off = mat("dot_off", (0.20, 0.21, 0.22), 0.4)
    green = mat("dot_green", (0.15, 1.0, 0.35), 0.2, emit=(0.1, 1.0, 0.3))
    blue = mat("dot_blue", (0.25, 0.65, 1.0), 0.2, emit=(0.15, 0.6, 1.4))

    extrude_profile("canopy", PROFILE, -W / 2, W / 2, steel)
    box("chimney", (0.30, 0.30, total_h - 0.38 + 0.01), (0, 0, 0.38 + (total_h - 0.38 - 0.01) / 2 + 0.01), steel, bevel=0.002, segs=1)
    box("chimney_collar", (0.325, 0.325, 0.022), (0, 0, 0.385), steel_dk, bevel=0.002, segs=1)
    # angled front band: from (y 0.15, z 0) to (y 0.25, z 0.10), outward normal (0, +.707, -.707)
    mid = Vector((0, 0.20, 0.05))
    nrm = Vector((0, 0.7071, -0.7071))
    tilt = -45.0
    tilted_box("band_grille", (0.36, 0.004, 0.130), mid + nrm * 0.002, tilt, grille)
    for k in range(12):
        x = -0.165 + 0.030 * k
        tilted_box(f"slot{k}", (0.0075, 0.0012, 0.112), mid + Vector((x, 0, 0)) + nrm * 0.0046, tilt, slot)
    for sx in (-1, 1):
        lo = tilted_box(f"lens{sx:+d}", (0.115, 0.004, 0.125), Vector((sx * 0.2675, mid.y, mid.z)) + nrm * 0.002, tilt, lens)
        if st != "off":
            face_normals_to(lo, (0, 1.0, 0.35))
        cyl(f"down{sx:+d}", 0.034, 0.004, (sx * 0.265, 0.0, -0.002), lens, segs=32)  # the two downlights on the flat underside
    # control strip on the vertical front band (y 0.25, z 0.10..0.21)
    box("ctrl", (0.30, 0.003, 0.048), (0, 0.2515, 0.158), glass)
    for k, x in enumerate((-0.105, -0.065, -0.025)):
        cyl(f"btn{k}", 0.0065, 0.003, (x, 0.2535, 0.158), btn, segs=20, axis="Y")
    on1 = st in ("low", "high")
    cyl("dot1", 0.0065, 0.003, (0.055, 0.2535, 0.158), green if on1 else dot_off, segs=20, axis="Y")
    cyl("dot2", 0.0065, 0.003, (0.095, 0.2535, 0.158), blue if st == "high" else dot_off, segs=20, axis="Y")
    return {"state": st, "total_h": total_h,
            "colliders": [[[-W / 2, 0.0, -D / 2], [W / 2, 0.38, D / 2]], [[-0.15, 0.38, -0.15], [0.15, total_h, 0.15]]]}


def main():
    spec = json.load(open(arg("--spec")))
    out = arg("--out", "worlds/homeworld/data/assets/build")
    only = arg("--only")
    for s in spec["assets"]:
        if s["kind"] != "range_hood" or (only and s["name"] not in only.split(",")):
            continue
        reset()
        meta = build_range_hood(s) or {}
        export(s["name"], out, dict(meta, kind=s["kind"], spec=s, objectType="Undefined"))


main()
