//the dashcam where a real one sits (?upgrade=dashcam). A real dashcam is stuck to the inside
// of the windscreen behind the rear-view mirror, high in the middle of the glass: it sees the road ahead through the
// glass, the top of the bonnet and the dashboard's edge at the foot of its picture, the wipers when they sweep and the
// rain on the glass, and never the rear-view or side mirrors (they are behind it or outside its field). Most stamp the
// date, the time and the speed in a corner of the picture. Before this, the camera stood on the roof outside the glass,
// with the three mirrors' pictures laid over its view (C10).
//
//dashcamPose(CAR) where the lens is and where it looks, in the car's frame (x forward, y up, z right)
//createStamp the date, time and speed stamp: a plane before the lens, its canvas repainted each second
import * as THREE from "three";
import { GLASS } from "./spec.js";

// the lens: 6 cm over the rear-view mirror's middle and 4 cm to its passenger side (where the mount's foot clears the
// mirror's stalk), 12 cm behind the glass along the car (a real lens sits 3 to 5 cm off it; ours stands behind the
// cabin's drawn layer of drops and mist, src/car/cabin.js, 3 cm inside the glass, so the rain on the glass is in its
// picture, and the near plane is 2 cm so that layer is not cut); tipped 8 degrees up, so the
// bonnet is a thin strip at the foot and the sky fills the top third, as in the reference frames (worlds/trial-board/
// cali-look/ref/dashcam), with a 60 degree field up and down (about 91 across at 16:9, 100 corner to corner: a common
// dashcam's 120 to 140 degree fisheye corrected to a flat picture, as most dashcam apps show it)
const ABOVE_MIRROR = 0.06, PASSENGER_SIDE = 0.04, BEHIND_GLASS = 0.12, PITCH = 8 * Math.PI / 180;
export const DASHCAM_FOV = 60, DASHCAM_NEAR = 0.02;

/** @param {any} CAR the car's figures (src/car/spec.js) */
export function dashcamPose(CAR) {
  const y = CAR.rearViewY + ABOVE_MIRROR;
  // (the glass's inner face at this height: the windscreen runs from the cowl at the beltline up to the roof's front)
  const f = (y - CAR.beltline) / (CAR.height - CAR.beltline);
  const glassX = CAR.cowlX - f * (CAR.cowlX - CAR.roofFrontX);
  const x = glassX - BEHIND_GLASS, z = PASSENGER_SIDE;
  const ahead = 10;
  return { at: [x, y, z], look: [x + ahead, y + ahead * Math.tan(PITCH), z], glassX, glassWidth: GLASS.width };
}

// the stamp: white monospace with a dark edge, bottom left, as most dashcams burn it into the picture
const STAMP_PX = [720, 44];
export function createStamp() {
  const canvas = document.createElement("canvas");
  canvas.width = STAMP_PX[0]; canvas.height = STAMP_PX[1];
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, fog: false, depthTest: false, depthWrite: false, toneMapped: false });
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), mat);
  mesh.name = "car:dashcam-stamp"; mesh.renderOrder = 960; mesh.frustumCulled = false; mesh.visible = false;
  let last = "";
  /** @param {string} text */
  function paint(text) {
    if (text === last) return;
    last = text;
    const g = /** @type {CanvasRenderingContext2D} */ (canvas.getContext("2d"));
    g.clearRect(0, 0, canvas.width, canvas.height);
    g.font = "600 30px 'DejaVu Sans Mono', 'Liberation Mono', monospace";
    g.textBaseline = "middle";
    g.lineWidth = 5; g.strokeStyle = "rgba(0,0,0,0.75)"; g.lineJoin = "round";
    g.strokeText(text, 6, canvas.height / 2);
    g.fillStyle = "rgba(255,255,255,0.92)";
    g.fillText(text, 6, canvas.height / 2);
    tex.needsUpdate = true;
  }
  // (placed in the camera's own frame each frame: D metres before the lens, its bottom left at the picture's corner)
  const D = 0.3;
  /** @param {THREE.PerspectiveCamera} camera */
  function place(camera) {
    const h = 2 * D * Math.tan(camera.fov * Math.PI / 360), w = h * camera.aspect;
    const sh = h * 0.042, sw = sh * STAMP_PX[0] / STAMP_PX[1];
    mesh.scale.set(sw, sh, 1);
    const off = new THREE.Vector3(-w / 2 + sw / 2 + w * 0.018, -h / 2 + sh / 2 + h * 0.03, -D);
    mesh.position.copy(camera.position).add(off.applyQuaternion(camera.quaternion));
    mesh.quaternion.copy(camera.quaternion);
  }
  return { mesh, paint, place };
}

//the stamp's text: the world's date (fixed, the tasks' day) and clock, and the speed in mph, as "2026/11/10 17:03:12 25 MPH"
/** @param {number | null} hour the world's clock in hours (src/real/layers/signals.js hour()) @param {number} mph */
export function stampText(hour, mph) {
  const h = Number.isFinite(hour) ? /** @type {number} */ (hour) : 0;
  const s = Math.floor(((h % 24) + 24) % 24 * 3600);
  const two = n => String(n).padStart(2, "0");
  return `2026/11/10 ${two(Math.floor(s / 3600))}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}  ${String(Math.round(mph)).padStart(2, " ")} MPH`;
}
