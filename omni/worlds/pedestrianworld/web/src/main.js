// Pedestrian world has one city: the OSM-derived Midtown build .
// Seed Math.random before any layer is evaluated so calls and replays remain deterministic.
import "./core/replayable.js";
await import("./real/main.js");
