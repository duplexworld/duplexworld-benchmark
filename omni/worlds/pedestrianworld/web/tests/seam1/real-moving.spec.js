// the real Midtown's moving life : the road network's signals, the traffic, the
// crowd, the two together and the walker among them, checked through test mode. Expected values come from outside the
// code: the spec's stated signal plan (its Notes), the frozen map's own records (its centrelines' directions, stop
// lines, crossings, bus shelters) and the walk network as built from the map.
import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { BUILT, INDEX, INDEX_PATH, PLACES, plan, releaseMap, openReal, rings, inside } from "./real-helpers.js";

test.skip(!BUILT || !INDEX?.network, "the real Midtown's road network () is not built");

// the plan the spec's Notes state: a 90 s cycle, 2 s of all red after every green, the last 3 s of a green amber
const PLAN = { cycle: 90, allRed: 2, amber: 3, wave: 10,
  // the greens (amber included), the avenue first: by how many roads meet there (one: a road over a signalled
  // crossing of its own, its walk the rest); a crossing's flashing don't walk at least 5 s, its steady walk at least 7 s
  greens: { 1: [58], 2: [52, 34], 3: [36, 24, 24] }, flashMin: 5, walkMin: 7 };

test("every signalled junction gives one road green at a time, amber at its end, all red between, and the walk only while the crossed road is red", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page);
  const r = await page.evaluate(PLAN => {
    const w = window.__world, net = w.act("real-roadnet", "net");
    const out = { junctions: 0, bad: [], walks: 0, flashes: 0, byRoads: {} };
    for (const n of w.act("real-signals", "signalled")) {
      const node = net.nodes[n];
      const keys = node.groups.map(g => g.key);
      const L = (k, t) => w.act("real-signals", "light", n, k, t);
      const greens = new Map(keys.map(k => [k, []])); // each road's green intervals [from, to) in the cycle
      let red = 0, minRed = Infinity, seenGreen = false;
      const zebraTime = {};
      out.junctions++;
      for (let t = 0; t < PLAN.cycle; t += 0.25) {
        const on = keys.filter(k => L(k, t)?.go);
        if (on.length > 1) out.bad.push(`${n}: ${on.join(" and ")} green together at ${t}`);
        for (const k of on) {
          const list = greens.get(k);
          if (!list.length || list[list.length - 1][1] < t - 0.01) list.push([t, t + 0.25]); else list[list.length - 1][1] = t + 0.25;
        }
        if (on.length) { if (seenGreen && red > 0) minRed = Math.min(minRed, red); red = 0; seenGreen = true; } else red += 0.25;
        // a walk across a road while that road is green never happens
        for (const slot of node.zebras) {
          const z = w.act("real-signals", "zebra", slot, t);
          if (!z.controlled) continue;
          const c = (zebraTime[slot] = zebraTime[slot] || { walk: 0, flash: 0 });
          if (z.walk) c.walk += 0.25;
          if (z.flash) c.flash += 0.25;
          const across = net.zebras[slot].across;
          if ((z.walk || z.flash) && keys.includes(across) && L(across, t)?.go) out.bad.push(`${n}: walk across ${across} on its green at ${t}`);
          if (z.walk) out.walks++;
          if (z.flash) out.flashes++;
        }
      }
      for (const [k, list] of greens) {
        // a green that wraps round the cycle's end is one green
        const runs = list.length > 1 && list[0][0] === 0 && list[list.length - 1][1] >= PLAN.cycle ? list.length - 1 : list.length;
        if (runs !== 1) { out.bad.push(`${n}: ${k} green ${runs} times a cycle`); continue; }
        // amber in the last 3 s of the green, not before
        const [, to] = list[list.length - 1];
        const end = to >= PLAN.cycle && list[0][0] === 0 ? list[0][1] + PLAN.cycle : to;
        if (!L(k, end - 2.9)?.amber) out.bad.push(`${n}: ${k} not amber 2.9 s before its red`);
        if (L(k, end - 3.3)?.amber) out.bad.push(`${n}: ${k} amber 3.3 s before its red`);
      }
      if (keys.length > 1 && minRed < PLAN.allRed - 0.26) out.bad.push(`${n}: only ${minRed} s all red`);
      // each road's green as the plan states, in the order of its roads (the avenue first)
      const want = PLAN.greens[keys.length];
      out.byRoads[keys.length] = (out.byRoads[keys.length] || 0) + 1;
      if (!want) out.bad.push(`${n}: ${keys.length} roads`);
      else keys.forEach((k, i) => {
        const got = greens.get(k).reduce((s, [a, b]) => s + b - a, 0);
        if (Math.abs(got - want[i]) > 0.3) out.bad.push(`${n}: ${k} green ${got} s, the plan ${want[i]} s`);
      });
      for (const [slot, c] of Object.entries(zebraTime)) {
        if (c.walk >= PLAN.cycle - 0.26) continue; // no road there crosses it: the walk all cycle (the Notes)
        if (c.walk < PLAN.walkMin - 0.26) out.bad.push(`${n}: crossing ${slot} walk ${c.walk} s`);
        if (c.flash < PLAN.flashMin - 0.26) out.bad.push(`${n}: crossing ${slot} flashing ${c.flash} s`);
      }
    }
    return out;
  }, PLAN);
  expect(r.junctions).toBeGreaterThan(150);
  expect(r.bad.slice(0, 20)).toEqual([]);
  expect(r.walks).toBeGreaterThan(1000);
  expect(r.flashes).toBeGreaterThan(100);
  expect(r.byRoads[2]).toBeGreaterThan(100); // (most junctions: an avenue and a street)
});

test("a one-way avenue gets a green wave: each junction's green comes later by the distance at 10 m/s", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(PLAN => {
    const w = window.__world, net = w.act("real-roadnet", "net");
    // the signalled junctions where Lexington Avenue (one way, downtown) is the major road, in the way it is driven
    const lex = w.act("real-signals", "signalled").map(n => net.nodes[n]).filter(n => n.groups[0].key === "Lexington Ave" && n.groups[0].wave);
    const d = lex[0].groups[0].wave;
    lex.sort((a, b) => (a.x * d[0] + a.z * d[1]) - (b.x * d[0] + b.z * d[1]));
    const start = n => { // when in the cycle its avenue turns green
      for (let t = 0; t < PLAN.cycle; t += 0.1) if (w.act("real-signals", "light", n.id, "Lexington Ave", t)?.go && !w.act("real-signals", "light", n.id, "Lexington Ave", t - 0.1)?.go) return t;
      return null;
    };
    const gaps = [];
    for (let i = 1; i < lex.length; i++) {
      const metres = Math.hypot(lex[i].x - lex[i - 1].x, lex[i].z - lex[i - 1].z);
      const later = (((start(lex[i]) - start(lex[i - 1])) % PLAN.cycle) + PLAN.cycle) % PLAN.cycle;
      gaps.push([metres / PLAN.wave, later]);
    }
    return gaps;
  }, PLAN);
  expect(r.length).toBeGreaterThan(4);
  for (const [want, got] of r) expect(Math.abs(want - got)).toBeLessThan(0.6);
});

test("the signal heads show the phase: each vehicle head its approach's light, each walk head its crossing's walk", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(() => {
    const w = window.__world;
    const seen = new Set(), bad = [];
    for (let k = 0; k < 8; k++) {
      w.advance(11);
      for (const h of w.act("real-things", "heads")) {
        seen.add(h.shows);
        if (h.type === "vehicle" && h.group) {
          const l = w.act("real-signals", "light", h.node, h.group);
          const want = l ? (l.go ? (l.amber ? "amber" : "green") : "red") : "dark";
          if (h.shows !== want) bad.push([h, want]);
        }
        if (h.type === "walk" && h.slot) {
          const z = w.act("real-signals", "zebra", h.slot);
          const want = !z.controlled ? "dark" : z.walk ? "walk" : z.flash ? "flash" : "hand";
          if (h.shows !== want) bad.push([h, want]);
        }
      }
    }
    return { seen: [...seen], bad: bad.slice(0, 5) };
  });
  expect(r.bad).toEqual([]);
  for (const name of ["red", "green", "walk", "hand"]) expect(r.seen).toContain(name);
  // with the signals off the heads go dark
  await openReal(page, "off=real-signals");
  const dark = await page.evaluate(() => { window.__world.advance(1); return window.__world.state().counts["real-things"].heads; });
  expect(Object.entries(dark).filter(([k, n]) => k !== "dark" && n > 0)).toEqual([]);
});

test("the road network view starts off; on, it draws every lane, stop line and crossing and colours them as the signals show", async ({ page }) => {
  await openReal(page);
  expect((await page.evaluate(() => window.__world.state().layers))["real-network-view"]).toBe(false);
  await openReal(page, "on=real-network-view");
  const r = await page.evaluate(() => {
    const w = window.__world;
    w.advance(0.5);
    const c = w.act("real-network-view", "colours"), s = w.state().counts;
    const net = w.act("real-roadnet", "net"), bad = [];
    for (const e of net.edges) {
      if (e.exit) continue;
      const l = w.act("real-signals", "light", e.to, e.axis);
      const want = l ? (l.go ? (l.amber ? "amber" : "green") : "red") : e.stopSign ? "stop" : "yield";
      if (c.stops[e.id] !== want) bad.push([e.id, c.stops[e.id], want]);
    }
    return { report: s["real-network-view"], links: s["real-roadnet"].links, bad: bad.slice(0, 5) };
  });
  expect(r.bad).toEqual([]);
  expect(r.report.stops).toBeGreaterThan(r.links * 0.8);
  expect(r.report.zebras).toBeGreaterThan(600);
  expect(r.report.turns).toBeGreaterThan(r.links);
});

// ---- stage 2: the traffic moves --------------------------------------------------------------------------------------

// what the frozen map says, for the checks: each centreline with its direction of travel, the stop lines, the bus
// shelters; and DOT's bus lanes as painted (lanes.json, the lane paint's records) with their hours
function mapFacts() {
  const f = releaseMap().features;
  const streets = f.filter(q => q.properties.kind === "street" && ["FT", "TF", "TW"].includes(q.properties.trafdir))
    .map(q => ({ name: q.properties.name, trafdir: q.properties.trafdir, level: q.properties.level, pts: q.geometry.coordinates }));
  // the stop lines the map paints before its crossing (some it paints in the crossing or past it, at the junction's far
  // side: cars stop before the crossing there, so those lines say nothing), measured along their own piece of street
  // from the junction end they stand at
  const crossings = f.filter(q => q.properties.kind === "area" && q.properties.area === "crossing").flatMap(q => rings(q.geometry));
  const pieces = new Map(), seen = new Map();
  for (const q of f) {
    if (q.properties.kind !== "street") continue;
    const id = q.properties.id, n = (seen.get(id) || 0) + 1;
    seen.set(id, n);
    pieces.set(n === 1 ? id : `${id}/${n}`, q.geometry.coordinates);
  }
  const along = (line, p) => { // distance along a polyline to the point on it nearest p
    let best = Infinity, at = 0, run = 0;
    for (let i = 0; i < line.length - 1; i++) {
      const a = line[i], b = line[i + 1], dx = b[0] - a[0], dz = b[1] - a[1], L = Math.hypot(dx, dz) || 1e-9;
      const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / (L * L)));
      const d = Math.hypot(a[0] + dx * t - p[0], a[1] + dz * t - p[1]);
      if (d < best) { best = d; at = run + t * L; }
      run += L;
    }
    return [at, run, best];
  };
  const stops = f.filter(q => q.properties.kind === "lane_line" && q.properties.lane_line === "stop")
    .map(q => ({ of: q.properties.of, end: q.properties.at_end, pts: q.geometry.coordinates }))
    .filter(q => {
      const line = pieces.get(q.of);
      if (!line) return false;
      const m = [(q.pts[0][0] + q.pts[1][0]) / 2, (q.pts[0][1] + q.pts[1][1]) / 2];
      const [s, total] = along(line, m);
      const fromEnd = x => (q.end === "end" ? total - x : x);
      const d = fromEnd(s);
      // every crossing over this piece within 30 m of that end lies wholly between the line and the junction
      return !crossings.some(r => {
        const ds = r.map(p => along(line, p)).filter(([, , off]) => off < 15).map(([x]) => fromEnd(x));
        return ds.length && Math.min(...ds) < 30 && Math.max(...ds) > d - 0.3;
      });
    });
  const shelters = Object.fromEntries(f.filter(q => q.properties.kind === "marker" && q.properties.marker === "bus_shelter")
    .map(q => [q.properties.id, q.geometry.coordinates]));
  const lanes = JSON.parse(readFileSync(join(INDEX_PATH, "..", "lanes.json"), "utf8")).lanes.filter(l => l.kind === "bus_lane");
  return { streets, stops, shelters, busLanes: lanes.map(l => ({ line: l.line, hours: l.hours, days: l.days })) };
}

test("over 10 minutes at the highest levers no car drives against a one-way, in a bus lane in its hours, across a stop line on red, into another or into a person, and nobody steps in front of a car that could not stop", async ({ page }) => {
  test.setTimeout(2_400_000);
  await openReal(page, "traffic=300&people=1500&clock=manual&seed=3");
  const facts = mapFacts();
  const spots = ["grandCentral", "timesSquare", "unionSquare", "columbusCircle", "grandCentral"].map(k => plan(PLACES[k].lat, PLACES[k].lon));
  spots.push(plan(40.7497, -73.9877)); // Herald Square (Wikipedia)
  const r = await page.evaluate(({ facts, spots }) => {
    const w = window.__world;
    // ---- the test's own geometry
    const seg2 = (px, pz, a, b) => {
      const dx = b[0] - a[0], dz = b[1] - a[1], L = dx * dx + dz * dz || 1e-9;
      const t = Math.max(0, Math.min(1, ((px - a[0]) * dx + (pz - a[1]) * dz) / L));
      return [(a[0] + dx * t - px) ** 2 + (a[1] + dz * t - pz) ** 2, dx, dz];
    };
    const nearestLine = (x, z, lines, within) => {
      let best = null, bd = within * within;
      for (const l of lines) for (let i = 0; i < l.pts.length - 1; i++) {
        const [d, dx, dz] = seg2(x, z, l.pts[i], l.pts[i + 1]);
        if (d < bd) { bd = d; best = { l, dx, dz }; }
      }
      return best;
    };
    const cross = (a, b, c, d) => { // do segments ab and cd cross?
      const o = (p, q, r) => Math.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]));
      return o(a, b, c) !== o(a, b, d) && o(c, d, a) !== o(c, d, b);
    };
    const touch = (a, b) => { // two vehicles' bodies (separating axes)
      const ax = [[a.dx, a.dz], [-a.dz, a.dx], [b.dx, b.dz], [-b.dz, b.dx]], dx = b.x - a.x, dz = b.z - a.z;
      for (const [ux, uz] of ax) {
        const ra = Math.abs(a.dx * ux + a.dz * uz) * a.length / 2 + Math.abs(-a.dz * ux + a.dx * uz) * a.width / 2;
        const rb = Math.abs(b.dx * ux + b.dz * uz) * b.length / 2 + Math.abs(-b.dz * ux + b.dx * uz) * b.width / 2;
        if (Math.abs(dx * ux + dz * uz) >= ra + rb) return false;
      }
      return true;
    };
    // DOT's hours at five in the afternoon on a weekday (the plan's day)
    const active = l => {
      if (l.days && /sat|sun/i.test(l.days) && !/mon/i.test(l.days)) return false;
      if (!l.hours || /24/.test(l.hours)) return true;
      return l.hours.split(/[\/,]/).some(part => {
        const m = [...part.toUpperCase().matchAll(/(\d{1,2})\s*(AM|PM)/g)].map(x => (+x[1] % 12) + (x[2] === "PM" ? 12 : 0));
        return m.length === 2 && 17 >= m[0] && 17 < (m[1] > m[0] ? m[1] : 24);
      });
    };
    const busLanes = facts.busLanes.filter(active).map(l => ({ pts: l.line }));
    const stops = facts.stops;
    const out = { samples: 0, checked: 0, oneWay: [], busLane: [], red: [], touching: [], broadway: { south: 0, north: 0 }, e42: { east: 0, west: 0 },
      busStops: new Set(), atShelter: [], kinds: new Set(), hitPerson: [], inFront: [], stepsOn: 0, people: 0,
      // (review: what each check saw, so none passes by seeing nothing)
      lineChecks: 0, busesInLane: 0, fast: [], lateOnCrossing: [], crossing: 0 };
    // a person's body (0.28 m) against a vehicle's (its length and width, its heading)
    const touchesPerson = (c, p, r = 0.28) => {
      const dx = p.x - c.x, dz = p.z - c.z;
      return Math.abs(dx * c.dx + dz * c.dz) < c.length / 2 + r && Math.abs(-dx * c.dz + dz * c.dx) < c.width / 2 + r;
    };
    const BRAKE = 2.8; // the engine's comfortable braking, m/s2 (src/traffic/sim.js): a car further off than v2 / 2b could stop
    let onCrossingBefore = new Map();
    const g = 29 * Math.PI / 180, UP = [Math.sin(g), -Math.cos(g)], EAST = [Math.cos(g), Math.sin(g)];
    const circle = spots[3][0] * UP[0] + spots[3][1] * UP[1]; // Columbus Circle, how far uptown
    let prev = new Map();
    const net = w.act("real-roadnet", "net");
    for (let k = 0; k < 2400; k++) {
      if (k % 400 === 0) { // the focus moves round the map, so traffic gathers at each spot in turn
        const [x, z] = spots[k / 400];
        const h = w.act("real-walk", "height", x, z) ?? 0;
        w.view([x + 60, h + 180, z + 90], [x, h, z]);
      }
      w.advance(0.25);
      const t = w.act("real-signals", "now");
      const cars = w.act("real-traffic", "sample");
      out.samples++;
      const now = new Map();
      for (const c of cars) {
        out.kinds.add(c.kind);
        now.set(c.id, c);
        out.checked++;
        if (c.speed > 11.18 + 0.01) out.fast.push([c.id, c.kind, c.speed]); // the city's 25 mph
        if (!c.turning) {
          // the centreline under it: a one-way one is driven only its way
          const n = nearestLine(c.x, c.z, facts.streets, 9);
          if (n) {
            const len = Math.hypot(n.dx, n.dz) || 1, dot = (c.dx * n.dx + c.dz * n.dz) / len;
            if (Math.abs(dot) > 0.85) {
              const want = { FT: 1, TF: -1 }[n.l.trafdir];
              if (want && Math.sign(dot) !== want) out.oneWay.push([c.id, c.kind, n.l.name, n.l.trafdir, c.link, c.x, c.z]);
              // Broadway between Columbus Circle and Union Square (north of the circle it is two-way again), but for
              // the one-lane dogleg the city's centreline draws northbound at Madison Square
              if (n.l.name === "Broadway" && c.x * UP[0] + c.z * UP[1] < circle && n.l.trafdir !== "FT") {
                if (c.dx * UP[0] + c.dz * UP[1] < 0) out.broadway.south++; else out.broadway.north++;
              }
              if (/42nd St$/.test(n.l.name)) { if (c.dx * EAST[0] + c.dz * EAST[1] > 0) out.e42.east++; else out.e42.west++; }
            }
          }
          // a bus lane in its hours: only buses
          if (c.bus && nearestLine(c.x, c.z, busLanes, 1.0)) out.busesInLane++;
          const bl = !c.bus && nearestLine(c.x, c.z, busLanes, 1.0);
          if (bl && Math.abs(c.dx * bl.dx + c.dz * bl.dz) / (Math.hypot(bl.dx, bl.dz) || 1) > 0.8) out.busLane.push([c.id, c.kind, c.link, c.lane, c.x, c.z]);
        }
        if (c.stop) { out.busStops.add(c.stop); const sh = facts.shelters[c.stop]; if (!sh || Math.hypot(sh[0] - c.x, sh[1] - c.z) > 20) out.atShelter.push([c.stop, c.x, c.z]); }
        // over a painted stop line on red: its front's way since the last look crossed the line while its light was red
        const p = prev.get(c.id);
        if (p && !p.turning && p.link) {
          const e = net.byId.get(p.link);
          const f0 = [p.x + p.dx * p.length / 2, p.z + p.dz * p.length / 2], f1 = [c.x + c.dx * c.length / 2, c.z + c.dz * c.length / 2];
          for (const { of, pts: sl } of stops) {
            if (Math.abs(sl[0][0] - f1[0]) > 20 || Math.abs(sl[0][1] - f1[1]) > 20) continue;
            // the map's line across its own street (its piece), at the junction ahead of it
            if (!e.pieces.some(pc => pc.split("#")[0] === of) || Math.hypot((sl[0][0] + sl[1][0]) / 2 - e.bx, (sl[0][1] + sl[1][1]) / 2 - e.bz) > 16) continue;
            if (!cross(f0, f1, sl[0], sl[sl.length - 1])) continue;
            out.lineChecks++;
            // when its front crossed the line (between the two looks, by how far either side of it each was), and the
            // light then and half a second before: red at both is a car that went on past a red it had time to stop
            // for (on amber a car too close to stop goes on; where the map paints a line inside the crossing, cars
            // stop before the crossing, so one that went on the last of the amber reaches the painted line a moment
            // after it turned red)
            const a = sl[0], b = sl[sl.length - 1], nx = -(b[1] - a[1]), nz = b[0] - a[0];
            const d0 = Math.abs((f0[0] - a[0]) * nx + (f0[1] - a[1]) * nz), d1 = Math.abs((f1[0] - a[0]) * nx + (f1[1] - a[1]) * nz);
            const tc = t - 0.25 + 0.25 * d0 / (d0 + d1 || 1);
            const go = at => w.act("real-signals", "light", e.to, e.axis, at)?.go ?? true; // (one reused answer: read at once)
            if (!go(tc) && !go(tc - 0.5)) out.red.push([c.id, p.link, e.to, e.axis, +tc.toFixed(2)]);
          }
        }
      }
      // nobody touches a car; nobody steps off the kerb onto a crossing with a car coming too close to stop for them
      const people = w.act("real-crowd", "sample");
      const onNow = new Map();
      for (const p of people) {
        out.people++;
        for (const c of cars) {
          if (Math.abs(c.x - p.x) > 8 || Math.abs(c.z - p.z) > 8 || Math.abs(c.y - p.y) > 3) continue;
          if (touchesPerson(c, p)) out.hitPerson.push([p.id, c.id, c.kind, +t.toFixed(2)]);
        }
        const on = w.act("real-walk", "kind", p.x, p.z) === "crosswalk";
        onNow.set(p.id, on);
        // nobody is still on a signalled crossing once its walk and its flashing don't walk are over (the crossed
        // road's green): they set off only with time to finish at their pace
        if (on && p.state === "cross") {
          out.crossing++;
          const zs = p.slots.map(slot => w.act("real-signals", "zebra", slot, t));
          if (zs.length && zs.every(z => z.controlled && !z.walk && !z.flash)) out.lateOnCrossing.push([p.id, p.slots, p.speed, +t.toFixed(2)]);
        }
        if (on && onCrossingBefore.get(p.id) === false) {
          out.stepsOn++;
          for (const c of cars) {
            const dx = p.x - c.x, dz = p.z - c.z, d = Math.hypot(dx, dz);
            if (d > 40 || c.speed < 1) continue;
            const toward = (dx * c.dx + dz * c.dz) / (d || 1), side = Math.abs(-dx * c.dz + dz * c.dx);
            // in front: in its path (its width and a body, 0.28 m, with a little to spare), nearer than it could stop
            if (toward > 0.7 && side < c.width / 2 + 0.6 && d - c.length / 2 < c.speed * c.speed / (2 * BRAKE) + 1) out.inFront.push([p.id, c.id, +d.toFixed(1), c.speed, +t.toFixed(2)]);
          }
        }
      }
      onCrossingBefore = onNow;
      // two bodies never touch (on the same level)
      for (let i = 0; i < cars.length; i++) for (let j = i + 1; j < cars.length; j++) {
        const a = cars[i], b = cars[j];
        if (Math.abs(a.x - b.x) > 14 || Math.abs(a.z - b.z) > 14 || Math.abs(a.y - b.y) > 2) continue;
        if (touch(a, b)) out.touching.push([a.id, b.id, a.kind, b.kind, a.link, b.link, +t.toFixed(2)]);
      }
      prev = now;
    }
    return { ...out, busStops: [...out.busStops], kinds: [...out.kinds], oneWay: out.oneWay.slice(0, 5), busLane: out.busLane.slice(0, 5),
      red: out.red.slice(0, 5), touching: out.touching.slice(0, 5), nOneWay: out.oneWay.length, nBus: out.busLane.length,
      hitPerson: out.hitPerson.slice(0, 5), inFront: out.inFront.slice(0, 5), busLanes: busLanes.length,
      lateOnCrossing: out.lateOnCrossing.slice(0, 5), nLate: out.lateOnCrossing.length, fast: out.fast.slice(0, 5),
      nRed: out.red.length, nTouch: out.touching.length, time: w.act("real-signals", "now") };
  }, { facts, spots });
  expect(r.time).toBeGreaterThanOrEqual(599);
  expect(r.checked).toBeGreaterThan(2400 * 150);
  expect(r.oneWay).toEqual([]);
  expect(r.busLane).toEqual([]);
  expect(r.red).toEqual([]);
  expect(r.touching).toEqual([]);
  expect(r.people).toBeGreaterThan(2400 * 1200);
  expect(r.hitPerson).toEqual([]);
  expect(r.stepsOn).toBeGreaterThan(500);
  expect(r.inFront).toEqual([]);
  expect(r.fast).toEqual([]);
  expect(r.lateOnCrossing).toEqual([]);
  // each check saw what it checks: stop lines crossed, buses in the bus lanes, people on crossings
  expect(r.lineChecks).toBeGreaterThan(200);
  expect(r.busLanes).toBeGreaterThan(10);
  expect(r.busesInLane).toBeGreaterThan(50);
  expect(r.crossing).toBeGreaterThan(5000);
  // Broadway is driven downtown only, 42nd Street both ways; cars, cabs, vans, trucks and buses; buses at the map's shelters
  expect(r.broadway.south).toBeGreaterThan(100);
  expect(r.broadway.north).toBe(0);
  expect(r.e42.east).toBeGreaterThan(50);
  expect(r.e42.west).toBeGreaterThan(50);
  for (const kind of ["taxi", "sedan", "van", "delivery", "bus"]) expect(r.kinds).toContain(kind);
  expect(r.busStops.length).toBeGreaterThan(2);
  expect(r.atShelter).toEqual([]);
});

//(Pedestrian world) the default street has no cars at all (config/world.yaml settings traffic: 0), and its
// signals still run: the heads light, the walk comes on, and the crowd still waits for it
test("by default no car moves or stands anywhere, and the signals and walk heads still run", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page, "clock=manual&seed=1");
  const r = await page.evaluate(() => {
    const w = window.__world;
    const seen = { walk: 0, hand: 0, green: 0, red: 0 };
    let waited = 0;
    for (let k = 0; k < 10; k++) {
      w.advance(10);
      const c = w.state().counts;
      for (const key of Object.keys(seen)) seen[key] += c["real-things"].heads[key] || 0;
      waited += c["real-crowd"].states?.wait || 0;
    }
    const s = w.state();
    return { settings: s.settings, moving: s.counts["real-traffic"].moving, carsDrawn: s.counts["real-cars"].drawn,
      shown: w.act("real-cars", "list").filter(c => c.shown).length, people: s.counts["real-crowd"].people, seen, waited };
  });
  expect(r.settings.traffic).toBe(0);
  expect(r.settings.people).toBe(100);
  expect(r.moving).toBe(0);
  expect(r.carsDrawn).toBe(0);
  expect(r.shown).toBe(0);
  expect(r.people).toBeGreaterThanOrEqual(97);
  for (const key of ["walk", "hand", "green", "red"]) expect(r.seen[key], key).toBeGreaterThan(0);
  expect(r.waited).toBeGreaterThan(0);
});

test("the traffic slider sets how many move near the focus, 80 to 300, and the map's parked cars stay parked", async ({ page }) => {
  test.setTimeout(300_000);
  for (const n of [80, 300]) {
    await openReal(page, `traffic=${n}`);
    const r = await page.evaluate(() => {
      const w = window.__world;
      w.advance(20);
      const s = w.state().counts;
      return { near: s["real-traffic"].near, cars: w.act("real-cars", "list") };
    });
    expect(r.near).toBeGreaterThanOrEqual(n * 0.9);
    expect(r.near).toBeLessThanOrEqual(n + 5);
    // the map's cars: those in a parking lane stay, still; the others give the moving traffic their place
    const shown = r.cars.filter(c => c.shown);
    expect(shown.length).toBeGreaterThan(50);
    expect(shown.every(c => c.lane === "parking")).toBe(true);
  }
});

test("a closure stops the cars before it, and they go round it", async ({ page }) => {
  test.setTimeout(300_000);
  await openReal(page, "traffic=300&clock=manual&seed=4");
  const r = await page.evaluate(() => {
    const w = window.__world, net = w.act("real-roadnet", "net");
    // close E 42nd Street across all its lanes, west of Lexington Avenue (from kerb to kerb)
    const e = net.edges.find(q => q.road === "42nd St" && q.len > 60 && q.ax > -200 && q.ax < 100);
    const mid = e.len / 2, at = [0, 0], a = [0, 0], b = [0, 0];
    const span = Math.max(...e.lanes.map(Math.abs)) + 9;
    net.pointInto(at, e, mid, 0); net.pointInto(a, e, mid, -span); net.pointInto(b, e, mid, span);
    w.view([at[0] + 40, 160, at[1] + 40], [at[0], 0, at[1]]);
    w.advance(30);
    w.act("real-walk", "close", "test42", a, b, 0.6);
    const closed = w.act("real-roadnet", "closed");
    // who was already on a closed street when it closed, or past their line into its junction (by where their
    // front was then, over their link's stop line; a bus pulling away slowly takes more than the 3 s this gave before),
    // or on one 3 s later: they wait at the block; nobody else turns into one
    const over = w.act("real-traffic", "sample").filter(c => !c.turning && c.along + c.length / 2 > net.byId.get(c.link).sStop).map(c => c.id);
    w.advance(3);
    const before = new Set([...over, ...w.act("real-traffic", "sample").filter(c => net.byId.get(c.link)?.closed).map(c => c.id)]);
    let past = 0, into = 0, waited = 0;
    for (let k = 0; k < 240; k++) {
      w.advance(0.5);
      for (const c of w.act("real-traffic", "sample")) {
        const ed = net.byId.get(c.link);
        if (!ed?.closed) continue;
        if (!before.has(c.id)) { into++; continue; }
        if (c.turning) continue;
        if (c.waitingFor === "a closure") waited++;
        // nobody drives through it: every front stays short of the block (the first seconds let any car astride it go)
        if (k > 10 && ed.blockAt !== null && c.along + c.length / 2 > ed.blockAt + 0.5 && c.along - c.length / 2 < ed.blockAt + 1.5) past++;
      }
    }
    return { closed, past, into, waited, before: before.size };
  });
  expect(r.closed.length).toBeGreaterThan(0);
  expect(r.past).toBe(0);
  expect(r.into).toBe(0);
  // (and some were there to stop: cars on the closed street when it closed, waiting at the block)
  expect(r.before).toBeGreaterThan(0);
  expect(r.waited).toBeGreaterThan(0);
});

// ---- stage 3: the crowd moves ----------------------------------------------------------------------------------------

// the walk network as built (walk.bin, run-length coded: code << 24 | run), decoded here, not by the page
function walkRaster() {
  const w = INDEX.walk;
  const runs = new Uint32Array(readFileSync(join(INDEX_PATH, "..", w.file)).buffer.slice(0));
  const cells = new Uint8Array(w.nx * w.nz);
  let at = 0;
  for (const r of runs) { const v = r >>> 24, n = r & 0xffffff; if (v) cells.fill(v, at, at + n); at += n; }
  return (x, z) => {
    const i = Math.floor((x - w.x0) / w.cell), k = Math.floor((z - w.z0) / w.cell);
    return i < 0 || k < 0 || i >= w.nx || k >= w.nz ? 0 : cells[k * w.nx + i];
  };
}

test("at the top lever everyone walks the walk network, and steps onto a crossing only on the walk signal", async ({ page }) => {
  test.setTimeout(1_200_000);
  await openReal(page, "people=1500&traffic=300&clock=manual&seed=5");
  // the walk network as built, decoded here: walkable cells from code 10 up, a crossing's code 11 (index.walk.codes)
  const codeAt = walkRaster(), WALKABLE = 10, CROSSING = INDEX.walk.codes.crosswalk;
  const spots = ["grandCentral", "timesSquare", "unionSquare"].map(k => plan(PLACES[k].lat, PLACES[k].lon));
  const off = [], other = [];
  let seenPeople = 0, onCross = 0, walkIn = 0;
  for (let leg = 0; leg < 3; leg++) {
    const r = await page.evaluate(spot => {
      const w = window.__world;
      const [x, z] = spot;
      const h = w.act("real-walk", "height", x, z) ?? 0;
      w.view([x + 60, h + 180, z + 90], [x, h, z]);
      w.advance(20);
      const samples = [], steps = [];
      for (let k = 0; k < 4 * 60; k++) {
        w.advance(0.25);
        const t = w.act("real-signals", "now");
        // every look: where each one stands, and the walk signal of the crossings there (the test reads the cells)
        const look = w.act("real-crowd", "sample").map(p => {
          // the crossings within a metre (the walk network grows each so it meets the kerb; at a corner two meet)
          // (none found there: the crossing they are walking, as the crowd has it)
          const near = w.act("real-roadnet", "zebrasAt", p.x, p.z, 1.0), slots = near.length ? near : p.slots || [];
          // (at this look and the last: they stepped on somewhere between the two)
          const name = (slot, at) => { const zz = w.act("real-signals", "zebra", slot, at); return !zz.controlled ? "none" : zz.walk ? "walk" : zz.flash ? "flashing" : "don't walk"; };
          const signals = slots.map(slot => [name(slot, t - 0.25), name(slot, t)]);
          return [p.id, p.x, p.z, p.state, signals, +t.toFixed(2), slots, p.slots];
        });
        steps.push(look);
        if (k % 4 === 0) samples.push(...look);
      }
      return { samples, steps };
    }, spots[leg]);
    for (const [, x, z, state] of r.samples) {
      seenPeople++;
      const code = codeAt(x, z);
      if (code < WALKABLE) off.push([x, z, state, code]);
      if (code === CROSSING) { onCross++; if (state !== "cross") off.push([x, z, state, "on a crossing without crossing"]); }
    }
    // stepping onto a crossing: on the pavement (or a plaza or park) a quarter second ago, on a crossing cell now, and
    // its walk signal then (not stepping on again from a median half way over; where two crossings meet at a corner,
    // the one with the walk)
    const KERB_SIDE = new Set(["pavement", "plaza", "pedestrian_plaza", "park"].map(k => INDEX.walk.codes[k]));
    let prev = new Map();
    for (const look of r.steps) {
      const now = new Map();
      for (const [id, x, z, state, signals, t, slots, own] of look) {
        const code = codeAt(x, z);
        now.set(id, code);
        if (code === CROSSING && KERB_SIDE.has(prev.get(id))) {
          if (!signals.length) other.push([id, x, z, state, "no crossing found", t]);
          else if (signals.some(pair => pair.some(s => s === "walk" || s === "none"))) walkIn++; else other.push([id, x, z, state, signals, t, slots, own]);
        }
      }
      prev = now;
    }
  }
  expect(seenPeople).toBeGreaterThan(3 * 60 * 1200); // (the crowd gathers again after each move of the focus)
  expect(off.slice(0, 10)).toEqual([]);
  expect(onCross).toBeGreaterThan(500);
  expect(walkIn).toBeGreaterThan(200);
  expect(other.slice(0, 10)).toEqual([]);
});

test("the people slider sets the crowd round the focus, a third of it within 90 m, and they go in and out of doors and board buses", async ({ page }) => {
  test.setTimeout(600_000);
  for (const n of [300, 1500]) {
    //traffic=80, the street this was written for (the world default is now 0, no cars)
    await openReal(page, `people=${n}&traffic=80&clock=manual&seed=6`);
    const r = await page.evaluate(() => {
      const w = window.__world;
      const b = w.act("real-buildings", "list").find(b => b.name === "Grand Central Terminal");
      w.view([b.x - 60, b.ground + 160, b.z + 90], [b.x, b.ground, b.z]);
      w.advance(240);
      return w.state().counts["real-crowd"];
    });
    expect(r.people).toBeGreaterThanOrEqual(n * 0.97);
    expect(r.people).toBeLessThanOrEqual(n);
    expect(r.nearFocus).toBeGreaterThanOrEqual(Math.min(300, Math.round(n * 0.34)) * 0.85);
    expect(r.crossed).toBeGreaterThan(n / 10);
    expect(r.outOfDoors).toBeGreaterThan(5);
    expect(r.inDoors).toBeGreaterThan(5);
    if (n === 1500) { expect(r.queues).toBeGreaterThan(0); expect(r.boarded).toBeGreaterThan(0); }
  }
});

// ---- stage 4: together ---------------------------------------------------------------------------------------------

test("the walker reaches a task's door through the moving crowd and traffic, never through anyone", async ({ page }) => {
  test.setTimeout(900_000);
  await openReal(page, "people=1500&traffic=300&clock=manual&seed=7");
  const r = await page.evaluate(() => {
    const w = window.__world;
    // geo_f_errand_i3: from Lexington Avenue and E 46th Street to the Helmsley Building's door (the frozen map's task)
    const doors = w.act("real-doors", "list"), i = doors.findIndex(d => d.place_id === "poi_helmsley_building");
    const front = w.act("real-doors", "front", i, 1.6);
    const start = w.act("real-walk", "nearestWalkable", -60, -85, 0.35, 30);
    w.act("real-walker", "place", start.x, start.z, 270);
    document.querySelector("[data-testid=camera-follow]")?.click();
    w.advance(20); // the crowd and the traffic gather round him
    const path = w.act("real-walker", "goTo", front[0], front[1]);
    let closest = Infinity, t = 0, near = 0;
    const bodies = new Float32Array(3 * 64);
    while (t < 400 && w.state().counts["real-walker"].roaming) {
      w.advance(0.25); t += 0.25;
      const b = w.act("real-walker", "where");
      const people = w.act("real-crowd", "sample").filter(p => Math.abs(p.x - b.x) < 3 && Math.abs(p.z - b.z) < 3);
      near += people.length;
      for (const p of people) closest = Math.min(closest, Math.hypot(p.x - b.x, p.z - b.z));
    }
    const b = w.act("real-walker", "where");
    return { path: !!path, t, closest, near, arrived: w.act("real-doors", "arrivedAt", b.x, b.z, 3), walked: Math.hypot(b.x - start.x, b.z - start.z) };
  });
  expect(r.path).toBe(true);
  expect(r.arrived).toBe("poi_helmsley_building");
  expect(r.walked).toBeGreaterThan(60);
  expect(r.near).toBeGreaterThan(20);       // people about him on the way
  expect(r.closest).toBeGreaterThan(0.5);   // never through anyone (his 0.3 m and their 0.28 m)
});

test("a closure stops him and the people (the cars, above), and on a crossing the cars wait for him", async ({ page }) => {
  test.setTimeout(900_000);
  await openReal(page, "people=1500&traffic=300&clock=manual&seed=8");
  const r = await page.evaluate(() => {
    const w = window.__world, net = w.act("real-roadnet", "net");
    // a pavement on Lexington Avenue by Grand Central, closed across from the buildings to the kerb
    const at = w.act("real-walk", "nearestWalkable", -130, 120, 0.35, 20);
    const g = 29 * Math.PI / 180, up = [Math.sin(g), -Math.cos(g)], east = [Math.cos(g), Math.sin(g)];
    const a = [at.x - east[0] * 9, at.z - east[1] * 9], b = [at.x + east[0] * 9, at.z + east[1] * 9];
    w.act("real-walk", "close", "test-lex", a, b, 0.6);
    // he is sent across it: a real block always stops him ()
    const from = w.act("real-walk", "nearestWalkable", at.x - up[0] * 12, at.z - up[1] * 12, 0.35, 10);
    w.act("real-walker", "place", from.x, from.z, 29);
    w.advance(5);
    const sent = w.act("real-walker", "goTo", at.x + up[0] * 12, at.z + up[1] * 12);
    // nobody walks through it: no one's way crosses its line in a minute
    const side = (x, z) => Math.sign((b[0] - a[0]) * (z - a[1]) - (b[1] - a[1]) * (x - a[0]));
    const within = (x, z) => { const t = ((x - a[0]) * (b[0] - a[0]) + (z - a[1]) * (b[1] - a[1])) / ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2); return t > 0 && t < 1; };
    let through = 0, near = 0;
    let before = new Map(w.act("real-crowd", "sample").map(p => [p.id, side(p.x, p.z)]));
    for (let k = 0; k < 240; k++) {
      w.advance(0.25);
      const now = new Map();
      for (const p of w.act("real-crowd", "sample")) {
        const s = side(p.x, p.z);
        now.set(p.id, s);
        if (Math.hypot(p.x - at.x, p.z - at.z) < 12) near++;
        if (before.has(p.id) && before.get(p.id) !== s && within(p.x, p.z)) through++;
      }
      before = now;
    }
    w.act("real-walk", "open", "test-lex");
    // then on a crossing at a signalled junction he stands still a minute: the cars wait, none touches him
    const zebra = net.zebras.find(z => z && net.nodes[z.node]?.control === "signal" && Math.hypot(z.rings[0][0][0] + 250, z.rings[0][0][1] - 170) < 200);
    const ring = zebra.rings[0], cx = ring.reduce((s, p) => s + p[0], 0) / ring.length, cz = ring.reduce((s, p) => s + p[1], 0) / ring.length;
    w.act("real-walker", "place", cx, cz, 0);
    let onHim = 0, touching = 0, drove = 0, waitedForHim = 0;
    const inRing = (x, z) => { let c = false; for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) { const [xi, zi] = ring[i], [xj, zj] = ring[j]; if ((zi > z) !== (zj > z) && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) c = !c; } return c; };
    w.advance(3);
    const onAtStart = new Set(w.act("real-traffic", "sample").filter(c => inRing(c.x, c.z)).map(c => c.id));
    for (let k = 0; k < 240; k++) {
      w.advance(0.25);
      const me = w.act("real-walker", "where");
      for (const c of w.act("real-traffic", "sample")) {
        const dx = me.x - c.x, dz = me.z - c.z;
        if (Math.abs(dx * c.dx + dz * c.dz) < c.length / 2 + 0.3 && Math.abs(-dx * c.dz + dz * c.dx) < c.width / 2 + 0.3) touching++;
        if (inRing(c.x, c.z) && !onAtStart.has(c.id)) drove++;
        // (some came up to it: stopped near him for the people on the crossing)
        if (Math.hypot(dx, dz) < 30 && /people on the crossing|a person in the way/.test(c.waitingFor)) waitedForHim++;
      }
      if (w.act("real-walker", "where").x === me.x) onHim++;
    }
    return { sent: sent !== null && sent !== undefined, through, near, touching, drove, waitedForHim, slot: zebra.slot, busy: w.act("real-crowd", "crosswalks")[zebra.slot] };
  });
  expect(r.sent).toBe(false);   // not sent through the block
  expect(r.near).toBeGreaterThan(100);
  expect(r.through).toBe(0);
  expect(r.touching).toBe(0);
  expect(r.drove).toBe(0);
  expect(r.waitedForHim).toBeGreaterThan(0);
  expect(r.busy).toBe(1);
});

// stage 6: the speed at the highest levers. At each of the four spots timed, with 1,500 people and 300
// vehicles gathered round it, one picture (draw and encode, at 1280 by 720 in software WebGL) takes under 2 s, and a
// step of the whole world (every layer's update, 1/30 s of world time) under 8 ms at the median.
test("at the highest levers a picture at each of the four spots takes under 2 s and a step under 8 ms", async ({ page }) => {
  test.setTimeout(420_000);
  await openReal(page, "people=1500&traffic=300&clock=manual&seed=6");
  for (const name of ["columbusCircle", "timesSquare", "grandCentral", "unionSquare"]) {
    const [x, z] = plan(PLACES[name].lat, PLACES[name].lon);
    const r = await page.evaluate(([x, z]) => {
      const w = window.__world;
      const h = w.act("real-walk", "height", x, z) ?? w.act("real-ground", "height", x, z);
      w.view([x, h + 1.65, z + 30], [x, h + 3, z - 10]);
      w.advance(120); // life gathers round the new spot (the traffic only where nobody is looking)
      const step = w.advance(5);
      w.picture(0.9);
      const t = performance.now();
      w.picture(0.9);
      const s = w.state().counts;
      return { ms: performance.now() - t, step: step.median, people: s["real-crowd"].people, traffic: s["real-traffic"].near, target: s["real-traffic"].target };
    }, [x, z]);
    expect(r.people, name).toBeGreaterThan(1300);
    // 300 asked; fewer where the map has fewer streets round it (one per 40 m of lane: the Notes), and most of that many
    // there (at Columbus Circle, on the map's edge, cars drive off it and new ones come in only where nobody looks)
    console.log(`${name}: ${r.traffic} vehicles of ${r.target} wanted within 600 m, ${r.people} people, picture ${Math.round(r.ms)} ms, step ${r.step.toFixed(2)} ms`);
    expect(r.target, name).toBeGreaterThan(150);
    expect(r.traffic, name).toBeGreaterThanOrEqual(r.target * 0.6);
    expect(r.ms, name).toBeLessThan(2000);
    expect(r.step, name).toBeLessThan(8);
  }
});
