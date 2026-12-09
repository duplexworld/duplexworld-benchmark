// N27 (P3, ticket 08), a task's street actors (real-actors): an ambulance with its siren down Broadway, a parked police
// car, two buses with their destination signs at the E 42nd Street and 3rd Avenue shelter. Checked through test mode:
// where each one is at a given time (the same every time), the words on the buses' signs and that a picture shows them,
// the siren and its light bar on while it drives and off once it is gone, what the walker hears by distance, and the
// manners: it stops for the walker, the traffic gives way to it and never drives into it.
// The paths are the road network's lanes .
import { test, expect } from "@playwright/test";
import { PNG } from "pngjs";
import { BUILT, INDEX, openReal } from "./real-helpers.js";

test.skip(!BUILT || !INDEX?.network, "the real Midtown's road network () is not built");

const SPEED = 11, START_AFTER = 2, AMB_L = 6.6;   // (the ambulance's length, web/src/traffic/kinds.js)
// Broadway between W 38th and W 37th Street, southbound (network link 404's line), straight: 82.9 m
const BROADWAY = [[-1106.93, 71.39], [-1122.19, 152.84]];
const AMB = { id: "amb1", kind: "ambulance", siren: true, rolling: true, path: BROADWAY, speed_mps: SPEED, start_after_s: START_AFTER };
const PD = { id: "pd1", kind: "police", siren: false, parked: { x: -1159.22, z: 218.97, heading: 118.9 } };
const BUSES = [
  { id: "bus_m104", kind: "bus", sign: "M104 Broadway", parked: { x: -52.04, z: 282.77, heading: 299.0 } },
  // (E 42nd Street westbound in its bus lane from 3rd Avenue, its front stopping 2.5 m behind the M104)
  { id: "bus_m42", kind: "bus", sign: "M42 Crosstown", path: [[-3.18, 309.93], [-10.18, 306.06], [-17.18, 302.18], [-20.81, 300.09],
    [-27.81, 296.21], [-34.8, 292.33], [-41.8, 288.45], [-44.52, 286.94]], speed_mps: 6, start_when: { near: { x: -53.65, z: 277.23, r: 60 } } },
];
const LEN = Math.hypot(BROADWAY[1][0] - BROADWAY[0][0], BROADWAY[1][1] - BROADWAY[0][1]);
const along = s => { const u = s / LEN; return [BROADWAY[0][0] + (BROADWAY[1][0] - BROADWAY[0][0]) * u, BROADWAY[0][1] + (BROADWAY[1][1] - BROADWAY[0][1]) * u]; };

// put actors up, then advance in steps, keeping each step's list
async function track(page, actors, steps, dt = 0.5) {
  return page.evaluate(([actors, steps, dt]) => {
    const w = window.__world;
    w.act("real-actors", "place", actors);
    const out = [];
    for (let i = 0; i < steps; i++) { w.advance(dt); out.push(w.act("real-actors", "list")); }
    return out;
  }, [actors, steps, dt]);
}

test("an ambulance keeps its timetable: standing until start_after_s, then down its path at its speed, gone past its end; the same every time", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page, "off=real-traffic,real-crowd&clock=manual&seed=7");
  // (the walker well away, so nothing stands in its way)
  await page.evaluate(() => window.__world.act(window.__world.roles.walker, "place", -1300, 300, 0));
  const a = await track(page, [AMB], 24);
  const first = a.map(l => l[0]);
  // (standing at its start, its tail on the path's first point, until 2 s; then 11 m/s)
  const [x0, z0] = along(AMB_L / 2);
  expect(first[2].started).toBe(false);
  expect(Math.hypot(first[2].x - x0, first[2].z - z0)).toBeLessThan(0.05);
  for (const k of [5, 7, 9]) {   // (k + 1) * 0.5 s
    const [x, z] = along(AMB_L / 2 + SPEED * ((k + 1) * 0.5 - START_AFTER));
    expect(Math.hypot(first[k].x - x, first[k].z - z), `at ${(k + 1) * 0.5} s`).toBeLessThan(0.6);
    expect(first[k].speed_mps).toBe(SPEED);
    expect(first[k].heading).toBeCloseTo((Math.atan2(BROADWAY[1][0] - BROADWAY[0][0], -(BROADWAY[1][1] - BROADWAY[0][1])) * 180 / Math.PI + 360) % 360, 0);
  }
  // gone once its tail is past the end: its middle from 3.3 m to 86.2 m along, 2 s + 82.9 m / 11 m/s = 9.54 s
  expect(first[18].gone).toBe(false);   // (9.5 s)
  expect(first[19].gone).toBe(true);    // (10 s)
  // the same again, put up afresh in the same page
  const b = await track(page, [AMB], 24);
  expect(b).toEqual(a);
});

test("with the traffic and crowd moving, the actors' tracks are the same on every load of the same seed", async ({ page }) => {
  test.setTimeout(240_000);
  const run = async () => {
    await openReal(page, "traffic=200&people=600&clock=manual&seed=11");
    await page.evaluate(() => { const w = window.__world; w.act(w.roles.walker, "place", -1150.02, 234.08, 20); w.advance(1); });
    return (await track(page, [AMB, PD], 30)).map(l => l.map(s => [s.id, s.x, s.z, s.speed_mps, s.siren, s.gone]));
  };
  const one = await run(), two = await run();
  expect(two).toEqual(one);
});

test("the buses show their route signs: front, both sides and the route at the back, and a picture shows the front one", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page, "clock=manual&seed=7&people=0");
  const signs = await page.evaluate(B => { window.__world.act("real-actors", "place", B); window.__world.advance(0.1); return window.__world.act("real-actors", "signs"); }, BUSES);
  expect(signs.map(s => s.id)).toEqual(["bus_m104", "bus_m42"]);
  for (const s of signs) {
    const by = Object.fromEntries(s.faces.map(f => [f.where, f]));
    expect(Object.keys(by).sort()).toEqual(["sign-back", "sign-front", "sign-kerb", "sign-street"]);
    expect(by["sign-front"].text).toBe(s.sign);
    expect(by["sign-kerb"].text).toBe(s.sign);
    expect(by["sign-back"].text).toBe(s.sign.split(" ")[0]);
    expect(by["sign-front"].y).toBeGreaterThan(2.4);   // over the windscreen, above a person's head
  }
  // the M104 heads 299 degrees (west along E 42nd Street): its front sign faces west, its kerb sign north (the kerb)
  const m104 = Object.fromEntries(signs[0].faces.map(f => [f.where, f]));
  const h = 299 * Math.PI / 180, fwd = [Math.sin(h), -Math.cos(h)], right = [Math.cos(h), Math.sin(h)];
  expect(m104["sign-front"].nx * fwd[0] + m104["sign-front"].nz * fwd[1]).toBeGreaterThan(0.99);
  expect(m104["sign-kerb"].nx * right[0] + m104["sign-kerb"].nz * right[1]).toBeGreaterThan(0.99);
  // a picture 6 m in front of it at eye height: the sign's amber words are there
  const f = m104["sign-front"];
  const at = await page.evaluate(f => {
    const w = window.__world;
    w.view([f.x + f.nx * 6, f.y - 1.0, f.z + f.nz * 6], [f.x, f.y, f.z]);
    return w.inView(f.x, f.y, f.z);
  }, f);
  expect(at.inView).toBe(true);
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const png = PNG.sync.read(await page.locator("#stage canvas").screenshot());
  const cx = Math.round((at.x + 1) / 2 * png.width), cy = Math.round((1 - at.y) / 2 * png.height);
  let amber = 0, n = 0;
  for (let y = cy - 30; y <= cy + 30; y++) for (let x = cx - 160; x <= cx + 160; x++) {
    const i = (y * png.width + x) * 4, r = png.data[i], g = png.data[i + 1], b = png.data[i + 2];
    n++;
    if (r > 190 && g > 110 && g < 210 && b < 100) amber++;
  }
  console.log(`front sign: ${amber} amber pixels of ${n}`);
  expect(amber / n).toBeGreaterThan(0.05);
  // the M42 waits until the walker comes within 60 m of the shelter, then pulls in behind and stays
  const m42 = await page.evaluate(() => {
    const w = window.__world, pick = () => w.act("real-actors", "list").find(a => a.id === "bus_m42");
    w.act(w.roles.walker, "place", -200, 200, 0); w.advance(3);
    const before = pick();
    w.act(w.roles.walker, "place", -60, 270, 90);
    for (let i = 0; i < 80 && !pick().arrived; i++) w.advance(0.5);
    return { before, after: pick() };
  });
  expect(m42.before.started).toBe(false);
  expect(m42.after.started).toBe(true);
  expect(m42.after.arrived).toBe(true);
  expect(m42.after.speed_mps).toBe(0);
  // its front at the path's end: its middle half a bus (12.2 m) back along the last stretch
  const P = BUSES[1].path, [ex, ez] = P[P.length - 1], [px, pz] = P[P.length - 2], L = Math.hypot(ex - px, ez - pz);
  expect(Math.hypot(m42.after.x - (ex - (ex - px) / L * 6.1), m42.after.z - (ez - (ez - pz) / L * 6.1))).toBeLessThan(0.6);
});

test("the siren sounds and its light bar flashes while the ambulance drives, both stop once it is gone; the walker hears it by distance", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page, "off=real-traffic,real-crowd&clock=manual&seed=7");
  const r = await page.evaluate(([A, P]) => {
    const w = window.__world;
    w.act(w.roles.walker, "place", -1135, 120, 0);
    w.act("real-actors", "place", [A, P]);
    const out = { samples: [] };
    for (let i = 0; i < 26; i++) {
      w.advance(0.5);
      const list = w.act("real-actors", "list"), me = w.act(w.roles.walker, "where");
      out.samples.push({ list, heard: w.act("real-actors", "heardByWalker"), me, lamps: w.act("real-actors", "lamps", "amb1"),
        police: w.act("real-actors", "lamps", "pd1"), far: w.act("real-actors", "heard", me.x + 500, me.z) });
    }
    // tick by tick over a second: the light bar's two halves take turns
    w.act("real-actors", "place", [A]);
    out.flash = [];
    for (let i = 0; i < 30; i++) { w.advance(1 / 30, 1 / 30); out.flash.push(w.act("real-actors", "lamps", "amb1").map(l => l.lit).join("")); }
    return out;
  }, [AMB, PD]);
  for (const s of r.samples) {
    const amb = s.list.find(a => a.id === "amb1"), pd = s.list.find(a => a.id === "pd1");
    expect(pd.siren).toBe(false);
    expect(s.police.length).toBe(0);    // (the police car has no lamps of ours: silent and dark)
    expect(s.far).toEqual([]);          // (500 m off: beyond SIREN_MAX_M)
    if (amb.gone) {
      expect(amb.siren).toBe(false);
      expect(s.heard).toEqual([]);
      expect(s.lamps.some(l => l.lit)).toBe(false);
    } else {
      expect(amb.siren).toBe(true);
      expect(s.lamps.filter(l => l.lit).length).toBeGreaterThan(0);
      expect(s.heard.length).toBe(1);
      const d = Math.hypot(amb.x - s.me.x, amb.z - s.me.z);
      expect(s.heard[0]).toMatchObject({ what: "siren", id: "amb1" });
      expect(s.heard[0].distance_m).toBeCloseTo(d, 0);
      expect(s.heard[0].gain).toBeCloseTo(Math.min(1, 10 / d), 2);
    }
  }
  expect(r.samples.some(s => s.list[0].gone)).toBe(true);
  // the gain rose as it came near and fell as it went on
  const gains = r.samples.filter(s => s.heard.length).map(s => s.heard[0].gain);
  const peak = gains.indexOf(Math.max(...gains));
  expect(peak).toBeGreaterThan(0);
  expect(peak).toBeLessThan(gains.length - 1);
  expect(new Set(r.flash).size).toBe(2);
});

test("the ambulance stops for the walker on its way, and the traffic gives way to it and never drives into it", async ({ page }) => {
  test.setTimeout(240_000);
  await openReal(page, "traffic=300&off=real-crowd&clock=manual&seed=5");
  const r = await page.evaluate(([A, P]) => {
    const w = window.__world;
    // it comes down Broadway from W 39th Street; he stands on the crossing over Broadway at W 38th, in its way
    w.act(w.roles.walker, "place", -1109.3, 79.0, 270);
    w.act("real-actors", "place", [A, P]);
    const touches = [];
    let stopped = null;
    for (let i = 0; i < 60; i++) {
      w.advance(0.25);
      const amb = w.act("real-actors", "list").find(a => a.id === "amb1");
      if (!stopped && amb.started && !amb.gone && amb.speed_mps === 0) stopped = { ...amb, me: w.act(w.roles.walker, "where") };
      // no moving-traffic vehicle's body within its own body
      for (const v of w.act("real-traffic", "sample")) {
        const dx = v.x - amb.x, dz = v.z - amb.z, h = amb.heading * Math.PI / 180, fx = Math.sin(h), fz = -Math.cos(h);
        if (Math.abs(dx * fx + dz * fz) < 3.3 + v.length / 2 - 0.5 && Math.abs(-dx * fz + dz * fx) < 1.15 + v.width / 2 - 0.3) touches.push([i, v.id]);
      }
    }
    const held = w.act("real-actors", "list").find(a => a.id === "amb1");
    const me = w.act(w.roles.walker, "where");
    // he steps aside onto the pavement: it drives on
    w.act(w.roles.walker, "place", -1300, 300, 0);
    for (let i = 0; i < 80; i++) w.advance(0.25);
    const after = w.act("real-actors", "list").find(a => a.id === "amb1");
    // the crowd's check at the kerb sees it (real-traffic's vehicleNear/vehicleComing ask the actors too)
    w.act("real-actors", "place", [A, P]);
    const near = w.act("real-traffic", "vehicleNear", P.parked.x, P.parked.z, 1);
    return { stopped, held, me, after, touches, near };
  }, [{ ...AMB, path: [[-1088.21, -7.94], ...BROADWAY], start_after_s: 0.5 }, PD]);
  expect(r.stopped).not.toBeNull();
  expect(r.stopped.waiting_for).toBe("the walker");
  // (it stops short of him: its front at least a metre before where he stands)
  const h = r.stopped.heading * Math.PI / 180, me = r.stopped.me;
  expect((me.x - r.stopped.x) * Math.sin(h) + (me.z - r.stopped.z) * -Math.cos(h)).toBeGreaterThan(AMB_L / 2 + 1);
  expect(r.after.gone).toBe(true);
  expect(r.touches).toEqual([]);
  expect(r.near).toBe(true);
});

//the bus task family (src/call/bus.py): a bus with a stop on its way comes in, stands its dwell_s with its
// front at the stop, then drives on; it keeps the light at the stop line it is given; and while a signed bus is up the
// random city buses keep off. E 42nd Street eastbound, its bus lane (network link 228: one straight piece, lane 7.8 m right).
const E42 = { p: [-155.78, 232.57], d: [0.8743, 0.4854] };
const on42 = (s, lat = 7.8) => [+(E42.p[0] + E42.d[0] * s - E42.d[1] * lat).toFixed(2), +(E42.p[1] + E42.d[1] * s + E42.d[0] * lat).toFixed(2)];

test("a bus with a stop comes in, stands its dwell with its front at the stop, then drives on; the random buses keep off", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page, "off=real-crowd&clock=manual&seed=7&traffic=120");
  await page.evaluate(() => { const w = window.__world; w.act(w.roles.walker, "place", -1300, 300, 0); w.advance(2); });
  const STOP = on42(100), DWELL = 6;
  const bus = { id: "b42", kind: "bus", sign: "M42 1 Av UN", rolling: true, path: [on42(20), on42(135)], speed_mps: 8,
    stop: { x: STOP[0], z: STOP[1] }, dwell_s: DWELL, at_end: "gone" };
  const l = (await track(page, [bus], 70, 0.5)).map(x => x[0]);
  const phases = l.map(s => s.phase);
  const first = phases.indexOf("dwelling"), last = phases.lastIndexOf("dwelling");
  expect(phases[0]).toBe("coming");
  expect(first).toBeGreaterThan(0);
  // (standing still its dwell, to the half second: 12 or 13 samples of 0.5 s)
  expect((last - first + 1) * 0.5).toBeGreaterThanOrEqual(DWELL);
  expect((last - first + 1) * 0.5).toBeLessThanOrEqual(DWELL + 0.5);
  for (const s of l.slice(first, last + 1)) expect(s.speed_mps).toBe(0);
  // (its front at the stop: its middle half a body, 6.1 m, before it)
  const mid = on42(100 - 6.1);
  expect(Math.hypot(l[first].x - mid[0], l[first].z - mid[1])).toBeLessThan(0.3);
  expect(phases[last + 1]).toBe("leaving");
  expect(l.slice(last + 1).some(s => s.speed_mps > 0)).toBe(true);
  expect(l[l.length - 1].gone).toBe(true);   // (past its path's end, at_end gone)
  // (no random bus while it is put up, even once it has gone)
  const buses = await page.evaluate(() => window.__world.state().counts["real-traffic"].buses);
  expect(buses).toBe(0);
});

test("a bus keeps the light it is given: it never crosses that stop line while the light is not green", async ({ page }) => {
  test.setTimeout(180_000);
  await openReal(page, "off=real-crowd,real-traffic&clock=manual&seed=7");
  await page.evaluate(() => { const w = window.__world; w.act(w.roles.walker, "place", -1300, 300, 0); });
  // (the stop line at 3rd Avenue, 138.4 m along; the bus from 60 m, through the junction and on along link 122)
  const LINE = on42(138.42), S0 = 60;
  const bus = { id: "b42", kind: "bus", sign: "M4 Penn Station", rolling: true, path: [on42(S0), on42(150), on42(170)], speed_mps: 8,
    lights: [{ x: LINE[0], z: LINE[1], node: 106, group: "42nd St" }], at_end: "gone" };
  const rows = await page.evaluate(([bus, S0]) => {
    const w = window.__world, out = [];
    w.act("real-actors", "place", [bus]);
    for (let i = 0; i < 240; i++) {
      w.advance(0.5);
      const s = w.act("real-actors", "list")[0], l = w.act("real-signals", "light", 106, "42nd St");
      out.push({ x: s.x, z: s.z, v: s.speed_mps, gone: s.gone, go: !!l?.go, why: s.waiting_for || "" });
    }
    return out;
  }, [bus, S0]);
  // (its front's metres along link 228)
  const front = r => (r.x - E42.p[0]) * E42.d[0] + (r.z - E42.p[1]) * E42.d[1] + 6.1;
  let crossedRed = 0, waited = false;
  for (let i = 1; i < rows.length; i++) {
    if (rows[i].gone || rows[i - 1].gone) break;
    if (front(rows[i - 1]) <= 138.42 && front(rows[i]) > 138.42 && !rows[i - 1].go) crossedRed++;
    if (rows[i].why === "the light") waited = true;
  }
  expect(crossedRed).toBe(0);
  // (60 s of samples cover a 90 s cycle's red, or it went straight through on green: either way it got past the line)
  expect(rows.some(r => r.gone) || rows.some(r => front(r) > 140)).toBe(true);
  expect(rows.some(r => !r.go) || !waited).toBe(true);   // (it waited only when the light was not green)
});
