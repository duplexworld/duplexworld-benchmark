//C11b, trial pacing 09 (a teammate pending the confirmation), Seam 2: the lane
// guidance a freeway exit's or fork's staged alerts carry (src/car/guide.js), on the hand-made gore of
// tests/seam2/pacing.test.mjs (its link and node helpers repeated here), with no page.
//
//cd web && node --test tests/seam2/guide.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { laneGuide, distanceWords } from "../../src/car/guide.js";

function link(index, from, to, pts, { lanes = 1, mph = 25, stop = 3, clear = 0, moves = [], exit = false, cls = "residential", name = `R${index}`, ...rest } = {}) {
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  const w = 3.2;
  return { index, name, road: name, len, exit, sIn: clear, sStop: len - clear - stop, sOut: len - clear,
    zIn: [len - clear - stop, len - clear], zOut: [clear, clear], cwIn: 0, cwOut: 0,
    lanes: Array.from({ length: lanes }, (_, i) => ({ lat: (lanes - 1) * w / 2 - i * w, width: w, use: "travel" })), moves, dirStart: [0, 0], dirEnd: [0, 0],
    two_way: false, cls, seqs: [index], from, to, pts, y: pts.map(() => 0), mph, speed: "test", ...rest };
}
const node = (id, x, z, groups = [], control = "yield") => ({ id, x, z, control, groups, zebras: [] });
// a freeway's gore at (0, 0): four lanes from the west, on east as `beyond` lanes, the ramp off to the right
function gore({ beyond = 4, mph = 50 } = {}) {
  const groups = [{ key: "F", rank: 3, mph, links: [0], dir: [1, 0], wave: null, role: "major" }];
  return { block: [0, 0], zebras: [], nodes: [node(0, 0, 0, groups), node(1, -1400, 0), node(2, 1500, 0), node(3, 300, 120)],
    links: [
      link(0, 1, 0, [[-1400, 0], [-4, 0]], { lanes: 4, mph, cls: "motorway", name: "FREEWAY", group: "F",
        turns: [["right", "straight"], ["straight"], ["straight"], ["straight"]], moves: [{ to: 1, type: "straight" }, { to: 2, type: "straight" }] }),
      link(1, 0, 2, [[4, 0], [1500, 0]], { lanes: beyond, mph, cls: "motorway", name: "FREEWAY" }),
      link(2, 0, 3, [[4, 3], [300, 120]], { lanes: 1, mph: 35, cls: "motorway_link", name: "" }),
    ] };
}
function edges(doc) {
  const roads = createRoadBlocks();
  roads.add("0", doc);
  const e = roads.window(["0"]).edges[0];
  return { e, ramp: e.moves.find(m => m.to.cls === "motorway_link").to, on: e.moves.find(m => m.to.cls === "motorway").to };
}

test("09: an exit's guidance: the lanes for the ramp, the car's lane, the lanes to cross, a sat-nav's line", () => {
  const { e, ramp } = edges(gore());
  const next = { type: "exit", text: "take the exit toward Bayshore Boulevard", street: "Bayshore Boulevard", inM: 1931, link: ramp.gid, from: e.gid };
  const g = laneGuide(next, e, { lane: 2, lanes: 4 });
  assert.equal(g.split, "exit"); assert.equal(g.side, "right"); assert.deepEqual(g.use, [0]);
  assert.equal(g.to_cross, 2, "from the third lane from the kerb to the kerb lane");
  assert.equal(g.say, "in 1.2 mi, take the exit toward Bayshore Boulevard; use the right lane, 2 lanes to cross");
  assert.equal(laneGuide(next, e, { lane: 0, lanes: 4 }).to_cross, 0);
  assert.match(laneGuide(next, e, { lane: 0, lanes: 4 }).say, /you are in a lane for it/);
  assert.equal(laneGuide(next, e, { lane: null }).to_cross, null, "in a junction: no lane to count from");
});

test("09: a fork that keeps to the freeway: every lane but the ramp's only one, crossed out of it", () => {
  const { e, on } = edges(gore({ beyond: 3 }));
  const next = { type: "keep_left", text: "keep left onto FREEWAY", street: "FREEWAY", inM: 300, link: on.gid, from: e.gid };
  const g = laneGuide(next, e, { lane: 0, lanes: 4 });
  assert.equal(g.split, "fork"); assert.equal(g.side, "left"); assert.deepEqual(g.use, [1, 2, 3]);
  assert.equal(g.to_cross, 1, "out of the lane only for the ramp");
  assert.equal(g.say, "in 1000 ft, keep left onto FREEWAY at the fork; use the left 3 lanes, 1 lane to cross");
  assert.equal(laneGuide(next, e, { lane: 3, lanes: 4 }).to_cross, 0);
});

test("09: no guidance for a city turn, a split off a motorway, or a step that does not leave this link", () => {
  const { e, ramp } = edges(gore());
  assert.equal(laneGuide({ type: "right", inM: 100, link: ramp.gid, from: e.gid }, e, { lane: 0 }), null);
  assert.equal(laneGuide({ type: "exit", inM: 100, link: -5, from: e.gid }, e, { lane: 0 }), null);
  assert.equal(laneGuide({ type: "exit", inM: 100, link: ramp.gid, from: e.gid }, { ...e, cls: "primary" }, { lane: 0 }), null);
  assert.equal(distanceWords(3219), "in 2.0 mi"); assert.equal(distanceWords(500), "in 0.3 mi"); assert.equal(distanceWords(100), "in 350 ft");
});
