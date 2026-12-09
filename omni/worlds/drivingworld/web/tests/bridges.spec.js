// C05, the page tests of the real bridges : the bridges layer draws every named
// bridge's kit pieces, near ones in full and far ones simpler, and one picture takes under 2 s at a view of each
// named bridge. Run against the built page on our own server (playwright.config.js).
import { test, expect } from "@playwright/test";
import { open, pictureMs } from "./helpers.js";

const look = (page, view) => page.evaluate(async ([eye, target]) => {
  const w = window.__world;
  w.view(eye, target);
  w.advance(0.1);
  await w.settle();
  return w.state().counts.bridges;
}, view);

test("the bridges layer draws the named bridges' pieces, simpler far away", async ({ page }) => {
  const errors = await open(page);
  const named = await page.evaluate(() => window.__world.act("bridges", "named"));
  expect(named.map(b => b.id)).toEqual(expect.arrayContaining(["bay-bridge-west", "bay-bridge-east", "san-mateo",
    "dumbarton", "lefty-odoul", "leimert"]));
  const west = named.find(b => b.id === "bay-bridge-west");
  // on the west span's deck its towers, cables and suspenders are drawn in full; the far bridges simpler
  const near = await look(page, west.views.deck);
  expect(near.pieces["bay bridge tower w3"]).toBe(1);
  expect(near.near).toBeGreaterThan(500);
  expect(near.far).toBeGreaterThan(100);
  expect(near.drawn["bay bridge tower w3"]).toEqual([1, 0]);
  // from downtown Oakland, 9 km off, the same tower in its far version; from the Dumbarton Bridge, 40 km south,
  // past the haze, not at all
  const oak = await page.evaluate(() => window.__world.index().spots.find(s => s.id === "oakland").xz);
  const mid = await look(page, [[oak[0], 60, oak[1]], [oak[0] - 1000, 40, oak[1] + 500]]);
  expect(mid.drawn["bay bridge tower w3"]).toEqual([0, 1]);
  const dum = named.find(b => b.id === "dumbarton");
  const far = await look(page, dum.views.side);
  expect(far.drawn["bay bridge tower w3"]).toEqual([0, 0]);
  expect(far.drawn["dum girder"][0]).toBeGreaterThan(0);
  expect(errors).toEqual([]);
});

test("one picture takes under 2 s at a view of each named bridge", async ({ page }) => {
  await open(page);
  const named = await page.evaluate(() => window.__world.act("bridges", "named"));
  for (const b of named) {
    await look(page, b.views.deck);
    const ms = await pictureMs(page);
    console.log(`${b.id}: ${Math.round(ms)} ms`);
    expect(ms, b.id).toBeLessThan(2000);
  }
});
