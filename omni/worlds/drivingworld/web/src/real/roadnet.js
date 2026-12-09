// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/roadnet.js; adapted for California (below).
// The Bay Area's road network as the traffic engine (src/traffic/sim.js) drives it: the build's network blocks
// (src/city3d/network.py, data/network/<i>_<k>.json: a link per direction of travel with its lanes, speed and heights,
// junctions, turns, stop lines, crossings, signal groups and merges, from the frozen 2D map) turned into the engine's
// edges, with the geometry and rules a graph of real links needs (a polyline per link, zebras as polygons, the
// approaches of each junction). No three.js here.
//
// NYC World's network is one file for a corridor; California's is a region, so it comes in 2048 m blocks and the
// traffic drives a moving window of them (C06):
//
//const roads = createRoadBlocks; // the blocks loaded, each link's edge made once (the same object in
//roads.add(key, doc); roads.drop(key); // every window it is in), dropped with the last block that holds it
//const net = roads.window(keys); // the engine's network over those blocks: edges (their moves only to
//// links in the window; a link with nowhere to go on in it is the
//// window's edge, where cars leave), nodes, zebras
//net.close(strips) -> closed link ids // closures ([ax, az, bx, bz, half width]): links they cross are closed
//net.linkAt(x, z, r?) // the link and lane nearest a point (the hover card), or null
//net.zebraAt(x, z, over?), net.zebrasAt(x, z, over?) // the zebra slot (slots) under a point
//net.levelAt(e, s) // a link's height (m) at s: telling a deck from the road under it
//liftAt(e, s) // its lift over the ground to draw at, or null: drawn at levelAt
//
// Offsets across a link are metres to the right of its travel, kerb-side lane first, as the engine's. NYC World's
// bus lanes and their hours are not here (California's moving traffic has no buses).
export const MPH = 0.44704;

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
// C08: where a link's lanes are offset near one of its ends (the build's vee_tapers: two links of opposite ways meeting
// in a narrow V, src/city3d/network.py; [metres right of travel, how far from that end it holds, over how many metres
// beyond it comes in]), the offset at s, and how fast it changes along the link (for the heading)
const smooth = w => w * w * (3 - 2 * w);
const shiftW = (q, t) => (t <= q[1] ? 1 : t >= q[1] + q[2] ? 0 : smooth(1 - (t - q[1]) / q[2]));
const shiftG = (q, t) => { const u = 1 - (t - q[1]) / q[2]; return t <= q[1] || u <= 0 ? 0 : q[0] * 6 * u * (1 - u) / q[2]; };
export function shiftAt(e, s) {
  return (e.shift0 ? e.shift0[0] * shiftW(e.shift0, s) : 0) + (e.shift1 ? e.shift1[0] * shiftW(e.shift1, e.len - s) : 0);
}
function shiftSlope(e, s) {
  return (e.shift0 ? -shiftG(e.shift0, s) : 0) + (e.shift1 ? shiftG(e.shift1, e.len - s) : 0);
}
// (a heading turned by a lane's offset growing along the link: toward its right as the offset grows)
function slanted(out, e, s) {
  const g = shiftSlope(e, s);
  if (g === 0) return out;
  const x = out[0] - out[1] * g, z = out[1] + out[0] * g, n = Math.hypot(x, z);
  out[0] = x / n; out[1] = z / n;
  return out;
}
export function linkPointInto(out, e, s, lat) {
  if (e.shift0 || e.shift1) lat += shiftAt(e, s);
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
  return e.shift0 || e.shift1 ? slanted(out, e, s) : out;
}
// C07: a link's heading at s that turns smoothly round each vertex (over up to TURN_BLEND metres either side of it,
// never more than 45 percent of the segments there), where linkDirInto's jumps from one segment's heading to the
// next: a body standing just past a bend no longer swings round all at once when it moves on (the engine's
// rules.smoothHeading)
const TURN_BLEND = 3;
export function linkHeadingInto(out, e, s) {
  const k = segmentAt(e, s), n = e.cum.length - 1;
  let ax = e.ux[k], az = e.uz[k], bx = ax, bz = az, t = 0;
  const a = e.cum[k], b = e.cum[k + 1];
  if (k > 0) {
    const r = Math.min(TURN_BLEND, 0.45 * (b - a), 0.45 * (a - e.cum[k - 1]));
    if (s < a + r) { bx = ax; bz = az; ax = e.ux[k - 1]; az = e.uz[k - 1]; t = 0.5 + 0.5 * (s - a) / r; }
  }
  if (t === 0 && k < n - 1) {
    const r = Math.min(TURN_BLEND, 0.45 * (b - a), 0.45 * (e.cum[k + 2] - b));
    if (s > b - r) { bx = e.ux[k + 1]; bz = e.uz[k + 1]; t = 0.5 * (s - (b - r)) / r; }
  }
  if (t > 0) {
    t = Math.min(1, Math.max(0, t));
    const w = t * t * (3 - 2 * t), x = ax * (1 - w) + bx * w, z = az * (1 - w) + bz * w, m = Math.hypot(x, z) || 1;
    out[0] = x / m; out[1] = z / m;
  } else { out[0] = ax; out[1] = az; }
  return e.shift0 || e.shift1 ? slanted(out, e, s) : out;
}
// C06: a link's height (m) at s, from the build's heights at its points (the level solver's, C04 and C05)
export function levelAt(e, s) {
  const k = segmentAt(e, s), t0 = e.cum[k], len = e.cum[k + 1] - t0 || 1e-9;
  const u = Math.min(1, Math.max(0, (s - t0) / len));
  return e.y[k] * (1 - u) + e.y[k + 1] * u;
}
// C06: a link's lift over the ground at s, as the tiles draw it (a road the solver lifted), or null where the link
// is drawn at its height itself (a bridge, a tunnel, a pinned deck: src/city3d/block.py road_heights)
export function liftAt(e, s) {
  if (!e.dy) return 0;
  const k = segmentAt(e, s), t0 = e.cum[k], len = e.cum[k + 1] - t0 || 1e-9;
  if (Number.isNaN(e.dy[k]) || Number.isNaN(e.dy[k + 1])) return null; // (point by point: a deck's own stretch)
  const u = Math.min(1, Math.max(0, (s - t0) / len));
  return e.dy[k] * (1 - u) + e.dy[k + 1] * u;
}

// the turn's control point: where the line in along the link meets the line out along the next, or halfway
function turnControl(e, f, p0, p2) {
  const ax = e.dx, az = e.dz, bx = f.sdx, bz = f.sdz;
  const den = ax * bz - az * bx;
  if (Math.abs(den) < 0.25) return [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
  const t = ((p2[0] - p0[0]) * bz - (p2[1] - p0[1]) * bx) / den;
  const d = Math.hypot(p2[0] - p0[0], p2[1] - p0[1]);
  if (t < 0 || t > d * 1.2) return [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
  return [p0[0] + ax * t, p0[1] + az * t];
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

// one link of the build as the engine's edge (NYC World's; its bus fields left empty, California has no buses; C06: its
// speed, its bends' speed and its heights)
export function makeEdge(L) {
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
  const dy = L.dy ? Float32Array.from(L.dy, v => (v == null ? NaN : v)) : null;
  const lanes = L.lanes.map(q => q.lat);
  return {
    // C08: the lanes' offset near its start and its end ([metres right of travel, metres it holds, metres it comes in
    // over], the build's vee_tapers), or null
    shift0: L.shiftStart || null, shift1: L.shiftEnd || null,
    // C08: where it crosses another link with no junction between them, on one level ([metres along, the other's index,
    // metres along that one, 1 if this one gives way]; the build's blind_crossings), or null
    cross: L.cross || null,
    // C11: where its lanes end, each lane's s (Infinity where it does not: the build's lane_tapers, a lane drop), and the
    // stretch before that end its cars move over in, metres
    laneEnd: L.taper ? Float64Array.from(L.lanes, (_q, i) => (L.taper.lanes.includes(i) ? L.taper.end : Infinity)) : null,
    taperLen: L.taper ? L.taper.len : 0,
    // C08: one of two drawings of one street side by side (the build's drop_doubles): no traffic is led into it, and
    // nobody is spawned on it
    double: !!L.double,
    id: `L${L.index}`, index: -1, gid: L.index, name: L.name, road: L.road, cls: L.cls,
    from: L.from, to: L.to, axis: L.group || L.road, role: L.role || "", twoWay: !!L.two_way, avenue: false,
    ax: px[0], az: pz[0], bx: px[n - 1], bz: pz[n - 1],
    // the headings at its two ends, its own last and first segments', so a turn leaves and joins it without a kink
    dx: ux[n - 2], dz: uz[n - 2], sdx: ux[0], sdz: uz[0], len: cum[n - 1],
    sIn: L.sIn, sOut: L.sOut, sStop: L.sStop, sPast: L.zOut[1] + 0.3, zIn0: L.zIn[0], zIn1: L.zIn[1],
    outGap: Math.max(0, L.zOut[0] - L.sIn),
    lanes, laneUse: L.lanes.map(q => q.use), laneWidth: L.lanes.map(q => q.width),
    laneTurns: L.turns || null, busOnly: null, busLane: undefined,
    moves: [], busStop: null, busStops: null, busRoute: false, out: L.moves,
    cwIn: L.cwIn, cwOut: L.cwOut, stopSign: !!L.stopSign, giveWay: !!L.giveWay, priority: !!L.priority, yieldFrom: null,
    exit: !!L.exit, closed: false, blockAt: null,
    vmax: L.mph * MPH, mph: L.mph, speedSource: L.speed, vcurve: L.curve ?? Infinity, bridge: L.bridge || null, deck: L.deck || null,
    tunnel: !!L.tunnel, seqs: L.seqs,
    y: Float32Array.from(L.y), dy,
    px, pz, cum, ux, uz, nx, nz,
  };
}

// C07: where a giving-way link's cars wait clear of the through lanes, every lane of it: a body there (its front and
// 2 m behind it) stands at least MERGE_CLEAR from every through lane's line over that lane's last 150 m, so a car on
// the freeway passes a ramp's car waiting at its line without touching it. The build pulls the line back by the
// links' centre lines and carriageways (src/city3d/network.py clear_of); this checks each lane of both, as the engine
// drives them, and only ever pulls the line further back (at most MERGE_BACK, never before the link's start)
const MERGE_CLEAR = 2.9, MERGE_BACK = 90;
function clearLine(e) {
  const pts = [], p = [0, 0];
  for (const g of e.yieldFrom) for (const lat of g.lanes) {
    for (let sg = Math.max(0, g.len - 150); sg <= g.len; sg += 1) pts.push(linkPointInto([0, 0], g, sg, lat));
  }
  const clear = (s) => {
    for (const lat of e.lanes) for (const back of [0, 2]) {
      linkPointInto(p, e, s - back, lat);
      for (const q of pts) if ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 < MERGE_CLEAR * MERGE_CLEAR) return false;
    }
    return true;
  };
  // (from the build's own line each time: the through links a window holds can differ from one window to the next,
  // so the line is worked out again, from the same start, whenever they do; the same links give the same line)
  if (e.sStop0 === undefined) e.sStop0 = e.sStop;
  const lo = Math.max(e.sIn + 1, e.sStop0 - MERGE_BACK);
  let s = e.sStop0;
  while (s > lo && !clear(s)) s -= 0.5;
  e.clearLine = clearKey(e);
  e.sStop = Math.max(lo, s);
}
const clearKey = e => e.yieldFrom.map(g => g.gid).sort((a, b) => a - b).join(",");

// the blocks loaded and their links' edges (each made once)
export function createRoadBlocks() {
  const docs = new Map();  // block key -> its file
  const edges = new Map(); // link index -> edge
  const holders = new Map(); // link index -> how many loaded blocks hold it
  function add(key, doc) {
    if (docs.has(key)) return;
    docs.set(key, doc);
    for (const L of doc.links) {
      holders.set(L.index, (holders.get(L.index) || 0) + 1);
      if (!edges.has(L.index)) edges.set(L.index, makeEdge(L));
    }
  }
  function drop(key) {
    const doc = docs.get(key);
    if (!doc) return;
    docs.delete(key);
    for (const L of doc.links) {
      const n = (holders.get(L.index) || 1) - 1;
      if (n <= 0) { holders.delete(L.index); edges.delete(L.index); } else holders.set(L.index, n);
    }
  }
  return { add, drop, has: key => docs.has(key), keys: () => [...docs.keys()], window: keys => roadWindow(keys.map(k => docs.get(k)).filter(Boolean), edges),
    get links() { return edges.size; } };
}

const RULES = Object.freeze({ ownExits: true, clearBox: true, laneGhosts: true, crossLanes: true, guard: true, claimAhead: true,
  linkSpeeds: true, curveTurns: true, mergeGap: true, smoothHeading: true, safeLaneChange: true, resolvePairs: true, mergeClear: true, laneFallback: true, boxLedger: true, pathClear: true, parallelTurns: true,
  bodyHeights: true,
  // C08 : NYC World's N14 rules, adapted (src/traffic/sim.js says each)
  followBoth: true, followTurns: true, oneIntoLane: true, pathAhead: true, throughShort: true, turnSkip: true, unjam: true, boxOut: true, blindCross: true, zipper: true,
  throughLanes: true, spillBack: true, laneGiveUp: true, zebraPatience: true, noDoubles: true, personRoom: true,
  // C11 : the build's lanes onto a join and the lanes that end (src/traffic/sim.js)
  joinLanes: true, taper: true,
  //(src/traffic/sim.js): the driver's car makes a gap for the lane it wants (the follower there lets it in)
  egoLaneGap: true });

// (SAMPLE, off by default) extra moves to graft onto the net, by link gid -> [target gids]: the left turns across a
// road's own oncoming stream that make_moves drops, re-added near Kearny and Bush for the left-turn sample
// (scripts/build_leftturn_preview.py writes leftturns.json; the roadnet layer sets this on ?leftturns=1). null unless a
// sample has set it, so the live network is byte for byte unchanged and no run sees a different move.
let EXTRA_MOVES = null;
export function setExtraMoves(map) { EXTRA_MOVES = map && map.size ? map : null; }

// the engine's network over some blocks
export function roadWindow(docs, edgeOf) {
  const ids = new Set(), nodeRec = new Map(), zebraRec = new Map();
  for (const d of docs) {
    for (const L of d.links) ids.add(L.index);
    for (const n of d.nodes) nodeRec.set(n.id, n);
    for (const z of d.zebras) zebraRec.set(z.slot, z);
  }
  const edges = [...ids].sort((a, b) => a - b).map(i => edgeOf.get(i));
  edges.forEach((e, i) => { e.index = i; e.closed = false; e.blockAt = null; });
  const inWindow = new Map(edges.map(e => [e.gid, e]));
  // (C11: lane0, the lane beyond a straight move's lane 0 goes into, where the build says: a join, a lane drop)
  for (const e of edges) e.moves = e.out.filter(m => inWindow.has(m.to)).map(m => ({ to: inWindow.get(m.to), type: m.type, uturn: !!m.uturn, lane0: m.lane0 ?? null }));
  // (SAMPLE, off by default) graft on the left-turns-across-oncoming near Kearny and Bush; the car yields by the sim's
  // own path clearance (it never enters a space another vehicle holds or is committed to). Off unless setExtraMoves ran.
  if (EXTRA_MOVES) for (const e of edges) {
    const tos = EXTRA_MOVES.get(e.gid);
    if (!tos) continue;
    for (const toGid of tos) {
      if (inWindow.has(toGid) && !e.moves.some(m => m.to.gid === toGid)) {
        e.moves.push({ to: inWindow.get(toGid), type: "left", uturn: false, lane0: null, yieldOncoming: true });
      }
    }
  }
  // a merge's giving-way entries look out for the through road's links into the same junction (NYC World's roundabout)
  const into = new Map();
  for (const e of edges) { if (!into.has(e.to)) into.set(e.to, []); into.get(e.to).push(e); }
  for (const e of edges) e.yieldFrom = e.giveWay ? into.get(e.to).filter(g => !g.giveWay && g !== e) : null;
  for (const e of edges) {
    if (e.yieldFrom?.length) { if (e.clearLine !== clearKey(e)) clearLine(e); }
    else if (e.sStop0 !== undefined) { e.sStop = e.sStop0; e.clearLine = ""; } // (no through link in this window)
  }
  const byId = new Map(edges.map(e => [e.id, e]));
  const nodes = [...new Set(edges.flatMap(e => [e.from, e.to]))].sort((a, b) => a - b).map(id => nodeRec.get(id)).filter(Boolean);
  const nodeById = new Map(nodes.map(n => [n.id, n]));
  // zebra slots (global; 0 is "none"): each crossing's convex rings
  const zebras = [];
  for (const z of zebraRec.values()) zebras[z.slot] = z;
  const legsOf = new Map(nodes.map(n => [n.id, n.zebras]));
  const axes = new Map(nodes.map(n => [n.id, n.groups.map(g => g.key)]));

  // which zebra lies under a point: a grid of 20 m cells over the zebras' boxes
  const CELL = 20, cells = new Map();
  const cellKey = (i, k) => i * 100003 + k;
  for (const z of zebraRec.values()) {
    if (!z.box) {
      const all = z.rings.flat(), xs = all.map(p => p[0]), zs = all.map(p => p[1]);
      z.box = [Math.min(...xs), Math.min(...zs), Math.max(...xs), Math.max(...zs)];
    }
    for (let i = Math.floor(z.box[0] / CELL); i <= Math.floor(z.box[2] / CELL); i++) {
      for (let k = Math.floor(z.box[1] / CELL); k <= Math.floor(z.box[3] / CELL); k++) {
        const key = cellKey(i, k);
        if (!cells.has(key)) cells.set(key, []);
        cells.get(key).push(z);
      }
    }
  }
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
  function zebraAt(x, z, over = 0) { return zebrasAt(x, z, over)[0] || 0; }

  // closures across links: a link is closed when a strip crosses one of its lanes, and blocked (blockAt) just before
  // the first place it does; a link whose every way on is closed is closed too (NYC World's)
  function close(strips) {
    const out = [], a = [0, 0], b = [0, 0];
    for (const e of edges) {
      e.closed = false; e.blockAt = null;
      for (const [ax, az, bx, bz, hw] of strips) {
        for (let k = 0; k < e.px.length - 1; k++) {
          if (segDist2((ax + bx) / 2, (az + bz) / 2, e.px[k], e.pz[k], e.px[k + 1], e.pz[k + 1]) > (Math.hypot(bx - ax, bz - az) / 2 + 30) ** 2) continue;
          for (const lat of e.lanes) {
            linkPointInto(a, e, e.cum[k], lat); linkPointInto(b, e, e.cum[k + 1], lat);
            if (!segmentsCross(a, b, [ax, az], [bx, bz])) continue;
            const nx = -(bz - az), nz = bx - ax, da = (a[0] - ax) * nx + (a[1] - az) * nz, db = (b[0] - ax) * nx + (b[1] - az) * nz;
            const s = e.cum[k] + (e.cum[k + 1] - e.cum[k]) * (da / (da - db || 1e-9));
            const block = Math.max(0, s - hw - 1);
            if (e.blockAt === null || block < e.blockAt) e.blockAt = block;
            e.closed = true;
          }
        }
      }
    }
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

  // the link nearest a point: a grid of 50 m cells over the links' segments, made when first asked
  let segCells = null;
  const SEG = 50;
  function segIndex() {
    segCells = new Map();
    for (const e of edges) for (let k = 0; k < e.px.length - 1; k++) {
      const i = Math.floor((e.px[k] + e.px[k + 1]) / 2 / SEG), j = Math.floor((e.pz[k] + e.pz[k + 1]) / 2 / SEG);
      const key = cellKey(i, j);
      if (!segCells.has(key)) segCells.set(key, []);
      segCells.get(key).push([e, k]);
    }
  }
  const lp = [0, 0];
  function linkAt(x, z, r = 6) {
    if (!segCells) segIndex();
    let best = null, bestD = r * r;
    const i0 = Math.floor(x / SEG), j0 = Math.floor(z / SEG);
    for (let di = -1; di <= 1; di++) for (let dj = -1; dj <= 1; dj++) {
      for (const [e, k] of segCells.get(cellKey(i0 + di, j0 + dj)) || []) {
        const d = segDist2(x, z, e.px[k], e.pz[k], e.px[k + 1], e.pz[k + 1]);
        if (d >= bestD + 100) continue;
        const s = e.cum[k] + Math.max(0, Math.min(e.cum[k + 1] - e.cum[k], (x - e.px[k]) * e.ux[k] + (z - e.pz[k]) * e.uz[k]));
        for (let l = 0; l < e.lanes.length; l++) {
          linkPointInto(lp, e, s, e.lanes[l]);
          const dl = (lp[0] - x) ** 2 + (lp[1] - z) ** 2;
          if (dl < bestD) { bestD = dl; best = { edge: e, lane: l, s }; }
        }
      }
    }
    return best;
  }
  // the junction nearest a point within r (the signal heads find theirs)
  const nodeCells = new Map();
  for (const n of nodes) { const key = cellKey(Math.floor(n.x / SEG), Math.floor(n.z / SEG)); if (!nodeCells.has(key)) nodeCells.set(key, []); nodeCells.get(key).push(n); }
  function nodeNear(x, z, r = 40) {
    let best = null, bd = r;
    const i0 = Math.floor(x / SEG), j0 = Math.floor(z / SEG);
    for (let di = -1; di <= 1; di++) for (let dj = -1; dj <= 1; dj++) {
      for (const n of nodeCells.get(cellKey(i0 + di, j0 + dj)) || []) { const d = Math.hypot(n.x - x, n.z - z); if (d < bd) { bd = d; best = n; } }
    }
    return best;
  }

  let slots = 1;
  for (const s of zebraRec.keys()) slots = Math.max(slots, s + 1);
  return {
    edges, byId, nodes, nodeById, zebras, linkAt, zebraAt, zebrasAt, close, nodeNear,
    blocks: docs.map(d => d.block.join("_")),
    pointInto: linkPointInto, dirInto: linkDirInto, headingInto: linkHeadingInto, turnControl, levelAt, liftAt,
    legs: node => legsOf.get(node) || [],
    touches: (cw, x, z, fx, fz, hl, hw, m) => {
      const zb = zebras[cw];
      if (!zb) return false;
      if (x + hl + hw + m < zb.box[0] || x - hl - hw - m > zb.box[2] || z + hl + hw + m < zb.box[1] || z - hl - hw - m > zb.box[3]) return false;
      for (const ring of zb.rings) if (touchesRing(ring, x, z, fx, fz, hl, hw, m)) return true;
      return false;
    },
    axesAt: node => axes.get(node) || [],
    rules: RULES,
    slots,
    total: edges.reduce((t, e) => t + Math.max(0, e.sStop - e.sIn) * e.lanes.length, 0),
  };
}
