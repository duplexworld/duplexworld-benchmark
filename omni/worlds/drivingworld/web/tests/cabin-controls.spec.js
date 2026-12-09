//C11 (stage 2; the maintainers: "look out for so many controls that cars usually
// have, even the tactile buttons as well"): every one of the cabin's controls (src/car/controls.js CONTROLS, drawn by
// src/car/cabin.js) clicked with the mouse where it is drawn, as the driver's eye sees it, gives the same state as the
// driver's command for it (and, where it has one, its key, and its tool where the assistant has one); each one used
// changes what is drawn (a control lit, the glass moving, a mirror folding, a lid opening, the screen); the fuel cover,
// the cap and the nozzle drawn in their order on the body; and the cabin's picture still under 2 s.
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

test.describe.configure({ mode: "serial" });

async function startCar(page) {
  return page.evaluate(async () => {
    const w = window.__world;
    const xz = w.index().spots.find(s => s.id === "oakland").xz;
    w.view([xz[0] - 80, 120, xz[1] + 100], [xz[0], 0, xz[1]]); w.advance(0.1); await w.settle();
    const r = await w.act("car", "start", { x: xz[0], z: xz[1] });
    w.advance(4); await w.settle();
    // (standing, parked, the engine on: so the seat, the bonnet and the fuel filler's steps may be used)
    w.act("car", "command", "stop", {});
    for (let k = 0; k < 40 && w.act("car", "state").car.speedMph > 0.05; k++) w.advance(0.5);
    w.act("car", "command", "shift", { gear: "P" }); w.advance(1);
    w.act("car", "view", "cabin"); w.advance(0.1); await w.settle();
    return r;
  });
}
const stateOf = page => page.evaluate(() => { const w = window.__world, s = w.act("car", "state");
  return JSON.stringify({ ctl: w.act("car", "controlState"), systems: { ...s.systems, cabin: undefined, weather: undefined, wiperAngle: undefined, flash: undefined } }); });
const drawnOf = page => page.evaluate(() => window.__world.act("car", "controlsDrawn"));

// each control the cabin draws (the steps outside the car are the body's, tested below), in one order on every page
const cabinIds = page => page.evaluate(() => window.__world.act("car", "controls").filter(c => c.place !== "body").map(c => ({ id: c.id, key: c.key, who: c.who })));

async function useAll(page, how, only = () => true) {
  const ids = (await cabinIds(page)).filter(only), out = [];
  for (const c of ids) {
    let used = true;
    if (how === "mouse") {
      // (from the driver's eye, turned to look at it: a control on the door or the seat's side is a glance away)
      const at = await page.evaluate(async id => { const w = window.__world, E = w.act("car", "controlEye", id), p = w.act("car", "controlPose", id);
        w.act("car", "view", "free", { eye: E, at: p, fov: 40, inside: true }); return w.act("car", "controlPoint", id); }, c.id); // (no world time: the two pages step alike)
      expect(at, `${c.id} in sight and clickable (the ray met ${await page.evaluate(() => window.__world.act("car", "controlBlocked"))})`).not.toBeNull();
      await page.mouse.click(at.x, at.y);
    } else if (how === "key") {
      if (!c.key) used = false; else await page.keyboard.press(c.key);
    } else await page.evaluate(id => window.__world.act("car", "command", "press", { control: id }), c.id);
    await page.evaluate(() => window.__world.advance(0.5));
    out.push([c.id, used ? await stateOf(page) : null]);
  }
  return out;
}

test("every cabin control clicked where it is drawn gives the same state as the driver's command for it", async ({ browser }) => {
  test.setTimeout(1_500_000);
  const runs = {};
  for (const how of ["mouse", "command"]) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
    await open(page, "clock=manual&seed=21&off=crowd");
    expect((await startCar(page)).ok).toBe(true);
    runs[how] = await useAll(page, how);
    await page.close();
  }
  console.log(`${runs.mouse.length} cabin controls, each clicked and commanded`);
  expect(runs.mouse.length).toBeGreaterThanOrEqual(73);
  for (let i = 0; i < runs.mouse.length; i++) expect(runs.mouse[i][1], `after ${runs.mouse[i][0]}`).toBe(runs.command[i][1]);
});

test("each control with a key: the key gives the same state as the driver's command (B, C, G, H, I, L, N, O, T, X, Y, Z)", async ({ browser }) => {
  test.setTimeout(900_000);
  const runs = {};
  for (const how of ["key", "command"]) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
    await open(page, "clock=manual&seed=22&off=crowd");
    expect((await startCar(page)).ok).toBe(true);
    runs[how] = await useAll(page, how, c => !!c.key);
    await page.close();
  }
  console.log(`${runs.key.length} controls with a key: ${runs.key.map(r => r[0]).join(", ")}`);
  expect(runs.key.length).toBeGreaterThanOrEqual(10);
  for (let i = 0; i < runs.key.length; i++) expect(runs.key[i][1], `after ${runs.key[i][0]}`).toBe(runs.command[i][1]);
  // (each key changed the state: no two states after one another the same; but the horn, which only sounds, and cruise
  // control's SET, refused here as it holds 20 mph or more and the car stands)
  for (let i = 1; i < runs.key.length; i++) if (!["horn", "cruise-set"].includes(runs.key[i][0])) expect(runs.key[i][1], `${runs.key[i][0]} changed something`).not.toBe(runs.key[i - 1][1]);
});

test("each cabin control used changes what is drawn; the assistant's tool for one gives the same as its click", async ({ page }) => {
  test.setTimeout(900_000);
  await open(page, "clock=manual&seed=23&off=crowd");
  expect((await startCar(page)).ok).toBe(true);
  const ids = await cabinIds(page), silent = [];
  for (const c of ids) {
    const before = JSON.stringify(await drawnOf(page));
    const r = await page.evaluate(id => window.__world.act("car", "command", "press", { control: id }), c.id);
    await page.evaluate(() => window.__world.advance(1.0));
    const after = JSON.stringify(await drawnOf(page));
    // (momentary ones: the horn sounds, the flash flashes, the call and SOS buttons say there are no calls)
    if (r.ok && after === before && !["horn", "flash", "wheel-call", "sos", "wheel-ok"].includes(c.id)) silent.push(c.id);
  }
  expect(silent, "controls used that changed nothing drawn").toEqual([]);
  // (a tool and a click: the sunroof and the mirrors' fold)
  for (const [id, tool, args] of [["sunroof", "set_sunroof", { open_percent: 0 }], ["mirror-fold", "set_mirrors", { folded: false }]]) {
    await page.evaluate(([t, a]) => window.__world.act("car", "tool", t, a), [tool, args]); await page.evaluate(() => window.__world.advance(8));
    // (what each draws: the controls' faces and the mirrors' fold; the screen's clock and the wipers move on their own)
    const part = d => JSON.stringify({ controls: d.controls, mirrors: d.mirrors });
    const viaTool = part(await drawnOf(page));
    await page.evaluate(id => window.__world.act("car", "control", id), id); await page.evaluate(() => window.__world.advance(8));
    await page.evaluate(id => window.__world.act("car", "control", id), id); await page.evaluate(() => window.__world.advance(8));
    expect(part(await drawnOf(page)), `${id}: there and back by its control is where its tool put it`).toBe(viaTool);
  }
});

test("the fuel filler drawn step by step on the body: the cover, the cap on its tether, the nozzle; refused out of order", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=24&off=crowd");
  expect((await startCar(page)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, seen = [], step = s => { const out = w.act("car", "command", "refuel", { step: s }); w.advance(0.3); return { s, ok: out.ok, note: out.note, drawn: w.act("car", "controlsDrawn").fuel }; };
    seen.push({ s: "start", drawn: w.act("car", "controlsDrawn").fuel });
    seen.push(step("cap_off"));            // refused: the cover is shut
    seen.push(step("flap_open"));
    seen.push(step("cap_off"));
    seen.push(step("nozzle_in"));          // refused: no pump here, at Oakland's Broadway
    seen.push(step("cap_on"));
    seen.push(step("flap_shut"));
    return seen;
  });
  const [start, early, open1, capOff, noPump, capOn, shut] = r;
  expect(early.ok).toBe(false); expect(early.drawn).toEqual(start.drawn);
  expect(open1.ok).toBe(true); expect(open1.drawn[0]).not.toBe(start.drawn[0]);
  expect(capOff.ok).toBe(true); expect(capOff.drawn[1]).not.toBe(open1.drawn[1]);
  expect(noPump.ok).toBe(false); expect(noPump.note).toMatch(/no pump/); expect(noPump.drawn[2]).toBe(false);
  expect(capOn.ok).toBe(true); expect(capOn.drawn[1]).toBe(start.drawn[1]);
  expect(shut.ok).toBe(true); expect(shut.drawn).toEqual(start.drawn);
  const t = await page.evaluate(() => { const w = window.__world; w.act("car", "view", "cabin"); w.advance(0.05); w.picture(0.9);
    const ts = []; for (let i = 0; i < 3; i++) { const t0 = performance.now(); w.picture(0.9); ts.push(performance.now() - t0); } return ts.sort((a, b) => a - b)[1]; });
  console.log(`a cabin picture in ${Math.round(t)} ms`);
  expect(t).toBeLessThan(2000);
});
