// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/signals.js; adapted for California (below).
// The Bay Area's traffic signals: a plan for every signalled junction of the road network (src/real/roadnet.js, the
// build's network blocks), and one clock for every junction, shared by the traffic, the crowd and the signal heads.
// A junction's state is a pure function of time, so any layer and any test asks "what does junction n show at time t"
// and gets the same answer, and a replay shows the same lights. No visuals of its own.
//
// Real timings are not open data, so the plan is a stated assumption (with its
// sources), SIGNAL_PLAN:
//- the cycle by the biggest road there: 60 s where only local streets meet (SFMTA ran Sunset Boulevard at 60 to 75
//s), 90 s on an arterial (primary, secondary), 120 s on an expressway (a trunk road; ours);
//- one phase per road meeting there (its approaches grouped by the build: the road's name), the major road first
//and greenest: two roads 60 and 40 percent of the green time where one outranks the other, else half each; three
//or more, the major 40 percent and the rest alike; a road over a crossing of its own 65 percent and the walk
//35; 2 s of all red after every green;
//- each green ends with its yellow, California's MUTCD minimum (2014 revision, Table 4D-102) for the approach's
//speed: with no speed survey, the table is read at the posted speed plus 7 mph (plus 10 at 25 mph and below);
//the table runs from 3.0 s at a table speed of 25 mph to 5.8 s at 65 mph (1 s of reaction and 10 ft/s2 of
//braking), so a street posted 25 mph has 3.6 s and a road posted 65 mph 6.3 s;
//- a walk across a road during the greens of the roads that do not cross it, its flashing don't walk for the
//crossing's width at 3.0 ft/s in San Francisco (SFMTA since 2018) and 3.5 ft/s elsewhere (California MUTCD
//4E.06), at least 5 s, ending as the crossed road's own green begins; the steady walk at least 7 s, or as little
//as the MUTCD's 4 s where the window would otherwise cut the clearance short (the clearance is never cut);
//- a green wave: each junction's cycle is offset by how far along its major road it lies, at that road's posted
//speed, so a car going with it meets one green after another.
// The day: the clock starts at 17:00 on a weekday (SIM_DAY), NYC World's late afternoon.
//
//actions: now, hour, light(node, group, t?) -> { go, amber, remaining } | null (reused: read it at once),
//state(node, t?), zebra(slot, t?) -> { controlled, walk, flash, remaining, walkLeft } (fresh),
//mayCross(slot, seconds), plan(node), signalled (the nodes with a plan in the window)
export const SIGNAL_PLAN = Object.freeze({
  cycles: Object.freeze({ local: 60, arterial: 90, expressway: 120 }),
  allRed: 2,
  splits: Object.freeze({ walkOnly: [0.65, 0.35], unequal: [0.6, 0.4], major3: 0.4 }),
  walkSF: 0.9144, walk: 1.0668, // m/s: 3.0 ft/s (SFMTA) and 3.5 ft/s (California MUTCD)
  flashMin: 5, walkMin: 7, walkShort: 4, // s: the steady walk's least, and the least the MUTCD allows (4E.06)
});
export const SIM_DAY = Object.freeze({ startHour: 17, weekday: true });
const MPH = 0.44704, FT = 0.3048;

const mod = (a, m) => ((a % m) + m) % m;

// California's MUTCD minimum yellow (2014, Table 4D-102) for an approach posted at `mph`: the table's speed is the
// posted one plus 7 mph (plus 10 at 25 mph and below) where there is no speed survey; the table is 1 s of reaction and
// a stop at 10 ft/s2 from that speed (3.0 s at 25 mph, 5.8 s at 65 mph), rounded to a tenth, never under 3 s
export function yellowFor(mph) {
  const v = mph + (mph <= 25 ? 10 : 7);
  return Math.max(3.0, Math.round((1 + (v * MPH / FT) / 20) * 10) / 10);
}
// the cycle by the biggest road at the junction (the build's rank: 8 a trunk road, 5 and 6 the arterials)
export function cycleFor(node) {
  const top = Math.max(0, ...node.groups.map(g => g.rank));
  return top >= 8 ? SIGNAL_PLAN.cycles.expressway : top >= 5 ? SIGNAL_PLAN.cycles.arterial : SIGNAL_PLAN.cycles.local;
}

// one junction's plan: its phases in cycle order (group key, or null for the walk-only phase) with their greens and
// yellows, the green wave's offset, and each of its zebras' walk window in cycle seconds
export function planFor(node, zebras) {
  const { allRed, splits } = SIGNAL_PLAN;
  const groups = node.groups;
  if (node.control !== "signal" || !groups.length) return null;
  const cycle = cycleFor(node);
  const keys = groups.length === 1 ? [groups[0].key, null] : groups.map(g => g.key);
  const n = keys.length, avail = cycle - n * allRed;
  let share;
  if (groups.length === 1) share = splits.walkOnly;
  else if (groups.length === 2) share = groups[0].rank > groups[1].rank ? splits.unequal : [0.5, 0.5];
  else if (groups.every(g => g.rank === groups[0].rank)) share = groups.map(() => 1 / n);
  else share = [splits.major3, ...groups.slice(1).map(() => (1 - splits.major3) / (n - 1))];
  const phases = [];
  let at = 0;
  for (let i = 0; i < n; i++) {
    const g = Math.round(avail * share[i] * 2) / 2, grp = groups.find(q => q.key === keys[i]);
    phases.push({ group: keys[i], start: at, green: g, amber: grp ? yellowFor(grp.mph || 25) : 0 });
    at += g + allRed;
  }
  const major = groups[0];
  const wave = major.wave || major.dir;
  const speed = Math.max(5, (major.mph || 25) * MPH);
  const offset = mod((node.x * wave[0] + node.z * wave[1]) / speed, cycle);
  const walkSpeed = node.city === "San Francisco" ? SIGNAL_PLAN.walkSF : SIGNAL_PLAN.walk;
  const windows = new Map();
  for (const slot of node.zebras) {
    const z = zebras[slot];
    if (!z || !z.across) continue;
    const own = keys.includes(z.across);
    // the phases a walker may cross in: every green but the crossed road's own; across a road that only leaves the
    // junction, the greens of the roads that run along the walk (NYC World's)
    const walkOk = keys.map(k => {
      if (own) return k !== z.across;
      if (k === null) return true;
      const gd = groups.find(q => q.key === k)?.dir;
      return !!(gd && z.dir && Math.abs(gd[0] * z.dir[0] + gd[1] * z.dir[1]) < 0.6);
    });
    if (!walkOk.some(Boolean)) continue;
    if (walkOk.every(Boolean)) { windows.set(slot, { start: 0, end: cycle, flash: 0, always: true }); continue; }
    const first = walkOk.findIndex((ok, i) => ok && !walkOk[(i - 1 + n) % n]);
    let last = first;
    while (walkOk[(last + 1) % n] && (last + 1) % n !== first) last = (last + 1) % n;
    const start = phases[first].start;
    const nextStart = phases[(last + 1) % n].start;
    const end = nextStart > start ? nextStart : nextStart + cycle;
    const len = end - start;
    // the clearance the width needs; the walk left 7 s where that fits, else down to 4 s (never the clearance cut)
    const need = Math.max(SIGNAL_PLAN.flashMin, Math.ceil((z.width || 10) / walkSpeed));
    const flash = Math.min(need, len - SIGNAL_PLAN.walkShort);
    windows.set(slot, { start, end, flash, always: false });
  }
  return { node: node.id, cycle, phases, offset, windows, walkSpeed };
}

// one clock for every junction; plans are made as junctions come into the window (sync(net)) and kept
export function createSignalClock() {
  const plans = new Map(), zebraPlan = new Map();
  const seen = new Set();
  let time = 0;
  const answer = { go: false, amber: false, remaining: 0 };
  function sync(net) {
    for (const node of net.nodes) {
      if (seen.has(node.id)) continue;
      seen.add(node.id);
      const p = planFor(node, net.zebras);
      if (!p) continue;
      plans.set(node.id, p);
      for (const slot of p.windows.keys()) zebraPlan.set(slot, p);
    }
  }
  function stateAt(p, t) {
    const c = mod(t - p.offset, p.cycle);
    for (const ph of p.phases) {
      if (c >= ph.start && c < ph.start + ph.green) return { phase: ph, green: ph.group, remaining: ph.start + ph.green - c, c };
    }
    return { phase: null, green: undefined, remaining: 0, c };
  }
  function light(node, group, t = time) {
    const p = plans.get(node);
    if (!p) return null;
    const s = stateAt(p, t);
    answer.go = s.green === group;
    answer.amber = answer.go && s.remaining <= s.phase.amber;
    answer.remaining = answer.go ? s.remaining : 0;
    return answer;
  }
  function zebra(slot, t = time) {
    const p = zebraPlan.get(slot);
    if (!p) return { controlled: false, walk: true, flash: false, remaining: Infinity, walkLeft: Infinity };
    const w = p.windows.get(slot);
    if (w.always) return { controlled: true, walk: true, flash: false, remaining: Infinity, walkLeft: Infinity };
    const c = mod(t - p.offset, p.cycle);
    const cc = c < w.start ? c + p.cycle : c;
    if (cc >= w.start && cc < w.end) {
      const left = w.end - cc;
      return { controlled: true, walk: left > w.flash, flash: left <= w.flash, remaining: left, walkLeft: Math.max(0, left - w.flash) };
    }
    return { controlled: true, walk: false, flash: false, remaining: 0, walkLeft: 0 };
  }
  return {
    plans, light, zebra, sync,
    state: (node, t = time) => {
      const p = plans.get(node);
      if (!p) return null;
      const s = stateAt(p, t);
      return { phase: s.phase ? p.phases.indexOf(s.phase) : -1, green: s.green ?? null, remaining: +s.remaining.toFixed(2),
        amber: s.green !== undefined && s.remaining <= s.phase.amber };
    },
    mayCross: (slot, seconds) => { const z = zebra(slot); return z.walk && z.remaining >= seconds; },
    get time() { return time; },
    advance(dt) { time += dt; },
  };
}

export const signalsLayer = {
  id: "signals",
  needs: ["roadnet"],
  label: "traffic signals (timing)",
  async build({ layers }) {
    const roads = layers.get("roadnet").actions;
    const clock = createSignalClock();
    let version = -1;
    const sync = () => { if (roads.version() !== version) { version = roads.version(); clock.sync(roads.net()); } };
    sync();
    //(the driving pilot: a task sets its own part of the day, act ["signals", "start_hour", h]; the dashcam's
    //stamp, the car's screen clock and the arrival times all read this hour; SIM_DAY's 17:00 stays the default)
    let startHour = SIM_DAY.startHour;
    const hour = () => (startHour + clock.time / 3600) % 24;
    const inWindow = () => roads.net().nodes.filter(n => clock.plans.has(n.id)).map(n => n.id);
    return {
      actions: {
        now: () => clock.time,
        hour,
        start_hour: h => { const v = Number(h); if (!Number.isFinite(v)) return { ok: false, note: "an hour, 0 to 24" };
          startHour = ((v % 24) + 24) % 24; return { ok: true, hour: +hour().toFixed(3) }; },
        light: (node, group, t) => clock.light(+node, group, t),
        state: (node, t) => clock.state(+node, t),
        zebra: (slot, t) => clock.zebra(+slot, t),
        mayCross: (slot, seconds) => clock.mayCross(+slot, +seconds),
        plan: node => { const p = clock.plans.get(+node); return p ? { ...p, windows: Object.fromEntries(p.windows) } : null; },
        signalled: inWindow,
        sync,
      },
      report: () => ({ junctions: roads.net().nodes.length, signalled: inWindow().length, planned: clock.plans.size,
        time: Math.round(clock.time * 10) / 10, hour: +hour().toFixed(3) }),
      update(dt) { sync(); clock.advance(dt); },
      dispose() {},
    };
  },
};
