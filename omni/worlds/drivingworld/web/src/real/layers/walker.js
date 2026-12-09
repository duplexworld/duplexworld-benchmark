// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/real/layers/walker.js; adapted for California (below).
// C04 stage 4, the walker layer: NYC World's walker (web/src/walker/caller.js makeCallerLayer, the restyled CC0
// VRoid avatar with his Quaternius moves) on the downtowns' walk networks (layers/walk.js): from the keyboard in
// Follow and First person, by a click on the ground, and through test mode. Copied from NYC World, commit 9030633,
// web/src/real/layers/walker.js, and adapted: he starts in downtown San Francisco on the pavement nearest Market
// Street and 4th Street (the index's spot), or where ?at=x,z[,heading] puts him (in any of the three downtowns); no
// task doors. A real block (a closure the walk layer puts up) always stops him, as in NYC World.
import { makeCallerLayer } from "../../walker/caller.js";
import { loadIndex, url } from "../data.js";
import { CA_ROLES } from "../roles.js";

const layersRef = { current: null };

async function home({ layers }) {
  layersRef.current = layers;
  const index = await loadIndex();
  const walk = layers.get(CA_ROLES.nav)?.actions;
  const q = new URLSearchParams(location.search).get("at");
  let x, z, heading;
  if (q) [x, z, heading] = q.split(",").map(Number);
  else {
    const s = index.spots.find(s => s.id === "market-4th");
    [x, z] = s.xz;
    heading = s.heading ?? 0;
  }
  // the nearest pavement with room for him (a crossing's middle is out in the road)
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

export const walkerLayer = makeCallerLayer({
  id: CA_ROLES.walker,
  needs: [CA_ROLES.nav],
  label: "walker",
  nav: CA_ROLES.nav,
  crowd: CA_ROLES.crowd,
  urls: { vrm: url("models/people/caller.vrm"), moves: url("models/people/caller-moves.glb") },
  home,
  solids: () => [],
  onGround: true,
  // a real block always stops him: the straight way from where he stands to where he is sent crosses a closure
  refuseRoute(from, to) {
    return !!layersRef.current?.get(CA_ROLES.nav)?.actions?.crossesClosure?.(from, to);
  },
});
