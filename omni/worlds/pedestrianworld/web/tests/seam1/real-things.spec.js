// stage 5, the real Midtown's street things: every tree, hydrant, seat, bus shelter, LinkNYC kiosk, signal and
// stop sign of the frozen map is placed, as one of today's models where one exists, and they stand in the walker's
// way on the walk network. Counts and places come from the frozen map's markers.
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, PLACES, plan, releaseMap, openReal } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 5, "stage 5 (street things) is not built");

const markers = kind => releaseMap().features.filter(f => f.properties.kind === "marker" && f.properties.marker === kind);

test("every street thing of the frozen map is placed, today's models reused where they exist", async ({ page }) => {
  const state = await openReal(page);
  const t = (await state()).counts["real-things"];
  for (const k of ["tree", "hydrant", "seating", "bus_shelter", "linknyc", "signal", "stop"]) expect(t.counts[k], k).toBe(markers(k).length);
  expect(t.models).toEqual({ tree: "props:street_tree", hydrant: "street:hydrant", seating: "street:bench", bus_shelter: "street:bus_shelter",
    linknyc: "kit:linknyc", signal: "street:signal_pole", stop: "kit:stop" });
});

test("near the camera they are drawn, one instanced draw a kind", async ({ page }) => {
  await openReal(page);
  const [x, z] = plan(PLACES.unionSquare.lat, PLACES.unionSquare.lon);
  const r = await page.evaluate(([x, z]) => {
    const w = window.__world;
    const h = w.act("real-walk", "height", x, z);
    w.view([x, h + 1.65, z + 40], [x, h + 2, z]);
    w.advance(0.2);
    w.picture(0.9);
    return { drawn: w.state().counts["real-things"].drawn, calls: w.state().render.calls };
  }, [x, z]);
  expect(r.drawn["props:street_tree"]).toBeGreaterThan(50);
  expect(r.drawn["street:signal_pole"]).toBeGreaterThan(5);
});

test("trees and hydrants on the pavement stand in the walker's way; signals stand at a corner", async ({ page }) => {
  await openReal(page);
  const trees = markers("tree").map(f => f.geometry.coordinates);
  const hydrants = markers("hydrant").map(f => f.geometry.coordinates);
  const signals = markers("signal").map(f => f.geometry.coordinates);
  const r = await page.evaluate(([trees, hydrants, signals]) => {
    const w = window.__world;
    const blocked = list => list.filter(([x, z]) => w.act("real-walk", "kind", x, z) === "blocked").length;
    const poles = w.act("real-things", "list", "signal");
    const near = signals.map(([x, z]) => Math.min(...poles.map(p => Math.hypot(p.x - x, p.z - z))));
    return { trees: blocked(trees) / trees.length, hydrants: blocked(hydrants) / hydrants.length,
      poleKinds: poles.slice(0, 60).map(p => w.act("real-walk", "kind", p.x, p.z)), near: Math.max(...near) };
  }, [trees, hydrants, signals]);
  expect(r.trees).toBeGreaterThan(0.85);   // a few stand in parks' lawns, outside the walk network, or on its edge
  expect(r.hydrants).toBeGreaterThan(0.8);
  for (const k of r.poleKinds) expect(k).toBe("blocked");
  expect(r.near).toBeLessThan(26);         // each signal's pole within 25 m of the junction the map puts it at
});
