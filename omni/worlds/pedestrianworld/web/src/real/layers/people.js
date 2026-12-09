//the real-people layer: people standing still on the real map, drawn (characters) as the moving
// crowd's realistic people (src/real/figures.js, people/crowd-people.glb), standing in their idle.
// From stage 6 they are the frozen map's seeded people (1,900 on the pavements and the car-free plazas, each with its
// heading); before that only the people a test puts down (add). Only the nearest are drawn (within REACH of the
// camera, at most CAP), and anyone within an arm's length of the walker's eyes is left out in First person.
//
// They are the walker's crowd: bodies(x, z, r, out) as today's life layer gives it, so he slides round them; and
//spots puts each on the walk network as a small disc, so his routes go round them (they never move).
//
// with the moving crowd on (real-crowd), the map's still people step aside: none is drawn or stamped on the walk
//network, and bodies hands the walker the moving crowd's (the people a test puts down stay, still).
//
//Actions: bodies, spots, add(x, z, heading?, kind?) a still person (returns its id; kind: one of the people), remove(id), list, near(x, z, r),
// pick(name, i) the person drawn as instance i of a mesh (review, the hover card).
//report: people, map (from the frozen map), added, drawn.
import * as THREE from "three";
import { loadIndex, url } from "../data.js";
import { makeLook } from "../crowd-style.js";
import { loadPeople, createFigurePool, figureLook } from "../figures.js";

const RADIUS = 0.28;   // a person's body, for the walker's give and take
const SPOT = 0.32;     // the disc each takes on the walk network
const REACH = 160;     // metres: past this nobody is drawn (a few pixels, in the haze)
const CAP = 420;       // at most this many drawn
const EYE = 0.7;       // First person: nobody this close to his eyes

export const realPeopleLayer = {
  id: "real-people",
  needs: ["real-walk"],
  label: "People",
  async build({ stage, layers }) {
    const index = await loadIndex();
    const walk = layers.get("real-walk").actions;
    const kinds = await loadPeople(url("models/crowd/crowd-people.glb"));
    const names = kinds.map(k => k.name);
    // a seeded look for each person, so the same map always shows the same crowd
    let seed = 20261016;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    /** @type {{ id: string, x: number, z: number, y: number, heading: number, look: any, added: boolean, fig: any }[]} */
    const people = [];
    const place = (id, x, z, heading, added) => {
      const look = makeLook(rnd, names);
      const p = { id, x: +x, z: +z, y: walk.height(+x, +z), heading: +heading || 0, look, added, fig: null };
      p.fig = figureLook(look, people.length, kinds);
      people.push(p);
      return p;
    };
    //on a fenced map nobody stands outside the motion zone
    for (const p of index.people || []) if (!walk.inZone || walk.inZone(p.at[0], p.at[1])) place(p.id, p.at[0], p.at[1], p.heading, false);
    const pool = createFigurePool(stage.scene, kinds, { cap: CAP, name: "real-people", ground: (x, z) => walk.height(x, z) });
    let drawn = 0, version = 0, lastAt = null, lastVersion = -1, moving = false;
    // the people standing now: with the crowd moving, only those a test put down
    const standing = () => (moving ? people.filter(p => p.added) : people);
    let clock = 0;
    function redraw(force = false) {
      const c = stage.camera.position;
      const first = stage.state.cameraMode === "first";
      if (!force && lastAt && lastVersion === version && Math.hypot(c.x - lastAt[0], c.z - lastAt[1]) < 4 && !first && !drawn) return;
      lastAt = [c.x, c.z]; lastVersion = version;
      const near = standing().map(p => ({ d: Math.hypot(p.x - c.x, p.z - c.z), p })).filter(e => e.d < REACH)
        .sort((a, b) => a.d - b.d).slice(0, CAP);
      pool.begin();
      drawn = 0;
      for (const { p } of near) {
        if (first && Math.hypot(p.x - c.x, p.z - c.z) < EYE) continue;
        const f = p.fig;
        const fig = pool.draw(p.id, f.kind, { x: p.x, y: p.y, z: p.z, yaw: Math.PI - p.heading * Math.PI / 180, scale: f.scale,
          phase: 0, gait: 0, clock: clock + drawn * 0.61, tints: f.tints, tint: f.tint, vis: 1 });
        if (fig) fig.root.name = `real-people:${p.id}`;
        drawn++;
      }
      pool.end();
    }
    let added = 0;
    return {
      actions: {
        // today's life layer's contract: x, z, radius triples into `out`, how many; nothing allocated per call
        bodies(x, z, r, out) {
          let n = moving ? layers.get("real-crowd").actions.bodies(x, z, r, out) : 0;
          const cap = out.length / 3;
          if (n >= cap) return n;
          for (const p of standing()) {
            if (Math.abs(p.x - x) > r || Math.abs(p.z - z) > r) continue;
            if ((p.x - x) ** 2 + (p.z - z) ** 2 > r * r) continue;
            out[n * 3] = p.x; out[n * 3 + 1] = p.z; out[n * 3 + 2] = RADIUS;
            if (++n >= cap) break;
          }
          return n;
        },
        spots: () => standing().map(p => [p.x, p.z, SPOT]),
        //kind: which of the people (figures.js kinds, by index or name), else the seeded look's
        add(x, z, heading = 0, kind = undefined) {
          const p = place(`test${++added}`, x, z, heading, true);
          if (kind !== undefined) {
            const i = typeof kind === "number" ? kind : names.indexOf(kind);
            if (i >= 0 && kinds[i]) p.fig = { ...p.fig, kind: i, scale: p.fig.height / kinds[i].height };
          }
          version++;
          layers.get("real-walk")?.actions?.restamp?.();
          redraw(true);
          return p.id;
        },
        remove(id) {
          const i = people.findIndex(p => p.id === id);
          if (i >= 0) { people.splice(i, 1); version++; layers.get("real-walk")?.actions?.restamp?.(); redraw(true); }
          return i >= 0;
        },
        list: () => people.map(p => ({ id: p.id, x: p.x, z: p.z, heading: p.heading, added: p.added })),
        near: (x, z, r = 3) => people.filter(p => Math.hypot(p.x - x, p.z - z) <= r).map(p => ({ id: p.id, x: p.x, z: p.z })),
        version: () => version,
        // review: the person drawn as instance i of a mesh (by its name), for the hover card
        pick(name) { const id = String(name).split(":").slice(1).join(":"); const p = people.find(q => q.id === id); return p ? { id: p.id, x: p.x, z: p.z, added: p.added } : null; },
      },
      report: () => ({ people: people.length, map: (index.people || []).length, added: people.filter(p => p.added).length, drawn }),
      update(dt) {
        clock += dt || 0;
        // the moving crowd switched on or off: the still people go or come back
        const now = layers.isOn("real-crowd");
        if (now !== moving) { moving = now; version++; redraw(true); }
        else redraw();
      },
      dispose() { pool.dispose(); },
    };
  },
};
