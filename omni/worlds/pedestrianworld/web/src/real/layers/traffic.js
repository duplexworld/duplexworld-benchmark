// the real-traffic layer: the real Midtown's moving traffic. Today's engine (src/traffic/sim.js, the Intelligent
// Driver Model, no car ever into another, the box kept clear) drives the real road network (real-roadnet): cabs,
// cars, SUVs, vans, delivery trucks, police, ambulances, sanitation trucks, fire engines and city buses on the real
// lanes and one-way streets, at the city's 25 mph, stopping at the real signals (real-signals; with them off, the
// approaches take turns), stopping then going at the stop signs, giving way to the cars going round Columbus Circle,
// buses keeping to the bus lanes and stopping at the map's shelters, nobody else in a bus lane in its hours. People
// come first: no car drives onto a crossing someone is on (real-crowd's crosswalks, or the walker's), nor into anyone
// on the road. A closure (real-walk's) stops cars before it and they route round it.
//
//How many: the traffic slider (stage.state.traffic, 0 to 300, ?traffic=; was 80 to 300, the default now
// 0, config/world.yaml settings traffic, so Pedestrian world's streets are empty of cars unless asked) moving vehicles within 600 m of the focus
// (the walker in Follow and First person, else the camera's target), fewer where the map has fewer streets round it
// (one per 40 m of lane at most: in the Broadway corridor), placed anywhere on the first fill, then where
// nobody is looking; a vehicle stuck for 90 s where nobody sees it is taken away (a jam nobody watches), and cars
// reaching the map's edge drive off it. The map's still cars in a parking lane stay parked (real-cars); with the
// traffic moving, the others are left out.
//
// Drawing: today's models (vehicles/traffic.glb), one instanced mesh a kind near the camera, today's two stand-ins
// beyond, soft blob shadows; each vehicle on the ground under it, or over it on a viaduct, pitched with the slope.
//
//Actions: sample every vehicle (kind, link, lane, speed, what it waits for, where); claims the zebras a car is on
// or about to reach (the crowd reads them); busAt(id) a bus standing at that stop; vehicleNear(x, z, r) is a body that
// close (the crowd, at the kerb); vehicleAt(x, z, r) the nearest one; onRay(ray) the drawn one a ray meets first (the
//hover card); entries junction entries lately (node, group, time); clearAlong(pts, halfWidth) takes the vehicles on a
// way away (N27, a task's street actors: real-actors, whose bodies are on the road for the engine's guard too).
//report: moving, near, byKind, buses, busesAtStops, exits, takenAway (stuck where nobody saw them), drawn, target,
// focus, waits (what the stopped wait for).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadGround, url } from "../data.js";
import { kindGeometries, standInGeometry, blobTexture } from "../model-geometry.js";
import { tintMaterial } from "./things.js";
import { createSim, PEOPLE_LEVEL_M } from "../../traffic/sim.js";
import { KINDS, KIND_NAMES, BUS_SHARE, chooser, bodyColour } from "../../traffic/kinds.js";
import { TRAFFIC } from "../../core/settings.js";
import { REAL_ROLES } from "../roles.js";
import { SEED as REPLAY_SEED } from "../../core/replayable.js";
import { seeded, lifeSeed } from "../seeded.js";

export const SPEED_LIMIT = 11.176; // 25 mph, New York City's limit unless posted otherwise, in m/s
const RADIUS = 600;     // metres round the focus where the traffic is
const DETAIL = 170;     // full models within this distance of the camera, stand-ins beyond
const UNSEEN = 900;     // beyond this distance from the camera nobody sees a car come or go
const OUTER = 220;      // beyond this distance from the focus, cars are slowly swapped for nearer ones
const STUCK = 90;       // seconds a vehicle may stand where nobody sees it (or far from the camera) before it is taken away
const STUCK_FAR = 120;  // metres from the camera: a jam this far off clears when stuck, seen or not
const BEHIND_ACTOR = 8;  // (P5, N21) seconds a vehicle may stand nose to tail behind a task's street actor that stays (a
                         // bus at its stop) before it is taken away, seen or not: a driver would pull out round it, the
                         // engine cannot, so it waited there for ever and the M42 behind it never pulled in
const STEP = 1 / 30;    // longest simulation step, seconds
const LANE_PER_CAR = 40; // at most one moving vehicle per this many metres of lane round the focus, so the thin corridor
                         // (Columbus Circle, Union Square: a few streets the map has) does not jam at the top lever
const SEED = 1313;
const BRAKING = 2.8;    // m/s2, the engine's comfortable braking (src/traffic/sim.js BRAKE)
const CAP = 640;        // instances a mesh

export const realTrafficLayer = {
  id: "real-traffic",
  needs: ["real-roadnet"],
  label: "Moving traffic",
  async build({ stage, layers }) {
    const { scene, camera, controls } = stage;
    const net = layers.get("real-roadnet").actions.net();
    const [ground, gltf] = await Promise.all([loadGround(), new GLTFLoader().loadAsync(url("models/vehicles/traffic.glb")).catch(() => null)]);
    const rnd = seeded(lifeSeed(SEED, REPLAY_SEED)); // ?seed= (test mode) gives another, repeatable traffic
    const spec = Object.fromEntries(KIND_NAMES.map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], vmax: KINDS[k].vmax, accel: KINDS[k].accel, bus: !!KINDS[k].bus }]));
    const sim = createSim(net, { rnd, kinds: { spec }, crosswalks: net.slots, speedLimit: SPEED_LIMIT });
    const pickMoving = chooser("moving");

    // ---- drawing: today's models and stand-ins ------------------------------------------------------------------------
    const group = new THREE.Group();
    group.name = "real-traffic";
    const material = tintMaterial("real-traffic");
    const meshes = new Map();
    for (const [kind, geo] of kindGeometries(gltf)) {
      const mesh = new THREE.InstancedMesh(geo, material, CAP);
      mesh.name = `real-traffic:${kind}`;
      mesh.userData.kind = kind;
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      meshes.set(kind, { mesh, n: 0, items: [] });
    }
    const stand = [false, true].map(tall => {
      const mesh = new THREE.InstancedMesh(standInGeometry(tall), material, CAP);
      mesh.name = tall ? "real-traffic:stand-in-tall" : "real-traffic:stand-in";
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      return { mesh, n: 0, items: [] };
    });
    const blobTex = blobTexture();
    const blobs = new THREE.InstancedMesh(new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({
      map: blobTex, transparent: true, depthWrite: false, fog: true, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8,
    }), CAP * 2);
    blobs.name = "real-traffic:shadows";
    blobs.frustumCulled = false;
    blobs.renderOrder = 1;
    blobs.count = 0;
    group.add(blobs);
    scene.add(group);
    const colourOf = v => v.col || (v.col = new THREE.Color(KINDS[v.kind].tinted ? bodyColour(v.tint) : KINDS[v.kind].standIn || "#ffffff"));

    // ---- focus, density and who sees what -----------------------------------------------------------------------------
    const focus = new THREE.Vector3();
    const walkerAt = () => (layers.isOn(REAL_ROLES.walker) ? layers.get(REAL_ROLES.walker)?.actions?.subject?.()?.position ?? null : null);
    function focusNow() {
      const w = stage.cameras?.mode !== "overview" ? walkerAt() : null;
      return focus.copy(w ?? controls.target);
    }
    const frustum = new THREE.Frustum(), pv = new THREE.Matrix4(), sphere = new THREE.Sphere();
    const seen = (x, y, z, r) => { sphere.center.set(x, y + 1.5, z); sphere.radius = r; return frustum.intersectsSphere(sphere); };
    const camDist = (x, y, z) => Math.hypot(x - camera.position.x, z - camera.position.z, camera.position.y - y);
    const unseen = (x, z) => { const y = ground.at(x, z); return camDist(x, y, z) > UNSEEN || !seen(x, y, z, 12); };

    let moving = -1, filled = false, target = 0, takenAway = 0; // (how many were taken away stuck, the report)
    // the lane metres within RADIUS of a point (by each segment's middle), worked out once per 50 m cell
    const capacity = new Map();
    function laneMetres(x, z) {
      const key = `${Math.round(x / 50)},${Math.round(z / 50)}`;
      if (!capacity.has(key)) {
        let t = 0;
        for (const e of net.edges) for (let k = 0; k < e.px.length - 1; k++) {
          if (Math.hypot((e.px[k] + e.px[k + 1]) / 2 - x, (e.pz[k] + e.pz[k + 1]) / 2 - z) < RADIUS) t += (e.cum[k + 1] - e.cum[k]) * e.lanes.length;
        }
        capacity.set(key, t);
      }
      return capacity.get(key);
    }
    const near = [];
    // nobody within a car's length of a new car's place (people on a crossing, or the walker)
    const someoneNear = (x, z) => bodies(x, z, 7, spawnBodies) > 0;
    const spawnBodies = new Float32Array(3);
    const nearWhere = (x, z) => {
      const d = Math.hypot(x - focus.x, z - focus.z);
      return d <= RADIUS && rnd() < Math.exp(-Math.max(0, d - 60) / 160) && (!filled || unseen(x, z)) && !someoneNear(x, z);
    };
    function populate(dt) {
      target = Math.min(moving, Math.floor(laneMetres(focus.x, focus.z) / LANE_PER_CAR));
      near.length = 0;
      let buses = 0;
      const standsAt = actorsNow()?.standsAt;
      for (const v of sim.vehicles) {
        const d = Math.hypot(v.x - focus.x, v.z - focus.z);
        v.focusD = d;
        if (standsAt && v.stuck > BEHIND_ACTOR && standsAt(v.x + v.dx * (v.L / 2 + 2.5), v.z + v.dz * (v.L / 2 + 2.5), 1.5)) { v.gone = true; takenAway++; }
        else if ((v.stuck > STUCK || d > RADIUS + 150) && (unseen(v.x, v.z) || (v.stuck > STUCK && camDist(v.x, v.y ?? 0, v.z) > STUCK_FAR))) { v.gone = true; if (v.stuck > STUCK) takenAway++; }
        else if (d <= RADIUS && d > OUTER && rnd() < dt * 0.1 && unseen(v.x, v.z)) v.gone = true;
      }
      //
      const noBuses = !!actorsNow()?.signedBuses?.();
      if (noBuses) for (const v of sim.vehicles) if (v.bus) v.gone = true;
      for (let i = sim.vehicles.length - 1; i >= 0; i--) if (sim.vehicles[i].gone) sim.remove(sim.vehicles[i]);
      for (const v of sim.vehicles) if (v.focusD <= RADIUS) { near.push(v); if (v.bus) buses++; }
      if (near.length > target) {
        near.sort((a, b) => (+unseen(b.x, b.z) - +unseen(a.x, a.z)) || b.focusD - a.focusD);
        for (let i = 0; i < Math.min(30, near.length - target); i++) if (unseen(near[i].x, near[i].z) || !filled) sim.remove(near[i]);
      }
      const missing = target - near.length, busTarget = noBuses ? 0 : Math.round(target * BUS_SHARE);
      for (let n = filled ? Math.min(missing, 6) : missing; n > 0; n--) {
        const kind = buses < busTarget && rnd() < 0.5 ? "bus" : pickMoving(rnd());
        if (sim.spawn(kind, nearWhere, filled ? 16 : 200) && kind === "bus") buses++;
      }
      filled = true;
    }

    // ---- what the engine reads each step ------------------------------------------------------------------------------
    const signals = () => (layers.isOn("real-signals") ? layers.get("real-signals").actions : null);
    const lightNow = { go: false, amber: false, remaining: 0 };
    let sig = null;
    //a signal kept at the map's edge for the look of the scenery (network.json nodes marked
    // scenery: the roads it stopped traffic for were cut away with the map outside) cycles its heads, but traffic,
    // which has nothing there to give way to, drives through it
    const scenery = new Set(net.nodes.filter(n => n.scenery).map(n => n.id));
    const light = (node, group) => {
      if (scenery.has(node)) return null;
      const l = sig.light(node, group);
      if (!l) return null;
      lightNow.go = l.go; lightNow.amber = l.amber; lightNow.remaining = l.remaining;
      return lightNow;
    };
    // the crossings in use: the crowd's (stage 3), else only the walker's when he stands on one
    const walkerOnly = new Uint16Array(net.slots);
    let walkerSlot = 0, walkerHold = 0;
    function busyNow(dt) {
      const crowd = layers.isOn("real-crowd") ? layers.get("real-crowd")?.actions?.crosswalks?.() : null;
      if (crowd) return crowd;
      if (walkerSlot) walkerOnly[walkerSlot] = 0;
      const p = walkerAt();
      // (when his body is on the crossing, not when he stands at its kerb: a walker waiting at a corner, as he
      // does on a call, held the crossing and locked the junction for ever)
      const slot = p ? net.zebraAt(p.x, p.z, 0) : 0;
      if (slot) { walkerSlot = slot; walkerHold = 1; } else if (walkerHold > 0) walkerHold -= dt;
      if (walkerHold > 0 && walkerSlot) walkerOnly[walkerSlot] = 1;
      return walkerOnly;
    }
    // people on the road for the engine's guard: the crowd's (stage 4) and the walker; N27: and a task's street actors
    // (real-actors: their bodies, and a siren's way ahead kept clear)
    const actorsNow = () => (layers.isOn("real-actors") ? layers.get("real-actors")?.actions : null);
    function bodies(x, z, r, out) {
      const crowd = layers.isOn("real-crowd") ? layers.get("real-crowd")?.actions : null;
      let n = crowd?.roadBodies ? crowd.roadBodies(x, z, r, out) : 0;
      const p = walkerAt();
      if (p && n < out.length / 3 && Math.abs(p.x - x) < r && Math.abs(p.z - z) < r) { out[n * 3] = p.x; out[n * 3 + 1] = p.z; out[n * 3 + 2] = 0.3; n++; }
      const actors = actorsNow();
      if (actors?.roadBodies && n < out.length / 3) n = actors.roadBodies(x, z, r, out, n);
      return n;
    }
    const env = { now: 0, light: /** @type {any} */ (null), vanish: unseen, busy: /** @type {Uint16Array | null} */ (null), bodies };
    let hourAt = -1;

    // ---- drawing each frame -------------------------------------------------------------------------------------------
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), qp = new THREE.Quaternion(), p3 = new THREE.Vector3(), sc = new THREE.Vector3();
    const up = new THREE.Vector3(0, 1, 0), side = new THREE.Vector3(1, 0, 0);
    const drawn = { detail: 0, standIn: 0, culled: 0 };
    const liftOf = v => {
      if (v.turn) { const a = v.e.lift[1], b = v.turn.to.lift[0]; return a + (b - a) * Math.min(1, v.turn.u / v.turn.q.len); }
      const e = v.e;
      return e.lift[0] + (e.lift[1] - e.lift[0]) * Math.max(0, Math.min(1, v.s / e.len));
    };
    function put(v) {
      const size = KINDS[v.kind].size, lift = liftOf(v);
      const y = ground.at(v.x, v.z) + lift;
      v.y = y;
      if (!seen(v.x, y, v.z, size[1] / 2 + 1)) { drawn.culled++; return; }
      // pitched with the slope under it, front to back
      const hf = ground.at(v.x + v.dx * size[1] / 2, v.z + v.dz * size[1] / 2), hb = ground.at(v.x - v.dx * size[1] / 2, v.z - v.dz * size[1] / 2);
      const pitch = Math.atan2(hb - hf, size[1]) * (lift > 0 ? 0 : 1) + Math.max(-0.03, Math.min(0.03, -v.acc * 0.007));
      q.setFromAxisAngle(up, Math.atan2(v.dx, v.dz));
      q.multiply(qp.setFromAxisAngle(side, pitch));
      const k = meshes.get(v.kind);
      if (k && camDist(v.x, y, v.z) < DETAIL) {
        if (k.n < CAP) { m4.compose(p3.set(v.x, y, v.z), q, sc.set(1, 1, 1)); k.mesh.setMatrixAt(k.n, m4); k.mesh.setColorAt(k.n, colourOf(v)); k.items[k.n++] = v; drawn.detail++; }
      } else {
        const s = stand[size[2] > 2.4 ? 1 : 0];
        if (s.n < CAP) { m4.compose(p3.set(v.x, y, v.z), q, sc.set(size[0], size[2], size[1])); s.mesh.setMatrixAt(s.n, m4); s.mesh.setColorAt(s.n, colourOf(v)); s.items[s.n++] = v; drawn.standIn++; }
      }
      if (blobs.count < blobs.instanceMatrix.count) {
        m4.compose(p3.set(v.x, y + 0.04, v.z), q, sc.set(size[0] + 0.7, 1, size[1] + 0.9));
        blobs.setMatrixAt(blobs.count++, m4);
      }
    }
    function draw() {
      for (const k of meshes.values()) k.n = 0;
      stand[0].n = stand[1].n = 0;
      blobs.count = 0;
      drawn.detail = drawn.standIn = drawn.culled = 0;
      for (const v of sim.vehicles) put(v);
      for (const k of [...meshes.values(), ...stand]) {
        k.mesh.count = k.n;
        k.items.length = k.n;
        k.mesh.visible = k.n > 0;
        k.mesh.instanceMatrix.needsUpdate = true;
        if (k.mesh.instanceColor) k.mesh.instanceColor.needsUpdate = true;
      }
      blobs.visible = blobs.count > 0;
      blobs.instanceMatrix.needsUpdate = true;
    }

    // where the vehicles are this frame, in 16 m cells (vehicleNear); those on a deck (Park Avenue's viaduct) are
    // over the people walking below, not among them, so the crowd never waits for them
    const NEAR_CELL = 16, nearCells = new Map();
    function hashVehicles() {
      for (const l of nearCells.values()) l.length = 0;
      for (const v of sim.vehicles) {
        if (liftOf(v) >= PEOPLE_LEVEL_M) continue;
        const k = Math.floor(v.x / NEAR_CELL) * 100003 + Math.floor(v.z / NEAR_CELL);
        let l = nearCells.get(k);
        if (!l) nearCells.set(k, l = []);
        l.push(v);
      }
    }
    function frame(dt) {
      if (stage.state.traffic !== moving) moving = stage.state.traffic ?? TRAFFIC.initial;
      focusNow();
      camera.updateMatrixWorld();
      frustum.setFromProjectionMatrix(pv.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
      sig = signals();
      if (sig) { const h = Math.floor(sig.hour() * 60); if (h !== hourAt) { hourAt = h; net.setHour(sig.hour()); } }
      env.light = sig ? light : null;
      env.busy = busyNow(dt);
      for (let left = dt; left > 1e-6; left -= STEP) { env.now = sig ? sig.now() : env.now + Math.min(STEP, left); sim.step(Math.min(STEP, left), env); }
      populate(dt);
      hashVehicles();
      draw();
    }
    frame(0);

    const round = (x, n = 2) => +x.toFixed(n);
    const tally = list => list.reduce((o, v) => { o[v.kind] = (o[v.kind] || 0) + 1; return o; }, {});
    const local = new THREE.Ray(), body = new THREE.Box3(), met = new THREE.Vector3();
    const record = v => ({
      id: v.id, kind: v.kind, x: round(v.x), z: round(v.z), y: round(v.y ?? 0), dx: round(v.dx, 3), dz: round(v.dz, 3),
      speed: round(v.v), length: v.L, width: v.W, bus: v.bus,
      ...(v.turn ? { link: v.turn.to.id, turning: v.turn.type, node: v.turn.node, from: v.e.id, fromLane: v.turn.fromLane }
        : { link: v.e.id, lane: v.lane, along: round(v.s, 1), use: v.e.laneUse[v.lane] }),
      next: v.next ? v.next.m.to.id : null, nextLane: v.next ? v.next.toLane : null,
      street: v.turn ? v.turn.to.name : v.e.name, waitingFor: v.v < 0.3 ? v.waitFor || "the car ahead" : "", stop: v.dwell > 0 ? v.atStop : null,
      // a lane it is moving over to, and whether it waits for a safe gap there
      changing: !v.turn && v.wantLane !== v.lane ? { to: v.wantLane, waitingForGap: !!v.gapWait } : null,
    });
    return {
      actions: {
        sample: () => sim.vehicles.map(record),
        claims: () => sim.claims,
        busAt: id => sim.busAt(id),
        entries: () => sim.entries.map(e => ({ node: e.node, group: e.axis, t: e.t, id: e.id })),
        // is any vehicle's body within r of (x, z)? (the crowd, each step: a 16 m grid of where they are this frame)
        vehicleNear(x, z, r = 4, minSpeed = -1, trafficOnly = false) { // (minSpeed: only vehicles moving faster; N27:
          // trafficOnly, the moving traffic alone, not a task's street actors)
          const ci = Math.floor(x / NEAR_CELL), ck = Math.floor(z / NEAR_CELL);
          for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
            const list = nearCells.get((ci + di) * 100003 + ck + dk);
            if (!list) continue;
            for (const v of list) {
              if (v.v <= minSpeed) continue;
              const dx = x - v.x, dz = z - v.z;
              const along = Math.abs(dx * v.dx + dz * v.dz), side = Math.abs(-dx * v.dz + dz * v.dx);
              if (along < v.L / 2 + r && side < v.W / 2 + r) return true;
            }
          }
          return !trafficOnly && !!actorsNow()?.bodyNear?.(x, z, r, minSpeed); // (N27: a task's street actor too)
        },
        // is a vehicle coming at (x, z) too close to stop for someone stepping out there? (moving, the point in its
        // path: within its width and a metre, ahead of it nearer than its stopping distance at the engine's
        // comfortable braking and a margin: the crowd, at every step onto a crossing)
        vehicleComing(x, z, margin = 2) {
          const ci = Math.floor(x / NEAR_CELL), ck = Math.floor(z / NEAR_CELL);
          for (let di = -2; di <= 2; di++) for (let dk = -2; dk <= 2; dk++) {
            const list = nearCells.get((ci + di) * 100003 + ck + dk);
            if (!list) continue;
            for (const v of list) {
              if (v.v < 0.5) continue;
              const dx = x - v.x, dz = z - v.z;
              const along = dx * v.dx + dz * v.dz, side = Math.abs(-dx * v.dz + dz * v.dx);
              if (along > 0 && side < v.W / 2 + 1.0 && along - v.L / 2 < (v.v * v.v) / (2 * BRAKING) + margin) return true;
            }
          }
          return !!actorsNow()?.bodyComing?.(x, z, margin); // (N27: a task's street actor too)
        },
        // N27: take away the vehicles on a way (a task's street actor's body, or a siren's whole way): any whose body
        // comes within halfWidth of the polyline [[x, z], ...]; -> how many were taken
        clearAlong(pts, halfWidth = 2) {
          let n = 0;
          const off = (x, z) => {
            let best = Infinity;
            for (let k = 0; k + 1 < pts.length; k++) {
              const [ax, az] = pts[k], [bx, bz] = pts[k + 1], dx = bx - ax, dz = bz - az, L2 = dx * dx + dz * dz || 1e-9;
              const t = Math.max(0, Math.min(1, ((x - ax) * dx + (z - az) * dz) / L2));
              best = Math.min(best, Math.hypot(x - ax - t * dx, z - az - t * dz));
            }
            return best;
          };
          for (const v of [...sim.vehicles]) {
            // (its front, middle and back)
            const near = [-0.5, 0, 0.5].some(f => off(v.x + v.dx * v.L * f, v.z + v.dz * v.L * f) < halfWidth + v.W / 2);
            if (near) { sim.remove(v); n++; }
          }
          hashVehicles();
          return n;
        },
        vehicleAt(x, z, r = 4) {
          let best = null, bestD = r;
          for (const v of sim.vehicles) { const d = Math.hypot(v.x - x, v.z - z); if (d < bestD) { bestD = d; best = v; } }
          return best ? record(best) : null;
        },
        // the hover card: the drawn vehicle a ray meets first, its body a box on the ground ({ record, distance }, or null)
        onRay(ray) {
          let best = null;
          for (const k of [...meshes.values(), ...stand]) for (let i = 0; i < k.mesh.count; i++) {
            const v = k.items[i], ox = ray.origin.x - v.x, oz = ray.origin.z - v.z, d = ray.direction;
            local.origin.set(ox * v.dx + oz * v.dz, ray.origin.y - v.y, -ox * v.dz + oz * v.dx);
            local.direction.set(d.x * v.dx + d.z * v.dz, d.y, -d.x * v.dz + d.z * v.dx);
            body.min.set(-v.L / 2, 0, -v.W / 2); body.max.set(v.L / 2, KINDS[v.kind].size[2], v.W / 2);
            if (!local.intersectBox(body, met)) continue;
            const dist = met.distanceTo(local.origin);
            if (!best || dist < best.distance) best = { record: record(v), distance: dist };
          }
          return best;
        },
        // the vehicle drawn as instance i of a mesh (by its name)
        pick(name, i) { const k = [...meshes.values(), ...stand].find(q => q.mesh.name === name); const v = k?.items[i]; return v ? record(v) : null; },
      },
      report: () => ({
        moving: sim.vehicles.length, near: sim.vehicles.filter(v => Math.hypot(v.x - focus.x, v.z - focus.z) <= RADIUS).length,
        target, asked: moving, radius: RADIUS, byKind: tally(sim.vehicles), buses: sim.vehicles.filter(v => v.bus).length,
        busesAtStops: sim.vehicles.filter(v => v.bus && v.dwell > 0).length, exits: sim.exits, takenAway, drawn: { ...drawn },
        focus: [Math.round(focus.x), Math.round(focus.z)], speedLimit: SPEED_LIMIT,
        waits: sim.vehicles.reduce((o, v) => { if (v.v < 0.3) { const w = v.waitFor || "the car ahead"; o[w] = (o[w] || 0) + 1; } return o; }, {}),
      }),
      update(dt) { frame(dt); },
      dispose() {
        scene.remove(group);
        group.traverse(o => { const m = /** @type {any} */ (o); if (m.isInstancedMesh) m.dispose(); });
        for (const k of meshes.values()) k.mesh.geometry.dispose();
        for (const s of stand) s.mesh.geometry.dispose();
        material.dispose();
        blobTex.dispose();
      },
    };
  },
};
