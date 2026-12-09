// Geometry helpers for the OSM city's retained people and vehicle models.
import * as THREE from "three";
import { KINDS } from "../traffic/kinds.js";

export function modelGeometries(gltf) {
  const out = new Map();
  if (!gltf) return out;
  gltf.scene.updateMatrixWorld(true);
  const found = [];
  gltf.scene.traverse(o => {
    const mesh = /** @type {THREE.Mesh} */ (o);
    if (mesh.isMesh && mesh.userData.model && mesh.geometry.getAttribute("_tag")) found.push(mesh);
  });
  for (const mesh of found.sort((a, b) => a.userData.model.localeCompare(b.userData.model))) {
    const src = mesh.geometry;
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", src.getAttribute("position").clone().applyMatrix4(mesh.matrixWorld));
    geometry.setAttribute("color", src.getAttribute("color"));
    const tag = src.getAttribute("_tag");
    const values = new Float32Array(tag.count * 4);
    for (let i = 0; i < tag.count; i++) {
      values.set([tag.getX(i), tag.getY(i), tag.getZ(i), 0], i * 4);
    }
    geometry.setAttribute("aTag", new THREE.BufferAttribute(values, 4));
    geometry.setAttribute("aPivot", src.getAttribute("_pivot"));
    if (src.index) geometry.setIndex(src.index);
    geometry.name = mesh.userData.model;
    out.set(geometry.name, geometry);
  }
  return out;
}

export function kindGeometries(gltf) {
  const out = new Map();
  if (!gltf) return out;
  gltf.scene.updateMatrixWorld(true);
  gltf.scene.traverse(o => {
    const mesh = /** @type {THREE.Mesh} */ (o);
    const kind = mesh.userData?.kind ?? mesh.name;
    if (!mesh.isMesh || !KINDS[kind]) return;
    const src = mesh.geometry;
    const geometry = new THREE.BufferGeometry();
    geometry.setIndex(src.getIndex());
    geometry.setAttribute("position", src.getAttribute("position"));
    geometry.setAttribute("color", src.getAttribute("color"));
    const uv = src.getAttribute("uv");
    const tint = new Float32Array(src.getAttribute("position").count);
    if (uv) {
      for (let i = 0; i < tint.length; i++) tint[i] = uv.getX(i);
    }
    geometry.setAttribute("aTint", new THREE.BufferAttribute(tint, 1));
    geometry.applyMatrix4(mesh.matrixWorld);
    out.set(kind, geometry);
  });
  return out;
}

export function standInGeometry(tall) {
  const positions = [];
  const colours = [];
  const tints = [];
  const indices = [];
  const glass = new THREE.Color("#a9c7d6");

  function box(x0, y0, z0, x1, y1, z1, sideTint) {
    const faces = [
      [[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0], 1.0, 1],
      [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1], 0.74, sideTint],
      [[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0], 0.7, sideTint],
      [[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1], 0.8, sideTint],
      [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0], 0.8, sideTint],
    ];
    for (const [a, b, c, d, light, tint] of faces) {
      const base = positions.length / 3;
      for (const point of [a, b, c, d]) {
        positions.push(...point);
        const value = light * (0.82 + 0.18 * point[1]);
        if (tint) colours.push(value, value, value);
        else colours.push(glass.r * value, glass.g * value, glass.b * value);
        tints.push(tint);
      }
      indices.push(base, base + 1, base + 2, base, base + 2, base + 3);
    }
  }

  if (tall) box(-0.5, 0.1, -0.5, 0.5, 1.0, 0.5, 1);
  else {
    box(-0.5, 0.12, -0.5, 0.5, 0.56, 0.5, 1);
    box(-0.42, 0.56, -0.3, 0.42, 1.0, 0.24, 0);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colours, 3));
  geometry.setAttribute("aTint", new THREE.Float32BufferAttribute(tints, 1));
  geometry.setIndex(indices);
  return geometry;
}

export function blobTexture() {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 64;
  const context = canvas.getContext("2d");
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
