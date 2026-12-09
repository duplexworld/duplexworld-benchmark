// the real Midtown's built data (scripts/build_city3d.py into public/real/): raised from the frozen release
// and nothing else, every merged mesh inside its file, the heightfield whole, the elevation's provenance kept. The
// built data and the release copy are found as pytest finds them (paths.city3d_data and paths.release_copy in
// config/world.yaml, or PEDESTRIANWORLD_CITY3D_DATA and PEDESTRIANWORLD_RELEASE_COPY).
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, statSync } from "node:fs";
import { createHash } from "node:crypto";
import { join, resolve } from "node:path";
import { WORLD, worldPath } from "../world-paths.js";

const DATA = worldPath("city3d_data");
const COPY = worldPath("release_copy");
const INDEX = join(DATA, "index.json");
const built = existsSync(INDEX);
const index = built ? JSON.parse(readFileSync(INDEX, "utf8")) : null;

test("the real Midtown is raised from the frozen release as its manifest in git names it", { skip: !built }, () => {
  const manifest = JSON.parse(readFileSync(join(WORLD, "releases", index.release.name, "manifest.json"), "utf8"));
  assert.equal(index.release.tag, manifest.tag);
  assert.equal(index.release.sha256, manifest.files["midtown.geojson"].sha256);
  const copy = join(COPY, index.release.name, "midtown.geojson");
  assert.equal(createHash("sha256").update(readFileSync(copy)).digest("hex"), manifest.files["midtown.geojson"].sha256);
  // the copy the build read is the release copy, never experiments/world/map2d
  assert.equal(resolve(WORLD, index.release.copy), join(COPY, index.release.name));
});

test("the stage is one of six, with its name", { skip: !built }, () => {
  assert.equal(index.stage.of, 6);
  assert.ok(index.stage.n >= 1 && index.stage.n <= 6);
  assert.deepEqual(index.stage.names, ["ground", "roads and pavements", "buildings", "the walker", "street things", "people and cars"]);
});

test("the heightfield is whole and the elevation keeps its provenance", { skip: !built }, () => {
  const hf = index.heightfield;
  assert.equal(statSync(join(DATA, hf.file)).size, hf.nx * hf.nz * 2);
  const prov = JSON.parse(readFileSync(join(worldPath("elevation"), "provenance.json"), "utf8"));
  assert.equal(index.elevation.sha256, prov.file.sha256);
  assert.match(prov.licence, /public domain/);
  for (const k of ["url", "fetched_utc", "licence"]) assert.ok(prov[k], k);
  assert.ok(prov.file.bytes > 1e6 && /^[0-9a-f]{64}$/.test(prov.file.sha256));
});

test("every merged mesh lies inside its layer's file", { skip: !built }, () => {
  for (const [name, info] of Object.entries(index.layers)) {
    const size = statSync(join(DATA, info.file)).size;
    assert.equal(size, info.bytes, name);
    let tris = 0;
    for (const t of info.tiles) {
      assert.ok(t.positions + t.vertices * 12 <= size && t.colours + t.vertices * 4 <= size && t.indices + t.triangles * 12 <= size, `${name} ${t.tile}`);
      if (t.facade !== undefined) assert.ok(t.facade % 4 === 0 && t.facade + t.vertices * 16 <= size, `${name} ${t.tile} facade`); // 
      assert.equal(t.positions % 4, 0); assert.equal(t.indices % 4, 0);
      tris += t.triangles;
    }
    assert.equal(tris, info.triangles, name);
    assert.ok(tris > 0, name);
  }
});

test("no em or en dashes in what the real Midtown's page shows or reads", { skip: !built }, () => {
  const text = readFileSync(INDEX, "utf8");
  assert.ok(!/[\u2013\u2014]/.test(text));
});

test("every building has a facade recorded with its reason, and the lane paint and its records are built", { skip: !built }, () => {
  const b = index.layers.buildings;
  assert.ok(b.facades, "facades");
  const f = JSON.parse(readFileSync(join(DATA, b.facades.file), "utf8")).buildings;
  if (b.facades.mode === "all") assert.equal(f.length, b.footprints);
  for (const r of f) assert.ok(["curtain", "ribbon", "punched", "panel", "blank"].includes(r.type) && r.why, r.id);
  for (const k of ["paint_paint", "paint_bus", "paint_bike"]) assert.ok(index.layers[k]?.triangles > 0, k);
  const lanes = JSON.parse(readFileSync(join(DATA, "lanes.json"), "utf8")).lanes;
  assert.ok(lanes.some(l => l.kind === "bus_lane") && lanes.some(l => l.kind === "bike_lane"));
  assert.ok(Object.values(index.sources).some(s => /OpenStreetMap/.test(s.credit || "")));
});
