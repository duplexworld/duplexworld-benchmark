// the real Midtown: its built data (scripts/build_city3d.py writes public/real/): the index, the ground's
// heightfield, and the merged meshes of a layer, one per tile, drawn unlit with their baked vertex colours.
//
// Paths are relative to the page's base (import.meta.env.BASE_URL), so the same build works from web/dist (the
// sidecar's page, base "/") and from the viewer's copy under experiments/world/city3d/ (base "./").
import * as THREE from "three";

export const BASE = import.meta.env.BASE_URL || "/";
export const url = path => `${BASE}${path}`;

const cache = new Map();
function once(key, make) {
  if (!cache.has(key)) cache.set(key, make());
  return cache.get(key);
}

export const loadIndex = () => once("index", () => fetch(url("real/index.json")).then(r => {
  if (!r.ok) throw new Error(`real/index.json: ${r.status} (build it: scripts/build_city3d.py)`);
  return r.json();
}));
export const loadBin = name => once(`bin:${name}`, () => fetch(url(`real/${name}`)).then(r => {
  if (!r.ok) throw new Error(`real/${name}: ${r.status}`);
  return r.arrayBuffer();
}));
export const loadJson = name => once(`json:${name}`, () => fetch(url(`real/${name}`)).then(r => {
  if (!r.ok) throw new Error(`real/${name}: ${r.status}`);
  return r.json();
}));

// the ground: int16 centimetres on a grid, bilinear between nodes (the build bakes vertices with the same numbers)
export async function loadGround() {
  const index = await loadIndex();
  const hf = index.heightfield;
  const cm = new Int16Array(await loadBin(hf.file));
  const { x0, z0, cell, nx, nz } = hf;
  function at(x, z) {
    const u = Math.min(Math.max((x - x0) / cell, 0), nx - 1.000001), v = Math.min(Math.max((z - z0) / cell, 0), nz - 1.000001);
    const i = Math.floor(u), k = Math.floor(v), fu = u - i, fv = v - k, r = k * nx + i;
    return ((cm[r] * (1 - fu) + cm[r + 1] * fu) * (1 - fv) + (cm[r + nx] * (1 - fu) + cm[r + nx + 1] * fu) * fv) * hf.scale;
  }
  return { at, box: [x0, z0, x0 + (nx - 1) * cell, z0 + (nz - 1) * cell] };
}

export const flatMaterial = (extra = {}) => new THREE.MeshBasicMaterial({ vertexColors: true, fog: true, ...extra });

// one THREE.Mesh per tile of a layer's merged file; each keeps its tile's ground box for culling by distance
export async function loadMeshes(info, material, name) {
  const buf = await loadBin(info.file);
  return info.tiles.map(t => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(buf, t.positions, t.vertices * 3), 3));
    g.setAttribute("color", new THREE.BufferAttribute(new Uint8Array(buf, t.colours, t.vertices * 4), 4, true));
    g.setIndex(new THREE.BufferAttribute(new Uint32Array(buf, t.indices, t.triangles * 3), 1));
    // the buildings' facade coordinates (src/city3d/facades.py), four floats a vertex
    if (t.facade !== undefined) g.setAttribute("aFacade", new THREE.BufferAttribute(new Float32Array(buf, t.facade, t.vertices * 4), 4));
    // review: and each vertex's plain colour (no facade), for when the facades are switched off
    if (t.plain !== undefined) g.setAttribute("aPlain", new THREE.BufferAttribute(new Uint8Array(buf, t.plain, t.vertices * 4), 4, true));
    const [x0, y0, z0, x1, y1, z1] = t.box;
    g.boundingBox = new THREE.Box3(new THREE.Vector3(x0, y0, z0), new THREE.Vector3(x1, y1, z1));
    g.boundingSphere = g.boundingBox.getBoundingSphere(new THREE.Sphere());
    const m = new THREE.Mesh(g, material);
    m.name = `${name}:${t.tile.join("_")}`;
    m.matrixAutoUpdate = false;
    m.userData.box = [x0, z0, x1, z1];
    return m;
  });
}

// show only the tiles within `reach` metres of the camera (across the ground), so far tiles cost nothing
export function cullByDistance(meshes, camera, reach) {
  const x = camera.position.x, z = camera.position.z;
  let shown = 0;
  for (const m of meshes) {
    const [x0, z0, x1, z1] = m.userData.box;
    const dx = Math.max(x0 - x, 0, x - x1), dz = Math.max(z0 - z, 0, z - z1);
    m.visible = dx * dx + dz * dz < reach * reach;
    if (m.visible) shown++;
  }
  return shown;
}

export function disposeMeshes(group, meshes) {
  for (const m of meshes) { group.remove(m); m.geometry.dispose(); }
}

// the height of the first face of a layer's tiles straight down at (x, z), or null (the placement tests)
const ray = new THREE.Raycaster();
const DOWN = new THREE.Vector3(0, -1, 0);
export function surfaceAt(meshes, x, z) {
  ray.set(new THREE.Vector3(x, 2000, z), DOWN);
  const near = meshes.filter(m => {
    const [x0, z0, x1, z1] = m.userData.box;
    return x >= x0 - 1 && x <= x1 + 1 && z >= z0 - 1 && z <= z1 + 1;
  });
  const hits = ray.intersectObjects(near, false);
  return hits.length ? +hits[0].point.y.toFixed(3) : null;
}
