// stage 2, the real-roads layer: the map's roadbeds, pavements a kerb high with their kerbs, medians, plazas, the
// car-free pedestrian plazas over the old roadbed (Broadway's among them) and striped crossings, laid on the real
// ground, as merged meshes per 200 m tile (public/real/roads.bin). Only the tiles within reach of the camera are
// drawn; past that the ground's colour and the haze stand in.
//
// Actions (): surfaceAt(x, z) the drawn surface's height there, or null.
//report: tiles, shown, triangles, counts (areas by kind), stripes (zebra bars).
import * as THREE from "three";
import { loadIndex, loadMeshes, flatMaterial, cullByDistance, disposeMeshes, surfaceAt } from "../data.js";

const REACH = 1100;

export const realRoadsLayer = {
  id: "real-roads",
  needs: ["real-ground"],
  label: "Roads and pavements",
  async build({ stage }) {
    const index = await loadIndex();
    const info = index.layers.roads;
    const group = new THREE.Group();
    group.name = "real-roads";
    const material = flatMaterial();
    const meshes = await loadMeshes(info, material, "real-roads");
    for (const m of meshes) group.add(m);
    stage.scene.add(group);
    let shown = 0;
    return {
      // surfaceAt(x, z) the height of the drawn road, pavement or plaza straight down at a point, or null
      actions: { surfaceAt: (x, z) => surfaceAt(meshes, +x, +z) },
      report: () => ({ tiles: meshes.length, shown, triangles: info.triangles, counts: info.counts, stripes: info.stripes }),
      update() { shown = cullByDistance(meshes, stage.camera, REACH); },
      dispose() { disposeMeshes(group, meshes); stage.scene.remove(group); material.dispose(); },
    };
  },
};
