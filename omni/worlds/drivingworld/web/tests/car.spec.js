// C07, the car's page tests : the car driven by commands in the moving traffic, checked
// every quarter second from outside the engine (its body's rectangle against every other's, by their drawn heights;
// its front over a signalled stop line against the signal plan's clock; its speed against its link's posted limit);
// the cabin, its screens and the weather on its glass as the tools set them; a drive run and replayed byte for byte.
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

// start the car at a spot (or plan metres) with the life gathered round it first
async function startCar(page, at, gather = 20) {
  return page.evaluate(async ([at, gather]) => {
    const w = window.__world;
    const xz = typeof at === "string" ? w.index().spots.find(s => s.id === at).xz : at;
    w.view([xz[0] - 80, 120, xz[1] + 100], [xz[0], 0, xz[1]]); w.advance(0.1); await w.settle();
    const r = await w.act("car", "start", { x: xz[0], z: xz[1] });
    w.advance(gather); await w.settle();
    return r;
  }, [at, gather]);
}

// drive for `seconds`, a command now and then (`plan`: [time, command, args]), every quarter second looked at
async function watchCar(page, seconds, plan = []) {
  return page.evaluate(async ([seconds, plan]) => {
    const w = window.__world;
    const out = { looks: 0, overlaps: [], reds: [], over: [], metres: 0, streets: [], junctions: 0, maxSpeed: 0, said: [] };
    let prev = null, last = null;
    for (let t = 0; t < seconds; t += 0.25) {
      for (const [at, name, args] of plan) if (at >= t && at < t + 0.25) out.said.push([name, w.act("car", "command", name, args).ok]);
      w.advance(0.25);
      if (Math.round(t * 4) % 20 === 0) await w.settle();
      const now = w.act("signals", "now");
      const vs = w.act("traffic", "sample");
      const me = vs.find(v => v.ego);
      if (!me) { out.lost = true; break; }
      out.looks++;
      out.maxSpeed = Math.max(out.maxSpeed, me.speed);
      if (me.speed > me.limit + 0.01) out.over.push([me.link, me.speed, me.limit]);
      if (last) out.metres += Math.hypot(me.x - last.x, me.z - last.z);
      last = me;
      if (!out.streets.includes(me.street)) out.streets.push(me.street);
      // its front over a signalled stop line: green then or half a second before (C06's check)
      if (prev && !prev.turning && prev.front <= prev.stopLine + 0.01 && (me.turning ? me.from === prev.link : me.link === prev.link && me.front > me.stopLine + 0.01)) {
        out.junctions++;
        const go = [0.5, 0.25, 0].some(dt => w.act("signals", "light", prev.toNode, prev.group, now - dt)?.go);
        if (w.act("signals", "plan", prev.toNode) && !go) out.reds.push([prev.link, prev.toNode, +now.toFixed(2)]);
      }
      prev = me;
      // its body against every other vehicle's, 5 cm in from each side, on one level by their drawn heights
      for (const b of vs) {
        if (b === me || Math.abs(b.x - me.x) > 14 || Math.abs(b.z - me.z) > 14) continue;
        if (!(me.ground && b.ground) && Math.abs(me.y - b.y) >= (me.y < b.y ? me.height : b.height)) continue; // (the ground: always one level)
        let apart = false;
        for (const [ux, uz] of [[me.dx, me.dz], [-me.dz, me.dx], [b.dx, b.dz], [-b.dz, b.dx]]) {
          const ra = Math.abs(me.dx * ux + me.dz * uz) * (me.length / 2 - 0.05) + Math.abs(-me.dz * ux + me.dx * uz) * (me.width / 2 - 0.05);
          const rb = Math.abs(b.dx * ux + b.dz * uz) * (b.length / 2 - 0.05) + Math.abs(-b.dz * ux + b.dx * uz) * (b.width / 2 - 0.05);
          if (Math.abs((b.x - me.x) * ux + (b.z - me.z) * uz) >= ra + rb) { apart = true; break; }
        }
        if (!apart) out.overlaps.push([b.id, b.kind, me.link, b.link, +now.toFixed(2)]);
      }
    }
    out.state = w.act("car", "state");
    return out;
  }, [seconds, plan]);
}

test.describe.configure({ mode: "serial" });

test("the car: a task can start in an explicit lane", async ({ page }) => {
  await open(page, "clock=manual&seed=11&off=crowd");
  const r = await page.evaluate(async () => {
    const w = window.__world;
    const start = { x: 1129.74, z: 674.86, lane: 1 };
    w.view([start.x - 80, 120, start.z + 100], [start.x, 0, start.z]);
    w.advance(0.1);
    await w.settle();
    return w.act("car", "start", start, 315);
  });
  expect(r.ok, JSON.stringify(r)).toBe(true);
  expect(r.car.lane).toBe(1);
  expect(r.car.lanes).toBeGreaterThan(1);
});

test("navigation exposes the turn after a street continuation for early lane preparation", async ({ page }) => {
  await open(page, "clock=manual&seed=11&off=crowd");
  const r = await page.evaluate(async () => {
    const w = window.__world;
    const start = { x: 1129.74, z: 674.86, lane: 1 };
    w.advance(0.1);
    await w.settle();
    const placed = await w.act("car", "start", start, 315);
    const route = await w.act("car", "tool", "set_destination", { query: "Market Street and Stockton Street" });
    return { placed, route, nav: w.act("car", "state").nav };
  });
  expect(r.placed.ok, JSON.stringify(r)).toBe(true);
  expect(r.route.ok, JSON.stringify(r)).toBe(true);
  expect(r.nav.next.text).toContain("Kearny Street");
  expect(r.nav.afterNext.text).toBe("turn left onto Geary Street");
  expect(r.nav.afterNext.inM).toBeGreaterThan(r.nav.next.inM);
});

test("the car: driven by commands in the moving traffic for six minutes, it never touches another vehicle, never runs a red, never speeds", async ({ page }) => {
  test.setTimeout(1_200_000);
  await open(page, "clock=manual&seed=1");
  const total = { looks: 0, overlaps: [], reds: [], over: [], metres: 0, junctions: 0 };
  // downtown San Francisco (Market and 4th) and Oakland (Broadway and 14th) at the default levers, then Oakland at the
  // top ones (C08: back at the top people lever, as before C07's final checks;)
  for (const [at, levers] of [["market-4th", null], ["oakland", null], ["oakland", { people: 1500, traffic: 300 }]]) {
    if (levers) await page.evaluate(l => window.__world.levers(l), levers);
    const r0 = await startCar(page, at);
    expect(r0.ok, JSON.stringify(r0)).toBe(true);
    const r = await watchCar(page, 120, [[0, "drive", { mph: 25 }], [20, "turn", { direction: "right" }], [50, "change_lane", { direction: "left" }],
      [70, "turn", { direction: "left" }], [100, "turn", { direction: "straight" }]]);
    console.log(`${at}${levers ? " (top levers)" : ""}: ${r.looks} looks, ${Math.round(r.metres)} m along ${r.streets.join(", ")}, ${r.junctions} stop lines crossed, top ${(r.maxSpeed / 0.44704).toFixed(1)} mph, turns ${JSON.stringify(r.state.turnsTaken.map(d => d.intent))}`);
    expect(r.lost).toBeFalsy();
    for (const k of ["looks", "metres", "junctions"]) total[k] += r[k];
    for (const k of ["overlaps", "reds", "over"]) total[k].push(...r[k]);
    // (it drives, and answers the turns asked: takes one, or gives one up when it cannot get the lane for it; C08: 150 m
    // at the default levers again, as before C07's final checks, 60 m at the top ones)
    expect(r.metres, `${at}: it drives`).toBeGreaterThan(levers ? 60 : 150);
    if (!levers) expect(r.state.turnsTaken.length + (r.state.car?.turnsGivenUp ?? 0), `${at}: turns taken or given up`).toBeGreaterThan(0);
  }
  expect(total.overlaps).toEqual([]);
  expect(total.reds).toEqual([]);
  expect(total.over).toEqual([]);
  expect(total.junctions).toBeGreaterThan(3);
});

test("the car: its views, its lamps and its steering follow the drive; pictures under 2 s in the cabin", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=2");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = { times: {}, pics: {} };
    w.act("car", "command", "drive", { mph: 25 });
    w.advance(6);
    for (const v of ["cabin", "chase", "dashcam"]) {
      w.act("car", "view", v); w.advance(0.05); await w.settle(); w.picture(0.9);
      const ts = [];
      for (let i = 0; i < 5; i++) { const t0 = performance.now(); w.picture(0.9); ts.push(performance.now() - t0); }
      out.times[v] = ts.sort((a, b) => a - b)[2];
      out.pics[v] = w.picture(0.6).length;
      out[v] = w.state().camera;
    }
    // stopping: the brake lights; a turn ahead: its indicator flashing; the steering wheel turns through it
    w.act("car", "command", "stop"); w.advance(6);
    out.stopped = w.act("car", "state");
    w.act("car", "command", "drive", { mph: 20 }); w.act("car", "command", "turn", { direction: "right" });
    let flashes = 0, maxWheel = 0, onRight = 0;
    for (let i = 0; i < 900; i++) {
      w.advance(0.1);
      const s = w.act("car", "state");
      if (s.lamps.right) onRight++;
      if (s.lamps.left) flashes++;
      maxWheel = Math.max(maxWheel, Math.abs(s.steeringWheelDeg));
      if (s.turnsTaken.length) break;
    }
    out.turn = { onRight, wrongSide: flashes, maxWheel, taken: w.act("car", "state").turnsTaken };
    return out;
  });
  console.log(`pictures: ${JSON.stringify(Object.fromEntries(Object.entries(r.times).map(([k, v]) => [k, Math.round(v)])))}; the turn ${JSON.stringify(r.turn)}`);
  for (const v of ["cabin", "chase", "dashcam"]) expect(r.times[v], v).toBeLessThan(2000);
  // three different cameras: the cabin's eye 1.12 m up (on the ground the camera stands over), the chase behind and above
  expect(r.cabin.eye).not.toEqual(r.chase.eye);
  expect(r.chase.eye[1] - r.cabin.eye[1]).toBeGreaterThan(1.5);
  expect(r.stopped.car.speedMph).toBeLessThan(0.2);
  expect(r.stopped.lamps.brake).toBe(true);
  expect(r.turn.taken.length).toBe(1);
  expect(r.turn.onRight).toBeGreaterThan(2);
  expect(r.turn.wrongSide).toBe(0);
  expect(r.turn.maxWheel).toBeGreaterThan(45); // (a right-angle turn: the road wheels a good way round, 14 times that at the wheel)
});

test("the cabin and the weather: rain on the glass the wipers sweep off, mist the defroster clears, the screens showing what is set", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=3");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = {};
    w.act("car", "view", "cabin");
    w.act("car", "command", "drive", { mph: 20 });
    w.act("car", "weather", { rain: 0.8, fog: 0.4, tempC: 7, humidity: 0.97 });
    const before = w.act("car", "screens");
    w.advance(30);
    out.wet = w.act("car", "state").systems.cabin;
    out.parked = w.act("car", "meshes").wipers;
    // the wipers on: their arms sweep up the glass and back, the glass clears
    out.set = await w.act("car", "tool", "set_wipers", { mode: "high" });
    const angles = [];
    for (let i = 0; i < 40; i++) { w.advance(0.1); angles.push(w.act("car", "meshes").wipers[0]); }
    out.sweep = [Math.min(...angles), Math.max(...angles)];
    w.advance(20);
    out.swept = w.act("car", "state").systems.cabin;
    // the defroster: the mist goes
    await w.act("car", "tool", "set_defrost", { front: true });
    w.advance(60);
    out.defrosted = w.act("car", "state").systems.cabin;
    // the climate, set: the centre screen's picture changes
    const mid = w.act("car", "screens");
    await w.act("car", "tool", "set_climate", { temperature_c: 18.5, ac: true, fan: 5 });
    const after = w.act("car", "screens");
    out.screenChanged = { weather: before.screen !== mid.screen, climate: mid.screen !== after.screen };
    out.state = w.act("car", "state").systems.climate;
    out.meshes = w.act("car", "meshes");
    out.lights = w.act("car", "state").systems.lights;
    return out;
  });
  console.log(`wet ${r.wet.rainCover.toFixed(2)} mist ${r.wet.glassFog.toFixed(2)}; wipers swept ${JSON.stringify(r.sweep)}, then wet ${r.swept.rainCover.toFixed(2)}; defrosted mist ${r.defrosted.glassFog.toFixed(2)}`);
  expect(r.wet.rainCover).toBeGreaterThan(0.3);
  expect(r.wet.glassFog).toBeGreaterThan(0.1);
  expect(r.parked).toEqual([0, 0]);
  expect(r.set.ok).toBe(true);
  expect(r.sweep[1]).toBeGreaterThan(1.0); // (radians up the glass: most of the arc)
  expect(r.swept.rainCover).toBeLessThan(r.wet.rainCover);
  expect(r.defrosted.glassFog).toBeLessThan(0.05);
  expect(r.screenChanged.climate).toBe(true);
  expect(r.screenChanged.weather).toBe(true); // (C10: the one screen; no cluster)
  expect(r.state.setC.driver).toBe(18.5);
  expect(r.state.ac).toBe(true);
  expect(r.lights.on).toBe(true); // (wipers on: headlights on, CVC 24400(b))
  expect(r.meshes.lamps.head[0]).not.toBe(r.meshes.lamps.reverse[0]);
  expect(r.meshes.cabinShown && r.meshes.mirrorsLive).toBe(true);
});

test("navigation in the page: a place found by name, the route on the screen, the next turn counting down as the car follows it", async ({ page }) => {
  test.setTimeout(600_000);
  // (the crowd off: where the map's pavement corners overlap a junction's paths, a car and the people standing there
  // can hold each other for minutes; the car among the crowd is the first test's)
  await open(page, "clock=manual&seed=4&off=crowd");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = {};
    out.search = await w.act("car", "tool", "search_place", { query: "Jack London Square" });
    const before = w.act("car", "screens").screen;
    out.set = await w.act("car", "tool", "set_destination", { index: 0 });
    out.screenChanged = w.act("car", "screens").screen !== before;
    out.first = (await w.act("car", "tool", "get_route", {})).next;
    // the driver does what the next instruction says, as it comes (a turn when its junction is the next); held up at a turn's
    // line for 20 s by the lane it must cross, it goes straight on instead, and the navigation finds another way
    w.act("car", "command", "drive", { mph: 25 });
    const seen = [];
    let held = 0;
    for (let i = 0; i < 1800; i++) {
      w.advance(0.5);
      if (i % 10 === 0) await w.settle();
      const s = w.act("car", "state").nav, c = w.act("car", "state").car;
      if (s.arrived) { out.arrived = true; break; }
      held = c.waiting === "a car crossing its lane" ? held + 0.5 : 0;
      if (held > 20) { w.act("car", "command", "turn", { direction: "straight" }); held = 0; out.gaveUp = (out.gaveUp || 0) + 1; }
      // (the turn asked for once its junction is the car's next one: "turn right at the next junction")
      else if (s.next && !c.inJunction && s.next.inM <= c.toJunctionM + 20 && ["left", "right", "keep_left", "keep_right"].includes(s.next.type) && c.intent !== s.next.type) w.act("car", "command", "turn", { direction: s.next.type });
      if (s.next && seen[seen.length - 1] !== s.next.text) seen.push(s.next.text);
    }
    out.seen = seen;
    out.final = w.act("car", "state").nav; out.car = w.act("car", "state").car;
    out.t = w.act("signals", "now");
    return out;
  });
  console.log(JSON.stringify(r.final), JSON.stringify(r.car));
  console.log(`to ${r.final.destination}: instructions ${JSON.stringify(r.seen)}; arrived ${!!r.arrived} after ${Math.round(r.t)} s, ${r.final.reroutes} reroutes, ${r.gaveUp || 0} turns given up`);
  expect(r.search.ok && r.search.results.length).toBeTruthy();
  expect(r.set.ok).toBe(true);
  expect(r.screenChanged).toBe(true);
  expect(r.first.inM).toBeGreaterThan(0);
  expect(r.arrived).toBe(true);
});

test("the assistant's tools: each one changes what the car shows, on its screens or on the car itself", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=5&off=crowd");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = [];
    w.act("car", "view", "cabin");
    const look = () => ({ screens: w.act("car", "screens"), meshes: JSON.stringify(w.act("car", "meshes")) });
    for (const [name, args] of [["set_destination", { query: "Jack London Square" }], ["set_climate", { temperature_c: 18, fan: 6, ac: true }], ["set_climate", { direction: "floor" }],
      ["set_defrost", { front: true, rear: true }], ["set_seat_heating", { seat: "driver", level: 3 }], ["set_steering_wheel_heat", { on: true }],
      ["set_wipers", { mode: "high" }], ["set_headlights", { mode: "on" }], ["set_fog_lights", { on: true }], ["set_hazards", { on: true }],
      ["set_window", { window: "driver", open_percent: 60 }], ["set_door_locks", { locked: false }], ["set_cabin_light", { light: "dome", on: true }],
      ["play_music", { station: "Electro" }], ["next_track", {}], ["previous_track", {}], ["set_volume", { level: 25 }], ["pause_music", {}],
      ["wash_windscreen", {}], ["send_message", { to: "Ana", text: "On my way" }],
      ["read_messages", {}], ["cancel_route", {}]]) {
      if (name === "read_messages") { w.act("car", "message", "Sam", "Are you nearly there?", 0); w.advance(1.2); }
      const before = look();
      const res = await w.act("car", "tool", name, args);
      w.advance(1.2); // (a step or two: the wipers and lamps move, the screens repaint)
      const after = look();
      out.push({ name, ok: res.ok, screen: before.screens.screen !== after.screens.screen, car: before.meshes !== after.meshes });
    }
    return out;
  });
  for (const t of r) {
    expect(t.ok, t.name).toBe(true);
    expect(t.screen || t.car, `${t.name} shows: ${JSON.stringify(t)}`).toBe(true);
  }
  console.log(r.map(t => `${t.name}: ${["screen", "car"].filter(k => t[k]).join("+")}`).join("; "));
});

test("a drive replays byte for byte: the same commands and tools at the same world times, the same pictures from the seat", async ({ browser }) => {
  test.setTimeout(900_000);
  async function once() {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, baseURL: test.info().project.use.baseURL });
    await open(page, "clock=manual&seed=21&off=crowd");
    expect((await startCar(page, "oakland", 5)).ok).toBe(true);
    const pics = await page.evaluate(async () => {
      const w = window.__world, out = [];
      w.act("car", "view", "cabin");
      w.act("car", "weather", { rain: 0.6, tempC: 12 });
      const plan = [[0, "command", "drive", { mph: 25 }], [4, "tool", "set_wipers", { mode: "low" }], [8, "tool", "play_music", { station: "Synth" }],
        [12, "command", "turn", { direction: "right" }], [20, "tool", "set_climate", { temperature_c: 20, ac: true }], [28, "command", "change_lane", { direction: "left" }]];
      for (let t = 0; t < 36; t += 2) {
        for (const [at, kind, name, args] of plan) if (at === t) await w.act("car", kind, name, args);
        w.advance(2);
        if (t % 8 === 0) { await w.settle(); out.push(w.picture(0.85)); }
      }
      return out;
    });
    await page.close();
    return pics;
  }
  const a = await once(), b = await once();
  expect(a.length).toBe(5);
  for (let i = 0; i < a.length; i++) expect(b[i] === a[i], `picture ${i}`).toBe(true);
});

test("the viewer: an address starts the car in its seat with a route in the weather asked, and the keyboard drives it", async ({ page }) => {
  test.setTimeout(600_000);
  const errors = await open(page, "clock=manual&seed=7&off=crowd&car=oakland&to=Jack%20London%20Square&rain=0.7&fog=0.4&temp=9");
  const s0 = await page.evaluate(() => window.__world.act("car", "state"));
  // the weather lever from the address
  expect(s0.systems.weather).toMatchObject({ rain: 0.7, fog: 0.4, tempC: 9 });
  expect(s0.car, "the car started from the address").toBeTruthy();
  expect(s0.view).toBe("cabin");
  expect(s0.nav.destination).toMatch(/Jack London Square/);
  await expect(page.getByTestId("car-hint")).toBeVisible();
  // the keys are the driver's own commands: Up twice 10 mph more, Down 5 less, a turn asked at the next junction
  const was = s0.car.cruiseMph;
  for (let i = 0; i < 2; i++) await page.keyboard.press("ArrowUp");
  await page.keyboard.press(".");
  const s1 = await page.evaluate(async () => { const w = window.__world; w.advance(10); await w.settle(); return w.act("car", "state"); });
  expect(s1.car.cruiseMph).toBe(Math.round(was / 5) * 5 + 10);
  expect(s1.car.intent).toBe("right");
  expect(s1.car.speedMph).toBeGreaterThan(3);
  await page.keyboard.press("ArrowDown");
  expect((await page.evaluate(() => window.__world.act("car", "state"))).car.cruiseMph).toBe(Math.round(was / 5) * 5 + 5);
  await page.keyboard.press("2");
  expect((await page.evaluate(() => window.__world.act("car", "state"))).view).toBe("chase");
  await page.keyboard.press("0");
  expect((await page.evaluate(() => window.__world.act("car", "state"))).view).toBe("off");
  await expect(page.getByTestId("car-hint")).toBeHidden();
  expect(errors).toEqual([]);
});
