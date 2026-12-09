// The OSM Midtown's moving crowd runs on public/real/walknet.json (src/city3d/walknet.py):
// a line along each pavement, joined
// round the corners, across the real crossings and to the doors and bus shelters. No three.js here; time moves only by
// the dt it is given.
//
//const crowd = createRealCrowd({ doc, walk, seed, models, max }); // walk: real-walk's actions
//crowd.setCount(900); // people within RADIUS of the focus
//crowd.step(dt, ctx); // ctx: { focus, visible(x, z), signals, claims, busAt(id), vehicleNear(x, z, r, minSpeed?),
//// vehicleComing(x, z), walker, walkerSlot }
//crowd.agents, crowd.busy (people on each zebra slot), crowd.bodies(x, z, r, out), crowd.roadBodies(...)
//
// What is kept of today's crowd: its people (the looks, the outfit palette, the pace, the stoop of the old), its
// seeded spawning round the focus (densest within NEAR_RADIUS: about a third, at most 300), keeping right on the
// pavement, the crossing rule (only on the walk signal, only with the walk left covering the whole crossing at their
// pace with a margin, never in front of a car the traffic says is on or about to reach that zebra, and the zebra busy
// while anyone is on it so the cars wait), stepping aside for the walker and never closer to him than SEP, doors and
// bus shelters. What the grid's lines become: the graph's edges, each a polyline with its pavement's half width at
// every point; a person stands on one, s metres along it, `off` metres to the right of the way they walk.
//
//Nobody ever stands where the walk network does not let a body stand (real-walk free, which also holds the street
// things and the closures): a step that would end there is not taken, and the person steps aside, waits, or turns
// back. Nobody steps into a vehicle's body (the traffic's vehicleNear), as no car drives into theirs.
//(the blocker tasks) A closure is seen from SEE_CLOSURE metres off, as people see barriers down the block:
// someone whose way ahead runs into one turns back there, and at a corner nobody takes a way that runs into one while
// there is another, so nobody bunches up against the barriers.
// There are no subway stairs: the map leaves the subway entrances out.
import { seeded } from "./seeded.js";
import { PERSON_MARGIN } from "../traffic/sim.js";
import { RADIUS, NEAR_RADIUS, rngFor, makeLook, ACC } from "./crowd-style.js";
import { segDist } from "./geom.js";

export { RADIUS, NEAR_RADIUS };
const NEAR_SHARE = 0.34, NEAR_MAX = 300;      // of the crowd, within NEAR_RADIUS (today's)
const CROSS_MARGIN = 1.5;                      // seconds of walk to spare when starting across (today's)
const HURRY_M_S = 2.2;                         // the fastest anyone hurries over a crossing whose walk runs out
const CW_HOLD = 1.0;                           // a crossing stays busy this long after a walker leaves it (today's)
const BODY = 0.28;                             // a person's body, for the walker and the cars
const FOOT = 0.22;                             // the walk network must be free round a person's feet this far
const SEP = 0.8;                               // nobody's centre comes closer than this to the walker's 
const ASIDE = { ahead: 4.0, clear: 1.1 };      // people this far ahead of him along his way step aside (today's)
const LOOK = 1.6;                              // metres ahead a walker keeps clear of the person in front
const CROSS_P = 0.55, DOOR_P = 0.12, BUS_P = 0.12; // at a node: how often a crossing is taken; a door; waiting for a bus
const QUEUE_GAP = 0.8, QUEUE_MAX = 6;          // people waiting at a shelter, one behind another (today's)
const CROSS_OFF = 0.45;                         // over a crossing, no further than this either side of its line
const SEE_CLOSURE = 8.0;                        // a closure this far ahead along their way turns them back
//(characters) nobody inside anybody: after every step, any two people closer than PAIR_MIN are pushed
// apart (each half the way, along and across their own ways, never off where a body may stand), and anyone closer
// to the walker than WALKER_CLEAR is pushed out of his way; a spawn lands nowhere near anyone (SPAWN_CLEAR) or him
// (SPAWN_WALKER); people waiting at a kerb stand side by side along it (KERB_SLOTS), not all on one point
const PAIR_MIN = 0.55, WALKER_CLEAR = 0.75, SPAWN_CLEAR = 0.6, SPAWN_WALKER = 3.0;
const KERB_SLOTS = [0, 0.65, -0.65, 1.3, -1.3, 1.95, -1.95], KERB_MAX = 1.95, KERB_WALKER = 1.5;
const OFF_ROAD = new Set(["pavement", "plaza", "pedestrian_plaza", "park"]); // where anyone off a crossing may stand

// an edge's geometry: its points, the length up to each, each segment's direction, and the half width at each point
function edgeGeometry(e) {
  const n = e.pts.length, cum = new Float64Array(n), ux = new Float64Array(n), uz = new Float64Array(n);
  for (let k = 1; k < n; k++) {
    const dx = e.pts[k][0] - e.pts[k - 1][0], dz = e.pts[k][1] - e.pts[k - 1][1], d = Math.hypot(dx, dz) || 1e-6;
    cum[k] = cum[k - 1] + d; ux[k - 1] = dx / d; uz[k - 1] = dz / d;
  }
  ux[n - 1] = ux[Math.max(0, n - 2)]; uz[n - 1] = uz[Math.max(0, n - 2)];
  return { ...e, cum, ux, uz, len: cum[n - 1] };
}
function segAt(e, s) {
  const c = e.cum, n = c.length;
  if (s <= 0) return 0;
  if (s >= c[n - 1]) return n - 2;
  let a = 0, b = n - 2;
  while (a < b) { const m = (a + b + 1) >> 1; if (c[m] <= s) a = m; else b = m - 1; }
  return a;
}
// the point s along e, lat metres to the right of e's own direction (a to b), into out [x, z, dx, dz, hw]
function pointInto(out, e, s, lat) {
  const k = segAt(e, s), t = Math.max(0, Math.min(1, (s - e.cum[k]) / ((e.cum[k + 1] - e.cum[k]) || 1e-6)));
  const ux = e.ux[k], uz = e.uz[k], p = e.pts[k], q = e.pts[k + 1];
  out[0] = p[0] + (q[0] - p[0]) * t - uz * lat;
  out[1] = p[1] + (q[1] - p[1]) * t + ux * lat;
  out[2] = ux; out[3] = uz;
  out[4] = e.hw[k] + (e.hw[k + 1] - e.hw[k]) * t;
  return out;
}

//(the call runtime) speed: every pace times this (config/world.yaml settings walk_speed_factor, the walker's
// too), the walk cycle follows the ground covered, so it plays as fast; calm: the call's rules for the crowd (no one on
// the walker's own pavement or within calm.nearM of him, at most calm.maxShown people seen from his eyes at once)
export function createRealCrowd({ doc, walk, seed = 1, models = [], max = 1500, speed = 1, calm = /** @type {any} */ (null) }) {
  function inZoneAt(x, z) { return walk.inZone ? walk.inZone(x, z) : true; }
  const nodes = doc.nodes;
  const edges = doc.edges.map(edgeGeometry);
  const adj = nodes.map(() => []);
  edges.forEach((e, i) => { adj[e.a].push(i); adj[e.b].push(i); });
  const doors = doc.doors.filter(d => inZoneAt(d.x, d.z)), shelters = doc.shelters;
  const shelterAt = new Map(shelters.map((s, i) => [s.node, i]));
  const slotCount = 1 + Math.max(0, ...edges.filter(e => e.kind === "cross").flatMap(e => e.slots));
  const busy = new Uint16Array(Math.max(slotCount, doc.slots || 0));
  const hold = new Float32Array(busy.length);
  const rnd = seeded(seed * 2654435761 + 1616);
  // spawn weights: pavement, by length
  // (N26: never on the walker's own pieces, an island's ways: crowd false, src/city3d/walknet.py)
  //on a fenced map only inside the motion zone (real-walk inZone; the old map: everywhere)
  const inZone = (x, z) => (walk.inZone ? walk.inZone(x, z) : true);
  const edgeIn = e => inZone(e.pts[0][0], e.pts[0][1]) && inZone(e.pts[e.pts.length - 1][0], e.pts[e.pts.length - 1][1]);
  const pave = edges.map((e, i) => i).filter(i => edges[i].kind === "pave" && edges[i].crowd !== false && edgeIn(edges[i]));
  const queues = shelters.map(() => []); // who waits at each shelter, first first

  const agents = [];
  const blank = id => ({ id, active: false, look: /** @type {any} */ (null), e: 0, dir: 1, s: 0, off: 0, offGoal: 0, speed: 1.3,
    state: "walk", x: 0, z: 0, yaw: 0, phase: 0, gait: 1, clock: 0, stoop: 0, life: 0, fade: 0, goal: "", wait: 0, stuck: 0,
    cross: -1, slots: /** @type {number[]} */ ([]), queue: -1, from: -1, rnd: Math.random, spawn: null, leaving: false, aside: 0, calmHidden: false });
  for (let i = 0; i < max; i++) agents.push(blank(i));
  let wanted = 300, time = 0, count = 0, nearCount = 0;
  const tally = { outOfDoors: 0, inDoors: 0, boarded: 0, crossed: 0, gaveUp: 0, heldBack: 0, turnedAtClosure: 0 }; // since the start
  const p = [0, 0, 0, 0, 0];
  //the closures up this step ([ax, az, bx, bz, hw] each), and whether a way from (x, z) to the point s
  // along e runs into one within SEE_CLOSURE (only near one is the walk network asked)
  let strips = [];
  const q = [0, 0, 0, 0, 0];
  function runsIntoClosure(x, z, e, s) {
    if (!strips.length) return false;
    if (!strips.some(c => segDist([x, z], [c[0], c[1]], [c[2], c[3]]) <= SEE_CLOSURE + 2)) return false;
    pointInto(q, e, Math.max(0, Math.min(e.len, s)), 0);
    return !!walk.crossesClosure?.([x, z], [q[0], q[1]]);
  }
  const crossings = []; // started lately: { slots, t, end }

  const sideOf = (a, e) => (a.dir > 0 ? a.off : -a.off); // the person's offset as e's own lateral (right of a to b)
  // may a body stand at (x, z) off a crossing: free on the walk network, and on pavement, a plaza or a park
  const standable = (x, z) => walk.free(x, z, FOOT) && OFF_ROAD.has(walk.kind(x, z));
  function place(a) {
    const e = edges[a.e];
    pointInto(p, e, a.s, sideOf(a, e));
    a.x = p[0]; a.z = p[1];
    const fx = p[2] * a.dir, fz = p[3] * a.dir;
    if (a.state !== "queue" && a.state !== "wait") a.yaw = Math.atan2(fx, fz);
  }
  // a lateral offset on the right of the way, inside the pavement's half width there
  function laneFor(a, hw) { return Math.max(0, hw) * (0.15 + a.rnd() * 0.7); }

  function reset(a, age) {
    a.look = makeLook(rnd, models, age);
    a.speed = (age === "elder" ? 0.75 + rnd() * 0.25 : 1.0 + rnd() * 0.6) * speed;
    a.stoop = age === "elder" ? 0.18 + rnd() * 0.12 : 0;
    a.phase = rnd() * 6.283; a.clock = rnd() * 100; a.gait = 1;
    a.state = "walk"; a.active = true; a.life = 0; a.fade = 0; a.goal = ""; a.wait = 0; a.stuck = 0;
    a.cross = -1; a.slots = []; a.queue = -1; a.from = -1; a.leaving = false; a.aside = 0;
    a.rnd = rngFor(`real-walker:${seed}:${a.id}:${Math.floor(rnd() * 1e9)}`);
    if (rnd() < BUS_P) a.goal = "bus";
  }

  // ---- spawning round the focus ---------------------------------------------------------------------------------------
  // the pavement edges a spawn may land on, weighted densest round the focus (as today's, after GTA), once per 50 m
  // cell of the focus and ring
  const cache = new Map();
  function candidates(focus, ring) {
    const key = `${Math.round(focus.x / 50)},${Math.round(focus.z / 50)},${ring[0]},${ring[1]}`;
    let c = cache.get(key);
    if (!c) {
      const cand = [], cum = [];
      let total = 0;
      for (const i of pave) {
        const e = edges[i], m = e.pts[e.pts.length >> 1];
        const d = Math.hypot(m[0] - focus.x, m[1] - focus.z);
        if (d > ring[1] + e.len / 2 || d < ring[0] - e.len / 2) continue;
        total += e.len * (0.15 + Math.exp(-((d / 200) ** 2)) + 2.5 * Math.exp(-((d / 70) ** 2)));
        cand.push(i); cum.push(total);
      }
      if (cache.size > 64) cache.clear();
      cache.set(key, c = { cand, cum, total });
    }
    return c;
  }
  //is (x, z) too near anyone already out, or the walker, for someone to appear there
  let walkerNow = null;
  // (on the separation's 1 m grid of everyone, kept up to date as people appear: no scan of the whole crowd)
  function crowded(x, z, self = null) {
    if (walkerNow && Math.hypot(x - walkerNow.x, z - walkerNow.z) < SPAWN_WALKER) return true;
    const cx = Math.floor(x), cz = Math.floor(z);
    for (let gx = cx - 1; gx <= cx + 1; gx++) for (let gz = cz - 1; gz <= cz + 1; gz++) {
      const l = grid.get(gx * 73856093 ^ gz * 19349663);
      if (l) for (const o of l) if (o.active && o !== self && Math.hypot(o.x - x, o.z - z) < SPAWN_CLEAR) return true;
    }
    return false;
  }
  function gridAdd(a) {
    const key = Math.floor(a.x) * 73856093 ^ Math.floor(a.z) * 19349663;
    let l = grid.get(key);
    if (!l) grid.set(key, l = []);
    l.push(a);
  }
  function spawn(a, focus, ring, hidden, visible, fresh) {
    for (let tries = 0; tries < 12; tries++) {
      // now and then out of a door (where nobody would see them appear, they fade in)
      if (!fresh && rnd() < 0.5 && doors.length) {
        const d = doors[Math.floor(rnd() * doors.length)];
        const dd = Math.hypot(d.x - focus.x, d.z - focus.z);
        if (dd < ring[0] || dd > ring[1]) continue;
        const k = adj[d.node].find(i => edges[i].kind === "door");
        if (k === undefined) continue;
        if (!standable(d.x, d.z) || (vehicleNearNow && vehicleNearNow(d.x, d.z, BODY + 0.5)) || crowded(d.x, d.z)
          || adj[d.node].some(i => calmRefuses(i, d.x, d.z))) continue;
        reset(a, rnd() < 0.07 ? "elder" : "adult");
        const e = edges[k];
        a.e = k; a.dir = e.b === d.node ? -1 : 1; a.s = a.dir > 0 ? 0 : e.len; a.off = a.offGoal = 0;
        place(a);
        a.fade = 1; a.life = 0; a.spawn = { x: a.x, z: a.z, t: time, door: true };
        gridAdd(a);
        tally.outOfDoors++;
        return true;
      }
      const { cand, cum, total } = candidates(focus, ring);
      if (!cand.length) return false;
      // a weighted pick: a binary search of the running weights
      const t = rnd() * total;
      let lo = 0, hi = cand.length - 1;
      while (lo < hi) { const m = (lo + hi) >> 1; if (cum[m] < t) lo = m + 1; else hi = m; }
      const k = cand[lo];
      const e = edges[k];
      reset(a, rnd() < 0.07 ? "elder" : "adult");
      a.e = k; a.dir = rnd() < 0.5 ? 1 : -1; a.s = rnd() * e.len;
      pointInto(p, e, a.s, 0);
      a.off = a.offGoal = laneFor(a, p[4]);
      place(a);
      const d = Math.hypot(a.x - focus.x, a.z - focus.z);
      if (d < ring[0] || d > ring[1] || !standable(a.x, a.z) || (hidden && visible(a.x, a.z))
        || (vehicleNearNow && vehicleNearNow(a.x, a.z, BODY + 0.5)) || crowded(a.x, a.z, a) || calmRefuses(a.e, a.x, a.z)) { a.active = false; continue; }
      a.life = 1; a.fade = 0; a.spawn = { x: a.x, z: a.z, t: time, door: false };
      gridAdd(a);
      return true;
    }
    a.active = false;
    return false;
  }

  // ---- at a node: where next ------------------------------------------------------------------------------------------
  function choose(a, node, ctx) {
    const here = a.e;
    const opts = [];
    let total = 0;
    for (const k of adj[node]) {
      const e = edges[k];
      if (k === here && adj[node].length > 1) continue; // never straight back, while there is another way
      let w = e.kind === "pave" ? 1 : e.kind === "corner" ? 0.8 : e.kind === "cross" ? CROSS_P * 1.5 : e.kind === "door" ? (a.goal === "bus" ? 0 : DOOR_P) : 0;
      if (e.crowd === false) w = 0; // (N26: the walker's own pieces, a mapped crossing with no walk signal, an island)
      if (calmOwn && calmOwn.has(k)) w = 0; // never onto the walker's own pavement
      if (w > 0 && !edgeIn(e)) w = 0; //
      //
      if (w > 0 && e.kind !== "cross" && runsIntoClosure(nodes[node][0], nodes[node][1], e, e.a === node ? SEE_CLOSURE : e.len - SEE_CLOSURE)) w = 0;
      // drift back toward the focus when far from it
      const far = Math.hypot(nodes[node][0] - ctx.focus.x, nodes[node][1] - ctx.focus.z) / RADIUS;
      if (far > 0.6) {
        const other = e.a === node ? e.b : e.a;
        const closer = Math.hypot(nodes[other][0] - ctx.focus.x, nodes[other][1] - ctx.focus.z) < Math.hypot(nodes[node][0] - ctx.focus.x, nodes[node][1] - ctx.focus.z);
        w *= closer ? 1 + far * 2 : 0.6;
      }
      if (w > 0) { opts.push(k, w); total += w; }
    }
    if (!opts.length) return here; // a dead end: back the way it came
    let t = a.rnd() * total;
    for (let i = 0; i < opts.length; i += 2) if ((t -= opts[i + 1]) <= 0) return opts[i];
    return opts[opts.length - 2];
  }

  //where along the kerb someone waiting for crossing k stands: the first free slot beside the others
  // waiting there (or the line's own point when it is free)
  function kerbSlot(a, k, e) {
    const s0 = a.dir > 0 ? 0 : e.len;
    for (const off of KERB_SLOTS) {
      pointInto(p, e, s0, a.dir > 0 ? off : -off);
      const x = p[0], z = p[1];
      if (off !== 0 && !standable(x, z)) continue;
      let free = true;
      for (const o of onEdge[k]) if (o !== a && o.active && Math.hypot(o.x - x, o.z - z) < PAIR_MIN + 0.05) { free = false; break; }
      // (and not in the walker's face: a kerb slot within KERB_WALKER of him is left to him)
      if (free && walkerNow && Math.hypot(walkerNow.x - x, walkerNow.z - z) < KERB_WALKER) free = false;
      if (free) return off;
    }
    return 0;
  }
  function enter(a, k, node) {
    const e = edges[k];
    a.from = a.e;
    { const l = onEdge[a.e], i = l.indexOf(a); if (i >= 0) l.splice(i, 1); onEdge[k].push(a); }
    a.e = k; a.dir = e.a === node ? 1 : -1; a.s = a.dir > 0 ? 0 : e.len;
    pointInto(p, e, a.s, 0);
    a.offGoal = e.kind === "pave" ? laneFor(a, p[4]) : e.kind === "cross" ? a.rnd() * CROSS_OFF : 0;
    // the way it stood across the last edge, inside this one's pavement, and where a body may stand (else on its line)
    // (at a crossing they wait on its line's own point, on the pavement, and step across from there)
    a.off = e.kind === "cross" ? kerbSlot(a, k, e) : Math.max(-p[4], Math.min(p[4], a.off));
    pointInto(p, e, a.s, a.dir > 0 ? a.off : -a.off);
    if (!standable(p[0], p[1])) a.off = 0;
  }

  // too close to a vehicle to step there: 0.3 m from a moving one's body, a hair from a standing one's (a car waiting
  // for someone lets them by, as a moving one could not)
  const carTooClose = (ctx, x, z) => !!ctx.vehicleNear && (ctx.vehicleNear(x, z, BODY + 0.05) || ctx.vehicleNear(x, z, BODY + 0.3, 0.3));
  // over a crossing everyone steps up to at least 1.25 m/s, a little brisker than their own pace (as today's crowd)
  const crossPace = a => Math.max(a.speed, 1.25 * speed) * 1.12;
  // may person a walk across crossing edge e now? (the walk with time to finish at their pace, no car on or about to reach it,
  // and no vehicle close by the kerb end)
  function mayCross(a, e, ctx) {
    const need = e.len / crossPace(a) + CROSS_MARGIN;
    // the steady walk must still be on when they step off the kerb (the first piece, from the line to the kerb end)
    const toKerb = Math.hypot(e.pts[1][0] - e.pts[0][0], e.pts[1][1] - e.pts[0][1]) / Math.max(0.5, a.speed) + 0.3;
    for (const slot of e.slots) {
      if (ctx.claims && ctx.claims[slot]) return false;
      const z = ctx.signals ? ctx.signals.zebra(slot) : null;
      if (z && z.controlled && !(z.walk && z.remaining >= need && z.walkLeft >= toKerb)) return false;
    }
    const start = a.dir > 0 ? e.pts[1] : e.pts[e.pts.length - 2];
    if (ctx.vehicleNear && ctx.vehicleNear(start[0], start[1], 4.0)) return false;
    return true;
  }

  // ---- the walker: people ahead of him step aside, and nobody comes closer than SEP --------------------------------
  function walkerBlocks(a, x, z, w) {
    if (!w) return false;
    return Math.hypot(x - w.x, z - w.z) < SEP + 0.05 && Math.hypot(x - w.x, z - w.z) < Math.hypot(a.x - w.x, a.z - w.z);
  }
  function asideFor(a, w) {
    a.aside = 0;
    if (!w || w.speed < 0.3) return;
    const dx = a.x - w.x, dz = a.z - w.z;
    const vx = w.vx / w.speed, vz = w.vz / w.speed;
    const along = dx * vx + dz * vz, across = -dx * vz + dz * vx;
    if (along < 0 || along > Math.max(ASIDE.ahead, w.speed * 1.6) || Math.abs(across) > ASIDE.clear) return;
    // which way is away from his line, in the person's own right-of-way terms
    const e = edges[a.e];
    pointInto(p, e, a.s, 0);
    const rx = -p[3] * a.dir, rz = p[2] * a.dir; // the person's right
    const away = (dx * rx + dz * rz) >= 0 ? 1 : -1;
    a.aside = away * (ASIDE.clear - Math.abs(across) + 0.2);
  }

  // ---- neighbours on the same edge: keep a step from the one ahead ----------------------------------------------------
  const onEdge = edges.map(() => []);
  function rebuild() {
    for (const l of onEdge) l.length = 0;
    for (const a of agents) if (a.active) onEdge[a.e].push(a);
  }
  function aheadGap(a) {
    let gap = Infinity;
    for (const o of onEdge[a.e]) {
      if (o === a || o.dir !== a.dir) continue;
      const d = (o.s - a.s) * a.dir;
      if (d <= 0 || d > LOOK + 1) continue;
      if (Math.abs(o.off - a.off) < 0.55) gap = Math.min(gap, d);
    }
    return gap;
  }

  // one person's step; whatever it did, they end where a body may stand, clear of every vehicle (or stay where they were)
  function stepAgent(a, dt, ctx) {
    const e0 = a.e, dir0 = a.dir, s0 = a.s, off0 = a.off, state0 = a.state, x0 = a.x, z0 = a.z;
    stepOne(a, dt, ctx);
    if (!a.active || a.leaving || a.state === "queue") return;
    const e = edges[a.e];
    const clearOfCars = (a.x === x0 && a.z === z0) || !carTooClose(ctx, a.x, a.z);
    // (at a node, where one edge meets the next, a street thing may stand a hair from the network's point: they step
    // past it, and round it on their way along the next edge)
    const atNode = a.e !== e0 && walk.walkable(a.x, a.z) && OFF_ROAD.has(walk.kind(a.x, a.z));
    if (clearOfCars && (e.kind === "cross" && a.state === "cross" ? walk.walkable(a.x, a.z) : atNode || standable(a.x, a.z))) return;
    if (a.state === "cross" && state0 !== "cross") endCross(a, edges[a.e]);
    a.e = e0; a.dir = dir0; a.s = s0; a.off = off0; a.state = state0 === "cross" && edges[e0].kind !== "cross" ? "walk" : state0;
    place(a);
  }
  function stepOne(a, dt, ctx) {
    a.clock += dt;
    if (a.fade > 0) { a.life = Math.min(1, a.life + dt * 2); if (a.life >= 1) a.fade = 0; }
    if (a.leaving) { a.life -= dt * 2; if (a.life <= 0) { a.active = false; } return; }
    const e = edges[a.e];
    // waiting at a shelter: board when a bus stands at its stop
    if (a.state === "queue") {
      a.gait = Math.max(0, a.gait - dt * 3);
      const sh = shelters[a.queue];
      if (ctx.busAt && ctx.busAt(sh.id) && queues[a.queue][0] === a) { queues[a.queue].shift(); a.leaving = true; a.state = "walk"; tally.boarded++; }
      else if ((a.wait -= dt) <= 0) { const q = queues[a.queue]; q.splice(q.indexOf(a), 1); a.state = "walk"; a.goal = ""; }
      return;
    }
    // at the kerb, before a crossing: wait for the walk
    if (a.state === "wait") {
      a.gait = Math.max(0, a.gait - dt * 3);
      a.wait += dt;
      if (mayCross(a, e, ctx)) { a.state = "cross"; startCross(a, e); }
      else if (a.wait > 120) { a.state = "walk"; turnBack(a); tally.gaveUp++; } // a crossing that never lets them: another way
      else return;
    }
    // across: held at the kerb past the time to finish, they wait again (not yet off the kerb); once over, a crossing
    // whose walk is running out hurries them, up to HURRY_M_S
    if (a.state === "cross") {
      const left = a.dir > 0 ? e.len - a.s : a.s, tl = walkTimeLeft(e, ctx);
      if (!a.onCells && walk.kind(a.x, a.z) === "crosswalk") a.onCells = true;
      if (!a.onCells && tl < left / crossPace(a) + CROSS_MARGIN) { holdBack(a); return; }
      a.hurry = tl < left / crossPace(a) + 0.5 ? Math.min(HURRY_M_S, left / Math.max(0.5, tl - 0.5)) : 0;
    }
    //
    if (e.kind !== "cross" && runsIntoClosure(a.x, a.z, e, a.s + a.dir * SEE_CLOSURE)) { turnBack(a); a.stuck = 0; tally.turnedAtClosure++; }
    asideFor(a, ctx.walker);
    // lateral: toward the lane goal (or aside for the walker), inside the pavement
    pointInto(p, e, a.s, 0);
    const hw = e.kind === "cross" ? Math.max(CROSS_OFF, Math.abs(a.off)) : Math.max(0, p[4]); // (over a crossing, close to its line; from a kerb slot, eased in)
    const goal = Math.max(-hw, Math.min(hw, a.offGoal + a.aside));
    const dOff = goal - a.off, rate = (a.aside ? 1.3 : 0.6) * dt;
    let off = a.off + Math.max(-rate, Math.min(rate, dOff));
    // ahead: walk at their pace, slower behind someone, stopped a step short of them
    const gap = aheadGap(a);
    const pace = e.kind === "cross" ? Math.max(crossPace(a), a.hurry || 0) : a.speed;
    const v = gap < LOOK ? Math.max(0, Math.min(pace, (gap - 0.7) * 1.5)) : pace;
    let ds = v * dt;
    // the step, if the walk network lets a body stand there and it keeps clear of the walker; else to the side; else wait
    let s = a.s + a.dir * ds;
    // a body may stand there (on a crossing edge, any walkable cell; elsewhere a free one off every crossing); and the
    // step off the kerb onto the crossing itself only while its walk is still steady
    const onCrossing = (x, z) => walk.kind(x, z) === "crosswalk";
    const stillWalk = () => !ctx.signals || e.slots.every(slot => { const z = ctx.signals.zebra(slot); return !z.controlled || z.walk; });
    const tryAt = (ss, oo) => {
      pointInto(p, e, Math.max(0, Math.min(e.len, ss)), a.dir > 0 ? oo : -oo);
      // (and onto a crossing's cells from off them, from any edge, never with a car coming too close to stop)
      if (!onCrossing(a.x, a.z) && onCrossing(p[0], p[1])) {
        if (e.kind === "cross" && !stillWalk()) return false;
        if (ctx.vehicleComing && ctx.vehicleComing(p[0], p[1])) return false;
      }
      const ok = (e.kind === "cross" ? walk.walkable(p[0], p[1]) : standable(p[0], p[1]))
        && !carTooClose(ctx, p[0], p[1]) && !walkerBlocks(a, p[0], p[1], ctx.walker);
      return ok;
    };
    if (!tryAt(s, off)) {
      let moved = false;
      for (const d of [0.35, -0.35, 0.7, -0.7]) {
        const o2 = Math.max(-hw, Math.min(hw, off + d));
        if (tryAt(s, o2)) { off = o2; moved = true; break; }
      }
      if (!moved) {
        if (tryAt(a.s, off)) s = a.s; // stand, sideways only
        else { s = a.s; off = a.off; }
        ds = 0;
        a.stuck += dt;
        if (a.stuck > 4 && e.kind !== "cross") { turnBack(a); a.stuck = 0; }
      }
    } else a.stuck = 0;
    a.off = off;
    a.gait += ((ds > 0.002 ? 1 : 0) - a.gait) * Math.min(1, dt * 6);
    a.phase += (ds / 0.95) * Math.PI * 2; // today's stride
    // past the end of the edge: a node, and a choice
    const end = a.dir > 0 ? e.len : 0;
    if ((s - end) * a.dir >= 0) {
      const node = a.dir > 0 ? e.b : e.a;
      if (e.kind === "cross") endCross(a, e);
      if (e.kind === "door" && node === e.b && doorNode.has(node)) { a.s = end; place(a); a.leaving = true; tally.inDoors++; return; }
      const sh = shelterAt.get(node);
      if (a.goal === "bus" && sh !== undefined && queues[sh].length < QUEUE_MAX) { a.s = end; place(a); queueUp(a, sh); return; }
      const k = choose(a, node, ctx);
      enter(a, k, node);
      if (edges[k].kind === "cross") { a.state = "wait"; a.wait = 0; if (mayCross(a, edges[k], ctx)) { a.state = "cross"; startCross(a, edges[k]); } }
    } else a.s = s;
    // on a crossing: its part under them is busy
    if (a.state === "cross") markBusy(a);
    place(a);
  }
  const doorNode = new Set(doors.map(d => d.node));

  function turnBack(a) { a.dir = -a.dir; a.offGoal = -a.offGoal; a.off = -a.off; }
  function queueUp(a, sh) {
    const sp = shelters[sh];
    queues[sh].push(a);
    a.queue = sh; a.state = "queue"; a.wait = 60 + a.rnd() * 120;
    // stand in line on the pavement line by the shelter (off the kerb, where a bus pulls in), one behind another
    const j = queues[sh].length - 1, e = edges[a.e];
    const s = Math.max(0, Math.min(e.len, a.s - a.dir * j * QUEUE_GAP));
    pointInto(p, e, s, 0);
    if (standable(p[0], p[1])) { a.s = s; a.off = 0; a.x = p[0]; a.z = p[1]; }
    a.yaw = Math.atan2(sp.x - a.x, sp.z - a.z);
  }
  function startCross(a, e) {
    a.cross = crossings.length;
    crossings.push({ slots: e.slots, t: +time.toFixed(2), end: null, id: a.id });
    if (crossings.length > 400) crossings.splice(0, crossings.length - 400);
    a.slots = e.slots;
    a.onCells = false; a.hurry = 0;
  }
  // back to waiting at the kerb before stepping off it: the crossing they had started is not one
  function holdBack(a) {
    const k = crossings.findIndex(c => c.id === a.id && c.end === null);
    if (k >= 0) crossings.splice(k, 1);
    a.state = "wait"; a.wait = 0; a.slots = []; a.cross = -1;
    tally.heldBack++;
  }
  // seconds of walk and flashing don't walk left on a crossing edge's signalled parts (Infinity: none signalled)
  function walkTimeLeft(e, ctx) {
    let t = Infinity;
    if (!ctx.signals) return t;
    for (const slot of e.slots) {
      const z = ctx.signals.zebra(slot);
      if (z.controlled) t = Math.min(t, z.walk || z.flash ? z.remaining : 0);
    }
    return t;
  }
  function endCross(a, e) {
    for (const slot of e.slots) hold[slot] = Math.max(hold[slot], CW_HOLD);
    const rec = crossings.find(c => c.id === a.id && c.end === null);
    if (rec) rec.end = +time.toFixed(2);
    tally.crossed++;
    a.state = "walk"; a.slots = []; a.cross = -1;
  }
  function markBusy(a) {
    const e = edges[a.e];
    const along = a.dir > 0 ? a.s : e.len - a.s;
    // the part being walked over now (spans run from end a); before the first part, the first; and so on
    for (let i = 0; i < e.slots.length; i++) {
      const [s0, s1] = e.spans[i];
      const lo = a.dir > 0 ? s0 : e.len - s1, hi = a.dir > 0 ? s1 : e.len - s0;
      if (along >= lo - 1.2 && along <= hi + 1.2) busyNow[e.slots[i]] = 1;
    }
  }
  const busyNow = new Uint8Array(busy.length);

  //---- nobody inside anybody, nobody in the walker's face -------------------------------------------
  // move a by (dx, dz) as a change of its place along and across its own edge; kept only where a body may stand
  function nudge(a, dx, dz) {
    if (a.leaving) return false;
    const e = edges[a.e];
    pointInto(p, e, a.s, 0);
    const along = dx * p[2] + dz * p[3], lat = -dx * p[3] + dz * p[2];
    const s0 = a.s, off0 = a.off, x0 = a.x, z0 = a.z;
    const hw = e.kind === "cross" ? KERB_MAX : Math.max(0, p[4]);
    a.s = Math.max(0, Math.min(e.len, a.s + along));
    a.off = Math.max(-hw, Math.min(hw, a.off + (a.dir > 0 ? lat : -lat)));
    place(a);
    // (on a crossing's cells only someone crossing who is already on them; anyone else, where a body may stand off
    // the crossing: a nudge never puts someone onto a crossing before the walk)
    const ok = a.state === "cross" && a.onCells ? walk.walkable(a.x, a.z)
      : e.kind === "cross" ? walk.free(a.x, a.z, FOOT) && walk.kind(a.x, a.z) !== "crosswalk" : standable(a.x, a.z);
    if (!ok) { a.s = s0; a.off = off0; a.x = x0; a.z = z0; return false; }
    if (a.state === "queue" || a.state === "wait") { a.offGoal = a.off; }
    return true;
  }
  const grid = new Map();
  let sepStats = { pushes: 0, failed: 0 };
  function separate(ctx) {
    const w = ctx.walker;
    // the walker first: anyone in his space steps out of it, straight away from him
    if (w) {
      for (const a of agents) {
        if (!a.active || a.leaving) continue;
        const dx = a.x - w.x, dz = a.z - w.z, d = Math.hypot(dx, dz);
        if (d >= WALKER_CLEAR) continue;
        let ux = d > 1e-4 ? dx / d : 1, uz = d > 1e-4 ? dz / d : 0;
        let need = WALKER_CLEAR - d + 0.01;
        // walking up behind someone, he does not shove them along ahead of him: they step to the side, out of his line
        if (w.speed > 0.3) {
          const vx = w.vx / w.speed, vz = w.vz / w.speed, along = dx * vx + dz * vz, across = -dx * vz + dz * vx;
          if (along > 0) { const s = across >= 0 ? 1 : -1; ux = -vz * s; uz = vx * s; need = Math.max(0.02, WALKER_CLEAR - Math.abs(across) + 0.01) * 0.5; }
        }
        if (!nudge(a, ux * need, uz * need)) {
          // no room straight away: to either side of him
          if (!nudge(a, -uz * need + ux * need, ux * need + uz * need) && !nudge(a, uz * need + ux * need, -ux * need + uz * need)) sepStats.failed++;
        }
        sepStats.pushes++;
      }
    }
    // then everyone from everyone, twice over, on a 1 m grid
    for (let pass = 0; pass < 2; pass++) {
      grid.clear();
      for (const a of agents) {
        if (!a.active) continue;   // (someone going in at a door stays put; the other one steps round them)
        const key = Math.floor(a.x) * 73856093 ^ Math.floor(a.z) * 19349663;
        let l = grid.get(key);
        if (!l) grid.set(key, l = []);
        l.push(a);
      }
      for (const a of agents) {
        if (!a.active) continue;   // (someone going in at a door stays put; the other one steps round them)
        const cx = Math.floor(a.x), cz = Math.floor(a.z);
        for (let gx = cx - 1; gx <= cx + 1; gx++) for (let gz = cz - 1; gz <= cz + 1; gz++) {
          const l = grid.get(gx * 73856093 ^ gz * 19349663);
          if (!l) continue;
          for (const o of l) {
            if (o.id <= a.id) continue;
            let dx = o.x - a.x, dz = o.z - a.z;
            const d = Math.hypot(dx, dz);
            if (d >= PAIR_MIN) continue;
            if (d < 1e-4) { dx = Math.cos(a.id); dz = Math.sin(a.id); } else { dx /= d; dz /= d; }
            const need = (PAIR_MIN - d) / 2 + 0.005;
            const okA = nudge(a, -dx * need, -dz * need), okB = nudge(o, dx * need * (okA ? 1 : 2), dz * need * (okA ? 1 : 2));
            if (!okA && !okB) sepStats.failed++;
            sepStats.pushes++;
          }
        }
      }
    }
  }

  // ---- the whole step -------------------------------------------------------------------------------------------------
  //---- the call's rules: the walker's own pavement, nobody near him, a few people seen at once ----------
  /** @type {Set<number> | null} */
  let calmOwn = null, calmAt = -1;
  /** @type {{ x: number, z: number } | null} */
  let calmXZ = null;
  const calmShown = new Set();
  const calmStats = { shown: 0, nearest: /** @type {number | null} */ (null), own: 0, dropped: 0 };
  function calmRefuses(k, x, z) {
    if (!calm || !calmXZ) return false;
    return (calmOwn && calmOwn.has(k)) || Math.hypot(x - calmXZ.x, z - calmXZ.z) < calm.nearM;
  }
  // the pave edge under the walker (the nearest pavement line or crossing) and its corner joins: that side of the block
  function ownPavement(x, z) {
    let best = -1, bd = Infinity;
    for (let i = 0; i < edges.length; i++) {
      const e = edges[i];
      if (e.kind !== "pave" && e.kind !== "cross") continue;
      const P = e.pts;
      for (let j = 1; j < P.length; j++) {
        const d = segDist([x, z], P[j - 1], P[j]);
        if (d < bd) { bd = d; best = i; }
      }
    }
    const own = new Set();
    if (best < 0) return own;
    own.add(best);
    // his side of the block, its corner joins and doors, and the crossings at its two corners (his path on from it)
    const ends = new Set([edges[best].a, edges[best].b]);
    for (const n of [...ends]) for (const k of adj[n]) if (edges[k].kind === "corner" || edges[k].kind === "door") { own.add(k); ends.add(edges[k].a); ends.add(edges[k].b); }
    for (const n of ends) for (const k of adj[n]) if (edges[k].kind === "cross" || edges[k].kind === "corner") own.add(k);
    return own;
  }
  function calmStep(ctx) {
    if (!calm || !ctx.walker) return;
    calmXZ = { x: ctx.walker.x, z: ctx.walker.z };
    if (calmAt < 0 || time - calmAt >= 0.25) { calmOwn = ownPavement(calmXZ.x, calmXZ.z); calmAt = time; }
    calmStats.own = 0;
    for (const a of agents) {
      if (!a.active) continue;
      const mine = calmOwn.has(a.e);
      if (mine || Math.hypot(a.x - calmXZ.x, a.z - calmXZ.z) < calm.nearM) { if (mine) calmStats.own++; dropOut(a); calmStats.dropped++; }
    }
    // at most maxShown seen from his eyes: those already shown stay while seen, then the nearest; the rest are not drawn
    const seen = [];
    for (const a of agents) {
      if (!a.active) { a.calmHidden = false; continue; }
      if (ctx.visible(a.x, a.z)) seen.push(a); else { a.calmHidden = false; calmShown.delete(a.id); }
    }
    const d2 = a => (a.x - calmXZ.x) ** 2 + (a.z - calmXZ.z) ** 2;
    seen.sort((p, q) => (Number(calmShown.has(q.id)) - Number(calmShown.has(p.id))) || (d2(p) - d2(q)) || (p.id - q.id));
    let shown = 0, nearest = Infinity;
    for (const a of seen) {
      if (shown < calm.maxShown) { a.calmHidden = false; calmShown.add(a.id); shown++; nearest = Math.min(nearest, Math.sqrt(d2(a))); }
      else { a.calmHidden = true; calmShown.delete(a.id); }
    }
    calmStats.shown = shown; calmStats.nearest = Number.isFinite(nearest) ? +nearest.toFixed(2) : null;
  }

  function step(dt, ctx) {
    time += dt;
    rebuild();
    busyNow.fill(0);
    strips = (walk.closures?.() || []).map(c => c.strip);
    walkerNow = ctx.walker || null;
    for (const a of agents) if (a.active) stepAgent(a, dt, ctx);
    separate(ctx);
    // the walker on a crossing holds it too (ctx.walkerSlot), so the cars wait for him as for anyone
    if (ctx.walkerSlot > 0 && ctx.walkerSlot < busy.length) { busyNow[ctx.walkerSlot] = 1; hold[ctx.walkerSlot] = Math.max(hold[ctx.walkerSlot], CW_HOLD); }
    for (let i = 0; i < busy.length; i++) {
      hold[i] = Math.max(0, hold[i] - dt);
      busy[i] = busyNow[i] || hold[i] > 0 ? 1 : 0;
    }
    populate(dt, ctx);
    calmStep(ctx);
  }

  let vehicleNearNow = null; // the traffic's, this step (spawns keep clear of every vehicle)
  function populate(dt, ctx) {
    const f = ctx.focus;
    vehicleNearNow = ctx.vehicleNear;
    count = 0; nearCount = 0;
    for (const a of agents) {
      if (!a.active) continue;
      const d = Math.hypot(a.x - f.x, a.z - f.z);
      if (d > RADIUS + 60 && !ctx.visible(a.x, a.z) && a.state !== "cross") { dropOut(a); continue; }
      count++;
      if (d < NEAR_RADIUS) nearCount++;
    }
    const nearWant = Math.min(NEAR_MAX, Math.round(wanted * NEAR_SHARE));
    // too many: the farthest unseen go
    if (count > wanted) {
      const list = agents.filter(a => a.active && a.state !== "cross" && !ctx.visible(a.x, a.z))
        .sort((p, q) => Math.hypot(q.x - f.x, q.z - f.z) - Math.hypot(p.x - f.x, p.z - f.z));
      for (let i = 0; i < Math.min(list.length, count - wanted, 60); i++) { dropOut(list[i]); count--; }
    }
    // too few near the focus while the count is full: someone far off where nobody looks makes way (today's crowd
    // takes away who drifts off and brings them back nearer)
    if (filled && nearCount < nearWant && count >= wanted) {
      let swaps = Math.min(6, nearWant - nearCount);
      for (const a of agents) {
        if (swaps <= 0) break;
        if (!a.active || a.state === "cross" || a.state === "queue" || ctx.visible(a.x, a.z)) continue;
        if (Math.hypot(a.x - f.x, a.z - f.z) < NEAR_RADIUS * 2) continue;
        dropOut(a); count--; swaps--;
      }
    }
    // too few: placed round the focus (anywhere on the first fill; then where nobody looks, or out of a door)
    let budget = filled ? Math.max(4, Math.round(wanted * 0.02)) : wanted;
    for (const a of agents) {
      if (count >= wanted || budget <= 0) break;
      if (a.active) continue;
      const ring = nearCount < nearWant ? [0, NEAR_RADIUS] : [NEAR_RADIUS * 0.5, RADIUS];
      if (spawn(a, f, ring, filled, ctx.visible, !filled)) { count++; if (Math.hypot(a.x - f.x, a.z - f.z) < NEAR_RADIUS) nearCount++; }
      budget--;
    }
    filled = true;
  }
  let filled = false;
  function dropOut(a) {
    if (a.queue >= 0) { const q = queues[a.queue]; const i = q.indexOf(a); if (i >= 0) q.splice(i, 1); }
    a.active = false; a.state = "walk"; a.queue = -1;
  }

  return {
    agents, busy, edges, nodes, doors, shelters,
    setCount(n) { wanted = Math.max(0, Math.min(max, Math.round(n))); },
    step,
    // bodies near (x, z) for the walker: x, z, radius triples into out, how many
    bodies(x, z, r, out) {
      let n = 0;
      const cap = out.length / 3;
      for (const a of agents) {
        if (!a.active || a.leaving) continue;
        if (Math.abs(a.x - x) > r || Math.abs(a.z - z) > r) continue;
        out[n * 3] = a.x; out[n * 3 + 1] = a.z; out[n * 3 + 2] = BODY;
        if (++n >= cap) break;
      }
      return n;
    },
    // everyone near (x, z), for the traffic's guard (a car's body never touches anyone, on the road or by it); 
    // someone on the pavement less the guard's PERSON_MARGIN, so kept clear of by their body alone
    roadBodies(x, z, r, out) {
      let n = 0;
      const cap = out.length / 3;
      for (const a of agents) {
        if (!a.active) continue;
        if (Math.abs(a.x - x) > r || Math.abs(a.z - z) > r) continue;
        // (someone on the pavement is kept clear of by their body alone, without the margin the traffic keeps
        // from anyone on the road: before, a car whose turn ran along a crowded corner stood for minutes beside people
        // it was not touching)
        out[n * 3] = a.x; out[n * 3 + 1] = a.z; out[n * 3 + 2] = a.state === "cross" ? BODY : BODY - PERSON_MARGIN;
        if (++n >= cap) break;
      }
      return n;
    },
    crossings: (n = 400) => crossings.slice(-n),
    get count() { return count; },
    get nearCount() { return nearCount; },
    get wanted() { return wanted; },
    queues: () => queues.map(q => q.length),
    tally: () => ({ ...tally, separation: { ...sepStats } }),
    calmStats: () => ({ ...calmStats }),
    edgeOf: a => edges[a.e],
    ACC,
  };
}
