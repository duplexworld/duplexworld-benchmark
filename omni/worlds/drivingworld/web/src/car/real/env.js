//the look upgrade "car" (src/core/upgrades.js, ?upgrade=car): what the driver's own car reflects, a
// street's surroundings painted here in code (original): a sky brighter toward the horizon, the sun in the south west,
// a row of building fronts with their windows round the horizon and the grey road below, as one wide picture (an
// equirectangular map of light, half floats so the sun can be many times brighter than the sky). three.js turns it into
// the blurred copies a shiny or a matt surface needs (its PMREM generator, MIT) the first time a car part is drawn.
// Used only by the car's own materials (material.envMap), never as the scene's environment: the city, the people and
// the other vehicles draw exactly as before.
//
//import { carEnv } from "./env.js"; material.envMap = carEnv;
import * as THREE from "three";

const W = 512, H = 256;
// (the sun's bearing and height: from the south west, 50 degrees up, the side the body's baked light has always come
// from; north is -z and east +x, as the car layer's glare reads a compass bearing)
const SUN_AZ = 225 * Math.PI / 180, SUN_EL = 50 * Math.PI / 180;
const SUN = new THREE.Vector3(Math.sin(SUN_AZ) * Math.cos(SUN_EL), Math.sin(SUN_EL), -Math.cos(SUN_AZ) * Math.cos(SUN_EL));

// a fixed hash (the same picture on every run)
const hash = n => { const s = Math.sin(n * 127.1 + 311.7) * 43758.5453; return s - Math.floor(s); };

let made = null;
/** the car's light map, made once and shared by every car material */
export function carEnv() {
  if (made) return made;
  const data = new Uint16Array(W * H * 4), toHalf = THREE.DataUtils.toHalfFloat;
  // the skyline: building fronts in runs of a few degrees, each its own height (5 to 26 degrees over the horizon), shade
  // and window grid
  const runs = [];
  for (let u = 0, k = 0; u < 1; k++) {
    const w = 0.012 + 0.03 * hash(k);
    runs.push({ u0: u, u1: u + w, top: (7 + 28 * hash(k + 40) ** 1.3) * Math.PI / 180, shade: 0.55 + 0.45 * hash(k + 80), warm: hash(k + 120) });
    u += w;
  }
  const d = new THREE.Vector3();
  for (let j = 0; j < H; j++) {
    // (row 0 straight down, the last straight up, as three.js reads an equirectangular map)
    const el = (j + 0.5) / H * Math.PI - Math.PI / 2;
    for (let i = 0; i < W; i++) {
      const u = (i + 0.5) / W, az = (u - 0.5) * Math.PI * 2;
      d.set(Math.cos(az) * Math.cos(el), Math.sin(el), Math.sin(az) * Math.cos(el));
      let r, g, b;
      if (el < 0) {
        // the road and the pavements: a warm grey, lighter toward the horizon where the street is lit
        const t = Math.min(1, -el / 0.6);
        const k = 0.26 - 0.12 * t;
        r = k; g = k * 0.98; b = k * 0.95;
      } else {
        // the sky: pale at the horizon, a clear blue overhead
        const t = Math.min(1, el / (Math.PI / 2)) ** 0.6;
        r = 0.78 - 0.4 * t; g = 0.86 - 0.36 * t; b = 1.0 - 0.2 * t;
        // the sun and its glow
        const c = d.dot(SUN);
        if (c > 0.9985) { r = 260; g = 250; b = 225; }
        else if (c > 0.9) { const k = ((c - 0.9) / 0.0994) ** 6 * 4; r += k; g += k * 0.95; b += k * 0.85; }
        // the building fronts round the horizon
        const run = runs.find(q => u >= q.u0 && u < q.u1);
        if (run && el < run.top) {
          const s = run.shade * (run.warm > 0.5 ? 1 : 0.9);
          r = 0.5 * s * (run.warm > 0.5 ? 1.08 : 0.92); g = 0.48 * s; b = 0.45 * s * (run.warm > 0.5 ? 0.9 : 1.1);
          // (their windows: a grid of darker, bluer panes reflecting the sky)
          const wx = ((u - run.u0) * 420) % 1, wy = (el * 30) % 1;
          if (wx > 0.25 && wx < 0.8 && wy > 0.3 && wy < 0.85) { r *= 0.82; g *= 0.86; b *= 0.95; }
          // (their sunlit faces brighter, on the sun's side)
          const lit = Math.max(0, Math.cos(az - Math.atan2(SUN.z, SUN.x)));
          r *= 0.8 + 0.6 * lit; g *= 0.8 + 0.6 * lit; b *= 0.8 + 0.6 * lit;
        }
      }
      const o = (j * W + i) * 4;
      data[o] = toHalf(r); data[o + 1] = toHalf(g); data[o + 2] = toHalf(b); data[o + 3] = toHalf(1);
    }
  }
  const t = new THREE.DataTexture(data, W, H, THREE.RGBAFormat, THREE.HalfFloatType);
  t.mapping = THREE.EquirectangularReflectionMapping;
  t.colorSpace = THREE.LinearSRGBColorSpace;
  t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearFilter; t.generateMipmaps = false;
  t.needsUpdate = true;
  t.name = "car:env";
  made = t;
  return t;
}
