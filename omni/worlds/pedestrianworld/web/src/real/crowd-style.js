// Seeded appearances shared by the OSM city's pedestrian layers.
export const RADIUS = 350;
export const NEAR_RADIUS = 90;

function hash(text) {
  let value = 2166136261;
  for (let i = 0; i < text.length; i++) {
    value ^= text.charCodeAt(i);
    value = Math.imul(value, 16777619);
  }
  return value >>> 0;
}

export function rngFor(key) {
  let state = hash(key);
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let value = Math.imul(state ^ (state >>> 15), 1 | state);
    value = (value + Math.imul(value ^ (value >>> 7), 61 | value)) ^ value;
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

const hexes = list => list.map(value => parseInt(value.slice(1), 16));
export const PALETTE = {
  skin: hexes(["#f6d7bd", "#eec3a0", "#e0ad85", "#c98c62", "#a96d4a", "#8a5539", "#6b4130"]),
  hair: hexes(["#2f2a2e", "#4a3428", "#6e4630", "#9a5a36", "#c27a45", "#d9b06a", "#ecd9a6"]),
  grey: hexes(["#b9b4b0", "#e8e4de", "#9c9792"]),
  top: hexes(["#7393b3", "#56708f", "#efe2c2", "#c46b4b", "#8c8a4b", "#a6b58c", "#d6a44c", "#c98e86",
    "#433b4d", "#7a5238", "#f6efdf", "#5f6b7d", "#b5534a", "#6f8f7a", "#9a7bb0", "#e3b7a0"]),
  bottom: hexes(["#56708f", "#3f4a63", "#433b4d", "#6b5a4a", "#a89a7a", "#5f6b7d", "#2f2c33", "#8c8a4b", "#c9b99a"]),
  shoes: hexes(["#3a3038", "#f2ebe0", "#7a5238", "#b5534a", "#56708f", "#6b6f60"]),
  accent: hexes(["#c46b4b", "#d6a44c", "#7393b3", "#a6b58c", "#c98e86", "#f2e3c6", "#5f8a7a", "#9a7bb0", "#e0a86a", "#6b4f6f"]),
};
export const ACC = { bag: 1, backpack: 2, umbrella: 3, cup: 4, phone: 5, cane: 6 };
const bit = value => 1 << (value - 1);

function pickModel(value, names) {
  const weights = (names.length ? names : ["any"]).map(name => (/male_c$/.test(name) ? 0.25 : 1));
  let target = value * weights.reduce((a, b) => a + b, 0);
  for (let i = 0; i < weights.length; i++) {
    if ((target -= weights[i]) <= 0) return i;
  }
  return weights.length - 1;
}

const hairColour = index => (
  index < PALETTE.hair.length ? PALETTE.hair[index] : PALETTE.grey[index - PALETTE.hair.length]
);

export function makeLook(random, names, age = "adult") {
  const pick = list => Math.floor(random() * list.length) % list.length;
  const look = {
    model: pickModel(random(), names),
    age,
    skin: pick(PALETTE.skin),
    hair: pick(PALETTE.hair),
    top: pick(PALETTE.top),
    bottom: pick(PALETTE.bottom),
    shoes: pick(PALETTE.shoes),
    accent: pick(PALETTE.accent),
    acc: 0,
    scale: age === "child" ? 0.64 + random() * 0.1 : 0.93 + random() * 0.13,
    key: "",
    tints: [],
  };
  if (age === "elder") look.hair = PALETTE.hair.length + pick(PALETTE.grey);
  const value = random();
  if (age === "elder") look.acc = value < 0.45 ? bit(ACC.cane) : value < 0.6 ? bit(ACC.bag) : 0;
  else if (age === "child") look.acc = value < 0.35 ? bit(ACC.backpack) : 0;
  else look.acc = value < 0.16 ? bit(ACC.bag) : value < 0.3 ? bit(ACC.backpack) :
    value < 0.4 ? bit(ACC.cup) : value < 0.46 ? bit(ACC.umbrella) : 0;
  look.key = [look.model, look.age, look.skin, look.hair, look.top, look.bottom, look.shoes, look.accent, look.acc].join(".");
  look.tints = [PALETTE.skin[look.skin], hairColour(look.hair), PALETTE.top[look.top], PALETTE.bottom[look.bottom],
    PALETTE.shoes[look.shoes], PALETTE.accent[look.accent]];
  return look;
}
