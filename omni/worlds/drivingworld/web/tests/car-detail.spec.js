// C09, the car in detail : the built model measured from its own meshes against
// the published figures (docs/research/car.md section 5: length, width, height, wheelbase, track), its wheels turning
// with the distance driven and the front two steering with the steering, its lamps lit by their state and dark
// otherwise, the mirrors' picture of the road behind, the big screen (C10: no cluster) wholly in the cabin's picture
// and not hidden by anything in front of them, the plates' made-up text, night's dimming with the lamps bright through
// it (the pictures' times are C07's car.spec.js's and the review shots').
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";

// the research's figures (docs/research/car.md section 5, "what we use"), metres
const FIGURES = { length: 4.9, width: 1.85, height: 1.45, wheelbase: 2.83, trackFront: 1.59, trackRear: 1.61 };
const TOL = 0.02;

test.describe.configure({ mode: "serial" });

async function startCar(page, spot, gather = 10) {
  return page.evaluate(async ([spot, gather]) => {
    const w = window.__world;
    const xz = w.index().spots.find(s => s.id === spot).xz;
    w.view([xz[0] - 80, 120, xz[1] + 100], [xz[0], 0, xz[1]]); w.advance(0.1); await w.settle();
    const r = await w.act("car", "start", { x: xz[0], z: xz[1] });
    w.advance(gather); await w.settle();
    return r;
  }, [spot, gather]);
}

test("the built car measures what the research says: length, width, height, wheelbase and track", async ({ page }) => {
  test.setTimeout(400_000);
  await open(page, "clock=manual&seed=4");
  expect((await startCar(page, "oakland", 2)).ok).toBe(true);
  const m = await page.evaluate(() => window.__world.act("car", "model"));
  console.log(`built: ${JSON.stringify(m)}`);
  // (the painted body's bounds, mirrors not counted, as the makers' sheets give width "without mirrors")
  expect(Math.abs(m.length - FIGURES.length)).toBeLessThan(TOL);
  expect(Math.abs(m.width - FIGURES.width)).toBeLessThan(TOL);
  expect(Math.abs(m.height - FIGURES.height)).toBeLessThan(TOL);
  // (the wheels' centres from their tyres' drawn bounds)
  expect(Math.abs(m.wheelbase - FIGURES.wheelbase)).toBeLessThan(TOL);
  expect(Math.abs(m.trackFront - FIGURES.trackFront)).toBeLessThan(TOL);
  expect(Math.abs(m.trackRear - FIGURES.trackRear)).toBeLessThan(TOL);
  // every part a real saloon has, outside and in the cabin, is in the model
  for (const part of ["car:paint", "car:glass", "car:bonnet", "car:mirror", "car:wiper", "car:plate", "car:shadow", "car:wheel:front:left",
    "car:lamp:head", "car:lamp:drl", "car:lamp:tail", "car:lamp:brake3", "car:lamp:reverse", "car:lamp:marker-front", "car:lamp:marker-rear", "car:lamp:plate",
    "car:screen", "car:steering-wheel", "car:stalk-lights", "car:stalk-wipers", "car:rear-view-mirror", "car:vent", "car:shifter", "car:gear",
    "car:cup-holder", "car:console", "car:door-panel", "car:window-switch", "car:seat", "car:hazard-button", "car:pedal-brake", "car:a-pillar", "car:headlining"]) {
    expect(m.parts, part).toContain(part);
  }
  // the plates: our made-up text, never a real California plate's (seven characters at most, sequential or personalised)
  expect(m.plate).toBe("CAWORLD1");
  expect(m.plate.length).toBeGreaterThan(7);
});

test("the wheels turn with the distance driven and the front two steer with the steering; the steering wheel turns 14 times as far", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=5");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = { spin: [], steer: [] };
    w.act("car", "command", "drive", { mph: 20 });
    w.advance(4);
    // (the distance from where the car is drawn, a tenth of a second at a time)
    const a = w.act("car", "model");
    let metres = 0, last = w.act("car", "state").car;
    for (let i = 0; i < 40; i++) { w.advance(0.1); const c = w.act("car", "state").car; metres += Math.hypot(c.x - last.x, c.z - last.z); last = c; }
    const b = w.act("car", "model");
    out.spin = { turned: b.wheelTurn - a.wheelTurn, metres, radius: a.wheelRadius };
    w.act("car", "command", "turn", { direction: "right" });
    for (let i = 0; i < 600; i++) {
      w.advance(0.1);
      const m = w.act("car", "model"), st = w.act("car", "state");
      if (Math.abs(st.steerRad) > 0.05) out.steer.push([st.steerRad, m.frontSteer, m.steeringWheel]);
      if (st.turnsTaken.length) break;
    }
    return out;
  });
  console.log(`wheels: ${JSON.stringify(r.spin)}; steering samples ${r.steer.length}`);
  // (an arc of the tyre's radius times the angle turned is the distance driven, within 3 percent)
  expect(r.spin.metres).toBeGreaterThan(10);
  expect(Math.abs(r.spin.turned * r.spin.radius - r.spin.metres) / r.spin.metres).toBeLessThan(0.03);
  expect(r.steer.length).toBeGreaterThan(5);
  for (const [steer, front, wheel] of r.steer) {
    expect(front[0]).toBeCloseTo(steer, 3); expect(front[1]).toBeCloseTo(steer, 3);
    expect(wheel).toBeCloseTo(-steer * 14, 2);
  }
});

test("the lamps light by their state and are dark otherwise; the stalks and the hazard button move with them", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=6");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = { wrong: [], seen: {}, stalk: 0, button: false };
    // each drawn lamp against the state it shows (the car's own lamps state), every tenth of a second
    const pairs = [["head", "head"], ["brakeHigh", "brake"], ["left", "left"], ["right", "right"], ["reverse", "reverse"], ["fog", "fog"]];
    const look = () => {
      const m = w.act("car", "model"), st = w.act("car", "state").lamps;
      for (const [mesh, state] of pairs) {
        const on = !!m.lit[mesh];
        if (on !== !!st[state]) out.wrong.push([mesh, on, st[state]]);
        out.seen[mesh] = (out.seen[mesh] || 0) | (on ? 2 : 1);
      }
      if (st.head && !(m.lit.tail && m.lit.plate && m.lit.marker)) out.wrong.push(["tail, plate and markers with the headlights", m.lit]);
      out.stalk = Math.max(out.stalk, m.stalks.lights); out.button ||= m.hazardLit;
    };
    const run = (s) => { for (let i = 0; i < s * 10; i++) { w.advance(0.1); look(); } };
    run(1);
    await w.act("car", "tool", "set_headlights", { mode: "on" }); run(1);
    await w.act("car", "tool", "set_hazards", { on: true }); run(2);
    await w.act("car", "tool", "set_hazards", { on: false });
    await w.act("car", "tool", "set_fog_lights", { on: true }); run(1);
    await w.act("car", "tool", "set_fog_lights", { on: false });
    w.act("car", "command", "drive", { mph: 20 }); run(6);
    w.act("car", "command", "stop"); run(5);
    w.act("car", "command", "drive", { mph: 15 }); w.act("car", "command", "turn", { direction: "right" });
    for (let i = 0; i < 1200 && !w.act("car", "state").turnsTaken.length; i++) { w.advance(0.1); look(); }
    out.turned = w.act("car", "state").turnsTaken.length;
    await w.act("car", "tool", "set_headlights", { mode: "off" }); run(1);
    await w.act("car", "tool", "set_wipers", { mode: "high" }); w.advance(0.5);
    out.wiperStalk = w.act("car", "model").stalks.wipers;
    return out;
  });
  console.log(JSON.stringify(r).slice(0, 800));
  expect(r.wrong.slice(0, 5)).toEqual([]);
  // (each lamp seen both lit and dark on the way: seen 3)
  for (const lamp of ["head", "brakeHigh", "left", "right", "fog"]) expect(r.seen[lamp], lamp).toBe(3);
  expect(r.seen.reverse & 1).toBe(1);
  expect(r.button).toBe(true);
  expect(r.turned).toBe(1);
  expect(r.stalk).toBeGreaterThan(0.1); // (the left stalk pushed up for a right turn)
  expect(r.wiperStalk).toBeLessThan(-0.1);
});

test("the mirrors show the road behind; the big screen lies wholly in the cabin's picture, nothing in front of it", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=7");
  expect((await startCar(page, "market-4th", 10)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = {};
    w.act("car", "view", "cabin"); w.act("car", "command", "drive", { mph: 15 });
    w.advance(3); await w.settle(); w.picture(0.6);
    out.m1 = w.act("car", "mirrorPicture");
    out.view = w.act("car", "inView");
    w.advance(6); await w.settle(); w.picture(0.6);
    out.m2 = w.act("car", "mirrorPicture");
    // the mirrors' camera looks back: what it sees is behind the car (its looking direction against the car's heading)
    out.looksBack = w.act("car", "model").mirrorLooksBack;
    return out;
  });
  console.log(`mirror ${JSON.stringify(r.m1)} then ${JSON.stringify(r.m2)}; in view ${JSON.stringify(r.view)}`);
  // (a picture, not a blank: its pixels vary; and it changes as the road behind does)
  expect(r.m1.std).toBeGreaterThan(6);
  expect(r.m1.hash).not.toBe(r.m2.hash);
  expect(r.looksBack).toBeLessThan(-0.9);
  // (C10: no cluster behind the wheel, the big screen its place; the climate's knobs gone to it)
  for (const name of ["screen", "rearViewMirror"]) {
    const v = r.view[name];
    expect(v.inside, name).toBe(true); // (all four corners inside the picture)
    expect(v.unhidden, name).toBe(true); // (and the first thing a ray from the eye to each corner meets)
  }
});

test("night: the world dimmed in the car's views, the lamps and the screens bright through it, the headlights' pool ahead; the wipers sweep the rain", async ({ page }) => {
  test.setTimeout(600_000);
  await open(page, "clock=manual&seed=8");
  expect((await startCar(page, "oakland", 5)).ok).toBe(true);
  const r = await page.evaluate(async () => {
    const w = window.__world, out = {};
    w.act("car", "view", "chase"); w.advance(0.5); await w.settle();
    const day = w.act("car", "brightness");
    w.act("car", "weather", { rain: 0.7, dark: true, tempC: 9 });
    await w.act("car", "tool", "set_wipers", { mode: "low" });
    w.act("car", "command", "drive", { mph: 15 });
    w.advance(3); await w.settle();
    const night = w.act("car", "brightness");
    out.day = day; out.night = night; out.model = w.act("car", "model");
    const angles = []; for (let i = 0; i < 20; i++) { w.advance(0.1); angles.push(w.act("car", "meshes").wipers[0]); }
    out.sweep = [Math.min(...angles), Math.max(...angles)];
    return out;
  });
  console.log(JSON.stringify({ day: r.day, night: r.night, sweep: r.sweep }));
  expect(r.model.night).toBe(true);
  expect(r.model.lit.head).toBe(true); // (auto: on in the dark and in rain)
  // (the picture as a whole far darker, as the screen shows it: the tint multiplies the colours before their sRGB
  // curve; and what gives light stands out of it, its brightest pixels well over the picture's mean)
  expect(r.night.scene).toBeLessThan(r.day.scene * 0.6);
  expect(r.night.lamps).toBeGreaterThan(0.6);
  expect(r.night.lamps).toBeGreaterThan(r.night.scene * 2.5);
  expect(r.model.pool).toBe(true);
  expect(r.sweep[1] - r.sweep[0]).toBeGreaterThan(0.8);
});
