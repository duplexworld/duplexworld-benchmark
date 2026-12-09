// C05, the bridges layer: the real bridges' structures (towers, cables, suspenders, trusses, girders, piers, trestles,
// the movable bridges' leaves and counterweights, arches) as kit pieces (../bridgekit.js), each model one instanced
// draw near the camera and one of its simpler far version beyond, unlit with light baked in, as C04's street things.
// The build places every piece from the published figures (src/city3d/bridges.py, data/bridges.json); the decks the
// cars and the walker ride are the roads layer's, at the same published heights.
//
//Actions: list(model) the instances of a model, named the bridges with their towers, figures and views.
//report: pieces (instances per model), near and far (drawn now), drawn (per model, [near, far]), triangles.
import * as THREE from "three";
import { loadIndex, loadJson, flatMaterial } from "../data.js";
import { BRIDGE_KIT } from "../bridgekit.js";

const MOVE = 25;          // repack when the camera has moved this far
const FAR_REACH = 30000;  // far versions are drawn out to here (the haze takes them before)
const up = new THREE.Vector3(0, 1, 0);

// an instance's matrix and the point its distance is taken from
function placedMatrix([x, y, z, yaw, sx = 1, sy = 1, sz = 1]) {
  const m = new THREE.Matrix4().compose(new THREE.Vector3(x, y, z), new THREE.Quaternion().setFromAxisAngle(up, yaw),
    new THREE.Vector3(sx, sy, sz));
  return { m, at: [x, z] };
}

function stretchedMatrix([x0, y0, z0, x1, y1, z1, sx = 1, sy = 1]) {
  const a = new THREE.Vector3(x0, y0, z0), f = new THREE.Vector3(x1 - x0, y1 - y0, z1 - z0);
  const len = f.length() || 1e-6;
  f.divideScalar(len);
  const side = Math.abs(f.dot(up)) > 0.999 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3().crossVectors(up, f).normalize();
  const top = new THREE.Vector3().crossVectors(f, side);
  const m = new THREE.Matrix4().makeBasis(side.multiplyScalar(sx), top.multiplyScalar(sy), f.multiplyScalar(len)).setPosition(a);
  return { m, at: [(x0 + x1) / 2, (z0 + z1) / 2] };
}

export const bridgesLayer = {
  id: "bridges",
  needs: ["ground"],
  label: "bridges",
  async build({ stage }) {
    const index = await loadIndex();
    const data = await loadJson(index.bridges.file);
    const material = flatMaterial({ side: THREE.DoubleSide });
    const group = new THREE.Group();
    group.name = "bridges";
    const kinds = [];
    for (const [name, model] of Object.entries(data.models)) {
      const make = BRIDGE_KIT[model.type];
      if (!make) { console.warn(`bridges: no kit piece ${model.type}`); continue; }
      const rows = (model.stretched ? data.stretched : data.placed)[name] || [];
      if (!rows.length) continue;
      const { near, far } = make({ colour: model.colour, ...(model.params || {}) });
      const items = rows.map(model.stretched ? stretchedMatrix : placedMatrix);
      const mk = (geo, tag) => {
        if (!geo) return null;
        const mesh = new THREE.InstancedMesh(geo, material, items.length);
        mesh.name = `bridges:${name}:${tag}`;
        mesh.frustumCulled = false;
        mesh.count = 0;
        group.add(mesh);
        return mesh;
      };
      kinds.push({ name, model, items, near: mk(near, "near"), far: mk(far, "far"), reach: model.near_m || 1500,
        tris: [near ? near.getAttribute("position").count / 3 : 0, far ? far.getAttribute("position").count / 3 : 0],
        drawn: [0, 0] });
    }
    stage.scene.add(group);
    let last = null;
    function repack(force = false) {
      const p = stage.camera.position;
      if (!force && last && Math.hypot(p.x - last[0], p.z - last[1]) < MOVE) return;
      last = [p.x, p.z];
      for (const k of kinds) {
        let n = 0, f = 0;
        for (const it of k.items) {
          const d = Math.hypot(it.at[0] - p.x, it.at[1] - p.z);
          if (d < k.reach && k.near) k.near.setMatrixAt(n++, it.m);
          else if (d < FAR_REACH && k.far) k.far.setMatrixAt(f++, it.m);
        }
        for (const [mesh, c] of [[k.near, n], [k.far, f]]) {
          if (!mesh) continue;
          mesh.count = c;
          mesh.visible = c > 0;
          mesh.instanceMatrix.needsUpdate = true;
        }
        k.drawn = [n, f];
      }
    }
    repack(true);
    return {
      actions: {
        list: name => (data.models[name]?.stretched ? data.stretched : data.placed)[name] || [],
        named: () => data.named,
      },
      report: () => ({
        pieces: Object.fromEntries(kinds.map(k => [k.name, k.items.length])),
        near: kinds.reduce((t, k) => t + k.drawn[0], 0),
        far: kinds.reduce((t, k) => t + k.drawn[1], 0),
        drawn: Object.fromEntries(kinds.map(k => [k.name, [...k.drawn]])),
        triangles: Math.round(kinds.reduce((t, k) => t + k.drawn[0] * k.tris[0] + k.drawn[1] * k.tris[1], 0)),
        bridges: (data.named || []).map(b => b.id),
      }),
      update() { repack(); },
      dispose() {
        stage.scene.remove(group);
        for (const k of kinds) for (const m of [k.near, k.far]) if (m) { m.geometry.dispose(); m.dispose(); }
        material.dispose();
      },
    };
  },
};
