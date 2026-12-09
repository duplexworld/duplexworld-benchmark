//the fuel stations layer (the Low on fuel tasks C47 and C48): a filling station's forecourt
// where a task puts one, at a real station's place from OpenStreetMap (amenity=fuel, ODbL; the frozen map's San
// Francisco buildings are DataSF's footprints, which carry no amenity, so its fuel stations were not drawn nor known to
// the navigation). Each: a concrete forecourt, a flat canopy on four columns with its brand's fascia, two pump islands
// of two pumps under it, and a price pylon by the road with the brand and three prices (made-up prices, our own
// lettering; a brand's name is a fact of the place, no logo is drawn). Nothing is drawn until a task places one.
//
// Actions: place(stations) puts up [{ id, x, z, facing, brand, colour?, ink?, prices?, pylon?: [x, z] }] (facing: the way
// the forecourt's open side looks, toward the road, degrees clockwise from north, as the car's), replacing any up
//before; clear; list. report: stations.
import * as THREE from "three";

const CANOPY = { w: 16, d: 10, h: 4.8, t: 0.7 };

function label(text, colour, ink, w = 1024, h = 128, size = 92) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  g.fillStyle = colour; g.fillRect(0, 0, w, h);
  g.fillStyle = ink; g.textAlign = "center"; g.textBaseline = "middle";
  let s = size;
  do { g.font = `800 ${s}px Roboto, Arial, sans-serif`; s -= 4; } while (g.measureText(text).width > w * 0.9 && s > 20);
  g.fillText(text, w / 2, h / 2 + 4);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}

function pylonFace(brand, colour, ink, prices) {
  const c = document.createElement("canvas");
  c.width = 512; c.height = 1024;
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  g.fillStyle = colour; g.fillRect(0, 0, 512, 300);
  g.fillStyle = ink; g.textAlign = "center"; g.textBaseline = "middle";
  let s = 150;
  do { g.font = `800 ${s}px Roboto, Arial, sans-serif`; s -= 4; } while (g.measureText(brand).width > 460 && s > 30);
  g.fillText(brand, 256, 160);
  g.fillStyle = "#111417"; g.fillRect(0, 300, 512, 724);
  const rows = prices || [["REGULAR", "5.19"], ["PLUS", "5.39"], ["PREMIUM", "5.59"]];
  rows.forEach(([k, v], i) => {
    const y = 400 + i * 220;
    g.fillStyle = "#e8e8e8"; g.font = "700 54px Roboto, Arial, sans-serif"; g.fillText(k, 256, y - 50);
    g.fillStyle = "#ffcf3a"; g.font = "800 120px Roboto, Arial, sans-serif"; g.fillText(v, 256, y + 50);
  });
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}

export const fuelLayer = {
  id: "fuel",
  needs: ["ground"],
  label: "fuel stations",
  async build({ stage, layers }) {
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "fuel";
    stage.scene.add(group);
    const concrete = new THREE.MeshBasicMaterial({ color: 0xb8b6ae });
    const white = new THREE.MeshBasicMaterial({ color: 0xf2f2ee });
    const steel = new THREE.MeshBasicMaterial({ color: 0x8d9298 });
    const dark = new THREE.MeshBasicMaterial({ color: 0x2c3036 });
    const box = new THREE.BoxGeometry(1, 1, 1);
    const plane = new THREE.PlaneGeometry(1, 1);
    const owned = [];
    /** @type {{ id: string, x: number, z: number, facing: number, brand: string, grounded: boolean, node: THREE.Group }[]} */
    let up = [];
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { for (const r of up) r.grounded = false; });

    function mesh(geo, mat, sx, sy, sz, x, y, z, parent) {
      const m = new THREE.Mesh(geo, mat);
      m.scale.set(sx, sy, sz); m.position.set(x, y, z);
      parent.add(m);
      return m;
    }
    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0;
      group.clear();
      up = [];
    }
    function station(s) {
      const node = new THREE.Group();
      const y0 = groundAt(+s.x, +s.z);
      node.position.set(+s.x, y0 ?? 0, +s.z);
      // (local +z is the open side, toward the road: a heading h looks along (sin h, -cos h))
      node.rotation.y = Math.PI - (+s.facing || 0) * Math.PI / 180;
      const colour = s.colour || "#d8262b", ink = s.ink || "#ffd400", brand = String(s.brand || "GAS").toUpperCase();
      // the forecourt
      mesh(box, concrete, CANOPY.w + 6, 0.12, CANOPY.d + 6, 0, 0.06, 0, node);
      // the canopy on four columns, its fascia in the brand's colour with the name on the road side and both ends
      for (const cx of [-CANOPY.w / 2 + 2.5, CANOPY.w / 2 - 2.5]) for (const cz of [-2.2, 2.2]) mesh(box, white, 0.45, CANOPY.h, 0.45, cx, CANOPY.h / 2, cz, node);
      mesh(box, white, CANOPY.w, 0.25, CANOPY.d, 0, CANOPY.h + CANOPY.t - 0.12, 0, node);
      const fasciaMat = new THREE.MeshBasicMaterial({ color: colour });
      owned.push(fasciaMat);
      mesh(box, fasciaMat, CANOPY.w + 0.1, CANOPY.t, CANOPY.d + 0.1, 0, CANOPY.h + CANOPY.t / 2, 0, node);
      const nameMat = new THREE.MeshBasicMaterial({ map: label(brand, colour, ink), transparent: false });
      owned.push(nameMat);
      const nm = mesh(plane, nameMat, CANOPY.w * 0.55, CANOPY.t * 0.95, 1, 0, CANOPY.h + CANOPY.t / 2, CANOPY.d / 2 + 0.07, node);
      nm.renderOrder = 1;
      for (const side of [-1, 1]) {
        const e = mesh(plane, nameMat, CANOPY.d * 0.7, CANOPY.t * 0.95, 1, side * (CANOPY.w / 2 + 0.07), CANOPY.h + CANOPY.t / 2, 0, node);
        e.rotation.y = side * Math.PI / 2;
      }
      // two islands of two pumps
      for (const cz of [-2.2, 2.2]) {
        mesh(box, concrete, 5.5, 0.25, 1.2, 0, 0.18, cz, node);
        for (const px of [-1.6, 1.6]) {
          mesh(box, steel, 0.9, 1.9, 0.55, px, 1.2, cz, node);
          mesh(box, dark, 0.6, 0.45, 0.58, px, 1.6, cz, node);
          mesh(box, fasciaMat, 0.92, 0.18, 0.57, px, 2.08, cz, node);
        }
      }
      // the price pylon by the road (its own place where given, else the forecourt's road corner)
      const pyl = new THREE.Group();
      if (Array.isArray(s.pylon)) {
        const h = Math.PI - (+s.facing || 0) * Math.PI / 180, dx = s.pylon[0] - s.x, dz = s.pylon[1] - s.z;
        pyl.position.set(dx * Math.cos(h) - dz * Math.sin(h), 0, dx * Math.sin(h) + dz * Math.cos(h));
      } else pyl.position.set(CANOPY.w / 2 + 2, 0, CANOPY.d / 2 + 2.5);
      mesh(box, steel, 0.3, 2.2, 0.3, 0, 1.1, 0, pyl);
      const pf = new THREE.MeshBasicMaterial({ map: pylonFace(brand, colour, ink, s.prices) });
      owned.push(pf);
      mesh(box, dark, 1.9, 3.8, 0.25, 0, 2.2 + 1.9, -0.02, pyl);
      mesh(plane, pf, 1.8, 3.6, 1, 0, 2.2 + 1.9, 0.11, pyl);
      const back = mesh(plane, pf, 1.8, 3.6, 1, 0, 2.2 + 1.9, -0.15, pyl);
      back.rotation.y = Math.PI;
      node.add(pyl);
      group.add(node);
      up.push({ id: String(s.id), x: +s.x, z: +s.z, facing: +s.facing || 0, brand, grounded: y0 != null, node });
    }
    return {
      actions: {
        place(stations) { clear(); (stations || []).forEach(station); return up.map(r => r.id); },
        clear() { clear(); return []; },
        list: () => up.map(({ node: _n, ...r }) => ({ ...r })),
      },
      update() {
        for (const r of up) {
          if (r.grounded) continue;
          const y = groundAt(r.x, r.z);
          if (y != null) { r.node.position.y = y; r.grounded = true; }
        }
      },
      report: () => ({ stations: up.length }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); for (const m of [concrete, white, steel, dark]) m.dispose(); box.dispose(); plane.dispose(); },
    };
  },
};
