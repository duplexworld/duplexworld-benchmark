// The real Midtown's road signs, planned: where every street name sign, ONE WAY sign and no-turn sign stands, from
// the road network the page loads (public/real/network.json) and the walk raster's ground kinds. No three.js here, so
// the page (real/layers/signs.js), the overview tool, and the tests plan the same signs.
//
// Fixed rules, no randomness (the same map, the same signs):
//- a junction is a node of the network where at least two named streets meet (highways, their ramps and the Park
//Avenue Viaduct left out: their names match HIGHWAY, or their level is not the ground's);
//- its legs are its links leaving and arriving, merged by street name and heading; a corner lies between two legs
//next to each other round the junction, when the angle between them is from 25 to 155 degrees;
//- the corner's place: from the junction along the corner's bisector to the first pavement (the kerb), then
//SETBACK further behind each kerb line. The spot must be pavement, plaza or park on the walk raster (never road,
//building or crossing), keep CLEAR of every crossing cell, and stand off the map's street things; if it does
//not, it moves on along the bisector in 0.25 m steps up to 2.5 m, else the corner is left unsigned;
//- NYC mounts street name signs on the signal and lamp poles at the corner (NYC DOT): a signal pole of the map
//within POLE_REACH of the corner carries them; otherwise a new post stands there (and blocks the walker);
//- two posts closer than MERGE (a wide avenue split into two nodes) are one;
//- street name blades, one per street meeting at the corner (two at most), each parallel to the street it names,
//written as NYC writes them (signName: "E 44 St", "Madison Av"), no block numbers (NYC's blades carry none);
//- ONE WAY (MUTCD R6-1): for each one way street at a junction (a divided street, its two roadways running opposite
//ways within DIVIDED of each other, is two way), facing the drivers and walkers arriving on each
//other street's approach, on that approach's near right and far left corners (MUTCD 2B.40), its arrow the way the
//street's traffic runs;
//- no turn (MUTCD R3-1 no right turn, R3-2 no left turn): only where an approach has a left or a right onto a link
//leaving the junction (a street that exists, driven away from the junction) but no move to it in the network;
//on the far corner on that side, facing the approach.
//
// planSigns({ doc, kindAt, poles, things }) -> { posts, junctions, unsigned, counts }
//doc: network.json; kindAt(x, z): the walk raster's kind there before anything is stamped ("pavement", "road",
// ...); poles: [[x, z, yaw],...] the map's signal poles; things: [[x, z, r],...] the map's street things as discs.

export const HIGHWAY = /Fdr|Roosevelt|Exit|Entrance|Viaduct/i;
export const SETBACK = 0.6;      // metres behind each kerb line
export const CLEAR = 0.9;        // metres from any crossing cell
export const POLE_REACH = 8;     // a signal pole this near the corner's spot, on the same corner, carries the signs
export const MERGE = 3.0;
export const DIVIDED = 40;   // metres: a street's other roadway at a junction this close makes it two way there
const STEP = 0.25, MARCH = 45, SLIDE = 2.5;
const STANDS = new Set(["pavement", "plaza", "pedestrian_plaza", "park"]);

//Posts placed by hand where the rule above leaves a way out unsigned for a walker who needs it (the
// roundabout tasks, scripts/make_circle_tasks.py). Columbus Circle's network joins Broadway and Central Park West at one
// node on the circle road, so the only post for both stands at the tip of the 1 Central Park West block, beside the
// walker's way and never in his picture. New York signs the streets at every corner of an intersection (NYC DOT, as
// the rule above), and the corners where these two ways out leave the circle have none here, so one blade each:
//- Broadway, on its east kerb just north of the crossing from the circle's plaza, parallel to Broadway where it
//leaves the circle (heading 318 degrees), read face on from that crossing;
//- Central Park W, on its west kerb at the block's south east corner, parallel to the avenue (heading 29.5 degrees),
//read from the pavement along the block's south side.
// Each is a new post (none of the map's signal poles stands there) with one blade, and blocks the walker as any does.
export const ADDED = [
  { x: -649.4, z: -1680.0, blades: [{ name: "Broadway", dir: [-0.6691, -0.7431] }], why: "Columbus Circle, Broadway way out" },
  { x: -625.8, z: -1678.5, blades: [{ name: "Central Park W", dir: [0.4924, -0.8704] }], why: "Columbus Circle, Central Park West way out" },
];

// a street's name as NYC's street name signs write it: no ordinal suffixes, "Av" for Avenue ("E 43rd St" -> "E 43 St",
// "5th Ave" -> "5 Av", "Ave of the Americas" -> "Av of the Americas")
export function signName(name) {
  return String(name).split(" ").map(w => {
    const m = /^(\d+)(st|nd|rd|th)$/i.exec(w);
    if (m) return m[1];
    return w === "Ave" ? "Av" : w;
  }).join(" ");
}

const ang = (x, z) => Math.atan2(z, x);
const norm = a => { while (a < 0) a += 2 * Math.PI; while (a >= 2 * Math.PI) a -= 2 * Math.PI; return a; };

// the point `d` metres along a polyline from its start (or its end, backwards)
function along(pts, d, fromEnd) {
  const p = fromEnd ? [...pts].reverse() : pts;
  let left = d;
  for (let i = 0; i < p.length - 1; i++) {
    const L = Math.hypot(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1]);
    if (L >= left) { const t = left / (L || 1); return [p[i][0] + (p[i + 1][0] - p[i][0]) * t, p[i][1] + (p[i + 1][1] - p[i][1]) * t]; }
    left -= L;
  }
  return p[p.length - 1];
}

// the map's street things (index.json things) as discs for planSigns: the walk network's own stamps (layers/things.js
//footprints), a box taken as the disc round its long side; signal poles are left out (they carry signs)
const THING_R = { tree: 0.5, hydrant: 0.28, stop: 0.12, seating: 0.95, bus_shelter: 3.05, linknyc: 0.45 };
export const thingDiscs = index => Object.entries(index.things?.kinds || {}).filter(([k]) => THING_R[k])
  .flatMap(([k, list]) => list.map(([x, z]) => [x, z, THING_R[k]]));

export function planSigns({ doc, kindAt, poles = [], things = [] }) {
  const links = doc.links;
  const named = l => l.name && !HIGHWAY.test(l.name) && (l.level || ["G"]).every(v => v === "G");
  // a link's heading at a node, away from it (from a point 12 m along it, or its middle)
  const away = (l, atStart) => {
    const p0 = atStart ? l.pts[0] : l.pts[l.pts.length - 1];
    const q = along(l.pts, Math.min(12, l.len / 2), !atStart);
    const dx = q[0] - p0[0], dz = q[1] - p0[1], n = Math.hypot(dx, dz) || 1;
    return [dx / n, dz / n];
  };
  const into = new Map(), out = new Map();
  for (const l of links) {
    if (!into.has(l.to)) into.set(l.to, []);
    if (!out.has(l.from)) out.set(l.from, []);
    into.get(l.to).push(l); out.get(l.from).push(l);
  }
  // crossing cells near a point (the raster's own crosswalks), and the street things near it
  const nearCrossing = (x, z, r) => {
    for (let dz = -r; dz <= r; dz += 0.25) for (let dx = -r; dx <= r; dx += 0.25) {
      if (dx * dx + dz * dz > r * r) continue;
      if (kindAt(x + dx, z + dz) === "crosswalk") return true;
    }
    return false;
  };
  const standsFree = (x, z) => {
    for (const [dx, dz] of [[0, 0], [0.3, 0], [-0.3, 0], [0, 0.3], [0, -0.3]]) if (!STANDS.has(kindAt(x + dx, z + dz))) return false;
    if (nearCrossing(x, z, CLEAR)) return false;
    for (const [tx, tz, r] of things) if (Math.hypot(tx - x, tz - z) < r + 0.35) return false;
    return true;
  };

  const posts = [], junctions = [], unsigned = [];
  const forbiddenAll = [];
  for (const node of doc.nodes) {
    const ins = (into.get(node.id) || []).filter(named), outs = (out.get(node.id) || []).filter(named);
    // legs: by street name and heading (within 20 degrees)
    const legs = [];
    const addLeg = (l, dir, role) => {
      const a = norm(ang(dir[0], dir[1]));
      let leg = legs.find(g => g.name === l.name && Math.abs(Math.atan2(Math.sin(g.a - a), Math.cos(g.a - a))) < 0.35);
      if (!leg) { leg = { name: l.name, a, dir, ins: [], outs: [] }; legs.push(leg); }
      leg[role].push(l);
    };
    for (const l of outs) addLeg(l, away(l, true), "outs");
    for (const l of ins) addLeg(l, away(l, false), "ins");
    const names = [...new Set(legs.map(g => g.name))];
    if (names.length < 2 || legs.length < 2) continue;
    legs.sort((p, q) => p.a - q.a);
    // each street at the junction: one way when none of its links here is two way; the way its traffic runs
    const streets = names.map(name => {
      const ls = [...ins, ...outs].filter(l => l.name === name);
      const e = ins.find(l => l.name === name), f = outs.find(l => l.name === name);
      // one way: none of its links here two way, and all of them run the same way (a divided street's two roadways
      // meeting at one node are two links each one way, in opposite directions)
      // (by the road, so Park Avenue's ramps to and from its viaduct count as Park Avenue)
      const road = ls[0].road || name, same = l => l.name === name || (l.road || l.name) === road;
      const heads = [...(into.get(node.id) || []).filter(same).map(l => { const d = away(l, false); return [-d[0], -d[1]]; }),
        ...(out.get(node.id) || []).filter(same).map(l => away(l, true))];
      const oneWay = ls.every(l => !l.two_way) && heads.every(h => h[0] * heads[0][0] + h[1] * heads[0][1] > -0.5);
      // (the way traffic runs: an approach's own heading into the junction, or a link's away from it)
      const runs = e ? (() => { const d = away(e, false); return [-d[0], -d[1]]; })() : away(f, true);
      // a divided street (Park Avenue's two roadways, a node each): its other roadway's links at a junction close by
      // run the other way, so the street is two way here, not one way twice in opposite directions
      const divided = oneWay && doc.nodes.some(m => m.id !== node.id && Math.hypot(m.x - node.x, m.z - node.z) < DIVIDED &&
        [...(into.get(m.id) || []).filter(same).map(l => { const d = away(l, false); return [-d[0], -d[1]]; }),
          ...(out.get(m.id) || []).filter(same).map(l => away(l, true))].some(h => h[0] * runs[0] + h[1] * runs[1] < -0.5));
      return { name, oneWay: oneWay && !divided, divided, runs };
    });
    const J = { node: node.id, x: node.x, z: node.z, control: node.control, streets, corners: 0, forbidden: [] };
    const corners = [];
    for (let i = 0; i < legs.length; i++) {
      const A = legs[i], B = legs[(i + 1) % legs.length];
      const gap = norm(B.a - A.a);
      if (legs.length === 2 && i === 1 && gap > Math.PI) continue; // (an L: its outer side has no corner)
      if (gap < 25 * Math.PI / 180 || gap > 155 * Math.PI / 180) continue;
      const mid = A.a + gap / 2, b = [Math.cos(mid), Math.sin(mid)];
      // march to the kerb
      let k = null;
      for (let d = 2; d <= MARCH; d += STEP) {
        const x = node.x + b[0] * d, z = node.z + b[1] * d, kind = kindAt(x, z);
        if (kind === "building") break;
        if (STANDS.has(kind)) { k = d; break; }
      }
      const where = { node: node.id, between: [A.name, B.name] };
      if (k === null) { unsigned.push({ ...where, why: "no pavement on the corner" }); continue; }
      const behind = Math.min(1.6, SETBACK / Math.sin(gap / 2));
      let spot = null;
      for (let s = 0; s <= SLIDE; s += STEP) {
        const d = k + behind + s, x = node.x + b[0] * d, z = node.z + b[1] * d;
        if (standsFree(x, z)) { spot = [x, z]; break; }
      }
      // a signal pole near the spot (or near the kerb corner) carries the signs
      const ref = spot || [node.x + b[0] * (k + behind), node.z + b[1] * (k + behind)];
      let pole = -1, best = POLE_REACH;
      poles.forEach(([px, pz], j) => {
        const d = Math.hypot(px - ref[0], pz - ref[1]);
        // (on the same corner: on the bisector's side of both legs)
        if (d >= best || ((px - node.x) * b[0] + (pz - node.z) * b[1]) <= 0) return;
        // (the way from the spot to the pole stays on the corner's own pavement: no road or crossing between)
        const n = Math.ceil(d / 0.25);
        for (let t = 0; t <= n; t++) if (!STANDS.has(kindAt(ref[0] + (px - ref[0]) * t / n, ref[1] + (pz - ref[1]) * t / n))) return;
        best = d; pole = j;
      });
      if (pole < 0 && !spot) { unsigned.push({ ...where, why: "no free spot behind the kerb" }); continue; }
      const at = pole >= 0 ? [poles[pole][0], poles[pole][1]] : spot;
      const streetsHere = A.name === B.name ? names.slice(0, 2) : [A.name, B.name];
      corners.push({ x: at[0], z: at[1], pole, b, legs: [A, B], streets: streetsHere });
    }
    J.corners = corners.length;
    junctions.push(J);
    // signs on the corners
    const rel = (c, e) => {
      const f = (() => { const d = away(e, false); return [-d[0], -d[1]]; })(); // the approach's heading
      const r = [-f[1], f[0]];
      return { f, ahead: (c.x - node.x) * f[0] + (c.z - node.z) * f[1], side: (c.x - node.x) * r[0] + (c.z - node.z) * r[1] };
    };
    for (const c of corners) {
      c.blades = c.streets.map(name => {
        const leg = c.legs.find(g => g.name === name) || legs.find(g => g.name === name);
        return { name, says: signName(name), dir: leg.dir };
      });
      c.regs = [];
    }
    // ONE WAY
    for (const st of streets.filter(s => s.oneWay)) {
      for (const e of ins.filter(l => l.name !== st.name)) {
        const cand = corners.map(c => ({ c, ...rel(c, e) }));
        const nearRight = cand.filter(q => q.ahead < 0 && q.side > 0).sort((p, q) => q.ahead - p.ahead)[0];
        const farLeft = cand.filter(q => q.ahead > 0 && q.side < 0).sort((p, q) => p.ahead - q.ahead)[0];
        for (const q of [nearRight, farLeft]) {
          if (!q) continue;
          const faces = [-q.f[0], -q.f[1]];
          // the arrow, as the arriving driver sees it: right when the street's traffic runs to his right
          const right = [-q.f[1], q.f[0]];
          const arrowRight = st.runs[0] * right[0] + st.runs[1] * right[1] > 0;
          if (q.c.regs.some(r => r.kind === "one way" && r.street === st.name && r.faces[0] * faces[0] + r.faces[1] * faces[1] > 0.9)) continue;
          q.c.regs.push({ kind: "one way", street: st.name, faces, arrowRight, approach: e.name, says: `ONE WAY ${arrowRight ? "->" : "<-"} (${signName(st.name)})` });
        }
      }
    }
    // no turns, only where the network forbids an existing turn
    for (const e of ins) {
      const fd = (() => { const d = away(e, false); return [-d[0], -d[1]]; })();
      const moves = new Set((e.moves || []).map(m => m.to));
      for (const f of outs) {
        if (f.name === e.name) continue;
        const d = away(f, true), cross = fd[0] * d[1] - fd[1] * d[0], dot = fd[0] * d[0] + fd[1] * d[1];
        if (dot > 0.7 || dot < -0.7) continue;
        const type = cross > 0 ? "right" : "left";
        if (moves.has(f.index)) continue;
        // (the same turn onto another link of that street that is allowed: not forbidden)
        if (outs.some(g => g.name === f.name && moves.has(g.index))) continue;
        if (J.forbidden.some(x => x.from === e.index && x.type === type)) continue;
        const fb = { from: e.index, fromName: e.name, to: f.index, toName: f.name, type };
        J.forbidden.push(fb); forbiddenAll.push({ node: node.id, ...fb });
        const cand = corners.map(c => ({ c, ...rel(c, e) })).filter(q => q.ahead > 0 && (type === "right" ? q.side > 0 : q.side < 0))
          .sort((p, q) => p.ahead - q.ahead)[0];
        if (cand) cand.c.regs.push({ kind: `no ${type} turn`, street: f.name, faces: [-fd[0], -fd[1]], approach: e.name,
          says: `NO ${type.toUpperCase()} TURN (MUTCD R3-${type === "right" ? 1 : 2}, ${signName(e.name)} onto ${signName(f.name)})` });
      }
    }
    for (const c of corners) {
      // two corners at the same spot (a wide avenue in two nodes): one post, the blades and signs of both
      const same = posts.find(p => Math.hypot(p.x - c.x, p.z - c.z) < MERGE);
      if (same) {
        for (const bl of c.blades) if (!same.blades.some(x => x.name === bl.name) && same.blades.length < 2) same.blades.push(bl);
        for (const r of c.regs) if (!same.regs.some(x => x.kind === r.kind && x.street === r.street && x.faces[0] * r.faces[0] + x.faces[1] * r.faces[1] > 0.9)) same.regs.push(r);
        if (!same.nodes.includes(node.id)) same.nodes.push(node.id);
        continue;
      }
      posts.push({ x: +c.x.toFixed(2), z: +c.z.toFixed(2), onPole: c.pole >= 0, pole: c.pole, nodes: [node.id], blades: c.blades, regs: c.regs });
    }
  }
  //a post placed by hand stands only where the map has walkable ground (Columbus Circle's two
  // are outside a map cut to Midtown)
  for (const a of ADDED.filter(a => !["none", "building", "road"].includes(kindAt(a.x, a.z)))) {
    posts.push({ x: a.x, z: a.z, onPole: false, pole: -1, nodes: [], added: a.why,
      blades: a.blades.map(b => ({ name: b.name, says: signName(b.name), dir: b.dir })), regs: [] });
  }
  const counts = {
    junctions: junctions.length, corners: posts.length, added: posts.filter(p => p.added).length,
    added_blades: posts.filter(p => p.added).reduce((t, p) => t + p.blades.length, 0), on_signal_poles: posts.filter(p => p.onPole).length,
    new_posts: posts.filter(p => !p.onPole).length, blades: posts.reduce((t, p) => t + p.blades.length, 0),
    one_way: posts.reduce((t, p) => t + p.regs.filter(r => r.kind === "one way").length, 0),
    no_turn: posts.reduce((t, p) => t + p.regs.filter(r => r.kind.startsWith("no ")).length, 0),
    forbidden_turns: forbiddenAll.length, unsigned_corners: unsigned.length,
    names: [...new Set(posts.flatMap(p => p.blades.map(b => b.says)))].length,
  };
  return { posts, junctions, unsigned, forbidden: forbiddenAll, counts };
}
