// the real Midtown's four review spots, shared by the shot tools (city3d-shots.mjs, 's n13-shots.mjs).
// name, latitude, longitude (Wikipedia), then where the eye stands from that point (metres along the Manhattan grid:
// uptown, crosstown east) and which way it looks (degrees from uptown, clockwise)
export const SPOTS = [
  { name: "columbus-circle", label: "Columbus Circle", lat: 40.768056, lon: -73.981944, back: [-70, -10], look: 0 },
  { name: "times-square", label: "Times Square", lat: 40.758, lon: -73.9855, back: [40, 0], look: 180 },
  { name: "grand-central", label: "Grand Central", lat: 40.752726, lon: -73.977229, back: [-115, 0], look: 0 },
  { name: "union-square", label: "Union Square", lat: 40.7359, lon: -73.9906, back: [-60, 5], look: 0 },
];
