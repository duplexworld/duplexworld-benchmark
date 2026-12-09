// C04, a detail layer that draws one section of the ground layer's tiles (roads, lanes, buildings): it subscribes
// to the tiles as they load and drop, makes a mesh of its section for each, and shows those within its reach of the
// camera. The way NYC World's real-roads and real-buildings layers draw their merged meshes (commit 9030633,
// web/src/real/layers/roads.js, buildings.js), made to follow the streaming tiles.
import * as THREE from "three";
import { sectionMesh, flatMaterial, cullByDistance } from "../data.js";

/**
 * @param {{ id: string, label: string, section: string, reach: number, stage: number,
 *   material?: () => THREE.Material, actions?: (ctx: any) => Record<string, Function> }} o
 */
export function detailLayer(o) {
  return {
    id: o.id,
    needs: ["ground"],
    label: o.label,
    async build({ stage, layers }) {
      const group = new THREE.Group();
      group.name = o.id;
      stage.scene.add(group);
      const material = o.material ? o.material() : flatMaterial();
      const meshes = new Map();
      const off = layers.get("ground").actions.subscribe(ev => {
        const key = ev.entry.t.join("_");
        if (ev.type === "load") {
          const m = sectionMesh(ev.tile, o.section, material);
          if (m) { m.name = `${o.id}:${key}`; group.add(m); meshes.set(key, m); }
        } else {
          const m = meshes.get(key);
          if (m) { group.remove(m); m.geometry.dispose(); meshes.delete(key); }
        }
      });
      let shown = 0;
      const ctx = { stage, layers, meshes, group };
      return {
        actions: o.actions ? o.actions(ctx) : {},
        report: () => {
          let tris = 0;
          for (const m of meshes.values()) if (m.visible) tris += m.userData.triangles;
          return { tiles: meshes.size, shown, triangles: tris, reach: o.reach };
        },
        // (C10: in the car's views only the neighbourhood is drawn, stage.state.drawRadius, src/real/layers/car.js)
        update() { shown = cullByDistance([...meshes.values()], stage.camera, Math.min(o.reach, stage.state.drawRadius ?? Infinity)); },
        dispose() {
          off();
          for (const m of meshes.values()) m.geometry.dispose();
          stage.scene.remove(group);
          material.dispose();
        },
      };
    },
  };
}
