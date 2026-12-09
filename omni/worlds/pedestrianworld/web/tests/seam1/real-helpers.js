// the real Midtown's page tests: the stage built so far, the frozen map's own frame (read from the copy of the
// release, not from anything the 3D build wrote), and known places by their Wikipedia or survey coordinates. The
// built data and the release copy are found as pytest finds them (paths.city3d_data and paths.release_copy in
// config/world.yaml, or PEDESTRIANWORLD_CITY3D_DATA and PEDESTRIANWORLD_RELEASE_COPY).
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { worldPath } from "../world-paths.js";

export const INDEX_PATH = join(worldPath("city3d_data"), "index.json");
export const BUILT = existsSync(INDEX_PATH);
export const INDEX = BUILT ? JSON.parse(readFileSync(INDEX_PATH, "utf8")) : null;
export const STAGE = INDEX?.stage?.n ?? 0;
// the Manhattan grid's turn east of true north (compass degrees up an avenue) and the kerb's height: config
// city3d.grid_deg and kerb_m, which the build carries into the index
export const UPTOWN = INDEX?.grid_deg ?? NaN;
export const KERB = INDEX?.kerb_m ?? NaN;
// unit steps in plan metres up an avenue and east along a street
const g = UPTOWN * Math.PI / 180;
export const GRID = { up: [Math.sin(g), -Math.cos(g)], east: [Math.cos(g), Math.sin(g)] };

// the release copy the build read (<release copy>/<release>/midtown.geojson): its header's frame and its features
let release = null;
export function releaseMap() {
  if (!release) release = JSON.parse(readFileSync(join(worldPath("release_copy"), INDEX.release.name, "midtown.geojson"), "utf8"));
  return release;
}

// plane geometry on the map's GeoJSON (plan metres): a polygon's outer rings, the middle of its first ring, whether a
// point is inside a ring (even-odd ray casting, W. Randolph Franklin's PNPOLY), and how far a point is from a wall
export const rings = g => (g.type === "Polygon" ? [g.coordinates[0]] : g.coordinates.map(p => p[0]));
export const centroid = g => {
  const ring = rings(g)[0], n = ring.length - 1;
  return [ring.slice(0, n).reduce((s, p) => s + p[0], 0) / n, ring.slice(0, n).reduce((s, p) => s + p[1], 0) / n];
};
export const inside = (pt, ring) => {
  let c = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, zi] = ring[i], [xj, zj] = ring[j];
    if ((zi > pt[1]) !== (zj > pt[1]) && pt[0] < (xj - xi) * (pt[1] - zi) / (zj - zi) + xi) c = !c;
  }
  return c;
};
export const segDist = (p, a, b) => {
  const dx = b[0] - a[0], dz = b[1] - a[1], L = dx * dx + dz * dz || 1e-9;
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L));
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dz);
};
export const wallDist = (p, f) => Math.min(...rings(f.geometry).map(r => Math.min(...r.slice(1).map((q, i) => segDist(p, r[i], q)))));
export function plan(lat, lon) {
  const f = releaseMap().properties.frame;
  return [(lon - f.origin.lon) * f.m_per_deg.lon, -(lat - f.origin.lat) * f.m_per_deg.lat];
}

//known places (Wikipedia, read) and crossings (street corners as surveyed, OpenStreetMap)
export const PLACES = {
  grandCentral: { lat: 40.752726, lon: -73.977229 },
  timesSquare: { lat: 40.758, lon: -73.9855 },
  columbusCircle: { lat: 40.768056, lon: -73.981944 },
  unionSquare: { lat: 40.7359, lon: -73.9906 },
  fifthAnd42nd: { lat: 40.75328, lon: -73.98059 },
  firstAnd42nd: { lat: 40.74883, lon: -73.96994 },
};

export async function openReal(page, query = "") {
  await page.goto(`/?test=1&mouse=drag${query ? "&" + query : ""}`);
  await page.waitForFunction(() => window.__world?.ready === true, null, { timeout: 120_000 });
  return () => page.evaluate(() => window.__world.state());
}
