// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/main.js; adapted for California (below).
// C04, the Bay Area in 3D: the frozen 2D map (release map2d) raised into tiles a camera can fly over and a walker
// can walk through in the downtowns, built in six stages . Its layers have their own ids
// and ?off= switches; the stage built so far (data/index.json) says which are drawn, and the page title says "stage
// n of 6: <name>". Copied from NYC World, commit 9030633, web/src/real/main.js, and adapted: California's layers and
// roles, its camera views and haze (a region, not a neighbourhood), the free camera, the near plane kept to the
// camera's height so depth stays sharp from the pavement to high above the bay.
//
// Address bar: ?off=buildings,far (layers off), ?view=x,y,z,tx,ty,tz (the camera), ?mode=fly|overview|follow|first,
// ?test=1 (test mode: window.__world), ?at=x,z[,heading] (where the walker starts).
import * as THREE from "three";
import { readSettings } from "../core/settings.js";
import { createStage } from "../core/stage.js";
import { createLayers } from "../core/layers.js";
import { exposeTestMode } from "../core/testmode.js";
import { createCameraModes } from "../core/cameras.js";
import { createCameraSwitch } from "../ui/camera-switch.js";
import { createLayersPanel } from "./ui/panel.js";
import { loadIndex, meshoptReady } from "./data.js";
import { MANUAL_CLOCK } from "../core/replayable.js";
import { CA_LAYERS, CA_ROLES, CA_OFF_BY_DEFAULT } from "./layers/index.js";

const SKY = 0xd3dee6;
// the camera's named views, in plan metres: the overview, San Francisco from the south west over Twin Peaks toward
// downtown and the Bay Bridge; top, high over the whole bay; street, a low look up Market Street
const PRESETS = {
  overview: { pos: [-6200, 2600, 6400], target: [700, 0, -300] },
  top: { pos: [16000, 52000, 30000], target: [16000, 0, 29000] },
  street: { pos: [-300, 80, 1300], target: [900, 20, 200] },
};
// the haze, metres from the camera: where it starts and where it is whole at street level, and how much further each
// metre the camera rises takes them (NYC World's numbers grown for a region)
const FOG = { near: 1400, far: 9000, nearPerRise: 2.0, farPerRise: 9.0 };

const settings = readSettings();
// Load the tile index and ready the meshopt decoder together; the decoder is needed before the first tile is drawn
// if the tile set is meshopt-encoded (C04 prototype), and is a no-op otherwise.
const [index] = await Promise.all([loadIndex(), meshoptReady]);
const n = index.stage.n;
document.title = `The Bay Area in 3D, stage ${n} of ${index.stage.of}: ${index.stage.name}` +
  (index.moving ? `; moving life, stage ${index.moving.n} of ${index.moving.of}: ${index.moving.name}` : ""); // C06
const stage = createStage(document.getElementById("stage"), settings);
stage.scene.background = new THREE.Color(SKY);
stage.scene.fog = new THREE.Fog(SKY, FOG.near, FOG.far);
for (const [name, view] of Object.entries(PRESETS)) stage.setPreset(name, view);
stage.setCamera("overview");
const q = new URLSearchParams(location.search);
if (q.get("view")) {
  const v = q.get("view").split(",").map(Number);
  if (v.length === 6 && v.every(Number.isFinite)) {
    stage.camera.position.set(v[0], v[1], v[2]); stage.controls.target.set(v[3], v[4], v[5]); stage.controls.update();
  }
}

const defs = CA_LAYERS.filter(d => d.stage <= n && (!d.when || d.when(index))).map(d => d.layer);
// C06: the layers that start off, unless the address asks for them (?on=network-view)
const on = new Set((q.get("on") || "").split(",").filter(Boolean));
for (const id of CA_OFF_BY_DEFAULT) if (!on.has(id)) settings.off.add(id);
const layers = createLayers(defs);
const world = exposeTestMode(stage, layers, () => ({ city: { stage: index.stage, release: index.release.name },
  near: +stage.camera.near.toFixed(2) }), CA_ROLES);
stage.onFrame((dt, t) => layers.update(dt, t));
const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? 0;
// the haze thins as the camera rises; the near plane follows the camera's height over the ground, so depth stays
// sharp at the pavement and from high above (Follow and First person keep their own)
stage.onFrame(() => {
  const p = stage.camera.position;
  const over = Math.max(0, p.y - groundAt(p.x, p.z));
  const fog = /** @type {THREE.Fog} */ (stage.scene.fog);
  // (C07: the car's weather thickens the haze in fog, stage.state.fogScale)
  const thick = stage.state.fogScale ?? 1;
  fog.near = (FOG.near + over * FOG.nearPerRise) * thick * thick;
  fog.far = (FOG.far + over * FOG.farPerRise) * thick;
  // (C10: in the car's views the haze closes in on the neighbourhood drawn, so its edge is never seen)
  const r = stage.state.drawRadius;
  if (r != null) { fog.near = Math.min(fog.near, r * 0.45); fog.far = Math.min(fog.far, r * 0.95); }
  const mode = stage.state.cameraMode;
  if (mode === "overview" || mode === "fly") {
    const near = Math.min(40, Math.max(0.5, over / 40));
    if (Math.abs(near - stage.camera.near) > 0.05 * near) { stage.camera.near = near; stage.camera.updateProjectionMatrix(); }
  }
});
const cameras = createCameraModes(stage, layers, CA_ROLES);
stage.onFrame(dt => cameras.update(dt));
Object.assign(stage, { cameras });

await layers.apply({ stage, settings }, settings.off);
createCameraSwitch({ cameras, layers, stage, roles: CA_ROLES });
// C06 stage 6: the layers panel and the hover card (src/real/ui/panel.js)
const panel = (index.moving?.n ?? 0) >= 6 ? await createLayersPanel({ stage, layers, settings, index, offByDefault: CA_OFF_BY_DEFAULT }) : null;
if (q.get("mode")) cameras.set(q.get("mode"));
// the map is built with OpenStreetMap data (ODbL): every page drawn from it shows the credit (CLAUDE.md), the text
// config/world.yaml city3d.credit gives (the build writes it into the index)
const credit = document.createElement("div");
credit.dataset.testid = "credits";
credit.textContent = index.credit;
Object.assign(credit.style, { position: "fixed", right: "8px", bottom: "6px", font: "11px sans-serif", color: "#2c3a44",
  background: "rgba(244, 238, 226, 0.78)", padding: "2px 6px", borderRadius: "4px", pointerEvents: "none", zIndex: "5" });
document.body.append(credit);
const title = document.createElement("div");
title.dataset.testid = "title";
title.textContent = document.title;
Object.assign(title.style, { position: "fixed", left: "10px", top: "8px", font: "600 13px sans-serif", color: "#2c3a44",
  background: "rgba(244, 238, 226, 0.82)", padding: "3px 8px", borderRadius: "5px", pointerEvents: "none", zIndex: "5" });
document.body.append(title);
// tests and the review shots: wait until every tile wanted from where the camera is has loaded
//(C06: the layers that only stream and draw, which settle may update on the manual clock)
const STREAMING = CA_LAYERS.filter(d => d.streams).map(d => d.layer.id);
Object.assign(world, {
  index: () => index,
  // C06: switch a layer on or off (the layers panel does the same), as NYC World's test mode does
  async setLayer(id, show) {
    if (panel) await panel.set(id, show);
    else {
      if (show) settings.off.delete(id); else settings.off.add(id);
      await layers.apply({ stage, settings }, settings.off);
    }
    return layers.isOn(id);
  },
  // C06: each layer's share of the step: its update's median and 95th percentile (ms) over `seconds` of world time
  profile(seconds = 10) {
    const times = {}, keep = new Map();
    for (const id of layers.ids) {
      const inst = layers.get(id);
      if (!inst?.update) continue;
      const f = inst.update;
      keep.set(inst, f);
      times[id] = [];
      inst.update = (dt, t) => { const t0 = performance.now(); f.call(inst, dt, t); times[id].push(performance.now() - t0); };
    }
    try { world.advance(seconds); } finally { for (const [inst, f] of keep) inst.update = f; }
    const at = (l, q) => { const s = [...l].sort((a, b) => a - b); return +(s[Math.min(s.length - 1, Math.floor(q * s.length))] ?? 0).toFixed(2); };
    return Object.fromEntries(Object.entries(times).map(([id, l]) => [id, { median: at(l, 0.5), p95: at(l, 0.95) }]));
  },
  // C06: what the hover card says about the screen point (clientX, clientY), and shows it there
  inspect: (x, y) => panel?.show(x, y) ?? null,
  switches: () => panel?.switches() ?? [],
  // C06: the task levers, as the address sets them (?people=, ?traffic=): how many people and vehicles round the focus
  levers(/** @type {{ people?: number, traffic?: number }} */ { people, traffic } = {}) {
    if (people != null) stage.setPeople(people);
    if (traffic != null) stage.setTraffic(traffic);
    return { people: stage.state.people, traffic: stage.state.traffic };
  },
  settle: async () => {
    // C06: on the manual clock (a task, a replay) no frame updates the layers, so while it waits it updates the
    // layers that only stream and draw (tiles, the walk networks, the street things), never the moving life or
    //the signals, whose state only advance moves (the same seed and moves, the same pictures)
    const pump = MANUAL_CLOCK ? setInterval(() => { for (const id of STREAMING) layers.get(id)?.update?.(0, 0); }, 40) : null;
    try {
      for (let i = 0; i < 3; i++) {
        await Promise.all(["ground", "far", "roadnet", "crowd", "signs"].map(id => layers.get(id)?.actions?.settle?.()));
        await new Promise(r => requestAnimationFrame(() => r(null)));
      }
    } finally {
      if (pump) clearInterval(pump);
    }
  },
});
// C06: a picture's draw order never hangs on the order the tiles came in (a replay draws byte for byte the same):
// before each picture, every group's children in the order of their names (each tile's mesh names its tile)
const shoot = world.picture;
world.picture = quality => {
  // (names are unique among a group's children: a tile's mesh names its section and tile, a layer's its kind)
  stage.scene.traverse(o => { if (o.children.length > 1) o.children.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0)); });
  layers.get("car")?.actions?.repose?.(); // (C07: the driver's car on the ground as it has loaded, and its camera)
  // (C11: the viewer's Media switch never changes a picture: the car's screen and the dashcam's mirrors drawn in it)
  const putBack = layers.get("car")?.actions?.mediaForPicture?.();
  try { return shoot(quality); } finally { putBack?.(); }
};
world.ready = true;
