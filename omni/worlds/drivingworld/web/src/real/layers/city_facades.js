// Copied from NYC World, commit 661352a, web/src/real/facade.js (its window shader, facadeColour, and its
// four-numbers-a-vertex layout); changed: the numbers are worked out here on the page the first time a tile is drawn
// (NYC World writes them in its Python build), the facade type is read from each building's colour (which the build
// chose by the Assessor's year built and use), glass reflects a painted sky, and shopfronts, awnings, sign bands,
// cornices, parapets and blank party walls were added.
//
//new (the look upgrade ?upgrade=city): San Francisco's buildings with real faces. Without the
// switch the buildings layer is the plain detail layer (detail.js) and nothing here runs, so every drive and replay
// draws what it drew before.
//
// How (a shader, no new geometry): each building wall keeps its triangles; each vertex gets four numbers (aFacade:
// u the window columns along the wall, a whole number of them from corner to corner, OSM2World's idea via NYC World;
// v metres above the building's ground; the wall's top above that ground; a code packing the facade type, the
// shopfront and cornice flags and the storey height) and four more (aLook: the light baked into the wall, a seed for
// the building's own choices, the top of a neighbour standing against the wall (a party wall, drawn blank up to
// there), the wall's facing). The fragment shader draws windows, frames, sills, shopfronts and cornices in metres from
// them, each repeating box averaged over the pixel it falls in (so a far facade shows its average, never flicker), and
// glass reflects a painted sky and street more at a glancing angle (after Schlick's Fresnel approximation).
// A tile's walls are worked out the first time the tile is drawn (in the car's views only within 800 m): about 10 ms
// a dense downtown tile, about 0.2 s more for a drive's look_shots pass (6.4 s before, 6.6 s after).
//
// Which facade (from the map data): the build coloured each footprint by the Assessor's use and an era shift by year
// built (src/californiaworld/colour.py); that colour is read back here (the wall's top colour over its sun light,
// matched to the palette), so each building's use and era choose its face:
//offices from 1980, and tall offices from 1946: glass curtain walls (a fine mullion grid, spandrels, the sky in it)
//offices and flats 1946 to 1979: ribbon windows (bands of glass and spandrel)
//anything before 1946 (the post-1906 rebuild), hotels, government: masonry with punched windows, a cornice
//houses and small flats: punched windows, painted frames, a cornice
//retail, mixed use, hotels and offices on the ground: a shopfront (glass, a bulkhead, doors, an awning or a sign band)
// with each building's own seed picking its window size, brick or stone or stucco, awning colour and the like, so a
// replay is identical (no randomness, only fixed rules and positions).
import * as THREE from "three";
import { sectionMesh, flatMaterial, cullByDistance, heightfield } from "../data.js";

// ---- the layout of the code a wall's vertices carry (NYC World's LAYOUT, src/city3d/facades.py) -----------------------
export const TYPES = { none: 0, curtain: 1, ribbon: 2, punched: 3, panel: 4, blank: 5 };
const SHOP = 8, CORNICE = 16, STOREY = 32, STOREY_PER_M = 10;
const BAY = { curtain: 1.5, ribbon: 1.6, punched: 2.9, panel: 3.2, blank: 4.0 }; // metres a window column
const SHOP_FLOOR = 4.6; // a shopfront's ground floor, metres

// ---- the build's palette (src/californiaworld/colour.py), read back to a use and an era ------------------------------
const USE = {
  house: "#d9c7a7", flats: "#d4bc98", retail: "#cdb79a", office: "#a9b2bb", hotel: "#c8ad8c", misc: "#c2b8aa",
  mixed: "#c9b9a3", industrial: "#b39a86", government: "#d3d0c4",
  church: "#d8d2c2", school: "#cfc3ad", parking: "#a7a7a2", roof: "#b5b5ad", default: "#c9c3b8",
};
const ERAS = [[-0.08, 0], [-0.03, 1], [0.04, 2], [0.08, 3], [0, -1]]; // shift, era (0 before 1920, 1 to 1945, 2 to 1979, 3 since, -1 unknown)
const PALETTE = [];
for (const [use, hex] of Object.entries(USE)) {
  const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  for (const [k, era] of ERAS) {
    const s = c.map(v => k >= 0 ? Math.round(v + (255 - v) * k) : Math.round(v * (1 + k)));
    PALETTE.push({ use, era, s });
  }
}
const toSrgb = c => (c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055);
const toLin = c => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
function readPalette(srgb255) {
  let best = null, bd = 1e9;
  for (const p of PALETTE) {
    const d = Math.max(Math.abs(p.s[0] - srgb255[0]), Math.abs(p.s[1] - srgb255[1]), Math.abs(p.s[2] - srgb255[2]));
    if (d < bd) { bd = d; best = p; }
  }
  return bd <= 4 ? best : null;
}
const SUN = (() => { const l = Math.hypot(-0.66, 0.32); return [-0.66 / l, 0.32 / l]; })(); // src/city3d/block.py SUN

// a deterministic 0..1 from a seed and a salt
function rnd(seed, salt) {
  let x = (Math.imul(seed | 0, 0x9e3779b1) ^ Math.imul(salt + 1, 0x85ebca6b)) >>> 0;
  x ^= x << 13; x >>>= 0; x ^= x >> 17; x ^= x << 5; x >>>= 0;
  return x / 4294967296;
}

// a building's (one prism's) facade from its use, era, height and seed
export function chooseFacade(use, era, h, seed) {
  const r = rnd(seed, 1), r2 = rnd(seed, 2);
  let kind = "punched", storey = 3.7, shop = false, cornice = false, material = "palette";
  const old = era === 0 || era === 1;
  if (use === "office") {
    if (era === 3) kind = h >= 25 || r < 0.6 ? "curtain" : "ribbon";
    else if (era === 2) kind = h >= 60 ? "curtain" : "ribbon";
    else if (old) { kind = "punched"; cornice = true; }
    else kind = h >= 45 ? "curtain" : "ribbon";
    storey = kind === "punched" ? 3.9 : 3.8;
    shop = true;
  } else if (use === "hotel" || use === "government") {
    kind = era === 2 ? "ribbon" : "punched"; cornice = era !== 2 && era !== 3; storey = 3.6; shop = use === "hotel";
  } else if (use === "flats") {
    if (old) { kind = "punched"; cornice = true; storey = 3.4; shop = h >= 12 && r < 0.55; }
    else if (era === 2) { kind = r < 0.4 ? "ribbon" : "punched"; storey = 3.1; shop = r2 < 0.3; }
    else { kind = h >= 60 && r < 0.6 ? "curtain" : "punched"; storey = 3.2; shop = r2 < 0.45; }
  } else if (use === "house") {
    kind = "punched"; cornice = old || r < 0.3; storey = 3.3;
  } else if (use === "retail" || use === "mixed" || use === "misc") {
    shop = true;
    if (old) { kind = "punched"; cornice = true; storey = 3.8; }
    else if (era === 2) { kind = r < 0.5 ? "ribbon" : "panel"; storey = 3.7; }
    else kind = h >= 40 ? (r < 0.5 ? "curtain" : "punched") : (r < 0.35 ? "panel" : "punched");
  } else if (use === "industrial") { kind = "panel"; storey = 4.2; shop = r < 0.3; }
  else if (use === "parking") { kind = "ribbon"; storey = 3.0; }
  else if (use === "school") { kind = "ribbon"; storey = 3.8; }
  else if (use === "church") { kind = "blank"; cornice = true; }
  else { // unknown use (OSM's own colour, or the default)
    kind = h >= 60 ? "curtain" : "punched"; cornice = kind === "punched" && r < 0.5; storey = 3.6; shop = r2 < 0.5;
  }
  if (h >= 110 && !old) kind = "curtain";
  if (h < 5.5) { shop = shop && h >= 3.5; cornice = false; }
  // the wall's own material for masonry and plain walls: brick, cream terra cotta or stone, white stucco, concrete
  if (kind === "punched" || kind === "blank") {
    const m = rnd(seed, 3);
    if (old) material = m < 0.24 ? "brick" : m < 0.5 ? "cream" : m < 0.6 ? "white" : "palette";
    else if (use === "house" || use === "flats") material = m < 0.35 ? "white" : m < 0.5 ? "pastel" : "palette";
    else material = m < 0.4 ? "concrete" : "palette";
  } else if (kind === "panel" || kind === "ribbon") {
    material = rnd(seed, 3) < 0.5 ? "concrete" : "palette";
  }
  return { kind, storey, shop, cornice, material };
}

const MATERIAL = { // sRGB 0..1 base colours a wall can take instead of its palette colour
  brick: [[0.55, 0.32, 0.25], [0.6, 0.38, 0.29], [0.48, 0.3, 0.25]],
  cream: [[0.86, 0.8, 0.68], [0.82, 0.76, 0.64], [0.9, 0.85, 0.74]],
  white: [[0.9, 0.89, 0.86], [0.86, 0.86, 0.83]],
  pastel: [[0.84, 0.86, 0.8], [0.88, 0.82, 0.74], [0.8, 0.84, 0.86], [0.9, 0.84, 0.8]],
  concrete: [[0.76, 0.75, 0.72], [0.7, 0.7, 0.68], [0.8, 0.79, 0.75]],
};

// ---- a tile's building walls with their facade numbers -------------------------------------------------------------
/**
 * The buildings section's geometry with aFacade and aLook per vertex (walls that share a vertex with another wall get
 * their own copy of it). Returns the new geometry and counts.
 * @param {THREE.BufferGeometry} geo  @param {any} tile
 */
export function dressBuildings(geo, tile) {
  const P = /** @type {Float32Array} */ (geo.getAttribute("position").array);
  const C = /** @type {Uint8Array} */ (geo.getAttribute("color").array);
  const I = geo.index.array;
  const [ox, oz] = tile.header.origin;
  const hf = heightfield(tile);
  const nt = I.length / 3, nv = P.length / 3;
  // pass 1: the walls, grouped into prisms by their top and bottom (each prism of a building is one such pair); a
  //wall's two triangles start at the same corner (block.py walls: A0 B0 B1 and A0 B1 A1), which names the wall
  const triSeg = new Int32Array(nt).fill(-1), segOfV0 = new Int32Array(nv).fill(-1);
  const prisms = [], prismOf = new Map(), segs = [];
  for (let t = 0; t < nt; t++) {
    const a = I[3 * t], b = I[3 * t + 1], c = I[3 * t + 2];
    const ax = P[3 * a], ay = P[3 * a + 1], az = P[3 * a + 2];
    const bx = P[3 * b], by = P[3 * b + 1], bz = P[3 * b + 2];
    const cx = P[3 * c], cy = P[3 * c + 1], cz = P[3 * c + 2];
    const ux = bx - ax, uy = by - ay, uz = bz - az, vx = cx - ax, vy = cy - ay, vz = cz - az;
    const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
    const nl = Math.sqrt(nx * nx + ny * ny + nz * nz);
    if (nl < 1e-9 || Math.abs(ny) > 0.1 * nl) continue; // a roof, a floor or a sliver
    const dx = bx - ax, dz = bz - az, ln = Math.sqrt(dx * dx + dz * dz);
    if (ln < 0.05) continue;
    let si = segOfV0[a];
    if (si >= 0 && Math.abs(segs[si].dx * dz - segs[si].dz * dx) > 1e-3 * ln * segs[si].ln) si = -1; // (not the same wall)
    if (si < 0) {
      const top = Math.max(ay, by, cy), bot = Math.min(ay, by, cy);
      const pk = Math.round(top * 20) * 1e7 + Math.round(bot * 20);
      let pi = prismOf.get(pk);
      if (pi === undefined) {
        pi = prisms.length; prismOf.set(pk, pi);
        prisms.push({ top, bot, sx: 0, sz: 0, n: 0, len: 0, votes: new Map() });
      }
      const p = prisms[pi];
      p.sx += ax + bx; p.sz += az + bz; p.n += 2; p.len += ln;
      //the wall's own colour: its top vertex's colour over the sun's light on it (block.py walls, high = 1)
      const topV = ay >= by && ay >= cy ? a : by >= cy ? b : c;
      const enx = -dz / ln, enz = dx / ln;
      const f = 0.62 + 0.38 * (0.5 + 0.5 * (enx * SUN[0] + enz * SUN[1]));
      const r = Math.round(Math.min(1, toSrgb(C[4 * topV] / 255) / f) * 255);
      const g = Math.round(Math.min(1, toSrgb(C[4 * topV + 1] / 255) / f) * 255);
      const bl = Math.round(Math.min(1, toSrgb(C[4 * topV + 2] / 255) / f) * 255);
      const key = (r << 16) | (g << 8) | bl;
      p.votes.set(key, (p.votes.get(key) || 0) + ln);
      si = segs.length;
      segs.push({ ax, az, dx, dz, ln, nx: enx, nz: enz, prism: pi, party: -1e9, grid: null, over: null });
      segOfV0[a] = si;
    }
    triSeg[t] = si;
  }
  // pass 2: walls that touch: a neighbour's wall facing this one less than a metre away is a party wall (blank up to
  // its top); a wall lying on another prism's wall, facing the same way (a building's parts over its footprint), joins
  // the two prisms into one building and draws with the same window grid and top, so the two never flicker
  const CELL = 6, grid = new Map();
  const cellKey = (x, z) => Math.floor(x / CELL) * 4096 + Math.floor(z / CELL);
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    const steps = Math.max(1, Math.ceil(s.ln / (CELL / 2)));
    let lastKey = NaN;
    for (let k = 0; k <= steps; k++) {
      const key = cellKey(s.ax + s.dx * k / steps, s.az + s.dz * k / steps);
      if (key === lastKey) continue;
      lastKey = key;
      let l = grid.get(key);
      if (!l) grid.set(key, l = []);
      if (l[l.length - 1] !== i) l.push(i);
    }
  }
  const parent = prisms.map((_, i) => i);
  const find = i => { while (parent[i] !== i) i = parent[i] = parent[parent[i]]; return i; };
  for (const s of segs) {
    let hits = 0, top = -1e9;
    s.grid = s; s.over = prisms[s.prism];
    for (let q = 0; q < 3; q++) {
      const t = 0.2 + 0.3 * q;
      const qx = s.ax + s.dx * t, qz = s.az + s.dz * t;
      let hit = -1e9;
      const list = grid.get(cellKey(qx, qz));
      if (!list) continue;
      for (const j of list) {
        const o = segs[j];
        if (o.prism === s.prism) continue;
        const dot = o.nx * s.nx + o.nz * s.nz;
        if (dot > -0.95 && dot < 0.95) continue;
        const rx = qx - o.ax, rz = qz - o.az;
        const along = (rx * o.dx + rz * o.dz) / (o.ln * o.ln);
        if (along < -0.02 || along > 1.02) continue;
        const across = rx * o.nx + rz * o.nz;
        if (dot <= -0.95) {
          if (across < -0.05 || across > 1.0) continue; // the point stands in front of the other wall, within a metre
          if (prisms[o.prism].top > hit) hit = prisms[o.prism].top;
        } else if (Math.abs(across) < 0.08) {
          const a = find(s.prism), b = find(o.prism);
          if (a !== b) parent[Math.max(a, b)] = Math.min(a, b);
          if (o.ln > s.grid.ln + 1e-3) s.grid = o;
          if (prisms[o.prism].top > s.over.top + 0.05) s.over = prisms[o.prism];
        }
      }
      if (hit > -1e9) { hits++; if (hit > top) top = hit; }
    }
    if (hits >= 2) s.party = top;
  }
  // pass 3: each building's ground, use, era and facade (from its biggest prism), each prism's top
  for (const p of prisms) { p.cx = p.sx / p.n; p.cz = p.sz / p.n; }
  const groups = new Map();
  prisms.forEach((p, i) => {
    const r = find(i);
    let g = groups.get(r);
    if (!g) groups.set(r, g = { prisms: [], votes: new Map(), top: -1e9, rep: p });
    g.prisms.push(p);
    for (const [k, w] of p.votes) g.votes.set(k, (g.votes.get(k) || 0) + w);
    g.top = Math.max(g.top, p.top);
    if (p.len > g.rep.len) g.rep = p;
  });
  const rgbOf = k => [(k >> 16) & 255, (k >> 8) & 255, k & 255];
  const topVote = votes => { let best = 0, bw = -1; for (const [k, w] of votes) if (w > bw) { bw = w; best = k; } return best; };
  for (const g of groups.values()) {
    const rep = g.rep;
    const ground = hf ? hf.at(rep.cx + ox, rep.cz + oz) : rep.bot + 0.6;
    const base = rgbOf(topVote(g.votes));
    const pal = readPalette(base);
    const use = pal ? pal.use : "other", era = pal ? pal.era : -1;
    const seed = (Math.round(rep.cx * 7.31 + ox) * 73856093) ^ (Math.round(rep.cz * 5.17 + oz) * 19349663) ^ Math.round(rep.top * 10);
    const f = chooseFacade(use, era, g.top - ground, seed);
    const m = MATERIAL[f.material];
    const wall = m ? m[Math.floor(rnd(seed, 4) * m.length)] : null;
    const bay = BAY[f.kind] * (f.kind === "punched" ? 0.85 + 0.35 * rnd(seed, 5) : 1);
    for (const p of g.prisms) {
      p.ground = ground; p.seed = seed; p.bay = bay;
      p.f = p.bot > ground + 1.0 ? { ...f, shop: false } : f; // upstairs: no shopfront
      p.base = (wall || rgbOf(topVote(p.votes)).map(v => v / 255)).map(toLin);
    }
  }
  // pass 4: the vertices, a copy of a shared vertex for each wall it belongs to
  const cap = nv + 2 * nt;
  const outP = new Float32Array(cap * 3), outC = new Uint8Array(cap * 4), outF = new Float32Array(cap * 4);
  const outL = new Float32Array(cap * 4), outI = new Uint32Array(I.length);
  let n = 0;
  const owner = new Int32Array(nv).fill(-2), first = new Int32Array(nv).fill(-1);
  const extra = new Map();
  const counts = { walls: segs.length, prisms: prisms.length, party: 0, kinds: {} };
  for (const s of segs) if (s.party > -1e9) counts.party++;
  for (const p of prisms) counts.kinds[p.f.kind] = (counts.kinds[p.f.kind] || 0) + 1;
  function emit(vi, si) {
    const pv = vi * 3, o4 = n * 4;
    outP[n * 3] = P[pv]; outP[n * 3 + 1] = P[pv + 1]; outP[n * 3 + 2] = P[pv + 2];
    if (si < 0) {
      outC[o4] = C[4 * vi]; outC[o4 + 1] = C[4 * vi + 1]; outC[o4 + 2] = C[4 * vi + 2]; outC[o4 + 3] = 255;
      outL[o4] = 1; outL[o4 + 2] = -1000;
      return n++;
    }
    const s = segs[si], p = prisms[s.prism], F = p.f, o = s.over, g = s.grid;
    //the wall's colour worked out again as the build did it (block.py walls: its colour times the sun on it, 0.8 at
    // the foot to 1 at the top, in sRGB), from the prism it lies on when it lies on a taller one, so the two match
    const sunF = 0.62 + 0.38 * (0.5 + 0.5 * (s.nx * SUN[0] + s.nz * SUN[1]));
    const k01 = Math.min(1, Math.max(0, (P[pv + 1] - o.bot) / Math.max(0.1, o.top - o.bot)));
    const lightS = sunF * (0.8 + 0.2 * k01), lightL = Math.pow(lightS, 2.2);
    const b = o.base;
    outC[o4] = Math.round(Math.min(1, b[0] * lightL) * 255);
    outC[o4 + 1] = Math.round(Math.min(1, b[1] * lightL) * 255);
    outC[o4 + 2] = Math.round(Math.min(1, b[2] * lightL) * 255);
    outC[o4 + 3] = 255;
    const cols = g.ln < p.bay * 0.55 ? 0 : Math.max(1, Math.round(g.ln / p.bay));
    const along = ((P[pv] - g.ax) * g.dx + (P[pv + 2] - g.az) * g.dz) / (g.ln * g.ln);
    const kind = cols === 0 ? TYPES.blank : TYPES[F.kind];
    const shop = F.shop && g.ln >= 2.5 && s.party < p.ground + 2;
    outF[o4] = cols === 0 ? along * g.ln / 3 : along * cols;
    outF[o4 + 1] = P[pv + 1] - p.ground;
    outF[o4 + 2] = o.top - p.ground;
    outF[o4 + 3] = kind + (shop ? SHOP : 0) + (F.cornice ? CORNICE : 0) + Math.round(F.storey * STOREY_PER_M) * STOREY;
    outL[o4] = lightL; outL[o4 + 1] = (p.seed >>> 8) % 4096;
    outL[o4 + 2] = s.party > -1e9 ? s.party - p.ground : -1000; outL[o4 + 3] = Math.atan2(s.nz, s.nx);
    return n++;
  }
  for (let t = 0; t < nt; t++) {
    const si = triSeg[t];
    for (let k = 0; k < 3; k++) {
      const vi = I[3 * t + k];
      let ni;
      if (owner[vi] === -2) { owner[vi] = si; ni = first[vi] = emit(vi, si); }
      else if (owner[vi] === si) ni = first[vi];
      else {
        const ek = vi * 262144 + (si + 1);
        ni = extra.get(ek);
        if (ni === undefined) { ni = emit(vi, si); extra.set(ek, ni); }
      }
      outI[3 * t + k] = ni;
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(outP.slice(0, n * 3), 3));
  g.setAttribute("color", new THREE.BufferAttribute(outC.slice(0, n * 4), 4, true));
  g.setAttribute("aFacade", new THREE.BufferAttribute(outF.slice(0, n * 4), 4));
  g.setAttribute("aLook", new THREE.BufferAttribute(outL.slice(0, n * 4), 4));
  g.setIndex(new THREE.BufferAttribute(outI, 1));
  g.boundingBox = geo.boundingBox; g.boundingSphere = geo.boundingSphere;
  counts.vertices = [nv, n];
  return { geometry: g, counts };
}

// ---- the shader ------------------------------------------------------------------------------------------------------
const GLSL = /* glsl */`
  #define F_SHOP ${SHOP.toFixed(1)}
  #define F_CORNICE ${CORNICE.toFixed(1)}
  #define F_STOREY ${STOREY.toFixed(1)}
  #define F_STOREY_PER_M ${STOREY_PER_M.toFixed(1)}
  #define T_CURTAIN 1.0
  #define T_RIBBON 2.0
  #define T_PUNCHED 3.0
  #define T_PANEL 4.0
  #define T_BLANK 5.0
  varying vec4 vFac;
  varying vec4 vLook;
  varying vec3 vWorld;
  // a box from lo to hi with soft edges w wide (for heights, not repeating)
  float fBox(float a, float lo, float hi, float w) {
    return smoothstep(lo - w, lo + w, a) * (1.0 - smoothstep(hi - w, hi + w, a));
  }
  // a repeating box (1 where fract(x) is in [a, b]) averaged over the pixel's footprint w, so windows and mullions
  // smaller than a pixel turn into their own average instead of flickering (the box-filtered pulse train of
  // Apodaca and Gritz, Advanced RenderMan, 1999)
  float fInt(float x, float a, float b) { return floor(x) * (b - a) + clamp(fract(x), a, b) - a; }
  float fPulse(float x, float a, float b, float w) {
    w = max(w, 1e-4);
    return (fInt(x + 0.5 * w, a, b) - fInt(x - 0.5 * w, a, b)) / w;
  }
  // Dave Hoskins' hash13, "Hash without Sine" (MIT, https://www.shadertoy.com/view/4djSRW)
  float fHash(vec3 p) {
    p = fract(p * vec3(0.1031, 0.1030, 0.0973));
    p += dot(p, p.yxz + 33.33);
    return fract((p.x + p.y) * p.z);
  }
  // the sky and the street the glass reflects (linear light): a blue zenith, a pale horizon, the street canyon's
  // facades low down, the dark street below
  vec3 fSky(vec3 r, float seed) {
    vec3 zen = vec3(0.30, 0.45, 0.70), hor = vec3(0.70, 0.76, 0.82);
    vec3 opp = vec3(0.16, 0.15, 0.14) * (0.7 + 0.6 * fract(seed * 0.37)), street = vec3(0.07, 0.07, 0.075);
    vec3 sky = mix(hor, zen, smoothstep(0.05, 0.75, r.y));
    sky = mix(opp, sky, smoothstep(0.08, 0.38, r.y));
    return r.y > 0.0 ? sky : mix(opp * 0.7, street, smoothstep(0.0, -0.25, r.y));
  }
  vec3 fGlass(vec3 inside, vec3 n, float seed, float light, float mirror) {
    vec3 vdir = normalize(cameraPosition - vWorld);
    float c = clamp(dot(n, vdir), 0.0, 1.0);
    float fr = mix(0.10 + 0.55 * pow(1.0 - c, 3.0), 0.22 + 0.6 * pow(1.0 - c, 2.0), mirror);
    vec3 r = reflect(-vdir, n);
    return mix(inside, fSky(r, seed), fr) * (0.82 + 0.22 * light);
  }
  vec3 facadeLook(vec3 wall) {
    vec4 f = vFac;
    float code = floor(f.w + 0.5);
    float typ = mod(code, F_SHOP);
    if (typ < 0.5) return wall;
    float shop = mod(floor(code / F_SHOP), 2.0);
    float corn = mod(floor(code / F_CORNICE), 2.0);
    float storey = max(2.6, floor(code / F_STOREY) / F_STOREY_PER_M);
    float u = f.x, v = f.y, top = f.z;
    // (the seed rounded: interpolation leaves it a hair off a whole number, and the hashes below would flicker)
    float light = clamp(vLook.x, 0.3, 1.4), seed = floor(vLook.y + 0.5), party = vLook.z;
    vec3 n = vec3(cos(vLook.w), 0.0, sin(vLook.w));
    float h1 = fract(seed * 0.618034), h2 = fract(seed * 0.381966 + 0.27), h3 = fract(seed * 0.7548 + 0.11);
    float G = shop > 0.5 ? ${SHOP_FLOOR.toFixed(1)} : storey * 1.12;
    float fs = v >= G ? (v - G) / storey + 1.0 : v / G;
    float col = floor(u), row = floor(fs);
    float du = max(fwidth(u), 1e-4), dv = max(fwidth(fs), 1e-4), dvs = max(fwidth(v), 1e-3);
    // a window cell smaller than about two pixels: its own variety (blinds, rooms, grain) fades to the average
    float cellFar = smoothstep(0.3, 0.8, max(du, dv));
    float grain = mix(0.96 + 0.06 * fHash(vec3(col, row, seed)), 0.99, cellFar);
    vec3 base = wall * grain;
    vec3 outc = base;
    // what is behind the glass: dark rooms, now and then a lighter blind
    float wh = mix(fHash(vec3(col * 1.7, row * 3.1, seed + 5.0)), 0.45, cellFar);
    vec3 room = vec3(0.022, 0.026, 0.032) * (0.7 + 0.9 * wh);
    float blind = step(0.82, wh) * (1.0 - cellFar);
    float partyWall = step(v, party);
    if (partyWall > 0.5) typ = T_BLANK;  // a party wall: blank up to the neighbour's roof
    if (abs(typ - T_CURTAIN) < 0.5) {
      // glass in a fine mullion grid, a spandrel at each floor slab, the sky and the street reflected
      vec3 tint = h1 < 0.33 ? vec3(0.10, 0.16, 0.20) : h1 < 0.66 ? vec3(0.09, 0.13, 0.13) : vec3(0.12, 0.13, 0.15);
      float hgt = clamp(v / max(top, 1.0), 0.0, 1.0);
      vec3 glass = fGlass(tint * 0.35 + room * 0.6, n, seed, light, 1.0) * (0.86 + 0.12 * h2 + 0.14 * hgt);
      float lite = fPulse(u, 0.035, 0.965, du) * fPulse(fs, 0.05, 1.0, dv);
      float spand = h3 < 0.5 ? fPulse(fs, 0.0, 0.16, dv) + fPulse(fs, 0.92, 1.0, dv) : 0.0;
      vec3 metal = mix(vec3(0.12, 0.13, 0.14), wall * 0.6, 0.4) * light;
      outc = mix(metal, glass, lite);
      outc = mix(outc, mix(glass, wall * 0.55 * light, 0.65), spand * lite);
    } else if (abs(typ - T_RIBBON) < 0.5) {
      // bands of glass a storey each over concrete spandrels, thin mullions in the glass
      float band = fPulse(fs, 0.34, 0.92, dv);
      float mull = 1.0 - fPulse(u, 0.04, 0.96, du);
      vec3 glass = fGlass(room * 1.2, n, seed, light, 0.3);
      outc = mix(base, mix(glass, vec3(0.10, 0.10, 0.11) * light, mull * 0.8), band);
    } else if (abs(typ - T_PUNCHED) < 0.5) {
      // a window in each column of each storey: its frame, a sash bar, a sill under it and a lintel's shadow over it
      float ww = 0.24 + 0.14 * h1, wt = 0.18 + 0.06 * h2, wtop = 0.82 + 0.06 * h3, fw = 0.035;
      float win = fPulse(u, 0.5 - ww, 0.5 + ww, du) * fPulse(fs, wt, wtop, dv);
      float glassA = fPulse(u, 0.5 - ww + fw, 0.5 + ww - fw, du) * fPulse(fs, wt + fw * 1.4, wtop - fw * 1.4, dv);
      float mid = (wt + wtop) * 0.5;
      float sash = fPulse(fs, mid - 0.015, mid + 0.015, dv) * step(0.5, h2);
      vec3 frame = h3 < 0.55 ? vec3(0.75, 0.74, 0.70) * light : (h3 < 0.8 ? wall * 0.55 : vec3(0.08, 0.08, 0.09) * light);
      vec3 glass = fGlass(mix(room, vec3(0.45, 0.42, 0.36) * light, blind * step(0.55, fract(fs))), n, seed, light, 0.0);
      outc = mix(base, frame, win);
      outc = mix(outc, glass, glassA * (1.0 - sash));
      outc = mix(outc, wall * 1.12, fPulse(fs, wt - 0.06, wt, dv) * fPulse(u, 0.46 - ww, 0.54 + ww, du)); // the sill
      outc = mix(outc, wall * 0.72, fPulse(fs, wtop, wtop + 0.04, dv) * fPulse(u, 0.5 - ww, 0.5 + ww, du)); // the lintel's shadow
    } else if (abs(typ - T_PANEL) < 0.5) {
      // metal or concrete panels with wide industrial windows
      float win = fPulse(u, 0.1, 0.9, du) * fPulse(fs, 0.35, 0.85, dv);
      float joint = 1.0 - fPulse(fs, 0.02, 0.98, dv) * fPulse(u, 0.01, 0.99, du);
      vec3 glass = fGlass(room, n, seed, light, 0.0);
      float mull = 1.0 - fPulse(u * 3.0, 0.06, 0.94, du * 3.0);
      outc = mix(mix(base, wall * 0.82, joint), mix(glass, vec3(0.2) * light, mull * 0.7), win);
    } else {
      // a blank wall: faint storey bands, none on a party wall
      outc = mix(base, wall * 0.9, fPulse(fs, 0.0, 0.04, dv) * (1.0 - partyWall));
    }
    // the ground floor: a shopfront (a bulkhead, glass a column wide with a door now and then, an awning or a sign band)
    if (shop > 0.5 && v < G && v > -1.5 && partyWall < 0.5) {
      float colFar = smoothstep(0.3, 0.8, du);
      float glazed = fBox(v, 0.45, 3.25, dvs) * fPulse(u, 0.06, 0.94, du);
      float door = step(0.72, fHash(vec3(col, 7.0, seed))) * (1.0 - colFar) * fPulse(u, 0.3, 0.7, du) * fBox(v, -0.5, 2.6, dvs);
      vec3 inside = vec3(0.050, 0.040, 0.030) * (0.6 + 1.4 * mix(fHash(vec3(col, 3.0, seed)), 0.5, colFar));
      vec3 glass = fGlass(inside, n, seed + 3.0, light, 0.0);
      vec3 frame = h2 < 0.5 ? vec3(0.035, 0.035, 0.04) * light : (h2 < 0.8 ? vec3(0.13, 0.13, 0.14) * light : vec3(0.09, 0.06, 0.035) * light);
      vec3 sf = mix(frame, glass, max(glazed, door));
      sf = mix(sf, wall * 0.62, fBox(v, -1.5, 0.45, dvs) * (1.0 - door));     // the bulkhead
      sf = mix(sf, frame, fPulse(u * 2.0, 0.47, 0.53, du * 2.0) * glazed);   // a mullion mid pane
      // the band over it: an awning (a few colours) or a sign band with letters
      float grpFar = smoothstep(0.1, 0.3, du / 3.0);
      float which = mix(fHash(vec3(floor(u / 3.0), 11.0, seed)), 0.7, grpFar);
      vec3 cloth = which < 0.25 ? vec3(0.32, 0.03, 0.03) : which < 0.45 ? vec3(0.02, 0.12, 0.06) : which < 0.6 ? vec3(0.02, 0.04, 0.14) : vec3(0.03, 0.03, 0.035);
      float aw = step(0.5, h3);
      float awn = aw * fBox(v, 2.95, 3.95, dvs) * fPulse(u / 3.0, 0.02, 0.98, du / 3.0);
      vec3 ac = cloth * (0.75 + 0.35 * smoothstep(2.95, 3.95, v)) * light;
      sf = mix(sf, ac, awn);
      sf = mix(sf, sf * 0.55, aw * fBox(v, 2.6, 2.95, dvs) * glazed); // the awning's shadow on the glass
      float band = fBox(v, 3.35, 4.3, dvs) * (1.0 - awn);
      vec3 bandc = mix(wall * 0.55, cloth * 1.4 + 0.02, step(0.5, which)) * light;
      // the letters: small light blocks in the middle of each sign
      float ly = (v - 3.62) / 0.4;
      float letters = step(0.35, fHash(vec3(floor(u * 4.0), 13.0, seed))) * fPulse(u * 4.0, 0.2, 0.75, du * 4.0)
        * fBox(ly, 0.0, 1.0, dvs / 0.4) * fPulse(u / 3.0, 0.2, 0.8, du / 3.0) * (1.0 - smoothstep(0.1, 0.3, du * 4.0));
      bandc = mix(bandc, vec3(0.78, 0.74, 0.62) * light, letters * 0.85);
      sf = mix(sf, bandc, band);
      outc = v >= 4.3 ? base : sf;
    }
    // a cornice under the roof with its shadow, or a parapet's coping
    if (corn > 0.5 && top > 6.0) {
      outc = mix(outc, wall * 1.18, fBox(v, top - 1.0, top - 0.3, dvs));
      outc = mix(outc, wall * 0.55, fBox(v, top - 1.35, top - 1.0, dvs));
      outc = mix(outc, wall * 0.95, fBox(v, top - 2.0, top - 1.35, dvs) * 0.5);
    } else if (top > 4.0) {
      vec3 cope = abs(typ - T_CURTAIN) < 0.5 ? vec3(0.2, 0.21, 0.22) * light : wall * 1.1;
      outc = mix(outc, cope, fBox(v, top - 0.45, top + 1.0, dvs));
      outc = mix(outc, wall * 0.75, fBox(v, top - 0.6, top - 0.45, dvs) * step(T_PUNCHED - 0.5, typ));
    }
    return outc;
  }
`;

/** the buildings' material: unlit vertex colours, as the plain one, with the facades drawn over each wall */
export function cityMaterial() {
  const mat = flatMaterial();
  mat.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute vec4 aFacade;\nattribute vec4 aLook;\nvarying vec4 vFac;\nvarying vec4 vLook;\nvarying vec3 vWorld;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvFac = aFacade;\nvLook = aLook;\nvWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${GLSL}`)
      .replace("#include <color_fragment>", "#include <color_fragment>\ndiffuseColor.rgb = facadeLook(diffuseColor.rgb);");
  };
  mat.customProgramCacheKey = () => "city-facades";
  return mat;
}

// ---- the layer: the buildings detail layer (detail.js) with the dressed walls ----------------------------------------
/** @param {{ id: string, label: string, section: string, reach: number }} o */
export function cityBuildingsLayer(o) {
  return {
    id: o.id,
    needs: ["ground"],
    label: o.label,
    async build({ stage, layers }) {
      const group = new THREE.Group();
      group.name = o.id;
      stage.scene.add(group);
      const material = cityMaterial(), plain = flatMaterial();
      const meshes = new Map(), tiles = new Map();
      const totals = { tiles: 0, prisms: 0, walls: 0, party: 0, ms: 0, kinds: {} };
      // a tile's walls are dressed the first time it is drawn (in the car's views only the neighbourhood is), and
      // drawn plain until then
      function dress(key, m) {
        const t0 = performance.now();
        const { geometry, counts } = dressBuildings(m.geometry, tiles.get(key));
        m.geometry.dispose();
        m.geometry = geometry;
        m.material = material;
        tiles.delete(key);
        totals.ms += performance.now() - t0; totals.tiles++;
        totals.prisms += counts.prisms; totals.walls += counts.walls; totals.party += counts.party;
        for (const [k, n] of Object.entries(counts.kinds)) totals.kinds[k] = (totals.kinds[k] || 0) + n;
      }
      const off = layers.get("ground").actions.subscribe(ev => {
        const key = ev.entry.t.join("_");
        if (ev.type === "load") {
          const m = sectionMesh(ev.tile, o.section, plain);
          if (!m) return;
          m.name = `${o.id}:${key}`; group.add(m); meshes.set(key, m); tiles.set(key, ev.tile);
        } else {
          const m = meshes.get(key);
          if (m) { group.remove(m); m.geometry.dispose(); meshes.delete(key); tiles.delete(key); }
        }
      });
      let shown = 0;
      return {
        actions: { city: () => ({ ...totals, ms: Math.round(totals.ms), meshes: meshes.size }) },
        report: () => {
          let tris = 0;
          for (const m of meshes.values()) if (m.visible) tris += m.userData.triangles;
          return { tiles: meshes.size, shown, triangles: tris, reach: o.reach, city: { ...totals, ms: Math.round(totals.ms) } };
        },
        update() {
          shown = cullByDistance([...meshes.values()], stage.camera, Math.min(o.reach, stage.state.drawRadius ?? Infinity));
          for (const [key, m] of meshes) if (m.visible && tiles.has(key)) dress(key, m);
        },
        dispose() {
          off();
          for (const m of meshes.values()) m.geometry.dispose();
          stage.scene.remove(group);
          material.dispose(); plain.dispose();
        },
      };
    },
  };
}
