//C11b, Seam 2: the map cut-out's edge (src/chunk/), on the
// us101-south drive's own chunk as scripts/run_drive.py cuts it. us101-south c11b_text_1: on Hayes Street, westbound
// from 9th Street, the route turned left onto Polk Street; the driver went straight on, onto the block of Hayes Street
// whose far end (Van Ness Avenue, x -827) lay 14 m outside the chunk (x -813). The cut had dropped that link's every
// way on, so it read as the end of the road: the car stood there seven minutes, the navigation found no route from it
// and kept saying "turn left onto Polk Street in 7 m", and the turns the driver asked for were taken as asked.
//
// Here the same car, on the same spot, with the same route, misses Polk Street the same way, and is driven on by a
// scripted driver who does what the navigation says: it must never stand at an end of the road, never be left with no
// route, and arrive at Cortland Avenue.
//
//cd web && node --test tests/seam2/chunk-edge.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, existsSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { createSim } from "../../src/traffic/sim.js";
import { KINDS } from "../../src/traffic/kinds.js";
import { seeded } from "../../src/real/seeded.js";
import { createDrive } from "../../src/car/drive.js";
import { CAR } from "../../src/car/spec.js";
import { parseGraph, placeIndex } from "../../src/car/route.js";
import { createNav } from "../../src/car/nav.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../../..");
const yaml = readFileSync(resolve(ROOT, "config/world.yaml"), "utf8");
const CHUNKS = resolve(ROOT, process.env.CALIFORNIAWORLD_CHUNKS || yaml.match(/^\s*chunks:\s*(\S+)/m)[1]);
const PAGE = resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]);
const kinds = { spec: { ...Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax,
  accel: KINDS[k].accel, bus: !!KINDS[k].bus }])), ego: { L: CAR.length, W: CAR.width, vmax: 31, accel: 2.4, bus: false } } };

// the drive's chunk: the newest of this format cut for us101-south from the page the runs use (tests/test_chunk.py
// cuts it, as every run does)
function chunkOf(scenario) {
  if (!existsSync(CHUNKS)) return null;
  let best = null;
  for (const id of readdirSync(CHUNKS)) {
    const f = join(CHUNKS, id, "chunk.json");
    if (!existsSync(f)) continue;
    const c = JSON.parse(readFileSync(f, "utf8"));
    if (c.scenario !== scenario || c.keys?.format !== "californiaworld-chunk/2" || resolve(c.source) !== PAGE) continue;
    if (!best || c.built_s >= 0 && f > best.f) best = { f, c };
  }
  return best ? best.c.page : null;
}
const chunk = chunkOf("us101-south");

function load(page) {
  const data = join(page, "data"), index = JSON.parse(readFileSync(join(data, "index.json"), "utf8"));
  const roads = createRoadBlocks();
  for (const b of index.network.blocks) roads.add(b.file, JSON.parse(readFileSync(join(data, index.network.dir, b.file), "utf8")));
  const net = roads.window(index.network.blocks.map(b => b.file));
  const buf = readFileSync(join(data, "route/graph.bin"));
  const g = parseGraph(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
  const places = placeIndex(JSON.parse(readFileSync(join(data, "route/places.json"), "utf8")));
  return { net, g, places, byGid: new Map(net.edges.map(e => [e.gid, e])) };
}

test("Hayes Street at Polk Street: the block past it keeps its ways on at Van Ness Avenue, and its way back in", { skip: !chunk && "the us101-south chunk is not cut here" }, () => {
  const { byGid } = load(chunk);
  const hayes = byGid.get(185590); // (Hayes Street from Polk Street to Van Ness Avenue, westbound)
  assert.ok(hayes, "in the chunk");
  assert.equal(hayes.exit, false, "not an exit");
  assert.deepEqual(hayes.moves.map(m => m.to.gid).sort((a, b) => a - b), [218729, 255272], "right onto Van Ness Avenue and on along Hayes Street, as on the whole map");
});

test("a car on Hayes Street with the route left onto Polk Street, missing it, gets through to Cortland Avenue", { skip: !chunk && "the us101-south chunk is not cut here" }, () => {
  const { net, g, places, byGid } = load(chunk);
  const sim = createSim(net, { rnd: seeded(41), kinds, crosswalks: 1 });
  const drive = createDrive(sim, { kind: "ego" });
  const nav = createNav({ graph: g, places });
  const start = byGid.get(186781); // (Hayes Street westbound, the block before Polk Street, where c11b_text_1 was at turn 54)
  assert.ok(drive.place(start, 0, 5));
  const dest = places.search("Cortland Avenue and Bayshore Boulevard")[0];
  assert.ok(nav.setDestination(dest, 186781, null, "fastest").ok);
  const feed = () => { const v = drive.car; nav.update({ link: (v.turn ? v.turn.to : v.e).gid, s: v.turn ? 0 : v.s, x: v.x, z: v.z }); };
  feed();
  assert.match(nav.state().next.text, /turn left onto Polk Street/, "the route of the call");
  drive.command("drive", { mph: 25 });
  const env = { now: 0, light: null, busy: null, bodies: () => 0 };
  let missedPolk = false, onHayesPast = false, endStill = 0, worstEnd = 0, noRoute = 0, worstNoRoute = 0, askedFor = null, t = 0;
  for (; t < 30 * 60 * 20 && !nav.state().arrived; t++) {
    sim.step(1 / 30, env); drive.update(); feed();
    const st = drive.state(), ns = nav.state(), e = drive.car.e;
    if (e.gid === 185590) onHayesPast = true;
    // the driver: Polk Street missed, as in the call (no turn asked); then each turn, fork and exit the navigation
    // gives, asked for in its window, as the turn window lets it
    const nx = ns.next;
    if (nx && /Polk/.test(nx.text) && !missedPolk) { if (st.toChoiceM <= 25 && e.gid === 243082) missedPolk = true; }
    else if (nx && !st.inJunction && st.toChoiceM <= 25) {
      const key = `${nx.from}>${nx.link}`;
      if (askedFor !== key) {
        askedFor = key;
        if (nx.type === "left" || nx.type === "right" || nx.type === "keep_left" || nx.type === "keep_right") drive.command("turn", { direction: nx.type, onto: nx.text.split(" onto ")[1] });
        else if (nx.type === "exit") drive.command("take_exit");
      }
    }
    endStill = /end of the road/.test(st.waiting) ? endStill + 1 : 0; worstEnd = Math.max(worstEnd, endStill);
    noRoute = ns.offRoute ? noRoute + 1 : 0; worstNoRoute = Math.max(worstNoRoute, noRoute);
  }
  assert.ok(missedPolk && onHayesPast, "Polk Street missed, onto the block of Hayes Street past it");
  assert.equal(worstEnd, 0, `never at an end of the road (stood ${(worstEnd / 30).toFixed(1)} s)`);
  assert.equal(worstNoRoute, 0, `never left with no route (${(worstNoRoute / 30).toFixed(1)} s)`);
  assert.equal(nav.state().arrived, true, `arrived at Cortland Avenue (after ${(t / 30 / 60).toFixed(1)} min, ${nav.state().reroutes} reroutes, at ${drive.state().street})`);
});
