// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/layers/things.js, its signal heads from tag N13-moving-life (commit 5b96ada); adapted for California (below).
// C04 stage 5, the things layer: the frozen map's street things as kit pieces, each kind one instanced draw: trees
// (NYC World's street tree, props/props.glb), signals (its pole with a vehicle head facing the approach's drivers
//and a walk head facing across the approach road), hydrants, benches, bus shelters, lamp posts, mailboxes and litter baskets (props/street.glb), stop and
// yield signs, bike racks and drinking fountains (made here, src/real/kit.js). Copied from NYC World, commit
// 9030633, web/src/real/layers/things.js, and adapted: California's kinds, each piece's height from the build
// (data/things.json), and a reach per kind. Only the pieces within reach of the camera are drawn, repacked when the
//camera moves 15 m. Inside the downtowns they stand in the walker's way: footprints stamps them on the walk network.
//
// C06: the signal heads show the signals' phase (the signals layer), as NYC World's N13 does it (tag N13-moving-life,
// commit 5b96ada, web/src/real/layers/things.js, copied): each vehicle head the light of the approach that faces it
// across its junction (red, amber, green), each walk head the walk signal of the crossing nearest its pole (the
// walking figure, the flashing and the steady hand); dark where the junction is outside the traffic's window or the
// signals are off. Each lens carries its code in the model (street.glb: 1 red, 2 amber, 3 green, 4 hand, 5 walk), and
// the shader lights the one each head's code names.
//
//Actions: footprints { discs, boxes }, list(kind), near(x, z, r), heads each signal head with what it shows now.
//report: counts (pieces per kind, from the map), drawn (per model now), models (which kit piece each kind is),
// heads (how many show each light).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadIndex, loadJson, url, flatMaterial } from "../data.js";
import { stopGeometry, yieldGeometry, bikeRackGeometry, fountainGeometry } from "../kit.js";
import { upgraded } from "../../core/upgrades.js";
import { loadStreetTrees, treeModels, treePieces, NONE, NEAR_M } from "./street_trees.js";

const REACH = { tree: 520, signal: 520, stop_sign: 300, give_way: 300, hydrant: 240, bench: 260, bus_stop: 420,
  lamp: 420, mailbox: 220, litter: 220, bike_rack: 200, fountain: 200 };
const KIT = { tree: "props:street_tree", hydrant: "street:hydrant", bench: "street:bench", bus_stop: "street:bus_shelter",
  lamp: "street:lamp_post", mailbox: "street:mailbox", litter: "street:trash_can", signal: "street:signal_pole",
  signal_head: "street:signal_head", walk_head: "street:walk_head", stop_sign: "kit:stop", give_way: "kit:yield",
  bike_rack: "kit:bike_rack", fountain: "kit:fountain" };
const HYDRANT = [0xd8c43a, 0xd8c43a, 0xe0e0d8, 0xc8553d]; // San Francisco's are mostly yellow or white
const LEAVES = [0x6f9a4f, 0x7fa85a, 0x5f8a48, 0x8db36a, 0x6a9450];
const MOVE = 15;

// a model's geometry with its tint mask (aTint, from its packed UV: props.glb keeps it in u, street.glb in u / 2);
// the cars layer reads vehicles/traffic.glb the same way
export function geometries(gltf, attr, packed) {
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
      // C06 (NYC World's N13): street.glb packs a lens code into v (the glTF export flipped v)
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
export function tintMaterial(key = "things") {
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

// C06 (NYC World's N13 headMaterial, copied): the signal heads' material: the baked colours, and the lens whose code
// matches the head's lit code glowing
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
  mat.customProgramCacheKey = () => "signal-heads";
  return mat;
}
const LIT = { dark: 0, red: 1, amber: 2, green: 3, hand: 4, walk: 5 };

export const thingsLayer = {
  id: "things",
  needs: ["ground"],
  label: "street things",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const loader = new GLTFLoader();
    const [street, props, data, st] = await Promise.all([
      loader.loadAsync(url("models/props/street.glb")).catch(() => null),
      loader.loadAsync(url("models/props/props.glb")).catch(() => null),
      loadJson(index.things.file),
      //(?upgrade=trees: the trees' kinds and sizes, and the moves off the drawn roadway, street_trees.js)
      upgraded("trees") ? loadStreetTrees() : null,
    ]);
    /** @type {Map<string, THREE.BufferGeometry>} */
    const models = new Map();
    for (const [k, g] of geometries(street, "street", true)) models.set(`street:${k}`, g);
    for (const [k, g] of geometries(props, "prop", false)) models.set(`props:${k}`, g);
    models.set("kit:stop", stopGeometry());
    models.set("kit:yield", yieldGeometry());
    models.set("kit:bike_rack", bikeRackGeometry());
    models.set("kit:fountain", fountainGeometry());
    if (st) for (const [k, g] of treeModels()) models.set(k, g);
    const material = tintMaterial();
    const lensMaterial = headMaterial();
    const group = new THREE.Group();
    group.name = "things";
    let seed = 1016;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const kinds = data.kinds || {};
    const pieces = new Map();
    const add = (geo, it) => { if (!pieces.has(geo)) pieces.set(geo, []); pieces.get(geo).push(it); };
    // (?upgrade=trees: where each piece is drawn, for the walker's stamps; the map's own places otherwise)
    const drawnKinds = st ? {} : kinds;
    const upgrade = { trees: 0, trees_moved: 0, trees_hidden: 0, furniture_moved: 0, furniture_hidden: 0 };
    for (const [kind, list] of Object.entries(kinds)) {
      if (!KIT[kind]) continue;
      for (const [x0, y0, z0, yaw0] of list) {
        let x = x0, y = y0, z = z0, yaw = yaw0, moved = null;
        if (st) {
          const f = st.lookup(kind, x0, z0);
          const out = (drawnKinds[kind] ||= []);
          if (f && (f[2] || f[3])) { x = x0 + f[2]; z = z0 + f[3]; moved = [x0, z0, y0]; }
          if (kind === "tree") {
            upgrade.trees++;
            if (f && f[4] === NONE) { upgrade.trees_hidden++; continue; }
            if (moved) upgrade.trees_moved++;
            for (const p of treePieces({ x, y, z }, f, rnd)) add(p.name, { ...p, reach: p.reach ?? REACH.tree, moved });
            out.push([x, y, z, 0]);
            continue;
          }
          if (f?.[5]) { upgrade.furniture_hidden++; continue; }
          if (moved) upgrade.furniture_moved++;
          if (f && f[4] != null) yaw = f[4];
          out.push([x, y, z, yaw]);
        }
        const tint = kind === "hydrant" ? HYDRANT[Math.floor(rnd() * HYDRANT.length)] : kind === "tree" ? LEAVES[Math.floor(rnd() * LEAVES.length)] : 0xffffff;
        if (kind === "signal") {
          add(KIT.signal, { x, y, z, yaw: 0, tint, reach: REACH.signal });
          const fx = Math.sin(yaw), fz = Math.cos(yaw);
          add(KIT.signal_head, { x: x + fx * 0.36, y: y + 4.2, z: z + fz * 0.36, yaw, tint, reach: REACH.signal, head: "vehicle", lit: 0 });
          //(signs2: the walk head faced the drivers with the vehicle head; it faces across the approach
          //road the pole stands at the right kerb of (the build's poles: near right at the stop line, or far right
          //past the cross road, src/city3d/signs.py control_things), to the people waiting on the far kerb of that
          //crossing: a quarter turn to the drivers' left, on the pole's side toward the road)
          const wyaw = yaw - Math.PI / 2, wx = Math.sin(wyaw), wz = Math.cos(wyaw);
          add(KIT.walk_head, { x: x + wx * 0.3, y: y + 2.35, z: z + wz * 0.3, yaw: wyaw, tint, reach: REACH.signal * 0.7, head: "walk", lit: 0 });
        } else add(KIT[kind], { x, y, z, yaw, tint, reach: REACH[kind], moved });
      }
    }
    const meshes = [];
    for (const [name, list] of pieces) {
      const geo = models.get(name);
      if (!geo) { console.warn(`things: no model ${name}`); continue; }
      const cap = Math.min(list.length, 6000);
      const heads = !!list[0]?.head;
      // C06: a head's lit lens, per instance
      const aLit = heads ? new THREE.InstancedBufferAttribute(new Float32Array(cap), 1).setUsage(THREE.DynamicDrawUsage) : null;
      if (aLit) geo.setAttribute("aLit", aLit);
      const mesh = new THREE.InstancedMesh(geo, heads ? lensMaterial : material, cap);
      mesh.name = `things:${name}`;
      mesh.frustumCulled = false;
      mesh.count = 0;
      mesh.setColorAt(0, new THREE.Color(1, 1, 1));
      group.add(mesh);
      meshes.push({ name, mesh, list, cap, drawn: 0, items: [], aLit });
    }
    stage.scene.add(group);
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), c = new THREE.Color();
    const sc = new THREE.Vector3();
    const groundAt = layers?.get("ground")?.actions?.height;
    let last = null;
    function repack(force = false) {
      const p = stage.camera.position;
      if (!force && last && Math.hypot(p.x - last[0], p.z - last[1]) < MOVE) return;
      last = [p.x, p.z];
      for (const k of meshes) {
        let n = 0;
        for (const it of k.list) {
          if (n >= k.cap) break;
          if (Math.abs(it.x - p.x) > it.reach + MOVE || Math.abs(it.z - p.z) > it.reach + MOVE) continue;
          if (Math.hypot(it.x - p.x, it.z - p.z) > it.reach + MOVE) continue;
          // (?upgrade=trees: a tree's near and far models each on their side of NEAR_M; a piece moved off the roadway
          // keeps its height above the ground where it now stands)
          if (it.band && (it.band === "near") !== (Math.hypot(it.x - p.x, it.z - p.z) <= NEAR_M)) continue;
          if (it.moved && groundAt) it.y = it.moved[2] + groundAt(it.x, it.z) - groundAt(it.moved[0], it.moved[1]);
          m4.compose(v.set(it.x, it.y, it.z), q.setFromAxisAngle(up, it.yaw), it.scale ? sc.fromArray(it.scale) : one);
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

    // ---- C06 (NYC World's N13): what each signal head shows --------------------------------------------------------
    // each head is matched to the road network's window once per window: a vehicle head to the approach across its
    // junction that faces it (the in-link whose way runs most against the head's facing), a walk head to the crossing
    // nearest its pole
    const headItems = meshes.filter(k => k.aLit).flatMap(k => k.list);
    let matchedTo = -1;
    function matchHeads(roads) {
      const version = roads ? roads.version() : -1;
      if (matchedTo === version) return;
      matchedTo = version;
      const net = roads?.net();
      for (const it of headItems) {
        it.node = null; it.group = null; it.slot = 0;
        if (!net) continue;
        const best = net.nodeNear(it.x, it.z, 40);
        if (!best) continue;
        it.node = best.id;
        const fx = Math.sin(it.yaw), fz = Math.cos(it.yaw);
        if (it.head === "vehicle") {
          let dot = Infinity;
          for (const g of best.groups) for (const li of g.links) {
            const e = net.byId.get(`L${li}`);
            if (!e) continue;
            const d = e.dx * fx + e.dz * fz;
            if (d < dot) { dot = d; it.group = g.key; }
          }
        } else {
          // (signs2: the crossing it faces along, the nearest of those ahead of its face; else the nearest)
          let dz = Infinity;
          for (const slot of best.zebras) {
            const ring = net.zebras[slot]?.rings.flat();
            if (!ring) continue;
            const cx = ring.reduce((a, p) => a + p[0], 0) / ring.length, cz = ring.reduce((a, p) => a + p[1], 0) / ring.length;
            const d = Math.hypot(cx - it.x, cz - it.z), ahead = ((cx - it.x) * fx + (cz - it.z) * fz) / (d || 1);
            const score = d + (ahead > 0.3 ? 0 : 1000);
            if (score < dz) { dz = score; it.slot = slot; }
          }
        }
      }
    }
    const shows = { dark: 0, red: 0, amber: 0, green: 0, walk: 0, flash: 0, hand: 0 };
    function relight() {
      const signals = layers?.isOn("signals") ? layers.get("signals").actions : null;
      matchHeads(signals && layers.isOn("roadnet") ? layers.get("roadnet").actions : null);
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
    const FOOT = { tree: 0.5, hydrant: 0.28, signal: 0.2, stop_sign: 0.12, give_way: 0.12, lamp: 0.2, mailbox: 0.3,
      litter: 0.3, fountain: 0.3 };
    const BOX = { bench: [0.95, 0.3], bus_stop: [3.05, 1.0], bike_rack: [0.9, 0.2] };
    const discs = [], boxes = [];
    for (const [kind, list] of Object.entries(drawnKinds)) {
      for (const [x, , z, yaw] of list) {
        if (FOOT[kind]) discs.push([x, z, FOOT[kind]]);
        else if (BOX[kind]) boxes.push([x, z, BOX[kind][0], BOX[kind][1], Math.PI / 2 - yaw]);
      }
    }
    return {
      actions: {
        footprints: () => ({ discs, boxes }),
        list: kind => (kinds[kind] || []).map(([x, y, z, yaw]) => ({ x, y, z, yaw })),
        near: (x, z, r = 5) => Object.entries(kinds).flatMap(([kind, list]) => list.filter(([px, , pz]) => Math.hypot(px - x, pz - z) <= r).map(([px, py, pz]) => ({ kind, x: px, y: py, z: pz }))),
        // (?upgrade=trees) the pieces drawn now within r of a point: model, where, size
        drawn: (x, z, r = 20) => meshes.flatMap(k => k.items.slice(0, k.mesh.count).filter(it => Math.hypot(it.x - x, it.z - z) <= r)
          .map(it => ({ model: k.name, x: +it.x.toFixed(2), y: +it.y.toFixed(2), z: +it.z.toFixed(2), scale: it.scale || null,
            moved: it.moved ? [it.moved[0], it.moved[1]] : null }))),
        // C06: every signal head matched to a junction, what it shows now and what it is matched to
        heads: () => headItems.filter(it => it.node !== null).map(it => ({ type: it.head, x: +it.x.toFixed(2), z: +it.z.toFixed(2),
          node: it.node, group: it.group, slot: it.slot, shows: it.shows || "dark" })),
      },
      report: () => ({
        counts: Object.fromEntries(Object.entries(kinds).map(([k, l]) => [k, l.length])),
        drawn: Object.fromEntries(meshes.map(k => [k.name, k.drawn])),
        models: Object.fromEntries(Object.keys(kinds).map(k => [k, KIT[k] || null])),
        heads: { ...shows },
        ...(st ? { upgrade } : {}),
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
