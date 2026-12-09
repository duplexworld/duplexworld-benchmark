// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/layers/cars.js; adapted for California (below).
// C04 stage 6, the cars layer: the frozen map's still cars (1,600: C02's in San Francisco, on the Bay Bridge's decks
// and in Oakland, and San Jose's), from NYC World's vehicle models (vehicles/traffic.glb: Kenney's Car Kit, CC0,
// restyled), one instanced draw a kind. Copied from NYC World, commit 9030633, web/src/real/layers/cars.js, and
// adapted: each car's height from the build (data/life.json: its deck on the bridge, else the road), California's
// mix without the New York cabs. The kind of each and private cars' body colours are seeded, so the same map always
// shows the same street. Only the cars within reach of the camera are drawn, repacked when the camera moves 15 m.
//
// C06: with the traffic moving (traffic on), the still cars are left out: they stand in the driving lanes, where the
// moving traffic takes their place.
//
// ?upgrade=vehicles (real/vehicle_look.js): the real models, two for the common kinds (each car's from its id), and
// number plates front and back on the cars within PLATE_REACH of the camera.
//
//Actions: list, near(x, z, r). report: cars, drawn, kinds (how many of each), hidden (the traffic moves).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadIndex, loadJson, url } from "../data.js";
import { KINDS, bodyColour, mixChooser } from "../../traffic/kinds.js";
import { tintMaterial, geometries } from "./things.js";
import { REAL_VEHICLES, loadVehicleModel, vehicleVariants, variantOf, seedOf, vehicleMaterial, realBodyColour } from "../vehicle_look.js";
import { createPlates } from "../vehicle_plates.js";

const REACH = 360, MOVE = 15;
const PLATE_REACH = 60; // ?upgrade=vehicles: metres within which the parked cars' number plates are drawn
// California's parked mix: NYC World's parked shares without its yellow cabs
const pickKind = mixChooser(/** @type {[string, number][]} */ (Object.entries(KINDS).filter(([k, v]) => v.parked > 0 && k !== "taxi").map(([k, v]) => [k, v.parked])));

export const carsLayer = {
  id: "cars",
  needs: ["ground"],
  label: "cars",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const [gltf, life] = await Promise.all([
      REAL_VEHICLES ? loadVehicleModel() : new GLTFLoader().loadAsync(url("models/vehicles/traffic.glb")).catch(() => null),
      loadJson(index.life.file),
    ]);
    // (?upgrade=vehicles: each model of a kind, keyed "sedan", "sedan#1")
    const variants = REAL_VEHICLES ? vehicleVariants(gltf) : null;
    /** @type {Map<string, THREE.BufferGeometry>} */
    const geos = new Map(REAL_VEHICLES ? [...variants].filter(([kind]) => KINDS[kind]).flatMap(([kind, list]) => list.map((g, i) => [i ? `${kind}#${i}` : kind, g]))
      : [...geometries(gltf, "kind", false)].filter(([kind]) => KINDS[kind]));
    let seed = 600;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const cars = (life.cars || []).map(c => {
      const kind = pickKind(rnd());
      const h = c.heading * Math.PI / 180;
      const car = { ...c, kind, x: c.at[0], z: c.at[1], y: c.y, yaw: Math.atan2(Math.sin(h), -Math.cos(h)),
        colour: KINDS[kind].tinted ? (REAL_VEHICLES ? realBodyColour(rnd()) : bodyColour(rnd())) : "#ffffff" };
      if (REAL_VEHICLES) { const n = variants.get(kind)?.length ?? 1, i = variantOf(n, seedOf(c.id ?? `${c.at}`)); car.model = i ? `${kind}#${i}` : kind; }
      return car;
    });
    const material = REAL_VEHICLES ? vehicleMaterial("cars") : tintMaterial("cars"); // (?upgrade=vehicles: the real models, lit)
    const group = new THREE.Group();
    group.name = "cars";
    const meshes = [...geos].map(([kind, geo]) => {
      const list = cars.filter(c => (c.model ?? c.kind) === kind);
      const mesh = new THREE.InstancedMesh(geo, material, Math.max(1, list.length));
      mesh.name = `cars:${kind}`;
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      return { kind, mesh, list, drawn: 0, plates: geo.userData?.plates ?? null };
    });
    const plates = REAL_VEHICLES ? createPlates(2 * cars.length + 2) : null;
    if (plates) group.add(plates.mesh);
    stage.scene.add(group);
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), col = new THREE.Color();
    let last = null, drawn = 0, hidden = null;
    function repack(force = false) {
      const p = stage.camera.position;
      const off = !!layers?.isOn("traffic");
      if (!force && last && off === hidden && Math.hypot(p.x - last[0], p.z - last[1]) < MOVE) return;
      last = [p.x, p.z]; hidden = off;
      drawn = 0;
      plates?.begin();
      for (const k of meshes) {
        let n = 0;
        for (const c of off ? [] : k.list) {
          const d = Math.hypot(c.x - p.x, c.z - p.z);
          if (d > REACH + MOVE) continue;
          k.mesh.setMatrixAt(n, m4.compose(v.set(c.x, c.y, c.z), q.setFromAxisAngle(up, c.yaw), one));
          if (plates && d < PLATE_REACH + MOVE) plates.add(m4, k.plates, seedOf(c.id ?? `${c.at}`));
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
      plates?.end();
    }
    repack(true);
    const kinds = {};
    for (const c of cars) kinds[c.kind] = (kinds[c.kind] || 0) + 1;
    return {
      actions: {
        list: () => cars.map(c => ({ id: c.id, kind: c.kind, x: c.x, y: c.y, z: c.z, heading: c.heading, deck: c.deck })),
        near: (x, z, r = 10) => cars.filter(c => Math.hypot(c.x - x, c.z - z) <= r).map(c => ({ id: c.id, kind: c.kind, x: c.x, z: c.z })),
      },
      report: () => ({ cars: cars.length, drawn, kinds, hidden: !!hidden }),
      update() { repack(); },
      dispose() {
        stage.scene.remove(group);
        for (const k of meshes) k.mesh.dispose();
        for (const g of geos.values()) g.dispose();
        material.dispose();
        plates?.dispose();
      },
    };
  },
};
