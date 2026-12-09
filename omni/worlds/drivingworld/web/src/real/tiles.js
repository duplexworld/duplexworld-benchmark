// C04, tiles loaded and dropped by the camera's distance, like a web map in 3D ( "tiles").
//
//const s = createStreamer({ list, path, reach, height, maxLoads });
//s.update(camera) every frame: start loading the nearest wanted tiles (at most maxLoads at once), drop the
//ones that fell well out of reach (15 percent past it, so a tile on the edge does not flicker)
//s.on(fn) fn({ type: "load" | "drop", tile }) for each tile loaded or dropped
//s.loaded the loaded tiles, s.settled resolves once every wanted tile is in, s.stats
//
// A tile's distance is across the ground from the camera to its box, combined with the camera's height over the
// ground (so from high above nothing near loads); `reach(camera)` may change with the view.
import { fetchTile, boxDistance } from "./data.js";

export function createStreamer({ list, path, reach, height = (_x, _z) => 0, maxLoads = 6, name = "tiles" }) {
  const state = new Map(); // key -> { entry, status: "loading" | "loaded", tile?, abort? }
  const listeners = new Set();
  const totals = { loads: 0, drops: 0, failed: 0, bytes: 0 };
  let wanted = 0, waiting = [];
  const keyOf = e => e.t.join("_");
  const dist = (e, cam, over) => Math.hypot(boxDistance(e.box, cam.position.x, cam.position.z), over);
  let last = null;
  function update(camera) {
    const over = Math.max(0, camera.position.y - height(camera.position.x, camera.position.z));
    const r = reach(camera);
    const p = camera.position;
    const moved = !last || Math.hypot(p.x - last[0], p.z - last[1], p.y - last[2]) > 4 || r !== last[3];
    if (!moved && !waiting.length) return;
    last = [p.x, p.z, p.y, r];
    const want = [];
    for (const e of list) {
      if (e.failed) continue;
      const d = dist(e, camera, over);
      const k = keyOf(e), s = state.get(k);
      if (d < r) { if (!s) want.push([d, e]); }
      else if (s && d > r * 1.15 + 50) drop(k);
    }
    want.sort((a, b) => a[0] - b[0]);
    wanted = want.length;
    let loading = 0;
    for (const s of state.values()) if (s.status === "loading") loading++;
    for (const [, e] of want) {
      if (loading >= maxLoads) break;
      load(e);
      loading++;
    }
    if (!want.length && loading === 0) { const w = waiting; waiting = []; for (const fn of w) fn(); }
  }
  function load(e) {
    const k = keyOf(e), ctl = new AbortController();
    const s = { entry: e, status: "loading", abort: ctl };
    state.set(k, s);
    fetchTile(path(e), ctl.signal).then(tile => {
      if (state.get(k) !== s) return;
      s.status = "loaded"; s.tile = tile;
      totals.loads++; totals.bytes += tile.buf.byteLength;
      for (const fn of listeners) fn({ type: "load", tile, entry: e });
      last = null; // look again at once: more may be wanted
    }).catch(err => {
      if (ctl.signal.aborted) return;
      console.warn(`${name}: ${path(e)} failed`, err);
      totals.failed++;
      state.delete(k);
      e.failed = true;
    });
  }
  function drop(k) {
    const s = state.get(k);
    if (!s) return;
    state.delete(k);
    if (s.status === "loading") { s.abort.abort(); return; }
    totals.drops++;
    for (const fn of listeners) fn({ type: "drop", tile: s.tile, entry: s.entry });
  }
  return {
    update,
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    loaded: () => [...state.values()].filter(s => s.status === "loaded").map(s => s.tile),
    isLoaded: key => state.get(key)?.status === "loaded",
    settled: () => new Promise(res => { waiting.push(res); last = null; }),
    stats: () => {
      let loaded = 0, loading = 0;
      for (const s of state.values()) s.status === "loaded" ? loaded++ : loading++;
      return { tiles: list.length, loaded, loading, wanted, ...totals };
    },
    dropAll() { for (const k of [...state.keys()]) drop(k); },
  };
}
