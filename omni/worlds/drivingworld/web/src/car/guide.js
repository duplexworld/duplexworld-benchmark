// C11b, trial pacing 09: the lane guidance for a freeway exit or fork of the route, as a sat-nav gives it
//(a teammate pending the confirmation). No three.js here.
//
//laneGuide(next, e, car) -> null, or { split, side, toward, lanes, use, car_lane, car_lanes, to_cross, say }
//
//next: the navigation's next step (src/car/nav.js state.next); e: the freeway link it leaves from (the gore's link,
//next.from) as the traffic engine has it; car: the driver's car (src/car/drive.js state). The lanes that serve the
// way the route goes are the gore's own rule (src/traffic/sim.js goreLanes): for an exit, the lanes that serve the
// ramp; for a fork that keeps to the freeway, every lane but those only for the ramp. Lanes are counted from the kerb
// (0 the right-hand lane), as the record's car.lane is, and the lanes to cross are counted the way the scoring counts
// them (src/cardrive/scoring.py _lanes_to_cross). Only a split on a motorway (where the lane decides, trial pacing
// 03); a city turn has none.
import { goreLanes } from "../traffic/sim.js";

const isRamp = e => typeof e?.cls === "string" && e.cls.endsWith("_link");
const MI = 1609.344, FT = 0.3048;

// "in 1.2 mi", "in 800 ft": a sat-nav's distance (miles from 400 m, else feet to the nearest 50)
export function distanceWords(m) {
  return m >= 400 ? `in ${(m / MI).toFixed(1)} mi` : `in ${Math.max(50, Math.round(m / FT / 50) * 50)} ft`;
}

// "the right lane", "the right 2 lanes", "the left 3 lanes", "lanes 2 to 3 from the right"
function lanesWords(use, n) {
  const k = use.length;
  if (!k) return "no lane";
  const word = `${k > 1 ? `${k} ` : ""}lane${k > 1 ? "s" : ""}`;
  if (k === n) return "any lane";
  if (use.every((l, i) => l === i)) return `the right ${word}`;
  if (use.every((l, i) => l === n - k + i)) return `the left ${word}`;
  return `lanes ${use[0] + 1} to ${use[k - 1] + 1} from the right`;
}

export function laneGuide(next, e, car) {
  if (!next || !e || !["exit", "keep_left", "keep_right"].includes(next.type) || e.cls !== "motorway") return null;
  const pool = (e.moves || []).filter(m => !m.uturn && m.to);
  const ramps = pool.filter(m => isRamp(m.to)), thr = pool.filter(m => !isRamp(m.to));
  const mine = pool.find(m => m.to.gid === next.link);
  if (!ramps.length || !thr.length || !mine) return null;
  const toRamp = isRamp(mine.to);
  const ramp = toRamp ? mine : ramps[0], through = toRamp ? thr.find(m => m.type === "straight") ?? thr[0] : mine;
  const g = goreLanes(e, ramp, through), n = e.lanes.length;
  const use = toRamp ? g.exit.slice() : e.lanes.map((_, l) => l).filter(l => !g.only.includes(l));
  const right = g.side === "right";
  // (the side the route goes: an exit's is the ramp's; a fork's is the side its own branch keeps to)
  const side = toRamp ? g.side : next.type === "keep_left" ? "left" : next.type === "keep_right" ? "right" : right ? "left" : "right";
  const lane = car && car.lane != null && !car.inJunction ? car.lane : null;
  let cross = null;
  if (lane != null) {
    if (toRamp) cross = right ? Math.max(0, lane - Math.max(...g.exit)) : Math.max(0, Math.min(...g.exit) - lane);
    else if (!g.only.length) cross = 0;
    else cross = right ? Math.max(0, Math.max(...g.only) + 1 - lane) : Math.max(0, lane - (Math.min(...g.only) - 1));
  }
  const split = toRamp ? "exit" : "fork";
  const toward = next.street || null;
  const what = toRamp ? `take the exit${toward ? ` toward ${toward}` : ""}` : `keep ${side}${toward ? ` onto ${toward}` : ""} at the fork`;
  const lanes = cross == null ? `use ${lanesWords(use, n)}` : cross === 0 ? `you are in a lane for it (${lanesWords(use, n)})`
    : `use ${lanesWords(use, n)}, ${cross} lane${cross > 1 ? "s" : ""} to cross`;
  return { split, side, toward, lanes: n, use, car_lane: lane, car_lanes: car?.lanes ?? null, to_cross: cross,
    say: `${distanceWords(next.inM)}, ${what}; ${lanes}` };
}
