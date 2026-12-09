// stage 6, people and cars standing still on the real map: every person and car the frozen map seeded is there
// (a car the map left on a crossing is not), drawn near the camera from today's figures and models, and the walker
// keeps out of everyone's way. Counts and places come from the frozen map's markers.
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, PLACES, GRID, plan, releaseMap, openReal, rings, inside } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 6, "stage 6 (people and cars) is not built");

const markers = kind => releaseMap().features.filter(f => f.properties.kind === "marker" && f.properties.marker === kind);

test("every seeded person and car of the frozen map stands where the map has it; none on a crossing", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(() => ({ people: window.__world.act("real-people", "list"), cars: window.__world.act("real-cars", "list") }));
  const people = markers("person"), cars = markers("car");
  expect(r.people.length).toBe(people.length);
  const byId = new Map(people.map(f => [f.properties.id, f.geometry.coordinates]));
  for (const p of r.people) expect(Math.hypot(p.x - byId.get(p.id)[0], p.z - byId.get(p.id)[1])).toBeLessThan(0.01);
  expect(r.cars.length).toBeGreaterThan(cars.length * 0.9);
  expect(r.cars.length).toBeLessThanOrEqual(cars.length);
  const carAt = new Map(cars.map(f => [f.properties.id, f.geometry.coordinates]));
  const crossings = releaseMap().features.filter(f => f.properties.kind === "area" && f.properties.area === "crossing")
    .flatMap(f => rings(f.geometry));
  for (const c of r.cars) {
    expect(Math.hypot(c.x - carAt.get(c.id)[0], c.z - carAt.get(c.id)[1])).toBeLessThan(0.01);
    expect(crossings.some(ring => inside([c.x, c.z], ring)), c.id).toBe(false);
  }
});

test("near the camera people and cars are drawn, standing still", async ({ page }) => {
  //the map's people and cars as made them, still; traffic=80: at the world's default 0 no car is drawn
  await openReal(page, "off=real-crowd,real-traffic&traffic=80");
  const [x, z] = plan(PLACES.timesSquare.lat, PLACES.timesSquare.lon);
  const r = await page.evaluate(([x, z]) => {
    const w = window.__world;
    const h = w.act("real-walk", "height", x, z);
    w.view([x, h + 1.65, z + 30], [x, h + 2, z - 20]);
    w.advance(0.5);
    const before = w.act("real-people", "list").slice(0, 50);
    w.advance(5);
    const after = w.act("real-people", "list").slice(0, 50);
    const s = w.state().counts;
    return { people: s["real-people"].drawn, cars: s["real-cars"].drawn,
      moved: before.reduce((m, p, i) => Math.max(m, Math.hypot(p.x - after[i].x, p.z - after[i].z)), 0) };
  }, [x, z]);
  expect(r.people).toBeGreaterThan(20);
  expect(r.cars).toBeGreaterThan(10);
  expect(r.moved).toBe(0);
});

test("on a busy pavement the walker keeps out of everyone's way", async ({ page }) => {
  test.setTimeout(120_000);
  await openReal(page, "off=real-crowd"); // the map's people standing still, as made them (the moving crowd off)
  const r = await page.evaluate(up => {
    const w = window.__world;
    const a = w.act("real-walker", "where");
    const goal = w.act("real-walk", "nearestWalkable", a.x + up[0] * 160, a.z + up[1] * 160);
    const path = w.act("real-walker", "goTo", goal.x, goal.z);
    let closest = Infinity, t = 0;
    while (t < 200 && w.state().counts["real-walker"].roaming) {
      w.advance(0.2); t += 0.2;
      const b = w.act("real-walker", "where");
      for (const p of w.act("real-people", "near", b.x, b.z, 3)) closest = Math.min(closest, Math.hypot(p.x - b.x, p.z - b.z));
    }
    const b = w.act("real-walker", "where");
    return { path: !!path, closest, left: Math.hypot(b.x - goal.x, b.z - goal.z), passed: w.act("real-people", "near", a.x, a.z, 200).length };
  }, GRID.up);
  expect(r.path).toBe(true);
  expect(r.passed).toBeGreaterThan(10);   // there are people along his way
  expect(r.closest).toBeGreaterThan(0.5); // never through anyone (his 0.3 m and their 0.28 m)
  expect(r.left).toBeLessThan(1.0);       // and he got there
});
