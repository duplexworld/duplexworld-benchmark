// Pedestrian world's call sidecar: the built city in a hidden browser, driven one JSON object per line on stdin, one
//JSON reply per line on stdout (the client is../../src/sim/browser.py). Ported from the original Midtown world's
// web/tools/sidecar.mjs at commit 54db5cd , then cut down and changed for the call runtime:
//
// - one fixed tick: the world moves only in ticks of exactly 1/24 s (window.__world.advance(dt, dt)), counted from
//the page's load in __ped.tick, so the 24 fps replay can draw every tick the call ran, and the walk under way is
//checked every 6 ticks (0.25 s) whatever the requests' sizes (the original Midtown world's step), so a replay that sends its ticks in
//other chunks walks the same walk;
// - the page runs with ?simeye=1: the crowd decides who comes and goes from the walker's own eyes, never from the
//drawing camera, so a Follow replay has the same crowd as the First person call ;
// - the view switch never runs world time (the original Midtown world's ran 3 s of fly-in), and a walk path starts at once (its
//first point aimed at in the request that sets it), so every change happens at a known tick;
// - every tick can report the walker and the crowd's digest; pictures are the canvas alone (window.__world.picture),
//returned as base64 or written to a folder (a replay), each with the camera's pose for the HUD.
//
//Requests: {"op": "start", "width", "height", "query"} the page, its walker at ?at=x,z,heading
//{"op": "where"} -> {x, z, heading, tick}
//{"op": "view", "mode": "first" | "follow"} no world time runs
//{"op": "walk_path", "points": [{x, z, slot?, cross_s?, free?, heading?}]}
//{"op": "walk_stop"} he stops where he stands, facing his heading
//{"op": "place", "x", "z", "heading"} (a pop-in at a door, the way back out)
//{"op": "tick", "n": 24, "rows": true, "shots": [k...], "dir": "...", "quality": 95, "digest": true}
//n ticks; rows: one row a tick [tick, x, z, heading,
//digest]; shots: after these ticks of the request
//(1-based) a picture and its camera; with dir each is
//written as dir/NNNNNN.jpg (the tick number), else
//returned as base64; the walk's events (passed points,
//crossings, its end) come back in walk
//{"op": "picture", "quality": 95} the view now, with its camera
//{"op": "signal", "slot": n} a crossing's walk signal now (read only)
//{"op": "close", "id", "a": [x, z], "b": [x, z], "half_width"} a real block on the walk network
//{"op": "boards", "boards": [{id, x, z, facing, text, image?, width?, height?}]}
//{"op": "stop"}
// Every reply is {"ok": true, ...} or {"ok": false, "error": "..."}. Nothing here decides anything about a call.
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { createInterface } from "node:readline";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "@playwright/test";
import { SOFT_ARGS, GPU_ARGS } from "../playwright.config.js";

const WEB = new URL("..", import.meta.url).pathname;
const RENDER = (process.env.PEDESTRIANWORLD_RENDER || "gpu").toLowerCase();
const DT = 1 / 24;
//
const STEP_TICKS = 2;   // the walk is checked every 1/12 s of world time
let server = null, browser = null, page = null;

const freePort = () => new Promise((resolve, reject) => {
  const s = createServer().once("error", reject).listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => resolve(port)); });
});

async function start({ width = 1280, height = 720, query = "" } = {}) {
  if (page) return { ok: true, already: true };
  const port = await freePort();
  server = spawn(process.execPath, ["tools/serve.mjs", String(port)], { cwd: WEB, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((resolve, reject) => {
    server.once("exit", code => reject(new Error(`static server exited (${code}); is dist/ built?`)));
    server.stdout.on("data", d => { if (String(d).includes("on http")) resolve(); });
    setTimeout(resolve, 4000);
  });
  browser = await chromium.launch({ args: RENDER === "soft" ? SOFT_ARGS : GPU_ARGS });
  page = await browser.newPage({ viewport: { width, height } });
  const errors = [];
  page.on("pageerror", e => errors.push(String(e?.message || e)));
  const url = `http://127.0.0.1:${port}/?test=1&mouse=drag&clock=manual&simeye=1${query ? "&" + query : ""}`;
  await page.goto(url);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  const info = await page.evaluate(([dt, stepTicks]) => {
    window.__ped = { tick: 0, dt, stepTicks, walk: null };
    const c = document.createElement("canvas").getContext("webgl2");
    const d = c && c.getExtension("WEBGL_debug_renderer_info");
    return { gl: d ? c.getParameter(d.UNMASKED_RENDERER_WEBGL) : "unknown", where: window.__world.act(window.__world.roles.walker, "where") };
  }, [DT, STEP_TICKS]);
  return { ok: true, url, width, height, render: RENDER, errors, ...info };
}

const world = (fn, arg) => page.evaluate(fn, arg);

// the walk under way (the original Midtown world's walk_path, its rules unchanged): installed in the page once
const WALK_JS = `
window.__pedWalkStep = function (p, events) {
  const w = window.__world;
  const FREE_M = 25, NEAR_M = 0.6, STEP_M = 1.5, WINDING = 1.4;
  const sig = () => (w.state().counts["real-signals"] !== undefined ? "real-signals" : null);
  const aim = q => {
    const pts = w.act(w.roles.walker, "goTo", q.x, q.z);
    if (!pts) return false;
    let len = 0; for (let k = 1; k < pts.length; k++) len += Math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1]);
    const here = w.act(w.roles.walker, "where"), d = Math.hypot(q.x - here.x, q.z - here.z);
    p.reach = { x: pts[pts.length - 1][0], z: pts[pts.length - 1][1] };
    if (len <= WINDING * d + (q.free ? 2 : 5)) return true;
    if (w.act(w.roles.walker, "goStraight", q.x, q.z)) { p.reach = { x: q.x, z: q.z }; return true; }
    w.act(w.roles.walker, "place", here.x, here.z, here.heading);
    const angle = Math.atan2(q.x - here.x, -(q.z - here.z));
    for (const off of [15, -15, 30, -30, 45, -45, 60, -60, 75, -75, 90, -90]) {
      const a = angle + off * Math.PI / 180;
      for (const m of [0.75, 1, 1.5, 2]) {
        const x = here.x + Math.sin(a) * m, z = here.z - Math.cos(a) * m;
        if (!w.act(w.roles.nav, "free", x, z) || !w.act(w.roles.nav, "clear", [here.x, here.z], [x, z])
            || !w.act(w.roles.nav, "clear", [x, z], [q.x, q.z])) continue;
        if (w.act(w.roles.walker, "goStraight", x, z)) { p.reach = { x, z }; p.detour = { ...q }; return true; }
      }
    }
    w.act(w.roles.walker, "place", here.x, here.z, here.heading);
    return false;
  };
  const next = () => {
    const q = p.pts[p.i];
    if (!q) { p.done = "end"; return; }
    if (q.slot && sig() && !w.act(sig(), "mayCross", q.slot, q.cross_s || 10)) { p.waiting = true; return; }
    p.waiting = false;
    if (q.slot && !q.begun) {
      q.begun = true;
      const z = sig() ? w.act(sig(), "zebra", q.slot) : null, at = w.act(w.roles.walker, "where");
      events.push({ kind: "crossing", i: p.i, slot: q.slot, x: +at.x.toFixed(2), z: +at.z.toFixed(2), signal: !!z,
        walk: z ? !!z.walk : null, flash: z ? !!z.flash : null, tick: window.__ped.tick });
    }
    if (q.free) {
      const here = w.act(w.roles.walker, "where"), a = (q.heading ?? here.heading) * Math.PI / 180;
      const t = w.act(w.roles.nav, "nearestWalkable", here.x + Math.sin(a) * FREE_M, here.z - Math.cos(a) * FREE_M);
      if (!t || !Number.isFinite(t.x) || Math.hypot(t.x - here.x, t.z - here.z) < 2) { p.done = "blocked"; return; }
      p.target = { x: t.x, z: t.z, free: true };
    } else {
      const t = w.act(w.roles.nav, "nearestWalkable", q.x, q.z);
      p.target = t && Number.isFinite(t.x) && Math.hypot(t.x - q.x, t.z - q.z) < 3 ? { ...q, x: t.x, z: t.z } : q;
    }
    p.reach = null;
    const here = w.act(w.roles.walker, "where");
    if (Math.hypot(p.target.x - here.x, p.target.z - here.z) < NEAR_M) return;
    if (!aim(p.target)) p.done = "blocked";
  };
  if (p.begin) { p.begin = false; next(); return; }
  const STEP = window.__ped.dt * window.__ped.stepTicks;
  p.t += STEP;
  const now = w.act(w.roles.walker, "where");
  const step = Math.hypot(now.x - p.last.x, now.z - p.last.z);
  p.length += step; p.last = now;
  if (p.waiting) { next(); return; }
  const goal = p.reach || p.target;
  const off = p.target ? Math.hypot(now.x - goal.x, now.z - goal.z) : Infinity;
  const reached = p.target && (off < NEAR_M + (p.target.free ? 1.5 : 0)
                   || (!w.act(w.roles.walker, "busy") && !w.state().counts[w.roles.walker]?.roaming && step < 0.01 * STEP / 0.25)
                   || (step < 0.03 * STEP / 0.25 && p.still >= 0.5 && off < STEP_M));
  if (reached && p.detour) { const q = p.detour; p.detour = null; p.reach = null; if (!aim(q)) p.done = "blocked"; p.still = 0; return; }
  if (reached) { if (!p.target.free) { events.push({ kind: "passed", i: p.i, tick: window.__ped.tick }); p.i++; } p.retries = 0; next(); p.still = 0; return; }
  p.still = step < 0.03 * STEP / 0.25 ? p.still + STEP : 0;
  if (p.still >= 4) {
    p.retries = (p.retries || 0) + 1; p.still = 0;
    const after = p.pts[p.i + 1];
    const pinned = p.skipAt && Math.hypot(now.x - p.skipAt.x, now.z - p.skipAt.z) < 0.5;
    if (p.retries > 2 && (!p.unstuckAt || Math.hypot(now.x - p.unstuckAt.x, now.z - p.unstuckAt.z) > 0.5)) {
      const tgt = p.target || now, want = Math.atan2(tgt.x - now.x, -(tgt.z - now.z));
      let best = null;
      for (const m of [0.4, 0.6, 0.8, 1.0]) {
        for (let k = 0; k < 16; k++) {
          const a = k * Math.PI / 8, x = now.x + Math.sin(a) * m, z = now.z - Math.cos(a) * m;
          if (!w.act(w.roles.nav, "free", x, z)) continue;
          const o = Math.abs(Math.atan2(Math.sin(a - want), Math.cos(a - want)));
          if (!best || m < best.m - 1e-9 || (m === best.m && o < best.off)) best = { x, z, m, off: o };
        }
        if (best) break;
      }
      if (best) {
        p.unstuckAt = { x: best.x, z: best.z };
        w.act(w.roles.walker, "place", best.x, best.z, now.heading);
        p.retries = 0; p.still = 0; p.reach = null;
        if (p.target && !aim(p.target)) p.done = "blocked";
        return;
      }
    }
    if (p.retries > 2 && !p.target.free && !p.target.slot && after && !after.slot && p.skipped !== p.i && !pinned) {
      p.skipped = p.i; p.skipAt = { x: now.x, z: now.z }; events.push({ kind: "passed", i: p.i, tick: window.__ped.tick }); p.i++; p.retries = 0;
      next();
    } else if (p.retries > 2 || !aim(p.target)) p.done = "held";
  }
};`;

async function install() {
  await world(js => { if (!window.__pedWalkStep) (0, eval)(js); }, WALK_JS);
}

const camOf = () => world(() => { const c = window.__world.state().camera; return { eye: c.eye, dir: c.direction, fov: c.fov, mode: c.mode, wobble: c.wobble }; });

async function handle(req) {
  switch (req.op) {
    case "start": { const r = await start(req); await install(); return r; }
    case "where": return { ok: true, ...(await world(() => ({ ...window.__world.act(window.__world.roles.walker, "where"), tick: window.__ped.tick }))) };
    case "view": {
      await page.getByTestId(`camera-${req.mode}`).click();
      await page.waitForFunction(m => window.__world.state().camera.mode === m, req.mode);
      await world(() => window.__world.state());   // (no world time runs: the camera settles on the next ticks)
      return { ok: true, mode: req.mode };
    }
    case "place": return { ok: true, ...(await world(a => {
      const w = window.__world;
      window.__ped.walk = null;
      w.act(w.roles.walker, "place", a.x, a.z, a.heading);
      return { ...w.act(w.roles.walker, "where"), tick: window.__ped.tick };
    }, req)) };
    case "walk_path": return { ok: true, ...(await world(pts => {
      const w = window.__world, from = w.act(w.roles.walker, "where");
      const p = window.__ped.walk = { pts, i: 0, from, t: 0, still: 0, length: 0, last: from, done: null, waiting: false, target: null, begin: true, reported: false };
      const events = [];
      window.__pedWalkStep(p, events);
      return { from, points: pts.length, tick: window.__ped.tick, events, done: p.done };
    }, req.points || [])) };
    case "walk_stop": return { ok: true, ...(await world(() => {
      const w = window.__world, at = w.act(w.roles.walker, "where");
      window.__ped.walk = null;
      w.act(w.roles.walker, "place", at.x, at.z, at.heading);
      return { ...w.act(w.roles.walker, "where"), tick: window.__ped.tick };
    })) };
    case "tick": return tick(req);
    case "picture": {
      const r = await world(q => { const u = window.__world.picture(q / 100); return { jpeg: u.slice(u.indexOf(",") + 1), tick: window.__ped.tick }; }, Number(req.quality) || 95);
      return { ok: true, ...r, camera: await camOf() };
    }
    case "signal": {
      const z = await world(slot => {
        const w = window.__world;
        if (w.state().counts["real-signals"] === undefined) return null;
        const s = w.act("real-signals", "zebra", slot);
        return { controlled: s.controlled, walk: s.walk, flash: s.flash, remaining: Number.isFinite(s.remaining) ? s.remaining : null };
      }, Number(req.slot));
      return z ? { ok: true, slot: Number(req.slot), ...z } : { ok: false, error: "no traffic signals layer" };
    }
    case "close": {
      const closures = await world(r => window.__world.act(window.__world.roles.nav, "close", r.id, r.a, r.b, r.half_width ?? 0.6), req);
      if (!Array.isArray(closures)) return { ok: false, error: "this city has no closures" };
      return { ok: true, closures };
    }
    case "boards": {
      const up = await world(b => window.__world.act("real-ads", "place", b), req.boards || []);
      if (!Array.isArray(up)) return { ok: false, error: "this city has no ad boards (real-ads off or missing)" };
      return { ok: true, boards: up };
    }
    case "stop": await stop(); return { ok: true };
    default: return { ok: false, error: `unknown op ${req.op}` };
  }
}

// n ticks of exactly DT; the walk checked every STEP_TICKS ticks of the page's own count; rows, the crowd's digest and
// pictures as asked
async function tick(req) {
  const n = Math.max(0, Math.floor(Number(req.n) || 0));
  const shots = new Set((req.shots || []).map(Number));
  const dir = req.dir || null;
  if (dir) mkdirSync(dir, { recursive: true });
  const q = (Number(req.quality) || 95) / 100;
  const out = await world(([n, shots, wantRows, digest, q, toDisk]) => {
    const w = window.__world, P = window.__ped, rows = [], events = [], pics = [];
    for (let i = 1; i <= n; i++) {
      w.advance(P.dt, P.dt);
      P.tick++;
      const p = P.walk;
      if (p && !p.done && P.tick % P.stepTicks === 0) {
        window.__pedWalkStep(p, events);
      }
      if (p && p.done && !p.reported) {
        p.reported = true;
        const fin = w.act(w.roles.walker, "where");
        events.push({ kind: "walk_end", ended: p.done, at: p.i, walked: +p.length.toFixed(2), seconds: p.t, x: +fin.x.toFixed(2), z: +fin.z.toFixed(2), tick: P.tick });
      }
      const at = w.act(w.roles.walker, "where");
      if (wantRows) rows.push([P.tick, +at.x.toFixed(3), +at.z.toFixed(3), +at.heading.toFixed(2), digest ? w.act("real-crowd", "digest") : null,
        p && !p.done ? (p.waiting ? "wait" : "walk") : "stand", w.act("real-crowd", "calmStats") || null]);
      if (shots.includes(i)) {
        const u = w.picture(q), c = w.state().camera;
        const pic = { tick: P.tick, camera: { eye: c.eye, dir: c.direction, fov: c.fov, mode: c.mode, wobble: c.wobble }, x: at.x, z: at.z, heading: at.heading };
        if (toDisk) window.__pedSave(P.tick, u); else pic.jpeg = u.slice(u.indexOf(",") + 1);
        pics.push(pic);
      }
    }
    const p = P.walk;
    return { tick: P.tick, rows, events, pics, walking: !!(p && !p.done), waiting: !!(p && p.waiting), where: w.act(w.roles.walker, "where") };
  }, [n, [...shots], req.rows !== false, req.digest !== false, q, !!dir]);
  if (dir) await drain(dir, out.pics.length);
  return { ok: true, ...out };
}

// pictures written straight to disk from the page (a replay draws thousands): an exposed binding per picture
let saved = { dir: null, n: 0, failed: null };
async function drain(dir, want) {
  const until = Date.now() + 120_000;
  while (saved.n < want && !saved.failed) {
    if (Date.now() > until) throw new Error(`pictures not written after 120 s (${saved.n} of ${want})`);
    await new Promise(r => setTimeout(r, 5));
  }
  if (saved.failed) throw new Error(saved.failed);
  saved.n = 0;
}
async function bindSave(dir) {
  saved.dir = dir;
  if (page.__pedBound) return;
  await page.exposeBinding("__pedSave", (_s, t, url) => {
    try { writeFileSync(join(saved.dir, `${String(t).padStart(6, "0")}.jpg`), Buffer.from(url.slice(url.indexOf(",") + 1), "base64")); saved.n++; }
    catch (e) { saved.failed = String(e?.message || e); }
  });
  page.__pedBound = true;
}

async function stop() {
  await browser?.close().catch(() => {});
  server?.kill();
  browser = page = server = null;
}

const lines = createInterface({ input: process.stdin });
for await (const line of lines) {
  if (!line.trim()) continue;
  let reply, op = null;
  try {
    const req = JSON.parse(line);
    op = req.op;
    if (req.op === "tick" && req.dir) await bindSave(req.dir);
    reply = await handle(req);
  } catch (e) { reply = { ok: false, error: String(e?.message || e) }; }
  process.stdout.write(JSON.stringify(reply) + "\n");
  if (op === "stop") break;
}
await stop();
