// The OSM Midtown's layers panel and hover card: a switch for
// each part of the city, as the 2D map's page has, its state kept in the address (?off=, and ?on= for the walk network
// view, which starts off); a card for whatever the mouse is over (when the mouse is not captured): what it is, its id,
// its source and the source's licence (a moving vehicle or person, its state now: kind, link and lane or walk
// network edge, speed, what it waits for); and the map's sources with "© OpenStreetMap contributors".
//
//createLayersPanel({ stage, layers, settings, index }) -> { inspect(clientX, clientY), switches, set(id, on) }
import * as THREE from "three";
import { loadJson } from "../data.js";
import { segDist } from "../geom.js";
import { REAL_OFF_BY_DEFAULT } from "../layers/index.js";
import { THING_KINDS } from "../layers/things.js";
import { SEED as REPLAY_SEED } from "../../core/replayable.js";

// the switches, in the order of the 2D page; "real-things:<kind>" hides one kind of street thing. Each switch's
// label is its layer's own (layer.label; a kind's from THING_KINDS), and the layers that start off are
// REAL_OFF_BY_DEFAULT, both defined once beside the layers.
const SWITCHES = ["real-ground", "real-roads", "real-paint", "real-bus-lanes", "real-bike-lanes", "real-buildings",
  "real-facades", "real-doors", ...Object.keys(THING_KINDS).map(k => `real-things:${k}`), "real-signs", "real-people", "real-cars",
  "real-crowd", "real-traffic", "real-viaduct", "real-signals", "real-walk-view", "real-network-view"];
const DEFAULT_OFF = new Set(REAL_OFF_BY_DEFAULT);
// a street thing's source, by its kind (the map's snapshot keys)
const THING_SOURCE = { tree: "trees", hydrant: "hydrants", seating: "seating", bus_shelter: "bus_shelters",
  linknyc: "linknyc", signal: "osm", stop: "osm" };
// a surface's name and source, by its kind on the map (surfaces.json), most specific first: the card names the first
// surface under the mouse in this order (a crossing lies over its road)
const SURFACE = { crossing: ["crossing", "osm"], pedestrian_plaza: ["car-free pedestrian plaza", "pedestrian_plazas"],
  median: ["median", "median"], plaza: ["plaza", "plaza"], pavement: ["pavement", "sidewalk"], road: ["roadway", "roadbed"],
  park: ["park", "parks"], water: ["water", "water"] };
const SURFACE_ORDER = Object.keys(SURFACE);
const WALK_EDGE = { pave: "pavement", cross: "crossing", corner: "round a corner", door: "to a door" }; // walknet.json's kinds

const inside = (p, ring) => {
  let c = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, zi] = ring[i], [xj, zj] = ring[j];
    if ((zi > p[1]) !== (zj > p[1]) && p[0] < (xj - xi) * (p[1] - zi) / (zj - zi) + xi) c = !c;
  }
  return c;
};
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

export async function createLayersPanel({ stage, layers, settings, index }) {
  const off = settings.off; // the page applied the address and REAL_OFF_BY_DEFAULT before the panel (src/real/main.js)
  const sources = index.sources || {};
  const [lanes, buildings, surfaces] = await Promise.all([
    loadJson("lanes.json").then(j => j.lanes).catch(() => []),
    loadJson("buildings.json").then(j => j.buildings).catch(() => []),
    loadJson("surfaces.json").then(j => j.surfaces).catch(() => []),
  ]);
  const release = index.release?.name || "the map";

  // ---- the panel
  const box = document.createElement("div");
  box.dataset.testid = "real-layers";
  Object.assign(box.style, { position: "fixed", left: "8px", top: "8px", zIndex: "6", font: "12px sans-serif",
    color: "#22303a", background: "rgba(246, 242, 233, 0.92)", borderRadius: "6px", padding: "6px 9px",
    maxHeight: "86vh", overflow: "auto", boxShadow: "0 1px 4px #0003", width: "236px" });
  const head = document.createElement("button");
  head.textContent = "Layers";
  head.dataset.testid = "real-layers-toggle";
  Object.assign(head.style, { font: "bold 12px sans-serif", border: "0", background: "none", cursor: "pointer", padding: "0" });
  const body = document.createElement("div");
  body.style.marginTop = "4px";
  head.onclick = () => { body.style.display = body.style.display === "none" ? "" : "none"; };
  box.append(head, body);

  const built = new Set(layers.ids);
  const things = () => layers.get("real-things")?.actions;
  const isOff = id => off.has(id);
  function writeAddress() {
    const p = new URLSearchParams(location.search);
    const o = [...off].filter(id => !DEFAULT_OFF.has(id));
    const shown = [...DEFAULT_OFF].filter(id => !off.has(id));
    if (o.length) p.set("off", o.join(",")); else p.delete("off");
    if (shown.length) p.set("on", shown.join(",")); else p.delete("on");
    history.replaceState(null, "", `${location.pathname}?${p.toString().replace(/%2C/g, ",").replace(/%3A/g, ":")}`);
  }
  async function set(id, show) {
    if (show) off.delete(id); else off.add(id);
    if (id.startsWith("real-things:")) things()?.hide(id.slice(12), !show);
    else await layers.apply({ stage, settings }, off);
    writeAddress();
    for (const [sid, cb] of boxes) cb.checked = !isOff(sid) && (sid.startsWith("real-things:") ? layers.isOn("real-things") : layers.isOn(sid));
  }
  const boxes = new Map();
  const labelOf = id => (id.startsWith("real-things:") ? THING_KINDS[id.slice(12)] : layers.label(id));
  for (const id of SWITCHES) {
    const base = id.split(":")[0];
    if (!built.has(base)) continue;
    const label = labelOf(id);
    const row = document.createElement("label");
    Object.assign(row.style, { display: "flex", gap: "6px", alignItems: "center", padding: "1px 0", cursor: "pointer" });
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.dataset.testid = `layer-switch-${id}`;
    cb.onchange = () => set(id, cb.checked);
    row.append(cb, document.createTextNode(label));
    body.append(row);
    boxes.set(id, cb);
  }
  for (const [sid, cb] of boxes) cb.checked = !isOff(sid) && layers.isOn(sid.split(":")[0]);
  // the sources, as the 2D page lists them
  const src = document.createElement("details");
  src.style.marginTop = "6px";
  const titles = [...new Set(Object.values(sources).map(s => `${(s.title || "").replace("NYC Open Data, ", "")}${s.dataset && s.dataset !== "OpenStreetMap" ? ` (${s.dataset})` : ""}`))].sort();
  src.innerHTML = `<summary>Sources</summary><div data-testid="real-sources" style="margin-top:3px;line-height:1.35">` +
    `Map data: <b>NYC Open Data</b> (${titles.filter(t => !t.startsWith("OpenStreetMap")).map(esc).join("; ")}); ` +
    `<b>&copy; OpenStreetMap contributors</b> (ODbL); ground height U.S. Geological Survey 3DEP (public domain). ` +
    `Release ${esc(index.release?.name)}.</div>`;
  body.append(src);
  document.body.append(box);

  // ---- the hover card
  const card = document.createElement("div");
  card.dataset.testid = "real-card";
  Object.assign(card.style, { position: "fixed", zIndex: "7", font: "12px sans-serif", color: "#1d2830",
    background: "rgba(255, 252, 245, 0.95)", border: "1px solid #c9bea8", borderRadius: "5px", padding: "5px 8px",
    maxWidth: "320px", pointerEvents: "none", display: "none", boxShadow: "0 1px 4px #0003" });
  document.body.append(card);
  const ray = new THREE.Raycaster();
  const v2 = new THREE.Vector2();
  const ORDER = ["real-doors", "real-things", "real-signs", "real-cars", "real-people", "real-buildings", "real-bike-lanes",
    "real-bus-lanes", "real-paint", "real-roads", "real-ground"];

  const sourceOf = key => {
    const s = sources[key];
    return s ? { source: `${s.title}${s.dataset && s.dataset !== "OpenStreetMap" ? ` (${s.dataset})` : ""}`, licence: s.licence } :
      { source: key, licence: "" };
  };
  const fid = n => `${release}#${n}`; // a map feature's id: its place in the frozen release
  const MAP = () => ({ source: `the original Midtown world's 2D map, release ${release} (seeded there, seed 1)`,
    licence: "the map: ODbL 1.0 (built with OpenStreetMap data); NYC Open Data: no restrictions on use" });
  const near = (list, p, d) => list.map(it => ({ it, d: d(it) })).sort((a, b) => a.d - b.d)[0];
  const lineDist = (p, line) => Math.min(...line.slice(1).map((q, i) => segDist(p, line[i], q)));
  function describe(hit) {
    const p = [hit.point.x, hit.point.z];
    let o = hit.object;
    while (o && !ORDER.some(id => o.name.startsWith(id))) o = o.parent;
    const name = o?.name || "";
    if (name.startsWith("real-things:")) {
      const it = things()?.pick(name, hit.instanceId);
      if (it) return { what: it.kind.replace("_", " "), id: it.id, ...sourceOf(THING_SOURCE[it.kind]) };
    }
    if (name.startsWith("real-signs")) {
      const sg = layers.get("real-signs")?.actions.pick(name, hit.instanceId);
      const net = sourceOf("centerline");
      if (sg) return { what: sg.says ? `${sg.kind} sign: ${sg.says}` : sg.kind, id: sg.street || "", detail: sg.approach ? `facing ${sg.approach}` : null,
        source: `made here (src/real/layers/signs.js), MUTCD sign faces, NYC DOT's naming; the street from ${net.source}`, licence: `original; ${net.licence}` };
    }
    if (name.startsWith("real-cars")) {
      const c = layers.get("real-cars")?.actions.pick(name, hit.instanceId);
      const r = sourceOf("roadbed");
      if (c) return { what: `car (standing still)${c.street ? `, ${c.street}` : ""}`, id: c.id, detail: `map feature ${c.id} of ${release}`,
        source: `${MAP().source} on ${r.source}`, licence: MAP().licence };
    }
    if (name.startsWith("real-people")) {
      const h = layers.get("real-people")?.actions.pick(name, hit.instanceId);
      const r = sourceOf("sidewalk");
      if (h) return h.added ? { what: "person (put down by a test)", id: h.id, source: "test mode", licence: "" } :
        { what: "person (standing still)", id: h.id, detail: `map feature ${h.id} of ${release}`,
          source: `${MAP().source} on ${r.source}`, licence: MAP().licence };
    }
    if (name.startsWith("real-doors")) {
      const doors = layers.get("real-doors")?.actions.list() || [];
      const d = near(doors, p, d => Math.hypot(d.at[0] - p[0], d.at[1] - p[1]))?.it;
      if (d) {
        const b = sourceOf("footprints");
        return { what: `task door: ${d.name}`, id: d.tasks.join(", "), detail: `${d.place_id}, ${d.sub}; on ${d.building_name || d.building} (${d.building.replace("bin", "BIN ")})`,
          source: `the DuplexWorld benchmark's tasks (arXiv 2608.10716); placed on the building's outer wall, ${b.source}`,
          licence: `the benchmark's terms; ${b.licence}` };
      }
    }
    if (name.startsWith("real-buildings")) {
      const b = buildings.find(b => p[0] >= b.box[0] - 1 && p[0] <= b.box[2] + 1 && p[1] >= b.box[1] - 1 && p[1] <= b.box[3] + 1 && b.ring && inside(p, b.ring))
        || buildings.filter(b => p[0] >= b.box[0] - 2 && p[0] <= b.box[2] + 2 && p[1] >= b.box[1] - 2 && p[1] <= b.box[3] + 2)
          .sort((a, c) => Math.hypot(a.x - p[0], a.z - p[1]) - Math.hypot(c.x - p[0], c.z - p[1]))[0];
      const f = b && layers.get("real-facades")?.actions.facadeOf(b.id);
      const s = sourceOf("footprints");
      return { what: b?.name || "building", id: b?.id?.replace("bin", "BIN ") || "", height: b ? `${b.height.toFixed(0)} m` : null,
        facade: f ? `${f.type}: ${f.why}` : null, source: `${s.source}; tiers and colours: OpenStreetMap`, licence: `${s.licence}; OSM: ODbL` };
    }
    if (/^real-(bus|bike)-lanes|^real-paint/.test(name)) {
      const kind = name.startsWith("real-bus") ? "bus_lane" : name.startsWith("real-bike") ? "bike_lane" : "lane_line";
      const n = near(lanes.filter(l => l.kind === kind), p, l => lineDist(p, l.line));
      if (n && n.d < 5) {
        const l = n.it;
        if (kind === "lane_line") return { what: `lane paint: ${l.paint || l.sub}, ${l.street || "a street"}`, id: l.id,
          detail: `${l.sub} line; lanes: NYC Centerline and OpenStreetMap's lane tags`, ...sourceOf("centerline") };
        return { what: l.kind === "bus_lane" ? `bus lane, ${l.street}` : `${l.bike_lane} bike lane, ${l.street}`, id: l.id,
          detail: l.kind === "bus_lane" ? [l.facility, l.direction, l.lane_type, l.hours, l.days].filter(Boolean).join(", ") : [l.facility, l.side_source].filter(Boolean).join(", "),
          ...sourceOf(l.kind === "bus_lane" ? "bus_lanes" : "bike_routes") };
      }
    }
    // a surface: the map's area under the point, most specific kind first
    const under = surfaces.filter(sf => p[0] >= sf.box[0] && p[0] <= sf.box[2] && p[1] >= sf.box[1] && p[1] <= sf.box[3]
      && sf.rings.some(r => inside(p, r))).sort((a, b) => SURFACE_ORDER.indexOf(a.kind) - SURFACE_ORDER.indexOf(b.kind))[0];
    // (over the ground layer only its own parks and water: a road switched off shows the ground under it)
    if (under && (!name.startsWith("real-ground") || ["park", "water"].includes(under.kind))) {
      const [label, key] = SURFACE[under.kind] || [under.kind, under.source];
      const named = under.name && under.name !== "No Name"; // Planimetrics' medians say "No Name" where they have none
      return { what: named ? `${label}: ${under.name}` : label, id: fid(under.fid), detail: under.id ? `record ${under.id}` : null,
        ...sourceOf(key) };
    }
    const kind = layers.get("real-walk")?.actions.kind(p[0], p[1]) || "none";
    if (!name.startsWith("real-ground") && kind === "pavement") return { what: "pavement (inferred: the band between a building and the kerb)",
      id: "the walk network's inferred pavement", source: "the original Midtown world's 3D build, from NYC Building Footprints and Planimetrics", licence: "NYC Open Data: no restrictions on use" };
    const hf = index.heightfield;
    const cell = hf ? `heightfield cell ${Math.round((p[0] - hf.x0) / hf.cell)},${Math.round((p[1] - hf.z0) / hf.cell)}` : "";
    return { what: "ground", id: cell, source: "U.S. Geological Survey 3DEP bare-earth DEM", licence: "public domain" };
  }
  // a moving vehicle or person, by its state now (what it is, where on the network, how fast, what it waits for)
  // and its record: the simulation that moves it, its seed, and the network it moves on
  const seed = REPLAY_SEED == null ? "the default seed" : `seed ${REPLAY_SEED}`;
  const mps = v => `${v.toFixed(1)} m/s (${(v * 2.23694).toFixed(0)} mph)`;
  const movingCard = {
    "real-traffic": r => {
      const c = sourceOf("centerline");
      return { what: `${r.kind.replace(/_/g, " ")} (${r.waitingFor ? "stopped" : "moving"})`,
        id: `vehicle ${r.id}`, speed: mps(r.speed), waiting: r.waitingFor || null,
        detail: r.turning ? `${r.turning === "straight" ? "through" : `turning ${r.turning} at`} junction ${r.node}, from link ${r.from} onto link ${r.link} (${r.street})`
          : `link ${r.link} (${r.street}), lane ${r.lane}${r.use ? ` (${r.use})` : ""}, ${r.along} m along${r.stop != null ? `, at the bus stop ${r.stop}` : ""}`
            + (r.changing ? `, moving over to lane ${r.changing.to}${r.changing.waitingForGap ? " (waiting for a safe gap)" : ""}` : ""),
        source: `the original Midtown world's traffic (the Intelligent Driver Model, lane changes by MOBIL's safe gap, ${seed}) on the 3D build's road network, from ${c.source} and OpenStreetMap's lanes`,
        licence: `${c.licence}; OSM: ODbL`, state: r };
    },
    "real-crowd": r => {
      const s = sourceOf("sidewalk");
      return { what: `person (${r.waitingFor ? "waiting" : r.state === "cross" ? "crossing" : "walking"})`, id: `person ${r.id}`, speed: `${r.speed.toFixed(1)} m/s`, waiting: r.waitingFor || null,
        detail: `walk network edge ${r.edge} (${WALK_EDGE[r.kind] || r.kind}${r.street ? `, ${r.street}` : ""})`,
        source: `the original Midtown world's crowd (${seed}) on the 3D build's walk network, from ${s.source} and OpenStreetMap's crossings`,
        licence: `${s.licence}; OSM: ODbL`, state: r };
    },
  };
  function inspect(cx, cy) {
    const r = stage.renderer.domElement.getBoundingClientRect();
    v2.set(((cx - r.left) / r.width) * 2 - 1, -((cy - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(v2, stage.camera);
    const objs = ORDER.map(id => stage.scene.getObjectByName(id)).filter(o => o && o.visible);
    const hits = ray.intersectObjects(objs, true).filter(h => h.object.visible);
    // the moving ones answer for themselves (their meshes move every frame): the nearest of them, if nearer than the rest
    const moving = Object.keys(movingCard).filter(id => layers.isOn(id)).map(id => ({ id, hit: layers.get(id)?.actions.onRay?.(ray.ray) }))
      .filter(m => m.hit).sort((a, b) => a.hit.distance - b.hit.distance)[0];
    if (moving && (!hits.length || moving.hit.distance <= hits[0].distance)) return movingCard[moving.id](moving.hit.record);
    return hits.length ? describe(hits[0]) : null;
  }
  function show(rec, cx, cy) {
    if (!rec) { card.style.display = "none"; return; }
    card.innerHTML = `<b>${esc(rec.what)}</b>` + (rec.id ? `<div>${esc(rec.id)}</div>` : "") +
      (rec.height ? `<div>height ${esc(rec.height)}</div>` : "") + (rec.facade ? `<div>facade ${esc(rec.facade)}</div>` : "") +
      (rec.speed ? `<div>speed ${esc(rec.speed)}${rec.waiting ? `, waiting for ${esc(rec.waiting)}` : ""}</div>` : "") +
      (rec.detail ? `<div>${esc(rec.detail)}</div>` : "") +
      `<div style="color:#56636c;margin-top:2px">source: ${esc(rec.source)}</div>` + (rec.licence ? `<div style="color:#56636c">licence: ${esc(rec.licence)}</div>` : "");
    card.style.left = `${Math.min(cx + 14, innerWidth - 330)}px`;
    card.style.top = `${Math.min(cy + 14, innerHeight - 120)}px`;
    card.style.display = "";
  }
  let pending = null;
  const canvas = stage.renderer.domElement;
  canvas.addEventListener("pointermove", ev => {
    if (document.pointerLockElement) { card.style.display = "none"; return; }
    if (pending) return;
    pending = requestAnimationFrame(() => { pending = null; show(inspect(ev.clientX, ev.clientY), ev.clientX, ev.clientY); });
  });
  canvas.addEventListener("pointerleave", () => { card.style.display = "none"; });
  canvas.addEventListener("click", ev => { if (!document.pointerLockElement) show(inspect(ev.clientX, ev.clientY), ev.clientX, ev.clientY); });

  return {
    inspect,
    show: (cx, cy) => { const rec = inspect(cx, cy); show(rec, cx, cy); return rec; },
    switches: () => [...boxes.keys()],
    set,
  };
}
