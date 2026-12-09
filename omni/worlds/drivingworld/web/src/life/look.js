// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/life/crowd.js, the outfit palettes and makeLook
// only (the crowd's walking is not needed for still people).
// Appearance palettes, sRGB hex: soft and warm, never neon.
const hexes = list => list.map(h => parseInt(h.slice(1), 16));
export const PALETTE = {
  skin: hexes(["#f6d7bd", "#eec3a0", "#e0ad85", "#c98c62", "#a96d4a", "#8a5539", "#6b4130"]),
  hair: hexes(["#2f2a2e", "#4a3428", "#6e4630", "#9a5a36", "#c27a45", "#d9b06a", "#ecd9a6"]),
  grey: hexes(["#b9b4b0", "#e8e4de", "#9c9792"]),
  top: hexes(["#7393b3", "#56708f", "#efe2c2", "#c46b4b", "#8c8a4b", "#a6b58c", "#d6a44c", "#c98e86",
    "#433b4d", "#7a5238", "#f6efdf", "#5f6b7d", "#b5534a", "#6f8f7a", "#9a7bb0", "#e3b7a0"]),
  bottom: hexes(["#56708f", "#3f4a63", "#433b4d", "#6b5a4a", "#a89a7a", "#5f6b7d", "#2f2c33", "#8c8a4b", "#c9b99a"]),
  shoes: hexes(["#3a3038", "#f2ebe0", "#7a5238", "#b5534a", "#56708f", "#6b6f60"]),
  accent: hexes(["#c46b4b", "#d6a44c", "#7393b3", "#a6b58c", "#c98e86", "#f2e3c6", "#5f8a7a", "#9a7bb0", "#e0a86a", "#6b4f6f"]),
  dog: hexes(["#c98a4b", "#f0e2c8", "#4a3a32", "#8a6a4a", "#d9c3a0", "#6e5a4c"]),
};
export const ACC = { bag: 1, backpack: 2, umbrella: 3, cup: 4, phone: 5, cane: 6 };
const bit = a => 1 << (a - 1);

// models: index into the pedestrian models (sorted names); the police officer is rare
function pickModel(r, names) {
  const w = (names.length ? names : ["any"]).map(n => (/male_c$/.test(n) ? 0.25 : 1));
  let t = r * w.reduce((a, b) => a + b, 0);
  for (let i = 0; i < w.length; i++) if ((t -= w[i]) <= 0) return i;
  return w.length - 1;
}

export const hairColour = i => (i < PALETTE.hair.length ? PALETTE.hair[i] : PALETTE.grey[i - PALETTE.hair.length]);

export function makeLook(rnd, names, age = "adult") {
  const pick = list => Math.floor(rnd() * list.length) % list.length;
  const model = pickModel(rnd(), names);
  const look = {
    model, age, skin: pick(PALETTE.skin), hair: pick(PALETTE.hair), top: pick(PALETTE.top),
    bottom: pick(PALETTE.bottom), shoes: pick(PALETTE.shoes), accent: pick(PALETTE.accent), acc: 0,
    scale: age === "child" ? 0.64 + rnd() * 0.1 : 0.93 + rnd() * 0.13, key: "",
    tints: /** @type {number[]} */ ([]),
  };
  if (age === "elder") look.hair = PALETTE.hair.length + pick(PALETTE.grey);
  const r = rnd();
  if (age === "elder") look.acc = r < 0.45 ? bit(ACC.cane) : r < 0.6 ? bit(ACC.bag) : 0;
  else if (age === "child") look.acc = r < 0.35 ? bit(ACC.backpack) : 0;
  else look.acc = r < 0.16 ? bit(ACC.bag) : r < 0.3 ? bit(ACC.backpack) : r < 0.4 ? bit(ACC.cup) : r < 0.46 ? bit(ACC.umbrella) : 0;
  look.key = [look.model, look.age, look.skin, look.hair, look.top, look.bottom, look.shoes, look.accent, look.acc].join(".");
  // the packed outfit colours the renderer uploads, worked out once per look
  look.tints = [PALETTE.skin[look.skin], hairColour(look.hair), PALETTE.top[look.top], PALETTE.bottom[look.bottom],
    PALETTE.shoes[look.shoes], PALETTE.accent[look.accent]];
  return look;
}
