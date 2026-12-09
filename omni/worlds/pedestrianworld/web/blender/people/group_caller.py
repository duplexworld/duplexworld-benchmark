"""People group: the caller, the world's one protagonist, as a VRM 1.0 avatar.

Source: VRoid AvatarSample D (CC0, from the old VRoid Studio alpha; samples A to C are never
used). None of the CC0 samples D to G is male, so D, the only one in separate top and
bottom clothes, is restyled here toward the brief: a man in his late twenties in a rust
casual jacket, cream shirt and jeans, with short dark hair.

What the restyle does, all in this script:
- removes the pleated skirt, the neck ribbon and the hair clip;
- dresses the bare legs in denim and the bare arms in jacket sleeves (new flat materials on
 those faces of the body), recolours the sweater vest and puffed sleeves into the rust
 jacket with darker lapels and a cream shirt at the collar;
- warms the skin a touch, softens the cheek blush, turns the irises warm brown and the hair
 and brows a warm near-black;
- changes the build: flatter chest, slightly broader shoulders, a smaller head, then scales
 the whole figure to 1.78 m (hair top to sole);
- keeps only the blink and "aa" face shapes, shrinks every texture to 512 px or less (WebP).

Output, both in public/models/people/:
- caller.vrm: a VRM 1.0 file (glTF with VRMC_vrm and VRMC_materials_mtoon), so the page
 loads it with @pixiv/three-vrm. Blender exports the glTF, then this script writes the VRM
 extensions into the JSON chunk: the humanoid bone map (from the source's own VRM 0 map),
 the meta block with the CC0 licence, the blink and aa expressions, and soft warm MToon
 materials.
- caller-moves.glb: four clips from the Quaternius Universal Animation Library (CC0):
 A_TPose (the rest reference for retargeting), Idle_Loop, Idle_Talking_Loop and Walk_Loop,
 on the library's bare skeleton. Copied out of the library GLB byte for byte (no
 resampling); the mannequin mesh is left behind. The page retargets them onto the VRM's
 normalized humanoid bones and makes the phone and look-around moves from them.
"""

import json
import math
import struct
import tempfile
import zipfile
from pathlib import Path

import bmesh
import bpy
import numpy
from mathutils import Matrix, Vector

AVATAR_ZIP = ("vroid-avatarsample-d", "avatarsample_d.zip", "AvatarSample_D.vrm")
MOVES = ("quaternius-universal-animation-library", "AnimationLibrary_Godot_Standard.glb")
KEEP_CLIPS = ["A_TPose", "Idle_Loop", "Idle_Talking_Loop", "Walk_Loop"]
HEIGHT = 1.78      # metres, hair top to sole
MAX_TEX = 512      # px, longest side of any texture
HEAD_SCALE = 0.9   # a smaller head reads older than the VRoid default
SHOULDER_OUT = 0.022  # metres each side, before the final scale
BUST_SCALE = 0.25


def hexrgb(h):
    h = h.lstrip("#")
    return numpy.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)], dtype=numpy.float32)


def linear(h):
    c = hexrgb(h)
    return [float(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for x in c]


# Clothes and hair, as sRGB hex. Rust, cream and denim sit in the world's warm palette.
JACKET = "#a8643f"     # the palette's rust
LAPEL = "#7d4630"
SHIRT = "#efe2c2"      # cream
DENIM = "#4b6286"
HAIR = "#2f2729"
BROW = "#3a2c2a"
LASH = "#2e2324"
IRIS = "#6b4a36"
SKIN_WARM = numpy.array([1.0, 0.95, 0.89], dtype=numpy.float32)  # multiplies the skin textures

# Materials removed with their faces: the skirt, the neck ribbon and the hair clip.
DROP = {"F00_001_01_Bottoms_01_CLOTH", "F00_001_01_Accessory_01_CLOTH", "F00_000_Hair_00_HAIR_02",
        "F00_000_00_FaceEyelash_00_FACE"}  # and the long lashes: a plain eye line reads male
# The face shapes kept (source VRM 0 blend shape preset -> VRM 1 expression)
KEEP_SHAPES = {"blink": "blink", "a": "aa"}

# VRM 0 humanoid bone names that changed in VRM 1
BONE_RENAME = {"leftThumbProximal": "leftThumbMetacarpal", "leftThumbIntermediate": "leftThumbProximal",
               "rightThumbProximal": "rightThumbMetacarpal", "rightThumbIntermediate": "rightThumbProximal"}


# glb reading and writing ----------------------------------------------------------------

def read_glb(data):
    jlen = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + jlen])
    rest = data[20 + jlen:]
    binary = rest[8:8 + struct.unpack("<I", rest[0:4])[0]] if len(rest) >= 8 else b""
    return doc, binary


def write_glb(path, doc, binary):
    js = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf8")
    js += b" " * (-len(js) % 4)
    binary += b"\0" * (-len(binary) % 4)
    total = 12 + 8 + len(js) + (8 + len(binary) if binary else 0)
    out = struct.pack("<III", 0x46546C67, 2, total) + struct.pack("<II", len(js), 0x4E4F534A) + js
    if binary:
        out += struct.pack("<II", len(binary), 0x004E4942) + binary
    Path(path).write_bytes(out)


# the moves: the four clips and the bare skeleton, copied byte for byte ------------------

def strip_moves(src, dst):
    doc, binary = read_glb(src.read_bytes())
    anims = [a for a in doc["animations"] if a["name"] in KEEP_CLIPS]
    missing = set(KEEP_CLIPS) - {a["name"] for a in anims}
    if missing:
        raise RuntimeError(f"animation library lacks {sorted(missing)}")
    new_views, new_accs, blob = [], [], bytearray()
    acc_map = {}

    def copy_accessor(i):
        if i in acc_map:
            return acc_map[i]
        acc = dict(doc["accessors"][i])
        view = doc["bufferViews"][acc["bufferView"]]
        start = view.get("byteOffset", 0)
        chunk = binary[start:start + view["byteLength"]]
        blob.extend(b"\0" * (-len(blob) % 4))
        nv = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(chunk)}
        if "byteStride" in view:
            nv["byteStride"] = view["byteStride"]
        blob.extend(chunk)
        new_views.append(nv)
        acc["bufferView"] = len(new_views) - 1
        new_accs.append(acc)
        acc_map[i] = len(new_accs) - 1
        return acc_map[i]

    for a in anims:
        for s in a["samplers"]:
            s["input"] = copy_accessor(s["input"])
            s["output"] = copy_accessor(s["output"])
    nodes = []
    for n in doc["nodes"]:
        n = {k: v for k, v in n.items() if k not in ("mesh", "skin")}
        nodes.append(n)
    out = {
        "asset": {"version": "2.0", "generator": "duplex-world-3D blender/people/group_caller.py",
                  "copyright": "Quaternius, Universal Animation Library (CC0 1.0)"},
        "scene": 0, "scenes": doc["scenes"], "nodes": nodes, "animations": anims,
        "accessors": new_accs, "bufferViews": new_views, "buffers": [{"byteLength": len(blob)}],
    }
    write_glb(dst, out, bytes(blob))
    return len(anims), len(blob)


# images ----------------------------------------------------------------------------------

def pixels(img):
    """An image's pixels as a top-left-origin float array (h, w, 4), in its stored (sRGB) space."""
    w, h = img.size
    a = numpy.empty(w * h * 4, dtype=numpy.float32)
    img.pixels.foreach_get(a)
    return a.reshape(h, w, 4)[::-1].copy()


def set_pixels(img, arr):
    h, w = arr.shape[:2]
    if tuple(img.size) != (w, h):
        img.scale(w, h)
    img.pixels.foreach_set(numpy.ascontiguousarray(arr[::-1]).ravel())
    img.update()


def lum(a):
    return a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114


def sat(a):
    return a[..., :3].max(-1) - a[..., :3].min(-1)


def tint(a, mask, colour, ref):
    """Paint `colour` into the masked pixels, keeping their light and shade (lum / ref)."""
    shade = numpy.clip(lum(a) / ref, 0.35, 1.35)[..., None]
    a[..., :3] = numpy.where(mask[..., None], numpy.clip(colour[None, None, :] * shade, 0, 1), a[..., :3])


def restyle_tops(img):
    a = pixels(img)
    h, w = a.shape[:2]
    v, u = numpy.mgrid[0:h, 0:w]
    u = u / w
    v = v / h
    L, S = lum(a), sat(a)
    sleeve = ((u < 0.33) | (u > 0.67)) & (v < 0.37)
    whiteish = (S < 0.22) & (L > 0.5)
    blue = (a[..., 2] > a[..., 0] + 0.12) & (L > 0.25)
    shirt = whiteish & ~sleeve
    lapel = blue & ~sleeve
    body = ~shirt & ~lapel
    tint(a, sleeve, hexrgb(JACKET), float(numpy.median(L[sleeve & whiteish])) if (sleeve & whiteish).any() else 0.8)
    tint(a, body & ~sleeve, hexrgb(JACKET), float(numpy.median(L[body & ~sleeve & (v > 0.4)])))
    tint(a, lapel, hexrgb(LAPEL), float(numpy.median(L[lapel])) if lapel.any() else 0.5)
    tint(a, shirt, hexrgb(SHIRT), float(numpy.percentile(L[shirt], 80)) if shirt.any() else 0.9)
    # an open front: a dark zip line from the V down to the hem, and a darker waistband
    zip_line = (numpy.abs(u - 0.5) < 0.0035) & (v > 0.5) & (v < 0.975)
    a[..., :3] = numpy.where(zip_line[..., None], hexrgb(LAPEL)[None, None, :] * 0.7, a[..., :3])
    band = (v > 0.885) & (v < 0.975) & (u > 0.06) & (u < 0.94)
    a[..., :3] = numpy.where(band[..., None], a[..., :3] * 0.82, a[..., :3])
    set_pixels(img, a)


def restyle_skin(img, soften_blush=False):
    a = pixels(img)
    if soften_blush:
        # the cheek blush is a light pink patch: pull it toward the plain skin around it
        L = lum(a)
        pink = a[..., 0] - a[..., 1]
        skin = (L > 0.7) & (a[..., 3] > 0.5)
        base = numpy.median(pink[skin])
        blush = skin & (pink > base + 0.025)
        plain = numpy.median(a[skin][:, :3], axis=0)
        k = numpy.clip((pink - base) / 0.08, 0, 1)[..., None] * 0.8
        a[..., :3] = numpy.where(blush[..., None], a[..., :3] * (1 - k) + plain[None, None, :] * k, a[..., :3])
    a[..., :3] *= SKIN_WARM[None, None, :]
    set_pixels(img, a)


def restyle_iris(img):
    a = pixels(img)
    L = lum(a)
    m = a[..., 3] > 0.05
    shade = numpy.clip(L / max(float(numpy.median(L[m])), 0.05), 0.3, 1.6)[..., None]
    a[..., :3] = numpy.where(m[..., None], numpy.clip(hexrgb(IRIS)[None, None, :] * shade, 0, 1), a[..., :3])
    set_pixels(img, a)


def thicken_brows(img, px=0.012):
    """Straighter, heavier brows: spread the brow strokes' alpha up and down a little."""
    a = pixels(img)
    h = a.shape[0]
    n = max(1, round(h * px))
    alpha = a[..., 3].copy()
    grown = alpha.copy()
    for d in range(1, n + 1):
        grown = numpy.maximum(grown, numpy.roll(alpha, d, axis=0) * (1 - d / (n + 1)))
        grown = numpy.maximum(grown, numpy.roll(alpha, -d, axis=0) * (1 - d / (n + 1)))
    a[..., 3] = numpy.clip(grown * 1.25, 0, 1)
    a[..., :3] = numpy.minimum(a[..., :3], 0.75)
    set_pixels(img, a)


def shrink(img, limit=MAX_TEX):
    w, h = img.size
    k = limit / max(w, h)
    if k < 1:
        img.scale(max(1, round(w * k)), max(1, round(h * k)))


# geometry --------------------------------------------------------------------------------

def mesh_coords(ob, depsgraph):
    ev = ob.evaluated_get(depsgraph)
    me = ev.to_mesh()
    co = numpy.empty(len(me.vertices) * 3, dtype=numpy.float32)
    me.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    return co


def bake_pose(arm, meshes):
    """Make the armature's current pose its rest pose, carrying meshes and shape keys along."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    results = {}
    for ob in meshes:
        keys = ob.data.shape_keys
        if not keys:
            results[ob.name] = {None: mesh_coords(ob, dg)}
            continue
        per = {}
        blocks = keys.key_blocks
        for kb in blocks:
            for other in blocks:
                other.value = 0.0
            if kb != keys.reference_key:
                kb.value = 1.0
            dg.update()
            per[kb.name] = mesh_coords(ob, dg)
        for other in blocks:
            other.value = 0.0
        results[ob.name] = per
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.select_all(action="SELECT")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    for ob in meshes:
        per = results[ob.name]
        keys = ob.data.shape_keys
        if keys:
            for kb in keys.key_blocks:
                kb.data.foreach_set("co", per[kb.name])
            ob.data.vertices.foreach_set("co", per[keys.reference_key.name])
        else:
            ob.data.vertices.foreach_set("co", per[None])
        ob.data.update()


def bump(x, centre, half):
    """1 at centre, easing to 0 at centre +- half."""
    t = numpy.clip(1 - numpy.abs(x - centre) / half, 0, 1)
    return t * t * (3 - 2 * t)


def sculpt(ob, fn):
    """Move an object's vertices with fn(co) -> new co (source axes); shape keys move along."""
    n = len(ob.data.vertices)
    co = numpy.empty(n * 3, dtype=numpy.float32)
    ob.data.vertices.foreach_get("co", co)
    co = co.reshape(n, 3)
    delta = fn(co.copy()) - co
    keys = ob.data.shape_keys
    if keys:
        for kb in keys.key_blocks:
            k = numpy.empty(n * 3, dtype=numpy.float32)
            kb.data.foreach_get("co", k)
            kb.data.foreach_set("co", (k.reshape(n, 3) + delta).ravel())
    ob.data.vertices.foreach_set("co", (co + delta).ravel())
    ob.data.update()


def masculine_body(body, hips_z, neck_z, waist_z):
    """Narrower hips, a straighter waist, a thicker neck and jeans that sit a little loose."""
    normals = numpy.empty(len(body.data.vertices) * 3, dtype=numpy.float32)
    body.data.vertices.foreach_get("normal", normals)
    normals = normals.reshape(-1, 3)

    def fn(co):
        z = co[:, 2]
        hips = 1 - 0.09 * bump(z, hips_z - 0.04, 0.17)
        waist = 1 + 0.07 * bump(z, hips_z + 0.15, 0.12)
        co[:, 0] *= hips * waist
        co[:, 1] = (co[:, 1] - 0.01) * (1 - 0.05 * bump(z, hips_z - 0.06, 0.12)) + 0.01
        neck = 1 + 0.16 * bump(z, neck_z + 0.03, 0.06)
        co[:, 0] *= neck
        co[:, 1] = (co[:, 1] + 0.012) * neck - 0.012
        loose = (z < waist_z - 0.015) & (z > 0.12)
        co[loose] += normals[loose] * 0.008
        return co
    sculpt(body, fn)


def short_hair(hair, crown_z, brow_z, head_y):
    """A short cut: the bob's sides and back pulled up to the ears and nape, bangs lifted
 clear of the brows."""
    def fn(co):
        z, y = co[:, 2], co[:, 1]
        front = numpy.clip((y - head_y - 0.03) / 0.05, 0, 1)  # 1 for the bangs, 0 at the sides and back
        top = numpy.where(front > 0.5, brow_z + 0.045, crown_z)
        keep = numpy.where(front > 0.5, 0.55, 0.45)
        below = z < top
        z2 = numpy.where(below, top - (top - z) * keep, z)
        # pulled-up ends tuck in toward the head a little
        r = numpy.hypot(co[:, 0], y - head_y)
        tuck = numpy.where(below, 1 - 0.1 * numpy.clip((top - z) / 0.15, 0, 1) * (1 - front), 1)
        co[:, 0] *= tuck
        co[:, 1] = head_y + (y - head_y) * tuck
        co[:, 2] = z2
        del r
        return co
    sculpt(hair, fn)


def drop_faces(ob, names):
    idx = {i for i, m in enumerate(ob.data.materials) if m and m.name in names}
    if not idx:
        return 0
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    faces = [f for f in bm.faces if f.material_index in idx]
    bmesh.ops.delete(bm, geom=faces, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.to_mesh(ob.data)
    bm.free()
    return len(faces)


def flat_material(name, hexcol):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*linear(hexcol), 1.0)
    return mat


def dress_body(body, waist_z, wrist_x, shoulder_x):
    """Legs below the waist become jeans, arms between shoulder and wrist become sleeves."""
    skin = next(i for i, m in enumerate(body.data.materials) if m.name.endswith("Body_00_SKIN"))
    body.data.materials.append(flat_material("Caller_Jeans", DENIM))
    jeans = len(body.data.materials) - 1
    body.data.materials.append(flat_material("Caller_Sleeves", JACKET))
    sleeves = len(body.data.materials) - 1
    n_j = n_s = 0
    for p in body.data.polygons:
        if p.material_index != skin:
            continue
        c = p.center
        if c.z < waist_z:
            p.material_index = jeans
            n_j += 1
        elif shoulder_x < abs(c.x) < wrist_x:
            p.material_index = sleeves
            n_s += 1
    return n_j, n_s


def simple_materials(keep_alpha):
    """Replace the importer's unlit node trees with plain base-colour ones the exporter reads."""
    for mat in bpy.data.materials:
        if mat.name.startswith("Caller_") or not mat.use_nodes:
            continue
        img = next((n.image for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image), None)
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        if img:
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = img
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
            if mat.name in keep_alpha:
                nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])


def bounds(objs):
    dg = bpy.context.evaluated_depsgraph_get()
    lo, hi = numpy.full(3, 1e9), numpy.full(3, -1e9)
    for ob in objs:
        co = mesh_coords(ob, dg).reshape(-1, 3)
        w = numpy.array(ob.matrix_world)
        co = co @ w[:3, :3].T + w[:3, 3]
        lo, hi = numpy.minimum(lo, co.min(0)), numpy.maximum(hi, co.max(0))
    return lo, hi


# the VRM 1.0 extensions ------------------------------------------------------------------

def mtoon(src_props):
    """Soft warm MToon settings per material, from the source's own MToon properties."""
    name = src_props["name"]
    # the shade multiplies the base colour (shadeMultiplyTexture): a warm rose-violet, like
    # the shadows baked into the world
    shade = [0.74, 0.62, 0.72]
    if "SKIN" in name:
        shade = [0.90, 0.72, 0.72]
    if "HAIR" in name:
        shade = [0.62, 0.52, 0.64]
    if name.endswith("_EYE") or "Highlight" in name or "FACE" in name:
        shade = [1.0, 1.0, 1.0]
    return {
        "specVersion": "1.0",
        "transparentWithZWrite": False,
        "renderQueueOffsetNumber": 0,
        "shadeColorFactor": shade,
        "shadingShiftFactor": -0.15 if "SKIN" in name else -0.05,
        "shadingToonyFactor": 0.88,
        "giEqualizationFactor": 0.9,
        "matcapFactor": [0, 0, 0],
        "parametricRimColorFactor": [0.10, 0.07, 0.05],
        "parametricRimFresnelPowerFactor": 3.0,
        "parametricRimLiftFactor": 0.05,
        "rimLightingMixFactor": 1.0,
        "outlineWidthMode": "none",
        "outlineWidthFactor": 0.0,
        "outlineColorFactor": [0, 0, 0],
        "outlineLightingMixFactor": 1.0,
        "uvAnimationScrollXSpeedFactor": 0, "uvAnimationScrollYSpeedFactor": 0, "uvAnimationRotationSpeedFactor": 0,
    }


def to_vrm(path, src_doc, shape_index):
    doc, binary = read_glb(Path(path).read_bytes())
    src_v = src_doc["extensions"]["VRM"]
    src_nodes = src_doc["nodes"]
    node_by_name = {n.get("name"): i for i, n in enumerate(doc["nodes"])}

    human = {}
    for hb in src_v["humanoid"]["humanBones"]:
        name = src_nodes[hb["node"]]["name"]
        if name in node_by_name:
            human[BONE_RENAME.get(hb["bone"], hb["bone"])] = {"node": node_by_name[name]}

    face_node = next(i for i, n in enumerate(doc["nodes"]) if "mesh" in n and doc["meshes"][n["mesh"]]["name"].startswith("Face"))
    face_mesh = doc["meshes"][doc["nodes"][face_node]["mesh"]]
    names = face_mesh.get("extras", {}).get("targetNames", [])
    expressions = {}
    for preset, vrm1 in KEEP_SHAPES.items():
        if vrm1 in names:
            expressions[vrm1] = {"morphTargetBinds": [{"node": face_node, "index": names.index(vrm1), "weight": 1.0}],
                                 "isBinary": False, "overrideBlink": "none", "overrideLookAt": "none", "overrideMouth": "none"}

    src_mat = {p["name"]: p for p in src_v["materialProperties"]}
    src_gl = {m["name"]: m for m in src_doc["materials"]}
    tints = {"F00_000_HairBack_00_HAIR": HAIR, "F00_000_Hair_00_HAIR_01": HAIR,
             "F00_000_00_FaceBrow_00_FACE": BROW, "F00_000_00_FaceEyelash_00_FACE": LASH,
             "F00_000_00_FaceEyeline_00_FACE": LASH}
    for m in doc["materials"]:
        m.pop("extensions", None)
        pbr = m.setdefault("pbrMetallicRoughness", {})
        pbr["metallicFactor"] = 0.0
        pbr["roughnessFactor"] = 1.0
        if m["name"] in tints:
            pbr["baseColorFactor"] = [*linear(tints[m["name"]]), 1.0]
        g = src_gl.get(m["name"])
        if g:
            m["alphaMode"] = g.get("alphaMode", "OPAQUE")
            if m["alphaMode"] == "MASK":
                m["alphaCutoff"] = 0.5
            else:
                m.pop("alphaCutoff", None)
            m["doubleSided"] = bool(g.get("doubleSided", False))
        else:
            m["alphaMode"] = "OPAQUE"
            m.pop("alphaCutoff", None)
        props = src_mat.get(m["name"], {"name": m["name"]})
        ext = mtoon(props)
        tex = pbr.get("baseColorTexture")
        if tex:
            ext["shadeMultiplyTexture"] = {"index": tex["index"]}
        base = pbr.get("baseColorFactor", [1, 1, 1, 1])
        ext["shadeColorFactor"] = [round(c * b, 5) for c, b in zip(ext["shadeColorFactor"], base[:3])]
        if m["alphaMode"] == "BLEND":
            ext["renderQueueOffsetNumber"] = 1 if "Highlight" in m["name"] else 0
        m["extensions"] = {"VRMC_materials_mtoon": ext}

    doc["extensions"] = {"VRMC_vrm": {
        "specVersion": "1.0",
        "meta": {
            "name": "The caller (restyled VRoid AvatarSample D)",
            "version": "1",
            "authors": ["VRoid Project (AvatarSample D, CC0)", "restyled by duplex-world-3D"],
            "copyrightInformation": "AvatarSample D by the VRoid Project, released under CC0 1.0",
            "licenseUrl": "https://vrm.dev/licenses/1.0/",
            "otherLicenseUrl": "https://creativecommons.org/publicdomain/zero/1.0/",
            "avatarPermission": "everyone",
            "allowExcessivelyViolentUsage": True, "allowExcessivelySexualUsage": False,
            "commercialUsage": "corporation", "allowPoliticalOrReligiousUsage": True,
            "allowAntisocialOrHateUsage": False, "creditNotation": "unnecessary",
            "allowRedistribution": True, "modification": "allowModificationRedistribution",
        },
        "humanoid": {"humanBones": human},
        "expressions": {"preset": expressions},
    }}
    used = set(doc.get("extensionsUsed", [])) - {"KHR_materials_emissive_strength", "KHR_materials_specular", "KHR_materials_ior"}
    doc["extensionsUsed"] = sorted(used | {"VRMC_vrm", "VRMC_materials_mtoon"})
    doc["asset"]["generator"] = "duplex-world-3D blender/people/group_caller.py"
    write_glb(path, doc, binary)
    return len(human), sorted(expressions)


# the build ---------------------------------------------------------------------------------

def build(ctx):
    out = Path(ctx.out)
    out.mkdir(parents=True, exist_ok=True)
    folder, zname, member = AVATAR_ZIP
    with zipfile.ZipFile(ctx.src / folder / zname) as z:
        vrm_bytes = z.read(member)
    src_doc, _ = read_glb(vrm_bytes)

    moves = strip_moves(ctx.src / MOVES[0] / MOVES[1], out / "caller-moves.glb")

    tmp = Path(tempfile.mkdtemp(prefix="caller_"))
    (tmp / "avatar.glb").write_bytes(vrm_bytes)
    bpy.ops.import_scene.gltf(filepath=str(tmp / "avatar.glb"))

    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    for o in list(bpy.data.objects):
        if o.type in ("EMPTY",) or (o.type == "MESH" and o.parent is None):
            bpy.data.objects.remove(o)
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    body = next(o for o in meshes if o.name.startswith("Body"))
    face = next(o for o in meshes if o.name.startswith("Face"))

    # face shapes: keep blink and aa only
    names = src_doc["meshes"][0]["extras"]["targetNames"] if "extras" in src_doc["meshes"][0] else None
    groups = {g["presetName"]: g for g in src_doc["extensions"]["VRM"]["blendShapeMaster"]["blendShapeGroups"]}
    keep = {f"target_{groups[p]['binds'][0]['index']}": n for p, n in KEEP_SHAPES.items()}
    face.active_shape_key_index = 0
    for kb in list(face.data.shape_keys.key_blocks)[1:]:
        if kb.name in keep:
            kb.name = keep[kb.name]
        else:
            face.shape_key_remove(kb)
    del names

    dropped = sum(drop_faces(o, DROP) for o in meshes)

    # where the joints are (source axes: Blender z up, the avatar faces +y)
    bone = lambda n: arm.matrix_world @ arm.data.bones[n].head_local
    hips_z = bone("J_Bip_C_Hips").z
    waist_z = hips_z + 0.06
    eye = bone("J_Adj_L_FaceEye")
    masculine_body(body, hips_z, bone("J_Bip_C_Neck").z, waist_z)
    hair = next(o for o in meshes if o.name.startswith("Hair"))
    short_hair(hair, crown_z=eye.z + 0.005, brow_z=eye.z + 0.03, head_y=bone("J_Bip_C_Head").y)
    wrist_x = abs(bone("J_Bip_L_Hand").x) - 0.012
    shoulder_x = abs(bone("J_Bip_L_UpperArm").x) + 0.03
    n_jeans, n_sleeves = dress_body(body, waist_z, wrist_x, shoulder_x)

    # the build: smaller head, flatter chest, broader shoulders
    pb = arm.pose.bones
    pb["J_Bip_C_Head"].scale = (HEAD_SCALE,) * 3
    for side in ("L", "R"):
        bust = f"J_Sec_{side}_Bust1"
        if bust in pb:
            pb[bust].scale = (BUST_SCALE,) * 3
        ua = pb[f"J_Bip_{side}_UpperArm"]
        sign = 1 if bone(f"J_Bip_{side}_UpperArm").x > 0 else -1
        ua.matrix = Matrix.Translation((sign * SHOULDER_OUT, 0, 0)) @ ua.matrix
        bpy.context.view_layer.update()
    bake_pose(arm, meshes)

    # face +z in glTF (VRM 1.0), and 1.78 m tall
    lo, hi = bounds(meshes)
    k = HEIGHT / float(hi[2] - lo[2])
    arm.rotation_mode = "XYZ"  # the glTF importer leaves objects in quaternion mode
    arm.rotation_euler = (0, 0, math.pi)
    arm.scale = (k, k, k)
    arm.location = (0, 0, -lo[2] * k)
    bpy.ops.object.select_all(action="DESELECT")
    for o in [arm, *meshes]:
        o.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    lo, hi = bounds(meshes)

    # textures: recolour, then shrink
    imgs = {}
    for mat in bpy.data.materials:
        if mat.use_nodes:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image:
                    imgs[mat.name] = n.image
    restyle_tops(imgs["F00_001_01_Tops_01_CLOTH"])
    restyle_skin(imgs["F00_000_00_Face_00_SKIN"], soften_blush=True)
    restyle_skin(imgs["F00_001_01_Body_00_SKIN"])
    restyle_iris(imgs["F00_000_00_EyeIris_00_EYE"])
    thicken_brows(imgs["F00_000_00_FaceBrow_00_FACE"])
    for img in set(imgs.values()):
        shrink(img)
    alpha = {m["name"] for m in src_doc["materials"] if m.get("alphaMode", "OPAQUE") != "OPAQUE"}
    simple_materials(alpha)

    glb = out / "caller.vrm"
    bpy.ops.object.select_all(action="DESELECT")
    for o in [arm, *meshes]:
        o.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(tmp / "caller.glb"), export_format="GLB", use_selection=True,
        export_skins=True, export_morph=True, export_morph_normal=False, export_animations=False,
        export_materials="EXPORT", export_image_format="WEBP", export_image_quality=88,
        export_texcoords=True, export_normals=True, export_extras=False, export_yup=True,
    )
    glb.write_bytes((tmp / "caller.glb").read_bytes())
    n_bones, exprs = to_vrm(glb, src_doc, None)
    tris = sum(len(p.vertices) - 2 for o in meshes for p in o.data.polygons)
    return [
        f"caller.vrm height={hi[2] - lo[2]:.3f}m triangles={tris} dropped_faces={dropped} jeans={n_jeans} "
        f"sleeves={n_sleeves} humanoid_bones={n_bones} expressions={','.join(exprs)} bytes={glb.stat().st_size}",
        f"caller-moves.glb clips={moves[0]} bytes={(out / 'caller-moves.glb').stat().st_size}",
    ]
