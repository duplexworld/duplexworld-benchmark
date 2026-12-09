// stage 3, the real Midtown's buildings and task doors: known buildings stand where and as tall as the city's
// survey has them, the open squares stay open, and every place a task ends at has a door with its name on the
// building at its crossing, with pavement in front, seen from the pavement, and is where the walker arrives.
// Expected values come from the frozen map's own features (its footprints' surveyed ground and roof heights, its
// tiers, its task features) and Wikipedia's coordinates, never from the 3D build's output. Which building each real
// place is in, by name, is checked in tests/test_city3d.py.
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, PLACES, plan, releaseMap, openReal, rings, inside, wallDist } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 3, "stage 3 (buildings) is not built");

const footprintAt = pt => releaseMap().features.find(f => f.properties.kind === "footprint" && rings(f.geometry).some(r => inside(pt, r)));

test("Grand Central stands where the map has it, as tall as the city's survey says", async ({ page }) => {
  await openReal(page);
  const pt = plan(PLACES.grandCentral.lat, PLACES.grandCentral.lon);
  const f = footprintAt(pt);
  expect(f?.properties.name).toBe("Grand Central Terminal");
  const parts = releaseMap().features.filter(q => q.properties.kind === "part" && q.properties.of === f.properties.id
    && rings(q.geometry).some(r => inside(pt, r)));
  const top = Math.max(f.properties.height_m * (parts.length ? 0 : 1), ...parts.map(q => q.properties.height_m));
  const roof = await page.evaluate(([x, z]) => window.__world.act("real-buildings", "roofAt", x, z), pt);
  expect(Math.abs(roof - (f.properties.ground_m + top))).toBeLessThan(2.0);
});

test("Columbus Circle's monument stands at the circle's middle, as tall as NYC Parks records it, its column clear", async ({ page }) => {
  await openReal(page);
  const pt = plan(PLACES.columbusCircle.lat, PLACES.columbusCircle.lon);
  // the column is OSM's tallest tier in no city footprint at the circle's middle (way 259888095); the monument is 76 ft
  // overall (NYC Parks' monument record; src/city3d/landmarks.py), not the 25 m of the outline OSM maps round it
  const tiers = releaseMap().features.filter(f => f.properties.kind === "part" && !f.properties.of
    && rings(f.geometry).some(r => r.some(([x, z]) => Math.hypot(x - pt[0], z - pt[1]) < 10)));
  const column = tiers.find(f => f.properties.id === "osm:way/259888095");
  expect(column).toBeTruthy();
  const ring = rings(column.geometry)[0];
  const c = [ring.reduce((s, q) => s + q[0], 0) / ring.length, ring.reduce((s, q) => s + q[1], 0) / ring.length];
  expect(Math.hypot(c[0] - pt[0], c[1] - pt[1])).toBeLessThan(8);
  const r = await page.evaluate(([[x, z], [ox, oz]]) => ({ roof: window.__world.act("real-buildings", "roofAt", x, z),
    ground: window.__world.act("real-ground", "height", x, z),
    beside: window.__world.act("real-buildings", "roofAt", ox, oz), groundBeside: window.__world.act("real-ground", "height", ox, oz) }),
  [c, [c[0] + 3.5, c[1]]]);
  expect(Math.abs(r.roof - r.ground - 76 * 0.3048)).toBeLessThan(1.5);
  // 3.5 m from the column's axis stands the pedestal, never a block as tall as the column
  expect(r.beside - r.groundBeside).toBeLessThan(28 * 0.3048 + 1.0);
});

test("the open squares stay open: no building at Times Square's bow tie or in Union Square", async ({ page }) => {
  await openReal(page);
  const tie = releaseMap().features.find(f => f.properties.kind === "junction" && f.properties.name === "Times Square");
  const us = plan(PLACES.unionSquare.lat, PLACES.unionSquare.lon);
  const r = await page.evaluate(([a, b]) => [a, b].map(([x, z]) => ({ roof: window.__world.act("real-buildings", "roofAt", x, z),
    ground: window.__world.act("real-ground", "height", x, z) })), [tie.properties.centre, us]);
  for (const s of r) expect(s.roof === null || s.roof < s.ground + 1.0).toBe(true);
});

test("every place a task ends or stops at has a door with its name on the outer wall of a building at its crossing", async ({ page }) => {
  await openReal(page);
  const tasks = releaseMap().features.filter(f => f.properties.kind === "task" && f.properties.role !== "start");
  const places = new Map(tasks.map(f => [f.properties.place_id, f]));
  const doors = await page.evaluate(() => window.__world.act("real-doors", "list"));
  expect(doors.map(d => d.place_id).sort()).toEqual([...places.keys()].sort());
  const destinations = new Set(tasks.filter(f => f.properties.role === "destination").map(f => f.properties.task));
  expect(destinations.size).toBe(9);
  const map = releaseMap().features;
  const solids = map.filter(f => f.properties.kind === "footprint" || f.properties.kind === "part");
  for (const d of doors) {
    const t = places.get(d.place_id);
    expect(d.name).toBe(t.properties.place);
    // on the outer wall of the building it names (its footprint and ground-floor tiers on the map), nothing of any
    // building just in front of it
    const own = map.filter(f => f.properties.id === d.building || (f.properties.kind === "part" && f.properties.of === d.building
      && (f.properties.min_height_m || 0) < 3));
    expect(own.some(f => f.properties.kind === "footprint"), d.name).toBe(true);
    expect(Math.min(...own.map(f => wallDist(d.at, f))), d.name).toBeLessThan(0.3);
    const out = [d.at[0] + d.normal[0] * 1.2, d.at[1] + d.normal[1] * 1.2];
    expect(solids.some(f => rings(f.geometry).some(r => inside(out, r))), d.name).toBe(false);
    // within 50 m of the task's crossing (the map's tasks stand at the crossing's middle, out in the road)
    expect(Math.hypot(d.at[0] - t.geometry.coordinates[0], d.at[1] - t.geometry.coordinates[1]), d.name).toBeLessThan(50);
    // the door is the task's entrance
    expect(d.entrance, d.name).toEqual(d.at);
  }
  // every task names its destination's door
  for (const task of destinations) expect(doors.some(d => d.tasks.includes(task) && d.roles.includes("destination")), task).toBe(true);
});

test("standing on the pavement at a door is arriving at its place, and a step back along the street is not", async ({ page }) => {
  await openReal(page);
  const out = await page.evaluate(() => {
    const w = window.__world;
    return w.act("real-doors", "list").map((d, i) => {
      const [fx, fz] = w.act("real-doors", "front", i, 1.5);
      // 8 m along the wall from the spot in front of the door
      const sx = fx - d.normal[1] * 8, sz = fz + d.normal[0] * 8;
      return { place: d.place_id, at: w.act("real-doors", "arrivedAt", fx, fz), off: w.act("real-doors", "arrivedAt", sx, sz) };
    });
  });
  for (const d of out) {
    expect(d.at, d.place).toBe(d.place);
    expect(d.off, d.place).not.toBe(d.place);
  }
});

test("each door is seen from the pavement in front of it, with nothing in the way", async ({ page }) => {
  await openReal(page);
  const out = await page.evaluate(() => {
    const w = window.__world;
    return w.act("real-doors", "list").map((d, i) => {
      const f = w.act("real-doors", "front", i, 1.5);
      const e = w.act("real-doors", "front", i, 10);
      const h = w.act("real-walk", "height", e[0], e[1]);
      return { name: d.name, walkable: w.act("real-walk", "walkable", f[0], f[1]), seen: w.act("real-doors", "seenFrom", i, [e[0], h + 1.65, e[1]]) };
    });
  });
  for (const d of out) {
    expect(d.walkable, d.name).toBe(true);
    expect(d.seen?.name, d.name).toBe("real-doors:doors");
  }
});
