// The real Midtown's road signs (real-signs): at every junction of named streets, the street names as New York writes
// them, ONE WAY where a street is one way, no-turn signs where the network forbids a turn. Checked on the page: drawn
// near the camera in a few instanced draws, the new posts stand in the walker's way, the card names a blade, and
// ?off=real-signs takes every sign and post away (what a replay of a record made before the signs asks for).
import { test, expect } from "@playwright/test";
import { BUILT, STAGE, INDEX, openReal } from "./real-helpers.js";

test.skip(!BUILT || STAGE < 5 || !INDEX?.network, "the real Midtown's street things and road network are not built");

// a corner with both names: E 44th Street at Madison Avenue (a walk once went wrong there)
async function corner(page, a = "E 44 St", b = "Madison Av") {
  return page.evaluate(([a, b]) => window.__world.act("real-signs", "list").filter(p => p.blades.includes(a) && p.blades.includes(b)), [a, b]);
}

test("every junction of named streets is signed, drawn near the camera in four instanced draws", async ({ page }) => {
  const state = await openReal(page, "clock=manual");
  const posts = await corner(page);
  expect(posts.length).toBe(4);
  const p = posts.find(q => !q.onPole) || posts[0];
  const r = await page.evaluate(p => {
    const w = window.__world;
    w.view([p.x + 12, p.y + 2, p.z + 12], [p.x, p.y + 3, p.z]);
    w.advance(0.2);
    const d = w.draws();
    return { report: w.state().counts["real-signs"], drawn: d.layers["real-signs"] };
  }, p);
  expect(r.report.counts.corners).toBeGreaterThan(450);
  // (two blades a planned corner; a post placed by hand, signplan.js ADDED, carries its own)
  expect(r.report.counts.blades).toBe((r.report.counts.corners - r.report.counts.added) * 2 + r.report.counts.added_blades);
  expect(r.report.counts.one_way).toBeGreaterThan(300);
  expect(r.report.drawn["real-signs:faces"]).toBeGreaterThan(8);
  expect(r.drawn).toBeLessThanOrEqual(4);
  expect((await state()).failed["real-signs"]).toBeUndefined();
});

test("a new post stands in the walker's way; with ?off=real-signs it is gone", async ({ page }) => {
  await openReal(page, "clock=manual");
  const p = (await page.evaluate(() => window.__world.act("real-signs", "list").filter(p => !p.onPole)))[0];
  const on = await page.evaluate(p => { window.__world.advance(0.1); return window.__world.act("real-walk", "kind", p.x, p.z); }, p);
  expect(on).toBe("blocked");
  await openReal(page, "clock=manual&off=real-signs");
  const off = await page.evaluate(p => {
    const w = window.__world;
    w.advance(0.1);
    w.view([p.x + 12, w.act("real-walk", "height", p.x, p.z) + 2, p.z + 12], [p.x, w.act("real-walk", "height", p.x, p.z) + 3, p.z]);
    return { kind: w.act("real-walk", "kind", p.x, p.z), on: w.state().layers["real-signs"], drawn: w.draws().layers["real-signs"] || 0 };
  }, p);
  expect(off.on).toBe(false);
  expect(off.drawn).toBe(0);
  expect(off.kind).not.toBe("blocked");
});

test("the card names the street on the blade under the mouse", async ({ page }) => {
  await openReal(page, "clock=manual");
  // a new post (its blades cross on its top, over the post itself)
  const p = (await corner(page, "Lexington Av", "E 45 St")).find(q => !q.onPole) ||
    (await page.evaluate(() => window.__world.act("real-signs", "list").find(q => !q.onPole)));
  const rec = await page.evaluate(p => {
    const w = window.__world;
    // the upper blade (Y.post or Y.pole), seen square from 3 m along its normal
    const blades = w.act("real-signs", "near", p.x, p.z, 0.5)[0];
    const y = p.y + 3.37;
    for (const [dx, dz] of [[3, 0], [0, 3], [-3, 0], [0, -3], [2.1, 2.1], [-2.1, 2.1], [2.1, -2.1], [-2.1, -2.1]]) {
      w.view([p.x + dx, y, p.z + dz], [p.x, y, p.z]);
      w.advance(0.1);
      w.picture(0.9);
      const r = w.inspect(640, 360);
      if (/street name sign/.test(r?.what || "")) return { r, blades };
    }
    return { r: null, blades };
  }, p);
  expect(rec.r?.what).toMatch(new RegExp(`street name sign: (${rec.blades.blades.join("|")})`));
  expect(rec.r?.licence).toContain("original");
});
