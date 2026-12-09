"""Helpers for the anime crowd and the AI staff (ticket W09): light figures from the CC0 VRoid
bases (the old alpha samples AvatarSample D, E, F and G, and Base_Male and HairSample_Male from
the same CC0 mirror; AvatarSample A, B and C are never used).

A VRoid avatar is a VRM 0 file (a glTF with textures and a humanoid skeleton). For each figure:

 src = anime_kit.Source(zip_path) # import the avatar once
 fig = anime_kit.figure(src, spec) # pose, split, decimate, colour

`figure` hangs the arms down from the T pose (a little bent at the elbow), freezes the pose,
drops the faces a spec leaves out (a skirt, a ribbon) and the skin hidden under clothes, splits
the rest by bone into the crowd's parts (body, legs, arms, head) and decimates each part to a
few hundred triangles. Every face is then coloured from its texture: a tint channel (skin,
hair, top, bottom, shoes, accent) painted grey with the texture's light and shade kept, or a
fixed colour. The anime face is redrawn as small vertex-coloured shapes laid on the face (big
dark eyes with a lash line and a highlight, brows, a small mouth), which stay readable at
crowd distance where the source's layered eye textures would not.

The result is in three.js axes (metres, y up, facing +z, the character's left at +x), as
lists the crowd group turns into crowd_kit.Pieces and the staff group into part objects:
 fig.faces: [(part, channel, [p0, p1, p2...], linear colour)]
 fig.info: pivots (glTF axes) and the hand, hip, neck, back and side points for accessories
"""

import math
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import bmesh
import bpy
import numpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

# tint channels, as crowd_kit and the browser's crowd material number them
FIXED, SKIN, HAIR, TOP, BOTTOM, SHOES, ACCENT = range(7)
GREY = 0.5  # tinted faces are painted 0.5 x shade, so the bake leaves 0.5 x light

# the bone each part hangs from (the rest of the skeleton is the body)
ROOT_PART = {"J_Bip_C_Head": "head", "J_Bip_L_UpperArm": "arm_l", "J_Bip_R_UpperArm": "arm_r",
             "J_Bip_L_UpperLeg": "leg_l", "J_Bip_R_UpperLeg": "leg_r"}
# materials redrawn as shapes (the eyes and mouth) or never drawn (VRoid's extra eye layer)
FACE_LAYERS = ("EyeWhite", "EyeIris", "EyeHighlight", "EyeExtra", "FaceEyeline", "FaceEyelash",
               "FaceBrow", "FaceMouth")


def srgb_to_linear(c):
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


def hex_linear(h):
    h = h.lstrip("#")
    return srgb_to_linear([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)])


def soften(c):
    """A source colour (sRGB) pulled toward the painted palette: a little less saturated and warmer."""
    lin = srgb_to_linear(c)
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    out = [lum + (x - lum) * 0.7 for x in lin]
    return (out[0] * 1.04, out[1], out[2] * 0.93)


def to_three(p):
    """Source point (Blender axes, the avatar facing +y) to three.js axes, facing +z."""
    return (-p[0], p[2], p[1])


class Source:
    """One VRoid avatar, imported once. Figures are made from copies of its meshes."""

    def __init__(self, zip_path, label):
        self.label = label
        with zipfile.ZipFile(zip_path) as z:
            member = next(n for n in z.namelist() if n.lower().endswith(".vrm"))
            data = z.read(member)
        tmp = Path(tempfile.mkdtemp(prefix="vroid_")) / "avatar.glb"
        tmp.write_bytes(data)
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(tmp))
        new = [o for o in bpy.data.objects if o not in before]
        self.arm = next(o for o in new if o.type == "ARMATURE")
        self.meshes = [o for o in new if o.type == "MESH" and o.parent == self.arm and o.data.materials]
        for o in new:
            if o not in self.meshes and o != self.arm:
                bpy.data.objects.remove(o, do_unlink=True)
        for o in self.meshes:
            o.hide_render = True
        self.arm.hide_render = True
        bones = self.arm.data.bones
        self.part_of_bone = {}
        for b in bones:
            part, x = "body", b
            while x is not None:
                if x.name in ROOT_PART:
                    part = ROOT_PART[x.name]
                    break
                x = x.parent
            # skirts and sleeves hang from secondary bones under the legs: they stay with the body
            if part.startswith("leg") and "Skirt" in b.name:
                part = "body"
            self.part_of_bone[b.name] = part
        self._pixels = {}

    def bone(self, name):
        """A bone's head in the armature's posed space (Blender axes, source units)."""
        return (self.arm.matrix_world @ self.arm.pose.bones[name].head).copy()

    def pixels(self, mat_name):
        """The material's base colour texture as a (h, w, 4) float array (row 0 at the bottom), at most 512 px."""
        if mat_name in self._pixels:
            return self._pixels[mat_name]
        mat = bpy.data.materials.get(mat_name)
        img = None
        if mat and mat.use_nodes:
            img = next((n.image for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
        arr = None
        if img and img.size[0] > 0:
            copy = img.copy()
            w, h = copy.size
            k = 512 / max(w, h)
            if k < 1:
                copy.scale(max(1, round(w * k)), max(1, round(h * k)))
            w, h = copy.size
            arr = numpy.empty(w * h * 4, dtype=numpy.float32)
            copy.pixels.foreach_get(arr)
            arr = arr.reshape(h, w, 4)
            bpy.data.images.remove(copy)
        self._pixels[mat_name] = arr
        return arr

    def sample(self, mat_name, uvs):
        """Mean sRGB colour and alpha of a texture at some uv points."""
        arr = self.pixels(mat_name)
        if arr is None:
            return (0.8, 0.8, 0.8), 1.0
        h, w = arr.shape[:2]
        acc = numpy.zeros(4)
        for u, v in uvs:
            x = int((u % 1.0) * w) % w
            y = int((v % 1.0) * h) % h
            acc += arr[y, x]
        acc /= len(uvs)
        return tuple(float(c) for c in acc[:3]), float(acc[3])


def pose(src, arm_down=74.0, elbow=10.0):
    """From the T pose to a neutral stance: arms down by the sides, a little bent at the elbow."""
    arm = src.arm
    if arm.animation_data:
        arm.animation_data.action = None
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    for side, sign in (("L", -1), ("R", 1)):
        pb = arm.pose.bones[f"J_Bip_{side}_UpperArm"]
        head = pb.head.copy()
        rot = Matrix.Rotation(math.radians(arm_down) * sign, 4, "Y")
        pb.matrix = Matrix.Translation(head) @ rot @ Matrix.Translation(-head) @ pb.matrix
        bpy.context.view_layer.update()
        lo = arm.pose.bones[f"J_Bip_{side}_LowerArm"]
        head = lo.head.copy()
        rot = Matrix.Rotation(math.radians(elbow), 4, "X")  # the forearm comes forward a little
        lo.matrix = Matrix.Translation(head) @ rot @ Matrix.Translation(-head) @ lo.matrix
        bpy.context.view_layer.update()


def frozen(src, extra=()):
    """Static copies of the posed meshes: [(object, per-vertex part list)]."""
    dg = bpy.context.evaluated_depsgraph_get()
    out = []
    for ob in list(src.meshes) + list(extra):
        groups = {g.index: g.name for g in ob.vertex_groups}
        parts = []
        for v in ob.data.vertices:
            gs = [g for g in v.groups if g.weight > 0]
            bone = groups.get(max(gs, key=lambda g: g.weight).group) if gs else None
            parts.append(src.part_of_bone.get(bone, "body"))
        ev = ob.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
        me.transform(ob.matrix_world)
        copy = bpy.data.objects.new(f"{ob.name}_frozen", me)
        bpy.context.scene.collection.objects.link(copy)
        out.append((copy, parts))
    return out


def _decimate(ob, target):
    """Collapse-decimate an object to about `target` triangles (in place)."""
    tris = sum(len(p.vertices) - 2 for p in ob.data.polygons)
    if tris <= target or tris == 0:
        return tris
    mod = ob.modifiers.new("dec", "DECIMATE")
    mod.decimate_type = "COLLAPSE"
    mod.ratio = max(0.002, target / tris)
    mod.use_collapse_triangulate = True
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    ob.modifiers.remove(mod)
    old = ob.data
    ob.data = me
    bpy.data.meshes.remove(old)
    return sum(len(p.vertices) - 2 for p in ob.data.polygons)


class Figure:
    def __init__(self, name):
        self.name = name
        self.faces = []
        self.info = {}
        self.stats = Counter()


def figure(src, spec, hair_from=None):
    """Build one figure from a source avatar and a spec (see group_anime_crowd.py).

 spec keys: name, height (metres, hair top to sole), drop (material substrings left out),
 budget ({part: triangles}), rules (callable(mat, rgb, centre_z, ctx) -> channel or None,
 or a fixed colour tuple), trousers (bool: bare legs become BOTTOM), sleeves (str: "long"
 makes bare upper and lower arms TOP, "short" only the upper arms), eyes (iris colour hex),
 hair_from: another Source whose hair replaces this one's (aligned on the head bone),
 face_budget (triangles of face skin), smooth (bool, ticket W11: the close figures, with the
 hair eased smooth before decimating and finer eye, brow and mouth shapes).
 """
    fig = Figure(spec["name"])
    pose(src, spec.get("arm_down", 74.0), spec.get("elbow", 10.0))
    extra = []
    if hair_from is not None:
        extra = _borrow_hair(src, hair_from, spec)
    pieces = frozen(src, extra)
    for ob in extra:
        bpy.data.objects.remove(ob, do_unlink=True)
    drop = tuple(spec.get("drop", ()))

    # the head pivot and the waist: hair below the neck stays with the body (so a nod never
    # swings long hair through the back), skin below the waist can turn into trousers
    head_z = src.bone("J_Bip_C_Head").z
    head_y = src.bone("J_Bip_C_Head").y
    eye_z = ctx_eye_z(src)
    hips_z = src.bone("J_Bip_C_Hips").z
    waist_z = hips_z + 0.06
    eye_info = _eye_frames(src, pieces)

    # gather faces: (part, material, verts, uvs, normal, centre) from the frozen meshes
    raw = []
    sockets = []  # the eye whites and irises fill the face's eye holes: the eye shapes sit on them
    for ob, vparts in pieces:
        me = ob.data
        uv = me.uv_layers.active.data if me.uv_layers else None
        for p in me.polygons:
            mat = me.materials[p.material_index].name if me.materials else ""
            if "EyeWhite" in mat or "EyeIris" in mat:
                sockets.append([me.vertices[v].co.copy() for v in p.vertices])
            if any(k in mat for k in FACE_LAYERS) or any(k in mat for k in drop):
                continue
            if hair_from is not None and "HAIR" in mat and ":" not in mat:
                continue  # this avatar's own hair gives way to the borrowed one
            c = Counter(vparts[v] for v in p.vertices)
            part = c.most_common(1)[0][0]
            centre = p.center.copy()
            if part == "head" and "HAIR" in mat and centre.z < head_z - 0.01:
                part = "body"
            if "HAIR" in mat and _over_face(centre, head_y, head_z, eye_z):
                continue  # strands hanging in front of the eyes and mouth: decimated they only smear the face
            raw.append((part, mat, [me.vertices[v].co.copy() for v in p.vertices],
                        [tuple(uv[li].uv) for li in p.loop_indices] if uv else None,
                        p.normal.copy(), centre))
        bpy.data.objects.remove(ob, do_unlink=True)

    raw = _hide_covered_skin(raw)

    # rebuild per part, decimate, and colour
    budget = spec.get("budget", {})
    by_part = defaultdict(list)
    for r in raw:
        # the face decimates on its own, so long thin hair never eats its triangles
        by_part[(r[0], "face" if r[0] == "head" and "Face_00_SKIN" in r[1] else "")].append(r)
    zs = [v.z for r in raw for v in r[2]]
    lo_z, hi_z = min(zs), max(zs)
    k = spec["height"] / (hi_z - lo_z)
    fig.info["scale"] = k
    ref = {}  # median texture light per (material, channel): the shade is relative to it
    coloured = []
    face_budget = spec.get("face_budget", 110)
    for (part, group), faces in by_part.items():
        ob = _part_object(f"{fig.name}_{part}{group}", faces)
        if spec.get("smooth") and not group and part in ("head", "body"):
            # W11, the close figures: the hair's strands (and, gently, the clothes) are eased
            # smooth before decimating
            soft = ob.modifiers.new("soft", "SMOOTH")
            soft.factor, soft.iterations = (0.45, 2) if part == "head" else (0.3, 1)
        want = face_budget if group else budget.get(part, 200) - (face_budget if part == "head" else 0)
        n = _decimate(ob, want)
        fig.stats[part] += n
        me = ob.data
        uvl = me.uv_layers.active.data if me.uv_layers else None
        for p in me.polygons:
            mat = me.materials[p.material_index].name
            pts = [me.vertices[v].co.copy() for v in p.vertices]
            uvs = [tuple(uvl[li].uv) for li in p.loop_indices] if uvl else [(0.5, 0.5)]
            cu = (sum(u for u, _ in uvs) / len(uvs), sum(v for _, v in uvs) / len(uvs))
            samples = [cu] + [(cu[0] * 0.5 + u * 0.5, cu[1] * 0.5 + v * 0.5) for u, v in uvs]
            rgb, alpha = src.sample(mat, samples)
            centre = sum(pts, Vector()) / len(pts)
            chan = _channel(spec, part, mat, rgb, centre, waist_z, src, hips_z)
            if chan is None or (chan == HAIR and part == "head" and _over_face(centre, head_y, head_z, eye_z)):
                continue
            coloured.append((part, mat, chan, pts, rgb))
        bpy.data.objects.remove(ob, do_unlink=True)

    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    by_ref = defaultdict(list)
    for part, mat, chan, pts, rgb in coloured:
        if isinstance(chan, int) and chan != FIXED:
            by_ref[(mat, chan)].append(lum(rgb))
    for key, ls in by_ref.items():
        ref[key] = max(0.05, float(numpy.median(ls)))
    shade_amount = spec.get("shade", 0.55)
    for part, mat, chan, pts, rgb in coloured:
        if isinstance(chan, tuple):  # a fixed colour (linear) chosen by the spec
            colour, ch = chan, FIXED
        elif chan == FIXED:
            colour, ch = soften(rgb), FIXED
        else:
            s = (lum(rgb) / ref[(mat, chan)]) ** shade_amount
            s = min(1.12, max(0.72, s))
            colour, ch = (GREY * s,) * 3, chan
        fig.faces.append((part, ch, [_out(p, lo_z, k) for p in pts], colour))

    _face_shapes(fig, src, spec, eye_info, sockets, lo_z, k)
    _measure(fig, src, lo_z, k)
    return fig


def _over_face(c, head_y, head_z, eye_z):
    """Whether a point hangs in front of the face below the eyes (source axes)."""
    return (head_z - 0.04 < c.z < eye_z - 0.004 and abs(c.x) < 0.08
            and c.y > head_y + 0.04 + 0.35 * abs(c.x))


def _out(p, lo_z, k):
    q = to_three(p)
    return (q[0] * k, (q[1] - lo_z) * k, q[2] * k)


def _part_object(name, faces):
    """One mesh object from gathered faces, keeping materials and uvs, welding shared corners."""
    bm = bmesh.new()
    uvl = bm.loops.layers.uv.new("uv")
    mats, index = [], {}
    verts = {}
    for part, mat, pts, uvs, normal, centre in faces:
        if mat not in index:
            index[mat] = len(mats)
            mats.append(mat)
        vs = []
        for p in pts:
            key = (round(p.x, 5), round(p.y, 5), round(p.z, 5))
            v = verts.get(key)
            if v is None:
                v = verts[key] = bm.verts.new(p)
            vs.append(v)
        if len(set(vs)) < 3:
            continue
        try:
            f = bm.faces.new(vs)
        except ValueError:
            continue
        f.material_index = index[mat]
        if uvs:
            for loop, uv in zip(f.loops, uvs):
                loop[uvl].uv = uv
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for m in mats:
        me.materials.append(bpy.data.materials.get(m))
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def _hide_covered_skin(raw):
    """Skin under clothes is never seen: drop skin faces whose outward ray meets cloth within 3 cm."""
    cloth = [r for r in raw if "_CLOTH" in r[1]]
    if not cloth:
        return raw
    verts, polys = [], []
    for r in cloth:
        b = len(verts)
        verts += r[2]
        polys.append(list(range(b, b + len(r[2]))))
    tree = BVHTree.FromPolygons(verts, polys)
    keep = []
    for r in raw:
        if "_SKIN" in r[1] and "Face" not in r[1]:
            hit = tree.ray_cast(r[5] + r[4] * 0.0005, r[4], 0.03)
            if hit[0] is not None:
                continue
        keep.append(r)
    return keep


def _channel(spec, part, mat, rgb, centre, waist_z, src, hips_z):
    rule = spec.get("rules")
    if rule:
        r = rule(mat, rgb, centre, {"waist_z": waist_z, "hips_z": hips_z})
        if r != "default":
            return r
    if "_SKIN" in mat:
        if "Body" in mat and spec.get("trousers") and centre.z < waist_z and not part.startswith("arm"):
            return BOTTOM
        if "Body" in mat and not part.startswith("arm") and 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2] < 0.45:
            # painted on the skin texture: socks and tights go with the shoes
            return SHOES if centre.z < hips_z * 0.6 else BOTTOM
        if "Face" in mat and centre.z > ctx_eye_z(src) + spec.get("hairline", 0.06):
            return HAIR  # the scalp under thin spots of the decimated hair
        if "Body" in mat and spec.get("sleeves") and centre.z > waist_z and _on_arm(src, centre):
            # bare arms in sleeves: "long" down to the wrist, "short" to just above the elbow
            d = _arm_depth(src, centre)
            if d < {"long": 0.92, "short": 0.42}[spec["sleeves"]]:
                return spec.get("sleeve_colour", TOP)
        return SKIN
    if "HAIR" in mat:
        return HAIR
    if "Tops" in mat:
        return TOP
    if "Bottoms" in mat:
        return BOTTOM
    if "Shoes" in mat:
        return SHOES
    if "Onepi" in mat:
        return TOP if centre.z > waist_z + 0.02 else BOTTOM
    if "Accessory" in mat:
        return ACCENT
    return FIXED


def ctx_eye_z(src):
    return (src.bone("J_Adj_L_FaceEye").z + src.bone("J_Adj_R_FaceEye").z) / 2


def _on_arm(src, c):
    """Whether a point is on one of the (posed) arms: near the segment shoulder-elbow-wrist."""
    for side in ("L", "R"):
        a, b, h = src.bone(f"J_Bip_{side}_UpperArm"), src.bone(f"J_Bip_{side}_LowerArm"), src.bone(f"J_Bip_{side}_Hand")
        for p, q in ((a, b), (b, h)):
            d = q - p
            t = max(0.0, min(1.0, (c - p).dot(d) / d.length_squared))
            if (p + d * t - c).length < 0.065:
                return True
    return False


def _arm_depth(src, c):
    """How far down the arm a point is: 0 at the shoulder, 1 at the wrist."""
    best = None
    for side in ("L", "R"):
        a, b, h = src.bone(f"J_Bip_{side}_UpperArm"), src.bone(f"J_Bip_{side}_LowerArm"), src.bone(f"J_Bip_{side}_Hand")
        L1, L2 = (b - a).length, (h - b).length
        for p, q, s0 in ((a, b, 0.0), (b, h, L1)):
            d = q - p
            t = max(0.0, min(1.0, (c - p).dot(d) / d.length_squared))
            dist = (p + d * t - c).length
            depth = (s0 + t * d.length) / (L1 + L2)
            if best is None or dist < best[0]:
                best = (dist, depth)
    return best[1]


def _borrow_hair(src, donor, spec):
    """Copy the donor's hair (posed at rest) onto this avatar's head, aligned on the head bone
 and scaled by the ratio of the two faces' widths. Returns new mesh objects skinned to this
 avatar's head bone."""
    for pb in donor.arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()

    def face_width(s):
        face = next(o for o in s.meshes if o.name.startswith("Face"))
        xs = [abs((face.matrix_world @ v.co).x) for v in face.data.vertices]
        return max(xs)

    k = face_width(src) / face_width(donor) * spec.get("hair_scale", 1.0)
    h_src, h_don = src.bone("J_Bip_C_Head"), donor.bone("J_Bip_C_Head")
    out = []
    for ob in donor.meshes:
        if not ob.name.startswith("Hair"):
            continue
        ev = ob.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
        me.transform(ob.matrix_world)
        me.transform(Matrix.Translation(h_src) @ Matrix.Scale(k, 4) @ Matrix.Translation(-h_don))
        lift = spec.get("hair_lift", 0.0)
        if lift:
            me.transform(Matrix.Translation((0, 0, lift)))
        copy = bpy.data.objects.new(f"{ob.name}_borrowed", me)
        bpy.context.scene.collection.objects.link(copy)
        copy.vertex_groups.clear()
        g = copy.vertex_groups.new(name="J_Bip_C_Head")
        g.add(list(range(len(me.vertices))), 1.0, "REPLACE")
        out.append(copy)
    # the donor's own hair back (the scalp under the hair) is a body material: borrow it too
    for ob in donor.meshes:
        if not ob.name.startswith("Body"):
            continue
        ev = ob.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
        me.transform(ob.matrix_world)
        me.transform(Matrix.Translation(h_src) @ Matrix.Scale(k, 4) @ Matrix.Translation(-h_don))
        bm = bmesh.new()
        bm.from_mesh(me)
        gone = [f for f in bm.faces if "HairBack" not in me.materials[f.material_index].name]
        bmesh.ops.delete(bm, geom=gone, context="FACES")
        bm.to_mesh(me)
        bm.free()
        if not me.polygons:
            bpy.data.meshes.remove(me)
            continue
        copy = bpy.data.objects.new(f"{ob.name}_hairback_borrowed", me)
        bpy.context.scene.collection.objects.link(copy)
        g = copy.vertex_groups.new(name="J_Bip_C_Head")
        g.add(list(range(len(me.vertices))), 1.0, "REPLACE")
        out.append(copy)
    # the donor's materials are named like ours; give the borrowed ones the donor's textures
    for ob in out:
        for i, m in enumerate(ob.data.materials):
            if m is None:
                continue
            donor_name = f"{donor.label}:{m.name}"
            if m.name.startswith(donor.label + ":"):
                continue
            if bpy.data.materials.get(donor_name) is None:
                c = m.copy()
                c.name = donor_name
            ob.data.materials[i] = bpy.data.materials[donor_name]
            donor._pixels.setdefault(donor_name, donor.pixels(m.name))
            src._pixels[donor_name] = donor.pixels(m.name)
    return out


def _eye_frames(src, pieces):
    """Each eye's centre and size, from the iris and eye white meshes (posed, Blender axes)."""
    out = {}
    for ob, _ in pieces:
        me = ob.data
        for p in me.polygons:
            mat = me.materials[p.material_index].name if me.materials else ""
            for layer in ("EyeWhite", "EyeIris", "FaceEyeline", "FaceBrow", "FaceMouth"):
                if layer in mat:
                    c = p.center
                    side = "" if layer == "FaceMouth" else ("L" if c.x < 0 else "R")
                    out.setdefault((layer, side), []).extend(me.vertices[v].co.copy() for v in p.vertices)
    frames = {}
    for key, pts in out.items():
        xs, ys, zs = [p.x for p in pts], [p.y for p in pts], [p.z for p in pts]
        frames[key] = {"lo": Vector((min(xs), min(ys), min(zs))), "hi": Vector((max(xs), max(ys), max(zs))),
                       "c": Vector((sum(xs) / len(xs), sum(ys) / len(ys), sum(zs) / len(zs)))}
    return frames


def _face_shapes(fig, src, spec, frames, sockets, lo_z, k):
    """The anime face as small flat shapes on the face skin: eyes, brows and a mouth."""
    if not any(part == "head" and ch == SKIN for part, ch, pts, col in fig.faces):
        return
    # ray targets: the decimated head skin, back in source axes (undo _out)
    verts, polys = [], []
    for part, ch, pts, col in fig.faces:
        if part != "head" or ch != SKIN:
            continue
        b = len(verts)
        verts += [Vector((-q[0] / k, q[2] / k, q[1] / k + lo_z)) for q in pts]
        polys.append(list(range(b, b + len(pts))))
    for pts in sockets:
        b = len(verts)
        verts += pts
        polys.append(list(range(b, b + len(pts))))
    tree = BVHTree.FromPolygons(verts, polys)

    def on_face(x, z, lift):
        hit = tree.ray_cast(Vector((x, 1.0, z)), Vector((0, -1, 0)), 2.0)
        if hit[0] is None:
            return None
        return hit[0] + Vector((0, lift, 0))

    def shape(part_chan, colour, outline, lift):
        pts = [on_face(x, z, lift) for x, z in outline]
        if any(p is None for p in pts):
            return 0
        c = sum(pts, Vector()) / len(pts)
        n = 0
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            fig.faces.append(("head", part_chan, [_out(p, lo_z, k) for p in (c, b, a)], colour))
            n += 1
        return n

    # W11: the close figures draw the same shapes with more points round each, so they stay soft up close
    r = 1.6 if spec.get("smooth") else 1.0
    seg = lambda n: int(round(n * r))
    iris_col = hex_linear(spec.get("eyes", "#5a4034"))
    dark = hex_linear(spec.get("lash", "#3a2a2e"))
    white = hex_linear("#f8f1e6")
    shine = hex_linear("#fffaf0")
    mouth = hex_linear("#b8665e")
    n = 0
    for side in ("L", "R"):
        w = frames.get(("EyeWhite", side)) or frames.get(("EyeIris", side))
        ir = frames.get(("EyeIris", side)) or w
        if not w:
            continue
        cx, cz = (w["lo"].x + w["hi"].x) / 2, (w["lo"].z + w["hi"].z) / 2
        hw = (w["hi"].x - w["lo"].x) / 2 * spec.get("eye_w", 0.9)
        hh = (w["hi"].z - w["lo"].z) / 2 * spec.get("eye_h", 0.95)
        out_dir = 1 if cx > 0 else -1  # towards the ear (source x)
        # eye white: a soft almond
        ring = [(cx + hw * math.cos(a), cz + hh * 0.85 * math.sin(a)) for a in [2 * math.pi * i / seg(10) for i in range(seg(10))]]
        n += shape(FIXED, white, ring, 0.0012)
        # iris: a tall dark oval, a touch toward the nose
        ix = cx - out_dir * hw * 0.08
        iw, ih = hw * 0.62, hh * 0.92
        ring = [(ix + iw * math.cos(a), cz - hh * 0.04 + ih * math.sin(a)) for a in [2 * math.pi * i / seg(10) for i in range(seg(10))]]
        n += shape(FIXED, iris_col, ring, 0.0019)
        # pupil
        ring = [(ix + iw * 0.45 * math.cos(a), cz - hh * 0.1 + ih * 0.5 * math.sin(a)) for a in [2 * math.pi * i / seg(8) for i in range(seg(8))]]
        n += shape(FIXED, dark, ring, 0.0024)
        # highlight
        ring = [(ix + out_dir * iw * 0.35 + iw * 0.28 * math.cos(a), cz + hh * 0.32 + ih * 0.24 * math.sin(a)) for a in [2 * math.pi * i / seg(6) for i in range(seg(6))]]
        n += shape(FIXED, shine, ring, 0.0029)
        # upper lash line: a thick arc over the eye, heavier at the outer corner
        arc = []
        for i in range(seg(8) + 1):
            t = -1.15 + 2.3 * i / seg(8)
            arc.append((cx + hw * t, cz + hh * (0.95 - 0.38 * t * t) + hh * 0.12 * out_dir * t))
        lower = [(x, z - hh * (0.2 + 0.12 * max(0.0, out_dir * (x - cx) / hw))) for x, z in arc]
        n += _strip(fig, on_face, arc, lower, FIXED, dark, 0.0032, lo_z, k)
        # brow: a thin arc in the hair colour
        top = (w["hi"].z) + hh * spec.get("brow_gap", 0.9)
        barc = [(cx + hw * (-0.9 + 1.9 * i / seg(6)), top + hh * 0.15 * (1 - ((-0.9 + 1.9 * i / seg(6)) - 0.1) ** 2)) for i in range(seg(6) + 1)]
        blow = [(x, z - hh * 0.16) for x, z in barc]
        n += _strip(fig, on_face, barc, blow, HAIR, (GREY * 0.7,) * 3, 0.0015, lo_z, k)
    m = frames.get(("FaceMouth", ""))
    if m:
        mx, mz = (m["lo"].x + m["hi"].x) / 2, m["hi"].z - (m["hi"].z - m["lo"].z) * 0.35
        mw = (m["hi"].x - m["lo"].x) * 0.18
        line = [(mx + mw * (-1 + 2 * i / seg(4)), mz - mw * 0.25 * (1 - (-1 + 2 * i / seg(4)) ** 2)) for i in range(seg(4) + 1)]
        low = [(x, z - mw * 0.22) for x, z in line]
        n += _strip(fig, on_face, line, low, FIXED, mouth, 0.0012, lo_z, k)
    fig.stats["face"] = n


def _strip(fig, on_face, upper, lower, chan, colour, lift, lo_z, k):
    n = 0
    U = [on_face(x, z, lift) for x, z in upper]
    L = [on_face(x, z, lift) for x, z in lower]
    for i in range(len(upper) - 1):
        q = [U[i], U[i + 1], L[i + 1], L[i]]
        if any(p is None for p in q):
            continue
        # wound to face +y (towards the viewer in source axes)
        fig.faces.append(("head", chan, [_out(p, lo_z, k) for p in (q[0], q[3], q[2])], colour))
        fig.faces.append(("head", chan, [_out(p, lo_z, k) for p in (q[0], q[2], q[1])], colour))
        n += 2
    return n


def _measure(fig, src, lo_z, k):
    """Pivots and the points accessories hang from, in three.js axes and metres."""
    P = lambda name: _out(src.bone(name), lo_z, k)
    piv = {
        "leg_l": P("J_Bip_L_UpperLeg"), "leg_r": P("J_Bip_R_UpperLeg"),
        "arm_l": P("J_Bip_L_UpperArm"), "arm_r": P("J_Bip_R_UpperArm"),
        "head": P("J_Bip_C_Head"), "body": (0.0, 0.0, 0.0),
    }
    fig.info["pivots"] = piv
    for side in ("L", "R"):
        a, b = P(f"J_Bip_{side}_Hand"), P(f"J_Bip_{side}_Middle1")
        fig.info[f"hand_{side.lower()}"] = tuple(a[i] * 0.45 + b[i] * 0.55 for i in range(3))
    neck_y = piv["head"][1]
    torso = [p for part, ch, pts, col in fig.faces if part == "body" for p in pts
             if piv["leg_l"][1] < p[1] < neck_y - 0.04]
    fig.info["back_z"] = min(p[2] for p in torso)
    fig.info["front_z"] = max(p[2] for p in torso)
    fig.info["side_x"] = max(abs(p[0]) for p in torso if p[1] > piv["leg_l"][1] + 0.05)
    fig.info["hip_y"] = piv["leg_l"][1]
    fig.info["neck_y"] = neck_y
    fig.info["shoulder_y"] = piv["arm_l"][1]
    heads = [p for part, ch, pts, col in fig.faces if part == "head" for p in pts]
    fig.info["head_top"] = max(p[1] for p in heads)
    fig.info["head_half_w"] = max(abs(p[0]) for part, ch, pts, col in fig.faces
                                  if part == "head" and ch == SKIN for p in pts)
