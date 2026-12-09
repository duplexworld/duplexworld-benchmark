// The real Midtown's road signs, as planned (src/real/signplan.js) from the built road network and walk raster. The
// expected values come from elsewhere: the frozen release's building footprints (no post inside one), New York's own
// way of writing street names on its blades, and which way Manhattan's avenues run (NYC DOT; well known: Madison,
// 5th, Lexington and 2nd Avenues one way downtown or uptown, Park Avenue two way).
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { worldPath } from "../world-paths.js";
import { planSigns, thingDiscs, signName } from "../../src/real/signplan.js";

const DATA = worldPath("city3d_data");
const built = existsSync(join(DATA, "network.json"));
let plan = null, index = null, kindAt = null;
function load() {
  if (plan) return;
  index = JSON.parse(readFileSync(join(DATA, "index.json"), "utf8"));
  const doc = JSON.parse(readFileSync(join(DATA, "network.json"), "utf8"));
  const w = index.walk, buf = readFileSync(join(DATA, w.file));
  const runs = new Uint32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
  const base = new Uint8Array(w.nx * w.nz);
  let at = 0;
  for (const r of runs) { const v = r >>> 24, n = r & 0xffffff; if (v) base.fill(v, at, at + n); at += n; }
  const names = [];
  for (const [k, v] of Object.entries(w.codes)) names[v] = k;
  kindAt = (x, z) => {
    const i = Math.floor((x - w.x0) / w.cell), k = Math.floor((z - w.z0) / w.cell);
    //the page's baseKind: a scenery cell outside the walkable fence reads as the kind beneath
    return i < 0 || k < 0 || i >= w.nx || k >= w.nz ? "none" : (names[base[k * w.nx + i]] || "none").replace(/^scenery_/, "");
  };
  plan = planSigns({ doc, kindAt, poles: index.things.kinds.signal, things: thingDiscs(index) });
}

test("street names are written as New York's blades write them", () => {
  assert.equal(signName("E 44th St"), "E 44 St");
  assert.equal(signName("Madison Ave"), "Madison Av");
  assert.equal(signName("5th Ave"), "5 Av");
  assert.equal(signName("W 21st St"), "W 21 St");
  assert.equal(signName("Ave of the Americas"), "Av of the Americas");
  assert.equal(signName("Broadway"), "Broadway");
});

test("every junction of named streets is signed, the same plan every time", { skip: !built }, () => {
  load();
  const c = plan.counts;
  //(the map: 90 junctions and 293 corners in the box; the old map had over 150 and 450)
  assert.ok(c.junctions > 80 && c.corners > 250, JSON.stringify(c));
  assert.ok(c.unsigned_corners < c.corners * 0.1, JSON.stringify(c));
  assert.equal(c.blades, plan.posts.reduce((t, p) => t + p.blades.length, 0));
  const again = planSigns({ doc: JSON.parse(readFileSync(join(DATA, "network.json"), "utf8")), kindAt,
    poles: index.things.kinds.signal, things: thingDiscs(index) });
  assert.deepEqual(again.posts.map(p => [p.x, p.z]), plan.posts.map(p => [p.x, p.z]));
  // no highway, ramp or viaduct names on a blade; no block numbers
  for (const p of plan.posts) for (const b of p.blades) {
    assert.doesNotMatch(b.says, /Fdr|Roosevelt|Exit|Entrance|Viaduct|\d+(st|nd|rd|th)\b/);
    assert.ok(p.blades.length <= 2);
  }
});

test("no post inside a building of the frozen release, on the roadway or on a crossing", { skip: !built }, () => {
  load();
  const geo = JSON.parse(readFileSync(join(worldPath("release_copy"), index.release.name, "midtown.geojson"), "utf8"));
  const inside = (pt, ring) => {
    let c = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, zi] = ring[i], [xj, zj] = ring[j];
      if ((zi > pt[1]) !== (zj > pt[1]) && pt[0] < (xj - xi) * (pt[1] - zi) / (zj - zi) + xi) c = !c;
    }
    return c;
  };
  const rings = geo.features.filter(f => f.properties.kind === "footprint")
    .flatMap(f => (f.geometry.type === "Polygon" ? [f.geometry.coordinates[0]] : f.geometry.coordinates.map(q => q[0])));
  const fresh = plan.posts.filter(p => !p.onPole);
  for (const p of fresh) {
    assert.ok(!rings.some(r => inside([p.x, p.z], r)), `post at ${p.x}, ${p.z} inside a building`);
    assert.ok(["pavement", "plaza", "pedestrian_plaza", "park"].includes(kindAt(p.x, p.z)), `post at ${p.x}, ${p.z} on ${kindAt(p.x, p.z)}`);
  }
});

test("ONE WAY arrows point the way Manhattan's avenues run; two-way Park Avenue has none", { skip: !built }, () => {
  load();
  const g = index.grid_deg * Math.PI / 180, up = [Math.sin(g), -Math.cos(g)];
  const RUNS = { "Madison Ave": 1, "5th Ave": -1, "Lexington Ave": -1, "2nd Ave": -1, "1st Ave": 1, "3rd Ave": 1, "Ave of the Americas": 1 };
  const seen = {};
  for (const p of plan.posts) for (const r of p.regs) {
    if (r.kind !== "one way") continue;
    assert.notEqual(r.street, "Park Ave");
    if (!(r.street in RUNS)) continue;
    // the viewer faces against the sign's facing; the arrow points to his right or left
    const f = [-r.faces[0], -r.faces[1]], right = [-f[1], f[0]], a = r.arrowRight ? right : [-right[0], -right[1]];
    const d = a[0] * up[0] + a[1] * up[1];
    assert.ok(Math.sign(d) === RUNS[r.street], `${r.street} arrow ${d.toFixed(2)} at ${p.x}, ${p.z}`);
    seen[r.street] = (seen[r.street] || 0) + 1;
  }
  for (const s of ["Madison Ave", "5th Ave", "Lexington Ave"]) assert.ok(seen[s] > 3, `${s}: ${seen[s]}`);
});

test("no-turn signs stand only where the network has no move for an existing turn", { skip: !built }, () => {
  load();
  const doc = JSON.parse(readFileSync(join(DATA, "network.json"), "utf8"));
  for (const f of plan.forbidden) {
    const from = doc.links[f.from];
    assert.ok(!from.moves.some(m => m.to === f.to), JSON.stringify(f));
    assert.equal(doc.links[f.to].from, from.to); // the turn leaves the same junction
  }
  // E 42nd Street's left turns onto the avenues are banned in the city; the network has them so
  assert.ok(plan.forbidden.some(f => f.fromName === "E 42nd St" && f.type === "left"));
  const noTurn = plan.posts.flatMap(p => p.regs).filter(r => r.kind.startsWith("no "));
  assert.ok(noTurn.length <= plan.forbidden.length && noTurn.length > 0);
});
