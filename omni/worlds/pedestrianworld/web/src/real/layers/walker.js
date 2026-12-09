// stage 4, the real-walker layer: today's walker (src/layers/caller.js, the restyled CC0 VRoid avatar with his
// moves) made for the real map: he walks the real walk network (real-walk) at REAL_PACE (100 m a minute,
// 1.67 m/s from the keyboard, by a click
// on the ground, through test mode and through the sidecar (web/tools/sidecar.mjs, test mode's roles name him), and
// his feet follow the real ground. He steps round people (real-people's bodies) and street things (stamped on the
// network, so routes go round them) and slides along whatever he meets. Only a real block stops him, always: when
// the straight way from where he stands to where he is sent crosses a closure, he is not sent (goTo returns null),
// however short the way round, so the sidecar walks him straight up to the block, where he stops; in a call he then
// asks the assistant. Told a way whose straight line crosses no closure, he walks it, however it winds.
//
//He starts at the index's start , else the first task's start (the frozen map's geo_a_base_i1,
// Madison Avenue and E 44th Street), on the nearest pavement with room for him, facing the way it says, or where
// ?at=x,z[,heading] puts him.
import { makeCallerLayer } from "../../layers/caller.js";
import { loadIndex, url } from "../data.js";
import { REAL_ROLES } from "../roles.js";
import { WALK_FACTOR } from "../../core/settings.js";

// the Manhattan grid's directions as compass headings: uptown is the grid's turn east of true north (index.grid_deg,
// from config/world.yaml city3d.grid_deg)
export const gridHeadings = grid => ({ north: grid, east: grid + 90, south: grid + 180, west: grid + 270 });

export const REAL_PACE = 100 / 60;  // m/s: the walker's pace on the real Midtown (src/nav/routes.py PACE)

// the layer registry, kept when he is built, for refuseRoute
const layersRef = { current: null };

async function home({ layers }) {
  layersRef.current = layers;
  const index = await loadIndex();
  const walk = layers.get(REAL_ROLES.nav)?.actions;
  const q = new URLSearchParams(location.search).get("at");
  let x, z, heading;
  if (q) {
    [x, z, heading] = q.split(",").map(Number);
  } else {
    //the index's own start (the map has no tasks), else the first task's start, else a task, else
    // the middle of the map
    const tasks = index.tasks || [];
    const t = index.start || tasks.find(t => t.task === "geo_a_base_i1" && t.role === "start") || tasks[0] || null;
    const b = index.area?.bounds;
    [x, z] = t?.at || (b ? [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2] : [0, 0]);
    heading = (t && gridHeadings(index.grid_deg)[t.facing]) ?? 0;
  }
  // the nearest pavement with room for him (a task's corner is the middle of its crossing, out in the road)
  let spot = null, best = Infinity;
  for (let dz = -25; dz <= 25; dz += 0.5) {
    for (let dx = -25; dx <= 25; dx += 0.5) {
      const d = Math.hypot(dx, dz);
      if (d >= best || !walk || walk.kind(x + dx, z + dz) !== "pavement" || !walk.free(x + dx, z + dz, 0.35)) continue;
      best = d; spot = { x: x + dx, z: z + dz };
    }
  }
  spot = spot || walk?.nearestWalkable?.(x, z, 0.3, 40) || { x, z };
  return { id: null, x: spot.x, z: spot.z, yaw: (Number.isFinite(heading) ? heading : 0) * Math.PI / 180 };
}

export const realWalkerLayer = makeCallerLayer({
  id: REAL_ROLES.walker,
  needs: [REAL_ROLES.nav],
  label: "walker",
  nav: REAL_ROLES.nav,
  crowd: REAL_ROLES.crowd,
  urls: { vrm: url("models/people/caller.vrm"), moves: url("models/people/caller-moves.glb") },
  home,
  solids: () => [],
  onGround: true,
  pace: REAL_PACE * WALK_FACTOR,   // config/world.yaml settings walk_speed_factor
  // a real block always stops him: the straight way from where he stands to where he is sent crosses a closure
  refuseRoute(from, to) {
    return !!layersRef.current?.get(REAL_ROLES.nav)?.actions?.crossesClosure?.(from, to);
  },
});
