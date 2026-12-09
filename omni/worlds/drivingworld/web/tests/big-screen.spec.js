// C10 : the whole windscreen in the cabin's picture (its four corners and both A
// pillars), the big screen wholly in view at its researched size; every control on the screen clicked with the mouse
// in the cabin gives the same state as its tool called by the assistant; each tool changes the drawn screen; the
// three mirrors each show the road behind; and the pictures under 2 s in the car's three views.
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

test.describe.configure({ mode: "serial" });

async function startCar(page, spot, gather = 6) {
  return page.evaluate(async ([spot, gather]) => {
    const w = window.__world;
    const xz = w.index().spots.find(s => s.id === spot).xz;
    w.view([xz[0] - 80, 120, xz[1] + 100], [xz[0], 0, xz[1]]); w.advance(0.1); await w.settle();
    const r = await w.act("car", "start", { x: xz[0], z: xz[1] });
    w.advance(gather); await w.settle();
    w.act("car", "message", "Sam", "Are you nearly there?", 0); w.advance(0.5);
    w.act("car", "view", "cabin"); w.advance(0.1); await w.settle(); w.picture(0.5);
    return r;
  }, [spot, gather]);
}

test("the whole windscreen and both A pillars in the cabin's picture; the screen wholly in view, a wide 24 inches", async ({ page }) => {
  test.setTimeout(400_000);
  await open(page, "clock=manual&seed=11&off=crowd");
  expect((await startCar(page, "oakland")).ok).toBe(true);
  const v = await page.evaluate(() => window.__world.act("car", "inView"));
  console.log(JSON.stringify(v));
  for (const [k, c] of Object.entries(v.windscreen)) expect(c.inside, k).toBe(true);
  expect(v.aPillars).toEqual([1, 1]);
  expect(v.screen.inside && v.screen.unhidden).toBe(true);
  //C11 ("build them properly without all the cut off with the car body"): the rear-view mirror and
  // both side mirrors, each glass's corners and middle inside the picture and hidden by nothing of the car
  for (const [k, m] of [["rear-view", v.rearViewMirror], ["left", v.sideMirrors[0]], ["right", v.sideMirrors[1]]]) expect(m, `the ${k} mirror`).toEqual({ inside: true, unhidden: true });
  //(the "make it wide rectangle": 21 to 9, 0.56 by 0.24 m, 24 inches, between the landscape screens
  // and the 34 inch one of docs/research/car.md section 14; its middle within NHTSA's 30 degrees)
  expect(v.screenSize).toEqual({ w: 0.56, h: 0.24 });
  expect(v.screenSize.w / v.screenSize.h).toBeGreaterThan(16 / 9);
  expect(Math.hypot(v.screenSize.w, v.screenSize.h) / 0.0254).toBeCloseTo(24, 0);
  expect(v.screenDownDeg).toBeLessThan(30);
});

// the controls of every panel, pressed in turn: by a mouse click on the screen as the cabin's picture shows it, or by
// the assistant's call of the same tool; the two pages' states after each press must be the same
async function pressAll(page, byMouse) {
  const panels = ["map", "nav", "climate", "lights", "wipers", "locks", "media", "messages", "car", "settings"];
  const states = [];
  for (const panel of panels) {
    await page.evaluate(async p => { await window.__world.act("car", "tool", "show_screen", { panel: p }); }, panel);
    // (each panel's own controls, its close button last, so the panel stays open for the others)
    const ids = await page.evaluate(p => window.__world.act("car", "screenControls").filter(c => c.panel === p && c.rect[2] > 0).map(c => c.id), panel);
    ids.sort((a, b) => (a === "close") - (b === "close"));
    for (const id of ids) await press(id);
  }
  async function press(id) {
    const c = await page.evaluate(id => window.__world.act("car", "screenControls").find(q => q.id === id), id);
    if (!c) return; // (a control gone when another changed the panel)
    if (byMouse) {
      const at = await page.evaluate(([x, y]) => window.__world.act("car", "screenPoint", x, y), [c.rect[0] + c.rect[2] / 2, c.rect[1] + c.rect[3] / 2]);
      expect(at, id).not.toBeNull();
      await page.mouse.click(at.x, at.y);
    } else {
      await page.evaluate(([t, a]) => window.__world.act("car", "tool", t, a), [c.tool, c.args]);
    }
    // (the state as the controls show it, without the clock's own drift: no step of world time between presses)
    states.push([id, await page.evaluate(() => { const s = window.__world.act("car", "state"); const y = s.systems;
      return JSON.stringify({ climate: y.climate, lights: y.lights, wipers: y.wipers, windows: y.windows, locks: y.locks, media: y.media, mirrors: y.mirrors, display: y.display,
        screen: { panel: y.screen.panel, replies: Object.keys(y.screen.replies).sort() }, messages: y.messages.length, nav: s.nav?.destination ?? null, route: s.nav?.route ?? null }); })]);
  }
  // C11: then the strip's and the bar's own controls (on the map), every one: a panel's tile pressed twice, open then shut
  await page.evaluate(async () => { await window.__world.act("car", "tool", "show_screen", { panel: "map" }); });
  const own = await page.evaluate(() => window.__world.act("car", "screenControls").filter(c => c.panel === null).map(c => c.id));
  for (const id of own) for (let k = 0; k < (id.startsWith("tile-") ? 2 : 1); k++) await press(id);
  return states;
}

test("a mouse click on every control in the cabin gives the same state as the assistant's call of its tool", async ({ browser }) => {
  test.setTimeout(900_000);
  const runs = [];
  for (const byMouse of [true, false]) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
    await open(page, "clock=manual&seed=12&off=crowd");
    expect((await startCar(page, "oakland")).ok).toBe(true);
    runs.push(await pressAll(page, byMouse));
    await page.close();
  }
  const [mouse, tools] = runs;
  console.log(`${mouse.length} presses by the mouse, ${tools.length} by the tools`);
  // (C11: every control the screen offers pressed by the mouse at least once, the strip's and the bar's too)
  const pressed = new Set(mouse.map(s => s[0]));
  console.log(`${pressed.size} controls pressed`);
  expect(pressed.size).toBeGreaterThanOrEqual(104);
  expect(mouse.length).toBeGreaterThan(60);
  expect(mouse.map(s => s[0])).toEqual(tools.map(s => s[0]));
  for (let i = 0; i < mouse.length; i++) expect(mouse[i][1], `after ${mouse[i][0]}`).toBe(tools[i][1]);
  // (and the clicks did something: the state at the end is not the state at the start)
  expect(mouse.at(-1)[1]).not.toBe(mouse[0][1]);
});

test("each of the assistant's tools changes the drawn screen; the hazard button pressed is the hazards' tool", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=13&off=crowd");
  expect((await startCar(page, "oakland")).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = [];
    // (C11: parked, so the boot and the fuel flap open)
    w.act("car", "command", "stop", {}); for (let k = 0; k < 40 && w.act("car", "state").car.speedMph > 0.05; k++) w.advance(0.5);
    w.act("car", "command", "shift", { gear: "P" }); w.advance(0.5);
    const all = [0, 0, 1792, 768];
    for (const [name, args, panel] of [["set_destination", { query: "Jack London Square" }, "map"], ["choose_route", { route: "shortest" }, "map"],
      ["get_route", {}, "nav"], ["search_place", { query: "Coit Tower" }, "nav"], ["search_along_route", { query: "park" }, "nav"], ["cancel_route", {}, "map"],
      ["set_climate", { temperature_c: 18, fan: 6, ac: true }, "climate"], ["set_defrost", { front: true, rear: true }, "climate"], ["set_seat_heating", { seat: "driver", level: 3 }, "climate"],
      ["set_steering_wheel_heat", { on: true }, "climate"], ["set_wipers", { mode: "high" }, "wipers"], ["wash_windscreen", {}, "wipers"], ["set_headlights", { mode: "on" }, "lights"],
      ["set_fog_lights", { on: true }, "lights"], ["set_hazards", { on: true }, "lights"], ["set_cabin_light", { light: "dome", on: true }, "lights"], ["set_window", { window: "driver", open_percent: 50 }, "locks"],
      ["set_door_locks", { locked: false }, "locks"], ["set_mirrors", { folded: true }, "locks"], ["list_music", {}, "media"], ["play_music", { station: "Electro" }, "media"],
      ["next_track", {}, "media"], ["previous_track", {}, "media"], ["set_media_mode", { shuffle: true, repeat: "all" }, "media"], ["set_volume", { level: 25 }, "media"], ["pause_music", {}, "media"],
      ["read_messages", {}, "messages"], ["send_message", { to: "Sam", text: "On my way" }, "messages"], ["get_car_state", {}, "car"], ["get_weather", {}, "car"],
      ["set_display", { units: "metric" }, "settings"], ["show_screen", { panel: "camera" }, "settings"],
      // C11's tools (the car standing for the boot and the fuel flap: stopped at the start, below)
      ["set_sunroof", { open_percent: 50 }, "car"], ["set_sun_blind", { open_percent: 50 }, "car"], ["open_fuel_flap", {}, "car"], ["set_boot", { open: true }, "car"], ["set_boot", { open: false }, "car"],
      ["set_seat_ventilation", { seat: "driver", level: 2 }, "climate"], ["set_ambient_light", { level: 6 }, "lights"]]) {
      await w.act("car", "tool", "show_screen", { panel });
      const before = w.act("car", "screenPixels", all);
      const res = await w.act("car", "tool", name, args);
      out.push({ name, ok: res.ok, changed: w.act("car", "screenPixels", all) !== before });
    }
    const h0 = w.act("car", "state").systems.lights.hazard;
    w.act("car", "view", "cabin"); w.advance(0.05);
    const hazardPoint = w.act("car", "hazardPoint");
    w.act("car", "pressHazard");
    return { list: out, tools: w.act("car", "toolNames"), hazardPoint, hazard: [h0, w.act("car", "state").systems.lights.hazard] };
  });
  for (const t of r.list) { expect(t.ok, t.name).toBe(true); expect(t.changed, `${t.name} changes the screen`).toBe(true); }
  expect([...new Set(r.list.map(t => t.name))].sort()).toEqual([...r.tools].sort());
  expect(r.hazard).toEqual([true, false]);
  expect(r.hazardPoint).not.toBeNull();
});

test("the three mirrors each show the road behind, and the dashcam's view carries them; the pictures under 2 s", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=14");
  expect((await startCar(page, "market-4th", 8)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = { times: {} };
    w.act("car", "command", "drive", { mph: 15 }); w.advance(3); await w.settle();
    for (const v of ["cabin", "chase", "dashcam"]) {
      w.act("car", "view", v); w.advance(0.05); await w.settle(); w.picture(0.9);
      const ts = []; for (let i = 0; i < 3; i++) { const t0 = performance.now(); w.picture(0.9); ts.push(performance.now() - t0); }
      out.times[v] = Math.round(ts.sort((a, b) => a - b)[1]);
      if (v === "dashcam") out.dash = w.act("car", "mirrorPictures");
      if (v === "cabin") out.cabin = w.act("car", "mirrorPictures");
    }
    out.meshes = w.act("car", "meshes");
    return out;
  });
  console.log(JSON.stringify(r.times), JSON.stringify(r.cabin));
  for (const m of [...r.cabin, ...r.dash]) expect(m.std).toBeGreaterThan(6);
  // (each mirror its own picture: the three differ)
  expect(new Set(r.cabin.map(m => m.hash)).size).toBe(3);
  for (const ms of Object.values(r.times)) expect(ms).toBeLessThan(2000);
});


test("by hand: the hazard button clicked in the cabin and the car's keys go through the same tools; the far view back out of the car", async ({ page }) => {
  test.setTimeout(400_000);
  await open(page, "clock=manual&seed=15&off=crowd");
  expect((await startCar(page, "oakland")).ok).toBe(true);
  // (the page's own help hidden, the map's credit still there, in the car's views)
  await expect(page.getByTestId("credits")).toBeVisible();
  await expect(page.getByTestId("title")).toBeHidden();
  const st = () => page.evaluate(() => { const s = window.__world.act("car", "state").systems; return { hazard: s.lights.hazard, playing: s.media.playing, track: s.media.track, volume: s.media.volume }; });
  const at = await page.evaluate(() => window.__world.act("car", "hazardPoint"));
  const a = await st();
  await page.mouse.click(at.x, at.y);
  expect((await st()).hazard).toBe(!a.hazard);
  for (const [key, check] of [["z", s => s.hazard === a.hazard], ["j", s => s.playing], ["k", s => s.track !== a.track], ["u", s => s.track === a.track],
    ["]", s => s.volume === a.volume + 2], ["[", s => s.volume === a.volume]]) {
    await page.keyboard.press(key);
    const s = await st();
    expect(check(s), `${key}: ${JSON.stringify(s)}`).toBe(true);
  }
  const r = await page.evaluate(() => {
    const w = window.__world;
    w.advance(0.05); const inCar = w.act("car", "drawn_radius");
    w.act("car", "view", "off"); w.advance(0.05);
    return { inCar, out: w.act("car", "drawn_radius") };
  });
  expect(r.inCar).toEqual({ radius: 800, far: false });
  expect(r.out).toEqual({ radius: null, far: true });
});

test("the route drawn as wide as its lanes, and the lane guidance before a turn", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=16&off=crowd");
  expect((await startCar(page, "oakland")).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world;
    await w.act("car", "tool", "set_destination", { query: "Jack London Square" });
    w.act("car", "command", "drive", { mph: 20 });
    let guided = null;
    for (let i = 0; i < 300 && !guided; i++) { w.advance(0.5); const l = w.act("car", "laneLevel"); if (l.guidance) guided = l; }
    return { first: w.act("car", "laneLevel"), guided };
  });
  console.log(JSON.stringify(r.guided?.guidance));
  expect(r.first.ribbon.length).toBeGreaterThan(0);
  for (const b of r.first.ribbon) expect(b.widthM).toBeGreaterThanOrEqual(3.2);
  expect(r.guided).not.toBeNull();
  expect(r.guided.guidance.lanes.some(l => l.use)).toBe(true);
});

//C11 ("a media on and off on top of the view, so I can select if I need or not"): the viewer's own
// switch in the bar over the view hides and shows the car's screen and the dashcam's mirror pictures, is remembered in
// the browser, and changes nothing of the car's state nor any picture taken (Level 2's, a record's, a replay's)
test("the Media switch over the view hides and shows the screen and the dashcam's mirrors, and changes nothing else", async ({ page }) => {
  test.setTimeout(400_000);
  await open(page, "clock=manual&seed=15&off=crowd");
  expect((await startCar(page, "oakland")).ok).toBe(true);
  const look = () => page.evaluate(() => { const w = window.__world, s = w.act("car", "state");
    return { media: w.act("car", "mediaShown"), state: JSON.stringify({ car: s.car, systems: s.systems, nav: s.nav }), cabin: w.picture(0.9).length }; });
  await page.evaluate(() => { const w = window.__world; w.act("car", "view", "cabin"); w.advance(0.05); });
  const on = await look();
  expect(on.media).toEqual({ on: true, screen: true, dashcamMirrors: false });
  const button = page.getByTestId("car-media");
  await expect(button).toBeVisible();
  await expect(button).toHaveText("Media: on");
  await button.click();
  await expect(button).toHaveText("Media: off");
  const off = await look();
  expect(off.media).toEqual({ on: false, screen: false, dashcamMirrors: false });
  expect(off.state).toBe(on.state);
  // (a picture is the same, the switch whatever it says: the pictures of the two pages below compared byte for byte)
  const pics = await page.evaluate(() => { const w = window.__world, a = w.picture(0.9); w.act("car", "media", true); const b = w.picture(0.9); w.act("car", "media", false);
    w.act("car", "view", "dashcam"); w.advance(0.05); const dash = w.act("car", "mediaShown"); w.act("car", "view", "cabin"); w.advance(0.05);
    // (and Level 2's picture, the dashcam's with its mirrors, the same with the switch off as on)
    w.act("car", "view", "dashcam"); w.advance(0.05); const d0 = w.picture(0.9); w.act("car", "media", true); const d1 = w.picture(0.9); w.act("car", "media", false);
    w.act("car", "view", "cabin"); w.advance(0.05);
    return { same: a === b, dash, dashSame: d0 === d1 }; });
  expect(pics.same).toBe(true);
  expect(pics.dashSame).toBe(true);
  expect(pics.dash.dashcamMirrors).toBe(false);
  // (remembered in this browser: the page opened again starts with it off)
  await page.reload();
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  expect((await startCar(page, "oakland")).ok).toBe(true);
  await page.evaluate(() => { const w = window.__world; w.act("car", "view", "cabin"); w.advance(0.05); });
  expect((await look()).media.on).toBe(false);
  await page.getByTestId("car-media").click();
  expect((await look()).media).toEqual({ on: true, screen: true, dashcamMirrors: false });
});
