// C11 (stage 1), Seam 2: the join (an added lane kept side by side, rules.joinLanes)
// and the lane that ends (the taper and the zipper on the move, rules.taper), on a hand-made road in the build's block
// format, as the I-80 on-ramp from Bryant Street joins the Bay Bridge's approach: a three-lane freeway and a one-lane ramp
// on its left go on as the four lanes of a short link, whose left lane then ends before the three lanes beyond. Each
// case runs with C11's rules and with them off, and what is checked is measured from outside the engine: the bodies'
// rectangles, who got through, how long anyone stood.
//
//cd web && node --test tests/seam2/c11.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";

const kinds = { spec: Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax, accel: KINDS[k].accel, bus: false }])) };
const W = 3.6;
// a link along a polyline, its lanes' offsets given (metres right of travel, kerb lane first)
function link(index, from, to, pts, lats, { mph = 50, moves = [], exit = false, cls = "motorway", ...rest } = {}) {
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  return { index, name: `R${index}`, road: cls === "motorway" ? "F" : `R${index}`, group: cls === "motorway" ? "F" : `R${index}`, len, exit, sIn: 0, sStop: len, sOut: len,
    zIn: [len, len], zOut: [0, 0], cwIn: 0, cwOut: 0, lanes: lats.map(l => ({ lat: l, width: W, use: "travel" })), moves, dirStart: [1, 0], dirEnd: [1, 0], two_way: false, cls,
    seqs: [index], from, to, pts, y: pts.map(() => 0), mph, speed: "test", ...rest };
}
const node = id => ({ id, x: 0, z: 0, control: "yield", groups: [], zebras: [] });
// x east: the freeway (link 0, three lanes) from the west to the join at x = 0; the ramp (link 1) on its left (north,
// z negative) running in beside it over its last 120 m; the four-lane link 2 (90 m, its left lane ending 25 m before its
// end); the three-lane link 3 beyond, out of the map
function doc() {
  const four = [5.4, 1.8, -1.8, -5.4];
  return { block: [0, 0], zebras: [], nodes: [node(1), node(2), node(3), node(4), node(5)],
    links: [
      link(0, 1, 3, [[-900, 0], [0, 0]], [3.6, 0, -3.6], { moves: [{ to: 2, type: "straight", lane0: 0 }], priority: true, shiftEnd: [1.8, 150, 12] }),
      link(1, 2, 3, [[-600, -30], [-120, -2], [0, 0]], [0], { cls: "motorway_link", moves: [{ to: 2, type: "straight", lane0: 3 }], priority: true, shiftEnd: [-5.4, 150, 12] }),
      link(2, 3, 4, [[0, 0], [90, 0]], four, { moves: [{ to: 3, type: "straight", lane0: 0 }], taper: { lanes: [3], end: 65, len: 65 } }),
      link(3, 4, 5, [[90, 0], [900, 0]], [3.6, 0, -3.6], { exit: true }),
    ] };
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
// four minutes of steady traffic on the freeway and the ramp; who came through from the ramp, the longest anyone stood,
// and any two bodies touching
function run(off = [], seconds = 240) {
  const roads = createRoadBlocks(); roads.add("0", doc());
  const net = roads.window(["0"]);
  if (off.length) net.rules = { ...net.rules, ...Object.fromEntries(off.map(k => [k, false])) };
  const sim = createSim(net, { rnd: seeded(11), kinds, crosswalks: 1 });
  const [fwy, ramp, short, beyond] = net.edges;
  const fromRamp = new Set();
  let through = 0, longest = 0, overlaps = 0, endedIn3 = 0;
  for (let step = 0; step < seconds * 30; step++) {
    if (step % 45 === 0) sim.spawn("sedan", () => true, 8, [fwy]);
    if (step % 75 === 0) { const v = sim.spawn("sedan", () => true, 8, [ramp]); if (v) fromRamp.add(v.id); }
    sim.step(1 / 30, { now: step / 30, light: null, busy: null, bodies: () => 0 });
    for (const v of sim.vehicles) {
      if (v.v < 0.1) v.standT = (v.standT ?? 0) + 1 / 30; else v.standT = 0;
      longest = Math.max(longest, v.standT);
      if (fromRamp.has(v.id) && v.e === beyond && !v.turn) { through++; fromRamp.delete(v.id); }
      if (v.e === short && !v.turn && v.lane === 3 && v.s + v.L / 2 > 66) endedIn3++;
    }
    const vs = sim.vehicles;
    for (let i = 0; i < vs.length; i++) for (let j = i + 1; j < vs.length; j++) if (Math.abs(vs[i].x - vs[j].x) < 12 && Math.abs(vs[i].z - vs[j].z) < 12 && touching(vs[i], vs[j])) overlaps++;
  }
  return { through, longest: +longest.toFixed(1), overlaps, endedIn3 };
}

test("the join: the ramp's cars come onto the link beyond in its own lane and through the lane drop on the move; nobody touches", () => {
  const on = run();
  console.log(`C11's rules: ${JSON.stringify(on)}`);
  assert.equal(on.overlaps, 0);
  assert.ok(on.through >= 30, `${on.through} of the ramp's cars through (37 measured, a car each 2.5 s offered where there is room)`);
  assert.ok(on.longest < 20, `the longest anyone stood: ${on.longest} s`);
  assert.equal(on.endedIn3, 0, "nobody drove past the end of the lane that ends");
});

test("without the join's lanes (rules.joinLanes off) the ramp's cars cross the freeway's lanes to the kerb: they stand longer", () => {
  const on = run(), off = run(["joinLanes"]);
  console.log(`joinLanes off: ${JSON.stringify(off)}`);
  assert.ok(off.longest > on.longest || off.through < on.through, `off ${JSON.stringify(off)} against on ${JSON.stringify(on)}`);
});

test("without the taper (rules.taper off) the left lane's cars go on to the junction and merge there: they stand longer", () => {
  const on = run(), off = run(["taper"]);
  console.log(`taper off: ${JSON.stringify(off)}`);
  assert.ok(off.endedIn3 > 0, "with the taper off, cars drive on in the lane past where it ends");
  assert.ok(off.longest >= on.longest, `off ${JSON.stringify(off)} against on ${JSON.stringify(on)}`);
});
