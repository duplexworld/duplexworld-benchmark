// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/real/layers/netview.js; adapted for California (below).
// The network-view layer: the road network the traffic drives, drawn over the city as thin lines (off by default;
// the layers panel, ?on=network-view): each lane along its link (blue; orange on a freeway or highway), an arrow on it
// the way it is driven, each turn a lane may make through its junction (grey), each stop line in the colour its
// approach shows now (green, amber, red; orange at a stop sign, purple where a ramp gives way, grey where cars take
// turns), each crossing filled in its walk signal's (white walk, orange flashing, red hand, grey where nobody controls
// it). Lines are a pixel wide; the stop lines and crossings are filled shapes, so they read from high up. Drawn on top
// of everything, so it reads like a plan.
//
// C06: the network is the window the traffic drives (roadnet), so the view is drawn again whenever the window moves;
// heights from each link's own (a bridge's deck, a flyover) or the ground under it.
//
//Actions: colours what each stop line and crossing shows now (tests and review).
//report: lanes, turns, stops, zebras, segments, version.
import * as THREE from "three";
import { linkPointInto, levelAt, liftAt } from "../roadnet.js";

const LIFT = 0.25;
const FAST = new Set(["motorway", "trunk", "motorway_link", "trunk_link"]);
const C = {
  lane: new THREE.Color("#3f78d6"), fast: new THREE.Color("#e07b1a"), turn: new THREE.Color("#8d8f99"),
  green: new THREE.Color("#2fbf55"), amber: new THREE.Color("#f2a72e"), red: new THREE.Color("#e2332b"),
  stop: new THREE.Color("#ff7a1a"), merge: new THREE.Color("#9b59d0"), yield: new THREE.Color("#9a9a9a"),
  walk: new THREE.Color("#ffffff"), flash: new THREE.Color("#ff9a3c"), hand: new THREE.Color("#e2332b"),
  none: new THREE.Color("#a8a8a8"),
};

export const networkViewLayer = {
  id: "network-view",
  needs: ["roadnet"],
  label: "road network view",
  async build({ stage, layers }) {
    const roads = layers.get("roadnet").actions;
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? 0;
    const group = new THREE.Group();
    group.name = "network-view";
    stage.scene.add(group);
    const material = new THREE.LineBasicMaterial({ vertexColors: true, depthTest: false, transparent: true, fog: false });
    const fmaterial = new THREE.MeshBasicMaterial({ vertexColors: true, depthTest: false, transparent: true, opacity: 0.8,
      side: THREE.DoubleSide, forceSinglePass: true, fog: false });
    let built = null; // { geo, fgeo, fills, stops, zebras, counts }
    const shown = { stops: new Map(), zebras: new Map() };
    function draw() {
      const net = roads.net();
      if (built) { group.clear(); built.geo.dispose(); built.fgeo.dispose(); }
      shown.stops.clear(); shown.zebras.clear();
      const pos = [], col = [];
      const yAt = (e, s, x, z) => { const l = liftAt(e, s); return (l === null ? levelAt(e, s) : groundAt(x, z) + l) + LIFT; };
      const p = [0, 0], q = [0, 0];
      const seg = (ax, ay, az, bx, by, bz, c) => { pos.push(ax, ay, az, bx, by, bz); col.push(c.r, c.g, c.b, c.r, c.g, c.b); };
      let lanes = 0, turns = 0;
      for (const e of net.edges) {
        const ss = [e.sIn, ...e.cum.filter(s => s > e.sIn && s < e.sOut), e.sOut];
        const c = FAST.has(e.cls) ? C.fast : C.lane;
        e.lanes.forEach(lat => {
          for (let i = 0; i < ss.length - 1; i++) {
            linkPointInto(p, e, ss[i], lat); linkPointInto(q, e, ss[i + 1], lat);
            seg(p[0], yAt(e, ss[i], p[0], p[1]), p[1], q[0], yAt(e, ss[i + 1], q[0], q[1]), q[1], c);
          }
          const s = e.sIn + (e.sOut - e.sIn) * 0.66;
          linkPointInto(p, e, s, lat);
          for (const side of [-1, 1]) {
            linkPointInto(q, e, s - 1.6, lat + side * 0.7);
            seg(p[0], yAt(e, s, p[0], p[1]), p[1], q[0], yAt(e, s, q[0], q[1]), q[1], c);
          }
          lanes++;
        });
        for (const m of e.moves) {
          const f = m.to, from = m.type === "left" ? e.lanes.length - 1 : 0, to = m.type === "left" ? f.lanes.length - 1 : 0;
          linkPointInto(p, e, e.sOut, e.lanes[m.type === "straight" ? Math.min(1, e.lanes.length - 1) : from]);
          linkPointInto(q, f, f.sIn, f.lanes[m.type === "straight" ? Math.min(1, f.lanes.length - 1) : to]);
          const cp = net.turnControl(e, f, p, q);
          let px = p[0], pz = p[1];
          for (let i = 1; i <= 8; i++) {
            const t = i / 8, u = 1 - t;
            const x = u * u * p[0] + 2 * u * t * cp[0] + t * t * q[0], z = u * u * p[1] + 2 * u * t * cp[1] + t * t * q[1];
            seg(px, yAt(e, e.len, px, pz), pz, x, yAt(f, 0, x, z), z, C.turn);
            px = x; pz = z;
          }
          turns++;
        }
      }
      const fpos = [], fcol = [], fidx = [];
      const vert = (x, y, z, c) => { fpos.push(x, y, z); fcol.push(c.r, c.g, c.b); return fpos.length / 3 - 1; };
      const stops = [];
      for (const e of net.edges) {
        if (e.exit || !e.moves.length) continue;
        const lo = Math.min(...e.lanes) - 1.6, hi = Math.max(...e.lanes) + 1.6, at = fcol.length;
        const corner = [];
        for (const [s, lat] of [[e.sStop - 1.5, lo], [e.sStop - 1.5, hi], [e.sStop, hi], [e.sStop, lo]]) {
          linkPointInto(p, e, s, lat);
          corner.push(vert(p[0], yAt(e, s, p[0], p[1]), p[1], C.yield));
        }
        fidx.push(corner[0], corner[1], corner[2], corner[0], corner[2], corner[3]);
        stops.push({ e, at });
      }
      const zebras = [];
      for (const z of net.zebras) {
        if (!z) continue;
        const at = fcol.length;
        let n = 0;
        for (const ring of z.rings) {
          const ids = ring.map(([x, zz]) => vert(x, groundAt(x, zz) + LIFT, zz, C.none));
          for (let i = 1; i < ids.length - 1; i++) fidx.push(ids[0], ids[i], ids[i + 1]);
          n += ids.length;
        }
        zebras.push({ z, at, n });
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
      const lines = new THREE.LineSegments(geo, material);
      lines.name = "network-view:lines";
      lines.renderOrder = 10;
      lines.frustumCulled = false;
      const fgeo = new THREE.BufferGeometry();
      fgeo.setAttribute("position", new THREE.Float32BufferAttribute(fpos, 3));
      const fills = new THREE.Float32BufferAttribute(fcol, 3);
      fills.setUsage(THREE.DynamicDrawUsage);
      fgeo.setAttribute("color", fills);
      fgeo.setIndex(fidx);
      const shapes = new THREE.Mesh(fgeo, fmaterial);
      shapes.name = "network-view:shapes";
      shapes.renderOrder = 10;
      shapes.frustumCulled = false;
      group.add(shapes, lines);
      built = { geo, fgeo, fills, stops, zebras, version: roads.version(), counts: { lanes, turns, stops: stops.length, zebras: zebras.length, segments: pos.length / 6 } };
    }
    const paint = (at, n, c) => { for (let i = 0; i < n; i++) built.fills.array.set([c.r, c.g, c.b], at + i * 3); built.fills.needsUpdate = true; };
    function recolour() {
      if (!built || built.version !== roads.version()) draw();
      const signals = layers.isOn("signals") ? layers.get("signals").actions : null;
      for (const { e, at } of built.stops) {
        let name = e.stopSign ? "stop" : e.giveWay ? "merge" : "yield";
        const l = signals ? signals.light(e.to, e.axis) : null;
        if (l) name = l.go ? (l.amber ? "amber" : "green") : "red";
        if (shown.stops.get(e.id) !== name) { shown.stops.set(e.id, name); paint(at, 4, C[name]); }
      }
      const blink = signals ? Math.floor(signals.now() * 2) % 2 === 0 : true;
      for (const { z, at, n } of built.zebras) {
        const s = signals ? signals.zebra(z.slot) : { controlled: false };
        const name = !s.controlled ? "none" : s.walk ? "walk" : s.flash ? "flash" : "hand";
        const key = name === "flash" ? `flash${blink}` : name;
        if (shown.zebras.get(z.slot) !== key) { shown.zebras.set(z.slot, key); paint(at, n, name === "flash" && !blink ? C.hand : C[name]); }
      }
    }
    recolour();
    return {
      actions: {
        colours: () => ({ stops: Object.fromEntries(shown.stops), zebras: Object.fromEntries(shown.zebras) }),
      },
      report: () => ({ ...(built?.counts || {}), version: built?.version ?? -1 }),
      update() { recolour(); },
      dispose() { stage.scene.remove(group); built?.geo.dispose(); built?.fgeo.dispose(); material.dispose(); fmaterial.dispose(); },
    };
  },
};
