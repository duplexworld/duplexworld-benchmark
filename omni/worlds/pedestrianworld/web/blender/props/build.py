"""Props category: small shared dressing models, made here procedurally, in the palette, light baked.

One model of each, all in props.glb, each drawn by the page as one instanced mesh:

- water_tower: the New York wooden roof tank on steel legs, hooped staves, conical roof;
- roof_garden: a wooden deck with planter boxes, bushes, flowers and two small round trees;
- awning: a striped shop awning, 6 m wide, sloping out 1.5 m with a short front flap;
- fire_escape: one floor (3.6 m) of a black iron fire escape: landing, railing and stair;
- street_tree: a small round street tree in a tree pit;
- signboard: a framed shop signboard, 6 m wide, with two little lamps.

Axes are the page's: x east, y up, z south, metres. Every model stands on y = 0 and is centred
on x = 0; wall props (awning, fire_escape, signboard) have their back on the wall at z = 0 and
stick out toward +z, which is south, the sunlit side. The page turns them to face their wall
and darkens the ones on shadow-side walls.

Tint: the first UV coordinate of every vertex is a tint mask (0 or 1). The page multiplies
masked parts by a per-instance colour, so one awning model gives every stripe colour, one
signboard every shop colour and one tree slightly different greens.

 blender -b --factory-startup -P blender/props/build.py -- --out public/models/props --root.
"""

import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import paint  # noqa: E402

A = paint.args()
OUT = Path(A["out"])
P = paint.PALETTE
hx = paint.srgb
C = {
    "stave": hx("#a8714c"), "stave_dark": hx("#966243"), "hoop": hx("#4c4552"), "tank_roof": hx("#6e5550"),
    "steel": hx("#4f4856"), "deck": hx("#c99f72"), "planter": hx("#9a6a4a"), "soil": P["soil"],
    "leaf": hx("#7aa257"), "leaf_light": hx("#a3c46a"), "leaf_dark": hx("#5f8a4a"), "trunk": hx("#7a5640"),
    "white": hx("#fbf6ec"), "cream": hx("#f3e6c4"), "under": hx("#d9cbb0"),
    "iron": hx("#3f3a4a"), "frame": hx("#e9d39a"), "frame_dark": hx("#a88a55"), "brass": hx("#d8b36a"),
    "lamp": hx("#fff0c8"), "pit": hx("#8a6a4e"), "flower": hx("#fff7f0"),
}


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(x * (1 - t) + y * t for x, y in zip(a, b))


class Mesh:
    """Polygons in page axes with an albedo colour and a tint mask per vertex."""

    def __init__(self):
        self.verts, self.faces, self.cols, self.tints = [], [], [], []

    def poly(self, pts, col, normal, tint=0.0):
        """A flat polygon facing `normal`; `col` is one colour or one per point."""
        cols = col if isinstance(col[0], tuple) else [col] * len(pts)
        a, b, c = pts[0], pts[1], pts[2]
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - b[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if sum(n[i] * normal[i] for i in range(3)) < 0:
            pts, cols = pts[::-1], cols[::-1]
        base = len(self.verts)
        self.verts.extend(pts)
        self.cols.extend(cols)
        self.tints.extend([tint] * len(pts))
        self.faces.append(tuple(range(base, base + len(pts))))

    def box(self, x0, y0, z0, x1, y1, z1, col, tint=0.0, bottom=False, top_col=None):
        """An axis-aligned box; the bottom face only when asked (most sit on something)."""
        top = top_col or col
        self.poly([(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)], top, (0, 1, 0), tint)
        if bottom:
            self.poly([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], col, (0, -1, 0), tint)
        self.poly([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], col, (0, 0, 1), tint)
        self.poly([(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)], col, (0, 0, -1), tint)
        self.poly([(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0)], col, (-1, 0, 0), tint)
        self.poly([(x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0)], col, (1, 0, 0), tint)

    def beam(self, a, b, r, col):
        """A thin square bar from point a to point b (for legs, braces, rails)."""
        d = [b[i] - a[i] for i in range(3)]
        length = math.sqrt(sum(x * x for x in d)) or 1.0
        d = [x / length for x in d]
        up = (0, 1, 0) if abs(d[1]) < 0.9 else (1, 0, 0)
        s = (d[1] * up[2] - d[2] * up[1], d[2] * up[0] - d[0] * up[2], d[0] * up[1] - d[1] * up[0])
        sl = math.sqrt(sum(x * x for x in s))
        s = [x / sl * r for x in s]
        t = (d[1] * s[2] - d[2] * s[1], d[2] * s[0] - d[0] * s[2], d[0] * s[1] - d[1] * s[0])
        offs = [(1, 1), (-1, 1), (-1, -1), (1, -1)]
        ring = [tuple(s[i] * p + t[i] * q for i in range(3)) for p, q in offs]
        for k in range(4):
            o0, o1 = ring[k], ring[(k + 1) % 4]
            pts = [tuple(a[i] + o0[i] for i in range(3)), tuple(a[i] + o1[i] for i in range(3)),
                   tuple(b[i] + o1[i] for i in range(3)), tuple(b[i] + o0[i] for i in range(3))]
            mid = [(o0[i] + o1[i]) / 2 for i in range(3)]
            self.poly(pts, col, mid)

    def cylinder(self, cx, cz, y0, y1, r0, r1, n, col, tint=0.0, top=True, col_fn=None, top_col=None):
        """A smooth-sided cylinder or frustum; col_fn(k) may colour each side panel."""
        base = len(self.verts)
        for k in range(n):
            a = 2 * math.pi * k / n
            ca, sa = math.cos(a), math.sin(a)
            c = col_fn(k) if col_fn else col
            self.verts += [(cx + r0 * ca, y0, cz + r0 * sa), (cx + r1 * ca, y1, cz + r1 * sa)]
            self.cols += [c, c]
            self.tints += [tint, tint]
        for k in range(n):
            i0, i1 = base + 2 * k, base + 2 * ((k + 1) % n)
            quad = (i0, i1, i1 + 1, i0 + 1)
            a = 2 * math.pi * (k + 0.5) / n
            self._wind(quad, (math.cos(a), 0, math.sin(a)))
        if top:
            ring = [(cx + r1 * math.cos(2 * math.pi * k / n), y1, cz + r1 * math.sin(2 * math.pi * k / n)) for k in range(n)]
            self.poly(ring, top_col or col, (0, 1, 0), tint)

    def cone(self, cx, cz, y0, y1, r, n, col, tint=0.0, under=None):
        """A cone with its apex at y1; `under` closes its base with a downward face."""
        apex = len(self.verts)
        self.verts.append((cx, y1, cz))
        self.cols.append(col)
        self.tints.append(tint)
        base = len(self.verts)
        for k in range(n):
            a = 2 * math.pi * k / n
            self.verts.append((cx + r * math.cos(a), y0, cz + r * math.sin(a)))
            self.cols.append(col)
            self.tints.append(tint)
        for k in range(n):
            a = 2 * math.pi * (k + 0.5) / n
            self._wind((base + k, base + (k + 1) % n, apex), (math.cos(a), 0.6, math.sin(a)))
        if under:
            ring = [(cx + r * math.cos(2 * math.pi * k / n), y0, cz + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
            self.poly(ring, under, (0, -1, 0), tint)

    def blob(self, cx, cy, cz, rx, ry, rz, col, rng, tint=0.0, seg=8, rings=5, lump=0.12, under=None):
        """A lumpy smooth ball (canopies, bushes); `under` shades its albedo from the top
 colour down to a darker underside, softly, like a painted bush."""
        base = len(self.verts)
        lumps = [rng.uniform(1 - lump, 1 + lump) for _ in range(seg * (rings - 1))]
        top = len(self.verts)
        self.verts.append((cx, cy + ry, cz))
        self.cols.append(col)
        self.tints.append(tint)
        for j in range(1, rings):
            phi = math.pi * j / rings
            for k in range(seg):
                th = 2 * math.pi * k / seg + (0.5 if j % 2 else 0) * 2 * math.pi / seg
                f = lumps[(j - 1) * seg + k]
                x, y, z = math.sin(phi) * math.cos(th), math.cos(phi), math.sin(phi) * math.sin(th)
                self.verts.append((cx + rx * f * x, cy + ry * f * y, cz + rz * f * z))
                self.cols.append(mix(under, col, (y + 0.7) / 1.4) if under else col)
                self.tints.append(tint)
        bottom = len(self.verts)
        self.verts.append((cx, cy - ry * 0.8, cz))
        self.cols.append(under or col)
        self.tints.append(tint)
        ring = lambda j, k: base + 1 + (j - 1) * seg + (k % seg)  # noqa: E731
        centre = (cx, cy, cz)

        def out(ids):
            p = [sum(self.verts[i][a] for i in ids) / len(ids) - centre[a] for a in range(3)]
            return p
        for k in range(seg):
            tri = (top, ring(1, k), ring(1, k + 1))
            self._wind(tri, out(tri))
        for j in range(1, rings - 1):
            for k in range(seg):
                if j % 2:
                    tris = [(ring(j, k), ring(j + 1, k), ring(j + 1, k + 1)), (ring(j, k), ring(j + 1, k + 1), ring(j, k + 1))]
                else:
                    tris = [(ring(j, k), ring(j + 1, k - 1), ring(j + 1, k)), (ring(j, k), ring(j + 1, k), ring(j, k + 1))]
                for tri in tris:
                    self._wind(tri, out(tri))
        for k in range(seg):
            tri = (bottom, ring(rings - 1, k + 1), ring(rings - 1, k))
            self._wind(tri, out(tri))

    def _wind(self, ids, normal):
        a, b, c = (self.verts[i] for i in ids[:3])
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - b[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        self.faces.append(tuple(ids) if sum(n[i] * normal[i] for i in range(3)) >= 0 else tuple(ids[::-1]))

    def to_object(self, name, shift=0.0):
        """A Blender object (x, y north, z up), moved `shift` metres east for the bake."""
        verts = [(x + shift, -z, y) for x, y, z in self.verts]
        ob = paint.mesh_object(name, verts, self.faces, self.cols)
        uv = ob.data.uv_layers.new(name="tint")
        for li, loop in enumerate(ob.data.loops):
            uv.data[li].uv = (self.tints[loop.vertex_index], 0.0)
        return ob


def water_tower():
    """The New York roof tank: 4.6 m of hooped wooden staves on steel legs, a conical cap."""
    m = Mesh()
    legs_h, r, tank_h = 3.6, 2.7, 4.4
    for sx in (-1, 1):
        for sz in (-1, 1):
            m.beam((sx * 2.1, 0.0, sz * 2.1), (sx * 1.9, legs_h, sz * 1.9), 0.13, C["steel"])
    # cross braces between the legs on two sides
    for sz in (-1, 1):
        m.beam((-2.05, 0.4, sz * 2.05), (2.0, legs_h - 0.4, sz * 2.0), 0.06, C["steel"])
    for sx in (-1, 1):
        m.beam((sx * 2.05, 0.4, -2.05), (sx * 2.0, legs_h - 0.4, 2.0), 0.06, C["steel"])
    m.box(-2.45, legs_h - 0.35, -2.45, 2.45, legs_h, 2.45, C["steel"], bottom=True)
    y0 = legs_h
    m.cylinder(0, 0, y0, y0 + tank_h, r, r * 0.97, 16, C["stave"],
               col_fn=lambda k: C["stave"] if k % 2 else C["stave_dark"], top=False)
    for f in (0.18, 0.5, 0.82):
        y = y0 + tank_h * f
        m.cylinder(0, 0, y - 0.09, y + 0.09, r + 0.06, r + 0.06, 16, C["hoop"], top=False)
    cap_y = y0 + tank_h
    m.cone(0, 0, cap_y, cap_y + 1.9, r + 0.25, 16, C["tank_roof"], under=C["stave_dark"])
    m.cylinder(0, 0, cap_y + 1.75, cap_y + 2.25, 0.12, 0.05, 6, C["hoop"])
    return m


def roof_garden(rng):
    """A 10 m by 7 m roof garden: deck, planters along the edges, bushes, flowers, two trees."""
    m = Mesh()
    m.box(-5.0, 0.0, -3.5, 5.0, 0.18, 3.5, C["deck"])
    planters = [(-4.8, -3.3, 4.8, -2.4), (-4.8, 2.4, 0.8, 3.3), (-4.8, -2.4, -3.9, 2.4), (3.9, -1.0, 4.8, 3.3)]
    for x0, z0, x1, z1 in planters:
        m.box(x0, 0.18, z0, x1, 0.8, z1, C["planter"], top_col=C["soil"])
        length = max(x1 - x0, z1 - z0)
        for n in range(max(1, int(length / 1.6))):
            t = (n + 0.5) / max(1, int(length / 1.6))
            cx, cz = (x0 + (x1 - x0) * t, (z0 + z1) / 2) if x1 - x0 > z1 - z0 else ((x0 + x1) / 2, z0 + (z1 - z0) * t)
            if rng.random() < 0.45:
                m.blob(cx, 1.05, cz, 0.42, 0.32, 0.42, C["flower"], rng, tint=1.0, seg=6, rings=3, lump=0.2)
            else:
                m.blob(cx, 1.15, cz, 0.7, 0.55, 0.6, C["leaf"], rng, seg=6, rings=3, lump=0.18, under=C["leaf_dark"])
    for tx, tz, s in ((2.2, -1.2, 1.0), (-1.6, 0.8, 0.85)):
        m.box(tx - 0.55, 0.18, tz - 0.55, tx + 0.55, 0.85, tz + 0.55, C["planter"], top_col=C["soil"])
        m.cylinder(tx, tz, 0.85, 0.85 + 1.6 * s, 0.13, 0.09, 6, C["trunk"], top=False)
        m.blob(tx, 0.85 + 2.3 * s, tz, 1.25 * s, 1.0 * s, 1.2 * s, C["leaf_light"], rng, seg=7, rings=4, under=C["leaf"])
    # a little bench
    m.box(-0.4, 0.18, -1.9, 1.6, 0.62, -1.4, C["planter"])
    return m


def awning():
    """A striped awning 6 m wide: back edge on the wall at y = 0, sloping 1.5 m out and 0.7 m
 down, then a 0.35 m flap. Coloured stripes are tinted per instance; the others stay cream."""
    m = Mesh()
    stripes, width, out, drop, flap = 10, 6.0, 1.5, 0.7, 0.35
    for s in range(stripes):
        x0, x1 = -width / 2 + width * s / stripes, -width / 2 + width * (s + 1) / stripes
        tinted = s % 2 == 0
        col = C["white"] if tinted else C["cream"]
        t = 1.0 if tinted else 0.0
        top = [(x0, 0.0, 0.0), (x1, 0.0, 0.0), (x1, -drop, out), (x0, -drop, out)]
        m.poly(top, col, (0, out, drop), t)
        m.poly(top, C["under"] if not tinted else C["white"], (0, -out, -drop), t)
        front = [(x0, -drop, out), (x1, -drop, out), (x1, -drop - flap, out), (x0, -drop - flap, out)]
        m.poly(front, col, (0, 0, 1), t)
        m.poly(front, C["under"] if not tinted else C["white"], (0, 0, -1), t)
    for x in (-width / 2, width / 2):
        side = [(x, 0.0, 0.0), (x, -drop, out), (x, -drop - flap, out)]
        m.poly(side, C["cream"], (1 if x > 0 else -1, 0, 0))
        m.poly(side, C["under"], (-1 if x > 0 else 1, 0, 0))
    m.box(-width / 2, -0.08, 0.0, width / 2, 0.06, 0.12, C["iron"])
    return m


def fire_escape():
    """One floor of a fire escape (3.6 m, scaled by the page to each building's floor height):
 a 7 m landing 1.3 m deep at y = 0, a railing, and a stair down to the landing below."""
    m = Mesh()
    w, d, rail = 3.5, 1.3, 1.0
    m.box(-w, -0.08, 0.0, w, 0.0, d, C["iron"], bottom=True)
    # railing: top rail, mid rail and a few posts along the front and both ends
    for y, r in ((rail, 0.05), (rail * 0.5, 0.03)):
        m.beam((-w, y, d), (w, y, d), r, C["iron"])
        m.beam((-w, y, 0.05), (-w, y, d), r, C["iron"])
        m.beam((w, y, 0.05), (w, y, d), r, C["iron"])
    for k in range(6):
        x = -w + 2 * w * k / 5
        m.beam((x, 0.0, d), (x, rail, d), 0.025, C["iron"])
    # stair: stringer and treads falling from this landing to the one below
    x_top, x_bot = 1.2, -2.6
    m.beam((x_top, 0.0, 0.75), (x_bot, -3.6, 0.75), 0.05, C["iron"])
    m.beam((x_top, 0.0, 0.25), (x_bot, -3.6, 0.25), 0.05, C["iron"])
    m.beam((x_top, 0.9, 0.75), (x_bot, -2.7, 0.75), 0.03, C["iron"])
    for k in range(1, 7):
        t = k / 7
        x, y = x_top + (x_bot - x_top) * t, -3.6 * t
        m.box(x - 0.14, y - 0.04, 0.25, x + 0.14, y + 0.02, 0.75, C["iron"], bottom=True)
    return m


def street_tree(rng):
    """A small round street tree, about 6.5 m tall, in a square tree pit: a soft cloud of four
 leaf clumps, light on top and cool underneath."""
    m = Mesh()
    m.box(-0.75, 0.0, -0.75, 0.75, 0.06, 0.75, C["pit"])
    m.cylinder(0, 0, 0.06, 3.0, 0.19, 0.12, 7, C["trunk"], top=False)
    m.beam((0, 2.5, 0), (0.9, 3.7, 0.3), 0.07, C["trunk"])
    m.beam((0, 2.7, 0), (-0.8, 3.8, -0.3), 0.07, C["trunk"])
    for cx, cy, cz, r in ((0.0, 4.5, 0.0, 1.9), (1.05, 5.0, 0.55, 1.35), (-1.0, 4.95, -0.45, 1.3), (0.15, 5.75, -0.1, 1.25)):
        m.blob(cx, cy, cz, r, r * 0.85, r, C["leaf_light"], rng, tint=1.0, seg=7, rings=4, lump=0.06, under=C["leaf_dark"])
    return m


def signboard():
    """A framed shop signboard 6 m wide and 1.1 m tall, standing 0.2 m off the wall, with two
 small brass lamps on arms above it. The board is tinted per shop; the frame stays gold."""
    m = Mesh()
    w, h, d, f = 3.0, 0.55, 0.2, 0.12
    m.box(-w, -h, 0.0, w, h, d, C["frame"], bottom=True)
    m.box(-w + f, -h + f, d, w - f, h - f, d + 0.04, C["white"], tint=1.0)
    m.box(-w + f, -h + f, d + 0.04, w - f, -h + f + 0.04, d + 0.07, C["frame_dark"])
    for x in (-w * 0.6, w * 0.6):
        m.beam((x, h, 0.05), (x, h + 0.35, 0.55), 0.035, C["brass"])
        m.box(x - 0.14, h + 0.12, 0.45, x + 0.14, h + 0.32, 0.72, C["lamp"], bottom=True)
    return m


def bake_helpers(shifts):
    """A temporary ground so props get bounce light and contact shade; not exported."""
    m = Mesh()
    m.poly([(-30, -0.02, -30), (shifts + 30, -0.02, -30), (shifts + 30, -0.02, 30), (-30, -0.02, 30)],
           P["paving"], (0, 1, 0))
    return m.to_object("bake_ground")


def wall_behind(shift, y0, y1, half):
    m = Mesh()
    m.poly([(-half, y0, -0.01), (half, y0, -0.01), (half, y1, -0.01), (-half, y1, -0.01)], hx("#e0c094"), (0, 0, 1))
    return m.to_object("bake_wall", shift)


def export_glb(path, objects):
    """paint.export_glb, keeping the UV map (the tint mask) and each object's custom properties."""
    import bpy
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for ob in objects:
        ob.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_apply=True,
                              export_materials="NONE", export_normals=False, export_texcoords=True,
                              export_extras=True, export_vertex_color="ACTIVE")


def build():
    import bpy
    paint.reset_scene()
    rng = random.Random(505)
    models = [("water_tower", water_tower(), False), ("roof_garden", roof_garden(rng), False),
              ("awning", awning(), True), ("fire_escape", fire_escape(), True),
              ("street_tree", street_tree(rng), False), ("signboard", signboard(), True)]
    spacing = 25.0
    objects, helpers = [], []
    for n, (name, m, on_wall) in enumerate(models):
        shift = n * spacing
        # props bake standing where they will stand: wall props up on a wall, the rest on a floor
        lift = {"awning": 4.0, "fire_escape": 8.0, "signboard": 4.6}.get(name, 0.0)
        if lift:
            m.verts = [(x, y + lift, z) for x, y, z in m.verts]
            helpers.append(wall_behind(shift, 0.0, lift + 4.0, 6.0))
        ob = m.to_object(name, shift)
        ob["prop"] = name
        objects.append((ob, m, shift, lift))
    helpers.append(bake_helpers(spacing * len(models)))
    device = paint.bake_light([o for o, *_ in objects] + helpers, samples=64)
    for h in helpers:
        bpy.data.objects.remove(h)
    # move every prop back to its own origin; the baked colours stay with the vertices
    for ob, m, shift, lift in objects:
        for v in ob.data.vertices:
            v.co.x -= shift
            v.co.z -= lift
    export_glb(OUT / "props.glb", [o for o, *_ in objects])
    tris = {o.name: sum(len(p.vertices) - 2 for p in o.data.polygons) for o, *_ in objects}
    print(f"BUILT props/props.glb triangles={tris} bake_device={device}")



build()

# Further model groups live beside this file as group_<name>.py, each with build(ctx) that
# makes, bakes and writes its own models into ctx.out (ticket 19's street furniture is one).
# They run after the dressing props, each in a fresh scene.
import importlib  # noqa: E402
import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
_ctx = SimpleNamespace(out=OUT, root=Path(A.get("root", ".")), world=json.loads(Path(A["world"]).read_text()))
for _script in sorted(Path(__file__).resolve().parent.glob("group_*.py")):
    paint.reset_scene()
    for _line in importlib.import_module(_script.stem).build(_ctx) or []:
        print(f"BUILT props/{_line}")
