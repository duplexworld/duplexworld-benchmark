// stage 4, the walker on the real map: today's walker at eye height walks a block of Madison Avenue at his real
// pace, steps round a still person in his way, and a real block (a test closure) always stops him, however short the
// way round, while a way clear of it he walks. Distances come from the Manhattan grid's turn (config
// city3d.grid_deg) and the walker's own pace (100 m a minute), not from the build.
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, UPTOWN, openReal } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 4, "stage 4 (the walker) is not built");

async function firstPerson(page) {
  await page.getByTestId("camera-first").click();
  await page.waitForFunction(() => window.__world.state().camera.mode === "first");
  await page.evaluate(() => window.__world.advance(3));
}

test("he stands on a pavement at the first task's corner and sees through his own eyes", async ({ page }) => {
  const state = await openReal(page);
  await firstPerson(page);
  const s = await state();
  const w = s.counts["real-walker"];
  expect(w.loaded).toBe(true);
  const kind = await page.evaluate(([x, z]) => window.__world.act("real-walk", "kind", x, z), [w.position.x, w.position.z]);
  expect(kind).toBe("pavement");
  const ground = await page.evaluate(([x, z]) => window.__world.act("real-walk", "height", x, z), [w.position.x, w.position.z]);
  expect(Math.abs(w.y - ground)).toBeLessThan(0.05);
  expect(Math.abs(s.camera.eye[1] - (ground + 1.65))).toBeLessThan(0.1);
});

test("he walks a block up Madison Avenue at his real pace", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(up => {
    const w = window.__world;
    const a = w.act("real-walker", "where");
    const h = up * Math.PI / 180, L = 80;
    const goal = w.act("real-walk", "nearestWalkable", a.x + Math.sin(h) * L, a.z - Math.cos(h) * L);
    const path = w.act("real-walker", "goTo", goal.x, goal.z);
    let t = 0;
    while (t < 120 && w.state().counts["real-walker"].roaming) { w.advance(0.5); t += 0.5; }
    const b = w.act("real-walker", "where");
    return { path: !!path, t, gone: Math.hypot(b.x - a.x, b.z - a.z), left: Math.hypot(b.x - goal.x, b.z - goal.z), straight: Math.hypot(goal.x - a.x, goal.z - a.z) };
  }, UPTOWN);
  expect(r.path).toBe(true);
  expect(r.left).toBeLessThan(0.5);
  expect(r.gone).toBeGreaterThan(70);
  // about 100 m a minute (), a little slower for starting, stopping and the odd corner: the same band about it as
  // 's about 1.4 m/s (1.1 to 1.45)
  const PACE = 100 / 60;
  expect(r.straight / r.t).toBeGreaterThan(PACE * 1.1 / 1.4);
  expect(r.straight / r.t).toBeLessThan(PACE * 1.45 / 1.4);
});

test("he steps round a still person in his way and goes on", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(up => {
    const w = window.__world;
    const a = w.act("real-walker", "where");
    const h = up * Math.PI / 180, fx = Math.sin(h), fz = -Math.cos(h);
    const px = a.x + fx * 6, pz = a.z + fz * 6;
    w.act("real-people", "add", px, pz, 209);
    w.advance(0.2);
    const goal = [a.x + fx * 12, a.z + fz * 12];
    const path = w.act("real-walker", "goTo", goal[0], goal[1]);
    let closest = Infinity, side = 0, t = 0;
    while (t < 30 && w.state().counts["real-walker"].roaming) {
      w.advance(0.1); t += 0.1;
      const b = w.act("real-walker", "where");
      const d = Math.hypot(b.x - px, b.z - pz);
      closest = Math.min(closest, d);
      const along = (b.x - a.x) * fx + (b.z - a.z) * fz;
      if (Math.abs(along - 6) < 0.4) side = Math.max(side, Math.abs(-(b.x - a.x) * fz + (b.z - a.z) * fx));
    }
    const b = w.act("real-walker", "where");
    return { path: !!path, closest, side, left: Math.hypot(b.x - goal[0], b.z - goal[1]) };
  }, UPTOWN);
  expect(r.path).toBe(true);
  expect(r.left).toBeLessThan(0.6);          // he got there
  expect(r.closest).toBeGreaterThan(0.5);    // never through the person (his 0.3 m and their 0.28 m)
  expect(r.side).toBeGreaterThan(0.45);      // he stepped aside to pass
});

test("without a real block he takes any route, however roundabout: across the avenue mid-block, by the corner", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(up => {
    const w = window.__world;
    const a = w.act("real-walker", "where");
    const e = (up + 90) * Math.PI / 180, n = up * Math.PI / 180;
    // 40 m up the avenue and over to the far side of it: the straight line runs across the roadbed
    const far = w.act("real-walk", "nearestWalkable", a.x + Math.sin(n) * 40 + Math.sin(e) * 28, a.z - Math.cos(n) * 40 - Math.cos(e) * 28);
    const path = w.act("real-walker", "goTo", far.x, far.z);
    let L = 0;
    for (let i = 1; path && i < path.length; i++) L += Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]);
    return { path: !!path, length: L, straight: Math.hypot(far.x - a.x, far.z - a.z) };
  }, UPTOWN);
  expect(r.path).toBe(true);
  expect(r.length).toBeGreaterThan(r.straight + 5);
});

test("a real block stops him: a closure across the pavement, and he walks up to it", async ({ page }) => {
  await openReal(page);
  await firstPerson(page);
  const setup = await page.evaluate(up => {
    const w = window.__world;
    const a = w.act("real-walker", "where");
    const h = up * Math.PI / 180, fx = Math.sin(h), fz = -Math.cos(h);
    w.act("real-walker", "place", a.x, a.z, up);
    const c = [a.x + fx * 8, a.z + fz * 8];
    // across his way, from the building line out over the road
    w.act("real-walk", "close", "test", [c[0] + fz * 14, c[1] - fx * 14], [c[0] - fz * 14, c[1] + fx * 14], 0.5);
    w.advance(0.5);
    const refused = w.act("real-walker", "goTo", a.x + fx * 20, a.z + fz * 20) === null;
    return { a, fx, fz, refused, state: w.state().counts["real-walk"] };
  }, UPTOWN);
  expect(setup.refused).toBe(true);
  expect(setup.state.closures).toBe(1);
  expect(setup.state.barriers).toBeGreaterThan(5);
  await page.keyboard.down("w");
  const along = await page.evaluate(({ a, fx, fz }) => {
    const w = window.__world;
    for (let i = 0; i < 24; i++) w.advance(0.5);
    const b = w.act("real-walker", "where");
    return (b.x - a.x) * fx + (b.z - a.z) * fz;
  }, setup);
  await page.keyboard.up("w");
  expect(along).toBeGreaterThan(5);   // he walked up to it
  expect(along).toBeLessThan(7.6);    // and stopped there, the barrier half a metre either side of its line
});

test("a real block always stops him, however short the way round, and a way clear of it he walks", async ({ page }) => {
  await openReal(page);
  const r = await page.evaluate(up => {
    const w = window.__world;
    const a = w.act("real-walker", "where");
    const h = up * Math.PI / 180, fx = Math.sin(h), fz = -Math.cos(h);
    const c = [a.x + fx * 8, a.z + fz * 8];
    // a barrier 2 m long across his way: the way round it is a step to the side
    w.act("real-walk", "close", "short", [c[0] + fz, c[1] - fx], [c[0] - fz, c[1] + fx], 0.5);
    w.advance(0.5);
    const ahead = w.act("real-walk", "nearestWalkable", a.x + fx * 20, a.z + fz * 20);
    const round = w.act("real-walk", "path", [a.x, a.z], [ahead.x, ahead.z]);
    let L = 0;
    for (let i = 1; round && i < round.length; i++) L += Math.hypot(round[i][0] - round[i - 1][0], round[i][1] - round[i - 1][1]);
    const refused = w.act("real-walker", "goTo", ahead.x, ahead.z) === null;
    // back the other way, whose straight line crosses no closure
    const back = w.act("real-walk", "nearestWalkable", a.x - fx * 10, a.z - fz * 10);
    const path = w.act("real-walker", "goTo", back.x, back.z);
    let t = 0;
    while (t < 20 && w.state().counts["real-walker"].roaming) { w.advance(0.25); t += 0.25; }
    const b = w.act("real-walker", "where");
    return { round: L, straight: Math.hypot(ahead.x - a.x, ahead.z - a.z), refused, walked: !!path,
      left: Math.hypot(b.x - back.x, b.z - back.z) };
  }, UPTOWN);
  expect(r.round).toBeGreaterThan(0);
  expect(r.round).toBeLessThan(r.straight + 8); // a short way round, and still he is not sent
  expect(r.refused).toBe(true);
  expect(r.walked).toBe(true);
  expect(r.left).toBeLessThan(0.6);
});
