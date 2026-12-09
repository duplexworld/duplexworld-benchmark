// stage 2, the real-walk layer: the walk network the walker moves on (src/real/walkgrid.js), from the build's
// raster of the map's pavements, crossings, plazas, the car-free plazas, parks and medians (public/real/walk.bin).
// It draws nothing but the closures: a real block, a row of striped barriers across the way, which only it stops.
//
//What stands on the pavement comes from the layers that are on (the street things' footprints, the road signs'
//new posts, real-signs footprints, the people's spots) and the closures; whenever one of those layers is switched on or off, or a closure is put up or taken
// down, the network is stamped again.
//
// Actions used by the OSM walker and cameras: walkable,
// free, kind, height, nearestWalkable, path, clear, collide, move, stamped; and regionAt(x, z) (two points share a
// region when one can walk between them), close(id, [ax, az], [bx, bz], halfWidth = 0.6) a closure, open(id),
//closures, crossesClosure(a, b); zone the motion zone's ring, or null , inZone(x, z).
//report: cell, size, buildMs, stamps, cells (count per kind), regions, closures, lastPath.
import * as THREE from "three";
import { loadIndex, loadBin, loadGround, flatMaterial } from "../data.js";
import { segDist } from "../geom.js";
import { createWalkGrid, WALKER } from "../walkgrid.js";
import { zoneOf } from "../zone.js";

const xz = p => (Array.isArray(p) ? [+p[0], +p[1]] : [+p.x, +p.z]);

// a closure barrier, made here: a striped rail on two legs, 1.9 m long, its colours baked in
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
  const pos = [], col = [], nrm = [];
  for (const g of parts) { pos.push(...g.getAttribute("position").array); col.push(...g.getAttribute("color").array); nrm.push(...g.getAttribute("normal").array); }
  out.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  out.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  // light baked in: tops and the sun's side brighter
  const c = out.getAttribute("color");
  for (let i = 0; i < c.count; i++) {
    const f = 0.72 + 0.28 * Math.max(0, nrm[i * 3 + 1]) + 0.12 * Math.max(0, -nrm[i * 3]);
    c.setXYZ(i, c.getX(i) * f, c.getY(i) * f, c.getZ(i) * f);
  }
  return out;
}


//an end gate across the closed pavement at each end of a closure, so the closure reads as a barrier from 50 m
//. The row of rails runs along the pavement, so seen end-on from far it is a thin sliver; the gate
// stands across the way: two 2.6 m posts, an orange and white banner 1 m tall between them (about 5.6 m wide) and an amber lamp on each post.
// Its local x runs across the pavement and is one unit wide (the instance is scaled to the closure's width).
function gateGeometry() {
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
  const OR = 0xff6a00, WH = 0xf6f3ec;
  for (const s of [-0.5, 0.5]) {
    for (let i = 0; i < 6; i++) box(0.03, 0.43, 0.12, s, 0.215 + i * 0.43, 0, i % 2 ? WH : OR);
    box(0.03, 0.22, 0.2, s, 2.7, 0, 0xffc21a);   // the amber lamp
  }
  const N = 14;
  for (let i = 0; i < N; i++) box(0.94 / N, 1.0, 0.08, -0.47 + (i + 0.5) * 0.94 / N, 1.9, 0, i % 2 ? WH : OR);   // the banner, 1.4 m to 2.4 m
  for (let i = 0; i < N; i++) box(0.94 / N, 0.2, 0.08, -0.47 + (i + 0.5) * 0.94 / N, 0.6, 0, i % 2 ? OR : WH);   // the low rail
  const out = new THREE.BufferGeometry();
  const pos = [], col = [], nrm = [];
  for (const g of parts) { pos.push(...g.getAttribute("position").array); col.push(...g.getAttribute("color").array); nrm.push(...g.getAttribute("normal").array); }
  out.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  out.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  const c = out.getAttribute("color");
  for (let i = 0; i < c.count; i++) {
    const f = 0.82 + 0.18 * Math.max(0, nrm[i * 3 + 1]) + 0.08 * Math.max(0, -nrm[i * 3]);
    c.setXYZ(i, Math.min(1, c.getX(i) * f), Math.min(1, c.getY(i) * f), Math.min(1, c.getZ(i) * f));
  }
  return out;
}

export const realWalkLayer = {
  id: "real-walk",
  needs: ["real-ground"],
  label: "walk network",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const w = index.walk;
    const [buf, ground] = await Promise.all([loadBin(w.file), loadGround()]);
    //on a fenced map nobody walks outside the motion zone: its outside is stamped blocked
    const zone = zoneOf(index);
    const grid = createWalkGrid({ runs: new Uint32Array(buf), nx: w.nx, nz: w.nz, x0: w.x0, z0: w.z0, cell: w.cell,
      codes: w.codes, lift: w.lift, ground: ground.at });

    // closures, drawn as barriers every 2 m along their line
    const closures = new Map();
    const barrier = barrierGeometry();
    const material = flatMaterial();
    const CAP = 400;
    const barriers = new THREE.InstancedMesh(barrier, material, CAP);
    barriers.name = "real-closures";
    barriers.count = 0;
    // (the closures can be anywhere in Midtown: bounds taken from the first ones would hide the rest from the camera)
    barriers.frustumCulled = false;
    stage.scene.add(barriers);
    //the end gates (two a closure)
    const gate = gateGeometry();
    const gates = new THREE.InstancedMesh(gate, material, 64);
    gates.name = "real-closure-gates";
    gates.count = 0;
    gates.frustumCulled = false;
    stage.scene.add(gates);
    function drawClosures() {
      const m = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0);
      let n = 0, ng = 0;
      for (const c of closures.values()) {
        const [ax, az, bx, bz, hw] = c.strip, L = Math.hypot(bx - ax, bz - az);
        //a gate across the pavement at each end, 0.4 m outside the span
        const gq = new THREE.Quaternion().setFromAxisAngle(up, -Math.atan2(bz - az, bx - ax) - Math.PI / 2);
        const ux = (bx - ax) / (L || 1), uz = (bz - az) / (L || 1);
        for (const [ex, ez, sg] of [[ax, az, -1], [bx, bz, 1]]) {
          if (ng >= 64) break;
          const x = ex + ux * sg * 0.4, z = ez + uz * sg * 0.4;
          m.compose(new THREE.Vector3(x, grid.height(x, z), z), gq, new THREE.Vector3(Math.max(2.4, 2 * hw), 1, 1));
          gates.setMatrixAt(ng++, m);
        }
        const k = Math.max(1, Math.round(L / 2));
        q.setFromAxisAngle(up, -Math.atan2(bz - az, bx - ax));
        for (let i = 0; i < k && n < CAP; i++) {
          const t = (i + 0.5) / k, x = ax + (bx - ax) * t, z = az + (bz - az) * t;
          m.compose(new THREE.Vector3(x, grid.height(x, z), z), q, new THREE.Vector3(L / k / 1.9, 1, 1));
          barriers.setMatrixAt(n++, m);
        }
      }
      barriers.count = n;
      barriers.instanceMatrix.needsUpdate = true;
      gates.count = ng;
      gates.instanceMatrix.needsUpdate = true;
    }

    const seen = { things: undefined, signs: undefined, people: undefined, closures: -1, crowd: -1 };
    let version = 0, cells = null;
    function restamp(force = false) {
      const things = layers?.get("real-things"), people = layers?.get("real-people"), signs = layers?.get("real-signs");
      const crowd = people?.actions?.version?.() ?? -1;
      if (!force && things === seen.things && signs === seen.signs && people === seen.people && seen.closures === version && seen.crowd === crowd) return false;
      Object.assign(seen, { things, signs, people, closures: version, crowd });
      const f0 = things?.actions?.footprints?.() || { discs: [], boxes: [] };
      const f = { discs: [...f0.discs, ...(signs?.actions?.footprints?.()?.discs || [])], boxes: f0.boxes };
      const spots = people?.actions?.spots?.() || [];
      grid.stamp({ discs: [...f.discs, ...spots], boxes: f.boxes, strips: [...closures.values()].map(c => c.strip), zone });
      cells = grid.counts();
      return true;
    }
    restamp(true);

    const out = { x: 0, z: 0, hit: false };
    return {
      actions: {
        walkable: (x, z) => grid.walkable(+x, +z),
        free: (x, z, r = WALKER) => grid.free(+x, +z, +r),
        kind: (x, z) => grid.kindAt(+x, +z),
        baseKind: (x, z) => grid.baseKind(+x, +z), // (the raster's kind before any stamp: the road signs plan on it)
        height: (x, z) => grid.height(+x, +z),
        nearestWalkable: (x, z, r = WALKER, maxR = 60) => grid.nearestWalkable(+x, +z, +r, +maxR),
        path(from, to) { const [fx, fz] = xz(from), [tx, tz] = xz(to); return grid.path(fx, fz, tx, tz); },
        clear(from, to, r = WALKER) { const [fx, fz] = xz(from), [tx, tz] = xz(to); return grid.clear(fx, fz, tx, tz, +r); },
        collide(from, to, radius = WALKER) {
          const [fx, fz] = xz(from), [tx, tz] = xz(to);
          const r = grid.collide(fx, fz, tx, tz, +radius, out);
          return { x: r.x, z: r.z, hit: r.hit };
        },
        move: (fx, fz, tx, tz, r, into) => grid.collide(fx, fz, tx, tz, r, into),
        stamped: () => grid.stamps(),
        zone: () => (zone ? zone.ring : null),
        inZone: (x, z) => (zone ? zone.contains(+x, +z) : true),
        regionAt: (x, z) => grid.regionAt(+x, +z),
        // a real block: a closure across the way from a to b, halfWidth either side of the line
        close(id, a, b, halfWidth = 0.6) {
          const [ax, az] = xz(a), [bx, bz] = xz(b);
          closures.set(String(id), { id: String(id), strip: [ax, az, bx, bz, +halfWidth] });
          version++; restamp(); drawClosures();
          return [...closures.keys()];
        },
        open(id) { closures.delete(String(id)); version++; restamp(); drawClosures(); return [...closures.keys()]; },
        closures: () => [...closures.values()].map(c => ({ id: c.id, strip: c.strip })),
        restamp: () => restamp(true),
        // does the straight line from a to b cross a closure (its strip, half a metre either side)?
        crossesClosure(a, b) {
          const [ax, az] = xz(a), [bx, bz] = xz(b);
          for (const c of closures.values()) {
            const [cx, cz, dx, dz, hw] = c.strip;
            const n = Math.max(2, Math.ceil(Math.hypot(bx - ax, bz - az) / 0.25));
            for (let i = 0; i <= n; i++) {
              const x = ax + (bx - ax) * i / n, z = az + (bz - az) * i / n;
              if (segDist([x, z], [cx, cz], [dx, dz]) <= hw + 0.3) return true;
            }
          }
          return false;
        },
      },
      report: () => ({ cell: grid.cell, size: grid.size, buildMs: grid.buildMs, stamps: grid.stamps(), cells,
        regions: grid.regions(), closures: closures.size, barriers: barriers.count, lastPath: grid.lastPath() }),
      update() { restamp(); },
      dispose() { stage.scene.remove(barriers); stage.scene.remove(gates); gates.dispose(); gate.dispose(); barriers.dispose(); barrier.dispose(); material.dispose(); },
    };
  },
};
