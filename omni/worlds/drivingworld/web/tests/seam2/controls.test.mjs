// C11 (stage 2), Seam 2: the cabin's controls and their sequences (src/car/controls.js)
// with the car's systems, the assistant's tools and the driver's commands, on a hand-made road: every control does
// something, the steps of the fuel filler, the bonnet and the boot run only in their order and say why not, the fuel
// rises at the stated rate and stops at full, the car will not drive with the nozzle in, the cap off or the bonnet up,
// the windows and the mirrors move over their stated times, the indicators' touch gives three flashes, and who may use
// what (the assistant never the gear, the parking brake or traction control). What is checked is the state, never the
// code's own reasons.
//
//cd web && node --test tests/seam2/controls.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";
import { createDrive, DRIVER_COMMANDS } from "../../src/car/drive.js";
import { CAR } from "../../src/car/spec.js";
import { createSystems, FLASH_PER_MIN } from "../../src/car/systems.js";
import { createTools, ASSISTANT_TOOLS } from "../../src/car/tools.js";
import { createControls, CONTROLS, CONTROL_IDS, MOTION, FUEL } from "../../src/car/controls.js";
import { screenControls } from "../../src/car/bigscreen.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../../..");
const kinds = { spec: { ...Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax, accel: KINDS[k].accel, bus: false }])),
  ego: { L: CAR.length, W: CAR.width, vmax: 31, accel: 2.4, bus: false } } };
const road = { block: [0, 0], zebras: [], nodes: [{ id: 1, x: 0, z: 0, control: "yield", groups: [], zebras: [] }, { id: 2, x: 800, z: 0, control: "yield", groups: [], zebras: [] }],
  links: [{ index: 0, name: "LONG ST", road: "LONG ST", len: 800, exit: true, sIn: 0, sStop: 797, sOut: 800, zIn: [797, 800], zOut: [0, 0], cwIn: 0, cwOut: 0,
    lanes: [{ lat: 0, width: 3.2, use: "travel" }], moves: [], dirStart: [1, 0], dirEnd: [1, 0], two_way: false, cls: "residential", seqs: [0], from: 1, to: 2,
    pts: [[0, 0], [800, 0]], y: [0, 0], mph: 25, speed: "test" }] };

// the car on a straight street, its systems, tools, commands and controls, as the car layer wires them
// (src/real/layers/car.js); at the fuel station or not
function rig({ atStation = true } = {}) {
  const roads = createRoadBlocks(); roads.add("0", road);
  const net = roads.window(["0"]);
  const sim = createSim(net, { rnd: seeded(3), kinds, crosswalks: 1 });
  const systems = createSystems({ seed: 3 });
  const drive = createDrive(sim, { kind: "ego", systems });
  assert.ok(drive.place(net.edges[0], 0, 100));
  const car = () => drive.state();
  const tools = createTools({ systems, nav: { search: () => [], state: () => ({ active: false }) }, car, now: () => sim.time });
  const station = { name: "a fuel station, 1 Test Street", kind: "fuel station", xz: [100, 0] };
  const ctl = createControls({ systems, car, atFuel: () => (atStation ? station : null), tools, drive });
  drive.setControls(ctl);
  let litres = 10;
  const tank = { capacity: CAR.fuelLitres, get litres() { return litres; }, add(l) { litres += l; } };
  const step = (seconds) => { for (let i = 0; i < Math.round(seconds * 30); i++) { sim.step(1 / 30, { now: sim.time, light: null, busy: null, bodies: () => 0 }); drive.update(); systems.step(1 / 30, { speed: drive.car.v }); ctl.step(1 / 30, tank); } };
  return { sim, systems, drive, tools, ctl, K: ctl.state, S: systems.state, step, tank, get litres() { return litres; } };
}
const snapshot = r => JSON.stringify({ ...r.S, ctl: { ...r.K, pressed: undefined } });

test("every control of the cabin does something: no id is unknown or does nothing; each is drawn where the research puts it", () => {
  const r = rig();
  r.drive.command("shift", { gear: "P" });
  r.drive.command("stop_engine", {});
  const silent = [];
  for (const c of CONTROLS) {
    const before = snapshot(r);
    const out = r.ctl.use(c.id);
    // (a refusal says why; a few steps refuse here because their order is not met, the sequences' test below runs them)
    if (!out.ok) { assert.ok(out.error && !/does nothing/.test(out.error), `${c.id}: ${out.error}`); continue; }
    r.step(0.5);
    if (snapshot(r) === before && !["horn", "flash", "wheel-ok", "start-stop"].includes(c.id)) silent.push(c.id);
  }
  assert.deepEqual(silent, [], "each control used changed the car's state");
  assert.ok(CONTROLS.length >= 80, `${CONTROLS.length} controls`);
  assert.equal(new Set(CONTROL_IDS).size, CONTROL_IDS.length, "ids are unique");
  for (const c of CONTROLS) assert.ok(["door", "dash-left", "footwell", "wheel", "left-stalk", "right-stalk", "console", "overhead", "headlining", "seat", "body"].includes(c.place), c.id);
  // (no text of a control with a dash)
  for (const c of CONTROLS) assert.doesNotMatch(c.label, /[\u2013\u2014]/);
});

test("who: the assistant's tools never move the car nor work its safety systems; every 'both' control is a tool too", () => {
  for (const c of CONTROLS.filter(q => q.who === "driver")) {
    for (const t of ASSISTANT_TOOLS) assert.ok(!t.includes(c.id.replace(/-/g, "_")), `${c.id} is the driver's alone, not ${t}`);
  }
  for (const banned of ["shift", "parking_brake", "traction", "cruise", "indicate", "gear", "lane_keep"]) assert.ok(!ASSISTANT_TOOLS.some(t => t.includes(banned)), banned);
  for (const c of ["gear", "parking-brake", "traction-off", "cruise-on", "cruise-set", "indicate-left", "lane-keep", "auto-hold", "drive-mode"]) assert.equal(CONTROLS.find(q => q.id === c).who, "driver", c);
  const agent = JSON.parse(readFileSync(resolve(ROOT, "tools/shared/agent/tools.json"), "utf8")).tools.map(t => t.name);
  const user = JSON.parse(readFileSync(resolve(ROOT, "tools/shared/user/tools.json"), "utf8")).tools.map(t => t.name);
  assert.deepEqual(agent.sort(), [...ASSISTANT_TOOLS].sort());
  assert.deepEqual(user.sort(), [...DRIVER_COMMANDS].sort());
});

test("a control pressed, its driver's command and the assistant's tool give the same state", () => {
  const pairs = [
    ["mirror-fold", null, ["set_mirrors", { folded: true }], ["press", { control: "mirror-fold" }]],
    ["fog-rear", null, ["set_fog_lights", { rear: true }], ["press", { control: "fog-rear" }]],
    ["window-driver", null, ["set_window", { window: "driver", open_percent: 100 }], ["press", { control: "window-driver" }]],
    ["sunroof", null, ["set_sunroof", { open_percent: 100 }], ["press", { control: "sunroof" }]],
    ["hud", null, ["set_display", { hud: true }], ["press", { control: "hud" }]],
    ["lights-dial", "on", ["set_headlights", { mode: "on" }], ["press", { control: "lights-dial", value: "on" }]],
    ["boot-release", null, ["set_boot", { open: true }], ["boot", { step: "open" }]],
    ["fuel-flap", null, ["open_fuel_flap", {}], ["refuel", { step: "flap_open" }]],
  ];
  for (const [id, v, [tool, args], [cmd, cargs]] of pairs) {
    const a = rig(), b = rig(), c = rig();
    for (const x of [a, b, c]) { x.drive.command("shift", { gear: "P" }); x.step(8); }
    assert.equal(a.ctl.use(id, v ?? undefined).ok, true, id);
    assert.equal(b.tools.call(tool, args).ok, true, tool);
    assert.equal(c.drive.command(cmd, cargs).ok, true, cmd);
    for (const x of [a, b, c]) x.step(8);
    assert.equal(snapshot(a), snapshot(b), `${id}: the control and the tool`);
    assert.equal(snapshot(a), snapshot(c), `${id}: the control and the command`);
  }
});

test("the fuel filler: each step only in its order, with a reason; the pump at its rate, stopping itself at full; never away with the nozzle in or the cap off", () => {
  const r = rig();
  r.drive.command("drive", { mph: 20 }); r.step(3);
  // (moving: the cover stays shut, nothing outside can be done)
  assert.equal(r.tools.call("open_fuel_flap", {}).ok, false);
  r.drive.command("stop", {}); r.step(12);
  for (const [step, why] of [["cap_off", /cover is shut/], ["nozzle_in", /cover|cap/], ["pump_start", /nozzle/], ["cap_on", /cap is on/], ["flap_shut", /shut/]]) {
    const out = r.drive.command("refuel", { step });
    assert.equal(out.ok, false, step); assert.match(out.note, why, step);
  }
  assert.equal(r.drive.command("refuel", { step: "flap_open" }).ok, false, "standing, not parked: the gear not in P");
  r.drive.command("shift", { gear: "P" });
  assert.equal(r.drive.command("refuel", { step: "flap_open" }).ok, true);
  assert.equal(r.K.fuel.flap, "open");
  assert.equal(r.drive.command("refuel", { step: "cap_off" }).ok, true);
  assert.equal(r.drive.command("refuel", { step: "nozzle_in" }).ok, false, "the engine still on");
  r.drive.command("stop_engine", {});
  assert.equal(r.drive.command("refuel", { step: "nozzle_in" }).ok, true);
  // (with the nozzle in, the engine will not start, and the car will not drive away)
  const start = r.drive.command("start_engine", {});
  assert.equal(start.ok, false); assert.match(start.note, /nozzle/);
  const away = r.drive.command("drive", { mph: 15 });
  assert.equal(away.ok, false);
  const l0 = r.litres;
  assert.equal(r.drive.command("refuel", { step: "pump_start" }).ok, true);
  r.step(60);
  // (30 litres a minute: a minute's pumping puts 30 in, give or take a step)
  assert.ok(Math.abs(r.litres - l0 - FUEL.litresPerMin) < 0.2, `${(r.litres - l0).toFixed(2)} litres in a minute`);
  r.step(120);
  assert.ok(Math.abs(r.litres - CAR.fuelLitres) < 1e-6, "full, and no more");
  assert.equal(r.K.fuel.pumping, false, "the nozzle stopped itself at full");
  assert.equal(r.drive.command("refuel", { step: "cap_on" }).ok, false, "the nozzle first");
  assert.equal(r.drive.command("refuel", { step: "nozzle_out" }).ok, true);
  r.drive.command("start_engine", {});
  const capOff = r.drive.command("drive", { mph: 15 });
  assert.equal(capOff.ok, false); assert.match(capOff.note, /cap/);
  assert.equal(r.drive.command("refuel", { step: "cap_on" }).ok, true);
  assert.equal(r.drive.command("refuel", { step: "flap_shut" }).ok, true);
  assert.equal(r.drive.command("drive", { mph: 15 }).ok, true, "all shut: it drives");
  assert.equal(r.K.parkingBrake, false, "driving away let the parking brake go");
  // (no pump where there is no station)
  const far = rig({ atStation: false });
  far.drive.command("shift", { gear: "P" }); far.drive.command("stop_engine", {}); far.step(1);
  far.drive.command("refuel", { step: "flap_open" }); far.drive.command("refuel", { step: "cap_off" });
  const none = far.drive.command("refuel", { step: "nozzle_in" });
  assert.equal(none.ok, false); assert.match(none.note, /no pump/);
});

test("the bonnet and the boot: release, catch, lift, in order; the car will not drive with the bonnet up", () => {
  const r = rig();
  assert.equal(r.drive.command("bonnet", { step: "release" }).ok, false, "not parked");
  r.drive.command("shift", { gear: "P" });
  for (const [step, ok] of [["catch", false], ["lift", false], ["release", true], ["lift", false], ["catch", true], ["release", false], ["lift", true]]) {
    assert.equal(r.drive.command("bonnet", { step }).ok, ok, `${step} ${ok}`);
  }
  assert.equal(r.K.bonnet, "open");
  const up = r.drive.command("drive", { mph: 10 });
  assert.equal(up.ok, false); assert.match(up.note, /bonnet/);
  assert.equal(r.drive.command("bonnet", { step: "shut" }).ok, true);
  assert.equal(r.drive.command("boot", { step: "open" }).ok, true);
  assert.equal(r.K.boot, "open");
  assert.equal(r.tools.call("set_boot", { open: false }).ok, true);
  assert.equal(r.K.boot, "shut");
  assert.equal(r.drive.command("drive", { mph: 10 }).ok, true);
  r.step(4);
  assert.equal(r.drive.command("boot", { step: "open" }).ok, false, "not while moving");
});

test("what moves over time: the windows at their measured rates, the mirrors' fold, three flashes of the indicator", () => {
  const r = rig();
  r.ctl.use("window-driver");                     // down, one touch
  r.step(MOTION.windowDownS / 2);
  assert.ok(Math.abs(r.S.windows.driver - 50) < 2, `${r.S.windows.driver} percent at half the time down`);
  r.step(MOTION.windowDownS);
  assert.equal(r.S.windows.driver, 100);
  r.ctl.use("window-driver");                     // up
  r.step(MOTION.windowUpS * 0.9);
  assert.ok(r.S.windows.driver > 0 && r.S.windows.driver < 15, `${r.S.windows.driver} percent near the end of the travel up`);
  r.step(1);
  assert.equal(r.S.windows.driver, 0);
  r.ctl.use("mirror-fold");
  r.step(MOTION.mirrorFoldS / 2);
  assert.ok(r.K.mirrorFold > 0.4 && r.K.mirrorFold < 0.6, `${r.K.mirrorFold} folded at half its time`);
  r.step(MOTION.mirrorFoldS);
  assert.equal(r.K.mirrorFold, 1);
  assert.equal(r.ctl.use("mirror-up").ok, false, "a folded mirror is not aimed");
  r.ctl.use("indicate-left");
  r.step(3 * 60 / FLASH_PER_MIN - 0.2);
  assert.equal(r.K.indicator.side, "left");
  r.step(0.4);
  assert.equal(r.K.indicator.side, null, "three flashes, then off");
});

test("cruise control: on, set at the speed it goes, resume after a cancel; the parking brake: on only at a standstill", () => {
  const r = rig();
  r.drive.command("drive", { mph: 25 }); r.step(15);
  assert.equal(r.ctl.use("cruise-set").ok, false, "off: on first");
  r.ctl.use("cruise-on");
  const set = r.ctl.use("cruise-set");
  assert.equal(set.ok, true, set.error);
  assert.ok(r.K.cruise.mph >= 20 && r.K.cruise.mph <= 25, `${r.K.cruise.mph} mph`);
  r.ctl.use("cruise-cancel");
  assert.equal(r.K.cruise.set, false);
  assert.equal(r.ctl.use("cruise-resume").ok, true);
  assert.equal(r.K.cruise.set, true);
  assert.equal(r.drive.command("parking_brake", { on: true }).ok, false, "moving");
  r.drive.command("stop", {}); r.step(15);
  assert.equal(r.drive.command("parking_brake", { on: true }).ok, true);
  assert.equal(r.K.parkingBrake, true);
});

test("the screen's controls for C11's tools each call a tool the assistant has", () => {
  const all = [];
  for (const panel of ["climate", "lights", "wipers", "settings", "car"]) all.push(...screenControls({ panel, ctl: rig().K }));
  for (const id of ["climate-max-ac", "climate-vent-driver", "lights-rear-fog", "lights-ambient-up", "wipers-once", "settings-hud", "car-fuel-flap", "car-boot-open", "car-sunroof", "car-blind"]) {
    const c = all.find(q => q.id === id);
    assert.ok(c, id);
    assert.ok(ASSISTANT_TOOLS.includes(c.tool), `${id}: ${c.tool}`);
  }
});

test("no tool of the assistant's, with any arguments it takes, changes what the driver's controls alone own", () => {
  const r = rig();
  r.drive.command("shift", { gear: "P" }); r.step(8);
  const own = () => JSON.stringify({ brake: r.K.parkingBrake, cruise: r.K.cruise, lane: r.K.laneKeep, traction: r.K.traction, indicator: r.K.indicator, gear: r.drive.state().gear,
    hold: r.K.autoHold, mode: r.K.driveMode, seat: r.K.seat, aim: r.K.mirrorAim, locks: [r.K.windowLock, r.K.childLock], bonnet: r.K.bonnet, cap: r.K.fuel.cap, nozzle: r.K.fuel.nozzle });
  const before = own();
  const calls = [["set_climate", { temperature_c: 18, fan: 5, ac: true, max_ac: true }], ["set_defrost", { front: true, rear: true }], ["set_seat_heating", { seat: "driver", level: 2 }],
    ["set_steering_wheel_heat", { on: true }], ["set_wipers", { mode: "low", single: true }], ["wash_windscreen", {}], ["set_headlights", { mode: "on" }], ["set_fog_lights", { on: true, rear: true }],
    ["set_hazards", { on: true }], ["set_window", { window: "all", open_percent: 50 }], ["set_door_locks", { locked: false }], ["set_cabin_light", { light: "reading_right", on: true }],
    ["play_music", { index: 1 }], ["next_track", {}], ["set_volume", { level: 20 }], ["set_mirrors", { folded: true }], ["set_media_mode", { shuffle: true }],
    ["set_display", { units: "metric", hud: true, instruments: 3 }], ["show_screen", { panel: "car" }], ["set_sunroof", { open_percent: 60 }], ["set_sun_blind", { open_percent: 100 }],
    ["open_fuel_flap", {}], ["set_boot", { open: true }], ["set_boot", { open: false }], ["set_seat_ventilation", { seat: "passenger", level: 3 }], ["set_ambient_light", { level: 8, colour: "blue" }]];
  for (const [t, a] of calls) { const out = r.tools.call(t, a); assert.equal(out.ok, true, `${t}: ${out.error}`); r.step(0.5); }
  assert.equal(own(), before, "the driver's controls as they were");
});

test("the car's wait is never empty while it stands, unless parked", () => {
  const r = rig();
  r.drive.command("drive", { mph: 25 }); r.step(6);
  r.drive.command("stop", {});
  for (let k = 0; k < 40; k++) {
    r.step(0.25);
    const c = r.drive.state();
    if (c.speedMph < 0.6 && !c.parked) assert.ok(c.waiting, `standing at ${c.speedMph} mph with no reason`);
  }
});
