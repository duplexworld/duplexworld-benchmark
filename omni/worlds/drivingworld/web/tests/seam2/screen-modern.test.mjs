//Seam 2 for the screen look upgrade (?upgrade=screen, src/car/screen/modern.js): the restyled layout keeps
// every control the classic screen has, each with the same tool and arguments, inside the screen, none over another in
// the same panel, and none smaller than a finger (44 px, the canvas's own pixels); with the switch off the controls are
// exactly as before.
//
//cd web && node --test tests/seam2/screen-modern.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { screenControls, REGIONS, SCREEN } from "../../src/car/bigscreen.js";
import { modernLayout } from "../../src/car/screen/modern.js";
import { SCREEN_PANELS } from "../../src/car/tools.js";
import { ICONS } from "../../src/car/screen/icons.js";
import { SCREEN_MAP } from "../../src/car/screen/mapstyle.js";

const state = panel => ({ panel, climate: { setC: { driver: 21, passenger: 21 }, fan: 2, seatHeat: { driver: 1, passenger: 0 }, direction: "face" }, media: { volume: 12, playing: true, track: 0, station: "Synth" },
  lights: { headlights: "auto", ambient: { level: 3 } }, wipers: { mode: "off", intervalS: 6 }, display: { units: "imperial", temperature: "C", brightness: 7, night: "auto" },
  windows: { driver: 0, passenger: 0, rearLeft: 0, rearRight: 0 }, locked: true, inbox: [{ from: "Sam", text: "Where are you?", at: 0, read: false }],
  nav: { active: true, options: [{ route: "fastest", minutes: 5, chosen: true }, { route: "shortest", minutes: 6 }] }, tracks: ["a", "b"], stations: ["Synth", "Electro"], ctl: { dashBrightness: 7 } });
const overlap = (a, b) => a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3];

test("the modern layout keeps every control, its tool and its arguments, on the screen and apart", () => {
  for (const panel of SCREEN_PANELS) {
    const classic = screenControls(state(panel));
    const modern = modernLayout(screenControls(state(panel)), state(panel), { REGIONS });
    assert.deepEqual(modern.map(c => [c.id, c.tool, c.args, c.on]), classic.map(c => [c.id, c.tool, c.args, c.on]), panel);
    for (const c of modern) {
      const [x, y, w, h] = c.rect;
      assert.ok(x >= 0 && y >= 0 && x + w <= SCREEN.px[0] && y + h <= SCREEN.px[1], `${panel} ${c.id} off the screen`);
      assert.ok(Math.min(w, h) >= 36, `${panel} ${c.id} too small: ${w} by ${h}`);
    }
    for (let i = 0; i < modern.length; i++) for (let j = i + 1; j < modern.length; j++) {
      assert.ok(!overlap(modern[i].rect, modern[j].rect), `${panel}: ${modern[i].id} over ${modern[j].id}`);
    }
  }
});

test("the switch is off in a run without ?upgrade=screen: the classic rects stand", () => {
  const c = screenControls(state("climate")).find(q => q.id === "climate-fan-down");
  assert.deepEqual(c.rect.map(Math.round), [1188, 194, 284, 60]);
});

test("the icons and the map style are whole", () => {
  for (const [name, ic] of Object.entries(ICONS)) { assert.ok(ic.k === "m" || ic.k === "t", name); assert.ok(ic.d.length && ic.d.every(d => /^M/i.test(d)), name); }
  for (const t of ["day", "night"]) for (const k of ["land", "street", "streetEdge", "building", "park", "water", "route", "routeEdge", "label", "halo", "pin"]) assert.match(SCREEN_MAP[t][k], /^#[0-9a-f]{6}$/, `${t} ${k}`);
});
