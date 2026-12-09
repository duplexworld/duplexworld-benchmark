// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/tools/sidecar.mjs; adapted for California's car (C07).
// The California World sidecar: the built Bay Area in a hidden browser, driven one JSON object per line on stdin, one
// JSON reply per line on stdout (the client is ../../src/cardrive/page.py). Nothing here decides anything about a drive;
// it only starts the car, passes the driver's commands and the assistant's tools to the page, moves world time and
// takes pictures, through the page's own test mode (window.__world), the seam the page tests use. NYC World's walker
// ops are not here (California's driver drives a car); what C07 adds:
//
//{"op": "start", "width": 1280, "height": 720, "query": "seed=1&traffic=80"}
//{"op": "act", "layer": "car", "action": "tool", "args": ["set_wipers", {"mode": "low"}]} -> {"result":...}
//{"op": "drive", "seconds": 2} world time in quarter seconds, the car looked at each one from outside the engine
//(its body against every other vehicle's by their drawn heights, its front over a
//signalled stop line against the signal plan's clock, its speed against the
//posted limit, its link against the closures), as web/tests/car.spec.js
//does -> {events: [...], car}
//{"op": "settle"} every tile and block wanted round the car fetched
//{"op": "picture", "view": "cabin" | "driver" | "dashcam" | "chase", "quality": 85} -> {jpeg: base64}
//{"op": "route"} the planned route from the car on: its links' ids (each drawn along its own shape
//from the network), its coarse points, and the destination (read only; the film's
//whole-trip map, src/cardrive/film.py) -> {ids: [...], pts: [[x, z],...], dest}
//{"op": "stop"}
// Every reply is {"ok": true, ...} or {"ok": false, "error": "..."}. The page is served from the built page's folder
// (CALIFORNIAWORLD_CITY3D_PAGE, else config/world.yaml paths.city3d_page) on 127.0.0.1, on a free port of 5356 to 5359
// (California World's ports are 5350 to 5359). Drawing is on the GPU when it works here, else software WebGL
// (SwiftShader); the start reply says which drew (render, below).
import { createServer as httpServer } from "node:http";
import { createServer } from "node:net";
import { createInterface } from "node:readline";
import { createReadStream, readFileSync, statSync } from "node:fs";
import { extname, join, normalize, resolve, sep } from "node:path";
import { createGzip } from "node:zlib";
import { chromium } from "@playwright/test";
import { SOFT_ARGS } from "../playwright.config.js";
// The GPU (ANGLE over Vulkan) draws about ten times faster than software WebGL; its pictures are not byte for byte
//the software ones, so a record says which drew and its replay draws the same way.
//The one place the choice is made. CALIFORNIAWORLD_RENDER:
//unset or "auto" the GPU, checked on start (a WebGL context, a renderer that is not SwiftShader, one test frame
//read back the way a picture is taken); if the check fails, software, said on stderr and in the
//start reply ("render_fallback": why)
//"gpu" the GPU with no fallback: a failed check stops the start with its reason (a replay of a GPU record)
//"soft" / "software" software WebGL (SwiftShader), always (a replay of a software record)
// CALIFORNIAWORLD_NO_GPU=1 fails the GPU check on purpose (no GPU here, or a test of the fallback).
// The start reply carries "render": "gpu" or "soft" (the words a record's task.json keeps) and "renderer".
const GPU_ARGS = ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"];
const ASKED = (process.env.CALIFORNIAWORLD_RENDER || "auto").toLowerCase();
const MODE = ["soft", "software", "swiftshader", "cpu"].includes(ASKED) ? "soft" : ASKED === "gpu" ? "gpu" : "auto";
if (!["soft", "software", "swiftshader", "cpu", "gpu", "auto"].includes(ASKED)) process.stderr.write(`sidecar: CALIFORNIAWORLD_RENDER=${ASKED} is not gpu, soft or auto: auto\n`);

const ROOT = resolve(new URL("../..", import.meta.url).pathname);
const yaml = readFileSync(join(ROOT, "config/world.yaml"), "utf8");
const PAGE = resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]);
// (CALIFORNIAWORLD_SIDECAR_PORTS, "a-b": another range of ports, for a run beside another that holds these)
const PORTS = (() => { const r = (process.env.CALIFORNIAWORLD_SIDECAR_PORTS || "").match(/^(\d+)-(\d+)$/); if (!r) return [5356, 5357, 5358, 5359]; const out = []; for (let p = +r[1]; p <= +r[2]; p++) out.push(p); return out; })();
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".glb": "model/gltf-binary", ".vrm": "model/gltf-binary", ".png": "image/png", ".bin": "application/octet-stream" };
// Compress these text-like payloads (the tile .bin float arrays dominate) when the client
// asks for it. Over a forwarded port this roughly halves the .bin transfer; already-packed
// binaries (.glb, .png, .webp) are left alone. A local loopback render client that sends no
// Accept-Encoding gets the plain stream unchanged, so nothing on that path regresses.
const GZIP = new Set([".bin", ".json", ".js", ".css", ".html"]);
let server = null, browser = null, page = null;

// Whether this browser really draws on the GPU: a WebGL context, its renderer not software, and one frame (a red
// triangle on green) taken with toDataURL as the page's pictures are and read back, not blank (headless GPU pictures
// came back blank on NYC World's machine). -> {ok, renderer, why}
async function gpuCheck(b) {
  if (process.env.CALIFORNIAWORLD_NO_GPU === "1") return { ok: false, renderer: null, why: "CALIFORNIAWORLD_NO_GPU=1" };
  const p = await b.newPage({ viewport: { width: 64, height: 64 } });
  try {
    return await p.evaluate(async () => {
      const c = document.createElement("canvas"); c.width = c.height = 32;
      const gl = c.getContext("webgl2") || c.getContext("webgl");
      if (!gl) return { ok: false, renderer: null, why: "no WebGL context" };
      const info = gl.getExtension("WEBGL_debug_renderer_info");
      const renderer = String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER));
      if (/swiftshader|llvmpipe|software|softpipe/i.test(renderer)) return { ok: false, renderer, why: `software renderer (${renderer})` };
      const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
      const prog = gl.createProgram();
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, "attribute vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }"));
      gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, "precision mediump float; void main() { gl_FragColor = vec4(1.0, 0.0, 0.0, 1.0); }"));
      gl.linkProgram(prog); gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-0.9, -0.9, 0.9, -0.9, 0.0, 0.9]), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      gl.clearColor(0, 1, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT); gl.drawArrays(gl.TRIANGLES, 0, 3);
      const img = new Image(); img.src = c.toDataURL("image/png"); await img.decode();
      const g = document.createElement("canvas"); g.width = g.height = 32;
      const ctx = g.getContext("2d"); ctx.drawImage(img, 0, 0);
      const px = (x, y) => Array.from(ctx.getImageData(x, y, 1, 1).data);
      const mid = px(16, 18), corner = px(1, 1);
      const ok = mid[0] > 200 && mid[1] < 60 && corner[1] > 200 && corner[0] < 60;
      return { ok, renderer, why: ok ? "" : `test frame wrong (middle ${mid}, corner ${corner})` };
    });
  } catch (e) {
    return { ok: false, renderer: null, why: `check failed: ${String(e?.message || e).slice(0, 160)}` };
  } finally { await p.close().catch(() => {}); }
}

// the browser, on the GPU or in software as MODE says -> {render: "gpu" | "soft", renderer, fallback}
async function launch() {
  if (MODE !== "soft") {
    let check;
    try {
      browser = await chromium.launch({ args: GPU_ARGS });
      check = await gpuCheck(browser);
    } catch (e) { check = { ok: false, renderer: null, why: `GPU launch failed: ${String(e?.message || e).slice(0, 160)}` }; }
    if (check.ok) { process.stderr.write(`sidecar: render gpu (${check.renderer})\n`); return { render: "gpu", renderer: check.renderer, fallback: null }; }
    if (browser) { await browser.close().catch(() => {}); browser = null; }
    if (MODE === "gpu") throw new Error(`CALIFORNIAWORLD_RENDER=gpu but the GPU cannot draw here: ${check.why}`);
    process.stderr.write(`sidecar: render soft (fallback: ${check.why})\n`);
    browser = await chromium.launch({ args: SOFT_ARGS });
    return { render: "soft", renderer: "SwiftShader", fallback: check.why };
  }
  browser = await chromium.launch({ args: SOFT_ARGS });
  process.stderr.write("sidecar: render soft (asked)\n");
  return { render: "soft", renderer: "SwiftShader", fallback: null };
}

const portFree = port => new Promise(ok => { const s = createServer().once("error", () => ok(false)).listen(port, "127.0.0.1", () => s.close(() => ok(true))); });
// the built page's folder, from disk (the tiles are gigabytes: nothing is kept in memory)
function serve(port) {
  return new Promise((ok, bad) => {
    server = httpServer((req, res) => {
      let url = decodeURIComponent((req.url || "/").split("?")[0]);
      if (url.endsWith("/")) url += "index.html";
      const path = normalize(join(PAGE, url));
      if (!path.startsWith(PAGE + sep)) { res.writeHead(403).end(); return; }
      let size = 0;
      try { const st = statSync(path); if (!st.isFile()) throw new Error("not a file"); size = st.size; } catch { res.writeHead(404).end(); return; }
      const type = TYPES[extname(path)] || "application/octet-stream";
      const gzip = /\bgzip\b/.test(req.headers["accept-encoding"] || "") && GZIP.has(extname(path));
      if (gzip) {
        res.writeHead(200, { "Content-Type": type, "Content-Encoding": "gzip", "Vary": "Accept-Encoding", "Cache-Control": "no-cache" });
        createReadStream(path).pipe(createGzip()).pipe(res);
      } else {
        res.writeHead(200, { "Content-Type": type, "Content-Length": size, "Cache-Control": "no-cache" });
        createReadStream(path).pipe(res);
      }
    }).once("error", bad).listen(port, "127.0.0.1", () => ok(`http://127.0.0.1:${port}`));
  });
}

async function start({ width = 1280, height = 720, query = "" } = {}) {
  if (page) return { ok: true, already: true };
  let port = null;
  for (const p of PORTS) if (await portFree(p)) { port = p; break; }
  if (!port) return { ok: false, error: `no free port in ${PORTS.join(", ")}` };
  const base = await serve(port);
  const drew = await launch();
  page = await browser.newPage({ viewport: { width, height } });
  // (&draw=pictures, the page draws a frame only for a picture; src/core/replayable.js DRAW_ON_PICTURE)
  await page.goto(`${base}/?test=1&mouse=drag&clock=manual&draw=pictures${query ? "&" + query : ""}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  return { ok: true, url: page.url(), width, height, render: drew.render, renderer: drew.renderer, render_fallback: drew.fallback };
}

const world = (fn, arg) => page.evaluate(fn, arg);

// world time in quarter seconds, the car looked at each one (web/tests/car.spec.js watchCar's checks)
function drive(seconds) {
  return world(async seconds => {
    const w = window.__world, events = [];
    let prev = window.__drivePrev || null;
    for (let t = 0; t < seconds - 1e-9; t += 0.25) {
      w.advance(0.25);
      const now = w.act("signals", "now");
      const vs = w.act("traffic", "sample");
      const me = vs.find(v => v.ego);
      if (!me) { events.push({ t: now, what: "no car" }); break; }
      if (me.speed > me.limit + 0.01) events.push({ t: +now.toFixed(2), what: "over the limit", speed: me.speed, limit: me.limit });
      if (prev && !prev.turning && prev.front <= prev.stopLine + 0.01 && (me.turning ? me.from === prev.link : me.link === prev.link && me.front > me.stopLine + 0.01)) {
        const go = [0.5, 0.25, 0].some(dt => w.act("signals", "light", prev.toNode, prev.group, now - dt)?.go);
        // (a right turn on red after the full stop, where the task switched it on, is no red light run,
        //California Vehicle Code 21453(b); web/src/traffic/sim.js mayEnter)
        const red = w.act("signals", "plan", prev.toNode) && !go;
        const ror = red && me.rightOnRedNode != null && me.rightOnRedNode === prev.toNode && (!me.turning || me.turning === "right");
        events.push({ t: +now.toFixed(2), what: ror ? "right turn on red" : red ? "red light run" : "through a junction", node: prev.toNode });
      }
      prev = me;
      if (me.closed) events.push({ t: +now.toFixed(2), what: "on a closed road", link: me.link });
      for (const b of vs) {
        // (two on one level by their drawn heights; two on the ground always, however steep the hill between them)
        if (b === me || Math.abs(b.x - me.x) > 14 || Math.abs(b.z - me.z) > 14) continue;
        if (!(me.ground && b.ground) && Math.abs(me.y - b.y) >= (me.y < b.y ? me.height : b.height)) continue;
        let apart = false;
        for (const [ux, uz] of [[me.dx, me.dz], [-me.dz, me.dx], [b.dx, b.dz], [-b.dz, b.dx]]) {
          const ra = Math.abs(me.dx * ux + me.dz * uz) * (me.length / 2 - 0.05) + Math.abs(-me.dz * ux + me.dx * uz) * (me.width / 2 - 0.05);
          const rb = Math.abs(b.dx * ux + b.dz * uz) * (b.length / 2 - 0.05) + Math.abs(-b.dz * ux + b.dx * uz) * (b.width / 2 - 0.05);
          if (Math.abs((b.x - me.x) * ux + (b.z - me.z) * uz) >= ra + rb) { apart = true; break; }
        }
        if (!apart) events.push({ t: +now.toFixed(2), what: "collision", with: b.id, kind: b.kind });
      }
    }
    window.__drivePrev = prev;
    return { events, car: w.act("car", "state").car };
  }, seconds);
}

async function handle(req) {
  switch (req.op) {
    case "start": return start(req);
    case "act": return { ok: true, result: await world(async r => window.__world.act(r.layer, r.action, ...(r.args || [])), req) ?? null };
    case "drive": return { ok: true, ...(await drive(Number(req.seconds) || 0)) };
    case "settle": await world(async () => window.__world.settle()); return { ok: true };
    case "route": return { ok: true, ...(await world(() => { const n = window.__world.act("car", "nav");
      return n && n.polyline ? { ids: n.routeIds ? n.routeIds() : [], pts: n.polyline(), dest: n.destination?.xz ?? null } : { ids: [], pts: [], dest: null }; })) };
    case "picture": {
      const jpeg = await world(async r => {
        const w = window.__world, was = w.act("car", "state").view;
        if (r.view && r.view !== was) { w.act("car", "view", r.view); await w.settle(); }
        const u = w.picture(r.quality / 100);
        if (r.view && r.view !== was) w.act("car", "view", was);
        return u.slice(u.indexOf(",") + 1);
      }, { view: req.view || null, quality: Number(req.quality) || 85 });
      return { ok: true, jpeg };
    }
    case "stop": await stop(); return { ok: true };
    default: return { ok: false, error: `unknown op ${req.op}` };
  }
}

async function stop() {
  if (browser) await browser.close().catch(() => {});
  if (server) await new Promise(r => server.close(() => r(null)));
  browser = page = server = null;
}

const rl = createInterface({ input: process.stdin });
rl.on("line", async line => {
  let req;
  try { req = JSON.parse(line); } catch { process.stdout.write(JSON.stringify({ ok: false, error: "not JSON" }) + "\n"); return; }
  let reply;
  try { reply = await handle(req); } catch (e) { reply = { ok: false, error: String(e?.message || e) }; }
  process.stdout.write(JSON.stringify(reply) + "\n");
  if (req.op === "stop") process.exit(0);
});
rl.on("close", async () => { await stop(); process.exit(0); });
