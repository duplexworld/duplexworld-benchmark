// The real-signs layer: road signs at every junction of named streets on the real Midtown, planned by
// src/real/signplan.js from the road network the page loads (network.json) and the walk raster, so the names are the
// navigation's own streets:
//- street name signs as New York has them: green blades with white mixed-case letters, the name as the city
//writes it ("E 44 St", "Madison Av"), no block numbers; on the corner's signal pole when the map has one there
//(NYC mounts them on signal and lamp poles), otherwise on a new post behind the kerb, two blades crossed on top;
//- ONE WAY signs (MUTCD R6-1, black and white) facing the drivers and walkers arriving on the cross street;
//- no-turn signs (MUTCD R3-1, R3-2) only where the network forbids an existing turn.
// Real-life size: SIZE scales every sign together (1 is real size).
//
// Copied and adapted from the In-car assistance world's one-junction sample (worlds/drivingworld/web/src/real/layers/signs.js,
//its painting of the blade, the ONE WAY arrow and the no-turn sign, and its fit), which itself took
// the approach of this world's web/src/street/signs.js; nothing here reads that tree.
//
// Drawn as four instanced meshes (the sign faces, from one canvas atlas with a cell per name and sign; their backs;
// the new posts; their caps), only the signs within REACH of the camera, repacked when the camera moves MOVE metres,
//as real-things does. The new posts stand in the walker's way: footprints gives the walk network a disc each.
//
//Actions: footprints { discs }, where the plan's counts, near(x, z, r) the posts there with what each says,
//list every post, pick(name, i) the sign under the mouse.
//report: counts (junctions, corners, blades, one way, no turn,...), drawn (faces drawn now), atlas size.
import * as THREE from "three";
import { loadIndex, loadJson } from "../data.js";
import { planSigns, thingDiscs } from "../signplan.js";

export const SIZE = 1;                                   // every sign's size, 1 is real life
const IN = 0.0254 * SIZE;                                // an inch, at that size
const BLADE_H = 9 * IN;                                  // NYC's blades: 9 in tall, 24 to 48 in long by the name
const BLADE_LENGTHS = [24, 30, 36, 42, 48].map(n => n * IN);
const ONE_WAY = { w: 36 * IN, h: 12 * IN };              // R6-1, 36 x 12 in
const NO_TURN = { w: 24 * IN, h: 24 * IN };              // R3-1, R3-2, 24 x 24 in (conventional road)
const POST = { r: 0.05, h: 3.0, colour: "#7d858c" };     // a new post; its blades cross on top, a short cap between them
const POLE_R = 0.1;                                      // the signal pole's radius at sign height (street.glb)
// heights (metres above the pavement): the blades and the top of the stack of regulatory signs under them
const Y = { post: { blades: [3.12, 3.37], regs: 2.88 }, pole: { blades: [3.44, 3.69], regs: 3.27 } };
const GAP = 0.05;                                        // between stacked signs
const REACH = 160, MOVE = 15;
const PX = 420;                                          // atlas pixels per metre of sign face
const PAD = 6;                                           // atlas pixels round each cell
const GREEN = "#00703c", WHITE = "#ffffff", BLACK = "#111111", RED = "#c8102e";
const NARROW = "'DejaVu Sans Condensed', 'Liberation Sans Narrow', 'Arial Narrow', 'DejaVu Sans', sans-serif";
const LETTERS = s => `700 ${s}px ${NARROW}`;

//fit a line of text into a width: the largest font size up to `max` (the sample's fit)
function fit(g, text, font, max, width, min = 8) {
  let size = max;
  for (; size > min; size -= 1) {
    g.font = font(size);
    if (g.measureText(text).width <= width) break;
  }
  g.font = font(size);
  return size;
}
function roundRect(g, x, y, w, h, r) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
}
// a street name blade: a white border round green, the name in white, centred
function paintBlade(g, x, y, W, H, name) {
  g.fillStyle = WHITE; roundRect(g, x, y, W, H, H * 0.12); g.fill();
  g.fillStyle = GREEN; roundRect(g, x + H * 0.05, y + H * 0.05, W - H * 0.1, H - H * 0.1, H * 0.09); g.fill();
  g.fillStyle = WHITE; g.textAlign = "center"; g.textBaseline = "middle";
  fit(g, name, LETTERS, Math.round(H * 0.74), W - H * 0.5);
  g.fillText(name, x + W / 2, y + H * 0.54);
}
// R6-1: a black rectangle with a white border, a white arrow carrying ONE WAY in black
function paintOneWay(g, x0, y0, W, H, right) {
  g.save(); g.translate(x0, y0);
  g.fillStyle = WHITE; roundRect(g, 0, 0, W, H, H * 0.08); g.fill();
  g.fillStyle = BLACK; roundRect(g, H * 0.04, H * 0.04, W - H * 0.08, H - H * 0.08, H * 0.06); g.fill();
  g.save();
  if (!right) { g.translate(W, 0); g.scale(-1, 1); }
  const a = W * 0.06, b = W * 0.94, head = H * 0.62, sh = H * 0.42, hh = H * 0.8, mid = H / 2;
  g.fillStyle = WHITE; g.beginPath();
  g.moveTo(a, mid - sh / 2); g.lineTo(b - head, mid - sh / 2); g.lineTo(b - head, mid - hh / 2); g.lineTo(b, mid);
  g.lineTo(b - head, mid + hh / 2); g.lineTo(b - head, mid + sh / 2); g.lineTo(a, mid + sh / 2); g.closePath(); g.fill();
  g.restore();
  g.fillStyle = BLACK; g.textAlign = "center"; g.textBaseline = "middle";
  const tx = right ? a + (b - head - a) / 2 + W * 0.01 : W - (a + (b - head - a) / 2) - W * 0.01;
  fit(g, "ONE WAY", LETTERS, Math.round(sh * 0.86), (b - head - a) * 0.94);
  g.fillText("ONE WAY", tx, mid + H * 0.01);
  g.restore();
}
// R3-1 / R3-2: white square, black border, a black arrow turning, a red circle with a slash over it
function paintNoTurn(g, x0, y0, S, left) {
  g.save(); g.translate(x0, y0);
  g.fillStyle = WHITE; roundRect(g, 0, 0, S, S, S * 0.06); g.fill();
  g.strokeStyle = BLACK; g.lineWidth = S * 0.025; roundRect(g, S * 0.03, S * 0.03, S * 0.94, S * 0.94, S * 0.05); g.stroke();
  g.save();
  if (!left) { g.translate(S, 0); g.scale(-1, 1); }
  g.strokeStyle = BLACK; g.lineWidth = S * 0.1; g.lineCap = "butt";
  g.beginPath(); g.moveTo(S * 0.58, S * 0.8); g.lineTo(S * 0.58, S * 0.45); g.quadraticCurveTo(S * 0.58, S * 0.38, S * 0.5, S * 0.38);
  g.lineTo(S * 0.36, S * 0.38); g.stroke();
  g.fillStyle = BLACK; g.beginPath(); g.moveTo(S * 0.22, S * 0.38); g.lineTo(S * 0.38, S * 0.26); g.lineTo(S * 0.38, S * 0.5); g.closePath(); g.fill();
  g.restore();
  g.strokeStyle = RED; g.lineWidth = S * 0.075;
  g.beginPath(); g.arc(S / 2, S / 2, S * 0.38, 0, Math.PI * 2); g.stroke();
  g.beginPath(); g.moveTo(S / 2 - S * 0.27, S / 2 - S * 0.27); g.lineTo(S / 2 + S * 0.27, S / 2 + S * 0.27); g.stroke();
  g.restore();
}

// the faces' material: the atlas, each instance its own cell (aRect: u0, v0, du, dv)
function faceMaterial(map) {
  const mat = new THREE.MeshBasicMaterial({ map, fog: true, alphaTest: 0.5 });
  mat.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute vec4 aRect;")
      .replace("#include <uv_vertex>", "#include <uv_vertex>\n  vMapUv = aRect.xy + uv * aRect.zw;");
  };
  mat.customProgramCacheKey = () => "real-signs-faces";
  return mat;
}
const compass = (dx, dz) => (Math.abs(dx) > Math.abs(dz) ? (dx > 0 ? "east" : "west") : (dz > 0 ? "south" : "north"));

export const realSignsLayer = {
  id: "real-signs",
  needs: ["real-walk"],
  label: "Road signs",
  async build({ stage, layers }) {
    const [index, doc] = await Promise.all([loadIndex(), loadJson("network.json")]);
    const walk = layers.get("real-walk").actions;
    const plan = planSigns({ doc, kindAt: walk.baseKind, poles: index.things?.kinds?.signal || [], things: thingDiscs(index) });

    // ---- the atlas: a cell per street name (its blade length by the name), the two ONE WAYs, the two no turns
    const probe = document.createElement("canvas").getContext("2d");
    const bladeLength = name => {
      const H = BLADE_H * PX;
      probe.font = LETTERS(Math.round(H * 0.74));
      const need = (probe.measureText(name).width + H * 0.5) / PX;
      return BLADE_LENGTHS.find(L => L >= need) || BLADE_LENGTHS[BLADE_LENGTHS.length - 1];
    };
    const names = [...new Set(plan.posts.flatMap(p => p.blades.map(b => b.says)))].sort();
    const cells = new Map(); // key -> { w, h (metres), x, y (pixels) }
    for (const n of names) cells.set(`blade:${n}`, { w: bladeLength(n), h: BLADE_H });
    for (const r of [true, false]) cells.set(`oneway:${r}`, { ...ONE_WAY });
    for (const l of [true, false]) cells.set(`noturn:${l}`, { ...NO_TURN });
    const AW = 2048;
    let cx = 0, cy = 0, row = 0;
    for (const c of cells.values()) {
      const w = Math.ceil(c.w * PX) + 2 * PAD, h = Math.ceil(c.h * PX) + 2 * PAD;
      if (cx + w > AW) { cx = 0; cy += row; row = 0; }
      c.x = cx + PAD; c.y = cy + PAD; c.pw = w - 2 * PAD; c.ph = h - 2 * PAD;
      cx += w; row = Math.max(row, h);
    }
    const AH = Math.ceil((cy + row) / 4) * 4;
    const canvas = document.createElement("canvas");
    canvas.width = AW; canvas.height = AH;
    const g = canvas.getContext("2d");
    for (const [key, c] of cells) {
      const [kind, arg] = key.split(/:(.*)/s);
      if (kind === "blade") paintBlade(g, c.x, c.y, c.pw, c.ph, arg);
      else if (kind === "oneway") paintOneWay(g, c.x, c.y, c.pw, c.ph, arg === "true");
      else paintNoTurn(g, c.x, c.y, c.pw, arg === "true");
      c.rect = [c.x / AW, 1 - (c.y + c.ph) / AH, c.pw / AW, c.ph / AH];
    }
    const atlas = new THREE.CanvasTexture(canvas);
    atlas.colorSpace = THREE.SRGBColorSpace;
    atlas.anisotropy = Math.min(16, stage.renderer?.capabilities?.getMaxAnisotropy?.() ?? 8);
    atlas.generateMipmaps = true; atlas.minFilter = THREE.LinearMipmapLinearFilter;

    // ---- every face, back, post and cap, in plan: where it stands, its height, which way it faces, its size
    /** @type {{ x: number, y: number, z: number, yaw: number, w: number, h: number, rect?: number[], rec?: any }[]} */
    const faces = [], backs = [], posts = [], caps = [];
    const records = [];
    for (const [pi, p] of plan.posts.entries()) {
      const y0 = walk.height(p.x, p.z);
      const H = p.onPole ? Y.pole : Y.post;
      p.y = +y0.toFixed(2);
      if (!p.onPole) {
        posts.push({ x: p.x, y: y0 + POST.h / 2, z: p.z, yaw: 0, w: POST.r * 2, h: POST.h });
        // (the cap fills only the gap between the two blades, so it never crosses a face)
        caps.push({ x: p.x, y: y0 + (H.blades[0] + H.blades[1]) / 2, z: p.z, yaw: 0, w: 0.08, h: H.blades[1] - H.blades[0] - BLADE_H });
      }
      const node = doc.nodes[p.nodes[0]] || { x: p.x, z: p.z };
      // a two-sided sign: two faces back to back and a thin back between them, its middle at m (plan), facing +-n
      const plate = (cell, n, m, y, rec) => {
        const yaw = Math.atan2(n[0], n[1]);
        for (const s of [1, -1]) {
          const r = { ...rec, faces: compass(n[0] * s, n[1] * s), post: pi };
          faces.push({ x: m[0] + n[0] * s * 0.0062, y, z: m[1] + n[1] * s * 0.0062, yaw: s > 0 ? yaw : yaw + Math.PI, w: cell.w, h: cell.h, rect: cell.rect, rec: r });
          records.push(r);
        }
        backs.push({ x: m[0], y, z: m[1], yaw, w: cell.w * 0.995, h: cell.h * 0.99 });
      };
      // the blades: each parallel to its street; on a new post crossed on its top, on a signal pole held out from it
      // like a flag along its street, away from the junction (so the pole never hides a letter from either side)
      p.blades.forEach((b, i) => {
        let n = [-b.dir[1], b.dir[0]];
        if ((node.x - p.x) * n[0] + (node.z - p.z) * n[1] < 0) n = [-n[0], -n[1]];
        const reach = POLE_R + 0.02 + cells.get(`blade:${b.says}`).w / 2;
        const m = p.onPole ? [p.x + b.dir[0] * reach, p.z + b.dir[1] * reach] : [p.x, p.z];
        plate(cells.get(`blade:${b.says}`), n, m, y0 + H.blades[i], { kind: "street name", says: b.says, street: b.name });
      });
      // the regulatory signs, one under another, each flat against the post on the side its viewers come from
      let top = H.regs;
      for (const r of p.regs) {
        const cell = r.kind === "one way" ? cells.get(`oneway:${r.arrowRight}`) : cells.get(`noturn:${r.kind === "no left turn"}`);
        const n = r.faces, off = (p.onPole ? POLE_R : POST.r) + 0.012;
        const y = y0 + top - cell.h / 2;
        top -= cell.h + GAP;
        const yaw = Math.atan2(n[0], n[1]);
        const rec = { kind: r.kind, says: r.says, street: r.street, approach: r.approach, faces: compass(n[0], n[1]), post: pi };
        faces.push({ x: p.x + n[0] * off, y, z: p.z + n[1] * off, yaw, w: cell.w, h: cell.h, rect: cell.rect, rec });
        records.push(rec);
        backs.push({ x: p.x + n[0] * (off - 0.005), y, z: p.z + n[1] * (off - 0.005), yaw, w: cell.w * 0.995, h: cell.h * 0.99 });
      }
    }

    // ---- the meshes
    const group = new THREE.Group();
    group.name = "real-signs";
    const faceGeo = new THREE.PlaneGeometry(1, 1);
    const aRect = new THREE.InstancedBufferAttribute(new Float32Array(faces.length * 4), 4);
    faceGeo.setAttribute("aRect", aRect);
    const faceMat = faceMaterial(atlas);
    const backGeo = new THREE.BoxGeometry(1, 1, 0.008);
    const backMat = new THREE.MeshBasicMaterial({ color: "#8f979d", fog: true });
    const postGeo = new THREE.CylinderGeometry(0.5, 0.5, 1, 10);
    const postMat = new THREE.MeshBasicMaterial({ color: POST.colour, fog: true });
    const kinds = [
      { name: "real-signs:faces", list: faces, geo: faceGeo, mat: faceMat, depth: 1 },
      { name: "real-signs:backs", list: backs, geo: backGeo, mat: backMat, depth: 1 },
      { name: "real-signs:posts", list: posts, geo: postGeo, mat: postMat, depth: 0 },
      { name: "real-signs:caps", list: caps, geo: postGeo, mat: postMat, depth: 0 },
    ].map(k => {
      const mesh = new THREE.InstancedMesh(k.geo, k.mat, Math.max(1, k.list.length));
      mesh.name = k.name; mesh.frustumCulled = false; mesh.count = 0;
      group.add(mesh);
      return { ...k, mesh, items: [], drawn: 0 };
    });
    stage.scene.add(group);
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), sc = new THREE.Vector3();
    let last = null;
    function repack(force = false) {
      const c = stage.camera.position;
      if (!force && last && Math.hypot(c.x - last[0], c.z - last[1]) < MOVE) return;
      last = [c.x, c.z];
      for (const k of kinds) {
        let n = 0;
        k.items.length = 0;
        for (const it of k.list) {
          if (Math.abs(it.x - c.x) > REACH + MOVE || Math.abs(it.z - c.z) > REACH + MOVE) continue;
          if (Math.hypot(it.x - c.x, it.z - c.z) > REACH + MOVE) continue;
          // (posts and caps are cylinders: w their diameter; faces and backs are plates: w by h)
          sc.set(it.w, it.h, k.depth ? 1 : it.w);
          m4.compose(v.set(it.x, it.y, it.z), q.setFromAxisAngle(up, it.yaw), sc);
          k.mesh.setMatrixAt(n, m4);
          if (k.list === faces) aRect.setXYZW(n, it.rect[0], it.rect[1], it.rect[2], it.rect[3]);
          k.items[n] = it;
          n++;
        }
        k.mesh.count = n; k.drawn = n;
        k.mesh.instanceMatrix.needsUpdate = true;
        k.mesh.visible = n > 0;
      }
      aRect.needsUpdate = true;
    }
    repack(true);

    // the new posts stand in the walker's way (a signal pole already does); the walk network stamps them now
    const discs = plan.posts.filter(p => !p.onPole).map(p => [p.x, p.z, 0.12]);
    const self = {
      actions: {
        footprints: () => ({ discs }),
        where: () => ({ ...plan.counts, size: SIZE }),
        list: () => plan.posts.map((p, i) => ({ i, x: p.x, z: p.z, y: p.y, onPole: p.onPole, nodes: p.nodes,
          blades: p.blades.map(b => b.says), regs: p.regs.map(r => ({ kind: r.kind, says: r.says, faces: compass(r.faces[0], r.faces[1]) })) })),
        near: (x, z, r = 30) => self.actions.list().filter(p => Math.hypot(p.x - x, p.z - z) <= r)
          .sort((a, b) => Math.hypot(a.x - x, a.z - z) - Math.hypot(b.x - x, b.z - z)),
        junctions: () => plan.junctions.map(j => ({ node: j.node, x: j.x, z: j.z, corners: j.corners,
          streets: j.streets.map(s => ({ name: s.name, oneWay: s.oneWay })), forbidden: j.forbidden })),
        unsigned: () => plan.unsigned,
        pick(name, i) {
          const k = kinds.find(m => m.mesh.name === name);
          const it = k?.items[i];
          if (!it) return null;
          if (it.rec) return { ...it.rec, x: +it.x.toFixed(2), z: +it.z.toFixed(2) };
          return { kind: k.name.endsWith("posts") || k.name.endsWith("caps") ? "sign post" : "sign back", x: +it.x.toFixed(2), z: +it.z.toFixed(2) };
        },
      },
      report: () => ({ counts: plan.counts, drawn: Object.fromEntries(kinds.map(k => [k.name, k.drawn])), atlas: [AW, AH], size: SIZE }),
      update() { repack(); },
      dispose() {
        stage.scene.remove(group);
        for (const k of kinds) k.mesh.dispose();
        faceGeo.dispose(); backGeo.dispose(); postGeo.dispose(); faceMat.dispose(); backMat.dispose(); postMat.dispose(); atlas.dispose();
      },
    };
    return self;
  },
};
