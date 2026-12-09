// stage 5, the real-things layer: the frozen map's street things as kit pieces, each kind one instanced draw:
// trees (today's street tree, props/props.glb), hydrants, seating, bus shelters and traffic signals (today's
// models, props/street.glb: the pole with a vehicle head and a walk head facing the junction), LinkNYC kiosks and
// stop signs (made here, src/real/kit.js). Light is baked into the models; hydrants and trees take a tint per
// piece. Only the pieces within each kind's reach of the camera are drawn, repacked when the camera moves 15 m.
//
//They stand in the walker's way: footprints gives the walk network a disc or a box for each, so his routes go
// round them and he slides along them.
//
// each kind switches off on its own (the layers panel, ?off=real-things:tree and the like): hidden kinds are not
// drawn, though they still stand in the walker's way; pick(mesh, instance) is the record under the mouse.
//
// the signal heads show the real signals' phase (real-signals): each vehicle head the light of the approach that
// faces it across its junction (red, amber, green), each walk head the walk signal of the crossing it stands at (the
// walking figure, the flashing and the steady hand); dark when the signals are off. Each lens carries its code in the
// model (today's street.glb: 1 red, 2 amber, 3 green, 4 hand, 5 walk), and the shader lights the one each head's code
// names, as today's street layer does.
//
//Actions: footprints { discs, boxes }, list(kind), near(x, z, r), hide(kind, hidden), hidden, pick(name, i),
//heads each signal head with what it shows now ().
//report: counts (pieces per kind, from the map), drawn (per kind now), models (which kinds came from today's),
// hidden (the kinds switched off), heads (how many show each light, ).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadIndex, url, flatMaterial } from "../data.js";
import { linknycGeometry, stopGeometry } from "../kit.js";

// review: each kind's name, as the layers panel shows its switch (real-things:<kind>)
export const THING_KINDS = { tree: "Trees", hydrant: "Hydrants", seating: "Seating", bus_shelter: "Bus shelters",
  linknyc: "LinkNYC kiosks", signal: "Traffic signals", stop: "Stop signs" };
const REACH = { tree: 480, hydrant: 240, seating: 260, bus_shelter: 420, linknyc: 320, signal: 460, stop: 240 };
//the junctions whose signalled crossings get a walk head at each end (a sample first: 53, Madison Avenue
// and 42nd Street), how far past the zebra's end and beside it each pole stands
const CROSSING_HEAD_NODES = new Set([53]);
const CROSSING_HEAD_BACK_M = 1.8, CROSSING_HEAD_SIDE_M = 0.7;
const KIT = { tree: "props:street_tree", hydrant: "street:hydrant", seating: "street:bench", bus_shelter: "street:bus_shelter",
  signal: "street:signal_pole", signal_head: "street:signal_head", walk_head: "street:walk_head" };
const HYDRANT = [0xc8553d, 0xc8553d, 0xc8553d, 0xd9a441, 0x5f8a6a];
const LEAVES = [0x6f9a4f, 0x7fa85a, 0x5f8a48, 0x8db36a, 0x6a9450];
const MOVE = 15;

// a model's geometry with its tint mask (aTint, from its packed UV: props.glb keeps it in u, street.glb in u / 2)
function geometries(gltf, attr, packed) {
  const out = new Map();
  if (!gltf) return out;
  gltf.scene.updateMatrixWorld(true);
  gltf.scene.traverse(o => {
    const mesh = /** @type {THREE.Mesh} */ (o);
    if (!mesh.isMesh) return;
    const name = mesh.userData?.[attr] ?? mesh.name;
    const src = mesh.geometry;
    const geo = new THREE.BufferGeometry();
    geo.setIndex(src.getIndex());
    geo.setAttribute("position", src.getAttribute("position").clone());
    geo.setAttribute("color", src.getAttribute("color"));
    const uv = src.getAttribute("uv"), n = geo.getAttribute("position").count, tint = new Float32Array(n), code = new Float32Array(n);
    for (let i = 0; uv && i < n; i++) {
      tint[i] = packed ? Math.floor(uv.getX(i) / 2 + 0.25) : uv.getX(i);
      // street.glb packs a lens code into v (blender/props/group_street.py; the glTF export flipped v)
      if (packed) code[i] = Math.floor((1 - uv.getY(i)) / 2 + 0.25);
    }
    geo.setAttribute("aTint", new THREE.BufferAttribute(tint, 1));
    if (packed) geo.setAttribute("aCode", new THREE.BufferAttribute(code, 1));
    geo.applyMatrix4(mesh.matrixWorld);
    out.set(name, geo);
  });
  return out;
}

// unlit, baked colours; a piece's tint colours only the parts its model marks
export function tintMaterial(key = "real-things") {
  const mat = flatMaterial();
  mat.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute float aTint;")
      .replace("#include <color_vertex>", /* glsl */`
        #if defined( USE_COLOR_ALPHA )
          vColor = vec4( 1.0 );
        #elif defined( USE_COLOR ) || defined( USE_INSTANCING_COLOR )
          vColor = vec3( 1.0 );
        #endif
        #ifdef USE_COLOR
          vColor *= color;
        #endif
        #ifdef USE_INSTANCING_COLOR
          vColor.xyz *= mix( vec3( 1.0 ), instanceColor.xyz, aTint );
        #endif`);
  };
  mat.customProgramCacheKey = () => key;
  return mat;
}

// the signal heads' material: the baked colours, and the lens whose code matches the head's lit code glowing
export function headMaterial() {
  const mat = flatMaterial();
  mat.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute float aCode;\nattribute float aLit;")
      .replace("#include <color_vertex>", /* glsl */`#include <color_vertex>
        if ( aCode > 0.5 && aCode < 5.5 ) {
          float on = 1.0 - step( 0.5, abs( aCode - aLit ) );
          vec3 dim = vec3( 0.07, 0.05, 0.06 );
          vec3 lit = vec3( 0.95, 0.97, 1.0 );
          if ( aCode < 1.5 ) { dim = vec3( 0.2, 0.05, 0.045 ); lit = vec3( 1.0, 0.13, 0.07 ); }
          else if ( aCode < 2.5 ) { dim = vec3( 0.18, 0.11, 0.03 ); lit = vec3( 1.0, 0.5, 0.04 ); }
          else if ( aCode < 3.5 ) { dim = vec3( 0.03, 0.12, 0.08 ); lit = vec3( 0.2, 1.0, 0.5 ); }
          else if ( aCode < 4.5 ) { dim = vec3( 0.12, 0.06, 0.035 ); lit = vec3( 1.0, 0.36, 0.08 ); }
          vColor.xyz = mix( dim, lit, on );
        }`);
  };
  mat.customProgramCacheKey = () => "real-signal-heads";
  return mat;
}
const LIT = { dark: 0, red: 1, amber: 2, green: 3, hand: 4, walk: 5 };

export const realThingsLayer = {
  id: "real-things",
  needs: ["real-walk"],
  label: "street things",
  async build({ stage, layers, settings }) {
    const index = await loadIndex();
    const walk = layers.get("real-walk").actions;
    const hidden = new Set([...(settings?.off || [])].filter(id => id.startsWith("real-things:")).map(id => id.slice(12)));
    const loader = new GLTFLoader();
    const [street, props] = await Promise.all([
      loader.loadAsync(url("models/props/street.glb")).catch(() => null),
      loader.loadAsync(url("models/props/props.glb")).catch(() => null),
    ]);
    /** @type {Map<string, THREE.BufferGeometry>} */
    const models = new Map();
    for (const [k, g] of geometries(street, "street", true)) models.set(`street:${k}`, g);
    for (const [k, g] of geometries(props, "prop", false)) models.set(`props:${k}`, g);
    models.set("kit:linknyc", linknycGeometry());
    models.set("kit:stop", stopGeometry());
    const geoOf = { ...KIT, linknyc: "kit:linknyc", stop: "kit:stop" };

    const material = tintMaterial();
    const lensMaterial = headMaterial();
    const group = new THREE.Group();
    group.name = "real-things";
    // every piece: where it stands, which way it faces and its tint; signals add their two heads
    let seed = 1016;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const kinds = index.things?.kinds || {};
    /** @type {Map<string, { x: number, y: number, z: number, yaw: number, tint: number, reach: number, kind: string, id: any, head?: string, lit?: number, node?: any, group?: any, slot?: number, shows?: string }[]>} */
    const pieces = new Map();
    const add = (geo, it) => { if (!pieces.has(geo)) pieces.set(geo, []); pieces.get(geo).push({ kind, id, ...it }); };
    let kind = "", id = null;
    for (const [k, list] of Object.entries(kinds)) {
      kind = k;
      const ids = index.things?.ids?.[k] || [];
      for (const [j, [x, z, yaw]] of list.entries()) {
        id = ids[j] ?? null;
        const y = walk.height(x, z);
        const tint = kind === "hydrant" ? HYDRANT[Math.floor(rnd() * HYDRANT.length)] : kind === "tree" ? LEAVES[Math.floor(rnd() * LEAVES.length)] : 0xffffff;
        if (kind === "signal") {
          add(geoOf.signal, { x, y, z, yaw: 0, tint, reach: REACH.signal });
          const fx = Math.sin(yaw), fz = Math.cos(yaw);
          add(geoOf.signal_head, { x: x + fx * 0.36, y: y + 4.2, z: z + fz * 0.36, yaw, tint, reach: REACH.signal, head: "vehicle", lit: 0 });
          add(geoOf.walk_head, { x: x + fx * 0.36, y: y + 2.35, z: z + fz * 0.36, yaw, tint, reach: REACH.signal * 0.7, head: "walk", lit: 0 });
        } else add(geoOf[kind], { x, y, z, yaw, tint, reach: REACH[kind] });
      }
    }
    //(review onboarding, "Can I cross now?"): the map has 260 signal poles, one per mapped signal, so most
    // crossings have no walk head a walker at its kerb can see, and a vision model asked "can I go?" there had nothing
    // to read: a fault of the city, never of the model. Here each signalled crossing of the sample junctions gets a pole
    // with a walk head just past each end, beside the zebra, facing across to the other end (where the walker waiting
    // to cross looks), tied to that crossing's own signal (it.fixed: a corner ends two crossings, so the nearest-centre
    // match could take the wrong one). A sample first (rule for city changes: one junction, before and after
    //pictures, then grow): CROSSING_HEAD_NODES. The poles are not in footprints: thin, at the kerb's edge.
    const net = layers.get("real-roadnet")?.actions?.net?.() ?? null;
    if (net && geoOf.walk_head) {
      kind = "signal";
      for (const n of net.nodes) {
        if (!CROSSING_HEAD_NODES.has(n.id)) continue;
        for (const slot of n.zebras || []) {
          const zb = net.zebras[slot];
          if (!zb) continue;
          const ring = zb.rings.flat();
          const [dx, dz] = zb.dir;                  // along the road
          const ax = -dz, az = dx;                  // across it: the crossing's way
          const cx = ring.reduce((a, p) => a + p[0], 0) / ring.length, cz = ring.reduce((a, p) => a + p[1], 0) / ring.length;
          let lo = Infinity, hi = -Infinity;
          for (const p of ring) { const t = (p[0] - cx) * ax + (p[1] - cz) * az; lo = Math.min(lo, t); hi = Math.max(hi, t); }
          const side = (zb.width || 3) / 2 + CROSSING_HEAD_SIDE_M;
          for (const [t, sign] of [[lo - CROSSING_HEAD_BACK_M, 1], [hi + CROSSING_HEAD_BACK_M, -1]]) {
            const x = cx + ax * t + dx * side, z = cz + az * t + dz * side;
            const fx = ax * sign, fz = az * sign;   // facing across, to the other end
            const yaw = Math.atan2(fx, fz);
            const y = walk.height(x, z);
            id = `crossing:${slot}:${sign > 0 ? "a" : "b"}`;
            add(geoOf.signal, { x, y, z, yaw: 0, tint: 0xffffff, reach: REACH.signal });
            add(geoOf.walk_head, { x: x + fx * 0.36, y: y + 2.35, z: z + fz * 0.36, yaw, tint: 0xffffff, reach: REACH.signal * 0.7,
              head: "walk", lit: 0, fixed: slot, fixedNode: n.id });
          }
        }
      }
    }
    const meshes = [];
    for (const [name, list] of pieces) {
      const geo = models.get(name);
      if (!geo) { console.warn(`real-things: no model ${name}`); continue; }
      const heads = !!list[0]?.head;
      // a head's lit lens, per instance
      const aLit = heads ? new THREE.InstancedBufferAttribute(new Float32Array(list.length), 1).setUsage(THREE.DynamicDrawUsage) : null;
      if (aLit) geo.setAttribute("aLit", aLit);
      const mesh = new THREE.InstancedMesh(geo, heads ? lensMaterial : material, list.length);
      mesh.name = `real-things:${name}`;
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      meshes.push({ name, mesh, list, drawn: 0, items: [], aLit });
    }
    stage.scene.add(group);
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), c = new THREE.Color();
    let last = null;
    function repack(force = false) {
      const p = stage.camera.position;
      if (!force && last && Math.hypot(p.x - last[0], p.z - last[1]) < MOVE) return;
      last = [p.x, p.z];
      for (const k of meshes) {
        let n = 0;
        k.items.length = 0;
        for (const it of k.list) {
          if (hidden.has(it.kind)) continue;
          if (Math.abs(it.x - p.x) > it.reach + MOVE || Math.abs(it.z - p.z) > it.reach + MOVE) continue;
          if (Math.hypot(it.x - p.x, it.z - p.z) > it.reach + MOVE) continue;
          m4.compose(v.set(it.x, it.y, it.z), q.setFromAxisAngle(up, it.yaw), one);
          k.mesh.setMatrixAt(n, m4);
          k.mesh.setColorAt(n, c.setHex(it.tint));
          if (k.aLit) k.aLit.setX(n, it.lit);
          k.items[n] = it;
          n++;
        }
        k.mesh.count = n;
        k.drawn = n;
        if (k.aLit) k.aLit.needsUpdate = true;
        k.mesh.instanceMatrix.needsUpdate = true;
        if (k.mesh.instanceColor) k.mesh.instanceColor.needsUpdate = true;
        k.mesh.visible = n > 0;
      }
    }
    repack(true);

    // ---- what each signal head shows -----------------------------------------------------------------------------
    // each head is matched once to the road network: a vehicle head to the approach across its junction that faces it
    // (the in-link whose way runs most against the head's facing), a walk head to the crossing nearest its pole
    const headItems = meshes.filter(k => k.aLit).flatMap(k => k.list);
    let matchedTo = null;
    function matchHeads(net) {
      if (matchedTo === net) return;
      matchedTo = net;
      for (const it of headItems) {
        if (it.fixed) { it.node = net ? it.fixedNode : null; it.group = null; it.slot = net ? it.fixed : 0; continue; }  //
        it.node = null; it.group = null; it.slot = 0;
        if (!net) continue;
        let best = null, bestD = 40;
        for (const n of net.nodes) { const d = Math.hypot(n.x - it.x, n.z - it.z); if (d < bestD) { bestD = d; best = n; } }
        if (!best) continue;
        it.node = best.id;
        const fx = Math.sin(it.yaw), fz = Math.cos(it.yaw);
        if (it.head === "vehicle") {
          let dot = Infinity;
          for (const g of best.groups) for (const li of g.links) {
            const e = net.edges[li], d = e.dx * fx + e.dz * fz;
            if (d < dot) { dot = d; it.group = g.key; }
          }
        } else {
          let dz = Infinity;
          for (const slot of best.zebras) {
            const ring = net.zebras[slot]?.rings.flat();
            if (!ring) continue;
            const cx = ring.reduce((a, p) => a + p[0], 0) / ring.length, cz = ring.reduce((a, p) => a + p[1], 0) / ring.length;
            const d = Math.hypot(cx - it.x, cz - it.z);
            if (d < dz) { dz = d; it.slot = slot; }
          }
        }
      }
    }
    const shows = { dark: 0, red: 0, amber: 0, green: 0, walk: 0, flash: 0, hand: 0 };
    function relight() {
      const signals = layers.isOn("real-signals") ? layers.get("real-signals").actions : null;
      matchHeads(signals ? layers.get("real-roadnet")?.actions?.net?.() ?? null : null);
      const blink = signals ? Math.floor(signals.now() * 2) % 2 === 0 : false;
      for (const key in shows) shows[key] = 0;
      let changed = false;
      for (const it of headItems) {
        let name = "dark", lit = 0;
        if (signals && it.node !== null) {
          if (it.head === "vehicle") {
            const l = it.group ? signals.light(it.node, it.group) : null;
            name = l ? (l.go ? (l.amber ? "amber" : "green") : "red") : "dark";
            lit = LIT[name];
          } else if (it.slot) {
            const z = signals.zebra(it.slot);
            if (z.controlled) { name = z.walk ? "walk" : z.flash ? "flash" : "hand"; lit = name === "flash" ? (blink ? LIT.hand : 0) : LIT[name]; }
          }
        }
        shows[name]++;
        it.shows = name;
        if (it.lit !== lit) { it.lit = lit; changed = true; }
      }
      if (!changed) return;
      for (const k of meshes) {
        if (!k.aLit) continue;
        for (let n = 0; n < k.mesh.count; n++) k.aLit.setX(n, k.items[n].lit);
        k.aLit.needsUpdate = true;
      }
    }
    relight();

    // the walk network's stamps: a disc or a box (x, z, half length, half width, compass yaw of the long side)
    const FOOT = { tree: 0.5, hydrant: 0.28, signal: 0.2, stop: 0.12 };
    const BOX = { seating: [0.95, 0.3], bus_shelter: [3.05, 1.0], linknyc: [0.45, 0.17] };
    const discs = [], boxes = [];
    for (const [kind, list] of Object.entries(kinds)) {
      for (const [x, z, yaw] of list) {
        if (FOOT[kind]) discs.push([x, z, FOOT[kind]]);
        // a model's long side is its x axis, turned by yaw to (cos, -sin): compass yaw pi / 2 - yaw
        else if (BOX[kind]) boxes.push([x, z, BOX[kind][0], BOX[kind][1], Math.PI / 2 - yaw]);
      }
    }
    return {
      actions: {
        footprints: () => ({ discs, boxes }),
        list: kind => (kinds[kind] || []).map(([x, z, yaw]) => ({ x, z, yaw })),
        hide(kind, on = true) { if (on) hidden.add(kind); else hidden.delete(kind); repack(true); return [...hidden]; },
        hidden: () => [...hidden],
        // the record of instance i of a drawn mesh (by its name), for the hover card
        pick(name, i) { const k = meshes.find(m => m.mesh.name === name); const it = k?.items[i]; return it ? { kind: it.kind, id: it.id, x: it.x, z: it.z } : null; },
        near: (x, z, r = 5) => Object.entries(kinds).flatMap(([kind, list]) => list.filter(([px, pz]) => Math.hypot(px - x, pz - z) <= r).map(([px, pz]) => ({ kind, x: px, z: pz }))),
        // every signal head, what it shows now and what it is matched to
        heads: () => headItems.map(it => ({ type: it.head, x: +it.x.toFixed(2), z: +it.z.toFixed(2), node: it.node,
          group: it.group, slot: it.slot, shows: it.shows || "dark" })),
      },
      report: () => ({
        counts: Object.fromEntries(Object.entries(kinds).map(([k, l]) => [k, l.length])),
        drawn: Object.fromEntries(meshes.map(k => [k.name, k.drawn])),
        models: Object.fromEntries(Object.keys(kinds).map(k => [k, geoOf[k]])),
        hidden: [...hidden],
        heads: { ...shows },
      }),
      update() { repack(); relight(); },
      dispose() {
        stage.scene.remove(group);
        for (const k of meshes) k.mesh.dispose();
        for (const g of models.values()) g.dispose();
        material.dispose();
        lensMaterial.dispose();
      },
    };
  },
};
