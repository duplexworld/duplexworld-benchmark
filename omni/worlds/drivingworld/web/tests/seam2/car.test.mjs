// C07, Seam 2: the car without a page . The driver's commands on hand-made roads in the
// build's block format (the engine drives the car; what is checked is where it went and how fast, measured from
// outside), the car's systems against the figures the research gives (docs/research/car.md), the routes against
// routes checked by hand on the frozen map, every assistant tool changing the car's state.
//
//cd web && node --test tests/seam2/car.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { createSignalClock } from "../../src/real/signals.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";
import { createDrive } from "../../src/car/drive.js";
import { CAR, GLASS } from "../../src/car/spec.js";
import { buildBody } from "../../src/car/body.js";
import * as THREE from "three";
import { createSystems, dewPoint } from "../../src/car/systems.js";
import { parseGraph, placeIndex, routeTo, nearestLink, instructions, routeOptions, isFreeway } from "../../src/car/route.js";
import { createNav } from "../../src/car/nav.js";
import { createTools, ASSISTANT_TOOLS, SCREEN_PANELS } from "../../src/car/tools.js";
import { screenControls, SCREEN_PLACES } from "../../src/car/bigscreen.js";
import { DRIVER_COMMANDS } from "../../src/car/drive.js";
import { TRACKS, nextIndex, previousIndex } from "../../src/car/music.js";

const MPH = 0.44704;
const kinds = { spec: { ...Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus }])), ego: { L: CAR.length, W: CAR.width, vmax: 31, accel: 2.4, bus: false } } };
export const HERE = dirname(fileURLToPath(import.meta.url));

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
// a crossing at (0, 0): from the west (link 0, two lanes) straight on east (1), right turning south (2: z south), left
// turning north (3); each way off runs 300 m to its end
function crossing({ signal = false, mph = 25 } = {}) {
  const groups = [{ key: "EW", rank: 3, mph, links: [0], dir: [1, 0], wave: null, role: "major" }, { key: "NS", rank: 1, mph, links: [4], dir: [0, 1], wave: null, role: "minor" }];
  return { block: [0, 0], zebras: [],
    nodes: [node(0, 0, 0, groups, signal ? "signal" : "yield"), node(1, -400, 0), node(2, 300, 0), node(3, 0, 300), node(4, 0, -300), node(5, 0, -300)],
    links: [
      link(0, 1, 0, [[-400, 0], [-8, 0]], { lanes: 2, mph, group: "EW", moves: [{ to: 1, type: "straight" }, { to: 2, type: "right" }, { to: 3, type: "left" }] }),
      link(1, 0, 2, [[8, 0], [300, 0]], { lanes: 2, mph, name: "EAST ST" }),
      link(2, 0, 3, [[0, 8], [0, 300]], { mph, name: "SOUTH ST" }),
      link(3, 0, 4, [[0, -8], [0, -300]], { mph, name: "NORTH ST" }),
      link(4, 5, 0, [[0, -300], [0, -8]], { mph, group: "NS", moves: [{ to: 1, type: "left" }] }),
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
const env = (clock = null) => ({ now: clock ? clock.time : 0, light: clock ? (n, g) => clock.light(n, g) : null, busy: null, bodies: () => 0 });
function run(sim, drive, seconds, clock = null, each = null) {
  for (let i = 0; i < seconds * 30; i++) { sim.step(1 / 30, env(clock)); drive.update(); clock?.advance(1 / 30); each?.(i / 30); }
}

test("the driver's car drives on at the speed asked, never over the posted limit", () => {
  const { net, sim, drive } = setup(crossing({ mph: 25 }));
  assert.ok(drive.place(net.edges[0], 0, 40));
  let top = 0;
  drive.command("drive", { mph: 50 });
  run(sim, drive, 12, null, () => { top = Math.max(top, drive.car.v); });
  assert.ok(top <= 25 * MPH + 1e-6, `${(top / MPH).toFixed(1)} mph on a 25 mph street`);
  assert.ok(top > 22 * MPH, "it gets up to the limit");
  const r = drive.command("drive", { mph: 15 });
  assert.ok(r.ok);
  run(sim, drive, 8);
  assert.ok(Math.abs(drive.car.v - 15 * MPH) < 0.6, `${(drive.car.v / MPH).toFixed(1)} mph after asking 15`);
});

test("a driver who does not keep to the limit (keepsLimit false, the Speed limit tasks) goes at the speed asked, over the limit; the default still keeps it", () => {
  const { net, sim, drive } = setup(crossing({ mph: 25 }));
  assert.ok(drive.place(net.edges[0], 0, 40, undefined, { keepsLimit: false, limitShown: false }));
  assert.equal(drive.state().keepsLimit, false);
  assert.equal(drive.state().limitShown, false);
  const tools = createTools({ systems: createSystems({ seed: 9 }), nav: { search: () => [], state: () => ({ active: false }) }, car: () => drive.state(), now: () => sim.time });
  const st = tools.call("get_car_state", {});
  assert.ok(st.ok && st.car && !("limitMph" in st.car), "get_car_state leaves the limit out: only the roadside sign shows it");
  const r = drive.command("drive", { mph: 35 });
  assert.match(r.note, /35 mph, over the limit here \(25 mph\)/);
  let top = 0;
  run(sim, drive, 12, null, () => { top = Math.max(top, drive.car.v); });
  assert.ok(top > 33 * MPH && top <= 35 * MPH + 1e-6, `${(top / MPH).toFixed(1)} mph asked 35 on a 25 mph street`);
  drive.command("slow_down", { mph: 25 });
  run(sim, drive, 8);
  assert.ok(Math.abs(drive.car.v - 25 * MPH) < 0.6, `${(drive.car.v / MPH).toFixed(1)} mph after the warning, asked 25`);
  assert.ok(drive.place(net.edges[0], 0, 40));
  assert.equal(drive.state().keepsLimit, true, "a new start keeps the law unless told");
});

// C11b: on until the car's front is this near its junction's line, inside the turn window (src/car/drive.js)
function approach(sim, drive, m = 20) {
  for (let i = 0; i < 9000 && !drive.state().inJunction && drive.state().toJunctionM > m; i++) run(sim, drive, 1 / 30);
}

test("turn left, turn right, straight on: it takes the move asked at the junction, asked inside the turn window", () => {
  for (const [dir, want] of [["right", "SOUTH ST"], ["left", "NORTH ST"], ["straight", "EAST ST"]]) {
    const { net, sim, drive } = setup(crossing());
    drive.place(net.edges[0], dir === "left" ? 1 : 0, 250);
    drive.command("drive", { mph: 25 });
    approach(sim, drive);
    assert.equal(drive.command("turn", { direction: dir }).ok, true, `${dir}: asked ${drive.state().toJunctionM} m before the line`);
    run(sim, drive, 30);
    assert.equal(drive.state().street, want, dir);
    assert.equal(drive.car.ego.done.length, 1, `${dir}: one intent used`);
  }
  // no intent: straight on
  const { net, sim, drive } = setup(crossing());
  drive.place(net.edges[0], 0, 250); drive.command("drive", { mph: 25 });
  run(sim, drive, 30);
  assert.equal(drive.state().street, "EAST ST");
});

test("change lane: it moves over when the gap is safe; there is no lane past the kerb or the far side", () => {
  const { net, sim, drive } = setup(crossing());
  drive.place(net.edges[0], 0, 60);
  drive.command("drive", { mph: 25 });
  run(sim, drive, 2);
  assert.equal(drive.command("change_lane", { direction: "right" }).ok, false, "no lane to the right of the kerb lane");
  assert.ok(drive.command("change_lane", { direction: "left" }).ok);
  run(sim, drive, 6);
  assert.equal(drive.car.lane, 1, "in the left lane");
  assert.ok(Math.abs(drive.car.lat - net.edges[0].lanes[1]) < 0.1, "across it");
  assert.equal(drive.command("change_lane", { direction: "left" }).ok, false, "no lane further left");
});

test("stop, pull over, park, emergency stop", () => {
  {
    const { net, sim, drive } = setup(crossing());
    drive.place(net.edges[0], 1, 40); drive.command("drive", { mph: 25 }); run(sim, drive, 8);
    const s0 = drive.car.s, v0 = drive.car.v;
    drive.command("stop"); run(sim, drive, 12);
    assert.ok(drive.car.v < 0.05, "stopped");
    // a gentle stop: about v^2 / 2b with the planned 2 m/s2 (no harder than 3.4, the research's normal braking)
    assert.ok(drive.car.s - s0 > v0 * v0 / (2 * 3.4), `stopped in ${(drive.car.s - s0).toFixed(1)} m from ${v0.toFixed(1)} m/s`);
  }
  {
    const { net, sim, drive } = setup(crossing());
    drive.place(net.edges[0], 1, 40); drive.command("drive", { mph: 25 }); run(sim, drive, 4);
    drive.command("pull_over"); run(sim, drive, 20);
    assert.equal(drive.car.lane, 0, "in the kerb lane"); assert.ok(drive.car.v < 0.05, "stopped at the kerb");
  }
  {
    const { net, sim, drive } = setup(crossing());
    drive.place(net.edges[0], 0, 40); drive.command("drive", { mph: 25 }); run(sim, drive, 4);
    drive.command("park"); run(sim, drive, 20);
    assert.equal(drive.state().gear, "P"); assert.equal(drive.state().parked, true);
  }
  {
    const { net, sim, drive } = setup(crossing());
    const hazards = { state: { lights: { hazard: false } } };
    const d2 = createDrive(sim, { kind: "ego", systems: /** @type {any} */ (hazards) });
    d2.place(net.edges[0], 0, 40); d2.command("drive", { mph: 25 });
    run(sim, d2, 8);
    const v0 = d2.car.v; let hardest = 0, prev = v0;
    d2.command("emergency_stop");
    run(sim, d2, 4, null, () => { hardest = Math.max(hardest, (prev - d2.car.v) * 30); prev = d2.car.v; });
    assert.ok(d2.car.v < 0.05 && hardest > 6, `braked at ${hardest.toFixed(1)} m/s2`);
    assert.ok(hardest <= 9 + 1e-6, "never past the engine's 9 m/s2");
    assert.equal(hazards.state.lights.hazard, true);
  }
});

test("asked to turn right from the far lane with the kerb lane a standing queue, it does not wait for ever: it goes on straight", () => {
  const { net, sim, drive } = setup(crossing());
  // the kerb lane (0) full of cars all but stopped, from 120 m out to the line
  for (let s = 260; s < 392; s += 7) sim.spawnAt("sedan", net.edges[0], 0, s, { vmax: 0.01, top: 0.01 });
  assert.ok(drive.place(net.edges[0], 1, 300));
  drive.command("drive", { mph: 25 });
  approach(sim, drive);
  assert.equal(drive.command("turn", { direction: "right" }).ok, true);
  run(sim, drive, 12);
  assert.equal(drive.state().street, "R0", "still waiting for a gap");
  run(sim, drive, 40);
  assert.equal(drive.state().street, "EAST ST", `gone on straight: ${drive.state().street}, waiting for ${drive.state().waiting}`);
});

// C11b (the turn window, config/world.yaml call.turn_window_m): a turn asked for before the
// window does nothing and the car goes straight on; asked inside it, it is taken; each ask logged inside or not, and a
// junction passed after an ask only before the window a miss
test("the turn window: asked 60 m before the line nothing happens and the car goes straight on; asked inside it the car turns", () => {
  {
    const { net, sim, drive } = setup(crossing());
    drive.place(net.edges[0], 0, 250); drive.command("drive", { mph: 25 });
    approach(sim, drive, 60);
    const r = drive.command("turn", { direction: "right" });
    assert.equal(r.ok, false); assert.match(r.note, /nothing happens/);
    run(sim, drive, 30);
    assert.equal(drive.state().street, "EAST ST", "straight on");
    assert.equal(drive.asked.length, 1); assert.equal(drive.asked[0].inside, false);
    assert.equal(drive.missed.length, 1, "the junction passed: a miss"); assert.equal(drive.missed[0].neverInside, true);
  }
  {
    const { net, sim, drive } = setup(crossing());
    assert.equal(drive.setWindow(30), 30);
    drive.place(net.edges[0], 0, 250); drive.command("drive", { mph: 25 });
    approach(sim, drive, 25);
    assert.equal(drive.command("turn", { direction: "right" }).ok, true);
    run(sim, drive, 30);
    assert.equal(drive.state().street, "SOUTH ST");
    assert.equal(drive.asked[0].inside, true); assert.equal(drive.missed.length, 0);
    assert.ok(drive.asked[0].toLineM <= 30);
  }
});

//us101-south c11b_text_1 (Hayes Street at the chunk's edge): a link with no way on is no junction. A turn
// asked for at its end does nothing and says so; asked as before, it was taken, and the car stood there told it turned
test("at the end of a road with no way on, a turn asked for is no turn: nothing happens, and the car says the road ends", () => {
  const doc = crossing();
  doc.links[0].moves = [];
  const { net, sim, drive } = setup(doc);
  drive.place(net.edges[0], 0, 300); drive.command("drive", { mph: 25 });
  run(sim, drive, 30);
  assert.match(drive.state().waiting, /end of the road/);
  assert.ok(drive.state().toChoiceM <= 30, "within the window of the line");
  const r = drive.command("turn", { direction: "left", onto: "North Street" });
  assert.equal(r.ok, false); assert.match(r.note, /road ends here/);
  assert.equal(drive.state().intent, null);
  assert.equal(drive.asked.at(-1).inside, false);
});

test("at a junction with no way straight on, without a command it waits at the line for its driver", () => {
  const doc = crossing();
  doc.links[0].moves = doc.links[0].moves.filter(m => m.type !== "straight");
  const { net, sim, drive } = setup(doc);
  drive.place(net.edges[0], 0, 300); drive.command("drive", { mph: 25 });
  run(sim, drive, 20);
  assert.ok(drive.car.v < 0.05 && drive.car.e === net.edges[0], "waiting at the line");
  assert.match(drive.state().waiting, /driver/);
  drive.command("turn", { direction: "right" });
  run(sim, drive, 20);
  assert.equal(drive.state().street, "SOUTH ST");
});

test("a link longer than the roads' window (a bridge span): its way on comes into the window and the car drives on", () => {
  // two blocks: a 1.5 km span (link 0) whose way on (link 1) is only in the second block, loaded once the car is on it
  const span = { block: [0, 0], zebras: [], nodes: [node(0, 0, 0), node(1, -1500, 0)],
    links: [link(0, 1, 0, [[-1500, 0], [0, 0]], { mph: 50, cls: "motorway", stop: 0, moves: [{ to: 1, type: "straight" }] })] };
  const beyond = { block: [1, 0], zebras: [], nodes: [node(0, 0, 0), node(2, 600, 0)],
    links: [link(1, 0, 2, [[0, 0], [600, 0]], { mph: 50, cls: "motorway", name: "BEYOND" })] };
  const roads = createRoadBlocks();
  roads.add("0", span);
  const net = roads.window(["0"]);
  assert.equal(net.edges[0].moves.length, 0, "the way on is beyond this window");
  const sim = createSim(net, { rnd: seeded(1), kinds, crosswalks: 1 });
  const drive = createDrive(sim, { kind: "ego" });
  drive.place(net.edges[0], 0, 100); drive.command("drive", { mph: 50 });
  run(sim, drive, 10);
  assert.match(drive.state().waiting, /end of the road/);
  roads.add("1", beyond);
  sim.rebind(roads.window(["0", "1"]));
  run(sim, drive, 120);
  assert.equal(drive.state().street, "BEYOND", `${drive.state().street}, waiting for ${drive.state().waiting}`);
});

test("a ramp solved closer than 2 m over the road under it: a car fits under by its height (rules.bodyHeights), and is held without the rule", () => {
  // two roads one over the other in plan: the street on the ground, a ramp 1.9 m above it (C04's level gaps: the I-880
  // ramp over West Grand Avenue); a sedan stands on the street, the driver's car comes along the ramp
  const doc = { block: [0, 0], zebras: [], nodes: [node(0, -200, 0), node(1, 200, 0), node(2, -200, 0.01), node(3, 200, 0.01)],
    links: [link(0, 0, 1, [[-200, 0], [200, 0]], { mph: 25, name: "STREET" }),
      link(1, 2, 3, [[-200, 0], [200, 0]], { mph: 25, name: "RAMP", cls: "motorway_link", y: [1.9, 1.9], dy: [null, null] })] };
  const hk = { spec: Object.fromEntries(Object.entries(kinds.spec).map(([k, v]) => [k, { ...v, H: KINDS[k]?.size[2] ?? CAR.height }])) };
  for (const on of [true, false]) {
    const roads = createRoadBlocks();
    roads.add("0", doc);
    const net = roads.window(["0"]);
    if (!on) net.rules = { ...net.rules, bodyHeights: false };
    const sim = createSim(net, { rnd: seeded(3), kinds: hk, crosswalks: 1 });
    const parked = sim.spawnAt("sedan", net.edges[0], 0, 120, { vmax: 0.01, top: 0.01 }); // (creeping, all but stopped)
    assert.ok(parked);
    const drive = createDrive(sim, { kind: "ego" });
    assert.ok(drive.place(net.edges[1], 0, 60));
    drive.command("drive", { mph: 25 });
    run(sim, drive, 25);
    if (on) assert.ok(drive.car.s > 160, `under the ramp the street's sedan is no obstacle: the car is at ${drive.car.s.toFixed(0)} m`);
    else assert.ok(drive.car.s < 120, `without the rule it stands behind the sedan below: ${drive.car.s.toFixed(0)} m`);
  }
});

test("a ramp's line clear of the through lanes is worked out from the through links the window holds, and given back without them", () => {
  // a ramp (block 0) joining a road at node 0, the road coming in on block 1's link: with the road in the window the
  // ramp's line pulls back clear of its lane (rules.mergeClear); without it, the build's own line again
  const ramp = { block: [0, 0], zebras: [], nodes: [node(0, 0, 0), node(1, -150, 12), node(3, 200, 0)],
    links: [link(0, 1, 0, [[-150, 12], [-60, 4], [-1, 0]], { mph: 35, giveWay: true, stop: 2, moves: [{ to: 2, type: "straight" }] }),
      link(2, 0, 3, [[1, 0], [200, 0]], { mph: 50 })] };
  const road = { block: [1, 0], zebras: [], nodes: [node(0, 0, 0), node(2, -300, 0)],
    links: [link(1, 2, 0, [[-300, 0], [-1, 0]], { mph: 50, moves: [{ to: 2, type: "straight" }] })] };
  const roads = createRoadBlocks();
  roads.add("0", ramp);
  const alone = roads.window(["0"]).edges.find(e => e.id === "L0").sStop;
  roads.add("1", road);
  const merged = roads.window(["0", "1"]).edges.find(e => e.id === "L0").sStop;
  assert.ok(merged < alone - 5, `pulled back clear of the road's lane: ${alone.toFixed(1)} m, then ${merged.toFixed(1)} m`);
  assert.equal(roads.window(["0", "1"]).edges.find(e => e.id === "L0").sStop, merged, "the same links, the same line");
  roads.drop("1");
  assert.equal(roads.window(["0"]).edges.find(e => e.id === "L0").sStop, alone, "the build's own line, with the road gone");
});

test("it stops at a red light whatever its driver asks, and goes on the green", () => {
  const doc = crossing({ signal: true });
  const { net, sim, drive } = setup(doc);
  const clock = createSignalClock();
  clock.sync(net);
  drive.place(net.edges[0], 0, 200); drive.command("drive", { mph: 25 });
  let reds = 0, through = false;
  const was = { e: net.edges[0] };
  run(sim, drive, 120, clock, () => {
    const v = drive.car;
    if (!through && v.turn) {
      through = true;
      if (!clock.light(0, "EW", clock.time - 1 / 30)?.go && !clock.light(0, "EW", clock.time - 0.5)?.go) reds++;
    }
    was.e = v.e;
  });
  assert.ok(through, "through the junction in two minutes");
  assert.equal(reds, 0);
});

// ---- the car's systems (src/car/systems.js) against the research's figures ------------------------------------------

// strokes a minute, counted from the wipers' angle (a stroke: out from parked and back)
function strokesPerMinute(sys, seconds = 60) {
  let n = 0, up = false;
  for (let i = 0; i < seconds * 30; i++) {
    sys.step(1 / 30, { speed: 10 });
    if (sys.state.wiperAngle > 0.9 && !up) { up = true; n++; }
    if (sys.state.wiperAngle < 0.1) up = false;
  }
  return n * 60 / seconds;
}

test("the wipers: two speeds FMVSS 104 allows (one at least 45 a minute, at least 15 apart), intermittent waits its pause", () => {
  const sys = createSystems({ seed: 1, weather: { rain: 0.5 } });
  sys.state.wipers.mode = "low";
  const low = strokesPerMinute(sys);
  sys.state.wipers.mode = "high";
  const high = strokesPerMinute(sys);
  sys.state.wipers.mode = "intermittent"; sys.state.wipers.intervalS = 6;
  const inter = strokesPerMinute(sys);
  assert.ok(high >= 45, `high ${high}`);
  assert.ok(low >= 20 && high - low >= 15, `low ${low}, high ${high}`);
  // NHTSA's measured cars: low 42 to 54, high 61 to 84 (docs/research/car.md section 6)
  assert.ok(low >= 42 && low <= 54 && high >= 61 && high <= 84, `low ${low}, high ${high}`);
  assert.ok(inter > 4 && inter < 10, `intermittent with a 6 s pause: ${inter} a minute`);
});

test("rain covers the windscreen; the wipers clear what they sweep", () => {
  const off = createSystems({ seed: 2, weather: { rain: 0.8 } }), on = createSystems({ seed: 2, weather: { rain: 0.8 } });
  on.state.wipers.mode = "low";
  for (let i = 0; i < 30 * 40; i++) { off.step(1 / 30, { speed: 12 }); on.step(1 / 30, { speed: 12 }); }
  assert.ok(off.state.cabin.rainCover > 0.5, `wipers off: ${off.state.cabin.rainCover} of the glass wet`);
  assert.ok(on.state.cabin.rainCover < off.state.cabin.rainCover * 0.6, `wipers on: ${on.state.cabin.rainCover}`);
  const cells = on.cells;
  // where the drawn arms reach (GLASS: the body's arms and the drops share it) the glass is clearer than where they
  // do not: the top corners stay as wet as with the wipers off
  const reach = (i, j) => GLASS.wipers.pivots.some((f, k) => {
    const x = (i + 0.5) / cells * GLASS.width - f * GLASS.width, y = (1 - (j + 0.5) / cells) * GLASS.length + GLASS.wipers.below;
    return Math.hypot(x, y) < GLASS.wipers.arms[k] && Math.atan2(y, x) <= GLASS.wipers.arcRad;
  });
  let inW = 0, inN = 0, outW = 0, outN = 0;
  for (let j = 0; j < cells; j++) for (let i = 0; i < cells; i++) {
    if (reach(i, j)) { inN++; inW += on.drops[j * cells + i] > 0.3 ? 1 : 0; } else { outN++; outW += on.drops[j * cells + i] > 0.3 ? 1 : 0; }
  }
  assert.ok(inN > 0.3 * cells * cells && outN > 0.1 * cells * cells, `${inN} cells swept, ${outN} not`);
  assert.ok(inW / inN < 0.5 * (outW / outN), `wet where swept ${(inW / inN).toFixed(2)}, where not ${(outW / outN).toFixed(2)}`);
  // and no rain, no drops
  const dry = createSystems({ seed: 2 });
  for (let i = 0; i < 30 * 20; i++) dry.step(1 / 30, { speed: 12 });
  assert.equal(dry.state.cabin.rainCover, 0);
});

test("the drawn wiper arms and the glass they clear agree: where each arm lies at a point of its stroke, the stroke dried the glass", () => {
  // the arms from the car's own meshes (src/car/body.js), posed along their stroke; each point along them put on the
  // windscreen's layer the cabin draws (across from the left, up the rake from the cowl); the drops there after a stroke
  const body = buildBody(CAR);
  const foot = new THREE.Vector3(CAR.cowlX, CAR.beltline, 0);
  const up = new THREE.Vector3(CAR.roofFrontX - CAR.cowlX, CAR.height - CAR.beltline, 0).normalize();
  const sys = createSystems({ seed: 5 });
  sys.state.wipers.mode = "low";
  sys.drops.fill(1);
  for (let i = 0; i < 30 * 1.3; i++) sys.step(1 / 30, { speed: 10 }); // (one stroke, 48 a minute, out and back)
  const cells = sys.cells;
  let looked = 0;
  for (const a of [0.15, 0.5, 0.85]) {
    body.pose({ wiperAngle: a });
    body.group.updateMatrixWorld(true);
    body.wipers.forEach((pivot, k) => {
      for (const f of [0.4, 0.75]) {
        const p = new THREE.Vector3(0, 0, GLASS.wipers.arms[k] * f).applyMatrix4(pivot.matrixWorld);
        const across = p.z + GLASS.width / 2, along = p.clone().sub(foot).dot(up);
        const i = Math.floor(across / GLASS.width * cells), j = Math.floor((1 - along / GLASS.length) * cells);
        if (i < 0 || i >= cells || j < 0 || j >= cells) continue;
        looked++;
        assert.ok(sys.drops[j * cells + i] < 0.3, `arm ${k} at ${a} of its stroke, ${f} along it: cell ${i}, ${j} still wet`);
      }
    });
  }
  assert.ok(looked >= 10, `${looked} points of the arms on the glass`);
});

test("a cold wet day mists the screen; the defroster clears it, the AC with a fan dries it", () => {
  const wet = { rain: 0.6, fog: 0.5, tempC: 6, humidity: 0.95 };
  const a = createSystems({ seed: 3, weather: wet });
  // (the dew point of 20 C air at 80 percent is about 16.4 C: the Magnus formula's own check)
  assert.ok(Math.abs(dewPoint(20, 0.8) - 16.4) < 0.3);
  a.state.cabin.tempC = 20; a.state.cabin.humidity = 0.9; a.state.climate.ac = false; a.state.climate.fan = 1;
  for (let i = 0; i < 30 * 180; i++) a.step(1 / 30, { speed: 8 });
  assert.ok(a.state.cabin.glassFog > 0.5, `misted: ${a.state.cabin.glassFog}`);
  a.state.climate.defrostFront = true; a.state.climate.fan = 5;
  let t = 0;
  while (a.state.cabin.glassFog > 0.05 && t < 300) { a.step(1 / 30, { speed: 8 }); t += 1 / 30; }
  assert.ok(t < 90, `the defroster cleared it in ${t.toFixed(0)} s`);
});

test("the cabin soaks in the sun as McLaren, Null and Quinn measured; the AC pulls it down as fast as the published tests; without AC it cannot cool below outside", () => {
  // parked in full sun for an hour: about 22 C over the outside air (40 F, McLaren, Null and Quinn, 2005), 80 percent
  // of it in the first 30 minutes
  const sun = createSystems({ seed: 4, weather: { tempC: 30, sun: 1 } });
  sun.state.climate.power = false; sun.state.cabin.tempC = 30;
  for (let i = 0; i < 30 * 1800; i++) sun.step(1 / 30, { speed: 0 });
  const half = sun.state.cabin.tempC - 30;
  for (let i = 0; i < 30 * 1800; i++) sun.step(1 / 30, { speed: 0 });
  const hour = sun.state.cabin.tempC - 30;
  assert.ok(hour > 18 && hour < 24, `${hour.toFixed(1)} C over the outside after an hour`);
  assert.ok(half / hour > 0.72 && half / hour < 0.9, `${(100 * half / hour).toFixed(0)} percent of it in the first 30 min`);
  // the AC from a 56.5 C soak to within 2 C of 25 C: between the measured 14 min (to 27 C, Lahimer and others, 2018)
  // and the simulated 27 min (to 25 C, Nunes, 2023)
  const hot = { tempC: 32, sun: 0.8 };
  const ac = createSystems({ seed: 4, weather: hot }), fan = createSystems({ seed: 4, weather: hot });
  for (const s of [ac, fan]) { s.state.cabin.tempC = 56.5; s.state.climate.setC.driver = 25; s.state.climate.fan = 7; }
  ac.state.climate.ac = true; fan.state.climate.ac = false;
  let t = 0;
  while (ac.state.cabin.tempC > 27 && t < 3600) { ac.step(1 / 30, { speed: 14 }); fan.step(1 / 30, { speed: 14 }); t += 1 / 30; }
  assert.ok(t > 14 * 60 && t < 27 * 60, `the AC took ${(t / 60).toFixed(1)} min`);
  assert.ok(fan.state.cabin.tempC > 32, `no AC: ${fan.state.cabin.tempC.toFixed(1)} C, not below the outside 32 C`);
  // and a zero step changes nothing
  const was = ac.state.cabin.tempC;
  ac.step(0, { speed: 0 });
  assert.equal(ac.state.cabin.tempC, was);
});

test("lamps: headlights on auto with the wipers running (CVC 24400(b)), indicators at 60 to 120 flashes a minute (FMVSS 108)", () => {
  const sys = createSystems({ seed: 5 });
  sys.step(1 / 30);
  assert.equal(sys.state.lights.on, false, "a dry day: off");
  sys.state.wipers.mode = "low"; sys.step(1 / 30);
  assert.equal(sys.state.lights.on, true, "wipers on: headlights on");
  let flips = 0, was = sys.state.flash;
  for (let i = 0; i < 30 * 60; i++) { sys.step(1 / 30); if (sys.state.flash && !was) flips++; was = sys.state.flash; }
  assert.ok(flips >= 60 && flips <= 120, `${flips} flashes a minute`);
});

// ---- navigation (src/car/route.js, nav.js) on the built network ------------------------------------------------------

const ROOT = resolve(HERE, "../../..");
const yaml = readFileSync(resolve(ROOT, "config/world.yaml"), "utf8");
const PAGE = resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]);
const routeBuilt = existsSync(resolve(PAGE, "data/route/graph.bin"));
let G = null, P = null, LINKS = null;
function navData() {
  if (G) return { g: G, places: P, links: LINKS };
  const b = readFileSync(resolve(PAGE, "data/route/graph.bin"));
  G = parseGraph(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));
  P = placeIndex(JSON.parse(readFileSync(resolve(PAGE, "data/route/places.json"), "utf8")));
  return { g: G, places: P, links: LINKS };
}
// the network's own links (the C06 build, checked against the frozen map's one-way tags by tests/test_moving.py): a
// route's links must be these, each joined to the next by a move the network has
function networkLinks(ids) {
  const want = new Set(ids), out = new Map(), index = JSON.parse(readFileSync(resolve(PAGE, "data/index.json"), "utf8"));
  for (const b of index.network.blocks) {
    const doc = JSON.parse(readFileSync(resolve(PAGE, "data", index.network.dir, b.file), "utf8"));
    for (const L of doc.links) if (want.has(L.index)) out.set(L.index, L);
    if (out.size === want.size) break;
  }
  return out;
}
const streetsOf = (g, r) => r.links.map(i => g.names[g.name[i]]).filter((n, i, a) => n && n !== a[i - 1]);

test("place search: the map's own names, crossings of two streets, the landmarks config names with their sources", { skip: !routeBuilt && "no route data here" }, () => {
  const { places } = navData();
  const near = [385.75, 320.82];
  assert.equal(places.search("Coit Tower", near)[0].name, "Coit Tower");
  // (a spoken name one letter off, as a Live model transcribes it, still finds the place)
  assert.equal(places.search("Tony Rembe Theater", near)[0].name, "Toni Rembe Theater");
  assert.equal(places.search("Coit Towr", near)[0].name, "Coit Tower");
  assert.ok(places.search("Market and 4th", near)[0].metres < 30, "Market and 4th by the spot of that name");
  assert.equal(places.search("Oakland City Hall", near)[0].city, "Oakland");
  assert.match(places.search("ferry building", near)[0].name, /Ferry Building/);
  assert.equal(places.search("lake merritt")[0].kind, "water");
  assert.deepEqual(places.search("zzqx nowhere"), []);
});

test("place search: a kind of place (\"gas station\", \"find me gas\") gives the nearest of that kind, not a far name match", { skip: !routeBuilt && "no route data here" }, () => {
  const { places } = navData();
  const oakland = [12243.0, -1750.0];   // Broadway and 14th Street, the Low on fuel tasks' start
  for (const q of ["gas station", "Find me gas", "the nearest fuel station", "petrol", "gas stations"]) {
    const r = places.search(q, oakland);
    assert.ok(r.length > 0 && r.every(p => p.kind === "fuel station"), `${q}: fuel stations only`);
    assert.ok(r[0].metres < 2000, `${q}: the nearest is round the corner (${r[0].name}, ${r[0].metres} m), not in San Jose`);
    assert.ok(r.every((p, i) => !i || p.metres >= r[i - 1].metres), `${q}: nearest first`);
  }
  assert.equal(places.search("Jack London Square", oakland)[0].city, "Oakland", "a name search is unchanged");
});

// routes checked by hand on the map: the streets in the order a driver goes, read off OSM's map of downtown San
// Francisco (one-way 4th Street south from Market, Folsom east, 3rd Street north becoming Kearny at Market, Broadway
// west, Stockton north, Filbert east), and across the Bay Bridge eastbound on its lower deck (C05's published decks)
test("routes: Market and 4th to Coit Tower by the one-way streets; to Oakland over the Bay Bridge's lower deck", { skip: !routeBuilt && "no route data here" }, () => {
  const { g, places } = navData();
  const from = nearestLink(g, 385.75, 320.82, 60);
  const coit = places.search("Coit Tower")[0];
  const r = routeTo(g, from, nearestLink(g, coit.xz[0], coit.xz[1], 300));
  assert.ok(r, "a route");
  const streets = streetsOf(g, r);
  const hand = ["04TH ST", "FOLSOM ST", "03RD ST", "KEARNY ST", "BROADWAY", "STOCKTON ST", "FILBERT ST"];
  let k = 0;
  for (const s of streets) if (s === hand[k]) k++;
  assert.equal(k, hand.length, `in order: ${streets.join(", ")}`);
  assert.ok(r.metres > 2500 && r.metres < 5000, `${Math.round(r.metres)} m (1.9 km as the crow flies)`);
  // every link the network's, every step a move it allows
  const L = networkLinks(r.links.map(i => g.link[i]));
  for (let i = 0; i + 1 < r.links.length; i++) {
    const a = L.get(g.link[r.links[i]]), b = g.link[r.links[i + 1]];
    assert.ok(a.moves.some(m => m.to === b), `${a.index} to ${b}`);
  }
  // to Oakland City Hall: the I-80 bridge, eastbound, on the lower deck of the west spans
  const oak = places.search("Oakland City Hall")[0];
  const r2 = routeTo(g, from, nearestLink(g, oak.xz[0], oak.xz[1], 300));
  const L2 = networkLinks(r2.links.map(i => g.link[i]));
  const decks = new Set([...L2.values()].map(q => q.deck).filter(Boolean));
  assert.ok(decks.has("lower") && !decks.has("upper"), `decks ${[...decks]}`);
  assert.ok(r2.metres > 14000 && r2.metres < 20000, `${Math.round(r2.metres)} m`);
  const steps = instructions(g, r2.links);
  assert.ok(steps.some(s => s.type === "exit"), "an exit off the freeway");
  assert.ok(steps.some(s => s.type === "merge"), "a merge onto it");
});

test("navigation: the next turn counts down as the car goes; a missed turn and a closure each make a new route", { skip: !routeBuilt && "no route data here" }, () => {
  const { g, places } = navData();
  const nav = createNav({ graph: g, places });
  const coit = places.search("Coit Tower")[0];
  const from = nearestLink(g, 385.75, 320.82, 60);
  const r = nav.setDestination(coit, g.link[from]);
  assert.ok(r.ok && r.km > 2);
  // the car along its route: the next instruction's distance falls as it goes
  const links = nav.route.links.slice();
  const at = (k, s) => { const i = links[k]; return { link: g.link[i], s, x: g.pts[i * 6 + 2], z: g.pts[i * 6 + 3] }; };
  nav.update(at(0, 0));
  const d0 = nav.state().next.inM;
  nav.update(at(0, g.len[links[0]] * 0.8));
  assert.ok(nav.state().next.inM < d0, "nearer the turn");
  // a missed turn: the car on a link not on the route (the straight on where the route turned)
  const turnAt = nav.steps.find(s => s.type === "left" || s.type === "right");
  const before = links[turnAt.index - 1];
  let wrong = -1;
  for (let m = g.first[before]; m < g.first[before + 1]; m++) if (g.moveTo[m] !== links[turnAt.index]) { wrong = g.moveTo[m]; break; }
  assert.ok(wrong >= 0);
  nav.update({ link: g.link[wrong], s: 5, x: g.pts[wrong * 6], z: g.pts[wrong * 6 + 1] });
  assert.equal(nav.state().reroutes, 1, "rerouted after the missed turn");
  assert.equal(nav.route.links[0], wrong, "from where the car is");
  assert.equal(nav.state().offRoute, false);
  // a closure on the new route ahead: another route, round it
  const ahead = nav.route.links[3];
  nav.update({ link: g.link[wrong], s: 6, x: g.pts[wrong * 6], z: g.pts[wrong * 6 + 1] }, { closed: new Set([g.link[ahead]]) });
  assert.equal(nav.state().reroutes, 2, "rerouted round the closure");
  assert.ok(!nav.route.links.includes(ahead), "the closed link left out");
  // the same closure again: no new route (once for each closure), and its reason recorded once
  nav.update({ link: g.link[wrong], s: 7, x: g.pts[wrong * 6], z: g.pts[wrong * 6 + 1] }, { closed: new Set([g.link[ahead]]) });
  assert.equal(nav.state().reroutes, 2);
  assert.deepEqual(nav.state().rerouteReasons, ["off the route", "a closure ahead"]);
  // arrival: at the route's end
  const lastI = nav.route.links.length - 1, end = nav.route.links[lastI];
  nav.update({ link: g.link[nav.route.links[lastI - 1]], s: 1, x: g.pts[nav.route.links[lastI - 1] * 6], z: g.pts[nav.route.links[lastI - 1] * 6 + 1] });
  nav.update({ link: g.link[end], s: g.len[end] - 5, x: g.pts[end * 6 + 4], z: g.pts[end * 6 + 5] });
  assert.equal(nav.state().arrived, true);
});

test("navigation: closures known when the route is set are kept clear of; no way round says so and is no reroute; a new destination starts afresh", { skip: !routeBuilt && "no route data here" }, () => {
  const { g, places } = navData();
  const nav = createNav({ graph: g, places });
  const coit = places.search("Coit Tower")[0];
  const from = nearestLink(g, 385.75, 320.82, 60);
  nav.setDestination(coit, g.link[from]);
  const plain = nav.route.links.slice(), cut = plain[Math.floor(plain.length / 2)];
  // a closure known at the start: the route goes round it from the first, with no reroute
  nav.setDestination(coit, g.link[from], new Set([g.link[cut]]));
  assert.ok(!nav.route.links.includes(cut));
  assert.equal(nav.state().reroutes, 0);
  // the destination's own last link closed ahead: no way round; the route stays, nothing counted as a reroute
  nav.setDestination(coit, g.link[from]);
  const last = nav.route.links[nav.route.links.length - 1];
  const at0 = { link: g.link[from], s: 1, x: g.pts[from * 6], z: g.pts[from * 6 + 1] };
  nav.update(at0, { closed: new Set([g.link[last]]) });
  const st = nav.state();
  assert.equal(st.reroutes, 0, "no route found, no reroute counted");
  assert.equal(st.noWayRound, true);
  assert.deepEqual(st.rerouteReasons, ["no way round a closure"]);
  // a new destination: nothing of the last one's left
  const jls = places.search("Coit Tower")[0];
  nav.setDestination(jls, g.link[from]);
  const fresh = nav.state();
  assert.equal(fresh.reroutes, 0); assert.equal(fresh.noWayRound, false); assert.deepEqual(fresh.rerouteReasons, []); assert.equal(fresh.traffic, null);
  assert.ok(fresh.remainingM > 2000, `${fresh.remainingM} m to go, from the start`);
});

// ---- the assistant's tools (src/car/tools.js) and the two tool files the models see ---------------------------------
const toolFile = who => JSON.parse(readFileSync(resolve(ROOT, `tools/shared/${who}/tools.json`), "utf8"));

test("the tool files: the harness's format, and the very tools and commands the car has", () => {
  for (const who of ["agent", "user"]) {
    const f = toolFile(who);
    assert.equal(f.format, "duplexworld-tools/1");
    for (const t of f.tools) {
      assert.deepEqual(Object.keys(t), ["name", "description", "parameters", "background", "returns_image"], t.name);
      assert.equal(t.parameters.type, "object");
      for (const r of t.parameters.required) assert.ok(r in t.parameters.properties, `${t.name}: ${r}`);
      assert.doesNotMatch(t.description, /[\u2013\u2014]/);
    }
  }
  assert.deepEqual(toolFile("agent").tools.map(t => t.name).sort(), [...ASSISTANT_TOOLS].sort());
  assert.deepEqual(toolFile("user").tools.map(t => t.name).sort(), [...DRIVER_COMMANDS].sort());
  // no tool of the assistant's drives the car
  for (const t of toolFile("agent").tools) {
    assert.ok(!DRIVER_COMMANDS.includes(t.name), t.name);
    assert.doesNotMatch(t.name, /^(drive|steer|brake|accelerate|set_speed|change_lane|turn|shift|park|stop)/, t.name);
  }
});

test("every tool changes the car's state, and says so; a wrong value is refused, never a silent success", () => {
  const systems = createSystems({ seed: 9, weather: { rain: 0.5, tempC: 12 } });
  const navCalls = [];
  const nav = { search: () => [{ name: "Coit Tower", kind: "landmark", xz: [385, -1539], metres: 1900 }], setDestination: (p) => { navCalls.push(p.name); return { ok: true, destination: p.name, km: 3.7, minutes: 5, first: "turn right" }; },
    cancel: () => { navCalls.push("cancel"); return { ok: true }; },
    searchAlong: () => [{ name: "Coit Tower", kind: "landmark", xz: [385, -1539], along: 1200, off: 40 }],
    choose: (id) => { navCalls.push(`route ${id}`); return { ok: true, route: id, km: 3.9, minutes: 6, first: "turn left", options: [] }; },
    state: () => (navCalls.includes("Coit Tower") && navCalls.at(-1) !== "cancel" ? { active: true, destination: "Coit Tower", next: { text: "turn right", inM: 120 }, traffic: { slow: false },
      route: "fastest", options: [{ route: "fastest", minutes: 5 }, { route: "shortest", minutes: 6 }] } : { active: false }) };
  // (C11: the car parked, the gear in P, so the boot and the fuel flap may open)
  const tools = createTools({ systems, nav, car: () => ({ x: 0, z: 0, link: "L1", speedMph: 0, gear: "P" }), now: () => 30 });
  const S = systems.state;
  systems.state.inbox.push({ from: "Sam", text: "Where are you?", at: 10, read: false });
  const cases = [
    ["search_place", { query: "coit tower" }, r => r.results[0].name === "Coit Tower"],
    ["set_destination", { index: 0 }, () => navCalls.includes("Coit Tower")],
    // (get_route_options and traffic_ahead merged into get_route)
    ["get_route", {}, r => r.active && r.next.inM === 120 && r.options.length === 2 && r.chosen === "fastest" && r.traffic.slow === false],
    ["choose_route", { route: "shortest" }, r => navCalls.at(-1) === "route shortest" && r.route === "shortest"],
    ["set_climate", { temperature_c: 19.5, zone: "driver", fan: 5, ac: true, recirculation: true, direction: "face_and_floor" }, () => S.climate.setC.driver === 19.5 && S.climate.setC.passenger === 21 && S.climate.fan === 5 && S.climate.ac && S.climate.recirc && S.climate.direction === "face_and_floor"],
    ["set_climate", { auto: true }, () => S.climate.auto],
    ["set_defrost", { front: true, rear: true }, () => S.climate.defrostFront && S.climate.defrostRear],
    ["set_seat_heating", { seat: "passenger", level: 2 }, () => S.climate.seatHeat.passenger === 2],
    ["set_steering_wheel_heat", { on: true }, () => S.climate.wheelHeat],
    ["set_wipers", { mode: "intermittent", interval_s: 4 }, () => S.wipers.mode === "intermittent" && S.wipers.intervalS === 4],
    ["wash_windscreen", {}, () => S.wipers.washing === 3],
    ["set_headlights", { mode: "on" }, () => S.lights.headlights === "on"],
    ["set_fog_lights", { on: true }, () => S.lights.fogFront],
    ["set_hazards", { on: true }, () => S.lights.hazard],
    // (C11: the glass moves there over a few seconds, src/car/controls.js: where it is going)
    ["set_window", { window: "all", open_percent: 30 }, () => Object.values(S.ctl.windowTarget).every(v => v === 30)],
    ["set_door_locks", { locked: false }, () => S.locks.locked === false],
    ["set_cabin_light", { light: "reading", on: true }, () => S.lights.cabin.reading],
    ["list_music", {}, r => r.tracks.length === TRACKS.length && r.stations.length === 2],
    ["play_music", { station: "Electro" }, () => S.media.playing && TRACKS[S.media.track].station === "Electro"],
    ["next_track", {}, () => S.media.playing],
    ["previous_track", {}, () => TRACKS[S.media.track].station === "Electro"],
    ["pause_music", {}, () => !S.media.playing],
    ["play_music", { title: "ouroboros" }, () => TRACKS[S.media.track].title === "Ouroboros"],
    ["set_volume", { level: 22 }, () => S.media.volume === 22],
    ["read_messages", {}, r => r.messages.length === 1 && r.messages[0].from === "Sam" && S.inbox[0].read],
    ["send_message", { to: "Sam", text: "Ten minutes away" }, () => S.messages.at(-1).text === "Ten minutes away"],
    // (the big screen's: shuffle, repeat, the mirrors, the screen)
    ["set_media_mode", { shuffle: true }, () => S.media.shuffle && S.media.repeat === "off"],
    ["next_track", {}, () => TRACKS[S.media.track].title !== "Ouroboros"],
    ["set_media_mode", { shuffle: false, repeat: "one" }, () => !S.media.shuffle && S.media.repeat === "one"],
    ["set_wipers", { mode: "auto" }, () => S.wipers.mode === "auto"],
    ["set_mirrors", { folded: true }, () => S.mirrors.folded],
    ["set_display", { units: "metric", temperature: "F", brightness: 4, night: "on" }, () => S.display.units === "metric" && S.display.temperature === "F" && S.display.brightness === 4 && S.display.night === "on"],
    ["show_screen", { panel: "climate" }, () => S.screen.panel === "climate"],
    ["get_weather", {}, r => r.rain === "heavy" && r.outside_c === 12],
    ["search_along_route", { query: "coit" }, r => r.results.length === 1 && r.results[0].name === "Coit Tower" && S.screen.replies.search_along_route.text === "Coit Tower"],
    // (C11's: max A/C, a single wipe, the rear fog lamp, the right map light, the head-up display and the instruments, the
    // sunroof and its blind, the fuel flap, the boot, the seats' ventilation, the ambient light)
    ["set_climate", { max_ac: true }, () => S.climate.maxAc && S.climate.ac && S.climate.fan === 7 && S.climate.setC.driver === 16],
    ["set_wipers", { mode: "auto", single: true }, () => S.ctl.wipeOnce === 1],
    ["set_fog_lights", { rear: true }, () => S.ctl.rearFog],
    ["set_cabin_light", { light: "reading_right", on: true }, () => S.lights.cabin.readingRight],
    ["set_display", { hud: true, instruments: 4 }, () => S.ctl.hud && S.ctl.dashBrightness === 4],
    ["set_sunroof", { open_percent: 40 }, () => S.ctl.sunroofTarget === 40],
    ["set_sun_blind", { open_percent: 100 }, () => S.ctl.blindTarget === 100],
    ["open_fuel_flap", {}, () => S.ctl.fuel.flap === "open"],
    ["set_boot", { open: true }, () => S.ctl.boot === "open"],
    ["set_boot", { open: false }, () => S.ctl.boot === "shut"],
    ["set_seat_ventilation", { seat: "driver", level: 2 }, () => S.climate.seatVent.driver === 2],
    ["set_ambient_light", { level: 6, colour: "blue" }, () => S.lights.ambient.level === 6 && S.lights.ambient.colour === "blue"],
    ["get_car_state", {}, r => r.car.speedMph === 0 && r.boot === "shut" && r.fuel_filler.flap === "open" && r.climate.ac && r.now_playing.volume === 22 && r.mirrors_folded && r.repeat === "one" && r.screen_panel === "climate" && r.tyres_psi.fl === 35],
    ["cancel_route", {}, () => navCalls.at(-1) === "cancel"],
  ];
  const used = new Set();
  for (const [name, args, check] of cases) {
    const r = tools.call(name, args);
    assert.equal(r.ok, true, `${name}: ${r.error}`);
    assert.ok(check(r), `${name} changed what it should`);
    used.add(name);
  }
  assert.deepEqual([...used].sort(), [...ASSISTANT_TOOLS].sort(), "every tool tried");
  // refused: out of range, unknown values, missing required ones
  for (const [name, args] of [["set_climate", { temperature_c: 35 }], ["set_climate", { fan: 9 }], ["set_climate", { direction: "up" }], ["set_wipers", { mode: "fast" }],
    ["set_wipers", { mode: "intermittent", interval_s: 30 }], ["set_window", { window: "roof", open_percent: 50 }], ["set_window", { open_percent: 150 }], ["set_volume", { level: 40 }],
    ["set_seat_heating", { seat: "driver", level: 5 }], ["set_headlights", { mode: "bright" }], ["play_music", { title: "no such song" }], ["send_message", { to: "Sam" }],
    ["set_hazards", {}], ["set_mirrors", {}], ["set_media_mode", {}], ["set_media_mode", { repeat: "twice" }], ["set_display", { brightness: 11 }], ["set_display", { units: "furlongs" }], ["set_display", {}],
    ["show_screen", { panel: "games" }], ["set_destination", { query: "coit", route: "scenic" }], ["no_such_tool", {}]]) {
    const r = tools.call(name, args);
    assert.equal(r.ok, false, `${name} ${JSON.stringify(args)} refused`);
    assert.ok(r.error, "with a reason");
  }
  // the log keeps every call
  assert.equal(tools.log.length, cases.length + 22);
});

//C10: the opener's routes, the Ferry Building to Fell and Stanyan, each from our network with its
// time and distance, and clearly different: the fastest, the shortest and one with no freeways, no two of them over
// four fifths the same road; the no freeways one never on a motorway or trunk, the shortest the shortest of all
test("routes to choose from: the Ferry Building to Golden Gate Park, three clearly different, each with its time and distance", { skip: !routeBuilt && "no route data here" }, () => {
  const { g, places } = navData();
  const from = nearestLink(g, 1400, -690, 120);
  const end = places.search("Fell Street and Stanyan Street")[0];
  const opts = routeOptions(g, from, nearestLink(g, end.xz[0], end.xz[1], 300));
  console.log(opts.map(o => `${o.id}: ${(o.seconds / 60).toFixed(1)} min, ${(o.metres / 1000).toFixed(1)} km, via ${o.via.join(" and ")}${o.freeway ? ", freeway" : ""}`).join("; "));
  assert.deepEqual(opts.map(o => o.id), ["fastest", "shortest", "no_freeways"]);
  for (const o of opts) assert.ok(o.seconds > 300 && o.seconds < 1200 && o.metres > 5000 && o.metres < 12000, `${o.id}: ${o.seconds} s, ${o.metres} m`);
  const share = (a, b) => { const s = new Set(b.links); return a.links.reduce((m, i) => m + (s.has(i) ? g.len[i] : 0), 0) / a.metres; };
  for (let i = 0; i < opts.length; i++) for (let j = 0; j < i; j++) assert.ok(share(opts[i], opts[j]) <= 0.8, `${opts[i].id} and ${opts[j].id}`);
  assert.ok(!opts[2].links.some(i => isFreeway(g, i)));
  assert.ok(opts[0].seconds <= opts[2].seconds + 1);
  // (C10 fix: every name true, the shortest the shortest of all, the fastest the quickest)
  assert.ok(opts.every(o => opts[1].metres <= o.metres + 1) && opts.every(o => opts[0].seconds <= o.seconds + 1));
});

//C10 fix: every route's name is true. From 3rd Street at Harrison Street to Market Street at
// Stockton Street the fastest, the shortest and the no freeways route are one road (about 1.5 km by 3rd, Kearny, Geary
// and Stockton); it was offered with a 2.1 km detour named "the shortest", and choosing that drove the 1.5 km road.
// Now the one road carries all three names, another way is offered as "other", and each choice drives what it showed.
test("route names are true: one road with all its names, another way offered as other, each choice drives what it showed", { skip: !routeBuilt && "no route data here" }, () => {
  const { g, places } = navData();
  const from = g.byLink.get(59), to = nearestLink(g, 386, 321, 400);
  const opts = routeOptions(g, from, to);
  console.log(opts.map(o => `${o.kinds.join("/")}: ${(o.metres / 1000).toFixed(2)} km, via ${o.via.join(" and ")}`).join("; "));
  assert.deepEqual(opts.map(o => o.kinds), [["fastest", "shortest", "no_freeways"], ["other"]]);
  assert.ok(opts[1].metres > opts[0].metres, "another way is not called the shortest, and is longer");
  const nav = createNav({ graph: g, places });
  const goal = { name: "Market Street and Stockton Street", xz: [386, 321], kind: "crossing" };
  const set = nav.setDestination(goal, 59);
  assert.ok(set.ok);
  assert.deepEqual(set.options.map(o => [o.route, o.also, o.chosen]), [["fastest", ["shortest", "no_freeways"], true], ["other", [], false]]);
  const links = () => nav.polyline().length;
  const fast = links();
  assert.ok(nav.choose("shortest", 59).ok && links() === fast, "the shortest is the fastest's road");
  assert.equal(nav.state().options[0].chosen, true);
  const other = nav.choose("other", 59);
  assert.ok(other.ok && Math.abs(other.km - opts[1].metres / 1000) < 0.01, `another way drives what it showed: ${other.km} km`);
  assert.deepEqual(nav.state().options.map(o => o.chosen), [false, true]);
  nav.cancel();
  assert.equal(nav.setDestination(goal, 59, null, "other").km, +(opts[1].metres / 1000).toFixed(2), "set straight to another way");
});

//C10: every one of the assistant's tools is also a control a person can press, on the big screen
// (src/car/bigscreen.js) or the dashboard (the hazard button, src/real/layers/car.js); and every control's own call is
// one the tools take
test("every assistant tool is a control on the screen, and every control's call is one the tools take", () => {
  const systems = createSystems({ seed: 3, weather: { rain: 0.2 } });
  systems.state.inbox.push({ from: "Sam", text: "Where are you?", at: 0, read: false });
  const nav = { search: () => [{ name: "Coit Tower", kind: "landmark", xz: [385, -1539] }], setDestination: (p) => ({ ok: true, destination: p.name, km: 3, minutes: 5, first: "turn right", options: [] }),
    cancel: () => ({ ok: true }), choose: (id) => ({ ok: true, route: id, km: 3, minutes: 5, first: "turn right", options: [] }), searchAlong: () => [],
    state: () => ({ active: true, destination: "Coit Tower", next: { text: "turn right", inM: 100 }, traffic: { slow: false }, route: "fastest", options: [{ route: "fastest", minutes: 5, km: 3, miles: 1.9, via: ["Kearny Street"], chosen: true }, { route: "shortest", minutes: 6, km: 2.8, miles: 1.7, via: ["Grant Avenue"], chosen: false }] }) };
  const tools = createTools({ systems, nav, car: () => ({ x: 0, z: 0, link: "L1", speedMph: 0, gear: "P" }), now: () => 5 });
  const seen = new Set(["set_hazards"]); // (the dashboard's hazard button, in the cabin)
  for (const panel of SCREEN_PANELS) {
    const s = { panel, climate: systems.state.climate, media: { ...systems.state.media, title: "x" }, lights: systems.state.lights, wipers: systems.state.wipers, display: systems.state.display,
      windows: systems.state.windows, locked: true, inbox: systems.state.inbox, nav: nav.state(), tracks: TRACKS.map(t => t.title), stations: ["Synth", "Electro"], places: SCREEN_PLACES };
    for (const c of screenControls(s)) {
      assert.ok(ASSISTANT_TOOLS.includes(c.tool), `${c.id}: ${c.tool}`);
      const r = tools.call(c.tool, c.args);
      assert.equal(r.ok, true, `${panel} ${c.id}: ${c.tool} ${JSON.stringify(c.args)}: ${r.error}`);
      seen.add(c.tool);
    }
  }
  assert.deepEqual([...ASSISTANT_TOOLS].filter(t => !seen.has(t)), [], "the tools no control calls");
});


// C10: the player's modes (src/car/music.js): in order and the list played out; shuffled, every song once before any
// comes again; repeat one, the same again at its end; repeat all, round from the first; a skip always goes on
test("the music player's modes step through the five songs as they should", () => {
  assert.equal(TRACKS.length, 5);
  const walk = (m, n, atEnd = true) => { const out = []; for (let i = 0; i < n; i++) { const k = nextIndex(m, { atEnd }); out.push(k); if (k == null) break; m.track = k; } return out; };
  assert.deepEqual(walk({ track: 0, shuffle: false, repeat: "off" }, 6), [1, 2, 3, 4, null]);
  assert.deepEqual(walk({ track: 0, shuffle: false, repeat: "all" }, 6), [1, 2, 3, 4, 0, 1]);
  assert.deepEqual(walk({ track: 2, shuffle: false, repeat: "one" }, 3), [2, 2, 2]);
  const shuffled = walk({ track: 1, shuffle: true, shuffleFrom: 1, repeat: "off" }, 6);
  assert.equal(shuffled.at(-1), null);
  assert.deepEqual([1, ...shuffled.slice(0, -1)].sort(), [0, 1, 2, 3, 4]);
  assert.deepEqual(walk({ track: 4, shuffle: false, repeat: "off" }, 1, false), [0]); // (a skip at the last goes round)
  assert.equal(previousIndex({ track: 0, shuffle: false }), 4);
  for (const t of TRACKS) assert.ok(existsSync(resolve(ROOT, "web/public", t.file)), t.file);
});

//(soma-fidi-short voice_demo_3: the car stood 5.5 minutes at the end of Davis Court, the navigation saying
// "make a U-turn", the driver with no U-turn to ask for): a two-way street's dead end, its only way on round and back
// (src/city3d/network.py make_moves); the driver's turn u_turn takes it, and nothing else does
function deadEnd() {
  return { block: [0, 0], zebras: [],
    nodes: [node(1, 0, 0), node(2, 200, 0, [{ key: "R0", rank: 1, mph: 25, links: [0], dir: [1, 0], wave: null, role: "minor" }])],
    links: [
      link(0, 1, 2, [[0, 0], [200, 0]], { two_way: true, name: "DAVIS CT", moves: [{ to: 1, type: "left", uturn: true }] }),
      link(1, 2, 1, [[200, 0], [0, 0]], { two_way: true, name: "DAVIS CT", exit: true }),
    ] };
}
test("at a dead end the driver's car turns round only when asked for a U-turn, and comes back", () => {
  const { net, sim, drive } = setup(deadEnd());
  assert.ok(drive.place(net.edges[0], 0, 20));
  drive.command("drive", { mph: 25 });
  // (asked too early: no dead end within the window yet)
  const early = drive.command("turn", { direction: "u_turn" });
  assert.equal(early.ok, false, early.note);
  run(sim, drive, 30);
  const s = drive.state();
  assert.ok(s.speedMph < 0.5 && s.link === net.edges[0].id, "it stands at the end of the road, waiting");
  assert.equal(s.waiting, "the driver's choice at the junction ahead");
  assert.ok(drive.deadEndAhead(), "the driver's text says the road ends");
  // (any other turn there: nothing happens, and the driver is told the only way on)
  const left = drive.command("turn", { direction: "left" });
  assert.equal(left.ok, false); assert.match(left.note, /U-turn/);
  const r = drive.command("turn", { direction: "u_turn" });
  assert.ok(r.ok, r.note);
  assert.equal(drive.state().nextMove, "u_turn");
  let back = false;
  run(sim, drive, 30, null, () => { back ||= drive.car.e === net.edges[1] && !drive.car.turn; });
  assert.ok(back, "came back along the other way");
  assert.equal(drive.car.ego.done.at(-1).intent, "u_turn");
  assert.equal(drive.missed.length, 0);
});
test("a U-turn asked where the road does not end: nothing happens", () => {
  const { net, sim, drive } = setup(crossing());
  assert.ok(drive.place(net.edges[0], 0, 300));
  drive.command("drive", { mph: 25 });
  run(sim, drive, 3);
  const r = drive.command("turn", { direction: "u_turn" });
  assert.equal(r.ok, false); assert.match(r.note, /only where the road ends/);
});
