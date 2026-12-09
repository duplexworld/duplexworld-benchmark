// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/ui/panel.js; adapted for California (below).
// The layers panel and the hover card: a switch for each layer of the page, its state kept in the address (?off=,
// and ?on= for the layers that start off: the road network view); a card for whatever the mouse is over (when the
// mouse is not captured): a moving vehicle or person, its state now (kind, link and lane or walk graph edge, speed and
// the posted limit, what it waits for), the simulation that moves it with its seed, and the sources and licences;
// anything else, what it is (its layer) and the map's sources. The panel lists the sources with "© OpenStreetMap
// contributors".
//
// C06: NYC World's panel (N11, with N13's card for the moving life) cut to what California's page has: its layers by
// their own labels; the moving vehicle's card names its posted speed and where that came from (OSM's maxspeed or
// the Vehicle Code's default), its deck on a bridge; the person's card the downtown and the walk graph's edge. NYC's
// cards for buildings, paint and task doors are not here (California's tiles keep no per-building records yet).
//
// createLayersPanel({ stage, layers, settings, index, offByDefault }) -> { inspect(clientX, clientY), show(x, y),
//switches, set(id, on) }
import * as THREE from "three";
import { SEED as REPLAY_SEED } from "../../core/replayable.js";
import { MPH } from "../roadnet.js";

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const WALK_EDGE = { pave: "pavement", cross: "crossing", corner: "round a corner", door: "to a door" }; // walknet's kinds
const MAP = "California World's 3D city, from release map2d: OpenStreetMap, DataSF, USGS 3DEP";
const MAP_LICENCE = "the map: ODbL 1.0 (built with OpenStreetMap data); DataSF: PDDL; 3DEP: public domain";

export async function createLayersPanel({ stage, layers, settings, index, offByDefault = [] }) {
  const off = settings.off; // the page applied the address and the layers that start off before the panel
  const defaultOff = new Set(offByDefault);

  // ---- the panel
  const box = document.createElement("div");
  box.dataset.testid = "layers-panel";
  Object.assign(box.style, { position: "fixed", left: "10px", top: "40px", zIndex: "6", font: "12px sans-serif",
    color: "#22303a", background: "rgba(246, 242, 233, 0.92)", borderRadius: "6px", padding: "6px 9px",
    maxHeight: "70vh", overflow: "auto", boxShadow: "0 1px 4px #0003", width: "206px" });
  const head = document.createElement("button");
  head.textContent = "Layers";
  head.dataset.testid = "layers-toggle";
  Object.assign(head.style, { font: "bold 12px sans-serif", border: "0", background: "none", cursor: "pointer", padding: "0" });
  const body = document.createElement("div");
  body.style.marginTop = "4px";
  body.style.display = "none"; // folded until asked for, so the view stays clear
  head.onclick = () => { body.style.display = body.style.display === "none" ? "" : "none"; };
  box.append(head, body);

  const isOff = id => off.has(id);
  function writeAddress() {
    const p = new URLSearchParams(location.search);
    const o = [...off].filter(id => !defaultOff.has(id));
    const shown = [...defaultOff].filter(id => !off.has(id));
    if (o.length) p.set("off", o.join(",")); else p.delete("off");
    if (shown.length) p.set("on", shown.join(",")); else p.delete("on");
    history.replaceState(null, "", `${location.pathname}?${p.toString().replace(/%2C/g, ",")}`);
  }
  const boxes = new Map();
  async function set(id, show) {
    if (show) off.delete(id); else off.add(id);
    await layers.apply({ stage, settings }, off);
    writeAddress();
    for (const [sid, cb] of boxes) cb.checked = !isOff(sid) && layers.isOn(sid);
  }
  for (const id of layers.ids) {
    const row = document.createElement("label");
    Object.assign(row.style, { display: "flex", gap: "6px", alignItems: "center", padding: "1px 0", cursor: "pointer" });
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.dataset.testid = `layer-switch-${id}`;
    cb.onchange = () => set(id, cb.checked);
    row.append(cb, document.createTextNode(layers.label(id)));
    body.append(row);
    boxes.set(id, cb);
  }
  for (const [sid, cb] of boxes) cb.checked = !isOff(sid) && layers.isOn(sid);
  const src = document.createElement("details");
  src.style.marginTop = "6px";
  src.innerHTML = `<summary>Sources</summary><div data-testid="sources" style="margin-top:3px;line-height:1.35">` +
    `Map data: <b>&copy; OpenStreetMap contributors</b> (ODbL); <b>DataSF</b> (PDDL); ground height U.S. Geological ` +
    `Survey 3DEP (public domain); bridges from NOAA, NPS HAER, FHWA and Caltrans records. Release ${esc(index.release?.name)}. ` +
    `Signal timings are a stated assumption (California MUTCD, SFMTA); speeds OSM's maxspeed or the Vehicle Code's.</div>`;
  body.append(src);
  document.body.append(box);

  // ---- the hover card
  const card = document.createElement("div");
  card.dataset.testid = "card";
  Object.assign(card.style, { position: "fixed", zIndex: "7", font: "12px sans-serif", color: "#1d2830",
    background: "rgba(255, 252, 245, 0.95)", border: "1px solid #c9bea8", borderRadius: "5px", padding: "5px 8px",
    maxWidth: "340px", pointerEvents: "none", display: "none", boxShadow: "0 1px 4px #0003" });
  document.body.append(card);
  const ray = new THREE.Raycaster();
  const v2 = new THREE.Vector2();
  const seed = REPLAY_SEED == null ? "the default seed" : `seed ${REPLAY_SEED}`;
  const mps = v => `${v.toFixed(1)} m/s (${(v / MPH).toFixed(0)} mph)`;
  // a moving vehicle or person, by its state now and its record
  const movingCard = {
    traffic: r => ({
      what: `${r.kind.replace(/_/g, " ")} (${r.waitingFor ? "stopped" : "moving"})`, id: `vehicle ${r.id}`,
      speed: `${mps(r.speed)}, limit ${r.limitMph} mph`, waiting: r.waitingFor || null,
      detail: (r.turning ? `${r.turning === "straight" ? "through" : `turning ${r.turning} at`} junction ${r.node}, from link ${r.from} onto link ${r.link} (${r.street || "an unnamed road"})`
        : `link ${r.link} (${r.street || "an unnamed road"}), lane ${r.lane}, ${r.along} m along`) + (r.deck ? `, the ${r.deck} deck` : r.bridge ? ", a bridge" : ""),
      source: `NYC World's traffic (the Intelligent Driver Model, ${seed}) on the road network built from OpenStreetMap's roads, lanes and speeds`,
      licence: "OpenStreetMap: ODbL 1.0", state: r,
    }),
    crowd: r => ({ // (San Francisco's pavements are DataSF's and OSM's, Oakland's and San Jose's OSM's)
      what: `person (${r.waitingFor ? "waiting" : r.state === "cross" ? "crossing" : "walking"})`, id: `person ${r.id}`,
      speed: `${r.speed.toFixed(1)} m/s`, waiting: r.waitingFor || null,
      detail: `walk graph edge ${r.edge} (${WALK_EDGE[r.kind] || r.kind}${r.street ? `, ${r.street}` : ""}), downtown ${String(r.downtown).replace("_", " ")}`,
      source: `NYC World's crowd (${seed}) on the walk graph built from the downtown's pavements and crossings (${r.downtown === "san_francisco" ? "DataSF, OpenStreetMap" : "OpenStreetMap"})`,
      licence: r.downtown === "san_francisco" ? "DataSF: PDDL; OpenStreetMap: ODbL 1.0" : "OpenStreetMap: ODbL 1.0", state: r,
    }),
  };
  function inspect(cx, cy) {
    const r = stage.renderer.domElement.getBoundingClientRect();
    v2.set(((cx - r.left) / r.width) * 2 - 1, -((cy - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(v2, stage.camera);
    // the moving ones answer for themselves (their meshes move every frame): the nearest of them, if nearer than the rest
    const moving = Object.keys(movingCard).filter(id => layers.isOn(id)).map(id => ({ id, hit: layers.get(id)?.actions.onRay?.(ray.ray) }))
      .filter(m => m.hit).sort((a, b) => a.hit.distance - b.hit.distance)[0];
    const objs = layers.ids.filter(id => layers.isOn(id) && !movingCard[id]).map(id => stage.scene.getObjectByName(id)).filter(o => o && o.visible);
    const hits = ray.intersectObjects(objs, true).filter(h => h.object.visible);
    if (moving && (!hits.length || moving.hit.distance <= hits[0].distance)) return movingCard[moving.id](moving.hit.record);
    if (!hits.length) return null;
    let o = hits[0].object;
    while (o.parent && !layers.ids.includes(o.name)) o = o.parent;
    return { what: layers.label(o.name), id: hits[0].object.name, source: MAP, licence: MAP_LICENCE };
  }
  function show(rec, cx, cy) {
    if (!rec) { card.style.display = "none"; return; }
    card.innerHTML = `<b>${esc(rec.what)}</b>` + (rec.id ? `<div>${esc(rec.id)}</div>` : "") +
      (rec.speed ? `<div>speed ${esc(rec.speed)}${rec.waiting ? `, waiting for ${esc(rec.waiting)}` : ""}</div>` : "") +
      (rec.detail ? `<div>${esc(rec.detail)}</div>` : "") +
      `<div style="color:#56636c;margin-top:2px">source: ${esc(rec.source)}</div>` + (rec.licence ? `<div style="color:#56636c">licence: ${esc(rec.licence)}</div>` : "");
    card.style.left = `${Math.min(cx + 14, innerWidth - 350)}px`;
    card.style.top = `${Math.min(cy + 14, innerHeight - 130)}px`;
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

  return {
    inspect,
    show: (cx, cy) => { const rec = inspect(cx, cy); show(rec, cx, cy); return rec; },
    switches: () => [...boxes.keys()],
    set,
  };
}
