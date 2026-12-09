//the car park layer (the Park tasks C28 to C30): one surface car park a task puts down, drawn
// on its real outline (OpenStreetMap, ODbL), with its painted spaces, the number post at the head of each space, the
// disabled and reserved spaces' markings, and the cars parked in it. Nothing is drawn until a task asks (place);
// ?off=lot hides it. The car's way in and round it is src/car/lot.js.
//
// place(spec): { id, name, outline: [[x, z]...], spaces: [{ n, x, z, dir: [dx, dz], len, width, kind, taken, car }],
// entry: { x, z }, sign: { x, z, facing, text } } (kind: "plain", "disabled" or "reserved"; car: { kind, colour } of the
// car parked there when taken; dir the way a car drives into the space, its nose toward the head). The markings follow
// California's: white space lines, a blue disabled space with the International Symbol of Access painted in it and a
// blue sign at its head (California Vehicle Code 22511.7 and 22511.8), a reserved space with RESERVED painted and on
//its post. clear; list the spaces; posts each number plate's middle and the way it faces. report: spaces.
//(CA T15c) A car that pulls into a space during the call (src/car/lot.js take) is drawn where the car's lot
// says it is each update, in the parked cars' models and plates; nothing is drawn for it in any other task.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { url } from "../data.js";
import { geometries, tintMaterial } from "./things.js";
import { KINDS } from "../../traffic/kinds.js";
import { PLATE, plateTextureFor } from "../../car/body.js";
import { REAL_VEHICLES, loadVehicleModel, vehicleVariants, variantOf, seedOf, vehicleMaterial, realColour } from "../vehicle_look.js";

const LIFT = 0.05;           // the asphalt over the ground, metres (the markings a centimetre more)
const PLATE_W = 0.62, PLATE_H = 0.5, PLATE_Y = 1.95, POST_H = 2.3;

function canvasTex(w, h, paint) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  paint(/** @type {CanvasRenderingContext2D} */ (c.getContext("2d")), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

// the International Symbol of Access (a person in a wheelchair), drawn in white in a box of size s at (x, y)
function isa(g, x, y, s, colour = "#ffffff") {
  g.save(); g.translate(x, y); g.scale(s / 100, s / 100);
  g.strokeStyle = colour; g.fillStyle = colour; g.lineCap = "round"; g.lineJoin = "round";
  g.beginPath(); g.arc(42, 14, 9, 0, Math.PI * 2); g.fill();                    // the head
  g.lineWidth = 11;
  g.beginPath(); g.moveTo(40, 28); g.lineTo(44, 58); g.lineTo(70, 58); g.lineTo(80, 86); g.stroke();   // the body and legs
  g.beginPath(); g.moveTo(42, 40); g.lineTo(64, 40); g.stroke();                // the arm
  g.lineWidth = 8;
  g.beginPath(); g.arc(44, 70, 24, -0.35 * Math.PI, 1.15 * Math.PI); g.stroke(); // the wheel
  g.restore();
}

function plateTex(q) {
  const kind = q.kind || "plain";
  return canvasTex(256, 206, (g, w, h) => {
    g.fillStyle = kind === "disabled" ? "#1d4fa3" : "#f7f5ee"; g.fillRect(0, 0, w, h);
    g.strokeStyle = kind === "disabled" ? "#f7f5ee" : "#20242a"; g.lineWidth = 10; g.strokeRect(5, 5, w - 10, h - 10);
    g.textAlign = "center"; g.textBaseline = "middle";
    if (kind === "disabled") {
      isa(g, 18, 34, 120);
      g.fillStyle = "#ffffff"; g.font = "800 92px Roboto, Arial, sans-serif"; g.fillText(String(q.n), 192, 100);
    } else if (kind === "reserved") {
      g.fillStyle = "#c0141c"; g.font = "800 46px Roboto, Arial, sans-serif"; g.fillText("RESERVED", w / 2, 52);
      g.fillStyle = "#15181d"; g.font = "800 104px Roboto, Arial, sans-serif"; g.fillText(String(q.n), w / 2, 140);
    } else {
      g.fillStyle = "#15181d"; g.font = "800 150px Roboto, Arial, sans-serif"; g.fillText(String(q.n), w / 2, h / 2 + 6);
    }
  });
}

// what is painted on the ground in a space: the disabled symbol, or RESERVED (read from the lane, near the mouth)
function groundTex(kind) {
  return canvasTex(256, 384, (g, w, h) => {
    g.clearRect(0, 0, w, h);
    if (kind === "disabled") isa(g, 40, 100, 180);
    else if (kind === "reserved") {
      g.fillStyle = "#ffffff"; g.font = "800 64px Roboto, Arial, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
      g.save(); g.translate(w / 2, h / 2); g.fillText("RESERVED", 0, 0); g.restore();
    }
  });
}

function signTex(text) {
  return canvasTex(1024, 384, (g, w, h) => {
    g.fillStyle = "#16365f"; g.fillRect(0, 0, w, h);
    g.strokeStyle = "#f7f5ee"; g.lineWidth = 14; g.strokeRect(10, 10, w - 20, h - 20);
    g.fillStyle = "#f7f5ee"; g.textAlign = "center"; g.textBaseline = "middle";
    g.font = "800 200px Roboto, Arial, sans-serif"; g.fillText("P", 150, h / 2 + 8);
    const [a, b] = String(text || "PUBLIC PARKING").split(". ");
    g.font = "800 92px Roboto, Arial, sans-serif"; g.fillText(a, 610, b ? 130 : h / 2);
    if (b) { g.font = "600 70px Roboto, Arial, sans-serif"; g.fillText(b, 610, 260); }
  });
}

export const lotLayer = {
  id: "lot",
  needs: ["ground"],
  label: "car park",
  async build({ stage, layers }) {
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "lot";
    stage.scene.add(group);
    let gltf = null;
    const owned = [];
    let spec = null, grounded = false;
    let kit = null;                 // (CA T15c: the parked cars' models, kept for a car that pulls in later)
    const takers = new Map();       // (space: its car's node)
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { grounded = false; });
    const keep = o => { owned.push(o); return o; };

    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0;
      group.clear();
      spec = null;
      kit = null;
      takers.clear();
    }

    // a flat quad on the ground: centre (x, z), along (ux, uz) for length l, across for width w, at height y
    function quad(mat, x, z, ux, uz, l, w, y) {
      const m = new THREE.Mesh(keep(new THREE.PlaneGeometry(w, l).rotateX(-Math.PI / 2)), mat);
      m.position.set(x, y, z);
      m.rotation.y = Math.atan2(ux, uz);
      group.add(m);
      return m;
    }

    async function place(s) {
      clear();
      if (!s) return [];
      spec = s;
      const out = s.outline.map(p => [+p[0], +p[1]]);
      const cx = out.reduce((t, p) => t + p[0], 0) / out.length, cz = out.reduce((t, p) => t + p[1], 0) / out.length;
      // the asphalt: the real outline, triangulated
      const contour = out.map(p => new THREE.Vector2(p[0], p[1]));
      if (THREE.ShapeUtils.isClockWise(contour)) contour.reverse();
      const tris = THREE.ShapeUtils.triangulateShape(contour, []);
      const pos = new Float32Array(tris.length * 9);
      tris.forEach((t, i) => t.forEach((k, j) => { pos[i * 9 + j * 3] = contour[k].x - cx; pos[i * 9 + j * 3 + 1] = 0; pos[i * 9 + j * 3 + 2] = contour[k].y - cz; }));
      const ag = keep(new THREE.BufferGeometry());
      ag.setAttribute("position", new THREE.BufferAttribute(pos, 3));
      const asphalt = new THREE.Mesh(ag, keep(new THREE.MeshBasicMaterial({ color: 0x4a4b50, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 })));
      asphalt.name = "lot:asphalt";
      const root = new THREE.Group();
      root.name = "lot:root";
      root.position.set(cx, 0, cz);
      root.add(asphalt);
      group.add(root);
      const white = keep(new THREE.MeshBasicMaterial({ color: 0xf2f0e8, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8 }));
      const blue = keep(new THREE.MeshBasicMaterial({ color: 0x2a5cb0, polygonOffset: true, polygonOffsetFactor: -3, polygonOffsetUnits: -6 }));
      const postMat = keep(new THREE.MeshBasicMaterial({ color: 0x6b6e75 }));
      const postGeo = keep(new THREE.CylinderGeometry(0.04, 0.04, POST_H, 8));
      const plateGeo = keep(new THREE.PlaneGeometry(PLATE_W, PLATE_H));
      const backGeo = keep(new THREE.BoxGeometry(PLATE_W + 0.04, PLATE_H + 0.04, 0.03));
      const groundTexs = { disabled: null, reserved: null };
      const yL = LIFT + 0.012;
      for (const q of s.spaces || []) {
        const [ux, uz] = q.dir, rx = -uz, rz = ux, len = +q.len || 5.2, w = +q.width || 2.7;
        // the two side lines, and a stop line at the head
        for (const sgn of [-1, 1]) quad(white, q.x + rx * sgn * w / 2 - cx, q.z + rz * sgn * w / 2 - cz, ux, uz, len, 0.12, yL).parent = root;
        quad(white, q.x + ux * len / 2 - cx, q.z + uz * len / 2 - cz, rx, rz, w, 0.12, yL).parent = root;
        if (q.kind === "disabled") quad(blue, q.x - cx, q.z - cz, ux, uz, len - 0.1, w - 0.14, yL - 0.004).parent = root;
        if (q.kind === "disabled" || q.kind === "reserved") {
          const tex = groundTexs[q.kind] ||= keep(groundTex(q.kind));
          const mat = keep(new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -5, polygonOffsetUnits: -10 }));
          // (painted near the mouth, upright to a driver coming down the lane toward the head: the top toward the head)
          const m = quad(mat, q.x - ux * len * 0.18 - cx, q.z - uz * len * 0.18 - cz, -ux, -uz, len * 0.55, w * 0.72, yL + 0.002);
          m.rotation.y = Math.atan2(ux, uz) + Math.PI;
          m.parent = root;
        }
        // the number post at the head, its plate facing down the space toward the lane
        const px = q.x + ux * (len / 2 + 0.25) - cx, pz = q.z + uz * (len / 2 + 0.25) - cz;
        const post = new THREE.Mesh(postGeo, postMat);
        post.position.set(px, POST_H / 2, pz);
        root.add(post);
        const pm = keep(new THREE.MeshBasicMaterial({ map: keep(plateTex(q)) }));
        const plate = new THREE.Mesh(plateGeo, pm);
        plate.name = `lot:plate:${q.n}`;
        plate.position.set(px - ux * 0.05, PLATE_Y, pz - uz * 0.05);
        plate.rotation.y = Math.atan2(-ux, -uz);
        root.add(plate);
        const back = new THREE.Mesh(backGeo, postMat);
        back.position.set(px - ux * 0.03, PLATE_Y, pz - uz * 0.03);
        back.rotation.y = Math.atan2(-ux, -uz);
        root.add(back);
      }
      // the cars parked in it (NYC World's traffic models, the traffic layer's own, each in its colour)
      gltf ||= await (REAL_VEHICLES ? loadVehicleModel() : new GLTFLoader().loadAsync(url("models/vehicles/traffic.glb")).catch(() => null));
      // (?upgrade=vehicles: each model of a kind, keyed "sedan", "sedan#1"; a car's model from its kind and colour, so
      //two cars a task made alike, of one kind and one colour, stay alike; geos keeps each kind's first model by name)
      const variants = REAL_VEHICLES ? vehicleVariants(gltf) : null;
      const geos = REAL_VEHICLES ? new Map([...variants].flatMap(([kind, list]) => list.map((g, i) => [i ? `${kind}#${i}` : kind, g])))
        : geometries(gltf, "kind", false);
      const modelOf = q => {
        const k = geos.has(q.car.kind) ? q.car.kind : "sedan";
        const i = REAL_VEHICLES ? variantOf(variants.get(k)?.length ?? 1, seedOf(`${k} ${q.car.colour || ""}`)) : 0;
        return i ? `${k}#${i}` : k;
      };
      const parked = (s.spaces || []).filter(q => q.taken && q.car);
      const byKind = new Map();
      for (const q of parked) { const k = modelOf(q); if (!byKind.has(k)) byKind.set(k, []); byKind.get(k).push(q); }
      const tint = keep(REAL_VEHICLES ? vehicleMaterial("lot") : tintMaterial("traffic")); // (?upgrade=vehicles: the real models, lit)
      const m4 = new THREE.Matrix4(), qt = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), sc = new THREE.Vector3(1, 1, 1);
      for (const [k, list] of byKind) {
        const geo = geos.get(k);
        if (!geo) continue;
        const im = new THREE.InstancedMesh(geo, tint, list.length);
        im.name = `lot:cars:${k}`;
        im.frustumCulled = false;
        list.forEach((q, i) => {
          qt.setFromAxisAngle(up, Math.atan2(q.dir[0], q.dir[1]));
          m4.compose(new THREE.Vector3(q.x - cx + q.dir[0] * 0.2, LIFT, q.z - cz + q.dir[1] * 0.2), qt, sc);
          im.setMatrixAt(i, m4);
          im.setColorAt(i, new THREE.Color(REAL_VEHICLES ? realColour(q.car.colour || "#c9c6c8") : (q.car.colour || "#c9c6c8")));
        });
        root.add(im);
      }
      //(the request: every parked car a plate front and back, each its own made-up text from the task,
      //in the driver's car's plate lettering and size, so no car is told apart by a plate alone)
      const carPlateGeo = keep(new THREE.PlaneGeometry(PLATE.widthM, PLATE.heightM));
      for (const q of parked) {
        if (!q.car.plate) continue;
        const k = geos.has(q.car.kind) ? q.car.kind : "sedan", L = (KINDS[k]?.size?.[1] ?? 4.6);
        const mat = keep(new THREE.MeshBasicMaterial({ map: keep(plateTextureFor(q.car.plate)) }));
        const [ux, uz] = q.dir, cx0 = q.x - cx + ux * 0.2, cz0 = q.z - cz + uz * 0.2;
        for (const [sgn, h] of [[1, 0.42], [-1, 0.55]]) {
          const m = new THREE.Mesh(carPlateGeo, mat);
          m.name = `lot:plate-car:${q.n}`;
          m.position.set(cx0 + ux * sgn * (L / 2 + 0.02), LIFT + h, cz0 + uz * sgn * (L / 2 + 0.02));
          m.rotation.y = Math.atan2(ux * sgn, uz * sgn);
          root.add(m);
        }
      }
      // the car park's sign by its entrance
      if (s.sign) {
        const sg = s.sign, node = new THREE.Group();
        node.position.set(+sg.x - cx, 0, +sg.z - cz);
        node.rotation.y = Math.PI - (+sg.facing || 0) * Math.PI / 180;
        for (const sx of [-0.85, 0.85]) { const p = new THREE.Mesh(keep(new THREE.BoxGeometry(0.08, 3.2, 0.08)), postMat); p.position.set(sx, 1.6, -0.05); node.add(p); }
        const f = new THREE.Mesh(keep(new THREE.PlaneGeometry(2.0, 0.75)), keep(new THREE.MeshBasicMaterial({ map: keep(signTex(sg.text)) })));
        f.position.set(0, 2.75, 0);
        node.add(f);
        root.add(node);
      }
      kit = { geos, modelOf, tint, carPlateGeo };
      grounded = false;
      update();
      return (s.spaces || []).map(q => String(q.n));
    }

    //(CA T15c) the cars pulling into a space, posed where the car's lot has them now
    function poseTakers() {
      if (!spec || !kit) return;
      const list = layers.get("car")?.actions?.lotState?.()?.takers;
      if (!list || !list.length) return;
      const root = group.getObjectByName("lot:root");
      if (!root) return;
      for (const k of list) {
        let node = takers.get(k.n);
        if (!node) {
          const q = { car: k.car };
          const key = kit.modelOf(q), geo = kit.geos.get(key);
          node = new THREE.Group();
          node.name = `lot:taker:${k.n}`;
          if (geo) {
            const im = new THREE.InstancedMesh(geo, kit.tint, 1);
            im.frustumCulled = false;
            im.setMatrixAt(0, new THREE.Matrix4());
            im.setColorAt(0, new THREE.Color(REAL_VEHICLES ? realColour(k.car.colour || "#c9c6c8") : (k.car.colour || "#c9c6c8")));
            node.add(im);
          }
          if (k.car.plate) {
            const kind = kit.geos.has(k.car.kind) ? k.car.kind : "sedan", Lc = (KINDS[kind]?.size?.[1] ?? 4.6);
            const mat = keep(new THREE.MeshBasicMaterial({ map: keep(plateTextureFor(k.car.plate)) }));
            for (const [sgn, h] of [[1, 0.42], [-1, 0.55]]) {
              const m = new THREE.Mesh(kit.carPlateGeo, mat);
              m.position.set(0, h, sgn * (Lc / 2 + 0.02));
              m.rotation.y = sgn > 0 ? 0 : Math.PI;
              node.add(m);
            }
          }
          root.add(node);
          takers.set(k.n, node);
        }
        node.position.set(k.x - root.position.x, LIFT, k.z - root.position.z);
        node.rotation.y = Math.atan2(k.dx, k.dz);
      }
    }

    function update() {
      poseTakers();
      if (!spec || grounded) return;
      const root = group.getObjectByName("lot:root");
      if (!root) return;
      // (the lot is flat: at the lowest ground under its corners, so no corner floats)
      const hs = spec.outline.map(p => groundAt(+p[0], +p[1])).filter(h => h != null);
      if (hs.length) { root.position.y = Math.min(...hs); grounded = hs.length === spec.outline.length; }
    }

    return {
      actions: {
        place: s => place(s),
        clear() { clear(); return []; },
        list: () => (spec?.spaces || []).map(q => ({ n: String(q.n), kind: q.kind || "plain", taken: !!q.taken, x: q.x, z: q.z, plate: q.car?.plate ?? null })),
        posts: () => (spec?.spaces || []).map(q => ({ n: String(q.n), x: +(q.x + q.dir[0] * ((+q.len || 5.2) / 2 + 0.2)).toFixed(2),
          z: +(q.z + q.dir[1] * ((+q.len || 5.2) / 2 + 0.2)).toFixed(2), y: PLATE_Y, facing: [-q.dir[0], -q.dir[1]] })),
      },
      update() { update(); },
      report: () => ({ spaces: spec?.spaces?.length ?? 0 }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); },
    };
  },
};
