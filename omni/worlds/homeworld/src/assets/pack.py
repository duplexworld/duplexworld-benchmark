# new assets, turn a Blender mesh.json into a THOR runtime asset (objathor's ProceduralAsset dict) plus textures
"""Usage: python -m assets.pack <build_dir>/<name> [...] (writes <dir>/<name>.json, albedo.png, emission.png, ms.png)

Each material gets one atlas region: a 32 px cell of its colour, or (hw_image) its picture scaled into a 512 px tile.
UVs are remapped into the region (solid colours: the cell centre). Emission (hw_emit) goes to the emission map in the
same region; metallic and smoothness (1 - roughness) to ms.png (R = metallic, A = smoothness, Unity Standard).
Colliders: ``meta.colliders`` boxes (THOR local min and max) if the builder gave them, else the asset's box.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ATLAS = 1024
CELL = 32
TILE = 512


def _layout(mats: dict):
    """material name -> (x0, y0, w, h) in atlas pixels. Images first in 512 tiles, then colour cells."""
    regions, imgs = {}, [m for m in mats if mats[m].get("hw_image")]
    cols = [m for m in mats if not mats[m].get("hw_image")]
    slots = [(0, 0), (TILE, 0), (0, TILE)]  # up to three picture tiles; colours fill the last quarter
    if len(imgs) > 3:
        raise ValueError("at most three picture materials per asset")
    for m, (x, y) in zip(imgs, slots):
        regions[m] = (x, y, TILE, TILE)
    x0, y0 = (TILE, TILE) if imgs else (0, 0)
    per_row = (ATLAS - x0) // CELL
    for k, m in enumerate(cols):
        regions[m] = (x0 + (k % per_row) * CELL, y0 + (k // per_row) * CELL, CELL, CELL)
    return regions


def _srgb(c):
    return tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in c)


def pack(d: Path) -> dict:
    doc = json.loads((d / "mesh.json").read_text())
    name, mats = doc["name"], doc["materials"]
    regions = _layout(mats)
    alb = Image.new("RGB", (ATLAS, ATLAS), (128, 128, 128))
    emi = Image.new("RGB", (ATLAS, ATLAS), (0, 0, 0))
    ms = Image.new("RGBA", (ATLAS, ATLAS), (0, 0, 0, 100))
    has_emit = False
    for m, (x, y, w, h) in regions.items():
        p = mats[m]
        if p.get("hw_image"):
            alb.paste(Image.open(p["hw_image"]).convert("RGB").resize((w, h), Image.LANCZOS), (x, y))
        else:
            alb.paste(Image.new("RGB", (w, h), _srgb(p.get("hw_color", (0.8, 0.8, 0.8)))), (x, y))
        e = p.get("hw_emit") or [0, 0, 0]
        if p.get("hw_image") and p.get("hw_emit_image"):  # a glowing picture (a TV screen): the picture is its own light
            has_emit = True
            k = float(p["hw_emit_image"])
            pic = np.asarray(Image.open(p["hw_image"]).convert("RGB").resize((w, h), Image.LANCZOS)).astype(np.float32) * k
            emi.paste(Image.fromarray(np.clip(pic, 0, 255).astype(np.uint8)), (x, y))
        elif max(e) > 0:
            has_emit = True
            emi.paste(Image.new("RGB", (w, h), _srgb([min(1.0, v) for v in e])), (x, y))
        ms.paste(Image.new("RGBA", (w, h), (int(255 * p.get("hw_metal", 0.0)), 0, 0, int(255 * (1 - p.get("hw_rough", 0.6))))), (x, y))
    V, N, U, T = [], [], [], []
    for m, tri in doc["tris"].items():
        x, y, w, h = regions[m]
        img = bool(mats[m].get("hw_image"))
        for p, n, uv in zip(tri["p"], tri["n"], tri["uv"]):
            if img:
                u = (x + 1 + uv[0] * (w - 2)) / ATLAS
                v = 1 - (y + 1 + (1 - uv[1]) * (h - 2)) / ATLAS  # Unity v runs bottom up; atlas rows top down
            else:
                u, v = (x + w / 2) / ATLAS, 1 - (y + h / 2) / ATLAS
            T.append(len(V))
            V.append({"x": p[0], "y": p[1], "z": p[2]})
            N.append({"x": n[0], "y": n[1], "z": n[2]})
            U.append({"x": u, "y": v})
    alb.save(d / "albedo.png")
    ms.save(d / "ms.png")
    if has_emit:
        emi.save(d / "emission.png")
    lo, hi = doc["bbox"]
    meta = doc.get("meta") or {}
    boxes = meta.get("colliders") or [[lo, hi]]
    cols = []
    for b0, b1 in boxes:
        cs = [{"x": X, "y": Y, "z": Z} for X in (b0[0], b1[0]) for Y in (b0[1], b1[1]) for Z in (b0[2], b1[2])]
        tris = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
        cols.append({"vertices": cs, "triangles": tris})
    # visibility points: the box corners pulled 10% inwards, plus the centre and up to 24 mesh vertices
    c = [(lo[i] + hi[i]) / 2 for i in range(3)]
    vis = [{"x": c[0], "y": c[1], "z": c[2]}]
    for X in (0.1, 0.9):
        for Y in (0.1, 0.9):
            for Z in (0.1, 0.9):
                vis.append({"x": lo[0] + X * (hi[0] - lo[0]), "y": lo[1] + Y * (hi[1] - lo[1]), "z": lo[2] + Z * (hi[2] - lo[2])})
    step = max(1, len(V) // 24)
    vis += [dict(V[i]) for i in range(0, len(V), step)][:24]
    asset = {
        "name": name, "vertices": V, "normals": N, "triangles": T, "uvs": U,
        "albedoTexturePath": str(d / "albedo.png"), "metallicSmoothnessTexturePath": str(d / "ms.png"),
        "normalTexturePath": None, "emissionTexturePath": str(d / "emission.png") if has_emit else None,
        "colliders": cols,
        "physicalProperties": {"mass": float(meta.get("mass", 0.5)), "drag": 0.0, "angularDrag": 0.05, "useGravity": True, "isKinematic": True},
        "visibilityPoints": vis,
        "annotations": {"objectType": meta.get("objectType", "Undefined"), "primaryProperty": meta.get("primaryProperty", "Static"),
                        "secondaryProperties": meta.get("secondaryProperties", [])},
        "receptacleCandidate": bool(meta.get("receptacle", False)),
        "yRotOffset": 0,
    }
    (d / f"{name}.json").write_text(json.dumps(asset))
    return {"name": name, "n_tris": len(T) // 3, "bbox": [lo, hi], "emission": has_emit}


if __name__ == "__main__":
    for a in sys.argv[1:]:
        print(json.dumps(pack(Path(a))))
