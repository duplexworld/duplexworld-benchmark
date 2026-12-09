// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/settings.js; unchanged.
// What the address bar asks for: test mode, layers to switch off, frame cap, quality and how
// busy the streets are.
//?test=1 ?off=life,sound ?fps=60 ?quality=high ?people=900 ?traffic=150
//?mouse=drag ?look=150 ?invert=1 (ticket W13: the mouse in Follow and First person)

// quality sets only the drawing resolution; how many people and vehicles is the sliders' job
export const QUALITY = {
  moderate: { pixelRatioCap: 1.0 },
  high: { pixelRatioCap: 2.0 },
};

// the two busyness sliders: people in the crowd round the focus, moving vehicles round the focus
//(the pilot tasks: the floor 0 for a task's own people lever too, as NYC World's calm street of 100 people for
//calls; the default stays 300)
export const PEOPLE = { min: 0, max: 1500, initial: 300 };
//(the pilot tasks: the floor 0, so a task's own traffic lever can ask for a light street, as NYC World's calm
//street for calls, its commit 192c034; the default stays 80, so a task without the lever draws as before)
export const TRAFFIC = { min: 0, max: 300, initial: 80 };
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
  return { test: q.has("test"), fps, quality, off, people, traffic, mouse, look, invert };
}
