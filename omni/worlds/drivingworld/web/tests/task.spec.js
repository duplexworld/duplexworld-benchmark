// C06, a task replays byte for byte ("in a task"): a task of config/tasks/ cut short, run
// three times in fresh pages through the runner the tasks use (tools/tasks.mjs), gives the same pictures to the
// byte; another seed another life; the levers (people, traffic, a closure) do what they say. As NYC World's
// tests/test_moving.py does through its sidecar (tag N13-moving-life, commit 5b96ada).
import { test, expect } from "@playwright/test";
import { readTask, runTask } from "../tools/tasks.mjs";
import { TEST_URL } from "../playwright.config.js";

const TASKS = new URL("../../config/tasks/", import.meta.url).pathname;
const short = (id, duration, pictures, extra = {}) => ({ ...readTask(`${TASKS}${id}.yaml`), duration, pictures, ...extra });

test.describe.configure({ mode: "serial" });

test("a task run three times gives the same pictures, byte for byte", async ({ browser }) => {
  test.setTimeout(900_000);
  for (const task of [short("market-walk", 15, [5, 15]), short("bay-bridge-ride", 10, [5, 10])]) {
    const runs = [];
    for (let i = 0; i < 3; i++) {
      const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
      const page = await context.newPage();
      runs.push(await runTask(page, task, { base: TEST_URL }));
      await context.close();
    }
    const sums = runs.map(r => r.pictures.map(p => p.sha256));
    console.log(`${task.id}: ${sums[0].map(s => s.slice(0, 12)).join(", ")}`);
    expect(sums[0].length).toBe(task.pictures.length);
    expect(sums[1]).toEqual(sums[0]);
    expect(sums[2]).toEqual(sums[0]);
    expect(runs[0].state.roadnet.holds).toBe(0);
    expect(runs[0].state.traffic.near).toBeGreaterThan(50);
  }
});

test("the levers: another seed another life; people, traffic and a closure as set", async ({ browser }) => {
  test.setTimeout(900_000);
  const run = async task => {
    const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    const page = await context.newPage();
    const r = await runTask(page, task, { base: TEST_URL });
    const extra = await page.evaluate(() => ({ closed: window.__world.act("roadnet", "closed").length,
      life: JSON.stringify([window.__world.act("traffic", "sample").map(v => [v.kind, v.x, v.z]), window.__world.act("crowd", "sample").map(q => [q.look, q.x, q.z])]),
      closures: window.__world.act("walk", "closures").length,
      settings: window.__world.state().settings }));
    await context.close();
    return { ...r, ...extra };
  };
  const a = await run(short("market-walk", 10, [10]));
  const b = await run(short("market-walk", 10, [10], { seed: 2 }));
  expect(b.life).not.toBe(a.life); // another seed: other cars and people, elsewhere
  const low = await run(short("market-walk", 10, [10], { levers: { people: 300, traffic: 80, closures: [] } }));
  expect(low.settings.people).toBe(300);
  expect(low.settings.traffic).toBe(80);
  expect(low.state.crowd.people).toBe(300);
  expect(low.state.traffic.target).toBe(80);
  expect(a.settings.people).toBe(1500);
  expect(a.state.crowd.people).toBeGreaterThan(1400);
  expect(a.state.traffic.target).toBe(300);
  const closure = await run(short("mission-closure", 10, [10]));
  expect(closure.closures).toBe(1);
  expect(closure.closed).toBeGreaterThan(0);
  // he was sent through it: refused, he is still on his side of it
  const t = readTask(`${TASKS}mission-closure.yaml`);
  const [ax, az, bx, bz] = t.levers.closures[0];
  const side = (x, z) => Math.sign((bx - ax) * (z - az) - (bz - az) * (x - ax));
  expect(side(closure.state.walker.position.x, closure.state.walker.position.z)).toBe(side(t.start.walker[0], t.start.walker[1]));
  expect(side(t.moves[0].to[0], t.moves[0].to[1])).not.toBe(side(t.start.walker[0], t.start.walker[1])); // (sent across it)
});
