// C07, the car's navigation: routes over the whole road network, and place search (no three.js here). Reads the files
// src/city3d/routing.py writes (data/route/graph.bin: every link of the network the traffic drives once, its junctions,
// length, posted speed, street name, three points and its moves; data/route/places.json: the map's named places, its
// streets and their crossings, and a few landmarks named in config/world.yaml with their sources).
//
//const g = parseGraph(arrayBuffer); const places = placeIndex(json);
//places.search("coit tower") -> [{ name, kind, xz,... }] (best first)
//const r = routeTo(g, fromLink, toLink, { closed, by, avoid, penalty }) -> { links, seconds, metres } or null
//routeOptions(g, fromLink, toLink, { closed }) -> the fastest, the shortest, no freeways (C10), each with via;
//the same road once, with all its names; "other" if none differs
//instructions(g, r.links) -> [{ at (metres along the route), type, text, street, link, from, index, pair? }]
//
// The route is the quickest by each link's posted speed (A*, the straight-line distance at 70 mph as the bound, so it
// is exact), from the link the car is on, taking only the moves the network allows (its one-way streets, banned turns,
// no U-turns but at dead ends). The car's own low-level control decides nothing here: the assistant reads the route and
// tells the driver; the driver turns, or does not.
import { MPH } from "../real/roadnet.js";

export const ROUTE_FORMAT = "californiaworld-route/1";
const BOUND = 70 * MPH; // m/s: no link is faster (the network's highest posted limit is 65 mph)

export function parseGraph(buf) {
  const n = new DataView(buf).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
  if (header.format !== ROUTE_FORMAT) throw new Error(`route graph: ${header.format}`);
  const base = 4 + n, T = { int32: Int32Array, float32: Float32Array, uint8: Uint8Array };
  const a = {};
  for (const [k, s] of Object.entries(header.sections)) a[k] = new T[s.type](buf, base + s.offset, s.count);
  const byLink = new Map();
  for (let i = 0; i < a.link.length; i++) byLink.set(a.link[i], i);
  return { header, ...a, byLink, n: a.link.length, names: header.names, classes: header.classes, moveTypes: header.moveTypes };
}

// which link (graph index) lies nearest a point, by its three points (start, middle, end), within r metres
export function nearestLink(g, x, z, r = 120, ok = (/** @type {number} */ _i) => true) {
  let best = -1, bd = r * r;
  for (let i = 0; i < g.n; i++) {
    const p = i * 6;
    for (let k = 0; k < 6; k += 2) {
      const d = (g.pts[p + k] - x) ** 2 + (g.pts[p + k + 1] - z) ** 2;
      if (d < bd && ok(i)) { bd = d; best = i; }
    }
  }
  return best;
}

//(the roundabout tasks: a destination on a two-way street has a link each way within a few metres of the
// place; nearestLink took whichever was nearer, and at "Diaz Avenue and Juan Bautista Circle" that was the lane heading
// into the circle, so the car's route went out of the circle and round the block to come back in, 829 m for 474 m.
// A sat-nav ends on the side of the road the car arrives on: of the links of the nearest's street within TWIN_M of
// the nearest's distance, the one the quickest route from the car reaches first, but only where the nearest's own
// route takes TWIN_RATIO times as long (a loop round the block: 1.87 and 1.63 times at Diaz and Fuente); otherwise the
// nearest, as before (the Transamerica Pyramid's 1.24, Font Boulevard and Serrano Drive's 1.20 keep their routes)
const TWIN_M = 15, TWIN_RATIO = 1.5;
export function destinationLink(g, x, z, from, r = 400, opts = {}) {
  const near = nearestLink(g, x, z, r);
  if (near < 0 || from == null || from < 0) return near;
  const dist = i => { let d = Infinity; for (let k = 0; k < 6; k += 2) d = Math.min(d, Math.hypot(g.pts[i * 6 + k] - x, g.pts[i * 6 + k + 1] - z)); return d; };
  const d0 = dist(near), street = g.name[near];
  const own = routeTo(g, from, near, opts);
  let best = near, bs = Infinity;
  for (let i = 0; i < g.n; i++) {
    if (g.name[i] !== street || dist(i) > d0 + TWIN_M) continue;
    const rt = routeTo(g, from, i, opts);
    if (rt && rt.seconds < bs - 1e-6) { bs = rt.seconds; best = i; }
  }
  return own && own.seconds < TWIN_RATIO * bs ? near : best;
}

// a min-heap of [key, value] for A*
function heap() {
  const k = [], v = [];
  return {
    get size() { return k.length; },
    push(key, val) {
      let i = k.length; k.push(key); v.push(val);
      while (i > 0) { const p = (i - 1) >> 1; if (k[p] <= k[i]) break; [k[p], k[i]] = [k[i], k[p]]; [v[p], v[i]] = [v[i], v[p]]; i = p; }
    },
    pop() {
      const top = v[0], last = k.length - 1;
      k[0] = k[last]; v[0] = v[last]; k.pop(); v.pop();
      for (let i = 0; ;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < k.length && k[l] < k[m]) m = l;
        if (r < k.length && k[r] < k[m]) m = r;
        if (m === i) break;
        [k[m], k[i]] = [k[i], k[m]]; [v[m], v[i]] = [v[i], v[m]]; i = m;
      }
      return top;
    },
  };
}

// the quickest route from graph link `from` (the car's, from its start) to the link `to` (its end): link indices.
// C10: or the shortest (`by: "distance"`, metres), or one avoiding some links (`avoid(i)`, as no freeways), or one
// that keeps off another route's links (`penalty`, a Map of link to cost factor, at least 1): the driver's choices
// (routeOptions). The bound stays exact: every factor is at least 1.
export function routeTo(g, from, to, { closed = null, avoidUturns = true, by = "time", avoid = null, penalty = null } = {}) {
  if (from < 0 || to < 0) return null;
  const tx = g.pts[to * 6 + 2], tz = g.pts[to * 6 + 3];
  const cost = new Float64Array(g.n).fill(Infinity), prev = new Int32Array(g.n).fill(-1);
  const h = i => Math.hypot(g.pts[i * 6 + 4] - tx, g.pts[i * 6 + 5] - tz) / (by === "distance" ? 1 : BOUND);
  const base = by === "distance" ? i => g.len[i] : i => g.len[i] / Math.max(1, g.mph[i] * MPH);
  const time = penalty ? i => base(i) * (penalty.get(i) ?? 1) : base;
  const q = heap();
  cost[from] = 0;
  q.push(h(from), from);
  while (q.size) {
    const i = q.pop();
    if (i === to) break;
    for (let m = g.first[i]; m < g.first[i + 1]; m++) {
      const j = g.moveTo[m];
      if (closed?.has(g.link[j]) || (avoid && avoid(j))) continue;
      // (a U-turn only where the network has nothing else: a dead end)
      const pen = g.moveTypes[g.moveType[m]] === "u-turn" ? (avoidUturns ? 120 : 0) : g.moveTypes[g.moveType[m]] === "straight" ? 0 : 4;
      const c = cost[i] + time(j) + pen;
      if (c < cost[j]) { cost[j] = c; prev[j] = i; q.push(c + h(j), j); }
    }
  }
  if (!Number.isFinite(cost[to])) return null;
  const links = [];
  for (let i = to; i >= 0; i = prev[i]) { links.push(i); if (i === from) break; }
  links.reverse();
  if (links[0] !== from) return null;
  // (the time at the posted speeds, with C07's allowance for each turn, whichever way the route was chosen)
  let metres = 0, seconds = 0;
  links.forEach((i, k) => {
    metres += g.len[i]; seconds += g.len[i] / Math.max(1, g.mph[i] * MPH);
    const t = k ? moveOf(g, links[k - 1], i) : "straight";
    seconds += t === "u-turn" ? 120 : t === "straight" ? 0 : 4;
  });
  return { links, seconds, metres };
}

//C10: the routes a driver chooses between, each with its time and distance: the fastest, the
// shortest, and one with no freeways, each named by the streets it mostly follows ("via Fell Street and Mission Street").
//C10 fix: every name is true. Each kind is its own plain route; kinds that come out as the very
// same road share one option (`kinds`, the first its `id`: "the fastest, also the shortest"). Before, a kind much the
// same as one before it was pushed off that road but kept its name, so a 2.1 km detour was offered as "the shortest"
// beside a 1.5 km fastest (3rd St at Harrison St to Market St at Stockton St), and choosing it drove the 1.5 km road.
// When no option is clearly different from the first (none under OVERLAP the same links), one more is offered, named
// for what it is, "other" (another way): the quickest that keeps off the options' roads (KEEP_OFF, then harder), kept
// only if it is clearly different; its `keepOff` is how the navigation plans it again from where the car is.
export const ROUTE_OPTIONS = Object.freeze(["fastest", "shortest", "no_freeways"]);
export const ROUTE_CHOICES = Object.freeze([...ROUTE_OPTIONS, "other"]);
const OVERLAP = 0.8, KEEP_OFF = 1.6;
export const isFreeway = (g, i) => /^(motorway|trunk)/.test(g.classes[g.cls[i]]);
export function routeOptions(g, from, to, { closed = null } = {}) {
  const out = [];
  const share = (a, b) => { const set = new Set(b.links); let m = 0; for (const i of a.links) if (set.has(i)) m += g.len[i]; return m / (a.metres || 1); };
  const same = (a, b) => a.links.length === b.links.length && a.links.every((i, k) => i === b.links[k]);
  const option = (id, r, extra = {}) => ({ id, kinds: [id], ...r, via: viaOf(g, r.links), freeway: r.links.some(i => isFreeway(g, i)), ...extra });
  for (const id of ROUTE_OPTIONS) {
    const r = routeTo(g, from, to, { closed, ...routeKind(g, id) });
    if (!r) continue;
    const twin = out.find(o => same(o, r));
    if (twin) twin.kinds.push(id); else out.push(option(id, r));
  }
  if (out.length && out.length < 3 && out.every(o => share(o, out[0]) > OVERLAP)) {   // (three rows at most: the screen's card)
    for (const k of [KEEP_OFF, 3, 10]) {   // (kept off gently first, then harder, until it is clearly another road)
      const keepOff = new Map();
      for (const o of out) for (const i of o.links) keepOff.set(i, k);
      const r = routeTo(g, from, to, { closed, by: "time", penalty: keepOff });
      if (r && share(r, out[0]) <= OVERLAP) { out.push(option("other", r, { keepOff })); break; }
    }
  }
  return out;
}
// how each option is asked for: by time or by distance, and what it keeps off ("other": the roads in `keepOff`)
export function routeKind(g, id, keepOff = null) {
  return id === "shortest" ? { by: "distance" } : id === "no_freeways" ? { by: "time", avoid: i => isFreeway(g, i) }
    : id === "other" && keepOff ? { by: "time", penalty: keepOff } : { by: "time" };
}
// the two streets a route follows longest
export function viaOf(g, links) {
  const by = new Map();
  for (const i of links) { const s = g.names[g.name[i]]; if (s && !isRamp(g, i)) by.set(s, (by.get(s) ?? 0) + g.len[i]); }
  return [...by.entries()].sort((a, b) => b[1] - a[1]).slice(0, 2).map(([s]) => pretty(s));
}

const moveOf = (g, i, j) => { for (let m = g.first[i]; m < g.first[i + 1]; m++) if (g.moveTo[m] === j) return g.moveTypes[g.moveType[m]]; return null; };
const isRamp = (g, i) => g.classes[g.cls[i]].endsWith("_link");
//(the final 50's dr-m07 on GPT Live: the navigation said "turn left onto Stockton Tunl", the map's short
//kind, which nobody says; the short kinds the map writes are said in full, as St, Ave and Blvd were)
const pretty = s => s ? s.replace(/\b0+(\d)/g, "$1").toLowerCase().replace(/\b(\w)/g, c => c.toUpperCase()).replace(/\bSt\b/, "Street").replace(/\bAve\b/, "Avenue").replace(/\bBlvd\b/, "Boulevard")
  .replace(/\bTunl\b/, "Tunnel").replace(/\bPl\b/, "Place").replace(/\bLn\b/, "Lane").replace(/\bCt\b/, "Court").replace(/\bTer\b/, "Terrace").replace(/\bAly\b/, "Alley").replace(/\bPlz\b/, "Plaza") : "";

// which way link j leaves the end of link i: the cross product of i's last heading and j's first (x east, z south:
// negative to the left, positive to the right)
export function side(g, i, j) {
  const ax = g.pts[i * 6 + 4] - g.pts[i * 6 + 2], az = g.pts[i * 6 + 5] - g.pts[i * 6 + 3];
  const bx = g.pts[j * 6 + 2] - g.pts[j * 6], bz = g.pts[j * 6 + 3] - g.pts[j * 6 + 1];
  return (ax * bz - az * bx) / ((Math.hypot(ax, az) * Math.hypot(bx, bz)) || 1);
}
// the instructions along a route: each place where it turns, or where the street it follows changes name, with the
// metres along the route (from the start of its first link) where the junction is
export function instructions(g, links) {
  const out = [];
  let along = 0;
  for (let k = 0; k < links.length - 1; k++) {
    const i = links[k], j = links[k + 1];
    along += g.len[i];
    const type = moveOf(g, i, j), from = g.names[g.name[i]], onto = g.names[g.name[j]];
    let what = null;
    // a fork: more than one way on straight, and the route takes another than the first (the car's own default):
    // keep left or keep right, by which side of the other the route's lies
    const straights = [];
    for (let m = g.first[i]; m < g.first[i + 1]; m++) if (g.moveTypes[g.moveType[m]] === "straight") straights.push(g.moveTo[m]);
    const fork = type === "straight" && straights.length > 1 && straights[0] !== j;
    if (fork) what = side(g, i, j) < Math.min(...straights.filter(o => o !== j).map(o => side(g, i, o))) ? "keep_left" : "keep_right";
    else if (!isRamp(g, i) && isRamp(g, j) && /motorway|trunk/.test(g.classes[g.cls[i]])) what = "exit";
    else if (isRamp(g, i) && !isRamp(g, j) && /motorway|trunk/.test(g.classes[g.cls[j]])) what = "merge";
    else if (type === "left" || type === "right") what = type;
    else if (type === "u-turn") what = "u-turn";
    else if (onto && from !== onto && !isRamp(g, j)) what = "continue";
    if (!what) continue;
    let street = pretty(onto), ramp = false;
    // (a turn onto an unnamed ramp beside a street turning the same side, as Bryant Street's right onto
    // US-101 south beside its right onto 10th Street, said as "turn right" sent the car round the block: it is the
    // ramp to the road it joins, which the driver names and the car takes, src/traffic/sim.js planEgo)
    if (!onto && isRamp(g, j) && (what === "left" || what === "right")) {
      for (let q = k + 2; q < links.length; q++) { const n = g.names[g.name[links[q]]]; if (n && !isRamp(g, links[q])) { street = pretty(n); break; } }
      ramp = true;
    }
    const text = ramp ? `turn ${what} onto the ramp${street ? ` to ${street}` : ""}` : what === "keep_left" || what === "keep_right" ? `keep ${what.slice(5)}${street ? ` onto ${street}` : ""}` : what === "exit" ? `take the exit${street ? ` toward ${street}` : ""}` : what === "merge" ? `merge onto ${street || "the freeway"}`
      : what === "continue" ? `continue onto ${street}` : what === "u-turn" ? "make a U-turn" : `turn ${what}${street ? ` ${stay(from, onto) ? "to stay on" : "onto"} ${street}` : ""}`;
    out.push({ at: along, type: what, text, street, link: g.link[j], from: g.link[i], index: k + 1, ...(ramp ? { ramp } : {}) });
  }
  return pairTurns(g, links, out);
}
// a turn onto the street the car is on: "turn left to stay on Broadway", not "turn left onto Broadway"
const stay = (from, onto) => !!onto && from === onto;
const TURN_PAIR_M = 30;     // two turns this close onto one street are one manoeuvre
const ROUND_DOT = -0.85;    // and round and back (about 180 degrees) when the way out is this nearly opposite the way in
//(Broadway to Jack London Square: the network has no left from Broadway onto Embarcadero West there, so
// the route went round the foot of Broadway's loop, and the driver heard "turn left onto Broadway", 12 m on "turn left
// onto Broadway" again, then "turn right". Two turns within TURN_PAIR_M of each other, the second onto the street the
// first went onto, are said as one manoeuvre at the first: "turn left, then left again 12 m on, to come back along
// Broadway"; the second keeps its own step, said as the rest of it. The type stays each junction's own turn (left or
// right): the car's "u_turn" is only where a road ends, src/car/drive.js)
function pairTurns(g, links, out) {
  const dirEnd = i => { const x = g.pts[i * 6 + 4] - g.pts[i * 6 + 2], z = g.pts[i * 6 + 5] - g.pts[i * 6 + 3], n = Math.hypot(x, z) || 1; return [x / n, z / n]; };
  const dirStart = i => { const x = g.pts[i * 6 + 2] - g.pts[i * 6], z = g.pts[i * 6 + 3] - g.pts[i * 6 + 1], n = Math.hypot(x, z) || 1; return [x / n, z / n]; };
  const turn = s => (s.type === "left" || s.type === "right") && !s.ramp;
  for (let n = 0; n + 1 < out.length; n++) {
    const a = out[n], b = out[n + 1];
    if (!turn(a) || !turn(b) || !a.street || a.street !== b.street || b.at - a.at > TURN_PAIR_M || a.pair || b.pair) continue;
    const gap = Math.max(1, Math.round(b.at - a.at)), street = a.street;
    const before = g.names[g.name[links[a.index - 1]]], was = pretty(before);
    const [ux, uz] = dirEnd(links[a.index - 1]), [vx, vz] = dirStart(links[b.index]);
    const round = ux * vx + uz * vz < ROUND_DOT;
    const second = b.type === a.type ? `${b.type} again` : b.type;
    const where = round ? `to come back along ${street}` : was === street ? `to stay on ${street}` : `onto ${street}`;
    a.text = `turn ${a.type}, then ${second} ${gap} m on, ${where}`;
    b.text = `turn ${second}${round ? `, back along ${street}` : ` ${was === street ? "to stay on" : "onto"} ${street}`}`;
    a.pair = { type: b.type, link: b.link, inM: gap, round };
    b.pair = { part: 2 };
    n++;
  }
  return out;
}

// ---- place search ------------------------------------------------------------------------------------------------
const ABBR = { st: "street", ave: "avenue", av: "avenue", blvd: "boulevard", rd: "road", dr: "drive", pl: "place", ln: "lane",
  ct: "court", hwy: "highway", fwy: "freeway", pkwy: "parkway", ter: "terrace", sq: "square", aly: "alley", mt: "mount", n: "north", s: "south",
  e: "east", w: "west" };
const ORD = { first: "1st", second: "2nd", third: "3rd", fourth: "4th", fifth: "5th", sixth: "6th", seventh: "7th", eighth: "8th", ninth: "9th", tenth: "10th" };
//(paid skill_live_x22_b: "SFO Arrivals, door four" did not find "SFO Arrivals door 4"; a spoken number is its digits)
const CARD = { one: "1", two: "2", three: "3", four: "4", five: "5", six: "6", seven: "7", eight: "8", nine: "9", ten: "10",
  eleven: "11", twelve: "12", thirteen: "13", fourteen: "14", fifteen: "15", sixteen: "16", seventeen: "17", eighteen: "18",
  nineteen: "19", twenty: "20" };
export function words(s) {
  return String(s).toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9 ]+/g, " ").split(/\s+/).filter(Boolean)
    .map(w => ORD[w] ?? ABBR[w] ?? CARD[w] ?? w.replace(/^0+(\d)/, "$1"));
}

//queries that name a kind of place rather than a place (after words, without the filler words below)
const KIND_QUERY = Object.fromEntries(["gas", "gasoline", "fuel", "petrol", "gas station", "fuel station", "petrol station", "filling station",
  "service station"].flatMap(k => [[k, "fuel station"], [k.replace(/station$/, "stations"), "fuel station"]]));
const KIND_FILLER = new Set(["a", "the", "some", "nearest", "closest", "nearby", "near", "me", "here", "find", "get"]);

export function placeIndex(doc) {
  const items = doc.places.map(p => ({ ...p, words: words(p.name) }));
  const streets = doc.streets.map((s, i) => ({ name: s, kind: "street", xz: doc.streetXz[i], words: words(s) }));
  //(paid skill calls X06 and X34: "car park on Third Street by Harrison" and "Priya's office on Montgomery
  //Street" found nothing, the small words of a spoken request counted as words of the name. They count as nothing now,
  //on both sides, and a place whose key words (2 or more) are all in the query is found too, below a full match)
  const SMALL = ["street", "avenue", "boulevard", "road", "the", "of", "on", "at", "in", "by", "near", "to", "for", "please", "a", "an"];
  const stem = w => w.filter(x => !SMALL.includes(x));
  // how well a query's words match a name's: all the query's words in the name (key words exactly), the shorter better
  //(the final 50's run 2, dr-m03 on Gemini Live: the driver said "Toni Rembe Theater", the model heard "Tony"
  //and the search found nothing, so the car stood for 72 s. On a voice call a name arrives through two ears and a
  //transcript: a word of 4 letters or more matches a place's word one letter off, scored a point below an exact match)
  function close(a, b) {
    if (a === b) return true;
    if (a.length < 4 || Math.abs(a.length - b.length) > 1) return false;
    let i = 0, j = 0, edits = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue; }
      if (++edits > 1) return false;
      if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; }
    }
    return edits + (a.length - i) + (b.length - j) <= 1;
  }
  function score(q, ws) {
    const k = stem(q), kw = stem(ws);
    if (!k.length) return 0;
    if (k.every(x => kw.includes(x))) return 10 - Math.min(9, kw.length - k.length) + (q.every(x => ws.includes(x)) ? 2 : 0);
    if (k.every(x => kw.some(y => close(x, y)))) return 9 - Math.min(9, kw.length - k.length);
    return kw.length >= 2 && kw.every(x => k.includes(x)) ? 6 : 0;
  }
  function search(text, near = null, limit = 5) {
    const q = words(text);
    // a kind of place, not a name ("gas station", "the nearest gas"): the nearest places of that kind. Without this a
    // name match won ("Gas Station", a building in San Jose, 65 km from downtown Oakland) over the station round the corner
    const kind = KIND_QUERY[q.filter(w => !KIND_FILLER.has(w)).join(" ")];
    if (kind) {
      const d = p => (near ? Math.hypot(p.xz[0] - near[0], p.xz[1] - near[1]) : 0);
      return items.filter(p => p.kind === kind).sort((a, b) => d(a) - d(b)).slice(0, limit)
        .map(({ words: _w, ...p }) => ({ ...p, metres: near ? Math.round(d(p)) : undefined }));
    }
    // "A and B" is a crossing of two streets
    const and = q.indexOf("and");
    const out = [];
    if (and > 0 && and < q.length - 1) {
      const a = q.slice(0, and), b = q.slice(and + 1);
      const sa = new Set(), sb = new Set();
      streets.forEach((s, i) => { if (score(a, s.words) >= 8) sa.add(i); if (score(b, s.words) >= 8) sb.add(i); });
      for (const [i, j, x, z] of doc.crossings) {
        if ((sa.has(i) && sb.has(j)) || (sa.has(j) && sb.has(i))) out.push({ name: `${pretty(doc.streets[i])} and ${pretty(doc.streets[j])}`, kind: "crossing", xz: [x, z], score: 14 });
      }
    }
    for (const p of items) { const s = score(q, p.words); if (s) out.push({ ...p, score: s + (p.kind === "landmark" ? 3 : 0) }); }
    for (const p of streets) { const s = score(q, p.words); if (s >= 8) out.push({ ...p, name: pretty(p.name), score: s - 1 }); }
    const d = p => (near ? Math.hypot(p.xz[0] - near[0], p.xz[1] - near[1]) : 0);
    out.sort((a, b) => b.score - a.score || d(a) - d(b));
    return out.slice(0, limit).map(({ words: _w, ...p }) => ({ ...p, metres: near ? Math.round(d(p)) : undefined }));
  }
  // C11: the nearest place of a kind within r metres of xz (a fuel station beside the car), or null
  function near(kind, xz, r) {
    let best = null, bd = r;
    for (const p of items) { if (p.kind !== kind) continue; const d = Math.hypot(p.xz[0] - xz[0], p.xz[1] - xz[1]); if (d <= bd) { bd = d; best = p; } }
    return best && { name: best.name, kind: best.kind, xz: best.xz, metres: Math.round(bd) };
  }
  //(C47 and C48: a task's own places, fuel stations the frozen map lacks, added to the index)
  function add(list) {
    let n = 0;
    for (const p of list || []) { if (!p?.name || !Array.isArray(p.xz)) continue; items.push({ ...p, words: words(p.name) }); n++; }
    return n;
  }
  return { search, near, add, counts: doc.counts };
}
