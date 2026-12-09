// Copied from NYC World, commit 192c034, web/walkmap/map-style.json (its light colours, the approved
//Google-style walk map of); changes: the values copied here (never read from NYC World at run time), named
// as src/car/basemap.js draws its layers (land, pavement, building, street and its edge, park, water, label), and three
// additions NYC World has no need of: the freeways and their ramps (a pale amber), a night set for the screen's dark
// theme (our own, the same layers darkened), and the thin road edge (edgeM, metres added to a road's width).
// Used by the car's screen under ?upgrade=screen (src/car/screen/modern.js).
export const SCREEN_MAP = Object.freeze({
  day: Object.freeze({
    land: "#f5f3ef", pavement: "#efece6", surface: "#ffffff", street: "#ffffff", streetEdge: "#dcd9d2",
    building: "#e9e6e0", buildingEdge: "#d8d3cb", park: "#cfe8c7", water: "#a9d3f2", water2: "#a9d3f2",
    freeway: "#fde7a6", freewayEdge: "#e9c66e", ramp: "#fdf0c8", rail: "#c9c5bd",
    label: "#5f6368", halo: "#ffffff", route: "#4285f4", routeEdge: "#1967d2", option: "#80868b",
    puck: "#4285f4", pin: "#ea4335", pinEdge: "#b3261e", pinHole: "#7c1a14", edgeM: 1.2,
  }),
  night: Object.freeze({
    land: "#1d2125", pavement: "#22272c", surface: "#353b42", street: "#353b42", streetEdge: "#2a2f35",
    building: "#2a2e33", buildingEdge: "#32373d", park: "#1f3326", water: "#17304a", water2: "#17304a",
    freeway: "#6b5a2c", freewayEdge: "#4f4220", ramp: "#584b28", rail: "#4a5059",
    label: "#a8adb3", halo: "#1d2125", route: "#669df6", routeEdge: "#1a56c4", option: "#7d838a",
    puck: "#669df6", pin: "#ee675c", pinEdge: "#b3261e", pinHole: "#5c140f", edgeM: 1.2,
  }),
});
