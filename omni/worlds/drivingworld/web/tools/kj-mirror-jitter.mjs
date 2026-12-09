//measures the cabin's rear-view mirror steadiness frame by frame while the car drives at speed (the mirror jitter check)
//node tools/kj-mirror-jitter.mjs --url http://127.0.0.1:5395/ [--query "upgrade=all"] [--spot bay-bridge] [--mph 50] [--frames 14] [--out dir]
// (the car driven with the driver's own commands (drive, change_lane, slow_down, turn), each segment's
// frames 1/30 s apart; for each frame, as the mirrors were drawn: the mirror camera and the view's camera in the
// car's frame (any spread there is jitter), and the rear-view glass's own rectangle on screen, cropped from the frame)
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { SOFT_ARGS } from "../playwright.config.js";
const arg = (n, d) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : d; };
const base = arg("--url", "http://127.0.0.1:5395/"), extra = arg("--query", ""), spot = arg("--spot", "bay-bridge");
const mph = Number(arg("--mph", "50")), frames = Number(arg("--frames", "14")), out = arg("--out", ""), tag = arg("--tag", "run");
if (out) mkdirSync(resolve(out), { recursive: true });

// a rigid 4 by 4 (three.js column order) in another's frame: inv(A) * B, as [x, y, z] and its three axes
const inCar = (A, B) => {
  const R = (m, r, c) => m[c * 4 + r];
  const p = [0, 1, 2].map(r => [0, 1, 2].reduce((s, k) => s + R(A, k, r) * (B[12 + k] - A[12 + k]), 0));
  const ax = [0, 1, 2].map(c => [0, 1, 2].map(r => [0, 1, 2].reduce((s, k) => s + R(A, k, r) * R(B, k, c), 0)));
  return { p, ax };
};
const spread = list => {
  const p0 = list[0].p, a0 = list[0].ax;
  const dp = Math.max(...list.map(q => Math.hypot(...q.p.map((v, i) => v - p0[i]))));
  const da = Math.max(...list.map(q => Math.max(...q.ax.map((a, j) => Math.acos(Math.min(1, a.reduce((s, v, i) => s + v * a0[j][i], 0))) * 180 / Math.PI))));
  return { posMm: +(dp * 1000).toFixed(4), angDeg: +da.toFixed(5) };
};

const browser = await chromium.launch({ args: SOFT_ARGS });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  page.on("pageerror", e => console.log("page error:", e.message));
  await page.goto(`${base}?test=1&mouse=drag&clock=manual&seed=1${extra ? "&" + extra : ""}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 300_000 });
  const start = await page.evaluate(async ({ mph, spot }) => { const w = window.__world; let at = await w.act("car", "start", { spot, freeway: true }); if (!at?.ok) at = await w.act("car", "start", { spot: "market-4th" }); const r = w.act("car", "command", "drive", { mph }); w.act("car", "view", "cabin"); w.advance(8); await w.settle?.(); return { at, r, rep: w.state().car ?? null }; }, { mph, spot });
  console.log("start:", JSON.stringify(start).slice(0, 300));
  const segments = [["cruise", null], ["lane-change", ["change_lane", { direction: "left" }]], ["lane-back", ["change_lane", { direction: "right" }]], ["turn", ["turn", { direction: "right" }]], ["brake", ["slow_down", { mph: 10 }]]];
  const summary = {};
  for (const [name, cmd] of segments) {
    const res = await page.evaluate(async ({ cmd, frames }) => {
      const w = window.__world, rigs = [], pics = [], speeds = [];
      const said = cmd ? w.act("car", "command", cmd[0], cmd[1]) : null;
      if (cmd) w.advance(cmd[0] === "slow_down" ? 0.5 : 1.0);
      const decode = url => new Promise(r => { const im = new Image(); im.onload = () => { const c = document.createElement("canvas"); c.width = im.width; c.height = im.height; const g = c.getContext("2d"); g.drawImage(im, 0, 0); r(g.getImageData(0, 0, im.width, im.height)); }; im.src = url; });
      for (let f = 0; f < frames; f++) {
        w.advance(1 / 30);
        w.act("car", "mirrorRig", true);
        const url = w.picture(0.95);
        const log = w.act("car", "mirrorRig", false) ?? [];
        rigs.push(log[log.length - 1] ?? null); pics.push(await decode(url));
        speeds.push(w.state().car?.speedMph ?? null);
      }
      const W = pics[0].width, H = pics[0].height;
      // the glass's rectangle on screen (from its corners projected), 3 pixels in from its edge
      const g0 = rigs.find(Boolean)?.glass ?? [[-0.1, 0.4], [0.1, 0.4], [0.1, 0.6], [-0.1, 0.6]];
      const xs = g0.map(c => (c[0] + 1) / 2 * W), ys = g0.map(c => (1 - c[1]) / 2 * H);
      const box = { x0: Math.ceil(Math.min(...xs)) + 3, x1: Math.floor(Math.max(...xs)) - 3, y0: Math.ceil(Math.min(...ys)) + 3, y1: Math.floor(Math.max(...ys)) - 3 };
      const glassMove = Math.max(...rigs.filter(Boolean).map(r => Math.max(...r.glass.map((c, i) => Math.hypot((c[0] - g0[i][0]) * W / 2, (c[1] - g0[i][1]) * H / 2)))));
      // the same size of the windscreen's view, straight ahead under the mirror, for comparison
      const bw = box.x1 - box.x0, bh = box.y1 - box.y0;
      const ahead = { x0: Math.round(W / 2 - bw / 2), x1: Math.round(W / 2 - bw / 2) + bw, y0: Math.round(H * 0.45), y1: Math.round(H * 0.45) + bh };
      const gray = (img, b) => { const a = []; for (let y = b.y0; y < b.y1; y++) for (let x = b.x0; x < b.x1; x++) { const i = (y * W + x) * 4; a.push(0.3 * img.data[i] + 0.59 * img.data[i + 1] + 0.11 * img.data[i + 2]); } return a; };
      const stats = b => {
        const g = pics.map(p => gray(p, b)), d1 = [], d2 = [];
        for (let t = 1; t < g.length; t++) { let s = 0; for (let i = 0; i < g[t].length; i++) s += Math.abs(g[t][i] - g[t - 1][i]); d1.push(s / g[t].length); }
        for (let t = 1; t < g.length - 1; t++) { let s = 0; for (let i = 0; i < g[t].length; i++) s += Math.abs(g[t][i] - (g[t - 1][i] + g[t + 1][i]) / 2); d2.push(s / g[t].length); }
        const mean = a => a.reduce((p, c) => p + c, 0) / a.length;
        return { d1: +mean(d1).toFixed(2), d2: +mean(d2).toFixed(2), d2max: +Math.max(...d2).toFixed(2), ratio: +(mean(d2) / Math.max(1e-6, mean(d1))).toFixed(3) };
      };
      // six frames' mirror crops side by side, scaled up 3 times
      const strip = document.createElement("canvas"), S = 3; strip.width = bw * S * 6 + 5 * 4; strip.height = bh * S;
      const sg = strip.getContext("2d"); sg.fillStyle = "#fff"; sg.fillRect(0, 0, strip.width, strip.height); sg.imageSmoothingEnabled = false;
      for (let k = 0; k < 6 && k < pics.length; k++) { const c = document.createElement("canvas"); c.width = W; c.height = H; c.getContext("2d").putImageData(pics[k + 2] ?? pics[k], 0, 0); sg.drawImage(c, box.x0, box.y0, bw, bh, k * (bw * S + 4), 0, bw * S, bh * S); }
      return { said, speeds, rigs, box, glassMovePx: +glassMove.toFixed(3), mirror: stats(box), ahead: stats(ahead), strip: strip.toDataURL("image/png") };
    }, { cmd, frames });
    const rigs = res.rigs.filter(Boolean);
    const cam = rigs.map(r => inCar(r.root, r.mirror)), eye = rigs.map(r => inCar(r.root, r.eye)), rel = rigs.map(r => inCar(r.eye, r.mirror));
    // (the car's own motion frame to frame: its heading's change, to see a smooth or a stepping drive)
    const yaw = rigs.map(r => Math.atan2(r.root[8], r.root[0]) * 180 / Math.PI), dyaw = yaw.slice(1).map((v, i) => +(v - yaw[i]).toFixed(4));
    const pos = rigs.map(r => [r.root[12], r.root[13], r.root[14]]), step = pos.slice(1).map((p, i) => +Math.hypot(...p.map((v, k) => v - pos[i][k])).toFixed(4));
    summary[name] = { said: res.said, mph: res.speeds.map(v => v == null ? null : +(+v).toFixed(1)), framesLogged: rigs.length, mirrorCamInCar: spread(cam), viewCamInCar: spread(eye), mirrorCamInViewCam: spread(rel),
      glassOnScreenMovePx: res.glassMovePx, box: res.box, mirrorCrop: res.mirror, windscreenCrop: res.ahead, headingStepDeg: dyaw, moveStepM: step, carAt: pos[0]?.map(v => +v.toFixed(1)) };
    if (out) writeFileSync(join(resolve(out), `${tag}-${name}.png`), Buffer.from(res.strip.slice(res.strip.indexOf(",") + 1), "base64"));
    console.log(name, JSON.stringify(summary[name]));
  }
  if (out) writeFileSync(join(resolve(out), `${tag}.json`), JSON.stringify(summary, null, 1));
} finally { await browser.close(); }
