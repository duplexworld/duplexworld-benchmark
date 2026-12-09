// the lane paint of the real Midtown, three layers so each switches off on its own (public/real/paint.bin,
// buslanes.bin, bikelanes.bin; src/city3d/paint.py), merged per 200 m tile, drawn unlit like the roads they lie on:
//
//real-paint lane lines (double yellow, dashed white, solid white edges), stop lines, one-way arrows
//real-bus-lanes DOT's bus lanes, terracotta red with BUS ONLY
//real-bike-lanes DOT's bike lanes in green with the bike symbol, a protected lane's buffer hatched
//
//Actions: surfaceAt(x, z) the paint's height there, or null. report: tiles, shown, triangles, counts.
import * as THREE from "three";
import { loadIndex, loadMeshes, flatMaterial, cullByDistance, disposeMeshes, surfaceAt } from "../data.js";

const REACH = 700; // metres: paint is a hand's width wide, gone in the haze long before the roads are

function paintLayer(id, key, label) {
  return {
    id,
    needs: ["real-roads"],
    label,
    async build({ stage }) {
      const index = await loadIndex();
      const info = index.layers[key];
      const group = new THREE.Group();
      group.name = id;
      // a little pulled toward the camera, so paint never flickers through the road it lies on
      const material = flatMaterial({ polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
      const meshes = await loadMeshes(info, material, id);
      for (const m of meshes) group.add(m);
      stage.scene.add(group);
      let shown = 0;
      return {
        actions: { surfaceAt: (x, z) => surfaceAt(meshes, +x, +z) },
        report: () => ({ tiles: meshes.length, shown, triangles: info.triangles, counts: index.paint }),
        update() { shown = cullByDistance(meshes, stage.camera, REACH); },
        dispose() { disposeMeshes(group, meshes); stage.scene.remove(group); material.dispose(); },
      };
    },
  };
}

export const realPaintLayer = paintLayer("real-paint", "paint_paint", "Lane paint");
export const realBusLanesLayer = paintLayer("real-bus-lanes", "paint_bus", "Bus lanes (NYC DOT)");
export const realBikeLanesLayer = paintLayer("real-bike-lanes", "paint_bike", "Bike lanes (NYC DOT)");
