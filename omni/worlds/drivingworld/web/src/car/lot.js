//the car park (the Park tasks C28 to C30): the driver's car turned off the street into a
// surface car park, crawling round its one-way lane and parking nose-in in a numbered space (no three.js here).
//
// A real lot from open map data (OpenStreetMap, ODbL: its outline and its aisles), its painted spaces laid out by the
// task (src/cardrive/park.py writes the spec, web/src/real/layers/lot.js draws it). The car's engine (src/traffic/sim.js)
// drives only on the roads, so once the car turns in at the lot's entrance it leaves the engine (v.offNet: 1 while its
// body still stands in its lane, then 2) and this module moves it: along the entry path, then round the lane, a loop,
// at a crawl; told to park, it drives on to that space and turns in nose first, then stands in P. A space with a car in
// it is refused, as a driver sees it is taken; a reserved or a disabled space is not (the world does not judge, the
// score does). The car never reverses (R only holds the car still, src/car/drive.js).
//
//const lot = createLot({ sim, drive });
//lot.set(spec) // { id, name, entry: { x, z, link }, enter: [[x, z]...], loop: [[x, z]...], crawlMph,
//// approachMph, laps, spaces: [{ n, x, z, mouth: [x, z], dir: [dx, dz], len, kind, taken }] }
//lot.step(dt) // each car update, before the car is drawn
//lot.handles(name) // a driver's command the lot takes while the car is in it
//lot.command(name, args) // park { space } or { side }, drive, stop, slow_down
//lot.state // where the car is in the lot, the space it is going to, parked in
//lot.set({ take: { space, path: [[x, z]...], car: { kind, colour, plate }, mph } })
//// (CA T15c) another car pulls into a free space during the call: it drives
//// along path, then turns in nose first; the space is taken from now on, and the driver's
//// target is cancelled if it was that space. The lot itself is left as it is (no reset).
export const LOT_CRAWL_MPH = 5, LOT_APPROACH_MPH = 7;
const MPH = 0.44704;
const ACCEL = 1.2, BRAKE = 2.0;         // m/s2 in the lot
const TURN_LEAD = 3.0;                  // metres before a space's middle the car starts its turn in
const SIDE_REACH = 9.0;                 // "park left": the first space on that side whose turn starts within this many metres
const CLEAR_LANE_M = 7.0;               // metres along its entry path after which the car's body has left the street's lane
const TAKER_MPH = 6;                    // (CA T15c) another car pulling into a space, its speed
const TAKER_HOLD_M = 9.0;               // (the driver's car waits in its lane while one pulls in this near it)

function cumOf(pts) { const c = [0]; for (let i = 1; i < pts.length; i++) c.push(c[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])); return c; }
function at(pts, cum, s) {
  const L = cum[cum.length - 1];
  s = Math.max(0, Math.min(L, s));
  let i = 1; while (i < cum.length - 1 && cum[i] < s) i++;
  const a = pts[i - 1], b = pts[i], seg = cum[i] - cum[i - 1] || 1e-9, u = (s - cum[i - 1]) / seg;
  const dx = (b[0] - a[0]) / seg, dz = (b[1] - a[1]) / seg;
  return [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, dx, dz];
}
// (a polyline's corners rounded: Chaikin's corner cutting, twice, the ends kept)
function smooth(pts, rounds = 2) {
  let p = pts;
  for (let r = 0; r < rounds; r++) {
    const q = [p[0]];
    for (let i = 0; i < p.length - 1; i++) {
      const a = p[i], b = p[i + 1];
      q.push([0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]], [0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]]);
    }
    q.push(p[p.length - 1]);
    p = q;
  }
  return p;
}
function cubic(p0, p1, p2, p3, n = 24) {
  const out = [];
  for (let k = 0; k <= n; k++) {
    const t = k / n, u = 1 - t;
    out.push([u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
      u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1]]);
  }
  return out;
}

export function createLot({ sim, drive }) {
  let L = null;          // the spec, worked out
  let S = null;          // the car in the lot: { phase, path, cum, s, v, want, lapS, laps, target, parked, log }
  const log = [];
  let takers = [];       // (CA T15c: the cars pulling into a space during the call; empty in every other task)

  function set(spec) {
    if (spec && spec.take && !spec.loop) return take(spec.take);
    takers = [];
    if (!spec) { L = null; S = null; return { ok: true, lot: null }; }
    // (the loop closed: its last point back to its first)
    const loop = spec.loop.map(p => [+p[0], +p[1]]);
    if (Math.hypot(loop[0][0] - loop[loop.length - 1][0], loop[0][1] - loop[loop.length - 1][1]) > 0.01) loop.push([...loop[0]]);
    const lp = smooth(loop, 2), lc = cumOf(lp), len = lc[lc.length - 1];
    // each space's turn-in point: its mouth's nearest place on the lane, and its side
    const spaces = (spec.spaces || []).map(q => {
      let best = 0, bd = Infinity;
      for (let s = 0; s < len; s += 0.25) { const p = at(lp, lc, s), d = Math.hypot(p[0] - q.mouth[0], p[1] - q.mouth[1]); if (d < bd) { bd = d; best = s; } }
      const p = at(lp, lc, best), side = (p[2] * (q.mouth[1] - p[1]) - p[3] * (q.mouth[0] - p[0])) > 0 ? "right" : "left";
      return { ...q, n: String(q.n), s: best, side, off: +bd.toFixed(2) };
    });
    L = { ...spec, lp, lc, len, spaces, crawl: (+spec.crawlMph || LOT_CRAWL_MPH) * MPH, approach: (+spec.approachMph || LOT_APPROACH_MPH) * MPH,
      laps: +spec.laps || 3, entry: { x: +spec.entry.x, z: +spec.entry.z, link: spec.entry.link == null ? null : String(spec.entry.link) } };
    S = { phase: "street", s: 0, v: 0, want: L.crawl, lapS: 0, laps: 0, target: null, parked: null, entered_t: null, turned_t: null };
    return { ok: true, lot: spec.id, spaces: spaces.map(q => ({ n: q.n, side: q.side, s: +q.s.toFixed(1), kind: q.kind, taken: !!q.taken })) };
  }

  const note = (ok, text) => { log.push({ t: +sim.time.toFixed(2), ok, text }); return { ok, note: text }; };
  const car = () => drive.car;

  //(CA T15c) another car takes a free space: along its path at TAKER_MPH, then nose first into the space,
  // stopping where the lot's parked cars stand (a fifth of a metre on from the space's middle). No random draw: the path,
  // the car and the moment are the task's.
  function take(t) {
    if (!L || !S) return { ok: false, note: "no car park is set" };
    const n = String(t.space ?? t.n ?? "");
    const q = L.spaces.find(x => x.n === n);
    if (!q) return note(false, `no space ${n} in this car park to take`);
    if (q.taken) return note(false, `space ${n} is taken already`);
    if ((S.phase === "turning" || S.phase === "parked") && S.target === n) return note(false, `the driver's car is ${S.phase === "parked" ? "parked in" : "turning into"} space ${n}`);
    const from = (t.path || []).map(p => [+p[0], +p[1]]);
    if (from.length < 2) return note(false, "a car taking a space needs a path of two points or more");
    const a = from[from.length - 2], b = from[from.length - 1], hl = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1, hx = (b[0] - a[0]) / hl, hz = (b[1] - a[1]) / hl;
    const end = [q.x + q.dir[0] * 0.2, q.z + q.dir[1] * 0.2];
    const turn = cubic(b, [b[0] + hx * 2.6, b[1] + hz * 2.6], [end[0] - q.dir[0] * 2.8, end[1] - q.dir[1] * 2.8], end, 28);
    const path = [...from.slice(0, -1), ...turn];
    q.taken = true;
    const cancelled = S.target === n;
    if (cancelled) { S.target = null; S.want = L.crawl; }
    takers.push({ n, path, cum: cumOf(path), s: 0, v: (+t.mph || TAKER_MPH) * MPH, top: (+t.mph || TAKER_MPH) * MPH, done: false,
      car: { kind: t.car?.kind || "sedan", colour: t.car?.colour || "#c9c6c8", plate: t.car?.plate ?? null }, mouth: q.mouth.map(Number), t0: +sim.time.toFixed(2) });
    log.push({ t: +sim.time.toFixed(2), ok: true, text: `a car pulls into space ${n}` + (cancelled ? `; the driver's car no longer heads for it` : "") });
    return { ok: true, note: `a car pulls into space ${n}`, cancelled };
  }

  function stepTakers(dt) {
    for (const k of takers) {
      if (k.done) continue;
      const len = k.cum[k.cum.length - 1], left = len - k.s;
      const w = Math.min(k.top, Math.sqrt(Math.max(0, 2 * BRAKE * left)));
      k.v = k.v < w ? Math.min(w, k.v + ACCEL * dt) : Math.max(w, k.v - BRAKE * dt);
      k.s = Math.min(len, k.s + k.v * dt);
      if (len - k.s <= 0.05 || (k.v < 0.02 && len - k.s < 0.3)) { k.s = len; k.v = 0; k.done = true; log.push({ t: +sim.time.toFixed(2), ok: true, text: `the other car is parked in space ${k.n}` }); }
    }
  }

  // (the driver's car waits while another pulls in near it)
  function held(v) {
    for (const k of takers) if (!k.done && Math.hypot(v.x - k.mouth[0], v.z - k.mouth[1]) < TAKER_HOLD_M) return true;
    return false;
  }

  // (where the car is going round the lane, metres from the loop's start, laps counted)
  function aheadOf(q) { let d = q.s - TURN_LEAD - S.lapS; if (d < -0.01) d += L.len; return d; }

  function handles(name) {
    return !!(L && S && S.phase !== "street" && ["park", "drive", "stop", "slow_down", "turn", "change_lane", "pull_over", "take_exit", "emergency_stop"].includes(name));
  }

  function command(name, args = {}) {
    if (!handles(name)) return drive.command(name, args);
    const v = car(), c = v.ego;
    if (S.phase === "parked") {
      if (name === "drive") return note(false, `the car is parked in space ${S.parked}; stay parked`);
      return note(true, `parked in space ${S.parked}`);
    }
    switch (name) {
      case "park": {
        if (S.phase === "turning") return note(false, `already turning into space ${S.target}`);
        let q = null;
        if (args.space != null && String(args.space).trim() !== "") {
          const want = String(args.space).replace(/^\s*(space|spot|bay|number|no\.?|#)\s*/i, "").trim().toUpperCase();
          q = L.spaces.find(x => x.n.toUpperCase() === want);
          if (!q) return note(false, `there is no space ${args.space} in this car park (the spaces are numbered on their posts)`);
        } else if (args.side === "left" || args.side === "right" || args.direction === "left" || args.direction === "right") {
          const side = args.side || args.direction;
          const near = L.spaces.filter(x => x.side === side).map(x => ({ x, d: aheadOf(x) })).filter(o => o.d >= 0 && o.d <= SIDE_REACH).sort((a, b) => a.d - b.d);
          if (!near.length) return note(false, `no space starts on the ${side} just here: drive on and try again`);
          q = near[0].x;
        } else return note(false, "in the car park, park with the space's number (park space 12), or park left or right for the space beside you");
        if (q.taken) return note(false, `a car is parked in space ${q.n}`);
        S.target = q.n; S.want = L.crawl; c.parkWhenStopped = false;
        return note(true, `driving on to space ${q.n} on the ${q.side} to park there`);
      }
      case "drive": case "slow_down": S.want = L.crawl; return note(true, `crawling round the car park at ${Math.round(L.crawl / MPH)} mph`);
      case "stop": case "emergency_stop": S.want = 0; return note(true, "stopping in the car park's lane");
      default: return note(false, "in the car park the car only goes round its lane: park with a space's number, or left or right");
    }
  }

  function pose(v, x, z, dx, dz, speed) {
    v.x = x; v.z = z; const n = Math.hypot(dx, dz) || 1; v.dx = dx / n; v.dz = dz / n; v.v = speed; v.acc = 0;
  }

  // the car on the street: slowing for the entrance, and turning in there
  function onStreet(v) {
    const d = Math.hypot(v.x - L.entry.x, v.z - L.entry.z);
    const ahead = (L.entry.x - v.x) * v.dx + (L.entry.z - v.z) * v.dz;
    if (d < 60 && ahead > -2) {
      v.top = Math.min(v.top, L.approach);   // (eased off for the entrance, as a driver looking for it)
      // (and over to the lane by the car park's side, one lane at a time at safe gaps, as a driver turning in does)
      if (!v.turn && v.e && v.e.lanes) {
        const side = (L.entry.side || "left") === "left" ? v.e.lanes.length - 1 : 0;
        if (v.wantLane !== side && S.laneOn !== v.e) { S.laneOn = v.e; v.ego.lane = side; v.wantLane = side; sim.replan?.(v); }
      }
    }
    const onLink = L.entry.link == null || String(v.turn ? v.turn.to.id : v.e.id) === L.entry.link;
    if (onLink && !v.turn && Math.abs(ahead) < 1.2 && d < 22) {
      // (in at the entrance: from where the car stands, a short way on along its heading, then the entry path)
      const lead = [v.x + v.dx * 2.5, v.z + v.dz * 2.5];
      const pts = smooth([[v.x, v.z], lead, ...L.enter.map(p => [+p[0], +p[1]]), [L.lp[0][0], L.lp[0][1]]], 2);
      S.path = pts; S.cum = cumOf(pts); S.ps = 0; S.v = Math.max(v.v, 1.0);
      S.phase = "entering"; S.entered_t = +sim.time.toFixed(2);
      v.offNet = 1; v.next = null; v.turn = null;
      log.push({ t: S.entered_t, ok: true, text: `turned in at the ${L.name || "car park"}'s entrance` });
    }
  }

  function speedTo(want, dt, stopIn = Infinity) {
    let w = want;
    if (Number.isFinite(stopIn)) w = Math.min(w, Math.sqrt(Math.max(0, 2 * BRAKE * stopIn)));
    S.v = S.v < w ? Math.min(w, S.v + ACCEL * dt) : Math.max(w, S.v - BRAKE * dt);
    return S.v;
  }

  function step(dt) {
    if (!L || !S) return;
    if (takers.length && dt > 0) stepTakers(dt);
    const v = car();
    if (!v || v.gone) return;
    if (S.phase === "street") { onStreet(v); return; }
    if (dt <= 0) return;
    if (S.phase === "entering") {
      const len = S.cum[S.cum.length - 1];
      S.ps += speedTo(Math.min(S.want || L.crawl, L.crawl), dt) * dt;
      const p = at(S.path, S.cum, S.ps);
      pose(v, p[0], p[1], p[2], p[3], S.v);
      if (v.offNet === 1 && S.ps >= CLEAR_LANE_M) { sim.leaveEdge?.(v); v.offNet = 2; }
      if (S.ps >= len - 1e-6) { S.phase = "loop"; S.lapS = 0; }
      return;
    }
    if (S.phase === "loop") {
      const q = S.target ? L.spaces.find(x => x.n === S.target) : null;
      const to = q ? aheadOf(q) : Infinity;
      const ds = speedTo(takers.length && held(v) ? 0 : S.want, dt) * dt;
      if (q && to <= ds + 1e-6) {
        // (the turn in: from the lane, nose first into the space, its middle the car's end)
        const p = at(L.lp, L.lc, q.s - TURN_LEAD), end = [q.x, q.z], dir = q.dir;
        const pts = cubic([p[0], p[1]], [p[0] + p[2] * 2.6, p[1] + p[3] * 2.6], [end[0] - dir[0] * 2.8, end[1] - dir[1] * 2.8], end, 28);
        S.path = pts; S.cum = cumOf(pts); S.ps = 0; S.phase = "turning"; S.turned_t = +sim.time.toFixed(2);
        S.lapS = q.s - TURN_LEAD;
        log.push({ t: S.turned_t, ok: true, text: `turning into space ${q.n}` });
        return;
      }
      S.lapS += ds;
      if (S.lapS >= L.len) { S.lapS -= L.len; S.laps++; log.push({ t: +sim.time.toFixed(2), ok: true, text: `round the car park ${S.laps} time${S.laps > 1 ? "s" : ""}` }); }
      if (S.laps >= L.laps) { S.want = 0; S.phase = "done"; }
      const p = at(L.lp, L.lc, S.lapS);
      pose(v, p[0], p[1], p[2], p[3], S.v);
      return;
    }
    if (S.phase === "turning") {
      const len = S.cum[S.cum.length - 1];
      S.ps += speedTo(Math.min(L.crawl, 1.6), dt, len - S.ps) * dt;
      const p = at(S.path, S.cum, Math.min(S.ps, len));
      pose(v, p[0], p[1], p[2], p[3], S.v);
      if (S.ps >= len - 0.05 || (S.v < 0.02 && len - S.ps < 0.3)) {
        pose(v, p[0], p[1], p[2], p[3], 0);
        S.phase = "parked"; S.parked = S.target; S.v = 0;
        const c = v.ego; c.parked = true; c.gear = "P"; c.parkWhenStopped = false; c.stopAt = null;
        log.push({ t: +sim.time.toFixed(2), ok: true, text: `parked in space ${S.parked}` });
      }
      return;
    }
    if (S.phase === "done") { const p = at(L.lp, L.lc, S.lapS); speedTo(0, dt); pose(v, p[0], p[1], p[2], p[3], S.v); }
  }

  function state() {
    if (!L || !S) return null;
    const q = S.target ? L.spaces.find(x => x.n === S.target) : null;
    return { id: L.id, name: L.name || null, phase: S.phase, inLot: S.phase !== "street", laps: S.laps, lapM: +S.lapS.toFixed(1), loopM: +L.len.toFixed(1),
      target: S.target, targetAheadM: q && S.phase === "loop" ? +aheadOf(q).toFixed(1) : null, parked: S.parked, entered_t: S.entered_t, turned_t: S.turned_t,
      speedMph: +(S.v / MPH).toFixed(1),
      //(CA T15c: the cars pulling into a space, where each is now; only once one has)
      ...(takers.length ? { takers: takers.map(k => { const p = at(k.path, k.cum, k.s); return { n: k.n, x: +p[0].toFixed(2), z: +p[1].toFixed(2),
        dx: +p[2].toFixed(4), dz: +p[3].toFixed(4), moving: !k.done, car: k.car }; }) } : {}) };
  }
  // (the driver's text in the lot: where he is, and what he asked for)
  function text() {
    const st = state();
    if (!st || !st.inLot) return "";
    if (st.phase === "parked") return `You are parked in space ${st.parked} of the car park.`;
    if (st.phase === "done") return "You have gone round the car park and stopped in its lane.";
    return `You are in the car park, going round its one-way lane at a crawl; the spaces are numbered on posts at their heads.`
      + (st.target ? ` You asked to park in space ${st.target}.` : " Press park with a space's number to park there.");
  }
  return { set, step, handles, command, state, text, log, get spec() { return L; } };
}
