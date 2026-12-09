// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/src/core/replayable.js; unchanged.
// Replayable runs (NYC World): with ?test=1 the address bar can make the page repeat itself exactly.
//
//?seed=<n> Math.random becomes a seeded generator (mulberry32), so the crowd, the walker's idle moves and
//every other random choice come out the same on every load with the same seed
//?clock=manual the world moves only when test mode's advance moves it: the drawing loop keeps drawing, but
//no layer updates on real time, and world time starts at 0 (src/core/stage.js reads it)
//
// Together they make a walk replayable from its moves alone: the same seed, the same moves and the same city
// version draw the same pictures. Imported first by src/main.js, so the generator is in place before any layer.
const q = new URLSearchParams(location.search);
const test = q.has("test");

export const SEED = test && /^\d+$/.test(q.get("seed") || "") ? Number(q.get("seed")) >>> 0 : null;
export const MANUAL_CLOCK = test && q.get("clock") === "manual";
//(California World, the lag voids: with ?draw=pictures the drawing loop draws no frame at all; only test
//mode's picture draws, when the sidecar asks for one. A page the sidecar drives on the manual clock showed nobody
//its frames, yet drew the whole city 30 times a second, each frame with its mirror and shadow passes at twice the
//page's pixels; three such pages held the GPU at 100 percent and the world fell 5 s behind the call)
export const DRAW_ON_PICTURE = test && q.get("draw") === "pictures";

if (SEED !== null) {
  let a = SEED || 1;
  Math.random = () => { // mulberry32
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
