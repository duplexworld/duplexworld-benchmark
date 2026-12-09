// The traffic simulation (no three.js here): cars, cabs, vans, trucks and buses driving the
// road network in lanes, following the car ahead, waiting at red lights, turning at junctions,
// pausing at bus stops and giving way to people on the zebras. Time only moves when step(dt)
// is called by the render loop.
//
// Car following is the Intelligent Driver Model: each car wants its own top speed, keeps a
// time gap to the car ahead, and brakes smoothly for a queue, a red light or a bus stop. A hard
// limit on top of it means no car ever drives into the one ahead, nor onto a busy zebra.
//
// Junctions: a car's front may cross its stop line only while its axis has green (signals
// layer) and is not on amber with room to stop, only when there is room for it on the far
// side (nobody blocks the box), and only while the zebra just ahead of it is empty. Once
// across, it finishes the crossing whatever the lights do, but waits inside the junction
// before the zebra of the road it turns into while anyone is on it. Without signals, cars give
// way to whoever is already in the junction and take turns; a car that has waited at a busy
// zebra for a while claims it, so the people waiting let it through.
//
// Zebras (crosswalk slots): env.busy[cw] says somebody is on that zebra;
// sim.claims[cw] says a car is on it or so close it could not stop, so nobody should step off.
//
//const sim = createSim(net, { rnd, kinds });
//sim.step(dt, env); // env: { now, light(node, axis) -> {go, amber, remaining} | null, vanish(x, z), busy }
//
// The engine drives the OSM Midtown's roads (src/real/roadnet.js), a graph of real links.
// A network may bring its own geometry and rules, each optional, and without them every
// step is exactly the grid's as before:
//net.pointInto(out, e, s, lat), net.dirInto(out, e, s) a link's point and heading along a polyline
//net.turnControl(e, f, p0, p2) the turn curve's control point
//net.legs(node), net.touches(cw, x, z, fx, fz, hl, hw, m) a junction's zebras, and whether a body sweeps one
//net.axesAt(node) the approach groups that take turns with no signals
//net.rules stricter rules for real junctions, each a boolean:
//ownExits no grid exits (where no way goes straight on), the network brings its own (links with no moves)
//clearBox a green waits for the box to empty of the other approaches (a big junction outlasts its all red)
//laneGhosts a car changing lanes stays in the lane it leaves until it is clear of it, so followers there see it
//crossLanes a turn across other lanes of its own link waits for them, and they for it; two cars never commit to
//the same lane in the same step
//claimAhead a car going for its line on a green claims the zebra it will turn onto, not only once committed
//guard the hard limit made whole: a vehicle moves only when its body there touches no other vehicle (nor
//anyone env.bodies(x, z, r, out) names on the road), so none ever drives into another, whatever the
//junction's shape; each is placed as soon as it moves, and keeps its heading standing
//, each one a cause of stuck cars:
//safeChange a lane change only into a gap safe for both cars (MOBIL's safety criterion, Kesting, Treiber and
//Helbing 2007), that fits the link; a car part way across follows the car ahead in both lanes
//followTurns a car follows one turning off its lane until that one's tail is through the junction
//oneIntoLane a lane beyond a junction is one car's from its commit until it is on its way into it
//pathClear a car goes into a junction only when its way through it is clear of everyone's way there and body
//throughShort onto a link too short to wait on only when it can go on through the junction at its end
//crossTurns two at the line each turning across the other's lane: the one waiting longer goes first
//unjam a ring of vehicles each waiting on the next comes apart: the one in the way (or behind) backs up a
//little, or, waiting on each other's rules only, the one waiting longest goes; and a car that has
//given way at its line for PATIENCE seconds goes when its way is clear
// Without them (today's grid), a car changing lanes still never drives into a car ahead of it in either lane, nor
// one behind into it, nor drifts into the side of one beside it: limits that bind only within GRID_SIDE of contact;
// and two changing into one lane in the same step see each other (a changer is in its new lane's list at once), and a
// car committing to a junction gives back the box it held behind it. So the grid drives as before wherever none of
// these happened (Seam 2's today-traffic run: with its signals, the same to the bit).
// and per link: sPast, zIn0, zIn1, outGap (where its zebras lie), laneTurns (OSM turn:lanes), busOnly (a lane cars may
// not use now), busLane (where buses keep), stopSign (stop, then go when clear), giveWay (a roundabout entry: give
// way to the circle), priority (going round a roundabout: on once the junction is clear, without taking turns), blockAt (a closure across it), closed, and no moves at all (an exit: the road runs on beyond
// the map, so cars leave there).
import { edgePointInto, CROSS_GAP, CROSS_LEN, STOP_BACK } from "./geometry.js";

const S0 = 2.0;          // metres kept to the car ahead when stopped
const TIME_GAP = 1.1;    // seconds kept to the car ahead when moving
const BRAKE = 2.8;       // comfortable braking, m/s2
const TURN_SPEED = 5.5;  // m/s through a turn
const ENTRIES_KEPT = 400;
const NO_SIGNAL_TURN = 8;  // without signals, a busy junction serves one axis at most this long while the other waits
const ZEBRA_MARGIN = 0.4;  // a car's front stops this far before a busy zebra it drives straight onto
const TURN_MARGIN = 1.6;   // and this far before the zebra of the road it turns into (the body swings)
const CLAIM_REACH = 2.5;   // a moving car claims a zebra this far ahead, plus a second and a half of travel
const CARS_TURN = 5;       // seconds a car waits at a busy zebra (signals off) before it claims its turn
// 
const SIGNAL_AMBER = 3;    // seconds of amber at the end of a green (the real signals' plan, src/real/signals.js
                           // SIGNAL_PLAN.amber; the engine never reads that module)
export const PERSON_MARGIN = 0.25; // metres a vehicle keeps from anyone on the road besides their body
export const PEOPLE_LEVEL_M = 2;  // a vehicle this far over the ground is on a deck, over the people, not among them
const B_SAFE = 4;          // m/s2: the hardest a lane change may make it or its new follower brake (MOBIL's b_safe)
const DRIFTING = 0.05;     // metres off its lane's middle: a vehicle still moving across into it
const SIDE_KEEP = 0.4;     // metres a car keeps, bumper to bumper, from a car ahead of it in the lane it leaves or joins
const GRID_SIDE = [0.2, 0.25]; // without the guard (today's grid): within this of that car it is held, this far back
const PATH_STEP = 1.5;     // metres between the poses of a way through a junction
const PATH_LOOK = 6;       // metres before its line (and its braking distance) a car checks its way through
const TURN_AHEAD = 1.5;    // metres ahead of the end of its link a turn must join the next one
const TURN_SKIP = [0.5, 15]; // metres a turn moves its join along the next link at a time, and at most
const UNJAM_S = 1.5;       // seconds a ring of vehicles waits on each other before one makes room
const BACK_SPEED = 0.6;    // m/s, backing up to make room
const BACK_MAX = 6;        // metres backed up at most, until it has driven on again
const BACK_DEPTH = 4;      // vehicles close behind that back up first, to make room together
const RING_MAX = 8;        // the longest ring of waits looked for
const YIELD_GAP = 0.8;     // metres kept from the one it backed up for, until that one has moved YIELD_MOVED
const YIELD_MOVED = 2;
const YIELD_S = 10;        // or for at most this long
const PATIENCE = 20;       // seconds of giving way at its line before a driver goes when its way is clear
const TOKEN_S = 5;         // seconds a ring waiting on rules only lets the one waiting longest go

function quad(p0, c, p2) {
  let len = 0, px = p0[0], pz = p0[1];
  for (let i = 1; i <= 10; i++) {
    const t = i / 10, u = 1 - t;
    const x = u * u * p0[0] + 2 * u * t * c[0] + t * t * p2[0], z = u * u * p0[1] + 2 * u * t * c[1] + t * t * p2[1];
    len += Math.hypot(x - px, z - pz); px = x; pz = z;
  }
  return { p0, c, p2, len: Math.max(len, 0.5), skip: 0 };
}

// a point and unit tangent of the curve at t, written into out [x, z, tx, tz]
function quadInto(out, q, t) {
  const { p0, c, p2 } = q, u = 1 - t;
  out[0] = u * u * p0[0] + 2 * u * t * c[0] + t * t * p2[0];
  out[1] = u * u * p0[1] + 2 * u * t * c[1] + t * t * p2[1];
  const tx = 2 * u * (c[0] - p0[0]) + 2 * t * (p2[0] - c[0]), tz = 2 * u * (c[1] - p0[1]) + 2 * t * (p2[1] - c[1]);
  const n = Math.hypot(tx, tz) || 1;
  out[2] = tx / n; out[3] = tz / n;
  return out;
}

// does a body (centre cx, cz, heading fx, fz, half length hl, half width hw), grown by m, touch
// the box [x0, z0, x1, z1]? (separating axes)
export function bodyTouches(cx, cz, fx, fz, hl, hw, r, m) {
  hl += m; hw += m;
  const ex = Math.abs(fx) * hl + Math.abs(fz) * hw, ez = Math.abs(fz) * hl + Math.abs(fx) * hw;
  if (cx + ex <= r[0] || cx - ex >= r[2] || cz + ez <= r[1] || cz - ez >= r[3]) return false;
  const rx = -fz, rz = fx;
  for (let axis = 0; axis < 2; axis++) {
    const ax = axis ? rx : fx, az = axis ? rz : fz, h = axis ? hw : hl;
    let lo = Infinity, hi = -Infinity;
    for (let k = 0; k < 4; k++) {
      const p = ((k & 1 ? r[2] : r[0]) - cx) * ax + ((k & 2 ? r[3] : r[1]) - cz) * az;
      if (p < lo) lo = p; if (p > hi) hi = p;
    }
    if (hi <= -h || lo >= h) return false;
  }
  return true;
}

const GRID_AXES = ["ns", "ew"];
const gridDir = (out, e) => { out[0] = e.dx; out[1] = e.dz; return out; };
// where a link's zebras lie: the grid's from its fixed sizes, a real link's its own ()
const past = e => e.sPast ?? (e.sIn + CROSS_GAP + CROSS_LEN);
const zIn0 = e => e.zIn0 ?? (e.sStop + STOP_BACK);
const zIn1 = e => e.zIn1 ?? (e.sOut - CROSS_GAP);
const outGap = e => e.outGap ?? CROSS_GAP;

// speedLimit (m/s): no vehicle wants to go faster (the real Midtown's 25 mph); without it, each kind's own pace
export function createSim(net, { rnd, kinds, crosswalks = 0, speedLimit = 0 }) {
  const pointInto = net.pointInto || edgePointInto;
  const dirInto = net.dirInto || gridDir;
  const rules = net.rules || {};
  const vehicles = [];
  const entries = [];
  // lane lists: vehicles by edge and lane, sorted by position, rebuilt each step in place
  const lists = Array.from({ length: net.edges.length * 8 }, () => []);
  const used = [];  // which lane lists hold anyone this step
  // vehicles on each edge (not turning), kept as they come and go, for placing new ones
  const onEdge = net.edges.map(() => []);
  // (rules.crossLanes): the vehicles turning off each edge now, and the lanes committed to in this step (
  // rules.oneIntoLane: and by anyone committed and not yet turning)
  const turning = net.edges.map(() => []);
  const committedNow = new Set();
  const boxes = new Map(); // node -> { axes, inside (cars inside by axis), serve (axis given way, no signals), since, want, now }
  const claims = new Uint8Array(Math.max(crosswalks, net.edges.reduce((m, e) => Math.max(m, e.cwIn + 1, e.cwOut + 1), 0)));
  const busAtStop = {};   // stop id -> a bus is standing at it
  let nextId = 1, time = 0, exits = 0;
  // spawn pools, worked out once
  const pools = new Map();
  const poolOf = bus => {
    if (!pools.has(bus)) {
      // (never on a roundabout's circle, whose short links fill at once)
      const edges = (bus ? net.edges.filter(e => e.busRoute) : net.edges).filter(e => !e.priority);
      // cumulative lane length, so a weighted pick is a binary search
      const cum = new Float64Array(edges.length);
      let total = 0;
      edges.forEach((e, i) => { total += Math.max(0, e.sStop - e.sIn) * e.lanes.length; cum[i] = total; });
      pools.set(bus, { edges, cum, total });
    }
    return pools.get(bus);
  };

  const box = node => {
    let b = boxes.get(node);
    if (!b) {
      const axes = net.axesAt ? [...net.axesAt(node)] : [...GRID_AXES];
      boxes.set(node, b = { axes, inside: Object.fromEntries(axes.map(a => [a, 0])), serve: null, since: 0,
        want: Object.fromEntries(axes.map(a => [a, false])), now: Object.fromEntries(axes.map(a => [a, false])) });
    }
    return b;
  };
  // an approach the junction did not know (a data slip): it joins the turns from now on
  const axisOf = (b, axis) => { if (!(axis in b.inside)) { b.axes.push(axis); b.inside[axis] = 0; b.want[axis] = b.now[axis] = false; } return axis; };
  // cars inside the junction from any other approach
  function othersInside(b, axis) { let n = 0; for (const a of b.axes) if (a !== axis) n += b.inside[a]; return n; }
  const key = (e, lane) => e.index * 8 + lane;

  // where a vehicle sits in its lane list: on an edge its s; in a turn, it already belongs to
  // the lane it is turning into, behind that edge's start
  const posOf = v => (v.turn ? v.turn.to.sIn + v.turn.q.skip - (v.turn.q.len - v.turn.u) : v.s);
  const laneOf = v => (v.turn ? key(v.turn.to, v.turn.toLane) : key(v.e, v.lane));

  const byPos = (a, b) => a.pos - b.pos;
  function rebuildLists() {
    for (const k of used) lists[k].length = 0;
    used.length = 0;
    for (const v of vehicles) {
      v.pos = posOf(v);
      const k = laneOf(v);
      if (!lists[k].length) used.push(k);
      lists[k].push(v);
      // changing lanes, it is in the lane it leaves too, until clear of it
      if (v.ghost >= 0 && !v.turn) { const g = key(v.e, v.ghost); if (!lists[g].length) used.push(g); lists[g].push(v); }
    }
    for (const k of used) {
      const l = lists[k];
      if (l.length > 1) l.sort(byPos);
      for (let i = 0; i < l.length; i++) if (!(l[i].ghost >= 0) || laneOf(l[i]) === k) l[i].idx = i;
    }
  }

  // ---- route choice ---------------------------------------------------------------------
  // may v use lane of e? (not a bus lane in its hours, unless it is a bus)
  const laneOk = (v, e, lane) => !e.busOnly || v.bus || !e.busOnly[lane];
  // the kerb-side lane v may turn right from, and the left-most (a bus lane in its hours is not v's)
  function kerbLane(v, e) { if (!e.busOnly) return 0; for (let l = 0; l < e.lanes.length; l++) if (laneOk(v, e, l)) return l; return 0; }
  // may v make a move of `type` from `lane` of e? (the lane's OSM turn:lanes, where the way is tagged)
  function laneTurns(v, e, lane, type) {
    if (e.laneTurns) return e.laneTurns[lane].includes(type);
    if (type === "straight") return true;
    return type === "right" ? lane === kerbLane(v, e) : lane === e.lanes.length - 1;
  }
  function laneFor(e, type, lane, onlyTurns, v) {
    if (e.laneTurns || e.busOnly) {
      if ((onlyTurns && !e.laneTurns) || (laneTurns(v, e, lane, type) && laneOk(v, e, lane))) return lane;
      let best = lane, bestD = Infinity;
      for (let l = 0; l < e.lanes.length; l++) {
        if (!laneOk(v, e, l) || !laneTurns(v, e, l, type)) continue;
        if (Math.abs(l - lane) < bestD) { bestD = Math.abs(l - lane); best = l; }
      }
      return best;
    }
    if (onlyTurns || type === "straight") return lane;
    return type === "right" ? 0 : e.lanes.length - 1;
  }

  // a link v may not drive into: closed, or every lane of it a bus lane in its hours (v not a bus)
  const shut = (v, f) => f.closed || (!!f.busOnly && !v.bus && f.busOnly.every(Boolean));

  // pick the next move at the end of edge e for vehicle v, and the lane it needs for it
  // (only: the moves it may make, when it came onto a link too short to stand on: those it checked it could make)
  function plan(v, only = null) {
    const e = v.e;
    if (!e.moves.length) { v.next = null; v.wantLane = v.lane; v.exitAhead = true; return; } // an exit
    const onlyTurns = !e.moves.some(m => m.type === "straight");
    const room = e.sStop - v.s;
    const options = [];
    const open = e.moves.some(m => !shut(v, m.to));
    for (const m of e.moves) {
      if (only && !only.includes(m)) continue;
      if (open && shut(v, m.to)) continue; // never into a closed street (or a bus-only one) while there is another way
      const need = laneFor(e, m.type, v.lane, onlyTurns, v);
      const changes = Math.abs(need - v.lane);
      if (changes * 32 + 12 > room && changes > 0) continue; // no time to change lanes
      let w = m.type === "straight" ? 3 : 1;
      // going round a roundabout, most cars leave it at the next way off (so the circle never fills with cars
      // going round and round)
      if (e.priority) w = m.to.priority ? 1 : 5;
      // steer around queues: a road already full of cars is less inviting
      let queued = 0;
      for (let l = 0; l < m.to.lanes.length; l++) queued += lists[key(m.to, l)].length;
      w /= 1 + 4 * queued / (m.to.len * m.to.lanes.length / 40);
      if (v.bus) {
        if (e.busRoute && m.type === "straight") w = 60;
        else if (m.to.busRoute) w = 20;
      }
      options.push({ m, need, w });
    }
    if (!options.length) for (const m of e.moves) if ((!only || only.includes(m)) && (!open || !shut(v, m.to))) options.push({ m, need: laneFor(e, m.type, v.lane, onlyTurns, v), w: 1 });
    let r = rnd() * options.reduce((t, o) => t + o.w, 0), pick = options[0];
    for (const o of options) if ((r -= o.w) <= 0) { pick = o; break; }
    const m = pick.m;
    let want = pick.need;
    // straight on: now and then drift one lane over, for a lively road (buses keep the kerb)
    if (m.type === "straight" && !onlyTurns) {
      if (v.bus && (e.busLane !== undefined || e.avenue)) want = e.busLane ?? 0;
      else if (rnd() < 0.2 && room > 50) {
        const drift = Math.max(0, Math.min(e.lanes.length - 1, want + (rnd() < 0.5 ? -1 : 1)));
        if (laneOk(v, e, drift) && (!e.laneTurns || laneTurns(v, e, drift, "straight"))) want = drift;
      }
    }
    v.wantLane = want;
    v.next = { m, toLane: 0, chord: 0, sweep: null };
    // no way straight on means the real road runs on beyond the map: most cars leave there
    // (when nobody is watching that spot), so the island is not a closed loop (the real map has its own exits)
    v.exitAhead = !rules.ownExits && onlyTurns && rnd() < 0.85;
    setTarget(v);
  }

  // the lane on the next edge, given the lane v ends up in, and the straight-line distance
  // through the junction (never longer than the curve, so stopping on it is safe)
  const pa = [0, 0], pb = [0, 0];
  function setTarget(v) {
    if (!v.next) return;
    const { m } = v.next, n = m.to.lanes.length, f = m.to;
    let to = m.type === "right" ? 0 : m.type === "left" ? n - 1 : Math.min(v.lane, n - 1);
    if (f.busOnly && !laneOk(v, f, to)) to = m.type === "left" ? n - 1 : kerbLane(v, f); // never into a bus lane
    v.next.toLane = to;
    pointInto(pa, v.e, v.e.sOut, v.e.lanes[v.lane]);
    pointInto(pb, m.to, m.to.sIn, m.to.lanes[v.next.toLane]);
    v.next.chord = Math.hypot(pb[0] - pa[0], pb[1] - pa[1]);
    v.next.sweep = null;
  }

  // the other zebras of the junction ahead that v's body would swing over on its way through
  // (a long bus turning swings its tail across a third leg), worked out once per plan
  const sweepPose = [0, 0, 0, 0];
  function sweepOf(v) {
    if (v.next.sweep) return v.next.sweep;
    const e = v.e, f = v.next.m.to;
    const q = turnCurve(v, e.lanes[v.lane]);
    const out = [];
    const legs = net.legs ? net.legs(e.to) : null, node = legs ? 0 : net.nodeIndex.get(e.to);
    const n = legs ? legs.length : 4;
    for (let leg = 0; leg < n; leg++) {
      const cw = legs ? legs[leg] : node * 4 + leg;
      if (cw === e.cwIn || cw === f.cwOut) continue;
      for (let i = 0; i <= 8; i++) {
        quadInto(sweepPose, q, i / 8);
        const hit = net.touches ? net.touches(cw, sweepPose[0], sweepPose[1], sweepPose[2], sweepPose[3], v.L / 2, v.W / 2, 0.4)
          : bodyTouches(sweepPose[0], sweepPose[1], sweepPose[2], sweepPose[3], v.L / 2, v.W / 2, net.zebras[cw], 0.4);
        if (hit) { out.push(cw); break; }
      }
    }
    v.next.sweep = out;
    return out;
  }

  function compatible(v) {
    const e = v.e, m = v.next.m;
    // a lane the data lets make no move at all here makes the one it was given (never a deadlock)
    if (e.laneTurns || e.busOnly) return (!e.laneTurns && !e.moves.some(x => x.type === "straight")) || laneTurns(v, e, v.lane, m.type)
      || !e.moves.some(x => laneTurns(v, e, v.lane, x.type));
    if (!e.moves.some(x => x.type === "straight")) return true;
    if (m.type === "straight") return true;
    return m.type === "right" ? v.lane === 0 : v.lane === e.lanes.length - 1;
  }

  // when a car reaches its stop line in the wrong lane, it goes straight (or any move it can)
  function replanFromLane(v) {
    const e = v.e;
    const ok = e.laneTurns || e.busOnly ? e.moves.filter(m => laneTurns(v, e, v.lane, m.type) && (!m.to.closed || e.moves.every(x => x.to.closed)))
      : e.moves.filter(m => m.type === "straight" || (m.type === "right" ? v.lane === 0 : v.lane === e.lanes.length - 1));
    if (!ok.length) return false;
    v.next = { m: ok[Math.floor(rnd() * ok.length)], toLane: 0, chord: 0, sweep: null };
    v.wantLane = v.lane;
    setTarget(v);
    return true;
  }

  // ---- placing and removing -------------------------------------------------------------
  function turnCurve(v, lat = v.lat) {
    const e = v.e, { m, toLane } = v.next, f = m.to;
    const p0 = pointInto([0, 0], e, e.sOut, lat), p2 = pointInto([0, 0], f, f.sIn, f.lanes[toLane]);
    if (net.turnControl) {
      // where the next link starts level with or behind the end of this one (the map's pieces overlap there, at
      // Columbus Circle's exits, links that run straight on), the turn joins it further along, where it is ahead: a
      // turn never doubles back (before, a car swung round half a circle in a few metres there, its tail into the car
      // behind, and both stood for ever)
      let skip = 0;
      const most = Math.max(0, Math.min(TURN_SKIP[1], f.sStop - f.sIn - 0.5));
      while ((p2[0] - p0[0]) * e.dx + (p2[1] - p0[1]) * e.dz < TURN_AHEAD && skip + TURN_SKIP[0] <= most) { skip += TURN_SKIP[0]; pointInto(p2, f, f.sIn + skip, f.lanes[toLane]); }
      const q = quad(p0, net.turnControl(e, f, p0, p2), p2);
      q.skip = skip;
      return q;
    }
    const dot = e.dx * f.dx + e.dz * f.dz;
    let c;
    if (dot > 0.5) c = [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
    else { const k = (p2[0] - p0[0]) * e.dx + (p2[1] - p0[1]) * e.dz; c = [p0[0] + e.dx * k, p0[1] + e.dz * k]; }
    return quad(p0, c, p2);
  }

  const qp = [0, 0, 0, 0], ep = [0, 0], ed = [0, 0];
  function place(v) {
    if (v.turn) {
      quadInto(qp, v.turn.q, Math.min(1, v.turn.u / v.turn.q.len));
      v.x = qp[0]; v.z = qp[1]; v.dx = qp[2]; v.dz = qp[3];
      return;
    }
    const e = v.e;
    pointInto(ep, e, v.s, v.lat);
    dirInto(ed, e, v.s);
    // heading follows the motion, so a lane change shows as a gentle slant
    const fx = ed[0] * v.v - ed[1] * v.latV, fz = ed[1] * v.v + ed[0] * v.latV;
    const n = Math.hypot(fx, fz);
    v.x = ep[0]; v.z = ep[1];
    if (n > 0.05) { v.dx = fx / n; v.dz = fz / n; }
    else if (!rules.guard) { v.dx = ed[0]; v.dz = ed[1]; }
    // (rules.guard): standing, it keeps its heading. Before, a car that stopped part way across into another lane
    // swung straight in one step, a turn the guard never checked, and its corner could swing into the car beside it
  }

  // try to put a new vehicle of `kind` on a random lane spot that `where(x, z)` accepts
  function spawn(kind, where, tries = 24) {
    const spec = kinds.spec[kind];
    const { edges: pool, cum, total } = poolOf(!!spec.bus);
    if (!pool.length) return null;
    for (let k = 0; k < tries; k++) {
      const r = rnd() * total;
      let a = 0, b = pool.length - 1;
      while (a < b) { const m = (a + b) >> 1; if (cum[m] < r) a = m + 1; else b = m; }
      const e = pool[a];
      const lane = spec.bus ? (e.busLane ?? 0) : Math.floor(rnd() * e.lanes.length);
      if (e.busOnly && !spec.bus && e.busOnly[lane]) continue; // a bus lane in its hours is for buses
      if (e.closed) continue;
      const lo = past(e) + spec.L / 2 + 2, hi = e.sStop - spec.L / 2 - 4;
      if (hi <= lo) continue;
      const s = lo + rnd() * (hi - lo);
      if (e.blockAt != null && s + spec.L / 2 + 3 > e.blockAt && s - spec.L / 2 < e.blockAt + 3) continue;
      pointInto(ep, e, s, e.lanes[lane]);
      const x = ep[0], z = ep[1];
      if (!where(x, z)) continue;
      // room in that lane, ahead and behind (only the cars on this edge can be in the way)
      let ahead = Infinity, aheadV = 0, clash = false;
      for (const o of onEdge[e.index]) {
        if (Math.abs(o.lat - e.lanes[lane]) > 2.2) continue;
        const d = o.s - s, need = (o.L + spec.L) / 2 + 7;
        if (Math.abs(d) < need) { clash = true; break; }
        if (d > 0 && d < ahead) { ahead = d - (o.L + spec.L) / 2; aheadV = o.v; }
      }
      if (clash) continue;
      if (rules.guard) { // nor touching anyone near, in any lane or turn
        dirInto(ed, e, s);
        if (vehicles.some(o => Math.abs(o.x - x) < 16 && Math.abs(o.z - z) < 16
          && bodiesTouch(x, z, ed[0], ed[1], spec.L / 2 + 0.6, spec.W / 2 + 0.3, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2))) continue;
      }
      const v = {
        id: nextId++, kind, L: spec.L, W: spec.W, bus: !!spec.bus, tint: rnd(),
        vmax: speedLimit ? Math.min(speedLimit, spec.vmax * (0.88 + rnd() * 0.24)) : spec.vmax * (0.88 + rnd() * 0.24), accel: spec.accel,
        e, lane, wantLane: lane, lat: e.lanes[lane], latV: 0, s, v: 0, acc: 0, turn: null, next: null,
        committed: false, gone: false, exitAhead: false, occ: null, dwell: 0, dwellFor: 8, served: null, stuck: 0,
        x, z, dx: e.dx, dz: e.dz, pos: s, idx: 0, yieldT: 0, going: false, col: null, halted: false, waitFor: "",
        servedAlong: -Infinity, atStop: null, ghost: -1, through: null, lineT: 0, softT: 0, token: -1, gapWait: false, waitsOn: null, waitBody: false, hit: null, blockT: 0, backed: 0, backing: false, yieldTo: null, yieldAt: [0, 0, 0],
      };
      if (rules.guard) { v.dx = ed[0]; v.dz = ed[1]; } // heading along its lane where it is (it keeps it standing)
      // start at a speed that suits the gap ahead
      v.v = Math.min(v.vmax * 0.8, Math.sqrt(Math.max(0, 2 * BRAKE * (Math.min(ahead, 80) - S0))) + aheadV * 0.5);
      plan(v);
      vehicles.push(v);
      onEdge[e.index].push(v);
      place(v);
      return v;
    }
    return null;
  }

  function leaveEdge(v) {
    const l = onEdge[v.e.index], i = l.indexOf(v);
    if (i >= 0) { l[i] = l[l.length - 1]; l.pop(); }
  }

  function remove(v) {
    releaseBox(v);
    if (!v.turn) leaveEdge(v);
    else if (rules.crossLanes) { const l = turning[v.e.index], i = l.indexOf(v); if (i >= 0) { l[i] = l[l.length - 1]; l.pop(); } }
    const i = vehicles.indexOf(v);
    if (i >= 0) vehicles.splice(i, 1);
  }

  function releaseBox(v) {
    if (!v.occ) return;
    const b = box(v.occ.node);
    b.inside[v.occ.axis] = Math.max(0, b.inside[v.occ.axis] - 1);
    v.occ = null;
  }

  // ---- one step -------------------------------------------------------------------------
  // gap (bumper to bumper) and speed of whatever is ahead of v: another car, or nothing
  const lead = { gap: Infinity, speed: 0, who: null };
  function leaderOf(v) {
    lead.gap = Infinity; lead.speed = 0; lead.who = null;
    const list = lists[laneOf(v)];
    const ahead = list[v.idx + 1];
    if (ahead) { lead.gap = ahead.pos - v.pos - (ahead.L + v.L) / 2; lead.speed = ahead.v; lead.who = ahead; return lead; }
    if (!v.turn && v.next) {
      // past the end of this edge: the last car in the lane it turns into
      const { m, toLane } = v.next;
      const nl = lists[key(m.to, toLane)];
      if (nl.length) {
        // through the box is about the distance to the junction centre and out again
        const first = nl[0];
        lead.gap = (v.e.len - v.s) + first.pos - (first.L + v.L) / 2; lead.speed = first.v; lead.who = first;
      }
    }
    if (rules.followTurns) followTurning(v);
    return lead;
  }
  // (rules.followTurns): a vehicle turning off v's lane (or, in a turn, ahead of v on the way out of the same lane)
  // is still in front of v until its tail is through the junction, whichever street it turns into: v follows it, so
  // its tail has room to swing (before, the car behind drove up to its bumper and the turn could not swing out)
  function followTurning(v) {
    const from = v.turn ? v.turn.fromLane : v.lane, list = turning[v.e.index];
    for (let i = 0; i < list.length; i++) {
      const o = list[i];
      if (o === v || o.turn.fromLane !== from) continue;
      const along = v.turn ? o.turn.u - v.turn.u : (v.e.sOut - v.s) + o.turn.u;
      if (along <= 0 || o.turn.u > o.turn.q.len + o.L) continue;
      const gap = along - (o.L + v.L) / 2;
      if (gap < lead.gap) { lead.gap = gap; lead.speed = o.v; lead.who = o; }
    }
  }

  // the nearest vehicle ahead on v's link whose body v would run into, its offset across the link within half
  // their two widths (and `m` more), bumper to bumper, or Infinity: a car part way across into another lane, either
  // way, is in front of the cars behind it in both (the lanes' lists hold it in one). Before, a car changing lanes
  // followed only the car ahead in its new lane and ran up to a car standing in the lane it was leaving, or the car
  // behind it there ran into it. (Two in one lane, both in its middle, the lane's list orders already.)
  const drifting = o => Math.abs(o.lat - o.e.lanes[o.lane]) >= DRIFTING;
  // how far a vehicle's body reaches along its link and across it, its heading slanted from the link's by a lane
  // change: [half along, half across]
  const reach = [0, 0], rd = [0, 0];
  function reachOf(o) {
    dirInto(rd, o.e, o.s);
    const sin = Math.min(1, Math.abs(o.dx * rd[1] - o.dz * rd[0])), cos = Math.sqrt(1 - sin * sin);
    reach[0] = o.L / 2 * cos + o.W / 2 * sin; reach[1] = o.W / 2 * cos + o.L / 2 * sin;
    return reach;
  }
  function sideGap(v, m) {
    if (v.turn) return Infinity;
    let best = Infinity;
    const dv = drifting(v);
    reachOf(v);
    const va = reach[0], vw = reach[1];
    for (const o of onEdge[v.e.index]) {
      if (o === v || o.s <= v.s || (o.lane === v.lane && !dv && !drifting(o))) continue;
      reachOf(o);
      if (Math.abs(o.lat - v.lat) >= vw + reach[1] + m) continue;
      const g = o.s - v.s - va - reach[0];
      if (g < best) { best = g; sideLead.speed = o.v; sideLead.who = o; }
    }
    return best;
  }
  const sideLead = { speed: 0, who: null };
  // would v, drifting `step` across its link, run into the side of a vehicle beside it (not touching it now)?
  function besideAfter(v, step) {
    reachOf(v);
    const va = reach[0], vw = reach[1];
    for (const o of onEdge[v.e.index]) {
      if (o === v) continue;
      reachOf(o);
      if (Math.abs(o.s - v.s) >= va + reach[0]) continue;
      const w = vw + reach[1];
      if (Math.abs(o.lat - v.lat - step) < w && Math.abs(o.lat - v.lat) >= w) return true;
    }
    return false;
  }

  // may v's front cross its stop line now? (signal or give-way, room beyond, right lane, the
  // zebra just ahead empty)
  // why v waits at its line (the hover card): "" when it may go
  function mayEnter(v, env, atLine) {
    const e = v.e;
    // in the wrong lane for its turn: keep trying to change lanes, or go another way once at the line
    if (!compatible(v) && !(atLine && replanFromLane(v))) return (v.waitFor = "a lane change", false);
    if (env.busy && env.busy[e.cwIn]) return (v.waitFor = "people on the crossing", false);
    if (env.busy) { const sw = sweepOf(v); for (let i = 0; i < sw.length; i++) if (env.busy[sw[i]]) return (v.waitFor = "people on the crossing", false); }
    const { m, toLane } = v.next;
    const nl = lists[key(m.to, toLane)];
    if (nl.length) {
      const last = nl[0];
      if (last.pos - last.L / 2 < past(m.to) + v.L + 1.5) { v.waitsOn = last; return (v.waitFor = "room beyond the junction", false); } // no room: don't block the box
    }
    if (m.to.blockAt != null && m.to.blockAt < past(m.to) + v.L + 2) return (v.waitFor = "a closure", false);
    if (e.stopSign && !v.halted) return (v.waitFor = "the stop sign", false); // stop, then go when clear
    if (rules.throughShort) { v.through = null; if (tooShort(v, m.to) && !throughOk(v, m.to, toLane, env)) return (v.waitFor = "room to go through the junction ahead", false); }
    const light = env.light ? env.light(e.to, e.axis) : null;
    // a big real junction takes longer to clear than its all red, so a green waits for the box to empty of the
    // approaches before it (the grid's boxes clear within the all red)
    // (rules.unjam): waiting at its line longer than PATIENCE for others to go first (to empty the junction, to come
    // round, to turn across it), it goes when its way is clear, as a driver at last pulls out: the guard still keeps
    // everyone apart (before, an entry to Columbus Circle at the top lever could wait for ever for a gap)
    const bold = rules.unjam && (v.softT > PATIENCE || v.token > time);
    if (light && light.go && rules.clearBox && !bold && othersInside(box(e.to), axisOf(box(e.to), e.axis)) > 0) {
      if (rules.unjam) v.waitsOn = (inBox.get(e.to) || []).find(o => o.occ && o.occ.node === e.to && o.occ.axis !== e.axis) || null;
      return (v.waitFor = "cars in the junction", false);
    }
    if (rules.crossLanes && !crossingClear(v, m, toLane, bold)) { v.waitsOn = held; return (v.waitFor = "a car crossing its lane", false); }
    if (rules.pathClear && (atLine || e.sStop - v.s - v.L / 2 < PATH_LOOK + v.v * v.v / (2 * BRAKE)) && !pathClear(v, bold)) { v.waitsOn = held; return (v.waitFor = "a car on its way through the junction", false); }
    if (light) return light.go ? (v.waitFor = "", true) : (v.waitFor = "the red light", false);
    // no signals: the zebra it turns into must be empty too, so it never waits in the box
    if (env.busy && env.busy[m.to.cwOut]) return (v.waitFor = "people on the crossing", false);
    // a roundabout's entry gives way to the cars going round, and goes only with room for two beyond, so the
    // circle never fills; the cars going round go on
    if (e.giveWay && !bold && circling(e)) return (v.waitFor = "cars going round", false);
    if (e.giveWay && nl.length && nl[0].pos - nl[0].L / 2 < past(m.to) + 2 * (v.L + S0) + 3) return (v.waitFor = "room on the circle", false);
    // going round: on, unless an entering car is still in the junction (it never waits its turn otherwise)
    if (e.priority) { const b = box(e.to); return othersInside(b, axisOf(b, e.axis)) > 0 && !bold ? (v.waitFor = "cars in the junction", false) : (v.waitFor = "", true); }
    // give way to anyone in the junction from the other axis, and take turns
    const b = box(e.to);
    if (othersInside(b, axisOf(b, e.axis)) > 0 && !bold) return (v.waitFor = "cars in the junction", false);
    if (b.serve === null || b.serve === e.axis || bold) return (v.waitFor = "", true);
    return (v.waitFor = "its turn", false);
  }
  // (rules.crossLanes): may v turn now without crossing another lane of its link where a car is at the line or in
  // its own turn, and does no one cross v's lane in a turn under way; and has no one committed to its lane this step?
  function crossingClear(v, m, toLane, bold = false) {
    const e = v.e, n = e.lanes.length;
    held = null;
    if (committedNow.has(key(m.to, toLane))) return false;
    if (bold) return true;
    if (m.type !== "straight") {
      const lo = m.type === "right" ? 0 : v.lane + 1, hi = m.type === "right" ? v.lane : n;
      for (let l = lo; l < hi; l++) {
        for (const o of lists[key(e, l)]) {
          if (o === v || o.turn) continue;
          if (o.s + o.L / 2 > e.sStop - 8 - o.v * 2 && o.s - o.L / 2 < e.sOut) {
            // (rules.crossTurns): two at the line each turning across the other's lane (a link with no way straight
            // on lets either lane turn either way) waited for each other for ever: the one waiting longer goes first,
            // and a seeded draw of each vehicle's settles a tie
            if (rules.crossTurns && !o.committed && crossesLane(o, v.lane) && first(v, o)) continue;
            held = o; return false;
          }
        }
      }
    }
    for (const o of turning[e.index]) {
      const t = o.turn;
      if (t.type === "straight" || t.u > t.q.len * 0.9) continue;
      if (t.type === "right" ? v.lane < t.fromLane : v.lane > t.fromLane) { held = o; return false; }
    }
    return true;
  }
  let held = null; // the vehicle crossingClear() or pathClear() last found in the way (unjam())
  // does o's coming turn cross `lane` of its link?
  const crossesLane = (o, lane) => !!o.next && o.next.m.type !== "straight" && (o.next.m.type === "right" ? lane < o.lane : lane > o.lane);
  // of two waiting on each other, does v go first? (longer at its line, then the lower of a seeded draw, then the
  // older); both ask, and get the one answer
  const first = (v, o) => (v.lineT !== o.lineT ? v.lineT > o.lineT : v.tint !== o.tint ? v.tint < o.tint : v.id < o.id);
  // (rules.throughShort): a link so short that v's front would be past its stop line as soon as v is on it (Broadway's
  // bow ties, a dual carriageway's median: two junctions a few metres apart): v goes onto it only when it can go on
  // through the junction at its end without stopping (that junction's light green for long enough, nobody else's cars
  // in it, room beyond), and is in that junction as soon as it is on the link. Before, a bus stood on such a link at
  // its red with its nose in the junction ahead, and the cars it stood across waited for it as it waited for them.
  const tooShort = (v, f) => f.moves.length > 0 && f.sStop - f.sIn < v.L / 2 + 1;
  //may v make a move of `type` from `lane` of f? (as compatible: a lane the data lets make no move makes any)
  function moveFromLane(v, f, lane, type) {
    if (f.laneTurns || f.busOnly) return laneTurns(v, f, lane, type) || !f.moves.some(x => laneTurns(v, f, lane, x.type));
    if (type === "straight" || !f.moves.some(x => x.type === "straight")) return true;
    return type === "right" ? lane === 0 : lane === f.lanes.length - 1;
  }
  //the lane of m.to a move from `lane` goes into (as setTarget)
  function laneInto(v, m, lane) {
    const f = m.to, n = f.lanes.length;
    let to = m.type === "right" ? 0 : m.type === "left" ? n - 1 : Math.min(lane, n - 1);
    if (f.busOnly && !laneOk(v, f, to)) to = m.type === "left" ? n - 1 : kerbLane(v, f);
    return to;
  }
  function throughOk(v, f, lane, env) {
    if (f.stopSign || f.blockAt != null || (env.busy && env.busy[f.cwIn])) return false;
    const b = box(f.to);
    if (othersInside(b, axisOf(b, f.axis)) > 0) return false;
    const light = env.light ? env.light(f.to, f.axis) : null;
    if (light) {
      // its front over f's stop line before the amber, from where it is now, speeding up from its speed (a second to
      // spare)
      const d = Math.max(0, (v.e.sOut - v.s - v.L / 2) + (v.next ? v.next.chord : 0) + (f.sStop - f.sIn));
      const t = (Math.sqrt(v.v * v.v + 2 * v.accel * d) - v.v) / v.accel;
      if (!light.go || light.amber || light.remaining - SIGNAL_AMBER < t + 1) return false;
    } else if ((f.giveWay && circling(f)) || (!f.priority && b.serve !== null && b.serve !== f.axis)) return false;
    const ok = [];
    for (const m of f.moves) {
      if (shut(v, m.to) || !moveFromLane(v, f, lane, m.type) || (env.busy && env.busy[m.to.cwOut])) continue;
      const nl = lists[key(m.to, laneInto(v, m, lane))];
      if (nl.length && nl[0].pos - nl[0].L / 2 < past(m.to) + v.L + 1.5) continue;
      ok.push(m);
    }
    if (!ok.length) return false;
    v.through = ok;
    return true;
  }
  // (rules.pathClear): does v's way through the junction ahead (to its stop line, round its turn and its length on
  // into the next link) stay clear of the way still ahead of everyone in that junction now (committed to it or turning
  // through it)? A car following another out of the same lane is left to follow it. Before, two cars whose ways
  // through a junction crossed or ran together (a lane ending there, lanes that move across a narrow junction, a turn
  // across the way of a car going straight) went at once and stood locked together, each in the other's way.
  const pathCache = new Map(); // vehicle -> its way ahead, this step
  const inBox = new Map();     // junction -> the vehicles committed to it or turning through it, this step
  function wayAhead(o, own = false) {
    const hit = !own && pathCache.get(o);
    if (hit) return hit;
    const out = [], p = [0, 0, 0, 0], d = [0, 0];
    const e = o.e;
    let q, from = 0;
    if (o.turn) { q = o.turn.q; from = o.turn.u; }
    else {
      const lat = own ? e.lanes[o.lane] : o.lat;
      for (let s = o.s; s < e.sOut; s += PATH_STEP) { pointInto(p, e, s, lat); dirInto(d, e, s); out.push(p[0], p[1], d[0], d[1]); }
      q = turnCurve(o, lat);
    }
    for (let u = from; u < q.len + PATH_STEP; u += PATH_STEP) { quadInto(p, q, Math.min(1, u / q.len)); out.push(p[0], p[1], p[2], p[3]); }
    const f = o.turn ? o.turn.to : o.next.m.to, lane = o.turn ? o.turn.toLane : o.next.toLane;
    for (let s = f.sIn + q.skip + PATH_STEP; s <= f.sIn + q.skip + o.L / 2 + 1; s += PATH_STEP) { pointInto(p, f, s, f.lanes[lane]); dirInto(d, f, s); out.push(p[0], p[1], d[0], d[1]); }
    if (!own) pathCache.set(o, out);
    return out;
  }
  function pathClear(v, bold = false) {
    held = null;
    const others = inBox.get(v.e.to) || [];
    let mine = null;
    // and nobody stands in it now (a car waiting beside it in the lane its tail swings over, on a sharp turn), unless
    //it goes now at last (unjam: the guard keeps it from touching anyone)
    const ci = Math.floor(v.x / CELL), ck = Math.floor(v.z / CELL);
    if (!bold) for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
      const list = near.get((ci + di) * 100003 + ck + dk);
      if (!list) continue;
      for (const o of list) {
        if (o === v || o.gone || others.includes(o) || (!o.turn && o.e === v.e && o.lane === v.lane) || Math.abs(liftAt(o) - liftAt(v)) > 2) continue;
        mine = mine || wayAhead(v, true);
        for (let i = 0; i < mine.length; i += 4) {
          if (bodiesTouch(mine[i], mine[i + 1], mine[i + 2], mine[i + 3], v.L / 2 + 0.1, v.W / 2 + 0.1, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) { held = o; return false; }
        }
      }
    }
    for (const o of others) {
      if (o === v || o.gone || !(o.turn || (o.committed && o.next)) || (o.e === v.e && (o.turn ? o.turn.fromLane : o.lane) === v.lane)) continue;
      if (Math.abs(liftAt(o) - liftAt(v)) > 2) continue;
      mine = mine || wayAhead(v, true);
      const way = wayAhead(o);
      for (let i = 0; i < mine.length; i += 4) for (let j = 0; j < way.length; j += 4) {
        if (bodiesTouch(mine[i], mine[i + 1], mine[i + 2], mine[i + 3], v.L / 2 + 0.1, v.W / 2 + 0.1, way[j], way[j + 1], way[j + 2], way[j + 3], o.L / 2, o.W / 2)) { held = o; return false; }
      }
    }
    return true;
  }
  // is a car going round the circle near this entry? (in the junction from the circle, or close to its line)
  function circling(e) {
    const b = box(e.to);
    for (const g of e.yieldFrom || []) {
      if (b.inside[g.axis] > 0) return true;
      for (let l = 0; l < g.lanes.length; l++) {
        const list = lists[key(g, l)];
        const front = list[list.length - 1];
        // one coming round to this junction (one standing in a queue gives the entry its gap)
        if (front && !front.turn && front.v > 0.5 && g.sOut - front.s < 14 + front.v * 1.8) return true;
      }
    }
    return false;
  }

  // the next bus stop ahead of a bus on e it has not served: the grid's one a link, or () a real link's several
  function stopAhead(v, e) {
    if (!e.busStops) return e.busStop && v.served !== e.id ? e.busStop : null;
    for (const q of e.busStops) if (v.served !== e.id || q.along > v.servedAlong) return q;
    return null;
  }

  function idm(v, gap, leadSpeed, v0) {
    const sStar = S0 + Math.max(0, v.v * TIME_GAP + v.v * (v.v - leadSpeed) / (2 * Math.sqrt(v.accel * BRAKE)));
    const free = 1 - Math.pow(v.v / Math.max(0.1, v0), 4);
    const inter = gap === Infinity ? 0 : Math.pow(sStar / Math.max(0.2, gap), 2);
    return Math.max(-9, Math.min(v.accel, v.accel * (free - inter)));
  }

  // front distance along the path to the zebra of the road v turns into
  function toExitZebra(v) {
    if (v.turn) return (v.turn.q.len - v.turn.u) + outGap(v.turn.to) - v.L / 2;
    return (v.e.sOut - v.s) + v.next.chord + outGap(v.next.m.to) - v.L / 2;
  }

  function stepVehicle(v, dt, env) {
    const e = v.e;
    // the street it meant to turn into closed while it came: it goes another way, when there is one
    if (v.next && !v.committed && !v.turn && v.next.m.to.closed && e.moves.some(x => !shut(v, x.to))) plan(v);
    let { gap, speed } = leaderOf(v);
    let vehGap = gap, vehWho = lead.who; // (the vehicle that holds it, for unjam())
    v.waitsOn = null; v.waitBody = false;
    let v0 = v.vmax;
    v.going = false;
    const busy = env.busy;
    if (v.turn) {
      v0 = Math.min(v0, TURN_SPEED + (v.next?.m?.type === "straight" ? 4 : 0));
      // somebody on the zebra of the road it turns into: wait in the junction before it
      if (busy && busy[v.turn.to.cwOut]) { const g = toExitZebra(v) - TURN_MARGIN; if (g < gap) { gap = g; speed = 0; } }
    } else {
      // slow for a coming turn
      const toEnd = e.sOut - v.s;
      if (v.next && v.next.m.type !== "straight" && toEnd < 30) v0 = Math.min(v0, TURN_SPEED + toEnd * 0.2);
      // the stop line: brake for it unless allowed through (or too close to stop gently)
      const front = v.s + v.L / 2, toLine = e.sStop - front;
      if (v.exitAhead && toLine < 12 && (!v.next || env.vanish?.(v.x, v.z))) { v.gone = true; return; } // an exit, always
      if (e.stopSign && toLine < S0 + 0.6 && v.v < 0.3) v.halted = true; // stopped at the line (IDM stops S0 short)
      if (rules.crossTurns) v.lineT = toLine < S0 + 1 && v.v < 0.5 ? v.lineT + dt : 0; // how long it has waited there
      // (how long it has waited at its line, on a green or with no signal; until it is over the line)
      if (rules.unjam) v.softT = toLine < S0 + 1.5 && v.waitFor !== "the red light" ? v.softT + (v.v < 0.5 ? dt : 0) : 0;
      if (!v.next) v.going = true;
      else if (!v.committed && toLine > -0.01 && toLine < 90) {
        let stop = !mayEnter(v, env, toLine < 6);
        //(its own light read after mayEnter, which may ask the next junction's: env.light answers in one shared object)
        const light = env.light ? env.light(e.to, e.axis) : null;
        // amber, or a green that ends before it gets there: stop now if it can stop in time
        if (!stop && light && toLine > (v.v * v.v) / (2 * BRAKE) + 1 && (light.amber || light.remaining < toLine / Math.max(v.v, 2) + 0.5)) stop = true;
        if (!light && toLine < 25) { const b = box(e.to); b.now[axisOf(b, e.axis)] = true; }
        if (stop && toLine < gap) { gap = toLine; speed = 0; }
        v.going = !stop;
        // waiting at a busy zebra with the signals off: after a while it is the cars' turn
        const zebraWait = !light && busy && toLine < 3 && v.v < 0.5 && (busy[e.cwIn] || busy[v.next.m.to.cwOut]);
        v.yieldT = zebraWait ? v.yieldT + dt : 0;
      } else v.going = true;
      // somebody on the zebra ahead: never onto it
      if (busy && busy[e.cwIn]) {
        const g = zIn0(e) - front - ZEBRA_MARGIN;
        if (g > -0.5 && g < gap) { gap = Math.max(0, g); speed = 0; }
      }
      // committed into the junction, the zebra beyond it busy: stop in the box before it
      if (v.committed && busy && busy[v.next.m.to.cwOut]) { const g = toExitZebra(v) - TURN_MARGIN; if (g < gap) { gap = g; speed = 0; } }
      // a closure across this link: stop before it
      if (e.blockAt != null) { const g = e.blockAt - front - 1.0; if (g > -0.5 && g < gap) { gap = Math.max(0, g); speed = 0; v.waitFor = "a closure"; } }
      // a bus pauses at its stop
      const stop = v.bus ? stopAhead(v, e) : null;
      if (stop && v.lane === (e.busLane ?? 0)) {
        const toStop = stop.along - v.s;
        if (toStop > -0.5) {
          if (toStop < 0.6 && v.v < 0.4) {
            if (v.dwell === 0) v.dwellFor = 6 + rnd() * 6;
            v.dwell += dt;
            v.atStop = stop.id;
            if (v.dwell > v.dwellFor) { v.served = e.id; v.servedAlong = stop.along; v.dwell = 0; }
            else { gap = Math.min(gap, 0); speed = 0; v.waitFor = "passengers at the stop"; }
          } else if (toStop + S0 < gap) { gap = toStop + S0; speed = 0; }
        }
      }
    }
    // changing lanes, it follows the car ahead in the lane it leaves too, until it is across (rules.safeChange);
    // without the rule, it never drives into it (a limit only, so the grid's lane changes are as before where they never
    // ran into anyone)
    const side = sideGap(v, rules.safeChange ? 0.2 : 0);
    if (rules.safeChange && side < gap && drifting(v)) { gap = side; speed = sideLead.speed; }
    if (side < vehGap) { vehGap = side; vehWho = sideLead.who; }
    v.acc = idm(v, gap, speed, v0);
    let nv = Math.max(0, v.v + v.acc * dt);
    let ds = (v.v + nv) / 2 * dt;
    // never into the car ahead, nor onto a busy zebra
    if (gap !== Infinity) { const max = Math.max(0, gap - 0.4); if (ds > max) { ds = max; nv = Math.min(nv, max / dt); } }
    if (side !== Infinity && ds > side - (rules.safeChange ? SIDE_KEEP : GRID_SIDE[0])) { const max = Math.max(0, side - (rules.safeChange ? SIDE_KEEP : GRID_SIDE[1])); ds = max; nv = Math.min(nv, max / dt); }
    if (!v.turn && !v.committed && v.next) {
      const front = v.s + v.L / 2;
      if (front + ds > e.sStop) {
        if (mayEnter(v, env, true)) commit(v, env.now);
        else { ds = Math.max(0, e.sStop - front); nv = 0; }
      }
    }
    // (rules.unjam): having backed up for another, it keeps YIELD_GAP from that one until it is on its way
    if (rules.unjam && v.yieldTo && (v.yieldTo.gone || Math.hypot(v.yieldTo.x - v.yieldAt[0], v.yieldTo.z - v.yieldAt[1]) > YIELD_MOVED || time - v.yieldAt[2] > YIELD_S)) v.yieldTo = null;
    if (rules.guard && ds > 0 && blockedAt(v, ds, nv, env)) { ds = 0; nv = 0; v.waitFor = v.waitFor || "a vehicle in the way"; if (rules.unjam) { v.waitsOn = v.hit; v.waitBody = true; } }
    if (rules.unjam && ds > 0) v.backed = Math.max(0, v.backed - ds);
    if (rules.unjam && !v.waitsOn && ds === 0 && vehGap < 1) { v.waitsOn = vehWho; v.waitBody = true; } // held bumper to bumper
    v.v = nv;
    v.stuck = nv < 0.1 ? v.stuck + dt : 0;
    advance(v, ds);
  }

  // v's front crosses its stop line: into the junction, which counts it inside until it is out the other side
  function commit(v, now) {
    const e = v.e;
    v.committed = true;
    if (rules.crossLanes) committedNow.add(key(v.next.m.to, v.next.toLane));
    entries.push({ node: e.to, axis: e.axis, t: now, id: v.id });
    if (entries.length > ENTRIES_KEPT) entries.splice(0, entries.length - ENTRIES_KEPT);
    // a link shorter than the vehicle is crossed before its tail is past the box behind: that box is free now (the
    // count it held there was never given back, and that approach's green waited for ever)
    releaseBox(v);
    const b = box(e.to);
    b.inside[axisOf(b, e.axis)]++; v.occ = { node: e.to, axis: e.axis };
    if (rules.pathClear) { let l = inBox.get(e.to); if (!l) inBox.set(e.to, l = []); l.push(v); }
  }

  // ---- (rules.guard): would v's body touch anyone after moving ds? ----------------------------------------------
  const GUARD = 0.05, CELL = 16, near = new Map(); // a cell wider than two buses end to end reach
  const cellKey = (x, z) => Math.floor(x / CELL) * 100003 + Math.floor(z / CELL);
  function hashVehicles() {
    for (const l of near.values()) l.length = 0;
    for (const v of vehicles) { const k = cellKey(v.x, v.z); let l = near.get(k); if (!l) near.set(k, l = []); l.push(v); }
  }
  const tp = [0, 0, 0, 0], td = [0, 0];
  const liftAt = v => (v.turn ? v.turn.to.lift?.[0] ?? 0 : v.e.lift?.[1] ?? 0);
  //where v would stand after moving ds at its new speed nv (its drift across the lane is advance's, at nv)
  function poseAfter(v, ds, nv) {
    if (v.turn) {
      const u = v.turn.u + ds, q = v.turn.q;
      if (u <= q.len) return quadInto(tp, q, u / q.len);
      const f = v.turn.to;
      pointInto(tp, f, f.sIn + q.skip + (u - q.len), f.lanes[v.turn.toLane]); dirInto(td, f, f.sIn + q.skip);
      tp[2] = td[0]; tp[3] = td[1];
      return tp;
    }
    const e = v.e, s = v.s + ds;
    if (s > e.sOut) {
      if (!v.committed || !v.next) { tp[0] = v.x + v.dx * ds; tp[1] = v.z + v.dz * ds; tp[2] = v.dx; tp[3] = v.dz; return tp; }
      setTarget(v);
      const q = turnCurve(v); // into the turn it is about to start
      return quadInto(tp, q, Math.min(1, (s - e.sOut) / q.len));
    }
    const d = e.lanes[v.lane] - v.lat, rate = Math.min(1.6, 0.16 * nv) * lastDt;
    const step = Math.max(-rate, Math.min(rate, d));
    pointInto(tp, e, s, v.lat + step);
    dirInto(td, e, s);
    //heading as place will turn it: along the link, slanted by the drift across it (at its new speed)
    const latV = lastDt > 0 ? step / lastDt : 0;
    const fx = td[0] * nv - td[1] * latV, fz = td[1] * nv + td[0] * latV, n = Math.hypot(fx, fz);
    if (n > 0.05) { tp[2] = fx / n; tp[3] = fz / n; } else { tp[2] = v.dx; tp[3] = v.dz; } // (standing keeps its heading)
    return tp;
  }
  // do two bodies touch? (separating axes on their two headings)
  function bodiesTouch(ax, az, afx, afz, ahl, ahw, bx, bz, bfx, bfz, bhl, bhw) {
    const dx = bx - ax, dz = bz - az;
    if (dx * dx + dz * dz > (ahl + ahw + bhl + bhw) ** 2) return false;
    const axes = [afx, afz, -afz, afx, bfx, bfz, -bfz, bfx];
    for (let i = 0; i < 8; i += 2) {
      const ux = axes[i], uz = axes[i + 1];
      const ra = Math.abs(afx * ux + afz * uz) * ahl + Math.abs(-afz * ux + afx * uz) * ahw;
      const rb = Math.abs(bfx * ux + bfz * uz) * bhl + Math.abs(-bfz * ux + bfx * uz) * bhw;
      if (Math.abs(dx * ux + dz * uz) >= ra + rb) return false;
    }
    return true;
  }
  const people = new Float32Array(3 * 64);
  function blockedAt(v, ds, nv, env) {
    const p = poseAfter(v, ds, nv);
    return touchesAt(v, p[0], p[1], p[2], p[3], env);
  }
  // would v's body at (x, z) heading (fx, fz) touch another vehicle or anyone on the road? (the vehicle it touches
  // is v.hit, null for a person; it keeps YIELD_GAP from one it backed up for)
  function touchesAt(v, x, z, fx, fz, env, back = false) {
    const hl = v.L / 2 + GUARD, hw = v.W / 2 + GUARD;
    const lv = liftAt(v);
    const ci = Math.floor(x / CELL), ck = Math.floor(z / CELL);
    for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
      const list = near.get((ci + di) * 100003 + ck + dk);
      if (!list) continue;
      for (const o of list) {
        if (o === v || o.gone || Math.abs(liftAt(o) - lv) > 2) continue;
        // (backing up, only what is behind it can be backed into)
        if (back && (o.x - v.x) * v.dx + (o.z - v.z) * v.dz > 0) continue;
        const g = o === v.yieldTo && !back ? YIELD_GAP : 0;
        if (bodiesTouch(x, z, fx, fz, hl + g, hw + g, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) { v.hit = o; return true; }
      }
    }
    v.hit = null;
    // people on the road (a crossing, the walker): never into one. people walk on the ground, so a vehicle on a
    // deck over it (Park Avenue's viaduct, PEOPLE_LEVEL_M up or more) never meets them (on today's grid nothing is lifted)
    if (env.bodies && lv < PEOPLE_LEVEL_M) {
      const n = env.bodies(x, z, hl + hw + 0.6, people);
      for (let i = 0; i < n; i++) {
        const px = people[i * 3] - x, pz = people[i * 3 + 1] - z, r = people[i * 3 + 2] + PERSON_MARGIN;
        const along = Math.abs(px * fx + pz * fz), side = Math.abs(-px * fz + pz * fx);
        if (along < hl + r && side < hw + r) { v.waitFor = "a person in the way"; return true; }
      }
    }
    return false;
  }

  // ---- (rules.unjam): a pair locked together always comes apart ------------------------------------------------
  // Each standing vehicle records the vehicle it waits on (v.waitsOn): the one its body would touch (the guard), the
  // one bumper to bumper ahead, or the one a rule waits for (room beyond, cars in the junction, a car crossing its
  // lane, a car on its way through). Waiting UNJAM_S in a ring of such waits, one of the ring makes room: the one whose
  // body is in the way of the one waiting on it, else one behind the one it waits on (the other further in front of it,
  //along its heading, than it is in front of the other; even, first decides: longer at its line, then a seeded draw
  // of each, then the older), else any that can, one in a junction last; it backs up slowly along its way, never into
  // anyone, at most BACK_MAX until it has driven on again, and keeps YIELD_GAP from the one it made room for. A ring
  //waiting on rules only lets the one first picks go for TOKEN_S. Nobody is moved through anyone, taken away or put
  // somewhere else.
  const behind = (v, o) => { // does v yield to o?
    const av = (o.x - v.x) * v.dx + (o.z - v.z) * v.dz, ao = (v.x - o.x) * o.dx + (v.z - o.z) * o.dz;
    return Math.abs(av - ao) > 0.1 ? av > ao : !first(v, o);
  };
  const bp = [0, 0, 0, 0];
  // back v up by d along its way, when its body there touches nobody; a vehicle standing close behind it backs up first
  // (a few deep: a short queue makes room together)
  function backUp(v, d, env, depth = 0) {
    if (v.backed >= BACK_MAX || v.gone || v.backing) return false;
    let u = 0, s = 0;
    if (v.turn) { u = Math.max(0, v.turn.u - d); if (u === v.turn.u) return false; quadInto(bp, v.turn.q, u / v.turn.q.len); }
    else { s = Math.max(v.e.sIn, v.s - d); if (s === v.s) return false; pointInto(bp, v.e, s, v.lat); bp[2] = v.dx; bp[3] = v.dz; }
    const x = bp[0], z = bp[1], fx = bp[2], fz = bp[3]; // (bp is the next one's when the one behind backs up first)
    let hit = touchesAt(v, x, z, fx, fz, env, true);
    const w = v.hit;
    if (hit && w && depth < BACK_DEPTH && backUp(w, d, env, depth + 1)) hit = touchesAt(v, x, z, fx, fz, env, true);
    if (hit) return false;
    if (v.turn) { v.backed += v.turn.u - u; v.turn.u = u; } else { v.backed += v.s - s; v.s = s; }
    v.v = 0; v.waitFor = "backing up to let a vehicle by"; v.backing = true;
    place(v);
    return true;
  }
  function unjam(dt, env) {
    for (const v of vehicles) {
      v.blockT = v.waitsOn && v.v < 0.1 ? v.blockT + dt : 0;
      v.backing = false;
    }
    for (const v of vehicles) {
      const o = v.waitsOn;
      if (v.blockT < UNJAM_S || !o || o.gone || o.v > 0.1 || v.backing || o.backing) continue;
      // only a ring of vehicles each waiting on the next, whatever for (a queue held by a light, or by anyone on the
      // road, waits as it is): one of the ring that is behind the one it waits on backs up for it
      const ring = [v];
      for (let w = o; w && w !== v && ring.length < RING_MAX; w = w.waitsOn) ring.push(w);
      if (ring[ring.length - 1].waitsOn !== v) continue;
      // waiting on each other's rules only (each would go but for the other being there): the one that has waited
      // longest at its line (a seeded draw settles a tie) goes first, its giving way waived for a few seconds
      if (!ring.some(r => r.waitBody)) {
        const go = ring.reduce((a, r) => (first(r, a) ? r : a));
        go.token = time + TOKEN_S;
        continue;
      }
      // one whose body is in the way of the one waiting on it makes room first; else one behind the one it waits on;
      // else any that can; one already in the junction last (it clears the box first)
      const order = [...ring.filter(r => !r.turn), ...ring.filter(r => r.turn)];
      const inWay = order.filter(r => ring[(ring.indexOf(r) + ring.length - 1) % ring.length].waitBody);
      let x = inWay.find(r => backUp(r, BACK_SPEED * dt, env)) || order.find(r => behind(r, r.waitsOn) && backUp(r, BACK_SPEED * dt, env))
        || order.find(r => backUp(r, BACK_SPEED * dt, env));
      // (it then keeps clear of that one until it is on its way, unless it is in the junction, which it must clear)
      if (x && !x.turn) { const y = x.waitsOn; x.yieldTo = y; x.yieldAt[0] = y.x; x.yieldAt[1] = y.z; x.yieldAt[2] = time; if (y.yieldTo === x) y.yieldTo = null; }
    }
  }

  function advance(v, ds) {
    if (v.turn) {
      v.turn.u += ds;
      if (v.turn.u >= v.turn.q.len) {
        const over = v.turn.u - v.turn.q.len;
        const f = v.turn.to;
        if (rules.crossLanes) { const l = turning[v.e.index], i = l.indexOf(v); if (i >= 0) { l[i] = l[l.length - 1]; l.pop(); } }
        v.e = f; v.lane = v.turn.toLane; v.lat = f.lanes[v.lane]; v.latV = 0;
        v.s = f.sIn + v.turn.q.skip + over; v.turn = null; v.committed = false; v.served = null; v.halted = false;
        onEdge[f.index].push(v);
        const through = v.through;
        v.through = null;
        if (rules.throughShort && through && tooShort(v, f)) { plan(v, through); if (v.next) commit(v, lastNow); } // 
        else plan(v);
      }
      return;
    }
    const e = v.e;
    v.s += ds;
    // lateral drift toward the lane it is in, only while rolling
    const target = e.lanes[v.lane], d = target - v.lat;
    const rate = Math.min(1.6, 0.16 * v.v);
    let step = Math.max(-rate * lastDt, Math.min(rate * lastDt, d));
    // (without the guard, today's grid): never drift across into a vehicle beside it (a pure limit: where nobody
    // is beside it, the drift is as before)
    if (step !== 0 && !rules.guard && besideAfter(v, step)) step = 0;
    v.lat += step; v.latV = lastDt > 0 ? step / lastDt : 0;
    // clear of the lane it left once its side is past that lane's (half a lane, less half its width, from it)
    if (v.ghost >= 0 && Math.abs(v.lat - e.lanes[v.ghost]) > Math.abs(e.lanes[v.lane] - e.lanes[v.ghost]) / 2 + v.W / 2 + 0.3) v.ghost = -1;
    if (v.ghost >= 0 && Math.abs(d) < 0.05) v.ghost = -1;
    // out of the box behind it: free that junction
    if (v.occ && v.occ.node !== e.to && v.s > past(e) + v.L / 2) releaseBox(v);
    if (v.s >= e.sOut) {
      const over = v.s - e.sOut;
      v.s = e.sOut;
      if (!v.committed) { v.s = Math.min(v.s, e.sStop - v.L / 2); return; } // never: the line holds it
      setTarget(v);
      leaveEdge(v);
      v.turn = { q: turnCurve(v), to: v.next.m.to, toLane: v.next.toLane, u: over, node: e.to, fromLane: v.lane, type: v.next.m.type };
      v.latV = 0; v.ghost = -1;
      if (rules.crossLanes) turning[e.index].push(v);
    }
  }

  // lane changes: one lane at a time, when there is a safe gap in the lane beside
  function changeLanes(v) {
    if (v.turn || v.lane === v.wantLane) { v.gapWait = false; return; }
    if (v.v < 1) return;
    const e = v.e;
    if (v.s < e.sIn + 3 || v.s > e.sStop - 6) return;
    if (Math.abs(v.lat - e.lanes[v.lane]) > 0.3) return; // finish one change first
    const cand = v.lane + Math.sign(v.wantLane - v.lane);
    if (!laneOk(v, e, cand)) return;
    const list = lists[key(e, cand)];
    if (rules.safeChange) { const why = unsafeGap(v, e, cand, list); v.gapWait = why === "gap"; if (why) return; }
    else for (let i = 0; i < list.length; i++) {
      const o = list[i], d = o.pos - v.s;
      if (d > 0 && d - (o.L + v.L) / 2 < 4 + v.v * 0.6) return;
      if (d <= 0 && -d - (o.L + v.L) / 2 < 5 + o.v * 1.1) return;
    }
    if (rules.laneGhosts) v.ghost = v.lane;
    v.lane = cand;
    if (v.next) setTarget(v);
    // in its new lane at once, so another car changing into that lane in this same step sees it (before, two
    // from either side could take the same gap together, the lanes' lists being made once a step)
    v.pos = v.s;
    let i = list.length;
    while (i > 0 && list[i - 1].pos > v.pos) i--;
    if (!list.length) used.push(key(e, cand));
    list.splice(i, 0, v);
  }

  // (rules.safeChange): why the gap in lane `cand` of e is not safe for v to change into ("" when it is safe for
  // both cars; "link" when the change does not fit the link there, "gap" when the traffic in that lane is in the way)? The safety
  // criterion of MOBIL (Kesting, Treiber and Helbing 2007): after the change neither v (behind its new leader) nor its
  // new follower (behind v) would have to brake harder than B_SAFE, as the Intelligent Driver Model brakes, with at
  // least the standstill gap S0 bumper to bumper, both full lengths counted; and the change must fit the link: the tail
  // out of the junction behind, the drift across over before the stop line ahead; and v's body in the new lane, where it
  // is, touches nobody (a wide vehicle, someone else half across).
  const sp = [0, 0], sd = [0, 0];
  function unsafeGap(v, e, cand, list) {
    if (v.s - v.L / 2 < past(e) + 0.5) return "link";
    const rate = Math.min(1.6, 0.16 * v.v), across = Math.abs(e.lanes[cand] - v.lat);
    if (v.s + v.L / 2 + v.v * across / Math.max(rate, 0.01) + 2 > e.sStop) return "link";
    let lead = null, foll = null;
    for (const o of list) {
      if (o === v) continue;
      if (o.pos >= v.s) { if (!lead || o.pos < lead.pos) lead = o; } else if (!foll || o.pos > foll.pos) foll = o;
    }
    if (lead) { const g = lead.pos - v.s - (lead.L + v.L) / 2; if (g < S0 || idm(v, g, lead.v, v.vmax) < -B_SAFE) return "gap"; }
    if (foll) { const g = v.s - foll.pos - (foll.L + v.L) / 2; if (g < S0 || idm(foll, g, v.v, foll.vmax) < -B_SAFE) return "gap"; }
    pointInto(sp, e, v.s, e.lanes[cand]); dirInto(sd, e, v.s);
    const ci = Math.floor(sp[0] / CELL), ck = Math.floor(sp[1] / CELL);
    for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
      for (const o of near.get((ci + di) * 100003 + ck + dk) || []) {
        if (o === v || o.gone || Math.abs(liftAt(o) - liftAt(v)) > 2) continue;
        if (bodiesTouch(sp[0], sp[1], sd[0], sd[1], v.L / 2 + 0.3, v.W / 2 + 0.2, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) return "gap";
      }
    }
    return "";
  }

  // which zebras a car is on, or so near it could not stop for someone stepping off
  function claim(v) {
    const reach = CLAIM_REACH + v.v * 1.5;
    // on its way through a junction: every zebra its body swings over
    if (v.turn || v.committed) { const sw = sweepOf(v); for (let i = 0; i < sw.length; i++) claims[sw[i]] = 1; }
    if (v.turn) {
      const e = v.e;
      // the zebra it just came over, while its tail is still near it
      if (v.turn.u < v.L + 1) claims[e.cwIn] = 1;
      if (toExitZebra(v) < reach + TURN_MARGIN) claims[v.turn.to.cwOut] = 1;
      return;
    }
    const e = v.e, front = v.s + v.L / 2, rear = v.s - v.L / 2;
    const a = zIn0(e), b = zIn1(e); // the zebra before the junction ahead
    if ((front > a - 0.5 && rear < b + 0.5) || (v.going && v.v > 0.3 && a - front < reach) || v.yieldT > CARS_TURN) claims[e.cwIn] = 1;
    // the zebra at the start of this edge, until its tail is past it
    if (rear < past(e) + 0.5) claims[e.cwOut] = 1;
    // committed into the junction: the zebra beyond it, when it is close (rules.claimAhead: already when it is on
    // its way to the line on a green, so nobody steps out in front of a car about to turn onto their crossing)
    if (v.next && (((v.committed || (rules.claimAhead && v.going && v.v > 0.3)) && toExitZebra(v) < reach + TURN_MARGIN) || v.yieldT > CARS_TURN)) claims[v.next.m.to.cwOut] = 1;
  }

  let lastDt = 0, lastNow = 0; // (the step's dt and env.now)
  function step(dt, env) {
    if (dt <= 0) return;
    time += dt; lastDt = dt; lastNow = env.now;
    rebuildLists();
    committedNow.clear();
    // (rules.oneIntoLane): a lane is taken from the moment a vehicle commits into it until it is on its way into it
    // (in its turn, where the lanes' lists hold it): before, two side by side (a lane ending at the junction, two
    // streets' turns into one lane) both went for the same lane a step apart and stood locked together in the box
    if (rules.oneIntoLane) for (const v of vehicles) if (v.committed && !v.turn && v.next) committedNow.add(key(v.next.m.to, v.next.toLane));
    if (rules.pathClear) {
      pathCache.clear();
      for (const l of inBox.values()) l.length = 0;
      for (const v of vehicles) {
        const node = v.turn ? v.turn.node : v.committed && v.next ? v.e.to : null;
        if (node === null) continue;
        let l = inBox.get(node);
        if (!l) inBox.set(node, l = []);
        l.push(v);
      }
    }
    for (const b of boxes.values()) {
      // no signals: a junction gives way to one axis at a time, switching when another waits
      let anyWant = false;
      for (const a of b.axes) { b.want[a] = b.now[a]; b.now[a] = false; if (b.want[a]) anyWant = true; }
      b.since += dt;
      if (!anyWant) { if (b.since > 3) b.serve = null; continue; }
      if (b.serve === null) { b.serve = b.axes.find(a => b.want[a]); b.since = 0; continue; }
      // the next approach that wants a turn, after the one served
      const at = b.axes.indexOf(b.serve);
      let next = null;
      for (let k = 1; k < b.axes.length && next === null; k++) { const a = b.axes[(at + k) % b.axes.length]; if (b.want[a]) next = a; }
      if (next !== null && (b.since > NO_SIGNAL_TURN || (!b.want[b.serve] && b.since > 1.5))) { b.serve = next; b.since = 0; }
    }
    if (rules.guard) { for (const v of vehicles) place(v); hashVehicles(); }
    for (const v of vehicles) { stepVehicle(v, dt, env); if (rules.guard && !v.gone) place(v); }
    if (rules.unjam) unjam(dt, env);
    for (let i = vehicles.length - 1; i >= 0; i--) if (vehicles[i].gone) { remove(vehicles[i]); exits++; }
    for (const v of vehicles) changeLanes(v);
    claims.fill(0);
    for (const k in busAtStop) busAtStop[k] = false;
    for (const v of vehicles) {
      place(v);
      claim(v);
      if (v.bus && v.dwell > 0 && !v.turn && (v.e.busStop || v.e.busStops)) busAtStop[v.e.busStops ? v.atStop : v.e.busStop.id] = true;
    }
  }

  return {
    vehicles, entries, claims, spawn, remove,
    busAt: id => !!busAtStop[id],
    get time() { return time; },
    get exits() { return exits; },
    step,
  };
}
