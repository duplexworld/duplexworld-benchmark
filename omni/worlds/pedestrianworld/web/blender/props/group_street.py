"""Props category, street group (ticket 19): the street furniture and signs, made here in the
palette with light baked, all in props/street.glb. The page draws each kind as one instanced
mesh, so every model stays light.

- lamp_post: a cast-iron Bishop's crook lamp, 7.5 m, its lantern hanging over the road (+z);
- lamp_banner: two arms and a banner that hang off a lamp post (the page paints the banner);
- signal_pole: the plain corner pole that carries the signal heads;
- signal_head: a vehicle head, three lenses (red, amber, green) under visors, front +z;
- walk_head: a pedestrian head, the raised hand and the walking figure side by side;
- hydrant, mailbox, news_box, trash_can, bench: the kerbside clutter;
- bus_shelter: a glass shelter 4.8 m long, open to the road (+z), an ad panel at its east end
 and a bus stop sign beside it;
- subway_entrance: a stair going down between low walls and an iron railing, with two green
 globe lamps at its open (west, -x) end and a name plate on each long side;
- blade_sign: a vertical sign 2.4 m tall on brackets, standing out from a wall (+z);
- billboard: a rooftop board 12 m by 4 m on a steel frame, with a catwalk and three lamps;
- wall_ad: a 1 m square painted panel, scaled by the page to the wall.

Axes are the page's: x east, y up, z south, metres; every model stands on y = 0.

One UV map carries four numbers per vertex, packed so one map survives the glTF export:
u = face_u + 2 * tint and v = face_v + 2 * code. tint (0 or 1) marks parts the page colours per
instance; code says what a face is: 0 plain, 1 to 3 the red, amber and green lenses, 4 the hand,
5 the walking figure, 9 a sign face the page paints from its sign atlas at (face_u, face_v).
"""

import math
import random
from pathlib import Path

import paint

P = paint.PALETTE
hx = paint.srgb
C = {
    "lamp_iron": hx("#3b4d47"), "lamp_iron_light": hx("#4a5f57"), "lantern": hx("#ffe6b0"), "lantern_cap": hx("#34403c"),
    "iron": hx("#3f3a4a"), "iron_light": hx("#565062"), "housing": hx("#3a3644"), "lens": hx("#2a2630"),
    "white": hx("#fbf6ec"), "cream": hx("#efe3c6"), "hydrant_cap": hx("#e6dcc4"), "brass": hx("#d8b36a"),
    "mail_blue": hx("#456d9e"), "mail_blue_dark": hx("#355680"), "plate": hx("#e9e0cc"),
    "glass": hx("#d6e7e6"), "glass_edge": hx("#a9c3c6"), "steel": hx("#59606a"), "roof": hx("#e7dccb"),
    "wire": hx("#56705f"), "wire_light": hx("#6b8673"), "liner": hx("#2f3335"),
    "wood": hx("#b9814f"), "wood_dark": hx("#9a6a42"),
    "stone": hx("#d9c7a5"), "stone_dark": hx("#b8a382"), "rail": hx("#3c5a47"), "globe": hx("#9be38f"),
    "stair": hx("#a99883"), "stair_dark": hx("#5a4e48"), "pit": hx("#3a3236"),
    "sign_blue": hx("#4f74a6"), "frame": hx("#e9d39a"), "frame_dark": hx("#a88a55"),
    "board_back": hx("#6e6470"), "lamp": hx("#fff0c8"),
}


class Mesh:
    """Polygons in page axes with an albedo colour, a tint mask, a face code and a face UV."""

    def __init__(self):
        self.verts, self.faces, self.cols, self.uvs = [], [], [], []

    def _push(self, p, col, tint, code, fuv):
        self.verts.append(p)
        self.cols.append(col)
        self.uvs.append((fuv[0] + 2 * tint, fuv[1] + 2 * code))

    def poly(self, pts, col, normal, tint=0, code=0, fuv=None):
        """A flat polygon facing `normal`; `fuv` gives each point's face UV (sign faces)."""
        fuv = fuv or [(0.0, 0.0)] * len(pts)
        a, b, c = pts[0], pts[1], pts[2]
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - b[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if sum(n[i] * normal[i] for i in range(3)) < 0:
            pts, fuv = pts[::-1], fuv[::-1]
        base = len(self.verts)
        for p, f in zip(pts, fuv):
            self._push(p, col, tint, code, f)
        self.faces.append(tuple(range(base, base + len(pts))))

    def box(self, x0, y0, z0, x1, y1, z1, col, tint=0, bottom=False, top_col=None, code=0, skip=()):
        top = top_col or col
        faces = {
            "top": ([(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)], top, (0, 1, 0)),
            "bottom": ([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], col, (0, -1, 0)),
            "front": ([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], col, (0, 0, 1)),
            "back": ([(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)], col, (0, 0, -1)),
            "west": ([(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0)], col, (-1, 0, 0)),
            "east": ([(x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0)], col, (1, 0, 0)),
        }
        for name, (pts, c, n) in faces.items():
            if name in skip or (name == "bottom" and not bottom):
                continue
            self.poly(pts, c, n, tint, code)

    def beam(self, a, b, r, col, tint=0):
        """A thin square bar from point a to point b."""
        d = [b[i] - a[i] for i in range(3)]
        length = math.sqrt(sum(x * x for x in d)) or 1.0
        d = [x / length for x in d]
        up = (0, 1, 0) if abs(d[1]) < 0.9 else (1, 0, 0)
        s = (d[1] * up[2] - d[2] * up[1], d[2] * up[0] - d[0] * up[2], d[0] * up[1] - d[1] * up[0])
        sl = math.sqrt(sum(x * x for x in s))
        s = [x / sl * r for x in s]
        t = (d[1] * s[2] - d[2] * s[1], d[2] * s[0] - d[0] * s[2], d[0] * s[1] - d[1] * s[0])
        ring = [tuple(s[i] * p + t[i] * q for i in range(3)) for p, q in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
        for k in range(4):
            o0, o1 = ring[k], ring[(k + 1) % 4]
            pts = [tuple(a[i] + o0[i] for i in range(3)), tuple(a[i] + o1[i] for i in range(3)),
                   tuple(b[i] + o1[i] for i in range(3)), tuple(b[i] + o0[i] for i in range(3))]
            self.poly(pts, col, [(o0[i] + o1[i]) / 2 for i in range(3)], tint)

    def cylinder(self, cx, cz, y0, y1, r0, r1, n, col, tint=0, top=True, col_fn=None, top_col=None, inward=False):
        """Side panels of a cylinder or frustum (each its own quad), and optionally its top."""
        for k in range(n):
            a0, a1 = 2 * math.pi * k / n, 2 * math.pi * (k + 1) / n
            c = col_fn(k) if col_fn else col
            pts = [(cx + r0 * math.cos(a0), y0, cz + r0 * math.sin(a0)), (cx + r0 * math.cos(a1), y0, cz + r0 * math.sin(a1)),
                   (cx + r1 * math.cos(a1), y1, cz + r1 * math.sin(a1)), (cx + r1 * math.cos(a0), y1, cz + r1 * math.sin(a0))]
            am = (a0 + a1) / 2
            sgn = -1 if inward else 1
            self.poly(pts, c, (sgn * math.cos(am), 0, sgn * math.sin(am)), tint)
        if top:
            ring = [(cx + r1 * math.cos(2 * math.pi * k / n), y1, cz + r1 * math.sin(2 * math.pi * k / n)) for k in range(n)]
            self.poly(ring, top_col or col, (0, 1, 0), tint)

    def cone(self, cx, cz, y0, y1, r, n, col, tint=0, under=None):
        apex = (cx, y1, cz)
        for k in range(n):
            a0, a1 = 2 * math.pi * k / n, 2 * math.pi * (k + 1) / n
            am = (a0 + a1) / 2
            self.poly([(cx + r * math.cos(a0), y0, cz + r * math.sin(a0)), (cx + r * math.cos(a1), y0, cz + r * math.sin(a1)), apex],
                      col, (math.cos(am), 0.5, math.sin(am)), tint)
        if under:
            ring = [(cx + r * math.cos(2 * math.pi * k / n), y0, cz + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
            self.poly(ring, under, (0, -1, 0), tint)

    def disc(self, cx, cy, z, r, n, col, code=0, normal=(0, 0, 1)):
        """A flat round face in the plane z = const, facing +z (a lens)."""
        pts = [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n), z) for k in range(n)]
        self.poly(pts, col, normal, code=code)

    def ball(self, cx, cy, cz, r, col, seg=8, rings=5, tint=0):
        """A small smooth sphere, faceted (globe lamps)."""
        def p(j, k):
            phi, th = math.pi * j / rings, 2 * math.pi * k / seg
            return (cx + r * math.sin(phi) * math.cos(th), cy + r * math.cos(phi), cz + r * math.sin(phi) * math.sin(th))
        for j in range(rings):
            for k in range(seg):
                a, b, c, d = p(j, k), p(j, k + 1), p(j + 1, k + 1), p(j + 1, k)
                mid = [(a[i] + c[i]) / 2 - (cx, cy, cz)[i] for i in range(3)]
                pts = [a, b, c, d]
                if j == 0:  # the top cap: a and b are both the pole
                    pts = [a, c, d]
                elif j == rings - 1:  # the bottom cap: c and d are both the pole
                    pts = [a, b, c]
                self.poly(pts, col, mid, tint)

    def sign(self, corners, normal, col=None):
        """A sign face: corners bottom-left, bottom-right, top-right, top-left as seen from the front."""
        self.poly(corners, col or C["white"], normal, code=9, fuv=[(0, 0), (1, 0), (1, 1), (0, 1)])

    def to_object(self, name, shift=0.0, lift=0.0):
        """A Blender object (x, y north, z up), moved `shift` m east and `lift` m up for the bake."""
        verts = [(x + shift, -z, y + lift) for x, y, z in self.verts]
        ob = paint.mesh_object(name, verts, self.faces, self.cols)
        uv = ob.data.uv_layers.new(name="street")
        for li, loop in enumerate(ob.data.loops):
            uv.data[li].uv = self.uvs[loop.vertex_index]
        return ob


# ---------------------------------------------------------------- the models

def lamp_post():
    m = Mesh()
    m.cylinder(0, 0, 0.0, 0.9, 0.27, 0.19, 8, C["lamp_iron"], col_fn=lambda k: C["lamp_iron"] if k % 2 else C["lamp_iron_light"])
    m.cylinder(0, 0, 0.9, 1.05, 0.22, 0.2, 8, C["lamp_iron_light"])
    m.cylinder(0, 0, 1.05, 6.5, 0.095, 0.07, 8, C["lamp_iron"], top=False,
               col_fn=lambda k: C["lamp_iron"] if k % 2 else C["lamp_iron_light"])
    m.cylinder(0, 0, 6.45, 6.6, 0.11, 0.11, 8, C["lamp_iron_light"])
    # the crook: up, over toward the road and down to the lantern
    crook = [(0, 6.6, 0), (0, 7.15, 0.08), (0, 7.45, 0.42), (0, 7.42, 0.85), (0, 7.22, 1.2), (0, 7.0, 1.32)]
    for a, b in zip(crook, crook[1:]):
        m.beam(a, b, 0.05, C["lamp_iron"])
    m.beam((0, 6.2, 0.0), (0, 6.95, 0.62), 0.03, C["lamp_iron"])  # the scroll brace
    lx, ly, lz = 0.0, 6.98, 1.32
    m.cone(lx, lz, ly - 0.08, ly + 0.08, 0.27, 8, C["lantern_cap"], under=C["lantern_cap"])
    m.cylinder(lx, lz, ly - 0.5, ly - 0.08, 0.13, 0.22, 8, C["lantern"], top=False)
    m.cone(lx, lz, ly - 0.5, ly - 0.66, 0.13, 8, C["lantern_cap"])
    return m


def lamp_banner():
    """Two arms off the lamp post and one banner between them, its plane facing along the kerb."""
    m = Mesh()
    for y in (4.15, 5.95):
        m.beam((0, y, 0.06), (0, y, 0.78), 0.022, C["lamp_iron"])
        m.box(-0.03, y - 0.03, 0.74, 0.03, y + 0.03, 0.8, C["brass"])
    z0, z1, y0, y1 = 0.14, 0.74, 4.2, 5.9
    m.sign([(0.012, y0, z1), (0.012, y0, z0), (0.012, y1, z0), (0.012, y1, z1)], (1, 0, 0))
    m.sign([(-0.012, y0, z0), (-0.012, y0, z1), (-0.012, y1, z1), (-0.012, y1, z0)], (-1, 0, 0))
    return m


def signal_pole():
    m = Mesh()
    m.cylinder(0, 0, 0.0, 0.35, 0.17, 0.15, 8, C["iron_light"])
    m.cylinder(0, 0, 0.35, 5.9, 0.1, 0.085, 8, C["iron"], top=False)
    m.cylinder(0, 0, 5.9, 6.0, 0.11, 0.06, 8, C["iron_light"])
    m.box(-0.07, 1.0, 0.08, 0.07, 1.22, 0.18, C["cream"])  # the push button
    return m


def signal_head():
    """Housing 0.36 m wide and 1.05 m tall, front at z = 0.14, a bracket back to the pole."""
    m = Mesh()
    m.box(-0.18, 0.0, -0.14, 0.18, 1.05, 0.14, C["housing"], bottom=True)
    m.box(-0.26, -0.04, -0.17, 0.26, 1.09, -0.14, C["iron_light"], bottom=True)  # backplate
    for code, y in ((1, 0.875), (2, 0.525), (3, 0.175)):
        m.disc(0, y, 0.142, 0.12, 10, C["lens"], code=code)
        # visor: a hood over the top half of the lens
        for k in range(4):
            a0, a1 = math.pi * k / 4, math.pi * (k + 1) / 4
            r = 0.14
            pts = [(r * math.cos(a0), y + r * math.sin(a0), 0.14), (r * math.cos(a1), y + r * math.sin(a1), 0.14),
                   (r * math.cos(a1), y + r * math.sin(a1), 0.33), (r * math.cos(a0), y + r * math.sin(a0), 0.33)]
            am = (a0 + a1) / 2
            m.poly(pts, C["housing"], (math.cos(am), math.sin(am), 0))
            m.poly(pts, C["lens"], (-math.cos(am), -math.sin(am), 0))
    m.beam((0, 0.52, -0.17), (0, 0.52, -0.36), 0.035, C["iron"])
    return m


HAND = ["..#.#..", ".##.##.", ".######", "#######", "######.", ".#####.", "..####.", "..###.."]
WALKER = ["...##..", "...##..", "..####.", ".#.###.", "#..##.#", "...##..", "..#..#.", ".#....#"]


def walk_head():
    """Housing 0.46 m wide and 0.42 m tall, front at z = 0.12: the hand on the left and the
 walking figure on the right, each a pixel picture on a black face."""
    m = Mesh()
    m.box(-0.23, 0.0, -0.12, 0.23, 0.42, 0.12, C["housing"], bottom=True)
    m.box(-0.215, 0.02, 0.12, 0.215, 0.4, 0.125, C["lens"])
    px, py = 0.029, 0.042
    for code, art, x0 in ((4, HAND, -0.21), (5, WALKER, 0.006)):
        for row, line in enumerate(art):
            y1 = 0.38 - row * py
            y0 = y1 - py
            col = 0
            while col < len(line):
                if line[col] != "#":
                    col += 1
                    continue
                end = col
                while end < len(line) and line[end] == "#":
                    end += 1
                xa, xb = x0 + col * px, x0 + end * px
                m.poly([(xa, y0, 0.128), (xb, y0, 0.128), (xb, y1, 0.128), (xa, y1, 0.128)], C["lens"], (0, 0, 1), code=code)
                col = end
    # a visor over the face
    m.box(-0.23, 0.42, 0.12, 0.23, 0.44, 0.27, C["housing"], bottom=True)
    for x in (-0.23, 0.21):
        m.box(x, 0.2, 0.12, x + 0.02, 0.42, 0.27, C["housing"])
    m.beam((0, 0.21, -0.14), (0, 0.21, -0.34), 0.03, C["iron"])
    return m


def hydrant():
    m = Mesh()
    m.cylinder(0, 0, 0.0, 0.07, 0.18, 0.17, 10, C["iron_light"])
    m.cylinder(0, 0, 0.07, 0.56, 0.125, 0.12, 10, C["white"], tint=1, top=False)
    m.cylinder(0, 0, 0.56, 0.62, 0.15, 0.15, 10, C["white"], tint=1)
    m.cone(0, 0, 0.62, 0.78, 0.13, 10, C["hydrant_cap"])
    m.cylinder(0, 0, 0.76, 0.84, 0.03, 0.025, 6, C["hydrant_cap"])
    for sx in (-1, 1):
        m.beam((sx * 0.1, 0.42, 0), (sx * 0.21, 0.42, 0), 0.045, C["white"], tint=1)
        m.box(sx * 0.21 - 0.02, 0.37, -0.05, sx * 0.21 + 0.02, 0.47, 0.05, C["hydrant_cap"])
    m.beam((0, 0.36, 0.1), (0, 0.36, 0.22), 0.065, C["white"], tint=1)
    m.box(-0.07, 0.29, 0.22, 0.07, 0.43, 0.25, C["hydrant_cap"])
    return m


def mailbox():
    """A blue street mailbox, its slot on the front (+z), a domed top, on four short legs."""
    m = Mesh()
    for sx in (-1, 1):
        for sz in (-1, 1):
            m.beam((sx * 0.21, 0.0, sz * 0.19), (sx * 0.21, 0.24, sz * 0.19), 0.025, C["iron"])
    m.box(-0.27, 0.22, -0.25, 0.27, 0.95, 0.25, C["mail_blue"], bottom=True, skip=("top",))
    n = 6
    arc = [(0.27 * math.cos(math.pi * k / n), 0.95 + 0.2 * math.sin(math.pi * k / n)) for k in range(n + 1)]
    for (xa, ya), (xb, yb) in zip(arc, arc[1:]):
        nx, ny = (xa + xb) / 2, (ya + yb) / 2 - 0.95
        m.poly([(xa, ya, -0.25), (xb, yb, -0.25), (xb, yb, 0.25), (xa, ya, 0.25)], C["mail_blue"], (nx, ny, 0))
    for z, nz in ((0.25, 1), (-0.25, -1)):
        m.poly([(x, y, z) for x, y in arc], C["mail_blue_dark"], (0, 0, nz))
    m.box(-0.18, 0.88, 0.25, 0.18, 1.02, 0.29, C["mail_blue_dark"])  # the pull-down slot
    m.box(-0.12, 0.5, 0.25, 0.12, 0.66, 0.262, C["plate"])           # a blank plate
    return m


def news_box():
    m = Mesh()
    m.box(-0.2, 0.0, -0.17, 0.2, 0.32, 0.17, C["iron"])
    m.box(-0.25, 0.32, -0.22, 0.25, 1.02, 0.22, C["white"], tint=1, bottom=True)
    m.box(-0.26, 1.02, -0.23, 0.26, 1.08, 0.24, C["white"], tint=1)
    m.box(-0.18, 0.6, 0.22, 0.18, 0.95, 0.232, C["glass"])
    m.box(-0.06, 0.42, 0.22, 0.06, 0.52, 0.245, C["iron_light"])
    return m


def trash_can():
    """A wire litter basket: a widening drum of wire, a rim and a dark liner inside."""
    m = Mesh()
    m.cylinder(0, 0, 0.0, 0.06, 0.22, 0.22, 10, C["iron"])
    m.cylinder(0, 0, 0.06, 0.88, 0.25, 0.31, 12, C["wire"], top=False,
               col_fn=lambda k: C["wire"] if k % 2 else C["wire_light"])
    m.cylinder(0, 0, 0.12, 0.86, 0.23, 0.29, 12, C["liner"], top=False, inward=True)
    m.cylinder(0, 0, 0.12, 0.13, 0.23, 0.23, 12, C["liner"])
    m.cylinder(0, 0, 0.86, 0.9, 0.315, 0.315, 12, C["wire_light"], top=False)
    for y in (0.35, 0.62):
        r = 0.25 + 0.06 * (y - 0.06) / 0.82 + 0.008
        m.cylinder(0, 0, y, y + 0.04, r, r, 12, C["wire_light"], top=False)
    return m


def bench():
    """A 1.8 m wooden bench, its sitter facing +z, on two iron side frames."""
    m = Mesh()
    for z0 in (-0.2, -0.05, 0.1):
        m.box(-0.9, 0.42, z0, 0.9, 0.47, z0 + 0.12, C["wood"], bottom=True)
    for y0 in (0.58, 0.76):
        m.box(-0.9, y0, -0.28, 0.9, y0 + 0.12, -0.24, C["wood_dark"], bottom=True)
    for x in (-0.75, 0.75):
        m.beam((x, 0.0, 0.18), (x, 0.42, 0.14), 0.03, C["iron"])
        m.beam((x, 0.0, -0.22), (x, 0.42, -0.2), 0.03, C["iron"])
        m.beam((x, 0.42, -0.24), (x, 0.92, -0.3), 0.03, C["iron"])
        m.beam((x, 0.42, 0.2), (x, 0.42, -0.24), 0.025, C["iron"])
    return m


def bus_shelter():
    """A glass shelter, x from -2.4 to 2.4, open to the road at +z; an ad panel at the east end."""
    m = Mesh()
    for x in (-2.4, 2.4):
        for z in (-0.78, 0.55):
            m.box(x - 0.05, 0.0, z - 0.05, x + 0.05, 2.5, z + 0.05, C["steel"])
    m.box(-2.6, 2.5, -0.95, 2.6, 2.64, 1.0, C["roof"], bottom=True)
    m.box(-2.6, 2.46, 0.96, 2.6, 2.64, 1.02, C["steel"])
    # back glass, both faces, with a frame line
    for nz in (1, -1):
        z = -0.78 + nz * 0.01
        m.poly([(-2.35, 0.25, z), (2.35, 0.25, z), (2.35, 2.35, z), (-2.35, 2.35, z)], C["glass"], (0, 0, nz))
    m.box(-2.35, 1.22, -0.8, 2.35, 1.28, -0.76, C["glass_edge"])
    # west end: glass
    for nx in (1, -1):
        x = -2.4 + nx * 0.01
        m.poly([(x, 0.25, -0.75), (x, 0.25, 0.3), (x, 2.35, 0.3), (x, 2.35, -0.75)], C["glass"], (nx, 0, 0))
    # east end: the ad panel, a box with a sign face on each side
    m.box(2.33, 0.18, -0.78, 2.47, 2.32, 0.42, C["steel"])
    z0, z1, y0, y1 = -0.7, 0.34, 0.28, 2.22
    m.sign([(2.475, y0, z1), (2.475, y0, z0), (2.475, y1, z0), (2.475, y1, z1)], (1, 0, 0))
    m.sign([(2.325, y0, z0), (2.325, y0, z1), (2.325, y1, z1), (2.325, y1, z0)], (-1, 0, 0))
    # a bench inside
    m.box(-1.3, 0.44, -0.72, 1.3, 0.5, -0.38, C["wood"], bottom=True)
    for x in (-1.1, 1.1):
        m.box(x - 0.03, 0.0, -0.6, x + 0.03, 0.44, -0.5, C["steel"])
    # the bus stop sign, on its own pole just west of the shelter
    m.box(-3.27, 0.0, 0.52, -3.19, 2.7, 0.6, C["steel"])
    m.box(-3.5, 2.05, 0.6, -2.96, 2.65, 0.64, C["sign_blue"], bottom=True)
    m.box(-3.42, 2.38, 0.64, -3.04, 2.56, 0.65, C["white"])
    return m


def subway_entrance():
    """A stair going down toward +x, 4.4 m long and 1.4 m wide, open at the west (-x) end."""
    m = Mesh()
    x0, x1, hw = -2.2, 2.2, 0.7
    # the stair, painted on the opening: steps darken as they go down
    steps = 12
    for k in range(steps):
        xa, xb = x0 + (x1 - x0) * k / steps, x0 + (x1 - x0) * (k + 1) / steps
        t = k / (steps - 1)
        col = tuple(a * (1 - t) + b * t for a, b in zip(C["stair"], C["pit"]))
        m.poly([(xa, 0.012, -hw), (xb, 0.012, -hw), (xb, 0.012, hw), (xa, 0.012, hw)], col, (0, 1, 0))
        m.poly([(xa + 0.02, 0.013, -hw), (xa + 0.06, 0.013, -hw), (xa + 0.06, 0.013, hw), (xa + 0.02, 0.013, hw)],
               C["stair_dark"], (0, 1, 0))
    # low stone walls on three sides
    w = 0.16
    m.box(x0, 0.0, -hw - w, x1 + w, 0.32, -hw, C["stone"], top_col=C["stone_dark"])
    m.box(x0, 0.0, hw, x1 + w, 0.32, hw + w, C["stone"], top_col=C["stone_dark"])
    m.box(x1, 0.0, -hw, x1 + w, 0.32, hw, C["stone"], top_col=C["stone_dark"])
    # iron railing on the walls
    for z in (-hw - w / 2, hw + w / 2):
        m.beam((x0, 1.05, z), (x1 + w / 2, 1.05, z), 0.03, C["rail"])
        m.beam((x0, 0.62, z), (x1 + w / 2, 0.62, z), 0.018, C["rail"])
        for k in range(9):
            x = x0 + 0.05 + (x1 - x0) * k / 8
            m.beam((x, 0.32, z), (x, 1.05, z), 0.02, C["rail"])
    m.beam((x1 + w / 2, 1.05, -hw - w / 2), (x1 + w / 2, 1.05, hw + w / 2), 0.03, C["rail"])
    # the name plates, on both long sides, facing out
    for z, nz in ((hw + w + 0.005, 1), (-hw - w - 0.005, -1)):
        xa, xb, ya, yb = -0.75, 0.75, 0.66, 1.0
        pts = [(xa, ya, z), (xb, ya, z), (xb, yb, z), (xa, yb, z)] if nz > 0 else [(xb, ya, z), (xa, ya, z), (xa, yb, z), (xb, yb, z)]
        m.sign(pts, (0, 0, nz))
    # two green globe lamps at the open end
    for z in (-hw - w / 2, hw + w / 2):
        m.cylinder(x0, z, 0.0, 0.4, 0.09, 0.07, 6, C["rail"])
        m.cylinder(x0, z, 0.4, 2.25, 0.045, 0.04, 6, C["rail"], top=False)
        m.cylinder(x0, z, 2.2, 2.3, 0.08, 0.09, 6, C["rail"])
        m.ball(x0, 2.48, z, 0.19, C["globe"], seg=8, rings=5)
    return m


def blade_sign():
    """A vertical sign standing out from a wall (+z): board 0.7 m deep and 2.4 m tall."""
    m = Mesh()
    z0, z1, h, t = 0.2, 0.9, 2.4, 0.06
    m.beam((0, h + 0.05, 0.0), (0, h + 0.05, 1.0), 0.03, C["iron"])
    m.beam((0, 0.2, 0.0), (0, h, 0.95), 0.022, C["iron"])
    m.box(-t - 0.01, -0.04, z0 - 0.04, t + 0.01, h + 0.04, z1 + 0.04, C["frame"], bottom=True, skip=("east", "west"))
    m.sign([(t, 0, z1), (t, 0, z0), (t, h, z0), (t, h, z1)], (1, 0, 0))
    m.sign([(-t, 0, z0), (-t, 0, z1), (-t, h, z1), (-t, h, z0)], (-1, 0, 0))
    for zz in (z0 - 0.04, z1):
        for sx in (1, -1):
            x = sx * (t + 0.005)
            m.poly([(x, -0.04, zz), (x, -0.04, zz + 0.04), (x, h + 0.04, zz + 0.04), (x, h + 0.04, zz)], C["frame_dark"], (sx, 0, 0))
    return m


def billboard():
    """A rooftop board 12 m by 4 m, facing +z, on a steel frame behind it, with a catwalk."""
    m = Mesh()
    w, y0, y1 = 6.0, 2.2, 6.2
    m.box(-w - 0.15, y0 - 0.15, -0.3, w + 0.15, y1 + 0.15, -0.02, C["board_back"], bottom=True)
    m.box(-w - 0.15, y1, -0.02, w + 0.15, y1 + 0.15, 0.06, C["cream"])
    m.box(-w - 0.15, y0 - 0.15, -0.02, w + 0.15, y0, 0.06, C["cream"])
    m.box(-w - 0.15, y0, -0.02, -w, y1, 0.06, C["cream"])
    m.box(w, y0, -0.02, w + 0.15, y1, 0.06, C["cream"])
    m.sign([(-w, y0, -0.01), (w, y0, -0.01), (w, y1, -0.01), (-w, y1, -0.01)], (0, 0, 1))
    for x in (-4.5, -1.5, 1.5, 4.5):
        m.beam((x, 0.0, -1.8), (x, y1, -0.35), 0.09, C["steel"])
        m.beam((x, 0.0, -0.35), (x, y0, -0.35), 0.07, C["steel"])
        m.beam((x, 0.2, -1.75), (x, y0 - 0.2, -0.36), 0.04, C["steel"])
    m.beam((-4.5, y0 - 0.6, -0.9), (4.5, y0 - 0.6, -0.9), 0.05, C["steel"])
    # catwalk and its rail along the front
    m.box(-w, y0 - 0.3, 0.0, w, y0 - 0.22, 0.85, C["steel"], bottom=True)
    m.beam((-w, y0 + 0.65, 0.85), (w, y0 + 0.65, 0.85), 0.025, C["steel"])
    for k in range(7):
        x = -w + 2 * w * k / 6
        m.beam((x, y0 - 0.22, 0.85), (x, y0 + 0.65, 0.85), 0.02, C["steel"])
    for x in (-4.0, 0.0, 4.0):
        m.beam((x, y0 - 0.22, 0.8), (x, y0 + 0.7, 1.25), 0.025, C["steel"])
        m.box(x - 0.18, y0 + 0.62, 1.12, x + 0.18, y0 + 0.78, 1.42, C["lamp"], bottom=True)
    return m


def wall_ad():
    m = Mesh()
    m.sign([(-0.5, 0.0, 0.0), (0.5, 0.0, 0.0), (0.5, 1.0, 0.0), (-0.5, 1.0, 0.0)], (0, 0, 1))
    return m


MODELS = [
    ("lamp_post", lamp_post, "ground"), ("lamp_banner", lamp_banner, "ground"), ("signal_pole", signal_pole, "ground"),
    ("signal_head", signal_head, "high"), ("walk_head", walk_head, "high"), ("hydrant", hydrant, "ground"),
    ("mailbox", mailbox, "ground"), ("news_box", news_box, "ground"), ("trash_can", trash_can, "ground"),
    ("bench", bench, "ground"), ("bus_shelter", bus_shelter, "ground"), ("subway_entrance", subway_entrance, "ground"),
    ("blade_sign", blade_sign, "wall"), ("billboard", billboard, "ground"), ("wall_ad", wall_ad, "wall"),
]


def export_glb(path, objects):
    """Export with the packed UV map, the baked colours and each object's custom properties."""
    import bpy
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for ob in objects:
        ob.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_apply=True,
                              export_materials="NONE", export_normals=False, export_texcoords=True,
                              export_extras=True, export_vertex_color="ACTIVE")


def build(ctx):
    import bpy
    random.seed(1919)
    spacing = 22.0
    objects, helpers = [], []
    for n, (name, make, where) in enumerate(MODELS):
        m = make()
        shift = n * spacing
        lift = {"high": 4.0, "wall": 3.0}.get(where, 0.0)
        ob = m.to_object(name, shift, lift)
        ob["street"] = name
        objects.append((ob, shift, lift))
        if where == "wall":
            wall = Mesh()
            wall.poly([(-4, 0, -0.02), (4, 0, -0.02), (4, 9, -0.02), (-4, 9, -0.02)], hx("#e0c094"), (0, 0, 1))
            helpers.append(wall.to_object(f"bake_wall_{name}", shift))
    ground = Mesh()
    ground.poly([(-30, -0.02, -30), (spacing * len(MODELS) + 30, -0.02, -30),
                 (spacing * len(MODELS) + 30, -0.02, 30), (-30, -0.02, 30)], P["pavement"], (0, 1, 0))
    helpers.append(ground.to_object("bake_ground"))
    device = paint.bake_light([o for o, *_ in objects] + helpers, samples=48)
    for h in helpers:
        bpy.data.objects.remove(h)
    for ob, shift, lift in objects:
        for v in ob.data.vertices:
            v.co.x -= shift
            v.co.z -= lift
    export_glb(ctx.out / "street.glb", [o for o, *_ in objects])
    tris = {o.name: sum(len(p.vertices) - 2 for p in o.data.polygons) for o, *_ in objects}
    return [f"street.glb triangles={tris} bake_device={device}"]
