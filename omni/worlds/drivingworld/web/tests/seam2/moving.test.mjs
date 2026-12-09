// C06, Seam 2: the moving life's engines without a page (node:test): the signal plan against California's MUTCD
// and SFMTA's figures as the spec states them, and the traffic engine on small hand-made networks in the build's
// network block format (a signalled crossing, a freeway merge, a dead end, a window that moves).
//
//cd web && node --test tests/seam2/
import { test } from "node:test";
import assert from "node:assert/strict";
import { yellowFor, cycleFor, planFor, createSignalClock } from "../../src/real/signals.js";
import { createRealCrowd } from "../../src/real/crowd.js";
import { createRoadBlocks, levelAt } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";

const MPH = 0.44704;

// California's MUTCD (2014, Table 4D-102), as the spec's Notes give it from the State Senate's analysis of AB 612
// (2013): the table runs from 3.0 s at 25 mph to 5.8 s at 65 mph; with no speed survey, the table is read at the posted
// speed plus 7 mph (plus 10 at 25 mph and below), the CTCDC's report on the 2014 revision
test("yellow intervals are California's MUTCD minimums", () => {
  assert.equal(yellowFor(15), 3.0);  // read at 25 mph: the table's 3.0 s
  assert.equal(yellowFor(25), 3.6);  // read at 35 mph
  assert.equal(yellowFor(58), 5.8);  // read at 65 mph: the table's 5.8 s
  assert.ok(yellowFor(30) >= 3.6 && yellowFor(30) <= 3.9); // read at 37 mph, between the table's 35 and 40 mph
  for (let mph = 10; mph <= 70; mph += 5) assert.ok(yellowFor(mph) >= 3.0);
});

// a junction record as the build writes it (src/city3d/network.py)
const node = (groups, extra = {}) => ({ id: 1, x: 0, z: 0, control: "signal", groups, zebras: [], city: "Oakland", ...extra });
const group = (key, rank, mph, dir) => ({ key, rank, mph, links: [], dir, wave: null });

test("the cycle follows the biggest road, the greens fill it, the major road greener", () => {
  // the spec's cycles: 60 s where local streets meet, 90 s on an arterial, 120 s on an expressway
  assert.equal(cycleFor(node([group("A", 1, 25, [1, 0]), group("B", 1, 25, [0, 1])])), 60);
  assert.equal(cycleFor(node([group("A", 6, 35, [1, 0]), group("B", 1, 25, [0, 1])])), 90);
  assert.equal(cycleFor(node([group("A", 8, 45, [1, 0]), group("B", 5, 35, [0, 1])])), 120);
  const p = planFor(node([group("A", 6, 35, [1, 0]), group("B", 1, 25, [0, 1])]), []);
  const used = p.phases.reduce((t, ph) => t + ph.green + 2, 0); // (2 s of all red after each green, the spec's)
  assert.ok(Math.abs(used - p.cycle) <= 1, `${used} of ${p.cycle}`);
  assert.ok(p.phases[0].green > p.phases[1].green);
  assert.equal(p.phases[0].amber, 4.1); // posted 35 mph: the table read at 42 mph, between its 40 (3.9 s) and 45 (4.3 s)
  for (const ph of p.phases) assert.ok(ph.amber < ph.green);
});

test("a walk crosses with the parallel green, its flashing don't walk long enough at 3.0 ft/s in San Francisco", () => {
  const zebras = [];
  zebras[7] = { slot: 7, across: "B", dir: [0, 1], width: 18, rings: [[[0, 0], [1, 0], [1, 1]]] };
  for (const [city, ftps] of [["San Francisco", 3.0], ["San Jose", 3.5]]) {
    const n = node([group("A", 6, 35, [1, 0]), group("B", 5, 30, [0, 1])], { zebras: [7], city });
    const p = planFor(n, zebras);
    const w = p.windows.get(7);
    assert.ok(w, city);
    // across B, during A's green: from A's green to B's
    assert.equal(w.start, p.phases[0].start);
    assert.equal(w.end, p.phases[1].start);
    // the clearance for 18 m at the city's pace is never cut, and the steady walk at least the MUTCD's 4 s
    assert.ok(w.flash >= Math.ceil(18 / (ftps * 0.3048)), city);
    assert.ok(w.end - w.start - w.flash >= 4);
    const clock = createSignalClock();
    clock.sync({ nodes: [n], zebras });
    let walk = 0, red = 0;
    for (let t = 0; t < p.cycle; t += 0.5) {
      const z = clock.zebra(7, t), l = clock.light(1, "B", t);
      if (z.walk || z.flash) { walk++; assert.ok(!l.go, `walk across B while B is green, ${city} t=${t}`); }
      if (!l.go) red++;
    }
    assert.ok(walk > 0 && red > walk);
  }
});

// ---- the engine on hand-made networks ------------------------------------------------------------------------------
// a link as the build writes it: straight from a to b, its lanes, its stop line `stop` metres before its end
function link(index, from, to, a, b, { lanes = 1, mph = 25, stop = 3, clear = 0, moves = [], exit = false, cls = "residential", name = `R${index}`, y = 0, ...rest } = {}) {
  const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
  const w = 3.4, left = -lanes * w / 2;
  return { index, name, road: name, len, exit, sIn: clear, sStop: len - clear - stop, sOut: len - clear,
    zIn: [len - clear - stop, len - clear], zOut: [clear, clear], cwIn: 0, cwOut: 0,
    lanes: Array.from({ length: lanes }, (_, i) => ({ lat: lanes > 1 ? left + (lanes - 1 - i + 0.5) * w : 0, width: w, use: "travel" })),
    moves, dirStart: [0, 0], dirEnd: [0, 0], two_way: false, cls, seqs: [index], from, to,
    pts: [a, b], y: [y, y], mph, speed: "test", ...rest };
}
const kinds = { spec: Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus, top: k === "garbage" ? 55 * MPH : undefined }])) };

function windowOf(blocks) {
  const roads = createRoadBlocks();
  blocks.forEach((doc, i) => roads.add(String(i), doc));
  return { roads, net: roads.window(blocks.map((_, i) => String(i))) };
}
function overlaps(vs) {
  for (let i = 0; i < vs.length; i++) for (let j = i + 1; j < vs.length; j++) {
    const a = vs[i], b = vs[j];
    const dx = b.x - a.x, dz = b.z - a.z;
    if (Math.hypot(dx, dz) > 12) continue;
    // separating axes on the two headings (bodies shrunk by 5 cm, the engine's guard margin)
    const axes = [[a.dx, a.dz], [-a.dz, a.dx], [b.dx, b.dz], [-b.dz, b.dx]];
    let apart = false;
    for (const [ux, uz] of axes) {
      const ra = Math.abs(a.dx * ux + a.dz * uz) * (a.L / 2 - 0.05) + Math.abs(-a.dz * ux + a.dx * uz) * (a.W / 2 - 0.05);
      const rb = Math.abs(b.dx * ux + b.dz * uz) * (b.L / 2 - 0.05) + Math.abs(-b.dz * ux + b.dx * uz) * (b.W / 2 - 0.05);
      if (Math.abs(dx * ux + dz * uz) >= ra + rb) { apart = true; break; }
    }
    if (!apart) return [a.id, b.id];
  }
  return null;
}

test("at a signalled crossing nobody passes a red light and nobody overlaps", () => {
  // two roads crossing at (0, 0): A west to east, B north to south (z south), each in, through the box, and out
  const groups = [{ key: "A", rank: 5, mph: 35, links: [0], dir: [1, 0], wave: null, role: "major" },
    { key: "B", rank: 1, mph: 25, links: [1], dir: [0, 1], wave: null, role: "minor" }];
  const doc = {
    block: [0, 0],
    links: [
      link(0, 1, 0, [-300, 0], [-6, 0], { lanes: 2, mph: 35, group: "A", moves: [{ to: 2, type: "straight" }, { to: 3, type: "right" }] }),
      link(1, 2, 0, [0, -300], [0, -6], { mph: 25, group: "B", moves: [{ to: 3, type: "straight" }, { to: 2, type: "left" }] }),
      link(2, 0, 3, [6, 0], [300, 0], { lanes: 2, mph: 35, exit: true }),
      link(3, 0, 4, [0, 6], [0, 300], { mph: 25, exit: true }),
    ],
    nodes: [{ id: 0, x: 0, z: 0, control: "signal", groups, zebras: [], city: "Oakland" },
      ...[1, 2, 3, 4].map(id => ({ id, x: 0, z: 0, control: "yield", groups: [], zebras: [] }))],
    zebras: [],
  };
  const { net } = windowOf([doc]);
  const clock = createSignalClock();
  clock.sync(net);
  const sim = createSim(net, { rnd: seeded(5), kinds, crosswalks: 1 });
  const ins = [net.edges[0], net.edges[1]];
  let reds = 0, entered = 0;
  const was = new Map();
  for (let step = 0; step < 30 * 300; step++) {
    if (step % 15 === 0 && sim.vehicles.length < 24) sim.spawn("sedan", () => true, 8, ins);
    const env = { now: clock.time, light: (n, g) => clock.light(n, g), busy: null, bodies: () => 0 };
    sim.step(1 / 30, env);
    clock.advance(1 / 30);
    for (const v of sim.vehicles) {
      const before = was.get(v.id);
      if (before && !before.turn && v.turn && ins.includes(before.e)) {
        entered++;
        const l = clock.light(0, before.e.axis, clock.time - 1 / 30);
        if (!l.go) reds++;
      }
      was.set(v.id, { e: v.e, turn: !!v.turn });
    }
    assert.equal(overlaps(sim.vehicles), null, `step ${step}`);
  }
  assert.ok(entered > 40, `${entered} cars through`);
  assert.equal(reds, 0);
});

test("a ramp gives way where it joins a freeway, and the freeway keeps its speed", () => {
  // a freeway east at 65 mph through a merge at (0, 0), a ramp joining it from the south west at 45 mph
  const doc = {
    block: [0, 0],
    links: [
      // (each stops short of the junction by the widest other road's half, as the build lays them out)
      link(0, 1, 0, [-800, 0], [0, 0], { lanes: 2, mph: 65, cls: "motorway", clear: 4, group: "F", priority: true, moves: [{ to: 2, type: "straight" }] }),
      // (its stop line where it is clear of the freeway's lanes, as the build pulls it back)
      link(1, 2, 0, [-300, 60], [0, 0], { lanes: 1, mph: 45, cls: "motorway_link", clear: 4, stop: 26, group: "#1", giveWay: true, moves: [{ to: 2, type: "straight" }] }),
      link(2, 0, 3, [0, 0], [1200, 0], { lanes: 2, mph: 65, cls: "motorway", clear: 4, exit: true }),
    ],
    nodes: [{ id: 0, x: 0, z: 0, control: "merge", groups: [{ key: "F", rank: 9, mph: 65, links: [0], dir: [1, 0] }, { key: "#1", rank: 4, mph: 45, links: [1], dir: [1, -0.2] }], zebras: [] },
      ...[1, 2, 3].map(id => ({ id, x: 0, z: 0, control: "yield", groups: [], zebras: [] }))],
    zebras: [],
  };
  const { net } = windowOf([doc]);
  const sim = createSim(net, { rnd: seeded(9), kinds, crosswalks: 1 });
  const fast = [], top = { sedan: 0, garbage: 0 };
  let merged = 0, gaveWay = false;
  const onRamp = new Set();
  for (let step = 0; step < 30 * 240; step++) {
    if (step % 40 === 0 && sim.vehicles.length < 30) sim.spawn(step % 400 === 0 ? "garbage" : "sedan", () => true, 8, [net.edges[0], net.edges[1]]);
    sim.step(1 / 30, { now: step / 30, light: null, busy: null, bodies: () => 0 });
    for (const v of sim.vehicles) {
      if (v.e === net.edges[1]) onRamp.add(v.id);
      if (onRamp.has(v.id) && v.e === net.edges[2] && !v.turn) { merged++; onRamp.delete(v.id); }
      if (v.e === net.edges[1] && v.v < 0.3 && v.waitFor === "cars going round") gaveWay = true;
      if (v.e === net.edges[0] && !v.turn && v.s > 300 && v.s < 700 && v.kind === "sedan") fast.push(v.v);
      top[v.kind] = Math.max(top[v.kind] ?? 0, v.v);
      assert.ok(v.v <= (v.turn ? v.turn.to : v.e).vmax + 1e-6, `${v.kind} at ${v.v} m/s on ${(v.turn ? v.turn.to : v.e).mph} mph`);
    }
    assert.equal(overlaps(sim.vehicles), null, `step ${step}`);
  }
  fast.sort((a, b) => a - b);
  assert.ok(merged > 10, `${merged} merged`);
  assert.ok(gaveWay, "a ramp's car waited for a gap");
  assert.ok(fast[Math.floor(fast.length / 2)] > 0.85 * 65 * MPH, `the freeway's median ${fast[Math.floor(fast.length / 2)]} m/s`);
  assert.ok(top.garbage <= 55 * MPH + 1e-6, `a garbage truck at ${top.garbage} m/s`);
});

test("a car turns round at a dead end and comes back", () => {
  const doc = {
    block: [0, 0],
    links: [
      link(0, 1, 2, [0, 0], [150, 0], { mph: 25, two_way: true, moves: [{ to: 1, type: "left", uturn: true }] }),
      link(1, 2, 1, [150, 0], [0, 0], { mph: 25, two_way: true, exit: true }),
    ],
    nodes: [{ id: 1, x: 0, z: 0, control: "yield", groups: [], zebras: [] },
      { id: 2, x: 150, z: 0, control: "yield", groups: [{ key: "R0", rank: 1, mph: 25, links: [0], dir: [1, 0] }], zebras: [] }],
    zebras: [],
  };
  const { net } = windowOf([doc]);
  const sim = createSim(net, { rnd: seeded(2), kinds, crosswalks: 1 });
  const v = sim.spawn("sedan", () => true, 30, [net.edges[0]]);
  assert.ok(v);
  let back = false;
  for (let step = 0; step < 30 * 90 && !back; step++) {
    sim.step(1 / 30, { now: step / 30, light: null, busy: null, bodies: () => 0 });
    back = v.e === net.edges[1] && !v.turn;
  }
  assert.ok(back, "came back along the other way");
});

test("the window moves: vehicles on links it keeps carry on as they were; heights follow the links", () => {
  const a = { block: [0, 0], links: [link(0, 1, 2, [0, 0], [400, 0], { mph: 35, moves: [{ to: 1, type: "straight" }], y: 12 })],
    nodes: [{ id: 1, x: 0, z: 0, control: "yield", groups: [], zebras: [] }, { id: 2, x: 400, z: 0, control: "yield", groups: [], zebras: [] }], zebras: [] };
  const b = { block: [1, 0], links: [link(1, 2, 3, [400, 0], [800, 0], { mph: 35, exit: true, y: 20 })],
    nodes: [{ id: 2, x: 400, z: 0, control: "yield", groups: [], zebras: [] }, { id: 3, x: 800, z: 0, control: "yield", groups: [], zebras: [] }], zebras: [] };
  const roads = createRoadBlocks();
  roads.add("a", a);
  const w1 = roads.window(["a"]);
  assert.equal(w1.edges[0].moves.length, 0); // the next link is not in the window: its edge
  const sim = createSim(w1, { rnd: seeded(3), kinds, crosswalks: 1 });
  const v = sim.spawn("sedan", () => true, 30, w1.edges);
  for (let i = 0; i < 30; i++) sim.step(1 / 30, { now: i / 30, light: null, busy: null, bodies: () => 0 });
  const before = { id: v.id, s: v.s, e: v.e, x: v.x };
  roads.add("b", b);
  const w2 = roads.window(["a", "b"]);
  assert.equal(w2.edges[0], before.e); // the same link object in both windows
  assert.equal(w2.edges[0].moves[0].to, w2.edges[1]);
  sim.rebind(w2);
  assert.equal(sim.vehicles.length, 1);
  assert.equal(sim.vehicles[0].id, before.id);
  assert.equal(sim.vehicles[0].s, before.s);
  assert.equal(levelAt(w2.edges[1], 100), 20);
  // a window without its link takes it away
  sim.rebind(roads.window(["b"]));
  assert.equal(sim.vehicles.length, 0);
});

// ---- the crowd on a hand-made walk graph -----------------------------------------------------------------------------
// a road 10 m across (z from -5 to 5) with a crossing over it at x from -2 to 2, a pavement each side; a signalled
// junction whose walk over the road comes with the cross street's green
test("the crowd crosses only on the walk, and waits for it", () => {
  const kind = (x, z) => (Math.abs(z) <= 5 ? (Math.abs(x) <= 2 ? "crosswalk" : "road") : Math.abs(z) <= 9 && Math.abs(x) <= 60 ? "pavement" : "none");
  const walk = { kind, walkable: (x, z) => ["pavement", "crosswalk"].includes(kind(x, z)), free: (x, z) => kind(x, z) === "pavement",
    height: () => 0 };
  const pave = (a, b, pa, pb) => ({ a, b, kind: "pave", pts: [pa, pb], hw: [1.5, 1.5], street: "SIDE", len: Math.hypot(pb[0] - pa[0], pb[1] - pa[1]) });
  const doc = {
    nodes: [[-50, -7], [0, -7], [50, -7], [-50, 7], [0, 7], [50, 7]],
    edges: [pave(0, 1, [-50, -7], [0, -7]), pave(1, 2, [0, -7], [50, -7]), pave(3, 4, [-50, 7], [0, 7]), pave(4, 5, [0, 7], [50, 7]),
      { a: 1, b: 4, kind: "cross", slots: [1], spans: [[2, 12]], pts: [[0, -7], [0, -5], [0, 5], [0, 7]], hw: [1, 1.2, 1.2, 1], len: 14 }],
    doors: [], shelters: [], slots: 2,
  };
  const zebras = [];
  zebras[1] = { slot: 1, across: "ROAD", dir: [1, 0], width: 10, rings: [[[-2, -5], [2, -5], [2, 5], [-2, 5]]] };
  const n = { id: 1, x: 0, z: 0, control: "signal", city: "Oakland", zebras: [1],
    groups: [{ key: "ROAD", rank: 5, mph: 30, links: [], dir: [1, 0], wave: null }, { key: "CROSS", rank: 1, mph: 25, links: [], dir: [0, 1], wave: null }] };
  const clock = createSignalClock();
  clock.sync({ nodes: [n], zebras });
  const crowd = createRealCrowd({ doc, walk, seed: 4, models: ["a", "b"], max: 60 });
  crowd.setCount(40);
  const ctx = { focus: { x: 0, z: 0 }, visible: () => false, signals: { zebra: (s, t) => clock.zebra(s, t) }, claims: null,
    busAt: null, vehicleNear: null, vehicleComing: null, walker: null, walkerSlot: 0 };
  let onto = 0, early = 0, waited = 0;
  const was = new Map();
  for (let step = 0; step < 30 * 600; step++) {
    crowd.step(1 / 30, ctx);
    clock.advance(1 / 30);
    for (const a of crowd.agents) {
      if (!a.active) continue;
      const k = kind(a.x, a.z), p = was.get(a.id);
      if (p && Math.hypot(p.x - a.x, p.z - a.z) < 1 && p.k !== "crosswalk" && k === "crosswalk") {
        onto++;
        if (![1 / 30, 0].some(dt => clock.zebra(1, clock.time - dt).walk)) early++;
      }
      if (a.state === "wait") waited++;
      assert.ok(walk.walkable(a.x, a.z), `person ${a.id} off the walk network at ${a.x}, ${a.z}`);
      was.set(a.id, { x: a.x, z: a.z, k });
    }
  }
  assert.ok(onto > 20, `${onto} steps onto the crossing`);
  assert.equal(early, 0);
  assert.ok(waited > 100, "people waited at the kerb for the walk");
});
