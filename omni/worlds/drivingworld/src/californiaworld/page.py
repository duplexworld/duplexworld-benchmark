# write the top-down map page (one static index.html, canvas, the map embedded) for the 127.0.0.1 viewer
"""C01 drew the map as SVG. C02's area is about 13 km end to end with several times the features, so the page draws
on a canvas: each feature's path is made once, only what is in view is drawn, and small things (lanes, markers,
names) wait until the view is close enough to show them. Hover, layers and the URL switches work as in C01.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { --bg: #e9e6de; --ink: #24262a; --muted: #6b6f76; --panel: #fbfaf7; --line: #d6d3cb; }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: var(--bg); color: var(--ink); overflow: hidden;
               font: 13px/1.35 system-ui, -apple-system, "Segoe UI", sans-serif; }
  #bar { position: fixed; top: 0; left: 0; right: 0; z-index: 2; background: var(--panel);
         border-bottom: 1px solid var(--line); padding: 7px 16px; display: flex; flex-wrap: wrap; gap: 5px 13px;
         align-items: center; }
  #bar h1 { font-size: 14px; margin: 0 8px 0 0; font-weight: 650; }
  #bar h1 small { font-weight: 450; color: var(--muted); margin-left: 6px; }
  #bar label { white-space: nowrap; cursor: pointer; user-select: none; }
  #bar label.far { color: var(--muted); }
  #bar .sw { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 3px;
             vertical-align: -1px; border: 1px solid rgba(0,0,0,.25); }
  canvas { position: fixed; inset: 0; width: 100%; height: 100%; }
  #map { cursor: grab; } #map.drag { cursor: grabbing; }
  #over { pointer-events: none; }
  #info { position: fixed; right: 16px; bottom: 40px; z-index: 2; max-width: min(380px, calc(100% - 32px));
          max-height: 55vh; overflow: auto; background: var(--panel); border: 1px solid var(--line);
          border-radius: 6px; padding: 8px 10px; font-size: 12px; display: none;
          box-shadow: 0 2px 10px rgba(0,0,0,.12); }
  #info table { border-collapse: collapse; }
  #info td { padding: 1px 6px 1px 0; vertical-align: top; overflow-wrap: anywhere; }
  #info td:first-child { color: var(--muted); white-space: nowrap; }
  #credits { position: fixed; left: 0; right: 0; bottom: 0; z-index: 2; background: var(--panel);
             border-top: 1px solid var(--line); padding: 5px 16px; font-size: 11.5px; color: var(--muted); }
  #scale { position: fixed; left: 16px; bottom: 34px; z-index: 2; font-size: 11px; color: var(--ink); }
  #hint { position: fixed; left: 16px; bottom: 62px; z-index: 2; font-size: 11px; color: var(--muted); }
  @media (max-width: 640px) { #bar { font-size: 12px; } #bar h1 { width: 100%; } }
</style>
</head>
<body>
<canvas id="map"></canvas><canvas id="over"></canvas>
<div id="bar"><h1>__TITLE__<small>San Francisco, the Bay Bridge, Oakland (C02)</small></h1><span id="layers"></span>
  <label><input type="checkbox" id="byheight"> colour by height</label></div>
<div id="info"></div>
<div id="hint"></div>
<div id="scale"></div>
<div id="credits">Map data: <b>DataSF</b> (public domain, PDDL): San Francisco's and the islands' buildings, LiDAR heights,
  streets, trees, signals, stop signs, pavement widths, parks, Assessor roll. <b>OpenStreetMap contributors</b> (ODbL):
  all of Oakland, the Bay Bridge and freeways, the bay's shores, lanes, one-way streets, building parts, colour tags,
  crossings, cable cars, street furniture. People and cars are placed from a seed. Built <span id="built"></span>.</div>
<script>
const T0 = performance.now();
const MAP = __MAP__;
const HD = MAP.header, F = MAP.features, Q = new URLSearchParams(location.search);
// [id, name, swatch, smallest metres per pixel at which it is drawn]
const LAYERS = [
  ["water", "water", "#a9cbe4", 1e9], ["island", "islands", "#ece8de", 1e9], ["park", "parks", "#b9d3a0", 1e9],
  ["pavement", "pavements", "#d9d6ce", 6], ["road", "roads", "#8d9096", 1e9], ["crossing", "crossings", "#ffffff", 1.6],
  ["roadway", "freeways, ramps, lower decks", "#6a6f77", 1e9], ["lane", "lanes", "#f4f1e8", .7],
  ["arrow", "one-way arrows", "#1f5fbf", .9], ["upper", "upper decks", "#858a92", 1e9],
  ["rail", "cable cars, rail", "#7a3e9d", 1e9], ["centreline", "street centre lines", "#3d4046", 1e9],
  ["footprint", "buildings", "#c8b89c", 1e9], ["part", "building parts", "#9aa7b4", 3],
  ["tree", "trees", "#4f8a3a", 1.4], ["furniture", "street furniture", "#8a6d3b", .9],
  ["signal", "signals", "#0f9d58", 3], ["stop_sign", "stop signs", "#c62828", 2],
  ["person", "people", "#d2452b", 1.2], ["car", "cars", "#1f5fbf", 2.5],
  ["label", "names", "#1d1f22", 1e9], ["outline", "the three parts", "#33363b", 1e9],
];
const LID = Object.fromEntries(LAYERS.map((l, i) => [l[0], i]));
function layerOf(p) {
  switch (p.kind) {
    case "water": return "water";
    case "area": return p.area === "island" ? "island" : p.area === "toll_plaza" ? "road" : p.area;
    case "street": return "centreline";
    case "roadway": return p.deck === "upper" ? "upper" : "roadway";
    case "lane": return p.deck === "upper" ? "upper" : "lane";
    case "marker": return p.marker;
    default: return p.kind;
  }
}
const off = new Set((Q.get("off") || "").split(",").filter(Boolean));
const stageN = HD.stage ? HD.stage.n : 5;
if (stageN > 1 && !Q.get("off")) off.add("centreline");

// ---- features: one record each, with its layer, box and (made on first draw) path ----
const R = [];
const byLayer = LAYERS.map(() => []);
function boxOf(c, b) { if (typeof c[0] === "number") { b[0] = Math.min(b[0], c[0]); b[1] = Math.min(b[1], c[1]);
  b[2] = Math.max(b[2], c[0]); b[3] = Math.max(b[3], c[1]); } else for (const x of c) boxOf(x, b); return b; }
F.forEach((f, i) => {
  const p = f.properties, L = layerOf(p);
  if (!(L in LID)) return;
  const r = { i, p, g: f.geometry, L, b: boxOf(f.geometry.coordinates, [1e9, 1e9, -1e9, -1e9]), path: null };
  R.push(r); byLayer[LID[L]].push(r);
});
// lower layers first among freeways, and an upper deck's road before its lanes
byLayer[LID.roadway].sort((a, b) => (a.p.layer || 0) - (b.p.layer || 0));
byLayer[LID.upper].sort((a, b) => (a.p.kind === "lane") - (b.p.kind === "lane"));
const present = new Set(R.map(r => r.L));
if (R.some(r => r.p.kind === "lane" && r.p.one_way)) present.add("arrow");
if (R.some(r => r.p.kind === "street" || (r.p.kind === "area" && r.p.name))) present.add("label");
present.add("outline");

function pathOf(r) {
  if (r.path) return r.path;
  const P = new Path2D(), g = r.g;
  const ring = c => { P.moveTo(c[0][0], c[0][1]); for (let k = 1; k < c.length; k++) P.lineTo(c[k][0], c[k][1]); P.closePath(); };
  if (g.type === "Polygon") g.coordinates.forEach(ring);
  else if (g.type === "MultiPolygon") g.coordinates.forEach(poly => poly.forEach(ring));
  else if (g.type === "LineString") { const c = g.coordinates; P.moveTo(c[0][0], c[0][1]);
    for (let k = 1; k < c.length; k++) P.lineTo(c[k][0], c[k][1]); }
  return (r.path = P);
}

// one-way arrows along one-way lanes
const arrows = [];
for (const r of byLayer[LID.lane].concat(byLayer[LID.upper])) {
  if (r.p.kind !== "lane" || !r.p.one_way) continue;
  const c = r.g.coordinates; let L = 0; const seg = [];
  for (let k = 0; k < c.length - 1; k++) { const d = Math.hypot(c[k + 1][0] - c[k][0], c[k + 1][1] - c[k][1]); seg.push(d); L += d; }
  const n = Math.max(1, Math.floor(L / 45));
  for (let a = 1; a <= n; a++) {
    let s = L * a / (n + 1), k = 0; while (k < seg.length - 1 && s > seg[k]) { s -= seg[k]; k++; }
    const t = seg[k] ? s / seg[k] : 0;
    arrows.push([c[k][0] + t * (c[k + 1][0] - c[k][0]), c[k][1] + t * (c[k + 1][1] - c[k][1]),
                 Math.atan2(c[k + 1][1] - c[k][1], c[k + 1][0] - c[k][0]), r]);
  }
}
// street names: one per street segment long enough to hold it, kept upright
const labels = [];
for (const r of byLayer[LID.centreline]) {
  const p = r.p; if (!p.name || p.length_m < 70 || p.layer === "STREETS_PEDESTRI") continue;
  const c = r.g.coordinates, a = c[0], b = c[c.length - 1];
  let ang = Math.atan2(b[1] - a[1], b[0] - a[0]); if (ang > Math.PI / 2) ang -= Math.PI; if (ang < -Math.PI / 2) ang += Math.PI;
  labels.push([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, ang, p.name.replace(/^0(\d)/, "$1"), p.length_m]);
}
// big names: the parts, the islands, the waters
const places = [];
for (const pt of HD.patch.parts) { const c = pt.ring_xz; let x = 0, z = 0; c.slice(0, -1).forEach(q => { x += q[0]; z += q[1]; });
  places.push([x / (c.length - 1), z / (c.length - 1), pt.city === pt.name ? pt.city : pt.name.split(",")[0], 15, "#33363b"]); }
for (const r of R) if ((r.L === "island" || r.L === "water") && r.p.name && r.b[2] - r.b[0] > 300 &&
                     !(r.p.water === "bay" && !(r.p.area_m2 > 1e6 && r.p.label_xz))) {
  const c = r.p.label_xz || [(r.b[0] + r.b[2]) / 2, (r.b[1] + r.b[3]) / 2];
  places.push([c[0], c[1], r.p.name, 13, r.L === "water" ? "#3c6f99" : "#4b4f55"]); }

// ---- the view ----
const cv = document.getElementById("map"), ov = document.getElementById("over");
const cx = cv.getContext("2d"), ox = ov.getContext("2d");
let W = 0, H = 0, dpr = 1;
const AB = boxOf(HD.patch.parts.map(p => p.ring_xz), [1e9, 1e9, -1e9, -1e9]);
let vx = AB[0] - 200, vz = AB[1] - 400, vw = AB[2] - AB[0] + 400, vh = AB[3] - AB[1] + 600;
if (Q.get("view")) [vx, vz, vw, vh] = Q.get("view").split(",").map(Number);
let k = 1, tx = 0, tz = 0;  // screen = (plan - (tx, tz)) * k, in CSS pixels
function fit() { k = Math.min(W / vw, H / vh); tx = vx + vw / 2 - W / 2 / k; tz = vz + vh / 2 - H / 2 / k; }
function resize() { dpr = window.devicePixelRatio || 1; W = innerWidth; H = innerHeight;
  for (const c of [cv, ov]) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); } }
const byh = document.getElementById("byheight");
function heightColour(h) { const t = Math.max(0, Math.min(1, Math.sqrt(h / 150)));
  const a = [244, 236, 214], b = [40, 70, 140]; return "rgb(" + a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",") + ")"; }
const vis = id => present.has(id) && !off.has(id);
const mpp = () => 1 / k;

function draw() {
  const t0 = performance.now();
  cx.setTransform(1, 0, 0, 1, 0, 0); cx.fillStyle = "#e9e6de"; cx.fillRect(0, 0, cv.width, cv.height);
  cx.setTransform(k * dpr, 0, 0, k * dpr, -tx * k * dpr, -tz * k * dpr);
  const x0 = tx, z0 = tz, x1 = tx + W / k, z1 = tz + H / k, m = mpp(), px = m;
  const inView = b => b[2] >= x0 && b[0] <= x1 && b[3] >= z0 && b[1] <= z1;
  const hidden = [];
  for (const [id, name, sw, lod] of LAYERS) {
    if (!vis(id)) continue;
    if (m > lod) { hidden.push(name); continue; }
    if (id === "arrow") { cx.fillStyle = "#1f5fbf";
      for (const [x, z, a] of arrows) { if (x < x0 || x > x1 || z < z0 || z > z1) continue;
        cx.save(); cx.translate(x, z); cx.rotate(a); cx.beginPath(); cx.moveTo(3, 0); cx.lineTo(-2, -1.6); cx.lineTo(-1, 0);
        cx.lineTo(-2, 1.6); cx.closePath(); cx.fill(); cx.restore(); } continue; }
    if (id === "label") { drawLabels(m, x0, z0, x1, z1); continue; }
    if (id === "outline") { cx.setLineDash([8 * px, 6 * px]); cx.lineWidth = 1.6 * px; cx.strokeStyle = "rgba(51,54,59,.55)";
      for (const pt of HD.patch.parts) { const c = pt.ring_xz; cx.beginPath(); cx.moveTo(c[0][0], c[0][1]);
        for (const q of c) cx.lineTo(q[0], q[1]); cx.stroke(); } cx.setLineDash([]); continue; }
    for (const r of byLayer[LID[id]]) { if (inView(r.b)) drawOne(r, m); }
  }
  document.getElementById("hint").textContent = hidden.length ? "zoom in for: " + hidden.join(", ") : "";
  scaleBar();
  return performance.now() - t0;
}

function drawOne(r, m) {
  const p = r.p, g = r.g, px = m;
  switch (r.L) {
    case "water": cx.fillStyle = "#a9cbe4"; cx.fill(pathOf(r), "evenodd"); return;
    case "island": cx.fillStyle = "#ece8de"; cx.fill(pathOf(r), "evenodd"); cx.strokeStyle = "#86a7c2"; cx.lineWidth = px;
      cx.stroke(pathOf(r)); return;
    case "park": cx.fillStyle = "#b9d3a0"; cx.fill(pathOf(r), "evenodd"); return;
    case "pavement": cx.fillStyle = "#d9d6ce"; cx.fill(pathOf(r)); return;
    case "road": cx.fillStyle = p.area === "toll_plaza" ? "#6d7f95" : (p.cars === false ? "#b58f87" : "#8d9096");
      cx.fill(pathOf(r)); return;
    case "crossing": cx.fillStyle = "#ffffff"; cx.fill(pathOf(r)); cx.strokeStyle = "#6d6f73"; cx.lineWidth = .4;
      cx.setLineDash([1, 1]); cx.stroke(pathOf(r)); cx.setLineDash([]); return;
    case "roadway": case "upper":
      if (p.kind === "lane") return drawLane(r, m);
      cx.lineCap = "butt"; cx.lineJoin = "round";
      cx.strokeStyle = p.tunnel ? "rgba(70,74,80,.45)" : (p.deck === "lower" ? "#5d6168" : (p.deck === "upper" ? "#858a92" : "#6f747c"));
      cx.lineWidth = Math.max(p.width_m || 8, 2 * px); if (p.tunnel) cx.setLineDash([6, 4]);
      cx.stroke(pathOf(r)); cx.setLineDash([]);
      if (p.bridge && !p.tunnel) { cx.strokeStyle = "rgba(30,32,36,.55)"; cx.lineWidth = Math.max(.5, .8 * px);
        cx.stroke(pathOf(r)); }
      return;
    case "lane": return drawLane(r, m);
    case "rail": cx.strokeStyle = p.underground ? "rgba(122,62,157,.45)" : "rgba(122,62,157,.9)";
      cx.lineWidth = Math.max(p.cable_car ? .9 : .6, px); if (p.underground) cx.setLineDash([4, 3]);
      cx.stroke(pathOf(r)); cx.setLineDash([]); return;
    case "centreline": cx.strokeStyle = p.cars === false ? "#9b6f66" : "#3d4046";
      cx.lineWidth = Math.max(1.2 * px, stageN > 1 ? .4 : 1.6); if (p.tunnel) cx.setLineDash([6, 4]);
      cx.stroke(pathOf(r)); cx.setLineDash([]); return;
    case "footprint": case "part":
      cx.fillStyle = byh.checked ? heightColour(p.height_m) : p.colour; cx.globalAlpha = r.L === "part" ? .55 : 1;
      cx.fill(pathOf(r), "evenodd"); cx.globalAlpha = 1;
      if (m < 2) { cx.strokeStyle = r.L === "part" ? "#3f4a57" : "#6f675a"; cx.lineWidth = Math.max(.3, .5 * px); cx.stroke(pathOf(r)); }
      return;
  }
  const [x, z] = g.coordinates;
  switch (r.L) {
    case "tree": cx.fillStyle = "rgba(79,138,58,.75)"; dot(x, z, Math.max(2.2, 1.5 * px)); return;
    case "furniture": cx.fillStyle = "#8a6d3b"; cx.fillRect(x - .6, z - .6, 1.2, 1.2); return;
    case "person": cx.fillStyle = "#d2452b"; dot(x, z, Math.max(.8, 1.5 * px)); return;
    case "car": cx.fillStyle = "#1f5fbf"; cx.save(); cx.translate(x, z); cx.rotate((p.heading_deg || 0) * Math.PI / 180);
      const s = Math.max(1, 1.2 * px / 1); cx.fillRect(-1 * s, -2.3 * s, 2 * s, 4.6 * s); cx.restore(); return;
    case "signal": cx.fillStyle = "#0f9d58"; dot(x, z, Math.max(2.4, 3 * px)); cx.strokeStyle = "#fff";
      cx.lineWidth = Math.max(.6, px); cx.stroke(); return;
    case "stop_sign": { const rr = Math.max(1.8, 2.5 * px); cx.beginPath();
      for (let q = 0; q < 8; q++) { const a = Math.PI / 8 + q * Math.PI / 4; cx.lineTo(x + rr * Math.cos(a), z + rr * Math.sin(a)); }
      cx.closePath(); cx.fillStyle = "#c62828"; cx.fill(); cx.strokeStyle = "#fff"; cx.lineWidth = Math.max(.4, .6 * px); cx.stroke(); return; }
  }
}
function dot(x, z, r) { cx.beginPath(); cx.arc(x, z, r, 0, 2 * Math.PI); cx.fill(); }
function drawLane(r, m) { const p = r.p; if (m > .7) return;
  cx.strokeStyle = p.tunnel ? "#5c6066" : "#f4f1e8"; cx.lineWidth = Math.max(.25, .8 * m); cx.setLineDash(p.tunnel ? [2, 2] : [3, 3]);
  cx.stroke(pathOf(r)); cx.setLineDash([]); }
function drawLabels(m, x0, z0, x1, z1) {
  cx.textAlign = "center"; cx.textBaseline = "middle"; cx.lineJoin = "round";
  if (m < 2.5) { const taken = new Set();  // one name per 90 px cell of the screen, at 11 px, where it fits
    cx.fillStyle = "#1d1f22"; cx.strokeStyle = "#f4f2ec";
    for (const [x, z, a, t, L] of labels) { if (x < x0 || x > x1 || z < z0 || z > z1) continue;
      if (L / m < t.length * 6.5) continue;
      const cell = Math.floor((x - x0) / m / 90) + "," + Math.floor((z - z0) / m / 90);
      if (taken.has(cell)) continue; taken.add(cell);
      cx.save(); cx.translate(x, z); cx.rotate(a); cx.scale(m, m); cx.font = "600 11px system-ui, sans-serif";
      cx.lineWidth = 3; cx.strokeText(t, 0, 0); cx.fillText(t, 0, 0); cx.restore(); } }
  for (const [x, z, t, size, col] of places) { if (x < x0 - 3000 || x > x1 + 3000 || z < z0 - 3000 || z > z1 + 3000) continue;
    cx.save(); cx.translate(x, z); cx.scale(m, m); cx.font = "650 " + size + "px system-ui, sans-serif"; cx.fillStyle = col;
    cx.strokeStyle = "rgba(255,255,255,.85)"; cx.lineWidth = 3; cx.strokeText(t, 0, 0); cx.fillText(t, 0, 0); cx.restore(); }
}
function scaleBar() { const m = mpp(), ch = document.getElementById("credits").offsetHeight;
  document.getElementById("scale").style.bottom = (ch + 8) + "px"; document.getElementById("hint").style.bottom = (ch + 36) + "px"; const nice = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find(v => v / m > 70) || 5000;
  document.getElementById("scale").innerHTML = '<div style="width:' + (nice / m) + 'px;border:2px solid #24262a;border-top:0;height:6px"></div>' +
    (nice >= 1000 ? nice / 1000 + " km" : nice + " m") + ", north up"; }

let pending = false;
function redraw() { if (pending) return; pending = true; requestAnimationFrame(() => { pending = false; draw(); drawHover(); }); }

// layer switches, also ?off=id,id
const box = document.getElementById("layers");
for (const [id, name, sw] of LAYERS) { if (!present.has(id)) continue;
  const lab = document.createElement("label");
  lab.innerHTML = '<input type="checkbox" data-l="' + id + '"' + (off.has(id) ? "" : " checked") + '> <span class="sw" style="background:' + sw + '"></span>' + name;
  box.appendChild(lab); }
box.addEventListener("change", e => { const id = e.target.dataset.l; if (!id) return; e.target.checked ? off.delete(id) : off.add(id); redraw(); });
byh.addEventListener("change", redraw);
if (Q.get("byheight")) byh.checked = true;
document.getElementById("built").textContent = HD.built_at;

// pan with drag, zoom with the wheel
cv.addEventListener("wheel", e => { e.preventDefault(); const f = Math.exp(-e.deltaY * .0015);
  const mx = tx + e.clientX / k, mz = tz + e.clientY / k; k *= f; tx = mx - e.clientX / k; tz = mz - e.clientY / k; redraw(); }, { passive: false });
let drag = null;
cv.addEventListener("pointerdown", e => { drag = [e.clientX, e.clientY, tx, tz]; cv.classList.add("drag"); });
addEventListener("pointerup", () => { drag = null; cv.classList.remove("drag"); });
addEventListener("pointermove", e => { if (drag) { tx = drag[2] - (e.clientX - drag[0]) / k; tz = drag[3] - (e.clientY - drag[1]) / k; redraw(); }
  else if (!pinned) hoverAt(e.clientX, e.clientY); });
addEventListener("resize", () => { resize(); redraw(); });

// hover: a grid of 60 m cells over the features' boxes; the topmost visible feature under the pointer wins
const CELL = 60, grid = new Map(), big = [];
for (const r of R) { const b = r.b;
  if ((b[2] - b[0]) * (b[3] - b[1]) > 4e6) { big.push(r); continue; }
  for (let i = Math.floor(b[0] / CELL); i <= Math.floor(b[2] / CELL); i++)
    for (let j = Math.floor(b[1] / CELL); j <= Math.floor(b[3] / CELL); j++) { const key = i * 100003 + j;
      let a = grid.get(key); if (!a) grid.set(key, a = []); a.push(r); } }
function inRing(x, z, c) { let s = false; for (let a = 0, b = c.length - 1; a < c.length; b = a++)
  if ((c[a][1] > z) !== (c[b][1] > z) && x < (c[b][0] - c[a][0]) * (z - c[a][1]) / (c[b][1] - c[a][1]) + c[a][0]) s = !s; return s; }
function dSeg(x, z, a, b) { const dx = b[0] - a[0], dz = b[1] - a[1], L = dx * dx + dz * dz;
  const t = L ? Math.max(0, Math.min(1, ((x - a[0]) * dx + (z - a[1]) * dz) / L)) : 0; return Math.hypot(x - a[0] - t * dx, z - a[1] - t * dz); }
function hits(r, x, z, m) { const g = r.g, p = r.p;
  if (g.type === "Point") return Math.hypot(x - g.coordinates[0], z - g.coordinates[1]) < Math.max(2.5, 5 * m);
  if (g.type === "LineString") { const c = g.coordinates, w = Math.max((p.width_m || 0) / 2, 4 * m);
    for (let q = 0; q < c.length - 1; q++) if (dSeg(x, z, c[q], c[q + 1]) < w) return true; return false; }
  const polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
  return polys.some(poly => poly.reduce((s, ring) => s !== inRing(x, z, ring), false)); }
let hov = null, pinned = !!Q.get("hover");  // a ?hover= feature stays shown until the first click
cv.addEventListener("pointerdown", () => { pinned = false; });
function hoverAt(sx, sy) { const x = tx + sx / k, z = tz + sy / k, m = mpp();
  const cand = (grid.get(Math.floor(x / CELL) * 100003 + Math.floor(z / CELL)) || []).concat(big);
  let best = null, bl = -1;
  for (const r of cand) { const li = LID[r.L]; if (li <= bl || !vis(r.L) || m > LAYERS[li][3] || r.p.water === "bay") continue;
    if (r.b[0] - 6 * m > x || r.b[2] + 6 * m < x || r.b[1] - 6 * m > z || r.b[3] + 6 * m < z) continue;
    if (hits(r, x, z, m)) { best = r; bl = li; } }
  show(best); }
const info = document.getElementById("info");
function show(r) { hov = r; drawHover(); if (!r) { info.style.display = "none"; return; }
  const rows = Object.entries(r.p).filter(([kk, v]) => v !== null && v !== "" && typeof v !== "object" || Array.isArray(v));
  info.innerHTML = "<table>" + rows.map(([kk, v]) => "<tr><td>" + kk + "</td><td>" + String(Array.isArray(v) ? v.join(", ") : v)
    .replace(/[<>&]/g, c => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c])) + "</td></tr>").join("") + "</table>";
  info.style.display = "block"; }
function drawHover() { ox.setTransform(1, 0, 0, 1, 0, 0); ox.clearRect(0, 0, ov.width, ov.height); if (!hov) return;
  ox.setTransform(k * dpr, 0, 0, k * dpr, -tx * k * dpr, -tz * k * dpr); ox.strokeStyle = "#ff6a00"; ox.lineWidth = 2 / k;
  if (hov.g.type === "Point") { ox.beginPath(); ox.arc(hov.g.coordinates[0], hov.g.coordinates[1], 6 / k, 0, 7); ox.stroke(); }
  else ox.stroke(pathOf(hov)); }
cv.addEventListener("pointerleave", () => show(null));

resize(); fit();
const drawMs = draw();
// ?hover=<id>: show one feature's details, as a hover would (for review screenshots)
const hv = Q.get("hover");
if (hv) { const r = R.find(r => String(r.p.id) === hv || String(r.p.cnn) === hv || r.p.osm_id === hv || r.p.name === hv); if (r) show(r); }
window.__map = { ready: true, counts: HD.counts, stage: HD.stage, features: R.length,
                 setup_ms: Math.round(performance.now() - T0 - drawMs), draw_ms: Math.round(drawMs) };
// time from the request to the first full drawing, for the review notes (read with a headless browser)
document.documentElement.dataset.readyMs = Math.round(performance.now());
document.documentElement.dataset.drawMs = Math.round(drawMs);
</script>
</body>
</html>
"""


def title(m: dict) -> str:
    st = m["header"].get("stage")
    if not st:
        return "California World 2D map"
    return f"California World 2D map, stage {st['n']} of {st['of']}: {st['name']}"


def render(m: dict) -> str:
    data = json.dumps(m, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("__TITLE__", html.escape(title(m))).replace("__MAP__", data)


def write_page(m: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "index.html"
    p.write_text(render(m), encoding="utf-8")
    return p
