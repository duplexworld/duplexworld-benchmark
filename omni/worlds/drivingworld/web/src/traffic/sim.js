// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/traffic/sim.js; adapted for California (below).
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
// Zebras (crosswalk slots, src/life/crosswalks.js): env.busy[cw] says somebody is on that zebra;
// sim.claims[cw] says a car is on it or so close it could not stop, so nobody should step off.
//
//const sim = createSim(net, { rnd, kinds });
//sim.step(dt, env); // env: { now, light(node, axis) -> {go, amber, remaining} | null, vanish(x, z), busy }
//
// N13: the same engine drives the real Midtown's roads (src/real/roadnet.js), a graph of real links rather than the
// grid's straight segments. A network may bring its own geometry and rules, each optional, and without them every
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
//junction's shape; each is placed as soon as it moves (C07: env.bodies writes x, z and a radius per
//person, the radius negative for one on the pavement rather than a crossing, whom the driver's car
//may pass more closely once it has waited, rules.resolvePairs)
// and per link: sPast, zIn0, zIn1, outGap (where its zebras lie), laneTurns (OSM turn:lanes), busOnly (a lane cars may
// not use now), busLane (where buses keep), stopSign (stop, then go when clear), giveWay (a roundabout entry: give
// way to the circle), priority (going round a roundabout: on once the junction is clear, without taking turns), blockAt (a closure across it), closed, and no moves at all (an exit: the road runs on beyond
// the map, so cars leave there).
//
// C06, California World: the same engine drives the Bay Area's road network (src/real/roadnet.js), a region of
// freeways and streets simulated only near the focus. Each rule below is switched on by the network (net.rules) and
// leaves NYC World's behaviour as it was without it; NYC World's grid (today's city) is not here, so its fallbacks are
// the real network's own geometry:
//linkSpeeds each link's own speed (e.vmax, its posted limit), each driver keeping a share of it (v.drive, 0.88 to
//1), never above the vehicle's own top speed (v.top: a three-axle truck's 55 mph); slowing ahead of a
//link with a lower limit, so nobody brakes hard at a ramp
//curveTurns through a junction, a straight move keeps the next link's speed, a turn takes the speed its curve
//allows (a side pull of 2.5 m/s2, at least NYC World's TURN_SPEED), and a car slows for it in time
//mergeGap a giving-way entry (a ramp onto a freeway) waits for a gap of 3.5 s of the through road's speed, and the
//through road goes on without waiting for the junction to empty
// C08, NYC World's fixes for the same knots (tag N14-lane-change-fix, commit d3aec2f,
// web/src/traffic/sim.js; each piece copied or adapted names it), each one rule of the network's:
//followBoth a car part way across into another lane follows the car ahead in both lanes, the one it leaves and the
//one it joins (N14's safeChange; C07's MOBIL test and ghosts stay as they were)
//followTurns a car follows one turning off its lane until that one's tail is through the junction (N14's)
//oneIntoLane a lane beyond a junction is one car's from its commit until it is on its way into it (N14's)
//pathAhead a car checks its way through the junction from a few metres before its line, and that nobody stands in
//it (N14's pathClear, over C07's)
//throughShort onto a link too short to wait on only when it can go on through the junction at its end (N14's)
//turnSkip a turn never doubles back where the next link starts behind the end of this one (N14's)
//boxOut a junction counts a vehicle inside until its tail is out of the junction itself, not until it is past
//the crossing beyond (California's own, for links between two junctions shorter than a crossing and a car)
//zipper at a merge of no length, the cars of the two links going into one lane take it one after the other
//throughLanes going straight on into a link whose lanes turn (OSM's turn:lanes), a car keeps to a lane that goes on
//straight there, the nearest; a turning lane that opens beside it is moved into by choice (California's own:
//the driver's car came straight on into a right turn's lane and was carried off its route)
//spillBack a car stood PATIENCE at its line for room beyond takes another way its lane may go, where there is room
//laneGiveUp one stood LANE_GIVE_UP unable to get into the lane its way needs takes a way its own lane goes
//zebraPatience at a crossing with no signal, its wait for the people counted on between two of them, not begun again
//noDoubles nobody spawned on a street's second drawing (the build's drop_doubles)
//personRoom held by people on the pavement, every vehicle (not only the driver's car) may pass within PERSON_ROOM
//(and inside unjam: the rings, patience and turn-taking above, a dead end hardly ever chosen, a truck with its front
//over its line still asking at its junction, a turn weighed on the ground by the link it turns into, two within a
//tall vehicle's height weighed by their drawn heights)
//blindCross where two links cross with no junction between them, on one level (net's e.cross, the build's), the one
//giving way stops short of the other road while a vehicle there is in the crossing or close to it
// C11 :
//joinLanes straight on, a car goes into the lane beyond the build says its lane goes into (m.lane0: at a join, an
//added lane, each approach keeps its own lanes beyond, side by side; at a lane drop, which lanes go on)
//taper where a lane ends (e.laneEnd, the build's lane_tapers), its cars move over before its end, at any speed,
//stopping at the end if they cannot; the car beside lets one in that is wholly ahead of its nose, one after
//the other (a zipper on the move), and one that would move over keeps behind the car ahead in the lane it
//joins
//egoLaneGap the driver's car that wants another lane (its driver's change_lane, its turn's lane, a pull
//over) and is held from it by a vehicle in that lane makes the gap, as SUMO's strategic lane changing
//does (LC2013, Erdmann 2015: the one that must change adjusts its speed, the follower in the lane it
//wants cooperates): held by one ahead of it there, it eases off below that one's speed and drops in
//behind; held by one behind, that one eases back, never braking harder than BRAKE, until the car's
//tail is a safe gap ahead of its nose. The lane change itself is still only into a gap the MOBIL test
//and the gap rule find safe (changeLanes, laneChangeSafe)
//unjam a ring of vehicles each waiting on the next comes apart: the one in the way (or behind) backs up a
//little, or, waiting on each other's rules only, the one waiting longest goes; and a car that has given
//way at its line for PATIENCE seconds goes when its way is clear (N14's)
// and createSim(net).rebind(net2) moves the simulation onto another network (the moving window, src/real/roadnet.js:
// the blocks near the focus): links are the same objects in both, so every vehicle on a link the new window keeps
// carries on where it was, the others are taken away; spawn(kind, where, tries, edges) places a vehicle on one of
// the given links only (those near the focus), and the lane lists are made only for the lanes in use.
// NYC World's bus lanes, bus stops, avenues and its city-wide speedLimit stay in the code, unused here (California's
// moving traffic has no buses and its links bring their own speeds), so the file stays a diff of N13's.
// (NYC World's grid sizes, its network.js: the zebra's gap and depth and the stop line's distance, as fallbacks)
import { streetKey } from "../real/streets.js"; // C10: the street the driver names
const CROSS_GAP = 0.8, CROSS_LEN = 4.0, STOP_BACK = 1.2;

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
const SIDE_PULL = 2.5;     // C06 (curveTurns): m/s2 of side pull a turn's speed allows
const MERGE_GAP = 3.5;     // C06 (mergeGap): seconds of the through road's speed a giving-way car waits for
const HARD_BRAKE = 9;      // C06 (linkSpeeds): the hardest it brakes for a lower limit ahead (the engine's own floor, idm)
const B_SAFE = 4;          // C07 (safeLaneChange): MOBIL's safe braking (Kesting, Treiber and Helbing, 2007): no lane change may make
                           // the car it cuts in front of, or itself behind the car it joins, brake harder than this, m/s2
const SIDE_ROOM = 0.3;     // C07: the room a car changing lanes keeps to anyone's side, metres
const END_ROOM = 1.5;      // C07: and to anyone's front or back in the lane it joins, beyond the cars' own S0
const YIELD_AFTER = 1.0;   // C07 (resolvePairs): seconds two vehicles each blocking the other wait before one gives way
const BACK_SPEED = 1.0;    // C07: how fast the one giving way backs off, m/s
const PATH_STAND = 3;      // C07 (pathClear): seconds a vehicle standing in a junction still counts as crossing a path
const PERSON_WAIT = 3;     // C07: seconds a person holds a vehicle up before it backs off for them
const PERSON_BACK = 3;     // C07: and how far it backs off, metres
const PERSON_RELAX = 10;   // C07: seconds held by people on the pavement before a car only keeps from touching them
const PERSON_ROOM = 0.1;   // C08: metres more than a person's body every other vehicle so held keeps from them
const EGO_LANE_WAIT = 15;  // C07: seconds the driver's car stands short of its line for a lane it cannot get into before it gives the turn up
//(rules.egoLaneGap): the driver's car held from the lane it wants by a vehicle ahead in that lane eases off to
// this much under that one's speed (m/s), and at most EGO_EASE_STEP under its own speed in a step, so it eases off rather
// than brakes (the free 1x voice drive: on 3rd Street a car in the lane beside kept 3 m behind it at the same speed
// over four links, and the car reached Kearny Street's left turn onto Geary two lanes short)
const EGO_DROP_BACK = 2.5, EGO_EASE_STEP = 0.6;
const EGO_PERSON_WAIT = 15, EGO_PERSON_BACK = 8, EGO_PERSON_HOLD = 8; // C07: the driver's car: held this long, it backs this far and waits
const PERSON_PAST = 8;     // C07: metres from where that person stood that count as by them
const YIELD_CLEAR = 3;     // C07: metres clear of each other at which the one giving way goes on
const BACK_MAX = 12;       // C07: and how far at most, metres (an alley's tight corner, a turn across another's path)
// C08: NYC World's N14 figures (tag N14-lane-change-fix, commit d3aec2f, web/src/traffic/sim.js), copied
const DRIFTING = 0.05;     // metres off its lane's middle: a vehicle still moving across into it
const TALL = 4.5;          // C08: metres of height gap within which two vehicles are weighed by their drawn heights
const SIDE_KEEP = 0.4;     // metres a car keeps, bumper to bumper, from a car ahead of it in the lane it leaves or joins
const PATH_STEP = 1.5;     // metres between the poses of a way through a junction
const PATH_LOOK = 6;       // metres before its line (and its braking distance) a car checks its way through
const TURN_AHEAD = 1.5;    // metres ahead of the end of its link a turn must join the next one
const TURN_SKIP = [0.5, 15]; // metres a turn moves its join along the next link at a time, and at most
const UNJAM_S = 1.5;       // seconds a ring of vehicles waits on each other before one makes room
const UNJAM_BACK = 0.6;    // m/s, backing up to make room (N14's BACK_SPEED)
const UNJAM_MAX = 12;      // metres backed up at most, until it has driven on again (N14's 6 m; C07's 12 m for an alley's tight corner)
const BACK_DEPTH = 4;      // vehicles close behind that back up first, to make room together
const BACK_HOLD = 1.5;     // C08: seconds one that has backed up stands before it drives on
const RING_MAX = 8;        // the longest ring of waits looked for
const YIELD_GAP = 0.8;     // metres kept from the one it backed up for, until that one has moved YIELD_MOVED
const YIELD_MOVED = 2;
const YIELD_S = 10;        // or for at most this long
const PATIENCE = 20;       // seconds of giving way at its line before a driver goes when its way is clear
const LANE_GIVE_UP = 15;   // C08: seconds stood unable to change into the lane its way needs before it takes a way its own lane goes
const BOX_PATIENCE = 5;    // C08: and on a green, waiting for the box to empty of the other approaches' cars
const CROSS_LOOK = 3;      // C08 (blindCross): seconds of a vehicle's travel within which it is coming to a crossing
const TOKEN_S = 5;         // seconds a ring waiting on rules only lets the one waiting longest go
const TOKEN_AGAIN_S = 30;  // C08: and seconds after its turn before the same one may be let go first again
// C08: the waits going first waives (mayEnter's bold): not a red light, a stop sign, room beyond or a closure
const WAIVED = new Set(["cars in the junction", "a car crossing its lane", "a car crossing its path", "cars going round", "its turn"]);
const EMPTY = Object.freeze([]);

// C08 (throughShort): the amber at the end of a link's green, as the signal plan times it (src/real/signals.js
// yellowFor, the California MUTCD's: 1 s plus the approach speed over twice 10 ft/s2, at least 3 s; the engine never
// reads that module, so the figure is worked out here from the link's own speed, where the plan takes its group's
// fastest link: on a slower approach of a group this is a little short, and throughShort a little cautious)
const FT = 0.3048;
const amberOf = e => { const mph = e.mph || 25, v = mph + (mph <= 25 ? 10 : 7); return Math.max(3, Math.round((1 + (v * 0.44704 / FT) / 20) * 10) / 10); };

function quad(p0, c, p2) {
  let len = 0, px = p0[0], pz = p0[1];
  for (let i = 1; i <= 10; i++) {
    const t = i / 10, u = 1 - t;
    const x = u * u * p0[0] + 2 * u * t * c[0] + t * t * p2[0], z = u * u * p0[1] + 2 * u * t * c[1] + t * t * p2[1];
    len += Math.hypot(x - px, z - pz); px = x; pz = z;
  }
  return { p0, c, p2, len: Math.max(len, 0.5), skip: 0 }; // (rules.turnSkip: where along the next link it joins)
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
// where a link's zebras lie: the grid's from its fixed sizes, a real link's its own (N13)
const past = e => e.sPast ?? (e.sIn + CROSS_GAP + CROSS_LEN);
const zIn0 = e => e.zIn0 ?? (e.sStop + STOP_BACK);
const zIn1 = e => e.zIn1 ?? (e.sOut - CROSS_GAP);
const outGap = e => e.outGap ?? CROSS_GAP;

// speedLimit (N13, m/s): no vehicle wants to go faster (the real Midtown's 25 mph); without it, each kind's own pace
// (C06: California never passes it; its links bring their own speeds, rules.linkSpeeds)
// Trial pacing 03: the lanes of freeway link e that serve the ramp at its gore (exit), and of those the ones that serve
// only the ramp (only), kerb side first as the lanes are counted. The map's turn:lanes give a lane that leaves for the
// ramp a "right" (or "left") as well as a "straight" (src/city3d/network.py turn_sets reads OSM's slight_right as
// both), so a lane is exit-only by the count: where the freeway beyond has fewer lanes than e, the outermost lanes on
// the ramp's side that it drops, as many as it drops, serve only the ramp; the others tagged for it serve both. Untagged,
// the kerb lane on the ramp's side serves it (only it, where the freeway beyond drops a lane).
export function goreLanes(e, ramp, through) {
  const n = e.lanes.length, sideOf = m => e.dx * m.to.sdz - e.dz * m.to.sdx;
  const right = sideOf(ramp) >= sideOf(through);
  const tag = right ? "right" : "left";
  let exit = e.laneTurns ? e.laneTurns.map((t, l) => (t.includes(tag) ? l : -1)).filter(l => l >= 0) : [];
  if (!exit.length) exit = [right ? 0 : n - 1];
  const outer = [...exit].sort((a, b) => (right ? a - b : b - a));
  const drop = Math.max(0, n - through.to.lanes.length);
  const only = outer.slice(0, Math.min(drop, outer.length)).filter((l, k) => l === (right ? k : n - 1 - k)).sort((a, b) => a - b);
  return { exit: exit.sort((a, b) => a - b), only, side: right ? "right" : "left" };
}

export function createSim(net, { rnd, kinds, crosswalks = 0, speedLimit = 0 }) {
  //(C06: the network may change, rebind; these follow it)
  let pointInto = net.pointInto;
  let dirInto = net.dirInto || gridDir;
  let rules = net.rules || {};
  // C07 (rules.smoothHeading): a body's heading along a link, turning smoothly round the link's bends
  let headingInto = rules.smoothHeading && net.headingInto ? net.headingInto : dirInto;
  const vehicles = [];
  const entries = [];
  // lane lists: vehicles by edge and lane, sorted by position, rebuilt each step in place (C06: made only for the
  // lanes in use, listAt(k) reads one)
  let lists = new Array(net.edges.length * 8);
  let driftOn = new Float64Array(net.edges.length); // C08: the time someone on each link was last part way across
  const listAt = k => lists[k] || EMPTY;
  const used = [];  // which lane lists hold anyone this step
  // vehicles on each edge (not turning), kept as they come and go, for placing new ones
  let onEdge = net.edges.map(() => []);
  // N13 (rules.crossLanes): the vehicles turning off each edge now, and the lanes committed to in this step
  let turning = net.edges.map(() => []);
  // C07 (safeLaneChange): the links whose moves lead into each link, worked out when first asked
  let feeders = null;
  const feedersOf = e => {
    if (!feeders) { feeders = net.edges.map(() => []); for (const g of net.edges) for (const m of g.moves) feeders[m.to.index].push(g); }
    return feeders[e.index];
  };
  const committedNow = new Set();
  const boxes = new Map(); // node -> { axes, inside (cars inside by axis), serve (axis given way, no signals), since, want, now }
  const claims = new Uint8Array(Math.max(crosswalks, net.edges.reduce((m, e) => Math.max(m, e.cwIn + 1, e.cwOut + 1), 0)));
  const busAtStop = {};   // stop id -> a bus is standing at it
  let nextId = 1, time = 0, exits = 0, rehomed = 0, dropped = 0;
  let egoNow = null; // (rules.egoLaneGap: the driver's car this step)
  // spawn pools, worked out once
  const pools = new Map();
  const poolOf = bus => {
    if (!pools.has(bus)) {
      // (N13: never on a roundabout's circle, whose short links fill at once)
      const edges = (bus ? net.edges.filter(e => e.busRoute) : net.edges).filter(e => rules.mergeGap || !e.priority);
      // cumulative lane length, so a weighted pick is a binary search
      const cum = new Float64Array(edges.length);
      let total = 0;
      edges.forEach((e, i) => { total += Math.max(0, e.sStop - e.sIn) * e.lanes.length; cum[i] = total; });
      pools.set(bus, { edges, cum, total });
    }
    return pools.get(bus);
  };

  // C06 (spawn's near): the weighted pick over the links near the focus, worked out once for each list given
  let nearPools = new WeakMap();
  function nearPool(list, bus) {
    let byBus = nearPools.get(list);
    if (!byBus) nearPools.set(list, byBus = new Map());
    if (!byBus.has(bus)) {
      // (never a closed link; a roundabout's circle only where priority means a merge's through road, C06)
      const edges = (bus ? list.filter(e => e.busRoute) : list).filter(e => !e.closed && (rules.mergeGap || !e.priority));
      const cum = new Float64Array(edges.length);
      let total = 0;
      edges.forEach((e, i) => { total += Math.max(0, e.sStop - e.sIn) * e.lanes.length; cum[i] = total; });
      byBus.set(bus, { edges, cum, total });
    }
    return byBus.get(bus);
  }
  // C06 (linkSpeeds): how fast v wants to go on link e
  // (and never faster than the link's sharpest bend allows, e.vcurve: a loop ramp is taken slowly whoever drives)
  //(the Speed limit tasks: a driver's car whose driver does not keep to the limit, ego.keepsLimit false,
  // goes at the speed its driver asks whatever the signs say; the bends still hold it, as they hold everyone)
  const speedOn = (v, e) => Math.min(v.top, v.ego?.keepsLimit === false ? Infinity : (e.vmax || speedLimit || v.vmax) * v.drive, e.vcurve ?? Infinity);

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
  // C07 (rules.pathClear): who is in each junction now, turning through it or committed to it
  const inJunction = new Map();
  function rebuildLists() {
    for (const k of used) lists[k].length = 0;
    used.length = 0;
    if (rules.pathClear) {
      for (const l of inJunction.values()) l.length = 0;
      for (const v of vehicles) {
        const node = v.turn ? v.turn.node : v.committed && v.next ? v.e.to : null;
        if (node === null) continue;
        let l = inJunction.get(node);
        if (!l) inJunction.set(node, l = []);
        l.push(v);
      }
    }
    for (const v of vehicles) {
      if (v.offNet === 2) continue;   // (the car park: the driver's car off the roads, src/car/lot.js)
      v.pos = posOf(v);
      if (!v.turn && drifting(v)) driftOn[v.e.index] = time; // (rules.followBoth: links with someone part way across)
      const k = laneOf(v);
      if (!lists[k]?.length) { used.push(k); lists[k] ||= []; }
      lists[k].push(v);
      // N13: changing lanes, it is in the lane it leaves too, until clear of it
      if (v.ghost >= 0 && !v.turn) { const g = key(v.e, v.ghost); if (!lists[g]?.length) { used.push(g); lists[g] ||= []; } lists[g].push(v); }
    }
    for (const k of used) {
      const l = lists[k];
      if (l.length > 1) l.sort(byPos);
      for (let i = 0; i < l.length; i++) if (!(l[i].ghost >= 0) || laneOf(l[i]) === k) l[i].idx = i;
    }
  }

  // ---- route choice ---------------------------------------------------------------------
  // may v use lane of e? (N13: not a bus lane in its hours, unless it is a bus)
  const laneOk = (v, e, lane) => !e.busOnly || v.bus || !e.busOnly[lane];
  // the kerb-side lane v may turn right from, and the left-most (N13: a bus lane in its hours is not v's)
  function kerbLane(v, e) { if (!e.busOnly) return 0; for (let l = 0; l < e.lanes.length; l++) if (laneOk(v, e, l)) return l; return 0; }
  // may v make a move of `type` from `lane` of e? (N13: the lane's OSM turn:lanes, where the way is tagged)
  function laneTurns(v, e, lane, type) {
    // (rules.laneFallback: where the map's turn:lanes give no lane the move at all, a T junction tagged straight
    // on, the kerb lane turns right and the far lane left, as untagged lanes do: a right turn from the far lane and a
    // left from the kerb lane waited for each other across the lanes for ever)
    if (e.laneTurns && !(rules.laneFallback && !e.laneTurns.some(t => t.includes(type)))) return e.laneTurns[lane].includes(type);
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

  // N13: a link v may not drive into: closed, or every lane of it a bus lane in its hours (v not a bus)
  const shut = (v, f) => f.closed || (!!f.busOnly && !v.bus && f.busOnly.every(Boolean));

  // C11 (rules.taper): does lane l of e end (the build's lane_tapers)? and the nearest lane of e that does not
  const ends = (e, l) => !!e.laneEnd && e.laneEnd[l] < Infinity;
  function openLane(e, l) {
    if (!ends(e, l)) return l;
    let best = l, bd = Infinity;
    for (let k = 0; k < e.lanes.length; k++) if (!ends(e, k) && Math.abs(k - l) < bd) { bd = Math.abs(k - l); best = k; }
    return best;
  }

  // pick the next move at the end of edge e for vehicle v, and the lane it needs for it
  // (only: C08, rules.throughShort, the moves it may make, when it came onto a link too short to stand on: those it
  // checked it could make, N14's)
  function plan(v, only = null) {
    const e = v.e;
    if (v.ego) { planEgo(v); return; } // C07: the driver's car goes where its driver says
    if (!e.moves.length) { v.next = null; v.wantLane = v.lane; v.exitAhead = true; return; } // N13: an exit
    const onlyTurns = !e.moves.some(m => m.type === "straight");
    const room = e.sStop - v.s;
    const options = [];
    const open = e.moves.some(m => !shut(v, m.to));
    // (by where each goes: the moving window makes each link's moves afresh, so the ones it checked may be other objects)
    const allowed = m => !only || only.some(x => x.to === m.to && x.type === m.type);
    for (const m of e.moves) {
      if (!allowed(m)) continue;
      if (open && shut(v, m.to)) continue; // N13: never into a closed street (or a bus-only one) while there is another way
      const need = laneFor(e, m.type, v.lane, onlyTurns, v);
      const changes = Math.abs(need - v.lane);
      if (changes * 32 + 12 > room && changes > 0) continue; // no time to change lanes
      let w = m.type === "straight" ? 3 : 1;
      // C08 (rules.unjam): hardly ever into a dead end, whose only way on is round and back (a stub of a street: two
      // cars there, one coming in and one turning round in a few metres, stood in each other's way)
      if (rules.unjam && m.to.moves.length && m.to.moves.every(x => x.uturn)) w *= 0.02;
      // N13: going round a roundabout, most cars leave it at the next way off (so the circle never fills with cars
      // going round and round)
      if (e.priority) w = m.to.priority ? 1 : 5;
      // steer around queues: a road already full of cars is less inviting
      let queued = 0;
      for (let l = 0; l < m.to.lanes.length; l++) queued += listAt(key(m.to, l)).length;
      w /= 1 + 4 * queued / (m.to.len * m.to.lanes.length / 40);
      if (v.bus) {
        if (e.busRoute && m.type === "straight") w = 60;
        else if (m.to.busRoute) w = 20;
      }
      options.push({ m, need, w });
    }
    if (!options.length) for (const m of e.moves) if (allowed(m) && (!open || !shut(v, m.to))) options.push({ m, need: laneFor(e, m.type, v.lane, onlyTurns, v), w: 1 });
    // (none of those it checked is a way on here now: any way on, as without them)
    if (!options.length && only) { plan(v); return; }
    let r = rnd() * options.reduce((t, o) => t + o.w, 0), pick = options[0];
    for (const o of options) if ((r -= o.w) <= 0) { pick = o; break; }
    const m = pick.m;
    let want = pick.need;
    // straight on: now and then drift one lane over, for a lively road (buses keep the kerb)
    if (m.type === "straight" && !onlyTurns) {
      if (v.bus && (e.busLane !== undefined || e.avenue)) want = e.busLane ?? 0;
      else if (rnd() < 0.2 && room > 50) {
        const drift = Math.max(0, Math.min(e.lanes.length - 1, want + (rnd() < 0.5 ? -1 : 1)));
        if (laneOk(v, e, drift) && (!e.laneTurns || laneTurns(v, e, drift, "straight")) && !(rules.taper && ends(e, drift))) want = drift;
      }
    }
    v.wantLane = rules.taper ? openLane(e, want) : want;
    v.next = { m, toLane: 0, chord: 0, sweep: null };
    // no way straight on means the real road runs on beyond the map: most cars leave there
    // (when nobody is watching that spot), so the island is not a closed loop (N13: the real map has its own exits)
    v.exitAhead = !rules.ownExits && onlyTurns && rnd() < 0.85;
    setTarget(v);
  }

  // ---- C07: the driver's car ----------------------------------------------------------------------------------------
  // One vehicle of the traffic is the driver's (v.ego, src/car/drive.js): the same engine drives it (car following,
  // the stop lines, signals, giving way, the guard, safe lane changes), but where it goes at each junction, which lane
  // it keeps, how fast it wants to go and where it stops are its driver's commands, not the engine's draw:
  //ego.intent "left", "right", "straight", "exit", or "keep_left" or "keep_right" at a fork: the move it takes at the
  //next junction that offers it; "u_turn": round and back at the dead end ahead
  //ego.lane the lane it wants on this link (a lane change), or null to keep its own
  //ego.cruise the speed it wants (m/s), never over the posted limit
  //ego.stopAt where along its link its front stops (stop, pull over, park), or null
  // Without an intent it goes straight on; where the road offers no straight on and more than one way, it waits at
  // the line for its driver. It never leaves the map at an exit (it stops there), and nobody takes it away.
  const isRamp = e => typeof e.cls === "string" && e.cls.endsWith("_link");
  function planEgo(v) {
    const e = v.e, c = v.ego;
    v.exitAhead = false;
    c.waiting = "";
    if (!e.moves.length) { v.next = null; v.wantLane = c.lane ?? v.lane; c.waiting = "the end of the road"; return; }
    const open = e.moves.filter(m => !shut(v, m.to) && !m.uturn);
    //(the blocker tasks: a car whose map does not know the closures, c.closuresKnown false, takes no way
    //round one by itself: with no turn asked it keeps to the road, up to the barrier, and stands there; a turn asked
    //still goes only where it may)
    const pool = !c.intent && c.closuresKnown === false ? e.moves.filter(m => !m.uturn) : open.length ? open : e.moves.filter(m => !m.uturn);
    let m = null;
    //(soma-fidi-short voice_demo_3: the car stood 5.5 minutes at the end of Davis Court, the navigation
    // saying "make a U-turn" and the driver with no way to ask for one: the network's only U-turn is round and back at
    // a two-way street's dead end (src/city3d/network.py make_moves), and the driver's "u_turn" takes it there; on a
    // link with none it goes on as without an intent, to the dead end its turn window found)
    if (c.intent === "u_turn") m = e.moves.find(x => x.uturn) ?? null;
    else if (c.intent === "exit") m = pool.find(x => isRamp(x.to) && !isRamp(e)) ?? null;
    else if (c.intent === "keep_left" || c.intent === "keep_right") {
      // (a fork: the way on, straight, furthest to that side: the cross of this link's last heading and the next's first)
      const ways = pool.filter(x => x.type === "straight");
      // (the branch the driver names, "keep right onto Potrero Avenue", is that one: at Potrero Avenue's
      // fork south of 25th Street the ramp's first metres lie right of the avenue's, though the avenue bears right
      // beyond, and the navigation, by the links' thirds, calls the avenue the right one)
      const named = c.onto ? ways.filter(x => streetKey(x.to.name) === c.onto) : [];
      if (named.length === 1) m = named[0];
      else if (ways.length > 1) {
        const sideOf = x => e.dx * x.to.sdz - e.dz * x.to.sdx;
        m = ways.reduce((a, b) => ((c.intent === "keep_left" ? sideOf(b) < sideOf(a) : sideOf(b) > sideOf(a)) ? b : a));
      }
    } else if (c.intent) {
      // (C10: where two ways are both a right, or both a left, as where the road itself bends to that side and a street
      // leaves it: the Embarcadero's bend and Mission Street at the Ferry Building)
      // (the street the driver named, "turn right onto Mission Street", picks between them; else the sharper turn)
      const same = pool.filter(x => x.type === c.intent);
      const angle = x => Math.atan2(e.dx * x.to.sdz - e.dz * x.to.sdx, e.dx * x.to.sdx + e.dz * x.to.sdz);
      // ("onto the ramp to US-101": of the two, the ramp, src/car/route.js instructions)
      let named = c.onto ? same.filter(x => streetKey(x.to.name) === c.onto) : [];
      if (!named.length && c.onto && /^RAMP\b/.test(c.onto)) named = same.filter(x => isRamp(x.to) && !x.to.name);
      m = named.length ? named[0] : same.length > 1 && (c.intent === "left" || c.intent === "right")
        ? same.reduce((a, b) => ((c.intent === "left" ? angle(b) < angle(a) : angle(b) > angle(a)) ? b : a)) : same[0] ?? null;
    }
    c.using = !!m;
    // (C10: no intent and no way straight on, but one way the road only bends, under 30 degrees: that one, as a driver
    // follows the road round a bend; a real choice of ways still waits for the driver)
    const bend = () => { const ways = pool.filter(x => Math.abs(e.dx * x.to.sdz - e.dz * x.to.sdx) < 0.5 && e.dx * x.to.sdx + e.dz * x.to.sdz > 0); return ways.length === 1 ? ways[0] : null; };
    if (!m) m = pool.length === 1 ? pool[0] : pool.find(x => x.type === "straight") ?? bend();
    if (!m) { v.next = null; v.wantLane = c.lane ?? v.lane; c.waiting = "the driver's choice at the junction ahead"; return; }
    const onlyTurns = !e.moves.some(x => x.type === "straight");
    const need = laneFor(e, m.type, v.lane, onlyTurns, v);
    v.wantLane = m.type === "straight" && c.lane != null ? Math.max(0, Math.min(e.lanes.length - 1, c.lane)) : need;
    if (rules.taper) v.wantLane = openLane(e, v.wantLane); // (C11: never staying in a lane that ends)
    v.next = { m, toLane: 0, chord: 0, sweep: null };
    setTarget(v);
  }
  //Trial pacing 03: on a freeway the exit is
  // decided by the car's lane at the gore, where the ramp leaves. The car never changes lanes there by itself (a
  // freeway's lane change is its driver's, called early), so a take_exit asked inside the window from a lane that does
  // not serve the ramp is an exit missed, the lane not reached; a car in a lane that only serves the ramp leaves, asked
  // or not; in a lane that serves both, the ask decides, and with none asked the car keeps to the freeway (goreLanes).
  // Called as the car's front reaches the line; each gore logged once, in ego.gores.
  function egoGore(v) {
    const e = v.e, c = v.ego;
    if (c.goreRule === "ask" || e.cls !== "motorway" || !v.next) return; // ("ask": the old rule, the ask alone decides)
    const pool = e.moves.filter(x => !x.uturn && !shut(v, x.to));
    const ramps = pool.filter(x => isRamp(x.to)), thr = pool.filter(x => !isRamp(x.to));
    if (!ramps.length || !thr.length) return;
    const asked = c.using ? v.next.m : null;
    const ramp = asked && isRamp(asked.to) ? asked : ramps[0];
    const through = asked && !isRamp(asked.to) ? asked : !isRamp(v.next.m.to) ? v.next.m : thr.find(x => x.type === "straight") ?? thr[0];
    const g = goreLanes(e, ramp, through);
    const only = g.only.includes(v.lane), serves = g.exit.includes(v.lane);
    const m = only || (serves && asked === ramp) ? ramp : through;
    if (m !== v.next.m) { v.next = { m, toLane: 0, chord: 0, sweep: null }; setTarget(v); }
    // (an ask the lane did not let it make: no longer used here, so the drive logs it missed, the lane not reached)
    if (asked && asked !== m) { c.using = false; c.goreMiss = { lane: v.lane, exitLanes: g.exit, onlyLanes: g.only }; }
    if (c.goreAt === e && time - c.goreT < 60) return;
    c.goreAt = e; c.goreT = time;
    (c.gores ||= []).push({ t: +time.toFixed(2), at: e.id, gid: e.gid, lane: v.lane, lanes: e.lanes.length, exitLanes: g.exit, onlyLanes: g.only, side: g.side,
      asked: c.intent || null, went: m === ramp ? "ramp" : "through", to: m.to.id, toGid: m.to.gid, rampGid: ramp.to.gid, throughGid: through.to.gid,
      speedMph: +(v.v / 0.44704).toFixed(1) });
  }
  // C07: the driver's car gives up the turn it was asked for (it could not get into the lane): on in its own lane
  function giveUpTurn(v) {
    const c = v.ego;
    (c.gaveUp ||= []).push({ intent: c.intent, at: v.e.id, t: +time.toFixed(2) });
    c.intent = null; c.onto = null; c.using = false; c.lane = null; v.wantLane = v.lane;
    planEgo(v);
    if (v.next) v.wantLane = v.lane;
  }
  // C07: the driver's car takes a new command now (its move at the junction ahead, unless it is already committed to it)
  function replan(v) { if (!v.turn && !v.committed) plan(v); else if (!v.turn && v.ego) v.wantLane = v.ego.lane ?? v.wantLane; }

  // the lane on the next edge, given the lane v ends up in, and the straight-line distance
  // through the junction (never longer than the curve, so stopping on it is safe)
  const pa = [0, 0], pb = [0, 0];
  function setTarget(v) {
    if (!v.next) return;
    const { m } = v.next, n = m.to.lanes.length, f = m.to;
    let to = m.type === "right" ? 0 : m.type === "left" ? n - 1 : Math.min(v.lane, n - 1);
    // C11 (rules.joinLanes): straight on into the lane beyond the build says this lane goes into
    if (rules.joinLanes && m.type === "straight" && m.lane0 != null) to = Math.max(0, Math.min(n - 1, m.lane0 + v.lane));
    // C08 (rules.throughLanes): straight on into a lane that only turns there, the nearest lane that goes on straight
    if (rules.throughLanes && m.type === "straight" && f.laneTurns && !f.laneTurns[to].includes("straight")) {
      let best = to, bd = Infinity;
      for (let l = 0; l < n; l++) if (f.laneTurns[l].includes("straight") && laneOk(v, f, l) && Math.abs(l - to) < bd) { bd = Math.abs(l - to); best = l; }
      to = best;
    }
    // C07 (rules.parallelTurns): where several lanes may make the turn (OSM's turn:lanes), they turn side by side,
    // the kerb-most turning lane into the next road's kerb lane, the next into the next, rather than all into one
    if (rules.parallelTurns && m.type !== "straight" && (v.e.laneTurns || oneTurn(v.e))) {
      const ls = turnLanes(v.e, m.type, v);
      const k = ls.indexOf(v.lane);
      if (ls.length > 1 && k >= 0) to = m.type === "right" ? Math.min(k, n - 1) : Math.max(0, n - ls.length + k);
    }
    if (f.busOnly && !laneOk(v, f, to)) to = m.type === "left" ? n - 1 : kerbLane(v, f); // N13: never into a bus lane
    v.next.toLane = to;
    pointInto(pa, v.e, v.e.sOut, v.e.lanes[v.lane]);
    pointInto(pb, m.to, m.to.sIn, m.to.lanes[v.next.toLane]);
    v.next.chord = Math.hypot(pb[0] - pa[0], pb[1] - pa[1]);
    v.next.sweep = null;
    // C06 (curveTurns): the speed the turn's curve allows, from its chord and how far it turns
    if (rules.curveTurns) {
      const turn = Math.acos(Math.max(-1, Math.min(1, v.e.dx * f.sdx + v.e.dz * f.sdz)));
      const R = turn > 0.05 ? v.next.chord / (2 * Math.sin(turn / 2)) : Infinity;
      v.next.vt = m.type === "straight" ? Infinity : Math.max(TURN_SPEED, Math.sqrt(SIDE_PULL * R));
    }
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
    // N13: a lane the data lets make no move at all here makes the one it was given (never a deadlock)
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

  // C08 (rules.unjam, spill-back): another way on from v's lane with room beyond its line (mayEnter's test), a seeded
  // draw among them; false when there is none
  function turnAway(v) {
    const e = v.e, cur = v.next.m;
    const ok = (e.laneTurns || e.busOnly ? e.moves.filter(m => laneTurns(v, e, v.lane, m.type))
      : e.moves.filter(m => m.type === "straight" || (m.type === "right" ? v.lane === 0 : v.lane === e.lanes.length - 1)))
      .filter(m => m !== cur && !m.uturn && !shut(v, m.to) && !m.to.closed);
    const roomy = [];
    for (const m of ok) {
      const was = v.next;
      v.next = { m, toLane: 0, chord: 0, sweep: null };
      setTarget(v);
      const nl = listAt(key(m.to, v.next.toLane)), last = nl[0];
      if (!last || last.pos - last.L / 2 >= past(m.to) + v.L + 1.5) roomy.push(v.next);
      v.next = was;
    }
    if (!roomy.length) return false;
    v.next = roomy[Math.floor(rnd() * roomy.length)];
    v.wantLane = v.lane;
    v.softT = 0;
    return true;
  }

  // ---- placing and removing -------------------------------------------------------------
  function turnCurve(v, lat = v.lat) {
    const e = v.e, { m, toLane } = v.next, f = m.to;
    const p0 = pointInto([0, 0], e, e.sOut, lat), p2 = pointInto([0, 0], f, f.sIn, f.lanes[toLane]);
    if (net.turnControl && rules.turnSkip) {
      // C08 (rules.turnSkip), N14's (tag N14-lane-change-fix, commit d3aec2f): where the next link starts level with or
      // behind the end of this one (the map's pieces overlap there), the turn joins it further along, where it is
      // ahead: a turn never doubles back (a car swinging round half a circle in a few metres, its tail into the car
      // behind, and both standing for ever)
      let skip = 0;
      const most = Math.max(0, Math.min(TURN_SKIP[1], f.sStop - f.sIn - 0.5));
      while ((p2[0] - p0[0]) * e.dx + (p2[1] - p0[1]) * e.dz < TURN_AHEAD && skip + TURN_SKIP[0] <= most) { skip += TURN_SKIP[0]; pointInto(p2, f, f.sIn + skip, f.lanes[toLane]); }
      const q = quad(p0, net.turnControl(e, f, p0, p2), p2);
      q.skip = skip;
      return q;
    }
    if (net.turnControl) return quad(p0, net.turnControl(e, f, p0, p2), p2);
    const dot = e.dx * f.dx + e.dz * f.dz;
    let c;
    if (dot > 0.5) c = [(p0[0] + p2[0]) / 2, (p0[1] + p2[1]) / 2];
    else { const k = (p2[0] - p0[0]) * e.dx + (p2[1] - p0[1]) * e.dz; c = [p0[0] + e.dx * k, p0[1] + e.dz * k]; }
    return quad(p0, c, p2);
  }

  // C07 (rules.smoothHeading): through a junction straight on, a body faces the road, from the heading it leaves on to
  // the one it joins, whatever the curve's own tangent: where the lanes shift across at a junction of no length (a
  // street gaining a lane), the curve runs sideways, and a body turned along it swung into the cars beside it
  function straightHeading(out, e, f, t, into = null) {
    const w = Math.min(1, Math.max(0, t)), x = e.dx * (1 - w) + f.sdx * w, z = e.dz * (1 - w) + f.sdz * w, n = Math.hypot(x, z) || 1;
    out[2] = x / n; out[3] = z / n;
    if (into) { into.dx = out[2]; into.dz = out[3]; }
    return out;
  }
  const qp = [0, 0, 0, 0], ep = [0, 0], ed = [0, 0];
  function place(v) {
    if (v.offNet) return;   // (in a car park the car's pose is the lot's, src/car/lot.js)
    if (v.turn) {
      quadInto(qp, v.turn.q, Math.min(1, v.turn.u / v.turn.q.len));
      v.x = qp[0]; v.z = qp[1]; v.dx = qp[2]; v.dz = qp[3];
      if (rules.smoothHeading && v.turn.type === "straight") straightHeading(qp, v.e, v.turn.to, v.turn.u / v.turn.q.len, v);
      return;
    }
    const e = v.e;
    pointInto(ep, e, v.s, v.lat);
    headingInto(ed, e, v.s);
    // heading follows the motion, so a lane change shows as a gentle slant
    const fx = ed[0] * v.v - ed[1] * v.latV, fz = ed[1] * v.v + ed[0] * v.latV;
    const n = Math.hypot(fx, fz);
    v.x = ep[0]; v.z = ep[1];
    // C07 (rules.smoothHeading): the slant is kept against the link, not the compass, so a car standing on a bend
    // turns with the road when it creeps on, never all at once
    if (rules.smoothHeading) {
      if (n > 0.05) { v.dx = fx / n; v.dz = fz / n; v.slant = Math.atan2(v.latV, v.v); return; }
      const a = v.slant || 0, c = Math.cos(a), sn = Math.sin(a);
      v.dx = ed[0] * c - ed[1] * sn; v.dz = ed[1] * c + ed[0] * sn;
      return;
    }
    // (rules.linkSpeeds: standing, it keeps the heading it had; snapping back to the lane's would turn its body
    // on the spot, a sweep the guard never checks: a long truck's tail swung onto the pavement)
    if (n > 0.05) { v.dx = fx / n; v.dz = fz / n; } else if (!rules.linkSpeeds || v.v > 0.05 || !v.dx && !v.dz) { v.dx = ed[0]; v.dz = ed[1]; }
  }

  // try to put a new vehicle of `kind` on a random lane spot that `where(x, z)` accepts
  function spawn(kind, where, tries = 24, near = null) {
    const spec = kinds.spec[kind];
    const { edges: pool, cum, total } = near ? nearPool(near, !!spec.bus) : poolOf(!!spec.bus);
    if (!pool.length) return null;
    for (let k = 0; k < tries; k++) {
      const r = rnd() * total;
      let a = 0, b = pool.length - 1;
      while (a < b) { const m = (a + b) >> 1; if (cum[m] < r) a = m + 1; else b = m; }
      const e = pool[a];
      const lane = spec.bus ? (e.busLane ?? 0) : Math.floor(rnd() * e.lanes.length);
      if (e.busOnly && !spec.bus && e.busOnly[lane]) continue; // N13: a bus lane in its hours is for buses
      if (e.closed || (e.double && rules.noDoubles)) continue; // (C08: never on a street's second drawing)
      const lo = past(e) + spec.L / 2 + 2, hi = e.sStop - spec.L / 2 - 4;
      if (hi <= lo) continue;
      const s = lo + rnd() * (hi - lo);
      if (e.blockAt != null && s + spec.L / 2 + 3 > e.blockAt && s - spec.L / 2 < e.blockAt + 3) continue;
      pointInto(ep, e, s, e.lanes[lane]);
      const x = ep[0], z = ep[1];
      if (!where(x, z, e, s)) continue; // (C06: the link and where along it too)
      // room in that lane, ahead and behind (only the cars on this edge can be in the way)
      let ahead = Infinity, aheadV = 0, clash = false;
      for (const o of onEdge[e.index]) {
        if (Math.abs(o.lat - e.lanes[lane]) > 2.2) continue;
        const d = o.s - s, need = (o.L + spec.L) / 2 + 7;
        if (Math.abs(d) < need) { clash = true; break; }
        if (d > 0 && d < ahead) { ahead = d - (o.L + spec.L) / 2; aheadV = o.v; }
      }
      if (clash) continue;
      if (rules.guard) { // N13: nor touching anyone near, in any lane or turn
        headingInto(ed, e, s);
        if (vehicles.some(o => Math.abs(o.x - x) < 16 && Math.abs(o.z - z) < 16
          && bodiesTouch(x, z, ed[0], ed[1], spec.L / 2 + 0.6, spec.W / 2 + 0.3, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2))) continue;
      }
      return newVehicle(kind, spec, e, lane, s, x, z, ahead, aheadV);
    }
    return null;
  }
  // C07: a vehicle of `kind` on `lane` of e at s, if nobody is there (the driver's car where its task starts)
  function spawnAt(kind, e, lane, s, extra = {}) {
    const spec = kinds.spec[kind];
    pointInto(ep, e, s, e.lanes[lane]);
    const x = ep[0], z = ep[1];
    headingInto(ed, e, s);
    if (vehicles.some(o => Math.abs(o.x - x) < 16 && Math.abs(o.z - z) < 16
      && bodiesTouch(x, z, ed[0], ed[1], spec.L / 2 + 0.6, spec.W / 2 + 0.3, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2))) return null;
    return newVehicle(kind, spec, e, lane, s, x, z, Infinity, 0, extra);
  }
  function newVehicle(kind, spec, e, lane, s, x, z, ahead, aheadV, extra = {}) {
    const v = {
      id: nextId++, kind, L: spec.L, W: spec.W, H: spec.H, bus: !!spec.bus, tint: rnd(),
      // C06 (linkSpeeds): the share of each link's limit this driver keeps, and the vehicle's own top speed
      drive: rules.linkSpeeds ? 0.88 + rnd() * 0.12 : 1, top: spec.top ?? Infinity,
      vmax: speedLimit ? Math.min(speedLimit, spec.vmax * (0.88 + rnd() * 0.24)) : spec.vmax * (0.88 + rnd() * 0.24), accel: spec.accel,
      e, lane, wantLane: lane, lat: e.lanes[lane], latV: 0, s, v: 0, acc: 0, turn: null, next: null,
      committed: false, gone: false, exitAhead: false, occ: null, dwell: 0, dwellFor: 8, served: null, stuck: 0,
      // (C06: its heading where it stands, not the link's end's)
      x, z, dx: headingInto(ed, e, s)[0], dz: ed[1], slant: 0, pos: s, idx: 0, yieldT: 0, going: false, col: null, halted: false, waitFor: "",
      servedAlong: -Infinity, atStop: null, ghost: -1,
      // (C07's and C08's state, all made here, so every vehicle has one shape and the engine's property reads stay
      // quick: added one by one as each came up, they made the step twice as slow)
      blocker: null, yieldTo: null, backLeft: 0, yieldFor: 0, swapped: false, blockedT: 0, noDrift: false, personT: 0, personBack: 0,
      personAt: null, personHold: 0, egoLaneT: 0, waitsOn: null, waitBody: false, hit: null, through: null, jamT: 0, backed: 0,
      backing: false, backHold: 0, backFor: null, letBy: null, letAt: null, token: 0, softT: 0, lineT: 0, laneWaitT: 0, siwT: -1, siwNext: null,
      siwHeld: null, focusD: 0, y: 0, mergeHeld: null,
      ...extra,
    };
    // start at a speed that suits the gap ahead
    v.v = Math.min((rules.linkSpeeds ? speedOn(v, e) : v.vmax) * 0.8, Math.sqrt(Math.max(0, 2 * BRAKE * (Math.min(ahead, 80) - S0))) + aheadV * 0.5);
    plan(v);
    vehicles.push(v);
    onEdge[e.index].push(v);
    place(v);
    return v;
  }

  function leaveEdge(v) {
    const l = onEdge[v.e.index], i = l.indexOf(v);
    if (i >= 0) { l[i] = l[l.length - 1]; l.pop(); }
  }

  function remove(v) {
    v.gone = true; // (C07: whoever was giving way to it, or blocked by it, lets go)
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
  // (C08: and who it is, lead.who, for rules.unjam)
  const lead = { gap: Infinity, speed: 0, who: null };
  function leaderOf(v) {
    lead.gap = Infinity; lead.speed = 0; lead.who = null;
    const list = listAt(laneOf(v));
    const ahead = list[v.idx + 1];
    if (ahead) { lead.gap = ahead.pos - v.pos - (ahead.L + v.L) / 2; lead.speed = ahead.v; lead.who = ahead; }
    else if (!v.turn && v.next) {
      // past the end of this edge: the last car in the lane it turns into
      const { m, toLane } = v.next;
      const nl = listAt(key(m.to, toLane));
      if (nl.length) {
        // through the box is about the distance to the junction centre and out again
        const first = nl[0];
        lead.gap = (v.e.len - v.s) + first.pos - (first.L + v.L) / 2; lead.speed = first.v; lead.who = first;
      }
    }
    if (rules.followTurns) followTurning(v);
    if (rules.zipper && !v.turn && v.next && (v.e.giveWay || v.e.priority || v.next.m.type === "straight")) zipperLead(v);
    if (rules.taper && !v.turn && v.e.laneEnd) taperLead(v);
    return lead;
  }
  // C11 (rules.taper): the zipper on the move where a lane ends. A car in a lane that goes on, beside a lane that ends,
  // follows a car there that would move over into its lane once that one is wholly ahead of its nose (keeping room for
  // it to come in, MERGE_ROOM); a car that would move over keeps behind the car ahead in the lane it joins (AHEAD_ROOM),
  // so a gap opens beside it. Within the taper's stretch (the link from its start to the lane's end) and TAPER_BEFORE.
  // (TAPER_BEFORE, ours: the zipper begins this far before the taper's stretch, so a car coming onto the link meets it)
  const MERGE_ROOM = END_ROOM + 2, AHEAD_ROOM = 2.5, TAPER_BEFORE = 10;
  function taperLead(v) {
    const e = v.e, front = v.s + v.L / 2;
    if (!ends(e, v.lane)) {
      for (const dl of [-1, 1]) {
        const l = v.lane + dl;
        if (l < 0 || l >= e.lanes.length || !ends(e, l) || front < e.laneEnd[l] - e.taperLen - TAPER_BEFORE) continue;
        for (const o of listAt(key(e, l))) {
          if (o === v || o.turn || o.wantLane !== v.lane) continue;
          const g = (o.s - o.L / 2) - front;
          if (g < 0) continue;
          if (g - MERGE_ROOM < lead.gap) { lead.gap = g - MERGE_ROOM; lead.speed = o.v; lead.who = o; }
        }
      }
      return;
    }
    if (v.wantLane === v.lane || front < e.laneEnd[v.lane] - e.taperLen - TAPER_BEFORE) return;
    const l = v.lane + Math.sign(v.wantLane - v.lane);
    for (const o of listAt(key(e, l))) {
      if (o === v || o.turn || o.s + o.L / 2 <= front) continue;
      const g = (o.s - o.L / 2) - front - AHEAD_ROOM;
      if (g < lead.gap) { lead.gap = g; lead.speed = o.v; lead.who = o; }
    }
  }
  // C08 (rules.zipper): at a merge (a ramp joining a freeway at one point, giveWay and priority, knot 6 of
  //, or two links running straight on into one), the cars of the two links going
  // into the same lane beyond take it one after the other, as a zipper: each follows the one of the other link nearer the merge, by how far each front has
  // left to go (the ramp's car behind when they are level). Before, a ramp's car and the freeway's met side by side at
  // the merge point and stood, each in the other's way.
  const ZIP_M = 40;
  function zipperLead(v) {
    const e = v.e, rv = e.sOut - v.s - v.L / 2;
    if (rv > ZIP_M) return;
    if (!intoNode) sharedNode(e.to);
    for (const g of intoNode.get(e.to) || EMPTY) {
      if (g === e) continue;
      // (a merge of equals: two giving way, or two with the right of way; where one gives way to the other, the merge's
      // own rule has it wait for a gap, and the one with the right of way never slows for it)
      const merge = (e.giveWay && g.giveWay) || (e.priority && g.priority);
      for (const o of onEdge[g.index]) {
        // (at a merge, or where two links run straight on into one, two drawings of a street joining)
        // (the second only for two approaches of one road, one group at the junction: two streets, each with its own
        // light, are not a zipper)
        if (!o.next || o.next.m.to !== v.next.m.to || o.next.toLane !== v.next.toLane || !(merge || (o.next.m.type === "straight" && v.next.m.type === "straight" && g.axis === e.axis))) continue;
        const ro = g.sOut - o.s - o.L / 2;
        if (ro > rv || (ro === rv && !e.giveWay)) continue;
        const gap = rv - ro - o.L;
        if (gap < lead.gap) { lead.gap = gap; lead.speed = o.v; lead.who = o; }
      }
    }
  }
  // C08 (rules.followTurns), N14's (tag N14-lane-change-fix, commit d3aec2f): a vehicle turning off v's lane (or, in a
  // turn, ahead of v on the way out of the same lane) is still in front of v until its tail is through the junction,
  // whichever street it turns into: v follows it, so its tail has room to swing (the car behind drove up to its bumper
  // and the turn could not swing out)
  function followTurning(v) {
    const from = v.turn ? v.turn.fromLane : v.lane, list = turning[v.e.index];
    for (let i = 0; i < list.length; i++) {
      const o = list[i];
      // (not one giving way to v or backing up for it: v goes by it, C07's pairs and rules.unjam; and v in its own turn
      // follows only one turning into the same link: along two curves that part, how far each has come says nothing
      // of which is in front, and v stood behind a van turning right as it went straight on)
      if (o === v || o.turn.fromLane !== from || o.yieldTo === v || o.letBy === v || (v.turn && o.turn.to !== v.turn.to)) continue;
      const along = v.turn ? o.turn.u - v.turn.u : (v.e.sOut - v.s) + o.turn.u;
      if (along <= 0 || o.turn.u > o.turn.q.len + o.L) continue;
      const gap = along - (o.L + v.L) / 2;
      if (gap < lead.gap) { lead.gap = gap; lead.speed = o.v; lead.who = o; }
    }
  }

  // C08 (rules.followBoth), N14's sideGap: the nearest vehicle ahead on v's link whose body v would run into, its offset
  // across the link within half their two widths (and `m` more), bumper to bumper, or Infinity: a car part way across
  // into another lane, either way, is in front of the cars behind it in both (the lanes' lists hold it in one, C07's
  // ghost in the other). A car changing lanes followed only the car ahead in its new lane and ran up to a car standing
  // in the lane it was leaving.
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
  const sideLead = { speed: 0, who: null };
  function sideGap(v, m) {
    if (v.turn) return Infinity;
    let best = Infinity;
    const dv = drifting(v);
    // (only where someone on the link is part way across: most links, most steps, nobody is)
    if (!dv && driftOn[v.e.index] !== time) return Infinity;
    reachOf(v);
    const va = reach[0], vw = reach[1];
    for (const o of onEdge[v.e.index]) {
      if (o === v || o.s < v.s || (o.s === v.s && o.id > v.id) || (o.lane === v.lane && !dv && !drifting(o))) continue;
      reachOf(o);
      if (Math.abs(o.lat - v.lat) >= vw + reach[1] + m) continue;
      const g = o.s - v.s - va - reach[0];
      if (g < best) { best = g; sideLead.speed = o.v; sideLead.who = o; }
    }
    return best;
  }

  // may v's front cross its stop line now? (signal or give-way, room beyond, right lane, the
  // zebra just ahead empty)
  // why v waits at its line (N13, the hover card): "" when it may go
  function mayEnter(v, env, atLine) {
    const e = v.e;
    // in the wrong lane for its turn: keep trying to change lanes, or go another way once at the line
    // (rules.laneGiveUp: the driver's car with a turn asked of it does not take another way at its line at once:
    // it waits there for the lane, EGO_LANE_WAIT at most, then gives the turn up, as C07 meant; it went on straight
    // across Broadway in Oakland in the lane beside its turn's, and its route went round the long way)
    if (!compatible(v) && !(atLine && !(rules.laneGiveUp && v.ego?.intent && v.egoLaneT <= EGO_LANE_WAIT) && replanFromLane(v))) return (v.waitFor = "a lane change", false);
    if (env.busy && env.busy[e.cwIn]) return (v.waitFor = "people on the crossing", false);
    if (env.busy) { const sw = sweepOf(v); for (let i = 0; i < sw.length; i++) if (env.busy[sw[i]]) return (v.waitFor = "people on the crossing", false); }
    const { m, toLane } = v.next;
    const nl = listAt(key(m.to, toLane));
    if (nl.length) {
      const last = nl[0];
      // (rules.unjam: and whom it waits on, v.waitsOn: the last in that lane)
      if (last.pos - last.L / 2 < past(m.to) + v.L + 1.5) {
        // C08 (rules.unjam, spill-back): stood at its line longer than PATIENCE for room beyond, it takes another way it
        // may take from its lane where there is room, as a driver stuck behind a full street gives up and turns off
        // (a ring of full queues round a block, each waiting for room in the next, comes apart where one turns away)
        if (!(rules.spillBack && atLine && v.softT > PATIENCE && !v.ego && turnAway(v))) { v.waitsOn = last; return (v.waitFor = "room beyond the junction", false); } // no room: don't block the box
        return mayEnter(v, env, atLine);
      }
    }
    if (m.to.blockAt != null && m.to.blockAt < past(m.to) + v.L + 2) return (v.waitFor = "a closure", false);
    if (e.stopSign && !v.halted) return (v.waitFor = "the stop sign", false); // N13: stop, then go when clear
    // C08 (rules.unjam, N14's): waiting at its line longer than PATIENCE for others to go first (to empty the junction,
    // to come round, to turn across it), it goes when its way is clear, as a driver at last pulls out: the guard still
    // keeps everyone apart; and one a ring waiting on rules only lets go first (v.token)
    const bold = rules.unjam && (v.softT > PATIENCE || v.token > time);
    // C08 (rules.throughShort, N14's): onto a link too short to wait on only when it can go on through (bold, on any
    // green there, however short: it may wait at that light on the short link, never go onto it on a red)
    if (rules.throughShort) { v.through = null; if (tooShort(v, m.to) && !throughOk(v, m.to, toLane, env, bold)) return (v.waitFor = "room to go through the junction ahead", false); }
    // (read after throughShort, which may ask the next junction's light: env.light answers in one shared object)
    const light = env.light ? env.light(e.to, e.axis) : null;
    // N13: a big real junction takes longer to clear than its all red, so a green waits for the box to empty of the
    // approaches before it (the grid's boxes clear within the all red)
    // (C08: and on a green, waiting BOX_PATIENCE for the box to empty, it goes when its own way through is clear, the
    // paths' and the guard's tests still to pass: with the crowd on, one car in the junction waiting for people on its
    // way out held a whole green from the cars behind it)
    if (light && light.go && rules.clearBox && !bold && !(rules.unjam && v.softT > BOX_PATIENCE) && othersInside(box(e.to), axisOf(box(e.to), e.axis)) > 0) {
      if (rules.unjam) v.waitsOn = holderAt(e.to, e.axis);
      return (v.waitFor = "cars in the junction", false);
    }
    if (rules.crossLanes && !crossingClear(v, m, toLane, bold)) { v.waitsOn = held; return (v.waitFor = "a car crossing its lane", false); }
    // (C07: at a red its path does not matter yet; the red is why it waits, and the path test is not run for a queue)
    //(the pilot tasks: the driver's car, where its task switches it on (web/src/car/drive.js setRightOnRed),
    // turns right on red after a full stop at its line, California Vehicle Code 21453(b), when its path, the lane it
    // joins and the crossing it turns over are clear; every other vehicle, and the car in every other task, as before)
    // (the full stop once: let go after it, it may roll on to its line and through without stopping again, v.rorLatch,
    // until it commits)
    if (rules.pathClear && light && !light.go && v.ego?.rightOnRed && m.type === "right" && ((atLine && v.v < 0.3) || v.rorLatch === e.to)
        && !(env.busy && env.busy[m.to.cwOut]) && (!rules.crossLanes || crossingClear(v, m, toLane, false)) && pathClear(v, false, atLine, env)) return (v.rightOnRedT = time, v.rightOnRedNode = e.to, v.rorLatch = e.to, v.waitFor = "", true);
    if (rules.pathClear && light && !light.go) return (v.waitFor = "the red light", false);
    if (rules.pathClear && !pathClear(v, bold, atLine, env)) { v.waitsOn = held; return (v.waitFor = "a car crossing its path", false); }
    if (light) return light.go ? (v.waitFor = "", true) : (v.waitFor = "the red light", false);
    // no signals: the zebra it turns into must be empty too, so it never waits in the box
    if (env.busy && env.busy[m.to.cwOut]) return (v.waitFor = "people on the crossing", false);
    // N13: a roundabout's entry gives way to the cars going round, and goes only with room for two beyond, so the
    // circle never fills; the cars going round go on
    if (e.giveWay && !bold && circling(e, v)) return (v.waitFor = "cars going round", false);
    if (e.giveWay && nl.length && nl[0].pos - nl[0].L / 2 < past(m.to) + 2 * (v.L + S0) + 3) return (v.waitFor = "room on the circle", false);
    // (rules.mergeGap: a ramp with its gap and its room goes, without taking turns with the through road)
    if (e.giveWay && rules.mergeGap) return (v.waitFor = "", true);
    // going round: on, unless an entering car is still in the junction (it never waits its turn otherwise)
    // (rules.mergeGap: the through road at a merge goes on; the ramp waited for its gap)
    if (e.priority) { const b = box(e.to); return !rules.mergeGap && !bold && othersInside(b, axisOf(b, e.axis)) > 0 ? (v.waitFor = "cars in the junction", false) : (v.waitFor = "", true); }
    // give way to anyone in the junction from the other axis, and take turns
    const b = box(e.to);
    if (othersInside(b, axisOf(b, e.axis)) > 0 && !bold) {
      if (rules.unjam) v.waitsOn = holderAt(e.to, e.axis);
      return (v.waitFor = "cars in the junction", false);
    }
    if (b.serve === null || b.serve === e.axis || bold) return (v.waitFor = "", true);
    return (v.waitFor = "its turn", false);
  }
  // C08 (rules.throughShort), N14's (tag N14-lane-change-fix, commit d3aec2f): a link so short that v cannot stand on it
  // clear of the junction behind (two junctions a few metres apart): v goes onto it only when it can go on
  // through the junction at its end without stopping (that junction's light green for long enough, nobody else's cars
  // in it, room beyond), and is in that junction as soon as it is on the link. A car stood on such a link at its red
  // with its nose in the junction ahead and its tail in the one behind, and the cars it stood across waited for it.
  // (C08: and only where the junction behind it is anyone else's way too: a point where one link runs on into the next,
  // its lanes changing, holds nobody up by a car standing across it; a stop sign at the short link's end stops it there
  // as at any other, so it is not a way through without stopping)
  // (C08: too short for the whole vehicle to stand between the two junctions, clear of the one behind, at its line:
  // N14's test, its front past the line as soon as it is on the link, let a car stand with its tail in the junction
  // behind, which counted it inside while it waited at the next)
  const tooShort = (v, f) => f.moves.length > 0 && f.sStop - f.sIn < v.L + S0 / 2 && sharedNode(f.from);
  // C08 (rules.throughShort): onto a link too short to brake on, the speed to come onto it at is its fastest way on's
  //(its moves are planned only on arrival, and one is then taken that the car can make at its speed, moveFits: a car
  // came off 35 mph onto a 2.5 m link at 14 m/s and was in its turn into a 25 mph street at once)
  const moveSpeed = (v, m) => Math.min(rules.linkSpeeds ? speedOn(v, m.to) : m.to.vmax, m.type === "straight" ? Infinity : TURN_SPEED);
  function beyondShort(v) {
    const f = v.next.m.to;
    if (!rules.throughShort || !tooShort(v, f)) return Infinity;
    //(of the ways it checked it may go on by, once checked, mayEnter's throughOk: those it will choose among)
    let fast = 0;
    for (const m of v.through?.length ? v.through : f.moves) fast = Math.max(fast, moveSpeed(v, m));
    return fast || Infinity;
  }
  const moveFits = (v, m) => moveSpeed(v, m) >= v.v - 0.3;
  let intoNode = null; // node -> the links that end there (worked out when first asked, and again for each window)
  function sharedNode(node) {
    if (!intoNode) { intoNode = new Map(); for (const g of net.edges) { const l = intoNode.get(g.to); if (l) l.push(g); else intoNode.set(g.to, [g]); } }
    const ins = intoNode.get(node) || EMPTY;
    return ins.length > 1 || ins.some(g => g.moves.length > 1);
  }
  //may v make a move of `type` from `lane` of f? (as compatible: a lane the data lets make no move makes any)
  function moveFromLane(v, f, lane, type) {
    if (f.laneTurns || f.busOnly) return laneTurns(v, f, lane, type) || !f.moves.some(x => laneTurns(v, f, lane, x.type));
    if (type === "straight" || !f.moves.some(x => x.type === "straight")) return true;
    return type === "right" ? lane === 0 : lane === f.lanes.length - 1;
  }
  //the lane of m.to a move from `lane` goes into (as setTarget, without its side by side turns)
  function laneInto(v, m, lane) {
    const n = m.to.lanes.length;
    return m.type === "right" ? 0 : m.type === "left" ? n - 1 : Math.min(lane, n - 1);
  }
  // (whom it waits on there, v.waitsOn, for rules.unjam: one in that junction from another way, or the last in the lane
  // it would go on into)
  function throughOk(v, f, lane, env, bold = false) {
    if (f.blockAt != null || (env.busy && env.busy[f.cwIn])) return false;
    const b = box(f.to);
    if (othersInside(b, axisOf(b, f.axis)) > 0) { v.waitsOn = holderAt(f.to, f.axis); return false; }
    const light = env.light ? env.light(f.to, f.axis) : null;
    // (with no signal there, its approach wants its turn now: the junction serves an approach only while someone waits
    // at its line, and nobody would, the car waiting to go through standing before the short link)
    if (!light) b.now[axisOf(b, f.axis)] = true;
    if (light && bold && (!light.go || light.amber)) return false; // (bold: a green there, however short, never a red)
    if (light && !bold) {
      // its front over f's stop line before the amber, from where it is now, speeding up from its speed (a second to
      // spare)
      const d = Math.max(0, (v.e.sOut - v.s - v.L / 2) + (v.next ? v.next.chord : 0) + (f.sStop - f.sIn));
      const t = (Math.sqrt(v.v * v.v + 2 * v.accel * d) - v.v) / v.accel;
      if (!light.go || light.amber || light.remaining - amberOf(f) < t + 1) return false;
    } else if (!light && ((f.giveWay && circling(f, null)) || (!f.priority && !bold && b.serve !== null && b.serve !== f.axis))) return false;
    const ok = [];
    for (const m of f.moves) {
      if (shut(v, m.to) || !moveFromLane(v, f, lane, m.type) || (env.busy && env.busy[m.to.cwOut])) continue;
      const nl = listAt(key(m.to, laneInto(v, m, lane)));
      if (nl.length && nl[0].pos - nl[0].L / 2 < past(m.to) + v.L + 1.5) { v.waitsOn ||= nl[0]; continue; }
      ok.push(m);
    }
    if (!ok.length) return false;
    v.waitsOn = null;
    v.through = ok;
    return true;
  }
  // N13 (rules.crossLanes): may v turn now without crossing another lane of its link where a car is at the line or in
  // its own turn, and does no one cross v's lane in a turn under way; and has no one committed to its lane this step?
  // (rules.unjam: bold, it goes when nobody has taken its lane; `held` names the one in its way)
  function crossingClear(v, m, toLane, bold = false) {
    const e = v.e, n = e.lanes.length;
    held = null;
    if (committedNow.has(key(m.to, toLane))) { held = committedTo.get(key(m.to, toLane)) || null; return false; }
    if (bold) return true;
    if (m.type !== "straight") {
      const lo = m.type === "right" ? 0 : v.lane + 1, hi = m.type === "right" ? v.lane : n;
      for (let l = lo; l < hi; l++) {
        for (const o of listAt(key(e, l))) {
          if (o === v || o.turn) continue;
          // (rules.parallelTurns: one turning the same way from a lane that may make that turn turns beside it)
          if (rules.parallelTurns && o.next?.m.type === m.type && ((e.laneTurns && laneTurns(o, e, l, m.type) && laneTurns(v, e, v.lane, m.type)) || (!e.laneTurns && oneTurn(e) === m.type))) continue;
          // (rules.parallelTurns: one coming up behind v that turns into the same road follows v in, so v goes
          // first; waiting for each of them starved a far-lane right turn while the kerb lane kept coming)
          if (rules.parallelTurns && o.next?.m.to === m.to && o.s + o.L / 2 < v.s - v.L / 2) continue;
          if (o.s + o.L / 2 > e.sStop - 8 - o.v * 2 && o.s - o.L / 2 < e.sOut) {
            // (rules.resolvePairs: two at the line each turning across the other's lane, both waiting: a seeded
            // draw made when each came, the lower goes first)
            if (rules.resolvePairs && o.v < 0.1 && o.waitFor === "a car crossing its lane" && crossesLane(o, v.lane) && v.tint < o.tint) continue;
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
  let held = null; // C08 (rules.unjam): the vehicle crossingClear or pathClear last found in the way
  // C08 (rules.unjam): who a junction counts inside it from another approach (one past it whose tail is still in it,
  // too), worked out when first asked each step
  const holders = new Map();
  let holdersAt = -1;
  function holderAt(node, axis) {
    if (holdersAt !== time) {
      holdersAt = time;
      holders.clear();
      for (const o of vehicles) if (o.occ) { const l = holders.get(o.occ.node); if (l) l.push(o); else holders.set(o.occ.node, [o]); }
    }
    for (const o of holders.get(node) || EMPTY) if (o.occ && o.occ.axis !== axis) return o;
    return null;
  }
  const committedTo = new Map(); // C08 (rules.oneIntoLane): lane key -> the one committed into it
  // C08 (rules.unjam): of two waiting on each other, does v go first? (longer at its line, then the lower of a seeded
  // draw, then the older; N14's); both ask, and get the one answer
  const first = (v, o) => (v.lineT !== o.lineT ? v.lineT > o.lineT : v.tint !== o.tint ? v.tint < o.tint : v.id < o.id);
  // C07 (rules.pathClear): may v go into the junction ahead without its path through it meeting the path of anyone
  // already in it (turning through it, or committed to it)? Where a street narrows or two streets meet askew, two moves
  // on one green can cross (a one-way street of two lanes becoming two-way, its far lane going on as cars from the
  // other way turn off): a car whose path would meet theirs waits at its line until they are through. A car following
  // into the same lane is the car-following model's, not this.
  // C08 (rules.pathAhead, N14's): looked at from PATH_LOOK metres before its line and its braking distance (further
  // back the line is far enough to stop for), and nobody stands in its way now: not on its link ahead of it in another
  // lane, not in the junction, not on the first metres beyond (a car standing half across, one waiting beside it in
  // the lane its tail swings over), unless it goes now at last (bold: the guard keeps it from touching anyone)
  const pv = [0, 0, 0, 0], po = [0, 0, 0, 0], wp = [0, 0], wd = [0, 0];
  const way = [];
  function pathClear(v, bold = false, atLine = false, env = null) {
    const e = v.e, list = inJunction.get(e.to);
    held = null;
    if (rules.pathAhead) {
      const toLine = e.sStop - v.s - v.L / 2;
      if (!atLine && toLine > PATH_LOOK + v.v * v.v / (2 * BRAKE)) return true;
      if (!bold && standsInWay(v)) return false;
    }
    if (!list) return true;
    const q = turnCurve(v, e.lanes[v.lane]), hl = v.L / 2 + 0.2, hw = v.W / 2 + 0.2;
    for (const o of list) {
      // (one held up by v itself, its body in v's way, waits for v: v goes first)
      // (and one standing in the junction for more than PATH_STAND seconds is the guard's: v waiting for it there
      // could wait for ever on whatever holds it, a queue v itself stands in)
      if (o === v || o.blocker === v || o.yieldTo || (o.v < 0.1 && o.stuck > PATH_STAND)) continue;
      if (!o.turn && !(o.committed && o.next)) continue; // (through it since the list was made)
      const to = o.turn ? o.turn.to : o.next.m.to, toLane = o.turn ? o.turn.toLane : o.next.toLane;
      if (to === v.next.m.to && toLane === v.next.toLane) continue;
      const oq = o.turn ? o.turn.q : turnCurve(o), u0 = o.turn ? Math.min(1, o.turn.u / oq.len) : 0;
      for (let i = 0; i <= 8; i++) {
        quadInto(pv, q, i / 8);
        for (let j = 0; j <= 8; j++) {
          quadInto(po, oq, u0 + (1 - u0) * j / 8);
          if (bodiesTouch(pv[0], pv[1], pv[2], pv[3], hl, hw, po[0], po[1], po[2], po[3], o.L / 2, o.W / 2)) { held = o; return false; }
        }
      }
    }
    return true;
  }
  // does anyone stand in v's way ahead: along its lane to its link's end, round its turn and its length into the next
  // link? (those in the junction moving through it are the paths' test above; one ahead in its own lane, or into its
  // own lane beyond, is the car-following model's)
  function standsInWay(v) {
    //(once a step: mayEnter asks again as the front reaches the line)
    if (v.siwT === time && v.siwNext === v.next) { held = v.siwHeld; return !!held; }
    v.siwT = time; v.siwNext = v.next;
    v.siwHeld = standsInWayNow(v) ? held : null;
    return !!v.siwHeld;
  }
  function standsInWayNow(v) {
    const e = v.e, f = v.next.m.to, toLane = v.next.toLane;
    way.length = 0;
    let x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
    const add = (x, z, dx, dz) => { way.push(x, z, dx, dz); if (x < x0) x0 = x; if (x > x1) x1 = x; if (z < z0) z0 = z; if (z > z1) z1 = z; };
    for (let s = v.s + PATH_STEP; s < e.sOut; s += PATH_STEP) { pointInto(wp, e, s, e.lanes[v.lane]); headingInto(wd, e, s); add(wp[0], wp[1], wd[0], wd[1]); }
    const q = turnCurve(v, e.lanes[v.lane]);
    for (let u = 0; u < q.len + PATH_STEP; u += PATH_STEP) { quadInto(pv, q, Math.min(1, u / q.len)); add(pv[0], pv[1], pv[2], pv[3]); }
    for (let s = f.sIn + q.skip + PATH_STEP; s <= f.sIn + q.skip + v.L / 2 + 1; s += PATH_STEP) { pointInto(wp, f, s, f.lanes[toLane]); headingInto(wd, f, s); add(wp[0], wp[1], wd[0], wd[1]); }
    const r = v.L / 2 + v.W / 2 + 0.2, lv = liftAt(v);
    const ci0 = Math.floor((x0 - r) / CELL) - 1, ci1 = Math.floor((x1 + r) / CELL) + 1, ck0 = Math.floor((z0 - r) / CELL) - 1, ck1 = Math.floor((z1 + r) / CELL) + 1;
    for (let ci = ci0; ci <= ci1; ci++) for (let ck = ck0; ck <= ck1; ck++) {
      const cell = near.get(ci * 100003 + ck);
      if (!cell) continue;
      for (const o of cell) {
        if (o === v || o.gone || o.turn || (o.committed && o.next) || (o.e === e && o.lane === v.lane) || (o.e === f && o.lane === toLane)) continue;
        const ro = o.L / 2 + o.W / 2;
        if (o.x < x0 - r - ro || o.x > x1 + r + ro || o.z < z0 - r - ro || o.z > z1 + r + ro || levelApart(v, o, lv)) continue;
        for (let i = 0; i < way.length; i += 4) {
          if (bodiesTouch(way[i], way[i + 1], way[i + 2], way[i + 3], v.L / 2 + 0.1, v.W / 2 + 0.1, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) { held = o; return true; }
        }
      }
    }
    return false;
  }
  // C07 (rules.parallelTurns): the lanes of e that may make a move of `type`, kerb side first
  // (a link whose only way on is one turn, untagged: every lane makes it)
  function turnLanes(e, type, v) {
    const out = [];
    for (let l = 0; l < e.lanes.length; l++) if (laneTurns(v, e, l, type) || (!e.laneTurns && oneTurn(e) === type)) out.push(l);
    return out;
  }
  const oneTurn = e => (e.moves.length && e.moves.every(m => m.type === e.moves[0].type) && e.moves[0].type !== "straight" ? e.moves[0].type : null);
  // C07: does o, at its line, turn across lane l of its link?
  function crossesLane(o, l) {
    const t = o.next?.m.type;
    return t === "right" ? l < o.lane : t === "left" ? l > o.lane : false;
  }
  // N13: is a car going round the circle near this entry? (in the junction from the circle, or close to its line)
  function circling(e, v) {
    const b = box(e.to);
    for (const g of e.yieldFrom || []) {
      if (b.inside[g.axis] > 0) return true;
      // (rules.mergeGap: a ramp looks only at the through lane that goes on into the lane it joins)
      const joins = rules.mergeGap && v?.next ? g.moves.find(m => m.to === v.next.m.to)?.to : null;
      for (let l = 0; l < g.lanes.length; l++) {
        if (joins && Math.min(l, joins.lanes.length - 1) !== v.next.toLane) continue;
        const list = listAt(key(g, l));
        const front = list[list.length - 1];
        // one coming round to this junction (one standing in a queue gives the entry its gap; C06, rules.mergeGap: a
        // gap of MERGE_GAP seconds at its speed, as a ramp onto a freeway takes)
        if (front && !front.turn && front.v > 0.5 && g.sOut - front.s < 14 + front.v * (rules.mergeGap ? MERGE_GAP : 1.8)) return true;
      }
    }
    return false;
  }

  // the next bus stop ahead of a bus on e it has not served: the grid's one a link, or (N13) a real link's several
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
    //(the car park: the driver's car turned off the road into a lot moves on the lot's own path,
    //src/car/lot.js; at first (1) it stands in its lane as an obstacle, then (2) it is off the road's lists)
    if (v.offNet) { v.blocker = null; v.waitsOn = null; v.yieldTo = null; return; }
    const e = v.e;
    v.blocker = null;
    v.waitsOn = null; v.waitBody = false; // (rules.unjam: whom it waits on this step, and whether by body)
    if (rules.resolvePairs && v.yieldTo && giveWay(v, dt, env)) return;
    // C07 (resolvePairs): held more than PERSON_WAIT s by a person in its way (one on a crossing its body blocks in
    // turn: each waited for the other), it backs off up to PERSON_BACK m, never into anyone, and lets them by
    // (the driver's car, held EGO_PERSON_WAIT s, backs off further, out of the junction, and waits EGO_PERSON_HOLD s
    // there for the people to clear: a corner's people stood pinned in its turn's sweep)
    const backMax = v.ego && v.personT > EGO_PERSON_WAIT ? EGO_PERSON_BACK : PERSON_BACK;
    if (rules.resolvePairs && v.personT > PERSON_WAIT && (v.personBack ?? 0) < backMax) {
      const ds = -Math.min(BACK_SPEED * dt, backMax - (v.personBack ?? 0)), room = v.turn ? v.turn.u + v.e.sOut - v.L / 2 : v.s - v.L / 2;
      v.v = 0; v.acc = 0; v.stuck += dt;
      if (room + ds > 0 && !blockedAt(v, ds, 0, env)) {
        v.noDrift = true; advance(v, ds); v.personBack = (v.personBack ?? 0) - ds; v.waitFor = "backing off for a person";
        if (v.ego && v.personBack >= EGO_PERSON_BACK - 1e-6) v.personHold = EGO_PERSON_HOLD;
        return;
      }
      v.personBack = backMax; // (no room behind: it waits)
      if (v.ego && backMax === EGO_PERSON_BACK) v.personHold = EGO_PERSON_HOLD;
    }
    if (v.ego && v.personHold > 0) { v.personHold -= dt; v.v = 0; v.acc = 0; v.stuck += dt; v.waitFor = "waiting for people to clear"; return; }
    // C08 (rules.unjam): having backed up to make room, it stands a moment, so the one it made room for goes by first
    // (driving straight back into the room it made, it and the one behind edged to and fro for ever)
    if (v.backHold > 0) { v.backHold -= dt; v.v = 0; v.acc = 0; v.stuck += dt; v.waitFor = "making room for a vehicle"; return; }
    // N13: the street it meant to turn into closed while it came: it goes another way, when there is one
    if (v.next && !v.committed && !v.turn && v.next.m.to.closed && e.moves.some(x => !shut(v, x.to))) plan(v);
    v.waitFor = ""; // (C06: what it waits for is this step's, never a reason that has since cleared)
    let { gap, speed } = leaderOf(v);
    let vehGap = gap, vehWho = lead.who; // (C08: the vehicle that holds it, for rules.unjam)
    // C07: the driver's car stops where its driver said (stop, pull over, park): a still obstacle there
    if (v.ego && v.ego.stopAt != null && !v.turn) { const g = v.ego.stopAt - (v.s + v.L / 2); if (g < gap) { gap = Math.max(0, g); speed = 0; } }
    let v0 = rules.linkSpeeds ? speedOn(v, v.turn ? v.turn.to : e) : v.vmax;
    v.going = false;
    const busy = env.busy;
    if (v.turn) {
      v0 = rules.curveTurns ? Math.min(v0, v.turn.vt ?? Infinity) : Math.min(v0, TURN_SPEED + (v.next?.m?.type === "straight" ? 4 : 0));
      // somebody on the zebra of the road it turns into: wait in the junction before it
      if (busy && busy[v.turn.to.cwOut]) { const g = toExitZebra(v) - TURN_MARGIN; if (g < gap) { gap = g; speed = 0; } }
    } else {
      // slow for a coming turn
      const toEnd = e.sOut - v.s;
      if (rules.curveTurns) {
        // C06: slow in time for the turn's curve, and for the next link's lower limit (a gentle 70 percent of BRAKE)
        if (v.next) {
          const ahead = Math.min(v.next.vt ?? Infinity, rules.linkSpeeds ? speedOn(v, v.next.m.to) : Infinity, beyondShort(v));
          if (ahead < v0) v0 = Math.min(v0, Math.sqrt(ahead * ahead + 2 * BRAKE * 0.7 * Math.max(0, toEnd)));
        }
      } else if (v.next && v.next.m.type !== "straight" && toEnd < 30) v0 = Math.min(v0, TURN_SPEED + toEnd * 0.2);
      //(rules.egoLaneGap): the driver's car held from the lane it wants by one ahead of it there drops in
      // behind it (the hold is changeLanes', kept while that one is still beside it in that lane, within 30 m)
      if (rules.egoLaneGap && v.ego && v.egoHeld) {
        const o = v.egoHeld, side = Math.sign(v.wantLane - v.lane);
        const d = o.gone || o.turn || o.e !== e || side === 0 ? null : o.pos - v.s;
        if (d === null || (o.lane !== v.lane + side && o.ghost !== v.lane + side) || Math.abs(d) > (o.L + v.L) / 2 + 30) v.egoHeld = null;
        else if (d > 0) v0 = Math.min(v0, Math.max(0, o.v - EGO_DROP_BACK, v.v - EGO_EASE_STEP));
      }
      // the stop line: brake for it unless allowed through (or too close to stop gently)
      const front = v.s + v.L / 2, toLine = e.sStop - front;
      if (v.exitAhead && toLine < 12 && (!v.next || env.vanish?.(v.x, v.z, v))) { v.gone = true; return; } // N13: an exit, always (C06: the vehicle too)
      if (e.stopSign && toLine < S0 + 0.6 && v.v < 0.3) v.halted = true; // stopped at the line (IDM stops S0 short)
      if (!v.next) {
        v.going = true;
        // (C07: the driver's car with no way chosen yet, or at the road's end, stops at its line as for a red light)
        if (v.ego && toLine < gap) { gap = Math.max(0, toLine); speed = 0; v.waitFor = v.ego.waiting; v.going = false; }
      // (rules.unjam: and with its front already over its line, not yet into the junction: a truck on a link
      // shorter than itself, its front over the line as it came on it, never asked for its turn at the junction ahead,
      // and waited for it for ever)
      } else if (!v.committed && toLine > (rules.unjam ? -v.L : -0.01) && toLine < 90) {
        let stop = !mayEnter(v, env, toLine < 6);
        //(C08: its own light read after mayEnter, which may ask the next junction's: env.light answers in one shared
        // object, N14's fix)
        const light = env.light ? env.light(e.to, e.axis) : null;
        // C07: the driver's car held EGO_LANE_WAIT seconds short of its line for the lane its turn needs (a queue
        // standing in it, no gap) gives the turn up and goes on in its own lane, as a driver does; the route finds
        // another way
        if (v.ego) {
          v.egoLaneT = stop && v.waitFor === "a lane change" && v.v < 0.3 ? (v.egoLaneT ?? 0) + dt : 0;
          if (v.egoLaneT > EGO_LANE_WAIT) { v.egoLaneT = 0; giveUpTurn(v); stop = !mayEnter(v, env, toLine < 6); }
        }
        // C08 (rules.unjam): stood LANE_GIVE_UP seconds short of its line unable to get into the lane its way needs (the
        // lane beside a standing queue, no gap ever), it takes a way its own lane goes, as a driver gives up and turns:
        // it held its whole lane behind it for minutes, waiting to merge into a queue that was waiting on it
        if (rules.laneGiveUp && !v.ego) {
          v.laneWaitT = v.wantLane !== v.lane && v.v < 0.3 ? v.laneWaitT + dt : 0;
          if (v.laneWaitT > LANE_GIVE_UP && replanFromLane(v)) { v.laneWaitT = 0; stop = !mayEnter(v, env, toLine < 6); }
        }
        // amber, or a green that ends before it gets there: stop now if it can stop in time
        // (not for a right turn on red let go this step, mayEnter's own test of the red)
        if (!stop && light && v.rightOnRedT !== time && toLine > (v.v * v.v) / (2 * BRAKE) + 1 && (light.amber || light.remaining < toLine / Math.max(v.v, 2) + 0.5)) stop = true;
        if (!light && toLine < 25) { const b = box(e.to); b.now[axisOf(b, e.axis)] = true; }
        if (stop && toLine < gap) { gap = toLine; speed = 0; }
        v.going = !stop;
        // C08 (rules.unjam, N14's): how long it has stood at its line (who goes first of two), and how long it has given
        // way there on a green or with no signal (PATIENCE)
        if (rules.unjam) {
          v.lineT = toLine < S0 + 1 && v.v < 0.5 ? (v.lineT ?? 0) + dt : 0;
          // (not reset when going at last: the step that lets it go and the one that commits it must agree; nor by a red
          // between two greens, only not counted then: a car whose way is crossed through every green, by one standing
          // at another line, goes at last as well)
          v.softT = toLine < S0 + 1.5 ? (v.softT ?? 0) + (v.v < 0.5 && v.waitFor !== "the red light" ? dt : 0) : 0;
        }
        // waiting at a busy zebra with the signals off: after a while it is the cars' turn
        const zebraWait = !light && busy && toLine < 3 && v.v < 0.5 && (busy[e.cwIn] || busy[v.next.m.to.cwOut] || (rules.zebraPatience && sweepOf(v).some(sl => busy[sl])));
        // (rules.unjam: the wait counted on while the car still stands at its line between two people, not begun
        // again each time the crossing is clear for a moment: at a stop sign downtown with the crowd on, the next person
        // stepped out in each moment the driver's car took to make its stop, for minutes)
        v.yieldT = zebraWait ? v.yieldT + dt : rules.zebraPatience && !light && toLine < 3 && v.v < 0.5 ? v.yieldT : 0;
      } else v.going = true;
      // somebody on the zebra ahead: never onto it
      if (busy && busy[e.cwIn]) {
        const g = zIn0(e) - front - ZEBRA_MARGIN;
        if (g > -0.5 && g < gap) { gap = Math.max(0, g); speed = 0; }
      }
      // committed into the junction, the zebra beyond it busy: stop in the box before it
      if (v.committed && busy && busy[v.next.m.to.cwOut]) { const g = toExitZebra(v) - TURN_MARGIN; if (g < gap) { gap = g; speed = 0; } }
      // C08 (rules.blindCross): a crossing with another road and no junction: the one giving way stops short of it
      if (rules.blindCross && e.cross) { const g = crossingAhead(v, front); if (g < gap) { gap = Math.max(0, g); speed = 0; v.waitFor = "traffic on a crossing road"; v.waitsOn = crossWho; } }
      // C11 (rules.taper): the end of a lane that ends: stop short of it if it has not moved over yet
      if (rules.taper && ends(e, v.lane)) {
        const g = e.laneEnd[v.lane] - front;
        if (g > -0.5 && g < gap) { gap = Math.max(0, g); speed = 0; if (g < 3) { v.waitFor = "a gap to move over (its lane ends)"; v.waitsOn = v.mergeHeld; } }
      }
      // N13: a closure across this link: stop before it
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
    // C08 (rules.followBoth, N14's): changing lanes, it follows the car ahead in the lane it leaves too, until it is
    // across; and nobody drives into one ahead half across from the next lane
    const side = rules.followBoth ? sideGap(v, 0.2) : Infinity;
    if (side < gap && drifting(v)) { gap = side; speed = sideLead.speed; }
    if (side < vehGap) { vehGap = side; vehWho = sideLead.who; }
    v.acc = idm(v, gap, speed, v0);
    //(rules.egoLaneGap): the one behind in the lane the driver's car wants, holding its lane change, lets it
    // in: it follows the car's tail as a leader with MERGE_ROOM to spare, braking no harder than BRAKE (taper's zipper)
    if (rules.egoLaneGap && egoNow && egoNow.egoHeld === v && !v.turn) {
      const g = egoNow, side = Math.sign(g.wantLane - g.lane);
      if (!g.turn && g.e === e && side !== 0 && v.lane === g.lane + side && g.s >= v.s && g.s - v.s < (g.L + v.L) / 2 + 30) {
        const room = (g.s - g.L / 2) - (v.s + v.L / 2) - MERGE_ROOM;
        v.acc = Math.min(v.acc, Math.max(-BRAKE, idm(v, Math.max(0.2, room), g.v, v0)));
      }
    }
    // C06 (linkSpeeds): never onto the next link (or through the turn) faster than it allows: brake now as hard as it
    // takes to be at that speed by the end of this link
    if (rules.linkSpeeds && !v.turn && v.next) {
      const ahead = Math.min(v.next.vt ?? Infinity, speedOn(v, v.next.m.to), beyondShort(v));
      if (v.v > ahead) v.acc = Math.min(v.acc, Math.max(-HARD_BRAKE, -(v.v * v.v - ahead * ahead) / (2 * Math.max(0.5, e.sOut - v.s - 0.5))));
    }
    let nv = Math.max(0, v.v + v.acc * dt);
    let ds = (v.v + nv) / 2 * dt;
    // never into the car ahead, nor onto a busy zebra
    if (gap !== Infinity) { const max = Math.max(0, gap - 0.4); if (ds > max) { ds = max; nv = Math.min(nv, max / dt); } }
    if (side !== Infinity && ds > side - SIDE_KEEP) { const max = Math.max(0, side - SIDE_KEEP); ds = Math.min(ds, max); nv = Math.min(nv, max / dt); }
    if (!v.turn && !v.committed && v.next) {
      const front = v.s + v.L / 2;
      if (front + ds > e.sStop) {
        if (v.ego) egoGore(v); // (trial pacing 03: at a freeway's gore, the lane decides)
        if (mayEnter(v, env, true)) commit(v, env.now);
        else { ds = Math.max(0, e.sStop - front); nv = 0; }
      }
    }
    v.noDrift = false;
    if (rules.guard && ds > 0 && blockedAt(v, ds, nv, env)) {
      // C07 (safeLaneChange): a lane change half done pauses when its drift across would touch someone, and the car
      // goes on along the line it is on; otherwise it stands
      if (rules.safeLaneChange && !v.turn && Math.abs(e.lanes[v.lane] - v.lat) > 1e-3 && !blockedAt(v, ds, nv, env, true)) v.noDrift = true;
      else { ds = 0; nv = 0; v.waitFor = v.waitFor || "a vehicle in the way"; if (rules.unjam && v.blocker) { v.waitsOn = v.blocker; v.waitBody = true; } }
    }
    // C08 (rules.unjam, N14's): backed up, it gives that back as it drives on; held bumper to bumper, it waits on the one
    // in front
    if (rules.unjam && ds > 0) v.backed = Math.max(0, (v.backed ?? 0) - ds);
    if (rules.unjam && !v.waitsOn && ds === 0 && vehGap < S0 + 1) { v.waitsOn = vehWho; v.waitBody = true; }
    v.v = nv;
    v.stuck = nv < 0.1 ? v.stuck + dt : 0;
    // (C07: how long a person has held it up; once it moves on again it may back off for the next)
    // (once well past where they stood: moving again at a person's own spot after backing off is not past them)
    if (v.waitFor === "a person in the way") v.personT = (v.personT ?? 0) + dt;
    else if (nv > 0.5 && (!v.personAt || Math.hypot(v.x - v.personAt[0], v.z - v.personAt[1]) > PERSON_PAST)) { v.personT = 0; v.personBack = 0; }
    advance(v, ds);
  }

  // C08 (rules.blindCross): the gap from v's front to where it must stop short of a road it crosses with no junction,
  // giving way, while a vehicle on that road is in the crossing or close enough to reach it in CROSS_LOOK seconds
  // (Infinity when its way is clear); crossWho is that vehicle
  let crossWho = null;
  function crossingAhead(v, front) {
    crossWho = null;
    for (const c of v.e.cross) {
      if (!c[3]) continue;
      const ahead = c[0] - front;
      if (ahead < -v.L || ahead > 15 + v.v * v.v / (2 * BRAKE)) continue;
      // (the other link and its half width, worked out once a crossing)
      const g = c.link === undefined ? (c.link = net.byId.get(`L${c[1]}`) || null) : c.link;
      if (!g) continue;
      const half = c.half ?? (c.half = Math.max(...g.lanes.map((l, i) => Math.abs(l) + (g.laneWidth?.[i] ?? 3.2) / 2)));
      // (its front past where it would stop for this crossing: it is in it, and goes on through; the next crossing on
      // its link is still looked at)
      if (ahead < half + 1) continue;
      const zone = half + v.W / 2 + 0.5;
      for (const o of onEdge[g.index]) {
        const d = c[2] - o.s;
        if (d > -(o.L / 2 + v.W / 2 + 1) && d < o.L / 2 + zone + Math.max(0, o.v) * CROSS_LOOK) { crossWho = o; return ahead - half - 1; }
      }
    }
    return Infinity;
  }

  // v's front crosses its stop line: into the junction, which counts it inside until it is out the other side
  function commit(v, now) {
    const e = v.e;
    v.committed = true;
    v.rorLatch = null; // (a right turn on red let go is used here)
    if (rules.crossLanes) { committedNow.add(key(v.next.m.to, v.next.toLane)); committedTo.set(key(v.next.m.to, v.next.toLane), v); }
    entries.push({ node: e.to, axis: e.axis, t: now, id: v.id });
    if (entries.length > ENTRIES_KEPT) entries.splice(0, entries.length - ENTRIES_KEPT);
    const b = box(e.to);
    // (rules.boxLedger: still counted in the junction behind, on a link shorter than it is: let that go
    // first, or that junction counts it inside for ever and its other approaches wait for nobody)
    if (rules.boxLedger) releaseBox(v);
    if (rules.pathClear) { let l = inJunction.get(e.to); if (!l) inJunction.set(e.to, l = []); l.push(v); }
    b.inside[axisOf(b, e.axis)]++; v.occ = { node: e.to, axis: e.axis };
  }

  // ---- N13 (rules.guard): would v's body touch anyone after moving ds? ----------------------------------------------
  const GUARD = 0.05, CELL = 16, near = new Map(); // a cell wider than two buses end to end reach
  const cellKey = (x, z) => Math.floor(x / CELL) * 100003 + Math.floor(z / CELL);
  function hashVehicles() {
    for (const l of near.values()) l.length = 0;
    for (const v of vehicles) { const k = cellKey(v.x, v.z); let l = near.get(k); if (!l) near.set(k, l = []); l.push(v); }
  }
  const tp = [0, 0, 0, 0], td = [0, 0];
  // (C06: a link's own height where it has one, in metres, so a car on a bridge and one under it never meet)
  const liftAt = v => (net.levelAt ? (v.turn ? net.levelAt(v.turn.to, v.turn.to.sIn) : net.levelAt(v.e, v.s))
    : v.turn ? v.turn.to.lift?.[0] ?? 0 : v.e.lift?.[1] ?? 0);
  // (C06: on the ground itself there, a turn at both its ends: the ground has one level however steep, so two cars on
  // it always meet, however far apart their links' heights are on a hill; only a deck, a lifted road or a tunnel is apart)
  const atGround = (e, s) => { const l = net.liftAt(e, s); return l !== null && l < 2; };
  // (rules.unjam: a turn on the ground as it is drawn, by the link it turns into, src/real/layers/traffic.js: one
  // backed up to the start of its turn off a rising link, weighed on the ground at one end only, was let through the
  // car behind it on that link)
  const onGround = v => !!net.liftAt && (v.turn ? (rules.unjam || atGround(v.e, v.e.sOut)) && atGround(v.turn.to, v.turn.to.sIn) : atGround(v.e, v.s));
  // are v (at its level lv) and o on different levels? Over 2 m apart in height and not both on the ground (C06); and
  // (rules.bodyHeights) where a ramp's deck and the road under it are solved closer than that (C04's level gaps,
  // the I-880 ramp over West Grand Avenue in Oakland), apart too when the lower one's roof clears the upper's level
  function levelApart(v, o, lv) {
    const lo = liftAt(o), dy = Math.abs(lo - lv);
    // (the small gap first, the commonest: two on one road; the ground test, four lookups, only for a real gap)
    // (C08: and up to a tall vehicle's height, by their drawn heights too: a turning truck weighed at the ramp it turns
    // onto, 2 to 4 m over the street it still stood on, was let through the truck behind it there)
    if (dy <= 2 || (rules.unjam && rules.bodyHeights && dy < TALL)) {
      if (!rules.bodyHeights) return false;
      // (by the heights they are drawn at: a car on the ground at the ground's own height where it has loaded, as the
      // page and its tests see them; the link's solved level can stand a metre off the ground under a ramp)
      const hv = drawnLevel(v, lv), ho = drawnLevel(o, lo), d = Math.abs(ho - hv);
      if (d < ((ho < hv ? o : v).H ?? 2) + 0.1) return false;
    }
    return !(onGround(v) && onGround(o));
  }
  function drawnLevel(v, level) {
    if (!groundAt || !net.liftAt) return level;
    const e = v.turn ? v.turn.to : v.e, l = net.liftAt(e, v.turn ? e.sIn : v.s);
    if (l === null) return level;
    const g = groundAt(v.x, v.z);
    return g === null || g === undefined ? level : g + l;
  }
  //where v would stand after moving ds at its new speed nv (its drift across the lane is advance's, at nv)
  function poseAfter(v, ds, nv, noDrift = false) {
    if (v.turn) {
      const u = v.turn.u + ds, q = v.turn.q;
      // (rules.resolvePairs: backing out of the turn, onto its own link)
      if (u < 0) { pointInto(tp, v.e, v.e.sOut + u, v.e.lanes[v.turn.fromLane]); headingInto(td, v.e, v.e.sOut + u); tp[2] = td[0]; tp[3] = td[1]; return tp; }
      if (u <= q.len) { quadInto(tp, q, u / q.len); return rules.smoothHeading && v.turn.type === "straight" ? straightHeading(tp, v.e, v.turn.to, u / q.len) : tp; }
      const f = v.turn.to;
      pointInto(tp, f, f.sIn + q.skip + (u - q.len), f.lanes[v.turn.toLane]); headingInto(td, f, f.sIn + q.skip + (u - q.len));
      tp[2] = td[0]; tp[3] = td[1];
      return tp;
    }
    const e = v.e, s = v.s + ds;
    if (s > e.sOut) {
      if (!v.committed || !v.next) { tp[0] = v.x + v.dx * ds; tp[1] = v.z + v.dz * ds; tp[2] = v.dx; tp[3] = v.dz; return tp; }
      setTarget(v);
      const q = turnCurve(v); // into the turn it is about to start
      quadInto(tp, q, Math.min(1, (s - e.sOut) / q.len));
      return rules.smoothHeading && v.next.m.type === "straight" ? straightHeading(tp, e, v.next.m.to, (s - e.sOut) / q.len) : tp;
    }
    const d = noDrift ? 0 : e.lanes[v.lane] - v.lat, rate = Math.min(1.6, 0.16 * nv) * lastDt;
    const step = Math.max(-rate, Math.min(rate, d));
    pointInto(tp, e, s, v.lat + step);
    headingInto(td, e, s);
    //heading as place will turn it: along the link, slanted by the drift across it (at its new speed)
    const latV = lastDt > 0 ? step / lastDt : 0;
    const fx = td[0] * nv - td[1] * latV, fz = td[1] * nv + td[0] * latV, n = Math.hypot(fx, fz);
    if (n > 0.05) { tp[2] = fx / n; tp[3] = fz / n; }
    else if (rules.smoothHeading) { const a = v.slant || 0, c = Math.cos(a), sn = Math.sin(a); tp[2] = td[0] * c - td[1] * sn; tp[3] = td[1] * c + td[0] * sn; }
    else if (rules.linkSpeeds) { tp[2] = v.dx; tp[3] = v.dz; } else { tp[2] = td[0]; tp[3] = td[1]; }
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
  // C07: how deep two bodies (v's pose given, o as it stands) reach into each other: the least overlap along the
  // separating axes, metres (0 or less: apart)
  function depth(ax, az, afx, afz, ahl, ahw, o) {
    const dx = o.x - ax, dz = o.z - az, axes = [afx, afz, -afz, afx, o.dx, o.dz, -o.dz, o.dx];
    let least = Infinity;
    for (let i = 0; i < 8; i += 2) {
      const ux = axes[i], uz = axes[i + 1];
      const ra = Math.abs(afx * ux + afz * uz) * ahl + Math.abs(-afz * ux + afx * uz) * ahw;
      const rb = Math.abs(o.dx * ux + o.dz * uz) * o.L / 2 + Math.abs(-o.dz * ux + o.dx * uz) * o.W / 2;
      least = Math.min(least, ra + rb - Math.abs(dx * ux + dz * uz));
    }
    return least;
  }
  // C07: how near a point is to a body (centre, heading, half sizes): the smaller of its overlap along and across, the
  // larger the nearer (negative: clear of it)
  function nearness(px, pz, cx, cz, fx, fz, hl, hw) {
    const dx = px - cx, dz = pz - cz;
    return Math.min(hl - Math.abs(dx * fx + dz * fz), hw - Math.abs(-dx * fz + dz * fx));
  }
  const people = new Float32Array(3 * 64);
  function blockedAt(v, ds, nv, env, noDrift = false) {
    const p = poseAfter(v, ds, nv, noDrift), x = p[0], z = p[1], fx = p[2], fz = p[3], hl = v.L / 2 + GUARD, hw = v.W / 2 + GUARD;
    const lv = liftAt(v);
    const ci = Math.floor(x / CELL), ck = Math.floor(z / CELL);
    for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
      const list = near.get((ci + di) * 100003 + ck + dk);
      if (!list) continue;
      for (const o of list) {
        if (o === v || o.gone || levelApart(v, o, lv)) continue;
        // (rules.mergeGap: the through road never waits for a ramp's car standing at its line: that one waits)
        // (rules.mergeClear: that car stands clear of the through lanes, so nobody passes through it)
        if (rules.mergeGap && !rules.mergeClear && o.e.giveWay && !o.turn && !o.committed && o.v < 0.5 && o.e.sStop - (o.s + o.L / 2) < 3 && v.e.priority) continue;
        // (rules.unjam: having backed up for one, it keeps YIELD_GAP from it until that one is on its way)
        const g = o === v.letBy ? YIELD_GAP : 0;
        if (bodiesTouch(x, z, fx, fz, hl + g, hw + g, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) {
          // C07 (resolvePairs): two bodies already touching may part: the move is allowed when it takes v away from o
          // (their centres further apart), never when it brings them together
          // (and the bodies sink no deeper into each other: a tail swinging round in a turn may not)
          if (rules.resolvePairs && Math.hypot(x - o.x, z - o.z) > Math.hypot(v.x - o.x, v.z - o.z) + 1e-4
            && depth(x, z, fx, fz, v.L / 2, v.W / 2, o) <= Math.min(GUARD, depth(v.x, v.z, v.dx, v.dz, v.L / 2, v.W / 2, o)) + 1e-6) continue;
          v.blocker = o;
          return true;
        }
      }
    }
    // people on the road (a crossing, the walker): never into one
    if (env.bodies) {
      // (C06: those on its own level only, lv: nobody under a viaduct stops the cars on it)
      const n = env.bodies(x, z, hl + hw + 0.6, people, lv);
      for (let i = 0; i < n; i++) {
        // (C07: a negative radius is someone on the pavement, off any crossing; held by people there over PERSON_RELAX
        // s, the driver's car (which nobody takes away) only keeps from touching them (the guard's 5 cm given back),
        // not the road's 25 cm more: where a pavement's corner lies in a turn's sweep, it and the people there each
        // held the other; the rest of the traffic keeps C06's margin)
        const pr = people[i * 3 + 2], px = people[i * 3] - x, pz = people[i * 3 + 1] - z;
        // (rules.personRoom: and every other vehicle so held keeps PERSON_ROOM from their body, not C06's 25 cm: at an
        // Oakland corner a turning car stood a minute for people standing on the pavement's corner in its sweep, who stood
        // for it; the driver's car, the one a test drives through the crowd, keeps C07's closer pass)
        const relax = rules.resolvePairs && pr < 0 && (v.personT ?? 0) > PERSON_RELAX && (v.ego || rules.personRoom);
        const r = relax ? -pr - GUARD + (v.ego ? 0.005 : PERSON_ROOM) : Math.abs(pr) + 0.25;
        const along = Math.abs(px * fx + pz * fz), side = Math.abs(-px * fz + pz * fx);
        // (C07: where, so that person can make room for a car they hold up, src/real/crowd.js makeRoom)
        if (along < hl + r && side < hw + r) {
          // (rules.resolvePairs: someone already that near, beside the driver's car, does not hold it when the move
          // takes its body no nearer them: it slides on past someone standing by its side, never toward anyone; the rest
          // of the traffic keeps C06's margin, so nobody is ever touched by it, whoever moved last)
          if (rules.resolvePairs && v.ego && nearness(people[i * 3], people[i * 3 + 1], x, z, fx, fz, hl, hw) <= nearness(people[i * 3], people[i * 3 + 1], v.x, v.z, v.dx, v.dz, hl, hw) + 1e-4) continue;
          v.waitFor = "a person in the way"; (v.personAt ||= [0, 0])[0] = people[i * 3]; v.personAt[1] = people[i * 3 + 1]; return true;
        }
      }
    }
    return false;
  }

  // ---- C08 (rules.unjam): a ring of waits always comes apart -------------------------------------------------------
  // NYC World's (tag N14-lane-change-fix, commit d3aec2f, web/src/traffic/sim.js unjam, backUp, touchesAt), adapted: each
  // standing vehicle records the vehicle it waits on (v.waitsOn): the one its body would touch (the guard), the one
  // bumper to bumper ahead, or the one a rule waits for (room beyond, cars in the junction, a car crossing its lane, a car
  // on its way through). Waiting UNJAM_S in a ring of such waits, one of the ring makes room: the one whose body is in the
  // way of the one waiting on it, else one behind the one it waits on (the other further in front of it, along its
  //heading, than it is in front of the other; even, first decides), else any that can, one in a junction last; it
  // backs up slowly along its way, never into anyone, at most UNJAM_MAX until it has driven on again, and keeps
  //YIELD_GAP from the one it made room for. A ring waiting on rules only lets the one first picks go for TOKEN_S.
  // Nobody is moved through anyone, taken away or put somewhere else. (C07's pairs, rules.resolvePairs, go first: a
  // vehicle giving way there is not in a ring.)
  const behind = (v, o) => { // does v yield to o?
    const av = (o.x - v.x) * v.dx + (o.z - v.z) * v.dz, ao = (v.x - o.x) * o.dx + (v.z - o.z) * o.dz;
    return Math.abs(av - ao) > 0.1 ? av > ao : !first(v, o);
  };
  // would v's body at (x, z) heading (fx, fz), backing up, touch another vehicle behind it or anyone on the road? (the
  // vehicle it touches is v.hit, null for a person)
  function touchesBack(v, x, z, fx, fz, env) {
    const hl = v.L / 2 + GUARD, hw = v.W / 2 + GUARD, lv = liftAt(v);
    const ci = Math.floor(x / CELL), ck = Math.floor(z / CELL);
    v.hit = null;
    for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
      const list = near.get((ci + di) * 100003 + ck + dk);
      if (!list) continue;
      for (const o of list) {
        if (o === v || o.gone || levelApart(v, o, lv)) continue;
        // (C08: anyone, ahead too: backing round a bend, or where its lanes are offset, its heading turns and a front
        // corner can swing into one beside it; one it already touches only if it sinks no deeper)
        if (!bodiesTouch(x, z, fx, fz, hl, hw, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) continue;
        if (bodiesTouch(v.x, v.z, v.dx, v.dz, hl, hw, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)
          && depth(x, z, fx, fz, v.L / 2, v.W / 2, o) <= depth(v.x, v.z, v.dx, v.dz, v.L / 2, v.W / 2, o) + 1e-6) continue;
        v.hit = o; return true;
      }
    }
    if (env.bodies) {
      const n = env.bodies(x, z, hl + hw + 0.6, people, lv);
      for (let i = 0; i < n; i++) {
        const px = people[i * 3] - x, pz = people[i * 3 + 1] - z, r = Math.abs(people[i * 3 + 2]) + 0.25;
        if (Math.abs(px * fx + pz * fz) < hl + r && Math.abs(-px * fz + pz * fx) < hw + r) return true;
      }
    }
    return false;
  }
  // back v up by d along its way (out of a turn onto its own link if need be, C07's way, never behind that link's
  // start), when its body there touches nobody; a vehicle standing close behind it backs up first (a few deep: a short
  // queue makes room together)
  function backUp(v, d, env, depth = 0) {
    if ((v.backed ?? 0) >= UNJAM_MAX || v.gone || v.backing) return false;
    const room = v.turn ? v.turn.u + v.e.sOut - v.L / 2 : v.s - v.L / 2;
    d = Math.min(d, room, UNJAM_MAX - (v.backed ?? 0));
    if (d <= 1e-4) return false;
    const p = poseAfter(v, -d, 0, true), x = p[0], z = p[1], fx = p[2], fz = p[3];
    let hit = touchesBack(v, x, z, fx, fz, env);
    const w = v.hit;
    // (only one behind it backs up first: one beside or ahead backing would come at it)
    if (hit && w && depth < BACK_DEPTH && (w.x - v.x) * v.dx + (w.z - v.z) * v.dz < 0 && backUp(w, d, env, depth + 1)) hit = touchesBack(v, x, z, fx, fz, env);
    if (hit) return false;
    v.noDrift = true;
    advance(v, -d);
    v.backed = (v.backed ?? 0) + d;
    // (backed out behind its stop line, it is out of the junction again: no longer committed to it, its count there
    // given back, the lane beyond no longer its; it held them from 15 m back, the others waiting for the lane it took)
    if (!v.turn && v.committed && v.s + v.L / 2 < v.e.sStop - 0.5) { v.committed = false; releaseBox(v); }
    v.v = 0; v.acc = 0; v.waitFor = "backing up to let a vehicle by"; v.backing = true; v.backHold = BACK_HOLD;
    place(v);
    return true;
  }
  function unjam(dt, env) {
    for (const v of vehicles) {
      v.jamT = v.waitsOn && v.v < 0.1 ? (v.jamT ?? 0) + dt : 0;
      v.backing = false;
      // (it keeps clear of the one it backed up for until that one has moved on, or for YIELD_S)
      if (v.letBy && (v.letBy.gone || Math.hypot(v.letBy.x - v.letAt[0], v.letBy.z - v.letAt[1]) > YIELD_MOVED || time - v.letAt[2] > YIELD_S)) v.letBy = null;
    }
    // (C08: one backing up for another goes on backing at UNJAM_BACK while the other is still within YIELD_GAP of its
    // body (inching past it, or held by it), as a driver reverses until the other is by, not a few centimetres at a
    // time: the other, moving again, was no longer in a ring and the backing stopped; the same YIELD_GAP it then keeps
    // from it, so it never edges forward and back)
    for (const v of vehicles) {
      const y = v.backFor;
      if (!y) continue;
      const near = bodiesTouch(v.x, v.z, v.dx, v.dz, v.L / 2 + YIELD_GAP, v.W / 2 + YIELD_GAP, y.x, y.z, y.dx, y.dz, y.L / 2, y.W / 2);
      // (or while the other is still held by it: one turning across in front of it needs it a few metres further back)
      if (y.gone || (v.backed ?? 0) >= UNJAM_MAX || !(near || y.blocker === v || y.waitsOn === v) || !backUp(v, UNJAM_BACK * dt, env)) v.backFor = null;
    }
    for (const v of vehicles) {
      const o = v.waitsOn;
      if (v.jamT < UNJAM_S || !o || o.gone || o.v > 0.1 || v.backing || o.backing || v.backFor || o.backFor) continue;
      // only a ring of vehicles each waiting on the next, whatever for (a queue held by a light, or by anyone on the
      // road, waits as it is): one of the ring backs up for the one it waits on
      const ring = [v];
      for (let w = o; w && w !== v && ring.length < RING_MAX; w = w.waitsOn) ring.push(w);
      if (ring[ring.length - 1].waitsOn !== v || ring.some(r => r.v > 0.1)) continue;
      // waiting on each other's rules only (each would go but for the other being there): the one that has waited
      // longest at its line (a seeded draw settles a tie) goes first, its giving way waived for a few seconds
      if (!ring.some(r => r.waitBody)) {
        const go = ring.reduce((a, r) => (first(r, a) ? r : a));
        go.token = time + TOKEN_S;
        continue;
      }
      // (C08: one waiting only on a rule that going first would waive, whose body is in the way of another of the ring,
      // goes first: backing the other up does not help one that waits on its path through the junction, not its body)
      // (not one that has its turn first now, or had it lately and still waits: its wait was not one going first
      // waives, a lane taken by a car committed into it; then backing up it is. Nor one waiting for the lane beyond that
      // the one it waits on is committed to)
      const free = ring.filter((r, i) => !r.waitBody && WAIVED.has(r.waitFor) && ring[(i + ring.length - 1) % ring.length].waitBody && !(r.token > 0 && time - r.token < TOKEN_AGAIN_S)
        && !(r.next && r.waitsOn.committed && r.waitsOn.next && r.waitsOn.next.m.to === r.next.m.to && r.waitsOn.next.toLane === r.next.toLane));
      if (free.length) { free.reduce((a, r) => (first(r, a) ? r : a)).token = time + TOKEN_S; continue; }
      // one whose body is in the way of the one waiting on it makes room first; else one behind the one it waits on;
      // else any that can; one already in the junction last (it clears the box first)
      const order = [...ring.filter(r => !r.turn), ...ring.filter(r => r.turn)];
      // (of those in the way, the one behind the one it waits on first: two each in the other's way, the one behind
      // backs off, C07's rule for a pair)
      const inWay = order.filter(r => ring[(ring.indexOf(r) + ring.length - 1) % ring.length].waitBody)
        .sort((a, b) => +behind(b, b.waitsOn) - +behind(a, a.waitsOn));
      const x = inWay.find(r => backUp(r, UNJAM_BACK * dt, env)) || order.find(r => behind(r, r.waitsOn) && backUp(r, UNJAM_BACK * dt, env))
        || order.find(r => backUp(r, UNJAM_BACK * dt, env));
      // (it then keeps clear of that one until it is on its way; C08: in a junction too, or it edged back and forth into
      // it, a few centimetres each way, for ever)
      // (C08: one backing because its body is in the way of the one before it in the ring backs for that one, not for
      // the one it waits on itself: in a ring of three, a car nosed into a firetruck's swing backed a centimetre for the
      // car ahead of it and stopped, the firetruck still held)
      const before = x ? ring[(ring.indexOf(x) + ring.length - 1) % ring.length] : null;
      if (x) { const y = before.waitBody && before.waitsOn === x ? before : x.waitsOn; x.letBy = y; x.backFor = y; (x.letAt ||= [0, 0, 0]); x.letAt[0] = y.x; x.letAt[1] = y.z; x.letAt[2] = time; if (y.letBy === x) y.letBy = null; if (y.backFor === x) y.backFor = null; }
    }
  }

  function advance(v, ds) {
    if (v.turn) {
      v.turn.u += ds;
      // C07 (rules.resolvePairs): backed out of its turn, it stands on its own link again, still committed to the turn
      if (v.turn.u < 0) {
        const e = v.e;
        if (rules.crossLanes) { const l = turning[e.index], i = l.indexOf(v); if (i >= 0) { l[i] = l[l.length - 1]; l.pop(); } }
        v.lane = v.turn.fromLane; v.lat = e.lanes[v.lane]; v.latV = 0; v.s = e.sOut + v.turn.u; v.turn = null;
        onEdge[e.index].push(v);
        return;
      }
      if (v.turn.u >= v.turn.q.len) {
        const over = v.turn.u - v.turn.q.len;
        const f = v.turn.to, node = v.turn.node;
        if (rules.crossLanes) { const l = turning[v.e.index], i = l.indexOf(v); if (i >= 0) { l[i] = l[l.length - 1]; l.pop(); } }
        v.e = f; v.lane = v.turn.toLane; v.lat = f.lanes[v.lane]; v.latV = 0;
        v.s = f.sIn + v.turn.q.skip + over; v.turn = null; v.committed = false; v.served = null; v.halted = false;
        v.softT = 0; v.lineT = 0; v.laneWaitT = 0; v.yieldT = 0; // (C08: the patience at one line is not the next's)
        onEdge[f.index].push(v);
        // (C07: the driver's car has used its intent, if it took it here; a lane it asked for was on the last link)
        if (v.ego) { if (v.ego.using) { v.ego.done.push({ intent: v.ego.intent, node, to: f.id, t: time }); v.ego.intent = null; v.ego.onto = null; v.ego.using = false; } v.ego.lane = null; v.ego.stopAt = null; }
        // C08 (rules.throughShort, N14's): onto a link too short to stand on, it is in the junction at its end at once,
        // by one of the moves it checked it could make
        const through = v.through;
        v.through = null;
        // (never into it on a red: one that came on at last, whatever the light, waits at it there)
        const l = rules.throughShort && through && lastEnv?.light ? lastEnv.light(f.to, f.axis) : null;
        if (rules.throughShort && through && tooShort(v, f)) { const fit = through.filter(m => moveFits(v, m)); plan(v, fit.length ? fit : through); if (v.next && through.some(x => x.to === v.next.m.to) && !f.stopSign && (!l || (l.go && !l.amber))) commit(v, lastNow); }
        else plan(v);
      }
      return;
    }
    const e = v.e;
    v.s += ds;
    // lateral drift toward the lane it is in, only while rolling
    const target = e.lanes[v.lane], d = v.noDrift ? 0 : target - v.lat;
    const rate = Math.min(1.6, 0.16 * v.v);
    const step = Math.max(-rate * lastDt, Math.min(rate * lastDt, d));
    v.lat += step; v.latV = lastDt > 0 ? step / lastDt : 0;
    // N13: clear of the lane it left once its side is past that lane's (half a lane, less half its width, from it)
    if (v.ghost >= 0 && Math.abs(v.lat - e.lanes[v.ghost]) > Math.abs(e.lanes[v.lane] - e.lanes[v.ghost]) / 2 + v.W / 2 + 0.3) v.ghost = -1;
    if (v.ghost >= 0 && Math.abs(d) < 0.05) v.ghost = -1;
    // out of the box behind it: free that junction
    // (rules.boxLedger: on a link that leads back to the junction it left, too, unless committed into it again)
    // (rules.boxOut: once its tail is out of the junction itself, past the link's start, not past the crossing
    // beyond it: on a link between two junctions shorter than a crossing and a car, a car standing at the far line still
    // stood on the crossing behind it, held the junction behind it, and the cars there waited for it as it waited for
    //them; the crossing it stands on is its claim's, claim)
    if (v.occ && (v.occ.node !== e.to || (rules.boxLedger && !v.committed)) && v.s > (rules.boxOut ? e.sIn : past(e)) + v.L / 2) releaseBox(v);
    if (v.s >= e.sOut) {
      const over = v.s - e.sOut;
      v.s = e.sOut;
      if (!v.committed) { v.s = Math.min(v.s, e.sStop - v.L / 2); return; } // never: the line holds it
      setTarget(v);
      leaveEdge(v);
      v.turn = { q: turnCurve(v), to: v.next.m.to, toLane: v.next.toLane, u: over, node: e.to, fromLane: v.lane, type: v.next.m.type, vt: v.next.vt };
      v.latV = 0; v.ghost = -1;
      if (rules.crossLanes) turning[e.index].push(v);
    }
  }

  // lane changes: one lane at a time, when there is a safe gap in the lane beside
  function changeLanes(v) {
    if (v.offNet) return;
    // (rules.laneGiveUp: the driver's car standing short of its line for its turn's lane moves over into a gap
    // there, as a driver edges across; everyone else changes lanes only on the move)
    // (rules.taper: and one whose lane ends moves over at any speed, as close to the end as it has come)
    const endsHere = rules.taper && !v.turn && ends(v.e, v.lane);
    if (v.turn || v.lane === v.wantLane || (v.v < 1 && !(rules.laneGiveUp && v.ego?.intent) && !endsHere)) return;
    const e = v.e;
    if (v.s < e.sIn + 3 || (v.s > e.sStop - 6 && !(rules.laneGiveUp && v.ego?.intent) && !endsHere)) return;
    v.mergeHeld = null;
    if (Math.abs(v.lat - e.lanes[v.lane]) > 0.3) return; // finish one change first
    const cand = v.lane + Math.sign(v.wantLane - v.lane);
    if (!laneOk(v, e, cand)) return;
    const list = listAt(key(e, cand));
    for (let i = 0; i < list.length; i++) {
      const o = list[i], d = o.pos - v.s;
      //(rules.egoLaneGap: the driver's car notes who holds it, to make the gap)
      if (d > 0 && d - (o.L + v.L) / 2 < 4 + v.v * 0.6) { v.mergeHeld = o; if (v.ego) v.egoHeld = o; return; }
      if (d <= 0 && -d - (o.L + v.L) / 2 < 5 + o.v * 1.1) { v.mergeHeld = o; if (v.ego) v.egoHeld = o; return; }
    }
    if (rules.safeLaneChange && !laneChangeSafe(v, e, cand, list)) return;
    if (rules.laneGhosts) v.ghost = v.lane;
    v.lane = cand; if (v.ego) v.egoHeld = null;
    if (v.next) setTarget(v);
    // C07 (safeLaneChange): in the lane it joins from now on, so nobody else changes into the same space this step
    if (rules.safeLaneChange) { const k = key(e, cand); if (!lists[k]?.length) { used.push(k); lists[k] ||= []; } lists[k].push(v); }
  }

  // C07 (safeLaneChange): MOBIL's safety criterion (Kesting, Treiber and Helbing, "General Lane-Changing Model MOBIL for
  // Car-Following Models", 2007): a lane change only into a gap that is safe for both cars, the one it joins behind
  // and the one it cuts in front of, each braking no harder than B_SAFE with the car-following model's own
  // acceleration; counting every car that will be in that lane there: those changing into it this step, those
  // coming into it through the junction behind (committed to it, or about to be), and anyone whose body, in any lane
  // or turn, the car would touch in the new lane. And only when it can finish the change before its stop line.
  function laneChangeSafe(v, e, cand, list) {
    const v0 = rules.linkSpeeds ? speedOn(v, e) : v.vmax;
    for (let i = 0; i < list.length; i++) {
      const o = list[i];
      if (o === v) continue;
      const d = o.pos - v.s, gap = Math.abs(d) - (o.L + v.L) / 2;
      if (gap < S0 + END_ROOM) { if (v.ego) v.egoHeld = o; return false; } // (egoLaneGap's hold, as in changeLanes)
      if (d > 0 ? idm(v, gap, o.v, v0) < -B_SAFE : idm(o, gap, v.v, rules.linkSpeeds ? speedOn(o, o.turn ? o.turn.to : o.e) : o.vmax) < -B_SAFE) { if (v.ego) v.egoHeld = o; return false; }
    }
    // those about to come into the lane through the junction behind: as followers, from where they will join it
    if (v.s - v.L / 2 < e.sIn + 40) {
      for (const g of feedersOf(e)) for (const o of onEdge[g.index]) {
        if (!o.next || o.next.m.to !== e || o.next.toLane !== cand) continue;
        const toLine = g.sStop - (o.s + o.L / 2);
        if (!o.committed && toLine > 15 + o.v * 2) continue;
        const gap = (v.s - v.L / 2) - (e.sIn - (g.sOut - o.s - o.L / 2) - o.next.chord);
        if (gap < S0 + END_ROOM || idm(o, gap, v.v, rules.linkSpeeds ? speedOn(o, e) : o.vmax) < -B_SAFE) return false;
      }
    }
    //the change takes |shift| / rate seconds (advance's drift): done before the stop line
    const shift = Math.abs(e.lanes[cand] - v.lat), rate = Math.min(1.6, 0.16 * v.v);
    if (v.next && e.sStop - (v.s + v.L / 2) < v.v * shift / rate + 2) return false;
    // its body in the new lane, with room round it, touches nobody (a car turning across, one standing half over)
    pointInto(ep, e, v.s, e.lanes[cand]);
    headingInto(ed, e, v.s);
    const ci = Math.floor(ep[0] / CELL), ck = Math.floor(ep[1] / CELL), lv = liftAt(v);
    for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
      const cell = rules.guard ? near.get((ci + di) * 100003 + ck + dk) : null;
      for (const o of cell || EMPTY) {
        if (o === v || o.gone || levelApart(v, o, lv)) continue;
        if (bodiesTouch(ep[0], ep[1], ed[0], ed[1], v.L / 2 + END_ROOM, v.W / 2 + SIDE_ROOM, o.x, o.z, o.dx, o.dz, o.L / 2, o.W / 2)) return false;
      }
    }
    return true;
  }

  // C07 (resolvePairs): two vehicles each blocking the other (the guard holds each because of the other) for
  // YIELD_AFTER seconds: the one behind gives way, a seeded draw deciding when neither is (side by side, or nose to
  // nose at an alley's corner). It stands, and backs off at BACK_SPEED along its own path, never into anyone, until
  // the other is by or BACK_MAX is used up; if it cannot back at all, the other gives way instead. Nobody is moved
  // into space another holds, nobody is taken away.
  // (and a vehicle held by one that, standing, waits on it: for room beyond the junction it fills, for its path
  // through the junction, behind it in its lane; two lanes into one at a junction of no length, the car ahead
  // stepping across is held by the nose of the truck beside it, which waits for room behind that car)
  function resolvePairs(dt) {
    for (const v of vehicles) v.blockedT = v.blocker && !v.blocker.gone ? (v.blockedT || 0) + dt : 0;
    for (const v of vehicles) {
      const o = v.blocker;
      if (!o || o.gone || v.yieldTo || o.yieldTo || v.blockedT < YIELD_AFTER) continue;
      const mutual = o.blocker === v;
      if (mutual ? v.id > o.id || o.blockedT < YIELD_AFTER : o.v >= 0.1 || !waitsOn(o, v)) continue;
      // (one that waits on the other, holding it, makes the room: it is the one behind in the queue it waits in)
      if (!mutual) { startYield(o, v, false); continue; }
      const hx = v.dx + o.dx, hz = v.dz + o.dz, n = Math.hypot(hx, hz);
      const along = n > 0.3 ? ((o.x - v.x) * hx + (o.z - v.z) * hz) / n : 0; // > 0: o is ahead of v
      const y = Math.abs(along) > 0.5 ? (along > 0 ? v : o) : (rnd() < 0.5 ? v : o);
      startYield(y, y === v ? o : v, false);
    }
  }
  // does o, standing, wait on v? (what its waitFor names, looked up as mayEnter did)
  function waitsOn(o, v) {
    if (o.turn || !o.next) return false;
    switch (o.waitFor) {
      case "room beyond the junction": return listAt(key(o.next.m.to, o.next.toLane))[0] === v;
      case "a car crossing its path": return (inJunction.get(o.e.to) || EMPTY).includes(v);
      case "a car crossing its lane": return v.e === o.e || turning[o.e.index].includes(v);
      case "cars in the junction": return v.occ?.node === o.e.to;
      default: { // its leader: the next in its lane, or past its link's end the last in the lane it turns into
        const ahead = listAt(laneOf(o))[o.idx + 1];
        return ahead ? ahead === v : listAt(key(o.next.m.to, o.next.toLane))[0] === v;
      }
    }
  }
  function startYield(y, w, swapped) { y.yieldTo = w; y.backLeft = BACK_MAX; y.yieldFor = 0; y.swapped = swapped; }
  // one step of v giving way to v.yieldTo: true while it does (it has stepped, or stood)
  function giveWay(v, dt, env) {
    const w = v.yieldTo;
    v.yieldFor += dt;
    // done: the other has gone, or is by (no longer held by v, and clear of it by YIELD_CLEAR), or it has waited long
    // enough; till then it stands, so the other gets by rather than the two edging at each other
    const apart = Math.hypot(w.x - v.x, w.z - v.z) - (v.L + w.L) / 2;
    if (w.gone || (w.blocker !== v && !(w.v < 0.1 && waitsOn(w, v)) && apart > YIELD_CLEAR) || v.yieldFor > 30) { v.yieldTo = null; return false; }
    v.v = 0; v.acc = 0; v.stuck += dt;
    const ds = -Math.min(BACK_SPEED * dt, v.backLeft);
    // (out of a turn it backs onto the link it came by, never behind that link's start)
    const room = v.turn ? v.turn.u + v.e.sOut - v.L / 2 : v.s - v.L / 2;
    const holds = w.blocker === v || (w.v < 0.1 && waitsOn(w, v));
    if (holds && ds < 0 && room + ds > 0 && !blockedAt(v, ds, 0, env)) {
      v.noDrift = true;
      advance(v, ds);
      v.backLeft += ds;
      v.waitFor = "backing off for a vehicle";
      return true;
    }
    // could back no further and the other still held: the other gives way instead, once
    if (holds && !v.swapped && !w.yieldTo) { v.yieldTo = null; startYield(w, v, true); v.waitFor = "a vehicle in the way"; return true; }
    v.waitFor = "giving way to a vehicle";
    return true;
  }

  // which zebras a car is on, or so near it could not stop for someone stepping off
  function claim(v) {
    if (v.offNet) return;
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
    // committed into the junction: the zebra beyond it, when it is close (N13, rules.claimAhead: already when it is on
    // its way to the line on a green, so nobody steps out in front of a car about to turn onto their crossing)
    if (v.next && (((v.committed || (rules.claimAhead && v.going && v.v > 0.3)) && toExitZebra(v) < reach + TURN_MARGIN) || v.yieldT > CARS_TURN)) claims[v.next.m.to.cwOut] = 1;
    // C08 (rules.zebraPatience): and its turn at last over the junction's other crossings its way sweeps over (it waits
    //for those too, mayEnter; at Clay Street by Jack London Square people kept stepping onto one, for minutes)
    if (rules.zebraPatience && v.next && v.yieldT > CARS_TURN) { const sw = sweepOf(v); for (let i = 0; i < sw.length; i++) claims[sw[i]] = 1; }
  }

  let lastDt = 0, lastNow = 0, lastEnv = null; // (C08: the step's dt, env.now and env)
  let groundAt = null; // (C07: env.groundAt, the ground's height where it has loaded, for rules.bodyHeights)
  function step(dt, env) {
    if (dt <= 0) return;
    time += dt; lastDt = dt; lastNow = env.now; lastEnv = env;
    groundAt = env.groundAt || null;
    rebuildLists();
    committedNow.clear(); committedTo.clear();
    // C08 (rules.oneIntoLane, N14's): a lane is taken from the moment a vehicle commits into it until it is on its way
    // into it (in its turn, where the lanes' lists hold it): two side by side (a lane ending at the junction, two
    // streets' turns into one lane) both went for the same lane a step apart and stood locked together in the box
    // (not at a merge, where the ramp's line stands up to 90 m before the end of its link, clear of the through road, and
    // its gap to the through road's cars is the merge's own test, rules.mergeGap: the lane it joins is not its alone)
    if (rules.oneIntoLane) for (const v of vehicles) if (v.committed && !v.turn && v.next && !v.e.giveWay && !v.e.priority) { const k = key(v.next.m.to, v.next.toLane); committedNow.add(k); committedTo.set(k, v); }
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
    egoNow = null; for (const v of vehicles) if (v.ego) { egoNow = v; break; } // (rules.egoLaneGap)
    for (const v of vehicles) { stepVehicle(v, dt, env); if (rules.guard && !v.gone) place(v); }
    for (let i = vehicles.length - 1; i >= 0; i--) if (vehicles[i].gone) { remove(vehicles[i]); exits++; }
    // (C08: with rules.unjam, its rings take in C07's pairs: two each in the other's way are a ring of two)
    if (rules.resolvePairs && !rules.unjam) resolvePairs(dt);
    if (rules.unjam) unjam(dt, env);
    if (rules.safeLaneChange && rules.guard) hashVehicles(); // (where everyone is now, for the lane changes' look round)
    for (const v of vehicles) changeLanes(v);
    claims.fill(0);
    for (const k in busAtStop) busAtStop[k] = false;
    for (const v of vehicles) {
      place(v);
      claim(v);
      if (v.bus && v.dwell > 0 && !v.turn && (v.e.busStop || v.e.busStops)) busAtStop[v.e.busStops ? v.atStop : v.e.busStop.id] = true;
    }
  }

  // C06: onto another network (the moving window): the links it keeps carry their vehicles on, the rest are taken
  // away; the junctions' turn-taking (by node id) and every vehicle's state carry over
  function rebind(next) {
    net = next;
    pointInto = net.pointInto; dirInto = net.dirInto || gridDir; rules = net.rules || {};
    headingInto = rules.smoothHeading && net.headingInto ? net.headingInto : dirInto;
    lists = new Array(net.edges.length * 8);
    driftOn = new Float64Array(net.edges.length);
    used.length = 0;
    onEdge = net.edges.map(() => []);
    turning = net.edges.map(() => []);
    pools.clear();
    nearPools = new WeakMap();
    feeders = null; intoNode = null;
    const keep = new Set(net.edges);
    for (let i = vehicles.length - 1; i >= 0; i--) {
      const v = vehicles[i];
      if (v.offNet) continue;   // (the driver's car in a car park keeps its place, src/car/lot.js)
      let ok = keep.has(v.e) && (!v.turn || keep.has(v.turn.to));
      if (ok && !v.turn && v.next && !keep.has(v.next.m.to)) {
        if (v.committed) ok = false; // into the junction toward a link beyond the window: at its edge, taken away
        else plan(v);
      }
      if (ok && v.next && !v.turn) {
        // its next move on the new window's moves (the same link it was going to)
        const m = v.e.moves.find(x => x.to === v.next.m.to && x.type === v.next.m.type);
        if (m) v.next.m = m; else if (!v.committed) plan(v); else ok = false;
      }
      // C07: the driver's car on a link whose way on lay beyond the old window (a bridge span longer than the window:
      // "the end of the road") looks again now that the new window may hold it
      if (ok && v.ego && !v.turn && !v.next) plan(v);
      if (!ok) { releaseBox(v); v.gone = true; vehicles.splice(i, 1); dropped++; continue; }
      if (!v.turn) onEdge[v.e.index].push(v);
      else if (rules.crossLanes) turning[v.e.index].push(v);
      rehomed++;
    }
  }

  return {
    vehicles, entries, claims, spawn, spawnAt, remove, rebind, replan, leaveEdge,
    get rehomed() { return rehomed; },
    get dropped() { return dropped; },
    busAt: id => !!busAtStop[id],
    get time() { return time; },
    get exits() { return exits; },
    step,
  };
}
