// C07, the car's screens drawn on 2D canvases; C10 : the cluster and the centre screen
// that were here are gone, replaced by the one big screen (src/car/bigscreen.js). What stays: the whole route as a
// picture for the review shots.
//
//paintRoute(canvas, graph, links, { car, dest, title })

// a route over the roads round it (the review shots: the whole route checked by eye on the map), north up
export function paintRoute(canvas, g, links, { car = null, dest = null, title = "" } = {}) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  let x0 = Infinity, z0 = Infinity, x1 = -Infinity, z1 = -Infinity;
  for (const i of links) for (let k = 0; k < 6; k += 2) { const x = g.pts[i * 6 + k], z = g.pts[i * 6 + k + 1]; x0 = Math.min(x0, x); x1 = Math.max(x1, x); z0 = Math.min(z0, z); z1 = Math.max(z1, z); }
  const pad = 150; x0 -= pad; z0 -= pad; x1 += pad; z1 += pad;
  const k = Math.min(W / (x1 - x0), H / (z1 - z0)), px = x => (x - x0) * k, pz = z => (z - z0) * k;
  ctx.fillStyle = "#f4efe4"; ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = "#c9c1b2"; ctx.lineWidth = 1;
  for (let i = 0; i < g.n; i++) {
    const p = i * 6;
    if (g.pts[p] < x0 || g.pts[p] > x1 || g.pts[p + 1] < z0 || g.pts[p + 1] > z1) continue;
    ctx.beginPath(); ctx.moveTo(px(g.pts[p]), pz(g.pts[p + 1])); ctx.lineTo(px(g.pts[p + 2]), pz(g.pts[p + 3])); ctx.lineTo(px(g.pts[p + 4]), pz(g.pts[p + 5])); ctx.stroke();
  }
  ctx.strokeStyle = "#1f6f9a"; ctx.lineWidth = 4; ctx.lineJoin = "round"; ctx.beginPath();
  links.forEach((i, n) => { for (let k2 = 0; k2 < 6; k2 += 2) { const x = px(g.pts[i * 6 + k2]), z = pz(g.pts[i * 6 + k2 + 1]); if (n === 0 && k2 === 0) ctx.moveTo(x, z); else ctx.lineTo(x, z); } });
  ctx.stroke();
  const dot = (xz, c) => { ctx.fillStyle = c; ctx.beginPath(); ctx.arc(px(xz[0]), pz(xz[1]), 7, 0, Math.PI * 2); ctx.fill(); };
  if (car) dot(car, "#1d2830");
  if (dest) dot(dest, "#c9503c");
  ctx.fillStyle = "#1d2830"; ctx.font = "16px sans-serif"; ctx.fillText(title, 12, 24);
  ctx.font = "12px sans-serif"; ctx.fillText("© OpenStreetMap contributors", 12, H - 10);
}
