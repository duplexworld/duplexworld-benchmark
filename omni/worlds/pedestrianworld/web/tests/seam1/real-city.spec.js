// The OSM-derived Midtown page opens on the stage built so far, its layers switch off one by
// one, the ground stands at its real height, and a picture at each of the four spots takes under 2 s in software
// WebGL at the call's picture size. Expected values come from outside the build: Wikipedia's and the survey's
// coordinates, turned into plan metres with the frozen map's own frame.
import { test, expect } from "@playwright/test";
import { BUILT, INDEX, STAGE, PLACES, plan, openReal } from "./real-helpers.js";

test.skip(!BUILT, "the real Midtown is not built (scripts/build_city3d.py)");

test("the page opens the OSM-derived Midtown, with its stage in the title", async ({ page }) => {
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const state = await openReal(page);
  const s = await state();
  // and the stage of moving life built so far
  const moving = INDEX.moving ? `; moving life, stage ${INDEX.moving.n} of 6: ${INDEX.moving.names[INDEX.moving.n - 1]}` : "";
  await expect(page).toHaveTitle(`Pedestrian world: real Midtown in 3D, stage ${STAGE} of 6: ${INDEX.stage.names[STAGE - 1]}${moving}`);
  expect(s.layers["real-ground"]).toBe(true);
  expect(s.real.release).toBe("map2d-v2"); // raised from the 2D map with its lanes
  await expect(page.getByTestId("real-credits")).toContainText("\u00a9 OpenStreetMap contributors");
  expect(errors).toEqual([]);
});

test("each layer of the real Midtown has its own ?off= switch", async ({ page }) => {
  const ids = ["real-ground", "real-roads", "real-walk", "real-buildings", "real-doors", "real-things", "real-people", "real-walker", "real-cars",
    "real-paint", "real-bus-lanes", "real-bike-lanes", "real-walk-view", "real-facades", // the lane paint, the walk
    // network view; the review: the facades, their own layer; the road network, its signals, its viaducts and
    // its view
    "real-roadnet", "real-signals", "real-viaduct", "real-network-view", "real-traffic", "real-crowd",
    "real-signs", "real-ads", "real-actors"]; // Road signs, task ad boards and (N27) task street actors.
  const views = ["real-walk-view", "real-network-view"]; // off by default
  const built = Object.keys(await (await openReal(page))().then(s => s.layers));
  for (const id of built) expect(ids, id).toContain(id);
  // the leaves one at a time in one page; the ground takes everything with it
  const leaves = built.filter(id => !["real-ground", "real-walk", "real-buildings", "real-roadnet"].includes(id));
  let s = await (await openReal(page, `off=${leaves.join(",")}`))();
  for (const id of built) expect(s.layers[id], id).toBe(!leaves.includes(id) && !views.includes(id)); // off by default
  s = await (await openReal(page, "off=real-ground"))();
  for (const id of built) expect(s.layers[id], id).toBe(id === "real-ads" || id === "real-actors"); // (a task's, on their own)
});

test("the ground stands at its real height: 5th Avenue at E 42nd is higher than 1st Avenue at E 42nd", async ({ page }) => {
  await openReal(page);
  const [x5, z5] = plan(PLACES.fifthAnd42nd.lat, PLACES.fifthAnd42nd.lon);
  const [x1, z1] = plan(PLACES.firstAnd42nd.lat, PLACES.firstAnd42nd.lon);
  const [h5, h1] = await page.evaluate(([a, b]) => [window.__world.act("real-ground", "height", a[0], a[1]),
    window.__world.act("real-ground", "height", b[0], b[1])], [[x5, z5], [x1, z1]]);
  // Midtown falls about 20 m from 5th Avenue to the East River; 1st Avenue is a step above the river
  expect(h5).toBeGreaterThan(h1 + 8);
  expect(h5).toBeGreaterThan(15);
  expect(h5).toBeLessThan(35);
  expect(h1).toBeGreaterThan(2);
});

test("one picture at each of the four spots takes under 2 s in software WebGL at 1280 by 720", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page);
  for (const name of ["columbusCircle", "timesSquare", "grandCentral", "unionSquare"]) {
    const [x, z] = plan(PLACES[name].lat, PLACES[name].lon);
    const ms = await page.evaluate(([x, z]) => {
      const w = window.__world;
      const h = w.act("real-walk", "height", x, z) ?? w.act("real-ground", "height", x, z);
      w.view([x, h + 1.65, z + 30], [x, h + 3, z - 10]);
      w.advance(0.1);
      w.picture(0.9);
      const t = performance.now();
      w.picture(0.9);
      return performance.now() - t;
    }, [x, z]);
    expect(ms, name).toBeLessThan(2000);
  }
});
