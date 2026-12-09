// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/layers/ground.js; adapted for California (below).
// C04 stage 1, the ground layer: the detail tiles near the camera (512 m in the cities, a whole 2048 m block over the
// bay and the hills), loaded and dropped by distance (src/real/tiles.js), each with its ground (USGS 3DEP every 8 m,
// or 16 m in a whole block, a little sunk under everything; the water; the parks) and its heightfield. Takes NYC
// World's real-ground layer (web/src/real/layers/ground.js, commit 9030633) and makes it stream.
//
// The other detail layers (roads, lanes, buildings) take their sections from the same tile files: they subscribe
// (actions.subscribe) and are handed each tile as it loads and drops.
//
// Actions: height(x, z) the ground's height above NAVD88 at a point (the loaded tile's heightfield, else the far
//view's coarser one, else 0), detail(x, z) the loaded tile's height only (null while none is in), tiles the loaded
//tiles' keys, shown the keys of the tiles drawn now, settle a promise once every wanted tile is in,
//subscribe(fn) (fn(event) for each tile loaded or dropped, and for every tile already in), reach metres.
//report: tiles (in the index), loaded, loading, loads, drops, shown, triangles (drawn now).
import * as THREE from "three";
import { loadIndex, sectionMesh, heightfield, flatMaterial, boxDistance } from "../data.js";
import { createStreamer } from "../tiles.js";

export const DETAIL_REACH = 1800; // metres, across the ground and up: past it the far view stands in

export const groundLayer = {
  id: "ground",
  needs: [],
  label: "ground",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const group = new THREE.Group();
    group.name = "ground";
    stage.scene.add(group);
    const material = flatMaterial();
    const fields = new Map(); // tile key -> heightfield
    const meshes = new Map(); // tile key -> mesh
    const subs = new Set();
    const level8 = index.grid.detail, level6 = index.grid.block;
    const coarse = (x, z) => layers.get("far")?.actions?.height?.(x, z);
    //(dr-h16's boards: the loaded tile's height at a point, or null while no tile there is in, where
    //height stands in the far view's coarse ground or 0; a board put up then stood at 0, under Oakland's streets)
    function detail(x, z) {
      for (const [lvl, size] of [[8, level8], [6, level6]]) {
        const k = `${lvl}_${Math.floor((x - index.grid.x0) / size)}_${Math.floor((z - index.grid.z0) / size)}`;
        const f = fields.get(k);
        if (f) return f.at(x, z);
      }
      return null;
    }
    function height(x, z) {
      const d = detail(x, z);
      if (d !== null) return d;
      const c = coarse(x, z);
      return Number.isFinite(c) ? c : 0;
    }
    const streamer = createStreamer({
      list: index.tiles, path: e => `tiles/${e.t[0]}/${e.t[1]}_${e.t[2]}.bin`, name: "ground",
      reach: () => DETAIL_REACH, height, maxLoads: 8,
    });
    streamer.on(ev => {
      const key = ev.entry.t.join("_");
      if (ev.type === "load") {
        fields.set(key, heightfield(ev.tile));
        const m = sectionMesh(ev.tile, "ground", material);
        if (m) { group.add(m); meshes.set(key, m); }
      } else {
        fields.delete(key);
        const m = meshes.get(key);
        if (m) { group.remove(m); m.geometry.dispose(); meshes.delete(key); }
      }
      for (const fn of subs) fn(ev);
    });
    return {
      actions: {
        height: (x, z) => height(+x, +z),
        detail: (x, z) => detail(+x, +z),
        tiles: () => [...fields.keys()],
        shown: () => [...meshes.keys()],
        settle: () => streamer.settled(),
        reach: () => DETAIL_REACH,
        subscribe(fn) {
          subs.add(fn);
          for (const tile of streamer.loaded()) fn({ type: "load", tile, entry: { t: tile.header.tile, box: tile.header.box } });
          return () => subs.delete(fn);
        },
        stats: () => streamer.stats(),
      },
      report: () => {
        let tris = 0;
        for (const m of meshes.values()) tris += m.userData.triangles;
        return { ...streamer.stats(), shown: meshes.size, triangles: tris, elevation: index.elevation.source };
      },
      update() {
        streamer.update(stage.camera);
        // (C10: in the car's views only the neighbourhood's ground is drawn; the tiles stay loaded)
        const r = stage.state.drawRadius;
        for (const m of meshes.values()) m.visible = r == null || boxDistance(m.userData.box, stage.camera.position.x, stage.camera.position.z) < r;
      },
      dispose() {
        streamer.dropAll();
        for (const m of meshes.values()) m.geometry.dispose();
        stage.scene.remove(group);
        material.dispose();
        subs.clear();
      },
    };
  },
};
