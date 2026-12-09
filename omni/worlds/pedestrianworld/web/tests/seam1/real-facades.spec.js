// the facades of the real Midtown: the building's type is the one its raw records say (the ten test buildings
// are checked against their raw OSM, LPC and PLUTO records in tests/test_city3d.py), and its walls really show
// windows: a picture of a facade has rows of light and dark in it, where 's plain wall was one colour a face. 
// review: the facades are their own layer (real-facades): switched off, the walls go back to their plain colour and
// every building is still drawn. Expected values come from the raw snapshots as saved from their sources
// (web/data/open/, the LPC's own record) and Wikipedia's places, never from the build's output.
import { test, expect } from "@playwright/test";
import { PNG } from "pngjs";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { join } from "node:path";
import { worldPath } from "../world-paths.js";
import { BUILT, STAGE, INDEX, plan, openReal } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 3 || !INDEX?.layers?.buildings?.facades, "no facades built");

// Grand Central Terminal's raw LPC record (the Landmarks Preservation Commission's database, as fetched)
const LPC = JSON.parse(gunzipSync(readFileSync(join(worldPath("open_data"), "lpc.json.gz"))).toString("utf8"));
const GCT = LPC.features.map(f => f.properties).find(p => String(p.bin).split(".")[0] === "1035381");

// the spread of brightness over the middle of a picture: windows in a wall make it larger
function spread(buffer) {
  const png = PNG.sync.read(buffer);
  const v = [];
  for (let y = Math.floor(png.height * 0.3); y < png.height * 0.7; y += 2) {
    for (let x = Math.floor(png.width * 0.35); x < png.width * 0.65; x += 2) {
      const i = (y * png.width + x) * 4;
      v.push(0.2126 * png.data[i] + 0.7152 * png.data[i + 1] + 0.0722 * png.data[i + 2]);
    }
  }
  const m = v.reduce((a, b) => a + b, 0) / v.length;
  return Math.sqrt(v.reduce((a, b) => a + (b - m) ** 2, 0) / v.length);
}

test("the facades are their own layer, and Grand Central's is its stone with windows, as the LPC says", async ({ page }) => {
  const s = await (await openReal(page))();
  expect(s.layers["real-facades"]).toBe(true);
  expect(s.counts["real-facades"].shown).toBe(true);
  expect(Object.keys(s.counts["real-facades"].types).length).toBeGreaterThanOrEqual(3); // glass, punched, panels at least
  // the LPC's record: stone, masonry, so punched windows (the spec's rule 2)
  expect(GCT.mat_prim).toBe("Stone");
  const gct = await page.evaluate(() => window.__world.act("real-facades", "facadeOf", "bin1035381"));
  expect(gct.type).toBe("punched");
  expect(gct.why).toContain("Stone");
});

// the Chrysler Building (Wikipedia's point) from the far pavement of Lexington Avenue across from it, at eye height
async function chrysler(page) {
  const [x, z] = plan(40.751621, -73.975502);
  await page.evaluate(([x, z]) => {
    const w = window.__world;
    const ex = -177, ez = 233.6, h = w.act("real-walk", "height", ex, ez);
    w.view([ex, h + 1.65, ez], [x, h + 22, z]);
    w.advance(0.1);
    w.picture(0.9);
  }, [x, z]);
  return spread(await page.locator("#stage canvas").screenshot());
}

test("a facade shows its windows: rows of light and dark on the wall", async ({ page }) => {
  await openReal(page, "off=real-people,real-cars,real-things");
  // 's plain walls, one flat colour a face, spread about 3 grey levels here; rows of windows several times that
  const spreadOn = await chrysler(page);
  console.log(`facade spread ${spreadOn.toFixed(1)}`);
  expect(spreadOn).toBeGreaterThan(8);
});

test("?off=real-facades turns the walls back to their plain colour, every building still drawn", async ({ page }) => {
  const s = await (await openReal(page, "off=real-people,real-cars,real-things,real-facades"))();
  expect(s.layers["real-facades"]).toBe(false);
  expect(s.layers["real-buildings"]).toBe(true);
  const spreadOff = await chrysler(page);
  console.log(`plain spread ${spreadOff.toFixed(1)}`);
  expect(spreadOff).toBeLessThan(6); // one colour a face again, as drew it
  const off = await page.evaluate(() => window.__world.draws().layers["real-buildings"]);
  // and back on from the panel: the windows return, the same buildings drawn
  await page.getByTestId("layer-switch-real-facades").check();
  await expect.poll(() => page.evaluate(() => window.__world.state().layers["real-facades"])).toBe(true);
  expect(await chrysler(page)).toBeGreaterThan(8);
  expect(await page.evaluate(() => window.__world.draws().layers["real-buildings"])).toBe(off);
});
