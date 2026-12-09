// C04, the Bay Area in 3D: the page's entry. Replayable runs first (a seeded Math.random, a manual clock), as NYC
// World's web/src/main.js does (commit 9030633), then the city (src/real/main.js).
import "./core/replayable.js";
import "./style.css";
await import("./real/main.js");
