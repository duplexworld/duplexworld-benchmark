// the real Midtown's walk network: a grid of 0.5 m cells over the whole map, decoded from the build's raster
// (public/real/walk.bin, run-length coded), each cell holding what lies there (pavement, crossing, plaza, the car-free
// plazas, park, median; road, building). No three.js here. The same questions as today's walkable map
// (src/nav/grid.js, whose search and sliding this follows), so today's walker moves on it unchanged:
//
//const g = createWalkGrid({ runs, nx, nz, x0, z0, cell, codes, lift, ground });
//g.stamp({ discs, boxes, strips, zone }) // street things and people's places, closures: blocked; with a
//// zone (src/real/zone.js), every walkable cell outside it blocked too
//g.walkable(x, z), g.free(x, z, r), g.kindAt(x, z), g.baseKind(x, z), g.height(x, z)
//g.nearestWalkable(x, z, r?, maxR?) // { x, z } or null
//g.collide(fx, fz, tx, tz, r, out?) // the move from -> to, sliding along what is in the way
//g.path(fx, fz, tx, tz) // [[x, z],...] round what is in the way, or null
//g.clear(ax, az, bx, bz, r?) // a straight walk keeps a body of radius r on walkable ground
//
// Heights: the ground's (the heightfield) plus each kind's lift (a pavement stands a kerb above the road). Paths are
// A* on a 1 m planning grid (a cell is open when its four 0.5 m cells are walkable), pulled straight where a body
// fits; the planning grid's connected regions are numbered after each stamp, so a path between two regions is refused
// at once. Unlike today's island there is no sealing flood: the real map's pavements are many pieces the survey joins
// by crossings, and a piece the data leaves unjoined stays walkable on its own.

export const CELL = 0.5;
export const WALKER = 0.3;
const WALK = 10;          // codes from 10 up are walkable
export const BLOCKED = 5; // a stamped cell: street things, closures
const STEP = 0.2;         // collide() moves in steps no longer than this
const MAX_EXPAND = 1500000;

/**
 * @param {{ runs: Uint32Array, nx: number, nz: number, x0: number, z0: number, cell: number,
 *   codes: Record<string, number>, lift: Record<string, number>, ground: (x: number, z: number) => number }} data
 */
export function createWalkGrid({ runs, nx, nz, x0, z0, cell, codes, lift, ground }) {
  if (cell !== CELL) throw new Error(`walk raster cell ${cell}, expected ${CELL}`);
  const t0 = performance.now();
  const W = nx, H = nz, X0 = x0, Z0 = z0;
  const base = new Uint8Array(W * H);
  let at = 0;
  for (let i = 0; i < runs.length; i++) {
    const v = runs[i] >>> 24, n = runs[i] & 0xffffff;
    if (v) base.fill(v, at, at + n);
    at += n;
  }
  if (at !== W * H) throw new Error(`walk raster: ${at} cells, expected ${W * H}`);
  const grid = base.slice();
  const NAMES = [];
  for (const [k, v] of Object.entries(codes)) NAMES[v] = k;
  NAMES[BLOCKED] = "blocked";
  const LIFT = new Float32Array(32);
  for (const [k, v] of Object.entries(lift)) if (codes[k] !== undefined) LIFT[codes[k]] = v;
  LIFT[BLOCKED] = lift.pavement; // a stamped cell stands on the pavement (the index's kerb, config city3d.kerb_m)
  const buildMs = performance.now() - t0;

  const cellAt = (x, z) => {
    const i = Math.floor((x - X0) / CELL), k = Math.floor((z - Z0) / CELL);
    return i < 0 || k < 0 || i >= W || k >= H ? -1 : k * W + i;
  };
  const colFrom = x => Math.ceil((x - X0) / CELL - 0.5);
  const rowFrom = z => Math.ceil((z - Z0) / CELL - 0.5);
  function walkable(x, z) { const c = cellAt(x, z); return c >= 0 && grid[c] >= WALK; }
  function free(x, z, r = WALKER) {
    const i0 = Math.floor((x - r - X0) / CELL), i1 = Math.floor((x + r - X0) / CELL);
    const k0 = Math.floor((z - r - Z0) / CELL), k1 = Math.floor((z + r - Z0) / CELL);
    if (i0 < 0 || k0 < 0 || i1 >= W || k1 >= H) return false;
    for (let k = k0; k <= k1; k++) {
      const row = k * W;
      for (let i = i0; i <= i1; i++) if (grid[row + i] < WALK) return false;
    }
    return true;
  }
  function kindAt(x, z) { const c = cellAt(x, z); return c < 0 ? "none" : NAMES[grid[c]] || "none"; }
  // the raster's own kind, before anything is stamped (the road signs plan their posts on it, the same whatever is on)
  //a cell outside the walkable fence is scenery (scenery_pavement,...: not walkable, the build's
  // src/city3d/zones.py); the street-sign planner still sees the kind beneath, so the scenery keeps its signs
  function baseKind(x, z) { const c = cellAt(x, z); return c < 0 ? "none" : (NAMES[base[c]] || "none").replace(/^scenery_/, ""); }
  // the ground's height plus the lift of what lies there; off the map, the bare ground
  function height(x, z) {
    const c = cellAt(x, z);
    return ground(x, z) + (c < 0 ? 0 : LIFT[grid[c]] || 0);
  }

  // ---- stamping what stands on the ground ------------------------------------------------------------------------
  let stamps = { discs: 0, boxes: 0, strips: 0, ms: 0 };
  let plan = null;
  /**
   * @param {{ discs?: number[][], boxes?: number[][], strips?: number[][] }} what discs [x, z, r]; boxes
   *   [x, z, half length, half width, yaw] (yaw in radians, compass); strips [ax, az, bx, bz, half width]
   */
  let outside = null, outsideOf = null;   // the walkable cells outside the zone, found once
  function outsideCells(zone) {
    if (outsideOf === zone) return outside;
    const list = [];
    for (let k = 0; k < H; k++) {
      const xs = zone.span(Z0 + (k + 0.5) * CELL);
      let j = 0;
      for (let i = 0; i < W; i++) {
        const c = k * W + i;
        if (base[c] < WALK) continue;
        const x = X0 + (i + 0.5) * CELL;
        while (j < xs.length && xs[j] < x) j++;
        if (j % 2 === 0) list.push(c);  // an even number of edges to the left: outside
      }
    }
    outside = Int32Array.from(list); outsideOf = zone;
    return outside;
  }
  function stamp(what = {}) {
    const t = performance.now();
    grid.set(base);
    const block = c => { if (grid[c] >= WALK) grid[c] = BLOCKED; };
    if (what.zone) for (const c of outsideCells(what.zone)) block(c);
    for (const [x, z, r] of what.discs || []) {
      for (let k = Math.max(0, rowFrom(z - r)); k <= Math.min(H - 1, rowFrom(z + r)); k++) {
        for (let i = Math.max(0, colFrom(x - r)); i <= Math.min(W - 1, colFrom(x + r)); i++) {
          const dx = X0 + (i + 0.5) * CELL - x, dz = Z0 + (k + 0.5) * CELL - z;
          if (dx * dx + dz * dz <= r * r) block(k * W + i);
        }
      }
    }
    const rotated = (cx, cz, hl, hw, ux, uz) => {
      const reach = Math.hypot(hl, hw);
      for (let k = Math.max(0, rowFrom(cz - reach)); k <= Math.min(H - 1, rowFrom(cz + reach)); k++) {
        for (let i = Math.max(0, colFrom(cx - reach)); i <= Math.min(W - 1, colFrom(cx + reach)); i++) {
          const dx = X0 + (i + 0.5) * CELL - cx, dz = Z0 + (k + 0.5) * CELL - cz;
          if (Math.abs(dx * ux + dz * uz) <= hl && Math.abs(-dx * uz + dz * ux) <= hw) block(k * W + i);
        }
      }
    };
    for (const [x, z, hl, hw, yaw] of what.boxes || []) rotated(x, z, hl, hw, Math.sin(yaw), -Math.cos(yaw));
    for (const [ax, az, bx, bz, hw] of what.strips || []) {
      const L = Math.hypot(bx - ax, bz - az) || 1e-6;
      rotated((ax + bx) / 2, (az + bz) / 2, L / 2, hw, (bx - ax) / L, (bz - az) / L);
    }
    plan = null;
    planGrid();
    stamps = { discs: (what.discs || []).length, boxes: (what.boxes || []).length, strips: (what.strips || []).length,
      ms: +(performance.now() - t).toFixed(1) };
    return stamps;
  }

  // ---- nearest walkable ------------------------------------------------------------------------------------------
  function nearestCell(x, z, r, maxR) {
    const ci = Math.floor((x - X0) / CELL), ck = Math.floor((z - Z0) / CELL);
    let best = -1, bestD = Infinity;
    const ok = (i, k) => i >= 0 && k >= 0 && i < W && k < H && grid[k * W + i] >= WALK && (r <= 0 || free(X0 + (i + 0.5) * CELL, Z0 + (k + 0.5) * CELL, r));
    for (let ring = 0; ring * CELL <= maxR; ring++) {
      if (best >= 0 && (ring - 1) * CELL > bestD) break;
      for (let k = ck - ring; k <= ck + ring; k++) {
        const edge = k === ck - ring || k === ck + ring;
        for (let i = ci - ring; i <= ci + ring; i += edge ? 1 : 2 * ring || 1) {
          if (!ok(i, k)) continue;
          const d = Math.hypot(X0 + (i + 0.5) * CELL - x, Z0 + (k + 0.5) * CELL - z);
          if (d < bestD) { bestD = d; best = k * W + i; }
        }
      }
    }
    return best;
  }
  function nearestWalkable(x, z, r = WALKER, maxR = 60) {
    if (free(x, z, r)) return { x, z };
    const c = nearestCell(x, z, r, maxR);
    if (c < 0) return null;
    return { x: X0 + (c % W + 0.5) * CELL, z: Z0 + (Math.floor(c / W) + 0.5) * CELL };
  }

  // ---- moving, sliding along what is in the way -------------------------------------------------------------------
  /** @param {{ x: number, z: number, hit: boolean }} [out] */
  function collide(fx, fz, tx, tz, r = WALKER, out = { x: 0, z: 0, hit: false }) {
    let x = fx, z = fz, hit = false;
    const dx = tx - fx, dz = tz - fz, dist = Math.hypot(dx, dz);
    const steps = Math.max(1, Math.ceil(dist / STEP)), sx = dx / steps, sz = dz / steps;
    const loose = !free(x, z, r);
    const ok = (px, pz) => (loose ? walkable(px, pz) : free(px, pz, r));
    const xFirst = Math.abs(sx) >= Math.abs(sz);
    for (let s = 0; s < steps; s++) {
      if (ok(x + sx, z + sz)) { x += sx; z += sz; continue; }
      hit = true;
      if (xFirst) {
        if (sx && ok(x + sx, z)) { x += sx; continue; }
        if (sz && ok(x, z + sz)) { z += sz; continue; }
      } else {
        if (sz && ok(x, z + sz)) { z += sz; continue; }
        if (sx && ok(x + sx, z)) { x += sx; continue; }
      }
      break;
    }
    out.x = x; out.z = z; out.hit = hit;
    return out;
  }

  // ---- paths -----------------------------------------------------------------------------------------------------
  const PW = Math.floor(W / 2), PH = Math.floor(H / 2), PC = CELL * 2;
  let gScore = null, from = null, mark = null, heap = null, heapF = null, search = 0;
  const region = new Int32Array(PW * PH);
  let regions = 0;
  function planGrid() {
    if (plan) return plan;
    plan = new Uint8Array(PW * PH);
    for (let k = 0; k < PH; k++) {
      const r0 = 2 * k * W, r1 = r0 + W;
      for (let i = 0; i < PW; i++) {
        const c = 2 * i;
        plan[k * PW + i] = grid[r0 + c] >= WALK && grid[r0 + c + 1] >= WALK && grid[r1 + c] >= WALK && grid[r1 + c + 1] >= WALK ? 1 : 0;
      }
    }
    label(plan);
    return plan;
  }
  function label(p) {
    region.fill(0);
    regions = 0;
    const stack = [];
    for (let c0 = 0; c0 < p.length; c0++) {
      if (!p[c0] || region[c0]) continue;
      const id = ++regions;
      stack.push(c0);
      while (stack.length) {
        const c = stack.pop();
        if (region[c]) continue;
        const k = Math.floor(c / PW), row = k * PW;
        let l = c - row, r = l;
        while (l > 0 && p[row + l - 1] && !region[row + l - 1]) l--;
        while (r < PW - 1 && p[row + r + 1] && !region[row + r + 1]) r++;
        for (let i = l; i <= r; i++) region[row + i] = id;
        for (const kk of [k - 1, k + 1]) {
          if (kk < 0 || kk >= PH) continue;
          const rr = kk * PW;
          let inRun = false;
          for (let i = l; i <= r; i++) {
            const o = p[rr + i] && !region[rr + i];
            if (o && !inRun) stack.push(rr + i);
            inRun = o;
          }
        }
      }
    }
  }
  const pCentre = c => [X0 + (c % PW + 0.5) * PC, Z0 + (Math.floor(c / PW) + 0.5) * PC];
  function nearestOpen(x, z, maxR = 6) {
    const p = planGrid();
    const ci = Math.floor((x - X0) / PC), ck = Math.floor((z - Z0) / PC);
    let best = -1, bestD = Infinity;
    for (let ring = 0; ring * PC <= maxR; ring++) {
      if (best >= 0 && (ring - 1) * PC > bestD) break;
      for (let k = ck - ring; k <= ck + ring; k++) {
        for (let i = ci - ring; i <= ci + ring; i++) {
          if (Math.max(Math.abs(i - ci), Math.abs(k - ck)) !== ring || i < 0 || k < 0 || i >= PW || k >= PH || !p[k * PW + i]) continue;
          const [cx, cz] = pCentre(k * PW + i);
          const d = Math.hypot(cx - x, cz - z);
          if (d < bestD) { bestD = d; best = k * PW + i; }
        }
      }
    }
    return best;
  }
  function clear(ax, az, bx, bz, r = WALKER) {
    const n = Math.max(1, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.2));
    for (let s = 1; s <= n; s++) if (!free(ax + (bx - ax) * s / n, az + (bz - az) * s / n, r)) return false;
    return true;
  }
  const DI = [1, -1, 0, 0, 1, 1, -1, -1], DK = [0, 0, 1, -1, 1, -1, 1, -1];
  const COST = [1, 1, 1, 1, Math.SQRT2, Math.SQRT2, Math.SQRT2, Math.SQRT2];
  const GREED = 1.2;
  /** @type {{ ms: number, expanded: number, ok: boolean, why?: string }} */
  let lastPath = { ms: 0, expanded: 0, ok: false };
  const fail = (t, why, expanded = 0) => { lastPath = { ms: +(performance.now() - t).toFixed(1), expanded, ok: false, why }; return null; };
  function path(fx, fz, tx, tz, maxExpand = MAX_EXPAND) {
    const t = performance.now();
    lastPath = { ms: 0, expanded: 0, ok: false };
    const goal = nearestWalkable(tx, tz);
    if (!goal) return fail(t, "nowhere walkable near the goal");
    const p = planGrid();
    const s = nearestOpen(fx, fz), g = nearestOpen(goal.x, goal.z);
    if (s < 0 || g < 0) return fail(t, "no open cell");
    if (region[s] !== region[g]) return fail(t, "another region");
    if (!gScore) {
      gScore = new Float32Array(PW * PH); from = new Uint8Array(PW * PH); mark = new Uint32Array(PW * PH);
      heap = new Int32Array(1 << 16); heapF = new Float32Array(1 << 16);
    }
    search += 2;
    if (search > 0xfffffff0) { mark.fill(0); search = 2; }
    const OPEN = search, CLOSED = search + 1;
    const gi = g % PW, gk = Math.floor(g / PW);
    const hOf = c => { const di = Math.abs(c % PW - gi), dk = Math.abs(Math.floor(c / PW) - gk); return (Math.max(di, dk) + (Math.SQRT2 - 1) * Math.min(di, dk)) * GREED; };
    let size = 0;
    const push = (c, f) => {
      if (size >= heap.length) {
        const h2 = new Int32Array(heap.length * 2), f2 = new Float32Array(heap.length * 2);
        h2.set(heap); f2.set(heapF); heap = h2; heapF = f2;
      }
      let n = size++;
      while (n > 0) { const up = (n - 1) >> 1; if (heapF[up] <= f) break; heap[n] = heap[up]; heapF[n] = heapF[up]; n = up; }
      heap[n] = c; heapF[n] = f;
    };
    const pop = () => {
      const top = heap[0], lc = heap[--size], lf = heapF[size];
      let n = 0;
      for (;;) {
        let ch = 2 * n + 1;
        if (ch >= size) break;
        if (ch + 1 < size && heapF[ch + 1] < heapF[ch]) ch++;
        if (heapF[ch] >= lf) break;
        heap[n] = heap[ch]; heapF[n] = heapF[ch]; n = ch;
      }
      heap[n] = lc; heapF[n] = lf;
      return top;
    };
    gScore[s] = 0; mark[s] = OPEN; push(s, hOf(s));
    let expanded = 0, found = false;
    while (size > 0) {
      const c = pop();
      if (mark[c] === CLOSED) continue;
      mark[c] = CLOSED;
      if (c === g) { found = true; break; }
      if (++expanded > maxExpand) break;
      const ci = c % PW, ck = (c - ci) / PW, gc = gScore[c];
      for (let d = 0; d < 8; d++) {
        const ni = ci + DI[d], nk = ck + DK[d];
        if (ni < 0 || nk < 0 || ni >= PW || nk >= PH) continue;
        const n = nk * PW + ni;
        if (!p[n] || mark[n] === CLOSED) continue;
        if (d >= 4 && (!p[ck * PW + ni] || !p[nk * PW + ci])) continue;
        const ng = gc + COST[d];
        if (mark[n] === OPEN && ng >= gScore[n]) continue;
        gScore[n] = ng; from[n] = d; mark[n] = OPEN;
        push(n, ng + hOf(n));
      }
    }
    if (!found) return fail(t, expanded > maxExpand ? "search capped" : "no way", expanded);
    lastPath = { ms: +(performance.now() - t).toFixed(1), expanded, ok: true };
    const cells = [g];
    for (let c = g; c !== s;) {
      const d = from[c];
      c = (Math.floor(c / PW) - DK[d]) * PW + (c % PW - DI[d]);
      cells.push(c);
    }
    cells.reverse();
    const pts = [[fx, fz], ...cells.map(pCentre), [goal.x, goal.z]];
    const out = [pts[0]];
    let a = 0;
    while (a < pts.length - 1) {
      let b = a + 1;
      while (b + 1 < pts.length && clear(pts[a][0], pts[a][1], pts[b + 1][0], pts[b + 1][1])) b++;
      out.push(pts[b]);
      a = b;
    }
    lastPath.ms = +(performance.now() - t).toFixed(1);
    return out.map(q => [+q[0].toFixed(2), +q[1].toFixed(2)]);
  }

  planGrid();

  function counts() {
    const c = {};
    for (let i = 0; i < grid.length; i++) { const k = NAMES[grid[i]] || "none"; c[k] = (c[k] || 0) + 1; }
    return c;
  }
  // the planning grid's region of a point (0: not walkable there), for tests: two points can be walked between
  // only when they share one
  function regionAt(x, z) { const c = nearestOpen(x, z, 2); return c < 0 ? 0 : region[c]; }
  function window_(cx, cz, size) {
    const n = Math.round(size / CELL), out = new Uint8Array(n * n);
    const i0 = Math.floor((cx - size / 2 - X0) / CELL), k0 = Math.floor((cz - size / 2 - Z0) / CELL);
    for (let k = 0; k < n; k++) for (let i = 0; i < n; i++) {
      const ii = i0 + i, kk = k0 + k;
      out[k * n + i] = ii < 0 || kk < 0 || ii >= W || kk >= H ? 0 : grid[kk * W + ii];
    }
    return { n, x0: X0 + i0 * CELL, z0: Z0 + k0 * CELL, codes: out };
  }

  return {
    cell: CELL, bounds: { x0: X0, z0: Z0, x1: X0 + W * CELL, z1: Z0 + H * CELL }, size: [W, H],
    buildMs: +buildMs.toFixed(1), walkable, free, kindAt, baseKind, height, nearestWalkable, collide, path, clear, stamp, counts,
    regionAt, regions: () => regions, window: window_, stamps: () => stamps, lastPath: () => lastPath,
  };
}
