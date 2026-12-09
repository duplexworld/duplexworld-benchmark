//Seam 2: the turn button and the navigation agree (NAV_BUTTON, scripts/audit_call.py). In the final 50's
// paid calls of 14 Nov the navigation told the driver a manoeuvre naming a street, the driver pressed exactly that
// turn, and the car refused it:
//dr-e08, e09, m08, m09, h07 (9 calls, 25 presses): "turn right to stay on The Embarcadero", where the road's only
//way on bends right at each signal; answered "The Embarcadero is not ahead on this road", the road he was on.
//dr-m07 (GPT Live, 166.5 s and 178 s): "turn left onto Stockton Tunl"; "Stockton Tunnel" was "not ahead on this
//road" (the map writes TUNL) and "Stockton Street" had "no left onto it there" (the left is the tunnel).
//dr-m15 (GPT Live, 132.5 s): "turn right at 11th Street" pressed while the car was making that turn, then
//"keep left onto 11th Street" (the fork 688 m on), which was held at the first crossing instead.
// Each from the record's own spot (record.jsonl: the car's x, z and heading at the press), on the whole map.
//
//cd web && node --test tests/seam2/nav-button.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";
import { createDrive } from "../../src/car/drive.js";
import { CAR } from "../../src/car/spec.js";
import { parseGraph, routeTo, instructions } from "../../src/car/route.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../../..");
const yaml = readFileSync(resolve(ROOT, "config/world.yaml"), "utf8");
const PAGE = resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]);
const DATA = join(PAGE, "data");
const built = existsSync(join(DATA, "index.json")) && existsSync(join(DATA, "route/graph.bin"));
const skip = !built && "no city page here";
const kinds = { spec: { ...Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus }])), ego: { L: CAR.length, W: CAR.width, vmax: 31, accel: 2.4, bus: false } } };

// the network's blocks round a point (the block it lies in and its eight neighbours), the car on the link of that
// street nearest the point heading that way, with buttons 2 (config/world.yaml call.buttons)
function carAt(x, z, heading, street) {
  const index = JSON.parse(readFileSync(join(DATA, "index.json"), "utf8")), G = index.grid;
  const bi = Math.floor((x - G.x0) / G.block), bj = Math.floor((z - G.z0) / G.block);
  const roads = createRoadBlocks(), raw = new Map();
  for (const b of index.network.blocks) {
    if (Math.abs(b.t[0] - bi) > 1 || Math.abs(b.t[1] - bj) > 1) continue;
    const doc = JSON.parse(readFileSync(join(DATA, index.network.dir, b.file), "utf8"));
    roads.add(b.file, doc);
    for (const L of doc.links) raw.set(L.index, L);
  }
  const net = roads.window(roads.keys());
  let best = null;
  for (const e of net.edges) {
    if (!String(e.name || "").toUpperCase().includes(street)) continue;
    const L = raw.get(e.gid);
    let acc = 0;
    for (let k = 0; k + 1 < L.pts.length; k++) {
      const [ax, az] = L.pts[k], [bx, bz] = L.pts[k + 1], dx = bx - ax, dz = bz - az, len = Math.hypot(dx, dz) || 1e-6;
      const t = Math.max(0, Math.min(1, ((x - ax) * dx + (z - az) * dz) / (len * len)));
      const off = Math.hypot(ax + t * dx - x, az + t * dz - z);
      const h = (Math.atan2(dx, -dz) * 180 / Math.PI + 360) % 360, dh = Math.min(Math.abs(h - heading), 360 - Math.abs(h - heading));
      if (dh < 60 && (!best || off < best.off)) best = { e, s: acc + t * len, off };
      acc += len;
    }
  }
  assert.ok(best && best.off < 8, `the car on ${street} near (${x}, ${z})`);
  const sim = createSim(net, { rnd: seeded(1), kinds, crosswalks: 1 });
  const drive = createDrive(sim, { kind: "ego" });
  drive.setButtons(2);
  assert.ok(drive.place(best.e, 0, Math.max(0, best.s - CAR.length / 2)));
  return { sim, drive, edge: best.e };
}
const env = { now: 0, light: null, busy: null, bodies: () => 0 };
const press = (drive, direction, at) => drive.command("turn", { direction, at });

test("dr-e08: 'turn right to stay on The Embarcadero' on The Embarcadero, where it bends right by itself, is nothing to press", { skip }, () => {
  // (the record's presses: 63.0 s on L214, 110.5 s and 133.25 s further on, 163.25 s; each refused "not ahead")
  for (const [x, z, h] of [[1883.39, -157.64, 315], [1781.18, -254.9, 348.5], [1734.15, -364.44, 339.9], [1688.73, -425.83, 319.7]]) {
    const { drive } = carAt(x, z, h, "EMBARCADERO");
    const r = press(drive, "right", "The Embarcadero");
    assert.equal(r.ok, true, `at (${x}, ${z}): ${r.note}`);
    assert.match(r.note, /^nothing to press: you are on The Embarcadero, and the road bends right by itself/);
    assert.equal(drive.state().intent ?? null, null, "nothing is set: the car follows the road");
  }
});

test("dr-m07: 'turn left onto Stockton Tunl' is the left onto the tunnel, pressed as Stockton Tunnel or as Stockton Street", { skip }, () => {
  // (166.5 s, 89 m before Stockton, and 178 s, 7 m before it; the right there is Stockton Street's open part)
  for (const [x, z] of [[312.33, -517.58], [238.16, -505.79]]) {
    const tunnel = carAt(x, z, 261, "SACRAMENTO");
    const a = press(tunnel.drive, "left", "Stockton Tunnel");
    assert.equal(a.ok, true, a.note);
    assert.match(a.note, /^set: the car will turn left onto Stockton Tunnel at that junction/);
    const street = carAt(x, z, 261, "SACRAMENTO");
    const b = press(street.drive, "left", "Stockton Street");
    assert.equal(b.ok, true, b.note);
    assert.match(b.note, /^set: the car will turn left onto Stockton Street \(Stockton Tunnel\) at that junction/);
    const right = carAt(x, z, 261, "SACRAMENTO");
    assert.match(press(right.drive, "right", "Stockton Street").note, /^set: the car will turn right onto Stockton Street at that junction/, "the street's own name still picks its own way");
  }
  // (and the junctions ahead and the navigation say the tunnel's name in full)
  const { drive } = carAt(312.33, -517.58, 261, "SACRAMENTO");
  assert.match(drive.command("junctions_ahead", {}).note, /Stockton Street and Stockton Tunnel in \d+ m/);
  const b = readFileSync(join(DATA, "route/graph.bin")), g = parseGraph(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));
  const from = g.byLink.get(369), to = g.byLink.get(303);
  assert.ok(from != null && to != null, "Sacramento Street's block before Stockton and the tunnel, in the route graph");
  const r = routeTo(g, from, to);
  assert.ok(r, "a route into the tunnel");
  const steps = instructions(g, r.links);
  assert.ok(steps.some(s => /turn left onto Stockton Tunnel/.test(s.text)), steps.map(s => s.text).join("; "));
});

test("dr-m15: the right onto 11th Street pressed again while the car makes it, then 'keep left onto 11th Street' at its fork", { skip }, () => {
  const { sim, drive } = carAt(12101.16, -1457.57, 26, "BROADWAY");   // (114.75 s, on Broadway 56 m before 11th Street)
  assert.match(press(drive, "right", "11th Street").note, /^set: the car will turn right onto 11th Street/);
  drive.command("drive", { mph: 18 });
  let t = 0;
  for (; t < 30 * 60 && !(drive.car.turn && /11TH/.test(drive.car.turn.to.name)); t++) { sim.step(1 / 30, env); drive.update(); }
  assert.ok(drive.car.turn, `the car turns onto 11th Street (after ${(t / 30).toFixed(1)} s)`);
  // (132.5 s: pressed again in the turn; was "11th Street is 112 m ahead, but there is no right onto it there")
  const again = press(drive, "right", "11th Street");
  assert.equal(again.ok, true, again.note);
  assert.match(again.note, /^nothing to press: the car is turning onto 11th Street now/);
  // (the navigation's next step then: "keep left onto 11th Street" at the fork 688 m on, where 11th Street splits;
  //held there, never at Franklin Street, the first crossing, 99 m on, where 11th Street only goes straight on)
  const keep = press(drive, "keep_left", "11th Street");
  assert.equal(keep.ok, true, keep.note);
  const m = keep.note.match(/at that junction, (\d+) m ahead/);
  assert.ok(m && +m[1] > 500, keep.note);
});

test("a keep onto the street the car is on, with no fork of it in reach, and a turn the other way to stay on it", { skip }, () => {
  // (on 11th Street, 13 m into its block from Broadway: no right keeps on 11th Street, and the road keeps on it by itself)
  const { drive } = carAt(12138.58, -1512.67, 116.9, "11TH");
  const r = press(drive, "right", "11th Street");
  assert.equal(r.ok, true, r.note);
  assert.match(r.note, /^nothing to press: you are on 11th Street already/);
  // (a street the road does not reach is still refused, as before)
  const no = press(drive, "left", "Market Street");
  assert.equal(no.ok, false);
  assert.match(no.note, /^nothing is set: Market Street is not ahead on this road/);
});
