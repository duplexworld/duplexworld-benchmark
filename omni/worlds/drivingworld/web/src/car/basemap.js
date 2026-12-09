// C11b (the dashboard map): the car's screen's map drawn from the frozen 2D map, map2d, as
// the chunk cut it (src/chunk/, data/route/map2d.json): the land, the parks and the water, the buildings, the road
// surfaces where the map has them, every street and road as wide as its lanes (the freeways in amber, the streets
// white with a grey edge), the rail lines, and the streets' names along them, in the manner of a phone's map (its look,
// not its data: everything here is OpenStreetMap's and DataSF's, credited on the map). No three.js: a 2D canvas.
//
//const base = createBaseMap(doc); // doc: map2d.json
//base.draw(g, { cx, cz, k, ox, oy, w, h, x0, y0 }, night) // the car at (cx, cz) drawn at (ox, oy), k px a metre
//
// The features are kept by 200 m cells, each as a Path2D in the map's own metres, so a paint draws only the cells in
// view, under one transform.
const CELL = 200;
const LANE_M = 3.3;     // (a lane's width on the map, metres: the network's own lanes are 3 to 3.7 m)

export const MAP_COLOURS = Object.freeze({
  day: { land: "#f1efe9", park: "#c8e5bd", water: "#9dccec", building: "#e2ddd3", buildingEdge: "#d3ccbf", pavement: "#ece9e2", surface: "#ffffff",
    street: "#ffffff", streetEdge: "#cdc8be", freeway: "#f6c95d", freewayEdge: "#d39b32", ramp: "#f9dc93", rail: "#a9a29a", label: "#4e555c", halo: "#ffffff",
    route: "#3d7ff0", routeEdge: "#2257b8", option: "#93a0ad", water2: "#7fb8dd" },
  night: { land: "#1c262e", park: "#1e3428", water: "#0f2a3c", building: "#28333c", buildingEdge: "#2f3b45", pavement: "#222d35", surface: "#3a4752",
    street: "#3a4752", streetEdge: "#2b3741", freeway: "#9c7a34", freewayEdge: "#6f5522", ramp: "#7d6633", rail: "#566370", label: "#c9d2d9", halo: "#1c262e",
    route: "#5c97f5", routeEdge: "#2c5fb8", option: "#5d6b78", water2: "#173a52" },
});

// which layer a feature is drawn in, and how
function styleOf(p) {
  if (p.kind === "water") return "water";
  if (p.kind === "area") return p.area === "park" ? "park" : p.area === "road" || p.area === "crossing" ? "surface" : p.area === "pavement" ? "pavement" : null;
  if (p.kind === "footprint" || p.kind === "part") return "building";
  if (p.kind === "rail") return p.underground || p.railway === "subway" ? null : "rail";
  if (p.kind === "roadway") return /^(motorway|trunk)$/.test(p.osm_highway || "") ? "freeway" : /_link$/.test(p.osm_highway || "") ? "ramp" : "street";
  if (p.kind === "street") return "street";
  return null;
}
const ORDER = ["water", "park", "pavement", "building", "surface", "rail", "street", "ramp", "freeway"];

function ringsOf(g) {
  if (g.type === "Polygon") return g.coordinates;
  if (g.type === "MultiPolygon") return g.coordinates.flat();
  return [];
}
function linesOf(g) {
  if (g.type === "LineString") return [g.coordinates];
  if (g.type === "MultiLineString") return g.coordinates;
  return [];
}

export function createBaseMap(doc) {
  const cells = new Map(); // "i,j" -> { layer -> [{ path, width, name, line }] }
  const hasPath = typeof Path2D !== "undefined";
  let n = 0;
  for (const f of doc.features || []) {
    const p = f.properties || {}, layer = styleOf(p);
    if (!layer || !hasPath) continue;
    const geo = f.geometry, area = !["street", "ramp", "freeway", "rail"].includes(layer);
    const parts = area ? ringsOf(geo) : linesOf(geo);
    if (!parts.length) continue;
    let x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
    const path = new Path2D();
    for (const pts of parts) {
      pts.forEach(([x, z], i) => { if (i) path.lineTo(x, z); else path.moveTo(x, z); x0 = Math.min(x0, x); z0 = Math.min(z0, z); x1 = Math.max(x1, x); z1 = Math.max(z1, z); });
      if (area) path.closePath();
    }
    const lanes = Math.max(1, Math.min(8, Number(p.lanes) || (layer === "freeway" ? 4 : 2)));
    const item = { path, width: lanes * LANE_M, name: area ? null : p.name || p.ref || null, line: area ? null : parts[0], box: [x0, z0, x1, z1] };
    // (in the cell of its middle; a feature wider than a cell in each cell it spans)
    for (let i = Math.floor(x0 / CELL); i <= Math.floor(x1 / CELL); i++) {
      for (let j = Math.floor(z0 / CELL); j <= Math.floor(z1 / CELL); j++) {
        const key = `${i},${j}`;
        if (!cells.has(key)) cells.set(key, {});
        (cells.get(key)[layer] ||= []).push(item);
      }
    }
    n++;
  }

  // the features in view, each once, by layer
  function inView(xa, za, xb, zb) {
    const seen = new Set(), out = {};
    for (let i = Math.floor(xa / CELL); i <= Math.floor(xb / CELL); i++) {
      for (let j = Math.floor(za / CELL); j <= Math.floor(zb / CELL); j++) {
        const c = cells.get(`${i},${j}`);
        if (!c) continue;
        for (const [layer, items] of Object.entries(c)) for (const it of items) if (!seen.has(it)) { seen.add(it); (out[layer] ||= []).push(it); }
      }
    }
    return out;
  }

  // (palette: another set of the same colours, the screen's look upgrade, src/car/screen/mapstyle.js; none, as before)
  function draw(g, v, night, palette = null) {
    const P = palette || (night ? MAP_COLOURS.night : MAP_COLOURS.day), edgeM = P.edgeM ?? 2.4;
    g.fillStyle = P.land; g.fillRect(v.x0, v.y0, v.w, v.h);
    if (!n) return P;
    const xa = v.cx + (v.x0 - v.ox) / v.k, xb = v.cx + (v.x0 + v.w - v.ox) / v.k, za = v.cz + (v.y0 - v.oy) / v.k, zb = v.cz + (v.y0 + v.h - v.oy) / v.k;
    const L = inView(xa, za, xb, zb);
    g.save();
    g.translate(v.ox - v.cx * v.k, v.oy - v.cz * v.k); g.scale(v.k, v.k);
    g.lineCap = "round"; g.lineJoin = "round";
    for (const layer of ORDER) {
      const items = L[layer];
      if (!items) continue;
      if (layer === "water" || layer === "park" || layer === "pavement" || layer === "surface") {
        g.fillStyle = P[layer]; for (const it of items) g.fill(it.path, "evenodd");
      } else if (layer === "building") {
        g.fillStyle = P.building; g.strokeStyle = P.buildingEdge; g.lineWidth = 0.6;
        for (const it of items) { g.fill(it.path); g.stroke(it.path); }
      } else if (layer === "rail") {
        g.strokeStyle = P.rail; g.lineWidth = 1.6; g.setLineDash([4, 3]); for (const it of items) g.stroke(it.path); g.setLineDash([]);
      } else {
        // (each road as wide as its lanes: its edge first, then its fill)
        const [fill, edge] = layer === "freeway" ? [P.freeway, P.freewayEdge] : layer === "ramp" ? [P.ramp, P.freewayEdge] : [P.street, P.streetEdge];
        g.strokeStyle = edge; for (const it of items) { g.lineWidth = it.width + edgeM; g.stroke(it.path); }
        g.strokeStyle = fill; for (const it of items) { g.lineWidth = it.width; g.stroke(it.path); }
      }
    }
    g.restore();
    return P;
  }

  // the streets' names along them, upright, the longest piece of each in view, none over another
  // (style: { palette, upper, spacing } for the screen's look upgrade: the names in capitals, spaced, as NYC World's walk
  // map writes them; none, as before)
  function labels(g, v, night, font, max = 24, style = null) {
    const P = style?.palette || (night ? MAP_COLOURS.night : MAP_COLOURS.day);
    const xa = v.cx + (v.x0 - v.ox) / v.k, xb = v.cx + (v.x0 + v.w - v.ox) / v.k, za = v.cz + (v.y0 - v.oy) / v.k, zb = v.cz + (v.y0 + v.h - v.oy) / v.k;
    const L = inView(xa, za, xb, zb), cand = new Map();
    for (const layer of ["freeway", "street"]) for (const it of L[layer] || []) {
      if (!it.name) continue;
      const pts = it.line;
      for (let i = 1; i < pts.length; i++) {
        const [ax, az] = pts[i - 1], [bx, bz] = pts[i], len = Math.hypot(bx - ax, bz - az), mx = (ax + bx) / 2, mz = (az + bz) / 2;
        if (mx < xa || mx > xb || mz < za || mz > zb) continue;
        const best = cand.get(it.name);
        if (!best || len > best.len) cand.set(it.name, { len, mx, mz, ang: Math.atan2(bz - az, bx - ax), name: it.name });
      }
    }
    const taken = [];
    let drawn = 0;
    g.save(); g.font = font; g.textAlign = "center"; g.textBaseline = "middle"; g.lineJoin = "round";
    if (style?.spacing) g.letterSpacing = style.spacing;
    for (const c of [...cand.values()].sort((a, b) => b.len - a.len)) {
      if (drawn >= max) break;
      const text = style?.upper ? pretty(c.name).toUpperCase() : pretty(c.name), w = g.measureText(text).width;
      if (c.len * v.k < w * 0.8) continue;
      const x = v.ox + (c.mx - v.cx) * v.k, y = v.oy + (c.mz - v.cz) * v.k;
      let a = c.ang; if (a > Math.PI / 2) a -= Math.PI; if (a < -Math.PI / 2) a += Math.PI;
      const r = Math.max(w, 20) / 2 + 6;
      if (taken.some(([tx, ty, tr]) => Math.hypot(tx - x, ty - y) < tr + r)) continue;
      taken.push([x, y, r]);
      g.save(); g.translate(x, y); g.rotate(a);
      g.strokeStyle = P.halo; g.lineWidth = style ? 4 : 5; g.strokeText(text, 0, 0); g.fillStyle = P.label; g.fillText(text, 0, 0);
      g.restore();
      drawn++;
    }
    g.restore();
  }

  return { draw, labels, get features() { return n; }, colours: MAP_COLOURS };
}

// a street's name as a map writes it: "MISSION ST" -> "Mission St", "04TH ST" -> "4th St"
export function pretty(s) {
  return String(s).replace(/\b0+(\d)/g, "$1").toLowerCase().replace(/\b([a-z])/g, c => c.toUpperCase()).replace(/\b(\d+)(St|Nd|Rd|Th)\b/g, (_m, d, x) => d + x.toLowerCase());
}
