//Seam 2, the task boards' height (web/src/real/layers/boards.js), headless.
//(the paid calls of dr-h16 and dr-e15: their boards went up at the first request while the car still stood
//at its start, no ground tile at the board was in yet, the ground's height stood in 0 there, and the boards stood at
//0 for the whole drive, 6 to 11 m under Oakland's streets and 4 m under Treasure Island's, never in the dashcam's
//picture.) A board now stands where the tile (or the far view) puts it, as before, and only where neither is in yet,
//at the ground under the nearest road drawn on the ground, never at a deck over it.
//
// The layer is built with stand-ins for the page (a canvas with no drawing, the ground and road network layers'
// actions), on made-up roads, then on the real network and the real ground tiles of the built page where it is here.
//
//cd web && node --test tests/seam2/boards.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createRoadBlocks } from "../../src/real/roadnet.js";
import { boardsLayer } from "../../src/real/layers/boards.js";

// (the face's canvas: nothing is drawn headless; only its sizes and a 2D context that takes every call)
globalThis.document ??= /** @type {any} */ ({
  createElement: () => ({ width: 0, height: 0,
    getContext: () => new Proxy({}, { get: (_, k) => (k === "measureText" ? () => ({ width: 1 }) : () => {}), set: () => true }) }),
});

// a link as the network's edge: points [[x, z, level, lift]], lift null where the link is drawn at its own level (a deck)
function edge(id, pts) {
  const cum = [0];
  for (let k = 1; k < pts.length; k++) cum.push(cum[k - 1] + Math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1]));
  return { id, px: pts.map(p => p[0]), pz: pts.map(p => p[1]), cum, y: pts.map(p => p[2]),
    dy: pts.map(p => (p[3] === null ? NaN : p[3])) };
}

// the layer over a network and a ground: tile(x, z) the loaded tile's height or null, far(x, z) the far view's or null
async function layerOver(net, ground) {
  const fns = { tile: ground.tile || (() => null), far: ground.far || (() => null) };
  const subs = new Set();
  const groundLayer = { actions: {
    height: (x, z) => fns.tile(x, z) ?? fns.far(x, z) ?? 0,   // (as ground.js: the tile, else the far view, else 0)
    detail: (x, z) => fns.tile(x, z),
    subscribe: fn => { subs.add(fn); return () => subs.delete(fn); },
  } };
  const layers = {
    get: id => (id === "ground" ? groundLayer : id === "roadnet" ? { actions: { net: () => net } } : id === "far" ? { actions: { height: fns.far } } : null),
    isOn: id => id === "roadnet",
  };
  const stage = { scene: { add() {}, remove() {} }, camera: { position: { y: 50 } } };
  const L = await boardsLayer.build({ stage, layers });
  const y = id => L.actions.list().find(r => r.id === id).y;
  const tileIn = fn => { fns.tile = fn; for (const s of subs) s({ type: "load" }); L.update(); };
  return { L, y, tileIn, fns };
}
const board = (id, x, z, facing) => ({ id, x, z, facing, text: "TEST. Board" });

// an Oakland street running north (traffic heading 0, toward -z) at level 6.6 drawn on the ground, the board on its
// right pavement facing the traffic (facing 180, looking south at the cars coming up)
const street = edge("street", [[10, 100, 6.6, 0], [10, -100, 6.6, 0]]);

test("a board put up before its ground tile is in stands at the street, not at 0 (dr-h16, dr-e15)", async () => {
  const { L, y } = await layerOver({ edges: [street] }, {});
  L.actions.place([board("placed", 16, 0, 180)]);
  L.actions.add([board("during", 16, 1, 180)]);
  assert.equal(y("during"), 6.6);
  assert.equal(y("placed"), 6.6);
});

test("where the tile is in, a board stands on it exactly as before, whatever the road's level", async () => {
  const { L, y } = await layerOver({ edges: [street] }, { tile: () => 5.9, far: () => 6.3 });
  L.actions.add([board("b", 16, 0, 180)]);
  assert.equal(y("b"), 5.9);
});

test("where only the far view is in, a board stands on its coarse ground as before", async () => {
  const { L, y } = await layerOver({ edges: [street] }, { far: () => 6.3 });
  L.actions.add([board("b", 16, 0, 180)]);
  assert.equal(y("b"), 6.3);
});

test("a board on a street under a freeway deck stays at the street with no tile in, the deck nearer it", async () => {
  // the deck crosses over the street 3 m from the board (east-west, so its traffic does not come up to the board's face),
  // and another deck runs beside the street 12 m off, its traffic coming the same way but farther than the street
  const over = edge("over", [[-100, 3, 14, null], [100, 3, 14, null]]);
  const beside = edge("beside", [[28, 100, 15, null], [28, -100, 15, null]]);
  const { L, y } = await layerOver({ edges: [over, beside, street] }, {});
  L.actions.add([board("b", 16, 0, 180)]);
  assert.equal(y("b"), 6.6);
  const tiled = await layerOver({ edges: [over, beside, street] }, { tile: () => 6.4 });
  tiled.L.actions.add([board("b", 16, 0, 180)]);
  assert.equal(tiled.y("b"), 6.4);
});

test("a board by a deck whose traffic comes up to its face stands on the deck, tile in or not (signs2)", async () => {
  const deck = edge("deck", [[10, 100, 21, null], [10, -100, 21, null]]);
  for (const ground of [{}, { tile: () => 6 }, { far: () => 6 }]) {
    const { L, y } = await layerOver({ edges: [deck] }, ground);
    L.actions.add([board("b", 16, 0, 180)]);
    assert.equal(y("b"), 21);
  }
});

test("a placed board stands on its tile once it comes in; one put up during a drive keeps its height (replays)", async () => {
  const { L, y, tileIn } = await layerOver({ edges: [street] }, {});
  L.actions.place([board("placed", 16, 0, 180)]);
  L.actions.add([board("during", 16, 1, 180)]);
  L.update();
  assert.equal(y("placed"), 6.6);
  tileIn(() => 6.2);
  assert.equal(y("placed"), 6.2);
  assert.equal(y("during"), 6.6);
});

test("a road drawn lifted over the ground gives the ground under it, not its top", async () => {
  const lifted = edge("lifted", [[10, 100, 9.5, 3], [10, -100, 9.5, 3]]);
  const { L, y } = await layerOver({ edges: [lifted] }, {});
  L.actions.add([board("b", 16, 0, 180)]);
  assert.equal(y("b"), 6.5);
});

// ---- the real network and ground tiles, where the built page is here --------------------------------------------------
const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "../../..");
const yaml = readFileSync(resolve(ROOT, "config/world.yaml"), "utf8");
const DATA = join(resolve(ROOT, process.env.CALIFORNIAWORLD_CITY3D_PAGE || yaml.match(/^\s*city3d_page:\s*(\S+)/m)[1]), "data");
const real = existsSync(join(DATA, "index.json")) && existsSync(join(DATA, "network"));

function realWorld() {
  const index = JSON.parse(readFileSync(join(DATA, "index.json"), "utf8")), g0 = index.grid, roads = createRoadBlocks(), tiles = new Map();
  const tileH = (x, z) => {
    const key = `8/${Math.floor((x - g0.x0) / g0.detail)}_${Math.floor((z - g0.z0) / g0.detail)}`;
    if (!tiles.has(key)) {
      const f = join(DATA, "tiles", `${key}.bin`);
      let field = null;
      if (existsSync(f)) {
        const b = readFileSync(f), n = b.readUInt32LE(0), e = JSON.parse(b.subarray(4, 4 + n).toString()).sections.heights;
        if (e) field = { ...e, cm: new Int16Array(b.buffer.slice(b.byteOffset + 4 + n + e.offset, b.byteOffset + 4 + n + e.offset + e.nx * e.nz * 2)) };
      }
      tiles.set(key, field);
    }
    const e = tiles.get(key);
    if (!e) return null;   // (as web/src/real/data.js heightfield's at)
    const u = Math.min(Math.max((x - e.x0) / e.cell, 0), e.nx - 1.000001), v = Math.min(Math.max((z - e.z0) / e.cell, 0), e.nz - 1.000001);
    const i = Math.floor(u), k = Math.floor(v), fu = u - i, fv = v - k, r = k * e.nx + i, cm = e.cm;
    return ((cm[r] * (1 - fu) + cm[r + 1] * fu) * (1 - fv) + (cm[r + e.nx] * (1 - fu) + cm[r + e.nx + 1] * fu) * fv) * e.scale;
  };
  const netAround = (x, z) => {
    const bx = Math.floor((x - g0.x0) / g0.block), bz = Math.floor((z - g0.z0) / g0.block), keys = [];
    for (let i = -1; i <= 1; i++) for (let k = -1; k <= 1; k++) {
      const key = `${bx + i}_${bz + k}`, f = join(DATA, "network", `${key}.json`);
      if (!existsSync(f)) continue;
      roads.add(key, JSON.parse(readFileSync(f, "utf8")));
      keys.push(key);
    }
    return roads.window(keys);
  };
  return { tileH, netAround };
}

// the scenarios' boards (config/scenarios/dr-e15.yaml, dr-h16.yaml, dr-e12.yaml, dr-m10.yaml, the airport's kerb)
const REAL = [
  { why: "dr-e15's ALCO PARKING on 13th Street, Oakland", b: board("alco_parking_mouth", 12779.4, -1384.8, 296.2), deck: false },
  { why: "dr-h16's Telegraph Plaza garage board, Oakland", b: board("telegraph_garage_target", 12500.0, -2503.0, 70.0), deck: false },
  { why: "dr-h16's FULL board, Oakland", b: board("garage_full_19", 12447.82, -2404.85, 270.0), deck: false },
  { why: "dr-e12's MARINA PLAZA, Treasure Island", b: board("marina_sign", 3384.8, -3112.5, 152.4), deck: false },
  { why: "dr-m10's RAMP 25 MPH on I-80's exit 2A ramp, San Francisco", b: board("ramp_25", 1209.55, 717.21, 33.1), deck: true },
  { why: "the airport kerb's door 4 under the departures deck", b: board("door_4", 1960.07, 19225.56, 180.0), deck: false },
];

test("the real boards: unchanged with their tile in; at their street (within 0.5 m), never 0 or a deck over it, without", { skip: !real && "no built page here" }, async () => {
  const { tileH, netAround } = realWorld();
  for (const c of REAL) {
    const net = netAround(c.b.x, c.b.z), tile = tileH(c.b.x, c.b.z);
    const tiled = await layerOver(net, { tile: tileH });
    tiled.L.actions.add([c.b]);
    const bare = await layerOver(net, {});
    bare.L.actions.add([c.b]);
    const yIn = tiled.y(c.b.id), yOut = bare.y(c.b.id);
    if (c.deck) {
      assert.ok(yIn > tile + 2, `${c.why}: on the ramp's deck (${yIn}), not the ground under it (${tile})`);
      assert.equal(yOut, yIn, `${c.why}: on the deck with no tile in too`);
    } else {
      assert.equal(yIn, +tile.toFixed(2), `${c.why}: on its tile as before`);
      assert.ok(Math.abs(yOut - tile) < 0.5, `${c.why}: ${yOut} with no tile in, the tile says ${tile.toFixed(2)}`);
    }
  }
});
