// C04, the page tests' helpers: open the built page in test mode, look from a spot, wait for its tiles. The way NYC
// World's page tests drive window.__world (web/tests/seam1/real-helpers.js, commit 9030633), for California's page.
import { createReadStream } from "node:fs";
import { createGunzip } from "node:zlib";
import { createInterface } from "node:readline";

export async function open(page, query = "") {
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto(`./?test=1&mouse=drag${query ? "&" + query : ""}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 200_000 });
  return errors;
}

// stand at a spot of the index (data/index.json spots): eye height looking along its heading, or high above
export async function lookFrom(page, id) {
  return page.evaluate(async id => {
    const w = window.__world;
    const s = w.index().spots.find(s => s.id === id);
    const head = (s.heading ?? 0) * Math.PI / 180, fx = Math.sin(head), fz = -Math.cos(head), back = s.back_m || 0;
    w.view([s.xz[0] - fx * back, 600, s.xz[1] - fz * back], [s.xz[0], 0, s.xz[1]]);
    w.advance(0.1);
    await w.settle();
    let eye, target;
    if (s.above_m) {
      const g = w.act("ground", "height", s.xz[0], s.xz[1]) ?? 0;
      eye = [s.xz[0] - 2600, g + s.above_m, s.xz[1] + 3600];
      target = [s.xz[0] + 600, g, s.xz[1] - 900];
    } else {
      const ex = s.xz[0] - fx * back, ez = s.xz[1] - fz * back;
      const g = s.y ?? (w.act("walk", "height", ex, ez) ?? w.act("ground", "height", ex, ez) ?? 0);
      eye = [ex, g + 1.65, ez];
      target = [ex + fx * 60, g + 1.65 + (back ? 12 : 1.5), ez + fz * 60];
    }
    w.view(eye, target);
    w.advance(0.1);
    await w.settle();
    return { spot: s, eye, target };
  }, id);
}

// the median time of one picture (draw and encode, as a call takes it), over five after a warm-up
export async function pictureMs(page) {
  return page.evaluate(() => {
    const w = window.__world;
    w.picture(0.9);
    const t = [];
    for (let i = 0; i < 5; i++) { const t0 = performance.now(); w.picture(0.9); t.push(performance.now() - t0); }
    t.sort((a, b) => a - b);
    return t[2];
  });
}

export const SPOTS = ["market-4th", "russian-hill", "bay-bridge", "oakland", "san-jose", "above-sf"];

// a street's centre lines on the frozen release itself (releases/<release>/map2d_bayarea.ndjson.gz, or
// CALIFORNIAWORLD_RELEASE_MAP), as the map names it: an independent source for where a walk should be
export async function streetLines(name) {
  const file = process.env.CALIFORNIAWORLD_RELEASE_MAP || new URL("../../releases/map2d/map2d_bayarea.ndjson.gz", import.meta.url).pathname;
  const lines = [];
  const rl = createInterface({ input: createReadStream(file).pipe(createGunzip()), crlfDelay: Infinity });
  for await (const line of rl) {
    if (line.includes('"kind":"street"') && line.includes(`"name":"${name}"`)) lines.push(JSON.parse(line).geometry.coordinates);
  }
  return lines;
}

// how far a point is from the nearest of some polylines
export function distanceTo(lines, x, z) {
  let best = Infinity;
  for (const c of lines) for (let i = 0; i + 1 < c.length; i++) {
    const [ax, az] = c[i], [bx, bz] = c[i + 1], ux = bx - ax, uz = bz - az, L2 = ux * ux + uz * uz || 1e-9;
    const t = Math.max(0, Math.min(1, ((x - ax) * ux + (z - az) * uz) / L2));
    best = Math.min(best, Math.hypot(x - ax - t * ux, z - az - t * uz));
  }
  return best;
}
