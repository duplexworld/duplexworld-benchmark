//the trees upgrade (?upgrade=trees): San Francisco's street trees drawn as the city's
// own inventory has them, and the trees and street furniture that stood on the drawn roadway put back on the pavement.
//
// Why the trees stood in the road: DataSF's tree points and OpenStreetMap's furniture are surveyed on the real
// pavement, but the 3D city's road is our estimate (no kerb lines in the open data): a band of lanes x 3.2 m plus a
// parking lane each side, laid symmetrically about DataSF's centre line. Where that band is wider than the real road,
// or the centre line is not its middle, the band covers the real kerb. scripts/build_street_trees.py reads the road
// outlines the tiles draw and writes, for each tree and piece of furniture on them, the nearest place off the roadway
// (a tree 0.8 m behind the kerb), or none (no pavement left between the road and a building, or more than 4.5 m away):
// models/trees/street_trees.json. The road, the lanes and every task's own things are left as they are.
//
// The trees: each tree's crown kind from its species (London plane, ficus, Brisbane box and the other evergreens,
// ginkgo, the small flowering pears and plums, the Canary Island date palms, a stump), its height and crown from its
// trunk diameter (DBH; 8 in when the inventory has none, a tree about 6 to 9 m tall), a trunk with its limbs, a crown
// of lumps with gaps the sky shows through, its colours and the late sun baked in like the rest of the city (drawn
// unlit, instanced, two levels of detail), and a flush dark tree well along the kerb in place of the brown slab.
// Each kind is our own procedural model, made here.
import * as THREE from "three";
import { url } from "../data.js";
import { seeded } from "../seeded.js";

export const NONE = -1, ROUND = 0, PLANE = 1, FICUS = 2, BOX = 3, GINKGO = 4, SMALL = 5, PALM = 6, STUMP = 7;
export const ARCH_NAMES = { [ROUND]: "round", [PLANE]: "plane", [FICUS]: "ficus", [BOX]: "box", [GINKGO]: "ginkgo",
  [SMALL]: "small", [PALM]: "palm", [STUMP]: "stump" };
export const VARIANTS = 3;   // models of each kind, so a row of the same species is not one tree repeated
export const NEAR_M = 150;   // past this a tree is drawn with its far model
export const PIT_REACH = 180;
const REF_H = 10;            // every model is made 10 m tall and scaled to its tree

// a kind's size from the trunk's diameter: height 2 m plus a share of the kind's street height that grows with the
// trunk (a young tree of 3 in about 4 to 5 m), the crown's width a share of its height
const SIZE = {
  [ROUND]: { hmax: 11, k: 10, ratio: 0.65 }, [PLANE]: { hmax: 17, k: 12, ratio: 0.62 },
  [FICUS]: { hmax: 11, k: 12, ratio: 0.8 }, [BOX]: { hmax: 13, k: 11, ratio: 0.5 },
  [GINKGO]: { hmax: 13, k: 10, ratio: 0.38 }, [SMALL]: { hmax: 8, k: 8, ratio: 0.72 },
  [PALM]: { hmax: 14, k: 30, ratio: 0.75 }, [STUMP]: { hmax: 0.5, k: 1, ratio: 1 },
};
const DEFAULT_DBH = 8;

/** @returns {{ h: number, d: number }} the tree's height and crown width in metres */
export function treeSize(arch, dbh, jitter = 1) {
  const s = SIZE[arch] ?? SIZE[ROUND];
  const t = dbh > 0 ? dbh : DEFAULT_DBH;
  let h = arch === PALM ? Math.min(14, Math.max(5, 3 + t * 0.3)) : arch === STUMP ? 0.5 : 2 + (s.hmax - 2) * (1 - Math.exp(-t / s.k));
  h *= jitter;
  const d = Math.min(13, Math.max(1.8, h * s.ratio));
  return { h, d };
}

// ---- the street_trees.json file (scripts/build_street_trees.py) ----------------------------------------------------
const key = (x, z) => `${(+x).toFixed(2)},${(+z).toFixed(2)}`;

/** @returns {Promise<null | { tree: Map<string, number[]>, furniture: Map<string, Map<string, any[]>>, summary: any,
 *   lookup: (kind: string, x: number, z: number) => any[] | undefined }>} */
export async function loadStreetTrees() {
  try {
    const r = await fetch(url("models/trees/street_trees.json"));
    if (!r.ok) throw new Error(`${r.status}`);
    const doc = await r.json();
    const tree = new Map(doc.tree.map(t => [key(t[0], t[1]), t]));
    const furniture = new Map(Object.entries(doc.furniture || {}).map(([k, list]) => [k, new Map(list.map(f => [key(f[0], f[1]), f]))]));
    return { tree, furniture, summary: doc.summary, lookup: (kind, x, z) => kind === "tree" ? tree.get(key(x, z)) : furniture.get(kind)?.get(key(x, z)) };
  } catch (e) {
    console.warn(`street trees: models/trees/street_trees.json not loaded (${e}); trees drawn where the map has them`);
    return null;
  }
}

// ---- the models -----------------------------------------------------------------------------------------------------
const SUN = new THREE.Vector3(-0.66 * 0.85, 0.55, 0.32 * 0.85).normalize(); // the city's late-afternoon sun (src/city3d/block.py)
const lin = hex => new THREE.Color(hex);

class Builder {
  constructor() { this.pos = []; this.col = []; this.tint = []; }
  // a geometry's faces with a colour per vertex from fn(p, n) (p the vertex, n its face's normal)
  add(geo, colour, tint) {
    const g = geo.index ? geo.toNonIndexed() : geo;
    const P = g.getAttribute("position");
    const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3(), n = new THREE.Vector3();
    for (let i = 0; i < P.count; i += 3) {
      a.fromBufferAttribute(P, i); b.fromBufferAttribute(P, i + 1); c.fromBufferAttribute(P, i + 2);
      n.subVectors(c, b).cross(new THREE.Vector3().subVectors(a, b)).normalize();
      for (const p of [a, b, c]) {
        const col = colour(p, n);
        this.pos.push(p.x, p.y, p.z);
        this.col.push(col.r, col.g, col.b);
        this.tint.push(tint);
      }
    }
    if (g !== geo) g.dispose();
    geo.dispose();
  }
  geometry() {
    const out = new THREE.BufferGeometry();
    out.setAttribute("position", new THREE.Float32BufferAttribute(this.pos, 3));
    out.setAttribute("color", new THREE.Float32BufferAttribute(this.col, 3));
    out.setAttribute("aTint", new THREE.Float32BufferAttribute(this.tint, 1));
    return out;
  }
}

// a smooth hash of a point (so the lumps' shared corners move together and the crown stays closed)
function hash3(x, y, z) {
  const s = Math.sin(x * 12.9898 + y * 78.233 + z * 37.719) * 43758.5453;
  return s - Math.floor(s);
}
const lit = (n, sky = 0.16) => 0.62 + 0.36 * Math.max(0, n.dot(SUN)) + sky * n.y;

// the kinds' colours (sRGB): the leaves light, mid and dark, and a second hue a few lumps take; the bark
const LOOK = {
  [ROUND]: { leaf: [0x6f8f49, 0x56763a, 0x3f5a2c], alt: 0x7d8c45, altShare: 0.15, bark: [0x5d5045, 0x4a4038] },
  // a London plane in November: olive leaves going yellow-brown, the bark's grey, cream and olive patches
  [PLANE]: { leaf: [0x8a9550, 0x6c7d3e, 0x4f5e2f], alt: 0xa58f48, altShare: 0.3, bark: [0x9c9a85, 0x777660, 0xb9b39a] },
  [FICUS]: { leaf: [0x4f7a3c, 0x3b6230, 0x2a4824], alt: 0x5c8040, altShare: 0.12, bark: [0x8d8b84, 0x77756f] },
  [BOX]: { leaf: [0x5a7843, 0x435f34, 0x2f4527], alt: 0x6b7f45, altShare: 0.15, bark: [0x6e5546, 0x5a463b] },
  // a ginkgo in mid November: its fans turning butter yellow
  [GINKGO]: { leaf: [0xc4b552, 0xa49a42, 0x7a7a36], alt: 0x8f9a45, altShare: 0.35, bark: [0x6a5f55, 0x574e46] },
  // the flowering pears and plums: their autumn reds among the green
  [SMALL]: { leaf: [0x8a6a3e, 0x6e5434, 0x4e3c28], alt: 0x5f7a3c, altShare: 0.45, bark: [0x544841, 0x463c36] },
  [PALM]: { leaf: [0x6f8a45, 0x55703a, 0x3d5530], alt: 0x8a8a4a, altShare: 0.2, bark: [0x8c7c64, 0x6f624f] },
  [STUMP]: { leaf: [0x6f8f49, 0x56763a, 0x3f5a2c], alt: 0x7d8c45, altShare: 0, bark: [0x6e5a48, 0x5a4a3c] },
};

// each kind's shape at 10 m: the clear trunk, the crown's middle, its half width and half height, how many lumps and
// how big, how full (1 a closed clipped crown, less a looser one with gaps)
const SHAPE = {
  [ROUND]: { clear: 2.6, cy: 6.5, rx: 3.25, ry: 3.3, lumps: 9, lr: [1.35, 1.9], full: 0.8, trunk: 0.17, limbs: 4 },
  [PLANE]: { clear: 3.3, cy: 6.8, rx: 3.1, ry: 3.1, lumps: 11, lr: [1.1, 1.7], full: 0.62, trunk: 0.19, limbs: 5 },
  [FICUS]: { clear: 2.4, cy: 6.2, rx: 4.0, ry: 2.9, lumps: 12, lr: [1.5, 2.1], full: 0.95, trunk: 0.2, limbs: 4 },
  [BOX]: { clear: 2.8, cy: 6.6, rx: 2.5, ry: 3.4, lumps: 10, lr: [1.1, 1.55], full: 0.85, trunk: 0.16, limbs: 3 },
  [GINKGO]: { clear: 2.4, cy: 6.3, rx: 1.9, ry: 3.6, lumps: 9, lr: [0.8, 1.25], full: 0.6, trunk: 0.15, limbs: 4, cone: true },
  [SMALL]: { clear: 1.9, cy: 6.2, rx: 3.6, ry: 3.6, lumps: 9, lr: [1.4, 2.0], full: 0.75, trunk: 0.18, limbs: 4 },
};

function shade(look, rnd) {
  const L = look.leaf.map(lin), alt = lin(look.alt);
  return (lump, cy, ry) => {
    const useAlt = rnd() < look.altShare;
    const tone = 0.9 + rnd() * 0.2;
    const nr = new THREE.Vector3(), c = new THREE.Vector3(lump.x, lump.y, lump.z);
    return (p, n) => {
      // lit by the lump's own roundness (soft, not faceted) with a little of each face's own tilt (the leaves'
      // clusters); up the crown lighter, underneath darker; the sun's side brighter; a speckle for the leaves
      nr.subVectors(p, c).normalize().multiplyScalar(0.75).addScaledVector(n, 0.25).normalize();
      const up = THREE.MathUtils.clamp((p.y - (cy - ry)) / (2 * ry), 0, 1);
      const base = up > 0.55 ? L[0].clone().lerp(L[1], (1 - up) * 1.2) : L[1].clone().lerp(L[2], (0.55 - up) * 1.4);
      if (useAlt) base.lerp(alt, 0.6);
      const speck = 0.8 + 0.4 * hash3(p.x * 4.3, p.y * 4.3, p.z * 4.3);
      const f = lit(nr, 0.2) * tone * speck * (nr.y < -0.35 ? 0.7 : 1);
      return base.multiplyScalar(f);
    };
  };
}

function barkColour(look, mottled) {
  const B = look.bark.map(lin);
  return (p, n) => {
    const h = hash3(Math.floor(p.x * 6), Math.floor(p.y * 2.2), Math.floor(p.z * 6));
    const c = mottled && B[2] ? (h < 0.4 ? B[0] : h < 0.75 ? B[1] : B[2]).clone() : B[0].clone().lerp(B[1], h);
    return c.multiplyScalar(lit(n, 0.05));
  };
}

// a lump of leaves: an icosahedron, its corners pushed in and out by a hash of where they are
function lump(r, detail, x, y, z, rough) {
  const g = new THREE.IcosahedronGeometry(r, detail);
  const P = g.getAttribute("position"), v = new THREE.Vector3();
  for (let i = 0; i < P.count; i++) {
    v.fromBufferAttribute(P, i);
    const k = 1 + rough * (hash3(v.x * 1.7 + x, v.y * 1.7 + y, v.z * 1.7 + z) - 0.5) * 2;
    v.multiplyScalar(k);
    v.y *= 0.82; // leaves hang in layers: a little flatter than round
    P.setXYZ(i, v.x + x, v.y + y, v.z + z);
  }
  return g;
}

// a limb from a to b: a tapering 5-sided tube
function limb(a, b, r0, r1, sides = 5) {
  const d = new THREE.Vector3().subVectors(b, a), L = d.length();
  const g = new THREE.CylinderGeometry(r1, r0, L, sides, 1, true);
  g.translate(0, L / 2, 0);
  g.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.normalize()));
  g.translate(a.x, a.y, a.z);
  return g;
}

function broadleaf(arch, variant, far) {
  const S = SHAPE[arch], look = LOOK[arch];
  const rnd = seeded(9100 + arch * 31 + variant * 7 + (far ? 3 : 0));
  const b = new Builder();
  const bark = barkColour(look, arch === PLANE);
  const top = S.clear + 0.35 * (S.cy - S.clear);
  // the trunk, leaning a little, to where the limbs part
  const lean = new THREE.Vector3((rnd() - 0.5) * 0.25, 0, (rnd() - 0.5) * 0.25);
  const crown = new THREE.Vector3(lean.x, top, lean.z);
  b.add(limb(new THREE.Vector3(0, -0.2, 0), crown, S.trunk * 1.15, S.trunk * 0.8, far ? 5 : 7), bark, 0);
  // the lumps on the crown's shell (a cone's for the ginkgo), the larger inside it so it reads as one crown
  const lumps = [];
  const n = far ? Math.max(3, Math.round(S.lumps / 3)) : S.lumps;
  for (let i = 0; i < n; i++) {
    const t = (i + 0.5) / n;
    const y = S.cone ? S.cy - S.ry * 0.85 + t * S.ry * 1.75 : S.cy + S.ry * (rnd() * 1.3 - 0.6);
    const along = S.cone ? 1 - (y - (S.cy - S.ry)) / (2 * S.ry) : Math.sqrt(Math.max(0, 1 - ((y - S.cy) / S.ry) ** 2));
    const ang = i * 2.39996 + rnd() * 0.6;
    const rr = S.rx * along * (S.full > 0.9 ? 0.55 + 0.25 * rnd() : 0.45 + 0.4 * rnd());
    const r = (S.lr[0] + (S.lr[1] - S.lr[0]) * rnd()) * (far ? 1.45 : 1) * (S.cone ? 0.6 + 0.6 * along : 1);
    lumps.push({ x: lean.x + Math.cos(ang) * rr, y, z: lean.z + Math.sin(ang) * rr, r });
  }
  // a core lump that closes the middle of a full crown
  if (S.full > 0.7 || far) lumps.push({ x: lean.x, y: S.cy, z: lean.z, r: Math.min(S.rx, S.ry) * (far ? 0.85 : 0.7) });
  // the limbs: from the trunk's top up and out to the lowest lumps
  if (!far) {
    const low = [...lumps].sort((p, q) => p.y - q.y).slice(0, S.limbs);
    for (const l of low) {
      const to = new THREE.Vector3(l.x * 0.8, Math.max(top + 0.6, l.y - l.r * 0.3), l.z * 0.8);
      b.add(limb(crown, to, S.trunk * 0.62, S.trunk * 0.28, 5), bark, 0);
    }
  }
  const tone = shade(look, rnd);
  for (const l of lumps) b.add(lump(l.r, far ? 0 : 1, l.x, l.y, l.z, 0.22), tone(l, S.cy, S.ry), 1);
  // the leaves' small clumps on the lumps' outsides, so the crown's edge is ragged against the sky, not smooth
  if (!far) {
    const outer = lumps.filter(l => l.r < Math.min(S.rx, S.ry) * 0.6);
    for (let i = 0; i < S.lumps * 3; i++) {
      const l = outer[Math.floor(rnd() * outer.length)];
      const a = rnd() * Math.PI * 2, y = rnd() * 1.5 - 0.5;
      const dir = new THREE.Vector3(Math.cos(a) * Math.sqrt(1 - Math.min(1, y * y)), y, Math.sin(a) * Math.sqrt(1 - Math.min(1, y * y))).normalize();
      const r = (0.32 + 0.3 * rnd()) * (S.cone ? 0.8 : 1);
      const at = new THREE.Vector3(l.x, l.y, l.z).addScaledVector(dir, l.r * 0.92);
      b.add(lump(r, 0, at.x, at.y, at.z, 0.3), tone({ x: l.x, y: l.y, z: l.z, r: l.r }, S.cy, S.ry), 1);
    }
  }
  return b.geometry();
}

// a Canary Island date palm (The Embarcadero's): a thick straight trunk with its knob of old leaf bases, a round
// head of long arching fronds
function palm(variant, far) {
  const look = LOOK[PALM], rnd = seeded(9500 + variant * 13 + (far ? 1 : 0));
  const b = new Builder();
  const bark = barkColour(look, false);
  const H = 8.2;
  b.add(limb(new THREE.Vector3(0, -0.2, 0), new THREE.Vector3(0, H, 0), 0.42, 0.38, far ? 6 : 9), bark, 0);
  if (!far) b.add(lump(0.75, 0, 0, H + 0.35, 0, 0.15), (p, n) => lin(0x7d6a4e).multiplyScalar(lit(n)), 0);
  const L = look.leaf.map(lin);
  const fronds = far ? 10 : 26;
  for (let i = 0; i < fronds; i++) {
    const az = i * 2.39996 + rnd() * 0.3, up = 0.15 + rnd() * 0.75; // how high it starts out
    const len = 3.6 + rnd() * 1.0, w = 0.55;
    const dir = new THREE.Vector3(Math.cos(az), 0, Math.sin(az)), side = new THREE.Vector3(-dir.z, 0, dir.x);
    const seg = far ? 2 : 4;
    let p0 = new THREE.Vector3(0, H + 0.5, 0);
    for (let s = 0; s < seg; s++) {
      const t1 = (s + 1) / seg;
      const p1 = new THREE.Vector3().copy(dir).multiplyScalar(len * t1).add(new THREE.Vector3(0, H + 0.5 + len * (up * t1 - 0.75 * t1 * t1), 0));
      const w0 = w * Math.sin(Math.PI * (0.15 + 0.85 * s / seg)), w1 = w * Math.sin(Math.PI * (0.15 + 0.85 * t1)) * (s === seg - 1 ? 0.3 : 1);
      // a frond's blade, folded in a shallow V along its rib, both faces
      const q = [p0.clone().addScaledVector(side, -w0), p0.clone(), p0.clone().addScaledVector(side, w0),
        p1.clone().addScaledVector(side, -w1), p1.clone(), p1.clone().addScaledVector(side, w1)];
      q[0].y -= 0.12; q[2].y -= 0.12; q[3].y -= 0.1; q[5].y -= 0.1;
      const g = new THREE.BufferGeometry().setFromPoints([q[0], q[3], q[1], q[1], q[3], q[4], q[1], q[4], q[2], q[2], q[4], q[5],
        q[0], q[1], q[3], q[1], q[4], q[3], q[1], q[2], q[4], q[2], q[5], q[4]]);
      const tone = 0.85 + 0.3 * rnd();
      b.add(g, (p, n) => L[s < 1 ? 1 : 0].clone().lerp(L[2], 0.25 * rnd()).multiplyScalar(lit(n) * tone * (n.y < 0 ? 0.75 : 1)), 1);
      p0 = p1;
    }
  }
  return b.geometry();
}

function stump() {
  const b = new Builder();
  b.add(limb(new THREE.Vector3(0, -0.1, 0), new THREE.Vector3(0, 0.45, 0), 0.32, 0.28, 8), barkColour(LOOK[STUMP], false), 0);
  b.add(new THREE.CircleGeometry(0.28, 8).rotateX(-Math.PI / 2).translate(0, 0.45, 0), (p, n) => lin(0xb59a74), 0);
  return b.geometry();
}

// a tree well flush with the pavement: a cast iron grate in a thin steel frame, along the kerb (x)
function pit() {
  const b = new Builder();
  const frame = lin(0x5b5853), grate = lin(0x34312e), slot = lin(0x1f1d1b);
  b.add(new THREE.BoxGeometry(1.25, 0.08, 1.25).translate(0, 0.0, 0), (p, n) => frame.clone().multiplyScalar(n.y > 0.5 ? 1 : 0.7), 0);
  b.add(new THREE.PlaneGeometry(1.13, 1.13).rotateX(-Math.PI / 2).translate(0, 0.045, 0), () => grate.clone(), 0);
  for (let i = 0; i < 7; i++) {
    const z = -0.45 + i * 0.15;
    b.add(new THREE.PlaneGeometry(0.95, 0.05).rotateX(-Math.PI / 2).translate(0, 0.05, z), () => slot.clone(), 0);
  }
  b.add(new THREE.CircleGeometry(0.3, 10).rotateX(-Math.PI / 2).translate(0, 0.052, 0), () => lin(0x3a2f26), 0);
  return b.geometry();
}

/** every model the trees draw: name -> geometry ("trees:<kind>:<variant>:near|far", "trees:pit") */
export function treeModels() {
  const out = new Map();
  for (const arch of [ROUND, PLANE, FICUS, BOX, GINKGO, SMALL, PALM]) {
    for (let v = 0; v < VARIANTS; v++) {
      out.set(`trees:${arch}:${v}:near`, arch === PALM ? palm(v, false) : broadleaf(arch, v, false));
      out.set(`trees:${arch}:${v}:far`, arch === PALM ? palm(v, true) : broadleaf(arch, v, true));
    }
  }
  out.set(`trees:${STUMP}:0:near`, stump());
  out.set("trees:pit", pit());
  return out;
}

/**
 * The pieces one tree draws: its model near and far (each drawn on its side of NEAR_M) and its well.
 * @param {{x:number,y:number,z:number}} at  where it stands (already moved off the roadway)
 * @param {number[] | undefined} info  its row of street_trees.json ([x, z, dx, dz, kind, dbh, yaw, wall]), or none
 * @param {() => number} rnd
 * @returns {any[]}
 */
export function treePieces(at, info, rnd) {
  const arch = info ? info[4] : ROUND;
  if (arch === NONE) return [];
  const variant = Math.floor(rnd() * VARIANTS) % VARIANTS;
  const size = treeSize(arch, info ? info[5] : 0, 0.92 + rnd() * 0.16);
  const h = size.h;
  // a crown kept clear of the nearest wall, as the city prunes the trees by the buildings (a narrower crown, its
  // height kept)
  const wall = info?.[7] ?? 20;
  const d = Math.max(Math.min(1.8, size.d), Math.min(size.d, 2 * (wall + 0.25)));
  const ratio = (SIZE[arch] ?? SIZE[ROUND]).ratio;
  const sy = arch === STUMP ? 1 : h / REF_H;
  const sxz = arch === STUMP ? 1 : d / (ratio * REF_H);
  const tint = new THREE.Color().setRGB(0.92 + rnd() * 0.16, 0.92 + rnd() * 0.16, 0.92 + rnd() * 0.12).getHex();
  const yaw = info?.[6] ?? 0;
  const base = { x: at.x, y: at.y, z: at.z, tint, scale: [sxz, sy, sxz], yaw: 0 };
  if (arch === STUMP) return [{ ...base, name: `trees:${STUMP}:0:near` }, { ...base, name: "trees:pit", scale: null, yaw, reach: PIT_REACH, tint: 0xffffff }];
  return [
    { ...base, name: `trees:${arch}:${variant}:near`, band: "near" },
    { ...base, name: `trees:${arch}:${variant}:far`, band: "far" },
    { ...base, name: "trees:pit", scale: null, yaw, reach: PIT_REACH, tint: 0xffffff },
  ];
}
