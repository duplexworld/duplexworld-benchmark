//C11b, the map cut-out's detour soak (src/chunk/, scripts/check_task.py part B; after us101-south
// c11b_text_1 stood seven minutes at Hayes Street's end): scripted cars that make random wrong turns from points along
// each route, on a chunk's own road network as the traffic engine builds it (src/real/roadnet.js) and its own routing
// graph and navigation (src/car/nav.js), each told the way by the navigation after every wrong move. What is checked
// is that none ever comes to a road with no way on (a dead end the whole map does not have), none is left with no
// route (the navigation finding none from where it is), every route move is one the network has, and every car
// arrives. The engine's car following and signals are not driven here: the scripted drives (scripts/run_drive.py) do
// that; this is the network's shape, link by link.
//
//node tools/chunk-soak.mjs <chunk data dir> <x> <z> <heading degrees> <destination text> [--freeway]
//[--cars 40] [--seed 1] [--wrong 6] [--p 0.35]
//
// Prints one line of JSON: { dest, options: [{ id, cars, arrived, deadEnds, noRoute, badMoves, loops, wrongTurns,
// worstExtraM, outside (links driven outside the bounds), fails: [...] }], ok }.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parseGraph, destinationLink, placeIndex, routeOptions } from "../src/car/route.js";
import { createNav } from "../src/car/nav.js";
import { createRoadBlocks } from "../src/real/roadnet.js";
import { seeded } from "../src/real/seeded.js";

const argv = process.argv.slice(2);
const flag = (k, d) => { const i = argv.indexOf(k); return i >= 0 ? argv[i + 1] : d; };
const [dir, xs, zs, hs] = argv;
const words = [];
for (let i = 4; i < argv.length; i++) { if (argv[i].startsWith("--")) { if (argv[i] !== "--freeway") i++; continue; } words.push(argv[i]); }
const CARS = +flag("--cars", 40), SEED = +flag("--seed", 1), WRONG = +flag("--wrong", 6), P = +flag("--p", 0.35);
const freeway = argv.includes("--freeway");

const buf = readFileSync(join(dir, "route/graph.bin"));
const g = parseGraph(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
const places = placeIndex(JSON.parse(readFileSync(join(dir, "route/places.json"), "utf8")));
const index = JSON.parse(readFileSync(join(dir, "index.json"), "utf8"));
const bounds = index.chunk?.bounds ?? null;
const roads = createRoadBlocks();
for (const b of index.network.blocks) roads.add(b.file, JSON.parse(readFileSync(join(dir, index.network.dir, b.file), "utf8")));
const net = roads.window(index.network.blocks.map(b => b.file));
const edgeOf = new Map(net.edges.map(e => [e.gid, e]));

// the start link, as web/tools/chunk-routes.mjs finds it (the car's own start)
const x = +xs, z = +zs, h = (+hs * Math.PI) / 180, hx = Math.sin(h), hz = -Math.cos(h);
let from = -1, bd = Infinity;
for (let i = 0; i < g.n; i++) {
  if (!freeway && /^(motorway|trunk)/.test(g.classes[g.cls[i]])) continue;
  for (let k = 0; k < 4; k += 2) {
    const p = i * 6 + k, dx = g.pts[p + 2] - g.pts[p], dz = g.pts[p + 3] - g.pts[p + 1], L = Math.hypot(dx, dz) || 1;
    const d = Math.hypot((g.pts[p] + g.pts[p + 2]) / 2 - x, (g.pts[p + 1] + g.pts[p + 3]) / 2 - z);
    if (d > 150) continue;
    const c = d + (1 - (dx * hx + dz * hz) / L) * 60;
    if (c < bd) { bd = c; from = i; }
  }
}
const dest = places.search(words.join(" "))[0] ?? null;
const out = { dest: dest?.name ?? null, from: from < 0 ? null : g.link[from], cars: CARS, seed: SEED, options: [], ok: false };
if (from < 0 || !dest) { console.log(JSON.stringify(out)); process.exit(0); }
const to = destinationLink(g, dest.xz[0], dest.xz[1], from, 400);   // (the side the car reaches first, as the car's nav)
const inB = (px, pz) => !bounds || (bounds[0] <= px && px <= bounds[2] && bounds[1] <= pz && pz <= bounds[3]);
const rnd = seeded(SEED);
const at = (e, s) => { const i = g.byLink.get(e.gid); return { link: e.gid, s, x: g.pts[i * 6 + (s > 0 ? 4 : 0)], z: g.pts[i * 6 + (s > 0 ? 5 : 1)] }; };

for (const o of routeOptions(g, from, to)) {
  const r = { id: o.id, cars: 0, arrived: 0, deadEnds: 0, noRoute: 0, badMoves: 0, loops: 0, wrongTurns: 0, worstExtraM: 0, outside: 0, fails: [] };
  for (let c = 0; c < CARS; c++) {
    r.cars++;
    // a point along the route, from its start to the last few links
    const k0 = Math.floor(rnd() * Math.max(1, o.links.length - 2));
    let e = edgeOf.get(g.link[o.links[k0]]);
    const nav = createNav({ graph: g, places });
    const set = nav.setDestination(dest, e.gid, null, o.id);
    if (!set.ok) { r.noRoute++; r.fails.push({ car: c, why: "no route at the start", at: e.id }); continue; }
    const planned = nav.route.metres;
    let wrong = 0, driven = 0, fate = null;
    for (let step = 0; step < 600 && !fate; step++) {
      nav.update(at(e, 0));
      nav.update(at(e, e.len - 1));
      driven += e.len;
      const i = g.byLink.get(e.gid);
      if (!inB(g.pts[i * 6 + 2], g.pts[i * 6 + 3])) r.outside++;
      const st = nav.state();
      if (st.arrived) { fate = "arrived"; break; }
      if (st.offRoute) { fate = "no route"; break; }
      const ways = e.moves.filter(m => !m.uturn);
      if (!e.moves.length) { fate = "dead end"; break; }
      // the route's next link from here, and whether the network has that move
      const ri = nav.route.links, kk = ri.indexOf(i), nextG = kk >= 0 && kk + 1 < ri.length ? g.link[ri[kk + 1]] : null;
      const right = nextG == null ? null : e.moves.find(m => m.to.gid === nextG) ?? null;
      if (nextG != null && !right) { fate = "route move not in the network"; break; }
      const others = ways.filter(m => m !== right);
      let m = right;
      if (wrong < WRONG && others.length && rnd() < P) { m = others[Math.floor(rnd() * others.length)]; wrong++; }
      if (!m) m = ways[0] ?? e.moves[0];
      e = m.to;
    }
    r.wrongTurns += wrong;
    if (fate === "arrived") { r.arrived++; r.worstExtraM = Math.max(r.worstExtraM, Math.round(driven - planned)); continue; }
    if (fate === "dead end") r.deadEnds++; else if (fate === "no route") r.noRoute++; else if (fate) r.badMoves++; else { r.loops++; fate = "no arrival in 600 links"; }
    if (r.fails.length < 8) r.fails.push({ car: c, why: fate, at: e.id, street: e.name, x: Math.round(e.bx), z: Math.round(e.bz) });
  }
  out.options.push(r);
}
out.ok = out.options.length > 0 && out.options.every(r => r.arrived === r.cars);
console.log(JSON.stringify(out));
