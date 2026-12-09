// The caller layer: the world's one protagonist, a restyled CC0 VRoid avatar (people/caller.vrm,
// from blender/people/group_caller.py) loaded with @pixiv/three-vrm. He waits on the pavement
// at his Turtle Bay doorstep (the overlay's home building), idling, now and then looking
// around and taking a call with his phone to his ear.
//
// Moves come from the Quaternius Universal Animation Library (CC0, people/caller-moves.glb),
// retargeted at load onto the VRM's normalized humanoid (src/people/retarget.js); the phone
// and look-around moves are made from its idles.
//
// Actions, for later tickets (ticket 10 replays recorded walks with these):
//walkTo(points, speed = 1.35) points [[x, z],...] or [{ x, z },...] in plan metres;
//resolves when he arrives
//setPose(name) "idle", "walk", "phone", "lookAround", or "auto" (the idle cycle)
//place(x, z, heading?) put him somewhere at once (heading in compass degrees)
//turnTo(heading) turn him smoothly on the spot to a compass heading (ticket 10)
//where { x, z, heading } with heading in compass degrees (0 north, 90 east)
//subject for the Follow camera: { position, yaw, height, moving, steered }
//control(owner?) who moves him: "user" (free roam) or "replay"; returns the owner
//goTo(x, z) walk him there by the walkable map, as a click on the ground does;
//returns the path or null
//goStraight(x, z) walk him there in a straight line when his body fits along it, else by the
//0.5 m map's cells close round the line; null when neither has room
//
//busy true while a walkTo walk is under way (the replay lets him finish it)
//
// Free roam: whenever the user has control and the
// camera is on Follow or First person (in Overview the keys move the view, ticket W12), WASD or
// the arrows walk him relative to the camera at 1.4 m/s (2.2 with Shift), and a click on the
// ground (not the end of a drag, not on a building) walks him there along a path from the
// walkable map, with a small soft marker on the spot. Keys cancel the click's walk. He slides
// along walls and furniture and never leaves the walkable map; his stride follows his real
// speed, and his feet follow the ground's height. In First person the keys walk the way the
// view looks. A replay takes control while it plays (control("replay")) and hands it back.
//
// the original Midtown world: a click's walk that a wall or furniture holds up shuffles him onto the nearest spot with room for his
// body, then takes one fresh route from there, before it gives up.
//
// Ticket W11: a click walks him only in Follow and First person, and only when no card took it
// (stage.clicks: the info card closes or opens first). Replay walks (walkTo) use the same wall
// sliding and the same give and take with the crowd as free roam, at any speed, and catch up
// what people cost them. When the walkable map changes under him (a layer switched off, so a
// lobby or the skyport deck is gone) he steps out to the nearest walkable spot outside the
// door he came in by (from the deck: the street lift door) instead of being stuck.
//
// makeCallerLayer(options) builds the OSM walker with configurable layer ids, models, starting point,
// walkable map, crowd, and route refusal. People and things are stepped around. A refused route returns null,
// so the walker approaches the block and stops.
//
//report: loaded, height (m, measured from the model), position { x, z }, heading, pose,
// animations (clip names), home (building id), walking, control, speed (m/s, measured),
// roaming (a click's walk under way), goal ([x, z] or null), y (his feet), stride (m/s the
// walk animation steps at).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils } from "@pixiv/three-vrm";
import { retargetLibrary, lookAroundClip, phoneClip, walkSpeed } from "../people/retarget.js";
import { createRoamInput } from "../nav/roam-input.js";
import { pointerRay } from "../core/ray.js";

const DEFAULT_GROUND = 0.15;
const WALK = 1.35;          // metres per second, an unhurried city walk
//
const MAX_STRIDE = 5;       // feet never cycle faster than 5x their natural rate; faster walks glide (replay fast-forward)
// free roam
const PACE = 1.4, BRISK = 2.2;  // metres per second
const RADIUS = 0.3;             // his body, for collisions with the walkable map
const ACCEL = 7, BRAKE = 9;     // metres per second, per second
const REACHED = 0.2;            // a click's walk has arrived this close to the spot
const FEET = 10;                // per second: how fast his feet settle on a new ground height
const ROOM = 0.05;              // W04: he keeps this much air between his body and anyone else's
const CATCH_UP = 0.5;           // W11: a replay walk held up by people walks up to this much faster after, until it has caught up
const PASSED = 0.3;             // W11: a replay walk's corner counts as reached this close
const NO_KEYS = { forward: 0, right: 0, turn: 0, zoom: 0, brisk: false };
// the idle cycle at his doorstep: [move, seconds]
/** @type {[string, number][]} */
const CYCLE = [["idle", 5], ["lookAround", 7.5], ["idle", 4], ["phone", 12], ["idle", 3.5]];
// the late-afternoon sun of the baked world (blender/lib/paint.py SUN_DIRECTION, in three.js axes)
const SUN = new THREE.Vector3(-0.66, 0.55, 0.32).normalize();

const compass = yaw => ((yaw * 180 / Math.PI) % 360 + 360) % 360; // yaw = atan2(dx, -dz): 0 north, 90 east
const yawOf = (dx, dz) => Math.atan2(dx, -dz);

function blobShadow() {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, "rgba(74,53,80,0.6)");
  grad.addColorStop(0.55, "rgba(74,53,80,0.35)");
  grad.addColorStop(1, "rgba(74,53,80,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  const map = new THREE.CanvasTexture(c);
  map.colorSpace = THREE.SRGBColorSpace;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.95, 0.95).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({
    map, transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8,
  }));
  mesh.renderOrder = 1;
  mesh.name = "caller-shadow";
  return mesh;
}

// the spot a click sends him to: a small soft glow with a ring, in the replay marker's warm cream.
//Never in the pictures a call takes: in test mode (the sidecar, a call's glasses and the page tests) it is
// not shown, since on the pavement ahead it points the way his route goes; ?marks=1 shows it there too, for a debug view.
const SHOW_GOAL = (() => {
  try { const q = new URLSearchParams(location.search); return !q.has("test") || q.get("marks") === "1"; } catch { return true; }
})();
function goalMarker() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  const glow = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  glow.addColorStop(0, "rgba(255,240,205,0.85)");
  glow.addColorStop(0.35, "rgba(255,222,160,0.45)");
  glow.addColorStop(1, "rgba(255,214,150,0)");
  g.fillStyle = glow;
  g.fillRect(0, 0, 128, 128);
  g.strokeStyle = "rgba(255,246,226,0.95)";
  g.lineWidth = 6;
  g.beginPath(); g.arc(64, 64, 44, 0, Math.PI * 2); g.stroke();
  const map = new THREE.CanvasTexture(c);
  map.colorSpace = THREE.SRGBColorSpace;
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1.3, 1.3).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({
    map, transparent: true, depthWrite: false, fog: true, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8,
  }));
  mesh.renderOrder = 1;
  mesh.name = "caller-goal";
  mesh.visible = false;
  return mesh;
}

// a small dark phone with a lit screen edge, held in the right hand
function phoneProp() {
  const g = new THREE.Group();
  g.name = "caller-phone";
  const body = new THREE.Mesh(new THREE.BoxGeometry(0.072, 0.15, 0.011), new THREE.MeshBasicMaterial({ color: 0x3b3440 }));
  const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.062, 0.13), new THREE.MeshBasicMaterial({ color: 0x9fc6d6 }));
  screen.position.z = -0.0058; // the screen faces his cheek
  screen.rotation.y = Math.PI;
  g.add(body, screen);
  return g;
}

/**
 * @param {{ id?: string, needs?: string[], label?: string, nav?: string, crowd?: string, urls?: { vrm: string, moves: string },
 *   home?: (ctx: any) => Promise<{ id: any, x: number, z: number, yaw: number }>, solids?: () => number[][],
 *   refuseRoute?: ((from: number[], to: number[]) => boolean) | null, onGround?: boolean, pace?: number }} [options]
 */
export function makeCallerLayer(options = {}) {
  const cfg = { id: "real-walker", needs: ["real-walk"], label: "walker", nav: "real-walk", crowd: "real-crowd",
    urls: { vrm: "/models/people/caller.vrm", moves: "/models/people/caller-moves.glb" },
    home: async () => ({ id: null, x: 0, z: 0, yaw: 0 }), solids: () => [], refuseRoute: null,
    onGround: true, pace: PACE, ...options };
  return {
  id: cfg.id,
  needs: cfg.needs,
  label: cfg.label,
  async build({ stage, layers }) {
    const { scene, camera, renderer } = stage;
    const loader = new GLTFLoader();
    loader.register(parser => new VRMLoaderPlugin(parser));
    const [home, gltf, moves] = await Promise.all([
      cfg.home({ stage, layers }),
      loader.loadAsync(cfg.urls.vrm).catch(e => { console.warn("caller layer: no model", e); return null; }),
      new GLTFLoader().loadAsync(cfg.urls.moves).catch(e => { console.warn("caller layer: no moves", e); return null; }),
    ]);
    const vrm = gltf?.userData.vrm;
    const group = new THREE.Group();
    group.name = "caller";
    const lights = [];
    if (!vrm || !moves) {
      return {
        report: () => ({ loaded: false, height: 0, position: { x: home.x, z: home.z }, heading: compass(home.yaw), pose: null, animations: [], home: home.id, walking: false }),
        actions: {},
        dispose() {},
      };
    }

    VRMUtils.removeUnnecessaryVertices(vrm.scene);
    VRMUtils.combineSkeletons(vrm.scene);
    vrm.scene.traverse(o => { o.frustumCulled = false; });
    const body = new THREE.Group(); // turns to face the walking direction; group carries position
    body.add(vrm.scene);
    group.add(body);

    // moves
    const lib = retargetLibrary(moves, vrm, { idle: "Idle_Loop", walk: "Walk_Loop", talk: "Idle_Talking_Loop" });
    const clips = {
      idle: lib.idle,
      walk: lib.walk,
      lookAround: lookAroundClip(lib.idle, vrm),
      phone: phoneClip(lib.talk, vrm),
    };
    const naturalWalk = walkSpeed(clips.walk, vrm);
    vrm.humanoid.resetNormalizedPose();
    const mixer = new THREE.AnimationMixer(vrm.scene);
    const actions = Object.fromEntries(Object.entries(clips).map(([k, c]) => [k, mixer.clipAction(c)]));

    // height, measured on the model in its rest pose
    vrm.scene.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(vrm.scene, true);
    const height = +(box.max.y - box.min.y).toFixed(3);

    // light for his MToon materials only; the baked world is unlit and ignores it
    const sun = new THREE.DirectionalLight(0xffe2c4, 2.4);
    const sky = new THREE.HemisphereLight(0xdfe6ff, 0xc9a27e, 1.15);
    sun.target = group;
    lights.push(sun, sky);
    scene.add(sun, sky);

    // the phone rides on the raw right hand bone, shown only while he holds it up
    const phone = phoneProp();
    const hand = vrm.humanoid.getRawBoneNode("rightHand");
    hand.add(phone);
    phone.position.set(-0.045, 0.03, 0.035);
    phone.rotation.set(0.2, 0.3, 1.45);
    phone.visible = false;
    // the shadow
    const shadow = blobShadow();
    group.add(shadow);
    scene.add(group);
    const marker = goalMarker();
    scene.add(marker);

    // state
    let yaw = home.yaw, aimYaw = home.yaw;
    group.position.set(home.x, DEFAULT_GROUND, home.z);
    if (cfg.onGround) {
      // on the real map the ground is metres above today's pavement height: stand on it from the first frame
      const h = layers?.isOn?.(cfg.nav) ? layers.get(cfg.nav)?.actions?.height?.(home.x, home.z) : NaN;
      if (Number.isFinite(h)) group.position.y = h;
    }
    let current = null, pose = "idle", auto = true, cycleAt = 0, cycleLeft = CYCLE[0][1];
    let path = null, arrive = null, moving = false;
    // free roam: who has control, the click's walk, his speed, the ground under his feet
    let control = "user", steered = false;
    const roam = { goal: /** @type {number[][] | null} */ (null), i: 0, speed: 0, measured: 0, dx: 0, dz: 1, stuck: 0, walking: false, fade: 0 };
    const hit = { x: 0, z: 0, hit: false };
    //W04: the people near him (the life layer's bodies: x, z, radius triples), reused every frame
    const near = new Float32Array(3 * 64);
    let pulse = 0;
    const navOf = () => (layers?.isOn?.(cfg.nav) ? layers.get(cfg.nav)?.actions : null);
    const crowdOf = () => (layers?.isOn?.(cfg.crowd) ? layers.get(cfg.crowd)?.actions?.bodies : null);
    const cameras = () => /** @type {any} */ (stage).cameras;
    let blinkIn = 2 + Math.random() * 3, blink = 0, mouth = 0;

    function play(name, fade = 0.45) {
      const next = actions[name];
      if (!next) return;
      if (current === next) return;
      next.reset().setEffectiveWeight(1).play();
      if (current) current.crossFadeTo(next, fade, false);
      current = next;
      pose = name;
    }
    play("idle", 0);

    function stopWalk() {
      path = null; moving = false; roam.walking = false;
      if (arrive) { const done = arrive; arrive = null; done(true); }
    }

    function walkTo(points, speed = WALK) {
      const pts = (points || []).map(p => Array.isArray(p) ? { x: +p[0], z: +p[1] } : { x: +p.x, z: +p.z })
        .filter(p => Number.isFinite(p.x) && Number.isFinite(p.z));
      if (arrive) { const old = arrive; arrive = null; old(false); }
      if (!pts.length) return Promise.resolve(true);
      path = { pts, i: 0, speed: Math.max(0.2, +speed || WALK), owed: 0, stuck: 0, rerouted: false };
      moving = true;
      endRoam();
      auto = false;
      actions.walk.timeScale = Math.min(MAX_STRIDE, path.speed / naturalWalk);
      play("walk", 0.3);
      return new Promise(resolve => { arrive = ok => { auto = true; cycleAt = 0; cycleLeft = CYCLE[0][1]; play("idle", 0.4); resolve(ok); }; });
    }

    //one frame of a walkTo walk (the replay's): along the points at the walk's speed, with the
    // same wall sliding and give and take with people as free roam (W11)
    function stepWalk(dt) {
      const base = path.speed * dt, extra = Math.min(path.owed, base * CATCH_UP);
      const x0 = group.position.x, z0 = group.position.z;
      // where the points would take him with this frame's distance
      let left = base + extra, tx = x0, tz = z0, i = path.i;
      while (left > 0 && i < path.pts.length) {
        const p = path.pts[i];
        const dx = p.x - tx, dz = p.z - tz, d = Math.hypot(dx, dz);
        if (d <= left) { tx = p.x; tz = p.z; left -= d; i++; } else { tx += dx / d * left; tz += dz / d * left; left = 0; }
      }
      const mx = tx - x0, mz = tz - z0, want = Math.hypot(mx, mz);
      if (want > 1e-4) aimYaw = yawOf(mx, mz);
      const nav = navOf();
      let x = tx, z = tz, nb = 0;
      if (nav?.move && want > 1e-6) {
        const dx = mx / want, dz = mz / want;
        const crowd = crowdOf();
        nb = crowd ? crowd(x0, z0, RADIUS + 1.2 + want, near) : 0;
        if (nb) ({ tx: x, tz: z } = slideRound(x0, z0, tx, tz, dx, dz, want, nb));
        nav.move(x0, z0, x, z, RADIUS, hit);
        if (nb && intrudes(x0, z0, hit.x, hit.z, nb)) { hit.x = x0; hit.z = z0; }
        x = hit.x; z = hit.z;
      }
      group.position.x = x; group.position.z = z;
      const moved = Math.hypot(x - x0, z - z0);
      path.owed = Math.max(0, path.owed + base - moved);
      // went where the points said: on to the next ones; held up: only past the corners he reached
      if (Math.hypot(x - tx, z - tz) < 0.02) path.i = i;
      else while (path.i < path.pts.length && Math.hypot(path.pts[path.i].x - x, path.pts[path.i].z - z) < PASSED) path.i++;
      if (path.i >= path.pts.length) { stopWalk(); return; }
      // held up by a wall or furniture (not people) for a moment: once, a path round it from the
      // walkable map to the last point; still stuck after that, he stops where he is
      path.stuck = moved < base * 0.2 && !nb ? path.stuck + dt : 0;
      if (path.stuck > 0.6 && nav?.path) {
        const last = path.pts[path.pts.length - 1];
        const round = path.rerouted ? null : nav.path([x, z], [last.x, last.z]);
        if (round && round.length >= 2) {
          path.pts = round.slice(1).map(q => ({ x: q[0], z: q[1] }));
          path.i = 0; path.stuck = 0; path.rerouted = true;
        } else stopWalk();
      }
    }

    function stepCycle(dt) {
      cycleLeft -= dt;
      if (cycleLeft > 0) return;
      cycleAt = (cycleAt + 1) % CYCLE.length;
      cycleLeft = CYCLE[cycleAt][1];
      play(CYCLE[cycleAt][0]);
    }

    function face(dt) {
      let d = aimYaw - yaw;
      d = Math.atan2(Math.sin(d), Math.cos(d));
      yaw += d * Math.min(1, dt * 7);
      // yaw is a compass angle; the model faces +z at rotation 0
      body.rotation.y = Math.PI - yaw;
    }

    // ---- free roam -------------------------------------------------------------------------
    function endRoam(fadeMarker = true) {
      roam.goal = null; roam.speed = 0; roam.measured = 0; roam.stuck = 0; steered = false;
      if (roam.walking) {
        roam.walking = false; moving = false;
        auto = true; cycleAt = 0; cycleLeft = CYCLE[0][1];
        play("idle", 0.35);
      }
      if (fadeMarker) roam.fade = Math.min(roam.fade, 0.6);
    }
    function goTo(x, z) {
      const nav = navOf();
      if (control !== "user" || !nav?.path || path) return null;
      // somewhere he will not be sent (on the real map, past a real block): he walks straight up to it instead
      if (cfg.refuseRoute?.([group.position.x, group.position.z], [+x, +z])) return null;
      const pts = nav.path([group.position.x, group.position.z], [+x, +z]);
      if (!pts || pts.length < 2) return null;
      const end = pts[pts.length - 1];
      if (Math.hypot(end[0] - x, end[1] - z) > 8) return null; // nowhere near anywhere walkable
      roam.goal = pts; roam.i = 1; roam.stuck = 0; roam.tries = 0;
      marker.position.set(end[0], (nav.height(end[0], end[1]) || DEFAULT_GROUND) + 0.04, end[1]);
      marker.visible = SHOW_GOAL; roam.fade = 1;
      return pts;
    }
    // a breadth-first search on 0.5 m cells within 6 m round the two ends (at most 50 m apart), each cell's
    // centre where his body fits (nav.free), no corner cut; the cells' centres, every other one, as the way
    function fineWay(nav, from, to) {
      const C = 0.5, M = 6;
      if (Math.hypot(to[0] - from[0], to[1] - from[1]) > 50) return null;
      const x0 = Math.min(from[0], to[0]) - M, z0 = Math.min(from[1], to[1]) - M;
      const W = Math.ceil((Math.max(from[0], to[0]) + M - x0) / C), H = Math.ceil((Math.max(from[1], to[1]) + M - z0) / C);
      const ok = new Int8Array(W * H).fill(-1), prev = new Int32Array(W * H).fill(-1);
      const open = (i, k) => {
        const c = k * W + i;
        if (ok[c] < 0) ok[c] = nav.free(x0 + (i + 0.5) * C, z0 + (k + 0.5) * C) ? 1 : 0;
        return ok[c] === 1;
      };
      const cell = p => [Math.floor((p[0] - x0) / C), Math.floor((p[1] - z0) / C)];
      const [si, sk] = cell(from), [gi, gk] = cell(to);
      const start = sk * W + si, goal = gk * W + gi;
      const q = [start]; prev[start] = start;
      for (let h = 0; h < q.length; h++) {
        const c = q[h];
        if (c === goal) break;
        const ci = c % W, ck = (c - ci) / W;
        for (const [di, dk] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]]) {
          const ni = ci + di, nk = ck + dk, n = nk * W + ni;
          if (ni < 0 || nk < 0 || ni >= W || nk >= H || prev[n] >= 0 || !open(ni, nk)) continue;
          if (di && dk && (!open(ci + di, ck) || !open(ci, ck + dk))) continue;
          prev[n] = c; q.push(n);
        }
      }
      if (prev[goal] < 0) return null;
      const cells = [];
      for (let c = goal; c !== start; c = prev[c]) cells.push(c);
      cells.reverse();
      const pts = [from];
      cells.forEach((c, j) => { if (j % 2 === 1 || j === cells.length - 1) { const i = c % W; pts.push([x0 + (i + 0.5) * C, z0 + ((c - i) / W + 0.5) * C]); } });
      pts[pts.length - 1] = to;
      return pts;
    }
    const keys = createRoamInput();
    const ray = new THREE.Raycaster();
    // a click on the ground: where the ray meets the walkable map's surface, unless a building is
    // in the way. Only in Follow and First person (spec story 27); in Overview a click only picks.
    // Returns true when it took the click.
    function clickGround(e) {
      const nav = navOf(), mode = cameras()?.mode;
      if (!nav || control !== "user" || path || (mode !== "follow" && mode !== "first")) return false;
      const r = pointerRay(camera, renderer.domElement, e.clientX, e.clientY, ray).ray;
      const o = r.origin, d = r.direction;
      if (d.y > -0.01) return false;
      // start from the level he stands on, so a click on the skyport's deck finds the deck (W10)
      let y = group.position.y, t = 0;
      for (let k = 0; k < 3; k++) {
        t = (y - o.y) / d.y;
        const h = nav.height(o.x + d.x * t, o.z + d.z * t);
        if (!Number.isFinite(h) || Math.abs(h - y) < 0.01) break;
        y = h;
      }
      if (t <= 0 || t > 6000) return false;
      // the slab test against every building's box: a facade in front means a click on the building
      // (not from inside a lobby, which stands inside its building's box: ticket W10)
      const indoors = layers?.get("domains")?.actions?.roomAt?.(o.x, o.y, o.z);
      for (const b of indoors ? [] : cfg.solids()) {
        let t0 = 0, t1 = t;
        for (const [oo, dd, lo, hi] of [[o.x, d.x, b[0], b[2]], [o.y, d.y, -1, b[4]], [o.z, d.z, b[1], b[3]]]) {
          if (Math.abs(dd) < 1e-9) { if (oo < lo || oo > hi) { t1 = -1; break; } continue; }
          const a = (lo - oo) / dd, c = (hi - oo) / dd;
          t0 = Math.max(t0, Math.min(a, c)); t1 = Math.min(t1, Math.max(a, c));
          if (t1 < t0) break;
        }
        if (t1 >= t0 && t0 < t - 0.05) return false;
      }
      goTo(o.x + d.x * t, o.z + d.z * t);
      return true;
    }
    const stopClicks = /** @type {any} */ (stage).clicks?.on?.(20, clickGround) ?? (() => {});

    // one frame of free roam; true while he is walking or slowing down
    function stepRoam(dt) {
      const nav = navOf();
      if (!nav?.move) { if (roam.walking) endRoam(); return false; }
      // in Overview the keys move the view, not him (ticket W12)
      const k = cameras()?.mode === "overview" ? NO_KEYS : keys.read();
      let want = 0, dx = roam.dx, dz = roam.dz;
      steered = false;
      if (k.forward || k.right) {
        if (roam.goal) { roam.goal = null; roam.fade = Math.min(roam.fade, 0.6); }
        const cams = cameras();
        let base;
        if (cams?.mode === "first") {
          // walk the way the view looks: his heading takes the look's offset, the view stays put
          const off = cams.takeLook?.() || 0;
          yaw += off; aimYaw = yaw;
          base = yaw;
        } else base = cams?.viewYaw?.() ?? yaw;
        const fx = Math.sin(base), fz = -Math.cos(base);
        dx = fx * k.forward - fz * k.right; dz = fz * k.forward + fx * k.right;
        const n = Math.hypot(dx, dz);
        dx /= n; dz /= n;
        want = k.brisk ? BRISK : cfg.pace;
        steered = true;
        if (cams?.mode !== "first") aimYaw = yawOf(dx, dz);
      } else if (roam.goal) {
        const pts = roam.goal;
        let p = pts[roam.i];
        let ddx = p[0] - group.position.x, ddz = p[1] - group.position.z, dist = Math.hypot(ddx, ddz);
        while (dist < (roam.i === pts.length - 1 ? REACHED : 0.35) && roam.i < pts.length - 1) {
          p = pts[++roam.i];
          ddx = p[0] - group.position.x; ddz = p[1] - group.position.z; dist = Math.hypot(ddx, ddz);
        }
        if (roam.i === pts.length - 1 && dist < REACHED) {
          roam.goal = null; roam.fade = Math.min(roam.fade, 0.6);
        } else {
          dx = ddx / dist; dz = ddz / dist;
          want = Math.min(k.brisk ? BRISK : cfg.pace, Math.sqrt(2 * BRAKE * 0.6 * dist) + 0.15);
          aimYaw = yawOf(dx, dz);
        }
      }
      roam.dx = dx; roam.dz = dz;
      roam.speed += Math.max(-BRAKE * dt, Math.min(ACCEL * dt, want - roam.speed));
      if (roam.speed < 0.01 && want === 0) {
        roam.speed = 0;
        if (roam.walking) endRoam(false);
        return false;
      }
      const x0 = group.position.x, z0 = group.position.z, step = roam.speed * dt;
      // W04: people are soft obstacles: he slides round them, never through
      const crowd = crowdOf();
      const nb = crowd ? crowd(x0, z0, RADIUS + 1.2 + step, near) : 0;
      let tx = x0 + dx * step, tz = z0 + dz * step;
      if (nb) ({ tx, tz } = slideRound(x0, z0, tx, tz, dx, dz, step, nb));
      nav.move(x0, z0, tx, tz, RADIUS, hit);
      if (nb && intrudes(x0, z0, hit.x, hit.z, nb)) { hit.x = x0; hit.z = z0; }
      group.position.x = hit.x; group.position.z = hit.z;
      const moved = Math.hypot(hit.x - x0, hit.z - z0);
      // his stride follows how fast he really goes (slower when sliding along a wall)
      roam.measured += (moved / Math.max(dt, 1e-4) - roam.measured) * Math.min(1, dt * 12);
      if (roam.goal) {
        // held up by people he waits for them; only walls make him give up
        roam.stuck = moved < step * 0.25 && !nb ? roam.stuck + dt : 0;
        // the original Midtown world: held up by a wall or furniture, first a shuffle onto the nearest spot with room for his body
        // (pressed flush against a pole he stands inside its clearance, where every route starts blocked), then
        // once a fresh route from where he is; still stuck after that, he gives up quietly
        if (roam.stuck > 1.2) {
          roam.stuck = 0;
          roam.tries = (roam.tries || 0) + 1;
          const end = roam.goal[roam.goal.length - 1];
          const room = roam.tries === 1 ? nav.nearestWalkable?.(hit.x, hit.z) : null;
          const round = roam.tries <= 2 ? nav.path?.([room ? room.x : hit.x, room ? room.z : hit.z], end) : null;
          if (room && Math.hypot(room.x - hit.x, room.z - hit.z) < 0.6) { group.position.x = room.x; group.position.z = room.z; }
          if (round && round.length >= 2) { roam.goal = round; roam.i = 1; }
          else roam.goal = null;
        }
      }
      if (!roam.walking && roam.measured > 0.05) {
        roam.walking = true; moving = true; auto = false;
        play("walk", 0.25);
      }
      if (roam.walking) actions.walk.timeScale = Math.min(MAX_STRIDE, Math.max(0.05, roam.measured / naturalWalk));
      return true;
    }

    // W11: the walkable map was stamped again (a layer switched on or off). If the ground under
    // him is gone (a lobby, the skyport deck), he steps out by the door he came in by.
    let refuge = null, stampSeen = null;
    function rescue() {
      const nav = navOf();
      const dom = layers?.isOn?.("domains") ? layers.get("domains")?.actions : null;
      const x = group.position.x, z = group.position.z;
      if (dom?.exitFor) refuge = dom.exitFor(x, group.position.y, z);
      const stamped = nav?.stamped?.() ?? null;
      if (stamped === stampSeen) return false;
      stampSeen = stamped;
      if (!nav?.walkable || nav.walkable(x, z)) return false;
      const out = (refuge && nav.walkable(refuge.x, refuge.z) ? refuge : null) || nav.nearestWalkable?.(x, z, RADIUS, 80);
      if (!out) return false;
      if (path) stopWalk();
      api.place(out.x, out.z);
      refuge = null;
      return true;
    }

    // W04: push the step's end out of everyone's body (two passes, so a gap between two people
    // works too), keeping the step no longer than it was
    const slid = { tx: 0, tz: 0 };
    function slideRound(x0, z0, tx, tz, dx, dz, step, nb) {
      for (let pass = 0; pass < 2; pass++) {
        for (let j = 0; j < nb; j++) {
          const px = near[j * 3], pz = near[j * 3 + 1], min = RADIUS + near[j * 3 + 2] + ROOM;
          let ex = tx - px, ez = tz - pz, d = Math.hypot(ex, ez);
          if (d >= min) continue;
          if (d < 1e-4) { ex = -dz; ez = dx; d = 1; }
          tx = px + ex / d * min; tz = pz + ez / d * min;
        }
      }
      const mx = tx - x0, mz = tz - z0, m = Math.hypot(mx, mz);
      if (m > step && m > 1e-6) { tx = x0 + mx / m * step; tz = z0 + mz / m * step; }
      slid.tx = tx; slid.tz = tz;
      return slid;
    }
    // would the move from (x0, z0) to (x1, z1) take him closer into anyone's body?
    function intrudes(x0, z0, x1, z1, nb) {
      for (let j = 0; j < nb; j++) {
        const px = near[j * 3], pz = near[j * 3 + 1], min = RADIUS + near[j * 3 + 2] + ROOM - 0.02;
        const d1 = Math.hypot(x1 - px, z1 - pz);
        if (d1 < min && d1 < Math.hypot(x0 - px, z0 - pz) - 1e-6) return true;
      }
      return false;
    }

    const api = {
      walkTo,
      setPose(name) {
        if (name === "auto") { auto = true; cycleAt = 0; cycleLeft = CYCLE[0][1]; play("idle"); return pose; }
        if (!actions[name]) return pose;
        if (name !== "walk" && path) stopWalk();
        auto = false;
        play(name);
        return pose;
      },
      place(x, z, heading) {
        if (arrive) { const old = arrive; arrive = null; old(false); }
        path = null; moving = false;
        endRoam();
        const h = navOf()?.height?.(+x, +z);
        group.position.set(+x, Number.isFinite(h) ? h : DEFAULT_GROUND, +z);
        if (heading !== undefined) yaw = aimYaw = +heading * Math.PI / 180;
        face(1);
      },
      turnTo(heading) { aimYaw = +heading * Math.PI / 180; },
      where: () => ({ x: group.position.x, z: group.position.z, heading: compass(yaw) }),
      subject: () => ({ position: group.position, yaw, height, moving, steered }),
      control(owner) {
        if (owner === "user" || owner === "replay") {
          if (owner !== control) { control = owner; endRoam(); keys.release(); }
        }
        return control;
      },
      goTo,
      // walk him straight to (x, z) when a body fits along the line (the planning grid's 1 m cells can close a
      // narrow pavement that runs across the grid; the 0.5 m map still has room); returns the line or null
      goStraight(x, z) {
        const nav = navOf();
        if (control !== "user" || path || !nav?.clear) return null;
        const from = [group.position.x, group.position.z], to = [+x, +z];
        let line = nav.clear(from, to) ? [from, to] : null;
        // (else the shortest way over the 0.5 m map's cells his body fits, in a box round the two ends: a narrow
        // pavement running across the grid, where the 1 m planning cells close, still has room to walk)
        if (!line && nav.free) line = fineWay(nav, from, to);
        if (!line) return null;
        roam.goal = line; roam.i = 1; roam.stuck = 0; roam.tries = 0;
        return roam.goal;
      },
      pace: () => cfg.pace,  // (his walking speed, m/s, for the sidecar's walks)
      //(characters) show or hide his own model (the crowd layer draws him as one of its people, so the
      // whole street is one set of figures); his shadow, moves and logic are untouched
      showModel(v = true) { body.visible = !!v; return body.visible; },
      busy: () => !!path,
    };

    face(1);

    return {
      actions: api,
      report: () => ({
        loaded: true,
        height,
        position: { x: +group.position.x.toFixed(2), z: +group.position.z.toFixed(2) },
        heading: +compass(yaw).toFixed(1),
        pose,
        animations: Object.keys(clips),
        home: home.id,
        walking: moving,
        control,
        speed: +roam.measured.toFixed(3),
        roaming: !!roam.goal,
        goal: roam.goal ? roam.goal[roam.goal.length - 1] : null,
        y: +group.position.y.toFixed(3),
        // how fast his feet step, in m/s of ground: matches speed while he walks, so they never slide
        stride: pose === "walk" ? +(actions.walk.timeScale * naturalWalk).toFixed(3) : 0,
      }),
      update(dt) {
        rescue();
        if (path) stepWalk(dt);
        else if (control === "user" && stepRoam(dt)) { /* free roam moved him */ }
        else if (auto) stepCycle(dt);
        face(dt);
        // his feet on the ground: pavement, crosswalk, plaza, grass, promenade or pier
        const h = navOf()?.height?.(group.position.x, group.position.z);
        const want = Number.isFinite(h) ? h : DEFAULT_GROUND;
        group.position.y += (want - group.position.y) * Math.min(1, dt * FEET);
        // the click's marker breathes while he walks there, and fades once he arrives
        if (marker.visible) {
          if (!roam.goal) roam.fade -= dt * 1.6;
          const m = /** @type {THREE.MeshBasicMaterial} */ (marker.material);
          m.opacity = Math.max(0, Math.min(1, roam.fade));
          pulse += dt;
          marker.scale.setScalar(1 + 0.08 * Math.sin(pulse * 3.8));
          if (roam.fade <= 0) marker.visible = false;
        }
        mixer.update(dt);
        // blink every few seconds; move the mouth while he talks on the phone
        blinkIn -= dt;
        if (blinkIn < 0) { blink = 1; blinkIn = 2.5 + Math.random() * 4; }
        blink = Math.max(0, blink - dt * 7);
        const talking = pose === "phone";
        mouth += ((talking ? 0.25 + 0.25 * Math.sin(performance.now() / 95) * Math.sin(performance.now() / 410) : 0) - mouth) * Math.min(1, dt * 12);
        vrm.expressionManager?.setValue("blink", blink > 0 ? Math.sin(blink * Math.PI) : 0);
        vrm.expressionManager?.setValue("aa", Math.max(0, mouth));
        phone.visible = talking && (current?.getEffectiveWeight() ?? 0) > 0.5;
        vrm.update(dt);
        sun.position.copy(group.position).addScaledVector(SUN, 30);
      },
      dispose() {
        if (arrive) { const old = arrive; arrive = null; old(false); }
        stopClicks();
        keys.dispose();
        scene.remove(marker);
        marker.geometry.dispose();
        const mm = /** @type {THREE.MeshBasicMaterial} */ (marker.material);
        mm.map?.dispose(); mm.dispose();
        mixer.stopAllAction();
        mixer.uncacheRoot(vrm.scene);
        scene.remove(group);
        for (const l of lights) { scene.remove(l); l.dispose?.(); }
        phone.traverse(o => { const m = /** @type {THREE.Mesh} */ (o); if (m.isMesh) { m.geometry.dispose(); /** @type {THREE.Material} */ (m.material).dispose(); } });
        shadow.geometry.dispose();
        const sm = /** @type {THREE.MeshBasicMaterial} */ (shadow.material);
        sm.map?.dispose(); sm.dispose();
        VRMUtils.deepDispose(vrm.scene);
      },
    };
  },
  };
}
