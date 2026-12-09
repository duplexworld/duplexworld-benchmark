//the look upgrade "car" (?upgrade=car): the driver's own car's surfaces as lit materials (three.js's
// physically based MeshStandardMaterial and MeshPhysicalMaterial, MIT), each lit only by the car's own light map
// (./env.js): clear-coated paint, glass that reflects, satin and gloss plastics, chrome, rubber, fabric and leather.
// Made once a kind and shared. Original code.
import * as THREE from "three";
import { carEnv } from "./env.js";

// a fine noise picture (fabric, leather grain, soft-touch plastic): a fixed hash, so every run draws it alike
function grain(size, amount, scale = 1, seed = 1) {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas"); c.width = c.height = size;
  const g = c.getContext("2d"), img = g.createImageData(size, size);
  for (let i = 0; i < size * size; i++) {
    const x = i % size, y = (i / size) | 0;
    const h = Math.sin((x * 12.9898 + y * 78.233) * scale + seed * 37.719) * 43758.5453;
    const v = 128 + (h - Math.floor(h) - 0.5) * 2 * amount;
    img.data[i * 4] = img.data[i * 4 + 1] = img.data[i * 4 + 2] = v; img.data[i * 4 + 3] = 255;
  }
  g.putImageData(img, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.colorSpace = THREE.NoColorSpace;
  return t;
}
// the honeycomb of a grille: dark cells in a slightly lighter web
function honeycomb() {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas"); c.width = 128; c.height = 74;
  const g = c.getContext("2d");
  g.fillStyle = "#3a3d40"; g.fillRect(0, 0, 128, 74);
  g.fillStyle = "#040506";
  const hex = (cx, cy, r) => { g.beginPath(); for (let k = 0; k < 6; k++) { const a = Math.PI / 6 + k * Math.PI / 3; g.lineTo(cx + r * Math.cos(a), cy + r * Math.sin(a)); } g.closePath(); g.fill(); };
  for (let row = -1; row < 4; row++) for (let col = -1; col < 6; col++) hex(col * 32 + (row % 2 ? 16 : 0), row * 27.7, 15);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}

let made = null;
/** @param {string} paint the body's colour */
export function carMaterials(paint) {
  if (made && made.paintHex === paint) return made;
  const env = carEnv(), side = THREE.DoubleSide;
  const std = (o) => new THREE.MeshStandardMaterial({ envMap: env, side, ...o });
  const phys = (o) => new THREE.MeshPhysicalMaterial({ envMap: env, side, ...o });
  const fabricBump = grain(128, 60, 1, 3), leatherBump = grain(256, 40, 0.37, 7), softBump = grain(128, 25, 0.8, 11);
  const rep = (t, n) => { if (!t) return t; const c = t.clone(); c.repeat.set(n, n); c.needsUpdate = true; return c; };
  made = {
    paintHex: paint,
    // clear-coated paint: a coloured base a little metallic under a glossy clear layer
    paint: phys({ color: paint, metalness: 0.05, roughness: 0.5, clearcoat: 0.75, clearcoatRoughness: 0.03, envMapIntensity: 0.75 }),
    // piano-black trim (pillars, mirror arms) and the satin black plastic of the bumpers' lower parts
    gloss: phys({ color: "#08090a", metalness: 0, roughness: 0.2, clearcoat: 1, clearcoatRoughness: 0.04, envMapIntensity: 1.0 }),
    satin: std({ color: "#17181a", metalness: 0, roughness: 0.62, envMapIntensity: 0.8 }),
    seam: std({ color: "#050505", roughness: 0.9, envMapIntensity: 0.2 }),
    chrome: std({ color: "#eef1f3", metalness: 1, roughness: 0.08, envMapIntensity: 1.2 }),
    alloy: std({ color: "#c7ccd1", metalness: 0.9, roughness: 0.26, envMapIntensity: 1.1 }),
    alloyDark: std({ color: "#4b5055", metalness: 0.8, roughness: 0.4, envMapIntensity: 0.9 }),
    disc: std({ color: "#7c8084", metalness: 0.85, roughness: 0.5, envMapIntensity: 0.8 }),
    calliper: std({ color: "#3a3e43", metalness: 0.3, roughness: 0.5, envMapIntensity: 0.8 }),
    tyre: std({ color: "#1b1c1d", metalness: 0, roughness: 0.88, envMapIntensity: 0.7 }),
    rubber: std({ color: "#0b0b0c", metalness: 0, roughness: 0.95, envMapIntensity: 0.12 }),
    // tinted glass: dark, smooth, and most of what it shows the sky and the street reflected
    glass: phys({ color: "#04070a", metalness: 0, roughness: 0.03, clearcoat: 1, clearcoatRoughness: 0.02, envMapIntensity: 0.9,
      transparent: true, opacity: 0.86, depthWrite: false }),
    // a lamp's clear cover over its own light
    lens: phys({ color: "#ffffff", metalness: 0, roughness: 0.02, clearcoat: 1, clearcoatRoughness: 0.02, envMapIntensity: 0.9,
      transparent: true, opacity: 0.12, depthWrite: false }),
    redLens: phys({ color: "#ff3a2e", metalness: 0, roughness: 0.05, clearcoat: 1, clearcoatRoughness: 0.03, envMapIntensity: 1.3,
      transparent: true, opacity: 0.3, depthWrite: false }),
    lampBowl: std({ color: "#9aa2a8", metalness: 1, roughness: 0.18, envMapIntensity: 1.2 }),
    mirror: std({ color: "#5d666c", metalness: 1, roughness: 0.05, envMapIntensity: 0.5 }),
    grille: std({ color: "#ffffff", map: honeycomb(), metalness: 0.2, roughness: 0.45, envMapIntensity: 0.9 }),
    plateBack: std({ color: "#0e0f10", roughness: 0.7 }),
    // the cabin: soft-touch plastic, a lighter fabric for the roof lining and the pillars, the seats' fabric, leather,
    // piano black, brushed and bright metal trim
    soft: std({ color: "#2a2d31", metalness: 0, roughness: 0.78, bumpMap: rep(softBump, 6), bumpScale: 0.6, envMapIntensity: 0.55 }),
    softLight: std({ color: "#55534f", metalness: 0, roughness: 0.8, bumpMap: rep(softBump, 6), bumpScale: 0.6, envMapIntensity: 0.55 }),
    hard: std({ color: "#1d2023", metalness: 0, roughness: 0.55, envMapIntensity: 0.55 }),
    headliner: std({ color: "#c6c5c2", metalness: 0, roughness: 0.96, bumpMap: rep(fabricBump, 18), bumpScale: 0.8, envMapIntensity: 0.95 }),
    headlinerDark: std({ color: "#9a9996", metalness: 0, roughness: 0.9, envMapIntensity: 0.9 }),
    seat: std({ color: "#25282c", metalness: 0, roughness: 0.92, bumpMap: rep(fabricBump, 10), bumpScale: 0.9, envMapIntensity: 0.5 }),
    leather: std({ color: "#1b1c1e", metalness: 0, roughness: 0.55, bumpMap: rep(leatherBump, 4), bumpScale: 0.7, envMapIntensity: 0.7 }),
    piano: phys({ color: "#050607", metalness: 0, roughness: 0.12, clearcoat: 1, clearcoatRoughness: 0.03, envMapIntensity: 0.9 }),
    brushed: std({ color: "#a9adb1", metalness: 0.9, roughness: 0.32, envMapIntensity: 0.9 }),
    bright: std({ color: "#dfe3e6", metalness: 1, roughness: 0.12, envMapIntensity: 1.0 }),
    carpet: std({ color: "#18191b", metalness: 0, roughness: 1, bumpMap: rep(fabricBump, 30), bumpScale: 1, envMapIntensity: 0.3 }),
    key: std({ color: "#2b2f33", metalness: 0, roughness: 0.5, envMapIntensity: 0.6 }),
  };
  return made;
}
