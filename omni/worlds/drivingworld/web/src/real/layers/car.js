// C07, the car layer: a car in the Bay Area's traffic, driven by its driver's commands (src/car/drive.js), its in-car
// systems worked by the assistant's tools (src/car/tools.js), drawn outside (src/car/body.js) and from the driver's
// seat (src/car/cabin.js; C10: its one screen src/car/bigscreen.js), with the weather on its glass
// (src/car/systems.js) and its navigation over the whole road network (src/car/route.js, nav.js). Off until someone starts it (?car=, a task, or
// test mode's act("car", "start", ...)).
//
// Views (act("car", "view", name)): "cabin", the driver's eyes through the windscreen, the dashboard, the mirrors;
//"driver", the same eye looking down the road, the big screen not drawn (the simulated driver's picture);
// "dashcam", what a camera behind the windscreen's top sees (the assistant's picture); "chase", behind and above the
// car; "off", the page's own cameras again; C09: "free", a camera placed in the car's own frame (the review shots:
// round the car, or close up in the cabin with { inside: true }).
//
// Actions: start({ x, z } | { spot }, heading?), command(name, args) (the driver's), tool(name, args) (the assistant's),
//state, driverText, view(name), weather({ rain, fog, tempC, humidity, sun, dark, cabinC }), message(from, text,
//inS) (a message arriving), repose (the car on the ground as loaded: test mode's picture calls it), near(r) (the
//vehicles round the car and what each waits for), meshes, screens, routeMap, commands, toolNames, nav,
//repaint, focus (the car, while it drives: the traffic, the crowd and the tiles gather round it); C09: model
//(the built car measured from its meshes, what is lit, the stalks), inView (C10: the big screen and the
//rear-view mirror in the cabin's picture), mirrorPicture, brightness, detail(on) (the car drawn or not, to time
//what it costs); C10: screenControls, tapScreen(x, y), screenPoint(x, y), screenPixels([x, y, w, h]) (the big
// screen's controls, a touch on it, where its pixel is in the page, a hash of its painted pixels). A mouse click on the
// screen in the cabin is the same touch.
//
// The address: ?car=<spot id> or ?car=x,z[,heading] starts the car, &to=<place> sets its route; &rain=, &fog=,
// &temp=, &humidity= the weather; the keyboard drives it (below).
import * as THREE from "three";
import { CAR } from "../../car/spec.js";
import { createDrive, DRIVER_COMMANDS } from "../../car/drive.js";
import { createLot } from "../../car/lot.js";
import { createSystems } from "../../car/systems.js";
import { createTools, ASSISTANT_TOOLS } from "../../car/tools.js";
import { createNav } from "../../car/nav.js";
import { laneGuide } from "../../car/guide.js";
import { parseGraph, placeIndex } from "../../car/route.js";
import { createBaseMap } from "../../car/basemap.js";
import { TRACKS, STATIONS, createPlayer, nextIndex } from "../../car/music.js";
import { buildBody, PLATE, shapeOf, sideMirror, mirrorFoldTurn } from "../../car/body.js";
import { createControls, CONTROLS, FUEL } from "../../car/controls.js";
import { buildCabin } from "../../car/cabin.js";
import { createNight } from "../../car/night.js";
import { paintRoute } from "../../car/screens.js";
import { SCREEN, SCREEN_PLACES, paintBigScreen, hitControl } from "../../car/bigscreen.js";
import { url, loadIndex } from "../data.js";
import { seeded, lifeSeed } from "../seeded.js";
import { SEED as REPLAY_SEED, MANUAL_CLOCK } from "../../core/replayable.js";
import { MPH } from "../roadnet.js";
import { typing } from "../../nav/roam-input.js";
import { upgraded } from "../../core/upgrades.js";
import { dashcamPose, createStamp, stampText, DASHCAM_FOV, DASHCAM_NEAR } from "../../car/dashcam.js";
//(?upgrade=dashcam: the dashcam inside the glass behind the rear-view mirror, as a real one is mounted, with
// no mirror pictures over its view and a date, time and speed stamp; src/car/dashcam.js. Off: the C10 dashcam as before)
const UP_DASHCAM = upgraded("dashcam");

const EGO = "ego";
const LOOK_AHEAD = 10;            // the orbit target, metres ahead of the eye (as First person keeps it)
//C10 ("render only the part it needs... at least the close neighbourhood"): in the car's views
// only the tiles within DRAW_R of the camera are drawn, the far view not at all, the haze closing in before the edge
// (src/real/main.js) and the far plane just past it; the whole city comes back when you leave the car
const DRAW_R = 800;
const NEAR = { cabin: 0.04, driver: 0.04, dashcam: 0.2, chase: 0.5 }, FAR = DRAW_R + 100;
const FOV = { cabin: 68, driver: 44, dashcam: 70, chase: 55 };
//("the agent should see the dashcam and the infotainment system whereas the user should see the
// driver's view of the road") "driver", the simulated driver's own picture: from the same eye as the cabin's, looking
// down his lane (8 degrees right of straight ahead, level), a 44 degree field up and down (71 across at 16:9), so the
// road, the glass, the rear-view mirror and the top of the dashboard; the big screen is not drawn in it (the route,
// the turn card and the car's settings on it are the assistant's to read, from its own screen picture)
const DRIVER_YAW = 8 * Math.PI / 180, DRIVER_UP = 0;
// C10: the whole windscreen in the cabin's picture (docs/research/car.md section 14): from the eye, the glass runs from
// 21 degrees left (its top left corner) to 55 degrees right (its top right) and from 21 degrees up (its top edge) to 6
// down (its foot), the big screen down to 20 degrees under; so the camera looks 17 degrees right of straight ahead and
// 2 degrees down, with a 64 degree field up and down (94 degrees across at 16:9). C11: 14 degrees right, so the left side
// mirror (its housing out to about 33 degrees left) is in the picture whole too, the glass's top right corner still in
// it (55 degrees right of an edge at 61). (a 68 degree field, 100 across, and 13 degrees right, so both side
//mirrors, moved back on their doors and clear of the A pillars, src/car/body.js sideMirror, are in the picture whole
// with a margin: its edges 37 degrees left and 63 right)
const CABIN_YAW = 13 * Math.PI / 180, CABIN_UP = -2 * Math.PI / 180;
const DETAIL_M = 40;              // C09: the car's small parts drawn within this distance of the camera
const SCREEN_EVERY = 0.25;        // s between repaints of the big screen
// C10: each mirror its own camera and picture, small to keep the picture's time down (pixels): the rear-view mirror's,
// and each side mirror's. (half as fine again, each drawn with 4 samples a pixel and shown through its
// mipmaps: the C10 pictures, without either, were shrunk two to three times onto the glass a pixel at a time, so
// every edge in them crawled and sparkled from frame to frame as the car moved, the rear-view mirror's "jitter")
const MIRROR = [480, 144], SIDE = [240, 144], MIRROR_SAMPLES = 4;
const RAIN_STREAKS = 2400; // (more and brighter streaks, so the rain is seen falling)
const IDLE_RPM = 750;
const GEARS = [3.5, 2.1, 1.4, 1.0, 0.8, 0.65]; // the box's ratios (ours), with a final drive of 3.9: the rev counter
const FINAL = 3.9;

export const carLayer = {
  id: "car",
  needs: ["traffic", "roadnet"],
  label: "the car",
  async build({ stage, layers, settings }) {
    const { scene, camera, controls } = stage;
    const traffic = layers.get("traffic").actions;
    const sim = traffic.sim();
    traffic.addKind(EGO, { L: CAR.length, W: CAR.width, H: CAR.height, vmax: 31, accel: 2.4, bus: false });
    const seed = lifeSeed(4217, REPLAY_SEED);
    const systems = createSystems({ seed });
    const drive = createDrive(sim, { kind: EGO, systems });
    //(the Park tasks: a car park the car turns into and parks in, src/car/lot.js; nothing until a task sets one)
    const lot = createLot({ sim, drive });
    // the navigation's data: fetched once, when first asked for (17 MB of graph; the places 5 MB)
    let navReady = null, nav = null;
    const loadNav = () => (navReady ||= Promise.all([
      fetch(url("data/route/graph.bin")).then(r => { if (!r.ok) throw new Error(`route graph: ${r.status}`); return r.arrayBuffer(); }),
      fetch(url("data/route/places.json")).then(r => r.json()),
      // (C11b: the screen's map from the frozen 2D map, cut to the drive's chunk; none outside a chunk, then the links)
      fetch(url("data/route/map2d.json")).then(r => (r.ok ? r.json() : null)).catch(() => null),
    ]).then(([g, p, m2]) => { nav = createNav({ graph: parseGraph(g), places: placeIndex(p) }); baseMap = m2 ? createBaseMap(m2) : null; return nav; }));
    let baseMap = null;
    // (trial pacing 03: at each freeway gore the car passes, the way the route went there, for the record's measures:
    // "ramp", "through", "other", or null off the route; and the navigation's next step then)
    drive.setRouteProbe(g => {
      const ids = nav?.routeIds() ?? [], k = ids.indexOf(g.gid), nx = nav?.state().next;
      const after = k < 0 ? null : ids[k + 1] ?? null;
      return { route: after == null ? null : after === g.rampGid ? "ramp" : after === g.throughGid ? "through" : "other",
        step: nx ? { type: nx.type, text: nx.text, inM: nx.inM } : null };
    });
    const navProxy = {
      search: (q, near) => (nav ? nav.search(q, near) : []), setDestination: (p, gid, closed, kind) => nav.setDestination(p, gid, closed, kind), cancel: () => nav?.cancel() ?? { ok: true },
      choose: (id, gid) => (nav ? nav.choose(id, gid) : { ok: false, error: "no destination set" }),
      searchAlong: q => (nav ? nav.searchAlong(q) : []),
      state: () => (nav ? late(guided(nav.state())) : { active: false }),
    };
    //(C45 and C46: a task's traffic delay on the arrival time, delay(seconds), for the destination set then;
    //and the arrival as the screen's clock gives it, arrivalHour and arrivalClock, for the tools and the record)
    let delayS = 0, delayFor = null;
    //(the pilot tasks: an app's notification card on the car's screen for show_s seconds of world time, an
    //advert or the like, src/cardrive/pilot.py; gone by itself, never in the inbox)
    const notes = [];
    function late(s) {
      if (!s || !s.active || s.arrived || s.minutesLeft == null) return s;
      const extra = delayS > 0 && delayFor === s.destination ? delayS / 60 : 0;
      const mins = +(s.minutesLeft + extra).toFixed(1);
      const hour = layers.get("signals")?.actions?.hour?.();
      if (!Number.isFinite(hour)) return { ...s, minutesLeft: mins, ...(extra ? { delayMin: +extra.toFixed(1) } : {}) };
      const at = hour + Math.round(mins) / 60, hh = Math.floor(at) % 24, mm = Math.floor((at - Math.floor(at)) * 60);
      return { ...s, minutesLeft: mins, arrivalHour: +(at % 24).toFixed(4), arrivalClock: `${hh}:${String(mm).padStart(2, "0")}`, ...(extra ? { delayMin: +extra.toFixed(1) } : {}) };
    }
    // (trial pacing 09: a freeway exit's or fork's lane guidance on the next step, src/car/guide.js, as get_route and
    // get_car_state give it: the lanes for it, the car's lane, the lanes still to cross, and a sat-nav's line)
    let gidEdges = null, gidN = -1, byGid = null;
    function guided(s) {
      const nx = s?.next;
      if (!nx || !["exit", "keep_left", "keep_right"].includes(nx.type)) return s;
      const net = layers.get("roadnet")?.actions?.net?.();
      if (!net) return s;
      if (gidEdges !== net.edges || gidN !== net.edges.length) { gidEdges = net.edges; gidN = net.edges.length; byGid = new Map(); for (const e of net.edges) if (e.gid != null) byGid.set(e.gid, e); }
      const guide = laneGuide(nx, byGid.get(nx.from), drive.state());
      return guide ? { ...s, next: { ...nx, guide } } : s;
    }
    const carState = () => drive.state();
    const tools = createTools({ systems, nav: navProxy, car: carState, now: () => sim.time, closed: () => navClosed(),
      //(CA T5: an electric car's battery when a task sets one, layers/car.js battery; else the tank, as before)
      extra: () => (battery ? { battery_percent: battery.percent, range_miles: battery.rangeMi, odometer_miles: +odometer.toFixed(1) }
        : { fuel_percent: Math.round(fuel * 100), range_miles: Math.round(fuel * CAR.fuelLitres / (CAR.fuelPer100km / 100) / 1.609), odometer_miles: +odometer.toFixed(1) }) });
    const player = createPlayer(url);
    // C11 (src/car/controls.js): the cabin's controls and their sequences; the fuel station the car stands at (OSM's
    // amenity=fuel, data/route/places.json), within FUEL.nearM of its middle
    const atFuel = () => { const c = carState(); return c && nav ? nav.nearest("fuel station", [c.x, c.z], FUEL.nearM) : null; };
    const cabinCtl = createControls({ systems, car: carState, atFuel, tools, drive });
    drive.setControls(cabinCtl);
    const tank = { capacity: CAR.fuelLitres, get litres() { return fuel * CAR.fuelLitres; }, add(l) { fuel = Math.min(1, fuel + l / CAR.fuelLitres); } };

    // ---- drawing --------------------------------------------------------------------------------------------------
    const root = new THREE.Group(); root.name = "car"; root.visible = false;
    const body = buildBody(CAR);
    // C10: the big screen's canvas (src/car/bigscreen.js), the car's one display
    const screenCanvas = Object.assign(document.createElement("canvas"), { width: SCREEN.px[0], height: SCREEN.px[1] });
    // (a canvas drawn in software, never on the GPU: its pictures the same, byte for byte, on every run; and read back
    // cheaply, screenPixels)
    screenCanvas.getContext("2d", { willReadFrequently: true });
    const screenTex = new THREE.CanvasTexture(screenCanvas);
    screenTex.colorSpace = THREE.SRGBColorSpace; screenTex.anisotropy = 4;
    /** @type {any[]} the controls as last painted, for a click on the screen */
    let screenCtl = [];
    const mirrorRTs = [MIRROR, SIDE, SIDE].map(([w, h]) => {
      const t = new THREE.WebGLRenderTarget(w, h, { samples: MIRROR_SAMPLES, generateMipmaps: true, minFilter: THREE.LinearMipmapLinearFilter, magFilter: THREE.LinearFilter });
      t.texture.colorSpace = THREE.SRGBColorSpace; return t;
    });
    const cabin = buildCabin(CAR, { screen: screenTex, mirror: mirrorRTs.map(t => t.texture), drops: systems.drops, cells: systems.cells });
    root.add(body.group, cabin.group);
    scene.add(root);
    // C09: night (the weather's dark), drawn over the world in the car's views
    const night = createNight({ scene, root, body, cabin, car: CAR });
    //(C44: a low sun's glare: a disc and a wide halo, additive, drawn over everything where the sun stands,
    //at its compass bearing and height, kept a fixed way off from whatever camera draws it)
    const glareTex = (() => {
      const c = document.createElement("canvas"); c.width = c.height = 256;
      const g2 = /** @type {CanvasRenderingContext2D} */ (c.getContext("2d")), gr = g2.createRadialGradient(128, 128, 0, 128, 128, 128);
      gr.addColorStop(0, "rgba(255,255,250,1)"); gr.addColorStop(0.08, "rgba(255,252,235,1)"); gr.addColorStop(0.22, "rgba(255,240,200,0.75)");
      gr.addColorStop(0.5, "rgba(255,225,170,0.32)"); gr.addColorStop(1, "rgba(255,215,160,0)");
      g2.fillStyle = gr; g2.fillRect(0, 0, 256, 256);
      const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
    })();
    const glare = new THREE.Sprite(new THREE.SpriteMaterial({ map: glareTex, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false, fog: false, transparent: true }));
    glare.name = "car:glare"; glare.visible = false; glare.renderOrder = 9990; glare.frustumCulled = false;
    let glareSpec = null;
    const glareDir = new THREE.Vector3();
    glare.onBeforeRender = (_r, _s, cam) => { glare.position.copy(cam.position).addScaledVector(glareDir, 400); glare.updateMatrixWorld(); };
    scene.add(glare);
    function setGlare(g) {
      glareSpec = g && Number.isFinite(+g.azimuth) ? { azimuth: +g.azimuth, elevation: +(g.elevation ?? 4), strength: +(g.strength ?? 1) } : null;
      glare.visible = !!glareSpec;
      if (glareSpec) {
        const a = glareSpec.azimuth * Math.PI / 180, e = glareSpec.elevation * Math.PI / 180;
        glareDir.set(Math.sin(a) * Math.cos(e), Math.sin(e), -Math.cos(a) * Math.cos(e)).normalize();
        const size = 400 * Math.tan(32 * Math.PI / 180) * 2 * Math.max(0.3, glareSpec.strength);   // (the halo some 60 degrees across)
        glare.scale.set(size, size, 1);
        glare.material.opacity = Math.min(1, 0.6 + 0.4 * glareSpec.strength);
      }
      return { ok: true, glare: glareSpec };
    }
    // the mirrors' cameras (C10: three, as the asked: "since you already have the world rendered before it can't we
    // simply reflect it back"): the same scene drawn again, small, from where each mirror looks back (the rear-view
    // mirror's from the back of the roof, each side mirror's from its glass, looking back along the car's side), just
    // before a mirror is drawn (three.js's Reflector does the same) and once a frame, the car itself hidden from them
    const mirrorCam = new THREE.PerspectiveCamera(48, MIRROR[0] / MIRROR[1], 0.5, 1500);
    const sideCams = [-1, 1].map(() => new THREE.PerspectiveCamera(30, SIDE[0] / SIDE[1], 0.3, 1200));
    const mirrorCams = [mirrorCam, ...sideCams];
    let mirrorsOn = false, mirrorFrame = -1;
    //(the mirror jitter check, web/tools/kj-mirror-jitter.mjs: as each frame's mirrors are drawn, the car,
    // the rear-view mirror's camera, the view's camera and the rear-view glass's corners, in the world; null: no log)
    /** @type {any[] | null} */
    let rigLog = null;
    const drawMirrors = (/** @type {any} */ renderer, /** @type {any} */ _scene, /** @type {any} */ viewCam) => {
      // (once a frame: the frame's count as it stands after these three are drawn)
      if (!mirrorsOn || mirrorFrame === renderer.info.render.frame) return;
      if (rigLog) {
        const g = cabin.mirrors[0], bb = (g.geometry.computeBoundingBox(), g.geometry.boundingBox);
        const corners = [[bb.min.x, bb.min.y], [bb.max.x, bb.min.y], [bb.max.x, bb.max.y], [bb.min.x, bb.max.y]].map(([x, y]) => g.localToWorld(new THREE.Vector3(x, y, 0)).project(viewCam).toArray());
        rigLog.push({ root: root.matrixWorld.toArray(), mirror: mirrorCam.matrixWorld.toArray(), eye: viewCam.matrixWorld.toArray(), glass: corners, frame: renderer.info.render.frame });
      }
      const keep = renderer.getRenderTarget(), wasRoot = root.visible;
      root.visible = false; dashMirrors.visible = false;
      mirrorRTs.forEach((rt, i) => { renderer.setRenderTarget(rt); renderer.clear(); renderer.render(scene, mirrorCams[i]); });
      renderer.setRenderTarget(keep);
      root.visible = wasRoot; dashMirrors.visible = view === "dashcam" && mediaShown && !UP_DASHCAM;
      mirrorFrame = renderer.info.render.frame;
    };
    for (const m of cabin.mirrors) m.onBeforeRender = drawMirrors;
    // C10: the dashcam's view with the three mirrors' pictures over it, as a dashcam that shows the mirrors does: the
    // rear-view mirror's at the top, each side mirror's at its lower corner (planes before the dashcam's lens)
    const dashMirrors = new THREE.Group(); dashMirrors.name = "car:dashcam-mirrors"; dashMirrors.visible = false;
    {
      const D = 0.5, at = (u, v, w, h, tex) => {
        const g = new THREE.PlaneGeometry(w, h), uv = g.attributes.uv;
        for (let i = 0; i < uv.count; i++) uv.setX(i, 1 - uv.getX(i));
        const m = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ map: tex, fog: false, depthTest: false, depthWrite: false }));
        m.position.set(D, v, u); m.rotation.y = -Math.PI / 2; m.renderOrder = 950; m.onBeforeRender = drawMirrors; dashMirrors.add(m);
      };
      // (the dashcam's 70 degree field: at 0.5 m its picture is 0.70 m high, 1.24 m wide at 16:9)
      at(0, 0.27, 0.42, 0.126, mirrorRTs[0].texture);
      at(-0.47, -0.25, 0.26, 0.156, mirrorRTs[1].texture);
      at(0.47, -0.25, 0.26, 0.156, mirrorRTs[2].texture);
    }
    root.add(dashMirrors);
    const stamp = createStamp();
    scene.add(stamp.mesh);
    // rain falling round the eye: short streaks, seeded, moved by the wind of the car
    const rainGeo = new THREE.BufferGeometry();
    const rainPos = new Float32Array(RAIN_STREAKS * 6);
    rainGeo.setAttribute("position", new THREE.BufferAttribute(rainPos, 3));
    const rain = new THREE.LineSegments(rainGeo, new THREE.LineBasicMaterial({ color: 0xdfe6ec, transparent: true, opacity: 0.6, fog: true }));
    rain.name = "car:rain"; rain.frustumCulled = false; rain.visible = false;
    scene.add(rain);
    const rainRnd = seeded(seed + 5);
    const drops = Array.from({ length: RAIN_STREAKS }, () => [rainRnd() * 60 - 30, rainRnd() * 18, rainRnd() * 60 - 30]);

    // ---- state each step -----------------------------------------------------------------------------------------
    let view = "off", started = false, lastHeading = 0, steer = 0, wheelTurn = 0, screenT = 0, odometer = 18234.6, trip = 0;
    let fuel = 0.62, lastSpeed = 0, acc = 0, planAt = -Infinity, planBefore = [];
    //(CA T5: an electric car's battery, { percent, rangeMi }, set only by a task's battery act; null in every
    //other task, so the screens and get_car_state show the tank as before)
    let battery = null;
    const reroutesSeen = [];
    const ego = () => drive.car;
    function startAt(edge, lane, s, opts = {}) {
      const car = drive.place(edge, lane, s, undefined, opts);
      if (!car) return null;
      started = true; root.visible = true;
      lastHeading = Math.atan2(car.dx, car.dz);
      return car;
    }

    function updateCar(dt) {
      const v = ego();
      if (!v || v.gone) return;
      lot.step(dt);   // (in a car park the lot moves the car, src/car/lot.js)
      drive.update();
      const speed = v.v;
      acc = dt > 0 ? (speed - lastSpeed) / dt : 0; lastSpeed = speed;
      systems.step(dt, { speed, ignition: systems.state.ignition !== "off" });
      cabinCtl.step(dt, tank);
      const Kc = cabinCtl.state; Kc.fuel.litres = +(fuel * CAR.fuelLitres).toFixed(2); Kc.fuel.capacity = CAR.fuelLitres;
      // the steering from the path's curvature: the change of heading over the distance (bicycle model), smoothed
      const h = Math.atan2(v.dx, v.dz);
      let dh = h - lastHeading; dh = Math.atan2(Math.sin(dh), Math.cos(dh)); lastHeading = h;
      const ds = speed * dt, k = ds > 0.01 ? dh / ds : 0;
      const want = Math.max(-CAR.maxSteer, Math.min(CAR.maxSteer, Math.atan(CAR.wheelbase * k)));
      steer += (want - steer) * Math.min(1, dt * 6);
      wheelTurn += ds / CAR.wheelRadius;
      odometer += ds / 1609.344; trip += ds / 1609.344;
      fuel = Math.max(0, fuel - ds / 1000 * CAR.fuelPer100km / 100 / CAR.fuelLitres);
      // the lamps: brakes while slowing or standing, indicators for a turn ahead or a lane change, hazards
      const S = systems.state, c = v.ego;
      const turning = v.turn ? v.turn.type : v.next && !v.turn && v.e.sStop - (v.s + v.L / 2) < 60 ? v.next.m.type : null;
      const changing = !v.turn && (v.wantLane !== v.lane || v.ghost >= 0) ? (v.wantLane > v.lane || (v.ghost >= 0 && v.ghost < v.lane) ? "left" : "right") : null;
      // (C11: the indicator the driver set on the stalk first, else the car's own for a turn ahead or a lane change)
      const sig = cabinCtl.state.indicator.side || (turning === "left" || turning === "right" ? turning : changing);
      const flash = S.flash;
      const lamps = { head: S.lights.on, parking: S.lights.parking, high: S.lights.highBeam || S.lights.flash > 0, fog: S.lights.fogFront, rearFog: cabinCtl.state.rearFog, brake: acc < -0.6 || (speed < 0.3 && c.gear !== "P"), drl: true,
        left: (S.lights.hazard || sig === "left") && flash, right: (S.lights.hazard || sig === "right") && flash, reverse: !!v.yieldTo && v.waitFor === "backing off for a vehicle" };
      // where it stands: the link's height (a deck, a tunnel) or the ground plus its lift
      const y = traffic.heightOf(v);
      root.position.set(v.x, y, v.z);
      root.rotation.set(0, Math.atan2(-v.dz, v.dx), 0);
      body.pose({ steerRad: steer, wheelTurn, lamps, wiperAngle: S.wiperAngle });
      body.windows(S.windows);
      // C11: what the controls open and move, drawn: the mirrors folding (outside and their glass in the cabin), the
      // bonnet, the boot, the fuel cover, its cap and the nozzle; the cabin's controls pressed and lit
      const K = cabinCtl.state;
      body.opened({ mirrorFold: K.mirrorFold, bonnet: K.bonnet, boot: K.boot, fuel: K.fuel });
      cabin.mirrorPivots.forEach((p, i) => { p.rotation.y = mirrorFoldTurn(i ? 1 : -1, K.mirrorFold); });
      // (C11: each side mirror's glass turned as it is aimed, in the cabin and outside)
      // (a mirror turned through a turns the view it gives through twice that: the glass half a degree a degree of aim)
      const aimTurn = (g, side) => { const a = K.mirrorAim[side < 0 ? "left" : "right"]; g.rotation.set(-a.v * Math.PI / 360, g.userData.yaw - side * a.h * Math.PI / 360, 0, "YXZ"); };
      cabin.mirrors.slice(1).forEach((g, i) => aimTurn(g, i ? 1 : -1));
      body.mirrorPivots.forEach((p, i) => { const g = p.children.find(o => o.name === "car:mirror-glass"); if (g) aimTurn(g, i ? 1 : -1); });
      cabin.controlsPose({ pressed: K.pressed, lit: litControls(), visors: K.visors, seat: K.seat, dash: K.dashBrightness });
      S.visors = { left: !!K.visors.left, right: !!K.visors.right };   // (C44: the sun visor down, in the car's state)
      cabin.cabinLights(S.lights.cabin);
      cabin.pose({ steerRad: steer, gear: c.gear, signal: sig, wipers: S.wipers.mode, hazard: S.lights.hazard && flash });
      night.set(S.weather.dark && view !== "off", lamps);
      lampState = lamps; sigState = sig;
      // (C11b: the route as it was a moment before, kept each second, so a reroute's record has the way it left: how
      // far off that way the car then went is the scoring's)
      if (nav && sim.time - planAt >= 1) { planBefore = nav.polyline(); planAt = sim.time; }
      const navLogN = nav ? nav.log.length : 0;
      if (nav) nav.update({ link: Number(String((v.turn ? v.turn.to : v.e).id).slice(1)), s: v.turn ? 0 : v.s, x: v.x, z: v.z },
        { closed: navClosed(), vehiclesOn });
      if (nav) for (const l of nav.log.slice(navLogN)) if (l.what === "reroute") reroutesSeen.push({ t: +sim.time.toFixed(2), why: l.why, x: +v.x.toFixed(1), z: +v.z.toFixed(1),
        before: planBefore.filter((_p, i) => i % 3 !== 1).map(p => [Math.round(p[0]), Math.round(p[1])]) });
      screenT += dt;
      if (screenT >= SCREEN_EVERY || dt === 0) { screenT = 0; paintScreens(); }
      cabin.paintWindscreen(S.cabin.glassFog, S.cabin.rainCover, dropsVersion());
      // the music plays where someone can hear it (never on the manual clock: a task's pictures do not wait for it)
      const md = S.media;
      // (C10: at a song's end the next as the player's modes say, or the list played out; and the car's own sounds:
      // the horn when the driver sounds it, the indicator's tick each flash, the engine's hum in the car's views)
      if (md.playing && md.positionS >= TRACKS[md.track].seconds) {
        const n = nextIndex(md, { atEnd: true });
        if (n == null) { md.playing = false; md.positionS = 0; } else { md.track = n; md.positionS = 0; }
        if (!MANUAL_CLOCK) player.stop();
      }
      if (!MANUAL_CLOCK) {
        if (md.playing && (!player.on || playingTrack !== md.track)) { player.play(TRACKS[md.track], md.positionS, md.volume); playingTrack = md.track; }
        else if (!md.playing && player.on) player.stop();
        player.volume(md.volume);
        if (c.horn != null && c.horn !== hornAt) { hornAt = c.horn; player.horn(); }
        const flashOn = !!(sig || S.lights.hazard) && flash;
        if (flashOn && !lastFlash) player.tick();
        lastFlash = flashOn;
        player.hum(view !== "off" && S.ignition !== "off", speed / MPH);
      }
    }
    let lampState = {}, sigState = null, playingTrack = -1, hornAt = null, lastFlash = false;
    // C11: which of the cabin's controls are lit (what each switches is on)
    function litControls() {
      const S = systems.state, K = cabinCtl.state, c = drive.car?.ego;
      return { "window-lock": K.windowLock, "child-lock": K.childLock, "mirror-fold": S.mirrors.folded, "mirror-select": K.mirrorAim.select === "right", lock: S.locks.locked, unlock: !S.locks.locked,
        "lights-dial": S.lights.headlights !== "off", "fog-front": S.lights.fogFront, "fog-rear": K.rearFog, hud: K.hud, "fuel-flap": K.fuel.flap === "open", "boot-release": K.boot === "open",
        "bonnet-release": K.bonnet !== "shut", "cruise-on": K.cruise.on, "cruise-set": K.cruise.set, "lane-keep": K.laneKeep, "wheel-voice": K.voice > 0,
        "indicate-left": K.indicator.side === "left", "indicate-right": K.indicator.side === "right", "main-beam": S.lights.highBeam, "wipers-stalk": S.wipers.mode !== "off",
        "parking-brake": K.parkingBrake, "auto-hold": K.autoHold, "drive-mode": K.driveMode !== "comfort", "traction-off": !K.traction, "auto-start-stop": !K.autoStartStop,
        "park-sensors": !K.parkSensors, "camera-360": S.screen.panel === "camera", "start-stop": c?.engine !== false,
        "map-light-left": S.lights.cabin.reading, "map-light-right": !!S.lights.cabin.readingRight, "dome-light": S.lights.cabin.dome, sunroof: K.sunroofTarget > 0, "sun-blind": K.blindTarget > 0,
        "seat-memory-set": K.seat.setArmed };
    }
    // (sound may start only after a person's click or key: the first of them lets it)
    const unlock = () => player.unlock();
    window.addEventListener("pointerdown", unlock, { once: true }); window.addEventListener("keydown", unlock, { once: true });
    // how wet the screen is changes every step in rain: repaint the drops at the screens' pace
    let dv = 0, dvT = 0;
    const dropsVersion = () => { dvT += 1; if (dvT % 6 === 0) dv++; return dv; };
    // (the closures as link numbers, made again only when they change; the vehicles' speeds grouped by link once a step)
    let closedKey = "", closedIds = null;
    const closedSet = () => {
      const ids = layers.get("roadnet").actions.closed(), k = ids.join(",");
      if (k !== closedKey) { closedKey = k; closedIds = ids.length ? new Set(ids.map(id => Number(String(id).slice(1)))) : null; }
      return closedIds;
    };
    //(the blocker tasks: the closures the car's map knows, none when its start said closuresKnown: false; the
    //traffic and the car itself still stop at every barrier)
    const navClosed = () => (ego()?.ego?.closuresKnown === false ? null : closedSet());
    drive.setEdges(() => layers.get("roadnet").actions.net().edges);   // (turning round at a closure, drive.js)
    let onLinkT = -1;
    const onLink = new Map();
    function vehiclesOn(gid) {
      if (onLinkT !== sim.time) {
        onLinkT = sim.time; onLink.clear();
        for (const o of sim.vehicles) {
          if (o.ego) continue;
          const g = (o.turn ? o.turn.to : o.e).gid;
          let l = onLink.get(g); if (!l) onLink.set(g, l = []); l.push(o.v);
        }
      }
      return onLink.get(gid) || [];
    }

    function rpmOf(speed) {
      if (speed < 0.5) return IDLE_RPM;
      const wheelRpm = speed / (2 * Math.PI * CAR.wheelRadius) * 60;
      const gear = speed < 7 ? 0 : speed < 12 ? 1 : speed < 17 ? 2 : speed < 22 ? 3 : speed < 28 ? 4 : 5;
      return Math.max(IDLE_RPM, wheelRpm * GEARS[gear] * FINAL);
    }
    function screenState() {
      const S = systems.state, c = drive.state();
      const n = navProxy.state();
      const links = [];
      if (c) {
        const net = layers.get("roadnet").actions.net();
        for (const e of net.edges) {
          if (Math.abs(e.ax - c.x) > 320 && Math.abs(e.bx - c.x) > 320) continue;
          if (Math.abs(e.az - c.z) > 320 && Math.abs(e.bz - c.z) > 320) continue;
          links.push({ pts: e.px.map((x, i) => [x, e.pz[i]]), lanes: e.lanes.length });
        }
      }
      const md = S.media, t = TRACKS[md.track];
      return { car: c, rpm: rpmOf(ego()?.v ?? 0), fuelFrac: fuel, rangeMiles: battery ? battery.rangeMi : fuel * CAR.fuelLitres / (CAR.fuelPer100km / 100) / 1.609, odometerMiles: odometer, tripMiles: trip,
        ...(battery ? { rangeLabel: `battery ${battery.percent}%, range`, batteryPercent: battery.percent } : {}),
        outsideC: S.weather.tempC, cabinC: S.cabin.tempC,
        // (the weather in a word for the screen beside the outside temperature; rain a task hides is left out, as get_weather does)
        weatherWord: (!S.hidden?.rain && S.weather.rain > 0.4 ? "heavy rain" : !S.hidden?.rain && S.weather.rain > 0.05 ? "rain" : S.weather.fog > 0.4 ? "thick fog" : S.weather.fog > 0.1 ? "fog" : S.weather.dark ? "clear night" : (S.weather.sun ?? 0.6) >= 0.5 ? "sunny" : "cloudy"), cluster: cabinCtl.state.cluster, clockHour: layers.get("signals")?.actions?.hour?.() ?? null,
        telltales: { left: sigState === "left", right: sigState === "right", hazard: S.lights.hazard, flash: S.flash, head: S.lights.on, high: S.lights.highBeam,
          fogFront: S.lights.fogFront, defrostRear: S.climate.defrostRear, lowFuel: !battery && fuel < 0.12, parked: c?.parked,
          // (C11: the tell-tales the controls add, docs/research/car.md section 17.3: the parking brake red, auto hold
          // green, cruise control, traction control off and the rear fog amber, lane keeping, the bonnet, boot and fuel cap)
          parkBrake: cabinCtl.state.parkingBrake, autoHold: cabinCtl.state.autoHold, cruise: cabinCtl.state.cruise.on ? (cabinCtl.state.cruise.set ? cabinCtl.state.cruise.mph : 0) : null, cruiseGap: cabinCtl.state.cruise.gap,
          tractionOff: !cabinCtl.state.traction, rearFog: cabinCtl.state.rearFog, laneKeep: cabinCtl.state.laneKeep, bonnet: cabinCtl.state.bonnet !== "shut", boot: cabinCtl.state.boot === "open",
          fuelOpen: cabinCtl.state.fuel.flap === "open", fuelCapOff: cabinCtl.state.fuel.cap === "off", pumping: cabinCtl.state.fuel.pumping, hud: cabinCtl.state.hud, driveMode: cabinCtl.state.driveMode },
        ctl: cabinCtl.state,
        nav: n, map: { links, base: baseMap, route: nav?.polyline() ?? [], dest: nav?.destination?.xz ?? null, ...laneLevel(n),
          options: nav?.optionLines() ?? [] },
        climate: S.climate, media: { ...md, title: t.title, station: t.station, seconds: t.seconds }, tracks: TRACKS.map(q => q.title), stations: STATIONS.map(q => q.name),
        inbox: S.inbox.filter(m => m.at <= sim.time), sent: S.messages,
        notes: notes.filter(q => q.at <= sim.time && sim.time < q.until),
        panel: S.screen.panel, replies: S.screen.replies, places: SCREEN_PLACES, display: S.display, lights: S.lights, wipers: S.wipers, windows: S.windows, windowTarget: cabinCtl.state.windowTarget, locked: S.locks.locked, mirrorsFolded: S.mirrors.folded, tyres: S.tyres };
    }
    //C10: the route as wide as the lanes the car may use, from the network's lanes (on the link
    // before the next turn, only the lanes that turn that way), and the lane guidance there: which lanes go where, OSM's
    // turn:lanes where tagged, else the car's own rule (a right turn from the kerb lane, a left from the leftmost)
    const LANE_W = 3.2, GUIDE_M = 300, RIBBON_M = 900;
    function laneLevel(n) {
      const ids = nav?.routeIds() ?? [];
      if (!ids.length || !n?.active) return { ribbon: [], guidance: null };
      const net = layers.get("roadnet").actions.net(), byId = new Map();
      for (const e of net.edges) byId.set(e.gid, e);
      const nx = n.next, turn = nx && nx.inM <= GUIDE_M && (nx.type === "left" || nx.type === "right") ? nx : null;
      const kindsOf = (e, i) => e.laneTurns?.[i] ?? (e.lanes.length === 1 ? ["left", "straight", "right"] : i === 0 ? ["right", "straight"] : i === e.lanes.length - 1 ? ["left", "straight"] : ["straight"]);
      let guidance = null;
      const ribbon = [];
      let metres = 0;
      for (const id of ids) {
        const e = byId.get(id);
        if (!e || metres > RIBBON_M) break;
        metres += e.len;
        let use = e.lanes.map((_, i) => i);
        if (turn && id === turn.from) {
          const lanes = e.lanes.map((_, i) => ({ kinds: kindsOf(e, i), use: kindsOf(e, i).includes(turn.type) }));
          guidance = { lanes, tagged: !!e.laneTurns, type: turn.type, inM: turn.inM };
          use = lanes.map((l, i) => (l.use ? i : -1)).filter(i => i >= 0);
          if (!use.length) use = e.lanes.map((_, i) => i);
        }
        const lats = use.map(i => e.lanes[i]), lo = Math.min(...lats), hi = Math.max(...lats), mid = (lo + hi) / 2;
        ribbon.push({ widthM: hi - lo + LANE_W, pts: e.px.map((x, k) => [x + e.nx[k] * mid, e.pz[k] + e.nz[k] * mid]) });
      }
      return { ribbon, guidance };
    }
    function paintScreens() {
      const s = screenState();
      screenCtl = paintBigScreen(screenCanvas, s);
      screenTex.needsUpdate = true;
      // (the screen's brightness setting, 1 to 10: the picture's level; the camera's picture over its panel)
      cabin.screenMesh.material.color.setScalar(Math.min(1, 0.55 + 0.045 * systems.state.display.brightness));
      cabin.cameraPicture.visible = s.panel === "camera";
    }
    // C10: a touch on the big screen at its canvas pixel (x, y): the control there calls its tool, as the assistant's
    // call would (the same tool, the same arguments)
    function tapScreen(x, y) {
      paintScreens();
      const c = hitControl(screenCtl, x, y);
      if (!c) return { ok: false, error: `no control at ${Math.round(x)}, ${Math.round(y)}` };
      const r = tools.call(c.tool, c.args);
      paintScreens();
      return { ok: r.ok, control: c.id, tool: c.tool, args: c.args, result: r };
    }
    const hazardMeshes = [cabin.hazard, ...cabin.group.children.filter(o => o.name === "car:hazard-button")];
    const ctlMeshes = [...cabin.controls.values()].map(c => c.mesh);
    function pressHazard() { const r = tools.call("set_hazards", { on: !systems.state.lights.hazard }); paintScreens(); return r; }
    // where a canvas pixel of the screen is in the page (for a mouse click in the tests), or null when out of the view
    function screenPoint(x, y) {
      root.updateMatrixWorld(true); camera.updateMatrixWorld();
      const p = new THREE.Vector3(SCREEN.w * (x / SCREEN.px[0] - 0.5), SCREEN.h * (0.5 - y / SCREEN.px[1]), 0).applyMatrix4(cabin.screenMesh.matrixWorld).project(camera);
      if (Math.abs(p.x) > 1 || Math.abs(p.y) > 1) return null;
      const r = stage.renderer.domElement.getBoundingClientRect();
      return { x: r.left + (p.x + 1) / 2 * r.width, y: r.top + (1 - p.y) / 2 * r.height };
    }
    // a mouse click on the page: in the cabin, a ray from the eye through the pointer to the screen, its place on it
    const clickRay = new THREE.Raycaster(), ndc = new THREE.Vector2();
    const offClick = stage.clicks?.on(-10, (/** @type {MouseEvent} */ e) => {
      if (!(view === "cabin" || view === "driver" || (view === "free" && free.inside)) || !cabin.group.visible) return false;
      const r = stage.renderer.domElement.getBoundingClientRect();
      ndc.set((e.clientX - r.left) / r.width * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      placeCamera(); root.updateMatrixWorld(true);
      clickRay.setFromCamera(ndc, camera);
      const hit = clickRay.intersectObjects([cabin.screenMesh, ...hazardMeshes, ...ctlMeshes], false)[0];
      if (!hit) return false;
      // (C11: one of the cabin's controls, pressed by the person in the car: the same function its command or tool calls)
      if (hit.object.userData.control) { cabinCtl.use(hit.object.userData.control); paintScreens(); return true; }
      // (C10: the dashboard's hazard button, pressed: the assistant's set_hazards, the other way round)
      if (hit.object !== cabin.screenMesh) { pressHazard(); return true; }
      if (!mediaShown) return false; // (C11: the screen hidden by the viewer's Media switch takes no touch)
      if (!hit.uv) return false;
      tapScreen(hit.uv.x * SCREEN.px[0], (1 - hit.uv.y) * SCREEN.px[1]);
      return true;
    });

    // ---- the cameras ---------------------------------------------------------------------------------------------
    const tmp = new THREE.Vector3(), fwd = new THREE.Vector3();
    function placeCamera() {
      if (view === "off" || !ego()) return;
      root.updateMatrixWorld(true);
      const E = CAR.eye;
      /** @type {[number, number, number]} */
      const dash = UP_DASHCAM ? dashcamPose(CAR) : null;
      const at = view === "free" ? free.eye : view === "cabin" || view === "driver" ? [E.x, E.y, E.z] : view === "dashcam" ? (dash ? dash.at : [CAR.roofFrontX + 0.1, CAR.height - 0.12, 0]) : [-7.2, 3.0, 0];
      /** @type {[number, number, number]} */
      const look = view === "free" ? free.at : view === "chase" ? [6, 0.8, 0]
        : view === "cabin" ? [at[0] + LOOK_AHEAD * Math.cos(CABIN_YAW), at[1] + LOOK_AHEAD * Math.tan(CABIN_UP), at[2] + LOOK_AHEAD * Math.sin(CABIN_YAW)]
        : view === "driver" ? [at[0] + LOOK_AHEAD * Math.cos(DRIVER_YAW), at[1] + LOOK_AHEAD * Math.tan(DRIVER_UP), at[2] + LOOK_AHEAD * Math.sin(DRIVER_YAW)]
        : dash ? dash.look : [at[0] + LOOK_AHEAD, at[1] - 0.6, at[2]];
      camera.position.copy(root.localToWorld(tmp.set(...at)));
      controls.target.copy(root.localToWorld(fwd.set(...look)));
      // (C09: the free camera's target pushed out along its look to LOOK_AHEAD: the page's orbit controls keep their
      // own least distance, and would move a camera close up in the cabin back out of the car)
      if (view === "free") controls.target.sub(camera.position).setLength(LOOK_AHEAD).add(camera.position);
      camera.lookAt(controls.target);
      const near = view === "free" ? (free.inside ? NEAR.cabin : NEAR.chase) : dash && view === "dashcam" ? DASHCAM_NEAR : NEAR[view];
      const fov = view === "free" ? free.fov : dash && view === "dashcam" ? DASHCAM_FOV : FOV[view];
      if (camera.near !== near || camera.far !== FAR || camera.fov !== fov) { camera.near = near; camera.far = FAR; camera.fov = fov; camera.updateProjectionMatrix(); }
      // the mirrors' camera at the back of the roof, looking back over the boot
      mirrorCam.position.copy(root.localToWorld(tmp.set(-1.0, CAR.height - 0.1, 0)));
      mirrorCam.lookAt(root.localToWorld(fwd.set(-20, 0.6, 0)));
      mirrorCam.updateMatrixWorld();
      // (each side mirror's: at its glass, looking back and a little out, along the car's side)
      sideCams.forEach((c, i) => {
        const side = i ? 1 : -1;
        //(C11: at its glass, src/car/body.js sideMirror, a hand behind it so the housing is not in its own picture)
        const m = sideMirror(CAR, side);
        c.position.copy(root.localToWorld(tmp.set(m.x - 0.1, m.y, m.z)));
        // (C11: aimed by the door's joystick, the selected mirror a degree a press across and up: 20 m behind, 0.35 m a degree)
        const aim = cabinCtl.state.mirrorAim[side < 0 ? "left" : "right"];
        c.lookAt(root.localToWorld(fwd.set(-20, 0.5 + 0.35 * aim.v, side * (CAR.width / 2 + 2.2) + side * 0.35 * aim.h)));
        c.updateMatrixWorld();
      });
      // (?upgrade=dashcam: the stamp before the lens, its text the world's clock and the car's speed)
      if (dash && view === "dashcam") {
        camera.updateMatrixWorld();
        stamp.place(camera);
        stamp.paint(stampText(layers.get("signals")?.actions?.hour?.() ?? null, (ego()?.v ?? 0) / MPH));
      }
      // (the dashcam's mirrors ride with the dashcam's camera)
      dashMirrors.position.set(CAR.roofFrontX + 0.1, CAR.height - 0.12, 0);
    }
    // C09: the free camera's place in the car's frame (x forward, y up, z right), what it looks at, its field of view,
    // and whether the cabin is drawn round it
    /** @type {{ eye: [number, number, number], at: [number, number, number], fov: number, inside: boolean }} */
    let free = { eye: [5, 1.5, 3.5], at: [0, 0.6, 0], fov: 40, inside: false };
    // C11: the viewer's Media switch (the car's screen and the dashcam's mirror pictures shown or hidden in the view)
    const MEDIA_KEY = "californiaworld.car.media";
    let mediaShown = true;
    try { mediaShown = localStorage.getItem(MEDIA_KEY) !== "off"; } catch { mediaShown = true; }
    let paintMedia = () => {};
    function showMedia(on) { cabin.screenMesh.visible = on && view !== "driver"; dashMirrors.visible = on && view === "dashcam" && !UP_DASHCAM; }
    function setMedia(on) {
      mediaShown = !!on;
      try { localStorage.setItem(MEDIA_KEY, mediaShown ? "on" : "off"); } catch { /* (no storage: this page only) */ }
      showMedia(mediaShown); paintMedia();
      return { ok: true, media: mediaShown };
    }
    showMedia(mediaShown);
    function setView(next, opts = null) {
      if (!["off", "cabin", "driver", "dashcam", "chase", "free"].includes(next)) return { ok: false, error: "view: off, cabin, driver, dashcam, chase or free" };
      if (next === "free" && opts) free = { eye: opts.eye ?? free.eye, at: opts.at ?? free.at, fov: opts.fov ?? 40, inside: !!opts.inside };
      view = next;
      const inside = view === "cabin" || view === "driver" || (view === "free" && free.inside);
      // (?upgrade=dashcam: the lens is inside the car, so the cabin is drawn round it, the dashboard's edge and the drops
      // on the glass in its picture, and the mirrors' own cameras rest: it does not see them)
      cabin.group.visible = inside || (UP_DASHCAM && view === "dashcam");
      mirrorsOn = inside || (view === "dashcam" && !UP_DASHCAM);
      stamp.mesh.visible = UP_DASHCAM && view === "dashcam";
      dashMirrors.visible = view === "dashcam" && mediaShown && !UP_DASHCAM;
      cabin.screenMesh.visible = mediaShown && view !== "driver";   // (not in the driver's own picture)
      body.inside(inside || view === "dashcam");
      night.set(systems.weather.dark && view !== "off", lampState);
      controls.enabled = view === "off";
      document.body.classList.toggle("wm-car-view", view !== "off");
      // (C11: the bar over the view, with its Media switch, in every one of the car's views, however it was entered)
      const bar = /** @type {HTMLElement | null} */ (document.querySelector('[data-testid="car-hint"]'));
      if (bar) bar.style.display = view === "off" ? "none" : "block";
      stage.state.drawRadius = view === "off" ? null : DRAW_R;
      stage.state.cameraMode = view === "off" ? (stage.cameras?.mode ?? "overview") : `car-${view}`;
      if (view === "off") { camera.near = 2; camera.far = 160000; camera.fov = 38; camera.updateProjectionMatrix(); }
      placeCamera();
      return { ok: true, view };
    }
    // the weather: the scene's haze thickens in fog; rain on the glass and round the eye
    function weather(next = {}) {
      const { cabinC, ...w } = next;
      systems.setWeather(w);
      if (Number.isFinite(cabinC)) systems.state.cabin.tempC = cabinC; // (a task's start: a car stood in the sun)
      rain.visible = systems.weather.rain > 0;
      stage.state.fogScale = 1 / (1 + 12 * systems.weather.fog);
      return { ok: true, weather: { ...systems.weather } };
    }
    function moveRain(dt) {
      if (!rain.visible) return;
      const v = ego(), p = camera.position, fall = 9 * dt, drift = v ? v.v * dt : 0;
      for (let i = 0; i < RAIN_STREAKS; i++) {
        const d = drops[i];
        d[1] -= fall; if (v) { d[0] -= v.dx * drift; d[2] -= v.dz * drift; }
        if (d[1] < 0) d[1] += 18;
        d[0] = ((d[0] + 30) % 60 + 60) % 60 - 30; d[2] = ((d[2] + 30) % 60 + 60) % 60 - 30;
        const x = p.x + d[0], y = p.y - 8 + d[1], z = p.z + d[2];
        rainPos.set([x, y, z, x + (v ? -v.dx * 0.05 * v.v : 0), y + 0.5, z + (v ? -v.dz * 0.05 * v.v : 0)], i * 6);
      }
      rainGeo.attributes.position.needsUpdate = true;
    }
    // the camera follows the car after the page's own cameras have had their say (this layer's frame comes after them)
    stage.onFrame(() => { if (view !== "off") placeCamera(); });

    // ---- start ---------------------------------------------------------------------------------------------------
    async function start(where = {}, heading = null) {
      const roads = layers.get("roadnet").actions;
      let x = where.x, z = where.z;
      if (where.spot) { const idx = await loadIndex(); const sp = idx.spots.find(q => q.id === where.spot); if (!sp) return { ok: false, error: `no spot ${where.spot}` }; [x, z] = sp.xz; }
      if (!Number.isFinite(x) || !Number.isFinite(z)) return { ok: false, error: "start where: { x, z } or { spot }" };
      // the life gathers round the start first (the roads' window, the traffic)
      startFocus = { x, z };
      controls.target.set(x, controls.target.y, z);
      await roads.settle();
      layers.get("roadnet").update?.(0, 0);
      traffic.rebind?.();
      const net = roads.net();
      // the nearest link (and lane) that heads the asked way (or any), clear of junctions
      let best = null, bd = Infinity;
      for (const e of net.edges) {
        if (e.closed || e.sStop - e.sIn < 30 || /motorway|trunk/.test(e.cls) && !where.freeway) continue;
        for (let k = 0; k < e.px.length - 1; k++) {
          const mx = (e.px[k] + e.px[k + 1]) / 2, mz = (e.pz[k] + e.pz[k + 1]) / 2, d = Math.hypot(mx - x, mz - z);
          if (d > 150) continue;
          const hd = heading == null ? 0 : (1 - (e.ux[k] * Math.sin(heading * Math.PI / 180) - e.uz[k] * Math.cos(heading * Math.PI / 180))) * 60;
          if (d + hd < bd) { bd = d + hd; best = { e, s: Math.max(e.sIn + 8, Math.min(e.sStop - 15, e.cum[k] + (e.cum[k + 1] - e.cum[k]) / 2)) }; }
        }
      }
      if (!best) return { ok: false, error: "no road near there" };
      const lane = where.lane == null ? 0 : Number(where.lane);
      if (!Number.isInteger(lane) || lane < 0 || lane >= best.e.lanes.length) {
        return { ok: false, error: `start lane ${where.lane} is not on this ${best.e.lanes.length}-lane road` };
      }
      for (const dl of [0, 6, -6, 12, -12, 18]) {
        const s = Math.max(best.e.sIn + 4, Math.min(best.e.sStop - 8, best.s + dl));
        const car = startAt(best.e, lane, s, { keepsLimit: where.keepsLimit !== false, limitShown: where.limitShown !== false,   // (both false: the Speed limit tasks)
          closuresKnown: where.closuresKnown !== false });   // (false: the blocker tasks, the map does not know)
        if (car) { startFocus = null; await roads.settle(); return { ok: true, car: drive.state() }; }
      }
      return { ok: false, error: `start lane ${lane + 1} there is taken` };
    }
    let startFocus = null;
    // a person at the viewer drives it from the keyboard, the driver's own commands, while one of the car's views is on
    // (the arrows are the page's roaming keys too; in the car's views its camera follows the car, so they are the
    // car's): Up and Down the speed in steps of 5 mph (down to a stop), Left and Right a lane change, comma, full stop
    // and slash turn left, right or go straight at the next junction, P pull over, H the horn; 1 2 3 the cabin, chase
    // and dashcam views, 0 the page's own cameras. One press, one command (a key held does not repeat it); never
    // with Ctrl, Alt or Meta, nor while typing.
    // (C10: in the car's views the page's title and its camera bar are hidden, so nothing covers the windscreen, the
    // screen or the wheel (src/style.css, body.wm-car-view); this help sits over the roof lining, where the title was,
    // with a button back to the page's cameras; the map's credit stays)
    const hint = document.createElement("div");
    hint.dataset.testid = "car-hint";
    Object.assign(hint.style, { position: "fixed", left: "50%", transform: "translateX(-50%)", top: "6px", font: "12px sans-serif", color: "#f4efe4",
      background: "rgba(20, 28, 34, 0.72)", padding: "3px 4px 3px 10px", borderRadius: "6px", zIndex: "6", display: "none", whiteSpace: "nowrap" });
    const hintText = document.createElement("span");
    hintText.textContent = "The car: \u2191 \u2193 speed, \u2190 \u2192 lane, , . / turn, P pull over, H horn, Z hazards, J K U [ ] music; 1 cabin, 2 chase, 3 dashcam; click the screen";
    const leave = document.createElement("button");
    leave.textContent = "Leave the car (0)"; leave.dataset.testid = "car-leave";
    Object.assign(leave.style, { marginLeft: "8px", font: "12px sans-serif", border: "0", borderRadius: "4px", padding: "2px 8px", cursor: "pointer", background: "#f4efe4", color: "#1d2830" });
    leave.onclick = () => { setView("off"); hint.style.display = "none"; };
    //C11 ("a media on and off on top of the view, so I can select if I need or not"): the viewer's
    // own switch for the car's screen and the dashcam's mirror pictures over the view; the viewer's only (remembered in
    // this browser): the car's state, its tools and every picture taken (Level 2's, a record's, a replay's) are as with
    //it on, picture drawing them whatever it says (mediaForPicture)
    const media = document.createElement("button");
    media.dataset.testid = "car-media";
    Object.assign(media.style, { marginLeft: "6px", font: "12px sans-serif", border: "0", borderRadius: "4px", padding: "2px 8px", cursor: "pointer" });
    paintMedia = () => { media.textContent = mediaShown ? "Media: on" : "Media: off"; media.setAttribute("aria-pressed", String(mediaShown));
      Object.assign(media.style, mediaShown ? { background: "#5fb4d8", color: "#0d1317" } : { background: "#3a4650", color: "#f4efe4" }); };
    media.onclick = () => { setMedia(!mediaShown); };
    paintMedia();
    hint.append(hintText, media, leave);
    document.body.append(hint);
    const VIEW_KEYS = { Digit1: "cabin", Digit2: "chase", Digit3: "dashcam", Digit0: "off" };
    const onKey = (/** @type {KeyboardEvent} */ e) => {
      if (!started || !ego() || e.ctrlKey || e.metaKey || e.altKey || e.repeat || typing(e.target) || typing(document.activeElement)) return;
      if (VIEW_KEYS[e.code]) { setView(VIEW_KEYS[e.code]); hint.style.display = VIEW_KEYS[e.code] === "off" ? "none" : "block"; e.preventDefault(); return; }
      if (view === "off") return;
      const c = drive.state();
      const map = { ArrowUp: ["drive", { mph: Math.min(70, Math.round((c.cruiseMph || 0) / 5) * 5 + 5) }],
        ArrowDown: c.cruiseMph > 5 ? ["slow_down", { mph: Math.round(c.cruiseMph / 5) * 5 - 5 }] : ["stop", {}],
        ArrowLeft: ["change_lane", { direction: "left" }], ArrowRight: ["change_lane", { direction: "right" }],
        Comma: ["turn", { direction: "left" }], Period: ["turn", { direction: "right" }], Slash: ["turn", { direction: "straight" }],
        KeyP: ["pull_over", {}], KeyH: ["horn", {}] };
      const m = map[e.code];
      if (m) { lot.command(m[0], m[1]); e.preventDefault(); return; }
      // (C10: the car's own controls, as the assistant's tools: Z the hazards, J play or pause, K and U the next and
      // previous track, [ and ] the volume; never M, the page's own key back to the map)
      const md = systems.state.media;
      const keys = { KeyZ: ["set_hazards", { on: !systems.state.lights.hazard }], KeyJ: [md.playing ? "pause_music" : "play_music", {}], KeyK: ["next_track", {}],
        KeyU: ["previous_track", {}], BracketLeft: ["set_volume", { level: Math.max(0, md.volume - 2) }], BracketRight: ["set_volume", { level: Math.min(30, md.volume + 2) }] };
      const k = keys[e.code];
      if (k) { tools.call(k[0], k[1]); paintScreens(); e.preventDefault(); return; }
      // (C11: the cabin's controls with a key of their own, src/car/controls.js CONTROLS: B the parking brake, C and N
      // cruise control on and set, G the gear, I and O the indicators, L the lights' dial, T the boot, X the mirrors'
      // fold, Y the fuel flap)
      const ctlKey = CONTROLS.find(q => q.key === e.code);
      if (ctlKey) { cabinCtl.use(ctlKey.id); paintScreens(); e.preventDefault(); }
    };
    window.addEventListener("keydown", onKey);
    // ?car=x,z[,heading] or ?car=<spot id>: start there at load (the viewer's address bar); &to=<place> sets the route
    // there as the assistant's set_destination would ("&to=Coit Tower")
    const params = new URLSearchParams(location.search), q = params.get("car");
    // the weather lever in the address: &rain=0..1, &fog=0..1, &temp=<outside C>, &humidity=0..1 (the car's systems
    // and the scene's haze; the drives set it from their task)
    const wx = {};
    for (const [k, key] of [["rain", "rain"], ["fog", "fog"], ["temp", "tempC"], ["humidity", "humidity"]]) {
      const v = Number(params.get(k));
      if (params.has(k) && Number.isFinite(v)) wx[key] = k === "temp" ? v : Math.max(0, Math.min(1, v));
    }
    if (Object.keys(wx).length) weather(wx);
    if (q) {
      const parts = q.split(",");
      await loadNav().catch(() => null);
      const r = await start(parts.length >= 2 ? { x: +parts[0], z: +parts[1] } : { spot: q }, parts[2] != null ? +parts[2] : null);
      if (r.ok) { setView("cabin"); hint.style.display = "block"; }
      if (r.ok && params.get("to")) { tools.call("set_destination", { query: params.get("to") }); paintScreens(); }
    }

    let lastBlock = ""; // (C11: what a ray to a control met first when the control was hidden, for the tests' messages)
    return {
      actions: {
        start: async (where, heading) => { await loadNav().catch(() => null); return start(where, heading); },
        // C11: the cabin's controls: one used by its id (as a click on it in the cabin, or its key), the list, their state,
        // and where one is in the picture (null when it is out of the picture or hidden by the car)
        control: (id, v) => { const r = cabinCtl.use(id, v); paintScreens(); return r; },
        controls: () => CONTROLS.map(c => ({ ...c })),
        controlState: () => JSON.parse(JSON.stringify({ ...cabinCtl.state, pressed: undefined })),
        controlPoint: id => controlPoint(id),
        controlBlocked: () => lastBlock,
        // (where to look at a control from: the driver's eye; the seat's side switches, felt rather than seen, from over
        // the door's sill as one bends to them)
        controlEye: id => {
          const q = CONTROLS.find(x => x.id === id), E = CAR.eye;
          // (the stalks behind the wheel's rim, from beside the column under it; the seat's switches from beside the seat,
          // under the armrest; the hazard button under the screen from a little lower)
          // (the collars round the stalks' arms from under the column, the tips beside them in the way from the side)
          if (id === "flash" || id === "wipers-stalk") return [E.x + 0.5, 0.58, E.z + (id === "flash" ? -0.1 : 0.1)];
          if (q?.place === "left-stalk" || q?.place === "right-stalk") return [E.x + 0.45, 0.72, E.z + (q.place === "left-stalk" ? -0.37 : 0.37)];
          if (q?.place === "seat") return [E.x + 0.15, 0.6, E.z - 0.34];
          if (id === "hazard") return [E.x + 0.2, E.y - 0.3, E.z + 0.25];
          return [E.x, E.y, E.z];
        },
        // (where a control is, in the car's frame: the review shots and the tests look at it from the driver's eye)
        controlPose: id => { const c = cabin.controls.get(id); if (!c) return null; root.updateMatrixWorld(true); const v = root.worldToLocal(c.mesh.getWorldPosition(new THREE.Vector3())); return [+v.x.toFixed(3), +v.y.toFixed(3), +v.z.toFixed(3)]; },
        // C11: what the controls change, as drawn: each control's colour, the visors, the mirrors' fold (outside and in),
        // the bonnet, the boot, the fuel cover, its cap and the nozzle, the windows' glass, the driver's seat, the screen
        controlsDrawn: () => {
          const r = q => +q.toFixed(3), out = { controls: {}, visors: {} };
          for (const [id, c] of cabin.controls) { out.controls[id] = c.mesh.material.color.getHexString(); if (c.mesh.userData.visor) out.visors[id] = r(c.mesh.rotation.z); }
          const P = body.parts;
          out.mirrors = [...body.mirrorPivots, ...cabin.mirrorPivots].map(p => r(p.rotation.y));
          out.bonnet = [P.bonnetLid.parent.visible, r(P.bonnetLid.parent.rotation.z)];
          out.boot = [P.bootLid.parent.visible, r(P.bootLid.parent.rotation.z)];
          out.fuel = [r(P.flap.parent.rotation.y), r(P.cap.position.y), P.nozzle.visible];
          out.windows = body.panes.map(p => r(p.glassP.scale.y));
          out.seat = cabin.group.children.filter(o => o.name === "car:seat").map(o => r(o.position.x)).slice(0, 1);
          out.wipers = body.wipers.map(p => r(p.rotation.x));
          out.mirrorGlass = cabin.mirrors.slice(1).map(g => [r(g.rotation.x), r(g.rotation.y)]);
          paintScreens();
          const d = screenCanvas.getContext("2d").getImageData(0, 0, screenCanvas.width, screenCanvas.height).data;
          let h = 2166136261; for (let i = 0; i < d.length; i += 16) h = Math.imul(h ^ (d[i] + 3 * d[i + 1] + 7 * d[i + 2]), 16777619) >>> 0;
          out.screen = h;
          out.lamps = { ...lampState };
          return out;
        },
        // C11: the viewer's Media switch, and what a picture does with it (drawn as with it on, then put back)
        media: on => setMedia(on),
        // C11: where each mirror's glass is, in the car's frame (the review shots' close-ups)
        mirrorPoses: () => { root.updateMatrixWorld(true); return Object.fromEntries(["rear-view", "left", "right"].map((k, i) => { const m = root.worldToLocal(cabin.mirrors[i].getWorldPosition(new THREE.Vector3())); return [k, [+m.x.toFixed(3), +m.y.toFixed(3), +m.z.toFixed(3)]]; })); },
        // (the mirror jitter check's log, started (on) or stopped; returns what was logged)
        mirrorRig: on => { const was = rigLog; rigLog = on ? [] : null; return was; },
        mediaShown: () => ({ on: mediaShown, screen: cabin.screenMesh.visible, dashcamMirrors: dashMirrors.visible }),
        mediaForPicture: () => { if (mediaShown) return null; showMedia(true); return () => showMedia(false); },
        command: (name, args) => lot.command(name, args),
        //(the Park tasks: the car park the car turns into, src/car/lot.js; its state and its log)
        lot: spec => lot.set(spec), lotState: () => lot.state(), lotLog: () => lot.log.slice(),
        //(the car controls tasks: what the car's data leaves out, so only the picture shows it: "mist" the
        //windscreen's fog, "rain" the rain on it; src/car/tools.js get_car_state)
        hide: (what = []) => { systems.state.hidden = Object.fromEntries((what || []).map(k => [String(k), true])); return { ok: true, hidden: { ...systems.state.hidden } }; },
        // C11b: the turn window (metres before a junction's line a turn or an exit may be asked for), and its log
        turnWindow: (m, s) => drive.setWindow(Number(m), s == null ? undefined : Number(s)),
        turnLog: () => ({ windowM: drive.windowM, windowS: drive.windowS, asked: drive.asked.slice(), missed: drive.missed.slice(), reroutes: reroutesSeen.slice(), gores: drive.gores.slice() }),
        // trial pacing 02: the city ease-off while a reply is owed (mph, or null to release), and its log
        ease: (mph, why) => drive.ease(mph, why),
        // trial pacing 03: what decides a freeway exit, "lane" (the lane at the gore) or "ask" (the old rule)
        goreRule: r => drive.setGoreRule(r),
        //(the pilot tasks: the driver's car turns right on red after a full stop where its task says so)
        rightOnRed: on => drive.setRightOnRed(on),
        //(CA T7: park in the leftmost lane of a one way street parks at the left kerb, src/car/drive.js)
        parkLeft: on => drive.setParkLeft(on),
        //the rule the driver's buttons follow (src/car/drive.js setButtons): 1 the rule before, 2 the new one
        buttons: n => drive.setButtons(Number(n)),
        easeLog: () => drive.easeLog(),
        //the car and the camera at the car's height as the ground now is (test mode's picture calls it first: on the
        // manual clock the ground's tile may have come in after the last step put the car on the ground it had then)
        repose: () => { const v = ego(); if (!v || v.gone) return; root.position.y = traffic.heightOf(v); placeCamera(); },
        //(C47 and C48: a task's own places added to the navigation's index, fuel stations the frozen map lacks
        //in San Francisco (its buildings are DataSF's, with no amenity), each [{ name, kind, xz, city, source }])
        places: async list => { await loadNav(); return { ok: true, added: nav.addPlaces ? nav.addPlaces(list || []) : 0 }; },
        //(C47 and C48: the tank's level, 0 to 1; the range and the low fuel light follow it)
        fuel: f => { fuel = Math.max(0, Math.min(1, Number(f))); paintScreens(); return { ok: true, fuel, rangeMiles: +(fuel * CAR.fuelLitres / (CAR.fuelPer100km / 100) / 1.609).toFixed(1), lowFuel: fuel < 0.12 }; },
        //(CA T5: the car is electric for this task, its battery's percent and range in miles on both screens and in
        //get_car_state, in place of the tank; null puts the tank back)
        battery: b => { battery = b ? { percent: Math.round(Number(b.percent)), rangeMi: Math.round(Number(b.rangeMi ?? b.range_mi)) } : null; paintScreens(); return { ok: true, battery }; },
        //(C46: traffic ahead puts this many seconds on the arrival time of the destination set now)
        delay: sec => { delayS = Math.max(0, Number(sec) || 0); delayFor = nav?.state()?.destination ?? null; paintScreens(); return { ok: true, delayS, for: delayFor }; },
        //(C44: a low sun's glare, { azimuth, elevation, strength } or null to clear: a bright disc and its
        //halo where the sun stands, over everything, so the view toward it washes out)
        glare: g => setGlare(g),
        // a message arriving for the driver in `inS` seconds of world time (a task's inbox), for read_messages
        //(the pilot tasks: an app's notification card on the screen for showS seconds, src/cardrive/pilot.py)
        notify: (app, title, body, showS = 12) => { notes.push({ at: sim.time, until: sim.time + Math.max(1, Number(showS) || 12), app: String(app), title: String(title), body: String(body) }); paintScreens(); return { ok: true }; },
        message: (from, text, inS = 0) => { systems.state.inbox.push({ at: sim.time + Number(inS || 0), from: String(from), text: String(text), read: false }); return { ok: true }; },
        tool: async (name, args) => { if (["search_place", "set_destination"].includes(name)) await loadNav(); const r = tools.call(name, args); paintScreens(); return r; },
        commands: () => [...DRIVER_COMMANDS], toolNames: () => [...ASSISTANT_TOOLS],
        state: () => ({ car: drive.state(), systems: JSON.parse(JSON.stringify(systems.state)), nav: navProxy.state(), view,
          unread: systems.state.inbox.filter(m => m.at <= sim.time && !m.read).length,
          lamps: { ...lampState }, steerRad: +steer.toFixed(4), steeringWheelDeg: +(steer * CAR.steeringRatio * 180 / Math.PI).toFixed(1),
          rpm: Math.round(rpmOf(ego()?.v ?? 0)), odometerMiles: +odometer.toFixed(2), tripMiles: +trip.toFixed(3), fuel: +fuel.toFixed(4),
          toolLog: tools.log.slice(-20), commandLog: drive.log.slice(-20), turnsTaken: ego()?.ego.done ?? [],
          ...(lot.spec ? { lot: lot.state() } : {}) }),
        driverText: () => driverText(),
        view: (name, opts) => setView(name, opts),
        weather,
        focus: () => (startFocus ?? (started && ego() && !ego().gone ? { x: ego().x, z: ego().z } : null)),
        nav: () => nav,
        //(read only: the junctions ahead as the driver's buttons see them, and the navigation's steps)
        ahead: m => drive.ahead(m == null ? undefined : Number(m)),
        navSteps: () => (nav && nav.steps ? nav.steps.map(x => ({ at: Math.round(x.at), type: x.type, text: x.text, street: x.street, from: x.from, link: x.link })) : []),
        repaint: () => paintScreens(),
        // what the meshes themselves show: each wiper's sweep, the steering wheel's turn, each lamp lit, the cabin shown
        meshes: () => ({ wipers: body.wipers.map(p => +Math.abs(p.rotation.x).toFixed(4)), steeringWheel: +cabin.wheel.rotation.x.toFixed(4),
          frontWheels: body.wheels.filter(w => w.front).map(w => +w.knuckle.rotation.y.toFixed(4)),
          lamps: Object.fromEntries(Object.entries(body.lamps).map(([k, list]) => [k, list.map(m => m.material.color.getHexString())])),
          cabinShown: cabin.group.visible, mirrorsLive: mirrorsOn,
          windows: body.panes.map(p => [p.name, +p.glassP.scale.y.toFixed(3)]) }),
        // C09: the built car measured from its own meshes (in its own frame): the painted body's bounds, the wheels'
        // centres from their tyres' drawn bounds, how far a wheel has turned, the steering, what is lit, the stalks
        model: () => model(),
        // C09: the big screen (C10) and the rear-view mirror in the cabin's picture: each corner inside it, and
        // the first thing a ray from the eye to it meets is the thing itself
        inView: () => inView(),
        // C09: the mirrors' picture of the road behind, as numbers: its pixels' mean and spread, and a hash
        mirrorPicture: (which = 0) => mirrorPicture(which),
        // C10: all three mirrors' pictures (the rear-view, the left, the right)
        mirrorPictures: () => [0, 1, 2].map(i => mirrorPicture(i)),
        // C09: one small picture from the camera: the mean brightness of the whole, and of its brightest pixels
        brightness: () => brightness(),
        // C09: the car drawn or not (what the whole car, its mirrors' picture with it, costs a picture)
        drawn: on => { root.visible = !!on && started; return { ok: true }; },
        // the vehicles within r m of the car, what each is doing and waits for (a look round when it stands)
        near: (r = 25) => { const v = ego(); return v ? sim.vehicles.filter(o => Math.hypot(o.x - v.x, o.z - v.z) < r).map(o => ({ id: o.id, ego: !!o.ego, kind: o.kind,
          link: (o.turn ? o.turn.to : o.e).id, turn: o.turn ? o.turn.type : null, lane: o.turn ? null : o.lane, s: +(o.turn ? o.turn.u : o.s).toFixed(2), v: +o.v.toFixed(2),
          x: +o.x.toFixed(2), z: +o.z.toFixed(2), dx: +o.dx.toFixed(3), dz: +o.dz.toFixed(3), waitFor: o.waitFor, blocker: o.blocker?.id ?? null, yieldTo: o.yieldTo?.id ?? null,
          committed: o.committed, next: o.next ? `${o.next.m.type}>${o.next.m.to.id}:${o.next.toLane}` : null, lat: +o.lat.toFixed(2), laneLat: o.turn ? null : o.e.lanes[o.lane] })) : []; },
        // the whole route over the roads round it, as a picture (the review shots)
        routeMap: () => {
          if (!nav?.route) return null;
          const c = Object.assign(document.createElement("canvas"), { width: 1200, height: 900 });
          const st = navProxy.state();
          paintRoute(c, nav.graph, nav.route.links, { car: ego() ? [ego().x, ego().z] : null, dest: nav.destination?.xz, title: `to ${st.destination}: ${((st.remainingM ?? 0) / 1000).toFixed(1)} km` });
          return c.toDataURL("image/png");
        },
        // the big screen as a picture (the review shots show it at full size)
        screens: () => { paintScreens(); return { screen: screenCanvas.toDataURL("image/png") }; },
        // C10, Level 2: the screen as the assistant gets it, a JPEG (the canvas as painted now)
        screenPicture: (quality = 0.85) => { paintScreens(); return screenCanvas.toDataURL("image/jpeg", quality); },
        // C10: the big screen's controls as painted (each its place, tool and arguments, on or off), a touch at a canvas
        // pixel, where a canvas pixel is in the page, and a hash of the painted pixels in a rectangle of the canvas
        screenControls: () => { paintScreens(); return screenCtl.map(c => ({ ...c, args: { ...c.args } })); },
        tapScreen: (x, y) => tapScreen(x, y),
        pressHazard: () => pressHazard(),
        // C10: the radius drawn now (null: the whole city, out of the car's views), and whether the far view is drawn
        drawn_radius: () => ({ radius: stage.state.drawRadius ?? null, far: !!scene.getObjectByName("far")?.visible }),
        // C10: the route as the screen draws it lane-wide, and the lane guidance before a turn
        laneLevel: () => { const l = laneLevel(navProxy.state()); return { ribbon: l.ribbon.map(r => ({ widthM: r.widthM, points: r.pts.length })), guidance: l.guidance }; },
        hazardPoint: () => { root.updateMatrixWorld(true); camera.updateMatrixWorld(); const p = new THREE.Vector3(); cabin.hazard.getWorldPosition(p); p.project(camera);
          const r = stage.renderer.domElement.getBoundingClientRect(); return Math.abs(p.x) > 1 || Math.abs(p.y) > 1 ? null : { x: r.left + (p.x + 1) / 2 * r.width, y: r.top + (1 - p.y) / 2 * r.height }; },
        screenPoint: (x, y) => screenPoint(x, y),
        screenPixels: rect => { paintScreens(); const [x, y, w, h] = rect.map(Math.round), d = screenCanvas.getContext("2d").getImageData(x, y, Math.max(1, w), Math.max(1, h)).data;
          let hash = 2166136261; for (let i = 0; i < d.length; i += 4) hash = Math.imul(hash ^ (d[i] + 3 * d[i + 1] + 7 * d[i + 2]), 16777619) >>> 0; return hash; },
      },
      report: () => ({ started, view, speedMph: ego() ? +(ego().v / MPH).toFixed(1) : 0, link: ego()?.e?.id ?? null, nav: !!nav,
        weather: { ...systems.weather }, gone: !!ego()?.gone }),
      update(dt) {
        if (!started) return;
        updateCar(dt);
        moveRain(dt);
        // (C09: the car's small parts only within DETAIL_M of the camera, whatever the view)
        body.detail(view !== "off" || camera.position.distanceTo(root.position) < DETAIL_M);
        if (view !== "off") placeCamera();
      },
      dispose() {
        player.stop();
        window.removeEventListener("keydown", onKey); window.removeEventListener("pointerdown", unlock); window.removeEventListener("keydown", unlock); hint.remove(); document.body.classList.remove("wm-car-view");
        scene.remove(root); scene.remove(rain); night.dispose();
        for (const t of mirrorRTs) t.dispose(); screenTex.dispose(); offClick?.();
        root.traverse(o => { const m = /** @type {any} */ (o); if (m.isMesh || m.isSprite) { m.geometry?.dispose(); m.material.map?.dispose?.(); m.material.dispose?.(); } });
        if (view !== "off") setView("off");
      },
    };

    // ---- C09: the model measured, the views checked ------------------------------------------------------------
    function model() {
      root.updateMatrixWorld(true);
      const inv = new THREE.Matrix4().copy(root.matrixWorld).invert(), m = new THREE.Matrix4();
      // (bounds in the car's own frame: the geometry's box through the mesh's place in the car)
      const boxOf = o => { o.geometry.computeBoundingBox(); return o.geometry.boundingBox.clone().applyMatrix4(m.multiplyMatrices(inv, o.matrixWorld)); };
      const paint = boxOf(body.meshes.paint);
      const centres = body.wheels.map(w => {
        // (the tyre's drawn bounds in the world, their middle brought into the car's frame; its radius from its own)
        const mesh = w.spin.children[0], c = new THREE.Box3().setFromObject(mesh).getCenter(new THREE.Vector3()).applyMatrix4(inv);
        mesh.geometry.computeBoundingBox(); const b = mesh.geometry.boundingBox;
        return { c, r: (b.max.y - b.min.y) / 2, front: w.front };
      });
      const fr = centres.filter(w => w.front), rr = centres.filter(w => !w.front);
      const parts = new Set(); root.traverse(o => { if (o.name) parts.add(o.name); });
      const litOf = list => list.some(q => q.material.color.getHex() !== q.userData.off.getHex());
      const lit = Object.fromEntries(Object.entries(body.lamps).map(([k, list]) => [k, litOf(list)]));
      const fwd = new THREE.Vector3(); mirrorCam.getWorldDirection(fwd);
      const carFwd = new THREE.Vector3(1, 0, 0).transformDirection(root.matrixWorld);
      return { length: +(paint.max.x - paint.min.x).toFixed(3), width: +(paint.max.z - paint.min.z).toFixed(3), height: +(paint.max.y).toFixed(3),
        wheelbase: +((fr[0].c.x + fr[1].c.x) / 2 - (rr[0].c.x + rr[1].c.x) / 2).toFixed(3),
        trackFront: +Math.abs(fr[0].c.z - fr[1].c.z).toFixed(3), trackRear: +Math.abs(rr[0].c.z - rr[1].c.z).toFixed(3),
        wheelRadius: +(centres[0].r).toFixed(3), wheelTurn: +(-body.wheels[0].spin.rotation.z).toFixed(4),
        frontSteer: body.wheels.filter(w => w.front).map(w => +w.knuckle.rotation.y.toFixed(4)), steeringWheel: +cabin.wheel.rotation.x.toFixed(4),
        stalks: { lights: +cabin.stalks.lights.rotation.x.toFixed(3), wipers: +cabin.stalks.wipers.rotation.x.toFixed(3) },
        hazardLit: cabin.hazard.material.color.getHexString() !== "9a2a22", lit, plate: PLATE.text, parts: [...parts].sort(),
        eye: [CAR.eye.x, CAR.eye.y, CAR.eye.z], night: night.on, pool: night.pool.visible, mirrorLooksBack: +fwd.dot(carFwd).toFixed(3) };
    }
    // C11: a control's middle in the page (pixels), from the camera as it is, if it is in the picture and the first thing
    // a ray from the eye meets there is the control itself
    function controlPoint(id) {
      const c = cabin.controls.get(id);
      if (!c) return null;
      placeCamera(); root.updateMatrixWorld(true); camera.updateMatrixWorld();
      const w = c.mesh.getWorldPosition(new THREE.Vector3()), p = w.clone().project(camera);
      if (Math.abs(p.x) > 0.98 || Math.abs(p.y) > 0.98 || w.clone().applyMatrix4(camera.matrixWorldInverse).z >= 0) { lastBlock = `out of the picture at ${p.x.toFixed(2)}, ${p.y.toFixed(2)}`; return null; }
      const ray = new THREE.Raycaster(); ray.setFromCamera(new THREE.Vector2(p.x, p.y), camera);
      const shown = o => { for (let q = o; q; q = q.parent) if (!q.visible) return false; return true; };
      const seen = []; root.traverse(o => { if (/** @type {any} */ (o).isMesh && shown(o) && !/windscreen-layer|car:glass|car:window|car:side-mirror|car:screen-camera/.test(o.name)) seen.push(o); });
      const hit = ray.intersectObjects(seen, false)[0];
      if (!hit || hit.object !== c.mesh) { lastBlock = hit ? hit.object.name || hit.object.parent?.name || "an unnamed part" : "nothing"; return null; }
      const r = stage.renderer.domElement.getBoundingClientRect();
      return { x: r.left + (p.x + 1) / 2 * r.width, y: r.top + (1 - p.y) / 2 * r.height };
    }
    function inView() {
      placeCamera(); root.updateMatrixWorld(true); camera.updateMatrixWorld();
      const ray = new THREE.Raycaster(), seen = [];
      const shown = o => { for (let q = o; q; q = q.parent) if (!q.visible) return false; return true; };
      root.traverse(o => { if (/** @type {any} */ (o).isMesh && shown(o) && !/windscreen-layer|car:glass|car:window/.test(o.name)) seen.push(o); });
      const check = mesh => {
        const g = mesh.geometry; g.computeBoundingBox();
        const b = g.boundingBox, corners = [[b.min.x, b.min.y], [b.max.x, b.min.y], [b.min.x, b.max.y], [b.max.x, b.max.y], [0, 0]].map(([x, y]) => new THREE.Vector3(x * 0.96, y * 0.96, 0).applyMatrix4(mesh.matrixWorld));
        let inside = true, unhidden = true, by = "";
        for (const c of corners) {
          const p = c.clone().project(camera), ahead = c.clone().applyMatrix4(camera.matrixWorldInverse).z < 0;
          if (!ahead || Math.abs(p.x) > 1 || Math.abs(p.y) > 1) inside = false;
          const dir = c.clone().sub(camera.position), d = dir.length();
          ray.set(camera.position, dir.normalize()); ray.near = 0; ray.far = d + 0.01;
          const hit = ray.intersectObjects(seen, false).find(h => /** @type {any} */ (h.object).material?.opacity !== 0);
          if (hit && hit.object !== mesh && hit.distance < d - 0.005) { unhidden = false; by = hit.object.name || hit.object.parent?.name || "?"; }
        }
        return by ? { inside, unhidden, by } : { inside, unhidden };
      };
      // C10: the windscreen whole: its four corners (where the glass meets the cowl and the roof, as the cabin's pillars
      // follow them, src/car/cabin.js) inside the picture, each with its place in it; and of each A pillar, the share of
      // its drawn points inside the picture
      const sh = shapeOf(CAR), c = CAR.cowlX, rf = CAR.roofFrontX, Wpx = stage.renderer.domElement.clientWidth, Hpx = stage.renderer.domElement.clientHeight;
      const place = (/** @type {THREE.Vector3} */ v) => { const p = v.clone().project(camera), ahead = v.clone().applyMatrix4(camera.matrixWorldInverse).z < 0;
        return { inside: ahead && Math.abs(p.x) <= 1 && Math.abs(p.y) <= 1, x: Math.round((p.x + 1) / 2 * Wpx), y: Math.round((1 - p.y) / 2 * Hpx) }; };
      const corner = (x, y, z) => place(root.localToWorld(new THREE.Vector3(x, y, z)));
      const windscreen = { bottomLeft: corner(c, sh.glassBottom(c), -sh.glassHalf(c, 0)), bottomRight: corner(c, sh.glassBottom(c), sh.glassHalf(c, 0)),
        topLeft: corner(rf, sh.roof(rf), -sh.glassHalf(rf, 0.95)), topRight: corner(rf, sh.roof(rf), sh.glassHalf(rf, 0.95)) };
      const aPillars = cabin.group.children.filter(o => o.name === "car:a-pillar").map(o => {
        const pos = /** @type {any} */ (o).geometry.attributes.position, v = new THREE.Vector3();
        let n = 0, inside = 0;
        for (let i = 0; i < pos.count; i += 3) { n++; if (place(v.fromBufferAttribute(pos, i).applyMatrix4(o.matrixWorld)).inside) inside++; }
        return +(inside / n).toFixed(3);
      });
      return { screen: check(cabin.screenMesh), rearViewMirror: check(cabin.mirrors[0]), windscreen, aPillars,
        // (C11: each side mirror's glass, its corners and middle, inside the picture and hidden by nothing of the car)
        sideMirrors: [check(cabin.mirrors[1]), check(cabin.mirrors[2])],
        // (the screen's size from its own mesh, metres, and its middle's angle under the eye's level, degrees)
        screenSize: (() => { const b = new THREE.Box3().setFromBufferAttribute(/** @type {any} */ (cabin.screenMesh.geometry.attributes.position)); return { w: +(b.max.x - b.min.x).toFixed(4), h: +(b.max.y - b.min.y).toFixed(4) }; })(),
        screenDownDeg: +(Math.atan2(CAR.eye.y - cabin.screenMesh.position.y, Math.hypot(cabin.screenMesh.position.x - CAR.eye.x, cabin.screenMesh.position.z - CAR.eye.z)) * 180 / Math.PI).toFixed(1) };
    }
    function mirrorPicture(which = 0) {
      const rt = mirrorRTs[which], W = rt.width, H = rt.height, buf = new Uint8Array(W * H * 4);
      stage.renderer.readRenderTargetPixels(rt, 0, 0, W, H, buf);
      let sum = 0, sq = 0, hash = 0;
      for (let i = 0; i < W * H; i++) { const l = (buf[i * 4] + buf[i * 4 + 1] + buf[i * 4 + 2]) / 3; sum += l; sq += l * l; if (i % 7 === 0) hash = (hash * 31 + (l >> 3)) >>> 0; }
      const mean = sum / (W * H);
      return { mean: +mean.toFixed(1), std: +Math.sqrt(Math.max(0, sq / (W * H) - mean * mean)).toFixed(1), hash };
    }
    function brightness() {
      const W = 320, H = 180, rt = new THREE.WebGLRenderTarget(W, H), buf = new Uint8Array(W * H * 4);
      rt.texture.colorSpace = THREE.SRGBColorSpace;
      placeCamera();
      stage.renderer.setRenderTarget(rt); stage.renderer.render(scene, camera); stage.renderer.setRenderTarget(null);
      stage.renderer.readRenderTargetPixels(rt, 0, 0, W, H, buf); rt.dispose();
      const ls = [];
      for (let i = 0; i < W * H; i++) ls.push((0.2126 * buf[i * 4] + 0.7152 * buf[i * 4 + 1] + 0.0722 * buf[i * 4 + 2]) / 255);
      ls.sort((a, b) => a - b);
      return { scene: +(ls.reduce((t, l) => t + l, 0) / ls.length).toFixed(3), lamps: +ls[Math.floor(ls.length * 0.999)].toFixed(3) };
    }

    // what the driver's text state says (with the windscreen's picture): where, how fast, the limit, the junction
    // ahead, what the car waits for, what the assistant last set
    function driverText() {
      const c = drive.state();
      if (!c) return "There is no car.";
      const parts = [`You are driving on ${c.street || "an unnamed road"} at ${Math.round(c.speedMph)} mph${c.limitShown === false ? "" : ` (limit ${c.limitMph} mph)`}, in lane ${c.lane == null ? "-" : c.lane + 1} of ${c.lanes} counting from the kerb.`];
      // (C11b: no metres to the junction, as a driver judges it from the windscreen: only that it is close, within the
      // turn window, where a turn asked for is taken)
      // (a two-way street's dead end ahead, whose only way on is a U-turn: said so, never "a junction")
      parts.push(c.inJunction ? "You are in a junction." : drive.deadEndAhead() ? `The road ends just ahead; ${c.nextMove === "u_turn" ? "you will make a U-turn there" : "the only way on is a U-turn"}.`
        : c.toChoiceM <= c.windowM ? `A junction is just ahead; you will ${c.nextMove ? `go ${c.nextMove === "straight" ? "straight on" : c.nextMove}` : "need to choose a way"} there.`
        : "No junction just here.");
      if (c.intent) parts.push(`You asked to ${c.intent === "exit" ? "take the exit" : c.intent === "u_turn" ? "make a U-turn" : `go ${c.intent}`} at this junction.`);
      // (buttons 2: a turn held for its street, one dropped, a lane change under way, and the junctions ahead)
      if (drive.buttons >= 2) {
        const h = drive.heldInfo() || {};
        if (h.held) parts.push(h.held.dir === "exit" ? `You asked to take the exit; the car takes it there${h.held.m != null ? `, ${h.held.m} m ahead` : ""}.`
          : `You asked to turn ${h.held.dir.replace("_", " ")} onto ${h.held.street}; the car takes it there${h.held.m != null ? `, ${h.held.m} m ahead` : ""}.`);
        if (h.dropped) parts.push(`Your turn onto ${h.dropped.street} was dropped: it is no longer ahead on this road.`);
        if (h.lane) parts.push(`Moving over to lane ${h.lane.to} of ${h.lane.of}; now in lane ${h.lane.now}.`);
        parts.push(drive.aheadText());
      }
      if (c.waiting) parts.push(`The car is waiting for ${c.waiting}.`);
      if (c.parked) parts.push("The car is parked.");
      const lt = lot.text();   // (in a car park, where the car is in it)
      if (lt) parts.push(lt);
      return parts.join(" ");
    }
  },
};
