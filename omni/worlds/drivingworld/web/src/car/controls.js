//C11 (stage 2; the maintainers: "look out for so many controls that cars usually
// have, even the tactile buttons as well ... make it as detailed as possible"): the car's cabin controls, physical and
// on the screen, and the sequences some of them start (the fuel filler, the bonnet, the boot), as plain data and small
// state machines (no three.js here). What a modern car has, where each control sits and what kind it is (a button, a
// switch, a stalk, a dial) come from docs/research/car.md section 17; each figure says where it comes from, or "ours".
//
//const ctl = createControls({ systems, car, atFuel, tools, drive }) car: => { speedMph, parked, gear, engine } of
//the driver's car; atFuel: => the fuel station it stands at, or null; tools and drive the
//assistant's tools and the driver's commands a control goes through
//ctl.use(id, value) -> { ok, note } or { ok: false, error } one control, by its id (CONTROLS)
//ctl.step(dt, tank) what moves over time: the windows' glass, the mirrors folding, the sunroof, a button's press,
//and the fuel flowing into tank { capacity, litres, add(l) }
//
//Who may use each control (decided under the delegated calls, docs/research/car.md section 17.5):
// (section 17.6 says what is left out and why: a saloon's absent rear wiper, headlamp washers, a mirror heat button.)
// "driver" are the driver's alone (the driver's commands, tools/shared/user/tools.json: the gear, the parking brake,
// cruise control, the indicators, the driving aids, the seat, the mirrors' aim, the window and child locks, and every
// step a person does outside the car: the fuel cap, the nozzle, the bonnet's catch); "both" the assistant may work too
// (tools/shared/agent/tools.json), as a real in-car assistant can: the climate, the media, the lights' and wipers'
// settings, the windows, the locks, the mirrors' fold, the sunroof, the fuel flap where it is electric, the boot.
// Nothing that moves the car, nor its safety systems, is ever the assistant's.
//
// Each control is drawn in the cabin (src/car/cabin.js, its mesh named car:ctl:<id>) or on the big screen
// (src/car/bigscreen.js), and changes something drawn: a switch lit, the glass moving, a mirror swinging in, the
// fuel cover opening on the body, a tell-tale on the screen's strip.

import { FLASH_PER_MIN } from "./systems.js";

// the figures (docs/research/car.md section 17)
export const MOTION = Object.freeze({
  windowUpS: 3.6,     // s for a window's full travel up, one-touch (a measured mean of 3.63 s, section 17.4)
  windowDownS: 2.8,   // and down (2.78 s)
  mirrorFoldS: 2.0,   // s for the side mirrors to swing in or out (our estimate: no free source states it)
  sunroofS: 6.0,      // s for the sunroof's full travel (ours)
  blindS: 5.0,        // s for its blind (ours)
  pressS: 0.25,       // s a button stays down when pressed (drawn; ours)
  seatStep: 1,        // one press of a seat switch: one step of ten (ours)
  mirrorStepDeg: 1,   // one press of the mirrors' joystick: a degree, at most 10 either way (ours)
});
// the fuel: 10 US gallons a minute at most from a car's pump nozzle (40 CFR 1090.1550(b)); we use 8 gallons a minute
// (30 litres a minute; no free survey of the rates pumps give was found); the nozzle's own shut-off at full
// (nearM, ours: the car within this of a station's canopy's middle stands at its pumps)
export const FUEL = Object.freeze({ litresPerMin: 30, nearM: 35 });

// the controls: id, the group, the kind, where it sits, who may use it, the key (the viewer's keyboard, where natural),
// and its label (docs/research/car.md section 17 lists each with its source)
const C = (id, group, kind, place, who, label, key = null) => Object.freeze({ id, group, kind, place, who, label, key });
export const CONTROLS = Object.freeze([
  // the driver's door: the windows, their lock, the mirrors' selector, aim and fold, the locks
  C("window-driver", "windows", "switch", "door", "both", "driver's window"),
  C("window-passenger", "windows", "switch", "door", "both", "passenger's window"),
  C("window-rear-left", "windows", "switch", "door", "both", "rear left window"),
  C("window-rear-right", "windows", "switch", "door", "both", "rear right window"),
  C("window-lock", "windows", "button", "door", "driver", "window lock"),
  C("child-lock", "doors", "button", "door", "driver", "child lock"),
  C("mirror-select", "mirrors", "switch", "door", "driver", "mirror selector (left or right)"),
  C("mirror-up", "mirrors", "button", "door", "driver", "mirror aim up"),
  C("mirror-down", "mirrors", "button", "door", "driver", "mirror aim down"),
  C("mirror-left", "mirrors", "button", "door", "driver", "mirror aim left"),
  C("mirror-right", "mirrors", "button", "door", "driver", "mirror aim right"),
  C("mirror-fold", "mirrors", "button", "door", "both", "fold the mirrors in or out", "KeyX"),
  C("lock", "doors", "button", "door", "both", "lock the doors"),
  C("unlock", "doors", "button", "door", "both", "unlock the doors"),
  // the dashboard left of the wheel: the lights' dial, the fog lamps, the instruments' brightness, the releases
  C("lights-dial", "lights", "dial", "dash-left", "both", "lights: off, auto, side lights, dipped", "KeyL"),
  C("fog-front", "lights", "button", "dash-left", "both", "front fog lamps"),
  C("fog-rear", "lights", "button", "dash-left", "both", "rear fog lamp"),
  C("dash-brightness", "lights", "dial", "dash-left", "both", "instrument brightness"),
  C("fuel-flap", "fuel", "button", "dash-left", "both", "fuel flap release", "KeyY"),
  C("boot-release", "boot", "button", "dash-left", "both", "boot release", "KeyT"),
  C("bonnet-release", "bonnet", "lever", "footwell", "driver", "bonnet release lever"),
  // the steering wheel's buttons
  C("wheel-volume-up", "media", "button", "wheel", "both", "volume up"),
  C("wheel-volume-down", "media", "button", "wheel", "both", "volume down"),
  C("wheel-next", "media", "button", "wheel", "both", "next track"),
  C("wheel-previous", "media", "button", "wheel", "both", "previous track"),
  C("wheel-voice", "assistant", "button", "wheel", "driver", "voice: talk to the assistant"),
  C("wheel-call", "phone", "button", "wheel", "driver", "answer or end a call"),
  C("cruise-on", "cruise", "button", "wheel", "driver", "cruise control on or off", "KeyC"),
  C("cruise-set", "cruise", "button", "wheel", "driver", "cruise: set (or slower)", "KeyN"),
  C("cruise-resume", "cruise", "button", "wheel", "driver", "cruise: resume (or faster)"),
  C("cruise-cancel", "cruise", "button", "wheel", "driver", "cruise: cancel"),
  C("cruise-gap", "cruise", "button", "wheel", "driver", "cruise: the gap to the car ahead"),
  C("lane-keep", "aids", "button", "wheel", "driver", "lane keeping on or off"),
  C("wheel-menu", "cluster", "button", "wheel", "driver", "the strip's next page"),
  C("wheel-ok", "cluster", "button", "wheel", "driver", "the strip's page back to the drive"),
  C("horn", "signals", "button", "wheel", "driver", "horn", "KeyH"),
  // the stalks
  C("indicate-left", "signals", "stalk", "left-stalk", "driver", "indicate left (a touch: three flashes)", "KeyI"),
  C("indicate-right", "signals", "stalk", "left-stalk", "driver", "indicate right (a touch: three flashes)", "KeyO"),
  C("main-beam", "lights", "stalk", "left-stalk", "driver", "main beam on or off"),
  C("flash", "lights", "stalk", "left-stalk", "driver", "flash the headlights"),
  C("wipers-stalk", "wipers", "stalk", "right-stalk", "both", "front wipers: off, auto, intermittent, low, high"),
  C("wipe-once", "wipers", "stalk", "right-stalk", "both", "a single wipe"),
  C("washer", "wipers", "stalk", "right-stalk", "both", "washer"),
  // the centre console
  C("gear", "driving", "lever", "console", "driver", "gear: P, R, N, D", "KeyG"),
  C("parking-brake", "driving", "switch", "console", "driver", "electric parking brake", "KeyB"),
  C("auto-hold", "driving", "button", "console", "driver", "auto hold"),
  C("drive-mode", "driving", "button", "console", "driver", "drive mode: comfort, eco, sport"),
  C("traction-off", "aids", "button", "console", "driver", "traction control off"),
  C("start-stop", "driving", "button", "console", "driver", "engine start and stop"),
  C("auto-start-stop", "aids", "button", "console", "driver", "automatic engine stop at rest, off"),
  C("park-sensors", "parking", "button", "console", "driver", "parking sensors on or off"),
  C("camera-360", "parking", "button", "console", "both", "the camera round the car"),
  C("hazard", "signals", "button", "console", "both", "hazard warning lamps", "KeyZ"),
  // the overhead console and the visors
  C("map-light-left", "cabin-lights", "button", "overhead", "both", "map light, left"),
  C("map-light-right", "cabin-lights", "button", "overhead", "both", "map light, right"),
  C("dome-light", "cabin-lights", "button", "overhead", "both", "dome light"),
  C("sunroof", "roof", "switch", "overhead", "both", "sunroof: shut, tilted, open"),
  C("sun-blind", "roof", "switch", "overhead", "both", "the sunroof's blind"),
  C("sos", "phone", "button", "overhead", "driver", "SOS emergency call"),
  C("visor-left", "visors", "lever", "headlining", "driver", "driver's sun visor (its mirror's light with it)"),
  C("visor-right", "visors", "lever", "headlining", "driver", "passenger's sun visor"),
  // the driver's seat, on the seat's side
  C("seat-forward", "seat", "switch", "seat", "driver", "seat forward"),
  C("seat-back", "seat", "switch", "seat", "driver", "seat back"),
  C("seat-up", "seat", "switch", "seat", "driver", "seat up"),
  C("seat-down", "seat", "switch", "seat", "driver", "seat down"),
  C("recline-forward", "seat", "switch", "seat", "driver", "seat back more upright"),
  C("recline-back", "seat", "switch", "seat", "driver", "seat back reclined"),
  C("lumbar-more", "seat", "switch", "seat", "driver", "lumbar support more"),
  C("lumbar-less", "seat", "switch", "seat", "driver", "lumbar support less"),
  C("seat-memory-1", "seat", "button", "door", "driver", "seat memory 1 (press: go; with SET: keep)"),
  C("seat-memory-2", "seat", "button", "door", "driver", "seat memory 2"),
  C("seat-memory-set", "seat", "button", "door", "driver", "seat memory SET"),
  // the head-up display
  C("hud", "display", "button", "dash-left", "both", "head-up display on or off"),
  // the sequences' steps a person does outside the car (the driver's commands), drawn on the body
  C("fuel-cap-off", "fuel", "outside", "body", "driver", "unscrew the fuel cap"),
  C("fuel-cap-on", "fuel", "outside", "body", "driver", "screw the fuel cap back on (it clicks)"),
  C("nozzle-in", "fuel", "outside", "body", "driver", "the pump's nozzle into the filler"),
  C("pump-start", "fuel", "outside", "body", "driver", "start the pump"),
  C("pump-stop", "fuel", "outside", "body", "driver", "stop the pump"),
  C("nozzle-out", "fuel", "outside", "body", "driver", "the nozzle back on the pump"),
  C("fuel-flap-shut", "fuel", "outside", "body", "driver", "push the fuel cover shut"),
  C("bonnet-catch", "bonnet", "outside", "body", "driver", "the bonnet's safety catch, under its front edge"),
  C("bonnet-lift", "bonnet", "outside", "body", "driver", "lift the bonnet onto its strut"),
  C("bonnet-shut", "bonnet", "outside", "body", "driver", "shut the bonnet"),
  C("boot-shut", "boot", "outside", "body", "both", "shut the boot"),
]);
export const CONTROL_IDS = Object.freeze(CONTROLS.map(c => c.id));
const byId = new Map(CONTROLS.map(c => [c.id, c]));
export const controlOf = id => byId.get(id) || null;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const LIGHT_DIAL = ["off", "auto", "parking", "on"];
const WIPER_STALK = ["off", "auto", "intermittent", "low", "high"];
const GEARS = ["P", "R", "N", "D"];
const MODES = ["comfort", "eco", "sport"];

// the state the controls add to the car's systems (src/car/systems.js state; plain data, recorded)
export function controlState() {
  return {
    fuel: { flap: "shut", cap: "on", nozzle: false, pumping: false, litres: null, pumped: 0 },
    bonnet: "shut",      // shut, released (the cabin's lever pulled), unlatched (the safety catch), open
    boot: "shut",        // shut, open
    parkingBrake: true, autoHold: false, driveMode: "comfort", traction: true, autoStartStop: true, laneKeep: true,
    cruise: { on: false, set: false, mph: 0, gap: 3 },
    parkSensors: true, camera360: false,
    indicator: { side: null, left: 0 },
    windowLock: false, childLock: false,
    windowTarget: { driver: 0, passenger: 0, rearLeft: 0, rearRight: 0 },
    mirrorFold: 0,       // 0 out, 1 folded in (the mirrors swinging between)
    mirrorAim: { select: "left", left: { h: 0, v: 0 }, right: { h: 0, v: 0 } }, mirrorHeat: false,
    sunroof: 0, sunroofTarget: 0, blind: 0, blindTarget: 0,
    visors: { left: false, right: false },
    seat: { fore: 5, height: 5, recline: 5, lumbar: 5, memory: { 1: null, 2: null }, setArmed: false },
    hud: false, dashBrightness: 7, rearFog: false, wipeOnce: 0,
    voice: 0, cluster: 0, sos: false,
    pressed: {},         // id -> seconds it stays drawn down
  };
}

const WINDOW_KEYS = { "window-driver": "driver", "window-passenger": "passenger", "window-rear-left": "rearLeft", "window-rear-right": "rearRight" };

export function createControls({ systems, car = () => null, atFuel = () => null, tools = null, drive = null }) {
  const S = systems.state;
  if (!S.ctl) S.ctl = controlState();
  const K = S.ctl;
  const ok = note => ({ ok: true, note });
  const no = error => ({ ok: false, error });
  const still = () => { const c = car(); return !c || (c.speedMph ?? 0) < 0.5; };
  const parked = () => { const c = car(); return !c || !!c.parked || c.gear === "P"; };
  const tool = (name, args) => (tools ? tools.call(name, args) : no("no tools"));
  const command = (name, args) => (drive ? drive.command(name, args) : no("no driver's commands"));

  // one control: v its value where it takes one (a window's percent, a gear, a dial's setting), else a press
  function use(id, v = undefined) {
    const c = byId.get(id);
    if (!c) return no(`no control "${id}"`);
    const r = apply(c, v);
    if (r.ok) K.pressed[id] = MOTION.pressS;
    return r;
  }

  function apply(c, v) {
    const id = c.id;
    if (id in WINDOW_KEYS) {
      const k = WINDOW_KEYS[id];
      // (the driver's window lock: the passengers' switches dead, the driver's own still works; here the driver's
      // door holds all four switches, as a car's does, so the lock stops nothing pressed from it)
      const to = v == null ? (K.windowTarget[k] > 0 ? 0 : 100) : clamp(Math.round(Number(v)), 0, 100);
      if (!Number.isFinite(to)) return no("a window: 0 (shut) to 100 (open)");
      K.windowTarget[k] = to;
      return ok(to === 0 ? `${c.label} going up` : `${c.label} going down to ${to} percent open`);
    }
    switch (id) {
      case "window-lock": K.windowLock = v == null ? !K.windowLock : !!v; return ok(K.windowLock ? "the passengers' window switches locked" : "window switches unlocked");
      case "child-lock": K.childLock = v == null ? !K.childLock : !!v; return ok(K.childLock ? "the rear doors will not open from inside" : "child lock off");
      case "mirror-select": K.mirrorAim.select = v === "left" || v === "right" ? v : K.mirrorAim.select === "left" ? "right" : "left"; return ok(`aiming the ${K.mirrorAim.select} mirror`);
      case "mirror-up": case "mirror-down": case "mirror-left": case "mirror-right": {
        if (K.mirrorFold > 0.01) return no("the mirrors are folded: fold them out first");
        const m = K.mirrorAim[K.mirrorAim.select], d = MOTION.mirrorStepDeg * (v == null ? 1 : clamp(Number(v) || 1, 1, 10));
        if (id === "mirror-up") m.v = clamp(m.v + d, -10, 10); else if (id === "mirror-down") m.v = clamp(m.v - d, -10, 10);
        else if (id === "mirror-left") m.h = clamp(m.h - d, -10, 10); else m.h = clamp(m.h + d, -10, 10);
        return ok(`the ${K.mirrorAim.select} mirror aimed ${m.h} degrees across, ${m.v} up`);
      }
      case "mirror-fold": return tool("set_mirrors", { folded: v == null ? !S.mirrors.folded : !!v });
      case "lock": return tool("set_door_locks", { locked: true });
      case "unlock": return tool("set_door_locks", { locked: false });
      case "lights-dial": {
        const to = LIGHT_DIAL.includes(v) ? v : LIGHT_DIAL[(LIGHT_DIAL.indexOf(S.lights.headlights) + 1) % LIGHT_DIAL.length];
        return tool("set_headlights", { mode: to });
      }
      case "fog-front": return tool("set_fog_lights", { on: v == null ? !S.lights.fogFront : !!v });
      case "fog-rear": return tool("set_fog_lights", { rear: v == null ? !K.rearFog : !!v });
      case "dash-brightness": return tool("set_display", { instruments: v == null ? (K.dashBrightness % 10) + 1 : clamp(Math.round(Number(v)), 1, 10) });
      case "hud": return tool("set_display", { hud: v == null ? !K.hud : !!v });
      case "fuel-flap": return tool("open_fuel_flap", {});
      case "boot-release": return tool("set_boot", { open: true });
      case "boot-shut": return tool("set_boot", { open: false });
      case "bonnet-release":
        if (!parked()) return no("the bonnet is released only when parked (the gear in P)");
        if (K.bonnet !== "shut") return no(`the bonnet is ${K.bonnet} already`);
        K.bonnet = "released"; return ok("bonnet released: now the safety catch under its front edge");
      case "bonnet-catch":
        if (K.bonnet !== "released") return no(K.bonnet === "shut" ? "pull the bonnet release in the cabin first" : `the bonnet is ${K.bonnet}`);
        K.bonnet = "unlatched"; return ok("the safety catch off: the bonnet lifts now");
      case "bonnet-lift":
        if (K.bonnet !== "unlatched") return no(K.bonnet === "open" ? "the bonnet is open" : "release it in the cabin, then the safety catch, first");
        K.bonnet = "open"; return ok("bonnet open, on its strut");
      case "bonnet-shut":
        if (K.bonnet === "shut") return no("the bonnet is shut");
        K.bonnet = "shut"; return ok("bonnet shut and latched");
      case "wheel-volume-up": return tool("set_volume", { level: clamp(S.media.volume + 2, 0, 30) });
      case "wheel-volume-down": return tool("set_volume", { level: clamp(S.media.volume - 2, 0, 30) });
      case "wheel-next": return tool("next_track", {});
      case "wheel-previous": return tool("previous_track", {});
      case "wheel-voice": K.voice = 3; return ok("listening: the assistant hears you");
      case "wheel-call": return no("no phone is paired: this car makes no calls");
      case "sos": return no("this world makes no calls: in a real car the SOS button calls the emergency services");
      case "cruise-on":
        K.cruise.on = v == null ? !K.cruise.on : !!v;
        if (!K.cruise.on) K.cruise.set = false;
        return ok(K.cruise.on ? "cruise control ready: SET to hold the speed" : "cruise control off");
      case "cruise-set": {
        if (!K.cruise.on) return no("cruise control is off: press its on button first");
        const c0 = car(), mph = K.cruise.set ? K.cruise.mph - 1 : Math.round(c0?.speedMph ?? 0);
        if (mph < 20) return no("cruise control holds 20 mph or more"); // (the reference car's 30 km/h, section 17.1)
        K.cruise.set = true; K.cruise.mph = mph;
        const r = command("drive", { mph });
        return r.ok ? ok(`cruise set at ${mph} mph`) : r;
      }
      case "cruise-resume": {
        if (!K.cruise.on || !K.cruise.mph) return no("nothing to resume: SET a speed first");
        const mph = K.cruise.set ? K.cruise.mph + 1 : K.cruise.mph;
        K.cruise.set = true; K.cruise.mph = mph;
        const r = command("drive", { mph });
        return r.ok ? ok(`cruise at ${mph} mph`) : r;
      }
      case "cruise-cancel": if (!K.cruise.set) return no("cruise control is not holding a speed"); K.cruise.set = false; return ok("cruise cancelled: the set speed kept for resume");
      // (four gaps, the reference car's, section 17.1)
      case "cruise-gap": K.cruise.gap = v == null ? (K.cruise.gap % 4) + 1 : clamp(Math.round(Number(v)), 1, 4); return ok(`the gap to the car ahead: ${K.cruise.gap} bars of 4`);
      case "lane-keep": K.laneKeep = v == null ? !K.laneKeep : !!v; return ok(K.laneKeep ? "lane keeping on" : "lane keeping off");
      case "wheel-menu": K.cluster = (K.cluster + 1) % 3; return ok(["the drive", "the trip", "the tyres"][K.cluster]);
      case "wheel-ok": K.cluster = 0; return ok("the drive");
      case "horn": return command("horn", {});
      case "indicate-left": case "indicate-right": {
        const side = id === "indicate-left" ? "left" : "right";
        // (a touch: three flashes, the lane-change flash; a touch again the other way, or the same way, stops it)
        if (K.indicator.side === side) { K.indicator.side = null; K.indicator.left = 0; return ok("indicator off"); }
        // (three flashes at FMVSS 108's 90 a minute, src/car/systems.js FLASH_PER_MIN: two seconds)
        K.indicator.side = side; K.indicator.left = v === "on" ? Infinity : 3 * 60 / FLASH_PER_MIN;
        return ok(v === "on" ? `indicating ${side}` : `three flashes ${side}`);
      }
      case "main-beam": return command("high_beam", { on: v == null ? !S.lights.highBeam : !!v });
      case "flash": return command("flash_headlights", {});
      case "wipers-stalk": {
        const to = WIPER_STALK.includes(v) ? v : WIPER_STALK[(WIPER_STALK.indexOf(S.wipers.mode) + 1) % WIPER_STALK.length];
        return tool("set_wipers", { mode: to });
      }
      case "wipe-once": return tool("set_wipers", { mode: S.wipers.mode, single: true });
      case "washer": return tool("wash_windscreen", {});
      case "gear": {
        const to = GEARS.includes(v) ? v : GEARS[(GEARS.indexOf(car()?.gear ?? "D") + 1) % GEARS.length];
        return command("shift", { gear: to });
      }
      case "parking-brake": return command("parking_brake", { on: v == null ? !K.parkingBrake : !!v });
      case "auto-hold": K.autoHold = v == null ? !K.autoHold : !!v; return ok(K.autoHold ? "auto hold on: the car holds itself at a stop" : "auto hold off");
      case "drive-mode": K.driveMode = MODES.includes(v) ? v : MODES[(MODES.indexOf(K.driveMode) + 1) % MODES.length]; return ok(`drive mode ${K.driveMode}`);
      case "traction-off":
        K.traction = v == null ? !K.traction : !v;
        return ok(K.traction ? "traction control on" : "traction control off (its tell-tale lit)");
      case "start-stop": {
        const c0 = car();
        return c0 && c0.engine === false ? command("start_engine", {}) : command("stop_engine", {});
      }
      case "auto-start-stop": K.autoStartStop = v == null ? !K.autoStartStop : !!v; return ok(K.autoStartStop ? "automatic stop at rest on" : "automatic stop at rest off");
      case "park-sensors": K.parkSensors = v == null ? !K.parkSensors : !!v; return ok(K.parkSensors ? "parking sensors on" : "parking sensors off");
      case "camera-360": return tool("show_screen", { panel: S.screen.panel === "camera" ? "map" : "camera" });
      case "hazard": return tool("set_hazards", { on: v == null ? !S.lights.hazard : !!v });
      case "map-light-left": case "map-light-right": return tool("set_cabin_light", { light: id === "map-light-left" ? "reading" : "reading_right", on: v == null ? !(id === "map-light-left" ? S.lights.cabin.reading : S.lights.cabin.readingRight) : !!v });
      case "dome-light": return tool("set_cabin_light", { light: "dome", on: v == null ? !S.lights.cabin.dome : !!v });
      case "sunroof": return tool("set_sunroof", { open_percent: v == null ? (K.sunroofTarget > 0 ? 0 : 100) : clamp(Math.round(Number(v)), 0, 100) });
      case "sun-blind": return tool("set_sun_blind", { open_percent: v == null ? (K.blindTarget > 0 ? 0 : 100) : clamp(Math.round(Number(v)), 0, 100) });
      case "visor-left": case "visor-right": {
        const s = id === "visor-left" ? "left" : "right";
        K.visors[s] = v == null ? !K.visors[s] : !!v;
        return ok(`the ${s} visor ${K.visors[s] ? "down, its mirror's light on" : "up"}`);
      }
      case "seat-forward": case "seat-back": case "seat-up": case "seat-down": case "recline-forward": case "recline-back": case "lumbar-more": case "lumbar-less": {
        const [k, d] = { "seat-forward": ["fore", 1], "seat-back": ["fore", -1], "seat-up": ["height", 1], "seat-down": ["height", -1], "recline-forward": ["recline", -1],
          "recline-back": ["recline", 1], "lumbar-more": ["lumbar", 1], "lumbar-less": ["lumbar", -1] }[id];
        if (!still()) return no("the seat moves only while the car stands");
        K.seat[k] = clamp(K.seat[k] + d * MOTION.seatStep, 0, 10);
        return ok(`seat ${k} ${K.seat[k]} of 10`);
      }
      case "seat-memory-set": K.seat.setArmed = true; return ok("SET: now press 1 or 2 to keep the seat there");
      case "seat-memory-1": case "seat-memory-2": {
        const n = id.endsWith("1") ? 1 : 2, m = K.seat.memory;
        if (K.seat.setArmed) { m[n] = { fore: K.seat.fore, height: K.seat.height, recline: K.seat.recline, lumbar: K.seat.lumbar }; K.seat.setArmed = false; return ok(`seat kept as memory ${n}`); }
        if (!m[n]) return no(`nothing kept as memory ${n}: SET, then ${n}`);
        if (!still()) return no("the seat moves only while the car stands");
        Object.assign(K.seat, m[n]); return ok(`seat moved to memory ${n}`);
      }
      // ---- the fuel filler, step by step (docs/research/car.md section 17, "sequences") -----------------------------
      case "fuel-cap-off":
        if (K.fuel.flap !== "open") return no("the fuel cover is shut: open it with its release in the cabin first");
        if (K.fuel.cap === "off") return no("the cap is off already");
        if (!parked()) return no("park first, the gear in P");
        K.fuel.cap = "off"; return ok("cap unscrewed: it hangs on its tether");
      case "fuel-cap-on":
        if (K.fuel.nozzle) return no("take the nozzle out first");
        if (K.fuel.cap === "on") return no("the cap is on");
        K.fuel.cap = "on"; return ok("cap screwed on: click");
      case "nozzle-in": {
        if (K.fuel.cap !== "off") return no(K.fuel.flap !== "open" ? "open the fuel cover and take the cap off first" : "take the cap off first");
        if (K.fuel.nozzle) return no("the nozzle is in");
        const st = atFuel();
        if (!st) return no("there is no pump here: drive to a fuel station (search_place \"fuel station\")");
        if (car()?.engine !== false) return no("switch the engine off before refuelling");
        K.fuel.nozzle = true; K.fuel.at = st.name; return ok(`the nozzle is in, at ${st.name}`);
      }
      case "pump-start":
        if (!K.fuel.nozzle) return no("put the nozzle in first");
        if (K.fuel.pumping) return no("it is pumping");
        if ((K.fuel.litres ?? 0) >= (K.fuel.capacity ?? Infinity) - 0.05) return no("the tank is full");
        K.fuel.pumping = true; return ok(`pumping at ${FUEL.litresPerMin} litres a minute; it stops itself when the tank is full`);
      case "pump-stop":
        if (!K.fuel.pumping) return no("the pump is not running");
        K.fuel.pumping = false; return ok(`stopped: ${K.fuel.pumped.toFixed(1)} litres in`);
      case "nozzle-out":
        if (!K.fuel.nozzle) return no("the nozzle is not in");
        K.fuel.nozzle = false; K.fuel.pumping = false; return ok("the nozzle back on the pump: now the cap");
      case "fuel-flap-shut":
        if (K.fuel.flap !== "open") return no("the fuel cover is shut");
        if (K.fuel.cap !== "on") return no("put the cap back on first");
        K.fuel.flap = "shut"; return ok("the fuel cover shut");
      default:
        return no(`the control "${id}" does nothing yet`);
    }
  }

  // what moves over time
  function step(dt, fuelNow = null) {
    const w = S.windows, t = K.windowTarget;
    for (const k of Object.keys(t)) w[k] = w[k] < t[k] ? Math.min(t[k], w[k] + 100 / MOTION.windowDownS * dt) : Math.max(t[k], w[k] - 100 / MOTION.windowUpS * dt);
    // (the mirrors' heat runs with the rear demist, as the reference car's does: no button of its own)
    K.mirrorHeat = !!S.climate.defrostRear;
    const fold = S.mirrors.folded ? 1 : 0, fr = dt / MOTION.mirrorFoldS;
    K.mirrorFold = K.mirrorFold < fold ? Math.min(fold, K.mirrorFold + fr) : Math.max(fold, K.mirrorFold - fr);
    const move = (key, target, s) => { const r = 100 / s * dt; K[key] = K[key] < K[target] ? Math.min(K[target], K[key] + r) : Math.max(K[target], K[key] - r); };
    move("sunroof", "sunroofTarget", MOTION.sunroofS); move("blind", "blindTarget", MOTION.blindS);
    for (const id of Object.keys(K.pressed)) { K.pressed[id] -= dt; if (K.pressed[id] <= 0) delete K.pressed[id]; }
    if (K.voice > 0) K.voice = Math.max(0, K.voice - dt);
    if (K.indicator.side && (K.indicator.left -= dt) <= 0) { K.indicator.side = null; K.indicator.left = 0; }
    // (the fuel: pumped at the stated rate, into the tank the car layer keeps; the nozzle's shut-off when it is full)
    if (K.fuel.pumping && fuelNow) {
      const room = fuelNow.capacity - fuelNow.litres, add = Math.min(room, FUEL.litresPerMin / 60 * dt);
      fuelNow.add(add); K.fuel.pumped += add;
      if (room - add <= 1e-6) K.fuel.pumping = false;
    }
  }
  return { use, step, state: K, controls: CONTROLS };
}
