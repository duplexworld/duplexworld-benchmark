// stage 6, the real-cars layer: the frozen map's seeded cars standing still on its roads, from today's vehicle
// models (vehicles/traffic.glb: Kenney's Car Kit, CC0, restyled), one instanced draw a kind. The kind of each comes
// from today's parked mix and private cars take one of today's muted body colours, both seeded, so the same map always
// shows the same street. A car the map left standing on a crossing was not placed (the build), so none shuts one.
// Only the cars within reach of the camera are drawn, repacked when the camera moves 15 m.
//
// with the traffic moving (real-traffic on), only the cars standing in a parking lane are drawn, still: the map's
// parked cars stay parked, and the moving traffic takes the others' place (the build says which lane each is in).
//
// N27: a map car where a task's street actor stands (real-actors: a parked one, or where a moving one stays at its way's
// end) is not drawn while the actor is up, so the parked police car and the bus at its stop never stand in another car.
//
//With the traffic lever at 0 (stage.state.traffic, the world's default since config/world.yaml settings
// traffic: 0) none is drawn, parked or not: Pedestrian world's street has no cars. Any lever above 0 brings them back.
//
//Actions: list, near(x, z, r), pick(name, i) the car drawn as instance i of a mesh (review, the hover card).
//report: cars, drawn, kinds (how many of each).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadIndex, url } from "../data.js";
import { KINDS, chooser, bodyColour } from "../../traffic/kinds.js";
import { tintMaterial } from "./things.js";

const REACH = 320, MOVE = 15;

export const realCarsLayer = {
  id: "real-cars",
  needs: ["real-walk"],
  label: "Cars",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const walk = layers.get("real-walk").actions;
    const gltf = await new GLTFLoader().loadAsync(url("models/vehicles/traffic.glb")).catch(() => null);
    /** @type {Map<string, THREE.BufferGeometry>} */
    const geos = new Map();
    gltf?.scene.updateMatrixWorld(true);
    gltf?.scene.traverse(o => {
      const mesh = /** @type {THREE.Mesh} */ (o);
      const kind = mesh.userData?.kind ?? mesh.name;
      if (!mesh.isMesh || !KINDS[kind]) return;
      const src = mesh.geometry, geo = new THREE.BufferGeometry();
      geo.setIndex(src.getIndex());
      geo.setAttribute("position", src.getAttribute("position").clone());
      geo.setAttribute("color", src.getAttribute("color"));
      const uv = src.getAttribute("uv"), n = src.getAttribute("position").count, tint = new Float32Array(n);
      for (let i = 0; uv && i < n; i++) tint[i] = uv.getX(i);
      geo.setAttribute("aTint", new THREE.BufferAttribute(tint, 1));
      geo.applyMatrix4(mesh.matrixWorld);
      geos.set(kind, geo);
    });
    let seed = 600;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const pick = chooser("parked");
    const cars = (index.cars || []).map(c => {
      const kind = pick(rnd());
      const h = c.heading * Math.PI / 180;
      return { ...c, kind, x: c.at[0], z: c.at[1], y: walk.height(c.at[0], c.at[1]), yaw: Math.atan2(Math.sin(h), -Math.cos(h)),
        colour: KINDS[kind].tinted ? bodyColour(rnd()) : "#ffffff" };
    });
    const material = tintMaterial("real-cars");
    const group = new THREE.Group();
    group.name = "real-cars";
    const meshes = [...geos].map(([kind, geo]) => {
      const list = cars.filter(c => c.kind === kind);
      const mesh = new THREE.InstancedMesh(geo, material, Math.max(1, list.length));
      mesh.name = `real-cars:${kind}`;
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      return { kind, mesh, list, drawn: 0, items: [] };
    });
    stage.scene.add(group);
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), col = new THREE.Color();
    let last = null, drawn = 0, parkedOnly = null, actorsSeen = -1, noCars = null;
    const actors = () => (layers.isOn("real-actors") ? layers.get("real-actors")?.actions : null);
    function repack(force = false) {
      const p = stage.camera.position;
      const only = layers.isOn("real-traffic");
      const none = stage.state.traffic === 0; // no cars at all
      const av = actors()?.version?.() ?? 0;
      if (!force && last && only === parkedOnly && none === noCars && av === actorsSeen && Math.hypot(p.x - last[0], p.z - last[1]) < MOVE) return;
      last = [p.x, p.z]; parkedOnly = only; noCars = none; actorsSeen = av;
      const under = actors()?.standsAt;
      drawn = 0;
      for (const k of meshes) {
        let n = 0;
        k.items.length = 0;
        for (const c of noCars ? [] : k.list) {
          if (parkedOnly && c.lane !== "parking") continue;
          if (Math.hypot(c.x - p.x, c.z - p.z) > REACH + MOVE) continue;
          if (under && under(c.x, c.z, 1.2)) continue;
          k.items[n] = c;
          k.mesh.setMatrixAt(n, m4.compose(v.set(c.x, c.y, c.z), q.setFromAxisAngle(up, c.yaw), one));
          k.mesh.setColorAt(n, col.set(c.colour));
          n++;
        }
        k.mesh.count = n;
        k.drawn = n;
        drawn += n;
        k.mesh.instanceMatrix.needsUpdate = true;
        if (k.mesh.instanceColor) k.mesh.instanceColor.needsUpdate = true;
        k.mesh.visible = n > 0;
      }
    }
    repack(true);
    const kinds = {};
    for (const c of cars) kinds[c.kind] = (kinds[c.kind] || 0) + 1;
    return {
      actions: {
        list: () => cars.map(c => ({ id: c.id, kind: c.kind, x: c.x, z: c.z, heading: c.heading, lane: c.lane ?? null,
          shown: !noCars && (!parkedOnly || c.lane === "parking") })),
        // review: the car drawn as instance i of a mesh (by its name), for the hover card
        pick(name, i) { const k = meshes.find(m => m.mesh.name === name); const c = k?.items[i]; return c ? { id: c.id, kind: c.kind, street: c.street, x: c.x, z: c.z } : null; },
        near: (x, z, r = 10) => cars.filter(c => Math.hypot(c.x - x, c.z - z) <= r).map(c => ({ id: c.id, kind: c.kind, x: c.x, z: c.z })),
      },
      report: () => ({ cars: cars.length, drawn, kinds, parked: cars.filter(c => c.lane === "parking").length, parkedOnly: !!parkedOnly, noCars: !!noCars }),
      update() { repack(); },
      dispose() {
        stage.scene.remove(group);
        for (const k of meshes) k.mesh.dispose();
        for (const g of geos.values()) g.dispose();
        material.dispose();
      },
    };
  },
};
