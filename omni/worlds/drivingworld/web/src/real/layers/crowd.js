// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/layers/crowd.js; adapted for California (below).
// The crowd layer: the downtowns' moving crowd (src/real/crowd.js on a downtown's walk graph, data/walknet/<id>.json),
// 0 to 1,500 people (300 by default) within 350 m of the focus (the people slider, ?people=), a third of them within 90 m, walking
// the pavements keeping right, waiting at the kerb and crossing on the walk signal with time to finish (and never in
// front of a car the traffic says could not stop), going in and out of the buildings' doors. They tell the traffic
//which crossings someone is on (crosswalks) and who is on the road (roadBodies), so the cars wait; they read the
// signals and the traffic's claims.
//
// C06: three downtowns (San Francisco, Oakland, San Jose), each its own walk graph: the crowd walks the one the focus
// is in (or within 300 m of), loaded when the focus comes within 3 km of it; elsewhere (on a freeway, over the bay)
// nobody walks. A new downtown starts a new crowd, seeded alike (they are many kilometres apart). The crowd's
// crossings are the road network's zebras (one slot numbering for the region), so the traffic's claims and the
// signals' walks are read by slot. While a downtown's graph is still coming, the crowd waits (the manual clock's
// tasks settle first).
//
// Drawn as NYC World's crowd is (src/life/walk.js): the CC0 VRoid figures (people/pedestrians.glb), one instanced draw
// a figure, posed and coloured in the shader, up to about 130 m from the camera; beyond, camera-facing stand-ins
// from an atlas of the same figures, one draw for all. First person: anyone within an arm's length of the walker's
// eyes fades out. With it on, the map's still people step aside (people: it hands the walker these bodies instead).
//
// Actions: sample(limit) everyone (where, state, edge, crossing), bodies(x, z, r, out) for the walker,
//roadBodies(x, z, r, out) for the traffic, crosswalks people on each zebra slot, crossings the crossings started
//lately, personAt(x, z, r), onRay(ray) the drawn one a ray meets first (the hover card), pick(name, i), downtown.
//report: downtown, people, wanted, nearFocus, near (drawn as models), far (stand-ins), states, focus, graph.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadIndex, url, boxDistance } from "../data.js";
import { modelGeometries } from "./people.js";
import { crowdMaterial, billboardMaterial, renderAtlas, STATE_CODE } from "../../life/walk.js";
import { PEOPLE } from "../../core/settings.js";
import { SEED as REPLAY_SEED } from "../../core/replayable.js";
import { lifeSeed } from "../seeded.js";
import { createRealCrowd, RADIUS, NEAR_RADIUS } from "../crowd.js";
import { CA_ROLES } from "../roles.js";
//(?upgrade=people) the realistic people (NYC World's MakeHuman crowd), drawn by people_real.js; off, as before
import { upgraded } from "../../core/upgrades.js";
import { crowdLook } from "./people_real.js";

const LOD = { start: 115, end: 135 }; // metres from the camera: figure to stand-in
const MIN_PX = 3.5;                   // stand-ins never shrink below this on screen
const EYE = { hidden: 0.7, shown: 1.2 }; // First person: metres from his eyes
const nearCapFor = n => Math.round(n * 0.33 - 9); // at most this many drawn as figures
const PHONE = 1 << 4;
const NEAR_TOWN = 3000; // a downtown's walk graph loads when the focus is this close to its box
const IN_TOWN = 300;    // and its crowd walks while the focus is this close
const SEED = 1306;      // the crowd's own generator's base (the page's ?seed= moves it)

export const crowdLayer = {
  id: "crowd",
  needs: ["walk", "people", "roadnet"],
  label: "moving people",
  async build({ stage, layers }) {
    const { scene, camera, renderer } = stage;
    const walk = layers.get(CA_ROLES.nav).actions;
    const index = await loadIndex();
    const towns = index.walknet.downtowns;
    const gltf = await new GLTFLoader().loadAsync(url("models/people/pedestrians.glb")).catch(() => null);
    const geos = modelGeometries(gltf);
    geos.delete("dog");
    const names = [...geos.keys()];
    const slots = layers.get("roadnet").actions.slots();
    // the downtowns' graphs, fetched by distance; the crowd of the one the focus is in
    const docs = new Map(), loading = new Map();
    const load = t => {
      if (docs.has(t.id) || loading.has(t.id)) return;
      loading.set(t.id, fetch(url(`data/${index.walknet.dir}/${t.file}`)).then(r => { if (!r.ok) throw new Error(`${t.file}: ${r.status}`); return r.json(); })
        .then(d => { docs.set(t.id, d); loading.delete(t.id); })
        .catch(e => { console.warn(`crowd: ${t.file} failed`, e); loading.delete(t.id); }));
    };
    let crowd = null, town = null, agents = [], edgeIndex = new Map();
    const blankBusy = new Uint16Array(slots);
    function townAt(f) {
      for (const t of towns) if (boxDistance(t.box, f.x, f.z) < NEAR_TOWN) load(t);
      return towns.find(t => boxDistance(t.box, f.x, f.z) < IN_TOWN && walk.downtowns().includes(t.id)) || null;
    }
    function startIn(t) {
      town = t;
      crowd = t ? createRealCrowd({ doc: { ...docs.get(t.id), slots }, walk, seed: lifeSeed(SEED, REPLAY_SEED), models: names, max: PEOPLE.max }) : null;
      if (crowd) crowd.setCount(wanted);
      edgeIndex = crowd ? new Map(crowd.edges.map((e, i) => [e, i])) : new Map();
      agents = crowd ? crowd.agents : [];
    }

    // ---- drawing ----------------------------------------------------------------------------------------------------
    const group = new THREE.Group();
    group.name = "crowd";
    const lod = { value: new THREE.Vector2(LOD.start, LOD.end) };
    const nearMat = crowdMaterial(lod);
    const CAP = nearCapFor(PEOPLE.max) + 60;
    // (?upgrade=people) the same crowd drawn as realistic people: the old figures and their atlas are not built
    const look = upgraded("people") ? await crowdLook({ group, renderer, walk, cap: CAP, minPx: MIN_PX, maxPeople: PEOPLE.max, names }) : null;
    const meshes = (look ? [] : [...geos.values()]).map(geo => {
      const attrs = {};
      for (const a of ["aMotion", "aStyle", "aTintA", "aTintB"]) {
        attrs[a] = new THREE.InstancedBufferAttribute(new Float32Array(CAP * 4), 4).setUsage(THREE.DynamicDrawUsage);
        geo.setAttribute(a, attrs[a]);
      }
      const mesh = new THREE.InstancedMesh(geo, nearMat, CAP);
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      mesh.name = `crowd:${geo.name}`;
      mesh.frustumCulled = false;
      mesh.count = 0;
      group.add(mesh);
      return { mesh, attrs, items: [] };
    });
    const atlas = names.length && !look ? renderAtlas(renderer, [...geos.values()]) : null;
    const quad = new THREE.PlaneGeometry(1, 1).translate(0, 0.5, 0);
    const bbGeo = new THREE.InstancedBufferGeometry();
    bbGeo.index = quad.index;
    bbGeo.setAttribute("position", quad.getAttribute("position"));
    const bb = {};
    for (const n of ["aPos", "aInfo", "aTintA", "aTintB"]) {
      bb[n] = new THREE.InstancedBufferAttribute(new Float32Array(PEOPLE.max * 4), 4).setUsage(THREE.DynamicDrawUsage);
      bbGeo.setAttribute(n, bb[n]);
    }
    bbGeo.instanceCount = 0;
    const bbMat = atlas ? billboardMaterial(atlas, lod, MIN_PX) : null;
    if (bbMat) [bbMat.uniforms.uT0.value, bbMat.uniforms.uT1.value, bbMat.uniforms.uT2.value] = atlas.textures;
    const billboards = new THREE.Mesh(bbGeo, bbMat || new THREE.MeshBasicMaterial({ visible: false }));
    billboards.name = "crowd:stand-ins";
    billboards.frustumCulled = false;
    group.add(billboards);
    scene.add(group);

    const frustum = new THREE.Frustum(), pv = new THREE.Matrix4(), sphere = new THREE.Sphere();
    const seen = (x, y, z, r = 1.6) => { sphere.center.set(x, y + 1, z); sphere.radius = r; return frustum.intersectsSphere(sphere); };
    const visible = (x, z) => { const y = walk.height(x, z); return seen(x, y, z, 2) && camera.position.distanceTo(sphere.center) < 300; };
    const focus = { x: 0, z: 0 };
    const walker = { x: 0, z: 0, vx: 0, vz: 0, speed: 0 };
    let walkerSeen = false;
    function readWalker(dt) {
      const subj = layers.isOn(CA_ROLES.walker) ? layers.get(CA_ROLES.walker)?.actions?.subject?.() : null;
      if (!subj?.position) { walkerSeen = false; return null; }
      const { x, z } = subj.position;
      const k = dt > 0 && walkerSeen ? Math.min(1, dt * 10) : 1, inv = dt > 0 ? 1 / dt : 0;
      const jump = Math.abs(x - walker.x) > 3 || Math.abs(z - walker.z) > 3;
      walker.vx += ((jump || !walkerSeen ? 0 : (x - walker.x) * inv) - walker.vx) * k;
      walker.vz += ((jump || !walkerSeen ? 0 : (z - walker.z) * inv) - walker.vz) * k;
      walker.speed = Math.hypot(walker.vx, walker.vz);
      walker.x = x; walker.z = z; walkerSeen = true;
      return walker;
    }
    const ctx = { focus, visible, signals: null, claims: null, busAt: null, vehicleNear: null, vehicleComing: null, walker: /** @type {any} */ (null), walkerSlot: 0,
      heldBy: /** @type {number[][] | null} */ (null) };
    let wanted = stage.state.people ?? PEOPLE.initial, cap = nearCapFor(wanted), waits = 0, frameDt = 1 / 30;
    let dist = new Float32Array(PEOPLE.max);
    const order = [];
    const stats = { near: 0, far: 0, culled: 0, eyeHidden: 0 };

    function writeMatrix(arr, i, x, y, z, yaw, s) {
      const c = Math.cos(yaw) * s, n = Math.sin(yaw) * s, o = i * 16;
      arr[o] = c; arr[o + 1] = 0; arr[o + 2] = -n; arr[o + 3] = 0;
      arr[o + 4] = 0; arr[o + 5] = s; arr[o + 6] = 0; arr[o + 7] = 0;
      arr[o + 8] = n; arr[o + 9] = 0; arr[o + 10] = c; arr[o + 11] = 0;
      arr[o + 12] = x; arr[o + 13] = y; arr[o + 14] = z; arr[o + 15] = 1;
    }
    function frame(dt) {
      if (stage.state.people !== wanted) { wanted = stage.state.people ?? PEOPLE.initial; crowd?.setCount(wanted); cap = nearCapFor(wanted); }
      const f = layers.get("roadnet").actions.focus();
      focus.x = f.x; focus.z = f.z;
      // the downtown the focus is in: its crowd, once its graph and its walk network are in (until then it waits)
      const t = townAt(f);
      if ((t?.id ?? null) !== (town?.id ?? null)) {
        if (!t || docs.has(t.id)) startIn(t); else waits++;
      }
      ctx.walker = readWalker(dt);
      const roads = layers.get("roadnet").actions;
      ctx.walkerSlot = ctx.walker ? roads.zebraAt(ctx.walker.x, ctx.walker.z, 0.6) : 0;
      ctx.signals = layers.isOn("signals") ? layers.get("signals").actions : null;
      const traffic = layers.isOn("traffic") ? layers.get("traffic").actions : null;
      ctx.claims = traffic ? traffic.claims() : null;
      ctx.busAt = null;
      // (each asked at the walk network's height there: the cars on that level, never those on a viaduct overhead)
      ctx.vehicleNear = traffic ? (x, z, r, minSpeed) => traffic.vehicleNear(x, z, r, minSpeed, walk.height(x, z)) : null;
      ctx.vehicleComing = traffic ? (x, z, margin) => traffic.vehicleComing(x, z, margin, walk.height(x, z)) : null;
      ctx.heldBy = traffic?.heldBy ? traffic.heldBy() : null; // (C07: people a held car needs out of its way)
      camera.updateMatrixWorld();
      frustum.setFromProjectionMatrix(pv.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
      if (crowd && town?.id === t?.id) crowd.step(dt, ctx);
      if (dt > 0) frameDt = dt;
      draw();
    }
    function draw() {
      const cx = camera.position.x, cy = camera.position.y, cz = camera.position.z;
      const first = stage.cameras?.mode === "first";
      order.length = 0;
      for (let i = 0; i < agents.length; i++) {
        const a = agents[i];
        dist[i] = Infinity;
        if (!a.active || a.life <= 0) continue;
        a.y = walk.height(a.x, a.z);
        if (!seen(a.x, a.y, a.z)) continue;
        dist[i] = Math.hypot(a.x - cx, a.y + 0.9 - cy, a.z - cz);
        if (dist[i] < LOD.end + 2) order.push(i);
      }
      let end = LOD.end;
      if (order.length > cap) { order.sort((p, q) => dist[p] - dist[q]); end = Math.max(30, dist[order[cap - 1]]); }
      lod.value.y = end; lod.value.x = end - (LOD.end - LOD.start);
      stats.near = stats.far = stats.culled = stats.eyeHidden = 0;
      if (look) {
        look.draw({ agents, dist, start: lod.value.x, end: lod.value.y, first, cx, cz, eye: EYE, dt: frameDt, stats, camera });
        return;
      }
      for (const m of meshes) { m.mesh.count = 0; m.items.length = 0; }
      let nb = 0;
      for (let i = 0; i < agents.length; i++) {
        const a = agents[i];
        if (!a.active || a.life <= 0) continue;
        const d = dist[i];
        if (d === Infinity) { stats.culled++; continue; }
        let shown = a.life;
        if (first) {
          const t = Math.max(0, Math.min(1, (Math.hypot(a.x - cx, a.z - cz) - EYE.hidden) / (EYE.shown - EYE.hidden)));
          if (t < 0.5) stats.eyeHidden++;
          shown *= t * t * (3 - 2 * t);
        }
        const t = a.look.tints, s = a.look.scale;
        if (d < lod.value.y + 1 && meshes.length) {
          const m = meshes[a.look.model % meshes.length], k = m.mesh.count;
          if (k < CAP) {
            m.mesh.count++; m.items[k] = a;
            writeMatrix(m.mesh.instanceMatrix.array, k, a.x, a.y, a.z, a.yaw, s);
            const o = k * 4, M = m.attrs.aMotion.array, S = m.attrs.aStyle.array, A = m.attrs.aTintA.array, B = m.attrs.aTintB.array;
            M[o] = a.phase; M[o + 1] = a.gait; M[o + 2] = a.clock; M[o + 3] = a.stoop;
            S[o] = STATE_CODE[a.state === "queue" || a.state === "wait" ? "wait" : "walk"]; S[o + 1] = a.look.acc | (a.state === "queue" && a.id % 3 === 0 ? PHONE : 0);
            S[o + 2] = shown; S[o + 3] = 0;
            A[o] = t[0]; A[o + 1] = t[1]; A[o + 2] = t[2]; A[o + 3] = t[3];
            B[o] = t[4]; B[o + 1] = t[5]; B[o + 2] = 0; B[o + 3] = 0;
            stats.near++;
          }
        }
        if (d > lod.value.x - 1 && bbMat) {
          const o = nb * 4, P = bb.aPos.array, I = bb.aInfo.array, A = bb.aTintA.array, B = bb.aTintB.array;
          P[o] = a.x; P[o + 1] = a.y; P[o + 2] = a.z; P[o + 3] = a.yaw;
          I[o] = a.look.model % Math.max(1, names.length); I[o + 1] = s; I[o + 2] = a.gait > 0.5 && Math.round(a.phase / (Math.PI / 2)) % 2 !== 0 ? 1 : 0; I[o + 3] = shown;
          A[o] = t[0]; A[o + 1] = t[1]; A[o + 2] = t[2]; A[o + 3] = t[3];
          B[o] = t[4]; B[o + 1] = t[5]; B[o + 2] = 0; B[o + 3] = 0;
          nb++; stats.far++;
        }
      }
      for (const m of meshes) {
        m.mesh.visible = m.mesh.count > 0;
        m.mesh.instanceMatrix.needsUpdate = true;
        for (const a of Object.values(m.attrs)) a.needsUpdate = true;
      }
      bbGeo.instanceCount = nb;
      billboards.visible = nb > 0;
      for (const a of Object.values(bb)) a.needsUpdate = true;
      if (bbMat) {
        const fov = THREE.MathUtils.degToRad(camera.fov);
        bbMat.uniforms.uViewH.value = renderer.getDrawingBufferSize(new THREE.Vector2()).y / (2 * Math.tan(fov / 2));
      }
    }
    // the downtowns near where the page opens: their graphs and walk networks first
    async function settle() {
      const f = layers.get("roadnet").actions.focus();
      const near = towns.filter(t => boxDistance(t.box, f.x, f.z) < NEAR_TOWN);
      for (const t of near) load(t);
      await Promise.all([...loading.values(), ...near.map(t => walk.load(t.id))]);
    }
    await settle();
    frame(0);

    const round = (v, n = 2) => +v.toFixed(n);
    const body = new THREE.Box3(), met = new THREE.Vector3();
    const record = a => {
      const e = crowd.edgeOf(a);
      return { id: a.id, x: a.x, z: a.z, y: round(a.y ?? 0), state: a.state, edge: edgeIndex.get(e), kind: e.kind,
        street: e.street || null, speed: round(a.gait * a.speed), slots: a.slots, waitingFor: a.state === "wait" ? "the walk signal" : "",
        look: a.look.key, age: a.look.age, spawn: a.spawn, life: round(a.life), downtown: town?.id ?? null };
    };
    return {
      actions: {
        sample: (limit = Infinity) => agents.filter(a => a.active).slice(0, limit).map(record),
        bodies: (x, z, r, out) => (crowd ? crowd.bodies(x, z, r, out) : 0),
        roadBodies: (x, z, r, out, y, level) => (crowd ? crowd.roadBodies(x, z, r, out, y, level) : 0),
        crosswalks: () => (crowd ? crowd.busy : blankBusy),
        crossings: n => (crowd ? crowd.crossings(n) : []),
        downtown: () => town?.id ?? null,
        settle,
        personAt(x, z, r = 1.5) {
          let best = null, bd = r;
          for (const a of agents) { if (!a.active) continue; const d = Math.hypot(a.x - x, a.z - z); if (d < bd) { bd = d; best = a; } }
          return best ? record(best) : null;
        },
        pick(name, i) {
          if (look) { const a = agents[look.pick(name)]; return a?.active ? record(a) : null; }
          const m = meshes.find(q => q.mesh.name === name); const a = m?.items[i]; return a ? record(a) : null; },
        // the hover card: the drawn person a ray meets first, a body 0.6 m across and as tall as the figure
        onRay(ray) {
          let best = null;
          for (let i = 0; i < agents.length; i++) {
            const a = agents[i];
            if (!a.active || a.life <= 0 || dist[i] === Infinity) continue;
            body.min.set(a.x - 0.3, a.y, a.z - 0.3); body.max.set(a.x + 0.3, a.y + (look ? look.height(a) : 1.75 * a.look.scale), a.z + 0.3);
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
        return { downtown: town?.id ?? null, people: crowd?.count ?? 0, wanted, nearFocus: crowd?.nearCount ?? 0, radius: RADIUS,
          nearRadius: NEAR_RADIUS, look: look ? "realistic" : "figures", near: stats.near, far: stats.far, culled: stats.culled, eyeHidden: stats.eyeHidden, states, waits,
          focus: [Math.round(focus.x), Math.round(focus.z)], graph: town ? docs.get(town.id).counts : null, ...(crowd ? crowd.tally() : {}) };
      },
      update(dt) { frame(dt); },
      dispose() {
        scene.remove(group);
        for (const m of meshes) m.mesh.dispose();
        for (const g of geos.values()) g.dispose();
        nearMat.dispose(); quad.dispose(); bbGeo.dispose(); bbMat?.dispose(); atlas?.dispose(); look?.dispose();
      },
    };
  },
};
