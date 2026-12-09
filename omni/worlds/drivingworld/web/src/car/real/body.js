//the look upgrade "car" (src/core/upgrades.js, ?upgrade=car), outside: the driver's own car drawn as a
//real modern mid-size saloon instead of flat colours ("it should look like a real car not a drawn
// rectangles"). Original code, made here (no real make, badge, grille or shape copied), to the same figures
// (src/car/spec.js, docs/research/car.md): the same length, width, height, wheelbase, tracks and wheels. What changes:
//- the body's shape: a softer shoulder over the doors, a crowned bonnet and boot lid, a rounded nose and tail in plan
//and in side view, a fastback rear window to a shorter boot with a small lip, a cowl panel over the wipers' rest;
//- lit materials (./materials.js) under the car's own light map (./env.js): clear-coated paint, tinted glass that
//reflects the street, piano-black pillars, chrome window line and handles, satin black lower trim;
//- slim swept headlamps and wrap-round tail lamps under clear and red covers, a honeycomb grille, round fog lamps;
//- mirror housings shaped as mirrors, on sculpted arms; alloy wheels (five twin spokes, dished) on rounded tyres,
//with discs and callipers behind; slim parked wipers, tapered arms with blades.
// Everything that works keeps working, on the same objects: the lamps are the same meshes (only their shapes and
//unlit colours change; pose lights them as before), the plates, the mirrors' glass and pivots, the wheels' knuckles
// and spins, the wipers' pivots, the bonnet and boot lids, the fuel cover, the windows that open.
//
//upgradeBody(api, S, inner) (called by src/car/body.js buildBody only when the switch is on)
import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { carMaterials } from "./materials.js";

const lerp = (a, b, t) => a + (b - a) * t;
const clamp01 = t => Math.max(0, Math.min(1, t));
const smooth = t => { const u = clamp01(t); return u * u * (3 - 2 * u); };

// ---- the shape ---------------------------------------------------------------------------------------------------
//the same API as body.js shapeOf (top, bottom, halfWidth, roof, glassBottom, glassHalf, surf), so the lamps and
// strips laid on it follow it; the lower body's sides a softer superellipse (P_TOP)
const P_TOP = 8, P_BOTTOM = 6;
const draw = v => 1 - 0.075 * Math.max(0, v) ** 2 - 0.035 * Math.max(0, -v) ** 3;
export function realShape(S, base) {
  const { L2, HW, axF, axR, R, sill } = base;
  const cowlY = S.beltline - 0.03;
  // (where the rear window meets the boot: 0.25 m further back than the plain car's deck line, a fastback's)
  const deckStart = S.deckX - 0.25;
  const front = L2 - S.cowlX, rearLen = S.deckX + L2;
  function top(x) {
    if (x >= S.cowlX) {
      // the bonnet: falling gently from the cowl, then rounding down over the nose to the bumper
      const t = (x - S.cowlX) / front;
      return cowlY - 0.135 * t ** 1.6 - 0.05 * Math.max(0, (t - 0.8) / 0.2) ** 2 - 0.2 * Math.max(0, (t - 0.958) / 0.042) ** 1.6;
    }
    if (x >= S.deckX) return base.top(x);
    // the boot lid: rising to a small lip, then rounding down to the tail
    const t = (S.deckX - x) / rearLen;
    return base.top(S.deckX) + 0.03 * t ** 1.5 - 0.03 * Math.max(0, (t - 0.85) / 0.15) ** 2 - 0.14 * Math.max(0, (t - 0.955) / 0.045) ** 1.6;
  }
  // the bottom: the bumpers' lower edges rising to the ends, the sills, the wheel arches cut a little closer round the
  // tyres than the plain car's (4.5 cm of room, a current saloon's)
  const Ra = S.wheelRadius + 0.045;
  function bottom(x) {
    let y = sill;
    if (x > axF + Ra) y = lerp(sill, sill + 0.06, smooth((x - axF - Ra) / (L2 - axF - Ra)));
    if (x < axR - Ra) y = lerp(sill, sill + 0.13, smooth((axR - Ra - x) / (axR - Ra + L2)));
    for (const ax of [axF, axR]) { const d = x - ax; if (Math.abs(d) <= Ra) y = Math.max(y, S.wheelRadius + Math.sqrt(Ra * Ra - d * d)); }
    return y;
  }
  // in plan: the nose's and tail's corners rounded further, the doors a centimetre in from the arches
  function halfWidth(x) {
    if (x > axF) return HW * (1 - 0.09 * ((x - axF) / (L2 - axF)) ** 2.4);
    if (x < axR) return HW * (1 - 0.07 * ((axR - x) / (axR + L2)) ** 2.6);
    return HW - 0.008 * Math.sin(Math.PI * (x - axR) / (axF - axR)) ** 2;
  }
  // the glasshouse: the plain car's windscreen and roof, then a fastback rear window down to the boot
  const y0 = base.roof(S.roofRearX), y1 = top(deckStart) + 0.005;
  function roof(x) {
    if (x >= S.roofRearX) return base.roof(x);
    if (x > deckStart) { const u = (S.roofRearX - x) / (S.roofRearX - deckStart); return y0 - (y0 - y1) * u ** 1.45; }
    return top(x);
  }
  // (the bonnet's and the boot lid's crown: their middles higher than their edges)
  const crown = x => x > S.cowlX ? 0.026 * smooth((x - S.cowlX) / 0.3) * (1 - 0.6 * smooth((x - L2 + 0.35) / 0.3))
    : x < S.deckX ? 0.02 * smooth((S.deckX - x) / 0.25) : 0;
  // (a character line along each side, a ridge 5 mm proud just over the door handles that catches the light, fading
  // out over the wheel arches' ends)
  const ridge = (x, v) => 0.005 * Math.exp(-(((v - 0.52) / 0.035) ** 2)) * smooth((x + L2 - 0.25) / 0.3) * smooth((L2 - 0.3 - x) / 0.3);
  const sh = { L2, HW, axF, axR, R: Ra, sill, top, bottom, halfWidth, roof, deckStart, crown, cowlY, ridge };
  const sec = x => { const yb = bottom(x), yt = top(x); return { yc: (yb + yt) / 2, hh: (yt - yb) / 2, hw: halfWidth(x) }; };
  const zAt = (x, y) => {
    const { yc, hh, hw } = sec(x), v = (y - yc) / hh;
    if (Math.abs(v) >= 1) return 0;
    const p = v > 0 ? P_TOP : P_BOTTOM;
    return hw * (1 - Math.abs(v) ** p) ** (1 / p) * draw(v) + sh.ridge(x, v);
  };
  const endAt = (y, z, dir) => { let x = dir * L2; while (Math.abs(x) > 1 && zAt(x, y) < Math.abs(z)) x -= dir * 0.002; return x; };
  sh.surf = { zAt, noseAt: (y, z) => endAt(y, z, 1), tailAt: (y, z) => endAt(y, z, -1) };
  sh.sec = sec;
  sh.glassBottom = x => { const yb = bottom(x), yt = top(x); return (yb + yt) / 2 + 0.92 * (yt - yb) / 2; };
  sh.glassHalf = (x, v) => lerp(zAt(x, sh.glassBottom(x)) - 0.006, HW - 0.27, v);
  return sh;
}
// a section of the lower body: [z, y] round it from the bottom middle, its top crowned
function bodySection(sh, x, N, scale = 1) {
  const { yc, hh: hh0, hw: hw0 } = sh.sec(x), hh = hh0 * scale, hw = hw0 * scale, c0 = sh.crown(x);
  const out = [];
  for (let i = 0; i < N; i++) {
    const t = -Math.PI / 2 + (i / N) * Math.PI * 2, c = Math.cos(t), s = Math.sin(t), p = s > 0 ? P_TOP : P_BOTTOM;
    const v = Math.sign(s) * Math.abs(s) ** (2 / p);
    const z = hw * Math.sign(c) * Math.abs(c) ** (2 / p) * draw(v) + Math.sign(c) * sh.ridge(x, v);
    const cr = v > 0 ? c0 * (1 - (z / hw) ** 2) * v ** 8 : 0;
    out.push([z, yc + hh * v + cr]);
  }
  return out;
}
function glassSection(sh, x, N) {
  const yb = sh.glassBottom(x), yt = sh.roof(x), out = [];
  const side = Math.floor(N * 0.3), over = N - 2 * side;
  for (let i = 0; i < side; i++) { const v = i / side; out.push([sh.glassHalf(x, v * 0.92), lerp(yb, yt - 0.05, v)]); }
  for (let i = 0; i <= over; i++) {
    const a = (i / over) * Math.PI, hz = sh.glassHalf(x, 0.92 + 0.08 * Math.sin(a)), c = Math.cos(a);
    out.push([hz * Math.sign(c) * Math.abs(c) ** 0.45, yt - 0.05 + 0.05 * Math.sin(a) ** 0.6]);
  }
  for (let i = side - 1; i > 0; i--) { const v = i / side; out.push([-sh.glassHalf(x, v * 0.92), lerp(yb, yt - 0.05, v)]); }
  return out;
}
// a loft through sections (loops of [z, y] at each x), closed round, each end capped by its own fan (so the caps'
// shading does not bleed into the sides)
function loft(xs, sectionAt, { caps = true } = {}) {
  const rows = xs.map(x => sectionAt(x)), N = rows[0].length, pos = [], idx = [];
  for (let r = 0; r < rows.length; r++) for (const [z, y] of rows[r]) pos.push(xs[r], y, z);
  for (let r = 0; r + 1 < rows.length; r++) for (let i = 0; i < N; i++) {
    const a = r * N + i, b = r * N + (i + 1) % N, c = (r + 1) * N + i, d = (r + 1) * N + (i + 1) % N;
    idx.push(a, c, b, b, c, d);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setIndex(idx);
  g.computeVertexNormals();
  const parts = [g];
  if (caps) for (const r of [0, rows.length - 1]) {
    const row = rows[r], cy = row.reduce((t, p) => t + p[1], 0) / N, cp = [xs[r], cy, 0], ci = [];
    for (const [z, y] of row) cp.push(xs[r], y, z);
    for (let i = 0; i < N; i++) ci.push(0, 1 + i, 1 + (i + 1) % N);
    const cg = new THREE.BufferGeometry(); cg.setAttribute("position", new THREE.Float32BufferAttribute(cp, 3)); cg.setIndex(ci); cg.computeVertexNormals();
    parts.push(cg);
  }
  const merged = mergeGeometries(parts.map(p => p.toNonIndexed()), false);
  return { geo: merged, rows, N, smoothGeo: g };
}
// a band over part of the glasshouse loft, pushed out along each section's own outward direction
function band(L, xs, r0, r1, j0, j1, out) {
  const pos = [], idx = [], W = j1 - j0 + 1;
  for (let r = r0; r <= r1; r++) {
    const row = L.rows[r], cy = row.reduce((t, p) => t + p[1], 0) / row.length;
    for (let j = j0; j <= j1; j++) {
      const [z, y] = row[(j + L.N) % L.N], dy = y - cy, n = Math.hypot(z, dy) || 1;
      pos.push(xs[r], y + dy / n * out, z + z / n * out);
    }
  }
  for (let r = 0; r < r1 - r0; r++) for (let j = 0; j < W - 1; j++) { const a = r * W + j, b = a + 1, c = a + W, d = c + 1; idx.push(a, c, b, b, c, d); }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}
// a strip laid on the body round an end (as body.js stripOn), its lower and upper edges each a function of the way
// along it (0 at s0, 1 at s1), with texture coordinates (u along, v up); the outlines memoised by height
function stripper(sh, outlineAt, onOutline) {
  const memo = new Map();
  const outline = (y, end) => { const k = `${end}:${Math.round(y / 0.003)}`; if (!memo.has(k)) memo.set(k, outlineAt(sh, Math.round(y / 0.003) * 0.003, end)); return memo.get(k); };
  return (end, lo, hi, s0, s1, out = 0.004, rows = 4) => {
    const fLo = typeof lo === "number" ? () => lo : lo, fHi = typeof hi === "number" ? () => hi : hi;
    const n = Math.max(2, Math.ceil(Math.abs(s1 - s0) / 0.012) + 1), pos = [], uv = [], idx = [];
    for (let r = 0; r < rows; r++) for (let k = 0; k < n; k++) {
      const f = k / (n - 1), y = lerp(fLo(f), fHi(f), r / (rows - 1));
      const [x, z] = onOutline(outline(y, end), lerp(s0, s1, f), end, out);
      pos.push(x, y, z); uv.push(f, r / (rows - 1));
    }
    for (let r = 0; r + 1 < rows; r++) for (let k = 0; k + 1 < n; k++) { const a = r * n + k, b = a + 1, c = a + n, d = c + 1; idx.push(a, b, c, b, d, c); }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
    g.setIndex(idx); g.computeVertexNormals();
    return g;
  };
}
// a rounded rectangle's outline, superelliptic, n points
const superLoop = (a, b, p, n, cx = 0) => Array.from({ length: n }, (_, i) => {
  const t = (i / n) * Math.PI * 2, c = Math.cos(t), s = Math.sin(t);
  return [cx + a * Math.sign(c) * Math.abs(c) ** (2 / p), b * Math.sign(s) * Math.abs(s) ** (2 / p)];
});
// a shell lofted through outlines at depths (each [loop of [x, y], z]), in its own frame, capped at the last
function shell(loops) {
  const N = loops[0][0].length, pos = [], idx = [];
  for (const [loop, z] of loops) for (const [x, y] of loop) pos.push(x, y, z);
  for (let r = 0; r + 1 < loops.length; r++) for (let i = 0; i < N; i++) {
    const a = r * N + i, b = r * N + (i + 1) % N, c = a + N, d = b + N; idx.push(a, b, c, b, d, c);
  }
  const last = loops[loops.length - 1], ctr = pos.length / 3, cx = last[0].reduce((t, p) => t + p[0], 0) / N, cy = last[0].reduce((t, p) => t + p[1], 0) / N;
  pos.push(cx, cy, last[1]);
  for (let i = 0; i < N; i++) idx.push(ctr, (loops.length - 1) * N + (i + 1) % N, (loops.length - 1) * N + i);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}
const tube = (pts, r, seg = 6) => new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), Math.max(4, pts.length * 3), r, seg, false);

// ---- the wheel ----------------------------------------------------------------------------------------------------
function wheelParts(S) {
  const Rw = S.wheelRadius, Rr = S.rimRadius, Tw = S.tyreWidth;
  // the tyre: a rounded section, the sidewalls bulging a little, turned round the axle (z)
  const prof = [];
  const half = Tw / 2;
  const pts = [[Rr - 0.004, -half + 0.018], [Rr + 0.012, -half + 0.004], [Rr + 0.05, -half - 0.004], [Rw - 0.05, -half - 0.006], [Rw - 0.022, -half + 0.0],
    [Rw - 0.006, -half + 0.016], [Rw, -half + 0.04], [Rw, half - 0.04], [Rw - 0.006, half - 0.016], [Rw - 0.022, half - 0.0], [Rw - 0.05, half + 0.006],
    [Rr + 0.05, half + 0.004], [Rr + 0.012, half - 0.004], [Rr - 0.004, half - 0.018]];
  for (const [r, y] of pts) prof.push(new THREE.Vector2(r, y));
  const tyre = new THREE.LatheGeometry(new THREE.SplineCurve(prof).getPoints(40), 64).rotateX(Math.PI / 2);
  // (the spline swells a hair past its points: brought back so the tread's radius is the tyre's own, 0.334 m)
  { const q = tyre.attributes.position; let mr = 0; for (let i = 0; i < q.count; i++) mr = Math.max(mr, Math.hypot(q.getX(i), q.getY(i))); tyre.scale(Rw / mr, Rw / mr, 1); }
  // the rim's face: five twin spokes, the openings between them, dished toward the hub
  const face = new THREE.Shape();
  face.absarc(0, 0, Rr - 0.004, 0, Math.PI * 2, false);
  const ri = 0.07, ro = Rr - 0.03, hw = 0.011;
  const spokes = [];
  for (let k = 0; k < 5; k++) { const a = (k / 5) * Math.PI * 2 + Math.PI / 2; spokes.push(a - 0.13, a + 0.13); }
  // (each opening between spoke i's edge and spoke i+1's, the spokes of constant width; the narrow gap of a twin
  // starts further out)
  for (let i = 0; i < spokes.length; i++) {
    const a0 = spokes[i], a1 = spokes[(i + 1) % spokes.length] + (i + 1 === spokes.length ? Math.PI * 2 : 0), narrow = i % 2 === 0;
    const rin = narrow ? 0.12 : ri + 0.012, hole = new THREE.Path();
    /** @type {[number, number][]} */ const edge = [];
    /** @returns {[number, number]} */
    const at = (a, r, s) => [Math.cos(a) * r - s * Math.sin(a) * hw, Math.sin(a) * r + s * Math.cos(a) * hw];
    for (let q = 0; q <= 6; q++) { const r = lerp(rin, ro, q / 6); edge.push(at(a0, r, 1)); }
    const outerA0 = Math.atan2(edge[6][1], edge[6][0]);
    /** @type {[number, number][]} */ const back = [];
    for (let q = 6; q >= 0; q--) { const r = lerp(rin, ro, q / 6); back.push(at(a1, r, -1)); }
    let outerA1 = Math.atan2(back[0][1], back[0][0]);
    while (outerA1 < outerA0) outerA1 += Math.PI * 2;
    hole.moveTo(...edge[0]);
    for (const p of edge.slice(1)) hole.lineTo(...p);
    for (let q = 1; q < 8; q++) { const a = lerp(outerA0, outerA1, q / 8), r = Math.hypot(...edge[6]); hole.lineTo(Math.cos(a) * r, Math.sin(a) * r); }
    for (const p of back) hole.lineTo(...p);
    const inA0 = Math.atan2(back[6][1], back[6][0]); let inA1 = Math.atan2(edge[0][1], edge[0][0]);
    while (inA1 > inA0) inA1 -= Math.PI * 2;
    for (let q = 1; q < 4; q++) { const a = lerp(inA0, inA1, q / 4), r = Math.hypot(...back[6]); hole.lineTo(Math.cos(a) * r, Math.sin(a) * r); }
    hole.closePath();
    face.holes.push(hole);
  }
  const rim = new THREE.ExtrudeGeometry(face, { depth: 0.018, bevelEnabled: true, bevelThickness: 0.004, bevelSize: 0.003, bevelSegments: 2, curveSegments: 24 });
  // (dished: the hub 4 cm in from the rim's lip)
  { const p = rim.attributes.position; for (let i = 0; i < p.count; i++) { const r = Math.hypot(p.getX(i), p.getY(i)); p.setZ(i, p.getZ(i) - 0.04 * (1 - (r / Rr) ** 1.6)); } }
  rim.computeVertexNormals();
  // the lip round the face, polished, and the barrel behind, darker
  const lip = new THREE.TorusGeometry(Rr - 0.006, 0.009, 8, 64);
  lip.translate(0, 0, 0.018);
  const barrel = new THREE.CylinderGeometry(Rr - 0.004, Rr - 0.004, Tw - 0.02, 48, 1, true).rotateX(Math.PI / 2).translate(0, 0, -Tw / 2 + 0.03);
  // the centre cap and the five wheel nuts, in the dish
  const cap = new THREE.CylinderGeometry(0.03, 0.034, 0.012, 24).rotateX(Math.PI / 2).translate(0, 0, -0.03);
  const nuts = [];
  for (let k = 0; k < 5; k++) { const a = (k / 5) * Math.PI * 2; nuts.push(new THREE.CylinderGeometry(0.0085, 0.0085, 0.014, 6).rotateX(Math.PI / 2).translate(Math.cos(a) * 0.052, Math.sin(a) * 0.052, -0.032)); }
  const hubDark = new THREE.CylinderGeometry(0.075, 0.075, 0.006, 24).rotateX(Math.PI / 2).translate(0, 0, -0.04);
  const disc = new THREE.RingGeometry(0.06, 0.165, 40);
  const hat = new THREE.CylinderGeometry(0.075, 0.075, 0.03, 24).rotateX(Math.PI / 2);
  return { tyre, rim, lip, barrel, cap, nuts: mergeGeometries(nuts.map(n => n.toNonIndexed()), false), hubDark, disc, hat, Tw };
}

// ---- the build ------------------------------------------------------------------------------------------------------
/**
 * @param {any} api   what buildBody returns (changed in place: its parts restyled, its methods wrapped)
 * @param {any} S     the car's figures (src/car/spec.js CAR)
 * @param {any} inner buildBody's own parts and helpers
 */
export function upgradeBody(api, S, inner) {
  const { group, lamps, wheels, wipers, plates, panes } = api;
  const { base, outlineAt, onOutline, mirrorSides, bonnet, bonnetLid, bootLid, sideMirror, PLATE } = inner;
  const M = carMaterials(S.paint);
  const sh = realShape(S, base), L2 = sh.L2;
  const strip = stripper(sh, outlineAt, onOutline);
  const mesh = (geo, mat, name) => { const m = new THREE.Mesh(geo, mat); m.name = name; return m; };
  // (the plain car's merged meshes leave the group; ours take their places in api.meshes)
  for (const m of Object.values(api.meshes)) group.remove(m);
  const parts = { paint: [], gloss: [], satin: [], seam: [], chrome: [], rubber: [], seat: [], interior: [], grille: [], lens: [], redLens: [], bowl: [] };
  const add = (k, g) => { parts[k].push(g.index ? g.toNonIndexed() : g); return g; };

  // the lower body
  const xs = [];
  for (let x = -L2; x <= L2 + 1e-6; x += 0.035) xs.push(+x.toFixed(4));
  for (const ax of [sh.axF, sh.axR]) for (const d of [-sh.R - 0.004, -sh.R + 0.004, sh.R - 0.004, sh.R + 0.004]) xs.push(ax + d);
  for (const d of [0.006, 0.015, 0.03, 0.05, 0.08]) xs.push(L2 - d, -L2 + d);
  xs.sort((a, b) => a - b);
  const xsU = xs.filter((x, i) => i === 0 || x - xs[i - 1] > 0.002);
  const endScale = x => { const d = Math.min(L2 - x, x + L2); return d >= 0.06 ? 1 : 0.9 + 0.1 * Math.sqrt(1 - (1 - d / 0.06) ** 2); };
  const NB = 72;
  const lower = loft(xsU, x => bodySection(sh, x, NB, endScale(x)));
  add("paint", lower.geo);

  // the glasshouse: glass over the whole of it; the roof and the A and C pillars in paint, the B pillars piano black,
  // a chrome line round the side windows
  const NG = 56, NGS = 36, gx = [];
  for (let k = 0; k <= NG; k++) gx.push(lerp(S.cowlX + 0.02, sh.deckStart - 0.01, k / NG));
  gx.reverse();
  const house = loft(gx, x => glassSection(sh, x, NGS));
  const glass = mesh(house.geo, M.glass, "car:glass"); glass.renderOrder = 2;
  const rowAt = x => gx.reduce((b, v, i) => (Math.abs(v - x) < Math.abs(gx[b] - x) ? i : b), 0);
  const sideN = Math.floor(NGS * 0.3), overN = NGS - 2 * sideN;
  add("paint", band(house, gx, rowAt(S.roofRearX - 0.1), rowAt(S.roofFrontX - 0.06), sideN + 1, sideN + overN - 1, 0.006));
  const aR0 = rowAt(S.roofFrontX), aR1 = rowAt(S.cowlX + 0.02);
  add("paint", band(house, gx, aR0, aR1, sideN - 3, sideN + 1, 0.007));
  add("paint", band(house, gx, aR0, aR1, sideN + overN - 1, sideN + overN + 3, 0.007));
  // (the C pillars from the rear window back to a small quarter glass behind the rear doors, a slim black frame
  // between the door's glass and the quarter glass)
  const cR0 = rowAt(sh.deckStart), cR1 = rowAt(S.rearDoorX - 0.24);
  const qR0 = rowAt(S.rearDoorX - 0.035), qR1 = Math.max(qR0 + 1, rowAt(S.rearDoorX + 0.005));
  add("gloss", band(house, gx, qR0, qR1, 0, sideN, 0.0068));
  add("gloss", band(house, gx, qR0, qR1, sideN + overN, NGS - 1, 0.0068));
  add("paint", band(house, gx, cR0, cR1, 0, sideN, 0.006));
  add("paint", band(house, gx, cR0, cR1, sideN + overN, NGS - 1, 0.006));
  const bR0 = rowAt(S.bPillarX - 0.05), bR1 = Math.max(bR0 + 1, rowAt(S.bPillarX + 0.05));
  add("gloss", band(house, gx, bR0, bR1, 0, sideN, 0.0068));
  add("gloss", band(house, gx, bR0, bR1, sideN + overN, NGS - 1, 0.0068));
  // (the roof's edge over the side windows, and the chrome line under it)
  const rR0 = rowAt(S.rearDoorX - 0.02), rR1 = rowAt(S.roofFrontX - 0.02);
  add("paint", band(house, gx, rR0, rR1, sideN - 1, sideN + 1, 0.0072));
  add("paint", band(house, gx, rR0, rR1, sideN + overN - 1, sideN + overN + 1, 0.0072));
  // (a line along the glasshouse at one of its section points j, from row r0 to r1, pushed out)
  const lineOn = (j, r0, r1, out) => {
    const pts = [];
    for (let r = r0; r <= r1; r++) {
      const row = house.rows[r], cy = row.reduce((t, p) => t + p[1], 0) / row.length, [z, y] = row[j], dy = y - cy, n = Math.hypot(z, dy) || 1;
      pts.push(new THREE.Vector3(gx[r], y + dy / n * out, z + z / n * out));
    }
    return pts;
  };
  add("chrome", tube(lineOn(sideN - 2, rR0, rR1, 0.008), 0.0045, 5));
  add("chrome", tube(lineOn(sideN + overN + 2, rR0, rR1, 0.008), 0.0045, 5));
  // (the belt's chrome under the side windows, and a black seal under it)
  for (const side of [-1, 1]) {
    const pts = [], seal = [];
    for (let x = S.rearDoorX - 0.02; x <= S.cowlX - 0.06; x += 0.04) {
      const y = sh.top(x) - 0.012;
      pts.push(new THREE.Vector3(x, y, side * (sh.surf.zAt(x, y - 0.01) + 0.002)));
      seal.push(new THREE.Vector3(x, y + 0.008, side * (sh.surf.zAt(x, y - 0.01) - 0.004)));
    }
    add("chrome", tube(pts, 0.0065, 6));
    add("satin", tube(seal, 0.008, 5));
  }
  // the cowl panel over the wipers' rest: a black plastic cover from the bonnet's back edge over the windscreen's foot,
  // so the parked wipers lie under it, as a modern saloon's do
  {
    const rake = Math.atan2(S.height - S.beltline, S.cowlX - S.roofFrontX), back = 0.11, NZ = 40, NX = 6, pos = [], idx = [];
    for (let i = 0; i <= NX; i++) for (let k = 0; k <= NZ; k++) {
      const f = i / NX, x = S.cowlX + 0.01 - back * f * Math.cos(rake), zf = k / NZ * 2 - 1;
      const hz = sh.glassHalf(x, 0) - 0.004;
      // (its top 3.5 cm off the glass at the back edge, meeting the bonnet's crown at the front)
      const yGlass = Math.max(sh.top(S.cowlX), sh.roof(x));
      const y = yGlass + 0.003 + 0.02 * Math.sin(Math.PI / 2 * f) ** 0.7 + sh.crown(S.cowlX + 0.31) * 0.3 * (1 - zf * zf) * (1 - f);
      pos.push(x, y, zf * hz);
    }
    for (let i = 0; i < NX; i++) for (let k = 0; k < NZ; k++) { const a = i * (NZ + 1) + k, b = a + 1, c = a + NZ + 1, d = c + 1; idx.push(a, c, b, b, c, d); }
    const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals();
    // (its back edge rolled down onto the glass)
    const edge = [];
    for (let k = 0; k <= NZ; k++) { const p = (NX * (NZ + 1) + k) * 3; edge.push(new THREE.Vector3(pos[p], pos[p + 1] - 0.01, pos[p + 2])); }
    var cowl = mesh(g, M.satin, "car:cowl");
    var cowlEdge = mesh(tube(edge, 0.01, 8), M.satin, "car:cowl");
    var cowlGap = mesh(tube(edge.map(v => v.clone().add(new THREE.Vector3(-0.003, -0.009, 0))), 0.004, 5), M.seam, "car:cowl");
  }

  // seams: the doors' cuts, the bonnet's and the boot lid's edges; door handles; the lower sills in satin black
  const seam = pts => add("seam", tube(pts, 0.0022, 4));
  const sidePt = (x, y, side, out = 0.0015) => new THREE.Vector3(x, y, side * (sh.surf.zAt(x, y) + out));
  for (const side of [-1, 1]) {
    for (const x of [S.frontDoorX, S.bPillarX - 0.02, S.rearDoorX]) {
      const pts = [], y0 = sh.sill + 0.05, y1 = sh.top(x) - 0.02;
      for (let k = 0; k <= 12; k++) { const y = lerp(y0, y1, k / 12); pts.push(sidePt(x - 0.02 * (k / 12) ** 2, y, side)); }
      seam(pts);
    }
    const sill = [];
    for (let x = S.rearDoorX; x <= S.frontDoorX + 1e-6; x += 0.08) sill.push(sidePt(x, sh.sill + 0.06, side));
    seam(sill);
    // (the handles: body coloured, a chrome strip along their tops, flush in a dark pocket)
    for (const x of [S.bPillarX + 0.32, S.rearDoorX + 0.36]) {
      const y = sh.top(x) - 0.11, z = sh.surf.zAt(x, y);
      const h = new THREE.CapsuleGeometry(0.014, 0.13, 4, 10).rotateZ(Math.PI / 2).scale(1, 1, 0.8).translate(x, y, side * (z + 0.008));
      add("paint", h);
      add("chrome", new THREE.CapsuleGeometry(0.004, 0.13, 3, 8).rotateZ(Math.PI / 2).translate(x, y + 0.01, side * (z + 0.017)));
      add("seam", new THREE.CapsuleGeometry(0.02, 0.12, 4, 10).rotateZ(Math.PI / 2).scale(1, 1, 0.15).translate(x, y - 0.004, side * (z + 0.0015)));
    }
    // (the rocker's black cladding between the arches)
    const pts = [];
    for (let x = sh.axR + sh.R + 0.03; x <= sh.axF - sh.R - 0.03; x += 0.05) pts.push(sidePt(x, sh.sill + 0.03, side, -0.008));
    add("satin", tube(pts, 0.026, 8));
  }
  // (the height of the lower body's top surface at (x, z), its crown included, from its section)
  const topAt = (x, z) => {
    const row = bodySection(sh, x, 400, endScale(x)); let best = null;
    for (const [zz, yy] of row) if (yy > sh.sec(x).yc && (best === null || Math.abs(zz - z) < Math.abs(best[0] - z))) best = [zz, yy];
    return best ? best[1] : sh.top(x);
  };
  const lidSeam = (x0, x1, inset) => {
    for (const side of [-1, 1]) {
      const pts = [];
      for (let k = 0; k <= 14; k++) { const x = lerp(x0, x1, k / 14), y = topAt(x, sh.halfWidth(x) - inset); pts.push(new THREE.Vector3(x, y + 0.0015, side * (sh.halfWidth(x) - inset))); }
      seam(pts);
    }
  };
  lidSeam(S.cowlX + 0.03, L2 - 0.12, 0.2);
  lidSeam(-L2 + 0.1, sh.deckStart - 0.03, 0.2);
  // (the fuel cover's ring)
  { const F = inner.fuel, ring = [];
    for (let k = 0; k <= 24; k++) { const a = (k / 24) * Math.PI * 2; ring.push(new THREE.Vector3(F.x + Math.cos(a) * F.r, F.y + Math.sin(a) * F.r, F.z + 0.001)); }
    seam(ring); }

  // the arches' liners and a floor under the car
  for (const ax of [sh.axF, sh.axR]) for (const side of [-1, 1]) {
    add("rubber", new THREE.CylinderGeometry(sh.R - 0.005, sh.R - 0.005, 0.34, 28, 1, true, Math.PI / 2, Math.PI).rotateX(Math.PI / 2).translate(ax, S.wheelRadius, side * (sh.HW - 0.17)));
    add("rubber", new THREE.CircleGeometry(sh.R, 28, 0, Math.PI).rotateY(side > 0 ? Math.PI : 0).translate(ax, S.wheelRadius, side * (sh.HW - 0.33)));
  }
  add("rubber", new THREE.BoxGeometry(S.wheelbase + 0.6, 0.02, S.width - 0.5).translate((sh.axF + sh.axR) / 2, S.groundClearance + 0.02, 0));

  // ---- the front: a slim upper grille joining the headlamps, the big honeycomb grille in the bumper with its frame,
  // the lower lip, round fog lamps in their pods; the rear bumper's satin black diffuser and a chrome line over the plate
  const hy = S.headlampHeight;
  add("gloss", strip(1, hy - 0.03, hy + 0.012, -0.46, 0.46, 0.003, 3));
  add("chrome", strip(1, hy - 0.036, hy - 0.03, -0.46, 0.46, 0.0045, 2));
  const gLo = S.groundClearance + 0.2, gHi = hy - 0.12;
  add("grille", strip(1, f => gLo + 0.03 * Math.abs(f - 0.5) * 2, f => gHi - 0.03 * Math.abs(f - 0.5) * 2, -0.48, 0.48, 0.002, 6));
  add("chrome", strip(1, f => gHi - 0.03 * Math.abs(f - 0.5) * 2, f => gHi + 0.008 - 0.03 * Math.abs(f - 0.5) * 2, -0.49, 0.49, 0.004, 2));
  add("satin", strip(1, S.groundClearance + 0.08, S.groundClearance + 0.15, -0.72, 0.72, 0.003, 3));
  for (const sd of [-1, 1]) add("satin", strip(1, S.groundClearance + 0.2, S.groundClearance + 0.29, sd * 0.62, sd * 0.84, 0.003, 3));
  { const yb = sh.bottom(-L2 + 0.05);
    add("satin", strip(-1, yb + 0.005, yb + 0.075, -0.9, 0.9, 0.003, 3));
    // (the rear bumper's top edge, a seam round the tail from arch to arch)
    add("seam", strip(-1, 0.585, 0.59, -1.25, 1.25, 0.0015, 2)); }
  for (const sd of [-1, 1]) add("chrome", strip(-1, S.groundClearance + 0.2, S.groundClearance + 0.207, sd * 0.25, sd * 0.6, 0.0045, 2));
  const tY = S.deckHeight - 0.1;
  add("chrome", strip(-1, tY - 0.012, tY - 0.004, -0.36, 0.36, 0.005, 2));

  // the plates: on the grille's middle at the front, on the boot's face at the back, each on a dark backing
  const fpy = S.groundClearance + 0.31, rpy = S.deckHeight - 0.33;
  plates.forEach((m, i) => {
    const front = i === 0, y = front ? fpy : rpy, x = front ? sh.surf.noseAt(y, PLATE.widthM / 2) + 0.012 : sh.surf.tailAt(y, PLATE.widthM / 2) - 0.008;
    m.position.set(x, y, 0);
    add("satin", new THREE.BoxGeometry(0.012, PLATE.heightM + 0.02, PLATE.widthM + 0.02).translate(x - Math.sign(x) * 0.007, y, 0));
  });

  // ---- the lamps: the same meshes, new shapes and darker unlit colours; clear and red covers over them -------------
  const setLamp = (m, geo, off) => {
    m.geometry.dispose(); m.geometry = geo;
    if (off) { const lit = !m.material.color.equals(m.userData.off); m.userData.off = new THREE.Color(off); if (!lit) m.material.color.copy(m.userData.off); }
  };
  // headlamps: slim, swept up and back at their outer ends; the daytime strip along their tops; the indicators at their
  // outer ends
  const headLo = f => hy - 0.05 + 0.02 * f, headHi = f => hy + 0.028 + 0.035 * f ** 1.5;
  lamps.head.forEach((m, i) => { const sd = i ? 1 : -1; setLamp(m, strip(1, headLo, headHi, sd * 0.46, sd * 0.86, 0.004, 4), "#566066"); });
  lamps.drl.forEach((m, i) => { const sd = i ? 1 : -1; setLamp(m, strip(1, f => headHi(f) - 0.012, f => headHi(f) - 0.005, sd * 0.47, sd * 0.88, 0.0055, 2), "#7d868c"); });
  for (const [list, sd] of [[lamps.left, -1], [lamps.right, 1]]) {
    setLamp(list[0], strip(1, f => headLo(0.7 + 0.3 * f), f => headLo(0.7 + 0.3 * f) + 0.016, sd * 0.7, sd * 0.86, 0.0048, 2), "#4a4232");
    setLamp(list[1], strip(-1, tY - 0.066, tY - 0.046, sd * 0.62, sd * 0.86, 0.0055, 2), "#4a1410");
    // (the repeater on the mirror's housing: a thin strip along its outer lower edge, set below with the housings)
  }
  for (let i = 0; i < 2; i++) {
    const sd = i ? 1 : -1;
    add("lens", strip(1, f => headLo(f) - 0.004, f => headHi(f) + 0.004, sd * 0.45, sd * 0.87, 0.0085, 5));
    add("bowl", strip(1, f => headHi(f) - 0.004, headHi, sd * 0.46, sd * 0.86, 0.0045, 2));
    // (two projector lenses in each lamp)
    for (const s of [0.58, 0.7]) {
      const o = outlineAt(sh, hy - 0.005, 1), [x, z] = onOutline(o, sd * s, 1, 0.006);
      add("chrome", new THREE.TorusGeometry(0.014, 0.003, 6, 20).rotateY(Math.PI / 2).translate(x, hy - 0.006, z));
      add("gloss", new THREE.CircleGeometry(0.012, 20).rotateY(Math.PI / 2).translate(x + 0.001, hy - 0.006, z));
    }
  }
  // tail lamps: a slim band round each rear corner, taller toward the side; the reverse lamps inboard below them
  const tailLo = f => tY - 0.04 - 0.02 * f, tailHi = f => tY + 0.03 + 0.006 * f;
  lamps.tail.forEach((m, i) => { const sd = i ? 1 : -1; setLamp(m, strip(-1, tailLo, tailHi, sd * 0.34, sd * 1.0, 0.0045, 4), "#741612"); });
  lamps.reverse.forEach((m, i) => { const sd = i ? 1 : -1; setLamp(m, strip(-1, tY - 0.066, tY - 0.046, sd * 0.38, sd * 0.6, 0.0055, 2), "#5c6064"); });
  for (let i = 0; i < 2; i++) {
    const sd = i ? 1 : -1;
    add("redLens", strip(-1, tY - 0.07, f => tailHi(f) + 0.004, sd * 0.33, sd * 1.01, 0.009, 5));
  }
  lamps.brakeHigh.forEach(m => {
    setLamp(m, new THREE.BoxGeometry(0.02, 0.018, 0.3), null);
    const x = sh.deckStart + 0.12; m.position.set(x, sh.roof(x) - 0.04, 0);
  });
  lamps.fog.forEach((m, i) => {
    const sd = i ? 1 : -1, y = S.groundClearance + 0.245, o = outlineAt(sh, y, 1), [x, z] = onOutline(o, sd * 0.7, 1, 0.006);
    setLamp(m, new THREE.CircleGeometry(0.032, 24).rotateY(Math.PI / 2 + sd * 0.35).translate(x, y, z), "#3d4448");
    add("chrome", new THREE.TorusGeometry(0.034, 0.004, 6, 24).rotateY(Math.PI / 2 + sd * 0.35).translate(x + 0.001, y, z));
  });
  lamps.marker.forEach((m, i) => {
    const front = i < 2, sd = i % 2 ? 1 : -1;
    setLamp(m, front ? strip(1, S.groundClearance + 0.37, S.groundClearance + 0.385, sd * 1.0, sd * 1.08, 0.004, 2)
      : strip(-1, S.groundClearance + 0.42, S.groundClearance + 0.435, sd * 1.04, sd * 1.12, 0.004, 2), null);
  });
  lamps.plate.forEach(m => { m.position.set(sh.surf.tailAt(rpy + 0.09, 0.05) - 0.004, rpy + 0.09, 0); });

  // ---- the mirrors: each housing a rounded shell behind its glass, swelling forward to a dome, on a sculpted arm ----
  for (const ms of mirrorSides) {
    const m = sideMirror(S, ms.side), P = m.pivot;
    for (const o of [...ms.pivot.children]) if (o.name === "car:mirror") ms.pivot.remove(o);
    const a = m.glass[0] / 2 + 0.014, b = m.glass[1] / 2 + 0.014, loops = [];
    // (its local frame: x across the glass, y up, z out of the glass's face; the shell goes back to -z)
    for (let k = 0; k <= 10; k++) {
      const t = k / 10, z = 0.006 - 0.1 * t, sc = Math.sqrt(1 - (t * 0.94) ** 2.2), sx = sc * (1 - 0.18 * t);
      loops.push([superLoop(a * sx, b * sc * (1 - 0.1 * t), 4.5, 48, -ms.side * 0.0 + ms.side * 0.015 * t), z]);
    }
    const shellGeo = shell(loops);
    const lipLoops = [[superLoop(a, b, 4.5, 48), 0.006], [superLoop(a - 0.006, b - 0.006, 4.5, 48), 0.004], [superLoop(a - 0.008, b - 0.008, 4.5, 48), -0.004]];
    const lipGeo = shell(lipLoops);
    const back = new THREE.PlaneGeometry(m.glass[0] + 0.02, m.glass[1] + 0.02).translate(0, 0, -0.003);
    const place = g => { g.applyMatrix4(new THREE.Matrix4().makeRotationY(m.yaw)); g.translate(m.x - P[0], m.y - P[1], m.z - P[2]); return g; };
    const shellM = mesh(place(shellGeo), M.paint, "car:mirror"), lipM = mesh(place(lipGeo), M.gloss, "car:mirror"), backM = mesh(place(back), M.satin, "car:mirror");
    // the arm: a tapered blade from the door's front corner out to the housing's inner end
    const reach = Math.abs(m.armTo - m.armFrom);
    const arm = new THREE.CapsuleGeometry(0.016, reach, 4, 12).rotateX(Math.PI / 2).scale(1.9, 0.75, 1);
    arm.translate(m.x + 0.045 - P[0], m.armY + 0.004 - P[1], ms.side * (Math.min(m.armFrom, m.armTo) + reach / 2) - P[2]);
    const foot = new THREE.CapsuleGeometry(0.02, 0.08, 4, 12).rotateZ(Math.PI / 2).scale(1, 0.8, 0.6);
    foot.translate(m.x + 0.05 - P[0], m.armY - 0.002 - P[1], ms.side * (m.armFrom + 0.004) - P[2]);
    const armM = mesh(mergeGeometries([arm.toNonIndexed(), foot.toNonIndexed()], false), M.gloss, "car:mirror");
    ms.pivot.add(shellM, lipM, backM, armM);
    const g = ms.pivot.children.find(o => o.name === "car:mirror-glass");
    if (g) g.material = M.mirror;
  }
  // (the repeaters, on each housing's outer lower edge)
  for (const [list, side] of [[lamps.left, -1], [lamps.right, 1]]) {
    const m = sideMirror(S, side), r = list[2];
    r.geometry.dispose(); r.geometry = new THREE.CapsuleGeometry(0.006, 0.07, 3, 8).rotateZ(Math.PI / 2).rotateY(m.yaw + Math.PI / 2);
    r.position.set(m.x + 0.03, m.y - 0.045, m.z + side * 0.06);
  }

  // ---- what shows through the glass: seats shaped as seats, the dashboard's top, the wheel -----------------------
  const cushion = (w, x, y, z, tilt, len, thick) => {
    const g = new THREE.BoxGeometry(len, thick, w, 6, 4, 6);
    const p = g.attributes.position;
    for (let i = 0; i < p.count; i++) { const v = new THREE.Vector3().fromBufferAttribute(p, i); const k = 1 - 0.25 * ((2 * v.z / w) ** 4) * (v.y > 0 ? 1 : 0.2); p.setXYZ(i, v.x * (1 - 0.1 * (2 * v.y / thick) ** 2), v.y * k, v.z); }
    g.computeVertexNormals();
    return g.rotateZ(tilt).translate(x, y, z);
  };
  for (const z of [S.eye.z, -S.eye.z]) {
    add("seat", cushion(0.5, -0.42, 0.78, z, Math.PI / 2 + 0.18, 0.62, 0.14));
    add("seat", cushion(0.26, -0.5, 1.2, z, 0.1, 0.1, 0.17));
  }
  add("seat", cushion(1.3, -1.25, 0.75, 0, Math.PI / 2 + 0.22, 0.5, 0.14));
  for (const z of [-0.45, 0.45]) add("seat", cushion(0.24, -1.3, 1.1, z, 0.12, 0.09, 0.15));
  add("interior", new THREE.CapsuleGeometry(0.06, S.width - 0.35, 4, 12).rotateX(Math.PI / 2).scale(2.2, 1, 1).translate(S.cowlX - 0.2, S.beltline - 0.04, 0));
  add("interior", new THREE.TorusGeometry(S.steeringWheelDiameter / 2, 0.017, 8, 32).rotateY(Math.PI / 2).rotateZ(-23 * Math.PI / 180).translate(S.eye.x + 0.45, S.eye.y - 0.4, S.eye.z));

  // ---- the windows that open: their panes laid on our glasshouse's sides --------------------------------------------
  for (const p of panes) {
    const [x0, x1, side] = p.name === "driver" || p.name === "passenger" ? [S.bPillarX + 0.07, S.roofFrontX + 0.05, p.name === "driver" ? -1 : 1]
      : [S.rearDoorX + 0.05, S.bPillarX - 0.07, p.name === "rearLeft" ? -1 : 1];
    const xm = (x0 + x1) / 2, y0 = sh.top(xm) + 0.01, y1 = Math.min(sh.roof(xm), S.height) - 0.07, h = y1 - y0;
    const z0 = sh.glassHalf(xm, (y0 - sh.glassBottom(xm)) / (sh.roof(xm) - sh.glassBottom(xm))), zt = sh.glassHalf(xm, 0.88);
    p.holder.position.set(xm, y0, side * (z0 + 0.012)); p.holder.rotation.x = -side * Math.atan2(z0 - zt, h);
    p.h = h;
    p.gap.material = M.seat;
  }
  api.windows();

  // ---- the wheels: rounded tyres, dished alloys, discs and callipers -----------------------------------------------
  const W = wheelParts(S);
  for (const w of wheels) {
    const side = Math.sign(w.knuckle.position.z) || 1, flip = g => (side < 0 ? g.clone().scale(1, 1, -1) : g.clone());
    const old = w.spin.children[0];
    old.geometry.dispose(); old.geometry = W.tyre; old.material = M.tyre;
    const out = W.Tw / 2 - 0.045;
    const rim = mesh(flip(W.rim.clone().translate(0, 0, out - 0.018)), M.alloy, "car:wheel-rim");
    const lip = mesh(flip(W.lip.clone().translate(0, 0, out - 0.018)), M.bright, "car:wheel-rim");
    const barrel = mesh(flip(W.barrel), M.alloyDark, "car:wheel-rim");
    const cap = mesh(flip(W.cap.clone().translate(0, 0, out)), M.alloyDark, "car:wheel-rim");
    const nuts = mesh(flip(W.nuts.clone().translate(0, 0, out)), M.bright, "car:wheel-rim");
    const hub = mesh(flip(W.hubDark.clone().translate(0, 0, out)), M.alloyDark, "car:wheel-rim");
    w.spin.add(rim, lip, barrel, cap, nuts, hub);
    // (the disc and its hat turn with the wheel; the calliper on the knuckle stays)
    const disc = mesh(flip(W.disc.clone().translate(0, 0, -0.005)), M.disc, "car:wheel-disc");
    const hat = mesh(flip(W.hat.clone().translate(0, 0, -0.005)), M.disc, "car:wheel-disc");
    w.spin.add(disc, hat);
    const cal = w.knuckle.children.find(o => o !== w.spin);
    if (cal) {
      cal.geometry = new THREE.CapsuleGeometry(0.03, 0.09, 4, 10).rotateZ(-0.5).scale(1, 1, 0.7);
      cal.material = M.calliper; cal.position.set(-0.11, 0.08, side * 0.0);
    }
  }

  // ---- the wipers: slim tapered arms and blades with their spoilers, the pivots' caps lower, under the cowl --------
  {
    // (the pivots 6 cm back up the glass from the plain car's, 1.2 cm off it, under the cowl panel's back edge)
    const px = S.cowlX - 0.05, n = new THREE.Vector3(Math.cos(S.screenRake), Math.sin(S.screenRake), 0);
    for (const p of wipers) {
      const [arm, blade, cap] = p.children;
      const len = (arm.geometry.parameters?.depth ?? 0.67) / 0.96;
      const a = new THREE.CylinderGeometry(0.0045, 0.008, len * 0.92, 8).rotateX(Math.PI / 2).scale(1.4, 1, 1).translate(0, 0, len * 0.46);
      arm.geometry.dispose(); arm.geometry = a; arm.material = M.satin; arm.position.set(0, 0.004, 0);
      // (the blade: a thin rubber edge on the glass under a spoiler, along the arm)
      const shape = new THREE.Shape(); shape.moveTo(-0.003, 0); shape.lineTo(0.003, 0); shape.lineTo(0.0012, 0.016); shape.lineTo(-0.004, 0.011); shape.closePath();
      const b = new THREE.ExtrudeGeometry(shape, { depth: len * 0.84, bevelEnabled: false }).translate(0, 0, len * 0.12);
      blade.geometry.dispose(); blade.geometry = b; blade.material = M.satin; blade.rotation.set(0, 0, -Math.PI / 2); blade.position.set(-0.011, -0.006, 0);
      cap.geometry.dispose(); cap.geometry = new THREE.CylinderGeometry(0.011, 0.013, 0.012, 14).rotateZ(Math.PI / 2); cap.material = M.satin;
      p.position.set(px + 0.01 * n.x, sh.roof(px) + 0.01 * n.y, p.position.z);
    }
  }

  // ---- the bonnet from the driver's seat, the lids that open: our shape, our paint -----------------------------------
  const bxs = xsU.filter(x => x >= S.cowlX - 0.06);
  const lid = (xsL, under) => loft(xsL, x => bodySection(sh, x, NB, endScale(x)).map(([z, y]) => [z, Math.max(y, sh.top(x) - under)])).geo;
  // (seen from the driver's seat and the dashcam, low over it, the sky's reflection held back a little, so the paint
  // still reads as red at that grazing angle)
  bonnet.geometry.dispose(); bonnet.geometry = lid(bxs, 0.28);
  bonnet.material = M.paint.clone(); bonnet.material.envMapIntensity = 0.5; bonnet.material.clearcoat = 0.5;
  {
    const hx = S.cowlX - 0.06, hy0 = sh.top(hx), g = lid(bxs, 0.03); g.translate(-hx, -hy0 + 0.004, 0);
    bonnetLid.geometry.dispose(); bonnetLid.geometry = g; bonnetLid.material = M.paint;
    const kx = S.deckX + 0.02, ky = sh.top(kx), k = lid(xsU.filter(x => x <= sh.deckStart), 0.03); k.translate(-kx, -ky + 0.004, 0);
    bootLid.geometry.dispose(); bootLid.geometry = k; bootLid.material = M.paint;
  }
  inner.flap.material = M.paint;

  // ---- one mesh a material -----------------------------------------------------------------------------------------
  const mats = { paint: M.paint, gloss: M.gloss, satin: M.satin, seam: M.seam, chrome: M.chrome, rubber: M.rubber, seat: M.seat, interior: M.hard, grille: M.grille, lens: M.lens, redLens: M.redLens, bowl: M.lampBowl };
  const made = {};
  for (const [k, list] of Object.entries(parts)) {
    if (!list.length) continue;
    const clean = list.map(g => { for (const n of Object.keys(g.attributes)) if (!["position", "normal", "uv"].includes(n)) g.deleteAttribute(n);
      if (!g.attributes.normal) g.computeVertexNormals();
      if (!g.attributes.uv) g.setAttribute("uv", new THREE.Float32BufferAttribute(new Float32Array(g.attributes.position.count * 2), 2));
      return g; });
    made[k] = mesh(mergeGeometries(clean, false), mats[k], `car:${k === "paint" ? "paint" : "real-" + k}`);
    if (k === "lens" || k === "redLens") made[k].renderOrder = 3;
  }
  if (made.grille) { const t = M.grille.map; if (t) t.repeat.set(14, 3); }
  // (the light the street cannot reach, painted into the paint's colour (the reflections stay whole): the lower body
  // darker toward the sills and under the car, the wheel arches' rims in their own shadow; a light map has no shadows,
  // so without this the flanks are as bright as the roof)
  if (made.paint) {
    const g = made.paint.geometry, p = g.attributes.position, n = g.attributes.normal, col = new Float32Array(p.count * 3);
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i), y = p.getY(i);
      let f = 0.62 + 0.38 * smooth((y - 0.18) / 0.62);
      for (const ax of [sh.axF, sh.axR]) { const d = Math.hypot(x - ax, y - S.wheelRadius); if (d < sh.R + 0.14) f *= 0.72 + 0.28 * smooth((d - sh.R) / 0.14); }
      if (n.getY(i) < -0.2) f *= 0.65;
      col[i * 3] = col[i * 3 + 1] = col[i * 3 + 2] = f;
    }
    g.setAttribute("color", new THREE.BufferAttribute(col, 3));
    made.paint.material = M.paint.clone(); made.paint.material.vertexColors = true;
  }
  // (body.meshes: the same keys the plain car gave, so whatever measures the car finds its parts)
  api.meshes.paint = made.paint; api.meshes.black = made.gloss; api.meshes.trim = made.satin; api.meshes.chrome = made.chrome;
  api.meshes.rubber = made.rubber; api.meshes.seat = made.seat; api.meshes.interior = made.interior;
  delete api.meshes.crease; delete api.meshes.mirror; delete api.meshes.mirrorArm;
  group.remove(inner.glass);
  group.add(...Object.values(made), glass, cowl, cowlEdge, cowlGap);
  // the shadow a little darker and tighter, where the tyres meet the road
  for (const o of group.children) if (o.name === "car:shadow") o.scale.set(0.97, 0.93, 1);

  // ---- the parts drawn from the driver's seat and the dashcam's place, the small parts far off, the lids' state ------
  const outside = [made.paint, made.gloss, made.satin, made.seam, made.chrome, made.rubber, made.seat, made.interior, made.grille, made.lens, made.redLens, made.bowl, glass].filter(Boolean);
  const small = [made.seam, made.chrome, made.seat, made.interior, made.bowl].filter(Boolean);
  const both = [cowl, cowlEdge, cowlGap];
  let insideNow = false, nearNow = true, lastOpened;
  const plainInside = api.inside, plainDetail = api.detail, plainOpened = api.opened;
  api.opened = (o) => { lastOpened = o; plainOpened(o); };
  api.inside = (on) => {
    plainInside(on);
    insideNow = on;
    for (const m of outside) m.visible = !on && (!small.includes(m) || nearNow);
    for (const m of both) m.visible = true;
    // (the plain car showed the engine bay's and the boot's dark panels on its way out of the cabin, until the lids'
    // state was set again: here it is set again at once)
    plainOpened(lastOpened);
  };
  api.detail = (near) => {
    plainDetail(near);
    nearNow = near;
    if (!insideNow) for (const m of small) m.visible = near;
  };
  api.real = { shape: sh, materials: M };
  api.inside(false);
}
