// stage 2, the real Midtown's roads, pavements and walk network: every area of the frozen map is drawn, the
// bow ties' crossings join the network, the 9 tasks' corners can be walked between, and a route between two of them
// is about as long as walking the street grid. Expected values come from the frozen map's own features (read from
// the release copy) and the Manhattan grid's turn (config city3d.grid_deg), never from the 3D build's output.
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, PLACES, GRID, KERB, plan, releaseMap, openReal, centroid, inside } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 2, "stage 2 (roads and pavements) is not built");

const features = (kind, sub) => releaseMap().features.filter(f => f.properties.kind === kind && (!sub || f.properties.area === sub));

test("every road, pavement, median, plaza, car-free plaza and crossing of the frozen map is drawn", async ({ page }) => {
  const state = await openReal(page);
  const r = (await state()).counts["real-roads"];
  const counts = releaseMap().properties.counts;
  for (const k of ["road", "pavement", "median", "plaza", "pedestrian_plaza", "crossing"]) expect(r.counts[k], k).toBe(counts[`area:${k}`]);
  expect(r.stripes).toBeGreaterThan(counts["area:crossing"] * 3);
});

test("the 9 tasks' corners all lie on one walk network, and the bow ties' crossings join it", async ({ page }) => {
  await openReal(page);
  const tasks = features("task").map(f => f.geometry.coordinates);
  const crossings = [];
  for (const j of features("junction")) {
    const tris = j.geometry.coordinates.map(p => p[0]);
    const inTie = features("area", "crossing").map(f => centroid(f.geometry)).filter(c => tris.some(t => inside(c, t)));
    crossings.push({ name: j.properties.name, pts: inTie });
  }
  const out = await page.evaluate(([tasks, crossings]) => {
    const w = window.__world;
    const region = p => { const n = w.act("real-walk", "nearestWalkable", p[0], p[1], 0.3, 12); return n ? w.act("real-walk", "regionAt", n.x, n.z) : 0; };
    const main = region(tasks[0]);
    return {
      main,
      tasks: tasks.map(region),
      ties: crossings.map(c => ({ name: c.name, n: c.pts.length, joined: c.pts.filter(p => region(p) === main).length })),
    };
  }, [tasks, crossings]);
  expect(out.main).toBeGreaterThan(0);
  for (const r of out.tasks) expect(r).toBe(out.main);
  expect(out.ties.map(t => t.name).sort()).toEqual(["Herald Square", "Madison Square", "Times Square"]);
  for (const t of out.ties) {
    expect(t.n, t.name).toBeGreaterThan(2);
    expect(t.joined / t.n, t.name).toBeGreaterThan(0.75);
  }
});

test("a route between two task corners is about as long as walking the street grid", async ({ page }) => {
  await openReal(page);
  // geo_a_base_i1: Madison Avenue and E 44th Street to Grand Central's Lexington Avenue entrance (E 43rd Street)
  const t = Object.fromEntries(features("task").filter(f => f.properties.task === "geo_a_base_i1").map(f => [f.properties.role, f.geometry.coordinates]));
  const a = t.start, b = t.destination;
  const { up, east } = GRID;
  const d = [b[0] - a[0], b[1] - a[1]];
  const grid = Math.abs(d[0] * up[0] + d[1] * up[1]) + Math.abs(d[0] * east[0] + d[1] * east[1]);
  const length = await page.evaluate(([a, b]) => {
    const w = window.__world;
    const p = w.act("real-walk", "path", a, b);
    if (!p) return null;
    let L = 0;
    for (let i = 1; i < p.length; i++) L += Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]);
    return L;
  }, [a, b]);
  expect(length).not.toBeNull();
  expect(length).toBeGreaterThan(Math.hypot(...d) - 20);
  // Grand Central's superblock (Vanderbilt to Lexington, E 42nd to E 45th) has to be walked round
  expect(length).toBeLessThan(grid * 1.5 + 40);
});

test("Union Square's park is walkable ground, a kerb above the road", async ({ page }) => {
  await openReal(page);
  const [x, z] = plan(PLACES.unionSquare.lat, PLACES.unionSquare.lon);
  const r = await page.evaluate(([x, z]) => ({ kind: window.__world.act("real-walk", "kind", x, z),
    lift: window.__world.act("real-walk", "height", x, z) - window.__world.act("real-ground", "height", x, z) }), [x, z]);
  expect(r.kind).toBe("park");
  expect(r.lift).toBeCloseTo(KERB, 2);
});
