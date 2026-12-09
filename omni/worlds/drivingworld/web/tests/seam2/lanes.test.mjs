// C07 stage 1, Seam 2: lane changes and stuck pairs (stage 1). The traffic engine on small
// hand-made networks in the build's block format, each case run with C07's rules (src/real/roadnet.js RULES) and,
// where the case shows the fault C07 fixes, with those rules off, so the test is seen to fail on C06's engine. What is
// checked is measured from outside the engine: bodies' rectangles, speeds step to step, who got through.
//
//cd web && node --test tests/seam2/lanes.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";

const MPH = 0.44704;
// (C06's engine: C07's rules off, and C08's, which came after them;)
const C08_RULES = ["followBoth", "followTurns", "oneIntoLane", "pathAhead", "throughShort", "turnSkip", "unjam", "boxOut", "blindCross", "zipper", "throughLanes", "spillBack", "laneGiveUp", "zebraPatience", "noDoubles", "personRoom"];
const C07 = ["smoothHeading", "safeLaneChange", "resolvePairs", "mergeClear", "laneFallback", "boxLedger", "pathClear", "parallelTurns", ...C08_RULES];
const kinds = { spec: Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus }])) };

// a link as the build writes it, along a polyline, its lanes `w` apart (kerb lane first, on the right of travel)
function link(index, from, to, pts, { lanes = 1, lat = null, mph = 25, stop = 3, clear = 0, moves = [], exit = false, cls = "residential", name = `R${index}`, ...rest } = {}) {
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  const w = 3.2;
  const lats = lat ?? Array.from({ length: lanes }, (_, i) => (lanes - 1) * w / 2 - i * w);
  return { index, name, road: name, len, exit, sIn: clear, sStop: len - clear - stop, sOut: len - clear,
    zIn: [len - clear - stop, len - clear], zOut: [clear, clear], cwIn: 0, cwOut: 0,
    lanes: lats.map(l => ({ lat: l, width: w, use: "travel" })), moves, dirStart: [0, 0], dirEnd: [0, 0], two_way: false, cls,
    seqs: [index], from, to, pts, y: pts.map(() => 0), mph, speed: "test", ...rest };
}
const node = (id, x, z, groups = []) => ({ id, x, z, control: "yield", groups, zebras: [] });
function network(doc, off = []) {
  const roads = createRoadBlocks();
  roads.add("0", doc);
  const net = roads.window(["0"]);
  if (off.length) net.rules = { ...net.rules, ...Object.fromEntries(off.map(k => [k, false])) };
  return net;
}
const env = () => ({ now: 0, light: null, busy: null, bodies: () => 0 });
// two bodies touching, each 5 cm in from its sides (the page test's rule)
function touching(a, b, inset = 0.05) {
  const dx = b.x - a.x, dz = b.z - a.z;
  for (const [ux, uz] of [[a.dx, a.dz], [-a.dz, a.dx], [b.dx, b.dz], [-b.dz, b.dx]]) {
    const ra = Math.abs(a.dx * ux + a.dz * uz) * (a.L / 2 - inset) + Math.abs(-a.dz * ux + a.dx * uz) * (a.W / 2 - inset);
    const rb = Math.abs(b.dx * ux + b.dz * uz) * (b.L / 2 - inset) + Math.abs(-b.dz * ux + b.dx * uz) * (b.W / 2 - inset);
    if (Math.abs(dx * ux + dz * uz) >= ra + rb) return false;
  }
  return true;
}
const anyOverlap = vs => vs.some((a, i) => vs.some((b, j) => j > i && touching(a, b)));
// put a vehicle of `kind` on lane `lane` of edge e at s, at speed v, wanting lane `want`
function put(sim, e, kind, lane, s, v, want = lane) {
  const car = sim.spawn(kind, () => true, 400, [e]);
  assert.ok(car, "placed");
  Object.assign(car, { lane, lat: e.lanes[lane], s, v, wantLane: want, latV: 0, ghost: -1 });
  return car;
}

test("two cars changing into the same lane from either side in one step: only one goes; nobody touches", () => {
  const doc = { block: [0, 0], nodes: [node(1, 0, 0), node(2, 800, 0)],
    links: [link(0, 1, 2, [[0, 0], [800, 0]], { lanes: 3, mph: 35, exit: true })], zebras: [] };
  function run(off) {
    const net = network(doc, off);
    const sim = createSim(net, { rnd: seeded(1), kinds, crosswalks: 1 });
    const e = net.edges[0];
    const a = put(sim, e, "sedan", 0, 100, 12, 1), b = put(sim, e, "sedan", 2, 100, 12, 1);
    let overlap = false, both = false;
    for (let step = 0; step < 30 * 20; step++) {
      // (they keep wanting the middle lane, as a route would make them)
      if (a.lane !== 1) a.wantLane = 1;
      if (b.lane !== 1) b.wantLane = 1;
      sim.step(1 / 30, env());
      if (a.lane === 1 && b.lane === 1 && Math.abs(a.s - b.s) < (a.L + b.L) / 2) both = true;
      if (touching(a, b)) overlap = true;
    }
    return { overlap, both };
  }
  const c06 = run(C07);
  assert.ok(c06.both, "C06's engine sends both into the middle lane side by side");
  const c07 = run([]);
  assert.equal(c07.both, false, "only one goes into the middle lane alongside the other");
  assert.equal(c07.overlap, false);
});

test("a lane change never makes the car it cuts in front of brake harder than MOBIL's safe 4 m/s2", () => {
  // a car in lane 0 wanting lane 1, a faster car coming up in lane 1 behind it: the change waits for a safe gap
  const doc = { block: [0, 0], nodes: [node(1, 0, 0), node(2, 2000, 0)],
    links: [link(0, 1, 2, [[0, 0], [2000, 0]], { lanes: 2, mph: 55, cls: "trunk", exit: true })], zebras: [] };
  let changes = 0, hardest = 0;
  for (let seed = 1; seed <= 12; seed++) {
    const net = network(doc);
    const sim = createSim(net, { rnd: seeded(seed), kinds, crosswalks: 1 });
    const e = net.edges[0];
    const a = put(sim, e, "sedan", 0, 300, 14, 1);
    a.drive = 0.55; // (a slow driver, so the faster car comes by and the gap opens behind it)
    const b = put(sim, e, "suv", 1, 300 - 9 - seed * 2, 22, 1);
    let prev = b.v, changed = false;
    for (let step = 0; step < 30 * 30; step++) {
      if (a.lane !== 1) a.wantLane = 1;
      sim.step(1 / 30, env());
      if (a.lane === 1 && !changed) { changed = true; changes++; }
      // the follower's own deceleration, from its speed step to step, while a is ahead of it in its lane
      if (changed && a.s > b.s && b.lane === 1) hardest = Math.max(hardest, (prev - b.v) * 30);
      prev = b.v;
    }
  }
  assert.ok(changes >= 10, `${changes} of 12 changed lanes in the end`);
  assert.ok(hardest <= 4 + 1e-6, `the car cut in front of braked at ${hardest.toFixed(2)} m/s2`);
});

test("two trucks nose to nose at an alley's corner: one backs off (a seeded draw), both get through", () => {
  // Elwood Street (San Francisco, the build's links L980 and L981): a two-way service alley bending 81 degrees, one
  // lane each way; a delivery truck comes in at each end
  const pts = [[38.32, 219.28], [69.4, 214.41], [77.63, 264.98]];
  const doc = { block: [0, 0], nodes: [node(1, 38.32, 219.28), node(2, 77.63, 264.98)],
    links: [link(0, 1, 2, pts, { lat: [1.6], cls: "service", two_way: true, exit: true }),
      link(1, 2, 1, [...pts].reverse(), { lat: [1.6], cls: "service", two_way: true, exit: true })], zebras: [] };
  // (k: how far in each starts; at k = 0 the two meet in the bend with C06's engine and stay there)
  function run(off, k) {
    const net = network(doc, off);
    const sim = createSim(net, { rnd: seeded(k + 1), kinds, crosswalks: 1 });
    const [e, f] = net.edges;
    const a = put(sim, e, "delivery", 0, 6 + k * 2, 4), b = put(sim, f, "delivery", 0, 20 + k * 3, 4);
    let overlap = false, through = { a: false, b: false };
    for (let step = 0; step < 30 * 120; step++) {
      sim.step(1 / 30, env());
      const vs = sim.vehicles;
      if (anyOverlap(vs)) overlap = true;
      if (!vs.includes(a) || a.s > e.len - 10) through.a = true;
      if (!vs.includes(b) || b.s > f.len - 10) through.b = true;
    }
    return { overlap, through: through.a && through.b };
  }
  assert.equal(run(0).through, false, "C06's engine leaves the two trucks stuck at the corner");
  for (let k = 0; k <= 5; k++) {
    const r = run([], k);
    assert.ok(r.through, `start ${k}: both trucks through the alley`);
    assert.equal(r.overlap, false, `start ${k}`);
  }
});

test("a T junction whose lanes the map tags straight on: a right turn and a left turn from its two lanes both go", () => {
  // Howard Street ends at 5th Street (the build's L835): OSM's turn:lanes say straight|straight, but the moves are a
  // right and a left. Cars from the far lane turning right and the kerb lane turning left waited for each other
  const doc = { block: [0, 0], nodes: [node(1, -300, 0), node(0, 0, 0, [{ key: "H", rank: 1, mph: 25, links: [0], dir: [1, 0] }]), node(2, 0, 300), node(3, 0, -300)],
    links: [
      link(0, 1, 0, [[-300, 0], [-6, 0]], { lanes: 2, turns: [["straight"], ["straight"]], moves: [{ to: 1, type: "right" }, { to: 2, type: "left" }] }),
      link(1, 0, 2, [[0, 6], [0, 300]], { lanes: 2, exit: true }),
      link(2, 0, 3, [[0, -6], [0, -300]], { lanes: 2, exit: true }),
    ], zebras: [] };
  function run(off) {
    const net = network(doc, off);
    const sim = createSim(net, { rnd: seeded(3), kinds, crosswalks: 1 });
    const e = net.edges[0];
    const r = put(sim, e, "van", 1, 270, 0), l = put(sim, e, "delivery", 0, 270, 0);
    r.next = { m: e.moves.find(m => m.type === "right"), toLane: 0, chord: 0, sweep: null };
    l.next = { m: e.moves.find(m => m.type === "left"), toLane: 0, chord: 0, sweep: null };
    let gone = 0;
    for (let step = 0; step < 30 * 60; step++) {
      sim.step(1 / 30, env());
      gone = [r, l].filter(v => !sim.vehicles.includes(v) || v.e !== e).length;
      if (gone === 2) break;
    }
    return gone;
  }
  assert.ok(run(C07) < 2, "C06's engine: they wait for each other");
  assert.equal(run([]), 2, "both turned off");
});
