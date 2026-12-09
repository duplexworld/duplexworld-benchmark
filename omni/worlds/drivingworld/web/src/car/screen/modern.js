//the car's big screen drawn like a real modern car's (?upgrade=screen, src/core/upgrades.js), the same
// controls and the same information as src/car/bigscreen.js, only the look: a calm light theme by day and a dark one at
// night with one accent (a blue), an icon dock along the bottom instead of the text tiles, a large turn card with a real
// arrow and the street, a clean arrival card, a speed and speed-limit block as a car's cluster has them, the panels as
// cards with segmented choices, toggles and sliders, the tool results as a tidy list, and the map in NYC World's walk
// map style (src/car/screen/mapstyle.js).
//
// Learned from (the guidance, not any maker's screens): Apple's CarPlay Human Interface Guidelines and Google's Design
// for Driving (Android for Cars) guidelines: few colours with one accent, large touch targets, glanceable type, icons
// with short words, the next turn first. No maker's logos, layout or trade dress copied. Icons: Material Symbols
// (Apache 2.0) and Tabler Icons (MIT), src/car/screen/icons.js. Type: the machine's own sans (Inter where installed),
// nothing downloaded.
//
//modernLayout(controls, s, K) -> the same controls, a few moved (the -/+ pairs at the ends of a slider)
//paintModern(canvas, s, controls, K) -> controls K: bigscreen.js's regions and constants
import { ICONS } from "./icons.js";
import { SCREEN_MAP } from "./mapstyle.js";
import { pretty } from "../basemap.js";

const FONT = `Inter, Roboto, "Helvetica Neue", Arial, sans-serif`;
const fnt = (px, w = 500) => `${w} ${px}px ${FONT}`;
const THEME = {
  day: { bg: "#e9ecf0", surface: "#f6f7f9", card: "#ffffff", edge: "#e1e5ea", shadow: "rgba(30,40,60,0.10)", ink: "#1b1e23", dim: "#5f6670", faint: "#a3a9b1",
    ctl: "#eef1f5", track: "#e6e9ee", knob: "#ffffff", accent: "#1a73e8", accentInk: "#ffffff", accentSoft: "#e3edfd", turn: "#1557b0", turnInk: "#ffffff",
    ok: "#188038", warn: "#f9ab00", warnInk: "#202124", dock: "#ffffff", sign: "#ffffff", signInk: "#111111" },
  night: { bg: "#0b0d10", surface: "#111418", card: "#1a1e23", edge: "#262b31", shadow: "rgba(0,0,0,0.35)", ink: "#eceff3", dim: "#9aa3ad", faint: "#59626c",
    ctl: "#242a31", track: "#20252b", knob: "#3a424b", accent: "#5b9cf6", accentInk: "#0b0d10", accentSoft: "#1c2a42", turn: "#1b3a6b", turnInk: "#ffffff",
    ok: "#5bb974", warn: "#fcc934", warnInk: "#202124", dock: "#101317", sign: "#f2f2f2", signInk: "#111111" },
};
const TT = { green: "#2fcf62", blue: "#3b7bff", amber: "#ffb000", red: "#ff3b30" };
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// ---- the layout: only the stepped settings move, their - and + to the ends of a slider (same tools, same arguments) ----
const SLIDERS = {
  "climate-fan": { lo: 0, hi: 7, of: s => s.climate?.fan ?? 0 },
  "lights-ambient": { lo: 0, hi: 10, of: s => s.lights?.ambient?.level ?? 3 },
  "wipers-interval": { lo: 2, hi: 12, of: s => s.wipers?.intervalS ?? 6 },
  "settings-brightness": { lo: 1, hi: 10, of: s => s.display?.brightness ?? 7 },
  "settings-instruments": { lo: 1, hi: 10, of: s => s.ctl?.dashBrightness ?? 7 },
  "media-volume": { lo: 0, hi: 30, of: s => s.media?.volume ?? 0 },
};
export function modernLayout(controls, s, K) {
  const [cx, , cw] = K.REGIONS.card, x0 = cx + 16, inner = cw - 32;
  const by = (id) => controls.find(c => c.id === id);
  const ends = (base, y, h, from = x0, to = x0 + inner) => {
    const d = by(`${base}-down`), u = by(`${base}-up`);
    if (d) d.rect = [from, y, h, h];
    if (u) u.rect = [to - h, y, h, h];
  };
  for (const base of Object.keys(SLIDERS)) {
    const d = by(`${base}-down`);
    if (!d) continue;
    const [, y, , h] = d.rect;
    if (base === "settings-instruments") { const hud = by("settings-hud"); if (hud) hud.rect = [x0, y, 172, h]; ends(base, y, h, x0 + 188); }
    else ends(base, y, h);
  }
  // (each side's temperature: its - and + round the number, the two sides side by side)
  const hw = (inner - 16) / 2;
  for (const [side, from] of [["driver", x0], ["passenger", x0 + hw + 16]]) {
    const d = by(`climate-${side}-down`), u = by(`climate-${side}-up`);
    if (d) d.rect = [from, d.rect[1], 64, 60];
    if (u) u.rect = [from + hw - 64, u.rect[1], 64, 60];
  }
  return controls;
}
// the slider's track between a pair's ends, or null
function sliderOf(controls, base) {
  const d = controls.find(c => c.id === `${base}-down`), u = controls.find(c => c.id === `${base}-up`);
  if (!d || !u) return null;
  return [d.rect[0] + d.rect[2] + 18, d.rect[1] + d.rect[3] / 2, u.rect[0] - 18 - (d.rect[0] + d.rect[2] + 18)];
}

// ---- drawing helpers ----------------------------------------------------------------------------------------------
function rrect(g, x, y, w, h, r) { r = Math.min(r, w / 2, h / 2); g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); }
function card(g, C, x, y, w, h, r = 18, fill = C.card) {
  g.fillStyle = C.shadow; rrect(g, x, y + 3, w, h, r); g.fill();
  g.fillStyle = fill; rrect(g, x, y, w, h, r); g.fill();
}
// a word too wide for its place: set a little smaller first, then cut at a word with an ellipsis (never "Webster .")
function fit(g, t, maxW) {
  if (g.measureText(t).width <= maxW) return t;
  const words = t.split(" ");
  while (words.length > 1 && g.measureText(`${words.join(" ")}…`).width > maxW) words.pop();
  let r = words.join(" ");
  while (r.length > 1 && g.measureText(`${r}…`).width > maxW) r = r.slice(0, -1);
  return `${r.replace(/[\s,.;:]+$/, "")}…`;
}
function txt(g, str, x, y, px, colour, align = "left", w = 500, maxW = 0) {
  g.font = fnt(px, w); g.fillStyle = colour; g.textAlign = align;
  let t = String(str ?? "");
  if (maxW) {
    for (let k = px; k > px * 0.8 && g.measureText(t).width > maxW; k--) g.font = fnt(k - 1, w);
    t = fit(g, t, maxW);
  }
  g.fillText(t, x, y);
  return g.measureText(t).width;
}
function wrap(g, str, maxW, px, w = 500) {
  g.font = fnt(px, w);
  const out = []; let line = "";
  for (const wd of String(str ?? "").split(/\s+/).filter(Boolean)) {
    const t = line ? `${line} ${wd}` : wd;
    if (g.measureText(t).width > maxW && line) { out.push(line); line = wd; } else line = t;
  }
  if (line) out.push(line);
  return out;
}
function lines(g, str, x, y, px, lh, colour, maxW, max, w = 500) {
  const ls = wrap(g, str, maxW, px, w);
  ls.slice(0, max).forEach((l, i) => txt(g, i === max - 1 && ls.length > max ? `${l}…` : l, x, y + i * lh, px, colour, "left", w, maxW));
  return Math.min(ls.length, max);
}
const PATHS = new Map();
function iconPaths(name) {
  if (!PATHS.has(name)) { const ic = ICONS[name]; PATHS.set(name, ic && typeof Path2D !== "undefined" ? { k: ic.k, p: ic.d.map(d => new Path2D(d)) } : null); }
  return PATHS.get(name);
}
// an icon centred on (x, y), size px across
function icon(g, name, x, y, size, colour) {
  const ic = iconPaths(name);
  if (!ic) return;
  g.save(); g.translate(x - size / 2, y - size / 2);
  if (ic.k === "m") { g.scale(size / 960, size / 960); g.translate(0, 960); g.fillStyle = colour; for (const p of ic.p) g.fill(p); }
  else { g.scale(size / 24, size / 24); g.strokeStyle = colour; g.lineWidth = 2; g.lineCap = "round"; g.lineJoin = "round"; for (const p of ic.p) g.stroke(p); }
  g.restore();
}
const sentence = l => String(l).toLowerCase().replace(/^./, c => c.toUpperCase()).replace(/\ba\/c\b/gi, "A/C");

// ---- the formats (as bigscreen.js writes them) ---------------------------------------------------------------------
const imperial = s => s.display?.units !== "metric";
const tempText = (s, c) => (s.display?.temperature === "F" ? `${Math.round(c * 9 / 5 + 32)}°` : `${(+c).toFixed(1)}°`);
const outsideText = (s, c) => (s.display?.temperature === "F" ? `${Math.round(c * 9 / 5 + 32)}°F` : `${Math.round(c)}°C`);
const distText = (s, m) => (imperial(s) ? (m >= 1000 ? `${(m / 1609.344).toFixed(1)} mi` : `${Math.round(m / 0.3048 / 10) * 10} ft`) : (m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 10) * 10} m`));
const longText = (s, miles) => (imperial(s) ? `${Math.round(miles)} mi` : `${Math.round(miles * 1.609344)} km`);
const clockText = h => { const hh = Math.floor(h) % 24, mm = Math.floor((h - Math.floor(h)) * 60); return `${hh}:${String(mm).padStart(2, "0")}`; };

// ---- the controls' looks ------------------------------------------------------------------------------------------
const DOCK = { nav: ["navigation", "Nav"], climate: ["mode_fan", "Climate"], lights: ["lightbulb", "Lights"], wipers: ["wiper", "Wipers"], locks: ["lock", "Doors"],
  media: ["music_note", "Media"], messages: ["chat", "Texts"], car: ["directions_car", "Car"], settings: ["settings", "Settings"], camera: ["videocam", "Camera"] };
// an icon (and a word) for a control, by its id
const ICON_OF = {
  "climate-ac": "ac_unit", "climate-auto": "hdr_auto", "climate-recirc": "autorenew", "climate-power": "power_settings_new", "climate-max-ac": "mode_cool",
  "climate-seat-driver": "seat_heat_left", "climate-seat-passenger": "seat_heat_right", "climate-vent-driver": "seat_vent_left", "climate-vent-passenger": "seat_vent_right",
  "climate-wheel-heat": "steering_wheel_heat", "climate-sync": "sync", "climate-defrost-front": "windshield_defrost_front", "climate-defrost-rear": "windshield_defrost_rear",
  "lights-fog": "foggy", "lights-rear-fog": "foggy", "lights-hazard": "warning", "lights-dome": "light", "lights-reading": "highlight", "lights-reading-right": "highlight",
  "wipers-once": "wiper", "wipers-wash": "water_drop", "locks-lock": "lock", "locks-unlock": "lock_open",
  "nav-route": "alt_route", "nav-cancel": "close", "nav-search": "search", "nav-along": "park",
  "car-state": "directions_car", "car-weather": "partly_cloudy_day", "car-fuel-flap": "local_gas_station", "car-boot-open": "luggage", "car-boot-shut": "luggage",
  "car-sunroof": "roofing", "car-blind": "blinds", "settings-hud": "speed", "messages-read": "mark_chat_read", "media-library": "library_music",
  "media-shuffle": "shuffle", "media-repeat": "repeat",
};
const WORD_OF = { "climate-seat-driver": "Seat L", "climate-seat-passenger": "Seat R", "climate-vent-driver": "Vent L", "climate-vent-passenger": "Vent R", "climate-wheel-heat": "Wheel",
  "climate-defrost-front": "Front defrost", "climate-defrost-rear": "Rear defrost", "climate-direction-defrost_and_floor": "Screen+feet", "lights-head-on": "Dipped",
  "lights-reading": "Map light L", "lights-reading-right": "Map light R", "settings-hud": "Head-up", "nav-route": "Route", "nav-cancel": "End", "nav-search": "Find Coit Tower",
  "nav-along": "Parks on the way", "car-state": "Read the car", "car-weather": "The weather", "messages-read": "Read new messages", "media-library": "Library" };
const SEGMENTS = [/^climate-direction-/, /^lights-head-/, /^wipers-(off|auto|intermittent|low|high)$/, /^settings-(imperial|metric)$/, /^settings-(celsius|fahrenheit)$/,
  /^settings-night-/, /^locks-(lock|unlock)$/, /^mirrors-/, /^window-(driver|passenger|rear_left|rear_right|all)-/, /^media-station-/];
const segOf = id => { for (const re of SEGMENTS) if (re.test(id)) return re.source + (re.source.startsWith("^window") ? id.split("-")[1] : ""); return null; };
const STEP = /-(up|down)$/;

function button(g, C, [x, y, w, h], label, ic, on, opts = {}) {
  const r = Math.min(14, h / 2.6);
  g.fillStyle = on ? C.accent : (opts.fill || C.ctl); rrect(g, x, y, w, h, r); g.fill();
  const fg = on ? C.accentInk : C.ink, px = opts.px || (h >= 60 ? 24 : 22);
  if (opts.stack && ic) {   // (a tall narrow tile: the icon over its word)
    icon(g, ic, x + w / 2, y + h * 0.36, Math.min(30, h * 0.5), fg);
    txt(g, label, x + w / 2, y + h - 9, 16, fg, "center", 600, w - 8);
    return;
  }
  g.font = fnt(px, 600);
  const tw = Math.min(g.measureText(label).width, w - 16), isz = Math.min(28, h * 0.52), withIcon = ic && tw + isz + 10 <= w - 20;
  const total = tw + (withIcon ? isz + 10 : 0), sx = x + (w - total) / 2;
  if (withIcon) icon(g, ic, sx + isz / 2, y + h / 2, isz, fg);
  txt(g, label, withIcon ? sx + isz + 10 : x + w / 2, y + h / 2 + px * 0.36, px, fg, withIcon ? "left" : "center", 600, w - 16);
}
function roundIcon(g, C, [x, y, w, h], ic, on, size = 30, fill = null) {
  const r = Math.min(w, h) / 2;
  g.fillStyle = on ? C.accent : (fill || C.ctl); g.beginPath(); g.arc(x + w / 2, y + h / 2, r, 0, Math.PI * 2); g.fill();
  icon(g, ic, x + w / 2, y + h / 2, size, on ? C.accentInk : C.ink);
}
function levelDots(g, C, x, y, level, of, on) {
  for (let k = 0; k < of; k++) { g.fillStyle = k < level ? (on ? C.accentInk : C.accent) : (on ? "rgba(255,255,255,0.35)" : C.faint); g.beginPath(); g.arc(x + (k - (of - 1) / 2) * 11, y, 3.5, 0, Math.PI * 2); g.fill(); }
}

function paintCtl(g, c, C, s) {
  const [x, y, w, h] = c.rect, id = c.id, on = c.on === true, cl = s.climate || {};
  if (w <= 0 || h <= 0) return;
  if (id.startsWith("route-")) { if (on) { g.fillStyle = C.accentSoft; rrect(g, x + 8, y, w - 16, h, 12); g.fill(); g.fillStyle = C.accent; rrect(g, x + 8, y + 8, 5, h - 16, 3); g.fill(); } return; }
  if (id.startsWith("tile-")) {
    const p = id.slice(5), [ic, word] = DOCK[p] || ["settings", p];
    if (on) { g.fillStyle = C.accentSoft; rrect(g, x + 2, y + 4, w - 4, h - 8, 16); g.fill(); }
    icon(g, ic, x + w / 2, y + 40, 34, on ? C.accent : C.ink);
    txt(g, word, x + w / 2, y + 86, 15, on ? C.accent : C.dim, "center", 600, w - 2);
    if (p === "messages") { const n = (s.inbox || []).filter(m => !m.read).length; if (n) { g.fillStyle = "#d93025"; g.beginPath(); g.arc(x + w / 2 + 18, y + 22, 11, 0, Math.PI * 2); g.fill(); txt(g, String(n), x + w / 2 + 18, y + 28, 15, "#fff", "center", 700); } }
    return;
  }
  if (id === "bar-seat-driver" || id === "bar-seat-passenger") {
    const lv = cl.seatHeat?.[id.endsWith("driver") ? "driver" : "passenger"] ?? 0;
    if (on) { g.fillStyle = C.accentSoft; rrect(g, x + 2, y + 4, w - 4, h - 8, 16); g.fill(); }
    icon(g, id.endsWith("driver") ? "seat_heat_left" : "seat_heat_right", x + w / 2, y + 42, 36, lv ? "#e8710a" : C.ink);
    levelDots(g, C, x + w / 2, y + 84, lv, 3, false);
    return;
  }
  if (id === "bar-fan" || id === "bar-defrost-front" || id === "bar-defrost-rear") {
    if (on) { g.fillStyle = C.accentSoft; rrect(g, x + 2, y + 4, w - 4, h - 8, 16); g.fill(); }
    const ic = id === "bar-fan" ? "mode_fan" : id === "bar-defrost-front" ? "windshield_defrost_front" : "windshield_defrost_rear";
    icon(g, ic, x + w / 2, y + 42, 36, on ? C.accent : C.ink);
    txt(g, id === "bar-fan" ? (cl.auto ? "Auto" : `Fan ${cl.fan ?? 0}`) : id === "bar-defrost-front" ? "Front" : "Rear", x + w / 2, y + 88, 15, on ? C.accent : C.dim, "center", 600, w - 4);
    return;
  }
  if (/^bar-(driver|passenger|volume)-(up|down)$/.test(id)) {
    const up = id.endsWith("up"), vol = id.startsWith("bar-volume");
    g.fillStyle = C.ctl; rrect(g, x + 4, y + 22, w - 8, h - 44, 14); g.fill();
    icon(g, vol ? (up ? "volume_up" : "remove") : (up ? "add" : "remove"), x + w / 2, y + h / 2, vol && up ? 26 : 30, C.ink);
    return;
  }
  if (id === "close") { roundIcon(g, C, [x + 4, y, 48, 48], "close", false, 28); return; }
  if (id === "strip-prev" || id === "media-prev") { roundIcon(g, C, [x + w / 2 - h / 2, y, h, h], "skip_previous", false, 30, "transparent"); return; }
  if (id === "strip-next" || id === "media-next") { roundIcon(g, C, [x + w / 2 - h / 2, y, h, h], "skip_next", false, 30, "transparent"); return; }
  if (id === "strip-play" || id === "media-play" || id === "media-pause") { roundIcon(g, C, [x + w / 2 - h / 2, y, h, h], s.media?.playing ? "pause" : "play_arrow", true, 32); return; }
  if (id === "media-shuffle" || id === "media-repeat") {
    if (on) { g.fillStyle = C.accentSoft; rrect(g, x + w / 2 - 34, y, 68, h, h / 2); g.fill(); }
    icon(g, id === "media-repeat" && s.media?.repeat === "one" ? "repeat_one" : ICON_OF[id], x + w / 2, y + h / 2, 30, on ? C.accent : C.dim);
    return;
  }
  const seg = segOf(id);
  if (seg) {
    if (on) { g.fillStyle = C.knob; rrect(g, x + 2, y + 2, w - 4, h - 4, 12); g.fill(); g.strokeStyle = C.edge; g.lineWidth = 1.5; g.stroke(); }
    const word = WORD_OF[id] || (id.startsWith("media-station-") ? c.label.toLowerCase().replace(/\b\w/g, q => q.toUpperCase()) : sentence(c.label));
    txt(g, word, x + w / 2, y + h / 2 + 8, w < 110 ? 20 : 22, on ? C.accent : C.dim, "center", on ? 700 : 600, w - 10);
    return;
  }
  if (STEP.test(id)) { roundIcon(g, C, c.rect, id.endsWith("up") ? "add" : "remove", false, 30); return; }
  if (id.startsWith("nav-place-")) {
    g.fillStyle = on ? C.accentSoft : C.ctl; rrect(g, x, y, w, h, 12); g.fill();
    icon(g, "location_on", x + 26, y + h / 2, 24, on ? C.accent : C.dim);
    txt(g, c.label, x + 50, y + h / 2 + 8, 22, on ? C.accent : C.ink, "left", 600, w - 64);
    return;
  }
  if (id.startsWith("media-track-")) {
    if (on) { g.fillStyle = C.accentSoft; rrect(g, x, y, w, h, 10); g.fill(); }
    icon(g, on && s.media?.playing ? "volume_up" : "music_note", x + 22, y + h / 2, 22, on ? C.accent : C.faint);
    txt(g, c.label, x + 44, y + h / 2 + 8, 21, on ? C.accent : C.ink, "left", on ? 700 : 500, w - 56);
    return;
  }
  const ic = ICON_OF[id], word = WORD_OF[id] || sentence(c.label);
  const narrow = w < 120 && h >= 56 && ic;
  button(g, C, c.rect, word, ic, on, { stack: narrow });
  // (a seat's level, 1 to 3, in the tile's corner)
  if (/^climate-(seat|vent)-/.test(id)) { const k = id.includes("seat") ? "seatHeat" : "seatVent", lv = cl[k]?.[id.endsWith("driver") ? "driver" : "passenger"] ?? 0; if (lv) txt(g, String(lv), x + w - 10, y + 20, 16, on ? C.accentInk : C.accent, "right", 700); }
}

// a slider's track and its level (the - and + at its ends are the controls)
function slider(g, C, tr, lo, hi, v, label) {
  if (!tr) return;
  const [x, y, w] = tr, f = clamp((v - lo) / Math.max(1, hi - lo), 0, 1);
  g.fillStyle = C.track; rrect(g, x, y - 7, w, 14, 7); g.fill();
  g.fillStyle = C.accent; rrect(g, x, y - 7, Math.max(14, w * f), 14, 7); g.fill();
  g.fillStyle = C.knob; g.beginPath(); g.arc(x + Math.max(7, w * f), y, 15, 0, Math.PI * 2); g.fill();
  g.strokeStyle = C.accent; g.lineWidth = 3; g.stroke();
  if (label) txt(g, label, x + w / 2, y - 24, 20, C.dim, "center", 600);
}

// ---- the parts of the screen ----------------------------------------------------------------------------------------
function paintStrip(g, s, C, K) {
  const [, , sw, sh] = K.REGIONS.strip, T = s.telltales || {}, c = s.car || {};
  g.fillStyle = C.surface; g.fillRect(0, 0, sw, sh);
  g.fillStyle = C.edge; g.fillRect(sw - 1, 0, 1, sh);
  // the tell-tales, each in its own fixed slot (FMVSS 101's colours, as before)
  const slot = k => 30 + k * 48, ty = 34;
  const arrowTT = (x, dir, col) => { g.save(); g.translate(x, ty); g.scale(dir === "left" ? -1 : 1, 1); g.fillStyle = col; g.beginPath(); g.moveTo(-14, -6); g.lineTo(0, -6); g.lineTo(0, -14); g.lineTo(15, 0); g.lineTo(0, 14); g.lineTo(0, 6); g.lineTo(-14, 6); g.closePath(); g.fill(); g.restore(); };
  arrowTT(slot(0), "left", (T.left || T.hazard) && T.flash ? TT.green : C.edge);
  arrowTT(slot(7), "right", (T.right || T.hazard) && T.flash ? TT.green : C.edge);
  if (T.head) icon(g, "light_mode", slot(1), ty, 30, TT.green);
  if (T.high) icon(g, "highlight", slot(2), ty, 30, TT.blue);
  if (T.fogFront) icon(g, "foggy", slot(3), ty, 30, TT.green);
  if (T.parkBrake ?? T.parked) { g.strokeStyle = TT.red; g.lineWidth = 3; g.beginPath(); g.arc(slot(4), ty, 16, 0, Math.PI * 2); g.stroke(); txt(g, "P", slot(4), ty + 7, 20, TT.red, "center", 800); }
  if (T.lowFuel) icon(g, "local_gas_station", slot(5), ty, 30, TT.amber);
  if (T.defrostRear) icon(g, "windshield_defrost_rear", slot(6), ty, 30, TT.amber);
  // the gear (the one in use in a pill), the clock
  const gear = c.gear ?? "P";
  ["P", "R", "N", "D"].forEach((l, i) => {
    const x = 42 + i * 52;
    if (l === gear) { g.fillStyle = C.ink; rrect(g, x - 22, 78, 44, 50, 12); g.fill(); }
    txt(g, l, x, 118, 34, l === gear ? C.surface : C.faint, "center", 700);
  });
  if (Number.isFinite(s.clockHour)) txt(g, clockText(s.clockHour), sw - 22, 116, 34, C.dim, "right", 600);
  // the speed and its unit
  const metric = !imperial(s), v = (c.speedMph ?? 0) * (metric ? 1.609344 : 1);
  txt(g, String(Math.round(v)), sw / 2, 282, 150, C.ink, "center", 600);
  txt(g, metric ? "km/h" : "mph", sw / 2, 322, 28, C.dim, "center", 600);
  // the speed limit (the US sign), the range and outside (or the trip, the tyres: the wheel's MENU)
  if (c.limitMph && c.limitShown !== false) {
    g.fillStyle = C.shadow; rrect(g, 26, 352, 100, 128, 10); g.fill();
    g.fillStyle = C.sign; rrect(g, 24, 348, 100, 128, 10); g.fill(); g.strokeStyle = C.signInk; g.lineWidth = 3.5; rrect(g, 30, 354, 88, 116, 7); g.stroke();
    txt(g, "SPEED", 74, 382, 17, C.signInk, "center", 700); txt(g, "LIMIT", 74, 401, 17, C.signInk, "center", 700);
    txt(g, String(Math.round(c.limitMph * (metric ? 1.609344 : 1) / (metric ? 10 : 1)) * (metric ? 10 : 1)), 74, 458, 50, C.signInk, "center", 700);
  }
  const page = s.cluster ?? 0, tyre = s.tyres || {};
  const [a, al, ai, b, bl, bi] = page === 1 ? [imperial(s) ? `${(s.tripMiles ?? 0).toFixed(1)} mi` : `${((s.tripMiles ?? 0) * 1.609344).toFixed(1)} km`, "trip", "alt_route", longText(s, s.odometerMiles ?? 0), "odometer", "speed"]
    : page === 2 ? [`${tyre.fl ?? 0} ${tyre.fr ?? 0}`, "tyres front, psi", "tire_repair", `${tyre.rl ?? 0} ${tyre.rr ?? 0}`, "tyres rear, psi", "tire_repair"]
    : [longText(s, s.rangeMiles ?? 0), s.rangeLabel ?? "range", s.rangeLabel ? "power_settings_new" : "local_gas_station", outsideText(s, s.outsideC ?? 0), s.weatherWord ? `outside, ${s.weatherWord}` : "outside", "thermostat"];   // (rangeLabel: CA T5's battery)
  icon(g, ai, 162, 378, 26, C.dim); txt(g, a, 184, 390, 38, C.ink, "left", 600, sw - 196); txt(g, al, 184, 416, 20, C.dim, "left", 500);
  icon(g, bi, 162, 450, 26, C.dim); txt(g, b, 184, 462, 38, C.ink, "left", 600, sw - 196); txt(g, bl, 184, 488, 20, C.dim, "left", 500);
  // the street, written as a map writes it; what is playing
  if (c.street) txt(g, pretty(c.street), 24, 532, 28, C.ink, "left", 600, sw - 40);
  const md = s.media || {};
  if (md.title) { icon(g, "music_note", 34, 562, 22, md.playing ? C.accent : C.faint); txt(g, md.title, 52, 570, 22, md.playing ? C.ink : C.dim, "left", 500, sw - 70); }
}

function paintMap(g, s, C, panel, K, night) {
  const [mx, my, mw, mh] = K.REGIONS.map, m = s.map || {}, car = s.car || {}, P = SCREEN_MAP[night ? "night" : "day"];
  g.save(); g.beginPath(); g.rect(mx, my, mw, mh); g.clip();
  g.fillStyle = P.land; g.fillRect(mx, my, mw, mh);
  const k = 2.3, ox = panel === "map" ? mx + mw * 0.5 : mx + (K.TURN_SMALL[0] - mx) * 0.5, oy = my + mh * 0.6;
  const px = x => ox + (x - (car.x ?? 0)) * k, pz = z => oy + (z - (car.z ?? 0)) * k;
  const view = { cx: car.x ?? 0, cz: car.z ?? 0, k, ox, oy, x0: mx, y0: my, w: mw, h: mh };
  const base = m.base ? m.base.draw(g, view, night, P) : null;
  g.lineCap = "round"; g.lineJoin = "round";
  const line = (pts, w, colour) => { g.strokeStyle = colour; g.lineWidth = w; g.beginPath(); pts.forEach(([x, z], i) => (i ? g.lineTo(px(x), pz(z)) : g.moveTo(px(x), pz(z)))); g.stroke(); };
  if (!base) for (const l of m.links || []) { line(l.pts, Math.max(4, l.lanes * 3.3 * k) + 3, P.streetEdge); line(l.pts, Math.max(3, l.lanes * 3.3 * k), P.street); }
  // the other routes offered (grey), the lanes the car may use (a pale band), the route (a strong blue line)
  for (const o of m.options || []) { line(o.pts, 10, P.halo); line(o.pts, 7, P.option); }
  g.save(); g.globalAlpha = 0.35; g.lineCap = "butt";
  for (const r of m.ribbon || []) line(r.pts, Math.max(10, r.widthM * k), P.route);
  g.restore();
  if (m.route?.length) { line(m.route, 14, P.routeEdge); line(m.route, 9, P.route); }
  if (base) m.base.labels(g, view, night, fnt(15, 600), 24, { palette: P, upper: true, spacing: "1px" });
  // the destination, a red pin (NYC World's pin), its point on the place
  if (m.dest) {
    const x = px(m.dest[0]), y = pz(m.dest[1]), r = 15;
    g.fillStyle = "rgba(0,0,0,0.18)"; g.beginPath(); g.ellipse(x, y, 8, 3.5, 0, 0, Math.PI * 2); g.fill();
    g.beginPath(); g.moveTo(x, y); g.bezierCurveTo(x - r * 0.35, y - r * 0.9, x - r, y - r * 1.4, x - r, y - r * 2.2); g.arc(x, y - r * 2.2, r, Math.PI, 0); g.bezierCurveTo(x + r, y - r * 1.4, x + r * 0.35, y - r * 0.9, x, y); g.closePath();
    g.fillStyle = P.pin; g.fill(); g.strokeStyle = P.pinEdge; g.lineWidth = 1.5; g.stroke();
    g.fillStyle = P.pinHole; g.beginPath(); g.arc(x, y - r * 2.2, r * 0.38, 0, Math.PI * 2); g.fill();
  }
  // the car, a blue arrow puck pointing where it heads
  g.save(); g.translate(ox, oy);
  g.fillStyle = P.puck; g.globalAlpha = 0.18; g.beginPath(); g.arc(0, 0, 34, 0, Math.PI * 2); g.fill(); g.globalAlpha = 1;
  g.fillStyle = "#ffffff"; g.beginPath(); g.arc(0, 0, 21, 0, Math.PI * 2); g.fill();
  g.fillStyle = P.puck; g.beginPath(); g.arc(0, 0, 18, 0, Math.PI * 2); g.fill();
  g.rotate((car.heading ?? 0) * Math.PI / 180);
  g.fillStyle = "#ffffff"; g.beginPath(); g.moveTo(0, -12); g.lineTo(9, 10); g.lineTo(0, 5); g.lineTo(-9, 10); g.closePath(); g.fill();
  g.restore();
  // the tell-tales the controls add, as small chips over the map's top left (their colours as before)
  const T = s.telltales || {}, badges = [];
  if (T.autoHold) badges.push(["AUTO HOLD", TT.green]);
  if (T.cruise != null) badges.push([`${T.cruise ? `CRUISE ${Math.round(T.cruise * (imperial(s) ? 1 : 1.609344))}` : "CRUISE"} ${"|".repeat(T.cruiseGap ?? 3)}`, T.cruise ? TT.green : C.dim]);
  if (T.laneKeep) badges.push(["LANE", TT.green]);
  if (T.tractionOff) badges.push(["TCS OFF", TT.amber]);
  if (T.rearFog) badges.push(["REAR FOG", TT.amber]);
  if (T.bonnet) badges.push(["BONNET OPEN", TT.red]);
  if (T.boot) badges.push(["BOOT OPEN", TT.red]);
  if (T.fuelCapOff) badges.push([T.pumping ? "FUELLING" : "FUEL CAP OFF", TT.amber]); else if (T.fuelOpen) badges.push(["FUEL FLAP", TT.amber]);
  if (T.hud) badges.push(["HUD", C.accent]);
  if (T.driveMode && T.driveMode !== "comfort") badges.push([T.driveMode.toUpperCase(), C.accent]);
  let bx = mx + 12;
  for (const [label, colour] of badges) {
    g.font = fnt(18, 700); const w = g.measureText(label).width + 40;
    card(g, C, bx, my + 12, w, 36, 18);
    g.fillStyle = colour; g.beginPath(); g.arc(bx + 18, my + 30, 6, 0, Math.PI * 2); g.fill();
    txt(g, label, bx + 30, my + 37, 18, C.ink, "left", 700); bx += w + 8;
  }
  // north (the map is drawn north up) at the map's bottom left, the credit beside it (at the right with no panel open:
  // with one, the smaller arrival card has the map's bottom right)
  const nx = mx + 36, ny = my + mh - 40;
  card(g, C, nx - 22, ny - 22, 44, 44, 22);
  g.fillStyle = "#ea4335"; g.beginPath(); g.moveTo(nx, ny - 15); g.lineTo(nx + 6, ny); g.lineTo(nx - 6, ny); g.closePath(); g.fill();
  g.fillStyle = C.faint; g.beginPath(); g.moveTo(nx, ny + 15); g.lineTo(nx + 6, ny); g.lineTo(nx - 6, ny); g.closePath(); g.fill();
  txt(g, "N", nx, ny - 26, 14, C.dim, "center", 700);
  g.font = fnt(14, 500); const cw2 = g.measureText("© OpenStreetMap contributors").width + 16;
  const crx = panel === "map" ? mx + mw - cw2 - 8 : mx + 72;
  g.fillStyle = night ? "rgba(17,20,24,0.75)" : "rgba(255,255,255,0.8)"; rrect(g, crx, my + mh - 30, cw2, 22, 6); g.fill();
  txt(g, "© OpenStreetMap contributors", crx + 8, my + mh - 14, 14, C.dim, "left", 500);
  g.restore();
}

// the turn's arrow, a Material Symbols arrow by the turn's kind
const TURN_ICON = { left: "turn_left", right: "turn_right", keep_left: "fork_left", keep_right: "fork_right", "u-turn": "u_turn_left", exit: "fork_right", merge: "merge", continue: "straight" };
const nice = t => String(t || "").replace(/\s+([.,;:])/g, "$1").replace(/^./, c => c.toUpperCase());

function paintSide(g, s, C, panel, K) {
  const m = s.map || {}, n = s.nav || {}, big = panel === "map";
  const [sx, , sw2, sh2] = K.REGIONS.side;
  if (big) { g.fillStyle = C.surface; g.fillRect(sx, 0, sw2, sh2); g.fillStyle = C.edge; g.fillRect(sx, 0, 1, sh2); }
  // the next turn: a filled card, the arrow, the distance, the street
  const [tx, ty, tw, th] = big ? K.TURN_BOX : K.TURN_SMALL, f = big ? 1 : 0.62;
  if (n.active && n.arrived) {
    card(g, C, tx, ty, tw, th, 18, C.ok);
    icon(g, "flag", tx + 64 * f, ty + th / 2, 72 * f, "#ffffff");
    txt(g, "You have arrived", tx + 120 * f, ty + 62 * f, 40 * f, "#ffffff", "left", 700, tw - 130 * f);
    txt(g, n.destination || "", tx + 120 * f, ty + 104 * f, 28 * f, "rgba(255,255,255,0.9)", "left", 500, tw - 130 * f);
  } else if (n.active && n.next) {
    card(g, C, tx, ty, tw, th, 18, C.turn);
    const t = n.next.type, ic = TURN_ICON[t] || "straight";
    icon(g, ic, tx + 66 * f, ty + (big ? 66 : th / 2 + 2), 104 * f, C.turnInk);
    const slow = big && n.traffic?.slow;   // (the traffic note under the words: the words a little higher)
    txt(g, distText(s, n.next.inM ?? 0), tx + 140 * f, ty + (big ? (slow ? 58 : 64) : 48), big ? 56 : 40, C.turnInk, "left", 700, tw - 150 * f);
    if (big) txt(g, nice(n.next.text), tx + 140, ty + (slow ? 96 : 104), 28, "rgba(255,255,255,0.88)", "left", 500, tw - 154);
    else lines(g, nice(n.next.text), tx + 140 * f, ty + 76, 20, 23, "rgba(255,255,255,0.9)", tw - 140 * f - 10, 2, 500);
    if (n.traffic?.slow && big) {
      g.fillStyle = C.warn; rrect(g, tx + 140, ty + 110, tw - 154, 32, 16); g.fill();
      icon(g, "traffic", tx + 160, ty + 126, 20, C.warnInk);
      txt(g, `Slow traffic in ${distText(s, n.traffic.inM ?? 0)}`, tx + 176, ty + 134, 20, C.warnInk, "left", 700, tw - 200);
    }
  } else {
    card(g, C, tx, ty, tw, th, 18);
    icon(g, "navigation", tx + 54 * f, ty + th / 2, 44 * f, C.faint);
    txt(g, "No destination", tx + 96 * f, ty + th / 2 + 12 * f, 34 * f, C.dim, "left", 600);
  }
  // the routes card's ground and title (its rows are controls, their words painted after them)
  if (big && (n.options || []).length && n.active && !n.arrived) {
    const [rx, ry, rw] = K.ROUTES;
    card(g, C, rx, ry, rw, 52 + n.options.length * 54, 18);
    txt(g, "Routes", rx + 20, ry + 32, 20, C.dim, "left", 700);
  }
  // the lane guidance before a turn: which lanes go where, the ones to be in bright
  const gd = m.guidance;
  if (gd && n.active && !n.arrived) {
    const [gx, gy, gw, gh] = big ? K.GUIDE : [K.TURN_SMALL[0], K.TURN_SMALL[1] + K.TURN_SMALL[3] + 8, K.TURN_SMALL[2], 96], lanes = [...gd.lanes].reverse();
    card(g, C, gx, gy, gw, gh, 18);
    const cw = Math.min(70, (gw - 24) / lanes.length), x0 = gx + (gw - cw * lanes.length) / 2;
    lanes.forEach((l, i) => {
      const cx = x0 + cw * i + cw / 2, cy = gy + gh / 2 - 6;
      if (l.use) { g.fillStyle = C.accentSoft; rrect(g, cx - cw / 2 + 4, gy + 8, cw - 8, gh - 16, 10); g.fill(); }
      if (i) { g.strokeStyle = C.edge; g.lineWidth = 2; g.setLineDash([6, 6]); g.beginPath(); g.moveTo(cx - cw / 2, gy + 12); g.lineTo(cx - cw / 2, gy + gh - 12); g.stroke(); g.setLineDash([]); }
      for (const kind of l.kinds) icon(g, kind === "left" ? "turn_left" : kind === "right" ? "turn_right" : "straight", cx, cy + 4, 44, l.use ? C.accent : C.faint);
    });
    txt(g, gd.tagged ? "Lanes" : "Lanes, estimated", gx + gw - 14, gy + gh - 10, 15, C.dim, "right", 600);
  }
  // the arrival: the time, the minutes and the distance left
  if (n.active && !n.arrived) {
    const mins = Math.round(n.minutesLeft ?? 0), [bx, byy, bw, bh] = big ? K.ARRIVE_BOX : K.ARRIVE_SMALL;
    card(g, C, bx, byy, bw, bh, 18);
    const eta = Number.isFinite(s.clockHour) ? clockText(s.clockHour + mins / 60) : "";
    if (big) {
      const col = [[eta || "-", "arrival", C.ok], [`${mins} min`, "left", C.ink], [distText(s, n.remainingM ?? 0), "to go", C.ink]];
      col.forEach(([v, l, cc], i) => {
        const x = bx + 24 + i * (bw - 48) / 3;
        txt(g, v, x, byy + 52, 40, cc, "left", 700, (bw - 48) / 3 - 10); txt(g, l, x, byy + 82, 20, C.dim, "left", 500);
        if (i) { g.fillStyle = C.edge; g.fillRect(x - 14, byy + 20, 1.5, bh - 40); }
      });
    } else {
      txt(g, eta ? `${eta} arrival` : "arrival", bx + 18, byy + 40, 28, C.ok, "left", 700, bw - 36);
      txt(g, `${mins} min · ${distText(s, n.remainingM ?? 0)}`, bx + 18, byy + 74, 22, C.dim, "left", 500, bw - 36);
    }
  }
}

function paintRoutes(g, s, C, K) {
  const opts = s.nav?.options || [];
  if (!opts.length || !s.nav?.active || s.nav?.arrived) return;
  const [x, y, w] = K.ROUTES;
  opts.forEach((o, i) => {
    const ry = y + 44 + i * 54, on = !!o.chosen;
    const one = r => r === "no_freeways" ? "no freeways" : r === "other" ? "another way" : r;
    const name = [o.route, ...(o.also || [])].map(one).join(", ");
    const right = `${Math.round(o.minutes)} min · ${imperial(s) ? `${o.miles} mi` : `${o.km} km`}`;
    const rw = txt(g, right, x + w - 24, ry + 22, 22, on ? C.accent : C.ink, "right", 700);
    txt(g, nice(name), x + 26, ry + 22, 22, on ? C.accent : C.ink, "left", 700, w - 70 - rw);
    txt(g, `via ${(o.via || []).join(" and ")}`, x + 26, ry + 42, 17, C.dim, "left", 500, w - 52);
  });
}

// C10: what each reading tool last gave (a tap or the assistant's call), the answered ones as a tidy list
const REPLY_NAME = { get_route: "Route", search_place: "Place search", search_along_route: "Along the route", get_car_state: "The car", get_weather: "Weather" };
function results(g, s, C, names, x, y, w, maxY, head = true) {
  const done = names.filter(n => s.replies?.[n]);
  if (head) txt(g, "Latest results", x, y, 18, C.dim, "left", 700);
  if (!done.length) { txt(g, `Nothing asked yet: ${names.map(n => REPLY_NAME[n] || n).join(", ")}`, x, y + (head ? 30 : 0), 18, C.faint, "left", 500, w); return; }
  let yy = y + (head ? 30 : 0);
  for (const n of done) {
    if (yy > maxY) break;
    txt(g, REPLY_NAME[n] || n.replace(/_/g, " "), x, yy, 18, C.accent, "left", 700);
    const used = lines(g, s.replies[n].text, x, yy + 24, 19, 23, C.ink, w, Math.max(1, Math.min(3, Math.floor((maxY - yy) / 23))), 500);
    yy += 24 + used * 23 + 8;
  }
}

function paintCard(g, s, C, panel, controls, K) {
  const [cx, cy, cw, ch] = K.REGIONS.card, x0 = cx + 16, inner = cw - 32, Y = k => cy + 96 + k * 86;
  card(g, C, cx, cy, cw, ch, 22);
  txt(g, K.PANEL_TITLES[panel], x0 + 4, cy + 48, 30, C.ink, "left", 700);
  const label = (str, y, x = x0 + 4) => txt(g, str, x, y - 10, 19, C.dim, "left", 600);
  // the segmented choices' tracks, under their segments
  const groups = new Map();
  for (const c of controls) { const k = c.panel === panel ? segOf(c.id) : null; if (k) (groups.get(k) || groups.set(k, []).get(k)).push(c.rect); }
  for (const rs of groups.values()) {
    const xa = Math.min(...rs.map(r => r[0])), xb = Math.max(...rs.map(r => r[0] + r[2])), ya = Math.min(...rs.map(r => r[1])), yb = Math.max(...rs.map(r => r[1] + r[3]));
    g.fillStyle = C.track; rrect(g, xa - 4, ya - 4, xb - xa + 8, yb - ya + 8, 14); g.fill();
  }
  const cl = s.climate || {}, md = s.media || {};
  if (panel === "climate") {
    const hw = (inner - 16) / 2;
    label("Driver", Y(0)); label("Passenger", Y(0), x0 + hw + 20);
    txt(g, tempText(s, cl.setC?.driver ?? 21), x0 + hw / 2, Y(0) + 44, 38, C.ink, "center", 600);
    txt(g, tempText(s, cl.setC?.passenger ?? 21), x0 + hw + 16 + hw / 2, Y(0) + 44, 38, C.ink, "center", 600);
    txt(g, `Cabin ${tempText(s, s.cabinC ?? 0)}`, cx + cw - 84, cy + 46, 20, C.dim, "right", 600);
    slider(g, C, sliderOf(controls, "climate-fan"), 0, 7, cl.fan ?? 0, cl.auto ? "Fan auto" : `Fan ${cl.fan ?? 0} of 7`);
    label(`Air to the ${String(cl.direction || "face").replace(/_/g, " ")}`, Y(2));
    label(`Seats heat ${cl.seatHeat?.driver ?? 0} and ${cl.seatHeat?.passenger ?? 0} of 3`, Y(4));
  } else if (panel === "lights") {
    label(`Headlights ${s.lights?.headlights ?? "auto"}${s.lights?.on ? ", on now" : ""}`, Y(0));
    slider(g, C, sliderOf(controls, "lights-ambient"), 0, 10, s.lights?.ambient?.level ?? 3, `Ambient light ${s.lights?.ambient?.level ?? 3} of 10, ${s.lights?.ambient?.colour ?? "amber"}`);
  } else if (panel === "wipers") {
    const wp = s.wipers || {};
    label(`Wipers ${wp.mode ?? "off"}`, Y(0));
    slider(g, C, sliderOf(controls, "wipers-interval"), 2, 12, wp.intervalS ?? 6, `Pause between wipes ${wp.intervalS ?? 6} s`);
    label("Washer", Y(3));
  } else if (panel === "locks") {
    label(s.locked ? "Doors locked" : "Doors unlocked", Y(0) - 10);
    label(s.mirrorsFolded ? "Mirrors folded" : "Mirrors open", Y(1) + 4);
    K.WINDOWS.concat([["all", "All", null]]).forEach(([, name, key], k) => {
      const y = Y(2) + 10 + k * 64;
      txt(g, name, x0 + 4, y + 26, 24, C.ink, "left", 600); if (key) txt(g, `${s.windows?.[key] ?? 0}% open`, x0 + 4, y + 50, 18, C.dim, "left", 500);
    });
  } else if (panel === "media") {
    txt(g, K.ATTRIBUTION, x0 + 4, cy + ch - 8, 14, C.faint, "left", 500, cw - 40);
    const lib = s.replies?.list_music;
    if (lib) txt(g, `Library: ${lib.text}`, x0 + 4, cy + 76, 16, C.dim, "left", 500, inner - 160);
    const yb = cy + ch - 126;
    txt(g, `${md.shuffle ? "Shuffle" : ""}${md.repeat === "one" ? `${md.shuffle ? ", " : ""}repeat one` : md.repeat === "all" ? `${md.shuffle ? ", " : ""}repeat all` : ""}`, x0 + 4, yb - 10, 17, C.dim, "left", 600);
    txt(g, `Volume ${md.volume ?? 0}`, x0 + inner, yb - 10, 17, C.dim, "right", 600);
    slider(g, C, sliderOf(controls, "media-volume"), 0, 30, md.volume ?? 0, "");
  } else if (panel === "messages") {
    const inbox = s.inbox || [], sent = s.sent || [];
    let y = cy + 84;
    if (!inbox.length) txt(g, "No messages", x0 + 4, y + 10, 22, C.dim, "left", 600);
    for (const m of inbox.slice(-3)) {
      g.fillStyle = m.read ? C.ctl : C.accentSoft; rrect(g, x0, y, inner, 84, 14); g.fill();
      g.fillStyle = C.accent; g.beginPath(); g.arc(x0 + 34, y + 42, 22, 0, Math.PI * 2); g.fill();
      txt(g, String(m.from || "?").slice(0, 1).toUpperCase(), x0 + 34, y + 50, 22, C.accentInk, "center", 700);
      const nw = txt(g, m.from, x0 + 70, y + 32, 21, C.ink, "left", 700, inner - 200);
      if (!m.read) { g.fillStyle = "#d93025"; rrect(g, x0 + 78 + nw, y + 14, 50, 24, 12); g.fill(); txt(g, "NEW", x0 + 103 + nw, y + 32, 14, "#fff", "center", 700); }
      txt(g, m.text, x0 + 70, y + 64, 19, C.dim, "left", 500, inner - 86);
      y += 92;
    }
    if (sent.length) for (const m of sent.slice(-2)) {
      g.font = fnt(18, 500); const t = `To ${m.to}: ${m.text}`, w = Math.min(inner - 60, g.measureText(t).width + 28);
      g.fillStyle = C.accent; rrect(g, x0 + inner - w, y + 4, w, 36, 18); g.fill(); txt(g, t, x0 + inner - w + 14, y + 28, 18, C.accentInk, "left", 500, w - 28); y += 44;
    }
    txt(g, "Replies by voice, through the assistant. No phone calls.", x0 + 4, cy + ch - 150, 16, C.faint, "left", 500, inner);
  } else if (panel === "nav") {
    results(g, s, C, ["get_route", "search_place", "search_along_route"], x0 + 4, cy + 466, inner - 8, cy + ch - 20);
  } else if (panel === "car") {
    results(g, s, C, ["get_car_state", "get_weather"], x0 + 4, cy + 156, inner - 8, cy + 214, false);
    // the tyres' pressures round the car seen from above (amber under the warning, FMVSS 138)
    const t = s.tyres || {}, ox = cx + cw / 2, oy = cy + 318, warn = (t.placardPsi ?? 35) * 0.75;
    g.fillStyle = C.ctl; rrect(g, ox - 40, oy - 88, 80, 176, 30); g.fill(); g.strokeStyle = C.faint; g.lineWidth = 2.5; g.stroke();
    g.fillStyle = C.track; rrect(g, ox - 30, oy - 50, 60, 26, 8); g.fill(); rrect(g, ox - 30, oy + 38, 60, 20, 8); g.fill();
    for (const [kk, dx, dy] of /** @type {[string, number, number][]} */ ([["fl", -1, -1], ["fr", 1, -1], ["rl", -1, 1], ["rr", 1, 1]])) {
      g.fillStyle = C.ink; rrect(g, ox + dx * 44 - 8, oy + dy * 52 - 18, 16, 36, 5); g.fill();
      const low = (t[kk] ?? 0) < warn;
      txt(g, `${t[kk] ?? 0}`, ox + dx * 120, oy + dy * 52 + 12, 34, low ? "#e37400" : C.ink, "center", 700);
    }
    txt(g, "psi", ox, oy + 12, 18, C.dim, "center", 600);
    const rows = [["Range", longText(s, s.rangeMiles ?? 0)], ["Odometer", longText(s, s.odometerMiles ?? 0)], ["Trip", imperial(s) ? `${(s.tripMiles ?? 0).toFixed(1)} mi` : `${((s.tripMiles ?? 0) * 1.609344).toFixed(1)} km`],
      ["Outside", outsideText(s, s.outsideC ?? 0)], ["Cabin", outsideText(s, s.cabinC ?? 0)]];
    rows.forEach(([kk, v], i) => { const y = cy + 438 + Math.floor(i / 3) * 62, x = x0 + 4 + (i % 3) * 196; txt(g, kk, x, y, 18, C.dim, "left", 600); txt(g, v, x, y + 30, 28, C.ink, "left", 700); });
  } else if (panel === "settings") {
    const D = s.display || {};
    label("Distances and speeds", Y(0)); label("Temperatures", Y(1));
    slider(g, C, sliderOf(controls, "settings-brightness"), 1, 10, D.brightness ?? 7, `Screen brightness ${D.brightness ?? 7} of 10`);
    label(`Dark screen: ${D.night === "auto" ? "with the headlights" : D.night === "on" ? "always" : "never"}`, Y(3) + 52);
    slider(g, C, sliderOf(controls, "settings-instruments"), 1, 10, s.ctl?.dashBrightness ?? 7, `Instruments ${s.ctl?.dashBrightness ?? 7} of 10`);
  } else if (panel === "camera") {
    g.fillStyle = "#000"; g.fillRect(...K.CAMERA_RECT);
    txt(g, "View behind", x0 + 4, cy + ch - 22, 20, C.dim, "left", 600);
  }
}

function paintDock(g, s, C, K) {
  const [, by, W, bh] = K.REGIONS.bar, cl = s.climate || {}, md = s.media || {};
  g.fillStyle = C.dock; g.fillRect(0, by, W, bh);
  g.fillStyle = C.edge; g.fillRect(0, by, W, 1);
  txt(g, tempText(s, cl.setC?.driver ?? 21), 128, by + 78, 44, C.ink, "center", 600);
  // (the A/C's state under the driver's temperature, so the picture shows whether the air is on)
  txt(g, cl.ac ? "Driver, A/C on" : "Driver, A/C off", 128, by + 104, 15, cl.ac ? C.accent : C.dim, "center", 600, 236);
  txt(g, tempText(s, cl.setC?.passenger ?? 21), 1657, by + 78, 44, C.ink, "center", 600);
  txt(g, "Passenger", 1657, by + 104, 15, C.dim, "center", 600);
  txt(g, String(md.volume ?? 0), 1344, by + 74, 38, C.ink, "center", 600);
  txt(g, "Volume", 1344, by + 104, 15, C.dim, "center", 600);
  // (the dividers between the dock's groups)
  g.fillStyle = C.edge; for (const x of [252, 578, 1250, 1434, 1522]) g.fillRect(x, by + 22, 1, bh - 44);
}

// a text that has come in and was not read yet, as a notification card over the map's top
function paintNewMessage(g, s, C, K) {
  const m = (s.inbox || []).filter(x => !x.read).at(-1);
  if (!m) return;
  const [mx, , mw] = K.REGIONS.map, x = mx + 12, y = 12, w = mw - 24, h = 168;
  card(g, C, x, y, w, h, 20);
  g.fillStyle = C.accent; rrect(g, x, y, 8, h, 4); g.fill();
  g.fillStyle = C.accent; g.beginPath(); g.arc(x + 54, y + 50, 28, 0, Math.PI * 2); g.fill();
  icon(g, "chat", x + 54, y + 51, 30, C.accentInk);
  const nw = txt(g, m.from, x + 98, y + 48, 30, C.ink, "left", 700, w - 300);
  txt(g, "New message", x + 112 + nw, y + 47, 22, C.accent, "left", 700);
  const ls = wrap(g, m.text, w - 48, 32, 600);
  ls.slice(0, 2).forEach((l, i) => txt(g, i === 1 && ls.length > 2 ? `${l}…` : l, x + 26, y + 106 + i * 42, 32, C.ink, "left", 600, w - 48));
}

//(the pilot tasks: an app's notification card at the map's foot for a few seconds, src/cardrive/pilot.py)
function paintNote(g, s, C, K) {
  const q = (s.notes || []).at(-1);
  if (!q) return;
  const [mx, my, mw, mh] = K.REGIONS.map, x = mx + 12, h = 150, y = my + mh - h - 12, w = mw - 24;
  card(g, C, x, y, w, h, 20);
  g.fillStyle = C.accent; rrect(g, x, y, 8, h, 4); g.fill();
  g.fillStyle = C.accent; g.beginPath(); g.arc(x + 54, y + 48, 26, 0, Math.PI * 2); g.fill();
  icon(g, "location_on", x + 54, y + 49, 28, C.accentInk);
  const nw = txt(g, q.app, x + 96, y + 46, 26, C.dim, "left", 700, w - 300);
  txt(g, q.title, x + 110 + nw, y + 46, 28, C.ink, "left", 700, w - 140 - nw);
  const ls = wrap(g, q.body, w - 48, 30, 600);
  ls.slice(0, 2).forEach((l, i) => txt(g, l, x + 26, y + 96 + i * 38, 30, C.ink, "left", 600, w - 48));
}

export function paintModern(canvas, s, controls, K) {
  const g = canvas.getContext("2d"), night = K.nightTheme(s), C = THEME[night ? "night" : "day"];
  const panel = K.SCREEN_PANELS.includes(s.panel) ? s.panel : "map";
  g.textBaseline = "alphabetic"; g.textAlign = "left"; g.letterSpacing = "0px";
  g.fillStyle = C.bg; g.fillRect(0, 0, canvas.width, canvas.height);
  paintMap(g, s, C, panel, K, night);
  paintStrip(g, s, C, K);
  paintSide(g, s, C, panel, K);
  if (panel !== "map") paintCard(g, s, C, panel, controls, K);
  paintDock(g, s, C, K);
  for (const c of controls) paintCtl(g, c, C, s);
  if (panel === "map") paintRoutes(g, s, C, K);
  paintNewMessage(g, s, C, K);
  paintNote(g, s, C, K);
  return controls;
}
