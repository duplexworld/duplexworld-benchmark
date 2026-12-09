// the real-network-view layer: the road network the traffic drives, drawn over the city as thin lines (off by
// default; the layers panel, ?on=real-network-view): each lane along its link (blue, a bus lane red), an arrow on it
// the way it is driven, each turn a lane may make through its junction (grey), each stop line in the colour its
// approach shows now (green, amber, red; orange at a stop sign, grey where cars give way), each crossing filled in its
// walk signal's (white walk, orange flashing, red hand, grey where nobody controls it), and the bus stops (green
// squares). Lines are a pixel wide; the stop lines and crossings are filled shapes, so they read from high up. Drawn on
// top of everything, so it reads like a plan.
//
//Actions: colours what each stop line and crossing shows now (tests and review).
//report: lanes, turns, stops, zebras, segments.
import * as THREE from "three";
import { loadGround } from "../data.js";
import { linkPointInto } from "../roadnet.js";

const LIFT = 0.25;
const C = {
  lane: new THREE.Color("#3f78d6"), bus: new THREE.Color("#d2453a"), turn: new THREE.Color("#8d8f99"),
  green: new THREE.Color("#2fbf55"), amber: new THREE.Color("#f2a72e"), red: new THREE.Color("#e2332b"),
  stop: new THREE.Color("#ff7a1a"), yield: new THREE.Color("#9a9a9a"), walk: new THREE.Color("#ffffff"),
  flash: new THREE.Color("#ff9a3c"), hand: new THREE.Color("#e2332b"), none: new THREE.Color("#a8a8a8"),
  shelter: new THREE.Color("#25a244"),
};

export const realNetworkViewLayer = {
  id: "real-network-view",
  needs: ["real-roadnet"],
  label: "Road network view",
  async build({ stage, layers }) {
    const net = layers.get("real-roadnet").actions.net();
    const ground = await loadGround();
    const pos = [], col = [];
    const yAt = (e, s, x, z) => ground.at(x, z) + e.lift[0] + (e.lift[1] - e.lift[0]) * Math.max(0, Math.min(1, s / e.len)) + LIFT;
    const p = [0, 0], q = [0, 0];
    const seg = (ax, ay, az, bx, by, bz, c) => { pos.push(ax, ay, az, bx, by, bz); col.push(c.r, c.g, c.b, c.r, c.g, c.b); };
    let lanes = 0, turns = 0;
    for (const e of net.edges) {
      const ss = [e.sIn, ...e.cum.filter(s => s > e.sIn && s < e.sOut), e.sOut];
      e.lanes.forEach((lat, l) => {
        const c = e.laneUse[l] === "bus" ? C.bus : C.lane;
        for (let i = 0; i < ss.length - 1; i++) {
          linkPointInto(p, e, ss[i], lat); linkPointInto(q, e, ss[i + 1], lat);
          seg(p[0], yAt(e, ss[i], p[0], p[1]), p[1], q[0], yAt(e, ss[i + 1], q[0], q[1]), q[1], c);
        }
        // an arrow two thirds along, the way the lane is driven
        const s = e.sIn + (e.sOut - e.sIn) * 0.66;
        linkPointInto(p, e, s, lat);
        for (const side of [-1, 1]) {
          linkPointInto(q, e, s - 1.6, lat + side * 0.7);
          seg(p[0], yAt(e, s, p[0], p[1]), p[1], q[0], yAt(e, s, q[0], q[1]), q[1], c);
        }
        lanes++;
      });
      // each move, from the lane that makes it to the lane it enters
      for (const m of e.moves) {
        const f = m.to, from = m.type === "left" ? e.lanes.length - 1 : 0, to = m.type === "left" ? f.lanes.length - 1 : 0;
        linkPointInto(p, e, e.sOut, e.lanes[m.type === "straight" ? Math.min(1, e.lanes.length - 1) : from]);
        linkPointInto(q, f, f.sIn, f.lanes[m.type === "straight" ? Math.min(1, f.lanes.length - 1) : to]);
        const c = net.turnControl(e, f, p, q);
        let px = p[0], pz = p[1];
        for (let i = 1; i <= 8; i++) {
          const t = i / 8, u = 1 - t;
          const x = u * u * p[0] + 2 * u * t * c[0] + t * t * q[0], z = u * u * p[1] + 2 * u * t * c[1] + t * t * q[1];
          seg(px, yAt(e, e.len, px, pz), pz, x, yAt(f, 0, x, z), z, C.turn);
          px = x; pz = z;
        }
        turns++;
      }
    }
    // stop lines (a bar 1.5 m deep across each approach's lanes) and crossings (their rings filled): filled shapes,
    // recoloured every frame
    const fpos = [], fcol = [], fidx = [];
    const vert = (x, y, z, c) => { fpos.push(x, y, z); fcol.push(c.r, c.g, c.b); return fpos.length / 3 - 1; };
    const stops = [];
    for (const e of net.edges) {
      if (e.exit) continue;
      const lo = Math.min(...e.lanes) - 1.6, hi = Math.max(...e.lanes) + 1.6, at = fcol.length;
      const corner = [];
      for (const [s, lat] of [[e.sStop - 1.5, lo], [e.sStop - 1.5, hi], [e.sStop, hi], [e.sStop, lo]]) {
        linkPointInto(p, e, s, lat);
        corner.push(vert(p[0], yAt(e, s, p[0], p[1]), p[1], C.yield));
      }
      fidx.push(corner[0], corner[1], corner[2], corner[0], corner[2], corner[3]);
      stops.push({ e, at, n: 4 });
    }
    const zebras = [];
    for (const z of net.zebras) {
      if (!z) continue;
      const at = fcol.length;
      let n = 0;
      for (const ring of z.rings) {
        const ids = ring.map(([x, zz]) => vert(x, ground.at(x, zz) + LIFT, zz, C.none));
        for (let i = 1; i < ids.length - 1; i++) fidx.push(ids[0], ids[i], ids[i + 1]);
        n += ids.length;
      }
      zebras.push({ z, at, n });
    }
    for (const e of net.edges) {
      for (const stop of e.busStops || []) {
        linkPointInto(p, e, stop.along, e.lanes[0]);
        const y = yAt(e, stop.along, p[0], p[1]) + 0.1;
        for (const [a, b] of [[[-1, -1], [1, -1]], [[1, -1], [1, 1]], [[1, 1], [-1, 1]], [[-1, 1], [-1, -1]]]) {
          seg(p[0] + a[0] * 1.5, y, p[1] + a[1] * 1.5, p[0] + b[0] * 1.5, y, p[1] + b[1] * 1.5, C.shelter);
        }
      }
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
    const material = new THREE.LineBasicMaterial({ vertexColors: true, depthTest: false, transparent: true, fog: false });
    const lines = new THREE.LineSegments(geo, material);
    lines.name = "real-network-view:lines";
    lines.renderOrder = 10;
    lines.frustumCulled = false;
    const fgeo = new THREE.BufferGeometry();
    fgeo.setAttribute("position", new THREE.Float32BufferAttribute(fpos, 3));
    const fills = new THREE.Float32BufferAttribute(fcol, 3);
    fills.setUsage(THREE.DynamicDrawUsage);
    fgeo.setAttribute("color", fills);
    fgeo.setIndex(fidx);
    const fmaterial = new THREE.MeshBasicMaterial({ vertexColors: true, depthTest: false, transparent: true, opacity: 0.8,
      side: THREE.DoubleSide, forceSinglePass: true, fog: false });
    const shapes = new THREE.Mesh(fgeo, fmaterial);
    shapes.name = "real-network-view:shapes";
    shapes.renderOrder = 10;
    shapes.frustumCulled = false;
    const group = new THREE.Group();
    group.name = "real-network-view";
    group.add(shapes, lines);
    stage.scene.add(group);

    const paint = (at, n, c) => { for (let i = 0; i < n; i++) fills.array.set([c.r, c.g, c.b], at + i * 3); fills.needsUpdate = true; };
    const shown = { stops: new Map(), zebras: new Map() };
    function recolour() {
      const signals = layers.isOn("real-signals") ? layers.get("real-signals").actions : null;
      for (const { e, at } of stops) {
        let name = e.stopSign ? "stop" : "yield";
        const l = signals ? signals.light(e.to, e.axis) : null;
        if (l) name = l.go ? (l.amber ? "amber" : "green") : "red";
        if (shown.stops.get(e.id) !== name) { shown.stops.set(e.id, name); paint(at, 4, C[name]); }
      }
      const blink = signals ? Math.floor(signals.now() * 2) % 2 === 0 : true;
      for (const { z, at, n } of zebras) {
        const s = signals ? signals.zebra(z.slot) : { controlled: false };
        const name = !s.controlled ? "none" : s.walk ? "walk" : s.flash ? "flash" : "hand";
        const key = name === "flash" ? `flash${blink}` : name;
        if (shown.zebras.get(z.slot) !== key) {
          shown.zebras.set(z.slot, key);
          paint(at, n, name === "flash" && !blink ? C.hand : C[name]);
        }
      }
    }
    recolour();
    return {
      actions: {
        colours: () => ({ stops: Object.fromEntries(shown.stops), zebras: Object.fromEntries(shown.zebras) }),
      },
      report: () => ({ lanes, turns, stops: stops.length, zebras: zebras.length, segments: pos.length / 6 }),
      update() { recolour(); },
      dispose() { stage.scene.remove(group); geo.dispose(); material.dispose(); fgeo.dispose(); fmaterial.dispose(); },
    };
  },
};
