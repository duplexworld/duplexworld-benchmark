// the lane paint of the real Midtown: drawn where the frozen map's lanes are, on the road and nowhere else, a
// few draws a tile. Expected places come from the frozen map's own lane features (which NYC DOT's records give).
import { test, expect } from "@playwright/test";
import { BUILT, INDEX, releaseMap, openReal } from "./real-helpers.js";

test.skip(!BUILT || !INDEX?.layers?.paint_paint, "the lane paint is not built (map2d release)");

// a lane's middle, and the way across it (the 3D fits the lanes to the drawn kerbs, so the paint may sit a little
// to one side of where the 2D map's centred layout put it)
const mid = f => {
  const c = f.geometry.coordinates, a = c[0], b = c[c.length - 1], L = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
  const m = c.length > 2 ? c[Math.floor(c.length / 2)] : [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  return [m[0], m[1], -(b[1] - a[1]) / L, (b[0] - a[0]) / L];
};

test("42nd Street's red bus lanes and Broadway's green bike lane are painted where the map has them", async ({ page }) => {
  await openReal(page);
  const map = releaseMap().features;
  const bus = map.filter(f => f.properties.kind === "bus_lane" && f.properties.street === "E 42nd St" && f.properties.red).map(mid);
  const bike = map.filter(f => f.properties.kind === "bike_lane" && f.properties.street === "Broadway" && f.properties.bike_lane === "protected").map(mid);
  expect(bus.length).toBeGreaterThan(4);
  expect(bike.length).toBeGreaterThan(8);
  const r = await page.evaluate(([bus, bike]) => {
    const w = window.__world;
    // painted within 3 m across the lane's middle
    const on = (layer, pts) => pts.filter(([x, z, nx, nz]) => [0, 0.5, -0.5, 1, -1, 1.5, -1.5, 2, -2, 2.5, -2.5, 3, -3]
      .some(o => w.act(layer, "surfaceAt", x + nx * o, z + nz * o) !== null)).length;
    return { bus: on("real-bus-lanes", bus), bike: on("real-bike-lanes", bike) };
  }, [bus, bike]);
  expect(r.bus / bus.length).toBeGreaterThan(0.8);
  expect(r.bike / bike.length).toBeGreaterThan(0.8);
});

test("paint lies on the road, never on a pavement, and switching it off takes only it", async ({ page }) => {
  await openReal(page);
  const pave = releaseMap().features.filter(f => f.properties.kind === "marker" && f.properties.marker === "person")
    .map(f => f.geometry.coordinates).slice(0, 300);
  const onPave = await page.evaluate(pts => pts.filter(([x, z]) => ["real-paint", "real-bus-lanes", "real-bike-lanes"]
    .some(l => window.__world.act(l, "surfaceAt", x, z) !== null)).length, pave);
  expect(onPave).toBeLessThanOrEqual(3);
  const s = await (await openReal(page, "off=real-paint"))();
  expect(s.layers["real-paint"]).toBe(false);
  expect(s.layers["real-bus-lanes"]).toBe(true);
  expect(s.layers["real-roads"]).toBe(true);
});
