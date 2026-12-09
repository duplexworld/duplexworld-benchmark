// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/layers/walk.js; adapted for California (below).
// C04 stage 2, the walk layer: the downtowns' walk networks (San Francisco, Oakland, San Jose), each NYC World's walk
// grid (src/real/walkgrid.js) over that downtown's raster of 0.5 m cells (data/walk/<id>.bin, with the ground under
// it), loaded when the camera or the walker comes within 3 km of it. Copied from NYC World, commit 9030633,
// web/src/real/layers/walk.js, and adapted: several grids, each answering for its own box; outside them nothing is
// walkable and the height is the ground layer's. It draws nothing but the closures.
//
// Actions, as NYC World's (so its walker and cameras use it unchanged): walkable, free, kind, height,
//nearestWalkable, path, clear, collide, move, stamped, regionAt, close(id, a, b, halfWidth), open(id), closures,
//crossesClosure(a, b), restamp; and downtowns the grids loaded, downtownAt(x, z), load(id) (a promise).
//report: downtowns (loaded ids), cells, closures, lastPath.
import * as THREE from "three";
import { loadIndex, fetchTile, flatMaterial, heightfield } from "../data.js";
import { createWalkGrid, WALKER } from "../walkgrid.js";
import { CA_ROLES } from "../roles.js";

const NEAR = 3000; // metres: a downtown's network loads when the camera or the walker is this close to its box
const xz = p => (Array.isArray(p) ? [+p[0], +p[1]] : [+p.x, +p.z]);

// a closure barrier, made here by NYC World: a striped rail on two legs, 1.9 m long, its colours baked in
function barrierGeometry() {
  const parts = [];
  const box = (w, h, d, x, y, z, hex) => {
    const g = new THREE.BoxGeometry(w, h, d).translate(x, y, z).toNonIndexed();
    const c = new THREE.Color(hex), n = g.getAttribute("position").count;
    const col = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) col.set([c.r, c.g, c.b], i * 3);
    g.setAttribute("color", new THREE.BufferAttribute(col, 3));
    g.deleteAttribute("uv");
    parts.push(g);
  };
  for (const s of [-0.85, 0.85]) box(0.08, 1.0, 0.5, s, 0.5, 0, 0x3a3a3a);
  for (let i = 0; i < 6; i++) box(0.3, 0.22, 0.06, -0.75 + i * 0.3, 0.92, 0, i % 2 ? 0xf2f0ea : 0xe8622a);
  for (let i = 0; i < 6; i++) box(0.3, 0.16, 0.06, -0.75 + i * 0.3, 0.55, 0, i % 2 ? 0xe8622a : 0xf2f0ea);
  const out = new THREE.BufferGeometry();
  const pos = [], col = [];
  for (const g of parts) { pos.push(...g.getAttribute("position").array); col.push(...g.getAttribute("color").array); }
  out.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  out.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  return out;
}

export const walkLayer = {
  id: CA_ROLES.nav,
  needs: ["ground"],
  label: "walk network",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const list = index.walk?.downtowns || [];
    const grids = new Map(); // id -> { info, grid, box }
    const loading = new Map();
    let ready = false; // the closures and the stamping below exist once the first grid is in
    const groundH = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? 0;
    function load(id) {
      if (grids.has(id)) return Promise.resolve(grids.get(id));
      if (loading.has(id)) return loading.get(id);
      const info = list.find(d => d.id === id);
      if (!info) return Promise.resolve(null);
      const p = fetchTile(`walk/${info.file}`).then(t => {
        const r = t.header.sections.runs, at = heightfield(t).at;
        const grid = createWalkGrid({ runs: new Uint32Array(t.buf, r.offset, r.shape[0]), nx: info.nx, nz: info.nz,
          x0: info.x0, z0: info.z0, cell: info.cell, codes: info.codes, lift: info.lift, ground: at });
        const g = { info, grid, box: info.box };
        grids.set(id, g);
        loading.delete(id);
        if (ready) restamp(true);
        return g;
      }).catch(e => {
        console.warn(`walk: ${info.file} failed`, e);
        loading.delete(id);
        info.failed = true;
        return null;
      });
      loading.set(id, p);
      return p;
    }
    const near = (d, x, z) => Math.hypot(Math.max(d.box[0] - x, 0, x - d.box[2]), Math.max(d.box[1] - z, 0, z - d.box[3])) < NEAR;
    const gridAt = (x, z) => {
      for (const g of grids.values()) {
        const b = g.grid.bounds;
        if (x >= b.x0 && x < b.x1 && z >= b.z0 && z < b.z1) return g.grid;
      }
      return null;
    };
    // the walker's downtown first: where ?at= puts him, else San Francisco's
    const at = new URLSearchParams(location.search).get("at");
    const start = at ? at.split(",").map(Number) : null;
    const first = (start && list.find(d => near(d, start[0], start[1]))) || list[0];
    if (first) await load(first.id);

    // closures, drawn as barriers every 2 m along their line
    const closures = new Map();
    const barrier = barrierGeometry();
    const material = flatMaterial();
    const CAP = 400;
    const barriers = new THREE.InstancedMesh(barrier, material, CAP);
    barriers.name = "closures";
    barriers.count = 0;
    //(the blocker tasks, as NYC World's walk.js: the closures can be anywhere in the Bay Area, and the bounds
    //three.js takes from the first draw, with no barrier up yet, hid every barrier from the camera; never culled)
    barriers.frustumCulled = false;
    stage.scene.add(barriers);
    const height = (x, z) => { const g = gridAt(x, z); return g ? g.height(x, z) : groundH(x, z); };
    function drawClosures() {
      const m = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0);
      let n = 0;
      for (const c of closures.values()) {
        const [ax, az, bx, bz] = c.strip, L = Math.hypot(bx - ax, bz - az);
        const k = Math.max(1, Math.round(L / 2));
        q.setFromAxisAngle(up, -Math.atan2(bz - az, bx - ax));
        for (let i = 0; i < k && n < CAP; i++) {
          const t = (i + 0.5) / k, x = ax + (bx - ax) * t, z = az + (bz - az) * t;
          m.compose(new THREE.Vector3(x, height(x, z), z), q, new THREE.Vector3(L / k / 1.9, 1, 1));
          barriers.setMatrixAt(n++, m);
        }
      }
      barriers.count = n;
      barriers.instanceMatrix.needsUpdate = true;
    }
    const seen = { things: undefined, people: undefined, closures: -1, crowd: -1, grids: 0 };
    let version = 0;
    function restamp(force = false) {
      const things = layers?.get("things"), people = layers?.get(CA_ROLES.crowd);
      const crowd = people?.actions?.version?.() ?? -1;
      if (!force && things === seen.things && people === seen.people && seen.closures === version && seen.crowd === crowd
        && seen.grids === grids.size) return false;
      Object.assign(seen, { things, people, closures: version, crowd, grids: grids.size });
      const f = things?.actions?.footprints?.() || { discs: [], boxes: [] };
      const spots = people?.actions?.spots?.() || [];
      for (const g of grids.values()) {
        const b = g.grid.bounds, inB = p => p[0] >= b.x0 - 5 && p[0] < b.x1 + 5 && p[1] >= b.z0 - 5 && p[1] < b.z1 + 5;
        g.grid.stamp({ discs: [...f.discs, ...spots].filter(inB), boxes: f.boxes.filter(inB),
          strips: [...closures.values()].map(c => c.strip) });
      }
      return true;
    }
    ready = true;
    restamp(true);
    const out = { x: 0, z: 0, hit: false };
    const pair = (a, b) => { const g = gridAt(a[0], a[1]); return g && g === gridAt(b[0], b[1]) ? g : null; };
    return {
      actions: {
        walkable: (x, z) => !!gridAt(+x, +z)?.walkable(+x, +z),
        free: (x, z, r = WALKER) => !!gridAt(+x, +z)?.free(+x, +z, +r),
        kind: (x, z) => gridAt(+x, +z)?.kindAt(+x, +z) ?? "none",
        height: (x, z) => height(+x, +z),
        nearestWalkable: (x, z, r = WALKER, maxR = 60) => gridAt(+x, +z)?.nearestWalkable(+x, +z, +r, +maxR) ?? null,
        path(from, to) { const a = xz(from), b = xz(to), g = pair(a, b); return g ? g.path(a[0], a[1], b[0], b[1]) : null; },
        clear(from, to, r = WALKER) { const a = xz(from), b = xz(to), g = pair(a, b); return g ? g.clear(a[0], a[1], b[0], b[1], +r) : false; },
        collide(from, to, radius = WALKER) {
          const a = xz(from), b = xz(to), g = gridAt(a[0], a[1]);
          if (!g) return { x: a[0], z: a[1], hit: true };
          const r = g.collide(a[0], a[1], b[0], b[1], +radius, out);
          return { x: r.x, z: r.z, hit: r.hit };
        },
        move(fx, fz, tx, tz, r, into) {
          const g = gridAt(fx, fz);
          if (!g) { into.x = fx; into.z = fz; into.hit = true; return into; }
          return g.collide(fx, fz, tx, tz, r, into);
        },
        stamped: () => [...grids.values()].map(g => g.grid.stamps().ms).join(","),
        regionAt: (x, z) => { const g = gridAt(+x, +z); return g ? g.regionAt(+x, +z) : 0; },
        close(id, a, b, halfWidth = 0.6) {
          const [ax, az] = xz(a), [bx, bz] = xz(b);
          closures.set(String(id), { id: String(id), strip: [ax, az, bx, bz, +halfWidth] });
          version++; restamp(); drawClosures();
          return [...closures.keys()];
        },
        open(id) { closures.delete(String(id)); version++; restamp(); drawClosures(); return [...closures.keys()]; },
        closures: () => [...closures.values()].map(c => ({ id: c.id, strip: c.strip })),
        restamp: () => restamp(true),
        crossesClosure(a, b) {
          const [ax, az] = xz(a), [bx, bz] = xz(b);
          for (const c of closures.values()) {
            const [cx, cz, dx, dz, hw] = c.strip;
            const n = Math.max(2, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.25));
            for (let i = 0; i <= n; i++) {
              const x = ax + (bx - ax) * i / n, z = az + (bz - az) * i / n;
              const ux = dx - cx, uz = dz - cz, L2 = ux * ux + uz * uz || 1e-9;
              const t = Math.max(0, Math.min(1, ((x - cx) * ux + (z - cz) * uz) / L2));
              if (Math.hypot(x - cx - t * ux, z - cz - t * uz) <= hw + 0.3) return true;
            }
          }
          return false;
        },
        downtowns: () => [...grids.keys()],
        downtownAt: (x, z) => { for (const [id, g] of grids) { const b = g.grid.bounds; if (x >= b.x0 && x < b.x1 && z >= b.z0 && z < b.z1) return id; } return null; },
        load: id => load(id).then(g => !!g),
      },
      report: () => ({ downtowns: [...grids.keys()], available: list.map(d => d.id),
        cells: Object.fromEntries([...grids].map(([id, g]) => [id, g.grid.counts()])), closures: closures.size,
        lastPath: [...grids.values()].map(g => g.grid.lastPath()) }),
      update() {
        const c = stage.camera.position;
        const w = layers.get(CA_ROLES.walker)?.actions?.where?.();
        for (const d of list) {
          if (grids.has(d.id) || loading.has(d.id) || d.failed) continue;
          if (near(d, c.x, c.z) || (w && near(d, w.x, w.z))) load(d.id);
        }
        restamp();
      },
      dispose() { stage.scene.remove(barriers); barriers.dispose(); barrier.dispose(); material.dispose(); },
    };
  },
};
