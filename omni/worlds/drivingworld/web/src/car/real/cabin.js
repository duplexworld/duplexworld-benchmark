//the look upgrade "car" (src/core/upgrades.js, ?upgrade=car), inside: the cabin as a real modern
//saloon's ("it should look like a real car not a drawn rectangles"). Original code, made here. The
// same parts in the same places (src/car/cabin.js, its layout from src/car/spec.js and docs/research/car.md), drawn in
// lit materials (./materials.js: soft-touch plastic, fabric, leather, piano black, brushed metal) and reshaped:
//- the dashboard's section smoothed, its ends rounded, a brushed strip across its face; a hooded digital cluster
//behind the wheel (the gear and the indicators lit as the car's are; no speed of its own: the big screen keeps it);
//- slim vents in bright metal surrounds; the steering wheel as a real one (a leather rim, two spoke panels under the
//buttons, a twin lower spoke, a padded airbag cover);
//- slimmer A pillars in the roof lining's fabric, a lining that curves down to its edges, padded sun visors on their
//rods, an overhead console with lenses, a frameless rear-view mirror on its arm and mount;
//- door panels with a trim insert, a pull, a speaker grille and a chrome handle; seats with bolsters; carpet.
// Kept exactly: every control (car:ctl:*) where it was (their keys only rounded), the big screen and its stand, the
// mirrors' pictures, the hazard button, the gear plate, the lights, the windscreen's layer, the wheel's and the
// stalks' turning, the seat's moving.
//
//upgradeCabin(api, S, inner) (called by src/car/cabin.js buildCabin only when the switch is on)
import * as THREE from "three";
import { carMaterials } from "./materials.js";

const lerp = (a, b, t) => a + (b - a) * t;
// a rounded box (edges bevelled), its middle at the origin
function rbox(sx, sy, sz, r) {
  r = Math.min(r, sx / 2 - 1e-4, sy / 2 - 1e-4, sz / 2 - 1e-4);
  const s = new THREE.Shape(), w = sx / 2 - r, h = sy / 2 - r;
  s.moveTo(-w, -sy / 2); s.lineTo(w, -sy / 2); s.quadraticCurveTo(sx / 2, -sy / 2, sx / 2, -h); s.lineTo(sx / 2, h); s.quadraticCurveTo(sx / 2, sy / 2, w, sy / 2);
  s.lineTo(-w, sy / 2); s.quadraticCurveTo(-sx / 2, sy / 2, -sx / 2, h); s.lineTo(-sx / 2, -h); s.quadraticCurveTo(-sx / 2, -sy / 2, -w, -sy / 2);
  const g = new THREE.ExtrudeGeometry(s, { depth: Math.max(0.0005, sz - 2 * r), bevelEnabled: true, bevelThickness: r, bevelSize: r * 0.9, bevelOffset: -r * 0.9, bevelSegments: 3, curveSegments: 6 });
  g.translate(0, 0, -(sz - 2 * r) / 2);
  g.computeVertexNormals();
  return g;
}
const superLoop = (a, b, p, n) => Array.from({ length: n }, (_, i) => {
  const t = (i / n) * Math.PI * 2, c = Math.cos(t), s = Math.sin(t);
  return [a * Math.sign(c) * Math.abs(c) ** (2 / p), b * Math.sign(s) * Math.abs(s) ** (2 / p)];
});
// a shell through outlines at depths, capped at the last
function shell(loops) {
  const N = loops[0][0].length, pos = [], idx = [];
  for (const [loop, z] of loops) for (const [x, y] of loop) pos.push(x, y, z);
  for (let r = 0; r + 1 < loops.length; r++) for (let i = 0; i < N; i++) { const a = r * N + i, b = r * N + (i + 1) % N, c = a + N, d = b + N; idx.push(a, b, c, b, d, c); }
  const last = loops[loops.length - 1], ctr = pos.length / 3;
  pos.push(last[0].reduce((t, p) => t + p[0], 0) / N, last[0].reduce((t, p) => t + p[1], 0) / N, last[1]);
  for (let i = 0; i < N; i++) idx.push(ctr, (loops.length - 1) * N + (i + 1) % N, (loops.length - 1) * N + i);
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}
// a grid surface from a function (u, v) => [x, y, z]
function surface(nu, nv, f) {
  const pos = [], uv = [], idx = [];
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) { pos.push(...f(i / nu, j / nv)); uv.push(i / nu, j / nv); }
  for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) { const a = j * (nu + 1) + i, b = a + 1, c = a + nu + 1, d = c + 1; idx.push(a, c, b, b, c, d); }
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(idx); g.computeVertexNormals();
  return g;
}

// the cluster's picture: two thin rings with their ticks, the gear in the middle, the indicators' arrows
function clusterPainter() {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas"); c.width = 512; c.height = 192;
  const g = c.getContext("2d"), tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  let key = "";
  function paint({ gear = "P", signal = null, hazard = false } = {}) {
    const k = `${gear}:${signal}:${hazard}`;
    if (k === key) return; key = k;
    g.fillStyle = "#04060a"; g.fillRect(0, 0, 512, 192);
    const ring = (cx, label) => {
      g.lineWidth = 3; g.strokeStyle = "#2b3a48"; g.beginPath(); g.arc(cx, 104, 74, Math.PI * 0.75, Math.PI * 2.25); g.stroke();
      g.strokeStyle = "#6fb3e8"; g.lineWidth = 2;
      for (let i = 0; i <= 12; i++) { const a = Math.PI * 0.75 + i / 12 * Math.PI * 1.5, r0 = i % 3 ? 66 : 60; g.beginPath(); g.moveTo(cx + Math.cos(a) * r0, 104 + Math.sin(a) * r0); g.lineTo(cx + Math.cos(a) * 72, 104 + Math.sin(a) * 72); g.stroke(); }
      g.fillStyle = "#7d8c99"; g.font = "16px sans-serif"; g.textAlign = "center"; g.fillText(label, cx, 170);
    };
    ring(100, "mph"); ring(412, "power");
    g.fillStyle = "#e8eef3"; g.font = "bold 64px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(gear, 256, 100);
    ["P", "R", "N", "D"].forEach((l, i) => { g.fillStyle = l === gear ? "#e8eef3" : "#3d4852"; g.font = "18px sans-serif"; g.fillText(l, 220 + i * 24, 158); });
    const arrow = (x, dir, on) => { g.fillStyle = on ? "#38d26a" : "#16301f"; g.beginPath(); g.moveTo(x + dir * 18, 30); g.lineTo(x, 16); g.lineTo(x, 44); g.closePath(); g.fill(); g.fillRect(dir > 0 ? x - 14 : x, 25, 14, 10); };
    arrow(206, -1, hazard || signal === "left"); arrow(306, 1, hazard || signal === "right");
    tex.needsUpdate = true;
  }
  return { tex, paint };
}

/**
 * @param {any} api   what buildCabin returns (restyled in place, its pose wrapped)
 * @param {any} S     the car's figures (src/car/spec.js CAR)
 * @param {any} inner buildCabin's layout and shape: { sh, Lay, W, D, T, column }
 */
export function upgradeCabin(api, S, inner) {
  const { group, wheel, controls } = api;
  const { sh, Lay, W, D, T, column } = inner;
  const M = carMaterials(S.paint), E = S.eye;
  const named = n => group.children.filter(o => o.name === n);
  const swap = (m, geo, mat) => { if (geo) { m.geometry.dispose(); m.geometry = geo; } if (mat) m.material = mat; return m; };
  const put = (geo, mat, x = 0, y = 0, z = 0, name = "car:trim", parent = group) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.name = name; parent.add(m); return m; };
  // (a part laid on a control, its look only: a ray from the eye passes through it to the control, as a click does)
  const decor = m => { m.raycast = () => {}; return m; };
  const drop = o => { o.parent?.remove(o); o.geometry?.dispose?.(); };

  // ---- the dashboard: the same section, smoothed and its ends rounded; a brushed strip across its face ---------------
  for (const m of named("car:dash")) {
    const prof = new THREE.Shape();
    prof.moveTo(S.cowlX - 0.01, T - 0.005);
    prof.bezierCurveTo(D + 0.32, T + 0.035, D + 0.12, T + 0.03, D + 0.05, T + 0.012);
    prof.bezierCurveTo(D + 0.01, T + 0.004, D - 0.004, T - 0.02, D, T - 0.06);
    prof.lineTo(D + 0.015, T - 0.2);
    prof.bezierCurveTo(D + 0.025, T - 0.27, D + 0.05, T - 0.33, D + 0.1, 0.55);
    prof.lineTo(S.cowlX - 0.02, 0.5);
    prof.closePath();
    const g = new THREE.ExtrudeGeometry(prof, { depth: W - 0.05, bevelEnabled: true, bevelThickness: 0.025, bevelSize: 0.008, bevelOffset: -0.008, bevelSegments: 4, curveSegments: 28 });
    g.translate(0, 0, -(W - 0.05) / 2);
    // (the ends swept forward into the doors)
    const p = g.attributes.position;
    for (let i = 0; i < p.count; i++) { const z = p.getZ(i) / (W / 2); p.setX(i, p.getX(i) + 0.05 * Math.abs(z) ** 6); }
    g.computeVertexNormals();
    swap(m, g, M.soft);
  }
  for (const m of named("car:dash-strip")) {
    swap(m, rbox(0.006, 0.014, W - 0.2, 0.003), M.brushed);
    m.position.set(D + 0.009, T - 0.115, 0);
  }
  // (a thin piano-black band over the strip, the dashboard's upper face)
  put(rbox(0.004, 0.03, W - 0.22, 0.002), M.piano, D + 0.005, T - 0.088, 0, "car:dash-trim");
  for (const m of named("car:glovebox")) swap(m, null, M.hard);
  for (const o of group.children.filter(o => !o.name && o.geometry?.parameters?.width === 0.01 && o.geometry?.parameters?.height === 0.12)) swap(o, null, M.hard);

  // ---- the cluster: a hooded screen behind the wheel --------------------------------------------------------------
  {
    const hood = new THREE.Shape();
    hood.moveTo(D + 0.16, T - 0.0);
    hood.quadraticCurveTo(D + 0.06, T + 0.075, D - 0.05, T + 0.022);
    hood.quadraticCurveTo(D - 0.058, T + 0.012, D - 0.052, T + 0.006);
    hood.quadraticCurveTo(D + 0.05, T + 0.052, D + 0.16, T - 0.02);
    hood.closePath();
    const hw = 0.4;
    const hg = new THREE.ExtrudeGeometry(hood, { depth: hw, bevelEnabled: true, bevelThickness: 0.02, bevelSize: 0.004, bevelOffset: -0.004, bevelSegments: 4, curveSegments: 16 });
    hg.translate(0, 0, E.z - hw / 2);
    put(hg, M.soft, 0, 0, 0, "car:cluster-hood");
    // (the panel behind it, piano black, and the picture)
    const back = put(rbox(0.012, 0.12, 0.34, 0.01), M.piano, D - 0.002, T - 0.04, E.z, "car:cluster");
    back.rotation.z = -0.25;
    const cl = clusterPainter();
    const scr = new THREE.Mesh(new THREE.PlaneGeometry(0.29, 0.1), new THREE.MeshBasicMaterial({ map: cl?.tex ?? null, color: cl ? 0xffffff : 0x05070a, fog: false }));
    scr.position.set(D - 0.0095, T - 0.04, E.z); scr.rotation.order = "YXZ"; scr.rotation.y = -Math.PI / 2; scr.rotation.x = -0.25; scr.name = "car:cluster-screen";
    // (it gives its own light: drawn after the night's dimming, as the big screen is, src/car/night.js)
    scr.renderOrder = 950; scr.material.transparent = true;
    group.add(scr);
    cl?.paint();
    const plainPose = api.pose;
    api.pose = (p = {}) => { plainPose(p); cl?.paint({ gear: p.gear ?? "D", signal: p.signal ?? null, hazard: !!p.hazard }); };
  }

  // ---- the vents: a slim dark mouth in a bright metal surround, two vanes ----------------------------------------
  for (const o of [...group.children]) {
    const q = o.geometry?.parameters;
    if (!o.name && o.geometry?.type === "BoxGeometry" && q && q.height === 0.005) drop(o);
  }
  for (const v of named("car:vent")) {
    const { x, y, z } = v.position;
    v.geometry.computeBoundingBox();
    const bb = v.geometry.boundingBox, w = bb.max.z - bb.min.z;
    swap(v, rbox(0.016, 0.042, w, 0.008), M.rubber);
    v.position.x = x - 0.002;
    const frame = put(rbox(0.012, 0.052, w + 0.012, 0.006), M.bright, x + 0.004, y, z, "car:vent-trim");
    void frame;
    for (const dy of [-0.008, 0.008]) put(rbox(0.012, 0.0035, w - 0.01, 0.0015), M.hard, x - 0.008, y + dy, z, "car:vent-vane");
    put(rbox(0.006, 0.014, 0.006, 0.002), M.bright, x - 0.011, y, z + w / 2 - 0.02, "car:vent-tab");
  }
  for (const m of named("car:hazard-button")) swap(m, null, M.piano);

  // ---- the centre console, the floor, the cup holders ------------------------------------------------------------
  for (const m of named("car:console")) swap(m, rbox(0.82, 0.2, 0.26, 0.06), M.hard);
  for (const m of named("car:armrest")) swap(m, rbox(0.3, 0.07, 0.24, 0.03), M.leather);
  put(rbox(0.5, 0.006, 0.2, 0.003), M.piano, D - 0.36, 0.602, 0, "car:console-top");
  for (const m of named("car:floor")) swap(m, null, M.carpet);
  for (const m of named("car:cup-holder")) swap(m, null, M.rubber);
  for (const o of group.children.filter(o => !o.name && o.geometry?.type === "TorusGeometry")) swap(o, null, M.brushed);
  for (const m of named("car:window-switch")) swap(m, null, M.piano);
  for (const n of ["car:pedal-brake", "car:pedal-accelerator"]) for (const m of named(n)) swap(m, null, M.brushed);

  // ---- the steering wheel: leather rim, spoke panels, a twin lower spoke, a padded hub -------------------------------
  {
    const R = S.steeringWheelDiameter / 2;
    for (const o of [...wheel.children]) if (!o.name.startsWith("car:ctl:")) drop(o);
    const rim = new THREE.TorusGeometry(R, 0.0165, 16, 96).scale(1, 1, 1.4).rotateY(Math.PI / 2);
    put(rim, M.leather, 0, 0, 0, "car:wheel-rim", wheel);
    // (the two side spokes: panels behind the buttons, their faces 2 cm toward the driver from the rim's middle plane)
    for (const sd of [-1, 1]) {
      const s = new THREE.Shape();
      s.moveTo(0.045, -0.04); s.lineTo(0.15, -0.03); s.quadraticCurveTo(R + 0.005, -0.028, R + 0.004, 0.0); s.quadraticCurveTo(R + 0.005, 0.03, 0.15, 0.032);
      s.lineTo(0.05, 0.04); s.quadraticCurveTo(0.035, 0.0, 0.045, -0.04);
      const g = new THREE.ExtrudeGeometry(s, { depth: 0.01, bevelEnabled: true, bevelThickness: 0.003, bevelSize: 0.003, bevelSegments: 2, curveSegments: 10 });
      g.rotateY(-Math.PI / 2).translate(-0.006, 0, 0);
      if (sd < 0) g.scale(1, 1, -1);
      put(g, M.hard, 0, 0, 0, "car:wheel-spoke", wheel);
      put(rbox(0.004, 0.004, 0.11, 0.0015), M.brushed, -0.02, 0.036, sd * 0.11, "car:wheel-spoke", wheel);
    }
    // (the lower spoke: one panel from the hub down to the rim, narrowing, a bright inlay down its middle)
    {
      const s = new THREE.Shape();
      s.moveTo(-0.04, -0.035); s.lineTo(0.04, -0.035); s.quadraticCurveTo(0.03, -R + 0.03, 0.024, -R - 0.004); s.lineTo(-0.024, -R - 0.004); s.quadraticCurveTo(-0.03, -R + 0.03, -0.04, -0.035);
      const g = new THREE.ExtrudeGeometry(s, { depth: 0.01, bevelEnabled: true, bevelThickness: 0.003, bevelSize: 0.003, bevelSegments: 2, curveSegments: 10 });
      g.rotateY(-Math.PI / 2).translate(-0.004, 0, 0);
      put(g, M.hard, 0, 0, 0, "car:wheel-spoke", wheel);
      put(rbox(0.004, R - 0.09, 0.008, 0.002), M.brushed, -0.017, -(R + 0.04) / 2 - 0.01, 0, "car:wheel-spoke", wheel);
    }
    // (the hub: the airbag's cover, a padded rounded shape whose face sits just behind the horn's)
    const loops = [];
    for (let k = 0; k <= 6; k++) { const t = k / 6, sc = Math.sqrt(1 - (t * 0.85) ** 2); loops.push([superLoop(0.068 * (0.75 + 0.25 * sc), 0.052 * (0.75 + 0.25 * sc), 4, 40), 0.057 * t]); }
    const pad = shell(loops).rotateY(-Math.PI / 2);
    // (in the pad's own frame x across, y up, z toward the driver: turned so z becomes the wheel's -x)
    put(pad, M.soft, 0, 0, 0, "car:wheel-hub", wheel);
    put(new THREE.CylinderGeometry(0.06, 0.07, 0.05, 24).rotateZ(Math.PI / 2), M.hard, 0.02, 0, 0, "car:wheel-hub", wheel);
  }
  // the column's shroud
  for (const o of column.children) if (o !== wheel && o.isMesh) swap(o, null, M.hard);
  for (const st of Object.values(api.stalks)) st.traverse(o => { if (o.isMesh && !o.name.startsWith("car:ctl:")) o.material = M.hard; });

  // ---- the controls: their keys rounded (the same places, sizes and colours) ---------------------------------------
  for (const [id, c] of controls) {
    const g = c.mesh.geometry, q = g.parameters;
    if (c.mesh.userData.visor) continue;
    if (g.type === "BoxGeometry" && q) swap(c.mesh, rbox(q.width, q.height, q.depth, Math.min(q.width, q.height, q.depth) * 0.45));
    void id;
  }
  // the horn's face: a rounded plate on the hub
  { const h = controls.get("horn"); if (h) { const s = new THREE.Shape(); superLoop(0.052, 0.04, 4, 40).forEach(([a, b], i) => (i ? s.lineTo(a, b) : s.moveTo(a, b)));
    const g = new THREE.ExtrudeGeometry(s, { depth: 0.004, bevelEnabled: true, bevelThickness: 0.002, bevelSize: 0.002, bevelSegments: 2 }).rotateY(-Math.PI / 2).translate(0.002, 0, 0);
    // (the shape's x across the wheel: turned so it lies in the wheel's y-z plane)
    swap(h.mesh, g); } }

  // ---- round the windscreen: slimmer A pillars in the lining's fabric, the lining curving down at its edges, the
  // header, padded visors on their rods, the overhead console, the rear-view mirror -----------------------------------
  {
    const houseRow = x => ({ y: sh.roof(x) - 0.03, z: sh.glassHalf(x, 0.95) - 0.03, zb: sh.glassHalf(x, 0) - 0.03, yb: sh.glassBottom(x) });
    const pillars = named("car:a-pillar");
    pillars.forEach((m, i) => {
      const side = i === 0 ? -1 : 1, pts = [];
      for (let k = 0; k <= 16; k++) {
        const x = S.cowlX - 0.01 - k * (S.cowlX - S.roofFrontX + 0.02) / 16, r = houseRow(x), v = k / 16;
        pts.push(new THREE.Vector3(x - 0.02, lerp(r.yb + 0.02, r.y, v), side * lerp(r.zb, r.z, v)));
      }
      const curve = new THREE.CatmullRomCurve3(pts), N = 40, NS = 14, pos = [], idx = [];
      for (let k = 0; k <= N; k++) {
        const t = k / N, p = curve.getPoint(t), T0 = curve.getTangent(t);
        const inward = new THREE.Vector3(-0.3 - p.x, 1.05 - p.y, -p.z).normalize();
        const across = new THREE.Vector3().crossVectors(T0, inward).normalize();
        inward.crossVectors(across, T0).normalize();
        for (let j = 0; j < NS; j++) {
          const a = (j / NS) * Math.PI * 2, ca = Math.cos(a), sa = Math.sin(a);
          // (a flattened section: 10 cm across at the dash narrowing to 7 at the roof, 1.5 cm deep, its flat side on the glass)
          const wide = lerp(0.05, 0.036, t);
          const q = p.clone().addScaledVector(across, wide * Math.sign(ca) * Math.abs(ca) ** 0.45).addScaledVector(inward, 0.007 * Math.sign(sa) * Math.abs(sa) ** 0.6 * (sa > 0 ? 1 : 0.3) + 0.002);
          pos.push(q.x, q.y, q.z);
        }
      }
      for (let k = 0; k < N; k++) for (let j = 0; j < NS; j++) { const a = k * NS + j, b = k * NS + (j + 1) % NS, c = a + NS, d = b + NS; idx.push(a, c, b, b, c, d); }
      const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
      swap(m, g, M.headliner);
    });
    // the lining: under the roof from the windscreen's top back to the rear window, curving down to the side rails
    const x0 = S.roofRearX + 0.02, x1 = S.roofFrontX - 0.01;
    for (const m of named("car:headlining")) {
      const g = surface(30, 24, (u, v) => {
        const x = lerp(x1, x0, u), hz = sh.glassHalf(x, 0.95) - 0.02, z = (v * 2 - 1) * hz;
        return [x, sh.roof(x) - 0.04 - 0.05 * (z / hz) ** 4 - 0.006 * Math.sin(Math.PI * u), z];
      });
      m.position.set(0, 0, 0); swap(m, g, M.headliner);
    }
    for (const m of named("car:header")) {
      swap(m, new THREE.CapsuleGeometry(0.022, W - 0.3, 4, 16).rotateX(Math.PI / 2).scale(1.5, 1, 1), M.headliner);
      m.position.set(S.roofFrontX + 0.005, sh.roof(S.roofFrontX) - 0.05, 0);
    }
    // the visors: padded, rounded in plan, each on its rod with a clip (the same meshes: the controls turn them down)
    for (const id of ["visor-left", "visor-right"]) {
      const c = controls.get(id); if (!c) continue;
      const s = new THREE.Shape(), a = 0.13, b = 0.18, r = 0.045;
      s.moveTo(-a + r, -b); s.lineTo(a - r, -b); s.quadraticCurveTo(a, -b, a, -b + r); s.lineTo(a, b - r); s.quadraticCurveTo(a, b, a - r, b);
      s.lineTo(-a + 0.012, b); s.quadraticCurveTo(-a, b, -a, b - 0.012); s.lineTo(-a, -b + r); s.quadraticCurveTo(-a, -b, -a + r, -b);
      const g = new THREE.ExtrudeGeometry(s, { depth: 0.008, bevelEnabled: true, bevelThickness: 0.007, bevelSize: 0.006, bevelOffset: -0.006, bevelSegments: 4, curveSegments: 8 });
      g.rotateX(Math.PI / 2).translate(0, 0.004, 0);
      swap(c.mesh, g, M.headliner);
      decor(put(new THREE.CylinderGeometry(0.0055, 0.0055, 0.36, 10).rotateX(Math.PI / 2), M.headliner, 0.125, 0.003, 0, "car:visor-rod", c.mesh));
      decor(put(rbox(0.024, 0.016, 0.03, 0.006), M.hard, 0.125, 0.008, -Math.sign(c.base.z) * 0.19, "car:visor-clip", c.mesh));
      // (its underside: the vanity mirror's cover, a slightly darker panel, and a seam round the edge)
      decor(put(rbox(0.09, 0.004, 0.15, 0.002), M.headlinerDark, -0.01, -0.0115, 0, "car:visor-mirror", c.mesh));
      const seam = superLoop(a - 0.012, b - 0.012, 7, 64).map(([u, w]) => new THREE.Vector3(u, -0.0118, w));
      decor(put(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(seam, true), 64, 0.0012, 4, true), M.headlinerDark, 0, 0, 0, "car:visor-seam", c.mesh));
    }
    // the overhead console: a rounded pod in graphite, its two map lights' lenses (the reading lights, reshaped)
    for (const m of named("car:overhead-console")) {
      const loops = [];
      for (let k = 0; k <= 6; k++) { const t = k / 6, sc = 1 - 0.12 * t * t; loops.push([superLoop(0.09 * sc, 0.13 * sc, 4, 40), -0.03 * t]); }
      const g = shell(loops).rotateX(-Math.PI / 2);
      swap(m, g, M.hard); m.position.y = S.height - 0.064;
    }
    for (const m of named("car:reading-light")) { swap(m, new THREE.CylinderGeometry(0.016, 0.018, 0.004, 24)); m.position.y = S.height - 0.094; }
    for (const m of named("car:dome-light")) swap(m, rbox(0.17, 0.01, 0.1, 0.004));
    // the rear-view mirror: frameless, its back domed, on a ball and an arm to a mount on the glass
    const mv = Lay.mirror, turn = 0.14;
    for (const o of group.children.filter(o => !o.name && o.geometry?.type === "CylinderGeometry" && o.geometry.parameters.radiusTop === 0.007)) drop(o);
    for (const m of named("car:rear-view-mirror")) {
      const loops = [];
      for (let k = 0; k <= 8; k++) { const t = k / 8, sc = Math.sqrt(1 - (t * 0.86) ** 2); loops.push([superLoop((mv.w / 2 + 0.006) * (0.55 + 0.45 * sc), (mv.h / 2 + 0.006) * (0.45 + 0.55 * sc), 3.6, 48), 0.004 - 0.036 * t]); }
      const g = shell(loops).applyMatrix4(new THREE.Matrix4().makeRotationY(-Math.PI / 2 - turn));
      swap(m, g, M.piano);
      m.rotation.set(0, 0, 0); m.position.set(mv.x + 0.003, mv.y, mv.z);
      const back = new THREE.Vector3(0.04, 0, 0).applyAxisAngle(new THREE.Vector3(0, 1, 0), -turn).add(new THREE.Vector3(mv.x, mv.y, mv.z));
      put(new THREE.SphereGeometry(0.011, 14, 10), M.hard, back.x, back.y, back.z, "car:rear-view-mount");
      const top = new THREE.Vector3(S.roofFrontX + 0.075, sh.roof(S.roofFrontX + 0.075) - 0.03, -0.02);
      const arm = new THREE.CapsuleGeometry(0.008, back.distanceTo(top), 4, 10);
      const am = put(arm, M.hard, (back.x + top.x) / 2, (back.y + top.y) / 2, (back.z + top.z) / 2, "car:rear-view-mount");
      am.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), top.clone().sub(back).normalize());
      const mount = put(rbox(0.07, 0.03, 0.06, 0.012), M.hard, top.x, top.y + 0.01, top.z, "car:rear-view-mount");
      mount.rotation.z = Math.atan2(S.height - S.beltline, S.cowlX - S.roofFrontX);
    }
  }

  // ---- the doors: the top capping, the panel with a fabric insert, the pull and armrest, a speaker, the handle -------
  for (const side of [-1, 1]) {
    const zIn = side * (W / 2), byZ = arr => arr.find(m => Math.sign(m.position.z) === side);
    const top = byZ(named("car:door-top")); if (top) swap(top, rbox(1.9, 0.035, 0.1, 0.014), M.soft);
    const panel = byZ(named("car:door-panel"));
    if (panel) {
      swap(panel, rbox(1.7, 0.4, 0.04, 0.018), M.hard);
      put(rbox(0.75, 0.13, 0.012, 0.03), M.seat, -0.25, S.beltline - 0.15, zIn - side * 0.022, "car:door-insert");
      put(rbox(0.75, 0.006, 0.006, 0.002), M.brushed, -0.25, S.beltline - 0.078, zIn - side * 0.023, "car:door-trim");
      // (the speaker low at the front, its grille dark with a bright ring)
      const spk = put(new THREE.CylinderGeometry(0.075, 0.075, 0.008, 32).rotateX(Math.PI / 2), M.rubber, 0.18, S.beltline - 0.43, zIn - side * 0.021, "car:door-speaker");
      void spk;
      put(new THREE.TorusGeometry(0.076, 0.004, 6, 32), M.brushed, 0.18, S.beltline - 0.43, zIn - side * 0.024, "car:door-speaker");
      // (the inner handle, bright, in a dark recess, ahead of the armrest)
      put(rbox(0.11, 0.035, 0.01, 0.008), M.piano, 0.16, S.beltline - 0.1, zIn - side * 0.021, "car:door-handle");
      put(rbox(0.07, 0.014, 0.012, 0.006), M.bright, 0.16, S.beltline - 0.1, zIn - side * 0.026, "car:door-handle");
      // (the map pocket's lip, low along the door)
      put(rbox(0.6, 0.03, 0.05, 0.012), M.hard, -0.1, S.beltline - 0.52, zIn - side * 0.04, "car:door-pocket");
    }
    const arm = byZ(named("car:door-armrest")); if (arm) swap(arm, rbox(0.38, 0.055, 0.1, 0.025), M.leather);
  }

  // ---- the seats: bolstered cushions and backs, rounded head restraints (the same meshes; the driver's still moves)
  for (const m of named("car:seat")) {
    m.geometry.computeBoundingBox();
    const b = m.geometry.boundingBox, sx = b.max.x - b.min.x, sy = b.max.y - b.min.y, sz = b.max.z - b.min.z;
    const g = rbox(sx, sy, sz, Math.min(sx, sy, sz) * 0.45);
    // (the bolsters: the sides raised toward the occupant)
    const p = g.attributes.position;
    for (let i = 0; i < p.count; i++) { const z = p.getZ(i) / (sz / 2), lift = 0.25 * Math.max(0, Math.abs(z) - 0.6) / 0.4; if (sx > sy) p.setY(i, p.getY(i) + lift * sy * 0.6 * Math.sign(p.getY(i) + 1e-6)); else p.setX(i, p.getX(i) + lift * sx * 0.5); }
    g.computeVertexNormals();
    swap(m, g, sz > 1 ? M.seat : M.leather);
  }
  // the screen's stand and its frame are the screen's own (src/car/bigscreen.js); everything else unlit left as it was
}
