// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/data.js; adapted for California (below).
// C04, the Bay Area in 3D: its built data (scripts/build_city3d.py writes data/ beside the page): the index, and the
// tile files, each a JSON header and its arrays (src/city3d/mesh.py TileFile), drawn unlit with baked vertex colours.
// Takes NYC World's web/src/real/data.js (commit 9030633: loadIndex, flatMaterial, a mesh per tile with its box for
// culling by distance) and adapts it to tiles fetched one by one: positions are relative to each tile's corner (the
// mesh sits there), so San Jose, 60 km from the origin, keeps its precision.
//
// Paths are relative to the page (import.meta.env.BASE_URL, "./" in the viewer's copy), so the same build works from
// experiments/world/city3d/ on the 5331 viewer and from any other static server.
import * as THREE from "three";
// C04 meshopt prototype: tiles may ship with mesh sections meshopt-encoded (codec === "meshopt", written by
// web/tools/meshopt-rewrite.mjs). three 0.160 ships this decoder; it is the same codec glTF uses. Sections without
// codec set are parsed raw exactly as before, so old tiles are unaffected.
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";

export const BASE = (import.meta.env?.BASE_URL) || "/";

// The decoder's wasm must be ready before the first meshopt decode. Await this once before using tiles; it resolves
// immediately on later calls. Harmless for raw-only tile sets (the decoder just never runs).
export const meshoptReady = MeshoptDecoder.ready;
export const url = path => `${BASE}${path}`;

let indexPromise = null;
export const loadIndex = () => (indexPromise ||= fetch(url("data/index.json")).then(r => {
  if (!r.ok) throw new Error(`data/index.json: ${r.status} (build it: scripts/build_city3d.py)`);
  return r.json();
}));
const jsonCache = new Map();
export const loadJson = name => {
  if (!jsonCache.has(name)) jsonCache.set(name, fetch(url(`data/${name}`)).then(r => {
    if (!r.ok) throw new Error(`data/${name}: ${r.status}`);
    return r.json();
  }));
  return jsonCache.get(name);
};

// one tile file: { header, buf } (buf the arrays after the header)
export async function fetchTile(path, signal) {
  const r = await fetch(url(`data/${path}`), { signal });
  if (!r.ok) throw new Error(`data/${path}: ${r.status}`);
  const b = await r.arrayBuffer();
  const n = new DataView(b).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(b, 4, n)));
  return { header, buf: b.slice(4 + n) };
}

export const flatMaterial = (extra = {}) => new THREE.MeshBasicMaterial({ vertexColors: true, fog: true, ...extra });

// a mesh section of a tile as a THREE.Mesh at the tile's corner, or null
export function sectionMesh(tile, name, material) {
  const e = tile.header.sections[name];
  if (!e || !e.vertices) return null;
  const g = new THREE.BufferGeometry();
  let positions, colours, I;
  if (e.codec === "meshopt") {
    // Decode the three blobs back to the exact typed arrays the raw path produces, then continue identically.
    // decodeVertexBuffer / decodeIndexBuffer write into a Uint8Array target of the decoded byte length.
    const v = e.vertices, t = e.triangles, idxSize = e.idx_size;
    const posU8 = new Uint8Array(v * 3 * 4);
    MeshoptDecoder.decodeVertexBuffer(posU8, v, e.pos_stride, new Uint8Array(tile.buf, e.positions, e.enc_positions_bytes));
    positions = new Float32Array(posU8.buffer, 0, v * 3);
    const colU8 = new Uint8Array(v * 4);
    MeshoptDecoder.decodeVertexBuffer(colU8, v, e.col_stride, new Uint8Array(tile.buf, e.colours, e.enc_colours_bytes));
    colours = colU8;
    const idxU8 = new Uint8Array(t * 3 * idxSize);
    MeshoptDecoder.decodeIndexBuffer(idxU8, t * 3, idxSize, new Uint8Array(tile.buf, e.indices, e.enc_indices_bytes));
    I = idxSize === 2 ? new Uint16Array(idxU8.buffer, 0, t * 3) : new Uint32Array(idxU8.buffer, 0, t * 3);
  } else {
    positions = new Float32Array(tile.buf, e.positions, e.vertices * 3);
    colours = new Uint8Array(tile.buf, e.colours, e.vertices * 4);
    I = e.index === "u16" ? new Uint16Array(tile.buf, e.indices, e.triangles * 3) : new Uint32Array(tile.buf, e.indices, e.triangles * 3);
  }
  g.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  g.setAttribute("color", new THREE.BufferAttribute(colours, 4, true));
  g.setIndex(new THREE.BufferAttribute(I, 1));
  const [ox, oz] = tile.header.origin;
  const [x0, y0, z0, x1, y1, z1] = e.box;
  g.boundingBox = new THREE.Box3(new THREE.Vector3(x0 - ox, y0, z0 - oz), new THREE.Vector3(x1 - ox, y1, z1 - oz));
  g.boundingSphere = g.boundingBox.getBoundingSphere(new THREE.Sphere());
  const m = new THREE.Mesh(g, material);
  m.name = `${name}:${tile.header.tile.join("_")}`;
  m.position.set(ox, 0, oz);
  m.updateMatrix();
  m.matrixAutoUpdate = false;
  m.userData.box = [x0, z0, x1, z1];
  m.userData.triangles = e.triangles;
  return m;
}

// a tile's heightfield: int16 centimetres every `cell` metres from (x0, z0), bilinear between nodes, the same numbers
// the build stood everything on
export function heightfield(tile, name = "heights") {
  const e = tile.header.sections[name];
  if (!e) return null;
  const cm = new Int16Array(tile.buf, e.offset, e.nx * e.nz);
  const { x0, z0, cell, nx, nz, scale } = e;
  return {
    box: [x0, z0, x0 + (nx - 1) * cell, z0 + (nz - 1) * cell],
    at(x, z) {
      const u = Math.min(Math.max((x - x0) / cell, 0), nx - 1.000001), v = Math.min(Math.max((z - z0) / cell, 0), nz - 1.000001);
      const i = Math.floor(u), k = Math.floor(v), fu = u - i, fv = v - k, r = k * nx + i;
      return ((cm[r] * (1 - fu) + cm[r + 1] * fu) * (1 - fv) + (cm[r + nx] * (1 - fu) + cm[r + nx + 1] * fu) * fv) * scale;
    },
  };
}

// how far a box [x0, z0, x1, z1] is from the camera across the ground
export function boxDistance(box, x, z) {
  const dx = Math.max(box[0] - x, 0, x - box[2]), dz = Math.max(box[1] - z, 0, z - box[3]);
  return Math.hypot(dx, dz);
}

// show only the meshes within `reach` metres of the camera (across the ground), so far tiles cost nothing
export function cullByDistance(meshes, camera, reach) {
  const x = camera.position.x, z = camera.position.z;
  let shown = 0;
  for (const m of meshes) {
    m.visible = boxDistance(m.userData.box, x, z) < reach;
    if (m.visible) shown++;
  }
  return shown;
}

export function disposeMeshes(group, meshes) {
  for (const m of meshes) { group.remove(m); m.geometry.dispose(); }
}
