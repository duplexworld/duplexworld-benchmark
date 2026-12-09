// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/roles.js; unchanged.
// The layers that play the parts a walk needs: the walker, his walkable map and the people he steps round. Today's
// city uses these; the real Midtown names its own (src/real/layers/index.js REAL_ROLES). One constant, read by test
// mode (window.__world.roles), the cameras, the camera switch, the walker (makeCallerLayer) and the sidecar.
/** @typedef {{ walker: string, nav: string, crowd: string }} Roles */
/** @type {Readonly<Roles>} */
export const DEFAULT_ROLES = Object.freeze({ walker: "caller", nav: "nav", crowd: "life" });
