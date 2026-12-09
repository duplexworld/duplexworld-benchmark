//(characters) Pedestrian world's people: one consistent set of realistic figures for the crowd, the still
// people and the walker; nobody inside anybody, nobody in the walker's face, nobody drawn with a dither, and every
// height inside 1.55 to 1.90 m. Checked through test mode, against numbers stated in the change .
import { test, expect } from "@playwright/test";
import { BUILT, INDEX, openReal } from "./real-helpers.js";

test.skip(!BUILT || !INDEX?.walknet, "the real Midtown's walk network is not built");

test("one set of people, apart from each other and out of the walker's face, none dithered", async ({ page }) => {
  test.setTimeout(240_000);
  await openReal(page, "clock=manual&seed=1&people=300");
  const r = await page.evaluate(() => {
    const w = window.__world;
    // (he starts at the map's start, the Madison Ave and E 44th St corner, where people wait for the walk)
    let minPair = Infinity, nearEye = Infinity, dithered = 0, frames = 0;
    for (let k = 0; k < 120; k++) {
      w.advance(0.25, 0.25 / 4);
      const m = w.act("real-crowd", "measure", 30);
      frames++;
      dithered += m.dithered;
      const ppl = m.people, me = w.act(w.roles.walker, "where");   // (his eyes stand over him)
      for (let i = 0; i < ppl.length; i++) {
        nearEye = Math.min(nearEye, Math.hypot(ppl[i][1] - me.x, ppl[i][2] - me.z));
        for (let j = i + 1; j < ppl.length; j++) {
          if (Math.abs(ppl[i][1] - ppl[j][1]) > 1 || Math.abs(ppl[i][2] - ppl[j][2]) > 1) continue;
          minPair = Math.min(minPair, Math.hypot(ppl[i][1] - ppl[j][1], ppl[i][2] - ppl[j][2]));
        }
      }
    }
    const s = w.state().counts["real-crowd"];
    const heights = w.act("real-crowd", "sample").map(p => p.height);
    const figures = new Set(w.act("real-crowd", "sample").map(p => p.figure));
    return { minPair, nearEye, dithered, frames, kinds: s.figures, heights: [Math.min(...heights), Math.max(...heights)],
      used: figures.size, waiting: s.states?.wait || 0 };
  });
  expect(r.kinds.length).toBeGreaterThanOrEqual(10);          // a dozen people from one set (MakeHuman, CC0)
  expect(r.kinds.every(k => /^[mf]_/.test(k))).toBe(true);
  expect(r.used).toBeGreaterThanOrEqual(8);                    // the crowd uses most of them
  expect(r.minPair).toBeGreaterThanOrEqual(0.45);              // nobody inside anybody
  expect(r.nearEye).toBeGreaterThanOrEqual(0.5);               // nobody within 0.5 m of his eyes
  expect(r.dithered).toBe(0);                                  // no dithered figure, ever
  expect(r.heights[0]).toBeGreaterThanOrEqual(1.55);
  expect(r.heights[1]).toBeLessThanOrEqual(1.9);
});

test("the walker is drawn as one of the people from outside, and not at all from his own eyes", async ({ page }) => {
  await openReal(page, "clock=manual&seed=1");
  const mode = async m => {
    await page.getByTestId(`camera-${m}`).click();
    return page.evaluate(() => { const w = window.__world; w.advance(3); const c = w.state().counts["real-crowd"]; return { mode: w.state().camera.mode, drawn: c.walkerDrawn, own: c.walkerModelShown }; });
  };
  const follow = await mode("follow");
  expect(follow).toEqual({ mode: "follow", drawn: true, own: false });
  const first = await mode("first");
  expect(first).toEqual({ mode: "first", drawn: false, own: false });
});
