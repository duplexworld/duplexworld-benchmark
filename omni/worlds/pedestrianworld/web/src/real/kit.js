// the real Midtown's kit pieces made here, for the street things today's models do not have: a LinkNYC kiosk
// and a stop sign. Each is a few boxes and cylinders with their colours and light baked into the vertices (front and
// top brighter, the sun's side warmer), drawn unlit and instanced like the pieces from today's models. A model's +z
// is its front.
import * as THREE from "three";

function merge(parts) {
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

// LinkNYC: a slim steel pillar about 2.9 m tall with a screen on each face and a pale top
export function linknycGeometry() {
  return merge([
    { geo: new THREE.BoxGeometry(0.86, 2.9, 0.3).translate(0, 1.45, 0), hex: 0x6c7277 },
    { geo: new THREE.BoxGeometry(0.66, 1.25, 0.02).translate(0, 1.85, 0.16), hex: 0x2e6c8f },
    { geo: new THREE.BoxGeometry(0.66, 1.25, 0.02).translate(0, 1.85, -0.16), hex: 0x2e6c8f },
    { geo: new THREE.BoxGeometry(0.88, 0.08, 0.32).translate(0, 2.94, 0), hex: 0xd9dcdc },
  ]);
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
