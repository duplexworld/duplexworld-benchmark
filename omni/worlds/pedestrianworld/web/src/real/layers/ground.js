// stage 1, the real-ground layer: the real ground height (USGS 3DEP), the East River and the parks, as merged
// meshes per 400 m tile with light baked into their colours (public/real/ground.bin). The ground under everything lies
// a little below the road (index sink_m), so nothing drawn over it flickers.
//
// Actions: height(x, z) the ground's height above NAVD88 in metres (the heightfield every other layer stands on),
//tiles how many tiles are drawn now, surfaceAt(x, z) () the drawn ground's height there.
//report: tiles, shown (tiles within reach of the camera), triangles, parks, water, elevation (its source).
import * as THREE from "three";
import { loadIndex, loadGround, loadMeshes, flatMaterial, cullByDistance, disposeMeshes, surfaceAt } from "../data.js";

const REACH = 3200; // metres: past this the fog has the ground anyway

export const realGroundLayer = {
  id: "real-ground",
  needs: [],
  label: "Ground, water and parks",
  async build({ stage }) {
    const index = await loadIndex();
    const ground = await loadGround();
    const info = index.layers.ground;
    const group = new THREE.Group();
    group.name = "real-ground";
    const material = flatMaterial();
    const meshes = await loadMeshes(info, material, "real-ground");
    for (const m of meshes) group.add(m);
    stage.scene.add(group);
    let shown = 0;
    return {
      // surfaceAt(x, z) the height of the drawn ground straight down at a point (the placement tests)
      actions: { height: (x, z) => ground.at(+x, +z), tiles: () => shown, surfaceAt: (x, z) => surfaceAt(meshes, +x, +z) },
      report: () => ({ tiles: meshes.length, shown, triangles: info.triangles, parks: info.parks, water: info.water,
        elevation: index.elevation.source }),
      update() { shown = cullByDistance(meshes, stage.camera, REACH); },
      dispose() { disposeMeshes(group, meshes); stage.scene.remove(group); material.dispose(); },
    };
  },
};
