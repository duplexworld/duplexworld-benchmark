# build the crowd's realistic people (public/models/crowd/crowd-people.glb) from CC0 MakeHuman data
# Copied from NYC World, commit 192c034, web/tools/build_people.py; unchanged. California keeps only its output (public/models/crowd/crowd-people.glb, byte for byte NYC World's) and the sources' licence and source notes (assets/src/people/); to rebuild, copy the CC0 source data named in those notes in first.
"""Pedestrian World's people: one consistent set of realistic, rigged, animated city people.

In plain words: MakeHuman's open (CC0) human body, clothes, hair and skin pictures are dressed into a dozen city
people, each given a light skeleton and the Universal Animation Library's (CC0) walks and idles, and written as one
glb file the browser draws the whole crowd (and the walker) from. Like a costume department with one tailor's
dummy: every person is the same well-made body, re-proportioned and dressed differently.

Everything here is our own code reading data files; no MakeHuman or MPFB program code is run or copied.

Inputs (all data, credited in web/assets/credits.json and CREDITS.md):
 assets/src/people/makehuman-core/ base.obj, the default skeleton (default.mhskel, default_weights.mhw) and the
 macro targets, from github.com/makehumancommunity/makehuman (CC0 assets)
 assets/src/people/makehuman-system-assets/ the subset used of makehuman_system_assets_cc0.zip (CC0): body
 proxies, skins, clothes, shoes, hair, eyebrows, eyes
 assets/src/people/quaternius-universal-animation-library/ the clips (CC0)

Output: public/models/crowd/crowd-people.glb (its own model category, "crowd", in assets/manifest.json), one skinned mesh per person (a single draw: every texture is packed
into one shared WebP atlas), a 21-bone skeleton whose rest rotations are all identity (only offsets), and per person
the clips walk, walkFormal, idle, talk retargeted onto that person's own proportions. Each person's node carries
extras: name, sex, height (m), stride per clip (m per cycle, so feet do not slide), region codes for the tint.

 PY=var/envs/tau2av/bin/python
 $PY -I web/tools/build_people.py # about 30 s
"""

import argparse
import gzip
import io
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "src" / "people"
CORE = SRC / "makehuman-core"
SYS = SRC / "makehuman-system-assets"
UAL = SRC / "quaternius-universal-animation-library" / "AnimationLibrary_Godot_Standard.glb"
OUT = ROOT / "public" / "models" / "crowd" / "crowd-people.glb"
MANIFEST = ROOT / "assets" / "manifest.json"
SOURCES = ["makehuman:base-mesh", "makehuman:system-assets", "quaternius:universal-animation-library"]

CELL, GUTTER, COLS = 512, 8, 8   # atlas: 512 px cells, 8 px of edge padding, 8 cells a row
FPS = 30

# region codes the browser tints by (0 keeps the texture: skin, eyes, eyebrows)
SKIN, TOP, BOTTOM, SHOES, HAIR = 0, 1, 2, 3, 4

# ---- the people -------------------------------------------------------------------------------------------------
# sex, age (0.5 young adult, 1.0 old), weight (0..1, 0.5 average), muscle (0..1), ethnic mix (african, asian,
# caucasian), skin, clothes, hair, shoes, eyebrows, eyes. Every clothes, hair and shoe set is MakeHuman's own CC0.
PEOPLE = [
    dict(name="m_young_light_casual", sex="m", age=0.5, weight=0.5, muscle=0.55, eth=(0.05, 0.05, 0.9),
         skin="young_caucasian_male", clothes=["male_casualsuit02"], hair="short02", shoes="shoes02",
         brows="eyebrow001", eyes="brown"),
    dict(name="m_young_dark_casual", sex="m", age=0.52, weight=0.45, muscle=0.6, eth=(0.9, 0.05, 0.05),
         skin="young_african_male", clothes=["male_casualsuit04"], hair="short04", shoes="shoes03",
         brows="eyebrow002", eyes="brown"),
    dict(name="m_mid_asian_suit", sex="m", age=0.68, weight=0.5, muscle=0.5, eth=(0.0, 0.9, 0.1),
         skin="middleage_asian_male", clothes=["male_elegantsuit01"], hair="short01", shoes="shoes01",
         brows="eyebrow003", eyes="brown"),
    dict(name="m_mid_light_work", sex="m", age=0.7, weight=0.72, muscle=0.5, eth=(0.05, 0.05, 0.9),
         skin="middleage_caucasian_male", clothes=["male_worksuit01"], hair="short03", shoes="shoes04",
         brows="eyebrow001", eyes="bluegreen"),
    dict(name="m_old_light_casual", sex="m", age=0.86, weight=0.55, muscle=0.4, eth=(0.0, 0.1, 0.9),
         skin="old_caucasian_male", clothes=["male_casualsuit05"], hair="short01", shoes="shoes05",
         brows="eyebrow004", eyes="grey"),
    dict(name="m_young_asian_casual", sex="m", age=0.5, weight=0.4, muscle=0.5, eth=(0.0, 0.95, 0.05),
         skin="young_asian_male", clothes=["male_casualsuit06"], hair="short02", shoes="shoes06",
         brows="eyebrow002", eyes="brown"),
    dict(name="m_mid_dark_casual", sex="m", age=0.66, weight=0.62, muscle=0.55, eth=(0.85, 0.0, 0.15),
         skin="middleage_african_male", clothes=["male_casualsuit03"], hair="short04", shoes="shoes02",
         brows="eyebrow001", eyes="brown"),
    dict(name="f_young_light_casual", sex="f", age=0.5, weight=0.45, muscle=0.5, eth=(0.05, 0.05, 0.9),
         skin="young_caucasian_female", clothes=["female_casualsuit01"], hair="ponytail01", shoes="shoes03",
         brows="eyebrow010", eyes="blue"),
    dict(name="f_young_dark_casual", sex="f", age=0.52, weight=0.5, muscle=0.5, eth=(0.9, 0.05, 0.05),
         skin="young_african_female", clothes=["female_casualsuit02"], hair="afro01", shoes="shoes06",
         brows="eyebrow011", eyes="brown"),
    dict(name="f_mid_asian_elegant", sex="f", age=0.68, weight=0.45, muscle=0.5, eth=(0.0, 0.9, 0.1),
         skin="middleage_asian_female", clothes=["female_elegantsuit01"], hair="bob02", shoes="shoes01",
         brows="eyebrow012", eyes="brown"),
    dict(name="f_young_light_sport", sex="f", age=0.5, weight=0.4, muscle=0.6, eth=(0.0, 0.1, 0.9),
         skin="young_caucasian_female", clothes=["female_sportsuit01"], hair="long01", shoes="shoes02",
         brows="eyebrow010", eyes="green"),
    dict(name="f_old_light_casual", sex="f", age=0.86, weight=0.6, muscle=0.4, eth=(0.0, 0.05, 0.95),
         skin="old_caucasian_female", clothes=["female_casualsuit01"], hair="bob01", shoes="shoes05",
         brows="eyebrow012", eyes="grey"),
    dict(name="f_mid_dark_casual", sex="f", age=0.66, weight=0.6, muscle=0.5, eth=(0.85, 0.05, 0.1),
         skin="middleage_african_female", clothes=["female_casualsuit02"], hair="braid01", shoes="shoes04",
         brows="eyebrow011", eyes="brownlight"),
]

# ---- the skeleton: 21 bones, as the animation library's, made from MakeHuman's default skeleton -----------------
# (ours, MakeHuman bones merged into it, head joint, the joint its direction points to, library bone)
BONES = [
    ("hips", ["root", "pelvis.L", "pelvis.R"], "spine04____head", None, "DEF-hips"),
    ("spine", ["spine05", "spine04"], "spine04____head", "spine02____head", "DEF-spine.001"),
    ("chest", ["spine03", "spine02", "breast.L", "breast.R"], "spine02____head", "spine01____head", "DEF-spine.002"),
    ("upperChest", ["spine01"], "spine01____head", "neck01____head", "DEF-spine.003"),
    ("neck", ["neck01", "neck02", "neck03"], "neck01____head", "head____head", "DEF-neck"),
    ("head", ["head", "*face"], "head____head", "head____tail", "DEF-head"),
]
for side, s in (("left", "L"), ("right", "R")):
    BONES += [
        (f"{side}Shoulder", [f"clavicle.{s}", f"shoulder01.{s}"], f"clavicle.{s}____head", f"upperarm01.{s}____head", f"DEF-shoulder.{s}"),
        (f"{side}UpperArm", [f"upperarm01.{s}", f"upperarm02.{s}"], f"upperarm01.{s}____head", f"lowerarm01.{s}____head", f"DEF-upper_arm.{s}"),
        (f"{side}LowerArm", [f"lowerarm01.{s}", f"lowerarm02.{s}"], f"lowerarm01.{s}____head", f"wrist.{s}____head", f"DEF-forearm.{s}"),
        (f"{side}Hand", [f"wrist.{s}", f"*hand.{s}"], f"wrist.{s}____head", f"finger3-1.{s}____head", f"DEF-hand.{s}"),
        (f"{side}UpperLeg", [f"upperleg01.{s}", f"upperleg02.{s}"], f"upperleg01.{s}____head", f"lowerleg01.{s}____head", f"DEF-thigh.{s}"),
        (f"{side}LowerLeg", [f"lowerleg01.{s}", f"lowerleg02.{s}"], f"lowerleg01.{s}____head", f"foot.{s}____head", f"DEF-shin.{s}"),
        (f"{side}Foot", [f"foot.{s}"], f"foot.{s}____head", f"toe3-1.{s}____head", f"DEF-foot.{s}"),
        (f"{side}Toes", [f"*toe.{s}"], f"toe3-1.{s}____head", f"toe3-3.{s}____tail", f"DEF-toe.{s}"),
    ]
PARENT = {"hips": None, "spine": "hips", "chest": "spine", "upperChest": "chest", "neck": "upperChest", "head": "neck"}
for side in ("left", "right"):
    PARENT.update({f"{side}Shoulder": "upperChest", f"{side}UpperArm": f"{side}Shoulder", f"{side}LowerArm": f"{side}UpperArm",
                   f"{side}Hand": f"{side}LowerArm", f"{side}UpperLeg": "hips", f"{side}LowerLeg": f"{side}UpperLeg",
                   f"{side}Foot": f"{side}LowerLeg", f"{side}Toes": f"{side}Foot"})
# limbs whose rest direction is turned onto the library's T pose before retargeting; the trunk is upright in both
ALIGN = {n for n, *_ in BONES if any(k in n for k in ("Shoulder", "Arm", "Hand", "Leg", "Foot", "Toes"))}
CLIPS = {"walk": "Walk_Loop", "walkFormal": "Walk_Formal_Loop"}
# The library's Idle_Loop is a ready stance (feet 40 cm apart, knees bent, elbows out) and its talking idle waves both
# arms; a city pavement wants people standing at ease. So the two idles are made here: "idle", standing relaxed
# (legs straight under the hips, arms hanging, a slow breath and sway), and "talk", the same with the right hand up at
# the ear or the face on a phone and the head bowed a little. Directions are the character's: x to their left, y up,
# z forward; the right side is the left mirrored.
STAND = {
    "UpperLeg": (0.03, -1, 0.0), "LowerLeg": (0.0, -1, -0.02),
    "UpperArm": (0.17, -1, -0.03), "LowerArm": (0.06, -1, 0.14), "Hand": (0.02, -1, 0.1),
}
PHONE = {"rightUpperArm": (-0.12, -1, 0.22), "rightLowerArm": (0.35, 0.75, 0.45), "rightHand": (0.1, 0.9, 0.3)}
IDLE_SECONDS, IDLE_FRAMES = 6.0, 91


# ---- small maths ------------------------------------------------------------------------------------------------
def qmul(a, b):
    aw, ax, ay, az = a[..., 3], a[..., 0], a[..., 1], a[..., 2]
    bw, bx, by, bz = b[..., 3], b[..., 0], b[..., 1], b[..., 2]
    return np.stack([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz], -1)


def qinv(q):
    return q * np.array([-1, -1, -1, 1.0])


def qrot(q, v):
    u = q[..., :3]
    t = 2 * np.cross(u, v)
    return v + q[..., 3:4] * t + np.cross(u, t)


def qarc(a, b):
    """The shortest rotation taking direction a onto direction b (x, y, z, w)."""
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    c = float(np.dot(a, b))
    if c < -0.99999:
        axis = np.cross(a, [1, 0, 0]) if abs(a[0]) < 0.9 else np.cross(a, [0, 1, 0])
        axis /= np.linalg.norm(axis)
        return np.array([*axis, 0.0])
    q = np.array([*np.cross(a, b), 1 + c])
    return q / np.linalg.norm(q)


def slerp(a, b, t):
    d = float(np.dot(a, b))
    if d < 0:
        b, d = -b, -d
    if d > 0.9995:
        q = a + (b - a) * t
        return q / np.linalg.norm(q)
    th = math.acos(d)
    return (math.sin((1 - t) * th) * a + math.sin(t * th) * b) / math.sin(th)


# ---- MakeHuman data ---------------------------------------------------------------------------------------------
def read_obj(path):
    vs, vts, faces = [], [], []
    for line in Path(path).read_text().splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "v":
            vs.append([float(x) for x in p[1:4]])
        elif p[0] == "vt":
            vts.append([float(x) for x in p[1:3]])
        elif p[0] == "f":
            idx = [tuple(int(k) - 1 if k else -1 for k in (c.split("/") + ["", ""])[:2]) for c in p[1:]]
            faces.append(idx)
    return np.array(vs), np.array(vts) if vts else np.zeros((0, 2)), faces


def read_target(path):
    rows = [l.split() for l in Path(path).read_text().splitlines() if l and l[0].isdigit()]
    idx = np.array([int(r[0]) for r in rows], dtype=np.int64)
    d = np.array([[float(x) for x in r[1:4]] for r in rows]).reshape(-1, 3)
    return idx, d


def read_fit(path):
    """A .proxy or .mhclo: the fitting refs, the scale refs, the deleted base vertices, the obj and material."""
    lines = Path(path).read_text().splitlines()
    out = {"refs": [], "scale": {}, "delete": set(), "obj": None, "material": None}
    mode = None
    for line in lines:
        if not line or line.startswith("#"):
            continue
        p = line.split()
        if p[0] in ("x_scale", "y_scale", "z_scale"):
            out["scale"][p[0][0]] = (int(p[1]), int(p[2]), float(p[3]))
        elif p[0] == "obj_file":
            out["obj"] = p[1]
        elif p[0] == "material":
            out["material"] = p[1]
        elif p[0] == "verts":
            mode = "verts"
        elif p[0] == "delete_verts":
            mode = "delete"
        elif p[0][0].isalpha():
            pass   # another keyword (vertexboneweights_file, ...) inside a section: the section goes on
        elif mode == "verts":
            if len(p) >= 9:
                out["refs"].append(([int(p[0]), int(p[1]), int(p[2])], [float(p[3]), float(p[4]), float(p[5])],
                                    [float(p[6]), float(p[7]), float(p[8])]))
            else:
                out["refs"].append(([int(p[0]), int(p[0]), int(p[0])], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0]))
        elif mode == "delete":
            i = 0
            while i < len(p):
                if i + 2 < len(p) and p[i + 1] == "-":
                    out["delete"].update(range(int(p[i]), int(p[i + 2]) + 1))
                    i += 3
                else:
                    out["delete"].add(int(p[i]))
                    i += 1
    return out


def fit(base, f):
    """Each fitted vertex: the weighted base vertices plus the offset, scaled by the body's own measures."""
    idx = np.array([r[0] for r in f["refs"]])
    w = np.array([r[1] for r in f["refs"]])
    off = np.array([r[2] for r in f["refs"]])
    sc = np.ones(3)
    for k, ax in (("x", 0), ("y", 1), ("z", 2)):
        if k in f["scale"]:
            a, b, den = f["scale"][k]
            sc[ax] = abs(base[a, ax] - base[b, ax]) / den
    return (base[idx] * w[..., None]).sum(1) + off * sc, idx, w


def material_texture(mhmat):
    for line in Path(mhmat).read_text().splitlines():
        if line.startswith("diffuseTexture"):
            return Path(mhmat).parent / line.split(None, 1)[1].strip()
    raise SystemExit(f"{mhmat}: no diffuse texture")


class Base:
    def __init__(self):
        self.v, _, _ = read_obj(CORE / "base.obj")
        self.targets = {}
        sk = json.loads((CORE / "default.mhskel").read_text())
        self.joints = sk["joints"]
        mh_bones = list(sk["bones"])
        w = json.loads((CORE / "default_weights.mhw").read_text())["weights"]
        # MakeHuman bone -> ours
        ours = {}
        for name, merged, *_ in BONES:
            for m in merged:
                if m == "*face":
                    face = ("jaw", "eye", "special", "oris", "levator", "temporalis", "oculi", "orbicularis", "risorius", "tongue")
                    for b in mh_bones:
                        if b.startswith(face):
                            ours[b] = name
                elif m.startswith("*hand."):
                    s = m[-1]
                    for b in mh_bones:
                        if (b.startswith("finger") or b.startswith("metacarpal")) and b.endswith("." + s):
                            ours[b] = name
                elif m.startswith("*toe."):
                    s = m[-1]
                    for b in mh_bones:
                        if b.startswith("toe") and b.endswith("." + s):
                            ours[b] = name
                else:
                    ours[m] = name
        missing = [b for b in mh_bones if b not in ours]
        if missing:
            raise SystemExit(f"MakeHuman bones not mapped: {missing}")
        names = [b[0] for b in BONES]
        W = np.zeros((len(self.v), len(names)), dtype=np.float32)
        for b, rows in w.items():
            j = names.index(ours[b])
            for vi, wt in rows:
                W[vi, j] += wt
        # vertices with no weight (helpers): the nearest weighted vertex's
        have = W.sum(1) > 1e-6
        lack = np.where(~have)[0]
        if len(lack):
            src = np.where(have)[0]
            for k0 in range(0, len(lack), 2048):
                chunk = lack[k0:k0 + 2048]
                d = ((self.v[chunk, None, :] - self.v[None, src, :]) ** 2).sum(-1)
                W[chunk] = W[src[d.argmin(1)]]
        self.W = W / W.sum(1, keepdims=True)

    def target(self, name):
        if name not in self.targets:
            self.targets[name] = read_target(CORE / "targets" / f"{name}.target")
        return self.targets[name]

    def shape(self, p):
        """The base mesh under the macro sliders: sex, age, weight, muscle and the ethnic mix."""
        v = self.v.copy()
        g = {"female": 1.0 if p["sex"] == "f" else 0.0, "male": 1.0 if p["sex"] == "m" else 0.0}
        old = (p["age"] - 0.5) / 0.5
        a = {"young": 1 - old, "old": old}

        def three(x, lo, mid, hi):
            return {lo: max(0.0, (0.5 - x) / 0.5), mid: 1 - abs(x - 0.5) / 0.5, hi: max(0.0, (x - 0.5) / 0.5)}

        wt = three(p["weight"], "minweight", "averageweight", "maxweight")
        mu = three(p["muscle"], "minmuscle", "averagemuscle", "maxmuscle")
        for gk, gw in g.items():
            for ak, aw in a.items():
                for mk, mw in mu.items():
                    for wk, ww in wt.items():
                        k = gw * aw * mw * ww
                        if k > 1e-4:
                            idx, d = self.target(f"universal-{gk}-{ak}-{mk}-{wk}")
                            v[idx] += k * d
                for ek, ew in zip(("african", "asian", "caucasian"), p["eth"]):
                    k = gw * aw * ew
                    if k > 1e-4:
                        idx, d = self.target(f"{ek}-{gk}-{ak}")
                        v[idx] += k * d
        return v

    def joint(self, v, name):
        return v[self.joints[name]].mean(0)


# ---- the animation library --------------------------------------------------------------------------------------
class Library:
    """The library's glb, sampled: every bone's global rotation and position at FPS, per clip."""

    def __init__(self, path):
        b = Path(path).read_bytes()
        n = struct.unpack("<I", b[12:16])[0]
        self.j = json.loads(b[20:20 + n])
        self.bin = b[20 + n + 8:]
        nodes = self.j["nodes"]
        self.parent = {}
        for i, nd in enumerate(nodes):
            for c in nd.get("children", []):
                self.parent[c] = i
        self.index = {nd.get("name"): i for i, nd in enumerate(nodes)}

    def acc(self, k):
        a = self.j["accessors"][k]
        bv = self.j["bufferViews"][a["bufferView"]]
        comps = {"SCALAR": 1, "VEC3": 3, "VEC4": 4, "MAT4": 16}[a["type"]]
        assert a["componentType"] == 5126
        off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        return np.frombuffer(self.bin, dtype=np.float32, count=a["count"] * comps, offset=off).reshape(a["count"], comps)

    def sample(self, clip_name):
        """(times, {bone: (rotations [T, 4], positions [T, 3])}) in world space."""
        clip = next(a for a in self.j["animations"] if a["name"] == clip_name)
        nodes = self.j["nodes"]
        tracks = {}
        dur = 0.0
        for ch in clip["channels"]:
            s = clip["samplers"][ch["sampler"]]
            t, v = self.acc(s["input"])[:, 0], self.acc(s["output"])
            tracks[(ch["target"]["node"], ch["target"]["path"])] = (t, v, s.get("interpolation", "LINEAR"))
            dur = max(dur, float(t[-1]))
        n = max(2, int(round(dur * FPS)) + 1)
        times = np.linspace(0, dur, n)

        def value(node, path, t):
            tr = tracks.get((node, path))
            nd = nodes[node]
            if tr is None:
                return np.array(nd.get(path, {"rotation": [0, 0, 0, 1], "translation": [0, 0, 0], "scale": [1, 1, 1]}[path]), float)
            ts, vs, interp = tr
            if t <= ts[0]:
                return vs[0].astype(float)
            if t >= ts[-1]:
                return vs[-1].astype(float)
            k = int(np.searchsorted(ts, t) - 1)
            f = (t - ts[k]) / (ts[k + 1] - ts[k])
            if interp == "STEP":
                return vs[k].astype(float)
            if path == "rotation":
                return slerp(vs[k].astype(float), vs[k + 1].astype(float), f)
            return vs[k] * (1 - f) + vs[k + 1] * f

        out = {}
        cache = {}

        def glob(node, t):
            key = (node, t)
            if key in cache:
                return cache[key]
            r, p, s = value(node, "rotation", t), value(node, "translation", t), value(node, "scale", t)
            if node in self.parent:
                pr, pp, ps = glob(self.parent[node], t)
                res = (qmul(pr, r), pp + qrot(pr, p * ps), ps * s)
            else:
                res = (r, p, s)
            cache[key] = res
            return res

        for _, _, _, _, lib in BONES:
            k = self.index[lib]
            rs, ps = [], []
            for t in times:
                r, p, _ = glob(k, float(t))
                rs.append(r)
                ps.append(p)
            out[lib] = (np.array(rs), np.array(ps))
        return times, out


# ---- one person -------------------------------------------------------------------------------------------------
def build_person(base, lib, tpose, clips, spec, atlas):
    v = base.shape(spec)                      # decimetres, y up, facing +z
    S = 0.1                                   # to metres
    parts = []
    proxy = SYS / "proxymeshes" / ("male1591" if spec["sex"] == "m" else "female1605")
    deleted = set()
    wear = []
    for c in spec["clothes"] + [spec["shoes"]]:
        f = read_fit(SYS / "clothes" / c / f"{c}.mhclo")
        deleted |= f["delete"]
        wear.append((c, f, SYS / "clothes" / c))
    # the body, less what the clothes cover
    f = read_fit(next(proxy.glob("*.proxy")))
    pos, idx, w = fit(v, f)
    ov, ovt, faces = read_obj(proxy / f["obj"])
    primary = idx[np.arange(len(idx)), w.argmax(1)]
    hidden = np.array([p in deleted for p in primary])
    faces = [fc for fc in faces if not all(hidden[k[0]] for k in fc)]
    skin = material_texture(SYS / "skins" / spec["skin"] / f"{spec['skin']}.mhmat")
    parts.append(("body", pos, idx, w, ovt, faces, skin, SKIN))
    # eyes, eyebrows, hair
    f = read_fit(SYS / "eyes" / "low-poly" / "low-poly.mhclo")
    pos, idx, w = fit(v, f)
    _, ovt, faces = read_obj(SYS / "eyes" / "low-poly" / f["obj"])
    parts.append(("eyes", pos, idx, w, ovt, faces, material_texture(SYS / "eyes" / "materials" / f"{spec['eyes']}.mhmat"), SKIN))
    for kind, name, region in (("eyebrows", spec["brows"], SKIN), ("hair", spec["hair"], HAIR)):
        d = SYS / kind / name
        f = read_fit(d / f"{name}.mhclo")
        pos, idx, w = fit(v, f)
        _, ovt, faces = read_obj(d / f["obj"])
        parts.append((kind, pos, idx, w, ovt, faces, material_texture(d / (f["material"] or f"{name}.mhmat")), region))
    for c, f, d in wear:
        pos, idx, w = fit(v, f)
        _, ovt, faces = read_obj(d / f["obj"])
        parts.append((c, pos, idx, w, ovt, faces, material_texture(d / (f["material"] or f"{c}.mhmat")),
                      SHOES if c.startswith("shoes") else None))

    # the skeleton, from the shaped body
    heads = {n: base.joint(v, h) * S for n, _, h, *_ in BONES}
    tails = {n: (base.joint(v, t) * S if t else heads[n] + np.array([0, 0.1, 0])) for n, _, _, t, _ in BONES}
    ground = min(p[1][:, 1].min() for p in parts if p[0].startswith("shoes")) * S
    for n in heads:
        heads[n][1] -= ground
        tails[n][1] -= ground
    waist = heads["hips"][1] + 0.03

    # one mesh: positions, normals, uvs into the atlas, skin weights, regions
    P, N, UV, J, WT, R, I = [], [], [], [], [], [], []
    count = 0
    for name, pos, idx, w, ovt, faces, tex, region in parts:
        pos = pos * S - np.array([0, ground, 0])
        weights = (base.W[idx] * w[..., None]).sum(1)
        # normals on the position mesh
        nrm = np.zeros_like(pos)
        tris = []
        for fc in faces:
            for k in range(1, len(fc) - 1):
                tris.append((fc[0], fc[k], fc[k + 1]))
        for a, b, c in tris:
            n = np.cross(pos[b[0]] - pos[a[0]], pos[c[0]] - pos[a[0]])
            for q in (a, b, c):
                nrm[q[0]] += n
        nrm /= np.maximum(1e-9, np.linalg.norm(nrm, axis=1, keepdims=True))
        cell = atlas.cell(tex)
        # a garment's pieces (its connected parts: a shirt, the trousers) each tinted as a top or a bottom by where
        # the piece's middle is, so a shirt hanging over the hips stays one colour
        piece = None
        if region is None:
            parent = list(range(len(pos)))

            def root(i):
                while parent[i] != i:
                    parent[i] = parent[parent[i]]
                    i = parent[i]
                return i
            for a, b, c in tris:
                ra = root(a[0])
                for q in (b, c):
                    rq = root(q[0])
                    if rq != ra:
                        parent[rq] = ra
            roots = np.array([root(i) for i in range(len(pos))])
            piece = {}
            for r in np.unique(roots):
                piece[r] = BOTTOM if pos[roots == r][:, 1].mean() < waist else TOP
            piece = {i: piece[roots[i]] for i in range(len(pos))}
        seen = {}
        for a, b, c in tris:
            for q in (a, b, c):
                if q not in seen:
                    seen[q] = count
                    count += 1
                    p = pos[q[0]]
                    P.append(p)
                    N.append(nrm[q[0]])
                    u, vv = ovt[q[1]] if q[1] >= 0 and len(ovt) else (0.5, 0.5)
                    UV.append(atlas.uv(cell, u, vv))
                    top = np.argsort(-weights[q[0]])[:4]
                    ww = weights[q[0]][top]
                    J.append(top)
                    WT.append(ww / max(1e-9, ww.sum()))
                    if region is None:
                        R.append(piece[q[0]])
                    else:
                        R.append(region)
            I.extend([seen[a], seen[b], seen[c]])
    mesh = dict(P=np.array(P, np.float32), N=np.array(N, np.float32), UV=np.array(UV, np.float32),
                J=np.array(J, np.uint8), W=np.array(WT, np.float32), R=np.array(R, np.float32),
                I=np.array(I, np.uint32))
    height = float(mesh["P"][:, 1].max())

    # retarget every clip onto these proportions
    names = [b[0] for b in BONES]
    lib_of = {b[0]: b[4] for b in BONES}
    # the T pose: each limb turned from its rest direction onto the library's T-pose direction
    wT = {}
    for n in names:
        if n in ALIGN:
            src_dir = qrot(tpose[lib_of[n]][0][0], np.array([0, 1.0, 0]))
            wT[n] = qarc(tails[n] - heads[n], src_dir)
        else:
            wT[n] = np.array([0, 0, 0, 1.0])
    src_hips_h = tpose["DEF-hips"][1][0][1]
    k_hips = heads["hips"][1] / src_hips_h
    anims = {}
    strides = {}
    for key, (times, data) in list(clips.items()) + [("idle", (None, None)), ("talk", (None, None))]:
        W = {}
        if data is not None:
            for n in names:
                rs = data[lib_of[n]][0]
                d = qmul(rs, qinv(tpose[lib_of[n]][0][0])[None])   # world-space change from the T pose
                W[n] = qmul(d, wT[n][None])
            hp = data["DEF-hips"][1] - tpose["DEF-hips"][1][0]
            hips = heads["hips"][None] + hp * k_hips
        else:
            times, W, hips = standing(key, names, heads, tails)
        L = {n: (W[n] if PARENT[n] is None else qmul(qinv(W[PARENT[n]]), W[n])) for n in names}
        # forward kinematics of the ankles, to stand the planted foot on the ground and to measure the stride
        gpos = {}
        for n in names:
            if PARENT[n] is None:
                gpos[n] = hips
            else:
                off = heads[n] - heads[PARENT[n]]
                gpos[n] = gpos[PARENT[n]] + qrot(W[PARENT[n]], np.broadcast_to(off, (len(times), 3)))
        toeL = gpos["leftToes"]
        toeR = gpos["rightToes"]
        ankL, ankR = gpos["leftFoot"], gpos["rightFoot"]
        low = np.minimum(np.minimum(ankL[:, 1], ankR[:, 1]), np.minimum(toeL[:, 1], toeR[:, 1]))
        rest_low = min(heads["leftFoot"][1], heads["leftToes"][1])
        lift = rest_low - np.percentile(low, 10)
        hips = hips + np.array([0, lift, 0])
        stride = 0.0
        if key.startswith("walk"):
            # the planted foot touches the ground at its lower point (the heel's ankle early in the step, the ball of
            # the foot late in it), and that point stays put on the ground while the body passes over it: its speed
            # back under the body, while it is on the ground, is the walking speed; times the clip's length, the
            # ground covered per cycle
            low = {s: np.where((gpos[f"{s}Foot"][:, 1] < gpos[f"{s}Toes"][:, 1])[:, None], gpos[f"{s}Foot"], gpos[f"{s}Toes"])
                   for s in ("left", "right")}
            planted = np.where(low["left"][:, 1] < low["right"][:, 1], 0, 1)
            pt = np.where((planted == 0)[:, None], low["left"], low["right"])
            floor = pt[:, 1].min()
            on = (pt[:, 1] < floor + 0.02)
            same = (planted[1:] == planted[:-1]) & on[1:] & on[:-1]
            v = -np.diff(pt[:, 2])[same] * FPS
            stride = float(np.median(v) * times[-1])
        strides[key] = round(stride, 4)
        anims[key] = (times, L, hips)
    return dict(name=spec["name"], sex=spec["sex"], mesh=mesh, heads=heads, height=round(height, 3),
                anims=anims, strides=strides)


def axis_angle(axis, ang):
    axis = np.asarray(axis, float)
    axis = axis / np.linalg.norm(axis)
    s = np.sin(np.asarray(ang) / 2)[..., None]
    return np.concatenate([axis * s, np.cos(np.asarray(ang) / 2)[..., None]], -1)


def standing(key, names, heads, tails):
    """The made idles: world rotations of every bone over IDLE_SECONDS, looping (see STAND)."""
    times = np.linspace(0, IDLE_SECONDS, IDLE_FRAMES)
    ph = 2 * np.pi * times / IDLE_SECONDS
    breath = np.sin(ph * 2)            # two breaths a loop
    sway = np.sin(ph)                  # one slow sway a loop
    W = {}
    for n in names:
        side = 1 if n.startswith("left") else -1 if n.startswith("right") else 0
        part = n[4:] if side == 1 else n[5:] if side == -1 else n
        want = PHONE.get(n) if key == "talk" else None
        if want is None and part in STAND:
            want = STAND[part]
        if want is not None:
            d = np.array(want, float) * np.array([side or 1, 1, 1])
            q = qarc(tails[n] - heads[n], d)
            # the arms hang and swing a hair with the breath and the sway
            if "Arm" in part and want is STAND.get(part):
                q = qmul(axis_angle([1, 0, 0], 0.025 * sway + 0.01 * breath), q[None].repeat(len(times), 0))
            W[n] = q[None].repeat(len(times), 0) if q.ndim == 1 else q
        elif n in ("spine", "chest", "upperChest"):
            W[n] = qmul(axis_angle([0, 0, 1], 0.012 * sway), axis_angle([1, 0, 0], 0.01 * breath - 0.01))
        elif n in ("neck", "head"):
            bow = 0.22 if key == "talk" else 0.04
            look = 0.06 * np.sin(ph + 1.3) if key == "idle" else 0.0 * ph
            W[n] = qmul(axis_angle([0, 1, 0], look), axis_angle([1, 0, 0], bow * (1.0 if n == "head" else 0.5) + 0 * ph))
        else:
            W[n] = np.array([0, 0, 0, 1.0])[None].repeat(len(times), 0)
    hips = heads["hips"][None] + np.stack([0.008 * sway, 0.003 * breath, 0 * ph], 1)
    W["hips"] = axis_angle([0, 0, 1], -0.01 * sway)
    # a child's world rotation follows its parent's where it was left as the parent's (feet, toes, shoulders)
    for n in names:
        if n.endswith(("Foot", "Toes")):
            W[n] = W["hips"]
        if n.endswith("Shoulder"):
            W[n] = W["upperChest"]
    return times, W, hips


class Atlas:
    def __init__(self):
        self.cells = {}

    def cell(self, path):
        path = str(path)
        if path not in self.cells:
            self.cells[path] = len(self.cells)
        return self.cells[path]

    def uv(self, cell, u, v):
        # the texture's own uv now (glTF's v runs down); placed in the atlas once its size is known (place)
        return [min(1, max(0, u)), 1 - min(1, max(0, v)), cell]

    def place(self, uvc):
        cell = uvc[:, 2].astype(int)
        inner = CELL - 2 * GUTTER
        x = (cell % COLS) * CELL + GUTTER + uvc[:, 0] * inner
        y = (cell // COLS) * CELL + GUTTER + uvc[:, 1] * inner
        return np.stack([x / self.width, y / self.height], 1).astype(np.float32)

    def layout(self):
        rows = math.ceil(len(self.cells) / COLS)
        self.width, self.height = COLS * CELL, rows * CELL

    def image(self):
        img = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        inner = CELL - 2 * GUTTER
        for path, k in self.cells.items():
            im = Image.open(path).convert("RGBA").resize((inner, inner), Image.LANCZOS)
            arr = np.array(im)
            # edge padding, so mip levels never pull in a neighbour
            arr = np.pad(arr, ((GUTTER, GUTTER), (GUTTER, GUTTER), (0, 0)), mode="edge")
            img.paste(Image.fromarray(arr), ((k % COLS) * CELL, (k // COLS) * CELL))
        return img


# ---- glb writer -------------------------------------------------------------------------------------------------
class Glb:
    def __init__(self):
        self.j = {"asset": {"version": "2.0", "generator": "Pedestrian World build_people.py"}, "scenes": [{"nodes": []}],
                  "scene": 0, "nodes": [], "meshes": [], "skins": [], "accessors": [], "bufferViews": [],
                  "buffers": [{"byteLength": 0}], "animations": [], "materials": [], "textures": [], "images": [],
                  "samplers": [], "extensionsUsed": ["EXT_texture_webp"], "extensionsRequired": ["EXT_texture_webp"]}
        self.bin = bytearray()

    def view(self, data, target=None):
        while len(self.bin) % 4:
            self.bin.append(0)
        bv = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            bv["target"] = target
        self.bin += data
        self.j["bufferViews"].append(bv)
        return len(self.j["bufferViews"]) - 1

    def acc(self, arr, kind, target=None, minmax=False):
        ctype = {np.float32: 5126, np.uint32: 5125, np.uint16: 5123, np.uint8: 5121}[arr.dtype.type]
        a = {"bufferView": self.view(arr.tobytes(), target), "componentType": ctype, "count": len(arr), "type": kind}
        if minmax:
            a["min"] = arr.min(0).tolist() if arr.ndim > 1 else [float(arr.min())]
            a["max"] = arr.max(0).tolist() if arr.ndim > 1 else [float(arr.max())]
        self.j["accessors"].append(a)
        return len(self.j["accessors"]) - 1

    def node(self, nd):
        self.j["nodes"].append(nd)
        return len(self.j["nodes"]) - 1

    def write(self, path):
        while len(self.bin) % 4:
            self.bin.append(0)
        self.j["buffers"][0]["byteLength"] = len(self.bin)
        js = json.dumps(self.j, separators=(",", ":")).encode()
        js += b" " * ((4 - len(js) % 4) % 4)
        total = 12 + 8 + len(js) + 8 + len(self.bin)
        out = struct.pack("<III", 0x46546C67, 2, total) + struct.pack("<II", len(js), 0x4E4F534A) + js
        out += struct.pack("<II", len(self.bin), 0x004E4942) + bytes(self.bin)
        Path(path).write_bytes(out)


def write_glb(people, atlas, path, quality):
    g = Glb()
    img = atlas.image()
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=quality, method=6)
    iv = g.view(buf.getvalue())
    g.j["images"].append({"bufferView": iv, "mimeType": "image/webp"})
    g.j["samplers"].append({"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071})
    g.j["textures"].append({"sampler": 0, "extensions": {"EXT_texture_webp": {"source": 0}}})
    g.j["materials"].append({"name": "people", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                             "metallicFactor": 0, "roughnessFactor": 0.9}, "alphaMode": "MASK", "alphaCutoff": 0.5,
                             "doubleSided": True})
    names = [b[0] for b in BONES]
    for p in people:
        m = p["mesh"]
        prim = {"attributes": {"POSITION": g.acc(m["P"], "VEC3", 34962, True), "NORMAL": g.acc(m["N"], "VEC3", 34962),
                               "TEXCOORD_0": g.acc(m["UV"], "VEC2", 34962), "JOINTS_0": g.acc(m["J"], "VEC4", 34962),
                               "WEIGHTS_0": g.acc(m["W"], "VEC4", 34962), "_REGION": g.acc(m["R"], "SCALAR", 34962)},
                "indices": g.acc(m["I"], "SCALAR", 34963), "material": 0}
        g.j["meshes"].append({"name": p["name"], "primitives": [prim]})
        mesh_i = len(g.j["meshes"]) - 1
        # bones: rest rotation identity, translation the offset from the parent's head
        bone_i = {}
        for n in names:
            par = PARENT[n]
            t = p["heads"][n] - (p["heads"][par] if par else 0)
            bone_i[n] = g.node({"name": n, "translation": [float(x) for x in t]})
        for n in names:
            kids = [bone_i[c] for c in names if PARENT[c] == n]
            if kids:
                g.j["nodes"][bone_i[n]]["children"] = kids
        ibm = np.zeros((len(names), 16), np.float32)
        for k, n in enumerate(names):
            mtx = np.eye(4, dtype=np.float32)
            mtx[:3, 3] = -p["heads"][n]
            ibm[k] = mtx.T.reshape(-1)
        g.j["skins"].append({"joints": [bone_i[n] for n in names], "skeleton": bone_i["hips"],
                             "inverseBindMatrices": g.acc(ibm, "MAT4")})
        skin_i = len(g.j["skins"]) - 1
        mesh_node = g.node({"name": f"{p['name']}:mesh", "mesh": mesh_i, "skin": skin_i})
        root = g.node({"name": p["name"], "children": [bone_i["hips"], mesh_node],
                       "extras": {"person": p["name"], "sex": p["sex"], "height": p["height"], "stride": p["strides"],
                                  # (the shoe's sole under the ankle and under the ball of the foot, at rest, metres: the
                                  # browser stands the planted foot's sole on the ground with these)
                                  "sole": {"ankle": round(float(p["heads"]["leftFoot"][1]), 4),
                                           "ball": round(float(p["heads"]["leftToes"][1]), 4)},
                                  "regions": {"skin": SKIN, "top": TOP, "bottom": BOTTOM, "shoes": SHOES, "hair": HAIR}}})
        g.j["scenes"][0]["nodes"].append(root)
        for key, (times, L, hips) in p["anims"].items():
            tin = g.acc(np.asarray(times, np.float32), "SCALAR", None, True)
            samplers, channels = [], []
            for n in names:
                q = L[n].astype(np.float32)
                # one hemisphere, so linear interpolation of neighbours never takes the long way
                for k in range(1, len(q)):
                    if np.dot(q[k], q[k - 1]) < 0:
                        q[k] = -q[k]
                samplers.append({"input": tin, "output": g.acc(np.ascontiguousarray(q), "VEC4"), "interpolation": "LINEAR"})
                channels.append({"sampler": len(samplers) - 1, "target": {"node": bone_i[n], "path": "rotation"}})
            samplers.append({"input": tin, "output": g.acc(hips.astype(np.float32), "VEC3"), "interpolation": "LINEAR"})
            channels.append({"sampler": len(samplers) - 1, "target": {"node": bone_i["hips"], "path": "translation"}})
            g.j["animations"].append({"name": f"{p['name']}:{key}", "samplers": samplers, "channels": channels})
    g.write(path)
    return img.size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--quality", type=int, default=88)
    a = ap.parse_args()
    base = Base()
    lib = Library(UAL)
    _, tdata = lib.sample("A_TPose")
    tpose = {k: (v[0][:1], v[1][:1]) for k, v in tdata.items()}
    clips = {k: lib.sample(v) for k, v in CLIPS.items()}
    atlas = Atlas()
    people = []
    for spec in PEOPLE:
        if a.only and spec["name"] not in a.only:
            continue
        p = build_person(base, lib, tpose, clips, spec, atlas)
        people.append(p)
        print(json.dumps({"person": p["name"], "height": p["height"], "verts": len(p["mesh"]["P"]),
                          "triangles": len(p["mesh"]["I"]) // 3, "stride": p["strides"]}))
    atlas.layout()
    # the uvs were written before the atlas size was known: place them now
    rows = math.ceil(len(atlas.cells) / COLS)
    for p in people:
        p["mesh"]["UV"] = atlas.place(p["mesh"]["UV"])
    size = write_glb(people, atlas, a.out, a.quality)
    if Path(a.out).resolve() == OUT.resolve() and not a.only:
        # the model category "crowd" in the asset manifest (tools/build_assets.py keeps it as it is)
        import hashlib
        import time
        h = hashlib.sha256()
        for p in sorted(q for q in (SRC / "makehuman-core").rglob("*") if q.is_file()) + \
                sorted(q for q in (SRC / "makehuman-system-assets").rglob("*") if q.is_file()) + [UAL, Path(__file__)]:
            h.update(str(p.relative_to(ROOT)).encode())
            h.update(p.read_bytes())
        man = json.loads(MANIFEST.read_text())
        man["categories"]["crowd"] = {"files": [str(OUT.relative_to(ROOT))], "sources": SOURCES, "inputs": h.hexdigest(),
                                      "built_by": "tools/build_people.py",
                                      "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        MANIFEST.write_text(json.dumps(man, indent=2) + "\n")
    print(json.dumps({"out": a.out, "bytes": Path(a.out).stat().st_size, "atlas": size, "textures": len(atlas.cells),
                      "rows": rows}))


if __name__ == "__main__":
    sys.exit(main())
