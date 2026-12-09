# plug motion props: the robot hand open and pinching, its long arm, the plug, a cord segment and the fixed part of the bedside lamp's cord, as AI2-THOR assets
"""Run with Blender (5.x), CPU:

 nice -n 10 blender -b --factory-startup -P scripts/pointer/plug_props_blender.py -- --out data/pointer/plug_props

What it makes, in plain words: everything the user's robot hand needs to pick the bedside lamp's plug up from the
floor and push it into the wall socket, each one THOR asset:

- ``plug_hand_open``: the robot hand of the pointer (same parts, same colours, ``robot_hand_blender.py``), fingers
 relaxed and apart, thumb out; no forearm, the wrist joint and its lavender ring only.
- ``plug_hand_pinch``: the same hand, index finger and thumb closed on a point under the fingers (the grip).
 Both hands share one frame: origin at the grip point (where the plug's top is held), +z the fingers' direction,
 +y the back of the hand, +x toward the little finger. The wrist joint's centre in that frame is in the meta.
- ``plug_arm``: the pointing hand's forearm (same radii and bands), 0.9 m, origin at the wrist joint, running along -z
 (aimed from the wrist back at her shoulder every frame; review: no 2 m pole).
- ``plug_plug``: the lamp's plug, the same shape as the plug of the asset agent's baked cords (``blender_build.py``
 ``plug_parts``, scale 1.2): body centred at the origin, prongs along +z, +y up.
- ``plug_cord_common``: the lamp's cord from the lamp base over the nightstand and down to the floor (the part that
 never moves, ``bedroom_spec._COMMON``), in world coordinates minus its pivot (the last point A, on the floor).
- ``plug_tail_00`` to ``plug_tail_35``: the rest of the cord, from A to the plug's back, one shape per step of the
 moving plug (``plug_motion.cord_points`` at ``tail_time(k)``), pivot A.

Written to ``--out``: ``<name>.json`` (the asset dict, objathor field names, as ``robot_hand_{R,L}.json``),
``plug_props_albedo.png`` (the colour atlas), ``plug_props_meta.json`` (frames, the wrist and grip points, sizes).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location("robot_hand_blender_lib", HERE / "robot_hand_blender.py")
RH = importlib.util.module_from_spec(spec)
sys.argv_saved = list(sys.argv)
spec.loader.exec_module(RH)  # its main runs only as __main__
sys.path.insert(0, str(ROOT / "src"))
from assets import bedroom_spec as S  # noqa: E402
from pointer import plug_motion as PM  # noqa: E402

CM = RH.CM
# the hand's colours plus the plug's and the cord's (blender_build.py WHITE_PLASTIC, BRASS, CORD_WHITE, in 0..255)
RH.COLOURS = dict(RH.COLOURS, plug=(240, 240, 237), brass=(204, 163, 71), cord=(230, 227, 219))
RH.NAMES = list(RH.COLOURS)
PLUG_S = 1.2
BW, BD, BH = 0.030 * PLUG_S, 0.026 * PLUG_S, 0.036 * PLUG_S  # plug body width (x), depth (along the prongs), height
CORD_R = 0.0035


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    return ap.parse_args(argv)


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    RH.PARTS.clear()


def two_bone(a: Vector, t: Vector, l1: float, l2: float, bend: Vector) -> Vector:
    """The middle joint of a two-bone chain from a to t (lengths l1, l2), bent toward ``bend``."""
    d = (t - a)
    n = d.length
    n = min(n, l1 + l2 - 1e-4)
    x = (l1 * l1 - l2 * l2 + n * n) / (2 * n)
    h = math.sqrt(max(0.0, l1 * l1 - x * x))
    u = d.normalized()
    side = (bend - u * bend.dot(u)).normalized()
    return a + u * x + side * h


def hand(variant: str) -> tuple:
    """The palm, knuckles and fingers of robot_hand_blender.build with the fingers posed for ``variant`` (open or
 pinch), no forearm. Returns (grip point, wrist joint centre) in the Blender hand frame."""
    W, T = 2.15 * CM, 1.95 * CM
    RH.rbox((0.0, -4.7 * CM, -0.15 * CM), (8.4 * CM, 9.0 * CM, 2.8 * CM), "joint", bevel=1.0 * CM)
    RH.rbox((0.0, -4.9 * CM, 1.0 * CM), (8.6 * CM, 8.2 * CM, 1.4 * CM), "shell", bevel=0.65 * CM)
    RH.rbox((0.0, -5.6 * CM, 1.72 * CM), (6.4 * CM, 5.2 * CM, 0.3 * CM), "shell", bevel=0.14 * CM)
    RH.sphere((2.3 * CM, -7.7 * CM, 1.78 * CM), 0.42 * CM, "accent")
    xs = (-3.1 * CM, -1.0 * CM, 1.05 * CM, 3.0 * CM)
    ys = (0.2 * CM, 0.35 * CM, 0.05 * CM, -0.6 * CM)
    RH.cyl((-4.2 * CM, 0.0, 0.2 * CM), (4.1 * CM, -0.7 * CM, 0.2 * CM), 1.15 * CM, 1.15 * CM, "joint")
    for x, y in zip(xs, ys):
        RH.rbox((x, y - 0.9 * CM, 0.95 * CM), (1.9 * CM, 1.9 * CM, 1.0 * CM), "shell_dark", bevel=0.45 * CM)
    if variant == "pinch":
        idx_b, mid_b, rest_b = (22, 48, 30), (70, 80, 50), (80, 88, 55)
    else:
        idx_b, mid_b, rest_b = (8, 14, 8), (14, 20, 12), (18, 24, 14)
    tip = RH.finger(Vector((xs[0], ys[0], 0.25 * CM)), (5.0 * CM, 3.2 * CM, 2.6 * CM), idx_b, W, T)
    RH.finger(Vector((xs[1], ys[1], 0.2 * CM)), (4.6 * CM, 2.9 * CM, 2.4 * CM), mid_b, W, T)
    RH.finger(Vector((xs[2], ys[2], 0.2 * CM)), (4.3 * CM, 2.7 * CM, 2.3 * CM), rest_b, W * 0.97, T * 0.97, splay_deg=-3)
    RH.finger(Vector((xs[3], ys[3], 0.15 * CM)), (3.6 * CM, 2.2 * CM, 2.0 * CM), rest_b, W * 0.9, T * 0.9, splay_deg=-6)
    # the grip point: just behind and under the index fingertip of the pinch (the same point for both variants, so the
    # switch from open to pinch keeps the plug where it is)
    grip = Vector((-3.4 * CM, 5.0 * CM, -6.2 * CM))
    tb = Vector((-3.8 * CM, -6.6 * CM, -0.9 * CM))
    RH.sphere(tb, 1.35 * CM, "joint")
    m1 = Vector((-5.4 * CM, -2.6 * CM, -1.8 * CM))
    RH.cyl(tb, m1, 1.3 * CM, 1.15 * CM, "shell")
    RH.sphere(m1, 1.05 * CM, "joint")
    # thumb tip target: pinch, against the grip point from behind; open, out to the side and forward
    tt = grip + Vector((-0.4 * CM, -1.6 * CM, 0.2 * CM)) if variant == "pinch" else Vector((-8.2 * CM, 3.0 * CM, -3.2 * CM))
    l1, l2 = 4.6 * CM, 3.8 * CM
    m2 = two_bone(m1, tt, l1, l2, Vector((-1.0, 0.0, -0.4)))
    for a, b, wd, r in ((m1, m2, 1.08, 0.92), (m2, tt, 1.02, 0.85)):
        d = (b - a)
        RH.rbox((a + b) / 2, (W * wd, d.length - 0.3 * CM, T), "shell", bevel=0.4 * W,
                rot=Vector((0, 1, 0)).rotation_difference(d.normalized()).to_matrix())
        RH.sphere(b, r * CM, "joint" if b is m2 else "shell")
    # the wrist: graphite joint, lavender ring, a short stub of the forearm (the arm object continues it)
    RH.cyl((0.0, -9.0 * CM, -0.15 * CM), (0.0, -11.8 * CM, -0.2 * CM), 2.35 * CM, 2.25 * CM, "joint", squash=(1.4, 0.9))
    RH.cyl((0.0, -10.1 * CM, -0.17 * CM), (0.0, -10.8 * CM, -0.17 * CM), 2.5 * CM, 2.5 * CM, "accent", squash=(1.4, 0.92))
    wrist = Vector((0.0, -11.2 * CM, -0.2 * CM))
    del tip
    return grip, wrist


def arm():
    """The forearm of the pointing hand (robot_hand_blender.build: the same radii, bands and colours), 0.9 m along
 Blender -Y from the origin (the wrist joint); aimed at her shoulder every frame, its far end goes behind her eye."""
    RH.cyl((0.0, -0.4 * CM, 0.0), (0.0, -18.8 * CM, -0.2 * CM), 2.4 * CM, 2.9 * CM, "shell", squash=(1.25, 1.0), bevel=0.25 * CM)
    RH.cyl((0.0, -18.4 * CM, -0.2 * CM), (0.0, -20.0 * CM, -0.22 * CM), 2.7 * CM, 2.7 * CM, "metal", squash=(1.25, 1.0))
    RH.cyl((0.0, -19.8 * CM, -0.22 * CM), (0.0, -90.0 * CM, -0.6 * CM), 2.95 * CM, 3.6 * CM, "shell_dark", squash=(1.25, 1.0), bevel=0.25 * CM)


def plug():
    """The plug of blender_build.plug_parts (scale 1.2) in its own frame: body centred, prongs along Blender +Y, up +Z."""
    RH.rbox((0, 0, 0), (BW, BD, BH), "plug", bevel=0.005 * PLUG_S)
    RH.cyl((0, -BD / 2 + 0.002, 0), (0, -BD / 2 - 0.018 * PLUG_S, 0), 0.0055 * PLUG_S, 0.0042 * PLUG_S, "plug", verts=16)
    for dx in (-0.0065 * PLUG_S, 0.0065 * PLUG_S):
        RH.rbox((dx, BD / 2 + 0.008 * PLUG_S, 0), (0.0016 * PLUG_S, 0.016 * PLUG_S, (0.0065 if dx > 0 else 0.0055) * PLUG_S), "brass",
                bevel=0.0003)
    return BD / 2 + 0.017 * PLUG_S  # the cord leaves this far behind the centre


def chaikin(pts, rounds=3):
    for _ in range(rounds):
        out = [pts[0]]
        for p, q in zip(pts, pts[1:]):
            out += [[0.75 * p[i] + 0.25 * q[i] for i in range(3)], [0.25 * p[i] + 0.75 * q[i] for i in range(3)]]
        out.append(pts[-1])
        pts = out
    return pts


def tube(pts_blender, colour="cord"):
    """A cord along ``pts`` (Blender coordinates): a poly spline with a round bevel (as blender_build.tube), smooth."""
    cu = bpy.data.curves.new("cord", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = CORD_R
    cu.bevel_resolution = 3
    cu.use_fill_caps = True
    sp = cu.splines.new("POLY")
    sp.points.add(len(pts_blender) - 1)
    for p, q in zip(sp.points, pts_blender):
        p.co = (q[0], q[1], q[2], 1.0)
    sp.use_smooth = True
    ob = bpy.data.objects.new("cord", cu)
    bpy.context.scene.collection.objects.link(ob)
    RH._finish(ob, colour)
    return ob


def cord_common():
    """The fixed part of the bedside lamp's cord (bedroom_spec._COMMON), as blender_build.build_lamp_cord draws it
 (chaikin 3, radius 3.5 mm), pivot at its last point A (on the floor). Returns the pivot (THOR xyz)."""
    piv = S._COMMON[-1]
    tube(chaikin([[p[0] - piv[0], p[2] - piv[2], p[1] - piv[1]] for p in S._COMMON], 3))
    return piv


def cord_tail(k: int):
    """Cord shape k of the moving plug (pointer.plug_motion.cord_points at tail_time(k)), from A to the plug's
 back, pivot A."""
    piv = S._COMMON[-1]
    pts = PM.cord_points(PM.tail_time(k))
    tube([[p[0] - piv[0], p[2] - piv[2], p[1] - piv[1]] for p in pts])
    return piv


def export(out: Path, name: str, origin: Vector, atlas: Path, collider_at=(0.0, 0.0, 0.0)) -> dict:
    verts, norms, uvs, tris = RH.bake(origin)
    asset = RH.thor_asset(name, verts, norms, uvs, tris, str(atlas), False)
    b = asset.pop("_bounds")
    h = 0.004  # one tiny box collider (the props are kinematic and teleported; they must never push anything)
    cx, cy, cz = collider_at
    asset["colliders"] = [{"vertices": [{"x": cx + dx * h, "y": cy + dy * h, "z": cz + dz * h} for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)],
                           "triangles": asset["colliders"][0]["triangles"]}]
    asset["visibilityPoints"] = [{"x": cx, "y": cy, "z": cz}]
    (out / f"{name}.json").write_text(json.dumps(asset, separators=(",", ":")))
    return {"bounds": b, "n_triangles": len(tris)}


def u3(v: Vector) -> list:  # Blender hand frame -> Unity frame
    return [round(v.x, 5), round(v.z, 5), round(v.y, 5)]


def main():
    a = args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    atlas = out / "plug_props_albedo.png"
    meta: dict = {"blender": bpy.app.version_string, "colours": RH.COLOURS}
    for variant in ("open", "pinch"):
        fresh()
        grip, wrist = hand(variant)
        meta[f"plug_hand_{variant}"] = dict(export(out, f"plug_hand_{variant}", grip, atlas), wrist=u3(wrist - grip),
                                           frame="origin at the grip point; +z the fingers; +y the back of the hand")
    fresh()
    arm()
    meta["plug_arm"] = dict(export(out, "plug_arm", Vector((0, 0, 0)), atlas), frame="origin at the wrist joint; the arm runs along -z")
    fresh()
    back = plug()
    meta["plug_plug"] = dict(export(out, "plug_plug", Vector((0, 0, 0)), atlas), back=round(back, 5), body=[BW, BD, BH],
                            frame="body centre; +z the prongs; +y up")
    fresh()
    piv = cord_common()
    meta["plug_cord_common"] = dict(export(out, "plug_cord_common", Vector((0, 0, 0)), atlas, collider_at=(0.0, 0.01, 0.0)), pivot=piv)
    meta["tails"] = {"k": PM.TAIL_K, "dt": PM.TAIL_DT, "pivot": piv}
    for k in range(PM.TAIL_K):
        fresh()
        cord_tail(k)
        export(out, f"plug_tail_{k:02d}", Vector((0, 0, 0)), atlas, collider_at=(0.0, 0.01, 0.0))
    fresh()
    RH.write_atlas(atlas)
    (out / "plug_props_meta.json").write_text(json.dumps(meta, indent=1))
    print("plug_props:", json.dumps({k: v.get("n_triangles") for k, v in meta.items() if isinstance(v, dict) and "n_triangles" in v}))


main()
