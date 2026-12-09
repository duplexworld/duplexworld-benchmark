// C04 stage 1, the far view: past the detail tiles, each 2048 m block's coarse copy (the ground every 64 m, the
// freeways, from stage 3 the buildings merged into columns 32 m wide with the tall towers by their outline) out to
// MID_REACH, and past that the 8192 m far tiles (ground every 256 m, columns 128 m wide) to the haze, so the hills
// and the skyline show from far away (spec: "a coarse far view of every tile").
//
// Nothing is drawn twice: a small mask texture (one texel a 512 m cell) says, for each cell, whether a detail tile
// is drawn there (1) or a block's far view is (0.5); a block's far view leaves out the cells with detail, a far tile
// the cells with either, in the fragment shader. New, not in NYC World (Midtown is small enough to load whole).
//
// Actions: height(x, z) the ground's height from the blocks' coarse heightfields (null where none is loaded),
//settle. report: mid { loaded,... }, far {... }, triangles (drawn now), masked (cells with detail).
import * as THREE from "three";
import { loadIndex, sectionMesh, heightfield, flatMaterial } from "../data.js";
import { createStreamer } from "../tiles.js";

export const MID_REACH = 16000;
export const FAR_REACH = 90000;

// unlit, vertex colours, fog; fragments where the mask is over `level` are left out
function maskedMaterial(mask, grid, level) {
  const mat = flatMaterial({ side: THREE.DoubleSide });
  mat.onBeforeCompile = shader => {
    shader.uniforms.uMask = { value: mask };
    shader.uniforms.uGrid = { value: grid };
    shader.uniforms.uLevel = { value: level };
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec2 vWorldXZ;")
      .replace("#include <project_vertex>", "#include <project_vertex>\nvWorldXZ = (modelMatrix * vec4(transformed, 1.0)).xz;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying vec2 vWorldXZ;\nuniform sampler2D uMask;\nuniform vec4 uGrid;\nuniform float uLevel;")
      .replace("void main() {", `void main() {
  vec2 cellUv = (floor((vWorldXZ - uGrid.xy) / uGrid.z) + 0.5) / uGrid.w;
  if (texture2D(uMask, cellUv).r > uLevel) discard;`);
  };
  mat.customProgramCacheKey = () => `masked-${level}`;
  return mat;
}

export const farLayer = {
  id: "far",
  needs: [],
  label: "far view",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const g = index.grid;
    const N = Math.round(g.size0 / g.detail);
    const data = new Uint8Array(N * N);
    const mask = new THREE.DataTexture(data, N, N, THREE.RedFormat, THREE.UnsignedByteType);
    mask.magFilter = mask.minFilter = THREE.NearestFilter;
    mask.needsUpdate = true;
    const gridU = new THREE.Vector4(g.x0, g.z0, g.detail, N);
    const midMat = maskedMaterial(mask, gridU, 0.75), farMat = maskedMaterial(mask, gridU, 0.25);
    const group = new THREE.Group();
    group.name = "far";
    stage.scene.add(group);
    const fields = new Map(), meshes = new Map();
    const ground = () => layers.get("ground")?.actions;
    function height(x, z) {
      const k = `6_${Math.floor((x - g.x0) / g.block)}_${Math.floor((z - g.z0) / g.block)}`;
      const f = fields.get(k);
      return f ? f.at(x, z) : null;
    }
    const groundHeight = (x, z) => ground()?.height?.(x, z) ?? height(x, z) ?? 0;
    const mid = createStreamer({ list: index.mid, path: e => `mid/${e.t[1]}_${e.t[2]}.bin`, name: "mid",
      reach: () => MID_REACH, height: groundHeight, maxLoads: 8 });
    const far = createStreamer({ list: index.far, path: e => `far/${e.t[1]}_${e.t[2]}.bin`, name: "far",
      reach: () => FAR_REACH, height: groundHeight, maxLoads: 4 });
    let dirty = true;
    for (const [s, mat] of /** @type {[any, any][]} */ ([[mid, midMat], [far, farMat]])) {
      s.on(ev => {
        const key = ev.entry.t.join("_");
        if (ev.type === "load") {
          if (ev.entry.t[0] === 6) fields.set(key, heightfield(ev.tile));
          const list = ["ground", "roads", "buildings"].map(n => sectionMesh(ev.tile, n, mat)).filter(Boolean);
          for (const m of list) group.add(m);
          meshes.set(key, list);
        } else {
          fields.delete(key);
          for (const m of meshes.get(key) || []) { group.remove(m); m.geometry.dispose(); }
          meshes.delete(key);
        }
        dirty = true;
      });
    }
    // the mask: detail tiles drawn (the ground layer's), then the blocks whose far view is in
    let shownKey = "";
    function paintMask() {
      const shown = ground()?.shown?.() || [];
      const k = shown.join(",") + "|" + [...fields.keys()].join(",");
      if (!dirty && k === shownKey) return;
      shownKey = k; dirty = false;
      data.fill(0);
      const per = Math.round(g.block / g.detail);
      for (const key of fields.keys()) {
        const [, i, kk] = key.split("_").map(Number);
        for (let a = 0; a < per; a++) for (let b = 0; b < per; b++) data[(kk * per + b) * N + i * per + a] = 128;
      }
      for (const key of shown) {
        const [lvl, i, kk] = key.split("_").map(Number);
        const n = lvl === 8 ? 1 : per, i0 = lvl === 8 ? i : i * per, k0 = lvl === 8 ? kk : kk * per;
        for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) data[(k0 + b) * N + i0 + a] = 255;
      }
      mask.needsUpdate = true;
    }
    return {
      actions: { height: (x, z) => height(+x, +z), settle: () => Promise.all([mid.settled(), far.settled()]) },
      report: () => {
        let tris = 0, masked = 0;
        for (const list of meshes.values()) for (const m of list) tris += m.userData.triangles;
        for (const v of data) if (v === 255) masked++;
        return { mid: mid.stats(), far: far.stats(), triangles: tris, masked };
      },
      // (C10: the far view not drawn in the car's views, which draw only the neighbourhood: stage.state.drawRadius)
      update() { mid.update(stage.camera); far.update(stage.camera); paintMask(); group.visible = stage.state.drawRadius == null; },
      dispose() {
        mid.dropAll(); far.dropAll();
        stage.scene.remove(group);
        midMat.dispose(); farMat.dispose(); mask.dispose();
      },
    };
  },
};
