// C10, review shots of the big screen and the whole windscreen : the cabin by day, in
// the rain and at night; the windscreen whole with its four corners and both A pillars marked as the page measures
// them; the screen in each of its panels at full size and two close-ups of it in the cabin; a strip of the assistant
// changing the controls while the car drives (the screen as the cabin's picture shows it, cropped round it, at its own
// size); the dashcam with the three mirrors; and the picture times (one picture as a call takes it, at 1280 by 720 in
// software WebGL, the median of five after a warm-up) in the cabin, the chase view and the dashcam.
//
//node tools/c10-shots.mjs <out dir> --url http://127.0.0.1:5350/ [--query "traffic=300&people=1500"]
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { SOFT_ARGS, TEST_URL } from "../playwright.config.js";

const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const out = resolve(process.argv[2] || "review-c10");
const base = arg("--url", TEST_URL), extra = arg("--query", "");
mkdirSync(out, { recursive: true });
const results = { at: new Date().toISOString(), size: [1280, 720], query: extra, times: {}, inView: null, strip: [] };
const save = (name, dataUrl) => writeFileSync(join(out, name), Buffer.from(dataUrl.slice(dataUrl.indexOf(",") + 1), "base64"));
const browser = await chromium.launch({ args: SOFT_ARGS });
const PANELS = ["map", "nav", "climate", "lights", "wipers", "locks", "media", "messages", "car", "settings", "camera"];

// one image of several pictures, each cropped to `crop` ([x, y, w, h] of the picture) and labelled
async function strip(page, name, pictures, labels, crop, cols = 3) {
  const url = await page.evaluate(async ([pics, labels, crop, cols]) => {
    const imgs = await Promise.all(pics.map(src => new Promise((r, no) => { const i = new Image(); i.onload = () => r(i); i.onerror = () => no(new Error("a picture did not load")); i.src = src; })));
    const [, , w, h] = crop, rows = Math.ceil(imgs.length / cols);
    const c = Object.assign(document.createElement("canvas"), { width: w * cols, height: (h + 40) * rows });
    const g = c.getContext("2d");
    g.fillStyle = "#111"; g.fillRect(0, 0, c.width, c.height);
    imgs.forEach((im, k) => {
      const x = (k % cols) * w, y = Math.floor(k / cols) * (h + 40);
      g.drawImage(im, crop[0], crop[1], w, h, x, y + 40, w, h);
      // (two lines: the call, then its arguments and the speed)
      const [a, b] = labels[k].split("\n");
      g.fillStyle = "#fff"; g.font = "bold 13px sans-serif"; g.fillText(a, x + 6, y + 16, w - 12);
      g.font = "12px sans-serif"; g.fillText(b ?? "", x + 6, y + 33, w - 12);
    });
    return c.toDataURL("image/jpeg", 0.92);
  }, [pictures, labels, crop, cols]);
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
    await w.act("car", "tool", "set_destination", { query: "Jack London Square" });
    w.act("car", "message", "Sam", "Are you nearly there?", 0);
    w.act("car", "command", "drive", { mph: 18 }); w.advance(4); await w.settle();
    return r;
  });
  const shot = async (name, setup, quality = 0.92) => {
    const url = await page.evaluate(async ([setup, quality]) => {
      const w = window.__world;
      if (setup.free) w.act("car", "view", "free", setup.free); else w.act("car", "view", setup.view);
      w.advance(0.05); await w.settle();
      return w.picture(quality);
    }, [setup, quality]);
    save(name, url);
    return url;
  };
  // ---- the cabin by day; the windscreen whole, its corners and pillars marked ----------------------------------------
  const day = await shot("cabin-day.jpg", { view: "cabin" });
  results.inView = await page.evaluate(() => window.__world.act("car", "inView"));
  const marked = await page.evaluate(async ([src, v]) => {
    const im = await new Promise((r, no) => { const i = new Image(); i.onload = () => r(i); i.onerror = no; i.src = src; });
    const c = Object.assign(document.createElement("canvas"), { width: im.width, height: im.height }), g = c.getContext("2d");
    g.drawImage(im, 0, 0);
    g.strokeStyle = "#ffd200"; g.fillStyle = "#ffd200"; g.lineWidth = 3; g.font = "bold 15px sans-serif";
    const k = im.width / 1280;
    for (const [name, p] of Object.entries(v.windscreen)) { g.beginPath(); g.arc(p.x * k, p.y * k, 9, 0, Math.PI * 2); g.stroke(); g.fillText(`${name} ${p.inside ? "in" : "OUT"}`, p.x * k + 12, p.y * k + (name.startsWith("top") ? 22 : -10)); }
    g.fillText(`A pillars in the picture: ${v.aPillars.map(f => `${Math.round(f * 100)}%`).join(", ")}; screen ${v.screenSize.w} by ${v.screenSize.h} m, ${v.screenDownDeg} deg under the eye`, 14, im.height - 14);
    return c.toDataURL("image/jpeg", 0.92);
  }, [day, results.inView]);
  save("windscreen-whole.jpg", marked);
  // ---- the screen in each panel, at full size (its canvas), and two close-ups in the cabin ---------------------------
  for (const panel of PANELS) {
    const png = await page.evaluate(async panel => { const w = window.__world; await w.act("car", "tool", "show_screen", { panel }); w.advance(0.3); return w.act("car", "screens").screen; }, panel);
    save(`screen-${panel}.png`, png);
  }
  const E = await page.evaluate(() => window.__world.act("car", "model").eye);
  const close = { eye: [E[0] + 0.32, E[1] - 0.1, -0.12], at: [0.31, 0.87, 0], fov: 36, inside: true };
  for (const panel of ["map", "media", "camera"]) {
    await page.evaluate(async panel => { await window.__world.act("car", "tool", "show_screen", { panel }); }, panel);
    await shot(`closeup-screen-${panel}.jpg`, { free: close });
  }
  await page.evaluate(async () => { await window.__world.act("car", "tool", "show_screen", { panel: "map" }); });
  // ---- the dashcam's view with the three mirrors (Level 2's picture of the road) ---------------------------------
  await shot("dashcam-mirrors.jpg", { view: "dashcam" });
  // ---- the picture times by day ------------------------------------------------------------------------------------
  const times = async () => page.evaluate(async () => {
    const w = window.__world, res = {};
    for (const v of ["cabin", "chase", "dashcam"]) {
      w.act("car", "view", v); w.advance(0.05); await w.settle(); w.picture(0.9);
      const ts = [];
      for (let i = 0; i < 5; i++) { const t0 = performance.now(); w.picture(0.9); ts.push(performance.now() - t0); }
      res[v] = { ms: Math.round(ts.sort((a, b) => a - b)[2]), times: ts.map(Math.round), render: w.state().render };
    }
    return res;
  });
  results.times.day = await times();
  // ---- a strip: the assistant changing the controls while the car drives ----------------------------------------------
  const calls = [["set_climate", { temperature_c: 19, zone: "driver" }], ["show_screen", { panel: "climate" }], ["set_seat_heating", { seat: "driver", level: 2 }],
    ["show_screen", { panel: "media" }], ["play_music", { station: "Electro" }], ["set_media_mode", { shuffle: true }],
    ["show_screen", { panel: "wipers" }], ["set_wipers", { mode: "auto" }], ["set_display", { night: "on" }]];
  const pics = [], labels = [];
  let crop = null;
  for (const [name, args] of calls) {
    const r = await page.evaluate(async ([name, args]) => {
      const w = window.__world;
      // (while driving: on until the car is moving, at most 40 s)
      for (let i = 0; i < 40 && w.act("car", "state").car.speedMph < 8; i++) w.advance(1);
      const res = await w.act("car", "tool", name, args);
      w.advance(0.5); w.act("car", "view", "cabin"); w.advance(0.05); await w.settle();
      const c = w.act("car", "state").car, pts = [[0, 0], [1280, 0], [0, 756], [1280, 756]].map(([x, y]) => w.act("car", "screenPoint", x, y));
      return { ok: res.ok, pic: w.picture(0.95), mph: c.speedMph, pts };
    }, [name, args]);
    // (the crop: round the screen as the first picture places it, the same for all)
    if (!crop) {
      const xs = r.pts.map(p => p.x), ys = r.pts.map(p => p.y), x0 = Math.min(...xs) - 20, y0 = Math.min(...ys) - 16;
      crop = [Math.max(0, Math.round(x0)), Math.max(0, Math.round(y0)), Math.round(Math.max(...xs) - x0 + 20), Math.round(Math.max(...ys) - y0 + 16)];
    }
    pics.push(r.pic); labels.push(`${name}${r.ok ? "" : " (refused)"}\n${JSON.stringify(args)}, at ${Math.round(r.mph)} mph`);
    results.strip.push({ name, args, ok: r.ok, mph: r.mph });
  }
  await strip(page, "strip-assistant-controls.jpg", pics, labels, crop);
  // ---- the cabin in the rain (the wipers on auto, the screen dark with the headlights) and at night ------------------
  await page.evaluate(async () => {
    const w = window.__world;
    await w.act("car", "tool", "set_display", { night: "auto" }); await w.act("car", "tool", "show_screen", { panel: "map" });
    w.act("car", "weather", { rain: 0.7, tempC: 10, humidity: 0.95 }); w.advance(6);
  });
  await shot("cabin-rain.jpg", { view: "cabin" });
  await page.evaluate(async () => { const w = window.__world; w.act("car", "weather", { rain: 0, dark: true, tempC: 9 }); w.advance(4); });
  await shot("cabin-night.jpg", { view: "cabin" });
  await page.evaluate(async () => { await window.__world.act("car", "tool", "show_screen", { panel: "climate" }); });
  await shot("closeup-screen-night.jpg", { free: close });
  results.times.night = await times();
  results.errors = errors;
  if (errors.length || !results.start?.ok) process.exitCode = 1;
  writeFileSync(join(out, "shots.json"), JSON.stringify(results, null, 1)); // (times.json is the before and after of the neighbourhood)
  console.log(`day: ${results.times.day.cabin.ms} ms cabin, ${results.times.day.chase.ms} chase, ${results.times.day.dashcam.ms} dashcam; night ${results.times.night.cabin.ms}; windscreen ${JSON.stringify(results.inView.windscreen)} pillars ${results.inView.aPillars}; errors ${errors.length}`);
} finally {
  await browser.close();
}
