// Copied from NYC World, worlds/nycworld/web/src/real/layers/doors.js (the real-doors layer, its door kit, name board and
//blade sign: FRAME, LEAF, BOARD, BLADE, doorParts and the two back-to-back blade faces), and adapted for
// California's pilot tasks: the shop fronts a task puts up (drive.acts ["shopfronts", "place", [...]],
// scripts/make_pilot_tasks.py), not doors read from the page's index; each its own group stood on the ground layer's
// height (San Francisco's hills), each sign its own small canvas; nothing is up until a task asks.
//
// A shop front is a door in a dark frame with teal double doors under a warm lit lintel, a name board over the door,
// and a blade sign hanging perpendicular from the wall on a bracket, two faces back to back, so the name reads from
// along the street as the car comes up to it (NYC World's live calls failed where nobody could see the door).
//
// Actions: place(fronts) puts up [{ id, name, sub, at: [x, z] on the wall, normal: [nx, nz] out of the wall toward the
// street, from?: [x, z] the stop's kerb point, kept for the record }], replacing any up before; each stood on the ground
// the page draws under it (a ray down onto the ground's meshes, at once where its tile is in, else as soon as it comes
//in: the ground layer's height is 0 until then, and downtown San Francisco stands 10 m and more above that); clear; list each front { id, name, sub, at, normal, y }; blade(id) the blade
//sign's middle [x, y, z] (the review pictures aim at it). report: fronts (how many are up), names.
import * as THREE from "three";

const FRAME = { w: 2.7, h: 3.4, d: 0.3 };
const LEAF = { w: 2.2, h: 2.9 };
const BOARD = { w: 3.4, h: 0.85, y: 3.75 };
// (California: the blade a little larger than NYC World's walker's, read from a driver's seat across a lane)
const BLADE = { w: 1.6, h: 1.1, y: 4.4, out: 1.15 };

function signTexture(name, sub) {
  const c = document.createElement("canvas");
  c.width = 640; c.height = 256;
  const g = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d"));
  g.fillStyle = "#f4ead2"; g.fillRect(0, 0, c.width, c.height);
  g.strokeStyle = "#2c5f66"; g.lineWidth = 14; g.strokeRect(7, 7, c.width - 14, c.height - 14);
  g.fillStyle = "#1f2a33"; g.textAlign = "center"; g.textBaseline = "middle";
  let size = 92;
  g.font = `bold ${size}px sans-serif`;
  while (g.measureText(name).width > c.width - 50 && size > 30) { size -= 2; g.font = `bold ${size}px sans-serif`; }
  g.fillText(name, c.width / 2, sub ? c.height * 0.4 : c.height / 2);
  if (sub) {
    g.fillStyle = "#2c5f66";
    let s2 = 44;
    g.font = `${s2}px sans-serif`;
    while (g.measureText(sub).width > c.width - 50 && s2 > 18) { s2 -= 2; g.font = `${s2}px sans-serif`; }
    g.fillText(sub, c.width / 2, c.height * 0.76);
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

// the parts of one door in its own frame: x along the wall, y up, z out of the wall (NYC World's doorParts)
function doorParts() {
  const parts = [];
  const add = (w, h, d, x, y, z, hex) => parts.push({ w, h, d, x, y, z, c: new THREE.Color(hex) });
  add(FRAME.w, FRAME.h, FRAME.d, 0, FRAME.h / 2, FRAME.d / 2, 0x3b3440);
  add(LEAF.w / 2 - 0.04, LEAF.h, 0.06, -LEAF.w / 4, LEAF.h / 2, FRAME.d + 0.03, 0x2f7f86);
  add(LEAF.w / 2 - 0.04, LEAF.h, 0.06, LEAF.w / 4, LEAF.h / 2, FRAME.d + 0.03, 0x2f7f86);
  add(0.06, 0.5, 0.05, -0.12, 1.1, FRAME.d + 0.08, 0xd8c08a);
  add(0.06, 0.5, 0.05, 0.12, 1.1, FRAME.d + 0.08, 0xd8c08a);
  add(FRAME.w - 0.2, 0.22, 0.08, 0, FRAME.h - 0.2, FRAME.d + 0.04, 0xffdc8f); // the lit lintel
  add(0.08, BLADE.h + 0.2, 0.08, 0, BLADE.y, BLADE.out - BLADE.w / 2 - 0.1, 0x3b3440); // the blade's bracket
  add(0.06, 0.06, BLADE.w + 0.4, 0, BLADE.y + BLADE.h / 2 + 0.05, BLADE.out - 0.1, 0x3b3440);
  return parts;
}

export const shopfrontsLayer = {
  id: "shopfronts",
  needs: ["ground"],
  label: "Task shop fronts",
  async build({ stage, layers }) {
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const ray = new THREE.Raycaster();
    const group = new THREE.Group();
    group.name = "shopfronts";
    stage.scene.add(group);
    /** @type {{ id: string, name: string, sub: string, at: number[], normal: number[], y: number|null, node: THREE.Group, owned: any[] }[]} */
    let up = [];
    // (each ground tile in or out: the height again, and the drawn wall, the buildings layer making its meshes on the same
    //event just before, city_facades.js)
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { for (const r of up) { if (r.y == null) settle(r); if (!r.snapped) snap(r); } });

    function settle(r) {
      if (r.snapped) return;
      const y = groundAt(r.at[0], r.at[1]);
      if (y != null) { r.y = y; r.node.position.y = y; }
    }
    // onto the drawn wall (see the header): the first building mesh along -normal from the kerb point
    function snap(r) {
      if (r.snapped) return;
      //(the ground's own height at the door: the ground layer's height answers 0 before its tile is in, and San
      //Francisco's ground stands 10 m and more above that downtown; a ray down onto the ground's meshes)
      const ground = [];
      stage.scene.traverse(o => { if (o.isMesh && (/^ground(:|$)/.test(o.name) || o.parent?.name === "ground")) ground.push(o); });
      if (!ground.length) { r.why = "no ground yet"; return; }
      stage.scene.updateMatrixWorld(true);
      ray.set(new THREE.Vector3(r.at[0] + r.normal[0] * 0.6, 500, r.at[1] + r.normal[1] * 0.6), new THREE.Vector3(0, -1, 0)); ray.far = 1000;
      const g = ray.intersectObjects(ground, false)[0];
      if (!g) { r.why = "no ground under the door yet"; return; }
      r.y = +g.point.y.toFixed(2);
      r.node.position.y = r.y;
      r.snapped = true;
    }



    function front(d) {
      const n = new THREE.Vector3(+d.normal[0], 0, +d.normal[1]).normalize();
      const upv = new THREE.Vector3(0, 1, 0);
      const right = new THREE.Vector3().crossVectors(upv, n).normalize();
      const node = new THREE.Group();
      node.name = `shopfront:${d.id}`;
      node.matrixAutoUpdate = true;
      node.position.set(+d.at[0], 0, +d.at[1]);
      node.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(right, upv, n));
      const owned = [];
      // the door: boxes with light baked in (fronts full, sides darker, tops lighter), in the front's own frame
      const pos = [], col = [];
      for (const p of doorParts()) {
        const g = new THREE.BoxGeometry(p.w, p.h, p.d).translate(p.x, p.y, p.z).toNonIndexed();
        const P = g.getAttribute("position"), N = g.getAttribute("normal");
        for (let k = 0; k < P.count; k++) {
          pos.push(P.getX(k), P.getY(k), P.getZ(k));
          const f = 0.68 + 0.32 * Math.max(0, N.getZ(k)) + 0.18 * Math.max(0, N.getY(k));
          col.push(p.c.r * f, p.c.g * f, p.c.b * f);
        }
        g.dispose();
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
      const doorMat = new THREE.MeshBasicMaterial({ vertexColors: true, fog: true });
      const door = new THREE.Mesh(geo, doorMat);
      door.name = "shopfronts:door";
      node.add(door);
      owned.push(geo, doorMat);
      // the name board over the door, and the blade sign (two faces, back to back) standing out from the wall
      const tex = signTexture(String(d.name || ""), String(d.sub || ""));
      const signMat = new THREE.MeshBasicMaterial({ map: tex, fog: true, side: THREE.FrontSide });
      owned.push(tex, signMat);
      const board = new THREE.Mesh(new THREE.PlaneGeometry(BOARD.w, BOARD.h), signMat);
      board.position.set(0, BOARD.y, FRAME.d + 0.12);
      board.name = "shopfronts:board";
      node.add(board);
      for (const s of [1, -1]) {
        // (facing along the wall one way, then the other: a plane faces +z, turned to face +x or -x of the front)
        const blade = new THREE.Mesh(new THREE.PlaneGeometry(BLADE.w, BLADE.h), signMat);
        blade.position.set(s * 0.03, BLADE.y, BLADE.out);
        blade.rotation.y = s * Math.PI / 2;
        blade.name = "shopfronts:blade";
        node.add(blade);
        owned.push(blade.geometry);
      }
      owned.push(board.geometry);
      group.add(node);
      const r = { id: String(d.id), name: String(d.name || ""), sub: String(d.sub || ""), at: [+d.at[0], +d.at[1]], normal: [n.x, n.z], y: null, node, owned,
        from: Array.isArray(d.from) ? [+d.from[0], +d.from[1]] : null, snapped: false };
      settle(r);
      snap(r);
      up.push(r);
    }

    function clear() {
      for (const r of up) { group.remove(r.node); for (const o of r.owned) o.dispose?.(); }
      up = [];
    }

    return {
      actions: {
        place(fronts) { clear(); (fronts || []).forEach(front); return up.map(r => r.id); },
        clear() { clear(); return []; },
        snap() { for (const r of up) snap(r); return up.map(r => ({ id: r.id, snapped: r.snapped, at: r.at, ...(r.why && !r.snapped ? { why: r.why } : {}) })); },
        list: () => up.map(r => ({ id: r.id, name: r.name, sub: r.sub, at: r.at, normal: r.normal, y: r.y, snapped: r.snapped, ...(r.why && !r.snapped ? { why: r.why } : {}) })),
        blade(id) {
          const r = up.find(x => x.id === String(id));
          if (!r) return null;
          return [+(r.at[0] + r.normal[0] * BLADE.out).toFixed(2), +((r.y ?? 0) + BLADE.y).toFixed(2), +(r.at[1] + r.normal[1] * BLADE.out).toFixed(2)];
        },
      },
      update() { for (const r of up) { if (r.y == null) settle(r); if (!r.snapped) snap(r); } },
      report: () => ({ fronts: up.length, names: up.map(r => r.name) }),
      dispose() { unsubscribe?.(); clear(); stage.scene.remove(group); },
    };
  },
};
