// Seam 2: the OSM Midtown's traffic keeps flowing . as observed:
// "when cars collide due to lane changes they are stuck". This runs the traffic engine (src/traffic/sim.js) on the
// real road network (network.json, as the build wrote it) headless, seeded, with the signal plan's clock, at the top
// lever (300 vehicles) and the default (80), round each of the four review spots, for several minutes of world time,
// and checks against the traffic's own truth (tests/traffic-truth.js: footprints from where each vehicle is drawn,
// waits judged from the map and the lights, never from what the engine says): no two footprints ever overlap, and
// no vehicle stands still for 120 s with nothing to wait for. Nothing is taken away here, as the page takes away a
// jam nobody sees, so every jam is counted. The crossings are busy in a fixed pattern, as if people crossed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { worldPath } from "../world-paths.js";
import { realRoadNetwork } from "../../src/real/roadnet.js";
import { createSignalClock } from "../../src/real/signals.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS, KIND_NAMES, chooser, BUS_SHARE } from "../../src/traffic/kinds.js";
import { seeded, lifeSeed } from "../../src/real/seeded.js";
import { trafficCheck, mapOf } from "../traffic-truth.js";

const DATA = worldPath("city3d_data");
const built = existsSync(join(DATA, "network.json"));
const MINUTES = Number(process.env.N14_MINUTES || 6);
const SEEDS = (process.env.N14_SEEDS || "1,2,3").split(",").map(Number);
// the four review spots (Wikipedia), as tools/city3d-spots.mjs
const SPOTS = { "Columbus Circle": [40.768056, -73.981944], "Times Square": [40.758, -73.9855],
  "Grand Central": [40.752726, -73.977229], "Union Square": [40.7359, -73.9906] };
const LEVERS = { top: 300, default: 80 };
const SPEED_LIMIT = 11.176, RADIUS = 600, LANE_PER_CAR = 40; // as the real-traffic layer

function run(doc, frame, spot, seed, traffic) {
  const net = realRoadNetwork(doc);
  const clock = createSignalClock(net);
  //traffic drives through a signal kept at the map's edge for looks (as layers/traffic.js)
  const scenery = new Set(doc.nodes.filter(n => n.scenery).map(n => n.id));
  const [lat, lon] = SPOTS[spot];
  const fx = (lon - frame.origin.lon) * frame.m_per_deg.lon, fz = -(lat - frame.origin.lat) * frame.m_per_deg.lat;
  const rnd = seeded(lifeSeed(1313, seed));
  const spec = Object.fromEntries(KIND_NAMES.map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax, accel: KINDS[k].accel, bus: !!KINDS[k].bus }]));
  const sim = createSim(net, { rnd, kinds: { spec }, crosswalks: net.slots, speedLimit: SPEED_LIMIT });
  const pick = chooser("moving");
  let metres = 0;
  for (const e of net.edges) for (let k = 0; k < e.px.length - 1; k++) {
    if (Math.hypot((e.px[k] + e.px[k + 1]) / 2 - fx, (e.pz[k] + e.pz[k + 1]) / 2 - fz) < RADIUS) metres += (e.cum[k + 1] - e.cum[k]) * e.lanes.length;
  }
  const target = Math.min(traffic, Math.floor(metres / LANE_PER_CAR));
  let filled = false;
  // new vehicles come in where nobody looks, as the layer's (here: beyond 100 m of the spot), more of them a second
  // than the layer brings and with more tries, so the spots at the map's ends, where cars drive off it, stay full
  const unseen = (x, z) => Math.hypot(x - fx, z - fz) > 100;
  const where = (x, z) => { const d = Math.hypot(x - fx, z - fz); return d <= RADIUS && rnd() < Math.exp(-Math.max(0, d - 60) / 160) && (!filled || unseen(x, z)); };
  const busy = new Uint16Array(net.slots);
  const ln = { go: false, amber: false, remaining: 0 };
  const env = { now: 0, vanish: unseen, busy, bodies: () => 0,
    light: (n, g) => { if (scenery.has(n)) return null; const l = clock.light(n, g); if (!l) return null; ln.go = l.go; ln.amber = l.amber; ln.remaining = l.remaining; return ln; } };
  const { links, nodes } = mapOf(doc);
  const byId = net.byId;
  const check = trafficCheck({ links, nodes, crossingBusy: slot => !!busy[slot],
    light: (link, t) => { const e = byId.get(link), l = e && !scenery.has(e.to) && clock.light(e.to, e.axis, t); return l ? !l.go || l.amber : null; } });
  // the height a vehicle is at, as the real-traffic layer lifts it (a ramp's ends' levels, by how far along it is)
  const liftOf = v => (v.turn ? v.e.lift[1] + (v.turn.to.lift[0] - v.e.lift[1]) * Math.min(1, v.turn.u / v.turn.q.len)
    : v.e.lift[0] + (v.e.lift[1] - v.e.lift[0]) * Math.max(0, Math.min(1, v.s / v.e.len)));
  const record = v => ({ id: v.id, kind: v.kind, x: v.x, z: v.z, y: liftOf(v), dx: v.dx, dz: v.dz,
    length: v.L, width: v.W, speed: v.v, stop: v.dwell > 0 ? v.atStop : null, waitingFor: v.waitFor,
    ...(v.turn ? { link: v.turn.to.id, turning: v.turn.type } : { link: v.e.id, lane: v.lane, along: v.s }), next: v.next ? v.next.m.to.id : null });
  const dt = 1 / 30;
  for (let k = 0; k < MINUTES * 60 * 30; k++) {
    // people cross now and then: each crossing busy for 3 s in every 33
    if (k % 15 === 0) { const c = Math.floor(clock.time / 3); for (let j = 1; j < busy.length; j++) busy[j] = ((j * 7 + c) % 11) === 0 ? 1 : 0; }
    clock.advance(dt); env.now = clock.time; sim.step(dt, env);
    if (k % 30 === 0) { // once a second, as the layer: gone beyond the radius, new ones where nobody looks
      const near = [];
      let buses = 0;
      for (const v of sim.vehicles) if (Math.hypot(v.x - fx, v.z - fz) > RADIUS + 150) v.gone = true;
      for (let i = sim.vehicles.length - 1; i >= 0; i--) if (sim.vehicles[i].gone) sim.remove(sim.vehicles[i]);
      for (const v of sim.vehicles) if (Math.hypot(v.x - fx, v.z - fz) <= RADIUS) { near.push(v); if (v.bus) buses++; }
      const missing = target - near.length, busTarget = Math.round(target * BUS_SHARE);
      for (let n = filled ? Math.min(missing, 12) : missing; n > 0; n--) {
        const kind = buses < busTarget && rnd() < 0.5 ? "bus" : pick(rnd());
        if (sim.spawn(kind, where, filled ? 60 : 200) && kind === "bus") buses++;
      }
      filled = true;
    }
    if (k % 15 === 14) check.look(clock.time, sim.vehicles.map(record));
  }
  return { target, ...check.result() };
}

if (!built) test("the real Midtown's road network is built", { skip: "network.json not built (scripts/build_city3d.py)" }, () => {});
else {
  const raw = readFileSync(join(DATA, "network.json"), "utf8");
  const frame = JSON.parse(readFileSync(join(DATA, "index.json"), "utf8")).frame;
  for (const [lever, traffic] of Object.entries(LEVERS)) for (const spot of Object.keys(SPOTS)) {
    test(`${spot}, ${lever} lever (${traffic}): no footprints overlap, nobody stuck with nothing to wait for (seeds ${SEEDS.join(", ")}, ${MINUTES} min)`, () => {
      const out = SEEDS.map(seed => ({ seed, ...run(JSON.parse(raw), frame, spot, seed, traffic) }));
      if (process.env.N14_REPORT) console.log(JSON.stringify(out.map(r => ({ spot, lever, seed: r.seed, target: r.target, looks: r.looks,
        vehicles: Math.round(r.vehicles), overlapPairs: r.overlapPairs, overlaps: r.overlaps, stuck: r.stuck, pairs: r.pairs.slice(0, 2), stuckList: r.stuckList.slice(0, 3) }))));
      // it saw what it judged: every look, and the traffic the levers ask for round the spot (fewer where the map has
      // fewer streets, one vehicle per 40 m of lane: Columbus Circle's 191, Union Square's 161)
      for (const r of out) { assert.ok(r.looks >= MINUTES * 120 - 1); assert.ok(r.vehicles >= 0.8 * r.target, `${r.vehicles} vehicles a look of ${r.target}`); }
      assert.deepEqual(out.map(r => [r.seed, r.overlapPairs]), out.map(r => [r.seed, 0]), JSON.stringify(out.map(r => r.pairs[0] || null)));
      assert.deepEqual(out.map(r => [r.seed, r.stuck]), out.map(r => [r.seed, 0]), JSON.stringify(out.map(r => r.stuckList.slice(0, 3))));
    });
  }
}
