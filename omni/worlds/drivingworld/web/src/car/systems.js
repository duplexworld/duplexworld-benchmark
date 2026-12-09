// C07, the car: its in-car systems and what the weather does to the cabin (no three.js here). The assistant (the model
// under test) works them through its tools (src/car/tools.js); the cabin draws them (src/car/cabin.js, bigscreen.js).
// What a car has and the figures below come from docs/research/car.md (each with its source there): the controls a real
// car's cabin offers, Android Automotive's vehicle properties, FMVSS 101, 103, 104 and 108.
//
//const sys = createSystems({ seed, weather }); sys.step(dt, { speed }); sys.state (plain data, recorded)
//
// The cabin's physics are first order and stated (docs/research/car.md section 8): with the climate off the cabin air
// soaks toward the outside air plus the sun's share (22 C over it in full sun, 3 C in shade, McLaren, Null and Quinn's
// figures) with the time constant CABIN_TAU; with it on, the climate holds the cabin's heat load and takes it toward
// the set temperature, first order with HVAC_TAU at the top fan step (slower on lower steps), cooling below the outside
// air only with the AC (without it the fan brings in outside air); the windscreen fogs while the glass, at the outside
// temperature, is below the cabin air's dew point and the air is not dried (no AC, no defrost); the defroster's dry
// warm air clears it in about DEFROST_S seconds; rain lands on the glass as drops, the wipers clear what their arc
// sweeps each stroke.
import { seeded } from "../real/seeded.js";
import { GLASS } from "./spec.js";

export const CLIMATE = Object.freeze({ minC: 16, maxC: 28, stepC: 0.5, fanSteps: 7 });
// FMVSS 104 S4.1.1: at least two wiping frequencies, one at least 45 cycles a minute, the other at least 20, and at
// least 15 apart; NHTSA's test reports measured low 42 to 54 and high 61 to 84 (docs/research/car.md section 6)
// (C10: and "auto", rain-sensing, an option on the saloons read: off, intermittent or low as the rain on the glass asks)
export const WIPERS = Object.freeze({ modes: ["off", "auto", "intermittent", "low", "high"], lowCpm: 48, highCpm: 66,
  interval: { min: 2, max: 12, initial: 6 } });
// FMVSS 108: turn signals and hazards flash 60 to 120 times a minute; we use 90 (docs/research/car.md section 11)
export const FLASH_PER_MIN = 90;
const CABIN_TAU = 1116;     // s: the closed cabin drifting to the outside air: 18.6 min (McLaren, Null and Quinn, 2005)
const HVAC_TAU = 480;       // s: the climate's time constant at the top fan step, 8 min (ours, between the published pull-downs: section 8)
const SUN_C = 22, SHADE_C = 3; // C over the outside air the closed cabin soaks to in full sun, and in shade or at night
const DEFROST_S = 45;       // s for the defroster to clear fog (ours; FMVSS 103 asks 80 percent of the driver's area in 20 min from ice)
const FOG_S = 120;          // s for a cold wet screen to fog over without dry air (ours)
const DROP_CELLS = 64;      // the screen's rain map, cells across and down (the cabin draws drops from it)
const SLIDE_S = 0.25;       // s between the drops' runs down (or up) the glass by a cell (ours)

export function createSystems({ seed = 7, weather = {} } = {}) {
  const rnd = seeded(seed * 7919 + 17);
  const w = { tempC: 14, rain: 0, fog: 0, humidity: 0.75, sun: 0.3, dark: false, ...weather };
  const state = {
    climate: { power: true, ac: false, auto: false, recirc: false, defrostFront: false, defrostRear: false,
      setC: { driver: 21, passenger: 21 }, fan: 2, direction: "face", seatHeat: { driver: 0, passenger: 0 }, wheelHeat: false },
    locks: { locked: true }, ignition: "on",
    wipers: { mode: "off", intervalS: WIPERS.interval.initial, washing: 0 },
    lights: { headlights: "auto", highBeam: false, flash: 0, parking: false, fogFront: false, hazard: false, cabin: { dome: false, reading: false }, on: false },
    windows: { driver: 0, passenger: 0, rearLeft: 0, rearRight: 0 },
    seats: { driverRecline: 0 },
    media: { playing: false, source: "library", track: 0, station: 0, volume: 12, positionS: 0, shuffle: false, shuffleFrom: 0, repeat: "off" },
    // C10: the side mirrors folded or not; the tyres' pressures (psi, cold; the placard's 35, docs/research/car.md
    // section 14); the screen's settings and the panel it shows
    mirrors: { folded: false },
    tyres: { placardPsi: 35, fl: 35, fr: 35, rl: 35, rr: 35 },
    display: { units: "imperial", temperature: "C", brightness: 7, night: "auto" },
    screen: { panel: "map", replies: {} },
    messages: [], inbox: [],
    cabin: { tempC: w.tempC + 4, glassFog: 0, rainCover: 0, humidity: w.humidity },
    weather: w,
    wiperAngle: 0,      // 0 parked, 1 at the top of its arc
    flash: false,       // the turn signals' and hazards' lamp phase
  };
  const drops = new Float32Array(DROP_CELLS * DROP_CELLS); // how wet each cell of the screen is, 0..1
  let wipePhase = 0, untilWipe = 0, flashT = 0, slideT = 0;

  // one stroke of the wipers' arc (out and back) clears the cells it passes over. Each arm pivots at the glass's foot
  // and sweeps up from parked (pointing right) through its arc, in metres on the glass (the cells' columns across it
  // from the left, rows down it from the top), as the drawn arms do: each cell's radius and angle from each pivot
  // worked out once (the angle 0 at the arm's rest, 1 at the top of its arc; Infinity out of the arm's reach)
  const reachAng = [0, 1].map(k => {
    const W = GLASS.wipers, px = W.pivots[k] * GLASS.width, py = -W.below, a = new Float32Array(DROP_CELLS * DROP_CELLS);
    for (let j = 0; j < DROP_CELLS; j++) for (let i = 0; i < DROP_CELLS; i++) {
      const x = (i + 0.5) / DROP_CELLS * GLASS.width - px, y = (1 - (j + 0.5) / DROP_CELLS) * GLASS.length - py;
      a[j * DROP_CELLS + i] = Math.hypot(x, y) < W.arms[k] ? Math.atan2(y, x) / W.arcRad : Infinity;
    }
    return a;
  });
  function sweep(from, to) {
    const a0 = Math.min(from, to), a1 = Math.max(from, to);
    for (const a of reachAng) for (let c = 0; c < a.length; c++) if (a[c] >= a0 && a[c] <= a1) drops[c] = 0;
  }

  function step(dt, { speed = 0, ignition = true } = {}) {
    const c = state.climate, cab = state.cabin;
    // cabin air: toward the outside through the body (faster with windows open), toward the set point by the climate
    const open = (state.windows.driver + state.windows.passenger + state.windows.rearLeft + state.windows.rearRight) / 400;
    const tau = CABIN_TAU / (1 + 6 * open + speed / 15 * open * 4);
    const soak = (w.tempC + SHADE_C + (SUN_C - SHADE_C) * w.sun - cab.tempC) / tau;
    const fan = c.power && ignition ? (c.auto ? 4 : c.fan) : 0;
    const set = c.setC.driver, tauC = HVAC_TAU * CLIMATE.fanSteps / Math.max(1, fan);
    let dT = soak;
    // (the AC, or the heater, takes the cabin to the set temperature; asked to cool without the AC, it can only blow
    // the outside air in, against the sun's soak)
    if (fan > 0) dT = set >= cab.tempC || c.ac ? (set - cab.tempC) / tauC : soak + (w.tempC - cab.tempC) / tauC;
    cab.tempC += dT * dt;
    // fog on the screen: the glass sits near the outside air; fog while it is below the cabin air's dew point (a wet
    // cabin in rain or fog), cleared by dry air: the defroster, or the AC with a fan blowing
    const wet = Math.min(1, w.humidity + 0.3 * w.rain + 0.2 * w.fog);
    cab.humidity += ((c.ac && fan > 0 ? 0.45 : c.recirc ? Math.min(1, wet + 0.1) : wet) - cab.humidity) * dt / 300;
    const dew = dewPoint(cab.tempC, cab.humidity), glass = w.tempC + (c.defrostFront ? 8 : 0);
    const drying = c.defrostFront ? 1 / DEFROST_S : c.ac && fan > 0 ? 0.4 / DEFROST_S : 0;
    if (glass < dew && !drying) cab.glassFog = Math.min(1, cab.glassFog + dt / FOG_S * Math.min(1, (dew - glass) / 3));
    else cab.glassFog = Math.max(0, cab.glassFog - dt * (drying || 1 / (4 * FOG_S)));
    // rain on the screen: drops land at a rate that grows with the rain and the car's speed
    if (w.rain > 0) {
      const n = Math.floor(w.rain * (6 + speed * 0.8) * dt * 30 + rnd());
      for (let k = 0; k < n; k++) { const i = Math.floor(rnd() * drops.length); drops[i] = Math.min(1, drops[i] + 0.6 + 0.4 * rnd()); }
    }
    //the drops keep moving: a full drop runs down the glass a cell at a time, joining what is below it,
    // and leaves the glass at its foot; in a car going faster than about 15 m/s the air pushes them up instead
    if (w.rain > 0 || cab.rainCover > 0) {
      slideT += dt;
      while (slideT >= SLIDE_S) {
        slideT -= SLIDE_S;
        const upGlass = speed > 15, N = DROP_CELLS;
        for (let jj = 0; jj < N; jj++) {
          const j = upGlass ? jj : N - 1 - jj;
          for (let i = 0; i < N; i++) {
            const c = j * N + i, d = drops[c];
            if (d < 0.95 || rnd() > 0.06) continue;
            const to = upGlass ? j - 1 : j + 1;
            drops[c] = 0;
            if (to >= 0 && to < N) drops[to * N + i] = Math.min(1, drops[to * N + i] + d * 0.85);
          }
        }
      }
    }
    // the wipers: a stroke out and back at the mode's cycles a minute; intermittent waits its interval between strokes
    const ws = state.wipers;
    // (auto: low in steady rain, single wipes at the interval in a little, off when dry)
    const mode = ws.mode === "auto" ? (w.rain > 0.4 ? "low" : w.rain > 0.03 ? "intermittent" : "off") : ws.mode;
    const cpm = ws.washing > 0 || mode === "low" ? WIPERS.lowCpm : mode === "high" ? WIPERS.highCpm : mode === "intermittent" ? WIPERS.lowCpm : 0;
    const before = state.wiperAngle;
    if (cpm && (mode !== "intermittent" || wipePhase > 0 || (untilWipe -= dt) <= 0 || ws.washing > 0)) {
      wipePhase += dt * cpm / 60;
      if (wipePhase >= 1) { wipePhase = 0; untilWipe = ws.intervalS; if (ws.washing > 0) ws.washing--; }
    } else if (!cpm && wipePhase > 0) wipePhase = Math.min(1, wipePhase + dt * WIPERS.lowCpm / 60) % 1; // park first
    state.wiperAngle = wipePhase < 0.5 ? wipePhase * 2 : (1 - wipePhase) * 2;
    if (state.wiperAngle !== before) sweep(before, state.wiperAngle);
    let wetSum = 0;
    for (let i = 0; i < drops.length; i++) wetSum += drops[i] > 0.3 ? 1 : 0;
    cab.rainCover = wetSum / drops.length;
    // the lamps: headlights on when asked, or on auto in rain, fog or dark (and California's Vehicle Code 24400(b):
    // with the wipers in continuous use the headlights must be on, which auto does)
    const L = state.lights;
    if (L.flash > 0) L.flash = Math.max(0, L.flash - dt);
    L.parking = L.headlights === "parking";
    L.on = L.headlights === "on" || (L.headlights === "auto" && (w.rain > 0.05 || w.fog > 0.2 || w.dark || mode === "low" || mode === "high"));
    flashT += dt;
    state.flash = (flashT * FLASH_PER_MIN / 60) % 1 < 0.5;
    // music plays on
    if (state.media.playing) state.media.positionS += dt;
  }

  return { state, step, drops, cells: DROP_CELLS, weather: w,
    setWeather(next) { Object.assign(w, next); },
  };
}

// the dew point (degrees C) of air at t degrees C and relative humidity h (0..1): the Magnus formula
export function dewPoint(t, h) {
  const a = 17.625, b = 243.04, g = Math.log(Math.max(0.01, h)) + a * t / (b + t); // (Alduchov and Eskridge's constants)
  return b * g / (a - g);
}
