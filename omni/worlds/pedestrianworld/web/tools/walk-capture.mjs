// Pedestrian world, walk capture: the walker walks one fixed route through the running viewer, headless, on the
// deterministic clock, and every frame of world time is saved as a JPEG of the canvas alone (no panel, no buttons),
//as window.__world.picture draws it. One run is one camera: "first" (his eyes, what the glasses see) or "follow"
// (behind him). The same seed and the same route give the same walk, so a first and a follow run line up frame by
// frame (track.jsonl says where he was in each).
//
//node tools/walk-capture.mjs <out dir> [--view first|follow] [--render gpu|soft] [--fps 24] [--quality 95]
//[--ss 2] [--seed 1] [--people n] [--traffic n] [--url http://127.0.0.1:8951/] [--max-frames n] [--plan]
//[--ab-every 24] [--measure] [--no-frames]
//
//(characters) --measure also writes crowd.jsonl: every frame, the crowd from the simulation state
//(real-crowd's measure: every person's place, the dither counts, the soles of the people drawn within 30 m), for
// tools/crowd_measure.py; --no-frames skips writing the JPEGs (the picture is still drawn and timed).
//
//The defaults are config/world.yaml settings (tools/world-settings.mjs): the frame's size, its JPEG
// quality (95, was 90) and its supersampling (?ss=2: drawn at 2560 by 1440, scaled down to 1280 by 720 in the page,
// window.__world.picture); people and traffic are left to the page's own defaults (100 and 0) unless given.
// --ab-every n also saves, every n frames, the same frame drawn as before (no supersampling, JPEG 90) into ab/, for
// before and after comparisons of the same moment; --ss 1 --quality 90 renders the whole walk as before.
//
// It does not start a server: it opens the viewer already running (tools/serve.mjs, 127.0.0.1 only). --plan only
// checks the route (the walk network's kind at every waypoint, the planned path of every leg) and draws nothing.
// Nothing here is a model call.
import { chromium } from "@playwright/test";
import { mkdirSync, writeFileSync, appendFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { SOFT_ARGS, GPU_ARGS } from "../playwright.config.js";
import { worldSettings } from "./world-settings.mjs";

const arg = (name, dflt) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : dflt; };
const out = resolve(process.argv[2] && !process.argv[2].startsWith("--") ? process.argv[2] : "walk-capture");
const VIEW = arg("view", "first");
const RENDER = arg("render", "gpu");
const WS = worldSettings();
const FPS = Number(arg("fps", 24));
const QUALITY = Number(arg("quality", WS.frame_jpeg_quality ?? 95));
const SS = Number(arg("ss", WS.frame_supersample ?? 2));
const SEED = Number(arg("seed", 1));
const PEOPLE = arg("people", null), TRAFFIC = arg("traffic", null);  // (null: the page's default, world.yaml's)
const AB_EVERY = Number(arg("ab-every", 0));
const BASE = arg("url", "http://127.0.0.1:8951/");
const PLAN = process.argv.includes("--plan");
const MEASURE = process.argv.includes("--measure"), NO_FRAMES = process.argv.includes("--no-frames");
// the original Midtown world's call frames (the original Midtown world config/world.yaml city.width, height); now config/world.yaml frame_width
const WIDTH = Number(WS.frame_width ?? 1280), HEIGHT = Number(WS.frame_height ?? 720);

// walk1: Madison Avenue and E 44th Street to Vanderbilt Avenue and E 42nd Street, in plan metres (x east, z south).
// The walker starts where the page puts him (the frozen map's first task start: the north-west corner of Madison
// and E 44th, facing east). Each crossing's kerbs are the ends of its zebra (public/real/network.json zebras, by
// slot), nudged onto the nearest pavement by the page.
const ROUTE = [
  { name: "west kerb of Madison Ave, north crosswalk (slot 220)", go: [-354.5, -75.0] },
  { name: "wait for WALK across Madison Ave (signal, slot 220), facing the crossing", wait: 220, need: 12, face: 119 },
  { name: "east kerb of Madison Ave", go: [-335.8, -64.3], crossing: 220 },
  { name: "E 44th St north side, west kerb of Vanderbilt Ave crosswalk (slot 238)", go: [-275.8, -31.0] },
  { name: "turn right: across E 44th St at Vanderbilt Ave (no signal, slot 238)", go: [-283.8, -16.5], crossing: 238 },
  { name: "Vanderbilt Ave west side, north kerb of E 43rd St (slot 117)", go: [-314.3, 37.5] },
  { name: "across E 43rd St at Vanderbilt Ave (no signal, slot 117)", go: [-320.3, 51.0], crossing: 117 },
  { name: "Vanderbilt Ave and E 42nd St, west side (end)", go: [-354.0, 111.0] },
];

mkdirSync(out, { recursive: true });
const frames = join(out, "frames");
if (!PLAN) mkdirSync(frames, { recursive: true });
if (!PLAN && AB_EVERY) mkdirSync(join(out, "ab"), { recursive: true });
const browser = await chromium.launch({ args: RENDER === "soft" ? SOFT_ARGS : GPU_ARGS });
const notes = { at: new Date().toISOString(), view: VIEW, render: RENDER, fps: FPS, quality: QUALITY, ss: SS, seed: SEED,
  people: PEOPLE === null ? "page default" : Number(PEOPLE), traffic: TRAFFIC === null ? "page default" : Number(TRAFFIC),
  width: WIDTH, height: HEIGHT, abEvery: AB_EVERY, route: ROUTE };
try {
  const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT } });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const query = `test=1&mouse=drag&clock=manual&seed=${SEED}` + (PEOPLE !== null ? `&people=${PEOPLE}` : "") +
    (TRAFFIC !== null ? `&traffic=${TRAFFIC}` : "") + (SS > 1 ? `&ss=${SS}` : "") + "&on=real-signs";
  notes.url = `${BASE}?${query}`;
  const t0 = Date.now();
  await page.goto(notes.url);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  notes.loadS = (Date.now() - t0) / 1000;
  notes.gl = await page.evaluate(() => {
    const c = document.createElement("canvas").getContext("webgl2");
    const d = c && c.getExtension("WEBGL_debug_renderer_info");
    return d ? c.getParameter(d.UNMASKED_RENDERER_WEBGL) : "unknown";
  });
  notes.start = await page.evaluate(() => window.__world.act(window.__world.roles.walker, "where"));

  // the route's waypoints on the walk network, and each leg's planned path from the one before
  notes.plan = await page.evaluate(route => {
    const w = window.__world, nav = w.roles.nav;
    let from = w.act(w.roles.walker, "where");
    let prev = [from.x, from.z];
    const legs = [];
    for (const s of route) {
      if (!s.go) continue;
      const near = w.act(nav, "nearestWalkable", s.go[0], s.go[1], 0.3, 6);
      const at = near ? [near.x, near.z] : s.go;
      const path = w.act(nav, "path", prev, at);
      let len = 0;
      if (path) for (let k = 1; k < path.length; k++) len += Math.hypot(path[k][0] - path[k - 1][0], path[k][1] - path[k - 1][1]);
      legs.push({ name: s.name, asked: s.go, at: at.map(v => +v.toFixed(2)), kind: w.act(nav, "kind", at[0], at[1]),
        straight: +Math.hypot(at[0] - prev[0], at[1] - prev[1]).toFixed(1), path: +len.toFixed(1), points: path ? path.length : 0 });
      prev = at;
    }
    return legs;
  }, ROUTE);
  if (PLAN) {
    console.log(JSON.stringify({ start: notes.start, plan: notes.plan }, null, 1));
  } else {
    await page.getByTestId(`camera-${VIEW}`).click();
    await page.waitForFunction(m => window.__world.state().camera.mode === m, VIEW);
    await page.evaluate(() => window.__world.advance(3));   // the camera's fly-in, as the original Midtown world's sidecar did
    // set the walk up in the page: one step of world time and one picture per frame, the route's state kept there
    await page.evaluate(([route, plan]) => {
      const w = window.__world;
      const at = plan.map(p => p.at);
      let g = 0;
      window.__walk = { route: route.map(s => (s.go ? { ...s, go: at[g++] } : { ...s })), i: 0, started: false, still: 0,
        last: w.act(w.roles.walker, "where"), done: null, metres: 0 };
    }, [ROUTE, notes.plan]);
    const track = join(out, "track.jsonl");
    writeFileSync(track, "");
    const crowdLog = join(out, "crowd.jsonl");
    if (MEASURE) writeFileSync(crowdLog, "");
    const dt = 1 / FPS;
    const maxFrames = Number(arg("max-frames", FPS * 600));   // (a short timing run: --max-frames 240)
    let f = 0, done = null;
    for (; f < maxFrames && !done; f++) {
      const ab = AB_EVERY > 0 && f % AB_EVERY === 0;
      const r = await page.evaluate(([dt, q, ab, measure]) => {
        const w = window.__world, p = window.__walk, me = w.roles.walker;
        const sig = w.state().counts?.["real-signals"] !== undefined ? "real-signals" : null;
        // the route: start a leg, or wait at the kerb, or check the leg under way
        const s = p.route[p.i];
        let note = s ? s.name : "end";
        if (s && s.wait !== undefined) {
          // he turns to face the crossing (compass degrees; grid east is 119) and waits there
          // (every frame: the last steps of the walk to the kerb would otherwise turn him back)
          if (s.face !== undefined) w.act(me, "turnTo", s.face);
          if (sig && !w.act(sig, "mayCross", s.wait, s.need)) note = `waiting: ${s.name}`;
          else { p.i++; p.started = false; }
        }
        const s2 = p.route[p.i];
        if (s2 && s2.go && !p.started) {
          const path = w.act(me, "goTo", s2.go[0], s2.go[1]) || w.act(me, "goStraight", s2.go[0], s2.go[1]);
          p.started = true; p.still = 0;
          if (!path) p.done = `no way to: ${s2.name}`;
        }
        const t0 = performance.now();
        // one step of exactly dt (advance(s) alone steps in whole 1/30 s ticks, so 1/24 s would run two of them)
        w.advance(dt, dt);
        const advMs = performance.now() - t0;
        const now = w.act(me, "where");
        const step = Math.hypot(now.x - p.last.x, now.z - p.last.z);
        p.metres += step; p.last = now;
        if (s2 && s2.go && p.started) {
          const off = Math.hypot(now.x - s2.go[0], now.z - s2.go[1]);
          const roaming = w.state().counts[me]?.roaming;
          p.still = step < 0.002 ? p.still + dt : 0;
          if (off < 0.6 || (!roaming && p.still > 0.5)) { p.i++; p.started = false; if (p.i >= p.route.length) p.done = "end"; }
          else if (p.still > 6) p.done = `held: ${s2.name}`;
        }
        const t1 = performance.now();
        const u = w.picture(q / 100);
        const picMs = performance.now() - t1;
        //the same moment drawn as before (no supersampling, JPEG 90), and who is near (the crowd, the cars)
        let before = null, abMs = null, near = null;
        if (ab) {
          const t3 = performance.now();
          const b = w.picture(0.9, { pixelRatio: 1 });
          abMs = +(performance.now() - t3).toFixed(1);
          before = b.slice(b.indexOf(",") + 1);
          const st = w.state(), pa = w.act("real-crowd", "personAt", now.x, now.z, 15);
          near = { person: pa ? +Math.hypot(pa.x - now.x, pa.z - now.z).toFixed(2) : null, crowd: st.counts["real-crowd"]?.people,
            nearFocus: st.counts["real-crowd"]?.nearFocus, figures: st.counts["real-crowd"]?.near,
            moving: st.counts["real-traffic"]?.moving ?? null, carsDrawn: st.counts["real-cars"]?.drawn ?? null };
        }
        const crowd = measure ? w.act("real-crowd", "measure", 30) : null;
        const z = s2 && s2.crossing && sig ? w.act(sig, "zebra", s2.crossing) : (s && s.wait !== undefined && sig ? w.act(sig, "zebra", s.wait) : null);
        const cam = w.state().camera;
        return { jpeg: u.slice(u.indexOf(",") + 1), before, abMs, near, crowd, x: +now.x.toFixed(3), z: +now.z.toFixed(3), heading: +now.heading.toFixed(1),
          leg: p.i, note, metres: +p.metres.toFixed(2), advMs: +advMs.toFixed(1), picMs: +picMs.toFixed(1), done: p.done,
          eye: cam.eye, dir: cam.direction, fov: cam.fov, wobble: cam.wobble,
          signal: z ? { controlled: !!z.controlled, walk: !!z.walk, flash: !!z.flash, remaining: Number.isFinite(z.remaining) ? +z.remaining.toFixed(1) : null } : null };
      }, [dt, QUALITY, ab, MEASURE]);
      const t2 = Date.now();
      const name = `${String(f).padStart(5, "0")}.jpg`;
      if (!NO_FRAMES) writeFileSync(join(frames, name), Buffer.from(r.jpeg, "base64"));
      if (r.before) writeFileSync(join(out, "ab", `before_${String(f).padStart(5, "0")}.jpg`), Buffer.from(r.before, "base64"));
      const { jpeg, before, crowd, ...row } = r;
      if (crowd) appendFileSync(crowdLog, JSON.stringify({ f, t: +(f * dt).toFixed(4), x: r.x, z: r.z, ...crowd }) + "\n");
      appendFileSync(track, JSON.stringify({ f, t: +(f * dt).toFixed(4), ...row, writeMs: Date.now() - t2 }) + "\n");
      done = r.done;
      if (f % (FPS * 10) === 0) console.log(`frame ${f} t=${(f * dt).toFixed(1)} s leg ${r.leg} ${r.note} at ${r.x},${r.z} adv ${r.advMs} ms pic ${r.picMs} ms`);
    }
    notes.frames = f;
    notes.seconds = +(f * dt).toFixed(3);
    notes.ended = done || "frame limit";
    notes.walked = await page.evaluate(() => window.__walk.metres);
    notes.wallS = (Date.now() - t0) / 1000;
    notes.state = await page.evaluate(() => { const s = window.__world.state(); return { counts: s.counts, settings: s.settings, camera: s.camera, render: s.render, drawSize: s.drawSize }; });
  }
  notes.errors = errors;
  if (errors.length) console.log("page errors:", errors);
} finally {
  await browser.close();
}
writeFileSync(join(out, PLAN ? "plan.json" : "capture.json"), JSON.stringify(notes, null, 1) + "\n");
console.log(PLAN ? "plan written" : `${notes.frames} frames, ${notes.seconds} s of world time, ended: ${notes.ended}, walked ${notes.walked?.toFixed?.(1)} m`);
