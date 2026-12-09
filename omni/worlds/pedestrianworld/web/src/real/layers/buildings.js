// stage 3, the real-buildings layer: every footprint of the frozen map raised to its real roof height (NYC's
// survey), its OpenStreetMap tiers stacked on it, flat roofs, the map's colour with soft light baked in (walls by
// how they face the late-afternoon sun, darker toward the ground), unlit, merged per 200 m tile
// (public/real/buildings.bin; the list in buildings.json).
//
// each wall's facade is drawn by the buildings' material, which this layer asks src/real/facade.js for; the
// facades switch on and off as their own layer (real-facades, in that module), which also holds their records.
//
// Actions: roofAt(x, z) the height of the first roof or wall the drawn city has straight down at a point (null over
//open ground), near(x, z, r) the buildings whose centre is within r metres, list, material (review).
//report: tiles, shown, triangles, footprints, parts.
import * as THREE from "three";
import { loadIndex, loadJson, loadMeshes, cullByDistance, disposeMeshes } from "../data.js";
import { facadeMaterial } from "../facade.js";

const REACH = 2900;

export const realBuildingsLayer = {
  id: "real-buildings",
  needs: ["real-ground"],
  label: "Buildings",
  async build({ stage }) {
    const index = await loadIndex();
    const info = index.layers.buildings;
    const { buildings } = await loadJson("buildings.json");
    const group = new THREE.Group();
    group.name = "real-buildings";
    const material = facadeMaterial(info.facades?.layout); // the walls' windows, from their facade coordinates
    const meshes = await loadMeshes(info, material, "real-buildings");
    for (const m of meshes) group.add(m);
    stage.scene.add(group);
    let shown = 0;
    const ray = new THREE.Raycaster();
    const down = new THREE.Vector3(0, -1, 0);
    return {
      actions: {
        roofAt(x, z) {
          ray.set(new THREE.Vector3(+x, 2000, +z), down);
          const hits = ray.intersectObjects(meshes.filter(m => {
            const [x0, z0, x1, z1] = m.userData.box;
            return x >= x0 - 1 && x <= x1 + 1 && z >= z0 - 1 && z <= z1 + 1;
          }), false);
          return hits.length ? +hits[0].point.y.toFixed(2) : null;
        },
        near: (x, z, r = 30) => buildings.filter(b => Math.hypot(b.x - x, b.z - z) <= r),
        list: () => buildings,
        material: () => material, // review: for the real-facades layer, which switches the facades on it
      },
      report: () => ({ tiles: meshes.length, shown, triangles: info.triangles, footprints: info.footprints,
        parts: info.parts, loose: info.loose_parts }),
      update() { shown = cullByDistance(meshes, stage.camera, REACH); },
      dispose() { disposeMeshes(group, meshes); stage.scene.remove(group); material.dispose(); },
    };
  },
};
