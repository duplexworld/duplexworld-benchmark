// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/life/walk.js; unchanged (the people layer uses crowdMaterial).
// The crowd's look in the browser: a cheap walk, idle and chat sways for the low-poly people
// (a few lines in the baked unlit material's vertex shader, no skinning), per-person outfit
// colours, and the far stand-ins: camera-facing quads cut from a small atlas of the same
// models, rendered once at load.
//
// Geometry attributes (from people/pedestrians.glb): aTag (part, channel, accessory, 0),
// aPivot (the joint the part hangs from). Parts: 0 body, 1 and 2 legs, 3 and 4 arms, 5 head.
// Channels: 0 keeps its baked colour, 1 skin, 2 hair, 3 top, 4 bottom, 5 shoes, 6 accent; a
// tinted channel was baked from 0.5 grey, so its colour is baked x 2 x tint.
// Instance attributes: aMotion (walk phase, gait 0..1, clock, stoop), aStyle (state, accessory
// mask, life 0..1, 0), aTintA (skin, hair, top, bottom) and aTintB (shoes, accent), each colour
// packed as one float r * 65536 + g * 256 + b (sRGB bytes).
//
// Level of detail: a person between uLod.x and uLod.y metres from the camera is drawn by both
// the model and the stand-in, each keeping a complementary share of pixels (an ordered
// dither), so the switch fades instead of popping. Life (0..1) fades people in and out.
import * as THREE from "three";

// Stride length in metres for one full cycle of the swing, so feet do not slide.
export const STRIDE = 0.95;
// behaviour codes the shader understands
export const STATE_CODE = { walk: 0, wait: 1, chat: 2, phone: 3, window: 4, cross: 0, stroll: 0, sit: 1, gaze: 1 };
export const LEASH_BIT = 64;
// the far stand-in atlas: one cell per model, view (front, back, side) and pose (stand, stride)
export const ATLAS = { cols: 12, cellW: 64, cellH: 96, width: 1.5, height: 2.25 };

const COMMON = /* glsl */`
float crowdDither(vec2 p) {
  ivec2 q = ivec2(mod(p, 4.0));
  int i = q.x + q.y * 4;
  float m[16] = float[16](0., 8., 2., 10., 12., 4., 14., 6., 3., 11., 1., 9., 15., 7., 13., 5.);
  return (m[i] + 0.5) / 16.0;
}
vec3 crowdUnpack(float v) {
  float r = floor(v / 65536.0);
  float g = floor((v - r * 65536.0) / 256.0);
  float b = v - r * 65536.0 - g * 256.0;
  return pow(vec3(r, g, b) / 255.0, vec3(2.2));
}
`;

// pose one vertex in model space (metres, y up, facing +z)
const POSE = /* glsl */`
vec3 crowdRotX(vec3 p, vec3 c, float a) {
  vec3 d = p - c;
  float cs = cos(a), sn = sin(a);
  return c + vec3(d.x, d.y * cs - d.z * sn, d.y * sn + d.z * cs);
}
vec3 crowdRotZ(vec3 p, vec3 c, float a) {
  vec3 d = p - c;
  float cs = cos(a), sn = sin(a);
  return c + vec3(d.x * cs - d.y * sn, d.x * sn + d.y * cs, d.z);
}
vec3 crowdPose(vec3 p, vec4 tag, vec3 pivot, vec4 motion, vec4 style) {
  float part = tag.x, acc = tag.z;
  float phase = motion.x, gait = motion.y, clock = motion.z, stoop = motion.w;
  float state = style.x;
  int mask = int(style.y + 0.5);
  if (acc > 0.5) {
    int b = 1 << (int(acc + 0.5) - 1);
    if ((mask & b) == 0) return vec3(0.0);
  }
  bool phone = (mask & 16) != 0, umbrella = (mask & 4) != 0, cup = (mask & 8) != 0, cane = (mask & 32) != 0;
  float talk = abs(state - 2.0) < 0.5 ? 1.0 : 0.0;
  float s = sin(phase);
  float sit = style.w; // sitting: the legs swing forward this far (radians) from the hips
  if (part > 0.5 && part < 2.5) {
    p = crowdRotX(p, pivot, sit > 0.01 ? -sit + 0.05 * (part < 1.5 ? 1.0 : -1.0) : 0.55 * s * gait * (part < 1.5 ? 1.0 : -1.0));
  } else if (part > 2.5 && part < 4.5) {
    float swing = 0.42 * s * gait * (part > 3.5 ? 1.0 : -1.0);
    float a = swing, roll = 0.0;
    if (part > 3.5) {
      if (phone) { a = -1.35 + 0.03 * sin(clock * 1.3); roll = 0.55; }
      else if (umbrella) a = -0.95 + swing * 0.12;
      else if (cup) { a = -0.55 + swing * 0.3; roll = 0.3; }
      else if (cane) a = -0.2 + swing * 0.35;
      else if (talk > 0.5) a = -0.2 - 0.5 * max(0.0, sin(clock * 1.9));
      else if (sit > 0.01) a = -0.55;
    } else {
      if (sit > 0.01) a = -0.55;
      if ((mask & ${LEASH_BIT}) != 0) a = -0.35 + swing * 0.3;
      else if (talk > 0.5) a = -0.08 - 0.14 * max(0.0, sin(clock * 1.3 + 1.7));
    }
    p = crowdRotX(crowdRotZ(p, pivot, roll), pivot, a);
  } else if (part > 4.5) {
    float a = phone ? 0.38 : talk * 0.07 * sin(clock * 2.3);
    if (abs(state - 4.0) < 0.5) a = -0.12;
    p = crowdRotX(p, pivot, a);
  }
  // an older person leans forward from the hips
  p.z += stoop * max(0.0, p.y - 0.45);
  // a bob while walking, a slow sway while standing
  p.y += 0.05 * abs(cos(phase)) * gait;
  p.x += 0.025 * cos(phase) * gait + 0.02 * sin(clock * 1.1) * (1.0 - gait) * p.y / 1.75;
  return p;
}
vec3 crowdTint(float chan, vec4 tintA, vec4 tintB) {
  if (chan < 0.5) return vec3(1.0);
  float v = chan < 1.5 ? tintA.x : chan < 2.5 ? tintA.y : chan < 3.5 ? tintA.z : chan < 4.5 ? tintA.w : chan < 5.5 ? tintB.x : tintB.y;
  return crowdUnpack(v) * 2.0;
}
`;

// The near people: the baked unlit material plus pose, tint and the LOD dither.
export function crowdMaterial(lod) {
  const mat = new THREE.MeshBasicMaterial({ vertexColors: true, fog: true });
  mat.onBeforeCompile = shader => {
    shader.uniforms.uLod = lod;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>
attribute vec4 aTag;
attribute vec3 aPivot;
attribute vec4 aMotion;
attribute vec4 aStyle;
attribute vec4 aTintA;
attribute vec4 aTintB;
uniform vec2 uLod;
varying float vVis;
${COMMON}
${POSE}`)
      .replace("#include <color_vertex>", `#include <color_vertex>
  vColor.rgb *= crowdTint(aTag.y, aTintA, aTintB);`)
      .replace("#include <begin_vertex>", `vec3 transformed = crowdPose(position, aTag, aPivot, aMotion, aStyle);
  vec3 crowdAt = (modelMatrix * instanceMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
  vVis = (1.0 - smoothstep(uLod.x, uLod.y, distance(crowdAt, cameraPosition))) * aStyle.z;`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>
varying float vVis;
${COMMON}`)
      .replace("void main() {", `void main() {
  if (crowdDither(gl_FragCoord.xy) >= vVis) discard;`);
  };
  mat.customProgramCacheKey = () => "life-crowd";
  return mat;
}

// One atlas pass: what a cell holds. Pass 0: skin, hair, top, bottom weights (times light);
// pass 1: shoes, accent, 0, coverage; pass 2: the colour of untinted parts.
function atlasMaterial(pass, uniforms) {
  return new THREE.ShaderMaterial({
    uniforms,
    blending: THREE.NoBlending,
    vertexShader: /* glsl */`
      attribute vec4 aTag;
      attribute vec3 aPivot;
      attribute vec3 color;
      uniform vec4 uMotion;
      uniform vec4 uStyle;
      varying float vChan;
      varying vec3 vColor;
      ${COMMON}
      ${POSE}
      void main() {
        vChan = aTag.y;
        vColor = color;
        vec3 p = crowdPose(position, aTag, aPivot, uMotion, uStyle);
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
      }`,
    fragmentShader: /* glsl */`
      varying float vChan;
      varying vec3 vColor;
      void main() {
        float L = (vColor.r + vColor.g + vColor.b) / 3.0;
        int c = int(vChan + 0.5);
        ${pass === 0 ? "gl_FragColor = vec4(c == 1 ? L : 0.0, c == 2 ? L : 0.0, c == 3 ? L : 0.0, c == 4 ? L : 0.0);"
    : pass === 1 ? "gl_FragColor = vec4(c == 5 ? L : 0.0, c == 6 ? L : 0.0, 0.0, 1.0);"
      : "gl_FragColor = vec4(c == 0 ? vColor : vec3(0.0), 0.0);"}
      }`,
  });
}

// Render every model from the front, the back and the side, standing and mid-stride, into
// three small textures. Returns { textures, dispose }.
export function renderAtlas(renderer, geometries) {
  const { cols, cellW, cellH, width, height } = ATLAS;
  const cells = geometries.length * 6;
  const rows = Math.ceil(cells / cols);
  const targets = [0, 1, 2].map(() => {
    const rt = new THREE.WebGLRenderTarget(cols * cellW, rows * cellH, { depthBuffer: true });
    rt.texture.generateMipmaps = true;
    rt.texture.minFilter = THREE.LinearMipmapLinearFilter;
    rt.texture.magFilter = THREE.LinearFilter;
    return rt;
  });
  const uniforms = { uMotion: { value: new THREE.Vector4() }, uStyle: { value: new THREE.Vector4(0, 0, 1, 0) } };
  const mats = [0, 1, 2].map(p => atlasMaterial(p, uniforms));
  const scene = new THREE.Scene();
  const mesh = new THREE.Mesh(geometries[0], mats[0]);
  mesh.frustumCulled = false;
  scene.add(mesh);
  const cam = new THREE.OrthographicCamera(-width / 2, width / 2, height - 0.02, -0.02, 0.1, 20);
  const views = [[0, 0, 6], [0, 0, -6], [6, 0, 0]]; // front, back, side (facing screen left)
  const keep = { target: renderer.getRenderTarget(), autoClear: renderer.autoClear, clear: renderer.getClearColor(new THREE.Color()), alpha: renderer.getClearAlpha() };
  renderer.autoClear = false;
  renderer.setClearColor(0x000000, 0);
  for (const rt of targets) { renderer.setRenderTarget(rt); renderer.clear(true, true, true); }
  geometries.forEach((geo, m) => {
    mesh.geometry = geo;
    views.forEach((v, vi) => {
      cam.position.set(v[0], 0, v[2]);
      cam.lookAt(0, 0, 0);
      cam.updateMatrixWorld();
      [0, 1].forEach(pose => {
        const cell = (m * 3 + vi) * 2 + pose;
        const x = (cell % cols) * cellW, y = Math.floor(cell / cols) * cellH;
        uniforms.uMotion.value.set(pose ? Math.PI / 2 : 0, pose, 0, 0);
        targets.forEach((rt, pass) => {
          mesh.material = mats[pass];
          rt.viewport.set(x, y, cellW, cellH);
          rt.scissor.set(x, y, cellW, cellH);
          rt.scissorTest = true;
          renderer.setRenderTarget(rt);
          renderer.clearDepth();
          renderer.render(scene, cam);
        });
      });
    });
  });
  renderer.setRenderTarget(keep.target);
  renderer.autoClear = keep.autoClear;
  renderer.setClearColor(keep.clear, keep.alpha);
  for (const m of mats) m.dispose();
  return {
    textures: targets.map(rt => rt.texture),
    rows,
    dispose() { for (const rt of targets) rt.dispose(); },
  };
}

// The far stand-ins: one instanced quad per person, turned to the camera about the vertical,
// showing the atlas cell for its model, view and pose, coloured with its outfit.
export function billboardMaterial(atlas, lod, minPx) {
  const { cols, width, height } = ATLAS;
  return new THREE.ShaderMaterial({
    fog: true,
    uniforms: THREE.UniformsUtils.merge([THREE.UniformsLib.fog, {
      uT0: { value: null }, uT1: { value: null }, uT2: { value: null },
      uLod: { value: new THREE.Vector2() }, uGrid: { value: new THREE.Vector2(cols, atlas.rows) },
      uViewH: { value: 720 }, uMinPx: { value: minPx },
    }]),
    vertexShader: /* glsl */`
      #include <common>
      #include <fog_pars_vertex>
      attribute vec4 aPos;   // x, y, z, yaw
      attribute vec4 aInfo;  // model, scale, pose (0 stand, 1 stride), life
      attribute vec4 aTintA;
      attribute vec4 aTintB;
      uniform vec2 uLod;
      uniform vec2 uGrid;
      uniform float uViewH;
      uniform float uMinPx;
      varying vec2 vUv;
      varying vec2 vVis;
      varying vec3 vSkin, vHair, vTop, vBottom, vShoes, vAccent;
      ${COMMON}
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
        vec2 uv = vec2(position.x * flip + 0.5, position.y);
        vUv = (cellXY + uv) / uGrid;
        float dist = length(toCam);
        // never smaller than a few pixels, so the far city still looks inhabited
        float px = uViewH * ${height.toFixed(2)} * aInfo.y / max(dist, 1.0);
        float size = aInfo.y * max(1.0, uMinPx / px);
        vec3 right = vec3(tc.y, 0.0, -tc.x);
        vec3 wp = aPos.xyz + right * position.x * ${width.toFixed(2)} * size + vec3(0.0, (position.y * ${height.toFixed(2)} - 0.02) * size, 0.0);
        vec4 mvPosition = viewMatrix * vec4(wp, 1.0);
        gl_Position = projectionMatrix * mvPosition;
        float f = smoothstep(uLod.x, uLod.y, dist);
        vVis = vec2(1.0 - f, 1.0 - f + f * aInfo.w);
        vSkin = crowdUnpack(aTintA.x); vHair = crowdUnpack(aTintA.y); vTop = crowdUnpack(aTintA.z);
        vBottom = crowdUnpack(aTintA.w); vShoes = crowdUnpack(aTintB.x); vAccent = crowdUnpack(aTintB.y);
        #include <fog_vertex>
      }`,
    fragmentShader: /* glsl */`
      #include <common>
      #include <fog_pars_fragment>
      uniform sampler2D uT0, uT1, uT2;
      varying vec2 vUv;
      varying vec2 vVis;
      varying vec3 vSkin, vHair, vTop, vBottom, vShoes, vAccent;
      ${COMMON}
      void main() {
        float d = crowdDither(gl_FragCoord.xy);
        if (d < vVis.x || d >= vVis.y) discard;
        vec4 t1 = texture2D(uT1, vUv);
        if (t1.a < 0.5) discard;
        vec4 t0 = texture2D(uT0, vUv);
        vec3 t2 = texture2D(uT2, vUv).rgb;
        vec3 col = (t0.r * vSkin + t0.g * vHair + t0.b * vTop + t0.a * vBottom + t1.r * vShoes + t1.g * vAccent) * 2.0 + t2;
        gl_FragColor = vec4(col / t1.a, 1.0);
        #include <colorspace_fragment>
        #include <fog_fragment>
      }`,
  });
}
