// The OSM layers that play the walker, his walkable map, and the people he steps around.
// The page and sidecar read them from window.__world.roles.
/** @type {Readonly<{walker: string, nav: string, crowd: string}>} */
export const REAL_ROLES = Object.freeze({ walker: "real-walker", nav: "real-walk", crowd: "real-people" });
