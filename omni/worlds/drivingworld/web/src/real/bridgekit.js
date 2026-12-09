// C05, the bridges' kit pieces, made here: each a few boxes, cylinders and prisms with its colour and light baked into
// the vertices (kit.js merge, as C04's stop sign), drawn unlit and instanced (layers/bridges.js). The build
// (src/city3d/bridges.py) places them from the published figures and says which piece, its colour, its sizes and
// whether it is stretched between two points (data/bridges.json models); the kit only knows shapes. Every piece has a near and a simpler far version (or none,
// where a piece is too thin to see from far away).
//
// Frames: a placed piece stands at its point, x across the bridge, y up, z along it (its yaw turns z to the bridge's
// heading). A stretched piece runs from z 0 to z 1 (the instance stretches it from one point to the next), its cross
// section in x and y. Sizes are metres.
import * as THREE from "three";
import { merge } from "./kit.js";

const up = new THREE.Vector3(0, 1, 0);

// a box from point a to point b (x, y, z), w wide and d deep across its run
function beam(a, b, w, d) {
  const A = new THREE.Vector3(...a), B = new THREE.Vector3(...b), dir = B.clone().sub(A), len = dir.length();
  const g = new THREE.BoxGeometry(w, d, len).translate(0, 0, len / 2);
  const f = dir.normalize();
  const side = Math.abs(f.dot(up)) > 0.99 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3().crossVectors(up, f).normalize();
  const top = new THREE.Vector3().crossVectors(f, side);
  return g.applyMatrix4(new THREE.Matrix4().makeBasis(side, top, f).setPosition(A));
}

// a box centred at x, z from y0 to y1
const post = (x, z, w, d, y0, y1) => new THREE.BoxGeometry(w, y1 - y0, d).translate(x, (y0 + y1) / 2, z);

// a prism along z (0 to 1) of a cross section [[x, y], ...] (counter-clockwise seen from +z)
function prism(section) {
  const shape = new THREE.Shape(section.map(([x, y]) => new THREE.Vector2(x, y)));
  return new THREE.ExtrudeGeometry(shape, { depth: 1, bevelEnabled: false });
}

const parts = (list, hex) => list.map(geo => ({ geo, hex }));

// ---- the generic pieces ------------------------------------------------------------------------------------------
// a unit block: x and z -0.5 to 0.5, y 0 to 1 (an instance scales it): piers, anchorages, caps, counterweights
function block(p) {
  const g = () => merge(parts([new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0)], p.colour));
  return { near: g(), far: g() };
}

// a unit beam along z 0 to 1, its section 1 by 1 (scaled by the instance): chords, struts, girders' webs
function beamPiece(p) {
  const g = () => merge(parts([new THREE.BoxGeometry(1, 1, 1).translate(0, 0, 0.5)], p.colour));
  return { near: g(), far: g() };
}

// a cable or a rod along z 0 to 1, diameter 1 (scaled): 8 sides near, a 4-sided far version
function cable(p) {
  const g = n => merge(parts([new THREE.CylinderGeometry(0.5, 0.5, 1, n, 1).rotateX(Math.PI / 2).translate(0, 0, 0.5)], p.colour));
  return { near: g(8), far: g(4) };
}

// a vertical rod, y 0 to 1, diameter 1 (scaled): suspenders, piles; no far version (too thin to see)
function rod(p) {
  return { near: merge(parts([new THREE.CylinderGeometry(0.5, 0.5, 1, 5, 1).translate(0, 0.5, 0)], p.colour)), far: null };
}

// one panel of a stiffening truss along z 0 to 1: two side trusses (top and bottom chords, a vertical, one diagonal
// each way: a Warren with verticals) `width` apart and `depth` deep, the top chord at y 0 (the panel hangs from
// its top, where the upper deck runs), and the lateral bracing under the bottom chords. Far: two solid side faces.
function truss(p) {
  const { width: W, depth: D, chord: c = 0.9 } = p;
  const near = [];
  for (const x of [-W / 2, W / 2]) {
    near.push(beam([x, 0, 0], [x, 0, 1], c, c), beam([x, -D, 0], [x, -D, 1], c, c));
    near.push(post(x, 0, c * 0.7, c * 0.7, -D, 0));
    near.push(beam([x, 0, 0], [x, -D, 0.5], c * 0.6, c * 0.6), beam([x, -D, 0.5], [x, 0, 1], c * 0.6, c * 0.6));
  }
  near.push(beam([-W / 2, -D, 0], [W / 2, -D, 1], c * 0.5, c * 0.5), beam([W / 2, -D, 0], [-W / 2, -D, 1], c * 0.5, c * 0.5));
  const far = [];
  for (const x of [-W / 2, W / 2]) far.push(new THREE.BoxGeometry(c * 0.6, D, 1).translate(x, -D / 2, 0.5));
  return { near: merge(parts(near, p.colour)), far: merge(parts(far, p.colour)) };
}

// a box girder along z 0 to 1: a trapezoid `top` wide over `bottom` wide, `depth` deep, its top just under y 0 (the
// deck runs on it), with a parapet each side (none where `parapet` is 0: a girder whose depth an instance scales, as the
// skyway's haunches). Far: the same without parapets.
function girder(p) {
  const { top: T, bottom: B, depth: D, parapet = 1.1 } = p;
  // the box's top 0.15 m under the deck, so the road drawn on it shows
  const body = () => prism([[-T / 2, -0.15], [-B / 2, -D], [B / 2, -D], [T / 2, -0.15]].reverse());
  /** @type {THREE.BufferGeometry[]} */
  const near = [body()];
  if (parapet > 0) for (const x of [-T / 2 + 0.2, T / 2 - 0.2]) near.push(new THREE.BoxGeometry(0.35, parapet, 1).translate(x, parapet / 2, 0.5));
  return { near: merge(parts(near, p.colour)), far: merge(parts([body()], p.colour)) };
}

// ---- the towers --------------------------------------------------------------------------------------------------
// a suspension tower of the 1936 west spans: two steel legs leaning in from `gap_base` apart (centre to centre,
// across the bridge) at the foot to `gap_top` at the top (battered), each tapering from `leg` across by `leg_along`
// at its foot to `leg_top` by `leg_top_along` at the top; struts across at the heights `struts` gives; X-bracing in
// each group of `panel_groups` (heights, an X between each two, a strut at each); the saddles on top (to `height` +
// `saddle`), and the ornament and beacon on the top strut up to `crown`. Its foot at y 0 (the top of its pier).
function suspensionTower(p) {
  const { height: H, gap_base: Gb, gap_top: Gt, leg: L, leg_along: La, leg_top: Lt, leg_top_along: Lta,
    struts = [], panel_groups: groups = [], saddle = 1.8, crown = H + saddle } = p;
  const gx = y => (Gb + (Gt - Gb) * (y / H)) / 2;
  const legs = [], far = [];
  const n = 6;
  for (const s of [-1, 1]) {
    for (let i = 0; i < n; i++) {
      const y0 = (H * i) / n, y1 = (H * (i + 1)) / n, t = (i + 0.5) / n;
      const w = L + (Lt - L) * t, d = La + (Lta - La) * t;
      legs.push(beam([s * gx(y0), y0, 0], [s * gx(y1), y1, 0], w, d));
    }
    far.push(beam([s * gx(0), 0, 0], [s * gx(H), H, 0], (L + Lt) / 2, (La + Lta) / 2));
    const cap = post(s * gx(H), 0, Lt * 1.1, Lta * 1.2, H, H + saddle);
    legs.push(cap);
    far.push(post(s * gx(H), 0, Lt * 1.1, Lta * 1.2, H, H + saddle));
  }
  const brace = [];
  const bw = Math.max(1.2, L * 0.22);
  const strut = y => post(0, 0, 2 * gx(y) - L * 0.5, bw * 1.6, y - bw, y + bw);
  for (const y of struts) { brace.push(strut(y)); far.push(strut(y)); }
  for (const g of groups) {
    for (let i = 0; i + 1 < g.length; i++) {
      const y0 = g[i], y1 = g[i + 1], x0 = gx(y0) - L * 0.4, x1 = gx(y1) - L * 0.4;
      brace.push(beam([-x0, y0, 0], [x1, y1, 0], bw, bw), beam([x0, y0, 0], [-x1, y1, 0], bw, bw));
      brace.push(post(0, 0, 2 * gx(y1) - L * 0.5, bw, y1 - bw / 2, y1 + bw / 2));
    }
  }
  // the ornament: a lantern over the top strut's middle with its beacon mast, up to the published overall height
  if (crown > H + saddle) {
    const top = new THREE.CylinderGeometry(0.5, 2.2, crown - H, 6).translate(0, H + (crown - H) / 2, 0);
    brace.push(top);
    far.push(new THREE.CylinderGeometry(0.5, 2.2, crown - H, 4).translate(0, H + (crown - H) / 2, 0));
  }
  return { near: merge(parts([...legs, ...brace], p.colour)), far: merge(parts(far, p.colour)) };
}

// the 2013 self-anchored suspension span's tower: four legs at the corners of a `across` by `along` rectangle,
// each tapering from `leg` at the foot to `leg_top` at the top, joined across by the shear-link beams at the
// heights `links` gives, the saddle on top. Foot at y 0, top at `height`.
function sasTower(p) {
  const { height: H, across: X, along: Z, leg: L, leg_top: Lt, links = [], saddle = 6 } = p;
  const legs = [];
  const n = 6;
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    for (let i = 0; i < n; i++) {
      const y0 = (H * i) / n, y1 = (H * (i + 1)) / n, t = (i + 0.5) / n, w = L + (Lt - L) * t;
      // the legs lean in a little to the top, as the tower narrows
      const k = 1 - 0.18 * t;
      legs.push(post(sx * X / 2 * k, sz * Z / 2 * k, w, w, y0, y1));
    }
  }
  const link = [];
  for (const y of links) {
    const k = 1 - 0.18 * (y / H);
    for (const sz of [-1, 1]) link.push(post(0, sz * Z / 2 * k, X * k, 1.6, y - 1.2, y + 1.2));
  }
  const top = [post(0, 0, X * 0.82 + Lt, Z * 0.82 + Lt, H, H + saddle)];
  const far = [];
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) far.push(post(sx * X / 2 * 0.91, sz * Z / 2 * 0.91, (L + Lt) / 2, (L + Lt) / 2, 0, H));
  return { near: merge(parts([...legs, ...link, ...top], p.colour)), far: merge(parts([...far, ...top], p.colour)) };
}

// ---- arches --------------------------------------------------------------------------------------------------------
// an arch bridge of `spans` (each [span, rise] in metres, along z, from z 0), `width` wide across, its deck at y
// `deck` over the springings (y 0): open spandrel (ribs with columns up to the deck) or a filled barrel (closed
// spandrel, a small vault such as Alvord Lake's), and a parapet each side. Far: the ribs and the deck.
function arch(p) {
  const { spans, width: W, deck: Dk, rib = 1.4, open = true, ribs = 2, columns = 6, parapet = 1.1 } = p;
  const near = [], far = [];
  let z0 = 0;
  for (const [S, R] of spans) {
    const seg = 16;
    const at = t => [z0 + S * t, R * 4 * t * (1 - t)];
    for (let r = 0; r < ribs; r++) {
      const x = ribs === 1 ? 0 : -W / 2 + rib / 2 + (W - rib) * (r / (ribs - 1));
      const rw = ribs === 1 ? W : rib * 1.4;
      for (let i = 0; i < seg; i++) {
        const [za, ya] = at(i / seg), [zb, yb] = at((i + 1) / seg);
        const piece = beam([x, ya, za], [x, yb, zb], rw, rib);
        near.push(piece);
        far.push(beam([x, ya, za], [x, yb, zb], rw, rib));
      }
      if (open) {
        for (let c = 1; c < columns; c++) {
          const t = c / columns, [z, y] = at(t);
          if (Dk - y > 0.8) near.push(post(x, z, rib, rib, y, Dk - 0.6));
        }
      }
    }
    if (!open) {
      // a filled barrel: the spandrel walls between the arch and the deck, each side
      for (const x of [-W / 2 + 0.3, W / 2 - 0.3]) {
        for (let i = 0; i < seg; i++) {
          const [za, ya] = at(i / seg), [zb] = at((i + 1) / seg);
          near.push(new THREE.BoxGeometry(0.6, Dk - ya, zb - za).translate(x, (Dk + ya) / 2, (za + zb) / 2));
        }
      }
    }
    z0 += S;
  }
  const L = z0;
  // the deck slab just under the road (drawn on it)
  near.push(new THREE.BoxGeometry(W, 0.7, L).translate(0, Dk - 0.5, L / 2));
  far.push(new THREE.BoxGeometry(W, 0.7, L).translate(0, Dk - 0.5, L / 2));
  for (const x of [-W / 2 + 0.2, W / 2 - 0.2]) near.push(new THREE.BoxGeometry(0.3, parapet, L).translate(x, Dk + parapet / 2, L / 2));
  return { near: merge(parts(near, p.colour)), far: merge(parts(far, p.colour)) };
}

// ---- the movable bridges -------------------------------------------------------------------------------------------
// a bascule leaf, shut: its deck truss `length` long along z from the trunnion (z 0) to the tip, `width` across,
// its trusses `depth` deep at the trunnion tapering to `tip` at the tip, the deck on top (y 0); a through truss
// (the leaf's trusses rising `above` over the deck, as the Strauss heel-trunnion leaves of Third and Fourth Streets)
// or a deck truss under the road. Far: its side faces.
function basculeLeaf(p) {
  const { length: Lz, width: W, depth: D, tip = D * 0.45, above = 0, chord = 0.6 } = p;
  const near = [], far = [];
  const panels = Math.max(3, Math.round(Lz / 6));
  for (const x of [-W / 2, W / 2]) {
    const yTop = above > 0 ? z => above * (1 - 0.35 * z / Lz) : () => 0;
    const yBot = z => -(D + (tip - D) * (z / Lz));
    for (let i = 0; i < panels; i++) {
      const za = (Lz * i) / panels, zb = (Lz * (i + 1)) / panels;
      near.push(beam([x, yTop(za), za], [x, yTop(zb), zb], chord, chord), beam([x, yBot(za), za], [x, yBot(zb), zb], chord, chord));
      near.push(post(x, za, chord * 0.7, chord * 0.7, yBot(za), yTop(za)));
      near.push(beam([x, yBot(za), za], [x, yTop(zb), zb], chord * 0.5, chord * 0.5));
    }
    const m = Lz / 2;
    far.push(new THREE.BoxGeometry(chord, yTop(m) - yBot(m), Lz).translate(x, (yTop(m) + yBot(m)) / 2, m));
  }
  // the leaf's floor just under the road (drawn on it), and its railings
  near.push(new THREE.BoxGeometry(W, 0.5, Lz).translate(0, -0.4, Lz / 2));
  far.push(new THREE.BoxGeometry(W, 0.5, Lz).translate(0, -0.4, Lz / 2));
  for (const x of [-W / 2 + 0.2, W / 2 - 0.2]) near.push(new THREE.BoxGeometry(0.25, 1.1, Lz).translate(x, 0.55, Lz / 2));
  return { near: merge(parts(near, p.colour)), far: merge(parts(far, p.colour)) };
}

export const BRIDGE_KIT = {
  block, beam: beamPiece, cable, rod, truss, girder,
  suspension_tower: suspensionTower, sas_tower: sasTower, arch, bascule_leaf: basculeLeaf,
};

