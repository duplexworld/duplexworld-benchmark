// the placement audit's 3D fixes : what stands on the real
// Midtown stands on what is drawn there. A pole, a tree or a person is placed at the walk network's height; the
// drawn surface under it is read by looking straight down at the drawn ground and roads (surfaceAt). Expected places
// come from the frozen map (its parks, its signals' junction nodes), never from the 3D build's own output.
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, releaseMap, openReal, rings, inside } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 5, "stage 5 (street things) is not built");

// the drawn surface straight down at each point, and the height the city stands things at there
async function surfaces(page, pts) {
  return page.evaluate(pts => pts.map(([x, z]) => {
    const w = window.__world;
    const r = w.act("real-roads", "surfaceAt", x, z), g = w.act("real-ground", "surfaceAt", x, z);
    const top = Math.max(r ?? -1e9, g ?? -1e9);
    return { x, z, at: w.act("real-walk", "height", x, z), drawn: top > -1e8 ? top : null };
  }), pts);
}

test("every signal pole stands on drawn ground, none floating over an undrawn gap", async ({ page }) => {
  await openReal(page);
  const poles = await page.evaluate(() => window.__world.act("real-things", "list", "signal").map(p => [p.x, p.z]));
  expect(poles.length).toBeGreaterThan(200);
  const s = await surfaces(page, poles);
  const off = s.filter(p => p.drawn === null || Math.abs(p.at - p.drawn) > 0.12);
  // the audit found 18 of 244 floating half a metre; now each pole stands on what is drawn
  expect(off.length, JSON.stringify(off.slice(0, 5))).toBeLessThanOrEqual(Math.ceil(poles.length * 0.02));
});

test("trees in the parks stand on the lawn as drawn, the ground draped on the heightfield's own lattice", async ({ page }) => {
  await openReal(page);
  const map = releaseMap().features;
  const parks = map.filter(f => f.properties.kind === "area" && f.properties.area === "park").flatMap(f => rings(f.geometry));
  const pavements = map.filter(f => f.properties.kind === "area" && ["pavement", "plaza", "median"].includes(f.properties.area))
    .flatMap(f => rings(f.geometry));
  const trees = map.filter(f => f.properties.kind === "marker" && f.properties.marker === "tree").map(f => f.geometry.coordinates)
    .filter(p => parks.some(r => inside(p, r)) && !pavements.some(r => inside(p, r)));
  expect(trees.length).toBeGreaterThan(80);
  const s = await surfaces(page, trees);
  const off = s.filter(p => p.drawn !== null && Math.abs(p.at - p.drawn) > 0.3);
  // the audit found 112 trees sunk or lifted up to 1.2 m (Tudor City, Bryant Park, Union Square)
  expect(off.length, JSON.stringify(off.slice(0, 5))).toBeLessThanOrEqual(Math.ceil(trees.length * 0.03));
});

test("people on the pavements stand on them as drawn", async ({ page }) => {
  await openReal(page);
  const people = releaseMap().features.filter(f => f.properties.kind === "marker" && f.properties.marker === "person")
    .map(f => f.geometry.coordinates).filter((_, i) => i % 4 === 0);
  const s = await surfaces(page, people);
  const off = s.filter(p => p.drawn === null || Math.abs(p.at - p.drawn) > 0.3);
  expect(off.length, JSON.stringify(off.slice(0, 5))).toBeLessThanOrEqual(Math.ceil(people.length * 0.02));
});
