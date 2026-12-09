// C07, the car's body, made here in code (original: no real make, badge, grille or shape copied), to the figures of a
// typical mid-size saloon (src/car/spec.js, from docs/research/car.md); C09, in detail:
// the body lofted from sections along it (the bonnet, the belt, the boot, the bumpers, the wheel arches cut and lined,
// the nose and tail rounded in plan and the sides drawn in toward the roof), the glasshouse in tinted glass the seats
// show through, the roof skin and the pillars, door seams and handles, the side mirrors on their arms, a grille and a
// lower intake, the number plates (made-up text in our own lettering), the lamp units (headlamps with their daytime
// strip, tail lamps round the corners, indicators, brake lamps and the high-mounted one, reverse lamps, side markers,
// the plate lamp, fog lamps) at the heights FMVSS 108 allows; four wheels (a lathe-turned tyre, a ten-spoke rim, the
// brake disc and calliper) that turn with the speed and the front two that steer; the wipers on the windscreen; a
// shadow on the road. Drawn the city's way: unlit, the light baked into the vertex colours (a sun from the south west
// and the sky, and on the paint a sky's sheen), so it sits in the same picture as the tiles.
//
//const body = buildBody(SPEC); scene.add(body.group);
//body.pose({ steerRad, wheelTurn, lamps: { head, high, brake, left, right, reverse, fog, parking }, wiperAngle });
//body.inside(on); body.windows({ driver: 30 }); body.detail(near)
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { GLASS } from "./spec.js";
import { upgraded } from "../core/upgrades.js";
import { upgradeBody } from "./real/body.js";

const SUN = new THREE.Vector3(-0.45, 0.8, 0.4).normalize();
// paint the light into a geometry's vertex colours: the sky's share, the sun's on faces toward it (each face flat)
export function bake(geo, hex, { ambient = 0.62, sun = 0.42, glow = false } = {}) {
  const g = geo.index ? geo.toNonIndexed() : geo;
  g.computeVertexNormals();
  return paint(g, hex, { ambient, sun, glow, sheen: 0 });
}
// C09: the same, shaded smooth over the shape (its normals averaged at shared corners), with a sky's sheen on paint:
// brighter where the surface faces up to the sky, a little darker where it faces the road
export function bakeSmooth(geo, hex, { ambient = 0.6, sun = 0.4, sheen = 0.18 } = {}) {
  geo.computeVertexNormals();
  return paint(geo, hex, { ambient, sun, glow: false, sheen });
}
function paint(g, hex, { ambient, sun, glow, sheen }) {
  const n = g.attributes.normal, c = new THREE.Color(hex), out = new Float32Array(n.count * 3);
  for (let i = 0; i < n.count; i++) {
    const nx = n.getX(i), ny = n.getY(i), nz = n.getZ(i);
    const k = glow ? 1 : ambient + sun * Math.max(0, nx * SUN.x + ny * SUN.y + nz * SUN.z) + 0.08 * ny
      + sheen * (Math.max(0, ny) ** 3 - 0.35 * Math.max(0, -ny));
    out[i * 3] = c.r * k; out[i * 3 + 1] = c.g * k; out[i * 3 + 2] = c.b * k;
  }
  g.setAttribute("color", new THREE.BufferAttribute(out, 3));
  return g;
}
export const flat = (extra = {}) => new THREE.MeshBasicMaterial({ vertexColors: true, fog: true, ...extra });

const smooth = t => { const u = Math.max(0, Math.min(1, t)); return u * u * (3 - 2 * u); };
const lerp = (a, b, t) => a + (b - a) * t;

// ---- the shape, as functions of x (along the car, front +x) ------------------------------------------------------
// C09: every line from the car's figures (src/car/spec.js, docs/research/car.md section 5 and C09's additions): the
// overhangs (front 2.45 - frontAxle, rear the rest), the bonnet's height at its front edge (hoodHeight) and at the
// windscreen's foot (cowl), the belt, the boot's deck, the roof's front and back, the ground clearance under the sills
// C11: a side mirror's pose (side -1 the driver's, on the left; 1 the passenger's): the middle of its glass (x, y, z, in
// the car's frame), the glass's turn about the vertical (its face looks back, turned toward the driver's eye), the glass
// 0.17 by 0.095 m and the housing (depth, height, width) round it (docs/research/car.md section 12, FMVSS 111: no
// minimum size; the glass ours), and the arm's ends across the car. The glass's middle 0.09 m over the beltline and 0.13 m
// out from the body's side, on the front door 0.14 m behind its front edge (the passenger's 0.24 m, clear of
//the A pillar's foot as the driver sees it, 52 degrees to the right; both 6 cm further back, so the
// driver sees a gap between each mirror and its A pillar, not the housing pressed against it), as a saloon's mirror
// stands on its door (ours, to the published widths with mirrors: about 0.15 m a side, section 5), so the driver sees it
// whole through the side window over the door's top
export function sideMirror(S, side) {
  const HW = S.width / 2, out = HW + 0.13, eye = S.eye, x = S.mirrorX - (side > 0 ? 0.32 : 0.22), y = S.beltline + 0.09, z = side * out;
  // (turned so its face looks back and halfway toward the driver's eye: the eye sees all of it, and it looks back
  // along the car's side)
  const toEye = Math.atan2(Math.abs(eye.z - z), x - eye.x);
  const a = toEye * 0.6;
  // (C11: and the pivot it folds about, the arm's foot on the door, MIRROR_FOLD)
  return { x, y, z, yaw: -Math.PI / 2 - side * a, glass: [0.17, 0.095], housing: [0.08, 0.13, 0.215], armFrom: HW - 0.02, armTo: out - 0.08, armY: S.beltline + 0.002,
    pivot: [x + 0.06, S.beltline + 0.002, side * (HW - 0.02)] };
}
// C11: how far the side mirrors swing in, folded (about 70 degrees, back against the glass), and the turn of a side's
// mirror for a fold of f (0 out, 1 in)
export const MIRROR_FOLD = 1.2;
export const mirrorFoldTurn = (side, f) => -side * f * MIRROR_FOLD;
// C11: where the fuel filler is (on the right rear quarter, behind the rear door, over the wheel's arch: our call,
// docs/research/car.md section 16, the side varies by make) and its cover's size
export function fuelFiller(S) {
  const sh = shapeOf(S), x = S.rearDoorX - 0.24, y = S.beltline - 0.16;
  return { x, y, z: sh.halfWidth(x) + 0.004, r: 0.085 };
}

export function shapeOf(S) {
  const L2 = S.length / 2, HW = S.width / 2, axF = S.frontAxle, axR = S.frontAxle - S.wheelbase;
  const R = S.wheelRadius + 0.065; // (the arch's radius: the tyre and a hand's room round it)
  const sill = S.groundClearance + 0.055, cowlY = S.beltline - 0.03, noseX = L2 - 0.16, tailX = -L2 + 0.14;
  // the lower body's top: the nose rounded down, the bonnet rising to the cowl, the belt rising gently to the deck, the
  // boot's deck, the tail rounded down
  function top(x) {
    if (x >= noseX) return lerp(S.hoodHeight - 0.04, S.hoodHeight - 0.26, ((x - noseX) / (L2 - noseX)) ** 2);
    if (x >= S.cowlX) return lerp(cowlY, S.hoodHeight - 0.04, ((x - S.cowlX) / (noseX - S.cowlX)) ** 1.5);
    if (x >= S.deckX) return lerp(cowlY, S.deckHeight - 0.01, (S.cowlX - x) / (S.cowlX - S.deckX));
    if (x >= tailX) return lerp(S.deckHeight - 0.01, S.deckHeight - 0.02, (S.deckX - x) / (S.deckX - tailX));
    return lerp(S.deckHeight - 0.02, S.deckHeight - 0.16, ((tailX - x) / (tailX + L2)) ** 2);
  }
  // its bottom: the bumpers' lower edges rising to the ends, the sills, and the wheel arches cut up into it
  function bottom(x) {
    let y = sill;
    if (x > axF + R) y = lerp(sill, sill + 0.06, smooth((x - axF - R) / (L2 - axF - R)));
    if (x < axR - R) y = lerp(sill, sill + 0.13, smooth((axR - R - x) / (axR - R + L2)));
    for (const ax of [axF, axR]) { const d = x - ax; if (Math.abs(d) <= R) y = Math.max(y, S.wheelRadius + Math.sqrt(R * R - d * d)); }
    return y;
  }
  // its half width: the sides parallel between the axles, the nose and the tail rounded in plan
  function halfWidth(x) {
    if (x > axF) return HW * (1 - 0.1 * ((x - axF) / (L2 - axF)) ** 2.2);
    if (x < axR) return HW * (1 - 0.085 * ((axR - x) / (axR + L2)) ** 2.4);
    return HW;
  }
  // the glasshouse: the windscreen up from the cowl, the roof, the rear window down to the deck
  const roofY = S.height - 0.006; // (the roof skin over the glass, 6 mm out: its top the car's height)
  function roof(x) {
    if (x >= S.roofFrontX) { const u = (S.cowlX - x) / (S.cowlX - S.roofFrontX); return lerp(cowlY, roofY - 0.02, 1 - (1 - u) ** 1.35); }
    if (x >= S.roofRearX) { const u = (x - S.roofRearX) / (S.roofFrontX - S.roofRearX); return roofY - 0.02 + 0.02 * Math.sin(Math.PI * u); }
    const u = (S.roofRearX - x) / (S.roofRearX - S.deckX);
    return lerp(roofY - 0.02, S.deckHeight - 0.01, u ** 1.25);
  }
  // (the glass's foot on the body's shoulder, 0.92 of the way up its side, where the side is still near upright; its
  // half width there a hair inside the paint; up the glass it draws in to the roof's edge, the tumblehome)
  const sh = { L2, HW, axF, axR, R, sill, top, bottom, halfWidth, roof };
  const glassBottom = x => { const yb = bottom(x), yt = top(x); return (yb + yt) / 2 + 0.92 * (yt - yb) / 2; };
  sh.glassBottom = glassBottom;
  const surf = surfaceOf(sh);
  const glassHalf = (x, v) => lerp(surf.zAt(x, glassBottom(x)) - 0.006, HW - 0.27, v);
  return Object.assign(sh, { glassHalf, surf });
}

// a section of the lower body at x: a rounded box (a superellipse), drawn in a little toward the top (the tumblehome)
// and tucked at the bottom (the rocker); N points round it, from the bottom middle, z = half width at each
// (C09: a crisp shoulder over near-upright sides, P_TOP; the sills rounded under, P_BOTTOM)
const P_TOP = 9, P_BOTTOM = 4;
const draw = v => 1 - 0.07 * Math.max(0, v) ** 2 - 0.035 * Math.max(0, -v) ** 3;
function sectionOf(sh, x, scale = 1) {
  const yb = sh.bottom(x), yt = sh.top(x), yc = (yb + yt) / 2;
  return { yc, hh: (yt - yb) / 2 * scale, hw: sh.halfWidth(x) * scale };
}
function bodySection(sh, x, N, scale = 1) {
  const { yc, hh, hw } = sectionOf(sh, x, scale);
  const out = [];
  for (let i = 0; i < N; i++) {
    const t = -Math.PI / 2 + (i / N) * Math.PI * 2, c = Math.cos(t), s = Math.sin(t), p = s > 0 ? P_TOP : P_BOTTOM;
    const v = Math.sign(s) * Math.abs(s) ** (2 / p);
    const z = hw * Math.sign(c) * Math.abs(c) ** (2 / p) * draw(v);
    out.push([z, yc + hh * v]);
  }
  return out;
}
// the body's surface: its half width at (x, y) (0 above or below it), and the nose's and the tail's furthest x at (y, z)
export function surfaceOf(sh) {
  const zAt = (x, y) => {
    const { yc, hh, hw } = sectionOf(sh, x), v = (y - yc) / hh;
    if (Math.abs(v) >= 1) return 0;
    const p = v > 0 ? P_TOP : P_BOTTOM;
    return hw * (1 - Math.abs(v) ** p) ** (1 / p) * draw(v);
  };
  const endAt = (y, z, dir) => { let x = dir * sh.L2; while (Math.abs(x) > 1 && zAt(x, y) < Math.abs(z)) x -= dir * 0.002; return x; };
  // (the outward normal of the side at (x, y), side -1 or +1, from the surface's slopes)
  const normalAt = (x, y, side) => {
    const e = 0.01, dzdx = (zAt(x + e, y) - zAt(x - e, y)) / (2 * e), dzdy = (zAt(x, y + e) - zAt(x, y - e)) / (2 * e);
    const n = new THREE.Vector3(-dzdx * side, -dzdy, 1).normalize();
    n.z *= side; n.x *= 1; return n;
  };
  return { zAt, noseAt: (y, z) => endAt(y, z, 1), tailAt: (y, z) => endAt(y, z, -1), normalAt };
}
// a section of the glasshouse at x: up the side from the foot (inside the body) to the roof's edge, rounded over it
function glassSection(sh, x, N) {
  const yb = sh.glassBottom(x), yt = sh.roof(x), out = [];
  // (N points: the right side up, the roof across, the left side down; the foot closes it inside the body)
  const side = Math.floor(N * 0.3), over = N - 2 * side;
  for (let i = 0; i < side; i++) { const v = i / side; out.push([sh.glassHalf(x, v * 0.92), lerp(yb, yt - 0.05, v)]); }
  for (let i = 0; i <= over; i++) {
    const a = (i / over) * Math.PI, hz = sh.glassHalf(x, 0.92 + 0.08 * Math.sin(a));
    const c = Math.cos(a);
    out.push([hz * Math.sign(c) * Math.abs(c) ** 0.45, yt - 0.05 + 0.05 * Math.sin(a) ** 0.6]);
  }
  for (let i = side - 1; i > 0; i--) { const v = i / side; out.push([-sh.glassHalf(x, v * 0.92), lerp(yb, yt - 0.05, v)]); }
  return out;
}
// a loft through sections (each a loop of [z, y] at its x), closed round, capped at both ends by a fan
function loft(xs, sectionAt, { capStart = true, capEnd = true, closed = true } = {}) {
  const rows = xs.map(x => sectionAt(x)), N = rows[0].length;
  const pos = [], idx = [];
  for (let r = 0; r < rows.length; r++) for (const [z, y] of rows[r]) pos.push(xs[r], y, z);
  const M = closed ? N : N - 1;
  for (let r = 0; r + 1 < rows.length; r++) for (let i = 0; i < M; i++) {
    const a = r * N + i, b = r * N + (i + 1) % N, c = (r + 1) * N + i, d = (r + 1) * N + (i + 1) % N;
    // (wound so the outside faces out, the first row at the front)
    idx.push(a, c, b, b, c, d);
  }
  const cap = (r, flip) => {
    const ctr = pos.length / 3, row = rows[r];
    const cy = row.reduce((t, p) => t + p[1], 0) / N;
    pos.push(xs[r], cy, 0);
    for (let i = 0; i < N; i++) { const a = r * N + i, b = r * N + (i + 1) % N; if (flip) idx.push(ctr, b, a); else idx.push(ctr, a, b); }
  };
  if (capStart) cap(0, false);
  if (capEnd) cap(rows.length - 1, true);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  return { geo: g, rows, N };
}
// a band over part of a loft (its rows r0 to r1, its points j0 to j1 round each), pushed out by `out` metres along
// the section's own outward direction: the roof skin, the pillars, the window trim
function band(L, xs, r0, r1, j0, j1, out) {
  const pos = [], idx = [], W = j1 - j0 + 1;
  for (let r = r0; r <= r1; r++) {
    const row = L.rows[r], cy = row.reduce((t, p) => t + p[1], 0) / row.length;
    for (let j = j0; j <= j1; j++) {
      const [z, y] = row[(j + L.N) % L.N], dz = z, dy = y - cy, n = Math.hypot(dz, dy) || 1;
      pos.push(xs[r], y + dy / n * out, z + dz / n * out);
    }
  }
  for (let r = 0; r < r1 - r0; r++) for (let j = 0; j < W - 1; j++) {
    const a = r * W + j, b = a + 1, c = a + W, d = c + 1;
    idx.push(a, c, b, b, c, d);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  return g;
}
// the point on the lower body's side at (x, y), on the side `side` (-1 left, +1 right)
const sidePoint = (sh, x, y, side) => ({ z: side * sh.surf.zAt(x, y) });

// C09: the body's outline in plan at a height y, round one end (+1 the nose, -1 the tail) on the right side: from the
// middle of the end's face round the corner and back along the side; [x, z] points and their arc length from the
// middle (the lamps, the grille and the intakes are strips laid on it, so they follow the body's own curve)
function outlineAt(sh, y, end) {
  const pts = [], S = sh.surf, hw = sh.HW;
  for (let z = 0; z <= hw * 0.97; z += 0.01) { const x = end > 0 ? S.noseAt(y, z) : S.tailAt(y, z); if (Math.abs(x) <= 1) break; pts.push([x, z]); }
  const [lx] = pts[pts.length - 1];
  const stop = end > 0 ? sh.axF + sh.R + 0.05 : sh.axR - sh.R - 0.05;
  for (let x = lx - end * 0.01; end > 0 ? x > stop : x < stop; x -= end * 0.01) { const z = S.zAt(x, y); if (z > pts[pts.length - 1][1] - 0.02) pts.push([x, z]); }
  const s = [0];
  for (let i = 1; i < pts.length; i++) s.push(s[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  return { pts, s };
}
function onOutline(o, s, end, out) {
  const a = Math.abs(s);
  let i = 1;
  while (i < o.s.length - 1 && o.s[i] < a) i++;
  const u = Math.min(1, (a - o.s[i - 1]) / ((o.s[i] - o.s[i - 1]) || 1));
  const x = lerp(o.pts[i - 1][0], o.pts[i][0], u), z = lerp(o.pts[i - 1][1], o.pts[i][1], u);
  // (outward, in plan: the tangent turned away from the car)
  const tx = o.pts[i][0] - o.pts[i - 1][0], tz = o.pts[i][1] - o.pts[i - 1][1], n = Math.hypot(tx, tz) || 1;
  let nx = tz / n, nz = -tx / n;
  if (nx * end < 0 || (Math.abs(nx) < 1e-3 && nz < 0)) { nx = -nx; nz = -nz; }
  const sg = s < 0 ? -1 : 1;
  return [x + nx * out, z * sg + nz * sg * out];
}
// a strip on the body round an end, from arc length s0 to s1 (negative: the left side), between heights y0 and y1,
// `out` metres off the paint
function stripOn(sh, end, y0, y1, s0, s1, out = 0.004, rows = 3) {
  const ys = Array.from({ length: rows }, (_, k) => lerp(y0, y1, k / (rows - 1)));
  const os = ys.map(y => outlineAt(sh, y, end));
  const n = Math.max(2, Math.ceil(Math.abs(s1 - s0) / 0.015) + 1), pos = [], idx = [];
  for (let r = 0; r < rows; r++) for (let k = 0; k < n; k++) { const [x, z] = onOutline(os[r], lerp(s0, s1, k / (n - 1)), end, out); pos.push(x, ys[r], z); }
  for (let r = 0; r + 1 < rows; r++) for (let k = 0; k + 1 < n; k++) { const a = r * n + k, b = a + 1, c = a + n, d = c + 1; idx.push(a, b, c, b, d, c); }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}

// a rounded box (its edges bevelled), for the small parts
function roundBox(sx, sy, sz, r = 0.01) {
  const s = new THREE.Shape(), w = sx / 2 - r, h = sy / 2 - r;
  s.moveTo(-w, -sy / 2); s.lineTo(w, -sy / 2); s.quadraticCurveTo(sx / 2, -sy / 2, sx / 2, -h); s.lineTo(sx / 2, h); s.quadraticCurveTo(sx / 2, sy / 2, w, sy / 2);
  s.lineTo(-w, sy / 2); s.quadraticCurveTo(-sx / 2, sy / 2, -sx / 2, h); s.lineTo(-sx / 2, -h); s.quadraticCurveTo(-sx / 2, -sy / 2, -w, -sy / 2);
  const g = new THREE.ExtrudeGeometry(s, { depth: Math.max(0.001, sz - 2 * r), bevelEnabled: true, bevelThickness: r, bevelSize: r * 0.6, bevelSegments: 2, curveSegments: 4 });
  g.translate(0, 0, -(sz - 2 * r) / 2);
  return g;
}

// ---- the number plate: a made-up California-style plate in our own lettering ---------------------------------------
//C09 (decided under the delegated calls): the text "CAWORLD1", eight characters, one more than any
// California plate may carry (sequential or personalised, seven at most), so it is no real plate; white, the state's
// name across the top in red,
// the characters in dark blue, all drawn here with the page's own sans-serif, never the state's or anyone's typeface
export const PLATE = Object.freeze({ text: "CAWORLD1", widthM: 0.305, heightM: 0.152 });
function plateTexture() { return plateTextureFor(PLATE.text); }
// (the same plate with another made-up text, for the cars parked in a car park, web/src/real/layers/lot.js)
export function plateTextureFor(text) {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas"); c.width = 256; c.height = 128;
  const g = c.getContext("2d");
  g.fillStyle = "#f4f4ef"; g.fillRect(0, 0, 256, 128);
  g.strokeStyle = "#20304f"; g.lineWidth = 4; g.strokeRect(4, 4, 248, 120);
  g.fillStyle = "#b8282e"; g.font = "italic bold 26px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText("California", 128, 26);
  g.fillStyle = "#1c2a5a"; g.font = "bold 62px sans-serif"; g.fillText(String(text), 128, 82, 236);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 2;
  return t;
}

// ---- the build -------------------------------------------------------------------------------------------------------
export function buildBody(S) {
  const group = new THREE.Group();
  group.name = "car:body";
  const sh = shapeOf(S), L2 = sh.L2, W = S.width;
  // the parts in one colour each, merged into one mesh each (few draw calls)
  const parts = { paint: [], black: [], trim: [], chrome: [], rubber: [], interior: [], seat: [], mirror: [], mirrorArm: [], crease: [] };
  const add = (key, geo, x = 0, y = 0, z = 0, rx = 0, ry = 0, rz = 0) => {
    const g = geo;
    if (rx || ry || rz) g.applyMatrix4(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rx, ry, rz, "YXZ")));
    g.translate(x, y, z);
    parts[key].push(g);
    return g;
  };

  // the lower body: sections every few centimetres, closer at the ends and at the arches' edges (a near-vertical cut)
  const xs = [];
  for (let x = -L2; x <= L2 + 1e-6; x += 0.05) xs.push(+x.toFixed(4));
  for (const ax of [sh.axF, sh.axR]) for (const d of [-sh.R - 0.004, -sh.R + 0.004, sh.R - 0.004, sh.R + 0.004]) xs.push(ax + d);
  for (const d of [0.012, 0.03, 0.06, 0.1]) xs.push(L2 - d, -L2 + d);
  xs.sort((a, b) => a - b);
  const xsU = xs.filter((x, i) => i === 0 || x - xs[i - 1] > 0.002);
  // (the very ends rounded: the last few sections drawn in, so the nose and tail are round, not cut off)
  const endScale = x => { const d = Math.min(L2 - x, x + L2); return d >= 0.1 ? 1 : 0.86 + 0.14 * Math.sqrt(1 - (1 - d / 0.1) ** 2); };
  const NB = 40;
  const lower = loft(xsU, x => bodySection(sh, x, NB, endScale(x)));
  add("paint", lower.geo);

  // the glasshouse: tinted glass over the whole of it, the roof skin, the pillars and the trim laid over it
  const gx = [];
  const NG = 40;
  for (let k = 0; k <= NG; k++) gx.push(lerp(S.cowlX + 0.02, S.deckX - 0.01, k / NG));
  gx.reverse(); // (from the back to the front, as the lower body's rows run)
  const NGS = 30;
  const house = loft(gx, x => glassSection(sh, x, NGS));
  const glassGeo = house.geo;
  const glass = new THREE.Mesh(bakeSmooth(glassGeo, "#17222a", { ambient: 0.8, sun: 0.3, sheen: 0.45 }), flat({ transparent: true, opacity: 0.8, depthWrite: false }));
  glass.name = "car:glass"; glass.renderOrder = 2;
  const rowAt = x => gx.reduce((b, v, i) => (Math.abs(v - x) < Math.abs(gx[b] - x) ? i : b), 0);
  const sideN = Math.floor(NGS * 0.3), overN = NGS - 2 * sideN;
  // (round each section: 0 .. sideN-1 the right side up, sideN .. sideN+overN over the roof, then the left side down)
  const roofJ0 = sideN + 1, roofJ1 = sideN + overN - 1;
  add("paint", band(house, gx, rowAt(S.roofRearX + 0.02), rowAt(S.roofFrontX - 0.06), roofJ0, roofJ1, 0.006));
  // A pillars: round the corners from the cowl to the roof's front; C pillars: the side's back from the rear door to the
  // rear window, in paint; B pillars and the window surround in black
  const aR0 = rowAt(S.roofFrontX), aR1 = rowAt(S.cowlX + 0.02);
  add("black", band(house, gx, aR0, aR1, sideN - 3, sideN + 1, 0.007));
  add("black", band(house, gx, aR0, aR1, sideN + overN - 1, sideN + overN + 3, 0.007));
  const cR0 = rowAt(S.deckX), cR1 = rowAt(S.rearDoorX + 0.02);
  add("paint", band(house, gx, cR0, cR1, 0, sideN - 1, 0.006));
  add("paint", band(house, gx, cR0, cR1, sideN + overN + 1, NGS - 1, 0.006));
  const bR0 = rowAt(S.bPillarX - 0.05), bR1 = rowAt(S.bPillarX + 0.05);
  add("black", band(house, gx, bR0, Math.max(bR0 + 1, bR1), 0, sideN, 0.007));
  add("black", band(house, gx, bR0, Math.max(bR0 + 1, bR1), sideN + overN, NGS - 1, 0.007));
  // the roof's rails over the side windows, and the belt's trim under them
  const rR0 = rowAt(S.rearDoorX), rR1 = rowAt(S.roofFrontX - 0.02);
  add("black", band(house, gx, rR0, rR1, sideN - 1, sideN + 1, 0.0075));
  add("black", band(house, gx, rR0, rR1, sideN + overN - 1, sideN + overN + 1, 0.0075));
  for (const side of [-1, 1]) {
    const pts = [];
    for (let x = S.rearDoorX + 0.02; x <= S.cowlX - 0.02; x += 0.05) {
      const p = sidePoint(sh, x, sh.top(x) - 0.03, side);
      pts.push(new THREE.Vector3(x, sh.top(x) - 0.025, p.z + side * 0.004));
    }
    add("trim", new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), pts.length * 2, 0.011, 4, false));
  }

  // seams on the paint: the doors' cuts (front door, rear door, the B pillar between), the bonnet's and the boot's
  // edges, the fuel flap; door handles; the sills' black trim
  const seam = (pts, r = 0.0045) => add("black", new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), Math.max(4, pts.length * 2), r, 3, false));
  for (const side of [-1, 1]) {
    for (const x of [S.frontDoorX, S.bPillarX - 0.02, S.rearDoorX]) {
      const pts = [];
      const y1 = sh.top(x) - 0.03;
      for (let y = sh.sill + 0.04; y <= y1 + 1e-6; y += (y1 - sh.sill - 0.04) / 8) { const p = sidePoint(sh, x, y, side); pts.push(new THREE.Vector3(x, y, p.z + side * 0.003)); }
      seam(pts);
    }
    // (the door bottoms, along the sill)
    const sillPts = [];
    for (let x = S.rearDoorX; x <= S.frontDoorX + 1e-6; x += 0.1) { const y = sh.sill + 0.05, p = sidePoint(sh, x, y, side); sillPts.push(new THREE.Vector3(x, y, p.z + side * 0.003)); }
    seam(sillPts);
    // handles, flush, a little below the belt
    for (const x of [S.bPillarX + 0.3, S.rearDoorX + 0.35]) {
      const y = sh.top(x) - 0.12, p = sidePoint(sh, x, y, side);
      add("chrome", roundBox(0.17, 0.028, 0.026, 0.008), x, y, p.z + side * 0.006);
      add("black", roundBox(0.19, 0.04, 0.012, 0.004), x, y - 0.002, p.z + side * 0.001);
    }
    // the sill's black strip between the arches
    const sx0 = sh.axR + sh.R + 0.02, sx1 = sh.axF - sh.R - 0.02, sy = sh.sill + 0.02, sp = sidePoint(sh, (sx0 + sx1) / 2, sy, side);
    add("black", roundBox(sx1 - sx0, 0.05, 0.02, 0.006), (sx0 + sx1) / 2, sy, sp.z - side * 0.002);
  }
  // a crease along each side, from the front wing to the tail lamp, a little under the belt (a darker line in the paint)
  for (const side of [-1, 1]) {
    const pts = [];
    for (let x = -sh.L2 + 0.25; x <= sh.L2 - 0.35; x += 0.1) { const y = sh.top(x) - 0.13 + 0.03 * (x / sh.L2); pts.push(new THREE.Vector3(x, y, side * (sh.surf.zAt(x, y) + 0.0015))); }
    add("crease", new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), pts.length * 2, 0.006, 3, false));
  }
  // the bonnet's edges and its front, the boot lid's
  const lidSeam = (x0, x1, inset) => {
    for (const side of [-1, 1]) {
      const pts = [];
      for (let x = x0; x <= x1 + 1e-6; x += (x1 - x0) / 10) { const y = sh.top(x); pts.push(new THREE.Vector3(x, y - 0.006, side * (sh.halfWidth(x) - inset))); }
      seam(pts);
    }
  };
  lidSeam(S.cowlX + 0.05, L2 - 0.18, 0.13);
  lidSeam(-L2 + 0.16, S.deckX - 0.04, 0.12);
  // the fuel flap on the right rear quarter (the driver's side being the left: ours, a common place)
  {
    const x = S.rearDoorX - 0.24, y = sh.top(x) - 0.16, p = sidePoint(sh, x, y, 1);
    const ring = []; for (let k = 0; k <= 16; k++) { const a = (k / 16) * Math.PI * 2; ring.push(new THREE.Vector3(x + Math.cos(a) * 0.085, y + Math.sin(a) * 0.085, p.z + 0.003)); }
    seam(ring, 0.0035);
  }

  // the wheel arches' liners (black, inside the cut) and a floor under the car between them
  for (const ax of [sh.axF, sh.axR]) for (const side of [-1, 1]) {
    const liner = new THREE.CylinderGeometry(sh.R - 0.005, sh.R - 0.005, 0.34, 20, 1, true, Math.PI / 2, Math.PI);
    add("rubber", liner, ax, S.wheelRadius, side * (sh.HW - 0.17), Math.PI / 2, 0, 0);
    // (and its inner wall, so nobody sees through the car under the arch)
    const wall = new THREE.CircleGeometry(sh.R, 20, 0, Math.PI);
    add("rubber", wall, ax, S.wheelRadius, side * (sh.HW - 0.33), 0, side > 0 ? Math.PI : 0, 0);
  }
  add("rubber", new THREE.BoxGeometry(S.wheelbase + 0.6, 0.02, W - 0.5), (sh.axF + sh.axR) / 2, S.groundClearance + 0.02, 0);

  // the front: the upper grille between the lamps and the lower intake in the bumper, their frames; the rear bumper's
  // diffuser in black
  const nose = (y, z = 0) => sh.surf.noseAt(y, z), tail = (y, z = 0) => sh.surf.tailAt(y, z);
  {
    // (the upper grille between the headlamps, its three bars; the lower intake across the bumper, four bars; the rear
    // bumper's black lower part)
    const gy = S.headlampHeight - 0.075;
    add("black", stripOn(sh, 1, gy - 0.045, gy + 0.045, -0.42, 0.42, 0.003));
    for (let k = 0; k < 3; k++) add("trim", stripOn(sh, 1, gy - 0.031 + k * 0.025, gy - 0.025 + k * 0.025, -0.4, 0.4, 0.006, 2));
    const iy = S.groundClearance + 0.17;
    add("black", stripOn(sh, 1, iy - 0.065, iy + 0.065, -0.58, 0.58, 0.003));
    for (let k = 0; k < 4; k++) add("trim", stripOn(sh, 1, iy - 0.045 + k * 0.028, iy - 0.039 + k * 0.028, -0.55, 0.55, 0.006, 2));
    add("black", stripOn(sh, -1, S.groundClearance + 0.12, S.groundClearance + 0.26, -0.95, 0.95, 0.003));
  }

  // the plates: front on the bumper under the grille, rear on the boot's face between the tail lamps
  const plateTex = plateTexture();
  const plates = [];
  const fpy = S.groundClearance + 0.31, rpy = S.deckHeight - 0.33;
  for (const [x, y, ry] of /** @type {[number, number, number][]} */ ([[nose(fpy, PLATE.widthM / 2) + 0.006, fpy, Math.PI / 2], [tail(rpy, PLATE.widthM / 2) - 0.006, rpy, -Math.PI / 2]])) {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(PLATE.widthM, PLATE.heightM), new THREE.MeshBasicMaterial({ map: plateTex, color: plateTex ? 0xffffff : 0xe9ebe6, fog: true }));
    m.position.set(x, y, 0); m.rotation.y = ry; m.name = "car:plate"; plates.push(m);
    add("black", new THREE.BoxGeometry(0.01, PLATE.heightM + 0.02, PLATE.widthM + 0.02), x - Math.sign(x) * 0.006, y, 0);
  }

  //the mirrors (the "build them properly without all the cut off with the car body"): each a housing
  // shell round its glass, on an arm from the door at the A pillar's foot, the glass facing back and turned to the
  //driver (sideMirror, the one pose the cabin's live glass and the mirror's camera take too)
  // (C11: each side's mirror its own group on a pivot at its arm's foot on the door, so it folds in, MIRROR_FOLD)
  const mirrorGlass = [], mirrorSides = [];
  const place = (g, rx, ry, x, y, z) => { if (rx || ry) g.applyMatrix4(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rx, ry, 0, "YXZ"))); g.translate(x, y, z); return g; };
  for (const side of [-1, 1]) {
    const m = sideMirror(S, side), [d, hh, ww] = m.housing, P = m.pivot;
    // (its open back 6 mm behind the glass's face, so the black rim's face, 2 mm behind it, lies clear of the shell's:
    // the two in one plane fought, a row of red ticks along the glass's top edge)
    const shell = roundBox(ww, hh, d, 0.03);
    shell.translate(0, 0, -d / 2 - 0.006);
    // (the rim round the glass, black, a few millimetres proud of the shell)
    const rim = roundBox(m.glass[0] + 0.016, m.glass[1] + 0.016, 0.012, 0.003);
    rim.translate(0, 0, -0.008);
    // (the arm: from the door's skin under the window's front corner out to the shell's inner end)
    const reach = Math.abs(m.armTo - m.armFrom);
    const arm = roundBox(0.07, 0.03, reach, 0.01);
    const pivot = new THREE.Group(); pivot.position.set(P[0], P[1], P[2]); pivot.name = side < 0 ? "car:mirror-left" : "car:mirror-right";
    mirrorSides.push({ side, pivot, parts: { mirror: [place(shell, 0, m.yaw, m.x - P[0], m.y - P[1], m.z - P[2])],
      mirrorArm: [place(rim, 0, m.yaw, m.x - P[0], m.y - P[1], m.z - P[2]), place(arm, 0, 0, m.x + 0.06 - P[0], m.armY - P[1], side * (Math.min(m.armFrom, m.armTo) + reach / 2) - P[2])] } });
    const g = new THREE.Mesh(new THREE.PlaneGeometry(...m.glass), new THREE.MeshBasicMaterial({ color: "#5d6a73", fog: true }));
    g.position.set(m.x - P[0], m.y - P[1], m.z - P[2]); g.rotation.y = m.yaw; g.userData.yaw = m.yaw; g.name = "car:mirror-glass";
    pivot.add(g);
    mirrorGlass.push(g);
  }

  // what shows through the glass from outside: the seats with their head restraints, the dashboard's top, the wheel
  for (const z of [S.eye.z, -S.eye.z]) {
    add("seat", roundBox(0.14, 0.62, 0.5, 0.06), -0.42, 0.78, z, 0, 0, 0.18);
    add("seat", roundBox(0.1, 0.17, 0.26, 0.04), -0.5, 1.2, z, 0, 0, 0.1);
  }
  add("seat", roundBox(0.14, 0.5, 1.3, 0.06), -1.25, 0.75, 0, 0, 0, 0.22);
  for (const z of [-0.45, 0.45]) add("seat", roundBox(0.09, 0.15, 0.24, 0.04), -1.3, 1.1, z, 0, 0, 0.12);
  add("interior", roundBox(0.45, 0.12, W - 0.2, 0.05), S.cowlX - 0.18, S.beltline - 0.05, 0);
  // (the wheel seen through the glass, where the cabin has it: 0.45 m ahead of the eye and 0.40 m under, leaning back)
  add("interior", new THREE.TorusGeometry(S.steeringWheelDiameter / 2, 0.016, 6, 24).rotateY(Math.PI / 2).rotateZ(-23 * Math.PI / 180), S.eye.x + 0.45, S.eye.y - 0.4, S.eye.z);

  // ---- the lamps: units, each its own mesh so it lights by its state -------------------------------------------------
  const bits = [];
  const lampMat = off => new THREE.MeshBasicMaterial({ color: off, fog: true, side: THREE.DoubleSide });
  const lamp = (name, geo, on, off, x = 0, y = 0, z = 0) => {
    const m = new THREE.Mesh(geo, lampMat(off));
    m.position.set(x, y, z); m.name = `car:lamp:${name}`; m.userData = { on: new THREE.Color(on), off: new THREE.Color(off) };
    bits.push(m); return m;
  };
  // (headlamps: a clear lens 0.70 m up, FMVSS 108 Table I-a's 22 to 54 inches, wrapping a little round the corner;
  // a dark bezel under it and the two projectors behind; the daytime strip along its top, under 42 inches)
  const hy = S.headlampHeight, strip = (end, y0, y1, s0, s1, out) => [-1, 1].map(sd => stripOn(sh, end, y0, y1, sd * s0, sd * s1, out));
  const both = (name, geos, on, off) => geos.map(g => lamp(name, g, on, off));
  for (const g of strip(1, hy - 0.06, hy - 0.044, 0.5, 0.86, 0.004)) add("black", g);
  const tY = S.deckHeight - 0.1;
  const lamps = {
    head: both("head", strip(1, hy - 0.044, hy + 0.036, 0.5, 0.86, 0.005), "#fffbe8", "#aab4ba"),
    drl: both("drl", strip(1, hy + 0.036, hy + 0.05, 0.48, 0.9, 0.006), "#f2f7ff", "#9aa4aa"),
    // (tail lamps round the rear corners, tail and stop 15 to 72 inches up)
    tail: both("tail", strip(-1, tY - 0.045, tY + 0.045, 0.34, 1.02, 0.005), "#ff2a1f", "#8e1e19"),
    // (the centre high-mounted stop lamp, at least 34 inches up: at the rear window's foot, inside the glass)
    brakeHigh: [lamp("brake3", roundBox(0.03, 0.025, 0.36, 0.008), "#ff2a1f", "#3a1210", S.deckX + 0.07, S.deckHeight + 0.03, 0)],
    left: [lamp("left-front", stripOn(sh, 1, hy - 0.044, hy + 0.0, -0.86, -0.95, 0.005), "#ffb000", "#6f5420"),
      lamp("left-rear", stripOn(sh, -1, tY - 0.1, tY - 0.06, -0.5, -0.66, 0.005), "#ffb000", "#5e2a16"),
      lamp("left-side", roundBox(0.09, 0.022, 0.012, 0.005), "#ffb000", "#5a4a30", sideMirror(S, -1).x + 0.04, S.beltline + 0.025, -(sh.HW + 0.235))],
    right: [lamp("right-front", stripOn(sh, 1, hy - 0.044, hy + 0.0, 0.86, 0.95, 0.005), "#ffb000", "#6f5420"),
      lamp("right-rear", stripOn(sh, -1, tY - 0.1, tY - 0.06, 0.5, 0.66, 0.005), "#ffb000", "#5e2a16"),
      lamp("right-side", roundBox(0.09, 0.022, 0.012, 0.005), "#ffb000", "#5a4a30", sideMirror(S, 1).x + 0.04, S.beltline + 0.025, sh.HW + 0.235)],
    reverse: both("reverse", strip(-1, tY - 0.1, tY - 0.06, 0.36, 0.49, 0.005), "#ffffff", "#767b7e"),
    fog: both("fog", strip(1, S.groundClearance + 0.18, S.groundClearance + 0.225, 0.63, 0.74, 0.005), "#fff6cf", "#545b5a"),
    // (side markers, FMVSS 108: amber at the front, red at the back, on the sides by the bumpers; the plate lamp)
    marker: [...both("marker-front", strip(1, S.groundClearance + 0.35, S.groundClearance + 0.37, 1.02, 1.1, 0.004), "#ffb000", "#6f5420"),
      ...both("marker-rear", strip(-1, S.groundClearance + 0.41, S.groundClearance + 0.43, 1.06, 1.14, 0.004), "#ff2a1f", "#5e1a16")],
    plate: [lamp("plate", new THREE.BoxGeometry(0.02, 0.008, 0.1), "#ffffff", "#8c8f90", tail(S.deckHeight - 0.24, 0.05) - 0.004, S.deckHeight - 0.24, 0)],
  };

  // ---- the windows that open: the side glass as panes over the glasshouse's sides --------------------------------------
  // (each pane flat in the plane of its window, tilted in like the glass; the part shut drawn as glass, the part open
  // as the opening, the cabin's dark showing through)
  const panes = [];
  for (const [name, x0, x1, side] of [["driver", S.bPillarX + 0.07, S.roofFrontX + 0.05, -1], ["passenger", S.bPillarX + 0.07, S.roofFrontX + 0.05, 1],
    ["rearLeft", S.rearDoorX + 0.05, S.bPillarX - 0.07, -1], ["rearRight", S.rearDoorX + 0.05, S.bPillarX - 0.07, 1]]) {
    const xm = (x0 + x1) / 2, y0 = sh.top(xm) + 0.01, y1 = Math.min(sh.roof(xm), S.height) - 0.07, h = y1 - y0;
    const z0 = sh.glassHalf(xm, (y0 - sh.glassBottom(xm)) / (sh.roof(xm) - sh.glassBottom(xm))), zt = sh.glassHalf(xm, 0.88);
    const tilt = Math.atan2(z0 - zt, h);
    const holder = new THREE.Group(); holder.position.set(xm, y0, side * (z0 + 0.012)); holder.rotation.x = -side * tilt;
    const glassP = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, 1, 0.004), new THREE.MeshBasicMaterial({ color: "#1f2a30", fog: true, transparent: true, opacity: 0.0, depthWrite: false }));
    const gap = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, 1, 0.006), new THREE.MeshBasicMaterial({ color: "#3d4246", fog: true }));
    glassP.name = gap.name = `car:window:${name}`;
    holder.add(glassP, gap);
    group.add(holder);
    panes.push({ name, glassP, gap, h, holder });
  }
  function windows(open = {}) {
    for (const p of panes) {
      const f = Math.max(0, Math.min(1, (open[p.name] ?? 0) / 100)), gh = Math.max(0.001, p.h * (1 - f)), oh = Math.max(0.001, p.h * f);
      p.glassP.scale.y = gh; p.glassP.position.set(0, gh / 2, 0); p.glassP.visible = false; // (the shut glass is the glasshouse's own)
      p.gap.scale.y = oh; p.gap.position.set(0, gh + oh / 2, 0); p.gap.visible = f > 0.01;
    }
  }
  windows();

  // ---- the wheels: tyre, rim, disc and calliper; the front two on knuckles that steer -----------------------------------
  const wheels = [];
  const Rw = S.wheelRadius, Rr = S.rimRadius, Tw = S.tyreWidth;
  // the tyre: its section (the tread across, the shoulders rounded, the sidewalls down to the rim) turned round the axle
  const prof = [];
  const sec = [[Rr - 0.005, -Tw / 2 + 0.012], [Rr + 0.02, -Tw / 2], [Rw - 0.035, -Tw / 2 - 0.004], [Rw - 0.012, -Tw / 2 + 0.012], [Rw, -Tw / 2 + 0.035],
    [Rw, Tw / 2 - 0.035], [Rw - 0.012, Tw / 2 - 0.012], [Rw - 0.035, Tw / 2 + 0.004], [Rr + 0.02, Tw / 2], [Rr - 0.005, Tw / 2 - 0.012]];
  for (const [r, y] of sec) prof.push(new THREE.Vector2(r, y));
  const tyreGeo = new THREE.LatheGeometry(prof, 36).rotateX(Math.PI / 2);
  bakeSmooth(tyreGeo, "#1a1b1d", { ambient: 0.8, sun: 0.3, sheen: 0.05 });
  // the rim's face: a disc with ten spokes (the holes between them), a little dished, its barrel behind
  const face = new THREE.Shape();
  face.absarc(0, 0, Rr - 0.006, 0, Math.PI * 2, false);
  for (let k = 0; k < 10; k++) {
    const a0 = (k / 10) * Math.PI * 2 + 0.11, a1 = ((k + 1) / 10) * Math.PI * 2 - 0.11, ri = 0.07, ro = Rr - 0.03;
    const hole = new THREE.Path();
    hole.moveTo(Math.cos(a0) * ri, Math.sin(a0) * ri);
    hole.lineTo(Math.cos(a0 + 0.03) * ro, Math.sin(a0 + 0.03) * ro);
    hole.absarc(0, 0, ro, a0 + 0.03, a1 - 0.03, false);
    hole.lineTo(Math.cos(a1) * ri, Math.sin(a1) * ri);
    hole.absarc(0, 0, ri, a1, a0, true);
    face.holes.push(hole);
  }
  const rimFace = new THREE.ExtrudeGeometry(face, { depth: 0.022, bevelEnabled: true, bevelThickness: 0.004, bevelSize: 0.003, bevelSegments: 1, curveSegments: 10 });
  bake(rimFace, "#b9c0c6", { ambient: 0.7, sun: 0.35 });
  const barrel = bakeSmooth(new THREE.CylinderGeometry(Rr, Rr, Tw - 0.03, 28, 1, true).rotateX(Math.PI / 2), "#6c7277", { ambient: 0.6 });
  const hub = bake(new THREE.CylinderGeometry(0.05, 0.055, 0.03, 16).rotateX(Math.PI / 2), "#8a9096");
  const disc = bake(new THREE.CylinderGeometry(0.165, 0.165, 0.025, 28).rotateX(Math.PI / 2), "#5d6266", { ambient: 0.65 });
  const calliper = bake(roundBox(0.11, 0.06, 0.05, 0.012), "#2c3034");
  for (const [ax, side, front] of /** @type {[number, number, boolean][]} */ ([[S.frontAxle, 1, true], [S.frontAxle, -1, true], [S.frontAxle - S.wheelbase, 1, false], [S.frontAxle - S.wheelbase, -1, false]])) {
    const knuckle = new THREE.Group();
    knuckle.position.set(ax, S.wheelRadius, side * ((front ? S.trackFront : S.trackRear) / 2));
    const spin = new THREE.Group();
    // (the rim's face toward the outside of the car)
    const f = rimFace.clone(); f.translate(0, 0, side > 0 ? Tw / 2 - 0.05 : -(Tw / 2 - 0.05) - 0.022);
    const d = disc.clone(); d.translate(0, 0, -side * 0.02);
    const h = hub.clone(); h.translate(0, 0, side * (Tw / 2 - 0.03));
    const geo = mergeGeometries([tyreGeo, f, barrel, h, d].map(g => (g.index ? g.toNonIndexed() : g)), false);
    const wheelMesh = new THREE.Mesh(geo, flat());
    wheelMesh.name = "car:wheel-turning";
    spin.add(wheelMesh);
    knuckle.add(spin);
    // (the calliper does not turn with the wheel: it sits on the knuckle, toward the back over the disc)
    const cal = new THREE.Mesh(calliper, flat()); cal.position.set(-0.1, 0.07, -side * 0.02); knuckle.add(cal);
    knuckle.name = `car:wheel:${front ? "front" : "rear"}:${side > 0 ? "right" : "left"}`; // (+z is the car's right: x forward, y up)
    wheels.push({ knuckle, spin, front });
    group.add(knuckle);
  }

  // ---- the wipers on the windscreen's foot: arm and blade, parked low, sweeping up the glass -------------------------
  // (GLASS: the pivots, the arms and their arc, the same the drops on the glass are cleared by)
  const wipers = GLASS.wipers.pivots.map((fz, k) => {
    const pivot = new THREE.Group(), len = GLASS.wipers.arms[k];
    // (at the glass's foot, GLASS.wipers.below back down the rake from the cowl's line, as the drops are swept from)
    const rake = Math.atan2(S.height - S.beltline, S.cowlX - S.roofFrontX);
    // (and 2.5 cm up off the cowl, so the arm lies on the glass, not in it)
    pivot.position.set(S.cowlX + GLASS.wipers.below * Math.cos(rake), S.beltline - GLASS.wipers.below * Math.sin(rake) + 0.025,
      (fz - 0.5) * GLASS.width);
    const arm = new THREE.Mesh(bake(new THREE.BoxGeometry(0.018, 0.012, len * 0.96), "#141516"), flat());
    arm.position.z = len * 0.48; // (parked pointing to the passenger's side, as a left-hand-drive car's tandem wipers)
    const blade = new THREE.Mesh(bake(new THREE.BoxGeometry(0.012, 0.018, len * 0.82), "#1d1e20"), flat());
    blade.position.set(0, -0.012, len * 0.55);
    const cap = new THREE.Mesh(bake(new THREE.CylinderGeometry(0.018, 0.018, 0.02, 10), "#141516"), flat());
    pivot.add(arm, blade, cap);
    pivot.name = "car:wiper";
    group.add(pivot);
    return pivot;
  });

  // ---- the shadow: a soft dark patch on the road under the car ----------------------------------------------------
  let shadow = null;
  if (typeof document !== "undefined") {
    const c = document.createElement("canvas"); c.width = 128; c.height = 64;
    const g = c.getContext("2d"), grd = g.createRadialGradient(64, 32, 6, 64, 32, 64);
    grd.addColorStop(0, "rgba(0,0,0,0.55)"); grd.addColorStop(0.6, "rgba(0,0,0,0.38)"); grd.addColorStop(1, "rgba(0,0,0,0)");
    g.fillStyle = grd; g.fillRect(0, 0, 128, 64);
    const t = new THREE.CanvasTexture(c);
    shadow = new THREE.Mesh(new THREE.PlaneGeometry(S.length + 0.5, W + 0.45), new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false, fog: true }));
    shadow.rotation.x = -Math.PI / 2; shadow.position.y = 0.012; shadow.name = "car:shadow"; shadow.renderOrder = 1;
    group.add(shadow);
  }

  // ---- the bonnet alone, for the view from the driver's seat (the body's solid would fill the cabin) ----------------
  const bxs = xsU.filter(x => x >= S.cowlX - 0.06);
  const bonnetLoft = loft(bxs, x => bodySection(sh, x, NB, endScale(x)).map(([z, y]) => [z, Math.max(y, sh.top(x) - 0.28)]), { capStart: true, capEnd: true });
  const bonnet = new THREE.Mesh(bakeSmooth(bonnetLoft.geo, S.paint), flat());
  bonnet.name = "car:bonnet"; bonnet.visible = false;
  // ---- C11: what opens on the body (src/car/controls.js): the bonnet on its hinges at the cowl, the boot lid on its
  // hinges under the rear window, the fuel cover and its cap; each drawn over the body's solid, which stays whole
  // under them (an opened lid shows a dark bay where it lifted from)
  const hingeOf = (geo, hx, hy) => { geo.translate(-hx, -hy, 0); const g = new THREE.Group(); g.position.set(hx, hy, 0); return g; };
  const bonnetLid = new THREE.Mesh(bakeSmooth(loft(bxs, x => bodySection(sh, x, NB, endScale(x)).map(([z, y]) => [z, Math.max(y, sh.top(x) - 0.03) + 0.004]), { capStart: true, capEnd: true }).geo, S.paint), flat());
  bonnetLid.name = "car:bonnet-lid";
  const bonnetHinge = hingeOf(bonnetLid.geometry, S.cowlX - 0.06, sh.top(S.cowlX - 0.06)); bonnetHinge.name = "car:bonnet-hinge"; bonnetHinge.add(bonnetLid); bonnetHinge.visible = false;
  const bayW = 2 * sh.halfWidth(S.frontAxle) - 0.2;
  const engineBay = new THREE.Mesh(new THREE.BoxGeometry(sh.L2 - 0.3 - S.cowlX, 0.02, bayW), new THREE.MeshBasicMaterial({ color: "#1b1d1f", fog: true }));
  engineBay.position.set((S.cowlX + sh.L2 - 0.3) / 2, sh.top(S.frontAxle) + 0.006, 0); engineBay.name = "car:engine-bay"; engineBay.visible = false;
  const kxs = xsU.filter(x => x <= S.deckX + 0.02);
  const bootLid = new THREE.Mesh(bakeSmooth(loft(kxs, x => bodySection(sh, x, NB, endScale(x)).map(([z, y]) => [z, Math.max(y, sh.top(x) - 0.03) + 0.004]), { capStart: true, capEnd: true }).geo, S.paint), flat());
  bootLid.name = "car:boot-lid";
  const bootHinge = hingeOf(bootLid.geometry, S.deckX + 0.02, sh.top(S.deckX + 0.02)); bootHinge.name = "car:boot-hinge"; bootHinge.add(bootLid); bootHinge.visible = false;
  const bootWell = new THREE.Mesh(new THREE.BoxGeometry(S.deckX + 0.02 + sh.L2 - 0.25, 0.02, 2 * sh.halfWidth(S.deckX) - 0.25), new THREE.MeshBasicMaterial({ color: "#1b1d1f", fog: true }));
  bootWell.position.set((S.deckX - sh.L2 + 0.27) / 2, sh.top(S.deckX - 0.3) + 0.006, 0); bootWell.name = "car:boot-well"; bootWell.visible = false;
  // (the fuel cover: a disc of paint hinged at its front edge, over a dark recess with the cap in it; the cap off hangs
  // on its tether below; the pump's nozzle in the filler)
  const F = fuelFiller(S);
  const recess = new THREE.Mesh(new THREE.CircleGeometry(F.r * 0.92, 20), new THREE.MeshBasicMaterial({ color: "#121314", fog: true }));
  recess.position.set(F.x, F.y, F.z - 0.001); recess.name = "car:fuel-recess";
  const cap = new THREE.Mesh(bakeSmooth(new THREE.CylinderGeometry(0.032, 0.032, 0.006, 16).rotateX(Math.PI / 2), "#3b3f43"), flat());
  cap.name = "car:fuel-cap";
  const capOn = [F.x, F.y, F.z + 0.001], capHung = [F.x - 0.01, F.y - 0.11, F.z + 0.02]; // (on: under the shut cover)
  cap.position.set(capOn[0], capOn[1], capOn[2]);
  const flapGeo = new THREE.CircleGeometry(F.r, 24); flapGeo.translate(F.r, 0, 0);
  const flap = new THREE.Mesh(paint(flapGeo, S.paint, { ambient: 0.6, sun: 0.4, glow: false, sheen: 0.22 }), flat({ side: THREE.DoubleSide }));
  flap.name = "car:fuel-flap";
  const flapHinge = new THREE.Group(); flapHinge.position.set(F.x - F.r, F.y, F.z + 0.006); flapHinge.name = "car:fuel-flap-hinge"; flapHinge.add(flap);
  const nozzle = new THREE.Group(); nozzle.name = "car:fuel-nozzle"; nozzle.visible = false;
  { const spout = new THREE.Mesh(bakeSmooth(new THREE.CylinderGeometry(0.012, 0.012, 0.16, 10).rotateX(Math.PI / 2), "#5c6166"), flat()); spout.position.set(0, 0, 0.06);
    const grip = new THREE.Mesh(bake(roundBox(0.06, 0.16, 0.06, 0.02), "#1f6b3a"), flat()); grip.position.set(0, -0.06, 0.17);
    nozzle.add(spout, grip); nozzle.position.set(F.x, F.y, F.z); }

  // the parts merged, one mesh a colour
  const colours = { paint: [S.paint, { sheen: 0.22 }], black: ["#16181a", { sheen: 0.06 }], trim: ["#2f3336", { sheen: 0.1 }], chrome: ["#aeb5ba", { sheen: 0.3 }],
    rubber: ["#0f1011", { sheen: 0 }], interior: ["#25292d", { sheen: 0.02 }], seat: ["#2d3034", { sheen: 0.02 }], mirror: [S.paint, { sheen: 0.22 }], mirrorArm: ["#16181a", { sheen: 0.06 }],
    crease: [new THREE.Color(S.paint).multiplyScalar(0.62).getStyle(), { sheen: 0 }] };
  // (each part's own normals first, smooth over its shared corners; then all of a colour as one list of triangles)
  const prep = g => {
    for (const k of Object.keys(g.attributes)) if (k !== "position" && k !== "normal") g.deleteAttribute(k);
    if (g.index || !g.attributes.normal) g.computeVertexNormals();
    return g.index ? g.toNonIndexed() : g;
  };
  const meshes = {};
  for (const [k, list] of Object.entries(parts)) {
    if (!list.length) continue;
    const [hex, o] = colours[k];
    const geo = mergeGeometries(list.map(prep), false);
    const m = new THREE.Mesh(paint(geo, hex, { ambient: 0.6, sun: 0.4, glow: false, ...o }), flat({ side: THREE.DoubleSide }));
    m.name = k === "mirror" || k === "mirrorArm" ? "car:mirror" : `car:${k}`;
    meshes[k] = m;
  }
  // (C11: each side mirror's own meshes on its pivot)
  for (const ms of mirrorSides) for (const [k, list] of Object.entries(ms.parts)) {
    const [hex, o] = colours[k];
    const m = new THREE.Mesh(paint(mergeGeometries(list.map(prep), false), hex, { ambient: 0.6, sun: 0.4, glow: false, ...o }), flat({ side: THREE.DoubleSide }));
    m.name = "car:mirror"; ms.pivot.add(m);
  }
  group.add(...Object.values(meshes), glass, bonnet, ...bits, ...plates, ...mirrorSides.map(m => m.pivot), bonnetHinge, engineBay, bootHinge, bootWell, recess, cap, flapHinge, nozzle);
  // (the small parts, hidden far off: from 40 m the body, glass, wheels and lamps alone)
  const small = [meshes.trim, meshes.chrome, meshes.seat, meshes.interior, ...plates, ...mirrorGlass, ...lamps.marker, ...lamps.plate].filter(Boolean);
  // C11: what the controls open, drawn (src/car/controls.js state): the mirrors' fold, the bonnet, the boot, the fuel
  // cover, its cap and the pump's nozzle
  function opened({ mirrorFold = 0, bonnet: bn = "shut", boot = "shut", fuel = null } = {}) {
    for (const ms of mirrorSides) ms.pivot.rotation.y = mirrorFoldTurn(ms.side, mirrorFold);
    const lift = { shut: 0, released: 0.025, unlatched: 0.05, open: 0.95 }[bn] ?? 0;
    bonnetHinge.visible = engineBay.visible = bn !== "shut" && !insideOn;
    bonnetHinge.rotation.z = lift; // (up about the cowl's hinge: the front edge rises)
    bootHinge.visible = bootWell.visible = boot === "open" && !insideOn;
    bootHinge.rotation.z = boot === "open" ? -1.15 : 0;
    const f = fuel || {};
    flapHinge.rotation.y = f.flap === "open" ? -1.75 : 0; // (out about its rear edge)
    { const q = f.cap === "off" ? capHung : capOn; cap.position.set(q[0], q[1], q[2]); }
    cap.rotation.x = f.cap === "off" ? 1.2 : 0;
    nozzle.visible = !!f.nozzle;
    cap.visible = recess.visible = flapHinge.visible = !insideOn;
  }

  // ---- the pose -------------------------------------------------------------------------------------------------------
  const all = Object.values(lamps).flat();
  let lastKey = "";
  /** @param {{ steerRad?: number, wheelTurn?: number, lamps?: any, wiperAngle?: number }} [p] */
  function pose({ steerRad = 0, wheelTurn = 0, lamps: on = {}, wiperAngle = 0 } = {}) {
    for (const w of wheels) { w.spin.rotation.z = -wheelTurn; if (w.front) w.knuckle.rotation.y = steerRad; }
    // the windscreen's glass leans back: the arms swing up it from parked (flat along the foot, to the passenger's
    // side) through GLASS.wipers.arcRad (about 125 degrees), leaning back with the glass
    for (const p of wipers) { p.rotation.order = "ZXY"; p.rotation.z = S.screenRake; p.rotation.x = -wiperAngle * GLASS.wipers.arcRad; }
    const key = JSON.stringify(on);
    if (key === lastKey) return;
    lastKey = key;
    const set = (list, lit) => { for (const m of list) m.material.color.copy(lit ? m.userData.on : m.userData.off); };
    for (const m of all) m.material.color.copy(m.userData.off);
    const tailOn = on.head || on.parking || on.brake;
    set(lamps.head, on.head); set(lamps.drl, on.drl ?? true); set(lamps.tail, tailOn);
    // (the tail lamps glow dimmer than the brake: their own colour, a step down, when only the lights are on)
    if (tailOn && !on.brake) for (const m of lamps.tail) m.material.color.copy(m.userData.on).multiplyScalar(0.72);
    if (on.brake) for (const m of [...lamps.tail, ...lamps.brakeHigh]) m.material.color.copy(m.userData.on);
    set(lamps.left, on.left); set(lamps.right, on.right); set(lamps.reverse, on.reverse); set(lamps.fog, on.fog);
    set(lamps.marker, on.head || on.parking); set(lamps.plate, on.head || on.parking);
    if (on.high) for (const m of lamps.head) m.material.color.setRGB(1, 1, 1);
  }
  pose();
  // the driver's seat view: the bonnet, the wipers and the mirrors outside, nothing of the body round the cabin
  const keepInside = new Set([bonnet, ...mirrorSides.map(m => m.pivot), ...wipers, ...lamps.left.slice(2), ...lamps.right.slice(2), ...lamps.fog]);
  let insideOn = false;
  function inside(on) {
    insideOn = on;
    for (const o of group.children) o.visible = on ? keepInside.has(o) : o !== bonnet;
    // (the mirrors' housings drawn from inside too; their glass is the cabin's, showing the road behind, src/car/cabin.js)
    if (!on) detail(nearNow);
  }
  let nearNow = true;
  function detail(near) {
    nearNow = near;
    if (insideOn) return;
    for (const m of small) m.visible = near;
  }
  const api = { group, pose, wheels, lamps, wipers, inside, windows, panes, detail, plates, shape: sh, meshes, opened, mirrorPivots: mirrorSides.map(m => m.pivot),
    parts: { bonnetLid, bootLid, flap, cap, nozzle } };
  //(the look upgrade "car", src/car/real/body.js: the same parts restyled as a real saloon; off unless
  // the page's address asks for it, ?upgrade=car)
  if (upgraded("car")) upgradeBody(api, S, { base: sh, outlineAt, onOutline, mirrorSides, bonnet, bonnetLid, bootLid, glass, flap, fuel: F, sideMirror, PLATE });
  return api;
}
