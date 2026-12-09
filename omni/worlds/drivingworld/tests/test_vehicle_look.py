# checks for the look upgrade "vehicles" (?upgrade=vehicles), round 2: the models in real.glb and the
# page side's switch
"""The vehicles' model (web/public/models/vehicles/real.glb, built by web/blender/vehicles/build_real.py) holds every
kind the traffic draws, two models for the common kinds, each fitted to its kind's size (so the traffic's spacing and
the car park's plates stay where they were), with its number plates' places at the car park's plate heights; and the
page draws any of it only behind the switch."""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
GLB = WEB / "public" / "models" / "vehicles" / "real.glb"


def kinds_js() -> dict:
    """kind -> (width, length, height), from web/src/traffic/kinds.js"""
    text = (WEB / "src" / "traffic" / "kinds.js").read_text()
    return {m.group(1): tuple(float(v) for v in m.group(2).split(","))
            for m in re.finditer(r"^\s+(\w+): \{ size: \[([^\]]+)\]", text, re.M)}


@pytest.fixture(scope="module")
def glb():
    b = GLB.read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + n])
    return j, b, 20 + n + 8


def positions(glb, mesh):
    j, b, off = glb
    a = j["accessors"][mesh["primitives"][0]["attributes"]["POSITION"]]
    bv = j["bufferViews"][a["bufferView"]]
    return np.frombuffer(b, dtype=np.float32, count=a["count"] * 3, offset=off + bv.get("byteOffset", 0) + a.get("byteOffset", 0)).reshape(-1, 3)


def test_every_kind_and_two_models_for_the_common_ones(glb):
    j, _, _ = glb
    nodes = [n for n in j["nodes"] if "mesh" in n]
    by = {}
    for n in nodes:
        by.setdefault(n["extras"]["kind"], []).append(n["extras"]["variant"])
    assert set(kinds_js()) <= set(by)
    for k in ("sedan", "suv", "hatchback", "police"):
        assert sorted(by[k]) == [0, 1], k


def test_models_fit_their_kinds_and_carry_their_plates(glb):
    j, _, _ = glb
    sizes = kinds_js()
    for n in (n for n in j["nodes"] if "mesh" in n):
        kind = n["extras"]["kind"]
        p = positions(glb, j["meshes"][n["mesh"]])
        W, L, H = sizes[kind]
        length = p[:, 2].max() - p[:, 2].min()
        assert abs(length - L) < 0.12 * L, (n["name"], length, L)
        assert p[:, 1].min() > -0.05 and abs(p[:, 1].max() - H) < 0.25 * H, (n["name"], p[:, 1].max(), H)
        plates = n["extras"].get("plates")
        assert plates and len(plates) == 4, n["name"]
        fz, fy, bz, by = plates
        assert 0.4 * L < fz < 0.55 * L and -0.55 * L < bz < -0.4 * L, (n["name"], plates)
        if kind in ("sedan", "suv", "hatchback", "taxi", "police", "pickup", "van"):
            # (the car park's plates, web/src/real/layers/lot.js: 0.42 m at the front, 0.55 m at the back)
            assert (fy, by) == (0.42, 0.55), n["name"]


def test_lamps_are_marked(glb):
    """the tail lamps (1) of every model and the beacons (3, 4) of the emergency vehicles in the first UV's v"""
    j, b, off = glb
    for n in (n for n in j["nodes"] if "mesh" in n):
        a = j["accessors"][j["meshes"][n["mesh"]]["primitives"][0]["attributes"]["TEXCOORD_0"]]
        bv = j["bufferViews"][a["bufferView"]]
        uv = np.frombuffer(b, dtype=np.float32, count=a["count"] * 2, offset=off + bv.get("byteOffset", 0) + a.get("byteOffset", 0)).reshape(-1, 2)
        lamps = set(np.round(uv[:, 1] * 8).astype(int).tolist())
        assert 1 in lamps, n["name"]
        if n["extras"]["kind"] in ("police", "ambulance"):
            assert 3 in lamps, n["name"]


def test_everything_behind_the_switch():
    """the vehicle layers reach the new look only through REAL_VEHICLES (upgraded("vehicles"))"""
    look = (WEB / "src" / "real" / "vehicle_look.js").read_text()
    assert 'export const REAL_VEHICLES = upgraded("vehicles");' in look
    for name in ("traffic", "cars", "lot"):
        text = (WEB / "src" / "real" / "layers" / f"{name}.js").read_text()
        for call in ("loadVehicleModel()", "vehicleVariants(gltf)", "createPlates("):
            for line in text.splitlines():
                if call in line and not line.lstrip().startswith("//"):
                    assert "REAL_VEHICLES" in line, (name, line.strip())
