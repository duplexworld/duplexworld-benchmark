// Copied from NYC World, commit 7b443fa (tag N12-tilt-keys), web/tests/seam1/controls.spec.js, the test "in Overview
// R rolls the view up over the top to the far side, F rolls it back"; adapted: California's page and a view over
// San Francisco on the manual clock (its own helpers here: heading and turned as NYC World's test file defines them).
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

const advance = (page, seconds) => page.evaluate(s => window.__world.advance(s), seconds);
const state = page => page.evaluate(() => window.__world.state());
// the compass heading the camera looks along, degrees
const heading = s => (Math.atan2(s.camera.direction[0], -s.camera.direction[2]) * 180 / Math.PI + 360) % 360;
const turned = (a, b) => ((b - a + 540) % 360) - 180;

// Ticket N12: R and F roll the view along an arc over what it looks at, like a rainbow. Held from a side view
// looking north, R climbs to overhead and comes down on the far side looking south (the world upright), F rolls
// back; the distance never changes. The view starts 300 m south of its target and about 60 m up.
test("in Overview R rolls the view up over the top to the far side, F rolls it back", async ({ page }) => {
  test.slow();
  await open(page, "clock=manual"); // only advance moves the world, so a held key moves it exactly so far
  await page.evaluate(() => {
    const w = window.__world, g = w.act("ground", "height", 400, 0) ?? 0;
    w.view([400, g + 60, 300], [400, g + 1, 0]);
    w.advance(0.5);
  });
  const hold = async (key, seconds) => { await page.keyboard.down(key); await advance(page, seconds); await page.keyboard.up(key); await advance(page, 0.2); };
  const s0 = await state(page);
  const steep = s => -s.camera.direction[1]; // 1 looking straight down
  const side = s => Math.sign(s.camera.eye[2] - s.camera.target[2]); // +1 south of the target

  await hold("r", 0.5);
  const s1 = await state(page);
  expect(steep(s1)).toBeGreaterThan(steep(s0) + 0.2); // climbed
  expect(Math.abs(turned(heading(s0), heading(s1)))).toBeLessThan(0.5);
  expect(side(s1)).toBe(1);

  await hold("r", 2);
  const s2 = await state(page); // past the top, coming down the far side
  expect(side(s2)).toBe(-1);
  expect(Math.abs(Math.abs(turned(heading(s0), heading(s2))) - 180)).toBeLessThan(2); // looking back south
  expect(steep(s2)).toBeLessThan(0.97);
  expect(s2.camera.distance).toBeCloseTo(s0.camera.distance, 0);

  await hold("f", 2.5);
  const s3 = await state(page); // back over the top to where it began
  expect(side(s3)).toBe(1);
  expect(Math.abs(turned(heading(s0), heading(s3)))).toBeLessThan(2);
  expect(Math.abs(steep(s3) - steep(s0))).toBeLessThan(0.05);

  // after any other move the arc starts afresh: R climbs first
  await hold("r", 2.5);
  await hold("q", 0.3);
  const s4 = await state(page);
  await hold("r", 0.3);
  expect(steep(await state(page))).toBeGreaterThan(steep(s4) + 0.05);
});
