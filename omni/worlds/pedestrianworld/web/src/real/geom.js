// review, the real Midtown's one point-to-segment helper (plan metres, [x, z] pairs): how far point p is from
// segment a b, a segment of no length taken as its end a. The page tests keep their own copy (real-helpers.js).
export function segDist(p, a, b) {
  const dx = b[0] - a[0], dz = b[1] - a[1], L2 = dx * dx + dz * dz || 1e-9;
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2));
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dz);
}
