// C06, a task on the Bay Area's moving life ("in a task"): what NYC World's sidecar does
// for its walks (tag N13-moving-life, commit 5b96ada, web/tools/sidecar.mjs: a page on the manual clock, seeded, the
// levers set, the moves played, pictures taken between ticks), made here for California's page, which has no sidecar.
//
//const task = readTask("../config/tasks/market-walk.yaml");
//const run = await runTask(page, task, { base }); // { query, pictures: [{ t, data, sha256 }], state }
//
// A task (config/tasks/<id>.yaml, YAML written in its flow style, so read here as JSON): its seed, its levers (people,
// traffic, closures: strips [ax, az, bx, bz] in plan metres), where it starts (the walker at [x, z, heading] with the
// camera following him, or the camera's keyframes), its moves ({ at, do: "goTo", to: [x, z] } walks the walker there;
// { at, do: "view", eye, target } keyframes the camera, passed through in straight lines), how long it runs and
// when it takes its pictures. Everything moving is seeded and moved only by the manual clock, in steps of a quarter
// second, the page settled (its tiles and the life's blocks fetched) every second and before each picture, so the same
// task gives the same pictures, byte for byte.
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";

export const STEP = 0.25; // seconds of world time a step
const SETTLE_EVERY = 4;   // steps between two settles

// a task file: YAML in its flow style (a JSON object after its comment lines)
export function readTask(file) {
  const text = readFileSync(file, "utf8").split("\n").filter(l => !l.trimStart().startsWith("#")).join("\n");
  return JSON.parse(text);
}

// the page's address for a task: test mode, the manual clock, the seed, the levers, where it starts
export function taskQuery(task) {
  const q = new URLSearchParams({ test: "1", mouse: "drag", clock: "manual", seed: String(task.seed) });
  if (task.levers?.people != null) q.set("people", String(task.levers.people));
  if (task.levers?.traffic != null) q.set("traffic", String(task.levers.traffic));
  if (task.start?.walker) q.set("at", task.start.walker.join(","));
  const first = (task.moves || []).find(m => m.do === "view");
  if (first) q.set("view", [...first.eye, ...first.target].join(","));
  if (task.start?.camera === "follow") q.set("mode", "follow");
  return q.toString().replace(/%2C/g, ",");
}

// the camera's view at t from the task's keyframes (straight between them, held after the last)
function viewAt(task, t) {
  const keys = (task.moves || []).filter(m => m.do === "view").sort((a, b) => a.at - b.at);
  if (!keys.length) return null;
  if (t <= keys[0].at) return keys[0];
  for (let i = 0; i + 1 < keys.length; i++) {
    const a = keys[i], b = keys[i + 1];
    if (t <= b.at) {
      const u = (t - a.at) / (b.at - a.at || 1);
      const mix = (p, q) => p.map((v, k) => +(v + (q[k] - v) * u).toFixed(4));
      return { eye: mix(a.eye, b.eye), target: mix(a.target, b.target) };
    }
  }
  return keys[keys.length - 1];
}

export async function runTask(page, task, { base, onPicture = null } = {}) {
  const query = taskQuery(task);
  await page.goto(`${base}?${query}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 240_000 });
  await page.evaluate(async task => {
    const w = window.__world;
    // (a closure's barrier 1.2 m deep: the walk layer's half width, as NYC World's sidecar puts them up)
    (task.levers?.closures || []).forEach(([ax, az, bx, bz], i) => w.act("walk", "close", `task${i}`, [ax, az], [bx, bz], 0.6));
    await w.settle();
  }, task);
  const pictures = [];
  const pics = [...task.pictures].sort((a, b) => a - b);
  const done = new Set();
  const steps = Math.round(task.duration / STEP);
  for (let k = 0; k <= steps; k++) {
    const t = +(k * STEP).toFixed(4);
    const want = pics.filter(p => Math.abs(p - t) < 1e-6);
    const moves = (task.moves || []).filter((m, i) => m.do === "goTo" && !done.has(i) && m.at <= t + 1e-9).map(m => m.to);
    (task.moves || []).forEach((m, i) => { if (m.do === "goTo" && m.at <= t + 1e-9) done.add(i); });
    const view = viewAt(task, t);
    // settled once a second of world time (the life's blocks are fetched 600 m ahead of its window, and nothing
    // here moves 600 m in a second) and before each picture
    const settle = want.length > 0 || k % SETTLE_EVERY === 0;
    const shot = await page.evaluate(async ([moves, view, take, settle]) => {
      const w = window.__world;
      for (const [x, z] of moves) w.act("walker", "goTo", x, z);
      if (view) w.view(view.eye, view.target);
      if (settle) await w.settle();
      return take ? w.picture(0.9) : null;
    }, [moves, view, want.length > 0, settle]);
    if (shot) {
      const bytes = Buffer.from(shot.slice(shot.indexOf(",") + 1), "base64");
      const pic = { t, data: bytes, sha256: createHash("sha256").update(bytes).digest("hex") };
      pictures.push(pic);
      if (onPicture) await onPicture(pic);
    }
    if (k < steps) await page.evaluate(dt => { window.__world.advance(dt); }, STEP);
  }
  const state = await page.evaluate(() => {
    const st = window.__world.state();
    const pick = (o, keys) => (o ? Object.fromEntries(keys.map(k => [k, o[k]])) : null);
    return { traffic: pick(st.counts.traffic, ["moving", "near", "target", "exits", "rehomed"]),
      crowd: pick(st.counts.crowd, ["downtown", "people", "nearFocus", "crossed", "outOfDoors", "inDoors"]),
      roadnet: pick(st.counts.roadnet, ["version", "holds", "closed", "window"]), walker: pick(st.counts.walker, ["position", "heading"]),
      signals: pick(st.counts.signals, ["time", "hour"]), title: document.title };
  });
  return { query, pictures, state };
}
