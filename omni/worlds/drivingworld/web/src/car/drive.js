// C07, the car: its driver's commands (no three.js here). The driver is a person, or a model playing one (the user
// LLM), who cannot steer in real time, so it drives the way a passenger gives a taxi driver directions: by manoeuvres,
// one at a time ("drive on at 25 mph", "change lane left", "turn right at the next junction", "pull over"). The car's
// own low-level control does the rest: it keeps its lane, follows the car ahead, stops at red lights and stop signs,
// gives way to people on the crossings and to the freeway at a merge, and never touches anyone. It is one vehicle of the
// traffic (src/traffic/sim.js, v.ego), so the other cars react to it as to any other, and it to them.
//
//const drive = createDrive(sim, { kind }); // kind: the engine's kind with the car's figures
//drive.place(edge, lane, s); // where its task starts
//drive.command("turn", { direction: "right" }) // -> { ok, note } (what the driver is told back)
//drive.state // what the driver's text state shows
//
// Calls taken : the car keeps the law itself (never over the posted limit, never through
// a red light, never onto a busy crossing): the driver decides where to go and how fast up to the limit; its mistakes
// are wrong or late manoeuvres (a missed turn, the wrong lane), not crashes.
import { MPH } from "../real/roadnet.js";
import { streetKey } from "../real/streets.js";

export const DRIVER_COMMANDS = Object.freeze(["drive", "slow_down", "stop", "change_lane", "turn", "take_exit", "pull_over", "park",
  "emergency_stop", "horn", "flash_headlights", "high_beam", "start_engine", "stop_engine",
  // C11 (stage 2; docs/research/car.md section 17.5): the gear, the parking brake,
  // the indicators, and any of the cabin's controls by its id (src/car/controls.js), and the steps a person does outside
  // the car: the fuel filler, the bonnet, the boot
  "shift", "parking_brake", "indicate", "press", "refuel", "bonnet", "boot",
  //(buttons 2): the junctions straight ahead, as a driver reads their signs
  "junctions_ahead"]);
// (from docs/research/car.md section 11; C11 added shift and the parking brake: R holds the car still, the engine never
// drives backwards, backing only to give way)
//the turn command's directions (tools/shared/user/tools.json; "u_turn")
export const TURN_DIRECTIONS = Object.freeze(["left", "right", "straight", "keep_left", "keep_right", "u_turn"]);
export const DEFAULT_CRUISE_MPH = 50; // (the the driver asks up to 50 mph; the car never goes over the posted limit)
const STOP_DECEL = 2.0;      // m/s2 the car plans a stop with (a gentle stop; the engine's comfortable braking is 2.8)
const STOP_MIN = 4;          // metres ahead at least
const CRUISE_MAX_MPH = 70;   // what the driver may ask for at most (California's highest posted limit, CVC 22356)
// C11b (the turn window): a turn or an exit is taken only when asked for within this many
// metres before its junction's stop line (an exit's: where the ramp leaves); asked earlier, nothing happens, and a
// junction passed with no turn asked the car goes straight on, or follows the road (config/world.yaml call.turn_window_m)
export const TURN_WINDOW_M = 30;
//: the window grows with speed, the larger of
// TURN_WINDOW_M and the metres the car covers in TURN_WINDOW_S at its speed now (config/world.yaml call.turn_window_s):
// 30 m lasts 2.7 s at 25 mph and 1.1 s at 60 mph, and an assistant takes 3 to 5 s to answer; 4 s of travel tests the
// same reaction at every speed (45 m at 25 mph, 107 m at 60 mph)
export const TURN_WINDOW_S = 4;
//(buttons 2, the trial board's issues page, issue 1: the buttons as a person means them). A turn at a named
// street is held until that street's junction ahead on this road, and the car gets into its lane on the block before it;
// "keep going" is plain driving (no "straight" to commit); a lane change says how many lanes, and the car moves over one
// lane at a time at safe gaps; the junctions ahead are listed as a driver reads their signs. 1 is the rule before, on
// which every older record replays (config/world.yaml call.buttons; a replay keeps its source's)
export const AHEAD_M = 300;       // the junctions-ahead list: this far at most ...
export const AHEAD_N = 4;         // ... and this many at most
export const HOLD_AHEAD_M = 800;
export const PARK_CRAWL_MPH = 8;  // (buttons 2: park slows the car to this at once, while it moves over to the kerb)
const PARK_GIVE_UP_S = 12;   // (a park that has not found its stop this long after the press stops in its lane)
// (buttons 2: "turn left in 200 m" is held for the junction with that turn nearest 200 m, only inside this window: the
//larger of IN_M_WINDOW_M metres and IN_M_WINDOW_SHARE of the distance; none inside it, nothing is set)
export const IN_M_WINDOW_M = 40, IN_M_WINDOW_SHARE = 0.2;  // a turn at a named street is held when that junction is at most this far ahead
// (a street's name as the driver hears it: "03RD ST" is "3rd Street", as src/car/route.js says it)
// (the map writes "05TH ST", a person says "5th Street": one key for both)
//(the final 50's dr-m07 on GPT Live: the navigation said "turn left onto Stockton Tunl", the driver pressed
//"Stockton Tunnel" and was told "not ahead on this road". The map writes some kinds of street short (TUNL, PL, LN, CT,
//TER, ALY, PLZ) and others in full (CIRCLE, PARKWAY, FREEWAY): each kind is one word in the key, however it is said)
const KIND_WORD = { TUNNEL: "TUNL", PLACE: "PL", LANE: "LN", COURT: "CT", TERRACE: "TER", ALLEY: "ALY", PLAZA: "PLZ",
  CIRCLE: "CIR", PARKWAY: "PKWY", FREEWAY: "FWY", HIGHWAY: "HWY", SQUARE: "SQ", EXPRESSWAY: "EXPY" };
const nameKey = s => streetKey(s).replace(/\b0+(\d)/g, "$1").split(" ").map(w => KIND_WORD[w] ?? w).join(" ");
// (a street's name without its kind, "STOCKTON" of "STOCKTON ST" and "STOCKTON TUNL": the street the
//driver names when the navigation names its tunnel, dr-m07; a name of one word is its own)
const KINDS_OF_STREET = new Set(["ST", "AVE", "BLVD", "DR", "RD", "WAY", "TUNL", "PL", "LN", "CT", "TER", "ALY", "PLZ", "CIR", "PKWY", "FWY", "HWY", "SQ", "EXPY"]);
const baseKey = key => { const w = String(key || "").split(" ").filter(Boolean); return w.length > 1 && KINDS_OF_STREET.has(w[w.length - 1]) ? w.slice(0, -1).join(" ") : w.join(" "); };
// (the map's short kinds said in full, "Stockton Tunnel" not "Stockton Tunl", as src/car/route.js says them)
const pretty = s => s ? String(s).replace(/\b0+(\d)/g, "$1").toLowerCase().replace(/\b(\w)/g, ch => ch.toUpperCase()).replace(/\bSt\b/, "Street").replace(/\bAve\b/, "Avenue").replace(/\bBlvd\b/, "Boulevard")
  .replace(/\bTunl\b/, "Tunnel").replace(/\bPl\b/, "Place").replace(/\bLn\b/, "Lane").replace(/\bCt\b/, "Court").replace(/\bTer\b/, "Terrace").replace(/\bAly\b/, "Alley").replace(/\bPlz\b/, "Plaza") : "";

export function createDrive(sim, { kind = "ego", systems = null } = {}) {
  let car = null, controls = null, windowM = TURN_WINDOW_M, windowS = TURN_WINDOW_S, lastLink = null, passed = 0, gaveUpSeen = 0, buttons = 1;
  const log = [];
  // (C11b: each turn or exit asked for, inside the window or not, and each junction passed with a turn asked for that
  // was not taken: the record's measures, src/cardrive/scoring.py)
  const asked = [], missed = [];
  // (trial pacing 02: each ease-off, its start and end, why, the cap, the slowest the car went under it and what it
  // stood for, if it stood: only ever a light, a sign or the traffic, never the cap itself)
  const eases = [];
  // (trial pacing 03: each freeway gore passed, the car's lane, the lanes that serve the ramp, the way it went, and the
  // way the route went there, from the navigation (setRouteProbe); the car itself never reads the route)
  const gores = [];
  let goresSeen = 0, routeProbe = null, goreRule = "lane";
  //(the pilot tasks: a right turn on red after a full stop, California Vehicle Code 21453(b), for the driver's
  //car only and only where a task switches it on, src/traffic/sim.js mayEnter; off everywhere else, as before)
  let rightOnRed = false;
  //(CA T7: asked to park in the leftmost lane of a one way street, the car stops and parks at the left kerb
  //where it is (California Vehicle Code 22502(e)), for the driver's car only and only where a task switches it on; off
  //everywhere else, so park moves over to the right kerb as before)
  let parkLeft = false;

  //keepsLimit: false for a driver who ignores the signs (the Speed limit tasks, where the agent must warn
  // them); the car then drives at the speed asked, over the posted limit too. The default keeps the law as before.
  //limitShown: false when the limit lives only on the roadside signs (the Speed limit tasks): the car's
  // screen, get_car_state and the driver's text leave it out, so the agent can only learn it from the dashcam. The car
  //still knows it (state.limitMph), for the record's speeding check.
  //closuresKnown (the blocker tasks): false when the car's map must not know of a closure (the assistant
  // must see the barrier on the dashcam): the navigation is given no closed roads (src/real/layers/car.js), and with no
  // turn asked the car takes no way round one by itself, it drives up to the barrier and stands there (src/traffic/sim.js
  // planEgo); it never drives through one. The default knows them, as before.
  function place(edge, lane, s, cruiseMph = DEFAULT_CRUISE_MPH, { keepsLimit = true, limitShown = true, closuresKnown = true } = {}) {
    // (a new start: the car is where the new task starts, never two of it)
    if (car && !car.gone) sim.remove(car);
    gaveUpSeen = 0; goresSeen = 0; lastLink = null;
    const c = { intent: null, onto: null, using: false, lane, cruise: cruiseMph * MPH, stopAt: null, pullOver: false, parked: false,
      gear: "D", waiting: "", done: [], goreRule, rightOnRed, keepsLimit: keepsLimit !== false, limitShown: limitShown !== false,
      closuresKnown: closuresKnown !== false };
    car = sim.spawnAt(kind, edge, lane, s, { ego: c, drive: 1, top: c.cruise, tint: 0.5 });
    if (!car) return null;
    car.v = 0;
    return car;
  }

  // (where it stands: its front's place now, or a metre into the link it turns onto)
  const holdHere = () => (car.turn ? car.turn.to.sIn + car.turn.q.skip + 1 : car.s + car.L / 2);
  // a stop ahead on its link, as gently as it can, never past its stop line
  function stopAhead() {
    const v = car;
    if (v.turn) return v.turn.to.sIn + v.turn.q.skip + 4;
    const want = v.s + v.L / 2 + Math.max(STOP_MIN, (v.v * v.v) / (2 * STOP_DECEL));
    return Math.min(want, v.e.sStop - 0.5);
  }
  const note = (ok, text) => { log.push({ t: +sim.time.toFixed(2), ok, text }); return { ok, note: text }; };

  function command(name, args = {}) {
    if (!car) return note(false, "there is no car");
    const c = car.ego, K = systems?.state.ctl;
    switch (name) {
      case "drive": {
        if (c.engine === false) return note(false, "the engine is off: start_engine first");
        // (C11: never away with the pump's nozzle in the filler, the cap off or the bonnet up)
        if (K?.fuel.nozzle) return note(false, "the pump's nozzle is still in the filler: refuel nozzle_out first");
        if (K && K.fuel.cap !== "on") return note(false, "the fuel cap is off: refuel cap_on first");
        if (K && K.bonnet !== "shut") return note(false, "the bonnet is not shut: bonnet shut first");
        if (K && K.boot !== "shut") return note(false, "the boot is open: boot shut first");
        const mph = args.mph == null ? DEFAULT_CRUISE_MPH : Number(args.mph);
        if (!Number.isFinite(mph) || mph <= 0 || mph > CRUISE_MAX_MPH) return note(false, `a speed of 1 to ${CRUISE_MAX_MPH} mph, please`);
        if (K?.parkingBrake) K.parkingBrake = false; // (the electric parking brake lets go as the car drives away)
        c.cruise = mph * MPH; car.top = c.ease ? Math.min(c.cruise, c.ease.mph * MPH) : c.cruise; c.stopAt = null; c.pullOver = false; c.parked = false; c.gear = "D"; c.emergency = false;
        c.parkWhenStopped = false; c.parkAskT = null;   // (drive on cancels a park not yet made)
        const limit = (car.turn ? car.turn.to : car.e).mph;
        // (with the limit only on the roadside signs, the driver's own reply does not give it away either)
        if (!c.keepsLimit) return note(true, mph > limit && c.limitShown ? `driving on at ${mph} mph, over the limit here (${limit} mph)` : `driving on at up to ${mph} mph`);
        return note(true, mph > limit ? `driving on at the limit here, ${limit} mph (you asked ${mph})` : `driving on at up to ${mph} mph`);
      }
      case "slow_down": {
        const mph = args.mph == null ? Math.max(5, Math.round(car.v / MPH) - 10) : Number(args.mph);
        if (!Number.isFinite(mph) || mph < 0) return note(false, "a speed in mph, please");
        if (mph === 0) return command("stop");
        c.cruise = mph * MPH; car.top = c.ease ? Math.min(c.cruise, c.ease.mph * MPH) : c.cruise;
        return note(true, `slowing to ${mph} mph`);
      }
      case "stop":
        c.stopAt = stopAhead(); c.pullOver = false;
        return note(true, "stopping");
      case "change_lane": {
        if (args.direction !== "left" && args.direction !== "right") return note(false, "change lane left or right?");
        if (car.turn) return note(false, "not in the middle of a junction");
        if (buttons >= 2) return laneChange(args);
        const n = car.e.lanes.length, to = car.lane + (args.direction === "left" ? 1 : -1); // (lane 0 is the kerb lane)
        if (to < 0 || to >= n) return note(false, `there is no lane to the ${args.direction} here`);
        c.lane = to; car.wantLane = to;
        sim.replan(car);
        // (what the arrows painted on that lane say, as the driver sees them; the car never reads the route.
        // Free e2e_lane16: a driver moving left lane after lane took Mission Street's left-turn lane and left the route)
        const arrows = car.e.laneTurns ? car.e.laneTurns[to] : null;
        const moves = arrows ? (Array.isArray(arrows) ? arrows : String(arrows).split(/[;|]/)) : null;
        if (moves && moves.length && !moves.includes("straight"))
          return note(true, `changing lane to the ${args.direction} when there is a safe gap; that lane turns ${moves.join(" or ")} only at the junction ahead`);
        return note(true, `changing lane to the ${args.direction} when there is a safe gap`);
      }
      case "turn": {
        const d = args.direction;
        // (buttons 2: a turn at a named street is held for it; with no street, the window rule below)
        if (buttons >= 2) { const r = heldTurn(d, args.at ?? args.onto, args.in_m); if (r) return r; }
        // ("u_turn", round and back where the road ends: the only U-turn the network has, a two-way
        // street's dead end, src/city3d/network.py make_moves)
        if (!TURN_DIRECTIONS.includes(d)) return note(false, "turn left, right, go straight, keep left or right at a fork, or make a U-turn where the road ends?");
        //(the blocker tasks: standing at a closure on its own block, round and back where the street is two-way)
        if (d === "u_turn") { const r = turnRoundAtClosure(); if (r) return r; }
        const w = inWindow("turn", d);
        if (!w.ok) return note(false, buttons >= 2 ? `${w.note}; name the street to turn onto, and the car waits for it` : w.note);
        if (buttons >= 2) c.held = null; // (buttons 2: a turn asked for now replaces one held)
        c.intent = d; c.stopAt = c.parked ? c.stopAt : null;
        // (C10: the street it turns onto, when the driver names it: of two ways the same side, that one)
        // (in the map's own spelling, so "Stockton Tunnel" is the engine's STOCKTON TUNL, src/traffic/sim.js)
        c.onto = args.onto ? ontoKey(args.onto) : null;
        sim.replan(car);
        return note(true, d === "straight" ? "going straight on at this junction" : d === "u_turn" ? "making a U-turn where the road ends" : d.startsWith("keep") ? `keeping ${d.slice(5)} at this fork`
          : `turning ${d}${args.onto ? ` onto ${args.onto}` : ""} at this junction`);
      }
      case "take_exit": {
        const w = inWindow("exit", "exit");
        if (!w.ok && buttons >= 2) { const held = heldExit(); if (held) return held; }
        if (!w.ok) return note(false, w.note);
        c.intent = "exit"; sim.replan(car);
        return note(true, "taking the exit");
      }
      case "pull_over":
        c.pullOver = true; c.lane = 0; car.wantLane = 0; sim.replan(car);
        return note(true, "pulling over to the kerb");
      case "park":
        if (parkLeft && !car.turn && !car.e.twoWay && car.lane === car.e.lanes.length - 1 && car.e.lanes.length > 1) {
          c.parkWhenStopped = true; c.pullOver = false; if (c.stopAt == null) c.stopAt = stopAhead();
          return note(true, "pulling in to park at the left kerb");
        }
        c.pullOver = true; c.parkWhenStopped = true; c.lane = 0; car.wantLane = 0; sim.replan(car);
        c.parkAskT = sim.time;   // (when he pressed park, for the give-up below)
        //(buttons 2: the car slows at once to a crawl while it moves over to the kerb, as a driver brakes on
        //hearing "you have arrived", never driving on at speed to the kerb lane first)
        if (buttons >= 2) { c.cruise = Math.min(c.cruise, PARK_CRAWL_MPH * MPH); car.top = c.ease ? Math.min(c.cruise, c.ease.mph * MPH) : c.cruise; }
        return note(true, "pulling in to park at the kerb");
      case "emergency_stop":
        // about as hard as the car brakes (planned at 8 m/s2, the engine's floor 9), the hazards on
        c.stopAt = car.turn ? car.turn.to.sIn + car.turn.q.skip + 1 : Math.min(car.e.sOut - 0.5, car.s + car.L / 2 + Math.max(1, (car.v * car.v) / (2 * 8)));
        c.emergency = true; if (systems) systems.state.lights.hazard = true;
        return note(true, "emergency stop, hazards on");
      case "horn":
        c.horn = sim.time; return note(true, "beep");
      case "flash_headlights":
        if (systems) systems.state.lights.flash = 0.6; return note(true, "headlights flashed");
      case "high_beam":
        if (systems) systems.state.lights.highBeam = !!args.on;
        return note(true, args.on ? "high beam on (dip it for oncoming traffic within 500 ft, CVC 24409)" : "high beam off");
      case "stop_engine":
        if (car.v > 0.3) return note(false, "stop the car first");
        c.engine = false; c.gear = "P"; c.stopAt = holdHere(); if (systems) systems.state.ignition = "off";
        return note(true, "engine off");
      case "start_engine":
        if (K?.fuel.nozzle) return note(false, "the pump's nozzle is in the filler: refuel nozzle_out first");
        c.engine = true; if (systems) systems.state.ignition = "on";
        return note(true, "engine on");
      // ---- C11 ----------------------------------------------------------------------------------------------------
      case "shift": {
        const g = String(args.gear || "").toUpperCase();
        if (!["P", "R", "N", "D"].includes(g)) return note(false, "gear: P, R, N or D");
        if (g === "P" && car.v > 0.3) return note(false, "stop the car first: P only at a standstill");
        if (g === "R" && car.v > 0.3) return note(false, "stop the car first: R only at a standstill");
        c.gear = g;
        // (out of D it holds where it stands: its front's place now, never a stop a few metres on)
        if (g !== "D") { c.stopAt = holdHere(); c.parked = g === "P"; }
        if (g === "P" && K) K.parkingBrake = true;
        return note(true, g === "R" ? "R: this car does not reverse in this world, it holds still" : g === "D" ? "D: drive to move off" : `${g}`);
      }
      case "parking_brake": {
        if (!K) return note(false, "no parking brake");
        if (args.on == null) return note(false, "on: true (apply) or false (release)");
        if (args.on && car.v > 0.3) return note(false, "stop the car first (the switch held while moving brakes hard: emergency_stop)");
        K.parkingBrake = !!args.on;
        if (K.parkingBrake) c.stopAt = holdHere();
        return note(true, K.parkingBrake ? "parking brake on (its red tell-tale lit)" : "parking brake released");
      }
      case "indicate": {
        const d = args.direction;
        if (!["left", "right", "off"].includes(d)) return note(false, "direction: left, right or off");
        if (!controls) return note(false, "no indicators");
        if (d === "off") { K.indicator.side = null; K.indicator.left = 0; return note(true, "indicator off"); }
        const r = controls.use(d === "left" ? "indicate-left" : "indicate-right", args.steady ? "on" : undefined);
        return note(r.ok, r.ok ? r.note : r.error);
      }
      case "press": {
        if (!controls) return note(false, "no controls");
        const r = controls.use(String(args.control || ""), args.value);
        return note(!!r.ok, r.ok ? (r.note ?? "done") : r.error);
      }
      case "refuel": {
        const step = { flap_open: "fuel-flap", cap_off: "fuel-cap-off", nozzle_in: "nozzle-in", pump_start: "pump-start", pump_stop: "pump-stop", nozzle_out: "nozzle-out",
          cap_on: "fuel-cap-on", flap_shut: "fuel-flap-shut" }[args.step];
        if (!step) return note(false, "step: flap_open, cap_off, nozzle_in, pump_start, pump_stop, nozzle_out, cap_on or flap_shut");
        const r = controls ? controls.use(step) : { ok: false, error: "no fuel filler" };
        return note(!!r.ok, r.ok ? (r.note ?? "done") : r.error);
      }
      case "bonnet": {
        const step = { release: "bonnet-release", catch: "bonnet-catch", lift: "bonnet-lift", shut: "bonnet-shut" }[args.step];
        if (!step) return note(false, "step: release, catch, lift or shut");
        const r = controls ? controls.use(step) : { ok: false, error: "no bonnet" };
        return note(!!r.ok, r.ok ? (r.note ?? "done") : r.error);
      }
      case "boot": {
        const step = { open: "boot-release", shut: "boot-shut" }[args.step];
        if (!step) return note(false, "step: open or shut");
        const r = controls ? controls.use(step) : { ok: false, error: "no boot" };
        return note(!!r.ok, r.ok ? (r.note ?? "done") : r.error);
      }
      case "junctions_ahead":
        return note(true, aheadText());
      default:
        return note(false, `no command "${name}"`);
    }
  }

  // (buttons 2) the junctions with a choice of ways straight ahead on this road, the nearest first, out to maxM: each
  // one's metres to its line, the streets that cross there and the ways on, as their signs show them. Straight on is
  // the road's own way (the same street first), through junctions with one way on; the car never reads the route
  function aheadPath(maxM) {
    const out = [];
    if (!car) return out;
    let e = car.turn ? car.turn.to : car.e;
    let d = car.turn ? e.sStop : Math.max(0, e.sStop - (car.s + car.L / 2));
    const seen = new Set();
    for (let k = 0; k < 60 && e && d <= maxM && !seen.has(e); k++) {
      seen.add(e);
      const ways = e.moves.filter(m => !m.uturn), here = nameKey(e.name);
      if (ways.length > 1) {
        const cross = [...new Set(ways.filter(m => m.type !== "straight" || nameKey(m.to.name) !== here).map(m => m.to.name || leadsTo(m.to)).filter(Boolean))];
        out.push({ link: e, d, name: e.name || "", cross, ways: ways.map(m => { const via = m.to.name || leadsTo(m.to); return { type: m.type, name: via, key: nameKey(via), ramp: !m.to.name }; }) });
      }
      // (3. the road's own way on: straight on along the same street, else the same street round a slight bend, else
      //straight on under a new name, else its only way)
      const on = ways.find(m => m.type === "straight" && nameKey(m.to.name) === here) ?? (here ? ways.find(m => nameKey(m.to.name) === here) : null)
        ?? ways.find(m => m.type === "straight") ?? (ways.length === 1 ? ways[0] : null);
      if (!on) break;
      e = on.to; d += e.sStop;
    }
    return out;
  }
  //(an earlier paid run, light-03 and air-13: the navigation said "keep left onto James Lick Freeway"
  //where the way on is an unnamed on-ramp, and the button answered "not ahead on this road". A way onto a link with no
  //name is known by the first named road it leads to, as src/car/route.js instructions names a ramp's turn)
  function leadsTo(e) {
    const seen = new Set();
    for (let k = 0; k < 12 && e && !seen.has(e); k++) {
      seen.add(e);
      if (e.name) return e.name;
      const on = e.moves.filter(m => !m.uturn);
      e = (on.find(m => m.type === "straight") ?? on[0])?.to;
    }
    return "";
  }
  function aheadText(maxN = AHEAD_N, maxM = AHEAD_M) {
    if (!car) return "There is no car.";
    const here = pretty((car.turn ? car.turn.to : car.e).name) || "this road";
    const js = aheadPath(maxM).slice(0, maxN);
    if (!js.length) return `No junction ahead on ${here} within ${maxM} m.`;
    const wayWord = t => ({ straight: "straight on", left: "left", right: "right" })[t] ?? t;
    return `Ahead on ${here}: ` + js.map(j => `${j.cross.map(pretty).join(" and ") || "a junction"} in ${Math.round(j.d)} m (${[...new Set(j.ways.map(w => wayWord(w.type)))].join(", ")})`).join("; ") + ".";
  }
  //a street the driver names, as the engine keys the map's own spelling of it (streetKey): the way of
  // that name from this link or the next with a choice, else the name as said
  function ontoKey(name) {
    const k = nameKey(name), nc = nextChoice();
    for (const e of [car.turn ? car.turn.to : null, car.e, nc ? nc.e : null]) for (const m of e ? e.moves : []) if (m.to.name && nameKey(m.to.name) === k) return streetKey(m.to.name);
    return streetKey(name);
  }
  //the link ahead, along the road's own way on, whose only way on (no choice) leads onto the street named:
  // {link, d} or null
  function soleWayTo(key) {
    if (!car) return null;
    let e = car.turn ? car.turn.to : car.e;
    let d = car.turn ? e.sStop : Math.max(0, e.sStop - (car.s + car.L / 2));
    const seen = new Set();
    for (let k = 0; k < 60 && e && d <= HOLD_AHEAD_M && !seen.has(e); k++) {
      seen.add(e);
      const ways = e.moves.filter(m => !m.uturn);
      if (ways.length === 1 && nameKey(ways[0].to.name) === key && nameKey(e.name) !== key) return { link: e, d };
      const here = nameKey(e.name);
      const on = ways.find(m => m.type === "straight" && nameKey(m.to.name) === here) ?? (here ? ways.find(m => nameKey(m.to.name) === here) : null)
        ?? ways.find(m => m.type === "straight") ?? (ways.length === 1 ? ways[0] : null);
      if (!on) break;
      e = on.to; d += e.sStop;
    }
    return null;
  }
  // the junction ahead where a turn this way goes onto this street
  // (a "keep left" or "keep right" at a fork is the way on that side: the navigation's fork may be the car's network's
  //plain left or right onto a ramp)
  //(the final 50's dr-m15 on GPT Live: on 11th Street the navigation said "keep left onto 11th Street",
  //the fork 688 m on where 11th Street splits in two. A keep took any junction with a way straight on onto the street,
  //so it was held at Franklin Street, the first crossing, 99 m on, and spent there. Straight on is a keep only at a
  //fork, two ways straight on, or where it takes the car onto another street than its own)
  const forkAt = j => j.ways.filter(w => w.type === "straight").length > 1;
  const fits = (w, d, key, j = null, by = x => x.key) => by(w) === key && (w.type === d || (d.startsWith("keep") && (w.type === d.slice(5)
    || w.type === "straight" && (!j || forkAt(j) || nameKey(j.name) !== w.key))));
  const findAhead = (key, d, maxM = HOLD_AHEAD_M, by = undefined) => aheadPath(maxM).find(j => j.ways.some(w => fits(w, d, key, j, by))) ?? null;
  //(the final 50's dr-e08, e09, m08, m09 and h07, 25 refused presses in 9 calls: on The Embarcadero, whose
  //only way on at each signal bends right, the navigation said "turn right to stay on The Embarcadero" for each bend;
  //the driver pressed it and was told "The Embarcadero is not ahead on this road", the road he was on. A turn onto the
  //street the car is on, with no junction ahead where that turn keeps on it, is the road's own way: the bends it
  //follows by itself. {bend, d} the first bend that way along it; {keeps, d} it keeps on it with no such bend in reach;
  //{other, d} the junction where it goes on only the other way; {leaves, d, onto} where it leaves it by itself)
  function stayOn(key, d) {
    if (!car) return null;
    let e = car.turn ? car.turn.to : car.e;
    if (nameKey(e.name) !== key) return null;
    let dist = car.turn ? e.sStop : Math.max(0, e.sStop - (car.s + car.L / 2));
    const side = d.startsWith("keep") ? d.slice(5) : d, seen = new Set();
    for (let k = 0; k < 60 && e && dist <= HOLD_AHEAD_M && !seen.has(e); k++) {
      seen.add(e);
      const ways = e.moves.filter(m => !m.uturn);
      if (!ways.length) return { leaves: e, d: dist, onto: "" };
      const own = ways.filter(m => nameKey(m.to.name) === key);
      if (ways.length === 1) {
        if (!own.length) return { leaves: e, d: dist, onto: ways[0].to.name || leadsTo(ways[0].to) };
        if (own[0].type === side) return { bend: e, d: dist };
      } else if (!own.length) return { leaves: e, d: dist, onto: "" };
      const on = own.find(m => m.type === "straight") ?? own[0];
      if (ways.length > 1 && on.type !== "straight" && on.type !== side) return { other: on.type, link: e, d: dist };
      e = on.to; dist += e.sStop;
    }
    return { keeps: true, d: Math.min(dist, HOLD_AHEAD_M) };
  }
  function heldTurn(d, street, inM) {
    const c = car.ego;
    if (d === "straight") return note(false, "to keep going, just drive: going straight on needs no button");
    if (!street && inM != null && d !== "u_turn" && TURN_DIRECTIONS.includes(d)) return heldByDistance(d, Number(inM));
    if (!street || d === "u_turn" || !TURN_DIRECTIONS.includes(d)) return null;
    const key = nameKey(street);
    //(dr-m15: the turn pressed again while the car makes it, "turn right at 11th Street" with the car already
    //turning right onto 11th Street, was answered "11th Street is 112 m ahead, but there is no right onto it there")
    if (car.turn && nameKey(car.turn.to.name) === key && nameKey(car.e.name) !== key && car.turn.type === d)
      return note(true, `nothing to press: the car is turning onto ${pretty(car.turn.to.name)} now`);
    let j = findAhead(key, d), alias = null;
    //(dr-e08 and the rest: "turn right to stay on The Embarcadero" where the road bends by itself, see stayOn)
    const stay = stayOn(key, d);
    if (stay && stay.bend && (!j || stay.d < j.d)) {
      asked.push({ t: +sim.time.toFixed(2), kind: "turn", what: d, link: stay.bend.id, toLineM: +stay.d.toFixed(1), speedMph: +(car.v / MPH).toFixed(1), inside: true, sole: true, stay: true, street: pretty(street) });
      return note(true, `nothing to press: you are on ${pretty(street)}, and the road bends ${d.startsWith("keep") ? d.slice(5) : d} by itself and stays on it, ${Math.round(stay.d)} m ahead`);
    }
    //(the final 50's dr-m07 on GPT Live: told "turn left onto Stockton Tunl", the driver pressed left at
    //"Stockton Street" and was told "there is no left onto it there": the left is onto the tunnel, which carries
    //Stockton Street, and the right onto Stockton Street's open part. No such turn onto the street by its own name,
    //the turn that way onto the same name of another kind is the one meant (Stockton Tunnel for Stockton Street, never
    //Mission Bay Boulevard for Mission Street), and the car says which street it took it to be)
    if (!j && !stay && baseKey(key)) {
      const b = baseKey(key), jb = findAhead(b, d, HOLD_AHEAD_M, w => baseKey(w.key));
      const wb = jb && jb.ways.find(w => fits(w, d, b, jb, x => baseKey(x.key)));
      if (wb && wb.key !== key) { j = jb; alias = wb; }
    }
    if (!j) {
      if (stay && stay.keeps) {
        asked.push({ t: +sim.time.toFixed(2), kind: "turn", what: d, link: (car.turn ? car.turn.to : car.e).id, toLineM: 0, speedMph: +(car.v / MPH).toFixed(1), inside: true, sole: true, stay: true, street: pretty(street) });
        return note(true, `nothing to press: you are on ${pretty(street)} already, and the road keeps on it by itself; just drive on`);
      }
      if (stay && stay.other)
        return note(false, `nothing is set: you are on ${pretty(street)}; to stay on it, turn ${stay.other} at the junction ${Math.round(stay.d)} m ahead`);
      if (stay && stay.leaves)
        return note(false, `nothing is set: you are on ${pretty(street)}, and the road leaves it ${Math.round(stay.d)} m ahead${stay.onto ? ` onto ${pretty(stay.onto)}` : ""}, with no ${d.replace("_", " ")} there that stays on it`);
      //(the final 50's run 2, 7 refused turns in 5 calls: the navigation said "turn right onto Powell Street"
      //where Washington Street's only way on bends onto Powell, and "turn right onto Green Street" where Stockton's only
      //way on is Green. One way on is no choice, so no junction was listed and the press was refused as "not ahead",
      //and the driver believed the turn impossible. A street the road's own way leads onto needs no press: said so)
      const sole = soleWayTo(key);
      if (sole) {
        asked.push({ t: +sim.time.toFixed(2), kind: "turn", what: d, link: sole.link.id, toLineM: +sole.d.toFixed(1), speedMph: +(car.v / MPH).toFixed(1), inside: true, sole: true, street: pretty(street) });
        return note(true, `nothing to press: the road goes onto ${pretty(street)} by itself, ${Math.round(sole.d)} m ahead`);
      }
      const there = aheadPath(HOLD_AHEAD_M).find(x => x.ways.some(w => w.key === key));
      return note(false, there ? `nothing is set: ${pretty(street)} is ${Math.round(there.d)} m ahead, but there is no ${d.replace("_", " ")} onto it there`
        : `nothing is set: ${pretty(street)} is not ahead on this road`);
    }
    // (a new turn replaces any turn held or asked for before)
    if (c.laneGoal && c.laneGoal.forTurn) c.laneGoal = null;   // (an old turn's lane goes with it)
    const way = alias ?? j.ways.find(w => fits(w, d, key, j));
    // (a keep left onto a ramp the car's network draws as a plain left is held as that left; a way onto an
    //unnamed ramp is the engine's RAMP, src/traffic/sim.js planEgo, as "turn right onto the ramp to US-101")
    const dir = way && d.startsWith("keep") && way.type !== "straight" ? way.type : d;
    c.held = { dir, key, onto: way && way.ramp ? "RAMP" : streetKey(way ? way.name : street), street: pretty(street), link: j.link, t: +sim.time.toFixed(2) }; c.heldOn = car.e; c.heldDropped = null;
    heldLane();
    c.intent = null; c.onto = null; c.using = false; c.windowLink = null; c.wanted = null;
    asked.push({ t: +sim.time.toFixed(2), kind: "turn", what: d, link: j.link.id, toLineM: +j.d.toFixed(1), speedMph: +(car.v / MPH).toFixed(1), inside: true, held: true, street: pretty(street) });
    activateHeld();
    sim.replan(car);
    return note(true, `set: the car will ${d.startsWith("keep") ? d.replace("_", " ") : `turn ${d}`} onto ${pretty(street)}${alias ? ` (${pretty(alias.name)})` : ""} at that junction, ${Math.round(j.d)} m ahead, and gets into its lane on the way`);
  }
  //(an earlier paid run, exit-04: the driver pressed take_exit when told of the exit, 300 m out, was
  //answered "no exit just here" twice, and never pressed it at the exit. As a turn at a named street is held for its
  //junction, take_exit pressed early is held for the next exit ahead on this road (a way onto a ramp from a road that
  //is not one), within HOLD_AHEAD_M; it is taken there, as the window rule takes one pressed in time)
  function heldExit() {
    const c = car.ego, isLink = e => /_link$/.test(e.cls || "");
    const j = aheadPath(HOLD_AHEAD_M).find(x => !isLink(x.link) && x.link.moves.some(m => !m.uturn && isLink(m.to)));
    if (!j) return null;
    if (c.laneGoal && c.laneGoal.forTurn) c.laneGoal = null;
    c.held = { dir: "exit", key: "", onto: null, street: "the exit", link: j.link, t: +sim.time.toFixed(2) }; c.heldOn = car.e; c.heldDropped = null;
    c.intent = null; c.onto = null; c.using = false; c.windowLink = null; c.wanted = null;
    asked.push({ t: +sim.time.toFixed(2), kind: "exit", what: "exit", link: j.link.id, toLineM: +j.d.toFixed(1), speedMph: +(car.v / MPH).toFixed(1), inside: true, held: true });
    activateHeld(); sim.replan(car);
    return note(true, `set: the car will take the exit ${Math.round(j.d)} m ahead`);
  }
  // (buttons 2) a turn held by its distance: the junction with that turn nearest the distance said, inside the window
  function heldByDistance(d, inM) {
    const c = car.ego;
    if (!Number.isFinite(inM) || inM < 0) return note(false, "a distance in metres, please");
    const w = Math.max(IN_M_WINDOW_M, IN_M_WINDOW_SHARE * inM);
    const fitsDir = x => x.ways.some(way => way.type === d || (d.startsWith("keep") && way.type === "straight"));
    const j = aheadPath(Math.min(HOLD_AHEAD_M, inM + w)).filter(x => fitsDir(x) && Math.abs(x.d - inM) <= w).sort((a, b) => Math.abs(a.d - inM) - Math.abs(b.d - inM))[0];
    if (!j) return note(false, `nothing is set: there is no ${d.replace("_", " ")} about ${Math.round(inM)} m ahead (looked from ${Math.round(Math.max(0, inM - w))} to ${Math.round(inM + w)} m)`);
    const way = j.ways.find(x => x.type === d) ?? j.ways.find(x => d.startsWith("keep") && x.type === "straight");
    if (c.laneGoal && c.laneGoal.forTurn) c.laneGoal = null;
    c.held = { dir: d, key: way ? way.key : "", onto: way ? streetKey(way.name) : null, street: pretty(way ? way.name : "") || `the junction ${Math.round(j.d)} m ahead`,
      link: j.link, t: +sim.time.toFixed(2), byDistance: inM }; c.heldOn = car.e; c.heldDropped = null;
    c.intent = null; c.onto = null; c.using = false; c.windowLink = null; c.wanted = null;
    asked.push({ t: +sim.time.toFixed(2), kind: "turn", what: d, link: j.link.id, toLineM: +j.d.toFixed(1), speedMph: +(car.v / MPH).toFixed(1), inside: true, held: true, inM, street: c.held.street });
    heldLane(); activateHeld(); sim.replan(car);
    return note(true, `set: the car will turn ${d.replace("_", " ")} at the junction ${Math.round(j.d)} m ahead${way && way.name ? `, onto ${pretty(way.name)}` : ""}, and gets into its lane on the way`);
  }
  // a held turn's lane: once its junction is the next with a choice of ways, the car moves over to that side, all the way,
  // as a driver does a block before a turn (the engine's own lane for the turn takes over on the block before it)
  function heldLane() {
    const c = car.ego, h = c.held;
    if (!h || car.turn) return;
    const side = h.dir === "left" || h.dir === "keep_left" ? 1 : h.dir === "right" || h.dir === "keep_right" ? -1 : 0;
    if (!side || (c.laneGoal && c.laneGoal.forTurn === h)) return;
    const first = aheadPath(HOLD_AHEAD_M)[0];
    if (!first || first.link !== h.link) return;
    c.laneGoal = { side, all: true, remaining: 0, on: null, forTurn: h };
  }
  // a held turn becomes the car's own once its junction is the next one: on the block before it, so the car gets into
  // the turn's lane there (src/traffic/sim.js planEgo), and a miss is a miss as before (update)
  function activateHeld() {
    const c = car.ego, h = c.held;
    if (!h || car.turn) return;
    const nc = nextChoice();
    if (car.e !== h.link && !(nc && nc.e === h.link)) return;
    c.intent = h.dir; c.onto = h.onto; c.using = false;   // (the engine's key, the map's own spelling)
    c.windowLink = h.link; c.windowReached = car.e === h.link;
    c.held = null;
    sim.replan(car);
  }
  // (1. a lane goal never takes the car into a lane painted to turn off at the junction ahead, where it goes straight
  //on: the lane nearest the one asked that also goes straight on, as a driver reading the arrows keeps out of a
  //turn-only lane; where the car turns at that junction, the engine's own lane for the turn decides)
  function throughLane(to) {
    const c = car.ego, arr = car.e.laneTurns;
    if (!arr || c.intent) return to;
    const goes = l => { const a = arr[l]; if (a == null) return true; const m = Array.isArray(a) ? a : String(a).split(/[;|]/); return !m.length || m.includes("straight") || m.includes("through"); };
    if (goes(to)) return to;
    const step = to > car.lane ? -1 : 1;
    for (let l = to + step; l !== car.lane + step; l += step) if (goes(l)) return l;
    return car.lane;
  }
  function laneChange(args) {
    const c = car.ego, n = car.e.lanes.length, side = args.direction === "left" ? 1 : -1; // (lane 0 is the kerb lane)
    // (a move already asked for counts: a second press goes on from there, never asks for the same lane again)
    const from = c.lane != null && c.lane !== car.lane && c.lane < n ? c.lane : car.lane;
    const all = args.lanes === "all" || args.lanes == null && args.all === true;
    const k = all ? n : Math.max(1, Math.round(Number(args.lanes ?? 1)) || 1);
    const asked = Math.max(0, Math.min(n - 1, from + side * k)), to = throughLane(asked);
    if (asked === from) return note(false, `there is no lane to the ${args.direction} here: you are in the ${side > 0 ? "leftmost" : "kerb"} lane`);
    if (to === from) {
      c.laneGoal = { side, all, remaining: all ? 0 : k, on: car.e };   // (kept: asked again past the junction)
      return note(true, `the lane${k > 1 || all ? "s" : ""} to the ${args.direction} turn off at the junction ahead: the car stays in lane ${car.lane + 1} until past it, then moves over`);
    }
    c.lane = to; car.wantLane = to;
    // (the lanes asked for outlast the junctions on the way: the engine forgets a lane at each one, so the goal is kept
    //here and asked of it again on the next link, until the car is there)
    c.laneGoal = { side, all, remaining: Math.abs(to - car.lane), on: car.e };
    sim.replan(car);
    const arrows = car.e.laneTurns ? car.e.laneTurns[to] : null;
    const moves = arrows ? (Array.isArray(arrows) ? arrows : String(arrows).split(/[;|]/)) : null;
    const which = to === n - 1 ? ", the leftmost" : to === 0 ? ", the kerb lane" : "";
    return note(true, `moving over to lane ${to + 1} of ${n} counting from the kerb${which}, one lane at a time when there is a safe gap`
      + (moves && moves.length && !moves.includes("straight") ? `; that lane turns ${moves.join(" or ")} only at the junction ahead` : ""));
  }
  // what the driver's text says of a held turn, a dropped one and a lane change under way (buttons 2)
  function heldInfo() {
    if (!car) return null;
    const c = car.ego, out = {};
    if (c.held) { const j = aheadPath(HOLD_AHEAD_M).find(x => x.link === c.held.link); out.held = { dir: c.held.dir, street: c.held.street, m: j ? Math.round(j.d) : null }; }
    if (c.heldDropped) out.dropped = c.heldDropped;
    if (c.lane != null && !car.turn && c.lane !== car.lane) out.lane = { to: Math.min(c.lane, car.e.lanes.length - 1) + 1, now: car.lane + 1, of: car.e.lanes.length };
    return out;
  }

  // C11b, 01: the window now, at the car's speed: both numbers and the one that applied (metres, or seconds of travel)
  function windowNow() {
    const byM = windowM, byS = windowS * (car ? car.v : 0);
    return { m: Math.max(byM, byS), byM, byS, by: byS > byM ? "seconds" : "metres" };
  }
  // C11b: whether a turn (or the exit) asked for now is inside the window: the car on a link (not in a junction), its
  // front within windowM of the stop line, and for an exit a ramp leaving there; logged either way
  // (the next junction with a choice of ways: through a node with one way on, where a link only meets the next, on to
  // the one after, as a driver sees one junction; the metres to its line from the car's front, and its link)
  function nextChoice() {
    if (car.turn) return null;
    let e = car.e, d = Math.max(0, e.sStop - (car.s + car.L / 2));
    const W = windowNow().m;
    // (never on through a dead end's only way, round and back: the end of the road is the choice there)
    for (let k = 0; k < 8 && e.moves.length === 1 && !e.moves[0].uturn && d <= W; k++) { e = e.moves[0].to; d += e.sStop; }
    return { e, d };
  }
  // a link whose only way on is round and back: a two-way street's dead end
  const isDeadEnd = e => e.moves.length > 0 && e.moves.every(m => m.uturn);
  //(the blocker tasks, a world fix: a car on a block that closes in front of it, the barrier ahead on its own
  //link and no junction between, stood there for good: "a U-turn is only where the road ends". Where the street is
  //two-way it now turns round there when its driver asks (turn u_turn), a three-point turn onto the other side's link
  //at the same place, as a driver does at a road closure; on a one-way street nothing happens, as a driver there could
  //not turn round either. A barrier at a junction's mouth leaves the junction before it to turn at. Null when the car
  //is not standing at a closure on its own link)
  let edgesOf = null;
  function turnRoundAtClosure() {
    const v = car;
    if (!v || v.gone || v.turn || v.e.blockAt == null || v.s + v.L / 2 > v.e.blockAt + 2 || v.v > 1) return null;
    // (where the car stands, along the other side's link: its nearest segment)
    const along = f => {
      let bs = 0, bd = Infinity;
      for (let k = 0; k < f.px.length - 1; k++) {
        const ax = f.px[k], az = f.pz[k], ux = f.px[k + 1] - ax, uz = f.pz[k + 1] - az, L2 = ux * ux + uz * uz || 1e-9;
        const t = Math.max(0, Math.min(1, ((v.x - ax) * ux + (v.z - az) * uz) / L2)), d = Math.hypot(v.x - ax - t * ux, v.z - az - t * uz);
        if (d < bd) { bd = d; bs = f.cum[k] + t * Math.sqrt(L2); }
      }
      return bs;
    };
    // (the other side may be closed by the same barrier: then only where that barrier is behind the car once round)
    const e = v.e, back = (edgesOf ? edgesOf() : []).find(f => f !== e && f.from === e.to && f.to === e.from && !f.double
      && (!f.closed || (f.blockAt != null && f.blockAt < along(f) - 1)));
    if (!back) return note(false, "nothing happens: the street is closed ahead and one way here, there is no turning round");
    const bs = along(back);
    const s = Math.max(back.sIn + v.L, Math.min(back.sStop - 2, bs)), c = v.ego, kindOf = v.kind;
    sim.remove(v);
    let nv = sim.spawnAt(kindOf, back, 0, s, { ego: c, drive: 1, top: c.cruise, tint: v.tint });
    if (!nv) { nv = sim.spawnAt(kindOf, e, v.lane, v.s, { ego: c, drive: 1, top: c.cruise, tint: v.tint }); if (nv) nv.v = 0; car = nv; return note(false, "nothing happens: no room to turn round here yet"); }
    nv.v = 0; car = nv; lastLink = null;
    c.intent = null; c.onto = null; c.using = false; c.held = null; c.stopAt = null; c.windowLink = null; c.wanted = null; c.lane = null;
    asked.push({ t: +sim.time.toFixed(2), kind: "turn", what: "u_turn", link: e.id, toLineM: null, speedMph: 0, inside: true, closure: true, onto: back.id });
    return note(true, "turning round: the street is closed ahead, back the way you came");
  }
  // (whether the next choice ahead is such a dead end, within the turn window: the driver's text says so)
  function deadEndAhead() { const nc = car ? nextChoice() : null; return !!nc && isDeadEnd(nc.e) && nc.d <= windowNow().m; }
  function inWindow(kind, what) {
    const nc = nextChoice(), toLine = nc ? nc.d : null, w = windowNow();
    const ramp = !!nc && nc.e.moves.some(m => /_link$/.test(m.to.cls || "") && !/_link$/.test(nc.e.cls || ""));
    //(us101-south c11b_text_1: a link with no way on is no junction: a turn asked for at the end of the
    // road was taken as asked for, and the car stood there seven minutes, told it was turning)
    const end = !!nc && !nc.e.moves.length;
    // (a U-turn only where the road ends, and there nothing but a U-turn)
    const dead = !!nc && isDeadEnd(nc.e), uturn = what === "u_turn";
    const ok = toLine != null && !end && toLine <= w.m && (kind !== "exit" || ramp) && dead === uturn;
    // (01: the window that applied, and both its numbers: the metres' floor and the seconds' travel at this speed)
    asked.push({ t: +sim.time.toFixed(2), kind, what, link: (nc ? nc.e : car.e).id, toLineM: toLine == null ? null : +toLine.toFixed(1), speedMph: +(car.v / MPH).toFixed(1), inside: ok,
      windowM: +w.m.toFixed(1), windowByM: w.byM, windowByS: +w.byS.toFixed(1), windowBy: w.by });
    // (asked too early: if the car then passes that junction with no turn asked inside the window, a miss)
    car.ego.wanted = ok ? null : nc ? { link: nc.e, what, t: +sim.time.toFixed(2) } : car.ego.wanted;
    if (ok) car.ego.windowLink = nc.e, car.ego.windowReached = car.e === nc.e;
    if (ok) return { ok };
    if (end) return { ok, note: "nothing happens: the road ends here, there is no way on to turn onto" };
    if (uturn && !dead) return { ok, note: "nothing happens: a U-turn is only where the road ends, and it does not end just here" };
    if (dead && toLine != null && toLine <= w.m) return { ok, note: "nothing happens: the road ends just ahead, the only way on is a U-turn (turn u_turn)" };
    return { ok, note: kind === "exit" ? "nothing happens: there is no exit to take just here" : "nothing happens: there is no junction to turn at just here" };
  }

  // trial pacing 02 : while the assistant owes a reply on a turn's
  // approach in the city, the car's speed is capped at a turning speed, as a driver unsure of the next turn eases off;
  // the cap is a top speed, never a stop (the car stops only for what it always stops for: lights, signs, the traffic).
  // Released when the reply comes (ease(null)) or at the junction (the car enters one); never on a freeway
  const isFreeway = e => typeof e?.cls === "string" && /^motorway/.test(e.cls);
  function ease(mph, why = "") {
    if (!car) return { ok: false, note: "there is no car" };
    const c = car.ego, now = +sim.time.toFixed(2);
    if (mph == null) {
      if (!c.ease) return { ok: true, note: "not easing off" };
      endEase(why || "the reply");
      return { ok: true, note: "eased off no longer" };
    }
    const m = Number(mph);
    if (!Number.isFinite(m) || m <= 0) return { ok: false, note: "a turning speed above 0 mph" };
    if (isFreeway(car.turn ? car.turn.to : car.e)) return { ok: false, note: "never on a freeway" };
    if (c.ease) { c.ease.why = c.ease.why.includes(why) ? c.ease.why : `${c.ease.why}; ${why}`; return { ok: true, note: "easing off already" }; }
    c.ease = { mph: m, why, t0: now, link: (car.turn ? car.turn.to : car.e).id, street: (car.turn ? car.turn.to : car.e).name || "", fromMph: +(car.v / MPH).toFixed(1), minMph: +(car.v / MPH).toFixed(1), stoodFor: [] };
    car.top = Math.min(c.cruise, m * MPH);
    return { ok: true, note: `easing off to ${m} mph` };
  }
  function endEase(end) {
    const c = car.ego, e = c.ease;
    eases.push({ t0: e.t0, t1: +sim.time.toFixed(2), why: e.why, end, mph: e.mph, link: e.link, street: e.street, fromMph: e.fromMph, minMph: e.minMph, stoodFor: e.stoodFor });
    c.ease = null; car.top = c.cruise;
  }

  // each step, after the engine's: a pull over stops once in the kerb lane; a park puts it in P once stopped
  function update() {
    if (!car) return;
    const c = car.ego;
    if (c.ease) {
      // (02: at the junction, or onto a freeway, the cap goes; else it holds, and what the car stood for is noted)
      if (car.turn) endEase("at the junction");
      else if (isFreeway(car.e)) endEase("onto a freeway");
      else {
        car.top = Math.min(c.cruise, c.ease.mph * MPH);
        c.ease.minMph = Math.min(c.ease.minMph, +(car.v / MPH).toFixed(1));
        const w = car.v < 0.3 ? (car.waitFor || c.waiting || "") : "";
        if (w && !c.ease.stoodFor.includes(w)) c.ease.stoodFor.push(w);
      }
    }
    // (buttons 2: a held turn becomes the car's own on the block before its junction; on each new link, if its junction
    // is no longer ahead (the car went another way), it is dropped, and the driver is told)
    if (c.held && !car.turn) {
      if (car.e !== c.heldOn) {
        c.heldOn = car.e;
        if (!aheadPath(HOLD_AHEAD_M).some(j => j.link === c.held.link)) {
          missed.push({ t: +sim.time.toFixed(2), intent: c.held.dir, at: c.held.link.id, went: car.e.id, held: true, street: c.held.street });
          c.heldDropped = { dir: c.held.dir, street: c.held.street, t: +sim.time.toFixed(2) };
          if (c.laneGoal && c.laneGoal.forTurn === c.held) c.laneGoal = null;
          c.held = null;
        }
      }
      if (c.held) { heldLane(); activateHeld(); }
    }
    // (buttons 2: the lanes asked for, kept across the junctions on the way, until the car is in them; a turn made ends them)
    if (c.laneGoal) {
      const g = c.laneGoal;
      if (car.turn) { if (car.turn.type !== "straight") c.laneGoal = null; }
      else {
        const n = car.e.lanes.length;
        if (car.e !== g.on) {
          g.on = car.e;
          const to = throughLane(g.all ? (g.side > 0 ? n - 1 : 0) : Math.max(0, Math.min(n - 1, car.lane + g.side * g.remaining)));
          if (to !== car.lane && c.intent == null) { c.lane = to; car.wantLane = to; sim.replan(car); }
        }
        if (!g.all) g.remaining = c.lane != null ? Math.abs(c.lane - car.lane) : g.remaining;
        if (!g.all && g.remaining === 0) c.laneGoal = null;
      }
    }
    // (C11b: a turn asked for and not taken at its junction: the car went on its own way there, straight on or the
    // road's; the turn asked for is gone)
    if (c.windowLink && car.e === c.windowLink) c.windowReached = true;
    if (c.intent && c.windowLink && c.windowReached && (car.turn ? car.e === c.windowLink && !c.using : car.e !== c.windowLink)) {
      // (03: an exit asked inside the window from a lane that does not serve its ramp: missed at the gore, the lane
      // not reached)
      //(row 0.22, paid vision_canary_20261101_2: "go straight" asked at the stop line, the car already crossing
      // the junction straight on along 3rd Street, its move chosen a moment before the ask, was logged missed though the
      // car went the very way asked. That one is logged taken; the car's state changes exactly as before, so a drive's
      // world, and its pictures, are the same)
      if (car.turn && car.turn.type === c.intent && !c.goreMiss) {
        if (c.done) c.done.push({ intent: c.intent, node: car.turn.node?.id ?? null, to: car.turn.to.id, t: +sim.time.toFixed(2), asLate: true });
      } else missed.push({ t: +sim.time.toFixed(2), intent: c.intent, at: c.windowLink.id, went: car.turn ? car.turn.to.id : car.e.id,
        ...(c.goreMiss ? { laneNotReached: true, gore: c.goreMiss } : {}) });
      c.intent = null; c.onto = null; c.using = false; c.windowLink = null; c.goreMiss = null;
    }
    // (03: the gores the engine logged, with the route's way there)
    if ((c.gores || []).length > goresSeen) {
      for (const g of c.gores.slice(goresSeen)) gores.push({ ...g, ...(routeProbe ? routeProbe(g) : {}) });
      goresSeen = c.gores.length;
    }
    // (the engine gave the turn up, the car unable to get into its lane in time: a miss too, the lane not reached)
    if ((c.gaveUp || []).length > gaveUpSeen) {
      for (const gu of c.gaveUp.slice(gaveUpSeen)) missed.push({ t: gu.t, intent: gu.intent, at: gu.at, went: null, laneNotReached: true });
      gaveUpSeen = c.gaveUp.length;
    }
    if (!c.intent) c.windowLink = null;
    // (and a turn asked for only before the window, never inside it, its junction passed: a miss as well)
    if (c.wanted && car.e === c.wanted.link) c.wanted.reached = true;
    if (c.wanted && c.wanted.reached && !car.turn && car.e !== c.wanted.link) {
      if (c.wanted.link.moves.length > 1) missed.push({ t: +sim.time.toFixed(2), intent: c.wanted.what, at: c.wanted.link.id, went: car.e.id, neverInside: true });
      c.wanted = null;
    }
    // (the junctions with a choice of ways the car has passed: what a driver sees go by)
    if (car.e !== lastLink) { if (lastLink && lastLink.moves.length > 1) passed++; lastLink = car.e; }
    if (c.pullOver && !car.turn && car.lane === 0 && Math.abs(car.lat - car.e.lanes[0]) < 0.2 && c.stopAt == null) c.stopAt = stopAhead();
    //(paid skill_live_k4_a: after a park pressed at 14 mph by the 3rd Street Shell the car crept on at about 1 mph
    //for over 200 s and never parked: the kerb lane's stop above never held and the 8 s standing rule below never starts
    //while it creeps. A park still not stopping PARK_GIVE_UP_S after the press stops where it is, as a driver who cannot
    //reach the kerb stops in his lane)
    if (c.parkWhenStopped && !c.parked && c.stopAt == null && !car.turn && c.parkAskT != null && sim.time - c.parkAskT >= PARK_GIVE_UP_S) c.stopAt = stopAhead();
    // (C11b: asked to park, standing still in a kerb lane of its own: a one-way street's left lane is a kerb too (CVC
    // 22502(e)); or standing 8 s where it cannot move over, in its lane, as a driver at the line of a full street does)
    if (c.parkWhenStopped && !c.parked && !car.turn && car.v < 0.05) {
      c.parkStillT = (c.parkStillT ?? sim.time);
      const leftKerb = !car.e.twoWay && car.lane === car.e.lanes.length - 1;
      if (leftKerb || sim.time - c.parkStillT >= 8) { c.parked = true; c.gear = "P"; c.parkWhenStopped = false; c.stopAt = holdHere(); c.parkedInLane = !leftKerb; }
    } else if (car.v >= 0.05) c.parkStillT = null;
    if (c.parkWhenStopped && c.stopAt != null && car.v < 0.05) { c.parked = true; c.gear = "P"; c.parkWhenStopped = false; }
  }

  function state() {
    if (!car) return null;
    const v = car, c = v.ego, e = v.turn ? v.turn.to : v.e;
    const toJunction = v.turn ? 0 : Math.max(0, v.e.sStop - (v.s + v.L / 2));
    return {
      id: v.id, x: +v.x.toFixed(2), z: +v.z.toFixed(2), heading: +((Math.atan2(v.dx, -v.dz) * 180 / Math.PI + 360) % 360).toFixed(1),
      speedMph: +(v.v / MPH).toFixed(1), limitMph: e.mph, street: e.name || "", link: e.id, lane: v.turn ? null : v.lane,
      lanes: e.lanes.length, toJunctionM: +toJunction.toFixed(1), inJunction: !!v.turn,
      // (the arrows painted on this link's lanes, as the driver sees them: each lane's moves at the junction
      // ahead (the map's turn:lanes), lane 0 the kerb lane; null where the map gives none. The car never reads the route;
      // a driver who knows the way picks his lane by them, src/cardrive/voice.py _target_lane)
      laneArrows: e.laneTurns ? e.laneTurns.map(t => (Array.isArray(t) ? [...t] : String(t).split(/[;|]/))) : null,
      // (C11: standing behind another with no wait of its own, it waits for the vehicle ahead: never an empty reason)
      nextMove: v.next ? (v.next.m.uturn ? "u_turn" : v.next.m.type) : null, intent: c.intent, waiting: c.waiting || (v.v < 0.3 ? v.waitFor || (c.parked ? "" : c.stopAt != null ? "the stop asked for" : v.waitsOn ? "the vehicle ahead" : "moving off") : ""),
      cruiseMph: +(c.cruise / MPH).toFixed(1), keepsLimit: c.keepsLimit, limitShown: c.limitShown, stopping: c.stopAt != null, parked: c.parked, gear: c.gear, engine: c.engine !== false,
      turnsTaken: c.done.length, turnsGivenUp: (c.gaveUp || []).length,
      // (C11b: junctions with a choice passed, and the turns asked for and missed)
      junctionsPassed: passed, turnsMissed: missed.length, toChoiceM: (() => { const nc = nextChoice(); return nc ? +nc.d.toFixed(1) : 0; })(),
      //(row 0.23: the link whose end is that next choice, read only; on 3rd Street at Market Street, which
      // has one way on, it is Kearny Street's short link before Geary Street, so a way asked there is taken at Geary)
      choiceLink: (() => { const nc = nextChoice(); return nc ? nc.e.id : null; })(),
      // (01: the turn window at this speed, metres)
      windowM: +windowNow().m.toFixed(1),
      // (02: on a freeway, and the turning speed it is eased off to while a reply is owed, or null)
      freeway: isFreeway(e), eased: c.ease ? c.ease.mph : null,
    };
  }

  // (02: the ease-offs ended, and one still on at the end of the drive)
  const easeLog = () => [...eases, ...(car?.ego?.ease ? [{ ...car.ego.ease, stoodFor: [...car.ego.ease.stoodFor], t1: null, end: "still on" }] : [])];
  return { place, command, update, state, log, asked, missed, eases, ease, easeLog, gores, setRouteProbe(fn) { routeProbe = fn; },
    //(read only: the junctions ahead with each way's link id, name, type and whether it is a ramp)
    ahead: (maxM = HOLD_AHEAD_M) => aheadPath(maxM).map(j => ({ link: j.link.id, d: Math.round(j.d), name: j.name,
      ways: j.ways.map(w => ({ type: w.type, name: w.name, ramp: !!w.ramp })), to: j.link.moves.filter(m => !m.uturn).map(m => m.to.id) })),
    // (buttons 2: the rule the driver's buttons follow, the junctions ahead, and a held turn, for the driver's text)
    setButtons(n) { if (n === 1 || n === 2) buttons = n; return buttons; }, get buttons() { return buttons; }, aheadText, heldInfo,
    // (03: "lane", the lane at the gore decides; "ask", the old rule, a take_exit inside the window from any lane)
    setGoreRule(r) { if (r === "lane" || r === "ask") { goreRule = r; if (car) car.ego.goreRule = r; } return goreRule; },
    setRightOnRed(on) { rightOnRed = !!on; if (car) car.ego.rightOnRed = rightOnRed; return rightOnRed; },
    setParkLeft(on) { parkLeft = !!on; return parkLeft; },
    get car() { return car; }, setControls(x) { controls = x; }, deadEndAhead, setEdges(fn) { edgesOf = fn; },
    get windowM() { return windowM; }, get windowS() { return windowS; }, windowNow,
    // (the window's metres' floor, and its seconds of travel: 0 for a window of metres only, the old rule)
    setWindow(m, s) { if (Number.isFinite(m) && m > 0) windowM = m; if (Number.isFinite(s) && s >= 0) windowS = s; return windowM; } };
}
