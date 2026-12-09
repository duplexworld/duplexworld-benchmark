// C07, the car's cabin as its driver sees it, made here in code (original), in the car's frame (src/car/spec.js: x
// forward, y up, z to the right); C09, in detail: the A pillars and the roof lining
// round the windscreen; a shaped dashboard (its soft top over a brow, the face falling to the knees, a trim strip
// across it); C10 : no cluster behind the wheel, one wide landscape screen (C11: 24 inches) standing on
// the dash's middle, turned to the driver and wholly in view (src/car/bigscreen.js draws it), the climate's knobs gone
// to it; the steering wheel on its column (rim, three spokes, the airbag hub, the buttons on the spokes) that turns
// with the steering, and the two stalks that move (the indicators up or down on the left, the wipers on the right);
// four air vents with their slats and the hazard button between the centre vents; the centre console with the gear
// selector (P R N D, the one in use lit), two cup holders and the armrest; the door panels with the window switches;
// the seats; the pedals; the rear-view mirror and the inside of the side mirrors (they show the road behind: C10, each
// its own small picture from its own camera, src/real/layers/car.js); and the windscreen's own layer: the rain on it and the
// mist, which the wipers and the defroster clear (src/car/systems.js). Where things sit is the car's figures
// (src/car/spec.js) and the layouts of the manuals and spec sheets read (docs/research/car.md sections 6, 13
// and 14).
import * as THREE from "three";
import { bake, bakeSmooth, flat as flatOne, shapeOf, sideMirror } from "./body.js";
import { GLASS } from "./spec.js";
import { SCREEN, CAMERA_RECT } from "./bigscreen.js";
import { upgraded } from "../core/upgrades.js";
import { upgradeCabin } from "./real/cabin.js";

// (seen from inside, every face both ways: the shapes are drawn either way round)
const flat = (extra = {}) => flatOne({ side: THREE.DoubleSide, ...extra });

const TRIM = "#24282c", SOFT = "#30353a", LOWER = "#3b4045", HEAD = "#bdb7ab", SILVER = "#9aa1a7", STRIP = "#6f747a", SEAT = "#2a2e33";

// C09: where the driver's things sit (src/car/spec.js eye): what the cabin view must show whole (C10: the big screen
// and the rear-view mirror, with the whole windscreen)
export function cabinLayout(S) {
  const E = S.eye;
  return Object.freeze({
    // the wheel: its middle 0.40 m under the eye, in the car where C09's was (C10: the column reaching 5 cm further back
    // to the reclined seat, so 0.6 m ahead of the eye), its rim leaning back 23 degrees
    wheel: { x: 0.15, y: E.y - 0.42, z: E.z, tilt: 23 * Math.PI / 180 },
    // C10: the big screen (C11: 0.56 by 0.24 m, 24 inches, src/car/bigscreen.js SCREEN), standing on the dash's middle just
    // proud of its face, its top level with the dash's top (under the windscreen's foot as the eye sees it), turned 8
    // degrees to the driver and leaning back 10; its middle 20 degrees right of the eye's straight ahead and 14 under
    // (NHTSA's guidelines: within 30 degrees under, docs/research/car.md section 14)
    screen: { x: S.dashX - 0.17, y: S.beltline - 0.12, z: 0.13, w: SCREEN.w, h: SCREEN.h, turn: 12 * Math.PI / 180, lean: 12 * Math.PI / 180 },
    // the rear-view mirror on its stalk from the windscreen's top, 1.27 m up, a little toward the driver
    mirror: { x: S.roofFrontX + 0.06, y: S.rearViewY, z: -0.05, w: 0.21, h: 0.06 },
    dash: { face: S.dashX, top: S.beltline - 0.03 },
  });
}

export function buildCabin(S, { screen, mirror, drops, cells }) {
  const group = new THREE.Group();
  group.name = "car:cabin";
  const sh = shapeOf(S), Lay = cabinLayout(S), E = S.eye;
  const add = (geo, hex, x = 0, y = 0, z = 0, name = "", opts) => {
    const m = new THREE.Mesh(geo.index ? bakeSmooth(geo, hex, { sheen: 0.04, ...opts }) : bake(geo, hex, opts), flat());
    m.position.set(x, y, z); if (name) m.name = name; group.add(m); return m;
  };
  const box = (sx, sy, sz, x, y, z, hex = TRIM, name = "") => add(new THREE.BoxGeometry(sx, sy, sz), hex, x, y, z, name);
  const rbox = (sx, sy, sz, r) => {
    const s = new THREE.Shape(), w = sx / 2 - r, h = sy / 2 - r;
    s.moveTo(-w, -sy / 2); s.lineTo(w, -sy / 2); s.quadraticCurveTo(sx / 2, -sy / 2, sx / 2, -h); s.lineTo(sx / 2, h); s.quadraticCurveTo(sx / 2, sy / 2, w, sy / 2);
    s.lineTo(-w, sy / 2); s.quadraticCurveTo(-sx / 2, sy / 2, -sx / 2, h); s.lineTo(-sx / 2, -h); s.quadraticCurveTo(-sx / 2, -sy / 2, -w, -sy / 2);
    const g = new THREE.ExtrudeGeometry(s, { depth: Math.max(0.001, sz - 2 * r), bevelEnabled: true, bevelThickness: r, bevelSize: r * 0.6, bevelSegments: 2, curveSegments: 4 });
    g.translate(0, 0, -(sz - 2 * r) / 2);
    return g;
  };
  const W = S.width - 0.12;

  // ---- the dashboard: its section (the soft top from the glass's foot over a brow, the face falling to the knees, the
  // lower part back under) drawn across the cabin --------------------------------------------------------------------
  const D = Lay.dash.face, T = Lay.dash.top;
  const prof = new THREE.Shape();
  prof.moveTo(S.cowlX - 0.01, T - 0.005);
  prof.quadraticCurveTo(D + 0.2, T + 0.03, D + 0.06, T + 0.012); // (the soft top, rising a little to its brow)
  prof.quadraticCurveTo(D - 0.005, T, D, T - 0.06);               // (the brow rolling over toward the driver)
  prof.lineTo(D + 0.015, T - 0.2);                                // (the face)
  prof.quadraticCurveTo(D + 0.03, T - 0.3, D + 0.1, 0.55);        // (falling away to the knees)
  prof.lineTo(S.cowlX - 0.02, 0.5);
  prof.closePath();
  const dashGeo = new THREE.ExtrudeGeometry(prof, { depth: W, bevelEnabled: false, curveSegments: 10 });
  dashGeo.translate(0, 0, -W / 2);
  add(dashGeo, SOFT, 0, 0, 0, "car:dash", { ambient: 0.55 });
  // a trim strip across the face, and the glovebox's line on the passenger's side
  box(0.012, 0.028, W - 0.5, D + 0.016, T - 0.11, 0.14, STRIP, "car:dash-strip");
  box(0.01, 0.004, 0.42, D + 0.035, T - 0.24, 0.47, "#22262a", "car:glovebox");
  box(0.01, 0.12, 0.004, D + 0.035, T - 0.3, 0.26, "#22262a");
  box(0.01, 0.12, 0.004, D + 0.035, T - 0.3, 0.68, "#22262a");
  // ---- C10: the big screen on its stand, in a thin frame, turned to the driver; the camera's picture laid over it when
  // its panel is open ------------------------------------------------------------------------------------------------
  const sc = Lay.screen;
  const screenMesh = new THREE.Mesh(new THREE.PlaneGeometry(sc.w, sc.h), new THREE.MeshBasicMaterial({ map: screen, fog: false }));
  screenMesh.position.set(sc.x, sc.y, sc.z); screenMesh.rotation.order = "YXZ"; screenMesh.rotation.y = -Math.PI / 2 - sc.turn; screenMesh.rotation.x = -sc.lean;
  screenMesh.name = "car:screen"; group.add(screenMesh);
  // (the frame: a rounded slab just behind the glass, 8 mm wider all round)
  const screenFrame = new THREE.Mesh(bake(rbox(sc.w + 0.016, sc.h + 0.016, 0.014, 0.006), "#0d0f11"), flat());
  screenFrame.position.z = -0.0085; screenFrame.name = "car:screen-bezel"; screenMesh.add(screenFrame);
  // (the stand: from the frame's back down into the dash's top)
  add(rbox(0.06, 0.1, 0.12, 0.02), TRIM, sc.x + 0.06, sc.y - 0.06, sc.z, "car:screen-stand");
  // (the camera's picture: the rear-view mirror's picture of the road behind, its middle part, flipped as a mirror is,
  // over the camera panel's place on the screen, src/car/bigscreen.js CAMERA_RECT)
  const [W0, H0] = SCREEN.px, [rx, ry, rw, rh] = CAMERA_RECT;
  const camGeo = new THREE.PlaneGeometry(sc.w * rw / W0, sc.h * rh / H0), cuv = camGeo.attributes.uv;
  for (let i = 0; i < cuv.count; i++) cuv.setX(i, 0.85 - 0.7 * cuv.getX(i));
  const cameraPicture = new THREE.Mesh(camGeo, new THREE.MeshBasicMaterial({ map: mirror[0], fog: false }));
  cameraPicture.position.set(sc.w * ((rx + rw / 2) / W0 - 0.5), sc.h * (0.5 - (ry + rh / 2) / H0), 0.001);
  cameraPicture.name = "car:screen-camera"; cameraPicture.visible = false; screenMesh.add(cameraPicture);

  // ---- the vents: two at the dash's ends, two under the screen, each a dark mouth with its slats -------------------
  const vents = [[-W / 2 + 0.13, T - 0.1, 0.16], [W / 2 - 0.13, T - 0.1, 0.16], [-0.13, T - 0.29, 0.13], [0.07, T - 0.29, 0.13]];
  for (const [z, y, w] of vents) {
    const x = D + 0.006 + (y < T - 0.2 ? 0.01 : 0);
    add(rbox(0.02, 0.065, w, 0.012), "#0d0f10", x, y, z, "car:vent");
    for (let k = 0; k < 4; k++) box(0.024, 0.005, w - 0.02, x - 0.006, y - 0.022 + k * 0.015, z, SILVER);
  }
  // the hazard button between the centre vents: a red triangle on its square (lit when on, setHazard)
  add(rbox(0.016, 0.034, 0.034, 0.006), "#16181a", D + 0.012, T - 0.29, -0.03, "car:hazard-button");
  const triShape = new THREE.Shape(); triShape.moveTo(0, 0.011); triShape.lineTo(0.0105, -0.007); triShape.lineTo(-0.0105, -0.007); triShape.closePath();
  const hazard = new THREE.Mesh(new THREE.ShapeGeometry(triShape), new THREE.MeshBasicMaterial({ color: "#9a2a22", fog: false, side: THREE.DoubleSide }));
  hazard.position.set(D + 0.002, T - 0.29, -0.03); hazard.rotation.y = -Math.PI / 2; hazard.name = "car:hazard"; group.add(hazard);

  // ---- the centre console: from the dash back between the seats; the gear selector, two cup holders, the armrest ----
  add(rbox(0.82, 0.2, 0.26, 0.04), LOWER, D - 0.33, 0.5, 0, "car:console");
  add(rbox(0.3, 0.06, 0.24, 0.03), SOFT, -0.48, 0.65, 0, "car:armrest");
  // the floor and its carpet, from the footwell back under the seats
  box(2.4, 0.02, W - 0.02, -0.3, 0.22, 0, "#1c1f22", "car:floor");
  // the selector: its gate plate (P R N D, the one in use lit, setGear) and the lever
  const gearCanvas = typeof document !== "undefined" ? Object.assign(document.createElement("canvas"), { width: 128, height: 32 }) : null;
  const gearTex = gearCanvas ? new THREE.CanvasTexture(gearCanvas) : null;
  if (gearTex) gearTex.colorSpace = THREE.SRGBColorSpace;
  const gearPlate = new THREE.Mesh(new THREE.PlaneGeometry(0.16, 0.04), new THREE.MeshBasicMaterial({ map: gearTex, color: gearTex ? 0xffffff : 0x202326, fog: false }));
  // (lying on the console, its letters across the car and upright to the driver behind them)
  gearPlate.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(new THREE.Vector3(0, 0, 1), new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 1, 0)));
  gearPlate.position.set(-0.03, 0.628, 0.0); gearPlate.name = "car:gear"; group.add(gearPlate);
  const lever = new THREE.Group(); lever.position.set(-0.1, 0.625, 0); lever.name = "car:shifter"; group.add(lever);
  const stem = new THREE.Mesh(bakeSmooth(new THREE.CylinderGeometry(0.011, 0.014, 0.08, 10), "#1c1f22"), flat()); stem.position.y = 0.04; lever.add(stem);
  const knob = new THREE.Mesh(bakeSmooth(new THREE.SphereGeometry(0.028, 14, 10).scale(1.2, 0.9, 1), "#202326", { sheen: 0.2 }), flat()); knob.position.y = 0.09; lever.add(knob);
  for (const z of [-0.055, 0.055]) {
    add(new THREE.CylinderGeometry(0.036, 0.036, 0.004, 18), "#0b0c0d", -0.25, 0.627, z, "car:cup-holder");
    add(new THREE.TorusGeometry(0.036, 0.004, 6, 18).rotateX(Math.PI / 2), "#4a5056", -0.25, 0.628, z);
  }
  let gearShown = "";
  function setGear(gear) {
    if (gear === gearShown || !gearCanvas) return;
    gearShown = gear;
    const g = gearCanvas.getContext("2d");
    g.fillStyle = "#101214"; g.fillRect(0, 0, 128, 32); g.font = "bold 22px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
    ["P", "R", "N", "D"].forEach((l, i) => { g.fillStyle = l === gear ? "#ffffff" : "#5c666e"; g.fillText(l, 16 + i * 32, 17); });
    gearTex.needsUpdate = true;
    // (the lever stands in its gate: P forward, D back)
    lever.position.x = -0.06 - 0.025 * Math.max(0, ["P", "R", "N", "D"].indexOf(gear));
  }
  setGear("P");

  // ---- the steering wheel on its column: rim, three spokes, the airbag hub, the buttons; it turns about the column's
  // axis ------------------------------------------------------------------------------------------------------------
  const wl = Lay.wheel;
  const column = new THREE.Group();
  column.position.set(wl.x, wl.y, wl.z);
  column.rotation.z = -wl.tilt; // (the column rises toward the driver; the rim's face leans back, its top further off)
  const wheel = new THREE.Group(); wheel.name = "car:steering-wheel";
  const R = S.steeringWheelDiameter / 2;
  wheel.add(new THREE.Mesh(bakeSmooth(new THREE.TorusGeometry(R, 0.018, 12, 48).rotateY(Math.PI / 2), "#1b1d1f", { ambient: 0.7, sheen: 0.15 }), flat()));
  // (the hub: the airbag's cover, a rounded pad; no badge)
  const pad = new THREE.Mesh(bakeSmooth(new THREE.SphereGeometry(1, 18, 12).scale(0.03, 0.055, 0.075), "#222528", { sheen: 0.12 }), flat()); pad.position.x = -0.03; wheel.add(pad);
  const padBase = new THREE.Mesh(bake(rbox(0.04, 0.12, 0.16, 0.02), "#1a1c1f"), flat()); padBase.position.x = -0.005; wheel.add(padBase);
  // (spokes: left and right, level with the hub, and one down; each wider at the hub)
  for (const [a, w0] of /** @type {[number, number][]} */ ([[Math.PI / 2, 0.05], [-Math.PI / 2, 0.05], [Math.PI, 0.04]])) {
    const sp = new THREE.Mesh(bake(rbox(0.02, w0, R - 0.06, 0.006), "#202326"), flat());
    sp.position.set(-0.012, Math.cos(a) * (R / 2 + 0.03), Math.sin(a) * (R / 2 + 0.03)); sp.rotation.x = a - Math.PI / 2; wheel.add(sp);
  }
  // (C11: the buttons on the spokes are controls of their own, below: the media and the cluster's on the left, cruise
  // control, lane keeping, the voice and the phone on the right)
  column.add(wheel);
  const shroud = new THREE.Mesh(bakeSmooth(new THREE.CylinderGeometry(0.045, 0.06, 0.24, 14).rotateZ(Math.PI / 2), TRIM), flat()); shroud.position.set(0.14, -0.03, 0); column.add(shroud);
  // the stalks: left (lights and indicators, up for right, down for left), right (wipers: down for the speeds, up a mist)
  const stalk = side => {
    const g = new THREE.Group(); g.position.set(0.07, 0.01, side * 0.05);
    const arm = new THREE.Mesh(bakeSmooth(new THREE.CylinderGeometry(0.008, 0.01, 0.17, 8).rotateX(Math.PI / 2), "#1f2225"), flat()); arm.position.z = side * 0.085; g.add(arm);
    const tip = new THREE.Mesh(bakeSmooth(new THREE.CylinderGeometry(0.012, 0.012, 0.04, 10).rotateX(Math.PI / 2), "#2a2e31"), flat()); tip.position.z = side * 0.16; g.add(tip);
    column.add(g); return g;
  };
  const stalkL = stalk(-1), stalkR = stalk(1);
  stalkL.name = "car:stalk-lights"; stalkR.name = "car:stalk-wipers";
  group.add(column);
  // the pedals in the footwell: brake and accelerator
  // (C10: in the footwell where C09 put them, whatever the seat)
  add(rbox(0.03, 0.09, 0.075, 0.01), "#2a2d30", 0.57, 0.3, E.z + 0.02, "car:pedal-brake");
  add(rbox(0.03, 0.14, 0.05, 0.01), "#2a2d30", 0.59, 0.3, E.z + 0.17, "car:pedal-accelerator");

  // ---- round the windscreen: the A pillars, the roof lining and its front header, the sun visors -------------------
  const houseRow = x => { const y = sh.roof(x) - 0.03, yb = sh.glassBottom(x); return { y, z: sh.glassHalf(x, 0.95) - 0.03, zb: sh.glassHalf(x, 0) - 0.03, yb }; };
  for (const side of [-1, 1]) {
    const pts = [];
    for (let k = 0; k <= 10; k++) {
      const x = S.cowlX - 0.01 - k * (S.cowlX - S.roofFrontX + 0.02) / 10, r = houseRow(x), v = k / 10;
      pts.push(new THREE.Vector3(x - 0.02, THREE.MathUtils.lerp(r.yb + 0.02, r.y, v), side * THREE.MathUtils.lerp(r.zb, r.z, v)));
    }
    const pillar = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 20, 0.032, 8, false);
    add(pillar, TRIM, 0, 0, 0, "car:a-pillar");
    // (C11: the visors are controls, below)
    // the door top and its panel: the armrest, the pull, the window switches on the driver's
    add(rbox(1.9, 0.045, 0.06, 0.018), SOFT, -0.55, S.beltline - 0.035, side * (W / 2 - 0.0), "car:door-top");
    add(rbox(1.7, 0.4, 0.04, 0.02), LOWER, -0.6, S.beltline - 0.3, side * (W / 2 - 0.0), "car:door-panel");
    add(rbox(0.36, 0.05, 0.1, 0.02), SOFT, -0.12, S.beltline - 0.22, side * (W / 2 - 0.07), "car:door-armrest");
  }
  // (C11: the driver's door's switches are controls, below)
  // the lining: a shallow arch under the roof, and its header over the glass
  const lining = new THREE.PlaneGeometry(1.55, W, 6, 10);
  lining.rotateX(Math.PI / 2);
  { const p = lining.attributes.position; for (let i = 0; i < p.count; i++) p.setY(i, -0.9 * p.getZ(i) ** 2 * 0.12); }
  add(lining, HEAD, -0.6, S.height - 0.06, 0, "car:headlining", { ambient: 0.7, sheen: 0 });
  add(rbox(0.1, 0.04, W - 0.1, 0.015), HEAD, S.roofFrontX + 0.0, S.height - 0.07, 0, "car:header");
  // the dome light and the two reading lights by the mirror (lit by the cabin light tool)
  const dome = new THREE.Mesh(new THREE.BoxGeometry(0.16, 0.012, 0.1), new THREE.MeshBasicMaterial({ color: "#d8d2c4", fog: false }));
  dome.position.set(-0.55, S.height - 0.08, 0); dome.name = "car:dome-light"; group.add(dome);
  const reading = [-0.12, 0.12].map(z => { const m = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.012, 0.05), new THREE.MeshBasicMaterial({ color: "#c9c3b5", fog: false })); m.position.set(S.roofFrontX - 0.05, S.height - 0.09, z); m.name = "car:reading-light"; group.add(m); return m; });
  function cabinLights({ dome: d = false, reading: r = false } = {}) {
    dome.material.color.set(d ? "#fff5d6" : "#d8d2c4");
    for (const m of reading) m.material.color.set(r ? "#fff1c2" : "#c9c3b5");
  }

  // ---- the seats: the cushions, the backs, the head restraints; the rear bench ---------------------------------------
  const driverSeat = [];
  for (const z of [E.z, -E.z]) {
    const cushion = add(rbox(0.5, 0.12, 0.5, 0.05), SEAT, -0.28, 0.42, z, "car:seat");
    if (z === E.z) driverSeat.push(cushion);
    const back = add(rbox(0.12, 0.62, 0.5, 0.05), SEAT, -0.55, 0.78, z, "car:seat"); back.rotation.z = 0.2;
    add(rbox(0.09, 0.18, 0.26, 0.04), SEAT, -0.66, 1.18, z, "car:seat");
  }
  add(rbox(0.5, 0.12, 1.36, 0.05), SEAT, -1.12, 0.45, 0, "car:seat");
  const rb = add(rbox(0.12, 0.55, 1.36, 0.05), SEAT, -1.36, 0.76, 0, "car:seat"); rb.rotation.z = 0.24;

  // ---- the mirrors: C10, each its own picture of the road behind from its own camera (src/real/layers/car.js),
  // flipped as a mirror is: [the rear-view mirror's, the left one's, the right one's] -----------------------------------
  const mirrors = [];
  const pictures = mirror;
  const glassOf = (w, h, u0, u1, tex) => {
    const g = new THREE.PlaneGeometry(w, h), uv = g.attributes.uv;
    for (let i = 0; i < uv.count; i++) uv.setX(i, u1 + (u0 - u1) * uv.getX(i)); // (flipped left to right)
    return new THREE.Mesh(g, new THREE.MeshBasicMaterial({ map: tex, fog: false }));
  };
  // (the rear-view mirror: its housing, rounded, on a stalk from the glass; turned a little to the driver)
  const mv = Lay.mirror, turn = 0.14;
  const housing = add(rbox(0.035, mv.h + 0.018, mv.w + 0.018, 0.016), "#1a1c1e", mv.x + 0.036, mv.y, mv.z, "car:rear-view-mirror");
  housing.rotation.y = -turn;
  add(new THREE.CylinderGeometry(0.007, 0.007, S.height - 0.06 - mv.y, 8), "#1a1c1e", mv.x + 0.03, (S.height - 0.06 + mv.y) / 2, mv.z);
  const rv = glassOf(mv.w, mv.h, 0, 1, pictures[0]); rv.position.set(mv.x + 0.003, mv.y, mv.z); rv.rotation.y = -Math.PI / 2 - turn; group.add(rv); mirrors.push(rv);
  //(the side mirrors' glass, in their housings outside: src/car/body.js sideMirror, on the doors at the windows' fronts)
  //(C11: in the same pose as their housings, src/car/body.js sideMirror, a millimetre proud of the drawn glass)
  // (C11: on a pivot at the arm's foot, as the body's housing is, so the glass folds in with it)
  const mirrorPivots = [];
  for (const [side, tex] of /** @type {[number, any][]} */ ([[-1, pictures[1]], [1, pictures[2]]])) {
    const p = sideMirror(S, side), m = glassOf(p.glass[0], p.glass[1], 0, 1, tex), P = p.pivot;
    const pivot = new THREE.Group(); pivot.position.set(P[0], P[1], P[2]); pivot.name = "car:side-mirror-pivot"; group.add(pivot); mirrorPivots.push(pivot);
    m.position.set(p.x - P[0], p.y - P[1], p.z - P[2]); m.rotation.y = p.yaw; m.translateZ(0.001); m.userData.yaw = p.yaw; m.name = "car:side-mirror"; pivot.add(m); mirrors.push(m);
  }

  // ---- the windscreen's own layer, just inside the glass: the drops on it and the mist (redrawn as they change) ------
  const wsCanvas = typeof document !== "undefined" ? Object.assign(document.createElement("canvas"), { width: 1024, height: 640 }) : null;
  const wsTex = wsCanvas ? new THREE.CanvasTexture(wsCanvas) : null;
  if (wsTex) wsTex.colorSpace = THREE.SRGBColorSpace;
  const ws = new THREE.Mesh(new THREE.PlaneGeometry(GLASS.width, GLASS.length), new THREE.MeshBasicMaterial({ map: wsTex, transparent: true, opacity: wsTex ? 1 : 0, depthWrite: false, fog: false, side: THREE.DoubleSide }));
  // (its x across the car, left to right; its y up the glass from the cowl to the roof; inside the glass by 3 cm)
  const across = new THREE.Vector3(0, 0, 1), up = new THREE.Vector3(S.roofFrontX - S.cowlX, S.height - S.beltline, 0).normalize();
  ws.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(across, up, new THREE.Vector3().crossVectors(across, up)));
  ws.position.set((S.cowlX + S.roofFrontX) / 2 - 0.03, (S.height + S.beltline) / 2 - 0.02, 0);
  ws.name = "car:windscreen-layer"; ws.renderOrder = 5; group.add(ws);
  let wsKey = "";
  function paintWindscreen(fog, rainCover, version) {
    const key = `${fog.toFixed(2)}:${version}`;
    if (key === wsKey || !wsCanvas) return;
    wsKey = key;
    const g = wsCanvas.getContext("2d"), w = wsCanvas.width, h = wsCanvas.height;
    g.clearRect(0, 0, w, h);
    if (fog > 0.01) { g.fillStyle = `rgba(214, 222, 228, ${Math.min(0.85, fog * 0.85)})`; g.fillRect(0, 0, w, h); }
    // each wet cell a drop: the cells' columns across the glass from the left, rows down it from the top (systems.js)
    for (let j = 0; j < cells; j++) for (let i = 0; i < cells; i++) {
      const d = drops[j * cells + i];
      if (d < 0.3) continue;
      // (each cell's drop jittered within it by a fixed hash of the cell, so the drops never line up in a grid)
      const k = j * cells + i, hx = ((k * 2654435761) >>> 0) / 4294967296, hy = ((k * 2246822519 + 3266489917) >>> 0) / 4294967296;
      // (small clear beads, 2 to 6 mm across on the 1.55 m glass, a light rim and a glint, not grey blots;
      //the canvas 1024 wide so the dashcam, 3 cm behind it, sees them sharp)
      const x = (i + hx) / cells * w, y = (j + hy) / cells * h, r = 1.2 + d * (1.0 + 2.2 * hx);
      g.fillStyle = `rgba(225, 233, 240, ${0.12 + 0.14 * d})`; g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill();
      g.strokeStyle = "rgba(40, 50, 60, 0.22)"; g.lineWidth = 0.8; g.beginPath(); g.arc(x, y, r, 0.2 * Math.PI, 0.9 * Math.PI); g.stroke();
      g.fillStyle = "rgba(255, 255, 255, 0.55)"; g.beginPath(); g.arc(x - r * 0.35, y - r * 0.35, Math.max(0.6, r * 0.25), 0, Math.PI * 2); g.fill();
    }
    wsTex.needsUpdate = true;
  }
  //---- C11 ("look out for so many controls that cars usually have, even the tactile buttons"): the
  // cabin's controls, each a mesh named car:ctl:<id> (src/car/controls.js CONTROLS) where a saloon has it
  // (docs/research/car.md section 17): the driver's door, the dashboard left of the wheel and the footwell's lever, the
  // wheel's spokes and its hub, the stalks, the centre console, the overhead console, the visors and the seat's side.
  // Each is pressed in a few millimetres while in use and lit while what it switches is on (controlsPose)
  const controls = new Map();
  const ctl = (id, geo, hex, x, y, z, push, parent = group, litHex = "#ffb000") => {
    const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: hex, fog: false }));
    m.position.set(x, y, z); m.name = `car:ctl:${id}`; m.userData.control = id; parent.add(m);
    controls.set(id, { mesh: m, base: m.position.clone(), push: new THREE.Vector3(...push), off: new THREE.Color(hex), on: new THREE.Color(litHex) });
    return m;
  };
  const KEY = "#3a4148", DARK = "#24292e", RED = "#a3332a";
  const keyBox = (sx, sy, sz) => new THREE.BoxGeometry(sx, sy, sz);
  // the driver's door: on its armrest's top the four windows, the window and child locks, the mirrors' selector, aim
  // and fold; on its upper panel the locks and the seat's memory
  const dz = -(W / 2 - 0.055), dy = S.beltline - 0.158, down = [0, -0.003, 0]; // (on the armrest's top, its bevel included)
  // (the switches' pod on the armrest, a dark plate under them)
  add(rbox(0.27, 0.006, 0.085, 0.003), "#15171a", 0.0, dy - 0.006, dz + 0.03, "car:window-switch");
  /** @type {[string, number, number][]} */ ([["window-driver", -0.03, 0], ["window-passenger", -0.03, 0.03], ["window-rear-left", -0.07, 0], ["window-rear-right", -0.07, 0.03]])
    .forEach(([id, x, z]) => ctl(id, keyBox(0.03, 0.012, 0.022), KEY, x, dy, dz + z, down));
  ctl("window-lock", keyBox(0.022, 0.01, 0.022), DARK, -0.05, dy, dz + 0.06, down);
  ctl("child-lock", keyBox(0.022, 0.01, 0.022), DARK, -0.11, dy, dz + 0.06, down);
  ctl("mirror-select", new THREE.CylinderGeometry(0.011, 0.011, 0.014, 12), KEY, 0.1, dy + 0.002, dz, down);
  ctl("mirror-up", keyBox(0.012, 0.01, 0.012), KEY, 0.068, dy, dz + 0.03, down);
  ctl("mirror-down", keyBox(0.012, 0.01, 0.012), KEY, 0.032, dy, dz + 0.03, down);
  ctl("mirror-left", keyBox(0.012, 0.01, 0.012), KEY, 0.05, dy, dz + 0.012, down);
  ctl("mirror-right", keyBox(0.012, 0.01, 0.012), KEY, 0.05, dy, dz + 0.048, down);
  ctl("mirror-fold", keyBox(0.02, 0.01, 0.02), DARK, 0.1, dy, dz + 0.04, down);
  const doorFace = -(W / 2 - 0.023), inward = [0, 0, -0.003];
  ctl("lock", keyBox(0.022, 0.022, 0.008), DARK, 0.09, S.beltline - 0.08, doorFace, inward);
  ctl("unlock", keyBox(0.022, 0.022, 0.008), DARK, 0.06, S.beltline - 0.08, doorFace, inward);
  ctl("seat-memory-1", keyBox(0.018, 0.018, 0.008), KEY, -0.06, S.beltline - 0.08, doorFace, inward);
  ctl("seat-memory-2", keyBox(0.018, 0.018, 0.008), KEY, -0.085, S.beltline - 0.08, doorFace, inward);
  ctl("seat-memory-set", keyBox(0.018, 0.018, 0.008), DARK, -0.11, S.beltline - 0.08, doorFace, inward);
  // the dashboard's face left of the wheel: the lights' dial, the fog lamps, the instruments' brightness, the head-up
  // display, the fuel flap's and the boot's releases; under it in the footwell, the bonnet's lever
  // (under the left vent, on the dashboard's face as it falls back to the knees: faceX)
  const faceX = y => D + 0.015 * Math.min(1, Math.max(0, (T - 0.06 - y) / 0.14)) + (y < T - 0.2 ? 0.35 * (T - 0.2 - y) : 0) - 0.006, toDash = [0.003, 0, 0];
  ctl("lights-dial", new THREE.CylinderGeometry(0.024, 0.024, 0.016, 18).rotateZ(Math.PI / 2), KEY, faceX(T - 0.18), T - 0.18, -0.73, toDash);
  ctl("dash-brightness", new THREE.CylinderGeometry(0.008, 0.008, 0.03, 10), KEY, faceX(T - 0.18), T - 0.18, -0.785, toDash);
  /** @type {[string, number, number][]} */ ([["fog-front", -0.67, -0.165], ["fog-rear", -0.67, -0.2], ["hud", -0.63, -0.165], ["fuel-flap", -0.72, -0.24], ["boot-release", -0.67, -0.24]])
    .forEach(([id, z, y]) => ctl(id, keyBox(0.008, 0.02, 0.026), KEY, faceX(T + y), T + y, z, toDash));
  ctl("bonnet-release", keyBox(0.06, 0.025, 0.045), DARK, D + 0.02, 0.5, -(W / 2 - 0.12), [-0.01, 0, 0]);
  // the wheel's spokes (turning with it) and its hub, the horn
  const spoke = [0.003, 0, 0];
  /** @type {[string, number, number][]} */ ([["wheel-volume-up", 0.014, -0.08], ["wheel-volume-down", -0.012, -0.08], ["wheel-next", 0.014, -0.105], ["wheel-previous", -0.012, -0.105], ["wheel-menu", 0.014, -0.13], ["wheel-ok", -0.012, -0.13],
    ["cruise-on", 0.014, 0.08], ["cruise-set", -0.012, 0.08], ["cruise-resume", 0.014, 0.105], ["cruise-cancel", -0.012, 0.105], ["cruise-gap", 0.014, 0.13], ["lane-keep", -0.012, 0.13],
    ["wheel-voice", -0.04, -0.09], ["wheel-call", -0.04, 0.09]])
    .forEach(([id, y, z]) => ctl(id, keyBox(0.008, 0.016, 0.018), id.startsWith("cruise") || id === "lane-keep" ? "#3c6b86" : "#4b545b", -0.024, y, z, spoke, wheel, "#2fcf62"));
  ctl("horn", new THREE.CylinderGeometry(0.045, 0.045, 0.006, 20).rotateZ(Math.PI / 2), "#26292c", -0.062, 0, 0, spoke, wheel);
  // the stalks' parts: on the left, up (right) and down (left) for the indicators, the end pushed for main beam, the
  // collar pulled to flash; on the right, the collar for the front wipers, up for a single wipe, the end for the washer
  // (a saloon has no rear wiper, docs/research/car.md section 17.6)
  // (each part a little proud of the stalk's arm and tip, so it is seen and touched: a tab above and below the tip, a cap
  // on its end, a collar round the arm)
  const st = (id, g, y, z, sx = 0.018, sy = 0.01, sz = 0.03) => ctl(id, keyBox(sx, sy, sz), KEY, 0, y, z, [0, 0, 0], g, "#2fcf62");
  st("indicate-right", stalkL, 0.017, -0.16); st("indicate-left", stalkL, -0.017, -0.16); st("main-beam", stalkL, 0, -0.188, 0.022, 0.022, 0.008); st("flash", stalkL, 0, -0.115, 0.03, 0.028, 0.014);
  st("wipers-stalk", stalkR, 0, 0.115, 0.03, 0.028, 0.014); st("wipe-once", stalkR, 0.017, 0.16); st("washer", stalkR, 0, 0.188, 0.022, 0.022, 0.008);
  // the centre console by the selector: the parking brake's switch, auto hold, the drive mode, traction control, the
  // start button, the automatic stop's off, the parking sensors, the camera round the car (the gear: the selector itself)
  const cy0 = 0.628, press = [0, -0.003, 0];
  /** @type {[string, number, number, string][]} */ ([["parking-brake", 0.05, -0.07, RED], ["auto-hold", 0.05, 0.07, KEY], ["drive-mode", 0.1, -0.07, KEY], ["traction-off", 0.1, 0.07, KEY], ["camera-360", 0.1, 0, KEY],
    ["auto-start-stop", 0.15, -0.07, KEY], ["park-sensors", 0.15, 0.07, KEY]])
    .forEach(([id, x, z, hex]) => ctl(id, keyBox(0.03, 0.012, 0.03), hex, x, cy0, z, press, group, id === "parking-brake" ? "#ff3b30" : "#2fcf62"));
  ctl("start-stop", new THREE.CylinderGeometry(0.018, 0.018, 0.012, 18), "#5a1e1a", 0.15, cy0 + 0.002, 0, press, group, "#ff6b4a");
  ctl("gear", new THREE.SphereGeometry(0.03, 12, 10).scale(1.2, 0.9, 1), "#202326", 0, 0.09, 0, [0, 0, 0], lever, "#202326");
  // the overhead console behind the mirror: the map lights, the dome, the sunroof and its blind, SOS
  const oy = S.height - 0.098, oxc = S.roofFrontX - 0.11, overUp = [0, 0.003, 0];
  add(rbox(0.16, 0.025, 0.24, 0.01), HEAD, oxc, S.height - 0.08, 0, "car:overhead-console");
  /** @type {[string, number, number][]} */ ([["map-light-left", oxc + 0.03, -0.075], ["map-light-right", oxc + 0.03, 0.075], ["dome-light", oxc + 0.03, 0], ["sunroof", oxc - 0.03, -0.035], ["sun-blind", oxc - 0.03, 0.035]])
    .forEach(([id, x, z]) => ctl(id, keyBox(0.028, 0.008, 0.03), KEY, x, oy, z, overUp, group, "#fff1c2"));
  ctl("sos", keyBox(0.02, 0.008, 0.024), RED, oxc - 0.06, oy, 0, overUp, group, "#ff3b30");
  // the visors (each down on its hinge, its mirror's light lit)
  for (const side of [-1, 1]) {
    const v = ctl(side < 0 ? "visor-left" : "visor-right", new THREE.BoxGeometry(0.26, 0.015, 0.36), "#a59f93", S.roofFrontX - 0.16, S.height - 0.075, side * 0.38, [0, 0, 0], group, "#a59f93");
    v.userData.visor = true;
  }
  // (the hazard button between the centre vents, C10's, a control too)
  { const hz = group.children.find(o => o.name === "car:hazard-button"); if (hz) { hz.userData.control = "hazard"; const m0 = /** @type {any} */ (hz);
    controls.set("hazard", { mesh: m0, base: m0.position.clone(), push: new THREE.Vector3(0.003, 0, 0), off: null, on: null }); } }
  const seatSide = E.z - 0.255, outward = [0, 0, 0.003];
  /** @type {[string, number, number][]} */ ([["seat-forward", -0.08, 0.45], ["seat-back", -0.13, 0.45], ["seat-up", -0.105, 0.47], ["seat-down", -0.105, 0.43], ["recline-forward", -0.2, 0.47], ["recline-back", -0.2, 0.43],
    ["lumbar-more", -0.25, 0.47], ["lumbar-less", -0.25, 0.43]])
    .forEach(([id, x, y]) => ctl(id, keyBox(0.022, 0.014, 0.008), KEY, x, y, seatSide, outward));
  // (each control as it stands: pressed in while in use, lit while on; the visors down or up; the driver's seat where its
  // switches put it, ten steps of 2.5 cm fore and aft)
  // (the instruments' brightness, dashBrightness 1 to 10, dims the controls' lit and unlit faces alike)
  const shade = new THREE.Color();
  function controlsPose({ pressed = {}, lit = {}, visors = {}, seat = null, dash = 7 } = {}) {
    for (const [id, c] of controls) {
      c.mesh.position.copy(c.base);
      if (pressed[id]) c.mesh.position.add(c.push);
      if (c.mesh.userData.visor) {
        const isDown = !!visors[id === "visor-left" ? "left" : "right"];
        c.mesh.rotation.z = isDown ? 1.25 : 0; if (isDown) c.mesh.position.y -= 0.1;
        continue;
      }
      if (c.off) c.mesh.material.color.copy(shade.copy(lit[id] ? c.on : c.off).multiplyScalar(lit[id] ? 0.5 + 0.05 * dash : 0.8 + 0.02 * dash));
    }
    if (seat) for (const m of driverSeat) m.position.x = -0.28 + (seat.fore - 5) * 0.025;
  }

  // the pose: the wheel turned the steering ratio times the road wheels; the stalks where the driver's hands put them;
  // the selector in its gate; the hazard button lit while the hazards are on
  const STALK = 0.22; // (radians a stalk moves: our figure, a stalk's click up or down)
  function pose({ steerRad = 0, gear = "D", signal = null, wipers = "off", hazard: hz = false } = {}) {
    wheel.rotation.x = -steerRad * S.steeringRatio;
    stalkL.rotation.x = signal === "right" ? STALK : signal === "left" ? -STALK : 0;
    stalkR.rotation.x = wipers === "mist" ? STALK * 0.6 : wipers === "auto" ? -STALK * 0.3 : wipers === "low" || wipers === "intermittent" ? -STALK * 0.6 : wipers === "high" ? -STALK : 0;
    hazard.material.color.set(hz ? "#ff4636" : "#9a2a22");
    setGear(gear);
  }
  const api = { group, pose, paintWindscreen, mirrors, mirrorPivots, wheel, screenMesh, cameraPicture, cabinLights, stalks: { lights: stalkL, wipers: stalkR }, hazard, lever, controls, controlsPose };
  //(the look upgrade "car", src/car/real/cabin.js: the same parts restyled as a real saloon's cabin; off
  // unless the page's address asks for it, ?upgrade=car)
  if (upgraded("car")) upgradeCabin(api, S, { sh, Lay, W, D, T, column });
  return api;
}
