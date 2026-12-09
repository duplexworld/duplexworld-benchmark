//C11 follow-on, the freeway overhead guide signs on the highway tasks' stretches, rolled out from the
//US-101 exit 408 sample of (worlds/trial-board/samples/freeway-signs-101/). The build places them
// (src/city3d/freeway_signs.py, data/freeway_signs.json, the index's `freeway_signs` entry): US 101 through San
// Francisco, I-80 from US 101 over the Bay Bridge (the Yerba Buena Island tunnel approach included), and the
// MacArthur Maze's forks (I-80, I-580, I-880). At every split of those freeways:
//- an EXIT DIRECTION sign near the gore, over the lanes that leave, with the exit number plaque (LEFT where the
//ramp leaves on the left), the route shields, the place names and an arrow slanting off the way the ramp goes;
//at a major split (a fork, or an exit to another freeway) a pull-through panel over the lanes that go on, with
//a down arrow over each;
//- ADVANCE signs about 1 mile and 1/2 mile back (where 800 ft from every other sign allows; else one at 1/4
//mile), with the distance and a down arrow over each lane that serves the exit, and a yellow EXIT ONLY band
//over the lanes that serve only the exit (the traffic engine's own gore rule, so the sign and the car agree).
// Every word on a sign is an OpenStreetMap tag of the ramp or the freeway (the build's `sources` say which); where
// OSM has none the sign prints none (the build lists the gaps).
//
// Letter sizes are real: MUTCD 2009 Table 2E-4, overhead column (destination capitals 20 in, lower case 15 in, the
// exit plaque's words 10 in and numerals 15 in, distance numerals 18 in, its fraction and words 12 in, EXIT ONLY 12 in,
// route shields 36 in, the cardinal direction 15 in), the panel sized round its words (6 in margins) and hung with its
// bottom 5.3 m over the road (MUTCD 2A.18's 17 ft plus a margin) on a truss across the carriageway. Faces are painted
// on canvases (as the sample and signs.js do), each its own CanvasTexture, unlit (MeshBasicMaterial) like the rest of
// the page; built only within BUILD_R of the camera and let go beyond DROP_R. Green #006b3f on white, the US MUTCD
// guide-sign look (public domain; FHWA Standard Highway Signs).
//
// The whole-map page draws them wherever its index has them (`when` in layers/index.js); a drive's chunk has them
// only when its task says `freeway_signs: true` (src/chunk/), so every other drive and every replay is as before.
//
//Actions: near(x, z, r) the signs round a point and what each says; list every sign; settle builds those in
//reach. report: loaded, signs, built.
import * as THREE from "three";
import { loadIndex, url } from "../data.js";

const GREEN = "#006b3f", WHITE = "#ffffff", BLACK = "#111111", YELLOW = "#ffcc00";
const SANS = "'DejaVu Sans', 'Liberation Sans', Arial, sans-serif";
const IN = 0.0254;                 // metres in an inch
const PX = 100;                    // canvas pixels per metre of sign face
const CAP = 0.729;                 // a capital's height over the font size (DejaVu Sans)
const SIZE = {                     // MUTCD 2009 Table 2E-4, overhead (inches)
  destUpper: 20, plaqueWord: 10, plaqueNum: 15, distNum: 18, distWord: 12, only: 12, shield: 36, cardinal: 15,
  plaqueH: 30, margin: 6, gap: 6, border: 1.5, arrowH: 36, diagArrow: 42,
};
const CLEAR = 5.3;                 // metres from the road to a panel's bottom
const SHOULDER = 2.4;              // the truss reaches this far past the outer lanes' edges
const BUILD_R = 1200, DROP_R = 1600, MOVE = 25;
const m = inches => inches * IN;

function roundRect(g, x, y, w, h, r) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
}
// a font whose capitals stand `inches` high, in canvas pixels
const fontFor = (inches, weight = 700) => `${weight} ${Math.round(m(inches) * PX / CAP)}px ${SANS}`;
function textW(g, text, inches, weight) { g.font = fontFor(inches, weight); return g.measureText(text).width / PX; }

// the route shields (a cut-out faithful enough at sign scale): Interstate (blue and red, white numerals), US (white
// spade-like shield, black numerals), California (the miner's spade, white with black numerals)
function shieldW(s) { return m(SIZE.shield) * (s.num.length >= 3 ? 1.25 : 1); }
function paintShield(g, x, y, s) {
  const w = shieldW(s) * PX, h = m(SIZE.shield) * PX;
  g.save();
  if (s.net === "I") {
    g.fillStyle = WHITE; roundRect(g, x, y, w, h, h * 0.12); g.fill();
    g.fillStyle = "#003f87"; roundRect(g, x + h * 0.05, y + h * 0.26, w - h * 0.1, h * 0.66, h * 0.1); g.fill();
    g.fillStyle = "#af1e2d"; roundRect(g, x + h * 0.05, y + h * 0.05, w - h * 0.1, h * 0.19, h * 0.06); g.fill();
    g.fillStyle = WHITE; g.textAlign = "center"; g.textBaseline = "middle";
    g.font = `700 ${Math.round(h * 0.12)}px ${SANS}`; g.fillText("INTERSTATE", x + w / 2, y + h * 0.15);
    g.font = `700 ${Math.round(h * 0.5)}px ${SANS}`; g.fillText(s.num, x + w / 2, y + h * 0.6, w * 0.86);
  } else if (s.net === "US") {
    g.fillStyle = BLACK; roundRect(g, x, y, w, h, h * 0.08); g.fill();
    g.fillStyle = WHITE;
    g.beginPath(); g.moveTo(x + w * 0.08, y + h * 0.08); g.lineTo(x + w * 0.92, y + h * 0.08);
    g.quadraticCurveTo(x + w * 0.95, y + h * 0.7, x + w / 2, y + h * 0.94);
    g.quadraticCurveTo(x + w * 0.05, y + h * 0.7, x + w * 0.08, y + h * 0.08); g.closePath(); g.fill();
    g.fillStyle = BLACK; g.textAlign = "center"; g.textBaseline = "middle";
    g.font = `700 ${Math.round(h * 0.48)}px ${SANS}`; g.fillText(s.num, x + w / 2, y + h * 0.46, w * 0.8);
  } else {
    g.fillStyle = WHITE;
    g.beginPath(); g.moveTo(x + w / 2, y + h * 0.03);
    g.bezierCurveTo(x + w * 1.02, y + h * 0.03, x + w * 1.02, y + h * 0.62, x + w / 2, y + h * 0.97);
    g.bezierCurveTo(x - w * 0.02, y + h * 0.62, x - w * 0.02, y + h * 0.03, x + w / 2, y + h * 0.03); g.closePath(); g.fill();
    g.strokeStyle = BLACK; g.lineWidth = h * 0.04; g.stroke();
    g.fillStyle = BLACK; g.textAlign = "center"; g.textBaseline = "middle";
    g.font = `700 ${Math.round(h * 0.42)}px ${SANS}`; g.fillText(s.num, x + w / 2, y + h * 0.45, w * 0.7);
  }
  g.restore();
}

// the arrows: "down" (a lane's arrow, shaft and head, white) and "diag-right" / "diag-left" (the exit direction)
function paintArrow(g, cx, cy, hM, kind, colour = WHITE) {
  const s = hM * PX;
  g.save(); g.fillStyle = colour; g.strokeStyle = colour; g.lineCap = "butt"; g.lineJoin = "miter";
  g.translate(cx, cy);
  if (kind !== "down") g.rotate(kind === "diag-right" ? Math.PI / 4 : -Math.PI / 4);
  // an up arrow (rotated for the diagonals), or a down one
  const dir = kind === "down" ? 1 : -1;
  g.lineWidth = s * 0.16;
  g.beginPath(); g.moveTo(0, -dir * s * 0.5); g.lineTo(0, dir * s * 0.12); g.stroke();
  g.beginPath(); g.moveTo(-s * 0.3, dir * s * 0.05); g.lineTo(0, dir * s * 0.5); g.lineTo(s * 0.3, dir * s * 0.05); g.closePath(); g.fill();
  g.restore();
}

// a panel's layout in metres from what it says: the plaque on top, then the shields row, the names, and the bottom row
function layout(g, p) {
  const mg = m(SIZE.margin), gap = m(SIZE.gap);
  const rows = [];
  let w = 0;
  const shieldsW = p.shields.reduce((a, s) => a + shieldW(s) + gap + (s.dir ? textW(g, s.dir.toUpperCase(), SIZE.cardinal) + gap : 0), 0);
  if (p.shields.length) { rows.push({ kind: "shields", h: m(SIZE.shield) }); w = Math.max(w, shieldsW); }
  for (const line of p.lines) { rows.push({ kind: "line", text: line, h: m(SIZE.destUpper) * 1.25 }); w = Math.max(w, textW(g, line, SIZE.destUpper, 600)); }
  let bottom = null;
  if (p.arrow === "down") {
    const dist = p.distance;
    bottom = { kind: "down", h: m(SIZE.arrowH) + (dist ? 0 : 0) };
    if (dist) w = Math.max(w, textW(g, dist, SIZE.distNum) + m(SIZE.arrowH) * 2);
  } else {
    bottom = { kind: p.arrow, h: m(SIZE.diagArrow) };
  }
  rows.push(bottom);
  const only = p.only && p.only.length ? { h: m(SIZE.only) * 1.8 } : null;
  if (only) w = Math.max(w, textW(g, "EXIT ONLY", SIZE.only) + m(SIZE.arrowH) * 2);
  // (the plaque: "EXIT 433C", "LEFT EXIT 19A", or "LEFT" alone over a left exit with no number in OSM)
  const plaque = p.exit || p.left ? { word: p.exit ? `${p.left ? "LEFT " : ""}EXIT ` : "LEFT", num: p.exit ? String(p.exit) : "", h: m(SIZE.plaqueH) } : null;
  if (plaque) plaque.w = textW(g, plaque.word, SIZE.plaqueWord) + (plaque.num ? textW(g, plaque.num, SIZE.plaqueNum) : 0) + 2 * mg;
  const bodyW = Math.max(w + 2 * mg, 2.4, (p.span || 0));
  const bodyH = rows.reduce((a, r) => a + r.h + gap, 0) + 2 * mg - gap + (only ? only.h : 0);
  return { rows, only, plaque, w: bodyW, bodyH, h: bodyH + (plaque ? plaque.h : 0) };
}

// paint a panel (its canvas sized to the layout): arrowsAt are the down arrows' offsets from its centre, in metres
function paintPanel(p, L, arrowsAt, onlyAt) {
  const cv = document.createElement("canvas");
  cv.width = Math.ceil(L.w * PX); cv.height = Math.ceil(L.h * PX);
  const g = cv.getContext("2d");
  const W = cv.width, top = L.plaque ? L.plaque.h * PX : 0, mg = m(SIZE.margin) * PX, gap = m(SIZE.gap) * PX, bd = m(SIZE.border) * PX;
  g.clearRect(0, 0, W, cv.height);
  // the exit number plaque (green with a white border), on top at the side the exit leaves
  if (L.plaque) {
    const pw = Math.min(L.plaque.w * PX, W), px = p.left ? 0 : W - pw;
    g.fillStyle = WHITE; roundRect(g, px, 0, pw, top + bd * 2, bd * 3); g.fill();
    g.fillStyle = GREEN; roundRect(g, px + bd, bd, pw - 2 * bd, top + bd * 2, bd * 2); g.fill();
    g.fillStyle = WHITE; g.textBaseline = "alphabetic"; g.textAlign = "left";
    const word = L.plaque.word, num = L.plaque.num;
    g.font = fontFor(SIZE.plaqueWord); const ww = g.measureText(word).width;
    g.font = fontFor(SIZE.plaqueNum); const nw = g.measureText(num).width;
    let x = px + (pw - ww - nw) / 2;
    const base = top * 0.5 + m(SIZE.plaqueNum) * PX / 2;
    g.font = fontFor(SIZE.plaqueWord); g.fillText(word, x, base); x += ww;
    g.font = fontFor(SIZE.plaqueNum); g.fillText(num, x, base);
  }
  // the body: green, white border
  const by = top, bh = cv.height - top;
  g.fillStyle = WHITE; roundRect(g, 0, by, W, bh, bd * 4); g.fill();
  g.fillStyle = GREEN; roundRect(g, bd, by + bd, W - 2 * bd, bh - 2 * bd, bd * 3); g.fill();
  g.strokeStyle = WHITE; g.lineWidth = bd; roundRect(g, bd * 3, by + bd * 3, W - bd * 6, bh - bd * 6, bd * 3); g.stroke();
  let y = by + mg;
  for (const r of L.rows) {
    const h = r.h * PX;
    if (r.kind === "shields") {
      const total = p.shields.reduce((a, s) => a + (shieldW(s) + m(SIZE.gap)) * PX + (s.dir ? (g.font = fontFor(SIZE.cardinal), g.measureText(s.dir.toUpperCase()).width + gap) : 0), 0) - gap;
      let x = (W - total) / 2;
      for (const s of p.shields) {
        paintShield(g, x, y, s); x += shieldW(s) * PX + gap;
        if (s.dir) {
          g.fillStyle = WHITE; g.font = fontFor(SIZE.cardinal); g.textAlign = "left"; g.textBaseline = "middle";
          const d = s.dir.toUpperCase(); g.fillText(d, x, y + h / 2); x += g.measureText(d).width + gap;
        }
      }
    } else if (r.kind === "line") {
      g.fillStyle = WHITE; g.font = fontFor(SIZE.destUpper, 600); g.textAlign = "center"; g.textBaseline = "alphabetic";
      g.fillText(r.text, W / 2, y + h * 0.82, W - 2 * mg);
    } else if (r.kind === "down") {
      const xs = arrowsAt.length ? arrowsAt : [0];
      for (const a of xs) paintArrow(g, W / 2 + a * PX, y + h / 2, m(SIZE.arrowH), "down");
      if (p.distance) {
        // the distance beside the arrows, on the side away from the exit: numerals 18 in, fraction and MILE 12 in
        const [num, ...rest] = p.distance.split(" ");
        const words = rest.join(" ");
        g.fillStyle = WHITE; g.textBaseline = "alphabetic"; g.textAlign = "left";
        const parts = /\//.test(num) ? [[num, SIZE.distWord], [" " + words, SIZE.distWord]] : words.includes("/") ? [[num, SIZE.distNum], [" " + words, SIZE.distWord]] : [[num, SIZE.distNum], [" " + words, SIZE.distWord]];
        let tw = 0; for (const [t, s] of parts) { g.font = fontFor(s); tw += g.measureText(t).width; }
        const arrowEdge = (p.left ? Math.max(...xs) : Math.min(...xs)) * PX + W / 2;
        let x = p.left ? Math.min(W - mg - tw, arrowEdge + m(SIZE.arrowH) * PX * 0.6) : Math.max(mg, arrowEdge - m(SIZE.arrowH) * PX * 0.6 - tw);
        if (xs.length === 1 && Math.abs(xs[0]) < 0.3) x = mg; // (one arrow in the middle: the distance on the left)
        for (const [t, s] of parts) { g.font = fontFor(s); g.fillText(t, x, y + h * 0.75); x += g.measureText(t).width; }
      }
    } else {
      // the exit direction arrow, at the side the exit leaves
      const ax = r.kind === "diag-left" ? mg + h * 0.6 : W - mg - h * 0.6;
      paintArrow(g, ax, y + h / 2, r.h * 1.05, r.kind);
    }
    y += h + gap;
  }
  if (L.only) {
    // the yellow EXIT ONLY band along the bottom, under the lanes that serve only the exit
    const oh = L.only.h * PX, oy = cv.height - bd * 3 - oh;
    const xs = onlyAt.length ? onlyAt : [0];
    const x0 = Math.max(bd * 3, W / 2 + (Math.min(...xs) - 1.6) * PX), x1 = Math.min(W - bd * 3, W / 2 + (Math.max(...xs) + 1.6) * PX);
    g.fillStyle = YELLOW; g.fillRect(x0, oy, x1 - x0, oh);
    g.fillStyle = BLACK; g.font = fontFor(SIZE.only); g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText("EXIT ONLY", (x0 + x1) / 2, oy + oh / 2, x1 - x0);
  }
  return cv;
}

// a panel: its painted face, and grey plate backs behind the body and behind the plaque only (the canvas is
// clear beside the plaque, so nothing shows there)
function panelMesh(canvas, L, left) {
  const w = L.w, h = L.h;
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  const mat = new THREE.MeshBasicMaterial({ map: tex, fog: true, transparent: true, alphaTest: 0.5 });
  const face = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat);
  const backMat = new THREE.MeshBasicMaterial({ color: "#6f777c", fog: true });
  const grp = new THREE.Group(); grp.add(face);
  const geos = [face.geometry];
  const plates = [[w * 0.98, L.bodyH * 0.97, 0, -(h - L.bodyH) / 2]];
  if (L.plaque) { const pw = Math.min(L.plaque.w, w); plates.push([pw * 0.96, L.plaque.h, (left ? -1 : 1) * (w - pw) / 2, h / 2 - L.plaque.h / 2]); }
  for (const [bw, bh, bx, by] of plates) {
    const g = new THREE.BoxGeometry(bw, bh, 0.08); geos.push(g);
    const b = new THREE.Mesh(g, backMat); b.position.set(bx, by, -0.06); grp.add(b);
  }
  grp.userData.dispose = () => { tex.dispose(); mat.dispose(); backMat.dispose(); geos.forEach(g => g.dispose()); };
  return grp;
}

export const freewaySignsLayer = {
  id: "freeway-signs",
  needs: ["ground"],
  label: "freeway guide signs (exits and forks)",
  async build({ stage }) {
    const index = await loadIndex();
    const group = new THREE.Group();
    group.name = "freeway-signs";
    stage.scene.add(group);
    let doc = null;
    const entry = index.freeway_signs;
    if (entry?.file) {
      try { const r = await fetch(url(`data/${entry.file}`)); if (r.ok) doc = await r.json(); } catch (e) { console.warn("freeway-signs: not found", e); }
    }
    const signs = doc?.signs ?? [];
    const built = new Map(); // sign id -> group
    const scratch = document.createElement("canvas").getContext("2d");
    const trussMat = new THREE.MeshBasicMaterial({ color: "#9aa1a6", fog: true });
    let last = null;

    // one sign: its panels laid out across the truss over their lanes, the truss, its two posts
    function make(q) {
      const [dx, dz] = q.dir, rx = -dz, rz = dx; // (the driver's right, as the network's lane offsets run)
      const heading = Math.atan2(-dx, -dz);        // (the faces look back up the road, at the drivers coming)
      const lat = l => q.lanes[Math.max(0, Math.min(q.lanes.length - 1, l))].lat;
      const items = q.panels.map(p => {
        const lats = p.lanes.map(lat);
        const span = Math.max(...lats) - Math.min(...lats) + 2.4;
        const L = layout(scratch, { ...p, span: p.arrow === "down" ? span : 0 });
        // panel centre across the road: over its lanes (lat grows to the right; the canvas's x does too)
        return { p, L, centre: (Math.max(...lats) + Math.min(...lats)) / 2, lats };
      });
      // keep the panels apart along the truss (left to right), nudging the later ones right
      items.sort((a, b) => a.centre - b.centre);
      for (let i = 1; i < items.length; i++) {
        const a = items[i - 1], b = items[i], need = (a.L.w + b.L.w) / 2 + 0.3;
        if (b.centre - a.centre < need) { const push = need - (b.centre - a.centre); a.centre -= push / 2; b.centre += push / 2; }
      }
      const grp = new THREE.Group();
      const disposers = [];
      let maxTop = 0;
      for (const it of items) {
        // (lat is to the right; looking at the face from the driver's seat its x runs to the right too)
        const arrowsAt = it.lats.map(v => v - it.centre);
        const onlyAt = (it.p.only || []).map(l => lat(l) - it.centre);
        const cv = paintPanel(it.p, it.L, arrowsAt, onlyAt);
        const mesh = panelMesh(cv, it.L, it.p.left);
        disposers.push(mesh.userData.dispose);
        mesh.position.set(q.x + rx * it.centre, q.y + CLEAR + it.L.h / 2, q.z + rz * it.centre);
        mesh.rotation.y = heading;
        mesh.userData.sign = q.id;
        grp.add(mesh);
        maxTop = Math.max(maxTop, CLEAR + it.L.h);
      }
      // the truss: two chords across the carriageway (and past the panels), two posts at its ends
      const edges = q.lanes.flatMap(l => [l.lat - l.width / 2, l.lat + l.width / 2]).concat(items.flatMap(it => [it.centre - it.L.w / 2, it.centre + it.L.w / 2]));
      const left = Math.min(...edges) - SHOULDER, right = Math.max(...edges) + SHOULDER, span = right - left, mid = (left + right) / 2;
      const chordGeo = new THREE.BoxGeometry(span, 0.22, 0.22);
      for (const yy of [CLEAR - 0.15, maxTop + 0.2]) {
        const c = new THREE.Mesh(chordGeo, trussMat);
        c.position.set(q.x + rx * mid, q.y + yy, q.z + rz * mid - 0); c.rotation.y = heading; c.translateZ(-0.25);
        grp.add(c);
      }
      const postGeo = new THREE.BoxGeometry(0.35, maxTop + 0.3, 0.35);
      for (const o of [left, right]) {
        const pst = new THREE.Mesh(postGeo, trussMat);
        pst.position.set(q.x + rx * o, q.y + (maxTop + 0.3) / 2, q.z + rz * o); pst.rotation.y = heading; pst.translateZ(-0.25);
        grp.add(pst);
      }
      disposers.push(() => { chordGeo.dispose(); postGeo.dispose(); });
      grp.userData.dispose = () => disposers.forEach(d => d());
      grp.name = `freeway-sign:${q.id}`;
      return grp;
    }

    function refresh(force = false) {
      const c = stage.camera.position;
      if (!force && last && Math.hypot(c.x - last.x, c.z - last.z) < MOVE) return;
      last = { x: c.x, z: c.z };
      for (const q of signs) {
        const d = Math.hypot(q.x - c.x, q.z - c.z);
        if (d < BUILD_R && !built.has(q.id)) { const g = make(q); built.set(q.id, g); group.add(g); }
        else if (d > DROP_R && built.has(q.id)) { const g = built.get(q.id); group.remove(g); g.userData.dispose(); built.delete(q.id); }
      }
      // (a stable drawing order, whatever order they came into reach: a replay draws the same picture)
      group.children.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    }
    refresh(true);

    const says = q => ({ id: q.id, role: q.role, kind: q.kind, corridor: q.corridor, road: q.road, route: q.route, x: q.x, z: q.z, y: q.y,
      dir: q.dir, dist_m: q.dist_m, panels: q.panels.map(p => ({ exit: p.exit, left: p.left, shields: p.shields.map(s => `${s.net} ${s.num}${s.dir ? " " + s.dir : ""}`),
        lines: p.lines, lanes: p.lanes, only: p.only, arrow: p.arrow, distance: p.distance })) });
    return {
      actions: {
        near(x, z, r = 300) { return signs.filter(q => Math.hypot(q.x - x, q.z - z) <= r).map(says); },
        list() { return signs.map(says); },
        async settle() { refresh(true); },
      },
      report: () => ({ loaded: !!doc, signs: signs.length, built: built.size }),
      update() { refresh(false); },
      dispose() {
        stage.scene.remove(group);
        for (const g of built.values()) g.userData.dispose();
        built.clear(); trussMat.dispose();
      },
    };
  },
};
