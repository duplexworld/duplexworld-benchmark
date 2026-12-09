// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/layers/people.js; adapted for California (below).
// C04 stage 6, the people layer: the frozen map's still people in the downtowns (2,600: C02's San Francisco and
// Oakland, and San Jose's), from NYC World's crowd figures (the CC0 VRoid bases in people/pedestrians.glb, its crowd
// shader and outfit palette), one instanced draw per figure. Copied from NYC World, commit 9030633,
// web/src/real/layers/people.js, and adapted: each person's height from the build (data/life.json), modelGeometries
// copied in from its web/src/layers/life.js. Only the nearest are drawn (within REACH of the camera, at most CAP),
// and anyone within an arm's length of the walker's eyes is left out in First person.
//
// They are the walker's crowd: bodies(x, z, r, out) as NYC World's life layer gives it, so he slides round them;
//spots puts each on the walk network as a small disc, so his routes go round them (they never move).
//
// C06 (NYC World's N13, tag N13-moving-life, commit 5b96ada, web/src/real/layers/people.js): with the moving crowd on
//(crowd), the map's still people step aside: none is drawn or stamped on the walk network, and bodies hands the
// walker the moving crowd's (the people a test puts down stay, still).
//
//Actions: bodies, spots, add(x, z, heading?, age?) a still person (returns its id; age "child" a child's look),
//remove(id), list, near(x, z, r).
//report: people, map (from the frozen map), added, drawn.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadIndex, loadJson, url } from "../data.js";
import { crowdMaterial } from "../../life/walk.js";
import { makeLook } from "../../life/look.js";
import { CA_ROLES } from "../roles.js";
//(?upgrade=people) the realistic people (NYC World's MakeHuman crowd), drawn by people_real.js; off, as before
import { upgraded } from "../../core/upgrades.js";
import { stillLook } from "./people_real.js";

const RADIUS = 0.28;   // a person's body, for the walker's give and take
const SPOT = 0.32;     // the disc each takes on the walk network
const REACH = 180;     // metres: past this nobody is drawn (a few pixels, in the haze)
const CAP = 420;       // at most this many drawn
const EYE = 0.7;       // First person: nobody this close to his eyes

// the crowd's figures in people/pedestrians.glb, each a geometry with its part tags and pivots (NYC World's
// web/src/layers/life.js modelGeometries, commit 9030633, copied)
export function modelGeometries(gltf) {
  const out = new Map();
  if (!gltf) return out;
  gltf.scene.updateMatrixWorld(true);
  const found = [];
  gltf.scene.traverse(o => {
    const mesh = /** @type {THREE.Mesh} */ (o);
    if (mesh.isMesh && mesh.userData.model && mesh.geometry.getAttribute("_tag")) found.push(mesh);
  });
  for (const mesh of found.sort((a, b) => a.userData.model.localeCompare(b.userData.model))) {
    const src = mesh.geometry;
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", src.getAttribute("position").clone().applyMatrix4(mesh.matrixWorld));
    g.setAttribute("color", src.getAttribute("color"));
    const tag = src.getAttribute("_tag");
    const t4 = new Float32Array(tag.count * 4);
    for (let i = 0; i < tag.count; i++) t4.set([tag.getX(i), tag.getY(i), tag.getZ(i), 0], i * 4);
    g.setAttribute("aTag", new THREE.BufferAttribute(t4, 4));
    g.setAttribute("aPivot", src.getAttribute("_pivot"));
    if (src.index) g.setIndex(src.index);
    g.name = mesh.userData.model;
    out.set(g.name, g);
  }
  return out;
}

export const peopleLayer = {
  id: CA_ROLES.crowd,
  needs: ["ground"],
  label: "people",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const [gltf, life] = await Promise.all([
      new GLTFLoader().loadAsync(url("models/people/pedestrians.glb")).catch(() => null),
      loadJson(index.life.file),
    ]);
    const geos = modelGeometries(gltf);
    geos.delete("dog");
    const names = [...geos.keys()];
    let seed = 20261016;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    /** @type {{ id: string, x: number, z: number, y: number, heading: number, look: any, added: boolean }[]} */
    const people = [];
    const walkH = (x, z, y) => layers.get(CA_ROLES.nav)?.actions?.walkable?.(x, z) ? layers.get(CA_ROLES.nav).actions.height(x, z) : y;
    //(CA T7: age, a look's age as web/src/life/look.js makes it, "child" for a task's children; the map's
    //people and every add without it are adults, as before, with the same draws from rnd)
    const place = (id, x, z, heading, added, y, age = "adult") => {
      const p = { id, x: +x, z: +z, y: y ?? walkH(+x, +z, layers.get("ground")?.actions?.height?.(+x, +z) ?? 0),
        heading: +heading || 0, look: makeLook(rnd, names, ["child", "elder"].includes(age) ? age : "adult"), added };
      people.push(p);
      return p;
    };
    for (const p of life.people || []) place(p.id, p.at[0], p.at[1], p.heading, false, p.y);
    const group = new THREE.Group();
    group.name = "people";
    const lod = { value: new THREE.Vector2(1e6, 1e6 + 1) }; // no stand-ins here: the model at every distance drawn
    const material = crowdMaterial(lod);
    const slots = names.map(name => {
      const geo = geos.get(name);
      const attrs = {};
      for (const a of ["aMotion", "aStyle", "aTintA", "aTintB"]) {
        attrs[a] = new THREE.InstancedBufferAttribute(new Float32Array(CAP * 4), 4);
        geo.setAttribute(a, attrs[a]);
      }
      const mesh = new THREE.InstancedMesh(geo, material, CAP);
      mesh.name = `people:${name}`;
      mesh.frustumCulled = false;
      mesh.count = 0;
      group.add(mesh);
      return { mesh, attrs };
    });
    stage.scene.add(group);
    // (?upgrade=people) the same people, in the same places with the same seeded looks, drawn as realistic people
    // standing in their idle (redrawn every frame while any is drawn, so the idle moves)
    const real = upgraded("people") ? await stillLook({ scene: stage.scene, cap: CAP, names,
      ground: (x, z) => walkH(x, z, layers.get("ground")?.actions?.height?.(x, z) ?? 0) }) : null;
    let clock = 0;
    let drawn = 0, version = 0, lastAt = null, lastVersion = -1, moving = false;
    // the people standing now: with the crowd moving, only those a test put down
    const standing = () => (moving ? people.filter(p => p.added) : people);
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), sc = new THREE.Vector3();
    function redraw(force = false) {
      const c = stage.camera.position;
      const first = stage.state.cameraMode === "first";
      if (!force && lastAt && lastVersion === version && Math.hypot(c.x - lastAt[0], c.z - lastAt[1]) < 4 && !first && !(real && drawn)) return;
      lastAt = [c.x, c.z]; lastVersion = version;
      const near = standing().map(p => ({ d: Math.hypot(p.x - c.x, p.z - c.z), p })).filter(e => e.d < REACH)
        .sort((a, b) => a.d - b.d).slice(0, CAP);
      if (real) { drawn = real.draw(first ? near.filter(({ p }) => Math.hypot(p.x - c.x, p.z - c.z) >= EYE) : near, clock); return; }
      for (const s of slots) s.mesh.count = 0;
      drawn = 0;
      for (const { p } of near) {
        if (first && Math.hypot(p.x - c.x, p.z - c.z) < EYE) continue;
        const s = slots[p.look.model % slots.length];
        const k = s.mesh.count++;
        q.setFromAxisAngle(up, Math.PI - p.heading * Math.PI / 180);
        m4.compose(v.set(p.x, p.y, p.z), q, sc.setScalar(p.look.scale));
        s.mesh.setMatrixAt(k, m4);
        const o = k * 4, t = p.look.tints;
        s.attrs.aMotion.array.set([0, 0, 0, 0], o);
        s.attrs.aStyle.array.set([1, 0, 1, 0], o); // waiting, no accessory, fully shown, standing
        s.attrs.aTintA.array.set([t[0], t[1], t[2], t[3]], o);
        s.attrs.aTintB.array.set([t[4], t[5], 0, 0], o);
        drawn++;
      }
      for (const s of slots) {
        s.mesh.instanceMatrix.needsUpdate = true;
        for (const a of Object.values(s.attrs)) a.needsUpdate = true;
        s.mesh.visible = s.mesh.count > 0;
      }
    }
    let added = 0;
    return {
      actions: {
        bodies(x, z, r, out) {
          let n = moving ? layers.get("crowd").actions.bodies(x, z, r, out) : 0;
          const cap = out.length / 3;
          if (n >= cap) return n;
          for (const p of standing()) {
            if (Math.abs(p.x - x) > r || Math.abs(p.z - z) > r) continue;
            if ((p.x - x) ** 2 + (p.z - z) ** 2 > r * r) continue;
            out[n * 3] = p.x; out[n * 3 + 1] = p.z; out[n * 3 + 2] = RADIUS;
            if (++n >= cap) break;
          }
          return n;
        },
        spots: () => standing().map(p => [p.x, p.z, SPOT]),
        add(x, z, heading = 0, age = "adult") {
          const p = place(`test${++added}`, x, z, heading, true, undefined, age);
          version++;
          layers.get(CA_ROLES.nav)?.actions?.restamp?.();
          redraw(true);
          return p.id;
        },
        remove(id) {
          const i = people.findIndex(p => p.id === id);
          if (i >= 0) { people.splice(i, 1); version++; layers.get(CA_ROLES.nav)?.actions?.restamp?.(); redraw(true); }
          return i >= 0;
        },
        list: () => people.map(p => ({ id: p.id, x: p.x, y: p.y, z: p.z, heading: p.heading, added: p.added })),
        near: (x, z, r = 3) => people.filter(p => Math.hypot(p.x - x, p.z - z) <= r).map(p => ({ id: p.id, x: p.x, z: p.z })),
        version: () => version,
      },
      report: () => ({ people: people.length, map: (life.people || []).length, added: people.filter(p => p.added).length, drawn }),
      update(dt) {
        clock += dt || 0;
        // C06: the moving crowd switched on or off: the still people go or come back
        const now = layers.isOn("crowd");
        if (now !== moving) { moving = now; version++; layers.get(CA_ROLES.nav)?.actions?.restamp?.(); redraw(true); }
        else redraw();
      },
      dispose() {
        stage.scene.remove(group);
        for (const s of slots) s.mesh.dispose();
        for (const g of geos.values()) g.dispose();
        material.dispose();
        real?.dispose();
      },
    };
  },
};
