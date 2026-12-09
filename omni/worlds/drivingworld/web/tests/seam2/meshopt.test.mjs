// C04 meshopt prototype, Seam 2: the loader decodes meshopt-encoded tiles through the real sectionMesh path.
// Runs the actual web/src/real/data.js (sectionMesh, meshoptReady, flatMaterial) against a meshopt tile written by
// web/tools/meshopt-rewrite.mjs, and against the raw original, and checks the decoded geometry matches: same vertex
// and triangle counts, same bounding box, and every triangle preserved up to the meshopt index codec's winding-
// preserving rotation. A raw tile (no codec flag) must still load exactly as before.
//
//cd web && node --test tests/seam2/meshopt.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync, readdirSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import * as THREE from "three";
import { sectionMesh, meshoptReady, flatMaterial } from "../../src/real/data.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, "..", "..", ".."); // web/tests/seam2 -> web -> repo root
const RAW_DIR = join(REPO, "experiments/world/city3d/data/tiles/8");
const PROTO_DIR = join(REPO, "experiments/world/city3d-meshopt-proto/data/tiles/8");

// Build the { header, buf } shape that fetchTile returns, straight from a .bin on disk.
function loadTile(file) {
  const b = readFileSync(file);
  const n = b.readUInt32LE(0);
  const header = JSON.parse(b.slice(4, 4 + n).toString("utf8"));
  // buf must be an ArrayBuffer whose offset 0 is the first blob byte, as new Float32Array(tile.buf, offset, ...) expects
  const slice = b.subarray(4 + n);
  const buf = slice.buffer.slice(slice.byteOffset, slice.byteOffset + slice.byteLength);
  return { header, buf };
}

function firstMeshTile() {
  const files = readdirSync(PROTO_DIR).filter((f) => f.endsWith(".bin")).sort();
  for (const f of files) {
    const t = loadTile(join(PROTO_DIR, f));
    const mesh = Object.entries(t.header.sections).find(([, e]) => e.codec === "meshopt");
    if (mesh) return { file: f, name: mesh[0] };
  }
  return null;
}

test("meshopt prototype tiles exist (run web/tools/meshopt-rewrite.mjs first)", () => {
  assert.ok(existsSync(PROTO_DIR), `no proto tiles at ${PROTO_DIR}`);
  assert.ok(readdirSync(PROTO_DIR).some((f) => f.endsWith(".bin")), "no .bin proto tiles");
});

test("sectionMesh decodes a meshopt section into a valid BufferGeometry", async () => {
  await meshoptReady;
  const pick = firstMeshTile();
  assert.ok(pick, "no meshopt-encoded mesh section found in proto tiles");

  const protoTile = loadTile(join(PROTO_DIR, pick.file));
  const rawTile = loadTile(join(RAW_DIR, pick.file));
  const mat = flatMaterial();

  const encE = protoTile.header.sections[pick.name];
  assert.equal(encE.codec, "meshopt", "picked section should carry the meshopt codec flag");

  const mDec = sectionMesh(protoTile, pick.name, mat);
  const mRaw = sectionMesh(rawTile, pick.name, mat);
  assert.ok(mDec instanceof THREE.Mesh, "decoded section should be a THREE.Mesh");

  const gDec = mDec.geometry, gRaw = mRaw.geometry;
  const posDec = gDec.getAttribute("position");
  const colDec = gDec.getAttribute("color");
  const idxDec = gDec.getIndex();

  // counts match the header and the raw tile
  assert.equal(posDec.count, encE.vertices, "vertex count");
  assert.equal(posDec.count, gRaw.getAttribute("position").count, "vertex count vs raw");
  assert.equal(idxDec.count, encE.triangles * 3, "index count");
  assert.equal(idxDec.count, gRaw.getIndex().count, "index count vs raw");
  assert.equal(colDec.count, encE.vertices, "colour count");
  assert.equal(colDec.itemSize, 4, "colour is vec4");
  assert.equal(colDec.normalized, true, "colour normalized");

  // positions byte-exact to raw
  const pRaw = gRaw.getAttribute("position").array;
  const pDec = posDec.array;
  assert.equal(pDec.length, pRaw.length);
  for (let i = 0; i < pRaw.length; i++) assert.equal(pDec[i], pRaw[i], `position[${i}]`);

  // colours byte-exact to raw
  const cRaw = gRaw.getAttribute("color").array;
  const cDec = colDec.array;
  for (let i = 0; i < cRaw.length; i++) assert.equal(cDec[i], cRaw[i], `colour[${i}]`);

  // indices: every triangle preserved up to winding-preserving cyclic rotation
  const iRaw = gRaw.getIndex().array, iDec = idxDec.array;
  const t = encE.triangles;
  for (let i = 0; i < t; i++) {
    const a0 = iRaw[i * 3], a1 = iRaw[i * 3 + 1], a2 = iRaw[i * 3 + 2];
    const b0 = iDec[i * 3], b1 = iDec[i * 3 + 1], b2 = iDec[i * 3 + 2];
    const ok = (b0 === a0 && b1 === a1 && b2 === a2) || (b0 === a1 && b1 === a2 && b2 === a0) || (b0 === a2 && b1 === a0 && b2 === a1);
    assert.ok(ok, `triangle ${i}: raw [${a0},${a1},${a2}] vs decoded [${b0},${b1},${b2}] is not a winding-preserving rotation`);
  }

  // a usable, non-empty bounding box (geometry actually occupies space)
  assert.ok(gDec.boundingBox, "bounding box set");
  const size = gDec.boundingBox.getSize(new THREE.Vector3());
  assert.ok(size.x > 0 && size.z > 0, `bounding box should have extent, got ${size.x}x${size.y}x${size.z}`);
  assert.ok(mDec.userData.triangles === encE.triangles, "userData triangles");
});

test("sectionMesh still loads a raw (no codec) section unchanged", async () => {
  // A raw tile has no codec flag; this is the unchanged path and must keep working.
  const files = readdirSync(RAW_DIR).filter((f) => f.endsWith(".bin")).sort();
  const rawTile = loadTile(join(RAW_DIR, files[0]));
  const name = Object.entries(rawTile.header.sections).find(([, e]) => e.vertices && e.codec === undefined)?.[0];
  assert.ok(name, "raw tile should have a plain mesh section with no codec flag");
  const m = sectionMesh(rawTile, name, flatMaterial());
  assert.ok(m instanceof THREE.Mesh);
  assert.ok(m.geometry.getAttribute("position").count > 0);
  assert.ok(m.geometry.getIndex().count > 0);
});
