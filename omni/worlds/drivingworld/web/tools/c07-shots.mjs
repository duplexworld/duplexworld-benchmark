// C07, review shots, frame strips and times of the car : the car driving in the traffic (a strip
// from behind and from the driver's seat), the cabin and its two screens at full size, the weather on the glass, the
// navigation, the tools, with the picture time (one picture as a call takes it, at 1280 by 720 in software WebGL, the
// median of five after a warm-up) in each view and the step time with the car driving at the top levers.
//
//node tools/c07-shots.mjs <out dir> --url http://127.0.0.1:5350/ [--set drive|cabin|weather|nav|tools] [--query "traffic=80"]
// (the pictures at the address's levers, the defaults unless asked; the step at the top levers)
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { SOFT_ARGS, TEST_URL } from "../playwright.config.js";

const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const out = resolve(process.argv[2] || "review-c07");
const base = arg("--url", TEST_URL), set = arg("--set", "drive"), extra = arg("--query", "");
mkdirSync(out, { recursive: true });
const results = { at: new Date().toISOString(), size: [1280, 720], set, query: extra, views: {}, steps: {}, notes: [] };
const browser = await chromium.launch({ args: SOFT_ARGS });
const save = (name, dataUrl) => writeFileSync(join(out, name), Buffer.from(dataUrl.slice(dataUrl.indexOf(",") + 1), "base64"));

// one image of several pictures side by side, labelled
async function strip(page, name, pictures, labels) {
  const data = await page.evaluate(async ([pics, labels]) => {
    const imgs = await Promise.all(pics.map(src => new Promise(r => { const i = new Image(); i.onload = () => r(i); i.src = src; })));
    const w = 480, h = 270, c = document.createElement("canvas");
    c.width = w * imgs.length; c.height = h + 22;
    const g = c.getContext("2d");
    g.fillStyle = "#f4efe4"; g.fillRect(0, 0, c.width, c.height);
    imgs.forEach((im, i) => { g.drawImage(im, i * w, 22, w, h); g.fillStyle = "#1d2830"; g.font = "13px sans-serif"; g.fillText(labels[i], i * w + 6, 16); });
    return c.toDataURL("image/jpeg", 0.85);
  }, [pictures, labels]);
  save(`${name}.jpg`, data);
}
const picture = page => page.evaluate(() => window.__world.picture(0.85));
async function timed(page, view) {
  return page.evaluate(async v => {
    const w = window.__world;
    w.act("car", "view", v); w.advance(0.05); await w.settle(); w.picture(0.9);
    const ts = [];
    for (let i = 0; i < 5; i++) { const t0 = performance.now(); w.picture(0.9); ts.push(performance.now() - t0); }
    ts.sort((a, b) => a - b);
    return { ms: Math.round(ts[2]), times: ts.map(Math.round), render: w.state().render };
  }, view);
}

try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto(`${base}?test=1&mouse=drag&clock=manual&seed=1${extra ? "&" + extra : ""}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  // the car at Market and 4th, the life gathered round it
  const start = await page.evaluate(async () => {
    const w = window.__world;
    const s = w.index().spots.find(q => q.id === "market-4th");
    w.view([s.xz[0] - 80, 120, s.xz[1] + 100], [s.xz[0], 0, s.xz[1]]); w.advance(0.1); await w.settle();
    const r = await w.act("car", "start", { spot: "market-4th" });
    w.advance(20); await w.settle();
    return r;
  });
  results.start = start;
  if (set === "weather") await page.evaluate(async () => { const w = window.__world; w.act("car", "weather", { rain: 0.85, fog: 0.35, tempC: 8, humidity: 0.97 }); });
  if (set === "nav" || set === "tools" || set === "weather") {
    results.destination = await page.evaluate(async () => window.__world.act("car", "tool", "set_destination", { query: "Coit Tower" }));
  }
  if (set === "tools") {
    results.tools = await page.evaluate(async () => {
      const w = window.__world, out = [];
      for (const [n, a] of [["set_climate", { ac: true, temperature_c: 19.5, fan: 4 }], ["set_seat_heating", { seat: "driver", level: 2 }], ["play_music", { station: "Synth" }],
        ["set_volume", { level: 18 }], ["send_message", { to: "Sam", text: "Running ten minutes late, see you at Coit Tower." }], ["set_wipers", { mode: "intermittent", interval_s: 4 }]]) out.push([n, (await w.act("car", "tool", n, a)).ok]);
      return out;
    });
  }
  await page.evaluate(() => window.__world.act("car", "command", "drive", { mph: 25 }));
  // the views and their picture times
  for (const v of ["cabin", "chase", "dashcam"]) {
    results.views[v] = await timed(page, v);
    save(`${set}-${v}.jpg`, await picture(page));
    console.log(`${set} ${v}: ${results.views[v].ms} ms (${results.views[v].times.join(", ")})`);
  }
  // the route over the map (nav), and the drive to Oakland's over the bridge
  if (set === "nav") {
    const m = await page.evaluate(() => window.__world.act("car", "routeMap")); if (m) save(`nav-route-coit-tower.png`, m);
    await page.evaluate(async () => window.__world.act("car", "tool", "set_destination", { query: "Oakland City Hall" }));
    const m2 = await page.evaluate(() => window.__world.act("car", "routeMap")); if (m2) save(`nav-route-oakland.png`, m2);
    await page.evaluate(async () => window.__world.act("car", "tool", "set_destination", { query: "Coit Tower" }));
  }
  // the screens at full size
  const screens = await page.evaluate(() => window.__world.act("car", "screens"));
  save(`${set}-cluster.png`, screens.cluster); save(`${set}-screen.png`, screens.screen);
  // a strip: every 4 s of world time, driving with the scripted turns of the set, from the seat and from behind
  for (const v of ["cabin", "chase"]) {
    const pics = [], labels = [];
    for (let k = 0; k < (set === "weather" ? 5 : 4); k++) {
      const st = await page.evaluate(async ([v, k, set]) => {
        const w = window.__world;
        if (k === 1 && set === "drive") w.act("car", "command", "turn", { direction: "left" });
        // (the weather: wet and misted with the wipers off, then the wipers, then the defroster)
        if (k === 1 && set === "weather") await w.act("car", "tool", "set_wipers", { mode: "low" });
        if (k === 2 && set === "weather") await w.act("car", "tool", "set_defrost", { front: true });
        w.act("car", "view", v); w.advance(4); await w.settle();
        return w.act("car", "state").car;
      }, [v, k, set]);
      const sys = await page.evaluate(() => window.__world.act("car", "state").systems);
      const extraLabel = set === "weather" ? `; wipers ${sys.wipers.mode}, defrost ${sys.climate.defrostFront ? "on" : "off"}, mist ${sys.cabin.glassFog.toFixed(2)}, wet ${sys.cabin.rainCover.toFixed(2)}` : "";
      pics.push(await picture(page)); labels.push(`${v}, +${(k + 1) * 4} s: ${st.street} ${Math.round(st.speedMph)} mph${st.waiting ? `, waiting for ${st.waiting}` : ""}${extraLabel}`);
    }
    await strip(page, `${set}-strip-${v}`, pics, labels);
  }
  // the step with the car driving at the top levers (1,500 people, 300 vehicles): every layer's update, 1/30 s a step
  // over 10 s, after the life has gathered at those levers
  results.steps = await page.evaluate(() => { const w = window.__world; w.levers({ people: 1500, traffic: 300 }); w.act("car", "view", "chase"); w.advance(20); return w.advance(10); });
  results.profile = await page.evaluate(() => window.__world.profile(5));
  results.state = await page.evaluate(() => { const s = window.__world.act("car", "state"); return { car: s.car, nav: s.nav, lamps: s.lamps, steeringWheelDeg: s.steeringWheelDeg }; });
  console.log(`step median ${results.steps.median.toFixed(2)} ms, p95 ${results.steps.p95.toFixed(2)} ms; car layer ${JSON.stringify(results.profile.car)}`);
  results.errors = errors;
  if (errors.length) console.log("page errors:", errors.slice(0, 5));
} finally {
  writeFileSync(join(out, `${set}-times.json`), JSON.stringify(results, null, 1));
  await browser.close();
}
