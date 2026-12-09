// Camera modes: Overview (the orbit around the island), Follow (third person, behind and a
// little above the caller) and First person (at the caller's eyes).
//
// Follow keeps the user's own orbit: the camera and its target move together with him, smoothly
// damped, so dragging still turns the view around him. While he walks and the user leaves the
// view alone, it swings back behind him.
//
// First person stands the camera at his eye height (1.65 m over his feet), facing his heading.
// Drag looks around game style (yaw and pitch, pitch clamped to 80 degrees; drag right turns
// right, ticket W12), relative to the way he faces,
// so a replay that turns him turns the view too; while he walks and nobody drags, the look eases
// back to straight ahead. Pinch narrows or widens the view between 40 and 75 degrees. His model
// is hidden while the camera is at his eyes, and the near plane comes in so people a step away
// are not cut off. OrbitControls is switched off there; nothing locks the pointer.
//
//Indoors (ticket W10): while he is in a lobby or a lift car (the domains layer's roomAt),
// Follow comes in to about 3 m and keeps the camera inside the room, off the walls and under
// the ceiling; back outside it eases out to the distance it had. First person is unchanged.
//
// Ticket W11: indoors, as outdoors, the view does not swing round while the keys steer him (keys
// walk relative to the view, so a swinging view would turn him). In First person the eye never
// stands in a wall or a shut door: it keeps clear of anything not walkable on the walkable map.
// The camera never goes below the sea (sea level from the shore data plus 0.4 m) or into the
// ground under it (the walkable map's height there plus 0.3 m), in every mode.
//
// Input (drag, wheel, pinch, trackpad, the captured game mouse of ticket W13) lives in
// src/core/navigation.js. The subject comes from
//the caller layer (actions.subject); with the caller off, Follow and First person are refused
// and an active one falls back to Overview. stage.state.cameraMode reports the mode.
import * as THREE from "three";
import { MOUSE, TOUCH } from "three";
import { createNavigation } from "./navigation.js";
import { HEAD_WOBBLE, readSettings } from "./settings.js";

export const CAMERA_MODES = ["overview", "follow", "first"];
const AIM_UP = 1.45;      // look at his upper chest
const BACK = 4.6;         // metres behind him
const ABOVE = 1.5;        // and above the point the camera aims at
const FOLLOW_LIMITS = { min: 2.2, max: 90 };
const SWING_AFTER = 1.6;  // seconds after the user lets go before the view swings behind him
const EYE = 1.65;         // eye height over his feet
const LOOK_AHEAD = 10;    // the orbit target sits this far ahead of the eye in First person
const FIRST_FOV = { start: 55, min: 40, max: 75 };
const PITCH_LIMIT = 80 * Math.PI / 180;
const NEAR = { overview: 2, follow: 0.6, first: 0.15 }; // First person: the frustum's near corners stay inside his 0.3 m body
const FLOOR = { sea: 0.4, ground: 0.3, above: 2 }; // over the sea level, over the ground, a floor this far above is a ceiling
const EYE_CLEAR = 0.2;    // the eye keeps this far from anything not walkable (walls, shut doors)
const NONE = /** @type {any} */ (-1); // an OrbitControls button that does nothing
const INDOOR = { back: 3.2, wall: 0.35, ceiling: 0.35, floor: 0.4, min: 0.8, roomy: 2.2 }; // Follow in a room

// `roles` names the OSM layers the cameras follow and keep clear of.
//the glasses' head wobble at world time t (s) and ground covered d (m), walking 0..1: [sideways m, up m,
// yaw rad, pitch rad]. A pure function of the world's own clock and of where he has walked, so the 1 fps agent frames
// and the 24 fps video of the same moment show the same wobble, and a replay of the same seed the same one.
export function headWobble(t, d, walking, w = HEAD_WOBBLE) {
  //the sway only while he walks: standing, the head is still, so the
  // 1 fps agent frames of a user looking at an intersection no longer jump by a degree from one picture to the next
  const k = w.scale * Math.max(0, Math.min(1, walking)), TAU = 2 * Math.PI;
  const lat = k * w.lateralM * Math.sin(TAU * t / w.lateralPeriodS);
  const yaw = k * w.yawDeg * Math.PI / 180 * Math.sin(TAU * t / w.yawPeriodS);
  const pitch = k * w.horizonDeg * Math.PI / 180 * Math.sin(TAU * t / w.horizonPeriodS + w.horizonPhaseRad);
  // the step bob: lowest as a foot lands, highest as the body passes over it, once a step
  const up = walking * (w.bobCm / 100) * 0.5 * (1 - Math.cos(TAU * d / w.stepM)) - walking * (w.bobCm / 100) * 0.5;
  return [lat, up, yaw, pitch];
}

export function createCameraModes(stage, layers, roles) {
  const { camera, controls, scene } = stage;
  const keep = { min: controls.minDistance, max: controls.maxDistance, fov: camera.fov,
    minPolar: controls.minPolarAngle, maxPolar: controls.maxPolarAngle };
  // fly progress is advanced by the render loop's own dt, so it can never stall or drift from it
  const fly = { p: 1, t: 0, duration: 1.3, from: null, to: null };
  let mode = "overview", lastTouch = -1e9, clock = 0;
  //the head wobble: on or off (config/world.yaml, ?wobble=0), the world clock, the ground he has covered
  const wob = { on: typeof location !== "undefined" ? readSettings().wobble : !!HEAD_WOBBLE.on, t: 0, d: 0, walking: 0, last: /** @type {any} */ (null), now: [0, 0, 0, 0] };
  // First person: look offset from his heading, pitch, and the field of view it eases to
  const look = { yaw: 0, pitch: -0.04, fov: FIRST_FOV.start };
  let hiddenModel = null;
  const listeners = new Set();
  let outdoorDist = null; // Follow's distance before he went indoors
  // the sea level for the camera floor: the world layer's shore data, or the file itself
  let seaLevel = NaN;
  fetch("/data/shore.json").then(r => (r.ok ? r.json() : null)).then(d => { if (Number.isFinite(d?.seaLevel) && Number.isNaN(seaLevel)) seaLevel = d.seaLevel; }).catch(() => {});
  const navOf = () => (layers.isOn(roles.nav) ? layers.get(roles.nav)?.actions : null);

  controls.addEventListener("start", () => { lastTouch = clock; });
  controls.addEventListener("end", () => { lastTouch = clock; });

  const subject = () => (layers.isOn(roles.walker) ? layers.get(roles.walker)?.actions?.subject?.() : null) || null;

  const aimOf = s => new THREE.Vector3(s.position.x, s.position.y + AIM_UP, s.position.z);
  function behind(s) {
    // yaw is a compass angle: forward is (sin yaw, -cos yaw) in x, z
    const fx = Math.sin(s.yaw), fz = -Math.cos(s.yaw);
    return aimOf(s).add(new THREE.Vector3(-fx * BACK, ABOVE, -fz * BACK));
  }
  // his eyes, kept clear of walls and shut doors (the nearest clear spot within half a metre)
  function eyeOf(s) {
    const e = new THREE.Vector3(s.position.x, s.position.y + EYE, s.position.z);
    const nav = navOf();
    if (nav?.free && !nav.free(e.x, e.z, EYE_CLEAR)) {
      const ok = nav.nearestWalkable?.(e.x, e.z, EYE_CLEAR);
      if (ok && Math.hypot(ok.x - e.x, ok.z - e.z) < 0.5) e.set(ok.x, e.y, ok.z);
    }
    return e;
  }
  function lookDir(s, out = new THREE.Vector3()) {
    const yaw = s.yaw + look.yaw, cp = Math.cos(look.pitch);
    return out.set(Math.sin(yaw) * cp, Math.sin(look.pitch), -Math.cos(yaw) * cp);
  }
  const eyeView = s => {
    const e = eyeOf(s);
    if (!wob.on) return { pos: e, target: lookDir(s).multiplyScalar(LOOK_AHEAD).add(e), fov: look.fov };
    //the head wobble: sideways along his right, up and down, a small turn and nod of the view
    const [lat, up, dyaw, dpitch] = wob.now;
    e.x += Math.cos(s.yaw) * lat; e.z += Math.sin(s.yaw) * lat; e.y += up;
    const yaw = s.yaw + look.yaw + dyaw, pitch = look.pitch + dpitch, cp = Math.cos(pitch);
    const dir = new THREE.Vector3(Math.sin(yaw) * cp, Math.sin(pitch), -Math.cos(yaw) * cp);
    return { pos: e, target: dir.multiplyScalar(LOOK_AHEAD).add(e), fov: look.fov };
  };

  const inOutCubic = x => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
  function flyTo(to, duration = 1300) {
    fly.from = { pos: camera.position.clone(), target: controls.target.clone(), fov: camera.fov };
    fly.to = to;
    fly.t = 0; fly.duration = duration / 1000; fly.p = 0;
  }

  // hide his model while the camera is at his eyes (found by name, so the caller layer needs no hook)
  function hideModel(hide) {
    if (hide && !hiddenModel) {
      hiddenModel = scene.getObjectByName("caller") || null;
      if (hiddenModel) hiddenModel.visible = false;
    } else if (!hide && hiddenModel) {
      hiddenModel.visible = true;
      hiddenModel = null;
    }
    stage.state.subjectHidden = !!hiddenModel;
  }

  // what the mouse and touch do in each mode; navigation.js handles the rest
  function configure(m) {
    controls.enabled = m !== "first" && !stage.state.captured; // a captured mouse looks round itself (W13)
    controls.enablePan = false;
    controls.enableZoom = false;
    if (m === "overview") {
      controls.mouseButtons = { LEFT: NONE, MIDDLE: MOUSE.ROTATE, RIGHT: MOUSE.ROTATE };
      controls.touches = { ONE: NONE, TWO: TOUCH.DOLLY_ROTATE };
    } else {
      controls.mouseButtons = { LEFT: MOUSE.ROTATE, MIDDLE: MOUSE.ROTATE, RIGHT: MOUSE.ROTATE };
      controls.touches = { ONE: TOUCH.ROTATE, TWO: TOUCH.DOLLY_ROTATE };
    }
    const lim = m === "follow" ? FOLLOW_LIMITS : m === "first" ? { min: 0, max: Infinity } : { min: keep.min, max: keep.max };
    controls.minDistance = lim.min;
    controls.maxDistance = lim.max;
    controls.minPolarAngle = m === "first" ? 0 : keep.minPolar;
    controls.maxPolarAngle = m === "first" ? Math.PI : keep.maxPolar;
    camera.near = NEAR[m];
    camera.updateProjectionMatrix();
  }

  function set(next) {
    if (!CAMERA_MODES.includes(next)) next = "overview";
    if (next !== "overview" && !subject()) next = "overview";
    if (next === mode) return mode;
    if (next === "overview") nav?.release(); // W13: the map wants the pointer back
    mode = next;
    stage.state.cameraMode = mode;
    stage.state.cameraView = mode;
    configure(mode);
    if (mode !== "first") hideModel(false);
    outdoorDist = null;
    const s = subject();
    if (mode === "follow") {
      flyTo(() => ({ pos: behind(s), target: aimOf(s), fov: keep.fov }));
    } else if (mode === "first") {
      look.yaw = 0; look.pitch = -0.04; look.fov = FIRST_FOV.start;
      flyTo(() => eyeView(s), 1200);
    } else {
      const p = stage.preset("overview");
      flyTo(() => ({ pos: new THREE.Vector3().fromArray(p.pos), target: new THREE.Vector3().fromArray(p.target), fov: keep.fov }), 1500);
    }
    for (const fn of listeners) fn(mode);
    return mode;
  }

  const api = {
    get mode() { return mode; },
    get flying() { return fly.p < 1; },
    cancelFly() { fly.p = 1; fly.to = null; },
    touched() { lastTouch = clock; },
    // First person: drag by (dx, dy) pixels, game style (ticket W12): drag right turns right,
    // drag up looks up, as a head turns
    look(dx, dy, height) {
      const k = 2 * Math.tan(camera.fov * Math.PI / 360) / height;
      look.yaw += dx * k;
      look.yaw = Math.atan2(Math.sin(look.yaw), Math.cos(look.yaw));
      look.pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, look.pitch - dy * k));
    },
    // First person: turn the look by rad radians (right positive), for the Q and E keys
    turnLook(rad) { look.yaw = Math.atan2(Math.sin(look.yaw + rad), Math.cos(look.yaw + rad)); },
    // First person, the captured mouse (W13): turn right by `right` and up by `up` radians
    lookBy(right, up) {
      look.yaw = Math.atan2(Math.sin(look.yaw + right), Math.cos(look.yaw + right));
      look.pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, look.pitch + up));
    },
    zoomFov(amount) { look.fov = Math.max(FIRST_FOV.min, Math.min(FIRST_FOV.max, look.fov * Math.exp(-amount))); },
  };
  const nav = createNavigation(stage, api);
  configure(mode);
  stage.state.subjectHidden = false;

  function update(dt, t) {
    step(dt, t);
    floor();
  }

  // never below the sea, never into the ground under the camera
  function floor() {
    if (Number.isNaN(seaLevel)) {
      const sh = layers.isOn("world") ? layers.get("world")?.actions?.shore?.() : null;
      if (Number.isFinite(sh?.seaLevel)) seaLevel = sh.seaLevel;
    }
    const p = camera.position;
    let low = Number.isFinite(seaLevel) ? seaLevel + FLOOR.sea : -Infinity;
    const g = navOf()?.height?.(p.x, p.z);
    if (Number.isFinite(g) && g < p.y + FLOOR.above) low = Math.max(low, g + FLOOR.ground);
    if (p.y < low) p.y = low;
  }

  function step(dt, t) {
    clock += dt;
    //the wobble's clock and the ground he covers, every frame whatever the view (so a switch to First
    // person finds the same wobble a replay would)
    wob.t = Number.isFinite(t) ? t : wob.t + dt;
    const ws = subject();
    if (ws?.position) {
      const p = ws.position;
      const moved = wob.last ? Math.hypot(p.x - wob.last.x, p.z - wob.last.z) : 0;
      if (moved < 3) wob.d += moved;
      wob.walking += ((dt > 0 && moved / dt > 0.3 ? 1 : 0) - wob.walking) * Math.min(1, dt * 5);
      wob.last = { x: p.x, z: p.z };
    }
    wob.now = headWobble(wob.t, wob.d, wob.walking);
    stage.state.headWobble = wob.on ? { on: true, sidewaysM: +wob.now[0].toFixed(4), upM: +wob.now[1].toFixed(4),
      yawDeg: +(wob.now[2] * 180 / Math.PI).toFixed(3), pitchDeg: +(wob.now[3] * 180 / Math.PI).toFixed(3),
      walking: +wob.walking.toFixed(2), t: +wob.t.toFixed(3) } : { on: false };
    let s = null;
    if (mode !== "overview") {
      s = subject();
      if (!s) { set("overview"); return; }
    }
    nav.update(dt);
    if (fly.p < 1 && fly.to) {
      fly.t += dt;
      fly.p = Math.min(1, inOutCubic(fly.t / fly.duration));
      const to = fly.to();
      camera.position.lerpVectors(fly.from.pos, to.pos, fly.p);
      controls.target.lerpVectors(fly.from.target, to.target, fly.p);
      if (camera.fov !== to.fov) { camera.fov = fly.from.fov + (to.fov - fly.from.fov) * fly.p; camera.updateProjectionMatrix(); }
      if (mode === "first") { camera.lookAt(controls.target); hideModel(camera.position.distanceTo(to.pos) < 1.2); }
      if (mode === "follow") indoors(0); // flying in to Follow indoors: never through a wall
      return;
    }
    if (mode === "first") {
      // while he walks and nobody looks around, ease the view back to straight ahead
      if (s.moving && clock - lastTouch > SWING_AFTER) look.yaw *= Math.exp(-dt * 1.6);
      if (Math.abs(camera.fov - look.fov) > 0.01) {
        camera.fov += (look.fov - camera.fov) * (1 - Math.exp(-dt * 12));
        camera.updateProjectionMatrix();
      }
      const v = eyeView(s);
      camera.position.copy(v.pos);
      controls.target.copy(v.target);
      camera.lookAt(v.target);
      hideModel(true);
      return;
    }
    if (mode !== "follow") return;
    // carry the camera along with him: move target and camera by the same damped step
    const aim = aimOf(s);
    const step = aim.sub(controls.target).multiplyScalar(1 - Math.exp(-dt * 6));
    controls.target.add(step);
    camera.position.add(step);
    // while he walks and nobody is dragging, swing round behind him (not while the keys steer
    // him: they walk relative to the view, so a swinging view would turn him in circles)
    if (s.moving && !s.steered && clock - lastTouch > SWING_AFTER) {
      const off = camera.position.clone().sub(controls.target);
      const want = Math.atan2(-Math.sin(s.yaw), Math.cos(s.yaw)); // azimuth of "behind" (x, z)
      const now = Math.atan2(off.x, off.z);
      let d = want - now;
      d = Math.atan2(Math.sin(d), Math.cos(d));
      const turn = d * (1 - Math.exp(-dt * 1.6));
      const flat = Math.hypot(off.x, off.z);
      const a = now + turn;
      camera.position.set(controls.target.x + Math.sin(a) * flat, camera.position.y, controls.target.z + Math.cos(a) * flat);
    }
    indoors(dt);
  }

  // Follow in a room: come in close and stay inside its box; outside again, ease back out
  function indoors(dt) {
    const t = controls.target;
    const room = layers.get("domains")?.actions?.roomAt?.(t.x, t.y, t.z) || null;
    const off = camera.position.clone().sub(t);
    let len = off.length();
    if (room) {
      if (outdoorDist === null) outdoorDist = len;
      controls.minDistance = INDOOR.min;
      len += (INDOOR.back - len) * (1 - Math.exp(-dt * 5)); // about 3 m back, walls permitting
      off.setLength(len);
      // how far along an offset the camera may go before a wall, the floor or the ceiling
      const reach = o => {
        let k = 1;
        for (const [d, p, lo, hi] of [[o.x, t.x, room.x0 + INDOOR.wall, room.x1 - INDOOR.wall],
          [o.y, t.y, room.y0 + INDOOR.floor, room.y1 - INDOOR.ceiling], [o.z, t.z, room.z0 + INDOOR.wall, room.z1 - INDOOR.wall]]) {
          if (d > 1e-6) k = Math.min(k, (hi - p) / d);
          else if (d < -1e-6) k = Math.min(k, (lo - p) / d);
        }
        return Math.max(0, k);
      };
      // pressed up against a wall: swing round to the side of him with the most room (not while
      // the keys steer him: they walk relative to the view, W11)
      if (len * reach(off) < INDOOR.roomy && !subject()?.steered) {
        const now = Math.atan2(off.x, off.z), flat = Math.hypot(off.x, off.z);
        let best = now, most = len * reach(off);
        for (let i = 1; i < 12; i++) {
          const a = now + i * Math.PI / 6, o = new THREE.Vector3(Math.sin(a) * flat, off.y, Math.cos(a) * flat);
          const r = len * reach(o) - 0.05 * Math.min(i, 12 - i); // the nearest turn wins a tie
          if (r > most) { most = r; best = a; }
        }
        let d = Math.atan2(Math.sin(best - now), Math.cos(best - now));
        d *= dt > 0 ? 1 - Math.exp(-dt * 4) : 1;
        off.set(Math.sin(now + d) * flat, off.y, Math.cos(now + d) * flat);
      }
      camera.position.copy(t).addScaledVector(off, reach(off));
    } else if (outdoorDist !== null) {
      controls.minDistance = FOLLOW_LIMITS.min;
      len += (outdoorDist - len) * (1 - Math.exp(-dt * 2.5));
      camera.position.copy(t).addScaledVector(off.normalize(), len);
      if (Math.abs(outdoorDist - len) < 0.05) outdoorDist = null;
    }
  }

  return {
    get mode() { return mode; },
    set,
    update,
    //(the call runtime) the walker's own eyes whatever the view: where First person would put the camera
    // now (his eye, the head wobble, the look), as {pos, target, fov}, or null with no walker. The crowd decides who
    // comes and goes from these eyes when the page runs with ?simeye=1, so a Follow replay of a call has the same crowd
    // as the First person call 
    simEye() {
      const s = subject();
      return s ? eyeView(s) : null;
    },
    canFollow: () => !!subject(),
    floor,
    // First person: hand the look's offset from his heading to the walker (his heading takes
    // it, so the view stays put) and return it in radians; 0 in other modes or mid-flight
    takeLook() {
      if (mode !== "first" || fly.p < 1) return 0;
      const y = look.yaw;
      look.yaw = 0;
      return y;
    },
    // ticket W12: after he was put somewhere new (the info card's Go inside), show him there:
    // Overview switches to Follow, Follow flies in behind him, First person is at his eyes anyway
    reframe() {
      const s = subject();
      if (!s) return mode;
      if (mode === "overview") return set("follow");
      if (mode === "follow") { outdoorDist = null; flyTo(() => ({ pos: behind(s), target: aimOf(s), fov: keep.fov }), 900); }
      else look.yaw = 0;
      return mode;
    },
    // the compass yaw (radians) the camera looks along, for First person walking controls
    viewYaw() {
      const d = camera.getWorldDirection(new THREE.Vector3());
      return Math.atan2(d.x, -d.z);
    },
    // true when the last press on the scene was a drag, so a click handler can ignore it
    wasDrag: nav.wasDrag,
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}
