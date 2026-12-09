// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/navigation.js, with R and F from commit
// 7b443fa (tag N12-tilt-keys); adapted: no island to stay over, the pan plane at the ground under the view.
// Mouse, trackpad and touch input for the three camera modes (src/core/cameras.js owns the modes).
//
//Overview left drag or one finger grabs the ground and pans (the point under the cursor
//stays under it), with a little glide after a quick flick; a two-finger trackpad
//swipe slides the map with the fingers, as in Apple Maps (ticket W12); right or
//middle drag, two fingers on a touch screen or Option (Alt) with a two-finger
//swipe turn and tilt; pinch and wheel zoom toward the point under the cursor,
//eased over a few frames. WASD or the arrows slide the map (Shift faster).
//Follow drag or a two-finger swipe orbits round the caller, pinch and wheel zoom.
//First person drag or a two-finger swipe looks around game style (drag right turns right,
//ticket W12), no pointer lock; pinch and wheel narrow or widen the field of view.
//Every mode Q and E turn the view, + and - zoom (ticket W12). R and F roll the view along
//an arc over the point it looks at, like a rainbow (ticket N12): held from a
//side view, R climbs to straight overhead, goes over the top and comes down on
//the far side looking back, the world kept upright; F rolls back the other way.
//Any other move of the view starts the arc afresh, so R always climbs first. In
//First person (and California's Fly) R and F look up and down.
//
// Ticket W13, game mouse (the default; "drag" in the settings keeps the drags above): in Follow
// and First person a click on the scene captures the mouse, as COD or PUBG do. Then moving the
// mouse, or one finger on a trackpad, turns the view: right turns right, up looks up (the look
// speed and invert setting apply); a two-finger scroll or pinch zooms; a click acts at the
// crosshair in the middle (src/core/stage.js); Esc, or going back to Overview, frees the mouse.
//
// A swipe turns the same way a drag does (ticket W12; before, it turned the opposite way). With
// macOS natural scrolling the wheel's deltaX and deltaY point against the fingers, so moving
// the view by them, as a page scrolls, moves the world with the fingers.
//
// A MacBook trackpad pinch arrives as a wheel event with ctrlKey set (Safari sends gesture
// events instead); it has its own rate, so a pinch is quick but each event stays small. Before
// this, OrbitControls zoomed exp(0.000513) per unit of deltaY divided by the pixel ratio, so a
// Retina pinch crawled. A wheel stream is classed once when it starts: a mouse wheel (line
// mode, a macOS notch of 4.000244 px or a big step) zooms, a two-finger swipe (sideways or
// small steps) turns the view.
//
// A pinch zooms the world wherever the pointer is, over the panels and the menus too (ticket
// W11): ctrl+wheel and Safari's gesture events are taken on the window, not passively, so the
// browser never zooms the page instead. A plain wheel or two-finger scroll over a panel still
// scrolls the panel; over the scene it moves the view.
import * as THREE from "three";
import { pointerRay, distanceToLevel } from "./ray.js";
import { createRoamInput } from "../nav/roam-input.js";

const PINCH_RATE = 0.006;    // log of the distance per unit of ctrl+wheel deltaY (about 12x the old rate)
const WHEEL_RATE = 0.0016;   // per pixel of mouse wheel deltaY: a 100 px notch zooms about 15 percent (3x)
const GESTURE_RATE = 0.8;    // Safari pinch: share of the finger spread applied to the distance
const FOV_SHARE = 0.5;       // in First person a pinch changes the field of view at half that rate
const MAX_PINCH = 40;        // one event's deltaY is capped, so a burst never jumps
const MAX_WHEEL = 240;
const ZOOM_EASE = 14;        // per second: the zoom closes most of its gap in about 0.15 s
const TURN = 0.0045;         // radians per pixel of a two-finger swipe
const GLIDE = 4.5;           // per second: how fast a flick's glide dies away
const STREAM_GAP = 140;      // ms between wheel events that still belong to one gesture
const MAC_NOTCH = 4.000244140625;
const REACH = 1e9;           // California World: no island to stay over (NYC World's kept the target within 3600 m)
const CLICK_PX = 5;          // a press that moves less than this is a click, not a drag
const KEY_PAN = 0.7;         // Overview keys: share of the camera's distance slid per second (Shift 2.5x)
const KEY_TURN = 1.2;        // Q and E: radians per second
const KEY_ARC = 0.9;         // R and F: radians per second along the arc (side to overhead in under 2 s)
const APEX = 0.02;           // radians from straight overhead where the arc goes over the top
const KEY_ZOOM = 1.1;        // + and -: log of the distance per second
const LOOK_RATE = 0.0024;    // W13: radians per pixel of captured mouse movement at 100 percent
const SCROLL_ZOOM = 0.004;   // W13: log of the distance per pixel of two-finger scroll while captured
const SETTLE_MS = 120;       // W13: movement this soon after the capture is ignored (Chrome sends a jump)
const SPIKE_PX = 250;        // W13: one movement event bigger than this is a glitch, not a hand

/**
 * @param {any} stage
 * @param {{ mode: string, flying: boolean, cancelFly(): void, touched(): void,
 *   look(dx: number, dy: number, height: number): void, zoomFov(amount: number): void,
 *   turnLook(rad: number): void, lookBy(right: number, up: number): void }} cams
 */
export function createNavigation(stage, cams) {
  // California World: the free camera (Fly) looks round with the mouse as First person does
  const looksAround = () => cams.mode === "first" || cams.mode === "fly";
  const { camera, controls, renderer } = stage;
  const canvas = renderer.domElement;
  const ray = new THREE.Raycaster();
  const tmp = new THREE.Vector3(), tmp2 = new THREE.Vector3();
  const zoom = { want: /** @type {number | null} */ (null), pivot: new THREE.Vector3(), hasPivot: false };
  const glide = new THREE.Vector3();
  const pointers = new Map();
  /** @type {null | { kind: "pan" | "look", id: number, x: number, y: number, grab: THREE.Vector3, plane: number, samples: number[][] }} */
  let drag = null;
  let pinchGap = 0, stream = { type: "", at: -1e9 }, gestureScale = 1;
  let press = { x: 0, y: 0, moved: 0 };

  // where a screen point meets the horizontal plane at height y (null above the horizon or very far)
  function groundAt(clientX, clientY, y, out) {
    const r = pointerRay(camera, canvas, clientX, clientY, ray).ray;
    const t = distanceToLevel(r, y, camera.position.distanceTo(controls.target) * 6 + 400, 0.02);
    return Number.isNaN(t) ? null : out.copy(r.origin).addScaledVector(r.direction, t);
  }

  // move camera and target together, keeping the target over the island
  function shift(dx, dz) {
    const t = controls.target;
    let nx = t.x + dx, nz = t.z + dz;
    const r = Math.hypot(nx, nz);
    if (r > REACH) { nx *= REACH / r; nz *= REACH / r; }
    camera.position.x += nx - t.x; camera.position.z += nz - t.z;
    t.x = nx; t.z = nz;
  }

  // orbit round the target: the view turns right by `right` radians and looks up by `up`,
  // inside the controls' tilt limits
  const sph = new THREE.Spherical();
  function orbit(right, up) {
    const off = tmp.copy(camera.position).sub(controls.target);
    sph.setFromVector3(off);
    sph.theta -= right;
    sph.phi = Math.max(controls.minPolarAngle, Math.min(controls.maxPolarAngle, sph.phi + up));
    sph.makeSafe();
    camera.position.copy(controls.target).add(off.setFromSpherical(sph));
    camera.lookAt(controls.target);
  }
  // a swipe's (dx, dy) turns and tilts the same way a drag of the pointer the other way would
  // (OrbitControls)
  const turn = (dx, dy) => orbit(-dx * TURN, dy * TURN);

  // roll along the arc over the target by `rad` radians, R positive (ticket N12). Before the top
  // R lowers the polar angle (climbs); past it the azimuth is turned half round, so the camera
  // is on the far side looking back with the world upright, and R raises the angle (comes down).
  // `over` says which side of the top the arc is on; any other move of the view resets it.
  let over = false;
  const arcLeft = new THREE.Vector3(Infinity, 0, 0);
  function arc(rad) {
    const off = tmp.copy(camera.position).sub(controls.target);
    if (off.distanceTo(arcLeft) > off.length() * 1e-3) over = false;
    sph.setFromVector3(off);
    let phi = sph.phi + (over ? rad : -rad);
    if (phi < APEX) { sph.theta += Math.PI; over = !over; phi = 2 * APEX - phi; }
    sph.phi = Math.max(controls.minPolarAngle, APEX, Math.min(controls.maxPolarAngle, phi));
    camera.position.copy(controls.target).add(off.setFromSpherical(sph));
    camera.lookAt(controls.target);
    arcLeft.copy(off);
  }

  // slide the map as a page scrolls by (dx, dy) pixels: the ground that was (dx, dy) from the
  // middle of the view comes to the middle
  const mid = new THREE.Vector3(), off2 = new THREE.Vector3();
  function scrollBy(dx, dy) {
    const r = canvas.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    let plane = controls.target.y;
    if (!groundAt(cx, cy, plane, mid)) { plane = controls.target.y; if (!groundAt(cx, cy, plane, mid)) return; }
    if (!groundAt(cx + dx, cy + dy, plane, off2)) return;
    shift(off2.x - mid.x, off2.z - mid.z);
  }

  // amount > 0 zooms in; in Overview toward the ground point under (cx, cy)
  function zoomBy(amount, cx, cy) {
    cams.touched();
    if (looksAround()) { cams.zoomFov(amount * FOV_SHARE); return; }
    if (cams.flying) { if (cams.mode !== "overview") return; cams.cancelFly(); }
    glide.set(0, 0, 0);
    const dist = camera.position.distanceTo(controls.target);
    zoom.want = Math.max(controls.minDistance, Math.min(controls.maxDistance, (zoom.want ?? dist) * Math.exp(-amount)));
    zoom.hasPivot = cams.mode === "overview" && cx !== undefined && !!groundAt(cx, cy, controls.target.y, zoom.pivot);
  }

  function classify(e, dy) {
    const now = performance.now();
    if (now - stream.at > STREAM_GAP || stream.type === "pinch") {
      if (e.deltaMode !== 0) stream.type = "wheel";
      else if (e.deltaX !== 0 && !e.shiftKey) stream.type = "swipe";
      else if (!Number.isInteger(dy) && Math.abs(Math.abs(dy) / MAC_NOTCH - Math.round(Math.abs(dy) / MAC_NOTCH)) < 1e-6) stream.type = "wheel";
      else stream.type = Math.abs(dy) >= 50 ? "wheel" : "swipe";
    }
    stream.at = now;
    return stream.type;
  }

  // every wheel event on the page: a pinch (ctrl+wheel) zooms the world from anywhere; any other
  // wheel only over the scene, so the panels keep their own scrolling
  function onWheelAnywhere(e) {
    if (e.ctrlKey) { onWheel(e); return; }
    if (e.target === canvas) onWheel(e);
  }
  function onWheel(e) {
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 800 : 1;
    const dx = e.deltaX * unit, dy = e.deltaY * unit;
    // captured (W13): the fingers' movement already looks round, so any scroll zooms
    if (captured() && !e.ctrlKey) { zoomBy(-Math.max(-MAX_WHEEL, Math.min(MAX_WHEEL, dy)) * SCROLL_ZOOM); return; }
    if (e.ctrlKey) { stream.type = "pinch"; stream.at = performance.now(); zoomBy(-Math.max(-MAX_PINCH, Math.min(MAX_PINCH, dy)) * PINCH_RATE, e.clientX, e.clientY); return; }
    if (classify(e, e.deltaY) === "wheel") { zoomBy(-Math.max(-MAX_WHEEL, Math.min(MAX_WHEEL, dy)) * WHEEL_RATE, e.clientX, e.clientY); return; }
    // a two-finger swipe: in Overview slide the map (with Option, turn it), look around in First
    // person, orbit him in Follow; each as a drag the fingers' way would
    cams.touched();
    if (cams.flying) { if (cams.mode !== "overview") return; cams.cancelFly(); }
    if (looksAround()) cams.look(-dx, -dy, canvas.clientHeight || 1);
    else if (cams.mode === "overview" && !e.altKey) { glide.set(0, 0, 0); scrollBy(dx, dy); }
    else turn(dx, dy);
  }

  function onGesture(e) { // Safari's own pinch events
    e.preventDefault();
    if (e.type === "gesturestart") { gestureScale = e.scale || 1; return; }
    const s = e.scale || 1;
    zoomBy(Math.log(s / gestureScale) * GESTURE_RATE, e.clientX, e.clientY);
    gestureScale = s;
  }

  function pinchSpan() {
    const [a, b] = [...pointers.values()];
    return { gap: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  }

  // ---- ticket W13: the game mouse -------------------------------------------------------
  const captured = () => document.pointerLockElement === canvas;
  const gameMouse = () => stage.state.mouse !== "drag" && cams.mode !== "overview";
  function capture() {
    try { /** @type {any} */ (canvas.requestPointerLock()).catch?.(() => {}); } catch { /* not allowed here */ }
  }
  function release() { if (captured()) document.exitPointerLock(); }
  let lockedAt = 0;
  function onLockChange() {
    stage.state.captured = captured();
    lockedAt = performance.now();
    controls.enabled = !stage.state.captured && !looksAround();
    drag = null;
  }
  // captured mouse movement: right turns right, up looks up (or down with invert)
  function onMouseMove(e) {
    if (!captured() || cams.flying || performance.now() - lockedAt < SETTLE_MS) return;
    const k = LOOK_RATE * stage.state.look / 100, mx = e.movementX || 0, my = (e.movementY || 0) * (stage.state.invert ? -1 : 1);
    if ((!mx && !my) || Math.abs(mx) > SPIKE_PX || Math.abs(my) > SPIKE_PX) return;
    cams.touched();
    if (looksAround()) cams.lookBy(mx * k, -my * k);
    else if (cams.mode === "follow") orbit(mx * k, -my * k);
  }

  function onDown(e) {
    // W13: in Follow and First person the first click captures the mouse and is not a click
    if (gameMouse() && !captured() && e.pointerType !== "touch" && e.button === 0) {
      capture();
      press = { x: e.clientX, y: e.clientY, moved: Infinity };
      return;
    }
    if (captured()) { press = { x: e.clientX, y: e.clientY, moved: 0 }; return; } // a click at the crosshair
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try { canvas.setPointerCapture(e.pointerId); } catch { /* the pointer is already gone */ }
    if (pointers.size === 1) press = { x: e.clientX, y: e.clientY, moved: 0 };
    if (pointers.size === 2) { drag = null; pinchGap = pinchSpan().gap; press.moved = Infinity; return; } // a pinch is never a click
    if (pointers.size > 2) return;
    glide.set(0, 0, 0);
    const mode = cams.mode, touch = e.pointerType === "touch";
    if (mode === "overview" && (touch || e.button === 0)) {
      const grab = new THREE.Vector3();
      let plane = controls.target.y;
      if (!groundAt(e.clientX, e.clientY, plane, grab)) { plane = controls.target.y; if (!groundAt(e.clientX, e.clientY, plane, grab)) return; }
      if (cams.flying) cams.cancelFly();
      zoom.want = null;
      drag = { kind: "pan", id: e.pointerId, x: e.clientX, y: e.clientY, grab, plane, samples: [] };
    } else if ((mode === "first" || mode === "fly") && (touch || e.button === 0 || e.button === 2)) {
      drag = { kind: "look", id: e.pointerId, x: e.clientX, y: e.clientY, grab: new THREE.Vector3(), plane: 0, samples: [] };
    }
    if (drag) cams.touched();
  }

  function onMove(e) {
    const p = pointers.get(e.pointerId);
    if (!p) return;
    p.x = e.clientX; p.y = e.clientY;
    press.moved = Math.max(press.moved, Math.hypot(e.clientX - press.x, e.clientY - press.y));
    if (pointers.size === 2 && e.pointerType === "touch") {
      const s = pinchSpan();
      if (pinchGap > 0 && s.gap > 0) zoomBy(Math.log(s.gap / pinchGap), s.x, s.y);
      pinchGap = s.gap;
      return;
    }
    if (!drag || drag.id !== e.pointerId) return;
    cams.touched();
    if (drag.kind === "look") {
      if (!cams.flying) cams.look(e.clientX - drag.x, e.clientY - drag.y, canvas.clientHeight || 1);
      drag.x = e.clientX; drag.y = e.clientY;
      return;
    }
    const at = groundAt(e.clientX, e.clientY, drag.plane, tmp2);
    if (!at) return;
    const dx = drag.grab.x - at.x, dz = drag.grab.z - at.z;
    shift(dx, dz);
    drag.samples.push([e.timeStamp || performance.now(), dx, dz]);
    if (drag.samples.length > 12) drag.samples.shift();
  }

  function onUp(e) {
    pointers.delete(e.pointerId);
    try { canvas.releasePointerCapture(e.pointerId); } catch { /* not captured */ }
    if (pointers.size < 2) pinchGap = 0;
    if (!drag || drag.id !== e.pointerId) return;
    if (drag.kind === "pan") {
      // a flick glides on: the speed over the last 80 ms before letting go, capped
      const end = e.timeStamp || performance.now();
      const recent = drag.samples.filter(s => end - s[0] < 80);
      if (recent.length >= 2) {
        const span = Math.max(16, end - recent[0][0]) / 1000;
        let vx = 0, vz = 0;
        for (const s of recent) { vx += s[1]; vz += s[2]; }
        glide.set(vx / span, 0, vz / span);
        const cap = camera.position.distanceTo(controls.target) * 3;
        if (glide.length() > cap) glide.setLength(cap);
      }
    }
    drag = null;
  }

  window.addEventListener("wheel", onWheelAnywhere, { passive: false });
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("pointercancel", onUp);
  canvas.addEventListener("contextmenu", e => e.preventDefault()); // right-drag looks in First person
  document.addEventListener("pointerlockchange", onLockChange);
  document.addEventListener("mousemove", onMouseMove);
  for (const g of ["gesturestart", "gesturechange", "gestureend"]) window.addEventListener(g, onGesture, { passive: false });

  // the keys (ticket W12): WASD or the arrows slide the map in Overview (in Follow and First
  // person they walk the caller, src/layers/caller.js), Q and E turn, + and - zoom
  const keys = createRoamInput();
  const fwd = new THREE.Vector3();
  function stepKeys(dt) {
    const k = keys.read();
    if (!k.forward && !k.right && !k.turn && !k.arc && !k.zoom) return;
    if (cams.flying) { if (cams.mode !== "overview") return; cams.cancelFly(); }
    cams.touched();
    if (k.zoom) zoomBy(k.zoom * KEY_ZOOM * dt);
    if (k.turn) {
      if (looksAround()) cams.turnLook(k.turn * KEY_TURN * dt);
      else turn(-k.turn * KEY_TURN * dt / TURN, 0);
    }
    if (k.arc) {
      if (looksAround()) cams.lookBy(0, k.arc * KEY_ARC * dt);
      else arc(k.arc * KEY_ARC * dt);
    }
    if (cams.mode === "overview" && (k.forward || k.right)) {
      glide.set(0, 0, 0);
      camera.getWorldDirection(fwd);
      fwd.y = 0;
      if (fwd.lengthSq() < 1e-8) return;
      fwd.normalize();
      const len = camera.position.distanceTo(controls.target) * KEY_PAN * (k.brisk ? 2.5 : 1) * dt;
      // forward along the view, right is the view's right: (-z, x) of forward in x east, z south
      shift((fwd.x * k.forward - fwd.z * k.right) * len, (fwd.z * k.forward + fwd.x * k.right) * len);
    }
  }

  return {
    // the render loop's dt eases the zoom and the glide; nothing here keeps its own clock
    update(dt) {
      stepKeys(dt);
      if (cams.flying || looksAround()) { zoom.want = null; glide.set(0, 0, 0); return; }
      if (zoom.want !== null) {
        const t = controls.target;
        const dist = camera.position.distanceTo(t);
        const gap = Math.log(zoom.want / dist);
        const next = Math.abs(gap) < 0.002 ? zoom.want : dist * Math.exp(gap * (1 - Math.exp(-dt * ZOOM_EASE)));
        const s = next / dist;
        const p = zoom.hasPivot ? zoom.pivot : t;
        camera.position.sub(p).multiplyScalar(s).add(p);
        if (zoom.hasPivot) { t.sub(p).multiplyScalar(s).add(p); shift(0, 0); }
        if (next === zoom.want) zoom.want = null;
      }
      if (!drag && glide.lengthSq() > 0) {
        shift(glide.x * dt, glide.z * dt);
        glide.multiplyScalar(Math.exp(-dt * GLIDE));
        if (glide.length() < camera.position.distanceTo(controls.target) * 0.02) glide.set(0, 0, 0);
      }
    },
    // true when the last press moved far enough to be a drag, or only captured the mouse (a
    // click handler ignores it)
    wasDrag: () => press.moved >= CLICK_PX,
    // W13: free a captured mouse (the cameras do it on the way back to Overview)
    release,
  };
}
