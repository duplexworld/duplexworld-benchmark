//C11b, trial pacing, Seam 2: how the car, the driver and the
// assistant share time, on hand-made roads in the build's block format, with no page. 01: the turn window grows with speed. 02:
// in the city the car eases off to a turning speed while a reply is owed, never stopping for it, released on the reply
// or at the junction, never on a freeway. 03: on a freeway the exit is decided by the car's lane at the gore.
//
//cd web && node --test tests/seam2/pacing.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim, goreLanes } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";
import { createDrive } from "../../src/car/drive.js";
import { CAR } from "../../src/car/spec.js";

const MPH = 0.44704;
const kinds = { spec: { ...Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus }])), ego: { L: CAR.length, W: CAR.width, vmax: 31, accel: 2.4, bus: false } } };

// (the block format's link and node, as tests/seam2/car.test.mjs makes them)
function link(index, from, to, pts, { lanes = 1, mph = 25, stop = 3, clear = 0, moves = [], exit = false, cls = "residential", name = `R${index}`, ...rest } = {}) {
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  const w = 3.2;
  return { index, name, road: name, len, exit, sIn: clear, sStop: len - clear - stop, sOut: len - clear,
    zIn: [len - clear - stop, len - clear], zOut: [clear, clear], cwIn: 0, cwOut: 0,
    lanes: Array.from({ length: lanes }, (_, i) => ({ lat: (lanes - 1) * w / 2 - i * w, width: w, use: "travel" })), moves, dirStart: [0, 0], dirEnd: [0, 0],
    two_way: false, cls, seqs: [index], from, to, pts, y: pts.map(() => 0), mph, speed: "test", ...rest };
}
const node = (id, x, z, groups = [], control = "yield") => ({ id, x, z, control, groups, zebras: [] });
// a city crossing at (0, 0): from the west (link 0, two lanes) straight on east (1), right turning south (2), left north (3)
function crossing({ mph = 25 } = {}) {
  const groups = [{ key: "EW", rank: 3, mph, links: [0], dir: [1, 0], wave: null, role: "major" }];
  return { block: [0, 0], zebras: [], nodes: [node(0, 0, 0, groups), node(1, -400, 0), node(2, 300, 0), node(3, 0, 300), node(4, 0, -300)],
    links: [
      link(0, 1, 0, [[-400, 0], [-8, 0]], { lanes: 2, mph, group: "EW", moves: [{ to: 1, type: "straight" }, { to: 2, type: "right" }, { to: 3, type: "left" }] }),
      link(1, 0, 2, [[8, 0], [300, 0]], { lanes: 2, mph, name: "EAST ST" }),
      link(2, 0, 3, [[0, 8], [0, 300]], { mph, name: "SOUTH ST" }),
      link(3, 0, 4, [[0, -8], [0, -300]], { mph, name: "NORTH ST" }),
    ] };
}
// a freeway's gore at (0, 0): four lanes from the west (link 0, the kerb lane tagged for the ramp as OSM's
// through;slight_right reads, src/city3d/network.py turn_sets), on east as `beyond` lanes (1), the ramp off to the right (2)
function gore({ beyond = 4, mph = 50 } = {}) {
  const groups = [{ key: "F", rank: 3, mph, links: [0], dir: [1, 0], wave: null, role: "major" }];
  return { block: [0, 0], zebras: [], nodes: [node(0, 0, 0, groups), node(1, -1400, 0), node(2, 1500, 0), node(3, 300, 120)],
    links: [
      link(0, 1, 0, [[-1400, 0], [-4, 0]], { lanes: 4, mph, cls: "motorway", name: "FREEWAY", group: "F",
        turns: [["right", "straight"], ["straight"], ["straight"], ["straight"]], moves: [{ to: 1, type: "straight" }, { to: 2, type: "straight" }] }),
      link(1, 0, 2, [[4, 0], [1500, 0]], { lanes: beyond, mph, cls: "motorway", name: "FREEWAY" }),
      link(2, 0, 3, [[4, 3], [300, 120]], { lanes: 1, mph: 35, cls: "motorway_link", name: "" }),
    ] };
}
function setup(doc, seed = 1) {
  const roads = createRoadBlocks();
  roads.add("0", doc);
  const net = roads.window(["0"]);
  const sim = createSim(net, { rnd: seeded(seed), kinds, crosswalks: 1 });
  const drive = createDrive(sim, { kind: "ego" });
  return { net, sim, drive };
}
const env = () => ({ now: 0, light: null, busy: null, bodies: () => 0 });
function run(sim, drive, seconds, each = null) {
  for (let i = 0; i < seconds * 30; i++) { sim.step(1 / 30, env()); drive.update(); each?.(i / 30); }
}
function approach(sim, drive, m) {
  for (let i = 0; i < 9000 && !drive.state().inJunction && drive.state().toJunctionM > m; i++) run(sim, drive, 1 / 30);
}

// ---- 01 ---------------------------------------------------------------------------------------------------------
test("01: at 50 mph a turn asked 80 m before the line is inside (4 s of travel, 89 m); with the window at 30 m only it is not", () => {
  {
    const { net, sim, drive } = setup(crossing({ mph: 50 }));
    drive.place(net.edges[0], 0, 20); drive.command("drive", { mph: 50 });
    approach(sim, drive, 80);
    const v = drive.car.v;
    assert.ok(v > 45 * MPH, `at speed: ${(v / MPH).toFixed(1)} mph`);
    assert.equal(drive.command("turn", { direction: "straight" }).ok, true, `asked ${drive.state().toJunctionM} m before the line`);
    const a = drive.asked[0];
    assert.equal(a.inside, true); assert.equal(a.windowBy, "seconds");
    assert.equal(a.windowByM, 30); assert.ok(Math.abs(a.windowByS - 4 * v) < 0.11, `${a.windowByS} m is 4 s at ${v.toFixed(2)} m/s`);
    assert.equal(a.windowM, a.windowByS);
    assert.equal(drive.state().windowM, +(4 * drive.car.v).toFixed(1), "the state's window at this speed");
  }
  {
    const { net, sim, drive } = setup(crossing({ mph: 50 }));
    assert.equal(drive.setWindow(30, 0), 30, "the old rule, metres only");
    drive.place(net.edges[0], 0, 20); drive.command("drive", { mph: 50 });
    approach(sim, drive, 80);
    assert.equal(drive.command("turn", { direction: "straight" }).ok, false);
    assert.equal(drive.asked[0].windowBy, "metres"); assert.equal(drive.asked[0].windowM, 30);
  }
  {
    // (slow, the metres apply: 4 s at 10 mph is 18 m, under 30)
    const { net, sim, drive } = setup(crossing());
    drive.place(net.edges[0], 0, 300); drive.command("drive", { mph: 10 });
    approach(sim, drive, 28);
    assert.equal(drive.command("turn", { direction: "right" }).ok, true);
    assert.equal(drive.asked[0].windowBy, "metres"); assert.equal(drive.asked[0].windowM, 30);
  }
});

// ---- 02 ---------------------------------------------------------------------------------------------------------
test("02: eased off on the approach, the car slows to the turning speed and never stops; released at the junction, logged", () => {
  const { net, sim, drive } = setup(crossing());
  drive.place(net.edges[0], 0, 150); drive.command("drive", { mph: 25 });
  approach(sim, drive, 90);
  assert.ok(drive.car.v > 22 * MPH, "at the limit");
  assert.equal(drive.ease(12, "the driver asked").ok, true);
  assert.equal(drive.state().eased, 12);
  let slowest = Infinity, fastest = 0, eased = false;
  run(sim, drive, 25, () => { if (drive.state().eased) { eased = true; slowest = Math.min(slowest, drive.car.v); if (drive.car.s > net.edges[0].sStop - 40) fastest = Math.max(fastest, drive.car.v); } });
  assert.ok(eased && fastest <= 12 * MPH + 0.05, `at most 12 mph near the line (${(fastest / MPH).toFixed(1)})`);
  assert.ok(slowest > 8 * MPH, `never stopped for it (slowest ${(slowest / MPH).toFixed(1)} mph)`);
  assert.equal(drive.state().street, "EAST ST", "through the junction");
  assert.equal(drive.state().eased, null, "released");
  assert.equal(drive.eases.length, 1);
  const e = drive.eases[0];
  assert.equal(e.end, "at the junction"); assert.equal(e.why, "the driver asked"); assert.equal(e.mph, 12);
  assert.ok(e.t1 > e.t0 && e.fromMph > 22 && e.minMph > 8 && !e.stoodFor.length, JSON.stringify(e));
  run(sim, drive, 10);
  assert.ok(drive.car.v > 22 * MPH, "back to the limit after it");
});

test("02: released on the reply; an open ease-off is in the log; refused on a freeway", () => {
  const { net, sim, drive } = setup(crossing());
  drive.place(net.edges[0], 0, 150); drive.command("drive", { mph: 25 });
  run(sim, drive, 4);
  drive.ease(12, "a request in flight on the approach");
  run(sim, drive, 1);
  assert.equal(drive.easeLog().at(-1).end, "still on");
  assert.equal(drive.ease(null, "the reply").ok, true);
  assert.equal(drive.eases[0].end, "the reply");
  assert.equal(drive.car.top, 25 * MPH, "the driver's own speed back");
  const f = setup(gore());
  f.drive.place(f.net.edges[0], 1, 100); f.drive.command("drive", { mph: 50 });
  run(f.sim, f.drive, 2);
  const r = f.drive.ease(12, "the driver asked");
  assert.equal(r.ok, false); assert.match(r.note, /never on a freeway/);
  assert.equal(f.drive.state().freeway, true);
});

// ---- 03 ---------------------------------------------------------------------------------------------------------
test("03: the lanes that serve the ramp at a gore, and the ones that serve only it, by the tags and the lane count", () => {
  const four = setup(gore()).net.edges[0], ramp = four.moves.find(m => m.to.cls === "motorway_link"), on = four.moves.find(m => m.to.cls === "motorway");
  assert.deepEqual(goreLanes(four, ramp, on), { exit: [0], only: [], side: "right" }, "four lanes on: the kerb lane goes both ways");
  const drop = setup(gore({ beyond: 3 })).net.edges[0];
  assert.deepEqual(goreLanes(drop, drop.moves.find(m => m.to.cls === "motorway_link"), drop.moves.find(m => m.to.cls === "motorway")), { exit: [0], only: [0], side: "right" },
    "three lanes on: the kerb lane is the ramp's only");
});

function toGore(doc, lane, ask) {
  const { net, sim, drive } = setup(doc);
  drive.place(net.edges[0], lane, 900); drive.command("drive", { mph: 50 });
  approach(sim, drive, 70);
  const r = ask ? drive.command(...ask) : null;
  run(sim, drive, 12);
  return { r, drive, street: drive.state().street, cls: drive.car.e.cls };
}

test("03: take_exit inside the window from the exit lane leaves; from a lane that does not serve the ramp it is missed, the lane not reached", () => {
  const ok = toGore(gore(), 0, ["take_exit", {}]);
  assert.equal(ok.r.ok, true, "asked inside the window");
  assert.equal(ok.cls, "motorway_link", "off at the exit");
  assert.equal(ok.drive.missed.length, 0);
  assert.equal(ok.drive.gores[0].went, "ramp"); assert.deepEqual(ok.drive.gores[0].exitLanes, [0]);
  const no = toGore(gore(), 2, ["take_exit", {}]);
  assert.equal(no.r.ok, true, "asked inside the window, as before");
  assert.equal(no.cls, "motorway", "on along the freeway: the lane decided");
  assert.equal(no.drive.car.lane, 2, "and it never changed lane by itself");
  assert.equal(no.drive.missed.length, 1);
  assert.equal(no.drive.missed[0].intent, "exit"); assert.equal(no.drive.missed[0].laneNotReached, true);
  assert.deepEqual(no.drive.missed[0].gore, { lane: 2, exitLanes: [0], onlyLanes: [] });
  assert.equal(no.drive.gores[0].went, "through"); assert.equal(no.drive.gores[0].lane, 2);
});

test("03: a car in a lane only for the ramp leaves without take_exit, and even asked to keep left; in a lane that goes both ways it keeps to the freeway unless asked", () => {
  const only = toGore(gore({ beyond: 3 }), 0, null);
  assert.equal(only.cls, "motorway_link", "the exit-only lane leaves, nothing asked");
  assert.equal(only.drive.missed.length, 0, "nothing asked, nothing missed");
  const kept = toGore(gore({ beyond: 3 }), 0, ["turn", { direction: "keep_left" }]);
  assert.equal(kept.cls, "motorway_link", "the lane wins over the ask");
  assert.equal(kept.drive.missed.length, 1); assert.equal(kept.drive.missed[0].intent, "keep_left"); assert.equal(kept.drive.missed[0].laneNotReached, true);
  const both = toGore(gore(), 0, null);
  assert.equal(both.cls, "motorway", "a lane that goes both ways: on along the freeway with nothing asked");
  assert.equal(both.drive.gores[0].went, "through");
});

test("03: gore_rule ask, the old rule for comparison: take_exit inside the window leaves from any lane", () => {
  const { net, sim, drive } = setup(gore());
  assert.equal(drive.setGoreRule("ask"), "ask");
  drive.place(net.edges[0], 2, 900); drive.command("drive", { mph: 50 });
  approach(sim, drive, 70);
  assert.equal(drive.command("take_exit", {}).ok, true);
  run(sim, drive, 12);
  assert.equal(drive.car.e.cls, "motorway_link"); assert.equal(drive.missed.length, 0); assert.equal(drive.gores.length, 0, "no gore decided by the lane");
});
