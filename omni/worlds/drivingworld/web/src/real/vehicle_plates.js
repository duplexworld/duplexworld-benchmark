//the look upgrade "vehicles", round 2: number plates on the moving traffic and the map's
// still cars, front and back, as the car park's cars have them. Only used with ?upgrade=vehicles (vehicle_look.js).
//
// The plate is the driver's car's (car/body.js plateTextureFor: white, "California" across the top in red script, the
// characters in dark blue, our own lettering), each with a made-up text in California's sequential pattern (a digit,
// three letters, three digits, as 9ABC123), 128 of them painted once into one picture, so all the plates of a layer are
// one draw. A vehicle's plate is chosen from a number of its own (its id), so it keeps it. They sit where the models'
// plate holders are (the model's plates extras, web/blender/vehicles/build_real.py); like real plates they are readable
// only close up.
//
//const plates = createPlates(capacity) plates.mesh into the scene
//plates.begin each frame, before the vehicles
//plates.add(matrix, places, seed) a vehicle's matrix, its model's places [fz, fy, bz, by], its number
//plates.end
//plateText(i) the i-th made-up text
import * as THREE from "three";
import { PLATE, plateTextureFor } from "../car/body.js";

const COLS = 8, ROWS = 16, N = COLS * ROWS, CW = 256, CH = 128;
const LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"; // (no I, O or Q, as California leaves them out)

/** the i-th plate's text: a digit (7, 8 or 9, the recent series), three letters, three digits */
export function plateText(i) {
  let s = (i + 1) * 2654435761 >>> 0;
  const r = () => { s = Math.imul(s ^ (s >>> 15), 0x2c1b3c6d) >>> 0; s = (s + 0x6d2b79f5) >>> 0; return ((s ^ (s >>> 13)) >>> 0) / 4294967296; };
  const d = n => String(Math.floor(r() * n));
  const l = () => LETTERS[Math.floor(r() * LETTERS.length)];
  return `${7 + Math.floor(r() * 3)}${l()}${l()}${l()}${d(10)}${d(10)}${d(10)}`;
}

let atlas = null;
function plateAtlas() {
  if (atlas || typeof document === "undefined") return atlas;
  const c = document.createElement("canvas");
  c.width = COLS * CW; c.height = ROWS * CH;
  const g = c.getContext("2d");
  for (let i = 0; i < N; i++) {
    const t = plateTextureFor(plateText(i));
    if (!t) continue;
    // (row 0 at the bottom: the texture is flipped as it goes up)
    g.drawImage(t.image, (i % COLS) * CW, (ROWS - 1 - Math.floor(i / COLS)) * CH, CW, CH);
    t.dispose();
  }
  atlas = new THREE.CanvasTexture(c);
  atlas.colorSpace = THREE.SRGBColorSpace;
  atlas.anisotropy = 4;
  return atlas;
}

const hash = n => { let h = Math.imul((n | 0) ^ 0x9e3779b9, 0x85ebca6b) >>> 0; h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35) >>> 0; return (h ^ (h >>> 16)) >>> 0; };

export function createPlates(capacity) {
  const geo = new THREE.PlaneGeometry(PLATE.widthM, PLATE.heightM);
  const which = new THREE.InstancedBufferAttribute(new Float32Array(capacity), 1);
  geo.setAttribute("aPlate", which);
  const mat = new THREE.MeshBasicMaterial({ map: plateAtlas(), color: 0xdcdcd8, fog: true, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -4 });
  mat.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute float aPlate;")
      .replace("#include <uv_vertex>", `#include <uv_vertex>
        #ifdef USE_MAP
          vMapUv = ( vMapUv + vec2( mod( aPlate, ${COLS}.0 ), floor( aPlate / ${COLS}.0 ) ) ) / vec2( ${COLS}.0, ${ROWS}.0 );
        #endif`);
  };
  mat.customProgramCacheKey = () => "vehicle-plates";
  const mesh = new THREE.InstancedMesh(geo, mat, capacity);
  mesh.name = "vehicles:plates";
  mesh.frustumCulled = false;
  mesh.count = 0;
  const local = new THREE.Matrix4(), m = new THREE.Matrix4(), turn = new THREE.Matrix4().makeRotationY(Math.PI);
  let n = 0;
  return {
    mesh,
    begin() { n = 0; },
    /** @param {THREE.Matrix4} matrix @param {number[] | null} places @param {number} seed */
    add(matrix, places, seed) {
      if (!places || n + 2 > capacity) return;
      const k = hash(seed) % N;
      // the front plate facing forward (+z), the rear one turned round
      local.makeTranslation(0, places[1], places[0]);
      mesh.setMatrixAt(n, m.multiplyMatrices(matrix, local));
      which.setX(n++, k);
      local.makeTranslation(0, places[3], places[2]).multiply(turn);
      mesh.setMatrixAt(n, m.multiplyMatrices(matrix, local));
      which.setX(n++, k);
    },
    end() {
      mesh.count = n;
      mesh.visible = n > 0;
      mesh.instanceMatrix.needsUpdate = true;
      which.needsUpdate = true;
    },
    dispose() { geo.dispose(); mat.dispose(); },
  };
}
