// What the address bar asks for: test mode, layers to switch off, frame cap, quality and how
// busy the streets are.
//?test=1 ?off=life,sound ?fps=60 ?quality=high ?people=900 ?traffic=150
//?mouse=drag ?look=150 ?invert=1 (ticket W13: the mouse in Follow and First person)
//?wobble=0 the glasses' head wobble off for this page (config/world.yaml settings.head_wobble)
//?ss=2 supersampling: draw at exactly this many times the page's pixels (1 to 4), whatever the
//screen; a picture (test mode) is scaled back down to the page's size, so it is sharper, not bigger

// quality sets only the drawing resolution; how many people and vehicles is the sliders' job
export const QUALITY = {
  moderate: { pixelRatioCap: 1.0 },
  high: { pixelRatioCap: 2.0 },
};

// the two busyness sliders: people in the crowd round the focus, moving vehicles round the focus
//the defaults are config/world.yaml settings people and traffic (web/vite.config.js builds them in);
// people 100 (was 300) and traffic 0 (was 80; 0 is a street with no cars, the map's parked ones hidden too, real-cars).
// The ranges now start at 0. Under node (seam2) the yaml is not built in and the same values stand here.
const WORLD = typeof __WORLD_SETTINGS__ !== "undefined" ? __WORLD_SETTINGS__ : {};
export const PEOPLE = { min: 0, max: 1500, initial: Number(WORLD.people ?? 100) };
export const TRAFFIC = { min: 0, max: 300, initial: Number(WORLD.traffic ?? 0) };
//(the call runtime) every walking pace, the walker's and the crowd's, times this (config/world.yaml
// settings walk_speed_factor; 1 is real time); the walk cycles play as fast. Signals keep real time.
export const WALK_FACTOR = Number(WORLD.walk_speed_factor ?? 1);
// the call's crowd rules (?calm=1): nobody within nearM of the walker or on his own pavement, at most maxShown seen
export const CALM = { maxShown: Number(WORLD.call_people_max_shown ?? 5), nearM: Number(WORLD.call_people_min_m ?? 8) };
//the glasses' head wobble in First person, Smart home world's (worlds/homeworld src/user/head_wobble.py, read
// only): a sideways sway of 4 cm over 3.0 s, a turn of 1.2 degrees over 2.6 s and a nod of 0.6 degrees over 1.9 s
// (phase 0.7 rad), pure sines of the world clock; plus, while he walks, a step bob of step_bob_cm (peak to peak) once a
// step of STEP_M, from the ground he has covered. config/world.yaml settings head_wobble, head_wobble_scale, step_bob_cm.
export const HEAD_WOBBLE = {
  on: WORLD.head_wobble ?? true, scale: Number(WORLD.head_wobble_scale ?? 1), bobCm: Number(WORLD.step_bob_cm ?? 4),
  lateralM: 0.04, lateralPeriodS: 3.0, yawDeg: 1.2, yawPeriodS: 2.6, horizonDeg: 0.6, horizonPeriodS: 1.9,
  horizonPhaseRad: 0.7, stepM: 0.88,
};
// ticket W13: how fast the captured mouse turns the view, in percent of normal
export const LOOK = { min: 25, max: 300, initial: 100 };
// "game": a click captures the mouse and moving it looks round (as in COD or PUBG), Esc frees
// it; "drag": the mouse stays free and a drag looks round
export const MOUSE_MODES = ["game", "drag"];

// a whole number inside the range; anything unreadable gives the default
export function clampTo(range, value) {
  const n = typeof value === "number" ? value : value == null || String(value).trim() === "" ? NaN : Number(value);
  if (!Number.isFinite(n)) return range.initial;
  return Math.min(range.max, Math.max(range.min, Math.round(n)));
}

export function readSettings(search = location.search) {
  const q = new URLSearchParams(search);
  const fps = q.get("fps") === "60" ? 60 : 30;
  const quality = q.get("quality") === "high" ? "high" : "moderate";
  const off = new Set((q.get("off") || "").split(",").map(s => s.trim()).filter(Boolean));
  const people = clampTo(PEOPLE, q.get("people"));
  const traffic = clampTo(TRAFFIC, q.get("traffic"));
  const mouse = q.get("mouse") === "drag" ? "drag" : "game";
  const look = clampTo(LOOK, q.get("look"));
  const invert = q.get("invert") === "1";
  const ss = q.has("ss") ? Math.min(4, Math.max(1, Number(q.get("ss")) || 1)) : 0; // 0: the quality cap decides
  const wobble = q.has("wobble") ? !["0", "false", "off", "no"].includes(String(q.get("wobble")).toLowerCase()) : !!HEAD_WOBBLE.on;
  return { test: q.has("test"), fps, quality, off, people, traffic, mouse, look, invert, ss, wobble };
}
