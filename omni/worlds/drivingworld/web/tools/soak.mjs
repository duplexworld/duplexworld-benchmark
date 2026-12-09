// C07 stage 1: the traffic soak, without a page. The traffic engine (src/traffic/sim.js) drives the built road
// network (experiments/world/city3d/data/network, the blocks within the traffic's 1200 m window of a spot) with the
// signal plan's clock, filled round the spot as the traffic layer fills it (the lever's vehicles within 700 m, one per
// 40 m of lane at most), for minutes of world time in steps of 1/30 s. Nobody is taken away for standing still: the
// page's layer clears a jam nobody sees after 90 s, so here, where nothing is cleared, a car that stays stuck shows.
//
// Every quarter second it looks at every vehicle with checks of its own, never the engine's reasons:
//overlaps two bodies (rectangles of each kind's length and width, 5 cm in from each side, as the page test's)
//touching on one level (both on the ground, or within 2.5 m of each other's link height)
//stuck a vehicle standing (under 0.1 m/s) for more than 120 s with no red light at its line (the signal plan's
//own clock), no closure ahead, and nothing ahead that moves or itself waits for a reason: the vehicle
//whose body lies in the 8 m in front of it, followed back to whoever stands first; at a junction with no
//signal, waiting while traffic moves through it (within 40 m in the last 10 s) is a reason
//truth C08: and judged again by NYC World's traffic truth (tests/traffic-truth.js, N14's): the strip ahead its
//width and a metre either side, a car at its line on a green explained by what moves through the junction
//or waits for a reason on the first 30 m beyond, the least set of reasons that holds (truthStuck)
//
//node tools/soak.mjs <spot id | x,z> [--seed 1] [--traffic 300] [--seconds 600] [--json]
//node tools/soak.mjs --all [--seconds 600] [--jobs 12] [--out file.json] every spot, both levers, seeds 1 to 3 (or --seeds 4,5,6)
//[--off ruleA,ruleB] the engine's rules (src/real/roadnet.js RULES) switched off, to measure what each does
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn as run } from "node:child_process";
import { createRoadBlocks, levelAt, liftAt, MPH } from "../src/real/roadnet.js";
import { createSignalClock } from "../src/real/signals.js";
import { createSim } from "../src/traffic/sim.js";
import { KINDS, mixChooser } from "../src/traffic/kinds.js";
import { seeded, lifeSeed } from "../src/real/seeded.js";
import { TRAFFIC } from "../src/core/settings.js";
import { trafficCheck } from "../tests/traffic-truth.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../..");
const yaml = readFileSync(resolve(ROOT, "config/world.yaml"), "utf8");
const PAGE = resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]);

// the traffic layer's figures (src/real/layers/traffic.js)
const WINDOW = 1200, RADIUS = 700, LANE_PER_CAR = 40, STEP = 1 / 30, SEED = 1306;
const LOOK = 0.25, STUCK_S = 120, AHEAD_M = 8, PAIR_M = 0.5;

// C04's six spots (data/index.json), a freeway (US 101 and I-280 at the Alemany interchange, the C06 test's) and the
// Bay Bridge's east span (its five lanes each way side by side)
export const EXTRA_SPOTS = [
  { id: "alemany", name: "US 101 and I-280, the Alemany interchange", xz: [503, 5842] },
  { id: "bay-bridge-east", name: "the Bay Bridge's east span, side by side", xz: [6600, -3500] },
];

function loadNetwork(xz) {
  const index = JSON.parse(readFileSync(resolve(PAGE, "data/index.json"), "utf8"));
  const g = index.grid, info = index.network;
  const roads = createRoadBlocks();
  const keys = [];
  for (const b of info.blocks) {
    const box = [g.x0 + b.t[0] * g.block, g.z0 + b.t[1] * g.block, g.x0 + (b.t[0] + 1) * g.block, g.z0 + (b.t[1] + 1) * g.block];
    const dx = Math.max(box[0] - xz[0], 0, xz[0] - box[2]), dz = Math.max(box[1] - xz[1], 0, xz[1] - box[3]);
    if (Math.hypot(dx, dz) >= WINDOW) continue;
    const key = b.t.join("_");
    roads.add(key, JSON.parse(readFileSync(resolve(PAGE, "data", info.dir, b.file), "utf8")));
    keys.push(key);
  }
  return { net: roads.window(keys.sort()), index, slots: info.slots };
}

export function spotsOf(index) { return [...index.spots.map(s => ({ id: s.id, name: s.name, xz: s.xz })), ...EXTRA_SPOTS]; }

// the vehicle's pose as the page draws it: centre, heading, half sizes, the level it is on
function pose(v) {
  const e = v.turn ? v.turn.to : v.e, s = v.turn ? e.sIn : v.s;
  const lift = liftAt(e, s);
  return { id: v.id, x: v.x, z: v.z, dx: v.dx, dz: v.dz, hl: v.L / 2, hw: v.W / 2, level: levelAt(e, s), ground: lift !== null && lift < 2, v: v.v,
    height: KINDS[v.kind].size[2], link: e.id, bridge: !!e.bridge };
}
// on one level: both on the ground, or the upper one's floor below the lower one's roof (the page test's rule, by the
// links' heights)
const sameLevel = (a, b) => (a.ground && b.ground) || Math.abs(a.level - b.level) < (a.level < b.level ? a.height : b.height);
// the level solver's gap (C06's Notes): a raised road solved less than a
// tall vehicle's height over the road under or beside it (I-280's viaduct over Selby Street among them), so a truck
// below shows through the deck though the two are on different levels (not both on the ground, and more than the
// engine's 2 m apart): counted apart, by the pair of links, never as an overlap
const lowDeck = (a, b) => { const [g, d] = a.level <= b.level ? [a, b] : [b, a]; return !(g.ground && d.ground) && d.level - g.level > 2 ? `${g.link} under ${d.link}` : null; };
// two rectangles (separating axes), each `inset` in from its sides
//C08: a vehicle as the traffic truth reads it (the page's sample record's fields)
function record(v, p) {
  return { id: v.id, kind: v.kind, x: v.x, z: v.z, y: p.level, ground: p.ground, height: p.height, dx: v.dx, dz: v.dz, length: v.L, width: v.W,
    speed: v.v, link: p.link, along: v.turn ? null : v.s, turning: v.turn ? v.turn.type : null, next: !v.turn && v.next ? v.next.m.to.id : null, lane: v.lane, waitingFor: v.waitFor };
}
export function rectsTouch(a, b, inset = 0.05) {
  const dx = b.x - a.x, dz = b.z - a.z;
  if (dx * dx + dz * dz > (a.hl + a.hw + b.hl + b.hw) ** 2) return false;
  for (const [ux, uz] of [[a.dx, a.dz], [-a.dz, a.dx], [b.dx, b.dz], [-b.dz, b.dx]]) {
    const ra = Math.abs(a.dx * ux + a.dz * uz) * (a.hl - inset) + Math.abs(-a.dz * ux + a.dx * uz) * (a.hw - inset);
    const rb = Math.abs(b.dx * ux + b.dz * uz) * (b.hl - inset) + Math.abs(-b.dz * ux + b.dx * uz) * (b.hw - inset);
    if (Math.abs(dx * ux + dz * uz) >= ra + rb) return false;
  }
  return true;
}

export function soak({ xz, seed = 1, traffic = 300, seconds = 600, sim: simOptions = {}, onLook = null, off = [] }) {
  const { net, slots } = loadNetwork(xz);
  // (rules switched off by name, to measure what each does)
  if (off.length) net.rules = { ...net.rules, ...Object.fromEntries(off.map(k => [k, false])) };
  const clock = createSignalClock();
  clock.sync(net);
  const rnd = seeded(lifeSeed(SEED, seed));
  const spec = Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], H: KINDS[k].size[2], vmax: KINDS[k].vmax,
    accel: KINDS[k].accel, bus: !!KINDS[k].bus, top: k === "garbage" ? 55 * MPH : undefined }]));
  const pickKind = mixChooser(/** @type {[string, number][]} */ (Object.entries(KINDS).filter(([k, v]) => v.moving > 0 && k !== "taxi" && !v.bus).map(([k, v]) => [k, v.moving])));
  const sim = createSim(net, { rnd, kinds: { spec }, crosswalks: slots, ...simOptions });
  //the spawn pool and lane metres near the spot (the layer's nearby)
  const nearLinks = [];
  let laneMetres = 0;
  for (const e of net.edges) {
    let inside = 0;
    for (let k = 0; k < e.px.length - 1; k++) if (Math.hypot((e.px[k] + e.px[k + 1]) / 2 - xz[0], (e.pz[k] + e.pz[k + 1]) / 2 - xz[1]) < RADIUS) inside += e.cum[k + 1] - e.cum[k];
    if (inside > 0) { nearLinks.push(e); laneMetres += inside * e.lanes.length; }
  }
  const target = Math.min(traffic, Math.floor(laneMetres / LANE_PER_CAR));
  const where = (x, z) => { const d = Math.hypot(x - xz[0], z - xz[1]); return d <= RADIUS && rnd() < Math.exp(-Math.max(0, d - 80) / 220); };
  let filled = false;
  function populate() {
    // vehicles that drove off past the radius are gone, as the page's are once nobody sees them
    for (let i = sim.vehicles.length - 1; i >= 0; i--) { const v = sim.vehicles[i]; if (Math.hypot(v.x - xz[0], v.z - xz[1]) > RADIUS + 150) sim.remove(v); }
    const near = sim.vehicles.filter(v => Math.hypot(v.x - xz[0], v.z - xz[1]) <= RADIUS).length;
    for (let n = filled ? Math.min(target - near, 6) : target - near; n > 0; n--) sim.spawn(pickKind(rnd()), where, filled ? 16 : 200, nearLinks);
    filled = true;
  }
  const lightNow = { go: false, amber: false, remaining: 0 };
  const env = { now: 0, light: (node, grp) => { const l = clock.light(node, grp); if (!l) return null; Object.assign(lightNow, l); return lightNow; }, vanish: () => true, busy: null, bodies: null };

  // C08: the traffic truth, from the map's links and junctions and the signal plan's clock
  const links = Object.fromEntries(net.edges.map(e => [e.id, { to: e.to, sStop: e.sStop, cwIn: e.cwIn, cwOut: e.cwOut }]));
  const nodes = Object.fromEntries(net.nodes.map(n => [n.id, { x: n.x, z: n.z }]));
  const truth = trafficCheck({ links, nodes, light: id => { const e = net.byId.get(id); const l = e && clock.plans.get(e.to) ? clock.light(e.to, e.axis) : null; return l ? !l.go || l.amber : null; } });
  const out = { xz, seed, traffic, seconds, target, looks: 0, overlapLooks: 0, lowDeck: new Set(), overlapPairs: new Set(), stuckPairs: new Set(), stuck: new Map(), worstStuck: 0, steps: [], moved: 0, near: 0 };
  const stoppedAt = new Map(), lastMoved = new Map();
  populate();
  let t = 0, nextLook = LOOK;
  const nodeOf = new Map(net.nodes.map(n => [n.id, n]));
  while (t < seconds - 1e-9) {
    const t0 = performance.now();
    env.now = clock.time;
    sim.step(STEP, env);
    clock.advance(STEP);
    t += STEP;
    out.steps.push(performance.now() - t0);
    if (t + 1e-9 < nextLook) continue;
    nextLook += LOOK;
    populate();
    out.looks++;
    const ps = sim.vehicles.map(pose);
    const byId = new Map(sim.vehicles.map(v => [v.id, v]));
    for (const v of sim.vehicles) {
      if (v.v >= 0.1) { stoppedAt.delete(v.id); lastMoved.set(v.id, t); } else if (!stoppedAt.has(v.id)) stoppedAt.set(v.id, t);
    }
    // overlaps, in 16 m cells
    const cells = new Map();
    for (const p of ps) { const k = Math.floor(p.x / 16) * 100003 + Math.floor(p.z / 16); if (!cells.has(k)) cells.set(k, []); cells.get(k).push(p); }
    let any = false;
    for (const a of ps) {
      const ci = Math.floor(a.x / 16), ck = Math.floor(a.z / 16);
      for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) for (const b of cells.get((ci + di) * 100003 + ck + dk) || []) {
        if (b.id <= a.id || !sameLevel(a, b) || !rectsTouch(a, b)) continue;
        const low = lowDeck(a, b);
        if (low) { out.lowDeck.add(low); continue; }
        any = true;
        out.overlapPairs.add(`${a.id}-${b.id}`);
      }
    }
    if (any) out.overlapLooks++;
    // stuck: standing over STUCK_S with no reason of its own
    const memo = new Map();
    const ahead = p => {
      // the nearest body in the AHEAD_M in front of p's front, on its level
      let best = null, bd = Infinity;
      const cx = p.x + p.dx * (p.hl + AHEAD_M / 2), cz = p.z + p.dz * (p.hl + AHEAD_M / 2);
      const box = { x: cx, z: cz, dx: p.dx, dz: p.dz, hl: AHEAD_M / 2, hw: p.hw, level: p.level, ground: p.ground, height: p.height };
      const ci = Math.floor(cx / 16), ck = Math.floor(cz / 16);
      for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) for (const o of cells.get((ci + di) * 100003 + ck + dk) || []) {
        if (o.id === p.id || !sameLevel(p, o) || !rectsTouch(box, o, 0)) continue;
        const d = (o.x - p.x) * p.dx + (o.z - p.z) * p.dz;
        if (d < bd) { bd = d; best = o; }
      }
      return best;
    };
    const posesById = new Map(ps.map(p => [p.id, p]));
    function reason(id, seen) {
      if (memo.has(id)) return memo.get(id);
      const v = byId.get(id), p = posesById.get(id);
      if (!v || v.v >= 0.1 || t - (stoppedAt.get(id) ?? t) < 1) return "moving";
      if (seen.has(id)) return null; // a ring of vehicles each waiting for the next: nobody's reason
      seen.add(id);
      let r = null;
      if (!v.turn) {
        const e = v.e, toLine = e.sStop - (v.s + v.L / 2);
        if (toLine < 8 && toLine > -1) {
          const plan = clock.plans.get(e.to);
          if (plan && !clock.light(e.to, e.axis)?.go) r = "red";
          else if (!plan) {
            // no signal: waiting for traffic that is moving through the junction
            const n = nodeOf.get(e.to);
            if (n && sim.vehicles.some(o => o !== v && t - (lastMoved.get(o.id) ?? -1e9) < 10 && Math.hypot(o.x - n.x, o.z - n.z) < 40)) r = "junction traffic";
          }
        }
        if (!r && e.blockAt != null && e.blockAt - (v.s + v.L / 2) < AHEAD_M + 2) r = "closure";
      }
      if (!r) { const o = ahead(p); if (o) r = reason(o.id, seen) ? "ahead" : null; }
      memo.set(id, r);
      return r;
    }
    const flagged = new Set();
    for (const v of sim.vehicles) {
      const since = stoppedAt.get(v.id);
      if (since === undefined || t - since <= STUCK_S) continue;
      const r = reason(v.id, new Set());
      if (r) continue;
      flagged.add(v.id);
      out.worstStuck = Math.max(out.worstStuck, t - since);
      if (!out.stuck.has(v.id)) out.stuck.set(v.id, { id: v.id, kind: v.kind, link: v.turn ? `${v.e.id}>${v.turn.to.id}` : v.e.id, lane: v.lane, wantLane: v.wantLane, ghost: v.ghost,
        lat: +v.lat.toFixed(2), laneLat: v.turn ? null : v.e.lanes[v.lane], waitFor: v.waitFor, x: +v.x.toFixed(1), z: +v.z.toFixed(1), since: +since.toFixed(1) });
    }
    // stuck pairs: two stuck vehicles in contact (bodies within 2 x PAIR_M) other than one queued nose to tail behind the other
    // in line: side by side, at an angle or nose to nose, the mark of two that met and stayed
    for (const id of flagged) {
      const a = posesById.get(id);
      for (const id2 of flagged) {
        if (id2 <= id) continue;
        const b = posesById.get(id2);
        if (!sameLevel(a, b) || !rectsTouch(a, b, -PAIR_M)) continue;
        const inLine = Math.abs(a.dx * b.dx + a.dz * b.dz) > 0.97 && Math.abs(-(b.x - a.x) * a.dz + (b.z - a.z) * a.dx) < 1.0;
        if (!inLine) out.stuckPairs.add(`${id}-${id2}`);
      }
    }
    truth.look(t, sim.vehicles.map((v, i) => record(v, ps[i])));
    if (onLook) onLook(t, sim, out, { clock, net, flagged, truth });
    out.near += sim.vehicles.length; out.moved += sim.vehicles.filter(v => v.v > 0.5).length;
  }
  const st = [...out.steps].sort((a, b) => a - b);
  const tr = truth.result();
  return { truthStuck: tr.stuck, truthOverlapPairs: tr.overlapPairs, truthStuckList: tr.stuckList, xz, seed, traffic, seconds, target, looks: out.looks, overlapLooks: out.overlapLooks, overlapPairs: out.overlapPairs.size, lowDeck: [...out.lowDeck].sort(),
    stuck: out.stuck.size, stuckPairs: out.stuckPairs.size, stuckPairList: [...out.stuckPairs].slice(0, 12), worstStuck: +out.worstStuck.toFixed(1), stuckList: [...out.stuck.values()].slice(0, 12),
    examplePairs: [...out.overlapPairs].slice(0, 12), meanVehicles: +(out.near / Math.max(1, out.looks)).toFixed(1),
    movingShare: +(out.moved / Math.max(1, out.near)).toFixed(3), exits: sim.exits,
    stepMedianMs: +st[Math.floor(st.length / 2)].toFixed(3), step95Ms: +st[Math.floor(st.length * 0.95)].toFixed(3) };
}

const arg = (name, d) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : d; };
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const seconds = +arg("seconds", 600);
  if (process.argv.includes("--all")) {
    const index = JSON.parse(readFileSync(resolve(PAGE, "data/index.json"), "utf8"));
    const jobs = [];
    for (const s of spotsOf(index)) for (const traffic of [TRAFFIC.initial, TRAFFIC.max]) for (const seed of arg("seeds", "1,2,3").split(",").map(Number)) jobs.push({ spot: s.id, traffic, seed });
    const width = +arg("jobs", 12), results = [];
    let next = 0;
    await Promise.all(Array.from({ length: width }, async () => {
      while (next < jobs.length) {
        const j = jobs[next++];
        const text = await new Promise((ok, bad) => {
          let buf = "";
          const p = run(process.execPath, [fileURLToPath(import.meta.url), j.spot, "--seed", String(j.seed), "--traffic", String(j.traffic), "--seconds", String(seconds), "--json", "--off", arg("off", "")]);
          p.stdout.on("data", d => (buf += d));
          p.stderr.on("data", d => process.stderr.write(d));
          p.on("close", c => (c ? bad(new Error(`${j.spot} exit ${c}`)) : ok(buf)));
        });
        const r = { spot: j.spot, ...JSON.parse(text) };
        results.push(r);
        console.log(`${r.spot.padEnd(16)} traffic ${String(r.traffic).padStart(3)} seed ${r.seed}: ${r.meanVehicles} vehicles, overlap pairs ${r.overlapPairs}, stuck ${r.stuck} (worst ${r.worstStuck} s, stuck pairs ${r.stuckPairs}), truth ${r.truthStuck}, step ${r.stepMedianMs} ms`);
      }
    }));
    results.sort((a, b) => a.spot.localeCompare(b.spot) || a.traffic - b.traffic || a.seed - b.seed);
    const sum = k => results.reduce((t, r) => t + r[k], 0);
    const total = { runs: results.length, overlapPairs: sum("overlapPairs"), stuck: sum("stuck"), stuckPairs: sum("stuckPairs"), truthStuck: sum("truthStuck"),
      truthAtDefault: results.filter(r => r.traffic === TRAFFIC.initial).reduce((t, r) => t + r.truthStuck, 0),
      stuckAtDefault: results.filter(r => r.traffic === TRAFFIC.initial).reduce((t, r) => t + r.stuck, 0),
      runsWithOverlap: results.filter(r => r.overlapPairs).length, runsWithStuck: results.filter(r => r.stuck).length };
    console.log(JSON.stringify(total));
    if (arg("out")) writeFileSync(arg("out"), JSON.stringify({ at: new Date().toISOString(), seconds, total, results }, null, 1));
  } else {
    const id = process.argv[2];
    const index = JSON.parse(readFileSync(resolve(PAGE, "data/index.json"), "utf8"));
    const xz = /,/.test(id) ? id.split(",").map(Number) : spotsOf(index).find(s => s.id === id)?.xz;
    if (!xz) throw new Error(`no spot ${id}`);
    const r = soak({ xz, seed: +arg("seed", 1), traffic: +arg("traffic", 300), seconds, off: arg("off", "").split(",").filter(Boolean) });
    console.log(process.argv.includes("--json") ? JSON.stringify(r) : JSON.stringify(r, null, 1));
  }
}
