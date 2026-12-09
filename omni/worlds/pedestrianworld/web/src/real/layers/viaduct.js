// the real-viaduct layer: the road decks above the street that the traffic drives on its own level, Park
// Avenue's viaduct round Grand Central and Tudor City Place's bridge over E 42nd Street (the centreline's level 17,
// and its ramps): an asphalt deck under the link's lanes, a parapet on each side and a pier every 24 m where the deck
// stands clear of the ground. Made here from the road network (src/real/roadnet.js), one merged mesh, its light baked
// into the vertex colours and drawn unlit as the rest of the city.
//
//report: links (on a deck), metres (of deck), triangles.
import * as THREE from "three";
import { loadGround, flatMaterial } from "../data.js";
import { linkPointInto } from "../roadnet.js";

const DECK = new THREE.Color("#5a5760"), PARAPET = new THREE.Color("#b9b2a6"), PIER = new THREE.Color("#8f897f");
const STEP = 4, PARAPET_H = 0.9, DECK_T = 0.6, PIER_EVERY = 24, PIER_R = 0.6;

export const realViaductLayer = {
  id: "real-viaduct",
  needs: ["real-roadnet"],
  label: "Viaducts",
  async build({ stage, layers }) {
    const net = layers.get("real-roadnet").actions.net();
    const ground = await loadGround();
    const pos = [], col = [], idx = [];
    const quad = (a, b, c, d, colour, light) => {
      const base = pos.length / 3;
      for (const v of [a, b, c, d]) { pos.push(...v); col.push(colour.r * light, colour.g * light, colour.b * light); }
      idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
    };
    const p = [0, 0];
    let links = 0, metres = 0;
    for (const e of net.edges) {
      if (!(e.lift[0] > 0 || e.lift[1] > 0)) continue;
      links++;
      const lo = Math.min(...e.lanes) - e.laneWidth[0] / 2 - 0.5, hi = Math.max(...e.lanes) + e.laneWidth[0] / 2 + 0.5;
      const n = Math.max(1, Math.ceil(e.len / STEP));
      const lift = s => e.lift[0] + (e.lift[1] - e.lift[0]) * (s / e.len);
      let prev = null;
      for (let i = 0; i <= n; i++) {
        const s = (e.len * i) / n;
        linkPointInto(p, e, s, lo); const a = [p[0], 0, p[1]];
        linkPointInto(p, e, s, hi); const b = [p[0], 0, p[1]];
        const y = ground.at((a[0] + b[0]) / 2, (a[2] + b[2]) / 2) + lift(s);
        a[1] = b[1] = y;
        if (prev) {
          const [pa, pb] = prev;
          quad(pa, pb, b, a, DECK, 1.0);  // the deck's top
          quad([pa[0], pa[1] - DECK_T, pa[2]], [pb[0], pb[1] - DECK_T, pb[2]], [b[0], b[1] - DECK_T, b[2]], [a[0], a[1] - DECK_T, a[2]], DECK, 0.55);
          for (const [u, v, light] of [[pa, a, 0.82], [pb, b, 0.95]]) {  // the parapets, inside and out
            quad(u, v, [v[0], v[1] + PARAPET_H, v[2]], [u[0], u[1] + PARAPET_H, u[2]], PARAPET, light);
            quad([u[0], u[1] - DECK_T, u[2]], [v[0], v[1] - DECK_T, v[2]], v, u, PARAPET, light * 0.8);
          }
          metres += Math.hypot(a[0] - pa[0], a[2] - pa[2]);
        }
        prev = [a, b];
        // a pier where the deck stands clear of the ground
        if (lift(s) > 2.5 && Math.round(s) % PIER_EVERY < STEP) {
          const cx = (a[0] + b[0]) / 2, cz = (a[2] + b[2]) / 2, g = ground.at(cx, cz);
          for (let k = 0; k < 4; k++) {
            const t0 = (k * Math.PI) / 2, t1 = ((k + 1) * Math.PI) / 2;
            const x0 = cx + Math.cos(t0) * PIER_R, z0 = cz + Math.sin(t0) * PIER_R, x1 = cx + Math.cos(t1) * PIER_R, z1 = cz + Math.sin(t1) * PIER_R;
            quad([x0, g, z0], [x1, g, z1], [x1, y - DECK_T, z1], [x0, y - DECK_T, z0], PIER, 0.7 + 0.1 * k);
          }
        }
      }
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
    geo.setIndex(idx);
    const material = flatMaterial({ side: THREE.DoubleSide });
    const mesh = new THREE.Mesh(geo, material);
    mesh.name = "real-viaduct";
    stage.scene.add(mesh);
    return {
      report: () => ({ links, metres: Math.round(metres), triangles: idx.length / 3 }),
      dispose() { stage.scene.remove(mesh); geo.dispose(); material.dispose(); },
    };
  },
};
