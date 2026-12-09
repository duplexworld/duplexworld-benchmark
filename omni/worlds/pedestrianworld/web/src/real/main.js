// The OSM-derived Midtown in 3D: the frozen 2D map raised into a city a walker can explore.
// Its layers have their own ids and ?off= switches; the
// stage built so far (public/real/index.json) says which are drawn, and the page title says "stage n of 6: <name>".
// Test mode exposes the OSM walker and walk network to the sidecar.
import * as THREE from "three";
import { readSettings } from "../core/settings.js";
import { createStage } from "../core/stage.js";
import { createLayers } from "../core/layers.js";
import { exposeTestMode } from "../core/testmode.js";
import { createCameraModes } from "../core/cameras.js";
import { createCameraSwitch } from "../ui/camera-switch.js";
import { loadIndex } from "./data.js";
import { REAL_LAYERS, REAL_ROLES, REAL_OFF_BY_DEFAULT } from "./layers/index.js";
import { createLayersPanel } from "./ui/panel.js";

const SKY = 0xd4e1e8;
// the camera's named views, in plan metres: the overview, Midtown from the south west, high, toward Grand Central;
// top, straight down over the whole map; street, a low look up the avenues
const PRESETS = {
  overview: { pos: [-1900, 1250, 1500], target: [-350, 0, 0] },
  top: { pos: [-380, 4300, 180], target: [-380, 0, 179] },
  street: { pos: [-520, 60, 420], target: [-250, 20, -60] },
};
// the haze, metres from the camera: where it starts and where it is whole at street level, and how much further
// each metre the camera rises takes them, so the overview sees the whole map and the street a city fading out
const FOG = { near: 900, far: 3200, nearPerRise: 1.2, farPerRise: 2.2 };

const settings = readSettings();
const index = await loadIndex();
const n = index.stage.n;
document.title = `Pedestrian world: real Midtown in 3D, stage ${n} of ${index.stage.of}: ${index.stage.name}` +
  (index.moving ? `; moving life, stage ${index.moving.n} of ${index.moving.of}: ${index.moving.name}` : "");
const stage = createStage(document.getElementById("stage"), settings);
stage.scene.background = new THREE.Color(SKY);
stage.scene.fog = new THREE.Fog(SKY, FOG.near, FOG.far);
//the build fits the views to the map's area (index.views); an older index uses the fixed ones
for (const [name, view] of Object.entries({ ...PRESETS, ...(index.views || {}) })) stage.setPreset(name, view);
stage.setCamera("overview");

const defs = REAL_LAYERS.filter(d => d.stage <= n && (!d.when || d.when(index))).map(d => d.layer);
const layers = createLayers(defs);
const world = exposeTestMode(stage, layers, () => ({ real: { stage: index.stage, release: index.release.name } }),
  REAL_ROLES);
stage.onFrame((dt, t) => layers.update(dt, t));
// the haze thins as the camera rises
stage.onFrame(() => {
  const y = Math.max(0, stage.camera.position.y);
  /** @type {THREE.Fog} */ (stage.scene.fog).near = FOG.near + y * FOG.nearPerRise;
  /** @type {THREE.Fog} */ (stage.scene.fog).far = FOG.far + y * FOG.farPerRise;
});
const cameras = createCameraModes(stage, layers, REAL_ROLES);
stage.onFrame((dt, t) => cameras.update(dt, t)); // t: the world clock, for the head wobble
Object.assign(stage, { cameras });

// a layer that starts off (the walk network view) stays off unless the address asks for it (?on=)
const asked = new Set((new URLSearchParams(location.search).get("on") || "").split(",").filter(Boolean));
for (const id of REAL_OFF_BY_DEFAULT) if (!asked.has(id)) settings.off.add(id);
await layers.apply({ stage, settings }, settings.off);
createCameraSwitch({ cameras, layers, stage, roles: REAL_ROLES });
// the map is built with OpenStreetMap data (ODbL): every page drawn from it shows the credit (CLAUDE.md), the text
// config/world.yaml city3d.credit gives (the build writes it into the index)
const credit = document.createElement("div");
credit.dataset.testid = "real-credits";
credit.textContent = index.credit;
Object.assign(credit.style, { position: "fixed", right: "8px", bottom: "6px", font: "11px sans-serif", color: "#2c3a44",
  background: "rgba(244, 238, 226, 0.78)", padding: "2px 6px", borderRadius: "4px", pointerEvents: "none", zIndex: "5" });
document.body.append(credit);
// the layers panel and the hover card (src/real/ui/panel.js); test mode can ask the card what is at a pixel
const panel = await createLayersPanel({ stage, layers, settings, index });

// review, test mode: what is drawn now. One picture is drawn as the render loop would; then for each layer's
// group in the scene (named by its layer id), the meshes (and lines) three.js draws from this camera (visible all the way up, in
// the view when culled by it, an instanced one with instances), and the renderer's own draw calls for that picture.
const frustum = new THREE.Frustum(), viewProj = new THREE.Matrix4();
function draws() {
  stage.controls.update();
  stage.renderer.render(stage.scene, stage.camera);
  const calls = stage.renderer.info.render.calls;
  const cam = stage.camera;
  cam.updateMatrixWorld();
  frustum.setFromProjectionMatrix(viewProj.multiplyMatrices(cam.projectionMatrix, cam.matrixWorldInverse));
  const perLayer = {};
  for (const group of stage.scene.children) {
    if (!group.name) continue;
    let n = 0;
    group.traverseVisible(o => {
      const m = /** @type {THREE.Mesh} */ (o);
      if (!m.isMesh && !/** @type {THREE.Line} */ (/** @type {unknown} */ (o)).isLine) return; // lines draw too (the network view)
      if (/** @type {THREE.InstancedMesh} */ (o).isInstancedMesh && /** @type {THREE.InstancedMesh} */ (o).count === 0) return;
      if (m.frustumCulled && !frustum.intersectsObject(m)) return;
      n++;
    });
    perLayer[group.name] = (perLayer[group.name] || 0) + n;
  }
  return { layers: perLayer, calls };
}
Object.assign(world, { inspect: (x, y) => panel.show(+x, +y), switches: () => panel.switches(), setLayer: panel.set, draws });
world.ready = true;
