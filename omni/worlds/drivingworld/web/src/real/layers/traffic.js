// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/layers/traffic.js; adapted for California (below).
// The traffic layer: the Bay Area's moving traffic. NYC World's engine (src/traffic/sim.js, the Intelligent Driver
// Model, no car ever into another, the box kept clear) drives the road network's window (roadnet): cars, SUVs,
// hatchbacks, vans, pickups, delivery trucks and a few police cars, ambulances, sanitation trucks and fire engines, on
// the real lanes and one-way streets at each road's posted speed (65 mph on the freeways where it is posted), over
// the bridges' decks at their real heights, stopping at the signals (signals; with them off, the approaches take
// turns), stopping then going at the stop signs, the ramps giving way where they join a freeway. People come first:
// no car drives onto a crossing someone is on (the crowd's crosswalks, or the walker's), nor into anyone on the road.
// A closure (walk's) stops cars before it and they route round it.
//
// C06, what California changes: its mix (NYC World's kinds without New York's yellow cabs and the buses, which
// California's moving traffic does not have), each kind's top speed (a three-axle truck at California's 55 mph,
// Vehicle Code 22406), a radius of 700 m round the focus (the freeways are fast), the window of the network moving
// with the focus (the vehicles on links it keeps carry on, roadnet's version), new vehicles placed only on links
// near the focus, and heights from each link's own (a bridge's deck, a tunnel) or the ground under it.
//
// How many: the traffic slider (stage.state.traffic, 0 to 300, default 80, ?traffic=) moving vehicles within RADIUS of the focus,
// fewer where the map has fewer roads (one per 40 m of lane at most), placed anywhere on the first fill, then where
// nobody is looking; a vehicle stuck for 90 s where nobody sees it is taken away, and cars reaching the window's edge
// drive off it. With the traffic moving, the map's still cars are left out (cars: they stand in driving lanes).
//
// Drawing: NYC World's models (vehicles/traffic.glb, Kenney's Car Kit restyled), one instanced mesh a kind near the
// camera, NYC World's two stand-ins beyond, soft blob shadows; each vehicle at its link's height, pitched with the
// slope. With ?upgrade=vehicles (real/vehicle_look.js): the real models, one instanced mesh a model (two models for the
// common kinds, each vehicle's from its id), number plates front and back within PLATE_REACH, the brake lamps lit while
//a vehicle brakes or stands, and the beacons of an emergency vehicle running with its siren flashing (sirens).
//
//Actions: sample every vehicle (kind, link, lane, speed, limit, what it waits for, where); claims the zebras a car
// is on or about to reach (the crowd reads them); vehicleNear(x, z, r, minSpeed?, y?), vehicleComing(x, z, margin?, y?)
// (with y, only vehicles on that level: nobody under a viaduct waits for its cars),
//vehicleAt(x, z, r), onRay(ray) the drawn one a ray meets first (the hover card), pick(name, i), entries.
//report: moving, near, target, byKind, exits, drawn, focus, waits, window (links), rehomed, dropped.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { url } from "../data.js";
import { geometries, tintMaterial } from "./things.js";
import { createSim } from "../../traffic/sim.js";
import { KINDS, bodyColour, mixChooser } from "../../traffic/kinds.js";
import { TRAFFIC } from "../../core/settings.js";
import { SEED as REPLAY_SEED } from "../../core/replayable.js";
import { seeded, lifeSeed } from "../seeded.js";
import { levelAt, liftAt, MPH } from "../roadnet.js";
import { REAL_VEHICLES, loadVehicleModel, vehicleVariants, variantOf, vehicleMaterial, realBodyColour, LAMP_CLOCK } from "../vehicle_look.js";
import { createPlates } from "../vehicle_plates.js";

const RADIUS = 700;     // metres round the focus where the traffic is (NYC World's 600, the freeways being fast)
const DETAIL = 170;     // full models within this distance of the camera, stand-ins beyond
const UNSEEN = 900;     // beyond this distance from the camera nobody sees a car come or go
const OUTER = 260;      // beyond this distance from the focus, cars are slowly swapped for nearer ones
const STUCK = 90;       // seconds a vehicle may stand where nobody sees it (or far from the camera) before it is taken away
const STUCK_FAR = 120;  // metres from the camera: a jam this far off clears when stuck, seen or not
const STEP = 1 / 30;    // longest simulation step, seconds
const LANE_PER_CAR = 40; // at most one moving vehicle per this many metres of lane round the focus
const SEED = 1306;
const BRAKING = 2.8;    // m/s2, the engine's comfortable braking (src/traffic/sim.js BRAKE)
const CAP = 640;        // instances a mesh
// California's moving mix: NYC World's moving shares without its yellow cabs and buses
const pickKind = mixChooser(/** @type {[string, number][]} */ (Object.entries(KINDS).filter(([k, v]) => v.moving > 0 && k !== "taxi" && !v.bus).map(([k, v]) => [k, v.moving])));
// each kind's top speed (mph): California's 55 mph for a truck of three axles or more (Vehicle Code 22406(a)); the
// rest have none under any limit the region posts
const TOP_MPH = { garbage: 55 };
const LEVEL_M = 3;      // a person and a vehicle this far apart in height are on different levels (a viaduct over a street)
const HELD_S = 2;       // C07: seconds a vehicle stands for a person in its way before that person makes room
const PLATE_REACH = 60; // ?upgrade=vehicles: metres from the camera within which the number plates are drawn
const EMERGENCY = new Set(["police", "ambulance", "firetruck"]);

export const trafficLayer = {
  id: "traffic",
  needs: ["roadnet"],
  label: "moving traffic",
  async build({ stage, layers }) {
    const { scene, camera } = stage;
    const roads = layers.get("roadnet").actions;
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? 0;
    const gltf = await (REAL_VEHICLES ? loadVehicleModel() : new GLTFLoader().loadAsync(url("models/vehicles/traffic.glb")).catch(() => null));
    const rnd = seeded(lifeSeed(SEED, REPLAY_SEED)); // ?seed= (test mode) gives another, repeatable traffic
    /** @type {Record<string, any>} */
    const spec = Object.fromEntries(Object.keys(KINDS).map(k => [k, { L: KINDS[k].size[1], W: KINDS[k].size[0], H: KINDS[k].size[2], vmax: KINDS[k].vmax,
      accel: KINDS[k].accel, bus: !!KINDS[k].bus, top: TOP_MPH[k] ? TOP_MPH[k] * MPH : undefined }]));
    let version = roads.version();
    const sim = createSim(roads.net(), { rnd, kinds: { spec }, crosswalks: layers.get("roadnet").actions.slots?.() ?? 0 });

    // ---- drawing: NYC World's models and stand-ins ---------------------------------------------------------------
    const group = new THREE.Group();
    group.name = "traffic";
    // (?upgrade=vehicles: the real models, lit; the far stand-ins keep the flat material)
    const material = REAL_VEHICLES ? vehicleMaterial("traffic", { lamps: true }) : tintMaterial("traffic");
    const standMaterial = REAL_VEHICLES ? tintMaterial("traffic") : material;
    const meshes = new Map();
    // (?upgrade=vehicles: every model of a kind its own mesh, "sedan", "sedan#1"; its lamps per instance)
    const models = REAL_VEHICLES ? [...vehicleVariants(gltf)].flatMap(([kind, list]) => list.map((geo, i) => [i ? `${kind}#${i}` : kind, kind, geo]))
      : [...geometries(gltf, "kind", false)].map(([kind, geo]) => [kind, kind, geo]);
    const variants = Object.fromEntries(models.map(([, kind]) => [kind, models.filter(m => m[1] === kind).length]));
    for (const [key, kind, geo] of models) {
      if (!KINDS[kind]) continue;
      if (REAL_VEHICLES) geo.setAttribute("aLamp", new THREE.InstancedBufferAttribute(new Float32Array(CAP * 2), 2));
      const mesh = new THREE.InstancedMesh(geo, material, CAP);
      mesh.name = `traffic:${key}`;
      mesh.userData.kind = kind;
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      meshes.set(key, { mesh, n: 0, items: [], lamp: geo.getAttribute("aLamp"), plates: geo.userData.plates ?? null });
    }
    const keyOf = v => v.model || (v.model = variants[v.kind] > 1 && variantOf(variants[v.kind], v.id) ? `${v.kind}#${variantOf(variants[v.kind], v.id)}` : v.kind);
    const plates = REAL_VEHICLES ? createPlates(CAP * 2) : null;
    if (plates) group.add(plates.mesh);
    let sirens = false; // (sirens: every emergency vehicle's beacons flashing; v.siren one vehicle's)
    const stand = [false, true].map(tall => {
      const mesh = new THREE.InstancedMesh(standInGeometry(tall), standMaterial, CAP);
      mesh.name = tall ? "traffic:stand-in-tall" : "traffic:stand-in";
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      return { mesh, n: 0, items: [] };
    });
    const blobTex = blobTexture(REAL_VEHICLES ? "28,28,30" : "74,53,80");
    const blobs = new THREE.InstancedMesh(new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({
      map: blobTex, transparent: true, depthWrite: false, fog: true, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8,
    }), CAP * 2);
    blobs.name = "traffic:shadows";
    blobs.frustumCulled = false;
    blobs.renderOrder = 1;
    blobs.count = 0;
    group.add(blobs);
    scene.add(group);
    const colourOf = v => v.col || (v.col = new THREE.Color(KINDS[v.kind].tinted ? (REAL_VEHICLES ? realBodyColour(v.tint) : bodyColour(v.tint)) : KINDS[v.kind].standIn || "#ffffff"));

    // ---- focus, density and who sees what -----------------------------------------------------------------------
    const focus = { x: 0, z: 0 };
    const walkerAt = () => (layers.isOn("walker") && stage.cameras?.mode !== "overview" && stage.cameras?.mode !== "fly"
      ? layers.get("walker")?.actions?.subject?.()?.position ?? null : null);
    const frustum = new THREE.Frustum(), pv = new THREE.Matrix4(), sphere = new THREE.Sphere();
    const seen = (x, y, z, r) => { sphere.center.set(x, y + 1.5, z); sphere.radius = r; return frustum.intersectsSphere(sphere); };
    const camDist = (x, y, z) => Math.hypot(x - camera.position.x, z - camera.position.z, camera.position.y - y);
    // who sees what decides where cars come and go, so it reads each car's link's own height (the build's), never
    // the ground tiles', which arrive when their fetches do: a replay places and takes away the same cars
    const unseen = (x, z, y) => camDist(x, y, z) > UNSEEN || !seen(x, y, z, 12);
    const levelOf = v => (v.turn ? levelAt(v.turn.to, v.turn.to.sIn) : levelAt(v.e, v.s));

    let moving = -1, filled = false, target = 0, takenAway = 0; // (C08: how many were taken away stuck, for the record)
    // the links near the focus (the spawn pool) and their lane metres, once per 50 m cell of the focus and window
    let nearKey = "", nearLinks = [], laneMetres = 0;
    function nearby() {
      const key = `${Math.round(focus.x / 50)},${Math.round(focus.z / 50)},${version}`;
      if (key === nearKey) return;
      nearKey = key;
      nearLinks = [];
      laneMetres = 0;
      for (const e of roads.net().edges) {
        let inside = 0;
        for (let k = 0; k < e.px.length - 1; k++) {
          if (Math.hypot((e.px[k] + e.px[k + 1]) / 2 - focus.x, (e.pz[k] + e.pz[k + 1]) / 2 - focus.z) < RADIUS) inside += e.cum[k + 1] - e.cum[k];
        }
        if (inside > 0) { nearLinks.push(e); laneMetres += inside * e.lanes.length; }
      }
    }
    const near = [];
    const someoneNear = (x, z) => bodies(x, z, 7, spawnBodies) > 0;
    const spawnBodies = new Float32Array(3);
    const nearWhere = (x, z, e, s) => {
      const d = Math.hypot(x - focus.x, z - focus.z);
      return d <= RADIUS && rnd() < Math.exp(-Math.max(0, d - 80) / 220) && (!filled || unseen(x, z, levelAt(e, s))) && !someoneNear(x, z);
    };
    function populate(dt) {
      nearby();
      target = Math.min(moving, Math.floor(laneMetres / LANE_PER_CAR));
      near.length = 0;
      for (const v of sim.vehicles) {
        const d = Math.hypot(v.x - focus.x, v.z - focus.z);
        v.focusD = d;
        if (v.ego) continue; // (C07: the driver's car is the car layer's, never taken away)
        const y = levelOf(v);
        if ((v.stuck > STUCK || d > RADIUS + 150) && (unseen(v.x, v.z, y) || (v.stuck > STUCK && camDist(v.x, y, v.z) > STUCK_FAR))) { v.gone = true; if (v.stuck > STUCK) takenAway++; }
        else if (d <= RADIUS && d > OUTER && rnd() < dt * 0.1 && unseen(v.x, v.z, y)) v.gone = true;
      }
      for (let i = sim.vehicles.length - 1; i >= 0; i--) if (sim.vehicles[i].gone) sim.remove(sim.vehicles[i]);
      for (const v of sim.vehicles) if (v.focusD <= RADIUS && !v.ego) near.push(v);
      if (near.length > target) {
        near.sort((a, b) => (+unseen(b.x, b.z, levelOf(b)) - +unseen(a.x, a.z, levelOf(a))) || b.focusD - a.focusD);
        for (let i = 0; i < Math.min(30, near.length - target); i++) if (unseen(near[i].x, near[i].z, levelOf(near[i])) || !filled) sim.remove(near[i]);
      }
      const missing = target - near.length;
      for (let n = filled ? Math.min(missing, 6) : missing; n > 0; n--) sim.spawn(pickKind(rnd()), nearWhere, filled ? 16 : 200, nearLinks);
      filled = true;
    }

    // ---- what the engine reads each step ------------------------------------------------------------------------
    const signals = () => (layers.isOn("signals") ? layers.get("signals").actions : null);
    const lightNow = { go: false, amber: false, remaining: 0 };
    let sig = null;
    const light = (node, grp) => {
      const l = sig.light(node, grp);
      if (!l) return null;
      lightNow.go = l.go; lightNow.amber = l.amber; lightNow.remaining = l.remaining;
      return lightNow;
    };
    // the crossings in use: the crowd's, else only the walker's when he stands on one
    const walkerOnly = new Uint16Array(Math.max(1, roads.slots?.() ?? 1));
    let walkerSlot = 0, walkerHold = 0;
    function busyNow(dt) {
      const crowd = layers.isOn("crowd") ? layers.get("crowd")?.actions?.crosswalks?.() : null;
      if (crowd) return crowd;
      if (walkerSlot) walkerOnly[walkerSlot] = 0;
      const p = walkerAt();
      const slot = p ? roads.zebraAt(p.x, p.z, 0.6) : 0;
      if (slot) { walkerSlot = slot; walkerHold = 1; } else if (walkerHold > 0) walkerHold -= dt;
      if (walkerHold > 0 && walkerSlot && walkerSlot < walkerOnly.length) walkerOnly[walkerSlot] = 1;
      return walkerOnly;
    }
    // people on the road for the engine's guard: the crowd's and the walker (with y, those on that level only)
    function bodies(x, z, r, out, y = null) {
      const crowd = layers.isOn("crowd") ? layers.get("crowd")?.actions : null;
      let n = crowd?.roadBodies ? crowd.roadBodies(x, z, r, out, y, LEVEL_M) : 0;
      const p = layers.isOn("walker") ? layers.get("walker")?.actions?.subject?.()?.position : null;
      const level = p && y != null ? Math.abs(p.y - y) <= LEVEL_M : true;
      if (p && level && n < out.length / 3 && Math.abs(p.x - x) < r && Math.abs(p.z - z) < r) { out[n * 3] = p.x; out[n * 3 + 1] = p.z; out[n * 3 + 2] = 0.3; n++; }
      return n;
    }
    // (C07: the ground's height where it has loaded, null where not: the engine's heights rule weighs a car on the
    // ground at the height it is drawn at)
    const groundKnown = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const env = { now: 0, light: /** @type {any} */ (null), vanish: (x, z, v) => unseen(x, z, levelOf(v)), busy: /** @type {Uint16Array | null} */ (null), bodies,
      groundAt: groundKnown };

    // ---- drawing each frame -------------------------------------------------------------------------------------
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), qp = new THREE.Quaternion(), p3 = new THREE.Vector3(), sc = new THREE.Vector3();
    const up = new THREE.Vector3(0, 1, 0), side = new THREE.Vector3(1, 0, 0);
    const drawn = { detail: 0, standIn: 0, culled: 0 };
    // where a vehicle stands: its link's own height (a deck, a tunnel), or the ground plus the link's lift there
    const yOf = (e, s, x, z) => { const l = liftAt(e, s); return l === null ? levelAt(e, s) : groundAt(x, z) + l; };
    function heightOf(v) {
      if (v.turn) {
        const a = yOf(v.e, v.e.sOut, v.x, v.z), b = yOf(v.turn.to, v.turn.to.sIn, v.x, v.z);
        return a + (b - a) * Math.min(1, v.turn.u / v.turn.q.len);
      }
      return yOf(v.e, v.s, v.x, v.z);
    }
    function put(v) {
      const size = KINDS[v.kind].size;
      const y = heightOf(v);
      v.y = y;
      if (!seen(v.x, y, v.z, size[1] / 2 + 1)) { drawn.culled++; return; }
      // pitched with the slope under it, front to back (the link's own heights where it has them)
      const e = v.turn ? v.turn.to : v.e, s = v.turn ? e.sIn : v.s;
      const hf = yOf(e, s + size[1] / 2, v.x + v.dx * size[1] / 2, v.z + v.dz * size[1] / 2);
      const hb = yOf(e, s - size[1] / 2, v.x - v.dx * size[1] / 2, v.z - v.dz * size[1] / 2);
      const pitch = Math.atan2(hb - hf, size[1]) + Math.max(-0.03, Math.min(0.03, -v.acc * 0.007));
      q.setFromAxisAngle(up, Math.atan2(v.dx, v.dz));
      q.multiply(qp.setFromAxisAngle(side, pitch));
      const k = meshes.get(REAL_VEHICLES ? keyOf(v) : v.kind);
      if (k && camDist(v.x, y, v.z) < DETAIL) {
        if (k.n < CAP) {
          m4.compose(p3.set(v.x, y, v.z), q, sc.set(1, 1, 1)); k.mesh.setMatrixAt(k.n, m4); k.mesh.setColorAt(k.n, colourOf(v));
          if (k.lamp) {
            // (the brake lamps while it slows harder than coasting or stands; the beacons with a phase of its own)
            k.lamp.setXY(k.n, v.acc < -0.6 || v.v < 0.3 ? 1 : 0, (v.siren ?? (sirens && EMERGENCY.has(v.kind))) ? 0.05 + 0.9 * ((v.id * 0.6180339) % 1) : 0);
            if (k.plates && camDist(v.x, y, v.z) < PLATE_REACH) plates.add(m4, k.plates, v.id);
          }
          k.items[k.n++] = v; drawn.detail++;
        }
      } else {
        const st = stand[size[2] > 2.4 ? 1 : 0];
        if (st.n < CAP) { m4.compose(p3.set(v.x, y, v.z), q, sc.set(size[0], size[2], size[1])); st.mesh.setMatrixAt(st.n, m4); st.mesh.setColorAt(st.n, colourOf(v)); st.items[st.n++] = v; drawn.standIn++; }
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
      plates?.begin();
      for (const v of sim.vehicles) if (!v.ego) put(v); else v.y = heightOf(v); // (C07: the car layer draws its own)
      for (const k of [...meshes.values(), ...stand]) {
        k.mesh.count = k.n;
        k.items.length = k.n;
        k.mesh.visible = k.n > 0;
        k.mesh.instanceMatrix.needsUpdate = true;
        if (k.mesh.instanceColor) k.mesh.instanceColor.needsUpdate = true;
        if (k.lamp) k.lamp.needsUpdate = true;
      }
      plates?.end();
      blobs.visible = blobs.count > 0;
      blobs.instanceMatrix.needsUpdate = true;
    }

    // where the vehicles are this frame, in 16 m cells (vehicleNear)
    const NEAR_CELL = 16, nearCells = new Map();
    function hashVehicles() {
      for (const l of nearCells.values()) l.length = 0;
      for (const v of sim.vehicles) {
        const k = Math.floor(v.x / NEAR_CELL) * 100003 + Math.floor(v.z / NEAR_CELL);
        let l = nearCells.get(k);
        if (!l) nearCells.set(k, l = []);
        l.push(v);
      }
    }
    function frame(dt) {
      if (stage.state.traffic !== moving) moving = stage.state.traffic ?? TRAFFIC.initial;
      // the window moved: the engine onto it, the vehicles on links it keeps carrying on
      if (roads.version() !== version) { version = roads.version(); sim.rebind(roads.net()); }
      const f = roads.focus();
      focus.x = f.x; focus.z = f.z;
      camera.updateMatrixWorld();
      frustum.setFromProjectionMatrix(pv.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
      sig = signals();
      env.light = sig ? light : null;
      env.busy = busyNow(dt);
      for (let left = dt; left > 1e-6; left -= STEP) { env.now = sig ? sig.now() : env.now + Math.min(STEP, left); sim.step(Math.min(STEP, left), env); }
      if (REAL_VEHICLES) LAMP_CLOCK.value = (LAMP_CLOCK.value + dt) % 3600; // (the drive's own seconds: a replay flashes the same)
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
      speed: round(v.v), length: v.L, width: v.W, height: KINDS[v.kind]?.size[2] ?? spec[v.kind]?.H ?? 1.5,
      ...(v.turn ? { link: v.turn.to.id, turning: v.turn.type, node: v.turn.node, from: v.e.id, fromLane: v.turn.fromLane }
        : { link: v.e.id, lane: v.lane, along: round(v.s, 1), use: v.e.laneUse[v.lane], group: v.e.axis, toNode: v.e.to,
          front: round(v.s + v.L / 2, 2), stopLine: v.e.sStop }),
      limit: round((v.turn ? v.turn.to : v.e).vmax, 3), limitMph: (v.turn ? v.turn.to : v.e).mph,
      level: round(v.turn ? levelAt(v.turn.to, v.turn.to.sIn) : levelAt(v.e, v.s)),
      ground: (l => l !== null && l < 2)(v.turn ? liftAt(v.turn.to, v.turn.to.sIn) : liftAt(v.e, v.s)),
      deck: (v.turn ? v.turn.to : v.e).deck, bridge: (v.turn ? v.turn.to : v.e).bridge,
      next: v.next ? v.next.m.to.id : null, nextLane: v.next ? v.next.toLane : null,
      street: (v.turn ? v.turn.to : v.e).name, waitingFor: v.v < 0.3 ? v.waitFor || "the car ahead" : "", ego: !!v.ego,
      closed: !!(v.turn ? v.turn.to : v.e).closed,
      //(the pilot tasks: the junction the driver's car last turned right on red at, after its full stop)
      ...(v.ego && v.rightOnRedNode != null ? { rightOnRedNode: v.rightOnRedNode } : {}),
    });
    return {
      actions: {
        // C11b: the engine onto the roads' window now, if it moved (the car's start, between frames: on a chunk the window
        // came in after the last frame and the car was placed on a link the engine did not have yet)
        rebind: () => { if (roads.version() !== version) { version = roads.version(); sim.rebind(roads.net()); } return version; },
        // C07: the engine itself, for the driver's car (src/real/layers/car.js), with the car's own figures as a kind
        sim: () => sim,
        addKind(name, k) { spec[name] = k; },
        heightOf: v => heightOf(v),
        // C07: the people holding a vehicle up for more than HELD_S (where they stand, where the vehicle is)
        heldBy: () => sim.vehicles.filter(v => v.waitFor === "a person in the way" && v.stuck > HELD_S && v.personAt).map(v => [v.personAt[0], v.personAt[1], v.x, v.z]),
        sample: () => sim.vehicles.map(record),
        claims: () => sim.claims,
        entries: () => sim.entries.map(e => ({ node: e.node, group: e.axis, t: e.t, id: e.id })),
        vehicleNear(x, z, r = 4, minSpeed = -1, y = null) {
          const ci = Math.floor(x / NEAR_CELL), ck = Math.floor(z / NEAR_CELL);
          for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) {
            const list = nearCells.get((ci + di) * 100003 + ck + dk);
            if (!list) continue;
            for (const v of list) {
              if (v.v <= minSpeed || (y != null && Math.abs(levelOf(v) - y) > LEVEL_M)) continue;
              const dx = x - v.x, dz = z - v.z;
              const along = Math.abs(dx * v.dx + dz * v.dz), sd = Math.abs(-dx * v.dz + dz * v.dx);
              if (along < v.L / 2 + r && sd < v.W / 2 + r) return true;
            }
          }
          return false;
        },
        // is a vehicle coming at (x, z) too close to stop for someone stepping out there? (NYC World's)
        vehicleComing(x, z, margin = 2, y = null) {
          const ci = Math.floor(x / NEAR_CELL), ck = Math.floor(z / NEAR_CELL);
          for (let di = -2; di <= 2; di++) for (let dk = -2; dk <= 2; dk++) {
            const list = nearCells.get((ci + di) * 100003 + ck + dk);
            if (!list) continue;
            for (const v of list) {
              if (v.v < 0.5 || (y != null && Math.abs(levelOf(v) - y) > LEVEL_M)) continue;
              const dx = x - v.x, dz = z - v.z;
              const along = dx * v.dx + dz * v.dz, sd = Math.abs(-dx * v.dz + dz * v.dx);
              if (along > 0 && sd < v.W / 2 + 1.0 && along - v.L / 2 < (v.v * v.v) / (2 * BRAKING) + margin) return true;
            }
          }
          return false;
        },
        vehicleAt(x, z, r = 4) {
          let best = null, bestD = r;
          for (const v of sim.vehicles) { const d = Math.hypot(v.x - x, v.z - z); if (d < bestD) { bestD = d; best = v; } }
          return best ? record(best) : null;
        },
        // the hover card: the drawn vehicle a ray meets first, its body a box ({ record, distance }, or null)
        onRay(ray) {
          let best = null;
          for (const k of [...meshes.values(), ...stand]) for (let i = 0; i < k.mesh.count; i++) {
            const v = k.items[i], ox = ray.origin.x - v.x, oz = ray.origin.z - v.z, d = ray.direction;
            local.origin.set(ox * v.dx + oz * v.dz, ray.origin.y - v.y, -ox * v.dz + oz * v.dx);
            local.direction.set(d.x * v.dx + d.z * v.dz, d.y, -d.x * v.dz + d.z * v.dx);
            body.min.set(-v.L / 2, 0, -v.W / 2); body.max.set(v.L / 2, KINDS[v.kind]?.size[2] ?? spec[v.kind]?.H ?? 1.5, v.W / 2);
            if (!local.intersectBox(body, met)) continue;
            const dist = met.distanceTo(local.origin);
            if (!best || dist < best.distance) best = { record: record(v), distance: dist };
          }
          return best;
        },
        // ?upgrade=vehicles: what the look draws this frame (plates, the vehicles with their brake lamps lit, beacons flashing)
        look() {
          let braking = 0, flashing = 0;
          for (const k of meshes.values()) for (let i = 0; k.lamp && i < k.n; i++) { braking += k.lamp.getX(i) > 0 ? 1 : 0; flashing += k.lamp.getY(i) > 0 ? 1 : 0; }
          return { on: REAL_VEHICLES, plates: plates ? plates.mesh.count : 0, braking, flashing, clock: +LAMP_CLOCK.value.toFixed(2), models: [...meshes.keys()] };
        },
        // ?upgrade=vehicles: the emergency vehicles' beacons flashing (on), or one vehicle's (id; on null: as all are)
        sirens(on = true, id = null) {
          if (id == null) sirens = !!on;
          else { const v = sim.vehicles.find(u => u.id === id); if (v) v.siren = on == null ? undefined : !!on; }
          return { sirens, on: sim.vehicles.filter(v => (v.siren ?? (sirens && EMERGENCY.has(v.kind)))).map(v => v.id) };
        },
        pick(name, i) { const k = [...meshes.values(), ...stand].find(q => q.mesh.name === name); const v = k?.items[i]; return v ? record(v) : null; },
      },
      report: () => ({
        moving: sim.vehicles.length, near: sim.vehicles.filter(v => Math.hypot(v.x - focus.x, v.z - focus.z) <= RADIUS).length,
        target, asked: moving, radius: RADIUS, byKind: tally(sim.vehicles), exits: sim.exits, drawn: { ...drawn },
        focus: [Math.round(focus.x), Math.round(focus.z)], window: roads.net().edges.length, rehomed: sim.rehomed, dropped: sim.dropped, takenAway,
        waits: sim.vehicles.reduce((o, v) => { if (v.v < 0.3) { const w = v.waitFor || "the car ahead"; o[w] = (o[w] || 0) + 1; } return o; }, {}),
      }),
      update(dt) { frame(dt); },
      dispose() {
        scene.remove(group);
        group.traverse(o => { const m = /** @type {any} */ (o); if (m.isInstancedMesh) m.dispose(); });
        for (const k of meshes.values()) k.mesh.geometry.dispose();
        for (const s of stand) s.mesh.geometry.dispose();
        material.dispose();
        if (standMaterial !== material) standMaterial.dispose();
        plates?.dispose();
        blobTex.dispose();
      },
    };
  },
};

// NYC World's far stand-ins (tag N13-moving-life, commit 5b96ada, web/src/layers/traffic.js standInGeometry, copied):
// a unit box (x -0.5..0.5, y 0..1, z -0.5..0.5, front +z), scaled per vehicle. A car has a body and a glass cabin; a
// tall one is a plain block. Light is painted into the vertex colours like the baked models.
function standInGeometry(tall) {
  const pos = [], col = [], tint = [], idx = [];
  const glass = new THREE.Color("#a9c7d6");
  function box(x0, y0, z0, x1, y1, z1, sideTint) {
    const faces = [
      [[x0, y1, z0], [x0, y1, z1], [x1, y1, z1], [x1, y1, z0], 1.0, 1],  // top
      [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1], 0.74, sideTint], // front
      [[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0], 0.7, sideTint],  // back
      [[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1], 0.8, sideTint],  // right
      [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0], 0.8, sideTint],  // left
    ];
    for (const [a, b, c, d, light, t] of faces) {
      const base = pos.length / 3;
      for (const p of [a, b, c, d]) {
        pos.push(...p);
        const k = light * (0.82 + 0.18 * p[1]);
        if (t) col.push(k, k, k); else col.push(glass.r * k, glass.g * k, glass.b * k);
        tint.push(t);
      }
      idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
    }
  }
  if (tall) box(-0.5, 0.1, -0.5, 0.5, 1.0, 0.5, 1);
  else { box(-0.5, 0.12, -0.5, 0.5, 0.56, 0.5, 1); box(-0.42, 0.56, -0.3, 0.42, 1.0, 0.24, 0); }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  geo.setAttribute("aTint", new THREE.Float32BufferAttribute(tint, 1));
  geo.setIndex(idx);
  return geo;
}

// NYC World's soft blob shadow (the same file's blobTexture, copied; its colour a parameter, ?upgrade=vehicles a neutral one)
function blobTexture(rgb = "74,53,80") {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, `rgba(${rgb},0.62)`);
  grad.addColorStop(0.55, `rgba(${rgb},0.4)`);
  grad.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}
