// the facades of the real Midtown: the buildings' unlit, light-baked material with each wall's windows drawn
// from four numbers a vertex (aFacade, written by src/city3d/facades.py): u, the window columns along the wall (a
// whole number of them at its far corner, OSM2World's idea), v, metres above the building's ground, the wall's top,
// and a code (the facade type, a shopfront and a cornice flag, the storey height), packed as the build's layout says
// (index.json layers.buildings.facades.layout, the one place it is defined: src/city3d/facades.py LAYOUT). Our own
// small patterns, mapped in metres, no textures:
//
//curtain wall: glass with a fine mullion grid, darker low and lighter high, with a painted sky reflection
//ribbon: bands of glass and spandrel, a storey each
//punched: the wall's colour with a window in each column of each storey
//panel: metal or concrete with narrow windows
//blank (party walls, a slab's ends, window=no); none, no facade (the plain wall of )
//
// A shopfront band runs along a street-facing ground floor; a cornice line under the top of older masonry. Where a
// window column or a storey grows smaller than about two pixels, the pattern fades into its own average colour, so
// far buildings show painted storey bands rather than flicker (the spec's far-building fallback, built in).
//
// review: the facades are their own layer, real-facades (?off=real-facades, the layers panel): switched off, the
// walls show their plain colour (aPlain, 's, the glass tint left out) and no pattern. The buildings layer only asks
// this module for its material (facadeMaterial); the layer switches it and holds each building's facade record.
//
//Actions: facades every building's facade record (facades.json), facadeOf(id) one building's, or null.
//report: mode, types (how many buildings of each), shown (whether the walls show their facades).
import { flatMaterial, loadIndex, loadJson } from "./data.js";

const glsl = L => /* glsl */`
  #define FACADE_SHOP ${L.shop.toFixed(1)}
  #define FACADE_CORNICE ${L.cornice.toFixed(1)}
  #define FACADE_STOREY ${L.storey.toFixed(1)}
  #define FACADE_STOREY_PER_M ${L.storey_per_m.toFixed(1)}
  #define T_CURTAIN ${L.types.curtain.toFixed(1)}
  #define T_RIBBON ${L.types.ribbon.toFixed(1)}
  #define T_PUNCHED ${L.types.punched.toFixed(1)}
  #define T_PANEL ${L.types.panel.toFixed(1)}
  #define T_NONE ${L.types.none.toFixed(1)}
  float facadeBox(float a, float lo, float hi, float w) {
    return smoothstep(lo - w, lo + w, a) * (1.0 - smoothstep(hi - w, hi + w, a));
  }
  vec3 facadeColour(vec3 wall, vec4 f) {
    float code = floor(f.w + 0.5);
    float typ = mod(code, FACADE_SHOP);
    if (abs(typ - T_NONE) < 0.5) return wall;
    float shop = mod(floor(code / FACADE_SHOP), 2.0);
    float corn = mod(floor(code / FACADE_CORNICE), 2.0);
    float storey = max(2.0, floor(code / FACADE_STOREY) / FACADE_STOREY_PER_M);
    float u = f.x, v = f.y, top = f.z;
    const float G = ${L.ground_floor_m.toFixed(2)};
    float lum = dot(wall, vec3(0.2126, 0.7152, 0.0722));
    // dark glass that keeps the wall's baked light (its sun side, its height)
    vec3 win = vec3(0.030, 0.042, 0.058) * (0.55 + 2.2 * lum);
    float fs = v >= G ? (v - G) / storey : v / G;
    float su = fract(u), sv = fract(fs);
    float du = max(fwidth(u), 1e-4), dv = max(fwidth(fs), 1e-4);
    float far = smoothstep(0.22, 0.55, max(du, dv));
    float wu = min(du, 0.25), wv = min(dv, 0.25);
    vec3 col = wall, avg = wall;
    win += vec3(0.020, 0.030, 0.042) * sv;  // the sky's glint, brighter toward each window's head
    if (abs(typ - T_CURTAIN) < 0.5) {          // curtain wall
      float t = clamp(v / max(top, 1.0), 0.0, 1.0);
      vec3 glass = wall * (0.62 + 0.55 * t);
      glass += vec3(0.030, 0.045, 0.060) * (0.5 + 0.5 * sin(v * 0.045 + u * 0.21)) * (0.4 + t);
      float mull = 1.0 - facadeBox(su, 0.05, 0.95, wu) * facadeBox(sv, 0.07, 1.0, wv);
      col = mix(glass, glass * 0.55, mull * 0.85);
      avg = glass * 0.9;
    } else if (abs(typ - T_RIBBON) < 0.5) {   // ribbon windows
      float band = facadeBox(sv, 0.36, 0.93, wv);
      float mull = 1.0 - facadeBox(su, 0.03, 0.97, wu);
      col = mix(wall, mix(win * 1.4, win * 0.6, mull), band);
      avg = mix(wall, win * 1.3, 0.55);
    } else if (abs(typ - T_PUNCHED) < 0.5) {   // punched windows
      float w = facadeBox(su, 0.27, 0.73, wu) * facadeBox(sv, 0.22, 0.82, wv);
      col = mix(wall, win, w);
      col = mix(col, wall * 0.82, facadeBox(sv, 0.17, 0.22, wv) * facadeBox(su, 0.25, 0.75, wu));  // the sill's shadow
      avg = mix(wall, win, 0.25);
    } else if (abs(typ - T_PANEL) < 0.5) {   // panels with narrow windows
      float w = facadeBox(su, 0.41, 0.59, wu) * facadeBox(sv, 0.14, 0.86, wv);
      float joint = 1.0 - facadeBox(sv, 0.03, 0.97, wv);
      col = mix(mix(wall, wall * 0.84, joint), win, w);
      avg = mix(wall, win, 0.12);
    }
    col = mix(col, avg, far);
    if (shop > 0.5 && v < G && v > -0.2) {  // the shopfront: glass in frames a column wide, a sign band over it
      float dvs = max(fwidth(v), 1e-3);
      float glazed = facadeBox(v, 0.25, 3.35, dvs) * facadeBox(su, 0.05, 0.95, wu);
      vec3 inside = vec3(0.16, 0.12, 0.075) * (0.7 + 1.6 * lum);
      col = mix(wall * 0.78, inside, glazed);
      col = mix(col, wall * 0.45, facadeBox(v, 3.55, 4.25, dvs));
    }
    if (corn > 0.5) {         // the cornice under the roof, its shadow beneath
      float dvs = max(fwidth(v), 1e-3);
      col = mix(col, wall * 1.22, facadeBox(v, top - 1.1, top - 0.35, dvs));
      col = mix(col, wall * 0.6, facadeBox(v, top - 1.45, top - 1.1, dvs));
    }
    return col;
  }
`;

// the buildings' material: unlit vertex colours, as before, with the facade pattern over each wall while the facades
// are shown (setFacades), the walls' plain colour while not; with no layout (no facades built) the plain material
export function facadeMaterial(layout) {
  const mat = flatMaterial();
  if (!layout) return mat;
  const shown = { value: 0 };
  mat.userData.facadesShown = shown;
  mat.onBeforeCompile = shader => {
    shader.uniforms.uFacades = shown;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute vec4 aFacade;\nattribute vec4 aPlain;\nvarying vec4 vFacade;\nvarying vec3 vPlain;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvFacade = aFacade;\nvPlain = aPlain.rgb;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\nuniform float uFacades;\nvarying vec4 vFacade;\nvarying vec3 vPlain;\n${glsl(layout)}`)
      .replace("#include <color_fragment>", "#include <color_fragment>\ndiffuseColor.rgb = uFacades > 0.5 ? facadeColour(diffuseColor.rgb, vFacade) : vPlain;");
  };
  mat.customProgramCacheKey = () => "real-facades";
  return mat;
}

// show or hide the facades on a material facadeMaterial made
export function setFacades(material, on) {
  if (material?.userData?.facadesShown) material.userData.facadesShown.value = on ? 1 : 0;
}

export const realFacadesLayer = {
  id: "real-facades",
  needs: ["real-buildings"],
  label: "Facades (windows, glass, shopfronts)",
  async build({ layers }) {
    const index = await loadIndex();
    const info = index.layers.buildings.facades;
    const facades = (await loadJson(info.file)).buildings;
    const byId = new Map(facades.map(f => [f.id, f]));
    const material = layers.get("real-buildings").actions.material();
    setFacades(material, true);
    let shown = true;
    return {
      actions: { facades: () => facades, facadeOf: id => byId.get(id) || null },
      report: () => ({ mode: info.mode, types: info.types, buildings: facades.length, shown }),
      dispose() { setFacades(material, false); shown = false; },
    };
  },
};
