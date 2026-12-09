// Seam 2: only models consumed by the OSM city remain in the asset manifest.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

const ROOT = new URL("../..", import.meta.url).pathname;
const manifest = JSON.parse(readFileSync(join(ROOT, "assets/manifest.json"), "utf8"));
const credits = JSON.parse(readFileSync(join(ROOT, "assets/credits.json"), "utf8"));
const ALLOWED = new Set(["CC0-1.0", "CC-BY-3.0", "CC-BY-4.0", "MIT", "original"]);

test("the OSM city keeps only its crowd, props, people and vehicle model categories", () => {
  //crowd: the realistic people (tools/build_people.py)
  assert.deepEqual(Object.keys(manifest.categories).sort(), ["crowd", "people", "props", "vehicles"]);
  for (const [category, entry] of Object.entries(manifest.categories)) {
    for (const file of entry.files) {
      assert.ok(file.startsWith(`public/models/${category}/`), `${file} is outside ${category}`);
      assert.ok(existsSync(join(ROOT, file)), `${file} is missing`);
    }
  }
});

test("every retained model source has an allowed licence", () => {
  for (const [category, entry] of Object.entries(manifest.categories)) {
    for (const source of entry.sources) {
      assert.ok(credits[source], `${category}: ${source} has no credit`);
      assert.ok(ALLOWED.has(credits[source].licence), `${category}: ${source} has licence ${credits[source].licence}`);
    }
  }
});

test("the retained files are exactly the models loaded by the OSM renderer", () => {
  const files = Object.values(manifest.categories).flatMap(entry => entry.files).sort();
  assert.deepEqual(files, [
    "public/models/crowd/crowd-people.glb",
    "public/models/people/caller-moves.glb",
    "public/models/people/caller.vrm",
    "public/models/people/pedestrians.glb",   //
    "public/models/props/props.glb",
    "public/models/props/street.glb",
    "public/models/vehicles/traffic.glb",
  ]);
});
