// C04, the page tests of the Bay Area in 3D : the page and its credit, tiles loaded
// and dropped as the camera flies, the picture time at the six spots, and from later stages the walker, the free
// camera and the layers. Run against the built page on our own server (playwright.config.js).
import { test, expect } from "@playwright/test";
import { open, lookFrom, pictureMs, SPOTS, streetLines, distanceTo } from "./helpers.js";

test("the page names its stage and credits OpenStreetMap", async ({ page }) => {
  const errors = await open(page);
  const st = await page.evaluate(() => ({ title: document.title, idx: window.__world.index().stage,
    failed: window.__world.state().failed }));
  expect(st.failed).toEqual({}); // every layer of the stage built
  // (C06 adds the moving life's stage after it)
  expect(st.title.startsWith(`The Bay Area in 3D, stage ${st.idx.n} of 6: ${st.idx.name}`)).toBe(true);
  await expect(page.getByTestId("credits")).toContainText("© OpenStreetMap contributors");
  await expect(page.getByTestId("credits")).toContainText("3DEP");
  expect(errors).toEqual([]);
});

test("tiles load and unload as the camera flies", async ({ page }) => {
  await open(page);
  const at = async (lonlatSpot, y) => page.evaluate(async ([id, y]) => {
    const w = window.__world;
    const s = w.index().spots.find(s => s.id === id);
    w.view([s.xz[0], y, s.xz[1] + 300], [s.xz[0], 0, s.xz[1]]);
    w.advance(0.1);
    await w.settle();
    return { tiles: w.act("ground", "tiles"), stats: w.act("ground", "stats"), far: w.state().counts.far };
  }, [lonlatSpot, y]);
  const sf = await at("market-4th", 300);
  expect(sf.tiles.length).toBeGreaterThan(10);
  expect(sf.tiles.length).toBeLessThan(120);
  const sj = await at("san-jose", 300);
  expect(sj.tiles.length).toBeGreaterThan(10);
  const both = sf.tiles.filter(k => sj.tiles.includes(k));
  expect(both).toEqual([]); // San Francisco's tiles were dropped, San Jose's loaded
  expect(sj.stats.drops).toBeGreaterThanOrEqual(sf.tiles.length);
  expect(sj.stats.loads).toBeGreaterThanOrEqual(sf.tiles.length + sj.tiles.length);
  // from high above nothing near loads: the far view stands in
  const high = await at("above-sf", 9000);
  expect(high.tiles.length).toBe(0);
  expect(high.far.mid.loaded + high.far.far.loaded).toBeGreaterThan(20);
});

test("one picture takes under 2 s at each of the six spots", async ({ page }) => {
  await open(page);
  for (const id of SPOTS) {
    await lookFrom(page, id);
    const ms = await pictureMs(page);
    console.log(`${id}: ${Math.round(ms)} ms`);
    expect(ms, id).toBeLessThan(2000);
  }
});

test("the walk network leads a block along Market Street, and its three downtowns load", async ({ page }) => {
  await open(page);
  const r = await page.evaluate(async () => {
    const w = window.__world;
    if (!w.state().layers.walk) return null;
    const s = w.index().spots.find(s => s.id === "market-4th").xz;
    // a pavement spot near Market and 4th, and one about a block (120 m) along Market Street to the south west
    const a = w.act("walk", "nearestWalkable", s[0] - 12, s[1] + 12, 0.3, 30);
    const b = w.act("walk", "nearestWalkable", s[0] - 95, s[1] + 85, 0.3, 30);
    const path = w.act("walk", "path", a, b);
    const len = path ? path.slice(1).reduce((t, p, i) => t + Math.hypot(p[0] - path[i][0], p[1] - path[i][1]), 0) : 0;
    await w.act("walk", "load", "oakland");
    await w.act("walk", "load", "san_jose");
    const sj = w.index().spots.find(s => s.id === "san-jose").xz;
    return { a, b, len, kindA: w.act("walk", "kind", a.x, a.z), downtowns: w.act("walk", "downtowns"),
      sjWalkable: !!w.act("walk", "nearestWalkable", sj[0], sj[1], 0.3, 60) };
  });
  test.skip(r === null, "the walk network comes with stage 2");
  expect(r.len).toBeGreaterThan(100);
  expect(r.len).toBeLessThan(260);
  expect(r.downtowns.sort()).toEqual(["oakland", "san_francisco", "san_jose"]);
  expect(r.sjWalkable).toBe(true);
});

test("the walker walks a block along Market Street, his feet on the pavement", async ({ page }) => {
  await open(page, "clock=manual");
  const on = await page.evaluate(() => !!window.__world.state().layers.walker);
  test.skip(!on, "the walker comes with stage 4");
  const r = await page.evaluate(async () => {
    const w = window.__world;
    const s = w.index().spots.find(s => s.id === "market-4th").xz;
    const a = w.act("walk", "nearestWalkable", s[0] - 12, s[1] + 12, 0.35, 30);
    const b = w.act("walk", "nearestWalkable", s[0] - 95, s[1] + 85, 0.35, 30);
    w.act("walker", "place", a.x, a.z, 225);
    document.querySelector("[data-testid=camera-follow]").click();
    w.advance(2);
    const path = w.act("walker", "goTo", b.x, b.z);
    const len = path ? path.slice(1).reduce((t, p, i) => t + Math.hypot(p[0] - path[i][0], p[1] - path[i][1]), 0) : 0;
    const before = w.state().counts.walker;
    let walked = 0, last = before.position, ys = [];
    for (let t = 0; t < 150; t += 2) {
      w.advance(2);
      const st = w.state().counts.walker;
      walked += Math.hypot(st.position.x - last.x, st.position.z - last.z);
      last = st.position;
      ys.push(st.y - w.act("walk", "height", st.position.x, st.position.z));
      if (!st.roaming && t > 4) break;
    }
    const end = w.state().counts.walker;
    return { len, walked, a, b, end: end.position, kind: w.act("walk", "kind", end.position.x, end.position.z),
      feet: Math.max(...ys.map(Math.abs)), speed: before.speed, mode: w.state().camera.mode };
  });
  expect(r.len).toBeGreaterThan(100);
  expect(Math.hypot(r.end.x - r.b.x, r.end.z - r.b.z)).toBeLessThan(1.0); // arrived
  expect(r.walked).toBeGreaterThan(100);
  expect(["pavement", "crosswalk", "pedestrian_plaza", "plaza"]).toContain(r.kind);
  expect(r.feet).toBeLessThan(0.3); // his feet follow the walk network's ground
  expect(r.mode).toBe("follow");
  // on Market Street, by the frozen map's own centre line (its pavements are about 10 m out)
  const market = await streetLines("MARKET ST");
  expect(distanceTo(market, r.a.x, r.a.z)).toBeLessThan(25);
  expect(distanceTo(market, r.end.x, r.end.z)).toBeLessThan(25);
});

test("the free camera flies anywhere: W forward, Space up, R and F look up and down", async ({ page }) => {
  await open(page, "clock=manual");
  const r = await page.evaluate(() => {
    const w = window.__world;
    w.view([20000, 900, 20000], [20000, 900, 19000]); // over the bay off San Mateo, looking north
    document.querySelector("[data-testid=camera-fly]").click();
    w.advance(0.2);
    return { mode: w.state().camera.mode, eye: w.state().camera.eye };
  });
  expect(r.mode).toBe("fly");
  const hold = async (key, s) => { await page.keyboard.down(key); await page.evaluate(s => window.__world.advance(s), s); await page.keyboard.up(key); };
  await hold("w", 2);
  const a = await page.evaluate(() => window.__world.state().camera);
  expect(r.eye[2] - a.eye[2]).toBeGreaterThan(200); // flew north, fast at this height
  await hold("Space", 1);
  const b = await page.evaluate(() => window.__world.state().camera);
  expect(b.eye[1]).toBeGreaterThan(a.eye[1] + 50);
  await hold("r", 1);
  const c = await page.evaluate(() => window.__world.state().camera);
  expect(c.direction[1]).toBeGreaterThan(a.direction[1] + 0.3); // looked up
  await hold("f", 1);
  const d = await page.evaluate(() => window.__world.state().camera);
  expect(Math.abs(d.direction[1] - a.direction[1])).toBeLessThan(0.05);
  // it never goes under the ground: over the top of Russian Hill, C held long
  await page.evaluate(async () => {
    const w = window.__world;
    const s = w.index().spots.find(s => s.id === "russian-hill").xz;
    w.view([s[0], 300, s[1] + 100], [s[0], 300, s[1]]);
    // the manual clock: tick until the tile under the camera is in
    const under = () => w.act("ground", "tiles").some(k => { const [l, i, j] = k.split("_").map(Number), g = w.index().grid, n = l === 8 ? g.detail : g.block;
      return Math.floor((s[0] - g.x0) / n) === i && Math.floor((s[1] + 100 - g.z0) / n) === j; });
    for (let i = 0; i < 200 && !under(); i++) { w.advance(0.05); await new Promise(r => setTimeout(r, 50)); }
  });
  await hold("c", 8);
  const e = await page.evaluate(() => { const w = window.__world, c = w.state().camera;
    return { y: c.eye[1], g: w.act("ground", "height", c.eye[0], c.eye[2]) }; });
  expect(e.g).toBeGreaterThan(60); // the hill, not the bay
  expect(e.y).toBeGreaterThanOrEqual(e.g + 0.25);
});
