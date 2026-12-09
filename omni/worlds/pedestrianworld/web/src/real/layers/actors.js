// N27 (P3, ticket 08), the real-actors layer: a task's scripted street actors, put up by the call from its scenario's
// call.actors (the sidecar's actors op). Nothing is up until a task asks; ?off=real-actors hides them.
//
// Kinds: ambulance (white body, red stripe, AMBULANCE on its sides and mirrored on its front, a red and white light
// bar that flashes while its siren sounds), police (the kit's police car, POLICE on its sides; parked and silent in
// today's tasks) and bus (the city bus with a lit destination sign over its windscreen, one on its kerb side by the
// front door and the route number at the back, each the actor's `sign`, amber on black, readable from a few metres).
// Bodies are today's models (vehicles/traffic.glb), the signs and markings drawn here on canvas.
//
// An actor is parked ({ parked: { x, z, heading } }) or drives a path ({ path: [[x, z], ...], speed_mps }), starting
// when its conditions are met: start_after_s (seconds since it was put up) and start_when.near ({ x, z, r }: the walker
// within r of that point). It speeds up at accel_mps2 (or starts at speed, rolling: true), slows to stop at the path's
// end when it stays there (at_end: "stay", buses by default) or is gone past it (at_end: "gone", the others).
// A bus may also stop on its way (stop: { x, z }, dwell_s: its front comes to rest at the path's point nearest it), wait
//dwell_s there with its doors by the kerb, then drive on to its path's end (the bus task family). Its phase
// is waiting (not started), coming, dwelling, leaving or gone. A path actor may keep the lights at named junctions
// (lights: [{ x, z, node, group }]: its front waits at that stop line while the junction's light for the group is not
// green, as the traffic does), so it never enters a box the cross traffic stands in.
// Time is the layer's own update(dt): deterministic under the test clock, the same ticks the same positions.
//
// Manners: it never drives into anyone (it brakes for the walker or anyone of the crowd on the road ahead of it, and
// for a moving-traffic vehicle ahead), and the traffic never drives into it (its body is on the road for the engine's
// guard, roadBodies). A siren actor's whole way ahead is kept clear: the traffic on it when it is put up is taken away
// (real-traffic clearAlong) and nobody drives onto it until it has passed, so the cross streets wait (they yield).
//
// Sound: heard(x, z) is what reaches a microphone at (x, z): every sounding siren within SIREN_MAX_M, its gain by
// distance (SIREN_REF_M / d, at most 1: 6 dB less each time the distance doubles). Buildings are not counted.
//
//Actions: place(actors) puts them up (replacing any before) -> ids; clear; list each actor's state { id, kind,
//sign, x, z, heading, speed_mps, siren, gone, started, parked }; heard(x, z); heardByWalker; roadBodies(x, z, r,
// out, n) the traffic's guard; bodyNear(x, z, r, minSpeed) is an actor's body that close (the crowd, via real-traffic).
//report: actors (how many are up), moving, sirens (sounding now), gone, t (seconds since put up).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { loadGround, url } from "../data.js";
import { kindGeometries } from "../model-geometry.js";
import { tintMaterial } from "./things.js";
import { KINDS } from "../../traffic/kinds.js";
import { REAL_ROLES } from "../roles.js";

export const SIREN_REF_M = 10;   // a siren's gain is 1 within this distance
export const SIREN_MAX_M = 400;  // and nothing beyond this (gain 0.025)
const FLASH_S = 0.25;            // the light bar's halves swap this often
const ACCEL = 2.0, STOP_DECEL = 1.5, BRAKE = 5.0; // m/s2: speeding up, stopping at the end, braking for someone
const DISC_STEP = 2.0;           // the body and the kept-clear way as discs this far apart on the road
const CELL = 8;
const LOOK = 1.5;                // the way ahead is checked for people and vehicles every this many metres
const BEND_DEG = 12, TURN_V = 5.5; // through a corner (a point of its way bending more than this) at most this, m/s

function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(/** @type {CanvasRenderingContext2D} */ (c.getContext("2d")), w, h);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 16; // the most the GPU allows (16 on the H100; three.js caps it there)
  return tex;
}
const fitFont = (g, text, weight, size, maxW) => {
  do { g.font = `${weight} ${size}px Roboto, Arial, Helvetica, sans-serif`; size -= 4; } while (g.measureText(text).width > maxW && size > 12);
};
// a bus destination sign: amber words on black, as large as fit
const signTexture = text => {
  const tex = canvasTexture(1024, 176, (g, w, h) => {
    g.fillStyle = "#121212"; g.fillRect(0, 0, w, h);
    g.fillStyle = "#ffb21e"; g.textAlign = "center"; g.textBaseline = "middle";
    fitFont(g, text, 800, 132, w * 0.94);
    g.fillText(text, w / 2, h / 2 + 4);
  });
  tex.userData.text = text;  // (the words it shows, for the page tests)
  return tex;
};
// the star of life, six bars round a centre
function starOfLife(g, cx, cy, r, colour) {
  g.save(); g.translate(cx, cy); g.fillStyle = colour;
  for (let k = 0; k < 3; k++) { g.save(); g.rotate(k * Math.PI / 3); g.fillRect(-r * 0.22, -r, r * 0.44, 2 * r); g.restore(); }
  g.fillStyle = "#ffffff"; g.fillRect(-r * 0.05, -r * 0.62, r * 0.1, r * 1.24);
  g.restore();
}
// an ambulance side: the red band, AMBULANCE over it, a star of life near the back
const ambulanceSide = flip => canvasTexture(1024, 256, (g, w, h) => {
  g.clearRect(0, 0, w, h);
  g.fillStyle = "#d22f27"; g.fillRect(0, h * 0.62, w, h * 0.2);
  g.fillStyle = "#f08a24"; g.fillRect(0, h * 0.82, w, h * 0.06);
  g.fillStyle = "#c4241d"; g.textAlign = "center"; g.textBaseline = "middle";
  fitFont(g, "AMBULANCE", 900, 120, w * 0.6);
  g.fillText("AMBULANCE", flip ? w * 0.6 : w * 0.4, h * 0.32);
  starOfLife(g, flip ? w * 0.13 : w * 0.87, h * 0.32, h * 0.22, "#2f62c9");
});
// its front: AMBULANCE mirrored, as a driver ahead reads it in the mirror
const ambulanceFront = () => canvasTexture(1024, 192, (g, w, h) => {
  g.clearRect(0, 0, w, h);
  g.fillStyle = "#ffffff"; g.fillRect(0, 0, w, h);
  g.save(); g.translate(w, 0); g.scale(-1, 1);
  g.fillStyle = "#c4241d"; g.textAlign = "center"; g.textBaseline = "middle";
  fitFont(g, "AMBULANCE", 900, 150, w * 0.92);
  g.fillText("AMBULANCE", w / 2, h / 2 + 6);
  g.restore();
});
const policeSide = () => canvasTexture(1024, 192, (g, w, h) => {
  g.clearRect(0, 0, w, h);
  g.fillStyle = "#2c4f9e"; g.fillRect(0, h * 0.7, w, h * 0.12);
  g.fillStyle = "#24407f"; g.textAlign = "center"; g.textBaseline = "middle";
  fitFont(g, "POLICE", 900, 120, w * 0.5);
  g.fillText("POLICE", w / 2, h * 0.36);
});

// the ambulance body made white: the kit's red bodywork becomes cream, its painted light kept
function whiteBody(geo) {
  const g = geo.clone();
  const col = g.getAttribute("color").clone();
  const red = new THREE.Color("#c9503c"), cream = new THREE.Color("#f6f2ea");
  for (let i = 0; i < col.count; i++) {
    const r = col.getX(i), gg = col.getY(i), b = col.getZ(i);
    if (r > 1.5 * gg && r > 1.5 * b && r > 0.05) { const k = Math.min(1.25, r / red.r); col.setXYZ(i, cream.r * k, cream.g * k, cream.b * k); }
  }
  g.setAttribute("color", col);
  return g;
}

// a polyline's lengths, and a point and heading at s along it
function polyline(pts) {
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  // where it bends: each inner point's turn, degrees
  const bends = [];
  for (let i = 1; i + 1 < pts.length; i++) {
    const a = Math.atan2(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]), b = Math.atan2(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
    const turn = Math.abs(Math.atan2(Math.sin(b - a), Math.cos(b - a))) * 180 / Math.PI;
    if (turn > BEND_DEG) bends.push(cum[i]);
  }
  return { pts, cum, len: cum[cum.length - 1], bends };
}
function pointAt(line, s, out) {
  const { pts, cum } = line, n = pts.length;
  if (n === 1) { out[0] = pts[0][0]; out[1] = pts[0][1]; out[2] = 0; out[3] = 1; return out; }
  let k = 0;
  while (k < n - 2 && cum[k + 1] < s) k++;
  const L = cum[k + 1] - cum[k] || 1e-9, t = (s - cum[k]) / L;
  const dx = (pts[k + 1][0] - pts[k][0]) / L, dz = (pts[k + 1][1] - pts[k][1]) / L;
  out[0] = pts[k][0] + dx * L * t; out[1] = pts[k][1] + dz * L * t; out[2] = dx; out[3] = dz;
  return out;
}
// the metres along a polyline of its point nearest (x, z)
function nearestS(line, x, z) {
  const { pts, cum } = line;
  let best = Infinity, at = 0;
  for (let i = 0; i + 1 < pts.length; i++) {
    const ax = pts[i][0], az = pts[i][1], bx = pts[i + 1][0], bz = pts[i + 1][1], L2 = (bx - ax) ** 2 + (bz - az) ** 2 || 1e-9;
    const t = Math.max(0, Math.min(1, ((x - ax) * (bx - ax) + (z - az) * (bz - az)) / L2));
    const d = Math.hypot(ax + (bx - ax) * t - x, az + (bz - az) * t - z);
    if (d < best) { best = d; at = cum[i] + t * Math.sqrt(L2); }
  }
  return at;
}
const headingOf = (dx, dz) => ((Math.atan2(dx, -dz) * 180 / Math.PI) + 360) % 360;

export const realActorsLayer = {
  id: "real-actors",
  needs: [],
  label: "Task street actors",
  async build({ stage, layers }) {
    const ground = await loadGround();
    const gltf = await new GLTFLoader().loadAsync(url("models/vehicles/traffic.glb")).catch(() => null);
    const geos = kindGeometries(gltf);
    const group = new THREE.Group();
    group.name = "real-actors";
    stage.scene.add(group);
    const material = tintMaterial("real-actors");
    const owned = [];   // per put-up: geometries, materials and textures to free
    const shared = { white: geos.get("ambulance") ? whiteBody(geos.get("ambulance")) : null };
    const lampOn = { red: new THREE.MeshBasicMaterial({ color: 0xff2a1a }), white: new THREE.MeshBasicMaterial({ color: 0xfff6e8 }) };
    const lampOff = { red: new THREE.MeshBasicMaterial({ color: 0x6a2b28 }), white: new THREE.MeshBasicMaterial({ color: 0x9a9690 }) };
    const lampGeo = new THREE.BoxGeometry(0.34, 0.16, 0.22);
    const box = new THREE.Box3();

    /** @type {any[]} */
    let actors = [];
    let clock = 0;
    const walkerAt = () => (layers.isOn(REAL_ROLES.walker) ? layers.get(REAL_ROLES.walker)?.actions?.subject?.()?.position ?? null : null);
    const traffic = () => (layers.isOn("real-traffic") ? layers.get("real-traffic")?.actions : null);
    const signals = () => (layers.isOn("real-signals") ? layers.get("real-signals")?.actions : null);
    const crowd = () => (layers.isOn("real-crowd") ? layers.get("real-crowd")?.actions : null);

    function decal(node, tex, w, h, pos, rotY, label = "") {
      const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -2 });
      const geo = new THREE.PlaneGeometry(w, h);
      owned.push(mat, geo, tex);
      const m = new THREE.Mesh(geo, mat);
      m.position.set(pos[0], pos[1], pos[2]); m.rotation.y = rotY; m.renderOrder = 2;
      m.name = `${node.name}:${label}`; m.userData.text = tex.userData.text ?? "";
      node.add(m);
      return m;
    }

    function model(a) {
      const node = new THREE.Group();
      node.name = `real-actors:${a.id}`;
      const kind = a.kind, size = KINDS[kind].size, [W, L, H] = size;
      const geo = kind === "ambulance" ? shared.white : geos.get(kind);
      if (geo) {
        const body = new THREE.Mesh(geo, material);
        body.name = `real-actors:${a.id}:body`;
        node.add(body);
        box.setFromBufferAttribute(/** @type {any} */ (geo.getAttribute("position")));
      } else box.set(new THREE.Vector3(-W / 2, 0, -L / 2), new THREE.Vector3(W / 2, H, L / 2));
      const hw = box.max.x, hl = box.max.z, top = box.max.y;
      a.lamps = [];
      if (kind === "bus") {
        const text = a.sign || "";
        // over the windscreen (the model's sign box), on the kerb side by the front door, the route at the back
        decal(node, signTexture(text), 1.86, 0.32, [0, 2.715, hl + 0.045], 0, "sign-front");
        decal(node, signTexture(text), 1.9, 0.33, [-hw - 0.03, 2.72, hl - 1.75], -Math.PI / 2, "sign-kerb");
        decal(node, signTexture(text), 1.9, 0.33, [hw + 0.03, 2.72, hl - 1.75], Math.PI / 2, "sign-street");
        decal(node, signTexture(text.split(/\s+/)[0] || text), 0.9, 0.3, [0, 2.7, -hl - 0.045], Math.PI, "sign-back");
      } else if (kind === "ambulance") {
        // the patient box, the body's tall back part over the cab's roof (the kit's beacons stand on it): its front
        // face, its sides and its roof, from the model's points in a band over the cab
        let boxFront = -hl, boxSide = 0, roof = 0;
        const p = geo?.getAttribute("position");
        for (let i = 0; p && i < p.count; i++) {
          const y = p.getY(i);
          if (y > top * 0.78 && y < top * 0.93) { boxFront = Math.max(boxFront, p.getZ(i)); boxSide = Math.max(boxSide, Math.abs(p.getX(i))); }
        }
        boxSide = boxSide || hw;
        for (let i = 0; p && i < p.count; i++) if (Math.abs(p.getX(i)) >= boxSide - 0.05) roof = Math.max(roof, p.getY(i));
        roof = roof || top;
        const sideL = Math.min(L * 0.92, boxFront + hl - 0.1);
        const mid = (boxFront - hl) / 2;
        decal(node, ambulanceSide(false), sideL, sideL / 4, [boxSide + 0.02, roof * 0.6, mid], Math.PI / 2, "side-left");
        decal(node, ambulanceSide(true), sideL, sideL / 4, [-boxSide - 0.02, roof * 0.6, mid], -Math.PI / 2, "side-right");
        decal(node, ambulanceFront(), boxSide * 1.7, boxSide * 1.7 * 0.1875, [0, roof - 0.3, boxFront + 0.03], 0, "front");
        // the light bar on the box's front edge, red and white, and two over the back corners
        /** @type {[number, string][]} */
        const lamps = [[-0.75, "red"], [-0.25, "white"], [0.25, "white"], [0.75, "red"]];
        for (const [x, c] of lamps) a.lamps.push(lamp(node, [x * boxSide, roof + 0.08, boxFront - 0.15], c, x < 0 ? 0 : 1));
        for (const sx of [-1, 1]) a.lamps.push(lamp(node, [sx * (boxSide - 0.2), roof + 0.08, -hl + 0.25], "red", sx < 0 ? 1 : 0));
      } else if (kind === "police") {
        decal(node, policeSide(), L * 0.62, L * 0.62 * 0.1875, [hw + 0.02, 0.82, 0], Math.PI / 2, "side-left");
        decal(node, policeSide(), L * 0.62, L * 0.62 * 0.1875, [-hw - 0.02, 0.82, 0], -Math.PI / 2, "side-right");
      }
      group.add(node);
      return node;
    }
    function lamp(node, pos, colour, half) {
      const m = new THREE.Mesh(lampGeo, lampOff[colour]);
      m.position.set(pos[0], pos[1], pos[2]);
      node.add(m);
      return { mesh: m, colour, half };
    }

    let version = 0;   // (put up or taken down: the map's parked cars under them are drawn again or not, real-cars)
    function clear() {
      version++;
      for (const o of owned) o.dispose();
      owned.length = 0;
      group.clear();
      actors = [];
      clock = 0;
      hash.clear();
    }

    function place(list) {
      clear();
      for (const raw of list || []) {
        const kind = String(raw.kind || "");
        if (!KINDS[kind]) throw new Error(`actor ${raw.id}: unknown kind ${kind}`);
        const a = {
          id: String(raw.id), kind, sign: raw.sign != null ? String(raw.sign) : null, sirenWanted: !!raw.siren,
          speedWanted: Math.max(0, +raw.speed_mps || 0), startAfter: Math.max(0, +raw.start_after_s || 0),
          near: raw.start_when?.near ? { x: +raw.start_when.near.x, z: +raw.start_when.near.z, r: +raw.start_when.near.r } : null,
          accel: +raw.accel_mps2 > 0 ? +raw.accel_mps2 : ACCEL, rolling: !!raw.rolling,
          atEnd: raw.at_end === "stay" || raw.at_end === "gone" ? raw.at_end : (kind === "bus" ? "stay" : "gone"),
          L: KINDS[kind].size[1], W: KINDS[kind].size[0], s: 0, v: 0, started: false, gone: false, waitFor: "",
          x: 0, z: 0, dx: 0, dz: 1, parked: !!raw.parked, line: null,
          stopS: null, dwell: Math.max(0, +raw.dwell_s || 0), dwellLeft: 0, stage: "coming", stoppedAt: null, leftAt: null,
          holds: [],
        };
        if (raw.parked) {
          const h = (+raw.parked.heading || 0) * Math.PI / 180;
          a.x = +raw.parked.x; a.z = +raw.parked.z; a.dx = Math.sin(h); a.dz = -Math.cos(h);
        } else {
          const pts = (raw.path || []).map(p => [+p[0], +p[1]]);
          if (pts.length < 2) throw new Error(`actor ${a.id}: a path of two points or more, or parked`);
          a.line = polyline(pts);
          // (its centre starts half a body along, so its tail is at the path's first point)
          a.s = Math.min(a.L / 2, a.line.len);
          const p = pointAt(a.line, a.s, [0, 0, 0, 0]);
          a.x = p[0]; a.z = p[1]; a.dx = p[2]; a.dz = p[3];
          // (a stop on the way: its centre comes to rest half a body before the path's point nearest the stop)
          if (raw.stop && Number.isFinite(+raw.stop.x) && Number.isFinite(+raw.stop.z)) a.stopS = Math.max(a.s, nearestS(a.line, +raw.stop.x, +raw.stop.z) - a.L / 2);
          // (the stop lines it keeps the lights at, in order along its way)
          a.holds = (raw.lights || []).map(h => ({ s: nearestS(a.line, +h.x, +h.z), node: +h.node, group: String(h.group) })).sort((p, q) => p.s - q.s);
        }
        a.node = model(a);
        actors.push(a);
      }
      // the traffic standing where they stand, or on a siren's way, taken away now
      const t = traffic();
      for (const a of actors) {
        if (!t?.clearAlong) break;
        if (a.line && a.sirenWanted) t.clearAlong(a.line.pts, a.W / 2 + 1.0);
        else t.clearAlong([[a.x - a.dx * a.L / 2, a.z - a.dz * a.L / 2], [a.x + a.dx * a.L / 2, a.z + a.dz * a.L / 2]], a.W / 2 + 0.6);
      }
      rebuild();
      pose();
      return actors.map(a => a.id);
    }

    // ---- the road discs: each actor's body, and a siren's way ahead -----------------------------------------------------
    const hash = new Map();
    function addDisc(x, z, r) {
      const k = Math.floor(x / CELL) * 100003 + Math.floor(z / CELL);
      let l = hash.get(k);
      if (!l) hash.set(k, l = []);
      l.push(x, z, r);
    }
    const tmp = [0, 0, 0, 0];
    function rebuild() {
      hash.clear();
      for (const a of actors) {
        if (a.gone) continue;
        const r = a.W / 2;
        // the body, front to back
        for (let d = -a.L / 2 + r * 0.6; d <= a.L / 2 - r * 0.6 + 1e-6; d += DISC_STEP) addDisc(a.x + a.dx * d, a.z + a.dz * d, r);
        addDisc(a.x + a.dx * (a.L / 2 - r * 0.6), a.z + a.dz * (a.L / 2 - r * 0.6), r);
        // a siren's way ahead, to the path's end
        if (a.line && a.sirenWanted) for (let s = a.s + a.L / 2 + DISC_STEP / 2; s <= a.line.len; s += DISC_STEP) {
          pointAt(a.line, s, tmp); addDisc(tmp[0], tmp[1], r);
        }
      }
    }
    function roadBodies(x, z, r, out, n = 0) {
      const cap = out.length / 3;
      const i0 = Math.floor((x - r - 2) / CELL), i1 = Math.floor((x + r + 2) / CELL);
      const k0 = Math.floor((z - r - 2) / CELL), k1 = Math.floor((z + r + 2) / CELL);
      for (let i = i0; i <= i1; i++) for (let k = k0; k <= k1; k++) {
        const l = hash.get(i * 100003 + k);
        if (!l) continue;
        for (let j = 0; j < l.length && n < cap; j += 3) {
          if (Math.abs(l[j] - x) > r + l[j + 2] || Math.abs(l[j + 1] - z) > r + l[j + 2]) continue;
          out[n * 3] = l[j]; out[n * 3 + 1] = l[j + 1]; out[n * 3 + 2] = l[j + 2]; n++;
        }
      }
      return n;
    }
    // is an actor's body within r of (x, z)? (minSpeed: only one moving faster; except: an actor's own id)
    function bodyNear(x, z, r = 4, minSpeed = -1, except = null) {
      for (const a of actors) {
        if (a.gone || a.id === except || a.v <= minSpeed) continue;
        const dx = x - a.x, dz = z - a.z;
        if (Math.abs(dx * a.dx + dz * a.dz) < a.L / 2 + r && Math.abs(-dx * a.dz + dz * a.dx) < a.W / 2 + r) return true;
      }
      return false;
    }
    // does an actor stand, or will one stay, within r of (x, z)? (a parked one, or a moving one's place at its way's end)
    function standsAt(x, z, r = 1) {
      for (const a of actors) {
        let ax = a.x, az = a.z, dx = a.dx, dz = a.dz;
        if (a.line && a.atEnd === "stay") {
          pointAt(a.line, Math.max(0, a.line.len - a.L / 2), tmp); ax = tmp[0]; az = tmp[1]; dx = tmp[2]; dz = tmp[3];
        } else if (a.line) continue;
        const ox = x - ax, oz = z - az;
        if (Math.abs(ox * dx + oz * dz) < a.L / 2 + r && Math.abs(-ox * dz + oz * dx) < a.W / 2 + r) return true;
      }
      return false;
    }
    // is an actor coming at (x, z) too close to stop for someone stepping out there? (as real-traffic vehicleComing)
    function bodyComing(x, z, margin = 2) {
      for (const a of actors) {
        if (a.gone || a.v < 0.5) continue;
        const dx = x - a.x, dz = z - a.z, along = dx * a.dx + dz * a.dz, side = Math.abs(-dx * a.dz + dz * a.dx);
        if (along > 0 && side < a.W / 2 + 1.0 && along - a.L / 2 < (a.v * a.v) / (2 * BRAKE) + margin) return true;
      }
      return false;
    }

    // ---- moving -----------------------------------------------------------------------------------------------------------
    const people = new Float32Array(3 * 16);
    // the first metres along its way ahead where someone (the walker, the crowd on the road) or a moving-traffic vehicle
    // stands, within `reach`; or Infinity
    function blockedAhead(a, reach) {
      const w = walkerAt(), c = crowd(), t = traffic();
      for (let d = 0; d <= reach; d += LOOK) {
        const s = a.s + a.L / 2 + d;
        if (s > a.line.len + 0.01) break;
        pointAt(a.line, s, tmp);
        const px = tmp[0], pz = tmp[1], hw = a.W / 2 + 0.4;
        if (w && Math.hypot(w.x - px, w.z - pz) < hw + 0.3) { a.waitFor = "the walker"; return d; }
        if (c?.roadBodies && c.roadBodies(px, pz, hw, people) > 0) { a.waitFor = "a person on the road"; return d; }
        if (t?.vehicleNear && t.vehicleNear(px, pz, 0.3, -1, true)) {
          const v = t.vehicleAt?.(px, pz, 8);
          a.waitFor = v ? `a vehicle ahead (${v.kind} ${v.id})` : "a vehicle ahead";
          return d;
        }
        if (bodyNear(px, pz, 0.3, -1, a.id)) { a.waitFor = "an actor ahead"; return d; }
      }
      a.waitFor = "";
      return Infinity;
    }
    function step(a, dt) {
      if (a.gone || !a.line) return;
      if (!a.started) {
        const w = walkerAt();
        const timeOk = clock >= a.startAfter - 1e-9;
        const nearOk = !a.near || (w && Math.hypot(w.x - a.near.x, w.z - a.near.z) <= a.near.r);
        if (!timeOk || !nearOk) return;
        a.started = true; a.startedAt = +clock.toFixed(3);
        if (a.rolling) a.v = a.speedWanted;
      }
      // (a stop on the way: standing there its dwell, then on; it stands still meanwhile)
      if (a.stage === "dwelling") {
        a.v = 0; a.dwellLeft -= dt;
        if (a.dwellLeft <= 1e-9) { a.stage = "leaving"; a.leftAt = +clock.toFixed(3); }
        return;
      }
      let want = a.speedWanted;
      if (a.stopS != null && a.stage === "coming") want = Math.min(want, Math.sqrt(Math.max(0, 2 * STOP_DECEL * Math.max(0, a.stopS - a.s))));
      const rest = a.line.len - (a.s + (a.atEnd === "stay" ? a.L / 2 : 0));
      if (a.atEnd === "stay") want = Math.min(want, Math.sqrt(Math.max(0, 2 * STOP_DECEL * Math.max(0, rest))));
      // (slowing for a corner ahead, its middle within a body of its own front: through it at TURN_V)
      for (const b of a.line.bends) {
        const d = b - (a.s + a.L / 2);
        if (d < -a.L) continue;
        want = Math.min(want, Math.sqrt(TURN_V * TURN_V + 2 * ACCEL * Math.max(0, d)));
        if (d > 60) break;
      }
      // (the next stop line it keeps the light at: while not green, or amber with room to stop, it slows to stand there)
      const sig = a.holds.length ? signals() : null;
      let atLight = false;
      for (const h of a.holds) {
        const d = h.s - (a.s + a.L / 2);
        if (d < -0.5) continue;
        const l = sig?.light?.(h.node, h.group);
        if (l && (!l.go || (l.amber && d > (a.v * a.v) / (2 * STOP_DECEL) + 1))) {
          want = Math.min(want, Math.sqrt(2 * STOP_DECEL * Math.max(0, d - 0.3)));
          atLight = d < 3;
        }
        break;
      }
      const reach = (a.v * a.v) / (2 * BRAKE) + 4;
      const free = blockedAhead(a, reach);
      if (atLight && free === Infinity) a.waitFor = "the light";
      if (free < Infinity) want = Math.min(want, Math.sqrt(Math.max(0, 2 * BRAKE * Math.max(0, free - 1.5))));
      if (a.v < want) a.v = Math.min(want, a.v + a.accel * dt);
      else a.v = Math.max(want, a.v - (free < Infinity ? BRAKE : STOP_DECEL) * dt * 2);
      a.s += a.v * dt;
      if (a.stopS != null && a.stage === "coming" && a.s >= a.stopS - 0.05 && a.v < 0.3) {
        a.s = a.stopS; a.v = 0; a.stage = "dwelling"; a.dwellLeft = a.dwell; a.stoppedAt = +clock.toFixed(3);
      }
      if (a.atEnd === "stay" && a.s + a.L / 2 >= a.line.len - 0.05 && a.v < 0.3) { a.s = Math.min(a.s, a.line.len - a.L / 2); a.v = 0; a.arrived = true; }
      if (a.atEnd === "gone" && a.s - a.L / 2 >= a.line.len) { a.gone = true; a.v = 0; a.goneAt = +clock.toFixed(3); }
      pointAt(a.line, Math.min(a.s, a.line.len), tmp);
      // beyond the last point it runs on straight
      const over = Math.max(0, a.s - a.line.len);
      a.x = tmp[0] + tmp[2] * over; a.z = tmp[1] + tmp[3] * over;
      // its heading eases round a corner: the line through its back and front axles
      const back = pointAt(a.line, Math.max(0, a.s - a.L * 0.3), [0, 0, 0, 0]), front = pointAt(a.line, Math.min(a.line.len, a.s + a.L * 0.3), [0, 0, 0, 0]);
      const hx = front[0] - back[0] + (over ? tmp[2] : 0), hz = front[1] - back[1] + (over ? tmp[3] : 0), hn = Math.hypot(hx, hz);
      if (hn > 1e-6) { a.dx = hx / hn; a.dz = hz / hn; }
    }
    const sirenOn = a => a.sirenWanted && !a.gone;
    function pose() {
      for (const a of actors) {
        const n = a.node;
        n.visible = !a.gone;
        if (a.gone) { for (const l of a.lamps) l.mesh.material = lampOff[l.colour]; continue; }
        const y = ground.at(a.x, a.z);
        const hf = ground.at(a.x + a.dx * a.L / 2, a.z + a.dz * a.L / 2), hb = ground.at(a.x - a.dx * a.L / 2, a.z - a.dz * a.L / 2);
        n.position.set(a.x, y, a.z);
        n.rotation.set(0, 0, 0);
        n.rotateY(Math.atan2(a.dx, a.dz));
        n.rotateX(Math.atan2(hb - hf, a.L));
        // the light bar: one half lit, then the other, while the siren sounds
        const on = sirenOn(a), phase = Math.floor(clock / FLASH_S) % 2;
        for (const l of a.lamps) l.mesh.material = on && l.half === phase ? lampOn[l.colour] : lampOff[l.colour];
      }
    }

    // ---- what is heard ------------------------------------------------------------------------------------------------------
    const r1 = (x, n = 2) => +(+x).toFixed(n);
    function heard(x, z) {
      const out = [];
      for (const a of actors) {
        if (!sirenOn(a)) continue;
        const d = Math.hypot(a.x - x, a.z - z);
        if (d > SIREN_MAX_M) continue;
        out.push({ what: "siren", id: a.id, distance_m: r1(d, 1), gain: r1(Math.min(1, SIREN_REF_M / Math.max(d, 1e-6)), 3) });
      }
      return out;
    }
    const phaseOf = a => (a.gone ? "gone" : !a.started ? "waiting" : a.stage);
    const state = a => ({
      id: a.id, kind: a.kind, sign: a.sign, x: r1(a.x), z: r1(a.z), heading: r1(headingOf(a.dx, a.dz), 1), speed_mps: r1(a.v),
      siren: sirenOn(a), gone: a.gone, started: a.parked ? null : a.started, parked: a.parked, arrived: !!a.arrived,
      ...(a.waitFor ? { waiting_for: a.waitFor } : {}),
      // (a bus with a stop on its way: where it is in it, its dwell left, when it stopped and left, actor clock seconds)
      ...(a.stopS != null ? { phase: phaseOf(a), dwell_left: r1(Math.max(0, a.dwellLeft)), stopped_at: a.stoppedAt, left_at: a.leftAt } : {}),
    });

    return {
      actions: {
        place: list => place(list),
        clear() { clear(); return []; },
        list: () => actors.map(state),
        heard: (x, z) => heard(+x, +z),
        heardByWalker() { const w = walkerAt(); return w ? heard(w.x, w.z) : []; },
        roadBodies,
        bodyNear,
        bodyComing,
        standsAt,
        version: () => version,
        // the scene node of an actor (the page tests' pictures and bounds)
        node: id => actors.find(a => a.id === id)?.node ?? null,
        // each bus's signs: where (the decal's middle, world metres), which way it faces, and the words it shows
        signs: () => actors.filter(a => a.kind === "bus").map(a => {
          a.node.updateMatrixWorld(true);
          const faces = a.node.children.filter(o => o.name.includes(":sign-")).map(o => {
            const p = new THREE.Vector3(); o.getWorldPosition(p);
            const n = new THREE.Vector3(0, 0, 1).applyQuaternion(o.getWorldQuaternion(new THREE.Quaternion()));
            return { where: o.name.split(":").pop(), text: o.userData.text, x: r1(p.x), y: r1(p.y), z: r1(p.z), nx: r1(n.x, 3), nz: r1(n.z, 3) };
          });
          return { id: a.id, sign: a.sign, faces };
        }),
        //a task's buses with route signs are put up (gone or not, for the whole task): the random city buses
        // (no route sign) are kept off the street, so every bus in view is one of the task's (real-traffic reads it)
        signedBuses: () => actors.some(a => a.kind === "bus" && !!a.sign),
        lamps: id => (actors.find(a => a.id === id)?.lamps || []).map(l => ({ colour: l.colour, lit: l.mesh.material === lampOn[l.colour] })),
      },
      report: () => ({ actors: actors.length, moving: actors.filter(a => a.v > 0.05 && !a.gone).length,
        sirens: actors.filter(sirenOn).length, gone: actors.filter(a => a.gone).length, t: r1(clock, 3) }),
      update(dt) {
        if (!actors.length) return;
        clock += dt;
        for (const a of actors) step(a, dt);
        rebuild();
        pose();
      },
      dispose() {
        clear();
        stage.scene.remove(group);
        material.dispose(); lampGeo.dispose();
        shared.white?.dispose();
        for (const m of [...Object.values(lampOn), ...Object.values(lampOff)]) m.dispose();
      },
    };
  },
};
