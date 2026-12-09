// the OSM Midtown's traffic keeps flowing . as observed that "when
// cars collide due to lane changes they are stuck". The page as he watches it, the moving crowd on: at the top levers
// (300 vehicles, 1,500 people) and the defaults, two seeds, the camera low over each of the four review spots in turn
// (close enough that nothing standing in view is taken away), every half second the traffic and the crowd are read
// through test mode and judged by the traffic's own truth (tests/traffic-truth.js: each vehicle's footprint as drawn,
// its waits judged from the map, the signal plan's lights and the people, never from what the engine says): no two
// footprints overlap, and no vehicle stands 120 s with nothing to wait for.
import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { BUILT, INDEX, PLACES, plan, openReal } from "./real-helpers.js";
import { worldPath } from "../world-paths.js";
import { trafficCheck, mapOf } from "../traffic-truth.js";

test.skip(!BUILT || !INDEX?.network, "the real Midtown's road network () is not built");

const FOUR = ["grandCentral", "timesSquare", "unionSquare", "columbusCircle"];
const LEVERS = { top: "traffic=300&people=1500", default: "traffic=80&people=300" };
// the four spots three minutes each, both levers, two seeds; and eight minutes over Times Square at the top levers on
// seed 2, where the page before drew a pickup and an SUV overlapping side by side on 7th Avenue
const CASES = [
  ...["top", "default"].flatMap(lever => [11, 12].map(seed => ({ lever, seed, spots: FOUR, minutes: 3 }))),
  { lever: "top", seed: 2, spots: ["timesSquare"], minutes: 8 },
];

for (const { lever, seed, spots: SPOTS, minutes: MINUTES } of CASES) {
  const query = LEVERS[lever];
  {
    test(`${lever} levers, seed ${seed}: at ${SPOTS.length === 4 ? "the four spots" : SPOTS.join(", ")}, ${MINUTES} min each, no footprints overlap and nobody stands stuck with nothing to wait for`, async ({ page }) => {
      test.setTimeout(1_500_000);
      await openReal(page, `${query}&clock=manual&seed=${seed}`);
      const doc = JSON.parse(readFileSync(join(worldPath("city3d_data"), "network.json"), "utf8"));
      const { links, nodes } = mapOf(doc);
      let red = new Map(), busy = new Set();
      const check = trafficCheck({ links, nodes, light: link => red.get(link) ?? null, crossingBusy: slot => busy.has(slot) });
      let cars = 0, people = 0;
      for (const spot of SPOTS) {
        const [x, z] = plan(PLACES[spot].lat, PLACES[spot].lon);
        await page.evaluate(([x, z]) => {
          const w = window.__world, h = w.act("real-walk", "height", x, z) ?? 0;
          w.view([x + 30, h + 70, z + 45], [x, h, z]);
        }, [x, z]);
        for (let k = 0; k < MINUTES * 120; k += 40) {
          // twenty seconds a call: a look every half second
          const looks = await page.evaluate(n => {
            const w = window.__world, net = w.act("real-roadnet", "net"), out = [];
            for (let i = 0; i < n; i++) {
              w.advance(0.5);
              const t = w.act("real-signals", "now");
              const cars = w.act("real-traffic", "sample");
              const red = {};
              for (const c of cars) {
                if (c.turning || c.link in red) continue;
                const e = net.byId.get(c.link), l = w.act("real-signals", "light", e.to, e.axis);
                red[c.link] = l ? !l.go || l.amber : null;
              }
              const busy = [...w.act("real-crowd", "crosswalks")].flatMap((b, s) => (b ? [s] : []));
              const people = w.act("real-crowd", "sample").map(p => ({ x: p.x, z: p.z }));
              out.push({ t, cars, red, busy, people });
            }
            return out;
          }, 40);
          for (const l of looks) {
            red = new Map(Object.entries(l.red)); busy = new Set(l.busy);
            check.look(l.t, l.cars, l.people);
            cars += l.cars.length; people += l.people.length;
          }
        }
      }
      const r = check.result();
      // (the page takes away a vehicle stuck 90 s where nobody sees it, as made it: how many, for the record)
      const takenAway = await page.evaluate(() => window.__world.state().counts["real-traffic"].takenAway);
      console.log(`${lever} seed ${seed}: ${r.looks} looks, ${Math.round(cars / r.looks)} vehicles and ${Math.round(people / r.looks)} people a look, ${r.overlapPairs} overlapping pairs, ${r.stuck} stuck, ${takenAway} taken away stuck out of sight`);
      // it saw the traffic and the crowd it judged
      expect(r.looks).toBe(SPOTS.length * MINUTES * 120);
      expect(cars / r.looks).toBeGreaterThan(lever === "top" ? 150 : 60);
      expect(people / r.looks).toBeGreaterThan(lever === "top" ? 1000 : 250);
      expect(r.pairs).toEqual([]);
      expect(r.overlapPairs).toBe(0);
      expect(r.stuckList).toEqual([]);
      expect(r.stuck).toBe(0);
    });
  }
}
