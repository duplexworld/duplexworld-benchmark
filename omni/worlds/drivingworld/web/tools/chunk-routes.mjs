// C11b, the map cut-out's routes (src/chunk/): the route options the car's own navigation offers (src/car/route.js
// routeOptions, as src/car/nav.js asks for them) from a start to a destination, on a page's data (the whole map's or a
// chunk's), with each option's links and points, so the chunk's bounds take in every corridor, and the chunk's test can
// compare its routes with the whole map's. The destination is found as the car's search finds it (placeIndex).
//
//node tools/chunk-routes.mjs <data dir> <x> <z> <heading degrees> <destination text> [--via x,z;x,z] [--freeway] [--recover]
//
// Prints one line of JSON: { dest: { name, xz }, from, options: [{ id, seconds, metres, links (the network's link
// ids), pts ([[x, z], ...]) }], recover: [...] }.
// With --recover (the chunk's way back from a wrong move, src/chunk/): at every junction with a choice along every
// option, each other way the car could go (a missed turn, the straight on where the route turned, the fork's other
// branch, on along the freeway past an exit) and the navigation's route from there to the destination: on a highway
// the whole stretch to the next exit and back. Each is { option, at (the link where it was missed), type (the
// route's own move there), metres, pts }.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parseGraph, destinationLink, placeIndex, routeOptions, routeTo, instructions } from "../src/car/route.js";

const [dir, xs, zs, hs, ...rest] = process.argv.slice(2);
const viaAt = rest.indexOf("--via");
const via = viaAt >= 0 ? rest[viaAt + 1].split(";").filter(Boolean).map(p => p.split(",").map(Number)) : [];
const query = (viaAt >= 0 ? rest.slice(0, viaAt) : rest).filter(w => !w.startsWith("--")).join(" ");
const buf = readFileSync(join(dir, "route/graph.bin"));
const g = parseGraph(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
const places = placeIndex(JSON.parse(readFileSync(join(dir, "route/places.json"), "utf8")));
const x = +xs, z = +zs, h = (+hs * Math.PI) / 180;
const hx = Math.sin(h), hz = -Math.cos(h); // (compass degrees: 0 north, -z; 90 east, +x)
// the link the car starts on, as the car's own start picks it (src/real/layers/car.js start): the nearest segment's
// middle within 150 m, its heading's difference from the asked one costing up to 120 m, never a freeway unless asked
const freeway = rest.includes("--freeway");
function startLink() {
  let best = -1, bd = Infinity;
  for (let i = 0; i < g.n; i++) {
    if (!freeway && /^(motorway|trunk)/.test(g.classes[g.cls[i]])) continue;
    for (let k = 0; k < 4; k += 2) {
      const p = i * 6 + k, dx = g.pts[p + 2] - g.pts[p], dz = g.pts[p + 3] - g.pts[p + 1], L = Math.hypot(dx, dz) || 1;
      const d = Math.hypot((g.pts[p] + g.pts[p + 2]) / 2 - x, (g.pts[p + 1] + g.pts[p + 3]) / 2 - z);
      if (d > 150) continue;
      const c = d + (1 - (dx * hx + dz * hz) / L) * 60;
      if (c < bd) { bd = c; best = i; }
    }
  }
  return best;
}
const from = startLink();
const dest = places.search(query)[0] ?? null;
const out = { dest: dest && { name: dest.name, xz: dest.xz }, from: from < 0 ? null : g.link[from], options: [] };
if (from >= 0 && dest) {
  const to = destinationLink(g, dest.xz[0], dest.xz[1], from, 400);   // (the side the car reaches first, as the car's nav)
  if (to >= 0) {
    for (const o of routeOptions(g, from, to)) {
      const pts = [];
      for (const i of o.links) for (let k = 0; k < 6; k += 2) pts.push([Math.round(g.pts[i * 6 + k]), Math.round(g.pts[i * 6 + k + 1])]);
      out.options.push({ id: o.id, seconds: +o.seconds.toFixed(1), metres: Math.round(o.metres), freeway: o.freeway, via: o.via, links: o.links.map(i => g.link[i]), pts });
      if (rest.includes("--recover")) recover(o, to);
    }
  }
}
function recover(o, to) {
  out.recover = out.recover || [];
  const kinds = new Map(instructions(g, o.links).map(st => [st.index, st.type]));
  for (let k = 1; k < o.links.length; k++) {
    const i = o.links[k - 1], j = o.links[k];
    if (g.first[i + 1] - g.first[i] < 2) continue; // (no choice here: nothing to miss)
    for (let m = g.first[i]; m < g.first[i + 1]; m++) {
      const q = g.moveTo[m];
      if (q === j || g.moveTypes[g.moveType[m]] === "u-turn") continue;
      const r = routeTo(g, q, to);
      if (!r) continue;
      const pts = [];
      for (const x of r.links) for (let c = 0; c < 6; c += 2) pts.push([Math.round(g.pts[x * 6 + c]), Math.round(g.pts[x * 6 + c + 1])]);
      out.recover.push({ option: o.id, at: g.link[i], type: kinds.get(k) ?? "straight", metres: Math.round(r.metres), pts });
    }
  }
}
// (and points the scenario names, a missed exit's way back among them: each as a point the bounds take in)
out.via = via;
console.log(JSON.stringify(out));
