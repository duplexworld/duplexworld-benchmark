// C07 stage 1, Seam 2: the traffic soak (web/tools/soak.mjs) over C04's six spots, a freeway interchange and the Bay
// Bridge's east span, at the traffic lever's default (80) and its top (300), seeds 1 to 3, ten minutes of world time
// each, on the built road network, with nobody taken away for standing still. Its checks are its own (rectangles,
// the signal plan's clock, what lies in front of whom), never the engine's reasons. C06's engine, measured the same
// way, is docs/review/c07/stage1/soak-before.json: the counts this must come down from.
//
// C08 : judged by the traffic truth too (tests/traffic-truth.js, NYC World's N14), and
// at the default lever nobody stuck by either judge, the Alemany V included (C07 let it be); at the top lever what is
// left of the knots (the spec's Notes say where and why) bound to C08's own measured counts, so it can only come down.
//
// Skipped when the road network is not built on this machine (experiments/world/city3d/data/network).
//
//cd web && node --test tests/seam2/soak.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../../..");
const yaml = readFileSync(resolve(ROOT, "config/world.yaml"), "utf8");
const PAGE = resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]);
const built = existsSync(resolve(PAGE, "data/network"));
const BEFORE = JSON.parse(readFileSync(resolve(ROOT, "docs/review/c07/stage1/soak-before.json"), "utf8"));
const C07 = JSON.parse(readFileSync(resolve(ROOT, "docs/review/c08/stage1/soak-before.json"), "utf8"));
// C08's own counts at the top lever (docs/review/c08/soak-after.json); C11's (docs/review/c11/soak-after.json, the
// joins, the tapers, the second drawings, the bends): the bound what is left must stay within
export const C08_TOP = { truthStuck: 257, stuck: 361, stuckPairs: 11 };
export const C11_TOP = { truthStuck: 55, stuck: 72, stuckPairs: 0 };

test("the soak: no two vehicles overlap; at the default lever nobody is stuck by either judge; at the top, C11's knots bound", { skip: !built && "the road network is not built here", timeout: 900_000 }, () => {
  const out = join(mkdtempSync(join(tmpdir(), "soak-")), "soak.json");
  execFileSync(process.execPath, [resolve(HERE, "../../tools/soak.mjs"), "--all", "--seconds", "600", "--jobs", "12", "--out", out], { stdio: "inherit" });
  const { results, total } = JSON.parse(readFileSync(out, "utf8"));
  console.log(`C06: ${JSON.stringify(BEFORE.total)}\nC07: ${JSON.stringify(C07.total)}\nC08: ${JSON.stringify(total)}`);
  assert.equal(results.length, 48);
  for (const r of results) {
    assert.equal(r.overlapPairs, 0, `${r.spot} at ${r.traffic}, seed ${r.seed}: ${r.examplePairs.join(" ")}`);
    assert.ok(r.meanVehicles > 0.8 * r.target, `${r.spot}: ${r.meanVehicles} of ${r.target} vehicles`);
    assert.ok(r.movingShare > 0.3, `${r.spot} at ${r.traffic}, seed ${r.seed}: ${r.movingShare} of them moving`);
    if (r.traffic === 80) {
      assert.equal(r.truthStuck, 0, `${r.spot} at 80, seed ${r.seed}: ${JSON.stringify(r.truthStuckList[0])}`);
      assert.equal(r.stuck, 0, `${r.spot} at 80, seed ${r.seed}: ${JSON.stringify(r.stuckList[0])}`);
    }
  }
  const top = { truthStuck: 0, stuck: 0, stuckPairs: 0 };
  for (const r of results) if (r.traffic === 300) for (const k of Object.keys(top)) top[k] += r[k];
  for (const k of Object.keys(top)) assert.ok(top[k] <= C11_TOP[k], `the top lever's ${k}: ${top[k]}, C11 measured ${C11_TOP[k]} (C08 ${C08_TOP[k]})`);
  // (and still four fifths and more under C06's, and under C07's)
  assert.ok(total.stuck <= 0.2 * BEFORE.total.stuck && total.stuckPairs <= 0.2 * BEFORE.total.stuckPairs, JSON.stringify(total));
  assert.ok(total.truthStuck < C07.total.truthStuck && total.stuck < C07.total.stuck, JSON.stringify(total));
});
