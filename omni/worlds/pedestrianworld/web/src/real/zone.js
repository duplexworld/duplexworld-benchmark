//The motion zone: on a fenced map the walker and the crowd move only inside one polygon (the
// built index's `motion_zone`, or `walkable`); the ring of streets outside it is scenery, with nobody in it. No zone
// in the index (the old map): nothing changes.
//
//const zone = zoneOf(index); // null, or { ring: [[x, z],...], contains(x, z), rows(z0, cell, n) }
//
// Accepted shapes: [[x, z], ...]; { xz (the build, src/city3d/zones.py) | polygon | ring | points: [[x, z], ...] }; GeoJSON-like { coordinates: [[[x, z], ...]] }.

/** @param {any} v */
function ringOf(v) {
  if (!v) return null;
  if (Array.isArray(v) && v.length >= 3 && Array.isArray(v[0]) && typeof v[0][0] === "number") return v;
  if (Array.isArray(v) && Array.isArray(v[0]) && Array.isArray(v[0][0])) return ringOf(v[0]);
  if (typeof v === "object") return ringOf(v.xz || v.polygon || v.ring || v.points || v.coordinates || v.zone || null);
  return null;
}

/** @param {any} index the built city index */
export function zoneOf(index) {
  const ring = ringOf(index?.motion_zone) || ringOf(index?.walkable);
  if (!ring) return null;
  const pts = ring.map(p => [+p[0], +p[1]]);
  const contains = (x, z) => {
    let c = false;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const [xi, zi] = pts[i], [xj, zj] = pts[j];
      if ((zi > z) !== (zj > z) && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) c = !c;
    }
    return c;
  };
  // where a row of cells (at height z) is inside: [x from, x to] pairs, sorted
  const span = z => {
    const xs = [];
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const [xi, zi] = pts[i], [xj, zj] = pts[j];
      if ((zi > z) !== (zj > z)) xs.push(xi + ((z - zi) * (xj - xi)) / (zj - zi));
    }
    return xs.sort((a, b) => a - b);
  };
  return { ring: pts, contains, span };
}
