// C09, review shots of the car in detail : the car from the front, the side and three
// quarters behind, the chase view, the cabin by day, the cabin at night in the rain with its lights on, close-ups of
// the cluster, the centre screen and the steering wheel, and a strip of the wheels steering and the wipers sweeping;
// with the picture times (one picture as a call takes it, at 1280 by 720 in software WebGL, the median of five after
// a warm-up) in the cabin and the chase view, and what the car's detail costs (the same pictures with the car hidden).
//
//node tools/c09-shots.mjs <out dir> --url http://127.0.0.1:5350/ [--query "traffic=300&people=1500"]
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { SOFT_ARGS, TEST_URL } from "../playwright.config.js";

const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const out = resolve(process.argv[2] || "review-c09");
const base = arg("--url", TEST_URL), extra = arg("--query", "");
mkdirSync(out, { recursive: true });
const results = { at: new Date().toISOString(), size: [1280, 720], query: extra, times: {}, cost: {}, model: null };
const save = (name, dataUrl) => writeFileSync(join(out, name), Buffer.from(dataUrl.slice(dataUrl.indexOf(",") + 1), "base64"));
const browser = await chromium.launch({ args: SOFT_ARGS });

// one image of several pictures side by side, labelled
async function strip(page, name, pictures, labels) {
  const url = await page.evaluate(async ([pics, labels]) => {
    const imgs = await Promise.all(pics.map(src => new Promise((r, no) => { const i = new Image(); i.onload = () => r(i); i.onerror = () => no(new Error("a picture did not load")); i.src = src; })));
    const w = 640, h = 360, cols = 3, rows = Math.ceil(imgs.length / cols);
    const c = Object.assign(document.createElement("canvas"), { width: w * cols, height: h * rows });
    const g = c.getContext("2d");
    imgs.forEach((im, k) => {
      const x = (k % cols) * w, y = Math.floor(k / cols) * h;
      g.drawImage(im, x, y, w, h);
      g.fillStyle = "rgba(0,0,0,0.6)"; g.fillRect(x, y, w, 26); g.fillStyle = "#fff"; g.font = "15px sans-serif"; g.fillText(labels[k], x + 8, y + 18);
    });
    return c.toDataURL("image/jpeg", 0.88);
  }, [pictures, labels]);
  save(name, url);
}

try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto(`${base}?test=1&mouse=drag&clock=manual&seed=1${extra ? "&" + extra : ""}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  results.start = await page.evaluate(async () => {
    const w = window.__world;
    const s = w.index().spots.find(q => q.id === "oakland");
    w.view([s.xz[0] - 80, 120, s.xz[1] + 100], [s.xz[0], 0, s.xz[1]]); w.advance(0.1); await w.settle();
    const r = await w.act("car", "start", { x: s.xz[0], z: s.xz[1] });
    w.advance(10); await w.settle();
    return r;
  });
  results.model = await page.evaluate(() => window.__world.act("car", "model"));
  const shot = async (name, setup, quality = 0.9) => {
    const url = await page.evaluate(async ([setup, quality]) => {
      const w = window.__world;
      if (setup.free) w.act("car", "view", "free", setup.free); else w.act("car", "view", setup.view);
      w.advance(0.05); await w.settle();
      return w.picture(quality);
    }, [setup, quality]);
    save(name, url);
    return url;
  };
  // ---- outside, by day: the car standing at the kerb ---------------------------------------------------------------
  const around = {
    front: { eye: [7.2, 1.25, 1.6], at: [0, 0.6, 0] }, side: { eye: [0.1, 1.05, 7.4], at: [0.1, 0.65, 0] },
    rear3q: { eye: [-5.6, 1.9, -4.1], at: [0, 0.6, 0] }, front3q: { eye: [5.3, 1.55, 3.7], at: [0, 0.6, 0] },
  };
  for (const [k, v] of Object.entries(around)) await shot(`car-${k}.jpg`, { free: { ...v, fov: 40 } });
  await shot("car-chase.jpg", { view: "chase" });
  await shot("cabin-day.jpg", { view: "cabin" });
  // ---- close-ups: the cluster, the centre screen, the steering wheel -------------------------------------------------
  const E = results.model.eye;
  await shot("closeup-cluster.jpg", { free: { eye: [E[0] + 0.2, E[1] - 0.07, E[2]], at: [E[0] + 0.6, E[1] - 0.17, E[2]], fov: 30, inside: true } });
  await shot("closeup-screen.jpg", { free: { eye: [E[0] + 0.18, E[1] - 0.15, -0.12], at: [E[0] + 0.56, E[1] - 0.28, -0.03], fov: 34, inside: true } });
  await shot("closeup-wheel.jpg", { free: { eye: [E[0] - 0.05, E[1] - 0.12, E[2]], at: [E[0] + 0.45, E[1] - 0.4, E[2]], fov: 42, inside: true } });
  // ---- the picture times, by day, and what the car's detail costs (the same with the car hidden) ---------------------
  const times = async label => page.evaluate(async label => {
    const w = window.__world, res = {};
    for (const v of ["cabin", "chase"]) {
      w.act("car", "view", v); w.advance(0.05); await w.settle(); w.picture(0.9);
      const ts = [];
      for (let i = 0; i < 5; i++) { const t0 = performance.now(); w.picture(0.9); ts.push(performance.now() - t0); }
      res[v] = { ms: Math.round(ts.sort((a, b) => a - b)[2]), times: ts.map(Math.round), render: w.state().render };
    }
    return res;
  }, label);
  results.times.day = await times("day");
  await page.evaluate(() => window.__world.act("car", "drawn", false));
  results.cost.withoutCar = await times("without the car");
  await page.evaluate(() => window.__world.act("car", "drawn", true));
  // ---- a strip: the wheels steering and the wipers sweeping, in rain, through a turn -----------------------------
  await page.evaluate(async () => {
    const w = window.__world;
    w.act("car", "weather", { rain: 0.7, tempC: 11 });
    await w.act("car", "tool", "set_wipers", { mode: "high" });
    w.act("car", "command", "drive", { mph: 12 }); w.act("car", "command", "turn", { direction: "right" });
    // (on until the turn has begun: the front wheels a few degrees round)
    for (let i = 0; i < 1800 && Math.abs(w.act("car", "state").steerRad) < 0.2; i++) w.advance(0.05);
  });
  const pics = [], labels = [];
  for (let k = 0; k < 6; k++) {
    const r = await page.evaluate(async () => {
      const w = window.__world;
      w.advance(0.25); w.act("car", "view", "free", { eye: [4.6, 1.3, 3.2], at: [0.6, 0.55, 0], fov: 38 }); w.advance(0.02); await w.settle();
      const s = w.act("car", "state"), m = w.act("car", "model");
      return { pic: w.picture(0.85), label: `front wheels ${(m.frontSteer[0] * 180 / Math.PI).toFixed(1)} deg, wiper ${(w.act("car", "meshes").wipers[0] * 180 / Math.PI).toFixed(0)} deg, ${m.lit.right ? "indicator on" : ""}` };
    });
    pics.push(r.pic); labels.push(`${((k + 1) * 0.25).toFixed(2)} s: ${r.label}`);
  }
  await strip(page, "strip-steer-wipe.jpg", pics, labels);
  // ---- night, in the rain, the lights on --------------------------------------------------------------------------
  await page.evaluate(async () => {
    const w = window.__world;
    w.act("car", "command", "stop"); w.advance(4);
    w.act("car", "weather", { rain: 0.75, dark: true, tempC: 9, humidity: 0.95 });
    await w.act("car", "tool", "set_headlights", { mode: "on" });
    await w.act("car", "tool", "set_wipers", { mode: "low" });
    w.act("car", "command", "drive", { mph: 18 }); w.advance(4);
  });
  await shot("cabin-night-rain.jpg", { view: "cabin" });
  await shot("car-chase-night-rain.jpg", { view: "chase" });
  await shot("car-rear3q-night.jpg", { free: { ...around.rear3q, fov: 40 } });
  results.times.night = await times("night");
  results.errors = errors;
  if (errors.length || !results.start?.ok) process.exitCode = 1;
  writeFileSync(join(out, "times.json"), JSON.stringify(results, null, 1));
  console.log(`day: ${JSON.stringify(results.times.day.cabin.ms)} ms cabin, ${results.times.day.chase.ms} ms chase; without the car ${results.cost.withoutCar.cabin.ms} and ${results.cost.withoutCar.chase.ms}; night ${results.times.night.cabin.ms} and ${results.times.night.chase.ms}; errors ${errors.length}`);
} finally {
  await browser.close();
}
