// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/ray.js; unchanged.
// Screen rays (ticket W11): one place that turns a pointer position into a ray through the
// scene and finds where it meets the ground, for the camera controls, click-to-walk and the
// building picker.
import * as THREE from "three";

const ndc = new THREE.Vector2();

/**
 * The ray from the camera through a point on the canvas, in client pixels (into `ray`).
 * @param {THREE.Camera} camera @param {HTMLCanvasElement} canvas
 * @param {number} clientX @param {number} clientY @param {THREE.Raycaster} ray
 */
export function pointerRay(camera, canvas, clientX, clientY, ray) {
  const r = canvas.getBoundingClientRect();
  ndc.set((clientX - r.left) / r.width * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
  camera.updateMatrixWorld();
  ray.setFromCamera(ndc, camera);
  return ray;
}

/**
 * How far along a ray it meets the level y, or NaN when it never does going forward (the ray
 * points up, or within `flat` of level, or meets it further than maxT).
 * @param {THREE.Ray} r @param {number} y
 */
export function distanceToLevel(r, y, maxT = Infinity, flat = 0) {
  if (r.direction.y > -flat || r.direction.y === 0) return NaN;
  const t = (y - r.origin.y) / r.direction.y;
  return t > 0 && t <= maxT ? t : NaN;
}
