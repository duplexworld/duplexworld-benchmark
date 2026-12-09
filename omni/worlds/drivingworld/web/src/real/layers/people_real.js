//Copied from NYC World, commit 192c034, web/src/real/layers/crowd.js (its draw: the figure pool, the far pictures,
//the turn limit, the planted foot) and web/src/real/layers/people.js (its redraw), cut down to the drawing only:
// the realistic people's look for the moving crowd (crowd.js) and the still people (people.js), only with ?upgrade=people.
// Changes: California's own crowd keeps its numbers, places, seeds, paths, its 115 to 135 m figure-to-picture
// distances and its cap on figures (crowd.js hands those in); NYC World's 3x pace, calm street, simulated eye and
// walker's body were not taken.
//
// In plain words: the same people walk the same pavements as before; only how each one looks and walks changes, from
// the old cartoon figures to NYC World's 13 realistic MakeHuman people (CC0) whose legs really walk (the Universal
// Animation Library's CC0 walks, the step matched to the ground covered, so feet do not slide).
//
//const look = await crowdLook({ group, renderer, walk, cap, minPx, maxPeople, names }) // null if the people file did not load
//look.draw({ agents, dist, start, end, first, cx, cz, eye, dt, stats }); look.pick(name); look.dispose
//const still = await stillLook({ scene, cap, names, ground }) // the still people (a task's person among them)
//still.draw(near, clock); still.dispose
import * as THREE from "three";
import { url } from "../data.js";
import { loadPeople, createFigurePool, renderStandIns, standInMaterial } from "../figures.js";
import { PALETTE, hairColour } from "../../life/look.js";

export const PEOPLE_FILE = "models/crowd/crowd-people.glb";

// ---- who looks like whom (California's own; NYC World's figures.js figureLook picks by the look's model number and
// dresses in its own Midtown palette) -------------------------------------------------------------------------------
// A person keeps what made them recognisable before: a woman stays a woman and a man a man (the old figure's name,
// ped_f_* or ped_m_*), the skin tone stays near (the look's skin, light to dark, to the people's light, asian or dark),
// the elderly stay elderly, and the outfit's colours are the look's own (the same top, trousers, shoes and hair colours
// as the old figure wore). Which of the matching people, and how tall, follow the look's own seeded numbers, so the
// same seed always dresses the same crowd.
const linHex = n => { const c = new THREE.Color(n); return [c.r, c.g, c.b]; };
const TONE = ["light", "light", "light", "asian", "asian", "dark", "dark"];
/**
 * @param {any} l the crowd's look (src/life/look.js makeLook)
 * @param {number} id the person's id
 * @param {any[]} kinds the realistic people (figures.js loadPeople)
 * @param {string[]} names the old figures' names, which l.model indexes
 */
export function caFigure(l, id, kinds, names) {
  const female = /_f_/.test(names[l.model] || "") || (!names.length && l.model % 2 === 0);
  const elder = l.age === "elder";
  const tone = TONE[l.skin] || "light";
  const of = kinds.map((k, i) => ({ i, sex: k.sex, old: /_old_/.test(k.name), tone: (/_(light|asian|dark)_/.exec(k.name) || [])[1] }))
    .filter(k => k.sex === (female ? "f" : "m"));
  let list = of.filter(k => k.old === elder && k.tone === tone);
  if (!list.length) list = of.filter(k => !k.old && k.tone === tone);   // (an elder of a tone with no old figure: grey hair below)
  if (!list.length) list = of.filter(k => !k.old);
  if (!list.length) list = kinds.map((_, i) => ({ i, sex: "", old: false, tone: "" }));
  const kind = list[(l.top * 7 + l.hair * 3 + l.bottom + l.accent * 5) % list.length].i;
  const k = kinds[kind];
  // height: women about 1.63 m, men about 1.77 m, spread by the look's own scale, within 1.55 to 1.90 m (figures.js)
  const u = Math.max(0, Math.min(1, (l.scale - 0.93) / 0.13)) * 2 - 1;
  const height = Math.max(1.55, Math.min(1.9, (female ? 1.63 : 1.77) + u * (female ? 0.11 : 0.12) - (elder ? 0.03 : 0)));
  const scale = height / k.height;
  const tints = [linHex(PALETTE.top[l.top]), linHex(PALETTE.bottom[l.bottom]), linHex(PALETTE.shoes[l.shoes]), linHex(hairColour(l.hair))];
  // the clothes in the look's colours (the cloth's folds and seams kept); the hair partly, fully grey for the elderly
  const tint = [1, 1, 0.8, elder ? 0.9 : 0.85];
  const style = id % 3 === 0 ? 1 : 0;
  const stride = (k.stride?.[style ? "walkFormal" : "walk"] || 1.0) * scale;
  return { key: l.key, kind, scale, height, tints, tint, style, stride };
}
const FLOOR_LOCK = 45;   // metres from the camera: closer, each planted foot is stood on the ground under it
const TURN = 4.5;        // radians a second a drawn person turns at most (a person turning round takes about 0.7 s)

/**
 * The moving crowd's look.
 * @param {{ group: THREE.Group, renderer: THREE.WebGLRenderer, walk: any, cap: number, minPx: number, maxPeople: number, names: string[] }} o
 */
export async function crowdLook({ group, renderer, walk, cap, minPx, maxPeople, names }) {
  const kinds = await loadPeople(url(PEOPLE_FILE));
  if (!kinds.length) return null;
  const pool = createFigurePool(group, kinds, { cap, name: "crowd:figures", ground: (x, z) => walk.height(x, z) });
  const atlas = renderStandIns(renderer, kinds);
  const quad = new THREE.PlaneGeometry(1, 1).translate(0, 0.5, 0);
  const bbGeo = new THREE.InstancedBufferGeometry();
  bbGeo.index = quad.index;
  bbGeo.setAttribute("position", quad.getAttribute("position"));
  const bb = {};
  for (const n of ["aPos", "aInfo"]) {
    bb[n] = new THREE.InstancedBufferAttribute(new Float32Array(maxPeople * 4), 4).setUsage(THREE.DynamicDrawUsage);
    bbGeo.setAttribute(n, bb[n]);
  }
  bbGeo.instanceCount = 0;
  const bbMat = standInMaterial(atlas, minPx);
  bbMat.uniforms.uT.value = atlas.texture;
  const billboards = new THREE.Mesh(bbGeo, bbMat);
  billboards.name = "crowd:stand-ins";
  billboards.frustumCulled = false;
  group.add(billboards);

  // a person's look, once: which figure, how tall, which colours (from the crowd's own seeded look, so replayable)
  const looks = new Map();
  const lookOf = a => {
    let v = looks.get(a.id);
    if (v && v.key === a.look.key) return v;
    v = caFigure(a.look, a.id, kinds, names);
    looks.set(a.id, v);
    return v;
  };
  const shownYaw = new Map();
  return {
    kinds,
    lookOf,
    /** @param {{ agents: any[], dist: Float32Array, start: number, end: number, first: boolean, cx: number, cz: number,
     *   eye: { hidden: number, shown: number }, dt: number, stats: any, camera: THREE.PerspectiveCamera }} f */
    draw({ agents, dist, start, end, first, cx, cz, eye, dt, stats, camera }) {
      bbMat.uniforms.uLod.value.set(start, end);
      pool.begin();
      let nb = 0;
      for (let i = 0; i < agents.length; i++) {
        const a = agents[i];
        if (!a.active || a.life <= 0) continue;
        const d = dist[i];
        if (d === Infinity) { stats.culled++; continue; }
        let shown = a.life;
        if (first) {
          const t = Math.max(0, Math.min(1, (Math.hypot(a.x - cx, a.z - cz) - eye.hidden) / (eye.shown - eye.hidden)));
          if (t < 0.5) stats.eyeHidden++;
          shown *= t * t * (3 - 2 * t);
        }
        if (shown <= 0.002) continue;
        const v = lookOf(a);
        const near = 1 - Math.max(0, Math.min(1, (d - start) / Math.max(1e-3, end - start)));
        if (near > 0 && d < end + 1) {
          const talk = a.state === "wait" && a.id % 4 === 0 ? 1 : 0;
          const prev = shownYaw.get(a.id);
          let yaw = a.yaw;
          if (prev && prev.spawn === a.spawn && prev.key === v.key) {
            const want = Math.atan2(Math.sin(a.yaw - prev.yaw), Math.cos(a.yaw - prev.yaw));
            const max = TURN * Math.max(dt, 1e-3);
            yaw = prev.yaw + Math.max(-max, Math.min(max, want));
          }
          shownYaw.set(a.id, { yaw, spawn: a.spawn, key: v.key });
          const fig = pool.draw(a.id, v.kind, { x: a.x, y: a.y, z: a.z, yaw, scale: v.scale, dt, floor: d < FLOOR_LOCK,
            // walk cycles done: the ground covered (the crowd's phase is 2 pi a 0.95 m) over this person's own stride
            phase: (a.phase * 0.95) / (2 * Math.PI * v.stride), gait: a.gait, clock: a.clock + a.id * 0.37,
            style: v.style, talk, tints: v.tints, tint: v.tint, vis: shown * near });
          if (fig) { fig.root.name = `crowd:${a.id}`; stats.near++; }
        }
        if (near < 1) {
          const o = nb * 4, P = bb.aPos.array, I = bb.aInfo.array;
          P[o] = a.x; P[o + 1] = a.y; P[o + 2] = a.z; P[o + 3] = a.yaw;
          I[o] = v.kind; I[o + 1] = v.scale; I[o + 2] = a.gait > 0.5 ? 1 : 0; I[o + 3] = shown;
          nb++; stats.far++;
        }
      }
      pool.end();
      bbGeo.instanceCount = nb;
      billboards.visible = nb > 0;
      for (const at of Object.values(bb)) at.needsUpdate = true;
      const fov = THREE.MathUtils.degToRad(camera.fov);
      bbMat.uniforms.uViewH.value = renderer.getSize(new THREE.Vector2()).y / (2 * Math.tan(fov / 2));
    },
    /** the agent id of the figure named crowd:<id> (the hover card) */
    pick: name => Number(String(name).split(":")[1]),
    height: a => lookOf(a).height,
    dispose() { pool.dispose(); quad.dispose(); bbGeo.dispose(); bbMat.dispose(); atlas.dispose(); },
  };
}

/**
 * The still people's look (the frozen map's people, and the ones a task or a test puts down).
 * @param {{ scene: THREE.Object3D, cap: number, names: string[], ground?: (x: number, z: number) => number }} o
 */
export async function stillLook({ scene, cap, names, ground }) {
  const kinds = await loadPeople(url(PEOPLE_FILE));
  if (!kinds.length) return null;
  const pool = createFigurePool(scene, kinds, { cap, name: "people:figures", ground });
  const figs = new Map();
  const figOf = (p, i) => {
    let f = figs.get(p.id);
    if (!f || f.key !== p.look.key) { f = caFigure(p.look, i, kinds, names); figs.set(p.id, f); }
    return f;
  };
  return {
    /** @param {{ p: any }[]} near the people to draw, nearest first; @param {number} clock seconds (the idle) */
    draw(near, clock) {
      pool.begin();
      let n = 0;
      for (const { p } of near) {
        const f = figOf(p, n);
        const fig = pool.draw(p.id, f.kind, { x: p.x, y: p.y, z: p.z, yaw: Math.PI - p.heading * Math.PI / 180, scale: f.scale,
          phase: 0, gait: 0, clock: clock + n * 0.61, tints: f.tints, tint: f.tint, vis: 1 });
        if (fig) fig.root.name = `people:${p.id}`;
        n++;
      }
      pool.end();
      return n;
    },
    dispose() { pool.dispose(); },
  };
}
