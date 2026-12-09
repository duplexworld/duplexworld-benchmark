//the look upgrades of (the real car, the dashcam behind the mirror, realistic people and
// vehicles, the car's screen), each its own switch, all off unless the address asks for them, so a drive or a replay
// without ?upgrade= draws exactly what it drew before.
//
//?upgrade=dashcam,people the two named ones on
//?upgrade=all every one on
//
// The names (each owned by one module; the comparison page is worlds/trial-board/cali-look/):
//dashcam the dashcam where a real one sits, behind the rear-view mirror inside the glass, no mirror pictures
//car the driver's own car outside and its cabin drawn like a real car
//people the realistic people (NYC World's MakeHuman crowd)
//vehicles the other vehicles, moving and parked, as real-looking models
//screen the car's big screen restyled like a real car's (and its map in NYC World's walk map style)
//sharp pictures drawn at twice the size and scaled down (smooth edges), as NYC World's ?ss=2
//(second round)
//city the buildings' faces: windows, storefronts, materials instead of blank walls
//trees street trees sized and shaped like San Francisco's, and trees and street furniture kept off the roadway
//shadows the sun's shadows near the camera (buildings, trees, vehicles, people on the ground)
export const UPGRADES = ["dashcam", "car", "people", "vehicles", "screen", "sharp", "city", "trees", "shadows"];

/** @param {string} [search] */
export function readUpgrades(search = (typeof location === "undefined" ? "" : location.search)) {
  const raw = (new URLSearchParams(search).get("upgrade") || "").split(",").map(s => s.trim()).filter(Boolean);
  return new Set(raw.includes("all") ? UPGRADES : raw.filter(n => UPGRADES.includes(n)));
}

const ON = readUpgrades();
/** @param {string} name one of UPGRADES */
export const upgraded = name => ON.has(name);
export const upgradesOn = () => [...ON];
