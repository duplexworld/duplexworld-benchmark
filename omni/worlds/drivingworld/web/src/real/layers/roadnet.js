// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/layers/roadnet.js; adapted for California (below).
// The roadnet layer: the Bay Area's road network (src/real/roadnet.js, from the build's network blocks), which the
// moving traffic drives, the signals time and the network view draws. It draws nothing itself. A closure on the walk
// network (walk's close) closes the links it crosses too, so cars stop before it and route round it.
//
// C06: the network is a region, so only a window of it is in play, like the tiles: the 2048 m blocks within WINDOW of
// the focus (the walker in Follow and First person, else the camera's target) make the window the traffic drives;
// the blocks within LOAD are fetched ahead of it and those past DROP let go. The window moves when the focus does,
// at a frame (never while a block it needs is still coming: it waits, and says so in `holds`), so the same focus path
//gives the same windows at the same moments: what a replay needs. settle resolves once every block wanted is in
// (and a task settles before each step, so no window ever waits).
//
//Actions: net the window's network, version (changes with each new window), focus the point the life is
//round, linkAt(x, z, r?) { link, lane, along, name,... } nearest a point, closed the closed links' ids,
//zebraAt(x, z, over?), zebrasAt(x, z, over?), settle.
//report: links, junctions, zebras, signalled, merges, exits, closed, blocks (loaded, in the window), holds, counts.
import { loadIndex, url, boxDistance } from "../data.js";
import { createRoadBlocks, setExtraMoves } from "../roadnet.js";
import { CA_ROLES } from "../roles.js";

const WINDOW = 1200; // metres from the focus to a block's box: the blocks the traffic drives
const LOAD = 1800;   // fetched ahead of the window
const DROP = 2600;   // let go past this

export const roadnetLayer = {
  id: "roadnet",
  needs: ["ground"],
  label: "road network",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const info = index.network;
    const g = index.grid;
    const blocks = info.blocks.map(b => ({ ...b, key: b.t.join("_"),
      box: [g.x0 + b.t[0] * g.block, g.z0 + b.t[1] * g.block, g.x0 + (b.t[0] + 1) * g.block, g.z0 + (b.t[1] + 1) * g.block] }));
    const byKey = new Map(blocks.map(b => [b.key, b]));
    const roads = createRoadBlocks();
    // (SAMPLE, off by default) the left-turns-across-oncoming sample: on ?leftturns=1 graft the extra moves the preview
    // ships (leftturns.json, grouped by approach link gid). The live page is never asked this, so it is unchanged.
    if (new URLSearchParams(location.search).get("leftturns") === "1") {
      try {
        const r = await fetch(url("leftturns.json"));
        if (r.ok) { const j = await r.json(); setExtraMoves(new Map((j.add || []).map(a => [a.from, a.tos]))); }
      } catch (e) { console.warn("leftturns sample not loaded:", e); }
    }
    const loading = new Map();
    const failed = new Set();
    let bytes = 0;
    function load(b) {
      if (roads.has(b.key)) return Promise.resolve();
      if (loading.has(b.key)) return loading.get(b.key);
      const p = fetch(url(`data/${info.dir}/${b.file}`)).then(r => {
        if (!r.ok) throw new Error(`${b.file}: ${r.status}`);
        bytes += b.bytes;
        return r.json();
      }).then(doc => { roads.add(b.key, doc); loading.delete(b.key); })
        .catch(e => { console.warn(`roadnet: ${b.file} failed`, e); loading.delete(b.key); failed.add(b.key); });
      loading.set(b.key, p);
      return p;
    }
    // the point the life is round: the walker in Follow and First person, else the camera's target
    const at = { x: 0, z: 0 };
    function focus() {
      // (C07: while someone drives the car, the life is round the car)
      const car = layers.get("car")?.actions?.focus?.();
      if (car) { at.x = car.x; at.z = car.z; return at; }
      const w = stage.cameras?.mode && stage.cameras.mode !== "overview" && stage.cameras.mode !== "fly" && layers.isOn(CA_ROLES.walker)
        ? layers.get(CA_ROLES.walker)?.actions?.subject?.()?.position : null;
      const f = w ?? stage.controls.target;
      at.x = f.x; at.z = f.z;
      return at;
    }
    const within = (f, r) => blocks.filter(b => !failed.has(b.key) && boxDistance(b.box, f.x, f.z) < r);
    let net = roads.window([]), version = 0, current = "", holds = 0, closed = [], closuresSeen = null;
    function closures(force = false) {
      const list = layers.get(CA_ROLES.nav)?.actions?.closures?.() || [];
      const key = JSON.stringify(list);
      if (!force && key === closuresSeen) return;
      closuresSeen = key;
      closed = net.close(list.map(c => c.strip));
    }
    // a new window when the focus has moved to other blocks, once they are all in
    function tick() {
      const f = focus();
      for (const b of within(f, LOAD)) load(b);
      const want = within(f, WINDOW).map(b => b.key).sort();
      const key = want.join(",");
      if (key !== current) {
        if (want.every(k => roads.has(k))) {
          net = roads.window(want);
          current = key;
          version++;
          closures(true);
        } else holds++;
      }
      // (never a block of the window in play, even while a new one waits: its links' cars ride on them)
      const inPlay = new Set(current ? current.split(",") : []);
      for (const k of roads.keys()) {
        const b = byKey.get(k);
        if (b && !want.includes(k) && !inPlay.has(k) && boxDistance(b.box, f.x, f.z) > DROP) roads.drop(k);
      }
    }
    // the first window, round where the page opens
    await Promise.all(within(focus(), LOAD).map(load));
    tick();
    holds = 0;
    return {
      actions: {
        net: () => net,
        version: () => version,
        focus: () => ({ ...focus() }),
        linkAt(x, z, r = 6) {
          const h = net.linkAt(+x, +z, +r);
          return h ? { link: h.edge.id, lane: h.lane, along: +h.s.toFixed(1), name: h.edge.name, use: h.edge.laneUse[h.lane],
            mph: h.edge.mph, speed: h.edge.speedSource, cls: h.edge.cls } : null;
        },
        closed: () => { closures(); return [...closed]; },
        zebraAt: (x, z, over = 0) => net.zebraAt(+x, +z, +over),
        zebrasAt: (x, z, over = 0) => net.zebrasAt(+x, +z, +over),
        // every block wanted round the focus fetched (the window itself moves only at a frame, so a replay's windows
        // change at the same moments whatever the fetches took)
        async settle() {
          await Promise.all(within(focus(), LOAD).map(load));
        },
        blocks: () => ({ loaded: roads.keys().sort(), window: current ? current.split(",") : [] }),
        slots: () => info.slots, // the region's zebra slots (the traffic's claims and the crowd's crossings are this long)
      },
      report: () => ({ links: net.edges.length, junctions: net.nodes.length, zebras: net.zebras.filter(Boolean).length,
        signalled: net.nodes.filter(n => n.control === "signal").length, merges: net.nodes.filter(n => n.control === "merge").length,
        exits: net.edges.filter(e => e.exit).length, closed: closed.length, blocks: roads.keys().length,
        window: current ? current.split(",").length : 0, holds, version, mb: +(bytes / 1e6).toFixed(1), counts: info.counts }),
      update() { tick(); closures(); },
      dispose() {},
    };
  },
};
