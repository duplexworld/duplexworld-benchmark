// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/kit.js; adapted: a yield sign, a bike rack and a drinking fountain added, LinkNYC left out.
// N10, the real Midtown's kit pieces made here, for the street things today's models do not have: a stop sign; and
// California's (C04): a yield sign, a bike rack and a drinking fountain. Each is a few boxes and cylinders with their colours and light baked into the vertices (front and
// top brighter, the sun's side warmer), drawn unlit and instanced like the pieces from today's models. A model's +z
// is its front.
import * as THREE from "three";

export function merge(parts) {
  const pos = [], col = [];
  for (const { geo, hex } of parts) {
    const g = geo.index ? geo.toNonIndexed() : geo;
    const P = g.getAttribute("position"), N = g.getAttribute("normal"), c = new THREE.Color(hex);
    for (let i = 0; i < P.count; i++) {
      pos.push(P.getX(i), P.getY(i), P.getZ(i));
      const f = 0.7 + 0.22 * Math.max(0, N.getZ(i)) + 0.16 * Math.max(0, N.getY(i)) + 0.1 * Math.max(0, -N.getX(i));
      col.push(c.r * f, c.g * f, c.b * f);
    }
    g.dispose();
    if (g !== geo) geo.dispose();
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  out.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  out.setAttribute("aTint", new THREE.Float32BufferAttribute(new Float32Array(pos.length / 3), 1));
  return out;
}

// a stop sign: a grey pole with a red octagon, white-rimmed, facing +z
export function stopGeometry() {
  const octagon = r => new THREE.CylinderGeometry(r, r, 0.03, 8).rotateX(Math.PI / 2).rotateZ(Math.PI / 8);
  return merge([
    { geo: new THREE.CylinderGeometry(0.035, 0.035, 2.6, 6).translate(0, 1.3, 0), hex: 0x8a8d8f },
    { geo: octagon(0.39).translate(0, 2.35, 0.03), hex: 0xf3f0ea },
    { geo: octagon(0.34).translate(0, 2.35, 0.05), hex: 0xc0302a },
  ]);
}

// C04: a yield sign: a grey pole with a white-rimmed red triangle, point down, facing +z
export function yieldGeometry() {
  const tri = r => new THREE.CylinderGeometry(r, r, 0.03, 3).rotateX(Math.PI / 2).rotateZ(Math.PI / 2);
  return merge([
    { geo: new THREE.CylinderGeometry(0.035, 0.035, 2.4, 6).translate(0, 1.2, 0), hex: 0x8a8d8f },
    { geo: tri(0.5).translate(0, 2.2, 0.03), hex: 0xc0302a },
    { geo: tri(0.3).translate(0, 2.2, 0.05), hex: 0xf3f0ea },
  ]);
}

// C04: a bike rack: three steel hoops in a row on a low rail, along x
export function bikeRackGeometry() {
  const hoop = x => new THREE.TorusGeometry(0.38, 0.025, 4, 10, Math.PI).translate(x, 0.05, 0);
  return merge([
    { geo: new THREE.BoxGeometry(1.7, 0.05, 0.06).translate(0, 0.03, 0), hex: 0x6f7477 },
    { geo: hoop(-0.6), hex: 0x8c9194 }, { geo: hoop(0), hex: 0x8c9194 }, { geo: hoop(0.6), hex: 0x8c9194 },
  ]);
}

// C04: a drinking fountain: a steel post with a basin, its spout to +z
export function fountainGeometry() {
  return merge([
    { geo: new THREE.CylinderGeometry(0.12, 0.15, 0.85, 8).translate(0, 0.425, 0), hex: 0x7c8287 },
    { geo: new THREE.CylinderGeometry(0.24, 0.18, 0.12, 10).translate(0, 0.9, 0.05), hex: 0x9aa1a6 },
    { geo: new THREE.BoxGeometry(0.04, 0.08, 0.12).translate(0, 0.98, 0.1), hex: 0x55595c },
  ]);
}
