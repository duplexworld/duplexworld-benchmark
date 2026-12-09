//C11 follow-on, the freeway overhead guide signs layer (src/real/layers/freeway_signs.js) on a page whose
// index has them (the whole-map page; a chunk only when its task asks): drawn, switched off the picture is as before,
// and the US 101 exit 433C sign (Civic Center, 9th St) says what OpenStreetMap's ramp says.
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

const EXIT_433C = [335.73, 2218.75], WAY = [-0.7212, -0.6927]; // (the exit direction sign, the way the drivers come)

test("over US 101 at exit 433C: the sign says what the ramp's tags say; off, the picture is as before", async ({ page }) => {
  test.setTimeout(600_000);
  const [x, z] = EXIT_433C;
  const eye = [x - WAY[0] * 70, 30, z - WAY[1] * 70];
  const errors = await open(page, `clock=manual&view=${eye.join(",")},${x},25,${z}`);
  const r = await page.evaluate(async ([x, z]) => {
    const w = window.__world;
    w.advance(0.1); await w.settle(); await w.act("freeway-signs", "settle"); w.advance(0.1);
    const near = w.act("freeway-signs", "near", x, z, 5);
    const on = w.picture(0.9);
    await w.setLayer("freeway-signs", false); await w.settle();
    const off = w.picture(0.9);
    await w.setLayer("freeway-signs", true); await w.settle(); await w.act("freeway-signs", "settle");
    const again = w.picture(0.9);
    return { listed: w.switches().includes("freeway-signs"), near, drew: on !== off, same: on === again, report: w.state().layers?.["freeway-signs"] ?? null };
  }, EXIT_433C);
  expect(r.listed).toBe(true);
  expect(r.near.length).toBe(1);
  const p = r.near[0].panels[0];
  expect(p.exit).toBe("433C");
  expect(p.lines).toEqual(["Civic Center", "9th St"]);
  expect(p.arrow).toBe("diag-right");
  expect(r.drew).toBe(true);
  expect(r.same).toBe(true);
  expect(errors).toEqual([]);
});
