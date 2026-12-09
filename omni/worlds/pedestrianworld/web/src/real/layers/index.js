// the real Midtown's layers in drawing order, each with the stage that adds it. Ids start with "real-" so
// ?off= switches the OSM layers one by one.
import { realGroundLayer } from "./ground.js";
import { realRoadsLayer } from "./roads.js";
import { realWalkLayer } from "./walk.js";
import { realBuildingsLayer } from "./buildings.js";
import { realDoorsLayer } from "./doors.js";
import { realThingsLayer } from "./things.js";
import { realPeopleLayer } from "./people.js";
import { realWalkerLayer } from "./walker.js";
import { realCarsLayer } from "./cars.js";
import { realPaintLayer, realBusLanesLayer, realBikeLanesLayer } from "./paint.js";
import { realWalkViewLayer } from "./walkview.js";
import { realFacadesLayer } from "../facade.js";
import { realRoadnetLayer } from "./roadnet.js";
import { realSignalsLayer } from "../signals.js";
import { realViaductLayer } from "./viaduct.js";
import { realNetworkViewLayer } from "./netview.js";
import { realTrafficLayer } from "./traffic.js";
import { realCrowdLayer } from "./crowd.js";
import { realSignsLayer } from "./signs.js";
import { realAdsLayer } from "./ads.js";
import { realActorsLayer } from "./actors.js";

export { REAL_ROLES } from "../roles.js";

// `when` (): a layer drawn only when the build made its data (the lane paint, in the map2d release)
/** @type {{ stage: number, layer: any, when?: (index: any) => boolean }[]} */
export const REAL_LAYERS = [
  { stage: 1, layer: realGroundLayer },
  { stage: 2, layer: realRoadsLayer },
  { stage: 2, layer: realBusLanesLayer, when: index => !!index.layers.paint_bus },
  { stage: 2, layer: realBikeLanesLayer, when: index => !!index.layers.paint_bike },
  { stage: 2, layer: realPaintLayer, when: index => !!index.layers.paint_paint },
  { stage: 2, layer: realWalkLayer },
  { stage: 3, layer: realBuildingsLayer },
  // review: the facades, their own switch (?off=real-facades): off, the walls show their plain colour
  { stage: 3, layer: realFacadesLayer, when: index => !!index.layers.buildings?.facades },
  { stage: 3, layer: realDoorsLayer },
  // the road network, its signals and its viaducts, before the street things whose signal heads show them
  { stage: 2, layer: realRoadnetLayer, when: index => !!index.network },
  { stage: 2, layer: realSignalsLayer, when: index => !!index.network },
  { stage: 2, layer: realViaductLayer, when: index => !!index.network },
  { stage: 5, layer: realThingsLayer },
  // the road signs at every junction of named streets (street names, ONE WAY, no turns), from the road network
  { stage: 5, layer: realSignsLayer, when: index => !!index.network },
  // SPEECH-389: a task's ad boards (none until a task puts them up; ?off=real-ads)
  { stage: 5, layer: realAdsLayer },
  { stage: 4, layer: realPeopleLayer },
  { stage: 4, layer: realWalkerLayer },
  { stage: 6, layer: realCarsLayer },
  { stage: 6, layer: realTrafficLayer, when: index => !!index.network }, // the moving traffic
  { stage: 6, layer: realCrowdLayer, when: index => !!index.walknet }, // the moving crowd
  // N27 (ticket 08): a task's scripted street actors, an ambulance with its siren, a parked police car, buses with their
  // signs (none until a task puts them up; ?off=real-actors)
  { stage: 6, layer: realActorsLayer },
  { stage: 2, layer: realWalkViewLayer }, // off unless asked for (?on=real-walk-view, the layers panel)
  { stage: 2, layer: realNetworkViewLayer, when: index => !!index.network }, // off unless asked for
];
// layers that start switched off (?on=<id> switches one on; the layers panel reads this list too)
export const REAL_OFF_BY_DEFAULT = ["real-walk-view", "real-network-view"];
