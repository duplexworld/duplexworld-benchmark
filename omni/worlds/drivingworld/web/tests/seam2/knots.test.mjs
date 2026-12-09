// C08, Seam 2: the knots' rules on hand-made networks . Each case is run with
// C08's rules (src/real/roadnet.js RULES) and with the one it tests switched off, where it fails. What is checked is
// measured from outside the engine: bodies' rectangles, where the vehicles stand, who got through.
//
//cd web && node --test tests/seam2/knots.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRoadBlocks, shiftAt } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";

const kinds = { spec: Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus }])) };
// a link as the build writes it (tests/seam2/lanes.test.mjs's helper)
function link(index, from, to, pts, { lanes = 1, lat = null, mph = 25, stop = 3, clear = 0, moves = [], exit = false, cls = "residential", name = `R${index}`, ...rest } = {}) {
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  const w = 3.2, lats = lat ?? Array.from({ length: lanes }, (_, i) => (lanes - 1) * w / 2 - i * w);
  return { index, name, road: name, len, exit, sIn: clear, sStop: len - clear - stop, sOut: len - clear, zIn: [len - clear - stop, len - clear],
    zOut: [clear, clear], cwIn: 0, cwOut: 0, lanes: lats.map(l => ({ lat: l, width: w, use: "travel" })), moves, dirStart: [0, 0], dirEnd: [0, 0],
    two_way: false, cls, seqs: [index], from, to, pts, y: pts.map(() => 0), mph, speed: "test", ...rest };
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
function put(sim, e, kind, lane, s, v) {
  const car = sim.spawn(kind, () => true, 400, [e]);
  assert.ok(car, "placed");
  Object.assign(car, { lane, lat: e.lanes[lane], s, v, wantLane: lane, latV: 0, ghost: -1 });
  return car;
}
function touching(a, b, inset = 0.05) {
  const dx = b.x - a.x, dz = b.z - a.z;
  for (const [ux, uz] of [[a.dx, a.dz], [-a.dz, a.dx], [b.dx, b.dz], [-b.dz, b.dx]]) {
    const ra = Math.abs(a.dx * ux + a.dz * uz) * (a.L / 2 - inset) + Math.abs(-a.dz * ux + a.dx * uz) * (a.W / 2 - inset);
    const rb = Math.abs(b.dx * ux + b.dz * uz) * (b.L / 2 - inset) + Math.abs(-b.dz * ux + b.dx * uz) * (b.W / 2 - inset);
    if (Math.abs(dx * ux + dz * uz) >= ra + rb) return false;
  }
  return true;
}

test("C08 blindCross: two roads crossing with no junction (a level gap): the lesser gives way, nobody meets in the middle", () => {
  // a freeway east-west and a street north-south crossing it at (0, 0), on the ground both, no junction between them
  const doc = { block: [0, 0], nodes: [node(1, -300, 0), node(2, 300, 0), node(3, 0, -200), node(4, 0, 200)],
    links: [link(0, 1, 2, [[-300, 0], [300, 0]], { mph: 45, cls: "motorway", exit: true, cross: [[300, 1, 200, 0]] }),
      link(1, 3, 4, [[0, -200], [0, 200]], { mph: 25, exit: true, cross: [[200, 0, 300, 1]] })], zebras: [] };
  // (each from rest, the freeway's 30 m before the crossing, the street's at a few distances that bring them there together)
  function run(off, sb) {
    const net = network(doc, off);
    const sim = createSim(net, { rnd: seeded(2), kinds, crosswalks: 1 });
    const [f, s] = net.edges;
    const a = put(sim, f, "sedan", 0, 270, 0), b = put(sim, s, "sedan", 0, sb, 0);
    let closest = Infinity;
    for (let step = 0; step < 30 * 40; step++) {
      sim.step(1 / 30, env());
      closest = Math.min(closest, Math.hypot(a.x - b.x, a.z - b.z));
    }
    return { closest, through: a.s > 330 && b.s > 230 };
  }
  const starts = [165, 168, 170, 172];
  // (without the rule they reach the crossing together, one held by the other's body there: centres under 4.5 m apart)
  assert.ok(starts.some(sb => run(["blindCross"], sb).closest < 4.5), "without the rule the two meet in the crossing");
  for (const sb of starts) {
    const on = run([], sb);
    assert.ok(on.closest > 4.5, `start ${sb}: the street's car stopped short while the freeway's went by (${on.closest.toFixed(2)} m)`);
    assert.ok(on.through, `start ${sb}: both through`);
  }
});

test("C08 boxOut: a car waiting at the far end of a link shorter than a crossing and a car frees the junction behind it", () => {
  // a 10 m link between two junctions (its zebra behind it 4 m deep), a car standing at its far line: the cross street's
  // car at the junction behind waits for an empty box only while the first car's tail is in the junction itself
  const doc = { block: [0, 0], nodes: [node(1, -200, 0), node(2, 0, 0), node(3, 10, 0), node(4, 0, -200), node(5, 0, 200), node(6, 200, 0)],
    links: [
      link(0, 1, 2, [[-200, 0], [0, 0]], { moves: [{ to: 1, type: "straight" }] }),
      link(1, 2, 3, [[0, 0], [10, 0]], { stop: 1, moves: [{ to: 3, type: "straight" }], zOut: [0, 4.0] }),
      link(2, 4, 2, [[0, -200], [0, -1]], { moves: [{ to: 4, type: "straight" }] }),
      link(3, 3, 6, [[10, 0], [200, 0]], { exit: true }),
      link(4, 2, 5, [[0, 1], [0, 200]], { exit: true }),
    ], zebras: [] };
  function run(off) {
    const net = network(doc, off);
    const sim = createSim(net, { rnd: seeded(3), kinds, crosswalks: 1 });
    const [w, shortL, n, east] = net.edges;
    // the far junction closed for now (its link beyond blocked at its start): the short link's car stands at its line
    east.blockAt = 0;
    const a = put(sim, w, "sedan", 0, 170, 8);
    const b = put(sim, n, "sedan", 0, 60, 8); // (it comes once the first car stands at the short link's far line)
    let waited = 0;
    for (let step = 0; step < 30 * 60; step++) {
      sim.step(1 / 30, env());
      if (b.e === n && b.v < 0.1 && n.sStop - (b.s + b.L / 2) < 4) waited += 1 / 30;
    }
    return { aOnShort: a.e === shortL, bThrough: b.e.index === 4 || !sim.vehicles.includes(b), waited };
  }
  // (without the rule the cross street's car waits for an empty box it never gets, until its patience lets it go, 20 s)
  const off = run(["boxOut"]);
  assert.ok(off.aOnShort && off.waited > 19, `without the rule the junction behind counts the waiting car inside: ${off.waited.toFixed(1)} s`);
  const on = run([]);
  assert.ok(on.aOnShort, "the first car waits on the short link");
  assert.ok(on.bThrough && on.waited < 5, `the cross street's car goes through (${on.waited.toFixed(1)} s at its line)`);
});

test("C08: a link's lanes offset near its end (a V's taper) by the build's figures, smoothly, and nowhere else", () => {
  const e = { len: 60, shift0: null, shift1: [1.4, 15, 12] };
  assert.equal(shiftAt(e, 60), 1.4);
  assert.equal(shiftAt(e, 45), 1.4);
  assert.equal(shiftAt(e, 33), 0);
  assert.ok(shiftAt(e, 39) > 0 && shiftAt(e, 39) < 1.4);
  assert.equal(shiftAt({ len: 60, shift0: [-2, 10, 12], shift1: null }, 0), -2);
  assert.equal(shiftAt({ len: 60, shift0: [-2, 10, 12], shift1: null }, 30), 0);
});
