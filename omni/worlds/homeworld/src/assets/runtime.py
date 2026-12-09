# new assets runtime helpers: load custom assets into THOR, spawn and place them, lamp levels
"""Works on our own THOR build (ai2thor 5.0.0, CreateObjectPrefab) and on objathor's b92f8068 (CreateRuntimeAsset);
see worlds/homeworld/data/assets/PIPELINE.md.

 load(c, ["/mnt/.../build/hw_socket_plate",...], scene) # Procedural reset, create each asset, back to scene
 spawn(c, "hw_socket_plate", "hw_socket_bed", pos, yaw) # a real SimObject, kinematic, at pos (the asset pivot)
 show(c, oid, False) # DisableObject / EnableObject (state variants)
 set_level(c, lamp, boosters, level, table) # 0 off, 1 own light, higher levels add hidden copies' light
 freeze(c, ids) # scene furniture kinematic where it stands
"""
from __future__ import annotations

import json
from pathlib import Path



def load(c, asset_dirs, scene: str) -> dict:
    """Create each asset (a dir holding <name>.json from pack.py) in the procedural asset database, then load scene.
 The database lives in the Procedural scene and survives the scene load."""
    c.reset(scene="Procedural")
    out = {}
    for d in asset_dirs:
        d = Path(d)
        asset = json.loads((d / f"{d.name}.json").read_text())
        if (d / "albedo.png").is_file():  # the texture beside the object, wherever the package lives
            asset["albedoTexturePath"] = str(d.resolve() / "albedo.png")
        try:  # ai2thor 5.0.0 (our build): CreateObjectPrefab, albedo only (no emission or metallic map)
            e = c.step(action="CreateObjectPrefab", **prefab_kw(asset))
        except ValueError:  # objathor's build b92f8068 knows only CreateRuntimeAsset
            e = c.step(action="CreateRuntimeAsset", asset=asset)
        out[d.name] = bool(e.metadata["lastActionSuccess"]) or (e.metadata.get("errorMessage") or "")[:200]
    c.reset(scene=scene)
    return out


def prefab_kw(asset: dict) -> dict:
    """objathor's asset dict to the 5.0.0 build's CreateObjectPrefab arguments (as src/pointer/sidecar.py does)."""
    kw = {k: asset[k] for k in ("vertices", "normals", "name", "triangles", "uvs", "colliders", "physicalProperties",
                                "visibilityPoints", "annotations", "receptacleCandidate") if k in asset}
    kw["texturePath"] = asset.get("albedoTexturePath")
    return kw


_PARK = 0


def freeze(c, object_ids) -> dict:
    """Make scene furniture kinematic where it stands (so a teleported agent on the bed or a spawn cannot shove it)."""
    out = {}
    objs = {o["objectId"]: o for o in c.last_event.metadata["objects"]}
    for oid in object_ids:
        o = objs.get(oid)
        if o is None:
            out[oid] = False
            continue
        e = c.step(action="TeleportObject", objectId=oid, position=o["position"], rotation=o["rotation"], forceAction=True,
                   forceKinematic=True)
        out[oid] = bool(e.metadata["lastActionSuccess"])
    return out


def spawn(c, asset: str, gid: str, pos: dict, yaw: float = 0.0, hide: bool = False, pitch: float = 0.0, roll: float = 0.0) -> dict:
    """SpawnAsset, then TeleportObject with forceKinematic so it stays exactly there (no physics settling)."""
    rot = {"x": float(pitch), "y": float(yaw), "z": float(roll)}
    # spawn far outside the house, each at its own spot, then teleport kinematic into place: on 5.0.0 a spawn that
    # overlaps furniture (or another spawn) is pushed out by physics and knocks the furniture over
    global _PARK
    _PARK += 1
    park = {"x": 40.0 + 1.5 * (_PARK % 20), "y": 5.0, "z": 40.0 + 1.5 * (_PARK // 20)}
    e = c.step(action="SpawnAsset", assetId=asset, generatedId=gid, position=park, rotation=rot)
    ok = bool(e.metadata["lastActionSuccess"])
    err = (e.metadata.get("errorMessage") or "")[:200]
    e = c.step(action="TeleportObject", objectId=gid, position=pos, rotation=rot, forceAction=True, forceKinematic=True)
    tp = bool(e.metadata["lastActionSuccess"])
    if hide:
        c.step(action="HideObject", objectId=gid)
    return {"ok": ok and tp, "spawn_err": err, "tp_err": (e.metadata.get("errorMessage") or "")[:200]}


def show(c, oid: str, on: bool) -> bool:
    e = c.step(action="EnableObject" if on else "DisableObject", objectId=oid)
    return bool(e.metadata["lastActionSuccess"])


def toggle(c, oid: str, on: bool) -> bool:
    e = c.step(action="ToggleObjectOn" if on else "ToggleObjectOff", objectId=oid, forceAction=True)
    return bool(e.metadata["lastActionSuccess"])


LEVEL_BOOSTERS = {0: 0, 1: 0, 2: 1, 3: 3}  # hidden copies switched on with the lamp: light adds up (a near lamp)
FAR_LEVEL_BOOSTERS = {0: 0, 1: 0, 2: 2, 3: 6}  # a lamp across the room needs bigger steps to read from the bed


def set_level(c, lamp: str, boosters: list, level: int, table: dict = None) -> None:
    toggle(c, lamp, level > 0)
    n = (table or LEVEL_BOOSTERS)[int(level)]
    for k, b in enumerate(boosters):
        toggle(c, b, level > 0 and k < n)
