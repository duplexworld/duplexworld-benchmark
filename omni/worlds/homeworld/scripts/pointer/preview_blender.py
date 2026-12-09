# pointer robot_hand: a quick Blender look at the exported THOR asset, placed by src/pointer/hand.py
"""Run with Blender: places ``data/pointer/robot_hand/robot_hand_<side>.json`` (the very asset THOR loads, Unity frame)
in front of a glasses camera with ``hand.hand_camera`` for a few target pixels, and renders one Cycles picture each,
a red ball at the target. For tuning the look without an AI2-THOR slot; the real check is the THOR frame.

 blender -b --factory-startup -P scripts/pointer/preview_blender.py -- --out DIR [--targets 640,250;300,200] [--side R] [--s 1.0]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from pointer import hand as H  # noqa: E402

W, HH, VFOV = 1280, 720, 60.0


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--targets", default="640,260;330,220;900,300;520,420")
    ap.add_argument("--side", default="auto")
    ap.add_argument("--s", type=float, default=1.0)
    ap.add_argument("--depth", type=float, default=2.5)
    ap.add_argument("--samples", type=int, default=16)
    ap.add_argument("--res", type=float, default=0.5)
    return ap.parse_args(argv)


def mesh_from_asset(asset: dict, h: dict, name: str):
    """The asset's vertices (Unity hand frame) to camera space (x right, y up, z forward) by h's axes and tip, then to
 Blender (x, y, -z): the z flip is a reflection, so the winding is reversed here (the asset keeps Unity's clockwise winding; Blender
 wants counter-clockwise faces)."""
    X, Y, Z, T = h["x"], h["y"], h["z"], h["tip"]
    vs = []
    for p in asset["vertices"]:
        c = [T[i] + X[i] * p["x"] + Y[i] * p["y"] + Z[i] * p["z"] for i in range(3)]
        vs.append((c[0], c[1], -c[2]))
    tri = asset["triangles"]
    faces = [(tri[i], tri[i + 2], tri[i + 1]) for i in range(0, len(tri), 3)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(vs, [], faces)
    me.update()
    uvl = me.uv_layers.new()
    for poly in me.polygons:
        for li in poly.loop_indices:
            vi = me.loops[li].vertex_index
            uvl.data[li].uv = (asset["uvs"][vi]["x"], asset["uvs"][vi]["y"])
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    for poly in me.polygons:
        poly.use_smooth = True
    me.normals_split_custom_set_from_vertices([(X[0] * n["x"] + Y[0] * n["y"] + Z[0] * n["z"], X[1] * n["x"] + Y[1] * n["y"] + Z[1] * n["z"],
                                               -(X[2] * n["x"] + Y[2] * n["y"] + Z[2] * n["z"])) for n in asset["normals"]])
    mat = bpy.data.materials.new("atlas")
    mat.use_nodes = True
    nt = mat.node_tree
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(asset["albedoTexturePath"])
    tex.interpolation = "Closest"
    nt.links.new(tex.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    nt.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.45
    me.materials.append(mat)
    return ob


def main():
    a = args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    assets = {s: json.loads((ROOT / "data" / "pointer" / "robot_hand" / f"robot_hand_{s}.json").read_text()) for s in ("R", "L")}
    fy = (HH / 2) / math.tan(math.radians(VFOV / 2))
    for k, tok in enumerate(a.targets.split(";")):
        px, py = (float(v) for v in tok.split(","))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        sc = bpy.context.scene
        sc.render.engine = "CYCLES"
        sc.cycles.device = "CPU"
        sc.cycles.samples = a.samples
        sc.render.resolution_x, sc.render.resolution_y = int(W * a.res), int(HH * a.res)
        world = bpy.data.worlds.new("w")
        sc.world = world
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs[0].default_value = (0.75, 0.72, 0.68, 1)
        world.node_tree.nodes["Background"].inputs[1].default_value = 0.8
        bpy.ops.object.camera_add(location=(0, 0, 0), rotation=(0, 0, 0))
        cam = bpy.context.active_object
        cam.data.sensor_fit = "VERTICAL"
        cam.data.angle_y = math.radians(VFOV)
        cam.data.clip_start = 0.05
        sc.camera = cam
        tcam = ((px - W / 2) / fy * a.depth, -(py - HH / 2) / fy * a.depth, a.depth)
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.04, location=(tcam[0], tcam[1], -tcam[2]))
        red = bpy.data.materials.new("red")
        red.diffuse_color = (1, 0, 0, 1)
        bpy.context.active_object.data.materials.append(red)
        bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -a.depth - 0.3))
        bpy.ops.object.light_add(type="AREA", location=(0.5, 1.5, 0.5))
        bpy.context.active_object.data.energy = 150
        bpy.context.active_object.data.size = 2.0
        side = a.side if a.side != "auto" else H.side_of((px, py), None, W)
        h = H.hand_camera(tcam, a.s, side, W, HH, VFOV)
        mesh_from_asset(assets[side], h, "hand")
        sc.render.filepath = str(out / f"prev_{k}_{int(px)}_{int(py)}_{side}.png")
        bpy.ops.render.render(write_still=True)
        print("preview", sc.render.filepath, "tip_px", h["tip_px"])


main()
