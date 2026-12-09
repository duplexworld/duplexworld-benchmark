//the school pick-up layer (CA T7, school-pickup-line-not-bus-lane): what a task puts down
// by a school's kerb for its pick-up line, our own procedural drawing (no model, no random draw): traffic cones each with
// a small sign on a stand beside it (GRADE 3), and paint on a lane, a red transit lane with BUS ONLY in white letters as
// San Francisco paints its transit-only lanes, laid on the ground in short pieces so it follows a sloping street.
// Nothing is drawn until a task places it; ?off=school hides it.
//
// Actions: place({ cones: [{ id, x, z, facing, text }], paint: [{ id, from: [x, z], to: [x, z], width, colour?,
// words?: [{ at, text }] }] }) (facing: the way a cone's sign looks, degrees clockwise from north, as the car's; a paint
// strip from "from" to "to", width metres across, its words at "at" metres from "from", read by a driver coming from
//"from"), replacing anything up before; clear; list. report: cones, paint.
import * as THREE from "three";

const CONE_H = 0.72, CONE_R = 0.2;
const SIGN = { w: 0.62, h: 0.42, y: 1.05 };
const PIECE = 2.0;          // metres: the paint laid in pieces this long, each on the ground under it
const RAISE = 0.06;         // the paint over the ground

function canvasTex(w, h, paint) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  paint(/** @type {CanvasRenderingContext2D} */ (c.getContext("2d")), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
  return t;
}

function signTex(text) {
  return canvasTex(512, 344, (g, w, h) => {
    g.fillStyle = "#fbfaf4"; g.fillRect(0, 0, w, h);
    g.strokeStyle = "#1d3557"; g.lineWidth = 16; g.strokeRect(8, 8, w - 16, h - 16);
    g.fillStyle = "#1d3557"; g.textAlign = "center"; g.textBaseline = "middle";
    const [a, ...rest] = String(text || "").split(" ");
    const b = rest.join(" ");
    if (b) {
      g.font = "800 84px Roboto, Arial, sans-serif"; g.fillText(a, w / 2, 96);
      let s = 190;
      do { g.font = `800 ${s}px Roboto, Arial, sans-serif`; s -= 6; } while (g.measureText(b).width > w - 60 && s > 40);
      g.fillText(b, w / 2, 236);
    } else {
      g.font = "800 150px Roboto, Arial, sans-serif"; g.fillText(a, w / 2, h / 2 + 6);
    }
  });
}

// a road word, long and narrow as road words are painted (stretched along the lane), white on clear
function wordTex(text) {
  return canvasTex(256, 1024, (g, w, h) => {
    g.clearRect(0, 0, w, h);
    g.fillStyle = "#ffffff"; g.textAlign = "center"; g.textBaseline = "middle";
    g.save(); g.translate(w / 2, h / 2); g.scale(1, 4.2);
    let s = 150;
    do { g.font = `800 ${s}px Roboto, Arial, sans-serif`; s -= 4; } while (g.measureText(text).width > w - 24 && s > 20);
    g.fillText(text, 0, 4);
    g.restore();
  });
}

export const schoolLayer = {
  id: "school",
  needs: ["ground"],
  label: "school pick-up",
  async build({ stage, layers }) {
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "school";
    stage.scene.add(group);
    const orange = new THREE.MeshBasicMaterial({ color: 0xf26a1b });
    const white = new THREE.MeshBasicMaterial({ color: 0xf4f4f0 });
    const black = new THREE.MeshBasicMaterial({ color: 0x23262b });
    const grey = new THREE.MeshBasicMaterial({ color: 0x8d9298 });
    const cone = new THREE.ConeGeometry(CONE_R, CONE_H, 16, 1, true);
    const band = new THREE.CylinderGeometry(CONE_R * 0.52, CONE_R * 0.68, 0.12, 16, 1, true);
    const box = new THREE.BoxGeometry(1, 1, 1);
    const plane = new THREE.PlaneGeometry(1, 1);
    const owned = [];
    /** @type {{ id: string, kind: string, x: number, z: number, grounded: boolean, node: THREE.Object3D, ground?: () => boolean }[]} */
    let up = [];
    let spec = null;
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { for (const r of up) r.grounded = false; });

    function clear() {
      for (const o of owned) { if (o.map) o.map.dispose(); o.dispose(); }
      owned.length = 0;
      group.clear();
      up = [];
      spec = null;
    }
    function addCone(c) {
      const node = new THREE.Group();
      node.name = `school:cone:${c.id}`;
      node.position.set(+c.x, 0, +c.z);
      node.rotation.y = Math.PI - (+c.facing || 0) * Math.PI / 180;
      const base = new THREE.Mesh(box, black); base.scale.set(0.46, 0.04, 0.46); base.position.y = 0.02; node.add(base);
      const k = new THREE.Mesh(cone, orange); k.position.y = 0.04 + CONE_H / 2; node.add(k);
      const b = new THREE.Mesh(band, white); b.position.y = 0.04 + CONE_H * 0.62; node.add(b);
      // the sign on a stand just behind the cone, its face toward the road
      const stand = new THREE.Mesh(box, grey); stand.scale.set(0.04, SIGN.y, 0.04); stand.position.set(0, SIGN.y / 2, -0.32); node.add(stand);
      const mat = new THREE.MeshBasicMaterial({ map: signTex(c.text) });
      owned.push(mat, mat.map);
      const face = new THREE.Mesh(plane, mat); face.scale.set(SIGN.w, SIGN.h, 1); face.position.set(0, SIGN.y + SIGN.h / 2, -0.29); face.name = `school:sign:${c.id}`; node.add(face);
      const back = new THREE.Mesh(box, grey); back.scale.set(SIGN.w + 0.03, SIGN.h + 0.03, 0.02); back.position.set(0, SIGN.y + SIGN.h / 2, -0.31); node.add(back);
      group.add(node);
      up.push({ id: String(c.id), kind: "cone", x: +c.x, z: +c.z, grounded: false, node });
    }
    function addPaint(p) {
      const ax = +p.from[0], az = +p.from[1], bx = +p.to[0], bz = +p.to[1];
      const L = Math.hypot(bx - ax, bz - az) || 1, ux = (bx - ax) / L, uz = (bz - az) / L;
      const w = +p.width || 3.0;
      const node = new THREE.Group();
      node.name = `school:paint:${p.id}`;
      group.add(node);
      const red = new THREE.MeshBasicMaterial({ color: new THREE.Color(p.colour || "#a8322d"), polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 });
      owned.push(red);
      const pieces = [];
      const n = Math.max(1, Math.ceil(L / PIECE));
      for (let i = 0; i < n; i++) {
        const s0 = i * L / n, s1 = (i + 1) * L / n, sm = (s0 + s1) / 2;
        const m = new THREE.Mesh(plane, red);
        m.rotation.order = "YXZ";
        m.rotation.y = Math.atan2(ux, uz); m.rotation.x = -Math.PI / 2;
        m.scale.set(w, s1 - s0 + 0.3, 1);   // (each piece over its neighbours a little, so a slope shows no gap)
        m.position.set(ax + ux * sm, 0, az + uz * sm);
        node.add(m);
        pieces.push(m);
      }
      for (const wd of p.words || []) {
        const mat = new THREE.MeshBasicMaterial({ map: wordTex(String(wd.text)), transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8 });
        owned.push(mat, mat.map);
        const m = new THREE.Mesh(plane, mat);
        m.name = `school:word:${p.id}:${wd.text}`;
        m.rotation.order = "YXZ";
        // (its top toward "to": upright to a driver coming from "from")
        m.rotation.y = Math.atan2(ux, uz) + Math.PI; m.rotation.x = -Math.PI / 2;
        m.scale.set(w * 0.7, Math.min(4.8, w * 1.6), 1);
        m.position.set(ax + ux * +wd.at, 0, az + uz * +wd.at);
        node.add(m);
        pieces.push(m);
      }
      const ground = () => {
        let all = true;
        for (const m of pieces) {
          const h = groundAt(m.position.x, m.position.z);
          if (h == null) { all = false; continue; }
          m.position.y = h + RAISE + (m.material.transparent ? 0.01 : 0);
        }
        return all;
      };
      up.push({ id: String(p.id), kind: "paint", x: ax, z: az, grounded: false, node, ground });
    }
    function place(s) {
      clear();
      if (!s) return [];
      spec = s;
      for (const c of s.cones || []) addCone(c);
      for (const p of s.paint || []) addPaint(p);
      update();
      return up.map(r => r.id);
    }
    function update() {
      for (const r of up) {
        if (r.grounded) continue;
        if (r.ground) { r.grounded = r.ground(); continue; }
        const h = groundAt(r.x, r.z);
        if (h != null) { r.node.position.y = h; r.grounded = true; }
      }
    }
    return {
      actions: {
        place: s => place(s),
        clear() { clear(); return []; },
        list: () => up.map(r => ({ id: r.id, kind: r.kind, x: r.x, z: r.z, y: r.node.position.y, grounded: r.grounded })),
      },
      update() { update(); },
      report: () => ({ cones: (spec?.cones || []).length, paint: (spec?.paint || []).length }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); },
    };
  },
};
