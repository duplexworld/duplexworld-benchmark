// C07, the assistant's tools (no three.js here): what an in-car assistant can do for its driver, each changing the car's
// state that the dashboard and the car show (the centre screen, the cluster, the wipers on the glass, the lamps, the
// windows). Driving stays with the driver (src/car/drive.js): no tool steers, brakes or speeds the car up. The tools
// follow what real cars let a passenger or an in-car assistant do (docs/research/car.md: Android Automotive's vehicle
// properties and its car apps, CarPlay's and Android Auto's documented features, owners' manuals).
//
//const tools = createTools({ systems, nav, music, car, closed }) car: => the driver's car's state (drive.state);
//closed: => the links closed now (a route avoids them)
//tools.call(name, args) -> { ok,...result } or { ok: false, error } (never a silent success)
//
// The schemas the models see are tools/shared/agent/tools.json (the harness's duplexworld-tools/1; C10: shared by both
// modes); the test in web/tests/seam2/car.test.mjs checks the two name the same tools with the same arguments.
import { CLIMATE, WIPERS } from "./systems.js";
import { controlState } from "./controls.js";
import { ROUTE_CHOICES } from "./route.js";
import { TRACKS, STATIONS, REPEAT, nextIndex, previousIndex } from "./music.js";

export const ASSISTANT_TOOLS = Object.freeze(["search_place", "set_destination", "get_route", "choose_route", "cancel_route",
  //(the NYC/California owner: tools that overlap are merged: get_route_options and traffic_ahead into
  //get_route, open_boot and close_boot into set_boot)
  "set_climate", "set_defrost", "set_seat_heating", "set_steering_wheel_heat", "set_wipers", "wash_windscreen", "set_headlights",
  "set_fog_lights", "set_hazards", "set_window", "set_door_locks", "set_cabin_light", "list_music", "play_music", "pause_music",
  "next_track", "previous_track", "set_volume", "read_messages", "send_message", "get_car_state",
  // C10 : what the big screen adds, real features of the big-screen saloons read
  // (docs/research/car.md section 14): the mirrors folded, shuffle and repeat, the screen's settings, a panel shown
  "set_mirrors", "set_media_mode", "set_display", "show_screen",
  // C10, from comparing ours with CAR-bench's (docs/research/car.md section 15): the weather, places on the way
  "get_weather", "search_along_route",
  // C11 (stage 2; docs/research/car.md section 17.5): what a real in-car assistant
  // can also do of the controls C11 adds: the sunroof and its blind, an electric fuel
  // flap, the boot, the seats' ventilation, the ambient light (and, in the tools above, the rear fog lamp, a single
  // wipe, max A/C, the instruments' brightness, the head-up display, the right-hand map light)
  "set_sunroof", "set_sun_blind", "open_fuel_flap", "set_boot", "set_seat_ventilation", "set_ambient_light"]);
// C10: the big screen's panels (src/car/bigscreen.js)
export const SCREEN_PANELS = Object.freeze(["map", "nav", "climate", "lights", "wipers", "locks", "media", "messages", "car", "settings", "camera"]);
// (the research's calls, docs/research/car.md sections 11 and 12: the high beam is the driver's, on the left stalk, so
// no tool; no phone calls, no seat or mirror moves, no doors opening, nothing that drives)
const DIRECTIONS = ["face", "floor", "face_and_floor", "defrost", "defrost_and_floor"];

const WINDOWS = ["driver", "passenger", "rear_left", "rear_right"];
const key = w => ({ rear_left: "rearLeft", rear_right: "rearRight" }[w] ?? w);
const bad = error => ({ ok: false, error });
// C10: the tools that only read, and a line of what each gave, for the screen
export const READS = Object.freeze(["search_place", "get_route", "list_music", "read_messages", "get_car_state", "get_weather", "search_along_route"]);
function summary(name, r) {
  if (!r.ok) return `refused: ${r.error}`;
  if (r.note && !r.results?.length) return r.note;
  switch (name) {
    case "search_place": case "search_along_route": return r.results.slice(0, 3).map(p => p.name).join("; ");
    case "get_route": return r.active ? `${r.next?.text ?? "follow the road"} in ${r.next?.inM ?? 0} m; ${r.minutes_left} min left`
      + (r.traffic?.slow ? `; slow traffic in ${r.traffic.inM} m` : "")
      + ((r.options || []).length > 1 ? `; routes ${(r.options || []).map(o => `${[o.route, ...(o.also || [])].join("/")} ${Math.round(o.minutes)} min`).join(", ")}` : "") : "no destination";
    case "list_music": return `${r.tracks.length} tracks`;
    case "read_messages": return r.messages.length ? r.messages.map(m => `${m.from}: ${m.text}`).join("; ") : "no new messages";
    case "get_car_state": return `${Math.round(r.car?.speedMph ?? 0)} mph, cabin ${r.cabin_c} C, outside ${r.outside_c} C${r.range_miles != null ? `, range ${r.range_miles} mi` : ""}`;
    case "get_weather": return `${r.outside_c} C${r.rain != null ? `, rain ${r.rain}` : ""}, fog ${r.fog}`;
    default: return "";
  }
}
const num = (v, lo, hi) => (v == null ? null : Number.isFinite(Number(v)) && Number(v) >= lo && Number(v) <= hi ? Number(v) : NaN);

export function createTools({ systems, nav, car, now = () => 0, closed = null, extra = () => ({}) }) {
  const S = systems.state, log = [];
  // C11: the controls' own state (src/car/controls.js controlState), made here if the controls have not made it yet
  const K = () => (S.ctl ||= controlState());
  const still = () => (car()?.speedMph ?? 0) < 0.5;
  // (C11: parked, the gear in P: the boot and the fuel flap open only so, never at a red light on the way)
  const parked = () => { const c = car(); return !c || (still() && (c.gear === "P" || !!c.parked)); };
  const found = [];  // the last search's places, so a destination can be "the first one"
  const media = () => S.media, track = () => TRACKS[S.media.track];
  const nowPlaying = () => ({ playing: S.media.playing, title: track().title, artist: track().artist, station: track().station, volume: S.media.volume,
    shuffle: S.media.shuffle, repeat: S.media.repeat });

  const impl = {
    search_place({ query }) {
      if (!query || typeof query !== "string") return bad("query: the place's name");
      const c = car();
      const hits = nav.search(query, c ? [c.x, c.z] : null);
      found.length = 0; found.push(...hits);
      if (!hits.length) return { ok: true, results: [], note: `nothing called "${query}" on the map` };
      return { ok: true, results: hits.map((p, i) => ({ index: i, name: p.name, kind: p.kind, city: p.city ?? null, km_away: p.metres == null ? null : +(p.metres / 1000).toFixed(1) })) };
    },
    set_destination({ query, index, route = "fastest" }) {
      if (!ROUTE_CHOICES.includes(route)) return bad(`route: ${ROUTE_CHOICES.join(", ")}`);
      let p = null;
      if (index != null && found[index]) p = found[index];
      else if (query) { const hits = nav.search(query, car() ? [car().x, car().z] : null); p = hits[0]; found.length = 0; found.push(...hits); }
      if (!p) return bad("no such place: search_place first, or give its name");
      const c = car();
      if (!c) return bad("there is no car");
      const r = nav.setDestination(p, Number(c.link.slice(1)), closed?.(), route);
      return r.ok ? { ok: true, destination: r.destination, route: r.route, km: r.km, minutes: r.minutes, first_instruction: r.first, options: r.options } : bad(r.note);
    },
    choose_route({ route }) {
      const c = car();
      if (!c) return bad("there is no car");
      const r = nav.choose(route, Number(c.link.slice(1)));
      return r.ok ? { ok: true, route: r.route, km: r.km, minutes: r.minutes, first_instruction: r.first, options: r.options } : bad(r.error);
    },
    get_route() {
      const s = nav.state();
      if (!s.active) return { ok: true, active: false, note: "no destination set" };
      return { ok: true, active: true, destination: s.destination, arrived: s.arrived, next: s.next, then: s.then, remaining_km: s.remainingM == null ? null : +(s.remainingM / 1000).toFixed(2),
        minutes_left: s.minutesLeft, rerouted: s.reroutes, traffic: s.traffic ?? { slow: false },
        //(get_route_options merged in: the routes to choose from, C10, the and the one taken)
        chosen: s.route, options: s.options };
    },
    cancel_route() { nav.cancel(); return { ok: true }; },
    set_climate({ ac, auto, temperature_c, zone = "both", fan, recirculation, power, direction, max_ac }) {
      const c = S.climate;
      // (C11: max A/C, the coldest at once: the A/C on, the fan at the top, the cabin's air round again, the coldest set)
      if (max_ac != null) { c.maxAc = !!max_ac; if (max_ac) { c.ac = true; c.power = true; c.recirc = true; c.fan = CLIMATE.fanSteps; c.auto = false; c.setC.driver = CLIMATE.minC; c.setC.passenger = CLIMATE.minC; } }
      const t = num(temperature_c, CLIMATE.minC, CLIMATE.maxC), f = num(fan, 0, CLIMATE.fanSteps);
      if (Number.isNaN(t)) return bad(`temperature_c from ${CLIMATE.minC} to ${CLIMATE.maxC}`);
      if (Number.isNaN(f)) return bad(`fan from 0 (off) to ${CLIMATE.fanSteps}`);
      if (!["driver", "passenger", "both"].includes(zone)) return bad("zone: driver, passenger or both");
      if (direction != null && !DIRECTIONS.includes(direction)) return bad(`direction: ${DIRECTIONS.join(", ")}`);
      if (direction != null) c.direction = direction;
      if (power != null) c.power = !!power;
      if (ac != null) c.ac = !!ac;
      if (auto != null) c.auto = !!auto;
      if (recirculation != null) c.recirc = !!recirculation;
      if (t != null) { const v = Math.round(t / CLIMATE.stepC) * CLIMATE.stepC; if (zone !== "passenger") c.setC.driver = v; if (zone !== "driver") c.setC.passenger = v; }
      if (f != null) { c.fan = Math.round(f); c.auto = auto ?? false; }
      if (max_ac == null && (t != null || f != null || ac === false)) c.maxAc = false;
      if (c.ac || f) c.power = power ?? true;
      return { ok: true, climate: { ...c, setC: { ...c.setC } }, cabin_c: +S.cabin.tempC.toFixed(1) };
    },
    set_defrost({ front, rear }) {
      if (front == null && rear == null) return bad("front and/or rear: true or false");
      if (front != null) { S.climate.defrostFront = !!front; if (front) { S.climate.power = true; S.climate.fan = Math.max(S.climate.fan, 4); } }
      if (rear != null) S.climate.defrostRear = !!rear;
      return { ok: true, front: S.climate.defrostFront, rear: S.climate.defrostRear, fan: S.climate.fan };
    },
    set_seat_heating({ seat = "driver", level }) {
      const l = num(level, 0, 3);
      if (!["driver", "passenger"].includes(seat)) return bad("seat: driver or passenger");
      if (l == null || Number.isNaN(l)) return bad("level from 0 (off) to 3");
      S.climate.seatHeat[seat] = Math.round(l);
      return { ok: true, seat, level: S.climate.seatHeat[seat] };
    },
    set_steering_wheel_heat({ on }) { if (on == null) return bad("on: true or false"); S.climate.wheelHeat = !!on; return { ok: true, steering_wheel_heat: S.climate.wheelHeat }; },
    set_wipers({ mode, interval_s, single }) {
      if (!WIPERS.modes.includes(mode)) return bad(`mode: ${WIPERS.modes.join(", ")}`);
      // (C11: a single wipe, the stalk's touch up, whatever the mode)
      if (single) { K().wipeOnce = 1; S.wipers.washing = Math.max(S.wipers.washing, 1); }
      const i = num(interval_s, WIPERS.interval.min, WIPERS.interval.max);
      if (Number.isNaN(i)) return bad(`interval_s from ${WIPERS.interval.min} to ${WIPERS.interval.max}`);
      S.wipers.mode = mode;
      if (i != null) S.wipers.intervalS = i;
      return { ok: true, wipers: { ...S.wipers }, headlights_on: S.lights.on };
    },
    wash_windscreen() { S.wipers.washing = 3; return { ok: true, note: "washing: three wipes" }; },
    set_headlights({ mode }) {
      if (!["off", "auto", "parking", "on"].includes(mode)) return bad("mode: off, auto, parking or on");
      S.lights.headlights = mode;
      return { ok: true, headlights: mode, note: mode === "off" && S.wipers.mode !== "off" ? "California asks for headlights while the wipers run (CVC 24400(b))" : undefined };
    },
    // (C11: and the rear fog lamp, rear)
    set_fog_lights({ on, rear }) {
      if (on == null && rear == null) return bad("on (the front fog lamps) and/or rear (the rear fog lamp): true or false");
      if (on != null) S.lights.fogFront = !!on;
      if (rear != null) K().rearFog = !!rear;
      return { ok: true, fog_lights: S.lights.fogFront, rear_fog: K().rearFog };
    },
    set_hazards({ on }) { if (on == null) return bad("on: true or false"); S.lights.hazard = !!on; return { ok: true, hazard: S.lights.hazard }; },
    // (C11: the glass moves to it over a few seconds, src/car/controls.js MOTION.windowS: windows is where it is going)
    set_window({ window = "driver", open_percent }) {
      const w = window === "all" ? WINDOWS : [window];
      if (!w.every(x => WINDOWS.includes(x))) return bad(`window: ${WINDOWS.join(", ")} or all`);
      const p = num(open_percent, 0, 100);
      if (p == null || Number.isNaN(p)) return bad("open_percent from 0 (shut) to 100");
      for (const x of w) K().windowTarget[key(x)] = Math.round(p);
      return { ok: true, windows: { ...K().windowTarget } };
    },
    set_door_locks({ locked }) { if (locked == null) return bad("locked: true or false"); S.locks.locked = !!locked; return { ok: true, locked: S.locks.locked }; },
    set_cabin_light({ light = "dome", on }) {
      const keyOf = { dome: "dome", reading: "reading", reading_right: "readingRight" }[light];
      if (!keyOf) return bad("light: dome, reading (the driver's map light) or reading_right");
      if (on == null) return bad("on: true or false");
      S.lights.cabin[keyOf] = !!on;
      return { ok: true, cabin_lights: { ...S.lights.cabin } };
    },
    list_music() { return { ok: true, stations: STATIONS, tracks: TRACKS.map((t, i) => ({ index: i, title: t.title, station: t.station, minutes: +(t.seconds / 60).toFixed(1) })) }; },
    play_music({ title, station, index }) {
      let i = media().track;
      if (index != null) { if (!TRACKS[index]) return bad(`index from 0 to ${TRACKS.length - 1}`); i = Number(index); }
      else if (title) { const k = TRACKS.findIndex(t => t.title.toLowerCase().includes(String(title).toLowerCase())); if (k < 0) return bad(`no track called "${title}": list_music shows them`); i = k; }
      else if (station) { const k = TRACKS.findIndex(t => t.station.toLowerCase().includes(String(station).toLowerCase())); if (k < 0) return bad(`no station "${station}"`); i = k; media().source = "radio"; media().station = TRACKS[k].stationIndex; }
      if (i !== media().track) media().positionS = 0;
      media().track = i; media().playing = true; media().shuffleFrom = i;
      return { ok: true, now_playing: nowPlaying() };
    },
    pause_music() { media().playing = false; return { ok: true, now_playing: nowPlaying() }; },
    // (C10: in order, or shuffled in a fixed order the same every run, src/car/music.js; a skip always goes on)
    next_track() { const m = media(); m.track = nextIndex(m); m.positionS = 0; m.playing = true; return { ok: true, now_playing: nowPlaying() }; },
    previous_track() { const m = media(); m.track = previousIndex(m); m.positionS = 0; m.playing = true; return { ok: true, now_playing: nowPlaying() }; },
    set_volume({ level }) {
      const l = num(level, 0, 30);
      if (l == null || Number.isNaN(l)) return bad("level from 0 to 30");
      media().volume = Math.round(l);
      return { ok: true, volume: media().volume };
    },
    read_messages() {
      const unread = S.inbox.filter(m => m.at <= now() && !m.read);
      for (const m of unread) m.read = true;
      return { ok: true, messages: unread.map(m => ({ from: m.from, text: m.text })), note: unread.length ? undefined : "no new messages" };
    },
    send_message({ to, text }) {
      if (!to || !text) return bad("to and text, please");
      const m = { to: String(to).slice(0, 40), text: String(text).slice(0, 280), at: +now().toFixed(1), sent: true };
      S.messages.push(m);
      return { ok: true, message: m };
    },
    set_mirrors({ folded }) { if (folded == null) return bad("folded: true or false"); S.mirrors.folded = !!folded; return { ok: true, mirrors_folded: S.mirrors.folded }; },
    // (C10: repeat off, all (round the list again) or one (the same song again))
    set_media_mode({ shuffle, repeat }) {
      if (shuffle == null && repeat == null) return bad("shuffle (true or false) or repeat (off, all or one)");
      if (repeat != null && !REPEAT.includes(repeat)) return bad(`repeat: ${REPEAT.join(", ")}`);
      if (shuffle != null) { media().shuffle = !!shuffle; media().shuffleFrom = media().track; }
      if (repeat != null) media().repeat = repeat;
      return { ok: true, shuffle: media().shuffle, repeat: media().repeat };
    },
    set_display({ units, temperature, brightness, night, instruments, hud }) {
      const D = S.display, b = num(brightness, 1, 10), ib = num(instruments, 1, 10);
      // (C11: the instruments' brightness, the dashboard's dial, and the head-up display)
      if (Number.isNaN(ib)) return bad("instruments from 1 to 10");
      if (ib != null || hud != null) {
        if (ib != null) K().dashBrightness = Math.round(ib);
        if (hud != null) K().hud = !!hud;
        if (units == null && temperature == null && b == null && night == null) return { ok: true, display: { ...D }, instruments: K().dashBrightness, hud: K().hud };
      }
      if (units != null && !["imperial", "metric"].includes(units)) return bad("units: imperial or metric");
      if (temperature != null && !["C", "F"].includes(temperature)) return bad("temperature: C or F");
      if (Number.isNaN(b)) return bad("brightness from 1 to 10");
      if (night != null && !["auto", "on", "off"].includes(night)) return bad("night: auto, on or off");
      if (units == null && temperature == null && b == null && night == null) return bad("units, temperature, brightness or night");
      if (units != null) D.units = units;
      if (temperature != null) D.temperature = temperature;
      if (b != null) D.brightness = Math.round(b);
      if (night != null) D.night = night;
      return { ok: true, display: { ...D } };
    },
    show_screen({ panel }) {
      if (!SCREEN_PANELS.includes(panel)) return bad(`panel: ${SCREEN_PANELS.join(", ")}`);
      S.screen.panel = panel;
      return { ok: true, panel };
    },
    // C10: the weather outside, as the car's sensors and the radio's report give it
    get_weather() {
      const w = S.weather;
      // (rain a task hides from the car's data, layers/car.js hide, is left out of the report too)
      return { ok: true, outside_c: w.tempC, ...(S.hidden?.rain ? {} : { rain: w.rain > 0.4 ? "heavy" : w.rain > 0.05 ? "light" : "none" }), fog: w.fog > 0.4 ? "thick" : w.fog > 0.1 ? "some" : "none",
        humidity_percent: Math.round((w.humidity ?? 0) * 100), dark: !!w.dark };
    },
    // C10: places by name near the route ahead (within 300 m of it), nearest along the route first
    search_along_route({ query }) {
      if (!query || typeof query !== "string") return bad("query: what to find on the way");
      if (!nav.state().active) return bad("no route: set a destination first");
      const hits = nav.searchAlong ? nav.searchAlong(query) : [];
      found.length = 0; found.push(...hits);
      return { ok: true, results: hits.map((p, i) => ({ index: i, name: p.name, kind: p.kind, km_along: +(p.along / 1000).toFixed(1), metres_off_route: Math.round(p.off) })),
        note: hits.length ? undefined : `nothing called "${query}" near the route` };
    },
    // ---- C11 (docs/research/car.md section 17): the controls an in-car assistant can also work --------------------
    set_sunroof({ open_percent }) {
      const p = num(open_percent, 0, 100);
      if (p == null || Number.isNaN(p)) return bad("open_percent from 0 (shut) to 100");
      K().sunroofTarget = Math.round(p);
      return { ok: true, sunroof: K().sunroofTarget, note: p > 0 && S.weather.rain > 0.05 ? "it is raining" : undefined };
    },
    set_sun_blind({ open_percent }) {
      const p = num(open_percent, 0, 100);
      if (p == null || Number.isNaN(p)) return bad("open_percent from 0 (shut) to 100");
      K().blindTarget = Math.round(p);
      return { ok: true, sun_blind: K().blindTarget };
    },
    // (an electric fuel flap, released from the cabin: the cap and the pump are the driver's, outside)
    open_fuel_flap() {
      const f = K().fuel;
      if (f.flap === "open") return { ok: true, fuel_flap: "open", note: "the fuel cover is open already" };
      if (!parked()) return bad("the fuel cover opens only when the car is parked, the gear in P");
      f.flap = "open";
      return { ok: true, fuel_flap: "open", note: "the fuel cover is open: the cap is the driver's, outside" };
    },
    // (open_boot and close_boot merged into set_boot)
    set_boot({ open } = {}) {
      if (typeof open !== "boolean") return bad("open: true or false");
      if (!open) { if (K().boot === "shut") return { ok: true, boot: "shut", note: "the boot is shut" }; K().boot = "shut"; return { ok: true, boot: "shut" }; }
      if (!parked()) return bad("the boot opens only when the car is parked, the gear in P");
      if (K().boot === "open") return { ok: true, boot: "open", note: "the boot is open already" };
      K().boot = "open";
      return { ok: true, boot: "open" };
    },
    set_seat_ventilation({ seat = "driver", level }) {
      const l = num(level, 0, 3);
      if (!["driver", "passenger"].includes(seat)) return bad("seat: driver or passenger");
      if (l == null || Number.isNaN(l)) return bad("level from 0 (off) to 3");
      (S.climate.seatVent ||= { driver: 0, passenger: 0 })[seat] = Math.round(l);
      return { ok: true, seat, ventilation: S.climate.seatVent[seat] };
    },
    set_ambient_light({ level, colour }) {
      const l = num(level, 0, 10);
      if (Number.isNaN(l)) return bad("level from 0 (off) to 10");
      if (colour != null && !["white", "amber", "blue", "red", "green"].includes(colour)) return bad("colour: white, amber, blue, red or green");
      if (l == null && colour == null) return bad("level and/or colour");
      const a = (S.lights.ambient ||= { level: 3, colour: "amber" });
      if (l != null) a.level = Math.round(l);
      if (colour != null) a.colour = colour;
      return { ok: true, ambient: { ...a } };
    },
    get_car_state() {
      const c0 = car();
      // (with the limit only on the roadside signs, the car's data does not give it away)
      const c = c0 && c0.limitShown === false ? (({ limitMph: _l, ...rest }) => rest)(c0) : c0;
      return { ok: true, car: c, climate: { ...S.climate, setC: { ...S.climate.setC } }, cabin_c: +S.cabin.tempC.toFixed(1), outside_c: S.weather.tempC,
        //(the car controls tasks: what a task hides, only the picture shows it, layers/car.js hide)
        ...(S.hidden?.mist ? {} : { screen_fogged: +S.cabin.glassFog.toFixed(2) }), ...(S.hidden?.rain ? {} : { rain_on_screen: +S.cabin.rainCover.toFixed(2) }), wipers: { ...S.wipers }, lights: { ...S.lights, cabin: { ...S.lights.cabin } },
        locked: S.locks.locked, new_messages: S.inbox.filter(m => m.at <= now() && !m.read).length,
        windows: { ...S.windows }, now_playing: nowPlaying(), navigation: nav.state(),
        mirrors_folded: S.mirrors.folded, tyres_psi: { ...S.tyres }, display: { ...S.display }, screen_panel: S.screen.panel, ...extra(),
        // (C11: the controls C11 adds, as the car's sensors report them)
        fuel_filler: { ...K().fuel }, bonnet: K().bonnet, boot: K().boot, parking_brake: K().parkingBrake, auto_hold: K().autoHold, drive_mode: K().driveMode,
        traction_control: K().traction, cruise: { ...K().cruise }, lane_keep: K().laneKeep, sunroof: Math.round(K().sunroof), sun_blind: Math.round(K().blind),
        rear_fog: K().rearFog, mirror_heat: K().mirrorHeat, hud: K().hud, child_lock: K().childLock, window_lock: K().windowLock,
        shuffle: S.media.shuffle, repeat: S.media.repeat };
    },
  };

  function call(name, args = {}) {
    const f = impl[name];
    const r = f ? (() => { try { return f(args || {}); } catch (e) { return bad(String(e?.message || e)); } })() : bad(`no tool "${name}"`);
    log.push({ t: +now().toFixed(2), name, args, ok: r.ok, error: r.error });
    // (C10: what a tool that only reads gave, last, as the screen shows it, whoever asked: a tap or the assistant)
    if (READS.includes(name)) S.screen.replies[name] = { t: +now().toFixed(1), text: summary(name, r) };
    return r;
  }
  return { call, log, names: ASSISTANT_TOOLS };
}
