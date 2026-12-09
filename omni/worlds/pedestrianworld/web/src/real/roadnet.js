// the real Midtown's road network as today's traffic engine (src/traffic/sim.js) drives it: the build's
// network.json (src/city3d/network.py: a link per direction of travel with its lanes, junctions, turns, stop lines,
// crossings, signal groups and bus stops, from the frozen 2D map) turned into the engine's edges, with the geometry and
// rules a graph of real links needs and the grid did not (a polyline per link, zebras as polygons, the approaches of
// each junction). No three.js here.
//
//const net = realRoadNetwork(doc); // doc: network.json
//net.edges, net.nodes, net.zebras // the engine's edges; junctions; zebra slots (slot 0 is "none")
//net.setHour(h) // which bus lanes are buses only at this hour of the day
//net.close(strips) -> closed link ids // closures ([ax, az, bx, bz, half width]): links they cross are closed
//net.linkAt(x, z, r?) // the link and lane nearest a point (the hover card), or null
//net.zebraAt(x, z, over?) // the zebra slot under a point, or 0
//net.zebrasAt(x, z, over?) // every zebra slot there (two meet at a corner)
//
// Offsets across a link are metres to the right of its travel, kerb-side lane first, as the engine's.
import { SIM_DAY } from "./signals.js";

// a point and the heading of a polyline link at s (metres along it), `lat` metres to its right; s past either end
// runs on along the end's own direction
function segmentAt(e, s) {
  const c = e.cum, n = c.length - 1;
  if (s <= 0) return 0;
  if (s >= c[n]) return n - 1;
  let a = 0, b = n - 1;
  while (a < b) { const m = (a + b + 1) >> 1; if (c[m] <= s) a = m; else b = m - 1; }
  return a;
}
export function linkPointInto(out, e, s, lat) {
  const k = segmentAt(e, s), t0 = e.cum[k], len = e.cum[k + 1] - t0 || 1e-9;
  const t = (s - t0) / len, u = Math.min(1, Math.max(0, t));
  const ux = e.ux[k], uz = e.uz[k];
  // the offset's direction blends the two corners' mitre normals, so a lane bends smoothly round a vertex
  const nx = e.nx[k] * (1 - u) + e.nx[k + 1] * u, nz = e.nz[k] * (1 - u) + e.nz[k + 1] * u;
  out[0] = e.px[k] + ux * (s - t0) + nx * lat;
  out[1] = e.pz[k] + uz * (s - t0) + nz * lat;
  return out;
}
export function linkDirInto(out, e, s) {
  const k = segmentAt(e, s);
  out[0] = e.ux[k]; out[1] = e.uz[k];
  return out;
}

// the turn's control point: where the line in along the link meets the line out along the next, or halfway
function turnControl(e, f, p0, p2) {
  const ax = e.dx, az = e.dz, bx = f.sdx, bz = f.sdz;
  const den = ax * bz - az * bx;
  if (Math.abs(den) < 0.25) return [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
  const t = ((p2[0] - p0[0]) * bz - (p2[1] - p0[1]) * bx) / den;
  const d = Math.hypot(p2[0] - p0[0], p2[1] - p0[1]);
  if (t < 0 || t > d * 1.2) return [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
  // and only where the curve then leaves along this link and joins along the next (never past the next link's
  // start, which would make it loop back)
  const cx = p0[0] + ax * t, cz = p0[1] + az * t;
  if ((p2[0] - cx) * bx + (p2[1] - cz) * bz < 0) return [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
  return [cx, cz];
}

// does a body (centre, heading, half length and width, grown by m) touch a convex ring? (separating axes)
function touchesRing(ring, cx, cz, fx, fz, hl, hw, m) {
  hl += m; hw += m;
  const axes = [[fx, fz, hl], [-fz, fx, hw]];
  for (const [ax, az, h] of axes) {
    let lo = Infinity, hi = -Infinity;
    for (const [x, z] of ring) { const p = (x - cx) * ax + (z - cz) * az; if (p < lo) lo = p; if (p > hi) hi = p; }
    if (hi <= -h || lo >= h) return false;
  }
  // the ring's own edges as axes
  for (let i = 0; i < ring.length; i++) {
    const [x0, z0] = ring[i], [x1, z1] = ring[(i + 1) % ring.length];
    let ax = -(z1 - z0), az = x1 - x0;
    const n = Math.hypot(ax, az) || 1; ax /= n; az /= n;
    let lo = Infinity, hi = -Infinity;
    for (const [x, z] of ring) { const p = (x - cx) * ax + (z - cz) * az; if (p < lo) lo = p; if (p > hi) hi = p; }
    const r = Math.abs(fx * ax + fz * az) * hl + Math.abs(-fz * ax + fx * az) * hw;
    if (hi <= -r || lo >= r) return false;
  }
  return true;
}

export function insideRing(ring, x, z) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, zi] = ring[i], [xj, zj] = ring[j];
    if ((zi > z) !== (zj > z) && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) inside = !inside;
  }
  return inside;
}

function segDist2(px, pz, ax, az, bx, bz) {
  const dx = bx - ax, dz = bz - az, L2 = dx * dx + dz * dz || 1e-9;
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (pz - az) * dz) / L2));
  const qx = ax + dx * t - px, qz = az + dz * t - pz;
  return qx * qx + qz * qz;
}
function segmentsCross(a, b, c, d) {
  const o = (p, q, r) => Math.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]));
  return o(a, b, c) !== o(a, b, d) && o(c, d, a) !== o(c, d, b);
}

export function realRoadNetwork(doc) {
  const nodes = doc.nodes;
  const edges = doc.links.map(L => {
    const px = L.pts.map(p => p[0]), pz = L.pts.map(p => p[1]);
    const n = px.length, cum = [0], ux = [], uz = [];
    for (let k = 0; k < n - 1; k++) {
      const dx = px[k + 1] - px[k], dz = pz[k + 1] - pz[k], d = Math.hypot(dx, dz) || 1e-6;
      cum.push(cum[k] + d); ux.push(dx / d); uz.push(dz / d);
    }
    // each corner's offset direction: the right of travel, the two segments' rights averaged
    const nx = [], nz = [];
    for (let k = 0; k < n; k++) {
      const a = Math.max(0, k - 1), b = Math.min(n - 2, k);
      let rx = -(uz[a] + uz[b]) / 2, rz = (ux[a] + ux[b]) / 2;
      const m = Math.hypot(rx, rz) || 1;
      const cosHalf = Math.max(0.5, m); // a mitre: longer at a sharper corner, so a lane keeps its width
      rx /= m * cosHalf; rz /= m * cosHalf;
      nx.push(rx); nz.push(rz);
    }
    const busLane = L.lanes.findIndex(q => q.use === "bus");
    return {
      id: `L${L.index}`, index: L.index, seg: L.pieces.join("+"), pieces: L.pieces, name: L.name, road: L.road,
      from: L.from, to: L.to, axis: L.group || L.road, role: L.role || "", twoWay: !!L.two_way, avenue: L.role === "avenue",
      ax: px[0], az: pz[0], bx: px[n - 1], bz: pz[n - 1],
      // the headings at its two ends, its own last and first segments', so a turn leaves and joins it without a kink
      dx: ux[n - 2], dz: uz[n - 2], sdx: ux[0], sdz: uz[0], len: L.len,
      sIn: L.sIn, sOut: L.sOut, sStop: L.sStop, sPast: L.zOut[1] + 0.3, zIn0: L.zIn[0], zIn1: L.zIn[1],
      outGap: Math.max(0, L.zOut[0] - L.sIn),
      lanes: L.lanes.map(q => q.lat), laneUse: L.lanes.map(q => q.use), laneHours: L.lanes.map(q => q.hours || null),
      laneWidth: L.lanes.map(q => q.width), laneTurns: L.turns || null,
      busOnly: busLane >= 0 ? new Uint8Array(L.lanes.length) : null, busLane: busLane >= 0 ? busLane : undefined,
      moves: [], busStop: null, busStops: L.busStops ? L.busStops.map(q => ({ id: q.id, along: q.along })) : null, busRoute: !!L.busRoute,
      cwIn: L.cwIn, cwOut: L.cwOut, stopSign: !!L.stopSign, giveWay: !!L.giveWay, priority: !!L.priority, yieldFrom: null,
      exit: !!L.exit, lift: L.lift, level: L.level, trafdir: L.trafdir, closed: false, blockAt: null,
      px, pz, cum, ux, uz, nx, nz,
    };
  });
  for (const e of edges) e.moves = doc.links[e.index].moves.map(m => ({ to: edges[m.to], type: m.type }));
  // a roundabout's entries give way to the circle's own links into the same junction
  for (const e of edges) if (e.giveWay) e.yieldFrom = edges.filter(g => g.to === e.to && !g.giveWay && g !== e);
  const byId = new Map(edges.map(e => [e.id, e]));
  // zebra slots: 0 is "none" (a link end with no crossing); each crossing's convex rings (one a part)
  const zebras = [null];
  for (const z of doc.zebras) zebras[z.slot] = z;
  const legsOf = new Map(nodes.map(n => [n.id, n.zebras]));
  const axes = new Map(nodes.map(n => [n.id, n.groups.map(g => g.key)]));

  // which zebra lies under a point: a grid of 20 m cells over the zebras' boxes
  const CELL = 20, cells = new Map();
  const cellKey = (i, k) => i * 100003 + k;
  for (const z of doc.zebras) {
    const all = z.rings.flat(), xs = all.map(p => p[0]), zs = all.map(p => p[1]);
    z.box = [Math.min(...xs), Math.min(...zs), Math.max(...xs), Math.max(...zs)];
    for (let i = Math.floor(z.box[0] / CELL); i <= Math.floor(z.box[2] / CELL); i++) {
      for (let k = Math.floor(z.box[1] / CELL); k <= Math.floor(z.box[3] / CELL); k++) {
        const key = cellKey(i, k);
        if (!cells.has(key)) cells.set(key, []);
        cells.get(key).push(z);
      }
    }
  }
  // every zebra slot within `over` of (x, z) (where two crossings' grown edges meet at a corner, both)
  function zebrasAt(x, z, over = 0) {
    const out = [];
    const list = cells.get(cellKey(Math.floor(x / CELL), Math.floor(z / CELL)));
    for (const zb of list || []) {
      if (x < zb.box[0] - over || x > zb.box[2] + over || z < zb.box[1] - over || z > zb.box[3] + over) continue;
      if (zb.rings.some(ring => insideRing(ring, x, z) || ring.some((pt, i) => {
        const q = ring[(i + 1) % ring.length];
        return segDist2(x, z, pt[0], pt[1], q[0], q[1]) <= over * over;
      }))) out.push(zb.slot);
    }
    return out;
  }
  function zebraAt(x, z, over = 0) {
    const list = cells.get(cellKey(Math.floor(x / CELL), Math.floor(z / CELL)));
    if (!list) return 0;
    for (const zb of list) {
      if (x < zb.box[0] - over || x > zb.box[2] + over || z < zb.box[1] - over || z > zb.box[3] + over) continue;
      for (const ring of zb.rings) {
        if (insideRing(ring, x, z)) return zb.slot;
        if (over > 0) {
          for (let i = 0; i < ring.length; i++) {
            const [ax, az] = ring[i], [bx, bz] = ring[(i + 1) % ring.length];
            if (segDist2(x, z, ax, az, bx, bz) <= over * over) return zb.slot;
          }
        }
      }
    }
    return 0;
  }

  function setHour(h) {
    for (const e of edges) {
      if (!e.busOnly) continue;
      for (let l = 0; l < e.lanes.length; l++) {
        const hours = e.laneHours[l];
        e.busOnly[l] = e.laneUse[l] === "bus" && (!hours || hours.some(([a, b]) => h >= a && h < b)) ? 1 : 0;
      }
    }
  }
  setHour(SIM_DAY.startHour);

  // closures across links: a link is closed when a strip crosses one of its lanes (a closure across a pavement or a
  // crossing beside it leaves it open), and blocked (blockAt) just before the first place it does
  function close(strips) {
    const out = [], a = [0, 0], b = [0, 0];
    for (const e of edges) {
      e.closed = false; e.blockAt = null;
      for (const [ax, az, bx, bz, hw] of strips) {
        for (let k = 0; k < e.px.length - 1; k++) {
          for (const lat of e.lanes) {
            linkPointInto(a, e, e.cum[k], lat); linkPointInto(b, e, e.cum[k + 1], lat);
            if (!segmentsCross(a, b, [ax, az], [bx, bz])) continue;
            // where along the lane: the crossing point, from the two ends' distances to the closure's line
            const nx = -(bz - az), nz = bx - ax, da = (a[0] - ax) * nx + (a[1] - az) * nz, db = (b[0] - ax) * nx + (b[1] - az) * nz;
            const s = e.cum[k] + (e.cum[k + 1] - e.cum[k]) * (da / (da - db || 1e-9));
            const block = Math.max(0, s - hw - 1);
            if (e.blockAt === null || block < e.blockAt) e.blockAt = block;
            e.closed = true;
          }
        }
      }
    }
    // a link whose every way on is closed leads only to the block: closed too (no block of its own), so cars route
    // round it from further back, as drivers turn off before a closed street
    for (let changed = true; changed;) {
      changed = false;
      for (const e of edges) {
        if (e.closed || e.exit || !e.moves.length || !e.moves.every(m => m.to.closed)) continue;
        e.closed = true; changed = true;
      }
    }
    for (const e of edges) if (e.closed) out.push(e.id);
    return out;
  }

  const lp = [0, 0];
  function linkAt(x, z, r = 6) {
    let best = null, bestD = r * r;
    for (const e of edges) {
      for (let k = 0; k < e.px.length - 1; k++) {
        const d = segDist2(x, z, e.px[k], e.pz[k], e.px[k + 1], e.pz[k + 1]);
        if (d < bestD + 100) {
          const s = e.cum[k] + Math.max(0, Math.min(e.cum[k + 1] - e.cum[k], (x - e.px[k]) * e.ux[k] + (z - e.pz[k]) * e.uz[k]));
          for (let l = 0; l < e.lanes.length; l++) {
            linkPointInto(lp, e, s, e.lanes[l]);
            const dl = (lp[0] - x) ** 2 + (lp[1] - z) ** 2;
            if (dl < bestD) { bestD = dl; best = { edge: e, lane: l, s }; }
          }
        }
      }
    }
    return best;
  }

  return {
    edges, byId, nodes, zebras, linkAt, zebraAt, zebrasAt, setHour, close, doc, uptown: doc.uptown,
    nodeIndex: new Map(nodes.map((n, i) => [n.id, i])),
    pointInto: linkPointInto, dirInto: linkDirInto, turnControl,
    legs: node => legsOf.get(node) || [],
    touches: (cw, x, z, fx, fz, hl, hw, m) => {
      const zb = zebras[cw];
      if (!zb) return false;
      if (x + hl + hw + m < zb.box[0] || x - hl - hw - m > zb.box[2] || z + hl + hw + m < zb.box[1] || z - hl - hw - m > zb.box[3]) return false;
      for (const ring of zb.rings) if (touchesRing(ring, x, z, fx, fz, hl, hw, m)) return true;
      return false;
    },
    axesAt: node => axes.get(node) || [],
    rules: { ownExits: true, clearBox: true, laneGhosts: true, crossLanes: true, guard: true, claimAhead: true, followTurns: true, throughShort: true, oneIntoLane: true, pathClear: true, crossTurns: true, safeChange: true, unjam: true },
    slots: zebras.length,
    total: edges.reduce((t, e) => t + Math.max(0, e.sStop - e.sIn) * e.lanes.length, 0),
  };
}
