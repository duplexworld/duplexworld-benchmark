// Copied from NYC World, commit 192c034, web/src/real/figures.js; changes: blobTexture (NYC World's web/src/real/model-geometry.js) copied in below, since California has no model-geometry.js. Used only with ?upgrade=people (src/core/upgrades.js).
//(characters) The people of Pedestrian World, as the browser draws them: one consistent set of realistic,
// rigged people (public/models/crowd/crowd-people.glb, built from CC0 MakeHuman bodies, clothes, hair and skins by
// tools/build_people.py, moving with the Universal Animation Library's CC0 walks and idles), shared by the moving
// crowd (layers/crowd.js), the still people (layers/people.js) and the walker's body seen from outside.
//
// In plain words: every person is a properly jointed figure whose legs really walk, with the walk's speed matched to
// how fast they move over the ground (so feet do not slide), lit by the same sun as the walker, with a soft shadow on
// the pavement, and outfit colours varied per person. Far away (past FAR metres, only with big crowds) each turns
// into a picture of itself; the two are blended with the GPU's alpha-to-coverage, a smooth blend, not a dot pattern.
//
//const kinds = await loadPeople(url); // the people, their clips and strides
//const pool = createFigurePool(scene, kinds); // reusable posed figures
//pool.begin; pool.draw(key, kind, { x, y, z, yaw, scale, phase, gait, clock, style, tints, vis }); pool.end;
//pool.feet(key) -> [[x, y, z], [x, y, z]] the soles of a drawn figure (measurement)
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { clone as cloneSkinned } from "three/addons/utils/SkeletonUtils.js";

// light, as the walker's (layers/caller.js SUN and its two lights), applied in the figures' own shader so it does not
// depend on which lights the scene happens to hold
export const SUN = new THREE.Vector3(-0.66, 0.55, 0.32).normalize();
const SKY = new THREE.Color(0xdfe6ff).multiplyScalar(0.62), GROUND = new THREE.Color(0xc9a27e).multiplyScalar(0.42);
const SUNLIGHT = new THREE.Color(0xffe2c4).multiplyScalar(0.55);

let cache = null;
/** Load the people once per page. */
export function loadPeople(url) {
  if (!cache) cache = new GLTFLoader().loadAsync(url).then(build).catch(e => { console.warn("figures: no people", e); return []; });
  return cache;
}

// sample a clip's tracks by bone: uniform frames (the build samples every clip at a fixed rate)
function sampled(clip, bones) {
  const rot = bones.map(() => null);
  let pos = null, frames = 0;
  for (const tr of clip.tracks) {
    const [node, prop] = tr.name.split(".");
    const k = bones.findIndex(b => b.name === node);
    if (k < 0) continue;
    if (prop === "quaternion") { rot[k] = tr.values; frames = tr.times.length; }
    if (prop === "position" && k === 0) pos = tr.values;
  }
  return { rot, pos, frames, duration: clip.duration };
}

function build(gltf) {
  const kinds = [];
  for (const root of gltf.scene.children) {
    const ex = root.userData || {};
    if (!ex.person) continue;
    const mesh = /** @type {THREE.SkinnedMesh} */ (root.children.find(o => /** @type {any} */ (o).isSkinnedMesh));
    if (!mesh) continue;
    const bones = mesh.skeleton.bones;
    const clips = {};
    for (const c of gltf.animations) {
      const [who, key] = c.name.split(":");
      if (who === ex.person) clips[key] = sampled(c, bones);
    }
    const map = /** @type {THREE.MeshStandardMaterial} */ (mesh.material).map;
    if (map) { map.anisotropy = 8; map.colorSpace = THREE.SRGBColorSpace; }
    kinds.push({ name: ex.person, sex: ex.sex, height: ex.height, stride: ex.stride, sole: ex.sole || { ankle: 0.09, ball: 0.04 }, root, mesh, map, clips,
      // (every person's bones share names; the loader makes them unique with a _n suffix)
      boneNames: bones.map(b => b.name.replace(/_\d+$/, "")) });
  }
  return kinds;
}

// The material: the atlas, region tints, the sun and sky, and a fade with alpha-to-coverage (MSAA), so a figure fading
// at the far blend or by the walker's eyes is a smooth see-through, never a stipple.
export function figureMaterial(map) {
  const mat = new THREE.MeshBasicMaterial({ map, fog: true, side: THREE.DoubleSide, alphaToCoverage: true });
  mat.userData.uniforms = {
    uTop: { value: new THREE.Color(1, 1, 1) }, uBottom: { value: new THREE.Color(1, 1, 1) },
    uShoes: { value: new THREE.Color(1, 1, 1) }, uHair: { value: new THREE.Color(1, 1, 1) },
    uTint: { value: new THREE.Vector4(0, 0, 0, 0) }, uVis: { value: 1 },
    uSun: { value: SUN }, uSunCol: { value: SUNLIGHT }, uSky: { value: SKY }, uGround: { value: GROUND },
  };
  mat.onBeforeCompile = shader => {
    Object.assign(shader.uniforms, mat.userData.uniforms);
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>
attribute float _region;
varying float vRegion;
varying vec3 vNw;`)
      .replace("#include <fog_vertex>", `#include <fog_vertex>
  vRegion = _region;
  #ifdef USE_SKINNING
  vNw = normalize(mat3(modelMatrix) * objectNormal);
  #else
  vNw = normalize(mat3(modelMatrix) * normal);
  #endif`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>
varying float vRegion;
varying vec3 vNw;
uniform vec3 uTop, uBottom, uShoes, uHair, uSun, uSunCol, uSky, uGround;
uniform vec4 uTint;   // how much each region takes its tint: top, bottom, shoes, hair
uniform float uVis;`)
      .replace("#include <color_fragment>", `#include <color_fragment>
  {
    vec3 albedo = diffuseColor.rgb;
    float lum = dot(albedo, vec3(0.2126, 0.7152, 0.0722));
    float r = vRegion;
    vec3 tint = r < 1.5 ? uTop : r < 2.5 ? uBottom : r < 3.5 ? uShoes : uHair;
    float k = r < 0.5 ? 0.0 : r < 1.5 ? uTint.x : r < 2.5 ? uTint.y : r < 3.5 ? uTint.z : uTint.w;
    // the texture's folds and seams kept, its colour replaced
    albedo = mix(albedo, tint * (0.55 + 1.1 * lum), k);
    vec3 n = normalize(vNw) * (gl_FrontFacing ? 1.0 : -1.0);
    vec3 light = mix(uGround, uSky, n.y * 0.5 + 0.5) + uSunCol * max(0.0, dot(n, uSun) * 0.8 + 0.2);
    diffuseColor.rgb = albedo * light;
    // hair and eyebrow cards cut out by the texture's alpha, softened over the MSAA samples; then the fade
    diffuseColor.a = smoothstep(0.35, 0.65, diffuseColor.a) * uVis;
    if (diffuseColor.a < 0.004) discard;
  }`);
  };
  mat.customProgramCacheKey = () => "pw-figure";
  return mat;
}

// a soft round shadow under each figure: one instanced draw
function shadowMesh(cap) {
  const tex = blobTexture();
  const geo = new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2);
  const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, fog: true, opacity: 0.85,
    polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8 });
  const mesh = new THREE.InstancedMesh(geo, mat, cap);
  mesh.name = "figures:shadows";
  mesh.frustumCulled = false;
  mesh.count = 0;
  mesh.renderOrder = 1;
  return mesh;
}

const _q = new THREE.Quaternion(), _q2 = new THREE.Quaternion(), _v = new THREE.Vector3(), _m = new THREE.Matrix4();
const _s = new THREE.Vector3(), _up = new THREE.Vector3(0, 1, 0);

// one clip's pose at time fraction u (0..1) into the bones, weighted w over what is there (w = 1 replaces it)
function poseInto(fig, clip, u, w) {
  const n = clip.frames;
  const f = (((u % 1) + 1) % 1) * (n - 1), i = Math.floor(f), t = f - i, j = Math.min(n - 1, i + 1);
  for (let k = 0; k < fig.bones.length; k++) {
    const r = clip.rot[k];
    if (!r) continue;
    _q.fromArray(r, i * 4);
    _q2.fromArray(r, j * 4);
    _q.slerp(_q2, t);
    if (w >= 1) fig.bones[k].quaternion.copy(_q);
    else fig.bones[k].quaternion.slerp(_q, w);
  }
  if (clip.pos) {
    _v.fromArray(clip.pos, i * 3).lerp(_s.fromArray(clip.pos, j * 3), t);
    if (w >= 1) fig.bones[0].position.copy(_v); else fig.bones[0].position.lerp(_v, w);
  }
}

/**
 * A pool of posed figures. key: who (a number or string, kept from frame to frame so a person keeps their figure).
 * @param {THREE.Object3D} scene where the figures go (a scene or a group)
 * @param {any[]} kinds loadPeople()'s
 * @param {{ cap?: number, name?: string, shadows?: boolean, ground?: (x: number, z: number) => number }} [opts]
 *   ground: the walkable surface's height under a point (pavement, kerb, crossing); with it every figure's planted foot
 *   is stood on the surface under that foot (a kerb step included), not the surface under the figure's middle
 */
export function createFigurePool(scene, kinds, opts = {}) {
  const cap = opts.cap ?? 200;
  const group = new THREE.Group();
  group.name = opts.name || "figures";
  scene.add(group);
  const shadows = opts.shadows === false ? null : shadowMesh(cap);
  if (shadows) group.add(shadows);
  const live = new Map();     // key -> figure
  const ground = opts.ground || null;
  const _a = new THREE.Vector3(), _b = new THREE.Vector3();
  // each foot's sole now, world: [ankle x, sole y under the ankle, ankle z, ball x, sole y under the ball, ball z]
  function soles(fig) {
    const k = kinds[fig.kind], sc = fig.root.scale.x, out = [];
    for (const side of ["left", "right"]) {
      _a.setFromMatrixPosition(fig.bones[fig.idx[side + "Foot"]].matrixWorld);
      _b.setFromMatrixPosition(fig.bones[fig.idx[side + "Toes"]].matrixWorld);
      out.push([_a.x, _a.y - k.sole.ankle * sc, _a.z, _b.x, _b.y - k.sole.ball * sc, _b.z]);
    }
    return out;
  }
  // the planted foot (the lower sole) and how far its sole is above (+) or below (-) the ground under it
  function contact(fig) {
    const f = soles(fig);
    let best = null;
    for (const s of f) for (const [x, y, z] of [[s[0], s[1], s[2]], [s[3], s[4], s[5]]]) {
      const g = ground ? ground(x, z) : fig.root.position.y;
      if (!best || y - g < best.gap) best = { gap: y - g, x, y, z, g };
    }
    return best;
  }
  const free = kinds.map(() => []);
  let used = new Set(), count = 0;

  function make(kind) {
    const k = kinds[kind];
    const root = /** @type {THREE.Object3D} */ (cloneSkinned(k.root));
    const idx = Object.fromEntries(k.boneNames.map((n, i) => [n, i]));
    const mesh = /** @type {THREE.SkinnedMesh} */ (root.children.find(o => /** @type {any} */ (o).isSkinnedMesh));
    mesh.material = figureMaterial(k.map);
    mesh.frustumCulled = false;
    const bones = mesh.skeleton.bones;
    root.matrixAutoUpdate = true;
    return { kind, root, mesh, bones, idx, uniforms: mesh.material.userData.uniforms, dy: NaN };
  }

  return {
    group,
    kinds,
    begin() { used = new Set(); count = 0; if (shadows) shadows.count = 0; },
    /**
     * @param {any} key
     * @param {number} kind
     * @param {{ x: number, y: number, z: number, yaw: number, scale: number, phase: number, gait: number, clock: number,
     *   style?: number, talk?: number, tints?: number[][], tint?: number[], vis?: number, shadow?: boolean, floor?: boolean,
     *   dt?: number }} s
     *   phase: walk cycles done (any real number); gait 0 standing .. 1 walking; clock: seconds, for the idle;
     *   style: 0 the everyday walk, 1 the formal one; talk 0..1 the talking idle; tints: [top, bottom, shoes, hair] as
     *   linear rgb, tint: how much of each to use; yaw: the model's turn about y (0 faces +z); vis 0..1; shadow: false
     *   for none
     */
    draw(key, kind, s) {
      if (count >= cap || !kinds.length) return null;
      kind = ((kind % kinds.length) + kinds.length) % kinds.length;
      let fig = live.get(key);
      if (fig && fig.kind !== kind) { fig.root.visible = false; free[fig.kind].push(fig); live.delete(key); fig = null; }
      if (!fig) {
        fig = free[kind].pop() || make(kind);
        if (!fig.root.parent) group.add(fig.root);
        live.set(key, fig);
      }
      used.add(key);
      count++;
      const k = kinds[kind];
      fig.root.visible = true;
      fig.root.position.set(s.x, s.y, s.z);
      fig.root.rotation.set(0, s.yaw, 0);
      fig.root.scale.setScalar(s.scale);
      // the pose: idle (or the talking idle) under the walk, by gait
      const idle = (s.talk ?? 0) > 0.5 && k.clips.talk ? k.clips.talk : k.clips.idle;
      const walk = (s.style ?? 0) > 0.5 && k.clips.walkFormal ? k.clips.walkFormal : k.clips.walk;
      const g = Math.max(0, Math.min(1, s.gait));
      if (idle) poseInto(fig, idle, s.clock / idle.duration, 1);
      if (walk && g > 0.001) poseInto(fig, walk, s.phase, g);
      const u = fig.uniforms;
      if (s.tints) {
        u.uTop.value.setRGB(...s.tints[0]); u.uBottom.value.setRGB(...s.tints[1]);
        u.uShoes.value.setRGB(...s.tints[2]); u.uHair.value.setRGB(...s.tints[3]);
      }
      const t = s.tint || [0, 0, 0, 0];
      u.uTint.value.set(t[0], t[1], t[2], t[3]);
      u.uVis.value = s.vis ?? 1;
      // (floor) the planted foot on the surface under it: the figure raised or lowered by the gap (at most 25 cm, eased
      // over about 0.1 s so a step up a kerb is a step, not a jump)
      if (ground && s.floor !== false) {
        fig.root.updateMatrixWorld(true);
        const c = contact(fig);
        const want = Math.max(-0.25, Math.min(0.25, -c.gap));
        fig.dy = Number.isFinite(fig.dy) ? fig.dy + (want - fig.dy) * Math.min(1, (s.dt ?? 1 / 30) * 12) : want;
        fig.root.position.y = s.y + fig.dy;
      }
      if (shadows && s.shadow !== false) {
        const r = 0.85 * s.scale;
        _m.compose(_v.set(s.x, s.y + 0.03, s.z), _q.setFromAxisAngle(_up, 0), _s.set(r, 1, r * 0.8));
        shadows.setMatrixAt(shadows.count++, _m);
      }
      return fig;
    },
    end() {
      for (const [key, fig] of live) {
        if (used.has(key)) continue;
        fig.root.visible = false;
        free[fig.kind].push(fig);
        live.delete(key);
      }
      if (shadows) { shadows.instanceMatrix.needsUpdate = true; shadows.visible = shadows.count > 0; }
    },
    /** each foot of a drawn figure: its ankle and the ball of the foot, world [ax, ay, az, bx, by, bz]: measurement */
    feet(key) {
      const fig = live.get(key);
      if (!fig || !fig.root.visible) return null;
      fig.root.updateMatrixWorld(true);
      const out = [];
      for (const side of ["left", "right"]) {
        const a = new THREE.Vector3().setFromMatrixPosition(fig.bones[fig.idx[side + "Foot"]].matrixWorld);
        const b = new THREE.Vector3().setFromMatrixPosition(fig.bones[fig.idx[side + "Toes"]].matrixWorld);
        out.push([a.x, a.y, a.z, b.x, b.y, b.z]);
      }
      return out;
    },
    /** the planted foot's sole against the ground under it, metres (+ above, - below): measurement */
    contact(key) {
      const fig = live.get(key);
      if (!fig || !fig.root.visible) return null;
      fig.root.updateMatrixWorld(true);
      return contact(fig).gap;
    },
    count: () => count,
    dispose() {
      scene.remove(group);
      for (const l of [...free, [...live.values()]]) for (const f of l) { f.mesh.material.dispose(); }
      if (shadows) { shadows.geometry.dispose(); /** @type {THREE.MeshBasicMaterial} */ (shadows.material).map?.dispose(); shadows.material.dispose(); }
    },
  };
}

// ---- who looks like whom -----------------------------------------------------------------------------------------
// outfit colours a Midtown street wears (linear rgb from sRGB hex): tops, bottoms, hair
export const lin = h => { const c = new THREE.Color(h); return [c.r, c.g, c.b]; };
const TOPS = ["#1f2a3c", "#2b2b2e", "#5a5f66", "#8a8d91", "#e8e4dc", "#6b1f2a", "#3d4a35", "#a8875e", "#24476b", "#7a3b22",
  "#c9b79c", "#3a3f58", "#9c2f2f", "#d6cfc4", "#4f5d4a", "#1a1a1c"].map(lin);
const BOTTOMS = ["#1c1f26", "#2f3a52", "#3b4a66", "#4a4a4a", "#6e6253", "#2a2a2a", "#8c7b63", "#19243a", "#5b5b60"].map(lin);
const SHOES = ["#1b1b1b", "#3a2a20", "#e8e6e0", "#4a3b30", "#222a3a"].map(lin);
const GREYS = ["#b7b2ab", "#d9d5ce", "#8f8a85"].map(lin);

/**
 * A person's figure from their crowd look (src/real/crowd-style.js makeLook): which of the people, how tall, which
 * colours. Seeded by the look itself, so the same seed always dresses the same crowd.
 * @param {any} l the look
 * @param {number} id the person's id
 * @param {any[]} kinds
 */
export function figureLook(l, id, kinds) {
  const elder = l.age === "elder";
  const old = kinds.map((k, i) => (/_old_/.test(k.name) ? i : -1)).filter(i => i >= 0);
  const adult = kinds.map((k, i) => (/_old_/.test(k.name) ? -1 : i)).filter(i => i >= 0);
  const list = elder && old.length ? old : adult.length ? adult : kinds.map((_, i) => i);
  const kind = list[l.model % list.length] ?? 0;
  const k = kinds[kind];
  // height: women about 1.63 m, men about 1.77 m, spread by the look's own scale, within 1.55 to 1.90 m
  const u = Math.max(0, Math.min(1, (l.scale - 0.93) / 0.13)) * 2 - 1;
  const female = k?.sex === "f";
  const height = Math.max(1.55, Math.min(1.9, (female ? 1.63 : 1.77) + u * (female ? 0.11 : 0.12) - (elder ? 0.03 : 0)));
  const scale = k ? height / k.height : 1;
  const tints = [TOPS[l.top % TOPS.length], BOTTOMS[l.bottom % BOTTOMS.length], SHOES[l.shoes % SHOES.length], GREYS[l.hair % GREYS.length]];
  // about two in three wear their outfit recoloured, the rest as made; the elderly go grey
  const tint = [l.top % 3 !== 0 ? 1 : 0, l.bottom % 2 === 0 ? 1 : 0, l.shoes % 2 === 0 ? 1 : 0, elder ? 0.85 : 0];
  const style = id % 3 === 0 ? 1 : 0;
  const stride = (k?.stride?.[style ? "walkFormal" : "walk"] || 1.0) * scale;
  return { key: l.key, kind, scale, height, tints, tint, style, stride };
}

// ---- far stand-ins: each person rendered once from the front, the back and the side, standing and mid-stride -----
const ATLAS = { cellW: 64, cellH: 128, width: 1.2, height: 2.2 };

/** Render every kind into an RGBA atlas (lit, untinted); returns { texture, cols, rows, dispose }. */
export function renderStandIns(renderer, kinds) {
  const { cellW, cellH, width, height } = ATLAS;
  const cells = kinds.length * 6, cols = 12, rows = Math.ceil(cells / cols);
  const rt = new THREE.WebGLRenderTarget(cols * cellW, rows * cellH, { depthBuffer: true, samples: 4 });
  rt.texture.generateMipmaps = true;
  rt.texture.minFilter = THREE.LinearMipmapLinearFilter;
  const scene = new THREE.Scene();
  const cam = new THREE.OrthographicCamera(-width / 2, width / 2, height - 0.02, -0.02, 0.1, 20);
  const pool = createFigurePool(scene, kinds, { cap: 1, shadows: false });
  const keep = { target: renderer.getRenderTarget(), autoClear: renderer.autoClear, clear: renderer.getClearColor(new THREE.Color()), alpha: renderer.getClearAlpha() };
  renderer.autoClear = false;
  renderer.setClearColor(0x000000, 0);
  renderer.setRenderTarget(rt);
  renderer.clear(true, true, true);
  const views = [[0, 6], [0, -6], [6, 0]];
  kinds.forEach((k, m) => {
    views.forEach((v, vi) => {
      cam.position.set(v[0], 1, v[1]);
      cam.lookAt(0, 1, 0);
      cam.updateMatrixWorld();
      [0, 1].forEach(pose => {
        const cell = (m * 3 + vi) * 2 + pose;
        pool.begin();
        const fig = pool.draw("atlas", m, { x: 0, y: 0, z: 0, yaw: 0, scale: 1, phase: 0.25, gait: pose, clock: 0, vis: 1 });
        pool.end();
        rt.viewport.set((cell % cols) * cellW, Math.floor(cell / cols) * cellH, cellW, cellH);
        rt.scissor.set((cell % cols) * cellW, Math.floor(cell / cols) * cellH, cellW, cellH);
        rt.scissorTest = true;
        renderer.setRenderTarget(rt);
        renderer.clearDepth();
        renderer.render(scene, cam);
      });
    });
  });
  renderer.setRenderTarget(keep.target);
  renderer.autoClear = keep.autoClear;
  renderer.setClearColor(keep.clear, keep.alpha);
  pool.dispose();
  return { texture: rt.texture, cols, rows, dispose() { rt.dispose(); } };
}

/** The stand-ins' material: one instanced quad per far person, turned to the camera, faded in with alpha-to-coverage. */
export function standInMaterial(atlas, minPx) {
  const { width, height } = ATLAS;
  return new THREE.ShaderMaterial({
    fog: true,
    alphaToCoverage: true,
    uniforms: THREE.UniformsUtils.merge([THREE.UniformsLib.fog, {
      uT: { value: null }, uGrid: { value: new THREE.Vector2(atlas.cols, atlas.rows) },
      uLod: { value: new THREE.Vector2(150, 175) }, uViewH: { value: 720 }, uMinPx: { value: minPx },
    }]),
    vertexShader: /* glsl */`
      #include <common>
      #include <fog_pars_vertex>
      attribute vec4 aPos;   // x, y, z, yaw
      attribute vec4 aInfo;  // kind, scale, pose (0 stand, 1 stride), life
      uniform vec2 uLod, uGrid;
      uniform float uViewH, uMinPx;
      varying vec2 vUv;
      varying float vVis;
      void main() {
        vec3 toCam = cameraPosition - aPos.xyz;
        vec2 tc = normalize(toCam.xz + vec2(1e-4));
        vec2 fwd = vec2(sin(aPos.w), cos(aPos.w));
        float facing = dot(fwd, tc);
        float turn = fwd.x * tc.y - fwd.y * tc.x;
        float view = facing > 0.707 ? 0.0 : (facing < -0.707 ? 1.0 : 2.0);
        float flip = view > 1.5 && turn > 0.0 ? -1.0 : 1.0;
        float cell = (aInfo.x * 3.0 + view) * 2.0 + aInfo.z;
        vec2 cellXY = vec2(mod(cell, uGrid.x), floor(cell / uGrid.x));
        vUv = (cellXY + vec2(position.x * flip + 0.5, position.y)) / uGrid;
        float dist = length(toCam);
        float px = uViewH * ${height.toFixed(2)} * aInfo.y / max(dist, 1.0);
        float size = aInfo.y * max(1.0, uMinPx / px);
        vec3 right = vec3(tc.y, 0.0, -tc.x);
        vec3 wp = aPos.xyz + right * position.x * ${width.toFixed(2)} * size + vec3(0.0, (position.y * ${height.toFixed(2)} - 0.02) * size, 0.0);
        vec4 mvPosition = viewMatrix * vec4(wp, 1.0);
        gl_Position = projectionMatrix * mvPosition;
        vVis = smoothstep(uLod.x, uLod.y, dist) * aInfo.w;
        #include <fog_vertex>
      }`,
    fragmentShader: /* glsl */`
      #include <common>
      #include <fog_pars_fragment>
      uniform sampler2D uT;
      varying vec2 vUv;
      varying float vVis;
      void main() {
        vec4 c = texture2D(uT, vUv);
        float a = smoothstep(0.3, 0.7, c.a) * vVis;
        if (a < 0.004) discard;
        gl_FragColor = vec4(c.rgb / max(c.a, 1e-3), a);
        #include <colorspace_fragment>
        #include <fog_fragment>
      }`,
  });
}
export { ATLAS as STAND_IN };

// the soft round shadow's picture (NYC World's web/src/real/model-geometry.js blobTexture, commit 192c034, copied)
function blobTexture() {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 64;
  const context = /** @type {CanvasRenderingContext2D} */ (canvas.getContext("2d"));
  const gradient = context.createRadialGradient(32, 32, 0, 32, 32, 32);
  gradient.addColorStop(0, "rgba(74,53,80,0.62)");
  gradient.addColorStop(0.55, "rgba(74,53,80,0.4)");
  gradient.addColorStop(1, "rgba(74,53,80,0)");
  context.fillStyle = gradient;
  context.fillRect(0, 0, 64, 64);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}
