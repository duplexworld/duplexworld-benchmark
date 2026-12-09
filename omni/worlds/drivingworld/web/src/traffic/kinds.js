// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/traffic/kinds.js; adapted: mixChooser added (C06).
// The vehicle kinds of Midtown traffic: size (metres, width, length, height, as built in
// blender/vehicles/build.py), driving manners, how common each is, and colours.
//
// Yellow cabs are about a third of moving traffic, like Midtown. Private cars, vans and box
// trucks take a muted body colour per vehicle (the model's tint mask); cabs, police, ambulances,
// sanitation trucks, fire engines and buses keep their livery. `standIn` is the colour of the
// simple far-away stand-in.

export const KINDS = {
  taxi: { size: [1.9, 4.75, 1.62], vmax: 11.5, accel: 2.0, moving: 33, parked: 6, standIn: "#f2b440" },
  sedan: { size: [1.85, 4.75, 1.45], vmax: 11, accel: 1.8, moving: 18, parked: 30, tinted: true },
  suv: { size: [2.0, 4.95, 1.8], vmax: 11, accel: 1.7, moving: 13, parked: 22, tinted: true },
  hatchback: { size: [1.8, 4.1, 1.42], vmax: 11, accel: 1.9, moving: 7, parked: 14, tinted: true },
  van: { size: [2.0, 5.3, 2.05], vmax: 10, accel: 1.4, moving: 7, parked: 10, tinted: true },
  pickup: { size: [2.0, 5.6, 1.85], vmax: 10.5, accel: 1.5, moving: 4, parked: 6, tinted: true },
  delivery: { size: [2.3, 6.8, 3.0], vmax: 9.5, accel: 1.1, moving: 9, parked: 7, tinted: true },
  police: { size: [1.95, 5.05, 1.6], vmax: 11.5, accel: 2.0, moving: 2.5, parked: 1, standIn: "#e9e1d2" },
  ambulance: { size: [2.3, 6.6, 2.8], vmax: 10.5, accel: 1.4, moving: 1, parked: 0, standIn: "#efe6d6" },
  garbage: { size: [2.5, 8.2, 3.3], vmax: 8, accel: 0.9, moving: 1.2, parked: 0, standIn: "#9cbf9a" },
  firetruck: { size: [2.5, 10.0, 3.2], vmax: 9.5, accel: 1.0, moving: 0.5, parked: 0, standIn: "#c9503c" },
  bus: { size: [2.55, 12.2, 3.15], vmax: 8.5, accel: 1.0, moving: 0, parked: 0, bus: true, standIn: "#eee5d3" },
};
export const KIND_NAMES = Object.keys(KINDS);
export const BUS_SHARE = 0.045; // of the moving vehicles near the focus, on the bus avenues

// muted Ghibli body colours for private cars, neutrals most common, like a real street
/** @type {[string, number][]} */
export const BODY_COLOURS = [
  ["#f1ece2", 5], ["#c9c6c8", 4], ["#4f4a5a", 4], ["#8d8a96", 3], ["#55627e", 2], ["#7f9cc0", 2],
  ["#93545a", 1.5], ["#9ab58a", 1.2], ["#c47a5a", 1.2], ["#d39a93", 0.8], ["#6f8f6a", 1], ["#8e6f8e", 0.8],
  ["#b8ada0", 2], ["#a3a36a", 0.6], ["#efe4cc", 1.5],
];

// a weighted chooser over a field of KINDS (u in 0..1)
export function chooser(field) {
  const list = KIND_NAMES.filter(k => KINDS[k][field] > 0);
  const total = list.reduce((t, k) => t + KINDS[k][field], 0);
  return u => {
    let r = u * total;
    for (const k of list) if ((r -= KINDS[k][field]) <= 0) return k;
    return list[list.length - 1];
  };
}

// C04 and C06: a weighted chooser over a list of [kind, weight] (California's mixes, without New York's cabs)
export function mixChooser(mix) {
  const total = mix.reduce((t, [, w]) => t + w, 0);
  return u => {
    let r = u * total;
    for (const [k, w] of mix) if ((r -= w) <= 0) return k;
    return mix[mix.length - 1][0];
  };
}

export function bodyColour(u) {
  const total = BODY_COLOURS.reduce((t, c) => t + c[1], 0);
  let r = u * total;
  for (const [hex, w] of BODY_COLOURS) if ((r -= w) <= 0) return hex;
  return BODY_COLOURS[0][0];
}
