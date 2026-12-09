// C09, night in the car's views : the weather's `dark` dims the whole picture (one
// full-screen multiply over the drawn world, the city's own colours kept, a night's blue cast), while what gives its
// own light stays bright through it, drawn after the dimming: the car's lamps as they are lit, its number plates under
// the plate lamp, the big screen and its camera's picture (C10), the gear plate, the hazard button and the cabin's
// lights; a soft halo round each lit headlamp, tail and brake lamp; and the headlights' pool on the road ahead, longer
// on high beam. The three mirrors' pictures are drawn through the same dimming (the scene is the same).
//
//const night = createNight({ scene, root, body, cabin, car }); night.set(dark, lamps); night.dispose
import * as THREE from "three";

// the night's tint: what the dimming multiplies every colour of the world by (ours: the city's daylight colours
// brought down to a street at night under a dark blue sky, still readable)
export const NIGHT_TINT = Object.freeze([0.2, 0.23, 0.34]);
const BRIGHT = 950; // (drawn after the dimming, whose renderOrder is 900)

function glowTexture(stops) {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas"); c.width = 128; c.height = 128;
  const g = c.getContext("2d"), grd = g.createRadialGradient(64, 64, 2, 64, 64, 64);
  for (const [at, col] of stops) grd.addColorStop(at, col);
  g.fillStyle = grd; g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
// the headlights' pool: brightest a few metres out, fading along the road and to its sides
function poolTexture() {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas"); c.width = 64; c.height = 256;
  const g = c.getContext("2d");
  for (let y = 0; y < 256; y++) {
    const u = y / 255, along = Math.min(1, u * 6) * (1 - u) ** 1.6;
    const row = g.createLinearGradient(0, 0, 64, 0);
    row.addColorStop(0, "rgba(255,240,210,0)"); row.addColorStop(0.5, `rgba(255,240,210,${(0.55 * along).toFixed(3)})`); row.addColorStop(1, "rgba(255,240,210,0)");
    g.fillStyle = row; g.fillRect(0, 255 - y, 64, 1);
  }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export function createNight({ scene, root, body, cabin, car }) {
  const overlay = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({
    vertexShader: "void main() { gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform vec3 tint; void main() { gl_FragColor = vec4(tint, 1.0); }",
    uniforms: { tint: { value: new THREE.Color(...NIGHT_TINT) } },
    depthTest: false, depthWrite: false, transparent: true,
    blending: THREE.CustomBlending, blendEquation: THREE.AddEquation, blendSrc: THREE.ZeroFactor, blendDst: THREE.SrcColorFactor,
  }));
  overlay.frustumCulled = false; overlay.renderOrder = 900; overlay.visible = false; overlay.name = "car:night";
  scene.add(overlay);
  // what gives its own light: drawn after the dimming (in the transparent pass, opaque still)
  const bright = [...Object.values(body.lamps).flat(), ...body.plates, cabin.screenMesh, cabin.cameraPicture, cabin.hazard,
    ...cabin.group.children.filter(o => /car:(gear|dome-light|reading-light)/.test(o.name))];
  //(transparent, opaque still, so the order counts; a lamp drawn after the dimming only while it is lit, set)
  for (const m of bright) { m.renderOrder = BRIGHT; m.material.transparent = true; m.material.needsUpdate = true; }
  const lampMeshes = Object.values(body.lamps).flat();
  // the halos round the lamps that are lit, and the pool on the road
  const S = body.shape, L2 = S.L2;
  const halo = (tex, x, y, z, size) => {
    const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, color: 0xffffff, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, fog: false }));
    sp.position.set(x, y, z); sp.scale.set(size, size, 1); sp.renderOrder = BRIGHT + 1; sp.visible = false; root.add(sp); return sp;
  };
  const white = glowTexture([[0, "rgba(255,250,235,0.9)"], [0.25, "rgba(255,240,210,0.35)"], [1, "rgba(255,240,210,0)"]]);
  const red = glowTexture([[0, "rgba(255,70,50,0.85)"], [0.3, "rgba(255,40,30,0.3)"], [1, "rgba(255,30,20,0)"]]);
  const headHalo = [-1, 1].map(s => halo(white, L2 + 0.05, car.headlampHeight, s * (S.HW - 0.3), 0.9));
  const tailHalo = [-1, 1].map(s => halo(red, -L2 - 0.05, car.deckHeight - 0.1, s * (S.HW - 0.3), 0.55));
  const pool = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ map: poolTexture(), transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, fog: true,
    polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }));
  pool.rotation.x = -Math.PI / 2; pool.rotation.z = -Math.PI / 2; pool.renderOrder = BRIGHT + 2; pool.visible = false; pool.name = "car:headlight-pool";
  root.add(pool);
  let on = false;
  function set(dark, lamps = {}) {
    on = !!dark;
    overlay.visible = on;
    // (an unlit lamp, and the plates with the lights off, dimmed with the world: drawn before the dimming)
    for (const m of lampMeshes) m.renderOrder = m.material.color.getHex() !== m.userData.off.getHex() ? BRIGHT : 0;
    for (const m of body.plates) m.renderOrder = lamps.head || lamps.parking ? BRIGHT : 0;
    for (const h of headHalo) h.visible = on && !!lamps.head;
    for (const h of tailHalo) { h.visible = on && !!(lamps.head || lamps.parking || lamps.brake); h.material.opacity = lamps.brake ? 1 : 0.6; }
    pool.visible = on && !!lamps.head;
    // (dipped: about 35 m of road lit ahead, 9 m across at its far end; high beam: 70 m)
    const reach = lamps.high ? 70 : 35;
    pool.scale.set(9, reach, 1); pool.position.set(L2 + reach / 2, 0.04, 0);
  }
  // everything it made, given back
  function dispose() {
    scene.remove(overlay); overlay.geometry.dispose(); overlay.material.dispose();
    for (const o of [...headHalo, ...tailHalo, pool]) { root.remove(o); o.material.map?.dispose(); o.material.dispose(); o.geometry?.dispose(); }
  }
  return { overlay, pool, set, dispose, get on() { return on; }, bright };
}
