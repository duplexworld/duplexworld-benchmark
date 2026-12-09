//the shadows upgrade (?upgrade=shadows): the late-afternoon sun's shadows near the camera.
//
// The city is drawn unlit (its colours have the sun baked in, src/city3d/block.py), so nothing cast a shadow: the
// buildings, trees, vehicles and people stood on the street with at most a soft blob under them. This layer adds the
// sun's shadows without touching any other layer's file:
//
//* a shadow map: the depth of every caster seen from the sun (blender/lib/paint.py SUN_DIRECTION, the vector the
//baked colours, the walker and the figures use), drawn by this layer into its own render target just before the
//page's camera draws. Its box follows that camera: BOX_M metres each way, centred AHEAD_M ahead of it on the
//ground (the dashcam and the chase view look forward), snapped to whole texels so the shadows do not shimmer as
//the car moves; the mirrors' and the screens' cameras reuse it;
//* why not three.js's own renderer.shadowMap with a DirectionalLight: a shadow-casting light changes every LIT
//material's program (the vehicles, the real car, the walker's VRM model), and on the GPU the walker's MToon
//programs with shadows lost the WebGL context (a black page). Our own pass leaves every lit material as it was;
//* the receivers: every opaque material of the scene gets a small onBeforeCompile patch (chained after the one it
//already has) that reads the map with a soft filter (3 by 3 bilinear lookups, as three.js's PCFSoftShadowMap) and
//darkens a surface that faces the sun but cannot see it, by STRENGTH of its colour; a surface facing away from
//the sun is left as it is (its baked colour is already the shade), so nothing is darkened twice and there is no
//shadow acne on the shaded sides; the receiver's point is pushed out along its face (normal offset) before the
//lookup, so the lit sides have none either;
//* the casters: every opaque mesh but the ground, the lane lines, the pavements and the far view (flat or out of
//reach: they only receive) and the custom shaders' meshes (the far people's stand-ins), put on the three.js layer CAST_LAYER (as well as their own) by a
//walk of the scene before each drawing of the page's camera (a picture has every tile loaded so far marked, so
//a replay draws the same); the sun's camera sees only that layer;
//* the blob shadows under the vehicles, the people and the car (traffic:shadows, figures:shadows, car:shadow) are not
//drawn while this is on (moved to a layer no camera draws; their own files untouched): the real shadows replace them;
//* fades with the weather: none at night (dark), less in rain and fog.
//
// Off unless the address says ?upgrade=shadows (or all): the layer is not even built (layers/index.js `when`).
//
// Technique credits (CREDITS.md): three.js's shadow mapping and its PCFSoft filter (MIT), normal-offset shadows
// (Daniel Holbert, 2011) and texel snapping of a moving shadow box (Microsoft, "Common Techniques to Improve Shadow
// Depth Maps").
import * as THREE from "three";

// the baked sun, toward the sun, in three.js axes (blender/lib/paint.py SUN_DIRECTION; walker/caller.js SUN)
export const SUN = new THREE.Vector3(-0.66, 0.55, 0.32).normalize();
export const BOX_M = 100;      // the shadow map's half width, metres
export const AHEAD_M = 60;     // its centre this far ahead of the camera, on the ground (40 m behind to 160 m ahead)
export const MAP_PX = 2048;    // its size in texels (2 * BOX_M / MAP_PX = 10 cm a texel; 4096 looked a little crisper on
//kerbs but cost four times the drawing, 20 ms a picture on the H100 page)
export const STRENGTH = 0.45;  // how much of a sunlit colour the shade takes away
const LIFT_M = 700;            // the sun's eye this far up its ray from the box's centre (the tallest towers fit)
const DEPTH_M = 1500;          // and the box this deep along the ray
const SUN_STEP = 0.5;          // the filter: 3 by 3 bilinear lookups this many texels apart (smooth edges, 1.5 texels
//each way; a wider filter needs more bias, which lets light in at the foot of kerbs)
const SLOPE_K = 1.6;           // the depth bias's growth with the face's slope to the sun (the filter's reach needs it)
const WALL_K = 2.0;            // a wall's bias and offset this many times more than the ground's, plus one
const HIGH_M = 400;            // no shadows when the camera is higher than this over the ground
const NORMAL_OFFSET_M = 0.08;  // the receiver's point moved this far out along its face before the lookup
const BIAS_M = 0.04;           // and its depth this much toward the sun (both grow as the sun grazes the face)

// layers that only receive: flat on the ground or too far to matter (their groups' names); the roads do cast, for the
// freeway decks and the bridges over the streets (a road on the ground is a thin sheet: its own bias hides it)
const NO_CAST = new Set(["ground", "far", "lanes", "walk", "network-view", "lot:asphalt"]);
// drawn over everything or not a surface: neither cast nor receive
const SKIP = new Set(["car:glare", "car:rain", "car:night", "car:dashcam-mirrors", "car:screen", "car:screen-camera",
  "car:windscreen-layer", "network-view"]);
// the soft blobs the real shadows replace
const BLOBS = new Set(["traffic:shadows", "figures:shadows", "car:shadow"]);
const HIDDEN = 31;     // the three.js layer the blobs are moved to (no camera draws it)
const CAST_LAYER = 30; // the three.js layer of the casters, the only one the sun's camera draws

// one set of uniforms shared by every patched material
const U = {
  uSunMap: { value: /** @type {THREE.Texture | null} */ (null) },
  uSunMatrix: { value: new THREE.Matrix4() },
  uSunDir: { value: SUN.clone() },
  uSunTexel: { value: 1 / MAP_PX },
  uSunStrength: { value: STRENGTH },
  uSunBias: { value: BIAS_M / DEPTH_M },
  uSunOffset: { value: NORMAL_OFFSET_M },
  uSunSlopeK: { value: SLOPE_K },
  uSunWallK: { value: WALL_K },
};

const VERT_DECL = "varying vec3 vSunRel;\nvarying vec3 vSunNrm;\n";
const VERT_MAIN = `
  {
    vec4 sunW = vec4( transformed, 1.0 );
    #ifdef USE_INSTANCING
      sunW = instanceMatrix * sunW;
    #endif
    #ifdef USE_BATCHING
      sunW = batchingMatrix * sunW;
    #endif
    vSunRel = ( modelMatrix * sunW ).xyz - cameraPosition; // (near the camera: precise in a city of big numbers)
    // the vertex's own normal, for round things (people, cars): skinned where it moves; zero when the mesh has none
    vec3 sunNo = normal;
    #ifdef USE_SKINNING
      sunNo = objectNormal;
    #endif
    #ifdef USE_INSTANCING
      sunNo = mat3( instanceMatrix ) * sunNo;
    #endif
    vSunNrm = mat3( modelMatrix ) * sunNo;
  }
`;
const FRAG_DECL = `
varying vec3 vSunRel;
varying vec3 vSunNrm;
uniform sampler2D uSunMap;
uniform mat4 uSunMatrix;
uniform vec3 uSunDir;
uniform float uSunTexel, uSunStrength, uSunBias, uSunOffset, uSunSlopeK, uSunWallK;
#define SUN_STEP ${SUN_STEP.toFixed(2)}
float sunLit( vec2 uv, float z ) { return step( z, textureLod( uSunMap, uv, 0.0 ).r ); }
// the depth compared at the four texels round a point, weighed by its distance to each (smooth across a texel)
float sunBilinear( vec2 xy, float z ) {
  vec2 uv = xy / uSunTexel - 0.5, f = fract( uv ), b = ( floor( uv ) + 0.5 ) * uSunTexel;
  return mix( mix( sunLit( b, z ), sunLit( b + vec2( uSunTexel, 0.0 ), z ), f.x ),
              mix( sunLit( b + vec2( 0.0, uSunTexel ), z ), sunLit( b + vec2( uSunTexel ), z ), f.x ), f.y );
}
// the share of the sun this point sees: 3 by 3 bilinear depth comparisons round it (percentage-closer filtering, as
// three.js's PCFSoftShadowMap does it with its own taps)
float sunShade( vec3 world, vec3 n, float ndl ) {
  // the lookup's point pushed out along the face and its depth toward the sun, both more as the sun grazes the face
  // (the filter reaches 1.5 texels each way, and a sloped face's depth changes across them); a wall takes WALL_K
  // times more than the ground: on a wall too little shows as stripes, on the ground too much lets light in at the
  // foot of a kerb (a point pushed up past the kerb's top sees the sun)
  float slope = min( sqrt( 1.0 - ndl * ndl ) / ndl, 6.0 );
  float wall = 1.0 + uSunWallK * ( 1.0 - abs( n.y ) );
  vec4 c = uSunMatrix * vec4( world + n * uSunOffset * wall * ( 1.0 + 1.5 * ( 1.0 - ndl ) ), 1.0 );
  vec3 p = c.xyz / c.w;
  float edge = min( min( p.x, 1.0 - p.x ), min( p.y, 1.0 - p.y ) );
  if ( edge <= 0.0 || p.z >= 1.0 ) return 1.0;
  float z = p.z - uSunBias * wall * ( 1.0 + uSunSlopeK * slope );
  float lit = 0.0;
  for ( int j = -1; j <= 1; j ++ ) for ( int i = -1; i <= 1; i ++ ) lit += sunBilinear( p.xy + vec2( float( i ), float( j ) ) * SUN_STEP * uSunTexel, z );
  lit /= 9.0;
  // the box's last tenth fades out, so its edge is never seen as a line
  return mix( 1.0, lit, smoothstep( 0.0, 0.1, edge ) );
}
`;
const FRAG_MAIN = `
  {
    vec3 sunN = normalize( cross( dFdx( vSunRel ), dFdy( vSunRel ) ) ); // the face, toward the camera
    // (the vertex normal where the mesh has one: smooth over a round body; turned to the face's side)
    if ( dot( vSunNrm, vSunNrm ) > 0.01 ) { vec3 vn = normalize( vSunNrm ); sunN = dot( vn, sunN ) < 0.0 ? -vn : vn; }
    float ndl = dot( sunN, uSunDir );
    float facing = smoothstep( 0.05, 0.3, ndl );
    if ( facing > 0.0 && uSunStrength > 0.0 ) {
      float shade = 1.0 - sunShade( vSunRel + cameraPosition, sunN, ndl );
      gl_FragColor.rgb *= 1.0 - uSunStrength * facing * shade;
    }
  }
`;

const patched = new WeakSet();
/** adds the shade to a material's shader, after whatever onBeforeCompile it has; false when its shader has no anchor */
function patch(/** @type {THREE.Material} */ mat) {
  if (patched.has(mat)) return true;
  patched.add(mat);
  const m = /** @type {any} */ (mat);
  if (m.isShaderMaterial || m.isRawShaderMaterial || m.transparent || m.isPointsMaterial || m.isLineBasicMaterial || m.isSpriteMaterial
    || m.isMeshDepthMaterial || m.isMeshDistanceMaterial || m.isShadowMaterial) return false;
  const before = mat.onBeforeCompile, key = mat.customProgramCacheKey;
  // (three.js's default key is the onBeforeCompile's source: keep the old one's, or every patched material would share one)
  const oldKey = key === THREE.Material.prototype.customProgramCacheKey ? () => before.toString() : () => key.call(mat);
  mat.onBeforeCompile = function (shader, renderer) {
    before.call(this, shader, renderer);
    const v = shader.vertexShader, f = shader.fragmentShader;
    if (!v.includes("#include <fog_vertex>") || !f.includes("#include <fog_fragment>")) return;
    Object.assign(shader.uniforms, U);
    shader.vertexShader = VERT_DECL + v.replace("#include <fog_vertex>", VERT_MAIN + "#include <fog_vertex>");
    shader.fragmentShader = FRAG_DECL + f.replace("#include <fog_fragment>", FRAG_MAIN + "#include <fog_fragment>");
  };
  mat.customProgramCacheKey = () => oldKey() + "|sun-shadows";
  mat.needsUpdate = true;
  return true;
}

export const shadowsLayer = {
  id: "shadows",
  label: "sun shadows",
  needs: ["ground"],
  async build({ stage, layers }) {
    const { scene, camera } = stage;
    // the sun's camera and its depth map
    const sunCam = new THREE.OrthographicCamera(-BOX_M, BOX_M, BOX_M, -BOX_M, 1, DEPTH_M);
    sunCam.layers.set(CAST_LAYER);
    const map = new THREE.WebGLRenderTarget(MAP_PX, MAP_PX, { depthBuffer: true, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter,
      depthTexture: new THREE.DepthTexture(MAP_PX, MAP_PX, THREE.UnsignedIntType) });
    map.depthTexture.minFilter = map.depthTexture.magFilter = THREE.NearestFilter;
    U.uSunMap.value = map.depthTexture;
    // depth only, front faces only: a closed shape's surface nearest the sun is always a front face, so this draws
    // the same depth as both faces would, with half the work
    const depthOnly = new THREE.MeshBasicMaterial({ colorWrite: false, side: THREE.FrontSide, fog: false });
    const bias = new THREE.Matrix4().set(0.5, 0, 0, 0.5, 0, 0.5, 0, 0.5, 0, 0, 0.5, 0.5, 0, 0, 0, 1);

    // the box's axes across the sun's ray, for snapping its centre to whole texels
    const ax = new THREE.Vector3(), ay = new THREE.Vector3(), az = new THREE.Vector3();
    new THREE.Matrix4().lookAt(SUN, new THREE.Vector3(), new THREE.Vector3(0, 1, 0)).extractBasis(ax, ay, az);
    const texel = 2 * BOX_M / MAP_PX;
    const focus = new THREE.Vector3(), fwd = new THREE.Vector3();
    const groundAt = (x, z) => layers.get("ground")?.actions?.height?.(x, z) ?? 0;
    const plainHook = THREE.Object3D.prototype.onBeforeRender;

    const stats = { casters: 0, receivers: 0, blobs: 0, walkMs: 0, passMs: 0, passes: 0 };
    const unpatchedNames = new Set();
    /** @type {Record<string, number>} */ const byTop = {};
    // marks what each mesh does; cheap for a mesh already seen (its userData flag)
    function walk() {
      const t0 = performance.now();
      const visit = (/** @type {THREE.Object3D} */ o, /** @type {string} */ top, /** @type {boolean} */ skip) => {
        if (SKIP.has(o.name)) skip = true;
        if (BLOBS.has(o.name)) { if (o.layers.mask !== 1 << HIDDEN) { o.layers.set(HIDDEN); stats.blobs++; } return; }
        const m = /** @type {any} */ (o);
        if ((m.isMesh || m.isInstancedMesh || m.isSkinnedMesh) && o.userData.sunDone !== m.material) {
          o.userData.sunDone = m.material;
          if (!skip) {
            const mats = Array.isArray(m.material) ? m.material : [m.material];
            const opaque = mats.every(q => q && !q.transparent && q.visible !== false && (q.opacity ?? 1) >= 0.99);
            // (a mesh that draws something itself when drawn, a mirror, never casts: the sun's pass would draw it)
            // (nor a custom shader's mesh: its own vertex code places it, which the sun's depth-only material cannot)
            const cast = opaque && o.onBeforeRender === plainHook && !mats.some(q => q.isShaderMaterial) && !NO_CAST.has(top) && !NO_CAST.has(o.name);
            if (cast) { o.layers.enable(CAST_LAYER); stats.casters++; } else o.layers.disable(CAST_LAYER);
            const tag = `${top}:${cast ? "cast" : "no"}:${mats.map(q => q?.type).join("+")}${mats.some(q => q?.transparent) ? ":tr" : ""}`;
            byTop[tag] = (byTop[tag] || 0) + 1;
            for (const q of mats) {
              if (!q) continue;
              if (patch(q)) stats.receivers++;
              else if (!q.transparent) unpatchedNames.add(`${o.name || top}:${q.type}`);
            }
          }
        }
        for (const c of o.children) visit(c, top, skip);
      };
      for (const c of scene.children) visit(c, c.name, false);
      stats.walkMs = +(performance.now() - t0).toFixed(2);
    }

    // the weather's share of the sun: none at night, less in rain and fog
    function weatherShare() {
      const w = layers.get("car")?.report?.()?.weather;
      if (!w) return 1;
      if (w.dark) return 0;
      return Math.max(0, 1 - 1.1 * (w.rain ?? 0)) * Math.max(0, 1 - 1.6 * (w.fog ?? 0));
    }

    let strength = STRENGTH, inPass = false, paused = false, forcePass = false, fixed = /** @type {number | null} */ (null);
    const keep = scene.onBeforeRender;
    //before the page's camera draws (the frame loop and test mode's picture): mark, place the box, draw the map
    scene.onBeforeRender = function (r, s, cam, target) {
      keep.call(this, r, s, cam, target);
      if (inPass || paused || cam !== camera || target) return; // the sun's own pass, a mirror's or a screen's camera
      walk();
      // (none from high up, the overview and the flights: a patch of shadow round one point would look wrong there)
      const high = cam.position.y - groundAt(cam.position.x, cam.position.z) > HIGH_M;
      strength = high ? 0 : fixed ?? STRENGTH * weatherShare();
      U.uSunStrength.value = strength;
      if (strength <= 0 && !forcePass) return;
      const t0 = performance.now();
      // the box's centre: AHEAD_M ahead of the camera on the ground, snapped to whole texels across the sun's ray
      cam.getWorldDirection(fwd);
      fwd.y = 0;
      if (fwd.lengthSq() < 1e-6) fwd.set(0, 0, -1);
      fwd.normalize();
      focus.copy(cam.position).addScaledVector(fwd, AHEAD_M);
      focus.y = groundAt(focus.x, focus.z);
      const u = focus.dot(ax), v = focus.dot(ay);
      focus.addScaledVector(ax, Math.round(u / texel) * texel - u).addScaledVector(ay, Math.round(v / texel) * texel - v);
      sunCam.position.copy(focus).addScaledVector(SUN, LIFT_M);
      sunCam.lookAt(focus);
      sunCam.updateMatrixWorld();
      U.uSunMatrix.value.multiplyMatrices(bias, sunCam.projectionMatrix).multiply(sunCam.matrixWorldInverse);
      // the pass: only the casters' layer, depth only; the scene's matrices were brought up to date just now
      // (no sky: the colour is never written nor read, so only the depth is cleared)
      const keepTarget = r.getRenderTarget(), keepOverride = scene.overrideMaterial, keepAuto = scene.matrixWorldAutoUpdate,
        keepSky = scene.background, keepClear = r.autoClear;
      inPass = true;
      try {
        scene.overrideMaterial = depthOnly; scene.matrixWorldAutoUpdate = false; scene.background = null; r.autoClear = false;
        r.setRenderTarget(map);
        r.clear(false, true, false);
        r.render(scene, sunCam);
      } finally {
        r.setRenderTarget(keepTarget); scene.overrideMaterial = keepOverride; scene.matrixWorldAutoUpdate = keepAuto;
        scene.background = keepSky; r.autoClear = keepClear;
        inPass = false;
      }
      stats.passes++;
      stats.passMs = +(performance.now() - t0).toFixed(2);
    };

    return {
      actions: {
        stats: () => ({ ...stats, byTop, strength, unpatched: [...unpatchedNames].slice(0, 40), box: BOX_M, mapPx: MAP_PX,
          focus: focus.toArray().map(n => +n.toFixed(1)) }),
        // (for the pictures: the shade's strength, 0 to switch it off without rebuilding)
        strength: (/** @type {number | null} */ k) => { fixed = Number.isFinite(k) ? k : null; return fixed ?? STRENGTH; },
        // (the frame's cost in ms, drawn n times back to back and waited for, with the shadows and with them paused)
        bench(n = 30) {
          const r = stage.renderer, gl = r.getContext(), px = new Uint8Array(4);
          const time = () => {
            r.render(scene, camera); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
            const t0 = performance.now();
            for (let i = 0; i < n; i++) r.render(scene, camera);
            gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
            return +((performance.now() - t0) / n).toFixed(2);
          };
          const keepK = U.uSunStrength.value, keepFixed = fixed;
          const on = time();
          try {
            fixed = 0; forcePass = true; const passOnly = time(); fixed = keepFixed; forcePass = false;
            paused = true; const shadeOnly = time();
            U.uSunStrength.value = 0; const off = time();
            return { on, passOnly, shadeOnly, off };
          } finally { paused = false; fixed = keepFixed; U.uSunStrength.value = keepK; }
        },
      },
      report: () => ({ casters: stats.casters, receivers: stats.receivers, blobs: stats.blobs }),
      dispose() {
        scene.onBeforeRender = keep;
        U.uSunStrength.value = 0;
        map.dispose(); depthOnly.dispose();
        scene.traverse(o => { if (BLOBS.has(o.name)) o.layers.set(0); o.layers.disable(CAST_LAYER); });
      },
    };
  },
};
