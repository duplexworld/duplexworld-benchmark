// Generic road-edge geometry used by the OSM traffic simulation.
export const CROSS_GAP = 0.8;
export const CROSS_LEN = 4.0;
export const STOP_BACK = 1.2;

export function edgePointInto(out, edge, distance, lateral) {
  out[0] = edge.ax + edge.dx * distance - edge.dz * lateral;
  out[1] = edge.az + edge.dz * distance + edge.dx * lateral;
  return out;
}
