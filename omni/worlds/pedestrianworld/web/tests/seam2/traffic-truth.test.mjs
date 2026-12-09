// Seam 2: the traffic's own truth (tests/traffic-truth.js, ) catches what it is there to catch, on vehicles placed
// by hand: two footprints overlapping (and not two touching end to end, nor one on a viaduct over the other), a pair
// standing nose to nose for 120 s with nothing else there (stuck), and a queue behind a red light (not stuck).
import { test } from "node:test";
import assert from "node:assert/strict";
import { overlap, trafficCheck } from "../traffic-truth.js";

const car = (id, x, z, extra = {}) => ({ id, kind: "sedan", x, z, y: 0, dx: 1, dz: 0, length: 4.75, width: 1.85, speed: 0, link: "L1", along: x + 100, ...extra });
const map = { links: { L1: { to: 7, sStop: 150, cwIn: 0, cwOut: 0 } }, nodes: { 7: { x: 50, z: 0 } } };

test("footprints overlap when their rectangles do, at any heading, and touching end to end is not an overlap", () => {
  assert.equal(overlap(car(1, 0, 0), car(2, 4.0, 0)), true);
  assert.equal(overlap(car(1, 0, 0), car(2, 4.75, 0)), false);
  assert.equal(overlap(car(1, 0, 0), car(2, 0, 1.9)), false);
  const s = Math.SQRT1_2; // one slanted 45 degrees, its corner into the other's side
  assert.equal(overlap(car(1, 0, 0), car(2, 3.2, 2.2, { dx: s, dz: s })), true);
  assert.equal(overlap(car(1, 0, 0), car(2, 4.6, 3.6, { dx: s, dz: s })), false);
});

test("a pair overlapping is counted once however many looks, and one on a viaduct over the other not at all", () => {
  const check = trafficCheck({ ...map, light: () => null });
  for (let t = 0; t < 10; t++) check.look(t, [car(1, 0, 0), car(2, 4.0, 0), car(3, 20, 0), car(4, 20, 0.5, { y: 6.5 })]);
  const r = check.result();
  assert.equal(r.overlapPairs, 1);
  assert.equal(r.overlaps, 10);
  assert.deepEqual([r.pairs[0].a.id, r.pairs[0].b.id], [1, 2]);
});

test("two standing nose to nose for 120 s, nothing else about, are stuck; a queue at a red light is not", () => {
  const check = trafficCheck({ ...map, light: () => null });
  const red = trafficCheck({ ...map, light: link => link === "L1" });
  for (let t = 0; t <= 130; t += 0.5) {
    // nose to nose: each in front of the other, nothing moving, no light
    check.look(t, [car(1, 0, 0), car(2, 6, 0, { dx: -1 })]);
    // a queue: the first at its line on a red, two behind it
    red.look(t, [car(1, 47, 0, { along: 147 }), car(2, 40, 0, { along: 140 }), car(3, 33, 0, { along: 133 })]);
  }
  assert.equal(check.result().stuck, 2);
  assert.equal(red.result().stuck, 0);
});

test("a car standing behind one that moves is not stuck, and one that has stood less than 120 s is not either", () => {
  const check = trafficCheck({ ...map, light: () => null });
  for (let t = 0; t <= 130; t += 0.5) {
    // car 2 inching along 6 m ahead of car 1 (its speed says it moves); car 3 alone, gone after 100 s
    const cars = [car(1, 0, 0), car(2, 6 + t * 0.01, 0, { speed: 0.5 })];
    if (t < 100) cars.push(car(3, -40, 0));
    check.look(t, cars);
  }
  assert.equal(check.result().stuck, 0);
});
