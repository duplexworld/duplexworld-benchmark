// the real-crowd layer: the real Midtown's moving crowd (src/real/crowd.js on the walk graph, walknet.json), 300
// to 1,500 people within 350 m of the focus (the people slider, ?people=), a third of them within 90 m, walking the real
// pavements keeping right, waiting at the kerb and crossing on the walk signal with time to finish (and never in front
// of a car the traffic says could not stop), going in and out of the buildings' doors, waiting at the bus shelters
//and boarding the buses that stop there. They tell the traffic which crossings someone is on (crosswalks) and who
//is on the road (roadBodies), so the cars wait; they read the signals (real-signals) and the traffic's claims.
//
//Drawn (characters) as one consistent set of realistic people (src/real/figures.js: CC0 MakeHuman bodies,
// clothes, hair and skins, rigged, with the Universal Animation Library's walks and idles): every person within reach
// is a jointed figure whose walk cycle is driven by the ground they cover (no foot sliding), heights 1.55 to 1.90 m,
// outfit colours varied per person, a soft shadow underneath. Only with a big crowd (past NEAR_CAP figures) do the
// farthest become pictures of themselves; the two blend smoothly with alpha-to-coverage, never a dither. The walker
// is drawn as one of the same people when the camera is outside him (his own model stays hidden).
// First person: nobody comes within WALKER_CLEAR of him (src/real/crowd.js); a fade by his eyes is only a safety net.
//
// With it on, the map's still people (real-people) step aside: real-people hands the walker these bodies instead.
//
// Actions: sample(limit) everyone (where, state, edge, crossing), bodies(x, z, r, out) for the walker, roadBodies(x, z,
//r, out) for the traffic, crosswalks people on each zebra slot, crossings the crossings started lately, personAt(x,
// z, r) the nearest one, onRay(ray) the drawn one a ray meets first (the hover card), pick(name, i) the person drawn
// as instance i of a mesh.
//report: people, wanted, nearFocus, near (drawn as models), far (stand-ins), states, queues, focus.
import * as THREE from "three";
import { loadJson, url } from "../data.js";
import { loadPeople, createFigurePool, renderStandIns, standInMaterial, figureLook, lin } from "../figures.js";
import { PEOPLE, WALK_FACTOR, CALM } from "../../core/settings.js";
import { SEED as REPLAY_SEED } from "../../core/replayable.js";
import { lifeSeed } from "../seeded.js";
import { createRealCrowd, RADIUS, NEAR_RADIUS } from "../crowd.js";
import { REAL_ROLES } from "../roles.js";

const FAR = { start: 150, end: 175 };   // metres from the camera: figure to picture (big crowds only)
const NEAR_CAP = 160;                  // at most this many drawn as figures
const FLOOR_LOCK = 45;                 // metres from the camera: closer, each planted foot is stood on the ground under it
const MIN_PX = 3.5;                    // pictures never shrink below this on screen
const EYE = { hidden: 0.35, shown: 0.6 }; // First person: a safety net only (the crowd keeps 0.75 m from him)
const WALKER_KIND = "m_young_light_casual";

export const realCrowdLayer = {
  id: "real-crowd",
  needs: ["real-walk", "real-people"],
  label: "Moving people",
  async build({ stage, layers }) {
    const { scene, camera, renderer } = stage;
    const walk = layers.get("real-walk").actions;
    const [doc, kinds] = await Promise.all([loadJson("walknet.json"), loadPeople(url("models/crowd/crowd-people.glb"))]);
    const names = kinds.map(k => k.name);
    //(the call runtime) every pace times walk_speed_factor; ?calm=1: the call's crowd rules (src/real/crowd.js)
    const calmOn = new URLSearchParams(typeof location !== "undefined" ? location.search : "").get("calm") === "1";
    const crowd = createRealCrowd({ doc, walk, seed: lifeSeed(1313, REPLAY_SEED), models: names, max: PEOPLE.max,
      speed: WALK_FACTOR, calm: calmOn ? CALM : null });
    const { agents } = crowd;
    const walkerKind = Math.max(0, names.indexOf(WALKER_KIND));

    // ---- drawing ------------------------------------------------------------------------------------------------------
    const group = new THREE.Group();
    group.name = "real-crowd";
    scene.add(group);
    const pool = createFigurePool(group, kinds, { cap: NEAR_CAP + 1, name: "real-crowd:figures", ground: (x, z) => walk.height(x, z) });
    //the heading each figure is drawn with, turned toward the crowd's at most TURN radians a second
    // (a person turning round takes about 0.7 s, not one frame); and this frame's spins, for the measure
    const TURN = 4.5, shownYaw = new Map(), spins = { raw: 0, drawn: 0 };
    let lastDt = 1 / 30;
    const timing = { step: 0, draw: 0 };
    const atlas = kinds.length ? renderStandIns(renderer, kinds) : null;
    const quad = new THREE.PlaneGeometry(1, 1).translate(0, 0.5, 0);
    const bbGeo = new THREE.InstancedBufferGeometry();
    bbGeo.index = quad.index;
    bbGeo.setAttribute("position", quad.getAttribute("position"));
    const bb = {};
    for (const n of ["aPos", "aInfo"]) {
      bb[n] = new THREE.InstancedBufferAttribute(new Float32Array(agents.length * 4), 4).setUsage(THREE.DynamicDrawUsage);
      bbGeo.setAttribute(n, bb[n]);
    }
    bbGeo.instanceCount = 0;
    const bbMat = atlas ? standInMaterial(atlas, MIN_PX) : null;
    if (bbMat) bbMat.uniforms.uT.value = atlas.texture;
    const billboards = new THREE.Mesh(bbGeo, bbMat || new THREE.MeshBasicMaterial({ visible: false }));
    billboards.name = "real-crowd:stand-ins";
    billboards.frustumCulled = false;
    group.add(billboards);

    const frustum = new THREE.Frustum(), pv = new THREE.Matrix4(), sphere = new THREE.Sphere();
    const seen = (x, y, z, r = 1.6) => { sphere.center.set(x, y + 1, z); sphere.radius = r; return frustum.intersectsSphere(sphere); };
    //(the call runtime) ?simeye=1: who is "seen" is decided from the walker's own eyes (the cameras'
    // simEye), not from the camera that draws, so the crowd is the same in First person and in a Follow replay
    const simEye = new URLSearchParams(typeof location !== "undefined" ? location.search : "").get("simeye") === "1";
    const eyeCam = new THREE.PerspectiveCamera(55, 16 / 9, 0.15, 3000);
    const looker = () => (simEye ? eyeCam : camera);
    const visible = (x, z) => { const y = walk.height(x, z); return seen(x, y, z, 2) && looker().position.distanceTo(sphere.center) < 300; };
    const focus = { x: 0, z: 0 };
    const walker = { x: 0, z: 0, vx: 0, vz: 0, speed: 0 };
    let walkerSeen = false, walkerMetres = 0, walkerGait = 0, walkerHidden = false;
    function readWalker(dt) {
      const subj = layers.isOn(REAL_ROLES.walker) ? layers.get(REAL_ROLES.walker)?.actions?.subject?.() : null;
      if (!subj?.position) { walkerSeen = false; return null; }
      const { x, z } = subj.position;
      const k = dt > 0 && walkerSeen ? Math.min(1, dt * 10) : 1, inv = dt > 0 ? 1 / dt : 0;
      const jump = Math.abs(x - walker.x) > 3 || Math.abs(z - walker.z) > 3;
      if (walkerSeen && !jump) walkerMetres += Math.hypot(x - walker.x, z - walker.z);
      walker.vx += ((jump || !walkerSeen ? 0 : (x - walker.x) * inv) - walker.vx) * k;
      walker.vz += ((jump || !walkerSeen ? 0 : (z - walker.z) * inv) - walker.vz) * k;
      walker.speed = Math.hypot(walker.vx, walker.vz);
      walker.x = x; walker.z = z; walkerSeen = true;
      return walker;
    }
    const ctx = { focus, visible, signals: null, claims: null, busAt: null, vehicleNear: null, vehicleComing: null, walker: /** @type {any} */ (null), walkerSlot: 0 };
    let wanted = -1;
    const dist = new Float32Array(agents.length), order = [];
    const stats = { near: 0, far: 0, culled: 0, eyeHidden: 0, faded: 0, fadedNear: 0, blending: 0, dithered: 0, ditheredNear: 0, walkerDrawn: false };
    let farStart = FAR.start, farEnd = FAR.end;

    // a person's look, once: which figure, how tall, which colours (seeded by the crowd's own look, so replayable)
    const looks = new Map();
    function lookOf(a) {
      let v = looks.get(a.id);
      if (v && v.key === a.look.key) return v;
      v = figureLook(a.look, a.id, kinds);
      looks.set(a.id, v);
      return v;
    }

    function frame(dt) {
      if (stage.state.people !== wanted) { wanted = stage.state.people ?? PEOPLE.initial; crowd.setCount(wanted); }
      const w = stage.cameras?.mode !== "overview" && layers.isOn(REAL_ROLES.walker) ? layers.get(REAL_ROLES.walker)?.actions?.subject?.()?.position : null;
      const f = w ?? stage.controls.target;
      focus.x = f.x; focus.z = f.z;
      ctx.walker = readWalker(dt);
      // the crossing he stands on (from a step off the kerb), which the crowd holds for him as for its own
      const net = layers.isOn("real-roadnet") ? layers.get("real-roadnet").actions : null;
      // (his body on it, not a step from its kerb: standing at a corner, as he does on a call, held it for ever)
      ctx.walkerSlot = ctx.walker && net ? net.zebraAt(ctx.walker.x, ctx.walker.z, 0) : 0;
      ctx.signals = layers.isOn("real-signals") ? layers.get("real-signals").actions : null;
      const traffic = layers.isOn("real-traffic") ? layers.get("real-traffic").actions : null;
      ctx.claims = traffic ? traffic.claims() : null;
      ctx.busAt = traffic ? traffic.busAt : null;
      ctx.vehicleNear = traffic ? traffic.vehicleNear : null;
      ctx.vehicleComing = traffic ? traffic.vehicleComing : null;
      if (simEye) {
        const e = stage.cameras?.simEye?.();
        if (e) {
          eyeCam.aspect = camera.aspect;
          if (eyeCam.fov !== e.fov) eyeCam.fov = e.fov;
          eyeCam.updateProjectionMatrix();
          eyeCam.position.copy(e.pos); eyeCam.lookAt(e.target);
        }
      }
      const cam = looker();
      cam.updateMatrixWorld();
      frustum.setFromProjectionMatrix(pv.multiplyMatrices(cam.projectionMatrix, cam.matrixWorldInverse));
      const t0 = performance.now();
      crowd.step(dt, ctx);
      const t1 = performance.now();
      if (ctx.walker) walkerGait += ((ctx.walker.speed > 0.25 ? 1 : 0) - walkerGait) * Math.min(1, dt * 6);
      lastDt = dt;
      draw();
      // (milliseconds this frame: the crowd's step, and its drawing's preparation, for the report)
      timing.step = timing.step * 0.9 + (t1 - t0) * 0.1; timing.draw = timing.draw * 0.9 + (performance.now() - t1) * 0.1;
    }
    function draw() {
      const cx = camera.position.x, cy = camera.position.y, cz = camera.position.z;
      const first = stage.cameras?.mode === "first";
      order.length = 0;
      for (let i = 0; i < agents.length; i++) {
        const a = agents[i];
        dist[i] = Infinity;
        if (!a.active || a.life <= 0 || a.calmHidden) continue;
        a.y = walk.height(a.x, a.z);
        if (!seen(a.x, a.y, a.z)) continue;
        dist[i] = Math.hypot(a.x - cx, a.y + 0.9 - cy, a.z - cz);
        if (dist[i] < FAR.end + 2) order.push(i);
      }
      farEnd = FAR.end;
      if (order.length > NEAR_CAP) { order.sort((p, q) => dist[p] - dist[q]); farEnd = Math.max(30, dist[order[NEAR_CAP - 1]]); }
      farStart = farEnd - (FAR.end - FAR.start);
      if (bbMat) bbMat.uniforms.uLod.value.set(farStart, farEnd);
      pool.begin();
      spins.raw = spins.drawn = 0;
      let nb = 0;
      stats.near = stats.far = stats.culled = stats.eyeHidden = stats.faded = stats.fadedNear = stats.blending = 0;
      for (let i = 0; i < agents.length; i++) {
        const a = agents[i];
        if (!a.active || a.life <= 0 || a.calmHidden) continue;
        const d = dist[i];
        if (d === Infinity) { stats.culled++; continue; }
        let shown = a.life;
        if (first) {
          const t = Math.max(0, Math.min(1, (Math.hypot(a.x - cx, a.z - cz) - EYE.hidden) / (EYE.shown - EYE.hidden)));
          if (t < 0.5) stats.eyeHidden++;
          shown *= t * t * (3 - 2 * t);
        }
        if (shown <= 0.002) continue;
        const v = lookOf(a);
        const near = 1 - Math.max(0, Math.min(1, (d - farStart) / (farEnd - farStart)));
        if (near > 0 && d < farEnd + 1) {
          const vis = shown * near;
          // (measurement) a figure seen part-way: by his eyes, by life (a door), or in the far blend; none is a dither
          if (vis < 0.999) { stats.faded++; if (d < 10) stats.fadedNear++; if (near < 1) stats.blending++; }
          const talk = (a.state === "queue" || a.state === "wait") && a.id % 4 === 0 ? 1 : 0;
          const prev = shownYaw.get(a.id);
          let yaw = a.yaw;
          if (prev && prev.spawn === a.spawn) {
            const want = Math.atan2(Math.sin(a.yaw - prev.yaw), Math.cos(a.yaw - prev.yaw));
            const max = TURN * Math.max(lastDt, 1e-3);
            yaw = prev.yaw + Math.max(-max, Math.min(max, want));
            if (d < 30) { if (Math.abs(Math.atan2(Math.sin(a.yaw - prev.raw), Math.cos(a.yaw - prev.raw))) > 0.5) spins.raw++;
              if (Math.abs(yaw - prev.yaw) > 0.5) spins.drawn++; }
          }
          shownYaw.set(a.id, { yaw, raw: a.yaw, spawn: a.spawn });
          // (the planted foot stood on the ground under it within FLOOR_LOCK metres; further off a centimetre is not seen)
          const fig = pool.draw(a.id, v.kind, { x: a.x, y: a.y, z: a.z, yaw, scale: v.scale, dt: lastDt, floor: d < FLOOR_LOCK,
            // walk cycles done: the ground covered (the crowd's phase is 2 pi a 0.95 m) over this person's own stride
            phase: (a.phase * 0.95) / (2 * Math.PI * v.stride), gait: a.gait, clock: a.clock + a.id * 0.37,
            style: v.style, talk, tints: v.tints, tint: v.tint, vis });
          if (fig) { fig.root.name = `real-crowd:${a.id}`; stats.near++; }
        }
        if (near < 1 && bbMat) {
          const o = nb * 4, P = bb.aPos.array, I = bb.aInfo.array;
          P[o] = a.x; P[o + 1] = a.y; P[o + 2] = a.z; P[o + 3] = a.yaw;
          I[o] = v.kind; I[o + 1] = v.scale; I[o + 2] = a.gait > 0.5 ? 1 : 0; I[o + 3] = shown;
          nb++; stats.far++;
        }
      }
      // the walker, as one of the people, whenever the camera is outside him
      const wl = layers.isOn(REAL_ROLES.walker) ? layers.get(REAL_ROLES.walker)?.actions : null;
      const subj = wl?.subject?.();
      if (subj?.position && !walkerHidden && wl?.showModel) { wl.showModel(false); walkerHidden = true; }
      stats.walkerDrawn = false;
      if (subj?.position && !first && kinds.length) {
        const k = kinds[walkerKind];
        const scale = 1.76 / k.height;
        pool.draw("walker", walkerKind, { x: subj.position.x, y: subj.position.y, z: subj.position.z, yaw: Math.PI - subj.yaw,
          scale, phase: walkerMetres / ((k.stride?.walk || 1) * scale), gait: walkerGait, clock: walkerMetres * 0.1 + 3,
          tints: [lin("#2f3b52"), lin("#2a2a2e"), lin("#1b1b1b"), lin("#4a3428")], tint: [1, 1, 0, 0], vis: 1, shadow: false });
        stats.walkerDrawn = true;
      }
      pool.end();
      bbGeo.instanceCount = nb;
      billboards.visible = nb > 0;
      for (const a of Object.values(bb)) a.needsUpdate = true;
      if (bbMat) {
        const fov = THREE.MathUtils.degToRad(camera.fov);
        // the page's height, not the drawing buffer's: the same smallest size whatever the supersampling
        bbMat.uniforms.uViewH.value = renderer.getSize(new THREE.Vector2()).y / (2 * Math.tan(fov / 2));
      }
    }
    frame(0);

    const round = (v, n = 2) => +v.toFixed(n);
    const body = new THREE.Box3(), met = new THREE.Vector3();
    const record = a => {
      const e = crowd.edgeOf(a);
      // (x and z exact: a cell edge is a hair away)
      return { id: a.id, x: a.x, z: a.z, y: round(a.y ?? 0), state: a.state, edge: crowd.edges.indexOf(e), kind: e.kind,
        street: e.street || null, speed: round(a.gait * a.speed), slots: a.slots, waitingFor: a.state === "wait" ? "the walk signal" :
          a.state === "queue" ? "a bus" : "", look: a.look.key, age: a.look.age, spawn: a.spawn, life: round(a.life),
        figure: kinds[lookOf(a).kind]?.name ?? null, height: round(lookOf(a).height) };
    };
    return {
      actions: {
        sample: (limit = Infinity) => agents.filter(a => a.active).slice(0, limit).map(record),
        //the call rules' numbers this tick: people shown (seen from his eyes and drawn), the nearest of
        // them (m), people found on his own pavement this tick (dropped), dropped so far
        calmStats: () => crowd.calmStats(),
        //(the call runtime) the crowd's state in one string: how many are out and an FNV-1a hash of every
        // active person's id, place to the millimetre and state, for the replay's per-frame check against the call
        digest() {
          let h = 0x811c9dc5 >>> 0, n = 0;
          const mix = v => { h ^= v & 0xffff; h = Math.imul(h, 16777619) >>> 0; h ^= (v >>> 16) & 0xffff; h = Math.imul(h, 16777619) >>> 0; };
          for (const a of agents) {
            if (!a.active) continue;
            n++; mix(a.id); mix(Math.round(a.x * 1000)); mix(Math.round(a.z * 1000)); mix(a.state.charCodeAt(0));
          }
          return `${n}:${h.toString(16).padStart(8, "0")}`;
        },
        bodies: (x, z, r, out) => crowd.bodies(x, z, r, out),
        roadBodies: (x, z, r, out) => crowd.roadBodies(x, z, r, out),
        crosswalks: () => crowd.busy,
        crossings: n => crowd.crossings(n),
        personAt(x, z, r = 1.5) {
          let best = null, bd = r;
          for (const a of agents) { if (!a.active) continue; const d = Math.hypot(a.x - x, a.z - z); if (d < bd) { bd = d; best = a; } }
          return best ? record(best) : null;
        },
        // the person drawn as a figure named real-crowd:<id> (the hover card; i is kept for the old call)
        pick(name, i) { const id = Number(String(name).split(":")[1]); const a = agents[id]; return a?.active ? record(a) : null; },
        //(measurement) this frame's crowd for walk-capture --measure: the camera, every active person
        // [id, x, z, state], the fade counts, and the soles of everyone drawn as a figure within r metres
        measure(r = 30) {
          const c = camera.position, people = [], feet = [], contact = [];
          let standInsNear = 0;
          for (let i = 0; i < agents.length; i++) if (agents[i].active && dist[i] < 30 && dist[i] > farStart) standInsNear++;
          for (let i = 0; i < agents.length; i++) {
            const a = agents[i];
            if (!a.active) continue;
            people.push([a.id, +a.x.toFixed(3), +a.z.toFixed(3), a.state[0]]);
            if (dist[i] === Infinity || dist[i] > Math.min(r, farStart)) continue;
            const ft = pool.feet(a.id);
            // [id, left ankle xyz, left ball xyz, right ankle xyz, right ball xyz, gait]
            if (ft) feet.push([a.id, ...ft[0].map(v => +v.toFixed(4)), ...ft[1].map(v => +v.toFixed(4)), +a.gait.toFixed(3)]);
            // the planted sole against the ground under it (m), and whether it is standing (gait under 0.1)
            const g = pool.contact(a.id);
            if (g !== null) contact.push([a.id, +g.toFixed(4), a.gait < 0.1 ? 1 : 0]);
          }
          return { eye: [+c.x.toFixed(3), +c.y.toFixed(3), +c.z.toFixed(3)], people, feet,
            dithered: 0, ditheredNear: 0, faded: stats.faded, fadedNear: stats.fadedNear, blending: stats.blending, contact,
            spinsRaw: spins.raw, spinsDrawn: spins.drawn, standInsNear, otherStyle: 0,
            eyeHidden: stats.eyeHidden, figures: stats.near, standIns: stats.far };
        },
        // the hover card: the drawn person (a figure or a stand-in) a ray meets first, a body 0.6 m across and as tall
        // as the figure ({ record, distance }, or null)
        onRay(ray) {
          let best = null;
          for (let i = 0; i < agents.length; i++) {
            const a = agents[i];
            if (!a.active || a.life <= 0 || dist[i] === Infinity) continue;
            body.min.set(a.x - 0.3, a.y, a.z - 0.3); body.max.set(a.x + 0.3, a.y + lookOf(a).height, a.z + 0.3);
            if (!ray.intersectBox(body, met)) continue;
            const d = met.distanceTo(ray.origin);
            if (!best || d < best.distance) best = { record: record(a), distance: d };
          }
          return best;
        },
      },
      report: () => {
        const states = {};
        for (const a of agents) if (a.active) states[a.state] = (states[a.state] || 0) + 1;
        return { people: crowd.count, wanted: crowd.wanted, nearFocus: crowd.nearCount, radius: RADIUS, nearRadius: NEAR_RADIUS,
          near: stats.near, far: stats.far, culled: stats.culled, eyeHidden: stats.eyeHidden, faded: stats.faded, dithered: 0,
          walkerDrawn: stats.walkerDrawn, walkerModelShown: !walkerHidden, stepMs: +timing.step.toFixed(2), drawMs: +timing.draw.toFixed(2),
          figures: names, states, queues: crowd.queues().reduce((a, b) => a + b, 0),
          focus: [Math.round(focus.x), Math.round(focus.z)], graph: doc.counts, ...crowd.tally() };
      },
      update(dt) { frame(dt); },
      dispose() {
        const wl = layers.get(REAL_ROLES.walker)?.actions;
        if (walkerHidden) wl?.showModel?.(true);
        scene.remove(group);
        pool.dispose();
        quad.dispose(); bbGeo.dispose(); bbMat?.dispose(); atlas?.dispose();
      },
    };
  },
};
