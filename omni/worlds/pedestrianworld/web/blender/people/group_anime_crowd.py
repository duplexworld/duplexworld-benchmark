"""People group: the living crowd as light anime figures (ticket W09, replacing ticket 16's
Kenney Mini Characters).

Every figure comes from a CC0 VRoid base kept in assets/src/people: the old alpha samples
AvatarSample D, E, F and G and the Base_Male and HairSample_Male avatars from the same CC0
mirror (AvatarSample A, B and C are never used). anime_kit poses each one in a neutral stance
with the arms down, splits it into the crowd's parts (body, legs, arms and head, each with the
joint it swings about), decimates it to well under two thousand triangles and colours every
face from its texture, as a tint channel (skin, hair, top, bottom, shoes, accent) or a fixed
colour, with the anime eyes redrawn as small shapes. One figure takes many outfits and hair
colours from per-person tints, exactly like the old crowd.

Every figure also carries the crowd's accessories (bag, backpack, umbrella, coffee cup, phone,
cane), hidden unless a person's accessory mask shows them, and the Kenney Cube Pets dog (CC0)
walks with the dog walkers.

Writes pedestrians.glb: one mesh per model (custom property model), each vertex carrying _tag
(part, channel, accessory) and _pivot (the joint it swings about, glTF axes), as before.
"""

import json

import anime_kit
import crowd_kit
import paint
from anime_kit import ACCENT, BOTTOM, FIXED, TOP

SPACING = 3.0  # models sit apart while baking so they do not shade each other
DOG_SRC = "kenney-cube-pets"

SOURCES = {
    "d": "vroid-avatarsample-d/avatarsample_d.zip",
    "e": "vroid-avatarsample-e/avatarsample_e.zip",
    "f": "vroid-avatarsample-f/avatarsample_f.zip",
    "g": "vroid-avatarsample-g/avatarsample_g.zip",
    "bm": "vroid-base-male/base_male.zip",
    "hm": "vroid-hairsample-male/hairsample_male.zip",
}

# the credits id of each base (assets/credits.json), written on every model as extras.source
CREDIT = {"d": "vroid:avatarsample-d", "e": "vroid:avatarsample-e", "f": "vroid:avatarsample-f",
          "g": "vroid:avatarsample-g", "bm": "vroid:base-male", "hm": "vroid:hairsample-male"}

# triangles per part before the face shapes and accessories (a figure ends near 1,250)
BUDGET = {"head": 360, "body": 270, "leg_l": 90, "leg_r": 90, "arm_l": 85, "arm_r": 85}


def shirt_under(mat, rgb, centre, ctx):
    """A suit: the pale shirt in the jacket's texture stays cream, the rest is the outfit."""
    if "Tops" in mat and min(rgb) > 0.72 and max(rgb) - min(rgb) < 0.12:
        return anime_kit.hex_linear("#f2e8d6")
    if "Tie" in mat:
        return ACCENT
    return "default"


FIGURES = [
    # men: Base_Male in a suit with HairSample_Male's hair, in a shirt with his own slicked
    # hair, and HairSample_Male as he comes, in a jacket with a big collar
    {"name": "ped_m_suit", "src": "bm", "hair": "hm", "height": 1.78, "rules": shirt_under, "eyes": "#4a3a3a",
     "sleeves": "long", "sleeve_colour": anime_kit.hex_linear("#f2e8d6")},
    {"name": "ped_m_shirt", "src": "bm", "height": 1.79, "drop": ("Tie",), "eyes": "#5a4636"},
    {"name": "ped_m_jacket", "src": "hm", "height": 1.77, "eyes": "#3e3a48"},
    # women: AvatarSample D in her blouse and skirt, and in trousers; E, F and G in dresses
    {"name": "ped_f_skirt", "src": "d", "height": 1.65, "eyes": "#5a7a6a"},
    {"name": "ped_f_trousers", "src": "d", "height": 1.66, "drop": ("Bottoms", "Accessory"), "trousers": True,
     "eyes": "#6b4a36"},
    {"name": "ped_f_dress_e", "src": "e", "height": 1.6, "eyes": "#4f7f86"},
    {"name": "ped_f_dress_f", "src": "f", "height": 1.67, "eyes": "#5d6f9a"},
    {"name": "ped_f_dress_g", "src": "g", "height": 1.68, "eyes": "#4d6fa0"},
]


def make_figures(src_root, only=None, figures=FIGURES):
    """Import the bases and build the figures (anime_kit.Figure objects)."""
    wanted = [f for f in figures if only is None or f["name"] in only]
    need = {f["src"] for f in wanted} | {f["hair"] for f in wanted if f.get("hair")}
    sources = {k: anime_kit.Source(src_root / SOURCES[k], k) for k in sorted(need)}
    out = []
    for spec in wanted:
        spec = {"budget": BUDGET, **spec}
        hair = sources[spec["hair"]] if spec.get("hair") else None
        fig = anime_kit.figure(sources[spec["src"]], spec, hair_from=hair)
        fig.info["sources"] = sorted({CREDIT[spec["src"]], CREDIT[spec.get("hair") or spec["src"]]})
        out.append(fig)
    return out


hex_ = paint.srgb
PROP_COLOURS = {
    "strap": hex_("#5a4646"), "shaft": hex_("#4a4048"), "under": hex_("#e9dcc4"),
    "cup": hex_("#f3ead8"), "sleeve": hex_("#a8744f"), "lid": hex_("#5a4646"),
    "phone": hex_("#3a3440"), "screen": hex_("#a9c7d6"), "cane": hex_("#7a5238"),
}


def build(ctx):
    figs = make_figures(ctx.src)
    objects, infos = [], []
    for k, fig in enumerate(figs):
        pieces = crowd_kit.Pieces()
        for part, chan, pts, colour in fig.faces:
            pieces.add(part, chan, 0, pts, colour)
        crowd_kit.add_accessories(pieces, fig.info, PROP_COLOURS)
        ob = pieces.object(fig.name, fig.info["pivots"])
        ob["sources"] = fig.info["sources"]
        ob.location.x = k * SPACING
        objects.append(ob)
        infos.append({"name": fig.name, "parts": dict(fig.stats)})
    dog, pivots = crowd_kit.load_dog(ctx.src / DOG_SRC / "animal-dog.glb", "dog", {"h2"})
    ob = dog.object("dog", pivots)
    ob.location.x = len(figs) * SPACING
    objects.append(ob)
    device = paint.bake_light(objects)
    for ob in objects:
        ob.location.x = 0.0
    crowd_kit.export_crowd(ctx.out / "pedestrians.glb", objects)
    tris = {ob.name: sum(len(p.vertices) - 2 for p in ob.data.polygons) for ob in objects}
    for info in infos:
        print("FIGURE", json.dumps(info))
    return [f"pedestrians.glb models={len(objects)} triangles={json.dumps(tris)} bake_device={device}"]
