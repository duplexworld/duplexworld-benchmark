//the look upgrade "vehicles" (src/core/upgrades.js, ?upgrade=vehicles): the other vehicles, moving and
// parked, as real-looking models. Off unless the address asks for it: without it the traffic, the map's still cars and
// the car park's cars draw exactly as before (vehicles/traffic.glb, the flat tint material, the muted colours).
//
// What it gives the three vehicle layers (real/layers/traffic.js, cars.js, lot.js):
//REAL_VEHICLES the switch, read once
//VEHICLE_MODEL, loadVehicleModel vehicles/real.glb (web/blender/vehicles/build_real.py: Quaternius's and RGS_Dev's
//CC0 models fitted to each kind's size, smoothed, with window surrounds, door
//lines, grilles, plate holders, new tyres and wheels, baked shade), loaded once
//for the three layers
//vehicleGeometries(gltf) kind -> geometry (each kind's first model), with its normals, colours, paint mask
//(aTint), surface (aSurf: roughness, metalness), lamp (aGlow) and its number
//plates' places (userData.plates)
//vehicleVariants(gltf) kind -> [geometry,...]: the common kinds have two models (round 2)
//variantOf(n, seed) which of a kind's n models a vehicle is, from a number of its own (its id), so
//the same vehicle is always the same model and the seeded draws are untouched
//vehicleMaterial(key, { lamps }) one lit material for every vehicle of a layer (one draw a model, as before): the
//model's colours, the instance's body colour where the paint mask is, roughness
//and metalness per vertex, lit by a street's light map (vehicleEnv) and no lamp, so
//the rest of the city is untouched; with lamps (the moving traffic), each
//instance's aLamp lights its brake lamps (x) and flashes its beacons (y, a phase)
//LAMP_CLOCK the beacons' clock (the traffic sets it to the drive's time, so a replay flashes
//the same)
//realBodyColour(u) a private car's body colour, as real cars are painted (shares below)
//realColour(hex) a colour a task gave in the old muted palette, as the real colour it stands for
//(the car park's cars: each old colour its own real one, so cars told apart by
//colour stay told apart)
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { upgraded } from "../core/upgrades.js";
import { url } from "./data.js";

export const REAL_VEHICLES = upgraded("vehicles");
export const VEHICLE_MODEL = "models/vehicles/real.glb";
let model = null;
/** the vehicles' model, fetched and parsed once for the three layers (null if it fails) */
export function loadVehicleModel() {
  return (model ||= new GLTFLoader().loadAsync(url(VEHICLE_MODEL)).catch(() => null));
}

// North America's car colours, Axalta's Global Automotive Color Popularity Report 2025 (white 31 %, black 19 %, blue 10 %,
// red 7 %; grey and silver from its global shares, 22 % and 7 %; the rest beige, brown, green and orange), each split
// over a few real paint shades
/** @type {[string, number][]} */
export const REAL_COLOURS = [
  ["#f3f3f0", 20], ["#e6e4dd", 11],                       // white, pearl white
  ["#0c0d0f", 12], ["#1b1d21", 7],                        // black, black metallic
  ["#5c6066", 9], ["#3a3d42", 7], ["#878b90", 4],         // grey, dark grey, light grey
  ["#b8bbbf", 6], ["#a3a6aa", 3],                         // silver
  ["#1c355e", 4], ["#2d5a9e", 4], ["#4f6f93", 2],         // navy, blue, steel blue
  ["#9c0f18", 4], ["#c21d24", 3],                         // deep red, red
  ["#8a7a62", 1.2], ["#4a3a2e", 0.8],                     // beige, brown
  ["#2e4a3a", 1.5], ["#c8641c", 0.5],                     // green, orange
];
export function realBodyColour(u) {
  const total = REAL_COLOURS.reduce((t, c) => t + c[1], 0);
  let r = u * total;
  for (const [hex, w] of REAL_COLOURS) if ((r -= w) <= 0) return hex;
  return REAL_COLOURS[0][0];
}
// the old muted palette (traffic/kinds.js BODY_COLOURS, src/cardrive/park.py CAR_COLOURS), each as a real colour
const FROM_OLD = {
  "#f1ece2": "#f3f3f0", "#c9c6c8": "#b8bbbf", "#4f4a5a": "#1b1d21", "#8d8a96": "#5c6066", "#55627e": "#1c355e",
  "#7f9cc0": "#4f6f93", "#93545a": "#9c0f18", "#9ab58a": "#5d7a52", "#c47a5a": "#a3461e", "#d39a93": "#c9b9a0",
  "#6f8f6a": "#2e4a3a", "#8e6f8e": "#5a1f2b", "#b8ada0": "#b3a68e", "#a3a36a": "#8c7e4f", "#efe4cc": "#e6e4dd",
};
export const realColour = hex => FROM_OLD[String(hex || "").toLowerCase()] || hex;

/** each model's geometry with what the material reads: [kind, variant, geometry] */
function modelGeometries(gltf) {
  const out = [];
  if (!gltf) return out;
  gltf.scene.updateMatrixWorld(true);
  gltf.scene.traverse(o => {
    const mesh = /** @type {THREE.Mesh} */ (o);
    if (!mesh.isMesh) return;
    const src = mesh.geometry, name = mesh.userData?.kind ?? mesh.name;
    const geo = new THREE.BufferGeometry();
    geo.setIndex(src.getIndex());
    for (const a of ["position", "normal", "color"]) if (src.getAttribute(a)) geo.setAttribute(a, src.getAttribute(a).clone());
    const uv = src.getAttribute("uv"), uv1 = src.getAttribute("uv1"), n = geo.getAttribute("position").count;
    const tint = new Float32Array(n), surf = new Float32Array(n * 2), glow = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      tint[i] = uv ? uv.getX(i) : 0;
      glow[i] = uv ? Math.round(uv.getY(i) * 8) : 0;   // (the lamp it is: 1 tail and brake, 2 headlamp, 3 and 4 beacons)
      surf[i * 2] = uv1 ? uv1.getX(i) : 0.5;
      surf[i * 2 + 1] = uv1 ? uv1.getY(i) : 0;
    }
    geo.setAttribute("aTint", new THREE.BufferAttribute(tint, 1));
    geo.setAttribute("aSurf", new THREE.BufferAttribute(surf, 2));
    geo.setAttribute("aGlow", new THREE.BufferAttribute(glow, 1));
    geo.applyMatrix4(mesh.matrixWorld);
    // (the number plates' places: front z, front height, rear z, rear height; none on the trucks)
    geo.userData.plates = Array.isArray(mesh.userData?.plates) ? mesh.userData.plates : null;
    out.push([name, mesh.userData?.variant ?? 0, geo]);
  });
  return out;
}

/** the model's meshes by kind (each kind's first model) */
export function vehicleGeometries(gltf) {
  const out = new Map();
  for (const [kind, variant, geo] of modelGeometries(gltf)) if (variant === 0) out.set(kind, geo); else geo.dispose();
  return out;
}

/** every model by kind: kind -> [geometry of model 0, model 1, ...]
 * @returns {Map<string, THREE.BufferGeometry[]>} */
export function vehicleVariants(gltf) {
  /** @type {Map<string, THREE.BufferGeometry[]>} */
  const out = new Map();
  for (const [kind, variant, geo] of modelGeometries(gltf)) {
    if (!out.has(kind)) out.set(kind, []);
    out.get(kind)[variant] = geo;
  }
  for (const [kind, list] of out) out.set(kind, list.filter(Boolean));
  return out;
}

/** which of n models a vehicle is, from a whole number of its own (its id): the same vehicle, the same model */
export function variantOf(n, seed) {
  if (n <= 1) return 0;
  let h = (Math.imul((seed | 0) ^ 0x5bd1e995, 0x27d4eb2d) >>> 0);
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b) >>> 0;
  return ((h ^ (h >>> 13)) >>> 0) % n;
}

/** a whole number from a string (a car's id, its kind and colour) */
export function seedOf(text) {
  let h = 2166136261;
  for (const ch of String(text)) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return h >>> 0;
}

export const LAMP_CLOCK = { value: 0 };

/** the lit material of a layer's vehicles (key: its own shader cache key; lamps: the instances carry aLamp) */
export function vehicleMaterial(key = "vehicles", { lamps = false } = {}) {
  const mat = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 1, metalness: 1, envMap: vehicleEnv(), envMapIntensity: 1.0, fog: true });
  if (lamps) mat.defines = { VEHICLE_LAMPS: "" };
  mat.onBeforeCompile = shader => {
    shader.uniforms.uLampTime = LAMP_CLOCK;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>
attribute float aTint;
attribute vec2 aSurf;
attribute float aGlow;
varying vec2 vSurf;
varying float vGlow;
#ifdef VEHICLE_LAMPS
attribute vec2 aLamp;
varying vec2 vLamp;
#endif`)
      .replace("#include <color_vertex>", /* glsl */`
        #if defined( USE_COLOR_ALPHA )
          vColor = vec4( 1.0 );
        #elif defined( USE_COLOR ) || defined( USE_INSTANCING_COLOR )
          vColor = vec3( 1.0 );
        #endif
        #ifdef USE_COLOR
          vColor *= color;
        #endif
        #ifdef USE_INSTANCING_COLOR
          vColor.xyz *= mix( vec3( 1.0 ), instanceColor.xyz, aTint );
        #endif
        vSurf = aSurf;
        vGlow = aGlow;
        #ifdef VEHICLE_LAMPS
          vLamp = aLamp;
        #endif`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>
varying vec2 vSurf;
varying float vGlow;
#ifdef VEHICLE_LAMPS
varying vec2 vLamp;
uniform float uLampTime;
#endif`)
      .replace("#include <roughnessmap_fragment>", "float roughnessFactor = roughness * vSurf.x;")
      .replace("#include <metalnessmap_fragment>", "float metalnessFactor = metalness * vSurf.y;")
      .replace("#include <emissivemap_fragment>", /* glsl */`#include <emissivemap_fragment>
        // (a lit lamp's own colour, and how much of the pixel it takes: a lit lens shows its light, not the sky's reflection)
        vec4 vehLamp = vec4( 0.0 );
        #ifdef VEHICLE_LAMPS
        {
          // the lamps of a moving vehicle: the tail lamps bright red while it brakes or stands, the headlamps' day running
          // light, the beacons flashing red and blue in turn while it runs with its siren
          float g = floor( vGlow + 0.5 );
          if ( g == 1.0 ) vehLamp = vec4( 1.0, 0.07, 0.05, 0.85 * vLamp.x );
          else if ( g == 2.0 ) totalEmissiveRadiance += vec3( 0.95, 0.96, 1.0 ) * 0.22;
          else if ( g >= 3.0 && vLamp.y > 0.0 ) {
            float ph = fract( uLampTime * 1.1 + vLamp.y );
            float side = g == 3.0 ? step( ph, 0.5 ) : step( 0.5, ph );
            vehLamp = vec4( g == 3.0 ? vec3( 1.0, 0.1, 0.08 ) : vec3( 0.25, 0.45, 1.0 ), 0.92 * side );
          }
        }
        #endif`)
      .replace("#include <dithering_fragment>", "#include <dithering_fragment>\ngl_FragColor.rgb = mix( gl_FragColor.rgb, vehLamp.rgb, vehLamp.a );");
  };
  mat.customProgramCacheKey = () => `real-vehicles-${key}${lamps ? "-lamps" : ""}`;
  return mat;
}

// what the vehicles reflect: a street's light painted here in code (original, after the same idea as the driver's car's
// car/real/env.js): a sky brighter toward the horizon, the sun high in the south west, a band of building fronts round
// the horizon and the grey road below, as an equirectangular map of light (half floats so the sun can be bright).
const W = 256, H = 128;
const SUN_AZ = 225 * Math.PI / 180, SUN_EL = 50 * Math.PI / 180;
const SUN = new THREE.Vector3(Math.sin(SUN_AZ) * Math.cos(SUN_EL), Math.sin(SUN_EL), -Math.cos(SUN_AZ) * Math.cos(SUN_EL));
const hash = n => { const s = Math.sin(n * 127.1 + 311.7) * 43758.5453; return s - Math.floor(s); };
let env = null;
export function vehicleEnv() {
  if (env) return env;
  const data = new Uint16Array(W * H * 4), half = THREE.DataUtils.toHalfFloat, d = new THREE.Vector3();
  for (let j = 0; j < H; j++) {
    const el = (j + 0.5) / H * Math.PI - Math.PI / 2;
    for (let i = 0; i < W; i++) {
      const u = (i + 0.5) / W, az = (u - 0.5) * Math.PI * 2;
      d.set(Math.cos(az) * Math.cos(el), Math.sin(el), Math.sin(az) * Math.cos(el));
      let r, g, b;
      if (el < 0) {
        const k = 0.36 - 0.18 * Math.min(1, -el / 0.6);
        r = k; g = k * 0.98; b = k * 0.96;
      } else {
        const t = Math.min(1, el / (Math.PI / 2)) ** 0.6;
        r = 1.05 - 0.6 * t; g = 1.12 - 0.5 * t; b = 1.25 - 0.3 * t;
        const c = d.dot(SUN);
        if (c > 0.9994) { r = g = 40; b = 36; } else if (c > 0.9) { const k = ((c - 0.9) / 0.0994) ** 6 * 3; r += k; g += k * 0.95; b += k * 0.85; }
        // building fronts, a few degrees wide each, 4 to 20 degrees high
        const run = Math.floor(u * 60), top = (4 + 16 * hash(run) ** 1.5) * Math.PI / 180;
        if (el < top) { const s = 0.38 + 0.3 * hash(run + 40); r = s; g = s * 0.97; b = s * (hash(run + 80) > 0.5 ? 0.92 : 1.06); }
      }
      const o = (j * W + i) * 4;
      data[o] = half(r); data[o + 1] = half(g); data[o + 2] = half(b); data[o + 3] = half(1);
    }
  }
  const t = new THREE.DataTexture(data, W, H, THREE.RGBAFormat, THREE.HalfFloatType);
  t.mapping = THREE.EquirectangularReflectionMapping;
  t.colorSpace = THREE.LinearSRGBColorSpace;
  t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearFilter; t.generateMipmaps = false;
  t.needsUpdate = true;
  t.name = "vehicles:env";
  env = t;
  return t;
}
