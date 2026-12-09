// the real-walk-view layer: the walk network the walker moves on, made visible (off by default; the layers
// panel's "walk network" switch, or ?on=real-walk-view): a see-through sheet over the ground, a colour for each kind
// of walkable cell (pavement, crossing, plaza, park, median, the car-free plazas) and red where a thing, a person or
// a closure blocks it, per 200 m tile, drawn from the walk network itself at 1 m.
//
//report: tiles, cells (walkable cells drawn).
import * as THREE from "three";
import { loadIndex, loadGround } from "../data.js";

const TILE = 200, TEXEL = 1, STEP = 10;
const COLOUR = { pavement: [70, 140, 230], crosswalk: [245, 200, 40], plaza: [150, 110, 220], park: [60, 170, 80],
  median: [40, 170, 170], pedestrian_plaza: [240, 130, 40], blocked: [220, 40, 40] };

export const realWalkViewLayer = {
  id: "real-walk-view",
  needs: ["real-walk"],
  label: "Walk network (what the walker can step on)",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const ground = await loadGround();
    const walk = layers.get("real-walk").actions;
    const [x0, z0, x1, z1] = index.area.bounds;
    const group = new THREE.Group();
    group.name = "real-walk-view";
    const n = TILE / TEXEL;
    let cells = 0;
    const tiles = [];
    for (let tx = Math.floor(x0 / TILE) * TILE; tx < x1; tx += TILE) {
      for (let tz = Math.floor(z0 / TILE) * TILE; tz < z1; tz += TILE) {
        const data = new Uint8Array(n * n * 4);
        let any = 0;
        for (let k = 0; k < n; k++) {
          for (let i = 0; i < n; i++) {
            const c = COLOUR[walk.kind(tx + (i + 0.5) * TEXEL, tz + (k + 0.5) * TEXEL)];
            if (!c) continue;
            const o = (k * n + i) * 4;
            data[o] = c[0]; data[o + 1] = c[1]; data[o + 2] = c[2]; data[o + 3] = 150;
            any++;
          }
        }
        if (!any) continue;
        cells += any;
        const tex = new THREE.DataTexture(data, n, n, THREE.RGBAFormat);
        tex.magFilter = THREE.NearestFilter;
        tex.colorSpace = THREE.SRGBColorSpace;
        tex.flipY = false;
        tex.needsUpdate = true;
        // a sheet following the ground a little above the pavements
        const g = new THREE.PlaneGeometry(TILE, TILE, TILE / STEP, TILE / STEP).rotateX(-Math.PI / 2);
        const pos = g.getAttribute("position"), uv = g.getAttribute("uv");
        for (let v = 0; v < pos.count; v++) {
          const x = tx + TILE / 2 + pos.getX(v), z = tz + TILE / 2 + pos.getZ(v);
          pos.setXYZ(v, x, ground.at(x, z) + 0.3, z);
          uv.setXY(v, (x - tx) / TILE, (z - tz) / TILE);
        }
        g.computeBoundingSphere();
        const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, fog: true });
        const m = new THREE.Mesh(g, mat);
        m.name = `real-walk-view:${tx}_${tz}`;
        m.renderOrder = 2;
        group.add(m);
        tiles.push({ m, tex, mat, g });
      }
    }
    stage.scene.add(group);
    return {
      report: () => ({ tiles: tiles.length, cells }),
      dispose() {
        stage.scene.remove(group);
        for (const t of tiles) { t.g.dispose(); t.mat.dispose(); t.tex.dispose(); }
      },
    };
  },
};
