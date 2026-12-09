//C11 follow-on, the road signs layer: street name blades, ONE WAY and no turn signs at every signed junction of the
// map, as the build placed them (src/city3d/signs.py, data/signs/<i>_<k>.json, one file per 2048 m block; the
// index's `signs` entry). Rolled out from the prototype at Kearny Street and Bush Street (the look approved there):
//- street name signs: a post on each corner with two name blades, one per street, each parallel to the street it
//names, so the cars on the other street read it (San Francisco style: white capitals on green, the name as its
//blade shows it, "BUSH ST", the hundred block small at each end where an address supports one, else none);
//- ONE WAY signs (MUTCD R6-1, 36 x 12 in) on the far corners as the cross street's drivers come up, the arrow the
//way the one-way street runs;
//- no turn signs (MUTCD R3-1 no right turn, R3-2 no left turn, 30 x 30 in) on the far right corner where an
//approach has a left or right that exists in the street layout but no move to it in the network (each with its
//cause: "oncoming", the traffic engine's no left across its own road's oncoming stream, or "build"; NO_TURN_CAUSES
//says which are drawn);
//- speed limit signs (MUTCD R2-1: white, SPEED LIMIT over the number in mph, black on white) on their
//own posts on the right of the road, just past a junction where the limit changes and every 400 m of a street
//(1600 m of a freeway) since the last one, facing the drivers coming up; the number is the link's own limit
//(the network's mph, as the car's screen shows it). Sized as MUTCD 2009 Table 2B-1 by the road, bottom 7 ft up.
//Their faces are a texture of their own (one cell per limit the map has, the index's limit_mph, painted once
//with its mip levels painted too, so a sign far off reads as a plate, not a shimmer).
// Off by default in the viewer (?on=signs, or the layers panel); a drive turns it on (src/runtime/run.py, task.json
// "signs": true). Shapes and colours from the US federal sign standard (MUTCD 2009, public domain; FHWA Standard
// Highway Signs). The faces are painted on canvases, as NYC World's web/src/street/signs.js paints its signs (its
//approach and its fit copied, commit 755bdc9), into ONE atlas texture; posts, faces and plate backs are three
// instanced meshes, drawn unlit (MeshBasicMaterial) as the page's other things are, and only within REACH of the
// camera, repacked when it moves MOVE metres (as things.js does). A blade's name is painted only within TEXT_REACH
// (beyond, a plain green blade: its letters would be a pixel high); the atlas holds the names in reach, the nearest
// first, painted into its cells as they come into reach.
//
// Actions: near(x, z, r) the signed junctions round a point and every sign there (what it says, where, which way it
//faces), limits(x, z, r) the speed limit signs round a point, settle every block wanted fetched. report: blocks, junctions and posts in reach, what is drawn, the
// atlas, the build's counts.
import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { loadIndex, url, boxDistance } from "../data.js";

// the size of every sign plate: 1 is real life (blades 1.12 x 0.24 m, R6-1 0.914 x 0.305 m, R3 0.762 m); the blades
// stay on top of the post and the other signs stack down under them at any size
export const SIGN_SCALE = 1;
// which no turn signs are drawn, by their cause (see above). "oncoming" signs (74,908 of them) are the traffic
// engine's own no-left-across-oncoming rule, not a real-life restriction, so they are not drawn (a real
// driver could make those lefts; the fix is to let the car yield and turn, sampled around Kearny and Bush). The
// map has no turn restrictions of its own, so only the 38 "build" signs (the network's other passes) stay.
export const NO_TURN_CAUSES = new Set(["build"]);
const REACH = 260;       // metres from the camera: posts and signs drawn
const TEXT_REACH = 160;  // and the blades' names painted
const LOAD = 700;        // a block's box this near the camera is fetched
const DROP = 1600;       // and let go past this
const MOVE = 10;         // repacked when the camera has moved this far
const POST = { r: 0.05, top: 2.94, sink: 0.15, colour: "#7d858c" };
const BLADE = { w: 1.12 * SIGN_SCALE, h: 0.24 * SIGN_SCALE, gap: 0.02 };
const ONE_WAY = { w: 0.914 * SIGN_SCALE, h: 0.305 * SIGN_SCALE };
const NO_TURN = { w: 0.762 * SIGN_SCALE, h: 0.762 * SIGN_SCALE };
const STACK = { top: POST.top - 0.165, gap: 0.055 }; // (the first sign under the blades: the prototype's ONE WAY at 2.62 m)
const GREEN = "#006b3f", WHITE = "#ffffff", BLACK = "#111111", RED = "#c8102e";
const WIDE = "'DejaVu Sans', 'Liberation Sans', Arial, sans-serif";
const NARROW = "'DejaVu Sans Condensed', 'Liberation Sans Narrow', 'Arial Narrow', 'DejaVu Sans', sans-serif";
// the atlas: its fixed cells (the ONE WAYs, the no turns, a plain blade) on top, then the names' cells
const ATLAS = { w: 2048, h: 4096, cell: [512, 128], top: 384 };
const FIXED = { oneWayRight: [0, 0, 756, 252], oneWayLeft: [768, 0, 756, 252], noLeft: [1536, 0, 248, 248],
  noRight: [1792, 0, 248, 248], plain: [4, 266, 504, 108] };
const CAPS = { posts: 4096, faces: 20000, backs: 14000, limits: 2048 };
// the speed limit signs: (w, h) m by the build's size (MUTCD 2009 Table 2B-1: one lane 24 x 30 in, more lanes 30 x 36,
// expressway 36 x 48, freeway 48 x 60), the plate's bottom 7 ft up, its post (a U channel, drawn round) a little over it
const LIMIT_SIZES = [[0.610, 0.762], [0.762, 0.914], [0.914, 1.219], [1.219, 1.524]].map(([w, h]) => [w * SIGN_SCALE, h * SIGN_SCALE]);
const LIMIT = { bottom: 2.13, post: 0.035, over: 0.06, tex: 1024, cell: [160, 200], cols: 6, bias: -1 };

//fit a line of text into a width: the largest font size up to `max` (NYC World's web/src/street/signs.js fit)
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

// a street name blade in the box (x, y, W, H): white border and capitals on green, the hundred blocks small at its
// two ends (the prototype's painting)
function paintBlade(g, x, y, W, H, name, left, right) {
  g.save(); g.translate(x, y);
  g.fillStyle = WHITE; roundRect(g, 0, 0, W, H, H * 0.12); g.fill();
  g.fillStyle = GREEN; roundRect(g, H * 0.04, H * 0.04, W - H * 0.08, H - H * 0.08, H * 0.09); g.fill();
  if (name) {
    g.fillStyle = WHITE; g.textBaseline = "middle";
    const numbers = left != null || right != null, side = numbers ? H * 0.62 : H * 0.2;
    g.font = `700 ${Math.round(H * 0.3)}px ${NARROW}`;
    if (left != null) { g.textAlign = "left"; g.fillText(String(left), H * 0.16, H * 0.53); }
    if (right != null) { g.textAlign = "right"; g.fillText(String(right), W - H * 0.16, H * 0.53); }
    g.textAlign = "center";
    fit(g, name, s => `700 ${s}px ${NARROW}`, Math.round(H * 0.7), W - 2 * side);
    g.fillText(name, W / 2, H * 0.54);
  }
  g.restore();
}
// R6-1: a black rectangle with a white border, a white arrow carrying ONE WAY in black, pointing right or left
function paintOneWay(g, x0_, y0_, W, H, pointsRight) {
  g.save(); g.translate(x0_, y0_);
  g.fillStyle = WHITE; roundRect(g, 0, 0, W, H, H * 0.08); g.fill();
  g.fillStyle = BLACK; roundRect(g, H * 0.04, H * 0.04, W - H * 0.08, H - H * 0.08, H * 0.06); g.fill();
  g.save();
  if (!pointsRight) { g.translate(W, 0); g.scale(-1, 1); }
  const x0 = W * 0.06, x1 = W * 0.94, head = H * 0.62, sh = H * 0.42, hh = H * 0.8, mid = H / 2;
  g.fillStyle = WHITE; g.beginPath();
  g.moveTo(x0, mid - sh / 2); g.lineTo(x1 - head, mid - sh / 2); g.lineTo(x1 - head, mid - hh / 2); g.lineTo(x1, mid);
  g.lineTo(x1 - head, mid + hh / 2); g.lineTo(x1 - head, mid + sh / 2); g.lineTo(x0, mid + sh / 2); g.closePath(); g.fill();
  g.restore();
  g.fillStyle = BLACK; g.textAlign = "center"; g.textBaseline = "middle";
  const tx = pointsRight ? x0 + (x1 - head - x0) / 2 + W * 0.01 : W - (x0 + (x1 - head - x0) / 2) - W * 0.01;
  fit(g, "ONE WAY", s => `700 ${s}px ${NARROW}`, Math.round(sh * 0.86), (x1 - head - x0) * 0.94);
  g.fillText("ONE WAY", tx, mid + H * 0.01);
  g.restore();
}
// R3-1 / R3-2: white square, black border, a black arrow turning left or right, a red circle with a slash over it
function paintNoTurn(g, x, y, S, left) {
  g.save(); g.translate(x, y);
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

// R2-1: a white plate with a thin black border inset, SPEED and LIMIT in black capitals over the number (MUTCD's
// layout for the 24 x 30 in sign: 4 in letters, a 10 in number, scaled with the plate)
function paintLimit(g, x, y, W, H, mph) {
  g.save(); g.translate(x, y);
  g.fillStyle = WHITE; roundRect(g, 0, 0, W, H, W * 0.05); g.fill();
  g.strokeStyle = BLACK; g.lineWidth = W * 0.025; roundRect(g, W * 0.035, W * 0.035, W - W * 0.07, H - W * 0.07, W * 0.035); g.stroke();
  g.fillStyle = BLACK; g.textAlign = "center"; g.textBaseline = "middle";
  fit(g, "SPEED", s => `700 ${s}px ${NARROW}`, Math.round(H * 0.19), W * 0.74);
  g.fillText("SPEED", W / 2, H * 0.19);
  fit(g, "LIMIT", s => `700 ${s}px ${NARROW}`, Math.round(H * 0.19), W * 0.74);
  g.fillText("LIMIT", W / 2, H * 0.37);
  // (the number in a wide bold face, as the sign's Series D/E figures are: it is what a driver reads from afar)
  fit(g, String(mph), s => `700 ${s}px ${WIDE}`, Math.round(H * 0.46), W * 0.84);
  g.fillText(String(mph), W / 2, H * 0.7);
  g.restore();
}

const compass = (dx, dz) => (Math.abs(dx) > Math.abs(dz) ? (dx > 0 ? "east" : "west") : (dz > 0 ? "south" : "north"));
// a canvas rectangle [x, y, w, h] as the atlas texture's uv rectangle (the texture flips y)
const rectUv = (/** @type {number[]} */ [x, y, w, h]) => [x / ATLAS.w, 1 - (y + h) / ATLAS.h, w / ATLAS.w, h / ATLAS.h];

// the post's heights: the two blades on top of it, the other signs stacked down under them in the build's order
const BLADE_Y = [POST.top + BLADE.h / 2, POST.top + BLADE.h * 1.5 + BLADE.gap];
//(the roundabout tasks: at a junction on a circle (a street the blades call "... CIR"), the blade of the
//street leaving it is drawn EXIT_SCALE times its size, lower, under the circle's own: the exit's name read from the
//ring as the car comes up to it, about 25 m out, as the larger street name signs posted at roundabout exits are
//(MUTCD 2009 2D.43 lets a street name sign be larger where it is read from further off). At 1x the blade's letters
//were some 5 px high at 25 m in the 1280 x 720 dashcam, readable only from about 15 m)
export const EXIT_SCALE = 2.5;
const RING = /\bCIR$/;
function bladeStack(p) {
  const ring = p.blades.some(b => RING.test(b.name));
  const sizes = p.blades.map(b => (ring && !RING.test(b.name) ? EXIT_SCALE : 1));
  if (!sizes.some(k => k !== 1)) return { ys: BLADE_Y, sizes };
  // (the big blade first, on top of the post; the circle's own over it)
  const order = sizes.map((k, i) => [k === 1 ? 1 : 0, i]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, i]) => i);
  const ys = new Array(sizes.length);
  let y = POST.top;
  for (const i of order) { const h = BLADE.h * sizes[i]; ys[i] = y + h / 2; y += h + BLADE.gap; }
  return { ys, sizes };
}
function stackHeights(signs) {
  let top = STACK.top;
  return signs.map(s => {
    const h = s[0] === "o" ? ONE_WAY.h : NO_TURN.h;
    const y = top - h / 2;
    top -= h + STACK.gap;
    return y;
  });
}

export const signsLayer = {
  id: "signs",
  needs: ["ground"],
  label: "road signs",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const info = index.signs;
    const g0 = index.grid;
    const blocks = info.blocks.map(b => ({ ...b, key: b.t.join("_"),
      box: [g0.x0 + b.t[0] * g0.block, g0.z0 + b.t[1] * g0.block, g0.x0 + (b.t[0] + 1) * g0.block, g0.z0 + (b.t[1] + 1) * g0.block] }));
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? null;
    const group = new THREE.Group();
    group.name = "signs";
    stage.scene.add(group);

    let last = null, dirty = true, frame = 0, unresolved = 0;
    // (a post stands on the ground as it has loaded: each ground tile in or out lifts the posts again at the next
    // update, so a post placed while only the far view's coarse ground was in does not stay sunk or floating)
    const unsubscribe = layers.get("ground")?.actions?.subscribe?.(() => { dirty = true; });

    // ---- the atlas -------------------------------------------------------------------------------------------------
    const atlas = document.createElement("canvas");
    atlas.width = ATLAS.w; atlas.height = ATLAS.h;
    const ag = atlas.getContext("2d");
    paintOneWay(ag, ...FIXED.oneWayRight, true);
    paintOneWay(ag, ...FIXED.oneWayLeft, false);
    paintNoTurn(ag, FIXED.noLeft[0], FIXED.noLeft[1], FIXED.noLeft[2], true);
    paintNoTurn(ag, FIXED.noRight[0], FIXED.noRight[1], FIXED.noRight[2], false);
    paintBlade(ag, ...FIXED.plain, "", null, null);
    const tex = new THREE.CanvasTexture(atlas);
    tex.colorSpace = THREE.SRGBColorSpace;
    // This atlas changes as street names come into reach. copyTextureToTexture regenerates the whole mip chain after
    // every cell upload when mipmaps are on. SwiftShader can round one generated texel differently across browser
    // processes, which made a replay differ by one JPEG byte on a distant blade. Sample the uploaded base level
    // directly: bilinear filtering is deterministic, and avoids rebuilding a 2048 by 4096 mip chain for each name.
    tex.generateMipmaps = false; tex.minFilter = tex.magFilter = THREE.LinearFilter;
    stage.renderer?.initTexture?.(tex);
    // the names' cells: [x, y] of each, which name each holds, the nearest names first
    const cells = [];
    for (let y = ATLAS.top; y + ATLAS.cell[1] <= ATLAS.h; y += ATLAS.cell[1])
      for (let x = 0; x + ATLAS.cell[0] <= ATLAS.w; x += ATLAS.cell[0]) cells.push({ x, y, key: null, used: -1 });
    const cellOf = new Map();
    const cellCanvas = document.createElement("canvas");
    cellCanvas.width = ATLAS.cell[0]; cellCanvas.height = ATLAS.cell[1];
    const cg = cellCanvas.getContext("2d");
    const cellTex = new THREE.CanvasTexture(cellCanvas);
    const at = new THREE.Vector2();
    let painted = 0, overflow = 0, uploads = 0;
    const bladeRect = c => rectUv([c.x + 4, c.y + 10, 504, 108]);
    function paintCell(c, key, name, left, right) {
      cg.clearRect(0, 0, cellCanvas.width, cellCanvas.height);
      paintBlade(cg, 4, 10, 504, 108, name, left, right);
      ag.clearRect(c.x, c.y, ATLAS.cell[0], ATLAS.cell[1]);
      ag.drawImage(cellCanvas, c.x, c.y);
      if (stage.renderer?.copyTextureToTexture && stage.renderer.properties.get(tex).__webglTexture) {
        at.set(c.x, ATLAS.h - c.y - ATLAS.cell[1]);
        stage.renderer.copyTextureToTexture(at, cellTex, tex);
      } else tex.needsUpdate = true;
      uploads++;
      if (c.key) cellOf.delete(c.key);
      c.key = key;
      cellOf.set(key, c);
      painted++;
    }

    // ---- the meshes ------------------------------------------------------------------------------------------------
    const postGeo = mergeGeometries([
      new THREE.CylinderGeometry(POST.r, POST.r, POST.top + POST.sink, 10).translate(0, (POST.top - POST.sink) / 2, 0),
      // (the cap the two blades sit on, one over the other, as San Francisco mounts them on top of the pole)
      new THREE.CylinderGeometry(0.05, 0.05, BLADE.gap + 0.01, 8).translate(0, (BLADE_Y[0] + BLADE_Y[1]) / 2, 0),
    ]);
    const postMat = new THREE.MeshBasicMaterial({ color: POST.colour, fog: true });
    // (the plates' backs drawn a little deeper than they are, so the faces in front of them always win the depth test,
    // seen from far or along the plate)
    const backMat = new THREE.MeshBasicMaterial({ color: "#8f979d", fog: true, polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2 });
    const faceGeo = new THREE.PlaneGeometry(1, 1);
    const aRect = new THREE.InstancedBufferAttribute(new Float32Array(CAPS.faces * 4), 4).setUsage(THREE.DynamicDrawUsage);
    faceGeo.setAttribute("aRect", aRect);
    const faceMat = new THREE.MeshBasicMaterial({ map: tex, fog: true, alphaTest: 0.5 });
    faceMat.onBeforeCompile = shader => {
      shader.vertexShader = shader.vertexShader
        .replace("#include <common>", "#include <common>\nattribute vec4 aRect;")
        .replace("#include <uv_vertex>", "#include <uv_vertex>\nvMapUv = aRect.xy + uv * aRect.zw;");
    };
    faceMat.customProgramCacheKey = () => "signs-atlas";
    const backGeo = new THREE.BoxGeometry(1, 1, 1);
    const posts = new THREE.InstancedMesh(postGeo, postMat, CAPS.posts);
    const faces = new THREE.InstancedMesh(faceGeo, faceMat, CAPS.faces);
    const backs = new THREE.InstancedMesh(backGeo, backMat, CAPS.backs);
    posts.name = "signs:posts"; faces.name = "signs:faces"; backs.name = "signs:backs";
    for (const m of [posts, faces, backs]) {
      m.frustumCulled = false; m.count = 0; m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); group.add(m);
    }
    // the speed limit signs: their faces' texture (a cell per limit the map has, painted once, its mip levels painted
    // from it, as a browser's own would be, but the same in every process), their faces and their posts
    const limitMph = info.limit_mph || [];
    const limitCell = new Map(limitMph.slice(0, LIMIT.cols * Math.floor(LIMIT.tex / LIMIT.cell[1])).map((v, i) => [v, i]));
    const lc = document.createElement("canvas");
    lc.width = lc.height = LIMIT.tex;
    const lg = lc.getContext("2d");
    const limitRect = new Map();
    for (const [v, i] of limitCell) {
      const x = (i % LIMIT.cols) * LIMIT.cell[0], y = Math.floor(i / LIMIT.cols) * LIMIT.cell[1];
      paintLimit(lg, x + 4, y + 5, LIMIT.cell[0] - 8, LIMIT.cell[1] - 10, v);
      const T = LIMIT.tex, w = LIMIT.cell[0] - 8, h = LIMIT.cell[1] - 10;
      limitRect.set(v, [(x + 4) / T, 1 - (y + 5 + h) / T, w / T, h / T]);
    }
    const limitTex = new THREE.CanvasTexture(lc);
    limitTex.colorSpace = THREE.SRGBColorSpace;
    limitTex.generateMipmaps = false;
    limitTex.mipmaps = [lc];
    for (let s = LIMIT.tex / 2; s >= 1; s /= 2) {
      const prev = limitTex.mipmaps[limitTex.mipmaps.length - 1], c = document.createElement("canvas");
      c.width = c.height = s;
      const cg2 = c.getContext("2d");
      cg2.imageSmoothingEnabled = true; cg2.imageSmoothingQuality = "high";
      cg2.drawImage(prev, 0, 0, s, s);
      limitTex.mipmaps.push(c);
    }
    limitTex.minFilter = THREE.LinearMipmapLinearFilter; limitTex.magFilter = THREE.LinearFilter;
    const limitGeo = new THREE.PlaneGeometry(1, 1);
    const lRect = new THREE.InstancedBufferAttribute(new Float32Array(CAPS.limits * 4), 4).setUsage(THREE.DynamicDrawUsage);
    limitGeo.setAttribute("aRect", lRect);
    const limitMat = new THREE.MeshBasicMaterial({ map: limitTex, fog: true });
    // (sampled a mip level sharper than the browser would pick: a sign's number stays readable a little further off,
    // as a real sign's retroreflective figures do, at the cost of a little shimmer far away)
    limitMat.onBeforeCompile = shader => {
      faceMat.onBeforeCompile(shader);
      shader.fragmentShader = shader.fragmentShader.replace("#include <map_fragment>",
        "#ifdef USE_MAP\n  diffuseColor *= texture2D( map, vMapUv, LIMIT_BIAS );\n#endif").replace("#include <common>", "#include <common>\n#define LIMIT_BIAS " + LIMIT.bias.toFixed(1));
    };
    limitMat.customProgramCacheKey = () => "signs-limits";
    const limitPostGeo = new THREE.CylinderGeometry(LIMIT.post, LIMIT.post, 1, 8).translate(0, 0.5, 0);
    const limitFaces = new THREE.InstancedMesh(limitGeo, limitMat, CAPS.limits);
    const limitPosts = new THREE.InstancedMesh(limitPostGeo, postMat, CAPS.limits);
    limitFaces.name = "signs:limits"; limitPosts.name = "signs:limitPosts";
    for (const m of [limitFaces, limitPosts]) {
      m.frustumCulled = false; m.count = 0; m.instanceMatrix.setUsage(THREE.DynamicDrawUsage); group.add(m);
    }

    // ---- the blocks ------------------------------------------------------------------------------------------------
    const loaded = new Map(), loading = new Map(), failed = new Set();
    function load(b) {
      if (loaded.has(b.key)) return Promise.resolve();
      if (loading.has(b.key)) return loading.get(b.key);
      const p = fetch(url(`data/${info.dir}/${b.file}`)).then(r => {
        if (!r.ok) throw new Error(`${b.file}: ${r.status}`);
        return r.json();
      }).then(doc => {
        // each post with its junction, its blades (name, way, the hundred each way) and its other signs
        const list = [];
        for (const j of doc.junctions) {
          for (const [x, z, bl, signs] of j.posts) {
            list.push({ x, z, j, blades: bl.map(([si, dx, dz, plus, minus]) => ({ name: j.streets[si][0], d: [dx, dz], plus, minus })),
              signs: signs.filter(s => s[0] === "o" || NO_TURN_CAUSES.has(s[5])), heights: null });
          }
        }
        for (const p of list) p.heights = stackHeights(p.signs);
        // the speed limit signs: [x, z, y, nx, nz, mph, size, why, link]
        const limits = (doc.limits || []).map(([x, z, y, nx, nz, mph, size, why, link]) => ({ x, z, y, n: [nx, nz], mph, size, why, link }));
        loaded.set(b.key, { b, posts: list, junctions: doc.junctions, limits });
        loading.delete(b.key);
        dirty = true;
      }).catch(e => { console.warn(`signs: ${b.file} failed`, e); loading.delete(b.key); failed.add(b.key); });
      loading.set(b.key, p);
      return p;
    }
    const camXZ = () => ({ x: stage.camera.position.x, z: stage.camera.position.z });
    const wanted = (f, r) => blocks.filter(b => !failed.has(b.key) && boxDistance(b.box, f.x, f.z) < r);
    function fetchAround() {
      const f = camXZ();
      for (const b of wanted(f, LOAD)) load(b);
      for (const [k, v] of loaded) if (boxDistance(v.b.box, f.x, f.z) > DROP) { loaded.delete(k); dirty = true; }
    }

    // ---- the repack ------------------------------------------------------------------------------------------------
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v = new THREE.Vector3(), s3 = new THREE.Vector3();
    const R = { oneWayRight: rectUv(FIXED.oneWayRight), oneWayLeft: rectUv(FIXED.oneWayLeft), noLeft: rectUv(FIXED.noLeft),
      noRight: rectUv(FIXED.noRight), plain: rectUv(FIXED.plain) };
    const drawn = { posts: 0, faces: 0, backs: 0, named: 0, plain: 0, overflow: 0, limits: 0 };
    let inReach = [];
    function face(px, py, pz, n, push, w, h, rect) {
      if (drawn.faces >= CAPS.faces) return;
      q.setFromAxisAngle(up, Math.atan2(n[0], n[1]));
      m4.compose(v.set(px + n[0] * push, py, pz + n[1] * push), q, s3.set(w, h, 1));
      faces.setMatrixAt(drawn.faces, m4);
      aRect.setXYZW(drawn.faces, rect[0], rect[1], rect[2], rect[3]);
      drawn.faces++;
    }
    function back(px, py, pz, n, push, w, h, t) {
      if (drawn.backs >= CAPS.backs) return;
      q.setFromAxisAngle(up, Math.atan2(n[0], n[1]));
      m4.compose(v.set(px + n[0] * push, py, pz + n[1] * push), q, s3.set(w, h, t));
      backs.setMatrixAt(drawn.backs, m4);
      drawn.backs++;
    }
    // a blade face's numbers for the viewer facing it (normal n): the end on their right shows the block that way
    function faceNumbers(b, n) {
      const r = [n[1], -n[0]], towardPlus = r[0] * b.d[0] + r[1] * b.d[1] > 0;
      return towardPlus ? { left: b.minus, right: b.plus } : { left: b.plus, right: b.minus };
    }
    function repack(force = false) {
      const c = camXZ();
      if (!force && !dirty && last && Math.hypot(c.x - last[0], c.z - last[1]) < MOVE) return;
      last = [c.x, c.z]; dirty = false; frame++;
      // the posts in reach, nearest first (so the atlas holds the nearest names)
      inReach = [];
      for (const { b, posts: list } of loaded.values()) {
        if (boxDistance(b.box, c.x, c.z) > REACH) continue;
        for (const p of list) {
          const d = Math.hypot(p.x - c.x, p.z - c.z);
          if (d <= REACH) inReach.push([d, p]);
        }
      }
      inReach.sort((a, b) => a[0] - b[0] || a[1].x - b[1].x || a[1].z - b[1].z);
      // the names wanted now: keep those painted, paint the new ones into free cells, the nearest first
      const want = [];
      for (const [d, p] of inReach) {
        if (d > TEXT_REACH) break;
        for (const b of p.blades) {
          const n = [-b.d[1], b.d[0]];
          for (const nn of [n, [-n[0], -n[1]]]) {
            const { left, right } = faceNumbers(b, nn);
            want.push([`${b.name}|${left ?? ""}|${right ?? ""}`, b.name, left, right]);
          }
        }
      }
      const needed = new Set();
      for (const [key] of want) { if (needed.size >= cells.length) break; needed.add(key); }
      for (const key of needed) { const cc = cellOf.get(key); if (cc) cc.used = frame; }
      const free = cells.filter(cc => cc.used !== frame);
      for (const [key, name, left, right] of want) {
        if (!needed.has(key) || cellOf.get(key)?.used === frame) continue;
        const cc = free.shift();
        if (!cc) break;
        paintCell(cc, key, name, left, right);
        cc.used = frame;
      }
      drawn.posts = drawn.faces = drawn.backs = drawn.named = drawn.plain = drawn.overflow = drawn.limits = 0;
      unresolved = 0;
      for (const [d, p] of inReach) {
        if (drawn.posts >= CAPS.posts) break;
        let y = groundAt(p.x, p.z);
        if (y == null) { y = p.j.y; unresolved++; }
        m4.makeTranslation(p.x, y, p.z);
        posts.setMatrixAt(drawn.posts++, m4);
        const stack = bladeStack(p);
        p.blades.forEach((b, i) => {
          const n = [-b.d[1], b.d[0]], by = y + stack.ys[i], k = stack.sizes[i];
          for (const nn of [n, [-n[0], -n[1]]]) {
            let rect = R.plain;
            if (d <= TEXT_REACH) {
              const { left, right } = faceNumbers(b, nn);
              const cc = cellOf.get(`${b.name}|${left ?? ""}|${right ?? ""}`);
              if (cc && cc.used === frame) { rect = bladeRect(cc); drawn.named++; } else drawn.overflow++;
            } else drawn.plain++;
            face(p.x, by, p.z, nn, 0.008, BLADE.w * k, BLADE.h * k, rect);
          }
          // (a thin grey back between the faces, so the edge reads as a plate)
          back(p.x, by, p.z, n, 0, BLADE.w * k * 0.995, BLADE.h * k * 0.99, 0.004);
        });
        p.signs.forEach((s, i) => {
          const n = [s[1], s[2]], sy = y + p.heights[i];
          if (s[0] === "o") {
            face(p.x, sy, p.z, n, POST.r + 0.012, ONE_WAY.w, ONE_WAY.h, s[4] ? R.oneWayRight : R.oneWayLeft);
            back(p.x, sy, p.z, n, POST.r + 0.006, ONE_WAY.w, ONE_WAY.h, 0.004);
          } else {
            face(p.x, sy, p.z, n, 0.08, NO_TURN.w, NO_TURN.h, s[4] === "l" ? R.noLeft : R.noRight);
            back(p.x, sy, p.z, n, 0.074, NO_TURN.w, NO_TURN.h, 0.004);
          }
        });
      }
      // the speed limit signs in reach, nearest first
      const lim = [];
      for (const { b, limits } of loaded.values()) {
        if (boxDistance(b.box, c.x, c.z) > REACH) continue;
        for (const s of limits) {
          const d = Math.hypot(s.x - c.x, s.z - c.z);
          if (d <= REACH && limitRect.has(s.mph)) lim.push([d, s]);
        }
      }
      lim.sort((a, b) => a[0] - b[0] || a[1].x - b[1].x || a[1].z - b[1].z);
      for (const [, s] of lim) {
        if (drawn.limits >= CAPS.limits) break;
        let y = groundAt(s.x, s.z);
        if (y == null) { y = s.y; unresolved++; }
        const [w, h] = LIMIT_SIZES[s.size] || LIMIT_SIZES[0], cy = y + LIMIT.bottom + h / 2;
        m4.compose(v.set(s.x, y - POST.sink, s.z), q.identity(), s3.set(1, LIMIT.bottom + h + LIMIT.over + POST.sink, 1));
        limitPosts.setMatrixAt(drawn.limits, m4);
        q.setFromAxisAngle(up, Math.atan2(s.n[0], s.n[1]));
        m4.compose(v.set(s.x + s.n[0] * (LIMIT.post + 0.012), cy, s.z + s.n[1] * (LIMIT.post + 0.012)), q, s3.set(w, h, 1));
        limitFaces.setMatrixAt(drawn.limits, m4);
        const r = limitRect.get(s.mph);
        lRect.setXYZW(drawn.limits, r[0], r[1], r[2], r[3]);
        back(s.x, cy, s.z, s.n, LIMIT.post + 0.006, w, h, 0.004);
        drawn.limits++;
      }
      for (const m of [posts, faces, backs, limitFaces, limitPosts]) m.instanceMatrix.needsUpdate = true;
      aRect.needsUpdate = true; lRect.needsUpdate = true;
      posts.count = drawn.posts; faces.count = drawn.faces; backs.count = drawn.backs;
      limitFaces.count = limitPosts.count = drawn.limits;
      overflow = drawn.overflow;
    }
    fetchAround();
    await Promise.all(wanted(camXZ(), LOAD).map(load));
    repack(true);

    const says = (p, s) => s[0] === "o" ? `ONE WAY, arrow ${s[4] ? "right" : "left"} (${p.j.streets[s[5]][0]})`
      : `NO ${s[4] === "l" ? "LEFT" : "RIGHT"} TURN (R3-${s[4] === "l" ? 2 : 1}, ${s[5]})`;
    return {
      actions: {
        // the signed junctions within r of a point, each post and what its signs say, which way each faces
        near(x, z, r = 60) {
          const out = [];
          for (const { junctions } of loaded.values()) for (const j of junctions) {
            if (Math.hypot(j.x - x, j.z - z) > r) continue;
            out.push({ id: j.id, x: j.x, z: j.z, control: j.control, streets: j.streets.map(([name, ow]) => ({ name, oneWay: !!ow })),
              posts: j.posts.map(([px, pz, bl, ss]) => ({ x: px, z: pz, corner: compass(px - j.x, 0) + " " + compass(0, pz - j.z),
                blades: bl.map(([si, dx, dz, plus, minus]) => ({ name: j.streets[si][0], runs: compass(dx, dz), plus, minus })),
                signs: ss.map(s => ({ kind: s[0] === "o" ? "one way" : `no ${s[4] === "l" ? "left" : "right"} turn`, faces: compass(s[1], s[2]),
                  says: says({ j }, s), drawn: s[0] === "o" || NO_TURN_CAUSES.has(s[5]) })) })) });
          }
          return out.sort((a, b) => Math.hypot(a.x - x, a.z - z) - Math.hypot(b.x - x, b.z - z));
        },
        // the speed limit signs within r of a point, nearest first: where, what it says, which way it faces, why
        limits(x, z, r = 60) {
          const out = [];
          for (const { limits } of loaded.values()) for (const s of limits) {
            const d = Math.hypot(s.x - x, s.z - z);
            if (d > r) continue;
            out.push({ x: s.x, z: s.z, mph: s.mph, says: `SPEED LIMIT ${s.mph}`, faces: compass(s.n[0], s.n[1]), n: s.n, size: s.size,
              why: s.why === "c" ? "a change of limit" : "a repeat", link: s.link, distance: +d.toFixed(1), drawn: limitRect.has(s.mph) });
          }
          return out.sort((a, b) => a.distance - b.distance || a.x - b.x);
        },
        async settle() {
          fetchAround();
          await Promise.all(wanted(camXZ(), LOAD).map(load));
        },
      },
      report: () => ({ blocks: { loaded: loaded.size, of: blocks.length }, inReach: inReach.length, drawn: { ...drawn },
        atlas: { cells: cells.length, painted, uploads, overflow, mipmaps: tex.generateMipmaps }, scale: SIGN_SCALE, unresolved, counts: info.counts }),
      update() {
        fetchAround();
        repack(unresolved > 0 && inReach.some(([, p]) => groundAt(p.x, p.z) != null));
      },
      dispose() {
        unsubscribe?.();
        stage.scene.remove(group);
        for (const d of [postGeo, faceGeo, backGeo, postMat, backMat, faceMat, tex, cellTex, limitGeo, limitMat, limitTex, limitPostGeo]) d.dispose();
        for (const m of [posts, faces, backs, limitFaces, limitPosts]) m.dispose();
      },
    };
  },
};
