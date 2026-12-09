//C11 follow-on, the road signs layer (src/real/layers/signs.js) on the built page: off unless asked
// for; asked for (?on=signs), at Kearny Street and Bush Street it draws the posts the build placed, the names and
// hundred blocks the prototype had there (read off OpenStreetMap's addresses by hand, independent of the build's
// matching), the ONE WAY signs and no no-turn sign; switching it off and on again draws the same picture.
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

test.describe.configure({ mode: "serial" });
const KEARNY_BUSH = [544.29, -235.94];

test("off by default; switched on it draws, switched off the picture is as before", async ({ page }) => {
  test.setTimeout(600_000);
  const errors = await open(page, `clock=manual&view=${KEARNY_BUSH[0] + 10},40,${KEARNY_BUSH[1] + 40},${KEARNY_BUSH[0]},0,${KEARNY_BUSH[1]}`);
  const r = await page.evaluate(async () => {
    const w = window.__world;
    w.advance(0.1); await w.settle(); w.advance(0.1);
    const before = w.picture(0.9);
    await w.setLayer("signs", true); await w.settle();
    const on = w.picture(0.9);
    await w.setLayer("signs", false); await w.settle();
    const after = w.picture(0.9);
    return { listed: w.switches().includes("signs"), drew: on !== before, back: after === before };
  });
  expect(r).toEqual({ listed: true, drew: true, back: true });
  expect(errors).toEqual([]);
});

test("at Kearny and Bush: the posts, the names with their hundred blocks, the ONE WAY signs", async ({ page }) => {
  test.setTimeout(600_000);
  const errors = await open(page, `clock=manual&on=signs&view=${KEARNY_BUSH[0] + 10},40,${KEARNY_BUSH[1] + 40},${KEARNY_BUSH[0]},0,${KEARNY_BUSH[1]}`);
  const r = await page.evaluate(async ([x, z]) => {
    const w = window.__world;
    w.advance(0.1); await w.settle(); w.advance(0.1);
    const j = w.act("signs", "near", x, z, 10)[0];
    const a = w.picture(0.9);
    await w.setLayer("signs", false); await w.settle();
    const off = w.picture(0.9);
    await w.setLayer("signs", true); await w.settle();
    const b = w.picture(0.9);
    return { j, atlas: w.state().counts.signs.atlas, sameAgain: a === b, differs: a !== off };
  }, KEARNY_BUSH);
  expect(r.j.streets.map(s => s.name).sort()).toEqual(["BUSH ST", "KEARNY ST"]);
  expect(r.j.posts.length).toBeGreaterThanOrEqual(3);
  for (const p of r.j.posts) {
    for (const b of p.blades) {
      const ends = { [b.runs]: b.plus, [{ north: "south", south: "north", east: "west", west: "east" }[b.runs]]: b.minus };
      if (b.name === "KEARNY ST") expect([ends.north, ends.south]).toEqual([300, 200]);
      else expect([ends.east, ends.west]).toEqual([300, 400]);
    }
  }
  const signs = r.j.posts.flatMap(p => p.signs);
  expect(signs.filter(s => s.kind === "one way").length).toBeGreaterThanOrEqual(3);
  expect(signs.filter(s => s.kind.startsWith("no "))).toEqual([]);
  expect(r.differs).toBe(true);
  expect(r.sameAgain).toBe(true);
  expect(r.atlas.mipmaps).toBe(false);
  expect(errors).toEqual([]);
});

//the speed limit signs (MUTCD R2-1): on 3rd Street going north-west past Harrison Street (one way, 35 mph
// in the network), a sign for the drivers coming up, on their right, saying the link's limit; drawn, and the
// picture without the layer is without it
const THIRD_HARRISON = [1129.74, 674.86], THIRD_WAY = [-0.7046, -0.7096]; // (link 99's start and its way)
test("on 3rd Street past Harrison: a SPEED LIMIT 35 on the right, facing the drivers coming up", async ({ page }) => {
  test.setTimeout(600_000);
  const [x, z] = THIRD_HARRISON;
  const errors = await open(page, `clock=manual&on=signs&view=${x + 40},16,${z + 40},${x},8,${z}`);
  const r = await page.evaluate(async ([x, z]) => {
    const w = window.__world;
    w.advance(0.1); await w.settle(); w.advance(0.1);
    const near = w.act("signs", "limits", x, z, 70);
    const drawn = w.state().counts.signs.drawn.limits;
    const a = w.picture(0.9);
    await w.setLayer("signs", false); await w.settle();
    const off = w.picture(0.9);
    return { near, drawn, differs: a !== off };
  }, THIRD_HARRISON);
  const s = r.near.find(q => q.link === 99);
  expect(s).toBeTruthy();
  expect(s.mph).toBe(35);
  expect(s.says).toBe("SPEED LIMIT 35");
  expect(s.n[0] * THIRD_WAY[0] + s.n[1] * THIRD_WAY[1]).toBeLessThan(-0.9); // (facing back down the street)
  const right = [-THIRD_WAY[1], THIRD_WAY[0]];
  expect((s.x - x) * right[0] + (s.z - z) * right[1]).toBeGreaterThan(5); // (on the right, behind the kerb)
  expect((s.x - x) * THIRD_WAY[0] + (s.z - z) * THIRD_WAY[1]).toBeGreaterThan(10); // (past the junction)
  expect(r.drawn).toBeGreaterThan(0);
  expect(r.differs).toBe(true);
  expect(errors).toEqual([]);
});
