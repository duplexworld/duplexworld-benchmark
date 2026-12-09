// C04, the Bay Area's layers in drawing order, each with the stage that adds it; each has its own ?off= switch.
// C05 adds the bridges layer (with the roads, stage 2). C06 adds the moving life's layers (`when` the build made
// the road network): the road network's window, the signals' timing and the network view (off by default).
// As NYC World's web/src/real/layers/index.js (commit 9030633), with California's layers.
import * as THREE from "three";
import { groundLayer } from "./ground.js";
import { farLayer } from "./far.js";
import { detailLayer } from "./detail.js";
import { flatMaterial } from "../data.js";
import { walkLayer } from "./walk.js";
import { walkerLayer } from "./walker.js";
import { thingsLayer } from "./things.js";
import { peopleLayer } from "./people.js";
import { carsLayer } from "./cars.js";
import { bridgesLayer } from "./bridges.js";
import { roadnetLayer } from "./roadnet.js";
import { signalsLayer } from "../signals.js";
import { networkViewLayer } from "./netview.js";
import { trafficLayer } from "./traffic.js";
import { crowdLayer } from "./crowd.js";
import { carLayer } from "./car.js";
import { signsLayer } from "./signs.js";
import { freewaySignsLayer } from "./freeway_signs.js";
import { facadesLayer } from "./facades.js";
import { boardsLayer } from "./boards.js";
import { shopfrontsLayer } from "./shopfronts.js";
import { lotLayer } from "./lot.js";
import { fuelLayer } from "./fuel.js";
import { drivethruLayer } from "./drivethru.js";
import { chargersLayer } from "./chargers.js";
import { schoolLayer } from "./school.js";
//the look upgrade ?upgrade=city: the buildings with windows, storefronts and materials; city_facades.js
import { upgraded } from "../../core/upgrades.js";
import { cityBuildingsLayer } from "./city_facades.js";
//the look upgrade ?upgrade=shadows: the sun's shadows near the camera; shadows.js
import { shadowsLayer } from "./shadows.js";

export { CA_ROLES } from "../roles.js";

// roads and their decks are seen from below too (under a bridge, in a tunnel); the lane lines sit on the road
const roadsLayer = detailLayer({ id: "roads", label: "roads and bridges", section: "roads", reach: 1800, stage: 2,
  material: () => flatMaterial({ side: THREE.DoubleSide }) });
const lanesLayer = detailLayer({ id: "lanes", label: "lane lines", section: "lanes", reach: 700, stage: 2,
  material: () => flatMaterial({ side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -4 }) });
const buildingsLayer = upgraded("city")
  ? cityBuildingsLayer({ id: "buildings", label: "buildings", section: "buildings", reach: 1800 })
  : detailLayer({ id: "buildings", label: "buildings", section: "buildings", reach: 1800, stage: 3 });

//(streams: a layer that only streams tiles and draws, which test mode's settle may update on the manual clock
// without moving anything a replay depends on)
/** @type {{ stage: number, layer: any, when?: (index: any) => boolean, streams?: boolean }[]} */
export const CA_LAYERS = [
  { stage: 1, layer: groundLayer, streams: true },
  { stage: 1, layer: farLayer, streams: true },
  { stage: 2, layer: roadsLayer, streams: true },
  { stage: 2, layer: lanesLayer, streams: true },
  // C05: the real bridges' structures, on the decks the roads layer draws at their published heights
  { stage: 2, layer: bridgesLayer, streams: true },
  { stage: 2, layer: walkLayer, streams: true },
  { stage: 3, layer: buildingsLayer, streams: true },
  { stage: 4, layer: walkerLayer },
  { stage: 5, layer: thingsLayer, streams: true },
  { stage: 6, layer: peopleLayer, streams: true },
  { stage: 6, layer: carsLayer, streams: true },
  // C06: the road network, its signals (before the traffic that reads them), the network view
  { stage: 6, layer: roadnetLayer, when: index => !!index.network },
  { stage: 6, layer: signalsLayer, when: index => !!index.network },
  { stage: 6, layer: networkViewLayer, streams: true, when: index => !!index.network },
  { stage: 6, layer: trafficLayer, when: index => (index.moving?.n ?? 0) >= 2 },
  { stage: 6, layer: crowdLayer, when: index => !!index.walknet },
  // C07: the car, driven in the traffic (`when` the build made its navigation data, data/route/)
  { stage: 6, layer: carLayer, when: index => !!index.route },
  //the road signs (rolled out from the Kearny and Bush prototype): street name blades, ONE WAY and no
  // turn signs at every signed junction (`when` the build made data/signs/), off by default in the viewer
  // (?on=signs); a drive turns it on (src/runtime/run.py); signs.js
  { stage: 6, layer: signsLayer, streams: true, when: index => !!index.signs },
  //the freeway overhead guide signs (rolled out from the US-101 exit 408 sample of): exit
  // direction, advance and fork signs on US 101 through San Francisco, I-80 to the Bay Bridge and the MacArthur Maze
  // (`when` the build made data/freeway_signs.json, src/city3d/freeway_signs.py). On wherever the index has them: the
  // whole-map page always; a drive's chunk only when its task says freeway_signs: true (src/chunk/), so every other
  // drive and every replay is as before. freeway_signs.js
  { stage: 6, layer: freewaySignsLayer, streams: true, when: index => !!index.freeway_signs },
  //A SAMPLE (overnight item 4): building detail (windows, building numbers, estimated doors, real shop
  // names) for ONE block around Kearny Street and Bush Street, San Francisco. OFF BY DEFAULT: it draws nothing unless
  // the address asks for it (?on=facades). It is built and shown only from the separate preview copy
  // (experiments/world/city3d-buildings-preview/), which serves its own facades/8_3.json; the live page has no such
  // file, so the toggle is a no-op there. The facade technique is copied (not imported) from NYC World's
  // web/src/real/facade.js (commit 9030633) and credited in the file header. facades.js
  { stage: 6, layer: facadesLayer, streams: true },
  //the task boards (the errand tasks): notices a task puts up by the road (drive.boards, src/runtime/run.py),
  // after NYC World's real-ads layer; nothing is drawn until a task places one. boards.js
  { stage: 6, layer: boardsLayer },
  //the shop fronts (the pilot tasks): a door, a name board and a blade sign at each stop a task puts up
  // (drive.acts), copied from NYC World's doors layer; nothing is drawn until a task places one. shopfronts.js
  { stage: 6, layer: shopfrontsLayer },
  //the car park (the Park tasks): one surface lot a task puts down, its spaces, posts and parked cars;
  // nothing is drawn until a task places one. lot.js
  { stage: 6, layer: lotLayer },
  //the fuel stations (the Low on fuel tasks): a real station's forecourt, canopy, pumps and price pylon a task
  // puts down where OpenStreetMap has one; nothing is drawn until a task places one. fuel.js
  { stage: 6, layer: fuelLayer },
  //the drive-through (CA T4a to T4c): a lane by a street, its menu board, speaker, order screen and pick-up
  // window, drawn in code; nothing is drawn and the car is never held until a task places one. drivethru.js
  { stage: 6, layer: drivethruLayer },
  //the electric car chargers (CA T5): charger posts with a screen at a car park's bays a task puts down;
  // nothing is drawn until a task places one. chargers.js
  { stage: 6, layer: chargersLayer },
  //the school pick-up (CA T7): cones with grade signs and BUS ONLY lane paint a task puts down; nothing
  // is drawn until a task places it. school.js
  { stage: 6, layer: schoolLayer },
  //the sun's shadows near the camera (?upgrade=shadows): last, so it sees every other layer; not built
  // unless the address asks for it. shadows.js
  { stage: 1, layer: shadowsLayer, when: () => upgraded("shadows") },
];
// C06: layers that start switched off (?on=<id> switches one on; the layers panel reads this list too)
export const CA_OFF_BY_DEFAULT = ["network-view", "signs", "facades"];
