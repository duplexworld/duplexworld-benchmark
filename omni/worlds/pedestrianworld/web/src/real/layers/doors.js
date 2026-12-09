// stage 3, the real-doors layer: a visible door with a small sign where each of the benchmark's tasks ends or
// stops (the 9 tasks' destinations, and the errands' stops), on the building at the task's crossing (both live
// calls failed because nobody could see Grand Central's door). Each is a kit piece made here: a dark frame, teal
// double doors under a warm lit lintel, a name board over the door and a blade sign standing out from the wall, so
// it reads from along the pavement as well as from across the street. All doors are one mesh, all signs another,
// their names painted once on one canvas.
//
// Where a door stands is its task's entrance (the build writes it as `entrance` beside the task's `at`, the middle
// of its crossing): the real city judges arrival there.
//
//Actions: list every door { place_id, name, sub, at [x, z] on the wall, entrance (the same), normal, y, crossing
// (the task's point on the map), tasks, roles, building }, front(i, metres) the spot on the pavement that far out in
// front of door i, seenFrom(i, eye) what a look from eye toward door i meets first, arrivedAt(x, z, within = 3) the
// place_id of the door whose entrance is within `within` metres of (x, z), or null.
//report: doors, names.
import * as THREE from "three";
import { loadIndex, flatMaterial } from "../data.js";

const FRAME = { w: 2.7, h: 3.4, d: 0.3 };
const LEAF = { w: 2.2, h: 2.9 };
const BOARD = { w: 3.4, h: 0.85, y: 3.75 };
const BLADE = { w: 1.3, h: 0.9, y: 4.3, out: 0.95 };
//each door has two regions on the atlas, each drawn at its own sign's shape so no lettering is squeezed:
// its name board (BOARD.w by BOARD.h, ATLAS_W by ROW pixels) and its blade (BLADE_PX by ROW, the blade's shape)
const ROW = 160, ATLAS_W = 640;
const BLADE_PX = Math.round(ROW * BLADE.w / BLADE.h);
const SHOP_FONT = (px) => `600 ${px}px Georgia, "Times New Roman", serif`;

// the name in lines that fit `width` pixels at the largest size up to `max` that also fits `height` (regular width,
// normal spacing: the size shrinks, the letters never squeeze)
function fitLines(g, name, width, height, max, font) {
  const words = String(name).split(/\s+/).filter(Boolean);
  for (let size = max; size >= 14; size -= 2) {
    g.font = font(size);
    for (let n = 1; n <= Math.min(3, words.length); n++) {
      // n lines, breaking where the longest line is shortest
      let best = null;
      const split = (k, from, acc) => {
        if (k === 1) { const l = [...acc, words.slice(from).join(" ")]; const w = Math.max(...l.map(t => g.measureText(t).width)); if (!best || w < best.w) best = { l, w }; return; }
        for (let i = from + 1; i <= words.length - k + 1; i++) split(k - 1, i, [...acc, words.slice(from, i).join(" ")]);
      };
      split(n, 0, []);
      if (best && best.w <= width && n * size * 1.18 <= height) return { lines: best.l, size };
    }
  }
  g.font = font(14);
  return { lines: [String(name)], size: 14 };
}

function signAtlas(doors) {
  const c = document.createElement("canvas");
  c.width = ATLAS_W;
  c.height = 2 * ROW * Math.max(1, doors.length);
  const g = c.getContext("2d");
  doors.forEach((d, i) => {
    // the blade's region, below the board's: the name on as many lines as it needs, at the blade's own shape
    {
      const y = (2 * i + 1) * ROW;
      g.fillStyle = d.shop ? "#1e3a32" : "#f4ead2";
      g.fillRect(0, y, BLADE_PX, ROW);
      g.fillStyle = d.shop ? "#c9b27a" : "#2c5f66";
      g.fillRect(0, y + 6, BLADE_PX, 3);
      g.fillRect(0, y + ROW - 9, BLADE_PX, 3);
      g.fillStyle = d.shop ? "#f3eee0" : "#1f2a33";
      g.textAlign = "center";
      g.textBaseline = "middle";
      const font = d.shop ? SHOP_FONT : (px) => `bold ${px}px sans-serif`;
      const { lines, size } = fitLines(g, d.name, BLADE_PX - 22, ROW - 30, 44, font);
      g.font = font(size);
      lines.forEach((t, k) => g.fillText(t, BLADE_PX / 2, y + ROW / 2 + (k - (lines.length - 1) / 2) * size * 1.15 + 1));
    }
    const y = 2 * i * ROW;
    if (d.shop) {
      //a task stop's shop sign (config/places.yaml): a painted fascia, the name alone, as a real
      // pharmacy, bank or hotel would put it up; no task words, no address
      g.fillStyle = "#1e3a32";
      g.fillRect(0, y, ATLAS_W, ROW);
      g.fillStyle = "#c9b27a";
      g.fillRect(0, y + 6, ATLAS_W, 3);
      g.fillRect(0, y + ROW - 9, ATLAS_W, 3);
      g.fillStyle = "#f3eee0";
      g.textAlign = "center";
      g.textBaseline = "middle";
      const { lines, size } = fitLines(g, d.name, ATLAS_W - 60, ROW - 34, 70, SHOP_FONT);
      g.font = SHOP_FONT(size);
      lines.forEach((t, k) => g.fillText(t, ATLAS_W / 2, y + ROW / 2 + (k - (lines.length - 1) / 2) * size * 1.15 + 2));
      return;
    }
    g.fillStyle = "#f4ead2";
    g.fillRect(0, y, ATLAS_W, ROW);
    g.strokeStyle = "#2c5f66";
    g.lineWidth = 10;
    g.strokeRect(5, y + 5, ATLAS_W - 10, ROW - 10);
    g.fillStyle = "#1f2a33";
    g.textAlign = "center";
    g.textBaseline = "middle";
    let size = 46;
    g.font = `bold ${size}px sans-serif`;
    while (g.measureText(d.name).width > ATLAS_W - 40 && size > 18) { size -= 2; g.font = `bold ${size}px sans-serif`; }
    g.fillText(d.name, ATLAS_W / 2, y + ROW * 0.4);
    g.fillStyle = "#2c5f66";
    g.font = "26px sans-serif";
    g.fillText(d.sub, ATLAS_W / 2, y + ROW * 0.76);
  });
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 16; // the most the GPU allows (16 on the H100; three.js caps it there)
  return tex;
}

// the parts of one door in its own frame: x along the wall, y up, z out of the wall
function doorParts() {
  const parts = [];
  const add = (w, h, d, x, y, z, hex) => parts.push({ w, h, d, x, y, z, c: new THREE.Color(hex) });
  add(FRAME.w, FRAME.h, FRAME.d, 0, FRAME.h / 2, FRAME.d / 2, 0x3b3440);
  //plain shop doors: dark glass in a dark frame (were teal task doors)
  add(LEAF.w / 2 - 0.04, LEAF.h, 0.06, -LEAF.w / 4, LEAF.h / 2, FRAME.d + 0.03, 0x34434a);
  add(LEAF.w / 2 - 0.04, LEAF.h, 0.06, LEAF.w / 4, LEAF.h / 2, FRAME.d + 0.03, 0x34434a);
  add(0.06, 0.5, 0.05, -0.12, 1.1, FRAME.d + 0.08, 0xd8c08a);
  add(0.06, 0.5, 0.05, 0.12, 1.1, FRAME.d + 0.08, 0xd8c08a);
  add(FRAME.w - 0.2, 0.22, 0.08, 0, FRAME.h - 0.2, FRAME.d + 0.04, 0xb9ad94); // the lintel 
  add(0.08, BLADE.h + 0.2, 0.08, 0, BLADE.y, BLADE.out - BLADE.w / 2 - 0.1, 0x3b3440); // the blade's bracket
  add(0.06, 0.06, BLADE.w + 0.4, 0, BLADE.y + BLADE.h / 2 + 0.05, BLADE.out - 0.1, 0x3b3440);
  return parts;
}

export const realDoorsLayer = {
  id: "real-doors",
  needs: ["real-ground"], // not the buildings, so the layers panel hides the buildings and nothing else
  label: "Task doors",
  async build({ stage }) {
    const index = await loadIndex();
    const doors = index.doors || [];
    const group = new THREE.Group();
    group.name = "real-doors";
    // the doors: boxes with light baked in (fronts full, sides darker, tops lighter)
    const pos = [], col = [];
    const boards = [], uvs = [];
    const up = new THREE.Vector3(0, 1, 0);
    doors.forEach((d, i) => {
      const n = new THREE.Vector3(d.normal[0], 0, d.normal[1]);
      const right = new THREE.Vector3().crossVectors(up, n).normalize();
      const at = new THREE.Vector3(d.at[0], d.y, d.at[1]);
      const m = new THREE.Matrix4().makeBasis(right, up, n).setPosition(at);
      for (const p of doorParts()) {
        const g = new THREE.BoxGeometry(p.w, p.h, p.d).translate(p.x, p.y, p.z).applyMatrix4(m).toNonIndexed();
        const P = g.getAttribute("position"), N = g.getAttribute("normal");
        for (let k = 0; k < P.count; k++) {
          pos.push(P.getX(k), P.getY(k), P.getZ(k));
          const f = 0.68 + 0.32 * Math.max(0, N.getX(k) * n.x + N.getZ(k) * n.z) + 0.18 * Math.max(0, N.getY(k));
          col.push(p.c.r * f, p.c.g * f, p.c.b * f);
        }
        g.dispose();
      }
      // the name board over the door, and the blade sign (two faces, back to back) standing out from the wall
      //the board's region and the blade's, each mapped whole at its own shape
      const rows = 2 * doors.length;
      const quad = (cx, cy, cz, ax, ay, az, w, h, flip, blade = false) => {
        const a = new THREE.Vector3(ax, ay, az).multiplyScalar(w / 2), b = new THREE.Vector3(0, h / 2, 0), c = new THREE.Vector3(cx, cy, cz);
        const corners = [c.clone().sub(a).sub(b), c.clone().add(a).sub(b), c.clone().add(a).add(b), c.clone().sub(a).add(b)];
        const r = 2 * i + (blade ? 1 : 0), v0 = 1 - (r + 1) / rows, v1 = 1 - r / rows, u1 = blade ? BLADE_PX / ATLAS_W : 1;
        const uv = [[0, v0], [u1, v0], [u1, v1], [0, v1]];
        for (const k of flip ? [0, 2, 1, 0, 3, 2] : [0, 1, 2, 0, 2, 3]) { boards.push(...corners[k].toArray()); uvs.push(...uv[k]); }
      };
      const front = at.clone().addScaledVector(n, FRAME.d + 0.12);
      quad(front.x, d.y + BOARD.y, front.z, right.x, 0, right.z, BOARD.w, BOARD.h, false);
      const blade = at.clone().addScaledVector(n, BLADE.out);
      // facing along the wall one way, then the other
      quad(blade.x + right.x * 0.03, d.y + BLADE.y, blade.z + right.z * 0.03, -n.x, 0, -n.z, BLADE.w, BLADE.h, false, true);
      quad(blade.x - right.x * 0.03, d.y + BLADE.y, blade.z - right.z * 0.03, n.x, 0, n.z, BLADE.w, BLADE.h, false, true);
    });
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
    const doorMat = flatMaterial();
    const doorMesh = new THREE.Mesh(geo, doorMat);
    doorMesh.name = "real-doors:doors";
    const atlas = signAtlas(doors);
    const signGeo = new THREE.BufferGeometry();
    signGeo.setAttribute("position", new THREE.Float32BufferAttribute(boards, 3));
    signGeo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
    const signMat = flatMaterial({ vertexColors: false, map: atlas });
    const signs = new THREE.Mesh(signGeo, signMat);
    signs.name = "real-doors:signs";
    group.add(doorMesh, signs);
    stage.scene.add(group);
    const list = doors.map(d => ({ place_id: d.place_id, name: d.name, sub: d.sub, at: d.at, entrance: d.entrance,
      normal: d.normal, y: d.y, crossing: d.crossing, tasks: d.tasks, roles: d.roles, building: d.building,
      building_name: d.building_name }));
    return {
      actions: {
        list: () => list,
        arrivedAt(x, z, within = 3) {
          let best = null, bestD = within;
          for (const d of list) {
            const dist = Math.hypot(d.entrance[0] - x, d.entrance[1] - z);
            if (dist <= bestD) { best = d.place_id; bestD = dist; }
          }
          return best;
        },
        front(i, metres = 3) { const d = list[i]; return d ? [d.at[0] + d.normal[0] * metres, d.at[1] + d.normal[1] * metres] : null; },
        // what a look from `eye` [x, y, z] toward the middle of door i meets first (tests: the door, not a wall)
        seenFrom(i, eye) {
          const d = list[i];
          if (!d) return null;
          const from = new THREE.Vector3(...eye), to = new THREE.Vector3(d.at[0] + d.normal[0] * 0.35, d.y + 1.5, d.at[1] + d.normal[1] * 0.35);
          const ray = new THREE.Raycaster(from, to.clone().sub(from).normalize(), 0, from.distanceTo(to) + 0.5);
          const hit = ray.intersectObjects(stage.scene.children, true).find(h => h.object.visible);
          return hit ? { name: hit.object.name, distance: +hit.distance.toFixed(2), to: +from.distanceTo(to).toFixed(2) } : null;
        },
      },
      report: () => ({ doors: list.length, names: list.map(d => d.name) }),
      dispose() {
        stage.scene.remove(group);
        geo.dispose(); doorMat.dispose(); signGeo.dispose(); signMat.dispose(); atlas.dispose();
      },
    };
  },
};
