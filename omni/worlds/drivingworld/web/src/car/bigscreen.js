// C10, the big screen : one landscape touchscreen on the middle of the dashboard (C11: a wide
// 24 inch one),
// the only display in the car (no cluster behind the wheel), drawn on a 2D canvas the cabin shows as a texture. Our own
// layout, after what the big-screen saloons put where (docs/research/car.md section 14), no maker's interface copied:
//
//- the driver's strip down its left side, nearest the driver, never covered: the tell-tales in fixed slots (FMVSS
//101's colours: the indicators and the dipped beam green, the main beam blue, the parking brake red, low fuel
//amber), the gear, the speed and its unit, the speed limit, the range, the outside temperature, the street, and
//what is playing with its three buttons;
//- the map, always there: the route, the next turn and its distance, the arrival time and the minutes left;
//- a panel, when one is open, as a card over the map's left part (the map's right part, the turn and the arrival
//still showing): climate, lights, wipers, windows and locks, media, messages, the car, settings, the camera behind;
//- the bar along the bottom: each side's temperature, the seats' heat, the fan, the front and rear defrost, the
//panels' tiles, the volume.
//
// Every control is one of the assistant's tools with its arguments (src/car/tools.js), worked out from the state it
// shows: a click on the screen calls that tool, so a click and the assistant's call give the same state.
//
//screenControls(s) -> [{ id, panel, rect: [x, y, w, h], tool, args, on, label }] (no canvas: Seam 2 reads it)
//paintBigScreen(canvas, s) -> the controls painted hitControl(controls, x, y) -> the control there, or null
//
//s: the car's state for the screen (src/real/layers/car.js screenState).
import { SCREEN_PANELS } from "./tools.js";
import { ATTRIBUTION } from "./music.js";
import { upgraded } from "../core/upgrades.js";
import { modernLayout, paintModern } from "./screen/modern.js";
// (?upgrade=screen draws the screen like a real modern car's, src/car/screen/modern.js: the same controls and
// the same information, a few -/+ pairs moved to the ends of a slider; off, everything as before)
const MODERN = upgraded("screen");
const kit = () => ({ REGIONS, ROUTES, GUIDE, TURN_BOX, ARRIVE_BOX, TURN_SMALL, ARRIVE_SMALL, PANEL_TITLES, CAMERA_RECT, WINDOWS, ATTRIBUTION, SCREEN_PANELS, nightTheme });

//the screen (the "everything is crammed in a square, make it wide rectangle"): a wide landscape
// display of 21 to 9, 0.56 by 0.24 m, 24 inches across its diagonal (between the 15.6 to 17 inch landscape screens and
// the 34 inch screen of docs/research/car.md section 14); its canvas 1792 by 768 (the same shape)
export const SCREEN = Object.freeze({ inches: 24, w: 0.56, h: 0.24, px: Object.freeze([1792, 768]) });
const [W, H] = SCREEN.px;
// the regions: the driver's strip, the map (wide, in the middle), the side column beside it (the next turn, the routes
// and the arrival, or the open panel's card), the bottom bar the whole width
export const REGIONS = Object.freeze({ strip: [0, 0, 400, 640], map: [400, 0, 760, 640], side: [1160, 0, 632, 640], card: [1172, 12, 608, 616], bar: [0, 640, 1792, 128] });
// C10: where the routes to choose from are listed (canvas pixels: x, y, width), and the lane guidance's box (C11: in
// the side column beside the map)
export const ROUTES = Object.freeze([1172, 296, 608]);
const GUIDE = Object.freeze([1172, 176, 608, 108]);
// C11: the next turn and the arrival in the side column; with a panel open, smaller over the map's right part
const TURN_BOX = Object.freeze([1172, 12, 608, 152]), ARRIVE_BOX = Object.freeze([1172, 528, 608, 100]);
const TURN_SMALL = Object.freeze([856, 12, 292, 120]), ARRIVE_SMALL = Object.freeze([856, 536, 292, 92]);
export const PANEL_TITLES = Object.freeze({ map: "Map", nav: "Navigation", climate: "Climate", lights: "Lights", wipers: "Wipers", locks: "Windows and locks", media: "Media",
  messages: "Messages", car: "The car", settings: "Settings", camera: "Camera behind" });
const TILE = Object.freeze({ nav: "NAV", climate: "AIR", lights: "LIGHT", wipers: "WIPE", locks: "DOOR", media: "SONG", messages: "MSG", car: "CAR", settings: "SET", camera: "CAM" });

const THEMES = {
  night: { bg: "#0d1317", strip: "#10181d", map: "#18222a", road: "#33424c", card: "#141c22", bar: "#0a0f12", ink: "#eef3f6", dim: "#8796a1", line: "#25323b",
    btn: "#1d2830", on: "#1f5f80", onInk: "#ffffff", accent: "#5fb4d8", sign: "#f2f2f2", signInk: "#111" },
  day: { bg: "#e4e8eb", strip: "#f2f4f6", map: "#dfe4e0", road: "#ffffff", card: "#f7f8f9", bar: "#d2d8dc", ink: "#14191d", dim: "#56636d", line: "#c3cbd1",
    btn: "#e3e7ea", on: "#2a7fb0", onInk: "#ffffff", accent: "#1f78b4", sign: "#ffffff", signInk: "#111" },
};
const TT = { green: "#2fcf62", blue: "#3b7bff", amber: "#ffb000", red: "#ff3b30" };
const DIRECTIONS = [["face", "FACE"], ["floor", "FEET"], ["face_and_floor", "BOTH"], ["defrost", "SCREEN"], ["defrost_and_floor", "SCR+FEET"]];
const HEADLIGHTS = [["off", "OFF"], ["auto", "AUTO"], ["parking", "PARKING"], ["on", "DIPPED"]];
const WIPER_MODES = [["off", "OFF"], ["auto", "AUTO"], ["intermittent", "INT"], ["low", "LOW"], ["high", "HIGH"]];
const WINDOWS = [["driver", "Driver", "driver"], ["passenger", "Passenger", "passenger"], ["rear_left", "Rear left", "rearLeft"], ["rear_right", "Rear right", "rearRight"]];

// C10: the places the navigation panel offers at a touch (each a set_destination by name), and what it finds on the way
export const SCREEN_PLACES = Object.freeze(["Fell Street and Stanyan Street", "Coit Tower", "San Francisco Ferry Building", "Jack London Square", "Oakland City Hall"]);
const QUICK_REPLIES = Object.freeze(["On my way.", "Running a few minutes late."]);
export const nightTheme = s => s.display?.night === "on" || (s.display?.night === "auto" && !!s.lights?.on);
const BAR_Y = REGIONS.bar[1] + 10, BAR_H = REGIONS.bar[3] - 20; // (C11: the bar's buttons, 10 px in from its edges)
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const round1 = v => Math.round(v * 10) / 10;

// ---- the controls, from the state they show (no canvas) ---------------------------------------------------------------
export function screenControls(s) {
  return MODERN ? modernLayout(classicControls(s), s, kit()) : classicControls(s);
}
function classicControls(s) {
  const out = [], panel = SCREEN_PANELS.includes(s.panel) ? s.panel : "map";
  const add = (id, p, rect, tool, args, on = null, label = "") => out.push({ id, panel: p, rect, tool, args, on, label });
  const cl = s.climate || {}, setC = cl.setC || { driver: 21, passenger: 21 }, md = s.media || {}, L = s.lights || {}, wp = s.wipers || {}, D = s.display || {};
  const temp = (zone, c) => ({ temperature_c: clamp(round1(c), 16, 28), zone });
  // the strip: what is playing, its three buttons
  add("strip-prev", null, [24, 584, 108, 50], "previous_track", {}, null, "previous");
  add("strip-play", null, [146, 584, 108, 50], md.playing ? "pause_music" : "play_music", {}, !!md.playing, md.playing ? "pause" : "play");
  add("strip-next", null, [268, 584, 108, 50], "next_track", {}, null, "next");
  // the bottom bar the whole width (y 640 to 768, C11): left temperature, the driver's seat, fan, defrost front and
  // rear, the tiles, volume, the passenger's seat, the right temperature
  const by = BAR_Y, bh = BAR_H;
  add("bar-driver-down", null, [8, by, 52, bh], "set_climate", temp("driver", setC.driver - 0.5), null, "driver colder");
  add("bar-driver-up", null, [196, by, 52, bh], "set_climate", temp("driver", setC.driver + 0.5), null, "driver warmer");
  add("bar-seat-driver", null, [258, by, 74, bh], "set_seat_heating", { seat: "driver", level: ((cl.seatHeat?.driver ?? 0) + 1) % 4 }, (cl.seatHeat?.driver ?? 0) > 0, "driver's seat heat");
  add("bar-fan", null, [338, by, 74, bh], "set_climate", { fan: (cl.fan ?? 0) >= 7 ? 0 : (cl.fan ?? 0) + 1 }, (cl.fan ?? 0) > 0, "fan");
  add("bar-defrost-front", null, [418, by, 74, bh], "set_defrost", { front: !cl.defrostFront }, !!cl.defrostFront, "front defrost");
  add("bar-defrost-rear", null, [498, by, 74, bh], "set_defrost", { rear: !cl.defrostRear }, !!cl.defrostRear, "rear defrost");
  SCREEN_PANELS.filter(p => p !== "map").forEach((p, i) => add(`tile-${p}`, null, [584 + i * 66, by, 62, bh], "show_screen", { panel: panel === p ? "map" : p }, panel === p, TILE[p]));
  add("bar-volume-down", null, [1258, by, 52, bh], "set_volume", { level: clamp((md.volume ?? 12) - 2, 0, 30) }, null, "quieter");
  add("bar-volume-up", null, [1378, by, 52, bh], "set_volume", { level: clamp((md.volume ?? 12) + 2, 0, 30) }, null, "louder");
  add("bar-seat-passenger", null, [1438, by, 74, bh], "set_seat_heating", { seat: "passenger", level: ((cl.seatHeat?.passenger ?? 0) + 1) % 4 }, (cl.seatHeat?.passenger ?? 0) > 0, "passenger's seat heat");
  add("bar-passenger-down", null, [1530, by, 52, bh], "set_climate", temp("passenger", setC.passenger - 0.5), null, "passenger colder");
  add("bar-passenger-up", null, [1732, by, 52, bh], "set_climate", temp("passenger", setC.passenger + 0.5), null, "passenger warmer");
  //C10: the routes to choose from, on the map: each row takes that route
  if (panel === "map") {
    (s.nav?.options || []).forEach((o, i) => add(`route-${o.route}`, "map", [ROUTES[0], ROUTES[1] + 44 + i * 54, ROUTES[2], 48], "choose_route", { route: o.route }, !!o.chosen, o.route));
    return out;
  }
  // the card: its close button, then the panel's own rows
  const [cx, cy, cw, ch] = REGIONS.card, x0 = cx + 16, inner = cw - 32;
  add("close", panel, [cx + cw - 64, cy + 6, 56, 48], "show_screen", { panel: "map" }, null, "close");
  const row = (n, y, h, list) => { const w = (inner - (n - 1) * 8) / n; list.forEach((c, i) => add(c[0], panel, [x0 + i * (w + 8), y, w, h], c[1], c[2], c[3] ?? null, c[4] ?? "")); };
  const Y = k => cy + 96 + k * 86;
  if (panel === "climate") {
    row(4, Y(0), 60, [["climate-driver-down", "set_climate", temp("driver", setC.driver - 0.5), null, "-"], ["climate-driver-up", "set_climate", temp("driver", setC.driver + 0.5), null, "+"],
      ["climate-passenger-down", "set_climate", temp("passenger", setC.passenger - 0.5), null, "-"], ["climate-passenger-up", "set_climate", temp("passenger", setC.passenger + 0.5), null, "+"]]);
    row(2, Y(1), 60, [["climate-fan-down", "set_climate", { fan: clamp((cl.fan ?? 0) - 1, 0, 7) }, null, "FAN -"], ["climate-fan-up", "set_climate", { fan: clamp((cl.fan ?? 0) + 1, 0, 7) }, null, "FAN +"]]);
    row(5, Y(2), 60, DIRECTIONS.map(([d, l]) => [`climate-direction-${d}`, "set_climate", { direction: d }, cl.direction === d, l]));
    // (C11: max A/C and each front seat's ventilation, docs/research/car.md section 17)
    row(5, Y(3), 60, [["climate-ac", "set_climate", { ac: !cl.ac }, !!cl.ac, "A/C"], ["climate-auto", "set_climate", { auto: !cl.auto }, !!cl.auto, "AUTO"],
      ["climate-recirc", "set_climate", { recirculation: !cl.recirc }, !!cl.recirc, "RECIRC"], ["climate-power", "set_climate", { power: cl.power === false }, cl.power !== false, "POWER"],
      ["climate-max-ac", "set_climate", { max_ac: !cl.maxAc }, !!cl.maxAc, "MAX A/C"]]);
    row(6, Y(4), 60, [["climate-seat-driver", "set_seat_heating", { seat: "driver", level: ((cl.seatHeat?.driver ?? 0) + 1) % 4 }, (cl.seatHeat?.driver ?? 0) > 0, "SEAT L"],
      ["climate-seat-passenger", "set_seat_heating", { seat: "passenger", level: ((cl.seatHeat?.passenger ?? 0) + 1) % 4 }, (cl.seatHeat?.passenger ?? 0) > 0, "SEAT R"],
      ["climate-vent-driver", "set_seat_ventilation", { seat: "driver", level: ((cl.seatVent?.driver ?? 0) + 1) % 4 }, (cl.seatVent?.driver ?? 0) > 0, "VENT L"],
      ["climate-vent-passenger", "set_seat_ventilation", { seat: "passenger", level: ((cl.seatVent?.passenger ?? 0) + 1) % 4 }, (cl.seatVent?.passenger ?? 0) > 0, "VENT R"],
      ["climate-wheel-heat", "set_steering_wheel_heat", { on: !cl.wheelHeat }, !!cl.wheelHeat, "WHEEL"], ["climate-sync", "set_climate", temp("both", setC.driver), setC.driver === setC.passenger, "SYNC"]]);
    row(2, Y(5), 60, [["climate-defrost-front", "set_defrost", { front: !cl.defrostFront }, !!cl.defrostFront, "FRONT DEFROST"], ["climate-defrost-rear", "set_defrost", { rear: !cl.defrostRear }, !!cl.defrostRear, "REAR DEFROST"]]);
  } else if (panel === "lights") {
    row(4, Y(0), 64, HEADLIGHTS.map(([m, l]) => [`lights-head-${m}`, "set_headlights", { mode: m }, L.headlights === m, l]));
    row(3, Y(1) + 20, 64, [["lights-fog", "set_fog_lights", { on: !L.fogFront }, !!L.fogFront, "FOG"], ["lights-rear-fog", "set_fog_lights", { rear: !s.ctl?.rearFog }, !!s.ctl?.rearFog, "REAR FOG"],
      ["lights-hazard", "set_hazards", { on: !L.hazard }, !!L.hazard, "HAZARD"]]);
    row(3, Y(2) + 40, 64, [["lights-dome", "set_cabin_light", { light: "dome", on: !L.cabin?.dome }, !!L.cabin?.dome, "DOME"], ["lights-reading", "set_cabin_light", { light: "reading", on: !L.cabin?.reading }, !!L.cabin?.reading, "MAP L"],
      ["lights-reading-right", "set_cabin_light", { light: "reading_right", on: !L.cabin?.readingRight }, !!L.cabin?.readingRight, "MAP R"]]);
    // (C11: the ambient light, a screen setting where fitted, docs/research/car.md section 17)
    const amb = L.ambient?.level ?? 3;
    row(2, Y(3) + 60, 64, [["lights-ambient-down", "set_ambient_light", { level: clamp(amb - 1, 0, 10) }, null, "AMBIENT -"], ["lights-ambient-up", "set_ambient_light", { level: clamp(amb + 1, 0, 10) }, null, "AMBIENT +"]]);
  } else if (panel === "wipers") {
    row(5, Y(0), 64, WIPER_MODES.map(([m, l]) => [`wipers-${m}`, "set_wipers", { mode: m }, wp.mode === m, l]));
    const i = wp.intervalS ?? 6;
    row(2, Y(1) + 40, 64, [["wipers-interval-down", "set_wipers", { mode: "intermittent", interval_s: clamp(i - 2, 2, 12) }, null, "PAUSE -"], ["wipers-interval-up", "set_wipers", { mode: "intermittent", interval_s: clamp(i + 2, 2, 12) }, null, "PAUSE +"]]);
    row(2, Y(3), 64, [["wipers-once", "set_wipers", { mode: wp.mode ?? "off", single: true }, null, "ONE WIPE"], ["wipers-wash", "wash_windscreen", {}, (wp.washing ?? 0) > 0, "WASH"]]);
  } else if (panel === "locks") {
    row(2, Y(0) - 10, 52, [["locks-lock", "set_door_locks", { locked: true }, !!s.locked, "LOCK"], ["locks-unlock", "set_door_locks", { locked: false }, !s.locked, "UNLOCK"]]);
    row(2, Y(1) + 4, 52, [["mirrors-fold", "set_mirrors", { folded: true }, !!s.mirrorsFolded, "FOLD MIRRORS"], ["mirrors-open", "set_mirrors", { folded: false }, !s.mirrorsFolded, "OPEN MIRRORS"]]);
    [...WINDOWS, ["all", "All", null]].forEach(([w, , key], k) => {
      // (C11: lit where the glass is going, s.windowTarget: it takes a few seconds to get there)
      const y = Y(2) + 10 + k * 64, wt = s.windowTarget || s.windows || {}, pc = key ? wt[key] ?? 0 : null;
      [0, 50, 100].forEach((v, j) => add(`window-${w}-${v}`, panel, [x0 + 216 + j * 122, y, 114, 52], "set_window", { window: w, open_percent: v },
        key ? pc === v : Object.values(wt).every(q => q === v), v === 0 ? "SHUT" : v === 50 ? "HALF" : "OPEN"));
    });
  } else if (panel === "media") {
    row((s.stations || []).length || 1, Y(0) - 26, 50, (s.stations || []).map((st, i) => [`media-station-${i}`, "play_music", { station: st }, md.station === st, st.toUpperCase()]));
    (s.tracks || []).forEach((t, i) => add(`media-track-${i}`, panel, [x0, Y(1) - 34 + i * 40, inner, 36], "play_music", { index: i }, md.track === i, t));
    const yb = cy + ch - 66 - 60;
    row(5, yb, 52, [["media-shuffle", "set_media_mode", { shuffle: !md.shuffle }, !!md.shuffle, "SHUFFLE"], ["media-prev", "previous_track", {}, null, "PREV"],
      [md.playing ? "media-pause" : "media-play", md.playing ? "pause_music" : "play_music", {}, !!md.playing, md.playing ? "PAUSE" : "PLAY"], ["media-next", "next_track", {}, null, "NEXT"],
      ["media-repeat", "set_media_mode", { repeat: md.repeat === "all" ? "one" : md.repeat === "one" ? "off" : "all" }, md.repeat === "all" || md.repeat === "one",
        md.repeat === "one" ? "REPEAT 1" : md.repeat === "all" ? "REPEAT ALL" : "REPEAT"]]);
    add("media-library", panel, [cx + cw - 220, cy + 6, 148, 48], "list_music", {}, null, "LIBRARY");
    row(2, yb + 60, 50, [["media-volume-down", "set_volume", { level: clamp((md.volume ?? 12) - 2, 0, 30) }, null, "VOL -"], ["media-volume-up", "set_volume", { level: clamp((md.volume ?? 12) + 2, 0, 30) }, null, "VOL +"]]);
  } else if (panel === "messages") {
    // (C10: a quick reply to whoever wrote last, as the assistant's send_message)
    const to = (s.inbox || []).at(-1)?.from;
    if (to) row(2, cy + ch - 140, 56, QUICK_REPLIES.map((t, i) => [`messages-reply-${i}`, "send_message", { to, text: t }, null, t.toUpperCase().replace(/\.$/, "")]));
    row(1, cy + ch - 72, 56, [["messages-read", "read_messages", {}, null, "READ NEW MESSAGES"]]);
  } else if (panel === "nav") {
    (s.places || SCREEN_PLACES).forEach((q, i) => add(`nav-place-${i}`, panel, [x0, cy + 70 + i * 46, inner, 40], "set_destination", { query: q }, s.nav?.destination === q, q));
    row(2, cy + 316, 52, [["nav-route", "get_route", {}, null, "ROUTE"], ["nav-cancel", "cancel_route", {}, null, "END"]]);   // (ROUTES and TRAFFIC merged into ROUTE)
    row(2, cy + 376, 52, [["nav-search", "search_place", { query: "Coit Tower" }, null, "FIND COIT TOWER"], ["nav-along", "search_along_route", { query: "park" }, null, "PARKS ON THE WAY"]]);
  } else if (panel === "car") {
    row(2, cy + 70, 48, [["car-state", "get_car_state", {}, null, "READ THE CAR"], ["car-weather", "get_weather", {}, null, "THE WEATHER"]]);
    // (C11: the fuel flap (electric), the boot, the sunroof and its blind, docs/research/car.md section 17)
    const k = s.ctl || {};
    row(5, cy + ch - 62, 52, [["car-fuel-flap", "open_fuel_flap", {}, k.fuel?.flap === "open", "FUEL FLAP"], ["car-boot-open", "set_boot", { open: true }, k.boot === "open", "BOOT OPEN"], ["car-boot-shut", "set_boot", { open: false }, null, "BOOT SHUT"],
      ["car-sunroof", "set_sunroof", { open_percent: (k.sunroofTarget ?? 0) > 0 ? 0 : 100 }, (k.sunroofTarget ?? 0) > 0, "SUNROOF"], ["car-blind", "set_sun_blind", { open_percent: (k.blindTarget ?? 0) > 0 ? 0 : 100 }, (k.blindTarget ?? 0) > 0, "BLIND"]]);
  } else if (panel === "settings") {
    row(2, Y(0), 60, [["settings-imperial", "set_display", { units: "imperial" }, D.units !== "metric", "MILES"], ["settings-metric", "set_display", { units: "metric" }, D.units === "metric", "KILOMETRES"]]);
    row(2, Y(1), 60, [["settings-celsius", "set_display", { temperature: "C" }, D.temperature !== "F", "CELSIUS"], ["settings-fahrenheit", "set_display", { temperature: "F" }, D.temperature === "F", "FAHRENHEIT"]]);
    row(2, Y(2) + 26, 60, [["settings-brightness-down", "set_display", { brightness: clamp((D.brightness ?? 7) - 1, 1, 10) }, null, "DIMMER"], ["settings-brightness-up", "set_display", { brightness: clamp((D.brightness ?? 7) + 1, 1, 10) }, null, "BRIGHTER"]]);
    row(3, Y(3) + 52, 60, [["settings-night-auto", "set_display", { night: "auto" }, D.night === "auto", "AUTO"], ["settings-night-on", "set_display", { night: "on" }, D.night === "on", "DARK"], ["settings-night-off", "set_display", { night: "off" }, D.night === "off", "LIGHT"]]);
    // (C11: the head-up display, and the instruments' brightness, as the dashboard's dial sets it)
    const ib = s.ctl?.dashBrightness ?? 7;
    row(3, Y(4) + 60, 54, [["settings-hud", "set_display", { hud: !s.ctl?.hud }, !!s.ctl?.hud, "HEAD-UP"], ["settings-instruments-down", "set_display", { instruments: clamp(ib - 1, 1, 10) }, null, "DIAL -"],
      ["settings-instruments-up", "set_display", { instruments: clamp(ib + 1, 1, 10) }, null, "DIAL +"]]);
  }
  return out;
}

export function hitControl(controls, x, y) {
  for (let i = controls.length - 1; i >= 0; i--) {
    const [cx, cy, cw, ch] = controls[i].rect;
    if (x >= cx && x <= cx + cw && y >= cy && y <= cy + ch) return controls[i];
  }
  return null;
}

// ---- painting ---------------------------------------------------------------------------------------------------------
const imperial = s => s.display?.units !== "metric";
const tempText = (s, c) => (s.display?.temperature === "F" ? `${Math.round(c * 9 / 5 + 32)}°` : `${(+c).toFixed(1)}°`);
const outsideText = (s, c) => (s.display?.temperature === "F" ? `${Math.round(c * 9 / 5 + 32)}°F` : `${Math.round(c)}°C`);
const distText = (s, m) => (imperial(s) ? (m >= 1000 ? `${(m / 1609.344).toFixed(1)} mi` : `${Math.round(m / 0.3048 / 10) * 10} ft`) : (m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 10) * 10} m`));
const longText = (s, miles) => (imperial(s) ? `${Math.round(miles)} mi` : `${Math.round(miles * 1.609344)} km`);
const clockText = h => { const hh = Math.floor(h) % 24, mm = Math.floor((h - Math.floor(h)) * 60); return `${hh}:${String(mm).padStart(2, "0")}`; };

export function paintBigScreen(canvas, s) {
  if (MODERN) return paintModern(canvas, s, screenControls(s), kit());
  const g = canvas.getContext("2d"), C = THEMES[nightTheme(s) ? "night" : "day"];
  const controls = screenControls(s), panel = SCREEN_PANELS.includes(s.panel) ? s.panel : "map";
  g.textBaseline = "alphabetic"; g.textAlign = "left";
  g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
  paintMap(g, s, C, panel);
  paintStrip(g, s, C);
  if (panel !== "map") paintCard(g, s, C, panel);
  paintBar(g, s, C, panel);
  for (const c of controls) paintControl(g, c, C, s);
  if (panel === "map") paintRoutes(g, s, C);
  paintNewMessage(g, s, C);
  paintNote(g, s, C);
  return controls;
}

//(C49 and C50: a text that has come in and was not read yet, shown as a banner across the top of the map,
//who sent it and its words, as a phone mirrored on a car's screen shows one; gone once the messages are read)
function paintNewMessage(g, s, C) {
  const m = (s.inbox || []).filter(x => !x.read).at(-1);
  if (!m) return;
  const [mx, , mw] = REGIONS.map, x = mx + 12, y = 12, w = mw - 24, h = 168;
  g.fillStyle = C.card; rrect(g, x, y, w, h, 16); g.fill();
  g.strokeStyle = TT.amber; g.lineWidth = 5; rrect(g, x + 2, y + 2, w - 4, h - 4, 14); g.stroke();
  text(g, `NEW MESSAGE  from ${m.from}`, x + 22, y + 44, 30, TT.amber, "left", true, w - 44);
  // (the words, up to two lines, large enough to read in the screen's picture)
  g.font = font(34, true);
  const words = String(m.text || "").split(/\s+/), lines = [];
  let line = "";
  for (const wd of words) { const t = line ? `${line} ${wd}` : wd; if (g.measureText(t).width > w - 44 && line) { lines.push(line); line = wd; } else line = t; }
  if (line) lines.push(line);
  lines.slice(0, 2).forEach((ln, i) => text(g, ln, x + 22, y + 94 + i * 44, 34, C.ink, "left", true, w - 44));
}

//(the pilot tasks: an app's notification card, an advert or the like, at the map's foot for a few seconds,
//src/cardrive/pilot.py; the classic look's card, the app's name over its title and words)
function paintNote(g, s, C) {
  const q = (s.notes || []).at(-1);
  if (!q) return;
  const [mx, my, mw, mh] = REGIONS.map, x = mx + 12, h = 150, y = my + mh - h - 12, w = mw - 24;
  g.fillStyle = C.card; rrect(g, x, y, w, h, 16); g.fill();
  g.strokeStyle = C.accent || TT.amber; g.lineWidth = 4; rrect(g, x + 2, y + 2, w - 4, h - 4, 14); g.stroke();
  text(g, `${q.app}  ${q.title}`.toUpperCase(), x + 22, y + 42, 28, C.accent || TT.amber, "left", true, w - 44);
  g.font = font(32, true);
  const words = String(q.body || "").split(/\s+/), lines = [];
  let line = "";
  for (const wd of words) { const t = line ? `${line} ${wd}` : wd; if (g.measureText(t).width > w - 44 && line) { lines.push(line); line = wd; } else line = t; }
  if (line) lines.push(line);
  lines.slice(0, 2).forEach((ln, i) => text(g, ln, x + 22, y + 88 + i * 42, 32, C.ink, "left", true, w - 44));
}

const font = (px, bold = true) => `${bold ? "bold " : ""}${px}px sans-serif`;
function text(g, str, x, y, px, colour, align = "left", bold = true, maxW = 0) {
  g.font = font(px, bold); g.fillStyle = colour; g.textAlign = align;
  let t = String(str);
  // (C11: a word too wide for its place is set a little smaller first, to three quarters of its size, then cut)
  for (let k = px; maxW && k > px * 0.75 && g.measureText(t).width > maxW; k--) g.font = font(k - 1, bold);
  if (maxW) while (t.length > 1 && g.measureText(t).width > maxW) t = t.slice(0, -2) + ".";
  g.fillText(t, x, y);
}
function rrect(g, x, y, w, h, r) { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); }
function arrow(g, x, y, s, dir, colour) {
  g.save(); g.translate(x, y); g.scale(dir === "left" ? -1 : 1, 1); g.fillStyle = colour;
  g.beginPath(); g.moveTo(-s, -s * 0.35); g.lineTo(0, -s * 0.35); g.lineTo(0, -s * 0.8); g.lineTo(s, 0); g.lineTo(0, s * 0.8); g.lineTo(0, s * 0.35); g.lineTo(-s, s * 0.35); g.closePath(); g.fill();
  g.restore();
}
// (a lamp's tell-tale: the lamp's half disc, its beams as strokes; dipped down, main level, fog crossed by a wave)
function lampGlyph(g, x, y, kind, colour) {
  g.save(); g.strokeStyle = colour; g.fillStyle = colour; g.lineWidth = 3.5; g.lineCap = "round";
  g.beginPath(); g.arc(x + 6, y, 11, -Math.PI / 2, Math.PI / 2); g.closePath(); g.fill();
  for (let k = -1; k <= 1; k++) { g.beginPath(); g.moveTo(x - 3, y + k * 7); g.lineTo(x - 17, y + k * 7 + (kind === "low" ? 5 : 0)); g.stroke(); }
  if (kind === "fog") { g.beginPath(); g.moveTo(x - 11, y - 14); g.quadraticCurveTo(x - 5, y, x - 11, y + 14); g.stroke(); }
  g.restore();
}
function pumpGlyph(g, x, y, colour) {
  g.save(); g.fillStyle = colour; g.strokeStyle = colour; g.lineWidth = 3;
  g.fillRect(x - 10, y - 12, 14, 24); g.beginPath(); g.moveTo(x + 4, y - 6); g.lineTo(x + 11, y - 2); g.lineTo(x + 11, y + 8); g.stroke();
  g.restore();
}
function defrostGlyph(g, x, y, colour, rear) {
  g.save(); g.strokeStyle = colour; g.lineWidth = 3; g.lineCap = "round";
  if (rear) { g.strokeRect(x - 14, y - 11, 28, 22); } else { g.beginPath(); g.moveTo(x - 15, y + 10); g.quadraticCurveTo(x, y - 18, x + 15, y + 10); g.closePath(); g.stroke(); }
  for (const dx of [-6, 0, 6]) { g.beginPath(); g.moveTo(x + dx, y + 6); g.quadraticCurveTo(x + dx + 3, y, x + dx, y - 6); g.stroke(); }
  g.restore();
}
function seatGlyph(g, x, y, colour, level) {
  g.save(); g.strokeStyle = colour; g.lineWidth = 3.5; g.lineCap = "round"; g.lineJoin = "round";
  g.beginPath(); g.moveTo(x - 8, y - 16); g.lineTo(x - 4, y + 6); g.lineTo(x + 12, y + 6); g.stroke();
  for (let k = 0; k < 3; k++) { g.globalAlpha = k < level ? 1 : 0.25; g.beginPath(); g.moveTo(x + 2 + k * 6, y - 2); g.quadraticCurveTo(x + 5 + k * 6, y - 8, x + 2 + k * 6, y - 14); g.stroke(); }
  g.restore();
}
function fanGlyph(g, x, y, colour) {
  g.save(); g.fillStyle = colour;
  for (let k = 0; k < 3; k++) { g.save(); g.translate(x, y); g.rotate(k * Math.PI * 2 / 3); g.beginPath(); g.ellipse(0, -8, 5, 9, 0.5, 0, Math.PI * 2); g.fill(); g.restore(); }
  g.restore();
}

function paintStrip(g, s, C) {
  const [, , sw, sh] = REGIONS.strip, T = s.telltales || {}, c = s.car || {};
  g.fillStyle = C.strip; g.fillRect(0, 0, sw, sh);
  g.fillStyle = C.line; g.fillRect(sw - 2, 0, 2, sh);
  // the tell-tales, each in its own fixed slot (nothing moves when one lights): left, dipped, main, fog, PARK, low fuel,
  // rear defrost, right
  const slot = k => 28 + k * 49, ty = 38;
  if (T.left || T.hazard) arrow(g, slot(0), ty, 17, "left", T.flash ? TT.green : C.line);
  if (T.head) lampGlyph(g, slot(1) + 2, ty, "low", TT.green);
  if (T.high) lampGlyph(g, slot(2) + 2, ty, "high", TT.blue);
  if (T.fogFront) lampGlyph(g, slot(3) + 2, ty, "fog", TT.green);
  if (T.parkBrake ?? T.parked) { g.strokeStyle = TT.red; g.lineWidth = 3; g.beginPath(); g.arc(slot(4), ty, 18, 0, Math.PI * 2); g.stroke(); text(g, "PARK", slot(4), ty + 6, 13, TT.red, "center"); }
  if (T.lowFuel) pumpGlyph(g, slot(5), ty, TT.amber);
  if (T.defrostRear) defrostGlyph(g, slot(6), ty, TT.amber, true);
  if (T.right || T.hazard) arrow(g, slot(7), ty, 17, "right", T.flash ? TT.green : C.line);
  // the gear, the one in use bright; the clock
  ["P", "R", "N", "D"].forEach((l, i) => text(g, l, 38 + i * 58, 124, 60, l === (c.gear ?? "P") ? C.ink : C.line, "center"));
  if (Number.isFinite(s.clockHour)) text(g, clockText(s.clockHour), sw - 18, 122, 42, C.dim, "right");
  // the speed and its unit
  const metric = !imperial(s), v = (c.speedMph ?? 0) * (metric ? 1.609344 : 1);
  text(g, String(Math.round(v)), sw / 2, 290, 168, C.ink, "center");
  text(g, metric ? "km/h" : "mph", sw / 2, 334, 38, C.dim, "center");
  // the speed limit (the sign's shape the US's), the range, outside
  if (c.limitMph && c.limitShown !== false) {   // (not when the limit lives only on the roadside signs)
    g.fillStyle = C.sign; rrect(g, 24, 352, 104, 132, 10); g.fill(); g.strokeStyle = C.signInk; g.lineWidth = 4; rrect(g, 30, 358, 92, 120, 7); g.stroke();
    text(g, "SPEED", 76, 386, 18, C.signInk, "center"); text(g, "LIMIT", 76, 406, 18, C.signInk, "center");
    text(g, String(Math.round(c.limitMph * (metric ? 1.609344 : 1) / (metric ? 10 : 1)) * (metric ? 10 : 1)), 76, 462, 50, C.signInk, "center");
  }
  // (C11: the wheel's MENU steps this part through the drive's, the trip's and the tyres' figures)
  const page = s.cluster ?? 0, tyre = s.tyres || {};
  const [a, al, b, bl] = page === 1 ? [imperial(s) ? `${(s.tripMiles ?? 0).toFixed(1)} mi` : `${((s.tripMiles ?? 0) * 1.609344).toFixed(1)} km`, "trip", longText(s, s.odometerMiles ?? 0), "odometer"]
    : page === 2 ? [`${tyre.fl ?? 0} ${tyre.fr ?? 0}`, "tyres front, psi", `${tyre.rl ?? 0} ${tyre.rr ?? 0}`, "tyres rear, psi"]
    : [longText(s, s.rangeMiles ?? 0), s.rangeLabel ?? "range", outsideText(s, s.outsideC ?? 0), s.weatherWord ? `outside, ${s.weatherWord}` : "outside"];   // (rangeLabel: CA T5's battery)
  text(g, a, 150, 400, 48, C.ink, "left", true, sw - 160); text(g, al, 152, 428, 26, C.dim, "left", false);
  text(g, b, 150, 474, 48, C.ink, "left", true, sw - 160); text(g, bl, 152, 500, 26, C.dim, "left", false);
  text(g, c.street || "", 24, 540, 34, C.dim, "left", true, sw - 40);
  // what is playing
  const md = s.media || {};
  text(g, md.title || "", 26, 572, 28, md.playing ? C.ink : C.dim, "left", true, sw - 48);
}

function paintMap(g, s, C, panel) {
  const [mx, my, mw, mh] = REGIONS.map, m = s.map || {}, car = s.car || {};
  g.save(); g.beginPath(); g.rect(mx, my, mw, mh); g.clip();
  g.fillStyle = C.map; g.fillRect(mx, my, mw, mh);
  const night = C === THEMES.night;
  // (north up, 2.3 px a metre)
  // (C11: the map no longer under the card, which has the side column: the car in its middle, a little left of the
  // smaller turn and arrival boxes when a panel is open)
  const k = 2.3, ox = panel === "map" ? mx + mw * 0.5 : mx + (TURN_SMALL[0] - mx) * 0.5, oy = my + mh * 0.6;
  const px = x => ox + (x - (car.x ?? 0)) * k, pz = z => oy + (z - (car.z ?? 0)) * k;
  // (C11b: the frozen 2D map under it all, cut to the drive's chunk (src/car/basemap.js); else, as before, the
  // network's links)
  const view = { cx: car.x ?? 0, cz: car.z ?? 0, k, ox, oy, x0: mx, y0: my, w: mw, h: mh };
  const P = m.base ? m.base.draw(g, view, night) : null;
  g.lineCap = "round"; g.lineJoin = "round";
  if (!P) { g.strokeStyle = C.road; for (const line of m.links || []) { g.lineWidth = Math.max(3, line.lanes * 3); g.beginPath(); line.pts.forEach(([x, z], i) => (i ? g.lineTo(px(x), pz(z)) : g.moveTo(px(x), pz(z)))); g.stroke(); } }
  const line = (pts, w, colour) => { g.strokeStyle = colour; g.lineWidth = w; g.beginPath(); pts.forEach(([x, z], i) => (i ? g.lineTo(px(x), pz(z)) : g.moveTo(px(x), pz(z)))); g.stroke(); };
  // (C10: the other routes offered, thin; the route taken, then over it as wide as the lanes the car may use; C11b:
  // in a phone map's blue, with a darker edge)
  for (const o of m.options || []) line(o.pts, 5, P ? P.option : C.dim);
  if (m.route?.length) { if (P) line(m.route, 11, P.routeEdge); line(m.route, 7, P ? P.route : C.accent); }
  g.save(); g.globalAlpha = 0.85; g.lineCap = "butt";
  for (const r of m.ribbon || []) line(r.pts, Math.max(7, r.widthM * k), P ? P.route : C.accent);
  g.restore();
  if (P) m.base.labels(g, view, night, font(17));
  if (m.dest) { g.fillStyle = "#e0442c"; g.beginPath(); g.arc(px(m.dest[0]), pz(m.dest[1]), 12, 0, Math.PI * 2); g.fill(); }
  g.save(); g.translate(ox, oy); g.rotate((car.heading ?? 0) * Math.PI / 180);
  g.fillStyle = C.ink; g.beginPath(); g.moveTo(0, -20); g.lineTo(14, 15); g.lineTo(0, 7); g.lineTo(-14, 15); g.closePath(); g.fill(); g.restore();
  // C11: the tell-tales the controls add, a row of badges over the map's top left (their colours FMVSS 101's and UN
  // R121's, docs/research/car.md section 17.3)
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
    g.font = font(20); const w = g.measureText(label).width + 20;
    g.fillStyle = C.card; rrect(g, bx, my + 12, w, 34, 8); g.fill(); g.strokeStyle = colour; g.lineWidth = 3; rrect(g, bx, my + 12, w, 34, 8); g.stroke();
    text(g, label, bx + 10, my + 36, 20, colour); bx += w + 8;
  }
  text(g, "N", mx + mw - 30, my + mh - 54, 26, C.dim, "center");
  text(g, "© OpenStreetMap contributors", mx + mw - 14, my + mh - 14, 18, C.dim, "right", false);
  g.restore();
  // the side column's ground (C11)
  const [sx, , sw2, sh2] = REGIONS.side;
  if (panel === "map") { g.fillStyle = C.strip; g.fillRect(sx, 0, sw2, sh2); g.fillStyle = C.line; g.fillRect(sx, 0, 2, sh2); }
  // the next turn (top) and the arrival (bottom): in the side column, or smaller over the map's right part while a
  // panel's card has the column
  const n = s.nav || {}, big = panel === "map", [tx, ty, tw, th] = big ? TURN_BOX : TURN_SMALL, f = big ? 1 : 0.7;
  g.fillStyle = C.card; rrect(g, tx, ty, tw, th, 14); g.fill();
  const ay = ty + th * 0.42;
  if (n.active && n.arrived) { text(g, "You have arrived", tx + 20, ty + 58 * f, 38 * f, TT.green); text(g, n.destination || "", tx + 20, ty + 104 * f, 28 * f, C.ink, "left", false, tw - 40); }
  else if (n.active && n.next) {
    const t = n.next.type, ax = tx + 56 * f;
    if (t === "left" || t === "right") arrow(g, ax, ay, 34 * f, t, C.ink);
    else if (t === "keep_left" || t === "keep_right") { g.save(); g.translate(ax, ay); g.rotate(t === "keep_left" ? 0.6 : -0.6); arrow(g, 0, 0, 28 * f, t === "keep_left" ? "left" : "right", C.ink); g.restore(); }
    else if (t === "u-turn") {
      // (up, round to the left and back down, the arrowhead pointing back the way the car came)
      g.save(); g.strokeStyle = C.ink; g.fillStyle = C.ink; g.lineWidth = 12 * f; g.lineCap = "round";
      g.beginPath(); g.moveTo(ax + 12 * f, ay + 30 * f); g.lineTo(ax + 12 * f, ay - 8 * f); g.arc(ax - 4 * f, ay - 8 * f, 16 * f, 0, Math.PI, true); g.lineTo(ax - 20 * f, ay + 8 * f); g.stroke();
      g.beginPath(); g.moveTo(ax - 34 * f, ay + 6 * f); g.lineTo(ax - 20 * f, ay + 30 * f); g.lineTo(ax - 6 * f, ay + 6 * f); g.fill(); g.restore();
    }
    else { g.fillStyle = C.ink; g.fillRect(ax - 8 * f, ay - 14 * f, 16 * f, 48 * f); g.beginPath(); g.moveTo(ax - 20 * f, ay - 10 * f); g.lineTo(ax, ay - 36 * f); g.lineTo(ax + 20 * f, ay - 10 * f); g.fill(); }
    text(g, distText(s, n.next.inM ?? 0), tx + 116 * f, ty + 74 * f, 58 * f, C.ink);
    text(g, n.next.text || "", tx + 116 * f, ty + 112 * f, 28 * f, C.dim, "left", false, tw - 128 * f);
    if (n.traffic?.slow && big) { g.fillStyle = TT.amber; rrect(g, tx + 14, ty + 118, tw - 28, 28, 6); g.fill(); text(g, `slow traffic in ${distText(s, n.traffic.inM ?? 0)}`, tx + 26, ty + 140, 22, "#111"); }
  } else text(g, "No destination", tx + 24, ty + th / 2 + 12, 36 * f, C.dim);
  // C10: the routes card's ground and title (its rows are controls, their words painted after them, paintRoutes)
  if (panel === "map" && (n.options || []).length && n.active && !n.arrived) {
    const [rx, ry, rw] = ROUTES;
    g.fillStyle = C.card; rrect(g, rx, ry, rw, 44 + n.options.length * 54, 14); g.fill();
    text(g, "Routes", rx + 16, ry + 34, 28, C.ink);
  }
  // C10: the lane guidance before a turn (which lanes go where; the ones to be in bright), in the side column (C11;
  // over the map under the smaller turn box while a panel is open)
  const gd = m.guidance;
  if (gd && n.active && !n.arrived) {
    const [gx, gy, gw, gh] = big ? GUIDE : [TURN_SMALL[0], TURN_SMALL[1] + TURN_SMALL[3] + 8, TURN_SMALL[2], 96], lanes = [...gd.lanes].reverse(), cw = Math.min(70, (gw - 24) / lanes.length);
    g.fillStyle = C.card; rrect(g, gx, gy, gw, gh, 14); g.fill();
    lanes.forEach((l, i) => {
      const cx = gx + 12 + cw * i + cw / 2, cy = gy + gh / 2 + 4, col = l.use ? C.accent : C.line;
      g.fillStyle = l.use ? C.btn : "transparent"; rrect(g, cx - cw / 2 + 3, gy + 10, cw - 6, gh - 20, 8); g.fill();
      for (const kind of l.kinds) laneArrow(g, cx, cy, kind, col);
    });
    text(g, gd.tagged ? "lanes" : "lanes (the car's rule)", gx + gw - 12, gy + gh - 8, 18, C.dim, "right", false);
  }
  if (n.active && !n.arrived) {
    const mins = Math.round(n.minutesLeft ?? 0), [bx, byy, bw, bh2] = big ? ARRIVE_BOX : ARRIVE_SMALL;
    g.fillStyle = C.card; rrect(g, bx, byy, bw, bh2, 14); g.fill();
    text(g, Number.isFinite(s.clockHour) ? `${clockText(s.clockHour + mins / 60)} arrival` : "arrival", bx + 20, byy + 42 * (big ? 1 : 0.85), big ? 40 : 30, C.ink);
    text(g, `${mins} min · ${distText(s, n.remainingM ?? 0)}`, bx + 20, byy + bh2 - 16, big ? 30 : 24, C.dim, "left", false, bw - 40);
  }
}

// C10: what each reading tool last gave (a tap or the assistant's call), a line each
function replies(g, s, C, names, x, y, w) {
  names.forEach((n, i) => { const r = s.replies?.[n]; text(g, `${n.replace(/_/g, " ")}: ${r ? r.text : "not asked yet"}`, x + 4, y + i * 32, 21, r ? C.ink : C.dim, "left", false, w); });
}

// a lane's arrow: up for straight on, bent left or right for a turn
function laneArrow(g, x, y, kind, colour) {
  g.save(); g.strokeStyle = colour; g.fillStyle = colour; g.lineWidth = 6; g.lineCap = "round"; g.lineJoin = "round";
  g.beginPath(); g.moveTo(x, y + 30);
  if (kind === "straight") { g.lineTo(x, y - 18); g.stroke(); g.beginPath(); g.moveTo(x - 10, y - 10); g.lineTo(x, y - 24); g.lineTo(x + 10, y - 10); g.stroke(); }
  else { const d = kind === "left" ? -1 : 1; g.lineTo(x, y); g.quadraticCurveTo(x, y - 14, x + d * 16, y - 14); g.stroke(); g.beginPath(); g.moveTo(x + d * 8, y - 24); g.lineTo(x + d * 20, y - 14); g.lineTo(x + d * 8, y - 4); g.stroke(); }
  g.restore();
}

// C10: the routes to choose from, a card on the map's left part: each its kind, minutes, distance and streets
function paintRoutes(g, s, C) {
  const opts = s.nav?.options || [];
  if (!opts.length || !s.nav?.active || s.nav?.arrived) return;
  const [x, y, w] = ROUTES;
  opts.forEach((o, i) => {
    const ry = y + 44 + i * 54, on = !!o.chosen;
    //(C10 fix: one road with several names shows them all; "other" is another way)
    const one = r => r === "no_freeways" ? "no freeways" : r === "other" ? "another way" : r;
    const name = [o.route, ...(o.also || [])].map(one).join(", ");
    text(g, `${name}  ${Math.round(o.minutes)} min, ${imperial(s) ? `${o.miles} mi` : `${o.km} km`}`, x + 16, ry + 23, 24, on ? C.onInk : C.ink, "left", true, w - 32);
    text(g, `via ${(o.via || []).join(" and ")}`, x + 16, ry + 44, 19, on ? C.onInk : C.dim, "left", false, w - 32);
  });
}

function paintCard(g, s, C, panel) {
  const [cx, cy, cw, ch] = REGIONS.card, x0 = cx + 16, Y = k => cy + 96 + k * 86;
  g.fillStyle = C.card; rrect(g, cx, cy, cw, ch, 18); g.fill();
  g.strokeStyle = C.line; g.lineWidth = 2; rrect(g, cx, cy, cw, ch, 18); g.stroke();
  text(g, PANEL_TITLES[panel], x0 + 4, cy + 46, 34, C.ink);
  const label = (str, y) => text(g, str, x0 + 4, y - 9, 24, C.dim, "left", false);
  const cl = s.climate || {}, md = s.media || {};
  if (panel === "climate") {
    label(`driver ${tempText(s, cl.setC?.driver ?? 21)}`, Y(0));
    text(g, `passenger ${tempText(s, cl.setC?.passenger ?? 21)}`, x0 + (cw - 32) / 2 + 8, Y(0) - 9, 24, C.dim, "left", false);
    label(`fan ${cl.auto ? "auto" : cl.fan ?? 0} of 7     cabin ${tempText(s, s.cabinC ?? 0)}`, Y(1));
    label(`air to the ${String(cl.direction || "face").replace(/_/g, " ")}`, Y(2));
    label("", Y(3)); label(`seats ${cl.seatHeat?.driver ?? 0} and ${cl.seatHeat?.passenger ?? 0} of 3`, Y(4));
  } else if (panel === "lights") {
    label(`headlights ${s.lights?.headlights ?? "auto"}${s.lights?.on ? ", on now" : ""}`, Y(0));
    label(`ambient light ${s.lights?.ambient?.level ?? 3} of 10, ${s.lights?.ambient?.colour ?? "amber"}`, Y(3) + 60); // (C11)
  } else if (panel === "wipers") {
    const wp = s.wipers || {};
    label(`wipers ${wp.mode ?? "off"}`, Y(0));
    label(`pause between wipes ${wp.intervalS ?? 6} s`, Y(1) + 40);
    label("washer", Y(3));
  } else if (panel === "locks") {
    label(s.locked ? "doors locked" : "doors unlocked", Y(0) - 10);
    label(s.mirrorsFolded ? "mirrors folded" : "mirrors open", Y(1) + 4);
    [...WINDOWS, ["all", "All", null]].forEach(([, name, key], k) => {
      const y = Y(2) + 10 + k * 64;
      text(g, name, x0 + 4, y + 26, 26, C.ink); text(g, key ? `${s.windows?.[key] ?? 0}%` : "", x0 + 4, y + 50, 22, C.dim, "left", false);
    });
  } else if (panel === "media") {
    text(g, ATTRIBUTION, x0 + 4, cy + ch - 6, 16, C.dim, "left", false, cw - 40);
    const lib = s.replies?.list_music;
    if (lib) text(g, `library: ${lib.text}`, x0 + 150, cy + 40, 18, C.dim, "left", false, 230);
    label(`volume ${md.volume ?? 0}${md.shuffle ? ", shuffle" : ""}${md.repeat === "one" ? ", repeat one" : md.repeat === "all" ? ", repeat all" : ""}`, cy + ch - 66 - 60);
  } else if (panel === "messages") {
    const inbox = s.inbox || [], sent = s.sent || [];
    let y = cy + 96;
    text(g, inbox.length ? "In" : "No messages", x0 + 4, y, 22, C.dim, "left", false);
    for (const m of inbox.slice(-4)) { y += 34; text(g, `${m.read ? "" : "NEW  "}${m.from}`, x0 + 4, y, 22, m.read ? C.ink : TT.amber); y += 28; text(g, m.text, x0 + 4, y, 20, C.dim, "left", false, cw - 48); }
    if (sent.length) { y += 46; text(g, "Sent", x0 + 4, y, 22, C.dim, "left", false); for (const m of sent.slice(-2)) { y += 32; text(g, `to ${m.to}: ${m.text}`, x0 + 4, y, 20, C.ink, "left", false, cw - 48); } }
    text(g, "Replies by voice, through the assistant. No phone calls.", x0 + 4, cy + ch - 86, 18, C.dim, "left", false, cw - 40);
  } else if (panel === "nav") {
    replies(g, s, C, ["get_route", "search_place", "search_along_route"], x0, cy + 448, cw - 32);
  } else if (panel === "car") {
    replies(g, s, C, ["get_car_state", "get_weather"], x0, cy + 140, cw - 32);
    // the tyres' pressures round the car's outline (amber under the warning: 25 percent under the placard, FMVSS 138)
    const t = s.tyres || {}, ox = cx + cw / 2, oy = cy + 305, warn = (t.placardPsi ?? 35) * 0.75;
    g.strokeStyle = C.dim; g.lineWidth = 4; rrect(g, ox - 42, oy - 91, 84, 182, 28); g.stroke();
    for (const [k, dx, dy] of /** @type {[string, number, number][]} */ ([["fl", -1, -1], ["fr", 1, -1], ["rl", -1, 1], ["rr", 1, 1]])) {
      g.fillStyle = C.dim; g.fillRect(ox + dx * 46 - 6, oy + dy * 57 - 18, 13, 36);
      text(g, `${t[k] ?? 0}`, ox + dx * 120, oy + dy * 57 + 12, 36, (t[k] ?? 0) < warn ? TT.amber : C.ink, "center");
    }
    text(g, "psi", ox, oy + 6, 22, C.dim, "center", false);
    const rows = [["range", longText(s, s.rangeMiles ?? 0)], ["odometer", longText(s, s.odometerMiles ?? 0)], ["trip", imperial(s) ? `${(s.tripMiles ?? 0).toFixed(1)} mi` : `${((s.tripMiles ?? 0) * 1.609344).toFixed(1)} km`],
      ["outside", outsideText(s, s.outsideC ?? 0)], ["cabin", outsideText(s, s.cabinC ?? 0)]];
    rows.forEach(([k, v], i) => { const y = cy + 436 + Math.floor(i / 3) * 62, x = x0 + 4 + (i % 3) * 196; text(g, k, x, y, 24, C.dim, "left", false); text(g, v, x, y + 32, 30, C.ink); });
  } else if (panel === "settings") {
    const D = s.display || {};
    label("distances and speeds", Y(0)); label("temperatures", Y(1));
    label(`brightness ${D.brightness ?? 7} of 10`, Y(2) + 26); label(`dark screen: ${D.night === "auto" ? "with the headlights" : D.night === "on" ? "always" : "never"}`, Y(3) + 52);
  } else if (panel === "camera") {
    // (the picture itself is the mirrors' camera, laid over this place in the cabin, src/car/cabin.js)
    g.fillStyle = "#000"; g.fillRect(...CAMERA_RECT);
    text(g, "view behind", x0 + 4, cy + ch - 20, 20, C.dim, "left", false);
  }
}
// where the camera's picture goes on the screen (canvas pixels), its shape the rear-view mirror's picture's (320 by 96,
// cropped)
export const CAMERA_RECT = Object.freeze([1188, 110, 576, 420]);

function paintBar(g, s, C, panel) {
  const [, by, , bh] = REGIONS.bar, cl = s.climate || {}, md = s.media || {};
  g.fillStyle = C.bar; g.fillRect(0, by, W, bh);
  text(g, tempText(s, cl.setC?.driver ?? 21), 128, by + 80, 48, C.ink, "center");
  text(g, tempText(s, cl.setC?.passenger ?? 21), 1657, by + 80, 48, C.ink, "center");
  text(g, String(md.volume ?? 0), 1344, by + 72, 42, C.ink, "center");
  text(g, "vol", 1344, by + 104, 22, C.dim, "center", false);
}

function paintControl(g, c, C, s) {
  const [x, y, w, h] = c.rect;
  if (w <= 0 || h <= 0) return;
  const on = c.on === true, fg = on ? C.onInk : C.ink, cl = s.climate || {};
  g.fillStyle = on ? C.on : C.btn; rrect(g, x, y, w, h, Math.min(12, h / 4)); g.fill();
  const mx = x + w / 2, my = y + h / 2;
  switch (c.id) {
    case "bar-seat-driver": seatGlyph(g, mx - 2, my + 4, fg, cl.seatHeat?.driver ?? 0); return;
    case "bar-seat-passenger": seatGlyph(g, mx - 2, my + 4, fg, cl.seatHeat?.passenger ?? 0); return;
    case "bar-fan": fanGlyph(g, mx, my - 8, fg); text(g, cl.auto ? "A" : String(cl.fan ?? 0), mx, y + h - 12, 20, fg, "center"); return;
    case "bar-defrost-front": defrostGlyph(g, mx, my, fg, false); return;
    case "bar-defrost-rear": defrostGlyph(g, mx, my, fg, true); return;
    case "strip-prev": case "media-prev": triangles(g, mx, my, -1, fg); return;
    case "strip-next": case "media-next": triangles(g, mx, my, 1, fg); return;
    case "strip-play": case "media-play": case "media-pause":
      if (s.media?.playing) { g.fillStyle = fg; g.fillRect(mx - 11, my - 13, 8, 26); g.fillRect(mx + 3, my - 13, 8, 26); }
      else { g.fillStyle = fg; g.beginPath(); g.moveTo(mx - 9, my - 14); g.lineTo(mx + 13, my); g.lineTo(mx - 9, my + 14); g.closePath(); g.fill(); }
      return;
    case "close": g.strokeStyle = fg; g.lineWidth = 4; g.lineCap = "round"; g.beginPath(); g.moveTo(mx - 11, my - 11); g.lineTo(mx + 11, my + 11); g.moveTo(mx + 11, my - 11); g.lineTo(mx - 11, my + 11); g.stroke(); return;
    default: break;
  }
  if (/^(bar-(driver|passenger|volume)-(up|down))$/.test(c.id)) { text(g, c.id.endsWith("up") ? "+" : "-", mx, my + 16, 52, fg, "center"); return; }
  if (c.id.startsWith("route-")) return; // (its words painted over it by paintRoutes)
  if (c.id.startsWith("media-track-")) { text(g, c.label, x + 14, y + h - 9, 24, fg, "left", on, w - 28); return; }
  const px = c.id.startsWith("tile-") ? 20 : w < 100 ? 24 : h >= 60 ? 30 : 27;
  text(g, c.label, mx, my + px * 0.36, px, fg, "center", true, w - 4);
}
function triangles(g, x, y, dir, colour) {
  g.fillStyle = colour;
  for (const dx of [-9, 7]) { g.beginPath(); g.moveTo(x + dx * dir - 9 * dir, y - 12); g.lineTo(x + dx * dir + 7 * dir, y); g.lineTo(x + dx * dir - 9 * dir, y + 12); g.closePath(); g.fill(); }
}
