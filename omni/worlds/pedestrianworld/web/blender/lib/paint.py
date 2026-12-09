"""Shared Blender helpers: the palette, painted vertex colours, baked light and glTF export.

Every category script uses these so the whole world shares one palette and one light.
Light is baked once in Cycles (warm late-afternoon sun plus sky) into a colour attribute,
then softly banded for the painted look. The browser draws that colour with no lighting.
"""

import sys
from pathlib import Path

import bpy
from mathutils import Vector

# Ghibli late-afternoon palette, as linear RGB (Blender colour attributes are linear).
def srgb(hexstr):
    h = hexstr.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


PALETTE = {
    "grass": srgb("#86ab5c"),
    "grass_light": srgb("#b3c96f"),
    "grass_dark": srgb("#5f8a4a"),
    "paving": srgb("#dccbab"),
    "paving_dark": srgb("#c7b28e"),
    "soil": srgb("#7a5238"),
    "ochre": srgb("#c08a52"),
    "rust": srgb("#a8643f"),
    "clay": srgb("#8d5a44"),
    "shadow_rock": srgb("#5b4652"),
    "deep_rock": srgb("#3f3a4f"),
    "water": srgb("#9fd3e6"),
    "foam": srgb("#f4fbff"),
    # streets: warm violet-grey asphalt, cream road paint, honey kerb stone
    "asphalt": srgb("#7d7179"),
    "asphalt_dark": srgb("#6a5f6b"),
    "asphalt_light": srgb("#8c7f80"),
    "line": srgb("#f3e6c4"),
    "pavement": srgb("#e8d8b6"),
    "kerb": srgb("#f2e7cf"),
    "kerb_side": srgb("#a99376"),
    "warn_red": srgb("#d0553f"),
    "warn_cream": srgb("#f6eddc"),
    "warn_post": srgb("#4a4450"),
}

SUN_DIRECTION = Vector((-0.66, -0.32, 0.55)).normalized()  # from the south-west, low: late afternoon (Blender +y is north)
SUN_COLOUR = (1.0, 0.82, 0.62)
SKY_COLOUR = (0.55, 0.68, 0.95)


def args():
    """Arguments after the `--` on the Blender command line, as a dict of --key value."""
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    out = {}
    for i in range(0, len(argv) - 1, 2):
        out[argv[i].lstrip("-")] = argv[i + 1]
    return out


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mesh_object(name, verts, faces, colours):
    """Make an object from vertices, faces and one albedo colour per vertex."""
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    attr = me.color_attributes.new("albedo", "FLOAT_COLOR", "POINT")
    for i, c in enumerate(colours):
        attr.data[i].color = (*c, 1.0)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def _albedo_material():
    mat = bpy.data.materials.get("albedo_bake")
    if mat:
        return mat
    mat = bpy.data.materials.new("albedo_bake")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 1.0
    for key in ("Specular IOR Level", "Specular"):
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = 0.0
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "albedo"
    nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def _light_rig():
    scene = bpy.context.scene
    world = bpy.data.worlds.new("sky")
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (*SKY_COLOUR, 1.0)
    bg.inputs["Strength"].default_value = 0.55
    scene.world = world
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 3.2
    sun_data.color = SUN_COLOUR
    sun_data.angle = 0.12
    sun = bpy.data.objects.new("sun", sun_data)
    scene.collection.objects.link(sun)
    sun.rotation_euler = (-SUN_DIRECTION).to_track_quat("-Z", "Y").to_euler()
    return sun


def _use_gpu():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            devs = [d for d in prefs.devices if d.type == kind]
            if devs:
                for d in devs:
                    d.use = True
                scene.cycles.device = "GPU"
                return kind
        except Exception:
            continue
    scene.cycles.device = "CPU"
    return "CPU"


def bake_light(objects, samples=48, bands=5, band_mix=0.45):
    """Bake sun and sky light into a `baked` colour attribute, then band it softly."""
    device = _use_gpu()
    scene = bpy.context.scene
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    sun = _light_rig()
    mat = _albedo_material()
    for ob in objects:
        ob.data.materials.clear()
        ob.data.materials.append(mat)
        baked = ob.data.color_attributes.new("baked", "FLOAT_COLOR", "POINT")
        ob.data.color_attributes.active_color = baked
    bpy.ops.object.select_all(action="DESELECT")
    for ob in objects:
        ob.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    scene.render.bake.target = "VERTEX_COLORS"
    bpy.ops.object.bake(type="COMBINED", pass_filter={"DIRECT", "INDIRECT", "DIFFUSE"})

    # Painted look: pull the light level toward a few soft bands, keeping the albedo hue.
    for ob in objects:
        albedo = ob.data.color_attributes["albedo"].data
        baked = ob.data.color_attributes["baked"].data
        for a, b in zip(albedo, baked):
            la = max(1e-4, 0.2126 * a.color[0] + 0.7152 * a.color[1] + 0.0722 * a.color[2])
            lb = 0.2126 * b.color[0] + 0.7152 * b.color[1] + 0.0722 * b.color[2]
            light = lb / la
            banded = round(light * bands) / bands
            light = light * (1 - band_mix) + banded * band_mix
            light = 0.32 + 0.78 * min(light, 1.25)  # never fully black: shadows stay painterly
            warm = 1.0 + 0.06 * max(0.0, light - 1.0)
            b.color = (a.color[0] * light * warm, a.color[1] * light, a.color[2] * light / warm, 1.0)
        ob.data.color_attributes.remove(ob.data.color_attributes["albedo"])
        ob.data.color_attributes.active_color = ob.data.color_attributes["baked"]
        ob.data.color_attributes.render_color_index = 0
        ob.data.materials.clear()
    bpy.data.objects.remove(sun)
    return device


def export_glb(path, objects, extras=False):
    """Export objects as a GLB; extras=True keeps each object's custom properties (three.js userData)."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for ob in objects:
        ob.select_set(True)
    kwargs = dict(filepath=str(path), export_format="GLB", use_selection=True, export_apply=True,
                  export_materials="NONE", export_normals=False, export_texcoords=False,
                  export_extras=extras)
    try:
        bpy.ops.export_scene.gltf(**kwargs, export_vertex_color="ACTIVE")
    except TypeError:
        bpy.ops.export_scene.gltf(**kwargs, export_colors=True)
