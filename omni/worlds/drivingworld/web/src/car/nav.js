// C07, the car's navigation session (no three.js here): a destination, the route to it on the whole network
// (src/car/route.js), where the car is along it, the next instruction and how far to it, a new route when the car
// leaves it (a missed turn) or a closure ahead cuts it, the traffic ahead on it, and arrival.
//
//const nav = createNav({ graph, places });
//nav.setDestination(place, carLinkGid, closed?) -> { ok, route summary } (closed: the link ids closed now, avoided)
//nav.update({ link: gid, s, x, z }, { closed, vehiclesOn }) each step (cheap; a reroute only when needed)
//nav.state what the centre screen shows and the tools read
//nav.options / nav.choose(id, carLinkGid) (C10) the routes to choose from (the fastest, the shortest, no freeways, or another way), each with
//its minutes, distance and the streets it follows; the one taken from here on
import { routeTo, routeOptions, routeKind, instructions, destinationLink, ROUTE_CHOICES } from "./route.js";

const ARRIVE_M = 40;       // within this of the destination, on the route's last link or past it: arrived
const SLOW_MPS = 3;        // a vehicle on the route under this speed is in a queue
const AHEAD_M = 800;       // the traffic report looks this far along the route
const NEAR_ROUTE_M = 300;  // C10: a place this near the route is on the way

export function createNav({ graph, places }) {
  let dest = null, route = null, steps = [], at = 0, reroutes = 0, arrived = false, lastLink = -1, closedSeen = new Set();
  // C10: the routes offered when the destination was set, and the kind of route taken (a new route keeps its kind)
  //(C10 fix: "other", another way, is planned again by keeping off the roads of the routes offered with it)
  let offered = [], chosen = "fastest", otherKeepOff = null;
  const g = graph;
  const log = [];
  const toGraph = gid => g.byLink.get(gid) ?? -1;

  function plan(fromGraph) {
    // (on a two-way street, the side the car reaches first, route.js destinationLink)
    const to = destinationLink(g, dest.xz[0], dest.xz[1], fromGraph, 400, { closed: closedSeen });
    if (to < 0) return null;
    // (a route with no freeways from a freeway, or from where the only way back is one, is none: then the
    // fastest, as a satnav routes a driver who has strayed onto the freeway off it by the freeway; the kind chosen kept)
    const r = routeTo(g, fromGraph, to, { closed: closedSeen, ...routeKind(g, chosen, otherKeepOff) })
      ?? (chosen !== "fastest" ? routeTo(g, fromGraph, to, { closed: closedSeen, ...routeKind(g, "fastest") }) : null);
    if (!r) return null;
    route = r; steps = instructions(g, r.links); at = 0;
    return r;
  }

  function forget() {
    arrived = false; reroutes = 0; reasons = []; traffic = null; closedSeen = new Set(); noWayRound = false;
    along = 0; offRoute = false; lastLink = -1; at = 0;
  }
  function setDestination(place, carGid, closed = null, kind = "fastest") {
    dest = { name: place.name, xz: place.xz, kind: place.kind };
    forget();
    // (the closures known now are avoided from the start; one that comes later is a reroute)
    for (const id of closed || []) closedSeen.add(id);
    chosen = ROUTE_CHOICES.includes(kind) ? kind : "fastest";
    const to = destinationLink(g, dest.xz[0], dest.xz[1], toGraph(carGid), 400, { closed: closedSeen });
    offered = to < 0 ? [] : routeOptions(g, toGraph(carGid), to, { closed: closedSeen });
    otherKeepOff = offered.find(o => o.id === "other")?.keepOff ?? null;
    if (chosen === "other" && !otherKeepOff) chosen = "fastest";
    const pick = offered.find(o => o.kinds.includes(chosen));
    let r = null;
    if (pick) { route = pick; steps = instructions(g, pick.links); at = 0; r = pick; } else r = plan(toGraph(carGid));
    log.push({ what: "destination", name: dest.name, ok: !!r });
    if (!r) { route = null; return { ok: false, note: `no route to ${dest.name}` }; }
    return { ok: true, destination: dest.name, route: chosen, km: +(r.metres / 1000).toFixed(2), minutes: +(r.seconds / 60).toFixed(1), first: steps[0]?.text ?? "follow the road",
      options: options() };
  }
  // C10: the routes offered, as the tools and the screen give them (minutes and distance from where they began); `also`,
  // the other names of the same road (C10 fix: "the fastest, also the shortest")
  function options() {
    return offered.map(o => ({ route: o.id, also: o.kinds.slice(1), via: o.via, minutes: +(o.seconds / 60).toFixed(1), km: +(o.metres / 1000).toFixed(1), miles: +(o.metres / 1609.344).toFixed(1),
      freeway: o.freeway, chosen: o.kinds.includes(chosen) }));
  }
  // C10: take another of the routes offered, from where the car is now (its kind kept by any new route after)
  function choose(id, carGid) {
    if (!dest) return { ok: false, error: "no destination set" };
    if (!ROUTE_CHOICES.includes(id)) return { ok: false, error: `route: ${ROUTE_CHOICES.join(", ")}` };
    if (id === "other" && !otherKeepOff) return { ok: false, error: "no other way was offered for this trip" };
    chosen = id;
    const r = plan(toGraph(carGid));
    if (!r) return { ok: false, error: "no such route from here" };
    log.push({ what: "route", kind: id });
    return { ok: true, route: id, km: +(r.metres / 1000).toFixed(2), minutes: +(r.seconds / 60).toFixed(1), first: steps[0]?.text ?? "follow the road", options: options() };
  }
  function cancel() {
    dest = null; route = null; steps = []; offered = []; chosen = "fastest"; otherKeepOff = null;
    forget();
    log.push({ what: "cancel" });
    return { ok: true };
  }

  // metres along the route of the car (its link's index in the route and its s on it)
  let along = 0, offRoute = false, reasons = [], noWayRound = false;
  function update(car, { closed = null, vehiclesOn = null } = {}) {
    if (!route || !dest || arrived) return;
    const gi = toGraph(car.link);
    let k = route.links.indexOf(gi, Math.max(0, at - 1));
    if (gi !== lastLink) {
      lastLink = gi;
      if (k < 0 && gi >= 0) {
        // off the route: a missed turn (or a detour); a new route from here
        offRoute = true; reroutes++; reasons.push("off the route");
        log.push({ what: "reroute", why: "off the route", at: g.link[gi] });
        if (plan(gi)) { k = 0; offRoute = false; noWayRound = false; }
      }
    }
    // a closure the network now knows of, on the route ahead: a new route round it (once for each closure seen; if
    // there is no way round, the route stays and says so, rather than looking again every step)
    if (closed && k >= 0) {
      let fresh = false;
      for (const id of closed) if (!closedSeen.has(id)) { fresh = true; break; }
      if (fresh) {
        let ahead = false;
        for (let i = k + 1; i < route.links.length && !ahead; i++) ahead = closed.has(g.link[route.links[i]]);
        for (const id of closed) closedSeen.add(id);
        //(a reroute counted only when there is one: plan leaves the route as it was when it finds none)
        if (ahead && plan(gi)) { k = 0; noWayRound = false; reroutes++; reasons.push("a closure ahead"); log.push({ what: "reroute", why: "a closure ahead" }); }
        else if (ahead) { noWayRound = true; reasons.push("no way round a closure"); log.push({ what: "no way round", why: "a closure ahead" }); }
      }
    }
    if (k < 0) return;
    offRoute = false; // (back on a route: the one found, or the old one driven onto again)
    at = k;
    let a = 0;
    for (let i = 0; i < k; i++) a += g.len[route.links[i]];
    along = a + Math.min(car.s, g.len[gi]);
    // arrived: on the route's last link within ARRIVE_M of its end (the road nearest the place: a place off the roads
    // the car drives, Coit Tower on its service road, is reached at the nearest it drives), or that close to the place
    const last = route.links[route.links.length - 1], ex = g.pts[last * 6 + 4], ez = g.pts[last * 6 + 5];
    const toEnd = Math.hypot(car.x - ex, car.z - ez), toPlace = Math.hypot(car.x - dest.xz[0], car.z - dest.xz[1]);
    //(the roundabout tasks: near the place only on the route's last link. "Diaz Avenue and Juan Bautista
    //Circle" is a crossing on the ring: the car passed within ARRIVE_M of it on the ring, before its exit, and was told
    //it had arrived there, in the middle of the circle)
    if (k === route.links.length - 1 && (toEnd < ARRIVE_M || toPlace < ARRIVE_M)) { arrived = true; log.push({ what: "arrived", name: dest.name }); }
    traffic = vehiclesOn ? trafficAhead(vehiclesOn) : traffic;
  }

  // queues on the route ahead: the stretch with vehicles slower than SLOW_MPS, from vehiclesOn(gid) -> [speeds]
  let traffic = null;
  function trafficAhead(vehiclesOn) {
    let a = 0, slow = 0, from = null, count = 0;
    for (let i = at; i < route.links.length && a < AHEAD_M; i++) {
      const vs = vehiclesOn(g.link[route.links[i]]) || [];
      const q = vs.filter(v => v < SLOW_MPS).length;
      if (q >= 3) { if (from === null) from = a; slow += g.len[route.links[i]]; count += q; }
      a += g.len[route.links[i]];
    }
    return from === null ? { slow: false } : { slow: true, inM: Math.max(0, Math.round(from - (along - sumTo(at)))), lengthM: Math.round(slow), vehicles: count };
  }
  const sumTo = k => { let a = 0; for (let i = 0; i < k; i++) a += g.len[route.links[i]]; return a; };

  function state() {
    if (!dest) return { active: false };
    //(us101-south c11b_text_1: off the route with no new route from where the car is, the old route's
    // next turn is no direction: it stood as "turn left onto Polk Street in 7 m" for seven minutes after the car had
    // passed Polk Street. Off the route, no next and no distance left, until a route is found again)
    const next = offRoute ? null : steps.find(s => s.at > along + 1) ?? null;
    const nextIndex = next ? steps.indexOf(next) : -1;
    const after = nextIndex >= 0 ? steps[nextIndex + 1] ?? null : null;
    const stepState = s => s && ({ text: s.text, type: s.type, street: s.street, inM: Math.round(s.at - along), link: s.link, from: s.from });
    let total = 0;
    for (const i of route?.links ?? []) total += g.len[i];
    const secondsLeft = route ? route.seconds * Math.max(0, total - along) / Math.max(1, total) : null;
    return { active: true, destination: dest.name, arrived, offRoute, reroutes, rerouteReasons: [...reasons], noWayRound,
      next: stepState(next),
      afterNext: stepState(after),
      route: chosen, options: options(),
      then: after?.text ?? null,
      remainingM: route && !offRoute ? Math.round(Math.max(0, total - along)) : null, minutesLeft: secondsLeft == null || offRoute ? null : +(secondsLeft / 60).toFixed(1),
      traffic };
  }
  // the route's points for the map (start, middle and end of each link), from the car on
  function polyline() {
    if (!route) return [];
    const out = [];
    for (let k = Math.max(0, at); k < route.links.length; k++) { const p = route.links[k] * 6; out.push([g.pts[p], g.pts[p + 1]], [g.pts[p + 2], g.pts[p + 3]], [g.pts[p + 4], g.pts[p + 5]]); }
    return out;
  }
  // C10: the link ids of the route from the car on (the screen draws them lane-wide), and each option's points
  function routeIds() { return route ? route.links.slice(Math.max(0, at)).map(i => g.link[i]) : []; }
  function optionLines() {
    return offered.filter(o => o.id !== chosen).map(o => ({ route: o.id, pts: o.links.flatMap(i => { const p = i * 6; return [[g.pts[p], g.pts[p + 1]], [g.pts[p + 2], g.pts[p + 3]], [g.pts[p + 4], g.pts[p + 5]]]; }) }));
  }
  // C10: places by name within NEAR_ROUTE_M of the route ahead, nearest along it first
  function searchAlong(text) {
    if (!route) return [];
    const pts = [];
    let a = sumTo(Math.max(0, at));
    for (let k = Math.max(0, at); k < route.links.length; k++) { const i = route.links[k], p = i * 6; pts.push([g.pts[p + 2], g.pts[p + 3], a + g.len[i] / 2]); a += g.len[i]; }
    const out = [];
    for (const p of places.search(text, null, 400)) {
      let best = null;
      for (const [x, z, at2] of pts) { const d = Math.hypot(p.xz[0] - x, p.xz[1] - z); if (d < NEAR_ROUTE_M && (!best || d < best.off)) best = { off: d, at: at2 }; }
      if (best) out.push({ ...p, off: best.off, along: Math.max(0, best.at - along) });
    }
    return out.sort((u, v) => u.along - v.along).slice(0, 5);
  }
  return { setDestination, cancel, update, state, polyline, options, choose, routeIds, optionLines, searchAlong, log, search: (q, near) => places.search(q, near),
    nearest: (kind, xz, r) => (places.near ? places.near(kind, xz, r) : null),
    addPlaces: list => (places.add ? places.add(list) : 0),   // (C47 and C48: a task's own places)
    get destination() { return dest; }, get route() { return route; }, get steps() { return steps; }, graph: g };
}
