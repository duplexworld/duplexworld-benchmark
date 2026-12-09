// Copied from NYC World, tag N14-lane-change-fix (commit d3aec2f), web/tests/traffic-truth.js; adapted for California
// (C08): two vehicles on one level are those both on the ground, or the upper one's
// floor below the lower one's roof (C07's rule, the soak's and the page tests', by the heights the vehicles are drawn
// at), where NYC World's Midtown has one viaduct and a 2 m test; and for speed at 300 vehicles, the vehicles kept in a
//16 m grid, who moves near a point cached for the look, and stuckNow for the diagnosis; N14's map of the overlaps
// (mapOf) left out. The judging is N14's.
//
// The traffic's own truth for the tests: two vehicles' footprints overlapping, and vehicles standing stuck with nothing
// to wait for, judged from what is drawn (each vehicle's footprint: its centre, heading, length and width) and from the
// map (the road network's links and junctions and the signal plan's lights), never from what the engine says it waits
// for. Seam 1 (the page, the crowd on) and Seam 2 (the soak, headless) both use it; no three.js.
//
//const check = trafficCheck({ links, nodes, light, crossingBusy });
//check.look(t, cars, people); // every look: cars as the page's sample records them, people as { x, z }
//check.result // { looks, vehicles (a look, on average), overlaps, overlapPairs, pairs, stuck,
//stuckList } (lists: the first 8)
//
// links: id -> { to, sStop, cwIn, cwOut } (the network's links, `L<index>`); nodes: id -> { x, z }; light(link, t):
// true when that link's light is red or amber now (or null with no signal); crossingBusy(slot): someone on that zebra.
// A car: { id, kind, x, z, y, dx, dz, length, width, height, ground, speed, link, along, turning, next, stop }.

export const STUCK_S = 120;   // seconds standing still before a vehicle is stuck
const STILL_M = 0.2;          // moved less than this since it stopped: standing still
const MOVING = 0.1;           // m/s: moving (a queue crawling behind a full street ahead moves)
const SHIFTED = 0.05;         // metres since the last look: moving too (a car backing up to let another by)
const AHEAD = 10;             // metres ahead of a front where what stands there is what it waits behind
const AT_LINE = 8;            // metres from its stop line: a vehicle waiting at its line
const BOX = 40;               // metres round a junction where what moves through it is what a vehicle at the line waits for

// do two footprints overlap? (separating axes on their two headings; touching edges do not overlap)
export function overlap(a, b) {
  const axes = [[a.dx, a.dz], [-a.dz, a.dx], [b.dx, b.dz], [-b.dz, b.dx]], dx = b.x - a.x, dz = b.z - a.z;
  for (const [ux, uz] of axes) {
    const ra = Math.abs(a.dx * ux + a.dz * uz) * a.length / 2 + Math.abs(-a.dz * ux + a.dx * uz) * a.width / 2;
    const rb = Math.abs(b.dx * ux + b.dz * uz) * b.length / 2 + Math.abs(-b.dz * ux + b.dx * uz) * b.width / 2;
    if (Math.abs(dx * ux + dz * uz) >= ra + rb - 1e-6) return false;
  }
  return true;
}

// C08: on one level: both on the ground, or the upper one's floor below the lower one's roof (C07's rule); a record
// without heights (a hand-made case) is on the ground
export function oneLevel(a, b) {
  if ((a.ground ?? true) && (b.ground ?? true)) return true;
  const ya = a.y ?? 0, yb = b.y ?? 0;
  return Math.abs(ya - yb) < ((ya < yb ? a.height : b.height) ?? 2);
}

// the strip ahead of a vehicle's front (its width and a metre either side: a car half across from the next lane is in
// front of it too), as a footprint
function aheadOf(c, reach = AHEAD) {
  const f = c.length / 2 + reach / 2;
  return { x: c.x + c.dx * f, z: c.z + c.dz * f, y: c.y, ground: c.ground, height: c.height, dx: c.dx, dz: c.dz, length: reach, width: c.width + 2 };
}

export function trafficCheck({ links, nodes, light, crossingBusy = () => false }) {
  const still = new Map();      // id -> { x, z, t } where it stopped
  let last = new Map();         // id -> [x, z] at the last look (moving: going, or seen to move since then, backing too)
  const pairs = new Map();      // "a-b" -> { first, looks, a, b }
  const stuck = new Map();      // id -> the first look it was stuck with nothing to wait for
  let looks = 0, overlaps = 0, seen = 0;
  const now = new Set();        // (C08: the ids stuck at the last look)

  function look(t, cars, people = []) {
    looks++; seen += cars.length;
    const moving = c => { const p = last.get(c.id); return c.speed > MOVING || (!!p && Math.hypot(p[0] - c.x, p[1] - c.z) > SHIFTED); };
    // (C08: the vehicles in 16 m cells, so a look over 300 of them stays quick)
    const cells = new Map(), cellOf = (x, z) => Math.floor(x / 16) * 100003 + Math.floor(z / 16);
    for (const c of cars) { const k = cellOf(c.x, c.z); let l = cells.get(k); if (!l) cells.set(k, l = []); l.push(c); }
    const around = (x, z, f) => {
      const ci = Math.floor(x / 16), ck = Math.floor(z / 16);
      for (let di = -1; di <= 1; di++) for (let dk = -1; dk <= 1; dk++) for (const o of cells.get((ci + di) * 100003 + ck + dk) || []) if (f(o)) return true;
      return false;
    };
    // footprints that overlap, on the same level (a viaduct over a street is not an overlap)
    for (const a of cars) around(a.x, a.z, b => {
      if (b.id <= a.id || Math.abs(a.x - b.x) > 14 || Math.abs(a.z - b.z) > 14 || !oneLevel(a, b) || !overlap(a, b)) return false;
      overlaps++;
      const key = `${a.id}-${b.id}`;
      const p = pairs.get(key);
      if (p) p.looks++; else pairs.set(key, { first: t, looks: 1, a: brief(a), b: brief(b) });
      return false;
    });
    // standing still since when
    for (const c of cars) {
      const s = still.get(c.id);
      if (!s || Math.hypot(s.x - c.x, s.z - c.z) > STILL_M) still.set(c.id, { x: c.x, z: c.z, t });
    }
    // what each vehicle may be waiting for, the least set that holds (a chain of waits ends in a reason, never in a loop):
    // moving; at its line on a red or amber; a bus at a stop; someone in front of it or on the crossing it waits at;
    // a vehicle in front of it (within AHEAD) that has a reason; at its line on a green, something moving through the
    // junction or a vehicle with a reason on the first stretch of the link it goes on to
    const ok = new Set();
    const near = (c, o, r) => Math.abs(c.x - o.x) < r && Math.abs(c.z - o.z) < r;
    const atLine = new Map();
    for (const c of cars) {
      if (moving(c) || c.stop != null) { ok.add(c.id); continue; }
      const L = c.turning ? null : links[c.link];
      const toLine = L ? L.sStop - (c.along + c.length / 2) : Infinity;
      if (L && toLine < AT_LINE && toLine > -c.length) {
        atLine.set(c.id, L);
        if (light(c.link, t) === true) { ok.add(c.id); continue; }
        if (crossingBusy(L.cwIn) || (c.next && crossingBusy(links[c.next]?.cwOut))) { ok.add(c.id); continue; }
      }
      if (c.turning && c.link && crossingBusy(links[c.link]?.cwOut)) { ok.add(c.id); continue; }
      const zone = aheadOf(c, 6);
      if (people.some(p => near(zone, p, 8) && overlap(zone, { x: p.x, z: p.z, dx: 1, dz: 0, length: 0.6, width: 0.6 }))) ok.add(c.id);
    }
    // (C08: node -> whether anything moves within BOX of it; a moving vehicle has its reason from the first, so this
    // holds for every pass)
    const movingNear = new Map();
    for (let changed = true; changed;) {
      changed = false;
      for (const c of cars) {
        if (ok.has(c.id)) continue;
        const zone = aheadOf(c);
        let why = around(zone.x, zone.z, o => o !== c && ok.has(o.id) && near(zone, o, 16) && oneLevel(zone, o) && overlap(zone, o));
        const L = atLine.get(c.id);
        if (!why && L) {
          const n = nodes[L.to];
          // (c itself stands, so it is never what moves there)
          if (n && !movingNear.has(L.to)) movingNear.set(L.to, cars.some(o => ok.has(o.id) && moving(o) && Math.hypot(o.x - n.x, o.z - n.z) < BOX));
          why = !!n && movingNear.get(L.to);
          why ||= !!c.next && cars.some(o => o !== c && ok.has(o.id) && o.link === c.next && !o.turning && o.along < 30);
        }
        if (why) { ok.add(c.id); changed = true; }
      }
    }
    now.clear();
    for (const c of cars) {
      const s = still.get(c.id);
      if (t - s.t >= STUCK_S && !ok.has(c.id)) { now.add(c.id); if (!stuck.has(c.id)) stuck.set(c.id, { t, still: +(t - s.t).toFixed(1), ...brief(c) }); }
    }
    last = new Map(cars.map(c => [c.id, [c.x, c.z]]));
  }

  const brief = c => ({ id: c.id, kind: c.kind, link: c.link, lane: c.lane, along: c.along, turning: c.turning ?? null,
    speed: c.speed, waits: c.waitingFor, x: c.x, z: c.z });

  return {
    look,
    // C08: the ids stuck at the last look
    stuckNow: () => now,
    result: () => ({ looks, vehicles: looks ? seen / looks : 0, overlaps, overlapPairs: pairs.size, pairs: [...pairs.values()].slice(0, 8),
      stuck: stuck.size, stuckList: [...stuck.values()].slice(0, 8) }),
  };
}
