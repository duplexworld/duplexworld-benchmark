// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/stage.js; adapted: a camera far plane for a region, depth precision kept by a moving near plane.
// The renderer, scene, cameras and the frame-capped loop.
//
// Clicks on the scene (ticket W11: one click, one meaning): every click that is not the end of
// a drag goes to the handlers layers register with stage.clicks.on(rank, fn), lowest rank
// first, until one of them takes it (returns true). The info card closes first (rank 0), then a
// building opens its card (10), then the ground walks the caller (20), so a click never both
// opens a card and walks him. With the mouse captured (ticket W13) a click acts at the crosshair
// in the middle of the view.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { QUALITY, PEOPLE, TRAFFIC, LOOK, clampTo } from "./settings.js";
import { upgraded } from "./upgrades.js";
import { DRAW_ON_PICTURE, MANUAL_CLOCK } from "./replayable.js";

export function createStage(host, settings) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: settings.test, powerPreference: "high-performance" });
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  host.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, 1, 2, 160000); // California World: the whole bay in view from high up
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.maxPolarAngle = Math.PI * 0.62;
  controls.minDistance = 8; // close enough to see a person on the pavement
  controls.maxDistance = 60000;

  const state = { fps: settings.fps, quality: settings.quality,
    people: clampTo(PEOPLE, settings.people), traffic: clampTo(TRAFFIC, settings.traffic),
    cameraMode: "overview", cameraView: "overview", measuredFps: 0, subjectHidden: false,
    // ticket W13: the mouse in Follow and First person (src/core/navigation.js reads these)
    mouse: settings.mouse === "drag" ? "drag" : "game", look: clampTo(LOOK, settings.look), invert: !!settings.invert,
    captured: false };

  function resize() {
    //(?upgrade=sharp, after NYC World's ?ss=2: draw at twice the page's pixels; test mode's picture scales
    // it back down, so a picture keeps its size and its edges come out smooth)
    const dpr = upgraded("sharp") ? 2 : Math.min(window.devicePixelRatio || 1, QUALITY[state.quality].pixelRatioCap);
    renderer.setPixelRatio(dpr);
    renderer.setSize(host.clientWidth, host.clientHeight, false);
    camera.aspect = host.clientWidth / Math.max(1, host.clientHeight);
    camera.updateProjectionMatrix();
  }
  window.addEventListener("resize", resize);
  resize();

  // Frame cap: draw only when a full frame interval has passed, so 30 fps really costs half.
  const listeners = [];
  let last = performance.now(), lastDraw = last, frames = 0, fpsWindow = last;
  renderer.setAnimationLoop(now => {
    const interval = 1000 / state.fps;
    if (now - lastDraw < interval - 2) return;
    // (a sidecar page, ?draw=pictures, draws only when a picture is asked; replayable.js DRAW_ON_PICTURE)
    if (DRAW_ON_PICTURE) return;
    const dt = Math.min(0.1, (now - last) / 1000);
    last = now; lastDraw = now;
    // C06: on the manual clock the drawing loop never moves the camera (each update of the orbit controls goes round
    //spherical coordinates and back, and how many frames the browser drew is wall time): ticks, view and
    //picture move it, so a replay's camera is the same to the last bit
    if (!MANUAL_CLOCK) controls.update();
    //a manual clock (NYC World replays): only advance moves the world; the loop just draws
    if (!MANUAL_CLOCK) for (const fn of listeners) fn(dt, now / 1000);
    renderer.render(scene, camera);
    frames++;
    if (now - fpsWindow >= 1000) { state.measuredFps = Math.round(frames * 1000 / (now - fpsWindow)); frames = 0; fpsWindow = now; }
  });

  // Named camera views used by review captures; distances scale with the island.
  const PRESETS = {
    overview: { pos: [-1500, 900, 1900], target: [0, -60, 0] },
    west: { pos: [-2050, 240, 560], target: [-520, 0, 20] }, // the west shore, NYPL and the sea horizon
    east: { pos: [1720, 70, 660], target: [1090, 4, 230] }, // the east pier and the lighthouse point
    top: { pos: [0, 2600, 40], target: [0, 0, 0] },
    street: { pos: [-520, 140, 420], target: [-250, 20, -60] },
  };
  function setCamera(name) {
    const p = PRESETS[name] || PRESETS.overview;
    camera.position.fromArray(p.pos); controls.target.fromArray(p.target); controls.update();
    state.cameraView = PRESETS[name] ? name : "overview";
  }
  // place the camera on a circle around the island, for turntable clips
  function orbit(deg, radius = 2700, height = 900) {
    const a = deg * Math.PI / 180;
    camera.position.set(Math.sin(a) * radius, height, Math.cos(a) * radius);
    controls.target.set(0, -80, 0); controls.update();
    state.cameraView = `orbit ${deg}`;
  }
  // Frame cost as real throughput: lift the frame cap, count frames drawn in `seconds`, then
  // restore the cap. Meaningful only when the browser runs with vsync and its frame-rate
  // limit off (the review tool launches it that way); it reports ms per frame.
  async function benchmark(seconds = 2) {
    const keep = state.fps;
    state.fps = 100000;
    let frames = 0;
    const count = () => { frames++; };
    listeners.push(count);
    await new Promise(r => setTimeout(r, 300));
    frames = 0;
    const t0 = performance.now();
    await new Promise(r => setTimeout(r, seconds * 1000));
    const elapsed = performance.now() - t0;
    listeners.splice(listeners.indexOf(count), 1);
    state.fps = keep;
    return { fps: Math.round(frames * 1000 / elapsed), msPerFrame: elapsed / Math.max(1, frames) };
  }

  setCamera("overview");
  let simTime = MANUAL_CLOCK ? 0 : performance.now() / 1000;

  /** @type {{ rank: number, fn: (e: MouseEvent) => boolean | void }[]} */
  const clickHandlers = [];
  renderer.domElement.addEventListener("click", (/** @type {MouseEvent} */ e) => {
    if (e.button !== 0 || api.cameras?.wasDrag?.()) return; // the end of a drag is never a click
    // W13: with the mouse captured the pointer is the crosshair, in the middle of the view
    if (document.pointerLockElement === renderer.domElement) {
      const r = renderer.domElement.getBoundingClientRect();
      e = new MouseEvent("click", { button: 0, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 });
    }
    for (const h of clickHandlers) if (h.fn(e)) return;
  });

  const api = {
    /** @type {null | (() => (import('three').Vector3 | null))} where sound is heard from, when not the camera */
    listener: null,
    THREE, renderer, scene, camera, controls, state, presets: Object.keys(PRESETS),
    setCamera, orbit, benchmark,
    preset: name => PRESETS[name] || PRESETS.overview, // { pos, target } of a named view
    // N10: the real Midtown frames its own views (the island's do not fit it)
    setPreset(name, view) { PRESETS[name] = view; },
    cameraInfo: () => (camera.updateMatrixWorld(), { mode: state.cameraMode, view: state.cameraView, // W13: true even between drawn frames
      position: camera.position.toArray().map(v => Math.round(v)), target: controls.target.toArray().map(v => Math.round(v)),
      // to the centimetre: where the camera is, how far from its target, where it looks, its view angle
      eye: camera.position.toArray().map(v => +v.toFixed(2)), distance: +camera.position.distanceTo(controls.target).toFixed(3),
      direction: camera.getWorldDirection(new THREE.Vector3()).toArray().map(v => +v.toFixed(4)),
      fov: +camera.fov.toFixed(2), subjectHidden: !!state.subjectHidden }),
    renderInfo: () => ({ calls: renderer.info.render.calls, triangles: renderer.info.render.triangles,
      geometries: renderer.info.memory.geometries, textures: renderer.info.memory.textures }),
    onFrame: fn => listeners.push(fn),
    // test mode: run one frame's updates with a fixed dt and no drawing (simulated time)
    tick(dt) { simTime += dt; for (const fn of listeners) fn(dt, simTime); },
    setFps(fps) { state.fps = fps === 60 ? 60 : 30; },
    setQuality(q) { state.quality = QUALITY[q] ? q : "moderate"; resize(); },
    // how busy the streets are: the life and traffic layers read these every frame
    setPeople(n) { state.people = clampTo(PEOPLE, n); },
    setTraffic(n) { state.traffic = clampTo(TRAFFIC, n); },
    // W13: the mouse in Follow and First person: "game" (captured) or "drag", look speed, invert
    setMouse(m) { state.mouse = m === "drag" ? "drag" : "game"; if (state.mouse === "drag" && document.pointerLockElement) document.exitPointerLock(); },
    setLook(n) { state.look = clampTo(LOOK, n); },
    setInvert(on) { state.invert = !!on; },
    drawSize: () => renderer.getDrawingBufferSize(new THREE.Vector2()),
    /** @type {any} the camera modes (src/core/cameras.js), set once they exist */
    cameras: null,
    clicks: {
      // fn(e) returns true when it took the click; returns a function that removes it again
      on(rank, fn) {
        const h = { rank, fn };
        clickHandlers.push(h);
        clickHandlers.sort((a, b) => a.rank - b.rank);
        return () => { const i = clickHandlers.indexOf(h); if (i >= 0) clickHandlers.splice(i, 1); };
      },
    },
  };
  return api;
}
