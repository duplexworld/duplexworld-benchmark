# C03, the tiled map page (one static index.html that loads tiles/ as you pan and zoom), canvas
"""C02's page held the whole map in one file. C03's Bay Area is about 60 by 70 km with over a million buildings, so
the page loads square tiles (tools/citymap tiles: plan metres, levels 2 to 8, 32 km to 512 m) for what is in
view: freeways and big roads when zoomed out, every street as you zoom in, buildings, lanes and street things up
close. Each tile is drawn once into its own bitmap and redrawn only when the zoom has changed enough; past the
last level the tiles' vectors are drawn directly. C02's drawing is kept as it was, so downtown San Francisco and
Oakland look the same up close. Hover, layers and the URL switches work as in C01 and C02.
"""
from __future__ import annotations

import html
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
         align-items: center; max-height: 40vh; overflow: auto; }
  #bar h1 { font-size: 14px; margin: 0 8px 0 0; font-weight: 650; }
  #bar h1 small { font-weight: 450; color: var(--muted); margin-left: 6px; }
  #bar label { white-space: nowrap; cursor: pointer; user-select: none; }
  #bar .sw { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 3px;
             vertical-align: -1px; border: 1px solid rgba(0,0,0,.25); }
  canvas { position: fixed; inset: 0; width: 100%; height: 100%; }
  #map { cursor: grab; } #map.drag { cursor: grabbing; }
  #over { pointer-events: none; }
  #info { position: fixed; right: 16px; bottom: 40px; z-index: 2; max-width: min(400px, calc(100% - 32px));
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
  #legend { position: fixed; right: 16px; top: 120px; z-index: 2; font-size: 11px; background: var(--panel);
            border: 1px solid var(--line); border-radius: 6px; padding: 6px 8px; display: none; }
  #legend .ramp { width: 160px; height: 10px; border-radius: 2px; margin: 3px 0; }
  @media (max-width: 640px) { #bar { font-size: 12px; } #bar h1 { width: 100%; } }
</style>
</head>
<body>
<canvas id="map"></canvas><canvas id="over"></canvas>
<div id="bar"><h1>__TITLE__<small>San Francisco, the Peninsula, the South Bay, the East Bay, Oakland (C03)</small></h1>
  <span id="layers"></span>
  <label><input type="checkbox" id="byheight"> colour buildings by height</label>
  <label><input type="checkbox" id="byground"> colour by ground height</label></div>
<div id="info"></div>
<div id="legend"><b>ground height</b><div class="ramp"></div><span id="legend-lo"></span><span id="legend-hi" style="float:right"></span></div>
<div id="hint"></div>
<div id="scale"></div>
<div id="credits">Map data: <b>OpenStreetMap contributors</b> (ODbL, Geofabrik extract of __OSMDATE__): roads, lanes,
  freeways, interchanges, bridges, buildings, water, parks, signals and stop signs outside San Francisco.
  <b>DataSF</b> (public domain, PDDL): San Francisco's buildings and LiDAR heights, streets, trees, signals, stop signs,
  pavement widths, parks, Assessor roll. <b>U.S. Geological Survey</b> 3DEP (public domain): ground heights.
  People and cars are placed from a seed. Built <span id="built"></span>.</div>
<script>
"use strict";
const T0 = performance.now();
const Q = new URLSearchParams(location.search);
// [id, name, swatch, smallest metres per pixel at which it is drawn]
const LAYERS = [
  ["openspace", "open space", "#c9dbb0", 1e9],
  ["water", "water", "#a9cbe4", 1e9], ["island", "islands", "#ece8de", 1e9], ["park", "parks", "#b9d3a0", 1e9],
  ["pavement", "pavements", "#d9d6ce", 6], ["road", "roads", "#8d9096", 1e9], ["crossing", "crossings", "#ffffff", 1.6],
  ["roadway", "freeways, ramps, lower decks", "#6a6f77", 1e9], ["lane", "lanes", "#f4f1e8", .7],
  ["arrow", "one-way arrows", "#1f5fbf", .9], ["upper", "upper decks", "#858a92", 1e9],
  ["rail", "rail", "#7a3e9d", 1e9], ["centreline", "street centre lines", "#3d4046", 1e9],
  ["footprint", "buildings", "#c8b89c", 1e9], ["part", "building parts", "#9aa7b4", 3],
  ["tree", "trees", "#4f8a3a", 1.4], ["furniture", "street furniture", "#8a6d3b", .9],
  ["signal", "signals", "#0f9d58", 3], ["stop_sign", "stop signs", "#c62828", 2],
  ["give_way", "yield signs", "#e0a800", 1.5],
  ["person", "people", "#d2452b", 1.2], ["car", "cars", "#1f5fbf", 2.5],
  ["exit", "freeway exits", "#2a6f3f", 4], ["toll_booth", "toll booths", "#6d7f95", 6],
  ["interchange", "interchanges", "#b5652a", 20],
  ["label", "names", "#1d1f22", 1e9], ["outline", "the area's outline", "#33363b", 1e9],
];
const LID = Object.fromEntries(LAYERS.map((l, i) => [l[0], i]));
const CLOSE = 6;  // metres per pixel below which roads take C02's colours and widths
const AREA_M = 4; // below this C02's streets are drawn as their road areas (level 7 and up has them)
function layersOf(p) {
  switch (p.kind) {
    case "water": return ["water"];
    case "area": return [p.area === "island" ? "island" : p.area === "toll_plaza" ? "road" :
                         (p.area === "park" && p.park_type === "nature_reserve") ? "openspace" : p.area];
    case "street": return p.c02 ? ["road", "centreline"] : ["pavement", "road", "centreline"];
    case "roadway": return [p.deck === "upper" ? "upper" : "roadway"];
    case "lane": return [p.deck === "upper" ? "upper" : "lane"];
    case "marker": return [p.marker];
    case "place": return [];
    default: return [p.kind];
  }
}
const off = new Set((Q.get("off") || "").split(",").filter(Boolean));
if (!Q.get("off")) off.add("centreline");
const byh = document.getElementById("byheight"), byg = document.getElementById("byground");
if (Q.get("byheight")) byh.checked = true;
if (Q.get("ground")) byg.checked = true;

const ROADRANK = { service: 1, living_street: 1, pedestrian: 1, busway: 1, residential: 2, unclassified: 2, road: 2,
  tertiary_link: 3, tertiary: 3, secondary_link: 4, secondary: 4, primary_link: 5, primary: 5 };
const MINPX = { primary: 1.9, primary_link: 1.2, secondary: 1.6, secondary_link: 1.1, tertiary: 1.3, tertiary_link: 1,
  residential: 1, unclassified: 1, road: 1, living_street: .8, service: .7, pedestrian: .7, busway: .7 };

let IDX = null, HD = null, size0 = 131072, gx0 = 0, gz0 = 0, LEVELS = [], LMAX = 8, LMIN = 2, HAVE = {};
const cv = document.getElementById("map"), ov = document.getElementById("over");
const cx = cv.getContext("2d"), ox = ov.getContext("2d");
let W = 0, H = 0, dpr = 1, k = 1, tx = 0, tz = 0;  // screen = (plan - (tx, tz)) * k, CSS pixels
const mpp = () => 1 / k;
let present = new Set(["outline", "label"]);
const vis = id => present.has(id) && !off.has(id);
let styleV = 0;  // bumped when a switch changes how tiles look
let groundLo = 0, groundHi = 300;

// ---- tiles: fetched, unzipped, read into records by layer ----
const cache = new Map();  // "L/i_j" -> tile
let inflight = 0;
const want = [];
async function gunzip(buf) {
  const u = new Uint8Array(buf);
  if (u[0] === 0x1f && u[1] === 0x8b && typeof DecompressionStream !== "undefined")
    return await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
  return new TextDecoder().decode(u);
}
function tileKey(L, i, j) { return L + "/" + i + "_" + j; }
function tileRect(L, i, j) { const s = size0 / 2 ** L; return [gx0 + i * s, gz0 + j * s, gx0 + (i + 1) * s, gz0 + (j + 1) * s]; }
function request(L, i, j, pri) {
  const key = tileKey(L, i, j);
  let t = cache.get(key);
  if (t) { t.used = performance.now(); return t; }
  t = { key, L, i, j, rect: tileRect(L, i, j), state: "want", pri, used: performance.now(), byLayer: null };
  cache.set(key, t); want.push(t); pump(); return t;
}
function pump() {
  want.sort((a, b) => a.pri - b.pri);
  while (inflight < 6 && want.length) {
    const t = want.shift(); if (t.state !== "want") continue;
    t.state = "loading"; inflight++;
    fetch("tiles/" + t.L + "/" + t.i + "_" + t.j + ".json.gz").then(r => r.arrayBuffer()).then(gunzip)
      .then(txt => { readTile(t, JSON.parse(txt)); t.state = "ready"; })
      .catch(e => { console.warn(t.key, e);  // asked again a little later, three times, then left out
        t.tries = (t.tries || 0) + 1;
        if (t.tries < 4) { t.state = "wait"; setTimeout(() => { t.state = "want"; want.push(t); pump(); }, 500 * 2 ** t.tries); }
        else t.state = "failed"; })
      .finally(() => { inflight--; pump(); redraw(); });
  }
}
function boxOf(c, b) { if (typeof c[0] === "number") { if (c[0] < b[0]) b[0] = c[0]; if (c[1] < b[1]) b[1] = c[1];
  if (c[0] > b[2]) b[2] = c[0]; if (c[1] > b[3]) b[3] = c[1]; } else for (const x of c) boxOf(x, b); return b; }
const GT = { 1: "Point", 2: "LineString", 3: "Polygon", 4: "MultiPolygon", 5: "MultiLineString" };
function readTile(t, data) {
  const by = LAYERS.map(() => []);
  t.labels = []; t.refs = []; t.places = []; t.waters = []; t.arrows = []; t.all = [];
  for (const [ty, c, p] of data.f) {
    const g = { type: GT[ty], coordinates: c };
    if (p.kind === "place") { if (p.name) t.places.push([c[0], c[1], p.name, p.place, +p.population || 0]); }
    if (p.kind === "water" && p.label_xz && p.name) t.waters.push([p.label_xz[0], p.label_xz[1], p.name, p.area_m2 || 0]);
    for (const L of layersOf(p)) {
      if (!(L in LID)) continue;
      const r = { p, g, L, b: boxOf(c, [1e18, 1e18, -1e18, -1e18]), path: null };
      by[LID[L]].push(r); if (L !== "pavement" && L !== "centreline") t.all.push(r);
      present.add(L);
    }
    if ((p.kind === "street" || p.kind === "roadway") && ty === 2) labelOf(t, p, c);
  }
  // freeways: lower layers first; streets: small ones first; an upper deck's road before its lanes
  by[LID.roadway].sort((a, b) => (a.p.layer || 0) - (b.p.layer || 0) || (a.p.road === "ramp") - (b.p.road === "ramp"));
  for (const id of ["road", "pavement"]) by[LID[id]].sort((a, b) => (ROADRANK[a.p.osm_highway] || 2) - (ROADRANK[b.p.osm_highway] || 2));
  by[LID.upper].sort((a, b) => (a.p.kind === "lane") - (b.p.kind === "lane"));
  // a building drawn inside another (a tower within its civic centre's outline) goes on top: bigger ones first
  by[LID.footprint].sort((a, b) => (b.p.area_m2 || 0) - (a.p.area_m2 || 0));
  // the region's roads carry their lanes as counts: lane lines are made here (C02's carry their own)
  if (t.L === LMAX) for (const id of ["road", "roadway", "upper"]) for (const r of by[LID[id]]) {
    const p = r.p; if (p.c02 || p.kind === "lane" || r.g.type !== "LineString" || !p.lanes) continue;
    for (const ln of laneLines(p, r.g.coordinates)) { const L = p.deck === "upper" ? "upper" : "lane";
      const lr = { p: ln.p, g: { type: "LineString", coordinates: ln.c }, L, b: boxOf(ln.c, [1e18, 1e18, -1e18, -1e18]), path: null, parent: r };
      by[LID[L]].push(lr); present.add("lane"); }
  }
  for (const r of by[LID.lane].concat(by[LID.upper])) if (r.p.kind === "lane" && r.p.one_way) arrowsOf(t, r);
  if (t.arrows.length) present.add("arrow");
  t.byLayer = by; t.bmp = null; buildButtons();
}
function normals(c) {
  const segs = []; for (let i = 0; i < c.length - 1; i++) { const dx = c[i + 1][0] - c[i][0], dz = c[i + 1][1] - c[i][1];
    const n = Math.hypot(dx, dz) || 1; segs.push([-dz / n, dx / n]); }
  return c.map((_, i) => { if (i === 0) return segs[0]; if (i === c.length - 1) return segs[segs.length - 1];
    let nx = segs[i - 1][0] + segs[i][0], nz = segs[i - 1][1] + segs[i][1]; const n = Math.hypot(nx, nz) || 1;
    const ch = Math.max(.5, (nx * segs[i][0] + nz * segs[i][1]) / n); return [nx / n / ch, nz / n / ch]; });
}
function offsetLine(c, d) { const n = normals(c); return c.map((q, i) => [q[0] + n[i][0] * d, q[1] + n[i][1] * d]); }
// the lanes of a road as C02's build makes them: one-way, centred on the line in the direction of travel;
// two-way, forward lanes right of the drawn line and backward lanes right of it reversed
function laneLines(p, c) {
  const w = p.lane_width_m || (p.kind === "roadway" ? 3.6 : 3.2), out = [], fl = p.lanes_forward || 0, bl = p.lanes_backward || 0;
  const base = { kind: "lane", street: p.name || p.ref, osm_id: p.osm_id, one_way: p.one_way, cars: p.cars, tunnel: p.tunnel,
                 deck: p.deck, heading: p.heading, city: p.city, from: "the road's lane count (drawn by the page)" };
  if (p.one_way) { const n = fl || bl, b = fl ? c : c.slice().reverse();
    for (let i = 0; i < n; i++) out.push({ c: offsetLine(b, (i - (n - 1) / 2) * w), p: { ...base, index: i, direction: fl ? "forward" : "backward" } }); }
  else { for (let i = 0; i < fl; i++) out.push({ c: offsetLine(c, (i + .5) * w), p: { ...base, index: i, direction: "forward" } });
    const rv = c.slice().reverse(); for (let i = 0; i < bl; i++) out.push({ c: offsetLine(rv, (i + .5) * w), p: { ...base, index: fl + i, direction: "backward" } }); }
  return out;
}
function arrowsOf(t, r) {
  const c = r.g.coordinates; let L = 0; const seg = [];
  for (let q = 0; q < c.length - 1; q++) { const d = Math.hypot(c[q + 1][0] - c[q][0], c[q + 1][1] - c[q][1]); seg.push(d); L += d; }
  const n = Math.max(1, Math.floor(L / 45));
  for (let a = 1; a <= n; a++) { let s = L * a / (n + 1), q = 0; while (q < seg.length - 1 && s > seg[q]) { s -= seg[q]; q++; }
    const f = seg[q] ? s / seg[q] : 0;
    t.arrows.push([c[q][0] + f * (c[q + 1][0] - c[q][0]), c[q][1] + f * (c[q + 1][1] - c[q][1]), Math.atan2(c[q + 1][1] - c[q][1], c[q + 1][0] - c[q][0])]); }
}
function labelOf(t, p, c) {
  let L = 0; const seg = []; for (let q = 0; q < c.length - 1; q++) { const d = Math.hypot(c[q + 1][0] - c[q][0], c[q + 1][1] - c[q][1]); seg.push(d); L += d; }
  if (L < 40) return;
  let s = L / 2, q = 0; while (q < seg.length - 1 && s > seg[q]) { s -= seg[q]; q++; }
  const f = seg[q] ? s / seg[q] : 0, a0 = c[q], a1 = c[q + 1];
  const x = a0[0] + f * (a1[0] - a0[0]), z = a0[1] + f * (a1[1] - a0[1]);
  let ang = Math.atan2(a1[1] - a0[1], a1[0] - a0[0]); if (ang > Math.PI / 2) ang -= Math.PI; if (ang < -Math.PI / 2) ang += Math.PI;
  if (p.kind === "roadway" && p.ref) t.refs.push([x, z, String(p.ref).split(";")[0], p.road]);
  const nm = p.kind === "street" ? p.name : (p.road === "ramp" ? null : p.name);
  if (nm && p.layer !== "STREETS_PEDESTRI") t.labels.push([x, z, ang, nm.replace(/^0(\d)/, "$1"), L, ROADRANK[p.osm_highway] || (p.kind === "roadway" ? 6 : 2)]);
}

// ---- drawing ----
function heightColour(h) { const t = Math.max(0, Math.min(1, Math.sqrt(h / 150)));
  const a = [244, 236, 214], b = [40, 70, 140]; return "rgb(" + a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",") + ")"; }
const GR = [[0, [60, 120, 80]], [.15, [140, 170, 90]], [.35, [220, 205, 120]], [.6, [190, 130, 70]], [.85, [140, 90, 70]], [1, [245, 245, 245]]];
function groundColour(h) { if (h === null || h === undefined) return null;
  const t = Math.max(0, Math.min(1, (h - groundLo) / (groundHi - groundLo)));
  for (let q = 1; q < GR.length; q++) if (t <= GR[q][0]) { const [a, ca] = GR[q - 1], [b, cb] = GR[q], f = (t - a) / (b - a);
    return "rgb(" + ca.map((v, i) => Math.round(v + (cb[i] - v) * f)).join(",") + ")"; }
  return "rgb(245,245,245)"; }
function pathOf(r) {
  if (r.path) return r.path;
  const P = new Path2D(), g = r.g;
  const ring = c => { P.moveTo(c[0][0], c[0][1]); for (let q = 1; q < c.length; q++) P.lineTo(c[q][0], c[q][1]); P.closePath(); };
  const line = c => { P.moveTo(c[0][0], c[0][1]); for (let q = 1; q < c.length; q++) P.lineTo(c[q][0], c[q][1]); };
  if (g.type === "Polygon") g.coordinates.forEach(ring);
  else if (g.type === "MultiPolygon") g.coordinates.forEach(poly => poly.forEach(ring));
  else if (g.type === "LineString") line(g.coordinates);
  else if (g.type === "MultiLineString") g.coordinates.forEach(line);
  return (r.path = P);
}
function dot(c, x, z, rr) { c.beginPath(); c.arc(x, z, rr, 0, 2 * Math.PI); c.fill(); }
function roadStroke(c, r, m) {
  const p = r.p, close = m < CLOSE, P = pathOf(r);
  c.lineCap = "round"; c.lineJoin = "round";
  if (p.kind === "street") {
    if (p.c02 && m < AREA_M) return;  // C02's road areas show instead
    const gc = byg.checked ? groundColour(p.ground_mean_m ?? p.ground_start_m) : null;
    const w = Math.max(p.road_width_m || 6, (MINPX[p.osm_highway] || 1) * m);
    if (close) { c.strokeStyle = gc || (p.cars === false ? "#b58f87" : "#8d9096"); c.lineWidth = w; c.lineCap = "butt"; c.stroke(P); return; }
    const major = (ROADRANK[p.osm_highway] || 2) >= 4;
    if (major) { c.strokeStyle = "rgba(120,110,95,.55)"; c.lineWidth = w + 1.2 * m; c.stroke(P); }
    c.strokeStyle = gc || (p.cars === false ? "#e3cfc9" : (p.osm_highway === "primary" ? "#fff6d5" : "#fdfcf8")); c.lineWidth = w; c.stroke(P);
    return;
  }
  // roadways: freeways, highways, ramps, bridges, tunnels
  if (p.kind === "lane") return drawLane(c, r, m);
  const gc = byg.checked ? groundColour(p.ground_mean_m) : null;
  const fw = p.road !== "ramp";
  if (close) {
    c.lineCap = "butt";
    c.strokeStyle = gc || (p.tunnel ? "rgba(70,74,80,.45)" : (p.deck === "lower" ? "#5d6168" : (p.deck === "upper" ? "#858a92" : "#6f747c")));
    c.lineWidth = Math.max(p.width_m || 8, 2 * m); if (p.tunnel) c.setLineDash([6, 4]);
    c.stroke(P); c.setLineDash([]);
    if (p.bridge && !p.tunnel) { c.strokeStyle = "rgba(30,32,36,.55)"; c.lineWidth = Math.max(.5, .8 * m); c.stroke(P); }
    return;
  }
  const w = Math.max(p.width_m || 10, (fw ? 2.8 : 1.5) * m);
  if (p.tunnel) c.setLineDash([5 * m, 3 * m]);
  c.strokeStyle = gc ? "rgba(60,60,60,.6)" : "#b0602a"; c.lineWidth = w + 1.3 * m; c.stroke(P);
  c.strokeStyle = gc || (p.road === "highway" ? "#f6c46a" : "#ef9a45"); c.lineWidth = w; c.stroke(P); c.setLineDash([]);
}
function drawLane(c, r, m) { const p = r.p; if (m > .7) return;
  c.strokeStyle = p.tunnel ? "#5c6066" : "#f4f1e8"; c.lineWidth = Math.max(.25, .8 * m); c.setLineDash(p.tunnel ? [2, 2] : [3, 3]);
  c.stroke(pathOf(r)); c.setLineDash([]); }
function drawOne(c, r, m) {
  const p = r.p, g = r.g, px = m;
  switch (r.L) {
    case "water": c.fillStyle = "#a9cbe4"; c.fill(pathOf(r), "evenodd"); return;
    case "island": c.fillStyle = "#ece8de"; c.fill(pathOf(r), "evenodd"); c.strokeStyle = "#86a7c2"; c.lineWidth = px;
      c.stroke(pathOf(r)); return;
    case "park": c.fillStyle = "#b9d3a0"; c.fill(pathOf(r), "evenodd"); return;
    case "openspace": c.fillStyle = "#cfdfb8"; c.fill(pathOf(r), "evenodd"); return;
    case "pavement":
      if (p.kind === "street") { if (!(p.pavement_m > 0) || p.cars === false) return; c.lineCap = "butt"; c.lineJoin = "round";
        c.strokeStyle = "#d9d6ce"; c.lineWidth = (p.road_width_m || 6) + 2 * p.pavement_m; c.stroke(pathOf(r)); return; }
      c.fillStyle = "#d9d6ce"; c.fill(pathOf(r)); return;
    case "road":
      if (p.kind === "street") return roadStroke(c, r, m);
      if (m >= AREA_M) return;
      c.fillStyle = p.area === "toll_plaza" ? "#6d7f95" : (p.cars === false ? "#b58f87" : "#8d9096"); c.fill(pathOf(r)); return;
    case "crossing": c.fillStyle = "#ffffff"; c.fill(pathOf(r)); c.strokeStyle = "#6d6f73"; c.lineWidth = .4;
      c.setLineDash([1, 1]); c.stroke(pathOf(r)); c.setLineDash([]); return;
    case "roadway": case "upper": return roadStroke(c, r, m);
    case "lane": return drawLane(c, r, m);
    case "rail": c.strokeStyle = p.underground ? "rgba(122,62,157,.45)" : "rgba(122,62,157,.9)";
      c.lineWidth = Math.max(p.cable_car ? .9 : .6, (m > CLOSE ? 1.1 : 1) * px); if (p.underground) c.setLineDash([4 * Math.max(1, m), 3 * Math.max(1, m)]);
      c.stroke(pathOf(r)); c.setLineDash([]); return;
    case "centreline": c.strokeStyle = p.cars === false ? "#9b6f66" : "#3d4046";
      c.lineWidth = Math.max(1.2 * px, .4); if (p.tunnel) c.setLineDash([6, 4]); c.stroke(pathOf(r)); c.setLineDash([]); return;
    case "footprint": case "part": {
      let col = p.colour;
      if (byh.checked) col = heightColour(p.height_m); else if (byg.checked) col = groundColour(p.ground_m) || "#bbb";
      c.fillStyle = col; c.globalAlpha = r.L === "part" ? .55 : 1;
      c.fill(pathOf(r), "evenodd"); c.globalAlpha = 1;
      if (m < 2) { c.strokeStyle = r.L === "part" ? "#3f4a57" : "#6f675a"; c.lineWidth = Math.max(.3, .5 * px); c.stroke(pathOf(r)); }
      return; }
  }
  const [x, z] = g.coordinates;
  switch (r.L) {
    case "tree": c.fillStyle = "rgba(79,138,58,.75)"; dot(c, x, z, Math.max(2.2, 1.5 * px)); return;
    case "furniture": c.fillStyle = "#8a6d3b"; c.fillRect(x - .6, z - .6, 1.2, 1.2); return;
    case "person": c.fillStyle = "#d2452b"; dot(c, x, z, Math.max(.8, 1.5 * px)); return;
    case "car": c.fillStyle = "#1f5fbf"; c.save(); c.translate(x, z); c.rotate((p.heading_deg || 0) * Math.PI / 180);
      { const s = Math.max(1, 1.2 * px); c.fillRect(-1 * s, -2.3 * s, 2 * s, 4.6 * s); } c.restore(); return;
    case "signal": c.fillStyle = "#0f9d58"; dot(c, x, z, Math.max(2.4, 3 * px)); c.strokeStyle = "#fff";
      c.lineWidth = Math.max(.6, px); c.stroke(); return;
    case "stop_sign": { const rr = Math.max(1.8, 2.5 * px); c.beginPath();
      for (let q = 0; q < 8; q++) { const a = Math.PI / 8 + q * Math.PI / 4; c.lineTo(x + rr * Math.cos(a), z + rr * Math.sin(a)); }
      c.closePath(); c.fillStyle = "#c62828"; c.fill(); c.strokeStyle = "#fff"; c.lineWidth = Math.max(.4, .6 * px); c.stroke(); return; }
    case "give_way": { const rr = Math.max(1.8, 2.5 * px); c.beginPath(); c.moveTo(x - rr, z - rr * .6); c.lineTo(x + rr, z - rr * .6);
      c.lineTo(x, z + rr); c.closePath(); c.fillStyle = "#fff"; c.fill(); c.strokeStyle = "#c62828"; c.lineWidth = Math.max(.5, .8 * px); c.stroke(); return; }
    case "exit": { const rr = Math.max(2, 3 * px); c.fillStyle = "#2a6f3f"; c.fillRect(x - rr, z - rr * .7, 2 * rr, 1.4 * rr); return; }
    case "toll_booth": { const rr = Math.max(2, 2.5 * px); c.fillStyle = "#6d7f95"; c.fillRect(x - rr, z - rr, 2 * rr, 2 * rr); return; }
    case "interchange": if (m < 4) return; c.strokeStyle = "rgba(176,96,42,.9)"; c.lineWidth = 1.4 * px;
      c.beginPath(); c.arc(x, z, (p.freeway_to_freeway ? 5 : 3.5) * px, 0, 2 * Math.PI); c.stroke(); return;
  }
}
// all of one tile's layers (no names), into a 2D context whose transform maps plan metres to its pixels
function drawTile(c, t, m) {
  for (const [id, , , lod] of LAYERS) {
    if (!vis(id) || m > lod || id === "label" || id === "outline") continue;
    if (id === "arrow") { if (!t.arrows.length) continue; c.fillStyle = "#1f5fbf";
      for (const [x, z, a] of t.arrows) { c.save(); c.translate(x, z); c.rotate(a); c.beginPath(); c.moveTo(3, 0); c.lineTo(-2, -1.6);
        c.lineTo(-1, 0); c.lineTo(-2, 1.6); c.closePath(); c.fill(); c.restore(); } continue; }
    for (const r of t.byLayer[LID[id]]) drawOne(c, r, m);
  }
}
function clipRect(c, R) { c.beginPath(); c.rect(R[0], R[1], R[2] - R[0], R[3] - R[1]); c.clip(); }

// a tile drawn into its own bitmap at metres per pixel m (CSS); reused while the zoom is within 30 % of it
const BMP_MAX = 2304;
function bitmap(t, m) {
  const s = size0 / 2 ** t.L, n = Math.ceil(s / m * dpr);
  const can = t.bmp && t.bmp.width === n ? t.bmp : document.createElement("canvas");
  can.width = can.height = n;
  const c = can.getContext("2d"); c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, n, n);
  const sc = n / s; c.setTransform(sc, 0, 0, sc, -t.rect[0] * sc, -t.rect[1] * sc);
  drawTile(c, t, s / n * dpr);
  t.bmp = can; t.bmpM = m; t.bmpV = styleV; return can;
}

function levelFor(m) { return Math.max(LMIN, Math.min(LMAX, Math.ceil(Math.log2(size0 / (512 * m))))); }
function tilesInView(L) {
  const s = size0 / 2 ** L, x0 = tx, z0 = tz, x1 = tx + W / k, z1 = tz + H / k, out = [];
  const have = HAVE[L] || {};
  const cxm = (x0 + x1) / 2, czm = (z0 + z1) / 2;
  for (let i = Math.floor((x0 - gx0) / s); i <= Math.floor((x1 - gx0) / s); i++)
    for (let j = Math.floor((z0 - gz0) / s); j <= Math.floor((z1 - gz0) / s); j++)
      if (have[i + "_" + j]) out.push([i, j, Math.hypot(gx0 + (i + .5) * s - cxm, gz0 + (j + .5) * s - czm)]);
  return out;
}
let firstFull = null, view = [];
function draw() {
  const t0 = performance.now(), m = mpp(), L = levelFor(m);
  cx.setTransform(1, 0, 0, 1, 0, 0); cx.fillStyle = "#e9e6de"; cx.fillRect(0, 0, cv.width, cv.height);
  const need = tilesInView(L);
  view = []; let missing = 0, failed = 0, budget = 60;
  for (const [i, j, d] of need) {
    let t = request(L, i, j, d);
    if (t.state === "failed") { failed++; continue; }
    if (t.state !== "ready") { missing++;
      // a coarser tile already here stands in, cut to this one's square
      let a = null; for (let LL = L - 1; LL >= LMIN && !a; LL--) { const s = 2 ** (L - LL);
        const at = cache.get(tileKey(LL, Math.floor(i / s), Math.floor(j / s))); if (at && at.state === "ready") a = at; }
      if (a) view.push([a, tileRect(L, i, j)]);
      continue; }
    view.push([t, t.rect]);
  }
  let stale = 0;
  for (const [t, R] of view) {
    const s = size0 / 2 ** t.L;
    if (s / m * dpr > BMP_MAX) {  // past the last level: the tile's vectors, cut to its square
      cx.save(); cx.setTransform(k * dpr, 0, 0, k * dpr, -tx * k * dpr, -tz * k * dpr); clipRect(cx, R);
      drawTile(cx, t, m); cx.restore(); continue; }
    let b = null;
    if (t.bmp && t.bmpV === styleV && Math.abs(Math.log(t.bmpM / m)) < Math.log(1.3)) b = t.bmp;
    else if (performance.now() - t0 < budget) b = bitmap(t, m);
    else { stale++; if (t.bmp && t.bmpV === styleV) b = t.bmp; }  // scaled for now, redrawn next frame
    if (!b) continue;
    // the tile's square snapped to whole device pixels, so neighbours meet without a seam
    const D = q => Math.round(q * k * dpr), X0 = D(R[0] - tx), Z0 = D(R[1] - tz), X1 = D(R[2] - tx), Z1 = D(R[3] - tz);
    cx.save(); cx.setTransform(1, 0, 0, 1, 0, 0); cx.beginPath(); cx.rect(X0, Z0, X1 - X0, Z1 - Z0); cx.clip();
    // drawn a device pixel larger each way, so the bitmap's own soft edge falls outside the square
    cx.drawImage(b, (t.rect[0] - tx) * k * dpr - 1, (t.rect[1] - tz) * k * dpr - 1, s * k * dpr + 2, s * k * dpr + 2);
    cx.restore();
  }
  cx.setTransform(k * dpr, 0, 0, k * dpr, -tx * k * dpr, -tz * k * dpr);
  if (vis("label")) drawLabels(m);
  if (vis("outline")) drawOutline(m);
  const hidden = LAYERS.filter(l => vis(l[0]) && m > l[3]).map(l => l[1]);
  document.getElementById("hint").textContent = (hidden.length ? "zoom in for: " + hidden.join(", ") : "") +
    (missing ? (hidden.length ? "; " : "") + "loading " + missing + " tiles" : "") +
    (failed ? "; " + failed + " tiles could not be loaded" : "");
  scaleBar(); evict(need, L);
  if (missing || stale) setTimeout(redraw, missing ? 120 : 20);
  else if (firstFull === null) { firstFull = performance.now();
    document.documentElement.dataset.readyMs = Math.round(firstFull);
    document.documentElement.dataset.ready = "1"; afterFirst(); }
  return performance.now() - t0;
}
function evict(need, L) {
  const keep = new Set(need.map(([i, j]) => tileKey(L, i, j)));
  // a tile's bitmap (up to 2304 pixels square, 20 MB) is kept only while it is in view, and only 64 of them
  const bm = [...cache.values()].filter(t => t.bmp && !keep.has(t.key) && !view.some(v => v[0] === t)).sort((a, b) => a.used - b.used);
  const nb = [...cache.values()].filter(t => t.bmp).length;
  for (const t of bm.slice(0, Math.max(0, nb - 64))) t.bmp = null;
  for (const t of bm) if (t.L !== L) t.bmp = null;
  if (cache.size < 500) return;
  const old = [...cache.values()].filter(t => !keep.has(t.key) && t.state !== "loading").sort((a, b) => a.used - b.used);
  for (const t of old.slice(0, cache.size - 400)) cache.delete(t.key);
}
function drawOutline(m) {
  const px = m, ring = (c, w, dash, col) => { cx.setLineDash(dash.map(v => v * px)); cx.lineWidth = w * px; cx.strokeStyle = col;
    cx.beginPath(); cx.moveTo(c[0][0], c[0][1]); for (const q of c) cx.lineTo(q[0], q[1]); cx.stroke(); };
  ring(HD.area.ring_xz, 2, [10, 6], "rgba(51,54,59,.6)");
  if (m < 20) for (const pt of HD.patch.parts) ring(pt.ring_xz, 1.2, [6, 5], "rgba(51,54,59,.35)");
  for (const d of HD.downtowns || []) ring(d.ring_xz, 1.2, [2, 3], "rgba(210,69,43,.6)");
  cx.setLineDash([]);
}
function drawLabels(m) {
  cx.textAlign = "center"; cx.textBaseline = "middle"; cx.lineJoin = "round";
  const x0 = tx, z0 = tz, x1 = tx + W / k, z1 = tz + H / k, taken = new Set(), shield = new Set(), seen = new Set();
  const boxes = [];  // screen boxes of the place names and shields drawn, so none lands on another
  const ts = view.map(v => v[0]).filter((t, q, a) => a.indexOf(t) === q);
  const text = (x, z, a, t, size, col, halo, weight) => { cx.save(); cx.translate(x, z); if (a) cx.rotate(a); cx.scale(m, m);
    cx.font = (weight || 600) + " " + size + "px system-ui, sans-serif"; cx.fillStyle = col; cx.strokeStyle = halo; cx.lineWidth = 3;
    cx.strokeText(t, 0, 0); cx.fillText(t, 0, 0); cx.restore(); };
  // the seas, and lakes big enough on the screen to hold a name
  for (const lb of HD.labels || []) if (m > 8) text(lb.xz[0], lb.xz[1], 0, lb.name, 15, "#3c6f99", "rgba(255,255,255,.7)", 600);
  for (const t of ts) for (const [x, z, name, a] of t.waters) { if (seen.has("w:" + name) || Math.sqrt(a) / m < 70) continue;
    seen.add("w:" + name); text(x, z, 0, name, 11.5, "#2f5f88", "rgba(255,255,255,.7)", 600); }
  // places: cities and towns when zoomed out, neighbourhoods closer in; the bigger first, none on another
  const RANK = { city: 0, town: 1, village: 2, suburb: 3, quarter: 4, neighbourhood: 5, hamlet: 6 };
  const pl = []; for (const t of ts) for (const q of t.places) pl.push(q);
  pl.sort((a, b) => (RANK[a[3]] ?? 9) - (RANK[b[3]] ?? 9) || (b[4] || 0) - (a[4] || 0));
  for (const [x, z, name, kind] of pl) { if (seen.has("p:" + name)) continue; seen.add("p:" + name);
    const big = kind === "city" || kind === "town";
    if (!((big && m > .8) || (!big && m < 10 && m > .5))) continue;
    if (x < x0 || x > x1 || z < z0 || z > z1) continue;
    const size = big ? (kind === "city" ? 16 : 13.5) : 11.5;
    cx.font = (big ? 700 : 600) + " " + size + "px system-ui, sans-serif";
    const w = cx.measureText(name).width + 8, sx = (x - x0) / m, sz = (z - z0) / m, bb = [sx - w / 2, sz - size * .7, sx + w / 2, sz + size * .7];
    if (boxes.some(o => o[0] < bb[2] && bb[0] < o[2] && o[1] < bb[3] && bb[1] < o[3])) continue;
    boxes.push(bb);
    text(x, z, 0, name, size, big ? "#24262a" : "#5a5e65", "rgba(255,255,255,.85)", big ? 700 : 600); }
  // freeway numbers in shields: Interstates, US and state routes (county routes closer in), none on another
  const ROUTE = /^(I|US|CA) \d+$/;
  if (m > .8) { const cellPx = m > 20 ? 260 : 170;
    for (const t of ts) for (const [x, z, ref] of t.refs) { if (x < x0 || x > x1 || z < z0 || z > z1) continue;
      if (!ROUTE.test(ref) && !(m < 20 && /^CR [A-Z]?\d+$/.test(ref))) continue;
      const cell = ref + ":" + Math.floor((x - x0) / m / cellPx) + "," + Math.floor((z - z0) / m / cellPx);
      if (shield.has(cell)) continue;
      const lab = ref.replace(/^I /, "I-").replace(/^CA /, "SR ");
      cx.font = "700 10.5px system-ui, sans-serif";
      const w = cx.measureText(lab).width + 8, sx = (x - x0) / m, sz = (z - z0) / m, bb = [sx - w / 2 - 2, sz - 10, sx + w / 2 + 2, sz + 10];
      if (boxes.some(o => o[0] < bb[2] && bb[0] < o[2] && o[1] < bb[3] && bb[1] < o[3])) continue;
      boxes.push(bb); shield.add(cell);
      cx.save(); cx.translate(x, z); cx.scale(m, m);
      cx.fillStyle = ref.startsWith("I ") ? "#2a4f9e" : (ref.startsWith("US ") ? "#ffffff" : (ref.startsWith("CA ") ? "#2f6b3a" : "#6b5a2a"));
      cx.strokeStyle = "#1d1f22"; cx.lineWidth = 1; cx.beginPath(); cx.rect(-w / 2, -8, w, 16); cx.fill(); cx.stroke();
      cx.fillStyle = ref.startsWith("US ") ? "#1d1f22" : "#ffffff"; cx.fillText(lab, 0, 1); cx.restore(); } }
  // street names (close up), the bigger streets first
  if (m < 2.5) { const all = [];
    for (const t of ts) for (const lb of t.labels) all.push(lb);
    all.sort((a, b) => b[5] - a[5] || b[4] - a[4]);
    for (const [x, z, a, t, L, rank] of all) { if (x < x0 || x > x1 || z < z0 || z > z1 || L / m < t.length * 6.5) continue;
      const cp = rank === 6 ? 320 : 90;  // a freeway's name once in a while
      const cell = (rank === 6 ? t + ":" : "") + Math.floor((x - x0) / m / cp) + "," + Math.floor((z - z0) / m / cp);
      if (taken.has(cell)) continue; taken.add(cell); text(x, z, a, t, 11, "#1d1f22", "#f4f2ec", 600); } }
  else if (m < 12) { const all = [];  // the big streets' names, further out
    for (const t of ts) for (const lb of t.labels) if (lb[5] >= (m < 6 ? 3 : 4) || lb[5] === 6) all.push(lb);
    all.sort((a, b) => b[5] - a[5] || b[4] - a[4]);
    for (const [x, z, a, t, L] of all) { if (x < x0 || x > x1 || z < z0 || z > z1 || L / m < t.length * 6) continue;
      const cell = Math.floor((x - x0) / m / 150) + "," + Math.floor((z - z0) / m / 150);
      if (taken.has(cell) || seen.has(t)) continue; taken.add(cell); seen.add(t); text(x, z, a, t, 10.5, "#3a3d42", "#f7f5ef", 550); } }
}
function scaleBar() { const m = mpp(), ch = document.getElementById("credits").offsetHeight;
  document.getElementById("scale").style.bottom = (ch + 8) + "px"; document.getElementById("hint").style.bottom = (ch + 36) + "px";
  const nice = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000].find(v => v / m > 70) || 20000;
  document.getElementById("scale").innerHTML = '<div style="width:' + (nice / m) + 'px;border:2px solid #24262a;border-top:0;height:6px"></div>' +
    (nice >= 1000 ? nice / 1000 + " km" : nice + " m") + ", north up, tile level " + levelFor(m); }

let pending = false;
function redraw() { if (pending || !HD) return; pending = true; requestAnimationFrame(() => { pending = false; draw(); drawHover(); }); }

// ---- layer switches, also ?off=id,id ----
const box = document.getElementById("layers"); const shown = new Set();
function buildButtons() {
  for (const [id, name, sw] of LAYERS) { if (!present.has(id) || shown.has(id)) continue; shown.add(id);
    const lab = document.createElement("label"); lab.dataset.order = LID[id];
    lab.innerHTML = '<input type="checkbox" data-l="' + id + '"' + (off.has(id) ? "" : " checked") + '> <span class="sw" style="background:' + sw + '"></span>' + name;
    const after = [...box.children].find(e => +e.dataset.order > LID[id]); box.insertBefore(lab, after || null); }
}
box.addEventListener("change", e => { const id = e.target.dataset.l; if (!id) return; e.target.checked ? off.delete(id) : off.add(id); styleV++; redraw(); });
byh.addEventListener("change", () => { if (byh.checked) byg.checked = false; legend(); styleV++; redraw(); });
byg.addEventListener("change", () => { if (byg.checked) byh.checked = false; legend(); styleV++; redraw(); });
function legend() { const lg = document.getElementById("legend"); lg.style.display = byg.checked ? "block" : "none";
  lg.querySelector(".ramp").style.background = "linear-gradient(90deg," + GR.map(([t]) => groundColour(groundLo + t * (groundHi - groundLo)) + " " + t * 100 + "%").join(",") + ")";
  document.getElementById("legend-lo").textContent = groundLo + " m"; document.getElementById("legend-hi").textContent = groundHi + " m"; }

// ---- pan and zoom ----
cv.addEventListener("wheel", e => { e.preventDefault(); const f = Math.exp(-e.deltaY * .0015);
  const mx = tx + e.clientX / k, mz = tz + e.clientY / k; k = Math.min(20, Math.max(1 / 200, k * f)); tx = mx - e.clientX / k; tz = mz - e.clientY / k; redraw(); }, { passive: false });
let drag = null;
cv.addEventListener("pointerdown", e => { drag = [e.clientX, e.clientY, tx, tz]; cv.classList.add("drag"); pinned = false; });
addEventListener("pointerup", () => { drag = null; cv.classList.remove("drag"); });
addEventListener("pointermove", e => { if (drag) { tx = drag[2] - (e.clientX - drag[0]) / k; tz = drag[3] - (e.clientY - drag[1]) / k; redraw(); }
  else if (!pinned) hoverAt(e.clientX, e.clientY); });
addEventListener("resize", () => { resize(); redraw(); });
function resize() { dpr = window.devicePixelRatio || 1; W = innerWidth; H = innerHeight;
  for (const c of [cv, ov]) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); } }

// ---- hover: the topmost visible feature under the pointer, in the tile under it ----
function inRing(x, z, c) { let s = false; for (let a = 0, b = c.length - 1; a < c.length; b = a++)
  if ((c[a][1] > z) !== (c[b][1] > z) && x < (c[b][0] - c[a][0]) * (z - c[a][1]) / (c[b][1] - c[a][1]) + c[a][0]) s = !s; return s; }
function dSeg(x, z, a, b) { const dx = b[0] - a[0], dz = b[1] - a[1], L = dx * dx + dz * dz;
  const t = L ? Math.max(0, Math.min(1, ((x - a[0]) * dx + (z - a[1]) * dz) / L)) : 0; return Math.hypot(x - a[0] - t * dx, z - a[1] - t * dz); }
function hits(r, x, z, m) { const g = r.g, p = r.p;
  if (g.type === "Point") return Math.hypot(x - g.coordinates[0], z - g.coordinates[1]) < Math.max(2.5, 5 * m);
  if (g.type === "LineString" || g.type === "MultiLineString") {
    const w = Math.max((p.road_width_m || p.width_m || 0) / 2, 4 * m), lines = g.type === "LineString" ? [g.coordinates] : g.coordinates;
    for (const c of lines) for (let q = 0; q < c.length - 1; q++) if (dSeg(x, z, c[q], c[q + 1]) < w) return true; return false; }
  const polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
  return polys.some(poly => poly.reduce((s, ring) => s !== inRing(x, z, ring), false)); }
let hov = null, pinned = !!Q.get("hover");
function hoverAt(sx, sy) { const x = tx + sx / k, z = tz + sy / k, m = mpp();
  let best = null, bl = -1;
  for (const [t, R] of view) { if (x < R[0] || x > R[2] || z < R[1] || z > R[3]) continue;
    for (let li = LAYERS.length - 1; li >= 0 && best === null; li--) { const id = LAYERS[li][0];
      if (!vis(id) || m > LAYERS[li][3] || id === "pavement" || id === "centreline" || id === "water") continue;
      const rs = t.byLayer[li];
      for (let q = rs.length - 1; q >= 0; q--) { const r = rs[q];
        if (r.p.kind === "street" && r.p.c02 && m < AREA_M && id === "road") continue;
        if (r.b[0] - 6 * m > x || r.b[2] + 6 * m < x || r.b[1] - 6 * m > z || r.b[3] + 6 * m < z) continue;
        if (hits(r, x, z, m)) { best = r; bl = li; break; } } } }
  show(best); }
const info = document.getElementById("info");
function fmt(kk, v) { if (Array.isArray(v)) { if (kk === "elev_m") { const g = v.filter(q => q !== null);
    return g.length ? g.length + " heights, " + Math.min(...g) + " to " + Math.max(...g) + " m" : "none"; } return v.join(", "); } return String(v); }
function show(r) { hov = r; drawHover(); if (!r) { info.style.display = "none"; return; }
  const p = r.parent ? { ...r.p, road: r.parent.p.name || r.parent.p.ref } : r.p;
  const rows = Object.entries(p).filter(([kk, v]) => v !== null && v !== "" && (typeof v !== "object" || Array.isArray(v)) && kk !== "c02");
  info.innerHTML = "<table>" + rows.map(([kk, v]) => "<tr><td>" + kk + "</td><td>" + fmt(kk, v)
    .replace(/[<>&]/g, c => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c])) + "</td></tr>").join("") + "</table>" +
    (levelFor(mpp()) < LMAX ? '<div style="color:#6b6f76;margin-top:4px">zoom in for every detail</div>' : "");
  info.style.display = "block"; }
function drawHover() { ox.setTransform(1, 0, 0, 1, 0, 0); ox.clearRect(0, 0, ov.width, ov.height); if (!hov) return;
  ox.setTransform(k * dpr, 0, 0, k * dpr, -tx * k * dpr, -tz * k * dpr); ox.strokeStyle = "#ff6a00"; ox.lineWidth = 2 / k;
  if (hov.g.type === "Point") { ox.beginPath(); ox.arc(hov.g.coordinates[0], hov.g.coordinates[1], 6 / k, 0, 7); ox.stroke(); }
  else ox.stroke(pathOf(hov)); }
cv.addEventListener("pointerleave", () => { if (!pinned) show(null); });

// ?hover=<id>: show one feature's details (an id, OSM id, cnn or name in the tiles in view), for review screenshots
function afterFirst() {
  const hv = Q.get("hover");
  if (hv) for (const [t] of view) { if (!t.all) continue;
    const r = t.all.find(r => String(r.p.id) === hv || String(r.p.cnn) === hv || r.p.osm_id === hv || r.p.name === hv || r.p.edge === hv);
    if (r) { show(r); break; } }
  window.__map = { ready: true, stage: HD.stage, counts: HD.counts, tiles: cache.size, ready_ms: Math.round(firstFull),
                   level: levelFor(mpp()) };
}

// ---- start ----
fetch("tiles/index.json").then(r => r.json()).then(ix => {
  IDX = ix; HD = ix.header; size0 = ix.size0; gx0 = ix.x0; gz0 = ix.z0; LEVELS = ix.levels;
  LMAX = ix.max_level; LMIN = Math.min(...LEVELS);
  for (const L of LEVELS) HAVE[L] = ix.tiles[String(L)] || {};
  document.getElementById("built").textContent = HD.built_at;
  if (HD.ground_range) { groundLo = HD.ground_range[0]; groundHi = HD.ground_range[1]; }
  resize();
  const AB = boxOf(HD.area.ring_xz, [1e18, 1e18, -1e18, -1e18]);
  let vx = AB[0], vz = AB[1], vw = AB[2] - AB[0], vh = AB[3] - AB[1];
  if (Q.get("view")) [vx, vz, vw, vh] = Q.get("view").split(",").map(Number);
  const top = document.getElementById("bar").offsetHeight, bot = document.getElementById("credits").offsetHeight;
  k = Math.min(W / vw, (H - top - bot) / vh); tx = vx + vw / 2 - W / 2 / k; tz = vz + vh / 2 - (H + top - bot) / 2 / k;
  buildButtons(); legend(); redraw();
});
</script>
</body>
</html>
"""


def title(header: dict) -> str:
    st = header.get("stage")
    if not st:
        return "California World 2D map"
    return f"California World 2D map, stage {st['n']} of {st['of']}: {st['name']}"


def render(header: dict) -> str:
    osm_date = str(header.get("osm_timestamp") or "")[:10] or "unknown date"
    return TEMPLATE.replace("__TITLE__", html.escape(title(header))).replace("__OSMDATE__", html.escape(osm_date))


def write_page(header: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "index.html"
    p.write_text(render(header), encoding="utf-8")
    return p
