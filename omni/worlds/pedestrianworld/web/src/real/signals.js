// the real Midtown's traffic signals: a plan for every signalled junction of the road network
// (public/real/network.json, src/city3d/network.py), and one clock for every junction, shared by the traffic, the
// crowd and the signal heads. It has no visuals of its own. A junction's
// state is a pure function of time, so any layer and any test asks "what does junction n show at time t" and gets the
// same answer, and a replay shows the same lights.
//
// Real timings are not in the open data, so the plan is a stated assumption (written in ,
// Notes), SIGNAL_PLAN:
//- a 90 s cycle, as Manhattan's signals run;
//- one phase per road meeting there (its approaches grouped by the build: the road's name without E or W), the
//major road (the avenue) first and greenest: two roads 52 s and 34 s, three roads (Broadway's bow ties) 36, 24
//and 24 s, a road over a crossing of its own 58 s and the walk 28 s; 2 s of all red after every green, and the
//last 3 s of a green amber;
//- a walk across a road during the greens of the roads that do not cross it (with each green), its flashing
//don't walk for the crossing's width at 3.5 ft/s (MUTCD 4E.06, at least 5 s, leaving at least 7 s of walk), up to
//the moment that road's own green begins;
//- a green wave: each junction's cycle is offset by how far along the major road's way it lies, at 10 m/s (about
//22 mph, under the city's 25 mph), so a car going with the avenue meets one green after another.
// The day: the clock starts at 17:00 on a weekday (SIM_DAY), the late-afternoon sun the city is lit by; the bus lanes'
// hours are read at that hour.
//
//actions: now, hour, light(node, group, t?) -> { go, amber, remaining } | null (reused: read it at once),
//state(node, t?) -> { phase, green, remaining, amber } | null (fresh), zebra(slot, t?) -> { controlled, walk,
//flash, remaining (of walk and flash), walkLeft (of the steady walk) } (fresh), mayCross(slot, seconds) (may a walker start across now, needing that long),
//plan(node) (its phases, offset and zebra windows), signalled (the nodes with a plan)
export const SIGNAL_PLAN = Object.freeze({
  cycle: 90, allRed: 2, amber: 3,
  greens: Object.freeze({ 1: [58, 28], 2: [52, 34], 3: [36, 24, 24] }),
  walkSpeed: 1.07, flashMin: 5, walkMin: 7, waveSpeed: 10,
});
export const SIM_DAY = Object.freeze({ startHour: 17, weekday: true });

const mod = (a, m) => ((a % m) + m) % m;

// one junction's plan: its phases in cycle order (group key, or null for the walk-only phase), the green wave's
// offset (along its major road, or uptown: network.json's, from config/world.yaml city3d.grid_deg), and each of its
// zebras' walk window in cycle seconds
export function planFor(node, zebras, uptown) {
  const { cycle, allRed, greens } = SIGNAL_PLAN;
  const groups = node.groups;
  if (node.control !== "signal" || !groups.length) return null;
  const keys = groups.length === 1 ? [groups[0].key, null] : groups.map(g => g.key);
  const n = keys.length;
  const g = greens[groups.length] || Array.from({ length: n }, () => (cycle - n * allRed) / n);
  const phases = [];
  let at = 0;
  for (let i = 0; i < n; i++) { phases.push({ group: keys[i], start: at, green: g[i] }); at += g[i] + allRed; }
  const wave = groups[0].wave || uptown;
  const offset = mod((node.x * wave[0] + node.z * wave[1]) / SIGNAL_PLAN.waveSpeed, cycle);
  const windows = new Map();
  for (const slot of node.zebras) {
    const z = zebras[slot];
    if (!z || !z.across) continue;
    const own = keys.includes(z.across);
    // the phases a walker may cross in: every green but the crossed road's own; across a road that only leaves the
    // junction, the greens of the roads that run along the walk (across the crossed road's line)
    const walkOk = keys.map(k => {
      if (own) return k !== z.across;
      if (k === null) return true;
      const gd = groups.find(q => q.key === k)?.dir;
      return !!(gd && z.dir && Math.abs(gd[0] * z.dir[0] + gd[1] * z.dir[1]) < 0.6);
    });
    if (!walkOk.some(Boolean)) continue;
    if (walkOk.every(Boolean)) { windows.set(slot, { start: 0, end: cycle, flash: 0, always: true }); continue; }
    // the run of walk phases (cyclic): from the first one's green to the next other phase's green
    let first = walkOk.findIndex((ok, i) => ok && !walkOk[(i - 1 + n) % n]);
    let last = first;
    while (walkOk[(last + 1) % n] && (last + 1) % n !== first) last = (last + 1) % n;
    const start = phases[first].start;
    const nextStart = phases[(last + 1) % n].start;
    const end = nextStart > start ? nextStart : nextStart + cycle;
    const len = end - start;
    const flash = Math.max(SIGNAL_PLAN.flashMin, Math.min(len - SIGNAL_PLAN.walkMin, Math.ceil((z.width || 10) / SIGNAL_PLAN.walkSpeed)));
    windows.set(slot, { start, end, flash, always: false });
  }
  return { node: node.id, phases, offset, windows };
}

// a road's own signalled crossing a few metres before a junction, the link between them too short for a vehicle to
// wait on (under SHORT_LINK from its start to its stop line), keeps that junction's time for the road, as one
// controller runs two signals that close: the crossing's green ends as the junction's green for the road does, so a
// car the crossing lets go goes on through the junction. Before, W 43rd St's crossing just west of 7th Avenue was green
// exactly while the junction was red for W 43rd St, and the cars it let go had nowhere to stand.
const SHORT_LINK = 7;
function keepTime(plans, edges) {
  for (const f of edges) {
    const y = plans.get(f.from), x = plans.get(f.to);
    if (!y || !x || f.sStop - f.sIn > SHORT_LINK || y.phases.filter(p => p.group !== null).length !== 1) continue;
    const gy = y.phases.find(p => p.group === f.axis), gx = x.phases.find(p => p.group === f.axis);
    if (gy && gx) y.offset = mod(x.offset + gx.start + gx.green - gy.start - gy.green, SIGNAL_PLAN.cycle);
  }
}

export function createSignalClock(net) {
  const plans = new Map();
  for (const node of net.nodes) { const p = planFor(node, net.zebras, net.uptown); if (p) plans.set(node.id, p); }
  keepTime(plans, net.edges || []);
  // each zebra's plan (a zebra belongs to one junction)
  const zebraPlan = new Map();
  for (const p of plans.values()) for (const slot of p.windows.keys()) zebraPlan.set(slot, p);
  let time = 0;
  const answer = { go: false, amber: false, remaining: 0 };
  function stateAt(p, t) {
    const c = mod(t - p.offset, SIGNAL_PLAN.cycle);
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
    answer.amber = answer.go && s.remaining <= SIGNAL_PLAN.amber;
    answer.remaining = answer.go ? s.remaining : 0;
    return answer;
  }
  function zebra(slot, t = time) {
    const p = zebraPlan.get(slot);
    if (!p) return { controlled: false, walk: true, flash: false, remaining: Infinity, walkLeft: Infinity };
    const w = p.windows.get(slot);
    if (w.always) return { controlled: true, walk: true, flash: false, remaining: Infinity, walkLeft: Infinity };
    const c = mod(t - p.offset, SIGNAL_PLAN.cycle);
    const cc = c < w.start ? c + SIGNAL_PLAN.cycle : c;
    if (cc >= w.start && cc < w.end) {
      const left = w.end - cc;
      return { controlled: true, walk: left > w.flash, flash: left <= w.flash, remaining: left, walkLeft: Math.max(0, left - w.flash) };
    }
    return { controlled: true, walk: false, flash: false, remaining: 0, walkLeft: 0 };
  }
  return {
    plans, light, zebra,
    state: (node, t = time) => {
      const p = plans.get(node);
      if (!p) return null;
      const s = stateAt(p, t);
      return { phase: s.phase ? p.phases.indexOf(s.phase) : -1, green: s.green ?? null, remaining: +s.remaining.toFixed(2),
        amber: s.green !== undefined && s.remaining <= SIGNAL_PLAN.amber };
    },
    mayCross: (slot, seconds) => { const z = zebra(slot); return z.walk && z.remaining >= seconds; },
    get time() { return time; },
    advance(dt) { time += dt; },
  };
}

export const realSignalsLayer = {
  id: "real-signals",
  needs: ["real-roadnet"],
  label: "Traffic signals (timing)",
  async build({ layers }) {
    const net = layers.get("real-roadnet").actions.net();
    const clock = createSignalClock(net);
    const hour = () => (SIM_DAY.startHour + clock.time / 3600) % 24;
    return {
      actions: {
        now: () => clock.time,
        hour,
        light: (node, group, t) => clock.light(+node, group, t),
        state: (node, t) => clock.state(+node, t),
        zebra: (slot, t) => clock.zebra(+slot, t),
        mayCross: (slot, seconds) => clock.mayCross(+slot, +seconds),
        plan: node => { const p = clock.plans.get(+node); return p ? { ...p, windows: Object.fromEntries(p.windows) } : null; },
        signalled: () => [...clock.plans.keys()],
      },
      report: () => ({ junctions: net.nodes.length, signalled: clock.plans.size, time: Math.round(clock.time * 10) / 10,
        cycle: SIGNAL_PLAN.cycle, hour: +hour().toFixed(3) }),
      update(dt) { clock.advance(dt); },
      dispose() {},
    };
  },
};
