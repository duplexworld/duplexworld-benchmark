// C08, no traffic knots on the page with the crowd on . Modelled on NYC World's
// web/tests/seam1/real-lanes.spec.js (tag N14-lane-change-fix, commit d3aec2f): the page as the watches it, the moving
// crowd on, at the top levers (300 vehicles, 1,500 people) and the defaults (80, 300), two seeds, the camera low over
// each downtown spot in turn (close enough that nothing standing in view is taken away), every half second the traffic
// and the crowd are read through test mode and judged by the traffic's own truth (tests/traffic-truth.js: each
// vehicle's footprint as drawn, its waits judged from the map, the signal plan's lights and the people, never from what
// the engine says): no two footprints overlap, no vehicle stands 120 s with nothing to wait for, and no vehicle's body
// touches anyone (within a person's 0.28 m, C06's check).
import { test, expect } from "@playwright/test";
import { open } from "./helpers.js";
import { trafficCheck } from "./traffic-truth.js";

// the spots inside the three downtowns, where the crowd walks (Russian Hill at the edge of San Francisco's)
const SPOTS = ["market-4th", "russian-hill", "oakland", "san-jose"];
const LEVERS = { top: "traffic=300&people=1500", default: "traffic=80&people=300" };
const MINUTES = 3;
const CASES = ["top", "default"].flatMap(lever => [11, 12].map(seed => ({ lever, seed })));

for (const { lever, seed } of CASES) {
  test(`C08: ${lever} levers, seed ${seed}, the crowd on: round the downtowns, ${MINUTES} min each, no footprints overlap, nobody stands stuck with nothing to wait for, no car touches anyone`, async ({ page }) => {
    test.setTimeout(1_500_000);
    await open(page, `${LEVERS[lever]}&clock=manual&seed=${seed}`);
    const links = {}, nodes = {};
    let red = new Map(), busy = new Set();
    const check = trafficCheck({ links, nodes, light: link => red.get(link) ?? null, crossingBusy: slot => busy.has(slot) });
    let cars = 0, people = 0;
    const touched = [];
    for (const spot of SPOTS) {
      await page.evaluate(async spot => {
        const w = window.__world, xz = w.index().spots.find(s => s.id === spot).xz;
        w.view([xz[0] + 30, 600, xz[1] + 45], [xz[0], 0, xz[1]]); w.advance(0.05); await w.settle();
        const h = w.act("walk", "height", xz[0], xz[1]) ?? w.act("ground", "height", xz[0], xz[1]) ?? 0;
        w.view([xz[0] + 30, h + 70, xz[1] + 45], [xz[0], h, xz[1]]); w.advance(0.05); await w.settle();
        w.advance(20); // (the life gathers round the new focus)
      }, spot);
      for (let k = 0; k < MINUTES * 120; k += 40) {
        // twenty seconds a call: a look every half second
        const looks = await page.evaluate(n => {
          const w = window.__world, net = w.act("roadnet", "net"), out = [];
          for (let i = 0; i < n; i++) {
            w.advance(0.5);
            const t = w.act("signals", "now");
            const cars = w.act("traffic", "sample");
            const red = {}, links = {}, nodes = {};
            for (const c of cars) for (const id of [c.link, c.next]) {
              if (!id || id in links) continue;
              const e = net.byId.get(id);
              if (!e) continue;
              links[id] = { to: e.to, sStop: e.sStop, cwIn: e.cwIn, cwOut: e.cwOut };
              const n = net.nodeById.get(e.to);
              if (n) nodes[e.to] = { x: n.x, z: n.z };
              const l = w.act("signals", "light", e.to, e.axis);
              red[id] = l ? !l.go || l.amber : null;
            }
            const busy = [...w.act("crowd", "crosswalks")].flatMap((b, s) => (b ? [s] : []));
            const people = w.act("crowd", "sample").map(p => ({ x: p.x, z: p.z, y: p.y }));
            out.push({ t, cars, red, links, nodes, busy, people });
          }
          return out;
        }, 40);
        for (const l of looks) {
          red = new Map(Object.entries(l.red)); busy = new Set(l.busy);
          Object.assign(links, l.links); Object.assign(nodes, l.nodes);
          check.look(l.t, l.cars, l.people);
          cars += l.cars.length; people += l.people.length;
          for (const p of l.people) for (const v of l.cars) {
            const dx = p.x - v.x, dz = p.z - v.z;
            if (Math.abs(dx) > 12 || Math.abs(dz) > 12 || Math.abs(p.y - v.y) > 2.5) continue;
            if (Math.abs(dx * v.dx + dz * v.dz) < v.length / 2 + 0.28 && Math.abs(-dx * v.dz + dz * v.dx) < v.width / 2 + 0.28) touched.push([spot, v.id, +l.t.toFixed(2)]);
          }
        }
      }
    }
    const r = check.result();
    // (the page takes away a vehicle stuck 90 s where nobody sees it, as C06 made it: how many, for the record)
    const takenAway = await page.evaluate(() => window.__world.state().counts.traffic.takenAway);
    console.log(`C08 ${lever} seed ${seed}: ${r.looks} looks, ${Math.round(cars / r.looks)} vehicles and ${Math.round(people / r.looks)} people a look, ` +
      `${r.overlapPairs} overlapping pairs, ${r.stuck} stuck ${JSON.stringify(r.stuckList.slice(0, 3))}, ${touched.length} touches, ${takenAway} taken away stuck out of sight`);
    // it saw the traffic and the crowd it judged
    expect(r.looks).toBe(SPOTS.length * MINUTES * 120);
    expect(cars / r.looks).toBeGreaterThan(lever === "top" ? 150 : 60);
    expect(people / r.looks).toBeGreaterThan(lever === "top" ? 900 : 200);
    expect(r.pairs).toEqual([]);
    expect(r.overlapPairs).toBe(0);
    expect(r.stuckList).toEqual([]);
    expect(r.stuck).toBe(0);
    expect(touched.slice(0, 5)).toEqual([]);
  });
}
